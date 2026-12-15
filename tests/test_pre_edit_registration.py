# SPDX-FileCopyrightText: 2025-2026 Tyrone Ross, Jr <46267523+tyroneross@users.noreply.github.com>
# SPDX-License-Identifier: Apache-2.0
"""The registered Rally pre-edit commands: native first, script fallback, one JSON reply."""
import json
import os
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
REPLY = {"hookSpecificOutput": {"hookEventName": "PreToolUse"}}


def commands():
    hooks = json.loads((ROOT / "hooks/hooks.json").read_text())["hooks"]["PreToolUse"]
    found = [(e.get("matcher"), h["command"]) for e in hooks for h in e["hooks"]
             if "pre-edit-rally-point.sh" in h["command"]]
    assert sorted(m for m, _ in found) == ["Bash", "Edit|Write"]
    return found


def test_registration_runs_the_native_hook_before_the_script():
    for _, command in commands():
        assert command.index('bl" hook pre-edit') < command.index("pre-edit-rally-point.sh")
        assert "BUILD_LOOP_NATIVE_HOOKS=off bash" in command  # the fallback must not re-enter the native path
        assert command.endswith("exit 0")


@pytest.mark.parametrize("native", ["default", "off"])
def test_registered_commands_print_one_reply_and_exit_zero(native, tmp_path):
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    env = {k: v for k, v in os.environ.items() if not k.startswith(("BUILD_LOOP_", "RALLY_", "AGENT_RALLY"))}
    env.update(CLAUDE_PLUGIN_ROOT=str(ROOT), CLAUDE_PROJECT_DIR=str(tmp_path))
    if native == "off":
        env["BUILD_LOOP_NATIVE_HOOKS"] = "off"
    for matcher, command in commands():
        tool, tool_input = ("Bash", {"command": "ls"}) if matcher == "Bash" else ("Edit", {"file_path": str(tmp_path / "a.py")})
        event = {"hook_event_name": "PreToolUse", "session_id": "registration-test", "cwd": str(tmp_path),
                 "tool_name": tool, "tool_input": tool_input}
        proc = subprocess.run(["sh", "-c", command], input=json.dumps(event).encode(), capture_output=True,
                              env=env, cwd=tmp_path, timeout=20)
        assert proc.returncode == 0
        lines = proc.stdout.decode().splitlines()
        assert len(lines) == 1, proc.stdout
        reply = json.loads(lines[0])
        assert reply["hookSpecificOutput"]["hookEventName"] == "PreToolUse"
        assert "permissionDecision" not in reply["hookSpecificOutput"]
