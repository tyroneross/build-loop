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
#   - emits one PreToolUse JSON response; optional hints stay in additionalContext
#   - advisory only: never grants permission; absent package -> no decision
#
# Codex-parity hardening (2026-06-07):
# Beyond the legacy revision hint, this hook now ALSO resolves the
# OPERATIVE repo from the tool event (Edit/Write file_path, Bash leading
# ``cd <path>``) and writes a throttled heartbeat presence in THAT repo's
# room. SessionStart misregisters (or no-ops) when the agent launches
# outside the repo it actually edits; this re-join recovers presence on
# the first tool-use without a flock on the hot path.

WORKDIR="${CLAUDE_PROJECT_DIR:-$PWD}"
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PKG="$SCRIPT_DIR/../scripts/rally_point"

# Cursor also loads Claude hooks, but rejects empty/non-JSON permission output.
# Keep this advisory hook non-blocking without discarding coordination hints.
emit_no_decision() {
    printf '%s\n' '{"hookSpecificOutput":{"hookEventName":"PreToolUse"}}'
}
[ -d "$PKG" ] || { emit_no_decision; exit 0; }

# The PreToolUse JSON event (Edit/Write file_path, Bash command, session_id)
# is parsed inside hooks.py via --event-stdin (64 KB cap, malformed JSON = no
# hints). Capture and encode its advisory output in the same interpreter so
# its internal deadline leaves time to emit JSON. All event fields
# are optional resolution hints, not gates.

# Single call: pre_edit_hint (legacy, workdir channel) + pre_edit_join
# (throttled, operative-repo channel). Both are advisory and fail-open.
# Empty strings on the Python side are treated as "no hint" (falsy).
#
# Stderr routing (f1): quiet on the happy path; let stderr through only
# when BUILD_LOOP_RALLY_DEBUG=1 so diagnostics are available on demand
# without polluting the terminal by default.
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
print(json.dumps({"hookSpecificOutput": output}))
' "$PKG/hooks.py" pre-edit --workdir "$WORKDIR" --tool claude_code --event-stdin
}
if [ "${BUILD_LOOP_RALLY_DEBUG:-0}" = "1" ]; then
    run_advisory || emit_no_decision
else
    run_advisory 2>/dev/null || emit_no_decision
fi

exit 0
