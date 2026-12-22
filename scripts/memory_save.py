#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2025-2026 Tyrone Ross, Jr <46267523+tyroneross@users.noreply.github.com>
# SPDX-License-Identifier: Apache-2.0
"""Commit every memory record that was written but not committed.

``memory_writer.write()`` commits its own file, but decision capture, the
backlog mirror, retrospectives, design reviews and other writers put files in
the memory repo without committing. On 2026-12-21 that left 13,406 records on
disk only. This command is the one save path for all of them, present and
future: it commits new and modified files by explicit path, whichever writer
produced them.

Rules:
  - Never ``git add -A``. Paths are listed, filtered, then passed to Git.
  - Deletions and renames are left for a person to review.
  - Tool state (hidden folders, SQLite sidecars) is ignored and counted.
  - New files over the size limit and files that match a secret pattern are
    held back and reported, never committed.
  - When only generated index files changed, nothing is committed, so a
    scheduled run cannot loop on index churn.
  - Never pushes. Author and committer stay the repo's default Git identity.
  - An existing ``index.lock`` skips the run; locks are never deleted.

Usage:
  python3 memory_save.py [--memory-dir PATH] [--dry-run] [--json]

Stdlib only. Python 3.11+.
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
import tempfile
from collections import Counter
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import memory_writer as mw  # noqa: E402
import security_scan  # noqa: E402
from _paths import memory_scope, memory_store_root  # noqa: E402

MAX_BYTES = 5 * 1024 * 1024
SIDECAR_SUFFIXES = ("-shm", "-wal", "-journal")
INDEX_NAMES = frozenset({"INDEX.jsonl", "INDEX.md"})
SAVE_STATUSES = frozenset({"??", " M", "M ", "MM", "A ", "AM"})
_COMMIT_TIMEOUT = 300  # A scheduled run can wait for the repo's pre-commit hook.


def _is_index(rel: str) -> bool:
    """Generated index files ride along with records but never trigger a save."""
    return rel.startswith("indexes/") or rel.rsplit("/", 1)[-1] in INDEX_NAMES


def _lane(rel: str) -> str:
    parts = rel.split("/")
    if parts[0] == "projects" and len(parts) > 3:
        return parts[2]
    return parts[0] if len(parts) > 1 else "(root)"


def _is_local_state(rel: str) -> bool:
    """Tool state (hidden folders, SQLite sidecars) is never memory content."""
    return any(part.startswith(".") for part in rel.split("/")) or rel.endswith(SIDECAR_SUFFIXES)


def _hold_reason(root: Path, rel: str, *, untracked: bool) -> str | None:
    """Return why ``rel`` must not be committed, or None when it is safe."""
    if _is_index(rel):
        return None  # Generated from records that were each checked on the way in.
    path = root / rel
    try:
        if path.is_symlink() or not path.is_file():
            return "not a regular file"
        if untracked and path.stat().st_size > MAX_BYTES:
            return f"larger than {MAX_BYTES // (1024 * 1024)} MB"
        text = path.read_bytes().decode("utf-8", errors="ignore")
    except OSError as exc:
        return f"unreadable: {exc.__class__.__name__}"
    if security_scan._PEM_RE.search(text):
        return "possible secret: private key"
    for pattern, label, _fix in security_scan._PROVIDER_KEY_PATTERNS:
        if pattern.search(text):
            return f"possible secret: {label}"
    return None


def pending(root: Path) -> tuple[list[tuple[str, str]], int]:
    """Return ((status, path) for new or modified files, deletions and renames left alone)."""
    r = subprocess.run(
        ["git", "-C", str(root), "status", "--porcelain=v1", "-z", "--untracked-files=all"],
        capture_output=True, text=True, timeout=120, check=True,
    )
    entries = r.stdout.split("\0")
    paths: list[tuple[str, str]] = []
    left = 0
    i = 0
    while i < len(entries):
        entry = entries[i]
        i += 1
        if len(entry) < 4:
            continue
        status, rel = entry[:2], entry[3:]
        if status[0] in "RC":
            i += 1  # -z puts the rename/copy source in the next field.
            left += 1
        elif status in SAVE_STATUSES:
            paths.append((status, rel))
        else:
            left += 1
    return paths, left


def save(root: Path, *, dry_run: bool = False) -> dict:
    """Commit pending records under ``root``. Returns a result dict; never raises."""
    result: dict = {
        "root": str(root), "saved": 0, "by_lane": {}, "held": [],
        "left_for_review": 0, "local_state_ignored": 0,
        "status": "nothing_to_save", "dry_run": dry_run,
    }
    try:
        top = mw._git_out(root, "rev-parse", "--show-toplevel")
        if top is None or Path(top).resolve() != root.resolve():
            result["status"] = "not_a_memory_repo_root"
            return result
        paths, result["left_for_review"] = pending(root)
        keep: list[str] = []
        for status, rel in paths:
            if _is_local_state(rel):
                result["local_state_ignored"] += 1
                continue
            reason = _hold_reason(root, rel, untracked=status == "??")
            if reason:
                result["held"].append({"path": rel, "reason": reason})
            else:
                keep.append(rel)
        records = [p for p in keep if not _is_index(p)]
        if not records:
            return result
        result["by_lane"] = dict(Counter(_lane(p) for p in records).most_common())
        result["saved"] = len(records)
        if dry_run:
            result["status"] = "would_save"
            return result
        if mw._report_index_lock(root, root / records[0]):
            result.update(saved=0, status="git_busy")
            return result
        lanes = ", ".join(f"{lane} {n}" for lane, n in list(result["by_lane"].items())[:4])
        msg = f"memory(save): {len(records)} records ({lanes})"
        with tempfile.NamedTemporaryFile("w", suffix=".paths", delete=True) as fh:
            fh.write("\0".join(keep))
            fh.flush()
            spec = [f"--pathspec-from-file={fh.name}", "--pathspec-file-nul"]
            mw._run_git(["git", "-C", str(root), "add", *spec], timeout=_COMMIT_TIMEOUT)
            mw._run_git(
                ["git", "-C", str(root), "commit", "-q", "-m", msg, *spec],
                timeout=_COMMIT_TIMEOUT,
            )
        result["status"] = "saved"
        result["commit"] = mw._git_out(root, "rev-parse", "--short", "HEAD")
    except subprocess.TimeoutExpired:
        result.update(saved=0, status="git_pending")
    except subprocess.CalledProcessError as exc:
        result.update(saved=0, status="git_failed", error=(exc.stderr or str(exc))[-2000:])
    except Exception as exc:  # noqa: BLE001 - a scheduled job reports, never crashes
        result.update(saved=0, status="error", error=str(exc))
    return result


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    ap.add_argument("--memory-dir", type=Path, default=None)
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)

    if args.memory_dir is None and memory_scope()["mode"] == "sandbox":
        print("memory save skipped: memory is in sandbox mode", file=sys.stderr)
        return 0
    root = (args.memory_dir or memory_store_root()).expanduser()
    result = save(root, dry_run=args.dry_run)
    if args.json:
        print(json.dumps(result, indent=2))
    else:
        print(
            f"memory save: {result['status']}, {result['saved']} records, "
            f"{len(result['held'])} held back, "
            f"{result['left_for_review']} deletions or renames left for review"
        )
        for item in result["held"]:
            print(f"  held: {item['path']} ({item['reason']})", file=sys.stderr)
        if result.get("error"):
            print(f"  error: {result['error']}", file=sys.stderr)
    return 1 if result["status"] in {"git_failed", "error", "not_a_memory_repo_root"} else 0


if __name__ == "__main__":
    raise SystemExit(main())
