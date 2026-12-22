#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2025-2026 Tyrone Ross, Jr <46267523+tyroneross@users.noreply.github.com>
# SPDX-License-Identifier: Apache-2.0
"""Tests for memory_save.py. Zero deps. Run: python3 test_memory_save.py"""
from __future__ import annotations

import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import memory_save as ms  # noqa: E402


def _git(root: Path, *args: str) -> str:
    r = subprocess.run(
        ["git", "-C", str(root), *args], capture_output=True, text=True, check=True,
    )
    return r.stdout


class MemorySaveTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name).resolve() / "memory"
        self.root.mkdir()
        _git(self.root, "init", "-q")
        _git(self.root, "config", "user.email", "test@example.invalid")
        _git(self.root, "config", "user.name", "Test")
        self._write("projects/app/lessons/old.md", "old lesson\n")
        self._write("projects/app/lessons/gone.md", "to delete\n")
        self._write("indexes/INDEX.jsonl", "{}\n")
        _git(self.root, "add", ".")
        _git(self.root, "commit", "-q", "-m", "seed")

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _write(self, rel: str, text: str) -> Path:
        path = self.root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        return path

    def _committed(self) -> set[str]:
        return set(_git(self.root, "ls-files").split())

    def test_commits_new_and_modified_records_from_any_writer(self):
        self._write("projects/app/decisions/0001-pick.md", "decision\n")
        self._write("projects/app/backlog/ITEM-1.md", "backlog\n")
        self._write("retrospectives/2026-12-21/run.md", "retro\n")
        self._write("projects/app/lessons/old.md", "old lesson, revised\n")
        self._write("indexes/INDEX.jsonl", "{}\n{}\n")

        result = ms.save(self.root)

        self.assertEqual(result["status"], "saved")
        self.assertEqual(result["saved"], 4)
        self.assertEqual(result["by_lane"]["decisions"], 1)
        self.assertEqual(_git(self.root, "status", "--porcelain"), "")
        self.assertIn("projects/app/decisions/0001-pick.md", self._committed())
        self.assertIn("memory(save): 4 records", _git(self.root, "log", "-1", "--format=%s"))

    def test_leaves_deletions_for_review(self):
        (self.root / "projects/app/lessons/gone.md").unlink()
        self._write("projects/app/decisions/0002-keep.md", "decision\n")

        result = ms.save(self.root)

        self.assertEqual(result["saved"], 1)
        self.assertEqual(result["left_for_review"], 1)
        self.assertIn("projects/app/lessons/gone.md", self._committed())
        self.assertIn(" D projects/app/lessons/gone.md", _git(self.root, "status", "--porcelain"))

    def test_index_only_changes_do_not_commit(self):
        self._write("indexes/INDEX.jsonl", "{}\n{}\n")
        head = _git(self.root, "rev-parse", "HEAD")

        result = ms.save(self.root)

        self.assertEqual(result["status"], "nothing_to_save")
        self.assertEqual(_git(self.root, "rev-parse", "HEAD"), head)

    def test_holds_back_secrets_hidden_paths_and_sidecars(self):
        fake_key = "AKIA" + "ABCDEFGHIJKLMNOP"
        self._write("projects/app/lessons/leak.md", f"key {fake_key}\n")
        self._write(".ibr/session.json", "{}\n")
        self._write("indexes/graph.sqlite-wal", "x")
        self._write("projects/app/lessons/fine.md", "fine\n")

        result = ms.save(self.root)

        self.assertEqual(result["saved"], 1)
        held = {item["path"]: item["reason"] for item in result["held"]}
        self.assertIn("possible secret", held["projects/app/lessons/leak.md"])
        self.assertEqual(list(held), ["projects/app/lessons/leak.md"])
        self.assertEqual(result["local_state_ignored"], 2)
        committed = self._committed()
        self.assertIn("projects/app/lessons/fine.md", committed)
        self.assertNotIn("projects/app/lessons/leak.md", committed)
        self.assertNotIn(".ibr/session.json", committed)

    def test_does_not_commit_files_another_writer_staged_outside_the_list(self):
        self._write("projects/app/lessons/leak.md", "-----BEGIN " + "PRIVATE KEY-----\n")
        _git(self.root, "add", "projects/app/lessons/leak.md")
        self._write("projects/app/decisions/0003-ok.md", "decision\n")

        result = ms.save(self.root)

        self.assertEqual(result["saved"], 1)
        self.assertNotIn(
            "projects/app/lessons/leak.md",
            _git(self.root, "show", "--name-only", "--format=", "HEAD"),
        )

    def test_large_tracked_index_rides_along_but_large_new_file_is_held(self):
        big = "x" * (ms.MAX_BYTES + 1)
        self._write("indexes/INDEX.jsonl", big)
        self._write("projects/app/raw/dump.bin", big)
        self._write("projects/app/decisions/0006-ok.md", "decision\n")

        result = ms.save(self.root)

        self.assertEqual(result["saved"], 1)
        self.assertEqual([i["path"] for i in result["held"]], ["projects/app/raw/dump.bin"])
        self.assertEqual(_git(self.root, "status", "--porcelain").strip(), "?? projects/app/raw/")

    def test_dry_run_commits_nothing(self):
        self._write("projects/app/decisions/0004-dry.md", "decision\n")
        head = _git(self.root, "rev-parse", "HEAD")

        result = ms.save(self.root, dry_run=True)

        self.assertEqual(result["status"], "would_save")
        self.assertEqual(result["saved"], 1)
        self.assertEqual(_git(self.root, "rev-parse", "HEAD"), head)

    def test_existing_index_lock_skips_and_keeps_the_lock(self):
        self._write("projects/app/decisions/0005-busy.md", "decision\n")
        lock = self.root / ".git" / "index.lock"
        lock.write_text("", encoding="utf-8")

        result = ms.save(self.root)

        self.assertEqual(result["status"], "git_busy")
        self.assertEqual(result["saved"], 0)
        self.assertTrue(lock.exists())

    def test_refuses_a_folder_that_is_not_the_repo_root(self):
        result = ms.save(self.root / "projects")
        self.assertEqual(result["status"], "not_a_memory_repo_root")

    def test_paths_with_spaces_are_saved(self):
        self._write("projects/app/decisions/a name with spaces.md", "decision\n")

        result = ms.save(self.root)

        self.assertEqual(result["saved"], 1)
        self.assertEqual(_git(self.root, "status", "--porcelain"), "")


if __name__ == "__main__":
    unittest.main()
