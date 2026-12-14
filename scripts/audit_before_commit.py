#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2025-2026 Tyrone Ross, Jr <46267523+tyroneross@users.noreply.github.com>
# SPDX-License-Identifier: Apache-2.0
"""Independent commit auditor — boundary-gated audit packet builder.

Fires from the shell PreToolUse dispatcher and the installed git pre-commit
hook. The git hook covers manual, Codex, build-loop, and IDE commits.
Deterministically builds a context packet from on-disk intent / goal / PRD /
constitution / trajectory, emits it to stderr for the running Claude session
to interpret, and exit-2's on unambiguous violations (secrets, conflict
markers, opaque macOS background-item identities). No LLM call from inside the hook — the running session renders
the verdict in conversation.

Verdict taxonomy (the running Claude chooses one):
    - yay (approve)
    - nay (reject)
    - suggest correction
    - look again

Exit codes:
    0 — packet emitted, no deterministic block
    2 — deterministic block (secrets, merge-conflict markers, opaque background items)
    1 — reserved

Bypass: env var BUILDLOOP_AUDIT_BYPASS=1 skips all checks and logs to
~/.build-loop/audit-bypass.log.
"""

from __future__ import annotations

import datetime as _dt
import hashlib
import json
import os
import re
import sqlite3
import subprocess
import sys
import xml.parsers.expat
from pathlib import Path

try:
    import background_item_identity as _background_identity
except ImportError:  # Fail-open for older cached plugin artifacts during upgrade.
    _background_identity = None

# ---------------------------------------------------------------------------
# Configuration

MAX_DIFF_LINES = 200
MAX_TEXT_CHARS = 500
MAX_PRD_CHARS = 1000
README_HEAD_LINES = 50
TRAJECTORY_FRESH_MIN = 30
RESEARCH_DIR = Path.home() / "dev" / "research"
API_REGISTRY_DB = Path.home() / ".api-registry" / "registry.db"
API_REGISTRY_STALENESS = Path.home() / ".api-registry" / "staleness.json"

# Risk-gated escalation (learn/risk-gated-commit-audit). High-risk signal
# thresholds — deliberately generous so "high" stays a meaningful minority of
# commits, not the default classification.
FILE_COUNT_RISK_THRESHOLD = 8
MODULE_BOUNDARY_DIR_THRESHOLD = 3
# Recency window for a recorded verdict to satisfy the opt-in hard block —
# small enough that a stale/unrelated audit can't accidentally cover a new
# diff, generous enough that recording the verdict a few minutes after the
# packet was emitted doesn't require perfect timing.
#
# DONE (risk-gate diff-hash tightening): the opt-in block used to match on
# (recency + risky_files superset) alone, which let a prior approval of one
# diff vouch for a LATER, DIFFERENT diff that happened to touch a subset of
# the same risky files, and let content edited after the audit still pass.
# `_has_matching_risk_verdict` now requires an exact `diff_hash` match
# (see `staged_diff_hash()`) as the primary check; the recency window below
# is now just a staleness backstop on top of an already-exact match, so it
# was tightened from 60 to 30 minutes.
RISK_VERDICT_RECENCY_MIN = 30

# Verdict taxonomy is yay/nay/suggest/look-again (see module docstring and
# audit_record_verdict.py's --verdict choices). Only "yay" is an approval —
# a recorded nay/suggest/look-again must not satisfy the risk-gate opt-in block.
_APPROVE_VERDICTS = frozenset({"yay"})

# Per arXiv:2604.16790 (Bias in the Loop) + 2410.21819 (Self-Preference Bias):
# explicit prompt-side mitigation. Single source of truth — both the audit
# packet and `agents/independent-auditor.md` reference this verbatim.
ANTI_BIAS_BLOCK = (
    "Ignore diff length when judging. Do not favor code in a style you would have written. "
    "If this diff resembles your own past output, hold it to a stricter standard, not a more lenient one. "
    "Challenge your first impression before emitting a verdict. "
    "Cite the specific intent or research-context entry your verdict turns on."
)
# Stranger test (incident 2026-09-25): an owner/admin panel gated by client-side
# trust-on-first-use shipped because both reviewers checked "no takeover of an
# existing anchor" and never modeled a stranger's fresh install. Emitted in the
# verdict request whenever the diff touches an auth/admin/owner/debug/gated
# surface. `agents/independent-auditor.md` and `agents/security-reviewer.md`
# carry the same question.
STRANGER_TEST_BLOCK = (
    "This diff touches an auth/admin/owner/debug/gated surface. Before any verdict, answer the "
    "STRANGER TEST: what can a person who installs the Release build fresh, with their own account "
    "or Apple ID, reach? Treat as high severity: client-side first-come/trust-on-first-use "
    "ownership or authorization on consumer-distributed software; developer/owner tooling that "
    "compiles into Release/production; a gate whose only secret is a gesture, tap count, or hidden "
    "URL. Checking that an EXISTING owner cannot be displaced does not answer this. Default fix: "
    "compile it out of Release (#if DEBUG / build flag) plus an automated release-binary surface "
    "check; if it must ship, gate by an identity pinned at build time or verified server-side."
)
_CODE_SUFFIXES = (
    ".swift", ".m", ".mm", ".kt", ".java", ".ts", ".tsx", ".js", ".jsx", ".vue",
    ".py", ".go", ".rs", ".dart", ".rb", ".php", ".cs",
)
SECRET_FILENAME_PATTERNS = (
    # `.env` and its real variants (.env.local, .env.production, …) — but NOT
    # the committed TEMPLATES. `.env.example` / `.sample` / `.template` /
    # `.dist` exist to be checked in, and they carry placeholder values
    # (`your-service-role-key`, `sk-...`) that satisfy SECRET_CONTENT_PATTERN.
    # Without this carve-out the auditor hard-blocks every commit that touches
    # the one env file a repo is SUPPOSED to track — observed 2026-07-28 on
    # example-app-ai, where it blocked a merge whose `.env.example` diff REMOVED a
    # published default secret.
    re.compile(r"(^|/)\.env(?!\.(?:example|sample|template|dist)$)(\..*)?$"),
    re.compile(r"(^|/)id_rsa(\..*)?$"),
    re.compile(r"(^|/)id_ed25519(\..*)?$"),
    re.compile(r"\.pem$"),
    re.compile(r"\.key$"),
    re.compile(r"\.p12$"),
)
SECRET_CONTENT_PATTERN = re.compile(
    r"(api[_-]?key|secret|password|token)\s*[=:]\s*['\"]?[A-Za-z0-9_\-\.]{8,}",
    re.IGNORECASE,
)
CONFLICT_MARKER = re.compile(r"^[+ ](<<<<<<<|=======|>>>>>>>)( |$)", re.MULTILINE)

# Persisted-data write signal (filename + added-content, deterministic).
_PERSISTED_DATA_FILE_PATTERNS: tuple[re.Pattern, ...] = (
    re.compile(r"\.xcdatamodeld", re.IGNORECASE),
    re.compile(r"\bmigrations?\b", re.IGNORECASE),
    re.compile(r"\bschema\b", re.IGNORECASE),
    re.compile(r"\.sql$", re.IGNORECASE),
    re.compile(r"\bcoredata\b", re.IGNORECASE),
    re.compile(r"\bswiftdata\b", re.IGNORECASE),
    re.compile(r"(^|/)models?/", re.IGNORECASE),
    re.compile(r"models?\.(py|ts|swift|kt|java)$", re.IGNORECASE),
    re.compile(r"\bprisma\b", re.IGNORECASE),
    re.compile(r"\.prisma$", re.IGNORECASE),
    re.compile(r"(^|/)db/", re.IGNORECASE),           # common DB/ORM dir
    re.compile(r"(^|/)entities?/", re.IGNORECASE),    # TypeORM/Room-style entity dirs
    re.compile(r"(^|/)dao/", re.IGNORECASE),          # Room/JPA DAO dirs
)
_PERSISTED_DATA_CONTENT_PATTERNS: tuple[re.Pattern, ...] = (
    re.compile(r"@Model\b"),                          # SwiftData
    re.compile(r"\bNSManagedObject\b"),                # CoreData
    re.compile(r"\bCREATE\s+TABLE\b", re.IGNORECASE),
    re.compile(r"\bALTER\s+TABLE\b", re.IGNORECASE),
    re.compile(r"\bDROP\s+TABLE\b", re.IGNORECASE),
    re.compile(r"\bINSERT\s+INTO\b", re.IGNORECASE),
    re.compile(r"\bUPDATE\s+\w+\s+SET\b", re.IGNORECASE),
    re.compile(r"\bDELETE\s+FROM\b", re.IGNORECASE),
    re.compile(r"class\s+\w+\(models\.Model\)"),       # Django ORM
    re.compile(r"@Entity\b"),                          # JPA / TypeORM / Room
    re.compile(r"@Dao\b"),                              # Room DAO
    re.compile(r"class\s+\w+\(Base\)"),                 # SQLAlchemy declarative model
    re.compile(r"\bdeclarative_base\b"),                # SQLAlchemy
    re.compile(r"\b(pgTable|sqliteTable|mysqlTable)\s*\("),  # Drizzle ORM
    re.compile(r"\bnew\s+Schema\s*\("),                 # Mongoose
    re.compile(r"\bmongoose\.model\s*\("),              # Mongoose
    re.compile(r"\bUserDefaults\b"),                    # iOS on-device store
    re.compile(r"\blocalStorage\b"),                    # web on-device store
    re.compile(r"\bkeychain\b", re.IGNORECASE),         # on-device secret/credential store
    re.compile(r"\bFileManager\.default\.(write|createFile)"),  # on-device file write
)

# New UI presentation surface signal (new file matching a presentation suffix,
# a Next.js app-router filename, or added content that defines a new
# sheet/screen/route construct).
_UI_FILENAME_RE = re.compile(
    r"(?:(Sheet|Screen|View|Route|Page)\.(swift|tsx|jsx|ts|vue|kt)$"
    r"|(?:^|/)(page|layout|route|template|default)\.(tsx|jsx|ts|js)$)",
    re.IGNORECASE,
)
_UI_CONTENT_PATTERNS: tuple[re.Pattern, ...] = (
    re.compile(r"\.sheet\("),
    re.compile(r"\bNavigationLink\b"),
    re.compile(r"<Route\b"),
    re.compile(r"\bnew\s+Route\("),
    re.compile(r"struct\s+\w+\s*:\s*View\b"),                         # new SwiftUI view
    re.compile(r"export\s+default\s+function\s+\w+(Page|Screen)\b"),  # new page/screen component
)


# ---------------------------------------------------------------------------
# Helpers


def _run(cmd: list[str], cwd: Path | None = None) -> str:
    try:
        r = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, timeout=4)
        return r.stdout
    except (subprocess.TimeoutExpired, OSError, subprocess.SubprocessError):
        return ""


def _repo_root() -> Path:
    out = _run(["git", "rev-parse", "--show-toplevel"]).strip()
    return Path(out) if out else Path.cwd()


def _read_optional(path: Path, max_chars: int | None = None) -> str:
    if not path.is_file():
        return ""
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""
    return text[:max_chars] if max_chars else text


def _truncate_lines(text: str, max_lines: int) -> tuple[str, bool]:
    lines = text.splitlines()
    if len(lines) <= max_lines:
        return text, False
    return "\n".join(lines[:max_lines]) + f"\n… ({len(lines) - max_lines} lines elided)", True


def _find_prd(root: Path) -> tuple[Path | None, str]:
    candidates = [
        root / ".build-loop" / "prd.md",
        root / "docs" / "PRD.md",
        root / "docs" / "prd.md",
    ]
    for c in candidates:
        if c.is_file():
            return c, _read_optional(c, MAX_PRD_CHARS)
    # Glob fallback
    prd_dir = root / "docs" / "prd"
    if prd_dir.is_dir():
        for c in sorted(prd_dir.glob("*.md")):
            return c, _read_optional(c, MAX_PRD_CHARS)
    return None, ""


def _constitution_rule_ids(constitution_text: str, files: list[str], diff_body: str) -> list[str]:
    """Keyword-match rule IDs in the constitution that the diff plausibly touches."""
    if not constitution_text:
        return []
    rule_ids = re.findall(r"\bC-[A-Z]+/[a-zA-Z0-9_-]+\b", constitution_text)
    unique = list(dict.fromkeys(rule_ids))
    if not unique:
        return []
    hay = (" ".join(files) + " " + diff_body).lower()
    hits = []
    for rid in unique:
        keyword = rid.split("/", 1)[1].replace("_", " ").lower()
        primary = keyword.split()[0] if keyword else ""
        if primary and primary in hay:
            hits.append(rid)
    return hits[:10]


def _staged_files() -> list[str]:
    out = _run(["git", "diff", "--cached", "--name-only"])
    return [ln for ln in out.splitlines() if ln.strip()]


def _staged_diff() -> str:
    return _run(["git", "diff", "--cached"])


def _staged_stat() -> str:
    return _run(["git", "diff", "--cached", "--stat"])


def staged_diff_hash(cwd: Path | None = None) -> str | None:
    """SHA-256 over the staged diff body + the sorted staged file list — the
    exact content a recorded verdict is bound to (learn/risk-gated-commit-audit
    diff-hash tightening). Single source of truth: `audit_record_verdict.py`
    imports this function rather than re-deriving the hash, so the two
    scripts can never drift on what "the same staged diff" means.

    The file list is folded in alongside the diff body so a contrived diff
    that renders identically but touches a different file set (e.g. a mode-
    only change) can't collide.

    Returns None when there is nothing staged, or when the underlying git
    calls fail (no repo, timeout, etc.) — callers MUST treat None as "can
    never match a real staged commit" (fail-safe), never as a wildcard.
    """
    diff = _run(["git", "diff", "--cached"], cwd=cwd)
    names = _run(["git", "diff", "--cached", "--name-only"], cwd=cwd)
    file_list = sorted(ln for ln in names.splitlines() if ln.strip())
    if not diff.strip() and not file_list:
        return None
    payload = "\x00".join(file_list) + "\x00\x00" + diff
    return hashlib.sha256(payload.encode("utf-8", errors="replace")).hexdigest()


def _deterministic_block(files: list[str], diff_body: str) -> tuple[bool, str]:
    for f in files:
        for pat in SECRET_FILENAME_PATTERNS:
            if pat.search(f):
                # Only block if the staged content of that file looks secret-y
                content = _run(["git", "show", f":{f}"])
                if SECRET_CONTENT_PATTERN.search(content):
                    return True, f"staged file `{f}` looks like a secrets file with credential-shaped content"
                # filename alone is enough for hard-pattern items
                if pat.pattern.endswith(r"\.pem$") or "id_rsa" in pat.pattern or "id_ed25519" in pat.pattern:
                    return True, f"staged file `{f}` matches a hard secret-filename pattern"
        if f.endswith(".plist") and _background_identity is not None:
            content = _run(["git", "show", f":{f}"]).encode("utf-8")
            try:
                finding = _background_identity.inspect_plist_bytes(content, path=f)
            except (ValueError, TypeError, xml.parsers.expat.ExpatError):
                finding = None
            if finding:
                return True, (
                    f"staged LaunchAgent `{f}` registers generic executable "
                    f"`{finding.program}`; {_background_identity.RULE_ID} requires a "
                    f"purpose-specific executable identity such as `{finding.display_name}`"
                )
    if CONFLICT_MARKER.search(diff_body):
        return True, "staged diff contains unresolved merge-conflict markers"
    return False, ""


def _log_bypass(reason: str) -> None:
    try:
        log_dir = Path.home() / ".build-loop"
        log_dir.mkdir(parents=True, exist_ok=True)
        log_path = log_dir / "audit-bypass.log"
        ts = _dt.datetime.now(_dt.timezone.utc).isoformat(timespec="seconds")
        cwd = os.getcwd()
        with log_path.open("a", encoding="utf-8") as fh:
            fh.write(f"{ts}\t{cwd}\t{reason}\n")
    except OSError:
        pass


# ---------------------------------------------------------------------------
# Risk classification (learn/risk-gated-commit-audit)
#
# NOTE — scope: this classifies the STAGED DIFF only. Scanning a subagent's
# *returned claims* for unverified caveats ("should work", "likely fixes")
# is a related but separate surface, deliberately deferred — future work.


def _new_files_from_diff(diff_body: str) -> set[str]:
    """Return post-image paths of newly-added files, derived from the diff body
    itself (``new file mode`` header line) — no extra git shell-out, so this
    stays consistent with the (files, diff_body) inputs the rest of this
    module's classification helpers already work from."""
    new_files: set[str] = set()
    header_re = re.compile(r"^diff --git a/(.+?) b/(.+)$")
    current: str | None = None
    for line in diff_body.splitlines():
        m = header_re.match(line)
        if m:
            current = m.group(2)
        elif line.startswith("new file mode") and current:
            new_files.add(current)
    return new_files


def _diff_by_file(diff_body: str) -> dict[str, str]:
    """Split a `git diff --cached` body into per-file (post-image path) chunks."""
    sections: dict[str, str] = {}
    current: str | None = None
    lines: list[str] = []
    header_re = re.compile(r"^diff --git a/(.+?) b/(.+)$")
    for line in diff_body.splitlines():
        m = header_re.match(line)
        if m:
            if current is not None:
                sections[current] = "\n".join(lines)
            current = m.group(2)
            lines = [line]
        else:
            lines.append(line)
    if current is not None:
        sections[current] = "\n".join(lines)
    return sections


def _added_lines(section: str) -> str:
    return "\n".join(
        ln for ln in section.splitlines() if ln.startswith("+") and not ln.startswith("+++")
    )


def _find_persisted_data_files(files: list[str], diff_sections: dict[str, str]) -> list[str]:
    hits: list[str] = []
    for f in files:
        if any(pat.search(f) for pat in _PERSISTED_DATA_FILE_PATTERNS):
            hits.append(f)
            continue
        added = _added_lines(diff_sections.get(f, ""))
        if any(pat.search(added) for pat in _PERSISTED_DATA_CONTENT_PATTERNS):
            hits.append(f)
    return hits


def _find_new_ui_surface_files(
    files: list[str], new_files: set[str], diff_sections: dict[str, str]
) -> list[str]:
    hits: list[str] = []
    for f in files:
        if f in new_files and _UI_FILENAME_RE.search(f):
            hits.append(f)
            continue
        added = _added_lines(diff_sections.get(f, ""))
        if any(pat.search(added) for pat in _UI_CONTENT_PATTERNS):
            hits.append(f)
    return hits


def _find_gated_surface_files(files: list[str], diff_sections: dict[str, str]) -> list[str]:
    """Code files whose ADDED lines touch an admin/owner/debug/gesture-gated surface.

    Markers come from `release_surface_scan.GATED_SURFACE_PATTERNS` (one source
    of truth). Docs and tests are excluded: prose that names the pattern is not
    a surface.
    """
    try:
        import release_surface_scan as _rss
    except Exception:
        return []
    hits: list[str] = []
    for f in files:
        if not f.endswith(_CODE_SUFFIXES) or _is_test_path(f) or _rss.is_excluded_path(f):
            continue
        added = _added_lines(diff_sections.get(f, ""))
        if not f.endswith(_APPLE_SOURCE_SUFFIXES):
            added = _code_only(added)
        if any(rx.search(added) for _, rx in _rss.GATED_SURFACE_PATTERNS):
            hits.append(f)
    return hits


_APPLE_SOURCE_SUFFIXES = (".swift", ".m", ".mm")
_STRING_LITERAL_RE = re.compile(r'"(?:[^"\\\n]|\\.)*"' + r"|'(?:[^'\\\n]|\\.)*'")
_TRIPLE_QUOTE_RE = re.compile(r'"""|\'\'\'')


def _code_only(added: str) -> str:
    """Drop comments, docstrings and string literals from added diff lines.

    Tooling that DESCRIBES the gated-surface pattern (this file's own
    STRANGER_TEST_BLOCK, release_surface_scan's docstring) is prose, not a
    surface; matching it escalated build-loop's own commits to high risk
    (independent-auditor f3, 2026-09-25). Swift/ObjC keep their literals
    because a `Text("Admin Panel")` label is itself a signal.
    """
    kept: list[str] = []
    in_triple = False
    for raw in added.splitlines():
        line = raw[1:] if raw.startswith("+") else raw
        quotes = len(_TRIPLE_QUOTE_RE.findall(line))
        if in_triple or quotes:
            if quotes % 2:
                in_triple = not in_triple
            continue
        stripped = line.strip()
        if stripped.startswith(("#", "//", "*", "/*")):
            continue
        code = _STRING_LITERAL_RE.sub('""', line)
        kept.append(re.split(r"\s#|//", code, maxsplit=1)[0])
    return "\n".join(kept)


# ---------------------------------------------------------------------------
# Release-surface scan on staged Swift (incident 2026-09-25 enforcement)
#
# HIGH-strength markers (ownership claim / trust-on-first-use / owner anchor /
# multi-tap or shake reveal) on ADDED lines that compile into Release BLOCK the
# commit (exit 2). Medium/low markers are WARN-only. Clean diffs print nothing.
# Accepted remedies: compile it out (`#if DEBUG`), or gate by an identity pinned
# at build time / verified server-side and mark the line
# `// release-surface: allow <reason>` so the exception is visible in review.
# Bypass: BUILDLOOP_RELEASE_SURFACE_BYPASS="<reason>" (a reason is required;
# "1"/"true" is not one). Every bypass is logged to
# `.build-loop/release-surface-bypass.jsonl` and printed as a user-facing notice.

RELEASE_SURFACE_BYPASS_VAR = "BUILDLOOP_RELEASE_SURFACE_BYPASS"
RELEASE_SURFACE_BYPASS_LOG = Path(".build-loop") / "release-surface-bypass.jsonl"
_BYPASS_NON_REASONS = frozenset({"", "1", "0", "true", "yes", "y", "on", "bypass", "skip"})
_HUNK_RE = re.compile(r"^@@ -\d+(?:,\d+)? \+(\d+)(?:,\d+)? @@")


def _added_line_numbers(section: str) -> set[int]:
    """Post-image line numbers of `+` lines in one file's diff section."""
    added: set[int] = set()
    lineno = 0
    in_hunk = False
    for line in section.splitlines():
        m = _HUNK_RE.match(line)
        if m:
            lineno = int(m.group(1))
            in_hunk = True
            continue
        if not in_hunk:
            continue
        if line.startswith("+"):
            added.add(lineno)
            lineno += 1
        elif line.startswith("-"):
            continue
        elif line.startswith("\\"):
            continue
        else:
            lineno += 1
    return added


def release_surface_findings(files: list[str], diff_body: str, read_text) -> dict:
    """Scan staged Swift files; keep findings on added lines only.

    `read_text(path) -> str | None` returns the post-image (staged) text, so the
    whole file's `#if` nesting is known while only changed lines are reported.
    Returns {"applicable", "block": [...high...], "warn": [...medium/low...]}.
    """
    result: dict = {"applicable": False, "block": [], "warn": [], "files_scanned": 0}
    swift = [f for f in files if f.endswith(".swift")]
    if not swift:
        return result
    try:
        import release_surface_scan as _rss
    except Exception:
        return result
    sections = _diff_by_file(diff_body)
    for f in swift:
        if _rss.is_excluded_path(f) or f not in sections:
            continue
        added = _added_line_numbers(sections[f])
        if not added:
            continue
        text = read_text(f)
        if text is None:
            continue
        result["applicable"] = True
        result["files_scanned"] += 1
        scan = _rss.scan_text(text, f)
        for rec in scan["findings"]:
            if rec["line"] not in added:
                continue
            (result["block"] if rec["strength"] == "high" else result["warn"]).append(rec)
    return result


def _staged_blob(path: str) -> str | None:
    try:
        r = subprocess.run(["git", "show", f":{path}"], capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.SubprocessError):
        return None
    return r.stdout if r.returncode == 0 else None


def _release_surface_bypass(cmd: str) -> tuple[str | None, str]:
    """(reason, source). reason is None when no bypass was requested.

    Read from the environment (git pre-commit path) or from the command string
    (PreToolUse path, where an agent writes `VAR=... git commit`). A request
    without a real reason is returned as "" so the caller can refuse it.
    """
    env_val = os.environ.get(RELEASE_SURFACE_BYPASS_VAR)
    if env_val is not None:
        return env_val.strip(), "environment"
    m = re.search(
        RELEASE_SURFACE_BYPASS_VAR + r"""=(?:"([^"]*)"|'([^']*)'|(\S+))""", cmd or ""
    )
    if m:
        return (m.group(1) or m.group(2) or m.group(3) or "").strip(), "command (agent-issued)"
    return None, ""


def _log_release_surface_bypass(root: Path, reason: str, source: str, block: list[dict]) -> None:
    entry = {
        "ts": _dt.datetime.now(_dt.timezone.utc).isoformat(timespec="seconds"),
        "reason": reason,
        "source": source,
        "findings": [f"{b['file']}:{b['line']} {b['signal']}" for b in block],
    }
    try:
        path = root / RELEASE_SURFACE_BYPASS_LOG
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(entry) + "\n")
    except OSError:
        pass
    _log_bypass(f"{RELEASE_SURFACE_BYPASS_VAR} ({source}): {reason}")


def _release_surface_section(rs: dict, bypass_reason: str | None, bypass_source: str,
                             blocked: bool) -> str:
    if not rs["block"] and not rs["warn"]:
        return ""
    lines: list[str] = []
    if rs["block"]:
        head = "### RELEASE-SURFACE BLOCK\n" if blocked else "### RELEASE-SURFACE BLOCK BYPASSED\n"
        lines.append(head)
        lines.append(
            "High-strength developer/owner surface on changed lines compiles into the Release "
            "build (stranger test: a fresh install with the stranger's own account reaches it):\n"
        )
        for b in rs["block"]:
            lines.append(f"- `{b['file']}:{b['line']}` {b['signal']} — `{b['snippet']}`\n")
        lines.append(
            "\nAccepted remedies: (1) compile it out of Release with `#if DEBUG` (or a declared "
            "debug-only build flag); (2) if it must ship, gate it by an identity pinned at build "
            "time or verified server-side, and mark the line `// release-surface: allow <reason>`.\n"
        )
        if blocked:
            lines.append(
                f"Bypass (logged, surfaced to the user): {RELEASE_SURFACE_BYPASS_VAR}=\"<reason>\" "
                "git commit ... A bare 1/true is refused.\n"
            )
            if bypass_reason == "":
                lines.append(f"{RELEASE_SURFACE_BYPASS_VAR} was set without a reason, so it was refused.\n")
        else:
            lines.append(
                f"**Bypassed via {bypass_source}: \"{bypass_reason}\".** Logged to "
                f"`{RELEASE_SURFACE_BYPASS_LOG}`. An agent that set this bypass MUST report it, "
                "with the reason and the findings above, in its final message to the user.\n"
            )
        lines.append("\n")
    if rs["warn"]:
        lines.append("### Release-surface scan (advisory)\n")
        for w in rs["warn"]:
            lines.append(f"- [{w['strength']}] `{w['file']}:{w['line']}` {w['signal']} — `{w['snippet']}`\n")
        lines.append("Apply the stranger test to each; wrap in `#if DEBUG` if it is developer tooling.\n\n")
    return "".join(lines)


# Author self-assessments in commit subjects ("security-reviewer PASS",
# "auditor approved") anchored the July 2026 reviewer. The packet shows history
# for trajectory, not for verdicts, so those claims are removed before a judge
# reads them.
_SELF_ASSESSMENT_RE = re.compile(
    r"\b(?:security[- ]review(?:er)?|independent[- ]audit(?:or)?|auditor|review(?:ed)?|audit(?:ed)?)"
    r"\s*[:=]?\s*(?:PASS(?:ED)?|approved?|clean|LGTM|yay|green|OK)\b"
    r"|\bLGTM\b",
    re.IGNORECASE,
)


def _strip_self_assessment(text: str) -> str:
    return _SELF_ASSESSMENT_RE.sub("[author self-assessment removed]", text or "")


def _classify_risk(files: list[str], diff_body: str) -> dict:
    """Classify the staged diff as high | medium | low risk.

    High-risk signals (any one fires -> high): persisted-data writes
    (SwiftData/CoreData/model/schema/DB/migration), a new UI presentation
    surface (sheet/screen/route), a large changeset (>= FILE_COUNT_RISK_THRESHOLD
    files), or a diff that crosses a module boundary (touches
    >= MODULE_BOUNDARY_DIR_THRESHOLD distinct top-level directories).

    Medium tier reuses infer_risk_surface.evaluate() (constitution-keyword +
    generic risk-keyword matching) rather than re-deriving that signal.

    Returns {"level": "high"|"medium"|"low", "reasons": [...], "risky_files": [...]}.
    """
    reasons: list[str] = []
    risky: set[str] = set()

    new_files = _new_files_from_diff(diff_body)
    diff_sections = _diff_by_file(diff_body)

    persisted = _find_persisted_data_files(files, diff_sections)
    if persisted:
        reasons.append(
            f"writes to persisted-data surface ({len(persisted)} file(s)): " + ", ".join(persisted[:10])
        )
        risky.update(persisted)

    ui_new = _find_new_ui_surface_files(files, new_files, diff_sections)
    if ui_new:
        reasons.append(
            f"adds UI presentation surface ({len(ui_new)} file(s)): " + ", ".join(ui_new[:10])
        )
        risky.update(ui_new)

    gated = _find_gated_surface_files(files, diff_sections)
    if gated:
        reasons.append(
            f"touches an auth/admin/owner/gated surface ({len(gated)} file(s)) — stranger test required: "
            + ", ".join(gated[:10])
        )
        risky.update(gated)

    if len(files) >= FILE_COUNT_RISK_THRESHOLD:
        reasons.append(
            f"large changeset: {len(files)} files staged (threshold {FILE_COUNT_RISK_THRESHOLD})"
        )

    module_dirs = sorted({Path(f).parts[0] for f in files if len(Path(f).parts) > 1})
    if len(module_dirs) >= MODULE_BOUNDARY_DIR_THRESHOLD:
        reasons.append(
            f"crosses module boundary: {len(module_dirs)} top-level dirs ({', '.join(module_dirs)})"
        )

    if reasons:
        if not risky:
            risky.update(files[:20])
        return {"level": "high", "reasons": reasons, "risky_files": sorted(risky)[:20],
                "stranger_test_files": gated}

    # Medium tier — reuse the existing constitution/generic keyword detector
    # instead of re-deriving keyword risk logic here.
    medium_reasons: list[str] = []
    try:
        import infer_risk_surface as _irs

        result = _irs.evaluate(diff_body, files, set())
        if result.get("risk_surface_change"):
            if result.get("matched_rules"):
                medium_reasons.append("constitution rules matched: " + ", ".join(result["matched_rules"]))
            for hit in result.get("generic_evidence") or []:
                medium_reasons.append(f"risk keyword: {hit.get('label')}")
    except Exception:
        pass

    if medium_reasons:
        return {"level": "medium", "reasons": medium_reasons, "risky_files": [], "stranger_test_files": []}

    return {"level": "low", "reasons": [], "risky_files": [], "stranger_test_files": []}


def _enforce_risk_audit_enabled(root: Path) -> bool:
    """Opt-in gate for the risk hard-block. DEFAULT OFF on both paths."""
    if os.environ.get("BUILDLOOP_ENFORCE_RISK_AUDIT") == "1":
        return True
    config_path = root / ".build-loop" / "config.json"
    if config_path.is_file():
        try:
            cfg = json.loads(config_path.read_text(encoding="utf-8"))
            prefs = cfg.get("sessionPrefs") if isinstance(cfg, dict) else None
            if isinstance(prefs, dict) and prefs.get("enforceRiskAudit") is True:
                return True
        except (ValueError, OSError, RecursionError):
            pass
    return False


def _has_matching_risk_verdict(root: Path, risky_files: list[str]) -> bool:
    """True when a recent recorded verdict (via audit_record_verdict.py) is
    bound, by exact staged-diff-hash, to the CURRENT staged diff. Reuses the
    same runs[].judge_decisions storage audit_record_verdict.py writes to —
    no separate storage introduced.

    Diff-hash binding (learn/risk-gated-commit-audit tightening — see the
    comment above RISK_VERDICT_RECENCY_MIN): the exact `diff_hash` match is
    now the PRIMARY check. It closes two holes the old (recency + risky_files
    superset) check left open: (1) a prior approval of one diff could vouch
    for a LATER, DIFFERENT diff that happened to touch a subset of the same
    risky files, and (2) content edited after the audit ran still passed.

    The risky_files-superset check below is now redundant given an exact
    hash match — the risky_files recorded alongside a verdict's diff_hash
    were derived from that SAME staged diff, so if the hash matches, the
    superset check can never fail. Kept anyway as a cheap AND-guard (free to
    evaluate, no false-negative risk) for defense-in-depth in case the hash
    and risky_files derivations ever diverge.

    Fail-safe: if the current staged diff's hash can't be computed, or a
    candidate entry has no diff_hash at all, that candidate can never match —
    "unknown" is never treated as a wildcard.
    """
    if not risky_files:
        return False
    state_path = root / ".build-loop" / "state.json"
    if not state_path.is_file():
        return False
    try:
        data = json.loads(state_path.read_text(encoding="utf-8"))
    except (ValueError, OSError, RecursionError):
        return False

    current_hash = staged_diff_hash()
    if not current_hash:
        # Can't verify what's actually staged — fail safe, never match.
        return False

    runs = data.get("runs") if isinstance(data, dict) else None
    if not isinstance(runs, list):
        return False
    now = _dt.datetime.now(_dt.timezone.utc)
    staged = set(risky_files)
    for run in runs:
        decisions = run.get("judge_decisions") if isinstance(run, dict) else None
        if not isinstance(decisions, list):
            continue
        for entry in decisions:
            if not isinstance(entry, dict):
                continue
            if entry.get("judge_id") != "independent-auditor-hook":
                continue
            verdict = entry.get("verdict")
            if not isinstance(verdict, str) or verdict not in _APPROVE_VERDICTS:
                continue
            entry_hash = entry.get("diff_hash")
            if not entry_hash or entry_hash != current_hash:
                continue
            vts_raw = entry.get("verdict_ts")
            if not isinstance(vts_raw, str):
                continue
            try:
                vts = _dt.datetime.fromisoformat(vts_raw.replace("Z", "+00:00"))
            except (ValueError, TypeError):
                continue
            if vts.tzinfo is None:
                continue
            age_min = (now - vts).total_seconds() / 60
            if age_min > RISK_VERDICT_RECENCY_MIN:
                continue
            raw_risky = entry.get("risky_files")
            if not isinstance(raw_risky, list) or not all(isinstance(f, str) for f in raw_risky):
                continue
            entry_risky = set(raw_risky)
            if staged <= entry_risky:
                return True
    return False


# ---------------------------------------------------------------------------
# Research-validated upgrades (see "llm-judge-agents-for-coding", 2026-05-23 — private research note)
#   1. Parallel library/research context (IntPro arXiv:2603.03325)
#   2. Process-observation trajectory (Agent-as-a-Judge arXiv:2410.10934)
#   4. Hook-path persistence to runs[] (Verifiability-First arXiv:2512.17259)

_PKG_PATTERNS = (
    re.compile(r'^\+\s*"([@a-z0-9][\w./@-]*)"\s*:\s*"[\^~]?[\d.]', re.MULTILINE),  # npm
    re.compile(r"^\+\s*(?:from\s+(\w+)|import\s+(\w+))", re.MULTILINE),             # python
    re.compile(r'^\+\s*([\w./-]+)\s+v\d', re.MULTILINE),                            # go
)
_STDLIB = frozenset({"os", "sys", "re", "json", "datetime", "pathlib", "subprocess",
                     "typing", "collections", "functools", "itertools", "io", "time",
                     "math", "uuid", "hashlib", "tempfile", "shutil", "argparse",
                     "logging", "sqlite3"})


# --- Memory receipt (learn/memory-receipt-at-commit) --------------------------
# A change that alters an API, a prompt, architecture, or data shape is exactly
# the change a later session must be able to recall. Nothing enforced that: the
# memory read (context_bootstrap) is invoked only from skill/AGENTS.md prose on
# BOTH hosts, and every memory hook is fail-open by design. Measured cost of
# leaving it advisory: 27 retrospectives orphaned outside the store, 0 of 40,860
# recall events ever recording that a memory was used, and 2 of ~75 project
# lanes holding any architecture entry.
#
# The commit is the one action both Claude and Codex must take, and this hook
# already fires there — so the receipt is checked here rather than in a
# host-specific session hook.
#
# WARN-ONLY BY DEFAULT. A noisy gate is worse than no gate, so this reports in
# the packet until its false-positive rate has been measured on real commits.
# Opt in to hard-blocking exactly like the risk gate: BUILDLOOP_ENFORCE_MEMORY=1
# or sessionPrefs.enforceMemoryReceipt.

# Trigger calibration (measured over 112 real commits in this repo):
#   broad substring match ("schema", "contract", "prompt", "/agents/") ... 59% of commits
#   + generated artifacts included ............................................ 51-62%
#   authored knowledge only, derived + tests excluded ......................... 24%
# The first two fire so often they train the reader to ignore the packet, which
# is worse than no gate. The 24% rule fires only on files that ARE the durable
# knowledge -- an agent definition, a skill contract, AGENTS.md, a data-shape
# contract. Blast radius is deliberately NOT a trigger: a 57-file refactor that
# teaches nothing needs no memory entry.
MEMORY_GENERATED_PREFIXES = (
    "architecture/ARCHITECTURE.md",
    "architecture/model.json",
    "docs/build-loop-flow-mockup.html",
)
MEMORY_KNOWLEDGE_RE = re.compile(
    r"(AGENTS\.md$|/SKILL\.md$|^agents/|^\.agents/|^architecture/|/migrations/"
    r"|openapi|\.proto$|schema\.(sql|prisma|graphql)$)"
)


def _enforce_memory_receipt_enabled(root: Path) -> bool:
    """Opt-in gate for the memory hard-block. DEFAULT OFF on both paths."""
    if os.environ.get("BUILDLOOP_ENFORCE_MEMORY") == "1":
        return True
    config_path = root / ".build-loop" / "config.json"
    if config_path.is_file():
        try:
            cfg = json.loads(config_path.read_text(encoding="utf-8"))
            prefs = cfg.get("sessionPrefs") if isinstance(cfg, dict) else None
            if isinstance(prefs, dict) and prefs.get("enforceMemoryReceipt") is True:
                return True
        except (ValueError, OSError, RecursionError):
            pass
    return False


def _head_commit_epoch(root: Path) -> float:
    """Start of the window that counts as 'during this work'.

    Everything since the last commit on this branch is the work being committed
    now, so evidence newer than HEAD is evidence from this unit of work. This
    needs no session-id plumbing and behaves identically under both hosts.
    """
    raw = _run(["git", "log", "-1", "--format=%ct"], cwd=root).strip()
    try:
        return float(raw)
    except ValueError:
        return 0.0


def _is_generated(path: str) -> bool:
    return any(path == g or path.startswith(g) for g in MEMORY_GENERATED_PREFIXES)


def _is_test_path(path: str) -> bool:
    name = path.rsplit("/", 1)[-1]
    return "/test" in path or name.startswith("test_") or name.endswith("_test.py")


def _memory_lane_hits(files: list[str]) -> list[str]:
    """Files that ARE durable knowledge, not files that merely mention it."""
    return [
        f
        for f in files
        if not _is_generated(f) and not _is_test_path(f) and MEMORY_KNOWLEDGE_RE.search(f)
    ]


def _telemetry_since(kind: str, since_epoch: float) -> tuple[bool, str]:
    """True when a telemetry row of `kind` was written after `since_epoch`.

    Fail-open: an unreadable or absent telemetry file yields (False, reason) and
    never raises into the commit path.
    """
    try:
        from _paths import memory_indexes_dir  # type: ignore

        path = memory_indexes_dir() / "TELEMETRY.jsonl"
    except Exception:
        return False, "telemetry path unresolvable"
    if not path.is_file():
        return False, "no telemetry file"
    try:
        # Read the tail only; this file reaches tens of thousands of rows.
        with path.open("rb") as fh:
            fh.seek(0, os.SEEK_END)
            size = fh.tell()
            fh.seek(max(0, size - 200_000))
            tail = fh.read().decode("utf-8", "replace")
    except OSError:
        return False, "telemetry unreadable"
    newest = ""
    for line in tail.splitlines():
        line = line.strip()
        if not line or kind not in line:
            continue
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if row.get("kind") != kind:
            continue
        ts = str(row.get("ts") or "")
        try:
            epoch = _dt.datetime.strptime(ts, "%Y-%m-%dT%H:%M:%SZ").replace(
                tzinfo=_dt.timezone.utc
            ).timestamp()
        except ValueError:
            continue
        if epoch >= since_epoch:
            newest = ts
    return bool(newest), (f"{kind} at {newest}" if newest else f"no {kind} since HEAD")


def _memory_receipt(root: Path, files: list[str], risk: dict) -> dict:
    """Did this unit of work consult memory, and record what it learned?"""
    lane_hits = _memory_lane_hits(files)
    reasons: list[str] = []
    if lane_hits:
        reasons.append(
            f"touches durable-knowledge surface ({len(lane_hits)} file(s)): "
            + ", ".join(lane_hits[:6])
        )
    required = bool(reasons)

    since = _head_commit_epoch(root)
    read_found, read_ev = _telemetry_since("memory-read", since)
    if not read_found:
        packet = root / ".build-loop" / "context-bootstrap.json"
        try:
            if packet.is_file() and packet.stat().st_mtime >= since:
                read_found, read_ev = True, "context-bootstrap.json refreshed since HEAD"
        except OSError:
            pass
    write_found, write_ev = _telemetry_since("memory-write", since)

    return {
        "required": required,
        "reasons": reasons,
        "read": {"found": read_found, "evidence": read_ev},
        "write": {"found": write_found, "evidence": write_ev},
        "satisfied": (not required) or (read_found and write_found),
        "lane_hits": lane_hits,
    }


def _memory_receipt_section(receipt: dict) -> str:
    if not receipt["required"]:
        return (
            "### Memory receipt\n"
            "- not required — diff touches no durable-knowledge surface\n"
        )
    lines = ["### Memory receipt", f"- required: **yes** — {'; '.join(receipt['reasons'])}"]
    for label in ("read", "write"):
        mark = "ok" if receipt[label]["found"] else "MISSING"
        lines.append(f"- {label}: **{mark}** ({receipt[label]['evidence']})")
    if not receipt["satisfied"]:
        lines += [
            "",
            "This change alters something a later session will need to recall, and no "
            "memory activity is recorded for it. Before committing:",
            "",
            "```bash",
            "# read what is already known (any host, searches every project)",
            "python3 scripts/memory_locator.py --query '<topic>' --all-projects --json",
            "# record what this change establishes",
            "python3 scripts/memory_writer.py write --type <decision|architecture|api-contract> \\",
            "  --title '<one line>' --body-file <path>",
            "```",
            "",
            "_WARN-ONLY: this does not block the commit. Set "
            "`BUILDLOOP_ENFORCE_MEMORY=1` once its false-positive rate is measured._",
        ]
    return "\n".join(lines) + "\n"


def _extract_packages(diff_body: str) -> list[str]:
    pkgs: set[str] = set()
    for pat in _PKG_PATTERNS:
        for m in pat.finditer(diff_body):
            name = next((g for g in m.groups() if g), "").split(".")[0]
            if name and len(name) > 1 and not name.startswith("_"):
                pkgs.add(name)
    return sorted(pkgs - _STDLIB)[:10]


def _library_context(diff_body: str) -> str:
    pkgs = _extract_packages(diff_body)
    if not pkgs:
        return "_(no library identifiers in staged diff)_\n"
    if not API_REGISTRY_DB.is_file():
        return "_(api-registry not present — skipping library lookup)_\n"
    cutoff = (_dt.datetime.now(_dt.timezone.utc) - _dt.timedelta(days=30)).timestamp()
    staleness: dict = {}
    if API_REGISTRY_STALENESS.is_file():
        try:
            staleness = json.loads(API_REGISTRY_STALENESS.read_text(encoding="utf-8"))
        except (ValueError, OSError, RecursionError):
            staleness = {}
    lines: list[str] = []
    try:
        conn = sqlite3.connect(f"file:{API_REGISTRY_DB}?mode=ro", uri=True, timeout=2)
    except sqlite3.Error:
        return "_(api-registry read failed)_\n"
    try:
        for pkg in pkgs:
            try:
                row = conn.execute(
                    "SELECT docs_url, latest_version, deprecated_notes FROM services "
                    "WHERE name = ? OR package_ids LIKE ? LIMIT 1",
                    (pkg, f'%"{pkg}"%'),
                ).fetchone()
            except sqlite3.Error:
                row = None
            if row:
                tag = f"`{pkg}`: {row[0] or '(no docs_url)'}"
                if row[1]:
                    tag += f" · latest {row[1]}"
                if row[2]:
                    tag += f" · DEPRECATED: {row[2][:80]}"
                pkg_staleness = staleness.get(pkg)
                age = pkg_staleness.get("age_days") if isinstance(pkg_staleness, dict) else None
                if isinstance(age, (int, float)) and age > 7:
                    tag += f" · cache stale {age}d"
                lines.append(f"- {tag}")
            else:
                lines.append(f"- `{pkg}`: not in api-registry")
            # Research grep
            if RESEARCH_DIR.is_dir():
                pat = re.compile(re.escape(pkg), re.IGNORECASE)
                hits = 0
                for md in sorted(RESEARCH_DIR.glob("*.md")):
                    try:
                        if md.stat().st_mtime < cutoff:
                            continue
                        text = md.read_text(encoding="utf-8", errors="replace")
                    except OSError:
                        continue
                    if pat.search(text):
                        excerpt = next((ln.strip() for ln in text.splitlines() if pat.search(ln)), "")[:140]
                        lines.append(f"  - research: **{md.stem}** — {excerpt}")
                        hits += 1
                        if hits >= 3:
                            break
    finally:
        conn.close()
    return "\n".join(lines) + "\n"


def _graded_content_alignment(root: Path) -> str:
    """Report whether the working tree still matches the index for staged paths.

    git commits the INDEX; a pre-commit verification hook typically runs in the
    WORKING TREE. When those diverge, a green suite certifies bytes that are not
    being committed. Observed 2026-08-07 (RossLabs-AI-Assistant `5066d1f`): tests
    landed WITHOUT their fix because `git add` ran while an implementer had the
    file reverted to prove a mutation, and the hook reported 80/80 green against
    the reverted-then-refixed working tree.

    Divergence is NOT itself a defect — `git add -p` partial staging is normal and
    common, so this section is informational and never blocks. What it does is make
    the mismatch VISIBLE at the moment a verification claim is being attached to a
    commit, so "the suite passed" can be read as "the suite passed against
    something else". Fail-open: any error yields a one-line note.
    """
    try:
        import staged_content_gate as _scg

        result = _scg.check_divergence(root)
    except Exception as exc:  # noqa: BLE001 — never crash a commit over a report section
        return f"_(alignment check unavailable: {exc!r})_\n"

    if result.get("verdict") == "aligned":
        return (
            f"- verdict: **aligned** — working tree matches the index for all "
            f"{result.get('staged_count', 0)} staged path(s); a working-tree test run "
            "describes the same bytes being committed.\n"
        )

    divergent = result.get("divergent") or []
    lines = [
        f"- verdict: **diverged** — {len(divergent)} of {result.get('staged_count', 0)} "
        "staged path(s) differ between the index and the working tree.\n",
        "- **Any verification that ran in the working tree does NOT describe this commit.** "
        "Re-run it against the staged content before treating it as evidence:\n",
        "  `python3 scripts/staged_content_gate.py --run \"<your test command>\"`\n",
        "- divergent paths:\n",
    ]
    for entry in divergent[:20]:
        lines.append(f"  - `{entry.get('path')}` ({entry.get('reason')})\n")
    if len(divergent) > 20:
        lines.append(f"  - … and {len(divergent) - 20} more\n")
    return "".join(lines)


def _intent_verdict(root: Path) -> str | None:
    """`intent_freshness` verdict for ``root``; None on any error (fail-open)."""
    try:
        import intent_freshness as _if

        return _if.evaluate(root).get("verdict")
    except Exception:  # noqa: BLE001 — never crash a commit over a report section
        return None


def _intent_freshness(root: Path) -> str:
    """Report whether `.build-loop/intent.md` describes THIS run or a prior one.

    `scripts/intent_freshness.py` already answers this correctly. The recurring
    failure is not a missing check — it is a check with no caller: Phase 1 is
    supposed to run it and, on 2026-07-21 and again on 2026-08-07, did not. The
    prior corrective action was a paragraph appended to intent.md explaining the
    miss, which is a note in the artifact that itself goes stale; it held for one
    run.

    Putting the read here gives it a caller that cannot be forgotten — the hook
    fires at every git-commit boundary regardless of who commits — and reuses the
    delivery pattern `_graded_content_alignment` already proved out. An auditor
    reading this packet against a stale intent is grading a diff against the
    WRONG north star and cannot say so unless the packet tells it.

    Advisory only: a stale intent never blocks a commit. Fail-open on any error.
    """
    try:
        import intent_freshness as _if

        env = _if.evaluate(root)
    except Exception as exc:  # noqa: BLE001 — never crash a commit over a report section
        return f"_(intent freshness unavailable: {exc!r})_\n"

    verdict = env.get("verdict")
    if verdict == "fresh":
        return f"- verdict: **fresh** — intent.md is stamped for the current run ({env.get('current_run_id')}).\n"
    lines = [f"- verdict: **{verdict}**\n"]
    if env.get("stamped_run_id"):
        lines.append(f"- stamped for: `{env['stamped_run_id']}`\n")
    if env.get("current_run_id"):
        lines.append(f"- current run: `{env['current_run_id']}`\n")
    if env.get("advice"):
        lines.append(f"- {env['advice']}\n")
    lines.append(
        "- **Weigh this diff against the intent with that in mind.** A stale intent.md "
        "describes prior work, so an alignment verdict rendered against it is unfounded; "
        "say so rather than scoring alignment you cannot actually assess.\n"
    )
    return "".join(lines)


def _recent_trajectory(root: Path) -> str:
    state_path = root / ".build-loop" / "state.json"
    if not state_path.is_file():
        return "_(no active build trajectory)_\n"
    try:
        data = json.loads(state_path.read_text(encoding="utf-8"))
    except (ValueError, OSError, RecursionError):
        return "_(no active build trajectory)_\n"
    runs = data.get("runs") if isinstance(data, dict) else None
    if not isinstance(runs, list) or not runs or not isinstance(runs[-1], dict):
        return "_(no active build trajectory)_\n"
    last = runs[-1]
    ts_str = last.get("endedAt") or last.get("date") or ""
    if not isinstance(ts_str, str):
        return "_(no active build trajectory — timestamp is not text)_\n"
    try:
        if "T" in ts_str and ts_str.endswith("Z") and "-" not in ts_str:
            run_ts = _dt.datetime.strptime(ts_str, "%Y%m%dT%H%M%SZ").replace(tzinfo=_dt.timezone.utc)
        else:
            run_ts = _dt.datetime.fromisoformat(ts_str.replace("Z", "+00:00"))
        if run_ts.tzinfo is None:
            return "_(no active build trajectory — timestamp has no timezone)_\n"
    except (ValueError, TypeError):
        return "_(no active build trajectory — timestamp unparseable)_\n"
    age_min = (_dt.datetime.now(_dt.timezone.utc) - run_ts).total_seconds() / 60
    if age_min > TRAJECTORY_FRESH_MIN:
        return f"_(last run {int(age_min)} min old — beyond {TRAJECTORY_FRESH_MIN} min window)_\n"
    chunks = last.get("chunks")
    if not isinstance(chunks, list) or not chunks:
        phases = last.get("phases")
        execute = phases.get("execute") if isinstance(phases, dict) else None
        nested = execute.get("chunks") if isinstance(execute, dict) else None
        chunks = nested if isinstance(nested, list) else []
    goal = last.get("goal")
    out = [f"- goal: {goal[:160] if isinstance(goal, str) else '(unavailable)'}", f"- chunks: {len(chunks)}"]
    raw_decisions = last.get("judge_decisions")
    decisions = [row for row in raw_decisions if isinstance(row, dict)] if isinstance(raw_decisions, list) else []
    if decisions:
        out.append("- last 3 judge_decisions:")
        for jd in decisions[-3:]:
            raw_brief = jd.get("brief") or jd.get("reason") or ""
            brief = raw_brief[:80] if isinstance(raw_brief, str) else "(unavailable)"
            out.append(f"  - {jd.get('judge_id', '?')} → {jd.get('verdict', '?')}: {brief}")
    else:
        out.append("- (no judge_decisions yet)")
    return "\n".join(out) + "\n"


def _record_runs_judge_entry(
    root: Path, commit_hash: str, status: str, brief: str, risk: dict | None = None
) -> None:
    """Append a synthetic judge_decisions entry to runs[-1]; idempotent on (target, status) within 60s.

    `risk` (optional) is the dict from `_classify_risk` — recording risk_level
    and risky_files here makes a skipped/bypassed high-risk commit detectable
    after the fact, and lets `_has_matching_risk_verdict` later confirm a
    verdict recorded on this entry actually covers the risky files."""
    state_path = root / ".build-loop" / "state.json"
    if not state_path.is_file():
        return
    try:
        data = json.loads(state_path.read_text(encoding="utf-8"))
    except (ValueError, OSError, RecursionError):
        return
    if not isinstance(data, dict):
        return
    runs = data.setdefault("runs", [])
    if not isinstance(runs, list) or any(not isinstance(run, dict) for run in runs):
        return
    now_dt = _dt.datetime.now(_dt.timezone.utc)

    def _fresh_hook_run() -> dict:
        return {
            "run_id": f"hook_{now_dt.strftime('%Y%m%dT%H%M%SZ')}",
            "date": now_dt.strftime("%Y-%m-%dT%H:%M:%SZ"),
            "goal": "(hook-only commit; no orchestrator run)",
            # A stub is not a verdict: "partial" depressed every pass rate.
            "kind": "hook-only", "outcome": "unknown", "phases": {}, "filesTouched": [],
            "diagnosticCommands": [], "manualInterventions": [],
            "active_experimental_artifacts": [], "judge_decisions": [],
        }

    if not runs:
        runs.append(_fresh_hook_run())
    else:
        # Membership guard (RCA 2026-07-11): do NOT attach this commit's packet to
        # runs[-1] when the trigger time falls outside that run's own window — a stale
        # runs[-1] from a prior/other session would otherwise absorb today's verdict.
        # Open the packet on a fresh hook-run entry instead. Fail-open: any import/parse
        # error keeps the historical append-to-last behavior.
        attach_to_last = True
        try:
            from temporal_membership import run_window as _rw, is_member as _im

            ws, we = _rw(runs[-1])
            attach_to_last, _reason = _im(now_dt, now_dt, ws, we)
        except Exception:
            attach_to_last = True
        if not attach_to_last:
            runs.append(_fresh_hook_run())
    decisions = runs[-1].setdefault("judge_decisions", [])
    if not isinstance(decisions, list):
        return
    for existing in decisions:
        if not isinstance(existing, dict):
            continue
        if existing.get("target") == commit_hash and existing.get("status") == status:
            try:
                ets = _dt.datetime.fromisoformat(existing.get("ts", "").replace("Z", "+00:00"))
                if (now_dt - ets).total_seconds() < 60:
                    return
            except (ValueError, TypeError, AttributeError):
                pass
    decisions.append({
        "judge_id": "independent-auditor-hook", "target": commit_hash,
        "status": status, "verdict": "pending", "brief": brief,
        "ts": now_dt.isoformat(timespec="seconds"),
        "risk_level": (risk or {}).get("level"),
        "risky_files": (risk or {}).get("risky_files") or [],
    })
    tmp = state_path.with_suffix(".json.tmp")
    try:
        tmp.write_text(json.dumps(data, indent=2), encoding="utf-8")
        os.replace(tmp, state_path)
    except OSError:
        tmp.unlink(missing_ok=True)


# ---------------------------------------------------------------------------
# Packet emission


def _receipt_ledger_path() -> Path:
    state = os.environ.get("XDG_STATE_HOME") or str(Path.home() / ".local" / "state")
    return Path(state) / "build-loop" / "memory-receipt-ledger.jsonl"


def _record_receipt_observation(
    root: Path, commit_hash: str, receipt: dict, enforced: bool, blocked: bool
) -> None:
    """Append one row per real commit so the gate can be measured, not guessed.

    The historical replay that calibrated the trigger is a proxy: it reconstructs
    what WOULD have fired. This records what DOES fire, across every repo whose
    pre-commit hook runs this, so enforcement is turned on against observed
    precision rather than a backtest. Append-only, fail-open, never raises into
    the commit path.
    """
    try:
        path = _receipt_ledger_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        row = {
            "ts": _dt.datetime.now(_dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "repo": root.name,
            "commit": commit_hash,
            "required": receipt.get("required"),
            "satisfied": receipt.get("satisfied"),
            "read": bool((receipt.get("read") or {}).get("found")),
            "write": bool((receipt.get("write") or {}).get("found")),
            "lane_hits": (receipt.get("lane_hits") or [])[:10],
            "enforced": enforced,
            "blocked": blocked,
        }
        with path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(row) + "\n")
    except Exception:
        return


def _emit_packet(root: Path, cmd: str = "") -> int:
    # Advisory rendering/persistence must never revoke an integrity decision.
    decision = {"exit_code": 0}
    try:
        return _build_packet(root, cmd, decision)
    except Exception as exc:  # advisory failures remain non-blocking
        sys.stderr.write(
            f"[independent-commit-auditor] internal error: {exc!r}; "
            f"retaining integrity exit {decision['exit_code']}.\n"
        )
        return decision["exit_code"]


def _build_packet(root: Path, cmd: str, decision: dict) -> int:
    files = _staged_files()
    diff_body = _staged_diff()
    diff_stat = _staged_stat()

    if not files:
        # Empty commit or no staged changes — let git handle the error itself.
        return 0

    # Deterministic block first (zero-judgment hard fails)
    blocked, reason = _deterministic_block(files, diff_body)
    decision["exit_code"] = 2 if blocked else 0

    # Release-surface scan on staged Swift (high → block unless bypassed with a reason).
    try:
        release_scan = release_surface_findings(files, diff_body, _staged_blob)
    except Exception:  # noqa: BLE001 — a scan failure never blocks
        release_scan = {"applicable": False, "block": [], "warn": []}
    bypass_reason, bypass_source = _release_surface_bypass(cmd)
    release_blocked = bool(release_scan["block"]) and (
        not bypass_reason or bypass_reason.lower() in _BYPASS_NON_REASONS
    )
    if release_blocked:
        decision["exit_code"] = 2
    if release_scan["block"] and not release_blocked:
        _log_release_surface_bypass(root, bypass_reason or "", bypass_source, release_scan["block"])

    # Risk classification (learn/risk-gated-commit-audit) — always computed so
    # the packet, the recorded runs[] entry, and the opt-in hard block below
    # all see the same verdict.
    risk = _classify_risk(files, diff_body)
    enforce_risk_audit = _enforce_risk_audit_enabled(root)
    risk_blocked = False
    risk_block_reason = ""
    if (
        not blocked
        and risk["level"] == "high"
        and enforce_risk_audit
        and not _has_matching_risk_verdict(root, risk["risky_files"])
    ):
        risk_blocked = True
        decision["exit_code"] = 2
        risk_block_reason = (
            "high-risk commit without a matching independent audit — run the audit on this "
            "diff, record the verdict, then commit"
        )

    memory_receipt = _memory_receipt(root, files, risk)
    enforce_memory = _enforce_memory_receipt_enabled(root)
    memory_blocked = (
        enforce_memory and memory_receipt["required"] and not memory_receipt["satisfied"]
    )
    if memory_blocked:
        decision["exit_code"] = 2

    # Gather context (each optional, "(none found)" when missing)
    intent = _read_optional(root / ".build-loop" / "intent.md", MAX_TEXT_CHARS)
    goal = _read_optional(root / ".build-loop" / "goal.md", MAX_TEXT_CHARS)
    claude_md = _read_optional(root / "CLAUDE.md", MAX_TEXT_CHARS)
    readme_head = "\n".join(_read_optional(root / "README.md").splitlines()[:README_HEAD_LINES])
    prd_path, prd_body = _find_prd(root)
    constitution = _read_optional(Path.home() / ".build-loop" / "memory" / "constitution.md")
    trajectory = _strip_self_assessment(_run(["git", "log", "--oneline", "-5"]).strip())

    rule_ids = _constitution_rule_ids(constitution, files, diff_body)

    diff_display, truncated = _truncate_lines(diff_body, MAX_DIFF_LINES)

    # Write packet to stderr so the running Claude session can render it.
    out = sys.stderr.write
    out("\n")
    out("## Audit packet\n")
    out(f"_emitted by audit_before_commit.py at {_dt.datetime.now(_dt.timezone.utc).isoformat(timespec='seconds')}_\n\n")

    if blocked:
        out(f"### DETERMINISTIC BLOCK\n{reason}\n\n")

    if memory_blocked:
        out("### MEMORY RECEIPT BLOCK\n")
        out("This diff changes durable knowledge but no memory read/write is recorded "
            "for it. Read the store, write what changed, then commit.\n\n")

    out(_release_surface_section(
        release_scan, bypass_reason if release_scan["block"] else None, bypass_source, release_blocked
    ))

    if risk_blocked:
        out(f"### RISK GATE BLOCK\n{risk_block_reason}\n\n")
        out("Risky files:\n")
        for f in risk["risky_files"]:
            out(f"- `{f}`\n")
        out("\n")

    # What is being GRADED vs what is being COMMITTED. A verification that ran
    # against the working tree describes different bytes than the ones git is
    # about to record whenever the index and worktree have diverged.
    out("### Graded-content alignment\n")
    out(_graded_content_alignment(root))
    out("\n")

    out("### Risk classification\n")
    out(f"- level: **{risk['level']}**\n")
    if risk["reasons"]:
        out("- reasons:\n")
        for r in risk["reasons"]:
            out(f"  - {r}\n")
    else:
        out("- reasons: _(none)_\n")
    out(f"- enforceRiskAudit: {enforce_risk_audit}\n\n")

    out(_memory_receipt_section(memory_receipt))
    out("\n")

    out("### Staged diff\n")
    out("```\n")
    out(diff_stat or "(no stat)\n")
    out("```\n\n")
    out(f"Files staged ({len(files)}):\n")
    for f in files[:50]:
        out(f"- `{f}`\n")
    if len(files) > 50:
        out(f"- … and {len(files) - 50} more\n")
    out("\n")
    out("Diff body" + (" (truncated)" if truncated else "") + ":\n")
    out("```diff\n")
    out(diff_display or "(empty)")
    out("\n```\n\n")

    # Freshness FIRST, so the intent text below is read with the right weight.
    out("### Intent freshness\n")
    out(_intent_freshness(root))
    out("\n")

    # A stale intent.md (stamped for a prior run) and the goal.md written beside
    # it describe OTHER work. Pasting them here made auditors grade the diff
    # against an unrelated goal; withhold them and name the honest basis.
    if _intent_verdict(root) == "stale":
        withheld = (
            "_(withheld: intent.md and goal.md are stamped for a prior run and describe "
            "other work. Judge this diff on its own evidence: the diff, its tests, and the "
            "commit message. Do not score alignment against these files.)_\n\n"
        )
        out("### Intent\n" + withheld)
        out("### Goal\n" + withheld)
        intent = goal = "withheld-stale"  # present on disk; skip the missing-spec preflight
    else:
        out("### Intent\n")
        out((intent or "_(none found)_") + "\n\n")

        out("### Goal\n")
        out((goal or "_(none found)_") + "\n\n")

    missing_spec = [rel for rel, body in zip(PREFLIGHT_REQUIRED, (intent, goal)) if not body.strip()]
    if missing_spec:
        out(
            "### Preflight: spec inputs missing\n"
            f"{', '.join(missing_spec)} is empty or absent. Without the stated intent and goal "
            "this packet cannot support yay or nay: render **look again** and name the missing "
            "file, unless the orchestrator writes it from the approved plan first.\n\n"
        )

    out("### Repo CLAUDE.md (head)\n")
    out((claude_md or "_(none found)_") + "\n\n")

    out("### README (head)\n")
    out((readme_head or "_(none found)_") + "\n\n")

    out("### PRD reference\n")
    if prd_path:
        out(f"From `{prd_path}`:\n\n{prd_body}\n\n")
    else:
        out("_(none found)_\n\n")

    out("### Constitution rules in scope\n")
    if rule_ids:
        for rid in rule_ids:
            out(f"- `{rid}`\n")
        out("\n")
    else:
        out("_(none matched by keyword)_\n\n")

    out("### Trajectory (last 5 commits)\n")
    out("```\n")
    out((trajectory or "(no history)") + "\n")
    out("```\n\n")

    # Upgrade 1 — parallel research-context path (IntPro arXiv:2603.03325)
    out("### Library / research context\n")
    out(_library_context(diff_body) + "\n")

    # Upgrade 2 — process-observation (Agent-as-a-Judge arXiv:2410.10934)
    out("### Recent trajectory\n")
    out(_recent_trajectory(root) + "\n")

    # Upgrade 4 — persist a synthetic hook-path entry to runs[].judge_decisions[]
    commit_hash = _run(["git", "rev-parse", "--short", "HEAD"]).strip() or "staged"
    if blocked:
        status = "deterministic_block"
    elif risk_blocked:
        status = "risk_block"
    elif memory_blocked:
        status = "memory_receipt_block"
    elif release_blocked:
        status = "release_surface_block"
    else:
        status = "packet_emitted"
    _record_runs_judge_entry(
        root, commit_hash, status, reason if blocked else f"{len(files)} files staged", risk=risk
    )
    _record_receipt_observation(root, commit_hash, memory_receipt, enforce_memory, memory_blocked)

    out("### Verdict request\n")
    if risk["level"] == "high":
        out("**THIS DIFF IS HIGH-RISK.** Signals fired:\n")
        for r in risk["reasons"]:
            out(f"- {r}\n")
        out(
            "\nAn independent verdict is REQUIRED before this commit is considered reviewed. "
            "The verdict MUST explicitly cite the specific risky files:\n"
        )
        for f in risk["risky_files"]:
            out(f"- `{f}`\n")
        out("\n")
    if risk.get("stranger_test_files"):
        out("**Stranger test (required):** " + STRANGER_TEST_BLOCK + "\n\n")
    out("Render ONE of the four verdicts in your next assistant message, naming the verdict explicitly:\n\n")
    out("- **yay (approve)** — packet aligns with intent + constitution; the commit ships as-is.\n")
    out("- **nay (reject)** — packet contradicts intent or trips a constitution rule; the commit should not land.\n")
    out("- **suggest correction** — partial alignment; name specific edits the implementer should make before re-committing.\n")
    out("- **look again** — context insufficient to judge; name the missing artifact (PRD section, prior decision, test result) and gather it.\n\n")
    out("**Anti-bias instruction (apply before emitting the verdict):**\n")
    out(ANTI_BIAS_BLOCK + "\n\n")
    out("After rendering the verdict, persist it to runs[] with:\n")
    out("`python3 scripts/audit_record_verdict.py --verdict <yay|nay|suggest|look-again> --reason \"<one-line>\" "
        "--oracle-completeness '{\"covered\":\"<what the checks exercise>\",\"uncovered\":\"<paths left unchecked>\",\"coverage\":\"full|partial|thin\"}'`\n\n")
    out("Include `--oracle-completeness` whenever you can judge how much of the changed surface the tests/checks actually cover — "
        "a green gate with a thin oracle is false confidence (arXiv:2606.09863); recording coverage makes it visible. The flag is optional and never blocks.\n\n")
    out("This audit packet is independent of any orchestrator dispatch. The hook fires at the git-commit boundary on every commit.\n\n")

    return 2 if (blocked or risk_blocked or memory_blocked or release_blocked) else 0


# ---------------------------------------------------------------------------
# Entry point


PREFLIGHT_REQUIRED = (".build-loop/intent.md", ".build-loop/goal.md")


def preflight(root: Path) -> dict:
    """Are the auditor's required spec inputs on disk?

    Evidence (retro f8f4abf6, 2026-09-25): a round-5 auditor envelope came back
    at confidence 0.6 with `context_seen.intent: false, goal: false`. It judged
    a security diff against no stated intent, and nothing stopped the dispatch.
    The orchestrator runs this before dispatching `independent-auditor`; a
    non-empty `missing` means write the files from the plan first, or refuse
    the dispatch and say why. An empty file counts as missing.
    """
    missing = [
        rel for rel in PREFLIGHT_REQUIRED
        if not _read_optional(root / rel, MAX_TEXT_CHARS).strip()
    ]
    return {
        "ok": not missing,
        "missing": missing,
        "remediation": (
            "" if not missing else
            "Write " + " and ".join(missing) + " from the approved plan before dispatching "
            "independent-auditor, or refuse the dispatch and record why. An auditor without "
            "intent/goal can only return look_again."
        ),
    }


def main() -> int:
    if "--preflight" in sys.argv[1:]:
        result = preflight(_repo_root())
        if "--json" in sys.argv[1:]:
            print(json.dumps(result))
        else:
            print("preflight: ok" if result["ok"] else f"preflight: MISSING {', '.join(result['missing'])}. {result['remediation']}")
        return 0 if result["ok"] else 1

    if os.environ.get("BUILDLOOP_AUDIT_BYPASS") == "1":
        _log_bypass("BUILDLOOP_AUDIT_BYPASS=1")
        try:
            root = _repo_root()
            commit_hash = _run(["git", "rev-parse", "--short", "HEAD"]).strip() or "staged"
            # Classify risk even on bypass so a skipped high-risk commit is
            # detectable after the fact via runs[].judge_decisions[].risk_level.
            try:
                risk = _classify_risk(_staged_files(), _staged_diff())
            except Exception:  # noqa: BLE001 — bypass must never fail on risk classification
                risk = None
            _record_runs_judge_entry(root, commit_hash, "bypass", "BUILDLOOP_AUDIT_BYPASS=1", risk=risk)
        except Exception:  # noqa: BLE001 — never crash a commit
            pass
        sys.stderr.write("[independent-commit-auditor] BYPASS active (BUILDLOOP_AUDIT_BYPASS=1) — logged.\n")
        # The blanket bypass carries no reason, so it does not waive a
        # high-strength release surface; only the scoped, reasoned bypass does.
        try:
            files = _staged_files()
            rs = release_surface_findings(files, _staged_diff(), _staged_blob)
            if rs["block"]:
                reason_txt, source = _release_surface_bypass("")
                if not reason_txt or reason_txt.lower() in _BYPASS_NON_REASONS:
                    sys.stderr.write(_release_surface_section(rs, reason_txt, source, True))
                    return 2
                _log_release_surface_bypass(_repo_root(), reason_txt, source, rs["block"])
                sys.stderr.write(_release_surface_section(rs, reason_txt, source, False))
        except Exception:  # noqa: BLE001 — bypass path never crashes
            pass
        return 0

    # Read tool input from stdin (PreToolUse hook contract); tolerate absence.
    raw = ""
    try:
        if not sys.stdin.isatty():
            raw = sys.stdin.read()
    except OSError:
        raw = ""

    # The hook matcher already filtered to Bash + git commit, but defensively
    # check the command if we received structured JSON.
    cmd = ""
    if raw:
        try:
            payload = json.loads(raw)
            cmd = payload.get("tool_input", {}).get("command", "") if isinstance(payload, dict) else ""
            if cmd and not re.search(r"\bgit\s+commit\b", cmd):
                return 0
            # Skip --no-verify / --amend dry-runs and configure-only invocations
            if re.search(r"\bgit\s+commit\b.*--no-verify\b", cmd):
                _log_bypass(f"--no-verify on: {cmd[:120]}")
        except (ValueError, json.JSONDecodeError):
            pass

    root = _repo_root()
    try:
        return _emit_packet(root, cmd=cmd)
    except Exception as exc:  # noqa: BLE001
        # Never crash a commit. Log and proceed.
        sys.stderr.write(f"[independent-commit-auditor] internal error: {exc!r} — proceeding without packet.\n")
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
