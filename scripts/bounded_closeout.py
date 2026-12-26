#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2025-2026 Tyrone Ross, Jr <46267523+tyroneross@users.noreply.github.com>
# SPDX-License-Identifier: Apache-2.0
"""Single-command deterministic closeout for Direct and Fixed-Chain Build Loop runs.

Why this exists:
`workflow-selection.md` introduced lighter execution structures (`direct` and
`fixed-chain`) so bounded tasks avoid six-phase ceremony, but closeout still
required agents to manually assemble `--harness-json` temp files, invoke
`write_run_entry`, reconcile `owed_verification`, and check `run_close_lint`.
In Benchmark Lab's Nov 15 pilots, that multi-step closeout contributed to 300s
timeouts and unrecorded runs.

When `bin/native/bl` is fresh (`bl.sources == sources.current`), clean bounded
runs execute in native Rust (`bl closeout`) in ~60ms; owed-debt reconciliation
and fallback runs use the canonical Python owners (`review_trigger`,
`write_run_entry`, `owed_verification`, `run_close_lint`) with zero schema drift.
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path, PurePosixPath
import shutil
import subprocess
import sys
import tempfile
import time
from typing import Any

_HERE = Path(__file__).resolve().parent
if str(_HERE) not in sys.path:
    sys.path.insert(0, str(_HERE))

from atomic_io import LockedFile  # type: ignore  # noqa: E402
import judgment_gate  # type: ignore  # noqa: E402
import owed_verification  # type: ignore  # noqa: E402
import review_trigger  # type: ignore  # noqa: E402
import run_close_lint  # type: ignore  # noqa: E402
from write_run_entry.idtime import compute_run_id, iso_utc  # type: ignore  # noqa: E402


def _atomic_fsync_write_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    data = (json.dumps(payload, indent=2, sort_keys=True) + "\n").encode("utf-8")
    tmp = path.parent / f".{path.name}.tmp.{os.getpid()}.{time.time_ns()}"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp, path)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise


def _normalize_auditor_verdict(raw: str | None) -> str | None:
    if raw is None:
        return None
    val = raw.strip().lower()
    if val in {"", "not-run", "none", "pending"}:
        return None
    if val in {"yay", "approve", "pass"}:
        return "yay"
    if val in {"nay", "fail"}:
        return "nay"
    if val in {"suggest_correction", "suggest"}:
        return "suggest_correction"
    if val in {"look_again", "look-again", "rethink"}:
        return "look_again"
    raise ValueError(f"unsupported auditor verdict: {raw}")


def _pin_range_if_possible(workdir: Path, rng: str) -> str:
    if ".." not in rng:
        return rng
    left, right = rng.split("..", 1)
    p1 = subprocess.run(
        ["git", "-C", str(workdir), "rev-parse", "--verify", left.strip()],
        capture_output=True,
        text=True,
        check=False,
    )
    p2 = subprocess.run(
        ["git", "-C", str(workdir), "rev-parse", "--verify", right.strip()],
        capture_output=True,
        text=True,
        check=False,
    )
    if p1.returncode == 0 and p2.returncode == 0:
        return f"{p1.stdout.strip()}..{p2.stdout.strip()}"
    return rng


def _git_changed_files(workdir: Path, diff_range: str | None) -> tuple[str | None, list[str]]:
    """The range to record and the files this work changed.

    An explicit range lists its own files. Without one: the last commit's files (the
    first commit has no range), then every uncommitted change, leaving out the run
    records in .build-loop and other repositories inside this one.
    """
    def git(*args: str) -> str | None:
        out = subprocess.run(["git", "-C", str(workdir), "-c", "diff.autoRefreshIndex=false", *args],
                             stdin=subprocess.DEVNULL, capture_output=True, text=True, errors="surrogateescape", check=False)
        return out.stdout if out.returncode == 0 else None

    def changed(scope: str, renames: str = "-M") -> str | None:
        """Changed names. --name-only would add touched files whose content is the same."""
        out = git("diff", "--numstat", "-z", "--no-relative", "--ignore-submodules=none", renames, scope)
        if out is None:
            return None
        names, fields = [], iter(out.split("\0"))
        for field in filter(None, fields):
            path = field.split("\t", 2)[2]
            names.append(path or (next(fields), next(fields))[1])  # a rename's new name
        return "\0".join(names)

    if diff_range:
        resolved_range = _pin_range_if_possible(workdir, diff_range)
        committed = changed(resolved_range)
        if committed is not None:
            return resolved_range, [name for name in committed.split("\0") if name]
    base, head = (git("rev-parse", "--verify", "-q", rev) for rev in ("HEAD~1", "HEAD"))
    resolved_range = f"{base.strip()}..{head.strip()}" if base and head and not diff_range else None
    listed = []
    if resolved_range:
        listed.append(changed(resolved_range))
    elif head and not base and not _is_shallow(workdir):
        listed.append(git("ls-tree", "-r", "-z", "--name-only", "--full-tree", "HEAD"))
    listed.append(changed("HEAD", "--no-renames") if head
                  else git("ls-files", "-z", "--full-name", "--", ":/"))
    listed.append(git("ls-files", "--others", "--exclude-standard", "-z", "--full-name", "--", ":/"))
    names = dict.fromkeys(name for out in listed for name in (out or "").split("\0"))
    return resolved_range, [name for name in names if name and not name.endswith("/")
                            and ".build-loop" not in Path(name).parts]


def _is_shallow(workdir: Path) -> bool:
    out = subprocess.run(["git", "-C", str(workdir), "rev-parse", "--is-shallow-repository"],
                         capture_output=True, text=True, check=False)
    return out.stdout.strip() == "true"


def _size_context(workdir: Path, diff_range: str | None, resolved_range: str | None,
                  files: list[str]) -> dict[str, int | None]:
    """`{"lines_changed": n}` for the review profile.

    n is None unless git measured a change for every name the caller gave (a
    mistyped file, another repository, a submodule, a wrong range): the profile
    treats unknown size as high risk. Empty when there is nothing to measure or no
    git. An explicit range is measured whole; without one, only the listed files
    count, so an unrelated last commit does not. Uncommitted edits to the listed
    files count either way. Git has no line count for binary files; they add 0.
    """
    if not files and not diff_range:
        return {}
    unknown: dict[str, int | None] = {"lines_changed": None}
    env = dict(os.environ)

    def git(*args: str, cwd: Path = workdir) -> str | None:
        out = subprocess.run(["git", "-C", str(cwd), "-c", "core.splitIndex=false",
                              "--literal-pathspecs", *args], env=env,
                             stdin=subprocess.DEVNULL, capture_output=True, text=True, errors="surrogateescape", check=False)
        return out.stdout if out.returncode == 0 else None

    top = git("rev-parse", "--show-toplevel")
    if top is None:
        return {}
    root = Path(top.rstrip("\n"))
    # A caller below the root may name files from either place.
    prefix = os.path.relpath(workdir.resolve(), root.resolve())
    names = []
    for name in files:
        if os.path.isabs(name):
            paths = {os.path.relpath(os.path.realpath(name), root.resolve())}
        else:
            paths = {os.path.normpath(name), os.path.normpath(os.path.join(prefix, name))}
        names.append({p for p in paths if p.split(os.sep)[0] != os.pardir})
    wanted = set().union(*names)

    def within(path: str) -> set[str]:
        """The path and every folder above it, the root being "."."""
        return {path, *map(str, PurePosixPath(path).parents)}

    # Named files count even when ignored; a named directory leaves ignored files out.
    others = git("ls-files", "--others", "--exclude-standard", "-z", cwd=root)
    index = git("rev-parse", "--path-format=absolute", "--git-path", "index")
    objects = git("rev-parse", "--path-format=absolute", "--git-path", "objects")
    empty = (git("hash-object", "-t", "tree", "--stdin") or "").strip()
    if None in (others, index, objects):
        return unknown
    new = {p for p in wanted if (root / p).is_symlink() or (root / p).is_file()}
    for path in filter(None, others.split("\0")):
        if wanted & within(path.rstrip("/")):
            if path.endswith("/"):  # another repository inside this one
                return unknown
            new.add(path)

    def sizes(*scope: str) -> list[tuple[set[str], int | None]] | None:
        """Each change's paths and lines: a rename has two paths and counts only its
        edits, a submodule has None because git does not count its lines."""
        out = git("diff", "--raw", "--numstat", "-z", "-M", "--ignore-submodules=none", *scope, cwd=root)
        if out is None:
            return None
        found, submodules, fields = [], set(), iter(out.split("\0"))
        for field in fields:
            if field.startswith(":"):
                paths = {next(fields) for _ in range(2 if field.split()[-1][0] in "RC" else 1)}
                if "160000" in field[1:].split()[:2]:
                    submodules |= paths
            elif field:
                added, removed, path = field.split("\t", 2)
                paths = {path} if path else {next(fields), next(fields)}
                lines = sum(int(n) for n in (added, removed) if n.isdigit())
                found.append((paths, None if paths & submodules else lines))
        return found

    # Measure through copies, so neither the index nor the objects here are written.
    with tempfile.TemporaryDirectory(prefix="bl-size-") as tmp:
        copy, listing, store = Path(tmp, "index"), Path(tmp, "new"), Path(tmp, "objects")
        store.mkdir()
        try:
            if Path(index.rstrip("\n")).is_file():
                # Keeping its time makes git recheck files written just before it.
                shutil.copy2(index.rstrip("\n"), copy)
            listing.write_bytes(b"\0".join(map(os.fsencode, sorted(new))))
        except OSError:
            return unknown
        env.update(GIT_INDEX_FILE=str(copy), GIT_OBJECT_DIRECTORY=str(store),
                   GIT_ALTERNATE_OBJECT_DIRECTORIES=os.pathsep.join(filter(None, (
                       json.dumps(objects.rstrip("\n"), ensure_ascii=False), env.get("GIT_ALTERNATE_OBJECT_DIRECTORIES")))))
        if new and git("add", "-N", "-f", f"--pathspec-from-file={listing}",
                       "--pathspec-file-nul", cwd=root) is None:
            return unknown
        has_head = git("rev-parse", "--verify", "-q", "HEAD") is not None
        # Strict, because git cannot see a new file nobody named and may pair the wrong two.
        uncommitted = sizes("-M90%", "HEAD" if has_head else empty)
        committed: list[tuple[set[str], int | None]] | None = []
        if diff_range or resolved_range:
            committed = sizes(resolved_range or diff_range)
        elif has_head and not _is_shallow(workdir):
            committed = sizes(empty, "HEAD")  # the first commit has no parent
    if uncommitted is None or committed is None:
        return unknown

    # A file moved since the commit is the same file, under either name.
    moves = [paths for paths, _ in committed + uncommitted if len(paths) == 2]
    while moved := {p for paths in moves if any(wanted & within(p) for p in paths)
                    for p in paths} - wanted:
        wanted |= moved
    counted = [c for c in uncommitted if any(wanted & within(p) for p in c[0])]
    counted += [c for c in committed if diff_range or any(wanted & within(p) for p in c[0])]
    lines = [n for _, n in counted]
    reached = set().union(*(within(p) for paths, _ in counted for p in paths))
    if not counted or None in lines or not all(paths & reached for paths in names):
        return unknown
    return {"lines_changed": sum(lines)}


def _append_auditor_verdict(
    workdir: Path,
    *,
    run_id: str,
    diff_range: str | None,
    verdict: str,
) -> dict[str, Any]:
    bl_dir = workdir / ".build-loop"
    bl_dir.mkdir(parents=True, exist_ok=True)
    jd_path = bl_dir / "judge-decisions.json"
    entry: dict[str, Any] = {
        "judge_id": "independent-auditor",
        "verdict": verdict,
        "run_id": run_id,
        "recorded_at": iso_utc(),
    }
    if diff_range:
        entry["diff_range"] = diff_range
    with LockedFile(jd_path):
        existing: list[Any] = []
        wrapper: dict[str, Any] | None = None
        if jd_path.is_file():
            loaded = json.loads(jd_path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                wrapper, loaded = loaded, loaded.get("decisions")
            if not isinstance(loaded, list):
                raise ValueError(f"{jd_path} has no list of decisions; not overwriting it")
            existing = loaded
        existing.append(entry)
        _atomic_fsync_write_json(
            jd_path, existing if wrapper is None else {**wrapper, "decisions": existing})
    return entry


def _write_learn_receipt_and_stamp_row(
    workdir: Path,
    *,
    run_id: str,
    structure: str,
    reflection: str,
    exact_files: list[str],
) -> tuple[str, dict[str, Any]]:
    learn_rel = f".build-loop/learn/{run_id}.json"
    learn_line = (
        f"Learn: in-run reflection recorded ({structure}); "
        "cross-run mining deferred to offline curator"
    )
    receipt_payload = {
        "schema": "build-loop.learn-receipt.v1",
        "run_id": run_id,
        "status": "complete",
        "mode": "in_run_reflection",
        "curator_deferred": True,
        "structure": structure,
        "reflection": reflection,
        "learn_line": learn_line,
        "work_orders": [],
        "recorded_at": iso_utc(),
    }
    _atomic_fsync_write_json(workdir / learn_rel, receipt_payload)

    learn_meta = {
        "status": "complete",
        "mode": "in_run_reflection",
        "receipt": learn_rel,
        "learn_line": learn_line,
    }
    state_path = workdir / ".build-loop" / "state.json"
    with LockedFile(state_path):
        if state_path.is_file():
            state = json.loads(state_path.read_text(encoding="utf-8"))
            if isinstance(state, dict) and isinstance(state.get("runs"), list):
                for row in reversed(state["runs"]):
                    if isinstance(row, dict) and row.get("run_id") == run_id:
                        row["learn"] = learn_meta
                        row["filesTouched"] = list(exact_files)
                        if isinstance(row.get("phases"), dict):
                            row["phases"]["learn"] = "complete"
                        break
                _atomic_fsync_write_json(state_path, state)
    return learn_rel, learn_meta


_SAFE_RUN_ID_CHARS = frozenset("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789._:-")


def _is_safe_run_id(run_id: str) -> bool:
    if not (1 <= len(run_id) <= 128) or run_id.startswith("hook_"):
        return False
    if not run_id[0].isalnum():
        return False
    return all(ch in _SAFE_RUN_ID_CHARS for ch in run_id)


def run_bounded_closeout(
    *,
    workdir: Path,
    structure: str,
    goal: str,
    reason: str,
    host: str = "claude_code",
    run_id: str | None = None,
    diff_range: str | None = None,
    files_touched: list[str] | None = None,
    check_commands: list[str] | None = None,
    auditor_verdict: str | None = None,
    cross_vendor_waiver_reason: str | None = None,
    reflection_note: str | None = None,
    execute_checks: bool = False,
) -> dict[str, Any]:
    t0 = time.perf_counter()
    workdir = workdir.resolve()
    effective_run_id = compute_run_id(goal) if run_id is None else run_id
    if not _is_safe_run_id(effective_run_id):
        raise ValueError("invalid run_id: expected 1..=128 [A-Za-z0-9._:-], leading alphanumeric, not hook_*")
    diff_range = (diff_range or "").strip() or None
    resolved_range, git_files = _git_changed_files(workdir, diff_range)
    files = list(dict.fromkeys(files_touched)) if files_touched is not None else git_files
    size = _size_context(workdir, diff_range, resolved_range, files)
    if files_touched is None and not resolved_range and _is_shallow(workdir):
        size = {"lines_changed": None}  # the last commit's changes are not in this clone
    # Records are UTF-8; a name that is not is stored with its odd bytes escaped.
    files = [os.fsencode(f).decode("utf-8", "backslashreplace") for f in files]
    checks = [c for c in (check_commands or []) if c.strip()]

    check_results: list[dict[str, Any]] = []
    checks_failed = False
    if execute_checks:
        for cmd in checks:
            proc = subprocess.run(
                cmd,
                shell=True,
                cwd=str(workdir),
                capture_output=True,
                text=True,
                check=False,
            )
            passed = proc.returncode == 0
            if not passed:
                checks_failed = True
            check_results.append({"command": cmd, "returncode": proc.returncode, "passed": passed})

    try:
        state = json.loads((workdir / ".build-loop" / "state.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        state = {}
    state = state if isinstance(state, dict) else {}
    stakes = judgment_gate.run_stakes(state, effective_run_id)
    profile = review_trigger.build_profile({**stakes, "structure": structure, **size}, files)
    runs = state.get("runs")
    stored = [r for r in (runs if isinstance(runs, list) else [])
              if isinstance(r, dict) and r.get("run_id") == effective_run_id]
    needs_auditor = (
        structure == "fixed-chain"
        or bool(profile["independent_review_required"])
        or any(judgment_gate.stakes_reasons(row) for row in (stakes, *stored))
    )

    canonical_verdict = _normalize_auditor_verdict(auditor_verdict)
    judge_entries: list[dict[str, Any]] = []
    auditor_satisfied = not needs_auditor
    if canonical_verdict is not None:
        entry = _append_auditor_verdict(
            workdir,
            run_id=effective_run_id,
            diff_range=resolved_range,
            verdict=canonical_verdict,
        )
        judge_entries.append(entry)
        auditor_satisfied = canonical_verdict == "yay"

    waiver = (cross_vendor_waiver_reason or "").strip() or None
    if checks_failed or canonical_verdict in {"nay", "look_again"}:
        outcome = "fail"
    elif canonical_verdict == "suggest_correction" or (needs_auditor and not auditor_satisfied):
        outcome = "partial"
    elif profile["cross_vendor_required"] and not waiver:
        outcome = "partial"
    else:
        outcome = "pass"

    if profile["cross_vendor_required"] and waiver:
        owed_verification._record_cleared(
            workdir,
            effective_run_id,
            [owed_verification.CROSS_VENDOR_VERIFIER],
            waiver,
            diff_range=resolved_range or "",
        )

    scope = "build" if (structure == "fixed-chain" and outcome == "pass" and files) else "none"
    checks_executed = bool(execute_checks and checks)
    checks_passed = bool(checks_executed and not checks_failed)
    phases = {
        "execute": "fail" if checks_failed else "pass",
        "review": "pass" if outcome == "pass" else ("fail" if outcome == "fail" else "partial"),
        "learn": "complete",
    }
    harness_obj: dict[str, Any] = {
        "structure": structure,
        "reason": reason,
        "review_profile": profile["execution_profile"],
        "review_reasons": profile["reasons"],
        "cross_vendor_required": profile["cross_vendor_required"],
        "checks_executed": checks_executed,
        "checks_passed": checks_passed,
    }
    harness_obj.update(size)
    if check_results:
        harness_obj["executed_checks"] = check_results

    with tempfile.TemporaryDirectory(prefix="bl-closeout-") as tmp:
        tmp_path = Path(tmp)
        harness_file = tmp_path / "harness.json"
        harness_file.write_text(json.dumps(harness_obj), encoding="utf-8")

        argv = [
            sys.executable,
            str(_HERE / "write_run_entry" / "__main__.py"),
            "--workdir",
            str(workdir),
            "--run-id",
            effective_run_id,
            "--goal",
            goal,
            "--outcome",
            outcome,
            "--host",
            host,
            "--scope",
            scope,
            "--phases-json",
            json.dumps(phases),
            "--harness-json",
            str(harness_file),
        ]
        if files:
            files_file = tmp_path / "files.json"
            files_file.write_text(json.dumps(files), encoding="utf-8")
            argv.extend(["--files-touched-json", str(files_file)])
        if resolved_range:
            argv.extend(["--diff-range", resolved_range])
        if checks:
            argv.extend(["--diagnostic-commands", "\n".join(checks)])
        if judge_entries:
            jd_tmp = tmp_path / "judges.json"
            w_verdict = (
                "approve"
                if canonical_verdict == "yay"
                else ("rethink" if canonical_verdict in {"nay", "look_again", "suggest_correction"} else "approve")
            )
            jd_for_writer = [{**e, "verdict": w_verdict} for e in judge_entries]
            jd_tmp.write_text(json.dumps(jd_for_writer), encoding="utf-8")
            argv.extend(["--judge-decisions-json", str(jd_tmp)])

        writer = subprocess.run(argv, capture_output=True, text=True, check=False)
        if writer.returncode != 0:
            raise RuntimeError(
                f"write_run_entry failed (rc={writer.returncode}): {writer.stderr.strip()}"
            )

    learn_rel, _ = _write_learn_receipt_and_stamp_row(
        workdir,
        run_id=effective_run_id,
        structure=structure,
        reflection=reflection_note or reason,
        exact_files=files,
    )

    if profile["cross_vendor_required"] and waiver:
        owed_verification.clear_verifiers(
            workdir,
            verifiers=[owed_verification.CROSS_VENDOR_VERIFIER],
            run_id=effective_run_id,
            reason=waiver,
        )

    lint = run_close_lint.check(
        workdir,
        run_id=effective_run_id,
        require_orchestrator=True,
        require_learn=True,
    )
    elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 2)
    return {
        "run_id": effective_run_id,
        "outcome": outcome,
        "structure": structure,
        "scope": scope,
        "files_touched": files,
        "execution_profile": profile["execution_profile"],
        "cross_vendor_required": profile["cross_vendor_required"],
        "learn_status": "complete",
        "learn_receipt": learn_rel,
        "lint_status": lint.get("status"),
        "elapsed_ms": elapsed_ms,
    }


def _native_bl_is_fresh(native_dir: Path) -> bool:
    try:
        built = (native_dir / "bl.sources").read_text(encoding="utf-8").splitlines()[0].strip()
        current = (native_dir / "sources.current").read_text(encoding="utf-8").splitlines()[0].strip()
    except (OSError, IndexError, UnicodeDecodeError):
        return False
    return bool(built) and built == current


def _try_native_closeout(argv: list[str]) -> int | None:
    if os.environ.get("BUILD_LOOP_NATIVE_HOOKS") == "off":
        return None
    bl_bin = _HERE.parent / "bin" / "native" / "bl"
    if not (bl_bin.is_file() and os.access(bl_bin, os.X_OK) and _native_bl_is_fresh(bl_bin.parent)):
        return None
    env = {**os.environ, "BL_FROM_BOUNDED_CLOSEOUT": "1"}
    try:
        proc = subprocess.run([str(bl_bin), "closeout", *argv], env=env, check=False)
    except OSError:
        return None
    # 101 is a Rust panic, such as an argument that is not UTF-8.
    return None if proc.returncode in {75, 101, 126, 127} else proc.returncode


def main(argv: list[str] | None = None) -> int:
    effective_argv = list(sys.argv[1:] if argv is None else argv)
    native_rc = _try_native_closeout(effective_argv)
    if native_rc is not None:
        return native_rc
    parser = argparse.ArgumentParser(description="Deterministic one-call closeout for Direct and Fixed-Chain runs.")
    parser.add_argument("--workdir", default=".", help="Project root")
    parser.add_argument("--structure", choices=["direct", "fixed-chain"], required=True)
    parser.add_argument("--goal", required=True, help="Short goal description")
    parser.add_argument("--reason", required=True, help="Why this execution structure was selected")
    parser.add_argument("--host", choices=["claude_code", "codex", "gemini", "other"], default="claude_code")
    parser.add_argument("--run-id", default=None)
    parser.add_argument("--diff-range", default=None, help="Explicit base..head git range")
    parser.add_argument("--file", action="append", dest="files", default=None, help="Explicit touched file; repeatable")
    parser.add_argument("--check-cmd", action="append", default=[], help="Verification command; repeatable")
    parser.add_argument("--execute-checks", action="store_true", help="Run each --check-cmd and gate outcome on exit 0")
    parser.add_argument(
        "--auditor-verdict",
        choices=[
            "yay",
            "approve",
            "pass",
            "nay",
            "fail",
            "suggest_correction",
            "suggest",
            "look_again",
            "look-again",
            "rethink",
            "not-run",
        ],
        default=None,
    )
    parser.add_argument(
        "--cross-vendor-waiver-reason",
        default=None,
        help="Explicit reason when no second-vendor host is reachable for a high-risk diff",
    )
    parser.add_argument("--reflection", default=None, help="Short in-run reflection note for Phase 6 Learn receipt")
    parser.add_argument("--json", action="store_true", help="Emit JSON receipt")
    args = parser.parse_args(argv)

    try:
        receipt = run_bounded_closeout(
            workdir=Path(args.workdir),
            structure=args.structure,
            goal=args.goal,
            reason=args.reason,
            host=args.host,
            run_id=args.run_id,
            diff_range=args.diff_range,
            files_touched=args.files,
            check_commands=args.check_cmd,
            auditor_verdict=args.auditor_verdict,
            cross_vendor_waiver_reason=args.cross_vendor_waiver_reason,
            reflection_note=args.reflection,
            execute_checks=args.execute_checks,
        )
    except Exception as exc:  # noqa: BLE001
        print(json.dumps({"error": str(exc)}), file=sys.stderr)
        return 1

    if args.json:
        print(json.dumps(receipt, indent=2, sort_keys=True))
    else:
        print(
            f"[{receipt['structure']}] {receipt['run_id']} outcome={receipt['outcome']} "
            f"profile={receipt['execution_profile']} learn={receipt['learn_status']} "
            f"lint={receipt['lint_status']} ({receipt['elapsed_ms']}ms)"
        )
    return 0 if receipt["outcome"] != "fail" else 1


if __name__ == "__main__":
    raise SystemExit(main())
