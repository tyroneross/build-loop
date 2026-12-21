#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2025-2026 Tyrone Ross, Jr <46267523+tyroneross@users.noreply.github.com>
# SPDX-License-Identifier: Apache-2.0
"""Tests for scripts/sync_plugin_cache.py."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
SCRIPT = HERE / "sync_plugin_cache.py"


def write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def run(args: list[str]) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, str(SCRIPT), *args],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        check=False,
    )


def git(repo: Path, args: list[str]) -> None:
    subprocess.run(["git", *args], cwd=str(repo), check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)


def init_repo(repo: Path) -> None:
    git(repo, ["init"])
    git(repo, ["config", "user.email", "test@example.com"])
    git(repo, ["config", "user.name", "Test User"])


def commit_all(repo: Path, message: str = "initial") -> None:
    git(repo, ["add", "."])
    git(repo, ["commit", "-m", message])


def write_dual_plugin(repo: Path, version: str = "1.0.0") -> None:
    write(repo / ".claude-plugin/plugin.json", json.dumps({"name": "build-loop", "version": version}))
    write(
        repo / ".codex-plugin/plugin.json",
        json.dumps({"name": "build-loop", "version": version, "skills": "./skills"}),
    )
    write(repo / "AGENTS.md", "# Agents\n")
    write(repo / "README.md", "committed\n")
    write(repo / "commands/build-loop.md", "---\ndescription: build\n---\n")
    write(repo / "skills/build-loop/SKILL.md", "---\nname: build-loop\n---\n")
    write(repo / "hooks/hooks.json", "{}\n")


class SyncPluginCacheTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.source = self.root / "source"
        self.source.mkdir()
        init_repo(self.source)
        write_dual_plugin(self.source)
        commit_all(self.source)
        self.claude_cache = self.root / "claude-cache"
        self.codex_cache = self.root / "codex-cache"

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_full_sync_retains_archive_and_source_choice(self):
        import sync_plugin_cache
        write(self.codex_cache / 'old.txt', 'keep original')
        receipt = {'source_kind': 'local', 'source': str(self.source)}
        write(self.codex_cache / '.et-source-receipt.json', json.dumps(receipt))
        sync_plugin_cache.sync_full_tree(self.source, self.codex_cache, False)
        archives = list(self.codex_cache.parent.glob('.et-previous-*'))
        self.assertEqual(len(archives), 1)
        self.assertEqual((archives[0] / 'old.txt').read_text(), 'keep original')
        self.assertEqual(json.loads((self.codex_cache / '.et-source-receipt.json').read_text()), receipt)

    def test_tree_fingerprint_frames_names_modes_and_content(self):
        import sync_plugin_cache as sync
        a, b = self.root / 'tree-a', self.root / 'tree-b'
        write(a / 'a', '')
        write(a / 'b', 'X')
        write(b / 'a', 'b420X')
        self.assertNotEqual(sync.tree_fingerprint(a), sync.tree_fingerprint(b))

    def test_staging_copy_failure_removes_partial_tree(self):
        from unittest.mock import patch
        import sync_plugin_cache as sync
        def fail_copy(source, target, **kwargs):
            write(Path(target) / 'partial', 'partial')
            raise OSError('injected copy failure')
        with patch.object(sync.shutil, 'copytree', side_effect=fail_copy):
            with self.assertRaisesRegex(OSError, 'injected'):
                sync.sync_full_tree(self.source, self.codex_cache, False)
        self.assertEqual(list(self.codex_cache.parent.glob('.build-loop-sync-*')), [])

    def test_identical_full_sync_does_not_grow_archives(self):
        import sync_plugin_cache as sync
        sync.sync_full_tree(self.source, self.codex_cache, False)
        for _ in range(3):
            self.assertEqual(sync.sync_full_tree(self.source, self.codex_cache, False), 0)
        self.assertEqual(list(self.codex_cache.parent.glob('.et-previous-*')), [])

    def test_full_sync_rolls_back_failed_rename_and_readback(self):
        from unittest.mock import patch
        import sync_plugin_cache as sync
        write(self.codex_cache / 'old.txt', 'original')
        real_replace = sync.os.replace
        def replace(source, destination):
            if Path(source).name.startswith('.build-loop-sync-'):
                raise OSError('injected rename failure')
            return real_replace(source, destination)
        with patch.object(sync.os, 'replace', side_effect=replace):
            with self.assertRaisesRegex(OSError, 'injected'):
                sync.sync_full_tree(self.source, self.codex_cache, False)
        self.assertEqual((self.codex_cache / 'old.txt').read_text(), 'original')
        real_fingerprint = sync.tree_fingerprint
        reads = 0
        def fingerprint(root):
            nonlocal reads
            if root == self.codex_cache:
                reads += 1
                if reads == 2:
                    return 'bad readback'
            return real_fingerprint(root)
        with patch.object(sync, 'tree_fingerprint', side_effect=fingerprint):
            with self.assertRaisesRegex(sync.SyncError, 'readback'):
                sync.sync_full_tree(self.source, self.codex_cache, False)
        self.assertEqual((self.codex_cache / 'old.txt').read_text(), 'original')
        self.assertEqual(len(list(self.codex_cache.parent.glob('.et-failed-*'))), 1)

    def test_archive_budget_retains_existing_installation(self):
        import sync_plugin_cache as sync
        write(self.codex_cache / 'old.txt', 'original')
        for number in range(32):
            (self.codex_cache.parent / ('.et-previous-' + str(number))).mkdir()
        with self.assertRaisesRegex(sync.SyncError, 'archives reached'):
            sync.sync_full_tree(self.source, self.codex_cache, False)
        self.assertEqual((self.codex_cache / 'old.txt').read_text(), 'original')

    def test_other_writer_lock_refuses_update(self):
        import sync_plugin_cache as sync
        with sync.cache_lock(self.codex_cache):
            with self.assertRaisesRegex(sync.SyncError, 'already in progress'):
                with sync.cache_lock(self.codex_cache):
                    self.fail('must not acquire the same installation twice')

    def test_default_sync_uses_committed_head_not_dirty_worktree(self) -> None:
        write(self.source / "README.md", "dirty\n")

        result = run([
            "--host", "codex",
            "--source", str(self.source),
            "--cache", str(self.codex_cache),
            "--json",
        ])

        self.assertEqual(result.returncode, 0, msg=result.stderr + result.stdout)
        self.assertEqual((self.codex_cache / "README.md").read_text(encoding="utf-8"), "committed\n")
        data = json.loads(result.stdout)
        self.assertEqual(data["source_mode"], "head")

    def test_committed_sync_keeps_only_a_matching_installed_native_binary(self):
        import build_native as native
        for name in native.MIRRORED + ("Cargo.toml", "Cargo.lock", "crates/bl/src/main.rs"):
            write(self.source / name, name)
        commit_all(self.source, "native inputs")
        digest = native.compute_digest(self.source)
        dest = self.codex_cache / "bin/native"
        binary = self.root / "built"
        write(binary, "previously installed")
        native.install(binary, dest, digest)
        write(dest / "unrelated", "do not preserve")
        write(self.source / "bin/native/bl", "untracked replacement")
        write(self.source / native.MIRRORED[0], "dirty")

        def sync():
            result = run(["--host", "codex", "--source", str(self.source),
                          "--cache", str(self.codex_cache), "--json"])
            self.assertEqual(result.returncode, 0, result.stderr + result.stdout)

        sync()
        self.assertEqual((dest / "bl").read_text(), "previously installed")
        self.assertTrue(os.access(dest / "bl", os.X_OK))
        self.assertFalse((dest / "unrelated").exists())
        write(dest / native.CURRENT_NAME, "stale")
        sync()
        self.assertFalse((dest / "bl").exists())
        native.install(binary, dest, digest)
        write(self.source / "crates/bl/src/new.rs", "new input")
        git(self.source, ["add", "crates"])
        git(self.source, ["commit", "-m", "change native inputs"])
        sync()
        self.assertFalse((dest / "bl").exists())

    def test_default_sync_can_archive_plugin_subdirectory(self) -> None:
        artifact = self.source / "dist/codex"
        write(artifact / ".codex-plugin/plugin.json", json.dumps({
            "name": "build-loop",
            "version": "1.0.0",
            "skills": "./skills",
        }))
        write(artifact / "skills/build-loop/SKILL.md", "---\nname: build-loop\n---\nartifact\n")
        write(self.source / "skills/internal/SKILL.md", "---\nname: internal\n---\nnoisy\n")
        commit_all(self.source, "add plugin subdirectory")

        result = run([
            "--host", "codex",
            "--source", str(artifact),
            "--cache", str(self.codex_cache),
            "--json",
        ])

        self.assertEqual(result.returncode, 0, msg=result.stderr + result.stdout)
        self.assertTrue((self.codex_cache / ".codex-plugin/plugin.json").is_file())
        self.assertTrue((self.codex_cache / "skills/build-loop/SKILL.md").is_file())
        self.assertFalse((self.codex_cache / "skills/internal/SKILL.md").exists())

    def test_dirty_sync_is_explicit(self) -> None:
        write(self.source / "README.md", "dirty\n")

        result = run([
            "--host", "codex",
            "--source", str(self.source),
            "--cache", str(self.codex_cache),
            "--dirty",
            "--json",
        ])

        self.assertEqual(result.returncode, 0, msg=result.stderr + result.stdout)
        self.assertEqual((self.codex_cache / "README.md").read_text(encoding="utf-8"), "dirty\n")
        self.assertEqual(json.loads(result.stdout)["source_mode"], "dirty")

    def test_host_all_syncs_claude_and_codex(self) -> None:
        result = run([
            "--host", "all",
            "--source", str(self.source),
            "--claude-cache", str(self.claude_cache),
            "--codex-cache", str(self.codex_cache),
            "--json",
        ])

        self.assertEqual(result.returncode, 0, msg=result.stderr + result.stdout)
        self.assertTrue((self.claude_cache / ".claude-plugin/plugin.json").is_file())
        self.assertTrue((self.codex_cache / ".codex-plugin/plugin.json").is_file())
        hosts = {item["host"] for item in json.loads(result.stdout)["results"]}
        self.assertEqual(hosts, {"claude", "codex"})

    def invalid_claude_registration(self, codex_origin: str = "local"):
        home = self.root / "isolated-home"
        claude = home / ".claude/plugins/cache/local/build-loop/1.0.0"
        claude.parent.mkdir(parents=True)
        claude.symlink_to(self.source.resolve(), target_is_directory=True)
        write(home / ".claude/plugins/installed_plugins.json", json.dumps({
            "plugins": {"build-loop@local": [{"scope": "user", "version": "1.0.0",
                                               "installPath": str(claude)}]}}))
        codex = home / ".codex/plugins/cache/local/build-loop/1.0.0"
        write(codex / "README.md", "old cache\n")
        write(codex / ".et-source-receipt.json", json.dumps({
            "source_kind": codex_origin,
            "source": str(self.source.resolve()) if codex_origin == "local" else "owner/plugin",
        }))
        env = {**os.environ, "HOME": str(home), "CODEX_HOME": str(home / ".codex"),
               "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"}
        return claude, codex, env

    def test_all_isolates_invalid_claude_symlink_and_syncs_owned_codex(self):
        import sync_plugin_cache as sync
        claude, codex, env = self.invalid_claude_registration()
        # HEAD-only synchronization must not copy or overwrite the dirty source.
        write(self.source / "README.md", "uncommitted source\n")
        before = sync.tree_fingerprint(self.source)
        link_before = os.readlink(claude)
        registry = Path(env["HOME"]) / ".claude/plugins/installed_plugins.json"
        registry_before = registry.read_bytes()
        result = subprocess.run(
            [sys.executable, str(SCRIPT), "--source", str(self.source), "--host", "all", "--json"],
            env=env, capture_output=True, text=True, check=False,
        )
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        payload = json.loads(result.stdout)
        self.assertFalse(payload["ok"])
        failed, completed = payload["results"]
        self.assertEqual((failed["host"], failed["action"], failed["ok"]), ("claude", "error", False))
        self.assertIn("registered Claude cache path is invalid", failed["error"])
        self.assertEqual((completed["host"], completed["action"], completed["ok"]),
                         ("codex", "full_sync", True))
        self.assertEqual((codex / "README.md").read_text(), "committed\n")
        self.assertEqual(sync.tree_fingerprint(self.source), before)
        self.assertTrue(claude.is_symlink())
        self.assertEqual(os.readlink(claude), link_before)
        self.assertEqual(registry.read_bytes(), registry_before)

    def test_all_keeps_remote_codex_untouched_after_claude_failure(self):
        import sync_plugin_cache as sync
        claude, codex, env = self.invalid_claude_registration("github")
        before = sync.tree_fingerprint(codex)
        source_before = sync.tree_fingerprint(self.source)
        result = subprocess.run(
            [sys.executable, str(SCRIPT), "--source", str(self.source), "--host", "all", "--json"],
            env=env, capture_output=True, text=True, check=False,
        )
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        payload = json.loads(result.stdout)
        self.assertFalse(payload["ok"])
        self.assertEqual(payload["results"][1]["reason"], "selected_source_not_owned")
        self.assertEqual(sync.tree_fingerprint(codex), before)
        self.assertEqual(sync.tree_fingerprint(self.source), source_before)
        self.assertTrue(claude.is_symlink())

    def test_explicit_claude_failure_retains_error_exit_and_leaves_codex(self):
        import sync_plugin_cache as sync
        claude, codex, env = self.invalid_claude_registration()
        before = sync.tree_fingerprint(codex)
        result = subprocess.run(
            [sys.executable, str(SCRIPT), "--source", str(self.source), "--host", "claude", "--json"],
            env=env, capture_output=True, text=True, check=False,
        )
        self.assertEqual(result.returncode, 2)
        payload = json.loads(result.stdout)
        self.assertEqual(set(payload), {"ok", "error"})
        self.assertFalse(payload["ok"])
        self.assertIn("registered Claude cache path is invalid", payload["error"])
        self.assertEqual(sync.tree_fingerprint(codex), before)
        self.assertTrue(claude.is_symlink())

    def test_materialization_failure_prevents_every_host_write(self):
        from unittest.mock import patch
        import sync_plugin_cache as sync
        args = sync.parse_args(["--host", "all", "--source", str(self.source)])
        with patch.object(sync, "materialize_source_for_sync", side_effect=sync.SyncError("bad snapshot")), \
                patch.object(sync, "sync_one_host") as sync_host:
            with self.assertRaisesRegex(sync.SyncError, "bad snapshot"):
                sync.build_sync_payload(self.source, args)
            sync_host.assert_not_called()

    def test_targeted_file_sync_does_not_delete_existing_cache(self) -> None:
        write(self.codex_cache / "keep.txt", "keep\n")
        write(self.source / "README.md", "dirty target\n")

        result = run([
            "--host", "codex",
            "--source", str(self.source),
            "--cache", str(self.codex_cache),
            "--dirty",
            "--file", "README.md",
            "--json",
        ])

        self.assertEqual(result.returncode, 0, msg=result.stderr + result.stdout)
        self.assertEqual((self.codex_cache / "README.md").read_text(encoding="utf-8"), "dirty target\n")
        self.assertEqual((self.codex_cache / "keep.txt").read_text(encoding="utf-8"), "keep\n")

    def test_dry_run_does_not_write_cache(self) -> None:
        result = run([
            "--host", "codex",
            "--source", str(self.source),
            "--cache", str(self.codex_cache),
            "--dry-run",
            "--json",
        ])

        self.assertEqual(result.returncode, 0, msg=result.stderr + result.stdout)
        self.assertFalse(self.codex_cache.exists())
        self.assertEqual(json.loads(result.stdout)["results"][0]["action"], "dry_run")

    def test_hook_install_is_idempotent(self) -> None:
        first = run(["--source", str(self.source), "--host", "all", "--install-git-hooks", "--json"])
        second = run(["--source", str(self.source), "--host", "all", "--install-git-hooks", "--json"])

        self.assertEqual(first.returncode, 0, msg=first.stderr + first.stdout)
        self.assertEqual(second.returncode, 0, msg=second.stderr + second.stdout)
        hook = self.source / ".git/hooks/post-commit"
        text = hook.read_text(encoding="utf-8")
        self.assertEqual(text.count("# --- BEGIN build-loop plugin-cache-sync ---"), 1)
        self.assertIn("--host all", text)

    def test_hook_install_inserts_before_terminal_exit_zero(self) -> None:
        hook = self.source / ".git/hooks/post-commit"
        write(hook, "#!/bin/sh\necho existing\nexit 0\n")

        result = run(["--source", str(self.source), "--host", "all", "--install-git-hooks", "--json"])

        self.assertEqual(result.returncode, 0, msg=result.stderr + result.stdout)
        text = hook.read_text(encoding="utf-8")
        self.assertLess(
            text.index("# --- BEGIN build-loop plugin-cache-sync ---"),
            text.index("exit 0"),
        )


class HookBranchGateTests(unittest.TestCase):
    SKIP_MSG = "build-loop plugin-cache-sync: skipped"

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name).resolve()
        self.home = root / "home"
        self.home.mkdir()
        self.src = root / "src"
        self.src.mkdir()
        self.wt = root / "wt"
        git(self.src, ["init", "-b", "main"])
        git(self.src, ["config", "user.email", "test@example.com"])
        git(self.src, ["config", "user.name", "Test User"])
        write_dual_plugin(self.src)
        # Native installation provenance, independent of source/cache heuristics.
        write(self.home / '.claude/plugins/known_marketplaces.json', json.dumps({
            'rosslabs-ai-toolkit': {'source': {'source': 'directory', 'path': str(self.src)}}}))
        write(self.home / '.codex/config.toml',
              '[marketplaces.local-marketplace]\nsource_type="local"\nsource=' + json.dumps(str(self.src)) + '\n')
        env = self.env()
        result = subprocess.run(
            [sys.executable, str(SCRIPT), "--source", str(self.src), "--host", "all",
             "--install-git-hooks", "--json"],
            capture_output=True, text=True, env=env, check=False,
        )
        self.assertEqual(result.returncode, 0, msg=result.stderr + result.stdout)

    def env(self, **extra: str) -> dict[str, str]:
        env = dict(os.environ)
        env.pop("BUILD_LOOP_PLUGIN_CACHE_SYNC_DISABLE", None)
        env.pop("BUILD_LOOP_PLUGIN_CACHE_SYNC_BRANCH", None)
        env["HOME"] = str(self.home)
        env.update(extra)
        return env

    def commit(self, repo: Path, message: str, **extra: str) -> subprocess.CompletedProcess:
        subprocess.run(["git", "add", "."], cwd=str(repo), check=True, capture_output=True)
        result = subprocess.run(
            ["git", "commit", "-m", message], cwd=str(repo), env=self.env(**extra),
            capture_output=True, text=True, check=False,
        )
        self.assertEqual(result.returncode, 0, msg=result.stderr + result.stdout)
        return result

    def cache_files(self, host_dir: str) -> list[Path]:
        return sorted((self.home / host_dir / "plugins/cache").rglob("README.md"))

    def snapshot(self) -> dict[str, tuple[int, str]]:
        import hashlib
        snap = {}
        for host_dir in (".claude", ".codex"):
            root = self.home / host_dir / "plugins/cache"
            for p in root.rglob("*"):
                if p.is_file():
                    snap[str(p)] = (p.stat().st_mtime_ns, hashlib.sha256(p.read_bytes()).hexdigest())
        return snap

    def seed_main(self) -> None:
        self.commit(self.src, "initial")
        self.assertTrue(self.cache_files(".claude"))
        self.assertTrue(self.cache_files(".codex"))

    def test_main_primary_checkout_syncs(self) -> None:
        result = self.commit(self.src, "initial")
        self.assertNotIn(self.SKIP_MSG, result.stderr)
        self.assertTrue(self.cache_files(".claude"))
        self.assertTrue(self.cache_files(".codex"))

    def test_linked_worktree_commit_skips(self) -> None:
        self.seed_main()
        before = self.snapshot()
        git(self.src, ["worktree", "add", "-b", "feature", str(self.wt)])
        write(self.wt / "README.md", "worktree change\n")
        result = self.commit(self.wt, "wt change")
        self.assertIn(self.SKIP_MSG, result.stderr)
        self.assertEqual(before, self.snapshot())

    def test_non_main_branch_primary_checkout_skips(self) -> None:
        self.seed_main()
        before = self.snapshot()
        git(self.src, ["checkout", "-b", "feature"])
        write(self.src / "README.md", "feature change\n")
        result = self.commit(self.src, "feature change")
        self.assertIn(self.SKIP_MSG, result.stderr)
        self.assertEqual(before, self.snapshot())

    def test_checkout_marks_native_digest_stale(self) -> None:
        # A branch switch can change files bin/native/bl mirrors with no agent
        # edit; the binary must stop being trusted until the digest is recomputed.
        self.seed_main()
        native = self.src / "bin/native"
        native.mkdir(parents=True)
        (native / "bl").write_text("#!/bin/sh\n")
        (native / "bl").chmod(0o755)
        (native / "sources.current").write_text("abc\n")
        subprocess.run(["git", "checkout", "-q", "-b", "feature"], cwd=str(self.src),
                       env=self.env(), check=True, capture_output=True)
        self.assertTrue((native / "sources.current").read_text().startswith("stale "))

    def test_checkout_without_native_binary_writes_nothing(self) -> None:
        self.seed_main()
        subprocess.run(["git", "checkout", "-q", "-b", "feature"], cwd=str(self.src),
                       env=self.env(), check=True, capture_output=True)
        self.assertFalse((self.src / "bin/native/sources.current").exists())

    def test_branch_override_preserves_selected_source(self) -> None:
        self.seed_main()
        git(self.src, ["worktree", "add", "-b", "feature", str(self.wt)])
        write(self.wt / "README.md", "worktree forced\n")
        result = self.commit(self.wt, "wt forced", BUILD_LOOP_PLUGIN_CACHE_SYNC_BRANCH="1")
        self.assertNotIn(self.SKIP_MSG, result.stderr)
        contents = [p.read_text(encoding="utf-8") for p in self.cache_files(".claude") + self.cache_files(".codex")]
        self.assertTrue(contents)
        self.assertTrue(all(c == "committed\n" for c in contents), contents)


if __name__ == "__main__":
    unittest.main(verbosity=2)
