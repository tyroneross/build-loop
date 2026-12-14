// SPDX-License-Identifier: Apache-2.0
//! Parity: `bl hook post-edit-architecture` against `hooks/pre-edit-architecture.sh`.
//!
//! Each case builds two identical fixture plugin roots, runs the script in one
//! and the binary in the other on the same stdin, and compares exit code,
//! stdout/stderr, and every observable side effect: the freshness marker, the
//! detached `build_native.py` call, and the detached runner call (its argv and
//! the payload file's bytes, mode and process-group leadership). The runner and
//! `build_native.py` are recording stubs. Detached jobs are waited on with
//! generous polling, never a tight deadline.

use std::collections::BTreeMap;
use std::fs;
use std::io::Write;
use std::path::{Path, PathBuf};
use std::process::{Command, Stdio};
use std::sync::atomic::{AtomicUsize, Ordering};
use std::time::{Duration, Instant};

static NEXT: AtomicUsize = AtomicUsize::new(0);

const RUNNER_STUB: &str = r#"import json, os, sys
a = sys.argv[1:]
d = dict(zip(a[0::2], a[1::2]))
p = d["--payload"]
text = open(p, "rb").read().decode("utf-8", "replace")
rec = {"workdir": d["--workdir"], "payload": text, "dir": os.path.dirname(p),
       "name": os.path.basename(p)[:12], "mode": oct(os.stat(p).st_mode & 0o777),
       "own_group": os.getpgrp() == os.getpid(), "argc": len(a)}
os.unlink(p)
root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
os.makedirs(root + "/records", exist_ok=True)
tmp = root + "/records/.tmp%d" % os.getpid()
open(tmp, "w").write(json.dumps(rec, sort_keys=True))
os.rename(tmp, root + "/records/r%d" % os.getpid())
"#;

const BUILD_STUB: &str = r#"import os, sys
root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
args = [os.path.normpath(x) for x in sys.argv[1:]]
open(root + "/.native-call.tmp", "w").write(" ".join(args))
os.rename(root + "/.native-call.tmp", root + "/native-call")
"#;

struct Fixture {
    root: PathBuf,
}

impl Fixture {
    fn new(bin: &Path) -> Self {
        let root = std::env::temp_dir().join(format!(
            "bl-postarch-{}-{}", std::process::id(), NEXT.fetch_add(1, Ordering::SeqCst)));
        for d in ["hooks", "scripts", "bin/native", "proj", "tmp"] {
            fs::create_dir_all(root.join(d)).unwrap();
        }
        let repo = Path::new(env!("CARGO_MANIFEST_DIR")).join("../..");
        fs::copy(repo.join("hooks/pre-edit-architecture.sh"), root.join("hooks/pre-edit-architecture.sh")).unwrap();
        fs::write(root.join("hooks/_arch_pre_edit_bg.py"), RUNNER_STUB).unwrap();
        fs::write(root.join("hooks/_arch_scan_bg.py"), "").unwrap();
        fs::write(root.join("scripts/architecture_freshness.py"), "").unwrap();
        fs::write(root.join("scripts/build_native.py"), BUILD_STUB).unwrap();
        fs::copy(bin, root.join("bin/native/bl")).unwrap();
        Self { root }
    }
    fn with_file_map(&self) {
        let d = self.root.join("proj/.build-loop/architecture");
        fs::create_dir_all(&d).unwrap();
        fs::write(d.join("file_map.json"), r#"{"files":{"src/a.py":{}}}"#).unwrap();
    }
    fn file_map_in(&self, dir: &str) {
        let d = self.root.join(dir).join(".build-loop/architecture");
        fs::create_dir_all(&d).unwrap();
        fs::write(d.join("file_map.json"), r#"{"files":{}}"#).unwrap();
    }
}
impl Drop for Fixture {
    fn drop(&mut self) { let _ = fs::remove_dir_all(&self.root); }
}

#[derive(Clone)]
struct Case {
    name: &'static str,
    stdin: &'static [u8],
    /// Fixture setup applied to both roots.
    setup: fn(&Fixture),
    /// `CLAUDE_PROJECT_DIR` relative to the root; None leaves it unset (cwd = proj).
    project: Option<&'static str>,
    native_off: bool,
    expect_runner: bool,
    expect_build_native: bool,
}

#[derive(Debug, PartialEq)]
struct Outcome {
    code: Option<i32>,
    stdout: Vec<u8>,
    stderr: Vec<u8>,
    files: BTreeMap<String, String>,
}

fn run_once(case: &Case, native: bool) -> Outcome {
    let bin = PathBuf::from(env!("CARGO_BIN_EXE_bl"));
    let fx = Fixture::new(&bin);
    (case.setup)(&fx);
    let mut cmd = if native {
        let mut c = Command::new(fx.root.join("bin/native/bl"));
        c.args(["hook", "post-edit-architecture"]);
        c
    } else {
        let mut c = Command::new("bash");
        c.arg(fx.root.join("hooks/pre-edit-architecture.sh"));
        c
    };
    cmd.env_clear().env("PATH", "/usr/bin:/bin:/usr/local/bin:/opt/homebrew/bin")
        .env("HOME", &fx.root).env("TMPDIR", fx.root.join("tmp"))
        .current_dir(fx.root.join("proj"))
        .stdin(Stdio::piped()).stdout(Stdio::piped()).stderr(Stdio::piped());
    if let Some(p) = case.project {
        cmd.env("CLAUDE_PROJECT_DIR", fx.root.join(p));
    }
    if case.native_off {
        cmd.env("BUILD_LOOP_NATIVE_HOOKS", "off");
    }
    let mut child = spawn_retry(&mut cmd);
    child.stdin.take().unwrap().write_all(case.stdin).unwrap();
    let output = child.wait_with_output().unwrap();

    // Detached jobs: wait (generously) for the ones this case must start, or
    // give a would-be job time to show up when none is expected.
    let want = |p: PathBuf| {
        let until = Instant::now() + Duration::from_secs(30);
        while Instant::now() < until && !p.exists() { std::thread::sleep(Duration::from_millis(20)); }
    };
    if case.expect_runner {
        let until = Instant::now() + Duration::from_secs(30);
        while Instant::now() < until && fs::read_dir(fx.root.join("records")).map(|d| d.flatten().filter(|e| !e.file_name().to_string_lossy().starts_with('.')).count()).unwrap_or(0) == 0 {
            std::thread::sleep(Duration::from_millis(20));
        }
    }
    if case.expect_build_native { want(fx.root.join("native-call")); }
    if !case.expect_runner && !case.expect_build_native { std::thread::sleep(Duration::from_millis(500)); }

    let canon = fx.root.canonicalize().unwrap().to_string_lossy().into_owned();
    let raw = fx.root.to_string_lossy().into_owned();
    let norm = |s: String| s.replace(&canon, "<ROOT>").replace(&raw, "<ROOT>");
    let mut files = BTreeMap::new();
    collect(&fx.root, &fx.root, &mut files, &norm);
    Outcome { code: output.status.code(), stdout: output.stdout, stderr: output.stderr, files }
}

fn spawn_retry(cmd: &mut Command) -> std::process::Child {
    for _ in 0..100 {
        match cmd.spawn() {
            Err(e) if e.raw_os_error() == Some(26) => std::thread::sleep(Duration::from_millis(10)),
            r => return r.unwrap(),
        }
    }
    cmd.spawn().unwrap()
}

fn collect(base: &Path, dir: &Path, out: &mut BTreeMap<String, String>, norm: &dyn Fn(String) -> String) {
    for entry in fs::read_dir(dir).unwrap().flatten() {
        let path = entry.path();
        let rel = path.strip_prefix(base).unwrap().to_string_lossy().into_owned();
        if rel == "bin/native/bl" { continue; }
        if path.is_dir() {
            collect(base, &path, out, norm);
            continue;
        }
        // Static fixture files are identical by construction; keep only what a run can change.
        if rel.starts_with("hooks/") || rel.starts_with("scripts/") { continue; }
        let mut text = String::from_utf8_lossy(&fs::read(&path).unwrap()).into_owned();
        text = norm(text);
        if rel.starts_with("records/") {
            // Runner pid differs per run: key records by content order, not name.
            out.insert(format!("records/{}", text.len()), text);
            continue;
        }
        if rel == "bin/native/sources.current" {
            assert!(text.starts_with("stale ") && text.ends_with('\n'), "marker shape: {text:?}");
            text = "stale <pid>\n".into();
        }
        out.insert(rel, text);
    }
}

fn check(case: Case) {
    let script = run_once(&case, false);
    let native = run_once(&case, true);
    assert_eq!(script.code, Some(0), "{}: script exit", case.name);
    assert!(script.stdout.is_empty() && script.stderr.is_empty(), "{}: script output", case.name);
    assert_eq!(script.files.keys().any(|k| k.starts_with("records/")), case.expect_runner, "{}: oracle runner", case.name);
    assert_eq!(script.files.contains_key("native-call"), case.expect_build_native, "{}: oracle build_native", case.name);
    assert_eq!(native, script, "{}: native differs from script", case.name);
    if case.expect_runner {
        let rec = script.files.iter().find(|(k, _)| k.starts_with("records/")).unwrap().1;
        assert!(rec.contains("\"own_group\": true") || rec.contains("\"own_group\":true"), "{}: runner leads its group", case.name);
        assert!(rec.contains("\"mode\":\"0o600\"") || rec.contains("\"mode\": \"0o600\""), "{}: payload mode", case.name);
        assert!(rec.contains("\"name\":\"bl-pre-edit.\"") || rec.contains("\"name\": \"bl-pre-edit.\""), "{}: payload name", case.name);
    }
    // No leaked payload files (the runner stub deletes its own).
    assert!(!native.files.keys().any(|k| k.starts_with("tmp/")), "{}: leaked temp file", case.name);
}

const EDIT: &[u8] = br#"{"hook_event_name":"PostToolUse","tool_name":"Edit","tool_input":{"file_path":"src/a.py"}}"#;

fn case(name: &'static str, stdin: &'static [u8], setup: fn(&Fixture)) -> Case {
    Case { name, stdin, setup, project: Some("proj"), native_off: false, expect_runner: true, expect_build_native: false }
}

#[test]
fn edit_inside_repo_with_build_loop() {
    check(case("edit-in-repo", EDIT, |f| f.with_file_map()));
}

#[test]
fn edit_outside_any_repo_is_a_no_op() {
    check(Case { expect_runner: false, ..case("outside-repo", EDIT, |_| {}) });
}

#[test]
fn non_edit_payload_still_reaches_the_runner() {
    check(case("bash-payload", br#"{"tool_name":"Bash","tool_input":{"command":"ls"}}"#, |f| f.with_file_map()));
}

#[test]
fn malformed_json_still_reaches_the_runner() {
    check(case("malformed", b"{not json", |f| f.with_file_map()));
}

#[test]
fn empty_stdin_leaves_no_temp_file() {
    check(Case { expect_runner: false, ..case("empty-stdin", b"", |f| f.with_file_map()) });
}

#[test]
fn large_payload_is_spilled_intact() {
    static BIG: [u8; 2_000_000] = [b'x'; 2_000_000];
    check(case("big-payload", &BIG, |f| f.with_file_map()));
}

#[test]
fn project_dir_defaults_to_cwd() {
    check(Case { project: None, ..case("cwd-default", EDIT, |f| f.with_file_map()) });
}

#[test]
fn project_freshness_script_is_a_fallback() {
    check(case("freshness-fallback", EDIT, |f| {
        f.with_file_map();
        fs::remove_file(f.root.join("scripts/architecture_freshness.py")).unwrap();
        fs::create_dir_all(f.root.join("proj/scripts")).unwrap();
        fs::write(f.root.join("proj/scripts/architecture_freshness.py"), "").unwrap();
    }));
}

#[test]
fn missing_freshness_script_is_a_no_op() {
    check(Case { expect_runner: false, ..case("no-freshness", EDIT, |f| {
        f.with_file_map();
        fs::remove_file(f.root.join("scripts/architecture_freshness.py")).unwrap();
    }) });
}

#[test]
fn edit_in_the_plugin_checkout_marks_native_sources_stale() {
    check(Case { project: Some(""), expect_build_native: true, expect_runner: false,
        ..case("plugin-checkout", EDIT, |_| {}) });
}

#[test]
fn plugin_checkout_with_file_map_marks_stale_and_runs_the_runner() {
    check(Case { project: Some(""), expect_build_native: true,
        ..case("plugin-checkout-map", EDIT, |f| f.file_map_in("")) });
}

#[test]
fn native_hooks_off_skips_the_stale_marker() {
    check(Case { project: Some(""), native_off: true, expect_runner: false,
        ..case("native-off", EDIT, |_| {}) });
}

#[test]
fn unknown_arguments_exit_75_without_reading_stdin() {
    let fx = Fixture::new(Path::new(env!("CARGO_BIN_EXE_bl")));
    let mut cmd = Command::new(fx.root.join("bin/native/bl"));
    cmd.args(["hook", "post-edit-architecture", "--bogus"]).env_clear()
        .stdin(Stdio::null()).stdout(Stdio::piped()).stderr(Stdio::piped());
    let out = spawn_retry(&mut cmd).wait_with_output().unwrap();
    assert_eq!(out.status.code(), Some(75));
    assert!(out.stdout.is_empty());
}
