# Workflow detail

Situational rules for [workflow selection](workflow-selection.md). Read only the section
the selector or a phase guide sends you to.

## Evidence methods

Deliver exceptional software that fulfills the user's intent. Use as much reasoning or compute as improves that outcome within authorization and budget. At equal quality require a measured improvement in time, cost, compute or user effort. Unknown quality cannot establish a tie.

1. **Define success.** Name the user outcome and what must stay true. Preserve the original comparison, units and success condition. Answer an exact claim as equality first. Never silently replace it with a threshold or rounding tolerance. Check intent, correctness, user experience, edge cases and recovery, integration, security, performance at expected scale, and engineering quality. Identify applicable risks and observable evidence. Explain exclusions. A critical failure vetoes an otherwise good result.
2. **Find the owner.** Inspect the repository hierarchy, callers, existing abstractions and tests before adding files. Put changes beside the behavior they extend. Preserve dependency direction. Use import cycles, churn or dispersed edits to investigate confusing boundaries. Entropy depends on how files are grouped and sampled. Never reorganize solely to improve a score.
3. **Choose the method.** For calculations, bulk analysis and repeatable checks, prefer a reproducible programmatic method. The agent chooses the language, tooling and algorithm that best fit the task, available environment, precision, scale and cost. Check inputs, units, duplicates and exclusions. If plausible rules give different answers, include the deciding assumption alongside the result even in a brief reply. For example, when a failed event later succeeds under the same ID, state whether filtering or deduplication came first. Show the smallest distinguishing case when the rule is unclear. Give the model the relevant evidence, contradictions and gaps for judgment. Verify an apparent absence with another method before relying on it.
4. **Ask what could disprove the claim.** Choose the cheapest decisive check first. For a bounded behavior try a representative success and the most revealing boundary or failure. Stop optional exploration when the decision is settled. Preserve required checks, high-risk cases, independent review and final integrated verification. Expand on surprises or missing coverage.
5. **Match evidence to the claim.** For a population estimate, define the population, error tolerance and sampling plan first. Randomly sample within relevant groups, record the seed, weight by prevalence and inspect rare critical cases separately. For causal comparisons, freeze cases and outcomes, block by host and task, randomize or counterbalance order and isolate the change. Check interacting factors together when needed. Set a stopping rule before collecting outcomes. Two probes can falsify a claim without estimating a failure rate.

Report the finding first, then evidence, uncertainty and next action. Spend more when the next check could change the decision or reveal consequential harm. Avoid repeating checks that add no information.

Make the method easy to rerun. Identify the inputs and units, define variables and assumptions, and specify the outputs and how to interpret them. Provide the command, expression or code reference needed to reproduce the result. Include seeds, dependencies or tolerances when they affect reproducibility. Reuse a suitable tool or build one when useful. For a one-off use scratch space. Keep a reusable tool with its owning module and tests. Check an independently derived example and a deliberately wrong result. Never let the implementation supply its own only oracle. A tool is optional when direct reasoning is clearer.

## Show the first result before scaling

For a knowledge graph, retrieval result, design or other judgment-heavy output, start with one real representative result. Show the actual artifact or excerpt and the intended user task. Preserve the exact relationship in the source. Lead with unknown if the requested fact is missing. State the supported relationship separately and never infer a stronger one. Add a contrasting case only if it clarifies a choice. A clear miss stops the batch. Capture the specific defect, correct the cause and rerun that case before expanding. If the decision depends on the owner's taste, ask at this point and continue independent work. Silence is not approval.

If owner feedback is pending or the first result is wrong, stop the sample at one and work on another task. Never precommit to a batch size. Once the direction works, select a few meaningfully different uses only if needed. State which uncertainty each adds. Stop when the decision is clear. Run larger studies only for remaining risks, required coverage or a justified statistical claim. Sampling subjective results never substitutes for integrity checks on every record when those checks are cheap.

## Previews while feedback is pending

Flag the question immediately. Hold only the affected action. Continue independent work. For a reversible development choice, use an isolated preview with synthetic data, log why it fits the goal and how to undo it, and show the actual result for keep, change or reject. Check the undo against the actual change. For a newly created disposable preview, remove only that preview to undo it and keep the decision history separately. For edits, restore just your change. State when the host must verify the result. Prototype distinct alternatives when seeing them would make the choice easier. Leave live data, external effects and consequential releases pending explicit authority. See [continuation and review](../../../references/keep-going-policy.md#pending-feedback).

## Learned workflow comparison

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

Keep routing and recall decisions in the existing `--harness-json` object: selected
structure and reason, relevant tool/workflow revisions, preference/context source
references, recalled item IDs and which were actually used, rejected candidates,
and remaining uncertainty. Existing memory-facade read telemetry records exposure;
a returned memory or an opened file is not evidence that it improved the result.
Use task-relevant recall at assessment and again after a failure invalidates the
plan. Save execution progress with context snapshots, not as a user preference.
Explicit current instructions supersede learned preferences; stale evidence must
be refreshed. No new memory backend, timer, or always-on process is required.

## Evidence boundary

Adapted from [Anthropic's workflow patterns](https://www.anthropic.com/research/building-effective-agents)
and [cross-run primitives](https://claude.com/resources/articles/building-always-on-agents).
This is a testable policy, not a demonstrated performance improvement. Compare
old/new routing on matched task snapshots, model/effort, host, delegation,
permissions, budgets, and memory conditions. Measure external acceptance,
completed required reviews, time, tokens, correction turns, and recovery
separately. Include failures/timeouts and a fresh representative task before
claiming general effectiveness.
