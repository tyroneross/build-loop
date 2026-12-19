// SPDX-License-Identifier: Apache-2.0
//! Cross-check a triggered alert against independent local evidence before delivery.
use chrono::DateTime;
use serde_json::{json, Value};
use std::{
    fs,
    io::{self, BufRead, BufReader},
    path::Path,
};

fn journal(store: &Path, start: &str, end: &str) -> io::Result<(usize, usize)> {
    let file = fs::File::open(store.join("indexes/updates.jsonl"))?;
    let (mut count, mut invalid) = (0, 0);
    for line in BufReader::new(file).split(b'\n') {
        let bytes = line?;
        if bytes.is_empty() {
            continue;
        }
        let ts = serde_json::from_slice::<Value>(&bytes)
            .ok()
            .and_then(|r| DateTime::parse_from_rfc3339(r["ts"].as_str()?).ok());
        if let Some(t) = ts {
            let date = t.to_utc().date_naive().to_string();
            if date.as_str() >= start && date.as_str() < end {
                count += 1
            }
        } else {
            invalid += 1
        }
    }
    Ok((count, invalid))
}

fn guidance(home: Option<&Path>, path: &str) -> &'static str {
    match home.and_then(|p| fs::read_to_string(p.join(path)).ok()) {
        Some(text) if text.contains("memory_locator.py") && text.contains("--workdir") => "present",
        Some(_) => "missing",
        None => "unavailable",
    }
}

pub fn run(store: &Path, home: Option<&Path>, r: &Value) -> Value {
    let alerts = r["alerts"].as_array().expect("monitor supplies alerts");
    if alerts.is_empty() {
        return json!({"update":"No active memory health alerts."});
    }
    let has = |name: &str| alerts.iter().any(|v| v == name);
    let codex = guidance(home, ".codex/AGENTS.md");
    let claude = guidance(home, ".claude/CLAUDE.md");
    let mut notes = Vec::new();
    let cur = &r["current"];
    let updates = r["current_start"]
        .as_str()
        .and_then(|s| journal(store, s, r["end_exclusive"].as_str()?).ok());
    if has("ledger_unavailable") {
        notes.push("Cannot read telemetry. Check the store path and permissions.".to_string());
    } else {
        if has("invalid_ledger_rows") {
            notes.push(format!(
                "{} invalid ledger rows. Inspect the writer.",
                r["malformed_rows_in_ledger"]
            ))
        }
        if has("no_runtime_data") {
            notes.push("No runtime data. Check telemetry delivery.".into())
        }
        if has("three_write_days_without_search") {
            notes.push(format!(
                "{} write days since a search.",
                cur["write_days_since_search"]
            ))
        }
        if has("search_p95_above_2s") {
            notes.push(format!("Slow searches. P95 {} ms.", cur["p95_ms"]))
        }
        if has("search_volume_down_over_30_percent") {
            notes.push(format!(
                "Searches fell from {} to {}. {} empty results.",
                r["previous"]["searches"], cur["searches"], cur["zero_results"]
            ));
        }
        if has("no_linked_effects") {
            notes.push("No linked outcomes.".into())
        }
        match updates {
            Some((n, _)) if n > 0 => {
                notes.push(format!("Capture continued with {n} journal entries."))
            }
            Some(_) => notes.push("No matching journal activity.".into()),
            None => notes.push("Write journal unavailable.".into()),
        }
    }
    if codex != "present" || claude != "present" {
        notes.insert(
            0,
            format!("Lookup guidance is {codex} for Codex and {claude} for Claude."),
        );
    } else if has("search_volume_down_over_30_percent") || has("three_write_days_without_search") {
        notes.push(format!("Search days changed from {} to {}. Both hosts retain lookup guidance. Invocation and logging remain unverified.",r["previous"]["search_days"],cur["search_days"]));
    }
    json!({"update":notes.join(" "),"codex_guidance":codex,"claude_guidance":claude,
        "journal_entries":updates.map(|v|v.0),"invalid_journal_rows":updates.map(|v|v.1)})
}
