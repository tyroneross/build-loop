# Build Loop product decisions

The [North Star](../NORTH_STAR.md) governs product direction. Record every owner-approved wording change in [North Star history](NORTH-STAR-HISTORY.md). The [preferred process](PREFERRED-PROCESS.md) describes how to build and test each increment.

## December 19, 2026 · Integration decisions

All four Codex sessions passed the save-state checks. Guided runs took 42.8 versus 32.4 seconds on MacBook Pro and 72.1 versus 53.6 seconds on Studio. Both guided runs consumed more uncached input and output tokens. See the [integration record](plans/2026-12-19-local-main.md) for scope and limitations.

- **Favor direct execution for bounded fixes.** The guided path added cost at equal observed acceptance on one fixture. Model parity and broader quality remain unverified. Repeat on a shared dependency with identical acceptance criteria and record rework, elapsed time and tokens before expanding the default.
- **Protect quality first.** A missed requirement, security flaw or broken integration disqualifies a faster route. Start with one representative result and the first real consumer. Widen the sample when risk or evidence warrants it.
- **Keep reversible work moving.** Record the pending question, rationale and rollback path. Continue independent tasks or build a local preview. Require approval before irreversible changes. An unanswered preview grants no permission to publish.

Track follow-up work in the [roadmap](../ROADMAP.md). Append a dated decision with its evidence when a default changes.

## December 19, 2026 · Execution efficiency

Make execution efficiency a decision on every workflow. The [host comparison](plans/2026-12-19-execution-efficiency.md) showed that a helper can add work when agents need extra reads. Prefer the cheapest path that verifies the same outcome. Provide complete short diagnostics, defer dependent work after failure and preserve native batching. Reconsider automatic selection only after matched successful integrations. No persistent shell, implicit success cache or background transcript collection is enabled.

## December 20, 2026 · Prioritize the constraint

Use the [highest-ROI next step](../skills/highest-roi/SKILL.md) when choosing what to improve. The owner requested an outcome-based process that values conditional interventions and matched evidence. The [Rally case](EXECUTION-EFFICIENCY.md#lessons-from-a-failed-release-check) supports faster recognition of existing evidence. The broader claim that targeted context improves repair recovery remains a hypothesis. Preserve the approved North Star and every required quality check.

## December 20, 2026 · Conditional diagnostic context

Keep a standard retry available when requirements are already complete. The [paired trial](../experiments/paired-recovery/README.md) produced one accepted repair per arm across two machines after blind review. A subsequent diagnostic cleanup broke a strict response format. Preserve the raw output requirement and verify the consuming workflow. Revisit the choice when a missing contract changes recovery on fresh tasks.
