# Preferred development process

The [North Star](../NORTH_STAR.md) defines the outcome. These practices describe how we pursue it. Record changes to these preferences here with the reason. Change product wording only through the [North Star history](NORTH-STAR-HISTORY.md).

## Before building

1. Review the goal, existing code, reusable modules and active work. State the smallest useful plan and define what would prove or disprove success. Keep code, tests and tools near the behavior they own.
2. Start independent work in parallel where it improves delivery. Consider expertise, task complexity, hardware, software, context and integration costs. Reuse eligible workers. Give each a short brief with ownership, dependencies, acceptance and a return path.
3. Flag pending questions immediately. Continue independent work. For reversible development choices, record the assumption, rationale, alternatives and undo step for later review. Keep live data and consequential releases protected.

## Execution efficiency

Use the working directory and relative paths. Keep independent calls parallel. Never prepend shared path exports. Scope variables to children or define them once in a task script. Preserve every exit status and wait for completion. Use the [execution guide](EXECUTION-EFFICIENCY.md) to avoid repeated inspection and verification.

## Dogfood each useful increment

Install the verified increment with a rollback path on the MacBook Pro and Mac Studio when testing these products. Check the revision the host actually loads. Build the next increment on the tested one. Use fresh real LLM sessions with the ordinary task and installed guidance. Keep the expected commands and answers out of the task. Distinguish native discovery from prompted or scripted runs.

Start with one representative workflow. For coordination changes, test on each Mac and across them. Trace one assignment through receipt, action, status, verified result and handoff using its original ID. For shared changes, verify the combined behavior. Fix the first meaningful miss before expanding. Add contrasting cases or a larger sample only for a decision, risk or measurement that warrants it.

For comparisons, freeze inputs, model, tools and acceptance. Compare native execution and the proposed approach. Measure quality first, then elapsed time, tokens, compute, cost, interventions and rework where observable. Do not infer a general improvement from one trial.

## Design and verify

Choose the most suitable language and method. For programmatic work, expose inputs, units, assumptions, variables, outputs and rerun steps. Check results independently. Use live state, events and logical triggers. Keep safety expiry, cancellation and bounded recovery for missed signals. Test affected workflows and relevant dependencies. Reuse existing tests and avoid unrelated suites unless a governing release or risk check requires them.

## Pick the next improvement

Work backward from verified delivery. Use [the highest-ROI next step](../skills/highest-roi/SKILL.md) to spend effort on the limiting constraint. State the control, uncertainty and rejection condition. Reassess when new evidence arrives.

## Report and close

Lead with the key takeaway, then give the evidence, limitations and next decision or options. Show actual output when feedback matters. Separate source, installation, runtime and acceptance. Review worker results, integrate valuable work into local main and verify again. Reuse compatible servers and close only owned ones after the last consumer. Retain evidence and credible reuse or rollback assets. Retire superseded temporary builds, workers and merged worktrees after ownership and recovery checks.

See [execution evidence](plans/2026-12-19-execution-efficiency.md) for the observed cost of retries.

## History

- 2026-12-19 — Recorded the owner's preferences for incremental two-Mac dogfooding, real-agent comparisons, early feedback, resource use, scoped tests, reversible progress, cleanup and takeaway-first reporting.

- 2026-12-19 — Recorded the owner’s shell and execution preferences after a missed blocker caused repeated verification.
- 2026-12-20 — Adopted the owner’s outcome-first prioritization method after a costly repeat verification.

- 2026-12-20 — Continue authorized work after results, failures and resumptions. Reassess competing paths without requiring another prompt. Preserve approval limits and stop unchanged retries.
