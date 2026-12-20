// SPDX-License-Identifier: Apache-2.0
use crate::{investigate, Result};
use serde_json::{json, Value};
use std::{fs, io::Write, path::Path};

fn save(dir: &Path, name: &str, data: &Value) -> Result<()> {
    let tmp = dir.join(format!(".health-{}.tmp", std::process::id()));
    fs::File::create_new(&tmp)?.write_all(&serde_json::to_vec_pretty(data)?)?;
    fs::rename(tmp, dir.join(name))?;
    Ok(())
}

pub fn publish(store: &Path, dir: &Path, report: &Value) -> Result<()> {
    let home = std::env::var_os("HOME").map(std::path::PathBuf::from);
    let mut full = report.clone();
    full["investigation"] = investigate::run(store, home.as_deref(), report);
    save(dir, "latest.json", &full)?;
    if std::env::var_os("BL_MEMORY_HEALTH_NOTIFY").as_deref() == Some(std::ffi::OsStr::new("1")) {
        deliver(dir, &full, notify)?;
    }
    Ok(())
}

fn deliver(dir: &Path, r: &Value, send: impl FnOnce(&str) -> Result<()>) -> Result<()> {
    let last = fs::read(dir.join("delivered.json"))
        .ok()
        .and_then(|s| serde_json::from_slice::<Value>(&s).ok());
    let i = &r["investigation"];
    let active = r["alerts"].as_array().is_some_and(|a| !a.is_empty());
    let key = if active {
        json!([
            r["alerts"],
            i["codex_guidance"],
            i["claude_guidance"],
            i["journal_entries"].as_u64().map(|n| n > 0)
        ])
    } else {
        json!([])
    };
    if last.as_ref() == Some(&key) || (!active && last.is_none()) {
        return Ok(());
    }
    send(i["update"].as_str().ok_or("missing investigation")?)?;
    save(dir, "delivered.json", &key)
}

#[cfg(target_os = "macos")]
fn notify(message: &str) -> Result<()> {
    // Pass aggregate text as an argument, never as executable script text.
    let status = std::process::Command::new("/usr/bin/osascript")
        .args([
            "-e",
            "on run argv",
            "-e",
            r#"display notification (item 1 of argv) with title "Build Loop Memory""#,
            "-e",
            "end run",
            message,
        ])
        .status()?;
    if !status.success() {
        return Err("local notification failed".into());
    }
    Ok(())
}
#[cfg(not(target_os = "macos"))]
fn notify(message: &str) -> Result<()> {
    eprintln!("{message}");
    Ok(())
}

#[test]
fn investigate_before_delivery_and_retry_failed_notification() {
    let dir = std::env::temp_dir().join(format!("bl-alert-{}", std::process::id()));
    fs::create_dir(&dir).unwrap();
    fs::create_dir(dir.join("indexes")).unwrap();
    fs::write(
        dir.join("indexes/updates.jsonl"),
        "{\"ts\":\"2026-12-02T00:00:00Z\"}\n",
    )
    .unwrap();
    let mut r = json!({"alerts":["search_volume_down_over_30_percent"],"current_start":"2026-11-19","end_exclusive":"2026-12-19","previous":{"searches":163},"current":{"searches":10,"zero_results":0}});
    r["investigation"] = investigate::run(&dir, None, &r);
    assert!(deliver(&dir, &r, |_| Err("offline".into())).is_err());
    deliver(&dir, &r, |s| {
        assert!(s.contains("163 to 10") && s.contains("Capture continued"));
        Ok(())
    })
    .unwrap();
    deliver(&dir, &r, |_| panic!("duplicate")).unwrap();
    r["alerts"] = json!([]);
    r["investigation"] = investigate::run(&dir, None, &r);
    deliver(&dir, &r, |s| {
        assert!(s.contains("No active"));
        Ok(())
    })
    .unwrap();
    fs::remove_dir_all(dir).unwrap();
}
