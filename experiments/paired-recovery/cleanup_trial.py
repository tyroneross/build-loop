# SPDX-License-Identifier: Apache-2.0
"""Exploratory cleanup of the two rejected expressions from results.json."""
import json
from pathlib import Path
import sys
import time
from recovery import TASK, score
from trial import call

if __name__ == '__main__':
    if sys.argv[1:] not in (['book'], ['studio']):
        raise SystemExit("Choose book or studio for the live cleanup pair")
    host = sys.argv[1]
    results = json.loads(Path(__file__).with_name('results.json').read_text())
    blind = results['blind']
    decisions = json.loads(blind['receipt']['expression'])
    rejected = {v for k,v in blind['candidates'].items() if not decisions[k]['accept']}
    expr, = [x['expression'] for x in results[host] if x['expression'] in rejected]
    for arm in (['trace','control'] if host == 'book' else ['control','trace']):
        text = TASK + "\nThis passes functional tests but failed maintainability review. Simplify it without changing behavior:\n" + expr
        if arm == 'trace':
            text += "\nDiagnostic: a constant False condition makes part of the expression unreachable."
        start = time.monotonic()
        row = dict(arm=arm,revision=3)
        try:
            row.update(call(text,'sonnet'))
            row['failures'] = len(score(row['expression']))
        except Exception as exc:
            row['error'] = type(exc).__name__
        row['seconds'] = round(time.monotonic()-start,3)
        print(json.dumps(row),flush=True)
