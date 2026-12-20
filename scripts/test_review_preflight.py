# SPDX-License-Identifier: Apache-2.0
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
TRIGGER = ROOT / 'scripts/review_trigger.py'
sys.path.insert(0, str(ROOT / 'experiments/paired-recovery'))
from continue_recovery import HERE, advance, resume


class PreflightTests(unittest.TestCase):
    def test_review_entrypoint_preserves_gates_and_continues(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            def run(*args):
                return subprocess.check_output(args, cwd=root, text=True)
            run('git','init','-q')
            run('git','-c','user.name=test','-c','user.email=test@example.org',
                'commit','--allow-empty','-qm','base')
            base = run('git','rev-parse','HEAD').strip()
            (root/'a file.py').write_text('x = 0 if False else 1')
            (root/'broken.py').write_text('return 1')
            (root/'fine.py').write_text('if False: pass\nx = 1 if condition else 2\nraise Exception()')
            (root/'linked.py').symlink_to(root/'fine.py')
            run('git','add','.')
            result = json.loads(run(sys.executable,TRIGGER,'--review-base',base,'--json'))
            original = json.loads(run(sys.executable,TRIGGER,*[
                v for f in result['changed_files'] for v in ('--changed-file',f)],'--json'))
            scan = result.pop('preflight')
            self.assertEqual(result, original)
            self.assertEqual(scan['checked_python'],3)
            self.assertEqual([f['state'] for f in scan['findings']],
                             ['inspect_constant_branch','syntax_error','unverified'])
            self.assertEqual(scan['next'],'triage_and_continue')
            (root/'a file.py').write_text('x = 1')
            (root/'broken.py').write_text('x = 2')
            (root/'linked.py').unlink()
            result = json.loads(run(sys.executable,TRIGGER,'--review-base',base))
            self.assertEqual(result['preflight']['next'],'continue_review')

    def test_saved_pairs_and_budget(self):
        pairs = json.loads((HERE/'results.json').read_text())
        for machine in ('book','studio'):
            rows = pairs[machine]
            self.assertCountEqual([advance(r)['next'] for r in rows],
                                  ['independent_review','repair_available'])
            bad = next(r for r in rows if advance(r)['next']=='repair_available')
            self.assertEqual(advance(bad, lambda *_: bad)['next'],'stop_no_progress')
            self.assertEqual(advance(dict(bad,revision=3))['next'],'stop_budget')
            self.assertEqual(advance(bad,lambda *_: dict(expression='None'))['next'],'stop_regression')
            self.assertEqual(advance(bad,lambda *_: dict(expression='oops!'))['next'],'stop_error')

    def test_blind_outcomes_match_stored_continuations(self):
        records = json.loads((HERE/'continuation.json').read_text())
        blind = records['blind']
        self.assertEqual(blind['receipt']['models'], ['claude-fable-5-2'])
        decisions = json.loads(blind['receipt']['expression'])
        for host in ('book','studio'):
            self.assertEqual(sum(r['requests'] for r in records[host]), 1)
            for row in records[host]:
                label, = [k for k, v in blind['candidates'].items() if v == row['expression']]
                self.assertTrue(decisions[label]['accept'])
                self.assertEqual(advance(row)['next'], 'independent_review')

    def test_resume_and_interrupted_call(self):
        bad, good = json.loads((HERE/'results.json').read_text())['studio'][::-1]
        with tempfile.TemporaryDirectory() as folder:
            result = resume(bad,lambda *_: dict(expression=good['expression']),Path(folder))
            self.assertEqual(result['next'],'independent_review')
            again = resume(bad,lambda *_: self.fail('repeated'),Path(folder))
            self.assertTrue(again['resumed'])
            self.assertEqual(again['requests'],0)
        with tempfile.TemporaryDirectory() as folder:
            def interrupt(*args):
                raise KeyboardInterrupt
            with self.assertRaises(KeyboardInterrupt):
                resume(bad,interrupt,Path(folder))
            self.assertEqual(resume(bad,interrupt,Path(folder))['next'],'reconcile_pending')
            self.assertEqual(resume(good,interrupt,Path(folder))['next'],'independent_review')
