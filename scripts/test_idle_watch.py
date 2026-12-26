#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2025-2026 Tyrone Ross, Jr <46267523+tyroneross@users.noreply.github.com>
# SPDX-License-Identifier: Apache-2.0
"""Exit-code contract of idle_watch.py, exercised through real subprocesses."""
from __future__ import annotations

import json
import subprocess
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

SCRIPTS = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPTS))
import idle_watch  # noqa: E402

SESSION = "sess-1"
CALM = {"load_ratio": 0.1, "disk_free_gb": 500, "thermal_state": "nominal"}
# Injects the idle duration and a calm host (the test machine may be loaded).
WRAPPER = """
import json, sys
sys.path.insert(0, {scripts!r})
import autonomy_supervisor, idle_watch
autonomy_supervisor.host_signals = lambda workdir: json.loads({signals!r})
sys.exit(idle_watch.main(sys.argv[1:], idle_seconds={idle}, poll_seconds=0.05))
"""


def stamp(offset_seconds: float = 0) -> str:
    moment = datetime.now(timezone.utc) + timedelta(seconds=offset_seconds)
    return moment.isoformat().replace("+00:00", "Z")


def configure(repo: Path, **block) -> None:
    (repo / ".build-loop").mkdir(exist_ok=True)
    config = {"autonomy": {"idleNextMove": {"enabled": True, **block}}}
    (repo / ".build-loop/config.json").write_text(json.dumps(config))


def append(repo: Path, **entry) -> None:
    with (repo / "transcript.jsonl").open("a") as handle:
        handle.write(json.dumps(entry) + "\n")


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    root = tmp_path / "my repo"
    root.mkdir()
    configure(root)
    append(root, type="user", timestamp=stamp(-60))
    (root / ".build-loop/issues").mkdir()
    (root / ".build-loop/issues/a.md").write_text(
        "---\nstatus: open\ntitle: Item a\n---\n## Acceptance\n- tests pass\n")
    return root


def hook(repo: Path, **changes) -> str:
    payload = {
        "session_id": SESSION, "transcript_path": str(repo / "transcript.jsonl"), "cwd": str(repo),
        "stop_hook_active": False, "background_tasks": [], "session_crons": [],
        **changes,
    }
    return json.dumps({k: v for k, v in payload.items() if v is not None})


def start(repo: Path, idle: float = 30, signals: dict = CALM, payload: str | None = None):
    code = WRAPPER.format(scripts=str(SCRIPTS), signals=json.dumps(signals), idle=idle)
    proc = subprocess.Popen(
        [sys.executable, "-c", code, "wait", "--workdir", str(repo)],
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
    )
    proc.stdin.write(payload if payload is not None else hook(repo))
    proc.stdin.close()
    proc.stdin = None
    return proc


def finish(proc) -> tuple[int, str]:
    try:
        _, err = proc.communicate(timeout=20)
    finally:
        if proc.poll() is None:
            proc.kill()
    return proc.returncode, err


def run_wait(repo: Path, **kwargs) -> tuple[int, str]:
    return finish(start(repo, idle=kwargs.pop("idle", 0.2), **kwargs))


def state(repo: Path) -> dict:
    return idle_watch.read_session(repo, SESSION)


def armed(repo: Path, previous: str = "") -> str:
    """Block until a timer newer than `previous` has been written."""
    deadline = time.monotonic() + 20
    while time.monotonic() < deadline:
        timer = state(repo)["timer_id"]
        if timer and timer != previous:
            return timer
        time.sleep(0.02)
    raise AssertionError("timer never started")


def put_state(repo: Path, **fields) -> None:
    idle_watch.update_session(repo, SESSION, lambda s: {**s, **fields})


def cli(repo: Path, *args: str, stdin: str = "") -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, str(SCRIPTS / "idle_watch.py"), *args, "--workdir", str(repo)],
        input=stdin, capture_output=True, text=True, timeout=20,
    )


def prompt(repo: Path, text: str) -> subprocess.CompletedProcess:
    result = cli(repo, "cancel", stdin=json.dumps({"session_id": SESSION, "prompt": text}))
    assert (result.returncode, result.stdout, result.stderr) == (0, "", "")
    return result


def test_idle_session_is_woken_with_a_bounded_instruction(repo):
    code, err = run_wait(repo)
    assert code == 2
    assert str(idle_watch.REFERENCE) in err
    assert f"{SCRIPTS / 'idle_wave.py'}" in err
    assert f"--workdir '{repo.resolve()}' --session {SESSION}" in err
    assert "idleNextMove" in err and "Never push, merge, deploy or delete" in err
    assert len(err.strip()) < 700
    assert state(repo)["last_fired_at"] and state(repo)["timer_id"] == ""


@pytest.mark.parametrize("status", ["completed", "failed", "killed"])
def test_finished_background_tasks_do_not_block(repo, status):
    tasks = [{"id": "1", "type": "shell", "status": status}]
    assert run_wait(repo, payload=hook(repo, background_tasks=tasks))[0] == 2


@pytest.mark.parametrize("changes", [
    {"session_id": ""},
    {"transcript_path": ""},
    {"transcript_path": "/nonexistent/transcript.jsonl"},
    {"background_tasks": None},  # absent
    {"background_tasks": [{"id": "1", "type": "shell", "status": "running"}]},
    {"background_tasks": [{"id": "1", "type": "shell", "status": "mystery"}]},
    {"background_tasks": [{"id": "1"}]},
    {"session_crons": [{"id": "c"}]},
])
def test_hook_input_that_blocks(repo, changes):
    assert run_wait(repo, payload=hook(repo, **changes)) == (0, "")
    assert not (repo / ".build-loop/idle").exists()


def test_unreadable_hook_input_and_bad_arguments_never_wake(repo):
    assert run_wait(repo, payload="not json") == (0, "")
    assert cli(repo, "wait", "--nope", stdin="{}").returncode == 0


@pytest.mark.parametrize("block", [
    {"enabled": False}, {"enabled": "true"}, {"enabled": 1},
    {"idleSeconds": 59}, {"idleSeconds": True}, {"maxWaves": True},
    {"taskMinutes": 56}, {"sharedCapacity": 0},
])
def test_off_or_invalid_settings(repo, block):
    configure(repo, **block)
    settings = idle_watch.load_settings(repo)
    assert settings["enabled"] is False and settings["reason"]
    assert run_wait(repo) == (0, "")


def test_settings_defaults(repo):
    settings = idle_watch.load_settings(repo)
    assert settings["enabled"] is True and settings["reason"] is None
    assert (settings["idleSeconds"], settings["maxWaves"], settings["taskMinutes"]) == (300, 3, 45)
    assert 1 <= settings["sharedCapacity"] <= 20


@pytest.mark.parametrize("mode", ["never", "ask"])
def test_no_regrets_off(repo, mode):
    config = json.loads((repo / ".build-loop/config.json").read_text())
    config["sessionPrefs"] = {"continueFromQueues": mode}
    (repo / ".build-loop/config.json").write_text(json.dumps(config))
    assert idle_watch.load_settings(repo)["reason"] == "no-regrets mode is off"
    assert run_wait(repo) == (0, "")


def test_halt_before_and_during_the_wait(repo):
    proc = start(repo)
    armed(repo)
    (repo / ".build-loop/halt").touch()
    assert finish(proc) == (0, "")
    assert run_wait(repo) == (0, "")


def test_turning_the_feature_off_ends_the_wait(repo):
    proc = start(repo)
    armed(repo)
    assert cli(repo, "disable").returncode == 0
    assert finish(proc) == (0, "")


@pytest.mark.parametrize("fields", [
    {"waves": 3}, {"waves": 1, "fired_waves": 1}, {"waves": 1, "fired_waves": 1, "active_wave": {"wave_id": "w"}}])
def test_state_that_blocks(repo, fields):
    put_state(repo, **fields)
    assert run_wait(repo) == (0, "")


def test_a_wake_that_started_no_wave_is_not_repeated_until_the_user_speaks(repo):
    assert run_wait(repo)[0] == 2
    assert run_wait(repo)[0] == 0
    prompt(repo, "<task-notification>done</task-notification>")
    assert run_wait(repo)[0] == 0
    prompt(repo, "hello")
    assert run_wait(repo)[0] == 2
    put_state(repo, waves=1)  # a wave ran, so the next one may start
    assert run_wait(repo)[0] == 2


@pytest.mark.parametrize("signals", [
    {**CALM, "disk_free_gb": 0.5},
    {**CALM, "memory_percent": 90},
    {**CALM, "load_ratio": 2.0, "memory_percent": 90},
])
def test_host_pressure_postpones_the_wake_and_a_prompt_still_cancels(repo, signals):
    proc = start(repo, idle=0.2, signals=signals)
    armed(repo)
    time.sleep(1.5)
    assert proc.poll() is None  # waiting for room, not given up
    prompt(repo, "back")
    assert finish(proc) == (0, "")


def test_a_wake_postponed_by_the_host_happens_once_there_is_room(repo, monkeypatch, capsys):
    answers = iter([True, True, False])
    monkeypatch.setattr(idle_watch, "_host_is_busy", lambda workdir: next(answers))
    code = idle_watch._wait(repo, json.loads(hook(repo)), 0.05, 0.02)
    assert code == 2 and "idle_wave.py" in capsys.readouterr().err


def test_a_host_that_stays_busy_ends_before_the_hook_times_out(repo, monkeypatch):
    monkeypatch.setattr(idle_watch, "_host_is_busy", lambda workdir: True)
    monkeypatch.setattr(idle_watch, "LATEST_WAKE_SECONDS", 0.5)
    assert idle_watch._wait(repo, json.loads(hook(repo)), 0.05, 0.02) == 0


def test_cpu_load_alone_does_not_stop_the_wake(repo):
    assert run_wait(repo, signals={**CALM, "load_ratio": 2.0})[0] == 2


def test_prompt_cancels_the_timer_and_resets_waves(repo):
    put_state(repo, waves=2)
    proc = start(repo)
    armed(repo)
    prompt(repo, "keep going")
    assert finish(proc) == (0, "")
    after = state(repo)
    assert after["waves"] == 0 and after["last_user_at"] and after["timer_id"] == ""


@pytest.mark.parametrize("text", [
    "  <task-notification>x", "\n[SYSTEM NOTIFICATION - x]",
    # Captured from Claude Code 2.1.358 when this hook wakes a session.
    "<task-notification>\n<summary>Stop hook feedback</summary>\n</task-notification>\n<system-reminder>x",
    '<agent-message from="a1">done</agent-message>',
    "Another Claude session sent a message:\n<agent-message>",
    "<system-reminder>note</system-reminder>\nAnother Claude session sent a message:",
    "<side-sessions-event>x",
])
def test_automated_notice_cancels_but_keeps_waves(repo, text):
    put_state(repo, waves=2, timer_id="old", active_wave={"id": "w"})
    prompt(repo, text)
    after = state(repo)
    assert (after["waves"], after["timer_id"], after["last_user_at"]) == (2, "", None)
    assert after["active_wave"] == {"id": "w"}


@pytest.mark.parametrize("text", ["<system-reminder>note</system-reminder>\nkeep going", "/status"])
def test_a_real_prompt_resets_waves(repo, text):
    put_state(repo, waves=2)
    prompt(repo, text)
    assert state(repo)["waves"] == 0


def test_newer_stop_replaces_the_timer_and_only_one_wins(repo):
    first = start(repo, idle=8)
    timer = armed(repo)
    second = start(repo, idle=1)
    armed(repo, previous=timer)
    results = [finish(first), finish(second)]
    assert [code for code, _ in results] == [0, 2]


def test_a_blocked_newer_stop_also_replaces_the_timer(repo):
    proc = start(repo)
    armed(repo)
    busy = [{"id": "1", "type": "shell", "status": "running"}]
    assert run_wait(repo, payload=hook(repo, background_tasks=busy))[0] == 0
    assert finish(proc) == (0, "")


@pytest.mark.parametrize("kind", ["user", "assistant", "tool_result"])
def test_new_activity_cancels(repo, kind):
    proc = start(repo, idle=8)
    armed(repo)
    append(repo, type=kind, timestamp=stamp())
    assert finish(proc) == (0, "")


def test_noise_and_late_flushed_entries_do_not_cancel(repo):
    earlier = stamp(-5)
    proc = start(repo, idle=2)
    armed(repo)
    for kind in ("system", "summary", "attachment", "last-prompt"):
        append(repo, type=kind, timestamp=stamp())
    append(repo, type="assistant", timestamp=earlier)  # the turn's own last entry
    assert finish(proc)[0] == 2


@pytest.mark.parametrize("name", ["SIGTERM", "SIGINT", "SIGHUP"])
def test_signals_exit_quietly(repo, name):
    import signal

    proc = start(repo)
    armed(repo)
    proc.send_signal(getattr(signal, name))
    assert finish(proc) == (0, "")


def test_an_off_repository_gets_no_files(tmp_path):
    repo = tmp_path / "off"
    repo.mkdir()
    assert cli(repo, "wait", stdin=hook(repo)).returncode == 0
    assert cli(repo, "cancel", stdin=hook(repo, prompt="hi")).returncode == 0
    assert list(repo.iterdir()) == []


def test_cancel_without_state_creates_nothing(repo):
    prompt(repo, "hi")
    assert not (repo / ".build-loop/idle").exists()


@pytest.mark.parametrize("content", ["{broken", "[]", '{"waves": true}'])
def test_corrupt_state_is_never_reset(repo, content):
    path = repo / ".build-loop/idle" / f"{SESSION}.json"
    path.parent.mkdir()
    path.write_text(content)
    with pytest.raises(ValueError):
        idle_watch.read_session(repo, SESSION)
    assert run_wait(repo) == (0, "")
    prompt(repo, "hi")
    assert cli(repo, "status", "--session", SESSION).returncode == 1
    assert path.read_text() == content


def test_session_id_is_sanitised(repo):
    idle_watch.update_session(repo, "../a b", lambda s: s)
    assert (repo / ".build-loop/idle/..-a-b.json").is_file()


def test_status_reports_settings_and_state(repo):
    report = json.loads(cli(repo, "status", "--session", SESSION).stdout)
    assert report["settings"]["enabled"] is True and report["state"]["waves"] == 0


def test_enable_and_disable_keep_other_keys(repo):
    path = repo / ".build-loop/config.json"
    path.write_text(json.dumps({"x": "é", "autonomy": {"autoPush": True, "idleNextMove": {"maxWaves": 2}}}))
    for command, value in (("enable", True), ("disable", False)):
        assert cli(repo, command).returncode == 0
        assert json.loads(path.read_text(encoding="utf-8")) == {
            "x": "é", "autonomy": {"autoPush": True, "idleNextMove": {"maxWaves": 2, "enabled": value}},
        }


@pytest.mark.parametrize("content", ["{broken", "[]", '{"autonomy": 4}'])
def test_enable_refuses_an_unusable_config(repo, content):
    path = repo / ".build-loop/config.json"
    path.write_text(content)
    result = cli(repo, "enable")
    assert result.returncode == 1 and "nothing changed" in result.stderr
    assert path.read_text() == content


# --- last-moment changes ----------------------------------------------------

@pytest.mark.parametrize("change", ["timer", "halt"])
def test_a_change_just_before_the_claim_prevents_the_wake(repo, monkeypatch, change):
    real, calls = idle_watch.update_session, []

    def update(workdir, session_id, apply):
        calls.append(1)
        if len(calls) == 2:  # the claim
            if change == "timer":
                real(workdir, session_id, lambda s: {**s, "timer_id": "newer"})
            else:
                (repo / ".build-loop/halt").touch()
        return real(workdir, session_id, apply)

    monkeypatch.setattr(idle_watch, "_host_is_busy", lambda workdir: False)
    monkeypatch.setattr(idle_watch, "update_session", update)
    assert idle_watch._wait(repo, json.loads(hook(repo)), 0.05, 0.02) == 0
    assert len(calls) == 2 and state(repo)["last_fired_at"] is None


def test_an_empty_backlog_does_not_wake(repo):
    for path in (repo / ".build-loop/issues").glob("*.md"):
        path.unlink()
    assert run_wait(repo) == (0, "")
    assert state(repo)["last_fired_at"] is None


def test_an_interrupted_wave_wakes_once_even_at_the_limit(repo):
    put_state(repo, waves=3, fired_waves=2, active_wave={"wave_id": "w"})
    assert run_wait(repo)[0] == 2
    assert run_wait(repo) == (0, "")


def test_a_rewritten_transcript_counts_as_activity(repo):
    path = Path(json.loads(hook(repo))["transcript_path"])
    offset = path.stat().st_size
    path.write_text("")
    assert idle_watch._activity(path, offset, datetime.now(timezone.utc))[0] is True


def test_session_end_payload_cancels_without_resetting(repo):
    put_state(repo, waves=2, timer_id="old")
    cli(repo, "cancel", stdin=json.dumps({"session_id": SESSION, "reason": "clear"}))
    assert (state(repo)["waves"], state(repo)["timer_id"]) == (2, "")
