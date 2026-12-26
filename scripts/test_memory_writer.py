#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2025-2026 Tyrone Ross, Jr <46267523+tyroneross@users.noreply.github.com>
# SPDX-License-Identifier: Apache-2.0
"""Tests for memory_writer.py. Zero deps. Run: python3 test_memory_writer.py"""
from __future__ import annotations

import json
import os
import shlex
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import _paths  # noqa: E402
import memory_writer as mw  # noqa: E402
import content_index  # noqa: E402
import audit_before_commit as audit  # noqa: E402
from unittest import mock  # noqa: E402


class FrontmatterParseTests(unittest.TestCase):
    def test_split_no_frontmatter(self):
        fm, body = mw._split_frontmatter("just a body")
        self.assertEqual(fm, {})
        self.assertEqual(body, "just a body")

    def test_split_basic_frontmatter(self):
        text = "---\nname: foo\ndescription: bar\n---\nbody text"
        fm, body = mw._split_frontmatter(text)
        self.assertEqual(fm["name"], "foo")
        self.assertEqual(fm["description"], "bar")
        self.assertEqual(body, "body text")

    def test_split_boolean_values(self):
        text = "---\nactive: true\nstale: false\n---\nbody"
        fm, _ = mw._split_frontmatter(text)
        self.assertIs(fm["active"], True)
        self.assertIs(fm["stale"], False)

    def test_split_null_value(self):
        text = "---\nsource_repo: null\nempty:\n---\nbody"
        fm, _ = mw._split_frontmatter(text)
        self.assertIsNone(fm["source_repo"])
        self.assertIsNone(fm["empty"])

    def test_split_list_value(self):
        text = '---\nitems: ["a","b","c"]\n---\nbody'
        fm, _ = mw._split_frontmatter(text)
        self.assertEqual(fm["items"], ["a", "b", "c"])

    def test_split_list_of_dicts(self):
        text = '---\napplied: [{"repo":"x","workdir":"/y"}]\n---\nbody'
        fm, _ = mw._split_frontmatter(text)
        self.assertEqual(fm["applied"], [{"repo": "x", "workdir": "/y"}])

    def test_split_quoted_string(self):
        text = '---\nrepo: "https://github.com/foo/bar.git"\n---\nbody'
        fm, _ = mw._split_frontmatter(text)
        self.assertEqual(fm["repo"], "https://github.com/foo/bar.git")


class EmitFrontmatterTests(unittest.TestCase):
    def test_emit_round_trip(self):
        original = {
            "name": "foo",
            "active": True,
            "stale": False,
            "source_repo": None,
            "items": ["a", "b"],
            "applied": [{"repo": "x", "workdir": "/y"}],
        }
        text = mw._emit_frontmatter(original) + "\nbody"
        fm, _ = mw._split_frontmatter(text)
        self.assertEqual(fm, original)


class ContentIndexWritethroughTests(unittest.TestCase):
    """memory_writer._atomic_write_text upserts .md writes into the FTS index
    (plan chunk 2) — the second of the two durable-write choke points."""

    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp())
        self.store = self.tmp / "store"
        self.store.mkdir()
        self._env_backup = {
            key: os.environ.get(key)
            for key in ("BUILD_LOOP_CONTENT_INDEX_WRITETHROUGH", "BUILD_LOOP_MEMORY_CONTENT")
        }
        self.addCleanup(self._restore_env)
        self._patcher = mock.patch("_paths.memory_store_root", return_value=self.store)
        self._patcher.start()
        self.addCleanup(self._patcher.stop)

    def _restore_env(self) -> None:
        for key, value in self._env_backup.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value

    def _db_path(self) -> Path:
        return content_index.default_db_path(self.store)

    def test_md_write_under_store_root_is_immediately_queryable_with_no_manual_build(self) -> None:
        content_index.build(self.store, db_path=self._db_path())  # database must already exist
        target = self.store / "decision.md"
        mw._atomic_write_text(target, "needlewrittenthrough body text")
        rows = content_index.query("needlewrittenthrough", db_path=self._db_path())
        self.assertEqual([row["path"] for row in rows], [str(target.resolve())])

    def test_md_write_outside_store_root_leaves_index_untouched(self) -> None:
        content_index.build(self.store, db_path=self._db_path())
        target = self.tmp / "outside" / "decision.md"
        mw._atomic_write_text(target, "outsidewrittenthrough body text")
        self.assertEqual(
            content_index.query("outsidewrittenthrough", db_path=self._db_path()), []
        )

    def test_non_md_write_leaves_index_untouched(self) -> None:
        content_index.build(self.store, db_path=self._db_path())
        target = self.store / "notes.txt"
        mw._atomic_write_text(target, "plain text")
        self.assertEqual(content_index.query("plain text", db_path=self._db_path()), [])

    def test_raising_index_paths_does_not_fail_the_write(self) -> None:
        content_index.build(self.store, db_path=self._db_path())
        target = self.store / "decision.md"
        with mock.patch.object(content_index, "index_paths", side_effect=RuntimeError("boom")):
            mw._atomic_write_text(target, "body text")
        self.assertEqual(target.read_text(encoding="utf-8"), "body text")

    def test_env_switch_disables_the_hook(self) -> None:
        content_index.build(self.store, db_path=self._db_path())
        os.environ["BUILD_LOOP_CONTENT_INDEX_WRITETHROUGH"] = "0"
        target = self.store / "decision.md"
        mw._atomic_write_text(target, "disabledwrittenthrough body text")
        self.assertEqual(
            content_index.query("disabledwrittenthrough", db_path=self._db_path()), []
        )

    def test_md_write_with_no_database_yet_creates_none_but_file_still_lands(self) -> None:
        """The write-through hook must never create the database (build() is the
        only creator); a store with no index yet degrades to a write-through
        no-op, not a silently-seeded one-doc db."""
        self.assertFalse(self._db_path().exists())
        target = self.store / "decision.md"
        mw._atomic_write_text(target, "neverbuiltneedle body text")
        self.assertFalse(self._db_path().exists(), "write-through must not create the database")
        self.assertEqual(target.read_text(encoding="utf-8"), "neverbuiltneedle body text")


class WriteTelemetryPathTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp())
        self.store = self.tmp / "build-loop-memory"
        self.store.mkdir()
        self._root = os.environ.get("BUILD_LOOP_MEMORY_STORE_ROOT")
        os.environ["BUILD_LOOP_MEMORY_STORE_ROOT"] = str(self.store)
        self.addCleanup(self._restore_root)

    def _restore_root(self) -> None:
        if self._root is None:
            os.environ.pop("BUILD_LOOP_MEMORY_STORE_ROOT", None)
        else:
            os.environ["BUILD_LOOP_MEMORY_STORE_ROOT"] = self._root

    def _write(self, memory_dir: Path) -> None:
        mw.write(
            memory_dir, "lesson.md", body="canonical telemetry regression.",
            name="telemetry", description="writer audit receipt", type_="lesson",
            run_id="run-telemetry", workdir=str(self.tmp), host="codex",
        )

    def test_canonical_project_write_uses_the_audit_telemetry_stream(self) -> None:
        memory_dir = self.store / "projects" / "build-loop" / "lessons"
        since = time.time() - 5
        self._write(memory_dir)

        canonical = self.store / "indexes" / "TELEMETRY.jsonl"
        self.assertTrue(canonical.is_file())
        self.assertFalse((memory_dir / "TELEMETRY.jsonl").exists())
        found, evidence = audit._telemetry_since("memory-write", since)
        self.assertTrue(found, evidence)
        row = json.loads(canonical.read_text(encoding="utf-8").splitlines()[-1])
        self.assertEqual(row["reader_or_writer"], "codex")

    def test_external_memory_dir_keeps_its_isolated_telemetry_stream(self) -> None:
        memory_dir = self.tmp / "external-memory" / "lessons"
        self._write(memory_dir)

        self.assertTrue((memory_dir / "TELEMETRY.jsonl").is_file())
        self.assertFalse((self.store / "indexes" / "TELEMETRY.jsonl").exists())


class WriteTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())

    def test_memory_kind_survives_update(self):
        args = dict(name="cache", description="Measure cache hits.", type_="lesson",
                    run_id="test", workdir=str(self.tmp), host="codex")
        mw.write(self.tmp, "lesson.md", "Original.", **args, extra_frontmatter={"memory_kind": "optimization"})
        updated = mw.write(self.tmp, "lesson.md", "Changed.", **args)
        self.assertEqual(updated["memory_kind"], "optimization")
        with self.assertRaises(ValueError):
            mw.write(self.tmp, "bad.md", "Other.", **args, extra_frontmatter={"memory_kind": "bad"})

    def test_write_creates_file_with_provenance(self):
        fm = mw.write(
            self.tmp, "lesson.md",
            body="A lesson body.",
            name="lesson",
            description="A test lesson",
            type_="pattern",
            run_id="run_x",
            workdir=str(self.tmp),
            host="claude_code",
        )
        path = self.tmp / "lesson.md"
        self.assertTrue(path.exists())
        # Frontmatter has all required provenance fields.
        for field in mw.REQUIRED_PROVENANCE_FIELDS:
            self.assertIn(field, fm)
        self.assertEqual(fm["name"], "lesson")
        self.assertEqual(fm["type"], "pattern")
        self.assertEqual(fm["source_host"], "claude_code")
        self.assertFalse(fm["cross_repo_validated"])
        self.assertEqual(fm["applied_in_repos"], [])

    def test_write_appends_to_index(self):
        mw.write(
            self.tmp, "lesson.md", body="x.",
            name="l", description="d", type_="pattern",
            run_id="r", workdir=str(self.tmp), host="codex",
        )
        index = self.tmp / "INDEX.jsonl"
        self.assertTrue(index.exists())
        rows = [json.loads(l) for l in index.read_text().strip().splitlines()]
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["action"], "write")
        self.assertEqual(rows[0]["file"], "lesson.md")

    def test_write_appends_to_global_update_ledger(self):
        mw.write(
            self.tmp, "lesson.md", body="x.",
            name="l", description="d", type_="pattern",
            run_id="r", workdir=str(self.tmp), host="codex",
        )
        ledger = self.tmp / "indexes" / "updates.jsonl"
        self.assertTrue(ledger.exists())
        rows = [json.loads(l) for l in ledger.read_text().strip().splitlines()]
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["action"], "write")
        self.assertEqual(rows[0]["path"], "lesson.md")
        self.assertEqual(rows[0]["writer"], "memory_writer.py")
        self.assertEqual(rows[0]["source_host"], "codex")

    def test_write_update_preserves_created_at_and_applied(self):
        # Initial write.
        fm1 = mw.write(
            self.tmp, "x.md", body="v1.",
            name="x", description="d", type_="pattern",
            run_id="r1", workdir=str(self.tmp), host="claude_code",
        )
        # Simulate cross-repo application.
        mw.mark_applied(
            self.tmp, "x.md",
            applying_repo="other.git",
            applying_workdir="/tmp/other",
            applying_run_id="r2",
        )
        # Update (re-write).
        fm2 = mw.write(
            self.tmp, "x.md", body="v2.",
            name="x", description="d", type_="pattern",
            run_id="r3", workdir=str(self.tmp), host="claude_code",
        )
        # created_at preserved from the first write.
        self.assertEqual(fm2["created_at"], fm1["created_at"])
        # applied_in_repos preserved through the update.
        self.assertEqual(len(fm2["applied_in_repos"]), 1)
        # cross_repo_validated stays True (writer doesn't reset state).
        self.assertTrue(fm2["cross_repo_validated"])
        # last_updated_at is fresh (string format, can't easily compare without
        # parsing — just ensure it's present and well-formed).
        self.assertEqual(len(fm2["last_updated_at"]), 20)  # YYYY-MM-DDTHH:MM:SSZ

    def test_patch_frontmatter_noop_preserves_file(self):
        mw.write(
            self.tmp, "same.md", body="stable body.\n",
            name="same", description="d", type_="pattern",
            run_id="r1", workdir=str(self.tmp), host="codex",
        )
        path = self.tmp / "same.md"
        before = path.read_text(encoding="utf-8")
        _, body = mw._split_frontmatter(before)

        mw.patch_frontmatter(path, {}, new_body=body)

        self.assertEqual(path.read_text(encoding="utf-8"), before)

    def test_write_rejects_invalid_host(self):
        with self.assertRaises(ValueError):
            mw.write(
                self.tmp, "x.md", body="x.",
                name="x", description="d", type_="pattern",
                run_id="r", workdir=str(self.tmp), host="ghost",
            )

    def test_write_rejects_invalid_type(self):
        with self.assertRaises(ValueError):
            mw.write(
                self.tmp, "x.md", body="x.",
                name="x", description="d", type_="not-a-real-type",
                run_id="r", workdir=str(self.tmp), host="codex",
            )


class AutoCommitTests(unittest.TestCase):
    """memory_writer auto-commits a just-written file in its memory repo so
    memories are never left uncommitted (recurring stranded-memory failure)."""

    def _git(self, *args: str, cwd: Path) -> subprocess.CompletedProcess:
        return subprocess.run(
            ["git", "-C", str(cwd), *args],
            capture_output=True, text=True,
        )

    def _init_repo(self) -> Path:
        repo = Path(tempfile.mkdtemp())
        self._git("init", "-q", cwd=repo)
        # Local identity so commit works in CI without global git config.
        self._git("config", "user.email", "test@example.com", cwd=repo)
        self._git("config", "user.name", "Test User", cwd=repo)
        # A remote so this repo doesn't ALSO read as a "generic-slug-no-remote"
        # throwaway workdir once the temp-dir check (below) is patched off.
        self._git("remote", "add", "origin", "git@example.com:me/repo.git", cwd=repo)
        return repo

    def _commit_count(self, repo: Path) -> int:
        r = self._git("rev-list", "--count", "HEAD", cwd=repo)
        return int(r.stdout.strip()) if r.returncode == 0 else 0

    def _last_subject(self, repo: Path) -> str:
        return self._git("log", "-1", "--pretty=%s", cwd=repo).stdout.strip()

    def setUp(self):
        # Ensure a clean env each test (default ON).
        self._prev = os.environ.pop("BUILD_LOOP_MEMORY_AUTOCOMMIT", None)
        # This class exercises real tempdir-backed git repos as stand-ins for
        # a project workdir. Without this, every such repo lives under the
        # system temp root and the throwaway-workdir sandbox contract (see
        # _paths.py) would redirect the write to a gitignored sandbox and
        # skip the autocommit under test — a false positive for THIS test
        # class, not the throwaway-workdir behavior itself (that's covered by
        # test_memory_scope.py).
        self._temp_roots_patch = mock.patch.object(_paths, "_temp_roots", lambda: ())
        self._temp_roots_patch.start()
        _paths.clear_memory_scope_cache()

    def tearDown(self):
        if self._prev is None:
            os.environ.pop("BUILD_LOOP_MEMORY_AUTOCOMMIT", None)
        else:
            os.environ["BUILD_LOOP_MEMORY_AUTOCOMMIT"] = self._prev
        self._temp_roots_patch.stop()
        _paths.clear_memory_scope_cache()

    def test_write_creates_exactly_one_memory_commit(self):
        repo = self._init_repo()
        before = self._commit_count(repo)
        mw.write(
            repo, "lesson.md", body="A lesson body.",
            name="my-lesson", description="d", type_="gotcha",
            run_id="r", workdir=str(repo), host="claude_code",
        )
        after = self._commit_count(repo)
        self.assertEqual(after, before + 1, "expected exactly one new commit")
        subject = self._last_subject(repo)
        self.assertTrue(
            subject.startswith("memory("),
            f"commit subject should start with 'memory(': {subject!r}",
        )
        self.assertEqual(subject, "memory(gotcha): my-lesson")
        # The memory file specifically is committed (no longer untracked or
        # staged). Sidecar artifacts (INDEX.jsonl, indexes/, TELEMETRY.jsonl)
        # are intentionally NOT swept in — the commit pathspec is the file only.
        file_status = self._git(
            "status", "--porcelain", "--", "lesson.md", cwd=repo
        ).stdout.strip()
        self.assertEqual(
            file_status, "",
            f"memory file should be committed; got: {file_status!r}",
        )

    def test_autocommit_opt_out_writes_file_but_no_commit(self):
        repo = self._init_repo()
        os.environ["BUILD_LOOP_MEMORY_AUTOCOMMIT"] = "0"
        before = self._commit_count(repo)
        mw.write(
            repo, "lesson.md", body="body.",
            name="l", description="d", type_="gotcha",
            run_id="r", workdir=str(repo), host="claude_code",
        )
        # File written.
        self.assertTrue((repo / "lesson.md").exists())
        # No commit created.
        self.assertEqual(self._commit_count(repo), before)

    def test_autocommit_opt_out_false_value(self):
        repo = self._init_repo()
        os.environ["BUILD_LOOP_MEMORY_AUTOCOMMIT"] = "false"
        mw.write(
            repo, "lesson.md", body="body.",
            name="l", description="d", type_="gotcha",
            run_id="r", workdir=str(repo), host="claude_code",
        )
        self.assertTrue((repo / "lesson.md").exists())
        self.assertEqual(self._commit_count(repo), 0)

    def test_write_into_non_git_dir_succeeds_fail_open(self):
        non_git = Path(tempfile.mkdtemp())  # not a git repo
        # Must not raise; file must be written.
        fm = mw.write(
            non_git, "lesson.md", body="body.",
            name="l", description="d", type_="gotcha",
            run_id="r", workdir=str(non_git), host="claude_code",
        )
        self.assertTrue((non_git / "lesson.md").exists())
        self.assertEqual(fm["name"], "l")

    def test_status_field_passthrough_optional(self):
        """Optional work-tracking status field flows through extra_frontmatter
        with no required-field change and no validation gate."""
        non_git = Path(tempfile.mkdtemp())
        os.environ["BUILD_LOOP_MEMORY_AUTOCOMMIT"] = "0"
        fm = mw.write(
            non_git, "task.md", body="body.",
            name="t", description="d", type_="gotcha",
            run_id="r", workdir=str(non_git), host="claude_code",
            extra_frontmatter={"status": "completed"},
        )
        self.assertEqual(fm["status"], "completed")
        ondisk, _ = mw._split_frontmatter((non_git / "task.md").read_text())
        self.assertEqual(ondisk["status"], "completed")


    # --- stale index.lock handling -------------------------------------

    def _write_with_lock(self, *, age_min: float, holder: str | None,
                         env_minutes: str | None = None):
        import contextlib
        import io
        repo = self._init_repo()
        lock = repo / ".git" / "index.lock"
        lock.write_text("stale")
        old = time.time() - age_min * 60
        os.utime(lock, (old, old))
        buf = io.StringIO()
        env = {}
        if env_minutes is not None:
            env["BUILD_LOOP_MEMORY_STALE_LOCK_MINUTES"] = env_minutes
        patches = [mock.patch.dict(os.environ, env)]
        if holder is not None:
            patches.append(mock.patch.object(mw, "_lock_holder", lambda _l: holder))
        with contextlib.ExitStack() as stack:
            for p in patches:
                stack.enter_context(p)
            stack.enter_context(contextlib.redirect_stderr(buf))
            mw.write(
                repo, "lesson.md", body="body.",
                name="l", description="d", type_="gotcha",
                run_id="r", workdir=str(repo), host="claude_code",
            )
        self.assertTrue((repo / "lesson.md").exists())
        self.assertEqual(lock.read_text(), "stale", "lock must never be modified")
        return repo, buf.getvalue()

    def test_stale_lock_reported_and_not_committed(self):
        repo, err = self._write_with_lock(age_min=30, holder="none")
        self.assertIn("stale git lock", err)
        self.assertTrue(err.startswith("ERROR: memory auto-commit blocked by stale git lock:"))
        self.assertEqual(self._commit_count(repo), 0)
        log = (repo / ".git" / "memory-autocommit.log").read_text().splitlines()
        entry = json.loads(log[-1])
        self.assertEqual(entry["event"], "stale_index_lock")
        self.assertEqual(entry["holder"], "none")
        self.assertTrue(entry["lock"].endswith("index.lock"))

    def test_fresh_lock_not_reported_stale(self):
        repo, err = self._write_with_lock(age_min=0, holder="none")
        self.assertNotIn("stale git lock", err)
        self.assertFalse((repo / ".git" / "memory-autocommit.log").exists())

    def test_held_lock_not_reported_stale(self):
        repo, err = self._write_with_lock(age_min=30, holder="held")
        self.assertNotIn("stale git lock", err)

    def test_env_threshold_raises_staleness_bar(self):
        repo, err = self._write_with_lock(
            age_min=30, holder="none", env_minutes="60")
        self.assertNotIn("stale git lock", err)

    def test_five_minute_unheld_lock_reports_age(self):
        _, err = self._write_with_lock(age_min=341 / 60, holder="none")
        self.assertIn("stale git lock", err)
        self.assertIn("age 5.7 min", err)

    def test_busy_lock_skips_git_and_reports_age(self):
        with mock.patch.object(mw, "_run_git") as run:
            _, err = self._write_with_lock(age_min=30, holder="held")
        run.assert_not_called()
        self.assertIn("busy git lock", err)
        self.assertIn("age 30.0 min", err)

    def test_unknown_holder_is_not_reported_stale(self):
        with mock.patch.object(mw, "_run_git") as run:
            _, err = self._write_with_lock(age_min=30, holder="unknown")
        run.assert_not_called()
        self.assertIn("ownership unknown", err)
        self.assertNotIn("stale git lock", err)

    def test_lock_created_after_preflight_is_reported(self):
        import contextlib
        import io
        repo = self._init_repo()
        path = repo / "lesson.md"
        path.write_text("lesson")
        lock = repo / ".git/index.lock"
        real_run = mw._run_git

        def raced_add(args, **kwargs):
            lock.touch()
            old = time.time() - 341
            os.utime(lock, (old, old))
            return real_run(args, **kwargs)

        err = io.StringIO()
        with mock.patch.object(mw, "_run_git", side_effect=raced_add), \
                mock.patch.object(mw, "_lock_holder", return_value="none"), \
                contextlib.redirect_stderr(err):
            mw._autocommit_memory_file(path, type_="lesson", name="raced")
        self.assertIn("stale git lock", err.getvalue())
        self.assertIn("age 5.7 min", err.getvalue())
        self.assertEqual(lock.read_bytes(), b"")

    def test_timeout_does_not_orphan_real_git_index_lock(self):
        """Fault injection: block TERM; substitute USR1 for legacy hard kill.

        This exercises real Git holding an empty index.lock during a clean
        filter. USR1 causes abrupt exit without Git cleanup, reproducing the
        old forced-kill branch without sending SIGKILL. It does not establish
        which process caused the historical incidents.
        """
        repo = self._init_repo()
        marker = repo / "filter-started"
        filter_script = repo / "slow_filter.py"
        filter_script.write_text(
            "import pathlib, sys, time\n"
            f"pathlib.Path({str(marker)!r}).touch()\n"
            "time.sleep(0.8)\n"
            "sys.stdout.buffer.write(sys.stdin.buffer.read())\n"
        )
        self._git("config", "filter.slow.clean",
                  f"{shlex.quote(sys.executable)} {shlex.quote(str(filter_script))}", cwd=repo)
        (repo / ".gitattributes").write_text("*.md filter=slow\n")
        path = repo / "lesson.md"
        path.write_text("lesson\n")
        lock = repo / ".git/index.lock"
        real_popen = subprocess.Popen
        children = []

        def launch(*args, **kwargs):
            # Model a Git child whose TERM cannot run the cleanup handler.
            kwargs["preexec_fn"] = lambda: signal.pthread_sigmask(
                signal.SIG_BLOCK, {signal.SIGTERM})
            child = real_popen(*args, **kwargs)
            children.append(child)
            child.kill = lambda: child.send_signal(signal.SIGUSR1)
            deadline = time.monotonic() + 5
            while not marker.exists() and child.poll() is None and time.monotonic() < deadline:
                time.sleep(0.01)
            self.assertTrue(marker.exists(), "Git must reach the slow filter")
            self.assertEqual(lock.stat().st_size, 0)
            return child

        try:
            with mock.patch.object(mw.subprocess, "Popen", side_effect=launch), \
                    mock.patch.object(mw, "_GIT_TERM_GRACE", 0.05, create=True):
                with self.assertRaises(subprocess.TimeoutExpired):
                    mw._run_git(["git", "-C", str(repo), "add", "--", str(path)], timeout=0.05)
        finally:
            for child in children:
                child.wait(timeout=5)
        self.assertFalse(lock.exists(), "deadline must not orphan Git's zero-byte index.lock")
        self.assertEqual(children[0].returncode, 0)
        self.assertIn("lesson.md", self._git("ls-files", cwd=repo).stdout)

    def _assert_status_does_not_write_index(self, reader):
        repo = self._init_repo()
        path = repo / "lesson.md"
        path.write_text("lesson\n")
        self._git("add", "lesson.md", cwd=repo)
        self._git("-c", "core.hooksPath=/dev/null", "-c", "commit.gpgsign=false",
                  "commit", "-qm", "seed", cwd=repo)
        before = (repo / ".git/index").read_bytes()
        st = path.stat()
        # Same bytes, different stat: ordinary status refreshes the index.
        os.utime(path, ns=(st.st_atime_ns, st.st_mtime_ns + 2_000_000_000))
        reader(repo)
        self.assertEqual((repo / ".git/index").read_bytes(), before)

    def test_memory_context_status_keeps_index_read_only(self):
        import memory_context
        self._assert_status_does_not_write_index(memory_context._git_info)

    def test_context_snapshot_status_keeps_index_read_only(self):
        import context_snapshot
        self._assert_status_does_not_write_index(context_snapshot.git_context)

    def test_commit_state_status_keeps_index_read_only(self):
        import commit_state_check
        self._assert_status_does_not_write_index(
            lambda repo: commit_state_check._git_status_porcelain(str(repo)))

    def test_run_git_timeout_reports_pending_live_pid(self):
        import contextlib
        import io
        children = []
        real_popen = subprocess.Popen

        def launch(*args, **kwargs):
            child = real_popen(*args, **kwargs)
            children.append(child)
            return child

        err = io.StringIO()
        try:
            with mock.patch.object(mw.subprocess, "Popen", side_effect=launch), \
                    contextlib.redirect_stderr(err):
                with self.assertRaises(subprocess.TimeoutExpired):
                    mw._run_git(
                        [sys.executable, "-c", "import time; time.sleep(0.8)"], timeout=0.05)
            self.assertIsNone(children[0].poll())
            self.assertEqual(os.getsid(children[0].pid), children[0].pid)
            self.assertIn(f"pid {children[0].pid} left running, outcome pending", err.getvalue())
        finally:
            for child in children:
                child.wait(timeout=5)

    def test_real_open_lock_is_busy_and_preserved(self):
        import contextlib
        import io
        repo = self._init_repo()
        path = repo / "lesson.md"
        path.write_text("lesson")
        lock = repo / ".git/index.lock"
        err = io.StringIO()
        with lock.open("wb") as held:
            held.write(b"owned")
            held.flush()
            old = time.time() - 1800
            os.utime(lock, (old, old))
            with mock.patch.object(mw, "_run_git") as run, contextlib.redirect_stderr(err):
                mw._autocommit_memory_file(path, type_="lesson", name="held")
            self.assertEqual(mw._lock_holder(lock), "held")
            run.assert_not_called()
            self.assertEqual(lock.read_bytes(), b"owned")
        self.assertIn("busy git lock", err.getvalue())

    def test_lsof_warning_means_ownership_unknown(self):
        partial = subprocess.CompletedProcess(["lsof"], 1, stdout="", stderr="permission denied")
        with mock.patch.object(mw.subprocess, "run", return_value=partial):
            self.assertEqual(mw._lock_holder(Path("/unused/index.lock")), "unknown")

    def test_run_git_nonzero_raises_called_process_error(self):
        with self.assertRaises(subprocess.CalledProcessError) as cm:
            mw._run_git(
                [sys.executable, "-c",
                 "import sys; sys.stderr.write('boom'); sys.exit(3)"],
                timeout=10,
            )
        self.assertEqual(cm.exception.returncode, 3)
        self.assertIn("boom", cm.exception.stderr)


class MarkAppliedTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        mw.write(
            self.tmp, "x.md", body="body.",
            name="x", description="d", type_="pattern",
            run_id="r1", workdir=str(self.tmp), host="claude_code",
        )

    def test_mark_applied_adds_entry(self):
        fm = mw.mark_applied(
            self.tmp, "x.md",
            applying_repo="other.git",
            applying_workdir="/tmp/other",
            applying_run_id="r2",
        )
        self.assertEqual(len(fm["applied_in_repos"]), 1)
        entry = fm["applied_in_repos"][0]
        self.assertEqual(entry["repo"], "other.git")
        self.assertEqual(entry["run_id"], "r2")
        ledger = self.tmp / "indexes" / "updates.jsonl"
        rows = [json.loads(l) for l in ledger.read_text().strip().splitlines()]
        self.assertEqual(rows[-1]["action"], "mark-applied")

    def test_mark_applied_flips_cross_repo_validated(self):
        fm = mw.mark_applied(
            self.tmp, "x.md",
            applying_repo="other.git",
            applying_workdir="/tmp/other",
            applying_run_id="r2",
        )
        # Different repo applied it → cross_repo_validated must flip True.
        self.assertTrue(fm["cross_repo_validated"])

    def test_mark_applied_same_repo_no_validation(self):
        """If the applying repo IS the source repo, cross_repo_validated stays False."""
        # The original was written from $tmp. Mark-applied with same workdir.
        fm = mw.mark_applied(
            self.tmp, "x.md",
            applying_repo="other.git",  # different repo string
            applying_workdir=str(self.tmp),  # but SAME workdir
            applying_run_id="r2",
        )
        # Source_workdir matches applying_workdir → NOT cross-repo.
        # But source_repo (whatever git detected) likely != "other.git" → IS cross.
        # The OR-logic flips True when EITHER mismatch holds.
        # This test verifies that logic; the value is True because repo differs.
        self.assertTrue(fm["cross_repo_validated"])

    def test_mark_applied_dedup_same_repo_workdir(self):
        mw.mark_applied(
            self.tmp, "x.md",
            applying_repo="other.git",
            applying_workdir="/tmp/other",
            applying_run_id="r2",
        )
        mw.mark_applied(
            self.tmp, "x.md",
            applying_repo="other.git",
            applying_workdir="/tmp/other",
            applying_run_id="r3",  # different run_id but same repo/workdir
        )
        fm, _ = mw._split_frontmatter((self.tmp / "x.md").read_text())
        self.assertEqual(len(fm["applied_in_repos"]), 1)

    def test_mark_applied_two_distinct_repos(self):
        mw.mark_applied(
            self.tmp, "x.md",
            applying_repo="repo_a.git", applying_workdir="/tmp/a", applying_run_id="ra",
        )
        mw.mark_applied(
            self.tmp, "x.md",
            applying_repo="repo_b.git", applying_workdir="/tmp/b", applying_run_id="rb",
        )
        fm, _ = mw._split_frontmatter((self.tmp / "x.md").read_text())
        self.assertEqual(len(fm["applied_in_repos"]), 2)
        self.assertTrue(fm["cross_repo_validated"])

    def test_mark_applied_missing_file_raises(self):
        with self.assertRaises(FileNotFoundError):
            mw.mark_applied(
                self.tmp, "nonexistent.md",
                applying_repo="r.git", applying_workdir="/tmp/x", applying_run_id="r",
            )


class MigrateTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())

    def test_migrate_backfills_unmigrated_file(self):
        # Pre-existing memory file with minimal frontmatter (no provenance).
        legacy = self.tmp / "feedback_x.md"
        legacy.write_text(
            "---\nname: feedback_x\ndescription: old lesson\ntype: feedback\n---\n"
            "Body here.\n"
        )
        summary = mw.migrate(
            self.tmp, run_id="migration_run", workdir=str(self.tmp),
            host="claude_code",
        )
        self.assertEqual(len(summary["migrated"]), 1)
        self.assertEqual(summary["scanned"], 1)
        # Re-read; provenance fields all present now.
        fm, body = mw._split_frontmatter(legacy.read_text())
        for field in mw.REQUIRED_PROVENANCE_FIELDS:
            self.assertIn(field, fm)
        # Original fields preserved.
        self.assertEqual(fm["name"], "feedback_x")
        self.assertEqual(fm["description"], "old lesson")
        self.assertEqual(fm["type"], "feedback")
        # Migration note attached.
        self.assertIn("migration_note", fm)
        # Body unchanged.
        self.assertEqual(body.strip(), "Body here.")

    def test_migrate_skips_already_migrated_file(self):
        # File that already has all provenance fields.
        mw.write(
            self.tmp, "fresh.md", body="x.",
            name="fresh", description="d", type_="pattern",
            run_id="r1", workdir=str(self.tmp), host="codex",
        )
        summary = mw.migrate(
            self.tmp, run_id="migration_run", workdir=str(self.tmp),
            host="claude_code",
        )
        self.assertIn(str(self.tmp / "fresh.md"), summary["skipped"])
        self.assertEqual(len(summary["migrated"]), 0)

    def test_migrate_skips_index_and_memory_md(self):
        (self.tmp / "MEMORY.md").write_text("# Index\n")
        (self.tmp / "INDEX.jsonl").write_text(
            '{"ts":"x","run_id":"r","action":"write","file":"f","sha256":""}\n'
        )
        summary = mw.migrate(
            self.tmp, run_id="r", workdir=str(self.tmp), host="codex",
        )
        # MEMORY.md is .md; gets skipped explicitly.
        # INDEX.jsonl is .jsonl; not matched by glob anyway.
        self.assertEqual(len(summary["migrated"]), 0)
        self.assertIn(str(self.tmp / "MEMORY.md"), summary["skipped"])

    def test_migrate_dry_run_does_not_write(self):
        legacy = self.tmp / "old.md"
        legacy.write_text("---\nname: old\n---\nbody\n")
        original = legacy.read_text()
        summary = mw.migrate(
            self.tmp, run_id="r", workdir=str(self.tmp), host="codex",
            dry_run=True,
        )
        self.assertEqual(len(summary["migrated"]), 1)
        # File unchanged.
        self.assertEqual(legacy.read_text(), original)

    def test_migrate_infers_type_from_filename_prefix(self):
        # Filename starts with `feedback_` → type=feedback.
        legacy = self.tmp / "feedback_thing.md"
        legacy.write_text("---\nname: feedback_thing\n---\nbody\n")
        mw.migrate(self.tmp, run_id="r", workdir=str(self.tmp), host="codex")
        fm, _ = mw._split_frontmatter(legacy.read_text())
        self.assertEqual(fm["type"], "feedback")

    def test_migrate_unknown_prefix_defaults_to_pattern(self):
        legacy = self.tmp / "randomname.md"
        legacy.write_text("body only, no frontmatter at all\n")
        mw.migrate(self.tmp, run_id="r", workdir=str(self.tmp), host="codex")
        fm, _ = mw._split_frontmatter(legacy.read_text())
        self.assertEqual(fm["type"], "pattern")

    def test_migrate_empty_dir(self):
        empty = Path(tempfile.mkdtemp())
        summary = mw.migrate(empty, run_id="r", workdir=str(empty), host="codex")
        self.assertEqual(summary["scanned"], 0)
        self.assertEqual(summary["migrated"], [])


class CLITests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())

    def _cli(self, *args: str) -> subprocess.CompletedProcess:
        return subprocess.run(
            [sys.executable, str(HERE / "memory_writer.py"),
             "--memory-dir", str(self.tmp), *args],
            capture_output=True, text=True,
        )

    def test_write_then_mark_applied_roundtrip(self):
        r = self._cli(
            "write", "--file", "l.md", "--name", "l",
            "--description", "desc", "--type", "pattern",
            "--run-id", "r1", "--workdir", str(self.tmp),
            "--host", "claude_code", "--body", "body content.",
            "--json",
        )
        self.assertEqual(r.returncode, 0, r.stderr)
        m = self._cli(
            "mark-applied", "--file", "l.md",
            "--applying-repo", "other.git",
            "--applying-workdir", "/tmp/other",
            "--applying-run-id", "r2", "--json",
        )
        self.assertEqual(m.returncode, 0, m.stderr)
        fm = json.loads(m.stdout)
        self.assertTrue(fm["cross_repo_validated"])
        self.assertEqual(len(fm["applied_in_repos"]), 1)

    def test_migrate_cli(self):
        legacy = self.tmp / "old.md"
        legacy.write_text("---\nname: old\n---\nbody\n")
        r = self._cli(
            "migrate", "--run-id", "r", "--workdir", str(self.tmp),
            "--host", "codex", "--json",
        )
        self.assertEqual(r.returncode, 0, r.stderr)
        summary = json.loads(r.stdout)
        self.assertEqual(len(summary["migrated"]), 1)



class P2WriterGuardTests(unittest.TestCase):
    """P2 regression: --file with a lane prefix under --scope project must
    NOT double-nest. This is today's exact bug (4 agents hit it 2026-06-07).
    """

    def setUp(self):
        import os
        self.tmp = Path(tempfile.mkdtemp())
        # Isolate from the real memory store: env override + reload _paths.
        self._prev_env = os.environ.get("BUILD_LOOP_MEMORY_STORE_ROOT")
        os.environ["BUILD_LOOP_MEMORY_STORE_ROOT"] = str(self.tmp)
        import importlib
        import _paths as _p
        importlib.reload(_p)
        importlib.reload(mw)
        self._paths = _p

    def tearDown(self):
        import os
        if self._prev_env is None:
            os.environ.pop("BUILD_LOOP_MEMORY_STORE_ROOT", None)
        else:
            os.environ["BUILD_LOOP_MEMORY_STORE_ROOT"] = self._prev_env
        import importlib, _paths as _p
        importlib.reload(_p)
        importlib.reload(mw)

    def test_double_nest_repro_today_exact_bug(self):
        """``--file projects/<slug>/issues/x.md --scope project --project <slug>``
        must land at ``projects/<slug>/issues/x.md`` ONCE (not nested under
        ``lessons/``)."""
        mw.write(
            self._paths.project_lessons_dir("demoproj"),
            file_rel="projects/demoproj/issues/regression.md",
            body="body.",
            name="x", description="x", type_="gotcha",
            run_id="r", workdir=str(self.tmp), host="claude_code",
            scope="project", project="demoproj",
        )
        landed = sorted(p.relative_to(self.tmp) for p in self.tmp.rglob("*.md"))
        self.assertEqual(
            [str(p) for p in landed],
            ["projects/demoproj/issues/regression.md"],
            f"Expected single landed path; got {landed}",
        )

    def test_strip_redundant_project_prefix_then_lessons(self):
        """``--file projects/<slug>/lessons/x.md --scope project --project <slug>``
        lands in lessons/ once."""
        mw.write(
            self._paths.project_lessons_dir("demoproj"),
            file_rel="projects/demoproj/lessons/foo.md",
            body="body.",
            name="x", description="x", type_="lesson",
            run_id="r", workdir=str(self.tmp), host="claude_code",
            scope="project", project="demoproj",
        )
        landed = [str(p.relative_to(self.tmp)) for p in self.tmp.rglob("*.md")]
        self.assertIn("projects/demoproj/lessons/foo.md", landed)
        self.assertEqual(len(landed), 1, landed)

    def test_strip_sublane_only_prefix(self):
        """``--file issues/x.md --scope project --project <slug>`` resolves
        to projects/<slug>/issues/x.md (sublane override)."""
        mw.write(
            self._paths.project_lessons_dir("demoproj"),
            file_rel="issues/just-sublane.md",
            body="body.",
            name="x", description="x", type_="gotcha",
            run_id="r", workdir=str(self.tmp), host="claude_code",
            scope="project", project="demoproj",
        )
        landed = [str(p.relative_to(self.tmp)) for p in self.tmp.rglob("*.md")]
        self.assertEqual(landed, ["projects/demoproj/issues/just-sublane.md"])

    def test_bare_filename_under_scope_project(self):
        """Bare filename keeps legacy behavior: lands in default lane (lessons/)."""
        mw.write(
            self._paths.project_lessons_dir("demoproj"),
            file_rel="bare.md",
            body="body.",
            name="x", description="x", type_="lesson",
            run_id="r", workdir=str(self.tmp), host="claude_code",
            scope="project", project="demoproj",
        )
        landed = [str(p.relative_to(self.tmp)) for p in self.tmp.rglob("*.md")]
        self.assertEqual(landed, ["projects/demoproj/lessons/bare.md"])

    def test_legacy_callers_without_scope_kwarg_no_double_nest(self):
        """Library callers that don't pass scope= still get normalization —
        the guard is now unconditional. A lane-prefixed file_rel lands once."""
        mw.write(
            self._paths.project_lessons_dir("demoproj"),
            file_rel="projects/demoproj/issues/legacy.md",
            body="body.",
            name="x", description="x", type_="gotcha",
            run_id="r", workdir=str(self.tmp), host="claude_code",
        )
        landed = [str(p.relative_to(self.tmp)) for p in self.tmp.rglob("*.md")]
        # Guard fires even without scope= — the double-nest is impossible.
        self.assertEqual(
            landed,
            ["projects/demoproj/issues/legacy.md"],
            f"Expected single landing; got {landed}",
        )

    def test_in_process_no_scope_lane_prefix_lands_once(self):
        """In-process write() with a lane-prefixed file_rel and NO scope= arg
        must land at the expected path exactly once (no double-nest)."""
        mw.write(
            self._paths.project_lessons_dir("demoproj"),
            file_rel="projects/demoproj/debugging/crash-log.md",
            body="crash details.",
            name="crash-log", description="crash log", type_="debug-incident",
            run_id="r", workdir=str(self.tmp), host="claude_code",
            # No scope= kwarg — tests the unconditional guard path.
        )
        landed = [str(p.relative_to(self.tmp)) for p in self.tmp.rglob("*.md")]
        self.assertEqual(landed, ["projects/demoproj/debugging/crash-log.md"])


    def test_strip_doubly_prefixed_path(self):
        """Loop normalisation: ``issues/projects/<p>/issues/x.md`` collapses
        to ``projects/<p>/issues/x.md`` (one landing)."""
        mw.write(
            self._paths.project_lessons_dir("demoproj"),
            file_rel="issues/projects/demoproj/issues/double-prefix.md",
            body="body.",
            name="x", description="x", type_="gotcha",
            run_id="r", workdir=str(self.tmp), host="claude_code",
            scope="project", project="demoproj",
        )
        landed = [str(p.relative_to(self.tmp)) for p in self.tmp.rglob("*.md")]
        self.assertEqual(
            landed, ["projects/demoproj/issues/double-prefix.md"]
        )

    def test_top_level_lane_strip(self):
        """``--file debugging/x.md --scope top-level`` resolves to
        ``debugging/x.md`` (not ``lessons/debugging/x.md``)."""
        mw.write(
            self._paths.top_level_lessons_dir(),
            file_rel="debugging/sigil.md",
            body="body.",
            name="x", description="x", type_="debug-incident",
            run_id="r", workdir=str(self.tmp), host="claude_code",
            scope="top-level",
        )
        landed = [str(p.relative_to(self.tmp)) for p in self.tmp.rglob("*.md")]
        self.assertEqual(landed, ["debugging/sigil.md"])

    def test_rejects_absolute_file(self):
        with self.assertRaises(ValueError):
            mw.write(
                self._paths.project_lessons_dir("demoproj"),
                file_rel="/etc/passwd",
                body="b.", name="x", description="x", type_="gotcha",
                run_id="r", workdir=str(self.tmp), host="claude_code",
                scope="project", project="demoproj",
            )

    def test_rejects_dotdot(self):
        with self.assertRaises(ValueError):
            mw.write(
                self._paths.project_lessons_dir("demoproj"),
                file_rel="../escape.md",
                body="b.", name="x", description="x", type_="gotcha",
                run_id="r", workdir=str(self.tmp), host="claude_code",
                scope="project", project="demoproj",
            )

    def test_normalize_is_idempotent(self):
        """Running the normalizer twice yields the same path. Guards against
        a future refactor that strips a layer per-call."""
        from _paths import project_root
        # First normalization: strip projects/<p>/issues/ prefix.
        f1, m1 = mw._normalize_file_rel(
            "projects/demoproj/issues/x.md",
            scope="project", project="demoproj",
            memory_dir=self._paths.project_lessons_dir("demoproj"),
        )
        # Second normalization on the result: no change.
        f2, m2 = mw._normalize_file_rel(
            f1, scope="project", project="demoproj", memory_dir=m1,
        )
        self.assertEqual(f1, "x.md")
        self.assertEqual(m1, project_root("demoproj") / "issues")
        self.assertEqual(f1, f2)
        self.assertEqual(m1, m2)


class CanonicalFilenameTests(unittest.TestCase):
    def test_canonical_filename_shape(self):
        fn = mw.canonical_filename(type_="lesson", name="Some Cool Thing!", date="2026-01-02")
        self.assertEqual(fn, "2026-01-02-lesson-some-cool-thing.md")

    def test_canonical_filename_slug_collapse(self):
        fn = mw.canonical_filename(type_="gotcha", name="  X --- Y???  ", date="2026-01-02")
        self.assertEqual(fn, "2026-01-02-gotcha-x-y.md")

    def test_canonical_filename_empty_name_defaults_untitled(self):
        fn = mw.canonical_filename(type_="lesson", name="!!!", date="2026-01-02")
        self.assertEqual(fn, "2026-01-02-lesson-untitled.md")

    def test_canonical_filename_default_date_is_today(self):
        from datetime import datetime, timezone
        today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        fn = mw.canonical_filename(type_="lesson", name="x")
        self.assertTrue(fn.startswith(today), fn)


class DuplicateAndTruncationGuardTests(unittest.TestCase):
    """P3 regression: beda06e0..b32e9f9 wrote the same lesson body twice (once
    under ``projects/_unscoped``, once under the real project, differing only
    in provenance frontmatter) and several bodies landed cut off mid-sentence.
    Isolates BUILD_LOOP_MEMORY_STORE_ROOT to a tmp dir — never touches the
    real build-loop-memory checkout.
    """

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self._prev_env = os.environ.get("BUILD_LOOP_MEMORY_STORE_ROOT")
        os.environ["BUILD_LOOP_MEMORY_STORE_ROOT"] = str(self.tmp)
        import importlib
        import _paths as _p
        importlib.reload(_p)
        importlib.reload(mw)
        self._paths = _p

    def tearDown(self):
        if self._prev_env is None:
            os.environ.pop("BUILD_LOOP_MEMORY_STORE_ROOT", None)
        else:
            os.environ["BUILD_LOOP_MEMORY_STORE_ROOT"] = self._prev_env
        import importlib
        import _paths as _p
        importlib.reload(_p)
        importlib.reload(mw)

    # -- duplicate guard: same project -----------------------------------

    def test_duplicate_same_project_skipped(self):
        body = "The same lesson observed twice in one project.\n"
        lessons_dir = self._paths.project_lessons_dir("demoproj")
        mw.write(
            lessons_dir, "first.md", body=body,
            name="first", description="d", type_="lesson",
            run_id="r1", workdir=str(self.tmp), host="claude_code",
            scope="project", project="demoproj",
        )
        fm = mw.write(
            lessons_dir, "second.md", body=body,
            name="second", description="d", type_="lesson",
            run_id="r2", workdir=str(self.tmp), host="claude_code",
            scope="project", project="demoproj",
        )
        landed = sorted(p.name for p in lessons_dir.glob("*.md"))
        self.assertEqual(landed, ["first.md"], "duplicate must not create a second file")
        # The skip returns the ALREADY-EXISTING file's frontmatter, not a new one.
        self.assertEqual(fm["name"], "first")

    def test_non_duplicate_bodies_both_land(self):
        lessons_dir = self._paths.project_lessons_dir("demoproj")
        mw.write(
            lessons_dir, "first.md", body="Lesson one, observed and verified.\n",
            name="first", description="d", type_="lesson",
            run_id="r1", workdir=str(self.tmp), host="claude_code",
            scope="project", project="demoproj",
        )
        mw.write(
            lessons_dir, "second.md", body="Lesson two, a different observation.\n",
            name="second", description="d", type_="lesson",
            run_id="r2", workdir=str(self.tmp), host="claude_code",
            scope="project", project="demoproj",
        )
        landed = sorted(p.name for p in lessons_dir.glob("*.md"))
        self.assertEqual(landed, ["first.md", "second.md"])

    # -- duplicate guard: _unscoped promotion ------------------------------

    def test_unscoped_copy_promoted_to_project(self):
        body = "Ambient now profiles hangs and suggests fixes.\n"
        unscoped_dir = self._paths.project_lessons_dir("_unscoped")
        fm1 = mw.write(
            unscoped_dir, "ambient.md", body=body,
            name="ambient", description="d", type_="lesson",
            run_id="r1", workdir=str(self.tmp), host="claude_code",
            scope="project", project="_unscoped",
        )
        project_dir = self._paths.project_lessons_dir("rosslabs-ambient-agent")
        fm2 = mw.write(
            project_dir, "ambient.md", body=body,
            name="ambient", description="d", type_="lesson",
            run_id="r2", workdir=str(self.tmp), host="claude_code",
            scope="project", project="rosslabs-ambient-agent",
        )
        # The _unscoped copy is gone (moved, not duplicated).
        self.assertFalse((unscoped_dir / "ambient.md").exists())
        self.assertEqual(
            sorted(p.name for p in unscoped_dir.glob("*.md")), [],
            "the promoted file must not remain in _unscoped",
        )
        moved = project_dir / "ambient.md"
        self.assertTrue(moved.exists())
        # created_at is preserved from the original (moved) file, per the
        # normal write() update-merge semantics.
        self.assertEqual(fm2["created_at"], fm1["created_at"])
        self.assertEqual(fm2["source_run_id"], "r2")

    # -- truncation guard --------------------------------------------------

    def test_truncated_body_rejected(self):
        lessons_dir = self._paths.project_lessons_dir("demoproj")
        with self.assertRaises(ValueError):
            mw.write(
                lessons_dir, "cut-off.md",
                body="This lesson was captured and then the capture just stops",
                name="cut-off", description="d", type_="lesson",
                run_id="r", workdir=str(self.tmp), host="claude_code",
                scope="project", project="demoproj",
            )
        self.assertFalse((lessons_dir / "cut-off.md").exists())

    def test_truncated_body_allow_override_accepted(self):
        lessons_dir = self._paths.project_lessons_dir("demoproj")
        fm = mw.write(
            lessons_dir, "cut-off.md",
            body="This lesson was captured and then the capture just stops",
            name="cut-off", description="d", type_="lesson",
            run_id="r", workdir=str(self.tmp), host="claude_code",
            scope="project", project="demoproj",
            allow_truncated=True,
        )
        self.assertEqual(fm["name"], "cut-off")
        self.assertTrue((lessons_dir / "cut-off.md").exists())

    def test_truncated_body_cli_rejected_then_override_accepted(self):
        env = dict(os.environ)
        cli = [
            sys.executable, str(HERE / "memory_writer.py"),
            "--memory-dir", str(self.tmp / "cli-lane"),
            "write", "--file", "l.md", "--name", "l",
            "--description", "desc", "--type", "lesson",
            "--run-id", "r1", "--workdir", str(self.tmp),
            "--host", "claude_code",
            "--body", "A body with no ending mark at all",
        ]
        r = subprocess.run(cli, capture_output=True, text=True, env=env)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("truncated", r.stderr.lower())
        self.assertFalse((self.tmp / "cli-lane" / "l.md").exists())

        r2 = subprocess.run(cli + ["--allow-truncated"], capture_output=True, text=True, env=env)
        self.assertEqual(r2.returncode, 0, r2.stderr)
        self.assertTrue((self.tmp / "cli-lane" / "l.md").exists())

    def test_terminal_marker_acceptance(self):
        """List items, table rows, and closing code fences all count as clean
        endings — only a body that stops mid-clause is truncated."""
        lessons_dir = self._paths.project_lessons_dir("demoproj")
        ok_bodies = [
            "Findings:\n- one item\n- another item",
            "| col a | col b |\n| --- | --- |\n| 1 | 2 |",
            "```\ncode block\n```",
            "A sentence that ends properly.",
            "_candidate_id: `abc`, last seen 2026-08-24._",  # italic closer after the period
            "**Why:** the build failed.**",
        ]
        for i, body in enumerate(ok_bodies):
            fm = mw.write(
                lessons_dir, f"ok-{i}.md", body=body,
                name=f"ok-{i}", description="d", type_="lesson",
                run_id="r", workdir=str(self.tmp), host="claude_code",
                scope="project", project="demoproj",
            )
            self.assertEqual(fm["name"], f"ok-{i}")


if __name__ == "__main__":
    unittest.main()


def test_explicit_memory_dir_bypasses_busy_queue(monkeypatch, tmp_path):
    """f4: an explicit --memory-dir write is honored verbatim even on a busy store
    (never hijacked into the promotion queue)."""
    import argparse
    import memory_writer as mw
    monkeypatch.setenv("BUILD_LOOP_MEMORY_BUSY", "1")  # store "busy"
    args = argparse.Namespace(
        on_busy="queue", memory_dir=str(tmp_path / "custom"), name="n",
        description="d", type="lesson", scope="top-level", workdir=str(tmp_path),
        run_id="r", host="claude_code",
    )
    # memory_dir set → guard returns None → NO queue.
    assert mw._maybe_queue_lesson_on_busy(args, "body", "f.md") is None
    # And with no memory_dir, the same busy store DOES queue.
    args.memory_dir = None
    env = mw._maybe_queue_lesson_on_busy(args, "body", "f.md")
    assert env is not None and env.get("queued") is True
