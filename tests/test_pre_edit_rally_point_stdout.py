# SPDX-FileCopyrightText: 2025-2026 Tyrone Ross, Jr <46267523+tyroneross@users.noreply.github.com>
# SPDX-License-Identifier: Apache-2.0
"""The advisory PreToolUse hook must satisfy Claude and Cursor JSON contracts."""

import json
import os
import shutil
import subprocess
import time
from pathlib import Path

import pytest

CLEARED_ENV = {"RALLY_TOOL_ID", "BUILD_LOOP_RALLY_TOOL", "RALLY_HOST_FAMILY", "CODEX_THREAD_ID",
               "CODEX_SESSION_ID", "BUILD_LOOP_NATIVE_HOOKS", "BUILD_LOOP_BOUNDED_HOOK_CHILD"}
HOOK = Path(__file__).resolve().parents[1] / "hooks" / "pre-edit-rally-point.sh"


def run_hook(tmp_path, helper=None, debug=False, project_env=True, extra_env=None):
    hook = tmp_path / "plugin" / "hooks" / HOOK.name
    hook.parent.mkdir(parents=True)
    # No bin/native in the copy, so the shell path always runs.
    for name in (HOOK.name, "_bounded_hook.sh"):
        shutil.copyfile(HOOK.parent / name, hook.parent / name)
    if helper is not None:
        package = hook.parent.parent / "scripts" / "rally_point"
        package.mkdir(parents=True)
        (package / "hooks.py").write_text(helper)
    payload = {"tool_name": "Bash", "tool_input": {"command": "pwd"}, "session_id": "contract-test"}
    env = {k: v for k, v in os.environ.items() if k not in CLEARED_ENV}
    env = {**env, "CLAUDE_PROJECT_DIR": str(tmp_path), "BUILD_LOOP_RALLY_DEBUG": "1" if debug else "0", **(extra_env or {})}
    if not project_env:
        env.pop("CLAUDE_PROJECT_DIR", None)
    result = subprocess.run(
        ["bash", str(hook)],
        input=json.dumps(payload),
        capture_output=True,
        text=True,
        env=env,
        cwd=tmp_path,
        timeout=9,
    )
    assert result.returncode == 0
    assert result.stdout.endswith("}\n") and result.stdout.count("\n") == 1
    response = json.loads(result.stdout)
    assert response["hookSpecificOutput"]["hookEventName"] == "PreToolUse"
    assert "permissionDecision" not in response["hookSpecificOutput"]
    assert "permission" not in response
    return result, response, payload


@pytest.mark.parametrize("helper", [None, "pass", "raise SystemExit(1)"])
def test_missing_silent_or_failed_helper_returns_json_without_permission(tmp_path, helper):
    _, response, _ = run_hook(tmp_path, helper)
    assert "additionalContext" not in response["hookSpecificOutput"]


def test_coordination_hints_survive_as_json_context(tmp_path):
    hint = 'rally: peer "ahead"\nsecond line \\ path'
    _, response, _ = run_hook(tmp_path, "print(" + repr(hint) + ")")
    assert response["hookSpecificOutput"]["additionalContext"] == hint


def test_helper_receives_original_tool_event_and_arguments(tmp_path):
    helper = """import json, pathlib, sys
pathlib.Path(sys.argv[sys.argv.index('--workdir') + 1], 'received.json').write_text(
    json.dumps({'event': json.load(sys.stdin), 'argv': sys.argv[1:]})
)
"""
    _, _, payload = run_hook(tmp_path, helper)
    received = json.loads((tmp_path / "received.json").read_text())
    assert received["event"] == payload
    assert received["argv"] == ["pre-edit", "--workdir", str(tmp_path), "--tool", "claude_code", "--event-stdin"]


@pytest.mark.parametrize("debug", [False, True])
def test_debug_stderr_never_contaminates_json(tmp_path, debug):
    result, _, _ = run_hook(tmp_path, "import sys; print('diagnostic', file=sys.stderr)", debug)
    assert ("diagnostic" in result.stderr) is debug


def test_context_has_a_bounded_size(tmp_path):
    _, response, _ = run_hook(tmp_path, "print('x' * 10000)")
    assert response["hookSpecificOutput"]["additionalContext"] == "x" * 4096


@pytest.mark.parametrize("module_name", ["json", "runpy", "contextlib"])
def test_project_modules_cannot_shadow_wrapper_imports(tmp_path, module_name):
    marker = tmp_path / "project-module-ran"
    (tmp_path / (module_name + ".py")).write_text(
        f"from pathlib import Path\nPath({str(marker)!r}).write_text('executed')\n"
        "raise RuntimeError('project module must not run in a tool hook')\n"
    )
    _, response, _ = run_hook(tmp_path, "print('trusted helper hint')",
                              extra_env={"PYTHONPATH": str(tmp_path)})
    assert not marker.exists()
    assert response["hookSpecificOutput"]["additionalContext"] == "trusted helper hint"


@pytest.mark.parametrize("project_env", [False, True])
def test_internal_deadline_still_emits_json_before_host_timeout(tmp_path, project_env):
    # The bounded supervisor (1.5s cap) would answer `{}` if the helper ran
    # to the same 1.5s, so the helper's internal deadline is set below it:
    # the wrapper must still turn that early exit into the no-decision JSON.
    # Exercise the real helper's deadline handler, with the room lookup stalled.
    scripts = HOOK.parents[1] / "scripts"
    helper = f"""import sys, time
sys.path.insert(0, {str(scripts)!r})
from rally_point import hooks
hooks.resolve_context = lambda workdir: time.sleep(5)
raise SystemExit(hooks.main())
"""
    started = time.monotonic()
    result, _, _ = run_hook(tmp_path, helper, debug=True, project_env=project_env,
                            extra_env={"BUILD_LOOP_RALLY_HOOK_DEADLINE_SECONDS": "0.6"})
    assert time.monotonic() - started < 2
    assert "internal deadline" in result.stderr


def test_no_decision_bytes_match_native_constant(tmp_path):
    result, _, _ = run_hook(tmp_path, None)
    assert result.stdout == '{"hookSpecificOutput":{"hookEventName":"PreToolUse"}}\n'


def test_host_tool_follows_host_resolution(tmp_path):
    helper = "import sys; print(sys.argv[sys.argv.index('--tool') + 1])"
    _, response, _ = run_hook(tmp_path, helper, extra_env={"CODEX_THREAD_ID": "t"})
    assert response["hookSpecificOutput"]["additionalContext"] == "codex"
