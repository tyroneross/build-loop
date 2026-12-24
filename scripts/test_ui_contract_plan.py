# SPDX-FileCopyrightText: 2026 Tyrone Ross, Jr
# SPDX-License-Identifier: Apache-2.0
"""Exercise the opt-in UI contract gate through the plan verifier CLI."""
import hashlib
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


class UIContractPlanTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.plan = Path(directory.name) / "plan.md"
        self.contract = self.plan.with_name("contract.json")
        self.contract.write_text(json.dumps({
            "schema": "rosslabs.ui-contract.v1", "goal": "Save changes", "target": "web",
            "inputs": ["app.tsx"],
            "checks": [{"subject": "button", "kind": "text", "source": "brief",
                        "required": True, "expected": "Save"}],
        }))
        self.digest = hashlib.sha256(self.contract.read_bytes()).hexdigest()
        self.args = ["--ui-contract", str(self.contract), "--ui-contract-sha256", self.digest]

    def verify(self, text, *args, blocked=False):
        self.plan.write_text("# Plan\n" + text + "\n")
        result = subprocess.run(
            [sys.executable, str(Path(__file__).with_name("plan_verify.py")), str(self.plan), "--json", *args],
            capture_output=True, text=True, timeout=30,
        )
        self.assertEqual(result.returncode, int(blocked), result.stderr + result.stdout)
        findings = json.loads(result.stdout)["findings"]
        self.assertEqual([f["severity"] for f in findings if f["rule_id"] == "ui-contract"],
                         ["BLOCKER"] if blocked else [], findings)

    def test_gate_is_optional_and_accepts_a_pinned_plan(self):
        self.verify("Save changes.")
        self.verify(f"UI contract SHA-256: {self.digest}", *self.args)

    def test_declared_contract_cannot_be_skipped_or_duplicated(self):
        line = f"UI contract SHA-256: {self.digest}"
        self.verify(line, blocked=True)
        self.verify(line + "\n" + line, *self.args, blocked=True)
        self.verify(f"```md\n{line}\n```")
        self.verify(f"<!-- {line} -->")
        for prefix in ("    ", "\t", "> "):
            self.verify(prefix + line, *self.args, blocked=True)
        self.verify(f"~~~\n{line}\n~~~", *self.args, blocked=True)

    def test_wrong_ui_target_blocks(self):
        self.verify(f"UI contract SHA-256: {self.digest}", *self.args,
                    "--ui-target", "ios", blocked=True)

    def test_arguments_must_be_paired(self):
        self.verify(self.digest, *self.args[:2], blocked=True)
        self.verify(self.digest, *self.args[2:], blocked=True)

    def test_rejects_missing_modified_or_invalid_contract(self):
        self.contract.write_text("{}")
        self.verify(self.digest, *self.args, blocked=True)
        digest = hashlib.sha256(self.contract.read_bytes()).hexdigest()
        self.verify(digest, *self.args[:-1], digest, blocked=True)
        self.contract.unlink()
        self.verify(self.digest, *self.args, blocked=True)

    def test_rejects_wrong_pin_even_when_plan_agrees(self):
        for wrong in ("0" * 64, "invalid"):
            self.verify("UI contract SHA-256: " + wrong, *self.args[:-1], wrong, blocked=True)

    def test_requires_exact_digest_outside_examples(self):
        for text in ("No pin", "0" * 64, "x" + self.digest, self.digest + "0",
                     f"<!-- {self.digest} -->", f"```md\n{self.digest}\n```",
                     f"~~~\n{self.digest}\n~~~", f"````\n```\n{self.digest}\n````"):
            with self.subTest(text=text):
                self.verify(text, *self.args, blocked=True)


if __name__ == "__main__":
    unittest.main()
