---
name: build-loop
description: "The single Build Loop plugin entrypoint. Use when the user asks to run Build Loop or asks for the highest ROI next step or requests multi-step features, fixes, refactors, migrations, schema/API changes, debugging, optimization, research, repository maintenance, or closeout. Routes plain-language intent automatically without mode selection, including non-Git state isolation through the internal data-plane-worktrees workflow."
user-invocable: true
public-justification: "Codex has no commands surface, so a skill is the only way to expose an entrypoint on that host. This wrapper IS the Codex equivalent of /build-loop:run — it is the single public entrypoint, not one of many. The Claude-side skills stay hidden because Claude has commands/run.md to carry that role. Do not add a Claude-side twin of this file."
---

<!-- SPDX-FileCopyrightText: 2025-2026 Tyrone Ross, Jr <46267523+tyroneross@users.noreply.github.com> | SPDX-License-Identifier: Apache-2.0 -->

# Build Loop

Before building any new capability, run `python3 scripts/reuse_plan.py "<goal>" --repo <target>` from the plugin root. Read candidate implementations and consumers, including adjacent packages, before deciding. Follow the Reuse assessment contract in `skills/build-loop/references/phase-2-plan.md` even for direct work. Run the plan verifier with `--require-reuse` for new code. Keep the shared runtime independent of optional modules and test removal.

This is the only public Codex entrypoint. Route the user's plain-language goal
through the canonical workflow without asking them to choose a mode or helper.

Only for an explicit “lightweight review” (solo, local evidence only), check `../../skills/build-loop/references/lightweight-review.md` first. If missing or ineligible, continue below.

Scope check first: read `../../skills/build-loop/references/workflow-selection.md` relative to this file. Preserve intent, resume obligations, and required repository checks; select direct work, a fixed chain, or adaptive orchestration. File count alone does not require the full loop.

If the selector cannot be read, load the canonical skill and use adaptive orchestration without retrying the selector. Report the missing selector; do not improvise a lighter path.

Automatically delegate required independent reviews and useful bounded work without asking for permission. Honor explicit solo requests and host restrictions. Keep the original scope, approval limits and ownership rules.

Higher-priority instructions and required repository checks still apply.

Apply the selector’s project evidence step on direct and fixed-chain work before acting. Follow the selected path. For adaptive orchestration, specialist intent routing,
resume, or a requirement that needs the full protocol, load the canonical workflow:

```text
../../skills/build-loop/SKILL.md
```

On Codex, `CLAUDE_PLUGIN_ROOT` may be unset. Resolve the plugin root as the
directory two levels above this loaded `SKILL.md`, then substitute that
absolute path for `${CLAUDE_PLUGIN_ROOT}` in canonical shell examples. Do not
run those examples with an empty variable; that silently points at `/scripts`.

For visible text or layout changes, use the canonical workflow's UI Container
Contract: measure the real parent, plan a constrained content case, and inspect
the rendered screenshot before claiming fit.

Use internal helper skills only through that workflow. Read their files
directly from `../../skills/` when the canonical workflow asks for them.

Pointers written as `references/<name>.md` inside `skills/build-loop/SKILL.md`
resolve relative to `skills/build-loop/` — read them at
`../../skills/build-loop/references/<name>.md`, falling back to the repo-root
`../../references/<name>.md` when the skill's own directory has no such file.

Confirmed findings within the authorized goal proceed automatically through repair and verification under the canonical workflow's Confirmed issues auto-repair rule. Do not stop at diagnosis or offer to fix it later. Explicit read-only/stop instructions still prevail.

## Completion gate

Before declaring a Codex Build Loop run complete:

- Integrate every validated run commit into the intended local target branch and
  rerun the canonical verifier on that exact target state.
- For every run-created branch or worktree that has been merged, load
  `../../references/phase-d-closeout.md` and close it with `collapse_run.py`
  using `--strict --merged-only --owner-released`.
- For each such collapsed worktree, require `strict_success: true`,
  `bundle_verified: true`, `errors: []`, an absent worktree path, and an absent
  temporary branch ref before saying "done." A run that creates no worktree or
  branch needs no collapse receipt.
- Report the run as partial when any branch or worktree remains open without an
  explicit retained disposition.
