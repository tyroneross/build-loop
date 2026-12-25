#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2025-2026 Tyrone Ross, Jr <46267523+tyroneross@users.noreply.github.com>
# SPDX-License-Identifier: Apache-2.0
"""Tests for the deterministic build-loop-memory file locator."""
from __future__ import annotations

import hashlib
import json
import pytest
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from scripts import memory_locator as locator
from scripts import memory_telemetry


def test_store_owned_verifier_filters_invalidated_records(tmp_path, monkeypatch):
    verifier=tmp_path/'scripts/memory_search/evidence.py'
    verifier.parent.mkdir(parents=True);verifier.write_text('# evaluator installed')
    rows=[{'path':'lessons/current.md'},{'path':'lessons/stale.md'}]
    def verified(command, **kwargs):
        assert command[-3:] == ['verify','lessons/current.md','lessons/stale.md']
        return type('Result',(),{'stdout':json.dumps({'snapshot_valid':True,'records':{
            'lessons/current.md':{'available':True,'review_state':'unknown'},
            'lessons/stale.md':{'available':False,'validity_state':'needs_revalidation'}}})})()
    monkeypatch.setattr(locator.subprocess,'run',verified)
    kept,reasons=locator.verify_evidence(tmp_path,rows)
    assert [r['path'] for r in kept]==['lessons/current.md']
    assert kept[0]['evidence']['review_state']=='unknown'
    assert reasons and 'invalidated' in reasons[0]


def test_store_verifier_failure_never_returns_unchecked_evidence(tmp_path,monkeypatch):
    p=tmp_path/'scripts/memory_search/evidence.py';p.parent.mkdir(parents=True);p.write_text('# installed')
    def failed(*args,**kwargs):raise OSError('failed')
    monkeypatch.setattr(locator.subprocess,'run',failed)
    rows,reasons=locator.verify_evidence(tmp_path,[{'path':'lessons/a.md'}])
    assert not rows and 'verification_failed' in reasons[0]


def test_legacy_store_does_not_invent_review_or_validity(tmp_path):
    rows,reasons=locator.verify_evidence(tmp_path,[{'path':'lessons/a.md'}])
    assert rows[0]['evidence']['validity_state']=='unknown'
    assert rows[0]['evidence']['review_state']=='unknown'


def test_verifier_refuses_paths_outside_owner_store(tmp_path):
    p=tmp_path/'scripts/memory_search/evidence.py';p.parent.mkdir(parents=True);p.write_text('# installed')
    rows,reasons=locator.verify_evidence(tmp_path,[{'path':'/outside/a.md'}])
    assert not rows and 'outside canonical' in reasons[0]


def _write_index(root: Path, rows: list[dict]) -> Path:
    path = root / "indexes" / "INDEX.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")
    return path


def _row(
    root: Path,
    rel: str,
    *,
    title: str,
    project: str,
    tags: list[str],
    status: str = "active",
) -> dict:
    path = root / rel
    return {
        "canonical_path": rel,
        "checksum": hashlib.sha256(path.read_bytes()).hexdigest(),
        "id": rel.removesuffix(".md").replace("/", "-"),
        "project": project,
        "status": status,
        "tags": tags,
        "title": title,
        "type": "lesson",
    }


def test_fresh_index_returns_ranked_project_and_global_paths(tmp_path: Path) -> None:
    project_file = tmp_path / "projects" / "build-loop" / "lessons" / "hook-hygiene.md"
    global_file = tmp_path / "lessons" / "generic-timeout.md"
    other_file = tmp_path / "projects" / "other" / "lessons" / "hook-hygiene.md"
    for path, body in (
        (project_file, "# Hook hygiene\nResolve exit 127 and timeout failures."),
        (global_file, "# Timeout handling\nGeneric timeout guidance."),
        (other_file, "# Hook hygiene\nOther project."),
    ):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(body, encoding="utf-8")
    rows = [
        _row(tmp_path, str(project_file.relative_to(tmp_path)), title="Hook hygiene", project="build-loop", tags=["exit-127", "timeout"]),
        _row(tmp_path, str(global_file.relative_to(tmp_path)), title="Timeout handling", project="_global", tags=["timeout"]),
        _row(tmp_path, str(other_file.relative_to(tmp_path)), title="Hook hygiene", project="other", tags=["exit-127", "timeout"]),
    ]
    _write_index(tmp_path, rows)

    receipt = locator.locate(
        "hook exit 127 timeout",
        project="build-loop",
        memory_root=tmp_path,
        emit_telemetry=False,
    )

    assert receipt["engine"] == "index-jsonl"
    assert receipt["index_fresh"] is True
    assert receipt["results"][0]["path"] == str(project_file.relative_to(tmp_path))
    assert all(result["project"] != "other" for result in receipt["results"])


def test_newer_update_ledger_forces_rg_fallback(tmp_path: Path) -> None:
    target = tmp_path / "projects" / "build-loop" / "lessons" / "wrong-directory.md"
    target.parent.mkdir(parents=True)
    target.write_text("# Resolve tool state from git root\nAvoid cwd wrong directory writes.", encoding="utf-8")
    index = _write_index(tmp_path, [])
    ledger = tmp_path / "indexes" / "updates.jsonl"
    ledger.write_text("{}\n", encoding="utf-8")
    os.utime(index, ns=(1, 1))
    os.utime(ledger, ns=(2, 2))

    receipt = locator.locate(
        "cwd git root wrong directory",
        project="build-loop",
        memory_root=tmp_path,
        emit_telemetry=False,
    )

    assert receipt["engine"] in {"rg", "python-scan"}
    assert receipt["index_fresh"] is False
    assert receipt["results"][0]["path"] == str(target.relative_to(tmp_path))


def test_locator_emits_ranked_exposure_and_empty_result_telemetry(tmp_path: Path) -> None:
    first = tmp_path / "lessons" / "first.md"
    second = tmp_path / "lessons" / "second.md"
    for path, body in (
        (first, "# Exposure rank primary\nExposure rank telemetry primary result."),
        (second, "# Exposure rank\nExposure rank telemetry."),
    ):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(body, encoding="utf-8")
    _write_index(tmp_path, [
        _row(tmp_path, "lessons/first.md", title="Exposure rank primary", project="_global", tags=["telemetry"]),
        _row(tmp_path, "lessons/second.md", title="Exposure rank", project="_global", tags=["telemetry"]),
    ])
    telemetry_path = tmp_path / "isolated-telemetry.jsonl"

    ranked = locator.locate(
        "exposure rank telemetry",
        project="build-loop",
        memory_root=tmp_path,
        telemetry_path=telemetry_path,
    )
    empty = locator.locate(
        "quantum banana telescope",
        project="build-loop",
        memory_root=tmp_path,
        telemetry_path=telemetry_path,
    )

    ranked_row, empty_row = memory_telemetry.read_rows(telemetry_path)
    assert ranked_row["memory_ids_seen"] == [result["id"] for result in ranked["results"]]
    assert ranked_row["ranks"] == list(range(len(ranked["results"])))
    assert ranked_row["scores"] == [result["score"] for result in ranked["results"]]
    assert ranked_row["shown_count"] == len(ranked["results"])
    assert empty["results"] == []
    assert empty_row["ranks"] == []
    assert empty_row["scores"] == []
    assert empty_row["shown_count"] == 0
    assert empty_row["zero_result"] is True


def test_inactive_statuses_are_excluded_from_index_and_fallback(tmp_path: Path) -> None:
    statuses = ("archived", "deleted", "inactive", "superseded")
    paths: dict[str, Path] = {}
    for status in ("active", *statuses):
        path = tmp_path / "projects" / "build-loop" / "decisions" / f"{status}.md"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            f"---\nstatus: {status}\n---\n# Lifecycle decision filters\n{status} lifecycle decision filters.\n",
            encoding="utf-8",
        )
        paths[status] = path

    fallback = locator.locate(
        "lifecycle decision filters",
        project="build-loop",
        memory_root=tmp_path,
        emit_telemetry=False,
    )

    assert fallback["engine"] in {"rg", "python-scan"}
    assert [result["path"] for result in fallback["results"]] == [
        str(paths["active"].relative_to(tmp_path))
    ]
    assert locator._fallback_row(paths["superseded"], tmp_path)[0]["status"] == "superseded"

    _write_index(tmp_path, [
        _row(
            tmp_path,
            str(path.relative_to(tmp_path)),
            title="Lifecycle decision filters",
            project="build-loop",
            tags=["lifecycle", "filters"],
            status=status,
        )
        for status, path in paths.items()
    ])
    indexed = locator.locate(
        "lifecycle decision filters",
        project="build-loop",
        memory_root=tmp_path,
        emit_telemetry=False,
    )

    assert indexed["engine"] == "index-jsonl"
    assert [result["path"] for result in indexed["results"]] == [
        str(paths["active"].relative_to(tmp_path))
    ]


def test_checksum_change_for_ranked_file_forces_fallback(tmp_path: Path) -> None:
    target = tmp_path / "lessons" / "ci-suite.md"
    target.parent.mkdir(parents=True)
    target.write_text("# CI must run full suite", encoding="utf-8")
    row = _row(tmp_path, str(target.relative_to(tmp_path)), title="CI full suite", project="_global", tags=["ci", "tests"])
    _write_index(tmp_path, [row])
    target.write_text("# CI must run the full test suite\nUpdated canonical content.", encoding="utf-8")

    receipt = locator.locate(
        "ci full test suite",
        project="build-loop",
        memory_root=tmp_path,
        emit_telemetry=False,
    )

    assert receipt["engine"] in {"rg", "python-scan"}
    assert receipt["index_fresh"] is False
    assert receipt["results"][0]["path"] == str(target.relative_to(tmp_path))


def test_unrelated_query_returns_empty_instead_of_junk(tmp_path: Path) -> None:
    target = tmp_path / "lessons" / "hooks.md"
    target.parent.mkdir(parents=True)
    target.write_text("# Hook hygiene\nExit code handling.", encoding="utf-8")
    _write_index(tmp_path, [_row(tmp_path, "lessons/hooks.md", title="Hook hygiene", project="_global", tags=["hooks"])])

    receipt = locator.locate(
        "quantum banana telescope",
        project="build-loop",
        memory_root=tmp_path,
        emit_telemetry=False,
    )

    assert receipt["results"] == []


def test_empty_query_does_not_scan_corpus(tmp_path: Path) -> None:
    receipt = locator.locate(
        "the memory and build",
        project="build-loop",
        memory_root=tmp_path,
        emit_telemetry=False,
    )

    assert receipt["engine"] == "none"
    assert receipt["results"] == []
    assert "query_has_no_terms" in receipt["reasons"]


def test_index_path_cannot_escape_memory_root(tmp_path: Path) -> None:
    outside = tmp_path.parent / "outside-memory.md"
    outside.write_text("# Secret outside file\nquantum banana telescope", encoding="utf-8")
    malicious = {
        "canonical_path": "../outside-memory.md",
        "checksum": hashlib.sha256(outside.read_bytes()).hexdigest(),
        "id": "outside",
        "project": "_global",
        "status": "active",
        "tags": ["quantum", "banana", "telescope"],
        "title": "Outside memory",
        "type": "lesson",
    }
    _write_index(tmp_path, [malicious])

    receipt = locator.locate(
        "quantum banana telescope",
        project="build-loop",
        memory_root=tmp_path,
        emit_telemetry=False,
    )

    assert receipt["results"] == []


def test_read_only_lookup_does_not_create_missing_memory_root(tmp_path: Path) -> None:
    missing = tmp_path / "missing-memory"

    receipt = locator.locate(
        "hook timeout",
        project="build-loop",
        memory_root=missing,
    )

    assert not missing.exists()
    assert receipt["telemetry_correlation_id"] is None
    assert "telemetry_skipped_memory_root_missing" in receipt["reasons"]


def test_cli_plain_output_is_fetchable_absolute_path(tmp_path: Path, capsys) -> None:
    target = tmp_path / "lessons" / "routing.md"
    target.parent.mkdir(parents=True)
    target.write_text("# Protocol routing\nSingle source prevents drift.", encoding="utf-8")
    _write_index(tmp_path, [_row(tmp_path, "lessons/routing.md", title="Protocol routing", project="_global", tags=["single-source", "drift"])])

    code = locator.main([
        "--query", "protocol routing single source drift",
        "--project", "build-loop",
        "--memory-root", str(tmp_path),
        "--no-telemetry",
    ])

    assert code == 0
    assert capsys.readouterr().out.strip() == str(target.resolve())


def test_default_scope_hides_other_projects_and_all_projects_reveals_them(tmp_path: Path) -> None:
    """A repo-scoped agent cannot name the project that holds the answer.

    Without ALL_PROJECTS the sibling project's lesson is invisible, which is the
    defect this flag exists to remove -- so the test asserts BOTH regimes.
    """
    mine = tmp_path / "projects" / "build-loop" / "lessons" / "local-note.md"
    theirs = tmp_path / "projects" / "easy-terminal" / "lessons" / "ptyd-pane-ledger.md"
    for path, body in (
        (mine, "# Local note\nUnrelated local guidance."),
        (theirs, "# Ptyd pane ledger\nThe ptyd pane event ledger reconciles panes."),
    ):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(body, encoding="utf-8")
    _write_index(tmp_path, [
        _row(tmp_path, "projects/build-loop/lessons/local-note.md",
             title="Local note", project="build-loop", tags=[]),
        _row(tmp_path, "projects/easy-terminal/lessons/ptyd-pane-ledger.md",
             title="Ptyd pane ledger", project="easy-terminal", tags=["ptyd"]),
    ])

    scoped = locator.locate("ptyd pane ledger", project="build-loop",
                              memory_root=tmp_path, emit_telemetry=False)
    assert not any("easy-terminal" in r["path"] for r in scoped["results"])

    everywhere = locator.locate("ptyd pane ledger", project=locator.ALL_PROJECTS,
                                  memory_root=tmp_path, emit_telemetry=False)
    assert any("easy-terminal" in r["path"] for r in everywhere["results"])


def test_all_projects_scan_reaches_lanes_without_an_index(tmp_path: Path) -> None:
    """Fallback scan must widen too -- index freshness must not gate the flag."""
    target = tmp_path / "projects" / "spectra" / "retrospectives" / "2026-08-08" / "capture-run.md"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text("# Capture run\nSpectra capture walkthrough recording notes.", encoding="utf-8")

    found = locator.locate("spectra capture walkthrough", project=locator.ALL_PROJECTS,
                           memory_root=tmp_path, emit_telemetry=False)
    assert any("spectra" in r["path"] for r in found["results"])


def test_retrospectives_and_architecture_are_searchable_lanes() -> None:
    """These lanes hold real content; omitting them made it unreachable."""
    for lane in ("retrospectives", "architecture", "prompts"):
        assert lane in locator.CANONICAL_LANES


def test_stale_index_ranks_index_rows_plus_only_changed_files(tmp_path: Path) -> None:
    old = tmp_path / "projects" / "demo" / "lessons" / "sqlite-wal.md"
    old.parent.mkdir(parents=True)
    old.write_text("# SQLite WAL checkpoint budget", encoding="utf-8")
    index = _write_index(tmp_path, [_row(tmp_path, str(old.relative_to(tmp_path)), title="SQLite WAL checkpoint budget", project="demo", tags=["sqlite", "wal"])])
    os.utime(index, ns=(10, 10))
    os.utime(old, ns=(5, 5))
    new = old.parent / "sqlite-wal-growth.md"
    new.write_text("# SQLite WAL growth under load\nWAL checkpoint starvation.", encoding="utf-8")
    ledger = tmp_path / "indexes" / "updates.jsonl"
    ledger.write_text("{}\n", encoding="utf-8")

    receipt = locator.locate("sqlite wal checkpoint", project="demo", memory_root=tmp_path, emit_telemetry=False)

    assert receipt["engine"] == "index+delta"
    paths = {r["path"] for r in receipt["results"]}
    assert str(old.relative_to(tmp_path)) in paths
    assert str(new.relative_to(tmp_path)) in paths
    assert "index_delta_files: 1" in receipt["reasons"]


def test_unvetted_and_inactive_folders_are_never_returned(tmp_path: Path) -> None:
    decisions = tmp_path / "projects" / "demo" / "decisions"
    for folder in ("_review", "_history", "_activity"):
        path = decisions / folder / f"{folder}-sqlite.md"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("# SQLite WAL checkpoint decision", encoding="utf-8")
    vetted = decisions / "sqlite-wal.md"
    vetted.write_text("# SQLite WAL checkpoint decision", encoding="utf-8")

    receipt = locator.locate("sqlite wal checkpoint decision", project="demo", memory_root=tmp_path, emit_telemetry=False)

    assert [r["path"] for r in receipt["results"]] == [str(vetted.relative_to(tmp_path))]


def test_summary_field_ranks_and_function_words_are_ignored(tmp_path: Path) -> None:
    lessons = tmp_path / "projects" / "demo" / "lessons"
    lessons.mkdir(parents=True)
    (lessons / "procedure.md").write_text("x", encoding="utf-8")
    (lessons / "do-not-touch.md").write_text("y", encoding="utf-8")
    procedure = _row(tmp_path, "projects/demo/lessons/procedure.md", title="procedure", project="demo", tags=[])
    procedure["summary"] = "Install and verify the Mac app build"
    noise = _row(tmp_path, "projects/demo/lessons/do-not-touch.md", title="Do not touch it", project="demo", tags=[])
    _write_index(tmp_path, [procedure, noise])

    receipt = locator.locate("how do I install the Mac app build and verify it", project="demo", memory_root=tmp_path, emit_telemetry=False)

    assert "do" not in locator.query_terms("do it")
    assert [r["path"] for r in receipt["results"]] == ["projects/demo/lessons/procedure.md"]


@pytest.mark.parametrize('packet',[[],{'snapshot_valid':True,'records':[]},{'snapshot_valid':True,'records':{'lessons/a.md':[]}}])
def test_malformed_evidence_packet_fails_closed(tmp_path, monkeypatch, packet):
    from types import SimpleNamespace
    verifier=tmp_path/'scripts/memory_search/evidence.py';verifier.parent.mkdir(parents=True);verifier.write_text('')
    monkeypatch.setattr(locator.subprocess,'run',lambda *a,**kw:SimpleNamespace(stdout=json.dumps(packet)))
    kept,reasons=locator.verify_evidence(tmp_path,[{'path':'lessons/a.md'}])
    assert kept==[] and reasons[0].startswith('evidence_verification_failed')


def test_store_root_alias_preserves_internal_symlink_rejection(tmp_path):
    root=tmp_path/'store';root.mkdir()
    alias=tmp_path/'alias';alias.symlink_to(root,target_is_directory=True)
    assert locator.store_relative_path(root,alias/'lessons/a.md')=='lessons/a.md'
    internal=root/'shortcut';internal.symlink_to(root,target_is_directory=True)
    assert locator.store_relative_path(root,internal/'a.md')=='shortcut/a.md'


def test_body_index_finds_answer_missing_from_metadata(tmp_path):
    from scripts import content_index
    lessons=tmp_path/'projects/demo/lessons';lessons.mkdir(parents=True)
    target=lessons/'integration.md'
    target.write_text('# Integration notes\nThe zephyr receipt requires orchid admission and kestrel verification.\n')
    distractor=lessons/'zephyr.md';distractor.write_text('# Zephyr\nGeneral overview.\n')
    _write_index(tmp_path,[
        _row(tmp_path,str(target.relative_to(tmp_path)),title='Integration notes',project='demo',tags=[]),
        _row(tmp_path,str(distractor.relative_to(tmp_path)),title='Zephyr overview',project='demo',tags=[]),
    ])
    content_index.build(tmp_path,incremental=False)
    receipt=locator.locate('zephyr orchid kestrel',project='demo',memory_root=tmp_path,emit_telemetry=False)
    assert any(r['path']==str(target.relative_to(tmp_path)) for r in receipt['results'])
    assert any(r.startswith('body_index_candidates') for r in receipt['reasons'])
    # The old FTS match must not survive replacement of all query terms.
    target.write_text('# Integration notes\nThe corrected policy uses unrelated terms.\n')
    receipt=locator.locate('orchid kestrel',project='demo',memory_root=tmp_path,emit_telemetry=False)
    assert not any(r['path']==str(target.relative_to(tmp_path)) for r in receipt['results'])


def test_body_index_respects_scope_and_excluded_history(tmp_path):
    from scripts import content_index
    for relative in ('projects/demo/lessons/current.md','projects/other/lessons/foreign.md',
                     'projects/demo/decisions/_activity/old.md','projects/demo/lessons/revoked.md',
                     'tests/fixtures/incorrect.md','projects/demo/helpers/incorrect.md'):
        path=tmp_path/relative;path.parent.mkdir(parents=True,exist_ok=True)
        path.write_text(('---\nstatus: archived\n---\n' if 'revoked' in relative else '')+'# Notes\nZephyr orchid kestrel implementation.\n')
    content_index.build(tmp_path,incremental=False)
    receipt=locator.locate('zephyr orchid kestrel',project='demo',memory_root=tmp_path,emit_telemetry=False)
    assert [r['path'] for r in receipt['results']]==['projects/demo/lessons/current.md']


def test_unscoped_index_metadata_cannot_override_project_directory(tmp_path):
    paths = ["projects/opal/lessons/cobalt.md", "projects/other/lessons/cobalt.md"]
    for rel in paths:
        file = tmp_path / rel
        file.parent.mkdir(parents=True)
        file.write_text("# Cobalt retry")
    _write_index(tmp_path, [
        _row(tmp_path, rel, title="Cobalt retry", project="_unscoped",
             tags=[], status="proposed") for rel in paths
    ])
    hits = locator.locate("cobalt retry", project="opal", memory_root=tmp_path,
                          emit_telemetry=False)["results"]
    assert [(h["path"], h["project"], h["status"]) for h in hits] == [
        (paths[0], "opal", "proposed")]


def test_failed_read_log_keeps_results_without_phantom_receipt(tmp_path):
    lesson = tmp_path / "lessons/cobalt.md"
    lesson.parent.mkdir()
    lesson.write_text("# Cobalt retry")
    _write_index(tmp_path, [_row(tmp_path, "lessons/cobalt.md", title="Cobalt retry",
                                 project="_global", tags=[])])
    receipt = locator.locate("cobalt retry", memory_root=tmp_path,
                             telemetry_path=lesson / "impossible.jsonl")
    assert receipt["results"][0]["path"] == "lessons/cobalt.md"
    assert receipt["telemetry_correlation_id"] is None
    assert "telemetry_write_failed" in receipt["reasons"]


@pytest.mark.parametrize("fields,expected", [
    ("type: user-preference", "personal-preference"),
    ("type: pattern", "engineering-pattern"),
    ("type: debug-fix", "failure-prevention"),
    ("type: lesson\nname: latency comparison", "optimization"),
    ("type: lesson\nname: duplicate receipts", "failure-prevention"),
    ("type: lesson\nmemory_kind: engineering-pattern", "engineering-pattern"),
    ("type: pattern\nmemory_kind: optimization", "optimization"),
    ("type: lesson", None),
    ("type: pattern\nstatus: superseded", None),
    ("type: pattern\nstatus: draft", None),
])
def test_prework_matched_source_only(tmp_path, fields, expected):
    note = tmp_path / "note.md"
    note.write_text(f"---\n{fields}\ndescription: Check the result.\n---\nPrivate body.")
    evidence = {"available": True, "source_sha256": hashlib.sha256(note.read_bytes()).hexdigest()}
    row = {"path": note.name, "coverage": 1, "evidence": evidence}
    locator._attach_prework(row, tmp_path)
    assert row.get("memory_kind") == expected
    assert row.get("summary") == ("Check the result." if expected else None)


@pytest.mark.parametrize("coverage,available,changed,desc", [
    (0.2, True, False, "Weak match."),
    (1, False, False, "Unavailable."),
    (1, True, True, "Changed."),
    (1, True, False, "Authorization: Bearer fake-token"),
    (1, True, False, "Only " * 90 + "when offline."),
])
def test_prework_withheld(tmp_path, coverage, available, changed, desc):
    note = tmp_path / "note.md"
    note.write_text(f"---\ntype: pattern\ndescription: {desc}\n---\nBody.")
    evidence = {"available": available, "source_sha256": hashlib.sha256(note.read_bytes()).hexdigest()}
    if changed:
        note.write_text("---\ntype: pattern\ndescription: Replacement.\n---\nBody.")
    row = {"path": note.name, "coverage": coverage, "evidence": evidence}
    locator._attach_prework(row, tmp_path)
    assert "summary" not in row
