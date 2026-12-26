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
                         status="match", checks=[self.check], inputs=[self.input],
                         identity="1" * 64, target="web")
        self.contract = self.directory / "contract.json"
        self.expected = dict(schema="rosslabs.ui-contract.v1", goal=self.data["goal"], target="web",
                             inputs=["panel.js"], checks=[dict(self.check)])
        self.pin()

    def pin(self):
        self.contract.write_text(json.dumps(self.expected))
        self.pin_sha = hashlib.sha256(self.contract.read_bytes()).hexdigest()
        self.data["contract_sha256"] = self.pin_sha

    def invoke(self, exit_code, verdict, *, write=True, selected=True, pinned=True, script=SCRIPT):
        if write:
            self.receipt.write_text(json.dumps(self.data))
        cmd = [sys.executable, "-B", str(script), "ui-intent", "--workdir", str(self.root), "--json"]
        if selected:
            cmd.extend(["--evidence", str(self.receipt)])
        if pinned:
            cmd.extend(["--contract", str(self.contract), "--contract-sha256", self.pin_sha,
                        "--probe-identity", "1" * 64])
        proc = subprocess.run(cmd, cwd=self.directory, capture_output=True, text=True, timeout=5)
        self.assertEqual(proc.returncode, exit_code, proc.stdout + proc.stderr)
        result = json.loads(proc.stdout)
        self.assertEqual(result["verdict"], verdict, result)
        return result

    def test_match_and_optional_gap(self):
        self.data["checks"].append(dict(kind="motion", subject="search.panel", required=False,
                                        source="designer", expected="none", status="unverified"))
        self.expected["checks"].append(dict(self.data["checks"][-1]))
        self.pin()
        row = self.invoke(0, "match")
        self.assertEqual(row["required"], 1)
        self.assertEqual(len(row["checks"]), 2)
        self.assertEqual(row["coverage"], {"match": 1, "drift": 0, "unverified": 1})

    def test_required_omission_and_recomputed_summary(self):
        focus = dict(kind="focus.initial", subject="search.panel", required=True,
                     source="component", expected="#input")
        self.expected["checks"].append(focus)
        self.pin()
        self.data["checks"].append(dict(focus, actual="#close", status="drift"))
        self.data["status"] = "drift"
        self.assertEqual(self.invoke(1, "drift")["required"], 2)
        self.data["checks"].pop()
        for summary in ("drift", "match", "unverified"):
            self.data["status"] = summary
            result = self.invoke(2, "unverified")
            self.assertEqual(result["required"], 2)
            self.assertEqual(result["coverage"]["unverified"], 1)
            self.assertEqual(result["checks"][1]["kind"], "focus.initial")
        self.data["checks"].append(dict(focus, actual="#input", status="match"))
        self.data["status"] = "match"
        self.assertEqual(self.invoke(0, "match")["coverage"]["match"], 2)

    def test_authority_and_context(self):
        for change in (dict(required=False), dict(subject="other"), dict(kind="other"),
                       dict(source="designer"), dict(expected="X", actual="X"),
                       dict(theme="dark"), dict(id="other"), dict(role="other")):
            with self.subTest(change=change):
                self.data["checks"] = [dict(self.check, **change)]
                self.invoke(2, "unverified")

    def test_no_fallback_or_replay(self):
        self.invoke(2, "unverified", pinned=False)
        self.assertEqual(self.invoke(2, "unverified", selected=False)["required"], 1)
        for key in ("target", "goal", "contract_sha256", "identity"):
            old = self.data[key]
            self.data[key] = "2" * 64
            self.invoke(2, "unverified")
            self.data[key] = old
        self.contract.write_text(self.contract.read_text() + " ")
        self.invoke(2, "unverified")

    def test_typed_context_and_probe_are_immutable(self):
        self.expected["checks"][0].update(context={"reduced": True}, evidence="active element")
        self.pin()
        self.check.update(context={"reduced": True}, evidence="active element")
        self.invoke(0, "match")
        self.check["context"]["reduced"] = 1
        self.invoke(2, "unverified")
        self.check.update(context={"reduced": True}, evidence="unrelated")
        self.invoke(2, "unverified")
        self.check["evidence"] = "active element"
        self.data["build"] = "unrelated"
        self.invoke(2, "unverified")

    def test_explicit_id_unique_per_context(self):
        self.expected["checks"][0]["id"] = "open"
        other = dict(self.expected["checks"][0], kind="focus.initial")
        self.expected["checks"].append(other)
        self.pin()
        self.assertIn("duplicate check ID", self.invoke(2, "unverified")["reason"])

    def test_bad_evidence_retains_all_planned_checks(self):
        del self.data["checks"]
        result = self.invoke(2, "unverified")
        self.assertEqual(result["required"], 1)
        self.assertEqual(result["checks"][0]["status"], "unverified")

    def test_mapping_and_brief_digests_cannot_contradict_inputs(self):
        for data in (self.data, self.expected):
            data.update(brief_sha256="b" * 64, mapping_sha256="a" * 64)
        self.expected.update(mapping="panel.js")
        self.pin()
        self.invoke(2, "unverified")
        self.expected["mapping_sha256"] = self.data["mapping_sha256"] = self.input["sha256"]
        self.pin()
        self.invoke(0, "match")
        self.data.pop("brief_sha256")
        self.invoke(2, "unverified")

    def test_input_coverage(self):
        self.data["inputs"].append(dict(self.input))
        self.invoke(2, "unverified")
        self.data["inputs"].pop()
        self.expected["inputs"].append("tokens.json")
        self.pin()
        self.invoke(2, "unverified")

    def test_advisory_omission_is_visible(self):
        self.expected["checks"].append(dict(kind="key.escape", subject="search.panel",
                                            required=False, source="designer", expected="closed"))
        self.pin()
        result = self.invoke(0, "match")
        self.assertEqual(result["coverage"]["unverified"], 1)
        self.assertEqual(result["required"], 1)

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
        self.invoke(2, "unverified")
        self.expected["checks"][0]["required"] = False
        self.pin()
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
                self.expected["inputs"] = [name]
                self.pin()
                self.assertIn("unsafe", self.invoke(2, "unverified")["reason"])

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
        self.invoke(0, "skipped", selected=False, pinned=False, script=standalone)
        self.invoke(2, "unverified", script=standalone)
        goal = self.directory / "goal.md"
        goal.write_text("No UI criteria")
        for cmd in ("classify", "rerun"):
            proc = subprocess.run([sys.executable, "-B", str(standalone), cmd, "--goal", str(goal),
                                   "--json"], cwd=self.directory, capture_output=True, text=True)
            self.assertEqual(proc.returncode, 0, proc.stderr)


if __name__ == "__main__":
    unittest.main()
