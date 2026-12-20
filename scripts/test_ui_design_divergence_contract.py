# SPDX-FileCopyrightText: 2025-2026 Tyrone Ross, Jr <46267523+tyroneross@users.noreply.github.com>
# SPDX-License-Identifier: Apache-2.0
from __future__ import annotations

from pathlib import Path
import sys
import unittest

SCRIPTS_DIR = Path(__file__).resolve().parent
REPO_ROOT = SCRIPTS_DIR.parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from ui_design_divergence import classify_design_divergence


class UiDesignDivergenceContractTests(unittest.TestCase):
    def test_explicit_ui_options_require_divergent_rendered_mockups(self) -> None:
        result = classify_design_divergence(
            goal="Review this banner and show me a few alternative mockups."
        )

        self.assertTrue(result["required"])
        self.assertFalse(result["production_implementation_locked"])
        self.assertEqual(result["option_count"], 2)
        self.assertIn("2_materially_distinct_mockups", result["required_evidence"])
        self.assertIn("relevant_viewports", result["required_evidence"])
        self.assertNotIn("user_selection", result["required_evidence"])

    def test_repeated_feedback_triggers_even_without_option_words(self) -> None:
        result = classify_design_divergence(
            goal="The spacing is still off.", feedback_cycles=2
        )

        self.assertFalse(result["required"])
        self.assertTrue(result["suggest_alternatives"])
        self.assertIn("repeated_unresolved_feedback", result["triggers"])

    def test_direct_ui_change_does_not_force_option_exploration(self) -> None:
        result = classify_design_divergence(
            goal="Move the play button 24 pixels to the left."
        )

        self.assertFalse(result["required"])
        self.assertFalse(result["production_implementation_locked"])
        self.assertEqual(result["required_evidence"], [])

    def test_explicit_option_count_is_bounded(self) -> None:
        result = classify_design_divergence(
            goal="Create design options for this card.", option_count=4
        )

        self.assertEqual(result["option_count"], 4)

    def test_requested_option_count_is_parsed_from_goal(self) -> None:
        result = classify_design_divergence(
            goal="Create four alternatives for this banner."
        )

        self.assertTrue(result["required"])
        self.assertEqual(result["option_count"], 4)
        self.assertIn("4_materially_distinct_mockups", result["required_evidence"])

    def test_selected_option_with_direct_tweak_does_not_reopen_exploration(self) -> None:
        result = classify_design_divergence(
            goal="Use option 1 and move the play button closer to the headline."
        )

        self.assertFalse(result["required"])

    def test_precise_adjustment_overrides_dissatisfaction(self) -> None:
        result = classify_design_divergence(
            goal="I still don’t like the spacing; reduce the gap to 12px.",
            feedback_cycles=2,
        )

        self.assertFalse(result["required"])

    def test_preferred_option_with_local_refinement_does_not_reopen_exploration(self) -> None:
        result = classify_design_divergence(
            goal=(
                "I kind of like option 1, but the play button is too far right. "
                "Move it closer to the headline."
            ),
            feedback_cycles=2,
        )

        self.assertFalse(result["required"])

    def test_user_preference_without_option_label_does_not_reopen_exploration(self) -> None:
        result = classify_design_divergence(
            goal=(
                "I kind of like 1 but feel like the play button is too far too "
                "right."
            ),
            feedback_cycles=2,
        )

        self.assertFalse(result["required"])

    def test_single_mockup_request_does_not_claim_divergent_options(self) -> None:
        result = classify_design_divergence(goal="Show me one mockup.")

        self.assertFalse(result["required"])

    def test_load_bearing_runtime_surfaces_invoke_the_classifier(self) -> None:
        paths = (
            REPO_ROOT / "skills/build-loop/SKILL.md",
            REPO_ROOT / "skills/build-loop/references/phase-2-plan.md",
            REPO_ROOT / "skills/build-loop/phases/ui-validation.md",
            REPO_ROOT / "agents/build-orchestrator.md",
        )

        for path in paths:
            with self.subTest(path=path):
                text = path.read_text(encoding="utf-8")
                self.assertIn("scripts/ui_design_divergence.py", text)
                self.assertIn("required: true", text)


if __name__ == "__main__":
    unittest.main()
