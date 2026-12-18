<!-- DRAFT 2026-12-18. Awaits owner review. Evidence: one trial, no comparison build
     (groundwork-apps docs/reviews/2026-12-15-early-exchange-trial.md and 2026-12-14-parallel-build-failures.md). -->
# Connection check (producer to reader)

**Who runs it:** the orchestrator, when it is the main session and can launch and resume agents.
**Why:** on 2026-12-14 three agents each passed their own tests while an arrow's destination, named
in the design, never reached the agent that had to act on it. Nothing failed, so nothing escalated.
File ownership and matching code were not the problem. Nobody had shown one side's real output to the other.

A **connection** is any place where one chunk's output becomes another chunk's input: a payload, a
file, a stored row, a message, text an agent or person will act on. It is new when the plan adds
it or changes its meaning. Callers of an existing function are `scope-auditor`'s job, not this one.

## Phase 2: list the connections
For every new connection, add one row to `## Connections` in the plan, and to
`.build-loop/state.json.connections[]`:

| Field | Content |
|---|---|
| `id` | short name |
| `producer`, `reader` | chunk ids. The lead counts as a chunk when it writes the contract |
| `example` | one sentence in the requester's own words, with the result they expect to see |
| `check` | a command that reads the producer's real output with the reader's real code and exits non-zero when the example's result is missing. A missing output is a failure, never a skip |
| `held_back` | 3 or more harder examples the producer and reader are not shown |

Rules:
- Take `example` from the request or the design. If the design names a field the contract lacks, stop
  and ask the designer before dispatch.
- Write `check` and see it fail before any chunk starts.
- No new connections: write `Connections: none` and why. One chunk owning both ends: write the row, skip the stop.
- A plan with an open connection never runs inside a nested orchestrator. Return it to the main session.

## Phase 3: stop at the first real output
1. Brief the producer and the reader with two stages. Stage 1 ends at the first real output
   (producer) or at "ready to read real output" (reader). Each hands back there with its assumptions
   about the other side.
2. Run `check` on the producer's output. The output must come from the product's own code path.
   Reject output that was written or patched by hand.
3. Compare the two lists of assumptions. A difference is a finding even when `check` passes.
4. Run the `held_back` examples.
5. Record `{id, sample, result, held_back_result, assumptions_differ, verdict}` in
   `state.json.connections[]`.
6. Resume both agents only on `verdict: pass`. Anything else is a failed check: route it through
   Phase 5 like a failed test, fix the contract first when the contract was the gap, and tell both sides.
7. After the lead changes a shared type or contract, build both sides before resuming anyone.

## Phase 4: have the output used
When the reader's output is an instruction for an agent or a person, give that output and nothing
else to a fresh agent, let it act, and measure the result. Then read each `example` again and ask
whether the measured result is what the sentence says. A passing `check` whose expected value is
narrower than its sentence is a failure of the example.

## Merge
Hold the merge of any chunk on an open connection until its `verdict` is `pass` and Phase 4 has run.

## Not in scope
A separate coordinator agent, a new message channel, or more required text fields. Use Rally only
to reach a separate session; a lead's own agents are resumed directly.
