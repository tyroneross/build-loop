// SPDX-FileCopyrightText: 2025-2026 Tyrone Ross, Jr <46267523+tyroneross@users.noreply.github.com>
// SPDX-License-Identifier: Apache-2.0
//! Native Rust atomic bounded closeout + instant in-run Learn reflection receipt.
//!
//! Executes the clean bounded path (`direct` and `fixed-chain` with verified
//! checks and satisfied/waived review) in pure Rust under bounded-timeout
//! per-target sidecar `flock(LOCK_EX | LOCK_NB)` locks + `fsync` + atomic rename.
//! When owed-verification debt, pre-existing manifests, or targeted acceptance
//! selections require reconciliation, returns `CloseoutError::NeedsReconciliation`
//! so the CLI delegates to the canonical Python reconciliation owners without
//! duplicating debt-manifest rules.

use crate::trigger;
use chrono::{DateTime, SecondsFormat, Utc};
use serde::{Deserialize, Serialize};
use serde_json::{json, Value};
use sha2::{Digest, Sha256};
use std::fs::{self, OpenOptions};
use std::io::Write;
use std::os::unix::fs::OpenOptionsExt;
use std::os::unix::io::AsRawFd;
use std::path::{Path, PathBuf};
use std::process::Command;
use std::time::{Duration, Instant, SystemTime};

const LOCK_TIMEOUT_MS: u64 = 5_000;
const CLEARED_RUN_CAP: usize = 20;

#[derive(Debug)]
pub enum CloseoutError {
    /// Sidecar `flock` could not be acquired within the bounded timeout (exit 2).
    LockTimeout(String),
    /// Debt arming/discharge, pre-existing owed manifest, or acceptance selection
    /// requires canonical reconciliation via `bounded_closeout.py`.
    NeedsReconciliation(String),
    /// Filesystem, validation, or subprocess error.
    Runtime(String),
}

impl std::fmt::Display for CloseoutError {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        match self {
            Self::LockTimeout(s) | Self::NeedsReconciliation(s) | Self::Runtime(s) => {
                f.write_str(s)
            }
        }
    }
}

#[derive(Debug, Clone)]
pub struct CloseoutRequest {
    pub workdir: PathBuf,
    pub structure: String,
    pub goal: String,
    pub reason: String,
    pub host: String,
    pub run_id: Option<String>,
    pub diff_range: Option<String>,
    pub explicit_files: Option<Vec<String>>,
    pub check_commands: Vec<String>,
    pub execute_checks: bool,
    pub auditor_verdict: Option<String>,
    pub cross_vendor_waiver_reason: Option<String>,
    pub reflection_note: Option<String>,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct CheckExecution {
    pub command: String,
    pub passed: bool,
    pub returncode: i32,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct CloseoutReceipt {
    pub cross_vendor_required: bool,
    pub elapsed_ms: f64,
    pub execution_profile: String,
    pub files_touched: Vec<String>,
    pub learn_receipt: String,
    pub learn_status: String,
    pub lint_status: String,
    pub outcome: String,
    pub run_id: String,
    pub scope: String,
    pub structure: String,
}

struct FileLock {
    _file: fs::File,
}

impl FileLock {
    fn acquire_bounded(lock_path: &Path, timeout_ms: u64) -> Result<Self, CloseoutError> {
        if let Some(parent) = lock_path.parent() {
            fs::create_dir_all(parent)
                .map_err(|e| CloseoutError::Runtime(format!("mkdir {}: {e}", parent.display())))?;
        }
        let file = OpenOptions::new()
            .create(true)
            .write(true)
            .mode(0o600)
            .open(lock_path)
            .map_err(|e| CloseoutError::Runtime(format!("open lock {}: {e}", lock_path.display())))?;
        let deadline = Instant::now() + Duration::from_millis(timeout_ms);
        loop {
            // SAFETY: `file.as_raw_fd()` is an open descriptor owned by `file`.
            let rc = unsafe { libc::flock(file.as_raw_fd(), libc::LOCK_EX | libc::LOCK_NB) };
            if rc == 0 {
                return Ok(Self { _file: file });
            }
            let err = std::io::Error::last_os_error();
            let code = err.raw_os_error().unwrap_or(0);
            if code != libc::EWOULDBLOCK && code != libc::EAGAIN && code != libc::EINTR {
                return Err(CloseoutError::Runtime(format!(
                    "flock {} failed: {err}",
                    lock_path.display()
                )));
            }
            if Instant::now() >= deadline {
                return Err(CloseoutError::LockTimeout(format!(
                    "lock timeout after {timeout_ms}ms on {}",
                    lock_path.display()
                )));
            }
            std::thread::sleep(Duration::from_millis(10));
        }
    }
}

fn atomic_write_json(path: &Path, value: &Value) -> Result<(), CloseoutError> {
    let parent = path
        .parent()
        .ok_or_else(|| CloseoutError::Runtime(format!("no parent for {}", path.display())))?;
    fs::create_dir_all(parent)
        .map_err(|e| CloseoutError::Runtime(format!("mkdir {}: {e}", parent.display())))?;
    let mut bytes = serde_json::to_vec_pretty(value)
        .map_err(|e| CloseoutError::Runtime(format!("json serialize: {e}")))?;
    bytes.push(b'\n');
    let tmp = parent.join(format!(
        ".{}.tmp.{}.{}",
        path.file_name().and_then(|n| n.to_str()).unwrap_or("state"),
        std::process::id(),
        now_utc().timestamp_subsec_nanos()
    ));
    {
        let mut f = OpenOptions::new()
            .create_new(true)
            .write(true)
            .mode(0o600)
            .open(&tmp)
            .map_err(|e| CloseoutError::Runtime(format!("open tmp {}: {e}", tmp.display())))?;
        if let Err(e) = f.write_all(&bytes).and_then(|_| f.sync_all()) {
            let _ = fs::remove_file(&tmp);
            return Err(CloseoutError::Runtime(format!(
                "write/fsync tmp {}: {e}",
                tmp.display()
            )));
        }
    }
    fs::rename(&tmp, path).map_err(|e| {
        let _ = fs::remove_file(&tmp);
        CloseoutError::Runtime(format!("rename {} -> {}: {e}", tmp.display(), path.display()))
    })
}

fn now_utc() -> DateTime<Utc> {
    DateTime::<Utc>::from(SystemTime::now())
}

fn compute_run_id(goal: &str) -> String {
    let ts = now_utc().format("%Y%m%dT%H%M%SZ");
    let mut hasher = Sha256::new();
    hasher.update(goal.as_bytes());
    hasher.update(ts.to_string().as_bytes());
    let hex = format!("{:x}", hasher.finalize());
    format!("run_{ts}_{}", &hex[..8])
}

fn iso_utc_now() -> String {
    now_utc().to_rfc3339_opts(SecondsFormat::Secs, true)
}

fn git_rev_parse(workdir: &Path, rev: &str) -> Option<String> {
    let out = Command::new("git")
        .args(["-C", &workdir.to_string_lossy(), "rev-parse", "--verify", rev])
        .output()
        .ok()?;
    if !out.status.success() {
        return None;
    }
    let sha = String::from_utf8_lossy(&out.stdout).trim().to_string();
    (!sha.is_empty()).then_some(sha)
}

fn pin_range_if_possible(workdir: &Path, range: &str) -> String {
    let Some((a, b)) = range.split_once("..") else {
        return range.to_string();
    };
    if let (Some(sa), Some(sb)) = (git_rev_parse(workdir, a.trim()), git_rev_parse(workdir, b.trim()))
    {
        format!("{sa}..{sb}")
    } else {
        range.to_string()
    }
}

/// The range to record and its files. Listing uncommitted work is Python's: without a range or
/// named files, only a clean checkout with a parent commit is handled here.
fn discover_git_changes(
    workdir: &Path,
    explicit_range: Option<&str>,
    files_named: bool,
) -> Result<(Option<String>, Vec<String>), CloseoutError> {
    let git = |args: &[&str]| -> Option<String> {
        let out = Command::new("git")
            .arg("-C")
            .arg(workdir)
            .arg("--no-optional-locks")
            .args(args)
            .output()
            .ok()?;
        out.status
            .success()
            .then(|| String::from_utf8_lossy(&out.stdout).into_owned())
    };
    let explicit_range = explicit_range.filter(|s| !s.trim().is_empty());
    let resolved_range = match explicit_range {
        Some(r) => Some(pin_range_if_possible(workdir, r)),
        None => match (git_rev_parse(workdir, "HEAD~1"), git_rev_parse(workdir, "HEAD")) {
            (Some(base), Some(head)) => Some(format!("{base}..{head}")),
            _ => None,
        },
    };
    if explicit_range.is_none() && !files_named {
        let status = git(&[
            "status",
            "--porcelain",
            "--untracked-files=normal",
            "--ignore-submodules=none",
        ]);
        let dirty = |out: &str| {
            out.lines()
                .any(|l| !l.get(3..).is_some_and(|name| name.starts_with(".build-loop/")))
        };
        if status.is_some_and(|out| resolved_range.is_none() || dirty(&out)) {
            return Err(CloseoutError::NeedsReconciliation(
                "uncommitted work needs the Python file list".into(),
            ));
        }
    }
    let names = resolved_range
        .as_deref()
        .and_then(|range| {
            git(&[
                "diff",
                "--name-only",
                "--no-relative",
                "--ignore-submodules=none",
                range,
            ])
        });
    Ok(match names {
        Some(names) => {
            let files = names.lines().map(str::trim).filter(|l| !l.is_empty());
            (resolved_range, files.map(String::from).collect())
        }
        None => (None, Vec::new()),
    })
}

fn normalize_auditor_verdict(raw: &str) -> Option<&'static str> {
    match raw.trim().to_ascii_lowercase().as_str() {
        "" | "not-run" | "none" | "pending" => None,
        "yay" | "approve" | "pass" => Some("yay"),
        "nay" | "fail" => Some("nay"),
        "suggest_correction" | "suggest" => Some("suggest_correction"),
        "look_again" | "look-again" | "rethink" => Some("look_again"),
        _ => None,
    }
}

fn is_code_touching(files: &[String]) -> bool {
    const NON_CODE_EXTS: &[&str] = &[
        ".md", ".txt", ".png", ".jpg", ".jpeg", ".gif", ".svg", ".pdf",
    ];
    files.iter().any(|p| {
        let norm = p.trim().replace('\\', "/");
        if norm.is_empty() || norm.starts_with("docs/") {
            return false;
        }
        let lower = norm.to_ascii_lowercase();
        !NON_CODE_EXTS.iter().any(|ext| lower.ends_with(ext))
    })
}

fn is_safe_run_id(run_id: &str) -> bool {
    let bytes = run_id.as_bytes();
    if bytes.is_empty() || bytes.len() > 128 || run_id.starts_with("hook_") {
        return false;
    }
    if !bytes[0].is_ascii_alphanumeric() {
        return false;
    }
    bytes
        .iter()
        .all(|b| b.is_ascii_alphanumeric() || matches!(*b, b'.' | b'_' | b':' | b'-'))
}

fn has_security_reviewer_entry_for_run(jd_path: &Path, run_id: &str) -> bool {
    let Ok(raw) = fs::read_to_string(jd_path) else { return false; };
    let Ok(Value::Array(arr)) = serde_json::from_str::<Value>(&raw) else { return false; };
    arr.iter().any(|item| {
        item.get("judge_id").and_then(Value::as_str) == Some("security-reviewer")
            && item
                .get("run_id")
                .and_then(Value::as_str)
                .is_none_or(|rid| rid == run_id)
    })
}

/// Why this run's history or risk details need the Python writer, which alone
/// holds the rules for stored verdicts and stakes. Keys: `judgment_gate.STAKES_KEYS`.
fn python_owned_reason(bl_dir: &Path, run_id: &str) -> Option<&'static str> {
    const STAKES_KEYS: [&str; 5] =
        ["triggers", "stakes", "synthesisDensity", "dispatch_tier", "riskSurfaceChange"];
    let read = |name: &str| -> Result<Value, ()> {
        match fs::read_to_string(bl_dir.join(name)) {
            Ok(raw) => serde_json::from_str(&raw).map_err(|_| ()),
            Err(e) if e.kind() == std::io::ErrorKind::NotFound => Ok(Value::Null),
            Err(_) => Err(()),
        }
    };
    let (Ok(state), Ok(judges)) = (read("state.json"), read("judge-decisions.json")) else {
        return Some("unreadable state.json or judge-decisions.json");
    };
    if !(state.is_null() || state.is_object()) || !(judges.is_null() || judges.is_array()) {
        return Some("state.json or judge-decisions.json has an older layout");
    }
    let is_this_run = |v: &Value| v.get("run_id").and_then(Value::as_str) == Some(run_id);
    if [&state["runs"], &judges]
        .iter()
        .any(|list| list.as_array().is_some_and(|a| a.iter().any(is_this_run)))
    {
        return Some("this run already has a record or a verdict");
    }
    [&state, &state["execution"]]
        .iter()
        .any(|src| {
            STAKES_KEYS.iter().any(|k| {
                let v = &src[*k];
                !v.is_null() && !v.as_object().is_some_and(serde_json::Map::is_empty)
            })
        })
        .then_some("state.json carries risk details for the run")
}

/// Lines this run changed, for the plain case only: every listed file has a
/// tracked change, named from the repository root. `Ok(None)` outside git. Any
/// other case goes to `_size_context` in scripts/bounded_closeout.py.
fn changed_lines(
    workdir: &Path,
    explicit_range: bool,
    resolved_range: Option<&str>,
    files: &[String],
) -> Result<Option<i64>, CloseoutError> {
    let delegate =
        || CloseoutError::NeedsReconciliation("change size needs the Python measurement".into());
    let git = |args: &[&str]| -> Option<String> {
        let out = Command::new("git").arg("-C").arg(workdir).args(args).output().ok()?;
        out.status
            .success()
            .then(|| String::from_utf8_lossy(&out.stdout).into_owned())
    };
    let Some(prefix) = git(&["rev-parse", "--show-prefix"]) else {
        return Ok(None);
    };
    if files.is_empty() && !explicit_range {
        return Ok(None);
    }
    let (true, Some(range)) = (prefix.trim().is_empty(), resolved_range) else {
        return Err(delegate());
    };
    let mut total = 0;
    let mut seen = std::collections::BTreeSet::new();
    for (scope, whole) in [(range, explicit_range), ("HEAD", false)] {
        let out = git(&[
            "-c",
            "diff.autoRefreshIndex=false",
            "diff",
            "--raw",
            "--numstat",
            "-z",
            "-M",
            "--ignore-submodules=none",
            scope,
        ])
        .ok_or_else(delegate)?;
        let mut rows = out.split('\0').filter(|r| !r.is_empty());
        while let Some(row) = rows.next() {
            if let Some(raw) = row.strip_prefix(':') {
                let cols: Vec<&str> = raw.split(' ').collect();
                let submodule = cols.iter().take(2).any(|mode| *mode == "160000");
                // A deletion may be a move, or a file git no longer tracks.
                if submodule || cols.last().is_some_and(|s| s.starts_with(['R', 'D'])) {
                    return Err(delegate());
                }
                rows.next(); // the path, which the counts repeat
                continue;
            }
            let mut cols = row.splitn(3, '\t');
            let (added, removed, path) = (cols.next(), cols.next(), cols.next().unwrap_or(""));
            if whole || files.iter().any(|f| f == path) {
                seen.insert(path.to_string());
                total += [added, removed]
                    .iter()
                    .filter_map(|n| n.and_then(|n| n.parse::<i64>().ok()))
                    .sum::<i64>();
            }
        }
    }
    if files.is_empty() || !files.iter().all(|f| seen.contains(f)) {
        return Err(delegate());
    }
    Ok(Some(total))
}

fn oldest_cleared_run_key(cmap: &serde_json::Map<String, Value>, keep_key: &str) -> Option<String> {
    cmap.iter()
        .filter(|(k, _)| k.as_str() != keep_key)
        .min_by_key(|(k, v)| {
            let latest_at = v
                .as_object()
                .and_then(|rmap| {
                    rmap.values()
                        .filter_map(|rec| rec.get("at").and_then(Value::as_str))
                        .max()
                })
                .unwrap_or("");
            (latest_at.to_string(), (*k).clone())
        })
        .map(|(k, _)| k.clone())
}

/// Execute atomic bounded closeout + instant in-run Learn reflection receipt.
pub fn execute_closeout(req: CloseoutRequest) -> Result<CloseoutReceipt, CloseoutError> {
    let started = Instant::now();
    let workdir = req
        .workdir
        .canonicalize()
        .unwrap_or_else(|_| req.workdir.clone());
    let bl_dir = workdir.join(".build-loop");
    fs::create_dir_all(&bl_dir)
        .map_err(|e| CloseoutError::Runtime(format!("mkdir {}: {e}", bl_dir.display())))?;

    let run_id = match req.run_id {
        Some(raw) => {
            if !is_safe_run_id(&raw) {
                return Err(CloseoutError::Runtime(format!(
                    "invalid --run-id {raw:?}: expected 1..=128 [A-Za-z0-9._:-], leading alphanumeric, not hook_*"
                )));
            }
            raw
        }
        None => compute_run_id(&req.goal),
    };

    if bl_dir.join("owed-verification.json").exists() {
        return Err(CloseoutError::NeedsReconciliation(
            "existing owed-verification.json requires canonical reconciliation".to_string(),
        ));
    }
    if bl_dir.join("acceptance-selection.json").exists() {
        return Err(CloseoutError::NeedsReconciliation(
            "existing acceptance-selection.json requires acceptance_selector verification".to_string(),
        ));
    }
    if bl_dir.join("context-bootstrap.json").exists()
        || bl_dir.join("decisions").join(format!("{run_id}-context.json")).exists()
    {
        return Err(CloseoutError::NeedsReconciliation(
            "decision context packet requires run_close_lint decision verification".to_string(),
        ));
    }
    if has_security_reviewer_entry_for_run(&bl_dir.join("judge-decisions.json"), &run_id) {
        return Err(CloseoutError::NeedsReconciliation(
            "security-reviewer entry requires run_close_lint stranger-test check".to_string(),
        ));
    }

    if let Some(reason) = python_owned_reason(&bl_dir, &run_id) {
        return Err(CloseoutError::NeedsReconciliation(reason.to_string()));
    }

    let (resolved_range, git_files) = discover_git_changes(
        &workdir,
        req.diff_range.as_deref(),
        req.explicit_files.is_some(),
    )?;
    let mut files = req.explicit_files.unwrap_or(git_files);
    let mut once = std::collections::BTreeSet::new();
    files.retain(|f| once.insert(f.clone()));
    let checks: Vec<String> = req
        .check_commands
        .into_iter()
        .filter(|c| !c.trim().is_empty())
        .collect();

    if is_code_touching(&files) && (!req.execute_checks || checks.is_empty()) {
        return Err(CloseoutError::NeedsReconciliation(
            "code-touching bounded closeout without --execute-checks requires run_close_lint".to_string(),
        ));
    }

    let explicit_range = req.diff_range.as_deref().is_some_and(|r| !r.trim().is_empty());
    let lines = changed_lines(&workdir, explicit_range, resolved_range.as_deref(), &files)?;
    let mut context = json!({"structure": req.structure});
    if let Some(n) = lines {
        context["lines_changed"] = Value::from(n);
    }
    let profile = trigger::build_profile(&context, &files);
    let needs_auditor = req.structure == "fixed-chain" || profile.independent_review_required;

    if let Some(ref raw_v) = req.auditor_verdict {
        let trimmed = raw_v.trim().to_ascii_lowercase();
        if !matches!(trimmed.as_str(), "" | "not-run" | "none" | "pending")
            && normalize_auditor_verdict(&trimmed).is_none()
        {
            return Err(CloseoutError::Runtime(format!(
                "invalid --auditor-verdict: {raw_v}"
            )));
        }
    }
    let canonical_verdict = req
        .auditor_verdict
        .as_deref()
        .and_then(normalize_auditor_verdict);
    if canonical_verdict == Some("suggest_correction") {
        return Err(CloseoutError::NeedsReconciliation(
            "suggest_correction verdict requires partial closeout and owed reconciliation".to_string(),
        ));
    }
    let auditor_satisfied = !needs_auditor || canonical_verdict == Some("yay");

    let waiver = req
        .cross_vendor_waiver_reason
        .as_deref()
        .map(str::trim)
        .filter(|s| !s.is_empty());
    let cross_vendor_owed = profile.cross_vendor_required && waiver.is_none();

    if (needs_auditor && !auditor_satisfied) || cross_vendor_owed {
        return Err(CloseoutError::NeedsReconciliation(
            "owed verification debt requires canonical owed_verification arming".to_string(),
        ));
    }

    let state_path = bl_dir.join("state.json");

    let mut check_results = Vec::new();
    let mut checks_failed = false;
    if req.execute_checks {
        for cmd in &checks {
            let out = Command::new("/bin/sh")
                .args(["-c", cmd])
                .current_dir(&workdir)
                .output()
                .map_err(|e| CloseoutError::Runtime(format!("exec check {cmd:?}: {e}")))?;
            let rc = out.status.code().unwrap_or(1);
            let passed = out.status.success();
            if !passed {
                checks_failed = true;
            }
            check_results.push(CheckExecution {
                command: cmd.clone(),
                passed,
                returncode: rc,
            });
        }
    }

    let mut judge_entries = Vec::new();
    if let Some(v) = canonical_verdict {
        let mut entry = json!({
            "judge_id": "independent-auditor",
            "verdict": v,
            "run_id": run_id,
            "recorded_at": iso_utc_now(),
        });
        if let Some(ref rng) = resolved_range {
            entry["diff_range"] = Value::from(rng.clone());
        }
        judge_entries.push(entry);
    }

    let outcome = if checks_failed || matches!(canonical_verdict, Some("nay" | "look_again")) {
        "fail"
    } else {
        "pass"
    };

    let scope = if req.structure == "fixed-chain" && outcome == "pass" && !files.is_empty() {
        "build"
    } else {
        "none"
    };

    if !judge_entries.is_empty() {
        let jd_path = bl_dir.join("judge-decisions.json");
        let _jd_lock = FileLock::acquire_bounded(
            &bl_dir.join("judge-decisions.json.lock"),
            LOCK_TIMEOUT_MS,
        )?;
        let mut existing: Vec<Value> = fs::read_to_string(&jd_path)
            .ok()
            .and_then(|s| serde_json::from_str::<Value>(&s).ok())
            .and_then(|v| v.as_array().cloned())
            .unwrap_or_default();
        existing.extend(judge_entries.iter().cloned());
        atomic_write_json(&jd_path, &Value::Array(existing))?;
    }

    let learn_rel = format!(".build-loop/learn/{run_id}.json");
    let learn_line = format!(
        "Learn: in-run reflection recorded ({}); cross-run mining deferred to offline curator",
        req.structure
    );
    let learn_receipt_obj = json!({
        "schema": "build-loop.learn-receipt.v1",
        "run_id": run_id,
        "status": "complete",
        "mode": "in_run_reflection",
        "curator_deferred": true,
        "structure": req.structure,
        "reflection": req.reflection_note.unwrap_or_else(|| req.reason.clone()),
        "learn_line": learn_line,
        "work_orders": [],
        "recorded_at": iso_utc_now(),
    });
    atomic_write_json(&workdir.join(&learn_rel), &learn_receipt_obj)?;

    let head_commit = git_rev_parse(&workdir, "HEAD");
    let checks_executed = req.execute_checks && !checks.is_empty();
    let checks_passed = checks_executed && !checks_failed;

    let _state_lock = FileLock::acquire_bounded(&bl_dir.join("state.json.lock"), LOCK_TIMEOUT_MS)?;
    let mut state: Value = fs::read_to_string(&state_path)
        .ok()
        .and_then(|s| serde_json::from_str(&s).ok())
        .filter(|v: &Value| v.is_object())
        .unwrap_or_else(|| json!({}));

    let now_iso = iso_utc_now();
    let mut harness_obj = json!({
        "structure": req.structure,
        "reason": req.reason,
        "review_profile": profile.execution_profile,
        "review_reasons": profile.reasons,
        "cross_vendor_required": profile.cross_vendor_required,
        "checks_executed": checks_executed,
        "checks_passed": checks_passed,
    });
    if let Some(n) = lines {
        harness_obj["lines_changed"] = Value::from(n);
    }
    if !check_results.is_empty() {
        harness_obj["executed_checks"] =
            serde_json::to_value(&check_results).unwrap_or(Value::Null);
    }

    let mut run_row = json!({
        "run_id": run_id,
        "date": now_iso,
        "goal": req.goal,
        "outcome": outcome,
        "host": req.host,
        "review_scope": scope,
        "phases": {
            "execute": if checks_failed { "fail" } else { "pass" },
            "review": if outcome == "pass" { "pass" } else { "fail" },
            "learn": "complete",
        },
        "filesTouched": files,
        "diagnosticCommands": checks,
        "manualInterventions": [],
        "active_experimental_artifacts": [],
        "harness": harness_obj,
        "review_trigger": {
            "execution_profile": profile.execution_profile,
            "cross_vendor_required": profile.cross_vendor_required,
            "reasons": profile.reasons,
        },
        "learn": {
            "status": "complete",
            "mode": "in_run_reflection",
            "receipt": learn_rel,
            "learn_line": learn_line,
        },
    });
    if let Some(ref sha) = head_commit {
        run_row["commit"] = Value::from(sha.clone());
    }
    if let Some(ref rng) = resolved_range {
        run_row["diff_range"] = Value::from(rng.clone());
    }
    if !judge_entries.is_empty() {
        run_row["judge_decisions"] = Value::Array(judge_entries);
        run_row["auditor_status"] = Value::from("ran:dispatched-agent");
    }

    {
        let obj = state.as_object_mut().expect("state is object");
        if let Some(w) = waiver {
            let cleared = obj
                .entry("review_cleared_verifiers")
                .or_insert_with(|| json!({}));
            if !cleared.is_object() {
                *cleared = json!({});
            }
            if let Some(cmap) = cleared.as_object_mut() {
                let run_entry = cmap.entry(run_id.clone()).or_insert_with(|| json!({}));
                if !run_entry.is_object() {
                    *run_entry = json!({});
                }
                if let Some(rmap) = run_entry.as_object_mut() {
                    rmap.insert(
                        "cross-vendor-audit".to_string(),
                        json!({
                            "at": now_iso,
                            "reason": w,
                            "diff_range": resolved_range.clone().unwrap_or_default(),
                        }),
                    );
                }
                while cmap.len() > CLEARED_RUN_CAP {
                    if let Some(oldest_key) = oldest_cleared_run_key(cmap, &run_id) {
                        cmap.remove(&oldest_key);
                    } else {
                        break;
                    }
                }
            }
        }
        if let Some(existing_runs) = obj.get("runs").cloned() {
            if !existing_runs.is_array() {
                obj.entry("runs_legacy").or_insert(existing_runs);
                obj.insert("runs".to_string(), Value::Array(Vec::new()));
            }
        }
        let runs = obj
            .entry("runs")
            .or_insert_with(|| Value::Array(Vec::new()));
        let arr = runs.as_array_mut().unwrap();
        if let Some(existing_row) = arr
            .iter_mut()
            .rev()
            .find(|r| r.get("run_id").and_then(Value::as_str) == Some(run_id.as_str()))
        {
            if let (Some(dst), Some(src)) = (existing_row.as_object_mut(), run_row.as_object()) {
                for (k, v) in src {
                    if (k == "manualInterventions" || k == "active_experimental_artifacts")
                        && v.as_array().is_some_and(Vec::is_empty)
                        && dst.contains_key(k)
                    {
                        continue;
                    }
                    dst.insert(k.clone(), v.clone());
                }
            } else {
                *existing_row = run_row;
            }
        } else {
            arr.push(run_row);
        }
    }

    atomic_write_json(&state_path, &state)?;

    let lint_status = if checks_failed {
        "failed_checks"
    } else {
        "recorded"
    };

    Ok(CloseoutReceipt {
        run_id,
        outcome: outcome.to_string(),
        structure: req.structure,
        scope: scope.to_string(),
        files_touched: files,
        execution_profile: profile.execution_profile,
        cross_vendor_required: profile.cross_vendor_required,
        learn_status: "complete".to_string(),
        learn_receipt: learn_rel,
        lint_status: lint_status.to_string(),
        elapsed_ms: (started.elapsed().as_secs_f64() * 1000.0 * 100.0).round() / 100.0,
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn direct_and_fixed_chain_closeout_write_valid_state_and_learn_receipt() {
        let tmp = std::env::temp_dir().join(format!("bl-wf-test-{}", std::process::id()));
        let _ = fs::remove_dir_all(&tmp);
        fs::create_dir_all(&tmp).unwrap();

        let r1 = execute_closeout(CloseoutRequest {
            workdir: tmp.clone(),
            structure: "direct".into(),
            goal: "Fix typo in helper".into(),
            reason: "Single bounded file".into(),
            host: "claude_code".into(),
            run_id: Some("run_test_direct".into()),
            diff_range: None,
            explicit_files: Some(vec!["src/helper.py".into()]),
            check_commands: vec!["true".into()],
            execute_checks: true,
            auditor_verdict: None,
            cross_vendor_waiver_reason: None,
            reflection_note: None,
        })
        .unwrap();
        assert_eq!(r1.outcome, "pass");
        assert_eq!(r1.execution_profile, "skip");
        assert_eq!(r1.lint_status, "recorded");
        assert_eq!(r1.learn_status, "complete");
        assert!(tmp.join(&r1.learn_receipt).is_file());

        let r2 = execute_closeout(CloseoutRequest {
            workdir: tmp.clone(),
            structure: "fixed-chain".into(),
            goal: "Two-file feature".into(),
            reason: "Known step order".into(),
            host: "codex".into(),
            run_id: Some("run_test_chain".into()),
            diff_range: Some(
                "0000000000000000000000000000000000000001..0000000000000000000000000000000000000002"
                    .into(),
            ),
            explicit_files: Some(vec!["src/a.py".into(), "src/b.py".into()]),
            check_commands: vec!["true".into()],
            execute_checks: true,
            auditor_verdict: Some("approve".into()),
            cross_vendor_waiver_reason: None,
            reflection_note: Some("Verified chain integration".into()),
        })
        .unwrap();
        assert_eq!(r2.outcome, "pass");
        assert_eq!(r2.scope, "build");
        assert_eq!(r2.lint_status, "recorded");

        // Unexecuted check on code-touching file returns NeedsReconciliation rather
        // than fabricating `recorded`.
        let r3 = execute_closeout(CloseoutRequest {
            workdir: tmp.clone(),
            structure: "direct".into(),
            goal: "Touch code without running checks".into(),
            reason: "Single file".into(),
            host: "claude_code".into(),
            run_id: Some("run_unexecuted".into()),
            diff_range: None,
            explicit_files: Some(vec!["src/helper.py".into()]),
            check_commands: vec!["true".into()],
            execute_checks: false,
            auditor_verdict: None,
            cross_vendor_waiver_reason: None,
            reflection_note: None,
        });
        assert!(matches!(r3, Err(CloseoutError::NeedsReconciliation(_))));

        // Rejects empty and `hook_*` run_ids.
        assert!(!is_safe_run_id(""));
        assert!(!is_safe_run_id("hook_trace_123"));
        assert!(is_safe_run_id("run_20261130_abcdef12"));

        // `suggest_correction` on direct run delegates for partial/owed reconciliation.
        let r4 = execute_closeout(CloseoutRequest {
            workdir: tmp.clone(),
            structure: "direct".into(),
            goal: "Direct with suggest_correction".into(),
            reason: "Single file".into(),
            host: "claude_code".into(),
            run_id: Some("run_suggest".into()),
            diff_range: None,
            explicit_files: Some(vec!["src/helper.py".into()]),
            check_commands: vec!["true".into()],
            execute_checks: true,
            auditor_verdict: Some("suggest_correction".into()),
            cross_vendor_waiver_reason: None,
            reflection_note: None,
        });
        assert!(matches!(r4, Err(CloseoutError::NeedsReconciliation(_))));

        // Decision context packet (`context-bootstrap.json`) delegates to `run_close_lint`.
        fs::write(tmp.join(".build-loop/context-bootstrap.json"), "{}").unwrap();
        let r5 = execute_closeout(CloseoutRequest {
            workdir: tmp.clone(),
            structure: "direct".into(),
            goal: "Direct with decision context".into(),
            reason: "Single file".into(),
            host: "claude_code".into(),
            run_id: Some("run_ctx_boot".into()),
            diff_range: None,
            explicit_files: Some(vec!["src/helper.py".into()]),
            check_commands: vec!["true".into()],
            execute_checks: true,
            auditor_verdict: None,
            cross_vendor_waiver_reason: None,
            reflection_note: None,
        });
        assert!(matches!(r5, Err(CloseoutError::NeedsReconciliation(_))));

        // Oldest-timestamp eviction never evicts the newly recorded run_id.
        let mut cmap = serde_json::Map::new();
        cmap.insert(
            "zzz_oldest".into(),
            json!({"cross-vendor-audit": {"at": "2026-01-01T00:00:00Z"}}),
        );
        cmap.insert(
            "aaa_newest".into(),
            json!({"cross-vendor-audit": {"at": "2026-11-30T00:00:00Z"}}),
        );
        assert_eq!(
            oldest_cleared_run_key(&cmap, "aaa_newest").as_deref(),
            Some("zzz_oldest")
        );

        let _ = fs::remove_dir_all(&tmp);
    }
}
