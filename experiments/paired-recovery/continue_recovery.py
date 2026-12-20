# SPDX-License-Identifier: Apache-2.0
"""Resume saved functional repairs. Only --live authorizes one additional request per defect."""
import argparse
import ast
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import time

from recovery import TASK, score
from trial import call

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1] / "scripts"))
from review_preflight import constant_conditions


def advance(row, request=None):
    """Do not spend a retry on an already clean candidate or an exhausted attempt."""
    result = {**row, "requests": 0}
    try:
        expr = row["expression"]
        if score(expr):
            return dict(result, next="functional_repair_required")
        if not constant_conditions(ast.parse(expr, mode="eval")):
            return dict(result, next="independent_review")
        if row["revision"] >= 3:
            return dict(result, next="stop_budget")
        if request is None:
            return dict(result, next="repair_available")
        prompt = (TASK + "\nSimplify the following candidate. Preserve behavior.\n" +
                  expr + "\nReturn only the replacement expression, without explanation.")
        start = time.monotonic()
        result = dict(arm=row["arm"], revision=3, requests=1)
        try:
            result.update(request(prompt, "sonnet"))
        finally:
            result["seconds"] = round(time.monotonic() - start, 3)
        new = result["expression"]
        errors = score(new)
        result["failures"] = len(errors)
        if errors:
            return dict(result, next="stop_regression")
        if constant_conditions(ast.parse(new, mode="eval")):
            return dict(result, next="stop_no_progress")
        return dict(result, next="independent_review")
    except (OSError, subprocess.SubprocessError, ValueError, SyntaxError, KeyError,
            TypeError, RecursionError) as exc:
        return dict(result, error=type(exc).__name__, next="stop_error")


def resume(row, request, directory):
    """Reserve before dispatch. An interrupted call is uncertain, never retried blindly."""
    ready = advance(row)
    if ready["next"] != "repair_available":
        return ready
    digest = hashlib.sha256(json.dumps(row, sort_keys=True).encode())
    for source in (Path(__file__), HERE / "trial.py", HERE / "recovery.py",
                   HERE.parents[1] / "scripts/review_preflight.py"):
        digest.update(source.read_bytes())
    key = digest.hexdigest()
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    reservation = directory / (key + ".pending")
    saved = directory / (key + ".json")
    if saved.exists():
        result = json.loads(saved.read_text())
        return dict(result, requests=0, resumed=True)
    try:
        reservation.touch(mode=0o600, exist_ok=False)
    except FileExistsError:
        return dict(ready, next="reconcile_pending", checkpoint=key)
    # A competing caller may have published between the initial read and
    # exclusive creation. In that case this reservation belongs to us.
    if saved.exists():
        reservation.unlink()
        return dict(json.loads(saved.read_text()), requests=0, resumed=True)
    result = advance(row, request)
    with reservation.open("w") as stream:
        json.dump(result, stream)
        stream.flush()
        os.fsync(stream.fileno())
    os.replace(reservation, saved)
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("machine", choices=("book", "studio"))
    parser.add_argument("--live", action="store_true", help="Use Sonnet for eligible retries")
    args = parser.parse_args()
    directory = Path.home() / ".local/state/build-loop/paired-recovery" / args.machine
    rows = json.loads((HERE / "results.json").read_text())[args.machine]
    pending = False
    for row in rows:
        result = resume(row, call, directory) if args.live else advance(row)
        print(json.dumps(result), flush=True)
        pending |= result["next"] != "independent_review"
    sys.exit(int(pending))
