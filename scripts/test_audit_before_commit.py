# SPDX-FileCopyrightText: 2025-2026 Tyrone Ross, Jr <46267523+tyroneross@users.noreply.github.com>
# SPDX-License-Identifier: Apache-2.0
"""Tests for scripts/audit_before_commit — the temporal-membership guard on the hook-path
judge-decision write (RCA 2026-07-11 site 3).

_record_runs_judge_entry must NOT attach a commit's audit packet to a stale runs[-1] whose
window doesn't contain the trigger time — it opens a fresh hook-run entry instead — while
still appending to runs[-1] on the normal same-day path.
"""
from __future__ import annotations

import datetime as _dt
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import audit_before_commit as abc  # noqa: E402


def _now_iso() -> str:
    return _dt.datetime.now(_dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ")


class IntegrityExitTests(unittest.TestCase):
    def test_real_staged_secret_stays_blocked_with_malformed_advisory_state(self):
        shapes = [{"runs": "x"}, {"runs": ["x"]},
                  {"runs": [{"date": _now_iso(), "judge_decisions": ["x"]}]},
                  {"runs": [{"date": _now_iso(), "judge_decisions": [
                      {"target": "staged", "status": "deterministic_block", "ts": 5}]}]}]
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            subprocess.run(["git", "init", str(root)], capture_output=True, check=True)
            (root / "config").mkdir()
            (root / "config/id_rsa").write_text("-----BEGIN RSA PRIVATE KEY-----\nfixture only\n")
            subprocess.run(["git", "-C", str(root), "add", "config/id_rsa"], check=True)
            state = root / ".build-loop/state.json"
            state.parent.mkdir()
            for shape in shapes:
                with self.subTest(shape=shape):
                    state.write_text(json.dumps(shape))
                    result = subprocess.run([sys.executable, str(HERE / "audit_before_commit.py")],
                                            cwd=root, input="", capture_output=True, text=True)
                    self.assertEqual(result.returncode, 2, result.stderr[-1500:])
                    self.assertIn("DETERMINISTIC BLOCK", result.stderr)


class IntegrityAdvisoryFailureTests(unittest.TestCase):
    def test_settled_block_survives_arbitrary_advisory_exception(self):
        from unittest.mock import patch
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            with patch.object(abc, '_staged_files', return_value=['config/id_rsa']), \
                 patch.object(abc, '_staged_diff', return_value='-----BEGIN RSA PRIVATE KEY-----'), \
                 patch.object(abc, '_staged_stat', return_value=''), \
                 patch.object(abc, '_memory_receipt', side_effect=RuntimeError('broken advisory')):
                self.assertEqual(abc._emit_packet(root), 2)

    def test_malformed_risk_state_is_unreviewed(self):
        from unittest.mock import patch
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            state = root / '.build-loop/state.json'
            state.parent.mkdir()
            for shape in [[], {'runs':'x'}, {'runs':['x']}, {'runs':[{'judge_decisions':['x']}]},
                          {'runs':[{'judge_decisions':[{'judge_id':'independent-auditor-hook','verdict':[]}]}]}]:
                state.write_text(json.dumps(shape))
                with patch.object(abc, 'staged_diff_hash', return_value='fixture-hash'):
                    self.assertFalse(abc._has_matching_risk_verdict(root, ['schema.sql']))


class RecentTrajectoryShapeTests(unittest.TestCase):
    def test_malformed_advisory_rows_never_drop_the_audit_packet(self):
        now = _now_iso()
        cases = [None, {"runs": "invalid"}, {"runs": ["invalid"]},
                 {"runs": [{"date": now, "goal": ["unexpected"],
                            "judge_decisions": ["invalid", {"brief": {"bad": True}}]}]},
                 {"runs": [{"date": now, "goal": "valid", "judge_decisions": "invalid"}]},
                 {"runs": [{"date": "2026-10-19T20:00:00", "goal": "unknown timezone"}]},
                 {"runs": [{"date": {"invalid": True}, "goal": "unknown date"}]}]
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            state = root / ".build-loop/state.json"
            state.parent.mkdir()
            for shape in cases:
                with self.subTest(shape=shape):
                    original = json.dumps(shape)
                    state.write_text(original)
                    self.assertIsInstance(abc._recent_trajectory(root), str)
                    self.assertEqual(state.read_text(), original)

    def test_status_phases_and_legacy_chunks_render_without_mutating_state(self):
        cases = [
            ({"phases": {"assess": "complete", "execute": "complete"}}, 0),
            ({"phases": {"execute": {"chunks": ["one", "two"]}}}, 2),
            ({"chunks": ["top"], "phases": {"execute": "complete"}}, 1),
            ({}, 0),
            ({"phases": None}, 0),
            ({"phases": "complete"}, 0),
            ({"phases": {"execute": {"chunks": "status text"}}}, 0),
        ]
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            state = root / ".build-loop/state.json"
            state.parent.mkdir()
            for shape, expected in cases:
                with self.subTest(shape=shape):
                    original = json.dumps({"runs": [{"date": _now_iso(), "goal": "actual run shape", **shape}]})
                    state.write_text(original)
                    rendered = abc._recent_trajectory(root)
                    self.assertIn(f"- chunks: {expected}", rendered)
                    self.assertIn("actual run shape", rendered)
                    self.assertEqual(state.read_text(), original)


class RecordRunsJudgeEntryMembershipTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        (self.root / ".build-loop").mkdir(parents=True)

    def _write_state(self, runs: list) -> None:
        (self.root / ".build-loop" / "state.json").write_text(
            json.dumps({"runs": runs}), encoding="utf-8"
        )

    def _read_runs(self) -> list:
        return json.loads(
            (self.root / ".build-loop" / "state.json").read_text(encoding="utf-8")
        )["runs"]

    def test_stale_last_run_gets_fresh_hook_entry(self) -> None:
        """A month-stale runs[-1] must NOT absorb today's packet — a fresh hook_ run opens."""
        self._write_state([
            {"run_id": "old", "date": "2026-06-01T00:00:00Z", "judge_decisions": []},
        ])
        abc._record_runs_judge_entry(self.root, "abc1234", "packet_emitted", "2 files staged")
        runs = self._read_runs()
        self.assertEqual(len(runs), 2, runs)
        self.assertEqual(runs[0]["run_id"], "old")
        self.assertEqual(runs[0]["judge_decisions"], [], "stale run must stay untouched")
        self.assertTrue(runs[-1]["run_id"].startswith("hook_"), runs[-1])
        targets = [d.get("target") for d in runs[-1]["judge_decisions"]]
        self.assertIn("abc1234", targets)

    def test_in_window_last_run_receives_packet(self) -> None:
        """A same-day runs[-1] is the correct owner — no fresh run, packet appends there."""
        self._write_state([
            {"run_id": "current", "date": _now_iso(), "judge_decisions": []},
        ])
        abc._record_runs_judge_entry(self.root, "def5678", "packet_emitted", "1 file staged")
        runs = self._read_runs()
        self.assertEqual(len(runs), 1, "same-day run must not spawn a fresh hook run")
        self.assertEqual(runs[0]["run_id"], "current")
        targets = [d.get("target") for d in runs[0]["judge_decisions"]]
        self.assertIn("def5678", targets)

    def test_no_runs_creates_hook_entry(self) -> None:
        """Preserved behavior: empty runs[] → one fresh hook run with the packet."""
        self._write_state([])
        abc._record_runs_judge_entry(self.root, "aaa0000", "packet_emitted", "x")
        runs = self._read_runs()
        self.assertEqual(len(runs), 1)
        self.assertTrue(runs[0]["run_id"].startswith("hook_"))

    def test_hook_stub_is_marked_not_scored(self) -> None:
        """A hook-only stub records a commit, not a verdict: kind marker, unknown outcome, ISO date."""
        self._write_state([])
        abc._record_runs_judge_entry(self.root, "aaa0000", "packet_emitted", "x")
        stub = self._read_runs()[0]
        self.assertEqual(stub["kind"], "hook-only")
        self.assertEqual(stub["outcome"], "unknown")
        self.assertEqual(stub["goal"], "(hook-only commit; no orchestrator run)")
        self.assertRegex(stub["date"], r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")

    def test_missing_state_is_noop(self) -> None:
        """Fail-soft: no state.json → returns without raising, writes nothing."""
        empty = Path(self._tmp.name) / "nostate"
        empty.mkdir()
        abc._record_runs_judge_entry(empty, "zzz", "packet_emitted", "x")  # must not raise
        self.assertFalse((empty / ".build-loop" / "state.json").exists())


# ---------------------------------------------------------------------------
# Risk classification (learn/risk-gated-commit-audit) — pure unit tests.
#
# _classify_risk(files, diff_body) is deliberately pure w.r.t. its two
# arguments (it does not re-shell out to git for the synthetic diff under
# test), so these run without a real git repo.


class ClassifyRiskTests(unittest.TestCase):
    def test_persisted_data_write_is_high(self) -> None:
        files = ["app/models/user.py"]
        diff = (
            "diff --git a/app/models/user.py b/app/models/user.py\n"
            "new file mode 100644\n"
            "index 0000000..1111111\n"
            "--- /dev/null\n"
            "+++ b/app/models/user.py\n"
            "@@ -0,0 +1,2 @@\n"
            "+class User(models.Model):\n"
            "+    name = models.CharField(max_length=100)\n"
        )
        risk = abc._classify_risk(files, diff)
        self.assertEqual(risk["level"], "high")
        self.assertTrue(any("persisted-data" in r for r in risk["reasons"]), risk["reasons"])
        self.assertIn("app/models/user.py", risk["risky_files"])

    def test_docs_only_diff_is_low(self) -> None:
        files = ["docs/readme.md"]
        diff = (
            "diff --git a/docs/readme.md b/docs/readme.md\n"
            "index 1111111..2222222 100644\n"
            "--- a/docs/readme.md\n"
            "+++ b/docs/readme.md\n"
            "@@ -1 +1,2 @@\n"
            " # Title\n"
            "+Some prose about the project.\n"
        )
        risk = abc._classify_risk(files, diff)
        self.assertEqual(risk["level"], "low")
        self.assertEqual(risk["reasons"], [])
        self.assertEqual(risk["risky_files"], [])

    def test_many_files_diff_is_high(self) -> None:
        files = [f"scripts/file_{i}.py" for i in range(10)]
        risk = abc._classify_risk(files, "")
        self.assertEqual(risk["level"], "high")
        self.assertTrue(any("large changeset" in r for r in risk["reasons"]), risk["reasons"])
        self.assertTrue(risk["risky_files"], "file-count-only high must still cite files")

    def test_new_ui_presentation_surface_is_high(self) -> None:
        files = ["ios/Views/NewFeatureSheet.swift"]
        diff = (
            "diff --git a/ios/Views/NewFeatureSheet.swift b/ios/Views/NewFeatureSheet.swift\n"
            "new file mode 100644\n"
            "index 0000000..3333333\n"
            "--- /dev/null\n"
            "+++ b/ios/Views/NewFeatureSheet.swift\n"
            "@@ -0,0 +1,3 @@\n"
            "+struct NewFeatureSheet: View {\n"
            '+    var body: some View { Text("hi") }\n'
            "+}\n"
        )
        risk = abc._classify_risk(files, diff)
        self.assertEqual(risk["level"], "high")
        self.assertTrue(any("UI presentation surface" in r for r in risk["reasons"]), risk["reasons"])
        self.assertIn("ios/Views/NewFeatureSheet.swift", risk["risky_files"])

    def test_module_boundary_crossing_is_high(self) -> None:
        files = ["ios/App/Feature.swift", "web/src/component.tsx", "docs/notes.md"]
        risk = abc._classify_risk(files, "")
        self.assertEqual(risk["level"], "high")
        self.assertTrue(any("crosses module boundary" in r for r in risk["reasons"]), risk["reasons"])

    def test_auth_keyword_diff_reuses_infer_risk_surface_as_medium(self) -> None:
        """A diff with no high-risk signal but a constitution-keyword hit (e.g. auth)
        classifies as medium, by calling infer_risk_surface.evaluate() directly —
        not by re-deriving keyword risk logic in this module."""
        files = ["scripts/auth_check.py"]
        diff = (
            "diff --git a/scripts/auth_check.py b/scripts/auth_check.py\n"
            "index 1111111..2222222 100644\n"
            "--- a/scripts/auth_check.py\n"
            "+++ b/scripts/auth_check.py\n"
            "@@ -1 +1,2 @@\n"
            " def check():\n"
            "+    auth = validate_session(token)\n"
        )
        risk = abc._classify_risk(files, diff)
        self.assertEqual(risk["level"], "medium")
        self.assertTrue(risk["reasons"])
        self.assertEqual(risk["risky_files"], [])

    def test_nextjs_app_router_page_is_high(self) -> None:
        """Lowercase `page.tsx` (Next.js app-router convention) is a new-UI-surface signal."""
        files = ["app/dashboard/page.tsx"]
        diff = (
            "diff --git a/app/dashboard/page.tsx b/app/dashboard/page.tsx\n"
            "new file mode 100644\n"
            "index 0000000..4444444\n"
            "--- /dev/null\n"
            "+++ b/app/dashboard/page.tsx\n"
            "@@ -0,0 +1,3 @@\n"
            "+export default function Dashboard() {\n"
            "+  return <div>hi</div>;\n"
            "+}\n"
        )
        risk = abc._classify_risk(files, diff)
        self.assertEqual(risk["level"], "high")
        self.assertTrue(any("UI presentation surface" in r for r in risk["reasons"]), risk["reasons"])
        self.assertIn("app/dashboard/page.tsx", risk["risky_files"])

    def test_nextjs_app_router_route_is_high(self) -> None:
        """Lowercase `route.ts` (Next.js app-router route handler) is a new-UI-surface signal."""
        files = ["app/api/widgets/route.ts"]
        diff = (
            "diff --git a/app/api/widgets/route.ts b/app/api/widgets/route.ts\n"
            "new file mode 100644\n"
            "index 0000000..5555555\n"
            "--- /dev/null\n"
            "+++ b/app/api/widgets/route.ts\n"
            "@@ -0,0 +1,3 @@\n"
            "+export async function GET() {\n"
            "+  return Response.json({});\n"
            "+}\n"
        )
        risk = abc._classify_risk(files, diff)
        self.assertEqual(risk["level"], "high")
        self.assertTrue(any("UI presentation surface" in r for r in risk["reasons"]), risk["reasons"])
        self.assertIn("app/api/widgets/route.ts", risk["risky_files"])

    def test_sqlalchemy_model_is_high(self) -> None:
        files = ["app/orm/user.py"]
        diff = (
            "diff --git a/app/orm/user.py b/app/orm/user.py\n"
            "index 1111111..2222222 100644\n"
            "--- a/app/orm/user.py\n"
            "+++ b/app/orm/user.py\n"
            "@@ -1 +1,3 @@\n"
            " # existing\n"
            "+Base = declarative_base()\n"
            "+class User(Base):\n"
            "+    id = Column(Integer, primary_key=True)\n"
        )
        risk = abc._classify_risk(files, diff)
        self.assertEqual(risk["level"], "high")
        self.assertTrue(any("persisted-data" in r for r in risk["reasons"]), risk["reasons"])

    def test_drizzle_table_is_high(self) -> None:
        files = ["src/db/widgets.ts"]
        diff = (
            "diff --git a/src/db/widgets.ts b/src/db/widgets.ts\n"
            "index 1111111..2222222 100644\n"
            "--- a/src/db/widgets.ts\n"
            "+++ b/src/db/widgets.ts\n"
            "@@ -1 +1,2 @@\n"
            " // existing\n"
            "+export const widgets = pgTable('widgets', { id: serial('id') });\n"
        )
        risk = abc._classify_risk(files, diff)
        self.assertEqual(risk["level"], "high")
        self.assertTrue(any("persisted-data" in r for r in risk["reasons"]), risk["reasons"])

    def test_mongoose_schema_is_high(self) -> None:
        files = ["server/models/widget.js"]
        diff = (
            "diff --git a/server/models/widget.js b/server/models/widget.js\n"
            "index 1111111..2222222 100644\n"
            "--- a/server/models/widget.js\n"
            "+++ b/server/models/widget.js\n"
            "@@ -1 +1,2 @@\n"
            " // existing\n"
            "+const widgetSchema = new Schema({ name: String });\n"
        )
        risk = abc._classify_risk(files, diff)
        self.assertEqual(risk["level"], "high")
        self.assertTrue(any("persisted-data" in r for r in risk["reasons"]), risk["reasons"])

    def test_localstorage_write_is_high(self) -> None:
        files = ["web/src/session.ts"]
        diff = (
            "diff --git a/web/src/session.ts b/web/src/session.ts\n"
            "index 1111111..2222222 100644\n"
            "--- a/web/src/session.ts\n"
            "+++ b/web/src/session.ts\n"
            "@@ -1 +1,2 @@\n"
            " // existing\n"
            "+localStorage.setItem('token', token);\n"
        )
        risk = abc._classify_risk(files, diff)
        self.assertEqual(risk["level"], "high")
        self.assertTrue(any("persisted-data" in r for r in risk["reasons"]), risk["reasons"])

    def test_userdefaults_write_is_high(self) -> None:
        files = ["ios/App/SessionStore.swift"]
        diff = (
            "diff --git a/ios/App/SessionStore.swift b/ios/App/SessionStore.swift\n"
            "index 1111111..2222222 100644\n"
            "--- a/ios/App/SessionStore.swift\n"
            "+++ b/ios/App/SessionStore.swift\n"
            "@@ -1 +1,2 @@\n"
            " // existing\n"
            "+UserDefaults.standard.set(token, forKey: \"token\")\n"
        )
        risk = abc._classify_risk(files, diff)
        self.assertEqual(risk["level"], "high")
        self.assertTrue(any("persisted-data" in r for r in risk["reasons"]), risk["reasons"])

    def test_docs_only_diff_stays_low_with_broadened_patterns(self) -> None:
        """Broadening the classifier must not over-classify plain markdown/comments into high."""
        files = ["docs/architecture.md"]
        diff = (
            "diff --git a/docs/architecture.md b/docs/architecture.md\n"
            "index 1111111..2222222 100644\n"
            "--- a/docs/architecture.md\n"
            "+++ b/docs/architecture.md\n"
            "@@ -1 +1,3 @@\n"
            " # Architecture\n"
            "+We use a database and a schema, plus a page in the app for settings.\n"
            "+See the route users take through the UI.\n"
        )
        risk = abc._classify_risk(files, diff)
        self.assertEqual(risk["level"], "low", risk["reasons"])
        self.assertEqual(risk["reasons"], [])
        self.assertEqual(risk["risky_files"], [])

    def test_medium_reasons_come_from_infer_risk_surface_directly(self) -> None:
        """Cross-check: _classify_risk's medium-tier output matches calling
        infer_risk_surface.evaluate() directly on the same inputs — proving reuse,
        not reimplementation."""
        import infer_risk_surface as irs

        files = ["scripts/auth_check.py"]
        diff = "+    auth = validate_session(token)\n"
        direct = irs.evaluate(diff, files, set())
        risk = abc._classify_risk(files, diff)
        self.assertEqual(risk["level"], "medium")
        for rule_id in direct["matched_rules"]:
            self.assertTrue(
                any(rule_id in r for r in risk["reasons"]),
                f"expected {rule_id} surfaced in {risk['reasons']}",
            )


# ---------------------------------------------------------------------------
# Escalated packet + opt-in hard block + regression — CLI integration tests.
#
# These drive the real script as a subprocess against a real temp git repo,
# so packet text and exit codes are exercised end-to-end exactly as the
# PreToolUse hook invokes it.

SCRIPT = HERE / "audit_before_commit.py"


class _GitRepoCase(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.repo = Path(self._tmp.name)
        self._git(["init", "-q"])
        self._git(["config", "user.email", "test@example.com"])
        self._git(["config", "user.name", "Test"])
        (self.repo / "README.md").write_text("init\n", encoding="utf-8")
        self._git(["add", "README.md"])
        self._git(["commit", "-q", "-m", "init"])

    def _git(self, args: list[str]) -> None:
        subprocess.run(["git"] + args, cwd=self.repo, check=True, capture_output=True, text=True)

    def _write_and_stage(self, rel_path: str, content: str) -> None:
        path = self.repo / rel_path
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
        self._git(["add", rel_path])

    def _run_hook(self, extra_env: dict | None = None):
        env = dict(os.environ)
        env.pop("BUILDLOOP_AUDIT_BYPASS", None)
        env.pop("BUILDLOOP_ENFORCE_RISK_AUDIT", None)
        if extra_env:
            env.update(extra_env)
        return subprocess.run(
            [sys.executable, str(SCRIPT)],
            cwd=self.repo,
            env=env,
            input="",
            capture_output=True,
            text=True,
            timeout=30,
        )


class EnvTemplateCarveOutTests(_GitRepoCase):
    """`.env.example` is meant to be committed; `.env.local` is not.

    Regression, 2026-07-28 (atomize-ai): the secret-filename pattern matched
    `.env.example`, and its placeholder values (`your-service-role-key`,
    `sk-...`) satisfy SECRET_CONTENT_PATTERN, so the auditor hard-blocked every
    commit touching the one env file a repo is SUPPOSED to track. The blocked
    commit's diff actually REMOVED a published default secret.
    """

    # A placeholder body that trips SECRET_CONTENT_PATTERN.
    BODY = 'OPENAI_API_KEY="sk-your-key-here"\nADMIN_SECRET="your-admin-secret"\n'

    def _blocked(self, rel_path: str) -> bool:
        self._write_and_stage(rel_path, self.BODY)
        return self._run_hook().returncode == 2

    def test_templates_are_committable(self) -> None:
        for name in (".env.example", ".env.sample", ".env.template", ".env.dist"):
            with self.subTest(name=name):
                self.assertFalse(self._blocked(name), f"{name} must not hard-block")

    def test_real_env_files_still_block(self) -> None:
        for name in (".env", ".env.local", ".env.production"):
            with self.subTest(name=name):
                self.assertTrue(self._blocked(name), f"{name} must still hard-block")


class BackgroundItemIdentityGateTests(_GitRepoCase):
    GENERIC = """<?xml version="1.0" encoding="UTF-8"?>
<plist version="1.0"><dict>
<key>Label</key><string>com.tyroneross.weekly-verify</string>
<key>ProgramArguments</key><array>
<string>/bin/bash</string><string>/tmp/weekly-verify.sh</string>
</array>
</dict></plist>
"""

    NAMED = """<?xml version="1.0" encoding="UTF-8"?>
<plist version="1.0"><dict>
<key>Label</key><string>com.tyroneross.weekly-verify</string>
<key>ProgramArguments</key><array>
<string>/Users/test/Library/Application Support/RossLabs/Background Item Identity/launchers/Weekly Verify</string>
<string>/bin/bash</string><string>/tmp/weekly-verify.sh</string>
</array>
</dict></plist>
"""

    def test_generic_launchagent_is_a_deterministic_block(self) -> None:
        self._write_and_stage("launchd/com.tyroneross.weekly-verify.plist", self.GENERIC)
        result = self._run_hook()
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertIn("C-IDENTITY/background_item_identity", result.stderr)
        self.assertIn("Weekly Verify", result.stderr)

    def test_purpose_named_launchagent_passes_identity_gate(self) -> None:
        self._write_and_stage("launchd/com.tyroneross.weekly-verify.plist", self.NAMED)
        result = self._run_hook()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotIn("background_item_identity", result.stderr)


class EscalatedPacketTests(_GitRepoCase):
    def test_high_risk_packet_is_mandatory_and_cites_files(self) -> None:
        self._write_and_stage(
            "ios/Views/NewFeatureSheet.swift",
            'struct NewFeatureSheet: View {\n    var body: some View { Text("hi") }\n}\n',
        )
        result = self._run_hook()
        self.assertEqual(result.returncode, 0, result.stderr)  # default: never blocks on risk alone
        self.assertIn("HIGH-RISK", result.stderr)
        self.assertIn("REQUIRED", result.stderr)
        self.assertIn("ios/Views/NewFeatureSheet.swift", result.stderr)

    def test_low_risk_packet_is_unchanged_advisory(self) -> None:
        self._write_and_stage("docs/notes.md", "Some prose about the project.\n")
        result = self._run_hook()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotIn("HIGH-RISK", result.stderr)
        self.assertNotIn("RISK GATE BLOCK", result.stderr)
        self.assertIn("yay (approve)", result.stderr)


class StaleIntentPacketTests(_GitRepoCase):
    """A packet must not offer a prior run's intent/goal as the judging basis.

    Regression, 2026-10-30: build-loop commit cb2f2938 (a security-scan fix) was
    packaged with an intent.md stamped for an unrelated September run and its
    goal.md about hook matcher groups; the packet said "stale" yet still pasted
    both as the north star.
    """

    UNRELATED = "Close the 13 audit findings on the owed-verification gate"

    def _seed(self, stamped: str, current: str) -> None:
        bl = self.repo / ".build-loop"
        bl.mkdir(exist_ok=True)
        (bl / "intent.md").write_text(
            f"<!-- intent_run_id: {stamped} -->\n# Intent\n\n{self.UNRELATED}.\n", encoding="utf-8"
        )
        (bl / "goal.md").write_text("# Goal\n\nOne matcher group per event.\n", encoding="utf-8")
        (bl / "state.json").write_text(
            '{"execution": {"run_id": "%s"}, "runs": []}' % current, encoding="utf-8"
        )
        self._write_and_stage("docs/notes.md", "prose\n")

    def test_stale_intent_and_goal_are_withheld(self) -> None:
        self._seed("bl-old", "bl-new")
        err = self._run_hook().stderr
        self.assertIn("verdict: **stale**", err)
        self.assertNotIn(self.UNRELATED, err)
        self.assertNotIn("One matcher group per event", err)
        self.assertIn("withheld", err)
        self.assertNotIn("Preflight: spec inputs missing", err)

    def test_fresh_intent_is_still_shown(self) -> None:
        self._seed("bl-same", "bl-same")
        self.assertIn(self.UNRELATED, self._run_hook().stderr)


class OptInBlockTests(_GitRepoCase):
    def _stage_persisted_model(self) -> None:
        self._write_and_stage(
            "app/models/Widget.py",
            "class Widget(models.Model):\n    name = models.CharField(max_length=100)\n",
        )

    def test_flag_off_default_never_blocks_on_high_risk(self) -> None:
        self._stage_persisted_model()
        result = self._run_hook()  # no env, no config.json — default OFF
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotIn("RISK GATE BLOCK", result.stderr)

    def test_flag_on_high_risk_no_matching_verdict_blocks(self) -> None:
        self._stage_persisted_model()
        result = self._run_hook(extra_env={"BUILDLOOP_ENFORCE_RISK_AUDIT": "1"})
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertIn("RISK GATE BLOCK", result.stderr)
        self.assertIn("app/models/Widget.py", result.stderr)

    def test_flag_on_high_risk_with_matching_verdict_passes(self) -> None:
        """Hash-match passes: an approving verdict recorded with diff_hash equal to
        the CURRENT staged diff's hash satisfies the opt-in block."""
        self._stage_persisted_model()
        current_hash = abc.staged_diff_hash(cwd=self.repo)
        self.assertIsNotNone(current_hash)
        now = _dt.datetime.now(_dt.timezone.utc).isoformat(timespec="seconds")
        state_path = self.repo / ".build-loop" / "state.json"
        state_path.parent.mkdir(parents=True, exist_ok=True)
        state_path.write_text(
            json.dumps({
                "runs": [{
                    "run_id": "r1",
                    "judge_decisions": [{
                        "judge_id": "independent-auditor-hook",
                        "verdict": "yay",
                        "verdict_ts": now,
                        "risky_files": ["app/models/Widget.py"],
                        "diff_hash": current_hash,
                    }],
                }],
            }),
            encoding="utf-8",
        )
        result = self._run_hook(extra_env={"BUILDLOOP_ENFORCE_RISK_AUDIT": "1"})
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotIn("RISK GATE BLOCK", result.stderr)

    def test_flag_on_high_risk_hash_mismatch_stale_superset_blocks(self) -> None:
        """Closes the exact TODO scenario: an approving verdict recorded over a
        LARGER diff (files a, b, c) must NOT vouch for a later, different diff
        that only touches a subset (file a) of the same risky files — even
        though the old (recency + superset) check would have passed this."""
        self._write_and_stage(
            "app/models/A.py", "class A(models.Model):\n    name = models.CharField(max_length=10)\n"
        )
        self._write_and_stage(
            "app/models/B.py", "class B(models.Model):\n    name = models.CharField(max_length=10)\n"
        )
        self._write_and_stage(
            "app/models/C.py", "class C(models.Model):\n    name = models.CharField(max_length=10)\n"
        )
        stale_hash = abc.staged_diff_hash(cwd=self.repo)
        self.assertIsNotNone(stale_hash)
        now = _dt.datetime.now(_dt.timezone.utc).isoformat(timespec="seconds")
        state_path = self.repo / ".build-loop" / "state.json"
        state_path.parent.mkdir(parents=True, exist_ok=True)
        state_path.write_text(
            json.dumps({
                "runs": [{
                    "run_id": "r1",
                    "judge_decisions": [{
                        "judge_id": "independent-auditor-hook",
                        "verdict": "yay",
                        "verdict_ts": now,
                        "risky_files": ["app/models/A.py", "app/models/B.py", "app/models/C.py"],
                        "diff_hash": stale_hash,
                    }],
                }],
            }),
            encoding="utf-8",
        )
        # A LATER, DIFFERENT change: unstage B and C, leaving only A staged —
        # a subset of the previously-approved risky_files, but a different diff.
        self._git(["reset", "--", "app/models/B.py"])
        self._git(["reset", "--", "app/models/C.py"])
        (self.repo / "app/models/B.py").unlink()
        (self.repo / "app/models/C.py").unlink()
        result = self._run_hook(extra_env={"BUILDLOOP_ENFORCE_RISK_AUDIT": "1"})
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertIn("RISK GATE BLOCK", result.stderr)

    def test_flag_on_high_risk_content_drift_after_audit_blocks(self) -> None:
        """A verdict is recorded against the staged content, then the staged
        content changes before commit — the hash no longer matches, so the
        stale approval must not vouch for the new content."""
        self._stage_persisted_model()
        recorded_hash = abc.staged_diff_hash(cwd=self.repo)
        now = _dt.datetime.now(_dt.timezone.utc).isoformat(timespec="seconds")
        state_path = self.repo / ".build-loop" / "state.json"
        state_path.parent.mkdir(parents=True, exist_ok=True)
        state_path.write_text(
            json.dumps({
                "runs": [{
                    "run_id": "r1",
                    "judge_decisions": [{
                        "judge_id": "independent-auditor-hook",
                        "verdict": "yay",
                        "verdict_ts": now,
                        "risky_files": ["app/models/Widget.py"],
                        "diff_hash": recorded_hash,
                    }],
                }],
            }),
            encoding="utf-8",
        )
        # Content drift: edit the staged file after the verdict was recorded.
        self._write_and_stage(
            "app/models/Widget.py",
            "class Widget(models.Model):\n    name = models.CharField(max_length=999)\n    extra = models.IntegerField()\n",
        )
        result = self._run_hook(extra_env={"BUILDLOOP_ENFORCE_RISK_AUDIT": "1"})
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertIn("RISK GATE BLOCK", result.stderr)

    def test_flag_on_high_risk_matching_hash_older_than_recency_window_blocks(self) -> None:
        """A matching diff_hash older than RISK_VERDICT_RECENCY_MIN (30 min, tightened
        from 60) still blocks — the exact-hash match doesn't waive staleness."""
        self._stage_persisted_model()
        current_hash = abc.staged_diff_hash(cwd=self.repo)
        stale_ts = (
            _dt.datetime.now(_dt.timezone.utc) - _dt.timedelta(minutes=35)
        ).isoformat(timespec="seconds")
        state_path = self.repo / ".build-loop" / "state.json"
        state_path.parent.mkdir(parents=True, exist_ok=True)
        state_path.write_text(
            json.dumps({
                "runs": [{
                    "run_id": "r1",
                    "judge_decisions": [{
                        "judge_id": "independent-auditor-hook",
                        "verdict": "yay",
                        "verdict_ts": stale_ts,
                        "risky_files": ["app/models/Widget.py"],
                        "diff_hash": current_hash,
                    }],
                }],
            }),
            encoding="utf-8",
        )
        result = self._run_hook(extra_env={"BUILDLOOP_ENFORCE_RISK_AUDIT": "1"})
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertIn("RISK GATE BLOCK", result.stderr)

    def test_flag_on_high_risk_verdict_without_diff_hash_never_passes(self) -> None:
        """Fail-safe: a legacy/incomplete recorded entry with NO diff_hash at all
        must never be treated as a match, even with matching risky_files and a
        fresh timestamp — "unknown" is never a wildcard."""
        self._stage_persisted_model()
        now = _dt.datetime.now(_dt.timezone.utc).isoformat(timespec="seconds")
        state_path = self.repo / ".build-loop" / "state.json"
        state_path.parent.mkdir(parents=True, exist_ok=True)
        state_path.write_text(
            json.dumps({
                "runs": [{
                    "run_id": "r1",
                    "judge_decisions": [{
                        "judge_id": "independent-auditor-hook",
                        "verdict": "yay",
                        "verdict_ts": now,
                        "risky_files": ["app/models/Widget.py"],
                        # no diff_hash key at all
                    }],
                }],
            }),
            encoding="utf-8",
        )
        result = self._run_hook(extra_env={"BUILDLOOP_ENFORCE_RISK_AUDIT": "1"})
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertIn("RISK GATE BLOCK", result.stderr)

    def test_flag_on_high_risk_recorded_nay_still_blocks(self) -> None:
        """FIX #3: a recorded REJECTION verdict must NOT satisfy the opt-in block —
        only an explicit 'yay' approval may unblock a high-risk commit."""
        self._stage_persisted_model()
        now = _dt.datetime.now(_dt.timezone.utc).isoformat(timespec="seconds")
        state_path = self.repo / ".build-loop" / "state.json"
        state_path.parent.mkdir(parents=True, exist_ok=True)
        state_path.write_text(
            json.dumps({
                "runs": [{
                    "run_id": "r1",
                    "judge_decisions": [{
                        "judge_id": "independent-auditor-hook",
                        "verdict": "nay",
                        "verdict_ts": now,
                        "risky_files": ["app/models/Widget.py"],
                    }],
                }],
            }),
            encoding="utf-8",
        )
        result = self._run_hook(extra_env={"BUILDLOOP_ENFORCE_RISK_AUDIT": "1"})
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertIn("RISK GATE BLOCK", result.stderr)
        self.assertIn("app/models/Widget.py", result.stderr)

    def test_flag_on_high_risk_recorded_suggest_still_blocks(self) -> None:
        """A 'suggest correction' verdict is also not an approval — must still block."""
        self._stage_persisted_model()
        now = _dt.datetime.now(_dt.timezone.utc).isoformat(timespec="seconds")
        state_path = self.repo / ".build-loop" / "state.json"
        state_path.parent.mkdir(parents=True, exist_ok=True)
        state_path.write_text(
            json.dumps({
                "runs": [{
                    "run_id": "r1",
                    "judge_decisions": [{
                        "judge_id": "independent-auditor-hook",
                        "verdict": "suggest",
                        "verdict_ts": now,
                        "risky_files": ["app/models/Widget.py"],
                    }],
                }],
            }),
            encoding="utf-8",
        )
        result = self._run_hook(extra_env={"BUILDLOOP_ENFORCE_RISK_AUDIT": "1"})
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertIn("RISK GATE BLOCK", result.stderr)

    def test_config_flag_alone_also_enables_block(self) -> None:
        self._stage_persisted_model()
        config_path = self.repo / ".build-loop" / "config.json"
        config_path.parent.mkdir(parents=True, exist_ok=True)
        config_path.write_text(
            json.dumps({"sessionPrefs": {"enforceRiskAudit": True}}), encoding="utf-8"
        )
        result = self._run_hook()  # no env var — config.json alone
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertIn("RISK GATE BLOCK", result.stderr)


class RegressionTests(_GitRepoCase):
    def test_secrets_file_still_blocks(self) -> None:
        self._write_and_stage("config/id_rsa", "-----BEGIN RSA PRIVATE KEY-----\nfake\n")
        result = self._run_hook()
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertIn("DETERMINISTIC BLOCK", result.stderr)

    def test_conflict_markers_still_block(self) -> None:
        self._write_and_stage(
            "docs/notes.md",
            "<<<<<<< HEAD\nours\n=======\ntheirs\n>>>>>>> branch\n",
        )
        result = self._run_hook()
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertIn("DETERMINISTIC BLOCK", result.stderr)

    def test_bypass_still_exits_zero(self) -> None:
        self._stage_persisted_model_inline()
        result = self._run_hook(extra_env={
            "BUILDLOOP_AUDIT_BYPASS": "1",
            "BUILDLOOP_ENFORCE_RISK_AUDIT": "1",
        })
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("BYPASS active", result.stderr)

    def _stage_persisted_model_inline(self) -> None:
        self._write_and_stage(
            "app/models/Widget.py",
            "class Widget(models.Model):\n    name = models.CharField(max_length=100)\n",
        )

    def test_low_risk_unchanged_by_enforce_flag(self) -> None:
        self._write_and_stage("docs/notes.md", "Some prose about the project.\n")
        result = self._run_hook(extra_env={"BUILDLOOP_ENFORCE_RISK_AUDIT": "1"})
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotIn("RISK GATE BLOCK", result.stderr)
        self.assertNotIn("HIGH-RISK", result.stderr)



class StrangerTestTests(_GitRepoCase):
    """Incident 2026-09-25: a TOFU owner gate behind a 5-tap reveal passed review
    because nobody asked what a stranger's fresh install could reach. A diff that
    touches such a surface must carry the stranger-test question."""

    INCIDENT_DIFF = (
        "private let adminUnlockTaps = 5\n"
        "if versionTapCount >= adminUnlockTaps { showAdmin = true }\n"
        "static func establishOwnerAnchor(email: String?, userID: String) -> Bool { true }\n"
    )

    def test_classify_marks_gated_surface_high(self) -> None:
        files = ["App/Services/AdminGate.swift"]
        diff = (
            "diff --git a/App/Services/AdminGate.swift b/App/Services/AdminGate.swift\n"
            "--- a/App/Services/AdminGate.swift\n+++ b/App/Services/AdminGate.swift\n@@ -1 +1,3 @@\n"
            + "".join("+" + ln + "\n" for ln in self.INCIDENT_DIFF.splitlines())
        )
        risk = abc._classify_risk(files, diff)
        self.assertEqual(risk["level"], "high")
        self.assertEqual(risk["stranger_test_files"], files)
        self.assertTrue(any("stranger test" in r for r in risk["reasons"]), risk["reasons"])

    def test_prose_and_tests_naming_the_pattern_are_not_surfaces(self) -> None:
        body = "+claimOwnership and AdminPanel are forbidden in Release\n"
        for f in ("agents/security-reviewer.md", "AppTests/AdminGateTests.swift", "scripts/test_x.py"):
            diff = f"diff --git a/{f} b/{f}\n--- a/{f}\n+++ b/{f}\n@@ -1 +1 @@\n{body}"
            self.assertEqual(abc._find_gated_surface_files([f], abc._diff_by_file(diff)), [], f)

    def test_prose_inside_python_strings_comments_docstrings_is_not_a_surface(self) -> None:
        """Auditor f3: build-loop's own tooling tripped its detector."""
        body = (
            '+"""Module doc naming trust-on-first-use and claimOwnership."""\n'
            "+# an owner anchor is forbidden\n"
            '+BLOCK = ("never ship an AdminPanel or TOFU gate")\n'
        )
        f = "scripts/tool.py"
        diff = f"diff --git a/{f} b/{f}\n--- a/{f}\n+++ b/{f}\n@@ -1 +1,3 @@\n{body}"
        self.assertEqual(abc._find_gated_surface_files([f], abc._diff_by_file(diff)), [])
        code = f"diff --git a/{f} b/{f}\n--- a/{f}\n+++ b/{f}\n@@ -1 +1 @@\n+def claimOwnership(user): pass\n"
        self.assertEqual(abc._find_gated_surface_files([f], abc._diff_by_file(code)), [f])

    def test_packet_carries_stranger_test_question(self) -> None:
        self._write_and_stage("App/Services/AdminGate.swift", self.INCIDENT_DIFF)
        result = self._run_hook()
        # High-strength release surface (owner anchor, tap reveal) on changed Swift
        # lines now blocks (user instruction 2026-09-25); the question still prints.
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertIn("RELEASE-SURFACE BLOCK", result.stderr)
        self.assertIn("STRANGER TEST", result.stderr)
        self.assertIn("fresh", result.stderr)

    def test_ordinary_swift_view_has_no_stranger_test(self) -> None:
        self._write_and_stage(
            "App/Views/NewFeatureSheet.swift",
            'struct NewFeatureSheet: View {\n    var body: some View { Text("hi") }\n}\n',
        )
        result = self._run_hook()
        self.assertNotIn("STRANGER TEST", result.stderr)


class AuditorPreflightTests(_GitRepoCase):
    """Retro f8f4abf6: an auditor judged a security diff at confidence 0.6 with
    context_seen.intent/goal false. The preflight refuses that dispatch."""

    def _preflight(self):
        return subprocess.run(
            [sys.executable, str(SCRIPT), "--preflight", "--json"],
            cwd=self.repo, capture_output=True, text=True, timeout=30,
        )

    def test_missing_intent_and_goal_fail_preflight(self) -> None:
        proc = self._preflight()
        self.assertEqual(proc.returncode, 1, proc.stderr)
        self.assertEqual(
            json.loads(proc.stdout)["missing"], [".build-loop/intent.md", ".build-loop/goal.md"]
        )

    def test_empty_goal_counts_as_missing(self) -> None:
        (self.repo / ".build-loop").mkdir()
        (self.repo / ".build-loop" / "intent.md").write_text("Ship X for Y.\n", encoding="utf-8")
        (self.repo / ".build-loop" / "goal.md").write_text("  \n", encoding="utf-8")
        proc = self._preflight()
        self.assertEqual(proc.returncode, 1)
        self.assertEqual(json.loads(proc.stdout)["missing"], [".build-loop/goal.md"])

    def test_present_spec_passes_preflight(self) -> None:
        (self.repo / ".build-loop").mkdir()
        (self.repo / ".build-loop" / "intent.md").write_text("Ship X for Y.\n", encoding="utf-8")
        (self.repo / ".build-loop" / "goal.md").write_text("- criterion\n", encoding="utf-8")
        self.assertEqual(self._preflight().returncode, 0)

    def test_commit_packet_flags_missing_spec_without_blocking(self) -> None:
        self._write_and_stage("src/app.py", "x = 1\n")
        result = self._run_hook()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("Preflight: spec inputs missing", result.stderr)


class InferRiskSurfacePrivilegedSurfaceTests(unittest.TestCase):
    def test_privileged_surface_goals_flip_the_flag(self) -> None:
        import infer_risk_surface as irs

        for goal in (
            "add a hidden owner/admin panel revealed by tapping the version row 5x",
            "AdminGate: claim ownership with Face ID",
            "add a debug menu to settings",
        ):
            self.assertTrue(irs.evaluate(goal, [], {"x"})["risk_surface_change"], goal)

    def test_mece_file_ownership_does_not_flip_the_flag(self) -> None:
        import infer_risk_surface as irs

        self.assertFalse(irs.evaluate("MECE file ownership per chunk", [], {"x"})["risk_surface_change"])

if __name__ == "__main__":
    unittest.main(verbosity=2)
