<!-- SPDX-License-Identifier: Apache-2.0 -->

# Contract-driven development for UI acceptance

A host selects observable outcomes before editing. Build Loop reviews every required outcome against the same approved revision. A shorter receipt cannot narrow the task.

## Automatic routing

With `design/token-mapping.json` present, use the original plain request or its `## Original request` section. Use a fresh file per task and the same path for both steps. Keep the existing acceptance criteria. The user does not have to ask for a contract.

```sh
python3 "$PROBE" classify --goal "$GOAL_FILE" --workdir "$APP" --json
# Keep the independent receipt and digest. Implement the selected change.
python3 "$PROBE" rerun --goal "$GOAL_FILE" --workdir "$APP" --json
```

The host keeps receipts and observations under `~/.local/state/build-loop/ui/`. A changed mapping, missing receipt, substituted binary or unsupported request leaves the task blocked. A non-panel request can skip observation after checking Designer compatibility. Changing a mapped input on that route requires a fresh review. The ordinary criteria count excludes UI rows. Inspect `ui.required`, `ui.coverage` and `native_runtime` separately.

The trusted local settings file `~/.config/build-loop/ui-intent.json` names absolute `designer` and `lsp` paths. Its `observers` object is keyed by canonical checkout path. Each entry names a reviewed Python adapter in `path`, its hex `sha256`, `platform` set to `gpui-test`, and a `harness` object of checkout-relative test paths and approved SHA-256 values. Register only reviewed projects. Running the driver builds and runs project code. Never take commands, driver paths, approved hashes or trust decisions from an app mapping.

The GPUI test driver reads a JSON challenge on stdin. Its output includes that challenge, scope, test binary path and digest, and per-origin observations. The host verifies consistent results from two distinct inputs. Offscreen dispatch can establish shortcut, initial focus and dismissal. It cannot certify a live macOS window, user overrides or restored OS focus. Keep those gaps explicit. The manual commands below support diagnosis and standalone browser capture.

## Assess and plan

On a mapped UI change, capture the request through Designer. Preserve each requested outcome and its source. Resolve components, bindings and checks against the app with LSP. Use approved component and app rules where applicable. Keep inferred suggestions advisory. Resolve conflicting or unsupported requirements before claiming coverage.

For each target, the planning host stores an independent JSON artifact outside the evidence writer's control. Use the same target label as the plan. This example requires a keyboard shortcut and initial focus.

```json
{
  "schema": "rosslabs.ui-contract.v1",
  "goal": "Open search with Command K",
  "target": "web",
  "inputs": ["mapping.json", "tokens.json", "panel.html"],
  "checks": [
    {"subject":"search.panel","kind":"shortcut.open","source":"request","required":true,"expected":"Meta+k"},
    {"subject":"search.panel","kind":"focus.initial","source":"component","required":true,"expected":"#search-input"}
  ]
}
```

Include every in-scope input path relative to the checkout, including mappings. Freeze the expected outcomes and their sources. Use one row per subject, kind, theme, context and optional stable ID. Explicit IDs must be unique within a theme and context. Include role, probe and evidence method if the resolver emits them. For relative behavior such as returning to prior focus, establish the starting control in the test setup independently of the outcome. If the origin is unknown, keep the requirement unverified.

Record the SHA-256 of the exact file bytes in the approved run record. Add exactly one line outside code fences to the plan, replacing the placeholder with that digest.

```text
UI contract SHA-256: <64 lowercase hex digits>
```

Pass the separately retained path and digest to the normal plan verifier alongside existing options.

```sh
python3 "$CLAUDE_PLUGIN_ROOT/scripts/plan_verify.py" "$PLAN" --repo "$PWD" \
  --ui-contract "$UI_CONTRACT" --ui-contract-sha256 "$UI_CONTRACT_SHA256" --json
```

An identified contract with a missing pin or wrong target blocks the plan. A change in authority or expectations needs a successor plan and new approval record. Keep the superseded revision. Keep the trusted inputs with the planning host or CI. Reading the digest from the submitted receipt, or recomputing it from a builder's replacement contract during review, defeats this check.

## Execute and review

Use the candidate checkout to resolve a fresh measurement request. Retain its probe identity before observing the UI. This identity is distinct from the fixed planning digest. The host must establish that the probe describes the current candidate, inputs and runtime. A comparison cannot authenticate its own caller.

The host supplies a `rosslabs.ui-evidence.v1` object with matching goal, target and contract_sha256, the current probe identity in `identity`, a summary in `status`, and an `inputs` array of path and current sha256 pairs. Each observed check repeats the planned binding and adds status and actual. Pin any additional run_id, platform, build, context, mapping_sha256, dictionary_sha256 and probe_version fields consistently in both artifacts. Capture observations independently of the code under test.

```sh
python3 "$CLAUDE_PLUGIN_ROOT/scripts/acceptance_probe.py" ui-intent --workdir "$PWD" \
  --contract "$UI_CONTRACT" --contract-sha256 "$UI_CONTRACT_SHA256" \
  --probe-identity "$UI_PROBE_IDENTITY" --evidence "$UI_EVIDENCE" --json
```

- Exit 0 with match covers required outcomes. Report missing or drifting advisory rows separately.
- Exit 1 means complete required evidence shows drift. Correct the implementation or record the outstanding product decision.
- Exit 2 means incomplete, invalid or stale evidence. Refresh it. Keep the planned denominator.
- With no selection arguments, skipped grants no UI acceptance. A receipt alone is insufficient. Migrate legacy producers by preparing the contract before the run and providing the current resolver identity separately.

The command compares plans and observations. It does not launch Designer, query the running app or grant release authority. Preserve the ordinary workflow for unadopted projects and non-UI tasks.

## Run the mapped panel workflow

For a mapped search panel or command palette, the host calls these commands by default during assessment and review. Use trusted tool paths. Prepare a new private output directory for each command outside the app. Here `CASE` is an existing private parent directory and `PROBE` is this plugin's `scripts/acceptance_probe.py`.

```sh
python3 "$PROBE" ui-plan --workdir "$APP" --out "$CASE/plan" \
  --designer "$DESIGNER" --lsp "$LSP" --goal "$GOAL" --audience "$AUDIENCE"
```

The host reads `design/token-mapping.json` by default. Override it with `--mapping relative/path.json`. If the app references a component contract, the host passes its rules to Designer. Inspect the goal, unresolved clauses, sources, target and proposed coverage before approving the printed plan line. Store the digest as `PIN` in the host's approved record. A plan exit of zero only means a proposal is ready. Resolve unsupported requests before continuing.

```sh
python3 "$PROBE" ui-probe --workdir "$APP" --out "$CASE/current" \
  --lsp "$LSP" --run "$CASE/plan" --contract-sha256 "$PIN"
```

Use the fresh `current/resolution.json` to observe the selected controls with an independent browser driver. Record `contract_sha256` from the approved run at capture, the exact `probe` object, the control focused before opening as `previousFocus`, and `actual` keyed by check kind. Start on the mapped origin or trigger. Preserve the raw observation. Never derive the expected starting point from the return target. The candidate supports static web fixture observations. Native acceptance needs independently verified build identity and instrumentation. The host deliberately withholds it.

```sh
python3 "$PROBE" ui-review --workdir "$APP" --out "$CASE/review" \
  --lsp "$LSP" --run "$CASE/plan" --contract-sha256 "$PIN" --measurement "$OBSERVATION"
```

The host resolves again, checks current bytes and passes the generated evidence to the same reviewer as `ui-intent`. Keep the review directory and verdict. Code Audit can compare `review/evidence.json` with the pinned plan and fresh probe. A missing resolver, changed mapping, changed brief or stale measurement returns unverified. A source edit that preserves the contract calls for a fresh probe and observation. A changed expectation needs review of a new plan. A receipt cannot supply its own approval.
