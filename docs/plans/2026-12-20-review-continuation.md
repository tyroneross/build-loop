# Automatic review and continuation

On initial review and after each repair, include Python syntax and literal conditional-expression checks before model review. Keep the original review requirements. Only the isolated router experiment submits bounded retries automatically.

## Reuse assessment

- Assessed: `scripts/review_trigger.py` selects gates. `scripts/complexity_detector.py` skips syntax errors. `experiments/paired-recovery/trial.py` already bounds model calls. `experiments/paired-recovery/review.py` keeps blind review separate.
- Decision: Extend the existing Review invocation and paired trial. Preserve standalone native profile parity.
- Core: Inspect local Python source without executing it. Keep failures separate by file and retain the original profile.
- Extension: Add a quality signal to the experiment's existing finite retry loop. Stop when the signal repeats. Keep model access explicit.
- Isolation test: Existing profile calls without review inputs run without the extra scanner. Replay scripted answers independently of a model.
- Storage: Emit per-file evidence in the normal review response. Use existing JSONL attempt records.

## Depends-on (reads-from)

- verified — Git name-only NUL-separated diff against the caller's baseline, explicit extra file paths and working tree contents.
- verified — Python syntax trees, synthetic oracle and attempt output.

## Approach lenses

A persistent supervisor would require lifecycle management and new permissions. Run on the existing review event instead. Preserve direct validation when no build review is due.

## Threat model

Never execute candidate text. Limit reads to checkout files, skip links and outside paths. Never infer a command or permission from source or diagnostic text.

## Acceptance

A new mixed fixture must surface syntax errors and dead branches without blocking independent review. Skip intentional statement guards and dynamic expressions. Preserve all existing mandatory gates. On the stored four repairs, identify both unacceptable branches and leave the accepted pair alone. Stop automatic retries after success, no progress, launch failure or budget exhaustion. Record blind review separately.
