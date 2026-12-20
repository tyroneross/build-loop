#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2025-2026 Tyrone Ross, Jr <46267523+tyroneross@users.noreply.github.com>
# SPDX-License-Identifier: Apache-2.0
"""Run a verification command on another machine against a committed snapshot.

    python3 scripts/remote_verify.py --host mac-studio -- cargo test -q --workspace

Why: on 2026-12-14 the Rust hook tests failed in 3 of 5 runs on a Mac at load
average ~300; the first run on a 30-core Mac at load 8 passed in 1.75 s. A loaded
machine is a poor judge of a timing-sensitive suite. Two later runs that day hung
for hours on the host, so the remote command has a time limit (--timeout, 600 s).

Contract:
  - Ships `git archive <rev>` only. Uncommitted changes are NOT tested; the JSON
    result reports `dirty` so the caller cannot mistake it for a tree check.
  - Works in a fresh scratch directory on the host and removes it afterwards
    (keep it with --keep).
  - Exit code is the remote command's. Exit 75 means the host was not reached
    or the snapshot did not arrive: nothing ran, so run the command locally.
  - Host comes from --host, then $BUILD_LOOP_REMOTE_HOST, then
    `remoteCompute.host` in .build-loop/config.json. No host: exit 75.
  - Exit 124 means the command passed --timeout seconds. Its processes on the
    host are stopped and the scratch directory removed. A hang is not a pass.
"""
from __future__ import annotations

import argparse
import json
import re
import os
import shlex
import subprocess
import sys
import time
from pathlib import Path

UNREACHED = 75
TIMED_OUT = 124
# UseKeychain=no: the owner rule forbids ssh searching the macOS Keychain.
SSH = ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=5", "-o", "UseKeychain=no"]


def resolve_host(arg: str | None, repo: Path, env=os.environ) -> str | None:
    if arg:
        return arg
    if env.get("BUILD_LOOP_REMOTE_HOST"):
        return env["BUILD_LOOP_REMOTE_HOST"]
    try:
        cfg = json.loads((repo / ".build-loop/config.json").read_text())
        return (cfg.get("remoteCompute") or {}).get("host") or None
    except (OSError, ValueError, AttributeError):
        return None


def remote_dir(repo: Path, sha: str) -> str:
    return f"/tmp/bl-remote-{repo.name}-{sha[:12]}-{os.getpid()}"


def remote_script(directory: str, command: list[str], keep: bool) -> str:
    """Shell text run on the host. Cargo's and Homebrew's tool dirs join PATH.

    Homebrew's unversioned python3 comes first: macOS ships 3.9, which lacks tomllib.
    No glob, because the host's login shell may be zsh, which aborts on no match.
    """
    d = shlex.quote(directory)
    tools = ('for p in "$HOME/.cargo/bin" /opt/homebrew/bin $(find /opt/homebrew/opt -maxdepth 1 '
             "-name 'python@3*' 2>/dev/null | sort -V | sed 's|$|/libexec/bin|'); "
             'do [ -d "$p" ] && PATH="$p:$PATH"; done; export PATH')
    run = f'cd {d} && {{ {tools}; {shlex.join(command)}; }}'
    return run if keep else f"{run}; rc=$?; rm -rf {d}; exit $rc"


def git(repo: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--host")
    ap.add_argument("--repo", default=".")
    ap.add_argument("--rev", default="HEAD")
    ap.add_argument("--path", action="append", default=[], help="limit the snapshot to these paths")
    ap.add_argument("--keep", action="store_true", help="leave the scratch directory on the host")
    ap.add_argument("--timeout", type=float, default=600.0,
                    help="seconds the remote command may run (default 600)")
    ap.add_argument("command", nargs=argparse.REMAINDER)
    args = ap.parse_args(argv)
    command = args.command[1:] if args.command[:1] == ["--"] else args.command
    if not command:
        ap.error("give the command after --")
    repo = Path(args.repo).resolve()
    result = {"host": None, "rev": None, "dirty": None, "returncode": UNREACHED, "ran": False}

    def finish(reason: str | None = None) -> int:
        if reason:
            result["reason"] = reason
        print(json.dumps(result), file=sys.stderr)
        return result["returncode"]

    host = resolve_host(args.host, repo)
    if not host:
        return finish("no remote host configured")
    result["host"] = host
    sha = git(repo, "rev-parse", "--verify", f"{args.rev}^{{commit}}")
    if sha.returncode != 0:
        return finish(f"cannot resolve {args.rev}")
    result["rev"] = sha.stdout.strip()
    result["dirty"] = bool(git(repo, "status", "--porcelain", "--untracked-files=no").stdout.strip())
    directory = remote_dir(repo, result["rev"])
    d = shlex.quote(directory)
    archive = subprocess.Popen(["git", "-C", str(repo), "archive", result["rev"], *args.path],
                               stdout=subprocess.PIPE)
    try:
        unpack_rc = subprocess.run([*SSH, host, f"rm -rf {d} && mkdir -p {d} && tar -x -C {d}"],
                                   stdin=archive.stdout, timeout=120).returncode
    except subprocess.TimeoutExpired:
        archive.kill()
        unpack_rc = 1
    archive.stdout.close()
    if archive.wait() != 0 or unpack_rc != 0:
        return finish("snapshot did not reach the host")
    started = time.monotonic()
    try:
        # -tt: stopping the local ssh hangs up the remote terminal and its processes.
        run = subprocess.run([*SSH, "-tt", host, remote_script(directory, command, args.keep)],
                             stdin=subprocess.DEVNULL, timeout=args.timeout)
    except subprocess.TimeoutExpired:
        # Keep the path out of the cleanup shell's argv. Linux pkill -f can
        # otherwise kill that shell before it removes the scratch directory.
        pattern = shlex.quote("^" + re.escape(directory) + "/")
        cleanup = f"pkill -9 -f {pattern} || test $? -eq 1 || exit 1\n"
        if not args.keep:
            cleanup += f"rm -rf {d}\n"
        try:
            subprocess.run([*SSH, host, "sh -s"], input=cleanup, text=True,
                           capture_output=True, timeout=30, check=True)
        except (subprocess.TimeoutExpired, subprocess.CalledProcessError):
            result["cleanup"] = f"not confirmed; remove {directory} on the host"
        result.update(ran=True, returncode=TIMED_OUT, seconds=round(time.monotonic() - started, 1))
        return finish(f"timed out after {args.timeout:g} s; a hang is not a pass")
    result.update(ran=True, returncode=run.returncode, seconds=round(time.monotonic() - started, 1))
    if run.returncode == 255:
        result.update(ran=False, returncode=UNREACHED)
        return finish("ssh failed while running the command")
    return finish()


if __name__ == "__main__":
    sys.exit(main())
