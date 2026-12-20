#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Tyrone Ross, Jr
# SPDX-License-Identifier: Apache-2.0
# capability:
#   purpose: Validate independent checks and summarize verification blockers.
#   application: validation
#   status: active
"""Run explicit independent checks before dependent verification, or inspect a log."""
from __future__ import annotations

import argparse
import asyncio
import json
import math
import os
from pathlib import Path
import re
import signal
import sys
import tempfile
import time

# Diagnostic hints only. Exit codes are authoritative. Never execute log text.
SIGNAL = re.compile(r"^(?:FAIL(?:ED)?(?:\b|:)|fatal:|error(?:\[|:)|not ok\b|AssertionError:)"
                    r"|: REFUSED\b|does not parse —|##\[error\]|NEWLY-RED:", re.I)
# gh run view --log-failed prefixes records with job, step and UTC time.
ACTIONS_PREFIX = re.compile(
    r"^(?:[^\t]*\t[^\t]*\t)?\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?Z +"
)
LIMIT = 12


def diagnose(path: Path) -> dict:
    """Bound the returned context, including when a tool emits a huge single line."""
    hints = []
    count = 0
    tail = ""
    with path.open("rb") as stream:
        line = 0
        while chunk := stream.readline(16384):
            line += 1
            text = ACTIONS_PREFIX.sub("", chunk.decode(errors="replace")).strip()
            while not chunk.endswith(b"\n"):
                chunk = stream.readline(16384)
                if not chunk:
                    break
            if text:
                tail = text[:320]
            if SIGNAL.search(text) and not re.match(r"^(?:ok\s|Failed:\s*0$)", text, re.I):
                count += 1
                if len(hints) < LIMIT:
                    hints.append({"line": line, "text": text[:320]})
    if path.stat().st_size <= 1024:
        return {"complete_output": path.read_bytes().decode(errors="replace"),
                "log": str(path), "authoritative": False}
    return {"log": str(path), "signals": hints, "additional": count-len(hints),
            "last_line": tail, "authoritative": False}


async def check(label, argv, root, timeout):
    path = root / (label + ".log")
    started = time.monotonic()
    code = None
    with path.open("xb") as log:
        try:
            child = await asyncio.create_subprocess_exec(
                *argv, stdout=log, stderr=log, stdin=asyncio.subprocess.DEVNULL,
                start_new_session=os.name == "posix")
        except OSError as exc:
            log.write(str(exc).encode())
            state = "launch_error"
        else:
            try:
                code = await asyncio.wait_for(child.wait(), timeout)
                state = "passed" if code == 0 else "failed"
            except (asyncio.TimeoutError, asyncio.CancelledError) as exc:
                try:
                    if os.name == "posix":
                        os.killpg(child.pid, signal.SIGKILL)
                    else:
                        child.kill()
                except ProcessLookupError:
                    pass
                await child.wait()
                if isinstance(exc, asyncio.CancelledError):
                    raise
                state = "timeout"
    row = dict(label=label, state=state, exit=code, seconds=round(time.monotonic()-started, 3))
    if state == "passed":
        path.unlink()
    else:
        row["diagnostic"] = diagnose(path)
    return row


async def execute(groups, jobs, timeout):
    started = time.monotonic()
    root = Path(tempfile.mkdtemp(prefix="bl-checks-"))
    loop = asyncio.get_running_loop()
    owner = asyncio.current_task()
    if os.name == "posix":
        for sig in (signal.SIGTERM, signal.SIGINT):
            loop.add_signal_handler(sig, owner.cancel)
    limit = asyncio.Semaphore(jobs)

    async def run(item):
        async with limit:
            return await check(*item, root, timeout)

    rows = []
    for phase in groups:
        if any(r["state"] != "passed" for r in rows):
            rows.extend(dict(label=name, state="deferred") for name, _ in phase)
        else:
            rows.extend(await asyncio.gather(*(run(item) for item in phase)))
    passed = all(r["state"] == "passed" for r in rows)
    if passed:
        root.rmdir()
    return dict(passed=passed, checks=rows, elapsed_seconds=round(time.monotonic()-started, 3),
                launched=sum(r["state"] != "deferred" for r in rows))


def main(argv):
    parser = argparse.ArgumentParser(description=__doc__, usage=(
        "%(prog)s [--jobs N] [--timeout SECONDS] --quick LABEL PROGRAM [ARGS...] "
        "[--quick ...] [--verify LABEL PROGRAM ...] | --inspect LOG"))
    parser.add_argument("--inspect", type=Path)
    parser.add_argument("--jobs", type=int, default=1, help="Independent commands allowed at once")
    parser.add_argument("--timeout", type=float, help="Safety deadline per command, in seconds")
    flags = ("--quick", "--verify")
    stops = [i for i, word in enumerate(argv) if word in flags] + [len(argv)]
    options = parser.parse_args(argv[:stops[0]])
    if options.inspect:
        if len(stops) != 1 or not options.inspect.is_file():
            parser.error("inspect one existing log without commands")
        print(json.dumps(diagnose(options.inspect)))
        return 0
    if options.jobs < 1 or (options.timeout is not None and
                            (not math.isfinite(options.timeout) or options.timeout <= 0)):
        parser.error("jobs and timeout must be positive and finite")
    groups = ([], [])
    seen = set()
    labels = set()
    for i, end in zip(stops, stops[1:]):
        if end-i < 3:
            parser.error("each check needs a unique label and a program")
        label = argv[i+1]
        if not re.fullmatch(r"[a-z][a-z0-9_-]{0,62}", label) or label in labels:
            parser.error("use unique lowercase labels")
        labels.add(label)
        invocation = tuple(argv[i+2:end])
        if invocation in seen:
            parser.error("duplicate command in a single batch")
        seen.add(invocation)
        groups[flags.index(argv[i])].append((label, argv[i+2:end]))
    if not seen:
        parser.error("provide checks or --inspect LOG")
    try:
        result = asyncio.run(execute(groups, min(options.jobs, len(seen)), options.timeout))
    except (KeyboardInterrupt, asyncio.CancelledError):
        print("Verification interrupted", file=sys.stderr)
        return 130
    print(json.dumps(result))
    return int(not result["passed"])


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
