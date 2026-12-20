#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Tyrone Ross, Jr <46267523+tyroneross@users.noreply.github.com>
# SPDX-License-Identifier: Apache-2.0
# capability:
#   purpose: Validate the approved North Star, mirrors and revision history.
#   application: validation
#   status: active
"""Validate the approved statement, mirrors and append-only revision record."""
import hashlib
import re
import subprocess
import sys
from pathlib import Path

root = Path(__file__).resolve().parents[1]
history = "docs/NORTH-STAR-HISTORY.md"


def check(base=None):
    star = (root / "NORTH_STAR.md").read_bytes()
    log = (root / history).read_text(encoding="utf-8")
    statement = next(line for line in star.decode().splitlines() if line.startswith("**"))
    for name in ("README.md", "ROADMAP.md"):
        if statement not in (root / name).read_text(encoding="utf-8").splitlines():
            raise SystemExit(f"{name} must reproduce the canonical statement")
    entries = re.split(r"^## v(?=\d+ )", log, flags=re.M)[1:]
    if not entries or not all(f"**{field}**" in entries[-1] for field in ("Authority", "Change", "Reason")):
        raise SystemExit("Record authority, change and reason for this revision")
    if not entries[-1].rstrip().endswith("SHA-256 " + chr(96) + hashlib.sha256(star).hexdigest() + chr(96)):
        raise SystemExit("North Star changed without a matching history entry")
    if base and base.strip("0"):
        def prior(path):
            return subprocess.run(["git", "show", f"{base}:{path}"], cwd=root,
                                  stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, check=False)
        subprocess.run(["git", "cat-file", "-e", f"{base}^{{commit}}"], cwd=root, check=True)
        before = prior(history)
        if not before.returncode:
            old = before.stdout.decode()
            if not log.startswith(old):
                raise SystemExit("Keep all previous North Star entries unchanged")
            if prior("NORTH_STAR.md").stdout != star and not re.search(r"^## v\d+ ", log[len(old):], re.M):
                raise SystemExit("Append a revision for every North Star edit")
    print("North Star and mirrors verified", hashlib.sha256(star).hexdigest())


if __name__ == "__main__":
    check(sys.argv[1] if len(sys.argv) > 1 else None)
