// SPDX-FileCopyrightText: 2025-2026 Tyrone Ross, Jr <46267523+tyroneross@users.noreply.github.com>
// SPDX-License-Identifier: Apache-2.0
//! Deterministic quality-gate and review-step profiler (`v1.3`), matching
//! `scripts/review_trigger.py` with sub-millisecond Rust execution.

use serde::{Deserialize, Serialize};
use serde_json::{Map, Value};
use std::collections::{BTreeMap, BTreeSet};
use std::path::Path;

pub const PROFILE_VERSION: &str = "1.3";

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct ReviewFocus {
    pub checks: Vec<String>,
    pub evidence_required: String,
    pub id: String,
    pub reason: String,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct ReviewProfile {
    pub changed_files: Vec<String>,
    pub conditional_review_steps: Vec<String>,
    pub cross_vendor_required: bool,
    pub execution_profile: String,
    pub independent_review_required: bool,
    pub profile_version: String,
    pub reasons: Vec<String>,
    pub review_focus: Vec<ReviewFocus>,
    pub review_steps: Vec<String>,
}

const HIGH_RISK_SIGNALS: &[(&str, &[&str])] = &[
    ("risk_surface_change", &["riskSurfaceChange", "risk_surface_change", "risk"]),
    (
        "architecture_boundary",
        &["architectureBoundaryCrossed", "architecture_boundary_crossed", "arch_boundary"],
    ),
    (
        "reviewability_budget_breach",
        &["reviewabilityBudgetBreached", "reviewability_budget_breached"],
    ),
    ("new_dependency", &["newDependency", "new_dependency", "dependency_delta"]),
    (
        "runtime_integration",
        &["newRuntimeIntegration", "runtime_integration", "runtimeServer"],
    ),
    ("auth_change", &["auth_change", "authentication_change", "auth"]),
    ("file_boundary_change", &["file_change", "filesystem_change", "file_boundary_change"]),
    ("network_change", &["network_change", "http_change", "api_change"]),
    (
        "persistence_change",
        &["persistence_change", "storage_change", "database_change"],
    ),
    ("security_change", &["security_change", "security"]),
    (
        "model_tool_change",
        &["model_tool_change", "llm_change", "mcp_change", "tool_change"],
    ),
    ("new_approach", &["newApproach", "new_approach"]),
];

const PLAN_SIGNALS: &[(&str, &[&str])] = &[
    ("non_trivial", &["nonTrivial", "non_trivial"]),
    (
        "compatibility_preservation",
        &[
            "compatibility_preservation",
            "backward_compatibility",
            "existing_data_compatibility",
        ],
    ),
];

const DEPENDENCY_MANIFESTS: &[&str] = &[
    "package.json",
    "package-lock.json",
    "pnpm-lock.yaml",
    "yarn.lock",
    "bun.lock",
    "bun.lockb",
    "pyproject.toml",
    "uv.lock",
    "pipfile",
    "pipfile.lock",
    "poetry.lock",
    "cargo.toml",
    "cargo.lock",
    "go.mod",
    "go.sum",
    "package.swift",
    "package.resolved",
    "podfile",
    "podfile.lock",
    "gemfile",
    "gemfile.lock",
    "composer.json",
    "composer.lock",
];

const RUNTIME_MANIFESTS: &[&str] = &["hooks.json", "plugin.json", "manifest.json"];

const TEST_DIRS: &[&str] = &["tests", "test", "__tests__", "fixtures", "evals"];
const DOC_EXTS: &[&str] = &[".md", ".mdx", ".txt", ".rst", ".adoc"];

const FILE_TOKEN_PATTERNS: &[(&str, &[&str])] = &[
    ("auth_change", &["auth", "oauth", "oidc", "login", "jwt", "passkey", "sso"]),
    (
        "security_change",
        &[
            "security",
            "secret",
            "secrets",
            "crypto",
            "credential",
            "credentials",
            "keychain",
            "privilege",
            "privileged",
            "permission",
            "permissions",
        ],
    ),
    (
        "network_change",
        &["api", "http", "https", "graphql", "webhook", "webhooks", "rpc"],
    ),
    (
        "persistence_change",
        &[
            "db",
            "database",
            "sqlite",
            "postgres",
            "migration",
            "migrations",
            "schema",
        ],
    ),
    ("model_tool_change", &["mcp", "taxonomy"]),
    (
        "runtime_integration",
        &["daemon", "launchd", "launchagents", "launchdaemons"],
    ),
];

fn norm_key(key: &str) -> String {
    key.chars()
        .filter(|c| c.is_ascii_alphanumeric())
        .map(|c| c.to_ascii_lowercase())
        .collect()
}

fn flatten<'a>(obj: &'a Value, out: &mut BTreeMap<String, Vec<&'a Value>>) {
    let Some(map) = obj.as_object() else { return; };
    let mut level: BTreeMap<String, Vec<&'a Value>> = BTreeMap::new();
    for (k, v) in map {
        level.entry(norm_key(k)).or_default().push(v);
    }
    for (k, vals) in level {
        out.entry(k).or_insert(vals);
    }
    for v in map.values() {
        if v.is_object() {
            flatten(v, out);
        }
    }
}

#[derive(Clone, Copy, PartialEq, Eq)]
enum Tri {
    True,
    False,
    Unknown,
}

fn truth_state(val: &Value, is_confidence_key: bool) -> Tri {
    match val {
        Value::Bool(b) => {
            if *b {
                Tri::True
            } else {
                Tri::False
            }
        }
        Value::Null => {
            if is_confidence_key {
                Tri::Unknown
            } else {
                Tri::False
            }
        }
        Value::Number(n) => {
            if let Some(f) = n.as_f64() {
                if !f.is_finite() {
                    Tri::Unknown
                } else if f != 0.0 {
                    Tri::True
                } else {
                    Tri::False
                }
            } else {
                Tri::Unknown
            }
        }
        Value::String(s) => {
            let l = s.trim().to_ascii_lowercase();
            if matches!(
                l.as_str(),
                "unknown" | "uncertain" | "ambiguous" | "tbd" | "unverified"
            ) {
                Tri::Unknown
            } else if matches!(
                l.as_str(),
                "1" | "true" | "yes" | "y" | "on" | "required" | "high" | "critical"
            ) {
                Tri::True
            } else if matches!(
                l.as_str(),
                "0" | "false" | "no" | "n" | "off" | "none" | "low" | "minor" | "trivial" | ""
            ) {
                Tri::False
            } else {
                Tri::True
            }
        }
        Value::Array(a) => {
            if a.is_empty() {
                Tri::False
            } else {
                Tri::True
            }
        }
        Value::Object(m) => {
            if m.is_empty() {
                Tri::False
            } else {
                Tri::True
            }
        }
    }
}

fn signal_state(flat: &BTreeMap<String, Vec<&Value>>, aliases: &[&str]) -> Tri {
    let mut keys = BTreeSet::new();
    for a in aliases {
        keys.insert(norm_key(a));
    }
    let mut saw_unknown = false;
    for k in keys {
        if let Some(vals) = flat.get(&k) {
            for v in vals {
                match truth_state(v, false) {
                    Tri::True => return Tri::True,
                    Tri::Unknown => saw_unknown = true,
                    Tri::False => {}
                }
            }
        }
    }
    if saw_unknown {
        Tri::Unknown
    } else {
        Tri::False
    }
}

fn numeric_metric(
    flat: &BTreeMap<String, Vec<&Value>>,
    aliases: &[&str],
    prefer_lower: bool,
) -> (Option<f64>, bool) {
    let mut keys = BTreeSet::new();
    for a in aliases {
        keys.insert(norm_key(a));
    }
    let mut present = false;
    let mut values = Vec::new();
    for k in keys {
        if let Some(vals) = flat.get(&k) {
            present = true;
            for v in vals {
                let parsed = match v {
                    Value::Number(n) => n.as_f64(),
                    Value::String(s) => s.trim().parse::<f64>().ok(),
                    _ => None,
                };
                if let Some(f) = parsed {
                    if f.is_finite() {
                        values.push(f);
                    }
                }
            }
        }
    }
    if values.is_empty() {
        return (None, present);
    }
    let chosen = if prefer_lower {
        values.into_iter().fold(f64::INFINITY, f64::min)
    } else {
        values
            .into_iter()
            .max_by(|a, b| a.abs().partial_cmp(&b.abs()).unwrap_or(std::cmp::Ordering::Equal))
            .unwrap()
    };
    (Some(chosen), present)
}

fn changed_files_from_context(ctx: &Map<String, Value>) -> Vec<String> {
    for key in ["changed_files", "changedFiles", "files"] {
        let Some(v) = ctx.get(key) else { continue; };
        match v {
            Value::String(s) if !s.trim().is_empty() => return vec![s.clone()],
            Value::Array(arr) if !arr.is_empty() => {
                return arr
                    .iter()
                    .filter_map(|item| match item {
                        Value::String(s) if !s.trim().is_empty() => Some(s.clone()),
                        _ => None,
                    })
                    .collect();
            }
            _ => {}
        }
    }
    Vec::new()
}

fn is_dependency_manifest(name_lower: &str) -> bool {
    DEPENDENCY_MANIFESTS.contains(&name_lower)
        || (name_lower.starts_with("requirements")
            && (name_lower.ends_with(".txt") || name_lower.ends_with(".in")))
}

fn is_runtime_manifest(name_lower: &str) -> bool {
    RUNTIME_MANIFESTS.contains(&name_lower)
}

fn is_non_runtime_surface(parts: &[&str], name_lower: &str) -> bool {
    if matches!(name_lower, "license" | "notice" | "changelog")
        || DOC_EXTS.iter().any(|ext| name_lower.ends_with(ext))
    {
        return true;
    }
    for dir in &parts[..parts.len().saturating_sub(1)] {
        let dl = dir.to_ascii_lowercase();
        if TEST_DIRS.contains(&dl.as_str()) {
            return true;
        }
    }
    name_lower.starts_with("test_")
        || [
            "_test.py",
            "_test.rs",
            "_test.go",
            ".test.ts",
            ".test.tsx",
            ".test.js",
            ".spec.ts",
            ".spec.js",
        ]
        .iter()
        .any(|suf| name_lower.ends_with(suf))
}

fn split_camel_and_digits(word: &str, out: &mut BTreeSet<String>) {
    if word.is_empty() {
        return;
    }
    out.insert(word.to_ascii_lowercase());
    let chars: Vec<char> = word.chars().collect();
    let mut start = 0usize;
    for i in 1..chars.len() {
        let prev = chars[i - 1];
        let cur = chars[i];
        let next_is_lower = chars.get(i + 1).is_some_and(|c| c.is_ascii_lowercase());
        let split_here = (prev.is_ascii_lowercase() && cur.is_ascii_uppercase())
            || (prev.is_ascii_uppercase() && cur.is_ascii_uppercase() && next_is_lower)
            || (prev.is_ascii_alphabetic() && cur.is_ascii_digit())
            || (prev.is_ascii_digit() && cur.is_ascii_alphabetic());
        if split_here {
            let sub: String = chars[start..i].iter().collect();
            if !sub.is_empty() {
                out.insert(sub.to_ascii_lowercase());
            }
            start = i;
        }
    }
    if start > 0 && start < chars.len() {
        let tail: String = chars[start..].iter().collect();
        if !tail.is_empty() {
            out.insert(tail.to_ascii_lowercase());
        }
    }
}

fn path_tokens(parts: &[&str]) -> BTreeSet<String> {
    let mut tokens = BTreeSet::new();
    for (idx, part) in parts.iter().enumerate() {
        let base = if idx + 1 == parts.len() {
            Path::new(part)
                .file_stem()
                .and_then(|s| s.to_str())
                .unwrap_or(part)
        } else {
            part
        };
        for word in base.split(|c: char| !c.is_ascii_alphanumeric()) {
            split_camel_and_digits(word, &mut tokens);
        }
    }
    tokens
}

fn path_reasons(files: &[String]) -> BTreeSet<String> {
    let mut reasons = BTreeSet::new();
    for raw in files {
        let norm = raw.trim().replace('\\', "/");
        if norm.is_empty() {
            continue;
        }
        let parts: Vec<&str> = norm.split('/').filter(|p| !p.is_empty() && *p != ".").collect();
        let Some(&last) = parts.last() else { continue; };
        let name_lower = last.to_ascii_lowercase();
        if is_dependency_manifest(&name_lower) {
            reasons.insert("new_dependency".to_string());
            continue;
        }
        if is_non_runtime_surface(&parts, &name_lower) {
            continue;
        }
        if is_runtime_manifest(&name_lower) {
            reasons.insert("runtime_integration".to_string());
        }
        if name_lower.ends_with(".sql") {
            reasons.insert("persistence_change".to_string());
        }
        if name_lower.ends_with(".plist") {
            let lower_norm = norm.to_ascii_lowercase();
            if lower_norm.contains("launch") || lower_norm.contains("daemon") || lower_norm.contains("agent") {
                reasons.insert("runtime_integration".to_string());
            }
        }
        let tokens = path_tokens(&parts);
        for (reason, needles) in FILE_TOKEN_PATTERNS {
            if needles.iter().any(|n| tokens.contains(*n)) {
                reasons.insert((*reason).to_string());
            }
        }
    }
    reasons
}

/// Build the `ReviewProfile` from context JSON and explicit changed-file paths.
pub fn build_profile(context: &Value, explicit_files: &[String]) -> ReviewProfile {
    let empty_map = Map::new();
    let map = context.as_object().unwrap_or(&empty_map);
    let mut files: Vec<String> = explicit_files
        .iter()
        .filter(|s| !s.trim().is_empty())
        .cloned()
        .collect();
    files.extend(changed_files_from_context(map));

    let mut flat = BTreeMap::new();
    flatten(context, &mut flat);

    let mut high_reasons = BTreeSet::new();
    let mut plan_reasons = BTreeSet::new();

    for (reason, aliases) in HIGH_RISK_SIGNALS {
        match signal_state(&flat, aliases) {
            Tri::True => {
                high_reasons.insert((*reason).to_string());
            }
            Tri::Unknown => {
                high_reasons.insert(format!("ambiguous_{reason}"));
            }
            Tri::False => {}
        }
    }
    for r in path_reasons(&files) {
        high_reasons.insert(r);
    }

    let (conf, conf_present) =
        numeric_metric(&flat, &["criticConfidence", "critic_confidence", "confidence"], true);
    match conf {
        Some(c) if c < 0.65 => {
            high_reasons.insert("low_confidence".to_string());
        }
        None if conf_present => {
            high_reasons.insert("ambiguous_confidence".to_string());
        }
        _ => {}
    }

    let (loc, loc_present) =
        numeric_metric(&flat, &["loc_delta", "lines_changed", "changed_lines"], false);
    match loc {
        Some(l) => {
            if l.abs() >= 20.0 {
                plan_reasons.insert("loc_delta".to_string());
            }
            if l.abs() >= 200.0 {
                high_reasons.insert("large_diff".to_string());
            }
        }
        None if loc_present => {
            high_reasons.insert("ambiguous_loc_delta".to_string());
        }
        None => {}
    }

    for (reason, aliases) in PLAN_SIGNALS {
        if signal_state(&flat, aliases) == Tri::True {
            plan_reasons.insert((*reason).to_string());
        }
    }
    if signal_state(
        &flat,
        &[
            "compatibility_preservation",
            "backward_compatibility",
            "existing_data_compatibility",
        ],
    ) == Tri::Unknown
    {
        plan_reasons.insert("ambiguous_compatibility_preservation".to_string());
    }
    let trivial_aliases = ["trivial", "is_trivial"];
    let trivial_present = trivial_aliases
        .iter()
        .any(|a| flat.contains_key(&norm_key(a)));
    if trivial_present && signal_state(&flat, &trivial_aliases) == Tri::False {
        plan_reasons.insert("non_trivial".to_string());
    }
    if files.len() > 1 {
        plan_reasons.insert("multi_file".to_string());
    }

    let has_compat = plan_reasons
        .iter()
        .any(|r| r.ends_with("compatibility_preservation"));
    let high_risk = !high_reasons.is_empty();
    let execution_profile = if high_risk {
        "high"
    } else if !plan_reasons.is_empty() {
        "standard"
    } else {
        "skip"
    };

    let review_steps: Vec<String> = match execution_profile {
        "skip" => vec!["deterministic_validation"],
        "standard" => vec!["independent_auditor", "validate", "report", "learn_cheap"],
        _ => vec![
            "independent_auditor",
            "validate",
            "fact_check",
            "simplify",
            "auto_resolve",
            "report",
            "learn",
        ],
    }
    .into_iter()
    .map(String::from)
    .collect();

    let conditional_review_steps = if execution_profile == "standard" {
        vec![
            "fact_check_on_changed_claims".to_string(),
            "security_on_risk_signal".to_string(),
            "simplify_on_complexity_signal".to_string(),
        ]
    } else {
        Vec::new()
    };

    let review_focus = if has_compat {
        vec![ReviewFocus {
            id: "existing_behavior_compatibility".to_string(),
            reason: "Preserve existing callers and persisted data while changing behavior.".to_string(),
            checks: vec![
                "Inspect existing callers and persisted representations before editing.".to_string(),
                "Run the original behavior and candidate on copies of representative existing inputs.".to_string(),
                "Verify new behavior, retries and unchanged state on rejected inputs.".to_string(),
            ],
            evidence_required: "Record original/candidate results and input provenance; missing real inputs remain a coverage gap.".to_string(),
        }]
    } else {
        Vec::new()
    };

    let mut all_reasons = high_reasons;
    all_reasons.extend(plan_reasons);

    let unique_files: BTreeSet<String> = files.into_iter().collect();

    ReviewProfile {
        profile_version: PROFILE_VERSION.to_string(),
        execution_profile: execution_profile.to_string(),
        independent_review_required: execution_profile != "skip",
        cross_vendor_required: high_risk,
        review_steps,
        conditional_review_steps,
        review_focus,
        reasons: all_reasons.into_iter().collect(),
        changed_files: unique_files.into_iter().collect(),
    }
}

/// Apply an explicit `--lines-changed` CLI override onto `context`, matching
/// `scripts/review_trigger.py`.
pub fn apply_lines_changed_override(context: &mut Value, lines: i64) {
    let Some(map) = context.as_object_mut() else { return; };
    let override_norms: BTreeSet<String> = ["loc_delta", "lines_changed", "changed_lines"]
        .into_iter()
        .map(norm_key)
        .collect();
    map.retain(|k, _| !override_norms.contains(&norm_key(k)));
    let abs = lines.unsigned_abs();
    for key in ["loc_delta", "lines_changed", "changed_lines"] {
        map.insert(key.to_string(), Value::from(abs));
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    #[test]
    fn docs_and_generic_nouns_stay_standard_while_security_and_auth_escalate() {
        let p = build_profile(
            &json!({}),
            &[
                "AGENTS.md".into(),
                "src/worker.py".into(),
                "src/components/SessionCard.tsx".into(),
            ],
        );
        assert_eq!(p.execution_profile, "standard");
        assert!(!p.cross_vendor_required);

        let high = build_profile(&json!({}), &["app/auth/session.ts".into()]);
        assert_eq!(high.execution_profile, "high");
        assert!(high.cross_vendor_required);
        assert!(high.reasons.contains(&"auth_change".to_string()));
    }

    #[test]
    fn invalid_confidence_fails_conservative() {
        let p = build_profile(&json!({"confidence": "unavailable"}), &[]);
        assert_eq!(p.execution_profile, "high");
        assert!(p.reasons.contains(&"ambiguous_confidence".to_string()));
    }
}
