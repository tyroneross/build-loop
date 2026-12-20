#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2025-2026 Tyrone Ross, Jr <46267523+tyroneross@users.noreply.github.com>
# SPDX-License-Identifier: Apache-2.0
"""Guard build-loop worktree creation so worktrees never sprawl outside the canonical location.

Constants
---------
CANONICAL_WORKTREE_ROOT : str
    Relative path (from project root) where all build-loop worktrees live.
    Value: "worktrees/managed/build-loop"

WORKTREE_BRANCH_PREFIX : str
    Required prefix for all build-loop worktree branches.
    Value: "bl/"

Public API
----------
assert_worktree_path(workdir, target_path)
    Raise ValueError if target_path is not under the selected Build Loop root.

canonical_worktree_path(workdir, slug) -> Path
    Return the canonical worktree path for the given slug.

canonical_branch_name(slug, chunk=None) -> str
    Return a bl/-prefixed sanitized branch name.

create_guarded_worktree(workdir, slug, *, branch=None, base="main", chunk=None, record=True, purpose=None, close_criteria=None) -> dict
    Create a worktree under the canonical root and (optionally) log it to state.json.
    Returns {"path": str, "branch": str, "created": bool, "error": str|null}.

CLI
---
  worktree_guard.py --workdir . --slug <s> [--chunk c] [--base main] --json
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shlex
import subprocess
import sys
from pathlib import Path
from typing import Any

CANONICAL_WORKTREE_ROOT = "worktrees/managed/build-loop"
WORKTREE_BRANCH_PREFIX = "bl/"


def _sanitize_slug(slug: str) -> str:
    """Lowercase, replace non-alnum with '-', collapse consecutive dashes."""
    slug = slug.lower()
    slug = re.sub(r"[^a-z0-9]+", "-", slug)
    slug = re.sub(r"-{2,}", "-", slug)
    return slug.strip("-")


def primary_checkout(workdir: Path) -> Path:
    """Resolve linked checkout callers through Git, never through a path prefix."""
    workdir = workdir.resolve()
    if not (workdir / ".git").is_file():
        return workdir
    paths = subprocess.check_output(
        ["git", "-C", str(workdir), "worktree", "list", "--porcelain", "-z"]
    )
    return Path(os.fsdecode(paths.split(b"\0", 1)[0].removeprefix(b"worktree "))).resolve()


def project_root(main: Path) -> Path:
    return main.parent if main.name == "repo" else main


def managed_roots(workdir: Path) -> tuple[Path, ...]:
    """Only physical Build Loop containers qualify for unattended checks."""
    main = primary_checkout(workdir)
    roots = (project_root(main) / CANONICAL_WORKTREE_ROOT, main / ".build-loop/worktrees")
    return tuple(root for root in roots if root.resolve() == root)


def managed_checkout(workdir: Path, raw: Any) -> Path | None:
    """Resolve recorded paths without granting ownership to aliases or nested paths."""
    if not isinstance(raw, str) or not raw.strip():
        return None
    try:
        path = workdir / Path(raw).expanduser()
        if not path.is_symlink() and path.resolve().parent in managed_roots(workdir):
            return path.resolve()
    except (OSError, RuntimeError, ValueError, subprocess.SubprocessError):
        pass
    return None


def creation_root(workdir: Path) -> Path:
    main = primary_checkout(workdir)
    override = os.environ.get("BUILD_LOOP_WORKTREE_ROOT")
    if override:
        return Path(os.path.abspath(main / Path(override).expanduser()))
    return project_root(main) / CANONICAL_WORKTREE_ROOT


def assert_worktree_path(workdir: Path, target_path: str) -> None:
    root = creation_root(workdir)
    target = Path(target_path)
    if root.resolve() != root or target.is_symlink() or target.resolve().parent != root:
        raise ValueError(f"worktree path {target} must be a direct child of physical canonical root {root}")
    main = primary_checkout(workdir)
    if root == main or ".git" in root.parts:
        raise ValueError("choose a worktree directory separate from the checkout and Git metadata")


def canonical_worktree_path(workdir: Path, slug: str) -> Path:
    return creation_root(workdir) / _sanitize_slug(slug)


def _prepare_container(main: Path, path: Path) -> None:
    root = path.parent
    if main in root.parents:
        # A new project container can be shared with other tools. Never hide
        # pre-existing source files by dropping a wildcard into an existing folder.
        container = main / "worktrees" if root == main / CANONICAL_WORKTREE_ROOT else root
        if container.exists():
            container = root
        if not container.exists():
            container.mkdir(parents=True)
            with (container / ".gitignore").open("x") as ignore:
                ignore.write("*\n")
        if subprocess.run(["git", "check-ignore", "-q", str(path)], cwd=main).returncode:
            raise ValueError("choose an ignored worktree folder or set BUILD_LOOP_WORKTREE_ROOT")
    root.mkdir(parents=True, exist_ok=True)


def canonical_branch_name(slug: str, chunk: str | None = None) -> str:
    """Return 'bl/<slug>' or 'bl/<slug>-<chunk>', sanitized.

    Both slug and chunk are lowercased; non-alnum characters become '-'.
    """
    clean_slug = _sanitize_slug(slug)
    if chunk:
        clean_chunk = _sanitize_slug(chunk)
        return f"{WORKTREE_BRANCH_PREFIX}{clean_slug}-{clean_chunk}"
    return f"{WORKTREE_BRANCH_PREFIX}{clean_slug}"


def sparse_exclusions(main: Path) -> list[str]:
    """Only explicit data directories in the primary checkout can be omitted."""
    config = main / ".build-loop/config.json"
    if not config.exists():
        return []
    if config.resolve() != config:
        raise ValueError("worktree configuration must be a direct file")
    data = json.loads(config.read_text())
    policy = data.get("worktree") if isinstance(data, dict) else None
    if not isinstance(policy, dict):
        return []
    exclusions = policy.get("excludeData", [])
    if not isinstance(exclusions, list):
        raise ValueError("worktree.excludeData must be a list")
    for item in exclusions:
        if (not isinstance(item, str) or not re.fullmatch(r"[a-zA-Z0-9_-]+(?:/[a-zA-Z0-9_-]+)*", item)
                or item.split("/")[-1].lower() not in {"raw", "artifacts", "datasets", "outputs"}
                or (main / item).resolve() != main / item):
            raise ValueError(f"Unsafe worktree data exclusion {item!r}")
    return exclusions


def _reuse_checkout_images(main: Path, tree: Path) -> dict[str, Any] | None:
    """Offer a freshly populated checkout to the owner's optional local storage tool."""
    project = project_root(main)
    if (sys.platform != "darwin" or os.environ.get("BUILD_LOOP_SHARE_IMAGES") == "0"
            or project.name.casefold() == "easy-terminal"
            or not project.is_relative_to(Path.home() / "dev")
            or tree.parent != project / CANONICAL_WORKTREE_ROOT):
        return None
    tool = Path.home() / ".local/bin/disk-cleanup"
    try:
        if not tool.is_file() or not os.access(tool, os.X_OK):
            return None
        # Never resolve a command, script or Python import from the new checkout.
        script = tool.resolve(strict=True)
        info = script.stat()
        if info.st_uid != os.getuid() or info.st_mode & 0o022 or script.is_relative_to(tree):
            return {"incomplete": True}
        output = subprocess.check_output(
            [sys.executable, "-I", script, "storage", "worktree", "--checkout", tree],
            cwd=Path.home(), stderr=subprocess.PIPE, timeout=30,
            env={"HOME": str(Path.home()), "PATH": os.defpath},
        )
        report = json.loads(output)
        counts = ("shared", "held", "private_bytes_before")
        if (isinstance(report, dict) and isinstance(report.get("incomplete"), bool)
                and all(type(report.get(k)) is int and report[k] >= 0 for k in counts)):
            return {k: report[k] for k in (*counts, "incomplete")}
    except (OSError, RuntimeError, ValueError, subprocess.SubprocessError):
        pass
    return {"incomplete": True}


def create_guarded_worktree(
    workdir: Path,
    slug: str,
    *,
    branch: str | None = None,
    base: str = "main",
    chunk: str | None = None,
    record: bool = True,
    purpose: str | None = None,
    close_criteria: list[str] | None = None,
    run_id: str | None = None,
    success_criteria: list[str] | None = None,
    goal_source: str | None = None,
    include_data: bool = False,
) -> dict[str, Any]:
    """Create a git worktree under the canonical root and optionally record it.

    Parameters
    ----------
    workdir : Path
        Repository root.
    slug : str
        Short identifier for the worktree (e.g. run ID, feature name).
    branch : str | None
        Branch name to create. Defaults to canonical_branch_name(slug, chunk).
    base : str
        Base ref to branch from (default "main").
    chunk : str | None
        Optional chunk suffix appended to the default branch name.
    record : bool
        When True, calls log_decision.log_created_ref() to persist the ref in state.json.
    purpose : str | None
        Human-readable reason this isolated branch/worktree exists.
    close_criteria : list[str] | None
        Concrete criteria that make the branch/worktree eligible to close.

    Returns
    -------
    dict with keys:
        path    : str   — absolute path to the created worktree
        branch  : str   — branch name
        created : bool  — True if git worktree add succeeded
        error   : str | None — Git or goal-recording failure, else None
    """
    wt_branch = branch or canonical_branch_name(slug, chunk)
    try:
        if not ((workdir / ".git").is_file() or (workdir / ".git/HEAD").is_file()):
            raise ValueError("provide a Git checkout root as workdir")
        main = primary_checkout(workdir)
        wt_path = canonical_worktree_path(main, slug)
        exclusions = [] if include_data else sparse_exclusions(main)
    except (OSError, subprocess.SubprocessError, ValueError) as exc:
        return {"path": "", "branch": wt_branch, "created": False, "error": str(exc)}

    goal_recorded = False
    if success_criteria is not None or goal_source is not None or run_id is not None:
        if not record or not run_id or not purpose or not success_criteria or not goal_source:
            return {"path": str(wt_path), "branch": wt_branch, "created": False,
                    "error": "goal recording requires run_id, purpose, success_criteria, goal_source and record=True"}
        from ref_goals import contract_error
        validation = contract_error({"goal_history": [{"revision": 1, "goal": purpose,
            "success_criteria": success_criteria, "source": goal_source,
            "reason": "initial goal", "recorded_at": "pending creation"}]})
        if validation:
            return {"path": str(wt_path), "branch": wt_branch, "created": False, "error": validation}

    # Guard: ensure path is under canonical root (should always pass here, but
    # be defensive in case caller passed an explicit branch that altered path).
    try:
        assert_worktree_path(main, str(wt_path))
        document = not wt_path.parent.exists() or wt_path.parent in managed_roots(main)
        _prepare_container(main, wt_path)
    except (OSError, ValueError) as exc:
        return {"path": str(wt_path), "branch": wt_branch, "created": False, "error": str(exc)}

    if document:
        template = Path(__file__).resolve().parent.parent / "templates/worktrees-README.md"
        try:
            content = template.read_text(encoding="utf-8").replace(
                "{{repository}}", str(main)
            ).replace("{{repository_command}}", shlex.quote(str(main)))
            with (wt_path.parent / "README.md").open("x", encoding="utf-8") as readme:
                readme.write(content)
        except FileExistsError:
            pass  # Preserve user documentation, including concurrent creation.
        except OSError as exc:
            return {"path": str(wt_path), "branch": wt_branch, "created": False,
                    "error": f"could not document worktree directory: {exc}"}

    result = subprocess.run(
        ["git", "worktree", "add", *(["--no-checkout"] if exclusions else []), "-b", wt_branch, str(wt_path), base],
        cwd=str(workdir),
        capture_output=True,
        text=True,
    )

    if result.returncode != 0:
        error_msg = result.stderr.strip() or f"git worktree add exited with code {result.returncode}"
        return {"path": str(wt_path), "branch": wt_branch, "created": False, "error": error_msg}

    if exclusions:
        # Start empty. Never populate and then delete a user's data tree.
        patterns = "/*\n" + "".join(f"!/{item}/\n" for item in exclusions)
        try:
            subprocess.run(["git", "sparse-checkout", "set", "--no-cone", "--stdin"],
                           cwd=wt_path, input=patterns, text=True, capture_output=True, check=True)
            subprocess.run(["git", "read-tree", "-mu", "HEAD"], cwd=wt_path,
                           capture_output=True, check=True)
        except (OSError, subprocess.CalledProcessError) as exc:
            return {"path": str(wt_path), "branch": wt_branch, "created": True,
                    "error": f"worktree retained, data selection failed: {exc}"}

    if success_criteria is not None:
        from ref_goals import record as record_goal
        try:
            record_goal(workdir, {"run_id": run_id, "branch": wt_branch, "path": str(wt_path),
                        "expected_revision": 0, "goal": purpose, "success_criteria": success_criteria,
                        "source": goal_source, "reason": "initial goal", "close_criteria": close_criteria})
            goal_recorded = True
        except (ValueError, OSError, TimeoutError) as exc:
            return {"path": str(wt_path), "branch": wt_branch, "created": True,
                    "goal_status": "missing_goal", "error": f"worktree retained; goal recording failed: {exc}"}

    if record and not goal_recorded:
        # Import here to avoid circular dependency issues and keep this module stdlib-only
        # at the import level (log_decision is also stdlib-only).
        import importlib.util

        # Resolve log_decision relative to this script's directory.
        here = Path(__file__).parent
        spec = importlib.util.spec_from_file_location("log_decision", here / "log_decision.py")
        if spec and spec.loader:
            ld = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(ld)  # type: ignore[arg-type]
            try:
                payload = {
                    "kind": "worktree",
                    "path": str(wt_path),
                    "branch": wt_branch,
                    "review_hold": False,
                    "purpose": purpose or f"isolated worktree for {slug}",
                }
                if close_criteria:
                    payload["close_criteria"] = close_criteria
                ld.log_created_ref(
                    workdir,
                    payload,
                )
            except SystemExit as exc:
                # log failure is non-fatal; worktree was already created
                print(f"warning: log_created_ref failed: {exc}", file=sys.stderr)

    created = {"path": str(wt_path), "branch": wt_branch, "created": True, "error": None,
               "goal_status": "recorded" if goal_recorded else "missing_goal"}
    images = _reuse_checkout_images(main, wt_path)
    if images is not None:
        created["image_storage"] = images
    return created


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Create a guarded build-loop worktree.")
    parser.add_argument("--workdir", default=".", help="Repository root (default: .)")
    parser.add_argument("--slug", required=True, help="Short identifier for the worktree")
    parser.add_argument("--chunk", default=None, help="Optional chunk suffix for branch name")
    parser.add_argument("--base", default="main", help="Base ref to branch from (default: main)")
    parser.add_argument(
        "--no-record",
        action="store_true",
        help="Skip writing to state.json (default: record)",
    )
    parser.add_argument(
        "--purpose",
        default=None,
        help="Human-readable reason this branch/worktree exists.",
    )
    parser.add_argument(
        "--close-criterion",
        action="append",
        default=None,
        help="Repeatable close criterion for the lifecycle ledger.",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="Output result as JSON (default: human-readable)",
    )
    parser.add_argument("--include-data", action="store_true", help="Populate configured data directories for this task")
    parser.add_argument("--run-id")
    parser.add_argument("--success-criterion", action="append")
    parser.add_argument("--goal-source")
    args = parser.parse_args(argv)

    workdir = Path(args.workdir).resolve()
    result = create_guarded_worktree(
        workdir,
        args.slug,
        base=args.base, include_data=args.include_data,
        chunk=args.chunk,
        record=not args.no_record,
        purpose=args.purpose,
        close_criteria=args.close_criterion,
        run_id=args.run_id, success_criteria=args.success_criterion, goal_source=args.goal_source,
    )

    if args.json:
        print(json.dumps(result, indent=2))
    else:
        if result["created"]:
            print(f"created worktree: {result['path']} (branch: {result['branch']})")
        if result.get("error"):
            print(f"error: {result['error']}", file=sys.stderr)

    return 1 if result.get("error") or not result["created"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
