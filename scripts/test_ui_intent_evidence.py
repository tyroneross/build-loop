# SPDX-FileCopyrightText: 2026 Tyrone Ross, Jr
# SPDX-License-Identifier: Apache-2.0
"""Check the public acceptance command with a real checkout-relative input."""
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

SCRIPT = Path(__file__).with_name("acceptance_probe.py").resolve()


class TestUIIntent(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.directory = Path(temp.name)
        self.root = self.directory / "app"
        self.root.mkdir()
        self.file = self.root / "panel.js"
        self.file.write_text("open()")
        self.receipt = self.directory / "evidence.json"
        self.check = dict(kind="shortcut.open", subject="search.panel", required=True,
                          status="match", source="owner", expected="Meta+k", actual="Meta+k")
        self.input = dict(path="panel.js", sha256=hashlib.sha256(self.file.read_bytes()).hexdigest())
        self.data = dict(schema="rosslabs.ui-evidence.v1", goal="Open search with Command K",
                         status="match", checks=[self.check], inputs=[self.input])

    def invoke(self, exit_code, verdict, *, write=True, selected=True, script=SCRIPT):
        if write:
            self.receipt.write_text(json.dumps(self.data))
        cmd = [sys.executable, "-B", str(script), "ui-intent", "--workdir", str(self.root), "--json"]
        if selected:
            cmd.extend(["--evidence", str(self.receipt)])
        proc = subprocess.run(cmd, cwd=self.directory, capture_output=True, text=True, timeout=5)
        self.assertEqual(proc.returncode, exit_code, proc.stdout + proc.stderr)
        result = json.loads(proc.stdout)
        self.assertEqual(result["verdict"], verdict, result)
        return result

    def test_match_and_optional_gap(self):
        self.data["checks"].append(dict(kind="motion", subject="search.panel", required=False,
                                        source="designer", status="unverified"))
        row = self.invoke(0, "match")
        self.assertEqual(row["required"], 1)
        self.assertEqual(len(row["checks"]), 2)
        self.assertEqual(row["coverage"], {"match": 1, "drift": 0, "unverified": 1})

    def test_duplicate_does_not_inflate_coverage(self):
        self.data["checks"].append(dict(self.check))
        self.invoke(2, "unverified")

    def test_drift_and_false_success(self):
        self.check.update(actual="Meta+x")
        self.invoke(2, "unverified")
        self.check.update(status="drift")
        self.invoke(2, "unverified")
        self.data["status"] = "drift"
        self.invoke(1, "drift")

    def test_missing_or_unverified(self):
        self.invoke(2, "unverified", write=False)
        self.check.pop("actual")
        self.invoke(2, "unverified")
        self.check["status"] = self.data["status"] = "unverified"
        self.assertEqual(self.invoke(2, "unverified")["required"], 1)
        self.check["required"] = False
        self.assertIn("no required", self.invoke(2, "unverified")["reason"])

    def test_stale_and_missing_source(self):
        self.file.write_text("shut()")
        self.assertIn("stale", self.invoke(2, "unverified")["reason"])
        self.file.unlink()
        self.invoke(2, "unverified")

    def test_unsafe_paths(self):
        outside = self.directory / "outside"
        outside.write_bytes(self.file.read_bytes())
        (self.root / "link").symlink_to(outside)
        for name in ("../outside", str(self.file), "link"):
            with self.subTest(path=name):
                self.input["path"] = name
                self.invoke(2, "unverified")

    def test_malformed_receipt(self):
        for patch in (dict(schema="unknown"), dict(checks=[]), dict(inputs=[]),
                      dict(checks=[dict(self.check, required="true")]),
                      dict(checks=[dict(self.check, source="")]),
                      dict(checks=[dict(self.check, expected=True, actual=1)]),
                      dict(checks=[dict(self.check, status="unknown")])):
            with self.subTest(patch=patch):
                original = self.data
                self.data = {**original, **patch}
                self.invoke(2, "unverified")
                self.data = original

    def test_without_extension(self):
        standalone = self.directory / SCRIPT.name
        shutil.copyfile(SCRIPT, standalone)
        self.invoke(0, "skipped", selected=False, script=standalone)
        self.invoke(2, "unverified", script=standalone)
        goal = self.directory / "goal.md"
        goal.write_text("No UI criteria")
        for cmd in ("classify", "rerun"):
            proc = subprocess.run([sys.executable, "-B", str(standalone), cmd, "--goal", str(goal),
                                   "--json"], cwd=self.directory, capture_output=True, text=True)
            self.assertEqual(proc.returncode, 0, proc.stderr)


if __name__ == "__main__":
    unittest.main()
