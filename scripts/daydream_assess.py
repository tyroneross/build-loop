"""Prepare a fresh private review or validate reviewer decisions for Lab export."""
from __future__ import annotations

import argparse
from collections import Counter
from datetime import datetime
import json
import os
from pathlib import Path

from daydream import read_bounded
from daydream_review import build_review_packets, validate_assessment
from daydream_sessions import SCHEMA


def load(path):
    path = path.absolute()
    return json.loads(read_bounded(path, path.parent, 16_000_000))


def select(report, since, previous):
    if report.get("schema") != SCHEMA or report.get("observational_only") is not True:
        raise ValueError("Expected an observational session report")
    if since and since.tzinfo is None:
        raise ValueError("Use an explicit timezone for --since")
    seen = set()
    for path in previous:
        for segment in load(path)["segments"]:
            seen.update(segment["incident_ids"])
    selected = []
    skipped = Counter()
    for item in report["incidents"]:
        if item["incident_id"] in seen:
            skipped["duplicate"] += 1
            continue
        if since:
            try:
                stamp = datetime.fromisoformat(item["evidence"][0]["timestamp"].replace("Z", "+00:00"))
                if stamp <= since:
                    skipped["old"] += 1
                    continue
            except (KeyError, ValueError, TypeError, AttributeError, IndexError):
                skipped["unknown_time"] += 1
                continue
        selected.append(item)
        seen.add(item["incident_id"])
    return dict(report, incidents=selected, selection_skips=dict(skipped))


def assessed_report(report, packets, decisions):
    available = {packet["packet_id"]: packet for packet in packets["packets"]}
    reviews = []
    for decision in decisions:
        packet = available.pop(decision["packet_id"], None)
        if packet is None:
            raise ValueError("Unknown, stale or duplicate packet decision")
        reviews.append(validate_assessment(decision, packet))
    reviewed = {review["incident_id"] for review in reviews}
    eligible = {item["incident_id"]: item for item in report["incidents"]
                if item["signal"].endswith("_observed") or item["incident_id"] in reviewed}
    segments = []
    for segment in report["segments"]:
        items = [eligible[key] for key in segment["incident_ids"] if key in eligible]
        if not items:
            continue
        signals = Counter(item["signal"] for item in items if item["signal"].endswith("_observed"))
        segments.append(dict(segment, signals=dict(signals), incident_ids=[i["incident_id"] for i in items],
                             evidence=[ref for item in items for ref in item["evidence"]]))
    coverage = dict(report["coverage"])
    if packets["gaps"] or packets["truncated"] or available or report.get("selection_skips"):
        coverage.update(complete=False, gaps=coverage["gaps"] + packets["gaps"] +
                        [{"reason": "bounded_review", "unreviewed_packets": len(available),
                          "omitted": packets["omitted_candidates"], "excluded": report.get("selection_skips", {})}])
    return dict(schema=SCHEMA, observational_only=True, method=report["method"], documents=report["documents"],
                coverage=coverage, segments=segments, incidents=list(eligible.values()), assessments=reviews)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("sessions", type=Path)
    parser.add_argument("--since", type=datetime.fromisoformat)
    parser.add_argument("--previous-assessed", action="append", type=Path, default=[])
    parser.add_argument("--decisions", type=Path, help="JSON array of decisions for freshly reproduced packets")
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    try:
        report = select(load(args.sessions), args.since, args.previous_assessed)
        packets = build_review_packets(report, max_packets=12, max_chars=30000)
        result = assessed_report(report, packets, load(args.decisions)) if args.decisions else packets
        with open(args.output, "x", opener=lambda path, flags: os.open(path, flags, 0o600)) as stream:
            json.dump(result, stream, separators=(",", ":"))
    except (OSError, ValueError, TypeError, KeyError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
