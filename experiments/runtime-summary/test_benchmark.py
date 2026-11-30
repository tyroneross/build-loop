"""Black-box oracle for the retained read-only Rust summary experiment."""
import concurrent.futures
import json
import random
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT/'scripts'))
from tool_trace import summarize_path
def content_hash(path):
    import hashlib
    with path.open('rb') as stream:
        return hashlib.file_digest(stream,'sha256').hexdigest()

BINARY = Path(__file__).parent/'target/release/build-loop-summary-experiment'

class Oracle(unittest.TestCase):
    def test_matches_supported_summary_domain_and_parallel_readers(self):
        rng=random.Random(19)
        with tempfile.TemporaryDirectory() as d:
            path=Path(d)/'trace.jsonl'
            rows=[]
            for i in range(500):
                rows.append({'event':'reconciled' if i%7 else 'start','attributes':{
                    'gen_ai.tool.name':'tool'+str(rng.randrange(15)),
                    'gen_ai.tool.call.arguments.sha256':str(rng.randrange(10)),
                    'gen_ai.tool.call.result.preview':rng.choice(['ok','429','x429y','rate-limit','RATE limit','rate\nlimit','429\u0301','lİmİt','rate-lİmİt',{'code':429}]),
                    'build_loop.run_id':rng.choice(['run-a','run-b',None])},
                    'status':{'code':rng.choice(['OK','ERROR'])},'duration_ms':rng.choice([0,True,1.5,1000,None])})
            path.write_text('\n'.join(json.dumps(row) for row in rows)+'\nnot-json\n[]\n')
            for run in (None,'','run-a','missing'):
                expected=summarize_path(path,run)
                def read():return json.loads(subprocess.check_output([str(BINARY),str(path),*([run] if run is not None else [])]))
                with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
                    for value in pool.map(lambda _:read(),range(8)):
                        self.assertEqual(expected,value)
            self.assertEqual(summarize_path(Path(d)/'absent'),json.loads(subprocess.check_output([str(BINARY),str(Path(d)/'absent')])))
            self.assertEqual(len(list(Path(d).iterdir())),1)

    def test_record_budget_rejects_without_modifying_source(self):
        with tempfile.TemporaryDirectory() as d:
            path=Path(d)/'too-large.jsonl';path.write_bytes(b'x'*(8*1024*1024+1))
            p=subprocess.run([str(BINARY),str(path)],capture_output=True)
            self.assertNotEqual(p.returncode,0)
            self.assertEqual(path.stat().st_size,8*1024*1024+1)

    def test_benchmark_cli_emits_equal_output_receipt(self):
        with tempfile.TemporaryDirectory() as d:
            source=Path(d)/'trace.jsonl';source.write_text('')
            output=Path(d)/'receipt.json'
            subprocess.run([sys.executable,str(Path(__file__).with_name('benchmark.py')),
                            '--trace',str(source),'--samples','2','--out',str(output)],
                           capture_output=True,text=True,check=True)
            report=json.loads(output.read_text())
            self.assertTrue(report['output_equal'])
            self.assertEqual(len(report['samples']['rust']),2)

    def test_cancellation_has_no_partial_output_or_source_changes(self):
        import time,hashlib
        with tempfile.TemporaryDirectory() as d:
            source=Path(d)/'trace.jsonl'
            row=json.dumps({'event':'reconciled','attributes':{},'duration_ms':1})+'\n'
            with source.open('w') as f:
                for _ in range(500000):f.write(row)
            before=content_hash(source)
            p=subprocess.Popen([str(BINARY),str(source)],stdout=subprocess.PIPE,stderr=subprocess.PIPE)
            time.sleep(0.01)
            self.assertIsNone(p.poll())
            p.terminate();stdout,_=p.communicate(timeout=5)
            self.assertNotEqual(p.returncode,0);self.assertEqual(stdout,b'')
            self.assertEqual(before,content_hash(source))

    def test_nonregular_source_is_rejected_without_opening_fifo(self):
        import os
        with tempfile.TemporaryDirectory() as d:
            path=Path(d)/'pipe';os.mkfifo(path)
            p=subprocess.run([str(BINARY),str(path)],capture_output=True,timeout=2)
            self.assertNotEqual(p.returncode,0)

if __name__=='__main__':unittest.main()
