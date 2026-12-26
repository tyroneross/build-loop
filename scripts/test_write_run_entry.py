#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2025-2026 Tyrone Ross, Jr <46267523+tyroneross@users.noreply.github.com>
# SPDX-License-Identifier: Apache-2.0
"""Tests for write_run_entry.py. Zero deps. Run: python3 test_write_run_entry.py"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
SCRIPT = HERE / "write_run_entry" / "__main__.py"
RUN_ID_RE = re.compile(r"^run_\d{8}T\d{6}Z_[0-9a-f]{8}$")


def run(args: list[str]) -> subprocess.CompletedProcess:
    # Build-scope records can now actuate a real retrospective; keep its durable
    # promotion in an existing fixture store, never the user's memory checkout.
    with tempfile.TemporaryDirectory(prefix="writer-retro-memory-") as memory:
        return subprocess.run(
            [sys.executable, str(SCRIPT)] + args,
            capture_output=True,
            text=True,
            env={**os.environ, "BUILD_LOOP_MEMORY_STORE_ROOT": memory,
                 "BUILD_LOOP_MEMORY_ROOT": memory, "AGENT_MEMORY_ROOT": memory},
        )


class WriteRunEntryTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.workdir = Path(self.tmp.name)
        self.state = self.workdir / ".build-loop" / "state.json"
        self.experiments = self.workdir / ".build-loop" / "experiments"

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def _base_args(self, **overrides: str) -> list[str]:
        args = {
            "--workdir": str(self.workdir),
            "--goal": "ship write_run_entry",
            "--outcome": "pass",
            "--phases-json": '{"assess":{"status":"pass","duration_s":2}}',
        }
        args.update(overrides)
        flat: list[str] = []
        for k, v in args.items():
            flat.extend([k, v])
        return flat

    def test_first_run_creates_runs_array(self) -> None:
        result = run(self._base_args())
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        run_id = result.stdout.strip()
        self.assertRegex(run_id, RUN_ID_RE)
        state = json.loads(self.state.read_text())
        self.assertIn("runs", state)
        self.assertEqual(len(state["runs"]), 1)
        self.assertEqual(state["runs"][0]["run_id"], run_id)
        self.assertEqual(state["runs"][0]["outcome"], "pass")

    def test_git_run_records_exact_head_commit(self) -> None:
        subprocess.run(["git", "init", "-b", "main"], cwd=self.workdir, check=True,
                       capture_output=True, text=True)
        subprocess.run(["git", "config", "user.email", "test@example.com"],
                       cwd=self.workdir, check=True)
        subprocess.run(["git", "config", "user.name", "Test"],
                       cwd=self.workdir, check=True)
        (self.workdir / "README.md").write_text("candidate\n")
        subprocess.run(["git", "add", "README.md"], cwd=self.workdir, check=True)
        subprocess.run(["git", "commit", "-m", "candidate"], cwd=self.workdir,
                       check=True, capture_output=True, text=True)
        head = subprocess.check_output(
            ["git", "rev-parse", "HEAD"], cwd=self.workdir, text=True).strip()

        result = run(self._base_args())

        self.assertEqual(result.returncode, 0, msg=result.stderr)
        record = json.loads(self.state.read_text())["runs"][0]
        self.assertEqual(record["commit"], head)

    def test_same_run_id_upserts_one_row(self) -> None:
        """A correcting write replaces the row for its run_id in place.

        A second row for one run_id double-counts the run for every consumer
        that aggregates over runs[] — Phase 6 Learn's sample counter and
        recurring-pattern-detector's 3-run threshold.
        """
        run_id = "run_20260912T000000Z_deadbeef"
        first = run(self._base_args(**{"--run-id": run_id, "--outcome": "fail"}))
        self.assertEqual(first.returncode, 0, msg=first.stderr)
        second = run(self._base_args(**{
            "--run-id": run_id,
            "--outcome": "pass",
            "--goal": "corrected goal",
        }))
        self.assertEqual(second.returncode, 0, msg=second.stderr)

        runs = json.loads(self.state.read_text())["runs"]
        self.assertEqual(len(runs), 1, msg=f"expected one row per run_id, got {runs}")
        self.assertEqual(runs[0]["run_id"], run_id)
        self.assertEqual(runs[0]["outcome"], "pass")
        self.assertEqual(runs[0]["goal"], "corrected goal")

    def _range_fixture(self) -> list[str]:
        def git(*args: str) -> str:
            return subprocess.check_output(["git", "-C", str(self.workdir), *args],
                                           stderr=subprocess.DEVNULL, text=True).strip()
        git("init", "-b", "main")
        git("config", "user.name", "Fixture")
        git("config", "user.email", "fixture@example.test")
        commits = []
        for name in ("old", "base", "candidate", "peer"):
            (self.workdir / f"{name}.txt").write_text(name)
            git("add", f"{name}.txt")
            git("commit", "-m", name)
            commits.append(git("rev-parse", "HEAD"))
        return commits

    def test_run_range_survives_stale_shared_state_peer_head_and_repeated_writes(self) -> None:
        old, base, candidate, peer = self._range_fixture()
        self.state.parent.mkdir()
        self.state.write_text(json.dumps({"preBuildSha": old, "runs": []}))
        sys.path.insert(0, str(HERE))
        import owed_verification as ov
        ov.write_manifest(self.workdir, run_id="other-run", diff_range=f"{old}..{base}",
                          owed=["independent-auditor"])
        before_other = [d for d in ov.load_manifest(self.workdir)["debts"]
                        if d["run_id"] == "other-run"]
        # HEAD already belongs to a peer. Explicit endpoint still owns commit
        # and filesTouched; the second write must reuse that pin without flags.
        common = self._base_args(**{"--run-id": "our-run"}) + ["--files-touched-from-git"]
        first = run(common + ["--diff-range", f"{base[:12]}..{candidate[:12]}"])
        self.assertEqual(first.returncode, 0, first.stderr)
        subprocess.run(["git", "-C", str(self.workdir), "commit", "--allow-empty", "-m", "peer later"],
                       check=True, capture_output=True)
        peer = subprocess.check_output(["git", "-C", str(self.workdir), "rev-parse", "HEAD"],
                                       text=True).strip()
        second = run(common)
        self.assertEqual(second.returncode, 0, second.stderr)
        state = json.loads(self.state.read_text())
        record = next(r for r in state["runs"] if r["run_id"] == "our-run")
        self.assertEqual(record["diff_range"], f"{base}..{candidate}")
        self.assertEqual(record["commit"], candidate)
        self.assertEqual(record["filesTouched"], ["candidate.txt"])
        self.assertEqual(state["preBuildSha"], old)
        debts = ov.load_manifest(self.workdir)["debts"]
        ours = [d for d in debts if d["run_id"] == "our-run"]
        self.assertTrue(ours)
        self.assertTrue(all(d["diff_range"] == f"{base}..{candidate}" for d in ours))
        self.assertEqual([d for d in debts if d["run_id"] == "other-run"], before_other)
        self.assertEqual(subprocess.check_output(["git", "-C", str(self.workdir),
                         "rev-parse", "HEAD"], text=True).strip(), peer)

    def test_invalid_diff_range_does_not_write_state(self) -> None:
        _, base, candidate, _ = self._range_fixture()
        for value in ("", "HEAD", "..HEAD", "HEAD..", "HEAD...HEAD", "missing..HEAD",
                      f"{base}..{candidate}:candidate.txt"):
            with self.subTest(value=value):
                result = run(self._base_args(**{"--diff-range": value}))
                self.assertEqual(result.returncode, 1, result.stderr)
                self.assertFalse(self.state.exists())

    def test_explicit_range_update_replaces_prior_pin(self) -> None:
        _, base, candidate, peer = self._range_fixture()
        for endpoint in (candidate, peer):
            result = run(self._base_args(**{"--run-id": "widen", "--diff-range": f"{base}..{endpoint}"}))
            self.assertEqual(result.returncode, 0, result.stderr)
        record = json.loads(self.state.read_text())["runs"][0]
        self.assertEqual(record["diff_range"], f"{base}..{peer}")
        self.assertEqual(record["commit"], peer)

    def test_upsert_preserves_row_position(self) -> None:
        """The corrected row keeps its index; the ledger does not reshuffle."""
        first = run(self._base_args(**{"--run-id": "run_aaa", "--goal": "first"}))
        self.assertEqual(first.returncode, 0, msg=first.stderr)
        self.assertEqual(run(self._base_args(**{"--run-id": "run_bbb", "--goal": "second"})).returncode, 0)
        correction = run(self._base_args(**{"--run-id": "run_aaa", "--goal": "first corrected"}))
        self.assertEqual(correction.returncode, 0, msg=correction.stderr)

        runs = json.loads(self.state.read_text())["runs"]
        self.assertEqual([r["run_id"] for r in runs], ["run_aaa", "run_bbb"])
        self.assertEqual(runs[0]["goal"], "first corrected")

    def test_upsert_carries_evidence_the_correction_omits(self) -> None:
        """Omitting --judge-decisions-json on a correction means 'not supplied
        this pass', never 'delete the auditor verdict'."""
        judges = self.workdir / "judges.json"
        judges.write_text(json.dumps([
            {"judge_id": "independent-auditor", "verdict": "approve"}
        ]))
        first = run(self._base_args(**{
            "--run-id": "run_ccc",
            "--judge-decisions-json": str(judges),
        }))
        self.assertEqual(first.returncode, 0, msg=first.stderr)
        second = run(self._base_args(**{"--run-id": "run_ccc", "--goal": "corrected"}))
        self.assertEqual(second.returncode, 0, msg=second.stderr)

        runs = json.loads(self.state.read_text())["runs"]
        self.assertEqual(len(runs), 1)
        self.assertEqual(runs[0]["judge_decisions"][0]["judge_id"], "independent-auditor")
        self.assertEqual(runs[0]["goal"], "corrected")

    def test_upsert_replaces_evidence_the_correction_supplies(self) -> None:
        """Carry-forward must not make a supplied field uncorrectable."""
        first_judges = self.workdir / "j1.json"
        first_judges.write_text(json.dumps([{"judge_id": "plan-critic", "verdict": "rethink"}]))
        second_judges = self.workdir / "j2.json"
        second_judges.write_text(json.dumps([{"judge_id": "plan-critic", "verdict": "approve"}]))
        self.assertEqual(run(self._base_args(**{
            "--run-id": "run_ddd", "--judge-decisions-json": str(first_judges)})).returncode, 0)
        self.assertEqual(run(self._base_args(**{
            "--run-id": "run_ddd", "--judge-decisions-json": str(second_judges)})).returncode, 0)

        runs = json.loads(self.state.read_text())["runs"]
        self.assertEqual(len(runs), 1)
        self.assertEqual(runs[0]["judge_decisions"][0]["verdict"], "approve")

    def test_write_heals_a_preexisting_duplicate(self) -> None:
        """A ledger written before the upsert fix can already hold two rows for
        one run_id. Correcting only the first would leave the stale twin behind
        and keep the double-count that the fix exists to remove."""
        self.state.parent.mkdir(parents=True, exist_ok=True)
        self.state.write_text(json.dumps({
            "runs": [
                {"run_id": "run_dup", "outcome": "fail", "goal": "old"},
                {"run_id": "run_other", "outcome": "pass", "goal": "other"},
                {"run_id": "run_dup", "outcome": "partial", "goal": "older twin"},
            ]
        }))
        result = run(self._base_args(**{"--run-id": "run_dup", "--goal": "corrected"}))
        self.assertEqual(result.returncode, 0, msg=result.stderr)

        runs = json.loads(self.state.read_text())["runs"]
        self.assertEqual([r["run_id"] for r in runs], ["run_dup", "run_other"])
        self.assertEqual(runs[0]["goal"], "corrected")

    def test_upsert_preserves_another_writers_keys(self) -> None:
        """The row is written by more than one process. scripts/learn/runner.py
        writes `learn`; stop_closeout.py writes `auditor_status`,
        `branch_closeout`, `createdRefs`, `provenance`. An allowlist can only
        enumerate what THIS writer knows about, so a correction must not delete
        keys it has never heard of."""
        self.state.parent.mkdir(parents=True, exist_ok=True)
        self.state.write_text(json.dumps({"runs": [{
            "run_id": "run_rich",
            "goal": "old",
            "outcome": "pass",
            "learn": {"status": "full", "receipt": "r1"},
            "branch_closeout": {"status": "clean"},
            "createdRefs": [{"branch": "bl/run-1"}],
            "provenance": {"written_by": "append_run"},
            "auditor_status": "ran:dispatched-agent",
        }]}))
        result = run(self._base_args(**{"--run-id": "run_rich", "--goal": "corrected"}))
        self.assertEqual(result.returncode, 0, msg=result.stderr)

        row = json.loads(self.state.read_text())["runs"][0]
        self.assertEqual(row["goal"], "corrected")
        for key in ("learn", "branch_closeout", "createdRefs", "provenance", "auditor_status"):
            self.assertIn(key, row, f"a correction deleted {key}, written by another process")
        self.assertEqual(row["learn"]["receipt"], "r1")

    def test_widened_scope_drops_a_verdict_it_would_re_attribute(self) -> None:
        """A judge verdict is scoped to the file set it was rendered against."""
        self.state.parent.mkdir(parents=True, exist_ok=True)
        self.state.write_text(json.dumps({"runs": [{
            "run_id": "run_scope",
            "outcome": "partial",
            "filesTouched": ["a.py"],
            "judge_decisions": [{"judge_id": "independent-auditor", "verdict": "approve"}],
        }]}))
        result = run(self._base_args(**{
            "--run-id": "run_scope",
            "--outcome": "partial",
            "--files-touched": "a.py,b.py,c.py",
        }))
        self.assertEqual(result.returncode, 0, msg=result.stderr)

        row = json.loads(self.state.read_text())["runs"][0]
        self.assertEqual(row["filesTouched"], ["a.py", "b.py", "c.py"])
        self.assertNotIn("judge_decisions", row,
                         "a verdict must not be re-attributed to files no judge saw")

    def test_unchanged_scope_keeps_the_verdict(self) -> None:
        """Precision: the drop fires on a scope CHANGE, not on every correction."""
        judges = self.workdir / "j.json"
        judges.write_text(json.dumps([{"judge_id": "independent-auditor", "verdict": "approve"}]))
        self.assertEqual(run(self._base_args(**{
            "--run-id": "run_same", "--files-touched": "a.py",
            "--judge-decisions-json": str(judges)})).returncode, 0)
        self.assertEqual(run(self._base_args(**{
            "--run-id": "run_same", "--files-touched": "a.py", "--goal": "corrected"})).returncode, 0)

        row = json.loads(self.state.read_text())["runs"][0]
        self.assertEqual(row["judge_decisions"][0]["judge_id"], "independent-auditor")

    def test_review_g_write_sheds_the_floor_writers_source_label(self) -> None:
        """`source: append_run` marks a thin Stop-hook record, and its ABSENCE is
        how run_close_lint.is_orchestrator_grade, append_run, and stop_closeout
        recognize a rich orchestrator record. Carrying it forward would make a
        genuinely closed run read as floor_only."""
        sys.path.insert(0, str(HERE))
        import run_close_lint

        self.state.parent.mkdir(parents=True, exist_ok=True)
        self.state.write_text(json.dumps({"runs": [{
            "run_id": "run_thin", "source": "append_run", "outcome": "pass", "goal": "thin",
        }]}))
        result = run(self._base_args(**{"--run-id": "run_thin", "--goal": "orchestrator close"}))
        self.assertEqual(result.returncode, 0, msg=result.stderr)

        row = json.loads(self.state.read_text())["runs"][0]
        self.assertNotIn("source", row)
        self.assertTrue(run_close_lint.is_orchestrator_grade(row),
                        "a Review-G close must not read as a floor record")

    def test_correction_that_restates_only_goal_keeps_the_verdict(self) -> None:
        """The shape every real Review-G correction takes. A correction that does
        not restate --files-touched has widened nothing, so the run's file set,
        phase map, and the auditor verdict scoped to them all survive. Before
        this guard the empty default read as a scope change and deleted the
        verdict - and push_hold.py treats an absent verdict as NO HOLD, so a
        blocking `nay` would vanish silently."""
        judges = self.workdir / "j.json"
        judges.write_text(json.dumps([{"judge_id": "independent-auditor", "verdict": "nay"}]))
        first = run(self._base_args(**{
            "--outcome": "partial", "--run-id": "run_real",
            "--files-touched": "a.py,b.py",
            "--judge-decisions-json": str(judges),
        }))
        self.assertEqual(first.returncode, 0, msg=first.stderr)

        correction = subprocess.run(
            [sys.executable, str(SCRIPT), "--workdir", str(self.workdir),
             "--run-id", "run_real", "--goal", "corrected", "--outcome", "partial"],
            capture_output=True, text=True,
        )
        self.assertEqual(correction.returncode, 0, msg=correction.stderr)

        row = json.loads(self.state.read_text())["runs"][0]
        self.assertEqual(row["goal"], "corrected")
        self.assertEqual(row["filesTouched"], ["a.py", "b.py"],
                         "an unsupplied flag must not wipe the recorded file set")
        self.assertEqual(row["judge_decisions"][0]["verdict"], "nay",
                         "a blocking verdict must not vanish from a goal-only correction")
        self.assertEqual(row["phases"]["assess"]["status"], "pass",
                         "an unsupplied --phases-json must not wipe the phase map")

    def test_explicitly_empty_file_set_still_clears_it(self) -> None:
        """Precision: the guard protects OMISSION, not every empty value. A
        caller that deliberately passes an empty file set still clears it."""
        self.assertEqual(run(self._base_args(**{
            "--run-id": "run_clear", "--files-touched": "a.py"})).returncode, 0)
        self.assertEqual(run(self._base_args(**{
            "--run-id": "run_clear", "--files-touched": ""})).returncode, 0)

        row = json.loads(self.state.read_text())["runs"][0]
        self.assertEqual(row["filesTouched"], [])

    def test_log_reports_the_action_it_actually_took(self) -> None:
        """"appended" on an upsert is the class of false claim this writer
        exists to stop."""
        first = run(self._base_args(**{"--run-id": "run_log"}))
        self.assertIn("appended run entry", first.stderr)
        second = run(self._base_args(**{"--run-id": "run_log", "--goal": "corrected"}))
        self.assertIn("updated run entry", second.stderr)
        self.assertNotIn("appended run entry", second.stderr)

    def test_log_reports_a_dedupe_distinctly(self) -> None:
        self.state.parent.mkdir(parents=True, exist_ok=True)
        self.state.write_text(json.dumps({"runs": [
            {"run_id": "run_dup2", "goal": "a"}, {"run_id": "run_dup2", "goal": "b"},
        ]}))
        result = run(self._base_args(**{"--run-id": "run_dup2", "--goal": "corrected"}))
        self.assertIn("deduplicated run entry", result.stderr)

    def test_files_touched_from_git_that_yields_nothing_is_not_a_supplied_set(self) -> None:
        """--files-touched-from-git fails open to an empty list when preBuildSha
        is absent or unresolvable, which a squash or rebase produces. Treating
        that empty result as a supplied file set wiped the recorded set and the
        verdict scoped to it - through the repo's own documented Review-G
        remediation command, which passes this flag and no --judge-decisions-json."""
        judges = self.workdir / "j.json"
        judges.write_text(json.dumps([{"judge_id": "independent-auditor", "verdict": "nay"}]))
        first = run(self._base_args(**{
            "--outcome": "partial", "--run-id": "run_git", "--files-touched": "b.py",
            "--judge-decisions-json": str(judges),
        }))
        self.assertEqual(first.returncode, 0, msg=first.stderr)

        state = json.loads(self.state.read_text())
        state["preBuildSha"] = "0" * 40  # the shape a squash or rebase leaves behind
        self.state.write_text(json.dumps(state))

        correction = subprocess.run(
            [sys.executable, str(SCRIPT), "--workdir", str(self.workdir),
             "--run-id", "run_git", "--goal", "corrected", "--outcome", "partial",
             "--files-touched-from-git"],
            capture_output=True, text=True,
        )
        self.assertEqual(correction.returncode, 0, msg=correction.stderr)

        row = json.loads(self.state.read_text())["runs"][0]
        self.assertEqual(row["filesTouched"], ["b.py"],
                         "an unresolvable preBuildSha must not read as an empty file set")
        self.assertEqual(row["judge_decisions"][0]["verdict"], "nay")

    def test_files_touched_from_git_still_supplies_a_real_set(self) -> None:
        """Precision: when git DOES produce files, they are a supplied value."""
        subprocess.run(["git", "init", "-b", "main"], cwd=self.workdir, check=True, capture_output=True)
        subprocess.run(["git", "config", "user.email", "t@e.com"], cwd=self.workdir, check=True)
        subprocess.run(["git", "config", "user.name", "T"], cwd=self.workdir, check=True)
        (self.workdir / "seed.txt").write_text("seed\n")
        subprocess.run(["git", "add", "seed.txt"], cwd=self.workdir, check=True)
        subprocess.run(["git", "commit", "-m", "seed"], cwd=self.workdir, check=True, capture_output=True)
        base = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=self.workdir, text=True).strip()
        (self.workdir / "changed.py").write_text("x\n")
        subprocess.run(["git", "add", "changed.py"], cwd=self.workdir, check=True)
        subprocess.run(["git", "commit", "-m", "work"], cwd=self.workdir, check=True, capture_output=True)

        self.assertEqual(run(self._base_args(**{
            "--run-id": "run_git2", "--files-touched": "old.py"})).returncode, 0)
        state = json.loads(self.state.read_text())
        state["preBuildSha"] = base
        self.state.write_text(json.dumps(state))

        correction = subprocess.run(
            [sys.executable, str(SCRIPT), "--workdir", str(self.workdir),
             "--run-id", "run_git2", "--goal", "g", "--outcome", "pass",
             "--files-touched-from-git"],
            capture_output=True, text=True,
        )
        self.assertEqual(correction.returncode, 0, msg=correction.stderr)
        row = json.loads(self.state.read_text())["runs"][0]
        self.assertIn("changed.py", row["filesTouched"])

    def test_self_heal_folds_in_a_duplicate_rather_than_deleting_it(self) -> None:
        """The writer's self-heal deleted the extra duplicate rows unmerged, so
        a key only the LATER row carried - a security_findings payload, say -
        vanished. That is the same silent evidence loss the upsert was written to
        stop, arriving through the heal instead of the append."""
        self.state.parent.mkdir(parents=True, exist_ok=True)
        self.state.write_text(json.dumps({"runs": [
            {"run_id": "run_heal", "filesTouched": ["a.py"],
             "judge_decisions": [{"judge_id": "independent-auditor", "verdict": "approve"}]},
            {"run_id": "run_heal", "filesTouched": ["a.py"],
             "security_findings": [{"severity": "HIGH", "mapped_risks": ["LLM06"]}]},
        ]}))
        result = run(self._base_args(**{"--run-id": "run_heal", "--goal": "corrected"}))
        self.assertEqual(result.returncode, 0, msg=result.stderr)

        runs = json.loads(self.state.read_text())["runs"]
        self.assertEqual(len(runs), 1)
        self.assertEqual(runs[0]["security_findings"][0]["severity"], "HIGH",
                         "a HIGH finding only the later duplicate carried must survive the heal")
        self.assertEqual(runs[0]["judge_decisions"][0]["judge_id"], "independent-auditor",
                         "an unchanged file set keeps the verdict through the heal")

    def test_self_heal_drops_a_verdict_the_later_duplicate_rescoped(self) -> None:
        """Precision: the scope guard still binds INSIDE the heal. A later
        duplicate carrying a different file set and no new verdict must not
        re-attribute the first row's verdict to files no judge saw."""
        self.state.parent.mkdir(parents=True, exist_ok=True)
        self.state.write_text(json.dumps({"runs": [
            {"run_id": "run_rescope", "filesTouched": ["a.py"],
             "judge_decisions": [{"judge_id": "independent-auditor", "verdict": "approve"}]},
            {"run_id": "run_rescope", "filesTouched": ["b.py"],
             "security_findings": [{"severity": "HIGH"}]},
        ]}))
        self.assertEqual(run(self._base_args(**{"--run-id": "run_rescope", "--goal": "g"})).returncode, 0)

        row = json.loads(self.state.read_text())["runs"][0]
        self.assertNotIn("judge_decisions", row)
        self.assertEqual(row["security_findings"][0]["severity"], "HIGH",
                         "dropping the rescoped verdict must not also drop the finding")

    def test_self_heal_agrees_with_the_repair_tool(self) -> None:
        """Whichever ordering rule is right, the writer's heal and
        dedupe_run_ledger.py must produce the same row from the same inputs, or
        a repair and a rewrite disagree about what the run recorded."""
        sys.path.insert(0, str(HERE))
        sys.path.insert(0, str(HERE / "write_run_entry"))
        from iohelpers import dedupe_runs  # type: ignore

        self.state.parent.mkdir(parents=True, exist_ok=True)
        for count in (2, 3, 4):
            with self.subTest(duplicates=count):
                rows = [
                    {"run_id": "run_eq", "filesTouched": ["a.py"],
                     "phases": {"assess": {"status": "pass"}},
                     "judge_decisions": [{"judge_id": "independent-auditor", "verdict": "approve"}]},
                    {"run_id": "run_eq", "filesTouched": ["a.py"],
                     "security_findings": [{"severity": "HIGH"}], "source": "append_run"},
                ]
                for i in range(2, count):
                    rows.append({"run_id": "run_eq", "filesTouched": ["a.py"], f"extra{i}": i})

                self.state.write_text(json.dumps({"runs": json.loads(json.dumps(rows))}))
                self.assertEqual(
                    run(self._base_args(**{"--run-id": "run_eq", "--goal": "g"})).returncode, 0)
                via_writer = json.loads(self.state.read_text())["runs"][0]

                repaired, _ = dedupe_runs(json.loads(json.dumps(rows)))
                self.state.write_text(json.dumps({"runs": repaired}))
                self.assertEqual(
                    run(self._base_args(**{"--run-id": "run_eq", "--goal": "g"})).returncode, 0)
                via_repair = json.loads(self.state.read_text())["runs"][0]

                # The WHOLE row, not a named subset. A three-key check cannot see
                # a regression in source, judge_decisions, or anything unnamed.
                #
                # `date` is the one field that CANNOT match: the writer stamps
                # it with the wall clock on each of the two invocations above,
                # so the rows differ whenever those straddle a second boundary.
                # That made this test fail roughly once per minute of suite time
                # for a reason that says nothing about the merge, and a gate
                # that fails at random teaches its reader to disregard it. Both
                # rows must still CARRY a date; only its value is exempt.
                self.assertTrue(via_writer.get("date"), "writer row lost its date")
                self.assertTrue(via_repair.get("date"), "repaired row lost its date")
                self.assertEqual(
                    {k: v for k, v in via_writer.items() if k != "date"},
                    {k: v for k, v in via_repair.items() if k != "date"},
                )

    def test_flag_to_field_map_cannot_drift(self) -> None:
        """The map was a positional zip: reordering the field tuple silently
        mis-mapped every flag, and adding a sixth field silently truncated it."""
        sys.path.insert(0, str(HERE / "write_run_entry"))
        import importlib.util as iu

        spec = iu.spec_from_file_location("wre_main", SCRIPT)
        module = iu.module_from_spec(spec)
        spec.loader.exec_module(module)
        self.assertEqual(set(module._FLAG_TO_FIELD.values()),
                         set(module.OMISSION_SENSITIVE_FIELDS))
        self.assertEqual(len(module._FLAG_TO_FIELD), len(module.OMISSION_SENSITIVE_FIELDS))
        # Key side too. getattr(args, attr, None) defaults to None, so a renamed
        # argparse dest would make its field read as permanently defaulted - the
        # same silent mis-mapping, moved one column over.
        dests = set(vars(module.parse_args(
            ["--workdir", str(self.workdir), "--goal", "g", "--outcome", "pass"])))
        self.assertLessEqual(set(module._FLAG_TO_FIELD), dests,
                             "a flag->field key names no argparse dest")

    def test_self_heal_is_stable_across_duplicate_count(self) -> None:
        """Three and four duplicates must fold to the same shape two do, and the
        FIRST row's unique key must survive alongside the later rows'."""
        self.state.parent.mkdir(parents=True, exist_ok=True)
        rows = [{"run_id": "run_many", "filesTouched": ["a.py"], "k0": "first-only"}]
        for i in range(1, 4):
            rows.append({"run_id": "run_many", "filesTouched": ["a.py"], f"k{i}": f"row{i}-only"})
        self.state.write_text(json.dumps({"runs": rows}))

        result = run(self._base_args(**{"--run-id": "run_many", "--goal": "corrected"}))
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        self.assertIn("deduplicated run entry", result.stderr)

        runs = json.loads(self.state.read_text())["runs"]
        self.assertEqual(len(runs), 1)
        for i in range(4):
            self.assertIn(f"k{i}", runs[0], f"the heal dropped k{i}")
        self.assertEqual(runs[0]["goal"], "corrected")

    def test_second_run_appends(self) -> None:
        self.assertEqual(run(self._base_args()).returncode, 0)
        r2 = run(self._base_args(**{"--goal": "second build"}))
        self.assertEqual(r2.returncode, 0, msg=r2.stderr)
        state = json.loads(self.state.read_text())
        self.assertEqual(len(state["runs"]), 2)
        self.assertNotEqual(state["runs"][0]["run_id"], state["runs"][1]["run_id"])

    def test_legacy_state_additive_migration(self) -> None:
        # Simulate Example-iOS-App v0.2.0 shape: no runs[], rich existing data
        self.state.parent.mkdir(parents=True)
        legacy = {
            "goal": "old goal",
            "active": False,
            "currentPhase": "report",
            "phases": {"assess": {"status": "pass"}, "execute": {"status": "pass"}},
            "iterations": 2,
        }
        self.state.write_text(json.dumps(legacy, indent=2))
        result = run(self._base_args())
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        state = json.loads(self.state.read_text())
        # All legacy keys preserved
        for k, v in legacy.items():
            self.assertEqual(state[k], v, f"legacy key {k!r} mutated")
        self.assertEqual(len(state["runs"]), 1)

    def test_confound_across_two_artifacts(self) -> None:
        # Create baseline jsonl files for two experimental artifacts
        self.experiments.mkdir(parents=True)
        for name in ("skill-a", "skill-b"):
            (self.experiments / f"{name}.jsonl").write_text(
                json.dumps({"event": "created", "artifact": name, "baseline_metric": "x", "baseline_value": 1, "target_value": 2, "sample_size_target": 8}) + "\n"
            )
        result = run(self._base_args(**{"--active-experimental-artifacts": "skill-a,skill-b"}))
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        for name, other in (("skill-a", "skill-b"), ("skill-b", "skill-a")):
            lines = (self.experiments / f"{name}.jsonl").read_text().strip().splitlines()
            self.assertEqual(len(lines), 2)  # created + applied
            applied = json.loads(lines[-1])
            self.assertEqual(applied["event"], "applied")
            self.assertEqual(applied["co_applied_experimental_artifacts"], [other])
            self.assertTrue(applied["confounded"])

    def test_malformed_phases_exits_1(self) -> None:
        result = run(self._base_args(**{"--phases-json": "not-json"}))
        self.assertEqual(result.returncode, 1)
        self.assertIn("validation error", result.stderr)

    def test_invalid_outcome_exits_1(self) -> None:
        result = run(self._base_args(**{"--outcome": "bogus"}))
        self.assertEqual(result.returncode, 1)

    def test_single_artifact_not_confounded(self) -> None:
        self.experiments.mkdir(parents=True)
        (self.experiments / "solo.jsonl").write_text(
            json.dumps({"event": "created", "artifact": "solo", "baseline_metric": "x", "baseline_value": 1, "target_value": 2, "sample_size_target": 8}) + "\n"
        )
        result = run(self._base_args(**{"--active-experimental-artifacts": "solo"}))
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        lines = (self.experiments / "solo.jsonl").read_text().strip().splitlines()
        applied = json.loads(lines[-1])
        self.assertEqual(applied["co_applied_experimental_artifacts"], [])
        self.assertFalse(applied["confounded"])

    def test_files_touched_json_is_checked_and_merged(self) -> None:
        listing = self.workdir / "files.json"
        base = ["--workdir", str(self.workdir), "--goal", "g",
                "--outcome", "partial", "--run-id", "r1", "--files-touched", "c.py",
                "--files-touched-json", str(listing)]
        for bad in (None, '"abc"', "[1]", "null", "[", '[""]'):
            with self.subTest(bad=bad):
                if bad is not None:
                    listing.write_text(bad, encoding="utf-8")
                result = run(base)
                self.assertEqual(result.returncode, 1)
                self.assertIn("validation error", result.stderr)
        listing.write_text('["a,b.py", "c.py"]', encoding="utf-8")
        self.assertEqual(run(base).returncode, 0)
        state = json.loads((self.workdir / ".build-loop/state.json").read_text(encoding="utf-8"))
        self.assertEqual(state["runs"][-1]["filesTouched"], ["c.py", "a,b.py"])

    def test_corrupt_state_json_exits_1(self) -> None:
        self.state.parent.mkdir(parents=True)
        self.state.write_text("{corrupted-not-json")
        result = run(self._base_args())
        self.assertEqual(result.returncode, 1)
        self.assertIn("validation error", result.stderr)

    def test_missing_baseline_creates_the_log_and_records_the_applied_row(self) -> None:
        """A missing baseline defers the SWEEP, never the evidence.

        Skipping the append meant most artifacts never got a row at all, so a
        run's evidence was discarded rather than held. The log is append-only
        and the sweep finds the `created` row wherever it sits in the file, so a
        baseline written later still pairs with rows recorded before it.
        """
        result = run(self._base_args(**{"--active-experimental-artifacts": "ghost"}))
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        self.assertIn("no baseline row yet for experiment 'ghost'", result.stderr)
        log = self.experiments / "ghost.jsonl"
        self.assertTrue(log.exists())
        row = json.loads(log.read_text().strip().splitlines()[-1])
        self.assertEqual(row["event"], "applied")
        self.assertIsInstance(row["metric_value"], float)

    def test_applied_row_carries_the_outcome_derived_metric(self) -> None:
        """The row the PRODUCTION writer emits must survive the consumer's filter.

        `scripts/learn/runner.py` keeps only applied rows whose `metric_value`
        is numeric. This writer hardcoded None, so `len(applied)` was always 0
        and no experimental artifact could ever be promoted on evidence.
        """
        self.experiments.mkdir(parents=True, exist_ok=True)
        (self.experiments / "metered.jsonl").write_text(
            json.dumps({"event": "created", "artifact": "metered", "baseline_metric": "x",
                        "baseline_value": 0.5, "target_value": 0.8, "sample_size_target": 8}) + "\n",
            encoding="utf-8",
        )
        result = run(self._base_args(**{
            "--active-experimental-artifacts": "metered",
            "--outcome": "pass",
        }))
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        row = json.loads(
            (self.experiments / "metered.jsonl").read_text().strip().splitlines()[-1]
        )
        self.assertEqual(row["metric_value"], 1.0)
        self.assertEqual(row["outcome"], "pass")

    def test_partial_and_fail_outcomes_map_to_distinct_metric_values(self) -> None:
        for outcome, expected in (("partial", 0.5), ("fail", 0.0)):
            with self.subTest(outcome=outcome):
                name = f"scale-{outcome}"
                self.experiments.mkdir(parents=True, exist_ok=True)
                (self.experiments / f"{name}.jsonl").write_text(
                    json.dumps({"event": "created", "artifact": name}) + "\n", encoding="utf-8"
                )
                result = run(self._base_args(**{
                    "--active-experimental-artifacts": name,
                    "--outcome": outcome,
                }))
                self.assertEqual(result.returncode, 0, msg=result.stderr)
                row = json.loads(
                    (self.experiments / f"{name}.jsonl").read_text().strip().splitlines()[-1]
                )
                self.assertEqual(row["metric_value"], expected)


class ReviewCompletenessGateTests(unittest.TestCase):
    """scope=build review-completeness gate (bl-enforce-independent-auditor-dispatch)."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.workdir = Path(self.tmp.name)
        self.state = self.workdir / ".build-loop" / "state.json"

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def _judge_file(self, decisions: list) -> str:
        p = self.workdir / "judges.json"
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(decisions))
        return str(p)

    def _args(self, **overrides: str) -> list[str]:
        args = {
            "--workdir": str(self.workdir),
            "--goal": "ship a code change",
            "--outcome": "pass",
            "--phases-json": "{}",
        }
        args.update(overrides)
        flat: list[str] = []
        for k, v in args.items():
            flat.extend([k, v])
        return flat

    def test_build_scope_code_pass_without_auditor_exits_3(self) -> None:
        result = run(self._args(**{"--scope": "build", "--files-touched": "src/x.py"}))
        self.assertEqual(result.returncode, 3, msg=result.stderr)
        self.assertIn("independent-auditor", result.stderr)
        self.assertFalse(self.state.exists(), "no entry should be written when the gate fails")

    def test_build_scope_with_auditor_verdict_passes(self) -> None:
        jf = self._judge_file([{"judge_id": "independent-auditor", "verdict": "yay"}])
        result = run(self._args(**{
            "--scope": "build", "--files-touched": "src/x.py", "--judge-decisions-json": jf,
        }))
        self.assertEqual(result.returncode, 0, msg=result.stderr)

    def test_auditor_hook_verdict_also_satisfies(self) -> None:
        jf = self._judge_file([{"judge_id": "independent-auditor-hook", "verdict": "suggest"}])
        result = run(self._args(**{
            "--scope": "build", "--files-touched": "src/x.py", "--judge-decisions-json": jf,
        }))
        self.assertEqual(result.returncode, 0, msg=result.stderr)

    def test_other_judge_only_does_not_satisfy(self) -> None:
        jf = self._judge_file([{"judge_id": "plan-critic", "verdict": "approve"}])
        result = run(self._args(**{
            "--scope": "build", "--files-touched": "src/x.py", "--judge-decisions-json": jf,
        }))
        self.assertEqual(result.returncode, 3, msg=result.stderr)

    def test_build_scope_no_files_no_gate(self) -> None:
        result = run(self._args(**{"--scope": "build"}))
        self.assertEqual(result.returncode, 0, msg=result.stderr)

    def test_build_scope_partial_outcome_no_gate(self) -> None:
        result = run(self._args(**{
            "--scope": "build", "--files-touched": "src/x.py", "--outcome": "partial",
        }))
        self.assertEqual(result.returncode, 0, msg=result.stderr)

    def test_scope_none_no_gate_even_with_code(self) -> None:
        result = run(self._args(**{"--files-touched": "src/x.py"}))  # default scope=none
        self.assertEqual(result.returncode, 0, msg=result.stderr)


class AuditorVerdictAndStakesTests(unittest.TestCase):
    """A rejected run cannot be stored as passed, and the stored row carries the
    stakes and auditor evidence judgment_gate reads."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.workdir = Path(self._tmp.name)
        self.state = self.workdir / ".build-loop" / "state.json"
        self.state.parent.mkdir()

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _close(self, judges=None, *extra: str, outcome="pass", files="src/x.py", scope="build"):
        args = ["--workdir", str(self.workdir), "--goal", "g", "--run-id", "run_t",
                "--outcome", outcome, "--scope", scope]
        if files is not None:
            args += ["--files-touched", files]
        if judges is not None:
            path = self.workdir / "judges.json"
            path.write_text(json.dumps(judges))
            args += ["--judge-decisions-json", str(path)]
        return run([*args, *extra])

    @staticmethod
    def _v(verdict: str, judge: str = "independent-auditor", **extra) -> dict:
        return {"judge_id": judge, "verdict": verdict, **extra}

    def _row(self) -> dict:
        return json.loads(self.state.read_text())["runs"][-1]

    def _gate(self) -> tuple[int, dict]:
        out = subprocess.run([sys.executable, str(HERE / "judgment_gate.py"), "--workdir",
                              str(self.workdir), "--run-id", "run_t", "--json"],
                             capture_output=True, text=True, check=False)
        return out.returncode, json.loads(out.stdout)

    def test_rejected_run_cannot_pass(self) -> None:
        v = self._v
        for judges in (
            [v("nay")], [v("look_again")], [v("fail")], [v("yay"), v("nay")],
            [v("nay"), v("yay", "independent-auditor-hook")],
            [v("nay"), v("yay", status="pending")],
            [v("nay"), v("yay", run_id="other")],
        ):
            with self.subTest(judges=judges):
                result = self._close(judges)
                self.assertEqual(result.returncode, 3, msg=result.stderr)
                self.assertIn("latest verdict", result.stderr)
                self.assertFalse(self.state.exists())

    def test_later_approval_or_suggestion_passes(self) -> None:
        v = self._v
        for judges in ([v("nay"), v("yay")], [v("suggest_correction")],
                       [v("nay", run_id="other"), v("yay", run_id="run_t")]):
            with self.subTest(judges=judges):
                result = self._close(judges)
                self.assertEqual(result.returncode, 0, msg=result.stderr)

    def test_rejected_run_can_be_recorded_as_partial(self) -> None:
        self.assertEqual(self._close([self._v("nay")], outcome="partial").returncode, 0)

    def test_outcome_only_correction_cannot_flip_a_rejection(self) -> None:
        self._close([self._v("nay")], outcome="partial")
        for scope in ("build", "none"):
            with self.subTest(scope=scope):
                result = self._close(files=None, scope=scope)
                self.assertEqual(result.returncode, 3, msg=result.stderr)
        self.assertEqual(self._row()["outcome"], "partial")

    def test_shorter_verdict_list_cannot_erase_a_rejection(self) -> None:
        self._close([self._v("nay")], outcome="partial")
        v = self._v
        for judges, files, scope in (
            ([v("yay", "independent-auditor-hook")], "src/x.py", "build"),
            ([v("yay", "inline-independent-auditor")], "src/x.py", "build"),
            ([], None, "none"), ([v("approve", "plan-critic")], None, "build"),
            (None, "", "build"), (None, "src/other.py", "none"), (None, None, "chunk"),
        ):
            with self.subTest(judges=judges, files=files, scope=scope):
                result = self._close(judges, files=files, scope=scope)
                self.assertEqual(result.returncode, 3, msg=result.stderr)
        self.assertEqual(self._close([v("yay")]).returncode, 0)

    def test_scope_and_filed_verdicts(self) -> None:
        self.assertEqual(self._close([self._v("nay")], scope="none").returncode, 3)
        self.assertEqual(self._close([self._v("nay")], scope="chunk").returncode, 0,
                         "chunk verdicts are advisory")
        self.state.unlink()
        filed = self.state.parent / "judge-decisions.json"
        filed.write_text(json.dumps([self._v("nay", run_id="run_t")]))
        hook = [self._v("yay", "independent-auditor-hook")]
        self.assertEqual(self._close(hook).returncode, 3)
        self.assertEqual(self._close([self._v("yay")]).returncode, 0)

    def test_hook_only_rewrite_drops_the_dispatched_status(self) -> None:
        self.state.write_text(json.dumps({"triggers": {"riskSurfaceChange": True}}))
        self._close([self._v("yay")])
        self._close([self._v("yay", "independent-auditor-hook")])
        self.assertEqual(self._gate()[0], 1)

    def test_new_run_is_gated_despite_a_stale_execution_block(self) -> None:
        self.state.write_text(json.dumps({"triggers": {"riskSurfaceChange": True},
                                          "execution": {"build_loop_id": "old", "id": {"x": 1}}}))
        self._close([self._v("yay", "independent-auditor-hook")])
        self.assertEqual(self._gate()[0], 1)

    def test_stakes_set_after_the_first_write_are_picked_up(self) -> None:
        self._close(outcome="partial")
        state = json.loads(self.state.read_text())
        self.state.write_text(json.dumps({**state, "stakes": "high"}))
        self._close([self._v("yay")])
        self.assertEqual(self._row()["stakes"], "high")

    def test_append_run_records_stakes(self) -> None:
        self.state.write_text(json.dumps({"triggers": {"riskSurfaceChange": True}}))
        out = subprocess.run([sys.executable, str(HERE / "append_run.py"), "--workdir",
                              str(self.workdir), "--run-id", "run_t", "--goal", "g",
                              "--outcome", "done"], capture_output=True, text=True, check=False)
        self.assertEqual(out.returncode, 0, msg=out.stderr)
        self.assertEqual(self._gate()[0], 1)

    def test_fresh_run_does_not_inherit_the_previous_stakes(self) -> None:
        sys.path.insert(0, str(HERE))
        from judgment_gate import STAKES_KEYS
        from rally_point.build_loop_id import generate_or_resume

        self.state.write_text(json.dumps({**dict.fromkeys(STAKES_KEYS, "high"), "runs": []}))
        generate_or_resume(self.workdir, tool="t", session_id="s")
        self.assertFalse(set(STAKES_KEYS) & set(json.loads(self.state.read_text())))

    def test_rejection_survives_intermediate_writes(self) -> None:
        v, hook = self._v, [self._v("yay", "independent-auditor-hook")]
        for middle in (
            dict(judges=[], outcome="partial"),
            dict(files="src/other.py", outcome="partial"),
            dict(judges=hook, scope="chunk", outcome="partial"),
        ):
            for last in (dict(judges=hook), dict(judges=hook, scope="chunk")):
                with self.subTest(middle=middle, last=last):
                    self.state.unlink(missing_ok=True)
                    self._close([v("nay")], outcome="partial")
                    self.assertEqual(self._close(**middle).returncode, 0)
                    self.assertEqual(self._close(**last).returncode, 3)
        self.assertEqual(self._close([v("yay")]).returncode, 0)
        self.assertNotIn("unresolved_rejection", self._row())

    def test_scope_none_rejection_is_not_advisory_at_chunk(self) -> None:
        self._close([self._v("nay")], scope="none", outcome="partial")
        self.assertEqual(self._close(files=None, scope="chunk").returncode, 3)

    def test_copies_of_old_verdicts_are_not_newer_verdicts(self) -> None:
        yay, nay = self._v("yay"), self._v("nay")
        self._close([yay, nay], outcome="partial")
        self.assertEqual(self._close([yay]).returncode, 3)
        self.assertEqual(self._close([yay, nay, yay]).returncode, 0)
        (self.state.parent / "judge-decisions.json").write_text(json.dumps([nay]))
        self.assertEqual(self._close([yay, nay, yay]).returncode, 0)
        (self.state.parent / "judge-decisions.json").write_text(
            json.dumps([{**nay, "run_id": "run_t"}]))
        self.assertEqual(self._close([yay, nay, yay]).returncode, 0,
                         "a copy that names the run is still a copy")

    def test_recorded_risk_is_not_downgraded(self) -> None:
        self.state.write_text(json.dumps({"triggers": {"riskSurfaceChange": True}}))
        self._close(outcome="partial")
        state = json.loads(self.state.read_text())
        self.state.write_text(json.dumps({**state, "triggers": {"runtimeServer": False}}))
        self._close([self._v("yay", "independent-auditor-hook")])
        self.assertEqual(self._gate()[0], 1)

    def test_healing_twins_keeps_a_supported_status(self) -> None:
        self.state.write_text(json.dumps({"runs": [
            {"run_id": "run_t", "stakes": "high", "auditor_status": "ran:dispatched-agent"},
            {"run_id": "run_t", "judge_decisions": [self._v("yay")]}]}))
        self._close(files=None, outcome="partial")
        self.assertEqual(self._gate()[0], 0)

    def test_risky_run_fails_the_gate_until_an_auditor_is_dispatched(self) -> None:
        self.state.write_text(json.dumps({"triggers": {"riskSurfaceChange": True}}))
        self._close([self._v("yay", "independent-auditor-hook")])
        self.assertIs(self._row()["triggers"]["riskSurfaceChange"], True)
        code, out = self._gate()
        self.assertEqual((code, out["stakes_gated"]), (1, True))
        self._close([self._v("yay")])
        self.assertEqual(self._gate()[0], 0)

    def test_ordinary_run_is_not_gated(self) -> None:
        self._close([self._v("yay")])
        self.assertEqual((self._gate()[0], self._gate()[1]["stakes_gated"]), (0, False))

    def test_real_verdict_replaces_the_stop_hook_floor(self) -> None:
        self.state.write_text(json.dumps({"runs": [{
            "run_id": "run_t", "source": "append_run", "riskSurfaceChange": True,
            "auditor_status": "not-run:parent-must-dispatch"}]}))
        self._close([self._v("yay")])
        self.assertEqual(self._gate()[0], 0)

    def test_dropped_verdict_drops_its_status(self) -> None:
        self._close([self._v("yay")])
        self._close(files="src/other.py", outcome="partial")
        self.assertNotIn("auditor_status", self._row())

    def test_correcting_another_run_does_not_inherit_active_stakes(self) -> None:
        self._close([self._v("yay")])
        state = json.loads(self.state.read_text())
        state.update(triggers={"riskSurfaceChange": True}, execution={"run_id": "active"})
        self.state.write_text(json.dumps(state))
        self._close([self._v("yay")])
        self.assertNotIn("triggers", self._row())
        state["execution"] = {"build_loop_id": "run_t"}
        self.state.write_text(json.dumps(state))
        self._close([self._v("yay")])
        self.assertIn("triggers", self._row())


class TrivialRunSkipTests(unittest.TestCase):
    """Owner decision 2026-12-25: a recorded, re-measured trivial skip may pass."""

    SKIP = {"review_profile": "skip", "review_skip_reason": "one-line wording fix"}

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.workdir = Path(self.tmp.name)
        self.manifest = self.workdir / ".build-loop" / "owed-verification.json"
        self.state = self.workdir / ".build-loop" / "state.json"
        self.state.parent.mkdir()
        self._git("init", "-q")
        (self.workdir / "notes.py").write_text("old\n")
        self.base = self._commit()
        self._set_state()

    def _set_state(self, **extra) -> None:
        self.state.write_text(json.dumps({"preBuildSha": self.base, **extra}))

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def _git(self, *args: str) -> str:
        return subprocess.run(
            ["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid",
             "-c", "commit.gpgsign=false", "-c", "core.hooksPath=/dev/null", *args],
            cwd=self.workdir, check=True, capture_output=True, text=True).stdout.strip()

    def _commit(self) -> str:
        self._git("add", "--", ".", ":!.build-loop")
        self._git("commit", "-qm", "c")
        return self._git("rev-parse", "HEAD")

    def _change(self, name: str = "notes.py", text: str = "new\n") -> None:
        path = self.workdir / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
        self._commit()

    def _close(self, harness: dict | None = None, *extra: str, files: str = "notes.py"):
        hj = self.workdir / ".build-loop" / "harness.json"
        hj.write_text(json.dumps(self.SKIP if harness is None else harness))
        return run(["--workdir", str(self.workdir), "--goal", "g", "--run-id", "run_t",
                    "--outcome", "pass", "--scope", "build", "--files-touched", files,
                    "--diff-range", f"{self.base}..HEAD", "--harness-json", str(hj), *extra])

    def _assert_refused(self, result, why: str) -> None:
        self.assertEqual(result.returncode, 3, msg=result.stderr)
        self.assertIn(why, result.stderr)

    def test_trivial_skip_with_reason_passes_and_owes_nothing(self) -> None:
        self._change()
        result = self._close()
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        row = json.loads(self.state.read_text())["runs"][-1]
        self.assertEqual(row["outcome"], "pass")
        self.assertEqual(row["harness"]["review_skip_reason"], self.SKIP["review_skip_reason"])
        self.assertFalse(self.manifest.exists())

    def test_skip_needs_the_claim_and_a_reason(self) -> None:
        self._change()
        self._assert_refused(self._close({"review_profile": "skip"}), "review_skip_reason")
        self._assert_refused(self._close({**self.SKIP, "review_skip_reason": "  "}), "review_skip_reason")
        self._assert_refused(self._close({"review_skip_reason": "x"}), "review_profile")

    def test_large_single_file_is_refused(self) -> None:
        self._change(text="x\n" * 25)
        self._assert_refused(self._close(), "loc_delta")

    def test_understated_file_list_is_refused(self) -> None:
        (self.workdir / "other.py").write_text("y\n")
        self._change()
        self._assert_refused(self._close(files="notes.py"), "multi_file")

    def test_risky_path_is_refused(self) -> None:
        self._change("src/auth/session.py", "x\n")
        self._assert_refused(self._close(files="src/auth/session.py"), "'high'")

    def test_flagged_run_is_refused(self) -> None:
        self._change()
        for state, why in (
            ({"triggers": {"riskSurfaceChange": True}}, "riskSurfaceChange"),
            ({"nonTrivial": True}, "non_trivial"),
            ({"execution": {"resourceProfile": {"execution_profile": "standard"}}}, "standard"),
        ):
            with self.subTest(why=why):
                self._set_state(**state)
                self._assert_refused(self._close(), why)

    def test_empty_diff_is_refused(self) -> None:
        self._assert_refused(self._close(), "could not be measured")

    def test_range_that_omits_part_of_the_run_is_refused(self) -> None:
        self._change(text="x\n" * 300)
        mid = self._git("rev-parse", "HEAD")
        self._change(text="x\n" * 301)
        self._assert_refused(self._close(None, "--diff-range", f"{mid}..HEAD"), "whole run")

    def test_reused_range_after_more_commits_is_refused(self) -> None:
        self._change()
        self.assertEqual(self._close().returncode, 0)
        self._change(text="x\n" * 300)
        result = run(["--workdir", str(self.workdir), "--goal", "g", "--run-id", "run_t",
                      "--outcome", "pass", "--scope", "build", "--files-touched", "notes.py",
                      "--harness-json", str(self.workdir / ".build-loop" / "harness.json")])
        self._assert_refused(result, "whole run")

    def test_uncommitted_work_is_refused(self) -> None:
        self._change()
        (self.workdir / "new_auth.py").write_text("x\n")
        self._assert_refused(self._close(), "uncommitted")

    def test_missing_build_start_is_refused(self) -> None:
        self._change()
        self.state.unlink()
        self._assert_refused(self._close(), "preBuildSha")

    def test_config_scripts_and_hidden_files_are_refused(self) -> None:
        sys.path.insert(0, str(HERE))
        import owed_verification as ov

        for name in (".github/workflows/deploy.yml", "Dockerfile.prod", "Jenkinsfile",
                     "docker-compose.yml", "fly.toml", "Makefile", ".husky/pre-commit", "deploy.sh"):
            with self.subTest(name=name):
                self.assertTrue(ov._runs_or_configures(name))
        self.assertFalse(ov._runs_or_configures("src/notes.py"))
        self._change("deploy.sh", "x\n")
        self._assert_refused(self._close(files="deploy.sh"), "a script")

    def test_subfolder_workdir_is_refused(self) -> None:
        self._change("pkg/a.py", "x\n")
        (self.workdir / "new_auth.py").write_text("x\n")
        pkg = self.workdir / "pkg"
        (pkg / ".build-loop").mkdir()
        (pkg / ".build-loop" / "state.json").write_text(self.state.read_text())
        self._assert_refused(
            self._close(None, "--workdir", str(pkg), files="pkg/a.py"), "repository root")

    def test_hidden_submodule_move_is_refused(self) -> None:
        def pin(sha: str) -> None:
            self._git("update-index", "--add", "--cacheinfo", f"160000,{sha},vendor")
            self._git("commit", "-qm", "sub")
        (self.workdir / ".gitmodules").write_text(
            '[submodule "vendor"]\n\tpath = vendor\n\turl = ./v\n\tignore = all\n')
        self._commit()
        (self.workdir / "vendor").mkdir()
        pin(self.base)
        self.base = self._git("rev-parse", "HEAD")
        self._set_state()
        (self.workdir / "notes.py").write_text("new\n")
        self._git("add", "notes.py")
        pin(self.base)
        self._assert_refused(self._close(), "submodule")

    def test_submodule_move_is_refused(self) -> None:
        self._git("update-index", "--add", "--cacheinfo", f"160000,{self.base},vendor")
        self._git("commit", "-qm", "sub")
        (self.workdir / "vendor").mkdir()
        self._assert_refused(self._close(files="vendor"), "submodule")

    def test_requested_owed_or_rejecting_review_cannot_be_skipped(self) -> None:
        self._change()
        judges = self.workdir / ".build-loop" / "judge-decisions.json"
        for entry in (
            {"judge_id": "independent-auditor", "run_id": "run_t", "verdict": "nay"},
            {"judge_id": "independent-auditor", "verdict": "nay"},
            {"judge_id": "independent-auditor-hook", "run_id": "run_t", "verdict": "pending"},
            {"judge_id": "security-reviewer", "run_id": "run_t", "verdict": "nay"},
        ):
            with self.subTest(entry=entry):
                judges.write_text(json.dumps([entry]))
                # A stamped auditor nay is refused earlier, by the rejection check.
                self._assert_refused(self._close(), "verdict")
        whole = f"{self.base}..{self._git('rev-parse', 'HEAD')}"
        judges.write_text(json.dumps(
            [{"judge_id": "x", "run_id": "other", "verdict": "nay", "diff_range": whole}]))
        self._assert_refused(self._close(), "unresolved verdict")
        judges.write_text(json.dumps(
            {"run_id": "other", "judge_decisions": [{"judge_id": "x", "verdict": "nay"}]}))
        self.manifest.write_text(json.dumps({"run_id": "run_t", "owed": ["independent-auditor"],
            "debts": [{"verifier": "independent-auditor", "run_id": "run_t", "diff_range": "a..b"}]}))
        self._assert_refused(self._close(), "already owes")
        self.manifest.unlink()
        self.assertEqual(self._close().returncode, 0)

    def test_later_larger_diff_rearms_the_audit(self) -> None:
        self._change()
        self.assertEqual(self._close().returncode, 0)
        self._change(text="x\n" * 25)
        result = self._close(None, "--outcome", "partial")
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        self.assertIn("independent-auditor", json.loads(self.manifest.read_text())["owed"])


class AdditiveOptionalFieldsTests(unittest.TestCase):
    """oracle_completeness (B1) + models/harness (C) — additive + optional."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.workdir = Path(self.tmp.name)
        self.state = self.workdir / ".build-loop" / "state.json"

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def _write_json(self, name: str, obj: object) -> str:
        p = self.workdir / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(obj))
        return str(p)

    def _args(self, **overrides: str) -> list[str]:
        args = {
            "--workdir": str(self.workdir),
            "--goal": "additive-fields",
            "--outcome": "pass",
            "--phases-json": "{}",
        }
        args.update(overrides)
        flat: list[str] = []
        for k, v in args.items():
            flat.extend([k, v])
        return flat

    def _last_run(self) -> dict:
        return json.loads(self.state.read_text())["runs"][-1]

    def test_baseline_has_no_new_keys(self) -> None:
        # A run without the new flags must not carry models/harness keys (purely additive).
        self.assertEqual(run(self._args()).returncode, 0)
        r = self._last_run()
        self.assertNotIn("models", r)
        self.assertNotIn("harness", r)

    def test_judge_oracle_completeness_accepted(self) -> None:
        jf = self._write_json("judges.json", [{
            "judge_id": "review-b-validate",
            "verdict": "yay",
            "oracle_completeness": {"covered": "auth+schema", "uncovered": "rate-limit path", "coverage": "partial"},
        }])
        result = run(self._args(**{"--judge-decisions-json": jf}))
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        oc = self._last_run()["judge_decisions"][0]["oracle_completeness"]
        self.assertEqual(oc["coverage"], "partial")
        self.assertEqual(oc["uncovered"], "rate-limit path")

    def test_judge_oracle_completeness_invalid_coverage_rejected(self) -> None:
        jf = self._write_json("judges.json", [{
            "judge_id": "review-b-validate", "verdict": "yay",
            "oracle_completeness": {"coverage": "mostly"},  # not in full|partial|thin
        }])
        result = run(self._args(**{"--judge-decisions-json": jf}))
        self.assertEqual(result.returncode, 1)
        self.assertIn("oracle_completeness", result.stderr)

    def test_judge_without_oracle_completeness_still_valid(self) -> None:
        jf = self._write_json("judges.json", [{"judge_id": "review-b-validate", "verdict": "yay"}])
        self.assertEqual(run(self._args(**{"--judge-decisions-json": jf})).returncode, 0)

    def test_models_and_harness_written_when_supplied(self) -> None:
        mf = self._write_json("models.json", {"orchestrator": "opus", "implementer": "sonnet"})
        hf = self._write_json("harness.json", {"scaffold": "build-loop-mode-A", "context_budget": 200000})
        result = run(self._args(**{"--models-json": mf, "--harness-json": hf}))
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        r = self._last_run()
        self.assertEqual(r["models"]["orchestrator"], "opus")
        self.assertEqual(r["harness"]["scaffold"], "build-loop-mode-A")

    def test_models_non_object_rejected(self) -> None:
        mf = self._write_json("models.json", ["opus", "sonnet"])  # list, not object
        result = run(self._args(**{"--models-json": mf}))
        self.assertEqual(result.returncode, 1)
        self.assertIn("--models-json", result.stderr)

    def test_empty_harness_file_skipped(self) -> None:
        hf = self.workdir / "empty.json"
        hf.write_text("")
        result = run(self._args(**{"--harness-json": str(hf)}))
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        self.assertNotIn("harness", self._last_run())



class OwedVerificationEnforcementTests(unittest.TestCase):
    """GAP-1: a run cannot close with neither a verdict nor a manifest."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.workdir = Path(self.tmp.name)
        self.state = self.workdir / ".build-loop" / "state.json"
        self.manifest = self.workdir / ".build-loop" / "owed-verification.json"

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def _judge_file(self, decisions: list) -> str:
        p = self.workdir / "judges.json"
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(decisions))
        return str(p)

    def _args(self, **overrides: str) -> list[str]:
        args = {
            "--workdir": str(self.workdir),
            "--goal": "ship a code change",
            "--outcome": "pass",
            "--phases-json": "{}",
        }
        args.update(overrides)
        flat: list[str] = []
        for k, v in args.items():
            flat.extend([k, v])
        return flat

    def test_pending_hook_packet_does_not_satisfy_the_auditor_requirement(self) -> None:
        """The verdict-blindness defect, tested where it actually lives.

        `auditor_present` matched on the judge_id substring alone, so six
        `verdict: pending, status: packet_emitted` rows -- an audit packet
        EMITTED and never answered -- certified two real runs as reviewed.
        A packet is a request for a verdict, not a verdict.

        Asserted against the function rather than the CLI on purpose: the CLI
        rejects `pending` earlier, on the judge-decision verdict ENUM, but
        `scripts/audit_before_commit.py` writes these rows straight into
        state.json without passing that enum. So the enum is not the control
        here, and testing through the CLI would prove a protection this defect
        routes around.
        """
        sys.path.insert(0, str(HERE))
        from write_run_entry.validators import auditor_present

        packet = [{"judge_id": "independent-auditor-hook",
                   "verdict": "pending", "status": "packet_emitted"}]
        self.assertFalse(auditor_present(packet),
                         "an emitted-but-unanswered packet is not a verdict")
        # ...and the exact six-row shape the two real runs carried.
        self.assertFalse(auditor_present(packet * 6))

    def test_a_rendered_verdict_still_satisfies(self) -> None:
        """Acquittal half: the tightening must not reject real verdicts, and a
        NEGATIVE verdict is still a verdict -- `nay` means the auditor ran."""
        sys.path.insert(0, str(HERE))
        from write_run_entry.validators import auditor_present

        for verdict in ("yay", "suggest", "nay", "rethink", "new_approach"):
            with self.subTest(verdict=verdict):
                self.assertTrue(auditor_present(
                    [{"judge_id": "independent-auditor", "verdict": verdict}]))

    def test_entry_past_the_gate_without_a_verdict_leaves_a_manifest(self) -> None:
        """The exit-3 gate only fires on scope=build + pass + filesTouched.
        Everything outside that intersection reached the writer owing nothing
        on disk -- which is where all five real runs landed."""
        result = run(self._args(**{
            "--scope": "none", "--files-touched": "src/x.py", "--outcome": "partial",
        }))
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        self.assertTrue(self.manifest.exists(),
                        "a code-touching run with no verdict must owe one")
        owed = json.loads(self.manifest.read_text())["owed"]
        self.assertIn("independent-auditor", owed)
        self.assertIs(json.loads(self.state.read_text()).get("review_incomplete"), True)

    def test_a_quiet_entry_owes_nothing(self) -> None:
        """Precision: a run that touched nothing and engaged no auditor is not
        an escaped review. A flag that is always on is a flag nobody reads."""
        result = run(self._args(**{"--outcome": "partial"}))
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        self.assertFalse(self.manifest.exists())


if __name__ == "__main__":
    unittest.main(verbosity=2)
