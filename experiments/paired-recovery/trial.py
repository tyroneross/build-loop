# SPDX-License-Identifier: Apache-2.0
"""Explicit opt-in live paired replay. Save only synthetic outputs and cost fields."""
import json
import subprocess
import sys
import tempfile
import time
from recovery import prompt, score, SEED


def call(text, model):
    with tempfile.TemporaryDirectory() as directory:
        reply = subprocess.run(['claude', '--tools', '', '--no-session-persistence',
                                '--strict-mcp-config', '--model', model, '--effort', 'medium',
                                '--output-format', 'json', '-p', text], cwd=directory,
                               stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=90)
    reply.check_returncode()
    data = json.loads(reply.stdout)
    if data.get('is_error'):
        raise ValueError('model error')
    return dict(expression=data['result'].strip(), models=list(data.get('modelUsage',{})),
                usd=data.get('total_cost_usd'), usage={k:v for k,v in data['usage'].items()
                if k.endswith('_tokens') and isinstance(v,int)})


def run(arm):
    expr = SEED
    prior = set(score(expr))
    for revision in (2,3):
        row = dict(arm=arm, revision=revision)
        start = time.monotonic()
        try:
            row.update(call(prompt(expr, arm=='trace'), 'sonnet'))
            errors = set(score(row['expression']))
            row.update(failures=len(errors), regressions=len(errors-prior),
                       baseline_regressions=len(errors-set(score(SEED))))
            prior, expr = errors, row['expression']
        except (subprocess.SubprocessError, ValueError, TypeError, SyntaxError, KeyError) as exc:
            row.update(error=type(exc).__name__)
        row['seconds'] = round(time.monotonic()-start,3)
        print(json.dumps(row), flush=True)
        if row.get('failures') == 0 or 'error' in row:
            return


if __name__ == '__main__':
    if sys.argv[1:] not in (['control','trace'],['trace','control']):
        raise SystemExit('Pass control trace or trace control to run live requests')
    for arm in sys.argv[1:]:
        run(arm)
