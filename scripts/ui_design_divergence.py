#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2025-2026 Tyrone Ross, Jr <46267523+tyroneross@users.noreply.github.com>
# SPDX-License-Identifier: Apache-2.0
"""Classify when a UI request needs divergent mockups before implementation."""

from __future__ import annotations

import argparse
import json
import re
from typing import Any


OPTION_REQUEST_RE = re.compile(
    r"\b(options?|alternatives?|concepts?|mockups|design\s+directions?|"
    r"different\s+(?:layouts?|versions?|approaches)|design\s+pass)\b",
    re.IGNORECASE,
)
STRONG_DISSATISFACTION_RE = re.compile(
    r"\b(still\s+(?:do(?:es)?n['’]?t|don['’]?t)\s+(?:feel|like)|"
    r"not\s+feeling\s+(?:it|this)|looks?\s+boring|try\s+something\s+different)\b",
    re.IGNORECASE,
)
SELECTED_DIRECTION_RE = re.compile(
    r"\b(?:(?:use|choose|select|selected|go\s+with|implement)\s+(?:the\s+)?"
    r"(?:option|concept|mockup|direction)|"
    r"i\s+(?:kind\s+of\s+)?(?:like|prefer)\s+(?:the\s+)?"
    r"(?:(?:option|concept|mockup|direction)\s*)?)\s*#?\s*"
    r"(?:one|two|three|four|five|six|[1-6])\b",
    re.IGNORECASE,
)
PRECISE_ADJUSTMENT_RE = re.compile(
    r"\b(?:move|reduce|increase|set|align|place|resize|change)\b.{0,80}"
    r"\b\d+(?:\.\d+)?\s*(?:px|pixels?|pt|points?|rem|em|%|percent)\b",
    re.IGNORECASE,
)
LOCALIZED_ADJUSTMENT_RE = re.compile(
    r"\b(?:move|align|place)\b.{0,80}\b"
    r"(?:closer|farther|left|right|up|down|above|below|next\s+to)\b",
    re.IGNORECASE,
)
REQUESTED_COUNT_RE = re.compile(
    r"\b(one|two|three|four|five|six|[1-6])\s+"
    r"(?:options?|alternatives?|concepts?|mockups|directions?|layouts?|versions?)\b",
    re.IGNORECASE,
)
COUNT_WORDS = {
    "one": 1,
    "two": 2,
    "three": 3,
    "four": 4,
    "five": 5,
    "six": 6,
}


def classify_design_divergence(
    *, goal: str, feedback_cycles: int = 0, option_count: int | None = None
) -> dict[str, Any]:
    """Recommend alternatives without granting release authority or blocking reversible work."""
    triggers: list[str] = []
    selected_direction = bool(SELECTED_DIRECTION_RE.search(goal))
    precise_adjustment = bool(PRECISE_ADJUSTMENT_RE.search(goal))
    localized_adjustment = bool(LOCALIZED_ADJUSTMENT_RE.search(goal))
    direct_adjustment = (
        selected_direction or precise_adjustment or localized_adjustment
    )

    if OPTION_REQUEST_RE.search(goal) and not selected_direction:
        triggers.append("explicit_option_request")
    if STRONG_DISSATISFACTION_RE.search(goal) and not direct_adjustment:
        triggers.append("strong_dissatisfaction")
    if feedback_cycles >= 2 and not direct_adjustment:
        triggers.append("repeated_unresolved_feedback")

    count_match = REQUESTED_COUNT_RE.search(goal)
    parsed_count = None
    if count_match:
        count_token = count_match.group(1).lower()
        parsed_count = COUNT_WORDS.get(count_token, int(count_token) if count_token.isdigit() else None)
    requested_count = option_count if option_count is not None else parsed_count
    count = requested_count if requested_count is not None else 2
    required = "explicit_option_request" in triggers and count > 1
    return {
        "schema": "build-loop.ui-design-divergence.v1",
        "required": required,
        "triggers": triggers,
        "option_count": count if required else 0,
        "production_implementation_locked": False,
        "suggest_alternatives": bool(triggers) and count > 1,
        "required_evidence": (
            [
                f"{count}_materially_distinct_mockups",
                "relevant_viewports",
                "tradeoff_comparison",
                "recommended_direction",
            ]
            if required
            else []
        ),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--goal", required=True)
    parser.add_argument("--feedback-cycles", type=int, default=0)
    parser.add_argument("--option-count", type=int)
    args = parser.parse_args()
    print(
        json.dumps(
            classify_design_divergence(
                goal=args.goal,
                feedback_cycles=max(args.feedback_cycles, 0),
                option_count=args.option_count,
            ),
            indent=2,
            sort_keys=True,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
