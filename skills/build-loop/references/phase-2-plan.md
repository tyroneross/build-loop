<!-- SPDX-FileCopyrightText: 2025-2026 Tyrone Ross, Jr <46267523+tyroneross@users.noreply.github.com> | SPDX-License-Identifier: Apache-2.0 -->

# Phase 2: Plan (full protocol)

For selected UI intent checks, [pin the independent contract](ui-intent-contract.md) before editing. Include its SHA-256 line in the plan. Pass `--ui-contract "$UI_CONTRACT" --ui-contract-sha256 "$UI_CONTRACT_SHA256"` to step 8 using the trusted planning record. A missing or invalid selected contract blocks UI acceptance.

> Loaded from `skills/build-loop/SKILL.md` summary. Contains the full Plan phase: task breakdown, dependency graph, mockup gate, and plan acceptance.


For UI alternatives, use `scripts/ui_design_divergence.py --goal "<request>"` when it helps interpret the request. Treat `required: true` as a prompt to show distinct options. Honor the user's count and preferences. Feedback alone does not require more variants. Continue reversible development and keep consequential release decisions separate.

## Phase 2: Plan — Steps & Optimization

**Goal**: Break work into executable steps, then optimize the plan before execution.

**Reuse assessment for new code.** Before choosing a package, repo or branch, run
`python3 "${CLAUDE_PLUGIN_ROOT}/scripts/reuse_plan.py" "<goal>" --repo "$PWD"`.
Read the implementation and callers. Search adjacent packages by behavior as well as name.
Extend the existing owner first. Keep common behavior behind a small contract.
Register optional adapters at the composition root. The core must run without them.
Avoid imports between sibling modules. Require a second real use before extracting a new abstraction.
Share compatible build caches, isolate concurrent writers, and justify separate branches by lifecycle or isolation.
For new code add `--require-reuse` to step 8. Include the following section outside code fences.

## Reuse assessment
- Assessed: cite relative file paths in backticks and explain behavior and alternatives. For an empty project start with Greenfield and explain the search.
- Decision: start with reuse, extend or new and explain any missing capability.
- Core: identify the owner, stable contract and dependency direction.
- Extension: locate use-specific differences and explain placement.
- Isolation test: give a command testing core and siblings without the extension.
- Storage: specify shared inputs, cache keys, output owner, retention and expiry.

Keep the primary checkout complete. Opt into `{"worktree":{"excludeData":["Wiki/raw"]}}`
in the primary .build-loop/config.json for data-heavy projects. Pass `--include-data` to
worktree_guard.py when edits or tests need these inputs. In an existing sparse checkout,
`git sparse-checkout disable` restores tracked files. Preserve failed worktrees and report errors.

For Python projects declaring `module-boundaries.json`, the plan verifier checks static imports.
Example: `{"python":{"core":["lib/runtime.py"],"reports":["lib/reports.py"]}}`.
Declare explicit files with unique module names. Keep the composition root outside the listed files.
Rerun `python3 scripts/module_boundaries.py --repo <target>` after changes. Test removal separately.
For other languages use the project's compiler or dependency checks and the same isolation test.

0. **Consume the Phase 1 spec-router record (author selection)**: READ `state.json.intent.spec_router` (written by Phase 1 Assess step 11 per `references/capability-routing.md` §"Spec/Plan author router (intent-driven, ordered)"). Do NOT independently re-decide which author skill to call — **branch on `action` first**, then on `skill`:
   - `action: "noop"` → **terminal**: author NOTHING from the router. Skip the author/writing-plans invocation entirely and proceed to step 1's optimization work without drafting a spec. Do not fall through to `writing-plans`.
   - `action: "recommend"` → surface-only: name the recommended `skill` in the report so the lead knows what to run if it chooses, but do NOT auto-invoke it. Then proceed. (Distinct from `call`, which auto-invokes, and `noop`, which skips silently.)
   - `action: "call"`, `skill: "build-loop:spec-writing"` → invoke `Skill("build-loop:spec-writing")` to draft the plan (the `no-plan` case: `.build-loop/plan.md` absent/empty).
   - `action: "call"`, `skill: "build-loop:writing-plans"` → the plan exists and is valid; go straight to step 1 (`writing-plans` turns it into the task/dependency graph). Skip spec-writing. `writing-plans` is the external superpowers skill, not vendored here; if absent, write a structured plan inline (see `references/capability-routing.md` §"Core loop skills/assets" fallback).
   - `action: "call"`, `skill: "prd-builder"` → greenfield PRD authoring (only when `run_active == false`); outside an active run this row rarely reaches Phase 2.
   - **Fallback** (record absent — older state, or a Codex lead that skipped step 11): apply the router's own logic inline. Compute `plan_status` exactly as the signal is defined — `no-plan` when `.build-loop/plan.md` is absent/empty OR the last `plan-verify` result failed; `plan-valid` otherwise. If `plan_status == no-plan`, invoke `Skill("build-loop:spec-writing")`; otherwise skip to step 1.

   When spec-writing is invoked it walks the completeness checklist (auth guard, external API contracts, rate-limit criterion, discoverability surfaces, server/client boundary, concurrency mechanism, observability events, input validation, UI input/output contract when UI is in scope, routing-risk fields, dispatch/env-var fields, capability gap map, single-shot build guardrails, and read-before-edit map), runs `check_checklist.py` + `plan-critic`, writes the plan to `.build-loop/plans/<feature-slug>.md`. Only continue to step 1 once a plan path exists.

1. **Invoke `writing-plans` skill** for detailed task breakdown
2. **Identify parallel-safe tasks** vs sequential dependencies — build a dependency graph
   - If the graph has 2+ independent / parallel-safe chunks, write `parallel_batch:` naming the chunks that will dispatch together.
   - If the graph appears parallelizable but execution must serialize, write `parallel_skipped_reason:` with the specific dependency, tool limit, or coordination constraint.
2b. **Measured effort (gut first, then lookup)**: write your own minutes estimate for the whole plan BEFORE looking anything up, then write the chunks (`id`, `platform`, `kind`, expected `lines`, `depends_on`) to JSON and run `python3 ${CLAUDE_PLUGIN_ROOT}/scripts/effort_plan.py plan --chunks <file> --run-id <this-run-id> --record --gut <minutes> --job "<goal>"`. It estimates each chunk from past agent jobs of the same platform/kind/size (transcript-miner effort store), lays chunks into dispatch waves, and reports the critical path, serial total, and coordination notes. Use it to order dispatch (start the critical-path and longest chunks first), place an integration checkpoint after each parallel wave, and size fan-out. Put the critical path and each note in the plan. `status: unavailable` is fine; say so and size by hand. Why: on 2026-10-19 gut estimates ran 3–8x high and human-scale t-shirt sizes (XS < 1h) described jobs agents finish in 2 minutes.
2a. **Recompute resource profile**: rerun `scripts/review_trigger.py` with every planned `--changed-file` and `--lines-changed <expected-delta>`. Persist the result at `state.json.execution.resourceProfile`; promote to `high` when either Assess or Plan returned `high`. Carry its `review_steps` into Review instead of dispatching every optional reviewer by default.
3. **Map each task to intent**: state which user workflow, user-value rule, and north-star outcome it supports. Remove tasks that add complexity without clear user value.
3d. **Decision History section (every packet-backed plan)**: Read `.build-loop/decisions/<run_id>-context.json` for this run's `decision_history` and inspect relevant source sections. The shared `context-bootstrap.json` can be replaced by another run. Add `## Decision History` with one or more source-backed `- Applied:`, `- Superseded:`, `- No relevant prior decision:`, or `- Unverified:` lines. Add `- Update: record|none — <reason>`. `record` means this run will append a substantive decision at closeout; `none` means it did not make one. Cite local log `path:line`, canonical decision file, dated handoff, or verified commit. A missing or stale local log does not establish absence. `plan_verify.py` blocks a packet-backed plan without this disposition and update action.
3a. **Approach Lenses section**: For non-trivial architecture, workflow, dependency, UI/product, or long-lived interface decisions, add `## Approach Lenses` before the task list. Use the Phase 1 `.build-loop/state.json.approachLenses` summary and include:
   - **Clean-sheet best approach**: the use-case-first answer if no prior implementation debt or historical decisions constrained the design.
   - **Current-constraints approach**: the best practical answer given the repo's existing code, dependencies, tools, debt, migration risk, and delivery horizon.
   - **Bridge/backcast**: the smallest credible migration path from current state toward the clean-sheet target.
   - **Recommendation**: what to execute now and why. If choosing the constrained path, name the constraint that justifies not taking the clean-sheet path now.

   Skip only for narrow single-file fixes, pure config changes, or decisions where the two answers are identical; in that case write `Approach Lenses: n/a - <reason>`.
3b. **Depends-on (reads-from) section**: For any plan that ships code, add a `## Depends-on (reads-from)` section listing every data path, contract, or invariant the new/changed code reads. Each entry takes the form `- \`<path-or-contract>\` — verified` or `- \`<path-or-contract>\` — unverified`. Mark `verified` when you can confirm something in the repo writes that path or holds that invariant (grep, schema inspection, or test fixture confirms it); mark `unverified` when no writer exists or you cannot confirm. Any `unverified` entry is a BLOCKING unknown that must be resolved — either add the missing writer to the plan, remove the read, or add `override: reads-from-dependency` with rationale. This section is exempt for doc-only and config-only plans that name no source-code paths. Enforced by `plan-verify` rule `reads-from-dependency`.
3c. **Activation Map section**: For any plan that proposes a new *event-driven or call-site-dependent* component — a stop/SessionStart/PreToolUse/PostToolUse hook, a cron/launchd job, a watcher, a git hook (pre-commit/post-commit), a webhook, or a gate that fires on a host event — add an `## Activation Map` section. This converts build-loop's recurring failure class (machinery built, activation path never verified — a dormant WARN gated on a dict that int()'d to 0, state_finalize reading the wrong phase key, repo-level codex hooks that never fired, run-identity reuse silently skipping records) into a structural plan requirement. Each entry takes the form `- <component> — trigger: <event-or-call-site> — verified-live: yes|pending`. The `trigger:` must name the *concrete* host event or call site (e.g. `PostToolUse:Bash matcher in hooks/hooks.json`, `SessionStart hook`, `pre-commit hook in .pre-commit-config.yaml`), not an aspiration ("runs at review time"). Mark `verified-live: yes` only when you have confirmed the trigger actually fires (a live run exercised it, or a test asserts the host event reaches the handler); mark `verified-live: pending` otherwise. Any `pending` entry must map to a verification task before Report — the plan does not close while a component's activation is unconfirmed. This section is exempt for plans that propose no new event-driven machinery (doc-only, refactor-only, pure inline-logic changes); a `## Activation Map` is not required there. Add `override: activation-map-exempt` with rationale only when the section genuinely does not apply. Enforced by `plan-verify` rule `activation-map-required` (BLOCKER: missing section on a dormant-risk plan, or any entry that names a `trigger:` without a `verified-live:` key).
3d. **Capability Gap Map section**: For any non-trivial implementation plan, add `## Capability Gap Map` before the F/Q criteria. Map each changed capability or workflow to: current source of truth, target behavior, gap, build action, owned files/contracts, and validation. This is the default home for "current vs target" gap closure; avoid a separate gap-closure plan unless the user asks for one or the map is too large for the main plan.
3e. **Single-Shot Build Guardrails section**: For any non-trivial implementation plan, add `## Single-Shot Build Guardrails`. Each row names a guardrail, the failure mode it prevents, and the evidence/test that proves compliance. Guardrails must be enforceable: cite a target test, ADR, source file, acceptance criterion, or command. Generic cautions without evidence do not count.
3f. **Read-Before-Edit Map section**: For any non-trivial implementation plan, add `## Read-Before-Edit Map`. Each work item must name the files, tests, contracts, docs, or search commands the implementer reads first; why those reads matter; its connections (callers, dependencies, and shared data, config, events or commands, or `none found` with the search used); and which files are edited after. The planner reads this code before writing the plan, following [Read the code first](build-principles.md#read-the-code-first), and copies the row into the implementer brief. This keeps execution grounded in current repo state and reduces build-from-memory drift.
3g. **Risk-targeted acceptance plan**: For any non-trivial code change, load `references/targeted-acceptance.md`, write or reuse `.build-loop/runs/<run_id>/acceptance-lanes.json`, add the single machine-readable `acceptance_context` block to `.build-loop/runs/<run_id>/plan.md`, and run `scripts/acceptance_selector.py` with every expected changed file, criterion ID, named risk, and that run-local plan. Persist its compact output at `.build-loop/acceptance-selection.json` and copy the selected lane IDs plus their reasons into the plan. Missing manifest or context, substitute run paths, exit 2, context/criterion mismatch, or `verdict: incomplete` blocks Execute until the manifest covers the missing target or a declared full-suite fallback does. A full suite belongs in the plan only when the selector records `release_boundary`, `force_full`, `required_on:<boundary>`, or `fallback_for_uncovered:<targets>`; reassurance alone is not an acceptance reason.

3h. **Build Principles section**: For any plan that changes code, load `references/build-principles.md` and add `## Build Principles` with one-line answers to the questions the change touches (reuse first, one source of truth, shared core with thin adapters, shortest path, callers' contract, failure, identity, numbers, effort to risk). Copy the answers into each implementer brief. Review sub-step A checks the diff against them.
4. **Partition tasks and files MECE**: Use one grouping dimension per level (domain, layer, workflow, bounded context, adapter, or test surface). Every changed file gets exactly one owner; every required behavior, state, migration, test, and user-facing surface gets an owner.
5. **Define subagent integration points**: Where do agents need to coordinate? Where must outputs be tested together? Record interface contracts and checkpoints for every boundary. For any wave that may exceed 4 workers, record each chunk as the work map the supervisor validates: `id`, `owns` (disjoint files/paths), `interface`, `integration` (where its output is combined and checked), `done_when` (the concrete finish condition), and optionally `tier` (default `code`; use the cheapest tier that can do the chunk). Split only work the plan already understands, and only into chunks large enough that per-worker setup stays under 10% of total tokens (`resource-aware-execution.md` §"Wide waves"). Run `autonomy_supervisor.py check-partition` on it before Execute.
5a. For new or changed handoffs, identify one producer-to-reader acceptance example. See [connection check](connection-check.md).
6. **Automatic delegation**. Plan required independent reviews and useful bounded assignments under [workflow selection](workflow-selection.md#decide-whether-another-agent-helps). Respect explicit solo requests and host restrictions.
7. **Research Context gate**: read `.build-loop/state.json.researchGate`. If
   `research_required: true`, add `## Research Context` to the plan with the
   returned `depth`, `packet_path`, source policy, and
   `blocks_final_claims` value. If `packet_path` is non-null, state whether
   the packet already exists, will be created before Execute, or is unavailable
   with rationale. For current/external/API claims, verify current docs before
   coding and do not carry uncited claims into the final report.
7-share. **Share presentation gate** (every build): follow `references/share-presentation.md`, complete the applicability record and applicable surface fields, link `## Share Presentation` from the plan, and run `share_presentation_check.py` before implementation. An explicit not-applicable reason completes unrelated builds.

8. **UI input/output contract gate**: If `uiTarget != null`, load `references/ui-io-contract.md` and add a `## UI Input/Output Contract` section to the plan before mockups or implementation. The section must cover every affected screen/component and name: user inputs, system outputs, data taxonomy, CRUD/domain operation, component mapping, state matrix, modality fallback, validation/security, and traceability. If a planned UI component has no named input/output, remove it or mark it decorative with rationale; decorative controls are usually a scope error.
8-container. **UI container gate**: For every renderable UI change, including copy, add `## UI Container Contract` with `Container`, `Constrained case`, `Text fit`, and `Rendered probe` bullets as defined in `references/ui-io-contract.md`. Read the actual parent layout before setting typography. Plan the narrow or large-text probe against realistic long content; do not infer fit from string length or a detached preview.
8a. **Calm Precision core-consideration gate**: If `uiTarget != null`, the design direction must treat Calm Precision as a core decision gate before selecting structure, style mode, motion, or interaction behavior. The resulting `.build-loop/app-contract/ui.md` must include `## Calm Precision Core Considerations` with relevant principles, perceptual foundations, implementation effects, and explicit exceptions.
8b. **Recent design structures gate**: If `uiTarget != null`, load `references/recent-design-structures.md` before dispatching `design-contract-specialist`. The specialist, not the planner, selects the structure. The plan should pass the file path and any relevant mockup/screenshot/design artifacts; it should not force a named structure unless the user explicitly requested one.
9. **Mockup-first gate for major UI work**: If the plan introduces a *new page/screen* or makes a *major redesign* (changes navigation graph, primary user flow, or replaces ≥40% of an existing screen), pause Plan and invoke `mockup-gallery:mockup-session-new` to draft black-and-white mockups before any UI is written. Wait for user feedback via `mockup-gallery:mockup-feedback`; carry the selected mockup into Execute as a reference. Skip for cosmetic tweaks, copy edits, or single-component swaps. This is the documented exception to build-loop's "actions/functions only, no UI surfaces" plugin-bridging policy — mockup drafting is itself the action.

**Optimization checklist** (review the plan for these before proceeding):
- For a minimum, maximum, timeout, retry/iteration cap, rate limit or other
  restriction, compare its expected benefit with its cost. Identify the protected
  failure or required contract, units and scope, and what happens at the boundary.
  Cite measurements or name a plausible assumption as provisional. Explain what
  extra valid work a looser limit could admit and what time, memory, risk or
  contention it could add; for a minimum, explain what it prevents from ending
  sooner. Check below/at/above the boundary and define a useful signal for
  reconsidering an assumption. Keep this reasoning in existing plan/review notes;
  do not add a registry, mandatory experiment count or new runtime gate.
  Prefer removing a redundant restriction or deriving it from the actual parent
  resource/authority boundary. Host defaults and recommendations are not hard
  maxima. Preserve explicit safety, legal and user-authority requirements; data
  absence alone does not justify unbounded work. A timeout needs cancellation,
  cleanup and an honest partial/failure result, not merely a larger number.
  For content-bearing paths, distinguish complete source storage, extraction,
  indexing, candidate selection, model context, output and visible previews.
  Do not silently clip submitted or canonical content, or use word/character
  count as proof of semantic quality or completeness. Fit finite contexts with
  source-located chunks or continuation; report omitted regions, failed sources
  and cap hits with a recovery path. Cache freshness does not prove full-content
  representation. Validate citations against every source actually supplied.
  Treat an uncalibrated quality proxy as diagnostic; preserve explicit safety,
  privacy and user-authority requirements. Reuse existing plan/review evidence
  and calibrated policies rather than adding another registry or universal cap.
- Have Phase 1 early-risk findings been verified and resolved or assigned to a
  specific first check? Order read-only local gates before builds and full
  suites. State which repo-owned preflight commands were inspected and which
  are safe to run; do not infer safety from a script name.
- Can more tasks run in parallel? Unnecessary sequential bottlenecks?
- Does planned fan-out fit `references/resource-aware-execution.md` — token-led for cloud, CPU-led for local, measured usage before T-shirt fallback?
- Can subagent context be smaller? Shared reads that should be done once?
- Missing dependencies, interface mismatches, env assumptions?
- Changes that could conflict with each other (oscillation risk)?
- Is the recommendation accidentally anchored to current tech debt when a cleaner use-case-first answer exists?
- If the plan chooses the current-constraints approach, is the bridge/backcast explicit enough to prevent the compromise from becoming permanent architecture by default?
- Define coordination checkpoints where subagents must sync
- UI/API/data choices that add options, mocks, or complexity without user value?
- UI plans missing input/output coverage, state coverage, modality fallbacks, validation/security layers, or schema/API traceability?
- Missing capability gap rows: any target behavior without a current source of truth, named gap, owner, and validation?
- Missing single-shot guardrails: known failure modes without enforceable evidence/tests?
- Missing read-before-edit entries: any implementation chunk whose required current-state reads or connections are implicit?
- Acceptance lanes that do not cover every changed path, criterion, and named risk? Any full-suite command without a selector reason?
- MECE gaps or overlaps: unowned responsibilities, shared file ownership, or mixed grouping dimensions?
- Boundaries that are too tight, too broad, or missing a stable interface?
- If the plan chooses a simpler/integrated path over modularity, is there a documented `MODULARITY EXCEPTION`?

**Plan acceptance gate** — required before "Output: Plan file":

**Readback discipline**: build-loop runs `plan-verify` and `plan-critic` automatically and prefixes every plan presentation with a one-line gaps-readback. The user should never have to ask "anything missing?" — the answer is always shown first.

Readback format (one line, mandatory, before the plan body):
- `✓ Plan gaps-checked (plan-verify + plan-critic): none` — when both passes are clean.
- `⚠ Plan gaps: <N> — <comma-separated list of findings>` — when findings exist, with each item marked `resolved` or `surfaced` (resolved = fixed in this plan revision; surfaced = carried as open for user awareness).

7a. **Call Agent Architect when its triggers match.** Load `references/architect-tool.md` when the plan adds or moves a component or boundary, is high-stakes, changes shared Rust, Swift, Java or C/C++ code, or the user asked for an architecture review. Its table says which calls each trigger needs. Put the results in the plan, with the over-engineering test answers when there is a design. If Architect is unavailable, record that and continue.
8. **Run `plan-verify`** (deterministic, grep-checkable rules; now includes `no-stop-language` rule):
   ```bash
   python3 ${CLAUDE_PLUGIN_ROOT}/scripts/plan_verify.py <plan.md> --repo "$PWD" --run-id "<run-id>" --json [--require-reuse] [--ui-target <target>]
   ```
   Pass `--ui-target <target>` whenever `uiTarget != null`; this activates the
   deterministic UI Container Contract check. Omit it for non-UI plans.
   - Exit 0 → proceed to step 9.
   - Exit 1 → revise the plan to address each BLOCKER, or document an explicit override in `.build-loop/state.json.planVerifyOverride[]` with rationale before proceeding.
   - Exit 2 → treat as verifier outage; log and proceed with `plan-critic` alone plus a state.json warning.
   - `parallel-decision-record` is a BLOCKER: plans that name independent / parallel-safe multi-chunk work must include `parallel_batch:` or `parallel_skipped_reason:`.
   - Full rule list and contract: `${CLAUDE_PLUGIN_ROOT}/skills/plan-verify/SKILL.md`.
9. **Dispatch `plan-critic` agent** (non-deterministic checks): pass the plan + the JSON from step 8 so the critic doesn't re-derive deterministic findings. Critic surfaces alternatives-considered, MECE scope, marker adequacy, headline drift. The critic's emitted severity caps at WARN. **Gating is stakes-conditional (decided by the orchestrator, not the critic):** on high-stakes plans (`synthesisDensity > 5`, `triggers.riskSurfaceChange`, `stakes >= medium`, or `dispatch_tier: frontier`) those WARNs are **blocking** — Phase 2 does not finish until each is revised or explicitly overridden; otherwise they are **advisory** (today's behavior). The gate advances on objective signals only, never self-reported confidence. See `references/advisor-dispatch-ladder.md`.
10. **Emit gaps-readback** using the combined output of steps 8–9. Populate the one-line readback prefix before presenting the plan. Both passes must complete before the plan is shown to the user — never present a plan without the readback line.
11. **Dispatch `scope-auditor` agent** (Plan→Execute boundary): pass the plan + extracted commit table (with `modifies_api` per commit). The auditor is Opus + read-only; it traces every caller-site of every modified-API symbol via project-wide grep, classifies callers as in-scope / out-of-scope, and emits a `## Caller Audit (Scope Auditor)` JSON section appended to the plan. Verdict `scope_gap_found` requires plan revision (absorb missing callers into the right commit's owned-files) before Phase 3, OR explicit acceptance in `state.json.scopeGapAccepted[]` with rationale. Skip ONLY when the plan has zero `modifies_api` entries (doc-only commits). Prevents the fan-out scope-blindness defect class — see `agents/scope-auditor.md`.

**Output**: Plan file with dependency graph, integration points, optimization notes, plan-verify JSON, plan-critic findings, gaps-readback line, and scope-auditor caller audit.
