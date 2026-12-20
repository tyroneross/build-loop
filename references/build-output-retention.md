# Retain selected build evidence

At the end of a build or benchmark, identify the future question and the files required to answer it. Capture them while the original checkout, nested repos and debug-object paths still resolve. Ordinary compiler caches follow existing cleanup rules.

## Finish the run

1. Verify the replacement works before retiring prior builds or app copies. Keep the current product, required rollback material, hard-to-recreate evidence and caches with a credible near-term reuse benefit. Retain the smallest useful failure log or reproduction input. Record why retained material matters and when to revisit it.
2. Default to removing safely reproducible, run-owned temporary outputs without a clear future use. Archive only when a specific future need warrants it. Uncertain reuse favors removal once ownership and recoverability are clear. Unknown ownership, unique data, installed apps, active consumers and user-managed backups require separate review. Follow the existing cleanup and approval path for shared or staged material.
3. After the final consumer exits, stop temporary services and close completed worker sessions. Preserve evidence and handoffs first. Release claims. Verify the intended commits reached the integration branch, check uncommitted and untracked work, ignored assets and other users, then remove only clean, run-owned worktrees and merged temporary branches. Keep blocked work discoverable with the owner, location, reason and next step. Report remaining resources.

## Retain selected files

Any agent with shell access to the build machine can run these commands. Use the installed Easy Terminal CLI and the Build Loop source or plugin directory. Pass the calling host name to `--host`, for example `cursor`, `muse` or `antigravity`. The writer keeps its standard host categories and records other host names in the reference. A chat-only model can read an exported receipt. A tool-enabled host must run the verification against the retained file.

1. Record the exact producer revision, command, target, profile, toolchain and tests run. For each contributing nested repository, pass its relative path with `--nested-repo`. Retain a binary Git diff and any needed untracked inputs separately when edits matter.
2. If ownership is unclear, use Agent Architect to trace the target or consumer. Cite the source file, revision and reference. An empty scan leaves historical and external use unresolved.
3. Use Code Audit for consequential claims. Replay a patch against the stated base, symbolicate a known address with the matched binary and symbols, or replay a benchmark summary from raw measurements and record test conditions. Write a JSON object with `sha256` of the selected file, `tool`, `status` (passed, failed or inconclusive), and `result` with the command, outcome and limitations. Record incomplete checks explicitly.
4. Run Easy Terminal's `et worktrees retain FILE --repo CHECKOUT --consumer CONSUMER --purpose "future question" --verification CHECK.json --build-revision REVISION --build-command COMMAND --profile PROFILE --target TARGET --toolchain TOOLCHAIN --json` for each selected file. Save stdout as a receipt. A staging backfill takes `--staging-receipt ID --repo STAGED_FOLDER`. Report unknown historical configuration as unknown.
5. Run `python3 scripts/index_retention.py RECEIPT.json [MORE.json ...] --name "searchable product or benchmark name" --project PROJECT --run-id RUN --host HOST --workdir CHECKOUT` from Build Loop. Record the memory reference and receipt IDs in the build handoff. At closeout confirm the retained bytes still match their hashes and that every file required by the stated use has a recovery copy. Surface missing evidence before closeout.

Cleanup Candidate reads the same receipts in the staged folder's evidence panel. Owner approval and measured space recovery stay in the cleanup workflow.
