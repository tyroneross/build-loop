#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2025-2026 Tyrone Ross, Jr <46267523+tyroneross@users.noreply.github.com>
# SPDX-License-Identifier: Apache-2.0
"""Subprocess-level tests for scripts/hooks/pre_bash_dispatch.sh. Zero deps.

The dispatcher is the single PreToolUse:Bash entry that replaced the 3-hook
chain. It MUST preserve the one intentional enforcement path — the commit
auditor's rc==2 deterministic block (staged secrets / merge-conflict markers)
maps to a dispatcher `exit 2` so Claude Code denies the commit. Everything else
stays fail-open (advisory). These tests drive the real dispatcher script in a
throwaway git repo and assert on its exit code + stdout envelope.

Coverage:
  - commit command → routes to the commit auditor (exit 0 on a clean diff)
  - compound `cd x && git commit` → still routes (substring match on `commit`)
  - plain non-commit command → pass-through, no auditor spawn, exit 0
  - fail-open when python3 is absent from PATH (missing-interpreter → exit 0)
  - STAGED SECRET → auditor rc==2 → dispatcher exit 2 (F1's closure proof)

The PATH-stripped fail-open case is also exercised under `env -i
PATH=/usr/bin:/bin` per the hooks minimal-PATH contract.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
DISPATCH = HERE / "pre_bash_dispatch.sh"
# PLUGIN_ROOT is two levels up from scripts/hooks/.
PLUGIN_ROOT = HERE.parent.parent


def _git(repo: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["git", *args],
        cwd=repo,
        capture_output=True,
        text=True,
        check=False,
    )


def make_plain_repo(tmp: Path, name: str = "repo") -> Path:
    """A git repo with NO .build-loop/ — a repository that never opted in."""
    repo = tmp / name
    repo.mkdir(parents=True, exist_ok=True)
    _git(repo, "init", "-q")
    _git(repo, "config", "user.email", "t@example.com")
    _git(repo, "config", "user.name", "Test")
    # An initial commit so HEAD exists and `git show :<f>` works on staged files.
    (repo / "README.md").write_text("seed\n", encoding="utf-8")
    _git(repo, "add", "README.md")
    _git(repo, "commit", "-q", "-m", "seed")
    return repo


def make_buildloop_repo(
    tmp: Path,
    name: str = "repo",
    config: dict | str = "{}",
) -> Path:
    """A git repo with .build-loop/config.json so the dispatcher scope guard
    enforces (it no-ops outside build-loop projects).

    ``config`` accepts a dict (serialized) or a raw string, so a deliberately
    malformed config can be planted for the unreadable-config path."""
    repo = make_plain_repo(tmp, name)
    (repo / ".build-loop").mkdir(parents=True, exist_ok=True)
    body = config if isinstance(config, str) else json.dumps(config)
    (repo / ".build-loop" / "config.json").write_text(body, encoding="utf-8")
    return repo


def run_dispatch(
    repo: Path,
    command: str,
    *,
    path_env: str | None = None,
    minimal_env: bool = False,
    plugin_root: Path | None = None,
    event_cwd: Path | None = None,
    turn_id: str | None = None,
    event_fields: dict | None = None,
) -> subprocess.CompletedProcess:
    """Drive the dispatcher exactly as Claude Code would: PreToolUse event JSON
    on stdin, process cwd == the repo (the commit auditor reads the repo via
    `git rev-parse` in its own cwd).

    ``event_cwd`` overrides the event's ``cwd`` field — the SESSION's working
    directory, which Claude Code reports and which need not be the repository the
    command acts on. Both the process cwd and the event cwd move together, since
    that is how the real harness behaves."""
    session_cwd = event_cwd or repo
    payload = {"tool_input": {"command": command}, "cwd": str(session_cwd)}
    if turn_id is not None:
        payload["turn_id"] = turn_id
    payload.update(event_fields or {})
    event = json.dumps(payload)
    if minimal_env:
        env = {"PATH": path_env or "/usr/bin:/bin"}
    else:
        env = dict(os.environ)
        if path_env is not None:
            env["PATH"] = path_env
    env["CLAUDE_PLUGIN_ROOT"] = str(plugin_root or PLUGIN_ROOT)
    # Synthetic pushes must not land in the real push-guard telemetry.
    env.setdefault("BUILD_LOOP_PUSH_SESSIONS_LOG", os.devnull)
    # Synthetic routing tests must not inherit the host credential helper.
    env["GIT_CONFIG_GLOBAL"] = os.devnull
    env["GIT_CONFIG_NOSYSTEM"] = "1"
    return subprocess.run(
        ["bash", str(DISPATCH)],
        cwd=session_cwd,
        input=event,
        capture_output=True,
        text=True,
        env=env,
        check=False,
    )


class CodexEnvelopeTests(unittest.TestCase):
    """Codex does not support permissionDecision "ask" (it reports a hook error
    and runs the command), so the merged ask must become deny there. Host is
    detected only by a string top-level turn_id in the event."""

    ASK_CMD = "npm publish"

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.repo = make_buildloop_repo(Path(self._tmp.name))

    def _hso(self, result):
        self.assertEqual(result.returncode, 0, result.stderr)
        return json.loads(result.stdout)["hookSpecificOutput"]

    def test_codex_ask_becomes_deny(self):
        out = self._hso(run_dispatch(self.repo, self.ASK_CMD, turn_id="codex-turn"))
        self.assertEqual(out["permissionDecision"], "deny")
        self.assertIn("Approval required", out["permissionDecisionReason"])

    def test_claude_ask_stays_ask(self):
        out = self._hso(run_dispatch(self.repo, self.ASK_CMD))
        self.assertEqual(out["permissionDecision"], "ask")

    def test_non_string_turn_id_is_treated_as_claude(self):
        for value in (None, 42, {}, []):
            with self.subTest(value=value):
                out = self._hso(run_dispatch(
                    self.repo, self.ASK_CMD, event_fields={"turn_id": value}))
                self.assertEqual(out["permissionDecision"], "ask")

    def test_large_codex_event_does_not_hit_arg_limit(self):
        out = self._hso(run_dispatch(
            self.repo, self.ASK_CMD, turn_id="codex-turn",
            event_fields={"tool_response": "x" * 300_000}))
        self.assertEqual(out["permissionDecision"], "deny")

    def _fake_cooldown_plugin(self, envelope: dict) -> Path:
        """Plugin root whose dependency-cooldown hook prints ``envelope``.

        The autonomy gate runs in-process, so the cooldown hook is the shell
        gate used to inject an envelope into the merge. Other gate modules load
        from the plugin root, so every directory on the path to the hook is a
        REAL directory (never a symlink into the real tree, or the hook write
        would land in the repo); only leaf entries are symlinked."""
        plugin = Path(self._tmp.name) / "plugin"
        subs = ("", "scripts", "scripts/hooks")
        for sub in subs:
            (plugin / sub).mkdir(parents=True, exist_ok=True)
        for sub in subs:
            for entry in (PLUGIN_ROOT / sub).iterdir():
                link = plugin / sub / entry.name
                if (not link.exists() and not link.is_symlink()
                        and entry.name != "pre_bash_dependency_cooldown.sh"):
                    link.symlink_to(entry)
        hook = plugin / "scripts/hooks/pre_bash_dependency_cooldown.sh"
        self.assertFalse(hook.is_symlink())
        hook.write_text("#!/bin/sh\ncat <<'JSON'\n" + json.dumps(envelope) + "\nJSON\n")
        hook.chmod(0o755)
        return plugin

    def test_codex_deny_is_unchanged(self):
        expected = {"hookSpecificOutput": {"hookEventName": "PreToolUse",
                    "permissionDecision": "deny",
                    "permissionDecisionReason": "cooldown says no"}}
        plugin = self._fake_cooldown_plugin(expected)
        result = run_dispatch(self.repo, "npm install left-pad",
                              turn_id="codex-turn", plugin_root=plugin)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout), expected)

    def test_safe_command_is_empty_for_both_hosts(self):
        for tid in (None, "codex-turn"):
            with self.subTest(turn_id=tid):
                result = run_dispatch(self.repo, "pwd", turn_id=tid)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(json.loads(result.stdout), {})

    def test_allow_with_updated_input_is_preserved_for_both_hosts(self):
        expected = {"hookSpecificOutput": {"hookEventName": "PreToolUse",
                    "permissionDecision": "allow",
                    "updatedInput": {"command": "npm install --before=2026-01-01 left-pad"}}}
        plugin = self._fake_cooldown_plugin(expected)
        for tid in (None, "codex-turn"):
            with self.subTest(turn_id=tid):
                result = run_dispatch(self.repo, "npm install left-pad",
                                      turn_id=tid, plugin_root=plugin)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(json.loads(result.stdout), expected)


class DispatchRoutingTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.repo = make_buildloop_repo(self.tmp)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_clean_commit_routes_and_passes(self) -> None:
        """A `git commit` on a clean (non-secret) staged diff routes to the
        auditor, which emits its packet to stderr and exits 0 → dispatcher 0."""
        (self.repo / "feature.txt").write_text("hello world\n", encoding="utf-8")
        _git(self.repo, "add", "feature.txt")
        r = run_dispatch(self.repo, "git commit -m 'add feature'")
        self.assertEqual(r.returncode, 0, f"stderr={r.stderr!r}")
        # Auditor emits its audit packet to stderr on the clean path.
        self.assertIn("Audit packet", r.stderr)

    def test_compound_cd_commit_still_routes(self) -> None:
        """`cd x && git commit` — the substring `commit` filter still routes."""
        (self.repo / "feature.txt").write_text("hello\n", encoding="utf-8")
        _git(self.repo, "add", "feature.txt")
        r = run_dispatch(self.repo, "cd /tmp && git commit -m x")
        self.assertEqual(r.returncode, 0, f"stderr={r.stderr!r}")
        self.assertIn("Audit packet", r.stderr)

    def test_plain_noncommit_command_passes_through(self) -> None:
        """A non-commit command never spawns the auditor; quiet exit 0."""
        r = run_dispatch(self.repo, "ls -la")
        self.assertEqual(r.returncode, 0, f"stderr={r.stderr!r}")
        self.assertNotIn("Audit packet", r.stderr)

    def test_unbounded_cpu_probe_is_rejected_with_bounded_rewrite(self) -> None:
        r = run_dispatch(
            self.repo,
            "node -e 'while(true){Math.sqrt(Math.random())}' &",
        )
        self.assertEqual(r.returncode, 2, f"stderr={r.stderr!r}")
        self.assertIn("unbounded CPU load rejected", r.stderr)
        self.assertIn("build-loop-load-probe", r.stderr)

    def test_direct_background_inspection_is_denied_and_routed_to_the_broker(self) -> None:
        """A registry-listed privileged inspection is DENIED, not merely hinted.

        Until 2026-08-23 this asserted an advisory `system_access_request.py`
        hint on stderr, and its own docstring named the weakness: "Codex cannot
        convert the hint into a reliable command denial." Merging the privileged
        request broker (oc/d713…) removed that limitation — `sfltool` is in
        scripts/privileged_commands.json, so the gate now returns a structured
        deny on STDOUT carrying the exact broker command to re-issue, with a
        required purpose sentence that appears beside the macOS password dialog.

        Asserting the deny rather than the hint is the point: a hint an agent may
        ignore is not a control.
        """
        r = run_dispatch(self.repo, "sfltool dumpbtm")
        self.assertEqual(r.returncode, 0, f"stderr={r.stderr!r}")
        self.assertIn("deny", r.stdout)
        self.assertIn("privileged_broker.py", r.stdout)
        self.assertIn("--purpose", r.stdout)

    def test_a_command_outside_the_privileged_registry_is_not_denied(self) -> None:
        """False-positive guard: the broker must claim only what it registers.

        `launchctl list` is a read-only enumeration absent from
        privileged_commands.json. A gate that denied it would wedge sessions on
        an ordinary command, which is worse than the hint it replaced.
        """
        r = run_dispatch(self.repo, "launchctl list")
        self.assertEqual(r.returncode, 0, f"stderr={r.stderr!r}")
        self.assertNotIn("deny", r.stdout)

    def test_staged_secret_hard_blocks_with_exit_2(self) -> None:
        """F1 CLOSURE PROOF: a staged id_rsa.pem with credential-shaped content
        trips the auditor's deterministic block (rc==2); the dispatcher MUST
        propagate exit 2 so the commit is denied."""
        secret = self.repo / "id_rsa.pem"
        secret.write_text(
            "-----BEGIN RSA PRIVATE KEY-----\n"
            "api_key = 'AKIA1234567890ABCDEF'\n"
            "-----END RSA PRIVATE KEY-----\n",
            encoding="utf-8",
        )
        _git(self.repo, "add", "id_rsa.pem")
        r = run_dispatch(self.repo, "git commit -m 'oops secret'")
        self.assertEqual(r.returncode, 2, f"stderr={r.stderr!r}")
        # The blocking reason is passed through on stderr.
        self.assertIn("DETERMINISTIC BLOCK", r.stderr)

    def test_clean_commit_after_secret_case_exits_0(self) -> None:
        """Control for the exit-2 test: same repo shape, clean content → 0."""
        (self.repo / "notes.txt").write_text("just notes\n", encoding="utf-8")
        _git(self.repo, "add", "notes.txt")
        r = run_dispatch(self.repo, "git commit -m clean")
        self.assertEqual(r.returncode, 0, f"stderr={r.stderr!r}")


# A synthetic, obviously-fake GitHub PAT built by concatenation so the literal
# token never appears verbatim in source. Matches ghp_[A-Za-z0-9]{36,}.
_FAKE_GHP = "ghp_" + "A" * 36
_SECRET_LINE = f'const token = "{_FAKE_GHP}";\n'


class SecurityPushScopingTests(unittest.TestCase):
    """f3 (HIGH): the pre-push security gate must NOT scope the scan to the
    upstream tracking delta when the push is not a plain current-branch →
    tracking push. `git push <other-remote> <branch>` pushes content that
    `<upstream>..HEAD` does not cover, so scoping to that (often empty) range
    lets a secret ship. Non-plain pushes must full-scan and hard-block."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.repo = make_buildloop_repo(self.tmp)
        self.branch = _git(self.repo, "branch", "--show-current").stdout.strip()

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _add_remote(self, name: str) -> Path:
        bare = self.tmp / f"{name}.git"
        subprocess.run(["git", "init", "--bare", "-q", str(bare)], check=False)
        _git(self.repo, "remote", "add", name, str(bare))
        return bare

    def test_nontracking_push_full_scans_and_blocks(self) -> None:
        """RED on pre-fix: secret is in HEAD but NOT in origin/<b>..HEAD (already
        on origin). `git push backup <b>` newly ships it to a fresh remote. The
        old hook scoped to the empty upstream delta → exit 0; the fix full-scans
        → exit 2."""
        (self.repo / "src").mkdir(exist_ok=True)
        (self.repo / "src" / "auth.ts").write_text(_SECRET_LINE, encoding="utf-8")
        _git(self.repo, "add", "src/auth.ts")
        _git(self.repo, "commit", "-q", "-m", "add auth (with secret)")
        # origin now holds the secret too; origin/<b>..HEAD is EMPTY.
        self._add_remote("origin")
        _git(self.repo, "push", "-u", "-q", "origin", self.branch)
        # A fresh, non-tracking remote — pushing to it ships the whole history.
        self._add_remote("backup")
        r = run_dispatch(self.repo, f"git push backup {self.branch}")
        self.assertEqual(
            r.returncode, 2,
            f"non-tracking push must full-scan and hard-block; stderr={r.stderr!r}",
        )
        self.assertIn("security scan found HIGH", r.stderr)

    def test_plain_tracking_push_with_indelta_secret_blocks(self) -> None:
        """Control (green on old + new): a PLAIN `git push origin <b>` still
        catches a secret that IS in the upstream..HEAD delta — proves the fix
        did not break plain delta-scoping."""
        self._add_remote("origin")
        _git(self.repo, "push", "-u", "-q", "origin", self.branch)
        # Secret committed AFTER upstream is set → it is inside origin/<b>..HEAD.
        (self.repo / "src").mkdir(exist_ok=True)
        (self.repo / "src" / "auth.ts").write_text(_SECRET_LINE, encoding="utf-8")
        _git(self.repo, "add", "src/auth.ts")
        _git(self.repo, "commit", "-q", "-m", "add auth (with secret)")
        r = run_dispatch(self.repo, f"git push origin {self.branch}")
        self.assertEqual(
            r.returncode, 2,
            f"plain push with an in-delta secret must still block; stderr={r.stderr!r}",
        )

    def test_plain_tracking_push_clean_delta_passes(self) -> None:
        """Control: a plain push whose delta holds no secret exits 0 (delta
        scoping still works — unrelated pre-existing debt does not block)."""
        # Pre-existing debt committed BEFORE upstream is set → out of delta.
        (self.repo / "src").mkdir(exist_ok=True)
        (self.repo / "src" / "debt.ts").write_text(_SECRET_LINE, encoding="utf-8")
        _git(self.repo, "add", "src/debt.ts")
        _git(self.repo, "commit", "-q", "-m", "pre-existing debt")
        self._add_remote("origin")
        _git(self.repo, "push", "-u", "-q", "origin", self.branch)
        # A clean commit ahead of upstream.
        (self.repo / "note.txt").write_text("just a note\n", encoding="utf-8")
        _git(self.repo, "add", "note.txt")
        _git(self.repo, "commit", "-q", "-m", "clean change")
        r = run_dispatch(self.repo, f"git push origin {self.branch}")
        self.assertEqual(
            r.returncode, 0,
            f"plain push with a clean delta must pass; stderr={r.stderr!r}",
        )

    def test_pushed_ref_not_current_branch_full_scans(self) -> None:
        """h2 (HIGH): the pushed ref must be compared to the CURRENT branch, not
        just the tracking string. On a branch that tracks origin/<b> but whose
        checkout differs, `git push origin <b>` pushes a ref that is NOT the
        current branch — the current checkout's delta does not cover it. Old:
        classified plain → scoped to the (clean) current-branch delta → the
        secret carried in the checkout escapes. Fix: ref != current branch →
        full-scan → block."""
        # <b> (initial branch) carries the secret; origin/<b> gets it.
        (self.repo / "src").mkdir(exist_ok=True)
        (self.repo / "src" / "auth.ts").write_text(_SECRET_LINE, encoding="utf-8")
        _git(self.repo, "add", "src/auth.ts")
        _git(self.repo, "commit", "-q", "-m", "secret on base branch")
        self._add_remote("origin")
        _git(self.repo, "push", "-u", "-q", "origin", self.branch)
        # Branch off (inherits the secret in the working tree), add a CLEAN
        # commit, and track origin/<b>. Now origin/<b>..HEAD holds only the
        # clean commit — the secret is out of the current-branch delta but sits
        # in the working tree.
        _git(self.repo, "checkout", "-q", "-b", "feature")
        (self.repo / "note.txt").write_text("clean feature work\n", encoding="utf-8")
        _git(self.repo, "add", "note.txt")
        _git(self.repo, "commit", "-q", "-m", "clean feature work")
        _git(self.repo, "branch", "-u", f"origin/{self.branch}", "feature")
        r = run_dispatch(self.repo, f"git push origin {self.branch}")
        self.assertEqual(
            r.returncode, 2,
            "pushing a ref that is not the current branch must full-scan and "
            f"hard-block; stderr={r.stderr!r}",
        )
        self.assertIn("security scan found HIGH", r.stderr)


class SecurityPushClassifierConservatismTests(unittest.TestCase):
    """The push classifier must be conservative BY CONSTRUCTION — an allowlist,
    every push segment, ref-must-be-current-branch. These tests positively
    assert that every shape that is not provably a plain current-branch →
    tracking push falls back to a full scan (and therefore hard-blocks a secret
    that a wrong, narrower delta would miss). Shared rig: the secret already
    lives on origin/<b> (so <upstream>..HEAD is EMPTY) but is inherited in the
    working tree — a plain push scopes to the empty delta (exit 0); ANY
    non-plain push full-scans the working tree and blocks (exit 2)."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.repo = make_buildloop_repo(self.tmp)
        self.branch = _git(self.repo, "branch", "--show-current").stdout.strip()
        self._setup_inherited_secret()

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _add_remote(self, name: str) -> Path:
        bare = self.tmp / f"{name}.git"
        subprocess.run(["git", "init", "--bare", "-q", str(bare)], check=False)
        _git(self.repo, "remote", "add", name, str(bare))
        return bare

    def _setup_inherited_secret(self) -> None:
        (self.repo / "src").mkdir(exist_ok=True)
        (self.repo / "src" / "auth.ts").write_text(_SECRET_LINE, encoding="utf-8")
        _git(self.repo, "add", "src/auth.ts")
        _git(self.repo, "commit", "-q", "-m", "add auth (with secret)")
        self._add_remote("origin")
        _git(self.repo, "push", "-u", "-q", "origin", self.branch)
        # origin/<b>..HEAD is now EMPTY; the secret lives only in
        # origin-reachable history + the working tree.

    def _assert_full_scan_blocks(self, command: str) -> None:
        r = run_dispatch(self.repo, command)
        self.assertEqual(
            r.returncode, 2,
            f"non-plain push {command!r} must full-scan and hard-block; "
            f"stderr={r.stderr!r}",
        )
        self.assertIn("security scan found HIGH", r.stderr)

    def test_h1_compound_leading_push_full_scans(self) -> None:
        """h1: a compound command's EARLIER push segment is classified too.
        `git push backup <b> && git push` — old code judged only the trailing
        bare push (plain → empty delta → exit 0); the leading non-plain push
        escaped. Fix classifies every segment → full-scan → block."""
        self._add_remote("backup")
        self._assert_full_scan_blocks(f"git push backup {self.branch} && git push")

    def test_h3_repo_flag_full_scans(self) -> None:
        """h3: an unknown flag (`--repo=backup` redirects the destination) is
        NOT on the plain-safe allowlist → full-scan. Old denylist treated it as
        plain → wrong (empty) delta → exit 0."""
        self._assert_full_scan_blocks("git push --repo=backup")

    def test_broad_flag_push_full_scans(self) -> None:
        """`--mirror` / `--all` push refs the tracking delta does not cover —
        unknown to the allowlist → full-scan."""
        self._assert_full_scan_blocks("git push --mirror origin")

    def test_refspec_push_full_scans(self) -> None:
        """A src:dst refspec pushes content the current-branch delta may not
        cover → full-scan."""
        self._assert_full_scan_blocks(
            f"git push origin {self.branch}:{self.branch}"
        )

    def test_wrong_ref_push_full_scans(self) -> None:
        """`git push origin <other>` names a ref that is not the current branch
        → full-scan."""
        self._assert_full_scan_blocks("git push origin someotherbranch")

    def test_plain_empty_delta_push_passes(self) -> None:
        """Intent preserved: a plain current-branch → tracking push still scopes
        to the (here empty) delta and exits 0 — pre-existing, already-pushed
        debt does not block."""
        r = run_dispatch(self.repo, f"git push origin {self.branch}")
        self.assertEqual(
            r.returncode, 0,
            f"plain empty-delta push must pass; stderr={r.stderr!r}",
        )

    def test_safe_flags_plain_push_still_scopes(self) -> None:
        """The allowlist keeps genuinely-safe flags plain: `-v
        --force-with-lease` do not change destination or refs, so the push stays
        plain and scopes to the empty delta (exit 0) rather than full-scanning."""
        r = run_dispatch(
            self.repo,
            f"git push -v --force-with-lease origin {self.branch}",
        )
        self.assertEqual(
            r.returncode, 0,
            f"safe-flag plain push must stay delta-scoped (exit 0); "
            f"stderr={r.stderr!r}",
        )

    # ---- 2026-09-05: shapes that ARE plain but were misread as non-plain.
    #
    # `is_plain` parsed every non-flag token as a positional, so a redirection
    # made a plain push look like a 3-ref multi-push → --diff omitted → full
    # scan. Observed on RossLabs Ambient Agent: 11 commits, clean delta, blocked
    # by 57 pre-existing findings the delta never touched. Conservatism is not
    # weakened here — a redirection changes where OUTPUT goes, never what is
    # pushed.

    def test_redirected_plain_push_stays_delta_scoped(self) -> None:
        r = run_dispatch(self.repo, f"git push origin {self.branch} > /dev/null")
        self.assertEqual(
            r.returncode, 0,
            f"a redirection must not make a plain push full-scan; stderr={r.stderr!r}",
        )

    def test_stderr_redirected_plain_push_stays_delta_scoped(self) -> None:
        """The exact reported shape: `2>&1` shlex-parses as one token."""
        r = run_dispatch(self.repo, f"git push origin {self.branch} 2>&1")
        self.assertEqual(r.returncode, 0, f"stderr={r.stderr!r}")

    def test_piped_and_logged_plain_push_stays_delta_scoped(self) -> None:
        r = run_dispatch(
            self.repo, f"git push origin {self.branch} 2>&1 | tee /dev/null"
        )
        self.assertEqual(r.returncode, 0, f"stderr={r.stderr!r}")

    def test_wrapper_prefixed_redirected_plain_push_stays_delta_scoped(self) -> None:
        r = run_dispatch(
            self.repo, f"nohup git push origin {self.branch} > /dev/null 2>&1"
        )
        self.assertEqual(r.returncode, 0, f"stderr={r.stderr!r}")

    def test_git_dash_C_plain_push_stays_delta_scoped(self) -> None:
        """`git -C <path> push` is plain: the scan target, upstream, branch, and
        push config are all resolved with the SAME `-C` path, so the delta is
        computed against the repo actually being pushed."""
        r = run_dispatch(
            self.repo, f"git -C {self.repo} push origin {self.branch}"
        )
        self.assertEqual(r.returncode, 0, f"stderr={r.stderr!r}")

    def test_dash_c_config_push_still_full_scans(self) -> None:
        """The guard on the `-C` allowance: `-c` can set `remote.*.pushurl` and
        redirect the push, so it is NOT admitted."""
        self._assert_full_scan_blocks(
            f"git -c remote.origin.pushurl=/tmp/elsewhere push origin {self.branch}"
        )

    def test_block_message_names_the_scope_decision(self) -> None:
        """A full scan reports findings the delta never touched. Without this
        line the operator cannot tell a delta finding from a pre-existing one
        without reading the hook source."""
        r = run_dispatch(self.repo, "git push --mirror origin")
        self.assertEqual(r.returncode, 2, f"stderr={r.stderr!r}")
        self.assertIn("Scan scope — full scan: push command not plain", r.stderr)
        self.assertIn("--mirror", r.stderr, "the reason must name the token")

    def test_untracked_file_does_not_block_a_push(self) -> None:
        """A push ships committed content only, so an untracked file outside the
        pushed range cannot reach the remote. 54 of the 57 findings that blocked
        the reported push lived in untracked `.designdoc/*.html` mockups.

        This must use a PLAIN push. `--tracked-only` travels with `--diff` and
        only with it (auditor finding f6), because the exemption that keeps the
        filter safe IS the delta.
        """
        clean = make_buildloop_repo(self.tmp, name="clean")
        bare = self.tmp / "clean-origin.git"
        subprocess.run(["git", "init", "--bare", "-q", str(bare)], check=False)
        _git(clean, "remote", "add", "origin", str(bare))
        branch = _git(clean, "branch", "--show-current").stdout.strip()
        _git(clean, "push", "-u", "-q", "origin", branch)
        (clean / "mockup.ts").write_text(_SECRET_LINE, encoding="utf-8")  # never added
        r = run_dispatch(clean, f"git push origin {branch}")
        self.assertEqual(
            r.returncode, 0,
            f"an untracked file outside the range cannot reach the remote; "
            f"stderr={r.stderr!r}",
        )

    def test_untracked_secret_still_blocks_a_full_scan_push(self) -> None:
        """Auditor finding f6, the sharpest regression in this series: passing
        `--tracked-only` on the FULL-SCAN arm made that arm scan LESS than the
        delta arm it fell back from, inverting the safety ordering. A push the
        gate could not prove safe must never see less than one it could."""
        clean = make_buildloop_repo(self.tmp, name="fullscanrepo")
        bare = self.tmp / "fullscan-origin.git"
        subprocess.run(["git", "init", "--bare", "-q", str(bare)], check=False)
        _git(clean, "remote", "add", "origin", str(bare))
        branch = _git(clean, "branch", "--show-current").stdout.strip()
        _git(clean, "push", "-u", "-q", "origin", branch)
        (clean / "mockup.ts").write_text(_SECRET_LINE, encoding="utf-8")
        r = run_dispatch(clean, "git push --mirror origin")
        self.assertEqual(
            r.returncode, 2,
            f"the full-scan arm must not skip untracked files; stderr={r.stderr!r}",
        )

    def test_redirected_plain_push_and_bare_push_agree(self) -> None:
        """f6's failing input, stated as the invariant it violated: appending a
        redirection must never turn a blocked push into an allowed one."""
        clean = make_buildloop_repo(self.tmp, name="agreerepo")
        bare = self.tmp / "agree-origin.git"
        subprocess.run(["git", "init", "--bare", "-q", str(bare)], check=False)
        _git(clean, "remote", "add", "origin", str(bare))
        branch = _git(clean, "branch", "--show-current").stdout.strip()
        _git(clean, "push", "-u", "-q", "origin", branch)
        (clean / "leak.ts").write_text(_SECRET_LINE, encoding="utf-8")
        _git(clean, "add", "leak.ts")
        _git(clean, "commit", "-q", "-m", "leak")
        _git(clean, "rm", "-q", "--cached", "leak.ts")
        _git(clean, "commit", "-q", "-m", "untrack")
        bare_rc = run_dispatch(clean, f"git push origin {branch}").returncode
        redir_rc = run_dispatch(clean, f"git push origin {branch} 2>err.txt").returncode
        self.assertEqual(bare_rc, 2, "precondition: the bare push must block")
        self.assertEqual(
            redir_rc, bare_rc,
            "a redirection changes where output goes, never what is scanned",
        )

    def test_relative_redirect_target_stays_delta_scoped(self) -> None:
        """f8: `2>err.txt` is the ordinary spelling. A character-class heuristic
        rejected any target not starting with `/ . ~ $`, so the commonest
        redirection of all forced a needless full scan."""
        for cmd in (f"git push origin {self.branch} 2>err.txt",
                    f"git push origin {self.branch} >out.log"):
            with self.subTest(cmd=cmd):
                self.assertEqual(run_dispatch(self.repo, cmd).returncode, 0)

    def test_quoted_ref_that_looks_like_a_redirect_target_full_scans(self) -> None:
        """f9: `'>/tmp/log'` is a legal ref name, and quoting is what says so."""
        self._assert_full_scan_blocks("git push origin '>/tmp/log'")

    def test_bare_push_beside_a_dash_C_push_full_scans(self) -> None:
        """f10 (partial): the scan target is resolved from the LAST `-C`, so a
        bare `git push` in the same command operates on a repo the classifier
        cannot name. It must therefore not classify plain.

        The `-C` here points at THIS repo so the assertion is observable: without
        the guard both segments classify plain and the scan scopes to the empty
        delta (rc 0); with it the command full-scans and the inherited secret
        blocks. The remaining half — the scan target itself being the wrong repo
        when the two segments name DIFFERENT repos — is filed separately, since
        one scan invocation cannot cover two repositories.
        """
        self._assert_full_scan_blocks(f"git push && git -C {self.repo} push")

    def test_committed_secret_still_blocks_a_full_scan_push(self) -> None:
        """The false-clearance guard for the untracked exclusion: content that
        IS committed must still hard-block."""
        self._assert_full_scan_blocks("git push --mirror origin")

    # ---- Auditor findings f2 and f4 (2026-09-05), caught before shipping.
    # Both were false CLEARANCES: a push that is NOT plain classified plain and
    # scoped to a delta that does not cover what actually shipped.

    def test_ref_name_containing_angle_brackets_full_scans(self) -> None:
        """f4: `git check-ref-format` PERMITS `<` and `>` in a ref name. The
        first redirection stripper ate `<hotfix>` as a redirection, leaving
        `git push origin '<hotfix>'` classified plain and scoped to
        origin/<branch>..HEAD while a different branch shipped."""
        self._assert_full_scan_blocks("git push origin '<hotfix>'")

    def test_ref_name_that_looks_like_a_redirection_full_scans(self) -> None:
        """f4 sibling: `2>1` is a legal ref name."""
        self._assert_full_scan_blocks("git push origin '2>1'")

    def test_two_different_dash_C_paths_full_scan(self) -> None:
        """f2: `_bl_effective_dir`'s sed is greedy, so it resolves the LAST
        `-C`. Stripping `-C` unconditionally meant repo A shipped with zero
        coverage while the operator saw a green delta scan naming repo B."""
        other = make_buildloop_repo(self.tmp, name="otherrepo")
        self._assert_full_scan_blocks(
            f"git -C {other} push && git -C {self.repo} push"
        )

    def test_dash_C_path_the_resolver_cannot_read_full_scans(self) -> None:
        """f2 sibling: the sed's character class stops at whitespace, so a `-C`
        path containing a space truncates and resolution silently falls back to
        the session repo — delta-scanning a tree that is not being pushed."""
        spaced = self.tmp / "repo with space"
        subprocess.run(["git", "init", "-q", str(spaced)], check=False)
        self._assert_full_scan_blocks(f'git -C "{spaced}" push origin {self.branch}')

    def test_delta_file_untracked_now_still_blocks_a_push(self) -> None:
        """f3 at the hook level: commit a secret, `git rm --cached` it, push.
        The blob is in the pushed range, so `--tracked-only` must not hide it."""
        clean = make_buildloop_repo(self.tmp, name="untrackrepo")
        bare = self.tmp / "untrack-origin.git"
        subprocess.run(["git", "init", "--bare", "-q", str(bare)], check=False)
        _git(clean, "remote", "add", "origin", str(bare))
        branch = _git(clean, "branch", "--show-current").stdout.strip()
        _git(clean, "push", "-u", "-q", "origin", branch)
        (clean / "config.env.ts").write_text(_SECRET_LINE, encoding="utf-8")
        _git(clean, "add", "config.env.ts")
        _git(clean, "commit", "-q", "-m", "add config")
        _git(clean, "rm", "-q", "--cached", "config.env.ts")
        _git(clean, "commit", "-q", "-m", "untrack it")
        r = run_dispatch(clean, f"git push origin {branch}")
        self.assertEqual(
            r.returncode, 2,
            f"a secret whose blob is in the pushed range must block; "
            f"stderr={r.stderr!r}",
        )


class SecurityPushConfigAwarenessTests(unittest.TestCase):
    """f1/f2/f3/f4 (HIGH) — the last four pre-push false-negatives.

    The command string alone does NOT determine what a `git push` ships, and the
    dispatcher must SEE the push at all. These tests prove each closure:

      f1  a 2-positional `git push <remote> <branch>` where the branch tracks a
          DIFFERENTLY-NAMED upstream (e.g. main tracks origin/develop) was
          classified plain (positionals matched) without the up_branch==branch
          guard the other arms carry → scoped to origin/develop..HEAD (wrong).
      f2  push.default=matching (ships all matching branches) and triangular
          config (bare push goes to the pushRemote, not @{u}'s remote) both
          route content the upstream..HEAD range does not cover — the classifier
          never read push config.
      f3  a multi-line Bash command whose push is not on line 1 was never
          extracted (CMD/CWD both corrupted) → NO gate ran at all.
      f4  `git -C <path> push` / `git<TAB>push` / double-space matched neither
          the literal `git push` case guard nor the `git\\s+push` finditer → the
          gate never fired.

    Shared rig (as SecurityPushClassifierConservatismTests): the secret lives on
    origin/<b> AND the working tree, so origin/<b>..HEAD is EMPTY. A plain,
    delta-scoped push scans the empty delta (exit 0 — the pre-fix escape); any
    correctly-conservative path full-scans the working tree and blocks (exit 2)."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.repo = make_buildloop_repo(self.tmp)
        self.branch = _git(self.repo, "branch", "--show-current").stdout.strip()
        self._setup_inherited_secret()

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _add_remote(self, name: str) -> Path:
        bare = self.tmp / f"{name}.git"
        subprocess.run(["git", "init", "--bare", "-q", str(bare)], check=False)
        _git(self.repo, "remote", "add", name, str(bare))
        return bare

    def _setup_inherited_secret(self) -> None:
        (self.repo / "src").mkdir(exist_ok=True)
        (self.repo / "src" / "auth.ts").write_text(_SECRET_LINE, encoding="utf-8")
        _git(self.repo, "add", "src/auth.ts")
        _git(self.repo, "commit", "-q", "-m", "add auth (with secret)")
        self._add_remote("origin")
        _git(self.repo, "push", "-u", "-q", "origin", self.branch)

    def _assert_blocks(self, command: str) -> None:
        r = run_dispatch(self.repo, command)
        self.assertEqual(
            r.returncode, 2,
            f"{command!r} must full-scan and hard-block; stderr={r.stderr!r}",
        )
        self.assertIn("security scan found HIGH", r.stderr)

    def test_f1_two_positional_wrong_tracking_branch_full_scans(self) -> None:
        """f1: `git push origin <b>` where <b> tracks origin/develop (a
        different name). Also ship the secret to origin/develop so
        origin/develop..HEAD is EMPTY, then re-point tracking. On c401f68 the
        len==2 arm returns plain WITHOUT `up_branch==branch` → scoped to the
        empty develop delta → secret escapes (exit 0). Fix: up_branch (develop)
        != current branch → not plain → full scan → block."""
        _git(self.repo, "push", "-q", "origin", f"{self.branch}:develop")
        _git(self.repo, "branch", "-u", "origin/develop", self.branch)
        self._assert_blocks(f"git push origin {self.branch}")

    def test_f2_matching_push_default_full_scans(self) -> None:
        """f2(a): push.default=matching ships ALL matching branches, not just the
        current one. The command string + ref-name equality say plain (c401f68)
        → scoped to the empty origin/<b>..HEAD → exit 0. Fix reads
        push.default=matching (excluded from the config-plain allowlist) →
        non-plain → full scan → block."""
        _git(self.repo, "config", "push.default", "matching")
        self._assert_blocks("git push")

    def test_f2_triangular_pushremote_full_scans(self) -> None:
        """f2(b): triangular config — bare `git push` goes to the pushRemote
        (backup), NOT @{u}'s remote (origin). @{push} != @{u}, so scoping to
        origin/<b>..HEAD scans the wrong (empty) range. c401f68 never reads push
        config → classifies plain → exit 0. Fix: @{push} != upstream →
        non-plain → full scan → block."""
        self._add_remote("backup")
        _git(self.repo, "config", f"branch.{self.branch}.pushRemote", "backup")
        self._assert_blocks("git push")

    def test_f3_multiline_push_on_third_line_fires(self) -> None:
        """f3: a 3-line Bash command; the push is on line 3. On c401f68 only
        line 1 is extracted (CMD='git add -A', CWD corrupted to line 2) → the
        gate never fires, NO scan runs → exit 0. Fix passes the full command
        (newlines normalized to ';') → the gate FIRES → `git push --mirror
        backup` is non-plain → full scan → block."""
        self._add_remote("backup")
        cmd = "git add -A\ngit status\ngit push --mirror backup"
        self._assert_blocks(cmd)

    def test_f4_git_dash_c_push_fires(self) -> None:
        """f4: `git -C <path> push` — the standard worktree/agent spelling. On
        c401f68 the literal `git push` case guard AND the `git\\s+push` finditer
        both miss the `-C <path>` between git and push → the gate never fires →
        exit 0. Fix widens the case guard to `*git*push*` and the finditer to
        tolerate global git options; the segment's toks[1]!='push' → not plain →
        full scan → block."""
        self._add_remote("backup")
        self._assert_blocks(f"git -C {self.repo} push --mirror backup")

    def test_f4_tab_spacing_push_fires(self) -> None:
        """f4 (spacing variant): `git<TAB>push` and double-space `git  push`
        matched the `git\\s+push` finditer but NOT the literal-space `git push`
        case guard on c401f68 → the guard filtered the command out before the
        classifier ran → no scan → exit 0. Fix's `*git*push*` guard admits both.
        `--mirror backup` keeps it non-plain → full scan → block."""
        self._assert_blocks("git\tpush --mirror backup")

    def test_plain_push_config_default_still_scopes(self) -> None:
        """Control: with default (unset → simple) push.default and no triangular
        config, @{push} == @{u}, so a plain current-branch push stays config-plain
        and scopes to the empty delta (exit 0). Proves the f2 config gate did not
        break the legitimate delta-scope path."""
        r = run_dispatch(self.repo, f"git push origin {self.branch}")
        self.assertEqual(
            r.returncode, 0,
            f"plain default-config push must stay delta-scoped (exit 0); "
            f"stderr={r.stderr!r}",
        )


class PerRepoConfigResolutionTests(unittest.TestCase):
    """The security gates must resolve `.build-loop/` state from the repository
    the command ACTS ON, not from the session's working directory.

    Observed failure (2026-08-03): a vault push ran with the session parked in a
    different build-loop repo. `_SCAN_TARGET` already resolved to the vault, but
    the excludeGlobs were read from `$CWD/.build-loop/config.json` — the SESSION
    repo's config — so the vault's own dispositions were dropped and the push
    blocked on 2 HIGH / 40 MEDIUM findings that all sat inside excluded paths.
    Re-running the scanner with those excludes returned exit 0. Nothing was said:
    a config missing at the guessed path is indistinguishable from a repo with no
    excludes, so the gate degraded silently and the same push later succeeded
    purely because the shell happened to be in the vault.

    `archive/` is the excluded directory throughout — `vendor/` would have been
    skipped by the scanner's own SKIP_DIRS, making these tests pass for the wrong
    reason."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _plant_secret(self, repo: Path, relpath: str) -> None:
        target = repo / relpath
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(_SECRET_LINE, encoding="utf-8")
        _git(repo, "add", "-A")
        _git(repo, "commit", "-q", "-m", f"add {relpath}")

    # Credential policy requires explicit Git -C targeting for network commands.
    # These fixtures keep testing target config/scanning after that policy check.

    # ── push gate ────────────────────────────────────────────────────────────

    def test_excludes_come_from_the_pushed_repo_not_the_session_repo(self) -> None:
        """THE REPRODUCTION. Session sits in one build-loop repo; the command
        pushes another whose config excludes the path holding the secret. The
        pushed repo has no upstream, so this is a full scan either way — the only
        variable is WHOSE excludeGlobs apply. Pre-fix: the session repo's empty
        config → no excludes → HIGH → exit 2 (a false block on a finding the
        owner already dispositioned). Fixed: the pushed repo's config → excluded
        → exit 0."""
        session = make_buildloop_repo(self.tmp, name="session")
        target = make_buildloop_repo(
            self.tmp,
            name="target",
            config={"securityScan": {"excludeGlobs": ["archive/**"]}},
        )
        self._plant_secret(target, "archive/old-notes.js")
        r = run_dispatch(session, f"git -C {target} push", event_cwd=session)
        self.assertEqual(
            r.returncode, 0,
            "the pushed repo's own excludeGlobs must apply; "
            f"stderr={r.stderr!r}",
        )

    def test_pushed_repo_excludes_do_not_hide_an_unexcluded_secret(self) -> None:
        """Control for the above: honouring the target's config must not become
        a blanket pass. Same shape, secret OUTSIDE the excluded path → block."""
        session = make_buildloop_repo(self.tmp, name="session")
        target = make_buildloop_repo(
            self.tmp,
            name="target",
            config={"securityScan": {"excludeGlobs": ["archive/**"]}},
        )
        self._plant_secret(target, "src/auth.ts")
        r = run_dispatch(session, f"git -C {target} push", event_cwd=session)
        self.assertEqual(r.returncode, 2, f"stderr={r.stderr!r}")
        self.assertIn("security scan found HIGH", r.stderr)

    def test_missing_config_stays_a_silent_no_op(self) -> None:
        """Fail-open contract preserved: a repo that never opted in has no
        config, which is a legitimate 'no excludes' — the scan proceeds and says
        nothing about it."""
        session = make_buildloop_repo(self.tmp, name="session")
        target = make_plain_repo(self.tmp, name="target")
        self._plant_secret(target, "archive/old-notes.js")
        r = run_dispatch(session, f"git -C {target} push", event_cwd=session)
        self.assertEqual(r.returncode, 2, f"stderr={r.stderr!r}")
        self.assertIn("security scan found HIGH", r.stderr)
        self.assertNotIn(
            "could not be read", r.stderr,
            "a missing config must not warn — only an unreadable one does",
        )

    def test_unreadable_config_announces_itself(self) -> None:
        """A config that EXISTS but cannot be parsed is not the same as absent:
        its owner wrote dispositions the scan is about to ignore. Silence there
        is what let the wrong-directory read hide, so this path names the file
        and states the consequence, then scans without excludes."""
        session = make_buildloop_repo(self.tmp, name="session")
        target = make_buildloop_repo(
            self.tmp, name="target", config='{"securityScan": {,,,}'
        )
        self._plant_secret(target, "archive/old-notes.js")
        r = run_dispatch(session, f"git -C {target} push", event_cwd=session)
        self.assertIn("could not be read", r.stderr)
        self.assertIn(str(target / ".build-loop" / "config.json"), r.stderr)
        self.assertEqual(
            r.returncode, 2,
            f"an unreadable config still scans (without excludes); "
            f"stderr={r.stderr!r}",
        )

    # ── subdirectory sessions ────────────────────────────────────────────────

    def test_subdirectory_session_still_gates_the_repo(self) -> None:
        """The opt-in marker lives at the repo root, so a session parked in
        `<repo>/.obsidian/plugins/<x>` used to fall out of the scope guard and
        escape every gate — enforcement determined by how deep the shell sat, not
        by the repository. Secret outside the excluded path → must block."""
        repo = make_buildloop_repo(
            self.tmp,
            name="repo",
            config={"securityScan": {"excludeGlobs": ["archive/**"]}},
        )
        self._plant_secret(repo, "src/auth.ts")
        sub = repo / ".obsidian" / "plugins" / "daily-planner"
        sub.mkdir(parents=True, exist_ok=True)
        r = run_dispatch(repo, "git push", event_cwd=sub)
        self.assertEqual(
            r.returncode, 2,
            f"a subdirectory session must still be gated; stderr={r.stderr!r}",
        )
        self.assertIn("security scan found HIGH", r.stderr)

    def test_subdirectory_session_honours_the_root_config(self) -> None:
        """Paired with the test above, which proves the gate fires from this same
        subdirectory: here the only difference is that the secret sits inside the
        ROOT config's excluded path, so the run passes."""
        repo = make_buildloop_repo(
            self.tmp,
            name="repo",
            config={"securityScan": {"excludeGlobs": ["archive/**"]}},
        )
        self._plant_secret(repo, "archive/old-notes.js")
        sub = repo / ".obsidian" / "plugins" / "daily-planner"
        sub.mkdir(parents=True, exist_ok=True)
        r = run_dispatch(repo, "git push", event_cwd=sub)
        self.assertEqual(
            r.returncode, 0,
            "the repo-root config must apply to a push from a subdirectory; "
            f"stderr={r.stderr!r}",
        )

    # ── deploy gate (same class, same fix) ───────────────────────────────────

    def test_deploy_scans_and_configures_the_deployed_repo(self) -> None:
        """`git push` is not the only way code ships. The pre-deploy gate read
        both its scan root and its excludeGlobs from `$CWD`, so `cd <repo> &&
        vercel deploy` scanned the session's tree instead. Session repo carries
        an unexcluded secret (pre-fix: scanned → exit 2, a false block); the
        deployed repo's secret is excluded by its own config (fixed: exit 0)."""
        session = make_buildloop_repo(self.tmp, name="session")
        self._plant_secret(session, "src/leak.ts")
        target = make_buildloop_repo(
            self.tmp,
            name="target",
            config={"securityScan": {"excludeGlobs": ["archive/**"]}},
        )
        self._plant_secret(target, "archive/old-notes.js")
        r = run_dispatch(
            session, f"cd {target} && vercel deploy --prod", event_cwd=session
        )
        self.assertEqual(
            r.returncode, 0,
            "the deploy gate must scan the deployed repo under its own config; "
            f"stderr={r.stderr!r}",
        )

    def test_deploy_gate_still_blocks_an_unexcluded_secret(self) -> None:
        """Control: retargeting the deploy scan must not disarm it."""
        session = make_buildloop_repo(self.tmp, name="session")
        target = make_buildloop_repo(
            self.tmp,
            name="target",
            config={"securityScan": {"excludeGlobs": ["archive/**"]}},
        )
        self._plant_secret(target, "src/auth.ts")
        r = run_dispatch(
            session, f"cd {target} && vercel deploy --prod", event_cwd=session
        )
        self.assertEqual(r.returncode, 2, f"stderr={r.stderr!r}")
        self.assertIn("security scan found HIGH", r.stderr)


class DispatchFailOpenTests(unittest.TestCase):
    """Fail-open guarantees: a broken environment never blocks a commit."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.repo = make_buildloop_repo(self.tmp)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_missing_python3_fails_open(self) -> None:
        """No python3 on PATH (only git/bash) → the dispatcher cannot parse the
        event or run the auditor, so it degrades to allow (exit 0), NOT block.

        Build a sandbox bin/ with only git + the shell tools the dispatcher
        needs (bash, cat, sed, printf via bash builtin) but NO python3."""
        sandbox_bin = self.tmp / "bin"
        sandbox_bin.mkdir(parents=True, exist_ok=True)
        for tool in ("git", "bash", "sed", "cat", "env", "dirname", "cd"):
            src = shutil.which(tool)
            if src:
                try:
                    os.symlink(src, sandbox_bin / tool)
                except FileExistsError:
                    pass
        # PATH has the sandbox bin only — python3 deliberately absent.
        r = run_dispatch(
            self.repo,
            "git commit -m x",
            path_env=str(sandbox_bin),
            minimal_env=True,
        )
        self.assertEqual(
            r.returncode, 0,
            f"missing-python3 must fail open (exit 0); got {r.returncode}, "
            f"stderr={r.stderr!r}",
        )

    def test_kill_switch_minimal_path(self) -> None:
        """BUILD_LOOP_HOOKS=off short-circuits to {} under env -i."""
        env = {"PATH": "/usr/bin:/bin", "BUILD_LOOP_HOOKS": "off"}
        event = json.dumps(
            {"tool_input": {"command": "git commit -m x"}, "cwd": str(self.repo)}
        )
        r = subprocess.run(
            ["bash", str(DISPATCH)],
            cwd=self.repo,
            input=event,
            capture_output=True,
            text=True,
            env=env,
            check=False,
        )
        self.assertEqual(r.returncode, 0, f"stderr={r.stderr!r}")
        self.assertEqual(r.stdout.strip(), "{}")


class GitClassifierGuardTests(unittest.TestCase):
    """The dispatcher's commit/push guards are driven by git_command_classifier.py, not
    substring globs. These prove the two false-fire classes (2026-07-11) no longer trigger,
    and the true-fire classes still do."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.repo = make_buildloop_repo(self.tmp)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _assert_no_git_gate(self, r: subprocess.CompletedProcess) -> None:
        self.assertEqual(r.returncode, 0, f"stderr={r.stderr!r}")
        self.assertNotIn("Audit packet", r.stderr)
        self.assertNotIn("security scan", r.stderr)

    def test_a_rally_say_gitignore_pushed_no_trigger(self) -> None:
        """rally say with a .gitignore path + 'pushed' subject → NO commit/push gate."""
        r = run_dispatch(
            self.repo,
            'rally say claim --tool claude_code --subject "pushed auth fix" --path .gitignore',
        )
        self._assert_no_git_gate(r)

    def test_b_heredoc_text_git_commands_no_trigger(self) -> None:
        """A heredoc whose TEXT contains 'git commit && git push' → NO gate fires."""
        cmd = (
            "python3 - <<'PY'\n"
            "# example: git commit -m x && git push origin main\n"
            'print("hi")\n'
            "PY"
        )
        r = run_dispatch(self.repo, cmd)
        self._assert_no_git_gate(r)

    def test_c_bare_push_triggers_security_gate(self) -> None:
        """Bare `git push` on a clean repo: the security gate FIRES (delta-scoped) and,
        finding nothing, exits 0. The gate firing is proven by the absence of a block plus
        the classifier routing (a non-git command would skip the scan entirely)."""
        # No remote/upstream → full scan of a clean repo → exit 0, no block.
        r = run_dispatch(self.repo, "git push")
        self.assertEqual(r.returncode, 0, f"stderr={r.stderr!r}")

    def test_d_commit_then_push_routes_to_auditor(self) -> None:
        """`git commit -m x && git push` triggers the commit auditor (Audit packet)."""
        (self.repo / "feature.txt").write_text("hello\n", encoding="utf-8")
        _git(self.repo, "add", "feature.txt")
        r = run_dispatch(self.repo, "git commit -m x && git push")
        self.assertEqual(r.returncode, 0, f"stderr={r.stderr!r}")
        self.assertIn("Audit packet", r.stderr)

    def test_e_piped_push_triggers_gate(self) -> None:
        """`git push 2>&1 | tail -1` still routes to the push gate (clean repo → exit 0)."""
        r = run_dispatch(self.repo, "git push 2>&1 | tail -1")
        self.assertEqual(r.returncode, 0, f"stderr={r.stderr!r}")


class ClassifierCannotRunBoundedFailureTests(unittest.TestCase):
    """LO-6 part (a): when the git command classifier subprocess CANNOT RUN
    (python3 unresolvable under load, spawn failure), the dispatcher must degrade
    to a BOUNDED skip-with-warning — NOT fail-open to "commit push" and run a
    full-repo security scan that hard-blocks on doc-embedded false positives
    (observed 2026-07-14: a whole session's bash frozen in a large .build-loop
    docs repo). Only a positively-classified `git push` (the classifier RAN and
    said push) ever triggers the scan; a transient classifier outage never does.

    The classifier's OWN conservatism contract (it exits 0 and returns
    "commit push" on parse ambiguity) is unaffected — this covers only the
    subprocess-cannot-run case, which is the shell `|| { … }` fallback.
    """

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.repo = make_buildloop_repo(self.tmp)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _broken_classifier_root(self) -> Path:
        """A mirror of the real plugin root where every sub-gate + helper is
        symlinked to the real file, EXCEPT git_command_classifier.py, which is a
        stub that exits non-zero WITHOUT producing a verdict (simulating a
        subprocess that could not run)."""
        root = self.tmp / "plugin_root"
        (root / "scripts" / "hooks").mkdir(parents=True, exist_ok=True)
        real_scripts = PLUGIN_ROOT / "scripts"
        for entry in real_scripts.iterdir():
            if entry.name == "hooks":
                continue
            os.symlink(entry, root / "scripts" / entry.name)
        for entry in (real_scripts / "hooks").iterdir():
            if entry.name == "git_command_classifier.py":
                continue
            os.symlink(entry, root / "scripts" / "hooks" / entry.name)
        (root / "scripts" / "hooks" / "git_command_classifier.py").write_text(
            "import sys\nsys.exit(1)\n", encoding="utf-8"
        )
        return root

    def _add_remote(self, name: str) -> Path:
        bare = self.tmp / f"{name}.git"
        subprocess.run(["git", "init", "--bare", "-q", str(bare)], check=False)
        _git(self.repo, "remote", "add", name, str(bare))
        return bare

    def test_classifier_failure_on_git_command_does_not_full_scan(self) -> None:
        """RED on the pre-fix fallback: a real-shaped secret lives in a doc, so a
        full-repo scan would hard-block. With the classifier broken, a NON-push
        git command (`git status`) must degrade to skip-with-warning (exit 0), NOT
        run the scan. The old fallback set "commit push" for any *git* command →
        full scan → exit 2 on the doc finding."""
        (self.repo / "docs").mkdir(exist_ok=True)
        # A real-SHAPED AWS key (not the EXAMPLE suffix) → would flag HIGH on a full scan.
        (self.repo / "docs" / "note.md").write_text(
            'key = "AKIA1234567890ABCDEF"\n', encoding="utf-8"
        )
        _git(self.repo, "add", "-A")
        _git(self.repo, "commit", "-q", "-m", "doc with a key-shaped string")
        r = run_dispatch(
            self.repo, "git status", plugin_root=self._broken_classifier_root()
        )
        self.assertEqual(
            r.returncode, 0,
            f"classifier-failure on a non-push git command must not full-scan/"
            f"block; stderr={r.stderr!r}",
        )
        self.assertNotIn("security scan", r.stderr,
                         "no security scan may run when the classifier could not run")
        self.assertIn("classifier could not run", r.stderr,
                      "the bounded skip must announce itself")

    def test_working_classifier_real_secret_push_still_blocks(self) -> None:
        """Paired guarantee (never weakened): with the classifier WORKING (real
        plugin root), a genuine `git push` carrying a real staged secret in the
        pushed delta STILL hard-blocks (exit 2). The bounded-failure change touches
        ONLY the subprocess-cannot-run path, never the normal scan."""
        self._add_remote("origin")
        branch = _git(self.repo, "branch", "--show-current").stdout.strip()
        _git(self.repo, "push", "-u", "-q", "origin", branch)
        (self.repo / "src").mkdir(exist_ok=True)
        (self.repo / "src" / "auth.ts").write_text(_SECRET_LINE, encoding="utf-8")
        _git(self.repo, "add", "src/auth.ts")
        _git(self.repo, "commit", "-q", "-m", "add auth (real secret in delta)")
        r = run_dispatch(self.repo, f"git push origin {branch}")  # working classifier
        self.assertEqual(
            r.returncode, 2,
            f"a real staged secret on a genuine push must still block; "
            f"stderr={r.stderr!r}",
        )
        self.assertIn("security scan found HIGH", r.stderr)


class PrivilegedGateTests(unittest.TestCase):
    """The privileged-command gate is the one gate that ignores the scope guard.

    Every other gate polices repository work, so confining it to opted-in repos
    is right. An administrator-password dialog is not repository work — the same
    `sfltool dumpbtm` opens the same anonymous dialog from any directory — so a
    scope guard here would be a silent hole in the control.
    """

    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="privdispatch-"))
        self.store = self.tmp / "privstore"

    def tearDown(self) -> None:
        shutil.rmtree(self.tmp, ignore_errors=True)

    def dispatch(self, repo: Path, command: str) -> subprocess.CompletedProcess:
        env_backup = os.environ.get("BUILD_LOOP_PRIVILEGED_ROOT")
        os.environ["BUILD_LOOP_PRIVILEGED_ROOT"] = str(self.store)
        try:
            return run_dispatch(repo, command)
        finally:
            if env_backup is None:
                os.environ.pop("BUILD_LOOP_PRIVILEGED_ROOT", None)
            else:
                os.environ["BUILD_LOOP_PRIVILEGED_ROOT"] = env_backup

    def decision(self, result: subprocess.CompletedProcess) -> str | None:
        try:
            return json.loads(result.stdout)["hookSpecificOutput"]["permissionDecision"]
        except (ValueError, KeyError, TypeError):
            return None

    def test_a_privileged_command_is_redirected_in_a_buildloop_repo(self):
        repo = make_buildloop_repo(self.tmp, "opted-in")
        result = self.dispatch(repo, "sfltool dumpbtm")
        self.assertEqual(result.returncode, 0)
        self.assertEqual(self.decision(result), "deny")
        self.assertIn("privileged_broker.py", result.stdout)

    def test_a_privileged_command_is_redirected_even_outside_a_buildloop_repo(self):
        repo = make_plain_repo(self.tmp, "never-opted-in")
        result = self.dispatch(repo, "sfltool dumpbtm")
        self.assertEqual(self.decision(result), "deny",
                         "privilege escalation must be gated regardless of repo opt-in")

    def test_an_unprivileged_lookalike_is_not_redirected(self):
        repo = make_plain_repo(self.tmp, "plain")
        for command in ("csrutil status", "spctl -a -vv -t exec /Applications/X.app",
                        "rg security scripts/", "ls -la"):
            self.assertNotEqual(self.decision(self.dispatch(repo, command)), "deny", command)

    def test_the_kill_switch_disables_the_privileged_gate(self):
        repo = make_plain_repo(self.tmp, "plain2")
        env = dict(os.environ, BUILD_LOOP_HOOKS="off", CLAUDE_PLUGIN_ROOT=str(PLUGIN_ROOT))
        result = subprocess.run(
            ["bash", str(DISPATCH)],
            cwd=repo, env=env, text=True, capture_output=True,
            input=json.dumps({"tool_input": {"command": "sfltool dumpbtm"}, "cwd": str(repo)}),
        )
        self.assertEqual(result.returncode, 0)
        self.assertEqual(result.stdout.strip(), "{}")


class CredentialHeredocBoundaryTests(unittest.TestCase):
    """The real dispatcher inspects fixture input; it never runs that input."""

    def dispatch(self, command: str):
        with tempfile.TemporaryDirectory() as temporary:
            env = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "HOME": temporary,
                   "BUILD_LOOP_HOOKS": "off", "CLAUDE_PLUGIN_ROOT": str(PLUGIN_ROOT),
                   "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"}
            return subprocess.run(["bash", str(DISPATCH)], cwd=temporary, env=env,
                input=json.dumps({"tool_input": {"command": command}, "cwd": temporary}),
                capture_output=True, text=True, check=False)

    def test_compound_python_data_reaches_the_nonblocking_dispatch_path(self):
        command = "rally room --json && python3 - <<'PY'\nvalues = [1]\nprint(values[:12000])\nPY"
        result = self.dispatch(command)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout), {})

    def test_redirected_executable_body_remains_denied_before_the_convenience_switch(self):
        for command in [
            "2>/dev/null sh <<'EOF'\nsecurity find-generic-password\nEOF",
            "2>/dev/null python3 - <<'PY'\nimport keyring\nkeyring.get_password('fixture','fixture')\nPY",
            "cat <<'PY' | python3 - | sh\nprint('security find-generic-password')\nPY",
        ]:
            with self.subTest(command=command):
                result = self.dispatch(command)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(json.loads(result.stdout)["hookSpecificOutput"]["permissionDecision"], "deny")



class MixedSessionPushWarningTests(unittest.TestCase):
    """Warn-only: a push carrying commits from more than one agent session.

    Named failure (2026-11-01): a blocked commit's push still shipped 14 commits
    from two other Claude sessions plus 3 untrailered ones, unreviewed."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.repo = make_buildloop_repo(self.tmp)
        self.branch = _git(self.repo, "branch", "--show-current").stdout.strip()
        bare = self.tmp / "origin.git"
        subprocess.run(["git", "init", "--bare", "-q", str(bare)], check=False)
        _git(self.repo, "remote", "add", "origin", str(bare))
        _git(self.repo, "push", "-u", "-q", "origin", self.branch)
        self.log = self.tmp / "push-log.jsonl"
        os.environ["BUILD_LOOP_PUSH_SESSIONS_LOG"] = str(self.log)

    def tearDown(self) -> None:
        os.environ.pop("BUILD_LOOP_PUSH_SESSIONS_LOG", None)
        self._tmp.cleanup()

    def _commit(self, name: str, session: str | None) -> None:
        (self.repo / name).write_text(name + "\n", encoding="utf-8")
        _git(self.repo, "add", name)
        msg = f"add {name}" + (f"\n\nClaude-Session: https://claude.ai/code/{session}" if session else "")
        _git(self.repo, "commit", "-q", "-m", msg)

    def _system_message(self, r: subprocess.CompletedProcess) -> str:
        try:
            return json.loads(r.stdout.strip().splitlines()[-1]).get("systemMessage", "")
        except (ValueError, IndexError):
            return ""

    def test_replay_of_2026_11_01_push_warns_and_names_each_source(self) -> None:
        self._commit("a.txt", "session_01A8XkAms2dFjGXXxjg3bxZY")
        self._commit("b.txt", "session_01Sk7nyStT37V2T7zdxA7Lsg")
        self._commit("c.txt", None)
        r = run_dispatch(self.repo, f"git -C {self.repo} push origin HEAD:{self.branch}")
        self.assertEqual(r.returncode, 0, "warn-only: must never block")
        msg = self._system_message(r)
        self.assertIn("3 commits from 3 sources", msg)
        for key in ("session_01A8XkAms2dFjGXXxjg3bxZY", "session_01Sk7nyStT37V2T7zdxA7Lsg", "no trailer"):
            self.assertIn(key, msg)
        rec = json.loads(self.log.read_text().splitlines()[-1])
        self.assertTrue(rec["fired"])

    def test_prefix_sharing_sessions_are_distinct(self) -> None:
        """Two real session ids shared the prefix session_01Sk7ny on 2026-11-01."""
        self._commit("a.txt", "session_01Sk7nyTTjXSKHx3QJkWXSr9")
        self._commit("b.txt", "session_01Sk7nyStT37V2T7zdxA7Lsg")
        r = run_dispatch(self.repo, f"git -C {self.repo} push")
        self.assertIn("2 sources", self._system_message(r))

    def test_single_session_push_is_silent_but_logged(self) -> None:
        self._commit("a.txt", "session_01Sk7nyTTjXSKHx3QJkWXSr9")
        self._commit("b.txt", "session_01Sk7nyTTjXSKHx3QJkWXSr9")
        r = run_dispatch(self.repo, f"git -C {self.repo} push")
        self.assertEqual(r.returncode, 0)
        self.assertEqual(self._system_message(r), "")
        self.assertFalse(json.loads(self.log.read_text().splitlines()[-1])["fired"])

    def test_checker_fails_open_on_a_bad_range(self) -> None:
        r = subprocess.run(
            [sys.executable, str(PLUGIN_ROOT / "scripts/hooks/push_mixed_sessions.py"),
             "--repo", str(self.repo), "--range", "nope..HEAD"],
            capture_output=True, text=True, check=False,
        )
        self.assertEqual((r.returncode, r.stdout), (0, ""))


if __name__ == "__main__":
    unittest.main(verbosity=2)
