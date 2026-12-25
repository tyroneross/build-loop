#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2025-2026 Tyrone Ross, Jr <46267523+tyroneross@users.noreply.github.com>
# SPDX-License-Identifier: Apache-2.0
"""Tests for lesson_duplicates.py: plan is read-only, apply moves copies and logs them."""
from __future__ import annotations

import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import lesson_duplicates as ld  # noqa: E402

CAPTURED = '---\nname: x\ntype: lesson\nsource_run_id: capture-20261203T195019\n---\n\nBody.\n'
HAND_WRITTEN = '---\nname: x\ntype: lesson\nsource_run_id: run_20261203\n---\n\nBody.\n'
SLUG = "the-restructured-folder-layout-now-matches"


def _lesson(root: Path, project: str | None, name: str, text: str = CAPTURED) -> Path:
    lane = root / "projects" / project / "lessons" if project else root / "lessons"
    lane.mkdir(parents=True, exist_ok=True)
    path = lane / name
    path.write_text(text, encoding="utf-8")
    return path


def _store(tmp_path: Path) -> Path:
    root = tmp_path / "store"
    _lesson(root, "_unscoped", f"2026-12-03-lesson-2026-12-03-{SLUG}.md")
    _lesson(root, "groundwork", f"2026-12-03-lesson-2026-12-03-{SLUG}.md")
    _lesson(root, "groundwork", f"2026-12-04-lesson-2026-12-04-{SLUG}.md")
    _lesson(root, "agent-rally-point", f"2026-12-05-{SLUG}.md")
    _lesson(root, "groundwork", "2026-12-04-lesson-2026-12-04-a-single-lesson.md")
    _lesson(root, None, "2026-06-18-verify-actual-state.md", HAND_WRITTEN)
    _lesson(root, "build-loop", "2026-06-19-verify-actual-state.md", HAND_WRITTEN)
    return root


def _files(root: Path) -> set[str]:
    return {p.relative_to(root).as_posix() for p in root.rglob("*.md")}


def test_plan_keeps_the_earliest_named_project_copy(tmp_path: Path) -> None:
    groups = ld.find_groups(_store(tmp_path))
    assert len(groups) == 1
    assert groups[0]["keep"] == f"projects/groundwork/lessons/2026-12-03-lesson-2026-12-03-{SLUG}.md"
    assert groups[0]["copies"] == [
        f"projects/_unscoped/lessons/2026-12-03-lesson-2026-12-03-{SLUG}.md",
        f"projects/groundwork/lessons/2026-12-04-lesson-2026-12-04-{SLUG}.md",
        f"projects/agent-rally-point/lessons/2026-12-05-{SLUG}.md",
    ]


def test_hand_written_lessons_sharing_a_slug_are_left_alone(tmp_path: Path) -> None:
    slugs = {group["slug"] for group in ld.find_groups(_store(tmp_path))}
    assert "verify-actual-state" not in slugs


def test_different_lessons_sharing_a_truncated_slug_are_not_merged(tmp_path: Path) -> None:
    root = tmp_path / "store"
    name = "lesson-2026-10-0{}-the-report-states-a-verified-fact-about-how-the-system-behav.md"
    head = CAPTURED.split("Body.")[0]
    _lesson(root, "a", "2026-10-01-" + name.format(1), head + "The report states a fact: teams use spaces.\n\nObserved in a session on 2026-10-01. Evidence: a\n")
    _lesson(root, "b", "2026-10-02-" + name.format(2), head + "The report states a fact: 2 of 9 swaps measured.\n\nObserved in a session on 2026-10-02. Evidence: b\n")
    _lesson(root, "c", "2026-10-03-" + name.format(3), head + "The report states a fact:  2 of 9 swaps\nmeasured.\n\nObserved in a session on 2026-10-03. Evidence: c\n")
    groups = ld.find_groups(root)
    assert len(groups) == 1
    assert groups[0]["keep"].startswith("projects/b/")
    assert [c.split("/")[1] for c in groups[0]["copies"]] == ["c"]


def test_lessons_that_differ_below_a_blank_line_are_not_copies(tmp_path: Path) -> None:
    root = tmp_path / "store"
    head = CAPTURED.split("Body.")[0]
    tail = "\n\nObserved in a session on 2026-10-01.\n"
    _lesson(root, "a", "2026-10-01-lesson-2026-10-01-hooks-time-out.md", head + "Hooks time out.\n\nIt breaks on Linux." + tail)
    _lesson(root, "b", "2026-10-02-lesson-2026-10-02-hooks-time-out.md", head + "Hooks time out.\n\nIt works on macOS." + tail)
    assert ld.find_groups(root) == []


def test_plan_command_changes_nothing(tmp_path: Path, capsys) -> None:
    root = _store(tmp_path)
    before = _files(root)
    assert ld.main(["plan", "--root", str(root), "--json"]) == 0
    report = json.loads(capsys.readouterr().out)
    assert (report["groups"], report["copies"]) == (1, 3)
    assert _files(root) == before


def test_apply_moves_copies_logs_them_and_is_reversible(tmp_path: Path) -> None:
    root = _store(tmp_path)
    before = _files(root)
    log = tmp_path / "moves.jsonl"
    assert ld.main(["apply", "--root", str(root), "--log", str(log)]) == 0
    rows = [json.loads(line) for line in log.read_text().splitlines()]
    assert len(rows) == 3
    assert ld.find_groups(root) == []
    assert (root / f"projects/groundwork/lessons/2026-12-03-lesson-2026-12-03-{SLUG}.md").exists()
    for row in rows:
        assert not (root / row["from"]).exists()
        assert (root / row["to"]).read_text() == CAPTURED
        (root / row["to"]).rename(root / row["from"])
    assert {f for f in _files(root) if not f.startswith("archive/")} == before
    assert ld.main(["apply", "--root", str(root), "--log", str(log)]) == 0


def test_apply_without_a_log_is_refused(tmp_path: Path) -> None:
    root = _store(tmp_path)
    before = _files(root)
    assert ld.main(["apply", "--root", str(root)]) == 2
    assert _files(root) == before
