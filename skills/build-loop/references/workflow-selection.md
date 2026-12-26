# Select the smallest sufficient workflow

Read this shared Claude/Codex selector before the full Build Loop skill. Select
by dependencies, uncertainty, risk, and available checks. File count and line
count alone do not select a workflow. The host's intent owner stays authoritative;
these are execution structures within that owner. Situational detail is in
[workflow detail](workflow-detail.md); open only the section a link names.

## Select the execution structure

| Structure | Use when | Execution |
|---|---|---|
| **Direct** | One bounded operation has understood effects and a checkable result. | Read the code involved and its connections ([Read the code first](build-principles.md#read-the-code-first)), think through the [build principles](build-principles.md) the change touches, act, verify, review the full diff against the request and those principles, correct what the review or checks find and rerun them, report evidence. No full skill load unless another requirement needs it. |
| **Fixed chain** | Dependent steps and boundaries are known before execution, including predictable multi-file changes. | State goal and acceptance checks, give a short ordered plan, execute with relevant intermediate checks, verify the integrated result and required reviews, report outcome and limits. Keep execution in the lead session by default. |
| **Adaptive orchestration** | Investigation changes the decomposition, workstreams need dynamic integration, or risk/uncertainty requires the full protocol. | Load the canonical skill; run Assess, Plan, Execute, Review, Iterate, Learn. Choose each next action from observed tool/test feedback within the accepted goal and budget. |

Inspect uncertainty with a bounded read or probe before selecting. Escalate when
unknown dependencies, conflicting ownership, or failed checks invalidate the plan.
Preserve completed evidence and remaining budget; do not restart or repeat passed
checks without a relevant change. A local defect with a known correction can stay
in the fixed chain.

**Every structure keeps a review-and-iterate cycle** (owner rule 2026-11-19): review
the change against the request and acceptance checks, correct each actionable gap, and
rerun the affected checks until they pass or a stop condition fires. A lighter path
drops ceremony, never the cycle. Direct work's floor is the lead reviewing its own full
diff. The fixed-chain review floor is relevant executable acceptance checks plus one
scoped independent review of the changed files and integrated result. Reuse an
already-required independent review; do not add a duplicate round. If that review is
unavailable, report it owed and the run partial. Adaptive runs use Phase 4 and Phase 5.

**Stop conditions.** A fixed chain has the existing 2h default budget unless the user sets
another; exhausting any budget ends the run with remaining work stated. Acceptance and
existing non-convergence limits also stop the cycle. Repeated unchanged feedback means
reassess the cause. A failed correction with no new evidence
ends blind retries: reassess and escalate to the adaptive protocol if further
investigation is needed. After any failed check, reassess before retrying: follow the
canonical skill's "Question-led inspections and investigations" rule, reading only that
section, and rerun only once the evidence supports a correction. An extra review round needs a named uncertainty; prose approval alone proves
no behavior.

For direct and fixed-chain work, do not load six-phase references, create a phase
ledger, drain unrelated work, or start cross-run mining solely for the workflow.
Existing explicit obligations still apply.
Finish when the requested outcome and required checks are met. Record structure and
reason in the existing plan or run record. For a consequential staffing choice only,
`scripts/route_decision.py --work-signals <file>` gives advice, which never overrides
authority, capacity, independence or scope checks ([example](../../../docs/plans/2026-11-16-quality-first-workflows.md#how-to-use-the-implementation)).

## Preserve intent and authority

- Honor an execution structure selected by the user or upstream dispatcher;
  selection may escalate it, never downgrade a structure selected upstream.
- Answer questions and explicit read-only requests first; they end with the answer and do
  not need the unfinished-run inspection below. Explicit research then implementation retains both steps.
- Before selecting fresh work, inspect relevant unfinished run state in
  `.build-loop/state.json`, owed verification, and run-created branches/worktrees.
  Continue aligned unfinished work under its original contract, scope, remaining budget
  and owed verification, using the canonical skill's resume protocol; never reclassify
  incomplete work as direct to clear obligations. Unrelated historical debt does not
  select the route for a new task.
- Honor explicit mode flags before selecting: `--parallel`, `--no-regrets`,
  `--long`, `--budget`, `--autonomous=false`, and per-commit overrides keep their
  existing meanings on every path. Load the canonical skill's mode protocol to resolve
  them. Explicit full loop requests and active `selfRecursive.enabled` or per-commit
  dispatch use the canonical protocol. Reading a mode protocol does not by itself
  require six phases when that mode permits bounded work; if it is silent, use adaptive.
- Debugging, research, optimization, RCA, retrospective, plan/spec, PRD, and
  repository maintenance use the canonical skill's intent table and owning
  protocols. This selector does not replace those specialists.
- Required repository checks, credentials, approvals, independent review,
  isolation, recovery, and closeout requirements apply to every path. A lighter
  path changes orchestration overhead, not acceptance. If repository instructions
  require six phases for the task, select adaptive orchestration.
  Build Loop's own repository uses the same task-shape selection as consuming
  repositories. This selector does not amend or override those repository instructions
  that explicitly require a stronger workflow for a particular risk or task.
- Risk classification and model-tier pins apply on every path, including
  database/migration, auth/secrets, production, and destructive operations. Load
  their contracts before acting; when the effect or required checks are uncertain,
  use adaptive orchestration.
- Read the target repository's `NORTH_STAR.md` and `docs/PREFERRED-PROCESS.md` when
  present. Approved product wording outranks older summaries; keep proposed changes
  separate until explicitly approved.

## Keep mapped UI outcomes on every path

When the checkout contains `design/token-mapping.json`, preserve the original request in a fresh, run-specific goal file before editing. For direct, fixed and adaptive work, run the ordinary [acceptance checks](ui-intent-contract.md#automatic-routing) at intake and review. Keep the same goal path and workdir. A mapped goal can select checks even when no acceptance block is written. Preserve the returned plan line and receipt. A missing review or unverified required check blocks completion. Report the observed scope and outstanding live checks.

## Retrieve project evidence before acting

For direct work and fixed chains involving a bug, prior decision, recurring
symptom, or change to existing behavior, run this once before choosing a fix.
Use the target checkout as the working directory. Resolve PLUGIN_ROOT from
this file (three directories up), even when CLAUDE_PLUGIN_ROOT is unset.

```sh
python3 "$PLUGIN_ROOT/scripts/memory_locator.py" --workdir "$PWD" --query "<short symptom or decision keywords>" --limit 3 --json
```

Use specific terms without secrets or raw user messages. Open the most relevant
absolute_path and check it against current code. Treat proposed and unreviewed
material as leads. If nothing applies, exit 1 indicates no hits. Continue from
source and distinguish an unavailable lookup from an empty result. Skip unrelated
small tasks, disabled memory, and duplicate lookups for the same goal, but look up again
when a failure invalidates the plan. Current instructions override recalled preferences. Adaptive
work uses the existing Phase 1 context_bootstrap.py lookup instead.

## Choose the evidence before spending resources

Deliver exceptional software that fulfills the user's intent. Define success and what
must stay true first; keep the original comparison, units and success condition, and
answer an exact claim as equality, never as a threshold or rounding tolerance. Name the
risks that apply (intent, correctness, user experience, edge cases and recovery,
integration, security, performance at expected scale, engineering quality) and explain
exclusions. Put changes beside the behavior they extend. Pick
the cheapest check that could disprove the claim: a representative success plus the most
revealing boundary or failure. A critical failure vetoes an otherwise good result. Stop
optional exploration when the decision is settled and expand on surprises or missing
coverage. Verify an apparent absence with another method before relying on it. Keep required checks, high-risk cases,
independent review and final integrated verification. Report the finding first, then
evidence, uncertainty and next action.

For calculations, bulk analysis, repeatable checks, population estimates, causal comparisons or a reusable
measuring tool, follow [evidence methods](workflow-detail.md#evidence-methods).

## Match behavior and resources to the work

- **Use the source of truth.** Derive variable behavior from current state, policy or
  events; keep fixed values for genuine invariants. Use semantic theme tokens that follow live
  appearance changes and assert
  the expected value from the active theme. Drive asynchronous tests by completion or
  cancellation, never an arbitrary wait. Start work on demand and cancel or unsubscribe
  when the consumer leaves. Handle missed, duplicate and late events by reconciliation
  or idempotent operations. Explain why a
  deadline exists and what happens at expiry; revoke access on completion or cancellation,
  with a bounded safety expiry in case a signal is lost. Poll, with bounds and backoff,
  only where notifications are unavailable or unreliable.
- **Keep changes local.** Group code, tests and tools by the behavior they own. Inspect
  callers before sharing or splitting a module. Reuse existing entry points; avoid
  duplicate helpers and layers without an owner.
- **Test the affected workflows.** Trace from the changed behavior through shared
  dependencies to affected callers and reuse the smallest checks that cover them. Add a
  test only for a named gap. Expand for new evidence or required release checks. Never
  delete unrelated tests just because this run skips them.
- **Reuse and release resources.** Look up compatible workers, worktrees, builds and
  servers before creating more; verify owner, checkout, revision, configuration and
  readiness. Share one suitable server across checks. Stop owned temporary servers after the last consumer, including on failure.
  Leave borrowed services running. Record owner, purpose and location in the
  existing run or Rally handoff, and apply
  [closeout rules](../../../references/build-output-retention.md#finish-the-run).

## Execution efficiency on every path

Use tool working directories and relative paths, without shared export prefixes. Run
independent checks together within capacity, preserving each exit. Check cheap
prerequisites and review requirements before expensive dependents. Wait for completion
and collect all blockers before retrying. Keep mandatory gates. When native batching is
not enough, use the [verification helper](../../../docs/EXECUTION-EFFICIENCY.md); never
wrap a command that needs separate approval.

## Decide whether another agent helps

Automatically delegate required independent reviews and useful bounded work without asking for permission. Honor explicit solo requests and host restrictions. Keep the original scope, approval limits and ownership rules. The optional `--parallel` flag signals a preference.

Use a separate read-only reviewer for required independent review even when it blocks the
next step. Otherwise stay local for short or dependent work, and delegate only for
distinct expertise or independent work with disjoint ownership that shortens delivery by
more than launch, context and integration cost. Honor host delegation limits and capacity.
When delegation is unavailable, a required independent review stays owed, never becomes a
self-review pass. Before any dispatch, load the repository-root
`references/model-tier-mapping.md` section "Model preferences and bounded workers"
and apply its tier pins and capacity/permission checks.

Reuse an eligible session if that preserves independence. Send the smallest sufficient
brief: outcome, relevant paths and revision, constraints, owned scope, acceptance check
and expected return (finding, evidence, unresolved risk). Link original evidence. Do not ask several workers to scan the same sources. Reconsider
staffing after the first result. Never drop a required reviewer to save tokens.

## Continue while the authorized goal remains open

After a meaningful result, failure, unblock or resumed session, compare the verified
outcome with the original acceptance criteria. If useful work remains, execute the
smallest authorized next step automatically; do not ask the user to say "continue". Do
not turn advice into execution or extend the original scope. When asked for the highest
ROI next step, or when alternatives compete, use [highest-roi](../../highest-roi/SKILL.md);
skip it for an already chosen task.

Keep the last verified result, unresolved items and next check in the existing run
record. On resume, verify revision, ownership and prior effects before replaying anything;
never blindly repeat a request with uncertain completion. Mark blocked work for follow-up
and proceed with unrelated authorized work. Stop a stalled approach when the same evidence
would lead to the same attempt; change approach only on new evidence or a different
hypothesis. Respect review, budget and approval boundaries. Finish when the outcome is verified, or report the
specific blocker when no authorized action remains.

## When waiting for feedback

Flag the question immediately, hold only the affected action and continue independent
work. A reversible development choice may use an isolated preview: follow
[previews while feedback is pending](workflow-detail.md#previews-while-feedback-is-pending). Leave live
data, external effects and consequential releases pending explicit authority.

For a knowledge graph, retrieval result, design or other judgment-heavy output, show one
real representative result before scaling. A clear miss stops the batch: fix the cause
and rerun that case first. Silence is not approval. See
[first results](workflow-detail.md#show-the-first-result-before-scaling).

## Review decisions before committing to an approach

On every path, including analysis without a diff, apply [decision review](decision-review.md)
before presenting or acting on a large plan, brainstorm, premise test, evidence check,
consequential recommendation or requested second opinion. Reassess when the question or
evidence changes. Skip reviewer sessions and routine work without a review request or
significant consequences. Preserve all implementation checks and authority limits.

## Quality first, then user effort and efficiency

The objective is a materially better user outcome than the same model with its native
tools and no added loop. Minimize user corrections and repeated questions; never use
latency or tokens to excuse a quality regression. A passing closeout record, longer review
or more tests alone does not establish better code. Define acceptance from the user's goal
and preserve existing behavior, maintainability and delivery requirements.

When changing an existing API, file format, or persisted data, set
`compatibility_preservation: true` in the review context and use the returned
`review_focus` in the existing review: compare old and new behavior on copied
representative inputs and test the new contract. If real historical inputs are
unavailable, report that coverage gap. Do not turn an extreme synthetic input into a
common requirement without task evidence.

To compare a learned workflow with a baseline, follow
[learned workflow comparison](workflow-detail.md#learned-workflow-comparison). This selector
is a testable policy, not a demonstrated performance improvement
([evidence boundary](workflow-detail.md#evidence-boundary)).

## Record and remember

For direct or fixed-chain work, record the run and its in-run Learn reflection
receipt in one step with
`"$PLUGIN_ROOT/bin/native/bl" closeout --workdir "$PWD" --structure <direct|fixed-chain> --goal "<goal>" --reason "<why>" --file "<changed file>" --check-cmd "<cmd>" --execute-checks [--auditor-verdict yay] --json`
(or `python3 scripts/bounded_closeout.py ...`, which wraps it and falls back to
`python3 -m scripts.write_run_entry` `--harness-json <file>`, `review_trigger`,
`owed_verification`, and `run_close_lint`). Direct work that changes 20 or more lines,
more than one file, or a flagged risk surface needs an independent review: pass its
verdict with `--auditor-verdict`, or the run is recorded as partial. At 200 or more
lines, unknown size or flagged risk it also needs a second-vendor review, or
`--cross-vendor-waiver-reason` saying why not. Name each changed file with `--file`;
without it the last commit and every uncommitted change are measured, including edits
this work did not make but not `.build-loop/` or repositories nested in this one. Pass
`--diff-range` when the work spans several commits, and name any uncommitted files too:
a range alone leaves them out. Name only files this work changed: if git shows no
change to a named file, the size is unknown and counts as high risk. Direct work may use a short readback when no
`.build-loop/` record exists. Do not promote the record into curated memory.

Progress belongs in the run/context record, not automatically in host memory. Save it
through `scripts/context_snapshot.py` before handoff or interruption: goal, completed work
with evidence, next action, owed verification and pending approvals. Preserve any host
requirement for an explicit request to save memory. Memory cannot grant authority, satisfy a
review, or prove an external effect. Interactive routing does not install schedulers or
start daemons. For the routing and recall fields to put in
`--harness-json`, curated lessons or unattended work, see
[memory across occasional runs](workflow-detail.md#memory-across-occasional-runs).
