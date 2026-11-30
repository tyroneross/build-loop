#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2025-2026 Tyrone Ross, Jr <46267523+tyroneross@users.noreply.github.com>
# SPDX-License-Identifier: Apache-2.0
"""Check source repo ↔ plugin cache sync for plugin work.

For Claude Code, greps the source repo for ``${CLAUDE_PLUGIN_ROOT}/`` references
in docs/manifests/scripts, resolves each path in both the source repo and the
cache, and reports files that diverge.

For Codex, checks the installed Codex plugin cache against Codex-visible source
surfaces: .codex-plugin/plugin.json, AGENTS.md, README.md, commands/*.md, the
manifest-declared skill root, and the manifest-declared MCP config.

For Rally Point coordination work, ``--coordination-cache-parity``
compares the installed Claude and Codex plugin caches against each other for
coordination runtime surfaces. CI should fail if one host has a stale
coordination script while the other host has the new one.

Run from a plugin source repo (or with --source).

Exit codes:
    0 — all referenced files in sync (or cache not installed — nothing to check)
    1 — at least one referenced file diverges, or Codex has only stale versions installed
    2 — usage / filesystem error

Zero deps, Python 3.11+.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
import tomllib
from pathlib import Path

REF_RE = re.compile(r"\$\{CLAUDE_PLUGIN_ROOT\}/([A-Za-z0-9_][A-Za-z0-9_./\-]*[A-Za-z0-9_])")
SEARCH_EXTS = {".md", ".json", ".py", ".sh", ".mjs", ".js", ".ts"}
IGNORE_DIRS = {".git", "node_modules", "__pycache__", ".venv", ".build-loop"}
CODEX_DEFAULT_MARKETPLACE = os.environ.get(
    "BUILD_LOOP_CODEX_DEFAULT_MARKETPLACE",
    "local-marketplace",
)
COORDINATION_EXACT_REFS = (
    "commands/rally-point.md",
    "references/rally-point-protocol.md",
    "references/coordination-rules.md",
    "references/multi-session-coordination.md",
    "scripts/check_cache_sync.py",
)
COORDINATION_PREFIXES = (
    "scripts/rally_point",
)
COORDINATION_GLOBS = (
    "scripts/coordination_*.py",
)


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def load_manifest(source: Path, host: str) -> dict:
    manifest_dir = ".codex-plugin" if host == "codex" else ".claude-plugin"
    m = source / manifest_dir / "plugin.json"
    if not m.exists():
        print(f"error: no {manifest_dir}/plugin.json under {source}", file=sys.stderr)
        sys.exit(2)
    return json.loads(m.read_text())


def default_marketplace(source: Path) -> str:
    # Heuristic: walk up until we find a .claude-plugin/marketplace.json with this plugin listed
    for parent in [source.parent, source.parent.parent, source.parent.parent.parent]:
        mf = parent / ".claude-plugin" / "marketplace.json"
        if mf.exists():
            try:
                data = json.loads(mf.read_text())
                return data.get("name", "unknown-marketplace")
            except json.JSONDecodeError:
                pass
    return "rosslabs-ai-toolkit"


def find_references(source: Path) -> set[str]:
    refs: set[str] = set()
    for root, dirs, files in os.walk(source):
        dirs[:] = [d for d in dirs if d not in IGNORE_DIRS and not d.startswith(".")]
        for name in files:
            p = Path(root) / name
            if p.suffix not in SEARCH_EXTS:
                continue
            try:
                text = p.read_text(encoding="utf-8", errors="ignore")
            except OSError:
                continue
            for m in REF_RE.finditer(text):
                refs.add(m.group(1))
    return refs


def _manifest_path_ref(value: object) -> str | None:
    if not isinstance(value, str) or not value.strip():
        return None
    ref = value.strip()
    if ref.startswith("./"):
        return ref[2:]
    return ref.lstrip("/")


def find_codex_surfaces(source: Path, manifest: dict | None = None) -> set[str]:
    refs: set[str] = set()
    for extra in (".codex-plugin/plugin.json", "AGENTS.md", "README.md"):
        if (source / extra).exists():
            refs.add(extra)

    skill_root = _manifest_path_ref((manifest or {}).get("skills")) or "skills"
    root_names = [skill_root, "commands"]
    mcp_ref = _manifest_path_ref((manifest or {}).get("mcpServers"))
    if mcp_ref:
        refs.add(mcp_ref)
    hooks_ref = _manifest_path_ref((manifest or {}).get("hooks")) or "hooks/hooks.json"
    if (source / hooks_ref).is_file():
        refs.add(hooks_ref)

    for root_name in root_names:
        root_path = source / root_name
        if not root_path.exists():
            continue
        for root, dirs, files in os.walk(root_path):
            dirs[:] = [d for d in dirs if d not in IGNORE_DIRS and not d.startswith(".")]
            for name in files:
                p = Path(root) / name
                if p.suffix in SEARCH_EXTS:
                    refs.add(str(p.relative_to(source)))

    # The public Codex wrapper loads the canonical workflow outside the
    # manifest-declared skill root. Include that workflow and the concrete
    # plugin-root paths it invokes; otherwise a missing runtime script can
    # produce a false green cache check.
    public_root = source / skill_root
    canonical_link = "../../skills/build-loop/SKILL.md"
    if public_root.is_dir() and any(
        canonical_link in path.read_text(encoding="utf-8", errors="ignore")
        for path in public_root.rglob("SKILL.md")
    ):
        canonical_root = source / "skills/build-loop"
        if canonical_root.is_dir():
            for path in canonical_root.rglob("*"):
                if not path.is_file() or path.suffix not in SEARCH_EXTS:
                    continue
                refs.add(str(path.relative_to(source)))
                text = path.read_text(encoding="utf-8", errors="ignore")
                refs.update(match.group(1) for match in REF_RE.finditer(text))
    return refs


def find_coordination_surfaces(source: Path) -> set[str]:
    """Return host-shared coordination surfaces that must stay cache-aligned."""
    refs: set[str] = set()
    for ref in COORDINATION_EXACT_REFS:
        if (source / ref).is_file():
            refs.add(ref)

    for prefix in COORDINATION_PREFIXES:
        root_path = source / prefix
        if not root_path.exists():
            continue
        for root, dirs, files in os.walk(root_path):
            dirs[:] = [
                d for d in dirs
                if d not in IGNORE_DIRS and not d.startswith(".")
            ]
            for name in files:
                p = Path(root) / name
                if p.suffix in SEARCH_EXTS:
                    refs.add(str(p.relative_to(source)))

    for pattern in COORDINATION_GLOBS:
        refs.update(
            str(p.relative_to(source))
            for p in source.glob(pattern)
            if p.is_file() and p.suffix in SEARCH_EXTS
        )
    return refs


def find_installed_versions(cache_root: Path, name: str) -> list[Path]:
    if not cache_root.exists():
        return []
    versions: list[Path] = []
    for marketplace in cache_root.iterdir():
        plugin_dir = marketplace / name
        if not plugin_dir.is_dir():
            continue
        versions.extend([p for p in plugin_dir.iterdir() if p.is_dir() and not p.name.startswith(".")])
    return sorted(versions, key=lambda p: p.name, reverse=True)


def default_cache(
    source: Path,
    host: str,
    name: str,
    version: str,
    marketplace: str | None,
    *,
    allow_source_symlink: bool = False,
) -> tuple[Path, list[Path]]:
    if host == "claude":
        # Marketplace fallback can point at a retired cache after a plugin moves.
        # Prefer the host's registered installation rather than a source heuristic.
        registry = Path.home() / ".claude/plugins/installed_plugins.json"
        if not marketplace and registry.exists():
            data = json.loads(registry.read_text())
            settings_path = Path.home() / ".claude/settings.json"
            settings = json.loads(settings_path.read_text()) if settings_path.exists() else {}
            enabled = settings.get("enabledPlugins", {})
            cache_root = (Path.home() / ".claude/plugins/cache").resolve()
            matches = set()
            for key, entries in data.get("plugins", {}).items():
                if key.split("@", 1)[0] != name or enabled.get(key) is False:
                    continue
                for entry in entries:
                    if entry.get("version") != version:
                        continue
                    if entry.get("scope") == "project" and entry.get("projectPath") != str(source.resolve()):
                        continue
                    raw_path = Path(entry.get("installPath", "")).expanduser()
                    slot_parent = raw_path.parent.resolve()
                    if not slot_parent.is_relative_to(cache_root) or raw_path.parent.name != name or raw_path.name != version:
                        raise ValueError("registered Claude cache path is invalid; use --cache explicitly")
                    if raw_path.is_symlink():
                        resolved_target = raw_path.resolve()
                        if not allow_source_symlink or resolved_target != source.resolve():
                            raise ValueError("registered Claude cache path is invalid; use --cache explicitly")
                        if resolved_target.is_dir():
                            matches.add(raw_path)
                    else:
                        path = raw_path.resolve()
                        if not path.is_relative_to(cache_root) or path.parent.name != name or path.name != version:
                            raise ValueError("registered Claude cache path is invalid; use --cache explicitly")
                        if path.is_dir():
                            matches.add(path)
            if len(matches) > 1:
                raise ValueError("multiple registered Claude caches; select --cache or --marketplace explicitly")
            if matches:
                return matches.pop(), []
        chosen_marketplace = marketplace or default_marketplace(source)
        return Path.home() / ".claude" / "plugins" / "cache" / chosen_marketplace / name / version, []

    codex_home = Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex")
    cache_root = codex_home / "plugins" / "cache"
    if marketplace:
        plugin_root = cache_root / marketplace / name
        stale = []
        if plugin_root.is_dir():
            stale = [p for p in plugin_root.iterdir() if p.is_dir() and p.name != version]
        return plugin_root / version, sorted(stale, key=lambda p: p.name, reverse=True)

    installed_versions = find_installed_versions(cache_root, name)
    stale = [p for p in installed_versions if p.name != version]
    exact_matches = [p for p in installed_versions if p.name == version]
    config = codex_home / 'config.toml'
    if config.is_file():
        plugins = tomllib.loads(config.read_text()).get('plugins', {})
        configured = {key.split('@', 1)[1] for key, value in plugins.items()
                      if key.startswith(name + '@') and isinstance(value, dict)
                      and value.get('enabled', True) is not False}
        if any(key.startswith(name + '@') for key in plugins):
            exact_matches = [p for p in exact_matches if p.parents[1].name in configured]
            if not exact_matches:
                raise ValueError('no enabled registered Codex installation at this version; use the native plugin updater')
    if len(exact_matches) > 1:
        raise ValueError('multiple Codex installations; select --marketplace explicitly')
    if exact_matches:
        return exact_matches[0], sorted(stale, key=lambda p: p.name, reverse=True)

    return cache_root / CODEX_DEFAULT_MARKETPLACE / name / version, sorted(stale, key=lambda p: p.name, reverse=True)


def selected_origin(cache: Path, host: str) -> dict | None:
    """Read user-selected provenance; never infer it from a Git remote or sibling repo."""
    home = Path.home()
    host_home = Path(os.environ.get('CODEX_HOME') or home / '.codex') if host == 'codex' else home / '.claude'
    managed = host_home / 'plugins/cache'
    try:
        marketplace, name, version = cache.resolve().relative_to(managed.resolve()).parts
    except ValueError:
        return None  # An explicit export outside the host cache is not an installed plugin.
    # Only a cache and registry both absent establish a first installation.
    # A new version must still honor an existing marketplace registration.
    registry = host_home / ('config.toml' if host == 'codex' else 'plugins/known_marketplaces.json')
    if not cache.exists() and not cache.is_symlink() and not registry.exists() and not registry.is_symlink():
        return None
    receipt = cache / '.et-source-receipt.json'
    if receipt.is_file():
        data = json.loads(receipt.read_text())
        if data.get('source_kind') in {'local', 'github'} and isinstance(data.get('source'), str):
            return {'kind': data['source_kind'], 'source': data['source']}
        raise ValueError('installation source receipt is incomplete')
    if host == 'codex':
        data = tomllib.loads((host_home / 'config.toml').read_text())
        origin = data.get('marketplaces', {}).get(marketplace, {})
        kind, location = origin.get('source_type'), origin.get('source')
    else:
        data = json.loads((host_home / 'plugins/known_marketplaces.json').read_text())
        origin = data.get(marketplace, {}).get('source', {})
        kind, location = origin.get('source'), origin.get('path') or origin.get('repo')
    if not isinstance(location, str) or not location:
        raise ValueError('selected installation source is unavailable; update through the native host')
    if kind not in {'local', 'directory'}:
        return {'kind': 'github' if kind in {'github', 'git'} else kind, 'source': location}
    root = Path(location).expanduser().resolve()
    for directory in ['.claude-plugin', '.codex-plugin']:
        manifest = root / directory / 'marketplace.json'
        if not manifest.is_file():
            continue
        entries = [p for p in json.loads(manifest.read_text()).get('plugins', []) if p.get('name') == name]
        if len(entries) != 1 or not isinstance(entries[0].get('source'), str):
            raise ValueError('selected marketplace does not identify one local plugin source')
        return {'kind': 'local', 'source': str((root / entries[0]['source']).resolve())}
    # Some native local entries point directly at the plugin root.
    for directory in ['.claude-plugin', '.codex-plugin']:
        manifest = root / directory / 'plugin.json'
        if manifest.is_file() and json.loads(manifest.read_text()).get('name') == name:
            return {'kind': 'local', 'source': str(root)}
    raise ValueError('selected local source does not contain this plugin')


def check_sync(source: Path, cache: Path, refs: set[str]) -> list[dict]:
    """Only flag problems where source has the file and cache doesn't match.

    Docs often reference illustrative paths (e.g. ``scripts/my-script.sh``) that
    don't exist in the real source tree — those are not sync problems, they're
    just examples. We ignore them. Cache-only files (leftovers from older
    versions) are also not actionable for the current sync check.
    """
    diffs: list[dict] = []
    for ref in sorted(refs):
        src = source / ref
        if not src.exists() or src.is_dir():
            continue  # example ref, non-file, or path that never existed in source
        dst = cache / ref
        if not dst.exists():
            diffs.append({"path": ref, "status": "missing_in_cache", "src": str(src), "dst": str(dst)})
            continue
        if dst.is_dir():
            continue
        if sha256(src) != sha256(dst):
            diffs.append({"path": ref, "status": "diverged", "src": str(src), "dst": str(dst)})
    return diffs


def check_cache_parity(
    *,
    source: Path,
    claude_cache: Path,
    codex_cache: Path,
    refs: set[str],
) -> list[dict]:
    """Compare installed Claude and Codex caches for ``refs``.

    The source repo defines the authoritative ref set. The comparison itself is
    cache-to-cache so CI catches the specific failure where one installed host
    has newer coordination code than the other.
    """
    diffs: list[dict] = []
    for ref in sorted(refs):
        src = source / ref
        if not src.exists() or src.is_dir():
            continue
        claude = claude_cache / ref
        codex = codex_cache / ref
        if not claude.exists():
            diffs.append({
                "path": ref,
                "status": "missing_in_claude_cache",
                "claude": str(claude),
                "codex": str(codex),
            })
            continue
        if not codex.exists():
            diffs.append({
                "path": ref,
                "status": "missing_in_codex_cache",
                "claude": str(claude),
                "codex": str(codex),
            })
            continue
        if claude.is_dir() or codex.is_dir():
            continue
        if sha256(claude) != sha256(codex):
            diffs.append({
                "path": ref,
                "status": "host_cache_diverged",
                "claude": str(claude),
                "codex": str(codex),
            })
    return diffs


def suggest_fix(source: Path, cache: Path) -> str:
    return (
        f"  rsync -av --delete --exclude=.git --exclude=node_modules --exclude=__pycache__ "
        f"{source}/ {cache}/"
    )


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description="Check plugin source ↔ cache sync for plugin work.")
    p.add_argument("--host", choices=["claude", "codex"], default="claude", help="Plugin host cache to inspect (default: claude)")
    p.add_argument("--source", default=".", help="Plugin source repo root (default: cwd)")
    p.add_argument("--cache", default=None, help="Plugin cache dir (default: resolve from plugin.json version + marketplace)")
    p.add_argument("--marketplace", default=None, help="Marketplace name (default: autodetect from parent marketplace.json)")
    p.add_argument("--json", action="store_true", help="Emit JSON report instead of human-readable")
    p.add_argument("--fail-on-missing-cache", action="store_true", help="Treat a missing cache dir as exit 1 (default: exit 0)")
    p.add_argument(
        "--coordination-cache-parity",
        action="store_true",
        help="Compare installed Claude and Codex caches for coordination surfaces.",
    )
    p.add_argument(
        "--claude-cache",
        default=None,
        help="Claude cache dir for --coordination-cache-parity.",
    )
    p.add_argument(
        "--codex-cache",
        default=None,
        help="Codex cache dir for --coordination-cache-parity.",
    )
    return p.parse_args()


def main() -> int:
    args = parse_args()
    source = Path(args.source).resolve()
    if args.coordination_cache_parity:
        claude_manifest = load_manifest(source, "claude")
        codex_manifest = load_manifest(source, "codex")
        name = claude_manifest.get("name")
        version = claude_manifest.get("version")
        if not name or not version:
            print("error: .claude-plugin/plugin.json missing name or version", file=sys.stderr)
            return 2
        if codex_manifest.get("name") != name or codex_manifest.get("version") != version:
            print("error: Claude and Codex manifests disagree on name/version", file=sys.stderr)
            return 2

        if args.claude_cache:
            claude_cache = Path(args.claude_cache).resolve()
        else:
            claude_cache, _ = default_cache(
                source, "claude", name, version, args.marketplace, allow_source_symlink=True
            )
        if args.codex_cache:
            codex_cache = Path(args.codex_cache).resolve()
            stale_versions: list[Path] = []
        else:
            codex_cache, stale_versions = default_cache(
                source, "codex", name, version, args.marketplace, allow_source_symlink=True
            )

        missing: list[dict] = []
        if not claude_cache.exists():
            missing.append({"host": "claude", "cache": str(claude_cache)})
        if not codex_cache.exists():
            missing.append({"host": "codex", "cache": str(codex_cache)})
        if missing:
            if args.json:
                print(json.dumps({
                    "mode": "coordination-cache-parity",
                    "plugin": name,
                    "version": version,
                    "source": str(source),
                    "claude_cache": str(claude_cache),
                    "codex_cache": str(codex_cache),
                    "missing_caches": missing,
                    "stale_codex_versions": [str(p) for p in stale_versions],
                    "diffs": [],
                }, indent=2))
            else:
                for item in missing:
                    print(
                        f"cache for {item['host']} {name}@{version} not installed "
                        f"at {item['cache']}",
                        file=sys.stderr,
                    )
                if stale_versions:
                    print("found other installed Codex version(s):", file=sys.stderr)
                    for stale in stale_versions:
                        print(f"  {stale}", file=sys.stderr)
            return 1

        refs = find_coordination_surfaces(source)
        diffs = check_cache_parity(
            source=source,
            claude_cache=claude_cache,
            codex_cache=codex_cache,
            refs=refs,
        )
        if args.json:
            print(json.dumps({
                "mode": "coordination-cache-parity",
                "plugin": name,
                "version": version,
                "source": str(source),
                "claude_cache": str(claude_cache),
                "codex_cache": str(codex_cache),
                "refs_checked": sorted(refs),
                "diffs": diffs,
            }, indent=2))
            return 1 if diffs else 0
        else:
            if not diffs:
                print(
                    f"✅ coordination cache parity: {name}@{version} "
                    f"all {len(refs)} coordination surfaces match"
                )
                print(f"   claude: {claude_cache}")
                print(f"   codex:  {codex_cache}")
            else:
                print(
                    f"❌ coordination cache parity: {name}@{version} "
                    f"{len(diffs)} file(s) diverged between host caches"
                )
                print(f"   claude: {claude_cache}")
                print(f"   codex:  {codex_cache}")
                print()
                for d in diffs:
                    status = d["status"]
                    path = d["path"]
                    if status == "missing_in_claude_cache":
                        print(f"   [MISSING IN CLAUDE CACHE] {path}")
                    elif status == "missing_in_codex_cache":
                        print(f"   [MISSING IN CODEX CACHE]  {path}")
                    elif status == "host_cache_diverged":
                        print(f"   [HOST CACHE DIVERGED]     {path}")
            return 1 if diffs else 0

    manifest = load_manifest(source, args.host)
    name = manifest.get("name")
    version = manifest.get("version")
    if not name or not version:
        print("error: plugin.json missing name or version", file=sys.stderr)
        return 2

    if args.cache:
        cache = Path(args.cache).resolve()
        stale_versions: list[Path] = []
    else:
        cache, stale_versions = default_cache(
            source, args.host, name, version, args.marketplace, allow_source_symlink=True
        )

    if not cache.exists():
        if args.host == "codex" and stale_versions:
            print(f"cache for {name}@{version} not installed at {cache}", file=sys.stderr)
            print("found other installed Codex version(s):", file=sys.stderr)
            for stale in stale_versions:
                print(f"  {stale}", file=sys.stderr)
            return 1
        msg = f"cache not installed at {cache} — skipping (use --fail-on-missing-cache to enforce)"
        print(msg, file=sys.stderr)
        return 1 if args.fail_on_missing_cache else 0

    if args.host == "codex":
        refs = find_codex_surfaces(source, manifest)
    else:
        refs = find_references(source)
        # Always also check the manifest + hooks even if not referenced via ${CLAUDE_PLUGIN_ROOT}
        for extra in (".claude-plugin/plugin.json", "hooks/hooks.json"):
            if (source / extra).exists():
                refs.add(extra)

    diffs = check_sync(source, cache, refs)

    if args.json:
        print(json.dumps({
            "host": args.host,
            "plugin": name,
            "version": version,
            "source": str(source),
            "cache": str(cache),
            "stale_codex_versions": [str(p) for p in stale_versions] if args.host == "codex" else [],
            "diffs": diffs,
        }, indent=2))
    else:
        if not diffs:
            print(f"✅ {args.host} {name}@{version}: all {len(refs)} referenced files in sync")
            print(f"   source: {source}")
            print(f"   cache:  {cache}")
        else:
            print(f"❌ {args.host} {name}@{version}: {len(diffs)} file(s) out of sync between source and cache")
            print(f"   source: {source}")
            print(f"   cache:  {cache}")
            print()
            for d in diffs:
                status = d["status"]
                path = d["path"]
                if status == "missing_in_cache":
                    print(f"   [MISSING IN CACHE] {path}")
                elif status == "diverged":
                    print(f"   [DIVERGED]         {path}")
            print()
            print("to resync:")
            print(suggest_fix(source, cache))
        if args.host == "codex" and stale_versions:
            print()
            print("stale Codex cache version(s) still installed:")
            for stale in stale_versions:
                print(f"   {stale}")
            print("to prune:")
            print("  python3 scripts/prune_codex_plugin_cache.py --source . --apply")

    return 1 if diffs else 0


if __name__ == "__main__":
    sys.exit(main())
