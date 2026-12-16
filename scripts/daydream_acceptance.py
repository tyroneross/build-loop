"""Collect Build Loop task receipts without attributing them to transcript authors."""
import argparse
import hashlib
import json
import re
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

from acceptance_selector import verify_results
from daydream_benchmark import _atomic, _json, export_rows, import_export

COHORT = 'daydream-acceptance/v1'
SOURCE = 'daydream-acceptance'


def digest(data):
    return hashlib.sha256(data).hexdigest()


def task_row(root, run):
    """Use the same acceptance gate as closeout. Never execute a lane."""
    selection = run / 'acceptance-selection.json'
    results = run / 'acceptance-results.json'
    if not re.fullmatch(r'[A-Za-z0-9_.-]{1,160}', run.name):
        raise ValueError('invalid_run')
    for path in (selection, results):
        if path.resolve() != path or not path.is_file() or path.stat().st_size > 4_000_000:
            raise ValueError('missing_or_invalid_pair')
    plan, output = selection.read_bytes(), results.read_bytes()
    selected, executed = json.loads(plan), json.loads(output)
    for name in selected['changed_files']:
        path = root / name
        if not path.is_relative_to(root) or path.resolve() != path or (
                path.exists() and (not path.is_file() or path.stat().st_size > 128*1024*1024)):
            raise ValueError('invalid_locator')
    refs = []
    def bind(path, sha):
        if (not path.resolve().is_relative_to(root) or path.resolve() != path
                or not path.is_file() or path.stat().st_size > 128*1024*1024):
            raise ValueError('invalid_locator')
        refs.append(dict(path=str(path), sha256=sha, line=1))
    bind(selection, digest(plan))
    bind(results, digest(output))
    for key in ('goal', 'manifest'):
        bind(root / selected[key]['path'], selected[key]['sha256'])
    for lane in executed['lanes']:
        path = root / lane['evidence']
        bind(path, lane['evidence_sha256'])
        if not path.is_relative_to(root / '.build-loop/evidence'):
            raise ValueError('invalid_evidence')
    verdict = verify_results(root, selection_path=selection, results_path=results, expected_run_id=run.name)
    if verdict['verdict'] != 'pass':
        raise ValueError('stale' if any('stale' in e for e in verdict['errors']) else 'unverified')
    if plan != selection.read_bytes() or output != results.read_bytes():
        raise ValueError('changed_during_verification')
    task = root.name + '/' + run.name
    metadata = dict(schema=COHORT, observational_only=True, project=root.name, run_id=run.name,
                    goal_sha256=selected['goal']['sha256'], change_sha256=selected['change_sha256'],
                    criteria=selected['criteria'], lanes=[lane['id'] for lane in executed['lanes']],
                    evidence=refs, verdict='pass')
    return dict(schema='pmbl.evidence/v1', id=digest(_json([task, digest(output)]).encode()),
                cohort=COHORT, task=task, case_id=task, harness='build-loop', quality=None,
                grading_method='verified-acceptance/ungraded-v1', answer=_json(metadata))


def collect(roots):
    rows, gaps = [], {}
    for root in roots:
        if not root.is_dir():
            raise ValueError('Missing repository ' + root.name)
        runs = root / '.build-loop/runs'
        candidates = {p.parent for name in ('acceptance-selection.json', 'acceptance-results.json')
                      for p in runs.glob('*/' + name)}
        if len(candidates) > 500:
            raise ValueError('Over 500 tasks in a repository, narrow the collection window')
        for run in sorted(candidates):
            try:
                rows.append(task_row(root, run))
            except (ValueError, KeyError, TypeError, OSError, AttributeError, IndexError) as exc:
                gaps[root.name + '/' + run.name] = str(exc) if type(exc) is ValueError and str(exc) in {
                    'stale', 'unverified', 'missing_or_invalid_pair', 'invalid_evidence',
                    'changed_during_verification', 'invalid_locator'} else 'invalid_receipt'
    return rows, gaps


def feed(rows, destination, lab, database):
    added = retries = 0
    with sqlite3.connect(database) as db:
        for row in rows:
            # Stable paths prevent source_ref revisions when a later pass adds other tasks.
            folder = destination / 'receipts' / row['id']
            receipt = export_rows([row], [], folder, SOURCE)
            first = import_export(receipt, lab, database)
            again = import_export(receipt, lab, database)
            for response in (first, again):
                status, = response['lab_result']['sources']
                if status['status'] not in ('imported', 'unchanged'):
                    raise RuntimeError('Lab did not accept task evidence')
            count = first['lab_result']['sources'][0]['records']
            retry = again['lab_result']['sources'][0]['records']
            stored = db.execute('SELECT payload FROM records WHERE id=? AND invalidated=0',
                                (SOURCE + ':' + row['id'],)).fetchone()
            if retry or not stored or json.loads(stored[0])['answer'] != row['answer']:
                raise RuntimeError('Lab retry or readback mismatch')
            if count:
                _atomic(folder / 'first.json', _json(first))
            added += count
            retries += retry
    return dict(added=added, retry_added=retries)


def measure(history, run, rows, gaps, imported):
    if any(entry['run'] == run for entry in history) or len(history) >= 4:
        return history
    linked = {r['task']: r['id'] for r in rows}
    all_tasks = sorted(set(linked) | set(gaps))
    seen = {name for entry in history for name in entry['tasks']}
    fresh = set(all_tasks) - seen
    previous = set(history[-1]['linked']) if history else set()
    return history + [dict(run=run, measured_at=datetime.now(timezone.utc).isoformat(),
                           tasks=all_tasks, linked=linked, gaps=gaps, eligible=len(all_tasks),
                           verified=len(linked), new_tasks=len(fresh), new_verified=len(fresh & linked.keys()),
                           gained_links=sorted(linked.keys() - previous), lost_links=sorted(previous - linked.keys()), **imported)]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--recurring', type=Path, required=True)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument('--baseline', action='store_true')
    group.add_argument('--scheduled', help='Completed scheduled Daydream run ID')
    args = parser.parse_args()
    base = args.recurring.resolve()
    latest = json.loads((base / 'latest.json').read_bytes())
    roots = [Path(p) for p in latest['roots']]
    if len(roots) != 4 or {p.name for p in roots} != {
            'build-loop', 'build-loop-memory', 'prompt-model-benchmark-lab', 'rosslabs-agent-harness'}:
        raise ValueError('Unexpected Daydream roots')
    if any(p != base.parents[2].parent / p.name for p in roots):
        raise ValueError('Roots must be siblings of the selected Build Loop checkout')
    for root in roots:
        allowed = {root}
        if root.name == 'rosslabs-agent-harness':
            allowed.add(root.with_name('agent-harness'))
        if root.resolve() not in allowed:
            raise ValueError('Unexpected repository alias')
    roots = [root.resolve() for root in roots]
    lab = next(p for p in roots if p.name == 'prompt-model-benchmark-lab')
    database = lab / 'data/local/evidence-lab/evidence.sqlite3'
    out = base / 'acceptance'
    history_file = out / 'comparison.json'
    history = json.loads(history_file.read_bytes()) if history_file.exists() else []
    run = latest['run']
    if not re.fullmatch(r'\d{4}-\d\d-\d\dT\d{6}Z', run) or latest['status'] not in ('complete', 'complete_with_coverage_gaps', 'completed'):
        raise ValueError('Expected completed recurring run')
    receipt = json.loads((base / run / 'run-receipt.json').read_bytes())
    if any(receipt[k] != latest[k] for k in ('run', 'roots', 'status', 'completed_at')):
        raise ValueError('Scheduled receipt and checkpoint disagree')
    if args.scheduled and (not history or args.scheduled != run or run < history[-1]['run']):
        raise ValueError('Expected new scheduled receipt after baseline')
    if (args.baseline and history) or (history and run == history[-1]['run']):
        print(_json(history))
        return
    snapshot = out / (run + '.json')
    if len(history) >= 4 and snapshot.exists():
        print(snapshot.read_text())
        return
    rows, gaps = collect(roots)
    imported = feed(rows, out, lab, database)
    if len(history) >= 4:
        current = measure([], run, rows, gaps, imported)[0]
        for key in ('new_tasks', 'new_verified', 'gained_links', 'lost_links'):
            current.pop(key)
        _atomic(snapshot, json.dumps(current, indent=2))
        print(_json(current))
        return
    history = measure(history, run, rows, gaps, imported)
    if history[-1]['run'] == run:
        _atomic(snapshot, json.dumps(history[-1], indent=2))
        _atomic(history_file, json.dumps(history, indent=2))
    print(_json(history))


if __name__ == '__main__':
    main()
