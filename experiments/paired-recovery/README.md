# Paired recovery from a failed repair

**Hypothesis to test.** Does a failing diagnostic improve recovery enough to warrant a second task? Start with a synthetic message router shared by a legacy and a current reader. Both arms get identical code and requirements. Only the intervention sees one failed public assertion, chosen in fixed order. Independent cases stay hidden. Do not expose an answer key. The failed first implementation is seeded, so this measures conditional recovery, not how often a model fails initially.

1. Fork the same failed expression. Start fresh sessions on each branch. Keep the model, machine, tool access, prompt, effort and per-request deadline fixed within a pair. Reverse arm order on the other Mac.
2. Stop each arm at the first accepted revision or after revision three. Carry its own last expression forward. Count a timeout or malformed response as a failed opportunity. Preserve prior successes. Measure recovery by revision, lost checks, compliance, elapsed time, model and token receipts.
3. Reject any regression. Require at least one extra recovery without a paired loss before widening the trial for recovery. If tied on acceptance, only consider a further efficiency trial for a consistent time or token advantage without material cost elsewhere. A tie with no clear gain leaves targeted help conditional. Two machines on one task are one task cluster.
4. Blind qualitative review to arm and order. Check clarity and contract fit independently from correctness. No production change or general recommendation follows from one task.

## Reuse assessment

- Assessed: `scripts/workflow_evidence.py` compares workflow outcomes. `scripts/dev-tools/experiment_metrics.py` summarizes optimizer archives. `scripts/execution_profile.py` measures individual host traces.
- Decision: Extend the existing experiments collection with one isolated paired fixture. Existing summaries lack a controlled shared failed state and an independent router oracle.
- Core: Evaluate a deliberately limited expression grammar on primitive data without executing model-supplied code.
- Extension: Keep live requests outside the application and separate from offline scoring.
- Isolation test: Run existing verification without the experiment. Run the fixture in a temporary directory with Python alone. No model access is needed for replay.
- Storage: Keep only synthetic responses and aggregate receipts in the experiment. Never store credentials or host transcripts.

## Depends-on (reads-from)

- verified — Python JSON and syntax tree libraries, fixed case data and explicit response files.
- verified — Claude print-mode JSON results provide observed model usage, outcome and token fields.

## Approach Lenses

A broad repair benchmark would test generality. This smaller experiment can disprove the need for added context on an explicit contract before spending on a larger trial.

## Threat model

Model output is untrusted. Only bounded syntax over predefined names and literal constants is accepted. No function calls, imports, attribute access, tools or network access from generated expressions. Live model requests receive synthetic case data only. Never run the returned source as a program.

## Separate follow-up after review

On each rejected candidate run one new pair on the same machine from that exact expression. Give both a request to simplify without changing behavior. Give only one a diagnostic identifying the constant condition. Compare all functional checks and blind acceptance. A tie leaves the default unchanged. These are selected examples from the original task. Keep their costs separate.

## Decision after the trial

Revisit if fresh paired tasks with complete contracts consistently show more accepted repairs from traces, without new regressions, output violations or disproportionate cost.

**Keep extra context conditional.** A specific trace added no accepted repairs when the full contract was already present. Every functional retry passed all 147 cases on revision two. Blind Fable 5.2 review rejected two expressions for unreachable code, one per arm. Neither arm had a consistent time or cost advantage. These are two pairs on one seeded task, not four independent tasks or evidence about DeepSeek.

| Trial | Standard accepted | Diagnostic accepted | Standard seconds | Diagnostic seconds |
|---|---:|---:|---:|---:|
| Functional repair plus review | 1/2 | 1/2 | 8.813 | 8.690 |
| Separate cleanup plus review | 2/2 | 1/2 | 11.732 | 6.266 |

Seconds sum client wall times across machines, excluding review. In the cleanup trial, the MacBook diagnostic reply contained explanatory text and could not be consumed as Python. It remains a failure. Do not interpret a faster unusable result as a win. The separate cleanup experiment did not retry accepted cases or change the primary trial's denominator. Both used Claude Sonnet 5.5, medium effort, fresh sessions with tools disabled and a 90-second safety deadline. Host settings and cache usage can vary. Model names and usage come from CLI receipts. No human edits to candidate answers were allowed. A single reviewer assessed shuffled candidates in each trial. Labels and explanations are preserved in the JSON.

The next discriminating case is a real missing dependency contract. Give both arms identical access to the repository. Supply only the relevant contract excerpt to the treatment after failure. Preserve the output contract in both prompts and grade the raw result through the actual consumer. A small positive result warrants a replication, not a global default.

## Reproduce

Run `python3 replay.py` here for offline checks. The scorer interprets only the listed expression grammar and compares exact types with independent expected values. The finite set covers four kinds and six ID values per field plus three distinct boundary inputs. It cannot certify arbitrary code.

Live requests are optional and consume model usage. Run `python3 trial.py control trace` on one Mac and `python3 trial.py trace control` on the other. Save stdout separately as JSONL outside the repository. Run `python3 review.py FIRST.jsonl SECOND.jsonl` for a shuffled blind review. For the separate follow-up on the archived rejected outputs, use `python3 cleanup_trial.py book` or `python3 cleanup_trial.py studio` and review those files separately. These scripts send the synthetic task and candidates to the configured model provider. Never substitute private logs. Replay evaluates the saved single-retry pairs.

## Automatic continuation

The separate `continue_recovery.py` experiment checks the saved revision-two expressions before spending a model call. It leaves passing candidates for independent review. A literal dead conditional in a functional answer qualifies for one simplification request. The runner tests the replacement against all 147 cases and stops on invalid output, regression, no progress, timeout or the revision limit. A stopped candidate does not suppress its sibling. The experiment never changes project files.

Run `python3 continue_recovery.py book` or substitute `studio` for an offline assessment. It returns nonzero while any repair is pending. Add `--live` only to authorize Sonnet requests for this synthetic sample. Live runs reserve each request under `~/.local/state/build-loop/paired-recovery` before invocation. A rerun with the same inputs and scripts returns saved results. If interrupted during an uncertain request, the runner reports `reconcile_pending` and continues with other candidates. Check provider receipts before manually resolving that reservation. Keep output local. Exit zero means ready for independent review, never final approval.

In the [saved continuation](continuation.json), each Mac reused one clean answer and repaired one flagged answer. Both replacements passed, and blinded Fable accepted all four final answers. This reuses the same examples that suggested the detector, so it tests execution and recovery only. It cannot establish accuracy on unseen code or justify skipping a reviewer.
