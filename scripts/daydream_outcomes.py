"""Bind independently supplied check receipts to a recorded task and Git revision."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import re
import stat
import subprocess

try:
    from .daydream_review import validate_assessment
except ImportError:
    from daydream_review import validate_assessment

CRITERIA = {'artifact_test': 'code', 'integration_test': 'integration',
            'runtime_test': 'integration', 'rendered_ui': 'ui', 'accessibility_test': 'ui'}


def attach_outcomes(report: dict, receipts: list[Path], repo: Path) -> dict:
    """The caller selects independent receipts. Never discover or trust them in transcripts."""
    if len(receipts) > 128:
        raise ValueError('Too many outcome receipts')
    assessments = list(report.get('assessments', []))
    seen = set()
    identities = {}
    for path in receipts:
        path = path.expanduser().absolute()
        if any(p.is_symlink() for p in (path, *path.parents)):
            raise ValueError('Outcome receipt cannot be a symlink')
        fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK | getattr(os, 'O_NOFOLLOW', 0))
        with os.fdopen(fd, 'rb') as handle:
            if not stat.S_ISREG(os.fstat(fd).st_mode):
                raise ValueError('Expected regular outcome receipt')
            data = handle.read(1024 * 1024 + 1)
        if len(data) > 1024 * 1024:
            raise ValueError('Outcome receipt exceeds one MiB')
        digest = hashlib.sha256(data).hexdigest()
        if digest in seen:
            continue
        seen.add(digest)
        item = json.loads(data)
        if (not isinstance(item, dict) or item.get('schema') != 'build-loop.daydream-outcome.v1'
                or item.get('verified') is not True or item.get('task_specific') is not True
                or item.get('kind') not in CRITERIA or item.get('verdict') not in ('pass', 'fail')
                or not isinstance(item.get('check'), str) or not item['check'].strip()):
            raise ValueError('Expected verified task-specific outcome with a named check')
        incident = item.get('incident_id')
        fields = ('project', 'task', 'session_id', 'revision')
        if any(not isinstance(item.get(k), str) or item[k].strip() in ('', 'unknown') for k in fields):
            raise ValueError('Outcome identity is incomplete')
        matches = [s for s in report['segments'] if incident in s.get('incident_ids', [])]
        if len(matches) != 1 or any(matches[0].get(k) != item[k] for k in ('project', 'session_id')):
            raise ValueError('Outcome must match exactly one incident, session and project')
        segment = matches[0]
        if any(segment.get(k, 'unknown') not in ('unknown', item[k]) for k in ('task', 'revision')):
            raise ValueError('Conflicting task or revision')
        identity = (item['task'], item['revision'])
        if identities.setdefault(incident, identity) != identity:
            raise ValueError('Conflicting receipt identities')
        # A segment can span several tasks. Enrich only the cited assessment.
        if any(segment.get(k, 'unknown') == 'unknown' for k in ('task', 'revision')) or (
                'source_sha256' in item or 'source_line' in item):
            evidence = [ref for event in report.get('incidents', []) if event['incident_id'] == incident
                        for ref in event['evidence'] if ref.get('session_id') == item['session_id']
                        and ref['sha256'] == item.get('source_sha256') and ref['line'] == item.get('source_line')]
            if type(item.get('source_line')) is not int or not evidence:
                raise ValueError('Expected exact incident source hash and line')
        revision = item['revision']
        if not re.fullmatch(r'[0-9a-f]{40}(?:[0-9a-f]{24})?', revision):
            raise ValueError('Expected full commit hash')
        commit = subprocess.run(['git', '--no-replace-objects', '-C', str(repo), 'cat-file', '-t', revision],
                                capture_output=True, timeout=10, env={**os.environ, 'GIT_NO_LAZY_FETCH': '1'})
        if commit.returncode or commit.stdout.strip() != b'commit':
            raise ValueError('Outcome revision is not a local commit')
        source = {'path': str(path), 'sha256': digest, 'line': 1}
        oracle = {'kind': item['kind'], 'verified': True, 'task_specific': True, 'source': source}
        packet = {'packet_id': digest, 'incident_id': incident, 'quote_data': [],
                  'dimensions': {k: item[k] for k in fields}}
        decision = {'criterion': CRITERIA[item['kind']], 'verdict': item['verdict'],
                    'rationale': 'Independent check receipt', 'citations': [{'oracle_id': digest}]}
        assessment = {'packet_id': digest, 'reviewer': 'external-' + item['kind'], 'decisions': [decision]}
        validated = validate_assessment(assessment, packet, verified_oracles={digest: oracle})
        if 'source_sha256' in item:
            validated['decisions'][0]['citations'].append({'source': evidence[0]})
        assessments.append(validated)
    return {**report, 'assessments': assessments}


def record_acceptance(repo, report, run_id, lane, task, incident_id, kind, tested_revision):
    """An operator identifies the task-specific lane. Verify its actual execution."""
    from acceptance_selector import verify_results

    if not re.fullmatch(r'[A-Za-z0-9_-]+', run_id):
        raise ValueError('Invalid run identifier')
    events = [item for item in report['incidents'] if item['incident_id'] == incident_id]
    if len(events) != 1 or not task.strip() or task.strip() == 'unknown':
        raise ValueError('Expected one known incident and an explicit task')
    event = events[0]
    if event['project'] == 'unknown' or event['session_id'] == 'unknown':
        raise ValueError('A recorded project and session are required')
    repo = repo.resolve()
    if event['project'] != repo.name:
        raise ValueError('Project must match the selected repository')
    run = repo / '.build-loop' / 'runs' / run_id
    selection = run / 'acceptance-selection.json'
    results = run / 'acceptance-results.json'
    revision = subprocess.check_output(['git', '-C', str(repo), 'rev-parse', 'HEAD'], text=True).strip()
    if tested_revision != revision:
        raise ValueError('Attested tested revision differs from checkout')
    if event.get('task', 'unknown') not in ('unknown', task) or event.get('revision', 'unknown') not in ('unknown', revision):
        raise ValueError('Conflicting recorded task or revision')
    data = results.read_bytes()
    verification = verify_results(repo, selection_path=selection, results_path=results, expected_run_id=run_id)
    if verification['verdict'] != 'pass' or data != results.read_bytes():
        raise ValueError('Acceptance evidence is incomplete, changed or stale')
    changed = json.loads(selection.read_bytes())['changed_files']
    if subprocess.run(['git', '--literal-pathspecs', '-C', str(repo), 'diff', '--quiet', revision, '--', *changed]).returncode:
        raise ValueError('Acceptance inputs differ from the commit')
    subprocess.run(['git', '--literal-pathspecs', '-C', str(repo), 'ls-files', '--error-unmatch', '--', *changed],
                   check=True, stdout=subprocess.DEVNULL)
    checks = [item for item in json.loads(data)['lanes'] if item['id'] == lane]
    if len(checks) != 1:
        raise ValueError('Expected one verified lane')
    if checks[0].get('kind', 'artifact_test') != kind:
        raise ValueError('The verified lane does not establish this outcome kind')
    ref = event['evidence'][0]
    return dict(schema='build-loop.daydream-outcome.v1', session_id=event['session_id'],
                project=event['project'], task=task, revision=revision, incident_id=incident_id,
                source_sha256=ref['sha256'], source_line=ref['line'], kind=kind, check=lane,
                run_id=run_id, verified=True, task_specific=True, verdict='pass',
                results_sha256=hashlib.sha256(data).hexdigest(), evidence_sha256=checks[0]['evidence_sha256'])


if __name__ == '__main__':
    import argparse
    parser = argparse.ArgumentParser(description='Link a verified Build Loop acceptance lane to an incident')
    parser.add_argument('report', type=Path)
    parser.add_argument('--repo', type=Path, required=True)
    parser.add_argument('--run-id', required=True)
    parser.add_argument('--tested-revision', required=True,
                        help='Full commit independently verified as the tested revision')
    parser.add_argument('--lane', required=True)
    parser.add_argument('--task', required=True)
    parser.add_argument('--incident', required=True)
    parser.add_argument('--kind', choices=CRITERIA, required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    receipt = record_acceptance(args.repo, json.loads(args.report.read_bytes()), args.run_id,
                                args.lane, args.task, args.incident, args.kind, args.tested_revision)
    with open(args.output, 'x', opener=lambda path, flags: os.open(path, flags, 0o600)) as handle:
        json.dump(receipt, handle)
