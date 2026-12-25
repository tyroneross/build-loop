<!-- SPDX-FileCopyrightText: 2025-2026 Tyrone Ross, Jr <46267523+tyroneross@users.noreply.github.com> | SPDX-License-Identifier: Apache-2.0 -->

# Phase 6: Learn (full protocol)

Use [matched quality evidence](../../../docs/plans/2026-11-16-quality-first-workflows.md) for new experiments. Preserve failures and cost. A single failure can reject a universal claim. A small successful pilot cannot establish population reliability. Review candidates require independent judgment.

> Loaded from `skills/build-loop/SKILL.md` summary. Contains the full Learn phase: pattern detection, experimental skill drafting, and sample review sweep.

## Phase 6: Learn — Cross-Build Pattern Detection (mandatory; always runs and always reports)

**One executable path:** `python3 scripts/learn/__main__.py run --workdir "$PWD" --run-id <recorded-run-id> --source review-g --json`. It writes `.build-loop/learn/<run-id>.json`, updates `runs[].learn`, and returns durable `work_orders[]` for agent-only drafting/review. Dispatch those roles and attach results with the CLI's `attest` command. `status: complete` is the only completed Phase 6 state.

**Goal**: detect recurring patterns across recent runs, auto-draft experimental skills/agents to address them, surface them for keep/remove decisions. Closes the loop between "build N times" and "build N+1 is faster because we learned."

**Load the `build-loop:self-improve` skill for the full protocol.** (Skill keeps its existing name for backward compatibility; this phase was named "Self-Improvement Review" in v0.2.0 — renamed here to avoid collision with Phase 4 Review.)

**Mandatory contract (v0.39.0+).** Every Phase 6 runs the deterministic detector and consolidation stages, persists their receipt, and emits its `learn_line` in Review-G. This path uses no LLM when nothing crosses threshold. Sonnet drafting and promotion review stay conditional and appear as explicit work orders. Also user-invokable via `/build-loop:self-improve` after recording a manual run id.

Quick flow:

1. **Run** — the executable runner reads four bounded sources: `runs[]`, retro enforce-candidates, learning objects, and tool traces. It consolidates memory, detects and deduplicates patterns, caps new work at two, and performs the sample sweep.
2. **Read** — no patterns means no agent dispatch. Agent-only work appears in `work_orders[]` with the exact role and payload.
3. **Dispatch** — call only returned roles. Architects draft experimental skills or agents. Implementers realize enforcement specifications. Promotion reviewers judge drafted or sample-eligible artifacts.
4. **Attest** — attach repository-relative artifacts and reviewer verdicts with the CLI. Pending or failed work keeps Phase 6 open.
5. **Close** — emit `learn_line`, enforce `run_close_lint.py --require-learn`, and leave promotion to an explicit promote request through `/build-loop:run` and user confirmation.

**Decision update before closeout:** Reconcile the plan's `## Decision History` update action with what the run actually decided. For a substantive product, design, or architecture choice, append an evidence-backed entry to the private local running log with `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/decision_log.py" --workdir "$PWD" --run-id "<run-id>" --title "..." --decision "..." --rationale "..." --status decided --evidence "<source>"` (add `--supersedes "<prior heading>"` when reversing one). Set status to `executed` only after implementation is verified, or `deferred` when the choice is postponed. This writer is atomic, idempotent, and preserves old entries. Record a newly discovered decision even if the plan initially said `Update: none`, and correct the plan disposition and rerun `plan_verify.py --run-id`. If no decision was made, run `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/decision_log.py" --workdir "$PWD" --run-id "<run-id>" --none-reason "<why>"`; do not manufacture an entry. Both paths write a per-run receipt. Final `run_close_lint.py --require-learn` checks the matching Phase 1 packet, verified plan action, and decision update receipt. For decisions that also belong in cross-run canonical memory, use `skills/knowledge/SKILL.md` and link its returned file in the local entry. Never copy private decision text into tracked source or a Git commit message.

Pass `--impacted-file "<path>"` once per affected file when recording a decision;
for a planning choice with no file yet, omit it and keep status `decided`.

**Always-run + report gating (v0.30.0)**

Phase 6 has NO "skip entirely" condition. Three outcome states cover every run:

| State | Trigger | What runs | Review-G `## Learn` line |
|---|---|---|---|
| **Accruing** | `runs[] < 3` | Detector + consolidation only (no Sonnet draft) | `Learn: accruing (N/3 runs)` |
| **Deferred** | debug-only (`closeout: false` in dispatch envelope) OR budget-exhausted (`budget_check` envelope `action == "finalize_and_stop"` at Phase 6 entry) | Detector + consolidation; write `.build-loop/proposals/learn-deferred-<run-id>.md` marker with `{reason, runs_count, budget_action}`; skip Sonnet draft + Opus signoff | `Learn: deferred — <reason>` |
| **Full** | `runs[] >= 3` AND detector returned a pattern AND not deferred | Detector + consolidation + Sonnet draft + Opus signoff + sample sweep | `Learn: <N> patterns drafted` (or `Learn: 0 patterns above threshold (N runs scanned)` when detector returned nothing) |

**Deprecated escape hatch (migration no-op).** `.build-loop/config.json.autoSelfImprove: false` is no longer honored. It is read for migration safety: when present and `false`, the orchestrator appends a one-line `state.json.warnings[]` entry (`"autoSelfImprove: false is deprecated; ignored (migration no-op)"`) and proceeds as if the key were absent. Old user configs do not error. Remove the key at your convenience.

**User control (unchanged safety boundary)**:
- Remove any artifact: `rm -rf .build-loop/skills/experimental/<name>/` or `active/<name>/`
- Block re-promotion of a name: add it to `.build-loop/skills/.demoted`
- Inspect tracking: `cat .build-loop/experiments/<name>.jsonl`
- Promotion to `active/` STILL requires an explicit promote request for `<name>` through `/build-loop:run` (decision-3 safety boundary preserved — auto-promote of unreviewed drafts never happens).
- Auto-promote defaults to OFF — set `"autoPromote": true` to enable (requires effective sample ≥ 8).

**The A/B metric a production run records.** Each `applied` row in `.build-loop/experiments/<name>.jsonl` carries `metric_value` = the run's Review-G outcome on a 0..1 scale: `pass` 1.0, `partial` 0.5, `fail` 0.0. It is defined once in `scripts/write_run_entry/iohelpers.py` (`OUTCOME_METRIC_VALUES` / `outcome_metric_value()`) and written automatically by `append_experiment_rows()`, so the orchestrator supplies nothing; a caller with a better metric passes `metric_value=` explicitly. The sample sweep counts only rows with a numeric value and reports the rest as `metric_missing` (plus `metric_missing_detail` per artifact) on the receipt's `sample_sweep` stage, so an unmeasurable sample reads differently from a small one. Promotion then gates on the DELTA against a control arm (runs in the same window that did not apply the artifact), never on the observed level alone; control runs are bounded to the last 90 days and fewer than 8 in-window is reported as `control_missing`; a caller-supplied metric keeps the level comparison, since the control arm speaks run outcomes. Before this, the sole production writer hardcoded `metric_value: None` and the consumer filtered on it, so the evidence path was inert and reported the same thing a young experiment reports. Full definition + history: `skills/self-improve/SKILL.md` §`metric_value`.

- Consumer default — learned drafts route to `~/.build-loop-extensions/pending/` via `scripts/extensions_route.py --name <ext-slug> --file <draft>`; they do not load until `scripts/extensions_approve.py` moves them into `plugin/`. (Maintainer routing: P2.)

**Retrospective finding capture — ownership (2026-08-29).** build-loop is the DEFAULT owner of the retrospective-finding-filing flow (`scripts/retrospective/file_findings.py`; see `AGENTS.md` §"Retrospective finding capture" for the exact `plan`/`apply`/`lint` commands and filing ladder). The `ai-assistant` and `ambient agent` projects may also invoke or guide this same flow, but only through those same `file_findings.py` commands — never a parallel reimplementation. This pointer lives in build-loop's own docs only: `ai-assistant` and `ambient agent` are NOT edited by this change.

**What this phase will NOT do**:
- Modify the build-loop plugin repo
- Promote artifacts cross-project without an explicit promote request for `<name>` through `/build-loop:run`
- Run more than once per build

## Automatic retrospective input

Completed build records feed the existing retrospective synthesizer through the
[automatic cadence](phase-4-review.md#automatic-retrospective-cadence): three
builds by default or an explicit review. This coalesces many agent completions;
it does not replace mandatory Learn or authorize promotion. Use the batch's
source membership and recorded-only coverage when interpreting its candidates.

## Required compatibility review (every agent)

At lessons learned and retrospective closeout, examine interactions between two or
more components: languages, terminal hosts/PTYs, protocols, tools, schemas, builds,
or runtime environments. Co-occurring language names are leads, not evidence of a
boundary failure. Reuse existing records and regression fixtures before creating
another adapter or test system.

Write `.build-loop/compatibility/<run-id>.json` before running Learn:

```json
{
  "schema_version": 1,
  "run_id": "example-run",
  "disposition": "not-applicable",
  "reason": "This run changes prose only and touches no component boundary.",
  "evidence": ["path/to/verification.md"]
}
```

Choose `updated`, `no-change`, `not-applicable`, or `deferred`. Explain the choice
and cite evidence; do not copy the example claim without a review. A deferred
review leaves Learn incomplete. Missing or malformed reviews also block completion.
This applies to Codex, Claude, Muse, other agents, and native terminal invocations.

For `updated`, also supply `registry`, `record_ids`, and `memory`. Registry and
memory must be existing local files (absolute or relative to the workspace).
The check confirms the IDs exist and fingerprints both files; it does not certify
that evidence proves the claimed compatibility status. Validate the complete
registry with RossLabs LSP. Any changed registry or memory invalidates cached review
results. Use an immutable new record ID for revised evidence.

Native terminal workflow:

```sh
rosslabs-lsp compat record /local/path/registry.json /local/path/record.json
rosslabs-lsp compat /local/path/registry.json
python3 "$BUILD_LOOP_ROOT/scripts/memory_writer.py" --memory-dir "$MEMORY_ROOT" write --help
python3 "$BUILD_LOOP_ROOT/scripts/compatibility_review.py" --workdir . --run-id example-run
```

Save the research/lesson through the canonical memory writer, then reference its
actual returned or verified location. Keep private transcript evidence local.
Attach these references to the existing learning object and retrospective filing
flow; do not create a competing memory index. Record snapshot, component versions,
capabilities, environment, test scope, limitations, and regression evidence.
Transcript reports remain `reported` until reproduced; a schema check alone cannot
establish runtime compatibility. No remediation commands are executed by this flow.


### RossLabs LSP execution is required for applicable reviews

`updated` and `no-change` reviews must supply an explicit local `registry` file.
The Learn checker invokes `rosslabs-lsp compat <registry>` from PATH, requires a
successful validation and matches its registry SHA-256 to the bytes being reviewed.
A missing executable, timeout, rejection, or stale hash blocks completion. The
check does not silently replace RossLabs LSP with its own validation. A
`not-applicable` review needs a reason explaining why no component boundary is
involved; it must not be used to bypass unavailable tooling.

At assessment, identify the affected producers/consumers and query the relevant
registry before changing their interface. After verification, update evidence and
link it to local memory. The automated Learn call enforces the final query;
pre-edit ordering remains an agent instruction, not an edit interception hook.

## Quality-first workflow experiments

Use the optional `workflow_contract` on the existing experiment's `created` row
and `harness.workflow_evaluation` on existing run records for matched comparisons.
The run writer validates observations; Learn evaluates these contracts before
legacy outcome/sample checks and never downgrades malformed or incomplete evidence
to the legacy path. Each receipt names missing pairs, context mismatch, unknown
quality/user effort, regressions, and measured deltas. See
[learned workflow comparison](workflow-detail.md#learned-workflow-comparison) and
[memory rules](workflow-detail.md#memory-across-occasional-runs)
for matching, freeze, recall, and promotion rules.

Legacy sample comparisons remain observational leads for the reviewer. They do
not establish quality gains over the same model without a loop. New workflow
contracts emit only review candidates; they neither activate a skill nor grant
permission to write curated memory.
