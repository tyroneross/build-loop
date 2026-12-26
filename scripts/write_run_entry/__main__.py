#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2025-2026 Tyrone Ross, Jr <46267523+tyroneross@users.noreply.github.com>
# SPDX-License-Identifier: Apache-2.0
"""write_run_entry/__main__.py — CLI entry for the deterministic Review-F writer.

Appends a run entry to `.build-loop/state.json.runs[]` and, for each active
experimental artifact, appends an `applied` row to
`.build-loop/experiments/<name>.jsonl` with correct confound tracking.

Contract:
  stdout      -> run_id on success, nothing else
  stderr      -> human-readable log lines
  exit 0      -> success
  exit 1      -> validation error (bad args, missing required field, wrong type)
  exit 2      -> filesystem error (permission denied, disk full, lock timeout)

Atomicity: fcntl.flock(LOCK_EX) on a sidecar .lock file + tmpfile + os.replace.
Additive migration: existing non-runs[] top-level keys are never touched.
Zero dependencies. Python 3.11+.

Canonical invocation:
  python3 scripts/write_run_entry/__main__.py --workdir <dir> --goal <goal> --outcome <pass|fail|partial>
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path

# When run directly (`python3 scripts/write_run_entry/__main__.py`), sys.path[0]
# is the package directory, so flat sibling imports work.  When imported via
# `python3 -m write_run_entry` with scripts/ on sys.path, __init__.py has already
# inserted the package dir.  Either way, also ensure the scripts/ parent is
# reachable so atomic_io is importable.
_PKG_DIR = Path(__file__).resolve().parent
_SCRIPTS_DIR = _PKG_DIR.parent
for _d in (str(_PKG_DIR), str(_SCRIPTS_DIR)):
    if _d not in sys.path:
        sys.path.insert(0, _d)

from iohelpers import (  # type: ignore  # noqa: E402
    OMISSION_SENSITIVE_FIELDS,
    CorruptStateError,
    append_experiment_rows,
    append_run_entry,
    log,
    merged_row,
    read_json,
)
from idtime import compute_run_id, iso_utc  # type: ignore  # noqa: E402
from validators import (  # type: ignore  # noqa: E402
    VALID_OUTCOMES,
    load_budget_summary,
    load_config_object,
    load_judge_decisions,
    load_security_findings,
    review_completeness_error,
    governing_auditor_verdict,
    is_self_review,
    auditor_rejection_error,
    normalize_entry_values,
    validate_entry,
)

VALID_OUTCOMES = VALID_OUTCOMES  # re-exported for help text


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    p = argparse.ArgumentParser(description="Deterministic Review-F writer for build-loop.")
    p.add_argument("--workdir", required=True, help="Project root containing .build-loop/")
    p.add_argument("--goal", required=True, help="Short goal text for this build")
    p.add_argument("--outcome", required=True, choices=sorted(VALID_OUTCOMES))
    p.add_argument("--host", default="claude_code",
                   choices=["claude_code", "codex", "gemini", "other"],
                   help="Recording host (parity with append_run; default claude_code). Fixes null-host runs.")
    p.add_argument(
        "--scope",
        choices=["build", "chunk", "none"],
        default="none",
        help=(
            "Review scope of this run. 'build' enables the review-completeness gate: "
            "a pass that touched code must carry a real independent-auditor verdict "
            "in judge_decisions[], or a trivial-run skip with its reason in "
            "--harness-json (exit 3 otherwise). Default 'none' = no gate."
        ),
    )
    p.add_argument("--phases-json", default=None, help="Per-phase status dict as JSON string")
    p.add_argument("--files-touched", default=None, help="Comma-separated list of files touched")
    p.add_argument("--files-touched-json", default=None,
                   help="Path to a JSON list of files touched, for long lists and names with commas")
    p.add_argument(
        "--files-touched-from-git",
        action="store_true",
        help="Derive from the run's diff range, or legacy state.preBuildSha..HEAD when unpinned",
    )
    p.add_argument(
        "--diagnostic-commands",
        default=None,
        help="Newline-separated commands run during build",
    )
    p.add_argument(
        "--manual-interventions-json",
        default=None,
        help="JSON list of {phase, note} objects",
    )
    p.add_argument(
        "--active-experimental-artifacts",
        default=None,
        help="Comma-separated experimental artifact names that triggered this run",
    )
    p.add_argument("--run-id", default=None, help="Override run_id (default: compute from goal + now)")
    p.add_argument("--diff-range", default=None,
                   help="Run-owned base..candidate range; validate and pin both commits. "
                        "Omitting it on an upsert preserves the recorded range.")
    p.add_argument(
        "--security-findings-json",
        default=None,
        help=(
            "Path to a JSON file containing a list of security-reviewer findings (or '-' for stdin). "
            "Each element must be an object with at minimum 'mapped_risks' (list of strings) and "
            "'severity' (CRITICAL|HIGH|MEDIUM|LOW). Other fields (id, title, evidence, snippet, "
            "recommendation) pass through. When omitted, no 'security_findings' key is written."
        ),
    )
    p.add_argument(
        "--judge-decisions-json",
        default=None,
        help=(
            "Path to a JSON file containing a list of advisory judge_decisions (or '-' for stdin). "
            "Each element must have 'judge_id' (str) and 'verdict' (approve|rethink|new_approach). "
            "Optional fields: checkpoint_id, confidence, spec_alignment, variances, meta_guidance, "
            "policy_refs, implementer_response, outcome. Judges are advisory — verdicts never block "
            "execution. Used by self-improvement-architect for prompt/rubric tuning."
        ),
    )
    p.add_argument(
        "--budget-summary-json",
        default=None,
        help=(
            "Path to a JSON file containing the autonomous-mode budget summary (or '-' for stdin). "
            "Shape: {mode: default|long|custom, budget_seconds: int, used_seconds: int, "
            "items_closed: int, items_deferred: int, commits: int, pushes: int}. Mirrors the "
            "--judge-decisions-json pattern. Omit for non-autonomous runs (default-mode 5-phase "
            "loop). Captured per plan §14.4 + §14.5 for telemetry / Phase 6 Learn pattern mining."
        ),
    )
    p.add_argument(
        "--models-json",
        default=None,
        help=(
            "Path to a JSON object describing the model(s) used this run (or '-' for stdin). "
            "Free-form pass-through, e.g. {\"orchestrator\": \"opus\", \"implementer\": \"sonnet\"}. "
            "Optional + additive; omit for runs that don't record model info."
        ),
    )
    p.add_argument(
        "--harness-json",
        default=None,
        help=(
            "Path to a JSON object describing the harness config alongside the model (or '-' for "
            "stdin). Free-form pass-through, e.g. {\"tool_set\": [...], \"context_budget\": 200000, "
            "\"scaffold\": \"build-loop-mode-A\"}. Report at the model+harness level, not the model "
            "alone: undisclosed harness config confounds model comparisons (arXiv:2605.23950). "
            "Optional + additive."
        ),
    )
    return p.parse_args(argv)


def _split_csv(s: str) -> list[str]:
    return [x.strip() for x in s.split(",") if x.strip()]


# CLI flag -> the runs[] field it fills. A flag left unsupplied yields an empty
# default, which on a CORRECTION is indistinguishable from a deliberate wipe
# unless the omission is recorded. Field names come from iohelpers so the two
# halves of the contract cannot drift.
# Keyed by name, not positionally zipped: a zip silently mis-maps every flag if
# OMISSION_SENSITIVE_FIELDS is ever reordered, and silently truncates if a sixth
# field is added without a sixth flag — so the new field would never receive the
# omission exemption. The assertion makes either drift fail loudly at import.
_FLAG_TO_FIELD = {
    "phases_json": "phases",
    "files_touched": "filesTouched",
    "diagnostic_commands": "diagnosticCommands",
    "manual_interventions_json": "manualInterventions",
    "active_experimental_artifacts": "active_experimental_artifacts",
}
if set(_FLAG_TO_FIELD.values()) != set(OMISSION_SENSITIVE_FIELDS):
    # raise, not assert: `python3 -O` strips asserts, and a drift guard that
    # disappears under optimization guards nothing.
    raise RuntimeError(
        "flag->field map drifted from iohelpers.OMISSION_SENSITIVE_FIELDS: "
        f"{sorted(set(_FLAG_TO_FIELD.values()) ^ set(OMISSION_SENSITIVE_FIELDS))}"
    )


def _defaulted_fields(args: argparse.Namespace, git_contributed: bool = False) -> set[str]:
    """Entry fields filled from an empty default rather than a supplied value.

    `git_contributed` is whether --files-touched-from-git actually produced
    files. The flag being SET is not enough: that route fails open to an empty
    list when preBuildSha is absent or unresolvable (a squash or rebase does
    this), and treating the empty result as a supplied file set is what wiped
    the recorded set and the auditor verdict scoped to it.
    """
    defaulted = {
        field
        for attr, field in _FLAG_TO_FIELD.items()
        if getattr(args, attr, None) is None
    }
    if git_contributed:
        defaulted.discard("filesTouched")
    return defaulted


def files_touched_from_git(workdir: Path, pre_sha: str, head: str = "HEAD") -> list[str]:
    try:
        out = subprocess.check_output(
            ["git", "-C", str(workdir), "diff", "--name-only", f"{pre_sha}..{head}"],
            stderr=subprocess.DEVNULL,
            text=True,
        )
    except (subprocess.CalledProcessError, FileNotFoundError):
        return []
    return [line.strip() for line in out.splitlines() if line.strip()]


def _head_commit(workdir: Path) -> str | None:
    """Return the exact candidate SHA represented by this Review-G record."""
    try:
        out = subprocess.check_output(
            ["git", "-C", str(workdir), "rev-parse", "HEAD"],
            stderr=subprocess.DEVNULL,
            text=True,
        ).strip()
    except (subprocess.CalledProcessError, FileNotFoundError):
        return None
    return out or None


def _run_diff_range(workdir: Path, state_path: Path, run_id: str, supplied: str | None) -> str | None:
    """Use this run's explicit/persisted range, never another run's HEAD."""
    value = supplied
    if value is None:
        state = read_json(state_path)
        runs = state.get("runs", []) if isinstance(state, dict) else []
        for row in reversed(runs if isinstance(runs, list) else []):
            if isinstance(row, dict) and row.get("run_id") == run_id and row.get("diff_range"):
                value = row["diff_range"]
                break
    if value is None:
        return None
    if not isinstance(value, str) or value.count("..") != 1 or "..." in value:
        raise ValueError("--diff-range must be base..candidate")
    endpoints = value.split("..")
    pinned = []
    for ref in endpoints:
        if not ref.strip():
            raise ValueError("--diff-range requires both commit endpoints")
        try:
            pinned.append(subprocess.check_output(
                ["git", "-C", str(workdir), "rev-parse", "--verify", "--end-of-options",
                 f"{ref.strip()}^{{commit}}"], stderr=subprocess.DEVNULL, text=True,
            ).strip())
        except (subprocess.CalledProcessError, FileNotFoundError) as exc:
            raise ValueError(f"--diff-range endpoint is not a commit: {ref}") from exc
    return "..".join(pinned)


def _load_optional_payloads(args: argparse.Namespace) -> dict:
    """Parse phases, manual_interventions, and optional JSON sources into a dict.

    Returns a dict of parsed payloads (phases, manual_interventions, and the optional
    security/judge/budget/models/harness objects). A dict keeps the growing set of
    optional payloads from turning the signature into an ever-widening tuple.
    """
    phases = json.loads(args.phases_json) if args.phases_json is not None else {}
    if not isinstance(phases, dict):
        raise ValueError("--phases-json must decode to an object")
    manual_interventions = (
        json.loads(args.manual_interventions_json)
        if args.manual_interventions_json is not None
        else []
    )
    if not isinstance(manual_interventions, list):
        raise ValueError("--manual-interventions-json must decode to a list")
    harness = load_config_object(args.harness_json, "--harness-json") if args.harness_json else None
    if harness is not None and "workflow_evaluation" in harness:
        from workflow_evidence import validate_observation
        validate_observation(harness["workflow_evaluation"])
        if harness["workflow_evaluation"]["accepted"] and args.outcome != "pass":
            raise ValueError("accepted workflow observation requires pass run outcome")
    return {
        "phases": phases,
        "manual_interventions": manual_interventions,
        "security_findings": load_security_findings(args.security_findings_json) if args.security_findings_json else None,
        "judge_decisions": load_judge_decisions(args.judge_decisions_json) if args.judge_decisions_json else None,
        "budget_summary": load_budget_summary(args.budget_summary_json) if args.budget_summary_json else None,
        "models": load_config_object(args.models_json, "--models-json") if args.models_json else None,
        "harness": harness,
    }


def _resolve_files_touched(
    args: argparse.Namespace, state_path: Path, workdir: Path
) -> tuple[list[str], bool]:
    """Combine --files-touched CSV with optional git-diff expansion.

    Returns (files, git_contributed). The second element distinguishes "git
    produced a file set" from "git produced nothing" — a distinction the flag
    alone cannot make, and the one that decides whether an empty result is a
    supplied value or an absent one.
    """
    files_touched = _split_csv(args.files_touched or "")
    if args.files_touched_json:
        args.files_touched = args.files_touched or ""  # supplied, not left to default
        listed = json.loads(Path(args.files_touched_json).read_text(encoding="utf-8"))
        if not isinstance(listed, list) or not all(isinstance(f, str) and f for f in listed):
            raise ValueError("--files-touched-json must decode to a list of file names")
        files_touched = list(dict.fromkeys(files_touched + listed))
    if not args.files_touched_from_git:
        return files_touched, False
    head = "HEAD"
    if getattr(args, "diff_range", None):
        pre_sha, head = args.diff_range.split("..")
    else:
        state_existing = read_json(state_path) if state_path.exists() else {}
        pre_sha = state_existing.get("preBuildSha") if isinstance(state_existing, dict) else None
    if not pre_sha:
        log("warn: --files-touched-from-git set but state.json has no preBuildSha; skipping git diff")
        return files_touched, False
    from_git = files_touched_from_git(workdir, pre_sha, head)
    if not from_git:
        log(f"warn: --files-touched-from-git produced no files from {pre_sha}..{head}; "
            "treating the file set as not supplied rather than as empty")
        return files_touched, False
    files_touched.extend(f for f in from_git if f not in files_touched)
    return files_touched, True


def _build_entry(
    args: argparse.Namespace,
    run_id: str,
    date: str,
    files_touched: list[str],
    active: list[str],
    diagnostic_commands: list[str],
    payloads: dict,
) -> dict:
    """Assemble the run entry dict from validated inputs."""
    entry: dict = {
        "run_id": run_id,
        "date": date,
        "goal": args.goal,
        "outcome": args.outcome,
        "host": getattr(args, "host", "claude_code") or "claude_code",
        "phases": payloads["phases"],
        "diagnosticCommands": diagnostic_commands,
        "filesTouched": files_touched,
        "manualInterventions": payloads["manual_interventions"],
        "active_experimental_artifacts": active,
    }
    if getattr(args, "scope", "none") != "none":
        entry["review_scope"] = args.scope
    diff_range = getattr(args, "diff_range", None)
    if diff_range:
        entry["diff_range"] = diff_range
    commit = diff_range.split("..")[1] if diff_range else _head_commit(Path(args.workdir).resolve())
    if commit:
        entry["commit"] = commit
    # Optional additive blocks — written only when supplied (never break older readers).
    for key in ("security_findings", "judge_decisions", "budget_summary", "models", "harness"):
        if payloads.get(key) is not None:
            entry[key] = payloads[key]
    return entry


def _add_review_evidence(entry: dict, state: dict, prior: dict) -> None:
    """Copy this run's stakes onto its row, and say so when its auditor ran.

    judgment_gate reads both from the row. A trigger that fired earlier in the
    run stays set: a run's risk never goes down while it is being recorded.
    """
    from judgment_gate import run_stakes

    entry.update(run_stakes(state, entry["run_id"]))
    before = prior.get("triggers")
    if isinstance(entry.get("triggers"), dict) and isinstance(before, dict):
        entry["triggers"] = {
            **before, **entry["triggers"], **{k: v for k, v in before.items() if v is True}}
    governing = governing_auditor_verdict(entry["run_id"], entry.get("judge_decisions"))
    if governing is not None and not is_self_review(governing):
        entry["auditor_status"] = "ran:recorded-verdict"


def _ledger_rows_for_run(run_id: str) -> int:
    """Count cost-ledger rows attributed to this run_id. Fail-open (0 on error).

    Recurrence detector for the cost-attribution activation path: a build that
    dispatched subagents but shows 0 rows means the Stop cost_ledger_hook stopped
    firing (the original 2026-06 dead-pipeline class). Advisory only."""
    if not run_id:
        return 0
    ledger = Path.home() / ".bookmark" / "cost-ledger.jsonl"
    count = 0
    try:
        if not ledger.exists():
            return 0
        with ledger.open("r", encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if not line:
                    continue
                try:
                    row = json.loads(line)
                except Exception:
                    continue
                if row.get("run_id") == run_id:
                    count += 1
    except Exception:
        return count
    return count


def _enforce_owed_verification(workdir: Path, entry: dict) -> dict | None:
    """Deferred import so a missing/broken module cannot block a run entry."""
    try:
        import owed_verification  # noqa: WPS433

        return owed_verification.enforce_for_run_record(
            workdir, entry, written_by="write_run_entry")
    except Exception:  # noqa: BLE001 — the run entry is the priority
        return None


def main(argv: list[str] | None = None) -> int:
    try:
        args = parse_args(argv)
    except SystemExit as e:
        return 1 if e.code else 0

    workdir = Path(args.workdir).resolve()
    state_path = workdir / ".build-loop" / "state.json"
    experiments_dir = workdir / ".build-loop" / "experiments"

    run_id = args.run_id or compute_run_id(args.goal)
    try:
        from rally_point.build_loop_id import is_safe_run_id
        if args.scope == "build" and not is_safe_run_id(run_id):
            raise ValueError("build run_id must be 1-128 letters, digits, dots, underscores, colons or hyphens, starting with a letter or digit")
        args.diff_range = _run_diff_range(workdir, state_path, run_id, args.diff_range)
        payloads = _load_optional_payloads(args)
        files_touched, git_contributed = _resolve_files_touched(args, state_path, workdir)
    except (OSError, ValueError) as e:  # a JSON decode error is a ValueError
        log(f"validation error: {e}")
        return 1

    active = _split_csv(args.active_experimental_artifacts or "")
    diagnostic_commands = [
        c for c in (args.diagnostic_commands or "").splitlines() if c.strip()
    ]
    # A correcting write that restates only --goal must not wipe the run's file
    # set, phase map, or the auditor verdict scoped to them. argparse cannot
    # distinguish "not supplied" from "empty" once a default has been applied,
    # so the omission is recorded here, at the only place that still knows.
    defaulted = _defaulted_fields(args, git_contributed)
    date = iso_utc()

    entry = _build_entry(
        args, run_id, date, files_touched, active, diagnostic_commands, payloads,
    )

    normalize_entry_values(entry)
    try:
        validate_entry(entry)
    except ValueError as e:
        log(f"validation error: {e}")
        return 1

    # Review-completeness gate (scope=build): a pass that touched code must carry a
    # real independent-auditor verdict. Fails the run entry (exit 3) so the
    # orchestrator re-dispatches the auditor before Report rather than recording an
    # inline-only/empty auditor record on shipped code.
    try:
        state = read_json(state_path)
    except CorruptStateError:
        state = None  # append_run_entry below refuses and reports it
    state = state if isinstance(state, dict) else {}
    runs = state.get("runs") if isinstance(state.get("runs"), list) else []
    prior, _ = merged_row(runs, {"run_id": run_id})
    _add_review_evidence(entry, state, prior)
    gate_error = (
        auditor_rejection_error(entry, prior, workdir, args.scope)
        or review_completeness_error(entry, args.scope, workdir)
    )
    if gate_error is not None:
        log(f"review-completeness gate: {gate_error}")
        return 3

    # Cost-attribution recurrence detector (scope=build): record how many ledger
    # rows carry this run_id so a silent regression (0 rows despite dispatches)
    # surfaces on the runs[] entry. Advisory — never blocks the run.
    if args.scope == "build":
        n = _ledger_rows_for_run(run_id)
        entry["ledger_rows_for_run"] = n
        if n == 0:
            log(f"warn: cost-ledger has 0 rows for run_id={run_id}; per-dispatch "
                f"attribution may be dead (check the Stop cost_ledger_hook)")

    try:
        # Report what actually happened. "appended" on an upsert is precisely the
        # class of false claim this writer exists to stop.
        action = append_run_entry(state_path, entry, defaulted)
        log(f"{action} run entry in {state_path} (run_id={run_id})")
        # GAP-1, same contract as scripts/append_run.py: past the exit-3 gate,
        # a record that still carries no auditor verdict leaves a manifest
        # naming what is owed. The gate above only fires on scope=build + pass
        # + filesTouched, so everything outside that intersection reached here
        # owing nothing on disk. Fail-open; the record is already written.
        _enforce_owed_verification(workdir, entry)
        if active:
            append_experiment_rows(experiments_dir, run_id, active, args.outcome, date)
    except CorruptStateError as e:
        log(f"validation error: {e}")
        return 1
    except TimeoutError as e:
        log(f"filesystem error: {e}")
        return 2
    except OSError as e:
        log(f"filesystem error: {e}")
        return 2

    if args.scope == "build" and args.outcome in {"pass", "fail"}:
        # The state lock is released; capture is advisory and coalesces peers.
        from retrospective.cadence import automatic
        retro = automatic(workdir, trigger="build")
        if retro["status"] == "degraded":
            log(f"warn: automatic retrospective: {retro.get('reason')}")
    print(run_id)
    return 0


if __name__ == "__main__":
    sys.exit(main())
