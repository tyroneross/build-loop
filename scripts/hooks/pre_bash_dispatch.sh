#!/usr/bin/env bash
# SPDX-FileCopyrightText: 2025-2026 Tyrone Ross, Jr <46267523+tyroneross@users.noreply.github.com>
# SPDX-License-Identifier: Apache-2.0
# PreToolUse:Bash dispatcher — single entry that replaces the 3-hook chain.
#
# WHY: the old hooks.json chained THREE PreToolUse Bash hooks. Every Bash
# command paid for:
#   - pre_bash_autonomy.sh        (spawns python3 ×2 to parse the event)
#   - pre_bash_dependency_cooldown.sh (spawns python3 ×2 + an npx tsx lookup)
#   - audit_before_commit.py      (spawns python3, imports sqlite3/subprocess,
#                                   then self-filters to commits AFTER startup)
# That is up to 5 python interpreter spawns per Bash call, including a 515-LOC
# commit auditor that only does work on `git commit`.
#
# This dispatcher extracts CMD/CWD ONCE in shell, applies the build-loop scope
# guard ONCE, then a `case "$CMD"` pre-filter spawns each sub-gate ONLY when its
# command class is present:
#   - autonomy gate: always (it is the policy classifier)
#   - dependency cooldown: only when CMD installs/adds packages
#   - commit auditor: only when CMD contains `commit`
#
# Envelopes are merged by permissionDecision precedence: deny > ask > allow (allow emitted as {}).
#
# The commit auditor preserves exit 2 for its deliberate block. Other decisions
# use the JSON envelope. Whole-invocation failure denies with a retry instruction;
# each existing sub-gate below retains its own policy and failure behavior.

set -euo pipefail

# Host cancellation discards every gate result. Finish before its 20s deadline
# and deny this attempt with a retry instruction if required checks cannot finish.
_DISPATCH_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# Native supervision keeps this dispatcher as the only policy authority.
# An internal child skips this guard and the legacy Perl supervisor together.
_NATIVE_ROOT="$_DISPATCH_DIR/../.."
if [ "${BUILD_LOOP_NATIVE_HOOKS:-}" != off ] \
    && [ "${BUILD_LOOP_BOUNDED_HOOK_CHILD:-}" != "$0" ] \
    && [ -x "$_NATIVE_ROOT/bin/native/bl" ] \
    && { read -r BL_BUILT_DIGEST < "$_NATIVE_ROOT/bin/native/bl.sources"; } 2>/dev/null \
    && { read -r BL_TREE_DIGEST < "$_NATIVE_ROOT/bin/native/sources.current"; } 2>/dev/null \
    && [ -n "$BL_TREE_DIGEST" ] && [ "$BL_BUILT_DIGEST" = "$BL_TREE_DIGEST" ]; then
    # Hosts cancel the registered shell PID, not necessarily its children.
    # Install before spawn; a signal before PID assignment is forwarded below.
    _NATIVE_PID=""
    _NATIVE_CANCELLED=0
    trap '_NATIVE_CANCELLED=1; _NATIVE_WAIT_INTERRUPTED=1; if [ -n "$_NATIVE_PID" ]; then kill -TERM "$_NATIVE_PID" 2>/dev/null || :; fi' HUP INT TERM
    BUILD_LOOP_PRE_BASH_SHELL="$BASH" BUILD_LOOP_PRE_BASH_PARENT_PID="$PPID" \
        "$_NATIVE_ROOT/bin/native/bl" hook pre-bash "$@" <&0 &
    _NATIVE_PID=$!
    if [ "$_NATIVE_CANCELLED" = 1 ]; then kill -TERM "$_NATIVE_PID" 2>/dev/null || :; fi
    # A trapped signal interrupts wait before the native child's cleanup ends.
    # Wait again until it is reaped; preserve its deliberate exit-2 denial.
    _NATIVE_RC=0
    while :; do
        _NATIVE_WAIT_INTERRUPTED=0
        _NATIVE_RC=0
        wait "$_NATIVE_PID" || _NATIVE_RC=$?
        # Completed wait (including 127) is authoritative; a reused PID is not.
        if [ "$_NATIVE_RC" -le 128 ] || [ "$_NATIVE_WAIT_INTERRUPTED" = 0 ]; then break; fi
    done
    trap - HUP INT TERM
    if [ "$_NATIVE_CANCELLED" = 1 ]; then exit 0; fi
    case "$_NATIVE_RC" in 75|126|127) ;; *) exit "$_NATIVE_RC" ;; esac
fi
. "$_DISPATCH_DIR/../../hooks/_bounded_hook.sh"
bl_bound_hook "${BUILD_LOOP_BASH_DEADLINE_MS:-18000}" 18000 gate "$BASH" "$0" "$@"

INPUT=$(cat)
# App-launched hosts may omit HOME. Resolve only this hook's home comparisons
# through Bash's passwd-backed tilde expansion; do not rewrite the host env.
_BL_HOME="${HOME-}"
if [ "${HOME+x}" != x ]; then
    _BL_HOME=~
    if [ "$_BL_HOME" = '~' ]; then exit 1; fi
fi

# Plugin root, resolved BEFORE the kill switch because the kill-switch path
# needs it to write its mark. Pure shell, no subprocess, so the switch's
# "do no work" property survives. (It used to be defined ~230 lines below;
# referencing it up here under `set -u` aborted the hook — caught by an
# end-to-end run, not by any unit test, because the hook still fail-opened to
# `{}` and exit 0 exactly like a healthy no-op.)
PLUGIN_ROOT="${CLAUDE_PLUGIN_ROOT:-}"
if [ -z "$PLUGIN_ROOT" ]; then
    SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
    PLUGIN_ROOT="$(dirname "$(dirname "$SCRIPT_DIR")")"
fi

# Owner credential policy is independent of repository opt-in and convenience
# kill switches. It never reads secret values or invokes a credential helper.
#
# pre_bash_fastpath.py `head` runs credential_policy.py's main() and the command/cwd
# extraction in ONE interpreter. Framing: line 1 = credential exit status (0 ok,
# 1 failed); line 2 = its stdout; line 3 = empty, or the `gates` output below with
# its lines joined by U+001F (head ran that stage too; see _gates_in_head); the
# rest = the extraction (cwd, then the command). Gate modules load from $PLUGIN_ROOT.
_FASTPATH="$_DISPATCH_DIR/pre_bash_fastpath.py"
_HEAD=$(printf '%s' "$INPUT" | BL_PLUGIN_ROOT="$PLUGIN_ROOT" python3 "$_FASTPATH" head 2>/dev/null) || _HEAD=""
_CRED_RC=${_HEAD%%$'\n'*}
_HEAD_REST=""
case "$_HEAD" in *$'\n'*) _HEAD_REST=${_HEAD#*$'\n'} ;; esac
if [ "$_CRED_RC" != "0" ]; then
    printf '%s' '{"hookSpecificOutput":{"hookEventName":"PreToolUse","permissionDecision":"deny","permissionDecisionReason":"Credential policy could not be checked. Use the designated Secrets Vault or an authorized service connection; do not attempt Keychain access."}}'
    exit 0
fi
_CREDENTIAL_OUT=${_HEAD_REST%%$'\n'*}
_PARSED=""
case "$_HEAD_REST" in *$'\n'*) _PARSED=${_HEAD_REST#*$'\n'} ;; esac
_EARLY_GATES=${_PARSED%%$'\n'*}
case "$_PARSED" in *$'\n'*) _PARSED=${_PARSED#*$'\n'} ;; *) _PARSED="" ;; esac
case "$_CREDENTIAL_OUT" in
    *'"permissionDecision": "deny"'*|*'"permissionDecision":"deny"'*)
        printf '%s' "$_CREDENTIAL_OUT"
        exit 0
        ;;
esac

# Honor the global kill switch before doing any work.
#
# ONE exception, and it is contractual: the cli-dispatch-consent gate is allowed
# to be bypassed, but not SILENTLY (references/cli-dispatch-consent-contract.md,
# "Kill switch" — "Every dispatch that proceeds with the switch off MUST append a
# kill_switch_used entry to the chain"). The switch stays, because a gate with no
# escape hatch gets disabled forever; what changes is that the escape leaves a
# mark.
#
# Cost discipline: a cheap substring test on the RAW event gates the spawn, so a
# hooks-off shell pays nothing unless the command even mentions a vendor binary.
# The spawned helper then does the precise leading-token check itself and appends
# nothing when the mention is not an invocation.
if [ "${BUILD_LOOP_HOOKS:-}" = "off" ]; then
    case "$INPUT" in
        *codex*|*claude*|*cursor-agent*|*ollama*)
            printf '%s' "$INPUT" | python3 "$PLUGIN_ROOT/scripts/cli_dispatch_consent.py" \
                --note-kill-switch --from-event >/dev/null 2>&1 || true
            ;;
    esac
    printf '{}'
    exit 0
fi

# From `head`'s extraction: cwd is line 1, the command (newlines already `;`) the rest.
CWD=${_PARSED%%$'\n'*}
CMD=""
case "$_PARSED" in *$'\n'*) CMD=${_PARSED#*$'\n'} ;; esac

# No command — pass through silently.
if [ -z "$CMD" ]; then
    printf '{}'
    exit 0
fi

# ── Worktree-removal guard ───────────────────────────────────────────────────
# Runs BEFORE the build-loop scope guard, like the privileged gate: deleting a
# worktree destroys its git-IGNORED state (.build-loop/, .bookmark/, .ibr/) in
# ANY repository, opted in or not. Named failure (2026-10-23): 83 Easy Terminal
# worktrees removed after a `git status -uall` check that never lists ignored
# files; 55 lost unrecoverable state. The gate denies until
# scripts/worktree_archive.py has receipted the exact path at its current HEAD
# within 30 minutes, and the deny reason names that command.
# The `case` is a cheap pre-filter so ordinary commands spawn nothing; the
# Python side does the exact parse. It matches on the command with quotes and
# backslashes removed, so `"rm"`, `r\m` and `re"move"` still reach the guard;
# a false positive costs one Python start. A warning (git error, unresolvable
# target) is carried to the final envelope as a systemMessage, never a deny.
_WT_SYSMSG=""
_PUSH_SYSMSG=""
_WT_Q="'"
_WT_N="${CMD//\"/}"
_WT_N="${_WT_N//$_WT_Q/}"
_WT_N="${_WT_N//\\/}"
case "$_WT_N" in
    *worktree*|*rm|*rm[[:space:]\;\|\&\)]*|*trash*|*safe-del*|*-delete*|*xargs*)
        _EARLY_GATES=""  # a sub-gate runs first: compute the gates after it
        _WT_GUARD="$PLUGIN_ROOT/scripts/hooks/worktree_removal_guard.py"
        if [ -f "$_WT_GUARD" ]; then
            _WT_OUT=$(printf '%s' "$INPUT" | python3 "$_WT_GUARD" 2>/dev/null) || _WT_OUT='{}'
            case "$_WT_OUT" in
                *'"permissionDecision": "deny"'*|*'"permissionDecision":"deny"'*)
                    printf '%s' "$_WT_OUT"
                    exit 0
                    ;;
                *'"systemMessage"'*)
                    _WT_SYSMSG="$_WT_OUT"
                    ;;
            esac
        fi
        ;;
esac
# Every allow exit below this point goes through _bl_pass so a guard warning
# stays visible even when a later scope check short-circuits.
_bl_pass() {
    if [ -n "$_WT_SYSMSG" ]; then printf '%s' "$_WT_SYSMSG"; else printf '{}'; fi
}

# ── Privileged-command gate ──────────────────────────────────────────────────
# Runs BEFORE the build-loop scope guard, and is the ONE gate here that does.
# Every other gate polices repository work, so confining it to opted-in repos is
# correct. An administrator-password dialog is not repository work: the same
# `sfltool dumpbtm` opens the same anonymous dialog from any directory, and a
# guard that let it through from an un-opted-in repo would be a silent hole in
# exactly the control this gate exists to provide.
#
# Confining it here is safe because the matcher is EXACT — the sub-gate resolves
# argv against scripts/privileged_commands.json, so `spctl -a` (unprivileged read)
# and `spctl --add` (root) get opposite answers. The `case` below is only a cheap
# pre-filter that decides whether to spawn at all; it deliberately over-matches
# and lets the sub-gate say no. The character class anchors each name to a
# command position (start, separator, or path), so prose and paths containing
# "security" or "sudo" do not pay for a spawn.
#
# Named failure it exists for (2026-08-20): one Codex turn ran `sfltool dumpbtm`
# twice, 14 seconds apart, producing two administrator-password dialogs that named
# only "sfltool" — no app, no repository, no reason. Three sessions reached for
# the same host fact inside 27 minutes with nothing coalescing them.
#
# A deny here is a REDIRECT, not a refusal: the reason carries the exact brokered
# command to re-issue. It short-circuits the remaining gates because deny already
# wins the merge — once the command is being rewritten, no other verdict matters.
case " $CMD" in
    *[\ \;\|\&\(/]sfltool*|*[\ \;\|\&\(/]sudo*|*[\ \;\|\&\(/]csrutil*|\
    *[\ \;\|\&\(/]spctl*|*[\ \;\|\&\(/]systemsetup*|*[\ \;\|\&\(/]authopen*|\
    *[\ \;\|\&\(/]nvram*|*[\ \;\|\&\(/]bputil*|*[\ \;\|\&\(/]kmutil*|\
    *[\ \;\|\&\(/]softwareupdate*|*[\ \;\|\&\(/]pmset*|*[\ \;\|\&\(/]dscl*|\
    *[\ \;\|\&\(/]launchctl*|*[\ \;\|\&\(/]installer*|*[\ \;\|\&\(/]security*|\
    *[\ \;\|\&\(/]dsenableroot*|*[\ \;\|\&\(/]tmutil*|*[\ \;\|\&\(/]fdesetup*|\
    *[\ \;\|\&\(/]diskutil*)
        _EARLY_GATES=""  # a sub-gate runs first: compute the gates after it
        _PRIV_ROOT="${CLAUDE_PLUGIN_ROOT:-}"
        if [ -z "$_PRIV_ROOT" ]; then
            _PRIV_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
            _PRIV_ROOT="$(dirname "$(dirname "$_PRIV_DIR")")"
        fi
        _PRIV_GATE="$_PRIV_ROOT/scripts/hooks/pre_bash_privileged.py"
        if [ -f "$_PRIV_GATE" ]; then
            _PRIV_OUT=$(printf '%s' "$INPUT" | python3 "$_PRIV_GATE" 2>/dev/null) || _PRIV_OUT='{}'
            case "$_PRIV_OUT" in
                *'"permissionDecision": "deny"'*|*'"permissionDecision":"deny"'*)
                    printf '%s' "$_PRIV_OUT"
                    exit 0
                    ;;
            esac
        fi
        ;;
esac

# ── Per-repo state resolution ────────────────────────────────────────────────
# Every `.build-loop/` read below resolves against the REPOSITORY THE COMMAND
# ACTS ON, never the session's working directory. The two differ routinely —
# `cd /other/repo && git push`, `git -C /other/repo push`, or a session parked in
# a subdirectory — and the difference used to be silent, because a config that
# does not exist at the guessed path reads as "no config".
#
# Named failure that earns this (2026-08-03): a vault push was gated on the
# SESSION repo's config instead of the vault's, so the vault's own
# securityScan.excludeGlobs were dropped and the push blocked on 2 HIGH / 40
# MEDIUM findings that all sat inside already-excluded paths. Re-running the
# scanner with those excludes returned exit 0. The same push then succeeded once
# the shell happened to sit in the vault — which makes the gate a property of
# where the shell is parked rather than of the repository, and teaches users to
# reach for BUILD_LOOP_HOOKS=off.

# Directory → the root of the repository that owns it. `.build-loop/` lives at
# the repo root, so a command run from a subdirectory must still find it. Falls
# back to the directory itself when it is not a work tree (the scanner tolerates
# a plain directory; never fail the hook over this).
_bl_repo_root() {
    local dir="$1" top=""
    if [ -z "$dir" ] || [ ! -d "$dir" ]; then
        printf '%s' "$dir"
        return 0
    fi
    top=$(git -C "$dir" rev-parse --show-toplevel 2>/dev/null || true)
    if [ -n "$top" ] && [ -d "$top" ]; then
        printf '%s' "$top"
    else
        printf '%s' "$dir"
    fi
}

# The directory the COMMAND operates on. Resolution order mirrors what git
# itself honours:
#   1. an explicit `git -C <path>`
#   2. a `cd <path>` leading the command
#   3. $CWD
# Relative candidates resolve against $CWD (the shell's directory), not the hook
# process's — the hook runs wherever Claude Code spawned it.
_bl_effective_dir() {
    local git_c cd_p cand
    git_c=$(printf '%s' "$CMD" | sed -n 's/.*git[[:space:]]\{1,\}-C[[:space:]]\{1,\}\([^[:space:];&|]\{1,\}\).*/\1/p' | head -1 || true)
    cd_p=$(printf '%s' "$CMD" | sed -n 's/^[[:space:]]*cd[[:space:]]\{1,\}\([^;&|]\{1,\}\).*/\1/p' | head -1 || true)
    cd_p=$(printf '%s' "$cd_p" | sed -e 's/[[:space:]]*$//' -e "s/[\"']//g" || true)
    for cand in "$git_c" "$cd_p"; do
        [ -n "$cand" ] || continue
        case "$cand" in
            "~"*) cand="$_BL_HOME${cand#\~}" ;;
            /*) : ;;
            *) cand="$CWD/$cand" ;;
        esac
        [ -d "$cand" ] || continue
        printf '%s' "$cand"
        return 0
    done
    printf '%s' "$CWD"
}

# securityScan.excludeGlobs from a repo's own config, one glob per line.
#
# Silence policy: a repo with NO config legitimately has no excludes, so a
# missing file stays a quiet no-op. A config that EXISTS but cannot be read is a
# different thing — its owner wrote dispositions the scan is about to ignore —
# so it says so on stderr. Silent degradation is precisely what let the
# wrong-directory read hide for as long as it did.
_bl_exclude_globs() {
    local cfg="$1" out="" rc=0
    [ -f "$cfg" ] || return 0
    out=$(python3 - "$cfg" <<'PY'
import json, sys

path = sys.argv[1]
try:
    with open(path, encoding="utf-8") as fh:
        data = json.load(fh)
    if not isinstance(data, dict):
        raise ValueError("top-level JSON is not an object")
    section = data.get("securityScan", {})
    if not isinstance(section, dict):
        raise ValueError("securityScan is not an object")
    globs = section.get("excludeGlobs", [])
    if not isinstance(globs, list):
        raise ValueError("securityScan.excludeGlobs is not a list")
except Exception as exc:
    print(f"[build-loop] {path}: {exc}", file=sys.stderr)
    sys.exit(3)
for g in globs:
    if isinstance(g, str) and g:
        print(g)
PY
) || rc=$?
    if [ "$rc" != "0" ]; then
        printf '[build-loop] security config exists at %s but could not be read — scanning WITHOUT its excludeGlobs.\n' "$cfg" >&2
        return 0
    fi
    printf '%s' "$out"
}

# Scope guard (mirrors the sub-hooks): only police Bash in build-loop projects.
# Empty/root/HOME cwd never enforces — HOME hosts ~/.build-loop/ (global memory
# + audit state), so a literal existence check there would arm the gate for
# every shell command run from the user's home directory.
if [ -z "$CWD" ] || [ "$CWD" = "/" ] || [ "$CWD" = "$_BL_HOME" ]; then
    _bl_pass
    exit 0
fi
# The opt-in marker lives at the REPO ROOT, so checking $CWD alone made
# enforcement depend on how deep in the tree the shell happened to sit: a session
# in `<repo>/.obsidian/plugins/<x>` escaped every gate in a repo that HAD opted
# in — accidental non-enforcement, not a security property. $CWD is checked
# first, so an in-root session (the common case) still costs no subprocess.
BL_SCOPE_ROOT="$CWD"
if [ ! -f "$CWD/.build-loop/state.json" ] && [ ! -f "$CWD/.build-loop/config.json" ]; then
    _EARLY_GATES=""  # git runs first: compute the gates after it
    BL_SCOPE_ROOT=$(_bl_repo_root "$CWD")
fi
if [ "$BL_SCOPE_ROOT" = "/" ] || [ "$BL_SCOPE_ROOT" = "$_BL_HOME" ]; then
    _bl_pass
    exit 0
fi
if [ ! -f "$BL_SCOPE_ROOT/.build-loop/state.json" ] && [ ! -f "$BL_SCOPE_ROOT/.build-loop/config.json" ]; then
    _bl_pass
    exit 0
fi

# Codex can display this advisory, but its hook contract cannot reliably deny a
# direct Bash command. The executable wrapper owns the exact-once guarantee by
# recording dispatch before the command can ask macOS for access.
case "$CMD" in
    *"sfltool dumpbtm"*)
        _EARLY_GATES=""  # stderr goes out first: compute the gates after it
        case "$CMD" in
            *"system_access_request.py"*) : ;;
            *) printf '[build-loop] This background-item inspection can ask macOS for system access. Use scripts/system_access_request.py so one request is explained and duplicate callers wait for its result.\n' >&2 ;;
        esac
        ;;
esac

# Resolve plugin root for locating sub-scripts.

# ── Unbounded-load gate ──────────────────────────────────────────────────────
# Reject exact executable forms of ad-hoc infinite CPU probes. The checked-in
# supervisor is the only supported synthetic-load owner because it gives every
# worker a deadline, stable title, and verified cleanup receipt.
_LOAD_GATE="$PLUGIN_ROOT/scripts/hooks/unbounded_load_gate.py"
_WAIT_GATE="$PLUGIN_ROOT/scripts/hooks/unbounded_wait_gate.py"

# ── Unbounded-wait gate ──────────────────────────────────────────────────────
# Runs FIRST and cheap: a wait with no exit condition is wrong regardless of what
# else the command does, and blocking it here costs one short subprocess.
#
# Named failure it exists for (2026-07-27, atomize-ai): a dispatched orchestrator
# wrote `while true; do sleep 30; done` as a placeholder wait on its reviewer
# subagents. Nothing could end it; it burned ~100 min of wall clock, was killed on
# timeout, and emitted a SECOND spurious completion for an already-finished run.
#
# Fails open on any error — see the gate's own contract. It speaks through stderr
# and exit 2, so there is no JSON to merge.
# ── One interpreter for the always-on gates ─────────────────────────────────
# pre_bash_fastpath.py `gates` runs, in this order and in ONE Python process,
# exactly what used to be five separate starts plus the five inside
# pre_bash_autonomy.sh: the unbounded-load gate, the unbounded-wait gate, the
# git command classifier, the autonomy gate (an emulation of
# pre_bash_autonomy.sh, held equal to it by test_pre_bash_fastpath.py) and the
# deploy classifier used further down. Each gate keeps its own stdin, stderr
# routing and exit-status contract (see the helper's docstring).
#
# Output: line 1 `load` / `wait` when that gate rejected the command (its
# stderr has already gone out, later gates did not run), else `ok` followed by
# classifier status, classifier verdict, deploy target, autonomy envelope.
#
# Helper could not run at all (spawn failure under load): the old load/wait
# gate invocations failed CLOSED in that case (`if ! python3 gate` → exit 2),
# so this does too whenever either gate file exists.
#
# `head` already ran this stage in its interpreter when nothing observable could
# happen in between; its output (always a clean `ok`) then arrives in
# _EARLY_GATES and the call below is skipped. Any step above that starts a
# process or writes stderr clears it, so the stage runs after that step.
if [ -n "$_EARLY_GATES" ]; then
    _GATES=${_EARLY_GATES//$'\037'/$'\n'}
else
    _GATES=$(printf '%s' "$INPUT" | BL_PLUGIN_ROOT="$PLUGIN_ROOT" BL_CMD="$CMD" python3 "$_FASTPATH" gates) || _GATES=""
fi
_GATE_CLS_OK=fail
_GATE_CLS_OUT=""
_DTARGET_PRE=""
_AUTONOMY_ENVELOPE='{}'
case "${_GATES%%$'\n'*}" in
    load|wait)
        printf '{}'
        exit 2
        ;;
    ok)
        _gr=${_GATES#*$'\n'}
        _GATE_CLS_OK=${_gr%%$'\n'*}; _gr=${_gr#*$'\n'}
        _GATE_CLS_OUT=${_gr%%$'\n'*}; _gr=${_gr#*$'\n'}
        _DTARGET_PRE=${_gr%%$'\n'*}; _gr=${_gr#*$'\n'}
        _AUTONOMY_ENVELOPE=$_gr
        ;;
    *)
        if [ -f "$_LOAD_GATE" ] || [ -f "$_WAIT_GATE" ]; then
            printf '{}'
            exit 2
        fi
        ;;
esac

# Run a sub-gate, feeding it the original event on stdin; echo its stdout.
# Any failure yields '{}' (fail-open). Never aborts the dispatcher.
#
# stderr is PASSED THROUGH, not suppressed: the commit auditor
# (audit_before_commit.py) writes its audit packet to stderr for the running
# session to read — swallowing it would silently defeat the auditor. Sub-gates
# that have nothing to say write nothing to stderr, so pass-through is quiet on
# the common path.
#
# Side effect: the sub-gate's exit code is written to the file named by
# $GATE_RC_FILE (when set), so a caller that runs `_run_gate` inside a `$(...)`
# command substitution can still recover it — assignments inside a `$(...)`
# subshell are lost to the parent, so a plain variable would always read 0.
# Callers that enforce a hard-block exit code (the commit auditor's rc==2
# secrets/conflict block) point GATE_RC_FILE at a temp file and read it back
# after the call. ALL other rc values are advisory and stay fail-open.
_run_gate() {
    local gate="$1"
    local out=""
    local rc=0
    if [ -x "$gate" ]; then
        out=$(printf '%s' "$INPUT" | "$gate") || rc=$?
    elif [ -f "$gate" ]; then
        out=$(printf '%s' "$INPUT" | python3 "$gate") || rc=$?
    fi
    [ -n "${GATE_RC_FILE:-}" ] && printf '%s' "$rc" > "$GATE_RC_FILE" 2>/dev/null || true
    [ -z "$out" ] && out='{}'
    printf '%s' "$out"
}

# Classify the command's GENUINE git subcommands ONCE (segment-wise + heredoc-aware).
# Replaces the coarse `case "$CMD" in *commit*` / `*git*push*` substring globs that
# false-fired on repo paths containing "git", prose containing "push"/"pushed", and heredoc
# TEXT containing example git commands (6+ false fires, 2026-07-11 — each dumping a
# ~40-finding full-repo scan into context, the heredoc also tripping the commit-audit
# packet builder). The classifier reads the RAW command (newlines intact) from $INPUT, so
# it sees heredoc structure the normalized $CMD has already flattened.
#
# Bounded-failure contract. The classifier ALWAYS exits 0 (its own conservatism
# contract already returns "commit push" on parse ambiguity — a positively-classified
# verdict that still scans). So the `|| { … }` block fires ONLY when the subprocess
# could not RUN AT ALL: python3 unresolvable in a minimal-PATH hook env, or a spawn
# failure under load. A subprocess that never produced a verdict must NOT be upgraded
# into one. The OLD fallback set "commit push" for ANY *git*-matching command, so a
# transient classifier outage turned every `git commit` / `git status` / `grep git`
# into a FULL-REPO security scan that HARD-BLOCKED on doc-embedded example keys
# (observed 2026-07-14: a whole session's bash frozen in a large .build-loop docs repo
# with false-positive findings). Bounded degrade: SKIP both gates with a warning. Only a
# positively-classified `git push` (the classifier RAN and said push) ever triggers the
# scan; a real `git push` secret is still caught on the normal classifier-runs path (the
# security scan itself is unchanged). A transient outage trades that rare window for never
# wedging the session — the correct bound, since a hard-block on a false positive is a
# worse, more common failure than a missed scan during a spawn outage.
# (Computed by the `gates` helper call above; `fail` = the classifier could not run.)
_GITCLASS="$_GATE_CLS_OUT"
[ "$_GATE_CLS_OK" = "ok" ] || {
    _GITCLASS=""
    printf '[build-loop] git command classifier could not run (transient) — commit/push gates skipped for this command.\n' >&2
}

# Collect envelopes only from the gates whose command class is present.
ENVELOPES=()

# Autonomy gate: always the policy classifier.
# (pre_bash_autonomy.sh's envelope, computed in-process by the `gates` call above.)
ENVELOPES+=("$_AUTONOMY_ENVELOPE")

# Dependency cooldown: only on package installs/adds. This pre-filter MUST be
# a SUPERSET of the inner classifier in pre_bash_dependency_cooldown.sh
# (regex `\bnpm\s+(i|install|add|update|ci)\b`); otherwise the dispatcher drops
# a command the inner gate would have policed. Two cases the inner regex
# matches that a naive list misses:
#   - `npm update` (the inner `update` alternative)
#   - a command ENDING in `npm i` (no trailing arg) — `*"npm i "*` requires a
#     trailing space, so `*"npm i"` (no space) catches the bare/terminal form.
case "$CMD" in
    *"npm install"*|*"npm i "*|*"npm i"|*"npm ci"*|*"npm add"*|*"npm update"*|\
    *"pnpm add"*|*"pnpm install"*|*"yarn add"*|*"yarn install"*|\
    *"bun add"*|*"bun install"*)
        ENVELOPES+=("$(_run_gate "$PLUGIN_ROOT/scripts/hooks/pre_bash_dependency_cooldown.sh")")
        ;;
esac

# CLI dispatch consent: only when a vendor LLM CLI binary name (claude, codex,
# cursor-agent, ollama) appears in the command at all. Cheap substring
# pre-filter — this MUST be a SUPERSET of pre_bash_consent.sh's own
# leading-invocation check (contract: references/cli-dispatch-consent-contract.md
# "Enforcement points"), same discipline as the dependency-cooldown guard
# above: a false positive here just spawns one extra gate that then says
# nothing (`grep codex f.txt` costs a spawn but the inner gate emits `{}`); a
# false negative here would let a real vendor dispatch skip consent entirely.
# WARN-ONLY rollout (contract "Rollout"): the gate never denies in this phase.
case "$CMD" in
    *codex*|*claude*|*cursor-agent*|*ollama*)
        ENVELOPES+=("$(_run_gate "$PLUGIN_ROOT/scripts/hooks/pre_bash_consent.sh")")
        ;;
esac

# Commit auditor: only when the command commits. This is the big win — the
# 515-LOC auditor no longer spawns on every non-commit Bash call.
#
# HARD-BLOCK propagation: audit_before_commit.py returns rc==2 ONLY for
# deterministic, zero-judgment violations (a staged secrets file with
# credential-shaped content, or unresolved merge-conflict markers). This is the
# ONE intentional enforcement path in the chain. When it fires the dispatcher
# MUST exit 2 so Claude Code blocks the commit — consolidating the chain must
# not demote this gate to advisory. The auditor's stderr (which names the
# blocking reason) has already been passed through. Every OTHER rc (0, 1, a
# crash, a missing python3) stays fail-open: we do not block on auditor errors.
COMMIT_AUDIT_HARD_BLOCK=0
case " $_GITCLASS " in
    *" commit "*)
        # Run-registration advisory. Wires run_close_lint's designed caller #3
        # ("fail-open hook callers, --advisory") to the commit choke-point. The
        # 2026-08-28 TruePace miss: a session acted as the orchestrator INLINE, so
        # neither Review-G nor a dispatching parent existed to invoke the lint, and
        # two commits landed with no runs[] entry. This hook fires on the TOOL CALL
        # rather than on the protocol, so it is the one caller a skipped protocol
        # cannot also skip. Always exits 0 — never blocks a commit.
        ENVELOPES+=("$(_run_gate "$PLUGIN_ROOT/scripts/hooks/run_registration_gate.py")")

        GATE_RC_FILE=$(mktemp 2>/dev/null || echo "")
        ENVELOPES+=("$(_run_gate "$PLUGIN_ROOT/scripts/audit_before_commit.py")")
        if [ -n "$GATE_RC_FILE" ] && [ -f "$GATE_RC_FILE" ]; then
            if [ "$(cat "$GATE_RC_FILE" 2>/dev/null)" = "2" ]; then
                COMMIT_AUDIT_HARD_BLOCK=1
            fi
            rm -f "$GATE_RC_FILE" 2>/dev/null || true
        fi
        unset GATE_RC_FILE
        ;;
esac

# Pre-push security gate: deterministic OWASP scan before a push. Mirrors the
# commit-auditor hard-block. Named, observed failure that earns it: a GitHub
# OAuth access_token logged to console.log shipped unnoticed (2026-06) — detection
# was gated on a judgment flag + a Fable-pinned agent, with no always-on backstop.
# Hard-block (exit 2) only on HIGH+ findings (scanner rc==1); its stderr names
# them. Fail-open on any other rc (missing python3, scanner crash) — a broken
# scanner must never wedge `git push`. Escape: `// nosec: <reason>` or bandit's
# `# nosec B###` on a confirmed false positive, or BUILD_LOOP_HOOKS=off to bypass.
# The guard is now driven by git_command_classifier.py (see $_GITCLASS above):
# a `push` word appears ONLY when a real `git push` segment was parsed — heredoc
# TEXT, repo paths, and prose no longer false-fire. This admits every genuine
# spelling (`git -C <path> push`, `git<TAB>push`, compound/piped pushes) because
# the classifier parses argv, not substrings. The INNER classifier below then
# decides delta-scope vs full-scan; a push that is not provably plain OMITs
# --diff → full scan, the correct conservative default (never scan less than
# intended).
SECURITY_HARD_BLOCK=0
_SEC_SCAN_RAN=0
case " $_GITCLASS " in
    *" push "*)
        _SCAN="$PLUGIN_ROOT/scripts/security_scan.py"
        if [ -f "$_SCAN" ] && command -v python3 >/dev/null 2>&1; then
            _SEC_SCAN_RAN=1
            # --spot-check widens a delta scan back to whole-tree coverage using
            # the high-confidence check subset. The delta still gets every check;
            # the rest of the tree is swept for the classes that are worth
            # knowing about on any ship (secrets, injection, broken object authz,
            # fail-open auth, client-exposed keys, token hygiene, CORS). Those
            # findings are ADVISORY — only a CRITICAL among them blocks — so the
            # gate covers the whole repo without a stranger's old MEDIUM wedging
            # an unrelated push.
            # Scan the repo BEING PUSHED, not the shell's working directory.
            # $CWD is where the shell happens to sit, which is not necessarily
            # what `git push` targets — observed 2026-07-30: a push of atomize-ai
            # was blocked by two findings in build-loop, which is both a false
            # block and a false clean (the pushed repo went unscanned).
            # _bl_effective_dir / _bl_repo_root carry the resolution rules; the
            # root normalisation matters because a subdirectory would scan only
            # part of the tree.
            _SCAN_TARGET=$(_bl_repo_root "$(_bl_effective_dir)")
            # --spot-budget keeps the advisory whole-tree sweep inside the 18 s
            # hook deadline: delta files are always scanned in full, unchanged
            # files come from the per-worktree cache, and a sweep cut short
            # finishes in the background for the next push. Named failure
            # (2026-10-23): a 41 s sweep on easy-terminal made every direct
            # `git push` there end in "checks did not finish, retry".
            _SCAN_ARGS=(--path "$_SCAN_TARGET" --fail-on high --spot-check
                        --spot-budget "${BUILD_LOOP_SPOT_BUDGET_S:-5}")
            # Human-readable reason for the delta-vs-full choice, carried into
            # the block message. Before this, an operator whose clean delta was
            # full-scanned had to read this file to find out why.
            _SCOPE_NOTE="full scan: no upstream tracking branch"
            # Scope the scan to the push delta: only what's actually being pushed
            # (files changed vs the upstream tracking branch), not the whole tree.
            # No upstream (detached/new branch) → keep the whole-repo scan (safe
            # fallback; scanner also falls back on any bad ref).
            _UPSTREAM=$(git -C "$_SCAN_TARGET" rev-parse --abbrev-ref --symbolic-full-name @{u} 2>/dev/null || true)
            # Current branch — the push is only plain when the pushed ref IS the
            # current branch (h2: comparing to the tracking STRING alone let
            # `git push origin main` on a feature branch scope to the wrong,
            # empty delta while local main's secret shipped). Empty on detached
            # HEAD → classifier can't prove plain → full scan.
            _BRANCH=$(git -C "$_SCAN_TARGET" symbolic-ref --short HEAD 2>/dev/null || true)
            # f2: the command string does NOT determine the push destination —
            # push config does. Two shapes classify "plain" from ref-name
            # equality alone yet ship content outside upstream..HEAD:
            #   - push.default=matching → bare `git push` ships ALL matching
            #     branches, not just the current one.
            #   - triangular config (remote.pushDefault / branch.<n>.pushRemote)
            #     → bare push goes to the PUSH remote, not @{u}'s remote.
            # @{push} resolves the triangular destination; the explicit
            # push.default check excludes `matching`, whose multi-branch
            # semantics @{push} (current-branch destination only) cannot
            # represent. The push is config-plain ONLY when push.default is
            # empty/simple/upstream/current AND @{push} == @{u}. Anything else →
            # _CFG_PLAIN=no → OMIT --diff → full scan (fail-safe).
            _PDEF=$(git -C "$_SCAN_TARGET" config --get push.default 2>/dev/null || true)
            _PUSHDEST=$(git -C "$_SCAN_TARGET" rev-parse --abbrev-ref @{push} 2>/dev/null || true)
            _CFG_PLAIN=no
            case "$_PDEF" in
                ""|simple|upstream|current)
                    if [ -n "$_UPSTREAM" ] && [ "$_PUSHDEST" = "$_UPSTREAM" ]; then
                        _CFG_PLAIN=yes
                    fi
                    ;;
            esac
            if [ -n "$_UPSTREAM" ]; then
                # Only scope to the upstream delta when the push is PLAIN —
                # current branch → its tracking remote/ref, no refspec, no
                # destination-changing flag. Any other shape pushes content the
                # upstream..HEAD range does NOT cover, so scoping to it would
                # scan the wrong (often empty) range and let a secret ship. The
                # classifier is conservative BY CONSTRUCTION: a flag ALLOWLIST
                # (unknown flag → not plain), EVERY `git push` segment judged
                # (not just the last), and the pushed ref matched to the current
                # branch. Anything not positively classified as plain → OMIT
                # --diff → full-repo scan (fail-safe: never scan less than
                # intended).
                _PLAIN=$(CMD="$CMD" UPSTREAM="$_UPSTREAM" BRANCH="$_BRANCH" SCAN_TARGET="$_SCAN_TARGET" python3 - <<'PY' 2>/dev/null || true
import os, re, shlex, sys
cmd = os.environ.get("CMD", "")
upstream = os.environ.get("UPSTREAM", "")  # e.g. "origin/main"
branch = os.environ.get("BRANCH", "")      # current branch, e.g. "feature"
# The repo this scan actually resolved to. `git -C <path>` is only plain when it
# names THIS path (see is_plain); empty means resolution failed → never plain.
scan_target = os.environ.get("SCAN_TARGET", "")
# Does ANY `git -C` appear in the whole command? If so, no push segment may rely
# on $CWD, because the scan target was resolved from one specific `-C` (f10).
_CMD_HAS_DASH_C = re.search(r"\bgit\s+(?:[^|;&]*\s)?-C\s", cmd) is not None
rem, _, up_branch = upstream.partition("/")

# h3 — ALLOWLIST polarity. Only flags positively known NOT to change the push
# destination or which refs are pushed stay plain. A denylist defaulted every
# unknown/future flag (e.g. --repo=backup) to unsafe-but-treated-safe; an
# allowlist closes them all by construction.
SAFE_BOOL = {
    "-q", "--quiet", "-v", "--verbose", "--progress", "--no-progress",
    "--no-verify", "--verify", "-n", "--dry-run",
    "-f", "--force", "--force-with-lease", "--no-force-with-lease",
    "-u", "--set-upstream",
    "-4", "--ipv4", "-6", "--ipv6", "--atomic", "--no-atomic",
    "--thin", "--no-thin",
}
# Value-consuming safe flags: a server-side push option, no dest/ref change.
SAFE_VALUE = {"-o", "--push-option"}

# A shell redirection token, in shlex token space. Redirections change where
# OUTPUT goes, never what is pushed, so they must not count as positionals.
#
# Named failure (2026-09-05, RossLabs Ambient Agent): `git push origin main 2>&1`
# parsed `2>&1` as a third positional → 3+ positionals → not plain → --diff was
# omitted → a 716-file full scan hard-blocked on 57 pre-existing findings, while
# the same tree with `--diff origin/main --spot-check` exited 0. Any redirected,
# piped, or logged plain push hit this.
#
# QUOTING is what separates a redirection from a ref, so the tokenizer must keep
# it. `git check-ref-format` PERMITS `<` and `>` in a ref name (it forbids space,
# `~ ^ : ? * [ \` and control chars), which makes `>out.log` genuinely ambiguous
# once POSIX shlex has erased the quotes — and the shell resolved that ambiguity
# already: an UNQUOTED `>out.log` is a redirection the shell consumes before git
# ever sees it, while `'>out.log'` reaches git as a ref.
#
# So `is_plain` tokenizes with `posix=False` (quotes preserved) and only ever
# treats an UNQUOTED token as a redirection. Two auditor findings collapse into
# that one rule: a narrow character-class heuristic used to reject the ordinary
# `2>err.txt` (a needless full scan, f8) while still eating a quoted
# `'>/tmp/log'` ref (a false clearance, f9).
_REDIR_BARE_RE = re.compile(r"^\d*(?:>>|>|<)$")       # `>` `>>` `<` `2>`
_REDIR_FDDUP_RE = re.compile(r"^\d*(?:>&|<&)\d*$")     # `2>&1` `>&2` `<&0`
_REDIR_TARGET_RE = re.compile(r"^\d*(?:>>|>|<)\S+$")   # `>out.log` `2>>/tmp/o`

_QUOTE_CHARS = ("'", '"')

def is_quoted(tok):
    """True when the token reached git as a quoted word (so it is data, not syntax)."""
    return bool(tok) and tok[0] in _QUOTE_CHARS

def dequote(tok):
    """Strip one matched pair of surrounding quotes, as the shell would have."""
    if len(tok) >= 2 and tok[0] in _QUOTE_CHARS and tok[-1] == tok[0]:
        return tok[1:-1]
    return tok

def strip_redirections(toks):
    """Drop redirection operators (and their target tokens) from a quoted-argv list."""
    out = []
    i, n = 0, len(toks)
    while i < n:
        t = toks[i]
        # A quoted token is a ref or a value the shell handed to git verbatim; it
        # cannot be redirection syntax no matter what characters it contains.
        if is_quoted(t) or t.startswith("-"):
            out.append(t)
            i += 1
            continue
        if _REDIR_BARE_RE.match(t):
            i += 2                       # the NEXT token is the target
            continue
        if _REDIR_FDDUP_RE.match(t) or _REDIR_TARGET_RE.match(t):
            i += 1                       # target is attached to the operator
            continue
        out.append(t)
        i += 1
    return out

def is_plain(seg):
    """Return None when the segment is a plain push, else a short reason string."""
    try:
        # posix=False keeps the quotes, so strip_redirections can tell syntax from
        # data; every survivor is dequoted immediately after, restoring the values
        # the rest of this function compares against.
        toks = [dequote(t) for t in strip_redirections(shlex.split(seg, posix=False))]
    except ValueError:
        return "segment has unbalanced quotes"
    # `git -C <path> push` is plain ONLY when <path> IS the repo this scan
    # resolved to. The earlier version stripped `-C <path>` unconditionally on
    # the strength of a comment claiming _bl_effective_dir always agrees; the
    # independent auditor disproved that on 2026-09-05, before it shipped:
    #   - _bl_effective_dir's sed uses a greedy `.*`, so it returns the LAST
    #     `-C` in the command. `git -C /a push && git -C /b push` scanned /b's
    #     delta and pushed /a with zero coverage.
    #   - its character class stops at whitespace, so `git -C "/p with space"
    #     push` truncated to a non-directory and fell back to the SESSION repo,
    #     delta-scanning the wrong tree entirely.
    # Comparing realpaths closes both: a mismatch (or an unresolved target) is a
    # reason, not a strip, so the push full-scans. No other global option is
    # admitted — `-c remote.origin.pushurl=...` changes the destination, and
    # `--git-dir=<d>` names a repo the scan target does not follow.
    # Auditor finding f10: the realpath guard below catches two `-C` paths that
    # DISAGREE, but not a segment carrying no `-C` at all. `git push && git -C /b
    # push` resolved the scan target from the LAST `-C` (the sed at
    # _bl_effective_dir is greedy), so the bare first segment — which pushes $CWD,
    # a different repo — was validated against /b's upstream and branch and never
    # scanned. Once ANY `-C` appears, every push segment must name the scanned
    # repo explicitly; a segment that does not is a reason, not a pass.
    if "-C" not in toks and _CMD_HAS_DASH_C:
        return "a `git -C` elsewhere in this command makes the target of this bare `git push` unprovable"
    while len(toks) >= 3 and toks[0] == "git" and toks[1] == "-C":
        if not scan_target:
            return "`git -C` used but the scan target could not be resolved"
        try:
            same = os.path.realpath(toks[2]) == os.path.realpath(scan_target)
        except OSError:
            same = False
        if not same:
            return "`git -C %s` is not the repo being scanned (%s)" % (toks[2], scan_target)
        toks = [toks[0]] + toks[3:]
    if len(toks) < 2 or toks[0] != "git" or toks[1] != "push":
        return "segment is not a bare `git push` (leading token %r)" % (toks[0] if toks else "",)
    toks = toks[2:]  # strip leading `git push`
    positionals = []
    i, n = 0, len(toks)
    while i < n:
        t = toks[i]
        if t == "--":                      # end of options; rest are positionals
            positionals.extend(toks[i + 1:])
            break
        if t.startswith("-"):
            key = t.split("=", 1)[0]
            if key in SAFE_VALUE:
                # `-o v` / `--push-option v` → consume the following value token;
                # `-o=v` / `--push-option=v` → value is attached, consume nothing.
                if "=" not in t and t == key:
                    i += 1
                i += 1
                continue
            if key in SAFE_BOOL:           # --force-with-lease[=<lease>] via key
                i += 1
                continue
            return "unrecognised flag %r may change the push destination" % (t,)
        if ":" in t:                       # refspec src:dst
            return "explicit refspec %r" % (t,)
        positionals.append(t)
        i += 1
    # Positionals must resolve to the current branch → its tracking remote.
    if not rem or not branch:              # can't prove plain without both
        return "no upstream remote or detached HEAD"
    if not positionals:                    # bare `git push`
        # push.default=matching could ship OTHER branches; require the tracked
        # branch to BE the current branch so that drift can't pass unseen.
        if up_branch != branch:
            return "branch %r tracks %r, not itself" % (branch, upstream)
        return None
    if len(positionals) == 1:              # `git push <remote>`
        if positionals[0] != rem:
            return "pushes to remote %r, not the tracked %r" % (positionals[0], rem)
        if up_branch != branch:
            return "branch %r tracks %r, not itself" % (branch, upstream)
        return None
    if len(positionals) == 2:              # `git push <remote> <ref>`
        # h2: the ref must be the CURRENT branch, not merely the tracking name.
        # f1: AND the tracked branch must BE the current branch — mirror the
        # bare/1-positional arms. Without `up_branch == branch`, a branch that
        # tracks a differently-named upstream (main tracks origin/develop) let
        # `git push origin main` classify plain and scope to develop..HEAD (the
        # wrong range), shipping main's secret unseen.
        if positionals[0] != rem:
            return "pushes to remote %r, not the tracked %r" % (positionals[0], rem)
        if positionals[1] != branch:
            return "pushes ref %r, not the current branch %r" % (positionals[1], branch)
        if up_branch != branch:
            return "branch %r tracks %r, not itself" % (branch, upstream)
        return None
    return "%d positional arguments (multi-ref push)" % (len(positionals),)

# h1 — classify EVERY `git push` occurrence, each segment up to its next shell
# control operator (&& || ; | &). Plain ONLY if ALL segments are plain; any
# segment not provably plain → full scan.
# f4 — tolerate global git options between `git` and `push` (`git -C <path>
# push`, `git -c k=v push`, `git --no-pager push`) and any whitespace (TAB /
# double-space). Over-matching stays safe: `is_plain` re-parses the segment and
# a leading global option makes toks[1] != 'push' → not plain → full scan.
#
# The verdict is printed as `yes` or `no<TAB><reason>`; the caller shows the
# reason in its block message so the delta-vs-full choice is visible without
# reading this file.
found = False
reason = None
for m in re.finditer(r"git(\s+(-[cC]|--[a-z-]+)(\s+\S+|=\S*)?)*\s+push", cmd):
    found = True
    seg = re.split(r"&&|\|\||[;|&]", cmd[m.start():], maxsplit=1)[0]
    reason = is_plain(seg)
    if reason is not None:
        break
if found and reason is None:
    print("yes")
else:
    print("no\t%s" % (reason or "no `git push` segment parsed",))
PY
)
                # `no<TAB><reason>` / `yes` / "" (classifier could not run at all,
                # which the `|| true` above swallows into an empty verdict).
                _PLAIN_VERDICT=${_PLAIN%%$'\t'*}
                _PLAIN_REASON=${_PLAIN#*$'\t'}
                if [ -z "$_PLAIN_VERDICT" ]; then
                    _PLAIN_REASON="the plain-push classifier produced no verdict"
                fi
                # Scope to the delta ONLY when the command classifies plain AND
                # push config agrees the destination is @{u} (f2). Either alone
                # is insufficient: the command can't see config, and config
                # can't see a refspec/flag in the command.
                if [ "$_PLAIN_VERDICT" = "yes" ] && [ "$_CFG_PLAIN" = "yes" ]; then
                    # --tracked-only travels WITH --diff and never without it.
                    # A push ships committed content, so an untracked file is
                    # unactionable at push time — 54 of the 57 HIGH findings that
                    # hard-blocked the 2026-09-05 push lived in untracked
                    # `.designdoc/*.html` mockups. But the exemption that keeps
                    # this safe is the delta itself (security_scan.py: a path the
                    # pushed range touched survives the filter), so the flag has
                    # no safe meaning without one.
                    #
                    # Coupling them is the fix for auditor finding f6: passing
                    # --tracked-only on the FULL-SCAN arm made that arm scan LESS
                    # than the delta arm it fell back from, inverting the safety
                    # ordering. `git push origin main` blocked a secret while
                    # `git push origin main 2>err.txt` cleared it.
                    _SCAN_ARGS+=(--diff "$_UPSTREAM" --tracked-only)
                    _SCOPE_NOTE="delta scan: $_UPSTREAM..HEAD (tracked files + everything the range touched)"
                elif [ "$_PLAIN_VERDICT" != "yes" ]; then
                    _SCOPE_NOTE="full scan: push command not plain — $_PLAIN_REASON"
                else
                    _SCOPE_NOTE="full scan: push config not plain — push.default=${_PDEF:-<unset>}, @{push}=${_PUSHDEST:-<none>}, @{u}=$_UPSTREAM"
                fi
            fi
            # excludeGlobs from the config of the repo BEING PUSHED. The globs
            # are matched relative to --path, so config and scan root must be the
            # same directory — reading one repo's dispositions while scanning
            # another's tree drops every exclude silently.
            _EX_GLOBS=$(_bl_exclude_globs "$_SCAN_TARGET/.build-loop/config.json")
            while IFS= read -r _glob; do
                if [ -n "$_glob" ]; then
                    _SCAN_ARGS+=(--exclude "$_glob")
                fi
            done <<EOF
$_EX_GLOBS
EOF
            _SCAN_RC=0
            _SCAN_OUT=$(python3 "$_SCAN" "${_SCAN_ARGS[@]}" 2>&1) || _SCAN_RC=$?
            if [ "$_SCAN_RC" = "1" ]; then
                SECURITY_HARD_BLOCK=1
                printf '%s\n' "$_SCAN_OUT" >&2
                # Name the scope decision. A full scan reports findings the push
                # delta never touched, and without this line the operator cannot
                # tell a genuine delta finding from a pre-existing one without
                # reading this hook's source.
                printf '\n[build-loop] Scan scope — %s\n' "$_SCOPE_NOTE" >&2
                printf '[build-loop] Pre-push security scan found HIGH+ findings — push blocked.\nFix them, annotate a confirmed false positive with `// nosec: <reason>` or `# nosec B###`, or set BUILD_LOOP_HOOKS=off to bypass.\n' >&2
            fi
            # Warn (never block) when the outgoing commits come from more than
            # one agent session. Named failure 2026-11-01: a blocked commit's
            # push still shipped 17 commits from other sessions, unreviewed.
            _MIXED="$PLUGIN_ROOT/scripts/hooks/push_mixed_sessions.py"
            if [ -n "$_UPSTREAM" ] && [ -f "$_MIXED" ]; then
                _PUSH_SYSMSG=$(python3 "$_MIXED" --repo "$_SCAN_TARGET" --range "$_UPSTREAM..HEAD" 2>/dev/null || true)
            fi
        fi
        ;;
esac

# Pre-DEPLOY security gate. `git push` is only one way code reaches users:
# `vercel deploy`, `wrangler deploy`, `flyctl deploy`, `railway up`, `eas
# submit`, an App Store upload, and `npm publish` all ship without ever touching
# the push path, so a push-only gate leaves every one of them uncovered.
#
# Reuses scripts/deployment_policy.py as the single command classifier — the
# same one the orchestrator consults for confirm/block policy — rather than
# inventing a second deploy taxonomy that would drift from it.
#
# Scope: a deploy publishes the WHOLE tree, not a delta, so this path always
# full-scans (no --diff) with the spot subset applied to nothing — every file
# gets every check. Skipped when the push gate above already scanned, so a
# `git push` is never scanned twice.
#
# Fail-open on any classifier or scanner error, matching the push gate: a broken
# helper must never wedge a deploy.
if [ "$_SEC_SCAN_RAN" = "0" ]; then
    _DSCAN="$PLUGIN_ROOT/scripts/security_scan.py"
    _DPOL="$PLUGIN_ROOT/scripts/deployment_policy.py"
    if [ -f "$_DSCAN" ] && [ -f "$_DPOL" ] && command -v python3 >/dev/null 2>&1; then
        # is_deploy_like() splits compound commands itself, so
        # `npm run build && vercel deploy --prod` gates on the deploy segment
        # rather than on whatever leads the line.
        # (Classified in-process by the `gates` helper call above — the same
        # is_deploy_like()/classify_command() calls on the same $CMD.)
        _DTARGET="$_DTARGET_PRE"
        case "$_DTARGET" in
            production|testflight|preview|deploy)
                # Same resolution as the push gate: `cd apps/web && vercel
                # deploy` ships a repo the shell need not be sitting in, so both
                # the scan root and the config come from the acted-on repo.
                _DSCAN_TARGET=$(_bl_repo_root "$(_bl_effective_dir)")
                _DSCAN_ARGS=(--path "$_DSCAN_TARGET" --fail-on high)
                _DEX_GLOBS=$(_bl_exclude_globs "$_DSCAN_TARGET/.build-loop/config.json")
                while IFS= read -r _dglob; do
                    if [ -n "$_dglob" ]; then
                        _DSCAN_ARGS+=(--exclude "$_dglob")
                    fi
                done <<EOF
$_DEX_GLOBS
EOF
                _DSCAN_RC=0
                _DSCAN_OUT=$(python3 "$_DSCAN" "${_DSCAN_ARGS[@]}" 2>&1) || _DSCAN_RC=$?
                if [ "$_DSCAN_RC" = "1" ]; then
                    SECURITY_HARD_BLOCK=1
                    printf '%s\n' "$_DSCAN_OUT" >&2
                    printf '\n[build-loop] Scan scope — full scan including untracked files (a deploy uploads the working tree).\n' >&2
                    printf '[build-loop] Pre-deploy security scan found HIGH+ findings on a %s deploy — blocked.\nFix them, annotate a confirmed false positive with `// nosec: <reason>` or `# nosec B###`, or set BUILD_LOOP_HOOKS=off to bypass.\n' "$_DTARGET" >&2
                fi
                ;;
        esac
    fi
fi

# Merge by precedence: deny > ask > allow (allow is emitted as {}). First matching decision wins.
# Pass the envelopes via argv to a tiny python merge (no shell JSON parsing).
# Fast path: every envelope is the literal `{}` and there is no guard warning —
# the merge below provably prints `{}` (no hookSpecificOutput, no systemMessage),
# so skip its interpreter start. Anything else still goes through the merge.
_ALL_EMPTY=1
for _env in "${ENVELOPES[@]}"; do
    [ "$_env" = "{}" ] || { _ALL_EMPTY=0; break; }
done
if [ "$_ALL_EMPTY" = "1" ] && [ -z "$_WT_SYSMSG" ] && [ -z "$_PUSH_SYSMSG" ]; then
    printf '{}\n'
else
# fd 3 carries the raw event so the merge can detect the host lazily (events can
# be 300KB+; argv/env would hit E2BIG).
BL_WT_SYSMSG="$_WT_SYSMSG" BL_PUSH_SYSMSG="$_PUSH_SYSMSG" python3 - "${ENVELOPES[@]}" 3<<<"$INPUT" <<'PY'
import os, sys, json

PRECEDENCE = {"deny": 3, "ask": 2, "allow": 1}
best = None
best_rank = 0
for raw in sys.argv[1:]:
    try:
        d = json.loads(raw)
    except Exception:
        continue
    hso = d.get("hookSpecificOutput") if isinstance(d, dict) else None
    if not isinstance(hso, dict):
        continue
    decision = hso.get("permissionDecision")
    rank = PRECEDENCE.get(decision, 0)
    if rank > best_rank:
        best_rank = rank
        best = d

# Codex does not support permissionDecision "ask": it reports a hook error and
# then RUNS the command. Fail closed there: ask becomes deny. Host detection is
# the event's top-level string `turn_id` only (never env vars or Rally ids; a
# Claude child can inherit CODEX_*). Read lazily; any failure = Claude (keep ask).
if best and best["hookSpecificOutput"].get("permissionDecision") == "ask":
    try:
        with os.fdopen(3, "r") as _f:
            _is_codex = isinstance(json.load(_f).get("turn_id"), str)
    except Exception:
        _is_codex = False
    if _is_codex:
        _hso = best["hookSpecificOutput"]
        _hso["permissionDecision"] = "deny"
        _hso["permissionDecisionReason"] = (
            "Approval required before retrying this command. "
            + _hso.get("permissionDecisionReason", "")
        )

# allow is emitted as {} (Codex rejects allow without updatedInput). An allow
# carrying updatedInput is a command rewrite, valid in both hosts: keep it.
if (best and best["hookSpecificOutput"].get("permissionDecision") == "allow"
        and "updatedInput" not in best["hookSpecificOutput"]):
    best = None
# Carry the worktree guard's warning (fail-open path) so it stays visible.
warns = []
for var in ("BL_WT_SYSMSG", "BL_PUSH_SYSMSG"):  # worktree guard, mixed-session push
    try:
        w = json.loads(os.environ.get(var) or "{}").get("systemMessage")
    except Exception:
        w = None
    if w:
        warns.append(w)
warn = "\n\n".join(warns)
if warn:
    best = dict(best or {})
    best["systemMessage"] = warn
print(json.dumps(best) if best else "{}")
PY
fi

# Hard-block the commit (auditor) or push (security scan) on a deterministic
# violation. stderr was already emitted; exit 2 tells Claude Code to deny.
if [ "$COMMIT_AUDIT_HARD_BLOCK" = "1" ] || [ "$SECURITY_HARD_BLOCK" = "1" ]; then
    exit 2
fi

exit 0
