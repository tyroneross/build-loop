---
name: agent-rally-point
description: "Use when coordinating build-loop with peer coding agents, checking Rally Point presence/inbox state, posting handoffs or feedback, validating the embedded Rally Point boundary, or changing the future agent-rally-point spin-out surface."
user-invocable: false
---

<!-- SPDX-FileCopyrightText: 2025-2026 Tyrone Ross, Jr <46267523+tyroneross@users.noreply.github.com> | SPDX-License-Identifier: Apache-2.0 -->

# Agent Rally Point

Build-loop ships a native embedded `agent-rally-point` capability while the
standalone repo matures. Treat it as a mini-plugin inside build-loop: keep the
substrate logic, docs, tests, and thin build-loop adapters grouped so spin-out
is mechanical later.

## RossLabs project continuity

Every work transfer includes the full project record. Before handing off, refresh private `continuity.md` beside the session or run handoff. Preserve the original plan and purpose, changes and reasons, creative and technical decisions, constraints, dated evidence, completed and in-flight work, unstarted priorities, unknowns and why, and the next authorized action with checks and stop conditions. Separate validation, commit, push and deployment. Exclude secrets.

Link the exact record and SHA-256 in the short packet or use Bookmark's paired seal. Use the verified parent record plus a scoped update for worker returns. When storage differs, include the authorized content inline or use an accessible private copy. Never publish it automatically. The receiver verifies both records and current ownership before acting. Mark missing or mismatched context incomplete. Never substitute a different session.

## Native Surface

| Purpose | Path |
|---|---|
| Substrate package | `${CLAUDE_PLUGIN_ROOT}/scripts/rally_point/` |
| Host-neutral CLI | `${CLAUDE_PLUGIN_ROOT}/scripts/agent_rally.py` |
| Slash command | `${CLAUDE_PLUGIN_ROOT}/commands/rally-point.md` |
| Hook adapters | `${CLAUDE_PLUGIN_ROOT}/hooks/session-start-rally-point.sh`, `${CLAUDE_PLUGIN_ROOT}/hooks/pre-edit-rally-point.sh` |
| Build-loop adapters | `${CLAUDE_PLUGIN_ROOT}/scripts/coordination_status.py`, `${CLAUDE_PLUGIN_ROOT}/scripts/coordination_rally.py`, `${CLAUDE_PLUGIN_ROOT}/scripts/coordination_bootstrap.py` |
| Boundary manifest | `${CLAUDE_PLUGIN_ROOT}/scripts/rally_point/plugin_boundary.json` |

## Required Orchestrator Contract

At the Phase 1 preamble, before the first Rally Point write, the orchestrator
must generate or resume the durable run identity:

```python
from scripts.rally_point.build_loop_id import generate_or_resume

execution = generate_or_resume(
    workdir=Path.cwd(),
    tool="<tool-id>",
    session_id="<session-id>",
)
```

`session_id` is the ephemeral host session. `run_id` is caller-chosen legacy
provenance. `build_loop_id` is the durable human-visible run identity and is
surfaced on Rally Point records as top-level `build_loop_id` and
`build_loop_run_label`.

## Operating Rules

- Resolve the channel through `scripts/rally_point/discovery_bridge.py` or
  `scripts/agent_rally.py where`; do not hardcode legacy channel roots.
- Write cross-session events through `scripts/rally_point/post.py::post()`;
  do not append directly to `changes.jsonl`.
- Correct a wrong fact by appending a retraction (`agent_rally.py retract`),
  never by editing the log. See "Retracting a wrong fact" below.
- Keep `build_loop_id` separate from `producer_metadata`.
- Keep substrate files independent from build-loop memory/orchestration
  internals. If a build-loop-specific integration is needed, put it in a thin
  adapter named in `plugin_boundary.json`.
- Use stable tool ids: `claude_code`, `codex`, `cursor`, `gemini`, or another
  lowercase id agreed by the adapter.
- When the work produces a handoff or retrospective **document**, post its
  **absolute** path (`rally say handoff ... --evidence "file:/abs/path"`) and
  state that same path in the terminal reply. A receiver runs in a different
  working directory, so a relative path resolves to nothing or to the wrong
  file, and a retrospective written to the memory store is unreachable from the
  repo unless its path is said out loud. Post first, then go on writing; the
  post needs no reading and nothing should delay it. The common failure is not
  a thin handoff, it is a thorough one nobody located.

## Commands

```bash
python3 ${CLAUDE_PLUGIN_ROOT}/scripts/agent_rally.py status --workdir "$PWD" --session-id "$SESSION_ID" --json
python3 ${CLAUDE_PLUGIN_ROOT}/scripts/agent_rally.py heartbeat --workdir "$PWD" --session-id "$SESSION_ID" --task-ref "$TASK_REF" --progress "still working" --json
python3 ${CLAUDE_PLUGIN_ROOT}/scripts/agent_rally.py ack-inbox --workdir "$PWD" --session-id "$SESSION_ID" --tool "$TOOL_ID" --json
python3 ${CLAUDE_PLUGIN_ROOT}/scripts/agent_rally.py boundary --repo "${CLAUDE_PLUGIN_ROOT}" --check --json
python3 ${CLAUDE_PLUGIN_ROOT}/scripts/rally_point/boundary.py --repo "${CLAUDE_PLUGIN_ROOT}" --check --json
```

Use `/agent-rally-point status` for the same sensor from Claude Code.
Status/watch envelopes include `inbox_latest_messages`, a compact doorbell
preview for the newest unread direct/broadcast inbox records. Counts are
session-ack aware; read `inbox/<tool>.jsonl` or `inbox/all.jsonl` before acting
on a full message, then run `ack-inbox` after handling it. Ack cursors live
under `inbox/.acks/` and never rewrite the append-only inbox payloads.

## Retracting a wrong fact

The ledger is append-only, so a posted fact is never edited or deleted. Withdraw
one by appending a **retraction** that names its `event_id` — the `[fact_...]`
id shown in `rally room`:

```bash
python3 ${CLAUDE_PLUGIN_ROOT}/scripts/agent_rally.py retract \
  --workdir "$PWD" --session-id "$SESSION_ID" --tool "$TOOL_ID" \
  --fact fact_f4c9_18c99988bcb40648 \
  --reason "wrong sha — read from a stale worktree" \
  --superseded-by fact_a1b2_0f3e4d5c6b7a8901   # optional: the corrected fact
```

From then on every build-loop read path drops the withdrawn fact and keeps the
retraction, so peers see the correction instead of the bad claim. `--superseded-by`
is optional: use it when a corrected fact replaces the retracted one, omit it when
the fact was simply wrong.

Guardrails: an unknown `--fact` id exits 1 rather than posting a retraction that
neutralizes nothing (`--force` overrides, for a fact in a store build-loop cannot
read back); a second retraction of the same fact exits 1 as `retract-noop`; and
retracting a retraction is refused, because that would erase the correction trail
— post a new corrective fact instead.

Limits worth knowing before you rely on it:

- **Resolution is build-loop-side.** `rally room` is the Rust binary and does not
  yet honor retractions, so a retracted fact still appears there (as does the
  retraction next to it). Native `rally retract` is filed against the
  `agent-rally-point` repo.
- **A fact a peer already read cannot be un-read.** A retraction arriving in a
  later poll surfaces as its own record; it cannot reach back into context a peer
  already consumed.
- **Pre-`fact.v1` records carry no `event_id`** and therefore cannot be targeted.

## Task Heartbeat — still on the claimed task

Presence is process liveness: it tells peers this session can still write to
the channel. Task heartbeat is work liveness: it tells peers whether the
session is still on the claimed task, what changed since the last check-in,
what evidence exists, and when the next check-in is due.

For long-running tasks, write a heartbeat at task start and then at least every
10 minutes:

```bash
python3 ${CLAUDE_PLUGIN_ROOT}/scripts/agent_rally.py heartbeat \
  --workdir "$PWD" \
  --session-id "$SESSION_ID" \
  --tool "$TOOL_ID" \
  --model "$MODEL" \
  --run-id "$RUN_ID" \
  --task-ref "$TASK_REF" \
  --status running \
  --progress "short update since last check-in" \
  --evidence "files/tests/commit-or-handoff-ids" \
  --json
```

Then pass the same `--task-ref` to `status` or `watch`. Health can be
`current`, `stale_check_in`, `wrong_task`, `missing`, `drift_risk`, `blocked`,
or `needs_attention`. `blocked` and `needs_attention` make status report
`blocked`; stale, missing, wrong-task, and drift-risk states report `warn`.

## Roster — who is running, where, doing what, with how many subagents

`roster` answers the cross-channel "who's live right now" question in one
command. It walks **every** `<apps_root>/*/sessions/*.json` (all repos at
once), keeps sessions whose `last_seen` is within the stale window, and
builds a parent/child tree from each record's `parent` link plus the
self-reported `spawned` fan-out.

```bash
python3 ${CLAUDE_PLUGIN_ROOT}/scripts/agent_rally.py roster              # live tree, all channels
python3 ${CLAUDE_PLUGIN_ROOT}/scripts/agent_rally.py roster --app ptyd   # one channel
python3 ${CLAUDE_PLUGIN_ROOT}/scripts/agent_rally.py roster --json       # structured (array of agent objects w/ children + spawned)
python3 ${CLAUDE_PLUGIN_ROOT}/scripts/agent_rally.py roster --stale-secs 300 --all   # widen window, keep stale
python3 ${CLAUDE_PLUGIN_ROOT}/scripts/agent_rally.py roster --watch 5    # re-render every 5s
```

Each row: `session_id · app · host:cwd · tool/model · task · last-seen(age) ·
subagents (Σtotal by-type + live nested count)`. Children that posted their
own presence nest under the parent; subagents that did not post presence are
reflected by the parent's `spawned` totals.

### Convention — populate the roster on every presence write

So the roster is useful, agents **must** enrich their `presence` calls. These
fields are additive and backward-compatible (existing callers keep working):

```bash
python3 ${CLAUDE_PLUGIN_ROOT}/scripts/agent_rally.py presence \
  --session-id "$SESSION_ID" --tool claude_code --model opus \
  --cwd "$PWD" \
  --task "what this agent is actually doing right now" \
  --parent "$SPAWNING_SESSION_ID" \
  --spawned "coder:2,workflow:21,independent-auditor:1"
```

- `--cwd` / `--pid` / `--host` — where it runs (default cwd / this pid / this host).
- `--task` — fuller free text (falls back to `--phase` for display).
- `--parent <session_id>` — links a subagent to its spawning agent; omit for top-level.
- `--spawned <type:count,…>` — the fan-out an agent self-reports.
- Every `presence` call rewrites `last_seen`; re-post periodically so the
  agent stays in the live window (default 120s). Presence is not task
  heartbeat; use `agent_rally.py heartbeat` for long-running task check-ins.

Top-level orchestrators should post `--spawned` reflecting their dispatched
subagents; each dispatched subagent that can post should set `--parent` to the
orchestrator's `session_id`.


## Working outside Easy Terminal

Use Rally Point as the alternate when an authorized operation requires an attested
session and the current host is outside an Easy Terminal pane. First inspect the
actual environment and the installed `rally run --help`; an existing, genuine
Rally-managed session may already be sufficient. A `--tool` label, presence post,
or session-registration receipt alone does not attest the calling process. Never
export invented `RALLY_TOOL_ID` or `EASY_TERMINAL_PANE_ID` values, borrow another
session's identity, or disable a guard to get past an unknown-caller refusal.

Launch a bounded helper through native Rally, which supplies its child's identity.
This is an alternate host, not additional authority: retain the original task's
scope, repository ownership checks, approval boundaries and normal gates.

```sh
# Replace both placeholders with a unique name and a reviewed absolute script path.
# Run from the intended repository; inspect the selected executable and cwd.
rally run other --backend tmux --no-worktree --name <unique-helper> \
  --command-json '["python3","/absolute/path/to/helper.py"]' --dry-run --json
# After checking the plan, repeat the same command without --dry-run.
```

Use an already available supported backend. If `ptyd-strict` reports no live Rally
daemon/binary, an installed `tmux` backend is an alternative; do not install or
restart the owner's app or daemon just to obtain identity. `--command-json` uses
the interactive lifecycle and cannot be combined with `--task`. With
`--no-worktree`, the launcher can select the canonical repository root even when
invoked from a worktree: set each helper subprocess's cwd explicitly. Do not use
`tmux send-keys` to address existing Easy Terminal agent panes.

For Easy Terminal merge operations, the helper must:

1. Record the identity supplied by Rally and verify the intended repository,
   candidate branch, exact candidate SHA and reviewed main SHA before mutation.
   Stop on unexpected drift or tracked edits; preserve unrelated untracked files.
2. Submit only that candidate with `et merge submit --branch <branch> --sha <sha>
   --tests "<exact results>"`, then use `et merge next --branch <branch>` if landing
   is authorized. Preserve the default full gate, ownership check and operation
   lock. Missing host identity is not a reason to use `ET_MAIN_OVERRIDE`.
3. Save command exit codes, logs and a final result outside disposable build
   output. Wait for the running operation through an attached/event-driven waiter;
   do not start a duplicate helper because the gate is slow. On a partial failure,
   inspect queue/ref state before any retry.
4. Let the helper exit and verify its completion. Independently check the landed
   candidate's ancestry and queue removal from the parent. Submission readiness,
   a launch receipt or a Rally handoff does not prove a merge. Push and installation
   remain separate actions requiring their own scope and procedures.

If no supported backend is available, record that concrete availability failure
and retain the candidate and evidence. Do not fabricate attestation or require a
host restart before checking this alternate.

## Validation

```bash
uv run pytest scripts/test_build_loop_id.py scripts/rally_point/test_boundary.py scripts/rally_point/test_orchestrator_contract.py scripts/test_agent_rally_roster.py scripts/test_agent_rally_status.py
python3 scripts/agent_rally.py boundary --repo "$PWD" --check --json
```

## Spin-Out Rule

When extracting to the standalone plugin, copy the namespaced substrate,
skill, command, hooks, tests, and docs named in `plugin_boundary.json`.
Build-loop should then keep only the thin adapters that call the standalone
package.

## Joining a team

Source of truth: the "Joining a team" section of easy-terminal's `AGENTS.md` (easy-terminal is not publicly available; this summary is the public reference) (contract evidence: `docs/verification/team-muse-coordination-2026-09-20.md` in easy-terminal). Summary only; follow the source on conflict.

When launch instructions name a shared team memory directory:
1. Read `team-memory.json` first. Missing file, digest mismatch vs your instructions, or a listed file missing (stale/missing memory) -> write an `abstain` receipt and do not start work. Never guess to fill gaps.
2. Else load `CHARTER.md` (if listed) and `project.md`, then write your own receipt JSON to the exact `receipts/<token>.json` path given (one-time token), with the capability ids from the instructions.
3. Clear each rally obligation addressed to you with your own `rally say receipt --tool <you> --ref <event>`.
4. Report status up as a NEW handoff: `rally say handoff --to <coordinator> --evidence directive:<event>` (not `--ref`); blockers via `rally say blocker --to <coordinator> --severity high`.
5. Lead: claim rally lead before issuing any directive.
