#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2025-2026 Tyrone Ross, Jr <46267523+tyroneross@users.noreply.github.com>
# SPDX-License-Identifier: Apache-2.0
from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
SCRIPT = HERE / "review_trigger.py"
sys.path.insert(0, str(HERE))
from review_trigger import build_profile  # noqa: E402


class ReviewTriggerTests(unittest.TestCase):
    def test_empty_context_has_no_trigger(self) -> None:
        profile = build_profile({})
        self.assertFalse(profile["independent_review_required"])
        self.assertEqual(profile["execution_profile"], "skip")
        self.assertEqual(profile["review_steps"], ["deterministic_validation"])

    def test_non_trivial_plan_uses_standard_single_audit_profile(self) -> None:
        profile = build_profile({"non_trivial": True})
        self.assertTrue(profile["independent_review_required"])
        self.assertFalse(profile["cross_vendor_required"])
        self.assertEqual(profile["execution_profile"], "standard")
        self.assertIn("independent_auditor", profile["review_steps"])
        self.assertNotIn("fact_check", profile["review_steps"])

    def test_auth_change_requires_independent_cross_vendor_review(self) -> None:
        profile = build_profile({}, ["app/auth/session.ts"])
        self.assertTrue(profile["independent_review_required"])
        self.assertTrue(profile["cross_vendor_required"])
        self.assertEqual(profile["execution_profile"], "high")
        self.assertIn("auth_change", profile["reasons"])

    def test_ambiguous_risk_fails_conservative(self) -> None:
        profile = build_profile({"riskSurfaceChange": "unknown"})
        self.assertTrue(profile["independent_review_required"])
        self.assertIn("ambiguous_risk_surface_change", profile["reasons"])

    def test_large_architecture_diff_flags_reasons_and_review(self) -> None:
        profile = build_profile({"architectureBoundaryCrossed": True, "lines_changed": 250})
        self.assertTrue(profile["independent_review_required"])
        self.assertIn("large_diff", profile["reasons"])
        self.assertEqual(profile["execution_profile"], "high")

    def test_multi_file_change_uses_standard_profile(self) -> None:
        profile = build_profile({}, ["src/a.py", "src/b.py"])
        self.assertEqual(profile["execution_profile"], "standard")
        self.assertTrue(profile["independent_review_required"])
        self.assertFalse(profile["cross_vendor_required"])

    def test_small_single_file_change_skips_full_loop(self) -> None:
        profile = build_profile({"lines_changed": 8}, ["src/formatting.py"])
        self.assertEqual(profile["execution_profile"], "skip")
        self.assertFalse(profile["independent_review_required"])

    def test_standard_profile_has_signal_triggered_heavy_steps(self) -> None:
        profile = build_profile({"lines_changed": 30}, ["src/formatting.py"])
        self.assertEqual(profile["execution_profile"], "standard")
        self.assertIn("fact_check_on_changed_claims", profile["conditional_review_steps"])
        self.assertIn("simplify_on_complexity_signal", profile["conditional_review_steps"])

    def test_cli_emits_profile_json(self) -> None:
        with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as f:
            json.dump({"newDependency": True}, f)
            tmp = f.name
        try:
            result = subprocess.run(
                [sys.executable, str(SCRIPT), "--context", tmp, "--json"],
                capture_output=True,
                text=True,
                timeout=30,
            )
        finally:
            Path(tmp).unlink()
        self.assertEqual(result.returncode, 0, result.stderr)
        payload = json.loads(result.stdout)
        self.assertTrue(payload["independent_review_required"])
        self.assertIn("new_dependency", payload["reasons"])

    def test_cli_accepts_planned_line_delta(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            result = subprocess.run(
                [sys.executable, str(SCRIPT), "--lines-changed", "30", "--json"],
                capture_output=True,
                text=True,
                cwd=td,
                timeout=30,
            )
        self.assertEqual(result.returncode, 0, result.stderr)
        payload = json.loads(result.stdout)
        self.assertEqual(payload["execution_profile"], "standard")
        self.assertIn("loc_delta", payload["reasons"])

    def test_cli_survives_corrupt_default_state_json(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            bl = Path(td) / ".build-loop"
            bl.mkdir()
            (bl / "state.json").write_text("{broken\n}{extra")
            result = subprocess.run(
                [sys.executable, str(SCRIPT), "--lines-changed", "30", "--json"],
                capture_output=True,
                text=True,
                cwd=td,
                timeout=30,
            )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout)["execution_profile"], "standard")



class CompatibilityFocusTests(unittest.TestCase):

    def test_compatibility_focus_reuses_review_and_preserves_high_risk(self):
        profile = build_profile({'compatibility_preservation': True})
        assert profile['execution_profile'] == 'standard'
        assert profile['review_focus'][0]['id'] == 'existing_behavior_compatibility'
        high = build_profile({'compatibility_preservation': True, 'persistence_change': True})
        assert high['cross_vendor_required'] is True
        assert high['execution_profile'] == 'high'
        assert high['review_focus'] == profile['review_focus']
        assert build_profile({})['review_focus'] == []


    def test_unknown_compatibility_keeps_review_focus(self):
        profile = build_profile({'compatibility_preservation': 'unknown'})
        assert profile['independent_review_required']
        assert profile['review_focus']


    def test_existing_ambiguous_nontrivial_behavior_unchanged(self):
        assert build_profile({'nonTrivial': 'unknown'})['execution_profile'] == 'skip'

class InvalidNumericSignalTests(unittest.TestCase):
    def test_invalid_confidence_is_unknown_not_no_risk(self):
        for value in (None, 'unavailable', float('nan'), float('inf'), 10**1000):
            profile = build_profile({'confidence': value})
            self.assertIn('ambiguous_confidence', profile['reasons'])
            self.assertTrue(profile['independent_review_required'])

    def test_invalid_numeric_alias_does_not_hide_valid_later_alias(self):
        profile = build_profile({'criticConfidence': 'unknown', 'confidence': .4})
        self.assertIn('low_confidence', profile['reasons'])
        profile = build_profile({'lines_changed': 'unknown'})
        self.assertIn('ambiguous_loc_delta', profile['reasons'])

class SignalPrecedenceTests(unittest.TestCase):
    def test_top_level_signal_and_true_alias_cannot_be_masked(self):
        self.assertIn('risk_surface_change', build_profile({'meta': {'risk': False}, 'risk': True})['reasons'])
        self.assertIn('new_dependency', build_profile({'newDependency': False, 'dependency_delta': True})['reasons'])

    def test_normalized_collisions_preserve_true_and_conservative_numbers(self):
        for context in ({'riskSurfaceChange': False, 'risk_surface_change': True},
                        {'risk_surface_change': True, 'riskSurfaceChange': False}):
            self.assertIn('risk_surface_change', build_profile(context)['reasons'])
        profile = build_profile({'criticConfidence': .9, 'critic_confidence': .2})
        self.assertIn('low_confidence', profile['reasons'])
        profile = build_profile({'locDelta': 1, 'loc_delta': -250})
        self.assertIn('large_diff', profile['reasons'])

    def test_cli_line_count_overrides_stale_aliases(self):
        with tempfile.TemporaryDirectory() as td:
            context = Path(td) / 'context.json'
            context.write_text(json.dumps({'meta': {'lines_changed': 1}, 'loc_delta': 1, 'locDelta': 1}))
            proc = subprocess.run([sys.executable, str(SCRIPT), '--context', str(context),
                                   '--lines-changed', '250', '--json'], text=True, capture_output=True)
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertIn('large_diff', json.loads(proc.stdout)['reasons'])


class PathPrecisionTests(unittest.TestCase):
    def test_docs_and_agent_markdown_do_not_false_trigger_high_risk(self):
        profile = build_profile({}, ["AGENTS.md", "docs/model-routing.md", "skills/tool-help/SKILL.md"])
        self.assertEqual(profile["execution_profile"], "standard")
        self.assertFalse(profile["cross_vendor_required"])

    def test_generic_ui_and_worker_filenames_stay_standard_not_high(self):
        profile = build_profile({}, ["src/components/SessionCard.tsx", "src/worker.py", "src/models/user.py"])
        self.assertEqual(profile["execution_profile"], "standard")
        self.assertFalse(profile["cross_vendor_required"])

    def test_test_only_auth_files_do_not_self_escalate_to_cross_vendor(self):
        profile = build_profile({}, ["tests/test_auth_session.py", "src/__tests__/api.test.ts"])
        self.assertEqual(profile["execution_profile"], "standard")
        self.assertFalse(profile["cross_vendor_required"])

    def test_real_production_security_db_and_manifest_paths_escalate_to_high(self):
        for path, expected_reason in (
            ("src/security/credential_policy.py", "security_change"),
            ("server/db/migrations/001_init.sql", "persistence_change"),
            ("sql/001_init.sql", "persistence_change"),
            ("pyproject.toml", "new_dependency"),
            ("Package.swift", "new_dependency"),
            ("crates/mcp/server.rs", "model_tool_change"),
            ("src/AuthProvider.tsx", "auth_change"),
            ("src/OAuth2Client.ts", "auth_change"),
            ("Sources/KeychainStore.swift", "security_change"),
            ("src/DatabaseClient.ts", "persistence_change"),
            ("src/SqliteStore.rs", "persistence_change"),
            ("src/MCPServer.ts", "model_tool_change"),
            ("src/DaemonRunner.rs", "runtime_integration"),
            ("LaunchAgents/com.app.worker.plist", "runtime_integration"),
            ("hooks/hooks.json", "runtime_integration"),
            (".claude-plugin/plugin.json", "runtime_integration"),
            ("src/commands/auth.rs", "auth_change"),
            ("skills/x/scripts/oauth_helper.py", "auth_change"),
        ):
            profile = build_profile({}, [path])
            self.assertEqual(profile["execution_profile"], "high", path)
            self.assertTrue(profile["cross_vendor_required"], path)
            self.assertIn(expected_reason, profile["reasons"], path)

    def test_non_iterable_changed_files_degrades_cleanly(self):
        profile = build_profile({}, 3)  # type: ignore[arg-type]
        self.assertEqual(profile["execution_profile"], "skip")

    def test_rust_bl_review_trigger_matches_python_profile_byte_for_byte(self):
        bl_bin = HERE.parent / "bin" / "native" / "bl"
        if not bl_bin.is_file():
            self.skipTest("native bl binary not built")
        with tempfile.TemporaryDirectory() as td:
            ctx = Path(td) / "ctx.json"
            ctx.write_text(
                json.dumps(
                    {
                        "compatibility_preservation": True,
                        "lines_changed": 42,
                        "confidence": True,
                        "changed_files": ["", "   "],
                    }
                )
            )
            files = [
                "AGENTS.md",
                "src/worker.py",
                "src/AuthProvider.tsx",
                "Sources/KeychainStore.swift",
                "sql/001_init.sql",
                "hooks/hooks.json",
                "src/commands/auth.rs",
            ]
            file_args = [arg for f in files for arg in ("--changed-file", f)]
            rust_out = subprocess.run(
                [str(bl_bin), "review-trigger", "--context", str(ctx), *file_args, "--json"],
                capture_output=True,
                text=True,
                check=True,
            )
            py_env = {**__import__("os").environ, "BUILD_LOOP_NATIVE_HOOKS": "off"}
            py_out = subprocess.run(
                [sys.executable, str(SCRIPT), "--context", str(ctx), *file_args, "--json"],
                capture_output=True,
                text=True,
                env=py_env,
                check=True,
            )
            self.assertEqual(json.loads(rust_out.stdout), json.loads(py_out.stdout))


if __name__ == "__main__":
    unittest.main(verbosity=2)
