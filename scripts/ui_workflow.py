# SPDX-FileCopyrightText: 2026 Tyrone Ross, Jr
# SPDX-License-Identifier: Apache-2.0
"""Route ordinary Build Loop goals through the host's pinned UI acceptance path."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import re
import secrets
import subprocess
import sys
import tempfile
from types import SimpleNamespace

import ui_intent_host as host

MAPPING = "design/token-mapping.json"


def _sha(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def _request(goal):
    # Avoid treating a generated acceptance block as part of the user's words.
    text = goal.read_text(encoding="utf-8").split("```acceptance_probe", 1)[0]
    original = re.search(r"(?im)^#+[ \t]+original request[ \t]*$", text)
    if original:
        text = re.split(r"(?m)^#+\s", text[original.end():], maxsplit=1)[0]
    return text.strip()


def _mapped_inputs(root, request):
    """A skipped interpretation must still account for changes in mapped files."""
    app = host._load(host._file(root, MAPPING).read_bytes())
    paths = {}
    subjects = app.get("subjects")
    if not isinstance(subjects, dict) or not subjects:
        raise ValueError("mapping has no subjects")
    words = set(re.findall(r"[a-z0-9]+", request.lower()))
    for subject, binding in subjects.items():
        if set(subject.split(".")) <= words or subject.split(".")[-1] in words:
            raise ValueError("mapped subject omitted from Designer brief")
        if not isinstance(binding, dict):
            raise ValueError("invalid subject binding")
        for obj, keys in ((app, ("tokens", "contract", "tokenSource")),
                          (binding, ("source", "html", "css", "keymap"))):
            for key in keys:
                if key in obj:
                    path = host._file(root, obj[key])
                    if obj[key] in request:
                        raise ValueError("request identifies mapped input without a resolved check")
                    paths[obj[key]] = _sha(path)
    return paths


def _driver(root, config, folder, pin, before):
    """Invoke only an independently configured and pinned host adapter."""
    key = str(root)
    driver = config.get("observers", {}).get(key)
    if not isinstance(driver, dict):
        raise ValueError("no trusted observer for this checkout")
    if driver.get("platform") != "gpui-test" or before["probe"].get("platform") != "native":
        raise ValueError("unsupported capture platform")
    path = Path(host._text(driver, "path")).resolve(strict=True)
    if _sha(path) != host._text(driver, "sha256"):
        raise ValueError("untrusted or changed observer")
    for name, expected in driver.get("harness", {}).items():
        if _sha(host._file(root, name)) != expected:
            raise ValueError("changed instrumentation, review the observer before trusting it")
    challenge = secrets.token_hex(24)
    payload = dict(challenge=challenge, contract_sha256=pin, probe=before["probe"])
    proc = subprocess.run([sys.executable, "-I", "-B", path], cwd=root, capture_output=True,
                          input=json.dumps(payload).encode(), timeout=300)
    if proc.returncode:
        (folder / "observer.log").write_bytes(proc.stderr)
        raise ValueError(f"observer failed ({proc.returncode}), see {folder}/observer.log")
    raw = host._load(proc.stdout)
    host._save(folder / "observed.json", raw)
    if raw.get("challenge") != challenge or raw.get("scope") != driver["platform"]:
        raise ValueError("stale or mistargeted capture")
    binary = Path(host._text(raw, "binary_path")).resolve(strict=True)
    if root not in binary.parents or _sha(binary) != host._text(raw, "identity"):
        raise ValueError("candidate executable differs from the measured binary")
    runs = raw.get("runs")
    if not isinstance(runs, list) or len(runs) < 2 or not all(isinstance(r, dict) for r in runs):
        raise ValueError("expected two independent GPUI focus origins")
    if len({host._text(r, "previousFocus") for r in runs}) < 2:
        raise ValueError("repeated GPUI focus origin")
    actual = raw.get("actual")
    if not isinstance(actual, dict) or any(r.get("actual") != actual for r in runs):
        raise ValueError("inconsistent observations across focus origins")
    # The offscreen driver has no authority over macOS key-window restoration.
    actual = {k: v for k, v in actual.items() if k in ("shortcut.open", "focus.initial", "key.escape")}
    return dict(**payload, actual=actual, scope=raw["scope"], binary_sha256=raw["identity"],
                driver_sha256=driver["sha256"], source_identity=before["probe"]["identity"])


def _route(root, goal, phase):
    home = Path.home()
    key = hashlib.sha256(json.dumps([str(root), str(goal)]).encode()).hexdigest()
    folder = home / ".local/state/build-loop/ui" / key
    route = folder / "route.json"
    mapping = root / MAPPING
    if not mapping.exists() and not mapping.is_symlink() and not route.exists():
        return None
    if root in folder.resolve().parents:
        raise ValueError("UI planning state must live outside the app")
    settings = home / ".config/build-loop/ui-intent.json"
    config = host._load(settings.read_bytes()) if settings.is_file() else {}
    request = _request(goal)
    if not request:
        raise ValueError("missing original request")
    common = dict(workdir=root, lsp=config.get("lsp", "rosslabs-lsp"))
    if not route.exists():
        if phase != "classify":
            raise ValueError("missing intake record for mapped work")
        folder.mkdir(mode=0o700, parents=True, exist_ok=True)
        proposal = Path(tempfile.mkdtemp(dir=folder, prefix="intake-")) / "plan"
        args = SimpleNamespace(**common, cmd="ui-plan", out=proposal, mapping=MAPPING, goal=request,
                               audience="People using this application", designer=config.get("designer"),
                               automatic=True)
        if not args.designer:
            raise ValueError("configure the trusted Designer path in ~/.config/build-loop/ui-intent.json")
        result = host.execute(args)
        if result["verdict"] == "skipped":
            result["watched"] = _mapped_inputs(root, request)
        else:
            driver = config.get("observers", {}).get(str(root), {})
            result["proof_scope"] = driver.get("platform", "unconfigured")
        host._save(route, dict(goal=request, plan=str(proposal), result=result,
                               mapping_sha256=_sha(mapping), tools_sha256=_sha(settings)))
    saved = host._load(route.read_bytes())
    if saved["goal"] != request:
        raise ValueError("original request changed, use a fresh run file")
    if _sha(settings) != saved["tools_sha256"] or _sha(host._file(root, MAPPING)) != saved["mapping_sha256"]:
        raise ValueError("host or mapping changed, review a successor plan")
    result = dict(saved["result"], receipt=str(route))
    if result["verdict"] == "skipped":
        if result.get("watched") != _mapped_inputs(root, request):
            raise ValueError("mapped input changed outside the planned scope")
        return result
    pin = result["contract_sha256"]
    plan = Path(saved["plan"])
    approved = host.load_contract(plan / "contract.json", pin)
    result["required"] = sum(row["required"] for row in approved["checks"])
    if phase == "classify":
        return result
    run = Path(tempfile.mkdtemp(dir=folder, prefix="review-"))
    args = SimpleNamespace(**common, cmd="ui-probe", run=plan, out=run / "current", contract_sha256=pin)
    current = host.execute(args)
    if current["verdict"] != "ready":
        return current
    before = host._load(Path(current["resolution"]).read_bytes())
    if result.get("proof_scope") != "gpui-test":
        raise ValueError("no approved GPUI observer for this checkout")
    measurement = _driver(root, config, run, pin, before)
    args.cmd, args.out = "ui-review", run / "review"
    args.host_measurement = measurement
    checked = host.execute(args)
    if _sha(Path(host._load((run / "observed.json").read_bytes())["binary_path"])) != measurement["binary_sha256"]:
        raise ValueError("candidate executable changed during review")
    checked.update(scope=measurement["scope"], native_runtime="unverified",
                   binary_sha256=measurement["binary_sha256"], receipt=str(route), directory=str(run))
    host._save(run / "verdict.json", checked)
    return checked


def route(root, goal, phase):
    try:
        return _route(root, goal, phase)
    except (OSError, ValueError, RuntimeError, KeyError, TypeError, subprocess.TimeoutExpired) as exc:
        return dict(verdict="unverified", reason=str(exc))
