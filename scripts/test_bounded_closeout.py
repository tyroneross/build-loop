#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2025-2026 Tyrone Ross, Jr <46267523+tyroneross@users.noreply.github.com>
# SPDX-License-Identifier: Apache-2.0
from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
import unittest

HERE = Path(__file__).resolve().parent
SCRIPT = HERE / "bounded_closeout.py"
sys.path.insert(0, str(HERE))
import bounded_closeout  # noqa: E402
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
            (root / "src/formatting.py").write_text("f = 1\n", encoding="utf-8")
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

    def _close_both_ways(self, *extra, src="x = 3\n", untracked=None, state=None,
                         first=None, commit=True, move=False, untrack=False):
        """Close the same change with each writer; both must store the same result."""
        bl = next((p for p in (HERE.parent / "target/debug/bl", HERE.parent / "bin/native/bl")
                   if p.is_file()), None)
        writers = {"python": [sys.executable, str(SCRIPT)]}
        if bl:
            writers["native"] = [str(bl), "closeout"]
        rows = {}
        for name, command in writers.items():
            with tempfile.TemporaryDirectory() as td:
                root = Path(td)
                _init_repo(root)
                (root / "src/a.py").write_text(src, encoding="utf-8")
                target = "src/a.py"
                if untracked:
                    target = "src/new.py"
                    (root / target).write_text(untracked, encoding="utf-8")
                if commit:
                    subprocess.run(["git", "-C", td, "-c", "user.name=T", "-c",
                                    "user.email=t@example.com", "commit", "-qam", "c"], check=True)
                if move:
                    target = "src/moved.py"
                    subprocess.run(["git", "-C", td, "mv", "src/a.py", target], check=True)
                    subprocess.run(["git", "-C", td, "-c", "user.name=T", "-c",
                                    "user.email=t@example.com", "commit", "-qm", "move"], check=True)
                if untrack:
                    subprocess.run(["git", "-C", td, "rm", "-q", "--cached", target], check=True)
                (root / ".build-loop").mkdir()
                state_path = root / ".build-loop/state.json"
                if state:
                    state_path.write_text(json.dumps(state), encoding="utf-8")
                base = [*command, "--workdir", td, "--structure", "direct", "--goal", "g",
                        "--reason", "r", "--run-id", "r1", "--file", target,
                        "--check-cmd", "true", "--execute-checks"]
                env = {**os.environ, "BUILD_LOOP_NATIVE_HOOKS": "off"}
                for args in ([first] if first else []) + [list(extra)]:
                    subprocess.run([*base, *args], env=env, capture_output=True, check=False)
                row = json.loads(state_path.read_text(encoding="utf-8"))["runs"][-1]
                rows[name] = (row["outcome"], row["harness"]["review_profile"])
        self.assertEqual(len(set(rows.values())), 1, rows)
        return rows["python"]

    def test_direct_close_judges_size_in_both_writers(self) -> None:
        big = "".join(f"y{i} = {i}\n" for i in range(60))
        self.assertEqual(self._close_both_ways(), ("pass", "skip"))
        self.assertEqual(self._close_both_ways(src=big), ("partial", "standard"))
        self.assertEqual(self._close_both_ways("--auditor-verdict", "yay", src=big),
                         ("pass", "standard"))
        self.assertEqual(self._close_both_ways(src=big, commit=False), ("partial", "standard"))
        self.assertEqual(self._close_both_ways(untracked=big), ("partial", "standard"))
        self.assertEqual(self._close_both_ways(src=big, untracked="z = 1\n"), ("pass", "skip"),
                         "an unrelated last commit is not this run's size")
        self.assertEqual(self._close_both_ways("--diff-range", "HEAD~1..HEAD", src=big),
                         ("partial", "standard"))

    def test_size_is_measured_or_reported_unknown(self) -> None:
        big = "".join(f"y{i} = {i}\n" for i in range(60))

        def git(*args: str) -> str:
            return subprocess.run(["git", "-C", str(root), "-c", "user.name=T", "-c",
                                   "user.email=t@example.com", *args],
                                  capture_output=True, text=True, check=True).stdout.strip()

        def size(files, rng=None, at="."):
            return bounded_closeout._size_context(root / at, rng, *(
                (rng,) if rng else bounded_closeout._git_changed_files(root / at, None)[:1]), files)

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            self.assertEqual(size(["a.py"]), {}, "outside git")
            git("init", "-q")
            (root / "src").mkdir()
            (root / "src/a.py").write_text(big, encoding="utf-8")
            self.assertEqual(size(["src/a.py"]), {"lines_changed": 60}, "no commit yet")
            git("add", "."), git("commit", "-qm", "first")
            self.assertEqual(size(["src/a.py"]), {"lines_changed": 60}, "first commit")
            (root / "src/caf\u00e9.py").write_text(big, encoding="utf-8")
            git("add", "."), git("commit", "-qm", "second")
            names = bounded_closeout._git_changed_files(root, None)[1]
            self.assertEqual(names, ["src/caf\u00e9.py"])
            for at, files in ((".", names), ("src", names), ("src", ["caf\u00e9.py"]),
                              (".", [str(root / names[0])]), (".", ["src"])):
                with self.subTest(at=at, files=files):
                    self.assertEqual(size(files, at=at), {"lines_changed": 60})
            for files, rng in ((["src/typo.py"], None), (["src/a.py"], None),
                               (names, "HEAD..HEAD"), (names, "nope..HEAD")):
                with self.subTest(files=files, rng=rng):
                    self.assertEqual(size(files, rng), {"lines_changed": None})
            git("mv", "src/a.py", "src/b.py"), git("commit", "-qm", "rename")
            self.assertEqual(size(["src/b.py"]), {"lines_changed": 0}, "a pure rename")
            (root / "src/b.py").write_text("", encoding="utf-8")
            self.assertEqual(size(["src/b.py"], "HEAD~1..HEAD"), {"lines_changed": 60},
                             "uncommitted edits count beside a range")

    def test_size_needs_every_named_path_and_follows_moves(self) -> None:
        big = "".join(f"y{i} = {i}\n" for i in range(400))

        def git(at: Path, *args: str) -> None:
            subprocess.run(["git", "-C", str(at), "-c", "user.name=T", "-c",
                            "user.email=t@example.com", *args], capture_output=True, check=True)

        def repo(at: Path) -> Path:
            (at / "src").mkdir(parents=True)
            git(at, "init", "-q")
            for name, text in ((".gitignore", "*.cache\n"), ("src/a.py", "x = 1\n"), ("src/z.py", big)):
                (at / name).write_text(text, encoding="utf-8")
                git(at, "add", "."), git(at, "commit", "-qm", name)
            (at / "src/a.py").write_text("x = 2\n", encoding="utf-8")
            return at

        def size(*files: str, at: str = ".", rng: str | None = None):
            where = root / at
            resolved = bounded_closeout._git_changed_files(where, rng)[0]
            return bounded_closeout._size_context(where, rng, resolved, list(files))["lines_changed"]

        def stored(at: Path) -> dict[str, bytes]:
            """Everything git keeps for the repository."""
            return {str(f): f.read_bytes() for f in (at / ".git").rglob("*") if f.is_file()}

        with tempfile.TemporaryDirectory() as td:
            base = Path(td).resolve()
            root, other = repo(base / "main"), repo(base / "other")
            (other / "src/big.py").write_text(big, encoding="utf-8")
            nested = repo(root / "nested")
            (nested / "src/x.py").write_text(big, encoding="utf-8")
            (root / "real").mkdir()
            (root / "real/n.py").write_text(big, encoding="utf-8")
            os.symlink("real", root / "link")
            git(root, "update-index", "--add", "--cacheinfo", "160000," + "1" * 40 + ",module")
            unmeasured = ("src/typo.py", str(other / "src/big.py"), "../other/src/big.py",
                          "nested/src/x.py", "nested", "link/n.py", "module")
            for name in unmeasured:
                with self.subTest(name=name):
                    self.assertIsNone(size("src/a.py", name))
                    self.assertIsNone(size(name))
            self.assertIsNone(size("src/a.py", "src/typo.py", rng="HEAD~1..HEAD"))
            (root / "src/z.py").write_text(big, encoding="utf-8")  # same content, new timestamp
            git(root, "config", "core.splitIndex", "true")
            before = stored(root)
            self.assertEqual(size("src/a.py", "real/n.py"), 402)
            self.assertTrue(stored(root) == before, "measuring writes nothing to the repository")
            self.assertEqual(size("../real/n.py", "a.py", at="src"), 402)

            (root / "pkg").mkdir()
            (root / "pkg/new.py").write_text("a\nb\nc\n", encoding="utf-8")
            (root / "pkg/big.cache").write_text(big, encoding="utf-8")
            self.assertEqual(size("pkg"), 3, "a directory leaves out what git ignores")
            self.assertEqual(size("pkg/big.cache"), 400, "an ignored file named itself counts")

        for staged in (False, True):
            with self.subTest(staged=staged), tempfile.TemporaryDirectory() as td:
                root = repo(Path(td).resolve())
                self.assertEqual(size("src/z.py"), 400)
                move = (lambda a, b: git(root, "mv", a, b)) if staged else (
                    lambda a, b: (root / a).rename(root / b))
                move("src/z.py", "src/y.py")
                self.assertEqual(size("src/y.py"), 400, "the last commit added it, under its old name")
                git(root, "add", "-A"), git(root, "commit", "-qm", "move")
                git(root, "commit", "-q", "--allow-empty", "-m", "later")
                move("src/y.py", "src/w.py")
                before = stored(root)
                self.assertEqual(size("src/w.py"), 0, "a pure move")
                self.assertTrue(stored(root) == before)
                similar = "".join(f"y{i} = {i}\n" for i in range(300))
                (root / "src/n.py").write_text(similar, encoding="utf-8")
                self.assertEqual(size("src/n.py"), 300, "a new file is not the moved one")

        with tempfile.TemporaryDirectory() as td:
            root = Path(td).resolve()
            git(root, "init", "-q")
            (root / "only.py").write_text(big, encoding="utf-8")
            git(root, "add", "."), git(root, "commit", "-qm", "only")
            (root / "only.py").write_text(big + "z = 1\n", encoding="utf-8")
            self.assertEqual(size("only.py"), 401, "the only commit counts beside an edit")
            (root / "only.py").write_text(big, encoding="utf-8")
            before = stored(root)
            bounded_closeout._git_changed_files(root, None)
            self.assertTrue(stored(root) == before)
            (root / "only.py").write_text(big + "z = 1\n", encoding="utf-8")
            git(root, "commit", "-qam", "second")
            (root / "only.py").write_text(big + "z = 2\n", encoding="utf-8")
            time.sleep(1.1)
            self.assertEqual(size("only.py"), 3, "a same-size edit made as the index was written")
            git(root, "checkout", "-q", "only.py")
            git(root, "clone", "-q", "--depth", "1", f"file://{root}", str(root / "shallow"))
            root = root / "shallow"
            self.assertIsNone(size("only.py"), "a shallow clone hides the commit's size")
            (root / "only.py").write_text(big, encoding="utf-8")
            self.assertEqual(size("only.py"), 1)
            self.assertIsNone(size("only.py", *(f"{'d' * 200}/{i}" for i in range(20000))))

    def test_close_records_a_file_name_that_is_not_utf8(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            _init_repo(root)
            blob = subprocess.run(["git", "-C", td, "rev-parse", "HEAD:src/a.py"],
                                  capture_output=True, text=True, check=True).stdout.strip()
            subprocess.run(["git", "-C", td, "update-index", "-z", "--index-info"], check=True,
                           input=b"100644 " + blob.encode() + b"\tsrc/caf\xe9.py\0")
            subprocess.run(["git", "-C", td, "-c", "user.name=T", "-c", "user.email=t@example.com",
                            "commit", "-qm", "c"], check=True)
            r = run_bounded_closeout(workdir=root, structure="direct", goal="g", reason="r", run_id="r1")
            row = json.loads((root / ".build-loop/state.json").read_text(encoding="utf-8"))["runs"][-1]
            self.assertEqual(row["filesTouched"], ["src/caf\\xe9.py"])
            self.assertEqual(r["outcome"], "pass")

    def test_close_without_named_files_counts_uncommitted_work(self) -> None:
        big = "".join(f"y{i} = {i}\n" for i in range(400))
        bl = HERE.parent / "target/debug/bl"
        writers = [[sys.executable, str(SCRIPT)]] + ([[str(bl), "closeout"]] if bl.is_file() else [])

        def edit(root: Path) -> None:
            (root / "other.py").write_text(big, encoding="utf-8")

        def new(root: Path) -> None:
            (root / "pkg").mkdir()
            (root / "pkg/new.py").write_text(big, encoding="utf-8")

        def first(root: Path) -> None:
            edit(root), new(root)
            subprocess.run(["git", "-C", str(root), "checkout", "-q", "--orphan", "one"], check=True)
            commit(root)

        def records(root: Path) -> None:
            (root / ".build-loop").mkdir()
            (root / ".build-loop/notes.md").write_text(big, encoding="utf-8")

        def nested(root: Path) -> None:
            _init_repo(Path(shutil.copytree(root, root / "nested", ignore=lambda *_: ["src", ".git"])))

        def shallow(root: Path) -> None:
            (root / ".git/shallow").write_text(subprocess.run(
                ["git", "-C", str(root), "rev-parse", "HEAD"], capture_output=True, text=True,
                check=True).stdout, encoding="utf-8")

        def commit(root: Path) -> None:
            subprocess.run(["git", "-C", str(root), "add", "."], check=True)
            subprocess.run(["git", "-C", str(root), "-c", "user.name=T", "-c",
                            "user.email=t@example.com", "commit", "-qm", "c"], check=True)

        def reverted(root: Path) -> None:
            edit(root)
            subprocess.run(["git", "-C", str(root), "add", "."], check=True)
            (root / "other.py").write_text("y0 = 0\n", encoding="utf-8")

        for change, expected in ((None, ("pass", "skip", 2)), (reverted, ("pass", "skip", 2)), (edit, ("partial", "high", 401)),
                                 (new, ("partial", "high", 402)), (first, ("partial", "high", None)),
                                 (records, ("pass", "skip", 2)), (nested, ("pass", "skip", 2)),
                                 (shallow, ("partial", "high", None))):
            for writer in writers:
                with self.subTest(change=change and change.__name__, writer=writer[-1]), \
                        tempfile.TemporaryDirectory() as td:
                    root = Path(td)
                    _init_repo(root)
                    (root / "other.py").write_text("y0 = 0\n", encoding="utf-8")
                    commit(root)
                    (root / "src/a.py").write_text("x = 3\n", encoding="utf-8")
                    commit(root)
                    if change:
                        change(root)
                    subprocess.run([*writer, "--workdir", td, "--structure", "direct", "--goal", "g",
                                    "--reason", "r", "--run-id", "r1", "--check-cmd", "true",
                                    "--execute-checks"], capture_output=True, check=False,
                                   env={**os.environ, "BUILD_LOOP_NATIVE_HOOKS": "off"})
                    row = json.loads((root / ".build-loop/state.json").read_text("utf-8"))["runs"][-1]
                    self.assertEqual((row["outcome"], row["harness"]["review_profile"]), expected[:2])
                    if expected[2] is not None:
                        self.assertEqual(row["harness"].get("lines_changed"), expected[2])
                    self.assertFalse([f for f in row["filesTouched"] if ".build-loop" in f])

    def test_long_file_lists_keep_every_review_owed(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td).resolve()
            _init_repo(root)
            names = [f"docs/{'d' * 60}{i:04}.md" for i in range(1500)] + ["a,b.md", "zzz_auth/login.py"]
            for name in names:
                (root / name).parent.mkdir(exist_ok=True)
                (root / name).write_text("x\n", encoding="utf-8")
            close = dict(workdir=root, structure="direct", goal="g", reason="r", run_id="r1")
            run_bounded_closeout(**close)
            row = json.loads((root / ".build-loop/state.json").read_text("utf-8"))["runs"][-1]
            self.assertLessEqual(set(names), set(row["filesTouched"]))
            owed = (root / ".build-loop/owed-verification.json").read_text("utf-8")
            self.assertIn(bounded_closeout.owed_verification.CROSS_VENDOR_VERIFIER, owed)

    def test_moves_and_typos_close_alike_in_both_writers(self) -> None:
        big = "".join(f"y{i} = {i}\n" for i in range(400))
        self.assertEqual(self._close_both_ways("--file", "src/typo.py"), ("partial", "high"))
        self.assertEqual(self._close_both_ways(src=big, move=True), ("pass", "skip"))
        self._close_both_ways(untrack=True)  # only that both agree

    def test_close_does_not_wait_for_the_callers_stdin(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            _init_repo(Path(td))
            proc = subprocess.Popen(
                [sys.executable, str(SCRIPT), "--workdir", td, "--structure", "direct",
                 "--goal", "g", "--reason", "r", "--file", "src/a.py"],
                stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                env={**os.environ, "BUILD_LOOP_NATIVE_HOOKS": "off"})
            try:
                self.assertEqual(proc.wait(timeout=30), 0)
            finally:
                proc.kill()
                proc.stdin.close()
                proc.wait()

    def test_unknown_size_is_not_passed_by_either_writer(self) -> None:
        self.assertEqual(self._close_both_ways("--file", "src/typo.py",
                                               "--diff-range", "HEAD..HEAD"), ("partial", "high"))

    def test_recording_a_verdict_keeps_earlier_ones(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / ".build-loop/judge-decisions.json"
            path.parent.mkdir()
            old = {"judge_id": "independent-auditor", "run_id": "other", "verdict": "nay"}
            path.write_text(json.dumps({"decisions": [old]}), encoding="utf-8")
            add = dict(run_id="r1", diff_range=None, verdict="yay")
            bounded_closeout._append_auditor_verdict(Path(td), **add)
            self.assertEqual(json.loads(path.read_text())["decisions"][0], old)
            path.write_text("{broken", encoding="utf-8")
            with self.assertRaises(ValueError):
                bounded_closeout._append_auditor_verdict(Path(td), **add)
            self.assertEqual(path.read_text(), "{broken")

    def test_direct_close_keeps_rejections_and_risk_in_both_writers(self) -> None:
        nay = ["--auditor-verdict", "nay"]
        self.assertEqual(self._close_both_ways(first=nay)[0], "fail")
        self.assertEqual(self._close_both_ways("--auditor-verdict", "yay", first=nay)[0], "pass")
        for stakes in ({"stakes": "high"}, {"synthesisDensity": {"count": 8}},
                       {"dispatch_tier": "frontier"}):
            with self.subTest(stakes=stakes):
                self.assertEqual(self._close_both_ways(state=stakes)[0], "partial")
        risky = {"triggers": {"riskSurfaceChange": True}}
        self.assertEqual(self._close_both_ways(state=risky), ("partial", "high"))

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
