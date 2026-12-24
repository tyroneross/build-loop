<!-- SPDX-FileCopyrightText: 2025-2026 Tyrone Ross, Jr <46267523+tyroneross@users.noreply.github.com> | SPDX-License-Identifier: Apache-2.0 -->

# Phase 4: Review (full protocol)

Check the original comparison and user journey. Challenge the result with an independently derived counterexample. Reject any material regression hidden by an average. Review applicable quality dimensions before considering savings.

> Loaded from `skills/build-loop/SKILL.md` summary. Contains the seven sub-steps A–G including Sub-step F Auto-Resolve with all 4 routing arms (auto/warn/confirm/block).

## Phase 4: Review — Critic, Validate, Fact-Check, Simplify, Auto-Resolve, Report

**Goal**: evaluate the built output against the rubric and decide pass / fail / iterate. Everything that used to live in phases 4.5, 4.7, 5, 7, 8, and 8.5 happens here as ordered sub-steps. One phase heading, seven sub-steps, single exit point.

Review runs every time we need an evaluation (initial post-Execute, and again after each Iterate pass). The report sub-step (G) writes final artifacts only on the LAST pass — intermediate Reviews skip it.

### Sub-step A: Critic (adversarial read-only)

Catch scope drift, patch-over-root-cause, missed edge cases, and rubric violations before spending tokens on full validation. Uses a separate read-only agent with no incentive to sandbag.

0. **Quality-gate trigger profile (QM v0.13.0, single source of truth — F4)**: run `python3 ${CLAUDE_PLUGIN_ROOT}/scripts/review_trigger.py --context .build-loop/state.json --review-base "<pre_build_sha>" --json`. The returned `{execution_profile, review_steps, conditional_review_steps, independent_review_required, cross_vendor_required, reasons}` is the **single source** for BOTH adversarial/cross-vendor review AND which Review sub-steps run — don't invent separate heuristics or run heavyweight sub-steps unconditionally:
   - `execution_profile: "skip"` → run Sub-step B deterministic validation + concise Sub-step G report only (skip Sub-steps A, C, D, E, F).
   - `execution_profile: "standard"` → run Sub-step A (`independent-auditor`, single-vendor), Sub-step B (`Validate`), Sub-step G (`Report`), and cheap Learn (`learn_cheap`). **Skip Sub-steps C, D, E, and F** unless a named signal in `conditional_review_steps` actually fired (`fact_check_on_changed_claims` when user-visible metrics/claims changed; `simplify_on_complexity_signal` when `complexity_detector.py` reports a `high` hotspot).
   - `execution_profile: "high"` → run full Sub-steps A–G (with Sub-step C remaining opt-in on mechanical metrics) plus cross-vendor review when a second-vendor peer host is reachable; if no peer host exists in the environment, record an explicit `owed_verification.py clear --verifier cross-vendor-audit --run-id <run_id> --reason "<why>"` waiver rather than stranding a verified single-host run in silent limbo.
   Use the actual build-start SHA from the target repository root. Include intended untracked files with repeated `--changed-file` arguments. The same invocation runs the Python preflight on initial review and every iteration. Inspect `preflight.findings` before dispatch. Continue independent checks immediately. Repair in-scope syntax errors, confirm literal dead branches against intent and route confirmed defects through the existing authorized repair loop. Unverified inputs still need appropriate verification. Preserve user changes and check that a finding belongs to this diff. Never silently rewrite a branch or drop a mandatory reviewer. Recheck after repair. If the same failure remains with no progress, stop that retry, record the blocker and continue unrelated work.
   Pass the returned `review_focus` to that existing reviewer and validator. For changes preserving existing callers or data, set `compatibility_preservation: true` and exercise the focused old/new behavior checks on copied representative inputs. Record uncovered historical inputs as unknown; do not add another review round solely for this focus.
1. **Dispatch `independent-auditor`** at `scope: "build"` against the full build diff (`<pre_build_sha>..HEAD`). Include the plan's `## Build Principles` answers in the brief and ask the auditor to check the diff against them, applying Code Audit `code-principles` when installed (`references/build-principles.md` § After building). Consolidated 2026-05-23 — single source of truth replacing both retired `commit-auditor` (chunk + build scope) and earlier retired `sonnet-critic`. The auditor has tools=[Read, Grep, Glob, Bash] (Bash for `git diff`), no Edit/Write.

   **Dispatch the auditor CONTAINED (Lever 5, 2026-08-07).** Pass `isolation: "worktree"` to the Agent tool, and brief the auditor that every git call routes through `python3 scripts/audit_git.py <args>` — a refuse-by-default read-only front door — with bare `git` prohibited. `tools: [...]` without `Edit`/`Write` declares read-only; it does not enforce it, because `Bash` carries the whole write surface. Observed in TruePace: this agent ran `git checkout -- website/public/styles.css` mid-audit and destroyed an implementer's uncommitted work, then reported the destruction as its own finding. Nothing was lost only because the work was re-applied by hand — the second collision in one session that isolation would have prevented. Worktree isolation contains the blast radius; the front door blocks the command class. Ship both; neither substitutes for the other. For Phase 3 step 7 (per-chunk advisory), dispatch the same `independent-auditor` with `diff_sha_range: <chunk_parent_sha>..<chunk_sha>` and `reason: "chunk-advisory"`. **Cross-vendor (QM v0.13.0)**: when the profile sets `cross_vendor_required` and a peer host is reachable (rally channel / `codex exec`), fan out a second-vendor reviewer in parallel and reconcile by severity+evidence; if no peer host can execute, record `cross_vendor: untested` — never claim it ran (per host-agent-is-the-LLM, this is the host's peer, not a vendored API call).

   **Auditor dispatch ladder & parent-dispatch contract (GAP-1 — the LLM auditor is never silently skipped).** Dispatching `independent-auditor` via `Agent(subagent_type=...)` requires the Agent tool. A *nested* orchestrator — one dispatched as a subagent (`Agent(subagent_type="build-loop:build-orchestrator")`, Mode B) or running per-commit mode — does **not** have the Agent tool, because the harness blocks sub-subagents. The historical failure (2026-06-06 IBR retro, 4+ runs): the nested orchestrator silently substituted inline self-reasoning and reported it as "independent-auditor ran inline", rubber-stamping a HIGH cookie-leak + 2 MEDIUM findings a real dispatch later caught. To make that impossible, walk this ladder and record `auditor_status` honestly:

   1. **Agent tool present** (top-level / Mode A) → dispatch `independent-auditor` at build scope as above → `auditor_status: ran:dispatched-agent`.
   2. **No Agent tool, peer host reachable** → run the auditor as a **peer process** over the same channel the cross-vendor reviewer uses (rally channel handoff / `codex exec <prompt>` — reachable because the orchestrator retains Bash even when nested). Reconcile the peer's JSON envelope into `.build-loop/judge-decisions.json` with `judge_id: "independent-auditor"` (a real, cross-host verdict that satisfies the `write_run_entry --scope build` gate honestly) → `auditor_status: ran:peer-host(<host>)`. Prefer this over the not-run signal whenever a peer host can execute.
   3. **Neither reachable** → `auditor_status: not-run:parent-must-dispatch` (or `cross-vendor-deferred` when a peer host exists but cannot execute this pass). Then, **all of**: (a) do NOT write any `judge_id` containing `independent-auditor` for inline self-reasoning — *inline self-audit is not the independent auditor*, and a mislabeled record would defeat the gate; (b) do NOT report a `scope=build` code-touching run as a review-complete `pass` — use `outcome: partial`; (c) surface `auditor_status: not-run:parent-must-dispatch` in the orchestrator's return envelope; **(d) WRITE THE OWED-VERIFICATION MANIFEST** — `python3 ${CLAUDE_PLUGIN_ROOT}/scripts/owed_verification.py write --workdir "$PWD" --run-id "<run_id>" --diff-range "<pre_build_sha>..HEAD" --owe independent-auditor [--owe plan-critic] [--owe security-reviewer] --json`. This writes `.build-loop/owed-verification.json` (owed list + the exact `Agent(...)` dispatch command per verifier) and flips `state.json.review_incomplete = true`. Step (d) is what makes the parent-dispatch contract a MECHANISM instead of a note the parent might forget: the manifest survives in `.build-loop/` and `owed_verification.py check` is a gate the parent's Report step reads.

   **The `cross-vendor-audit` debt arms itself.** Step 0's profile already computes `cross_vendor_required`; `scripts/owed_verification.py` now owes that round back instead of leaving it an advisory note. `enforce_for_run_record` arms `cross-vendor-audit` on the same run-record write that arms the auditor debt — from a recorded `review_trigger.cross_vendor_required: true`, or by re-deriving the profile from the record's `filesTouched`. Discharge requires a rendered verdict whose `judge_id` contains `cross-vendor` (canonical: `cross-vendor-audit`), stamped with the debt's `run_id` and pinned `diff_range`, naming a `vendor` outside the run's own host family, and carrying an `evidence` path that exists on disk — the vendor string alone is unauthenticated metadata the recorder asserts about itself. The same-vendor `independent-auditor` verdict deliberately does not discharge it. `check` re-reads the ledger and discharges the debt on that verdict; a rejected entry is reported with the field that disqualified it. `scripts/run_close_lint.py` returns `review_owed` (exit 1) while it is owed, so Report cannot close over it. When no peer host can run the round, `owed_verification.py clear --verifier cross-vendor-audit --run-id <run_id> --reason "<why>"` records the skip (audit log + `state.json.review_cleared_verifiers`, remembered per run_id) rather than hiding it — this is the honest form of the `cross_vendor: untested` note.

   **Parent-dispatch contract (machine-checkable).** A run or commit whose envelope carries `auditor_status: not-run:parent-must-dispatch` (or `cross-vendor-deferred`) — equivalently, one for which `owed_verification.py check` reports `status: incomplete` — is **NOT review-complete**. The dispatching parent — the top-level session that *does* have the Agent tool (the `/build-loop:run` skill body, or the human-driving session) — MUST, on receiving such an envelope: (1) `python3 ${CLAUDE_PLUGIN_ROOT}/scripts/owed_verification.py check --workdir "$PWD" --json` to read `debts[]` — one row per (verifier, run_id) with its own diff_range and dispatch command; (2) for each owed verifier, dispatch it (`Agent(subagent_type="build-loop:independent-auditor")` on the run's diff range `<pre_build_sha>..HEAD`, plus `plan-critic` / `security-reviewer` when owed) and append its verdict to `.build-loop/judge-decisions.json`; (3) re-run `owed_verification.py check` — a verdict stamped with that debt's `run_id` and `diff_range` discharges it automatically, and `check --json` names the field that disqualified any entry it rejected; the last discharge removes the manifest and flips `review_incomplete` back to `false`. `clear` is the WAIVER, for a round that could not run: it requires `--reason`, refuses an unscoped clear when more than one run owes the verifier, and requires `--i-mean-every-run --reason` for an `--all` across several owners; (4) re-run `write_run_entry --scope build` so the review-completeness gate passes, and only then finalize Report. Two structural backstops now bind: the manifest (`owed_verification.py check` exit 1 on any owed verifier) AND the existing `write_run_entry --scope build` `review_completeness_error` → exit 3 on a `pass`+`scope=build`+files-touched run lacking a real auditor verdict. Neither can be satisfied by an honest nested orchestrator, which is what forces the parent to finish the audit instead of shipping un-audited code. Helper + tests: `scripts/owed_verification.py` / `scripts/test_owed_verification.py`.
   **Hostile-input closure gate — when a commit closes a security/safety finding (Lever 3, 2026-08-07).** A guard's test must contain the finding's literal hostile input, and a planted mutant disabling the guard must turn it red. Both are executable, both must pass before the finding is `closed`:

   ```bash
   python3 ${CLAUDE_PLUGIN_ROOT}/scripts/hostile_input_gate.py check \
       --hostile-input "<the finding's literal hostile_input>" --test-file <test path> --json
   python3 ${CLAUDE_PLUGIN_ROOT}/scripts/hostile_input_gate.py mutate \
       --guard-file <path> --guard-symbol <fn> --test-cmd "<test command>" --json
   ```

   Exit 1 on `check` = `hostile_input_absent` (the test does not contain the attack) or `hostile_input_weak_match_only` (it contains only a path-segment match). Exit 1 on `mutate` = `mutant_survived`: the tests stay green with the guard disabled, so they never exercised it. Exit 2 on `mutate` = `baseline_red`, `mutant_run_timeout`, or `isolation_setup_failed` — a run that could not be observed is not a pass. Any of these means the finding is not closed regardless of how green the suite is; record the real state rather than the verdict.

   `matched_via` names the tier that matched (`literal` / `normalized` / `distinctive_token`) and only the first two close a finding — the weak tier is gated because the original incident's own three-branch test would have scored as covered on a `Application Support` segment match. `--accept-weak-match` is the explicit, off-by-default override. `mutate` plants the mutant in a `git checkout-index` materialization of the index, never in the live checkout (`isolated: true`), so a killed run cannot strand a disabled guard on disk where a concurrent `git add` would stage it.

   `security-reviewer` findings now carry a mandatory `hostile_input` field — the literal argv/path/payload, not a description of the class — which is exactly the string this gate consumes. Observed: a guard written to refuse writing to a user's live store shipped with a test asserting three adjacent things (in-repo target refused, default-with-flag-absent refused, outside path returns absolute), all of which already passed. It never called the function with the live store as an explicit argument — the attack the finding named. The guard required its flag only on the branch where the path was omitted, so naming the path walked past it, and the shipped code wrote 49 entries into the real store. A test written by reading the implementation enumerates the branches that exist; a test written from the threat asks what the attacker types.

1a. **Auditor preflight + orchestrator-owned evidence (retro f8f4abf6).** Before dispatching `independent-auditor`, run `python3 ${CLAUDE_PLUGIN_ROOT}/scripts/audit_before_commit.py --preflight --json`. Exit 1 names the missing `intent.md` / `goal.md`: write them from the approved plan, or refuse the dispatch and record why (an auditor without them can only return `look_again`; observed: a round-5 envelope at confidence 0.6 with `context_seen.intent/goal: false`). The auditor is read-only, so the orchestrator runs the relevant suites and passes the result as `test_evidence`; after the auditor returns, the orchestrator appends the envelope, stamped with `run_id` and `diff_range`, to `.build-loop/judge-decisions.json` and re-runs `owed_verification.py check`. On `riskSurfaceChange` runs, arming is range-strict: a verdict rendered before a fix commit no longer covers the run, so each fix commit re-owes the auditor and the cross-vendor round. Pass every prior-round finding as `known_open_items` so the re-review checks the fix did not undo it (observed: fix commit `45d6e2e2` removed a 64 KiB PEM cap an earlier round had added).

1b. **Stranger test + release-surface scan (auth / admin / owner / debug / gated surfaces).** When the diff touches any such surface, both `independent-auditor` and `security-reviewer` must answer *what can a person who installs the Release build fresh, with their own account or Apple ID, reach?* (full rule in each agent file). On Apple projects (`Package.swift`, `*.xcodeproj`, `project.yml`, or Swift sources) the orchestrator runs `python3 ${CLAUDE_PLUGIN_ROOT}/scripts/release_surface_scan.py --path . --files <changed files> --json` and passes the JSON to `security-reviewer` as `release_surface_scan` (that agent has no Bash). The scan is advisory, WARN-level, exit 0: it lists dev-surface markers outside a debug-only `#if`, and the reviewers decide severity. Decide whether a hidden or gated surface should exist in Release at all **before** rating how well it is protected; disclosing a hidden feature to App Review is not a fix. Incident 2026-09-25: a five-tap owner/admin panel gated by client-side trust-on-first-use passed both reviewers, who checked that an existing owner could not be displaced and never modeled a stranger's fresh install.

1c. **ACP checklist (only when the diff touches Agent Client Protocol code).** Run:

   ```bash
   git diff --name-only <pre_build_sha>..HEAD | grep -Eiq '(^|[/_.-])acp([/_.-]|$)|agent[-_]?client[-_]?protocol' \
     || git diff -U0 <pre_build_sha>..HEAD | grep -Eq 'session/(new|prompt|cancel|update|load|resume|request_permission)|agent-client-protocol|agentclientprotocol'
   ```

   Exit 0 → load `Skill("build-loop:acp-practice")` and run `skills/acp-practice/references/review-checklist.md`; record one `ACP-<n>` line per item in Review-G. A `❌` item routes to Iterate; `⚠️ untested` items do not block but must be listed. Exit 1 → skip; nothing is recorded.

2. **Input**: the rubric from `.build-loop/goal.md` + the implementer's diff (`git diff HEAD~1` or the changed-file set).
3. **Output**: JSON envelope with `verdict` ∈ {yay, nay, suggest_correction, look_again} + normalized `findings[]` (`severity: critical|high|medium|low`). See `agents/independent-auditor.md` for the full schema.
4. **Routing** (QM v0.13.0 normalized severities; legacy `major→high`, `minor→medium`, `info→low`):
   - `verdict: yay` → proceed to sub-step B (Validate)
   - `verdict: nay` (paired with a `critical`/`high` finding) → route back to **Execute** for fixes (strong-checkpoint; no iteration counter burn yet on critic-only failures). If the diff reveals the *plan* is wrong, re-plan instead — orchestrator's call.
   - `verdict: suggest_correction` with `auto_fixable: true` AND `severity in {medium, low}` → Auto-Resolve queue (Sub-step F)
   - `verdict: look_again` → operator gathers the named `missing_artifacts` and re-runs the auditor
   - `severity: medium|low` findings → record in `.build-loop/issues/` and proceed; `critical|high` never proceed silently (they block the final pass — see Sub-step G no-critical/high exit gate)
5. **Escalation**: if the same chunk fails critic twice, escalate the implementer to Opus per `model-tiering` skill §Escalation Triggers.
6. **Skip** on re-reviews after Iterate (critic already saw the diff at first pass) unless Iterate touched different files. Skip entirely for trivial chunks (single-file typo, config value).
7. **Push-hold marker (set on blocking verdict, clear on resolution)** — close the "autonomous push of un-reviewed work" defect at the git layer, not the app layer. When the auditor returns `verdict: nay` OR `verdict: suggest_correction` OR `verdict: look_again` AND those findings are NOT yet resolved, immediately set the push-hold marker so a parallel autonomous push (self-review `apply_push`, `codex-autonomy-poller`, any path that doesn't consult `deployment_policy.py`) gets blocked by `hooks/git/pre-push`:

   ```bash
   python3 ${CLAUDE_PLUGIN_ROOT}/scripts/push_hold.py --set \
       --source review-a \
       --reason "<verdict> from independent-auditor (run <run_id>)" \
       --auditor-verdict "<verdict>" \
       --finding-ids "<comma-separated finding ids>" \
       --run-id "<run_id>" --json
   ```

   The marker is auto-detected as a hold by the pre-push hook even when the orchestrator crashes mid-run — that's the whole reason it lives at the git layer. On re-audit pass (verdict `yay`, OR every prior `critical`/`high` finding now has `resolved: true` in `state.json.runs[-1].judge_decisions[]`), CLEAR the marker:

   ```bash
   python3 ${CLAUDE_PLUGIN_ROOT}/scripts/push_hold.py --release \
       --reason "auditor findings resolved (run <run_id>)" --json
   ```

   The state.json signal is a backstop: if the marker was somehow lost, `push_hold.evaluate_push` will still detect an unresolved blocking verdict in `runs[-1].judge_decisions[]` and block. The explicit marker takes precedence; both are honored. Bypass exists at `BUILDLOOP_PUSH_HOLD_BYPASS=1` (logged to `.build-loop/audit-log.md`) for genuine emergencies — never in autonomous mode without an explicit operator decision. The pre-push hook is installed via `python3 ${CLAUDE_PLUGIN_ROOT}/scripts/install_git_hooks.py --install` (idempotent; mirror of the existing `audit_before_commit.py` install pattern).

### Sub-step B: Validate (graders + memory-first gate)

Test every criterion from Assess with evidence.

**Keep validation bounded.** Default graders, smokes, and functional checks to quick runs (seconds–minutes) — most are fast. Escalate to a long-running test only when a radical or unexpected result genuinely needs more time to characterize, and note that in the Review-G report rather than silently running long. A bounded live check that catches what a mocked/green suite hides (e.g. a real-osascript smoke over a mocked unit test) outranks a long run that adds no signal.

**Share presentation validation** (every build): follow `references/share-presentation.md` and run `share_presentation_check.py` against the applicability record. For applicable surfaces, validate actual fetched metadata/assets and native outgoing payloads plus available mobile/desktop recipient previews. Fix confirmed defects; report missing receiver/device evidence as unverified, separately from structural passes. This applies even when `uiTarget == null`.

**UI validation — build-loop-owned route** (`uiTarget != null`): dispatch `ui-validator` first, then run the static design-rule scanner and UI input/output contract check. For a renderable UI change, use targeted headless IBR when installed, following `references/ibr-ui-verification-policy.md`; a user request for IBR makes that pass required. IBR findings enter the same Validate/Iterate record as other rendered evidence. When unavailable, use the documented platform screenshot/AX fallback and name the coverage gap.

**UI validation fallback**: paste `fallbacks.md#web-ui` into the validation subagent prompt when `ui-validator` cannot render the route. The fallback contains 10 specific grep checks (Gestalt violations, touch targets, missing handlers, missing aria-labels, status-pill anti-patterns, off-token colors, non-8pt spacing, console leftovers, mock data) plus a file-check matrix for landmarks, focus styles, and viewport tags. Findings get `⚠️ static-analysis only — browser/simulator evidence unavailable` in the Review-G report. This is the standalone UI validation path — degraded vs rendered validation, but not silent.

**UI input/output contract validation** (`uiTarget != null`): read the plan's `## UI Input/Output Contract` section and compare it to changed UI files before visual validation. Confirm every user input and system output in the changed surface has a data taxonomy, operation/domain verb, component mapping, state coverage, modality fallback when relevant, validation/security layer, and schema/API/design-system trace. Missing coverage is a Validate failure unless the change is copy-only and the contract explicitly says no data surface changed.

**UI container validation** (`uiTarget != null`): compare the rendered changed
surface with the plan's `## UI Container Contract`. Require one constrained
probe of the actual parent container and representative long text; check
wrapping, clipping, overlap, and whether the last control remains reachable.
Record the measured size, text state, and screenshot or AX evidence path. If
IBR cannot inspect the running surface, use a platform screenshot/AX fallback
and report what remained unverified. A build or source inspection is not a
visual pass.

**Calm Precision core-consideration validation** (`uiTarget != null`): check `.build-loop/app-contract/ui.md` or the implementer return envelope for the relevant Calm Precision principles, foundations, and implementation effects. Missing consideration is a Validate failure for non-trivial UI work, because Calm Precision is a design gate, not a passive reference.

**Code-based graders first** (fast, deterministic):
```
test suite           → pass/fail
lint / type check    → pass/fail
build                → pass/fail
accessibility        → threshold pass/fail (if web)
schema validation    → pass/fail
custom assertions    → pass/fail
design-rule scan     → must-fix=0 pass/fail (uiTarget != null only)
ui io contract       → pass/fail (uiTarget != null only)
```

**Retrieval boundary probe (when a changed path selects, filters, ranks, or
returns evidence):** At Assess, write a small JSON probe spec using
`scripts/retrieval_review_probe.py`'s documented schema. Include a broad query
and constrained variants with a named entity, role, date, or different task
verb that could wrongly enter the same shortcut. Assert `expected_route`,
`top_id` or `required_ids`, and `forbidden_ids` where the intended evidence is
known. For an answer-bearing section, set `required_evidence` to entries such
as `{"id":"source-page","contains":["model name"]}` so a correct page with
an irrelevant snippet cannot pass. Use `distinct_top_pairs` when two constrained queries must lead to
different evidence. For a claimed read-only SQLite path, set `no_write_paths`
to the database or an alias. The probe compares database and WAL/SHM sidecar
metadata plus the parent directory before and after each real query. Run:

```bash
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/retrieval_review_probe.py" \
  --spec .build-loop/retrieval-probes.json --workdir "$PWD" --json
```

Exit 1 is a Validate failure and routes to Iterate. Exit 2 means the probe
itself is invalid and must be repaired. If a changed retrieval boundary has no
probe spec, record the criterion as unverified; a green unit suite or clean
architecture graph does not close it. The independent auditor receives the
spec and result in `test_evidence` and grades oracle completeness against the
constrained cases, not only broad positives. The probe reports a concurrent
writer as a changed no-write path; investigate attribution before changing
the implementation.

**Perturbation spot-check (advisory, WARN-only — outcome-based graders on a risk-surface change)**: an outcome-only grader (a test/assertion whose whole signal is pass/fail) can be Goodharted — a gamed or overfit implementation passes the check without satisfying the rule, and a plain pass/fail oracle cannot see it (arXiv:2606.09863 false-success; RLVR obfuscated-enumeration arXiv:2604.15149). When a grader above is **outcome-based** (test/assertion pass/fail, not a structural/lint check) AND `triggers.riskSurfaceChange` is set, re-run that grader once under an isomorphic perturbation and record whether the pass/fail flips:

```bash
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/perturbation_spotcheck.py" \
    --check-cmd "<the grader command, with {input} where the changed source path goes>" \
    --input "<changed source file under this outcome gate>" \
    --mode rename            # rename identifiers; use --mode reorder for order-independent inputs
```

The check exits 0 by contract (WARN-only — **it never blocks the build or routes to Iterate**; omit `--strict`). A legitimate outcome check is invariant under an isomorphic perturbation, so a **flip** (`WARN: pass flipped under …`) is an advisory signal the oracle may be gamed/overfit — record it in the Review-G `## Notes from judges` as `perturbation_spotcheck: WARN (<perturbation> flipped) — inspect the oracle` and let the operator judge; a clean run records `perturbation_spotcheck: clean`. Skip entirely when no outcome-based grader ran, or when `triggers.riskSurfaceChange` is unset.

**Silent-failure guard test — mutation-verify (any change touching a guard that fails without raising)**:

**Trigger** — a guard fails SILENTLY when a break yields a wrong-but-well-formed result instead of an error. Two shapes qualify, verified on identical terms: a guard that decides what a write is ALLOWED (a "never modify X" / "never delete Y" / "reject a path outside Z" boundary: an `isSidecarPath` write-fence, a path allowlist, a destructive-op gate), and a guard that decides what a read RETURNS (a filter, an exclusion predicate, a status or visibility check).

**Test shape** — the test MUST import and exercise the SHIPPED guard, never a copy of its logic pasted into the test. A test that asserts against its own duplicate passes even when the shipped guard is broken to `return true` — a test that cannot fail blocks nothing.

**Where to plant the mutation** — derive the target from what the guard's filter EXCLUDES, not from a convenient example. Mutation-verify it: flip the shipped guard to the wrong verdict, re-run only that test, confirm it now FAILS, restore. A dying mutant inside the guard's existing coverage proves the assertion is wired, not that the guard covers the defect.

**Observed:** an Obsidian plugin's sole never-modify-`writing/` guard had a test that re-implemented the guard, so it stayed 20/0 green when the real guard was mutated to always-allow; a store's `neighbors()` excluded rows whose OWN `verification_status == 'rejected'` (the rejection record, not the withdrawn claim), so a retracted assertion kept being served by 8 of 9 read paths behind a test asserting "no returned row has status 'rejected'" — trivially true whether or not retraction worked; separately, a guard checked `extraction_method='wikilink'` rows for fabricated confidence, a planted mutation on a wikilink row died and the guard was recorded verified, while all 3,897 real synthesized confidence values sat on `frontmatter` rows the guard could not see. A guard test that stays green against a broken guard, or that only ever mutates inside its own blind spot, is a fake test — treat it as a Validate failure (route to Iterate: import the real guard, retarget the mutation at the exclusion, then re-mutation-verify). **How** (one line): flip the guard's return in place → re-run its test → expect red → `git checkout -- <guard-file>`. Memory: `feedback_verify_test_validity_by_mutation`, `feedback_guard_test_written_against_implementation`, `mutation-test-must-target-the-guards-blind-spot`. No new script/agent — the rule + memory are the mechanism; a deterministic mutation-runner is a possible follow-up, not built here.

**Design-rule scan** (when `uiTarget != null`):
```
node "${CLAUDE_PLUGIN_ROOT}/skills/build-loop/scanners/audit-design-rules.mjs" --root=<project> --platform=<swiftui|react|web> --json
```
Exit 0 = clean. Exit 1 = warnings only (continue, log). Exit 2 = must-fix found (fail; route to Iterate).

This is the static-analysis gate that catches what mockup-parity misses — colored status pills, ungated `.repeatForever`, raw `UIColor` outside Theme, literal `cornerRadius`, body-copy `.font(.system(size:))`, icon-only `Image(systemName:)` without accessibility labels. Maintained in `scanners/audit-design-rules.mjs`, dependency-free Node 18+, per-platform packs.

**Visual validation** (REQUIRED when `uiTarget != null`): the static scanner cannot catch rendering bugs — an upside-down arc, an invisible track stroke, a row clipped behind a floating tab bar, a chip that wraps. After the scanner passes, render the actual screen via the platform's preferred tool:
- iOS / macOS / watchOS: `xcrun simctl io booted screenshot` after installing and launching the build, or the built-in native AX driver for macOS interaction checks
- Web: browser/screenshot tooling against the dev server URL
- Fallback: static scanner + explicit missing-visual-evidence note

**The audit is mandatory; the verdict is advisory.** The screenshot/browser artifact path MUST be written to `state.json.runs[].artifacts.uiAudit[]` and surfaced in the Phase 4 Report `## Notes from judges` section. **Findings are WARN-only — never block the build** (same posture as `synthesis-critic`). The user retains final visual judgment; build-loop's job is to guarantee the artifact lands in the operator's view before any TestFlight/preview/production push. Subjective UI judgments (intended chrome change vs scope creep, deliberate layout shift vs regression) cannot be mechanically distinguished from intended changes — a fail-closed audit would halt every legitimate UI change with false-positive layout-shift noise. Per [[pattern_buildloop_coordination_default]]. **Scope-creep signal:** if the diff vs prior baseline shows substantial pixel delta on routes the plan did NOT name as touched, surface in `## Notes from judges` as `scope_creep_signal` with the route list — advisory only; build does NOT pause and does NOT route to `## Held`.

For returning-user states (post-onboarding screens, dashboards with data), use the DebugSeeder pattern (see `templates/ui-subagent-prompt.md` §DebugSeeder) so visual states can be verified in seconds without manual data entry. Build 55 of a real shipped app passed scanner exit 0 but rendered an upside-down semicircle gauge with stray tick marks because no one rendered the actual screen — visual validation is non-negotiable for UI work.

**Live HTTP/SSE smoke** (REQUIRED when `triggers.runtimeServer == true` AND the diff touches `runtimeServerInfo.server_module` OR `runtimeServerInfo.embedded_ui_module`): pytest with mocked SDKs is necessary but not sufficient for projects that ship a live server — it does not iterate real DOM trees, does not open SSE connections, and does not render embedded HTML. Implements decision `_unscoped/0003`. The 5-step procedure:

1. Restart the server in background. Read `state.json.runtimeServerInfo.start_command` if present, else fall back to `uv run <package> --serve --port <default_port>` derived from `pyproject.toml`'s package name and `runtimeServerInfo.default_port`. Redirect stdout/stderr to `/tmp/buildloop-serve.log` for forensic surface in Review-F.
2. Wait up to 15s for `/api/status` (or `/`) to return HTTP 200 — poll once per second.
3. Run a 5-second curl POST against the SSE route:
   ```
   curl -sN -X POST http://localhost:<port><sse_route> \
       -H 'Content-Type: application/json' -d '<minimal-prompt>' --max-time 5 \
       | grep -oE '"type":\s*"[^"]+"' | sort -u
   ```
4. Read the UI's event-handler switch at the locations from `runtimeServerInfo.event_handler_locations[]` and extract every handled event type (regex on `d\.type === '([^']+)'` and `d\.type == "([^"]+)"`). Skip this step when `embedded_ui_module: null` (API-only services have no embedded UI to compare).
5. **Fail the build** when an observed event type from step 3 has no matching handler arm from step 4 — this is the silent-server, ignored-client class of bug. Surface as a Validate failure → routes to Iterate.

If any infrastructure step fails (server won't start, curl errors, can't parse handler) → log evidence to `.build-loop/issues/live-smoke-<date>.md` and surface as `⚠️ untested live-flow` in Review-F. Do NOT fail the build on infrastructure issues — only on the specific server/client contract violation. Heavier integration tests (Playwright/Selenium) are still the right answer for full correctness; this gate is the cheapest check that catches what pytest-with-mocks cannot.

**LLM-as-judge graders second** (for nuanced criteria):
- Each criterion → its own focused judge prompt
- Binary pass/fail output only
- No multi-dimension scoring in a single prompt

**Evidence collection**:
- Every pass/fail must have evidence: command output, screenshot, or judge reasoning
- Use `verification-before-completion` for evidence-based claims
- No criterion marked "pass" without proof

**Risk-targeted acceptance selection (runs before acceptance commands):** Re-run `scripts/acceptance_selector.py` from `references/targeted-acceptance.md` with the actual changed files, criteria, risks, run-local plan path, run ID, and current boundary. Execute only `selected[]` argv lanes and retain `.build-loop/acceptance-selection.json` with their reasons and costs. Missing manifest/context, substitute run paths, exit 2, or `verdict: incomplete` routes to Iterate; none may fall through to ad hoc acceptance commands. After execution, write the digest-bound `.build-loop/acceptance-results.json` receipt and require `acceptance_selector.py --run-id "<run_id>" --verify-results` to pass. `run_close_lint.py` independently blocks close with `acceptance_incomplete` when a selection exists without exact passing receipts. Do not run an unselected full suite after a targeted pass; a newly surfaced dependency or risk first updates the inputs and reruns selection. Release, explicit governing policy, or uncovered targets may select the full suite. Merge stays targeted unless the manifest declares a `required_on: ["merge"]` lane. When deterministic boundary oracles cover every criterion and no qualitative judgment remains, record the LLM-as-judge step as `not_applicable: deterministic_oracles_complete`; this removes redundant model spend without weakening the independent Review-A audit.

**Acceptance-probe re-run gate (deterministic gate #1 — first selected behavioral oracle, before any criterion can be marked passed)**: re-execute every `acceptance_probe` captured in Phase 1 Assess against the post-fix tree:
```
python3 ${CLAUDE_PLUGIN_ROOT}/scripts/acceptance_probe.py rerun --goal .build-loop/goal.md --workdir "$PWD" --json
```
Per-criterion `gate_verdict`:
- `passed` — the probe ran and its output **no longer matches the captured baseline-failure**. The criterion's data-layer evidence is necessary but NOT sufficient; this re-run is the boundary observation that makes "passed" real. Proceed to the criterion's other graders.
- `blocked` — the probe **still returns its baseline-failure state**. A blocked criterion **CANNOT be marked `passed`, and CANNOT be deferred inline** (no "out of scope" prose drop — that exact scope-drop is the evidenced failure this gate closes, sample-app 2026-06-13). It routes to Iterate like any Validate failure. If the run nonetheless needs to defer it, the deferral is a **DECISION-class surface**: pass the criterion's `decision_command` through the existing autonomy gate —
  ```
  python3 ${CLAUDE_PLUGIN_ROOT}/scripts/autonomy_gate.py --workdir "$PWD" \
      --action "defer acceptance criterion <id>" --command "<decision_command>" --json
  ```
  with `.build-loop/config.json` `autonomy.confirmFor` carrying `"defer acceptance criterion *"`, so the verdict is `confirm` and the item lands in Sub-step G's `## Held` (explicit operator confirmation), never an inline prose defer. This reuses the Sub-step F Auto-Resolve wiring — no parallel surface.
- `unverifiable` — the criterion carried no probe (flagged at Assess). The re-run has nothing to execute; the criterion falls through to its LLM-judge/other graders as today. Surface `⚠️ <id> unverifiable — no acceptance_probe` in Review-G.
- `error` — the probe could not run (timeout / OS error). Surfaced, not silently passed; treat like an infrastructure-failure note and re-attempt or route to Iterate.

`rerun` exit 0 = no criterion blocked; exit 1 = at least one blocked. Skip cleanly when goal.md has no `acceptance_probe` block (legacy/opt-in run; `no_probes`). Boundary discipline: the probe's declared `boundary` (`data|api|render|console|visual`) is the boundary the re-run observes — a `console`/`render` criterion is re-checked at that boundary, not via a cheaper `data` proxy. Full contract: `scripts/acceptance_probe.py` module docstring; Phase 1 capture in `phase-1-assess.md` §"Acceptance-probe contract".

**UI intent evidence.** For a UI task with a host-supplied receipt, include this command in the selected acceptance checks. Run it on fresh evidence before marking the corresponding criteria passed.

```sh
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/acceptance_probe.py" ui-intent --workdir "$PWD" --evidence "$UI_EVIDENCE" --json
```

The host supplies a `rosslabs.ui-evidence.v1` JSON file with the goal, aggregate status, project-relative input paths and SHA-256 digests, and checks with subject, kind, decision source, required flag, status and expected and actual values. Validate every input against the checkout. Exit 0 with `match` covers only the required observations. Report optional gaps separately. Exit 1 identifies drift and exit 2 means evidence is incomplete, inconsistent or stale. Refresh evidence and repeat the check before claiming acceptance. Keep existing drift advisory during the pilot. Without a selected UI check, continue the ordinary review. Omitting `--evidence` returns `skipped`, which grants no UI acceptance.

**Runtime smoke gate (post-tests, pre-LLM-judges)**: after code-based graders pass, invoke `python3 scripts/runtime_smoke.py --changed-files <list> --workdir "$PWD" --json` whenever any changed file matches a runtime-smoke trigger. The script auto-detects a dev-server adapter from the project's manifest (Next.js today; FastAPI, Express, and SSE-consumer adapters are documented future slots). `pass` proceeds; `fail` routes to Iterate using the smoke envelope's `findings` as the rubric; `skipped` (no trigger matched or no adapter for this stack) records `runtime_smoke: skipped (<reason>)` in Review-F and proceeds — library-only repos never fail this gate. See `references/runtime-smoke-triggers.md` for the full trigger-pattern table and adapter roadmap, and `agents/build-orchestrator.md` §"Review-B: Runtime smoke gate" for the routing rules.

**Pytest collection follows affected imports.** For local Python changes, use the selected pytest run's collection evidence when it already covers the affected modules. Otherwise run `python3 scripts/pytest_collect_gate.py --workdir "$PWD" --paths <affected test files or directories> --json`. Include import consumers. For shared test infrastructure, packaging, dependency changes, unclear import impact or a required repository gate, collect across all relevant roots. Preserve pre-push and release checks. Route failures and runner errors to Iterate. Record skips and resolve missing paths before claiming coverage. Skip Python collection for unrelated UI-only changes.

**Review dynamic behavior.** Check the changed interaction against a meaningful state transition, such as switching appearance while the view is open. Where a missed event could cause harm, verify recovery or expiry. Challenge unexplained constants, recurring work without consumers and teardown that could stop a borrowed resource.

**Memory-first gate (on any failing criterion)**: before routing failures to Iterate, the orchestrator runs the gate (read_logs → synthesize symptom → invoke `Skill("build-loop:debugging-memory")` → act on verdict). See `agents/build-orchestrator.md` §Phase 4 sub-step B for the orchestrator's exact when-to-fire and gate-recording policy. **Memory is a hypothesis, not a patch — every verdict routes to Iterate as an adapted plan by default**:

- `KNOWN_FIX` → adapt prior incident as the Iterate fix plan. Direct-apply only when all three gates hold: file match + version match + second validation signal (stack frame, error class, or log entry). Otherwise behave as LIKELY_MATCH.
- `LIKELY_MATCH` → adapt prior incident as the Iterate fix plan
- `WEAK_SIGNAL` → note reference in the Iterate plan, investigate normally
- `NO_MATCH` → standard Iterate fallthrough; store at sub-step G Report for future learning

The memory gate is always on. Build Loop bundles the debugger core and reads and writes the same project-local `.claude/memory/` store through `bin/build-loop-debugger.js`; no standalone package or MCP server is required. The strict direct-apply triple-gate spec lives in `skills/debugging-memory/references/search.md`.

**Output**: per-criterion pass/fail with evidence. Any `fail` → Iterate. All `pass` → sub-step C.

### Sub-step C: Optimize (opt-in, only with a mechanical metric)

Metric-driven autonomous optimization using Karpathy's autoresearch pattern. Opt-in — runs only when a mechanical metric exists AND the user hasn't disabled it.

**Load the `build-loop:optimize` skill for the full protocol.**

Commit the build changes before optimizer initialization; `--init` requires a clean source baseline and keeps DOE artifacts under `.build-loop/optimize/`.

1. **Discover targets**: Run `python3 ${CLAUDE_PLUGIN_ROOT}/scripts/optimize_loop.py --detect --workdir "$PWD"`.
2. **`simplify` is always available** when code changed: reduces line count in files changed by Execute. Metric = total lines, direction = lower, guard = build passes.
3. **Other targets** appear when the repo has the right tooling (build script → optimize-build, bundler → optimize-bundle; coverage optimization needs an explicit evaluator and scope).
4. **Budget**: 3-5 iterations (polish, not deep optimization).
5. **Post-loop**: dispatch `overfitting-reviewer`. Archive to `.build-loop/optimize/experiments/`.

**Skip** when: no mechanical metric, build was trivial (<20 lines), or user opts out. Optimization results feed back into Validate as additional evidence.

### Sub-step D: Fact-Check & Mock/Privacy Scan

Nothing false, fabricated, or placeholder reaches the user. Three gates, run in parallel. Load `phases/fact-check.md` for detailed guidance.

- **Gate 1 — Fact Checker**: Trace every rendered %, $, score, count, or assessment to its data source. Flag "always", "never", "100%", "guaranteed" — replace with accurate language unless genuinely absolute. Every rendered metric needs a traceable path: source → transformation → display. Every raw number also needs an explicit unit at its source: before reporting numbers from a facts or benchmark JSON file, run `python3 ${CLAUDE_PLUGIN_ROOT}/scripts/unit_guard.py check <file.json>` and pass its output to the fact-checker; exit 1 means a missing unit, an implausible magnitude, or a likely unit mix, and blocks those numbers.
- **Gate 1b — External-source adaptation** (fires on `triggers.externalSourceAdaptation`): load `Skill("build-loop:repository-intelligence")` and grade the diff against the SHA Phase 3 pinned. Two questions the other gates do not ask. **Concept or implementation?** The skill's contract is reuse of concepts and interfaces, not copied implementation; a diff reproducing an external file's structure line-for-line is a finding even when it compiles and passes tests. **License fit?** Check the source's license against this repo's — a permissive license removes an objection, it is not evidence the implementation fits. Also confirm no `inferred` concept from the Phase 3 scan became load-bearing without promotion to `source-confirmed`. WARN by default; BLOCK on an incompatible license, or on copied implementation whose license requires attribution this repo does not carry.
- **Gate 2 — Mock/Privacy Data Scanner**: Run via `mock-scanner`. Lightweight scan of production code paths and public release/package surfaces for residual mock/placeholder data and private data leaks — hardcoded fake data, placeholder text, faker/random in display paths, stubs replacing real implementations, live-looking API keys/secrets, absolute local paths, private vault/wiki/session paths, persona/profile exports, customer/user lists, resumes, calendars, private notes, transcripts, hostnames, Rally runtime logs, worktree bundles, and other personal or machine-specific data. Exclude test files, dev-only code, and clearly synthetic documentation examples.
- **Gate 2a — Publish check** (deterministic; before any push to a remote another person can read): Gate 2's scanner reads production paths and skips data, docs, tests and generated records, which is where measurement output quotes other repositories. Ask and answer in the Report: (1) Is the push target public, or shared beyond the owner? (`gh repo view --json visibility`). (2) Does the diff record measurements, transcripts, samples or `repo/path:line` keys from any other repository, and is each of those repositories public? (3) Does any committed default, fixture or record name a path on this machine (`/Users/<name>`, `/home/<name>`)? Then run Code Audit's checker when that plugin is installed: `python3 <code-audit plugin root>/skills/code-principles/scripts/publish_check.py --repo "$PWD" --range <upstream>..HEAD --from-gh <owner>`. Private names come from `~/.code-audit/private-names.txt` plus the owner's private GitHub repositories, never from a list inside the repository. The checker blocks (exit 1) on a credential or a machine path, and warns (exit 0, listed) on a private name. Exit 1 on a public target blocks the push and routes to Iterate: remove the path or move the record out of the repository; a credential that was ever committed is rotated first. Warnings do not block: list each private name in the Report so the owner can relabel it (`private-desktop-app`) before a launch that depends on secrecy. A private name or credential already on the remote needs the owner's decision on a history rewrite; a new commit does not remove it. If Code Audit is absent, answer the three questions by grep over `git diff <upstream>..HEAD` and `git log <upstream>..HEAD` and record `publish_check: manual`.
- **Gate 2b — Memory/Resource Leak Scanner** (only when the diff touches long-lived runtime code — a daemon, service, server, registry, app-lifetime controller, or stream/parser path): run via `leak-scanner`. Lifecycle accounting: every acquire site (insert/register/spawn/open/subscribe/buffer) must have a release path that fires on the real input, including the uncooperative case. Core checks: unbounded collections fed by external input (memory AND the disk/inode/fd sprawl the same client-controlled key drives), terminal-only eviction predicates (the *terminal* set ≠ the *evictable* set — sweeps must age stale non-active entries), idempotency maps with no forget-point, registration without deregistration, retain/Arc cycles, spawn-without-reap (per-session helpers need session-end cleanup, a single-instance guard, or orphan self-exit), unclosed handles/sessions, and uncapped stream buffer accumulation (enumerate ALL entry forms and accumulating states — a cap on one introducer/sub-code is a false cap). **Scan the whole long-lived surface, not only changed lines** — the highest-value leaks are often pre-existing siblings of the changed code (a second unbounded map in the same registry), so the scanner sets `preexisting` per finding. Routing mirrors Gate 5: **new-content** blocking findings (introduced by this diff) require an `adversary_move` and route to **Iterate**; **pre-existing** blocking findings log to `.build-loop/issues/` with a break-what-if note (user decides scope — do not block the current build on a leak the diff did not introduce). For any eviction fix, honor the finding's `recovery_safe` flag: an eviction that is not recovery-safe (drops correctness state — sequence counters, cursors, dedup keys — with no rehydration path) must pair eviction with rehydration or bound a different way. Warnings go to Report.
- **Gate 3 — Architectural Violation Check**: when Phase 2 produced an Architect design, run the "After code" step in `references/architect-tool.md`. Then invoke `Skill("build-loop:architecture-rules")` (no plugin gate — the native skill no-ops cleanly when `.navgator/architecture/index.json` is absent). Executes `navgator rules --json` and classifies blocking (`circular-dependency`, `layer-violation`, `database-isolation`, `frontend-direct-db` at error) vs warning (`hotspot`, `high-fan-out`, `orphan`, `shallow_module`). Flags recurrences against `.navgator/lessons/lessons.json`. For cross-layer changes, escalate to `Skill("build-loop:architecture-review")` for the full integrity review. **`shallow_module` findings** (from the `architecture-scout` `review-rules` envelope or the native `rules` engine — a thin pass-through with high fan-out and low fan-in) are surfaced in the Report `## Notes from judges` as advisory design guidance ("consider deepening `<component>` behind a narrower interface"); they are WARN-only and never route to Iterate.
- **Gate 4 — Plugin Cache Sync Check** (only when `pluginWork: true`): run `python3 ${CLAUDE_PLUGIN_ROOT}/scripts/check_cache_sync.py --host claude --source <plugin-source-repo>` for Claude runtime surfaces. If the build changes Codex-visible surfaces (`.codex-plugin/`, `AGENTS.md`, `README.md`, `skills/`, or `commands/`), also run `python3 ${CLAUDE_PLUGIN_ROOT}/scripts/check_cache_sync.py --host codex --source <plugin-source-repo>`. `[DIVERGED]`, `[MISSING IN CACHE]`, or stale installed Codex versions are **blocking** when they affect the host being used — runtime invocations will hit stale or missing files. Fix with `python3 ${CLAUDE_PLUGIN_ROOT}/scripts/sync_plugin_cache.py --source <plugin-source-repo> --host <claude|codex|all>`, which syncs committed `HEAD` by default; use `--dirty --file <path>` only for explicit temporary runtime testing. Defer version bumps until the feature batch is declared complete (see Gate 6). Missing cache with no installed version skips silently (user has not installed the plugin, nothing to break).
- **Gate 5 — Design-Rule Scanner** (only when `uiTarget != null`): run `audit-design-rules.mjs` across full project (broader than Sub-step B's changed-files scope). Surfaces any pre-existing must-fix violations newly observable due to scanner rule additions. Pre-existing findings on first run are logged to `.build-loop/issues/` with break-what-if analysis (user decides scope). New-content findings are blocking. See `phases/ui-validation.md` for tuning.
- **Gate 5a — UI Input/Output Contract Scan** (only when `uiTarget != null`): walk the full rendered surface touched by the build and trace every input/output against `## UI Input/Output Contract`. Flag user-visible data without a component mapping, validation layer, state branch, or source trace. New-content gaps are blocking; pre-existing gaps are logged to `.build-loop/issues/` with user impact and recommended follow-up.
- **Gate 6 — Version-Bump Advisor** (only when `pluginWork: true`): run `python3 ${CLAUDE_PLUGIN_ROOT}/scripts/version_advisor.py --workdir "$PWD"`. Default state is `hold` — emits a one-line note in Review-F: `"N commits accumulated since vX.Y.Z. Holding version. Create .build-loop/release-pending.md when the batch is ready."` Switches to `suggest` only when `.build-loop/release-pending.md` exists. The marker may declare `bump: minor` or `bump: major`; absent or invalid declarations default to patch because one push is one release. Review-F surfaces `breaking_commits` for the release author's decision and asks for explicit user confirmation before any plugin.json edit. Never auto-bumps. Never blocks.
- **Gate 7 — UX Triage** (only when `uiTarget != null`): run `python3 ${CLAUDE_PLUGIN_ROOT}/scripts/ux_triage.py --workdir "$PWD" --clear`. Static-scans for four dimensions — interactability, performance, data-accuracy beyond current scope, usability — across the full project (not just changed files). Each `blocker` or `major` finding becomes a queue entry in `.build-loop/ux-queue/<id>.md` with a complete fix plan, evidence, files-touched, and an `architecture_impact` flag. Minor findings stay in the Review-F report only. The agent layer augments static findings with `performance-assessor` and `fact-checker` agent dispatches against the same surface for dimensions the static scanner can't fully cover. Queue entries feed into Phase 5 Iterate (see "Iterate input contract" below). Never block the current build — UX rot fixes ride along, they don't gate.
- **Gate 8 — UI Coverage-Gap** (only when `uiTarget != null`): compare changed surfaces against existing project test files and the UI input/output contract. If a changed critical surface has no interaction/render coverage, add a queue entry to `.build-loop/ux-queue/` with `dimension: test-coverage` and a proposed repo-native test plan. Build-loop does not auto-draft `.ibr-test.json` files.
- **Gate 9 — README Currency** (every build; generic, not plugin-only): run `python3 ${CLAUDE_PLUGIN_ROOT}/scripts/readme_currency_check.py --workdir "$PWD" --diff-range <pre_build_sha>..HEAD --json`. If the run changed a user-facing surface (a command, skill, agent, or CLI/`bin` entry per `readmeCurrency.surfaceGlobs`) but touched no README/`AGENTS.md` (`readmeCurrency.readmePaths`), it emits `verdict: warn` naming the undocumented surface. **WARN-only, never blocks** (advisory per the hook charter; exit 0 always) — surfaced in the Review-F report so the doc is updated before the batch ships. Skips cleanly when no surface changed, when disabled (`readmeCurrency.enabled: false`), or when no diff range resolves. Distinct from Gate 4 (which checks README↔plugin-cache *sync*, plugin repos only); this checks README *content currency* in any repo. Config + defaults: `.build-loop/config.json > readmeCurrency`; gate + tests: `scripts/readme_currency_check.py` / `scripts/test_readme_currency_check.py`.

Blocking issues (Gates 1-4) -> route to Iterate; do not halt the run. For Gate 2 privacy findings, the orchestrator invokes the appropriate implementer, auditor, or specialist agent to remediate, then re-runs validation. Prefer `.gitignore` plus untracking for runtime/generated files, archive or private-store relocation over deletion for useful evidence, and redaction/scrubbing over removing useful public documentation. Queue entries (Gates 7-8) -> flow into Phase 5's prioritized work list. Warnings -> include in Report (sub-step G). Auto-bumping is forbidden.

### Sub-step E: Simplify (trim the diff)

Simplify = remove dead code AND restructure over-complex logic/architecture into clearer, equal-or-better-performing forms; preserve behavior + correctness. Both categories run as the default pass on every build.

Run `/simplify` (or load the `simplify` skill directly) against the changed files. The running build-loop subagent reasons over the diff directly and language-agnostically — no external tool required. Focus:

**Dead code (remove):**
- Inline single-use helpers extracted "just in case"
- Dead branches, commented-out code, unused imports
- Collapse try/except that catches a thing that can't happen
- Remove validation for invariants the type system or upstream already guarantees
- Reduce abstractions that have exactly one call site

**Over-complex logic/architecture (restructure — clear wins only):**
- Deep nesting that flattens without behavioral change (early-return, extracted predicate)
- Duplicated logic that a single well-named extraction eliminates (DRY)
- Accidental-quadratic or redundant multi-pass loops where a single-pass equivalent is obvious
- Needless indirection layers that obscure the data flow without protecting a boundary

For changed Python files, `python3 ${CLAUDE_PLUGIN_ROOT}/scripts/complexity_detector.py --changed-files <changed .py files> --json` is a precise accelerator — its ranked hotspot envelope (`high_complexity`, `deep_nesting`, `accidental_quadratic`, `redundant_multipass`, `needless_indirection`) focuses attention on `severity: "high"` candidates. It is diff-scoped, zero-dependency, and non-fatal on unparseable/missing paths. Use it when it applies; reason directly over the diff for all other languages.

**Apply vs. advise.** APPLY a restructure only if all hold: (a) it is a clear win (not a lateral rewrite); (b) the existing test subset for the touched files still passes — reuse the Sub-step B Validate machinery on E's changed paths only, not the full gate; (c) public signatures and observable behavior are unchanged. If ambiguous, uncertain-architectural, or fails (b)/(c) → do not apply; emit as an advisory finding via the existing independent-auditor surface (Phase 4 Report `## Notes from judges`). No perf gate, no benchmark, no cost-proxy — equal-or-better performance is an unmeasured bonus, never asserted or gated.

Applied edits flow through the existing single-writer Phase 3 commit contract — part of the build's diff, not a side-channel.

Preserve: public API surface, test coverage, observability (logging/tracing), documented behavior, and modular boundaries that protect user value, scalability, accuracy, security, testability, or stable interfaces. If an integrated simplification is better, document `MODULARITY EXCEPTION: <reason>`. For **plugin work**: also re-run `plugin-dev/scripts/hook-linter.sh` against any touched `hooks.json` and `grep` the manifest for `../` or bare paths.

**Self-recursive builds:** when `selfRecursive.enabled == true` (the build is editing build-loop itself), Sub-step E also consumes `self_review.py`'s `self_simplification[]` findings as an additional hotspot source. Any simplification applied to build-loop's own code from this list MUST pass `python3 scripts/self_mod_verify.py --scope full --changed-files <the files you changed> --auto-revert --json` (`verdict: pass`) before it is committed. A `verdict: fail` auto-reverts the change; it does not route to Iterate — move it to `.build-loop/proposals/needs-human/` instead.

**Report.** Log one line: `[Simplify] N hotspots, M applied, K advised`; record applied/advised counts in the Sub-step G report. An applied rewrite that later fails a re-validate routes like any Sub-step B failure (Phase 5 Iterate, existing 5x cap).

#### Sub-step E telemetry

**Sub-step E telemetry (mandatory, every Review pass, all builds).** After E completes for this Review pass, the orchestrator MUST append one row to `state.json["reviewE"]` via:

```python
update_execution_state(state_path, 'review_e_pass',
                        files_scanned=[<files E actually inspected this pass>],
                        is_final=<True iff this is the final Review pass>)
```

This is **measurement infrastructure, not a factor** — it is present and identical on every build regardless of any cadence policy. It records *what E did this pass*; it must NOT change *what E does*. `pass_idx` auto-derives from the existing row count (0-based). When a cadence policy scopes E to only iterate-changed files on Review re-entry, the recorded `files_scanned` naturally shrinks on non-first passes — that difference is the signal a deterministic scorer reads. Telemetry write failure is logged, never blocks the build.

### Sub-step F: Auto-Resolve (drain non-destructive open items)

Drain the candidate auto-resolve queue before writing the final scorecard. Items in the queue come from four sources:

- **Sub-step A Critic** — findings with normalized `severity in {medium, low}` AND `suggestion` naming a single `file:line` (canonical independent-auditor finding fields per `agents/independent-auditor.md`; QM v0.13.0 — legacy `minor→medium`, `info→low`)
- **Sub-step D Fact-Check & Mock Scan** — non-blocking gate findings (e.g. `Plugin Cache Sync` divergence, `Version-Bump Advisor` notes when `release-pending.md` is absent, single-file documentation drift)
- **Quality / performance findings this run** (C-HEAL / self_heal_safe_issues) — any quality or performance issue surfaced by this run's self-review, fact-check, simplify, or efficiency scan whose fix classifies SAFE. Auto-fix them in-pass; do NOT defer to followup, do NOT surface. RISKY/DECISION findings from this same path still route to `## Held` / report as usual.
- **Operator queue** — items previously deferred via the `## Held` section of a prior build's report

For each item:

1. Build a short `<label>` and the corresponding shell `<command>` describing the action.
2. Invoke `python3 scripts/autonomy_gate.py --workdir "$PWD" --action "<label>" --command "<command>" --json` (single source of truth — see `references/autonomy-config.md`).
3. Route on the verdict:
   - `auto` (exit 0) → execute the action via the appropriate implementer/script and record the result in `## Done` for Report.
   - `warn` (exit 0) → execute the action (does not block), record in `## Done` with `[warn] <reason>` prefix, and emit a one-line entry to `state.json.runs[].autonomyEvents[]` for match-rate tracking. See `references/autonomy-config.md` §"Warn-before-block workflow" for the autonomyEvents shape.
   - `confirm` (exit 1) → record in `## Held` with the `reason` field from the gate's envelope verbatim. Do NOT prompt the operator inline.
   - `block` (exit 2) → record in `## Blocked` with the same reason field.

Cap auto-execute attempts per item at the existing Iterate ceiling (5x). After the cap, demote to `## Held` with reason `"auto-resolve cap reached after N attempts"`.

**What does NOT belong in Auto-Resolve:**
- Strong-checkpoint findings from Sub-step A — a `nay` routes back to Execute (no iteration counter burn).
- Sub-step B Validate failures — those route to Phase 5 Iterate.
- Anything matching deployment_policy.py heuristics — autonomy_gate delegates to deployment_policy automatically; the verdict still flows through `auto | confirm | block`, but the source-of-truth is deployment_policy for those items.

The auto-resolve queue is rebuilt from scratch per Phase 4 invocation. Items not drained on a given pass don't carry forward unless explicitly re-surfaced by Sub-steps A/D on the next pass.

### Sub-step G: Report (only on final Review pass)

Runs only when all prior sub-steps pass OR when iteration cap is hit. Writes final artifacts and closes the build.

**Tool-state attribution.** Before the report names any `.build-loop/`, `.rally/`, or git-hook path, run `python3 ${CLAUDE_PLUGIN_ROOT}/scripts/tool_state_paths.py report --workdir "$PWD"` and use its attribution — these paths are commonly created by build-loop's own SessionStart hooks seconds before the run starts. Never call a path "pre-existing" unless the report says so.

**No-critical/high exit gate (QM v0.13.0 Piece 3, BLOCKING).** Before this final pass may report `pass`, collect every reviewer findings JSON produced this run (independent-auditor + security-reviewer) and run `python3 ${CLAUDE_PLUGIN_ROOT}/scripts/review_finding_gate.py --findings-json <each.json> --json`. It normalizes legacy (`major→high`, `minor→medium`, `info→low`; security `CRITICAL|HIGH|MEDIUM|LOW` case-insensitively; ambiguous→`high`) and returns `{pass, blocking_count, ...}`, exit 1 when any `critical`/`high` finding is open (not `closed` + `closure_proof`). **Exit 1 → the final pass is blocked; route the blocking findings to Phase 5 Iterate** (the fixed 5-iteration cap cannot finalize with an open critical/high). Exit 0 → proceed. Medium/low never block here — they route through the ux-queue/followup with explicit disposition; they are never silently skipped.

**Judgment-dispatch gate (BLOCKING on stakes-gated runs).** The advisor/auditor ladders RECORD which rung fired but nothing ENFORCED it, so an inline run (skill-as-methodology, no orchestrator dispatch) silently sat at the inline-Opus floor and the Frontier judgment never happened (observed: agent-rally-point v0.1.2 ran 16 commits with 0 Fable dispatches until the user asked why). Before this final pass may report `pass`, run `python3 ${CLAUDE_PLUGIN_ROOT}/scripts/judgment_gate.py --workdir "$PWD" --run-id <this run> --agent-tool-available <true|false> --json`. Pass `--run-id` so stakes/statuses/ledger are scoped to THIS run only (never a stale top-level trigger or a prior run's ledger row — the gate reads stakes from the run record); omit it to default to the latest `runs[]` entry. Pass `--agent-tool-available false` only for a nested orchestrator / no-Agent-tool context. Stakes-conditional (mirrors the ladders): no stakes trigger → `pass`; stakes fired + `auditor_status`/`advisor_status` shows a real Frontier/peer dispatch → `pass`; stakes fired + the inline floor (`fallback:inline-opus` / `not-run:parent-must-dispatch` / unrecorded) with the Agent tool reachable → **exit 1, `fail`**. **Exit 1 → the run is NOT review-complete: dispatch the independent-auditor (and, for a stakes-gated Phase 2, the advisor) to Frontier, then re-run.** Also fails on an `agent-ledger.jsonl` `verify`/`author` action recorded at a non-frontier tier. This closes the inline-substitution hole — the same class as the inline self-audit masquerading as the independent auditor.

**Effort score.** Run `python3 ${CLAUDE_PLUGIN_ROOT}/scripts/effort_plan.py close --workdir "$PWD" --run-id <this-run-id>` and put its one line (actual minutes, gut ratio, lookup ratio) in the report. It records the Phase 2 estimate and elapsed wall-clock result for this run; `nothing to close` is fine.

Final report sections, in this order:

- `## Done` — every verified pass + every Auto-Resolve `auto` item, with one-line evidence each. **Lead outcome-first** (`output-style.md` §"Outcome framing"): the report's headline and substance lead with what the user can now do / what stops failing / what no longer needs a manual step, not the feature or mechanism that delivers it; mechanism, file paths, and design detail stay in the progressive-disclosure detail below the lead.
- `## Held` — items Auto-Resolve verdicted as `confirm`, with the `reason` field from `autonomy_gate.py` quoted verbatim. The user may run any held command manually if they want to. Build-loop does NOT prompt or auto-execute these.
- `## Blocked` — items Auto-Resolve verdicted as `block`, same shape as Held.
- `## Findings disposition` — MANDATORY every run (constitution `C-FINDINGS`). Table `| Finding | Source | State | Record |`, one row per finding surfaced from any source (Review A/B/D graders, lint, type-check, scanners, failing or skipped tests, deprecations, contract drift). `State` is exactly one of `fixed` / `waived` / `escalated`; `Record` is the commit sha, a `.build-loop/waivers/<ID>.md` (or decision) path, or a backlog / Operations Center id. Zero findings → header plus `_(no findings surfaced this run)_`; never omit the section, because omission and "nothing found" must not look alike. "Pre-existing" is provenance, not a state — an unchanged-by-this-commit warning still needs one of the three. Waivers are checked and written with `python3 scripts/waivers.py check|new`, always carry an expiry, and default to re-surfacing when their covered file next changes. Scope bounds what a run FIXES, never what it RECORDS: an out-of-scope finding takes the `escalated` row, never omission.
- `## Status markers` — ✅ Known / ⚠️ Untested / ❓ Unfixed (existing convention; keep this section).

Research citation gate: before emitting, read
`.build-loop/state.json.researchGate`. When `blocks_final_claims: true`, every
current/external/API/package claim in the report must cite the research packet
or explicitly say the evidence was unavailable and the claim is unverified. If
`packet_path` is non-null, add a compact `research_packet:` evidence item to
`## Done` or `## Status markers`.

Reference-capture report field (mirrors the researchGate citation contract):
every run reports one `references captured:` line in `## Done` or `## Status
markers` — `references captured: N (<files>)` when one or more external fetches
informed a decision and were captured via the canonical writer, `none — no
external fetch informed a decision` when no web/doc fetch fed a decision, or
`skipped: <rationale>` when a fetch informed a decision but capture was
intentionally not run. This makes the default-on capture trigger
(`references/research-trigger-policy.md` §"Reference Capture") accountable in the
run report instead of advisory-only.

Before emitting the final report, write the draft to a temp file and run BOTH linters (orthogonal — structural vs style):

```bash
python3 scripts/build_report_lint.py <draft.md> --json    # structural: parallel_batch, merge_plan, evidence triplets
python3 scripts/report_lint.py       <draft.md> --json    # style: headline shape, validation line, jargon, contrastive pivot, percentage-denominator, length
```

Structural lint (`build_report_lint.py`):

- Exit 0 → emit the report.
- Exit 1 → revise the report before emitting it. The linter blocks vague verified/known claims, missing `parallel_batch` / `parallel_skipped_reason`, and missing `merge_plan` fields.
- Exit 2 → lint outage. Record `[warn] build-report-lint skipped (<reason>)` in `## Done` and continue.

Style lint (`report_lint.py`) — WARN with self-heal, never a hard halt. The user has asked for enforced concise, no-jargon user-facing output (`skills/build-loop/references/output-style.md` is the contract):

- `summary.total == 0` → emit the report.
- `summary.total > 0` → auto-revise the draft ONCE to clear the findings (translate jargon to plain language per the contract's blocklist, rewrite a missing headline as a one-sentence statement of what changed, add a validation line naming the exact command/method that verified the work, remove contrastive-pivot constructions, for a percentage-denominator finding verify which population the percentage came from and name it in the sentence — do NOT change the number itself unless the mismatch is real), then re-run the lint. If a second pass still has findings, emit the report with a `[warn] report-lint findings remain after one revise pass` line in `## Done` and continue. Never block on style.
- Outcome framing AND precision-and-brevity are part of this same self-heal pass (the lint does NOT grade either — both are judgment, not pattern): if the headline or first substance line leads with the feature/mechanism rather than the user outcome, rewrite it outcome-first per `output-style.md` §"Outcome framing"; and apply `output-style.md` §"Precision and Brevity — sentence architecture" (actor+strong-verb+outcome spine, concrete nouns/verbs, data over adjectives/adverbs, direct cause→effect with `because`/`suggesting`, no invented numbers) to the prose while rewriting. No extra pass and no new lint — fold both into the one revise pass above; a fuzzy "shorter words / causal pattern" check would over-block and is deliberately not added.
- Script error / file not found → record `[warn] report-lint skipped (<reason>)` in `## Done` and continue.

The two lints are orthogonal: structural rules live in `build_report_lint.py`, style/jargon rules live in `report_lint.py`. Neither replaces the other. The lints target ONLY the final user-facing report markdown; internal envelopes between agents stay structured/jargon-ok.

Evidence contract: each verified/known claim carries its evidence in the compact form `✅ <claim> [<method> → <artifact>]` (e.g. `✅ auth works [pytest → ci.log]`); `@<observer>` only when the observer isn't this run's orchestrator. One line per claim — no restated context or process narration. Multi-chunk or parallel reports must include `merge_plan:` with `clean_against`, `conflicts_with`, and `suggested_order`.

**Forbidden in the report**:
- Recommendation-list headers (e.g. headers that invite operator selection of which items to execute)
- "Next Action" sentences that read like questions
- Any bullet phrased as `Want me to X?` or `Should I Y?`
- Any list that presents items as choices for the operator to pick from

If a category is empty (no Held items, no Blocked items), omit the section entirely — no header, no `_(none)_` placeholder. A reader infers "none" from absence.

Write scorecard to `.build-loop/evals/YYYY-MM-DD-<topic>-scorecard.md`.

**Groundwork implementation-map return (blocking when Phase 1 accepted a
request).** Write `.build-loop/groundwork-evidence.json` with exactly
`mappings`, `evidence`, and `deviations`. Map only request target IDs. Every
`implemented`/`verified` mapping names both existing repository-relative files
and real commits; every `verified` mapping references passing test/runtime evidence;
every passed evidence row names an existing repository-relative `artifactPath`
under `.build-loop/evidence/` whose bytes the adapter hashes. A passed row is
not trusted merely because the draft says `outcome: passed`: include one
`--verified-evidence-id` per evidence ID whose command Review-B actually ran
successfully. Then run:

```bash
request="${GROUNDWORK_BUILD_REQUEST:-$PWD/.designdoc/build-request.json}"
spec="${GROUNDWORK_SPEC:-$(dirname "$request")/spec.json}"
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/groundwork_exchange.py" emit-map \
  --request "$request" --spec "$spec" \
  --evidence "$PWD/.build-loop/groundwork-evidence.json" \
  --workdir "$PWD" --output "$(dirname "$request")/implementation-map.json" \
  --producer-version auto --created-at "$(date -u +%Y-%m-%dT%H:%M:%SZ)" \
  --verified-evidence-id "<id-from-Review-B>"
```

Any non-zero adapter exit routes to Iterate; contract and operational failures
return structured JSON with exit 2. Review-G cannot pass with stale bindings, unsafe
paths, missing commits/artifacts, unsupported targets, or a `verified` status
without passing evidence. Repeat `--verified-evidence-id` for each passed
receipt; never grant it to an unexecuted, stale, or user-supplied assertion.
Report the output digest and path. Build Loop never
writes Groundwork convergence or mutates `spec.json`; Groundwork independently
validates the map and calculates `groundwork.convergence/v1`.

**Debugger store + retrieval check**: for each resolved Review-B/Iterate failure, invoke `build-loop:debugging-memory` `{op:"store"}` with `{symptom, root_cause, fix, verification, tags, files_changed}`. Then search the symptom again and confirm the stored incident is discoverable from the same `.claude/memory/` root.

**Orphan scan**: invoke `Skill("build-loop:architecture-dead")` — runs `navgator dead`, diffs against the Phase 1 Assess baseline, surfaces ONLY new orphans introduced this build. No-ops cleanly when `.navgator/architecture/index.json` is absent.

**Branch-head drift check** (when this run merges other branches, before any integration build, live smoke, or deploy): a stale merge — an integration branch built against a history-branch head that has since moved — passes every other gate silently. At merge time, record the merged branch(es)' heads with `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/branch_head_drift.py" record --workdir "$PWD" --branch <name> --json`; immediately before integration build/smoke/deploy, run `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/branch_head_drift.py" check --workdir "$PWD" --json`. Exit 0 means every recorded head still matches; exit 1 means re-merge first — the drifted branch(es) are named in the output.

**Deployment policy gate** (before any push/deploy): run:

```bash
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/deployment_policy.py" \
  --workdir "$PWD" \
  --command "$CANDIDATE_DEPLOY_COMMAND"
```

Follow the returned `action`: `auto` may proceed after Review passes; `confirm` requires an explicit user confirmation in chat before running the command; `block` must not run and should be reported as a configured repo policy. Defaults favor speed for preview/TestFlight and safety for production/unknown.

**Auto-version-bump (LAST step before push/merge for plugin-bearing repos)**: when `plugin.json` (or `.claude-plugin/plugin.json`) exists at repo root AND `git diff --name-only origin/main..HEAD` includes any path outside `docs/`, `tests/`, `*.md`: bump the patch segment of `plugin.json:version`; mirror the new version into every locally-known `.claude-plugin/marketplace.json` (search sibling checkouts under your dev root, if any, and `~/.claude/plugins/marketplaces/`) entry referencing this plugin — no sibling dev root or no matching entries is `(none found)`, not an error; commit `chore(version): bump <plugin-name> to <new-version>`. No minor/major bumps; no bumps for docs-only diffs.

**Post-deploy verification gate (after a deploy actually ran)**: once a deploy executed — i.e. the deployment policy gate returned `auto` and the deploy/push command ran, or the pushed branch auto-deploys via Vercel — invoke `python3 ${CLAUDE_PLUGIN_ROOT}/scripts/verify_deploy.py --workdir "$PWD" --changed-route <route> [--changed-route <route> ...] --json`. The script detects a Vercel link (`.vercel/project.json` or `vercel.json`), resolves the latest production deployment, polls `vercel inspect` to a terminal state, then probes the prod root + each changed route. `pass` proceeds; `fail` routes to Iterate using the envelope's `findings` as the rubric; `skipped` (no Vercel link, CLI missing, not authed, or other transient infra) records `deploy_verify: skipped (<reason>)` in Review-F and proceeds. An auth-gated `401`/`403` on a protected route is **healthy** (function deployed and running) — only a `5xx`/build-error is a real failure. Never block the build on infra. See `agents/build-orchestrator.md` §"Review: Post-deploy verification gate" for the routing rules and `fallbacks.md#web-deploy-verify` for the inline degraded procedure.

**Append a run entry to `.build-loop/state.json.runs[]`** for Learn (Phase 6) to scan. The orchestrator agent owns the invocation — see `agents/build-orchestrator.md` §G for the canonical call (including `--judge-decisions-json` and `--budget-summary-json`). Schema and flags are owned by `scripts/write_run_entry/__main__.py --help`; do not hand-write JSON.

### Automatic retrospective cadence

The completed build record is the automatic trigger. `write_run_entry` records
`review_scope: build` and checks `retrospective.cadence` after releasing the state
lock. Default: one retrospective after **three unique completed builds** (`pass`
or `fail`); partial and chunk records do not count. Set
`{"retrospective": {"every_builds": 3}}` in `.build-loop/config.json` to change the
threshold (integer 1–100). Historical records without explicit build scope are
not guessed into a batch.

An explicit self-review (`self_review` without `--dry-run`) flushes pending
builds even below the threshold. For another explicit review entrypoint use
`python3 scripts/retrospective/__main__.py --workdir "$PWD" --automatic --trigger review --json`.
Ordinary per-build Review-G keeps the build threshold; it does not force a review
flush. Do not add a separate per-build synthesizer dispatch on this path.

One repository lock coalesces concurrent requests. A busy attempt returns
`deferred`; pending builds stay in the run ledger and are checked at the next
build/review event. Synthesis or publication failures return `degraded` and do
not advance coverage. Repeated upserts with unchanged evidence do not count
again; changed findings/outcomes remain eligible for a later batch or review.

The existing synthesizer writes one batch plus its summary, identifies every
covered build, and attempts the existing durable promotion. `durable_status`
and `durable_path` distinguish captured, queued and unavailable memory copies.
Automatic batches use recorded findings/lessons only and explicitly mark
transcripts and live traces unexamined. Existing rich manual and SessionEnd
transcript capture remain available; they have broader evidence than this
record-only batch. Phase 6 Learn and its promotion policy remain unchanged.
No new timer, model/API call, approval gate or blocking run-close step is added.

**Run-close assertion (MANDATORY every Phase 4G — run record and Learn receipt are verified, not assumed).** After `write_run_entry` and Phase 6 complete, assert both mutations landed:

```bash
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/run_close_lint.py" \
  --workdir "$PWD" --run-id "<run_id>" --require-orchestrator --require-learn --json
```

Exit 0 (`status: recorded`) → proceed. Exit 1 means the report waits: `missing`/`floor_only`/`no_state` describe run-record failures; `learn_missing` means the runner, receipt, state summary, or agent attestations are incomplete. Run the returned remediation, then re-run the lint.

Why this exists as a separate read rather than another clause inside the writer: the `runs[]` write already carried a "MUST fire on every Phase 4G regardless of dispatch path" rule and a `--scope build` review-completeness gate, and both are inside the write path, so both stay silent on **non-invocation** — the one failure mode observed on 2026-07-16, when six sequential dispatched orchestrators each returned a quality report and wrote no run record, retrospective, milestone, or feedback entry, starving Phase 6 Learn of a six-run day. A gate inside the script cannot fire when nobody runs the script, so the assertion reads durable state instead. The matching half is the dispatching parent's check at the completion boundary (`references/verify-dispatch.md` §6) — Review-G catches a write that failed, the parent catches an orchestrator that never reached Review-G. Contract locked by `scripts/test_run_close_lint.py`; lesson: `build-loop-memory/lessons/2026-07-17-lesson-dispatched-orchestrator-writes-no-run-records.md`.
