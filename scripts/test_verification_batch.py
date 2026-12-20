# SPDX-FileCopyrightText: 2026 Tyrone Ross, Jr
# SPDX-License-Identifier: Apache-2.0
import json
import os
from pathlib import Path
import subprocess
import sys

SCRIPT = Path(__file__).with_name("verification_batch.py")


def batch(tmp_path, *args, expected=1):
    proc = subprocess.run([sys.executable, str(SCRIPT), *args], cwd=tmp_path,
                          env=dict(os.environ, TMPDIR=str(tmp_path)), capture_output=True,
                          text=True, timeout=12)
    assert proc.returncode == expected, proc
    return json.loads(proc.stdout) if expected != 2 else {}


def test_all_blockers_and_deferred_work(tmp_path):
    result = batch(tmp_path, "--jobs", "2", "--quick", "docs", sys.executable, "-c",
                   "print('error: broken');print('more'*50000);exit(3)",
                   "--quick", "host", "missing-program-bl",
                   "--verify", "full", sys.executable, "-c", "open('launched','w')")
    assert not result["passed"] and result["launched"] == 2
    docs, host, full = result["checks"]
    assert docs["exit"] == 3 and docs["diagnostic"]["signals"][0]["line"] == 1
    assert "missing-program-bl" in host["diagnostic"]["complete_output"]
    assert host["state"] == "launch_error" and full["state"] == "deferred"
    assert not (tmp_path / "launched").exists()


def test_barrier_and_cleanup_no_shell(tmp_path):
    write = "import pathlib,sys; pathlib.Path('a').write_text(sys.argv[1])"
    read = "from pathlib import Path; assert Path('a').read_text()=='$(echo bad)'"
    result = batch(tmp_path, "--quick", "a", sys.executable, "-c", write, "$(echo bad)",
                   "--verify", "b", sys.executable, "-c", read, expected=0)
    assert result["passed"] and result["launched"] == 2
    assert not list(tmp_path.glob("bl-checks-*"))


def test_validate_before_execution(tmp_path):
    batch(tmp_path, "--quick", "x", sys.executable, "-c", "open('oops','w')",
          "--verify", "x", "true", expected=2)
    assert not (tmp_path / "oops").exists()


def test_timeout(tmp_path):
    result = batch(tmp_path, "--timeout", "0.3", "--quick", "hung", sys.executable,
                   "-c", "import time; time.sleep(60)")
    assert result["checks"][0]["state"] == "timeout"


def test_replay_and_bound_output(tmp_path):
    log = tmp_path / "sample"
    log.write_text("command does not parse — missing\nok  fixture: refused candidate\n"
                   + "ok\n"*300 + "gate: REFUSED — changed\n" + "error: x\n"*30)
    result = batch(tmp_path, "--inspect", str(log), expected=0)
    assert [r["line"] for r in result["signals"][:2]] == [1, 303]
    assert result["additional"] == 20 and not result["authoritative"]


def test_distinct_labels_cannot_repeat_same_command(tmp_path):
    batch(tmp_path, "--quick", "first", "true", "--verify", "second", "true", expected=2)


def test_cancel_interrupts_owned_process(tmp_path):
    if os.name != "posix":
        import pytest
        pytest.skip("POSIX signal semantics")
    import signal
    import socket
    import pytest
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        listener.listen()
        listener.settimeout(5)
        child = ("import os,socket,time; "
                 f"s=socket.create_connection({listener.getsockname()!r}); "
                 "s.sendall(str(os.getpid()).encode()); time.sleep(30)")
        proc = subprocess.Popen([sys.executable, str(SCRIPT), "--quick", "child",
                                 sys.executable, "-c", child], cwd=tmp_path,
                                env=dict(os.environ, TMPDIR=str(tmp_path)))
        try:
            conn, _ = listener.accept()
            with conn:
                pid = int(conn.recv(32))
            proc.send_signal(signal.SIGTERM)
            assert proc.wait(timeout=5) == 130
            with pytest.raises(ProcessLookupError):
                os.kill(pid, 0)
        finally:
            if proc.poll() is None:
                proc.terminate()
                proc.wait(timeout=5)


def test_ci_prefix_exposes_failure_and_suppresses_success_fixture(tmp_path):
    log = tmp_path / "ci.log"
    prefix = "Quality gate\tUNKNOWN STEP\t2026-12-20T05:04:19.6873396Z "
    log.write_text(prefix + "ok   check: refused invalid path\n" +
                   prefix + "FAIL help/inventory mismatch ['local-stream']\n" +
                   "2026-12-20T05:04:20Z error: follow-up\n" + "ok\n"*400)
    report = batch(tmp_path, "--inspect", str(log), expected=0)
    assert report["signals"] == [
        {"line": 2, "text": "FAIL help/inventory mismatch ['local-stream']"},
        {"line": 3, "text": "error: follow-up"}]
