---
name: auto-finding-capture
description: Passively capture a concrete, severity-labeled finding or issue into the backlog, in real time. Fires automatically whenever an agent, audit, or critic surfaces one — never gated behind a user selection. Not for decisions (use `auto-decision-capture`) or for a judgement call the agent made without asking, which is not a defect and does not belong in the backlog (use `silent-assumptions`).
user-invocable: false
when_to_use: |
  - Any agent/audit/critic states a concrete, severity-labeled issue in the session
  - A dispatched ad-hoc audit (Codex, NavGator, a security pass) returns findings in conversation
  - You are about to ask the user "which of these should I add to the backlog?" — DON'T; capture is automatic
  - You need to know where session findings persist and how they dedup
namespace: >-
  .build-loop/backlog/  (review-queue overflow: .build-loop/proposals/)
companion_scripts:
  - scripts/scan_findings/__main__.py — Stop-hook deterministic findings sweep
  - scripts/scan_findings/detect.py — detector (severity-label + structured-JSON extraction) + noise gates
  - scripts/scan_findings/cleanup.py — one-time cleanup of already-filed sweep noise (dry-run default)
  - scripts/backlog.py — the single writer (new/sync/list); mirrors to build-loop-memory on sync
  - scripts/review_finding_gate.py — canonical severity taxonomy (SEVERITY_MAP), reused for normalization
---

<!-- SPDX-FileCopyrightText: 2025-2026 Tyrone Ross, Jr <46267523+tyroneross@users.noreply.github.com> | SPDX-License-Identifier: Apache-2.0 -->

# auto-finding-capture — clearly-identified findings land in the backlog by DEFAULT

A clearly-identified finding is durable work. The user should never have to
remember to add it, and should never be asked to select which findings to keep.
Whenever ANY agent, audit, or critic surfaces a concrete issue in a session —
build-loop's own in-run reviewers OR an ad-hoc audit dispatched from a plain
terminal (Codex, NavGator, a one-off security pass) — that finding is captured
to the backlog automatically at session end.

## Standing rule (binding)

**Do not gate an identified issue behind a user selection.** If an agent or
critic has stated a concrete, severity-labeled finding, it is captured — full
stop. Asking "which of these should I add to the backlog?" is the workflow
violation this skill exists to remove. Surface findings in conversation AND let
them persist; the two are not in tension. The user can always drop a backlog
item later (`status: dropped` + `backlog.py sync`); they cannot recover a
finding that was never written down.

This mirrors the analogous DEFAULT-ON behavior for DECISIONS
(`auto-decision-capture` + `scan_transcript_for_decisions.py`) and for
CORRECTIONS/LESSONS (`scan_corrections`). Findings are the third lane.

## How it works — deterministic Stop-hook sweep

The Stop hook in `hooks/hooks.json` runs `python3 -m scan_findings` against
`$CLAUDE_TRANSCRIPT_PATH` at session end. It is **deterministic (zero-LLM)** —
pure regex + JSON parsing, no Ollama dependency — so it fails open with no model
installed. It scans the agent-authored surface of the transcript: host-assistant
text blocks AND `tool_result` blocks (where a dispatched sub-agent's condensed
return lands). It does NOT reach a sub-agent's isolated internal transcript —
only what surfaces in the session, which is exactly the gap this closes (ad-hoc
audits report their findings into the conversation).

### What counts as a clearly-identified finding (high precision over recall)

| Signal | Example | Route |
|---|---|---|
| **Structured findings JSON** (recognized severity) | `{"findings":[{"severity":"high","title":"Token logged in plaintext"}]}` | **backlog** |
| **Prose severity label** (UPPERCASE) + concrete clause | `HIGH: verify-install.yml interpolates dispatch input into shell — command injection` | **backlog** |
| **Explicit `severity:` field** + clause | `severity: medium — cache key collides across tenants` | **backlog** |
| Structured finding with **absent/unknown severity** | `{"severity":"banana","title":"..."}` | **review queue** |
| Prose **finding keyword / Bug:/Issue: prefix**, NO severity | `I suspect a race condition in the worker pool` | **review queue** |
| Anything else (questions, "low latency" prose, hedges) | `Is this high risk?` | ignored |

Routing is MECE: a **recognized severity** → backlog; a **finding signal without
a recognized severity** → `.build-loop/proposals/` for human triage; **neither**
→ ignored. A false backlog item is worse than a missed one, so anything short of
an asserted severity goes to the review queue, never straight to the backlog.

### Backlog mapping

Findings are written through `backlog.py new` (the single, host-agnostic writer
— never by hand), with:

- `--type fix`, `--area audit`
- `--priority` from severity: critical→P0, high→P1, medium→P2, low→P3
- `--provenance-source auto-finding-sweep[:<agent>]` — marks the auto-sweep and
  the originating agent where detectable (e.g. `auto-finding-sweep:security-reviewer`)
- `--provenance-ref finding-hash:<hash>` — the cross-session dedup key

### Noise gates

Two precision gates run in `detect._candidates_from_block` before a candidate
is ever routed — a rejected candidate is not emitted at all (neither backlog
nor review):

- **Enum/rubric template** — a title that IS a severity rubric fragment
  rather than a stated finding: opens with a severity token followed by an
  enum separator (`high, medium, or low`, `high|medium|low). See ...`), starts
  with `to <severity>` (`to Critical`), or has 2+ distinct severity tokens
  joined by `|`/`/` anywhere (`/ High / Medium / Low`).
- **Too short** — fewer than `MIN_TITLE_WORDS` (4) whitespace-separated words
  (`coordination:ack`, `role:lead`).

A **critical** severity additionally requires a concrete locator (inline code
or a file path with an extension) in the title or evidence to keep its P0
priority; without one it is downgraded to P1 — an unlocatable "critical"
claim is exactly the shape of rubric noise, not a pinpointed defect.

### Repo routing

The sweep files into the session's own repo only. When every absolute path a
finding cites belongs to another git repo, the finding is skipped, counted
(`skipped_other_repo` in the log line and in `--print-json`), and recorded once
in full in the session repo's primary checkout, `.build-loop/skipped-findings/records.jsonl`
(text, cited paths, owning repo, severity, session, time). If that write fails,
the full finding goes to the log as `NOT RECORDED`, counts as
`skip_record_failed`, and is retried on the next sweep. It is never written to the other repo: this is a background
writer, and work for another repo goes to the Operations Center queue
(`references/keep-going-policy.md`). Linked worktrees and symlinked names count
as their primary repo. A finding that also cites the session repo or one of its
submodules, cites only relative paths, or cites paths in no known repo is filed
as usual, as is everything from a session outside any git repo. Installed tools
(Homebrew, `site-packages`, `.pyenv`, `node_modules`) count as no known repo.

### Dedup (idempotent)

Each finding carries a stable `finding-hash` = sha1 of its severity-stripped
normalized clause. Before writing, the sweep loads every existing backlog item
(active + archived) and review proposal and collects their hashes + normalized
titles. A candidate is skipped when its hash already exists OR its normalized
title equals an existing open item's title. Re-running the sweep on the same
transcript creates nothing new. The same finding re-stated at a different
severity (or re-swept on a later Stop) hashes identically and is deduped.

## Hook safety contract

Non-blocking, fail-open, identical guardrails to the decision sweep:

- any error logs and exits 0 (the hook backgrounds with `nohup … &; printf '{}'`)
- `.build-loop/.no-capture` (per-session opt-out) → clean exit 0
- single-flight `fcntl.flock` on `/tmp/build-loop-findings-scan.lock`
- wall-clock budget `SCAN_FINDINGS_BUDGET_S` (default 15s); partial completion is
  safe (each backlog write is its own atomic `backlog.py new` process)
- durable log at `${XDG_STATE_HOME:-~/.local/state}/build-loop/findings-scan.log`

## Manual run

```bash
# What the Stop hook runs (PYTHONPATH lets `-m scan_findings` resolve):
PYTHONPATH=scripts python3 -m scan_findings \
  --workdir "$PWD" --transcript "$CLAUDE_TRANSCRIPT_PATH" --print-json
```

`--print-json` reports `{candidates, backlog, review, skipped_dup, skipped_other_repo, skip_record_failed}`. After a
sweep, `python3 scripts/backlog.py sync --repo .` refreshes the INDEX and mirrors
the new items into `build-loop-memory/projects/<slug>/backlog/`.

## One-time cleanup

The noise gates above only stop NEW junk; `scan_findings/cleanup.py` closes
junk already filed by an earlier sweep (rubric fragments, near-duplicate
restatements) — open items whose `provenance.source` starts with
`auto-finding-sweep` only. Default is a dry run; nothing is written without
`--apply`. Closed items get `status: dropped` + a `## Waived` body section, then
one `backlog.py sync` per repo archives them.

```bash
# Report what would close, for one or more repos.
PYTHONPATH=scripts python3 -m scan_findings.cleanup --repo . --json

# Actually close junk + superseded duplicates.
PYTHONPATH=scripts python3 -m scan_findings.cleanup --repo . --apply
```

## Deferred (NOT built)

An LLM-judged extraction path (for findings stated without a severity label or a
finding keyword) is a possible future extension. v1 is deterministic-only by
design: it satisfies the acceptance contract, adds no dependency, and keeps
precision high. Add the LLM path only against a named, observed miss in this repo.

## The decision-surface family — one core, several variants

Four skills share one job: put a set of calls in front of the user and capture a
ruling. They differ only in the KIND of call, so they share a core rather than
forking one — the variant registry (`scripts/decision_surface.py`), the
interactive page and its save/self-publish plumbing
(`skills/decision-queue/assets/template.html`), and the durable writer
(`scripts/write_decision/__main__.py`). **Adding a variant is a registry entry,
never a fork of the core.**

**Choose by the question the user is actually asking, never by name.** An agent
that picks on name alone reaches for the one it already knows and rebuilds
something that exists.

| Member | Answers | Layer | Does work stop? |
|---|---|---|---|
| [`silent-assumptions`](../silent-assumptions/SKILL.md) | "What did you decide without me?" | surface | No — work continued under your default |
| [`decision-queue`](../decision-queue/SKILL.md) | "What is waiting on me?" | surface | Yes — work has stopped |
| [`auto-decision-capture`](../auto-decision-capture/SKILL.md) | "What did we already settle, and where is it written down?" | capture | No — fires passively |
| [`auto-finding-capture`](../auto-finding-capture/SKILL.md) | "What concrete issues has anyone surfaced?" | capture | No — fires passively |

`python3 scripts/decision_surface.py` prints this table (`--json` for machines).
The registry is the one place a member is declared; this table is its prose
mirror and must match it.

**You are here: `auto-finding-capture`.** Reach for `silent-assumptions` when the thing to surface is a judgement call YOU made rather than a defect you found; a silent assumption is not a finding and does not belong in the backlog.
