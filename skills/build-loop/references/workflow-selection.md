# Select the smallest sufficient workflow

Read this shared Claude/Codex selector before the full Build Loop skill. Select
by dependencies, uncertainty, risk, and available checks. File count and line
count alone do not select a workflow. The host's intent owner stays authoritative;
these are execution structures within that owner.

Read the target repository’s `NORTH_STAR.md` and `docs/PREFERRED-PROCESS.md` when present. Use the approved product wording ahead of older summaries. Keep proposed changes separate until explicitly approved. For Build Loop itself, see the [North Star](../../../NORTH_STAR.md) and [dogfooding preferences](../../../docs/PREFERRED-PROCESS.md).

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
small tasks, disabled memory, and duplicate lookups for the same goal. Adaptive
work uses the existing Phase 1 context_bootstrap.py lookup instead.

## Prioritize competing next steps

When asked for the highest ROI next step, what to prioritize or which experiment to run next, use [highest-roi](../../highest-roi/SKILL.md) before committing resources. Preserve advice-only requests. Skip this comparison for routine execution of an already chosen task.

### Continue while the authorized goal remains open

After a meaningful result, failure, unblock or resumed session, compare the verified outcome with the original acceptance criteria. If useful work remains, select and execute the smallest authorized next step automatically. Use [highest-roi](../../highest-roi/SKILL.md) when alternatives compete. Do not ask the user to say “continue” between steps. Skip the comparison for routine prerequisites. Do not turn advice into execution or extend the original scope.

Reuse existing run and assignment records. Keep the last verified result, unresolved items, next check and what would change the decision. On resume, verify revision, ownership and prior effects before replaying anything. Never repeat a request with uncertain completion blindly. Mark blocked work for follow-up and proceed with unrelated authorized work. Stop a stalled approach when the same evidence would lead to the same attempt. Change approach only when new evidence or a different hypothesis warrants it. Respect review, budget and approval boundaries. Finish when the outcome is verified or report the specific blocker when no authorized action remains.

## Choose the evidence before spending resources

Deliver exceptional software that fulfills the user's intent. Use as much reasoning or compute as improves that outcome within authorization and budget. At equal quality require a measured improvement in time, cost, compute or user effort. Unknown quality cannot establish a tie.

1. **Define success.** Name the user outcome and what must stay true. Preserve the original comparison, units and success condition. Answer an exact claim as equality first. Never silently replace it with a threshold or rounding tolerance. Check intent, correctness, user experience, edge cases and recovery, integration, security, performance at expected scale, and engineering quality. Identify applicable risks and observable evidence. Explain exclusions. A critical failure vetoes an otherwise good result.
2. **Find the owner.** Inspect the repository hierarchy, callers, existing abstractions and tests before adding files. Put changes beside the behavior they extend. Preserve dependency direction. Use import cycles, churn or dispersed edits to investigate confusing boundaries. Entropy depends on how files are grouped and sampled. Never reorganize solely to improve a score.
3. **Choose the method.** For calculations, bulk analysis and repeatable checks, prefer a reproducible programmatic method. The agent chooses the language, tooling and algorithm that best fit the task, available environment, precision, scale and cost. Check inputs, units, duplicates and exclusions. If plausible rules give different answers, include the deciding assumption alongside the result even in a brief reply. For example, when a failed event later succeeds under the same ID, state whether filtering or deduplication came first. Show the smallest distinguishing case when the rule is unclear. Give the model the relevant evidence, contradictions and gaps for judgment. Verify an apparent absence with another method before relying on it.
4. **Ask what could disprove the claim.** Choose the cheapest decisive check first. For a bounded behavior try a representative success and the most revealing boundary or failure. Stop optional exploration when the decision is settled. Preserve required checks, high-risk cases, independent review and final integrated verification. Expand on surprises or missing coverage.
5. **Match evidence to the claim.** For a population estimate, define the population, error tolerance and sampling plan first. Randomly sample within relevant groups, record the seed, weight by prevalence and inspect rare critical cases separately. For causal comparisons, freeze cases and outcomes, block by host and task, randomize or counterbalance order and isolate the change. Check interacting factors together when needed. Set a stopping rule before collecting outcomes. Two probes can falsify a claim without estimating a failure rate.

Report the finding first, then evidence, uncertainty and next action. Spend more when the next check could change the decision or reveal consequential harm. Avoid repeating checks that add no information.

Make the method easy to rerun. Identify the inputs and units, define variables and assumptions, and specify the outputs and how to interpret them. Provide the command, expression or code reference needed to reproduce the result. Include seeds, dependencies or tolerances when they affect reproducibility. Reuse a suitable tool or build one when useful. For a one-off use scratch space. Keep a reusable tool with its owning module and tests. Check an independently derived example and a deliberately wrong result. Never let the implementation supply its own only oracle. A tool is optional when direct reasoning is clearer.

## Execution efficiency on every path

Use tool working directories and relative paths. Scope variables to the child. Avoid shared export prefixes. Run independent checks together within capacity, preserving each exit. Check cheap prerequisites and review requirements before expensive dependents. Wait for completion and collect all blockers before retrying. Keep mandatory gates.

Prefer native calls when already efficient. For authorized noninteractive checks, use `python3 scripts/verification_batch.py --jobs N --quick label PROGRAM ARGS --quick other PROGRAM ARGS --verify dependent PROGRAM ARGS` from the plugin root when useful. Use the resolved script path for other working directories. Never wrap a command that needs separate approval. Read complete_output once. Use `--inspect LOG` for missing context and `scripts/execution_profile.py TRACE.jsonl` for explicit local measurements. See the [execution guide](../../../docs/EXECUTION-EFFICIENCY.md).

## Match behavior and resources to the work

- **Use the source of truth.** Derive variable behavior from current state, policy or events. Use semantic theme tokens that follow live appearance changes. Assert the expected value from the active theme, including when black is correct. For asynchronous behavior, drive tests by completion or cancellation instead of waiting an arbitrary interval. Start work on demand, update on state changes and cancel or unsubscribe when the consumer leaves. Handle missed, duplicate and late events with reconciliation or idempotent operations as needed. Keep fixed values for genuine invariants. Explain why a deadline exists and what happens at expiry. Revoke access on completion or cancellation and enforce a bounded safety expiry even if a signal is lost. Use bounded polling with backoff where notifications are unavailable or unreliable.
- **Keep changes local.** Group code, tests and tools by the behavior they own. Inspect callers before sharing or splitting a module. Reuse existing entry points and expose a small contract. Avoid duplicate helpers and directory layers without an owner.
- **Test the affected workflows.** Trace from the changed behavior through shared dependencies to affected callers. Reuse the smallest checks that cover them. Add a test only for a named gap. A Save button change calls for its interaction, result and relevant failure path. Include other screens only when a shared change can affect them. Expand for new evidence or required release checks. Never delete unrelated tests just because this run skips them.
- **Reuse and release resources.** Look up compatible workers, worktrees, builds and servers before creating more. Verify owner, checkout, revision, configuration and readiness. Share one suitable server across checks. Stop owned temporary servers after the last consumer, including on failure. Leave borrowed services running. Record owner, purpose and location in the existing run or Rally handoff. Apply [closeout rules](../../../references/build-output-retention.md#finish-the-run) when work ends.

## When waiting for feedback

Flag the question immediately. Hold only the affected action. Continue independent work. For a reversible development choice, use an isolated preview with synthetic data, log why it fits the goal and how to undo it, and show the actual result for keep, change or reject. Check the undo against the actual change. For a newly created disposable preview, remove only that preview to undo it and keep the decision history separately. For edits, restore just your change. State when the host must verify the result. Prototype distinct alternatives when seeing them would make the choice easier. Leave live data, external effects and consequential releases pending explicit authority. See [continuation and review](../../../references/keep-going-policy.md#pending-feedback).

## Show the first result before scaling

For a knowledge graph, retrieval result, design or other judgment-heavy output, start with one real representative result. Show the actual artifact or excerpt and the intended user task. Preserve the exact relationship in the source. Lead with unknown if the requested fact is missing. State the supported relationship separately and never infer a stronger one. Add a contrasting case only if it clarifies a choice. A clear miss stops the batch. Capture the specific defect, correct the cause and rerun that case before expanding. If the decision depends on the owner's taste, ask at this point and continue independent work. Silence is not approval.

If owner feedback is pending or the first result is wrong, stop the sample at one and work on another task. Never precommit to a batch size. Once the direction works, select a few meaningfully different uses only if needed. State which uncertainty each adds. Stop when the decision is clear. Run larger studies only for remaining risks, required coverage or a justified statistical claim. Sampling subjective results never substitutes for integrity checks on every record when those checks are cheap.

## Decide whether another agent helps

Automatically delegate required independent reviews and useful bounded work without asking for permission. Honor explicit solo requests and host restrictions. Keep the original scope, approval limits and ownership rules. The optional `--parallel` flag signals a preference. Dispatch a separate read-only reviewer for required independent review even when it blocks the next step. Otherwise stay local for short or dependent work. Delegate for distinct expertise or independent work that shortens delivery. Estimate launch, context reload, tool setup, coordination and integration against expected benefit. Count cached and uncached inputs separately when known. Unknown cost is not free.

Reuse an eligible session if that preserves independence. Send the smallest sufficient brief with the outcome, relevant paths and revision, constraints, owned scope, acceptance check and expected return. Link original evidence for verification. Avoid replaying the whole conversation or asking several workers to scan the same sources. Request a finding, evidence and unresolved risk. Reconsider staffing after the first result. Never drop a required reviewer to save tokens.

## Preserve intent and authority

- Honor an execution structure selected by the user or upstream dispatcher;
  selection may escalate it, never downgrade a structure selected upstream.
  Questions and explicit read-only requests take precedence over resuming actions.
  Before selecting fresh
  work, inspect relevant unfinished run state in `.build-loop/state.json`, owed
  verification, and run-created branches/worktrees. Continue aligned unfinished
  work under its original contract; unrelated historical debt does not select the
  route for a new task.
- Honor explicit mode flags before selecting: `--parallel`, `--no-regrets`,
  `--long`, `--budget`, `--autonomous=false`, and per-commit overrides retain their
  existing meanings. Load the canonical skill's applicable mode protocol to
  resolve them; do not silently discard a flag on a lighter path. Explicit full
  loop requests and active `selfRecursive.enabled` or per-commit dispatch use the
  canonical protocol. Reading a mode protocol alone does not require six phases
  when that mode permits bounded work; if the mode protocol is silent, use adaptive.
- Questions and read-only assessments end with an answer. Explicit research then
  implementation retains both steps.
- Resume existing work with its scope, remaining budget, and owed verification.
  Load the canonical skill's resume protocol; never reclassify incomplete work
  as direct to clear obligations.
- Debugging, research, optimization, RCA, retrospective, plan/spec, PRD, and
  repository maintenance use the canonical skill's intent table and owning
  protocols. This selector does not replace those specialists.
- Required repository checks, credentials, approvals, independent review,
  isolation, recovery, and closeout requirements apply to every path. A lighter
  path changes orchestration overhead, not acceptance. If repository instructions
  require six phases for the task, select adaptive orchestration.
  Build Loop's own repository uses the same task-shape selection as consuming
  repositories; significant multi-step work does not automatically select adaptive
  orchestration. This selector does not amend or override those repository instructions
  that explicitly require a stronger workflow for a particular risk or task.
- Existing risk classification and model-tier pins apply on every path, including
  database/migration, auth/secrets, production, and destructive operations. Load
  their applicable contracts before acting; when the effect or required checks
  are uncertain, use adaptive orchestration.

## Review decisions before committing to an approach

On every path, including analysis without a diff, apply [decision review](decision-review.md)
when preparing a large plan, brainstorming, pressure-testing a premise, checking
evidence, making a consequential recommendation or responding to a request for
a second opinion. Review before presenting or acting on the plan or recommendation.
Reassess when the question or evidence changes. Skip reviewer sessions and
routine work without a review request or significant consequences. Preserve all
implementation checks and authority limits.

## Select the execution structure

| Structure | Use when | Execution |
|---|---|---|
| **Direct** | One bounded operation has understood effects and a checkable result. | Inspect context, think through the [build principles](build-principles.md) the change touches, act, verify, review the full diff against the request and those principles, correct what the review or checks find and rerun them, report evidence. No full skill load unless another requirement needs it. |
| **Fixed chain** | Dependent steps and boundaries are known before execution, including predictable multi-file changes. | State goal and acceptance checks, give a short ordered plan, execute with relevant intermediate checks, verify the integrated result and required reviews, report outcome and limits. Keep execution in the lead session by default. |
| **Adaptive orchestration** | Investigation changes the decomposition, workstreams need dynamic integration, or risk/uncertainty requires the full protocol. | Load the canonical skill; run Assess, Plan, Execute, Review, Iterate, Learn. Choose each next action from observed tool/test feedback within the accepted goal and budget. |

**Every structure keeps a review-and-iterate cycle** (owner rule 2026-11-19). A
lighter path drops ceremony, never the cycle: after the change, review it against
the request and acceptance checks, correct each actionable gap, and rerun the
affected checks until they pass or a stop condition below fires. Direct work's
floor is the lead reviewing its own full diff; a fixed chain's floor is the
independent review below; adaptive runs use Phase 4 Review and Phase 5 Iterate.

The fixed-chain review floor is relevant executable acceptance checks plus one
scoped independent review of the changed files and integrated result. Reuse an
already-required independent review; do not add a duplicate round. If that review
is unavailable, report it owed and the run partial. Apply the existing 2h default
budget unless the user sets another. A failed correction with no new evidence
ends blind retries: reassess and escalate to the adaptive protocol if further
investigation is needed. Budget exhaustion ends the run with remaining work stated.
After any failed check, reassess before retrying. Follow the canonical skill's
"Question-led inspections and investigations" search-and-batch rule; only rerun
after the evidence supports a correction. Read only that section when needed.
A local correction does not by itself require restarting the phase ledger.

For direct and fixed-chain work, do not load six-phase references, create a phase
ledger, drain unrelated work, or start cross-run mining solely for the workflow.
Existing explicit obligations still apply. Finish when the requested outcome and
required checks are met. Record structure and reason in the existing plan/run
record. Direct work may use the short readback when no record exists; fixed
chains retain the run record described below.

Inspect uncertainty with a bounded read or probe before selecting. Escalate when
unknown dependencies, conflicting ownership, or failed checks invalidate the plan.
Preserve completed evidence and remaining budget; do not restart or repeat passed
checks without a relevant change. A local defect with a known correction can stay
in the fixed chain.

For a consequential staffing choice use the optional `scripts/route_decision.py --work-signals <file>` [example](../../../docs/plans/2026-11-16-quality-first-workflows.md#how-to-use-the-implementation). Treat advice as input to existing authority, capacity, independence and scope checks. Never create a file merely to route a trivial task.

## Add patterns only when useful

**Parallelization** adds independent tasks with disjoint ownership, or independent
review when required, to either a chain or adaptive run. Honor host delegation limits and capacity. Sequential execution remains valid when delegation is
unavailable; a required independent review stays owed, never becomes a self-review
pass. Before any dispatch, load the repository-root
`references/model-tier-mapping.md` section "Model preferences and bounded workers";
use its existing tier pins and capacity/permission checks.

**Evaluator–optimizer** is the iteration half of that cycle and is always on: when a
test, grader, or scoped reviewer identifies an actionable gap against acceptance
criteria, it runs. Correct the gap and rerun
affected checks. Stop on acceptance, budget exhaustion, or existing non-convergence
limits. Repeated unchanged feedback requires reassessing the cause. Additional
review rounds need a named uncertainty; prose approval alone proves no behavior.

## Quality first, then user effort and efficiency

The objective is a materially better user outcome than the same model with its
native tools and no added loop. Minimize user corrections and repeated questions;
compare latency and tokens alongside quality, never use them to excuse a quality
regression. A passing closeout record, longer review, or more tests alone does not
establish better code. Define acceptance from the user's goal and preserve existing
behavior, maintainability, and delivery requirements where applicable.

When changing an existing API, file format, or persisted data, set
`compatibility_preservation: true` in the review context. Consume the returned
`review_focus` in the existing review: compare old and new behavior on copied
representative inputs and test the new contract. This focus addresses the observed
legacy-data failure; it adds no extra review stage. If real historical inputs are
unavailable, report that coverage gap. Do not extrapolate an extreme synthetic
input into a common requirement without task evidence.

Keep routing and recall decisions in the existing `--harness-json` object: selected
structure and reason, relevant tool/workflow revisions, preference/context source
references, recalled item IDs and which were actually used, rejected candidates,
and remaining uncertainty. Existing memory-facade read telemetry records exposure;
a returned memory or an opened file is not evidence that it improved the result.
Use task-relevant recall at assessment and again after a failure invalidates the
plan. Save execution progress with context snapshots, not as a user preference.
Explicit current instructions supersede learned preferences; stale evidence must
be refreshed. No new memory backend, timer, or always-on process is required.

For a learned workflow comparison, use the existing experiment `created` row's
optional `workflow_contract` and each run's `harness.workflow_evaluation`. Run
`python3 scripts/workflow_evidence.py --workdir <repo> --experiment <name>` from
the plugin root. Its output explains every exclusion, missing measurement and
per-case delta. Learn consumes the same evaluator when sample sweep is enabled. A completed review
is recorded in the existing experiment log; unchanged evidence does not dispatch
the same review again while that receipt remains in Learn's retained log window.
Truncation is reported and can cause re-review; changed evidence is reconsidered.
A workflow contract cannot fall back to the older outcome-based comparison.

Freeze before execution: case IDs and snapshots, unique baseline/candidate run IDs,
held-out assignments, checker and
manifest hashes, baseline/candidate workflow revisions, a meaningful positive
minimum quality gain, and the required pair count. Choose the gain and sample
size from the task's consequences and planned evaluation, not after seeing scores.
Record the no-loop baseline configuration and freeze receipt. Match model and
served identity, effort, host, available tools, permissions, budget, checker,
allowed memory corpus, preference snapshot, intervention-count definition, and task
family. Count post-request user messages needed to correct, clarify, approve or
recover; exclude the initial request, automated messages and new user scope. Match opportunities,
not the actual tool calls or memories selected: those are treatment behavior.

Quality is an externally checked 0..1 score under the frozen rubric, separate from
`accepted` and `completed`. Record user interventions explicitly under that same counting definition; omitted telemetry
is unknown, not zero. Preserve timeouts, failed attempts, all assigned arms, resource
costs and measurement evidence. Development/posthoc checks generate hypotheses;
fresh held-out tasks evaluate them. Do not train and validate on the same cases.

New studies use the [dimension and resource policy](../../../docs/plans/2026-11-16-quality-first-workflows.md#how-to-use-the-implementation). A measured tie or subthreshold gain requires the frozen resource improvement and no regression. Legacy evaluation requires all assigned pairs, the prespecified quality gain, no
per-case quality regression, accepted completed candidates, and measured user
intervention counts that do not increase. Count does not measure user time or
difficulty; those remain separate coverage gaps. Time/token deltas remain separate, including null
for unknown. A qualifying result is only `review_candidate`: independent review
must validate cited hashes, oracle quality, task representativeness, identity,
absence of leakage and applicability before any promotion. Legacy observational
candidate scores do not prove improvement over no-loop execution. Existing explicit
promotion authority remains unchanged. Re-evaluate on changed context or observed
regressions; never silently expand a learned workflow's task scope.

The executable schema and writer-to-Learn example are in
`scripts/workflow_evidence.py` and `scripts/test_workflow_evidence.py`. They use
existing run and experiment stores; no second learning ledger is created.

## Memory across occasional runs

Reuse the `scripts/memory_facade/` recall API, `scripts/context_snapshot.py`, and existing task
progress, resolved from the plugin root. Full store details live in repository-root
`references/memory-systems.md`. For bounded
work, retrieve goal-relevant decisions or incidents when prior context matters.
For adaptive work, use the canonical context bootstrap. Do not load full histories
or require a memory backend for an unrelated small task.

Keep user instructions separate from observations. Save pointers to facts that
can be looked up again and refresh mutable source state before relying on it.
Task progress records the goal, completed work with evidence, next action, owed
verification, and pending approvals. Save progress through the existing context
mechanism before handoff or interruption. Memory cannot grant authority, satisfy
a review, or prove an external effect.

Progress belongs in the run/context record, not automatically in host memory.
For direct or fixed-chain work, record the run and its in-run Learn reflection
receipt in one fast native step with
`"${CLAUDE_PLUGIN_ROOT}/bin/native/bl" closeout --workdir "$PWD" --structure <direct|fixed-chain> --goal "<goal>" --reason "<why>" --check-cmd "<cmd>" --execute-checks [--auditor-verdict yay] --json`
(or `python3 scripts/bounded_closeout.py ...`, which wraps the native `bl closeout`
path and falls back to `python3 -m scripts.write_run_entry` `--harness-json <file>`,
`review_trigger`, `owed_verification`, and `run_close_lint` without creating a
second run schema or phase ledger). Direct single-file work may still use a short
readback when no `.build-loop/` record exists. Do not promote the record into
curated memory.

Curated lessons need evidence, scope, freshness, and supersession information.
Use existing authorized writers and memory policy; preserve any host requirement
for an explicit request to save memory. Keep run artifacts separate from curated
memory. Learn/daydream curates across runs at its existing cadence or on request,
not on every bounded task.

Event inboxes, timers, and outboxes are optional infrastructure for authorized
unattended work. Interactive routing does not install schedulers or start daemons.
Resuming a saved task supports continuity without always-on execution. If
unattended operation enters scope, assess existing host event delivery,
deduplication, worker ownership, permissions, and delivery receipts first.

## Evidence boundary

Adapted from [Anthropic's workflow patterns](https://www.anthropic.com/research/building-effective-agents)
and [cross-run primitives](https://claude.com/resources/articles/building-always-on-agents).
This is a testable policy, not a demonstrated performance improvement. Compare
old/new routing on matched task snapshots, model/effort, host, delegation,
permissions, budgets, and memory conditions. Measure external acceptance,
completed required reviews, time, tokens, correction turns, and recovery
separately. Include failures/timeouts and a fresh representative task before
claiming general effectiveness.
