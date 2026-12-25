<!-- SPDX-FileCopyrightText: 2025-2026 Tyrone Ross, Jr <46267523+tyroneross@users.noreply.github.com> | SPDX-License-Identifier: Apache-2.0 -->

# Idle next move

When a Claude Code session has been idle for five minutes with nothing running, Build Loop can wake it to start the highest-return ready work in fresh subagents. It is off by default. A user turns it on per repository.

## Flow

1. The Stop hook runs `scripts/idle_watch.py wait`. It exits 0 at once unless the repository opted in and nothing is running.
2. After the idle period it checks again. If the session is still idle it exits 2 with a short instruction on stderr, which wakes the session.
3. The session runs `scripts/idle_wave.py candidates`, picks work with the `highest-roi` skill, and names the files each task alone will change.
4. `scripts/idle_wave.py prepare` rejects overlapping tasks, reserves workers against host load, and writes one brief per admitted task.
5. The session launches one background subagent per brief, each in its own worktree. It launches every task `prepare` admits, all in one message. The brief already contains the `git worktree add` command, so do not also request worktree isolation.
6. When every worker has reported, the session checks each branch, runs `scripts/idle_wave.py finish --wave <id> --results <json>` and tells the user what is ready to review, by branch. It closes a backlog item only after its result is verified and merged by the user.

A task tried in a wave is not offered again until its item file is edited. A task running in another session's wave is not offered.

The supervisor starts a wave with at most four workers, and with one when CPU load is high. `prepare` returns the remaining tasks as `deferred`; they are offered again at the next wake.

## Settings

`.build-loop/config.json`, key `autonomy.idleNextMove`:

| Key | Default | Meaning |
|---|---|---|
| `enabled` | `false` | Only the JSON value `true` turns it on |
| `idleSeconds` | `300` | Allowed 60 to 3000 |
| `maxWaves` | `3` | Waves started without hearing from the user, 1 to 100 |
| `taskMinutes` | `45` | Time limit written into each brief, 5 to 55 |
| `sharedCapacity` | half the CPU cores, 1 to 20 | Ceiling passed to `reserve_fanout` |

An invalid value turns the feature off with a stated reason. `.build-loop/halt` stops it, as does `sessionPrefs.continueFromQueues` set to `never` or `ask`.

## State contract

`.build-loop/idle/<session>.json`, where `<session>` is the session id with every character outside `[A-Za-z0-9_.-]` replaced by `-`. Writes are atomic and made under `LockedFile`.

```json
{"schema_version": 1, "session_id": "", "timer_id": "", "waves": 0, "last_user_at": null,
 "last_fired_at": null, "fired_waves": null, "active_wave": null}
```

`idle_watch.py` owns `timer_id`, `last_user_at`, `last_fired_at`, `fired_waves` and the reset of `waves`. `idle_wave.py` owns `active_wave` and adds one to `waves` in a successful `prepare`. Each keeps fields it does not own. `idle_watch.py` exports the shared helpers: `load_settings(workdir)`, `read_session(workdir, session_id)` and `update_session(workdir, session_id, change)`, where `change` is a function that receives the state dict and returns the new one.

`fired_waves` holds the value of `waves` at the last wake. If that wake started no wave, the session is not woken again until the user speaks.

Wakes, finished tasks and worker reports also reach the UserPromptSubmit hook. Those cancel the timer but never reset `waves`.

## Host load

The timer and `prepare` both ask the autonomy supervisor for room, with `execution_location` set to `cloud` because subagents run on the provider. When CPU load is the only pressure it admits one worker. Any other pressure, such as low memory or disk space, postpones the wake for up to 55 minutes after the session went idle.

## Limits on the work

Workers commit to their own local branch. They never push, merge, deploy, publish, delete user data, message anyone, change shared configuration or start further agents. Work classified DECISION or PRODUCTION is never a candidate. A worker that needs one of these stops and reports it.
