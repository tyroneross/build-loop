#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2025-2026 Tyrone Ross, Jr <46267523+tyroneross@users.noreply.github.com>
# SPDX-License-Identifier: Apache-2.0
"""Tests for scan_transcript_for_decisions.py against live ollama.

Run: python3 test_scan_transcript_for_decisions.py

Per the Phase 3 hardening direction (2026-05-04), this suite exercises
the LIVE qwen3:8b extraction pipeline rather than the
`--mock-llm-output` convenience flag (which still exists in the script
for developer use). If ollama is unreachable when these tests run, they
fail loudly — that's a real config issue, not a test problem.

Covers:
- Live LLM call: a transcript with an explicit decision yields ≥ 1
  captured artifact (trusted or _review/, depending on how the LLM
  classifies it and whether the primary_tag matches the taxonomy)
- Ollama-unreachable: no-op, exit 0 (script-level resilience)
- Empty transcript: exit 0
- Malformed transcript line: tolerated; exit 0
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import pytest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
SCRIPT = HERE / "scan_transcript_for_decisions.py"

from _test_helpers import MemIsolationMixin  # noqa: E402
import scan_transcript_for_decisions as scan  # noqa: E402


def _ollama_ready() -> bool:
    if not shutil.which("ollama"):
        return False
    cp = subprocess.run(["ollama", "list"], capture_output=True, text=True, timeout=10)
    return cp.returncode == 0 and "qwen3:8b-q4_K_M" in cp.stdout


def run(args: list[str], cwd: Path | None = None, timeout: int = 30) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, str(SCRIPT)] + args,
        capture_output=True,
        text=True,
        cwd=str(cwd) if cwd else None,
        timeout=timeout,
    )


def _seed_taxonomy() -> str:
    return """---
type: taxonomy
schema_version: 1
---

# Vocab

## 1. Decision tags

- `architecture`
- `data`
- `ui`
- `infra`
- `tooling`
- `process`
- `security`
- `performance`
- `testing`

## 3. Confidence levels

`assumed < inferred < confirmed < explicit`

## 6. Source attribution

- `manual`
- `auto-explicit`
- `auto-confirmed`
- `auto-inferred`
- `auto-assumed`
- `migration`
- `orchestrator`
"""


def _seed_transcript(path: Path) -> None:
    """Write a transcript with one clear explicit decision so the LLM
    has a strong signal to extract.
    """
    lines = [
        {"type": "user", "message": {"role": "user", "content": "what test framework should I use for the api package?"}},
        {"type": "assistant", "message": {"role": "assistant", "content": [{"type": "text", "text": "pytest is a strong default"}]}},
        {"type": "user", "message": {"role": "user", "content": "ok, let's use pytest for the api package."}},
        {"type": "assistant", "message": {"role": "assistant", "content": [{"type": "text", "text": "Got it. Using pytest."}]}},
        {"type": "user", "message": {"role": "user", "content": "I generally prefer keeping tooling minimal."}},
    ]
    path.write_text("\n".join(json.dumps(l) for l in lines) + "\n")


@pytest.mark.live
class ScanTranscriptLiveTests(MemIsolationMixin, unittest.TestCase):
    """Live-ollama tests. Slow (~30-60s per LLM-touching test). Requires Ollama + qwen3:8b-q4_K_M."""

    @classmethod
    def setUpClass(cls) -> None:
        if not _ollama_ready():
            raise RuntimeError(
                "ollama daemon must be running with qwen3:8b-q4_K_M pulled. "
                "Run `ollama pull qwen3:8b-q4_K_M` and ensure `ollama serve` is up."
            )

    def setUp(self) -> None:
        super().setUp()
        self.tmp = tempfile.TemporaryDirectory()
        self.workdir = Path(self.tmp.name)
        (self.workdir / ".semantic").mkdir(parents=True)
        (self.workdir / ".episodic" / "decisions" / "_history").mkdir(parents=True)
        (self.workdir / ".episodic" / "decisions" / "_review").mkdir(parents=True)
        (self.workdir / ".semantic" / "TAXONOMY.md").write_text(_seed_taxonomy())

        self.transcript = self.workdir / "transcript.jsonl"
        _seed_transcript(self.transcript)
        # Per-test lock and log, exactly as the mock-LLM class below does.
        # Without them these tests take the script's DEFAULT lock,
        # /tmp/build-loop-scan.lock, which is deliberately machine-wide: it
        # exists to stop concurrent SESSIONS contending. Any other scan holding
        # it -- a sibling test, another worktree, a live Stop hook -- makes the
        # script exit early with "another scan holds ...; skipping", and the
        # assertion for "nothing to do" fails on a message about a lock rather
        # than anything these tests are about.
        self.log_file = self.workdir / "scan.log"
        self.lock_file = self.workdir / "scan.lock"

    def _isolated(self, argv: list[str]) -> list[str]:
        """Append the per-test lock/log so a concurrent scan cannot pre-empt us."""
        return argv + ["--log-file", str(self.log_file),
                       "--lock-file", str(self.lock_file)]

    def tearDown(self) -> None:
        self.tmp.cleanup()
        super().tearDown()

    def test_live_extraction_produces_at_least_one_artifact(self) -> None:
        """End-to-end: live qwen3:8b extracts ≥1 decision from a transcript."""
        env = os.environ.copy()
        env["AGENT_MEMORY_ROOT"] = self._memroot.name
        cp = subprocess.run(
            [
                sys.executable, str(SCRIPT),
                "--workdir", str(self.workdir),
                "--transcript", str(self.transcript),
                "--no-db",  # avoid touching production schema during tests
            ] + self._isolated([]),
            capture_output=True,
            text=True,
            env=env,
            timeout=180,  # qwen3:8b cold start can be slow
        )
        self.assertEqual(cp.returncode, 0, msg=f"stderr: {cp.stderr}")

        # Memory-store cutover: decision files land in
        # <AGENT_MEMORY_ROOT>/projects/<project>/decisions/.
        decisions_root = self._decisions_dir("_unscoped")
        review_files = list(decisions_root.rglob("_review/*.md")) if decisions_root.exists() else []
        trusted_files = [
            f for f in (decisions_root.rglob("*.md") if decisions_root.exists() else [])
            if f.is_file() and "_review" not in f.parts and "_history" not in f.parts
            and f.name != "INDEX.md"
        ]

        # The live LLM may classify the explicit decision as either:
        #   - "explicit" with primary_tag in our taxonomy → trusted (1 file)
        #   - "explicit" with primary_tag outside taxonomy → write_decision.py rejects, no file
        #   - "inferred" / "assumed" → quarantined to _review/
        # All three variations satisfy "the pipeline ran end-to-end and produced output";
        # we just require ≥1 artifact OR a clean log line indicating the LLM returned items.
        total_files = len(review_files) + len(trusted_files)

        # If no files landed, log output should mention LLM activity (returned candidates)
        ran_through_llm = (
            "scan: LLM returned" in cp.stderr
            or total_files >= 1
        )
        self.assertTrue(
            ran_through_llm,
            msg=(
                f"Live LLM run produced no files and no LLM-return log line. "
                f"stderr: {cp.stderr!r}, trusted={trusted_files}, review={review_files}"
            ),
        )
        # Stronger assertion: explicit decision in transcript should produce ≥1 captured row
        self.assertGreaterEqual(
            total_files,
            1,
            msg=(
                f"Expected ≥1 captured decision (trusted or _review). "
                f"stderr: {cp.stderr!r}, trusted={trusted_files}, review={review_files}"
            ),
        )

    def test_missing_transcript_exits_zero(self) -> None:
        """Hook-friendly: missing transcript → no-op, exit 0."""
        cp = run(
            [
                "--workdir", str(self.workdir),
                "--transcript", str(self.workdir / "nonexistent.jsonl"),
                "--no-db",
            ],
            timeout=15,
        )
        self.assertEqual(cp.returncode, 0, msg=f"stderr: {cp.stderr}")
        review_dir = self._decisions_dir("_unscoped") / "_review"
        self.assertEqual(len(list(review_dir.glob("*.md"))), 0)

    def test_ollama_unreachable_no_op(self) -> None:
        """Force-ollama-down path: clean exit, no artifacts.

        We replicate ollama-unreachable by pointing PATH at a directory
        that doesn't contain the ollama binary. The HTTP-fallback in
        ollama_embed only matters for write_decision.py paths; the scan
        script's primary path is `ollama run` via subprocess and uses
        shutil.which, which respects $PATH.
        """
        env = os.environ.copy()
        env["PATH"] = "/nonexistent-bin"
        cp = subprocess.run(
            [
                sys.executable, str(SCRIPT),
                "--workdir", str(self.workdir),
                "--transcript", str(self.transcript),
                "--no-db",
            ] + self._isolated([]),
            capture_output=True,
            text=True,
            env=env,
            timeout=20,
        )
        self.assertEqual(cp.returncode, 0, msg=f"stderr: {cp.stderr}")
        review_dir = self._decisions_dir("_unscoped") / "_review"
        self.assertEqual(len(list(review_dir.glob("*.md"))), 0)

    def test_empty_transcript(self) -> None:
        """Empty transcript: exits 0 without a wasted LLM call."""
        empty = self.workdir / "empty.jsonl"
        empty.write_text("")
        cp = run(
            [
                "--workdir", str(self.workdir),
                "--transcript", str(empty),
                "--no-db",
            ] + self._isolated([]),
            timeout=15,
        )
        self.assertEqual(cp.returncode, 0, msg=f"stderr: {cp.stderr}")
        # Empty transcript path: scanner logs "nothing to do" without invoking LLM
        self.assertIn("nothing to do", cp.stderr.lower() + cp.stderr)

    def test_malformed_transcript_line_tolerated(self) -> None:
        """Malformed lines are skipped; remaining lines drive a clean LLM call."""
        bad = self.workdir / "bad.jsonl"
        bad.write_text(
            json.dumps({"type": "user", "message": {"role": "user", "content": "hi"}})
            + "\n"
            + "{not-json\n"
            + json.dumps({"type": "assistant", "message": {"role": "assistant", "content": "ok"}})
            + "\n"
        )
        cp = run(
            [
                "--workdir", str(self.workdir),
                "--transcript", str(bad),
                "--no-db",
            ] + self._isolated([]),
            timeout=180,
        )
        self.assertEqual(cp.returncode, 0, msg=f"stderr: {cp.stderr}")


class HardeningTests(MemIsolationMixin, unittest.TestCase):
    """Offline tests for Stop-hook hardening (budget, log file, no-capture, lock).

    These tests do NOT require ollama; they use --mock-llm-output to drive
    the script with canned LLM responses, or rely on early-exit paths
    (no-capture, lock contention, missing transcript).
    """

    def setUp(self) -> None:
        super().setUp()
        self.tmp = tempfile.TemporaryDirectory()
        self.workdir = Path(self.tmp.name)
        (self.workdir / ".semantic").mkdir(parents=True)
        (self.workdir / ".episodic" / "decisions" / "_history").mkdir(parents=True)
        (self.workdir / ".episodic" / "decisions" / "_review").mkdir(parents=True)
        (self.workdir / ".semantic" / "TAXONOMY.md").write_text(_seed_taxonomy())
        self.transcript = self.workdir / "transcript.jsonl"
        _seed_transcript(self.transcript)
        # Per-test log file lives inside tmpdir so we don't pollute
        # ~/.local/state/build-loop/scan.log.
        self.log_file = self.workdir / "scan.log"
        # Per-test lock file so parallel tests don't collide on /tmp/build-loop-scan.lock.
        self.lock_file = self.workdir / "scan.lock"
        # Mock LLM output: one tier-3 (inferred) item that hits write_review.
        self.mock_path = self.workdir / "mock-llm.json"
        self.mock_path.write_text(
            json.dumps([
                {
                    "decision": "Use pytest for the api package",
                    "evidence": "ok, let's use pytest for the api package.",
                    "confidence": "inferred",
                    "primary_tag": "tooling",
                    "entity": "api",
                    "tags": ["tooling", "testing"],
                    "context": "User confirmed pytest as the test framework",
                    "alternatives": "",
                    "rationale": "Topic-coherent confirmation",
                }
            ])
        )

    def tearDown(self) -> None:
        self.tmp.cleanup()
        super().tearDown()

    def _run(self, extra: list[str], timeout: int = 30, env: dict | None = None) -> subprocess.CompletedProcess:
        args = [
            sys.executable, str(SCRIPT),
            "--workdir", str(self.workdir),
            "--transcript", str(self.transcript),
            "--no-db",
            "--log-file", str(self.log_file),
            "--lock-file", str(self.lock_file),
        ] + extra
        merged_env = os.environ.copy()
        # Phase C: inject isolated AGENT_MEMORY_ROOT so writes go to tmpdir.
        merged_env["AGENT_MEMORY_ROOT"] = self._memroot.name
        if env:
            merged_env.update(env)
        return subprocess.run(args, capture_output=True, text=True, timeout=timeout, env=merged_env)

    def test_log_file_written(self) -> None:
        """--log-file writes timestamped lines; stdout stays empty on success."""
        cp = self._run(["--mock-llm-output", str(self.mock_path)])
        self.assertEqual(cp.returncode, 0, msg=f"stderr: {cp.stderr}")
        self.assertTrue(self.log_file.exists(), msg="log file not created")
        contents = self.log_file.read_text()
        self.assertIn("[scan]", contents, msg=f"log file missing tag: {contents!r}")
        # Each log line must start with an ISO-8601-ish timestamp (Z suffix).
        first_line = contents.strip().splitlines()[0]
        self.assertRegex(first_line, r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z \[scan\]")
        # Stdout is empty on success (script does not print to stdout).
        self.assertEqual(cp.stdout, "", msg=f"unexpected stdout: {cp.stdout!r}")

    def test_no_capture_flag_skips_immediately(self) -> None:
        """`.build-loop/.no-capture` causes immediate clean exit before any work."""
        (self.workdir / ".build-loop").mkdir(parents=True, exist_ok=True)
        (self.workdir / ".build-loop" / ".no-capture").touch()
        cp = self._run(["--mock-llm-output", str(self.mock_path)])
        self.assertEqual(cp.returncode, 0, msg=f"stderr: {cp.stderr}")
        contents = self.log_file.read_text() if self.log_file.exists() else ""
        self.assertIn("no-capture", contents.lower(), msg=f"expected no-capture log: {contents!r}")
        # No artifacts written.
        review_dir = self._decisions_dir("_unscoped") / "_review"
        self.assertEqual(len(list(review_dir.glob("*.md"))), 0)

    def test_budget_exceeded_exits_clean(self) -> None:
        """SCAN_BUDGET_S=0 forces budget-exceeded path; script exits 0 with log message."""
        cp = self._run(
            ["--mock-llm-output", str(self.mock_path)],
            env={"SCAN_BUDGET_S": "0"},
        )
        self.assertEqual(cp.returncode, 0, msg=f"stderr: {cp.stderr}")
        contents = self.log_file.read_text() if self.log_file.exists() else ""
        self.assertIn("budget exceeded", contents.lower(), msg=f"expected budget log: {contents!r}")

    def test_completed_inference_is_preserved_when_budget_expires_before_writes(self) -> None:
        import scan_transcript_for_decisions as scan  # noqa: PLC0415

        with (
            mock.patch.dict(os.environ, {"AGENT_MEMORY_ROOT": self._memroot.name}),
            mock.patch.object(scan, "budget_exceeded", side_effect=[False, True]),
        ):
            rc = scan.main([
                "--workdir", str(self.workdir),
                "--transcript", str(self.transcript),
                "--no-db",
                "--mock-llm-output", str(self.mock_path),
                "--log-file", str(self.log_file),
                "--lock-file", str(self.lock_file),
            ])

        review_dir = self._decisions_dir("_unscoped") / "_review"
        self.assertEqual(rc, 0)
        self.assertEqual(len(list(review_dir.glob("*.md"))), 1)
        self.assertIn("preserved completed inference", self.log_file.read_text())

    def test_log_rotation_when_oversize(self) -> None:
        """Log file >10MB gets truncated to last 1MB on next write."""
        # Pre-fill with 12MB of garbage to trigger rotation
        oversized = b"X" * (12 * 1024 * 1024)
        self.log_file.parent.mkdir(parents=True, exist_ok=True)
        self.log_file.write_bytes(oversized)
        # Use --no-capture path so we don't depend on ollama; it still calls log()
        (self.workdir / ".build-loop").mkdir(parents=True, exist_ok=True)
        (self.workdir / ".build-loop" / ".no-capture").touch()
        cp = self._run([])
        self.assertEqual(cp.returncode, 0, msg=f"stderr: {cp.stderr}")
        size_after = self.log_file.stat().st_size
        # After rotation, file should be ≤ ~1MB + a few new lines (well under 2MB)
        self.assertLess(size_after, 2 * 1024 * 1024, msg=f"rotation didn't shrink log; size={size_after}")
        # And the rotation marker line should be present.
        contents = self.log_file.read_text(errors="replace")
        self.assertIn("rotated", contents.lower())

    def test_lock_contention_skips_cleanly(self) -> None:
        """Second concurrent invocation skips with non-error log when lock held."""
        import fcntl
        # Hold the lock from this process; the subprocess should fail to acquire and exit 0.
        self.lock_file.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(str(self.lock_file), os.O_RDWR | os.O_CREAT, 0o644)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            # Use SCAN_BUDGET_S=0 as a safety net: even if the lock check
            # silently regressed and let the subprocess through, the
            # zero-budget would force an immediate bail before any LLM call.
            # The test still asserts "another scan" log line is the actual
            # exit reason.
            cp = self._run([], env={"SCAN_BUDGET_S": "0"})
            self.assertEqual(cp.returncode, 0, msg=f"stderr: {cp.stderr}")
            contents = self.log_file.read_text() if self.log_file.exists() else ""
            self.assertIn("another scan", contents.lower(), msg=f"expected lock-skip log: {contents!r}")
        finally:
            try:
                fcntl.flock(fd, fcntl.LOCK_UN)
            except OSError:
                pass
            os.close(fd)


class SteeringAnswerExtractionTests(unittest.TestCase):
    """WP-G3: _render_turn must surface AskUserQuestion steering Q + A.

    Pure (no LLM) — guards the fix for the bug where steering answers (the
    highest-value verbatim human intent) were invisible to the scanner because
    _render_turn only handled type==text content blocks.
    """

    def _mod(self):
        import scan_transcript_for_decisions as s  # noqa: PLC0415
        return s

    def test_ask_user_question_tool_use_renders_question_and_options(self) -> None:
        s = self._mod()
        obj = {"type": "assistant", "message": {"role": "assistant", "content": [
            {"type": "tool_use", "name": "AskUserQuestion", "input": {"questions": [
                {"question": "Which storage?", "header": "Storage",
                 "options": [{"label": "Memory"}, {"label": "Repo"}]}
            ]}}
        ]}}
        out = s._render_turn(obj)
        self.assertIn("STEERING QUESTION: Which storage?", out)
        self.assertIn("Memory | Repo", out)

    def test_tool_result_answer_renders_as_steering_answer(self) -> None:
        s = self._mod()
        obj = {"type": "user", "message": {"role": "user", "content": [
            {"type": "tool_result", "tool_use_id": "x",
             "content": 'Your questions have been answered: "Which storage?"="Memory".'}
        ]}}
        out = s._render_turn(obj)
        self.assertIn("STEERING ANSWER:", out)
        self.assertIn('"Which storage?"="Memory"', out)

    def test_unrelated_tool_result_is_not_captured_as_steering(self) -> None:
        s = self._mod()
        obj = {"type": "user", "message": {"role": "user", "content": [
            {"type": "tool_result", "tool_use_id": "y", "content": "exit 0\n12 passed"}
        ]}}
        out = s._render_turn(obj)
        self.assertNotIn("STEERING", out)

    def test_plain_text_still_works(self) -> None:
        s = self._mod()
        obj = {"type": "assistant", "message": {"role": "assistant",
               "content": [{"type": "text", "text": "let's go with Memory"}]}}
        self.assertEqual(s._render_turn(obj), "ASSISTANT: let's go with Memory")




class ScanLockFileResolutionTests(unittest.TestCase):
    """The lock path must be overridable by env so anything invoking the REAL
    hook command can isolate itself. A test cannot pass --lock-file without
    ceasing to test the command that actually ships."""

    def setUp(self) -> None:
        self._saved = os.environ.get(scan.LOCK_FILE_ENV)

    def tearDown(self) -> None:
        if self._saved is None:
            os.environ.pop(scan.LOCK_FILE_ENV, None)
        else:
            os.environ[scan.LOCK_FILE_ENV] = self._saved

    def test_default_is_machine_wide_when_env_unset(self) -> None:
        os.environ.pop(scan.LOCK_FILE_ENV, None)
        self.assertEqual(scan.default_lock_file(), scan.DEFAULT_LOCK_FILE)

    def test_env_overrides_the_default(self) -> None:
        os.environ[scan.LOCK_FILE_ENV] = "/tmp/some-isolated.lock"
        self.assertEqual(scan.default_lock_file(), "/tmp/some-isolated.lock")

    def test_empty_env_falls_back_rather_than_locking_on_empty_path(self) -> None:
        """An empty string would resolve to a path of "" and break flock."""
        os.environ[scan.LOCK_FILE_ENV] = ""
        self.assertEqual(scan.default_lock_file(), scan.DEFAULT_LOCK_FILE)


class CaptureWriteFailureLoggingTests(unittest.TestCase):
    """A failed capture write must leave its reason in the scan log."""

    def _fail(self, stdout: str, stderr: str):
        return mock.patch.object(
            scan.subprocess, "run",
            return_value=subprocess.CompletedProcess([], 1, stdout=stdout, stderr=stderr),
        )

    def test_write_lesson_failure_reports_stderr_and_exit_code(self) -> None:
        with self._fail("", "index.lock stale"):
            ok, detail = scan.write_lesson(Path("."), {"decision": "a lesson"})
        self.assertFalse(ok)
        self.assertIn("index.lock stale", detail)
        self.assertIn("exit 1", detail)

    def test_write_lesson_stderr_wins_over_stdout(self) -> None:
        with self._fail("some stdout noise", "real error"):
            ok, detail = scan.write_lesson(Path("."), {"decision": "a lesson"})
        self.assertFalse(ok)
        self.assertIn("real error", detail)
        self.assertNotIn("noise", detail)

    def test_capture_items_logs_failure_detail(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            log_path = Path(tmp) / "scan.log"
            saved = scan._LOG_FILE_PATH
            scan._LOG_FILE_PATH = log_path
            try:
                with self._fail("", "index.lock stale"):
                    scan._write_capture_items(
                        Path(tmp),
                        [{"capture_class": "lesson", "decision": "keep locks fresh"}],
                        argparse.Namespace(db=None),
                    )
            finally:
                scan._LOG_FILE_PATH = saved
            text = log_path.read_text()
        self.assertIn("index.lock stale", text)
        self.assertIn("keep locks fresh", text)
        self.assertIn("failed=1", text)


class LessonDuplicateAndReportStatementTests(unittest.TestCase):
    """A lesson is filed once across days and projects; report descriptions are activity."""

    TEXT = "Hook timeouts are read as seconds, so 10,000 means about 2.8 hours."

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name) / "store"
        self.root.mkdir()
        patcher = mock.patch.dict(os.environ, {"BUILD_LOOP_MEMORY_STORE_ROOT": str(self.root)})
        patcher.start()
        self.addCleanup(patcher.stop)
        self.addCleanup(self._tmp.cleanup)
        import _paths  # noqa: PLC0415
        _paths.clear_memory_scope_cache()
        self.addCleanup(_paths.clear_memory_scope_cache)
        self.workdir = Path(self._tmp.name) / "repo"
        self.workdir.mkdir()

    def _file(self, project: str | None, day: str) -> Path:
        lane = (self.root / "projects" / project / "lessons") if project else (self.root / "lessons")
        lane.mkdir(parents=True, exist_ok=True)
        return self._file_text(lane, day, self.TEXT)

    def _file_text(self, lane: Path, day: str, text: str, slug: str | None = None) -> Path:
        lane.mkdir(parents=True, exist_ok=True)
        path = lane / f"{day}-lesson-{day}-{slug or scan.lesson_slug(text)}.md"
        path.write_text(f"---\nname: n\ntype: lesson\n---\n\n{text}\n\nObserved in a session on {day}. Evidence: x\n", encoding="utf-8")
        return path

    def _written_name(self, run) -> str:
        argv = run.call_args.args[0]
        return argv[argv.index("--name") + 1]

    def _ok_run(self):
        return mock.patch.object(
            scan.subprocess, "run",
            return_value=subprocess.CompletedProcess([], 0, stdout="written", stderr=""),
        )

    def test_new_lesson_reaches_the_writer(self) -> None:
        with self._ok_run() as run:
            ok, detail = scan.write_lesson(self.workdir, {"decision": self.TEXT})
        self.assertTrue(ok)
        self.assertEqual(run.call_count, 1)
        self.assertNotIn("duplicate", detail)

    def test_same_lesson_from_an_earlier_day_in_another_project_is_not_refiled(self) -> None:
        existing = self._file("groundwork", "2026-12-03")
        with self._ok_run() as run:
            ok, detail = scan.write_lesson(self.workdir, {"decision": self.TEXT})
        self.assertTrue(ok)
        self.assertEqual(run.call_count, 0)
        self.assertIn(str(existing), detail)

    def test_same_lesson_in_the_shared_lane_is_not_refiled(self) -> None:
        self._file(None, "2026-11-01")
        with self._ok_run() as run:
            scan.write_lesson(self.workdir, {"decision": self.TEXT})
        self.assertEqual(run.call_count, 0)

    def test_a_different_lesson_is_still_filed(self) -> None:
        self._file("groundwork", "2026-12-03")
        with self._ok_run() as run:
            scan.write_lesson(self.workdir, {"decision": "Rally imports rewrite occurred_at."})
        self.assertEqual(run.call_count, 1)

    def test_cut_off_evidence_is_accepted_by_the_real_writer_and_filed_once(self) -> None:
        """Runs the canonical writer: a mid-sentence excerpt must not be rejected."""
        subprocess.run(["git", "init", "-q", str(self.workdir)], check=True)
        other = Path(self._tmp.name) / "other"
        subprocess.run(["git", "init", "-q", str(other)], check=True)
        item = {"decision": self.TEXT, "evidence": "Implemented the change.\n\n- Production depe"
                                                   "ndencies were checked and the build stopped mid"}
        first = scan.write_lesson(self.workdir, item)
        self.assertTrue(first[0], first[1])
        self.assertTrue(scan.write_lesson(other, item)[0])
        filed = [p for p in self.root.rglob("*.md") if scan.lesson_slug(self.TEXT) in p.name]
        self.assertEqual(len(filed), 1, filed)
        self.assertTrue(filed[0].read_text().rstrip().endswith("."))

    def test_a_lesson_whose_slug_is_the_tail_of_another_name_is_still_filed(self) -> None:
        self._file_text(self.root / "lessons", "2026-11-01", "Integration tests fail.")
        with self._ok_run() as run:
            scan.write_lesson(self.workdir, {"decision": "Tests fail."})
        self.assertEqual(run.call_count, 1)

    def test_different_lessons_sharing_a_cut_slug_are_both_filed_under_distinct_names(self) -> None:
        opening = "The report states a verified fact about how the system behaves: "
        first, second = opening + "teams use spaces.", opening + "2 of 9 swaps were measured."
        self.assertEqual(scan.lesson_slug(first), scan.lesson_slug(second))
        self._file_text(self.root / "projects" / "a" / "lessons", "2026-10-01", first)
        with self._ok_run() as run:
            ok, detail = scan.write_lesson(self.workdir, {"decision": second})
        self.assertTrue(ok)
        self.assertEqual(run.call_count, 1)
        name = self._written_name(run)
        self.assertNotIn(scan.lesson_slug(first) + ".", name + ".")
        # once filed under its own name, the second sentence is not filed again
        self._file_text(self.root / "projects" / "b" / "lessons", "2026-10-02", second,
                        slug=name.split("-", 3)[3])
        with self._ok_run() as again:
            ok, detail = scan.write_lesson(self.workdir, {"decision": second})
        self.assertEqual(again.call_count, 0)
        self.assertIn("duplicate of", detail)

    def test_a_lesson_holding_a_blank_line_is_filed_once_by_the_real_writer(self) -> None:
        subprocess.run(["git", "init", "-q", str(self.workdir)], check=True)
        item = {"decision": "Hooks time out in seconds.\n\nSo 10,000 is about 2.8 hours.",
                "evidence": "cut mid"}
        self.assertTrue(scan.write_lesson(self.workdir, item)[0])
        ok, detail = scan.write_lesson(self.workdir, item)
        self.assertIn("duplicate of", detail)
        filed = [p for p in self.root.rglob("*.md") if "hooks-time-out" in p.name]
        self.assertEqual(len(filed), 1, filed)

    def test_a_skipped_duplicate_is_counted_as_duplicate_not_lesson(self) -> None:
        self._file("groundwork", "2026-12-03")
        log_path = Path(self._tmp.name) / "scan.log"
        saved = scan._LOG_FILE_PATH
        scan._LOG_FILE_PATH = log_path
        try:
            scan._write_capture_items(
                self.workdir, [{"capture_class": "lesson", "decision": self.TEXT}],
                argparse.Namespace(db=None))
        finally:
            scan._LOG_FILE_PATH = saved
        text = log_path.read_text()
        self.assertIn("duplicate=1", text)
        self.assertIn("lesson=0", text)

    def test_report_statement_detection(self) -> None:
        for text in (
            "The report describes a verified behavior of the codebase.",
            "The report states a verified fact about how the system behaves.",
            "The report outlines a list of ongoing issues.",
            "This report explains the difference between saved and sent.",
        ):
            self.assertTrue(scan.is_report_statement(text), text)
        for text in (
            self.TEXT,
            "The reporter module drops events when the queue is full.",
            "Report lint flags weak verbs; the report describes nothing.",
            "The report states a verified fact: hook timeouts are read as seconds.",
            "The response confirms success even when the write failed, so re-read the row.",
        ):
            self.assertFalse(scan.is_report_statement(text), text)

    def test_report_statement_is_filed_as_activity_not_lesson(self) -> None:
        item = {"capture_class": "lesson", "decision": "The report describes observed behavior."}
        with mock.patch.object(scan, "write_lesson") as lesson, \
                mock.patch.object(scan, "write_activity", return_value=(True, "p")) as activity:
            scan._write_capture_items(self.workdir, [item], argparse.Namespace(db=None))
        lesson.assert_not_called()
        activity.assert_called_once()


if __name__ == "__main__":
    unittest.main(verbosity=2)
