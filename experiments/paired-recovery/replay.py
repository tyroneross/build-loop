# SPDX-License-Identifier: Apache-2.0
"""Recheck saved outputs offline. Never normalize a failed response into a pass."""
from pathlib import Path
import json
from recovery import CASES, SEED, score


def replay(filename):
    data = json.loads(Path(__file__).with_name(filename).read_text())
    labels = data['blind']['candidates']
    verdicts = json.loads(data['blind']['receipt']['expression'])
    summary = {}
    for arm in ('control', 'trace'):
        rows = []
        for machine in ('book', 'studio'):
            row, = [x for x in data[machine] if x['arm'] == arm]
            label, = [k for k,v in labels.items() if v == row['expression']]
            try:
                errors = score(row['expression'])
            except (ValueError, TypeError, SyntaxError, KeyError) as exc:
                assert row['error'] == type(exc).__name__
                functional = False
            else:
                assert row['failures'] == len(errors)
                functional = not errors
            assert row['models'] == ['claude-sonnet-5-5']
            rows.append((row, functional, functional and verdicts[label]['accept']))
        summary[arm] = dict(functional=sum(x[1] for x in rows), accepted=sum(x[2] for x in rows),
                            seconds=round(sum(x[0]['seconds'] for x in rows), 3),
                            reported_usd=round(sum(x[0]['usd'] for x in rows), 5))
    return summary


if __name__ == '__main__':
    print(len(score(SEED)), 'initial failures out of', len(CASES))
    for file in ('results.json', 'cleanup.json'):
        print(file, json.dumps(replay(file)))
