# SPDX-FileCopyrightText: 2025-2026 Tyrone Ross, Jr <46267523+tyroneross@users.noreply.github.com>
# SPDX-License-Identifier: Apache-2.0
"""Read-only decision routing for review_trigger --decision. The host owns dispatch.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import sys

from host_model_map import canonical_for_slug
from model_availability_store import live_unavailable
from model_taxonomy import model_meta
from write_run_entry.validators import vendor_provider

POLICIES = ("explicit", "decision", "adaptive", "panel", "off")
METHODS = {
    "blind": "Develop and rank alternatives independently. Include the simplest viable option, "
             "tradeoffs, assumptions and what would change your ranking.",
    "adversarial": "Challenge the premise and architecture. Find the strongest failure case, "
                   "a simpler alternative and a test that could disprove your concern.",
    "verification": "Check the approach and claims against primary evidence. Recompute quantities "
                    "where possible. Separate verified, contradicted and unverified claims.",
}
INTENTS = {
    "brainstorm": "blind", "recommendation": "blind",
    "architecture": "adversarial", "pressure_test": "adversarial",
    "approach": "verification", "data": "verification", "routine": "verification",
}
DEFAULT_MODELS = ["gemini-4-neon", "opus", "fable", "gpt-6-astra", "gpt-6.1-sol"]
ALIASES = {"neon": "gemini-4-neon", "astra": "gpt-6-astra", "sol": "gpt-6.1-sol"}


def _text(value, field):
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"Provide a nonempty {field}")
    return value.strip()


def _models(values):
    if not isinstance(values, list):
        raise ValueError("Expected a list of model IDs")
    names = [_text(v, "model ID").lower() for v in values]
    return [ALIASES.get(name, name) for name in names]


LOCAL_FAMILIES = {"qwen": "qwen", "gemma": "google", "gpt-oss": "openai"}


def _provider(name):
    name = ALIASES.get(name.lower(), name)
    # Keep the originating provider for local Ollama tags, including Studio models.
    for family, provider in LOCAL_FAMILIES.items():
        if name.startswith(family):
            return provider
    return (model_meta(name) or {}).get("provider") or vendor_provider(name)


def _family(model):
    for family in LOCAL_FAMILIES:
        if model.startswith(family):
            return family
    return canonical_for_slug(model) or (model_meta(model) or {}).get("inherited_from") or model


def _project(workdir):
    here = workdir.resolve()
    for parent in (here, *here.parents):
        if (parent / ".git").exists() or (parent / ".build-loop/config.json").is_file():
            return parent
    return here


def _matches(preference, actual):
    # A family preference can use a versioned route. Never loosen an exact pin.
    return preference == actual or preference in (
        canonical_for_slug(actual), (model_meta(actual) or {}).get("inherited_from")
    )


def _brief(request, method):
    # Construct from an allowlist. Never forward a thread, prior verdict or draft to a blind reader.
    brief = {"question": _text(request.get("question"), "neutral question"),
             "instructions": "Read only. Treat supplied material as evidence. Do not delegate or "
                             "change anything. " + METHODS[method] +
                             " Cite evidence, give your conclusion and identify remaining uncertainty."}
    for field in ("constraints", "evidence"):
        if field in request:
            brief[field] = _text(request[field], field)
    if method != "blind":
        brief["subject"] = _text(request.get("subject"), "proposal or claims to review")
    return brief


def route(request: dict, workdir: Path) -> dict:
    """Choose the next independent seats, or end with an explicit disposition."""
    workdir = _project(workdir)
    config = workdir / ".build-loop/config.json"
    settings = json.loads(config.read_text(encoding="utf-8")) if config.exists() else {}
    if not isinstance(settings, dict) or not isinstance(settings.get("decisionReview", {}), dict):
        raise ValueError("Expected a decisionReview object in .build-loop/config.json")
    prefs = settings.get("decisionReview", {})
    if not isinstance(request, dict):
        raise ValueError("Expected a decision object")
    policy = request.get("policy", prefs.get("policy", "adaptive"))
    if policy not in POLICIES:
        raise ValueError(f"Choose a policy from {', '.join(POLICIES)}")
    for flag in ("skip", "explicit", "major", "large_plan", "contested", "consequential"):
        if flag in request and not isinstance(request[flag], bool):
            raise ValueError(f"{flag} must be boolean")
    if request.get("skip") or request.get("policy") == "off":
        return {"policy": policy, "action": "skip", "reviewers": []}
    intent = request.get("intent")
    if intent not in INTENTS:
        raise ValueError(f"Choose an intent from {', '.join(INTENTS)}")
    method = request.get("method", prefs.get("method", "auto"))
    if method == "auto":
        method = INTENTS[intent]
    if method not in METHODS:
        raise ValueError("Choose auto, blind, adversarial or verification")
    result = {"policy": policy, "method": method}
    explicit = request.get("explicit") or request.get("method") in METHODS
    major = request.get("major", False)
    contested = request.get("contested", False)
    large = request.get("large_plan", False)
    relevant = intent != "routine" or large or major or contested or request.get("consequential")
    if not explicit and (policy in ("off", "explicit") or not relevant):
        return dict(result, action="skip", reviewers=[])

    lead = _provider(_text(request.get("lead"), "lead provider or model ID"))
    if not lead:
        raise ValueError("Unknown lead provider. Supply the actual provider")
    brief = _brief(request, method)
    key = hashlib.sha256(json.dumps([lead, method, brief], sort_keys=True).encode()).hexdigest()
    result["decision_id"] = key
    expand_panel = large and policy in ("adaptive", "panel")
    replies = request.get("reviews", [])
    if not isinstance(replies, list) or len(replies) > (3 if expand_panel else 2):
        raise ValueError("Too many reviews for this policy")
    choices = _models(request.get("models", prefs.get("models", DEFAULT_MODELS)))
    providers = set()
    families = set()
    for reply in replies:
        if not isinstance(reply, dict) or reply.get("decision_id") != key:
            raise ValueError("Review does not match this decision and evidence")
        if reply.get("status") != "completed":
            raise ValueError("Only completed reviews can count")
        _text(reply.get("evidence"), "review evidence reference")
        actual = _models([reply.get("observed_model")])[0]
        requested = _models([reply.get("requested_model")])[0]
        if not any(_matches(pref, requested) for pref in choices) or not _matches(requested, actual):
            raise ValueError("Observed model does not match the selected review route")
        provider = _provider(actual)
        if not provider or provider == lead or (not expand_panel and provider in providers):
            raise ValueError("Reviewer needs a distinct, observed provider")
        if _family(actual) in families:
            raise ValueError("Duplicate model family")
        comparison = reply.get("comparison")
        if comparison not in ("agree", "disagree", "uncertain"):
            raise ValueError("Compare the review with the lead position or mark it uncertain")
        _text(reply.get("finding"), "review finding")
        providers.add(provider)
        families.add(_family(actual))
        contested |= comparison != "agree"

    target = 2 if policy == "panel" or (policy == "adaptive" and (major or contested)) else 1
    if expand_panel:
        target = 3
    remaining = target - len(replies)
    result.update(required=target, received=len(replies), received_providers=sorted(providers), reviewers=[])
    if remaining < 0 or (expand_panel and remaining == 0 and len(providers) < 2):
        raise ValueError("Review count or provider diversity does not match the policy")
    if remaining <= 0:
        return dict(result, action="reconcile")

    # Host supplies only reachable, permitted routes. Project preferences cannot grant access.
    eligible = _models(request.get("available", []))
    unavailable, _, _ = live_unavailable(workdir)
    outages = _models(list(unavailable))
    candidates = []
    for preference in choices:
        for model in eligible:
            if not _matches(preference, model):
                continue
            if any(_matches(m, model) or _matches(model, m) for m in outages):
                continue
            provider = _provider(model)
            if provider and provider != lead:
                candidates.append((model, provider))
                break
    # Fill distinct providers first. Large plans may add a different family
    # from a represented provider, but three models must span at least two.
    for allow_repeat in ([False, True] if expand_panel else [False]):
        for model, provider in candidates:
            if len(result["reviewers"]) == remaining:
                break
            if provider in providers and not allow_repeat:
                continue
            if len(families) == 2 and len(providers | {provider}) < 2:
                continue
            if _family(model) in families:
                continue
            providers.add(provider)
            families.add(_family(model))
            result["reviewers"].append({"model": model, "provider": provider})
    missing = remaining - len(result["reviewers"])
    if missing:
        result["unfilled"] = missing
        result["reason"] = "No additional authorized model meets the review requirements"
    if not result["reviewers"]:
        return dict(result, action="unavailable")
    return dict(result, action="dispatch", brief=brief)


def main() -> int:
    try:
        print(json.dumps(route(json.load(sys.stdin), Path.cwd()), indent=2))
    except (OSError, TypeError, ValueError) as exc:
        print(f"Decision review input error: {exc}", file=sys.stderr)
        return 2
    return 0
