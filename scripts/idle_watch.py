#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2025-2026 Tyrone Ross, Jr <46267523+tyroneross@users.noreply.github.com>
# SPDX-License-Identifier: Apache-2.0
"""Stop-hook idle timer for the idle-next-move flow (references/idle-next-move.md).

`wait` is registered with `asyncRewake: true`. Exit 2 wakes the session; every
other outcome, including any doubt or error, is a silent exit 0.

It runs at the end of every turn, so the top-level imports stay light and the
repository's own modules are imported only after the opt-in check.

Commands: wait | cancel | status --session ID | enable | disable
"""
from __future__ import annotations

import argparse
import contextlib
import io
import json
import os
import re
import shlex
import signal
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

SCRIPTS = Path(__file__).resolve().parent
REFERENCE = SCRIPTS.parent / "references" / "idle-next-move.md"
POLL_SECONDS = 3.0
# Below the hook's 3600 s timeout: how long a busy host may postpone the wake.
LATEST_WAKE_SECONDS = 3300.0
HOST_RETRY_SECONDS = 30.0
FINISHED_STATUSES = {"completed", "failed", "killed", "stopped", "cancelled", "canceled"}
# Transcript entry types that mean the session is being used again. Everything
# else (system, summary, attachment, queue bookkeeping) is written after Stop.
ACTIVITY_TYPES = {"user", "assistant", "tool", "tool_use", "tool_result"}
# Wakes, finished tasks and worker reports all arrive as UserPromptSubmit. Only
# the user may reset the wave limit, so anything that opens like a harness
# message counts as automated; a missed reset is safer than an endless loop.
AUTOMATED_PREFIXES = ("<", "[SYSTEM NOTIFICATION", "Another Claude session sent")
REMINDER = re.compile(r"\s*<system-reminder>.*?</system-reminder>", re.DOTALL)
# key -> (default, lowest, highest)
LIMITS = {
    "idleSeconds": (300, 60, 3000),
    "maxWaves": (3, 1, 100),
    "taskMinutes": (45, 5, 55),
    "sharedCapacity": (max(1, min(20, (os.cpu_count() or 2) // 2)), 1, 20),
}


def _config_path(workdir: Path) -> Path:
    return Path(workdir) / ".build-loop" / "config.json"


def _halted(workdir: Path) -> bool:
    return (Path(workdir) / ".build-loop" / "halt").exists()


def _config_settings(workdir: Path) -> dict[str, Any]:
    """Settings from the config file alone; cheap and creates nothing."""
    settings: dict[str, Any] = {"enabled": False, **{k: v[0] for k, v in LIMITS.items()}, "reason": None}
    try:
        config = json.loads(_config_path(workdir).read_text(encoding="utf-8"))
        block = config.get("autonomy", {}).get("idleNextMove", {})
        enabled = block.get("enabled", False)
    except FileNotFoundError:
        return {**settings, "reason": "not enabled"}
    except (OSError, ValueError, AttributeError, RecursionError):
        return {**settings, "reason": "config.json is unreadable or has the wrong shape"}
    if enabled is not True:
        return {**settings, "reason": "not enabled"}
    for key, (_, low, high) in LIMITS.items():
        if key not in block:
            continue
        value = block[key]
        if type(value) is not int or not low <= value <= high:
            return {**settings, "reason": f"invalid {key}: expected an integer from {low} to {high}"}
        settings[key] = value
    return {**settings, "enabled": True}


def load_settings(workdir: Path) -> dict[str, Any]:
    """Effective settings; `reason` says why the feature is off, else None."""
    settings = _config_settings(workdir)
    if not settings["enabled"]:
        return settings
    if _halted(workdir):
        return {**settings, "enabled": False, "reason": ".build-loop/halt exists"}
    sys.path.insert(0, str(SCRIPTS))
    try:
        with contextlib.redirect_stderr(io.StringIO()):
            from context_bootstrap import no_regrets_context

            allowed = no_regrets_context(Path(workdir))["enabled"]
    except Exception:  # noqa: BLE001 - unknown mode means off
        return {**settings, "enabled": False, "reason": "no-regrets mode could not be read"}
    finally:
        sys.path.remove(str(SCRIPTS))
    if not allowed:
        return {**settings, "enabled": False, "reason": "no-regrets mode is off"}
    return settings


def _state_path(workdir: Path, session_id: str) -> Path:
    name = re.sub(r"[^A-Za-z0-9_.-]", "-", session_id)
    return Path(workdir) / ".build-loop" / "idle" / f"{name}.json"


def read_session(workdir: Path, session_id: str) -> dict[str, Any]:
    """Session state, defaults when missing. A corrupt file raises ValueError."""
    state: dict[str, Any] = {
        "schema_version": 1, "session_id": session_id, "timer_id": "", "waves": 0,
        "last_user_at": None, "last_fired_at": None, "fired_waves": None, "waits": 0,
        "active_wave": None,
    }
    path = _state_path(workdir, session_id)
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return state
    stored = json.loads(text)
    if not isinstance(stored, dict):
        raise ValueError(f"idle state is not an object: {path}")
    state.update(stored)
    if type(state["waves"]) is not int or state["waves"] < 0 or not isinstance(state["timer_id"], str):
        raise ValueError(f"idle state has invalid fields: {path}")
    return state


def update_session(
    workdir: Path, session_id: str, change: Callable[[dict[str, Any]], dict[str, Any]]
) -> dict[str, Any]:
    """Apply `change` to the state under the lock, write atomically, return it."""
    sys.path.insert(0, str(SCRIPTS))
    try:
        from atomic_io import LockedFile, atomic_write_text
    finally:
        sys.path.remove(str(SCRIPTS))
    path = _state_path(workdir, session_id)
    with LockedFile(path):
        state = change(read_session(workdir, session_id))
        atomic_write_text(path, json.dumps(state, indent=2) + "\n")
    return state


def _now() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def _line_start(path: Path) -> int:
    """Offset just past the last complete line."""
    with path.open("rb") as handle:
        end = handle.seek(0, os.SEEK_END)
        while end:
            start = max(0, end - 65536)
            handle.seek(start)
            newline = handle.read(end - start).rfind(b"\n")
            if newline >= 0:
                return start + newline + 1
            end = start
    return 0


def _activity(path: Path, offset: int, started: datetime) -> tuple[bool, int]:
    """(session used since `started`, next offset). Raises when unsure."""
    if path.stat().st_size < offset:
        return True, offset
    with path.open("rb") as handle:
        handle.seek(offset)
        data = handle.read()
    complete = data[: data.rfind(b"\n") + 1]
    for line in complete.split(b"\n"):
        if not line.strip():
            continue
        entry = json.loads(line)
        if entry.get("type") not in ACTIVITY_TYPES:
            continue
        stamp = entry.get("timestamp")
        # The turn's own last entry can reach disk after the hook starts; its
        # timestamp predates the timer. No timestamp counts as activity.
        if not stamp or datetime.fromisoformat(stamp.replace("Z", "+00:00")) > started:
            return True, offset
    return False, offset + len(complete)


def _nothing_running(hook: dict[str, Any]) -> bool:
    tasks = hook.get("background_tasks")
    if not isinstance(tasks, list) or hook.get("session_crons"):
        return False
    return all(isinstance(t, dict) and t.get("status") in FINISHED_STATUSES for t in tasks)


def _may_fire(state: dict[str, Any], settings: dict[str, Any]) -> bool:
    # The last wake started no wave and the user has not spoken since: waking
    # again would repeat forever without reaching maxWaves.
    if state.get("fired_waves") == state["waves"]:
        return False
    # Nothing is running, so a wave still marked active was interrupted. Wake
    # once to finish it, even at the wave limit.
    return state["active_wave"] is not None or state["waves"] < settings["maxWaves"]


def wake_message(workdir: Path, session_id: str) -> str:
    wave = shlex.join(
        ["python3", str(SCRIPTS / "idle_wave.py"), "candidates",
         "--workdir", str(workdir), "--session", session_id]
    )
    return (
        "Build Loop idle check: the user turned on idleNextMove in this repository.\n"
        f"Follow {REFERENCE}\n"
        f"Run: {wave}\n"
        "Do nothing if no item is ready or the user has spoken since. Never push, merge, deploy or delete."
    )


def _host_is_busy(workdir: Path) -> bool:
    sys.path.insert(0, str(SCRIPTS))
    try:
        with contextlib.redirect_stderr(io.StringIO()):
            import autonomy_supervisor as supervisor

            # No worker of ours is running yet, so ask about admitting the first
            # one. Subagents run on the provider, so the supervisor still admits
            # one when CPU load is the only pressure.
            signals = {**supervisor.host_signals(workdir), "current_concurrency": 0,
                       "max_concurrency": 1, "execution_location": "cloud"}
            return supervisor.backpressure_action(signals)["action"] == "pause_new_work"
    finally:
        sys.path.remove(str(SCRIPTS))


def _worth_waking(workdir: Path, session_id: str) -> bool:
    sys.path.insert(0, str(SCRIPTS))
    try:
        with contextlib.redirect_stderr(io.StringIO()):
            import idle_wave

            return idle_wave.worth_waking(workdir, session_id)
    finally:
        sys.path.remove(str(SCRIPTS))


def _wait(workdir: Path, hook: dict[str, Any], idle_seconds: float | None, poll_seconds: float) -> int:
    started = datetime.now(timezone.utc)
    parent = os.getppid()
    session_id = hook.get("session_id")
    transcript_value = hook.get("transcript_path")
    if not isinstance(session_id, str) or not session_id:
        return 0
    settings = load_settings(workdir)
    state = read_session(workdir, session_id) if settings["enabled"] else None
    if (
        state is None
        or not isinstance(transcript_value, str) or not transcript_value
        or not _nothing_running(hook)
        or not _may_fire(state, settings)
    ):
        # This Stop still supersedes any older timer.
        if _state_path(workdir, session_id).exists():
            update_session(workdir, session_id, lambda s: {**s, "timer_id": ""})
        return 0

    transcript = Path(transcript_value)
    offset = _line_start(transcript)
    timer_id = os.urandom(16).hex()
    update_session(workdir, session_id, lambda s: {**s, "timer_id": timer_id})
    begun = time.monotonic()
    deadline = begun + (settings["idleSeconds"] if idle_seconds is None else idle_seconds)

    def still_idle() -> bool:
        nonlocal offset
        if os.getppid() != parent or _halted(workdir) or not _config_settings(workdir)["enabled"]:
            return False
        if read_session(workdir, session_id)["timer_id"] != timer_id:
            return False
        used, offset = _activity(transcript, offset, started)
        return not used

    def idle_until(moment: float) -> bool:
        while (remaining := moment - time.monotonic()) > 0:
            time.sleep(min(poll_seconds, remaining))
            if not still_idle():
                return False
        return still_idle()

    if not idle_until(deadline):
        return 0
    # A busy host postpones the wake instead of losing it.
    while _host_is_busy(workdir):
        retry = time.monotonic() + max(poll_seconds, min(HOST_RETRY_SECONDS, poll_seconds * 10))
        if retry - begun > LATEST_WAKE_SECONDS or not idle_until(retry):
            return 0

    settings = load_settings(workdir)
    if not settings["enabled"] or not still_idle():
        return 0
    if not _worth_waking(workdir, session_id):
        return 0
    message = wake_message(workdir, session_id)
    if not still_idle():
        return 0

    won = False

    def claim(current: dict[str, Any]) -> dict[str, Any]:
        nonlocal won
        if current["timer_id"] != timer_id or _halted(workdir) or not _may_fire(current, settings):
            return current
        won = True
        return {**current, "timer_id": "", "last_fired_at": _now(), "fired_waves": current["waves"]}

    update_session(workdir, session_id, claim)
    if not won:
        return 0
    print(message, file=sys.stderr)
    return 2


def _cancel(workdir: Path, hook: dict[str, Any]) -> None:
    session_id = hook.get("session_id")
    if not isinstance(session_id, str) or not session_id:
        return
    if not _config_settings(workdir)["enabled"] or not _state_path(workdir, session_id).exists():
        return
    prompt = hook.get("prompt")
    while isinstance(prompt, str) and (reminder := REMINDER.match(prompt)):
        prompt = prompt[reminder.end():]
    automated = not isinstance(prompt, str) or prompt.lstrip().startswith(AUTOMATED_PREFIXES)
    reset = {} if automated else {"waves": 0, "last_user_at": _now(), "fired_waves": None, "waits": 0}
    update_session(workdir, session_id, lambda s: {**s, "timer_id": "", **reset})


def set_enabled(workdir: Path, value: bool) -> None:
    """Set autonomy.idleNextMove.enabled, keeping every other key."""
    sys.path.insert(0, str(SCRIPTS))
    from atomic_io import LockedFile, atomic_write_text

    path = _config_path(workdir).resolve()
    with LockedFile(path):
        config = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
        node = config
        for key in ("autonomy", "idleNextMove"):
            if not isinstance(node, dict):
                break
            node = node.setdefault(key, {})
        if not isinstance(node, dict):
            raise ValueError("config.json, autonomy and autonomy.idleNextMove must be objects")
        node["enabled"] = value
        atomic_write_text(path, json.dumps(config, indent=2, ensure_ascii=False) + "\n")


def _exit_quietly(signum: int, frame: Any) -> None:
    raise SystemExit(0)


def main(argv: list[str] | None = None, *, idle_seconds: float | None = None,
         poll_seconds: float = POLL_SECONDS) -> int:
    argv = sys.argv[1:] if argv is None else argv
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("command", choices=["wait", "cancel", "status", "enable", "disable"])
    parser.add_argument("--workdir")
    parser.add_argument("--session")
    hooked = argv[:1] in (["wait"], ["cancel"])
    try:
        args = parser.parse_args(argv)
    except SystemExit:
        if hooked:  # argparse exits 2, which would wake the session
            return 0
        raise

    if hooked:
        try:
            for name in ("SIGTERM", "SIGINT", "SIGHUP"):
                signal.signal(getattr(signal, name), _exit_quietly)
            hook = json.load(sys.stdin)
            root = args.workdir or os.environ.get("CLAUDE_PROJECT_DIR") or hook.get("cwd")
            if not root:
                return 0
            workdir = Path(root).resolve()
            if args.command == "cancel":
                _cancel(workdir, hook)
                return 0
            if not _config_settings(workdir)["enabled"]:
                return 0
            return _wait(workdir, hook, idle_seconds, poll_seconds)
        except Exception:  # noqa: BLE001 - a false wake is worse than a missed one
            return 0

    workdir = Path(args.workdir or os.environ.get("CLAUDE_PROJECT_DIR") or os.getcwd()).resolve()
    if args.command == "status" and not args.session:
        parser.error("status requires --session")
    try:
        if args.command == "status":
            report = {"settings": load_settings(workdir), "state": read_session(workdir, args.session)}
        else:
            set_enabled(workdir, args.command == "enable")
            report = {"settings": load_settings(workdir)}
    except (OSError, ValueError) as exc:
        print(f"idle_watch {args.command} failed, nothing changed: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(report, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
