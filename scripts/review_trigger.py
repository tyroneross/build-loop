#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2025-2026 Tyrone Ross, Jr <46267523+tyroneross@users.noreply.github.com>
# SPDX-License-Identifier: Apache-2.0
"""Deterministic quality-gate trigger profiler for build-loop Review.

The script is intentionally host-neutral: it reads JSON context from a file,
optional changed-file paths from the CLI, and emits a compact JSON profile that
Claude/Codex/Gemini adapters can consume without calling an LLM.
"""
from __future__ import annotations

import argparse
from collections.abc import Iterable
import json
import math
import os
from pathlib import Path, PurePosixPath
import re
import subprocess
import sys
from typing import Any

PROFILE_VERSION = "1.3"
UNKNOWN_VALUES = {"unknown", "uncertain", "ambiguous", "tbd", "unverified"}
TRUE_VALUES = {"1", "true", "yes", "y", "on", "required", "high", "critical"}
FALSE_VALUES = {"0", "false", "no", "n", "off", "none", "low", "minor", "trivial"}

HIGH_RISK_SIGNALS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("risk_surface_change", ("riskSurfaceChange", "risk_surface_change", "risk")),
    ("architecture_boundary", ("architectureBoundaryCrossed", "architecture_boundary_crossed", "arch_boundary")),
    ("reviewability_budget_breach", ("reviewabilityBudgetBreached", "reviewability_budget_breached")),
    ("new_dependency", ("newDependency", "new_dependency", "dependency_delta")),
    ("runtime_integration", ("newRuntimeIntegration", "runtime_integration", "runtimeServer")),
    ("auth_change", ("auth_change", "authentication_change", "auth")),
    ("file_boundary_change", ("file_change", "filesystem_change", "file_boundary_change")),
    ("network_change", ("network_change", "http_change", "api_change")),
    ("persistence_change", ("persistence_change", "storage_change", "database_change")),
    ("security_change", ("security_change", "security")),
    ("model_tool_change", ("model_tool_change", "llm_change", "mcp_change", "tool_change")),
    ("new_approach", ("newApproach", "new_approach")),
)

PLAN_SIGNALS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("non_trivial", ("nonTrivial", "non_trivial")),
    ("compatibility_preservation", ("compatibility_preservation", "backward_compatibility", "existing_data_compatibility")),
)

DEPENDENCY_MANIFEST_NAMES: frozenset[str] = frozenset({
    "package.json",
    "package-lock.json",
    "pnpm-lock.yaml",
    "yarn.lock",
    "bun.lock",
    "bun.lockb",
    "pyproject.toml",
    "uv.lock",
    "pipfile",
    "pipfile.lock",
    "poetry.lock",
    "cargo.toml",
    "cargo.lock",
    "go.mod",
    "go.sum",
    "package.swift",
    "package.resolved",
    "podfile",
    "podfile.lock",
    "gemfile",
    "gemfile.lock",
    "composer.json",
    "composer.lock",
})

RUNTIME_MANIFEST_NAMES: frozenset[str] = frozenset({"hooks.json", "plugin.json", "manifest.json"})

DOC_EXTENSIONS: frozenset[str] = frozenset({".md", ".mdx", ".txt", ".rst", ".adoc"})

TEST_DIRS: frozenset[str] = frozenset({"tests", "test", "__tests__", "fixtures", "evals"})

TOKEN_SPLIT_RE = re.compile(r"[^A-Za-z0-9]+")

FILE_TOKEN_PATTERNS: tuple[tuple[str, frozenset[str]], ...] = (
    ("auth_change", frozenset({"auth", "oauth", "oidc", "login", "jwt", "passkey", "sso"})),
    (
        "security_change",
        frozenset({
            "security",
            "secret",
            "secrets",
            "crypto",
            "credential",
            "credentials",
            "keychain",
            "privilege",
            "privileged",
            "permission",
            "permissions",
        }),
    ),
    ("network_change", frozenset({"api", "http", "https", "graphql", "webhook", "webhooks", "rpc"})),
    (
        "persistence_change",
        frozenset({"db", "database", "sqlite", "postgres", "migration", "migrations", "schema"}),
    ),
    ("model_tool_change", frozenset({"mcp", "taxonomy"})),
    ("runtime_integration", frozenset({"daemon", "launchd", "launchagents", "launchdaemons"})),
)

REVIEW_STEPS = {
    "skip": ("deterministic_validation",),
    "standard": (
        "independent_auditor",
        "validate",
        "report",
        "learn_cheap",
    ),
    "high": (
        "independent_auditor",
        "validate",
        "fact_check",
        "simplify",
        "auto_resolve",
        "report",
        "learn",
    ),
}

def _norm_key(value: str) -> str:
    return "".join(ch for ch in value.lower() if ch.isalnum())


def _flatten(obj: Any, out: dict[str, list[Any]] | None = None) -> dict[str, list[Any]]:
    """Keep all same-level aliases; current shallow context outranks history."""
    if out is None:
        out = {}
    if isinstance(obj, dict):
        level: dict[str, list[Any]] = {}
        for key, value in obj.items():
            if isinstance(key, str):
                level.setdefault(_norm_key(key), []).append(value)
        for key, values in level.items():
            out.setdefault(key, values)
        for value in obj.values():
            if isinstance(value, dict):
                _flatten(value, out)
    return out


def _truth_state(value: Any) -> bool | None:
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return value != 0
    if value is None:
        return False
    if isinstance(value, str):
        lowered = value.strip().lower()
        if lowered in UNKNOWN_VALUES:
            return None
        if lowered in TRUE_VALUES:
            return True
        if lowered in FALSE_VALUES:
            return False
    return bool(value)


def _signal_state(flat: dict[str, Any], aliases: Iterable[str]) -> bool | None:
    states = [_truth_state(value) for key in {_norm_key(alias) for alias in aliases}
              for value in flat.get(key, [])]
    if any(state is True for state in states):
        return True
    return None if any(state is None for state in states) else False


def _changed_files_from_context(context: dict[str, Any]) -> list[str]:
    for key in ("changed_files", "changedFiles", "files"):
        raw = context.get(key)
        if isinstance(raw, str) and raw.strip():
            return [raw]
        if isinstance(raw, list) and raw:
            return [item for item in raw if isinstance(item, str) and item.strip()]
    return []


def _numeric(flat: dict[str, Any], aliases: Iterable[str], *, prefer_lower: bool = False) -> float | None:
    values = []
    for key in {_norm_key(alias) for alias in aliases}:
        for raw in flat.get(key, []):
            if isinstance(raw, bool):
                continue
            try:
                value = float(raw)
                if math.isfinite(value):
                    values.append(value)
            except (TypeError, ValueError, OverflowError):
                continue
    if not values:
        return None
    return min(values) if prefer_lower else max(values, key=abs)


def _is_non_runtime_surface(posix_path: PurePosixPath) -> bool:
    """True for pure documentation, prose, or test-only files."""
    name = posix_path.name.lower()
    suffix = posix_path.suffix.lower()
    parts = [p.lower() for p in posix_path.parts[:-1]]
    if suffix in DOC_EXTENSIONS or name in {"license", "notice", "changelog"}:
        return True
    if any(part in TEST_DIRS for part in parts):
        return True
    if (
        name.startswith("test_")
        or name.endswith(("_test.py", "_test.rs", "_test.go", ".test.ts", ".test.tsx", ".test.js", ".spec.ts", ".spec.js"))
    ):
        return True
    return False


def _is_dependency_manifest(posix_path: PurePosixPath) -> bool:
    name = posix_path.name.lower()
    if name in DEPENDENCY_MANIFEST_NAMES:
        return True
    return name.startswith("requirements") and name.endswith((".txt", ".in"))


def _split_camel_and_digits(word: str, out: set[str]) -> None:
    if not word:
        return
    out.add(word.lower())
    start = 0
    n = len(word)
    for i in range(1, n):
        prev = word[i - 1]
        cur = word[i]
        next_is_lower = (i + 1 < n) and word[i + 1].islower()
        split_here = (
            (prev.islower() and cur.isupper())
            or (prev.isupper() and cur.isupper() and next_is_lower)
            or (prev.isalpha() and cur.isdigit())
            or (prev.isdigit() and cur.isalpha())
        )
        if split_here:
            sub = word[start:i]
            if sub:
                out.add(sub.lower())
            start = i
    if 0 < start < n:
        tail = word[start:]
        if tail:
            out.add(tail.lower())


def _path_tokens(posix_path: PurePosixPath) -> set[str]:
    tokens: set[str] = set()
    parts = [p for p in posix_path.parts if p and p != "."]
    for idx, part in enumerate(parts):
        stem = PurePosixPath(part).stem if idx + 1 == len(parts) else part
        for word in TOKEN_SPLIT_RE.split(stem):
            _split_camel_and_digits(word, tokens)
    return tokens


def _coerce_file_list(raw: Any) -> list[str]:
    if isinstance(raw, str):
        return [raw] if raw.strip() else []
    if isinstance(raw, Iterable) and not isinstance(raw, (bytes, bytearray, dict)):
        return [str(item) for item in raw if isinstance(item, (str, Path)) and str(item).strip()]
    return []


def _path_reasons(changed_files: list[str]) -> list[str]:
    reasons: set[str] = set()
    for raw in changed_files:
        norm = raw.strip().replace("\\", "/")
        if not norm:
            continue
        p = PurePosixPath(norm)
        name_lower = p.name.lower()
        if _is_dependency_manifest(p):
            reasons.add("new_dependency")
            continue
        if _is_non_runtime_surface(p):
            continue
        if name_lower in RUNTIME_MANIFEST_NAMES:
            reasons.add("runtime_integration")
        if name_lower.endswith(".sql"):
            reasons.add("persistence_change")
        if name_lower.endswith(".plist"):
            lower_norm = norm.lower()
            if "launch" in lower_norm or "daemon" in lower_norm or "agent" in lower_norm:
                reasons.add("runtime_integration")
        tokens = _path_tokens(p)
        for reason, needles in FILE_TOKEN_PATTERNS:
            if tokens & needles:
                reasons.add(reason)
    return sorted(reasons)


def _reasons_from_signals(
    flat: dict[str, Any],
    signals: Iterable[tuple[str, tuple[str, ...]]],
    *,
    include_ambiguous: bool = False,
) -> list[str]:
    reasons: list[str] = []
    for reason, aliases in signals:
        state = _signal_state(flat, aliases)
        if state is True:
            reasons.append(reason)
        elif include_ambiguous and state is None:
            reasons.append(f"ambiguous_{reason}")
    return reasons


def _plan_reasons(flat: dict[str, Any], file_count: int) -> list[str]:
    reasons = _reasons_from_signals(flat, PLAN_SIGNALS)
    if _signal_state(flat, ("compatibility_preservation", "backward_compatibility", "existing_data_compatibility")) is None:
        reasons.append("ambiguous_compatibility_preservation")
    trivial_aliases = ("trivial", "is_trivial")
    trivial_is_present = any(_norm_key(alias) in flat for alias in trivial_aliases)
    if trivial_is_present and _signal_state(flat, trivial_aliases) is False:
        reasons.append("non_trivial")
    if file_count > 1:
        reasons.append("multi_file")
    return reasons


def _metric_reasons(flat: dict[str, Any]) -> tuple[list[str], list[str]]:
    high_risk_reasons: list[str] = []
    plan_reasons: list[str] = []

    confidence = _numeric(flat, ("criticConfidence", "critic_confidence", "confidence"), prefer_lower=True)
    if confidence is not None and confidence < 0.65:
        high_risk_reasons.append("low_confidence")
    elif confidence is None and any(_norm_key(k) in flat for k in ("criticConfidence", "critic_confidence", "confidence")):
        high_risk_reasons.append("ambiguous_confidence")

    loc_delta = _numeric(flat, ("loc_delta", "lines_changed", "changed_lines"))
    if loc_delta is not None and abs(loc_delta) >= 20:
        plan_reasons.append("loc_delta")
    if loc_delta is not None and abs(loc_delta) >= 200:
        high_risk_reasons.append("large_diff")
    elif loc_delta is None and any(_norm_key(k) in flat for k in ("loc_delta", "lines_changed", "changed_lines")):
        high_risk_reasons.append("ambiguous_loc_delta")

    return high_risk_reasons, plan_reasons


def build_profile(context: dict[str, Any], changed_files: Iterable[str] | None = None) -> dict[str, Any]:
    files = [*_coerce_file_list(changed_files), *_changed_files_from_context(context)]
    flat = _flatten(context)
    metric_high_risk, metric_plan = _metric_reasons(flat)
    high_risk_reasons = [
        *_reasons_from_signals(flat, HIGH_RISK_SIGNALS, include_ambiguous=True),
        *metric_high_risk,
        *_path_reasons(files),
    ]
    plan_reasons = [
        *_plan_reasons(flat, len(files)),
        *metric_plan,
    ]

    reasons = sorted(set(high_risk_reasons + plan_reasons))
    high_risk = bool(high_risk_reasons)
    if high_risk:
        execution_profile = "high"
    elif plan_reasons:
        execution_profile = "standard"
    else:
        execution_profile = "skip"

    return {
        "profile_version": PROFILE_VERSION,
        "execution_profile": execution_profile,
        "independent_review_required": execution_profile != "skip",
        "cross_vendor_required": high_risk,
        "review_steps": list(REVIEW_STEPS[execution_profile]),
        "conditional_review_steps": (
            []
            if execution_profile in {"skip", "high"}
            else ["fact_check_on_changed_claims", "security_on_risk_signal", "simplify_on_complexity_signal"]
        ),
        "review_focus": ([{
            "id": "existing_behavior_compatibility",
            "reason": "Preserve existing callers and persisted data while changing behavior.",
            "checks": [
                "Inspect existing callers and persisted representations before editing.",
                "Run the original behavior and candidate on copies of representative existing inputs.",
                "Verify new behavior, retries and unchanged state on rejected inputs.",
            ],
            "evidence_required": "Record original/candidate results and input provenance; missing real inputs remain a coverage gap.",
        }] if any(r.endswith("compatibility_preservation") for r in plan_reasons) else []),
        "reasons": reasons,
        "changed_files": sorted(set(files)),
    }


def _load_context(path: str | None) -> dict[str, Any]:
    explicit = path is not None
    if path is None:
        default = Path(".build-loop/state.json")
        if default.exists():
            path = str(default)
        else:
            return {}
    try:
        loaded = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        if not explicit:
            print(f"warning: ignoring unreadable default {path}: {exc}", file=sys.stderr)
            return {}
        raise SystemExit(f"failed to read context JSON: {exc}") from exc
    if not isinstance(loaded, dict):
        if not explicit:
            return {}
        raise SystemExit("context JSON must be an object")
    return loaded


def _native_bl_is_fresh(native_dir: Path) -> bool:
    try:
        built = (native_dir / "bl.sources").read_text(encoding="utf-8").splitlines()[0].strip()
        current = (native_dir / "sources.current").read_text(encoding="utf-8").splitlines()[0].strip()
    except (OSError, IndexError, UnicodeDecodeError):
        return False
    return bool(built) and built == current


def _try_native_cli(argv: list[str]) -> int | None:
    if os.environ.get("BUILD_LOOP_NATIVE_HOOKS") == "off":
        return None
    bl_bin = Path(__file__).resolve().parent.parent / "bin" / "native" / "bl"
    if not (bl_bin.is_file() and os.access(bl_bin, os.X_OK) and _native_bl_is_fresh(bl_bin.parent)):
        return None
    try:
        proc = subprocess.run([str(bl_bin), "review-trigger", *argv], check=False)
    except OSError:
        return None
    return None if proc.returncode in {75, 126, 127} else proc.returncode


def main(argv: list[str] | None = None) -> int:
    effective_argv = list(sys.argv[1:] if argv is None else argv)
    # A decision can precede any diff. Never replace a mandatory diff profile.
    if "--decision" in effective_argv:
        if effective_argv != ["--decision"]:
            print("Use --decision alone with JSON on stdin", file=sys.stderr)
            return 2
        from decision_review import main as review_decision

        return review_decision()
    # Only the host Review invocation adds working-tree evidence. Keep the
    # native and Python pure-profile interfaces interchangeable.
    review = any(arg.split("=", 1)[0] == "--review-base" for arg in effective_argv)
    native_rc = None if review else _try_native_cli(effective_argv)
    if native_rc is not None:
        return native_rc
    parser = argparse.ArgumentParser(description="Emit build-loop quality gate trigger profile")
    parser.add_argument("--context", help="JSON context file; defaults to .build-loop/state.json when present")
    parser.add_argument("--review-base", help="Build start commit SHA for automatic Python preflight")
    parser.add_argument("--changed-file", action="append", default=[], help="Changed file path; repeatable")
    parser.add_argument("--lines-changed", type=int, help="Expected or actual absolute line delta")
    parser.add_argument("--json", action="store_true", help="emit JSON (default)")
    args = parser.parse_args(argv)

    context = _load_context(args.context)
    if args.lines_changed is not None:
        override_keys = {_norm_key(k) for k in ("loc_delta", "lines_changed", "changed_lines")}
        context = {k: v for k, v in context.items() if _norm_key(k) not in override_keys}
        for key in ("loc_delta", "lines_changed", "changed_lines"):
            context[key] = abs(args.lines_changed)
    if args.review_base is not None:
        from review_preflight import changed_paths, scan
        try:
            args.changed_file.extend(changed_paths(args.review_base))
        except (ValueError, OSError, subprocess.CalledProcessError) as exc:
            parser.error(f"cannot determine review scope: {exc}")
    profile = build_profile(context, args.changed_file)
    if args.review_base is not None:
        profile["preflight"] = scan(args.changed_file)
    print(json.dumps(profile, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
