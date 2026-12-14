// SPDX-License-Identifier: Apache-2.0
use std::fs;
use std::io::Write;
use std::path::PathBuf;
use std::process::{Command, Stdio};
use std::sync::atomic::{AtomicUsize, Ordering};
use std::time::{Duration, Instant};
static NEXT: AtomicUsize = AtomicUsize::new(0);
struct Fixture(PathBuf);
static WARM: std::sync::Once = std::sync::Once::new();
/// On macOS 27 the first exec of a freshly built binary goes through syspolicyd;
/// many test threads exec'ing it at once can wedge in `_dyld_start` forever.
/// Run it once, alone, before any fixture, retrying a wedged attempt.
fn warm_up() {
    WARM.call_once(|| {
        for _ in 0..3 {
            let Ok(mut child) = Command::new(env!("CARGO_BIN_EXE_bl")).env_clear()
                .stdin(Stdio::null()).stdout(Stdio::null()).stderr(Stdio::null()).spawn() else { return };
            let until = Instant::now() + Duration::from_secs(30);
            while Instant::now() < until {
                if matches!(child.try_wait(), Ok(Some(_))) { return; }
                std::thread::sleep(Duration::from_millis(20));
            }
            let _ = child.kill();
            let _ = child.wait();
        }
    });
}
impl Fixture {
    fn new(body: &str) -> Self {
        warm_up();
        let root = std::env::temp_dir().join(format!("bl-prebash-{}-{}", std::process::id(), NEXT.fetch_add(1, Ordering::SeqCst)));
        fs::create_dir_all(root.join("scripts/hooks")).unwrap();
        fs::create_dir_all(root.join("bin/native")).unwrap();
        // Hard-link instead of copying: a fresh 15MB copy being exec'd by many
        // test threads at once can wedge in dyld on macOS and trips ETXTBSY on
        // Linux. A link has no write handle and keeps the same signed inode.
        let (src, dst) = (env!("CARGO_BIN_EXE_bl"), root.join("bin/native/bl"));
        if fs::hard_link(src, &dst).is_err() { fs::copy(src, &dst).unwrap(); }
        fs::write(root.join("scripts/hooks/pre_bash_dispatch.sh"), format!("#!/bin/bash\n{body}\n")).unwrap();
        Self(root)
    }
    /// Default deadline is generous so tests that are not about the deadline
    /// never race process startup on a loaded machine; deadline tests set
    /// a short `BUILD_LOOP_BASH_DEADLINE_MS` on children that block forever.
    fn command(&self) -> Command {
        let mut cmd = Command::new(self.0.join("bin/native/bl"));
        cmd.args(["hook", "pre-bash"]).env_clear().env("PATH", "/usr/bin:/bin")
            .env("HOME", &self.0).env("BUILD_LOOP_BASH_DEADLINE_MS", "10000")
            .current_dir(&self.0).stdin(Stdio::null()).stdout(Stdio::piped()).stderr(Stdio::piped());
        cmd
    }
}
impl Drop for Fixture { fn drop(&mut self) { let _ = fs::remove_dir_all(&self.0); } }
/// Each fixture copies the binary and runs it while other test threads fork.
/// On Linux a fork can briefly inherit the copy's write handle, so exec fails
/// with ETXTBSY (26, "Text file busy"); retrying the spawn is the standard fix.
trait SpawnRetry { fn start(&mut self) -> std::process::Child; fn out(&mut self) -> std::process::Output; }
impl SpawnRetry for Command {
    fn start(&mut self) -> std::process::Child {
        for _ in 0..100 {
            match self.spawn() {
                Err(e) if e.raw_os_error() == Some(26) => std::thread::sleep(Duration::from_millis(10)),
                result => return result.unwrap(),
            }
        }
        self.spawn().unwrap()
    }
    fn out(&mut self) -> std::process::Output { self.start().wait_with_output().unwrap() }
}
fn deny(out: &[u8]) {
    let value: serde_json::Value = serde_json::from_slice(out).unwrap();
    assert_eq!(value["hookSpecificOutput"]["permissionDecision"], "deny");
    assert!(value["hookSpecificOutput"]["permissionDecisionReason"].as_str().unwrap().contains("Retry the command"));
}
extern "C" { fn kill(pid: i32, sig: i32) -> i32; }
fn dead(pid: i32) {
    let until = Instant::now() + Duration::from_secs(20);
    while unsafe { kill(pid, 0) } == 0 && Instant::now() < until { std::thread::sleep(Duration::from_millis(10)); }
    assert_ne!(unsafe { kill(pid, 0) }, 0, "surviving descendant {pid}");
}

#[test]
fn preserves_object_bytes_exit_two_stdin_environment_and_marker() {
    let fixture = Fixture::new(r#"[ "$BUILD_LOOP_BOUNDED_HOOK_CHILD" = "$0" ] || exit 8
[ "$BUILD_LOOP_RALLY_START_PARENT_PID" = 4321 ] || exit 9
[ "$FIXTURE_VALUE" = unchanged ] || exit 10
[ -z "${BUILD_LOOP_PRE_BASH_PARENT_PID:-}" ] || exit 11
input=$(cat)
printf '%s' "$input"
exit 2"#);
    let mut child = fixture.command().env("BUILD_LOOP_PRE_BASH_PARENT_PID", "4321")
        .env("FIXTURE_VALUE", "unchanged").stdin(Stdio::piped()).start();
    let expected = br#"{ "hookSpecificOutput": {"permissionDecision":"deny"}, "systemMessage":"policy wins" }"#;
    child.stdin.take().unwrap().write_all(expected).unwrap();
    let output = child.wait_with_output().unwrap();
    assert_eq!(output.status.code(), Some(2));
    assert_eq!(output.stdout, expected);
    assert!(output.stderr.is_empty());
}

#[test]
fn incomplete_invalid_or_failed_results_deny_and_preserve_exit_two() {
    for (body, rc) in [("printf '[]'", 0), ("printf nope; exit 2", 2),
                       ("printf '{}'; exit 1", 0), ("exit 0", 0),
                       ("printf '{'; head -c 65536 /dev/zero", 0)] {
        let fixture = Fixture::new(body);
        let output = fixture.command().out();
        assert_eq!(output.status.code(), Some(rc));
        deny(&output.stdout);
    }
}

#[test]
fn stalled_stdin_and_stdout_eof_are_both_bounded() {
    for body in ["cat >/dev/null; printf '{}'", "printf '{}'; exec sleep 30", "(sleep 30) & exit 0"] {
        let fixture = Fixture::new(body);
        let started = Instant::now();
        let mut child = fixture.command().env("BUILD_LOOP_BASH_DEADLINE_MS", "300").stdin(Stdio::piped()).start();
        let keep_open = child.stdin.take();
        let output = child.wait_with_output().unwrap();
        drop(keep_open);
        assert_eq!(output.status.code(), Some(0));
        deny(&output.stdout);
        // Each body blocks for 30s (or forever), so returning well before that
        // proves the deadline fired; the bound tolerates heavy machine load.
        assert!(started.elapsed() < Duration::from_secs(15), "not bounded: {:?}", started.elapsed());
    }
}

#[test]
fn timeout_kills_term_resistant_descendant_even_after_leader_exits() {
    let fixture = Fixture::new(r#"(trap '' TERM; exec sleep 30) &
echo $! > grandchild.pid
printf '{}'
exit 0"#);
    // The grandchild holds stdout open forever, so the deadline always fires;
    // 5s leaves room for slow shell startup before grandchild.pid is written.
    let output = fixture.command().env("BUILD_LOOP_BASH_DEADLINE_MS", "5000").out();
    deny(&output.stdout);
    let pid: i32 = fs::read_to_string(fixture.0.join("grandchild.pid")).unwrap().trim().parse().unwrap();
    dead(pid);
}

#[test]
fn cancellation_is_silent_and_cleans_spawned_group() {
    let fixture = Fixture::new(r#"trap '' TERM
(trap '' TERM; exec sleep 30) &
echo $! > grandchild.pid
wait"#);
    let mut child = fixture.command().env("BUILD_LOOP_BASH_DEADLINE_MS", "18000").start();
    let until = Instant::now() + Duration::from_secs(15);
    while fs::read_to_string(fixture.0.join("grandchild.pid")).ok().and_then(|p| p.trim().parse::<i32>().ok()).is_none() && Instant::now() < until {
        std::thread::sleep(Duration::from_millis(1));
    }
    let pid: i32 = fs::read_to_string(fixture.0.join("grandchild.pid")).ok().and_then(|p| p.trim().parse().ok())
        .unwrap_or_else(|| panic!("worker never wrote grandchild.pid; supervisor status: {:?}", child.try_wait()));
    unsafe { kill(child.id() as i32, 15); }
    let output = child.wait_with_output().unwrap();
    assert_eq!(output.status.code(), Some(0));
    assert!(output.stdout.is_empty());
    dead(pid);
}

#[test]
fn spawn_failure_denies_and_unknown_arguments_do_not_read_stdin() {
    let fixture = Fixture::new("printf '{}'");
    let output = fixture.command().env("BUILD_LOOP_PRE_BASH_SHELL", "/no/such/bash").out();
    deny(&output.stdout);
    let mut child = fixture.command().arg("unexpected").stdin(Stdio::piped()).start();
    let keep_open = child.stdin.take();
    let output = child.wait_with_output().unwrap();
    drop(keep_open);
    assert_eq!(output.status.code(), Some(75));
    assert!(output.stdout.is_empty());
}


#[test]
fn cancellation_during_startup_never_leaves_a_started_worker() {
    for _ in 0..12 {
        let fixture = Fixture::new("echo $$ > worker.pid; exec sleep 30");
        let child = fixture.command().env("BUILD_LOOP_BASH_DEADLINE_MS", "5000").start();
        std::thread::sleep(Duration::from_millis(1));
        unsafe { kill(child.id() as i32, 15); }
        let output = child.wait_with_output().unwrap();
        assert!(output.stdout.is_empty());
        if let Some(pid) = fs::read_to_string(fixture.0.join("worker.pid")).ok().and_then(|p| p.trim().parse().ok()) {
            dead(pid);
        }
    }
}


#[test]
fn output_cap_distinguishes_valid_json_at_and_above_boundary() {
    for length in [65_536, 65_537] {
        let object = format!(r#"{{"x":"{}"}}"#, "x".repeat(length - 8));
        assert_eq!(object.len(), length);
        let fixture = Fixture::new(&format!("printf '%s' '{object}'"));
        let output = fixture.command().out();
        assert_eq!(output.status.code(), Some(0));
        if length == 65_536 { assert_eq!(output.stdout, object.as_bytes()); }
        else { deny(&output.stdout); }
    }
}

#[test]
fn literal_private_keys_remain_objects() {
    for key in ["$serde_json::private::Number", "$serde_json::private::RawValue"] {
        let object = format!(r#"{{"{key}":"[]"}}"#);
        let fixture = Fixture::new(&format!("printf '%s' '{object}'"));
        let output = fixture.command().out();
        assert_eq!(output.status.code(), Some(0));
        assert_eq!(output.stdout, object.as_bytes());
    }
}

#[test]
fn fast_pass_allows_pure_local_commands_without_spawning_dispatcher() {
    // Dispatcher writes sentinel and exits 2 if invoked; fast-pass must not touch it.
    let fixture = Fixture::new("echo invoked > dispatcher.ran; exit 2");
    let unopted_dir = fixture.0.join("unopted-proj");
    let opted_dir = fixture.0.join("opted-proj");
    fs::create_dir_all(&unopted_dir).unwrap();
    fs::create_dir_all(opted_dir.join(".build-loop")).unwrap();
    fs::write(opted_dir.join(".build-loop/state.json"), "{}").unwrap();
    for (cwd, expected) in [(&unopted_dir, &b"{}"[..]), (&opted_dir, &b"{}\n"[..])] {
        for cmd in [
            "pytest -q",
            "ls -la",
            "rg build_profile scripts",
            "cargo test --workspace",
            "git status -sb",
            "git -C /tmp diff --stat",
        ] {
            let event = serde_json::json!({
                "hook_event_name": "PreToolUse",
                "tool_name": "Bash",
                "cwd": cwd.to_string_lossy(),
                "tool_input": {"command": cmd}
            });
            let mut child = fixture.command().stdin(Stdio::piped()).start();
            child.stdin.take().unwrap().write_all(event.to_string().as_bytes()).unwrap();
            let output = child.wait_with_output().unwrap();
            assert_eq!(output.status.code(), Some(0), "cmd={cmd}");
            assert_eq!(output.stdout, expected, "cmd={cmd}");
            assert!(!fixture.0.join("dispatcher.ran").exists(), "dispatcher ran for {cmd}");
        }
    }
}

#[test]
fn risky_or_chained_commands_always_delegate_to_dispatcher() {
    let fixture = Fixture::new("echo delegated >> dispatcher.count; printf '{\"systemMessage\":\"checked\"}'");
    for cmd in [
        "pytest -q && git push origin main",
        "git push origin main",
        "git -c credential.helper=osxkeychain status",
        "git worktree remove /tmp/wt",
        "rm -rf /tmp/wt",
        "sudo ls",
        "gh api repos/owner/repo -X POST",
        "python3 -c 'while True: pass'",
        "FOO=bar ls",
        "ls $HOME",
    ] {
        let event = serde_json::json!({
            "hook_event_name": "PreToolUse",
            "tool_name": "Bash",
            "cwd": fixture.0.to_string_lossy(),
            "tool_input": {"command": cmd}
        });
        let mut child = fixture.command().stdin(Stdio::piped()).start();
        child.stdin.take().unwrap().write_all(event.to_string().as_bytes()).unwrap();
        let output = child.wait_with_output().unwrap();
        assert_eq!(output.status.code(), Some(0), "cmd={cmd}");
        assert_eq!(output.stdout, br#"{"systemMessage":"checked"}"#, "cmd={cmd}");
    }
    let lines = fs::read_to_string(fixture.0.join("dispatcher.count")).unwrap();
    assert_eq!(lines.lines().count(), 10);
}
