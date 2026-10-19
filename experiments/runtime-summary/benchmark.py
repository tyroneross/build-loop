"""Measure full child-process trace summary; emit metrics and hashes only."""
import argparse
import hashlib
import json
import re
import statistics
import platform
import subprocess
import sys
import tempfile
import time
from pathlib import Path
ROOT=Path(__file__).resolve().parents[2]
BINARY=Path(__file__).parent/'target/release/build-loop-summary-experiment'

def content_hash(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream,'sha256').hexdigest()

def main(argv=None):
    ap=argparse.ArgumentParser()
    sources=ap.add_mutually_exclusive_group(required=True)
    sources.add_argument('--session',type=Path)
    sources.add_argument('--trace',type=Path)
    ap.add_argument('--samples',type=int,default=30)
    ap.add_argument('--out',type=Path,required=True)
    args=ap.parse_args(argv)
    if not 1<=args.samples<=1000:ap.error('samples must be from 1 to 1000')
    source=args.session or args.trace
    before=content_hash(source)
    rows={'python':[],'rust':[]}
    with tempfile.TemporaryDirectory(prefix='bl-private-runtime-') as d:
        trace=args.trace
        if args.session:
            sys.path.insert(0,str(ROOT/'scripts'))
            from tool_trace import ingest_transcript,TRACE_PATH
            ingest_transcript(Path(d),source);trace=Path(d)/TRACE_PATH
        trace_hash=content_hash(trace)
        code="import sys,json;from pathlib import Path;sys.path.insert(0,sys.argv[1]);from tool_trace import summarize_path;print(json.dumps(summarize_path(Path(sys.argv[2]))))"
        commands={'python':[sys.executable,'-c',code,str(ROOT/'scripts'),str(trace)],'rust':[str(BINARY),str(trace)]}
        expected=None
        for i in range(args.samples):
            for mode in (('python','rust') if i%2==0 else ('rust','python')):
                start=time.perf_counter()
                p=subprocess.run(['/usr/bin/time','-l',*commands[mode]],capture_output=True,text=True,timeout=15,check=True)
                wall=(time.perf_counter()-start)*1000
                value=json.loads(p.stdout)
                if expected is None:expected=value
                if expected!=value:raise ValueError('oracle mismatch; no performance verdict')
                rss=re.search(r'(\d+)\s+maximum resident set size',p.stderr)
                rows[mode].append({'wall_ms':wall,'maxrss_bytes':int(rss[1]) if rss else None})
        sys.path.insert(0,str(ROOT/'scripts'))
        from tool_trace import summarize_path
        in_process=[]
        for _ in range(args.samples):
            start=time.perf_counter();value=summarize_path(trace);elapsed=(time.perf_counter()-start)*1000
            if expected!=value:raise ValueError('in-process oracle mismatch')
            in_process.append(elapsed)
        after=content_hash(source)
        if before!=after:raise ValueError('source changed; discard measurements')
        result={'source':str(source),'source_sha256':before,'trace_sha256':trace_hash,'trace_bytes':trace.stat().st_size,
                'source_stable':True,'output_equal':True,
                'binary_sha256':content_hash(BINARY),'rust_source_sha256':content_hash(Path(__file__).parent/'src/main.rs'),
                'cargo_lock_sha256':content_hash(Path(__file__).parent/'Cargo.lock'),
                'harness_sha256':content_hash(Path(__file__)),
                'python_module_sha256':content_hash(ROOT/'scripts/tool_trace.py'),'python_version':sys.version,
                'rustc_version':subprocess.check_output(['rustc','--version'],text=True).strip(),
                'platform':platform.platform(),'machine':platform.machine(),
                'build_profile':'release; offline locked build recorded separately','output_hash':hashlib.sha256(json.dumps(expected,sort_keys=True).encode()).hexdigest(),
                'tool_calls':expected['tool_calls'],'scope':'Read-only all-span summary: child startup/import or regex compilation, file IO, parse, reducers, JSON stdout; includes /usr/bin/time wrapper. Warm OS cache. No recent-time filter, transport, store, complete Build Loop, cross-platform or production acceptance.',
                'in_process_python_ms':in_process,'in_process_python_median_ms':statistics.median(in_process),
                'samples':rows,'summary':{mode:{'median_wall_ms':statistics.median(r['wall_ms'] for r in values),
                    'median_maxrss_bytes':statistics.median(r['maxrss_bytes'] for r in values if r['maxrss_bytes'] is not None)}for mode,values in rows.items()}}
        args.out.parent.mkdir(parents=True,exist_ok=True);args.out.write_text(json.dumps(result,indent=2))
        print(json.dumps({k:v for k,v in result.items() if k!='samples'},indent=2))
    return 0
if __name__=='__main__':raise SystemExit(main())
