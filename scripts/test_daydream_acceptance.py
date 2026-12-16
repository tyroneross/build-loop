import json
import os
from pathlib import Path
import pytest

from daydream_acceptance import collect, feed, measure
from daydream_benchmark import export_rows, validate_sources

LAB = Path(os.environ.get('DAYDREAM_BENCHMARK_LAB', str(Path(__file__).resolve().parents[2] / 'prompt-model-benchmark-lab')))


def test_three_distinct_runs_and_losses():
    def step(h, run, keys):
        return measure(h, run, [dict(task=k, id=k) for k in keys], {'gap': 'stale'}, {})
    h = step([], 'baseline', 'a')
    h = step(h, 'one', 'ab')
    assert h[-1]['new_verified'] == 1 and h[-1]['eligible'] == 3
    assert step(h, 'one', 'abc') == h
    h = step(h, 'two', 'b')
    assert h[-1]['lost_links'] == ['a']
    h = step(h, 'three', 'ab')
    assert h[-1]['new_tasks'] == 0 and len(h) == 4
    assert h[-1]['gained_links'] == ['a']
    assert step(h, 'four', 'abc') == h


def test_incomplete_pair(tmp_path):
    run = tmp_path / '.build-loop/runs/run'
    run.mkdir(parents=True)
    (run / 'acceptance-results.json').write_text('{}')
    rows, gaps = collect([tmp_path])
    assert not rows and list(gaps.values()) == ['missing_or_invalid_pair']


def verified(tmp_path):
    from test_acceptance_selector import make_verified_pair
    run, selection, results, source, evidence, *_ = make_verified_pair(tmp_path)
    selection.rename(run / selection.name)
    results.rename(run / results.name)
    return source, evidence


def test_real_acceptance_contract(tmp_path):
    source, evidence = verified(tmp_path)
    rows, gaps = collect([tmp_path])
    assert not gaps and len(rows) == 1
    assert rows[0]['quality'] is None and json.loads(rows[0]['answer'])['criteria'] == ['C1']
    assert 'test_a.py' not in rows[0]['answer']
    receipt = export_rows(rows, [], tmp_path / 'export', 'demo')
    source.write_text('modified')
    assert not collect([tmp_path])[0]
    evidence.write_text('tampered')
    with pytest.raises(ValueError, match='changed since mining'):
        validate_sources(Path(receipt['evidence_path']))


@pytest.mark.skipif(not (LAB / 'scripts/evidence_lab.py').is_file(), reason='Lab unavailable')
def test_linked_lab_retry(tmp_path):
    verified(tmp_path)
    rows, gaps = collect([tmp_path])
    assert not gaps
    args = rows, tmp_path / 'feed', LAB, tmp_path / 'lab.db'
    assert feed(*args) == dict(added=1, retry_added=0)
    assert feed(*args) == dict(added=0, retry_added=0)


def test_scheduled_cli_counts_completed_receipts_once(tmp_path, monkeypatch):
    import sys
    import daydream_acceptance as module
    roots = [tmp_path / name for name in ('build-loop', 'build-loop-memory',
                                         'prompt-model-benchmark-lab', 'rosslabs-agent-harness')]
    for root in roots[:-1]:
        root.mkdir()
    (tmp_path / 'agent-harness').mkdir()
    roots[-1].symlink_to(tmp_path / 'agent-harness', target_is_directory=True)
    base = roots[0] / '.build-loop/daydream/recurring'
    monkeypatch.setattr(module, 'feed', lambda *args: dict(added=0, retry_added=0))
    for i in (1, 2, 2, 3, 4, 5):
        run = f'2026-12-0{i}T170000Z'
        receipt = json.dumps(dict(roots=list(map(str, roots)), run=run, status='complete', completed_at=run))
        (base / run).mkdir(parents=True, exist_ok=True)
        (base / 'latest.json').write_text(receipt)
        (base / run / 'run-receipt.json').write_text(receipt)
        args = ['--baseline'] if i == 1 else ['--scheduled', run]
        monkeypatch.setattr(sys, 'argv', ['collect', '--recurring', str(base), *args])
        module.main()
        assert (base / 'acceptance' / (run + '.json')).is_file()
    history = json.loads((base / 'acceptance/comparison.json').read_bytes())
    assert len(history) == 4 and history[-1]['run'] == '2026-12-04T170000Z'
    (base / run / 'run-receipt.json').write_text(receipt.replace('complete', 'failed'))
    with pytest.raises(ValueError, match='disagree'):
        module.main()
