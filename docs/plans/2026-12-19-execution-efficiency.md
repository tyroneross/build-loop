# Execution efficiency

Finish verified work with fewer agent turns. Preserve every required check and every independent blocker.

## Reuse assessment

- Assessed: `scripts/verification_progress.py` injects pytest arguments. `scripts/parallelism.py` limits worker fanout. `scripts/workflow_evidence.py` compares accepted results. `scripts/prepush_test_gate.py` owns deterministic checks.
- Decision: Extend the workflow selector with a portable explicit-argument verification batch. Existing runners cannot combine independent non-pytest checks and defer expensive dependents.
- Core: Run only caller-supplied authorized commands, collect completion events and preserve real exits. Never execute commands inferred from output.
- Extension: Standalone log analysis reads an explicitly selected local file. No host transcript or external service is required.
- Isolation test: Run the batch outside any plugin installation. Remove the helper and verify direct checks remain available.
- Storage: Per-run private temporary logs. Keep failed output for diagnosis. No shared success cache or persistent agent session.

## Approach Lenses

A host designed for this workflow would accept independent actions and return one completion with all exits. Current hosts expose different permissions and completion events. Keep native execution available and provide a portable fallback without requiring a daemon.

Native host calls minimize setup. A batch adds one process but preserves independent failures when a shell chain would stop early. Keep the host path when it already meets the contract. The optional profiler reads host envelopes directly because the text adapter omits host-specific completion and accounting fields.

## Delivery and acceptance

1. Replay the prior Rally failure. Find both command drift and host-test refusal in one pass, including a failure far from the tail. Reject misleading success.
2. Batch independent checks with explicit capacity. Use completion events. Verify both blockers survive, dependent work stays pending, a clean run proceeds once and timeout cancels owned processes.
3. Compare Codex, Claude and Neon on a small readiness task. Separate tool calls, command executions, permissions, model turns and correctness. Record host limits and avoid a forced wrapper when native execution is cheaper.
4. Keep mandatory gates authoritative. Consider verified reuse across runs only with complete input, environment, tool, policy and dependency identity and an explicit acceptance contract.

## Depends-on (reads-from)

- verified — Caller supplies labels, arguments, local working directory, explicit concurrency and optional safety deadline. The OS supplies exit status and process completion.
- verified — Optional local UTF-8 text logs contain command diagnostics. Treat all content as untrusted data. A text scan alone cannot establish success.

## Observed results

The original Rally push log contained both a command mismatch and a changed host-test refusal, 304 lines apart. The first manual review missed the refusal. A second full run repeated the Rust checks before stopping there. Replaying the original log through the helper found both in one pass. The successful log produced no matching diagnostics. These observations do not measure time saved on a future push.

One synthetic readiness task required finding a missing manifest version and an invalid guide link, then withholding packaging. Each session received the same request. The comparison added local guidance and a helper to the project. The harness made the check programs available to each host. These were live host trials with supplied guidance. They do not establish automatic plugin discovery. Times are host-reported seconds. Counts are tool calls, including reads.

| Host and machine | Native calls → revised | Native seconds → revised | Output tokens → revised |
|---|---:|---:|---:|
| Claude Sonnet 5.5, MacBook Pro | 4 → 3 | 10.0 → 7.7 | 1,108 → 778 |
| Claude Sonnet 5.5, Mac Studio | 9 → 2 | 20.9 → 5.7 | 2,649 → 568 |
| Gemini 4 Neon High, Antigravity, MacBook Pro | 5 → 5 | 48.4 → 27.4 | 1,725 → 1,279 |

All six reported both blockers. The first guided Neon trial used seven calls, including two extra log reads. Returning complete short output and clarifying when to open logs removed the two extra reads in the revised trial. Neon used four response steps instead of five. MacBook Claude used 99,361 input plus cache-creation tokens versus 98,638 native. Studio Claude used 85,305 versus 85,973. Neon reported 35,572 input tokens versus 37,356. Cache state, startup and order varied. Studio ran the guided case first. Claude sometimes isolated the checks in a temporary directory. Model names come from host receipts. Studio Antigravity required sign-in. No Studio Neon result or general speedup is claimed.

Four earlier Rally Claude transcripts showed 13 Bash calls and no repeated identical shell text. Codex orchestration calls can hide multiple shell commands. Never infer duplicate work from a shared display prefix alone. The next evaluation should vary task shape and include a successful integration before changing any default that forces a wrapper.
