#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2025-2026 Tyrone Ross, Jr <46267523+tyroneross@users.noreply.github.com>
# SPDX-License-Identifier: Apache-2.0
"""End-of-session sweep for tier-3 (inferred / assumed) decisions.

Runs from a Claude Code Stop hook. Reads the session transcript JSONL,
asks a local Ollama model (`qwen3:8b-q4_K_M` by default) to extract
implicit decisions using design-ref §12 Prompt C (batch consolidation),
    and writes results into the canonical build-loop-memory project decisions lane:

  - `confidence: explicit`  → trusted (`projects/<project>/decisions/`) via write_decision.py
  - `confidence: confirmed` → trusted via write_decision.py
  - `confidence: inferred`  → quarantine (`projects/<project>/decisions/_review/`) for user promotion
  - `confidence: assumed`   → quarantine (`projects/<project>/decisions/_review/`)

Dedup against existing `semantic_facts` is best-effort and uses the same
embedding pipeline as write_decision.py. Threshold ≥0.85 → IGNORE; <0.85 → INSERT.

Hook contract — never fail the session:
  - Any error logs and exits 0
  - Wall-clock budget (`SCRIPT_WALL_CLOCK_BUDGET_S`, default 25s, env override
    `SCAN_BUDGET_S`) is checked before the LLM call and between writes; on
    overrun after inference, remaining candidates are downgraded to the cheap
    local review queue so completed model work is not discarded
  - A non-blocking `fcntl.flock` on `/tmp/build-loop-scan.lock` (or the
    `--lock-file` override) prevents concurrent sessions from contending;
    a held lock causes immediate clean exit 0
  - `.build-loop/.no-capture` (per-session opt-out) causes immediate clean exit 0
  - Output is written to the log file (`--log-file`, default
    `$XDG_STATE_HOME/build-loop/scan.log` or `~/.local/state/build-loop/scan.log`)
    AND to stderr; the Stop hook redirects stderr to /dev/null so terminal
    stays clean. Log file is auto-rotated when it exceeds 10 MB (kept tail = 1 MB).

Usage:
  scan_transcript_for_decisions.py --transcript <path>
  scan_transcript_for_decisions.py --transcript <path> --mock-llm-output <json-file>
  scan_transcript_for_decisions.py --transcript <path> --log-file <path>
  scan_transcript_for_decisions.py --transcript $CLAUDE_TRANSCRIPT_PATH

Exit codes: always 0 unless --strict is passed (CI testing).
"""
from __future__ import annotations

import argparse
import fcntl
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

# Lazy imports from write_decision so test fixtures share the same primitives.
# Note: write_decision.log is intentionally NOT imported — we define a
# module-local log() below that tees to a log file as well as stderr.
import transcript_capture  # type: ignore  # noqa: E402
from embed_backend import embed as _embed  # type: ignore  # noqa: E402
from write_decision import (  # type: ignore  # noqa: E402
    LockedFile,
    atomic_write_bytes,
    emit_frontmatter,
    next_id,
    parse_frontmatter,
    render_madr,
    slugify,
)

DEFAULT_LLM_MODEL = "qwen3:8b-q4_K_M"
DEFAULT_EMBED_MODEL = "mxbai-embed-large"
DEFAULT_LLM_TIMEOUT_S = 120
DEDUP_THRESHOLD = 0.85
WRITE_DECISION_SCRIPT = HERE / "write_decision" / "__main__.py"

# Wall-clock budget contract: the script self-imposes a tighter budget
# than the Claude Code hook timeout (60s). Default 25s leaves plenty of
# headroom even on a cold qwen3:8b call. Override via env `SCAN_BUDGET_S`.
# When inference consumes the budget, remaining candidates are persisted to
# the local review queue without DB or embedding work. Individual writes are
# atomic (write_decision.py uses fcntl + os.replace).
SCRIPT_WALL_CLOCK_BUDGET_S = 25

# Default lock file. Overrideable via --lock-file. Lives in /tmp because
# multiple Claude Code sessions across different repos all converge on
# this single mutex (the rate limit we want is "one scan running at a time
# on this machine", not "one per repo").
DEFAULT_LOCK_FILE = "/tmp/build-loop-scan.lock"

# Env override for the lock path. The machine-wide default is deliberate for real
# sessions, but it makes anything that invokes the REAL hook command
# non-hermetic: a test cannot pass `--lock-file` without ceasing to test the
# command that actually ships. scripts/test_stop_hook_integration.py already
# isolates the memory store via AGENT_MEMORY_ROOT for the same reason; the lock
# is the other piece of global state that invocation touches.
#
# Measured 2026-08-20: test_hook_command_runs_end_to_end_with_live_qwen timed out
# at 180s with 0 decisions while another scan held the lock, and passed in 6.72s
# with the lock free. Same commit, same models — the only variable was contention.
LOCK_FILE_ENV = "BUILD_LOOP_SCAN_LOCK"


def default_lock_file() -> str:
    """Lock path: ``BUILD_LOOP_SCAN_LOCK`` if set and non-empty, else the
    machine-wide default. An explicit ``--lock-file`` still wins over both."""
    return os.environ.get(LOCK_FILE_ENV) or DEFAULT_LOCK_FILE

# Log rotation policy.
LOG_ROTATE_TRIGGER_BYTES = 10 * 1024 * 1024  # 10 MB
LOG_ROTATE_KEEP_BYTES = 1 * 1024 * 1024  # 1 MB tail


# ---------- log file (tee to stderr + optional log file) ----------


# Module-level state set by main() before any other code runs.
_LOG_FILE_PATH: Path | None = None
_LOG_ROTATED_THIS_RUN = False


def _default_log_file() -> Path:
    """XDG state dir for the scan log."""
    base = os.environ.get("XDG_STATE_HOME")
    if base:
        return Path(base) / "build-loop" / "scan.log"
    return Path.home() / ".local" / "state" / "build-loop" / "scan.log"


def _maybe_rotate_log(path: Path) -> None:
    """Rotate the log file if it exceeds LOG_ROTATE_TRIGGER_BYTES.

    Cheap policy: read the last LOG_ROTATE_KEEP_BYTES of the file and
    rewrite. Done once per process (the `_LOG_ROTATED_THIS_RUN` guard) to
    avoid stat()-on-every-log.
    """
    global _LOG_ROTATED_THIS_RUN
    if _LOG_ROTATED_THIS_RUN:
        return
    _LOG_ROTATED_THIS_RUN = True
    try:
        size = path.stat().st_size
    except FileNotFoundError:
        return
    except OSError:
        return
    if size <= LOG_ROTATE_TRIGGER_BYTES:
        return
    try:
        with path.open("rb") as f:
            f.seek(-LOG_ROTATE_KEEP_BYTES, os.SEEK_END)
            tail = f.read()
        # Snap to next newline so we don't start mid-line.
        nl = tail.find(b"\n")
        if nl != -1:
            tail = tail[nl + 1 :]
        marker = (
            f"{datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')} "
            f"[scan] log rotated (was {size} bytes, kept last ~{LOG_ROTATE_KEEP_BYTES})\n"
        ).encode("utf-8")
        atomic_write_bytes(path, marker + tail)
    except OSError:
        # Rotation is best-effort; never block the hook on it.
        return


def log(msg: str) -> None:
    """Tee log message to stderr and (when configured) the log file.

    Format: `2026-05-04T20:35:00Z [scan] message`. Always terminates with \\n.
    The Stop hook redirects stderr to /dev/null, so the durable record is
    the log file. Stdout is never written to (keeps `>/dev/null 2>&1`
    redirection clean and parseable for callers).
    """
    ts = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    line = f"{ts} [scan] {msg}\n"
    # stderr (terminal-visible only when caller does not redirect)
    sys.stderr.write(line)
    # log file (durable; debugging path)
    if _LOG_FILE_PATH is not None:
        try:
            _LOG_FILE_PATH.parent.mkdir(parents=True, exist_ok=True)
            _maybe_rotate_log(_LOG_FILE_PATH)
            with _LOG_FILE_PATH.open("a", encoding="utf-8") as f:
                f.write(line)
        except OSError:
            # Logging must never crash the hook.
            pass


# ---------- wall-clock budget ----------


_START_TIME: float = 0.0
_BUDGET_S: int = SCRIPT_WALL_CLOCK_BUDGET_S


def budget_exceeded() -> bool:
    """Return True if elapsed wall-clock since main() start exceeds the budget."""
    if _BUDGET_S <= 0:
        # Zero / negative budget treated as "exceeded immediately" so the
        # caller bails before doing any work. Useful for tests.
        return True
    return (time.monotonic() - _START_TIME) > _BUDGET_S


# ---------- single-flight lock ----------


def acquire_lock(lock_path: Path) -> int | None:
    """Try to acquire a non-blocking exclusive flock on `lock_path`.

    Returns the open file descriptor on success (caller is responsible
    for keeping it open for the lifetime of the process — the lock is
    released automatically when the fd is closed or the process exits).
    Returns None if another process holds the lock — caller should log
    and exit 0.

    Cross-platform: uses Python's `fcntl.flock`, available on macOS and
    Linux. Works regardless of whether `flock(1)` is installed.
    """
    try:
        lock_path.parent.mkdir(parents=True, exist_ok=True)
    except OSError as e:
        log(f"scan: lock path parent unavailable ({e}); proceeding without lock")
        return -1  # sentinel: no lock acquired but proceed
    try:
        fd = os.open(str(lock_path), os.O_RDWR | os.O_CREAT, 0o644)
    except OSError as e:
        log(f"scan: lock file open failed ({e}); proceeding without lock")
        return -1
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        os.close(fd)
        return None
    except OSError as e:
        log(f"scan: lock acquire failed ({e}); proceeding without lock")
        os.close(fd)
        return -1
    return fd


# ---------- transcript reading ----------


def read_transcript(path: Path, max_chars: int = 60_000) -> str:
    """Read JSONL transcript and produce a compact text rendering for the LLM.

    Robust to malformed lines (skips them). Truncates from the head if
    the rendered text exceeds `max_chars` so we always send recent turns.
    """
    if not path.exists():
        log(f"scan: transcript not found at {path}; skipping")
        return ""
    parts: list[str] = []
    for raw in path.read_text(encoding="utf-8", errors="replace").splitlines():
        raw = raw.strip()
        if not raw:
            continue
        try:
            obj = json.loads(raw)
        except json.JSONDecodeError:
            continue
        rendered = _render_turn(obj)
        if rendered:
            parts.append(rendered)
    text = "\n".join(parts)
    if len(text) > max_chars:
        text = text[-max_chars:]
        # Snap to the next newline so we don't start mid-line.
        nl = text.find("\n")
        if nl != -1:
            text = text[nl + 1 :]
    return text


def _render_ask_user_question(inp: Any) -> str:
    """Render an AskUserQuestion tool_use input as the steering question text.

    Shape: {"questions": [{"question": str, "header": str, "options": [...]}]}.
    Returns a compact 'STEERING QUESTION: <q> [opts: a | b]' line per question so
    the LLM scanner sees the choice that was put to the user (paired with the
    user's STEERING ANSWER from the matching tool_result).
    """
    if not isinstance(inp, dict):
        return ""
    out: list[str] = []
    for q in inp.get("questions", []) or []:
        if not isinstance(q, dict):
            continue
        question = str(q.get("question", "")).strip()
        opts = [str(o.get("label", "")).strip() for o in (q.get("options") or []) if isinstance(o, dict)]
        opt_str = f" [opts: {' | '.join(o for o in opts if o)}]" if opts else ""
        if question:
            out.append(f"STEERING QUESTION: {question}{opt_str}")
    return "\n".join(out)


def _render_turn(obj: dict) -> str:
    """Render one transcript line as `ROLE: content`. Tolerant of shape variants.

    Handles both shapes seen in Claude Code transcripts:
      {"type": "user", "message": {"role": "user", "content": "..."}}
      {"type": "assistant", "message": {"role": "assistant", "content": [{"type":"text", "text":"..."}, ...]}}
    """
    msg = obj.get("message") or {}
    role = (msg.get("role") or obj.get("type") or "").lower()
    content = msg.get("content")
    if content is None:
        content = obj.get("content", "")
    if isinstance(content, list):
        text_parts = []
        for c in content:
            if isinstance(c, dict):
                ctype = c.get("type")
                if ctype == "text":
                    text_parts.append(str(c.get("text", "")))
                elif ctype == "tool_use" and c.get("name") == "AskUserQuestion":
                    # WP-G3: the assistant's steering question(s). The user's answer
                    # arrives as the matching tool_result (below). Both were
                    # previously invisible to the scanner — steering answers are the
                    # highest-value verbatim human intent, so render them explicitly.
                    text_parts.append(_render_ask_user_question(c.get("input")))
                elif ctype == "tool_result":
                    # The AskUserQuestion answer is a plain string of the form
                    # 'Your questions have been answered: "Q"="A", ...'. Capture any
                    # tool_result string carrying that marker as a STEERING signal.
                    rc = c.get("content")
                    rc_text = rc if isinstance(rc, str) else (
                        " ".join(str(x.get("text", "")) for x in rc if isinstance(x, dict))
                        if isinstance(rc, list) else ""
                    )
                    if "questions have been answered" in rc_text:
                        text_parts.append("STEERING ANSWER: " + rc_text.strip())
                elif "text" in c:
                    text_parts.append(str(c["text"]))
            elif isinstance(c, str):
                text_parts.append(c)
        content_text = "\n".join(p for p in text_parts if p).strip()
    elif isinstance(content, str):
        content_text = content.strip()
    else:
        content_text = ""
    if not content_text or not role:
        return ""
    return f"{role.upper()}: {content_text}"


# ---------- existing-decision context loader ----------


def load_prior_decisions_summary(workdir: Path, limit: int = 20) -> str:
    # Memory-store cutover: read from the canonical build-loop-memory store
    # under projects/<project>/decisions.
    from _paths import project_decisions_dir as _pdd  # noqa: PLC0415
    from project_resolver import resolve_project as _rp  # noqa: PLC0415
    decisions_dir = _pdd(_rp(workdir))
    if not decisions_dir.exists():
        return ""
    files = sorted(
        p for p in decisions_dir.glob("*.md")
        if not p.name.upper().startswith("INDEX")
    )[-limit:]
    rows: list[str] = []
    for f in files:
        try:
            fm = parse_frontmatter(f.read_text(encoding="utf-8")) or {}
        except Exception:
            continue
        rows.append(
            f"- {fm.get('id','?')} ({fm.get('confidence','?')}) "
            f"[{fm.get('primary_tag','?')}/{fm.get('entity','?')}] {fm.get('title','')}"
        )
    return "\n".join(rows)


# ---------- prompt C builder ----------


def _load_allowed_tags(workdir: Path) -> list[str]:
    """Read TAXONOMY.md §1 to surface the allowed primary_tag set to the LLM."""
    tax = workdir / ".semantic" / "TAXONOMY.md"
    if not tax.exists():
        return []
    text = tax.read_text(encoding="utf-8")
    tags: list[str] = []
    in_tags = False
    for line in text.splitlines():
        if line.startswith("## 1.") or "Decision tags" in line and line.startswith("## "):
            in_tags = True
            continue
        if in_tags and line.startswith("## "):
            break
        if in_tags:
            m = re.match(r"^- `([a-z][a-z0-9-]*)`", line)
            if m:
                tags.append(m.group(1))
    return tags


def build_prompt_c(transcript_text: str, prior_decisions: str, allowed_tags: list[str] | None = None) -> str:
    """Design-ref §12 Prompt C (batch consolidation).

    `allowed_tags`, when provided, is interpolated into the prompt so the
    LLM picks from the project's taxonomy instead of inventing
    primary_tags like `framework` or `test_framework` that the writer
    will reject.
    """
    tags_clause = ""
    if allowed_tags:
        tags_clause = (
            "- primary_tag MUST be exactly one of: "
            + ", ".join(f"`{t}`" for t in allowed_tags)
            + ". If none fit, choose the closest match.\n"
        )
    return (
        "Scan the conversation transcript. Identify (a) decisions that were SETTLED "
        "and (b) decisions that are still OPEN and awaiting the user's call. "
        "Output ONLY a JSON array (no prose, no code fences, no commentary).\n\n"
        "Each item shape:\n"
        "  {\n"
        '    "decision": "<one-sentence decision, or the open question when state=needed>",\n'
        '    "state": "made | needed",\n'
        '    "evidence": "<exact quote OR turn description>",\n'
        '    "confidence": "explicit | confirmed | inferred | assumed",\n'
        '    "primary_tag": "<single primary tag>",\n'
        '    "entity": "<scope, e.g. project name or module>",\n'
        '    "tags": ["<tag1>", "<tag2>"],\n'
        '    "context": "<1-3 sentences>",\n'
        '    "alternatives": "<alternatives considered, if any>",\n'
        '    "rationale": "<why; must have textual evidence for explicit/confirmed>"\n'
        "  }\n\n"
        "Rules:\n"
        "- Only capture if there is textual signal. No speculation without evidence.\n"
        "- state = made  -> the choice is SETTLED. Requires ONE of:\n"
        "    * a USER: line stating it (\"use X\", \"go with Y\", \"approved\")\n"
        "    * a STEERING ANSWER: line (the user answered a posed question)\n"
        "    * the assistant already DID it and said so (\"I added X\", \"X now passes\",\n"
        "      \"landed in commit abc\") -- an enacted implementation choice\n"
        "- state = needed -> the choice is OPEN. Use this when the assistant only\n"
        "    RECOMMENDS, OFFERS or ASKS and no USER line accepts it:\n"
        "    \"I would revert X\", \"we should push\", \"want me to start Y?\",\n"
        "    \"say the word\", \"your call\", \"needs your approval\".\n"
        "- HARD RULE: if the ONLY speaker for an item is the assistant AND the text is a\n"
        "  proposal rather than a report of something already done, state MUST be\n"
        "  \"needed\". An assistant recommendation is NEVER a made decision.\n"
        "- When state=needed, write `decision` as the OPEN QUESTION, not as a choice.\n"
        "  Write \"Whether to revert commit abc\", NOT \"Revert commit abc\".\n"
        "- explicit = ANY of these patterns count as explicit:\n"
        "    * Direct verbal marker (user): \"let's go with X\", \"use Y\", \"ship it\"\n"
        "    * Implementation declarative (agent): \"I'll use X for Y\", \"going with X over Y\",\n"
        "      \"implementing via X\", \"extending Z\". Task-execution language is a decision\n"
        "      signal — capture it the same as user-conversational language.\n"
        "    * Tradeoff statement: \"X over Y because Z\", \"chose X instead of Y because Z\".\n"
        "      The word \"because\" with a paired alternative is a strong explicit signal.\n"
        "    * Threshold/parameter declaration with rationale: \"cosine 0.85 because design ref\n"
        "      §12 cites Mem0/Zep consensus\". A numeric or named value bound to reasoning is\n"
        "      a captured decision.\n"
        "- confirmed = action accepted or topic moved past proposal without objection;\n"
        "    default-value selection (\"default: X\", \"fall back to Y on failure\")\n"
        "- inferred = topic-coherent inference without explicit endorsement\n"
        "- assumed = pure pattern-match from prior conversation, weak evidence\n"
        + tags_clause +
        "- Do NOT output anything outside the JSON array.\n"
        "- Empty array is acceptable when the transcript has no decisions.\n\n"
        "Examples of agent-style decisions you SHOULD capture:\n"
        '  - \"I\\u2019ll add `psycopg[binary]` to requirements.txt\" → '
        '{decision:\"Add psycopg[binary] dependency for persistent DB connection\",'
        ' confidence:\"explicit\", primary_tag:\"tooling\"}\n'
        '  - \"extend YAML parser instead of changing test expectations\" → '
        '{decision:\"Extend custom YAML parser to handle bare ints (vs PyYAML or test refactor)\",'
        ' confidence:\"explicit\", primary_tag:\"tooling\"}\n'
        '  - \"default to nomic-embed-text-v1.5 unless EMBED_MODEL is set\" → '
        '{decision:\"Default embedding model is nomic-embed-text-v1.5; env var override available\",'
        ' state:\"made\", confidence:\"confirmed\", primary_tag:\"data\"}\n\n'
        "state=needed examples (assistant proposed, user never answered):\n"
        '  - ASSISTANT: \"I would revert 7dcc39f. Say the word.\" → '
        '{decision:\"Whether to revert commit 7dcc39f\", state:\"needed\",'
        ' confidence:\"explicit\", primary_tag:\"process\"}\n'
        '  - ASSISTANT: \"Want me to start C2 now?\" → '
        '{decision:\"Whether to start C2 (Mac approvals toggle)\", state:\"needed\",'
        ' confidence:\"explicit\", primary_tag:\"process\"}\n'
        "WRONG (do not do this):\n"
        '  - ASSISTANT: \"I would revert 7dcc39f\" → '
        '{decision:\"Revert commit 7dcc39f\", state:\"made\"}  <-- WRONG: the user'
        ' never agreed; state is \"needed\" and the title is a question.\n\n'
        f"Existing decisions (do not duplicate):\n{prior_decisions or '(none)'}\n\n"
        "Transcript:\n"
        f"{transcript_text}\n"
    )


# ---------- ollama call ----------


def call_ollama(prompt: str, model: str, timeout_s: int = DEFAULT_LLM_TIMEOUT_S) -> str | None:
    """Call ollama via the local HTTP API. Returns the model's response
    text (with the `thinking` field stripped server-side) or None on
    failure. We prefer HTTP over `ollama run <model>` because the CLI
    emits TTY-aware streaming output (cursor-back / erase-line escape
    codes) even when stdout is piped — those sequences corrupt JSON
    spans inside the response.

    Returns None when:
      - ollama daemon is unreachable (e.g. PATH lookup of `ollama` fails
        or the local API refuses connections)
      - the request errors out
      - the timeout fires
    """
    # Cheap probe: if the CLI isn't installed AND PATH is constrained
    # (e.g. the test_ollama_unreachable_no_op fixture sets PATH=/nonexistent-bin),
    # we want to bail fast without hitting the network. Use shutil.which
    # as a proxy for "ollama is plausibly installed on this machine".
    if not shutil.which("ollama"):
        log("scan: ollama CLI not on PATH; treating as no-op")
        return None
    import urllib.error  # noqa: PLC0415
    import urllib.request  # noqa: PLC0415

    body = json.dumps(
        {
            "model": model,
            "prompt": prompt,
            "stream": False,
            # Reasoning models can chew CPU on `<think>` for unrelated work.
            # The HTTP API respects `think: false` for qwen-style models.
            "think": False,
        }
    ).encode("utf-8")
    req = urllib.request.Request(
        "http://127.0.0.1:11434/api/generate",
        data=body,
        headers={"Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout_s) as resp:
            payload = json.loads(resp.read().decode("utf-8"))
    except urllib.error.URLError as e:
        log(f"scan: ollama HTTP unreachable: {e}")
        return None
    except (TimeoutError, OSError) as e:
        log(f"scan: ollama HTTP timed out / network error: {e}")
        return None
    except Exception as e:  # noqa: BLE001
        log(f"scan: ollama HTTP error: {e}")
        return None
    return payload.get("response") or ""


# ---------- result parsing ----------


_JSON_ARRAY_RE = re.compile(r"\[.*\]", re.DOTALL)
# ollama's CLI emits ANSI cursor-back / erase-line sequences even when
# stdout is a pipe (the TTY heuristic is loose). Strip them before parse.
_ANSI_RE = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")
# qwen3 (and other reasoning models) emit "Thinking...\n...\n...done thinking.\n"
# blocks before the final answer. Strip the entire block.
_THINK_BLOCK_RE = re.compile(r"^Thinking\.\.\..*?\.\.\.done thinking\.\s*", re.DOTALL)


def _strip_llm_noise(raw: str) -> str:
    """Remove ANSI escape codes and reasoning-trace blocks from LLM output."""
    out = _ANSI_RE.sub("", raw)
    out = _THINK_BLOCK_RE.sub("", out)
    return out.strip()


def parse_llm_output(raw: str) -> list[dict]:
    """Extract JSON array from possibly-noisy LLM output. Best-effort."""
    if not raw or not raw.strip():
        return []
    raw = _strip_llm_noise(raw)
    # Strip markdown code fences if present.
    if raw.startswith("```"):
        raw = re.sub(r"^```[a-z]*\n", "", raw)
        raw = re.sub(r"\n```\s*$", "", raw)
    # Try direct parse first.
    try:
        data = json.loads(raw)
        if isinstance(data, list):
            return [d for d in data if isinstance(d, dict)]
    except json.JSONDecodeError:
        pass
    m = _JSON_ARRAY_RE.search(raw)
    if not m:
        return []
    try:
        data = json.loads(m.group(0))
    except json.JSONDecodeError:
        return []
    if not isinstance(data, list):
        return []
    return [d for d in data if isinstance(d, dict)]


# ---------- dedup against semantic_facts (best-effort) ----------


def is_duplicate(text: str, embed_model: str, schema: str | None = None) -> bool:
    """Return True if `text` cosine-similar to any existing semantic_facts row at ≥ DEDUP_THRESHOLD.

    Best-effort. Returns False on any error so we err toward writing.
    Uses the persistent psycopg connection from `db.py`.
    """
    if schema is None:
        from _paths import default_schema as _ds  # noqa: PLC0415
        schema = _ds()
    try:
        try:
            embedding = _embed(text)
            from embed_backend import embedding_provenance, model_aliases, PG_EMBEDDING_SPACE_FILTER
            provenance = embedding_provenance()
        except Exception as e:  # noqa: BLE001
            log(f"scan: embed unavailable for dedup ({e}); treating as new")
            return False
        if not re.match(r"^[a-z][a-z0-9_]*$", schema):
            return False
        from db import query_one, vector_literal  # type: ignore  # noqa: PLC0415

        emb = vector_literal(embedding)
        sql = (
            "SELECT 1 - (embedding <=> %s::vector) AS sim "
            f"FROM {schema}.semantic_facts "
            "WHERE status = 'active' AND " + PG_EMBEDDING_SPACE_FILTER + " "
            "ORDER BY embedding <=> %s::vector "
            "LIMIT 1"
        )
        row = query_one(sql, (emb, model_aliases(provenance["embedding_model_version"]), emb))
        if row is None or row.get("sim") is None:
            return False
        sim = float(row["sim"])
        return sim >= DEDUP_THRESHOLD
    except Exception as e:  # noqa: BLE001
        log(f"scan: dedup check failed (continuing as new): {e}")
        return False


# ---------- write paths ----------


def write_trusted(workdir: Path, item: dict, db: bool) -> tuple[bool, str]:
    """Shell out to write_decision.py for explicit/confirmed captures.

    Returns (success, decision_id_or_error).
    """
    title = (item.get("decision") or item.get("decision_title") or "(untitled)").strip()
    decision_text = (item.get("decision") or "").strip()
    primary_tag = (item.get("primary_tag") or "process").strip()
    entity = (item.get("entity") or "build-loop").strip()
    tags = item.get("tags") or [primary_tag]
    if isinstance(tags, str):
        tags = [t.strip() for t in tags.split(",") if t.strip()]
    confidence = (item.get("confidence") or "inferred").strip()
    source = "auto-confirmed" if confidence == "confirmed" else "auto-explicit"
    # v2 metadata for skill-driven captures (design §15). The Stop hook
    # always runs inside Claude Code, so tool='claude-code' and author='auto'.
    # `model` follows env var $CLAUDE_MODEL when present; otherwise the
    # writer's default ('claude-opus-4-7') is used. `task_category` is
    # 'unknown' here — Claude is encouraged to set it explicitly via the
    # auto-decision-capture skill when conversational signal is clear.
    # Project tag: prefer the projects.yaml resolver (Phase B), fall back to
    # legacy basename behavior so existing call sites (no projects.yaml or
    # path not registered) keep their previous tag.
    try:
        from project_resolver import resolve_project as _resolve_project  # noqa: PLC0415
        project = _resolve_project(Path(os.environ.get("CLAUDE_PROJECT_DIR") or workdir))
    except Exception:  # noqa: BLE001
        project = Path(os.environ.get("CLAUDE_PROJECT_DIR") or workdir).name or "build-loop"
    if not project:
        project = "build-loop"
    model = os.environ.get("CLAUDE_MODEL") or "claude-opus-4-7"
    # v3 metadata for skill-driven captures (design §16).
    # - `confidence_source`: 'user_statement' iff confidence==explicit AND the
    #   item carries a verbal_marker / direct quote (signal-based per the
    #   auto-decision-capture skill); else 'ai_inference'. Fallback default
    #   inside write_decision will mirror this from `source` if we omit it,
    #   but we set it explicitly so the wire trail is unambiguous.
    # - `embedding_model_version`: omitted; the writer will read $EMBED_MODEL
    #   or fall back to mxbai-embed-large-v1 — matches whichever backend is live.
    # - `domain` / `goal`: 'unknown' for now. Auto-inference deferred to v4.
    has_verbal_marker = bool(
        item.get("verbal_marker")
        or (isinstance(item.get("evidence"), str) and item.get("evidence", "").strip())
    )
    confidence_source = (
        "user_statement" if (confidence == "explicit" and has_verbal_marker) else "ai_inference"
    )
    args = [
        sys.executable, str(WRITE_DECISION_SCRIPT),
        "--workdir", str(workdir),
        "--title", title[:200],
        "--decision", decision_text[:1000],
        "--context", (item.get("context") or "")[:1000],
        "--alternatives", (item.get("alternatives") or "")[:1000],
        "--consequences", (item.get("rationale") or "")[:1000],
        "--tags", ",".join(tags),
        "--primary-tag", primary_tag,
        "--entity", entity,
        "--confidence", confidence,
        "--source", source,
        "--captured-turn-excerpt", (item.get("evidence") or "")[:200],
        "--project", project,
        "--tool", "claude-code",
        "--model", model,
        "--task-category", (item.get("task_category") or "unknown"),
        "--author", "auto",
        # v3
        "--confidence-source", confidence_source,
        "--domain", (item.get("domain") or "unknown"),
        "--goal", (item.get("goal") or "unknown"),
    ]
    if not db:
        args.append("--no-db")
    cp = subprocess.run(args, capture_output=True, text=True, timeout=60)
    if cp.returncode != 0:
        log(f"scan: write_decision.py rejected ({title!r}): {cp.stderr.strip()[:300]}")
        return False, cp.stderr.strip()
    return True, cp.stdout.strip()


def next_sequence(dirs: "list[Path]") -> int:
    """Next MADR sequence number, counting REAL ids only.

    A filename like `2026-09-02-source-pruning-policy.md` is dated, not
    numbered. The old scan matched any leading four digits, so it read 2026 as
    an id and every later capture took 2027 — 1,836 records in one private app shared
    one id and 2,446 rally records shared another. Require the four digits to
    be followed by a non-digit AND to be below 1900 so a year cannot pass.
    """
    used: set[int] = set()
    for d in dirs:
        if not d or not d.exists():
            continue
        for f in d.iterdir():
            m = re.match(r"^(\d{4})-(?!\d)", f.name)
            if m and int(m.group(1)) < 1900:
                used.add(int(m.group(1)))
    return (max(used) + 1) if used else 1


def is_duplicate_capture(review_dir: Path, project_slug: str, slug: str) -> bool:
    """True when this exact decision is already queued for review.

    The end-of-session sweep re-derives the same conclusion across sessions, so
    the queue accumulated exact repeats (`merge-pr` x9). A repeat adds no
    information and costs a reviewer another item to read.
    """
    if not slug or not review_dir.exists():
        return False
    prefix = f"decision-project-{project_slug}-{slug}-"
    return any(f.name.startswith(prefix) for f in review_dir.iterdir())


def _index_on_write(path: Path) -> None:
    """Make a new capture searchable immediately. Best-effort, never fatal.

    Without this the record is invisible to search until someone happens to
    rebuild an index: measured 2026-09-16, only 1,054 of one private app's 1,836
    captures were indexed, so whether a past decision surfaced was luck. A
    capture that cannot be found is the same as a capture that was never
    written, so indexing belongs at the write, not on a schedule.
    """
    try:
        import content_index  # type: ignore  # noqa: PLC0415

        content_index.index_paths([path])
    except Exception as exc:  # noqa: BLE001
        log(f"scan: index-on-write skipped ({type(exc).__name__}: {exc})")


def write_review(workdir: Path, item: dict) -> tuple[bool, str]:
    """Write a tier-3 (inferred / assumed) capture into _review/ for user promotion.

    File-only — no event emitted, no DB write, no INDEX entry. The user
    promotes by `mv` out of `_review/` (or runs a future /knowledge:review).
    """
    # Tier-3 review captures land in the canonical project decisions lane
    # alongside trusted decisions.
    # An item whose state the model did not set is treated as OPEN, not settled.
    # Defaulting the other way is how an assistant's recommendation becomes a
    # record that later reads as the user's decision.
    state = (item.get("state") or "needed").strip().lower()
    if state not in {"made", "needed"}:
        state = "needed"
    from _paths import project_decisions_dir as _pdd  # noqa: PLC0415
    from project_resolver import resolve_project as _rp  # noqa: PLC0415
    project_tag = _rp(workdir)
    decisions_dir = _pdd(project_tag)
    review_dir = decisions_dir / "_review"
    history_dir = decisions_dir / "_history"
    review_dir.mkdir(parents=True, exist_ok=True)
    next_n = next_sequence([decisions_dir, history_dir, review_dir])
    new_id = f"{next_n:04d}"

    title = (item.get("decision") or "(untitled)").strip()
    slug = slugify(title)
    if is_duplicate_capture(review_dir, slugify(project_tag), slug):
        log(f"scan: skipped duplicate review entry for slug {slug!r}")
        return False, "duplicate"
    date = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    compact = date.replace("-", "")
    canonical_id = f"decision-project-{slugify(project_tag)}-{slug}-{compact}-{int(new_id):03d}"
    filename = f"{canonical_id}.md"

    primary_tag = (item.get("primary_tag") or "process").strip()
    entity = (item.get("entity") or "build-loop").strip()
    tags = item.get("tags") or [primary_tag]
    if isinstance(tags, str):
        tags = [t.strip() for t in tags.split(",") if t.strip()]
    if primary_tag not in tags:
        tags = [primary_tag] + list(tags)

    confidence = (item.get("confidence") or "inferred").strip()
    if confidence not in {"inferred", "assumed"}:
        # Anything coming through write_review is by definition tier-3; clamp.
        confidence = "inferred"

    # v2 metadata mirroring write_trusted's logic.
    try:
        from project_resolver import resolve_project as _resolve_project  # noqa: PLC0415
        project = _resolve_project(Path(os.environ.get("CLAUDE_PROJECT_DIR") or workdir))
    except Exception:  # noqa: BLE001
        project = Path(os.environ.get("CLAUDE_PROJECT_DIR") or workdir).name or "build-loop"
    if not project:
        project = "build-loop"
    model = os.environ.get("CLAUDE_MODEL") or "claude-opus-4-7"
    # v3 metadata (design §16). Tier-3 captures are by definition LLM-derived
    # and unconfirmed, so confidence_source defaults to 'ai_inference'.
    embed_model_version = (
        os.environ.get("EMBED_MODEL") or "mxbai-embed-large-v1"
    )
    fm: dict[str, Any] = {
        # ADDRESSABLE ID. `new_id` is a short per-lane sequence and collides
        # across concurrent sessions; `canonical_id` (slug + date + sequence)
        # is unique and is what the database keys on, so a result can be cited
        # and reopened. `short_id` keeps the old value for display.
        "id": canonical_id,
        "short_id": new_id,
        "canonical_id": canonical_id,
        "canonical": True,
        "slug": slug,
        "title": title,
        "type": "decision" if state == "made" else "decision_needed",
        "status": "proposed" if state == "made" else "needs_decision",
        "decision_state": state,
        "confidence": confidence,
        "date": date,
        "created": date,
        "updated": date,
        "tags": (tags if state == "made" else sorted(set(tags) | {"decision-needed"})),
        "primary_tag": primary_tag,
        "entity": entity,
        "project": project,
        "tool": "claude-code",
        "model": model,
        "task_category": (item.get("task_category") or "unknown"),
        "author": "auto",
        "source": "auto-inferred" if confidence == "inferred" else "auto-assumed",
        "review_origin": "stop-hook-batch",
        "captured_turn_excerpt": (item.get("evidence") or "")[:200],
        "last_validated": None,
        "last_accessed": None,
        "files_touched": [],
        "closing_commit": None,
        # v3 (design §16) — quarantined captures are unconfirmed by definition.
        "confidence_source": "ai_inference",
        "confirmation_count": 0,
        "valid_until": None,
        "causal_parent_id": None,
        "embedding_model_version": embed_model_version,
        "domain": (item.get("domain") or "unknown"),
        "goal": (item.get("goal") or "unknown"),
    }
    body = {
        "context": item.get("context") or "",
        "decision": item.get("decision") or "",
        "alternatives": item.get("alternatives") or "",
        "consequences": item.get("rationale") or "",
        "notes": "Auto-captured tier-3 entry. Promote by moving out of `_review/`, or revoke with `revoke_decision.py --id <id>`.",
    }
    text = render_madr(fm, body)
    written_path = review_dir / filename
    atomic_write_bytes(written_path, text.encode("utf-8"))
    _index_on_write(written_path)
    log(f"scan: queued review entry {canonical_id} → {written_path}")
    return True, canonical_id


# ---------- main ----------


def write_activity(workdir: Path, item: dict) -> tuple[bool, str]:
    """Record a capture that is not guidance in `decisions/_activity/`.

    Kept, never searched: the owner can audit what the capture saw and rejected.
    """
    from _paths import project_decisions_dir as _pdd  # noqa: PLC0415
    from project_resolver import resolve_project as _rp  # noqa: PLC0415

    project_tag = _rp(workdir)
    activity_dir = _pdd(project_tag) / "_activity"
    activity_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S")
    slug = re.sub(r"[^a-z0-9]+", "-", (item.get("decision") or "item").lower()).strip("-")[:60] or "item"
    path = activity_dir / f"activity-{project_tag}-{slug}-{stamp}.md"
    body = (
        "---\n"
        f"title: {json.dumps(item.get('decision') or '')}\n"
        "type: activity\n"
        "status: recorded\n"
        f"project: {project_tag}\n"
        f"date: '{datetime.now(timezone.utc).date().isoformat()}'\n"
        "source: auto-inferred\n"
        "confidence: inferred\n"
        "triage_class: activity\n"
        f"triage_by: capture-{item.get('source_segment', 'unknown')}\n"
        "---\n\n"
        f"# {item.get('decision') or ''}\n\n## Context\n\n{item.get('rationale') or ''}\n"
    )
    try:
        path.write_text(body, encoding="utf-8")
    except OSError as exc:
        return False, str(exc)
    return True, str(path)


# A closing report restated as "The report describes a verified behavior ..." says
# what the report was, not what was learned. 142 such titles were filed as lessons
# between 2026-10-01 and 2026-12-24. A restatement that goes on to give the fact
# after a colon ("The report states a verified fact: hooks time out in seconds")
# still carries it, so only the bare form goes to the activity lane, which recall
# never searches.
_REPORT_STATEMENT_RE = re.compile(
    r"^\s*(?:the|this)\s+report\s+(?:describes|states|outlines|explains|summari[sz]es)\b",
    re.IGNORECASE,
)


def is_report_statement(text: str) -> bool:
    """True when a captured lesson only describes what a report said."""
    text = text or ""
    return bool(_REPORT_STATEMENT_RE.match(text)) and ":" not in text


def lesson_slug(text: str) -> str:
    """Slug as the canonical writer stores it: a cut that lands on a dash drops the dash."""
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")[:60].strip("-") or "lesson"


def _same_sentence(path: Path, text: str) -> bool:
    """True when the lesson filed at `path` opens with this sentence."""
    try:
        body = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return False
    if body.startswith("---\n"):
        body = body[4:].partition("\n---\n")[2]
    # The lesson is everything above the evidence or the closing sentence; a
    # lesson may itself hold a blank line.
    lesson = re.split(r"\n\s*\n(?=Evidence excerpt:|Observed in a session on )", body.strip(), maxsplit=1)[0]
    return " ".join(lesson.lower().split()) == " ".join(text.lower().split())


def find_existing_lesson(workdir: Path, slug: str, text: str) -> tuple[Path | None, bool]:
    """Look for this lesson in every project's lessons lane and the shared lane.

    Returns `(path, False)` when the same sentence is already filed, and
    `(None, True)` when the slug is taken by a different sentence (slugs stop
    at 60 characters, so lessons that open alike share one).

    The lesson name carries the capture date, so the same sentence captured on a
    later day, or from another repository in the same session, used to become a
    new file: 1,211 of the 2,928 lessons filed between 2026-10-01 and 2026-12-24
    were such copies.
    """
    try:
        from _paths import memory_store_root  # noqa: PLC0415
        root = memory_store_root(workdir)
    except Exception as exc:  # noqa: BLE001 - hook safety: an unknown store means "new"
        log(f"scan: lesson duplicate check skipped ({exc})")
        return None, False
    date = r"\d{4}-\d{2}-\d{2}"
    name_re = re.compile(rf"^{date}-(?:lesson-)?(?:{date}-)?{re.escape(slug)}\.md$")
    lanes = [root / "lessons"]
    projects = root / "projects"
    taken = False
    try:
        if projects.is_dir():
            lanes.extend(sorted(child / "lessons" for child in projects.iterdir()))
        for lane in lanes:
            if not lane.is_dir():
                continue
            with os.scandir(lane) as entries:
                names = [entry.name for entry in entries if name_re.match(entry.name)]
            for name in sorted(names):
                if _same_sentence(lane / name, text):
                    return lane / name, False
                taken = True
    except OSError as exc:
        log(f"scan: lesson duplicate check skipped ({exc})")
    return None, taken


def lesson_body(text: str, evidence: str, day: str) -> str:
    """Render a lesson body whose last line is a complete sentence.

    The evidence is a 400-character excerpt, so it usually stops mid-sentence.
    When it was the last line, the canonical writer rejected the body as
    truncated: 11,361 lesson captures were lost that way between 2026-11-17 and
    2026-12-23. The excerpt now sits above a closing sentence.
    """
    excerpt = " ".join(evidence.split())[:400]
    quoted = f"Evidence excerpt:\n\n> {excerpt}\n\n" if excerpt else ""
    return f"{text}\n\n{quoted}Observed in a session on {day}.\n"


def write_lesson(workdir: Path, item: dict) -> tuple[bool, str]:
    """Write an observed lesson to the project lessons lane through the canonical writer."""
    text = (item.get("decision") or "").strip()
    if not text:
        return False, "empty lesson"
    slug = lesson_slug(text)
    existing, taken = find_existing_lesson(workdir, slug, text)
    if existing is None and taken:
        # Another lesson owns this slug. Give this one its own name so the
        # writer does not overwrite or merge the two.
        digest = hashlib.sha1(" ".join(text.lower().split()).encode("utf-8")).hexdigest()[:8]
        slug = f"{slug[:51].strip('-')}-{digest}"
        existing, _ = find_existing_lesson(workdir, slug, text)
    if existing is not None:
        log(f"scan: skipped duplicate lesson {slug!r}, already at {existing}")
        return True, f"duplicate of {existing}"
    with tempfile.NamedTemporaryFile("w", suffix=".md", delete=False, encoding="utf-8") as handle:
        handle.write(lesson_body(text, item.get("evidence") or "",
                                 datetime.now(timezone.utc).date().isoformat()))
        body_file = handle.name
    args = [
        sys.executable, str(HERE / "memory_writer.py"), "--scope", "project",
        "write", "--name", f"{datetime.now(timezone.utc).date().isoformat()}-{slug}",
        "--description", text[:200], "--type", "lesson",
        "--run-id", f"capture-{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S')}",
        "--workdir", str(workdir), "--host", "claude_code", "--body-file", body_file,
    ]
    try:
        completed = subprocess.run(args, capture_output=True, text=True, timeout=60)
    except (OSError, subprocess.TimeoutExpired) as exc:
        return False, str(exc)
    finally:
        Path(body_file).unlink(missing_ok=True)
    if completed.returncode != 0:
        detail = (completed.stderr or completed.stdout or "").strip()
        return False, f"memory_writer exit {completed.returncode}: {detail}"[:200]
    return True, (completed.stdout or completed.stderr or "").strip()[:200]


def _write_capture_items(workdir: Path, items: list[dict], args: argparse.Namespace) -> int:
    """Route segment-capture items to their lanes. Never raises: this runs in a hook."""
    counts = {"decision": 0, "lesson": 0, "duplicate": 0, "open_question": 0,
              "activity": 0, "failed": 0}
    for item in items:
        kind = item.get("capture_class")
        try:
            label = str(item.get("title") or item.get("decision") or "")[:80]
            if kind == "lesson" and is_report_statement(str(item.get("decision") or "")):
                kind = "activity"
            if kind == "lesson":
                ok, detail = write_lesson(workdir, item)
            elif kind == "activity":
                ok, detail = write_activity(workdir, item)
            else:
                ok, detail = write_trusted(workdir, item, db=args.db)
                if not ok:
                    trusted_detail = detail
                    ok, detail = write_review(workdir, item)
                    if ok:
                        log(f"scan: capture {kind} {label!r} trusted write failed, "
                            f"fell back to review: {str(trusted_detail)[:300]}")
                    else:
                        detail = f"trusted: {str(trusted_detail)[:150]}; review: {detail}"
            if not ok:
                log(f"scan: capture write failed ({kind}) {label!r}: {str(detail)[:300]}")
        except Exception as exc:  # noqa: BLE001 - hook safety
            log(f"scan: capture write failed ({kind}): {exc}")
            ok = False
        if ok and kind == "lesson" and str(detail).startswith("duplicate of "):
            kind = "duplicate"
        counts[kind if ok and kind in counts else "failed"] += 1
    log("scan: done — " + ", ".join(f"{k}={v}" for k, v in counts.items()))
    return 0


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    p = argparse.ArgumentParser(description="Stop-hook end-of-session decision sweep.")
    p.add_argument(
        "--workdir",
        default=os.environ.get("CLAUDE_PROJECT_DIR", "."),
        help="Project root. Defaults to $CLAUDE_PROJECT_DIR or cwd.",
    )
    p.add_argument(
        "--transcript",
        default=os.environ.get("CLAUDE_TRANSCRIPT_PATH", ""),
        help="Path to Claude Code session transcript (.jsonl). Defaults to $CLAUDE_TRANSCRIPT_PATH.",
    )
    p.add_argument(
        "--capture-pipeline",
        choices=("segments", "prompt-c"),
        default=os.environ.get("CAPTURE_PIPELINE", "segments"),
        help="segments: split the transcript by who said what, then ask one narrow question per part "
             "(default). prompt-c: the legacy single prompt over the whole transcript.",
    )
    p.add_argument("--llm-model", default=DEFAULT_LLM_MODEL)
    p.add_argument("--embed-model", default=DEFAULT_EMBED_MODEL)
    p.add_argument("--llm-timeout-s", type=int, default=DEFAULT_LLM_TIMEOUT_S)
    p.add_argument(
        "--mock-llm-output",
        default=None,
        help="Path to a file containing canned LLM JSON output (testing only).",
    )
    p.add_argument(
        "--db",
        dest="db",
        action="store_true",
        default=True,
        help="Allow write_decision.py to dual-write to Postgres (default).",
    )
    p.add_argument("--no-db", dest="db", action="store_false")
    p.add_argument(
        "--strict",
        action="store_true",
        help="Exit non-zero on any error. Default is to swallow errors (hook-friendly).",
    )
    p.add_argument(
        "--log-file",
        default=None,
        help=(
            "Append timestamped log lines to this file (in addition to stderr). "
            "Default: $XDG_STATE_HOME/build-loop/scan.log (or ~/.local/state/build-loop/scan.log)."
        ),
    )
    p.add_argument(
        "--lock-file",
        default=None,
        help=(
            "Path to the single-flight lock file. Defaults to $BUILD_LOOP_SCAN_LOCK "
            "when set, else /tmp/build-loop-scan.lock. If the lock is held by another "
            "scan, this invocation exits 0 immediately."
        ),
    )
    return p.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    global _LOG_FILE_PATH, _START_TIME, _BUDGET_S

    # Stamp wall-clock start before anything else so budget covers the full run.
    _START_TIME = time.monotonic()

    try:
        args = parse_args(argv)
    except SystemExit as e:
        # Hooks must not fail the session.
        return 1 if e.code else 0

    # Wire the log-file destination first so every log() call below is captured.
    _LOG_FILE_PATH = Path(args.log_file).expanduser() if args.log_file else _default_log_file()

    # Resolve budget: CLI default (constant) or env override.
    try:
        env_budget = os.environ.get("SCAN_BUDGET_S")
        _BUDGET_S = int(env_budget) if env_budget is not None else SCRIPT_WALL_CLOCK_BUDGET_S
    except ValueError:
        _BUDGET_S = SCRIPT_WALL_CLOCK_BUDGET_S

    workdir = Path(args.workdir).resolve()

    # Per-session opt-out: presence of .build-loop/.no-capture skips all work.
    no_capture = workdir / ".build-loop" / ".no-capture"
    if no_capture.exists():
        log("scan: skipping per .no-capture flag")
        return 0

    # Single-flight lock: skip if another scan is already running.
    lock_path = Path(args.lock_file or default_lock_file()).expanduser()
    lock_fd = acquire_lock(lock_path)
    if lock_fd is None:
        log(f"scan: another scan holds {lock_path}; skipping this invocation")
        return 0
    # NOTE: we keep `lock_fd` open until the process exits; that's the lock lifetime.

    # Budget check #1: argparse + lock are essentially free, but if the
    # caller set a degenerate budget (e.g. tests use SCAN_BUDGET_S=0 to
    # force the bail path) we honor it here.
    if budget_exceeded():
        log(f"scan: budget exceeded ({_BUDGET_S}s); bailing with partial results (no work done)")
        return 0

    transcript_path = Path(args.transcript) if args.transcript else None
    transcript_text = read_transcript(transcript_path) if transcript_path else ""
    if not transcript_text and not args.mock_llm_output:
        log("scan: empty/missing transcript and no --mock-llm-output; nothing to do")
        return 0

    if args.capture_pipeline == "segments" and not args.mock_llm_output and transcript_path is not None:
        if budget_exceeded():
            log(f"scan: budget exceeded ({_BUDGET_S}s); bailing before LLM call")
            return 0
        # The Stop hook runs this detached (nohup &), so the 25s interactive budget
        # does not apply; the capture bounds its own model work instead.
        items = transcript_capture.capture(transcript_path, args.llm_model,
                                           deadline_s=float(os.environ.get("CAPTURE_DEADLINE_S", "240")))
        if not items:
            log("scan: segment capture found nothing to record")
            return 0
        log(f"scan: segment capture returned {len(items)} candidate(s)")
        return _write_capture_items(workdir, items, args)

    # Get LLM output: mock file or live ollama
    raw: str | None
    if args.mock_llm_output:
        try:
            raw = Path(args.mock_llm_output).read_text(encoding="utf-8")
        except FileNotFoundError as e:
            log(f"scan: mock LLM output file not found: {e}")
            return 1 if args.strict else 0
    else:
        # Budget check #2: LLM call is the longest operation; skip if no time left.
        if budget_exceeded():
            log(f"scan: budget exceeded ({_BUDGET_S}s); bailing before LLM call")
            return 0
        prior = load_prior_decisions_summary(workdir)
        allowed_tags = _load_allowed_tags(workdir)
        prompt = build_prompt_c(transcript_text, prior, allowed_tags=allowed_tags)
        raw = call_ollama(prompt, args.llm_model, args.llm_timeout_s)
        if raw is None:
            log("scan: no LLM output available; exiting cleanly (no-op)")
            return 0

    items = parse_llm_output(raw)
    if not items:
        log("scan: LLM returned no items")
        return 0

    log(f"scan: LLM returned {len(items)} candidate(s)")

    trusted_count = 0
    review_count = 0
    skipped_dup = 0
    for index, item in enumerate(items):
        # Budget check #3: conserve completed inference. Remaining candidates
        # go to the cheap local review queue instead of being discarded or
        # starting DB/embedding work after the deadline.
        if budget_exceeded():
            queued_after_budget = 0
            for pending in items[index:]:
                fallback = dict(pending)
                fallback["confidence"] = "inferred"
                ok, _ = write_review(workdir, fallback)
                if ok:
                    review_count += 1
                    queued_after_budget += 1
            log(
                f"scan: budget exceeded ({_BUDGET_S}s); preserved completed inference "
                f"(queued_review={queued_after_budget}, trusted={trusted_count}, "
                f"review={review_count}, skipped_dup={skipped_dup})"
            )
            return 0
        confidence = (item.get("confidence") or "").strip()

        # Dedup check on the decision text — only when we have DB access.
        text_for_dedup = (item.get("decision") or "") + " " + (item.get("rationale") or "")
        if args.db and is_duplicate(text_for_dedup, args.embed_model):
            log(f"scan: SKIP duplicate ({item.get('decision', '')[:60]!r})")
            skipped_dup += 1
            continue

        if confidence in ("explicit", "confirmed"):
            ok, _ = write_trusted(workdir, item, db=args.db)
            if ok:
                trusted_count += 1
            else:
                # write_decision.py rejected — typically a taxonomy
                # mismatch. Fall through to the review-queue tier rather
                # than dropping the captured signal entirely. Stamp the
                # confidence down to `inferred` since the item failed
                # vocab validation at the trusted tier.
                fallback = dict(item)
                fallback["confidence"] = "inferred"
                ok2, _ = write_review(workdir, fallback)
                if ok2:
                    review_count += 1
                    log(f"scan: trusted write rejected; queued to _review/ as fallback")
        elif confidence in ("inferred", "assumed"):
            ok, _ = write_review(workdir, item)
            if ok:
                review_count += 1
        else:
            log(f"scan: skipping item with unknown confidence={confidence!r}")

    log(
        f"scan: done — trusted={trusted_count}, review_queue={review_count}, "
        f"skipped_dup={skipped_dup}"
    )
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as e:  # noqa: BLE001
        log(f"scan: unexpected error (swallowed for hook safety): {e}")
        sys.exit(0)
