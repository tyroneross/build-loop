# SPDX-FileCopyrightText: 2025-2026 Tyrone Ross, Jr <46267523+tyroneross@users.noreply.github.com>
# SPDX-License-Identifier: Apache-2.0
"""Offline checks for private review history and safe replay."""
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from agent_review import prepare, record  # noqa: E402


class AgentReviewTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.work = Path(tmp.name).resolve()
        self.root = self.work / ".build-loop/reviews"
        self.root.mkdir(parents=True)
        self.git("init", "-q")
        self.git("config", "core.excludesFile", "/dev/null")
        (self.work / "pending").write_text("untouched")
        self.git("add", "pending")

    def git(self, *args):
        return subprocess.check_output(["git", *args], cwd=self.work, text=True).strip()

    def history(self, *args):
        return self.git("--git-dir", str(self.root / ".history.git"), *args)

    def example(self, run="review-1", **updates):
        folder = self.root / run
        folder.mkdir(exist_ok=True)
        receipt = dict(observed_model="Qwen/3", requested_model="Qwen/3", decision_id="x",
                       status="completed", source="test-run", finding="private transcript\nsecond line")
        (folder / "model result.json").write_text(json.dumps(receipt))
        return dict(dict(run_id=run, method="adversarial", topic="Offline storage",
                         date="2026-12-19", revision="a" * 40, status="complete",
                         decision="Keep the index on disk.", findings=["Cold start exceeded the budget."],
                         follow_up="Check the first query.", results=[run + "/model result.json"]), **updates)

    def test_private_history_and_idempotent_rebuild(self):
        q = self.example()
        first = record(self.work, q)
        self.assertEqual(first, record(self.work, q))
        self.assertEqual(self.history("rev-list", "--count", "HEAD"), "1")
        self.assertEqual(self.history("ls-tree", "-r", "--name-only", "HEAD").splitlines(),
                         ["README.md", "review-1/README.md"])
        self.assertEqual(self.git("status", "--porcelain"), "A  pending")
        readme = self.root / "review-1/README.md"
        text = readme.read_text()
        self.assertIn("[Qwen/3](model%20result.json)", text)
        self.assertNotIn("private transcript", text)
        self.assertIn(q["revision"], text)
        readme.unlink()
        (self.root / "README.md").unlink()
        self.assertEqual(record(self.work)["history"], first["history"])
        self.assertEqual(readme.read_text(), text)
        with self.assertRaises(ValueError):
            record(self.work, dict(q, decision="Replace the index."))

    def test_versions_and_lookup(self):
        for name, topic in (("one", "Offline storage"), ("two", "offline Storage"), ("three", "Search")):
            record(self.work, self.example(name, topic=topic))
        index = (self.root / "README.md").read_text()
        self.assertIn("Search · v1", index)
        self.assertIn("offline Storage · v2", index)
        self.assertLess(index.index("two/README.md"), index.index("one/README.md"))
        self.assertEqual(self.history("rev-list", "--count", "HEAD"), "3")

    def test_parallel_recorders(self):
        with ThreadPoolExecutor(3) as pool:
            results = list(pool.map(lambda i: record(self.work, self.example(f"session-{i}")), range(3)))
        self.assertEqual(sorted(r["review"]["version"] for r in results), [1, 2, 3])
        self.assertEqual(record(self.work)["runs"], 3)

    def test_cross_run_and_missing_evidence(self):
        q = self.example()
        for edit in (dict(run_id="../oops"), dict(run_id="another"), dict(revision="HEAD"),
                     dict(results=["../private.json"]), dict(results=[]), dict(status="unavailable"),
                     dict(results=q["results"] * 2), dict(topic="one\ntwo")):
            with self.assertRaises(ValueError):
                record(self.work, dict(q, **edit))
        record(self.work, dict(q, status="unavailable", results=[]))
        self.assertIn("Unavailable", (self.root / "README.md").read_text())

    def test_does_not_replace_user_notes_or_follow_links(self):
        q = self.example()
        readme = self.root / "README.md"
        readme.write_text("notes")
        with self.assertRaises(ValueError):
            record(self.work, q)
        self.assertEqual(readme.read_text(), "notes")
        readme.unlink()
        (self.root / "link").symlink_to(self.work)
        with self.assertRaises(ValueError):
            record(self.work, dict(q, run_id="link", status="unavailable", results=[]))
        self.assertFalse((self.work / "README.md").exists())

    def test_linked_worktree_results_survive_closeout(self):
        self.git("-c", "user.name=Test", "-c", "user.email=test@localhost",
                 "-c", "commit.gpgsign=false", "commit", "-qm", "seed")
        linked = self.work / "linked"
        self.git("worktree", "add", "-q", "--detach", str(linked))
        q = self.example()
        source = self.root / q["results"][0]
        target = linked / ".build-loop/reviews" / q["results"][0]
        target.parent.mkdir(parents=True)
        source.rename(target)
        reserved = target.with_name("agent-review.json")
        target.rename(reserved)
        with self.assertRaisesRegex(ValueError, "reserved"):
            record(linked, dict(q, results=["review-1/agent-review.json"]))
        reserved.rename(target)
        result = record(target.parent, q)
        self.assertEqual(result["index"], str(self.root / "README.md"))
        self.git("-C", str(linked), "add", "-A")
        self.assertEqual(self.git("-C", str(linked), "diff", "--cached", "--name-only"), "")
        target.write_text(target.read_text().replace("private transcript", "changed"))
        with self.assertRaises(ValueError):
            record(linked, q)
        target.unlink()
        self.git("worktree", "remove", str(linked))
        self.assertIn("private transcript", source.read_text())
        self.assertEqual(record(self.work)["runs"], 1)

    def test_existing_ignore_file_protects_raw_replies_and_git_database(self):
        ignore = self.root / ".gitignore"
        ignore.write_bytes(b"*.log")
        prepare(self.work)
        q = self.example()
        self.git("add", "-A")
        self.assertEqual(self.git("diff", "--cached", "--name-only"), "pending")
        record(self.work, q)
        self.git("add", "-A")
        self.assertEqual(self.git("diff", "--cached", "--name-only"), "pending")
        self.assertEqual(ignore.read_text(), "*.log\n*\n")

    def test_reserved_receipt_name_is_never_overwritten(self):
        q = self.example()
        original = self.root / q["results"][0]
        reserved = original.with_name("agent-review.json")
        data = original.read_bytes()
        original.rename(reserved)
        with self.assertRaises(ValueError):
            record(self.work, dict(q, results=["review-1/agent-review.json"]))
        self.assertEqual(reserved.read_bytes(), data)

    def test_historical_audit_must_match_revision(self):
        audit = dict(verdict="suggest_correction", response="review", observed_model="opus",
                     run_id="panel", diff_range="b"*40 + ".." + "a"*40)
        (self.root / "legacy.json").write_text(json.dumps(audit))
        q = self.example("panel", results=["legacy.json"])
        with self.assertRaises(ValueError):
            record(self.work, q)
        record(self.work, dict(q, revision=audit["diff_range"]))
        self.assertIn("(../legacy.json)", (self.root / "panel/README.md").read_text())
