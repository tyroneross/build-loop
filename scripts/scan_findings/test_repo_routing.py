# SPDX-FileCopyrightText: 2025-2026 Tyrone Ross, Jr <46267523+tyroneross@users.noreply.github.com>
# SPDX-License-Identifier: Apache-2.0
"""A finding that names a file in a DIFFERENT git repository must not land in the
session repo's backlog or review queue; it is counted and reported instead."""
from __future__ import annotations

import json
import os
import subprocess
import sys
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


def _stop_hook(cwd: Path, lines: list[str], tmp_path: Path, session_id: str = "sess-1") -> str:
    """Run the shipped Stop hook on a fixture transcript; return its sweep log."""
    transcript = tmp_path / f"{session_id}.jsonl"
    transcript.write_text(json.dumps({"type": "assistant", "message": {
        "role": "assistant", "content": [{"type": "text", "text": "\n".join(lines)}],
    }}) + "\n", encoding="utf-8")
    env = {k: v for k, v in os.environ.items() if not k.startswith(("CLAUDE", "GIT_"))}
    env |= {"HOME": str(tmp_path / "home"), "XDG_STATE_HOME": str(tmp_path / "state")}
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
