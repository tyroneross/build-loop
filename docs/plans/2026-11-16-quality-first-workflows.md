# Quality-first workflow learning

## North Star

Build exceptional software that fulfills the user's intent. Spend more when the expected benefit warrants it within the authorized budget. When quality is equal, require a measurable improvement in resources or delivery. Preserve independent checks on intent, correctness, user experience, edge cases and recovery, integration, security, performance at scale and maintainability.

## Roadmap updated December 19, 2026

1. **Adapt execution to the work.** Start with the simplest route that covers the risk. Let agents choose the language, tools and algorithm for calculations, bulk analysis and verification. Favor repeatable methods with explicit inputs, variables, units, outputs and a way to rerun them. Evaluate whether another agent can reproduce and check the result. Seek a decisive counterexample before widening a sample. Show one real result for subjective decisions. Record reversible assumptions and keep unrelated tasks moving.
2. **Measure what changed.** Freeze the task, original inputs, checker, quality floors, efficiency target, interventions and model context. Compare against the same model with native tools. Measure actual rework, elapsed time, uncached and cached context, worker setup, cost and any failures. Include the integrated product and observed user journey. Preserve unknowns.
3. **Learn continuously.** Form a specific hypothesis from recurring failures. Run a cheap falsification case, then a matched comparison on fresh representative tasks. Repeat noisy comparisons with counterbalanced order. Use the existing DOE generator for interacting factors when a simpler test cannot separate them. Confirm screened effects on new data. Send only qualifying results for independent review. Apply approved improvements narrowly and recheck after regressions or environment changes.

## How to use the implementation

The [selector](../../skills/build-loop/references/workflow-selection.md) covers all three routes. For a consequential staffing decision, pass a JSON file to `python3 scripts/route_decision.py --work-signals signals.json`. The output is advisory and does not launch workers. The existing plan-tier CLI remains separate.

```json
{"uncertain":false,"high_risk":false,"dependent_steps":true,"independent_work":true,
 "independent_review":true,"specialist_needed":false,"reusable_session":false,
 "saved_seconds":9,"overhead_seconds":15,"setup_tokens":18000,"remaining_tokens":24000}
```

Estimate the marginal worker's avoided critical-path time and total startup, communication and integration time. Estimate extra context against the remaining authorized token allowance. Use null for missing estimates. This example keeps implementation with the lead and preserves independent review. Set reusable_session only if the existing session has the required expertise and permission, preserves independence and offers useful context. Reuse an eligible worker when useful. If expertise is required but capacity is unknown, keep that part pending and continue elsewhere.

For new matched studies add this example `quality_policy` inside `workflow_contract`. Set floors from the task before observing results. These numbers only illustrate the format.

```json
{"floors":{"intent":1,"correctness":1,"resilience":0.9,"integration":1,"security":1,
 "performance":0.9,"engineering":0.8},"excluded":{"experience":"Internal batch converter with no user interface"},
 "metric":"tokens","minimum_saving":0.15}
```

Record a matching `dimension_scores` map, `cost_usd`, `tokens`, `duration_s` and the existing quality, intervention and acceptance evidence for both arms. Include measured proof for each score. Critical failures must fail acceptance. Scores alone cannot certify safety. Keep `minimum_quality_gain` positive. Every applicable dimension must meet its floor and avoid regressions on every case. A quality gain may cost more. For a tie or a smaller nonnegative gain below the quality target, both arms must be accepted, every pair must meet the frozen fractional saving in tokens, duration_s or cost_usd, and no measured resource may increase. This is a conservative review rule. Noisy or missing measurements need further evidence. Older contracts retain the gain-only rule.

## Evidence and remaining work

Fable's independent source review identified existing routing, evaluation and DOE components. It proposed a case bank, repeated comparisons and outcome-informed scheduling. Start with one decision-changing case before investing in larger studies. The existing selector and Learn runner remain authoritative. This release adds advice and comparison rules. It does not automatically estimate staffing costs, infer causal improvement or change thresholds. A held-out study of actual engineering outcomes remains necessary before making those claims.

The following records describe the earlier implementation and pilot.

## Implemented scope

- `scripts/workflow_evidence.py` evaluates optional matched evidence in existing
  run records. It writes no separate state store and makes no model calls.
- `write_run_entry` validates `harness.workflow_evaluation` before persistence.
  An accepted observation must agree with the run's pass outcome.
- Learn consumes `workflow_contract` from the existing experiment's created row
  before legacy score paths. Missing or malformed evidence cannot fall back to
  generic pass/partial/fail scores. A result can request independent review;
  it cannot activate a workflow or authorize memory changes.
- Frozen assignments name both run IDs for every case. Relevant missing records,
  uncontrolled experiments, mismatched context, unknown quality/interventions,
  incomplete candidates and per-case regressions prevent qualification.
- The contract pins distinct workflow revisions, native baseline configuration,
  execution-config and trace hashes, checker/manifest hashes, a positive quality
  threshold and a prespecified sample. Review authenticates cited evidence;
  matching JSON does not authenticate a trace or establish population superiority.
- Completed reviews are recorded in the existing experiment log, keyed by evidence
  and artifact hashes. Unchanged evidence is not reviewed again while the receipt
  remains in the bounded retained log window. Changed artifacts/evidence may be
  reconsidered. Truncation can cause re-review and remains visible.
- `review_trigger` provides conditional existing-behavior compatibility checks in
  the existing review. Numeric confidence/size uncertainty remains visible;
  existing review obligations and nullable boolean semantics remain intact.

Routing reasons, tool choices, preference references and recalled/used item IDs
remain in existing harness metadata. Memory-facade recall and context snapshots
retain their ownership. Memory exposure does not establish usefulness. This change
adds no scheduler, daemon, automatic promotion or new harness dependency.

## Fresh pilot

Four counterbalanced attempts compared direct Sol medium with the same requested
model plus a focused compatibility procedure on two newly authored legacy-state
coding tasks. All attempts used the same native runtime and a 180-second budget.
Nine oracle controls passed their expected verdicts before candidate execution.
The manifest, tasks, graders, references and runner were frozen before calls.

| Task | Direct | Procedure | Frozen correctness |
| --- | ---: | ---: | --- |
| SQLite delivery updates | 72.92 s | 104.99 s | Both passed all 36 checks |
| JSON delivery updates | 79.98 s | 124.57 s | Both passed all 49 checks |
| Total reported tokens | 322,587 | 477,477 | No observed quality gain |

All four runs completed normally. An independent trace audit found no observed
hidden-answer access or prohibited effects. Both direct runs independently
performed substantial compatibility checks; both procedure runs followed the
procedure. Failures and recoveries inside attempts remain in raw traces.

These are two designed tasks with one call per arm, targeting a prior diagnostic
failure. They are exploratory transfer cases, not a representative or blinded
population sample. Served model identity, billing and human effort are unknown.
The treatment combined an instruction with a prior lesson; it does not isolate
memory retrieval or prove a long-term learning effect. No extra calls were made
in pursuit of significance. The procedure earned no mandatory routing promotion.

Retained local evidence: `~/dev/research/runs/loop-quality-20261116/`, including
`fresh-pilot/manifest.json`, `fresh-pilot/results.jsonl`,
`statistical-review.md`, and `implementation/`. Earlier evidence remains unchanged
under `loop-options-20261115/`.

## Scope and lifecycle

Follow [behavior and resource rules](../../skills/build-loop/references/workflow-selection.md#match-behavior-and-resources-to-the-work). Prefer live state and demand-driven updates. Bound failure recovery and access lifetimes. Keep related behavior together so changes and verification stay local. Judge the approach by missed transitions, regressions, duplicate launches, time to useful feedback and resources left behind. Verify that borrowed services survive and owned ones stop. Retain artifacts according to [expected reuse and recovery needs](../../references/build-output-retention.md#finish-the-run).

## December 19 development checks

Fresh Codex sessions on a MacBook Pro and Mac Studio used staged guidance on synthetic fixtures. On 12,002 rows, one first answer treated an exact claim as a minimum. After clarifying the comparison, both rejected the $500,000 claim and computed $508,528 after deduplication. Both fixed a separate search bug while leaving a navigation choice pending and a protected fixture unchanged.

Claude Haiku 5.5 saw one relationship at a time. Final responses preserved maintenance and left ownership unknown when the source only named a maintainer. A separate structured trial exposed an incorrect undo description. After revision both models named only the disposable preview for deletion. The harness removed it, verified the register survived and simulated both confirmation and override. The models did not execute the rollback.

These checks exercised supplied guidance and scripts. They do not establish automatic host discovery, production safety, typical time savings or superior model performance. The next comparison should measure an integrated task with and without guidance under matched conditions.

## Validation and next evidence

Behavioral tests exercise the real run writer, public Learn entrypoint, evaluator,
review attestation and repeated-review suppression. Independent architecture and
cross-vendor review challenge the source; the self-modification gate checks the
final owned change set before local integration. Test receipts are retained with
the run, separate from model-performance evidence.

A future learning study must freeze a discovery set, distinct held-out tasks,
repeated assignments, preference/context applicability and intervention-count
rules. Compare cold execution against selective learned recall while keeping
allowed tools/memory opportunities matched. Record selected/used memories,
corrections, external quality, total resources and failures. Expand coverage when
new evidence reveals a gap; retain, revise or withdraw workflows based on those
results. The current pilot does not justify replacing the native executor.
