#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2025-2026 Tyrone Ross, Jr <46267523+tyroneross@users.noreply.github.com>
# SPDX-License-Identifier: Apache-2.0
"""Canonical writer for build-loop-memory files with provenance frontmatter.

Companion to memory_index.py. Memory writes go through this script so
every entry under the canonical build-loop-memory lanes carries the provenance fields
that make cross-repo trust gradients possible. Concurrent-presence
detection is a separate concern owned by Rally Point presence
(scripts/rally_point/presence.py), not this writer.

Provenance schema (YAML frontmatter added to every memory file):
  ---
  name: <slug>
  description: <one-line summary>
  type: tool | deployment | library-choice | user-preference | pattern | feedback | reference | design | convention | gotcha | decision | contract
  source_repo: "<git remote url or null>"
  source_workdir: "<abs path>"
  source_run_id: "run_<UTC>_<hash>"
  source_host: "claude_code | codex | gemini | other"
  cross_repo_validated: false   # flips true when a different repo applies it
  applied_in_repos: []          # appended-to when a different repo applies it
  created_at: "ISO8601 UTC"
  last_updated_at: "ISO8601 UTC"
  ---

Optional work-tracking field (passed through ``extra_frontmatter``, never
required, never added to existing memories): ``status: open | pending |
completed``. The convention is enforced by the caller, not validated here,
per the project's "deterministic only for known risks" rule.

Subcommands:
  write          — create or update a memory file. Adds/refreshes provenance
                   frontmatter, preserves applied_in_repos history, then
                   appends a row to memory_index.
  mark-applied   — flag that the CURRENT repo successfully applied a memory
                   that originated elsewhere. Appends to applied_in_repos[]
                   and flips cross_repo_validated=true once a second repo
                   confirms the lesson holds.
  migrate        — idempotent one-time backfill: add provenance frontmatter
                   to existing memory files that don't have it. Safe to
                   re-run; never overwrites a file that already has all the
                   required fields.

Concurrency: atomic writes (tmpfile + os.replace). The memory file IS the
lock — no separate lock file. The INDEX append uses memory_index.py's
existing fcntl-based locking.

Auto-commit: after a successful write the just-written file is committed in
its memory repo (git add + commit) so memories are never left uncommitted.
Author/committer stay the human's default git config — no agent identity is
ever set. Fire-and-forget and fail-open: a non-git dir, a commit failure, or a
missing git binary WARNs to stderr but never blocks the write. Batch callers
that prefer one commit at the end can set ``BUILD_LOOP_MEMORY_AUTOCOMMIT=0``
(or ``false``) to write the file without committing; default is ON.

Stdlib only. Python 3.11+.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import memory_index as mi  # noqa: E402
import memory_update_ledger as mul  # noqa: E402

from _paths import (  # type: ignore  # noqa: E402
    memory_scope,
    project_lessons_dir,
    set_memory_workdir,
    top_level_lessons_dir,
)


def default_memory_dir() -> Path:
    """Default durable memory write lane: top-level canonical lessons."""
    return top_level_lessons_dir()


DEFAULT_MEMORY_DIR = default_memory_dir()

# Project sublanes that live as siblings under ``projects/<slug>/``.
# When a caller passes ``--file <lane>/x.md`` or ``--file projects/<slug>/<lane>/x.md``
# under ``--scope project``, the writer re-resolves memory_dir to the sublane
# rather than nesting beneath ``lessons/``. Match the lane helpers in _paths.py.
PROJECT_SUBLANES = frozenset({
    "lessons", "issues", "decisions", "debugging", "design", "product",
    "architecture", "raw", "research",
})

# Top-level lanes (siblings under ``build-loop-memory/``). Same idea: a
# ``--scope top-level --file <lane>/x.md`` should land in the lane, not nested
# under ``lessons/``.
TOP_LEVEL_LANES = frozenset({
    "lessons", "debugging", "design", "product", "architecture",
})

VALID_HOSTS = frozenset({"claude_code", "codex", "gemini", "other"})
MEMORY_KINDS = ("personal-preference", "engineering-pattern", "failure-prevention", "optimization")


def memory_kind(fields: dict) -> str | None:
    """Explicit purpose wins. Preserve legacy storage types and paths."""
    if "memory_kind" in fields:
        kind = fields["memory_kind"]
        return kind if kind in MEMORY_KINDS else None
    typ = str(fields.get("type"))
    if typ == "lesson":
        name = str(fields.get("name", "")).lower().replace("-", " ")
        if re.search(r"\b(optimization|latency|ranking|token budget|caching)\b", name):
            return "optimization"
        if re.search(r"\b(pattern|replay|recipe)\b", name):
            return "engineering-pattern"
        if re.search(r"\b(failure|regression|stale|duplicate|mismatch|bug|avoid|never)\b",
                     name + " " + str(fields.get("description", "")).lower()):
            return "failure-prevention"
    return {"user-preference": "personal-preference", "pattern": "engineering-pattern",
            "procedure": "engineering-pattern", "gotcha": "failure-prevention",
            "debug-fix": "failure-prevention"}.get(typ)


VALID_TYPES = frozenset({
    "tool", "deployment", "library-choice", "user-preference", "pattern",
    "feedback", "reference", "design", "convention", "gotcha", "decision",
    "contract", "lesson", "run-summary", "debug-incident", "debug-fix",
    "procedure", "architecture", "api-contract", "design-guidance",
    "product-idea", "product-backlog", "product-opportunity",
    "product-use-case", "product-ruled-out", "source-summary", "agent",
    "plugin", "skill",
    # Research catalog types declared by build-loop-memory/config/memory-schema.yaml.
    "research-report", "research-group", "research-catalog", "research-candidate",
    "research-ingest-bundle", "synthesized-lessons", "workflow-template",
    # Existing research bundles use the schema's historical underscore forms.
    "research_ingest_bundle", "synthesized_lessons", "workflow_template",
})

REQUIRED_PROVENANCE_FIELDS = frozenset({
    "source_workdir", "source_run_id", "source_host",
    "cross_repo_validated", "applied_in_repos",
    "created_at", "last_updated_at",
})


def iso_utc(now: datetime | None = None) -> str:
    now = now or datetime.now(timezone.utc)
    return now.strftime("%Y-%m-%dT%H:%M:%SZ")


# ---------------------------------------------------------------------------
# Frontmatter parser (lightweight YAML subset — stdlib only)
# ---------------------------------------------------------------------------


def _split_frontmatter(text: str) -> tuple[dict, str]:
    """Return (frontmatter_dict, body). Empty frontmatter dict if absent.

    Parses a simple YAML subset:
      - key: value
      - key: ["item1", "item2"]   (JSON-style list)
      - key:                       (multi-line not supported — single line only)
    Quoted strings: "..." OR '...' (quotes stripped). Booleans: true/false.
    Null: ~ or null. Numbers: int/float.
    """
    if not text.startswith("---\n"):
        return {}, text
    end = text.find("\n---\n", 4)
    if end == -1:
        return {}, text
    block = text[4:end]
    body = text[end + 5 :]
    fm: dict[str, Any] = {}
    for line in block.splitlines():
        line = line.rstrip()
        if not line or line.lstrip().startswith("#"):
            continue
        # Match `key: value` — value may be empty.
        m = re.match(r"^([A-Za-z_][A-Za-z0-9_]*)\s*:\s*(.*)$", line)
        if not m:
            continue
        key, val = m.group(1), m.group(2).strip()
        fm[key] = _coerce_scalar(val)
    return fm, body


def _coerce_scalar(val: str) -> Any:
    if val == "" or val == "~" or val.lower() == "null":
        return None
    if val.lower() == "true":
        return True
    if val.lower() == "false":
        return False
    if val.startswith("[") and val.endswith("]"):
        try:
            return json.loads(val)
        except json.JSONDecodeError:
            return val
    if (val.startswith('"') and val.endswith('"')) or (
        val.startswith("'") and val.endswith("'")
    ):
        return val[1:-1]
    try:
        return int(val)
    except ValueError:
        pass
    try:
        return float(val)
    except ValueError:
        pass
    return val


def _emit_frontmatter(fm: dict) -> str:
    """Serialize back to the YAML subset we parse. Preserves key order via
    insertion order (Python 3.7+ dicts are ordered)."""
    lines = ["---"]
    for k, v in fm.items():
        lines.append(f"{k}: {_emit_scalar(v)}")
    lines.append("---")
    return "\n".join(lines) + "\n"


def _emit_scalar(v: Any) -> str:
    if v is None:
        return "null"
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, (int, float)):
        return str(v)
    if isinstance(v, list):
        # Standard JSON: item separator = ',', key separator = ':'.
        # Use compact form to keep frontmatter scannable.
        return json.dumps(v, separators=(",", ":"))
    if isinstance(v, dict):
        return json.dumps(v, separators=(",", ":"))
    s = str(v)
    if any(c in s for c in ":#[]{},&*!|>'\"%@`") or s != s.strip():
        return json.dumps(s)
    return s


# ---------------------------------------------------------------------------
# Atomic IO
# ---------------------------------------------------------------------------


def _content_index_writethrough(path: Path) -> None:
    """Upsert *path* into the FTS content index right after a durable write lands.

    Measured 2026-09-01: nothing refreshed content_fts.sqlite on write, so three
    decisions written that day were absent from it. A full incremental build()
    costs 33s over 10,545 docs, too slow to sit on a write path, so this calls
    the targeted single-file upsert (content_index.index_paths) instead.

    Never raises. Bounds any lock-contention stall to a short fail-fast busy
    timeout well under a second (not sqlite3's 5.0s default) rather than truly
    never slowing the write — under contention it SKIPS the upsert rather than
    blocking, so a contended document stays absent from the index until the next
    `content_index.py build`. Guard is cheapest
    test first: env switches, then suffix, then store-root membership, and
    only then the content_index import (sqlite3 et al) and the actual upsert.
    Duplicated verbatim in atomic_io.py's ``_content_index_writethrough`` — the
    two durable-write choke points can't share a module here without inventing
    a new one, but the actual indexing logic (content_index.index_paths) is
    written exactly once.
    """
    if os.environ.get("BUILD_LOOP_CONTENT_INDEX_WRITETHROUGH", "1") == "0":
        return
    if os.environ.get("BUILD_LOOP_MEMORY_CONTENT", "1") == "0":
        return
    try:
        if Path(path).suffix.lower() != ".md":
            return
        from _paths import memory_store_root  # noqa: PLC0415
        store = memory_store_root()
        try:
            Path(path).resolve().relative_to(store.resolve())
        except ValueError:
            return
        import content_index  # noqa: PLC0415
        content_index.index_paths([path], store=store)
    except Exception:  # noqa: BLE001 — an index failure must never fail a memory write
        pass


def _atomic_write_text(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(
        prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent)
    )
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(content)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, path)
    except Exception:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
    _content_index_writethrough(path)


def _telemetry_path_for_write(memory_dir: Path) -> Path:
    """Use the canonical telemetry stream for canonical memory-store writes."""
    try:
        from _paths import memory_indexes_dir, memory_store_root  # noqa: PLC0415
        Path(memory_dir).resolve().relative_to(memory_store_root().resolve())
    except Exception:  # noqa: BLE001 — retain isolated telemetry if path resolution degrades
        # An explicit external --memory-dir is an isolated caller-owned store.
        return Path(memory_dir) / "TELEMETRY.jsonl"
    return memory_indexes_dir() / "TELEMETRY.jsonl"


def _detect_git_remote(workdir: Path) -> str | None:
    try:
        r = subprocess.run(
            ["git", "-C", str(workdir), "remote", "get-url", "origin"],
            capture_output=True, text=True, timeout=2,
        )
        if r.returncode == 0:
            return r.stdout.strip() or None
    except (OSError, subprocess.SubprocessError):
        pass
    return None


def _detect_git_head(workdir: Path) -> str | None:
    """Return the full sha of HEAD in workdir, or None if unavailable."""
    try:
        r = subprocess.run(
            ["git", "-C", str(workdir), "rev-parse", "HEAD"],
            capture_output=True, text=True, timeout=2,
        )
        if r.returncode == 0:
            return r.stdout.strip() or None
    except (OSError, subprocess.SubprocessError):
        pass
    return None


def _autocommit_enabled() -> bool:
    """Honor BUILD_LOOP_MEMORY_AUTOCOMMIT. Default ON; ``0``/``false`` skips."""
    raw = os.environ.get("BUILD_LOOP_MEMORY_AUTOCOMMIT")
    if raw is None:
        return True
    return raw.strip().lower() not in {"0", "false", "no", "off"}


def _git_toplevel(path: Path) -> Path | None:
    """Return the git work-tree root containing ``path``, or None if not a repo."""
    try:
        r = subprocess.run(
            ["git", "-C", str(path.parent), "rev-parse", "--show-toplevel"],
            capture_output=True, text=True, timeout=2,
        )
        if r.returncode == 0 and r.stdout.strip():
            return Path(r.stdout.strip())
    except (OSError, subprocess.SubprocessError):
        pass
    return None


_GIT_ADD_TIMEOUT = 10  # Bound caller waiting, never the Git child's lifetime.
_GIT_COMMIT_TIMEOUT = 45  # Leave headroom under the transcript caller's 60s budget.
_STALE_LOCK_DEFAULT_MINUTES = 1  # The reported 341s orphan escaped the old 10min threshold.


def _run_git(args: list[str], *, timeout: float) -> subprocess.CompletedProcess:
    """Bound the caller's wait without terminating an index-writing child.

    Git owns lock cleanup. A detached session and file-backed output let it
    finish even when a hook caller times out or exits; pipes could break or
    fill after that caller disappears. Timeout means outcome pending, not
    failure or permission to retry. Never signal Git or unlink its locks.
    """
    with tempfile.TemporaryFile(mode="w+t") as stdout, tempfile.TemporaryFile(mode="w+t") as stderr:
        proc = subprocess.Popen(
            args, stdin=subprocess.DEVNULL, stdout=stdout, stderr=stderr,
            text=True, start_new_session=True,
        )
        try:
            proc.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            print(
                f"WARN: memory git wait expired after {timeout}s; pid {proc.pid} "
                f"left running, outcome pending; do not retry: {args!r}",
                file=sys.stderr,
            )
            raise
        stdout.seek(0)
        stderr.seek(0)
        out, err = stdout.read(), stderr.read()
    if proc.returncode != 0:
        raise subprocess.CalledProcessError(
            proc.returncode, args, output=out, stderr=err,
        )
    return subprocess.CompletedProcess(args, proc.returncode, out, err)


def _lock_holder(lock: Path) -> str:
    """Return ``held`` (a process has the lock open), ``none``, or ``unknown``."""
    try:
        r = subprocess.run(
            ["lsof", "-t", str(lock)],
            capture_output=True, text=True, timeout=5,
        )
    except (OSError, subprocess.SubprocessError):
        return "unknown"
    if r.stdout.strip():
        return "held"
    if r.returncode in (0, 1) and not r.stderr.strip():
        # lsof exits 1 for no matches; diagnostics can mean incomplete visibility.
        return "none"
    return "unknown"


def _stale_lock_minutes() -> float:
    raw = os.environ.get("BUILD_LOOP_MEMORY_STALE_LOCK_MINUTES")
    try:
        val = float(raw) if raw is not None else _STALE_LOCK_DEFAULT_MINUTES
        return val if val >= 0 else _STALE_LOCK_DEFAULT_MINUTES
    except ValueError:
        return _STALE_LOCK_DEFAULT_MINUTES


def _git_out(root: Path, *args: str) -> str | None:
    try:
        r = subprocess.run(
            ["git", "-C", str(root), *args],
            capture_output=True, text=True, timeout=5,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    return r.stdout.strip() if r.returncode == 0 and r.stdout.strip() else None


def _report_index_lock(root: Path, path: Path) -> bool:
    """Report an existing index.lock and skip writing; never modify it.

    Open-file absence is a snapshot: Git may close a lock while retaining
    ownership. Even an old unheld lock is never safe for automatic deletion.
    """
    rel = _git_out(root, "rev-parse", "--git-path", "index.lock")
    if rel is None:
        return False
    lock = Path(rel)
    if not lock.is_absolute():
        lock = root / lock
    try:
        st = lock.stat()
    except OSError:
        return False
    age_min = max(0, datetime.now(timezone.utc).timestamp() - st.st_mtime) / 60.0
    holder = _lock_holder(lock)
    stale = holder == "none" and age_min >= _stale_lock_minutes()
    if holder == "held":
        state = "busy git lock"
    elif holder == "unknown":
        state = "git lock (ownership unknown)"
    elif stale:
        state = "stale git lock"
    else:
        state = "busy or recent git lock"
    print(
        f"{'ERROR' if stale else 'WARN'}: memory auto-commit blocked by {state}: {lock} "
        f"(age {age_min:.1f} min, size {st.st_size} bytes, holder {holder}); "
        "left untouched; an unheld lock may still belong to live Git; "
        "inspect running writers before any manual recovery",
        file=sys.stderr,
    )
    if not stale:
        return True
    try:
        gd = _git_out(root, "rev-parse", "--git-dir")
        if gd:
            gdp = Path(gd)
            if not gdp.is_absolute():
                gdp = root / gdp
            entry = {
                "ts": iso_utc(), "event": "stale_index_lock", "lock": str(lock),
                "age_minutes": round(age_min, 1), "size": st.st_size,
                "holder": holder, "memory_file": str(path),
            }
            with open(gdp / "memory-autocommit.log", "a", encoding="utf-8") as fh:
                fh.write(json.dumps(entry) + "\n")
    except Exception:  # noqa: BLE001 — logging must never raise
        pass
    return True


def _autocommit_memory_file(
    path: Path, *, type_: str, name: str, workdir: Path | str | None = None,
) -> None:
    """Commit the just-written memory file in its own git repo.

    Fire-and-forget and fail-open: every failure (not a git repo, no git
    binary, nothing staged, commit error) WARNs to stderr and returns. Author
    and committer stay the repo's default git config — never an agent identity
    (build-loop authorship rule). No commit body trailer is added.

    Skipped entirely when ``BUILD_LOOP_MEMORY_AUTOCOMMIT`` is set to a falsey
    value, so batch callers can commit once at the end. Also skipped
    (silently — no warning) when the write landed in the throwaway-workdir
    memory sandbox rather than the canonical store: the sandbox lives under
    the outer workspace repo and is gitignored by design, so an autocommit
    attempt there would only ever fail. ``workdir`` (the write's TARGET
    workdir, distinct from the process cwd) is passed through to
    ``memory_scope`` so this classification matches the one ``write()``
    actually used, not whatever the process cwd happens to be.

    A wait timeout leaves detached Git running and reports its PID/outcome
    pending. A pending add skips commit for this invocation. Existing locks
    skip Git with busy/stale/unknown diagnostics and age. Old unheld locks
    (``BUILD_LOOP_MEMORY_STALE_LOCK_MINUTES``, default 1) are also recorded in
    ``<git-dir>/memory-autocommit.log``. Locks are never deleted.
    """
    if not _autocommit_enabled():
        return
    if memory_scope(workdir)["mode"] == "sandbox":
        return
    try:
        root = _git_toplevel(path)
        if root is None:
            print(
                f"WARN: memory auto-commit skipped (not a git repo): {path}",
                file=sys.stderr,
            )
            return
        if _report_index_lock(root, path):
            return
        _run_git(
            ["git", "-C", str(root), "add", "--", str(path)],
            timeout=_GIT_ADD_TIMEOUT,
        )
        msg = f"memory({type_}): {name}"
        _run_git(
            ["git", "-C", str(root), "commit", "-m", msg, "--", str(path)],
            timeout=_GIT_COMMIT_TIMEOUT,
        )
    except subprocess.TimeoutExpired:
        return  # _run_git reported the still-running PID; never retry it here.
    except subprocess.CalledProcessError as exc:
        # Another writer can acquire a lock after the preflight snapshot.
        if not _report_index_lock(root, path):
            print(f"WARN: memory auto-commit failed: {exc}; {exc.stderr or ''}", file=sys.stderr)
    except Exception as exc:  # noqa: BLE001 — fire-and-forget per protocol
        print(f"WARN: memory auto-commit failed: {exc}", file=sys.stderr)



# ---------------------------------------------------------------------------
# Path normalization + canonical filename derivation (P2 writer guard)
# ---------------------------------------------------------------------------


def _slugify(text: str) -> str:
    """Lowercase, collapse non-alphanumeric runs to ``-``, strip ends."""
    s = re.sub(r"[^A-Za-z0-9]+", "-", str(text).lower()).strip("-")
    return s or "untitled"


def canonical_filename(*, type_: str, name: str, date: str | None = None) -> str:
    """Return ``<YYYY-MM-DD>-<type>-<slug>.md`` (P2 contract).

    Centralised here so callers that omit ``--file`` get a stable, sortable
    filename without picking the lane themselves. The leading date keeps
    chronologically related entries clustered in directory listings; the type
    keeps mixed-lane folders (e.g. ``lessons/``) grouped by kind.
    """
    date_str = date or iso_utc().split("T", 1)[0]
    return f"{date_str}-{_slugify(type_)}-{_slugify(name)}.md"


def _normalize_file_rel(
    file_rel: str,
    *,
    scope: str,
    project: str | None,
    memory_dir: Path,
) -> tuple[str, Path]:
    """Strip lane prefixes and re-resolve memory_dir when the path implies a sublane.

    Single source of truth for the "lane is implicit" guard. Without this,
    ``--file projects/<slug>/issues/x.md --scope project --project <slug>``
    landed at ``<root>/projects/<slug>/lessons/projects/<slug>/issues/x.md``
    because ``memory_dir`` was already ``projects/<slug>/lessons`` and the
    caller's path was treated as lane-relative under it.

    Rules (idempotent — running twice yields the same result):
      * scope=project, project=<p>: strip a leading ``projects/<p>/`` segment;
        if the remainder starts with a known PROJECT_SUBLANE (``issues/``,
        ``decisions/``, ``architecture/`` ...), re-point ``memory_dir`` to
        ``project_root(p) / <sublane>`` and drop that segment from the path.
      * scope=top-level: strip a leading ``<lane>/`` segment when the lane is
        in TOP_LEVEL_LANES (callers writing into ``debugging/`` should land in
        ``<root>/debugging/`` even if memory_dir defaulted to ``lessons/``).
      * Absolute paths are rejected (security: never resolve outside the lane).
      * ``..`` is rejected for the same reason.

    Returns ``(normalized_file_rel, normalized_memory_dir)``.
    """
    if not file_rel:
        raise ValueError("file_rel is empty")
    p = Path(file_rel)
    if p.is_absolute():
        raise ValueError(f"--file must be lane-relative, not absolute: {file_rel!r}")
    if ".." in p.parts:
        raise ValueError(f"--file must not contain '..': {file_rel!r}")

    parts = list(p.parts)
    new_memory_dir = memory_dir

    # Strip lane/project prefixes in a loop so a doubly-prefixed path
    # (``issues/projects/<p>/issues/x.md``) reduces to its base filename in
    # one normalisation. The strip rules are idempotent at the leaf, so the
    # loop terminates as soon as nothing was stripped this pass.
    # Each pass tries: (1) projects/<p>/ -> strip, (2) <sublane>/ -> strip
    # and re-point memory_dir.
    if scope == "project" and project:
        from _paths import project_root  # type: ignore  # noqa: PLC0415
        while True:
            before = list(parts)
            if len(parts) >= 2 and parts[0] == "projects" and parts[1] == project:
                parts = parts[2:]
            if parts and parts[0] in PROJECT_SUBLANES:
                sublane = parts[0]
                new_memory_dir = project_root(project) / sublane
                parts = parts[1:]
            if parts == before:
                break
        if not parts:
            raise ValueError(
                f"--file {file_rel!r} resolved to empty filename after lane strip"
            )
    elif scope == "top-level":
        from _paths import memory_store_root, project_root  # type: ignore  # noqa: PLC0415
        while True:
            before = list(parts)
            # Strip recognized top-level lane prefixes.
            if parts and parts[0] in TOP_LEVEL_LANES:
                lane = parts[0]
                new_memory_dir = memory_store_root() / lane
                parts = parts[1:]
            # Also strip a leading ``projects/<slug>/`` segment (and its sublane)
            # when the caller passed a fully-qualified project path without scope=.
            # This makes the guard unconditional: a no-scope in-process call with
            # file_rel="projects/<p>/<sublane>/x.md" lands once, not double-nested.
            elif len(parts) >= 2 and parts[0] == "projects":
                detected_slug = parts[1]
                parts = parts[2:]
                if parts and parts[0] in PROJECT_SUBLANES:
                    sublane = parts[0]
                    new_memory_dir = project_root(detected_slug) / sublane
                    parts = parts[1:]
                else:
                    new_memory_dir = project_root(detected_slug) / "lessons"
            if parts == before:
                break
        if not parts:
            raise ValueError(
                f"--file {file_rel!r} resolved to empty filename after lane strip"
            )

    return str(Path(*parts)), new_memory_dir


# ---------------------------------------------------------------------------
# Duplicate + truncation guards (P3: 31 lesson files / ~15 distinct
# observations in beda06e0..b32e9f9 — the same lesson written once under
# ``projects/_unscoped`` and again under its real project, differing only in
# provenance frontmatter, plus several bodies cut off mid-sentence)
# ---------------------------------------------------------------------------


def _normalize_body_for_hash(body: str) -> str:
    """Strip a leading frontmatter block (defensive — ``body`` here is
    normally frontmatter-free already) and collapse whitespace runs, so a
    trailing blank line or stray space never masks a real duplicate or
    manufactures a false one."""
    if body.startswith("---\n"):
        _, body = _split_frontmatter(body)
    return re.sub(r"\s+", " ", body).strip()


def _body_hash(body: str) -> str:
    return hashlib.sha256(_normalize_body_for_hash(body).encode("utf-8")).hexdigest()


def _find_body_duplicate(dir_: Path, target_hash: str, *, exclude: Path | None) -> Path | None:
    """Return the first ``*.md`` file in ``dir_`` whose normalized body hash
    matches ``target_hash`` (skipping ``exclude`` and unparseable files)."""
    if not dir_.exists():
        return None
    for candidate in sorted(dir_.glob("*.md")):
        if candidate.name == "MEMORY.md":
            continue
        if exclude is not None and candidate.resolve() == exclude.resolve():
            continue
        try:
            text = candidate.read_text(encoding="utf-8")
        except OSError:
            continue
        _, existing_body = _split_frontmatter(text)
        if _body_hash(existing_body) == target_hash:
            return candidate
    return None


def _unscoped_sibling_dir(memory_dir: Path, project: str | None) -> Path | None:
    """Return the ``_unscoped`` lane dir mirroring ``memory_dir``'s sublane
    under ``project`` (e.g. ``lessons``), or None when ``project`` is unset,
    already ``_unscoped``, or ``memory_dir`` isn't a project-lane path."""
    if not project or project == "_unscoped":
        return None
    from _paths import project_root  # type: ignore  # noqa: PLC0415
    try:
        proj_root = project_root(project).resolve()
        rel = memory_dir.resolve().relative_to(proj_root)
    except (ValueError, OSError):
        return None
    return project_root("_unscoped") / rel


# Last-non-blank-line endings that mean the body closes cleanly.
_TERMINAL_CHARS = frozenset({".", "!", "?", ")", "`", "]"})
_LIST_ITEM_RE = re.compile(r"^\s*([-*+]|\d+[.)])\s+\S")
_TABLE_ROW_RE = re.compile(r"^\s*\|.*\|\s*$")
_CODE_FENCE_RE = re.compile(r"^\s*(```|~~~)")


def _is_body_truncated(body: str) -> bool:
    """True when the body reads as cut off mid-sentence.

    Heuristic: the last non-blank line must end in terminal punctuation
    (``. ! ? ) `` `` ]``) or look like a closing code fence, list item, or
    table row. Anything else — the body stops mid-word or mid-clause — is
    treated as truncated. An empty body is a separate concern, not this one.
    """
    lines = [ln for ln in body.splitlines() if ln.strip()]
    if not lines:
        return False
    # Closing Markdown emphasis or quotes after the punctuation ("... done._",
    # "**Why:** it failed.**") do not make a sentence unfinished.
    last = lines[-1].rstrip().rstrip("*_~\"'")
    if last and last[-1] in _TERMINAL_CHARS:
        return False
    if _CODE_FENCE_RE.match(last) or _LIST_ITEM_RE.match(last) or _TABLE_ROW_RE.match(last):
        return False
    return True


# ---------------------------------------------------------------------------
# Core API
# ---------------------------------------------------------------------------


def write(
    memory_dir: Path,
    file_rel: str,
    body: str,
    *,
    name: str,
    description: str,
    type_: str,
    run_id: str,
    workdir: str,
    host: str,
    extra_frontmatter: dict | None = None,
    scope: str | None = None,
    project: str | None = None,
    allow_truncated: bool = False,
) -> dict:
    """Create or update a memory file with provenance frontmatter.

    On update, preserves `created_at`, `applied_in_repos`, and any non-
    provenance frontmatter keys. Refreshes `last_updated_at`.

    Before writing a NEW file (``path`` doesn't already exist), two guards
    run:

      * **Duplicate guard** — if a file in the target lane already carries
        the same normalized body, the write is skipped (no new file). If the
        match instead lives in the project's ``_unscoped`` sibling lane, that
        file is moved to the target path and the write proceeds as an update
        of the moved file (preserving its `created_at`).
      * **Truncation guard** — a body whose last non-blank line doesn't end
        in terminal punctuation / a closing marker is rejected with
        `ValueError` unless `allow_truncated=True`.

    Returns the final frontmatter as a dict.
    """
    if host not in VALID_HOSTS:
        raise ValueError(f"host must be one of {sorted(VALID_HOSTS)}; got {host!r}")
    if type_ not in VALID_TYPES:
        raise ValueError(f"type must be one of {sorted(VALID_TYPES)}; got {type_!r}")
    if not allow_truncated and _is_body_truncated(body):
        raise ValueError(
            "body appears truncated: last non-blank line has no terminal "
            "punctuation (. ! ? ) ` ]) and doesn't close a code fence, list "
            "item, or table row. Pass allow_truncated=True (CLI: "
            "--allow-truncated) to write it anyway."
        )

    # P2 guard: unconditionally normalise the path so a lane-prefixed
    # --file argument never double-nests under memory_dir regardless of
    # whether the caller passed scope=.  When scope is None we default to
    # "top-level" strip semantics (strips recognized TOP_LEVEL_LANES prefixes
    # only; project-lane stripping requires an explicit scope + project pair).
    _eff_scope = scope if scope is not None else "top-level"
    file_rel, memory_dir = _normalize_file_rel(
        file_rel, scope=_eff_scope, project=project, memory_dir=memory_dir,
    )

    path = memory_dir / file_rel
    workdir_abs = str(Path(workdir).resolve())

    existed_before = path.exists()

    # Duplicate guard — only relevant for a brand-new file. Updating the file
    # at `path` itself is a normal revision, not a duplicate.
    if not existed_before:
        new_hash = _body_hash(body)
        same_lane_dup = _find_body_duplicate(memory_dir, new_hash, exclude=path)
        if same_lane_dup is not None:
            print(
                f"DUPLICATE SKIPPED: body already present at {same_lane_dup}; "
                f"not creating {path}",
                file=sys.stderr,
            )
            dup_fm, _ = _split_frontmatter(same_lane_dup.read_text(encoding="utf-8"))
            return dup_fm

        unscoped_dir = _unscoped_sibling_dir(memory_dir, project)
        if unscoped_dir is not None and unscoped_dir.resolve() != memory_dir.resolve():
            unscoped_dup = _find_body_duplicate(unscoped_dir, new_hash, exclude=None)
            if unscoped_dup is not None:
                path.parent.mkdir(parents=True, exist_ok=True)
                unscoped_dup.rename(path)
                print(
                    f"PROMOTED: moved duplicate {unscoped_dup} -> {path} "
                    f"(was in _unscoped, now scoped to project)",
                    file=sys.stderr,
                )
                existed_before = True  # fall through: update the moved file

    existing_fm: dict[str, Any] = {}
    if existed_before:
        existing_fm, _ = _split_frontmatter(path.read_text(encoding="utf-8"))

    # Merge: existing values win for created_at + applied_in_repos +
    # cross_repo_validated (state owned by repos that applied the memory,
    # NOT by the writer). Everything else is refreshed.
    now = iso_utc()
    fm: dict[str, Any] = {
        "name": name,
        "description": description,
        "type": type_,
        "source_repo": _detect_git_remote(Path(workdir_abs)),
        "source_workdir": workdir_abs,
        "source_run_id": run_id,
        "source_host": host,
        "as_of_commit": _detect_git_head(Path(workdir_abs)),  # repo HEAD at write time
        "cross_repo_validated": existing_fm.get("cross_repo_validated", False),
        "applied_in_repos": list(existing_fm.get("applied_in_repos", []) or []),
        "created_at": existing_fm.get("created_at", now),
        "last_updated_at": now,
    }
    if "memory_kind" in existing_fm:
        fm["memory_kind"] = existing_fm["memory_kind"]
    if extra_frontmatter:
        # Copy the caller's dict before mutating — otherwise our .pop() drains the
        # caller's dict as a side effect, which surprised a code reviewer 2026-05-11.
        extra = dict(extra_frontmatter)
        for k in REQUIRED_PROVENANCE_FIELDS | {"name", "description", "type"}:
            extra.pop(k, None)
        fm.update(extra)

    if "memory_kind" in fm and fm["memory_kind"] not in MEMORY_KINDS:
        raise ValueError("invalid memory_kind")
    content = _emit_frontmatter(fm) + "\n" + body.lstrip("\n")
    _atomic_write_text(path, content)

    # Append to memory index for sibling discovery.
    # Use path.exists() rather than existing_fm truthiness — a file that existed
    # but had unparseable/empty frontmatter would otherwise log as a fresh "write"
    # even though it's being overwritten. The on-disk state is the ground truth;
    # this branch checks file presence BEFORE the atomic write above so the
    # post-write state doesn't confuse the comparison.
    # NOTE: by this point _atomic_write_text has already replaced the file, so we
    # must use the pre-write existence signal — captured as `existed_before` below.
    action = "update" if existed_before else "write"
    try:
        mi.append_row(
            memory_dir,
            run_id=run_id,
            action=action,
            file_rel=file_rel,
            source_repo=fm["source_repo"],
            source_workdir=workdir_abs,
            source_host=host,
        )
    except Exception as exc:  # never block the write on index failure
        print(f"WARN: memory_index append failed: {exc}", file=sys.stderr)

    # Global store audit/freshness ledger. Fire-and-forget: the memory file is
    # canonical, and ledger repair is possible from on-disk files.
    try:
        memory_root = mul.infer_memory_root_for_path(path, fallback=memory_dir)
        mul.append_update(
            memory_root=memory_root,
            action=action,
            path=path,
            writer="memory_writer.py",
            run_id=run_id,
            source_repo=fm.get("source_repo"),
            source_workdir=workdir_abs,
            source_commit=fm.get("as_of_commit"),
            source_host=host,
            memory_id=name,
            summary=description,
        )
    except Exception as exc:  # noqa: BLE001
        print(f"WARN: memory_update_ledger append failed: {exc}", file=sys.stderr)

    # M5 + Step 8: emit memory-write telemetry to TELEMETRY.jsonl (separate file
    # from INDEX.jsonl; preserves M5 discovery schema untouched). Fire-and-forget.
    try:
        try:
            from scripts import memory_telemetry as _mt  # type: ignore  # noqa: PLC0415
        except ImportError:
            import memory_telemetry as _mt  # type: ignore  # noqa: PLC0415
        _why = (extra_frontmatter or {}).get("why_durable") or description or "(unspecified)"
        _mt.emit_write(
            phase=str((extra_frontmatter or {}).get("phase", "unknown")),
            writer=host,
            memory_id=str(memory_dir / file_rel),
            why_durable=_why,
            action=action,
            telemetry_path=_telemetry_path_for_write(memory_dir),
        )
    except Exception as exc:  # noqa: BLE001 — fire-and-forget per protocol
        print(f"WARN: memory_telemetry emit_write failed: {exc}", file=sys.stderr)

    # Auto-commit the just-written file in its memory repo so memories are
    # never left uncommitted. Fire-and-forget, fail-open, human-authored.
    _autocommit_memory_file(path, type_=type_, name=name, workdir=workdir_abs)

    return fm


def patch_frontmatter(
    path: Path | str,
    fm_delta: dict,
    *,
    body_append: str | None = None,
    new_body: str | None = None,
    run_id: str | None = None,
    workdir: str | None = None,
) -> dict:
    """Surgically patch frontmatter key/value pairs in an existing memory file.

    Reads the file, applies ``fm_delta`` (adds or overwrites keys), then
    writes atomically — identical provenance path (atomic tmp→os.replace +
    ledger append) as ``write()``. Idempotent: applying the same delta twice
    yields the same file.

    Body handling (mutually exclusive; both None means body is unchanged):
      ``body_append``  — appended to the existing body (for footer additions).
      ``new_body``     — replaces the body entirely (for surgical block edits
                         such as the backlinks ``## Related`` union rewrite).

    ``run_id`` and ``workdir`` are optional provenance overrides; when absent
    the existing frontmatter values are preserved as-is (no source_run_id or
    source_workdir refresh). This keeps surgical patches from clearing the
    original provenance trail.

    Returns the final frontmatter dict.
    """
    if body_append is not None and new_body is not None:
        raise ValueError("body_append and new_body are mutually exclusive")

    p = Path(path)
    if not p.exists():
        raise FileNotFoundError(f"memory file not found: {p}")
    text = p.read_text(encoding="utf-8")
    fm, body = _split_frontmatter(text)
    original_fm = dict(fm)
    original_body = body

    # Apply delta — caller's values win for every key in fm_delta.
    for k, v in fm_delta.items():
        fm[k] = v

    # Body handling.
    if new_body is not None:
        body = new_body
    elif body_append is not None:
        body = body.rstrip("\n") + "\n" + body_append.lstrip("\n")

    if fm == original_fm and body == original_body and "last_updated_at" in original_fm:
        return original_fm

    # Refresh last_updated_at only for an effective write.
    fm["last_updated_at"] = iso_utc()

    content = _emit_frontmatter(fm) + "\n" + body.lstrip("\n")
    _atomic_write_text(p, content)

    # Provenance ledger — fire-and-forget, never blocks the write.
    effective_run_id = run_id or str(fm.get("source_run_id") or "patch")
    effective_workdir = workdir or str(fm.get("source_workdir") or str(p.parent))
    try:
        memory_root = mul.infer_memory_root_for_path(p, fallback=p.parent)
        mul.append_update(
            memory_root=memory_root,
            action="update",
            path=p,
            writer="memory_writer.patch_frontmatter",
            run_id=effective_run_id,
            source_repo=fm.get("source_repo"),
            source_workdir=effective_workdir,
            source_commit=fm.get("as_of_commit"),
            source_host=str(fm.get("source_host") or "claude_code"),
            memory_id=str(fm.get("name") or p.stem),
            summary=f"Patched frontmatter keys: {sorted(fm_delta.keys())}",
        )
    except Exception as exc:  # noqa: BLE001
        print(f"WARN: memory_update_ledger append failed: {exc}", file=sys.stderr)

    return fm


def mark_applied(
    memory_dir: Path,
    file_rel: str,
    applying_repo: str,
    applying_workdir: str,
    applying_run_id: str,
) -> dict:
    """Record that `applying_repo` successfully used the memory at `file_rel`.

    Appends to `applied_in_repos[]` (dedup) and flips `cross_repo_validated`
    to True once at least one repo OTHER than `source_repo` has applied it.

    Returns the updated frontmatter.

    Raises FileNotFoundError if the memory file doesn't exist.
    """
    path = memory_dir / file_rel
    if not path.exists():
        raise FileNotFoundError(f"memory file not found: {path}")
    text = path.read_text(encoding="utf-8")
    fm, body = _split_frontmatter(text)
    applying_workdir_abs = str(Path(applying_workdir).resolve())

    applied = list(fm.get("applied_in_repos", []) or [])
    # Each entry is `{repo, workdir, run_id, applied_at}`. Dedup by (repo, workdir).
    seen = {(e.get("repo"), e.get("workdir")) for e in applied if isinstance(e, dict)}
    key = (applying_repo, applying_workdir_abs)
    if key not in seen:
        applied.append({
            "repo": applying_repo,
            "workdir": applying_workdir_abs,
            "run_id": applying_run_id,
            "applied_at": iso_utc(),
        })
    fm["applied_in_repos"] = applied
    # Cross-repo validation: True if any applying repo differs from source.
    source_repo = fm.get("source_repo")
    source_workdir = fm.get("source_workdir")
    cross_validated = any(
        (e.get("repo") and e.get("repo") != source_repo)
        or (e.get("workdir") and e.get("workdir") != source_workdir)
        for e in applied
        if isinstance(e, dict)
    )
    fm["cross_repo_validated"] = cross_validated
    fm["last_updated_at"] = iso_utc()

    _atomic_write_text(path, _emit_frontmatter(fm) + "\n" + body.lstrip("\n"))
    try:
        memory_root = mul.infer_memory_root_for_path(path, fallback=memory_dir)
        mul.append_update(
            memory_root=memory_root,
            action="mark-applied",
            path=path,
            writer="memory_writer.py",
            run_id=applying_run_id,
            source_repo=applying_repo,
            source_workdir=applying_workdir_abs,
            memory_id=str(fm.get("name") or Path(file_rel).stem),
            summary=f"Marked {file_rel} as applied",
            metadata={"cross_repo_validated": cross_validated},
        )
    except Exception as exc:  # noqa: BLE001
        print(f"WARN: memory_update_ledger append failed: {exc}", file=sys.stderr)
    return fm


def migrate(
    memory_dir: Path,
    *,
    run_id: str,
    workdir: str,
    host: str,
    dry_run: bool = False,
) -> dict:
    """Idempotent backfill: add provenance frontmatter to every memory file
    in `memory_dir` that doesn't already have all the required fields.

    Files that already have all REQUIRED_PROVENANCE_FIELDS are skipped.
    `name`, `description`, `type` are taken from existing frontmatter if
    present; otherwise inferred from filename (`name` from filename stem,
    `description` empty, `type` from filename prefix or 'pattern').

    Returns a summary dict: {migrated: [paths], skipped: [paths], errors: [...]}.
    """
    if not memory_dir.exists():
        return {"migrated": [], "skipped": [], "errors": [], "scanned": 0}
    workdir_abs = str(Path(workdir).resolve())
    now = iso_utc()
    summary: dict[str, list] = {"migrated": [], "skipped": [], "errors": []}
    scanned = 0

    for path in memory_dir.glob("*.md"):
        scanned += 1
        if path.name == "MEMORY.md":
            summary["skipped"].append(str(path))  # index file
            continue
        if path.name == "INDEX.jsonl":
            summary["skipped"].append(str(path))
            continue
        try:
            text = path.read_text(encoding="utf-8")
        except OSError as exc:
            summary["errors"].append({"file": str(path), "error": str(exc)})
            continue
        fm, body = _split_frontmatter(text)
        if REQUIRED_PROVENANCE_FIELDS.issubset(fm.keys()):
            summary["skipped"].append(str(path))
            continue

        # Backfill — infer missing scalars defensively.
        stem = path.stem
        inferred_name = fm.get("name") or stem
        inferred_desc = fm.get("description") or ""
        inferred_type = fm.get("type")
        if not inferred_type:
            # Filename prefix heuristic.
            prefix = stem.split("_", 1)[0]
            inferred_type = prefix if prefix in VALID_TYPES else "pattern"

        new_fm: dict[str, Any] = {
            "name": inferred_name,
            "description": inferred_desc,
            "type": inferred_type,
            "source_repo": _detect_git_remote(Path(workdir_abs)),
            "source_workdir": workdir_abs,
            "source_run_id": run_id,
            "source_host": host,
            "cross_repo_validated": fm.get("cross_repo_validated", False),
            "applied_in_repos": list(fm.get("applied_in_repos", []) or []),
            "created_at": fm.get("created_at", now),
            "last_updated_at": now,
            "migration_note": "backfilled by memory_writer.py migrate",
        }
        # Preserve any non-provenance, non-required keys from the original.
        preserved_keys = set(fm.keys()) - set(new_fm.keys())
        for k in preserved_keys:
            new_fm[k] = fm[k]

        content = _emit_frontmatter(new_fm) + "\n" + body.lstrip("\n")
        if not dry_run:
            try:
                _atomic_write_text(path, content)
                try:
                    memory_root = mul.infer_memory_root_for_path(path, fallback=memory_dir)
                    mul.append_update(
                        memory_root=memory_root,
                        action="migrate",
                        path=path,
                        writer="memory_writer.py",
                        run_id=run_id,
                        source_repo=new_fm.get("source_repo"),
                        source_workdir=workdir_abs,
                        source_host=host,
                        memory_id=str(new_fm.get("name") or path.stem),
                        summary="Backfilled memory provenance frontmatter",
                    )
                except Exception as exc:  # noqa: BLE001
                    print(f"WARN: memory_update_ledger append failed: {exc}", file=sys.stderr)
            except OSError as exc:
                summary["errors"].append({"file": str(path), "error": str(exc)})
                continue
        summary["migrated"].append(str(path))

    summary["scanned"] = scanned
    return summary


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def _maybe_queue_lesson_on_busy(args: argparse.Namespace, body: str, file_rel: str) -> dict | None:
    """FIX-2: when the canonical store is peer-held, QUEUE the lesson into the
    consumer repo's ``.build-loop/pending-promotions/`` instead of silently
    skipping. Returns the enqueue envelope when queued, else None (write proceeds).

    Guarded by ``--on-busy queue`` (default). A ``--memory-dir`` override to a
    caller-chosen path is respected verbatim (advanced/test path) — the busy
    signal is checked against the canonical ``memory_store_root`` only.
    """
    if getattr(args, "on_busy", "queue") != "queue":
        return None
    # f4: an explicit --memory-dir override targets a caller-chosen path, NOT the
    # canonical store, so it is written verbatim (never hijacked into the queue).
    if getattr(args, "memory_dir", None):
        return None
    import promotion_queue  # noqa: PLC0415
    from _paths import memory_store_root  # noqa: PLC0415
    if not promotion_queue.store_busy(memory_store_root()):
        return None
    workdir = getattr(args, "workdir", None) or "."
    return promotion_queue.enqueue(
        workdir,
        kind="lesson",
        payload={
            "name": args.name,
            "description": args.description,
            "type": args.type,
            "memory_kind": getattr(args, "memory_kind", None),
            "body": body,
            "file": file_rel,
            "scope": args.scope,
            "project": _cli_resolved_project(args),
            "host": args.host,
        },
        reason="store peer-held — lesson queued for next closeout drain",
        run_id=getattr(args, "run_id", None),
    )


def _cli_write(args: argparse.Namespace) -> int:
    # Classify by the TARGET workdir (``--workdir``), not the process cwd —
    # entrypoints (hooks, other scripts) commonly run with cwd elsewhere.
    set_memory_workdir(args.workdir)
    body = args.body
    if args.body_file:
        body = Path(args.body_file).read_text(encoding="utf-8")
    if body is None:
        # Fall back to stdin
        body = sys.stdin.read()
    # P2: --file is optional; auto-derive ``<date>-<type>-<slug>.md`` when missing.
    file_rel = args.file or canonical_filename(type_=args.type, name=args.name)
    queued = _maybe_queue_lesson_on_busy(args, body, file_rel)
    if queued is not None:
        if args.json:
            json.dump(queued, sys.stdout, sort_keys=True, default=str)
            sys.stdout.write("\n")
        return 0
    try:
        fm = write(
            _cli_memory_dir(args),
            file_rel=file_rel,
            body=body,
            name=args.name,
            description=args.description,
            type_=args.type,
            extra_frontmatter={"memory_kind": args.memory_kind} if getattr(args, "memory_kind", None) else None,
            run_id=args.run_id,
            workdir=args.workdir,
            host=args.host,
            scope=args.scope,
            project=_cli_resolved_project(args),
            allow_truncated=args.allow_truncated,
        )
    except ValueError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    if args.json:
        json.dump(fm, sys.stdout, sort_keys=True, default=str)
        sys.stdout.write("\n")
    return 0


def _cli_mark_applied(args: argparse.Namespace) -> int:
    # Classify by the applying repo's workdir, not the process cwd.
    set_memory_workdir(args.applying_workdir)
    try:
        fm = mark_applied(
            _cli_memory_dir(args),
            file_rel=args.file,
            applying_repo=args.applying_repo,
            applying_workdir=args.applying_workdir,
            applying_run_id=args.applying_run_id,
        )
    except FileNotFoundError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    if args.json:
        json.dump(fm, sys.stdout, sort_keys=True, default=str)
        sys.stdout.write("\n")
    return 0


def _cli_migrate(args: argparse.Namespace) -> int:
    # Classify by the TARGET workdir, not the process cwd.
    set_memory_workdir(args.workdir)
    summary = migrate(
        _cli_memory_dir(args),
        run_id=args.run_id,
        workdir=args.workdir,
        host=args.host,
        dry_run=args.dry_run,
    )
    if args.json:
        json.dump(summary, sys.stdout, sort_keys=True)
        sys.stdout.write("\n")
    else:
        print(f"scanned: {summary['scanned']}")
        print(f"migrated: {len(summary['migrated'])}")
        print(f"skipped: {len(summary['skipped'])}")
        print(f"errors: {len(summary['errors'])}")
        if args.dry_run:
            print("(dry-run; no files modified)")
    return 1 if summary["errors"] else 0


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument(
        "--memory-dir",
        default=None,
        help="Override default canonical memory dir (testing/advanced).",
    )
    p.add_argument(
        "--scope",
        choices=("top-level", "project"),
        default="top-level",
        help="Default write lane when --memory-dir is omitted.",
    )
    p.add_argument(
        "--project",
        default=None,
        help="Project tag for --scope project. Defaults to resolver on --workdir.",
    )
    sub = p.add_subparsers(dest="cmd", required=True)

    w = sub.add_parser("write", help="Create or update a memory file")
    w.add_argument("--file", default=None, help="Relative path inside memory-dir (optional; auto-derived from --type+--name when omitted)")
    w.add_argument("--name", required=True)
    w.add_argument("--description", required=True)
    w.add_argument("--memory-kind", choices=MEMORY_KINDS, help="Purpose of this lesson in prework recall")
    w.add_argument("--type", required=True, choices=sorted(VALID_TYPES))
    w.add_argument("--run-id", required=True)
    w.add_argument("--workdir", required=True)
    w.add_argument("--host", required=True, choices=sorted(VALID_HOSTS))
    bodygrp = w.add_mutually_exclusive_group()
    bodygrp.add_argument("--body", default=None, help="Inline body")
    bodygrp.add_argument("--body-file", default=None, help="Read body from this file")
    w.add_argument("--on-busy", choices=("queue", "skip"), default="queue",
                   help="Peer-held store behavior: queue (default) or skip.")
    w.add_argument("--allow-truncated", action="store_true",
                   help="Skip the truncated-body guard (last line lacks a terminal marker).")
    w.add_argument("--json", action="store_true")

    a = sub.add_parser("mark-applied", help="Record cross-repo application")
    a.add_argument("--file", required=True)
    a.add_argument("--applying-repo", required=True, help="Git remote of the applying repo, or 'null'")
    a.add_argument("--applying-workdir", required=True)
    a.add_argument("--applying-run-id", required=True)
    a.add_argument("--json", action="store_true")

    m = sub.add_parser("migrate", help="Backfill provenance frontmatter")
    m.add_argument("--run-id", required=True)
    m.add_argument("--workdir", required=True)
    m.add_argument("--host", required=True, choices=sorted(VALID_HOSTS))
    m.add_argument("--dry-run", action="store_true")
    m.add_argument("--json", action="store_true")

    return p.parse_args(argv)


def _cli_resolved_project(args: argparse.Namespace) -> str | None:
    """Resolve the project tag the same way _cli_memory_dir does.

    Kept in lockstep so the scope/project passed to write() (for path
    normalization) matches the lane _cli_memory_dir resolves. When
    --scope is top-level, returns None — the writer guard ignores it.
    """
    if args.scope != "project":
        return None
    workdir = (
        getattr(args, "workdir", None)
        or getattr(args, "applying_workdir", None)
        or "."
    )
    if args.project:
        return args.project
    from project_resolver import resolve_project  # type: ignore  # noqa: PLC0415
    return resolve_project(Path(workdir))


def _cli_memory_dir(args: argparse.Namespace) -> Path:
    if args.memory_dir:
        return Path(args.memory_dir)
    if args.scope == "project":
        from project_resolver import resolve_project  # type: ignore  # noqa: PLC0415

        workdir = getattr(args, "workdir", None) or getattr(args, "applying_workdir", None) or "."
        project = args.project or resolve_project(Path(workdir))
        return project_lessons_dir(project)
    return default_memory_dir()


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    dispatch = {
        "write": _cli_write,
        "mark-applied": _cli_mark_applied,
        "migrate": _cli_migrate,
    }
    return dispatch[args.cmd](args)


if __name__ == "__main__":
    raise SystemExit(main())
