# Build Loop capabilities

**Build Loop recommends how to work and checks selected outcomes. The host controls launches, approvals and integration.**

**December 19, 2026.** All four Codex sessions passed the save-state checks. Guided runs took 42.8 versus 32.4 seconds on MacBook Pro and 72.1 versus 53.6 seconds on Studio. Both guided runs consumed more uncached input and output tokens. See [integration evidence](plans/2026-12-19-local-main.md) and [what to test next](DECISIONS.md).

| Area | Available today | Remaining gap |
|---|---|---|
| Execution | [Routing](../scripts/route_decision.py) advises on workflow and worker cost. | Estimate marginal benefit from observed outcomes across tasks. |
| Quality | [Evaluation](../scripts/workflow_evidence.py) checks matched evidence and optional per-dimension floors. | Demonstrate gains on held-out coding tasks before promoting defaults. |
| Feedback | [Decision register](../scripts/assumption_register.py) records provisional previews and surfaces pending choices. | Verify pickup in each host. A stored decision does not prove user approval. |
| Testing | [Selection](../skills/build-loop/references/targeted-acceptance.md) uses affected paths, risks and criteria. | Coverage depends on accurate declarations and dependency knowledge. |
| Resources | [Next.js probes](../references/runtime-smoke-triggers.md) can borrow a verified server. [Closeout](../references/build-output-retention.md) explains what to retain. | Other stacks have different lifecycle requirements. Cleanup still requires ownership checks. |

The [execution helpers](EXECUTION-EFFICIENCY.md) batch explicit commands, defer dependent checks, inspect one log and measure one host trace. Native host adoption and general speed gains remain open.

The [shared instructions](../skills/build-loop/references/workflow-selection.md) cover language choice, event-driven behavior, modularity, early sampling and resource use. Check actual agent behavior separately. See [pilot evidence](plans/2026-11-16-quality-first-workflows.md) and [next steps](../ROADMAP.md).
