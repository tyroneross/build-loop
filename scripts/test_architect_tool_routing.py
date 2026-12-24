# SPDX-FileCopyrightText: 2025-2026 Tyrone Ross, Jr <46267523+tyroneross@users.noreply.github.com>
# SPDX-License-Identifier: Apache-2.0
"""Build Loop detects Agent Architect and every planning/review entry point reaches it."""
import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
DETECT = REPO / "skills/build-loop/detect-plugins.mjs"
GUIDE = "references/architect-tool.md"


def _detect(home: Path) -> dict:
    out = subprocess.run(["node", str(DETECT)], env={**os.environ, "HOME": str(home)},
                         capture_output=True, text=True, check=True)
    return json.loads(out.stdout)


@pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")
def test_detects_installed_architect(tmp_path):
    assert _detect(tmp_path)["agentArchitect"] is False
    registry = tmp_path / ".claude/plugins/installed_plugins.json"
    registry.parent.mkdir(parents=True)
    registry.write_text(json.dumps({"plugins": {
        "rosslabs-agent-architect@any-market": [{"version": "0.4.0", "installPath": "/x/architect"}]}}))
    found = _detect(tmp_path)
    assert found["agentArchitect"] is True
    assert found["installPaths"]["agentArchitect"] == "/x/architect"


@pytest.mark.parametrize("path", [
    "agents/build-orchestrator.md",
    "references/phase-4-review.md",
    "skills/build-loop/SKILL.md",
    "skills/build-loop/references/phase-2-plan.md",
    "skills/build-loop/references/phase-4-review.md",
    "skills/build-loop/references/capability-routing.md",
])
def test_entry_points_reach_the_guide(path):
    assert GUIDE in (REPO / path).read_text(encoding="utf-8")
    assert (REPO / "skills/build-loop" / GUIDE).is_file()
