#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2025-2026 Tyrone Ross, Jr <46267523+tyroneross@users.noreply.github.com>
# SPDX-License-Identifier: Apache-2.0
"""Tests for check_cache_sync.py. Zero deps. Run: python3 test_check_cache_sync.py"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
from pathlib import Path

HERE = Path(__file__).resolve().parent
SCRIPT = HERE / "check_cache_sync.py"

sys.path.insert(0, str(HERE))
import check_cache_sync


def run(args: list[str], *, home: Path | None = None) -> subprocess.CompletedProcess:
    env = os.environ.copy()
    if home is not None:
        env["HOME"] = str(home)
    return subprocess.run(
        [sys.executable, str(SCRIPT)] + args,
        capture_output=True,
        text=True,
        env=env,
    )


def write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)


def write_codex_source(
    root: Path,
    *,
    version: str = "1.0.0",
    skills: str = "./skills",
) -> None:
    write(
        root / ".codex-plugin/plugin.json",
        json.dumps({"name": "build-loop", "version": version, "skills": skills}),
    )
    write(root / "AGENTS.md", "# Agents\n")
    write(root / "README.md", "# Readme\n")
    write(root / "commands/build-loop.md", "---\ndescription: build\n---\n")
    write(root / "skills/build-loop/SKILL.md", "---\nname: build-loop\n---\n")


def write_dual_host_source(root: Path, *, version: str = "1.0.0") -> None:
    write(root / ".claude-plugin/plugin.json", json.dumps({"name": "build-loop", "version": version}))
    write_codex_source(root, version=version)
    write(root / "scripts/rally_point/post.py", "print('post')\n")
    write(root / "scripts/coordination_status.py", "print('status')\n")
    write(root / "scripts/check_cache_sync.py", "print('sync')\n")
    write(root / "commands/rally-point.md", "# Rally\n")
    write(root / "references/coordination-rules.md", "# Rules\n")


class CheckCacheSyncCodexTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.source = self.root / "source"
        self.cache = self.root / "cache"
        write_codex_source(self.source)
        for path in (
            ".codex-plugin/plugin.json",
            "AGENTS.md",
            "README.md",
            "commands/build-loop.md",
            "skills/build-loop/SKILL.md",
        ):
            write(self.cache / path, (self.source / path).read_text())

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_codex_cache_passes_when_visible_surfaces_match(self) -> None:
        result = run(["--host", "codex", "--source", str(self.source), "--cache", str(self.cache)])
        self.assertEqual(result.returncode, 0, msg=result.stderr + result.stdout)
        self.assertIn("codex build-loop@1.0.0", result.stdout)

    def test_codex_cache_reports_diverged_surface(self) -> None:
        write(self.source / "skills/build-loop/SKILL.md", "---\nname: build-loop\n---\nchanged\n")
        result = run(["--host", "codex", "--source", str(self.source), "--cache", str(self.cache)])
        self.assertEqual(result.returncode, 1)
        self.assertIn("[DIVERGED]         skills/build-loop/SKILL.md", result.stdout)

    def test_codex_cache_reports_missing_surface(self) -> None:
        write(self.source / "skills/build-loop/templates/codex-worker-prompt.md", "# Template\n")
        result = run(["--host", "codex", "--source", str(self.source), "--cache", str(self.cache)])
        self.assertEqual(result.returncode, 1)
        self.assertIn("[MISSING IN CACHE] skills/build-loop/templates/codex-worker-prompt.md", result.stdout)

    def test_codex_cache_uses_manifest_skill_root(self) -> None:
        source = self.root / "public-source"
        cache = self.root / "public-cache"
        write_codex_source(source, skills="./codex-skills")
        write(source / "codex-skills/build-loop/SKILL.md", "---\nname: build-loop\n---\npublic\n")
        write(source / "skills/helper/SKILL.md", "---\nname: helper\n---\ninternal changed\n")
        for path in (
            ".codex-plugin/plugin.json",
            "AGENTS.md",
            "README.md",
            "commands/build-loop.md",
            "codex-skills/build-loop/SKILL.md",
        ):
            write(cache / path, (source / path).read_text())

        result = run(["--host", "codex", "--source", str(source), "--cache", str(cache)])

        self.assertEqual(result.returncode, 0, msg=result.stderr + result.stdout)
        self.assertNotIn("skills/helper/SKILL.md", result.stdout)

    def test_codex_cache_reports_missing_manifest_skill_root_surface(self) -> None:
        source = self.root / "missing-public-source"
        cache = self.root / "missing-public-cache"
        write_codex_source(source, skills="./codex-skills")
        write(source / "codex-skills/build-loop/SKILL.md", "---\nname: build-loop\n---\npublic\n")
        for path in (".codex-plugin/plugin.json", "AGENTS.md", "README.md", "commands/build-loop.md"):
            write(cache / path, (source / path).read_text())

        result = run(["--host", "codex", "--source", str(source), "--cache", str(cache)])

        self.assertEqual(result.returncode, 1)
        self.assertIn("[MISSING IN CACHE] codex-skills/build-loop/SKILL.md", result.stdout)

    def test_codex_wrapper_checks_canonical_workflow_and_runtime_script(self) -> None:
        source = self.root / "wrapped-source"
        cache = self.root / "wrapped-cache"
        write_codex_source(source, skills="./codex-skills")
        write(source / "codex-skills/build-loop/SKILL.md",
              "Load ../../skills/build-loop/SKILL.md\n")
        write(source / "skills/build-loop/references/phase-1-assess.md",
              'python3 "${CLAUDE_PLUGIN_ROOT}/scripts/early_risk_probe.py"\n')
        write(source / "scripts/early_risk_probe.py", "print('probe')\n")
        for rel in (
            ".codex-plugin/plugin.json", "AGENTS.md", "README.md",
            "commands/build-loop.md", "codex-skills/build-loop/SKILL.md",
            "skills/build-loop/SKILL.md",
        ):
            write(cache / rel, (source / rel).read_text())

        result = run(["--host", "codex", "--source", str(source), "--cache", str(cache)])
        self.assertEqual(result.returncode, 1)
        self.assertIn("[MISSING IN CACHE] skills/build-loop/references/phase-1-assess.md", result.stdout)
        self.assertIn("[MISSING IN CACHE] scripts/early_risk_probe.py", result.stdout)

    def test_codex_cache_checks_manifest_mcp_reference(self) -> None:
        manifest = json.loads((self.source / ".codex-plugin/plugin.json").read_text())
        manifest["mcpServers"] = "./.mcp.json"
        write(self.source / ".codex-plugin/plugin.json", json.dumps(manifest))
        write(self.source / ".mcp.json", json.dumps({"mcpServers": {}}))
        write(self.cache / ".codex-plugin/plugin.json", json.dumps(manifest))

        result = run(["--host", "codex", "--source", str(self.source), "--cache", str(self.cache)])

        self.assertEqual(result.returncode, 1)
        self.assertIn("[MISSING IN CACHE] .mcp.json", result.stdout)

    def test_codex_cache_reports_stale_installed_versions(self) -> None:
        home = self.root / "home"
        stale = home / ".codex/plugins/cache/local-marketplace/build-loop/0.2.0"
        write(stale / ".codex-plugin/plugin.json", json.dumps({"name": "build-loop", "version": "0.2.0"}))

        result = run(["--host", "codex", "--source", str(self.source)], home=home)
        self.assertEqual(result.returncode, 1)
        self.assertIn("cache for build-loop@1.0.0 not installed", result.stderr)
        self.assertIn("0.2.0", result.stderr)


class RegisteredClaudeCacheTests(unittest.TestCase):
    def test_registered_install_wins_over_retired_marketplace_cache(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            active = home / ".claude/plugins/cache/build-loop/build-loop/1.0.0"
            retired = home / ".claude/plugins/cache/rosslabs-ai-toolkit/build-loop/1.0.0"
            active.mkdir(parents=True)
            retired.mkdir(parents=True)
            write(home / ".claude/plugins/installed_plugins.json", json.dumps({"plugins": {
                "build-loop@build-loop": [{"scope": "user", "version": "1.0.0", "installPath": str(active)}],
            }}))
            with patch.object(check_cache_sync.Path, "home", return_value=home):
                selected, _ = check_cache_sync.default_cache(home / "source", "claude", "build-loop", "1.0.0", None)
            self.assertEqual(selected, active.resolve())

    def test_explicit_marketplace_still_wins(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            with patch.object(check_cache_sync.Path, "home", return_value=home):
                selected, _ = check_cache_sync.default_cache(home / "source", "claude", "build-loop", "1.0.0", "chosen")
            self.assertEqual(selected, home / ".claude/plugins/cache/chosen/build-loop/1.0.0")

    def test_registry_cannot_redirect_sync_outside_host_cache(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            write(home / ".claude/plugins/installed_plugins.json", json.dumps({"plugins": {
                "build-loop@build-loop": [{"scope": "user", "version": "1.0.0", "installPath": str(home / "other/build-loop/1.0.0")}],
            }}))
            with patch.object(check_cache_sync.Path, "home", return_value=home):
                with self.assertRaisesRegex(ValueError, "invalid"):
                    check_cache_sync.default_cache(home / "source", "claude", "build-loop", "1.0.0", None)

    def test_disabled_registration_does_not_choose_retired_cache(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            active = home / ".claude/plugins/cache/build-loop/build-loop/1.0.0"
            retired = home / ".claude/plugins/cache/rosslabs-ai-toolkit/build-loop/1.0.0"
            active.mkdir(parents=True)
            retired.mkdir(parents=True)
            write(home / ".claude/settings.json", json.dumps({"enabledPlugins": {"build-loop@rosslabs-ai-toolkit": False}}))
            write(home / ".claude/plugins/installed_plugins.json", json.dumps({"plugins": {
                "build-loop@build-loop": [{"scope": "user", "version": "1.0.0", "installPath": str(active)}],
                "build-loop@rosslabs-ai-toolkit": [{"scope": "user", "version": "1.0.0", "installPath": str(retired)}],
            }}))
            with patch.object(check_cache_sync.Path, "home", return_value=home):
                selected, _ = check_cache_sync.default_cache(home / "source", "claude", "build-loop", "1.0.0", None)
            self.assertEqual(selected, active.resolve())

    def test_canonical_local_symlink_to_source_is_accepted_while_foreign_symlink_fails(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            source = home / "dev/build-loop"
            other = home / "dev/other-repo"
            source.mkdir(parents=True)
            other.mkdir(parents=True)
            slot_dir = home / ".claude/plugins/cache/canonical-local/build-loop"
            slot_dir.mkdir(parents=True)
            link = slot_dir / "1.0.0"
            link.symlink_to(source)
            write(home / ".claude/plugins/installed_plugins.json", json.dumps({"plugins": {
                "build-loop@canonical-local": [{"scope": "user", "version": "1.0.0", "installPath": str(link)}],
            }}))
            with patch.object(check_cache_sync.Path, "home", return_value=home):
                selected, _ = check_cache_sync.default_cache(
                    source, "claude", "build-loop", "1.0.0", None, allow_source_symlink=True
                )
                self.assertEqual(selected, link)
                with self.assertRaisesRegex(ValueError, "invalid"):
                    check_cache_sync.default_cache(source, "claude", "build-loop", "1.0.0", None)
                with self.assertRaisesRegex(ValueError, "invalid"):
                    check_cache_sync.default_cache(
                        other, "claude", "build-loop", "1.0.0", None, allow_source_symlink=True
                    )

    def test_sync_plugin_cache_refuses_writing_into_source_subdirectory(self) -> None:
        import sync_plugin_cache as sync

        with tempfile.TemporaryDirectory() as td:
            src = Path(td) / "repo"
            write_dual_host_source(src)
            sub_cache = src / "nested-cache"
            with self.assertRaisesRegex(sync.SyncError, "refusing to sync into source path"):
                sync.sync_full_tree(src, sub_cache, dry_run=False)
            with self.assertRaisesRegex(sync.SyncError, "refusing to sync into source path"):
                sync.sync_targeted_files(src, sub_cache, ["README.md"], dry_run=False)


class CoordinationCacheParityTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.source = self.root / "source"
        self.claude_cache = self.root / "claude-cache"
        self.codex_cache = self.root / "codex-cache"
        write_dual_host_source(self.source)
        for ref in (
            "scripts/rally_point/post.py",
            "scripts/coordination_status.py",
            "scripts/check_cache_sync.py",
            "commands/rally-point.md",
            "references/coordination-rules.md",
        ):
            text = (self.source / ref).read_text()
            write(self.claude_cache / ref, text)
            write(self.codex_cache / ref, text)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def _run_parity(self) -> subprocess.CompletedProcess:
        return run([
            "--source", str(self.source),
            "--coordination-cache-parity",
            "--claude-cache", str(self.claude_cache),
            "--codex-cache", str(self.codex_cache),
        ])

    def test_coordination_cache_parity_passes_when_host_caches_match(self) -> None:
        result = self._run_parity()

        self.assertEqual(result.returncode, 0, msg=result.stderr + result.stdout)
        self.assertIn("coordination cache parity", result.stdout)

    def test_coordination_cache_parity_fails_when_coordination_script_diverges(self) -> None:
        write(self.codex_cache / "scripts/rally_point/post.py", "print('newer')\n")

        result = self._run_parity()

        self.assertEqual(result.returncode, 1)
        self.assertIn("[HOST CACHE DIVERGED]     scripts/rally_point/post.py", result.stdout)

    def test_coordination_cache_parity_fails_when_coordination_script_missing(self) -> None:
        (self.codex_cache / "scripts/coordination_status.py").unlink()

        result = self._run_parity()

        self.assertEqual(result.returncode, 1)
        self.assertIn("[MISSING IN CODEX CACHE]  scripts/coordination_status.py", result.stdout)

    def test_coordination_cache_parity_json_reports_refs_checked(self) -> None:
        result = run([
            "--source", str(self.source),
            "--coordination-cache-parity",
            "--claude-cache", str(self.claude_cache),
            "--codex-cache", str(self.codex_cache),
            "--json",
        ])

        self.assertEqual(result.returncode, 0, msg=result.stderr + result.stdout)
        data = json.loads(result.stdout)
        self.assertEqual(data["mode"], "coordination-cache-parity")
        self.assertIn("scripts/rally_point/post.py", data["refs_checked"])

    def test_coordination_cache_parity_json_failure_emits_one_report(self) -> None:
        write(self.codex_cache / "scripts/rally_point/post.py", "print('newer')\n")

        result = run([
            "--source", str(self.source),
            "--coordination-cache-parity",
            "--claude-cache", str(self.claude_cache),
            "--codex-cache", str(self.codex_cache),
            "--json",
        ])

        self.assertEqual(result.returncode, 1)
        data = json.loads(result.stdout)
        self.assertEqual(len(data["diffs"]), 1)
        self.assertEqual(data["diffs"][0]["status"], "host_cache_diverged")

    def test_coordination_cache_parity_fails_when_host_cache_missing(self) -> None:
        result = run([
            "--source", str(self.source),
            "--coordination-cache-parity",
            "--claude-cache", str(self.claude_cache),
            "--codex-cache", str(self.root / "missing-codex-cache"),
        ])

        self.assertEqual(result.returncode, 1)
        self.assertIn("cache for codex build-loop@1.0.0 not installed", result.stderr)


class SelectedOriginTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.home = Path(self.tmp.name).resolve()
        self.env = patch.dict(os.environ, {'HOME': str(self.home), 'CODEX_HOME': str(self.home / '.codex')})
        self.env.start()
        self.source = self.home / 'source'
        write_codex_source(self.source)
        self.cache = self.home / '.codex/plugins/cache/remote/build-loop/1.0.0'
        write(self.cache / 'README.md', 'remote')
    def tearDown(self):
        self.env.stop()
        self.tmp.cleanup()
    def test_registered_marketplace_beats_equal_version_copy(self):
        other = self.home / '.codex/plugins/cache/local/build-loop/1.0.0'
        write(other / 'README.md', 'local')
        write(self.home / '.codex/config.toml', '[plugins."build-loop@remote"]\nenabled=true\n')
        chosen, _ = check_cache_sync.default_cache(self.source, 'codex', 'build-loop', '1.0.0', None)
        self.assertEqual(chosen, self.cache)
    def test_ambiguous_unregistered_copies_fail_closed(self):
        write(self.home / '.codex/plugins/cache/local/build-loop/1.0.0/README.md', 'local')
        with self.assertRaisesRegex(ValueError, 'multiple'):
            check_cache_sync.default_cache(self.source, 'codex', 'build-loop', '1.0.0', None)
    def test_first_install_has_no_selected_origin(self):
        self.assertIsNone(check_cache_sync.selected_origin(self.cache.with_name('2.0.0'), 'codex'))

    def test_new_version_preserves_registered_github_origin(self):
        write(self.home / '.codex/config.toml', '[marketplaces.remote]\nsource_type="github"\nsource="owner/repo"\n')
        self.assertEqual(check_cache_sync.selected_origin(self.cache.with_name('2.0.0'), 'codex'),
                         {'kind': 'github', 'source': 'owner/repo'})

    def test_dangling_registry_is_not_a_first_install(self):
        registry = self.home / '.codex/config.toml'
        registry.symlink_to(self.home / 'lost-config.toml')
        with self.assertRaises(FileNotFoundError):
            check_cache_sync.selected_origin(self.cache.with_name('2.0.0'), 'codex')

    def test_existing_cache_without_registry_still_fails_closed(self):
        with self.assertRaises(FileNotFoundError):
            check_cache_sync.selected_origin(self.cache, 'codex')

    def test_github_origin_stays_github(self):
        write(self.home / '.codex/config.toml', '[marketplaces.remote]\nsource_type="github"\nsource="owner/repo"\n')
        self.assertEqual(check_cache_sync.selected_origin(self.cache, 'codex'), {'kind':'github','source':'owner/repo'})
    def test_explicit_selection_receipt_beats_original_registry(self):
        write(self.home / '.codex/config.toml', '[marketplaces.remote]\nsource_type="github"\nsource="owner/repo"\n')
        write(self.cache / '.et-source-receipt.json', json.dumps({'source_kind':'local','source':str(self.source)}))
        self.assertEqual(check_cache_sync.selected_origin(self.cache, 'codex'), {'kind':'local','source':str(self.source)})
    def test_local_plugin_origin_stays_local(self):
        write(self.home / '.codex/config.toml', '[marketplaces.remote]\nsource_type="local"\nsource=' + json.dumps(str(self.source)) + '\n')
        self.assertEqual(check_cache_sync.selected_origin(self.cache, 'codex'), {'kind':'local','source':str(self.source)})

if __name__ == "__main__":
    unittest.main(verbosity=2)
