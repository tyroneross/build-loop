#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2025-2026 Tyrone Ross, Jr <46267523+tyroneross@users.noreply.github.com>
# SPDX-License-Identifier: Apache-2.0
"""Find auto-captured lessons that were filed more than once, and archive the copies.

The Stop-hook capture named each lesson `<capture date>-<slug>`, so one sentence
captured on several days, or from several repositories in one session, became
several files. On 2026-12-24 the owner's store held 1,211 such copies among
2,928 lessons filed since 2026-10-01.

    lesson_duplicates.py plan  [--root <store>] [--json]     read-only
    lesson_duplicates.py apply [--root <store>] --log <file> moves copies

Only files the capture wrote (`source_run_id: capture-...`) are considered, so a
hand-written lesson is never touched. Two files are copies only when their slug
AND their lesson sentence match: slugs stop at 60 characters, so different
lessons that open with the same words share one. Within a group the earliest
capture is kept; on a tie a named project wins over `_unscoped`. `apply` deletes
nothing: each copy moves to `archive/lesson-duplicates/<its original path>` and
every move is appended to the log, which is enough to move it back.

After `apply`, in the store, run these and commit the removals, `archive/` and
`indexes/` together (apply commits nothing, and the indexes still name the
moved files until rebuilt):

    python3 scripts/rebuild_memory_indexes.py
    python3 scripts/rebuild_memory_indexes.py --check
    python3 scripts/validate_memory_store.py --strict

Exit codes: 0 done, 1 a move failed (the log names what did move), 2 bad input.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

ARCHIVE_REL = Path("archive") / "lesson-duplicates"
_DATE = r"\d{4}-\d{2}-\d{2}"
_NAME_RE = re.compile(rf"^({_DATE})-(?:lesson-)?(?:{_DATE}-)?(?P<slug>.+)\.md$")
_CAPTURE_RE = re.compile(r"^source_run_id:\s*\"?capture-", re.MULTILINE)


def _lanes(root: Path) -> list[Path]:
    lanes = [root / "lessons"]
    projects = root / "projects"
    if projects.is_dir():
        lanes.extend(sorted(child / "lessons" for child in projects.iterdir()))
    return [lane for lane in lanes if lane.is_dir()]


def _captured_sentence(path: Path) -> str | None:
    """The lesson sentence of a capture-written file, normalized; None for any other file."""
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    if not text.startswith("---\n"):
        return None
    head, sep, body = text[4:].partition("\n---\n")
    if not sep or not _CAPTURE_RE.search(head):
        return None
    # The lesson is everything above the evidence or the closing sentence; a
    # lesson may itself hold a blank line, and two that differ below it are not copies.
    lesson = re.split(r"\n\s*\n(?=Evidence excerpt:|Observed in a session on )", body.strip(), maxsplit=1)[0]
    return " ".join(lesson.lower().split())


def find_groups(root: Path) -> list[dict]:
    """Group captured lessons by slug. Each group lists the file to keep and its copies."""
    by_slug: dict[tuple[str, str], list[tuple[str, int, str, Path]]] = {}
    for lane in _lanes(root):
        for path in lane.glob("*.md"):
            match = _NAME_RE.match(path.name)
            sentence = _captured_sentence(path) if match else None
            if sentence is None:
                continue
            rel = path.relative_to(root)
            unscoped = 1 if "_unscoped" in rel.parts else 0
            by_slug.setdefault((match["slug"], sentence), []).append((match[1], unscoped, rel.as_posix(), path))
    groups = []
    for (slug, _sentence), files in sorted(by_slug.items()):
        if len(files) < 2:
            continue
        files.sort(key=lambda row: row[:3])
        groups.append({
            "slug": slug,
            "keep": files[0][2],
            "copies": [row[2] for row in files[1:]],
        })
    return groups


def apply_plan(root: Path, groups: list[dict], log_path: Path) -> tuple[int, int]:
    """Move every copy under the archive. Returns (moved, failed)."""
    moved = failed = 0
    log_path.parent.mkdir(parents=True, exist_ok=True)
    with log_path.open("a", encoding="utf-8") as log:
        for group in groups:
            for rel in group["copies"]:
                src, dest = root / rel, root / ARCHIVE_REL / rel
                try:
                    if dest.exists():
                        raise FileExistsError(f"{dest} already exists")
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    src.rename(dest)
                except OSError as exc:
                    failed += 1
                    print(f"lesson_duplicates: could not move {rel}: {exc}", file=sys.stderr)
                    continue
                moved += 1
                log.write(json.dumps({"from": rel, "to": (ARCHIVE_REL / rel).as_posix(),
                                      "kept": group["keep"]}) + "\n")
                log.flush()
    return moved, failed


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("command", choices=("plan", "apply"))
    parser.add_argument("--root", default=None, help="Memory store root. Defaults to the resolved store.")
    parser.add_argument("--log", default=None, help="apply: JSONL move log to append to (required).")
    parser.add_argument("--json", action="store_true", help="plan: print the full plan as JSON.")
    args = parser.parse_args(argv)

    if args.root:
        root = Path(args.root).expanduser()
    else:
        from _paths import memory_store_root  # noqa: PLC0415
        root = memory_store_root()
    if not root.is_dir():
        print(f"lesson_duplicates: store not found: {root}", file=sys.stderr)
        return 2
    if args.command == "apply" and not args.log:
        print("lesson_duplicates: apply needs --log <file>", file=sys.stderr)
        return 2

    groups = find_groups(root)
    copies = sum(len(group["copies"]) for group in groups)
    if args.command == "plan":
        if args.json:
            print(json.dumps({"root": str(root), "groups": len(groups), "copies": copies,
                              "plan": groups}, indent=2))
        else:
            print(f"{copies} duplicate lesson files in {len(groups)} groups under {root}")
            for group in sorted(groups, key=lambda g: -len(g["copies"]))[:10]:
                print(f"  {len(group['copies']) + 1}x {group['slug'][:70]}  keep {group['keep']}")
            print("Run `apply --log <file>` to move the copies to "
                  f"{ARCHIVE_REL.as_posix()}/. Nothing is deleted.")
        return 0

    moved, failed = apply_plan(root, groups, Path(args.log).expanduser())
    print(f"moved {moved} of {copies} duplicate lesson files to {root / ARCHIVE_REL}; "
          f"{failed} failed; log {args.log}")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
