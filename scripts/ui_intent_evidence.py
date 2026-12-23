# SPDX-FileCopyrightText: 2026 Tyrone Ross, Jr
# SPDX-License-Identifier: Apache-2.0
"""Check a host's UI observations against the current checkout without executing app code."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path


def _text(item: dict, key: str) -> str:
    value = item.get(key)
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"missing or invalid {key}")
    return value


def _rows(data: dict, key: str) -> list[dict]:
    rows = data.get(key)
    if not isinstance(rows, list) or not rows or not all(isinstance(r, dict) for r in rows):
        raise ValueError(f"missing or invalid {key}")
    return rows


def _validate_inputs(root: Path, inputs: list[dict]) -> None:
    for item in inputs:
        name = Path(_text(item, "path"))
        path = root / name
        if (name.is_absolute() or ".." in name.parts or path.resolve() != path
                or not path.is_file()):
            raise ValueError(f"missing or unsafe input: {name}")
        digest = hashlib.sha256()
        with path.open("rb") as source:
            for chunk in iter(lambda: source.read(65536), b""):
                digest.update(chunk)
        if digest.hexdigest() != _text(item, "sha256"):
            raise ValueError(f"stale input: {name}")


def review(root: Path, evidence: Path) -> dict:
    data = json.loads(evidence.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or data.get("schema") != "rosslabs.ui-evidence.v1":
        raise ValueError("expected rosslabs.ui-evidence.v1")
    _text(data, "goal")
    inputs = _rows(data, "inputs")
    _validate_inputs(root.resolve(strict=True), inputs)
    checks = _rows(data, "checks")
    required = []
    seen = set()
    for item in checks:
        kind = _text(item, "kind")
        key = (_text(item, "subject"), kind)
        if key in seen:
            raise ValueError(f"duplicate check: {key}")
        seen.add(key)
        _text(item, "source")
        status = _text(item, "status")
        if type(item.get("required")) is not bool or status not in ("match", "drift", "unverified"):
            raise ValueError(f"{kind}: invalid required flag or status")
        if status != "unverified":
            values = [item.get(key) for key in ("expected", "actual")]
            if any(v is None or (isinstance(v, str) and not v.strip()) for v in values):
                raise ValueError(f"{kind}: missing expected or actual")
            expected, actual = [json.dumps(v, sort_keys=True, allow_nan=False) for v in values]
            if (expected == actual) != (status == "match"):
                raise ValueError(f"{kind}: observation contradicts status")
        if item["required"]:
            required.append(status)
    if not required:
        raise ValueError("no required checks")
    verdict = "unverified" if "unverified" in required else "drift" if "drift" in required else "match"
    if data.get("status") != verdict:
        raise ValueError("summary contradicts required checks")
    coverage = {state: sum(c["status"] == state for c in checks)
                for state in ("match", "drift", "unverified")}
    return {"verdict": verdict, "required": len(required), "inputs": len(inputs),
            "coverage": coverage, "checks": checks}
