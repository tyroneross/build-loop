#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2025-2026 Tyrone Ross, Jr <46267523+tyroneross@users.noreply.github.com>
# SPDX-License-Identifier: Apache-2.0
from __future__ import annotations

import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

HERE = Path(__file__).resolve().parent
SCRIPT = HERE / "bounded_closeout.py"
sys.path.insert(0, str(HERE))
from bounded_closeout import run_bounded_closeout  # noqa: E402


def _init_repo(root: Path) -> tuple[str, str]:
    env = {
        "PATH": "/usr/bin:/bin:/opt/homebrew/bin",
        "GIT_AUTHOR_NAME": "Test User",
        "GIT_AUTHOR_EMAIL": "test@example.com",
        "GIT_COMMITTER_NAME": "Test User",
        "GIT_COMMITTER_EMAIL": "test@example.com",
        "HOME": str(root),
    }
    subprocess.run(["git", "-C", str(root), "init", "-q"], env=env, check=True)
    (root / "src").mkdir()
    (root / "src/a.py").write_text("x = 1\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(root), "add", "."], env=env, check=True)
    subprocess.run(["git", "-C", str(root), "commit", "-q", "-m", "base"], env=env, check=True)
    base = subprocess.run(["git", "-C", str(root), "rev-parse", "HEAD"], env=env, capture_output=True, text=True, check=True).stdout.strip()
    (root / "src/a.py").write_text("x = 2\n", encoding="utf-8")
    (root / "src/b.py").write_text("y = 3\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(root), "add", "."], env=env, check=True)
    subprocess.run(["git", "-C", str(root), "commit", "-q", "-m", "change"], env=env, check=True)
    head = subprocess.run(["git", "-C", str(root), "rev-parse", "HEAD"], env=env, capture_output=True, text=True, check=True).stdout.strip()
    return base, head


class BoundedCloseoutTests(unittest.TestCase):
    def test_direct_single_file_passes_without_auditor_overhead(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            receipt = run_bounded_closeout(
                workdir=root,
                structure="direct",
                goal="Update formatting helper",
                reason="Single bounded file with unit check",
                files_touched=["src/formatting.py"],
                check_commands=["python3 -c 'assert 1 + 1 == 2'"],
                execute_checks=True,
            )
            self.assertEqual(receipt["outcome"], "pass")
            self.assertEqual(receipt["execution_profile"], "skip")
            self.assertEqual(receipt["lint_status"], "recorded")

    def test_fixed_chain_passes_when_auditor_yay_and_records_canonical_state(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            base, head = _init_repo(root)
            receipt = run_bounded_closeout(
                workdir=root,
                structure="fixed-chain",
                goal="Update a.py and b.py in sequence",
                reason="Known two-file dependency chain",
                diff_range=f"{base}..{head}",
                check_commands=["python3 -c 'assert True'"],
                auditor_verdict="yay",
                execute_checks=True,
            )
            self.assertEqual(receipt["outcome"], "pass")
            self.assertEqual(receipt["scope"], "build")
            self.assertEqual(receipt["execution_profile"], "standard")
            self.assertEqual(receipt["lint_status"], "recorded")
            state = json.loads((root / ".build-loop/state.json").read_text(encoding="utf-8"))
            self.assertEqual(len(state["runs"]), 1)
            self.assertEqual(state["runs"][0]["harness"]["structure"], "fixed-chain")

    def test_fixed_chain_without_auditor_honestly_records_partial(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            base, head = _init_repo(root)
            receipt = run_bounded_closeout(
                workdir=root,
                structure="fixed-chain",
                goal="Two-file edit without auditor available",
                reason="Known chain, delegation disabled",
                diff_range=f"{base}..{head}",
                check_commands=["python3 -c 'assert True'"],
                auditor_verdict="not-run",
            )
            self.assertEqual(receipt["outcome"], "partial")
            self.assertEqual(receipt["lint_status"], "review_owed")

    def test_high_risk_single_host_waiver_clears_cross_vendor_debt_cleanly(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            base, head = _init_repo(root)
            proc = subprocess.run(
                [
                    sys.executable,
                    str(SCRIPT),
                    "--workdir",
                    str(root),
                    "--structure",
                    "fixed-chain",
                    "--goal",
                    "Harden auth token check",
                    "--reason",
                    "Bounded auth guard update",
                    "--diff-range",
                    f"{base}..{head}",
                    "--file",
                    "src/auth/token.py",
                    "--check-cmd",
                    "python3 -c 'assert True'",
                    "--execute-checks",
                    "--auditor-verdict",
                    "yay",
                    "--cross-vendor-waiver-reason",
                    "Single-host offline session; no peer vendor CLI configured",
                    "--json",
                ],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)
            payload = json.loads(proc.stdout)
            self.assertEqual(payload["outcome"], "pass")
            self.assertTrue(payload["cross_vendor_required"])
            self.assertEqual(payload["learn_status"], "complete")
            self.assertEqual(payload["lint_status"], "recorded")

    def test_unexecuted_check_cmd_does_not_bypass_acceptance_incomplete(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            receipt = run_bounded_closeout(
                workdir=root,
                structure="direct",
                goal="Touch code without executing checks",
                reason="Single file",
                files_touched=["src/formatting.py"],
                check_commands=["true"],
                execute_checks=False,
            )
            self.assertEqual(receipt["lint_status"], "acceptance_incomplete")

    def test_prior_owed_verification_debt_preserved_across_second_run(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            base, head = _init_repo(root)
            r1 = run_bounded_closeout(
                workdir=root,
                run_id="run_owed_1",
                structure="fixed-chain",
                goal="First run owes auditor",
                reason="Chain",
                diff_range=f"{base}..{head}",
                check_commands=["true"],
                execute_checks=True,
                auditor_verdict="not-run",
            )
            self.assertEqual(r1["lint_status"], "review_owed")
            # Second independent direct run must NOT clobber run_owed_1's owed manifest.
            r2 = run_bounded_closeout(
                workdir=root,
                run_id="run_clean_2",
                structure="direct",
                goal="Second clean helper edit",
                reason="Single file",
                files_touched=["src/formatting.py"],
                check_commands=["true"],
                execute_checks=True,
            )
            self.assertEqual(r2["outcome"], "pass")
            manifest = json.loads((root / ".build-loop/owed-verification.json").read_text(encoding="utf-8"))
            debt_runs = {d.get("run_id") for d in manifest.get("debts", [])}
            self.assertIn("run_owed_1", debt_runs)

    def test_rejects_empty_or_hook_run_id_and_handles_suggest_correction(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            for bad_id in ("", "hook_trace_1"):
                with self.assertRaisesRegex(ValueError, "invalid run_id"):
                    run_bounded_closeout(
                        workdir=root,
                        run_id=bad_id,
                        structure="direct",
                        goal="Bad id",
                        reason="Test",
                        files_touched=["src/x.py"],
                        check_commands=["true"],
                        execute_checks=True,
                    )
            r = run_bounded_closeout(
                workdir=root,
                run_id="run_direct_suggest",
                structure="direct",
                goal="Direct with suggest_correction",
                reason="Single file",
                files_touched=["src/x.py"],
                check_commands=["true"],
                execute_checks=True,
                auditor_verdict="suggest_correction",
            )
            self.assertEqual(r["outcome"], "partial")

    def test_native_rust_closeout_satisfies_run_close_lint_including_require_learn(self) -> None:
        bl_bin = HERE.parent / "bin" / "native" / "bl"
        if not bl_bin.is_file():
            self.skipTest("native bl binary not built")
        import run_close_lint

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            base, head = _init_repo(root)
            proc = subprocess.run(
                [
                    str(bl_bin),
                    "closeout",
                    "--workdir",
                    str(root),
                    "--structure",
                    "fixed-chain",
                    "--run-id",
                    "run_native_rust_closeout",
                    "--goal",
                    "Native Rust closeout verification",
                    "--reason",
                    "Known two-file chain",
                    "--diff-range",
                    f"{base}..{head}",
                    "--check-cmd",
                    "true",
                    "--execute-checks",
                    "--auditor-verdict",
                    "yay",
                    "--json",
                ],
                capture_output=True,
                text=True,
                check=True,
            )
            receipt = json.loads(proc.stdout)
            self.assertEqual(receipt["outcome"], "pass")
            self.assertEqual(receipt["learn_status"], "complete")
            lint = run_close_lint.check(
                root,
                run_id="run_native_rust_closeout",
                require_orchestrator=True,
                require_learn=True,
            )
            self.assertEqual(lint["status"], "recorded", lint)


if __name__ == "__main__":
    unittest.main(verbosity=2)
