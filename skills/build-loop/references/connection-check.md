# Check the connection between producer and reader

A producer and a reader can each pass isolated tests while losing the intended meaning between them. For a new or changed handoff, start with a single example in the user's terms.

## Plan

Identify the actual producer and reader, the intended result, and the smallest check that can disprove it. Reuse the existing contract, fixture and reviewer where possible. Capture the example in the plan or current run record. Add a contrasting example only if it tests a material risk.

## Execute and verify

1. At the first real output, pass it through the actual reader without coaching. Compare the observed effect with the intended result. For a coding agent, check what it did with the message. A transport receipt alone cannot prove success.
2. On a mismatch, hold the affected integration and allow independent work to continue. Compare the contract with both implementations. Flag unresolved choices and use reversible previews where possible.
3. Fix the cause, rerun the same example through both sides and verify the combined result before integration. Record evidence and remaining uncertainty. Reuse a current session unless a fresh independent reader is necessary and authorized.

For a user-visible workflow, observe the outcome where the user encounters it. If a test would still pass with the intended behavior missing, strengthen the test.
