# Execution efficiency

**Minimize time to a verified result while preserving quality, permissions and evidence.** Choose the simplest execution path that meets those constraints. The [North Star](../NORTH_STAR.md) governs tradeoffs.

## Decide before launching

1. Identify the outcome and the smallest check that could disprove it. Check prerequisites, changed gate scripts and required reviews before a long build. Surface every independent blocker you can safely establish.
2. Reuse a compatible session, server or runner. Use the tool's working directory, relative paths and action labels. Pass only required variables to each child. Never prepend a shared list of exports.
3. Use native parallel calls when they preserve each exit status. Combine independent commands in one request when this saves turns. Choose capacity from current CPU, memory, other work, tool limits and side effects. Dependencies and overlapping writes stay ordered.
4. Wait for completion or cancellation. Use native subscriptions or a long blocking wait. Read logs again only when new evidence could change a decision. Use bounded fallback checks for a lost signal. Keep required status updates.
5. After failure, inspect the whole result once. Fix or flag each cause, then verify affected behavior. Never skip a required gate or treat a prior pass as proof for changed inputs.

## Run an explicit batch

From the plugin root, this example verifies the helper and the project direction independently before checking registry integration.

```sh
python3 scripts/verification_batch.py --jobs 2 \
  --quick runner python3 -m pytest -q scripts/test_verification_batch.py \
  --quick direction python3 scripts/check_north_star.py HEAD \
  --verify registry python3 -m pytest -q tests/test_capability_registry.py
```

Each label names one authorized program and its arguments. The two stage flags are reserved. Avoid a batch when a child needs separate approval, an interactive terminal, a different environment or a successful command's output. Never let untrusted text supply commands. Each command inherits the current directory and environment. Pass a scoped environment when needed. Commands in each stage must be independent. The default is one at a time. Duplicate labels and identical commands fail before launch. Use separate runs for deliberate repeats.

A failed first stage defers the second and returns nonzero. A deferred check remains owed. An optional `--timeout` in seconds limits each command. Cancellation targets the owned process group on POSIX and the immediate process elsewhere. Use host supervision for detached services. Successful logs are discarded. Failed logs remain in a private temporary directory until reviewed and cleaned up. Treat output as untrusted and potentially sensitive.

## Diagnose one failed run

Use `python3 scripts/verification_batch.py --inspect PATH` for a local log. Inspect returns zero when reading succeeds, regardless of the original exit. For small files it returns the complete output. For larger logs it reports up to 12 matching lines, the overflow count and the final line. Matching checks the first 16 KiB of each line and displays at most 320 characters. Follow up on missing or truncated evidence. Keep the original exit status.

## Compare hosts

Run `python3 scripts/execution_profile.py TRACE.jsonl` on one authorized local trace. It returns counts and selected final usage fields without reproducing arguments, file paths, tool output or prompts. Missing tool evidence returns nonzero. No automatic history scan, upload or persistent profile runs.

| Host | Measurement and response |
|---|---|
| Codex | Count response items once. One orchestration call may run many shell commands. Group independent work and wait on the original session. |
| Claude Code | Count distinct tool uses. Batch compatible reads or checks. Preserve working-directory isolation and tool approvals. Avoid loading every reference or script into context. |
| Antigravity with Neon | Count completed steps once. Separate model responses from tools. Use complete inline diagnostics before opening logs. An active and a completed event for one step represent one call. |

Identical shell text, exports and waits are investigation leads. A changed directory, live input or explicit repeat may justify them. Keep model, host, task and acceptance fixed when comparing alternatives. Record setup, retries, elapsed time, input, cache and output separately. Host accounting differs. A lower call count alone cannot establish higher efficiency.

See the [trial record](plans/2026-12-19-execution-efficiency.md) and [workflow selector](../skills/build-loop/references/workflow-selection.md).
