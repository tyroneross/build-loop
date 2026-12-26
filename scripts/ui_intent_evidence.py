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


def _unique_object(pairs):
    result = {}
    for name, value in pairs:
        if name in result:
            raise ValueError(f"duplicate JSON field: {name}")
        result[name] = value
    return result


def _read(path: Path, schema: str, digest: str | None = None) -> dict:
    raw = path.read_bytes()
    if digest is not None and hashlib.sha256(raw).hexdigest() != digest:
        raise ValueError("contract differs from planning digest")
    data = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique_object)
    if not isinstance(data, dict) or data.get("schema") != schema:
        raise ValueError(f"expected {schema}")
    return data


def _json(value) -> str:
    # JSON booleans and numbers compare equal in Python but are different bindings.
    return json.dumps(value, sort_keys=True, allow_nan=False)


def _value(row: dict, field: str) -> str:
    value = row.get(field)
    if value is None or (isinstance(value, str) and not value.strip()):
        raise ValueError(f"missing {field} for {row.get('kind')}")
    return _json(value)


def _key(row: dict) -> tuple[str, ...]:
    # Existing LSP rows use subject/kind/theme. Preserve explicit IDs when present.
    return (_text(row, "subject"), _text(row, "kind"),
            _text(row, "theme") if "theme" in row else "",
            _text(row, "id") if "id" in row else "", _json(row.get("context")))


def _index(rows: list[dict]) -> dict:
    indexed = {}
    ids = set()
    for row in rows:
        key = _key(row)
        if key in indexed:
            raise ValueError(f"duplicate check: {key}")
        if "id" in row:
            scoped_id = (row["id"], row.get("theme"), _json(row.get("context")))
            if scoped_id in ids:
                raise ValueError(f"duplicate check ID: {row['id']}")
            ids.add(scoped_id)
        _text(row, "source")
        if type(row.get("required")) is not bool:
            raise ValueError(f"invalid required flag: {key}")
        _value(row, "expected")
        indexed[key] = row
    return indexed


def load_contract(path: Path, digest: str) -> dict:
    """Read the same approved bytes during plan verification and acceptance."""
    if not digest:
        raise ValueError("missing planning digest")
    plan = _read(path, "rosslabs.ui-contract.v1", digest)
    _text(plan, "goal")
    _text(plan, "target")
    names = plan.get("inputs")
    if not isinstance(names, list) or not names:
        raise ValueError("missing contract inputs")
    for name in names:
        if not isinstance(name, str) or not name.strip():
            raise ValueError("invalid contract input")
        p = Path(name)
        if not p.parts or p.is_absolute() or ".." in p.parts or str(p) != name:
            raise ValueError(f"unsafe contract input: {name}")
    if len(set(names)) != len(names):
        raise ValueError("duplicate contract input")
    checks = _index(_rows(plan, "checks"))
    if not any(c["required"] for c in checks.values()):
        raise ValueError("no required checks")
    return plan


def _validate_inputs(root: Path, inputs: list[dict], expected: list[str]) -> None:
    names = [_text(item, "path") for item in inputs]
    if len(set(names)) != len(names) or set(names) != set(expected):
        raise ValueError("input paths differ from approved contract")
    for item in inputs:
        path = root / item["path"]
        if path.resolve() != path or not path.is_file():
            raise ValueError(f"missing or unsafe input: {item['path']}")
        digest = hashlib.sha256()
        with path.open("rb") as source:
            for chunk in iter(lambda: source.read(65536), b""):
                digest.update(chunk)
        if digest.hexdigest() != _text(item, "sha256"):
            raise ValueError(f"stale input: {item['path']}")


def _same_fields(plan: dict, item: dict, fields: tuple[str, ...]) -> None:
    for field in fields:
        if (field in plan) != (field in item) or _json(plan.get(field)) != _json(item.get(field)):
            raise ValueError(f"changed {field} for {plan.get('kind', 'review')}")


def review(root: Path, evidence: Path | None, contract: Path, digest: str, probe_identity: str | None) -> dict:
    plan = load_contract(contract, digest)
    try:
        if not evidence or not probe_identity:
            raise ValueError("missing UI evidence or current probe identity")
        return _compare(root, evidence, plan, digest, probe_identity)
    except (OSError, ValueError, RuntimeError) as exc:
        # Preserve the trusted denominator even when the entire submission is unusable.
        checks = [dict(row, status="unverified", actual=None, issue="invalid_evidence")
                  for row in plan["checks"]]
        return {"verdict": "unverified", "reason": str(exc), "target": plan["target"],
                "contract_sha256": digest, "required": sum(row["required"] for row in checks),
                "coverage": {"match": 0, "drift": 0, "unverified": len(checks)}, "checks": checks}


def _compare(root: Path, evidence: Path, plan: dict, digest: str, probe_identity: str) -> dict:
    data = _read(evidence, "rosslabs.ui-evidence.v1")
    for field, expected in (("contract_sha256", digest), ("identity", probe_identity),
                            ("goal", plan["goal"]), ("target", plan["target"])):
        if _text(data, field) != expected:
            raise ValueError(f"wrong {field} for this review")
    _same_fields(plan, data, ("build", "context", "platform", "run_id", "probe_version",
                              "mapping_sha256", "dictionary_sha256", "brief_sha256"))
    inputs = _rows(data, "inputs")
    _validate_inputs(root.resolve(strict=True), inputs, plan["inputs"])
    if "mapping" in plan:
        mapped = {item["path"]: item["sha256"] for item in inputs}
        if mapped.get(_text(plan, "mapping")) != _text(plan, "mapping_sha256"):
            raise ValueError("mapping input differs from approved mapping digest")
    supplied = data.get("checks")
    observed = _index([] if supplied == [] else _rows(data, "checks"))
    checks = []
    for obligation in plan["checks"]:
        key = _key(obligation)
        item = observed.pop(key, None)
        if item is None:
            checks.append(dict(obligation, status="unverified", actual=None, issue="missing_observation"))
            continue
        _same_fields(obligation, item, ("source", "required", "role", "probe", "context", "evidence"))
        if _value(item, "expected") != _value(obligation, "expected"):
            raise ValueError(f"changed expectation: {key}")
        status = _text(item, "status")
        if status != "unverified":
            match = _value(item, "actual") == _value(obligation, "expected")
            if status != ("match" if match else "drift"):
                raise ValueError(f"observation contradicts status: {key}")
        checks.append(item)
    if observed:
        raise ValueError(f"unexpected check: {next(iter(observed))}")
    required = [row["status"] for row in checks if row["required"]]
    verdict = "unverified" if "unverified" in required else "drift" if "drift" in required else "match"
    coverage = {state: sum(c["status"] == state for c in checks)
                for state in ("match", "drift", "unverified")}
    result = {"verdict": verdict, "required": len(required), "inputs": len(inputs),
              "contract_sha256": digest, "identity": probe_identity, "target": plan["target"],
              "coverage": coverage, "checks": checks}
    if data.get("status") != verdict:
        result.update(verdict="unverified", reason="summary contradicts required checks")
    return result
