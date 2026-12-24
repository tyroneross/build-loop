<!-- SPDX-FileCopyrightText: 2025-2026 Tyrone Ross, Jr <46267523+tyroneross@users.noreply.github.com> | SPDX-License-Identifier: Apache-2.0 -->

# Phase 4: Review — orchestrator routing detail

Extracted from `agents/build-orchestrator.md` §"Phase 4: Review (sub-steps A–G)". The agent body keeps a tight per-substep summary + a pointer here. The full per-sub-step procedural detail (trigger profiles, plugin-tests path globs, Gate 6/7/8 specifics, scorecard) lives in `references/phase-gate-checklist.md` §"Phase 4 Review (sub-steps A–G)". This file holds the orchestrator-routing detail that was extracted from the agent body: mandatory runs[] write, retrospective dispatch, self-modifications readback, post-deploy verification gate.

## Sub-step A — Critic (routing detail)

**Auto-invoke coordination check (Trigger 3 of 3)** runs before independent-auditor dispatches: execute the branching pseudocode in `references/auto-invoke-coordination.md`; on `mode=coordinated`, ensure all per-chunk verdicts in the active coord file are PASS or resolved-VARIANCE before proceeding (a `verification-pending` chunk blocks build-scope critique). Then run the quality-gate trigger profile (`scripts/review_trigger.py --review-base "<pre_build_sha>"` from the project root, plus intended untracked files via `--changed-file`). Triage Python preflight findings, preserve all required reviews, continue independent work and stop repeating an unchanged failure. Recheck repairs and dispatch `independent-auditor` at build scope (+ `security-reviewer` when `triggers.riskSurfaceChange`, + a second-vendor reviewer when `cross_vendor_required` and a peer host is reachable). Verdict routing: `nay`+critical/high → Execute (no iteration burn) or re-plan; medium/low+single-`file:line` → Auto-Resolve. Full trigger-profile invocation, cross-vendor reconciliation, and verdict table in `references/phase-gate-checklist.md` §"Sub-step A — Critic".

**Failure-path and test-evidence questions.** Pass the auditor the review questions R1, R3, R4, R5 and R7 in the Sub-step A Critic section of `references/phase-gate-checklist.md` whenever the diff persists a done/checked flag, replaces the changed component with a fake in tests, matches log or error text for retry or triage, filters failure output, or edits a `set -e` script. Each question names the failure that taught it, a grep lead, and a bad/good example. A changed path that no test executes is reported `⚠️ untested`, never verified.

After independent-auditor returns, dispatch `Agent(subagent_type="build-loop:design-contract-specialist", prompt='trigger_point: phase4-review-a')` once per build with the aggregate of all chunks' `design_doc_delta` + `schema_delta` envelopes. Specialist writes the build-wide app-contract update; its `violations_found[]` flow into the Phase 4 Report alongside independent-auditor's findings.

**Owed-verification manifest (GAP-1 made mechanical — MANDATORY on the parent-must-dispatch rung).** The auditor dispatch ladder above records `auditor_status`, but a nested orchestrator with no Agent tool can only reach `not-run:parent-must-dispatch` — and prose alone never forced the dispatching parent to actually run the owed verifier. When the ladder lands on `not-run:parent-must-dispatch` or `cross-vendor-deferred` for `independent-auditor`, OR `plan-critic` / `security-reviewer` (when `triggers.riskSurfaceChange`) were un-run for the same no-Agent-tool reason, write the manifest:

```bash
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/owed_verification.py" write \
  --workdir "$PWD" \
  --run-id "<run_id>" \
  --diff-range "<pre_build_sha>..HEAD" \
  --owe independent-auditor [--owe plan-critic] [--owe security-reviewer] \
  --json
```

This writes `.build-loop/owed-verification.json` — the owed verifier list plus the exact `Agent(...)` dispatch command the parent must issue per verifier — and flips `state.json.review_incomplete = true`. The manifest is the machine-checkable substitute for the parent remembering. The dispatching parent (which HAS the Agent tool) reads the manifest's `debts[]`, dispatches each row against ITS OWN `diff_range`, appends the verdict to `.build-loop/judge-decisions.json`, then `owed_verification.py clear --verifier <name> --run-id <run_id>` (or `--all`, which clears every debt deliberately and needs no run scope); clearing the last debt removes the manifest and flips `review_incomplete` back to `false`. An unscoped `clear --verifier <name>` is REFUSED when more than one run owes that verifier. Colocated helper + tests: `scripts/owed_verification.py` / `scripts/test_owed_verification.py`.

**`cross-vendor-audit` — the second debt, armed automatically.** `scripts/review_trigger.py` computes `cross_vendor_required` on every Review-A profile, and a run whose diff sets it true owes a review round from a DIFFERENT vendor. `enforce_for_run_record` arms that debt at the same point it arms the auditor debt, so the orchestrator does not write it by hand: it fires when the run record carries `review_trigger.cross_vendor_required: true`, or when re-deriving the profile from the record's own `filesTouched` returns true. Only a rendered second-vendor verdict discharges it: `judge_id` must contain `cross-vendor` (canonical id `cross-vendor-audit`) AND the entry must carry a `vendor` field naming a RECOGNISED provider outside the run's own `host` family (an allowlist: `unknown` is not evidence, and an unmappable host cannot answer "different vendor" at all, so the debt stays armed). The verdict itself must be one of the valid judge verdicts and its `status` must not be a failure status — `verdict: "not-run"`, or `verdict: "yay"` riding `status: "failed"`, is a record of the round NOT happening. The emitted dispatch command spells the exact entry that discharges it (`judge_id` / `verdict` / `vendor` / `run_id` / `diff_range`), because following a command that produces an undischargeable entry left the waiver as the only visible exit from a round that had actually run — an id alone is a label an agent types, and the debt exists to force a different vendor. The verdict is read from the run record and from `.build-loop/judge-decisions.json`, because the round runs after the record is written; an entry there must name this `run_id` AND the `diff_range` it reviewed, since the file is append-only and an unstamped or obsolete verdict would otherwise discharge a debt armed by later commits. Ranges are compared after resolving both sides' endpoints, so the run's `<sha>..HEAD` and a reviewer's two concrete shas match — **a same-vendor `independent-auditor` verdict does not**, because the value of the round is precisely the findings the same-vendor auditor does not reach. Measured on run `bl-20260912T180923Z-claude_code-selfmodrevert`: the trigger returned true for a 1282-line diff, the round was skipped, the run reported clean, and running the round afterwards returned 11 findings (6 Critical) disjoint from the same-vendor auditor's own 11 — one of them a live path that globbed a caller pathspec and destroyed two files' uncommitted edits. When no peer host can execute the round, `owed_verification.py clear --verifier cross-vendor-audit --run-id <run_id> --reason "<why>"` records the skip in `.build-loop/audit-log.md` and in `state.json.review_cleared_verifiers` rather than hiding it; that manual waiver is remembered per run_id so a later write cannot silently re-arm it, and the clear result reports `tombstone_persisted: false` when the waiver could not be stored. A verdict-based discharge deliberately leaves NO waiver, so a later correction that widens the run's file set (which drops the now-stale verdict) re-arms the debt. `run_close_lint.py` blocks only the run that OWNS the debt (`review_owed`, exit 1); another run's outstanding debt is named at `review_owed_other_run`, exit 0, because refusing an unrelated close teaches the operator to waive. The manifest records one row per **(verifier, run_id)** in `debts[]`, because a debt is per run and a single slot per verifier name could not represent two runs owing the same round — the second write dropped the first run's obligation and that diff shipped unreviewed. Each debt carries its OWN `diff_range`, so a later run's write cannot re-point an earlier run's dispatch command at the wrong diff, and a waiver granted to one run never suppresses another run's obligation. `owed`, `cleared`, `dispatch_commands` and `owed_runs` are derived views kept for existing readers, and they are **lossy when two runs owe one verifier** — the name-keyed maps keep only the last row. Read `debts[]` for anything that decides a lifecycle: the discharge, the close gate's ownership check, and the `## PARENT MUST DISPATCH` rows all iterate the debt rows, so each outstanding debt prints its own run_id, diff_range and dispatch command. A manual waiver needs `--run-id` whenever more than one run owes the verifier; the CLI refuses an ambiguous clear rather than discharging a peer run's round on this run's excuse. A verdict read from `.build-loop/judge-decisions.json` must name this `run_id`: the file is append-only and outlives every run, so an unscoped read let an older verdict discharge a new debt. `owed_runs` — which run owes which verifier — because a manifest accumulates debts across runs and its `run_id` is only the last writer's; without ownership a low-risk run's own verdict discharged an earlier run's outstanding round.

## Documentation publication boundary

When documentation changed or the run prepares a repository for publication, the
fact-checker loads `references/public-repository-documentation-boundary.md`, verifies
repository visibility, and returns the four-way classification. For a public repo,
`blocked[]` is a Review failure. The orchestrator routes internal artifacts through
the canonical memory writer, verifies each receipt, removes the public-tree copy,
adds the appropriate ignore rule, and re-runs the check. Private repositories retain
their internal documentation. This check is semantic: filename patterns seed the
review but never replace reading the document's audience and current-vs-future state.

## Sub-step B — Validate (routing detail)

UI-validator-first when `uiTarget != null` (see `agents/ui-validator.md`); UI input/output contract check; code graders; runtime smoke gate (`scripts/runtime_smoke.py` + SSE-specific contract gate when server module touched); **pytest-collection gate (`scripts/pytest_collect_gate.py` — full-suite-load check, every run on Python-bearing repos; `fail` routes to Iterate with the broken import as the rubric; closes the changed-area-only blindspot)**; LLM-as-judge; plugin-tests advisory; memory-first gate on every failure. Full procedural detail in `references/phase-gate-checklist.md` §"Sub-step B — Validate".

For changed content pipelines, trace representative evidence through applicable
stages: input, stored source, extraction/index, eligible candidates, model packet,
output and citations. Check the boundary behavior named in Phase 2. Where those
boundaries exist, include a useful fact after the sampled prefix, incomplete
pagination and a valid later packet source.
Confirm that failed, skipped or bounded work remains distinguishable from a
complete empty result, with recoverable locators. Passing checks establish the
behavior exercised; they do not calibrate a numeric quality threshold or prove
unseen content was represented. Recheck the actual source and owner before
closing an older finding or creating a duplicate repair task.

A failing grader or merge gate with no diagnostic in its output is an
infrastructure failure after one bounded retry, recorded separately and never
routed to Iterate as a defect in the change. A bare `error:` line or a
`signal N` line is a diagnostic. Full rule:
the Sub-step A Critic section of `references/phase-gate-checklist.md` (R5 and the gate
classification note).

## Sub-step C — Optimize (opt-in)

Only when a mechanical metric exists. See `references/phase-gate-checklist.md` §"Sub-step C — Optimize".

## Sub-step D — Fact-Check

`fact-checker` + `mock-scanner` + `architecture-scout (review-rules)` in parallel; plus Gates 6/7/8. When Phase 2 produced an Architect design, also run the "After code" step in `skills/build-loop/references/architect-tool.md`. See `references/phase-gate-checklist.md` §"Sub-step D — Fact-Check".

### External-source adaptation check (fires on `triggers.externalSourceAdaptation`)

When any chunk this run passed through the Phase 3 external-source gate, load
`Skill("build-loop:repository-intelligence")` and grade the diff against the
pinned source on two questions the other Sub-step D checks do not ask:

1. **Concept or implementation?** The skill's operating contract is reuse of
   concepts and interfaces, not copied implementation. A diff that reproduces an
   external file's structure line-for-line is a finding even when it compiles and
   passes tests.
2. **License fit.** Check the source's license against this repo's. The skill is
   explicit that a permissive license is not evidence the implementation fits;
   it only removes one objection.

Also verify no `inferred` concept from the Phase 3 scan became a load-bearing
decision without being promoted to `source-confirmed`.

Findings are WARN by default and BLOCK when the license is incompatible or the
diff copies implementation from a source whose license requires attribution this
repo does not carry.

## Sub-step E — Simplify

`/simplify` on changed files; preserve API/tests/observability/user value. Default pass = remove dead code AND restructure over-complex logic/architecture into clearer, equal-or-better-performing forms (clear, behavior-preserving wins only). `complexity_detector.py` is a Python-specific accelerator, not a gate; the agent reasons over the diff language-agnostically; apply-vs-advise reuses Review-B + independent-auditor. Mandatory every-pass telemetry: `update_execution_state(state_path,'review_e_pass',files_scanned=[...],is_final=<bool>)` — measurement only, never changes what E does.

## Sub-step F — Auto-Resolve

`python3 scripts/autonomy_gate.py` against each candidate from A/D; `auto` executes, `warn` executes with `[warn]` prefix + autonomyEvents entry, `confirm` → `## Held`, `block` → `## Blocked`. Strong-checkpoint findings never enter this queue. See `references/phase-gate-checklist.md` §"Sub-step F — Auto-Resolve".

## Sub-step G — Report (final pass only)

Scorecard, debugger outcomes, episodic memory capture, deployment policy gate, post-deploy verification gate (below). The blocking **confirmed-finding exit gate** (`review_finding_gate.py` — open `critical`/`high` or confirmed in-scope findings at any severity without verified closure route back to Phase 5 Iterate), the **report-section spec** (`## Done`/`## Held`/`## Blocked`/`## Status markers` + evidence contract + `build_report_lint.py` + forbidden patterns), and **auto-version-bump** are documented in `references/phase-gate-checklist.md` §"Sub-step G — Report (final pass only)" — execute them from there; do not re-derive their procedures here.

When Phase 1 accepted a Groundwork request, Review-G must emit a
digest-bound `build-loop.implementation-map/v1` before reporting pass. Write
`.build-loop/groundwork-evidence.json` from real repository files, commits, and
test/runtime artifact paths, then run `scripts/groundwork_exchange.py emit-map`
with the original request and adjacent `spec.json`; output
`implementation-map.json` beside the request. Passed artifacts live under
`.build-loop/evidence/`, and each passed ID is granted explicitly with a
repeated `--verified-evidence-id` only after Review-B ran its command. Adapter
exit 2 routes to Iterate.
Build Loop never calculates convergence or changes Groundwork desired state.

**`## PARENT MUST DISPATCH` block (MANDATORY when the owed-verification manifest is present — GAP-1).** Before assembling the report, run `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/owed_verification.py" check --workdir "$PWD" --json`. On `status: incomplete` (exit 1) the review is NOT complete — a nested orchestrator wrote owed verifiers to `.build-loop/owed-verification.json` at Sub-step A. Emit a prominent, non-optional `## PARENT MUST DISPATCH` section (its own top-level header, never folded into `## Held` or a soft note): one row per entry in the manifest's `debts[]`, each printing its own `verifier`, `run_id`, `diff_range` and `dispatch_command` verbatim, plus the line "run status is `review_incomplete: true` until every owed debt returns and is cleared." Iterate `debts[]`, not `owed[]` / `dispatch_commands[verifier]` — the name-keyed views keep only the last row, so two runs owing one verifier would print one command against the wrong diff. Set the run `outcome: partial` (never `pass`) while the manifest is incomplete. The dispatching parent dispatches each owed verifier, appends the verdict to `.build-loop/judge-decisions.json`, `clear`s it (`owed_verification.py clear --verifier <name> --run-id <run_id>`), and re-runs `write_run_entry --scope build`; the last `clear` removes the manifest and flips `review_incomplete` to `false`. On `status: complete`/`absent` (exit 0) omit the block entirely. This is the mechanical enforcement of the Sub-step A parent-dispatch contract — the manifest cannot be silently skipped because `check` is a gate, not a memory.

**`## Findings disposition` table (MANDATORY every Phase 4G — constitution `C-FINDINGS`).** The report carries a `## Findings disposition` table — `| Finding | Source | State | Record |` — with one row per finding this run surfaced from any source (Review A/B/D graders, lint, type-check, scanners, failing or skipped tests, deprecations, contract drift). `State` is exactly one of `fixed` / `waived` / `escalated`; `Record` is the commit sha, the `.build-loop/waivers/<ID>.md` (or decision) path, or the backlog / Operations Center id. A zero-finding run emits the header plus `_(no findings surfaced this run)_` so omission and "nothing found" never look alike. "Pre-existing" is provenance, not a state — an unchanged-by-this-commit warning still needs one of the three. Waivers are checked and written with `scripts/waivers.py check|new`; every waiver names its expiry and defaults to re-surfacing when its covered file next changes. The flagged-issue route below is the `escalated` half of this table (where a finding goes), not a second policy.

**Flagged-issue disposition gate (no bare flags).** Every open finding surfaced during the run MUST be DISPOSITIONED in the report, never merely listed with a "want me to?" question. Route by where the issue lives (full policy: `references/keep-going-policy.md` §"Flagged-issue default route"): build-loop's OWN repo → fixed (self-heal/iterate, cite the commit); ANY OTHER repo → filed on the Operations Center queue via `scripts/file_to_operations_center.py` (cite the returned task id, or surface the intake blocker if the CLI is unavailable); PRODUCTION-class/ambiguous → surfaced under `## Held`/`## Blocked`. A cross-repo finding left as prose is a workflow violation.

**Research citation gate.** Before emitting the final report, read
`.build-loop/state.json.researchGate`. When `blocks_final_claims: true`, any
current/external/API/package claim in the report must cite the research packet
or explicitly say the evidence was unavailable and the claim is unverified. If
`packet_path` is non-null, include a one-line `research_packet:` evidence item
in `## Done` or `## Status markers`.

**Reference-capture report field.** Mirroring the researchGate citation contract,
every run reports one `references captured:` line in `## Done` or `## Status
markers`: `references captured: N (<files>)` when an external fetch informed a
decision and was captured via the canonical writer, `none — no external fetch
informed a decision` when no web/doc fetch fed a decision, or `skipped:
<rationale>` when a fetch informed a decision but capture was intentionally not
run. This makes the default-on capture trigger
(`references/research-trigger-policy.md` §"Reference Capture") accountable in the
report instead of advisory-only.

**Style lint (MANDATORY, warn-mode)** — run on the final user-facing report draft before emitting:

```
python3 scripts/report_lint.py <draft.md> --json
→ total==0: emit as-is
→ total>0: revise the draft ONCE per skills/build-loop/references/output-style.md (translate jargon, fix headline, add validation line, remove contrastive-pivots), re-run, emit (append a one-line "[warn] style-lint findings remain" to ## Done if any persist)
→ script error: append "[warn] style-lint skipped" and continue
```

The lint enforces `skills/build-loop/references/output-style.md` (concise headline + validation line + jargon blocklist) on user-facing output only; internal envelopes stay structured. Block-level framing is `skills/build-loop/references/status-output-format.md` — not lint-enforced, so it is the reviewer's check: every finding names who, names a specific object, and states its modality.

**Claim-scope lint (MANDATORY, warn-mode)** — run on the same draft, in the same pass:

```
python3 scripts/claim_scope_lint.py <draft.md> --json
→ count==0: emit as-is
→ count>0: for EACH finding, either run the command the message names and restate the claim at the layer you now reached, or rewrite the claim down to the layer you actually checked and say so in the sentence. Re-run, then emit.
→ script error: append "[warn] claim-scope lint skipped" and continue
```

Orthogonal to `report_lint.py`, and the two are not substitutes. `report_lint`'s `mechanism-claim-unobserved` grades evidence **strength and provenance** (was an instrument named; is it `[measured]`/`[correlated]`/`[reasoned]`) and accepts `grep` as satisfying. `claim_scope_lint` grades **reach** — whether the instrument named can see the layer the claim is about. A grep is a real measurement that is structurally blind to origin, other worktrees, and production, so a sentence can pass the first lint and still be false. Full method, the four layers, and the instrument→layer table: `skills/claim-scope/SKILL.md`.

### Mandatory `runs[]` write + `## Judge decisions` block (orchestrator-owned)

`references/phase-gate-checklist.md` §G delegates these to the build-orchestrator agent; dispatch-path-independent, fire every time regardless of how the agent was invoked. Collect every judge/auditor verdict that fired this run (`plan-critic`, `independent-auditor`, `scope-auditor`, `fact-checker`, `mock-scanner`, `security-reviewer`, `synthesis-critic`, `architecture-scout`, `ui-validator`, etc.) into a JSON list at `.build-loop/judge-decisions.json` (shape per `agents/promotion-reviewer.md` §"Verdict envelope"); when no judge fired, write `[]` (the empty array is the signal). **Preserve the `independent-auditor`'s `oracle_completeness` object verbatim** — copy it onto that judge's `judge_decisions[]` entry so a green gate's oracle coverage (`full|partial|thin`) is recorded, not dropped (`write_run_entry` validates it; see `agents/independent-auditor.md` §"Oracle completeness"). Then run:

**Assemble the harness config block (MANDATORY — report at the model+harness level, not model alone).** Reporting a run with only the model id confounds any later model-vs-model read, because undisclosed harness config is itself a first-class reliability lever (arXiv:2605.23950). Before the call, write a small JSON object to a temp file describing THIS run's harness and pass it as `--harness-json`:

```bash
cat > "$HARNESS_JSON" <<'EOF'
{
  "tools": ["Read", "Write", "Edit", "Bash", "Grep", "Glob", "Agent"],
  "context_budget": 200000,
  "scaffold": "build-loop mode-A (fan-out), orchestrator=opus/thinking, implementer=sonnet/code"
}
EOF
```

- `tools` — the tool-set available this run (a list, or a count when the list is long).
- `context_budget` — the compaction/context threshold in tokens for this run.
- `scaffold` — the dispatch mode (A fan-out / B inline) plus the orchestrator + implementer tier mix (mirror the values the orchestrator resolved this run; see `agents/build-orchestrator.md` §"Dual-mode dispatch" and §"Model Tiering").

```bash
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/write_run_entry/__main__.py" \
  --workdir "$PWD" \
  --goal "<goal>" \
  --outcome <pass|fail|partial> \
  --scope build \
  --files-touched-from-git \
  --judge-decisions-json .build-loop/judge-decisions.json \
  --harness-json "$HARNESS_JSON" \
  [--budget-summary-json <tmp>] [--models-json <tmp>]
```

This invocation MUST fire on every Phase 4G regardless of dispatch path (Skill, Agent tool, per-commit, resume). The `--harness-json` block lands as `state.json.runs[].harness` (additive; older readers ignore it). **`--scope build` arms the review-completeness gate** (`bl-enforce-independent-auditor-dispatch`): a `pass` that touched code with no real `independent-auditor` verdict in `judge-decisions.json` exits **3** and writes no entry — an inline self-audit is not a substitute. On exit 3, dispatch the `independent-auditor` at build scope (Review-A), append its verdict to `judge-decisions.json`, and re-run; do not reach Report with an empty/inline-only auditor record on shipped code. (Use `--scope chunk`/`none` only for per-chunk or non-shipping runs.)

### Run-close assertion (MANDATORY — the `runs[]` write is verified, not assumed)

Immediately after `write_run_entry` returns:

```bash
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/run_close_lint.py" \
  --workdir "$PWD" --run-id "<run_id>" --require-orchestrator --json
```

Exit 0 (`recorded`) → continue to the milestone append. Exit 1 → the run is not closed and the report may not be emitted: `missing` (no `runs[]` entry for this `run_id`), `floor_only` (only a hook-written `source: append_run` floor record — the Review-G write never landed), `no_state` (no `.build-loop/state.json` in this workdir at all — the run left no durable footprint). Each failure prints the exact `remediation` command; run it, then re-run the lint.

The `MUST fire on every Phase 4G` rule above and the `--scope build` review-completeness gate both live inside the writer, so neither can catch **non-invocation** — the failure observed on 2026-07-16, when six sequential dispatched orchestrators each returned a quality report and wrote no `runs[]` entry, retrospective, milestone, or feedback line, starving Phase 6 Learn of a six-run day. This lint reads durable state instead of participating in the write. The matching half is the dispatching parent's completion-boundary check (`skills/build-loop/references/verify-dispatch.md` §6): Review-G catches a write that failed, the parent catches a run that never reached Review-G. Contract locked by `scripts/test_run_close_lint.py`; full rationale in `skills/build-loop/references/phase-4-review.md` §"Run-close assertion".

### Mandatory milestone append (every run, append-only)

Immediately after `write_run_entry/__main__.py` completes, run:

```bash
python3 ${CLAUDE_PLUGIN_ROOT}/scripts/append_milestone.py \
  --workdir "$PWD" \
  --summary "<one-line what shipped this run>" \
  --run-id "<run_id>" --json
```

This appends a record to `build-loop-memory/projects/<slug>/milestones.jsonl` and is never rewritten — it is the permanent progress log for this project. The Phase 1 staleness check (`scripts/memory_staleness_check.py`) compares this file's latest milestone commit against HEAD; a stale milestone surfaces as a memory-gap warning before planning begins.

**Return envelope MUST end with a `## Judge decisions` block** sourced verbatim from `state.json.runs[-1].judge_decisions[]` — one line per entry: `- {judge_id} → {checkpoint_id} → {verdict} — {variances[0].why_it_matters || meta_guidance[0] || "no_brief"}`; on empty list emit `None fired — bypass_reason: <one-line reason: trivial scope, judges skipped, etc.>` so absence is itself communicated. `## Judge decisions` is appended after the report-section spec's `## Status markers`.

### Post-push retrospective dispatch (non-gating, in-flow)

Immediately after the closing push step completes (push succeeded OR was held by the briefed do-not-push marker — both count as "run-close"), dispatch the `retrospective-synthesizer` agent. This is **non-gating** — fire-and-continue; do NOT await its envelope before closing the run.

```python
# in-flow dispatch — do NOT await
Agent(
    subagent_type="build-loop:retrospective-synthesizer",
    isolation="worktree",
    prompt=f"task: post-push retrospective for run {run_id}; workdir: {workdir}",
    input={
        "run_id":  state["execution"]["build_loop_id"],
        "workdir": str(workdir),
    },
)
# continue to the rest of run-close immediately
```

The agent invokes `python3 -m retrospective --workdir <workdir> --run-id <id> --json` (located via Python on `sys.path`-modified scripts/), which writes `.build-loop/retrospectives/<YYYY-MM-DD>/<run-id>.md` + `<run-id>.summary.md` atomically. The summary file is surfaced inline in the end-of-run readback as a `## Retrospective summary` block (≤5 lines). Any enforce-candidate the synthesizer drafts lands at `.build-loop/proposals/enforce-from-retro/<run-id>-<NN>.md` for human review — never silently promoted. Stop-hook fallback is intentionally NOT used (commit `5c2a030` — subagent Stop hooks fire unreliably; in-flow dispatch is the durable mechanism). The synthesizer's `synthesize.run` is non-raising by contract; failures degrade to `status="degraded"` with a reason and the run still closes cleanly.

### `## Self-modifications (readback)` block (include only when self-modifications occurred this run)

When `selfRecursive.enabled == true` and at least one self-modification was attempted, append a `## Self-modifications (readback)` section to the end-of-run report (after `## Judge decisions`). Format — one row per attempted self-modification:

```
| File | What / Why | Gate verdict | Additional-review finding |
|------|-----------|--------------|--------------------------|
| scripts/foo.py | simplified retry loop to reduce nesting / SAFE self-simplification finding | pass | pass |
| scripts/self_mod_verify.py | extended blast-radius check to include hook scripts | pass | flag: auditor noted test coverage gap in hook-script branch (non-blocking) |
```

Rows with `gate verdict: fail` show `auto-reverted` in the additional-review column (the gate already reverted; no further review needed). The additional-review finding column reports the independent-auditor's verdict for that change (`pass` / `flag: <one-line finding>`). This section is the human's readback on what the loop did to itself — it replaces the need to stop mid-run. If no self-modifications occurred, omit the section entirely.

## Post-deploy verification gate

Production-web analogue of the Review-B runtime smoke gate. **Fire when** a deploy actually ran this build (deployment policy gate returned `auto` and the deploy/push executed, OR the pushed branch auto-deploys via Vercel) AND the project is Vercel-linked (`.vercel/project.json` or `vercel.json`); skip otherwise.

**Invoke** `python3 ${CLAUDE_PLUGIN_ROOT}/scripts/verify_deploy.py --workdir "$PWD" --changed-route <route> [...] --json` with the routes this build changed (API handlers, pages); it resolves the latest prod deployment, polls `vercel inspect` to terminal, then probes the prod root + each changed route.

**Route on `status`**:

- `pass` → proceed.
- `fail` → Phase 5 Iterate with the envelope's `findings` as rubric (deployment `ERROR`/`CANCELED`, non-200 prod root, changed-route `5xx`/unreachable).
- `skipped` → record `deploy_verify: skipped (<reason>)` in Review-G and proceed (infra state — no Vercel link, CLI missing, not authed, network — **never** hard-fails).

**Heuristic**: a `401`/`403` on a protected changed route is **healthy** (function deployed and running, just refused the unauthenticated probe); only `5xx`/build-error fails. If the user added the Vercel MCP (`mcp.vercel.com`) to `.mcp.json`, prefer it over the CLI (do not add it automatically). Degraded procedure: `fallbacks.md#web-deploy-verify`.
