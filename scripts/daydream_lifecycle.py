#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Report recurring Daydream drafts and explicitly recorded deployment evidence.

Record a receipt with --root DIR record ID STAGE --evidence FILE. A measured
receipt uses a comparison JSON with a named cohort and before/after arms.
Each arm counts failing opportunities and all opportunities, with optional
totals for tokens, work_seconds, latency_ms and storage_bytes. Supply token_method
when reporting tokens. These observations neither authorize nor activate changes.
"""
import argparse
import hashlib
import json
import math
import os
import re
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

from atomic_io import LockedFile, atomic_write_bytes
from daydream import read_bounded

NEXT = {
    "draft": {"implemented", "rejected"},
    "implemented": {"adopted", "rolled_back", "rejected"},
    "adopted": {"verified", "rolled_back"},
    "verified": {"measured", "rolled_back"},
    "measured": {"measured", "rolled_back"},
    "rejected": {"implemented"},
    "rolled_back": {"implemented"},
}
LIMIT = 8_000_000


def digest(data):
    return hashlib.sha256(data).hexdigest()


def comparison(data):
    """Compare exposure-adjusted rates without claiming causal savings."""
    cohort = data["cohort"]
    if not isinstance(cohort, str) or not cohort.strip():
        raise ValueError("A matched cohort label is required")
    arms = [data["before"], data["after"]]
    for arm in arms:
        failures, n = arm["failures"], arm["opportunities"]
        if type(failures) is not int or type(n) is not int or not 0 <= failures <= n or not n:
            raise ValueError("Expected positive opportunities and a valid failing subset")
    result = {"cohort": cohort, "opportunities": [arm["opportunities"] for arm in arms]}
    for metric in ("failures", "tokens", "work_seconds", "latency_ms", "storage_bytes"):
        if not any(metric in arm for arm in arms):
            continue
        if metric == "tokens":
            if not isinstance(data.get("token_method"), str) or not data["token_method"].strip():
                raise ValueError("Token comparison requires token_method")
            result["token_method"] = data["token_method"]
        rates = []
        for arm in arms:
            total = arm.get(metric)
            if type(total) not in (int, float) or not math.isfinite(total) or total < 0:
                raise ValueError(f"Invalid or unpaired total for {metric}")
            rates.append(total / arm["opportunities"])
        key = "recurrence_rate" if metric == "failures" else metric + "_per_opportunity"
        result[key] = {"before": rates[0], "after": rates[1], "delta": rates[1] - rates[0]}
    return result


def inventory(root):
    proposals, gaps = {}, []
    paths = sorted(root.glob("*/drafts/*.json")) + sorted(root.glob("*/drafts/*/draft.json"))
    for path in paths:
        if path.name == "receipt.json" or (path.parent / "INCOMPLETE").exists():
            continue
        try:
            raw = read_bounded(path, root, LIMIT)
            draft = json.loads(raw)
            if not isinstance(draft, dict):
                raise ValueError("Invalid draft")
            if "fixture" in draft and not any(k in draft for k in ("id", "finding_id", "rule")):
                continue
            ids = draft.get("id") or draft.get("finding_id") or draft.get("extends") or path.stem
            ids = ids if isinstance(ids, list) else [ids]
            if not ids or not all(isinstance(i, str) and re.fullmatch(r"[\w.:-]{1,160}", i) for i in ids):
                raise ValueError("Invalid proposal identifier")
            for name in set(ids):
                proposals.setdefault(name, []).append({"file": str(path.relative_to(root)), "sha256": digest(raw)})
        except (ValueError, OSError) as exc:
            gaps.append({"file": str(path.relative_to(root)), "reason": type(exc).__name__})
    return proposals, gaps


def history(root):
    path = root / "lifecycle.json"
    if not path.exists():
        return {}
    return json.loads(read_bounded(path, root, LIMIT))


def record(root, name, stage, evidence):
    path = root / "lifecycle.json"
    evidence = evidence.absolute()
    if evidence == path:
        raise ValueError("Receipt cannot cite itself")
    raw = read_bounded(evidence, evidence.parent, LIMIT)
    if not raw.strip():
        raise ValueError("Empty evidence")
    event = {"stage": stage, "path": str(evidence), "sha256": digest(raw)}
    if stage == "measured":
        event["comparison"] = comparison(json.loads(raw))
    with LockedFile(path):
        proposals, _ = inventory(root)
        if name not in proposals:
            raise ValueError("Unknown proposal")
        events = history(root)
        trail = events.setdefault(name, [])
        event["draft_hashes"] = sorted({item["sha256"] for item in proposals[name]})
        if trail and all(trail[-1].get(k) == v for k, v in event.items()):
            return
        prior = trail[-1]["stage"] if trail else "draft"
        if stage not in NEXT[prior]:
            raise ValueError(f"Invalid transition from {prior} to {stage}")
        trail.append(dict(event, recorded_at=datetime.now(timezone.utc).isoformat()))
        content = json.dumps(events, sort_keys=True, indent=2).encode()
        if len(content) > LIMIT:
            raise ValueError("Lifecycle history exceeds read budget")
        atomic_write_bytes(path, content, mode=0o600)


def report(root):
    proposals, gaps = inventory(root)
    events = history(root)
    rows = []
    for name in sorted(set(proposals) | set(events)):
        trail = events.get(name, [])
        drafts = proposals.get(name, [])
        stage = trail[-1]["stage"] if trail else "draft"
        row = {"id": name, "stage": stage, "drafts": drafts, "history": trail}
        if trail:
            row["drafts_changed"] = sorted({item["sha256"] for item in drafts}) != trail[-1]["draft_hashes"]
        rows.append(row)
    return {"schema": "build-loop.daydream-lifecycle.v1", "observational_only": True,
            "counts": dict(Counter(row["stage"] for row in rows)), "proposals": rows,
            "gaps": gaps, "untracked_receipts": sum(not r["history"] for r in rows)}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--output", type=Path)
    command = parser.add_subparsers().add_parser("record")
    command.add_argument("proposal")
    command.add_argument("stage", choices=sorted(set(NEXT) - {"draft"}))
    command.add_argument("--evidence", type=Path, required=True)
    args = parser.parse_args(argv)
    root = args.root.resolve()
    if not root.is_dir():
        parser.error("Missing recurring directory")
    try:
        if hasattr(args, "proposal"):
            record(root, args.proposal, args.stage, args.evidence)
        output = json.dumps(report(root), indent=2) + "\n"
        if args.output:
            with open(args.output, "x", opener=lambda path, flags: os.open(path, flags, 0o600)) as handle:
                handle.write(output)
        else:
            print(output, end="")
    except (OSError, ValueError, KeyError, TypeError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
