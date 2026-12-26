# SPDX-FileCopyrightText: 2026 Tyrone Ross, Jr
# SPDX-License-Identifier: Apache-2.0
"""Drive the public planning, probe and review commands with disposable tool doubles."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

CLI = Path(__file__).with_name("acceptance_probe.py")

DESIGNER = """
import json, sys
print(json.dumps({"goal":sys.argv[sys.argv.index("--goal")+1], "intent_unresolved":[]}))
"""

RESOLVER = """
import hashlib, json, sys
from pathlib import Path
_, _, root, mapping, brief, *measurement = sys.argv
sha = lambda path: hashlib.sha256(Path(path).read_bytes()).hexdigest()
m = json.loads(Path(mapping).read_text())
record = dict(entries=[], dictionary_sha256="d"*64, mapping_sha256=sha(mapping), brief_sha256=sha(brief))
row = dict(subject="panel", kind="key.escape", expected="closed", required=True, source="request")
plan = dict(schema="rosslabs.ui-contract.v1", goal=json.loads(Path(brief).read_text())["goal"],
            target="web", mapping="design/token-mapping.json", inputs=["design/token-mapping.json"],
            checks=[row], **{k:v for k,v in record.items() if k!="entries"})
probe = dict(identity=sha(mapping), platform=m.get("platform","web"))
data = dict(probe=probe, dependency_record=record)
if measurement:
    row.update(status="match", actual="closed")
    print(json.dumps(dict(data, checks=[row], status="match")))
else:
    print(json.dumps(dict(data, issue="measurement_required", contract=plan)))
    sys.exit(2)
"""


class Host(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name)
        self.root = self.base / "app"
        self.mapping = self.root / "design/token-mapping.json"
        self.mapping.parent.mkdir(parents=True)
        self.mapping.write_text("{}")
        self.lsp = self.base / "lsp"
        self.lsp.write_text("#!/usr/bin/env python3\n" + RESOLVER)
        self.lsp.chmod(0o700)
        designer = self.base / "designer.py"
        designer.write_text(DESIGNER)
        self.options = ["--designer", designer, "--goal", "Dismiss with Escape", "--audience", "Users"]

    def cli(self, cmd, out, *args, code=0):
        proc = subprocess.run([sys.executable, "-B", CLI.resolve(), cmd, "--workdir", self.root,
                               "--lsp", self.lsp, "--out", self.base / out, *args],
                              text=True, capture_output=True, timeout=10)
        self.assertEqual(proc.returncode, code, proc.stdout + proc.stderr)
        return json.loads(proc.stdout)

    def plan(self):
        pin = self.cli("ui-plan", "plan", *self.options)["contract_sha256"]
        obs = self.base / "obs.json"
        obs.write_text(json.dumps(dict(contract_sha256=pin)))
        self.pinned = ["--run", self.base / "plan", "--contract-sha256", pin]
        return obs

    def test_private_run_and_pinned_review(self):
        obs = self.plan()
        self.cli("ui-plan", "plan", *self.options, code=2)
        self.assertEqual(self.cli("ui-probe", "probe", *self.pinned)["verdict"], "ready")
        result = self.cli("ui-review", "review", *self.pinned, "--measurement", obs)
        self.assertEqual(result["verdict"], "match")
        self.assertTrue((self.base / "review/evidence.json").is_file())
        obs.write_text('{"contract_sha256":"other"}')
        for name, value in [("empty", ""), ("wrong", obs)]:
            blocked = self.cli("ui-review", name, *self.pinned, "--measurement", value, code=2)
            self.assertEqual(blocked["coverage"]["unverified"], 1)
        self.mapping.write_text("{ }")
        self.cli("ui-probe", "changed", *self.pinned, code=2)

    def test_unavailable_tools_and_unsafe_paths(self):
        self.cli("ui-plan", "app/results", *self.options, code=2)
        self.cli("ui-plan", "offline", *self.options, "--lsp", self.base / "absent", code=2)
        self.cli("ui-plan", "unsafe", *self.options, "--mapping", "../file.json", code=2)
        self.mapping.write_text('{"contract":"../other"}')
        self.cli("ui-plan", "escape", *self.options, code=2)

    def test_native_cannot_claim_runtime(self):
        self.mapping.write_text('{"platform":"native"}')
        obs = self.plan()
        result = self.cli("ui-review", "native", *self.pinned, "--measurement", obs, code=2)
        self.assertIn("native runtime", result["reason"])

    def test_changed_brief(self):
        self.plan()
        (self.base / "plan/brief.json").write_text('{"goal":"other"}')
        self.cli("ui-probe", "mutated", *self.pinned, code=2)


if __name__ == "__main__":
    unittest.main()
