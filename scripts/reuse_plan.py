#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2025-2026 Tyrone Ross, Jr
# SPDX-License-Identifier: Apache-2.0
"""Find existing implementations and check the reuse decision before a build."""
import argparse
import json
from pathlib import Path
import re
import subprocess

NEW = re.compile(r"\b(?:add|build|create|introduce|implement|design|new)\b[^.\n]{0,70}\b(?:service|runtime|plugin|feature|capability|module|package|adapter|component|library|subsystem|app|integration|endpoint|worker|dashboard|command|workflow)s?\b", re.I)
FIELDS = ("Assessed", "Decision", "Core", "Extension", "Isolation test", "Storage")
IGNORE = {"node_modules", "target", "vendor", "dist", "worktrees", ".build-loop", ".git"}
SKIP = {"build", "with", "from", "into", "this", "that", "create", "implement", "module", "feature", "support", "using", "shared"}


def candidates(repo, goal):
    """Rank tracked source and path matches. Never execute the inspected code."""
    words = set(re.findall(r"[a-z0-9]{3,}", goal.lower())) - SKIP
    paths = subprocess.check_output(["git", "ls-files", "-z"], cwd=repo, timeout=15)
    # Limit search to source files and return paths only. A filename alone can
    # miss shared helpers whose folder reflects the previous consumer.
    content = set()
    terms = sorted(words, key=lambda w: (-len(w), w))[:8]
    if terms:
        result = subprocess.run(["git", "grep", "--cached", "-Ilzi", "-E",
            "-e", "|".join(terms), "--", "*.py", "*.ts", "*.tsx", "*.rs", "*.go",
            "*.swift", "*.js", "*.kt", "*.java", "*.cpp", "*.mjs", "*.rb", "*.cs"],
            cwd=repo, capture_output=True, timeout=25)
        if result.returncode not in (0, 1):
            raise ValueError("Cannot search tracked source")
        content.update(result.stdout.split(b"\0"))
    ranked = []
    for raw in paths.split(b"\0"):
        p = Path(raw.decode(errors="replace"))
        if not p.suffix or IGNORE.intersection(p.parts):
            continue
        tokens = set(re.findall(r"[a-z0-9]+", re.sub(r"([a-z])([A-Z])", r"\1 \2", str(p)).lower()))
        hits = sorted(words & tokens)
        if hits or raw in content:
            ranked.append((len(hits) * 2 + int(raw in content), str(p), hits, raw in content))
    return [{"path": path, "path_terms": hits, "source_match": source}
            for _, path, hits, source in
            sorted(ranked, key=lambda x: (-x[0], x[1]))[:20]]


def verify(lines, repo, required=False):
    start = next((n for n, line in lines if line.strip().lower() == "## reuse assessment"), None)
    if start is None:
        new_source = any(re.search(
            r"^\s*(?:[-*]\s*)?(?:create|add|new file)\s*:?\s*`?[^\s`]+\.(?:py|rs|go|ts|tsx|swift|js|kt|java|cpp)\b", line, re.I)
            for _, line in lines)
        if required or new_source or any(NEW.search(re.sub(r"`[^`]*`", "", line)) and not re.search(
                r"\b(?:no new|to the existing|do not (?:create|add|introduce)|reversible\?)", line, re.I)
                for _, line in lines):
            return ["Add ## Reuse assessment before implementation. Run scripts/reuse_plan.py with the goal."]
        return []
    data = {}
    for n, line in lines:
        if n <= start:
            continue
        if re.match(r"^#{1,2}\s", line):
            break
        key, _, value = line.strip().lstrip("- ").partition(":")
        if key in FIELDS:
            data[key] = value.strip()
    errors = []
    for field in FIELDS:
        value = data.get(field, "")
        if len(value) < 10 or re.match(r"^(?:tbd|todo|unknown|n/a|none|placeholder|<)", value, re.I):
            errors.append(f"{field} needs a concrete explanation")
    decision = data.get("Decision", "")
    if not re.match(r"^(reuse|extend|new)\s+\S", decision, re.I):
        errors.append("Decision must start with reuse, extend or new and give a reason")
    if decision.lower().startswith("new ") and not re.search(r"\b(cannot|lacks?|missing|incompatible|unsupported|no existing|does not)\b", decision, re.I):
        errors.append("Explain the missing capability that requires new code")
    assessed = data.get("Assessed", "")
    paths = re.findall(r"`([^`]+)`", assessed)
    if not paths and not (assessed.startswith("Greenfield ") and decision.lower().startswith("new ")):
        errors.append("Assessed must cite existing repository files in backticks or explain a Greenfield search")
    if repo:
        root = Path(repo).resolve()
        for name in paths:
            p = root / name
            if Path(name).is_absolute() or ".." in Path(name).parts or not p.resolve().is_relative_to(root) or not p.is_file():
                errors.append(f"Invalid reuse evidence path {name}")
        if not paths and assessed.startswith("Greenfield "):
            files = subprocess.run(["git", "ls-files", "-z", "--", "*.py", "*.swift", "*.ts",
                                    "*.rs", "*.js", "*.go", "*.tsx", "*.kt", "*.java", "*.cpp"],
                                   cwd=root, capture_output=True, timeout=10)
            if files.returncode or files.stdout:
                errors.append("Existing or unverified code requires a file-backed assessment")
    # Excluding tests does not demonstrate that the core runs without an extension.
    if not re.search(r"\b(?:without|disable|remove|unplug|isolated|independent|detach|"
                     r"with\s+(?!(?:no|neither|zero)\b)[\w -]*?"
                     r"\b(?:adapter|extension|module|plugin|component)s?\s+"
                     r"(?:excluded|disabled|removed)(?=\s*(?:[.,;]|$)))\b",
                     data.get("Isolation test", ""), re.I):
        errors.append("Show how the core and other extensions work without this change")
    return errors


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("goal")
    parser.add_argument("--repo", type=Path, default=Path.cwd())
    args = parser.parse_args()
    print(json.dumps({"candidates": candidates(args.repo, args.goal), "required": FIELDS}, indent=2))
