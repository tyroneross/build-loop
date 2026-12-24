#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2025-2026 Tyrone Ross, Jr <46267523+tyroneross@users.noreply.github.com>
# SPDX-License-Identifier: Apache-2.0
"""
plan_verify.py — deterministic plan verifier for build-loop Phase 2.

Reads a plan markdown file, applies grep-checkable rules, and emits findings
in the Plan Evidence Contract shape. Exits 0 on no BLOCKERs, 1 on BLOCKERs,
2 on verifier error.

Stdlib only: re, pathlib, subprocess, json, argparse, sys.

Rules: reuse-assessment, module-boundaries, delete-with-callers, numeric-drift, route-change-evidence,
package-state, missing-evidence, scope-split, less-invasive-shim,
tool-without-permission-tier, external-call-without-budget-ceiling,
risk-surface-change-without-threat-model, schema-migration-full-chain,
synthesis-dim-vague-value, risk-reason-invalid-value,
scope-audit-required, approach-lenses-missing, parallel-decision-record,
no-stop-language, reads-from-dependency, activation-map-required,
decision-without-falsifier,
tier-sanity-judgment-on-script, tier-sanity-mechanical-on-opus.
UI plans also require a concrete container and text-fit contract when
`--ui-target` is supplied. The optional `--ui-contract` and `--ui-contract-sha256`
pair binds the plan to the approved UI contract.

Plan Evidence Contract (per finding):
{
  "claim_text": str,
  "claim_kind": "delete|orphan|zero_callers|route_removed|package_absent|package_present|numeric_count|missing_evidence|scope_split|less_invasive_shim|approach_lenses_missing",
  "subject": {"path": str|null, "symbol": str|null, "noun": str|null},
  "verification_command": str|null,
  "evidence": {"file": str|null, "line": int|null, "snippet": str|null},
  "result": "match|no_match|inconclusive",
  "marker": "✅|⚠️|❓|null",
  "severity": "BLOCKER|WARN|INFO",
  "confidence": "high|medium|low",
  "rule_id": str
}
"""
from __future__ import annotations

import argparse
import fnmatch
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

from decision_log import load_context_packet
import reuse_plan
import module_boundaries


# ---------------------------------------------------------------------------
# Markdown parsing helpers
# ---------------------------------------------------------------------------

FENCE_RE = re.compile(r"^\s*```")
HTML_COMMENT_RE = re.compile(r"<!--.*?-->", re.DOTALL)


def strip_fenced_blocks(text: str) -> list[tuple[int, str]]:
    """Return list of (1-based line number, line text) with fenced code blocks
    AND HTML comments replaced by empty strings (so line numbers stay stable).

    HTML comments are stripped because plan authors commonly use `<!-- ... -->`
    to annotate plans, and comment text containing trigger phrases (e.g.
    "this plan does not add a new tool") would otherwise trip rules like
    `tool-without-permission-tier`."""
    # Strip HTML comments first; preserve line count by replacing with newlines.
    text = HTML_COMMENT_RE.sub(lambda m: "\n" * m.group().count("\n"), text)

    out: list[tuple[int, str]] = []
    in_fence = False
    for i, line in enumerate(text.splitlines(), start=1):
        if FENCE_RE.match(line):
            in_fence = not in_fence
            out.append((i, ""))  # also blank the fence line itself
            continue
        if in_fence:
            out.append((i, ""))
        else:
            out.append((i, line))
    return out


MARKER_RE = re.compile(r"[✅⚠️❓]")


def has_marker_within(lines: list[tuple[int, str]], idx: int, window: int = 3) -> bool:
    """Check if any line within `window` lines (above or below) of idx contains a status marker."""
    n = len(lines)
    lo = max(0, idx - window)
    hi = min(n, idx + window + 1)
    for j in range(lo, hi):
        if MARKER_RE.search(lines[j][1]):
            return True
    return False


# ---------------------------------------------------------------------------
# Repo grep helper
# ---------------------------------------------------------------------------


def repo_grep(pattern: str, repo: Path) -> tuple[bool, str]:
    """Return (found, command_used).
    Prefers `git grep` (fast, respects gitignore, no exclude-flags drift). Falls back
    to `rg`, then portable Python rglob if neither is available. The previous BSD-grep
    fallback was removed — macOS /usr/bin/grep doesn't honor --exclude-dir reliably and
    traverses .git/, blowing past the 10s timeout on real repos."""
    # Prefer git grep when repo is a git working tree (handles ignore rules for free)
    if (repo / ".git").exists():
        # `:!pattern` is a non-magic pathspec exclude; matches only at repo root.
        # For nested dirs (skills/plan-verify/test-fixtures) we need the glob form.
        cmd = ["git", "-C", str(repo), "grep", "-l", "--untracked", "-e", pattern, "--",
               ":!**/test-fixtures/**", ":!.build-loop", ":!.navgator"]
        try:
            r = subprocess.run(cmd, capture_output=True, text=True, timeout=10)
            # git grep exit code: 0=found, 1=not found, 128=error
            if r.returncode in (0, 1):
                return (r.returncode == 0 and bool(r.stdout.strip()), " ".join(cmd))
        except (FileNotFoundError, subprocess.TimeoutExpired):
            pass
    # rg fallback (real binary only; shell function won't be found by subprocess)
    try:
        cmd = ["rg", "-l", "--hidden", "-g", "!.git", "-g", "!node_modules",
               "-g", "!dist", "-g", "!.build-loop", "-g", "!.navgator",
               "-g", "!test-fixtures", "-g", "!__pycache__", pattern, str(repo)]
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=10)
        return (r.returncode == 0 and bool(r.stdout.strip()), " ".join(cmd))
    except (FileNotFoundError, subprocess.TimeoutExpired):
        pass
    # Python-native fallback (no external dep). Scans text files only, skips well-known
    # heavy dirs. Slower than git grep but correct + works without any tools.
    _SKIP = {".git", "node_modules", "dist", ".build-loop", ".navgator", "test-fixtures", "__pycache__"}
    try:
        compiled = re.compile(re.escape(pattern))
    except re.error:
        return (False, "python-fallback:bad-pattern")
    for p in repo.rglob("*"):
        if not p.is_file():
            continue
        if any(part in _SKIP for part in p.parts):
            continue
        try:
            if compiled.search(p.read_text(encoding="utf-8", errors="ignore")):
                return (True, f"python-fallback:rglob (pattern={pattern!r})")
        except OSError:
            continue
    return (False, "python-fallback:rglob (no match)")


# ---------------------------------------------------------------------------
# Rule implementations
# ---------------------------------------------------------------------------


def _finding(**kw: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "claim_text": "",
        "claim_kind": "",
        "subject": {"path": None, "symbol": None, "noun": None},
        "verification_command": None,
        "evidence": {"file": None, "line": None, "snippet": None},
        "result": "inconclusive",
        "marker": None,
        "severity": "INFO",
        "confidence": "medium",
        "rule_id": "",
    }
    base.update(kw)
    return base


# Patterns that capture a path/symbol after a delete/orphan/zero-callers verb.
# Tightened: require the captured token to look like an actual path or module reference
# (contains `/`, ends in `.py`/`.ts`/`.tsx`/`.js`/`.jsx`/`.swift`/`.rb`/`.go`).
DELETE_PATTERNS = [
    re.compile(r"\b(?:delete|deletes?|deleting|drop|drops?|dropping|remove|removes?|removing)\b[^.\n]*?`([^`\n]+)`", re.IGNORECASE),
    re.compile(r"`([^`\n]+)`[^.\n]*?\bhas\s+(?:0|zero)\s+callers?\b", re.IGNORECASE),
]

PATH_LIKE_RE = re.compile(r"(/|\.(?:py|ts|tsx|js|jsx|swift|rb|go|md|sql)\b)")
# Plan-side hedges that mean the author is NOT contradicting themselves —
# they're either describing prior analysis or explicitly partial.
HEDGE_TOKENS_RE = re.compile(
    r"(\bPARTIAL\b|🔄|🟡|\bKEEP\b|\bkeep\b|"
    r"\bextract\b.*\bdelete\b.*\brest\b|"
    r"\bnot\s+dead\b|\bdo\s+not\s+delete\b|"
    r"\bcan\s+deprecate\s+later\b)",
    re.IGNORECASE,
)


def rule_delete_with_callers(plan_path: Path, lines: list[tuple[int, str]], repo: Path | None) -> list[dict[str, Any]]:
    """BLOCKER if 'delete `path`' grep-disproves against repo.
    Tightened to avoid false positives on plans that *describe* orphan analysis."""
    out: list[dict[str, Any]] = []
    if repo is None or not repo.exists():
        return out
    seen: set[tuple[str, int]] = set()
    for idx, (lineno, line) in enumerate(lines):
        if not line:
            continue
        # Skip plan rows that explicitly mark themselves as PARTIAL / KEEP / etc.
        if HEDGE_TOKENS_RE.search(line):
            continue
        for pat in DELETE_PATTERNS:
            for m in pat.finditer(line):
                target = m.group(1).strip()
                if not target or len(target) > 200:
                    continue
                # Must look like a path or filename, not arbitrary text
                if not PATH_LIKE_RE.search(target):
                    continue
                if target.startswith(("http://", "https://", "#")):
                    continue
                key = (target, lineno)
                if key in seen:
                    continue
                seen.add(key)
                grep_pat = re.escape(target)
                found, cmd = repo_grep(grep_pat, repo)
                if found:
                    out.append(_finding(
                        claim_text=line.strip(),
                        claim_kind="delete",
                        subject={"path": target, "symbol": None, "noun": None},
                        verification_command=cmd,
                        evidence={"file": str(plan_path), "line": lineno, "snippet": line.strip()},
                        result="match",
                        severity="BLOCKER",
                        confidence="high",
                        rule_id="delete-with-callers",
                    ))
    return out


# Numeric drift: only fire on summary-style nouns where a count drift is the
# documented example-app failure mode. "callers"/"files"/"routes" routinely
# vary by subject across rows of a table and are NOT internal contradictions.
# The example-app v2.0 leak was orphan-count drift in a totals statement.
NUM_NOUN_RE = re.compile(
    r"(?:total[^.\n]{0,40}|\bremoved?\b[^.\n]{0,40}|\bremaining\b[^.\n]{0,40}|\bonly\b\s+)?"
    r"\*?\*?\b(\d+)\b\s+(orphans?)\b",
    re.IGNORECASE,
)


def rule_numeric_drift(plan_path: Path, lines: list[tuple[int, str]]) -> list[dict[str, Any]]:
    """BLOCKER when an aggregate orphan count appears with different values in the same doc."""
    by_noun: dict[str, list[tuple[int, int, str]]] = {}
    for lineno, line in lines:
        if not line:
            continue
        for m in NUM_NOUN_RE.finditer(line):
            count = int(m.group(1))
            noun = m.group(2).lower().rstrip("s")
            by_noun.setdefault(noun, []).append((count, lineno, line.strip()))
    out: list[dict[str, Any]] = []
    for noun, occurrences in by_noun.items():
        counts = {c for c, _, _ in occurrences}
        if len(counts) >= 2:
            first = occurrences[0]
            for count, lineno, snippet in occurrences[1:]:
                if count != first[0]:
                    out.append(_finding(
                        claim_text=snippet,
                        claim_kind="numeric_count",
                        subject={"path": None, "symbol": None, "noun": noun},
                        verification_command=None,
                        evidence={"file": str(plan_path), "line": lineno, "snippet": snippet},
                        result="match",
                        severity="BLOCKER",
                        confidence="high",
                        rule_id="numeric-drift",
                    ))
    return out


# Route change: phrases like "308 redirect", "remove route", "deprecate path", "rewrite to"
ROUTE_PATTERNS = [
    re.compile(r"\b(?:308|301|307|302)\s+redirect\b", re.IGNORECASE),
    re.compile(r"\bremove\s+route\b", re.IGNORECASE),
    re.compile(r"\bdeprecate\s+(?:the\s+)?(?:path|route|endpoint)\b", re.IGNORECASE),
    re.compile(r"\brewrite\s+to\b", re.IGNORECASE),
]
# Phrasing that means the author is critiquing/rejecting the alternative,
# not asserting they will do it. These suppress the BLOCKER.
REJECTION_HINT_RE = re.compile(
    r"(\beliminated\b|\beliminate\b|"
    r"\bavoid\b|\bavoided\b|\bnot\s+chosen\b|\bnot\s+selected\b|"
    r"\binstead\s+of\b|\brejected\b|\bdrawback\b|\bcon\b|\bconsidered\b|"
    r"\bshared\s+handler\b|\bdual\s+mount\b|\balias\s+export\b|"
    r"\bcan\s+break\b|\bcould\s+break\b|\bbreak\s+clients\b|"
    r"\brationale\b)",
    re.IGNORECASE,
)


def rule_route_change_evidence(plan_path: Path, lines: list[tuple[int, str]]) -> list[dict[str, Any]]:
    """BLOCKER for route-change phrasing without a marker or rejection-hint within 5 lines."""
    out: list[dict[str, Any]] = []
    n = len(lines)
    for idx, (lineno, line) in enumerate(lines):
        if not line:
            continue
        for pat in ROUTE_PATTERNS:
            if pat.search(line):
                # Suppress if a marker is within 5 lines OR the surrounding context
                # signals the author is describing a rejected alternative.
                if has_marker_within(lines, idx, window=5):
                    break
                lo = max(0, idx - 5)
                hi = min(n, idx + 6)
                if any(REJECTION_HINT_RE.search(lines[j][1] or "") for j in range(lo, hi)):
                    break
                out.append(_finding(
                    claim_text=line.strip(),
                    claim_kind="route_removed",
                    subject={"path": None, "symbol": None, "noun": "route"},
                    verification_command=None,
                    evidence={"file": str(plan_path), "line": lineno, "snippet": line.strip()},
                    result="inconclusive",
                    severity="BLOCKER",
                    confidence="medium",
                    rule_id="route-change-evidence",
                ))
                break  # one finding per line
    return out


# Package-state: "<pkg> is unused" / "<pkg> is in package.json"
PKG_UNUSED_RE = re.compile(r"`?([A-Za-z0-9_@/-]+)`?\s+(?:package\s+)?is\s+unused", re.IGNORECASE)
PKG_PRESENT_RE = re.compile(r"`?([A-Za-z0-9_@/-]+)`?\s+is\s+in\s+package\.json", re.IGNORECASE)


def rule_package_state(plan_path: Path, lines: list[tuple[int, str]], repo: Path | None) -> list[dict[str, Any]]:
    """BLOCKER if package.json contradicts the claim."""
    out: list[dict[str, Any]] = []
    if repo is None:
        return out
    pkg_json = repo / "package.json"
    if not pkg_json.exists():
        return out
    try:
        data = json.loads(pkg_json.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return out
    deps = set()
    for key in ("dependencies", "devDependencies", "peerDependencies", "optionalDependencies"):
        deps.update((data.get(key) or {}).keys())
    for lineno, line in lines:
        if not line:
            continue
        for m in PKG_UNUSED_RE.finditer(line):
            pkg = m.group(1).strip("`")
            if pkg in deps:
                # claim says unused, manifest still lists it (could be true unused, but
                # without an import-graph check we treat the contradiction as a WARN only
                # if grep finds NO imports anywhere)
                imports_found, cmd = repo_grep(rf"(from\s+['\"]{re.escape(pkg)}['\"]|require\(['\"]{re.escape(pkg)}['\"])", repo)
                if imports_found:
                    out.append(_finding(
                        claim_text=line.strip(),
                        claim_kind="package_absent",
                        subject={"path": None, "symbol": pkg, "noun": "package"},
                        verification_command=cmd,
                        evidence={"file": str(plan_path), "line": lineno, "snippet": line.strip()},
                        result="match",
                        severity="BLOCKER",
                        confidence="high",
                        rule_id="package-state",
                    ))
        for m in PKG_PRESENT_RE.finditer(line):
            pkg = m.group(1).strip("`")
            if pkg not in deps:
                out.append(_finding(
                    claim_text=line.strip(),
                    claim_kind="package_present",
                    subject={"path": None, "symbol": pkg, "noun": "package"},
                    verification_command=f"jq .dependencies {pkg_json}",
                    evidence={"file": str(plan_path), "line": lineno, "snippet": line.strip()},
                    result="no_match",
                    severity="BLOCKER",
                    confidence="high",
                    rule_id="package-state",
                ))
    return out


# Missing-evidence: factual claim with no marker AND no verification source within 3 lines
FACTUAL_RE = re.compile(
    r"\b(?:we\s+(?:never|always|don't|do\s+not)\s+import|"
    r"is\s+unused|"
    r"has\s+(?:0|zero)\s+(?:callers?|imports?|references?)|"
    r"never\s+imported|"
    r"is\s+(?:dead|orphan(?:ed)?))",
    re.IGNORECASE,
)
VERIFY_HINT_RE = re.compile(r"(verified|verify|grep|rg|`\$\s*[a-z]+`|http[s]?://)", re.IGNORECASE)


def rule_missing_evidence(plan_path: Path, lines: list[tuple[int, str]]) -> list[dict[str, Any]]:
    """WARN if a factual claim has no marker AND no verification hint within 3 lines."""
    out: list[dict[str, Any]] = []
    for idx, (lineno, line) in enumerate(lines):
        if not line:
            continue
        if FACTUAL_RE.search(line):
            if has_marker_within(lines, idx, window=3):
                continue
            # Also accept a verification hint within 3 lines
            n = len(lines)
            lo = max(0, idx - 3)
            hi = min(n, idx + 4)
            has_hint = any(VERIFY_HINT_RE.search(lines[j][1] or "") for j in range(lo, hi))
            if has_hint:
                continue
            out.append(_finding(
                claim_text=line.strip(),
                claim_kind="missing_evidence",
                subject={"path": None, "symbol": None, "noun": None},
                verification_command=None,
                evidence={"file": str(plan_path), "line": lineno, "snippet": line.strip()},
                result="inconclusive",
                severity="WARN",
                confidence="medium",
                rule_id="missing-evidence",
            ))
    return out


PHASE_HEADING_RE = re.compile(r"^#{2,3}\s+Phase\s+\d", re.IGNORECASE)
MILESTONE_RE = re.compile(r"\bmilestones?\b", re.IGNORECASE)

# Decision-quality rule 8: a locked decision should name its falsifier — the
# single observation that would prove it wrong. Fire ONLY on an explicit decision
# heading (### Decision / ## Decision record / **Decision:**) to avoid false
# positives on prose that merely uses the word "decide"; clear when a falsifier /
# revisit-trigger phrase appears within the same section (window of 12 lines).
DECISION_HEADING_RE = re.compile(
    r"^\s*(?:#{2,4}\s+Decision\b|\*\*Decision(?:\s+record)?\b|Decision record\b)",
    re.IGNORECASE,
)
FALSIFIER_RE = re.compile(
    r"\b(falsifier|would prove (?:it|this) wrong|revisit trigger|revisit if|"
    r"prove(?:n|s)? wrong if|disconfirm|invalidate(?:d|s)? if|overturn(?:ed|s)? if)\b",
    re.IGNORECASE,
)


def rule_decision_without_falsifier(plan_path: Path, lines: list[tuple[int, str]]) -> list[dict[str, Any]]:
    """WARN (advisory, doctrine rule 8): a Decision section that names no falsifier.

    Advisory only — flagged in the report, never blocks (user-confirmed
    2026-06-09). Heuristic kept tight to avoid rigidity (doctrine rule 6): fires
    only on an explicit Decision heading with no falsifier/revisit-trigger phrase
    within the next 12 lines.
    """
    out: list[dict[str, Any]] = []
    n = len(lines)
    for idx, (lineno, line) in enumerate(lines):
        if not line or not DECISION_HEADING_RE.search(line):
            continue
        if re.match(r"^\s*##\s+Decision History\s*$", line, re.I):
            continue  # history disposition is not a new decision to falsify
        hi = min(n, idx + 13)
        has_falsifier = any(FALSIFIER_RE.search(lines[j][1] or "") for j in range(idx, hi))
        if has_falsifier:
            continue
        out.append(_finding(
            claim_text=line.strip(),
            claim_kind="decision_without_falsifier",
            verification_command=None,
            evidence={"file": str(plan_path), "line": lineno, "snippet": line.strip()},
            result="inconclusive",
            severity="WARN",
            confidence="low",
            rule_id="decision-without-falsifier",
        ))
    return out


# WP-B item 3: tier-sanity. A `dispatch_tier:` declaration (WP-B item 2) should
# match the work's nature. Two smells, both ADVISORY WARN (doctrine rule 12 +
# never-block, user-confirmed 2026-06-09): a judgment-flavored task pinned to
# `script` (rigidity — a script can't judge), and a mechanical-flavored task
# pinned to `opus` (waste — burning the top tier on a rote task). Heuristic kept
# tight (doctrine rule 6): fire only when the SAME line / its label carries a
# clear judgment or mechanical verb, so format variation never false-positives.
# `frontier` is a recognized tier value (it routes to the Advisor dispatch ladder,
# resolving to Fable) but never trips a sanity WARN — it is the top judgment tier,
# the opposite of the `opus`-on-mechanical waste smell.
_DISPATCH_TIER_RE = re.compile(r"dispatch_tier\s*[:=]\s*[`\"']?(script|haiku|sonnet|opus|frontier)\b", re.IGNORECASE)
_JUDGMENT_VERB_RE = re.compile(
    r"\b(judge|judgment|decide|design|assess|evaluate|weigh|tradeoff|trade-off|"
    r"ambiguous|interpret|review|critique|synthesi[sz]e|recommend|choose)\b",
    re.IGNORECASE,
)
_MECHANICAL_VERB_RE = re.compile(
    r"\b(rename|move|copy|delete a line|bump|reformat|regenerate|find-and-replace|"
    r"find and replace|sed|grep|stamp|sort|dedup(?:e|licate)?|whitespace|lint-fix|"
    r"reorder|mechanical|boilerplate)\b",
    re.IGNORECASE,
)


def rule_tier_sanity(plan_path: Path, lines: list[tuple[int, str]]) -> list[dict[str, Any]]:
    """WARN (advisory, doctrine rule 12): a dispatch_tier that fights the work.

    Two smells, both never-block: judgment task on `script` (rigidity); mechanical
    task on `opus` (waste). The judgment/mechanical signal is read from the same
    line as the tier declaration AND the 2 lines above it (the task description
    usually precedes the tier line), so the check stays tight.
    """
    out: list[dict[str, Any]] = []
    for idx, (lineno, line) in enumerate(lines):
        if not line:
            continue
        m = _DISPATCH_TIER_RE.search(line)
        if not m:
            continue
        tier = m.group(1).lower()
        # Window: the tier line plus up to 2 preceding lines (task description).
        ctx = " ".join(lines[j][1] or "" for j in range(max(0, idx - 2), idx + 1))
        if tier == "script" and _JUDGMENT_VERB_RE.search(ctx):
            out.append(_finding(
                claim_text=line.strip(),
                claim_kind="tier_sanity_judgment_on_script",
                evidence={"file": str(plan_path), "line": lineno, "snippet": line.strip()},
                result="inconclusive", severity="WARN", confidence="low",
                rule_id="tier-sanity-judgment-on-script",
            ))
        elif tier == "opus" and _MECHANICAL_VERB_RE.search(ctx) and not _JUDGMENT_VERB_RE.search(ctx):
            out.append(_finding(
                claim_text=line.strip(),
                claim_kind="tier_sanity_mechanical_on_opus",
                evidence={"file": str(plan_path), "line": lineno, "snippet": line.strip()},
                result="inconclusive", severity="WARN", confidence="low",
                rule_id="tier-sanity-mechanical-on-opus",
            ))
    return out


def rule_scope_split(plan_path: Path, lines: list[tuple[int, str]]) -> list[dict[str, Any]]:
    """INFO when more than 5 Phase headings without a Milestone structure."""
    phase_count = 0
    has_milestone = False
    first_lineno = None
    for lineno, line in lines:
        if not line:
            continue
        if PHASE_HEADING_RE.match(line):
            phase_count += 1
            if first_lineno is None:
                first_lineno = lineno
        if MILESTONE_RE.search(line):
            has_milestone = True
    if phase_count > 5 and not has_milestone:
        return [_finding(
            claim_text=f"{phase_count} Phase headings without Milestone grouping",
            claim_kind="scope_split",
            subject={"path": None, "symbol": None, "noun": "phase"},
            evidence={"file": str(plan_path), "line": first_lineno, "snippet": ""},
            result="match",
            severity="INFO",
            confidence="medium",
            rule_id="scope-split",
        )]
    return []


SHIM_TOKENS = re.compile(r"\b(?:308\s+redirect|rewrite|deprecate)\b", re.IGNORECASE)
ALT_HINT_RE = re.compile(r"\b(?:considered|alternative|shared\s+handler|dual\s+mount|alias\s+export|instead\s+of)\b", re.IGNORECASE)


def rule_less_invasive_shim(plan_path: Path, lines: list[tuple[int, str]]) -> list[dict[str, Any]]:
    """WARN: shim phrasing without nearby 'considered alternatives' line."""
    out: list[dict[str, Any]] = []
    for idx, (lineno, line) in enumerate(lines):
        if not line:
            continue
        if SHIM_TOKENS.search(line):
            n = len(lines)
            lo = max(0, idx - 5)
            hi = min(n, idx + 6)
            has_alt = any(ALT_HINT_RE.search(lines[j][1] or "") for j in range(lo, hi))
            if not has_alt:
                out.append(_finding(
                    claim_text=line.strip(),
                    claim_kind="less_invasive_shim",
                    subject={"path": None, "symbol": None, "noun": None},
                    evidence={"file": str(plan_path), "line": lineno, "snippet": line.strip()},
                    result="inconclusive",
                    severity="WARN",
                    confidence="low",
                    rule_id="less-invasive-shim",
                ))
    return out


# ---------------------------------------------------------------------------
# Security-surface rules (added with security-methodology skill, 2026-05-02)
# ---------------------------------------------------------------------------

# Rule: tool-without-permission-tier
# A plan that introduces a new tool, MCP server, or agent capability MUST declare
# a permission tier (T0–T5 per agent-builder tool-contract.md). Without a tier,
# the implementer cannot pick the right scanner intensity / approval rule.

NEW_TOOL_RE = re.compile(
    r"\b(?:new|add|introduce|expose|register|create)\b[^.\n]{0,40}\b"
    r"(?:tool|mcp\s+server|mcp|plugin|skill|agent\s+capability|function\s+tool|hosted\s+tool)\b",
    re.IGNORECASE,
)
PERMISSION_TIER_RE = re.compile(r"\bT[0-5]\b|\bpermission_tier\b|\bpermission\s+tier\b", re.IGNORECASE)


def rule_tool_without_permission_tier(plan_path: Path, lines: list[tuple[int, str]]) -> list[dict[str, Any]]:
    """BLOCKER: new tool / MCP / plugin / skill introduced in plan without a T0–T5
    permission tier or `permission_tier` keyword within 10 lines."""
    out: list[dict[str, Any]] = []
    n = len(lines)
    for idx, (lineno, line) in enumerate(lines):
        if not line:
            continue
        if NEW_TOOL_RE.search(line):
            lo = max(0, idx - 10)
            hi = min(n, idx + 11)
            has_tier = any(PERMISSION_TIER_RE.search(lines[j][1] or "") for j in range(lo, hi))
            if not has_tier:
                out.append(_finding(
                    claim_text=line.strip(),
                    claim_kind="tool_without_permission_tier",
                    subject={"path": None, "symbol": None, "noun": "tool"},
                    verification_command=None,
                    evidence={"file": str(plan_path), "line": lineno, "snippet": line.strip()},
                    result="inconclusive",
                    severity="BLOCKER",
                    confidence="medium",
                    rule_id="tool-without-permission-tier",
                ))
    return out


# Rule: external-call-without-budget-ceiling
# A plan that introduces a new external API call or LLM call MUST declare a
# per-call or per-run budget (token cap, request count, timeout, $ ceiling).
# Without one, the build is a cost-runaway / DoS surface (LLM04).

NEW_EXTCALL_RE = re.compile(
    r"\b(?:new|add|introduce|integrate|wire\s+up|call|invoke)\b[^.\n]{0,40}\b"
    r"(?:external\s+api|third[\s-]?party\s+api|llm\s+call|openai|anthropic|api\s+request|http\s+fetch|webhook)\b",
    re.IGNORECASE,
)
BUDGET_RE = re.compile(
    r"\b(?:budget|max[_\s-]?tokens?|token\s+cap|timeout|rate[_\s-]?limit|ceiling|cost\s+cap|"
    r"\$\s*\d+|per[_\s-]?run\s+limit|per[_\s-]?call\s+limit)\b",
    re.IGNORECASE,
)


def rule_external_call_without_budget_ceiling(plan_path: Path, lines: list[tuple[int, str]]) -> list[dict[str, Any]]:
    """WARN: new external API or LLM call introduced without a budget / ceiling
    keyword within 10 lines."""
    out: list[dict[str, Any]] = []
    n = len(lines)
    for idx, (lineno, line) in enumerate(lines):
        if not line:
            continue
        if NEW_EXTCALL_RE.search(line):
            lo = max(0, idx - 10)
            hi = min(n, idx + 11)
            has_budget = any(BUDGET_RE.search(lines[j][1] or "") for j in range(lo, hi))
            if not has_budget:
                out.append(_finding(
                    claim_text=line.strip(),
                    claim_kind="external_call_without_budget",
                    subject={"path": None, "symbol": None, "noun": "external_call"},
                    verification_command=None,
                    evidence={"file": str(plan_path), "line": lineno, "snippet": line.strip()},
                    result="inconclusive",
                    severity="WARN",
                    confidence="medium",
                    rule_id="external-call-without-budget-ceiling",
                ))
    return out


# Rule: risk-surface-change-without-threat-model
# A plan that surfaces any risk-surface signal (new tool / MCP / LLM call /
# persistent memory / auth / external API / user-data handling) MUST reference
# a threat-model artifact OR explicitly declare "threat-model: not-applicable: <reason>".

RISK_SURFACE_RE = re.compile(
    r"\b(?:new\s+tool|new\s+mcp|new\s+plugin|new\s+skill|new\s+agent|"
    r"new\s+llm\s+call|llm\s+integration|prompt\s+template|"
    r"persistent\s+memory|vector\s+store|memory\s+store|"
    r"auth(?:entication|orization)?\s+(?:change|flow|gate)|"
    r"identity\s+propagation|permission\s+boundary|"
    r"new\s+(?:external\s+)?api|outbound\s+(?:fetch|request)|"
    r"pii|personal\s+data|credentials|regulated\s+data|user\s+data\s+handling)\b",
    re.IGNORECASE,
)
THREAT_MODEL_RE = re.compile(
    r"\b(?:threat[_\s-]?model|security[_\s-]?review|owasp|asi\d+|llm0\d+|"
    r"security-methodology|security-reviewer|"
    r"threat-model:\s*not[\s-]?applicable)\b",
    re.IGNORECASE,
)


def rule_risk_surface_change_without_threat_model(plan_path: Path, lines: list[tuple[int, str]]) -> list[dict[str, Any]]:
    """BLOCKER: plan surfaces a risk-surface signal without referencing a
    threat-model artifact within the entire document."""
    # Scan the whole doc once for any threat-model reference
    has_threat_model_doc = any(THREAT_MODEL_RE.search(line) for _, line in lines if line)
    if has_threat_model_doc:
        return []
    # No threat-model reference anywhere — flag the FIRST risk-surface signal
    out: list[dict[str, Any]] = []
    for idx, (lineno, line) in enumerate(lines):
        if not line:
            continue
        if RISK_SURFACE_RE.search(line):
            out.append(_finding(
                claim_text=line.strip(),
                claim_kind="risk_surface_change_without_threat_model",
                subject={"path": None, "symbol": None, "noun": "risk_surface"},
                verification_command=None,
                evidence={"file": str(plan_path), "line": lineno, "snippet": line.strip()},
                result="inconclusive",
                severity="BLOCKER",
                confidence="medium",
                rule_id="risk-surface-change-without-threat-model",
            ))
            break  # one finding per plan; the rule is doc-level
    return out


# ---------------------------------------------------------------------------
# Rule: schema-migration-full-chain (priority 10/11, 2026-05-05)
# ---------------------------------------------------------------------------
# Recurring pattern: writer emits keys X, reader expects keys Y, drift goes
# undetected until runtime. Two instances on this branch alone (Chunk 7
# NavGator-lessons sync; Priority 7 index.json key alias).
#
# Trigger when the plan touches schema/serializer/storage files OR mentions
# changes to `to_dict|to_index|asdict|from_dict|from_index|@dataclass`.
# Require at least one of:
#   (a) matching test fixture file in tests/
#   (b) reader-side file (json.loads/json.load callers — heuristic: any
#       *.py path in the plan that's NOT the writer file)
#   (c) explicit override: `override: schema-migration-full-chain` in the
#       plan markdown
# Severity: WARN by default — false-positive risk on greenfield schemas
# where writer + reader land in the same file. WARN doesn't block the gate.

SCHEMA_FILE_RE = re.compile(
    r"(?:^|[\s`(])"                       # path boundary
    r"((?:[\w./-]*?/)?"                   # optional dir prefix
    r"(?:scripts/migrate_[\w_-]+|"        # migration scripts
    r"src/[\w/-]+/(?:schemas|storage)\.py|"  # schemas.py / storage.py
    r"[\w/-]+/_schema\.py))"              # *_schema.py
    r"(?:[\s`):,]|$)",                    # boundary
    re.IGNORECASE,
)
# Method/decorator names that signal serializer changes.
SCHEMA_METHOD_RE = re.compile(
    r"\b(?:to_dict|to_index|asdict|from_dict|from_index)\b|@dataclass\b",
    re.IGNORECASE,
)
# Paths that look like test fixtures: tests/... or .../test_*.py / *_test.py
TEST_PATH_RE = re.compile(
    r"(?:^|[\s`(])"
    r"((?:[\w./-]*?/)?tests?/[\w/-]+\.py|[\w/-]*?test_[\w_-]+\.py|[\w/-]*?[\w_-]+_test\.py)"
    r"(?:[\s`):,]|$)",
    re.IGNORECASE,
)
# Reader-side hints: any .py path mentioned that calls json.load(s) — we
# can't run the import graph from a markdown plan, so we accept ANY .py path
# in the plan beyond the writer files as evidence the reader side is in
# scope. The keyword "reader" / "json.loads" / "json.load" is also enough.
READER_HINT_RE = re.compile(
    r"\b(?:json\.loads?|reader|consumer|deserialize|deserializ|read[_\s-]?side)\b",
    re.IGNORECASE,
)
# Explicit override marker.
OVERRIDE_RE = re.compile(
    r"override\s*:\s*schema-migration-full-chain", re.IGNORECASE,
)


def rule_schema_migration_full_chain(plan_path: Path, lines: list[tuple[int, str]]) -> list[dict[str, Any]]:
    """WARN: plan touches schema/serializer/migration files but lacks
    co-changes for the reader side (test fixture, reader file, or explicit
    override).

    The rule scans the entire plan once: if any line names a schema/migration
    path OR a serializer method, AND no line provides co-change evidence, we
    emit ONE finding pointing at the first triggering line. WARN-only — the
    plan author may still be correct on greenfield schemas; the goal is to
    surface the question so the reader-side gets named explicitly."""
    out: list[dict[str, Any]] = []

    # Single-pass scan — collect signals.
    schema_writer_paths: list[tuple[int, str, str]] = []  # (lineno, path, raw_line)
    serializer_methods: list[tuple[int, str]] = []       # (lineno, raw_line)
    test_paths: set[str] = set()
    reader_hints: list[tuple[int, str]] = []              # (lineno, raw_line)
    has_override = False

    for lineno, line in lines:
        if not line:
            continue
        if OVERRIDE_RE.search(line):
            has_override = True
        for m in SCHEMA_FILE_RE.finditer(line):
            schema_writer_paths.append((lineno, m.group(1), line))
        if SCHEMA_METHOD_RE.search(line):
            serializer_methods.append((lineno, line))
        for m in TEST_PATH_RE.finditer(line):
            test_paths.add(m.group(1))
        if READER_HINT_RE.search(line):
            reader_hints.append((lineno, line))

    # No signal → nothing to flag.
    if not (schema_writer_paths or serializer_methods):
        return out
    # Explicit override silences the rule.
    if has_override:
        return out
    # Co-change satisfied by EITHER a test fixture OR a reader hint.
    if test_paths:
        return out
    if reader_hints:
        return out

    # Pick the first triggering line for the finding evidence.
    if schema_writer_paths:
        lineno, path, raw = schema_writer_paths[0]
        subject_path = path
        snippet = raw.strip()
    else:
        lineno, raw = serializer_methods[0]
        subject_path = None
        snippet = raw.strip()

    out.append(_finding(
        claim_text=snippet,
        claim_kind="schema_migration_full_chain",
        subject={"path": subject_path, "symbol": None, "noun": "schema_migration"},
        verification_command=None,
        evidence={"file": str(plan_path), "line": lineno, "snippet": snippet},
        result="inconclusive",
        severity="WARN",
        confidence="medium",
        rule_id="schema-migration-full-chain",
    ))
    return out


# ---------------------------------------------------------------------------
# Rule: risk-reason-invalid-value (2026-05-08) — `risk_reason:` present in
# frontmatter or plan body with a value outside the canonical 5.
# ---------------------------------------------------------------------------
# Matches a `risk_reason:` line followed by a non-empty value.
RISK_REASON_LINE_RE = re.compile(
    r"^\s*risk_reason\s*:\s*(.+)$", re.IGNORECASE
)
# The five and only five canonical values (exact string match after strip).
RISK_REASON_CANONICAL: frozenset[str] = frozenset({
    "security boundary",
    "persistence contract",
    "runtime protocol",
    "deployment",
    "user trust claim",
})


def rule_risk_reason_invalid_value(plan_path: Path, lines: list[tuple[int, str]]) -> list[dict[str, Any]]:
    """BLOCKER: `risk_reason:` is present but its value is not in the canonical 5.
    Absent `risk_reason:` is always valid. Only fires when a value is given."""
    out: list[dict[str, Any]] = []
    for lineno, line in lines:
        if not line:
            continue
        m = RISK_REASON_LINE_RE.match(line)
        if m:
            value = m.group(1).strip().strip('"').strip("'")
            if value and value not in RISK_REASON_CANONICAL:
                out.append(_finding(
                    claim_text=line.strip(),
                    claim_kind="risk_reason_invalid_value",
                    subject={"path": None, "symbol": None, "noun": "risk_reason"},
                    verification_command=None,
                    evidence={"file": str(plan_path), "line": lineno, "snippet": line.strip()},
                    result="no_match",
                    marker="❌",
                    severity="BLOCKER",
                    confidence="high",
                    rule_id="risk-reason-invalid-value",
                ))
    return out


# ---------------------------------------------------------------------------
# Rule: scope-audit-required (2026-05-08) — `modifies_api: true` without a
# companion `scope_auditor_status:` field in the same plan. WARN-only.
# ---------------------------------------------------------------------------
MODIFIES_API_TRUE_RE = re.compile(
    r"^\s*modifies_api\s*:\s*true\s*$", re.IGNORECASE
)
SCOPE_AUDITOR_STATUS_RE = re.compile(
    r"\bscope_auditor_status\s*:", re.IGNORECASE
)
# Captures the chunk/plan id from adjacent frontmatter. Look for `id:` within
# 20 lines of the `modifies_api: true` line. Falls back to "unknown".
FRONTMATTER_ID_RE = re.compile(r"^\s*id\s*:\s*(.+)$", re.IGNORECASE)


_YAML_KEY_RE = re.compile(r"^\s*[a-z_][a-z0-9_]*\s*:\s*\S")


def _line_has_frontmatter_neighbors(lines: list[tuple[int, str]], idx: int, window: int = 5) -> bool:
    """True when at least two other YAML-shape `key: value` lines appear
    within `window` lines of `idx`. Cheap heuristic that distinguishes a
    genuine frontmatter block from a one-off prose mention."""
    n = len(lines)
    lo = max(0, idx - window)
    hi = min(n, idx + window + 1)
    neighbors = 0
    for j in range(lo, hi):
        if j == idx:
            continue
        text = lines[j][1] or ""
        if _YAML_KEY_RE.match(text):
            neighbors += 1
            if neighbors >= 2:
                return True
    return False


def rule_scope_audit_required(plan_path: Path, lines: list[tuple[int, str]]) -> list[dict[str, Any]]:
    """WARN: `modifies_api: true` is set in plan/chunk frontmatter but no
    `scope_auditor_status:` field follows in the same plan.
    Severity is WARN because the gate is enforced by the orchestrator at
    dispatch time; this rule only surfaces the missing audit trail."""
    # Scan the whole doc once for scope_auditor_status.
    has_audit_status = any(
        SCOPE_AUDITOR_STATUS_RE.search(line) for _, line in lines if line
    )
    if has_audit_status:
        return []
    # Look for modifies_api: true lines.
    out: list[dict[str, Any]] = []
    n = len(lines)
    for idx, (lineno, line) in enumerate(lines):
        if not line:
            continue
        if MODIFIES_API_TRUE_RE.match(line):
            # Suppress prose false-positives: only fire when the line is
            # surrounded by other YAML-shape keys (i.e. inside a frontmatter
            # block), not when it appears as a one-off mention in prose.
            if not _line_has_frontmatter_neighbors(lines, idx):
                continue
            # Find nearest id: within 20 lines above/below.
            lo = max(0, idx - 20)
            hi = min(n, idx + 21)
            chunk_id = "unknown"
            for j in range(lo, hi):
                mid = FRONTMATTER_ID_RE.match(lines[j][1] or "")
                if mid:
                    chunk_id = mid.group(1).strip().strip('"').strip("'")
                    break
            claim = (
                f"modifies_api: true is set on chunk '{chunk_id}' but no "
                "scope_auditor_status field follows — orchestrator will require "
                "a scope-auditor pass before Phase 3 dispatch."
            )
            out.append(_finding(
                claim_text=claim,
                claim_kind="scope_audit_required",
                subject={"path": None, "symbol": None, "noun": "scope_auditor_status"},
                verification_command=None,
                evidence={"file": str(plan_path), "line": lineno, "snippet": line.strip()},
                result="inconclusive",
                severity="WARN",
                confidence="high",
                rule_id="scope-audit-required",
            ))
    return out


# Rule: approach-lenses-missing (2026-05-27) — WARN when a non-trivial
# architecture/workflow/dependency/interface plan omits the clean-sheet vs
# current-constraints comparison. WARN-only: older plans and narrow fixes should
# stay executable, but the planner should see the missing decision surface.
APPROACH_LENSES_PRESENT_RE = re.compile(
    r"^\s*(?:#{1,6}\s*)?Approach Lenses\b|^\s*Approach Lenses\s*:\s*n/a\b",
    re.IGNORECASE,
)
APPROACH_LENSES_SIGNAL_RE = re.compile(
    r"\b("
    r"architecture|workflow|dependency|dependencies|interface|schema|migration|"
    r"contract|refactor|recommendation|recommended|approach|Path A|Path B|"
    r"modular|boundary|endpoint|API"
    r")\b",
    re.IGNORECASE,
)
TRIVIAL_PLAN_RE = re.compile(
    r"\b(single[- ]file|one[- ]line|typo|copy edit|pure config|config only|"
    r"trivial|narrow fix)\b",
    re.IGNORECASE,
)


def rule_approach_lenses_missing(plan_path: Path, lines: list[tuple[int, str]]) -> list[dict[str, Any]]:
    """WARN when a non-trivial plan lacks `## Approach Lenses`.

    The verifier cannot fully know whether a plan is architectural, but it can
    catch the common cases where a recommendation is likely being anchored to
    current debt without naming the clean-sheet alternative."""
    if any(APPROACH_LENSES_PRESENT_RE.search(line) for _, line in lines if line):
        return []
    if any(TRIVIAL_PLAN_RE.search(line) for _, line in lines if line):
        return []
    for lineno, line in lines:
        if not line:
            continue
        if APPROACH_LENSES_SIGNAL_RE.search(line):
            return [_finding(
                claim_text=line.strip(),
                claim_kind="approach_lenses_missing",
                subject={"path": None, "symbol": None, "noun": "Approach Lenses"},
                verification_command=None,
                evidence={"file": str(plan_path), "line": lineno, "snippet": line.strip()},
                result="no_match",
                marker="⚠️",
                severity="WARN",
                confidence="medium",
                rule_id="approach-lenses-missing",
            )]
    return []


# Rule: synthesis-dim-vague-value (2026-05-07) — flag vague values in the
# `synthesis_dimensions:` block (defeats Opus pre-resolution of synthesis).
SYNTHESIS_VAGUE_RE = re.compile(
    r"\b(appropriate|follow\s+existing|match\s+patterns?|as\s+needed|"
    r"see\s+existing|reasonable)\b", re.IGNORECASE)
SYNTHESIS_HEADER_RE = re.compile(r"^\s*synthesis_dimensions\s*:\s*$", re.IGNORECASE)


def iter_synthesis_dimension_entries(lines: list[tuple[int, str]]):
    """Yield (lineno, raw_line) for each entry inside any `synthesis_dimensions:`
    block in the plan. A block ends at the first non-indented, non-blank line.

    Shared between the deterministic vague-value rule and any caller (e.g.
    Phase 1 routing) that needs to count synthesis dimensions. Fenced code
    blocks and HTML comments are already stripped upstream by
    strip_fenced_blocks(). Multiple synthesis_dimensions blocks in a single
    plan are concatenated."""
    n, i = len(lines), 0
    while i < n:
        lineno, line = lines[i]
        if line and SYNTHESIS_HEADER_RE.match(line):
            j = i + 1
            while j < n:
                lj, lline = lines[j]
                if not lline:
                    j += 1
                    continue
                if not re.match(r"^[ \t]+\S", lline):
                    break
                yield lj, lline
                j += 1
            i = j
            continue
        i += 1


def count_synthesis_dimensions(plan_path: Path) -> int:
    """Count entries inside the plan's `synthesis_dimensions:` block(s).

    Used by Phase 1 routing in build-loop's orchestrator: a count > 5
    (i.e. 6 or more entries) signals a synthesis-dense commit that should
    NOT fan out to Sonnet implementers; Phase 3 instead dispatches inline
    at `tier: thinking` (single-context, Opus-class). See
    `agents/build-orchestrator.md` §"Phase 1 routing — synthesis-density
    escalation" and `skills/build-loop/SKILL.md` Phase 1.

    Reuses the same parser as `rule_synthesis_dim_vague_value`; do NOT
    introduce a second parser."""
    text = plan_path.read_text(encoding="utf-8")
    lines = strip_fenced_blocks(text)
    return sum(1 for _ in iter_synthesis_dimension_entries(lines))


def rule_synthesis_dim_vague_value(plan_path: Path, lines: list[tuple[int, str]]) -> list[dict[str, Any]]:
    """BLOCKER: vague value inside a `synthesis_dimensions:` block.
    Block ends at first non-indented, non-blank line."""
    out: list[dict[str, Any]] = []
    for lj, lline in iter_synthesis_dimension_entries(lines):
        colon_idx = lline.find(":")
        value_part = lline[colon_idx + 1:] if colon_idx >= 0 else lline
        if SYNTHESIS_VAGUE_RE.search(value_part):
            out.append(_finding(
                claim_text=lline.strip(), claim_kind="missing_evidence",
                subject={"path": None, "symbol": None, "noun": "synthesis_dimension"},
                evidence={"file": str(plan_path), "line": lj, "snippet": lline.strip()},
                result="no_match", marker="❌", severity="BLOCKER",
                confidence="high", rule_id="synthesis-dim-vague-value"))
    return out


# ---------------------------------------------------------------------------
# Rule: parallel-decision-record (2026-05-21) — BLOCKER when a plan names
# multiple independent/parallel-safe chunks but omits an explicit dispatch
# decision. This prevents build-loop reports from praising parallelism while
# the actual execution path silently serializes independent work.
# ---------------------------------------------------------------------------

PARALLEL_SIGNAL_RE = re.compile(
    r"\b(independent|parallel[- ]safe|parallelizable|fan[- ]out|concurrent)\b",
    re.IGNORECASE,
)
PARALLEL_DECISION_RE = re.compile(
    r"\b(parallel_batch|parallel_skipped_reason)\b",
    re.IGNORECASE,
)
CHUNK_ID_RE = re.compile(r"\b(?:C|chunk[-_ ]?)(\d+)\b", re.IGNORECASE)


def rule_parallel_decision_record(
    plan_path: Path, lines: list[tuple[int, str]]
) -> list[dict[str, Any]]:
    """BLOCKER if a multi-chunk plan claims independent/parallel-safe work
    without recording the dispatch decision.

    The rule is intentionally opt-in by text signal: it only fires after the
    plan itself says the work is independent/parallel-safe/concurrent. That
    avoids guessing dependencies from file lists while still enforcing the
    high-value case that caused the feedback item.
    """
    chunk_ids: set[str] = set()
    signal_line: tuple[int, str] | None = None
    has_decision = False

    for lineno, line in lines:
        if not line:
            continue
        for match in CHUNK_ID_RE.finditer(line):
            chunk_ids.add(match.group(1))
        if PARALLEL_SIGNAL_RE.search(line) and signal_line is None:
            signal_line = (lineno, line)
        if PARALLEL_DECISION_RE.search(line):
            has_decision = True

    if len(chunk_ids) < 2 or signal_line is None or has_decision:
        return []

    lineno, line = signal_line
    return [_finding(
        claim_text=(
            "Plan identifies multiple independent/parallel-safe chunks but "
            "does not record `parallel_batch` or `parallel_skipped_reason`."
        ),
        claim_kind="parallel_decision_missing",
        subject={"path": None, "symbol": None, "noun": "dispatch_plan"},
        verification_command=None,
        evidence={"file": str(plan_path), "line": lineno, "snippet": line.strip()},
        result="no_match",
        severity="BLOCKER",
        confidence="high",
        rule_id="parallel-decision-record",
    )]


# ---------------------------------------------------------------------------
# Rule: no-stop-language (2026-05-30) — WARN when a plan step contains
# phrasing that would halt the build loop to wait for human input.
#
# build-loop's autonomy policy (v0.19.0): the loop NEVER stops except for
# three gates: (a) production push/deploy/publish/migration, (b) destructive
# delete/drop/purge, (c) major user-impacting decision. All other stop/halt/
# ask language in plan steps is a bug in the plan, not an intentional gate.
#
# Exemption: if the same step text contains a production-push, destructive-
# delete, or major-decision keyword the finding is suppressed, because those
# are the three legitimate gates. Keep the exemption simple — a single-word
# set match is enough and avoids NLP over-engineering.
#
# Severity: WARN (advisory — surfaces in plan-verify findings, does not
# hard-block; consistent with the repo's advisory-lint pattern for style
# issues that don't contradict ground truth).
# ---------------------------------------------------------------------------

# Phrases that signal an unintentional stop-the-loop step.
_STOP_PHRASES: list[re.Pattern[str]] = [re.compile(p, re.IGNORECASE) for p in [
    r"\bhalt\b",
    r"\bpause\s+(?:and\s+)?confirm(?:ation)?\b",
    r"\bpause\s+for\s+(?:user\s+)?confirm(?:ation)?\b",
    r"\bwait\s+for\s+(?:the\s+)?(?:user|approval)\b",
    r"\bask\s+(?:the\s+)?user\b",
    r"\bask\s+for\s+(?:user\s+)?confirm(?:ation)?\b",
    r"\bstop\s+and\s+confirm\b",
    r"\bblock\s+until\b",
    r"\bmanual\s+approval\b",
    r"\bhuman\s+approval\b",
    r"\brequires?\s+confirm(?:ation)?\b",
    r"\bconfirm\s+before\b",
]]

# Keywords whose presence in the same step text exempts the finding.
# Covers the three legitimate gates: production push, destructive delete,
# major user-impacting decision.
_STOP_EXEMPT_RE = re.compile(
    r"\b(?:production|deploy(?:ment)?|publish|migrate|migration|"
    r"delete|drop\s+table|purge|"
    r"user_impact|platform\s+decision)\b",
    re.IGNORECASE,
)


def rule_no_stop_language(plan_path: Path, lines: list[tuple[int, str]]) -> list[dict[str, Any]]:
    """WARN: a plan step contains stop/halt/ask phrasing that contradicts
    build-loop's autonomy policy. Exempt when the same line also contains a
    production-push, destructive-delete, or major-decision keyword — those are
    the three legitimate gates where confirmation IS required."""
    out: list[dict[str, Any]] = []
    for lineno, line in lines:
        if not line:
            continue
        # Check each stop phrase independently so the finding names the match.
        for pat in _STOP_PHRASES:
            m = pat.search(line)
            if not m:
                continue
            # Exempt: legitimate gate keyword also present in this line.
            if _STOP_EXEMPT_RE.search(line):
                break  # one exemption covers all phrases on this line
            matched_text = m.group(0)
            out.append(_finding(
                claim_text=line.strip(),
                claim_kind="no_stop_language",
                subject={"path": None, "symbol": None, "noun": "stop_phrase"},
                verification_command=None,
                evidence={"file": str(plan_path), "line": lineno, "snippet": line.strip()},
                result="match",
                marker="⚠️",
                severity="WARN",
                confidence="high",
                rule_id="no-stop-language",
            ))
            break  # one finding per line (the first matching phrase is enough)
    return out


# ---------------------------------------------------------------------------
# Rule: reads-from-dependency (2026-05-31) — BLOCKER when a code-shipping
# plan is missing a `## Depends-on (reads-from)` section, or when any entry
# in that section is marked `unverified`.
#
# Motivation: a build shipped code reading `state.json.runs[].security_findings[]`
# — a path nothing writes — so the feature was silently inert. The gap
# surfaced only as a report footnote. An unmet read-dependency must be a
# BLOCKING unknown, not a footnote.
#
# A plan "ships code" when it mentions at least one file path that looks like
# source code (contains a code extension or a `scripts/` / `src/` / `agents/`
# prefix). Doc-only and UI-only plans that name no code paths are exempt.
#
# The `## Depends-on (reads-from)` section format (per phase-2-plan.md):
#   ## Depends-on (reads-from)
#   - `<data-path-or-contract>` — verified
#   - `<data-path-or-contract>` — unverified
#
# Any entry that ends in `unverified` (case-insensitive, after the last `—`
# or `-`) triggers a BLOCKER. An explicit override line
# `override: reads-from-dependency` silences the entire rule.
# ---------------------------------------------------------------------------

# Heading matcher — accepts optional leading `##` and any common markdown
# heading style for the section.
_READS_FROM_HEADING_RE = re.compile(
    r"^\s*#{1,4}\s+Depends-on\s+\(reads-from\)",
    re.IGNORECASE,
)

# A plan "ships code" when it names at least one source-code-looking path.
# We deliberately keep this narrow to avoid flagging pure-doc or pure-config
# plans that never touch code.
_CODE_PATH_RE = re.compile(
    r"(?:^|[\s`(])"
    r"((?:scripts|src|agents|skills|packages)/[\w./-]+\.\w+"
    r"|[\w./-]+\.(?:py|ts|tsx|js|jsx|swift|rb|go|sh)\b)",
    re.IGNORECASE,
)

# An entry in the section is `unverified` when its status token matches.
# Matches lines like:  - `path.json.runs[]` — unverified
#                      - state.json.runs[].field - unverified
_UNVERIFIED_ENTRY_RE = re.compile(
    r"(?:—|-)\s*unverified\s*$",
    re.IGNORECASE,
)

_READS_FROM_OVERRIDE_RE = re.compile(
    r"override\s*:\s*reads-from-dependency",
    re.IGNORECASE,
)


def rule_reads_from_dependency(
    plan_path: Path, lines: list[tuple[int, str]]
) -> list[dict[str, Any]]:
    """BLOCKER: code-shipping plan missing `## Depends-on (reads-from)` section,
    or any entry in that section is marked `unverified`.

    Exempt when:
    - The plan names no source-code paths (doc/config/UI-only plans).
    - An explicit `override: reads-from-dependency` line appears in the plan.
    """
    # Explicit override silences the rule.
    if any(_READS_FROM_OVERRIDE_RE.search(line) for _, line in lines if line):
        return []

    # Does the plan ship code?
    ships_code = any(_CODE_PATH_RE.search(line) for _, line in lines if line)
    if not ships_code:
        return []

    # Find the section heading.
    section_lineno: int | None = None
    for lineno, line in lines:
        if line and _READS_FROM_HEADING_RE.match(line):
            section_lineno = lineno
            break

    if section_lineno is None:
        # Section is missing entirely on a code-shipping plan.
        return [_finding(
            claim_text=(
                "Plan ships code but has no `## Depends-on (reads-from)` section. "
                "Add the section listing every data path / contract the new code reads, "
                "each with status `verified` or `unverified`."
            ),
            claim_kind="reads_from_missing",
            subject={"path": None, "symbol": None, "noun": "Depends-on (reads-from)"},
            verification_command=None,
            evidence={"file": str(plan_path), "line": 1, "snippet": ""},
            result="no_match",
            marker="❌",
            severity="BLOCKER",
            confidence="high",
            rule_id="reads-from-dependency",
        )]

    # Section exists — scan its entries for `unverified` status.
    out: list[dict[str, Any]] = []
    in_section = False
    for lineno, line in lines:
        if not line:
            continue
        if lineno == section_lineno:
            in_section = True
            continue
        if in_section:
            # Section ends at the next heading of depth ≤ 4.
            if re.match(r"^\s*#{1,4}\s+\S", line):
                break
            if _UNVERIFIED_ENTRY_RE.search(line):
                out.append(_finding(
                    claim_text=line.strip(),
                    claim_kind="reads_from_unverified",
                    subject={"path": None, "symbol": None, "noun": "reads-from entry"},
                    verification_command=None,
                    evidence={"file": str(plan_path), "line": lineno, "snippet": line.strip()},
                    result="no_match",
                    marker="❌",
                    severity="BLOCKER",
                    confidence="high",
                    rule_id="reads-from-dependency",
                ))
    return out


# ---------------------------------------------------------------------------
# Rule: activation-map-required (2026-06-12) — BLOCKER when a plan proposes a
# NEW event-driven / call-site-dependent component (stop hook, SessionStart,
# PreToolUse/PostToolUse, cron, launchd, watcher, git hook, webhook, gate, …)
# but omits an `## Activation Map` section, OR the section's entries omit the
# `verified-live:` key.
#
# Motivation: build-loop's recurring failure class is "machinery built,
# activation path never verified" — 4 live instances in one week (a WARN gated
# on a dict that int()'d to 0; state_finalize reading execution.phase when
# inline runs write top-level phase; repo-level codex hooks that never fired;
# run-identity reuse silently skipping records). Each was machinery that
# compiled green but whose trigger never fired. This rule forces the plan to
# name, per dormant-risk component, the concrete host event / call site AND
# whether activation was verified live (yes) or is still pending.
#
# Detection (kept tight to avoid false positives, but honest about the cost:
# when this rule misses a section-less plan, plan-critic grades only plans that
# HAVE the section — a miss here means no catch anywhere — so recall on
# realistic spec phrasing matters): mirror the keyword-proximity approach of
# rule_risk_surface_change_without_threat_model — an activation token plus a
# creation word within a ±1-line window (spec prose routinely splits the verb
# from the component sentence). Doc-only / pure-refactor plans that never
# propose new event-driven machinery are exempt (no false positives).
#
# The `## Activation Map` section format (per phase-2-plan.md step 3c):
#   ## Activation Map
#   - <component> — trigger: <event-or-call-site> — verified-live: yes|pending
#
# Each entry must carry `trigger:` AND `verified-live:`. An entry missing
# `verified-live:` triggers a BLOCKER (the whole point is to make the
# verified/pending state explicit); an entry whose value is `pending` triggers
# a WARN — at plan acceptance a `pending` activation is an unverified claim, not
# a pass (phase-2-plan.md 3c: "the plan does not close while a component's
# activation is unconfirmed"). An explicit override line
# `override: activation-map-exempt` silences the entire rule.
# ---------------------------------------------------------------------------

# Activation tokens — STRONG: each names host-event / scheduled / call-site
# machinery whose trigger is unambiguous. Fire on their own (with a creation
# word on the same line).
_ACTIVATION_STRONG_TOKEN_RE = re.compile(
    r"\b(?:stop\s+hook|sessionstart|pretooluse|posttooluse|cron|launchd|"
    r"watcher|git\s+hook|pre-commit|post-commit|webhook|"
    # qualified multiword hook forms (bare "hook(s)" stays out — React hooks):
    r"(?:repo-level|lifecycle|codex|claude(?:\s+code)?|session|host)\s+hooks?|"
    r"hooks?\.json)\b",
    re.IGNORECASE,
)
# Activation tokens — SOFT: overloaded words (`gate`, `fires on`, `triggered
# by`) that also describe inline algorithmic branches. They fire only when an
# activation-context word (hook/event/trigger/host/scheduler/lifecycle/…) is
# ALSO present on the line — otherwise an inline "relevance gate inside foo.ts"
# would false-positive. False-positive suppression > recall (brief).
_ACTIVATION_SOFT_TOKEN_RE = re.compile(
    r"\b(?:gate|fires\s+(?:on|for|at|when)|triggered\s+by)\b",
    re.IGNORECASE,
)
_ACTIVATION_CONTEXT_RE = re.compile(
    r"\b(?:hook|event|lifecycle|session|host|scheduler|scheduled|"
    r"startup|shutdown|commit|deploy|webhook|cron|launchd|watcher|"
    r"posttooluse|pretooluse|sessionstart)\b",
    re.IGNORECASE,
)
# Words implying the component is being created in THIS plan (not merely
# referenced as existing machinery). Required on the same line as an
# activation token for the dormant-risk signal to fire.
_ACTIVATION_CREATE_RE = re.compile(
    r"\b(?:new|add|adds?|adding|create|creates?|creating|ship|ships?|"
    r"wire|wires?|wiring|install|installs?|installing|introduce|introduces?|"
    r"introducing|build|builds?|building)\b",
    re.IGNORECASE,
)
# Negation guard: a token line that explicitly says the machinery is NOT
# changing must never fire, even when a neighboring line carries a create verb
# ("Vercel cron … stays as-is" beside an unrelated "add X" bullet).
_ACTIVATION_NEGATION_RE = re.compile(
    r"\b(?:as-is|as\s+is|unchanged|stays?\s+as|no\s+(?:infra\s+)?changes?|"
    r"off\s+the\s+critical\s+path|already\s+(?:exists?|wired|installed|present)|"
    r"not\s+(?:change[ds]?|touch(?:ed)?|modif(?:y|ied)))\b",
    re.IGNORECASE,
)


def _line_has_activation_token(line: str) -> bool:
    """A strong activation token, or a soft token qualified by context."""
    if _ACTIVATION_STRONG_TOKEN_RE.search(line):
        return True
    return bool(_ACTIVATION_SOFT_TOKEN_RE.search(line) and _ACTIVATION_CONTEXT_RE.search(line))


def _nearest_nonblank(lines: list[tuple[int, str]], idx: int, step: int) -> str:
    """The nearest non-blank line in direction `step` (max 2 hops), else ''."""
    j = idx + step
    hops = 0
    while 0 <= j < len(lines) and hops < 2:
        if (lines[j][1] or "").strip():
            return lines[j][1]
        j += step
        hops += 1
    return ""


def _dormant_signal_at(lines: list[tuple[int, str]], idx: int) -> bool:
    """True when lines[idx] carries an activation token AND a creation word
    appears on the line or its nearest non-blank neighbors (spec prose splits
    verb from component: a '## What to build' heading above a blank line, or
    'Ship:' headers). A token line that negates change never fires."""
    line = lines[idx][1] or ""
    if not _line_has_activation_token(line):
        return False
    if _ACTIVATION_NEGATION_RE.search(line):
        return False
    for cand in (line, _nearest_nonblank(lines, idx, -1), _nearest_nonblank(lines, idx, +1)):
        if cand and _ACTIVATION_CREATE_RE.search(cand):
            return True
    return False
# Section heading — accepts optional leading `##` / any markdown heading depth.
_ACTIVATION_MAP_HEADING_RE = re.compile(
    r"^\s*#{1,4}\s+Activation\s+Map\b",
    re.IGNORECASE,
)
# Anchored: only a line that IS the declaration counts — quoting the token in
# prose ("Do NOT use `override: …`") must not silence the rule.
_ACTIVATION_OVERRIDE_RE = re.compile(
    r"^\s*(?:[-*]\s*)?override\s*:\s*activation-map-exempt",
    re.IGNORECASE,
)
# An entry inside the section: a bullet that names a trigger. The verified-live
# key is what the rule audits — an entry with `trigger:` but no `verified-live:`
# is a defect (activation state left implicit).
_ACTIVATION_TRIGGER_KEY_RE = re.compile(r"\btrigger\s*:", re.IGNORECASE)
_ACTIVATION_VERIFIED_KEY_RE = re.compile(r"\bverified-live\s*:", re.IGNORECASE)
# Captures the verified-live value so `pending` can be flagged (WARN) distinctly
# from a verified `yes`. Trailing punctuation is stripped by the caller.
_ACTIVATION_VERIFIED_VALUE_RE = re.compile(r"\bverified-live\s*:\s*(\S+)", re.IGNORECASE)


def rule_activation_map_required(
    plan_path: Path, lines: list[tuple[int, str]]
) -> list[dict[str, Any]]:
    """BLOCKER: a plan proposes a NEW event-driven / call-site-dependent
    component (activation token + creation word on the same line) but omits an
    `## Activation Map` section, OR a section entry that names a `trigger:`
    omits the `verified-live:` key.

    Exempt when:
    - The plan proposes no new dormant-risk machinery (no line carries both an
      activation token and a creation word) — doc-only / refactor-only plans.
    - An explicit `override: activation-map-exempt` line appears in the plan.
    """
    # Explicit override silences the rule.
    if any(_ACTIVATION_OVERRIDE_RE.match(line) for _, line in lines if line):
        return []

    # Does the plan propose new dormant-risk machinery? Signal lives on a
    # single line (creation word + activation token, tight proximity).
    dormant_signal: tuple[int, str] | None = None
    for idx, (lineno, line) in enumerate(lines):
        if not line:
            continue
        if _dormant_signal_at(lines, idx):
            dormant_signal = (lineno, line)
            break
    if dormant_signal is None:
        return []

    # Find the section heading.
    section_lineno: int | None = None
    for lineno, line in lines:
        if line and _ACTIVATION_MAP_HEADING_RE.match(line):
            section_lineno = lineno
            break

    if section_lineno is None:
        # Section missing entirely on a dormant-risk plan — exactly one finding.
        sig_lineno, sig_line = dormant_signal
        return [_finding(
            claim_text=(
                "Plan proposes a new event-driven / call-site-dependent component "
                "but has no `## Activation Map` section. Add the section listing "
                "every dormant-risk component with `trigger: <event-or-call-site>` "
                "and `verified-live: yes|pending`."
            ),
            claim_kind="activation_map_missing",
            subject={"path": None, "symbol": None, "noun": "Activation Map"},
            verification_command=None,
            evidence={"file": str(plan_path), "line": sig_lineno, "snippet": sig_line.strip()},
            result="no_match",
            marker="❌",
            severity="BLOCKER",
            confidence="high",
            rule_id="activation-map-required",
        )]

    # Section exists — every entry that names a `trigger:` must also carry a
    # `verified-live:` key. Scan from the heading to the next heading of depth ≤4.
    out: list[dict[str, Any]] = []
    in_section = False
    saw_trigger_entry = False
    for lineno, line in lines:
        if not line:
            continue
        if lineno == section_lineno:
            in_section = True
            continue
        if in_section:
            if re.match(r"^\s*#{1,4}\s+\S", line):
                break
            if _ACTIVATION_TRIGGER_KEY_RE.search(line):
                saw_trigger_entry = True
                if not _ACTIVATION_VERIFIED_KEY_RE.search(line):
                    out.append(_finding(
                        claim_text=line.strip(),
                        claim_kind="activation_map_entry_missing_verified_live",
                        subject={"path": None, "symbol": None, "noun": "Activation Map entry"},
                        verification_command=None,
                        evidence={"file": str(plan_path), "line": lineno, "snippet": line.strip()},
                        result="no_match",
                        marker="❌",
                        severity="BLOCKER",
                        confidence="high",
                        rule_id="activation-map-required",
                    ))
                else:
                    m = _ACTIVATION_VERIFIED_VALUE_RE.search(line)
                    value = (m.group(1) if m else "").strip().lower().rstrip(".,;:)")
                    if value.startswith("pending"):
                        # `pending` is not a pass at plan acceptance — the activation
                        # claim is unverified. WARN (advisory), not BLOCKER: a plan
                        # legitimately opens with pending entries, but each must map to
                        # a verification task before Report (phase-2-plan.md 3c).
                        out.append(_finding(
                            claim_text=line.strip(),
                            claim_kind="activation_map_entry_verified_live_pending",
                            subject={"path": None, "symbol": None, "noun": "Activation Map entry"},
                            verification_command=None,
                            evidence={"file": str(plan_path), "line": lineno, "snippet": line.strip()},
                            result="inconclusive",
                            marker="⚠️",
                            severity="WARN",
                            confidence="high",
                            rule_id="activation-map-required",
                        ))
    if not saw_trigger_entry:
        # A bare heading with zero entries is not a map — the dormant component
        # the signal fired on is still unmapped.
        sig_lineno, sig_line = dormant_signal
        out.append(_finding(
            claim_text=(
                "`## Activation Map` section is present but empty — the plan's "
                "dormant-risk component has no `trigger:`/`verified-live:` entry."
            ),
            claim_kind="activation_map_empty",
            subject={"path": None, "symbol": None, "noun": "Activation Map"},
            verification_command=None,
            evidence={"file": str(plan_path), "line": sig_lineno, "snippet": sig_line.strip()},
            result="no_match",
            marker="❌",
            severity="BLOCKER",
            confidence="high",
            rule_id="activation-map-required",
        ))
    return out


# ---------------------------------------------------------------------------
# Runner
# ---------------------------------------------------------------------------


_UI_CONTAINER_HEADING_RE = re.compile(r"^\s*##\s+UI Container Contract\s*$", re.IGNORECASE)
_UI_CONTAINER_FIELD_RE = re.compile(
    r"^\s*[-*]\s+(?:\*\*)?(Container|Constrained case|Text fit|Rendered probe)(?:\*\*)?\s*:\s*(.*)$",
    re.IGNORECASE,
)
_UI_CONTAINER_PLACEHOLDER_RE = re.compile(r"^(?:tbd|todo|unknown|n/?a|none|pending)\.?$", re.IGNORECASE)


def rule_ui_container_contract(
    plan_path: Path, lines: list[tuple[int, str]], ui_target: str | None
) -> list[dict[str, Any]]:
    """BLOCKER for UI plans that omit the actual container/text-fit probe.

    A render can only prove fit at a named constraint. Requiring these four
    fields makes the decision and the intended probe visible before code is
    written; the visual-evidence gate checks the executed probe later.
    """
    if not ui_target:
        return []
    heading_index = next((i for i, (_, line) in enumerate(lines) if _UI_CONTAINER_HEADING_RE.match(line)), None)
    if heading_index is None:
        return [_finding(
            claim_text="UI plan needs a `## UI Container Contract` section before implementation.",
            claim_kind="ui_container_missing",
            subject={"path": None, "symbol": None, "noun": "UI Container Contract"},
            evidence={"file": str(plan_path), "line": 1, "snippet": ""},
            result="no_match", marker="❌", severity="BLOCKER", confidence="high",
            rule_id="ui-container-contract",
        )]

    fields: dict[str, tuple[int, str]] = {}
    for lineno, line in lines[heading_index + 1:]:
        if re.match(r"^\s*#{1,2}\s+", line):
            break
        match = _UI_CONTAINER_FIELD_RE.match(line)
        if match:
            fields[match.group(1).lower()] = (lineno, match.group(2).strip())

    out: list[dict[str, Any]] = []
    for field in ("container", "constrained case", "text fit", "rendered probe"):
        entry = fields.get(field)
        if entry and entry[1] and not _UI_CONTAINER_PLACEHOLDER_RE.fullmatch(entry[1]):
            continue
        out.append(_finding(
            claim_text=f"UI Container Contract needs a concrete `{field}` value.",
            claim_kind="ui_container_field_missing",
            subject={"path": None, "symbol": None, "noun": field},
            evidence={"file": str(plan_path), "line": entry[0] if entry else lines[heading_index][0],
                      "snippet": entry[1] if entry else lines[heading_index][1]},
            result="no_match", marker="❌", severity="BLOCKER", confidence="high",
            rule_id="ui-container-contract",
        ))
    return out


def _ui_contract_pins(text: str) -> list[str]:
    """Ignore examples, including tilde fences and longer outer fences."""
    pins = []
    fence = ""
    for line in HTML_COMMENT_RE.sub(" ", text).splitlines():
        if line.startswith(("    ", "\t")):
            continue
        line = line.lstrip(" ")
        if fence:
            if line.startswith(fence) and not line.rstrip().strip(fence[0]):
                fence = ""
        elif opening := re.match(r"`{3,}|~{3,}", line):
            fence = opening.group()
        elif line.startswith("UI contract SHA-256:"):
            pins.append(line.partition(":")[2].strip())
    return pins


def rule_ui_contract(plan_path: Path, text: str, contract: Path | None,
                     digest: str | None, ui_target: str | None) -> list[dict[str, Any]]:
    if contract is None and digest is None and "UI contract SHA-256:" not in text:
        return []
    pins = _ui_contract_pins(text)
    if not pins and contract is None and digest is None:
        return []
    if contract is None or not digest:
        issue = "Supply both --ui-contract and --ui-contract-sha256."
    else:
        try:
            from ui_intent_evidence import load_contract
            approved = load_contract(contract, digest)
            if ui_target and approved["target"] != ui_target:
                raise ValueError("target differs from --ui-target")
        except (ImportError, OSError, ValueError) as exc:
            issue = f"Cannot verify the approved UI contract: {exc}"
        else:
            if pins == [digest]:
                return []
            issue = "Include exactly one UI contract SHA-256: <digest> line outside examples."
    return [_finding(
        claim_text=issue, claim_kind="ui_contract",
        subject={"path": str(contract) if contract else None, "symbol": None, "noun": "UI contract"},
        evidence={"file": str(plan_path), "line": 1, "snippet": ""},
        result="no_match", marker="❌", severity="BLOCKER", confidence="high", rule_id="ui-contract",
    )]


# Task contract: plans that define tasks (`### Task N: <title>`, `### T-N`,
# `### Chunk N`) are checked by Easy Terminal's native checker
# (`et task contract check --json`): each task needs a purpose, a deliverable
# (a result, not an activity), observable done-when checks, boundaries naming an
# exclusion, and an owner; a multi-task plan needs `## Intent` with `End state:`.
# Checker errors are BLOCKERs, its warnings WARN. Opt-in by shape: plans without
# task headings are not checked. `override: task-contract-exempt — <reason>`
# silences the rule. When no checker is installed the rule reports INFO and
# passes, so plans still verify on hosts without Easy Terminal.
_TASK_HEADING_RE = re.compile(r"^\s{0,3}#{2,4}\s+(?:Task\b|Chunk\s*\d|T-\d)", re.IGNORECASE)
_TASK_CONTRACT_OVERRIDE_RE = re.compile(r"override:\s*task-contract-exempt\b", re.IGNORECASE)
TASK_CONTRACT_BIN_ENV = "BUILD_LOOP_TASK_CONTRACT_BIN"
_INSTALLED_EZ_PTYD = "/Applications/Easy Terminal.app/Contents/Resources/bin/ez-ptyd"


def _task_contract_argv(plan_path: Path) -> list[str] | None:
    """The checker command, or None when no checker is installed."""
    override = os.environ.get(TASK_CONTRACT_BIN_ENV)
    if override:
        return [override, "task-contract", "check", "--json", str(plan_path)]
    found = shutil.which("ez-ptyd")
    if found:
        return [found, "task-contract", "check", "--json", str(plan_path)]
    if os.access(_INSTALLED_EZ_PTYD, os.X_OK):
        return [_INSTALLED_EZ_PTYD, "task-contract", "check", "--json", str(plan_path)]
    et = shutil.which("et")
    if et:
        return [et, "task", "contract", "check", "--json", str(plan_path)]
    return None


def rule_task_contract(plan_path: Path, lines: list[tuple[int, str]]) -> list[dict[str, Any]]:
    headings = [lineno for lineno, line in lines if line and _TASK_HEADING_RE.match(line)]
    if not headings:
        return []
    if any(line and _TASK_CONTRACT_OVERRIDE_RE.search(line) for _, line in lines):
        return []

    def info(text: str) -> list[dict[str, Any]]:
        return [_finding(claim_text=text, claim_kind="task_contract_unchecked",
                         subject={"path": None, "symbol": None, "noun": "task contract"},
                         evidence={"file": str(plan_path), "line": headings[0], "snippet": ""},
                         result="inconclusive", severity="INFO", confidence="high",
                         rule_id="task-contract")]

    argv = _task_contract_argv(plan_path)
    if argv is None:
        return info("Task contract not checked: no Easy Terminal checker (`ez-ptyd task-contract` / `et task contract`) is installed.")
    try:
        proc = subprocess.run(argv, capture_output=True, text=True, timeout=20)
        report = json.loads(proc.stdout)
    except (OSError, subprocess.TimeoutExpired, json.JSONDecodeError) as exc:
        return info(f"Task contract not checked: checker did not return a report ({type(exc).__name__}).")
    if not isinstance(report, dict) or "findings" not in report:
        return info("Task contract not checked: checker returned an unexpected report.")

    out: list[dict[str, Any]] = []
    for f in report.get("findings") or []:
        n = f.get("task")
        line = headings[n - 1] if isinstance(n, int) and 0 < n <= len(headings) else headings[0]
        where = f"task {n}" if n else "plan"
        out.append(_finding(
            claim_text=f"{where} {f.get('field', '')}: {f.get('message', '')}",
            claim_kind=f"task_contract_{f.get('code', 'finding')}",
            subject={"path": None, "symbol": f"task {n}" if n else None, "noun": f.get("field")},
            verification_command=" ".join(argv[:-1] + ["<plan>"]),
            evidence={"file": str(plan_path), "line": line, "snippet": ""},
            result="no_match", marker="❌" if f.get("level") == "error" else None,
            severity="BLOCKER" if f.get("level") == "error" else "WARN",
            confidence="high", rule_id="task-contract",
        ))
    return out


def run_all(plan_path: Path, repo: Path | None, ui_target: str | None = None,
            run_id: str | None = None, require_reuse: bool = False,
            ui_contract: Path | None = None, ui_contract_sha256: str | None = None) -> list[dict[str, Any]]:
    text = plan_path.read_text(encoding="utf-8")
    lines = strip_fenced_blocks(text)
    findings: list[dict[str, Any]] = []
    if repo:
        for issue in module_boundaries.check(repo):
            findings.append(_finding(rule_id="module-boundaries", claim_kind="dependency", claim_text=issue,
                evidence={"file": str(repo / "module-boundaries.json"), "line": 1, "snippet": ""},
                severity="BLOCKER", confidence="high", result="violation", marker="❌"))
    for issue in reuse_plan.verify(lines, repo, require_reuse):
        findings.append(_finding(rule_id="reuse-assessment", claim_kind="reuse", claim_text=issue,
            evidence={"file": str(plan_path), "line": 1, "snippet": ""},
            severity="BLOCKER", confidence="high", result="no_match", marker="❌"))
    findings.extend(rule_delete_with_callers(plan_path, lines, repo))
    findings.extend(rule_numeric_drift(plan_path, lines))
    findings.extend(rule_route_change_evidence(plan_path, lines))
    findings.extend(rule_package_state(plan_path, lines, repo))
    findings.extend(rule_missing_evidence(plan_path, lines))
    findings.extend(rule_scope_split(plan_path, lines))
    findings.extend(rule_less_invasive_shim(plan_path, lines))
    findings.extend(rule_tool_without_permission_tier(plan_path, lines))
    findings.extend(rule_external_call_without_budget_ceiling(plan_path, lines))
    findings.extend(rule_risk_surface_change_without_threat_model(plan_path, lines))
    findings.extend(rule_schema_migration_full_chain(plan_path, lines))
    findings.extend(rule_synthesis_dim_vague_value(plan_path, lines))
    findings.extend(rule_risk_reason_invalid_value(plan_path, lines))
    findings.extend(rule_scope_audit_required(plan_path, lines))
    findings.extend(rule_approach_lenses_missing(plan_path, lines))
    findings.extend(rule_task_id_convention(plan_path, lines))
    findings.extend(rule_forbidden_path_conflict(plan_path, lines, repo))
    findings.extend(rule_parallel_decision_record(plan_path, lines))
    findings.extend(rule_no_stop_language(plan_path, lines))
    findings.extend(rule_reads_from_dependency(plan_path, lines))
    findings.extend(rule_activation_map_required(plan_path, lines))
    findings.extend(rule_decision_without_falsifier(plan_path, lines))
    findings.extend(rule_decision_history_disposition(plan_path, lines, repo, run_id))
    findings.extend(rule_tier_sanity(plan_path, lines))
    findings.extend(rule_ui_container_contract(plan_path, lines, ui_target))
    findings.extend(rule_ui_contract(plan_path, text, ui_contract, ui_contract_sha256, ui_target))
    findings.extend(rule_task_contract(plan_path, lines))
    return findings


def rule_decision_history_disposition(
    plan_path: Path, lines: list[tuple[int, str]], repo: Path | None,
    run_id: str | None = None,
) -> list[dict[str, Any]]:
    """Require a visible disposition when Phase 1 supplied decision history."""
    if repo is None:
        return []
    packet_path = (repo / ".build-loop/decisions" / f"{run_id}-context.json"
                   if run_id else repo / ".build-loop/context-bootstrap.json")
    try:
        packet_path, packet = load_context_packet(repo, run_id)
    except FileNotFoundError:
        return []  # Older runs have no decision-history packet.
    except (OSError, ValueError) as exc:
        return [_finding(
            claim_text=f"Phase 1 decision context is unreadable: {exc}",
            claim_kind="decision_history_unreadable",
            subject={"path": str(packet_path), "symbol": None, "noun": "decision history"},
            evidence={"file": str(packet_path), "line": 1, "snippet": ""},
            result="inconclusive", marker="❌", severity="BLOCKER", confidence="high",
            rule_id="decision-history-disposition",
        )]
    if not isinstance(packet, dict) or not isinstance(packet.get("decision_history"), dict):
        return []

    start = next((index for index, (_, line) in enumerate(lines)
                  if re.match(r"^\s*##\s+Decision History\s*$", line, re.I)), None)
    section: list[tuple[int, str]] = []
    if start is not None:
        for item in lines[start + 1:]:
            if re.match(r"^\s*##\s+", item[1]):
                break
            section.append(item)
    disposition_lines = [line for _, line in section if re.match(
        r"^\s*-\s*(?:Applied|Superseded|No relevant prior decision|Unverified)\s*:",
        line, re.I)]
    disposition_valid = bool(disposition_lines) and all(
        _decision_disposition_valid(line, packet["decision_history"])
        for line in disposition_lines)
    update_actions = [match.group(1).lower() for _, line in section
                      if (match := re.match(r"^\s*-\s*Update\s*:\s*(record|none)\b",
                                             line, re.I))]
    has_update = len(update_actions) == 1
    if start is not None and disposition_valid and has_update:
        return []
    missing = []
    if start is None:
        missing.append("`## Decision History` section")
    if not disposition_valid:
        missing.append("sourced Applied/Superseded or explained No relevant/Unverified disposition")
    if not has_update:
        missing.append("exactly one `- Update: record|none` action")
    return [_finding(
        claim_text="Plan must incorporate Phase 1 decision history: missing " + ", ".join(missing) + ".",
        claim_kind="decision_history_missing",
        subject={"path": str(packet_path), "symbol": None, "noun": "decision history"},
        evidence={"file": str(plan_path), "line": lines[start][0] if start is not None else 1,
                  "snippet": lines[start][1] if start is not None else ""},
        result="no_match", marker="❌", severity="BLOCKER", confidence="high",
        rule_id="decision-history-disposition",
    )]


def _decision_disposition_valid(line: str, history: dict[str, Any]) -> bool:
    match = re.match(r"^\s*-\s*(Applied|Superseded|No relevant prior decision|Unverified)\s*:\s*(.*)",
                     line, re.I)
    if not match:
        return False
    kind, explanation = match.group(1).lower(), match.group(2).strip()
    if len(explanation) < 15:
        return False
    if kind in {"applied", "superseded"}:
        return bool(re.search(r"(?:\.md(?::\d+)?|git:[0-9a-f]{7,40})\b", explanation, re.I))
    hits = history.get("hits")
    if kind == "no relevant prior decision" and (
        history.get("checked") is False or history.get("complete") is False
    ):
        return False  # incomplete retrieval calls for Unverified, not absence
    if kind == "no relevant prior decision" and isinstance(hits, list) and hits:
        return any(isinstance(hit, dict) and (
            (str(hit.get("path") or "")
             and Path(str(hit["path"])).name in explanation)
            or (str(hit.get("title") or "")
                and str(hit["title"]) in explanation)
        ) for hit in hits)
    return True


def _decision_update_action(plan_text: str) -> str | None:
    lines = strip_fenced_blocks(plan_text)
    start = next((i for i, (_, line) in enumerate(lines)
                  if re.match(r"^\s*##\s+Decision History\s*$", line, re.I)), None)
    if start is None:
        return None
    section = []
    for _, line in lines[start + 1:]:
        if re.match(r"^\s*##\s+", line):
            break
        section.append(line)
    actions = [match.group(1).lower() for line in section
               if (match := re.match(r"^\s*-\s*Update\s*:\s*(record|none)\b", line, re.I))]
    return actions[0] if len(actions) == 1 else None


def _write_decision_plan_receipt(repo: Path, run_id: str, plan_path: Path) -> Path:
    if not run_id or run_id in (".", "..") or any(c in run_id for c in "/\\\0"):
        raise ValueError("run_id must be a single safe path component")
    _, packet = load_context_packet(repo, run_id)
    if packet.get("run_id") != run_id or not isinstance(packet.get("decision_history"), dict):
        raise ValueError("Phase 1 decision packet does not match this run_id")
    body = plan_path.read_text(encoding="utf-8")
    action = _decision_update_action(body)
    if action is None:
        raise ValueError("verified plan has no single decision update action")
    target = repo / ".build-loop/decisions" / f"{run_id}-plan.json"
    target.parent.mkdir(parents=True, exist_ok=True)
    payload = {"schema": "build-loop.decision-plan.v1", "run_id": run_id,
               "action": action, "plan_path": str(plan_path),
               "plan_sha256": hashlib.sha256(body.encode()).hexdigest()}
    with tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=target.parent,
                                     prefix="decision-plan-", suffix=".tmp", delete=False) as tmp:
        json.dump(payload, tmp, sort_keys=True)
        tmp.write("\n")
        tmp.flush()
        os.fsync(tmp.fileno())
        temporary = Path(tmp.name)
    os.replace(temporary, target)
    return target


# ---------------------------------------------------------------------------
# Rule: forbidden-path-conflict (2026-05-20) — WARN when a chunk's files_owned
# (YAML `files_owned:` block or `**Files owned:**` bullet) intersects the
# dispatch's forbidden-paths set. Mirrors the protectedBranches plan-verify
# shape (commit 3264983). Same shape ships R5/R1 as markdown additions; this
# is the Python-side companion that catches forbidden-path × required-path
# conflicts at Phase 2 instead of bailing at Sub-step F.
# ---------------------------------------------------------------------------

DEFAULT_FORBIDDEN_PATHS = (
    "project.yml",
    ".github/workflows/*",
    "package-lock.json",
    "pnpm-lock.yaml",
    "Package.resolved",
)
_FILES_OWNED_YAML_RE = re.compile(r"^\s*files_owned\s*:\s*(.*)$", re.IGNORECASE)
_PATH_TOKEN_RE = re.compile(r"[`\"']?([A-Za-z0-9_./\-\*]+\.[A-Za-z0-9]+|\.?[A-Za-z0-9_./\-\*]+/[A-Za-z0-9_./\-\*]+)[`\"']?")


def _load_forbidden_paths(repo: Path | None) -> tuple[str, ...]:
    if repo is None:
        return DEFAULT_FORBIDDEN_PATHS
    cfg = repo / ".build-loop" / "config.json"
    if not cfg.exists():
        return DEFAULT_FORBIDDEN_PATHS
    try:
        data = json.loads(cfg.read_text())
        raw = data.get("dispatch", {}).get("forbiddenPaths")
        if isinstance(raw, list) and all(isinstance(x, str) for x in raw):
            return tuple(x.strip() for x in raw if x.strip())
    except (json.JSONDecodeError, AttributeError):
        pass
    return DEFAULT_FORBIDDEN_PATHS


def rule_forbidden_path_conflict(
    plan_path: Path, lines: list[tuple[int, str]], repo: Path | None
) -> list[dict[str, Any]]:
    """WARN if a chunk's `files_owned:` (YAML inline list, e.g. `[a, b]`)
    intersects the dispatch's forbidden-paths set. Surfaces grep-checkable
    plan/policy conflicts at Phase 2 instead of bailing Phase 3 with
    implementer time already spent."""
    forbidden = _load_forbidden_paths(repo)
    if not forbidden:
        return []
    out: list[dict[str, Any]] = []
    for lineno, line in lines:
        if not line:
            continue
        m = _FILES_OWNED_YAML_RE.match(line)
        if not m:
            continue
        owned = [t.group(1) for t in _PATH_TOKEN_RE.finditer(m.group(1))]
        if not owned:
            continue
        hits = [p for p in owned if any(fnmatch.fnmatch(p, pat) for pat in forbidden)]
        if not hits:
            continue
        out.append(_finding(
            claim_text=(
                f"Chunk requires editing forbidden path(s): {hits}. Either relax "
                "`dispatch.forbiddenPaths` in .build-loop/config.json or rescope "
                "the chunk before Phase 3 dispatch."
            ),
            claim_kind="forbidden_path_conflict",
            subject={"path": None, "symbol": None, "noun": "files_owned"},
            verification_command=None,
            evidence={"file": str(plan_path), "line": lineno, "snippet": line.strip()},
            result="needs_attention",
            severity="WARN",
            confidence="high",
            rule_id="forbidden-path-conflict",
        ))
    return out


# ---------------------------------------------------------------------------
# Rule: task-id-convention (2026-05-13, plan §15.2) — opt-in T-N convention
# for plan tasks. Fires only when at least one T-N appears in the plan.
# Validates uniqueness + sequential. WARN-level — plans without T-N IDs still
# pass (graceful degradation downstream); plans WITH T-N IDs must have them
# correct.
# ---------------------------------------------------------------------------

TASK_ID_RE = re.compile(r"\bT-(\d+)\b")


def rule_task_id_convention(plan_path: Path, lines: list[tuple[int, str]]) -> list[dict[str, Any]]:
    """WARN: T-N task IDs are used but inconsistently (duplicate or
    non-sequential). Opt-in convention — silent when no T-N IDs appear."""
    ids_with_lineno: list[tuple[int, int, str]] = []  # (lineno, n_value, raw)
    for lineno, line in lines:
        if not line:
            continue
        for m in TASK_ID_RE.finditer(line):
            ids_with_lineno.append((lineno, int(m.group(1)), m.group(0)))

    if not ids_with_lineno:
        return []  # convention not in use; silent

    out: list[dict[str, Any]] = []
    seen_n: dict[int, list[int]] = {}
    for lineno, n, _raw in ids_with_lineno:
        seen_n.setdefault(n, []).append(lineno)

    # Duplicate detection — same N referenced multiple times is usually fine
    # (a table row + a detail heading + a brief mention all use T-3). The
    # WARN fires only when N appears as a DEFINING reference (heading or table
    # row) more than once. Simplest heuristic: count headings only.
    heading_re = re.compile(r"^\s{0,3}#{2,4}\s+T-(\d+)\b")
    heading_counts: dict[int, list[int]] = {}
    for lineno, line in lines:
        if not line:
            continue
        m = heading_re.match(line)
        if m:
            n = int(m.group(1))
            heading_counts.setdefault(n, []).append(lineno)

    for n, linenos in heading_counts.items():
        if len(linenos) > 1:
            out.append(_finding(
                claim_text=f"T-{n} appears as a task heading on {len(linenos)} different lines",
                claim_kind="task_id_duplicate",
                subject={"path": None, "symbol": f"T-{n}", "noun": "task_id"},
                verification_command=None,
                evidence={"file": str(plan_path), "line": linenos[0],
                          "snippet": f"T-{n} heading at lines {linenos}"},
                result="no_match",
                severity="WARN",
                confidence="high",
                rule_id="task-id-convention",
            ))

    # Sequential check — IDs should start at T-1 and have no gaps. Scope to
    # task-defining contexts (headings) only; prose mentions like "see T-5"
    # can otherwise mask real gaps or trigger spurious "doesn't start at T-1"
    # findings when a plan footnotes a task ID from a sibling document.
    defining_ns = sorted(heading_counts.keys())
    if defining_ns and defining_ns[0] != 1:
        out.append(_finding(
            claim_text=f"T-N task IDs should start at T-1 (lowest defining heading: T-{defining_ns[0]})",
            claim_kind="task_id_not_starting_at_one",
            subject={"path": None, "symbol": f"T-{defining_ns[0]}", "noun": "task_id"},
            verification_command=None,
            evidence={"file": str(plan_path), "line": heading_counts[defining_ns[0]][0],
                      "snippet": "first defining T-N is not T-1"},
            result="no_match",
            severity="WARN",
            confidence="high",
            rule_id="task-id-convention",
        ))
    elif defining_ns:
        expected = list(range(1, max(defining_ns) + 1))
        missing = [n for n in expected if n not in heading_counts]
        if missing:
            out.append(_finding(
                claim_text=f"T-N task IDs have gaps in defining headings; missing: {', '.join(f'T-{n}' for n in missing)}",
                claim_kind="task_id_gap",
                subject={"path": None, "symbol": f"T-{missing[0]}", "noun": "task_id"},
                verification_command=None,
                evidence={"file": str(plan_path), "line": ids_with_lineno[0][0],
                          "snippet": f"defining headings: {defining_ns}"},
                result="no_match",
                severity="WARN",
                confidence="high",
                rule_id="task-id-convention",
            ))

    return out


def summarize(findings: list[dict[str, Any]]) -> dict[str, Any]:
    by_severity = {"BLOCKER": 0, "WARN": 0, "INFO": 0}
    by_rule: dict[str, dict[str, int]] = {}
    for f in findings:
        sev = f["severity"]
        by_severity[sev] += 1
        by_rule.setdefault(f["rule_id"], {"BLOCKER": 0, "WARN": 0, "INFO": 0})[sev] += 1
    return {"by_severity": by_severity, "by_rule_id": by_rule, "total": len(findings)}


def render_human(findings: list[dict[str, Any]], summary: dict[str, Any], plan_path: Path) -> str:
    lines = [f"# plan-verify report — {plan_path.name}", ""]
    lines.append(f"**Total findings:** {summary['total']} "
                 f"(BLOCKER={summary['by_severity']['BLOCKER']}, "
                 f"WARN={summary['by_severity']['WARN']}, "
                 f"INFO={summary['by_severity']['INFO']})")
    lines.append("")
    if not findings:
        lines.append("No findings. ✅")
        return "\n".join(lines)
    # Group by severity
    for sev in ("BLOCKER", "WARN", "INFO"):
        bucket = [f for f in findings if f["severity"] == sev]
        if not bucket:
            continue
        lines.append(f"## {sev} ({len(bucket)})")
        for f in bucket:
            ev = f["evidence"]
            lines.append(f"- **[{f['rule_id']}]** line {ev['line']}: {f['claim_text']}")
        lines.append("")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="Deterministic plan verifier (build-loop Phase 2 gate).")
    p.add_argument("plan", help="Path to plan markdown file")
    p.add_argument("--repo", help="Repo root for grep checks (defaults to plan file's parent's git root)")
    p.add_argument("--require-reuse", action="store_true", help="Require an evidence-backed reuse assessment")
    p.add_argument("--ui-target", help="UI target when this plan changes a renderable interface")
    p.add_argument("--ui-contract", type=Path, metavar="PATH", help="Check the approved UI contract against the plan")
    p.add_argument("--ui-contract-sha256", metavar="HEX", help="Independently approved SHA-256 for --ui-contract")
    p.add_argument("--run-id", help="Persist this verified plan's decision action for final closeout.")
    p.add_argument("--json", action="store_true", help="Emit findings as JSON")
    p.add_argument("--quiet", action="store_true", help="Suppress human summary on stdout")
    args = p.parse_args(argv)

    plan_path = Path(args.plan).expanduser().resolve()
    if not plan_path.exists():
        print(f"plan-verify: file not found: {plan_path}", file=sys.stderr)
        return 2
    repo = Path(args.repo).expanduser().resolve() if args.repo else None

    try:
        findings = run_all(plan_path, repo, args.ui_target, args.run_id, args.require_reuse,
                           ui_contract=args.ui_contract, ui_contract_sha256=args.ui_contract_sha256)
    except Exception as e:  # noqa: BLE001 — verifier-error -> exit 2
        print(f"plan-verify: error: {e}", file=sys.stderr)
        return 2
    summary = summarize(findings)
    if args.run_id and summary["by_severity"]["BLOCKER"] == 0:
        if repo is None:
            print("plan-verify: --run-id requires --repo", file=sys.stderr)
            return 2
        try:
            _write_decision_plan_receipt(repo, args.run_id, plan_path)
        except (OSError, ValueError, AttributeError) as exc:
            print(f"plan-verify: decision plan receipt failed: {exc}", file=sys.stderr)
            return 2

    if args.json:
        out = {"plan": str(plan_path), "repo": str(repo) if repo else None,
               "summary": summary, "findings": findings}
        print(json.dumps(out, indent=2))
    elif not args.quiet:
        print(render_human(findings, summary, plan_path))

    return 1 if summary["by_severity"]["BLOCKER"] > 0 else 0


if __name__ == "__main__":
    sys.exit(main())
