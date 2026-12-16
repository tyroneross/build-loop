from datetime import datetime, timezone
import json

import pytest
from daydream_assess import assessed_report, select
from daydream_review import build_review_packets
from test_daydream_review import make_source, assessment


def test_assessment_rebuilds_evidence_and_excludes_unreviewed_signals(tmp_path):
    _, report = make_source(tmp_path)
    packets = build_review_packets(report)
    decision = assessment(packets['packets'][0])
    result = assessed_report(report, packets, [decision])
    assert len(result['incidents']) == 1
    assert result['segments'][0]['signals'] == {}
    assert result['segments'][0]['evidence'][0]['line'] == 3
    assert not result['coverage']['complete']
    assert 'very-private-value' not in json.dumps(result)
    with pytest.raises(ValueError, match='duplicate'):
        assessed_report(report, packets, [decision, decision])
    previous = tmp_path / 'previous.json'
    previous.write_text(json.dumps(result))
    assert len(select(report, None, [previous])['incidents']) == 2
    assert not select(report, datetime.now(timezone.utc), [])['incidents']


def test_acceptance_producer_requires_verified_content_and_matching_commit(tmp_path, monkeypatch):
    import acceptance_selector
    import subprocess
    from daydream_outcomes import record_acceptance
    subprocess.run(['git', 'init', '-q', tmp_path], check=True)
    path = tmp_path / 'source'
    path.write_text('original')
    subprocess.run(['git', '-C', tmp_path, 'add', 'source'], check=True)
    subprocess.run(['git', '-C', tmp_path, '-c', 'user.email=test@example.org', '-c', 'user.name=Test',
                    'commit', '-qm', 'fixture'], check=True)
    run = tmp_path / '.build-loop/runs/run'
    run.mkdir(parents=True)
    (run / 'acceptance-selection.json').write_text(json.dumps(dict(changed_files=['source'])))
    (run / 'acceptance-results.json').write_text(json.dumps(dict(lanes=[dict(id='check', evidence_sha256='a'*64)])))
    report = dict(incidents=[dict(incident_id='id', session_id='session', project=tmp_path.name,
                                  evidence=[dict(sha256='b'*64, line=2)])])
    revision = subprocess.check_output(['git', '-C', tmp_path, 'rev-parse', 'HEAD'], text=True).strip()
    args = (tmp_path, report, 'run', 'check', 'feature', 'id', 'artifact_test', revision)
    with pytest.raises(ValueError, match='incomplete'):
        record_acceptance(*args)
    monkeypatch.setattr(acceptance_selector, 'verify_results', lambda *a, **kw: dict(verdict='pass'))
    assert record_acceptance(*args)['source_line'] == 2
    with pytest.raises(ValueError, match='kind'):
        record_acceptance(*args[:-2], 'rendered_ui', revision)
    with pytest.raises(ValueError, match='revision'):
        record_acceptance(*args[:-1], '0' * 40)
    path.write_text('changed')
    with pytest.raises(ValueError, match='differ'):
        record_acceptance(*args)


def test_changed_context_invalidates_review_even_when_feedback_id_is_stable(tmp_path):
    from daydream_sessions import mine_sessions
    source, report = make_source(tmp_path)
    original = build_review_packets(report)['packets'][0]
    source.write_text(source.read_text().replace('500 character', '900 character'))
    revised = mine_sessions({'discover': False}, sources=[
        {'path': str(source), 'format': 'normalized', 'host': 'cursor'}])
    packets = build_review_packets(revised)
    assert packets['packets'][0]['incident_id'] == original['incident_id']
    with pytest.raises(ValueError, match='stale'):
        assessed_report(revised, packets, [assessment(original)])
