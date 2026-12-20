<!-- build-loop@tyroneross:canary:build-loop -->
<!-- canary-end -->
# Build Loop

A verified build workflow for AI coding agents.

**Build exceptional software that fulfills the user’s intent, with the speed, efficiency and engineering judgment of an outstanding development team.**

Choose the simplest workflow that covers the risk. Show one representative result early, keep reversible work moving and test the affected workflows together. At equal quality, improve delivery time, cost or effort.

[North Star](NORTH_STAR.md) · [Change history](docs/NORTH-STAR-HISTORY.md) · [Preferred process](docs/PREFERRED-PROCESS.md) · [Current capabilities](docs/PRODUCT-STATUS.md) · [Roadmap](ROADMAP.md)

[Product decisions](docs/DECISIONS.md) · [Integration evidence and open work](docs/plans/2026-12-19-local-main.md) · [How agents choose a workflow](skills/build-loop/references/workflow-selection.md)

[![License: Apache-2.0](https://img.shields.io/badge/License-Apache_2.0-blue.svg)](LICENSE)
[![npm](https://img.shields.io/npm/v/%40tyroneross%2Fbuild-loop)](https://www.npmjs.com/package/@tyroneross/build-loop)

[Choose the highest-return next step](skills/highest-roi/SKILL.md) when deciding where to invest. [Execution efficiency](docs/EXECUTION-EFFICIENCY.md) covers parallel checks, failure diagnosis and local measurements for Codex, Claude and Neon.

## Install

Claude Code:

```text
/plugin marketplace add tyroneross/build-loop
/plugin install build-loop@build-loop
```

Codex:

```bash
codex plugin marketplace add tyroneross/build-loop
codex plugin add build-loop@build-loop
```

Restart the host after installation or updates.

## Use

Claude Code:

```text
/build-loop:run add billing settings with tests
/build-loop:feedback describe what went wrong
```

Codex:

```text
$build-loop add billing settings with tests
$build-loop tests pass locally but fail in CI
```

Build Loop selects the smallest sufficient workflow: direct execution for bounded work, a fixed chain for known steps, or adaptive assessment, planning, execution, review, iteration, and learning when uncertainty or risk requires it. Every path, including the lightest, keeps a review-and-iterate cycle and required checks. It resumes relevant incomplete work automatically and preserves unrelated work before starting fresh.

### Get a second opinion

Ask Build Loop to “brainstorm options blind”, “pressure-test this architecture” or
“verify these results”. The default adaptive policy requests one independent
provider for a decision and two for major stakes or material disagreement.
For large plans the adaptive and panel policies request three model families
across at least two other providers. The host interprets your request and
supplies only authorized routes to the router.
Say “only review when I ask”, “use a panel”, “use Opus and Neon”, or “skip this
review”. [Choose when and how to review](skills/build-loop/references/decision-review.md).
The host needs an authorized route to each reviewer. A request alone never
counts as a completed review.

For a solo check, say “Lightweight review, local evidence only. Verify this claim against the attached data.” You can also brainstorm, pressure-test a proposal or look up a past decision. This [opt-in review](skills/build-loop/references/lightweight-review.md) leaves required independent checks in place.

**Find an earlier review.** Ask “What did the agents flag about offline search?”
or open `.build-loop/reviews/README.md` in the project. The [Agent Review
index](skills/build-loop/references/decision-review.md#agent-review-history)
links to the decision, findings, follow-up, exact revision and model results
for each run. History stays on this machine.

Workflow improvements must demonstrate user value against the same model using native tools. Evaluate result quality and user corrections alongside latency and token use; completing the workflow alone does not establish an improvement.

It asks for confirmation only before a `git push` or production release, an irreversible deletion, or a major user-impacting decision. You can let it push a repo without asking by setting `autonomy.autoPush: true` in `.build-loop/config.json`.

Codex runs Build Loop explicitly through its skill; this source package registers no automatic Codex hooks. Claude retains hook adapters with Rust paths for session startup, edit hints, tool tracing, and Bash supervision, plus Rust Stop context preflight. Existing installed caches and global hook settings require separate updates.

## npm fallback

Use npm only for an exact pin or a host without plugin marketplace support:

<!-- x-release-please-start-version -->
```bash
npm install -g @tyroneross/build-loop@0.48.0
build-loop-install --host all
```
<!-- x-release-please-end -->

Agents with local shell access can retain and verify build evidence across model providers using the [shared retention workflow](references/build-output-retention.md).

## Memory store and sandboxing

Durable memory (decisions, lessons, retrospectives) resolves through one function: `memory_store_root()`. Resolution order is `$BUILD_LOOP_MEMORY_STORE_ROOT` (aliases `$BUILD_LOOP_MEMORY_ROOT`, `$AGENT_MEMORY_ROOT`), else the existing `~/dev/git-folder/build-loop-memory` checkout if present, else `~/.build-loop-memory`.

Set `$BUILD_LOOP_MEMORY_STORE_ROOT` to a private directory per run or benchmark attempt — this is the sandbox mechanism, and it always wins even from a throwaway workdir.

Throwaway workdirs never write to the canonical store automatically: a run under an OS/CI temp directory, a benchmark harness run under `data/local/bench-runs/`, or a generic-named git repo (`ws`, `tmp`, `test`, `scratch`, ...) with no remote configured are all detected and redirected to `.build-loop/memory-sandbox/` inside that workdir. Setting `$BUILD_LOOP_MEMORY_DISABLE=1` forces the same redirect from anywhere. Every skipped canonical write is logged to `skipped.jsonl` in the sandbox; the build still completes.

## Reference

Surface counts in this release: 59 skills, 29 agents, and two Claude commands.

Groundwork exchange validates `.designdoc/build-request.json` and records verified implementation evidence in `.designdoc/implementation-map.json`.

Rally verifies nothing on its own. Hosts derive agent identity with `scripts/rally_point/actor_identity.py` before `rally enter --tool "$RALLY_TOOL"`.

- [Skill index](https://github.com/tyroneross/build-loop/blob/main/docs/SKILL-INDEX.md)
- [Architecture](https://github.com/tyroneross/build-loop/blob/main/architecture/README.md)
- [Changelog](https://github.com/tyroneross/build-loop/blob/main/CHANGELOG.md)

## License

Apache-2.0. See [LICENSE](LICENSE).
