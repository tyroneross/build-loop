#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2025-2026 Tyrone Ross, Jr <46267523+tyroneross@users.noreply.github.com>
# SPDX-License-Identifier: Apache-2.0
"""Compose a build-loop handoff document from .build-loop/ run state.

Usage:
    python3 scripts/handoff [--workdir DIR] [--output FILE] [--json] [--full-git]

Reads:
  .build-loop/intent.md        — north star (withheld with a WARN when the
                                 file marks itself stale; see `_stale_marker`)
  .build-loop/goal.md          — current goal + F-criteria
  .build-loop/state.json       — phase, execution, runs[]
  .build-loop/feedback.md      — gotchas/lessons (optional)
  .build-loop/followup/*.md    — overflow queue (optional)
  .build-loop/backlog/*.md     — deferred backlog (optional)
  .build-loop/ux-queue/*.md    — UX findings (optional)
  .build-loop/issues/*.md      — current-run issues (optional)
  git status + git log         — recent commits, branch, ahead/behind

Emits a fixed-template handoff document. Absent sources render as
explicit "none" / "n/a" — never crash.

Zero new dependencies. Python 3.11+.
"""
from __future__ import annotations

import argparse
import hashlib
import os
import re
import json
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path


# ---------------------------------------------------------------------------
# Source readers
# ---------------------------------------------------------------------------

def _read_file(path: Path) -> tuple[str | None, str | None]:
    if not path.exists():
        return None, f"not found: {path.name}"
    try:
        return path.read_text(encoding="utf-8").strip(), None
    except OSError as exc:
        return None, str(exc)


# A hand-written file that says it is stale. `.build-loop/` is otherwise
# treated as always-current run state, but intent.md is hand-written and
# outlives the run it was written for: ross-labs-astro's opened with
# "STALE — DO NOT INHERIT" and described a run closed three weeks earlier,
# and the composer inlined it verbatim into "## 1. North Star (intent)".
# A resuming session is TOLD to trust that section, so inheriting a file
# that disowns itself is worse than having no section at all.
_STALE_WORD_RE = re.compile(r"\bstale\b", re.IGNORECASE)
_STALE_FRONTMATTER_RE = re.compile(r"^\s*stale\s*:\s*(true|yes)\s*$", re.IGNORECASE)
_STALE_HEAD_LINES = 5


def _stale_marker(raw: str) -> str | None:
    """Return the line marking *raw* as stale, or None.

    Two shapes, both cheap and both author-visible:
      1. the word STALE (case-insensitive, word-bounded) anywhere in the
         first five lines — where a "STALE — DO NOT INHERIT" banner goes;
      2. a ``stale: true`` (or ``yes``) key in YAML frontmatter.
    Scanning only the head keeps a file that merely DISCUSSES staleness in
    its body from being suppressed.
    """
    if not raw:
        return None
    lines = raw.splitlines()
    for line in lines[:_STALE_HEAD_LINES]:
        if _STALE_WORD_RE.search(line):
            return line.strip()
    if lines and lines[0].strip() == "---":
        for line in lines[1:]:
            if line.strip() == "---":
                break
            if _STALE_FRONTMATTER_RE.match(line):
                return line.strip()
    return None


def _read_state(bl: Path) -> dict:
    state_path = bl / "state.json"
    if not state_path.exists():
        return {}
    try:
        return json.loads(state_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}


# Derived views that restate a queue rather than being an item in it. Counting
# these instead of the real items understates a queue -- observed 2026-07-26:
# backlog/ reported "1 item" (INDEX.md) while backlog/items/ held 7, including
# release blockers. INDEX.md says so itself: "Do not hand-edit -- this file is
# a derived view; the canonical truth is the items in items/."
_DERIVED_INDEX_NAMES = {"INDEX.md", "README.md", "BACKLOG.md"}
# Terminal subdirectories: their contents are closed, not open work.
_CLOSED_SUBDIRS = {"resolved", "archive", "done", "closed", "_archive"}


def _queue_items(directory: Path) -> list[str]:
    """Every OPEN item in a queue -- full count, no silent cap.

    Two bugs this replaces (both observed 2026-07-26, both silent):
      * a `limit=5` default truncated the LIST *and* the COUNT, so a followup
        queue of 8 reported "5 items" and dropped three `judgment-owed-*`
        entries -- unpaid independent-auditor debt, exactly what a handoff
        exists to carry forward.
      * only top-level `*.md` was read, so `backlog/` (canonical items live in
        `backlog/items/`) reported its derived INDEX.md as the single item.

    Recurses one level so `<queue>/items/*.md` is found, skips derived indexes
    and closed subdirectories. Returns titles; the caller counts what it gets.
    """
    if not directory.exists():
        return []
    canonical = directory / "items"
    root = canonical if canonical.is_dir() else directory
    titles: list[str] = []
    for p in sorted(root.rglob("*.md")):
        if p.name in _DERIVED_INDEX_NAMES:
            continue
        if any(part in _CLOSED_SUBDIRS for part in p.relative_to(root).parts[:-1]):
            continue
        title = p.stem
        detail: list[str] = []
        try:
            for line in p.read_text(encoding="utf-8").splitlines()[:40]:
                stripped = line.strip()
                if title == p.stem and stripped.startswith("# "):
                    title = stripped[2:].strip()
                elif title == p.stem and stripped.startswith("title:"):
                    title = stripped.split(":", 1)[1].strip().strip('"\'')
                # Frontmatter fields that change whether an item is SAFE to
                # pick up. Every cold-read reviewer (Opus/Sonnet/Haiku,
                # 2026-07-26) named "I only get titles" as their top gap:
                # a bare "Judgment owed — bl-…-codex-299759" says nothing
                # about what is owed or whether it blocks.
                for key in ("status", "classify", "priority", "effort",
                            "judgment_verdict", "owed_layers", "blocked_by"):
                    if stripped.startswith(f"{key}:"):
                        val = stripped.split(":", 1)[1].strip().strip('"\'')
                        if val:
                            detail.append(f"{key}={val}")
        except OSError:
            pass
        suffix = f"  _({'; '.join(detail)})_" if detail else ""
        titles.append(f"{title}{suffix}")
    return titles


def _git_state(workdir: Path) -> dict:
    """Collect git branch, ahead/behind, last 8 commits. Never raises."""
    result: dict = {
        "branch": "unknown",
        "ahead_behind": "unknown",
        "recent_commits": [],
        "status_lines": [],
    }

    def _run(*args: str) -> str:
        # rstrip("\n"), never .strip(): `git status --short` encodes staged-vs-
        # worktree state in the first TWO columns, so a leading space is data.
        # .strip() ate it on the first line only, shifting that one line left by
        # one -- which read as ` M .build-loop/x` -> top-level `build-loop/`,
        # a directory that does not exist. Harmless while the blob was dumped
        # verbatim, wrong the moment anything parses it.
        try:
            return subprocess.check_output(
                list(args), cwd=str(workdir), stderr=subprocess.DEVNULL,
                text=True, timeout=10
            ).rstrip("\n")
        except Exception:
            return ""

    result["branch"] = _run("git", "rev-parse", "--abbrev-ref", "HEAD") or "unknown"

    ahead_behind_raw = _run("git", "status", "--porcelain=v2", "--branch")
    for line in ahead_behind_raw.splitlines():
        if line.startswith("# branch.ab"):
            parts = line.split()
            if len(parts) >= 4:
                result["ahead_behind"] = f"{parts[2]} {parts[3]}"
            break

    log_raw = _run("git", "log", "--oneline", "--no-decorate", "-8",
                   "--format=%h %s (%ar)")
    result["recent_commits"] = log_raw.splitlines() if log_raw else []

    status_raw = _run("git", "status", "--short")
    result["status_lines"] = status_raw.splitlines() if status_raw else []
    return result


# ---------------------------------------------------------------------------
# Working-tree rendering
# ---------------------------------------------------------------------------

# Cap on the per-file working-tree listing. Observed 2026-07-25 on atomize-ai:
# ~2,981 pre-existing dirty tooling files (.navgator/, .build-loop/, .bookmark/,
# .rally/, .betterer.results) made §4 Git State 2,999 of the document's 3,214
# lines -- 93%. North Star, Goal, Landmines and Resume Instructions sat past
# 3,000 lines of .navgator paths, so the handoff cost more context than it
# saved. That inverts the tool's purpose: a handoff exists for when context is
# scarce. Hand-collapsing that dump to a per-top-level-path table took it to
# 254 lines with no loss of decision-relevant content.
#
# This is a cap on ENUMERATION, not on information -- unlike the queue-count
# and intent.md truncation bugs this file records elsewhere. Every dirty file
# is still accounted for in the summary table, and `--full-git` restores the
# raw list.
_GIT_STATUS_CAP = 40


def _status_path(line: str) -> str:
    """Path out of a `git status --short` line: `XY path`, `R  old -> new`."""
    raw = line[3:] if len(line) > 3 else ""
    if " -> " in raw:
        raw = raw.split(" -> ", 1)[1]
    return raw.strip().strip('"')


def _top_level(line: str) -> str:
    head, sep, _ = _status_path(line).partition("/")
    return f"{head}/" if sep else "(repo root)"


def _status_mix(lines: list[str]) -> str:
    """`2,380 M, 9 ??` -- deleted and untracked read very differently."""
    counts: dict[str, int] = {}
    for line in lines:
        code = line[:2].strip() or "?"
        counts[code] = counts.get(code, 0) + 1
    ordered = sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))
    return ", ".join(f"{n:,} {code}" for code, n in ordered)


def _render_working_tree(status_lines: list[str], *, full: bool = False) -> str:
    """§4's working-tree block: full listing, or listing + summary table.

    Under the cap (or with `--full-git`) this is the raw `git status --short`
    output, unchanged. Over it, the listing is filled SMALLEST-GROUP-FIRST and
    the rest collapses to a count-by-top-level-path table.

    Smallest-first matters. `git status` sorts by path, so a naive head-40 on
    the motivating repo would have emitted 40 lines of `.betterer.results` and
    `.bookmark/` and cut every source edit -- the one part of the listing a
    resumer needs. A group of 2 dirty files is a signal; a group of 2,389 is
    tooling state whose row in the table says everything the enumeration would.
    """
    total = len(status_lines)
    if total == 0:
        return "### Working-tree status\n```\nclean\n```"

    if full or total <= _GIT_STATUS_CAP:
        body = "\n".join(status_lines)
        return f"### Working-tree status ({total:,} dirty)\n```\n{body}\n```"

    groups: dict[str, list[str]] = {}
    for line in status_lines:
        groups.setdefault(_top_level(line), []).append(line)

    listed: list[str] = []
    shown: set[str] = set()
    budget = _GIT_STATUS_CAP
    for key, lines in sorted(groups.items(), key=lambda kv: (len(kv[1]), kv[0])):
        if len(lines) > budget:
            break
        listed.extend(lines)
        shown.add(key)
        budget -= len(lines)

    out = [f"### Working-tree status ({total:,} dirty)", ""]
    out.append(
        f"> **Do not `git add -A` or `git add .` in this repo.** {total:,} files are "
        f"dirty — far more than one change touches, so a blanket stage would sweep "
        f"state you did not author into your commit. Stage the paths you changed, "
        f"by name."
    )
    out.append("")
    if listed:
        out.append(
            f"Listing the {len(listed):,} file(s) in the smallest groups — the ones "
            f"most likely to be real edits. Every other dirty file is counted in the "
            f"table below."
        )
        out.append("```")
        out.extend(listed)
        out.append("```")
    else:
        out.append(
            "No group is small enough to enumerate under the "
            f"{_GIT_STATUS_CAP}-path cap; all {total:,} files are summarized below."
        )
    out.append("")
    out.append("| Top-level path | Files | Status mix | Listed above |")
    out.append("|---|---:|---|---|")
    for key, lines in sorted(groups.items(), key=lambda kv: (-len(kv[1]), kv[0])):
        out.append(
            f"| `{key}` | {len(lines):,} | {_status_mix(lines)} | "
            f"{'all' if key in shown else '—'} |"
        )
    out.append("")
    out.append(
        f"Full per-file listing: re-run `scripts/handoff` with `--full-git` "
        f"(emits all {total:,} paths)."
    )
    return "\n".join(out)


# ---------------------------------------------------------------------------
# State helpers
# ---------------------------------------------------------------------------

def _phase_from_state(state: dict) -> str:
    """Phase, or an explicit statement that no run is active.

    A bare "unknown" printed above a checklist of all-`complete` phases reads
    as a broken state file (cold-read review, 2026-07-26: "I cannot tell if
    'unknown' means no active run or the state file is corrupt"). An empty
    `execution` block is the NORMAL resting state between runs, so say that.
    """
    ex = state.get("execution") or {}
    phase = ex.get("phase") or state.get("phase")
    if phase:
        return phase
    runs = state.get("runs") or []
    if runs:
        last = runs[-1]
        return (f"no run in progress — last run closed `{last.get('outcome', '?')}` "
                f"({last.get('run_id', 'unknown id')})")
    return "no run in progress — no run history recorded"


def _landmines(bl: Path, state: dict) -> list[str]:
    """Stale markers that mislead or misdirect a resumer's FIRST action.

    Added 2026-07-26 after a cold-read review found four traps that fire
    immediately on resume, none of which appeared in the handoff: a 45-day-
    stale `.current-run-id`, a `.push-hold` from a foreign run, an emptied
    `execution` block that made the doc's own verification step
    unfollowable, and top-level `state.json` keys describing a different
    build. Each is cheap to detect and expensive to hit.
    """
    out: list[str] = []
    runs = state.get("runs") or []
    current_run_id = (runs[-1].get("run_id") if runs else None)

    marker = bl / ".current-run-id"
    if marker.exists():
        try:
            recorded = marker.read_text(encoding="utf-8").strip()
            if recorded and current_run_id and recorded != current_run_id:
                out.append(
                    f"`.build-loop/.current-run-id` says `{recorded}`, but the newest "
                    f"run is `{current_run_id}`. Trust `runs[-1]`; the marker is stale."
                )
        except OSError:
            pass

    hold = bl / ".push-hold"
    if hold.exists():
        try:
            data = json.loads(hold.read_text(encoding="utf-8"))
            out.append(
                f"`.build-loop/.push-hold` is SET — reason: {data.get('reason', '?')!r}, "
                f"run_id: `{data.get('run_id', '?')}`, set_at: {data.get('set_at', '?')}. "
                f"Check whether it applies to you before pushing "
                f"(`python3 <build-loop>/scripts/push_hold.py --status --workdir .`)."
            )
        except (OSError, json.JSONDecodeError):
            out.append("`.build-loop/.push-hold` exists but is unreadable — inspect before pushing.")

    ex = state.get("execution") or {}
    if ex.get("crashed_at"):
        out.append(
            f"`state.json.execution` holds a crash marker from {ex['crashed_at']} "
            f"({ex.get('crash_signal', 'unknown signal')}). Confirm it belongs to the "
            f"current run before resuming from it."
        )

    if runs and runs[-1].get("reconstructed"):
        out.append(
            f"The newest `runs[]` entry is RECONSTRUCTED after the fact, not written by "
            f"the orchestrator that did the work. Notes: {runs[-1].get('notes', 'n/a')}"
        )

    # Top-level keys that describe a build other than the newest run.
    stale_top = [k for k in ("uiTarget", "wp_progress", "scopeAuditorStatus")
                 if state.get(k)]
    if stale_top and current_run_id:
        out.append(
            f"`state.json` top-level keys {', '.join('`'+k+'`' for k in stale_top)} may "
            f"describe an EARLIER build — only `runs[]` is known-current. Do not read "
            f"them as this run's context."
        )
    return out


def _checklist_from_state(state: dict) -> str:
    """Extract live checklist / phase progress from state.json."""
    ex = state.get("execution", {})
    checklist = ex.get("checklist", {})
    if checklist:
        return "\n".join(f"  - {k}: {v}" for k, v in checklist.items())

    # Fallback: last run phase summary
    runs = state.get("runs", [])
    if runs:
        last = runs[-1]
        phases = last.get("phases", {})
        goal = last.get("goal", "")
        lines = []
        if goal:
            lines.append(f"  Last run goal: {goal[:120]}")
        for ph, info in (phases or {}).items():
            if isinstance(info, dict):
                status = info.get("status") or info.get("outcome") or "?"
                lines.append(f"  - {ph}: {status}")
            else:
                lines.append(f"  - {ph}: {info}")
        if lines:
            return "\n".join(lines)

    phase = _phase_from_state(state)
    run_id = ex.get("run_id") or ex.get("build_loop_id")
    return f"  phase={phase}" + (f"  run_id={run_id}" if run_id else "")


def _run_summary(state: dict) -> str:
    runs = state.get("runs", [])
    if not runs:
        return "none"
    last = runs[-1]
    parts = []
    if last.get("run_id"):
        parts.append(f"run_id={last['run_id']}")
    if last.get("date"):
        parts.append(f"date={last['date']}")
    parts.append(f"outcome={last.get('outcome', '?')}")
    if last.get("goal"):
        parts.append(f'goal="{last["goal"][:100]}"')
    return " | ".join(parts) if parts else "unknown"


# ---------------------------------------------------------------------------
# Template
# ---------------------------------------------------------------------------

_TEMPLATE = """\
# Build-Loop Handoff — {ts}

## 1. North Star (intent)
{intent}

## 2. Current Goal
{goal}

## 3. Phase + Live Checklist
Current phase: **{phase}**

{checklist}

## 4. Git State
Branch: {branch}
Ahead/behind: {ahead_behind}

### Recent commits
{recent_commits}

{working_tree}

## 5. Queues

### followup/ ({followup_count} items)
{followup_items}

### backlog/ ({backlog_count} items)
{backlog_items}

### ux-queue/ ({ux_count} items)
{ux_items}

### issues/ ({issues_count} items)
{issues_items}

## 6. Gotchas / Lessons
{feedback}

## 7. Last Run Summary
{run_summary}

## 8. Landmines — read before your first action
{landmines}

## 9. Resume Instructions
1. Open the STABLE checkout (not a worktree): `cd {workdir}`
2. Load the `build-loop:build-loop` skill.
3. Share this document so the new session starts with full context.
4. Read §8 Landmines FIRST — those are the traps that fire on a first action.
5. Confirm nobody started a new run since this doc was written: the newest
   `runs[]` entry in `.build-loop/state.json` should still be `{last_run_id}`.
   (Use `resolve_run_identity(state, include_history=True)` from `rally_point.build_loop_id`; execution is
   empty between runs, and `.current-run-id` can be months stale.)
6. **There is no pre-assigned next task.** This doc reports state, not a plan.
   Pick from §5 Queues, or ask the owner. Nothing in §5 is authorized by
   default — `followup/` items in particular may carry unpaid audit debt
   (`judgment-owed-*`) that belongs to a different run.
7. {mid_execute_step}

---
*Generated by build-loop's `scripts/handoff` (lives in the build-loop repo, not
this one) — {ts}*
"""


def _section(items: list[str], fallback: str = "none") -> str:
    if not items:
        return fallback
    return "\n".join(f"- {t}" for t in items)


def _continuity(workdir: Path, selected: Path | None) -> dict | None:
    """Prefer an explicit sealed file. Never scan other sessions or inline private notes."""
    if selected is None:
        session = os.environ.get("CODEX_THREAD_ID") or os.environ.get("CLAUDE_SESSION_ID")
        if not session or not re.fullmatch(r"[A-Za-z0-9_-][A-Za-z0-9_.-]{0,127}", session):
            return None
        selected = workdir / ".bookmark" / "sessions" / session / "continuity.md"
    try:
        path = selected.resolve(strict=True)
        if not path.is_file() or selected.is_symlink() or path.suffix != ".md":
            return None
        data = path.read_bytes()
        if not data.strip() or _stale_marker(data.decode("utf-8")):
            return None
        digest = hashlib.sha256(data).hexdigest()
        if path.parent.name == "sealed" and path.stem != digest:
            return None
        return {"path": str(path), "sha256": digest}
    except (OSError, UnicodeError, RuntimeError):
        return None


def compose(workdir: Path, *, full_git: bool = False, continuity: Path | None = None) -> dict:
    """Read all sources, return {document, sources, errors}."""
    bl = workdir / ".build-loop"
    sources: list[str] = []
    errors: list[str] = []

    def _load_md(name: str) -> str:
        """Inline the WHOLE file. Truncation here is a correctness bug.

        Previously capped intent.md at 30 lines and goal.md at 20, with a
        "(truncated -- see .build-loop/<name>)" pointer. Both caps landed
        exactly on the load-bearing text: intent.md's cut fell immediately
        before `non_goals`, and goal.md's before `Open / held`. A cold-read
        review on 2026-07-26 scored the result 2/5 and could not answer "what
        must I NOT do" -- the answer was in the removed lines. Telling a
        resumer to go open the source file also defeats the point: a handoff
        that requires reading .build-loop/ is not a handoff.

        These files are hand-written run context, not logs; they are small.
        Completeness beats brevity here.
        """
        raw, err = _read_file(bl / name)
        if raw:
            sources.append(name)
            return raw
        if err and "not found" not in err:
            errors.append(err)
        return "n/a"

    intent = _load_md("intent.md")
    # WARN, do not fail closed: every other absent or unusable source in this
    # composer renders as an explicit "none"/"n/a" and the document still
    # gets written (module docstring: "never crash"). A resumer who cannot
    # get a handoff at all is worse off than one holding a handoff whose
    # §1 names the file to go fix. The marker text is surfaced instead of
    # the body so the reader can see WHY it was withheld.
    intent_stale = _stale_marker(intent) if intent != "n/a" else None
    if intent_stale:
        if "intent.md" in sources:
            sources.remove("intent.md")
        errors.append(
            f"intent.md carries a staleness marker ({intent_stale!r}); "
            "§1 North Star was NOT inherited"
        )
        intent = (
            "**WARN — `.build-loop/intent.md` is marked stale and was NOT "
            "inherited.**\n\n"
            f"Marker found in `.build-loop/intent.md`: `{intent_stale}`\n\n"
            "Do not treat this run as a continuation of whatever that file "
            "describes. Establish the north star from the current goal (§2), "
            "the live phase (§3) and the user, then rewrite "
            "`.build-loop/intent.md` before the next handoff."
        )
    goal = _load_md("goal.md")
    feedback = _load_md("feedback.md")

    state = _read_state(bl)
    if state:
        sources.append("state.json")

    phase = _phase_from_state(state)
    checklist = _checklist_from_state(state)
    run_summary = _run_summary(state)

    git = _git_state(workdir)
    recent_commits = "\n".join(f"  {c}" for c in git["recent_commits"]) or "  (none)"

    followup_titles = _queue_items(bl / "followup")
    backlog_titles = _queue_items(bl / "backlog")
    ux_titles = _queue_items(bl / "ux-queue")
    issues_titles = _queue_items(bl / "issues")
    if any([followup_titles, backlog_titles, ux_titles, issues_titles]):
        sources.append("queues")

    ts = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    document = _TEMPLATE.format(
        ts=ts,
        intent=intent,
        goal=goal,
        phase=phase,
        checklist=checklist,
        branch=git["branch"],
        ahead_behind=git["ahead_behind"],
        recent_commits=recent_commits,
        working_tree=_render_working_tree(git["status_lines"], full=full_git),
        followup_count=len(followup_titles),
        followup_items=_section(followup_titles),
        backlog_count=len(backlog_titles),
        backlog_items=_section(backlog_titles),
        ux_count=len(ux_titles),
        ux_items=_section(ux_titles),
        issues_count=len(issues_titles),
        issues_items=_section(issues_titles),
        feedback=feedback,
        run_summary=run_summary,
        landmines=_section(
            _landmines(bl, state),
            "None detected. (Checked: `.current-run-id` drift, `.push-hold`, "
            "a stale `execution` crash marker, a reconstructed run record, and "
            "top-level `state.json` keys describing an earlier build.)",
        ),
        last_run_id=((state.get("runs") or [{}])[-1].get("run_id") or "unknown"),
        # Don't print "if a run WAS mid-Execute, resume from the last chunk"
        # underneath a §3 that already states no run is in progress. A cold
        # reader (Opus, 2026-07-26) flagged the pair as a self-contradiction:
        # the doc asserts a state and then hedges it, and could not tell which
        # to believe. Emit the branch that actually applies.
        mid_execute_step=(
            "A run IS in progress — resume from the last committed chunk boundary, "
            "not from the start of the phase."
            if (state.get("execution") or {}).get("phase")
            else "No run is mid-Execute (see §3), so there is no chunk boundary to "
                 "resume from. Any new work starts a NEW run."
        ),
        workdir=str(workdir),
    )

    companion = _continuity(workdir, continuity)
    if companion:
        sources.append(companion["path"])
        message = (f"Verify and read [Full project continuity](<{companion['path']}>) before acting. "
                   f"SHA-256 `{companion['sha256']}`. Stop if it differs. "
                   "Check the scope and revision against current evidence.")
    else:
        message = ("**Incomplete handoff.** Supply the current project's full continuity document "
                   "with --continuity before transfer. Include the original plan, changes and reasons, "
                   "decisions, evidence, unknowns and ranked next steps.")
    title, _, body = document.partition("\n")
    document = f"{title}\n\n{message}\n{body}"
    return {"document": document, "sources": sources, "errors": errors, "ts": ts,
            "continuity": companion}


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def _remote_url_for(path: Path) -> str | None:
    """
    Best-effort browsable URL for a handoff that lives inside a git repo.

    WHY: a handoff is written so someone ELSE can pick the work up, and a local
    absolute path is useless to them — it names a file on one machine. The point
    of emitting it is that it can be opened, pasted into a ticket, or sent to a
    peer session on another host.

    Returns None whenever a real URL cannot be established. Deliberately never
    guesses: a wrong link sends the reader to a 404 or, worse, to a stale copy
    of a different file.
    """
    try:
        root = subprocess.run(
            ["git", "-C", str(path.parent), "rev-parse", "--show-toplevel"],
            capture_output=True, text=True, timeout=5, check=True,
        ).stdout.strip()
        remote = subprocess.run(
            ["git", "-C", root, "remote", "get-url", "origin"],
            capture_output=True, text=True, timeout=5, check=True,
        ).stdout.strip()
    except (subprocess.SubprocessError, OSError):
        return None

    # Branch resolution is NON-fatal on purpose. A repo with no commits yet has
    # an unborn HEAD and `rev-parse` fails; so does a detached checkout. Neither
    # means "no URL" — the remote and the path are both known — so fall back to
    # the default branch rather than losing the link over it.
    try:
        branch = subprocess.run(
            ["git", "-C", root, "rev-parse", "--abbrev-ref", "HEAD"],
            capture_output=True, text=True, timeout=5, check=True,
        ).stdout.strip()
    except (subprocess.SubprocessError, OSError):
        branch = ""
    if not branch or branch == "HEAD":
        branch = "main"
    if not root or not remote:
        return None

    # git@host:owner/repo.git  and  https://host/owner/repo.git  -> https://host/owner/repo
    m = re.match(r"^(?:git@([^:]+):|https?://(?:[^@]+@)?([^/]+)/)(.+?)(?:\.git)?$", remote)
    if not m:
        return None
    host = m.group(1) or m.group(2)
    slug = m.group(3)
    try:
        rel = path.resolve().relative_to(Path(root).resolve()).as_posix()
    except ValueError:
        return None

    if "github" in host:
        return f"https://{host}/{slug}/blob/{branch or 'main'}/{rel}"
    if "gitlab" in host:
        return f"https://{host}/{slug}/-/blob/{branch or 'main'}/{rel}"
    return None


def _is_pushed(path: Path) -> bool:
    """True when the file's current content exists on the tracked upstream.

    A URL for content that has not been pushed resolves to a 404 or to an older
    revision, so the caller is told which of the two it is getting.
    """
    try:
        root = subprocess.run(
            ["git", "-C", str(path.parent), "rev-parse", "--show-toplevel"],
            capture_output=True, text=True, timeout=5, check=True,
        ).stdout.strip()
        rel = path.resolve().relative_to(Path(root).resolve()).as_posix()
        # An UNTRACKED file must not read as pushed. `git diff @{u} -- <path>`
        # exits 0 for a path git has never seen — there is no diff to report —
        # so diffing alone reported a brand-new file as live and handed out a
        # URL that 404s. Confirm the upstream actually HAS the path first.
        known = subprocess.run(
            ["git", "-C", root, "cat-file", "-e", f"@{{u}}:{rel}"],
            capture_output=True, timeout=5,
        )
        if known.returncode != 0:
            return False
        diff = subprocess.run(
            ["git", "-C", root, "diff", "--quiet", "@{u}", "--", rel],
            capture_output=True, timeout=5,
        )
        return diff.returncode == 0
    except (subprocess.SubprocessError, OSError, ValueError):
        return False


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Compose a build-loop handoff document from .build-loop/ run state."
    )
    parser.add_argument("--workdir", type=Path, default=Path("."),
                        help="Repo root (default: cwd)")
    parser.add_argument("--output", type=Path, default=None,
                        help="Write handoff doc to this file (default: stdout)")
    parser.add_argument("--json", dest="json_out", action="store_true",
                        help="Emit JSON envelope: {document, sources, errors, ts}")
    parser.add_argument("--full-git", dest="full_git", action="store_true",
                        help=f"List every dirty path in §4 instead of capping the "
                             f"listing at {_GIT_STATUS_CAP} and summarizing the rest "
                             f"by top-level path")
    parser.add_argument("--continuity", type=Path, help="Exact full continuity Markdown file for this transfer")
    parser.add_argument("--require-continuity", action="store_true", help="Refuse an incomplete transfer")
    args = parser.parse_args()

    workdir = args.workdir.resolve()
    result = compose(workdir, full_git=args.full_git, continuity=args.continuity)
    if (args.output or args.require_continuity or args.continuity) and not result["continuity"]:
        parser.error("Missing, unreadable, stale or mismatched continuity document")
    if args.output and (args.output.resolve() == Path(result["continuity"]["path"]) or
                        (args.output.exists() and args.output.samefile(result["continuity"]["path"]))):
        parser.error("Output would overwrite the continuity document")

    if args.json_out:
        print(json.dumps(result, ensure_ascii=False))
        return

    doc = result["document"]
    if args.output:
        args.output.write_text(doc, encoding="utf-8")
        # ALWAYS surface a location the reader can act on. The absolute path is
        # for whoever is at this terminal; the URL is for everyone else, which
        # is the entire audience a handoff is written for.
        print(f"Handoff written to {args.output}", file=sys.stderr)
        url = _remote_url_for(args.output)
        if url:
            state = "live" if _is_pushed(args.output) else "NOT PUSHED YET — commit and push before sharing"
            print(f"  url: {url}", file=sys.stderr)
            print(f"  ({state})", file=sys.stderr)
        else:
            print(f"  url: none — {args.output.resolve().as_uri()} is local-only "
                  f"(no github/gitlab origin resolved for this path)", file=sys.stderr)
        if result["errors"]:
            print(f"Warnings: {'; '.join(result['errors'])}", file=sys.stderr)
    else:
        print(doc)
        if result["errors"]:
            print(f"\n<!-- warnings: {'; '.join(result['errors'])} -->", file=sys.stderr)


if __name__ == "__main__":
    main()
