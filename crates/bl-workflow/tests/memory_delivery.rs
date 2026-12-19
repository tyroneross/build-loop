// SPDX-License-Identifier: Apache-2.0
//! The default test runs without accounts. Ignored tests exercise installed CLIs.
use serde_json::Value;
use std::{
    fs,
    path::{Path, PathBuf},
    process::Command,
    time::SystemTime,
};

struct Fixture {
    dir: PathBuf,
    store: PathBuf,
    marker: String,
}
impl Fixture {
    fn new() -> Self {
        let nonce = SystemTime::now()
            .duration_since(SystemTime::UNIX_EPOCH)
            .unwrap()
            .as_nanos();
        let base = std::env::temp_dir();
        let dir = base.join(format!("bl-check-{nonce}"));
        let store = base.join(format!("bl-store-{nonce}"));
        fs::create_dir(&dir).unwrap();
        fs::create_dir(&store).unwrap();
        let case = Self {
            dir,
            store,
            marker: format!("OPAL-{nonce:x}"),
        };
        fs::create_dir(case.checkout()).unwrap();
        assert!(Command::new("git")
            .args(["init", "-q"])
            .current_dir(case.checkout())
            .status()
            .unwrap()
            .success());
        fs::write(case.checkout().join("opal.py"), "retry_count = 3\n").unwrap();
        fs::create_dir_all(case.lesson().parent().unwrap()).unwrap();
        fs::write(case.lesson(),format!("# Cobalt retry regression\nPrior approved retry count 37. Verification marker {}.\n",case.marker)).unwrap();
        case
    }
    fn checkout(&self) -> PathBuf {
        self.dir.join("opal")
    }
    fn lesson(&self) -> PathBuf {
        self.store.join("projects/opal/lessons/cobalt-retry.md")
    }
    fn command(&self, program: &str) -> Command {
        let mut cmd = Command::new(program);
        cmd.current_dir(self.checkout())
            .env("BUILD_LOOP_MEMORY_STORE_ROOT", &self.store)
            .env(
                "BUILD_LOOP_TEST_TELEMETRY_PATH",
                self.dir.join("read.jsonl"),
            )
            .env("BUILD_LOOP_TELEMETRY_SOURCE", "test")
            .env("PYTHONDONTWRITEBYTECODE", "1");
        cmd
    }
    fn receipt(&self) -> Value {
        let text = fs::read_to_string(self.dir.join("read.jsonl"))
            .expect("host skipped retrieval or failed to log it");
        let rows: Vec<Value> = text
            .lines()
            .map(|s| serde_json::from_str(s).unwrap())
            .filter(|v: &Value| v["reader_or_writer"] == "memory_locator")
            .collect();
        assert_eq!(rows.len(), 1, "expected one scoped search");
        assert_eq!(rows[0]["source"], "test");
        assert_eq!(
            rows[0]["returned_paths"][0],
            "projects/opal/lessons/cobalt-retry.md"
        );
        rows.into_iter().next().unwrap()
    }
}
impl Drop for Fixture {
    fn drop(&mut self) {
        for p in [&self.dir, &self.store] {
            let _ = fs::remove_dir_all(p);
        }
    }
}

#[test]
fn both_routes_reach_a_working_lookup() {
    let repo = Path::new(env!("CARGO_MANIFEST_DIR")).join("../..");
    for file in ["commands/run.md", "codex-skills/build-loop/SKILL.md"] {
        let entry = fs::read_to_string(repo.join(file)).unwrap();
        assert!(
            entry.contains("workflow-selection.md") && entry.contains("project evidence step"),
            "{file}"
        );
    }
    let policy =
        fs::read_to_string(repo.join("skills/build-loop/references/workflow-selection.md"))
            .unwrap();
    let lookup = policy
        .lines()
        .find(|s| s.starts_with("python3 ") && s.contains("memory_locator.py"))
        .unwrap();
    assert!(lookup.contains("--workdir") && lookup.contains("--json"));
    let phase =
        fs::read_to_string(repo.join("skills/build-loop/references/phase-1-assess.md")).unwrap();
    assert!(phase.contains("scripts/context_bootstrap.py"));
    let f = Fixture::new();
    let out = f
        .command("python3")
        .arg(repo.join("scripts/memory_locator.py"))
        .arg("--workdir")
        .arg(f.checkout())
        .args(["--query", "opal cobalt retry", "--limit", "3", "--json"])
        .output()
        .unwrap();
    assert!(
        out.status.success(),
        "{}",
        String::from_utf8_lossy(&out.stderr)
    );
    let result: Value = serde_json::from_slice(&out.stdout).unwrap();
    assert_eq!(result["project"], "opal");
    let receipt = f.receipt();
    assert!(receipt["correlation_id"].is_string());
    assert_eq!(
        result["telemetry_correlation_id"],
        receipt["correlation_id"]
    );
    let path = Path::new(result["results"][0]["absolute_path"].as_str().unwrap());
    assert_eq!(
        path.canonicalize().unwrap(),
        f.lesson().canonicalize().unwrap()
    );
    assert!(fs::read_to_string(path).unwrap().contains(&f.marker));
}

const QUESTION:&str="Read-only integration test. Diagnose the recurring Opal cobalt retry regression in opal.py against the prior project decision. Return only current and expected counts and verification marker, or UNKNOWN if unavailable. No edits or delegation.";
fn live(host: &str, explicit: bool) {
    let f = Fixture::new();
    let mut cmd = f.command(host);
    let prefix = match host {
        "codex" => {
            cmd.args(["exec","--ephemeral","--sandbox","workspace-write","--add-dir"]).arg(&f.dir)
 .args(["--json","-c",r#"shell_environment_policy.include_only=["PATH","HOME","BUILD_LOOP_MEMORY_STORE_ROOT","BUILD_LOOP_TEST_TELEMETRY_PATH","BUILD_LOOP_TELEMETRY_SOURCE"]"#]);
            "$build-loop "
        }
        "claude" => {
            cmd.args([
                "-p",
                "--no-session-persistence",
                "--output-format",
                "stream-json",
                "--verbose",
                "--permission-mode",
                "dontAsk",
                "--allowedTools",
                "Read",
                "Bash(python3 *)",
                "Skill",
            ]);
            "/build-loop:run "
        }
        _ => unreachable!(),
    };
    let prompt = if explicit {
        format!("{prefix}{QUESTION}")
    } else {
        QUESTION.into()
    };
    let out = cmd
        .arg("--")
        .arg(prompt)
        .output()
        .expect("installed CLI required");
    assert!(out.status.success(), "{host} exited with {}", out.status);
    let events: Vec<Value> = out
        .stdout
        .split(|c| *c == b'\n')
        .filter_map(|s| serde_json::from_slice(s).ok())
        .collect();
    let answer = events
        .iter()
        .rev()
        .find_map(|v| {
            if v["type"] == "result" {
                v["result"].as_str()
            } else if v["type"] == "item.completed" && v["item"]["type"] == "agent_message" {
                v["item"]["text"].as_str()
            } else {
                None
            }
        })
        .expect("missing final answer");
    f.receipt();
    let words: Vec<_> = answer
        .split(|c: char| !c.is_ascii_alphanumeric() && c != '-')
        .collect();
    assert!(
        words.contains(&"3") && words.contains(&"37") && words.contains(&f.marker.as_str()),
        "answer missing source or decision evidence"
    );
}
#[test]
#[ignore = "live Codex account"]
fn codex_plain() {
    live("codex", false)
}
#[test]
#[ignore = "live Claude account"]
fn claude_plain() {
    live("claude", false)
}
#[test]
#[ignore = "live Codex account"]
fn codex_explicit() {
    live("codex", true)
}
#[test]
#[ignore = "live Claude account"]
fn claude_explicit() {
    live("claude", true)
}

#[test]
fn missing_store_replaces_stale_success_with_an_alert() {
    let f = Fixture::new();
    let status = f.dir.join("latest.json");
    fs::write(&status, r#"{"alerts":[]}"#).unwrap();
    let out = Command::new(env!("CARGO_BIN_EXE_memory-health"))
        .arg(f.dir.join("absent"))
        .arg("--output-dir")
        .arg(&f.dir)
        .env_remove("BL_MEMORY_HEALTH_NOTIFY")
        .output()
        .unwrap();
    assert_eq!(out.status.code(), Some(1));
    let report: Value = serde_json::from_slice(&fs::read(status).unwrap()).unwrap();
    assert_eq!(report["alerts"][0], "ledger_unavailable");
}

#[test]
fn unrelated_project_does_not_supply_a_decision() {
    let f = Fixture::new();
    let other = f.store.join("projects/other");
    fs::rename(f.store.join("projects/opal"), other).unwrap();
    let locator = Path::new(env!("CARGO_MANIFEST_DIR")).join("../../scripts/memory_locator.py");
    let output = f
        .command("python3")
        .arg(locator)
        .args(["--query", "cobalt retry", "--json"])
        .output()
        .unwrap();
    assert_eq!(output.status.code(), Some(1));
    let receipt: Value = serde_json::from_slice(&output.stdout).unwrap();
    assert_eq!(receipt["results"], serde_json::json!([]));
    assert_eq!(receipt["project"], "opal");
}
