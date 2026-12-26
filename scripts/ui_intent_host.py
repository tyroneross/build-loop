# SPDX-FileCopyrightText: 2026 Tyrone Ross, Jr
# SPDX-License-Identifier: Apache-2.0
"""Plan mapped UI work and translate a host measurement into reviewable evidence."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import subprocess
import sys

from ui_intent_evidence import _json, _text, _unique_object, _validate_inputs, load_contract, review


def _file(root, name):
    if not isinstance(name, str) or Path(name).is_absolute() or ".." in Path(name).parts:
        raise ValueError("unsafe app path")
    path = root / name
    if path.resolve() != path or not path.is_file() or str(Path(name)) != name:
        raise ValueError(f"missing or unsafe input: {name}")
    return path


def _load(raw):
    value = json.loads(raw, object_pairs_hook=_unique_object)
    if not isinstance(value, dict):
        raise ValueError("expected JSON object")
    return value


def _save(path, data):
    with path.open("x", encoding="utf-8") as stream:
        json.dump(data, stream, indent=2, sort_keys=True, allow_nan=False)
        stream.write("\n")
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _invoke(command, allowed):
    proc = subprocess.run(command, capture_output=True, timeout=30)
    if proc.returncode not in allowed:
        raise ValueError(f"tool failed ({proc.returncode}): {proc.stderr[:240].decode(errors='replace')}")
    return _load(proc.stdout)


def _planning(root, mapping, run, args):
    app = _load(mapping.read_bytes())
    content = {"mapping": app}
    if "contract" in app:
        content["component_contract"] = _load(_file(root, app["contract"]).read_bytes())
    # Executable paths are host options. Never accept commands from app data.
    brief = _invoke([sys.executable, "-I", "-B", args.designer, "--surface", "app",
                     "--goal", args.goal, "--audience", args.audience,
                     "--content", _json(content)], {0})
    _save(run / "brief.json", brief)
    if (getattr(args, "automatic", False) and brief.get("goal") == args.goal
            and "intent_checks" not in brief and "intent_unresolved" not in brief
            and brief.get("schema") == "rosslabs-designer.design-brief"):
        # Older Designer versions also omitted both fields on unsupported requests.
        # Verify clause support before treating absence as an intentional skip.
        control = _invoke([sys.executable, "-I", "-B", args.designer, "--surface", "app",
                           "--goal", "Build a search panel that opens with Command K",
                           "--audience", args.audience], {0})
        if control.get("intent_unresolved") != [] or not control.get("intent_checks"):
            raise ValueError("incompatible Designer, cannot verify a skipped request")
        return False
    if brief.get("goal") != args.goal or brief.get("intent_unresolved") != []:
        raise ValueError("unresolved intent or incompatible Designer, see brief.json")


def _evidence(root, run, plan, digest, before, measured, observation):
    if (measured.get("probe") != before["probe"] or
            measured.get("dependency_record") != before["dependency_record"]):
        raise ValueError(measured.get("issue", "probe or inputs changed during observation"))
    identity = _text(before["probe"], "identity")
    rows = measured["checks"]
    # Compare the relation to the recorded starting control. Keep raw selectors
    # in measurement.json so the evidence can be independently re-examined.
    for expected, row in zip(plan["checks"], rows, strict=True):
        if expected["kind"] == "focus.restore" and expected["expected"] == "previous-focus":
            if row["status"] != "unverified":
                origin = _text(observation, "previousFocus")
                if row["expected"] != origin:
                    raise ValueError("focus origin differs from resolver")
                row["expected"] = "previous-focus"
                if row["actual"] == origin:
                    row["actual"] = "previous-focus"
    record = before["dependency_record"]
    hashes = {v["path"]: v["sha256"] for v in record["entries"]}
    hashes[plan["inputs"][0]] = record["mapping_sha256"]
    data = dict(schema="rosslabs.ui-evidence.v1", target=plan["target"], goal=plan["goal"],
                contract_sha256=digest, identity=identity, status=measured["status"],
                checks=rows, inputs=[dict(path=k, sha256=v) for k, v in hashes.items()],
                brief_sha256=record["brief_sha256"],
                mapping_sha256=record["mapping_sha256"], dictionary_sha256=record["dictionary_sha256"])
    if observation.get("scope") == "gpui-test":
        data.update(scope="gpui-test", native_runtime="unverified",
                    binary_sha256=observation["binary_sha256"], driver_sha256=observation["driver_sha256"])
    path = run / "evidence.json"
    _save(path, data)
    return review(root, path, run / "contract.json", digest, identity)


def execute(args):
    if args.cmd == "ui-plan":
        return _execute(args)
    source = Path(args.run).resolve(strict=True)
    approved = source / "contract.json"
    plan = load_contract(approved, args.contract_sha256)
    try:
        return _execute(args, source, plan)
    except (OSError, ValueError, KeyError, TypeError, RuntimeError, subprocess.TimeoutExpired) as exc:
        failure = review(Path(args.workdir), None, approved, args.contract_sha256, None)
        failure["reason"] = str(exc)
        return failure


def _execute(args, source=None, plan=None):
    root = Path(args.workdir).resolve(strict=True)
    out = Path(args.out).resolve()
    if out == root or root in out.parents:
        raise ValueError("use a new run directory outside the project")
    planning = args.cmd == "ui-plan"
    if planning:
        mapping = _file(root, args.mapping)
    else:
        pin = args.contract_sha256
        mapping = _file(root, _text(plan, "mapping"))
    out.mkdir(mode=0o700, parents=True, exist_ok=False)
    if planning:
        if _planning(root, mapping, out, args) is False:
            return dict(verdict="skipped", reason="Designer found no panel intent")
    else:
        # Use one private snapshot even if the original run is being replaced.
        (out / "brief.json").write_bytes((source / "brief.json").read_bytes())
        (out / "contract.json").write_bytes((source / "contract.json").read_bytes())
        load_contract(out / "contract.json", pin)
    command = [args.lsp, "intent", root, mapping, out / "brief.json"]
    before = _invoke(command, {2})
    _save(out / "resolution.json", before)
    if before.get("issue") != "measurement_required" or not before.get("contract"):
        raise ValueError(before.get("reason", "no mapped contract"))
    if planning:
        pin = _save(out / "contract.json", before["contract"])
        plan = load_contract(out / "contract.json", pin)
        if plan["goal"] != args.goal:
            raise ValueError("goal mismatch")
    elif _json(before["contract"]) != _json(plan):
        raise ValueError("resolution differs from approved contract, replan")
    record = before["dependency_record"]
    inputs = [dict(path=mapping.relative_to(root).as_posix(), sha256=record["mapping_sha256"]),
              *record["entries"]]
    _validate_inputs(root, inputs, plan["inputs"])
    if args.cmd != "ui-review":
        return dict(verdict="planned" if planning else "ready", contract_sha256=pin,
                    plan_line=f"UI contract SHA-256: {pin}", target=plan["target"],
                    identity=_text(before["probe"], "identity"), resolution=str(out / "resolution.json"))
    observation = getattr(args, "host_measurement", None)
    if observation is None:
        if before["probe"].get("platform") == "native":
            raise ValueError("native runtime needs an independently identified build and instrumentation")
        if not args.measurement:
            raise ValueError("missing host observation")
        observation = _load(Path(args.measurement).read_bytes())
    if _text(observation, "contract_sha256") != pin:
        raise ValueError("observation is for a different contract")
    _save(out / "measurement.json", observation)
    measured = _invoke([*command, out / "measurement.json"], {0, 1, 2})
    return _evidence(root, out, plan, pin, before, measured, observation)
