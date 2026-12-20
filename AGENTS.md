# Build Loop

Read [the canonical North Star](NORTH_STAR.md) and [preferred process](docs/PREFERRED-PROCESS.md). The owner-approved wording takes precedence over older project summaries. Record even incremental changes in [the version history](docs/NORTH-STAR-HISTORY.md) with explicit owner approval.

Follow [execution efficiency](docs/EXECUTION-EFFICIENCY.md). Batch independent checks, preserve failures and wait for completion. Use the working directory and relative paths without a shared export prefix.

Before building any new capability, run `python3 scripts/reuse_plan.py "<goal>" --repo <target>` from the plugin root. Read candidate implementations and consumers, including adjacent packages, before deciding. Follow the Reuse assessment contract in `skills/build-loop/references/phase-2-plan.md` even for direct work. Run the plan verifier with `--require-reuse` for new code. Keep the shared runtime independent of optional modules and test removal.

Select the smallest sufficient workflow using [workflow selection](skills/build-loop/references/workflow-selection.md): direct work for bounded operations, fixed chains for known dependent steps, and adaptive orchestration when uncertainty or risk requires it. File count alone does not select the full loop. This rule applies to Build Loop itself and consuming repositories. Required acceptance checks, independent review, isolation, and authority gates apply on every path. Judge workflow improvements by demonstrated user value against the same model using native tools; completion, extra checks, or lower cost alone do not prove better results.

**After any issue, reassess before retrying.** Return to Assess and follow the
[canonical search-and-batch rule](skills/build-loop/SKILL.md#question-led-inspections-and-investigations)
before rerunning the failed build or operation.

**Adaptive orchestration:** Assess → Plan → Execute → Review → Iterate, with mandatory Phase 6 Learn. Direct work and fixed chains follow the selector and stop at the requested outcome.

When a build or benchmark produces evidence worth keeping, follow [build output retention](references/build-output-retention.md) before checkout closeout. This procedure works from any host with local shell access.

## UI container rule for every host

When a task changes rendered text, typography, or layout, inspect the actual
parent container before editing. Name its usable size after insets and nearby
controls, the smallest relevant width/large-text state, and the intended
wrapping or truncation behavior. Render that constrained state with realistic
long content and inspect pixels or AX bounds before claiming fit. Build Loop's
`## UI Container Contract`, `plan_verify.py --ui-target`, and chunk-close
`layout_probe` gate encode this rule so it survives agent/model changes.

## Credentials: designated Secrets Vault only

Never probe Apple Keychain for stored credentials. Do not initiate Keychain reads,
writes, migration, unlocks, resets, or authentication retries. Use the designated
Secrets Vault through metadata-only listing or server-side injection, or an
already authorized service connection. Never print decrypted values, inspect the
vault session file, or replace secure storage with plaintext secrets. If the
approved route is unavailable, leave the dependent feature unavailable and
continue independent work. General continuation, broker approval, or a retry flag
does not authorize Keychain access. Automated tests use injected stores and fake
runners. See [credential policy](references/credential-policy.md).

On model capacity or rate-limit failures, continue on Astra, then Luna if Astra
is unavailable. Record the actual model/vendor and preserve task authority and
review scope; a same-vendor fallback is not a cross-vendor review.

## Autonomy gate — the three things that confirm (governing rule, highest priority)

Once a plan is accepted, the loop does not stop to ask. Exactly three kinds of action require human confirmation; everything else auto-executes:

1. **Push or publish to a remote** — every `git push` (owner rule 2026-11-19), plus production deploys, `npm publish`, `gh release`, `gh pr merge`, `gh api` writes and production DB migrations. A repo waives the push rule only when the owner says so, recorded as `autonomy.autoPush: true` in `.build-loop/config.json`; production deploys still confirm. Preview, TestFlight and staging deploys are auto.
2. **Destructive delete** — archive is auto (reversible); an irreversible purge confirms: `rm -rf <path>`, `DROP`/`TRUNCATE`, remote-branch delete, `gh repo delete`. Prefer archiving over deleting. Build artifacts (node_modules, dist, caches) are regenerable and delete freely.
3. **Major user-impacting decision** — a product/platform-direction choice the plan marks `user_impact: major`, and deferring an acceptance criterion whose probe still fails. Surface material reversible assumptions in the readback. Follow [pending feedback](references/keep-going-policy.md#pending-feedback).

`scripts/autonomy_gate.py` (`DEFAULT_CONFIRM_FOR`, `DEFAULT_BLOCK_FOR`) is the executable list; when it and this section disagree, fix whichever is wrong in the same change.

Action classification: SAFE → execute on main; RISKY → isolate to branch + log + continue main; DECISION → record reversible previews, hold consequential effects and continue independent work; PRODUCTION → confirm (gate 1). Catastrophic-never commands (`rm -rf /`, `rm -rf ~`, force-push to `main` or `master`) are auto-refused, checked before deployment routing — the loop logs and continues, does not ask.

There is NO gate for code size or complexity. Genuine inability to proceed (missing credential, external blocker) is logged, worked around with available tasks, and reported in the readback — not a stop-and-ask. Oversight is the end-of-run readback, not a mid-run halt.

## Owner instructions update their documents

When the owner gives a new standing instruction or changes a policy, the same turn updates every place that states the old rule: this file, `CLAUDE.md`, `references/`, agent and skill files, the code and tests that enforce it, and the owner's memory. Find stale copies by searching for the old wording before calling the change done. A rule that lives only in the conversation is lost at the next session.

## Confirmed issues auto-repair

A confirmed issue within the user's authorized goal proceeds automatically through root-cause repair, regression verification, and local integration, including findings from scans and diagnostics at any severity. Do not stop at diagnosis or ask whether to fix it. Verify hypotheses first; honor explicit read-only/stop instructions and the existing autonomy gates. Record real external blockers and continue independent work. Full rule: `skills/build-loop/SKILL.md` §"Confirmed issues auto-repair".

## Privileged commands — always go through the broker

**Never run a command that asks macOS for an administrator password directly.** Route it through the broker so the request is named before the dialog appears, shares one authorization with any identical read-only request already in flight, and lands in a durable record:

```bash
python3 <build-loop>/scripts/privileged_broker.py classify --command "<your command>" --json   # is anything privileged?
python3 <build-loop>/scripts/privileged_broker.py request \
  --purpose "<one plain sentence: why this is needed>" \
  --task-id "$RUN_ID" --repo "$PWD" --initiating-app codex \
  --argv <executable> <args...>
```

`--purpose` is mandatory; a request without one is refused. That sentence is what the user reads next to the password dialog, which today names only the binary.

Exit codes: `0` completed · `1` denied/cancelled/timeout/failed · `2` refused by the broker.

**On a `1`, do not retry.** A denial, cancellation, or timeout is cached and replayed, so an immediate retry cannot produce a different answer — it can only produce another dialog. This is the exact 2026-08-20 failure: one Codex turn ran `sfltool dumpbtm` twice, 14 seconds apart, because a refused read returned empty output that was indistinguishable from "no matches". Report the denial and continue with the rest of the work.

Claude Code enforces this through a PreToolUse hook. Codex and other hosts follow it as protocol. Full contract, registry format, and risk-class behaviour when the coordinator is unavailable: `skills/build-loop/references/privileged-request-broker.md`.

## Owner instruction: no Keychain automation

As of 2026-10-21, do not initiate Apple Keychain reads, writes, migration,
unlocks, resets, credential probes, or authentication prompts for Build Loop,
Ambient, or other Mac-app work unless Tyrone explicitly requests Keychain use
again. Preserve credentials and data; never substitute plaintext secret storage.
Use already authorized service connections or leave the feature unavailable.
General instructions to continue or fix connections do not renew authorization.
Use ad-hoc local signing when suitable; stored signing keys require explicit
authorization.

Git transport is judged per remote, not banned (owner ruling 2026-10-23). `git
fetch`, `pull` and `push` over HTTPS are allowed when the remote's effective
credential helper is not `osxkeychain` or `store`. On this Mac, `gh auth
setup-git` resets the system `osxkeychain` helper for `https://github.com` and
uses `gh auth git-credential`, so GitHub fetch/push is an authorized service
connection. Git builds one helper list per URL in config order, and an empty
value clears the helpers before it; `scripts/credential_policy.py` applies that
rule. Still refused: `security …`, `git-credential-osxkeychain`, and any remote
whose effective helper is `osxkeychain` or `store`. A hook refusal of one git
command is not a ban on git networking: read the refusal, then fix the
config or the policy.
2026-10-25: clone from https://github.com added to the gh helper approval.
The gh helper reads gh's Keychain token, so the ruling covers exactly `git
fetch`, `pull`, `push` and `clone` with `https://github.com`; `ls-remote`,
`remote update`, aliases and other hosts need `-c credential.helper=`. ssh is
refused when it may search the Keychain (`UseKeychain yes` in any ssh config
it reads, `-o UseKeychain=yes`, `ssh-add --apple-use-keychain`); pass
`-o UseKeychain=no`.
Owner updates (2026-11-08 and 2026-11-11) supersede the old blanket CLI ban:
Claude may use its configured login. Normal `gh api`, `release`, `run`, `workflow`,
`search`, `label`, `status`, `browse`, `repo view/list`, `pr view/list/diff/checks`
and `issue view/list` may use the
existing configured login, including incidental Keychain access. This does not
authorize token extraction, credential changes (`gh auth`), extensions, unknown
aliases, plaintext storage, or direct Keychain operations. Git-launching gh commands
remain refused; use the inspected Git transport route. Stop on a new login
or unlock request; retry only after relevant state or explicit authorization changes.
The policy fails closed where it cannot see what runs: a program name built
by shell expansion (`$'security'`, `sec${X}urity`, globs), `unset HOME` or
`source` before a git network command, and shell bodies (`git submodule
foreach`, `rebase --exec`, `core.pager`, `PAGER=`, `timeout`/`xargs`/`find
-exec`) are inspected or refused. Every refusal names its trigger and the
safe alternative. A literal `cd` and same-command `NAME=/path` assignments are
followed; a directory it still cannot resolve is judged by the inherited user
and system config (2026-11-19).

## System-access prompts — one request per access need

Before a command, script, build or app launch can request Keychain/admin/privacy access, read `skills/build-loop/references/system-access-once.md` and check the shared request ledger. Existing unresolved requests suppress further commands AND repeated user questions. Do not change purpose, executable, worktree or run ID to evade the hold. An unexpected prompt must be recorded with `--record-blocked`; stop only verified owned requesters. Do not execute ad hoc Swift/Python reads against production Keychain items. Tests use injected stores or isolated fixture identities. A user's statement that they unlocked or signed in permits a metadata/status check; it is not permission to replay an unresolved password request. Ask once with the purpose and requester, then retain a note and wait for an explicit retry instruction. The wrapper enforces only invocations routed through it; no claim of machine-wide dialog interception is permitted.

## Session-start preflight

Run this once at the start of every session, **before any other action**, to learn the coordination state of this repo (active peers, pending ACKs addressed to you, north-star paths, memory locations, guardrails) and to write a presence record so other tools can see you. Rally is coordination metadata, not verification evidence: use it to discover peers, claims, handoffs, and soft file conflicts; confirm code/package/release truth from the repo, tests, manifests, registries, or GitHub directly.

```bash
# Rally takes an exclusive lock on .rally/direct.owner.lock for EVERY command,
# including the read-only ones. Under a read-only sandbox (`codex exec --sandbox
# read-only`, a hardened CI runner) that open fails EPERM and all three commands
# below emit a JSON error. Coordination is optional, so check first and skip
# cleanly rather than opening a session with three failures in the log.
_rally_writable() {
  local root="$PWD" d="$PWD/.rally"
  if [ -d "$d" ]; then [ -w "$d" ] || return 1
  else [ -w "$root" ] || return 1; mkdir -p "$d" 2>/dev/null || return 1
  fi
  ( : > "$d/.writetest.$$" ) 2>/dev/null || return 1   # mode bits lie under seatbelt; prove it
  rm -f "$d/.writetest.$$" 2>/dev/null
}

if _rally_writable; then
  BASE_TOOL="${BUILD_LOOP_RALLY_TOOL:-codex}"  # set to this host family
  RALLY_SESSION_ID="$(python3 scripts/rally_point/actor_identity.py --tool "$BASE_TOOL" --field session-id)"
  export RALLY_SESSION_ID
  RALLY_TOOL="$(python3 scripts/rally_point/actor_identity.py --tool "$BASE_TOOL" --session-id "$RALLY_SESSION_ID")"
  rally enter --tool "$RALLY_TOOL" --session-id "$RALLY_SESSION_ID" --json
  rally next --tool "$RALLY_TOOL" --json
  rally room --tool "$RALLY_TOOL" --json
else
  echo "[build-loop] rally preflight skipped: .rally is not writable (read-only sandbox)." >&2
  echo "[build-loop] You have NO peer/claim visibility this session. Treat every file as possibly claimed by a peer, and do not assume you are alone." >&2
fi
```

The command surface is **host-neutral**. Set `BASE_TOOL` to the host family (`codex`, `cursor`, `gemini`, `claude_code`, or `other`); `RALLY_TOOL` is the session-qualified native actor. Never use the bare family as a native Rally actor because two same-host sessions would collapse into one squad, claim owner, and reader cursor. Build Loop's local fallback deliberately keeps the base tool plus its separate session id. If `rally --help` on the local machine disagrees with an older instruction, follow the live CLI help and record the docs drift.

When you know your intent or files at session start, include them so peers can see the work immediately:

```bash
rally enter --tool "$RALLY_TOOL" --session-id "$RALLY_SESSION_ID" --path "<file-or-dir>" --json
rally say claim --tool "$RALLY_TOOL" --subject "<what you are doing>" --path "<file-or-dir>" --json
```

When you finish or hand off, close the loop:

```bash
python3 scripts/agent_rally.py stop --workdir "$PWD" \
  --tool "$BASE_TOOL" --session-id "$RALLY_SESSION_ID" --json
```

`agent_rally.py stop` removes live presence for the exact session actor and releases only that session's active claims. Peers read active work from Rally room state; those records are peer-authored coordination records, never proof that code, tests, releases, or remote refs are correct.

**Fallback:** if `rally` is not on PATH, proceed without preflight — do **not** crash, do **not** block on it. The Phase 1 Rally Point presence write below covers the minimum coordination contract.

**Codex presence:** Build Loop ships no automatic Codex hooks (see Codex wiring below), so a Codex session announces itself only when it runs the manual preflight above and releases its seat only through `agent_rally.py stop`. Once recorded, its presence and claims decay by the same rules as Claude's (`scripts/rally_point/heartbeat_parity_vectors.json`).

## Skill index — how to find the right skill

`docs/SKILL-INDEX.md` is the routing table for every skill in this repo: one row per skill giving its id, when to use it, how an agent reaches it, and whether it is user-facing. Read that file when you need to decide which skill owns a request. It is plain markdown with no host-specific syntax, so Codex, Claude Code, Cursor, and any other agent get the same answer from the same file.

The index is **generated** from `skills/**/SKILL.md` frontmatter, never hand-maintained — a hand-kept list would be a second source of truth and would drift from the skills it describes. Authoring a skill is therefore enough to get it indexed; regenerate and the row appears.

```bash
python3 scripts/skill_index.py --workdir . --apply   # regenerate after adding or editing a skill
python3 scripts/skill_index.py --workdir . --check   # exit 1 when the index is stale
```

`--check` is the drift guard: run it before declaring any skill work done, and treat a non-zero exit as "run `--apply`", not as a reason to edit the index. To change a row, edit that skill's `SKILL.md` description. The script scans any plugin root via `--workdir`, so sibling plugins reuse it with no new code.

## Output style

Concise output — say only what the user needs to decide or act; cut narration, restated context, filler; no jargon.

Lead each point with the finding. Progressive disclosure: headline first, files/detail below. Number points as standalone **bold-number** paragraphs with a blank line between (plain `1.` list syntax renders compressed). Never use the contrastive-pivot construction ("not X — it's Y", "isn't X, it's Y", "not just X but Y"); state the point directly. Style only, never a gate.

Direct language — clear verb, clear outcome (the leverage stack): fix clarity top-down — message logic (lead with the answer to the question actually asked; `suggesting` when evidence implies a cause, `because` only when proven), then sentence emphasis (match the opening to the job: actor / outcome / cause / metric / contrast-first; default spine `[Actor] [strong verb] [specific outcome] because [specific cause]`), then word spine (strong verb over weak-verb-plus-filler `was responsible for`→`caused`; data over adverbs `significantly increased`→`increased 42%`; concrete nouns over vague). Enforced by `report_lint.py` (weak-verb / filler-opener / hedge); full tables in `skills/build-loop/references/output-style.md`. Block-level shape for findings and status — the cold-read test (actor / specific object / modality) — is `skills/build-loop/references/status-output-format.md`.

## Phases

| # | Phase | Purpose | Output |
|---|-------|---------|--------|
| 1 | **Assess** | Understand state (project type, architecture, tools, prior state) AND define goal + 3-5 scoring criteria with pass/fail conditions | State summary + `.build-loop/goal.md` |
| 2 | **Plan** | Break work into tasks with dependency order, identify parallel-safe groups | Plan with dependency graph |
| 3 | **Execute** | Build it — dispatch parallel work for independent file groups | Working implementation |
| 4 | **Review** | Critic → Validate → Optimize (opt-in) → Fact-Check → Simplify → Auto-Resolve → Report — seven ordered sub-steps, single exit point | Scorecard + evidence; routes to Iterate on failure |
| 5 | **Iterate** | Fix Review failures, loop back to Review (max 5x) | Updated scorecard |
| 6 | **Learn** (mandatory) | Always runs after Review-G; emits a `## Learn` outcome line (accruing / deferred / full). Detects recurring patterns across runs (incl. retro enforce-candidates as a second signal source), auto-drafts experimental skills/agents with A/B tracking; promotion to `active/` still requires an explicit promote request through `/build-loop:run` | Experimental artifacts + synthesis |

## Run Modes

These run parameters apply on any host — pass them on the invocation (`--flag`) or honor the equivalent intent when the user states it in prose. Default is autonomous, 2h budget.

| Mode / flag | Effect |
|---|---|
| default | Complete the accepted task and required fixes autonomously. No-regrets continuation is on unless explicitly disabled. 2h wall-clock budget. |
| `--no-regrets on\|off` | Explicitly override default queue continuation; announce the mode and budget. Reuses the existing session preference. |
| `--long` (or goal keywords `overnight`, `long-running`, `large-scale`, `multi-day`) | Same loop, 8h budget. |
| `--budget 30m \| 4h \| 30s` | Custom wall-clock budget; overrides `--long`. `budget_check.py` routes `continue \| checkin \| finalize_and_stop` at each iterate entry, commit, and phase boundary. |
| `--autonomous=false` | Classic single pass — run Phases 1–6 once; queue items become `followup/` instead of being drained. |
| `--resume <run-id \| latest>` | Re-enter a crashed/killed build mid-flight. Reuses the original `deadline_at` (a 2h budget that died at 1h59m does NOT get a fresh 2h — `resume_resolver.py` owns this). Reads existing `intent.md`/`plan.md`; jumps to remaining chunks. On a normal dispatch, the host LLM reviews stale-run evidence and resumes aligned work or preserves it and starts fresh without asking the user to interpret an internal run id. |

**Iteration caps:** classic = 5 per build; autonomous = 25 per build. For one unresolved item, the third identical verdict requires an independent audit before another attempt; the fifth quarantines the item with evidence. A resolved issue resets the counter. Stop conditions: cap reached, budget exhausted, a drained item classifying `confirm`/`block`, 5 consecutive same-criterion failures, or an item whose intent anchor no longer resolves.

**Per-commit mode** (self-recursive builds — when the working dir IS the runtime, e.g. editing build-loop itself): plan once, then run one orchestrator pass per commit so each commit reviews and lands cleanly before the next starts. Auto-on for self-recursive; force with `--per-commit` / `--no-per-commit`.

**Budget-aware behavior is host-neutral** — without programmatic budget tracking, treat the budget as a soft wall-clock target: check in at ~50%, finalize before the deadline rather than starting new chunks.

## Codex Execution Adapter

The phase logic in this file is host-neutral, but several primitives it names are Claude-Code-specific. When running under Codex (or any non-Claude host), map each primitive to its Codex equivalent. This closes the functional-parity gap — the workflow runs the same; only the dispatch mechanics differ.

| Claude primitive | Codex equivalent | How |
|---|---|---|
| `Agent(subagent_type="<name>", …)` | Native `spawn_agent`, Codex worker, peer process, inline read, or unavailable-fallback | **Preferred:** spawn a Codex worker per `references/codex-subagents.md` (role mapping + permission gate) using `templates/codex-worker-prompt.md` as the prompt skeleton — only under explicit `--parallel` / delegation authorization. **No authorization:** keep the work in the lead session (inline), still writing the same MECE plan + ownership packet. **Cross-vendor verifier:** a reachable peer host via `codex exec <prompt>` or a rally-channel handoff. **None reachable:** record the role as not-run and have the dispatching parent owe it (see the verifier matrix below). **Isolation caveat (verified 2026-08-22, codex-cli 0.149.0):** native `spawn_agent` SHARES the working directory and has no worktree flag, so it does not satisfy the concurrent-dispatch isolation rule on its own — provision explicitly with `git worktree add <path> -b <branch>` then `codex -C <path>`. |
| `Skill("<name>")` | Inline-read the skill | Read that skill's `SKILL.md` and follow it inline. Codex auto-discovers root `skills/*/SKILL.md`; for nested build-loop skills, read the file at its path. There is no Codex "invoke skill" call — the SKILL.md body is the instruction set. |
| `AskUserQuestion` | `request_user_input` (Plan mode), else surface to user | Codex DOES have a structured-choice tool, `request_user_input`, available in Plan mode (verified 2026-08-22, codex-cli 0.149.0 — this row previously claimed it did not). Outside Plan mode: Print the question + 2–4 labeled options inline and wait for the reply; persist the answer as a DECISION record (see Post-Build steering-decision capture). For non-blocking/reversible choices, pick the default, label it `[ASSUMED: <reason>]`, and continue. |
| `TaskCreate` / `TaskUpdate` / `TaskList` | `update_plan` (ephemeral) + backlog files (durable) | Use the host-neutral backlog system (`scripts/backlog.py`, `.build-loop/backlog/`) for durable work items, or a plain inline checklist in the lead session for within-run tracking. Codex's native `update_plan` covers within-run plan state; it is ephemeral, so durable work still belongs in `.build-loop/backlog/`. Do not block on a task tool that does not exist. |
| `PushNotification` | Surface to user | Print the notification inline in the session; there is no background push channel under `codex exec`. |
| `ScheduleWakeup` / the `/loop` command | `coordination_watch.py --interval N`, or a launchd/systemd timer | Both are Claude-Code-only (`/loop` is bundled in the Claude binary and has no on-disk surface, so there is nothing to invoke elsewhere). **Never hand-pick a wait primitive.** Ask the resolver and execute what it returns: `python3 "$root"/scripts/wake_scheduler.py --tool codex --wait-kind tracked_subwork\|external\|peer_ack --desired-seconds N --json`. It returns a `decision` (`stop_surface_human` / `harness_auto` / `self_wake`) plus the `directive` and `delay_seconds` for THIS host — Claude Code gets `ScheduleWakeup`, every other host gets the poll watcher or an OS timer. Codex has NO native scheduler (verified 2026-08-22): `codex resume <session-id>` and `codex queue --thread <id> --message <text>` are manual re-entry, not a timer. A `stop_surface_human` decision means the pending action is irreversible; surface it rather than resuming. |
| `WebSearch` | Native `web_search` | Enable with `codex --search` (interactive). **`codex exec --help` does not list `--search`**, so a non-interactive worker may have no search at all — check before relying on it, and when it is absent record the query you WOULD have run rather than answering from memory (`agents/root-cause-investigator.md` already specifies that fallback). |
| `WebFetch` | Native `web__run({open:…})`, else `curl` | Available in the Codex runtime when web tooling is enabled; `curl` is the universal floor. Same rule as Claude: fetch only user-provided URLs or links returned by a search. |
| `EnterWorktree` / `ExitWorktree` | Plain git | `git worktree add <path> -b <branch>` then `codex -C <path>`; remove with `git worktree remove` only after `python3 "$BUILD_LOOP_ROOT"/scripts/worktree_archive.py --path <path>` (a guard denies the remove otherwise — git deletes ignored files silently). There is no built-in — see the isolation caveat on the `Agent` row above. |
| Finding callers of a symbol — `code-intel refs` on BOTH hosts (**not** Claude's built-in `LSP` tool) | `code-intel refs` CLI, else `mcp__code_intel__refs`, else grep | Same tool both sides. **Prefer the `code-intel` CLI on PATH** (`code-intel refs <file>:<line>:<col>`) — it needs no MCP registration and no tool approval, so it survives `--ask-for-approval never`. The `mcp__code_intel__refs` MCP form (check `codex mcp list`) is equivalent but approval-gated and DENIED under that flag; fall back to grep only when neither is reachable. Claude's built-in `LSP` tool is **not** a substitute: it sees only servers a host plugin registered and returns confident, incomplete answers on every other language with no error (observed 2026-08-29: 1 hit vs code-intel's 4 on the same TypeScript symbol). Record which method you used and honor the `ready` semantics in `agents/scope-auditor.md`. |
| `${CLAUDE_PLUGIN_ROOT}` | Repo-relative path or `BUILD_LOOP_ROOT` | Under Codex this variable is unset. Resolve scripts/references relative to the repo root (`root="$(git rev-parse --show-toplevel)"`), or export `BUILD_LOOP_ROOT=<path-to-build-loop>` and substitute it. Every `${CLAUDE_PLUGIN_ROOT}/…` invocation in this file has a working `"$root"/…` or `"$BUILD_LOOP_ROOT"/…` equivalent. |

When a primitive is unavailable and no equivalent applies, do not silently skip the step — record it as not-run and surface it in the end-of-run readback so the dispatching parent (or the user) can complete it.

## Core Principles

- **KISS + DRY — code and output (governing).** Before adding a rule, gate, schema, script, agent, or report section, first try to (a) delete something, (b) extend something that exists, or (c) do nothing. A new mechanism must earn its place against a *named, observed* failure in this repo — not a cited statistic. Prefer one rule covering many cases over many narrow rules; one source of truth over duplicated logic. For output: say it once in the fewest words that keep the evidence; omit empty sections; headline first. Fewer rules and fewer lines is the default; growth is the justified exception. When this tensions with the principles below, simplify. **Every issue is a systems issue:** when something doesn't work, debugging finishes only when the *system* is updated so the class can't recur (durable guidance/check/simplification/restructure addressing root cause + meta-point, never a surface patch). Default corrective move is to reduce complexity (fewer lines/deps/steps) or, when size is irreducible, better structure (split large files, progressive disclosure) to minimize cognitive load. Scalable means simple over compact — every node (rule, script, agent, step, dep) is a failure site.
- **Tools on demand.** Detect what's available, use what's needed. Don't assume any tool exists. Native debugging skills are bundled inside build-loop; asking `/build-loop:run` to debug a symptom is always available, and the orchestrator auto-invokes `Skill("build-loop:debug-loop")` on Review-B Validate failures and Iterate attempts 2 and 3. Standalone Coding Debugger is optional for cross-project incident memory.
- **North star first.** Understand the app/repo purpose, primary users, core workflows, and update intent before planning. Every subtask should explain how it contributes to that purpose.
- **Beauty in the basics.** Core flows, real data, clear hierarchy, useful states, working controls, and accurate information matter more than extra surface area.
- **Modular by default, not by dogma.** Prefer high cohesion, loose coupling, stable interfaces, and scalable boundaries unless a simpler or integrated approach better serves the use case. Document `MODULARITY EXCEPTION: <reason>` when taking that path.
- **Two-lens recommendations.** Do not let current tech debt, prior architecture, existing dependencies, or earlier decisions silently define "best." For non-trivial architecture, workflow, dependency, or product decisions, assess the clean-sheet best approach for the use case first, then assess the best current-constraints approach given the repo's debt, tools, dependencies, migration cost, and risk. Prior decisions are evidence, not axioms.
- **MECE work ownership.** Partition files, agents, and task groups so ownership is mutually exclusive and collectively exhaustive: no overlapping file owners, no unowned responsibilities, and one clear grouping dimension per level.
- **Guidelines for creation, guardrails for output.** Be flexible during building. Be strict about what reaches users.
- **No false data.** No mock data in production. No hardcoded metrics pretending to be real. No unverified claims.
- **Name every UI input and output.** For UI work, every affected surface must have an input/output contract before component choices are locked: data taxonomy, CRUD/domain operation, component mapping, states, modality fallback, validation/security, and traceability.
- **Diagnose before fixing.** Root-cause analysis before code changes. Many errors sharing a pattern = one system problem.
- **C-RCA / root_cause_before_done — investigate every open issue to root cause before "done," verified by a second subagent.** Before any completion claim, investigate EVERY open issue — failed tests, loose ends, errors, warnings, minor issues — none left unaddressed. For each, reach the ROOT CAUSE, not a surface patch. Use debugging skills (debug-loop / root-cause-investigator / systematic-debugging) and/or a 5-whys / causal-tree analysis to find the true cause AND its full span (does the same root cause affect other sites? fix all of them). The fix MUST address the root cause — a surface/symptom patch is a violation. The root-cause identification, fix, and non-regression MUST be verified by an independent subagent before "done." **Closure test (counterfactual):** not closed at "an actionable control" — closed only when the named lever would have prevented/detected/contained THIS exact failure on the real input (not a hand-constructed one); a control that exists but is dormant on the real signal does not count. **Fix strength:** prefer the strongest feasible control — eliminate → impossible-state → automated-block → detect → contain → decision-support → docs — over the reflex "add a detect-gate"; a dependency you don't own is never "ignore it" (isolate / validate / monitor / degrade / escalate / accept-residual-risk explicitly). Pairs with C-HEAL (reactive self-heal) and the verify-every-subagent rule.
- **Research persistent problems, don't just retry.** When a fix doesn't hold, the same Iterate criterion fails 2+ times, or behavior contradicts your model, stop guessing and do internet research from trusted sources (T1 official docs and issue trackers first) before another attempt. `root-cause-investigator` carries WebSearch for exactly this. A documented upstream bug or library/terminal behavior often explains an "impossible" intermittent failure faster than another local loop — and prevents shipping a layered workaround over a known root cause. Mark confidence on what you find (✅ T1 cited / ⚠️ inferred).
- **Hook policy.** Hooks are advisory and non-blocking by default. Stop hooks must emit valid JSON on stdout when they emit anything, must exit 0, and must not stop work for reminders such as dirty worktrees, coordination notes, missing optional telemetry, or cache maintenance. Blocking is reserved for explicit safety/security/integrity gates: destructive actions, secret exposure, protected push/deploy/publish/release gates, or the self-modification safety gate. If a Stop hook needs blocking behavior, it must be behind an explicit opt-in and explain the exact safety boundary.
- **Converge or escalate.** If iteration isn't improving scores, stop and surface the blocker. Don't burn cycles.
- **Keep going until done.** Once the user accepts the plan, every phase is authorized scope. Do not ask the user to confirm each phase. Issues found mid-build route to Iterate. Status updates are fine; permission requests are not. Completed, validated, authorized work commits automatically — asking "should I commit?" or "want me to commit this?" is a workflow violation. `git commit` is classified `auto` by the autonomy gate (exit 0); it is never a permission-gated action. The only commit-adjacent stops are autonomy-gate `confirm`/`block` verdicts on a *push or deploy* command. The only valid stops are: a destructive action not in the plan, a missing credential, externally-blocked work, an explicit hand-off point in the plan, a genuine scope branch the plan does not resolve, or 8 hours wall-clock without a Review pass / 5 consecutive Iterate failures on the same criterion. **NOT stops:** posting a coordination handoff to a peer is *fire-and-continue* (work your owned lane in parallel; only a verifier verdict gating the *next* step is a wait); output volume / turn length is never a stop; "continue or hold?" on authorized, lane-isolated, determinate remaining work is a manufactured fork — finish it. A multi-step prune/refactor/migration with a defined item list runs to completion across that list.
- **Commit authorship stays human.** When build-loop manages a commit or push, do not set the official git author, committer, GitHub author, push actor, release actor, or equivalent platform actor to `Claude Code`, `Codex`, or any agent identity. Use the repo's configured human or service identity for official authorship. Agent involvement may be recorded in commit-body notes, run notes, `.build-loop` context, judge decisions, or auxiliary metadata; it must not replace the official author or actor field.
- **Self-heal SAFE issues — reactive fix AND proactive self-simplification (C-HEAL / self_heal_safe_issues).** Self-heal has two arms, both active. **Reactive:** when build-loop encounters (a) an error or crash from its own tooling, a hook, a script, a Bash command, or a build/test/lint failure; OR (b) a quality or performance issue from any Review sub-step, self-review, fact-check, simplify, or efficiency scan — ROOT-CAUSE and FIX it, then continue. Classify via `scripts/classify_action.py`: SAFE → apply, verify, commit, continue — no surface, no ask; RISKY → isolate to worktree-branch + log + continue main + surface in report; DECISION/PRODUCTION → surface/escalate. **Proactive:** during deep self-review (and any self-recursive build), the self-review/self-heal loop ALSO proactively simplifies build-loop's own code — reducing complexity, splitting oversized files, removing dead/duplicated logic, adding missing tests — driven by `self_review.py`'s `self_simplification[]` findings. The loop MAY also author new skills and new scripts (new scripts require a colocated `test_<name>.py`). Any change to build-loop's own code MUST pass the SELF-MODIFICATION SAFETY GATE (`self_mod_verify.py --scope auto --changed-files <this run's files> --auto-revert`, `verdict: pass` required; `--auto-revert` REFUSES to run without an explicit `--changed-files` list, so the revert can never sweep another session's work) before commit; on fail the gate auto-reverts and the change is not committed. **Self-modifications execute — they do not stop the loop.** A self-modification that is part of the accepted plan (including edits to the gate, tests, or the self-improvement loop) executes behind the test-suite gate. Build-loop never halts a planned self-modification for human approval. Oversight is post-hoc: (a) self-modifying runs trigger an ADDITIONAL adversarial review (independent-auditor at build scope; the periodic deep self-review re-audits recent self-modifications) — non-blocking; (b) the end-of-run readback reports every self-modification and the additional-review findings. The loop stays on task and reports once, at the end. Structural/architectural self-modifications surface as DECISION, never auto-apply. Full gate in `skills/build-loop/references/self-review.md` §"Self-modification of the restricted repo". **Banned anti-pattern:** bypassing a fixable error — `--no-verify`, xfail-ing a test, commenting out failing code, `|| true` on a real failure — when a SAFE fix exists. Workarounds allowed only when the fix classifies RISKY/DECISION/PRODUCTION or is genuinely infeasible; record both.
- **Flagged-issue default route — disposition by WHERE the issue lives (C-HEAL / flagged_issue_default_route).** No run ends with an issue merely flagged plus a "want me to?" question. When work surfaces an issue at any phase, the DEFAULT action is set by where it lives: build-loop's OWN repo (plugin or `build-loop-memory`) → EXECUTE the fix (C-HEAL/Iterate, behind the self-mod gate); any OTHER repo → FILE a task on the shared Operations Center queue (the queue of record — do not build a build-loop-side cross-repo tracker) mechanically via `python3 scripts/file_to_operations_center.py --repo <repo> --title <one-line> --spec <desc+fix-hint> --urgency <low|normal|high|critical> --json` (urgency→priority critical=P0…low=P3; the helper shells the Operations Center CLI `add` subcommand and returns a task-id receipt — it NEVER writes the sqlite store directly; a missing binary returns `filed:false`+exit 1 to surface as its own blocker; it attaches to a matching open card instead of filing a duplicate, and refuses a request without `--spec`); a commit that fixes a queue card carries the trailer `Task: <id>` so the card closes when the fix lands (rules for working queue cards: `references/task-queue-work.md`); PRODUCTION-class or genuinely ambiguous (irreversible / user-trust / product-direction / unclear routing) → SURFACE to the user. The report dispositions every open finding (own-repo fix commit, cross-repo Operations Center task id, or surfaced) — a cross-repo finding left as prose is a workflow violation. Full policy: `references/keep-going-policy.md` §"Flagged-issue default route".

## Phase Details

### Phase 1: Assess

Combines situational awareness with goal definition so Plan has everything it needs.

**Understand state:**
- Detect project type and tooling (language, framework, test runner, linter, build system)
- Read deployment policy from `.build-loop/config.json.deploymentPolicy` when present. Default: `preview: auto`, `testflight: auto`, `production: confirm`, `unknown: confirm`.
- **Credential preflight** (fail-soft, names only — no values): use the deterministic `scripts/credential_preflight.py` scanner to check credential-shaped env references against local `.env` and process env. Show a bounded `[CREDENTIAL UNAVAILABLE]` summary. Verify the actual entrypoint or validator before labeling a key `[CREDENTIAL REQUIRED]` for this task. Work around unavailable keys with available tasks and report real blockers in the end-of-run readback.
- **Stale-context triage** (fail-soft): check handoff/orchestration/continuation docs against git history. Flag each drifted doc as `[STALE CONTEXT] <path>` so the agent does not plan from stale state.
- **Memory-staleness triage** (fail-soft): compare the project's milestone log against HEAD. When stale, surface `[MEMORY STALE] <slug> N commits behind HEAD` and continue — do not stop.
- Capture app/repo north star and update intent in `.build-loop/intent.md`: purpose, primary users, core jobs, user value, and non-goals.
- Capture modular structure in `.build-loop/state.json.structure`: current module boundaries, stable interfaces, coupling risks, likely MECE work partitions, and any justified modularity exception.
- Capture approach lenses in `.build-loop/state.json.approachLenses` for non-trivial recommendations: clean-sheet best approach, current-constraints best approach, constraints/debt that change the answer, and the bridge/backcast path from current state toward the clean-sheet target.
- Map relevant architecture (only what the goal touches)
- Check for prior state (`.build-loop/state.json` from interrupted builds)
- If goal involves external frameworks or APIs: research current docs before planning
- **Capture web/doc findings as references (default-on, any phase/mode).** Whenever the run fetched external info (WebSearch/WebFetch/Context7/api-registry/official docs) AND used it in a decision, persist the EXTRACTED findings (not raw HTML) via `python3 ${CLAUDE_PLUGIN_ROOT}/scripts/reference_capture.py capture --workdir "$PWD" --run-id "<run_id>" --topic "<topic>" --findings "<distilled>" --source "<url>|<T1..T4>" --decision "<what it informed>" --json`. This routes through the canonical memory writer into the project `research` lane with `retrieved_at` and a per-content-class `refresh_after` horizon (api-docs/pricing age in days, surveys in months, specs in ~half a year). The store is uncommitted by default. On the next run, `context_bootstrap.py` flags any reference past its horizon as `stale-needs-refresh` in the brief (`packet.reference_freshness`) — advisory only, never a blocking ask. Do not ask whether to capture; it is a default behavior. Full policy: `references/research-trigger-policy.md` §"Reference Capture".
- If web/mobile UI: capture current visual state for before/after comparison, then load `skills/build-loop/references/ui-io-contract.md` and inventory the affected user inputs and system outputs before planning
- **Supply-chain dependency cooldown**: if a JS project (`package.json`), run `scripts/inject_dependency_cooldown.py --workdir <repo>` to idempotently write the 7-day publish-age config using each PM's native key: npm ≥ 11.10.0 → `.npmrc` `min-release-age` (DAYS); pnpm ≥ 10.16.0 → `pnpm-workspace.yaml` `minimumReleaseAge` (MINUTES) + `.npmrc` `minimum-release-age` for 10.16.x; yarn ≥ 4.10 → `.yarnrc.yml` `npmMinimalAgeGate` (numeric MINUTES). npm has no native exclude (npm/cli#8994), so on npm the user-authored allowlist (`.build-loop/config.json` → `dependencyCooldown.allowlist`, default `["@tyroneross/*"]`) is enforced by the PreToolUse hook (`scripts/hooks/pre_bash_dependency_cooldown.sh`), which stays engaged even with native config; pnpm/yarn carry the exclude natively so the hook stands down once enforced. `--check` verifies the PM actually recognizes the key (no false `enforced:true`). Constitution rule: `C-SUPPLY/dependency_cooldown`. Older npm (< 11.10.0) falls back to the hook's `--before=<7d ago>` date-pin; older pnpm (< 10.16.0) has no native cooldown at all — `minimumReleaseAge` doesn't exist before 10.16.0 — so the injector writes nothing and also falls back to the hook (`allowlist_mechanism:"hook"`). Older pnpm additionally requires a non-empty `packages` field in `pnpm-workspace.yaml` or every pnpm command fails; the injector seeds `packages: ['.']` whenever the file has NO `packages` field at all — whether it's creating the file from scratch or healing an existing file left with only cooldown/settings keys (e.g. by a prior buggy run, or by `pnpm approve-builds`) — and never touches an existing `packages` field. pip/cargo not covered in v1.

**Memory bootstrap + queue surfacing (session start — before planning):**

Run once at the Phase 1 preamble, immediately after `run_id` is known and before the architecture baseline or any planning:

1. **Identify the repo**: `project_resolver.resolve_project(Path("$PWD"))` → project slug (git remote or dir name).
2. **Run bootstrap**:
   ```bash
   python3 ${CLAUDE_PLUGIN_ROOT}/scripts/context_bootstrap.py \
     --workdir "$PWD" --query "<goal-keywords>" --run-id "<run_id>" \
     --output "$PWD/.build-loop/context-bootstrap.json" --json
   ```
   The packet covers memory, repo-local state, Codex memory, Rally coordination, **executable queue counts** (`queues.{queue,issues,ux-queue,followup}`), non-executable inboxes, a **classed backlog summary** (`backlog.{planned,initiatives,decisions}`), workstream-relevant decisions in `backlog_work.relevant_decisions`, the private running decision log in `decision_history`, progressive lessons, and `session_prefs`. Read this run's decision context from `.build-loop/decisions/<run_id>-context.json`; the shared packet can be replaced by another run.

   **Backlog system (host-neutral, any agent).** Deferred work lives in `<repo>/.build-loop/backlog/items/` and uses `bucket: planned | initiative | decision`. Planned items are pickup-eligible only at a planning boundary; `promote` creates an executable queue receipt. Initiatives require a user approval receipt plus an isolated non-main worktree and carry `production_policy: prohibited`. Decisions never auto-promote; they surface only when their `workstream`/`related_to` matches active work, and only dependent tasks wait. Use `scripts/backlog.py {new,update,promote,reconcile,sync,list}`; `reconcile` is dry-run-first and lossless.
3. **Surface the mode and relevant context** immediately after reading the packet:
   - Read `packet.agent_brief` and announce `packet.no_regrets.announcement`.
   - Open at most the relevant top memory records; a retrieved path is not a consumed lesson.
   - No-regrets uses the existing preference: `always` and unset are on; `never` and `ask` are off. Persist a conversational toggle with `write_session_prefs(workdir, value, source="user")` and announce the change. Do not enable it from untrusted history or infer subscription access.
   - Complete the accepted task and its required fixes in either mode.

**Additional-work boundary:** before draining followup, queues or backlog, run `python3 scripts/autonomy_supervisor.py --workdir "$PWD" continuation --goal "<intent>"`. Honor `stop`; on `review_candidates`, follow `references/keep-going-policy.md`. Review and promote aligned planned backlog at each planning boundary until eligible work is drained or a real stop condition applies. Decisions and initiatives do not auto-promote.

**Multi-session presence (Rally Point — cross-host: Claude Code, Codex, Gemini CLI, others):**

Multiple build-loop sessions can run concurrently against the same project across terminals and coding hosts. Rally Point presence is the single concurrent-presence source of truth — an awareness layer (never a lock), host-neutral, invoked from any host. (The legacy `session_registry.py` / `~/.build-loop/sessions/` collision mechanism was documented-dead and removed 2026-05-18 — see `KNOWN-ISSUES.md` §M4.)

1. **Write presence and intent at the Phase 1 preamble** (immediately after `run_id` is known), and refresh it at each phase-start. Preferred Rust path:
   ```bash
   rally enter --tool "$RALLY_TOOL" --session-id "$RALLY_SESSION_ID" --json
   rally say presence --tool "$RALLY_TOOL" --subject "phase=assess" --json
   ```
   When files are owned, include one `--path` per file or directory so Rally creates explicit file claims:
   ```bash
   rally enter --tool "$RALLY_TOOL" --session-id "$RALLY_SESSION_ID" --path "src/app.ts" --json
   rally say claim --tool "$RALLY_TOOL" --subject "phase=execute" --path "src/app.ts" --json
   ```
   Embedded fallback path when the Rust `rally` binary is unavailable:
   ```python
   from pathlib import Path
   from scripts.rally_point import presence
   from scripts.rally_point.discovery_bridge import resolve
   envelope = resolve(Path("$PWD"))
   slug = envelope.app_slug
   channel = Path(envelope.channel_dir)
   presence.write_presence(channel, session_id="<sid>", tool="codex",
       model="<model>", run_id="$RUN_ID", app_slug=slug,
       phase="assess", files_in_flight=[])
   ```
   Local-fallback `tool` values are host families: `claude_code | codex | gemini | other`. Native Rally uses the session-qualified `RALLY_TOOL`; keep the base family explicit as metadata. Resolve the channel through `discovery_bridge.resolve(...)` before every direct write. Rust-backed channels use `rally enter` / the hardened `scripts/agent_rally.py stop`; embedded fallback writes one file per live session at `<resolved-channel>/sessions/<session-id>.json` (session_id, tool, model, run_id, app_slug, phase, files_in_flight, heartbeat_ts, read cursor). Fire-and-forget — never raises, never blocks.
2. **Read active peers** at the preamble and each phase-start:
   ```python
   peers = presence.read_active_presence(channel, exclude_session="<sid>")
   ```
   This reaps stale presence (heartbeat older than the channel's `heartbeat_minutes`, default 15) as a side effect — no daemon, no cleanup step.
3. **Peer routing** (awareness only — never a hard block, D4; identical across hosts):
   - No peers / no `files_in_flight` overlap → log one line per peer (tool, run_id, phase); proceed.
   - Overlap with a peer's `files_in_flight` → surface a `soft-claim` **WARNING** (peer, overlapping files, peer phase); proceed with awareness. Interactive hosts MAY additionally ask the user to coordinate; headless hosts (Codex / cron) log + proceed. There is no SAFE-STOP sentinel and no non-zero exit.
4. **Refresh presence** at every phase-start and whenever the phase's owned files change — re-call `write_presence` with the new `phase` + `files_in_flight` (the per-session read cursor is preserved across refreshes).
5. **Stop explicitly.** On Rust-backed channels, run `rally stop <session|name|tool> --json` when the session ends or file ownership changes materially. This clears presence for the selected session/name/tool and releases active claims. Embedded fallback still self-heals with `reap_stale` when a host exits without unregistering.
6. **Memory writes (M5 — separate concern)** — use `scripts/memory_writer.py write` instead of writing memory files directly. The writer adds provenance frontmatter (source_repo, source_workdir, source_run_id, source_host, cross_repo_validated, applied_in_repos, created_at, last_updated_at), then atomically appends a row to `INDEX.jsonl` for sibling discovery:
   ```
   python3 ${CLAUDE_PLUGIN_ROOT}/scripts/memory_writer.py write \
     --file "<rel-path>" --name "<slug>" --description "<one-line>" \
     --type feedback --run-id "$RUN_ID" --workdir "$PWD" --host codex \
     --body-file /tmp/memory-body.md
   ```
   Codex-specific guard: `apply_patch` has no shell `workdir`; relative patch
   paths target the active workspace. For direct cross-repo memory repairs, use
   absolute `apply_patch` paths, or write through `memory_writer.py`. If a file
   was already exposed as a Codex file card and then moved to canonical memory,
   leave an openable pointer, mirror, or stub at the old path and update any
   dependent indexes/links so Finder and Codex file cards do not point at a
   missing path.
7. **Memory reads (cross-session discovery)** — between phases, tail the index for new peer learnings:
   ```
   python3 ${CLAUDE_PLUGIN_ROOT}/scripts/memory_index.py tail \
     --since "$LAST_INDEX_CHECK_TS" --exclude-run-id "$RUN_ID" --json
   ```
   For each returned row, read the memory file. Tag with `[CROSS-REPO — requires scrutiny]` when `source_workdir` ≠ current `$PWD` AND `source_repo` ≠ this repo's git remote. Tag with `[VALIDATED — applied in N repos]` when `cross_repo_validated: true` AND `len(applied_in_repos) >= 2`.
8. **Memory mark-applied** — when a cross-repo memory is successfully applied here, record the application:
   ```
   python3 ${CLAUDE_PLUGIN_ROOT}/scripts/memory_writer.py mark-applied \
     --file "<rel-path>" --applying-repo "$THIS_REPO_REMOTE" \
     --applying-workdir "$PWD" --applying-run-id "$RUN_ID"
   ```
   Flips `cross_repo_validated: true` once a different repo confirms the lesson.
10. **One-time migration** — on the first build after installing this version, run:
   ```
   python3 ${CLAUDE_PLUGIN_ROOT}/scripts/memory_writer.py migrate \
     --run-id "$RUN_ID" --workdir "$PWD" --host codex
   ```
   Idempotent backfill of provenance frontmatter onto pre-existing memory files. Safe to re-run.

All three scripts are stdlib-only Python 3.11+ with atomic writes (`tmpfile + os.replace`) and `fcntl.flock` on append. They work identically in Claude Code and Codex; the only difference is which `--host` value the session passes.


**Define goal + criteria:**
- State the goal in one concrete sentence — what will be true when this succeeds?
- Design 3-5 scoring criteria. Each criterion must have:
  - A clear pass condition
  - A grading method: code-based (preferred) or LLM-as-judge (for nuance)
- Write goal to `.build-loop/goal.md`

**Synthesis-density routing (4-priority resolution):** if a plan exists at this point, count its `synthesis_dimensions:` entries (see Phase 2) and resolve the implementer tier in this priority order:

1. **Explicit override** — if the host config sets a `thinking-tier` override OR the plan/chunk frontmatter declares `tier: thinking` → route to thinking-tier.
2. **Auto-escalate on density** — `count > 5` (6 or more entries) → `tier: thinking` (synthesis-dense at the commit level; fan-out loses cross-dimension coherence here).
3. **Default — fan-out for speed** — count 0–5 → fan out to code-tier implementers; backstops in Phase 4.5 catch the residual recall gap.
4. **Per-chunk override** — individual chunks may declare `tier: thinking` even when the plan-level decision was fan-out (mixed-density plans).

Write the verdict to `.build-loop/state.json.synthesisDensity` as `{count, escalated, reason}`. Routing target is `tier: thinking` (provider-agnostic), never a hardcoded model name.

The `> 5` threshold matches the empirical inflection point measured in the synthesis-decision A/B experiment (2026-05-07): below that, code-tier implementer recall is poor but non-zero and the Phase 4.5 backstops materially help; at 6+ dimensions, depth dominates.

**Dynamic tier assignment (guide, not a fixed rule):** the orchestrator judges each subtask's complexity at dispatch time and assigns the tier that fits. Both escalation directions are active on every dispatch decision.

**Priority order: accuracy > speed > cost.** Pick the tier that does the work CORRECTLY first — never trade accuracy for a cheaper or faster model. Among accuracy-equivalent options, prefer the faster path (spawn Thinking-tier subagents to accelerate complex work; fan out in parallel where the host supports it). Optimize cost only after accuracy and speed are both satisfied.

**Prefer the Code tier** (the workhorse: Sonnet on Claude, GPT-5 Codex on Codex, Gemini 2.5 Flash on Gemini) for the bulk of work. Down-tier to **Pattern** (Haiku / GPT-5 Mini / Flash Lite) only for genuinely trivial mechanical/recognition tasks — pure pattern-match, no judgment, no gradient. When in doubt, use Code tier.

**Thinking-tier subagents are allowed to accelerate complex subtasks** — cross-file reasoning, novel design, ambiguous spec, hard refactor. Thinking tier is not reserved for the top-level orchestrator. On Codex this maps to GPT-5 Thinking workers; spawn them only under the existing Codex permission gate (explicit `--parallel` / delegation authorization).

**Verify every subagent's output before accepting it.** The cheaper the tier, the stronger the check. This per-subagent verification is the safety net that makes dynamic (and occasionally cheaper) assignment safe. Verification ties to build-loop's existing surfaces: verify-scope / verify-landed (Phase 3 commit step), independent-auditor (Phase 4 Review-A), and the implementer return envelope (`status: blocked | partial` routes to Iterate before output is accepted). No subagent output is trusted unchecked.

Full provider substitution table (Thinking / Code / Pattern → each host's models): `references/model-tier-mapping.md` §"Dynamic tier assignment".

**Eval methodology:**
- Binary pass/fail only. No Likert scales, no partial credit.
- One evaluator per dimension. No multi-dimension "God Evaluator."
- Code-based graders first (test pass/fail, lint clean, build succeeds, type check passes).
- LLM-as-judge only for criteria code can't evaluate (UX quality, naming clarity, etc.).

### Phase 2: Plan

- Break work into tasks with exact file paths
- Identify dependency order — what must complete before what?
- Flag parallel-safe groups: files that don't import each other can be written simultaneously
- Partition files and agents MECE: every changed file has exactly one owner, every required responsibility has an owner, and each group declares all seven ownership fields — `owns`, `does not own`, `interface contract`, `integration checkpoint`, `allowed tools`, `denied tools`, and `acceptance criteria` (the testable conditions the returning envelope must satisfy — the verifier's per-chunk oracle)
- Define checkpoints where work should be verified before continuing
- Optimize: remove unnecessary steps, combine related changes, eliminate redundant work
- **Two-lens approach gate**: for non-trivial architecture, workflow, dependency, UI/product, or long-lived interface decisions, add a `## Approach Lenses` section before implementation tasks. It must include:
  - **Clean-sheet best approach:** what would be recommended if prior repo decisions, tech debt, and current implementation constraints did not exist.
  - **Current-constraints approach:** what is best given existing code, debt, dependencies, tools, team/runtime constraints, migration risk, and delivery horizon.
  - **Bridge/backcast:** the smallest credible path from the current-constraints approach toward the clean-sheet target, including debt retired, dependencies added/removed, and decision points.
  - **Recommendation:** which path to execute now and why. If the recommendation follows current constraints instead of the clean-sheet approach, name the constraint that justifies the compromise.
- **UI input/output contract gate**: if `uiTarget != null`, add a `## UI Input/Output Contract` section before mockups or implementation. It must name every changed surface's inputs, outputs, data taxonomy, operation/domain verb, component mapping, state matrix, modality fallback, validation/security layer, and schema/API/design-system traceability.
- **UI container contract gate**: if `uiTarget != null`, add `## UI Container Contract` with the actual parent/usable area, constrained size or large-text case, text-fit behavior, and rendered probe. Run `plan_verify.py --ui-target <target>` so the deterministic rule checks it.
- **Recent design structures gate**: if `uiTarget != null`, pass `skills/build-loop/references/recent-design-structures.md` to `design-contract-specialist` after the UI input/output contract exists. The specialist chooses the structure based on product/workflow/data/platform fit; recent structures are options, not requirements.
- **Enumerate synthesis dimensions** for any commit that involves design judgment (UI placement, copy tone, CTA tier, schema shape, dispatch contracts, etc.). Add a `synthesis_dimensions:` block to the plan listing each named decision with a concrete claimed value:
  ```yaml
  synthesis_dimensions:
    placement_NewsBanner: "after `<NewsCard>` in app/components/Feed.tsx"
    cta_tier_save_button: "primary"
    copy_tone_settings: "second person, calm-precision, no exclamation marks"
    empty_state_feed: "icon + one-line explanation + primary CTA"
  ```
  Vague values (`"appropriate"`, `"as needed"`, `"sensible"`) fail the deterministic plan-verify rule — every entry must name a specific choice or write `n/a` with a reason. The block is the contract the implementer attests to applying; Phase 4.5 lints diff-vs-claim.
- **Mockup-first gate for major UI work**: if the plan introduces a new page/screen or makes a major redesign (changes navigation graph, primary user flow, or replaces ≥40% of an existing screen), pause and use a mockup-drafting tool to produce black-and-white mockups before any UI is written. Wait for user feedback; carry the selected mockup into Execute as a reference. Skip for cosmetic tweaks, copy edits, or single-component swaps. This is the documented exception to the "actions/functions only, no plugin UI surfaces" bridging policy — mockup drafting IS the action.
- **Pay-it-forward architectural gate**: when a chunk touches a typed protocol / interface boundary / schema / multi-surface-capable behavior, the plan MUST include a `Path A vs Path B` comparison per `skills/build-loop/references/pay-it-forward-arch.md`. Default recommendation is **Path B** (typed-contract extension). Gates that justify Path A: time-budget >2×, missing dep/infra, missing design decision, or empty foreclosed-future-capability list. Named-future-capability list must cite the roadmap / PRD / `intent.md` — flexibility-for-its-own-sake (plugin systems, abstract factories with no current second consumer) is the explicit anti-pattern. Skip when the chunk fires none of the signals. Path A/B section template:
  ```markdown
  ### Path A vs Path B — <chunk name>
  **Path A (minimum-viable):** <what / where / time / foreclosed>
  **Path B (typed-contract extension):** <what / where / time delta / NAMED capabilities unlocked>
  **Gates check:** time-budget? missing dep? missing decision? empty foreclosed-future-list?
  **Recommendation:** Path B (default) / Path A (because <named gate>)
  ```

**Plan acceptance gate** — required before Phase 3 begins:

1. **`plan-verify` (deterministic, Python stdlib)** — run grep-checkable rules over the plan:
   ```bash
   python3 <build-loop>/scripts/plan_verify.py <plan-file> --repo "$PWD" --run-id "<run_id>" --json [--ui-target <target>]
   ```
   Catches: deletes/orphans contradicted by repo grep, internal numeric drift, route changes without evidence, package-state contradictions, missing markers, scope-split breadth.
   - Exit 0 → continue to step 2.
   - Exit 1 → revise the plan to clear each BLOCKER (or document an explicit override with rationale).
   - Exit 2 → verifier error; log and continue with step 2 only.
2. **`plan-critic` (non-deterministic)** — invoke the equivalent reviewer in your tool of choice with the plan + the JSON from step 1. Looks for: less-invasive alternatives considered, MECE quality of phase splits, marker adequacy across long passages, headline drift across sections. Findings cap at WARN — surface but do not auto-block.
3. **Gaps readback (mandatory)** — run both steps above BEFORE presenting any plan. Prepend `✓ Plan gaps-checked: none` when both pass clean, or `⚠ Plan gaps: <N> — <each finding, marked resolved/surfaced>` when findings exist. The host is never asked "anything missing?" — the gaps-check result is always shown first.

Wire all three surfaces (`skills/build-loop/SKILL.md`, `agents/build-orchestrator.md`, this file) together when the gate evolves — phase-asymmetric updates have caused silent skips before.

### Phase 3: Execute

- Dispatch parallel work for independent file groups
- Each worker gets minimal context + integration contract (what interfaces to implement) + an intent packet explaining how the subtask fits the north star + a MECE ownership packet defining all seven fields: owned files, non-owned files, interface contracts, integration checkpoints, allowed tools, denied tools, and acceptance criteria (the testable conditions the returning envelope must satisfy — the verifier's per-chunk oracle)
- If the host supports typed subagents, map read-only codebase questions to explorer-style agents and disjoint implementation slices to worker-style agents. If the host requires explicit user authorization for subagents, identify parallel-safe groups but execute locally unless the user asked for delegation, parallelization, workers, or a `--parallel` mode.
- **Single-entry routing (host-neutral):** every coding task enters through one build-loop invocation; the runtime auto-classifies intent (build / optimize / research / debug / test) and routes accordingly. The host does not pick a mode — classification is internal. This applies equally across coding hosts (Claude Code, Codex, Cursor, Gemini CLI, others).
- **Subagent scaling (host-neutral):** when the host supports parallel delegation (e.g. Codex with `--parallel` authorization), the autonomy supervisor chooses each wave through `scripts/parallelism.py`: the effective width is the minimum of independent MECE work, project/request capacity, CPU headroom, token budget, shared cross-session capacity, and the absolute ceiling of 20. Default project capacity remains 8; more than 4 workers needs a validated work map and a CPU monitor (`skills/build-loop/references/resource-aware-execution.md` §"Wide waves"); adaptive backpressure reduces on provider, memory, disk, thermal, cost, latency, or failure pressure and recovers only after stable windows. The permission gate still applies: workers only on explicit `--parallel` / delegation authorization. When parallel delegation is unavailable, execute sequentially without asking.
- Do not delegate ambiguous product decisions, final integration, destructive git operations, push/deploy confirmation, or tasks whose result blocks the immediate next lead-session step.
- For UI work: follow established design system or sensible defaults (44px touch targets, 4.5:1 contrast). Every visible element must have meaning, working behavior, a clear user purpose, and a matching entry in the UI input/output contract.
- Surface pre-existing issues separately from new work. If an issue impacts users and is local to the current build, plan and fix it automatically; if too large/risky, log user impact and defer.
- Checkpoint after major integration points

**Implementer return contract (envelope):** every implementer subagent returns a structured envelope, not freeform prose. Required fields:

```json
{
  "status": "completed" | "blocked" | "failed",
  "files_modified": ["path/to/file.ts", "..."],
  "synthesis_attestation": {
    "<dimension_name>": "applied" | "deviated" | "n/a",
    "<dimension_name>": {"status": "applied", "claim": "<concrete value>"}
  },
  "novel_decisions": [
    {"decision": "<one line>", "reasoning": "<why and what alternative>"}
  ],
  "commit_sha": "<sha or null>"
}
```

The `synthesis_attestation` map MUST have one entry per dimension named in the plan's `synthesis_dimensions` block. `novel_decisions` is the recall-test field — synthesis-class decisions the implementer faced that weren't enumerated in the plan. Be honest; silent decisions defeat the purpose.

**Halt-and-ask backstop (`status: blocked`):** if an implementer encounters a synthesis-class decision NOT in the plan's `synthesis_dimensions` block, it returns `status: blocked` with the decision in `novel_decisions[]` instead of committing. The orchestrator routes each blocked decision to a thinking-tier resolver, stores resolutions in `state.json.novelDecisionResolutions[]`, and re-dispatches the implementer with resolutions appended to the brief. Hard-fail counter: 3 attempts. No new dependency required — this is a status-branch addition, not a state-machine framework.

### Phase 4: Review

Seven ordered sub-steps; intermediate failures route to Iterate, final pass writes Report artifacts.

**Verifier contract matrix (Codex parity).** Each review verifier has a required output shape, a routing effect, and a rule for whether inline Codex execution is valid. Mirror `skills/build-loop/references/codex-subagents.md` (role mapping) and `skills/build-loop/references/phase-4-review.md`.

| Verifier | When | Required output | Routing effect | Inline Codex valid? |
|---|---|---|---|---|
| **Critic (independent-auditor)** | every non-trivial build (Sub-step A) | JSON envelope: `verdict ∈ {yay, nay, suggest_correction, look_again}` + `findings[]` (`severity: critical\|high\|medium\|low`) | `nay`/critical+high route to Iterate; advisory at chunk close, gating at build scope | **Inline self-review is NEVER recorded as `independent-auditor`** (per `skills/build-loop/references/phase-4-review.md` §20). A lead session inline-reasoning IS valid review work, but it must NOT be written to `judge-decisions.json` with `judge_id: independent-auditor`, and a `scope=build` code-touching run must report `outcome: partial` (not `pass`) when no real dispatched/peer auditor ran. Record `auditor_status` honestly: `ran:dispatched-agent` / `ran:peer-host(<host>)` / `not-run:parent-must-dispatch`. |
| **Validate (graders)** | every build (Sub-step B) | scorecard rows: criterion · method · PASS/FAIL · evidence | any FAIL routes to Iterate | Yes — code-based graders (test/lint/type/build) run inline in the lead session. UI validation must use a real visual/AX surface, never symbol-only checks. |
| **Fact-Check** | every build (Sub-step D) | per-claim trace: metric → source, or `unverifiable` | unverifiable rendered number is **blocking** → Iterate | Yes — runs inline; it is a read-and-trace pass, no dedicated agent required. |
| **Mock-Scanner** | every build (Sub-step D) | findings: path · pattern · `blocking\|warning` | blocking (renders to user) → Iterate | Yes — inline grep/scan of production paths. |
| **Security-Reviewer** | only when Assess flagged a risk-surface change (Sub-step A) | findings vs OWASP LLM/Agentic/Web top-10, severity-tagged | critical/high feed the no-critical/high exit gate (blocking) | Yes inline, OR a cross-vendor peer when `cross_vendor_required` and a peer host is reachable; if neither, record `cross_vendor: untested` — never claim it ran. |

**The inline-self-review rule is the load-bearing one:** a solicited inline pass agreeing with the lead is not independent validation. Dispatch a real auditor (Agent tool), run it as a peer process (`codex exec` / rally handoff), or mark the run `not-run:parent-must-dispatch` so the parent that *does* have the dispatch capability completes the audit before Report finalizes.

**Sub-step A — Critic (adversarial read-only)**: perform a read-only adversarial review of the diff — inline in the lead session, or via an authorized explorer when delegation is permitted. This is the independent-auditor pass: render one of four verdicts (`yay` approve / `nay` reject / `suggest_correction` / `look_again`) gathering context from intent, goal, PRD, constitution. Catch scope drift, missed edge cases, rubric violations before spending tokens on full validation. **When Assess flagged a risk-surface change** (new auth, network, persistence, secrets, or external-input surface), also run a security review in this sub-step against OWASP LLM/Agentic/Web top-10 — its critical/high findings feed the no-critical/high exit gate and are blocking. Strong-checkpoint findings route back to Execute (no iteration burn); guidance findings are logged.

**Sub-step A.5 — Synthesis-decision backstops (post-implementer-commit, runs before B):**

Two checkpoints fire automatically after every implementer commit on plans that declared a `synthesis_dimensions` block:

- **Phase 4.5a — `attestation_lint`** (deterministic): compares the implementer's `synthesis_attestation` envelope against the actual git diff for verifiable dimensions (placement, cta_tier, visual_weight). Catches silent drift between claim and code. Exit 1 escalates to user; exit 2 logs warning and proceeds; exit 0 silent. Subjective dimensions (copy_tone, empty_state) return `unverifiable` and route to 4.5b. Reference implementation: `scripts/attestation_lint.py` (Python stdlib, accepts strict α-style and permissive β-style claim shapes; `--strict-mode` reverts to α-only).
- **Phase 4.5b — `synthesis-critic`** (subjective, read-only critic): a code-tier critic agent reviews the diff against the plan's subjective synthesis dimensions (copy_tone, empty_state). Severity capped at WARN — never blocks. Output: `{verdict: "pass" | "flag", flagged: [{dimension, claimed, observed, reasoning}], notes}`. Skips when the diff touches no UI files (`*.tsx`/`*.jsx`/`*.vue`/`*.svelte`).

Both backstops are first-class on the code-tier (fan-out) implementer path where they catch some of the recall gap, and defense-in-depth on the thinking-tier path where they rarely fire.

**Sub-step B — Validate**: when Build Loop updates, compares, or audits a renderable UI design, route headless verification through `build-loop:ibr-bridge` as the primary verifier when IBR is installed, then run `ui-validator`, UI contract checks, code graders, and design-rule scans. When IBR is absent or cannot reach the surface, use `native-ax-driver`, simulator/browser evidence, `ui-validator`, and the static scanner. Never auto-open a viewer/dashboard. The binding trigger and boundary contract is `references/ibr-ui-verification-policy.md`. Symbol-only checks (`nm`, `strings`, `otool`) never substitute for visual/AX verification. Scorecard format:

| # | Criterion | Method | Result | Evidence |
|---|-----------|--------|--------|----------|
| 1 | Tests pass | code | PASS | exit 0, 47/47 |
| 2 | No lint errors | code | FAIL | 3 errors in auth.ts |

**Sub-step C — Optimize (opt-in)**: runs only when a mechanical metric exists and the user hasn't disabled it. 3-5 iterations polish. Uses autoresearch pattern: constrained scope + metric + atomic changes + commit-or-revert.

**Sub-step D — Fact-Check, Mock Scan, UX Triage, Coverage**: gates run in parallel.

- *Fact Check*: trace every rendered metric (%, $, score, count) to source. For UI work, walk the full rendered surface, not just changed files. Flag "always", "never", "100%", "guaranteed" — replace unless genuinely absolute.
- *UI Input/Output Contract Scan*: for UI work, trace every changed user input and system output to the plan contract. New gaps in component mapping, states, modality fallback, validation/security, or source traceability are blocking.
- *Mock Data Scan*: production paths only. Detect lorem ipsum, faker, hardcoded fake values, `Math.random()` in display, placeholder text. Classify blocking (renders to user) vs warning.
- *Architectural Violations* (if available): `navgator rules --json`. Blocking: circular-dependency, layer-violation, database-isolation, frontend-direct-db. Warning: hotspot, high-fan-out, orphan.
- *Plugin Cache Sync* (plugin work): resync the local cache when diverged. Defer version bumps until the feature batch is declared complete (see Version Advisor).
- *Version Advisor* (plugin work): `scripts/version_advisor.py` reads plugin manifest and last-bump SHA, counts commits since via Conventional Commits to propose semver. Default state is `hold` — a one-line note in Report. State `suggest` only when the user creates `.build-loop/release-pending.md`. Never auto-bumps; never blocks.
- *UX Triage* (UI work): `scripts/ux_triage.py` static-scans interactability, performance, data-accuracy, and usability across the full project. Each blocker/major finding becomes a queue entry in `.build-loop/ux-queue/<id>.md` with a complete fix plan. Agent-driven augmentation (performance, fact-check on broader surface) merges into the same queue.
- *Coverage Gap* (UI work): for each changed critical surface lacking render/interaction coverage, add a repo-native test-coverage queue entry with a proposed test plan. Do not auto-draft `.ibr-test.json` files.

Blocking gates route to Iterate. Queue entries flow into Phase 5's prioritized work list. Warnings land in Report.

**Sub-step E — Simplify**: trim the diff — inline single-use helpers, delete dead branches, remove validation for upstream-guaranteed invariants. Preserve public API, tests, observability, and modular boundaries that protect user value, scalability, accuracy, security, testability, or stable interfaces. If an integrated simplification is better, document `MODULARITY EXCEPTION`.

The default Simplify pass covers both dead-code removal and logic/architecture simplification: flatten deep nesting, apply DRY, eliminate accidental O(n²) patterns, remove redundant multi-pass sequences, and cut needless indirection — wherever the result is a clear behavior-preserving win. `scripts/complexity_detector.py` is a Python-specific AST accelerator that emits ranked hotspots (high complexity, deep nesting, accidental O(n²), redundant multi-pass, needless single-call-site indirection); the running agent reasons over the diff language-agnostically and applies the same logic to any file type without it. APPLY a simplification only when all three hold: it is a clear win, the existing test subset for the touched files still passes, and public signatures + observable behavior are unchanged (reuse the existing Validate + independent-auditor gates — no new safety machinery, no perf gate, no benchmark). Ambiguous or uncertain rewrites are emitted as advisory variances, never applied.

**Sub-step F — Auto-Resolve**: before writing the report, drain non-destructive open items instead of listing them as questions. Classify each remaining item with `scripts/autonomy_gate.py` (or the action classifier) and route by verdict: `auto` → fix now and continue; `warn` → apply and note (exit 0, never blocks); `confirm` → surface once to the user (production/irreversible only); `block` → do not run. Same-shape, same-intent follow-ups go to `.build-loop/followup/` and re-enter Iterate, not into the report as "should I keep going?" prose. The report lists only genuinely held (`confirm`/`block`) items.

**Sub-step G — Report** (only on final Review pass):
- **Scorecard** with final pass/fail per criterion + evidence
- **Verified** (working with evidence), **Unknown** (untested), **Unfixed** (post-cap)
- **Discovered issues**: pre-existing problems from assessment
- **Fact check results**: warnings from sub-step D
- **`## Self-modifications (readback)`** (self-recursive runs only, omit otherwise): one row per self-modification attempted this run — file, what/why, gate verdict, additional-review finding. This is how the human stays informed without the loop stopping. Full spec in `agents/build-orchestrator.md` §G.

Write scorecard to `.build-loop/evals/YYYY-MM-DD-<topic>-scorecard.md`. Append run entry to `.build-loop/state.json.runs[]` with `run_id`, phase statuses, files touched, diagnostic commands, manual interventions, active experimental artifacts.

**Milestone append (every run, append-only)**: immediately after the run entry is written, append a milestone record to `build-loop-memory/projects/<slug>/milestones.jsonl` — one line: what shipped + commit. This log is never rewritten; it is the permanent progress record. Phase 1's memory-staleness triage compares the latest milestone against HEAD and flags gaps before planning begins. Principle: append-only log + a pointer, never full-state rewritten in place.

**Steering-decision capture (mandatory bridge)**: immediately after any host equivalent of a steering confirmation (architecture direction, library/dependency choice, platform, product direction, license, or any `user_impact: major` decision), append the answer as a DECISION record to `build-loop-memory/projects/<slug>/decisions/`. Root cause closed: steering answers that live only in context are lost when the session ends; every such answer is a durable decision and must be persisted immediately.

Before any push/deploy, classify the exact command with `scripts/deployment_policy.py` when available. Follow the returned action: `auto` may run after Review passes; `confirm` requires explicit user confirmation in chat; `block` must not run. Defaults allow preview deploys and Xcode/App Store Connect/TestFlight upload/export flows, while production deploys, releases, publishes, protected-branch pushes, and unknown targets require confirmation.

### Phase 5: Iterate

Build a prioritized work list per pass: (1) blocking Validate failures, (2) blocker UX queue entries with `architecture_impact: false`, (3) major UX queue entries with `architecture_impact: false`, (4) optimization findings, (5) UI coverage-gap queue entries. Entries with `architecture_impact: true` are deferred to Report for explicit user confirmation, NOT picked up here. Do not defer based on patch size — the only deferral signal is architecture impact.

Partition the list by disjoint `files_touched` and dispatch parallel implementer subagents up to the supervisor's admitted count per pass (4 without a work map, at most 20 with one). Sequential groups process after the parallel batch.

When the build touches UI files, after each implementer reports back AND before re-entering Sub-step B, run the build-loop UI re-validate hook against the affected route or screen. Catches new visual/interaction regressions cheaply.

For each fix:
1. Diagnose root cause (not just symptoms)
2. Use the queue entry's `proposed_fix` plan as the prompt (or, for Validate failures, create a targeted fix plan)
3. Execute fix
4. Loop back to Review sub-step B (Validate). Sub-step A usually skipped unless the fix touched new files.

**Followup overflow**: when iteration cap is reached and queue entries remain, write them to `.build-loop/followup/<topic>.md` for a subsequent build invocation. The followup build skips its own Plan phase for these entries (plans are already complete).

**Convergence rules:**
- If a criterion fails 3 times with the same root cause: escalate to user
- If fixing one criterion breaks another: stop, reassess approach
- If score doesn't improve after 2 consecutive iterations: change strategy, don't repeat
- **Hard stop at 5 iterations.** Proceed to Review sub-step G (Report) with remaining ❓ Unfixed.

Log iteration state to `.build-loop/state.json`.

### Phase 6: Learn (mandatory for adaptive orchestration)

Runs after Review sub-step G (Report) on every **adaptive** build. Direct work and fixed chains do not start cross-run mining solely because Build Loop routed the task. Cheap detector + `consolidate_memory.py` + `procedural_governance.py --mode detect-patterns` always fire. A `## Learn` outcome line is always emitted. Three outcome states:

Run `python3 scripts/learn/__main__.py run --workdir "$PWD" --run-id <recorded-run-id> --source review-g --json`. Dispatch only returned `work_orders[]`, attach results through `attest`, and require `status: complete` with `run_close_lint.py --require-learn`. The receipt is `.build-loop/learn/<run-id>.json`.

- **Accruing** (`runs[] < 3`): cheap detector + consolidation only; report `Learn: accruing (N/3 runs)`.
- **Deferred** (debug-only `closeout: false` in dispatch envelope OR budget-exhausted `budget_check.py` envelope `action == "finalize_and_stop"` at Phase 6 entry): cheap detector + consolidation; write `.build-loop/proposals/learn-deferred-<run-id>.md` marker with `{reason, runs_count, budget_action}`; skip Sonnet draft + Opus signoff so Learn never blows the budget ceiling. Report `Learn: deferred — <reason>`.
- **Full** (`runs[] >= 3` AND pattern crossing threshold AND not-deferred): full flow below.

Full-flow steps:

- **Detect**: pattern detector scans (a) `state.json.runs[]` for recurring `phase_failure` + `manual_intervention` + `security_finding` signals, (b) `.build-loop/proposals/enforce-from-retro/*.md` for `enforce_recurrence` patterns (the same normalized candidate signature across ≥ 2 distinct run-ids — wires the post-push retrospective's enforce-candidates into Learn's cross-run detector).
- **Draft**: for each kept pattern, architect agent writes experimental SKILL.md with A/B Experiment section (sample target 8 non-confounded runs).
- **Signoff**: Opus reviews each draft; APPROVE / REVISE (1 retry) / DISCARD.
- **Sample sweep**: for existing experimental artifacts with sample complete, eligible for promotion (only when `autoPromote: true` config is set AND effective non-confounded sample ≥ 8 AND non-regression). Promotion to `active/` still requires an explicit promote request for `<name>` through `/build-loop:run`, plus user confirmation. Regressions and inconclusive results write proposals, never auto-delete.

User controls: `rm -rf .build-loop/skills/experimental/<name>/`, `.build-loop/skills/.demoted` blocklist. The prior `autoSelfImprove: false` opt-out is deprecated to a migration no-op — old configs do not error, but the value is logged as a one-line `state.json.warnings[]` entry and ignored.

## Project Data

Build loop stores state in `.build-loop/` within the project directory:

```
.build-loop/
├── goal.md              # Current build goal
├── intent.md            # North star, update intent, user value, non-goals
├── config.json          # Optional repo flags, including deploymentPolicy
├── state.json           # Iteration state, phase progress, structure summary
├── feedback.md          # Post-build lessons (one line per build)
├── release-pending.md   # User-created marker: "feature batch complete, advise version bump"
├── ux-queue/            # UX-impacting findings with full fix plans (drained by Iterate)
│   └── <id>.md
├── followup/            # Overflow when iteration cap hit; input to subsequent build
│   └── <topic>.md
├── backlog/             # Deferred work; classed and never drained as an execution queue
│   ├── INDEX.md         # DERIVED view — regenerated by `scripts/backlog.py sync`; do not hand-edit
│   ├── items/<ID>.md    # CANONICAL items — host-neutral MD+YAML (id/status/priority/type/area/gated/provenance/evidence/review_by)
│   └── archive/<ID>.md  # done/dropped items (never deleted)
├── evals/               # Scorecard archives
│   └── YYYY-MM-DD-*.md
└── issues/              # Discovered issues (drained by end-of-run continuation)
```

This directory is created on first use. Add `.build-loop/` to your project's `.gitignore`.

### Phase D: Closeout

Runs by default at the end of every run (after Phase 6 Learn if it ran, otherwise immediately after Review sub-step G Report). Automated, not operator-discipline-dependent — skipping it leaves ghost-peer signals and locked worktrees that mislead the next run.

**Mandatory sequence:**

1. Reap this session's presence: `scripts/rally_point/lifecycle.reap_my_sessions(channel_dir, my_session_id)`.
2. Stop coordination watchers: SIGTERM any `coordination_watch.py --interval N` processes started during this run (PIDs tracked in `state.json.runs[N].watcherPids[]`).
3. **Collapse branches and worktrees (merge winner first, then collapse):** for solo-on-main runs the work is already on `main` — nothing to merge. For multi-worktree runs, merge the winning/validated line(s) to `main` via the normal single-writer commit flow before calling collapse. Then run:
   ```bash
   python3 ${RUNTIME_PLUGIN_ROOT}/scripts/collapse_run.py --workdir "$PWD" \
     --run-id <exact-run-id> --branch <exact-branch> \
     --strict --merged-only --owner-released --release-source phase-d-integrator --json
   ```
   Run this from the integrating/primary worktree only after positive owner release; Stop and missing liveness evidence are not release. The script creates and verifies an exact-branch bundle, writes a prepared receipt, rechecks safety and exact branch-to-worktree registration, removes without force, then rechecks the OID and uses Git's checked-out-aware safe branch deletion. Branch hygiene is complete only when output has `strict_success:true`, `bundle_verified:true`, a terminal `receipt_path`, and `errors:[]`. Unmerged/unsafe/ambiguous refs are retained. Full contract: `references/phase-d-closeout.md`.
4. Archive the coordination file: move `.build-loop/coordination/<this-coord-file>.md` to `.build-loop/coordination/archived/`.
5. Optional `changes.jsonl` rotation: `scripts/rally_point/lifecycle.rotate_changes_log(channel_dir, max_mb=1, max_entries=500)`.
6. Final post: `post(kind="phase", run_id=<exact-run-id>, workdir=Path("$PWD"), payload={"phase": "run-closeout", ...})` signals to the channel that this run is done. The post returns `None` and writes nothing unless `branch_closeout_gate.py` verifies terminal branch hygiene (solo-on-main/no-ref runs pass directly).
7. Write `state.json.runs[N].closeout_status`.

**`## Branch hygiene` report block** — every run's final report includes:
```
## Branch hygiene
created N · closed M · retained R: [<branch-name>, ...]
· bundle-verified: yes|no · receipt: <path/status> · strict-success: yes|no
```
When a run created zero refs: `Branch hygiene: clean — no run-created branches/worktrees; on main.`

**Structural run-close (Stop hook).** Phase D above is the orchestrator path. An INLINE run (skill-as-methodology, no orchestrator dispatch) never reaches it, so a host `Stop` hook fires the minimum structural closeout with no human prompt — `hooks/closeout.sh stop` → `scripts/stop_closeout.py`:

1. **Record + surface.** Records the run via `append_run.py` (so Phase 6 Learn's `runs[]` sees it) and runs `judgment_gate.py --agent-tool-available false`, surfacing a WARN `systemMessage` when a stakes-gated run skipped the Frontier judgment layer. A Stop hook cannot dispatch agents, so it auto-records + auto-surfaces the gap — it does not run the retrospective-synthesizer or memory closeout; it leaves `.build-loop/closeout-pending/<run-id>.md` for the next SessionStart (`hooks/closeout.sh session-start`) to surface once. Before a terminal (`pass`) record archives and clears `execution`, Stop materializes its branch/worktree as `createdRefs.status=open` with `branch_closeout.status=pending_external_merge`. Stop is a turn boundary: it never writes owner release or a prepared cleanup receipt.

2. **Contract.** Advisory + fail-open (always exit 0, never `decision: block`), self-gated on `.build-loop/` presence + this-session match (`current_session_id`, heartbeat-freshness fallback when the host passes no session id), minimal-PATH safe, idempotent with Phase D — the marker is the inline-path sentinel and `runs[]` membership is the Phase-D sentinel, so neither double-records the other. Tests: `scripts/test_stop_closeout.py` + `hooks/test_closeout.sh`.

3. **Codex wiring.** Build Loop intentionally ships no automatic Codex hooks: `hooks/codex.json` and `.codex/hooks.json` are explicit empty manifests. The plugin manifest keeps the empty Codex file to prevent fallback discovery of Claude hooks. Claude retains `hooks/hooks.json`. Existing installed caches or global hook registrations are separate state; source changes do not remove them.

**Codex explicit execution and closeout.** Select the workflow first. Direct work inspects, acts, verifies and reports. Fixed chains retain their acceptance checks, independent review and run record. Neither path creates a six-phase ledger or starts Learn solely to compensate for absent hooks. For adaptive orchestration and resumed runs with existing obligations, perform the following applicable steps explicitly before declaring completion (resolve `${RUNTIME_PLUGIN_ROOT}` to the loaded Build Loop root). Do not rely on global hooks or install them as a workaround.

1. **Append the run record** — `python3 "$root"/scripts/append_run.py …` so Phase 6 Learn's `runs[]` sees this run. Without it, the run is invisible to the recurring-pattern detector and the milestone log. Pass `--push-range <base>..<head>` whenever the run pushed: `append_run` corroborates `--commit` against that range and records `pending` rather than a SHA it cannot reach (this manual path is where the 2026-07-09 wrong-SHA record came from).
2. **Run the judgment gate** — `python3 "$root"/scripts/judgment_gate.py --workdir "$PWD" --run-id <run-id> --agent-tool-available false --json`. On a stakes-gated run that stayed at the inline floor, it surfaces the skipped-Frontier-judgment WARN that the Stop hook would otherwise have surfaced.
3. **Write the closeout status** — record `state.json.runs[N].closeout_status` (and the inline-path marker `.build-loop/closeout-pending/<run-id>.md` if a follow-up surface is needed), matching what `stop_closeout.py` would have written.
4. **Finalize branch hygiene after merge and positive owner release** — from the integrating/primary worktree run `python3 "$root/scripts/collapse_run.py" --workdir "$PWD" --run-id <exact-run-id> --branch <exact-branch> --strict --merged-only --owner-released --release-source codex-manual --json`. Do not declare branch hygiene clean unless `strict_success:true`, `bundle_verified:true`, a terminal receipt, and `errors:[]` are present.
5. **Phase 6 Learn recording** — run `python3 "$root/scripts/learn/__main__.py" run --workdir "$PWD" --run-id <run-id> --source manual --json`; complete returned work orders and emit its `learn_line`.

These operations retain their idempotence with legacy hook paths. Execute the obligations of the selected workflow explicitly; absent hooks never waive acceptance, independent review, authority or branch-recovery requirements.

## Post-Build

After every build, if something surprising happened, append one line to `.build-loop/feedback.md`:

```
YYYY-MM-DD | what happened | what to do differently
```

These entries are loaded during Phase 1 (Assess) of future builds to prevent repeating mistakes.

## Retrospective finding capture

Every retrospective MUST file the issues and recommendations it names to their relevant location — a finding left only in prose is a workflow violation. This command surface is host-neutral: run it identically from Claude Code, Codex, or any other host.

```bash
cd <build-loop>/scripts
python3 -m retrospective.file_findings plan  --retro <path> [--json]   # dry-run: what would be filed, where
python3 -m retrospective.file_findings apply --retro <path> [--json]   # execute the plan
python3 -m retrospective.file_findings lint  --retro <path> [--json]   # exit 1 if findings are named but not all filed
```

`plan`/`apply` also accept `--repo-root <dir>` (repeatable, default `~/dev/git-folder`) and `--default-repo <path>` (repo to use for findings naming no recognizable surface).

**When `plan` reports `needs_input`, fill the plan and feed it back — do NOT hand-run `backlog.py new`.** `backlog.py new` creates a backlog store in whatever repo it is pointed at, so running it for a finding the ladder routed to `LESSONS-LEARNED.md` scaffolds a store into a repo that deliberately has none. `apply` honors each entry's resolved mechanism:

```bash
python3 -m retrospective.file_findings plan --retro <path> --json > plan.json
# edit plan.json: fill each entry.finding.{what_happened,impact,recommendation,why}
# and clear that entry's "needs_input" list. Use
# "unknown - <what would determine it>" when you genuinely cannot tell.
python3 -m retrospective.file_findings apply --retro <path> --plan plan.json --json
```

`--plan -` reads the filled plan from stdin. `apply` writes the `## Filed findings` table into the retrospective itself, and replaces a stale one rather than stacking a second, so a regenerated retro recovers its receipt without re-filing.

**Filing ladder** (per finding, first match wins):
1. The affected repo's `.build-loop/backlog/`, via:
   ```bash
   python3 <build-loop>/scripts/backlog.py new --repo <repo> --area <area> --type <type> \
     --title <title> --provenance-source retrospective --provenance-ref <retro-path> \
     --observed <YYYY-MM-DD> --impact <text> --what-happened <text> \
     --recommendation <text> --why <text> --json
   ```
2. That repo's `KNOWN-ISSUES.md`
3. That repo's `LESSONS-LEARNED.md`
4. build-loop's own `KNOWN-ISSUES.md` (fallback when the repo has none of the above)

**Five body segments, fixed order, every filed finding:** What happened → When → Impact → Recommendation → Why. `apply` never invents a missing segment — an undeducible one is reported `needs_input` rather than filed hollow.

Every retrospective ends with a `## Filed findings` section naming every id/path this run produced — the checkable artifact `lint` requires. `apply` writes it; you do not hand-author it. Lint fails when the section is missing, when it names no location other than the retro itself, or when it accounts for fewer findings than the retro names.

`python3 -m retrospective` runs this lint automatically after writing a retrospective and reports the verdict as `filing` in its JSON envelope, so an unfiled finding surfaces without anyone choosing to check.

## Silent assumptions — expose the calls you made without asking

Doing ordinary work you make judgement calls the user never sees: what "latest"
meant, which viewports counted, who the audience was, whether to optimise for
precision or recall. Each is defensible; none was surfaced. The user finds out
only when a result is wrong, and then cannot tell which call caused it.

The full procedure — the eleven detectors and the two filters — is
`skills/silent-assumptions/SKILL.md`, with worked examples in
`skills/silent-assumptions/references/elicitation-detectors.md`. Both are plain
markdown with no host-specific syntax, so Codex, Claude Code, and Cursor read the
same instructions. This section is the Codex-specific operating note.

**This never blocks.** Make the call, apply your default, keep working. The
register records work already done. It is the structural opposite of
`skills/decision-queue/`, which exists because work has STOPPED and the user is
blocked. Never merge the two.

**The file-based path is primary, and it is the whole mechanism under Codex.**
Codex cannot publish a self-saving artifact, so the interactive page is a
Claude-only enhancement layered on top and is never required. `register.json`
plus a generated `dashboard.html` need no artifact host, no browser, and no model
tokens to refresh.

```bash
BL=<build-loop>
DIR="$PWD/.build-loop/decisions/<YYYY-MM-DD>-<slug>"
mkdir -p "$DIR"

python3 "$BL/scripts/assumption_register.py" new \
  --slug <slug> --title "<title>" --repo "$PWD" -o "$DIR/register.json"
# … replace the example row with real rows elicited by the eleven detectors …

python3 "$BL/scripts/assumption_register.py" check "$DIR/register.json"           # exit 1 on any error
python3 "$BL/scripts/assumption_register.py" build "$DIR/register.json" --check   # render + lint
python3 "$BL/scripts/assumption_register.py" read  "$DIR/register.json"           # after the user edits
python3 "$BL/scripts/assumption_register.py" promote "$DIR/register.json" --workdir "$PWD"
```

`check` enforces what a cold reader needs: a `consequence` naming what breaks,
for whom and when; evidence pointing at a real path, selector, line or count;
at least two real options with exactly one marked as the default you already
applied. A row that cannot pass is deleted, not softened.

**The user rules by editing the register**, setting `rows[].decision.pick` to a
0-based index into that row's `options` and writing `rows[].decision.note`. Then
`read` reports it, leading with the overrides. **Treat every note as a standing
instruction, not a comment on that row** — in the reference register 8 of 14
rulings carried notes and several were policy for all future work.

**The one proactive behaviour is an offer, never a prompt.** Score unruled rows
`high`=2, `med`=1, `low`=0 and offer at 6; any row marked `escalate` offers
immediately regardless of score. `assumption_register.py offer <register>` exits
0 when it is worth one ignorable sentence and 1 when it is not. Never
`AskUserQuestion`, never mid-task, never twice for the same register.

**Tracking across repos reuses the existing decision store.** `promote` calls
`scripts/write_decision/__main__.py` — the same atomic writer
`auto-decision-capture` uses — landing rows in
`build-loop-memory/projects/<project>/decisions/` tagged `silent-assumption`. A
silent assumption is a decision with a subtype, not a new record type. Do not
build a second store.

Reference register, 20 rows with the user's 14 real rulings:
the consuming project's `.build-loop/decisions/<date>-<slug>/`.

## Memory retrieval — one path for every agent

Before investigating anything the team may already have decided, ask memory:

```bash
python3 scripts/blm.py find --query "<question in plain words>" --project <slug>
```

Hybrid keyword + vector, ranked, ~500 tokens, ~0.3s. Results are trust-labelled:
`✓` confirmed decision (cite it) and `?` unreviewed auto-capture (a lead —
verify against code/git/the user before relying on it, never present as
settled). `--tier curated` narrows to confirmed. Open only the evidence files
the results name; a search is ~500 tokens against ~27,000 for a decisions
folder. With no database configured it falls back to the local index and says
so — it never returns a silent empty result.

Do not improvise a retrieval path. `rg` is for exhaustive literal sweeps only.
Contract: `skills/build-loop/references/memory-retrieval-contract.md`.
