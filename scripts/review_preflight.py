# SPDX-FileCopyrightText: 2026 Tyrone Ross, Jr
# SPDX-License-Identifier: Apache-2.0
# capability:
#   purpose: Validate Python changes before independent review.
#   application: validation
#   status: active
"""Read-only review signals. Never run repository code or dispatch a model."""
from __future__ import annotations

import ast
import os
from pathlib import Path
import re
import stat
import subprocess


def changed_paths(base: str) -> list[str]:
    """Compare current tracked content to the build baseline, including staged work."""
    if not re.fullmatch(r"[0-9a-fA-F]{7,64}", base):
        raise ValueError("provide a Git commit SHA as the review baseline")
    result = subprocess.run(
        ["git", "diff", "--no-ext-diff", "--no-textconv", "--name-only", "--no-renames",
         "-z", base, "--"], capture_output=True, check=True)
    return [os.fsdecode(item) for item in result.stdout.split(b"\0") if item]


def constant_conditions(tree: ast.AST) -> list[int]:
    """Only ternaries with literal boolean conditions. Leave guard statements alone."""
    return sorted(node.lineno for node in ast.walk(tree)
                  if isinstance(node, ast.IfExp) and isinstance(node.test, ast.Constant)
                  and type(node.test.value) is bool)


def inspect_file(root: Path, name: str) -> dict:
    path = root / name
    try:
        if (Path(name).is_absolute() or ".." in Path(name).parts
                or path.resolve() != path or not stat.S_ISREG(path.lstat().st_mode)):
            return {"state": "unverified", "reason": "not a regular checkout file"}
        # Decode as UTF-8 only. Never load a codec specified by repository content.
        with path.open("rb") as source:
            data = source.read(2**20 + 1)
        if len(data) > 2**20:
            return {"state": "unverified", "reason": "exceeds 1 MiB review budget"}
        tree = ast.parse(data.decode("utf-8-sig"), filename=name)
        # Catch context errors such as return outside a function. Do not execute.
        compile(tree, name, "exec", dont_inherit=True)
    except SyntaxError as exc:
        return {"state": "syntax_error", "line": exc.lineno, "reason": exc.msg}
    except FileNotFoundError:
        return {"state": "unverified", "reason": "missing or deleted"}
    except (OSError, UnicodeError, RuntimeError, ValueError, OverflowError) as exc:
        return {"state": "unverified", "reason": type(exc).__name__}
    lines = constant_conditions(tree)
    if lines:
        return {"state": "inspect_constant_branch", "lines": lines[:10], "count": len(lines)}
    return {"state": "clear"}


def scan(files: list[str]) -> dict:
    root = Path.cwd().resolve()
    issues = []
    checked = 0
    for name in sorted(set(files)):
        if not name.endswith(".py"):
            continue
        row = inspect_file(root, name)
        if row["state"] != "unverified":
            checked += 1
        if row["state"] != "clear":
            issues.append({"path": name, **row})
    return {"checked_python": checked, "findings": issues,
            "next": "triage_and_continue" if issues else "continue_review"}
