# SPDX-FileCopyrightText: 2025-2026 Tyrone Ross, Jr <46267523+tyroneross@users.noreply.github.com>
# SPDX-License-Identifier: Apache-2.0
"""A finding that names a file in a DIFFERENT git repository must not land in the
session repo's backlog or review queue; it is counted and reported instead."""
from __future__ import annotations

import fcntl
import json
import os
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

_SCRIPTS_DIR = Path(__file__).resolve().parent.parent
if str(_SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS_DIR))

from scan_findings import __main__ as cli  # noqa: E402


def _git(repo: Path, *args: str) -> None:
    subprocess.run(
        ["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@example.com", *args],
        check=True, capture_output=True,
    )


def _repo(path: Path) -> Path:
    (path / "src").mkdir(parents=True)
    (path / "src" / "hook_health.rs").write_text("x\n", encoding="utf-8")
    _git(path, "init", "-q")
    _git(path, "add", "-A")
    _git(path, "commit", "-qm", "init")
    return path


@pytest.fixture
def repos(tmp_path):
    return _repo(tmp_path / "session-repo"), _repo(tmp_path / "other-repo")


def _sweep(workdir: Path, blocks: list, tmp_path: Path, capsys) -> dict:
    f = tmp_path / "blocks.json"
    f.write_text(json.dumps(blocks), encoding="utf-8")
    assert cli.main([
        "--workdir", str(workdir), "--text-blocks-file", str(f), "--today", "2026-12-22",
        "--print-json", "--lock-file", str(tmp_path / "sweep.lock"),
        "--log-file", str(tmp_path / "sweep.log"),
    ]) == 0
    return json.loads(capsys.readouterr().out)


def _filed(repo: Path) -> list[Path]:
    bl = repo / ".build-loop"
    return [*bl.glob("backlog/items/*.md"), *bl.glob("proposals/*.md")]


def _assert_skipped(out: dict, session: Path, owner: Path) -> None:
    assert out["backlog"] == [] and out["review"] == []
    assert [s["owning_repos"] for s in out["skipped_other_repo"]] == [[str(owner.resolve())]]
    assert _filed(session) == [] and _filed(owner) == []


def test_other_repo_finding_is_skipped_and_reported(repos, tmp_path, capsys):
    session, other = repos
    out = _sweep(session, [
        f"HIGH: A07/LLM06 token hook leak  {other}/src/hook_health.rs:19  ·  spot",
    ], tmp_path, capsys)
    _assert_skipped(out, session, other)
    assert "hook" in out["skipped_other_repo"][0]["title"]
    # The hook discards stdout, so the log must carry the count and the owner too.
    log = (tmp_path / "sweep.log").read_text(encoding="utf-8")
    assert "skipped_other_repo=1" in log and str(other.resolve()) in log


def test_review_route_is_skipped_too(repos, tmp_path, capsys):
    session, other = repos
    out = _sweep(session, [f"Bug: race condition in {other}/src/hook_health.rs worker"], tmp_path, capsys)
    _assert_skipped(out, session, other)


def test_structured_finding_file_field_names_the_owner(repos, tmp_path, capsys):
    session, other = repos
    out = _sweep(session, [json.dumps({
        "severity": "high", "title": "Token is logged in plain text",
        "evidence": "the token reaches the logger", "file": f"{other}/src/hook_health.rs",
    })], tmp_path, capsys)
    _assert_skipped(out, session, other)


def test_own_repo_absolute_path_is_filed(repos, tmp_path, capsys):
    session, _ = repos
    out = _sweep(session, [f"HIGH: token leak in {session}/src/hook_health.rs:3"], tmp_path, capsys)
    assert len(out["backlog"]) == 1 and out["skipped_other_repo"] == []


@pytest.mark.parametrize("text", [
    "HIGH: token leak in src/hook_health.rs:3",
    "HIGH: token leak in other-repo/src/hook_health.rs:3",
    "HIGH: token leak written to /no-such-root-dir/tmp/output.log",
])
def test_relative_or_unowned_paths_keep_current_behavior(repos, tmp_path, capsys, text):
    out = _sweep(repos[0], [text], tmp_path, capsys)
    assert len(out["backlog"]) == 1 and out["skipped_other_repo"] == []


def test_linked_worktrees_resolve_to_primary_repo(repos, tmp_path, capsys):
    session, other = repos
    session_wt, other_wt = tmp_path / "swt", tmp_path / "owt"
    _git(session, "worktree", "add", "-q", str(session_wt))
    _git(other, "worktree", "add", "-q", str(other_wt))
    # Same repo family in either direction -> filed.
    out = _sweep(session_wt, [f"HIGH: token leak in {session}/src/hook_health.rs:3"], tmp_path, capsys)
    assert len(out["backlog"]) == 1 and out["skipped_other_repo"] == []
    # Another repo's worktree -> skipped, attributed to that repo's primary checkout.
    out = _sweep(session, [f"HIGH: token leak in {other_wt}/src/hook_health.rs:9"], tmp_path, capsys)
    _assert_skipped(out, session, other)


def test_symlinked_alias_resolves_to_one_repo(repos, tmp_path, capsys):
    session, other = repos
    (tmp_path / "Session Alias").symlink_to(session)
    (tmp_path / "Other Alias").symlink_to(other)
    out = _sweep(session, [
        f"HIGH: token leak in {tmp_path}/Other Alias/src/hook_health.rs:3",
    ], tmp_path, capsys)
    _assert_skipped(out, session, other)
    out = _sweep(session, [
        f"HIGH: token leak in {tmp_path}/Session Alias/src/hook_health.rs:3",
    ], tmp_path, capsys)
    assert len(out["backlog"]) == 1 and out["skipped_other_repo"] == []


@pytest.mark.parametrize("gone", [
    "other-repo/src/deleted/gone.rs:4",            # file and directory deleted
    "other-repo.worktrees/removed/src/gone.rs:4",  # whole <repo>.worktrees/ removed
])
def test_missing_path_still_finds_its_repo(repos, tmp_path, capsys, gone):
    session, other = repos
    out = _sweep(session, [f"HIGH: token leak in {tmp_path}/{gone}"], tmp_path, capsys)
    _assert_skipped(out, session, other)


def test_removed_worktree_in_project_layout(repos, tmp_path, capsys):
    """``<project>/repo`` + ``<project>/worktrees/<name>``, worktree since removed."""
    owner = _repo(tmp_path / "project" / "repo")
    (tmp_path / "project" / "worktrees").mkdir()
    out = _sweep(repos[0], [
        f"HIGH: token leak in {tmp_path}/project/worktrees/gone/src/x.rs:4",
    ], tmp_path, capsys)
    _assert_skipped(out, repos[0], owner)


def test_several_repos(repos, tmp_path, capsys):
    session, other = repos
    third = _repo(tmp_path / "third-repo")
    out = _sweep(session, [
        f"HIGH: token leak in {other}/src/hook_health.rs and {session}/src/hook_health.rs",
        f"HIGH: schema drift between {other}/src/hook_health.rs, {third}/src/hook_health.rs",
    ], tmp_path, capsys)
    assert len(out["backlog"]) == 1  # cites the session repo too -> filed here
    assert [s["owning_repos"] for s in out["skipped_other_repo"]] == [
        sorted([str(other.resolve()), str(third.resolve())])
    ]


def test_workdir_outside_git_keeps_current_behavior(repos, tmp_path, capsys):
    plain = tmp_path / "plain"
    plain.mkdir()
    out = _sweep(plain, [f"HIGH: token leak in {repos[1]}/src/hook_health.rs:3"], tmp_path, capsys)
    assert len(out["backlog"]) == 1 and out["skipped_other_repo"] == []


# --- the live Stop-hook path: stdout is discarded, so the record must survive ---

_HOOK = _SCRIPTS_DIR.parent / "hooks" / "stop-transcript-sweep.sh"


def _stop_hook(cwd: Path, lines: list[str], tmp_path: Path, session_id: str = "sess-1",
               path_env: str | None = None) -> str:
    """Run the shipped Stop hook on a fixture transcript; return its sweep log."""
    transcript = tmp_path / f"{session_id}.jsonl"
    transcript.write_text(json.dumps({"type": "assistant", "message": {
        "role": "assistant", "content": [{"type": "text", "text": "\n".join(lines)}],
    }}) + "\n", encoding="utf-8")
    env = {k: v for k, v in os.environ.items() if not k.startswith(("CLAUDE", "GIT_"))}
    env |= {"HOME": str(tmp_path / "home"), "XDG_STATE_HOME": str(tmp_path / "state")}
    if path_env:
        env["PATH"] = path_env
    log = tmp_path / "state" / "build-loop" / "findings-scan.log"
    before = log.read_text(encoding="utf-8") if log.exists() else ""
    proc = subprocess.run(
        ["bash", str(_HOOK), "findings"], env=env, cwd=cwd, capture_output=True, text=True,
        input=json.dumps({"session_id": session_id, "transcript_path": str(transcript), "cwd": str(cwd)}),
    )
    assert proc.returncode == 0 and proc.stdout == "{}"
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline:
        new = log.read_text(encoding="utf-8")[len(before):] if log.exists() else ""
        if "] done " in new or "no findings detected" in new:
            time.sleep(0.2)  # per-owner lines follow the summary line
            return log.read_text(encoding="utf-8")[len(before):]
        time.sleep(0.05)
    raise AssertionError(f"sweep did not finish: {new!r}")


def _records(repo: Path) -> list[dict]:
    f = repo / ".build-loop" / "skipped-findings" / "records.jsonl"
    return [json.loads(ln) for ln in f.read_text(encoding="utf-8").splitlines()] if f.exists() else []


def test_hook_records_the_full_skipped_finding_once(repos, tmp_path):
    session, other = repos
    # No .gitignore here: many repos do not ignore .build-loop/ themselves.
    text = f"token leak in {other}/src/hook_health.rs:19 " + "because the value is logged " * 12 + "END"
    log = _stop_hook(session, [f"HIGH: {text}"], tmp_path)
    assert "skipped_other_repo=1" in log
    [rec] = _records(session)
    assert rec["title"] == rec["text"] == text
    assert rec["cited_paths"] == [f"{other}/src/hook_health.rs:19"]
    assert rec["owning_repos"] == [str(other.resolve())]
    assert (rec["severity"], rec["session_id"]) == ("high", "sess-1")
    assert rec["transcript"].endswith("sess-1.jsonl") and rec["recorded_at"]
    assert _filed(session) == [] and not (other / ".build-loop").exists()
    subprocess.run(["git", "-C", str(session), "check-ignore", "-q",
                    ".build-loop/skipped-findings/records.jsonl"], check=True)
    # Later sweeps, same or different session: counted again, recorded once.
    for sid in ("sess-1", "sess-2"):
        assert "skipped_other_repo=1" in _stop_hook(session, [f"HIGH: {text}"], tmp_path, sid)
    assert len(_records(session)) == 1


def test_hook_record_failure_is_logged_and_not_counted_as_skipped(repos, tmp_path):
    session, other = repos
    target = session / ".build-loop" / "skipped-findings" / "records.jsonl"
    target.mkdir(parents=True)  # unwritable: a directory sits at the record path
    text = f"token leak in {other}/src/hook_health.rs:19"
    log = _stop_hook(session, [f"HIGH: {text}"], tmp_path)
    assert "skipped_other_repo=0 skip_record_failed=1" in log
    assert "NOT RECORDED" in log and text in log
    target.rmdir()
    assert "skip_record_failed=0" in _stop_hook(session, [f"HIGH: {text}"], tmp_path)
    assert len(_records(session)) == 1  # the next sweep recovers it


def test_hook_worktree_session_records_in_the_primary_repo(repos, tmp_path):
    session, other = repos
    wt = tmp_path / "swt"
    _git(session, "worktree", "add", "-q", str(wt))
    _stop_hook(wt, [f"HIGH: token leak in {other}/src/hook_health.rs:19"], tmp_path)
    assert len(_records(session)) == 1 and _records(wt) == []


def test_hook_long_path_finding_is_not_dropped_as_too_short(repos, tmp_path):
    session, _ = repos
    path = "src/" + "long_directory_name/" * 10 + "hook_health.rs:19"
    log = _stop_hook(session, [f"HIGH: {path} leaks the token"], tmp_path)
    assert "detected=1 backlog=1" in log
    assert len(_filed(session)) == 1


# --- review follow-ups ------------------------------------------------------

@pytest.mark.parametrize("tool_dir", [
    "brew/bin", "py/lib/python3.14/site-packages/pkg", "home/.pyenv/shims", "web/node_modules/pkg",
])
def test_tool_install_paths_are_no_known_repo(repos, tmp_path, capsys, monkeypatch, tool_dir):
    session, other = repos
    monkeypatch.setattr(cli, "_TOOL_PREFIXES", (str(tmp_path / "brew"),), raising=False)
    root = _repo(tmp_path / tool_dir.split("/")[0])  # the install root is itself a git repo
    (tmp_path / tool_dir).mkdir(parents=True)
    out = _sweep(session, [
        f"HIGH: scripts/foo.py crashes under {tmp_path}/{tool_dir}/python3 on import",
        f"HIGH: token leak in {other}/src/hook_health.rs seen from {tmp_path}/{tool_dir}/x.py",
    ], tmp_path, capsys)
    assert len(out["backlog"]) == 1
    # A tool path beside another repo's file neither owns nor rescues the finding.
    assert [s["owning_repos"] for s in out["skipped_other_repo"]] == [[str(other.resolve())]]
    assert str(root) not in json.dumps(out["skipped_other_repo"][0]["owning_repos"])


@pytest.mark.skipif(not Path("/opt/homebrew/.git").exists(), reason="no Homebrew git checkout")
def test_real_homebrew_path_is_filed(repos, tmp_path, capsys):
    out = _sweep(repos[0], [
        "HIGH: scripts/foo.py crashes under /opt/homebrew/bin/python3 on import",
    ], tmp_path, capsys)
    assert len(out["backlog"]) == 1 and out["skipped_other_repo"] == []


@pytest.mark.parametrize("suffix", ["src/hook_health.rs:3", "src/deleted/gone.rs:3"])
@pytest.mark.parametrize("respell", [
    lambda p: p.replace("session-repo", "SESSION-REPO"),
    lambda p: p.replace("/private/", "/PRIVATE/", 1),
])
def test_own_repo_in_other_letter_case_is_filed(repos, tmp_path, capsys, respell, suffix):
    session, _ = repos
    spelled = respell(str(session))
    if spelled == str(session) or not os.path.isdir(spelled):
        pytest.skip("case-sensitive filesystem or no /private prefix")
    out = _sweep(session, [f"HIGH: token leak in {spelled}/{suffix} right here"], tmp_path, capsys)
    assert len(out["backlog"]) == 1 and out["skipped_other_repo"] == []


@pytest.mark.skipif(os.geteuid() == 0, reason="root can read everything")
@pytest.mark.parametrize("path_env", [None, "/usr/bin:/bin"], ids=["default-python", "system-python"])
def test_hook_unreadable_directory_does_not_abort_the_sweep(repos, tmp_path, path_env):
    """Path.exists() raises PermissionError here on Python < 3.14."""
    session, other = repos
    locked = tmp_path / "locked"
    locked.mkdir()
    locked.chmod(0)
    try:
        log = _stop_hook(session, [
            f"HIGH: token leak in {other}/src/hook_health.rs:19",
            f"HIGH: launchd plist under {locked}/Library leaks the token",
            "HIGH: token leak in src/hook_health.rs:3",
        ], tmp_path, path_env=path_env)
    finally:
        locked.chmod(0o700)
    assert "detected=3 backlog=2" in log and "skipped_other_repo=1" in log
    assert len(_records(session)) == 1


def test_routing_error_files_that_finding_and_continues(repos, tmp_path, capsys, monkeypatch):
    session, other = repos
    real = cli._split_cited_path

    def broken(text):
        if "boom" in text:
            raise RuntimeError("routing failed")
        return real(text)

    monkeypatch.setattr(cli, "_split_cited_path", broken)
    out = _sweep(session, [
        f"HIGH: token leak in {other}/src/hook_health.rs:19",
        f"HIGH: token leak in {other}/boom/x.rs:1",
        "HIGH: token leak in src/hook_health.rs:3",
    ], tmp_path, capsys)
    assert len(out["backlog"]) == 2 and len(out["skipped_other_repo"]) == 1
    assert len(_records(session)) == 1
    assert "routing failed" in (tmp_path / "sweep.log").read_text(encoding="utf-8")


def test_hook_session_id_starting_with_dashes(repos, tmp_path):
    session, other = repos
    _stop_hook(session, [f"HIGH: token leak in {other}/src/hook_health.rs:19"], tmp_path, "--strict")
    assert [r["session_id"] for r in _records(session)] == ["--strict"]


def test_held_record_lock_times_out_as_not_recorded(repos, tmp_path, capsys):
    session, other = repos
    record = session / ".build-loop" / "skipped-findings" / "records.jsonl"
    record.parent.mkdir(parents=True)
    holder = record.open("a+b")
    fcntl.flock(holder, fcntl.LOCK_EX)
    release = threading.Timer(6, lambda: fcntl.flock(holder, fcntl.LOCK_UN))
    release.start()
    try:
        out = _sweep(session, [f"HIGH: token leak in {other}/src/hook_health.rs:19"], tmp_path, capsys)
    finally:
        release.cancel()
        holder.close()
    assert out["skipped_other_repo"] == [] and len(out["skip_record_failed"]) == 1
    assert "NOT RECORDED" in (tmp_path / "sweep.log").read_text(encoding="utf-8")


def test_superproject_finding_in_its_submodule_is_filed(repos, tmp_path, capsys):
    session, other = repos
    _git(session, "-c", "protocol.file.allow=always", "submodule", "add", "-q", str(other), "sub")
    out = _sweep(session, [f"HIGH: token leak in {session}/sub/src/hook_health.rs:3"], tmp_path, capsys)
    assert len(out["backlog"]) == 1 and out["skipped_other_repo"] == []


def _json_finding(path: Path, severity: str = "high") -> str:
    return json.dumps({"severity": severity, "title": "Token is logged in plain text",
                       "evidence": "the token reaches the logger", "file": f"{path}:3"})


@pytest.mark.parametrize("foreign_first", [True, False])
def test_same_finding_in_both_repos_is_filed_and_recorded(repos, tmp_path, capsys, foreign_first):
    """Only the file differs, so the two share a finding_hash."""
    session, other = repos
    blocks = [_json_finding(r / "src/hook_health.rs") for r in (other, session)]
    out = _sweep(session, blocks if foreign_first else blocks[::-1], tmp_path, capsys)
    assert len(out["backlog"]) == 1 and len(_filed(session)) == 1
    assert [r["owning_repos"] for r in _records(session)] == [[str(other.resolve())]]


def test_most_urgent_restatement_still_wins(repos, tmp_path, capsys):
    session, _ = repos
    path = session / "src/hook_health.rs"
    out = _sweep(session, [_json_finding(path, "medium"), _json_finding(path)], tmp_path, capsys)
    assert len(out["backlog"]) == 1
    assert "priority: P1" in _filed(session)[0].read_text(encoding="utf-8")


@pytest.mark.parametrize("link", [
    ".build-loop", ".build-loop/skipped-findings", ".build-loop/skipped-findings/.gitignore",
    ".build-loop/skipped-findings/records.jsonl"])
def test_record_never_writes_through_a_symlink(repos, tmp_path, capsys, link):
    session, other = repos
    is_file = link.endswith((".gitignore", ".jsonl"))
    (session / link).parent.mkdir(parents=True, exist_ok=True)
    (session / link).symlink_to(other / "src" / "hook_health.rs" if is_file else other / "src")
    before = {p: p.read_bytes() for p in (other / "src").iterdir()}
    out = _sweep(session, [f"HIGH: token hook leak {other}/src/hook_health.rs:19"], tmp_path, capsys)
    assert {p: p.read_bytes() for p in (other / "src").iterdir()} == before
    assert len(out["skip_record_failed"]) == 1


def test_plain_folder_beside_a_checkout_is_not_that_repo(tmp_path, capsys):
    """Only a REMOVED worktree borrows its sibling's identity; the session exists."""
    checkout, other = _repo(tmp_path / "project" / "repo"), _repo(tmp_path / "other-repo")
    notes = tmp_path / "project" / "worktrees" / "notes"
    notes.mkdir(parents=True)
    out = _sweep(notes, [f"HIGH: token hook leak {other}/src/hook_health.rs:19"], tmp_path, capsys)
    assert not (checkout / ".build-loop").exists()
    assert len(out["backlog"]) == 1 and len(_filed(notes)) == 1


@pytest.mark.parametrize("linked", [False, True])
def test_ownership_needs_no_working_git(repos, tmp_path, capsys, monkeypatch, linked):
    """Git may be missing, slow, or refuse a repo another user owns."""
    session, other = repos
    cited = other
    if linked:
        cited = tmp_path / "elsewhere"
        _git(other, "worktree", "add", "-q", str(cited))
    real = subprocess.run

    def no_git(cmd, *a, **k):
        if cmd[0] == "git":
            raise FileNotFoundError("git")
        return real(cmd, *a, **k)
    monkeypatch.setattr(subprocess, "run", no_git)
    out = _sweep(session, [f"HIGH: token hook leak {cited}/src/hook_health.rs:19"], tmp_path, capsys)
    _assert_skipped(out, session, other)


def test_own_installed_tool_does_not_claim_a_foreign_finding(repos, tmp_path, capsys):
    session, other = repos
    lib = session / "node_modules" / "lib"
    lib.mkdir(parents=True)
    out = _sweep(session, [
        f"HIGH: token hook leak {other}/src/hook_health.rs:19 reached from {lib}/index.js",
    ], tmp_path, capsys)
    _assert_skipped(out, session, other)


def test_pruned_worktree_still_names_its_repo(repos, tmp_path, capsys):
    """The folder survives; git's record of it in ``.git/worktrees`` does not."""
    session, other = repos
    linked = tmp_path / "elsewhere"
    _git(other, "worktree", "add", "-q", str(linked))
    shutil.rmtree(other / ".git" / "worktrees")
    out = _sweep(session, [f"HIGH: token hook leak {linked}/src/hook_health.rs:19"], tmp_path, capsys)
    _assert_skipped(out, session, other)


def test_separate_git_dirs_are_separate_repos(tmp_path, capsys):
    """Git dirs side by side, inside a folder that is itself another checkout."""
    metadata = _repo(tmp_path / "metadata")
    a, b = tmp_path / "a", tmp_path / "b"
    for r in (a, b):
        r.mkdir()
        _git(r, "init", "-q", "--separate-git-dir", str(metadata / f"{r.name}.git"))
    out = _sweep(a, [f"HIGH: token hook leak {b}/main.rs:19"], tmp_path, capsys)
    _assert_skipped(out, a, b)
    assert len(_records(a)) == 1 and not (metadata / ".build-loop").exists()


def test_sibling_submodules_are_separate_repos(repos, tmp_path, capsys):
    session, other = repos
    for name in ("alpha", "beta"):
        _git(session, "-c", "protocol.file.allow=always", "submodule", "add", "-q", str(other), name)
    out = _sweep(session / "alpha", [f"HIGH: token hook leak {session}/beta/src/hook_health.rs:19"],
                 tmp_path, capsys)
    _assert_skipped(out, session / "alpha", session / "beta")
    assert len(_records(session / "alpha")) == 1


def test_worktrees_of_sibling_bare_repos_are_separate(repos, tmp_path, capsys):
    source, _ = repos
    for name in ("a", "b"):
        _git(source, "clone", "-q", "--bare", ".", str(tmp_path / f"{name}.git"))
        _git(tmp_path / f"{name}.git", "worktree", "add", "-q", str(tmp_path / name))
    a, bare_b = tmp_path / "a", tmp_path / "b.git"
    for cited in (tmp_path / "b" / "src/hook_health.rs", bare_b / "config"):
        out = _sweep(a, [f"HIGH: token hook leak {cited}"], tmp_path, capsys)
        _assert_skipped(out, a, bare_b)
    assert len(_records(a)) == 2


def test_own_folder_named_worktrees_beside_a_nested_checkout(repos, tmp_path, capsys):
    session, _ = repos
    _repo(session / "repo")
    notes = session / "worktrees" / "notes" / "src"
    notes.mkdir(parents=True)
    for cited in (notes / "hook_health.rs", session / "worktrees" / "gone" / "x.rs"):
        out = _sweep(session, [f"HIGH: {cited.name} token leak {cited}"], tmp_path, capsys)
        assert out["skipped_other_repo"] == [] and len(out["backlog"]) == 1


def test_removed_worktree_in_a_managed_subfolder(tmp_path, capsys):
    session, checkout = _repo(tmp_path / "session-repo"), _repo(tmp_path / "project" / "repo")
    (tmp_path / "project" / "worktrees" / "managed" / "tool").mkdir(parents=True)
    cited = tmp_path / "project" / "worktrees" / "managed" / "tool" / "gone" / "x.rs"
    out = _sweep(session, [f"HIGH: token hook leak {cited}"], tmp_path, capsys)
    _assert_skipped(out, session, checkout)


def test_repeated_finding_is_routed_once(repos, tmp_path, capsys, monkeypatch):
    """Routing every repetition used up the budget and filed nothing."""
    session, _ = repos
    calls = []
    real = cli._other_repos_cited
    monkeypatch.setattr(cli, "_other_repos_cited", lambda *a: calls.append(a) or real(*a))
    text = f"HIGH: token hook leak {session}/src/hook_health.rs:19"
    out = _sweep(session, [text] * 500, tmp_path, capsys)
    assert len(out["backlog"]) == 1 and len(calls) == 1


@pytest.mark.skipif(os.geteuid() == 0, reason="root reads everything")
def test_unreadable_git_file_in_own_worktree_is_filed(repos, tmp_path, capsys):
    session, _ = repos
    linked = tmp_path / "elsewhere"
    _git(session, "worktree", "add", "-q", str(linked))
    (linked / ".git").chmod(0)
    out = _sweep(session, [f"HIGH: token hook leak {linked}/src/hook_health.rs:19"], tmp_path, capsys)
    assert out["skipped_other_repo"] == [] and len(out["backlog"]) == 1


@pytest.mark.skipif(os.geteuid() == 0, reason="root reads everything")
def test_inaccessible_foreign_git_dir_still_names_its_repo(repos, tmp_path, capsys):
    session, other = repos
    (other / ".git").chmod(0)
    try:
        out = _sweep(session, [f"HIGH: token hook leak {other}/src/hook_health.rs:19"], tmp_path, capsys)
    finally:
        (other / ".git").chmod(0o755)
    _assert_skipped(out, session, other)


def test_own_path_after_long_text_keeps_the_finding_here(repos, tmp_path, capsys):
    session, other = repos
    cand = cli.FindingCandidate(
        severity="high", title="t", route="backlog", source_kind="structured_json", agent="a",
        evidence=f"{other}/src/x.rs {'pad ' * 1100} {session}/src/hook_health.rs")
    assert cli._other_repos_cited(cand, cli._owning_repo(session)) == {}


def test_skipped_restatements_keep_the_most_urgent(repos, tmp_path, capsys):
    session, other = repos
    path = other / "src/hook_health.rs"
    _sweep(session, [_json_finding(path, "low"), _json_finding(path)], tmp_path, capsys)
    assert [r["severity"] for r in _records(session)] == ["high"]


def test_stale_worktree_never_writes_to_the_repo_now_at_its_old_path(tmp_path, capsys):
    primary, other = _repo(tmp_path / "a"), _repo(tmp_path / "other-repo")
    linked = tmp_path / "linked"
    _git(primary, "worktree", "add", "-q", str(linked))
    primary.rename(tmp_path / "b")
    replacement = _repo(tmp_path / "a")
    out = _sweep(linked, [f"HIGH: token hook leak {other}/src/hook_health.rs:19"], tmp_path, capsys)
    assert not (replacement / ".build-loop").exists()
    assert len(out["backlog"]) == 1 and len(_filed(linked)) == 1


def test_submodule_inside_a_linked_worktree_is_own(repos, tmp_path, capsys):
    session, other = repos
    linked = tmp_path / "linked"
    _git(session, "worktree", "add", "-q", str(linked))
    _git(linked, "-c", "protocol.file.allow=always", "submodule", "add", "-q", str(other), "alpha")
    for workdir in (linked, session):
        out = _sweep(workdir, [f"HIGH: token hook leak {linked}/alpha/src/hook_health.rs:19"],
                     tmp_path, capsys)
        assert out["skipped_other_repo"] == [] and len(out["backlog"]) == 1


def test_local_restatements_dedup_as_if_there_were_no_routing(repos, tmp_path, capsys):
    session, _ = repos
    def finding(title, severity, evidence):
        return json.dumps({"severity": severity, "title": title, "evidence": evidence,
                           "file": f"src/{title.split()[0]}.py"})
    logger = "the token reaches the logger"
    out = _sweep(session, [
        finding("worker leaks the token", "low", logger),
        finding("scheduler leaks the token", "high", logger),
        finding("worker leaks the token", "high", logger),
        finding("worker leaks the token", "high", "the token reaches the crash reporter"),
    ], tmp_path, capsys)
    assert len(out["backlog"]) == 2


def test_foreign_file_names_with_spaces_stay_distinct(repos, tmp_path, capsys):
    session, other = repos
    blocks = [_json_finding(other / "src" / name) for name in ("User Model.swift", "User View.swift")]
    for _ in range(2):  # the second sweep adds nothing
        _sweep(session, blocks, tmp_path, capsys)
    assert [Path(r["file"]).name for r in _records(session)] == ["User Model.swift:3", "User View.swift:3"]


def test_findings_left_when_routing_time_runs_out_are_filed_here(repos, tmp_path, capsys, monkeypatch):
    session, other = repos
    monkeypatch.setattr(cli, "ROUTING_BUDGET_SHARE", 0)
    out = _sweep(session, [f"HIGH: token hook leak {other}/src/hook_health.rs:19"], tmp_path, capsys)
    assert len(out["backlog"]) == 1 and out["skipped_other_repo"] == []
    assert "routing time" in (tmp_path / "sweep.log").read_text(encoding="utf-8")


@pytest.mark.parametrize("kind", ["cloned", "other letter case", "linked worktree", "commented"])
def test_submodule_that_keeps_its_own_git_dir_is_own(repos, tmp_path, capsys, kind):
    """``git submodule add`` over an existing checkout leaves its git dir where it was."""
    session, other = repos
    nested = session / "libs" / "alpha"
    if kind == "linked worktree":
        _git(other, "worktree", "add", "-q", "--detach", str(nested))
    else:
        _git(other, "clone", "-q", ".", str(nested))
    _git(session, "submodule", "add", "-q", str(other), "libs/alpha")
    if kind == "commented":
        modules = session / ".gitmodules"
        modules.write_text(modules.read_text().replace("libs/alpha\n", "libs/alpha  # shared\n"))
    cited = session / "libs" / "ALPHA" if kind == "other letter case" else nested
    if not cited.is_dir():
        pytest.skip("case-sensitive file system")
    out = _sweep(session, [f"HIGH: token hook leak {cited}/src/hook_health.rs:19"], tmp_path, capsys)
    assert out["skipped_other_repo"] == [] and len(out["backlog"]) == 1


def test_unrelated_checkout_inside_the_session_repo_is_foreign(repos, tmp_path, capsys):
    session, other = repos
    nested = session / "libs" / "alpha"
    _git(other, "clone", "-q", ".", str(nested))
    out = _sweep(session, [f"HIGH: token hook leak {nested}/src/hook_health.rs:19"], tmp_path, capsys)
    _assert_skipped(out, session, nested)
