// SPDX-FileCopyrightText: 2025-2026 Tyrone Ross, Jr <46267523+tyroneross@users.noreply.github.com>
// SPDX-License-Identifier: Apache-2.0
//! CLI subcommands for `bl-workflow`:
//! - `bl review-trigger [--context <path>] [--changed-file <path>...] [--lines-changed <n>] [--json]`
//! - `bl closeout --structure <direct|fixed-chain> --goal <g> --reason <r> [options]`

use bl_workflow::closeout::{execute_closeout, CloseoutError, CloseoutRequest};
use bl_workflow::trigger::{apply_lines_changed_override, build_profile};
use serde_json::{json, Value};
use std::fs;
use std::path::{Path, PathBuf};
use std::process::Command;

fn load_context(explicit: Option<&str>) -> Result<Value, String> {
    if let Some(path) = explicit {
        let raw = fs::read_to_string(path)
            .map_err(|e| format!("failed to read context JSON: {e}"))?;
        let val: Value = serde_json::from_str(&raw)
            .map_err(|e| format!("failed to read context JSON: {e}"))?;
        if !val.is_object() {
            return Err("context JSON must be an object".to_string());
        }
        return Ok(val);
    }
    let default = Path::new(".build-loop/state.json");
    if !default.exists() {
        return Ok(json!({}));
    }
    match fs::read_to_string(default)
        .ok()
        .and_then(|s| serde_json::from_str::<Value>(&s).ok())
    {
        Some(v) if v.is_object() => Ok(v),
        _ => {
            eprintln!("warning: ignoring unreadable default .build-loop/state.json");
            Ok(json!({}))
        }
    }
}

pub fn review_trigger_main(args: &[String]) -> i32 {
    let mut context_path: Option<String> = None;
    let mut changed_files: Vec<String> = Vec::new();
    let mut lines_changed: Option<i64> = None;

    let mut i = 0;
    while i < args.len() {
        let arg = &args[i];
        if arg == "--json" {
            i += 1;
            continue;
        }
        if let Some(v) = arg.strip_prefix("--context=") {
            context_path = Some(v.to_string());
            i += 1;
            continue;
        }
        if arg == "--context" {
            let Some(v) = args.get(i + 1) else {
                eprintln!("--context requires a value");
                return 2;
            };
            context_path = Some(v.clone());
            i += 2;
            continue;
        }
        if let Some(v) = arg.strip_prefix("--changed-file=") {
            changed_files.push(v.to_string());
            i += 1;
            continue;
        }
        if arg == "--changed-file" {
            let Some(v) = args.get(i + 1) else {
                eprintln!("--changed-file requires a value");
                return 2;
            };
            changed_files.push(v.clone());
            i += 2;
            continue;
        }
        if let Some(v) = arg.strip_prefix("--lines-changed=") {
            match v.parse::<i64>() {
                Ok(n) => lines_changed = Some(n),
                Err(_) => {
                    eprintln!("invalid --lines-changed value: {v}");
                    return 2;
                }
            }
            i += 1;
            continue;
        }
        if arg == "--lines-changed" {
            let Some(v) = args.get(i + 1) else {
                eprintln!("--lines-changed requires an integer");
                return 2;
            };
            match v.parse::<i64>() {
                Ok(n) => lines_changed = Some(n),
                Err(_) => {
                    eprintln!("invalid --lines-changed value: {v}");
                    return 2;
                }
            }
            i += 2;
            continue;
        }
        if arg.starts_with('-') {
            return bl_contract::FALLBACK_EXIT;
        }
        eprintln!("unknown argument: {arg}");
        return 2;
    }

    let mut context = match load_context(context_path.as_deref()) {
        Ok(c) => c,
        Err(msg) => {
            eprintln!("{msg}");
            return 1;
        }
    };
    if let Some(lines) = lines_changed {
        apply_lines_changed_override(&mut context, lines);
    }
    let profile = build_profile(&context, &changed_files);
    match serde_json::to_string_pretty(&profile) {
        Ok(out) => {
            println!("{out}");
            0
        }
        Err(e) => {
            eprintln!("serialize error: {e}");
            1
        }
    }
}

pub fn closeout_main(args: &[String]) -> i32 {
    let mut workdir = PathBuf::from(".");
    let mut structure: Option<String> = None;
    let mut goal: Option<String> = None;
    let mut reason: Option<String> = None;
    let mut host = "claude_code".to_string();
    let mut run_id: Option<String> = None;
    let mut diff_range: Option<String> = None;
    let mut explicit_files: Vec<String> = Vec::new();
    let mut saw_file_flag = false;
    let mut check_commands: Vec<String> = Vec::new();
    let mut execute_checks = false;
    let mut auditor_verdict: Option<String> = None;
    let mut cross_vendor_waiver: Option<String> = None;
    let mut reflection_note: Option<String> = None;
    let mut emit_json = false;

    let mut i = 0;
    while i < args.len() {
        let arg = &args[i];
        let (flag, inline) = match arg.split_once('=') {
            Some((f, v)) if f.starts_with("--") => (f, Some(v.to_string())),
            _ => (arg.as_str(), None),
        };
        let take_val = |idx: &mut usize| -> Result<String, i32> {
            if let Some(v) = inline.clone() {
                *idx += 1;
                Ok(v)
            } else if let Some(v) = args.get(*idx + 1) {
                *idx += 2;
                Ok(v.clone())
            } else {
                eprintln!("{flag} requires a value");
                Err(2)
            }
        };

        match flag {
            "--json" => {
                emit_json = true;
                i += 1;
            }
            "--execute-checks" => {
                execute_checks = true;
                i += 1;
            }
            "--workdir" => match take_val(&mut i) {
                Ok(v) => workdir = PathBuf::from(v),
                Err(rc) => return rc,
            },
            "--structure" => match take_val(&mut i) {
                Ok(v) if v == "direct" || v == "fixed-chain" => structure = Some(v),
                Ok(v) => {
                    eprintln!("invalid --structure {v}; expected direct or fixed-chain");
                    return 2;
                }
                Err(rc) => return rc,
            },
            "--goal" => match take_val(&mut i) {
                Ok(v) => goal = Some(v),
                Err(rc) => return rc,
            },
            "--reason" => match take_val(&mut i) {
                Ok(v) => reason = Some(v),
                Err(rc) => return rc,
            },
            "--host" => match take_val(&mut i) {
                Ok(v) => host = v,
                Err(rc) => return rc,
            },
            "--run-id" => match take_val(&mut i) {
                Ok(v) => run_id = Some(v),
                Err(rc) => return rc,
            },
            "--diff-range" => match take_val(&mut i) {
                Ok(v) => diff_range = Some(v),
                Err(rc) => return rc,
            },
            "--file" => match take_val(&mut i) {
                Ok(v) => {
                    saw_file_flag = true;
                    explicit_files.push(v);
                }
                Err(rc) => return rc,
            },
            "--check-cmd" => match take_val(&mut i) {
                Ok(v) => check_commands.push(v),
                Err(rc) => return rc,
            },
            "--auditor-verdict" => match take_val(&mut i) {
                Ok(v) => auditor_verdict = Some(v),
                Err(rc) => return rc,
            },
            "--cross-vendor-waiver-reason" => match take_val(&mut i) {
                Ok(v) => cross_vendor_waiver = Some(v),
                Err(rc) => return rc,
            },
            "--reflection" => match take_val(&mut i) {
                Ok(v) => reflection_note = Some(v),
                Err(rc) => return rc,
            },
            _ => {
                if arg.starts_with('-') {
                    return bl_contract::FALLBACK_EXIT;
                }
                eprintln!("unknown option: {arg}");
                return 2;
            }
        }
    }

    let (Some(structure), Some(goal), Some(reason)) = (structure, goal, reason) else {
        eprintln!("--structure, --goal, and --reason are required");
        return 2;
    };

    let req = CloseoutRequest {
        workdir,
        structure,
        goal,
        reason,
        host,
        run_id,
        diff_range,
        explicit_files: saw_file_flag.then_some(explicit_files),
        check_commands,
        execute_checks,
        auditor_verdict,
        cross_vendor_waiver_reason: cross_vendor_waiver,
        reflection_note,
    };

    match execute_closeout(req) {
        Ok(receipt) => {
            if emit_json {
                println!(
                    "{}",
                    serde_json::to_string_pretty(&receipt).unwrap_or_else(|_| "{}".into())
                );
            } else {
                println!(
                    "[{}] {} outcome={} profile={} learn={} lint={} ({}ms)",
                    receipt.structure,
                    receipt.run_id,
                    receipt.outcome,
                    receipt.execution_profile,
                    receipt.learn_status,
                    receipt.lint_status,
                    receipt.elapsed_ms
                );
            }
            if receipt.outcome == "fail" {
                1
            } else {
                0
            }
        }
        Err(CloseoutError::NeedsReconciliation(_)) => {
            if std::env::var("BL_FROM_BOUNDED_CLOSEOUT").ok().as_deref() == Some("1") {
                return bl_contract::FALLBACK_EXIT;
            }
            if let Some(script) = locate_bounded_closeout_script() {
                if let Ok(status) = Command::new("python3")
                    .arg(&script)
                    .args(args)
                    .env("BUILD_LOOP_NATIVE_HOOKS", "off")
                    .status()
                {
                    return status.code().unwrap_or(1);
                }
            }
            bl_contract::FALLBACK_EXIT
        }
        Err(CloseoutError::LockTimeout(err)) => {
            eprintln!("{}", json!({"error": err}));
            2
        }
        Err(CloseoutError::Runtime(err)) => {
            eprintln!("{}", json!({"error": err}));
            1
        }
    }
}

fn locate_bounded_closeout_script() -> Option<PathBuf> {
    if let Ok(exe) = std::env::current_exe() {
        for anc in exe.ancestors().skip(1) {
            let cand = anc.join("scripts/bounded_closeout.py");
            if cand.is_file() {
                return Some(cand);
            }
        }
    }
    for var in ["CLAUDE_PLUGIN_ROOT", "CLAUDE_PROJECT_DIR"] {
        if let Ok(root) = std::env::var(var) {
            let cand = Path::new(&root).join("scripts/bounded_closeout.py");
            if cand.is_file() {
                return Some(cand);
            }
        }
    }
    None
}
