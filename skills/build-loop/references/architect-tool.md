<!-- SPDX-FileCopyrightText: 2025-2026 Tyrone Ross, Jr <46267523+tyroneross@users.noreply.github.com> | SPDX-License-Identifier: Apache-2.0 -->

# Use Agent Architect as a tool

Build Loop is the orchestrator. RossLabs Agent Architect is an optional tool that Build Loop calls. Build Loop decides when to call it, judges the result and owns every next step. Architect never calls Build Loop, edits source or decides whether a run continues.

## Find it

Use the first that works, and record the choice in `state.json.architecture.architect`:

1. `availablePlugins.agentArchitect` is true: `<installPaths.agentArchitect>/bin/architect`.
2. `command -v architect` succeeds and `architect --version` prints `architect <version>`.
3. Neither: record `not-run: architect unavailable`, continue with `architecture-scout`, `plan-critic` and Simplify, and state the gap in the Report. Never install or build it during a run.

## When to call it

Match the call to the need. When no row matches, skip Architect and record nothing.

| Trigger | Call |
|---|---|
| The plan adds or moves a component, process, service, store or public boundary | Scan, impact and design, then assess after the build |
| The user asks for an architecture review or design comparison | Scan, impact and design. Assess only when a build follows |
| The plan is high-stakes under the `plan-critic` rule in [phase 2](phase-2-plan.md) | Scan and impact |
| The plan changes a function or interface other files use, in Rust, Swift, Java or C/C++ | Scan and impact, because Build Loop's own scanner does not parse these languages |
| The user asks for a data-flow trace or architecture diagram | See Deeper review |

A small reversible edit inside one component does not match, in any language.

Keep `architecture-scout` for routine file-level impact in Python, JavaScript and TypeScript. Use Architect for function calls, other languages and cited evidence. It finds environment, file, network and process links only in Rust and Swift, so trace Python, JavaScript and TypeScript data flow in the source. Build Loop's `service-call` links match text, including tests and comments; confirm each one in the source. Architect skips tests unless the scan has `--include-tests`; add it when the question is which tests a change affects. An edge missing from either graph is unknown, not absent: search the source before treating a component as unused or a change as safe.

## Before code (Phase 2, before `plan-verify`)

Keep Architect output in a new private directory outside the repository. Create it with `mktemp -d` and record its path in `state.json.architecture.architect`, because shell variables do not last until Phase 4. `OUT` below is that path.

```bash
architect scan --no-llm --lsp off --out "$OUT/before" "$PWD"
architect impact "<file>::<symbol>" --packet "$OUT/before/graph.json" --json   # or just <file>
architect design validate "$OUT/design.json"
architect design compare "$OUT/design.json"
architect design handoff "$OUT/design.json"
```

1. Scan, then query the components the plan touches. If a symbol returns `unknown symbol`, query its file. Architect leaves out functions it cannot identify with certainty. A greenfield repository skips the scan.
2. When the table calls for a design, write `design.json` in the `rosslabs.architect.design.v1` format described in Architect's `docs/DESIGN.md`. Set `baseline` to the scan's `packet_id` and revision. With no scan, use `null` and list at least one assumption. Include the proposed design and the simplest design that meets the goal. When the current structure could meet the goal, include it as an alternative.
3. Apply the over-engineering test below. Architect validates structure and lists tradeoffs. It does not judge whether a design is necessary, so a `valid` result is not approval.
4. Copy the selected alternative, its cited evidence and each step's acceptance checks into the plan. `plan-verify`, `plan-critic` and `scope-auditor` still run.

## Over-engineering test

This applies the existing [build principles](build-principles.md) and [pay-it-forward gates](pay-it-forward-arch.md) to a design. It adds no new gate.

A design is over-engineered when it contains a part that serves neither a current requirement nor a named future capability in the roadmap, PRD, `intent.md` or the user's stated goal. For each new component, layer, dependency, setting or service, name:

- the requirement, constraint, measured load or named capability that fails without it
- why the existing owner cannot do the job (the plan's `## Reuse assessment` answers this)

Cut a part that has neither. "Future flexibility" is not a named capability. Security, data integrity, recovery and accessibility needs are requirements. A design that drops a requirement is under-engineered.

## After code (Phase 4, Sub-step D)

Run this only when Phase 2 produced a design.

1. Scan the built code:
   `architect scan --no-llm --lsp off --out "$OUT/after" "$PWD"`
2. In a copy named `built.json`, set each component's `observed_node_id` to a node ID from the new scan. Bind at the level the planned relationship uses: a `calls` relationship needs function IDs, an `imports` relationship needs file IDs. Never match by name. Keep the planned design unchanged.
3. Compare:
   `architect design assess "$OUT/built.json" --packet "$OUT/after/graph.json" --root "$PWD"`
4. Read `unplanned_observed_edge_ids` first, whatever the status says. `implemented` means the planned links exist. It can still appear when the code also bypasses the plan.

| Result | Build Loop's action |
|---|---|
| Any unplanned link | Compare each one with the plan. Accept it with a reason, or fix the code in Iterate. |
| `implemented`, no unplanned links | Cite it in the Report as static evidence. Behavior still needs tests. |
| `partial` or `unknown` | Check the binding level, then the source. This is not a failure and not a pass. |
| The command exits with an error, including source that changed since the scan | Rescan once. If it fails again, record `not-run` with the error and continue. |

## Deeper review

For redundant workflows, duplicated work or a diagram someone will read, dispatch `rosslabs-agent-architect:architect` with one question, the repository path, the revision and the expected output. Treat its report as evidence to check. Build Loop makes the decision.
