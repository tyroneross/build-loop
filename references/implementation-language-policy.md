# Implementation language policy

<!-- CONFIG: v1.0 | T1/T2 | agent (reference, loaded at Plan and by plan-critic) | Instructional | SCORE: 22/25 [A:4|C:5|Cs:5|D:4|Cp:4] -->

Owner rule, set 2026-12-14: code that is long-lived, on a runtime hot path, or a
persistent-state writer on a latency-sensitive path is written in Rust. This file
turns that rule into a test a planner applies and a reviewer can check.

## When to read this

Read it at Plan whenever the plan adds or rewrites code that a machine runs without
a person or agent choosing to run it: a hook, daemon, server, broker, watcher,
scheduler job, or a library those call. Skip it for prompts, docs and tests.

## Classify each new or rewritten unit

Answer three questions per unit (one process entry point or one library):

1. **Long-lived?** The process outlives one command: a launchd/systemd job with
   KeepAlive, an MCP or HTTP server, a broker, a watcher, a queue worker.
2. **Hot path?** The code runs once per tool call, per prompt, per turn or per
   request, and something waits on it. Hooks registered on `PreToolUse`,
   `PostToolUse`, `UserPromptSubmit`, `SessionStart` and `Stop` count.
3. **Persistent writer under a deadline?** The code writes state that later runs
   read (ledger, index, state file, cache) and runs inside question 1 or 2, or
   holds a lock another process waits on.

Any yes: **Rust is required.** All no: use the repository's existing language.

## Exemptions

A unit that answers yes may stay out of Rust only for one of these reasons:
(Owner approved this list on 2026-12-14.)

- **One-shot gate.** An agent invokes it a few times per build and reads its exit
  code (`plan_verify.py`, a closeout lint). Startup cost is paid a handful of times.
- **Platform-bound.** The platform dictates the language: SwiftUI/AppKit, a browser
  frontend, a host's plugin manifest format.
- **Library-bound.** The work is a call into a library with no verified Rust
  equivalent (an ML model runtime, a vendor SDK). Verify from current docs before
  claiming this; "probably no Rust crate" is not a verification.
- **Fallback path.** The non-Rust code runs only when the native binary is absent
  or stale, and a parity test pins the two together.

Async hooks whose result nothing waits on still count as hot path when they fire
per tool call: they compete for the same CPU.

## Budgets that make "latency-sensitive" checkable

Measure with at least 7 runs and report the median.

| Path | Budget |
|---|---|
| Per-tool-call hook, blocking | 25 ms |
| Per-turn or per-prompt hook | 100 ms |
| Session start | 500 ms |
| Daemon or server request, local | 50 ms excluding model inference |

A Python process costs about 40 ms before its first line runs on the owner's
machine (measured 2026-12-14), so no Python hook can meet the 25 ms budget.

## What the plan must contain

For any plan with a classified unit, add this section outside code fences:

## Implementation language
- Unit: `<path or crate>` and what starts it.
- Class: long-lived, hot path, persistent writer, or none, with the registration
  or launch config that proves it.
- Language: Rust, or the exemption name and its evidence.
- Budget: the row above and the command that measures it.
- Parity: for a port, the test that proves the Rust and prior behaviour agree, and
  when the prior implementation is deleted or demoted to fallback.

## Porting existing code

Port behaviour, not structure. Keep the prior implementation as the fallback until a
parity test passes on real captured inputs, then demote or delete it in the same
change. A port that leaves two live implementations with no parity test is not done.

## Waiver

A yes with no exemption needs the owner's decision. Record it in the plan as:

`Language waiver: <unit> stays in <language> until <date or condition> because <reason>. Owner approved: <date>.`

No date or condition means no waiver. plan-critic reports a classified unit with
neither Rust, an exemption with evidence, nor a waiver as a WARN finding.

## Acceptance

- Every classified unit in the plan has the section above.
- Each Rust unit has a measured median inside its budget, taken on the installed
  binary and not on a debug build.
- Each exemption cites its evidence (a registration line, a docs URL, a parity test).
