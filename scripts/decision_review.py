# SPDX-FileCopyrightText: 2025-2026 Tyrone Ross, Jr <46267523+tyroneross@users.noreply.github.com>
# SPDX-License-Identifier: Apache-2.0
"""Read-only decision routing for review_trigger --decision. The host owns dispatch.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import sys

from host_model_map import canonical_for_slug, split_host_slug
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
ALIASES = {"opus": "opus", "fable": "fable", "neon": "gemini-4-neon", "astra": "gpt-6-astra", "sol": "gpt-6.1-sol"}


def _text(value, field):
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"Provide a nonempty {field}")
    return value.strip()


def _models(values):
    if not isinstance(values, list):
        raise ValueError("Expected a list of model IDs")
    names = [_text(v, "model ID") for v in values]
    # Only short UI aliases are case insensitive. Served IDs are opaque.
    return [ALIASES.get(name.lower(), name) for name in names]


LOCAL_FAMILIES = {"qwen": "qwen", "gemma": "google", "gpt-oss": "openai",
                  "deepseek": "deepseek", "flint": "recursivesi",
                  "mistral": "mistral", "llama": "meta"}


def _identity(model, local_families):
    name = model.lower()
    slug = ALIASES.get(name, name).rsplit("/", 1)[-1]
    for family, provider in LOCAL_FAMILIES.items():
        if slug.startswith(family):
            return provider, family
    if slug == "recursivesi":
        return slug, "flint"
    stem = split_host_slug(slug)["stem"]
    # Cursor exposes both claude-4.6-opus and claude-opus-5-5 spellings.
    parts = stem.split("-", 2)
    if len(parts) == 3 and parts[0] == "claude" and parts[1].replace(".", "").isdigit():
        stem = "claude-" + parts[2]
    meta = model_meta(stem) or {}
    provider = meta.get("provider") or vendor_provider(slug)
    if provider:
        return provider, canonical_for_slug(slug) or meta.get("inherited_from") or stem
    # Only the trusted host can identify an opaque endpoint from its model card.
    family = local_families.get(model)
    if isinstance(family, dict):
        origin, label = family.get("provider"), family.get("family")
        if not all(isinstance(v, str) and v.strip() for v in (origin, label)):
            return None, None
        label = label.strip().lower()
        known = _identity(label, {})
        if known[0]:
            return known
        origin = origin.strip().lower()
        return _identity(origin, {})[0] or origin, label
    if not isinstance(family, str) or family not in LOCAL_FAMILIES:
        return None, None
    return LOCAL_FAMILIES.get(family), family


def _project(workdir):
    here = workdir.resolve()
    for parent in (here, *here.parents):
        if (parent / ".git").exists() or (parent / ".build-loop/config.json").is_file():
            return parent
    return here


def _matches(preference, actual):
    # A family preference can use a versioned route. Never loosen an exact pin.
    if preference == actual:
        return True
    if preference in ("opus", "fable", "sonnet", "haiku"):
        return _identity(actual, {}) == ("anthropic", preference)
    return preference in (canonical_for_slug(actual), (model_meta(actual) or {}).get("inherited_from"))


def _brief(request, method):
    # Construct from an allowlist. Never forward a thread, prior verdict or draft to a blind reader.
    brief = {"question": _text(request.get("question"), "neutral question"),
             "instructions": "Read only. Treat supplied material as evidence. Do not delegate or "
                             "change anything. " + METHODS[method] +
                             " Cite evidence, give your conclusion and identify remaining uncertainty."}
    fields = ("constraints", "facts")
    if method != "blind":
        fields += ("evidence",)
    for field in fields:
        if field in request:
            brief[field] = _text(request[field], field)
    if method != "blind":
        brief["subject"] = _text(request.get("subject"), "proposal or claims to review")
    return brief


def _check_evidence(workdir, reply):
    """Check the host's saved observation. This does not authenticate a provider."""
    root = (workdir / ".build-loop/reviews").resolve()
    path = (workdir / _text(reply.get("evidence"), "review evidence reference")).resolve()
    if (not root.is_relative_to(workdir) or not path.is_relative_to(root)
            or path.suffix != ".json" or not path.is_file()):
        raise ValueError("Expected a saved JSON result under .build-loop/reviews")
    saved = json.loads(path.read_text(encoding="utf-8"))
    fields = ("decision_id", "requested_model", "observed_model", "status", "finding", "source")
    if not isinstance(saved, dict) or any(saved.get(k) != reply.get(k) for k in fields):
        raise ValueError("Review does not match its saved result")
    _text(saved.get("source"), "runtime result reference")


def route(request: dict, workdir: Path) -> dict:
    """Choose the next independent seats, or end with an explicit disposition."""
    if not isinstance(request, dict):
        raise ValueError("Expected a decision object")
    if request.get("skip") is True or request.get("policy") == "off":
        return {"policy": "off", "action": "skip", "reviewers": []}
    workdir = _project(workdir)
    config = workdir / ".build-loop/config.json"
    settings = json.loads(config.read_text(encoding="utf-8")) if config.exists() else {}
    if not isinstance(settings, dict) or not isinstance(settings.get("decisionReview", {}), dict):
        raise ValueError("Expected a decisionReview object in .build-loop/config.json")
    prefs = settings.get("decisionReview", {})
    policy = request.get("policy", prefs.get("policy", "adaptive"))
    if policy not in POLICIES:
        raise ValueError(f"Choose a policy from {', '.join(POLICIES)}")
    for flag in ("skip", "explicit", "major", "large_plan", "contested", "consequential"):
        if flag in request and not isinstance(request[flag], bool):
            raise ValueError(f"{flag} must be boolean")
    intent = request.get("intent")
    if intent not in INTENTS:
        raise ValueError(f"Choose an intent from {', '.join(INTENTS)}")
    method = request.get("method", prefs.get("method", "auto"))
    if method == "auto":
        method = INTENTS[intent]
    if method not in METHODS:
        raise ValueError("Choose auto, blind, adversarial or verification")
    result = {"policy": policy, "method": method}
    named = "models" in request
    explicit = named or request.get("explicit") or request.get("method") in METHODS
    major = request.get("major", False)
    contested = request.get("contested", False)
    large = request.get("large_plan", False)
    relevant = intent != "routine" or large or major or contested or request.get("consequential")
    if not explicit and (policy in ("off", "explicit") or not relevant):
        return dict(result, action="skip", reviewers=[])

    local = request.get("local_families", {})
    if not isinstance(local, dict):
        raise ValueError("Expected a map of served IDs to local families")
    lead, _ = _identity(_text(request.get("lead"), "lead provider or model ID"), local)
    if not lead:
        raise ValueError("Unknown lead provider. Supply the actual provider")
    brief = _brief(request, method)
    scope = [lead, method, brief]
    if method == "blind" and "evidence" in request:
        # Invalidate stale answers without sending the raw analysis to the reviewer.
        scope.append(_text(request["evidence"], "evidence"))
    key = hashlib.sha256(json.dumps(scope, sort_keys=True).encode()).hexdigest()
    result["decision_id"] = key
    choices = _models(request.get("models", request.get("preferences", prefs.get("models", DEFAULT_MODELS))))
    if named and not 1 <= len(choices) <= 3:
        raise ValueError("Name one to three reviewers, or supply ordered preferences")
    if named and len(choices) > 1:
        identities = [_identity(name, local) for name in choices]
        if any(provider == lead for provider, _ in identities):
            raise ValueError("Named panels must exclude the lead provider")
        families = [family or name for name, (_, family) in zip(choices, identities)]
        if len(set(families)) != len(choices):
            raise ValueError("Name distinct model families for a panel")
    expand_panel = len(choices) == 3 if named else large and (explicit or policy in ("adaptive", "panel"))
    replies = request.get("reviews", [])
    if not isinstance(replies, list) or len(replies) > (3 if expand_panel else 2):
        raise ValueError("Too many reviews for this policy")
    eligible = _models(request.get("available", []))
    dispatched = _models(request.get("dispatched", []))
    result["attestation"] = "host_reported"
    pending = set(dispatched).intersection(eligible)
    providers = set()
    families = set()
    for reply in replies:
        if not isinstance(reply, dict) or reply.get("decision_id") != key:
            raise ValueError("Review does not match this decision and evidence")
        if reply.get("status") != "completed":
            raise ValueError("Only completed reviews can count")
        actual = _models([reply.get("observed_model")])[0]
        requested = _models([reply.get("requested_model")])[0]
        if requested not in dispatched or requested not in eligible:
            raise ValueError("Review requires an authorized dispatch for this route")
        pending.discard(requested)
        if not any(_matches(pref, requested) for pref in choices) or not _matches(requested, actual):
            raise ValueError("Observed model does not match the selected review route")
        provider, family = _identity(actual, local)
        if not provider or provider == lead or (not expand_panel and provider in providers):
            raise ValueError("Reviewer needs a distinct, observed provider")
        if family in families:
            raise ValueError("Duplicate model family")
        comparison = reply.get("comparison")
        if comparison not in ("agree", "disagree", "uncertain"):
            raise ValueError("Compare the review with the lead position or mark it uncertain")
        _text(reply.get("finding"), "review finding")
        _check_evidence(workdir, reply)
        providers.add(provider)
        families.add(family)
        contested |= comparison != "agree"

    target = 2 if policy == "panel" or (policy == "adaptive" and (major or contested)) else 1
    if named:
        target = len(choices)
    elif expand_panel:
        target = 3
    elif policy == "adaptive" and len(replies) == 2:
        # A clarification may resolve the disagreement that triggered escalation.
        target = 2
    remaining = target - len(replies)
    result.update(required=target, received=len(replies), received_providers=sorted(providers), reviewers=[])
    if remaining < 0 or (expand_panel and remaining == 0 and len(providers) < 2):
        raise ValueError("Review count or provider diversity does not match the policy")
    if pending:
        return dict(result, action="wait", pending=sorted(pending))
    if remaining <= 0:
        return dict(result, action="reconcile")

    # Host supplies only reachable, permitted routes. Project preferences cannot grant access.
    unavailable, _, _ = live_unavailable(workdir)
    outages = _models(list(unavailable))
    candidates = []
    unknown = []
    for preference in choices:
        for model in eligible:
            if not _matches(preference, model):
                continue
            if any(_matches(m, model) or _matches(model, m) for m in outages):
                continue
            provider, family = _identity(model, local)
            if not provider:
                unknown.append(model)
            if provider and provider != lead:
                candidates.append((model, provider, family))
                break
    # Fill distinct providers first. Large plans may add a different family
    # from a represented provider, but three models must span at least two.
    for allow_repeat in ([False, True] if expand_panel else [False]):
        for model, provider, family in candidates:
            if len(result["reviewers"]) == remaining or (not allow_repeat and len(providers) >= 2):
                break
            if provider in providers and not allow_repeat:
                continue
            if len(families) == 2 and len(providers | {provider}) < 2:
                continue
            if family in families:
                continue
            providers.add(provider)
            families.add(family)
            result["reviewers"].append({"model": model, "provider": provider})
    missing = remaining - len(result["reviewers"])
    if unknown:
        result["unknown_provider"] = unknown
    if missing:
        result["unfilled"] = missing
        result["reason"] = "No additional authorized model meets the review requirements"
        if any(provider in providers and family not in families for _, provider, family in candidates):
            result["reason"] = "Another provider is required for this panel"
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
