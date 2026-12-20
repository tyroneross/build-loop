#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2025-2026 Tyrone Ross, Jr
# SPDX-License-Identifier: Apache-2.0
"""Check declared Python module boundaries without importing the target project."""
import argparse
import ast
import json
from pathlib import Path


def edges(path):
    for node in ast.walk(ast.parse(path.read_bytes(), filename=str(path))):
        if isinstance(node, ast.Import):
            for alias in node.names:
                yield node.lineno, alias.name
        if isinstance(node, ast.ImportFrom):
            prefix = node.module or ""
            for alias in node.names:
                yield node.lineno, (prefix + "." + alias.name).strip(".")


def check(root):
    root = Path(root).resolve()
    config = root/"module-boundaries.json"
    if not config.exists():
        return []
    try:
        if config.resolve() != config:
            raise ValueError("use a direct boundary declaration")
        modules = json.loads(config.read_text())["python"]
        if not isinstance(modules, dict) or not modules.get("core"):
            raise ValueError("declare core modules")
        files = {}
        names = {}
        for owner, paths in modules.items():
            if not isinstance(paths, list) or not paths:
                raise ValueError("each owner requires a list of Python files")
            for name in paths:
                path = root/name
                if (Path(name).is_absolute() or path.resolve() != path or not path.is_relative_to(root)
                        or not path.is_file() or path.suffix != ".py" or path.stem in names):
                    raise ValueError(f"missing, unsafe or ambiguous module {name}")
                files[path] = owner
                names[path.stem] = owner
        failures = []
        for path, owner in files.items():
            for line, module in edges(path):
                for part in module.split("."):
                    other = names.get(part)
                    if other and other not in ("core", owner):
                        failures.append(f"{path.relative_to(root)}:{line} {owner} imports {other} via {module}")
                        break
        return failures
    except (ValueError, KeyError, SyntaxError, TypeError, OSError) as exc:
        return [f"Invalid module boundary check: {exc}"]


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", type=Path, default=Path.cwd())
    issues = check(parser.parse_args().repo)
    print(json.dumps({"violations":issues}))
    raise SystemExit(bool(issues))
