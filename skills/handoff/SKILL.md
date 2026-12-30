---
name: handoff
description: "Compose a complete, durable build-loop handoff document from the current run state, and optionally launch a fresh session with it injected. Use when crossing a context boundary (context limit, planned restart, worktree GC). Triggers: 'hand off', 'handoff', 'new session', 'context limit', 'restart', 'fresh session', 'compose a handoff'."
user-invocable: false
---

<!-- SPDX-FileCopyrightText: 2025-2026 Tyrone Ross, Jr <46267523+tyroneross@users.noreply.github.com> | SPDX-License-Identifier: Apache-2.0 -->

# Build-Loop Handoff

Compose a complete, durable handoff document from the current build-loop run state,
then apply the automatic continuation policy in the verified task checkout.

## RossLabs project continuity

Every work transfer includes the full project record. Before handing off, refresh private `continuity.md` beside the session or run handoff. Preserve the original plan and purpose, changes and reasons, creative and technical decisions, constraints, dated evidence, completed and in-flight work, unstarted priorities, unknowns and why, and the next authorized action with checks and stop conditions. Separate validation, commit, push and deployment. Exclude secrets.

Link the exact record and SHA-256 in the short packet or use Bookmark's paired seal. Use the verified parent record plus a scoped update for worker returns. When storage differs, include the authorized content inline or use an accessible private copy. Never publish it automatically. The receiver verifies both records and current ownership before acting. Mark missing or mismatched context incomplete. Never substitute a different session.

For Build Loop, pass `--continuity "/absolute/path/to/continuity.md" --require-continuity` to every `scripts/handoff` transfer, preferably with the sealed copy from Bookmark kickoff. The composer can also locate the current Codex or Claude session draft under `.bookmark/sessions/<id>/`. Without a companion the default output is an incomplete draft. Keep both files accessible after worktree cleanup.

## When to use

- Context window approaching limit mid-build.
- Planned restart at a session boundary (e.g. deploying a plugin update requires a restart).
- A worktree about to be GC'd — extract state before the folder disappears.
- Handing off work to a peer agent or co-developer.

## The seven content classes a handoff must carry

Derived empirically (2026-07-26): a generated handoff was cold-read by fresh agents at
three model tiers, scored, repaired, and re-tested. Every failure fell into one of seven
classes. A handoff missing any one of them produces an agent that can *restate* the work
but cannot *act* on it. Ranked by how much damage the omission causes.

| # | Class | The question it answers | Failure when missing |
|---|-------|------------------------|----------------------|
| 1 | **Orientation** | What is this product, for whom, on what stack? | Reviewer inferred "Apple app" only from `xcodebuild` in a gotcha. Everything downstream is guesswork. |
| 2 | **Constraints / non-goals** | What must I NOT do? | The single most-cited gap. This is the class truncation kills first, because non-goals sit at the END of an intent file. |
| 3 | **Landmines** | What will bite me on my FIRST action? | Stale run-id markers, set push-holds, emptied state blocks. Each fires before any real work begins. |
| 4 | **Authorization** | Am I allowed to just start? | Absent this, an agent picks the most visible queue item — which may be another run's unpaid audit debt. |
| 5 | **Verification recipe** | How do I build/test, and what must I never run? | Without it an agent reaches for the obvious tool and gets a false green. |
| 6 | **Open decisions** | What is genuinely undecided, who owns it, what decides it? | A dangling "may have been wrong" with no owner and no criterion is unresolvable by the next agent. |
| 7 | **Provenance** | How trustworthy is this record itself? | A reconstructed or overridden record read as ground truth is worse than no record. |

Two cross-cutting rules learned the same way:

- **Never truncate a class-2 or class-6 section.** Both live at the end of their source
  files, so any line cap removes exactly the text that carries the constraint.
- **Counts are claims.** A queue count that silently caps (or counts a derived `INDEX.md`
  instead of `items/`) understates open work. Titles alone are not enough either — carry
  the frontmatter fields that decide whether an item is safe to pick up
  (`status`, `classify`, `judgment_verdict`, `owed_layers`, `blocked_by`).

## Recall and confidence are different failures with different fixes

This is the finding that mattered most, and it is not obvious: **an agent can score full
marks on recall and still refuse to act.**

Measured on one document across four rounds. Haiku answered 10/10 factual questions
correctly while rating its own confidence **2/5** — it had every fact and would not touch
the repo. Adding more facts would not have helped, because facts were never the gap.

| Failure | Caused by | Symptom | Fix |
|---|---|---|---|
| **Recall** | Omission — truncation, silent caps, missing orientation | "NOT IN DOC", wrong counts, guessing the tech stack | Put the content in (classes 1–5) |
| **Confidence** | Unresolved implication — a flag with no interpretation | Correct answers, low self-rating, "I'd have to read the code first" | State what each flag *means for the reader* (classes 6–7) |

Concretely, what moved Haiku from 2/5 to 5/5 was not new information. It was:

- Queue items carrying `judgment_verdict` / `classify` / `owed_layers`, so "Judgment owed —
  bl-…-codex-299759" became something a reader could triage instead of fear.
- The open decision gaining an **owner** and a **criterion for deciding**, so it read as
  assigned rather than abandoned.
- The override gaining an explicit **cost** ("runs zero tests") and **bound** (what it does
  and does not invalidate), so it read as disclosed rather than alarming.

**Rule: every warning in a handoff must carry its own interpretation.** A flag without a
"so what" transfers anxiety, not information — and a cautious reader responds by doing
nothing, which is the exact outcome the handoff exists to prevent.

## How to test a handoff (the cold-read protocol)

Do not self-assess a handoff. Dispatch a fresh agent whose ONLY artifact is the document
path, tell it to open nothing else, and score it. Brief it and the test is worthless.

Run the same fixed question set at **two model tiers**, because they detect different
defects:

| Tier | Detects | Why |
|---|---|---|
| **Weakest available** (Haiku) | Unresolved implications | It will not infer past an ambiguity; low confidence with correct answers pinpoints class 6/7 gaps |
| **Strongest available** (Opus) | Internal contradictions | It cross-references sections and finds claims that cannot both be true |

Ask for `CONFIDENCE (1-5)`, `GAPS`, and `CONTRADICTIONS` explicitly, and instruct the
agent to answer "NOT IN DOC" rather than guess — otherwise general knowledge silently
fills holes and the doc scores better than it deserves. Tell it to be harsh; a comfortable
review is a useless one.

Question set that surfaced every defect found (adapt the nouns, keep the shapes): what is
this product and for whom · what platforms and storage · what was just done and is it
finished · what builds/tests it and what must you never run · what is <the largest open
item> and is it done · name three forbidden things · how many queue items and which are
audit debt · did this ship through a normal gate · what decision is owed, who owns it,
what decides it · which field proves no new run started and which must you not read · why
is this record untrustworthy · what is the trap when searching for callers · are you
authorized to start · what must you run after adding a file · who wrote this record and
when relative to the work.

**Expect the strong tier to challenge your evidence, not just your prose.** On the final
round Opus accepted every fact and still flagged that a "three platforms build clean"
claim was overstated — the third platform's target excluded the directory the changed
files lived in, so its green proved the change could not break it, not that it was
verified. That correction came from the review, not from the author.

## What it composes

Nine fixed sections (always the same order; absent data renders as "n/a"):

| # | Section | Source |
|---|---------|--------|
| 1 | North Star (intent) — incl. Orientation + glossary | `.build-loop/intent.md` (inlined WHOLE) |
| 2 | Current Goal — incl. open decisions | `.build-loop/goal.md` (inlined WHOLE) |
| 3 | Phase + Live Checklist | `.build-loop/state.json` (execution + runs[]) |
| 4 | Git State | `git status` + `git log` (working-tree listing capped — see below) |
| 5 | Queues | `followup/`, `backlog/`, `ux-queue/`, `issues/` |
| 6 | Gotchas / Lessons | `.build-loop/feedback.md` |
| 7 | Last Run Summary | `state.json.runs[-1]` |
| 8 | Landmines | detected (stale `.current-run-id`, `.push-hold`, crash marker, …) |
| 9 | Resume Instructions | generated (workdir, phase context) |

### §4 working-tree listing is capped at 40 paths

Above 40 dirty files, §4 lists the paths in the **smallest** top-level groups and
collapses the rest into a count-by-top-level-path table, then prints a
`git add -A` warning. Reproduced 2026-07-25 on atomize-ai: ~2,981 pre-existing
dirty tooling files (`.navgator/`, `.build-loop/`, `.bookmark/`, `.rally/`) made §4
2,999 of the document's 3,214 lines — 93% — burying North Star, Goal, Landmines,
and Resume Instructions past 3,000 lines of cache paths. A handoff exists for when
context is scarce, so paying 3,000 lines for it inverts the tool's purpose.

The cap is on **enumeration only**: every dirty file is still counted in the table.
Smallest-group-first is what keeps it useful — `git status` sorts by path, so a
head-40 would have emitted 40 `.bookmark/` cache paths and cut every source edit.

`--full-git` restores the raw per-file listing when it is genuinely wanted.

## Merge and integration handoffs: every path gets a default action

Measured 2026-09-14 (rosslabs site-sync merge): the receiving agent merged correctly, then
stopped with three questions the author could have answered: which of five prototype versions
to publish, which version was canonical, and whether dated planning docs belonged on main.
The handoff had written "ask the owner" and "default bring over" in the same table, and quoted
"21 extra commits" where the receiver measured 65. It named the gaps itself: no per-path
disposition, no canonical-version line, no production URLs, no single question with a
default, no re-measure command, no working preview links.

When the handoff's job is to merge, cherry-pick, or deploy, add a **Disposition** section.
Each rule is checkable against the document:

1. **If** a path group is not already on the target branch, **then** its row carries exactly
   one action, `include`, `exclude`, or `follow-up`, plus the command that performs it.
   "Ask <owner>" is not an action. Write the default, and move the owner's choice to rule 4.
2. **If** several versions of one artifact exist, **then** state the canonical one in one
   sentence: "v7 is current; v3 to v6 are historical and excluded."
3. **If** an included path ships to users (`public/`, routed pages), **then** list the
   production URL it creates.
4. **If** an owner decision remains, **then** ask exactly one question, state what happens
   if it goes unanswered, and place it at the step where the receiver needs it.
5. **If** the handoff quotes a count (commits ahead, rows, files), **then** give the total,
   the two refs, the commit it was measured at, and the command that re-measures it, e.g.
   `git rev-list --count origin/main..main`. The receiver trusts the command, not the number.
6. **If** an artifact is meant to be viewed, **then** give a URL you loaded with its assets
   returning 200, or a screenshot path. A page served from the wrong root renders unstyled.
7. **If** you claim work is or is not merged, **then** compare file contents at the branch
   tips. `git cherry` reports content that arrived through a conflict-resolved merge as
   unmerged.

Row shape:

| Path group | Action | Why | Command or URL |
|---|---|---|---|
| `.designdoc/home/decisions.json` | include | only committed decision record | `git checkout decisions/home -- .designdoc/home/decisions.json` |
| `public/stories/v3`..`v6` | exclude | historical; v7 is canonical and already live | n/a |

Wrong, because the receiver has no default and must stop:

| Path group | Action |
|---|---|
| `public/stories/v3`..`v6` | ask the owner before adding; public/ ships |

## Delivery is not the same as writing it

A handoff that exists only on disk has not been handed off. Two things are required
every time, and neither is optional because the file was committed.

**1. State the absolute path in the reply.** Not "handoff written", not a repo-relative
path. The person picking this up is in a different terminal, often a different repo, and
frequently is not a person. Print the full path:

```
/Users/<user>/dev/git-folder/<repo>/HANDOFF.md
```

**2. Post it to Rally Point.** A handoff invisible to the coordination substrate cannot be
picked up by a peer agent, which is the case it most exists for.

```bash
ls "<absolute path>"   # the path must exist NOW: a worktree path until the branch is merged
rally say handoff --tool "<your-tool-id>" --target "<receiver tool id>" \
  --subject "handoff: <one line, what state the work is in>" \
  --evidence "file:<absolute path>" --json
```

`fact` is not a valid kind (`rally say --help` lists them); a `fact` post fails and the
handoff is never delivered. If the receiver's tool id is unknown, post `artifact` with the
same evidence instead, and tell the receiver its acknowledgement path:
`rally say receipt --ref <event id>`, then `rally say handoff --handoff-state accepted --ref <event id>`.

The same applies to a retrospective. Those land in the memory store rather than the repo,
so they are unfindable from the working directory unless the path is stated.

**Why this is a rule and not a preference.** The seven content classes below exist so a
cold reader can resume without the author. All of that work is wasted if the reader cannot
locate the document. The most common failure is not a thin handoff; it is a good handoff
nobody found.

## Compose and transfer

Refresh the private companion first. Include the run ID, exact worktree, active writers, pending reviews, baseline and current branch heads and the checks required to accept the next change. Preserve the full original plan and the reasons for any changes. Prefer a stable private storage location if the checkout will be removed. Confirm both files will survive cleanup.

```sh
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/handoff" --workdir "$PWD" --continuity "$CONTINUITY_PATH" --require-continuity --output "$RUN_HANDOFF_PATH"
```

Use separate absolute paths for the full record and the output. Console and JSON previews can report incomplete context. File output requires a valid companion. Use `--full-git` to expand the working-tree listing. Keep this output private unless sharing it was specifically authorized. Link the generated run report from the short Bookmark handoff before sealing both files. Verify the project, source session and receiver access to all three artifacts before transfer.

## Automatic continuation

For an authorized session handoff, continue without asking for another prompt. Save and seal both files in the exact task checkout. Respect save-only requests, disabled handoffs and existing successors. A snapshot, worker return or review alone never triggers a launch.

Prefer the host's verified in-place fresh session when it can safely clear the right conversation and restore both files. Otherwise create one fresh same-provider session with the verified kickoff, preserving model and working directory. In Codex Desktop use the native new-thread tool when authorized. In a CLI use `bookmark handoff transfer --session SOURCE_ID --provider PROVIDER` (codex, claude, cursor, muse, antigravity or gemini). Use the source session ID, never the newest session. Easy Terminal owns panes where it drives handoffs. Do not type reset commands into an active editor.

Record the new identity. Verify receiver pickup and the first authorized step separately. Never retry uncertain delivery, launch a duplicate, change providers silently or close a predecessor on a launch receipt. A reset replaces the prior context, so use a separate successor if independent predecessor review is required.

The composer is independent of the host. It uses only Python's standard library. The host handles the transition after verification. Test composition with `python3 -m pytest scripts/handoff/test_handoff.py`.
