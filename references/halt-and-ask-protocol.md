<!-- SPDX-FileCopyrightText: 2025-2026 Tyrone Ross, Jr <46267523+tyroneross@users.noreply.github.com> | SPDX-License-Identifier: Apache-2.0 -->

# Halt-and-Ask Protocol (mode-aware decision handler)

_Linked from `agents/build-orchestrator.md` §Phase 3 Execute._

For architectural decisions outside the approved plan, the worker returns the affected scope in `novel_decisions[]`. The lead handles that scope using [pending feedback](keep-going-policy.md#pending-feedback) in every mode.

## Mode-aware routing

1. Validate each decision, its alternatives, consequence, authority and undo path.
2. Classify each intended effect separately. Preserve all stricter gates. A held release need not block a reversible development preview.
3. For `needs_confirmation` or `low_confidence`, flag the unresolved choice and hold the consequence. A separate `isolated_preview` remains possible within scope. For `malformed`, repair the envelope before acting. For `pickable`, proceed only within verified development scope. Record provisional work with the reason, review choice and undo step. Keep unrelated tasks moving. Return only authorized work to implementers.
4. Escalate material uncertainty to the owner. No timed default may authorize external effects. Record an actual owner response separately from a provisional choice.

5. **Hard-fail counter (N=3) — preserved for backwards compatibility.** If the same `decision_id` returns as `novel_decisions[]` three times in a row (auto-pick or operator-pick didn't resolve it), surface as `❓ Unfixed` in Review-G with the unresolved decisions logged to `state.json.novelDecisionUnresolved[]`. The counter is per-chunk per-decision; reaching it indicates either the implementer's recommended_default is genuinely wrong or the plan needs revision.

6. **Persist resolutions.** Continue to write `state.json.novelDecisionResolutions[]` for forensic compatibility:
   ```json
   {
     "chunk_id": "<from plan>",
     "decision_id": "<from envelope>",
     "attempt": <1|2|3>,
     "decision": "<verbatim from novel_decisions[]>",
     "implementer_reasoning": "<verbatim>",
     "resolution": "<chosen option id + summary>",
     "rationale": "<from implementer.recommended_default reasoning OR operator pick>",
     "resolved_by": "auto_pick | operator | tier:thinking_fallback",
     "resolved_at": "<iso8601>"
   }
   ```

7. **Re-dispatch the implementer** with the **same brief** plus an appended `resolved_decisions:` block containing every resolution generated for this chunk. The implementer applies the resolutions as if they had been part of the plan's `synthesis_dimensions` from the start, and attests against them in the next envelope's `synthesis_attestation`.

8. **Loop**. The next envelope can return:
   - `status: "completed"` / `"fixed"` / `"partial"` → proceed to the commit step (`references/single-writer-commit-protocol.md`).
   - `status: "blocked"` again with **new** `novel_decisions[]` → repeat from step 1. Per-decision counter increments. At N=3, surface as ❓ Unfixed.
   - Any other failure status → route per the standard commit step's failure handling.

## Legacy Thinking-tier resolver fallback

The pre-mode-aware version of this protocol dispatched a Thinking-tier resolver via `Agent(subagent_type: "build-loop:build-orchestrator", ...)` for every novel decision. That path remains as a **fallback** when:
- The implementer cannot articulate a `recommended_default` (malformed envelope, attempt 1 only; orchestrator re-dispatches asking for the missing field).
- An operator escalation in normal-mode is interrupted before the operator responds (resume contract).

When the fallback fires, `resolved_by: "tier:thinking_fallback"` and the resolver returns the same `{"resolution", "rationale", "alternatives_rejected"}` shape as before. Model routing is unchanged from the legacy doc (see "Routing is `tier: thinking`" below).

## No new dependencies

This is a status-branch addition to the existing await-implementer dispatch, not a new runtime. The orchestrator already awaits implementer envelopes; `blocked` is just one more value to switch on. Do NOT introduce LangGraph, a state machine library, or any new event loop. The existing `Agent(...)` dispatch + envelope parsing is the substrate.

## State writes touched by this branch

- `state.json.runs[].autonomousDefaults[]` — per-decision auto-picks with full trade-off context (NEW; written by `scripts/log_decision.py`)
- `state.json.novelDecisionAttempts[<chunk_id>:<decision_id>]` — per-decision counter (≤3 attempts before ❓ Unfixed)
- `state.json.novelDecisionResolutions[]` — durable resolution log (preserved for backward compat)
- `state.json.novelDecisionUnresolved[]` — entries that exhausted N=3

## Telemetry

Per auto-pick: `[auto-pick] decision=<id> chose=<chosen> confidence=<level> mode=<long|normal> rationale="<short>"`.
Per operator escalation: `[escalate] decision=<id> reason=<low_confidence|normal_mode> options=<count>`.
Per re-dispatch: `[redispatch] chunk=<id> decision=<id> attempt=<n>/3 resolution="<short>"`.
On hard-fail: `[hard-fail] ❌ chunk=<id> decision=<id> exhausted 3 attempts — routing to ❓ Unfixed`.

## Phase 3 UI spot-check (between chunks)

Extracted to `references/ui-spotcheck-protocol.md` for MECE separation — that file covers the `uiTouched` signal, dispatch shape, routing on return, iteration budget, skip conditions, and render-path fallback. UI spot-check and the C5 halt-and-ask branch share Phase 3 timing but no machinery — UI spot-check fires after successful commits on `uiTouched: true`, while halt-and-ask fires before commit on `status: blocked`.
