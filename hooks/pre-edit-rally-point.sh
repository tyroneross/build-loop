#!/usr/bin/env bash
# SPDX-FileCopyrightText: 2025-2026 Tyrone Ross, Jr <46267523+tyroneross@users.noreply.github.com>
# SPDX-License-Identifier: Apache-2.0
# PreToolUse(Edit|Write|Bash) hook — Rally Point throttled per-tool-use re-join
# + cheap revision-stat hint.
#
# Contract:
#   - command-type only (NEVER prompt-type)
#   - exit 0 ALWAYS — NEVER blocks the tool use
#   - cheap: a single `revision` stat+read for the legacy hint, a single
#     presence stat+read for the throttled re-join, NO tail read, NO lock
#   - prints exactly one PreToolUse JSON object on every path (Cursor also
#     loads Claude hooks and rejects empty/non-JSON output); a hint, when the
#     channel revision is ahead of this reader's last-seen one, goes in
#     hookSpecificOutput.additionalContext (stripped, max 4096 chars)
#   - advisory only: NEVER emits permissionDecision (never grants or denies)
#   - graceful absence: no package/channel -> no-decision JSON, exit 0
#
# Codex-parity hardening (2026-06-07):
# Beyond the legacy revision hint, this hook now ALSO resolves the
# OPERATIVE repo from the tool event (Edit/Write file_path, Bash leading
# ``cd <path>``) and writes a throttled heartbeat presence in THAT repo's
# room. SessionStart misregisters (or no-ops) when the agent launches
# outside the repo it actually edits; this re-join recovers presence on
# the first tool-use without a flock on the hot path.

# Include shell/input/interpreter startup in the host deadline, not only main().
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# Native fast path: bin/native/bl does this hook's work in one process for
# native Rally rooms and execs this script (BUILD_LOOP_NATIVE_HOOKS=off) for
# every other case. Exit 75 means it did nothing and read no stdin; continue.
# Absent binary or BUILD_LOOP_NATIVE_HOOKS=off: unchanged behaviour below.
# Freshness: the binary runs only when bin/native/bl.sources (the digest it
# was built from, written by scripts/build_native.py) equals line 1 of the
# untracked bin/native/sources.current (the tree's digest, refreshed at
# SessionStart and after each agent edit). A missing, empty or different
# digest runs the shell hook. `read` and `[` are builtins: no process starts here.
if [ "${BUILD_LOOP_NATIVE_HOOKS:-}" != off ] \
    && [ "${BUILD_LOOP_BOUNDED_HOOK_CHILD:-}" != "$0" ] \
    && [ -x "$SCRIPT_DIR/../bin/native/bl" ] \
    && { read -r BL_BUILT_DIGEST < "$SCRIPT_DIR/../bin/native/bl.sources"; } 2>/dev/null \
    && { read -r BL_TREE_DIGEST < "$SCRIPT_DIR/../bin/native/sources.current"; } 2>/dev/null \
    && [ -n "$BL_TREE_DIGEST" ] && [ "$BL_BUILT_DIGEST" = "$BL_TREE_DIGEST" ]; then
    "$SCRIPT_DIR/../bin/native/bl" hook pre-edit
    # 126 and 127 mean the binary could not run at all (wrong architecture,
    # missing loader); it read no stdin, so the shell hook below still can.
    case $? in 75|126|127) ;; *) exit 0 ;; esac
fi
. "$SCRIPT_DIR/_bounded_hook.sh"
bl_bound_hook "${BUILD_LOOP_RALLY_PRE_EDIT_DEADLINE_MS:-1500}" 1500 json "$BASH" "$0" "$@"

WORKDIR="${CLAUDE_PROJECT_DIR:-$PWD}"
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PKG="$SCRIPT_DIR/../scripts/rally_point"

# Constant is byte-identical to the native `bl hook pre-edit` reply.
emit_no_decision() {
    printf '%s\n' '{"hookSpecificOutput":{"hookEventName":"PreToolUse"}}'
}
[ -d "$PKG" ] || { emit_no_decision; exit 0; }

# Same precedence as session-start-rally-point.sh: RALLY_TOOL_ID wins.
HOST_TOOL="${RALLY_TOOL_ID:-${BUILD_LOOP_RALLY_TOOL:-${RALLY_HOST_FAMILY:-}}}"
if [ -z "$HOST_TOOL" ]; then
    if [ -n "${CODEX_THREAD_ID:-${CODEX_SESSION_ID:-}}" ]; then
        HOST_TOOL=codex
    else
        HOST_TOOL=claude_code
    fi
fi

# The PreToolUse JSON event (Edit/Write file_path, Bash command, session_id)
# is parsed inside hooks.py via --event-stdin (64 KB cap, malformed JSON = no
# hints), so this wrapper spawns one interpreter instead of two. All fields
# are optional resolution hints, not gates.

# Single call: pre_edit_hint (legacy, workdir channel) + pre_edit_join
# (throttled, operative-repo channel). Both are advisory and fail-open.
# Empty strings on the Python side are treated as "no hint" (falsy).
#
# Stderr routing (f1): quiet on the happy path; let stderr through only
# when BUILD_LOOP_RALLY_DEBUG=1 so diagnostics are available on demand
# without polluting the terminal by default.
# Capture hooks.py stdout in one interpreter (-I: project PYTHONPATH/cwd
# modules cannot shadow json/runpy/contextlib) and re-encode it as JSON.
run_advisory() {
    python3 -I -c '
import contextlib, io, json, runpy, sys
sys.argv = sys.argv[1:]
hints = io.StringIO()
with contextlib.redirect_stdout(hints):
    try:
        runpy.run_path(sys.argv[0], run_name="__main__")
    except (Exception, SystemExit):
        pass
hint = hints.getvalue().strip()
output = {"hookEventName": "PreToolUse"}
if hint:
    output["additionalContext"] = hint[:4096]
sys.stdout.write(json.dumps({"hookSpecificOutput": output}, separators=(",", ":")) + "\n")
' "$PKG/hooks.py" pre-edit --workdir "$WORKDIR" --tool "$HOST_TOOL" --event-stdin
}
if [ "${BUILD_LOOP_RALLY_DEBUG:-0}" = "1" ]; then
    run_advisory || emit_no_decision
else
    run_advisory 2>/dev/null || emit_no_decision
fi

exit 0
