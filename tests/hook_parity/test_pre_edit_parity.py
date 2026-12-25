# SPDX-FileCopyrightText: 2025-2026 Tyrone Ross, Jr <46267523+tyroneross@users.noreply.github.com>
# SPDX-License-Identifier: Apache-2.0
"""Parity cases for the Rally pre-edit hook.

``test_shell_contract`` checks each case's expected outcome on the shell hook
alone (the oracle). ``test_bl_matches_shell`` runs ``bl hook pre-edit`` on the
same case and requires identical results. ``test_launcher_matches_shell``
does the same through the shell launcher when ``bin/native/bl`` exists.
"""
from __future__ import annotations

from dataclasses import replace
import json
import os
import re
from collections import Counter
import subprocess
import time
from pathlib import Path

import pytest

from tests.hook_parity.failure_evidence import save_failure, without_diagnostics

from tests.hook_parity import harness
from tests.hook_parity.harness import Case

STAMP_DIR = "repo/.build-loop/rally-hook-throttle"


def _edit(path: str, session: str | None = None) -> bytes:
    event: dict = {"tool_name": "Edit", "tool_input": {"file_path": path}}
    if session is not None:
        event["session_id"] = session
    return json.dumps(event).encode()


def _bash(command: str, session: str | None = None) -> bytes:
    event: dict = {"tool_name": "Bash", "tool_input": {"command": command}}
    if session is not None:
        event["session_id"] = session
    return json.dumps(event).encode()


def _joins(snap):
    return [s for s in snap.spawns if len(s) > 2 and s[2] == "pre-edit-join-bg"]


def _refreshes(snap):
    return [s for s in snap.spawns if "--refresh" in s]


def _stamps(snap, prefix=STAMP_DIR):
    return {k: v for k, v in snap.files.items() if k.startswith(prefix)}


NO_DECISION = b'{"hookSpecificOutput":{"hookEventName":"PreToolUse"}}\n'


def _silent(snap):
    """No hint, no stderr; stdout is the advisory no-decision JSON line."""
    assert snap.rc == 0
    assert snap.stdout == NO_DECISION
    assert snap.stderr == b""


def expect_join(name: str, *, refresh: int = 0, label: str = "repo"):
    def check(snap, world):
        _silent(snap)
        stamp = f"{label}/.build-loop/rally-hook-throttle/{name}.stamp"
        assert snap.files.get(stamp, "").split(":")[0] in ("new", "touched"), snap.files
        assert snap.files[stamp].endswith(":0")
        joins = _joins(snap)
        assert len(joins) == 1, snap.spawns
        argv = joins[0]
        assert argv[0] == "<python-stub>"
        assert argv[1].endswith("/scripts/rally_point/hooks.py")
        assert argv[3:] == (
            "--workdir", f"<root>/{label}", "--tool", argv[6], "--session-id", name,
            "--model", "unknown",
        )
        assert len(_refreshes(snap)) == refresh, snap.spawns
    return check


def expect_nothing(*, refresh: int = 0):
    def check(snap, world):
        _silent(snap)
        assert not [k for k, v in snap.files.items() if v.startswith("new") or v.startswith("touched")
                    if "rally-hook-throttle" in k], snap.files
        assert not _joins(snap), snap.spawns
        assert len(_refreshes(snap)) == refresh, snap.spawns
    return check


def expect_refresh_only(n: int = 1):
    def check(snap, world):
        _silent(snap)
        assert not _stamps(snap), snap.files
        assert not _joins(snap)
        assert len(_refreshes(snap)) == n, snap.spawns
        for argv in _refreshes(snap):
            assert argv[1].endswith("/scripts/rally_point/discovery_bridge.py")
            assert argv[2] == "--workdir" and argv[4] == "--refresh"
            assert argv[5].endswith(".refresh")
        assert any(k.endswith(".refresh") and v.startswith(("new", "touched")) for k, v in snap.files.items()) or n == 0
    return check


def expect_deadline(snap, world):
    assert snap.rc == 0
    assert snap.stdout == b"{}"
    assert snap.stderr == b""


def expect_prune(snap, world):
    _silent(snap)
    names = sorted(k.rsplit("/", 1)[1] for k in _stamps(snap))
    # >24h stamps deleted; the oldest non-fresh entries trimmed to 128 total.
    assert "ancient-0.stamp" not in names
    assert "sess-parity.stamp" in names
    assert len(names) == 128, len(names)
    assert "fresh-0.stamp" in names


def expect_unscoped(snap, world):
    _silent(snap)
    assert not _stamps(snap)
    assert not snap.spawns


FRESH = 5.0
HOUR = 3600.0

big_padding = " " * 70000
CASES = [
    Case("native_first_edit", _edit("{root}/repo/file.py"), cache={"repo": FRESH},
         expect=expect_join("sess-parity")),
    Case("fresh_stamp_short_circuits", _edit("{root}/repo/file.py"), cache={"repo": FRESH},
         stamps={"repo/sess-parity.stamp": 10}, expect=expect_nothing()),
    Case("stale_stamp_rejoins", _edit("{root}/repo/file.py"), cache={"repo": FRESH},
         stamps={"repo/sess-parity.stamp": 120}, expect=expect_join("sess-parity")),
    Case("missing_cache_no_stamp", _edit("{root}/repo/file.py"),
         expect=expect_refresh_only(1)),
    Case("stale_cache_used_and_refreshed", _edit("{root}/repo/file.py"), cache={"repo": HOUR},
         expect=expect_join("sess-parity", refresh=1)),
    Case("expired_cache_is_missing", _edit("{root}/repo/file.py"), cache={"repo": 25 * HOUR},
         expect=expect_refresh_only(1)),
    Case("young_lock_blocks_refresh", _edit("{root}/repo/file.py"), locks={"l:repo": 5},
         expect=expect_refresh_only(0)),
    Case("old_lock_replaced", _edit("{root}/repo/file.py"), locks={"l:repo": 60},
         expect=expect_refresh_only(1)),
    Case("future_lock_blocks", _edit("{root}/repo/file.py"), locks={"l:repo": -600},
         expect=expect_refresh_only(0)),
    Case("nogit_workdir_bash_no_cd", _bash("ls"), workdir="nogit"),
    Case("nogit_workdir_with_cache", _bash("ls"), workdir="nogit", cache={"nogit": FRESH},
         expect=expect_nothing()),
    Case("bash_cd_into_repo_from_nogit", _bash("cd {root}/repo && ls"), workdir="nogit",
         cache={"repo": FRESH, "nogit": FRESH}, expect=expect_join("sess-parity")),
    Case("bash_cd_semicolon_greedy", _bash("cd {root}/repo;ls"), workdir="nogit",
         cache={"repo": FRESH, "nogit": FRESH}),
    Case("bash_cd_relative", _bash("cd ../repo && ls"), workdir="nogit",
         cache={"repo": FRESH, "nogit": FRESH}),
    Case("bash_cd_tilde", _bash("cd ~ && ls"), cache={"repo": FRESH}),
    Case("bash_cd_quoted", _bash("cd '{root}/other' && ls"), cache={"repo": FRESH, "other": FRESH}),
    Case("bash_no_cd_uses_workdir", _bash("git status"), cache={"repo": FRESH},
         expect=expect_join("sess-parity")),
    Case("edit_other_repo", _edit("{root}/other/x.py"), cache={"repo": FRESH, "other": FRESH},
         expect=expect_join("sess-parity", label="other")),
    Case("edit_other_repo_missing_cache", _edit("{root}/other/x.py"), cache={"repo": FRESH},
         expect=expect_refresh_only(1)),
    Case("edit_other_repo_fresh_stamp", _edit("{root}/other/x.py"), cache={"repo": FRESH},
         stamps={"other/sess-parity.stamp": 3}, expect=expect_nothing()),
    Case("edit_relative_path", _edit("sub/new.py"), cache={"repo": FRESH},
         expect=expect_join("sess-parity")),
    Case("edit_dotdot_path", _edit("{root}/repo/missing/../sub/x.py"), cache={"repo": FRESH},
         expect=expect_join("sess-parity")),
    Case("edit_outside_any_repo", _edit("{root}/nogit/x.py"), workdir="nogit",
         cache={"nogit": FRESH}, expect=expect_nothing()),
    Case("unscoped_slug", _edit("{root}/repo/file.py"), cache={"repo": FRESH},
         cache_slug={"repo": "_unscoped"}, expect=expect_unscoped),
    Case("empty_slug_is_missing", _edit("{root}/repo/file.py"), cache={"repo": FRESH},
         cache_slug={"repo": ""}, expect=expect_refresh_only(1)),
    Case("bad_json", b"{not json", cache={"repo": FRESH}, expect=expect_join("sess-parity")),
    Case("empty_stdin", b"", cache={"repo": FRESH}, expect=expect_join("sess-parity")),
    Case("non_object_json", b"[1,2,3]", cache={"repo": FRESH}, expect=expect_join("sess-parity")),
    Case("invalid_utf8", b'{"session_id": "a\xff"}', cache={"repo": FRESH}),
    Case("nan_json", b'{"tool_input": {"file_path": "{root}/other/x"}, "n": NaN}',
         cache={"repo": FRESH, "other": FRESH}),
    Case("over_64k_cap",
         json.dumps({"tool_input": {"file_path": "{root}/other/x.py"}, "pad": big_padding}).encode(),
         cache={"repo": FRESH, "other": FRESH}, expect=expect_join("sess-parity")),
    Case("exactly_64k_valid",
         (json.dumps({"tool_input": {"file_path": "{root}/other/x.py"}}) + " " * 70000).encode()[:65536],
         cache={"repo": FRESH, "other": FRESH}),
    Case("event_session_id_wins", _edit("{root}/repo/a.py", session="Event-Session_1"),
         cache={"repo": FRESH}),
    Case("build_loop_session_env", _edit("{root}/repo/a.py"), cache={"repo": FRESH},
         env={"BUILD_LOOP_RALLY_SESSION_ID": "bl-sess"}, expect=expect_join("bl-sess")),
    Case("codex_thread_id", _edit("{root}/repo/a.py"), cache={"repo": FRESH},
         env={"CLAUDE_SESSION_ID": None, "CODEX_THREAD_ID": "thread-9", "CODEX_SESSION_ID": "s-1"},
         expect=expect_join("thread-9")),
    Case("codex_session_id", _edit("{root}/repo/a.py"), cache={"repo": FRESH},
         env={"CLAUDE_SESSION_ID": None, "CODEX_SESSION_ID": "s-1"}, expect=expect_join("s-1")),
    Case("cursor_family", _edit("{root}/repo/a.py"), cache={"repo": FRESH},
         env={"RALLY_TOOL_ID": "cursor", "CURSOR_SESSION_ID": "cur-1"}, expect=expect_join("cur-1")),
    Case("rally_agent_id", _edit("{root}/repo/a.py"), cache={"repo": FRESH},
         env={"CLAUDE_SESSION_ID": None, "RALLY_AGENT_ID": "agent-7", "RALLY_SESSION_ID": "rs"},
         expect=expect_join("agent-7")),
    Case("term_session_id", _edit("{root}/repo/a.py"), cache={"repo": FRESH},
         env={"CLAUDE_SESSION_ID": None, "TERM_SESSION_ID": "w0t0p0:ABC"}),
    Case("observer_pid", _edit("{root}/repo/a.py"), cache={"repo": FRESH},
         env={"CLAUDE_SESSION_ID": None, "RALLY_OBSERVER_PID": "4242"},
         expect=expect_join("claude_code-proc-4242")),
    Case("parent_pid_fallback", _edit("{root}/repo/a.py"), cache={"repo": FRESH},
         env={"CLAUDE_SESSION_ID": None}),
    Case("unsafe_session_hashed", _edit("{root}/repo/a.py"), cache={"repo": FRESH},
         env={"CLAUDE_SESSION_ID": "  My Session/ID!  "}),
    Case("long_session_hashed", _edit("{root}/repo/a.py"), cache={"repo": FRESH},
         env={"CLAUDE_SESSION_ID": "x" * 100}),
    Case("tool_with_actor", _edit("{root}/repo/a.py"), cache={"repo": FRESH},
         env={"RALLY_TOOL_ID": "claude_code:named-actor"}),
    Case("throttle_zero", _edit("{root}/repo/a.py"), cache={"repo": FRESH},
         stamps={"repo/sess-parity.stamp": 2},
         env={"BUILD_LOOP_RALLY_PRE_EDIT_THROTTLE_SECONDS": "0"}, expect=expect_join("sess-parity")),
    Case("throttle_negative", _edit("{root}/repo/a.py"), cache={"repo": FRESH},
         stamps={"repo/sess-parity.stamp": 30},
         env={"BUILD_LOOP_RALLY_PRE_EDIT_THROTTLE_SECONDS": "-5"}, expect=expect_nothing()),
    Case("throttle_invalid", _edit("{root}/repo/a.py"), cache={"repo": FRESH},
         stamps={"repo/sess-parity.stamp": 30},
         env={"BUILD_LOOP_RALLY_PRE_EDIT_THROTTLE_SECONDS": "abc"}, expect=expect_nothing()),
    Case("throttle_ten", _edit("{root}/repo/a.py"), cache={"repo": FRESH},
         stamps={"repo/sess-parity.stamp": 30},
         env={"BUILD_LOOP_RALLY_PRE_EDIT_THROTTLE_SECONDS": "10"}, expect=expect_join("sess-parity")),
    Case("prune_stamps", _edit("{root}/repo/a.py"), cache={"repo": FRESH},
         stamps={
             **{f"repo/ancient-{i}.stamp": 25 * HOUR for i in range(3)},
             **{f"repo/old-{i:03d}.stamp": 200 + i for i in range(130)},
             **{f"repo/fresh-{i}.stamp": 1 for i in range(2)},
         },
         expect=expect_prune),
    Case("deadline_slow_rally", _edit("{root}/repo/a.py"), cache={"repo": FRESH}, rally="slow", supervised=True,
         env={"BUILD_LOOP_RALLY_PRE_EDIT_DEADLINE_MS": "300"}, expect=expect_deadline),
    Case("deadline_invalid_budget", _edit("{root}/repo/a.py"), cache={"repo": FRESH},
         env={"BUILD_LOOP_RALLY_PRE_EDIT_DEADLINE_MS": "50"}, expect=expect_join("sess-parity")),
    Case("missing_workdir", _bash("ls"), workdir="missing"),
    Case("no_rally_binary_local_fallback", _edit("{root}/repo/a.py"), rally="none"),
    Case("debug_env", _edit("{root}/repo/a.py"), cache={"repo": FRESH},
         env={"BUILD_LOOP_RALLY_DEBUG": "1"}),
    Case("internal_only", _edit("{root}/repo/a.py"), cache={"repo": FRESH},
         env={"BUILD_LOOP_BRIDGE_INTERNAL_ONLY": "1", "BUILD_LOOP_APPS_ROOT": "{root}/home/apps"}),
    Case("apply_patch_payload",
         json.dumps({"tool_name": "apply_patch", "tool_input": {
             "command": "*** Begin Patch\n*** Update File: {root}/other/p.py\n@@\n*** End Patch"}}).encode(),
         cache={"repo": FRESH, "other": FRESH}, expect=expect_join("sess-parity", label="other")),
    Case("multi_edit_payload",
         json.dumps({"tool_input": {"edits": [{"path": ""}, {"file_path": "{root}/other/q.py"}]}}).encode(),
         cache={"repo": FRESH, "other": FRESH}, expect=expect_join("sess-parity", label="other")),
    Case("filename_payload", json.dumps({"tool_input": {"filename": "{root}/other/f.py"}}).encode(),
         cache={"repo": FRESH, "other": FRESH}, expect=expect_join("sess-parity", label="other")),
    Case("newline_path_filtered",
         json.dumps({"tool_input": {"file_path": "{root}/other/a\nb", "path": "{root}/other/c"}}).encode(),
         cache={"repo": FRESH, "other": FRESH}, expect=expect_join("sess-parity", label="other")),
]


def _materialize(case: Case, root: Path) -> Case:
    return Case(**{**case.__dict__, "stdin": case.stdin.replace(b"{root}", str(root).encode())})


@pytest.fixture
def root(tmp_path):
    return tmp_path.resolve() / "w"


@pytest.mark.parametrize("case", CASES, ids=[c.name for c in CASES])
def test_shell_contract(case, root):
    case = _materialize(case, root)
    snap, world = harness.run("shell", case, root)
    assert snap.rc == 0
    assert snap.stdout in (NO_DECISION, b"{}") or case.name.startswith(("no_rally", "internal", "debug"))
    if case.expect:
        case.expect(snap, world)


def _compare(impl: str, case: Case, root: Path):
    case = _materialize(case, root)
    shell, _ = harness.run("shell", case, root)
    diagnostic_case = replace(case, env={**case.env, "BL_TRACE_EXIT": "1"})
    raw_other, _ = harness.run(impl, diagnostic_case, root)
    other = without_diagnostics(raw_other)
    if not (other.comparable() == shell.comparable()):
        binary = harness.PRE_EDIT_SEMANTICS if impl == "semantics" else harness.BL if impl == "bl" else harness.REPO_ROOT / "bin/native/bl"
        evidence = save_failure(root, case.name, binary, shell, raw_other)
        pytest.fail(f"Differential mismatch; full snapshots: {evidence}", pytrace=False)
    if case.expect:
        case.expect(other, None)


@pytest.mark.skipif(not harness.BL.exists(), reason="bl not built (cargo build --release)")
@pytest.mark.parametrize("case", CASES, ids=[c.name for c in CASES])
def test_bl_matches_shell(case, root):
    if case.name not in FALLBACK_CASES and not case.supervised:
        assert harness.PRE_EDIT_SEMANTICS.is_file(), "build the pre_edit_semantics example"
        _compare("semantics", case, root)
    else:
        _compare("bl", case, root)


# bl hands these to the shell hook; through the launcher that re-enters the
# Perl supervisor, whose 1.5 s deadline a loaded machine can exceed, so the
# launcher comparison covers the natively handled cases.
FALLBACK_CASES = {
    "bash_cd_quoted", "bad_json", "invalid_utf8", "nan_json", "parent_pid_fallback",
    "no_rally_binary_local_fallback", "debug_env", "internal_only",
}
NATIVE_BIN = harness.REPO_ROOT / "bin" / "native" / "bl"


def _first_line(path: Path) -> str:
    try:
        return path.read_text().split("\n", 1)[0].strip()
    except OSError:
        return ""


# The launcher runs bin/native/bl only when its sidecar digest matches the
# tree's current one; against a stale binary these comparisons would pass vacuously.
NATIVE_FRESH = NATIVE_BIN.exists() and _first_line(NATIVE_BIN.parent / "bl.sources") == _first_line(
    NATIVE_BIN.parent / "sources.current") != ""


@pytest.mark.skipif(not NATIVE_FRESH, reason="bin/native/bl not installed or stale")
@pytest.mark.parametrize(
    "case", [c for c in CASES if c.name not in FALLBACK_CASES],
    ids=[c.name for c in CASES if c.name not in FALLBACK_CASES],
)
def test_launcher_matches_shell(case, root):
    _release_compare("launcher", case, root)


def _main_ref() -> str:
    """The local main branch, else GitHub's: a pull request checkout has only the latter."""
    for ref in ("refs/heads/main", "refs/remotes/origin/main"):
        found = subprocess.run(
            ["git", "-C", str(harness.REPO_ROOT), "rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}"],
            capture_output=True,
        )
        if found.returncode == 0:
            return ref
    pytest.fail("no main to compare with; run: git fetch origin main:refs/remotes/origin/main")


@pytest.mark.skipif(NATIVE_BIN.exists(), reason="needs bin/native/bl absent")
@pytest.mark.parametrize("case", CASES, ids=[c.name for c in CASES])
def test_missing_binary_matches_main(case, root, tmp_path):
    """With no binary, the launcher script behaves exactly like main's."""
    main_copy = harness.HOOK.parent / f".pre-edit-main-{os.getpid()}.sh"
    source = subprocess.run(
        ["git", "-C", str(harness.REPO_ROOT), "show", f"{_main_ref()}:hooks/pre-edit-rally-point.sh"],
        check=True, capture_output=True,
    ).stdout
    main_copy.write_bytes(source)
    try:
        case = _materialize(case, root)
        old, _ = harness.run("script", case, root, script=main_copy)
        new, _ = harness.run("script", case, root, script=harness.HOOK)
    finally:
        main_copy.unlink()
    # A main that predates the JSON contract printed nothing (or a bare hint) on the
    # shell path; the contract wraps that in the no-decision JSON. A main that already
    # speaks the contract (745d903c onward) must match byte for byte.
    expected = old.stdout
    if old.stdout.startswith(b'{"hookSpecificOutput"'):
        pass
    elif old.stdout == b"":
        expected = NO_DECISION
    elif old.stdout != b"{}":
        expected = json.dumps({"hookSpecificOutput": {
            "hookEventName": "PreToolUse", "additionalContext": old.stdout.decode().strip()[:4096]}},
            separators=(",", ":")).encode() + b"\n"
    assert replace(new, stdout=b"").comparable() == replace(old, stdout=b"").comparable()
    assert new.stdout == expected


# --- launcher freshness guard -------------------------------------------
# A throwaway plugin root: the real launcher and supervisor, a stub bl that
# records that it ran, and no scripts/ (so the shell path exits 0 silently).
DIGEST = "a" * 64


def _guard_root(tmp_path: Path, *, built: str | None, tree: str | None) -> Path:
    root = tmp_path / "plugin"
    (root / "hooks").mkdir(parents=True)
    for name in ("pre-edit-rally-point.sh", "_bounded_hook.sh"):
        (root / "hooks" / name).write_bytes((harness.HOOK.parent / name).read_bytes())
    native = root / "bin" / "native"
    native.mkdir(parents=True)
    stub = native / "bl"
    stub.write_text('#!/bin/sh\n: > "$BL_STUB_MARK"\nexit 0\n')
    stub.chmod(0o755)
    if built is not None:
        (native / "bl.sources").write_text(built)
    if tree is not None:
        (native / "sources.current").write_text(tree)
    return root


def _launch(root: Path, tmp_path: Path, **env: str) -> bool:
    """Run the launcher; return True when the native binary ran."""
    mark = tmp_path / "native-ran"
    proc = subprocess.run(
        ["bash", str(root / "hooks" / "pre-edit-rally-point.sh")],
        input=_edit(str(tmp_path / "x.py")),
        env={"PATH": "/usr/bin:/bin", "HOME": str(tmp_path), "BL_STUB_MARK": str(mark),
             "CLAUDE_PROJECT_DIR": str(tmp_path), **env},
        capture_output=True, timeout=30,
    )
    native_ran = mark.exists()
    # The stub bl prints nothing; the shell path (no scripts/) prints the no-decision JSON.
    assert (proc.returncode, proc.stdout, proc.stderr) == (0, b"" if native_ran else NO_DECISION, b"")
    return native_ran


GUARD_CASES = {
    "fresh_uses_binary": (f"{DIGEST}\n", f"{DIGEST}\n# comment\n", {}, True),
    "one_byte_mismatch": (f"{DIGEST}\n", f"{DIGEST[:-1]}b\n", {}, False),
    "sidecar_missing": (None, f"{DIGEST}\n", {}, False),
    "tracked_missing": (f"{DIGEST}\n", None, {}, False),
    "both_empty": ("\n", "\n", {}, False),
    "sidecar_no_newline": (DIGEST, f"{DIGEST}\n", {}, False),
    "off_switch": (f"{DIGEST}\n", f"{DIGEST}\n", {"BUILD_LOOP_NATIVE_HOOKS": "off"}, False),
}


@pytest.mark.parametrize("name", GUARD_CASES)
def test_launcher_freshness_guard(name, tmp_path):
    built, tree, env, native = GUARD_CASES[name]
    root = _guard_root(tmp_path, built=built, tree=tree)
    assert _launch(root, tmp_path, **env) is native


RELEASE_OUTCOMES = Counter()


@pytest.fixture(scope="session", autouse=True)
def report_pre_edit_release_outcomes(request):
    yield
    reporter = request.config.pluginmanager.getplugin("terminalreporter")
    if reporter and RELEASE_OUTCOMES:
        reporter.write_line(f"pre-edit release outcomes: {dict(RELEASE_OUTCOMES)}")


def _release_compare(impl, case, root, *, require_completion=False):
    if case.supervised:
        return _compare(impl, case, root)
    case = _materialize(case, root)
    oracle, _ = harness.run("shell", case, root)
    raw, _ = harness.run(impl, replace(case, env={**case.env, "BL_TRACE_EXIT": "1"}), root)
    try:
        _check_release_outcome(raw, oracle, case, impl, require_completion)
    except AssertionError:
        binary = harness.BL if impl == "bl" else NATIVE_BIN
        evidence = save_failure(root, case.name, binary, oracle, raw)
        pytest.fail(f"Release outcome mismatch; full snapshots: {evidence}", pytrace=False)


def _check_release_outcome(raw, oracle, case, impl, require_completion):
    terminal = re.fullmatch(rb"bl: diagnostic: hook=pre-edit reason=(completed|watchdog) elapsed_ms=([0-9]+)\n", raw.stderr)
    assert terminal is not None, raw.stderr
    reason = terminal[1].decode()
    RELEASE_OUTCOMES[f"{impl}:{reason}"] += 1
    if reason == "completed":
        completed = without_diagnostics(raw)
        assert completed.comparable() == oracle.comparable()
        if case.expect:
            case.expect(completed, None)
    else:
        assert not require_completion, "controlled release smoke must complete"
        assert raw.rc == 0 and raw.stdout == b"{}"
        # Wall-clock slack tolerates scheduling; the held-stdin tests below
        # independently pin the production default and maximum deadline.
        assert 100 <= int(terminal[2]) <= 5000
        assert raw.elapsed < 5, raw.elapsed
        launched = set()
        for argv in _joins(raw):
            if "--session-id" in argv and "--workdir" in argv:
                session = argv[argv.index("--session-id") + 1]
                safe = re.sub(r"[^A-Za-z0-9_.-]+", "_", session).strip("._") or "unknown"
                workdir = argv[argv.index("--workdir") + 1].removeprefix("<root>/")
                launched.add(f"{workdir}/.build-loop/rally-hook-throttle/{safe}.stamp")
        changed = [k for k, v in raw.files.items()
                   if "rally-hook-throttle/" in k and v.startswith(("new", "touched"))]
        assert all(stamp in launched for stamp in changed), (changed, raw.spawns)



@pytest.mark.skipif(not harness.BL.exists(), reason="bl not built")
@pytest.mark.parametrize("case", [c for c in CASES if c.name not in FALLBACK_CASES and not c.supervised],
                         ids=[c.name for c in CASES if c.name not in FALLBACK_CASES and not c.supervised])
def test_release_pre_edit_outcome(case, root):
    _release_compare("bl", case, root)


@pytest.mark.skipif(not harness.BL.exists(), reason="bl not built")
@pytest.mark.parametrize("name", ["native_first_edit", "fresh_stamp_short_circuits",
                                  "missing_cache_no_stamp", "unscoped_slug", "edit_other_repo"])
def test_release_supported_completion_smoke(name, root):
    case = next(c for c in CASES if c.name == name)
    _release_compare("bl", case, root, require_completion=True)


@pytest.mark.skipif(not harness.BL.exists(), reason="bl not built")
@pytest.mark.parametrize("budget", [None, "99999"])
def test_release_default_and_capped_deadline_with_open_stdin(budget, tmp_path):
    env = {"PATH": "/usr/bin:/bin", "HOME": str(tmp_path), "BL_TRACE_EXIT": "1"}
    if budget is not None:
        env["BUILD_LOOP_RALLY_PRE_EDIT_DEADLINE_MS"] = budget
    started = time.monotonic()
    child = subprocess.Popen([str(harness.BL), "hook", "pre-edit"], env=env,
                             stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    try:
        child.wait(timeout=5)  # Keep stdin open: the production read must stall.
        stdout, stderr = child.stdout.read(), child.stderr.read()
        assert child.returncode == 0 and stdout == b"{}"
        terminal = re.fullmatch(rb"bl: diagnostic: hook=pre-edit reason=watchdog elapsed_ms=([0-9]+)\n", stderr)
        assert terminal is not None, stderr
        assert 1500 <= int(terminal[1]) < 2500, stderr
        assert time.monotonic() - started < 5
    finally:
        if child.poll() is None:
            child.kill()
        child.communicate(timeout=5)


def test_release_validator_rejects_other_room_stamp_and_panic():
    base = harness.Snapshot(0, b"{}", b"bl: diagnostic: hook=pre-edit reason=watchdog elapsed_ms=1500\n",
                            {"repo/.build-loop/rally-hook-throttle/session.stamp": "touched:0"},
                            [("python", "hooks.py", "pre-edit-join-bg", "--workdir", "<root>/other", "--session-id", "session")], 1.5)
    with pytest.raises(AssertionError):
        _check_release_outcome(base, base, Case("cross-room"), "validator", False)
    with pytest.raises(AssertionError):
        _check_release_outcome(replace(base, stderr=base.stderr.replace(b"watchdog", b"panic")), base, Case("panic"), "validator", False)


@pytest.mark.skipif(not harness.PRE_EDIT_SEMANTICS.exists(), reason="semantic example not built")
def test_semantic_runner_rejects_fallback(root):
    case = Case("reject-fallback", env={"BUILD_LOOP_RALLY_DEBUG": "1"})
    snap, _ = harness.run("semantics", case, root)
    assert snap.rc == 75
    assert snap.stdout == b"" and not snap.spawns and not snap.files
    assert snap.stderr == b"pre-edit semantic runner: unexpected fallback\n"
