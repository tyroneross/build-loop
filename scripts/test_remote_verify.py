# SPDX-FileCopyrightText: 2025-2026 Tyrone Ross, Jr <46267523+tyroneross@users.noreply.github.com>
# SPDX-License-Identifier: Apache-2.0
"""remote_verify: host resolution, remote script shape, and the nothing-ran exit."""
import json
import os
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import remote_verify as rv

SCRIPT = Path(__file__).parent / "remote_verify.py"


def _repo(tmp_path: Path) -> Path:
    repo = tmp_path / "repo"
    repo.mkdir()
    env = {**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.com",
           "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.com"}
    (repo / "marker.txt").write_text("snapshot\n")
    for cmd in (["init", "-q"], ["add", "."], ["commit", "-qm", "one"]):
        subprocess.run(["git", "-C", str(repo), *cmd], check=True, env=env)
    return repo


def _fake_ssh(tmp_path: Path, body: str) -> dict:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    ssh = bin_dir / "ssh"
    ssh.write_text("#!/bin/sh\n" + body)
    ssh.chmod(0o755)
    env = {k: v for k, v in os.environ.items() if k != "BUILD_LOOP_REMOTE_HOST"}
    return {**env, "PATH": f"{bin_dir}:{os.environ['PATH']}"}


def _run(repo, env, *args):
    cp = subprocess.run([sys.executable, str(SCRIPT), "--repo", str(repo), *args],
                        capture_output=True, text=True, env=env)
    return cp, json.loads(cp.stderr.strip().splitlines()[-1])


def test_host_order_is_flag_then_env_then_config(tmp_path):
    (tmp_path / ".build-loop").mkdir()
    (tmp_path / ".build-loop/config.json").write_text('{"remoteCompute": {"host": "cfg"}}')
    assert rv.resolve_host("flag", tmp_path, {"BUILD_LOOP_REMOTE_HOST": "env"}) == "flag"
    assert rv.resolve_host(None, tmp_path, {"BUILD_LOOP_REMOTE_HOST": "env"}) == "env"
    assert rv.resolve_host(None, tmp_path, {}) == "cfg"
    assert rv.resolve_host(None, tmp_path / "absent", {}) is None


def test_remote_script_quotes_and_cleans_up():
    text = rv.remote_script("/tmp/a b", ["echo", "x y; rm -rf /"], keep=False)
    assert "cd '/tmp/a b'" in text and "'x y; rm -rf /'" in text
    assert text.endswith("rm -rf '/tmp/a b'; exit $rc")
    assert "rm -rf" not in rv.remote_script("/tmp/a", ["true"], keep=True)


def test_no_host_means_nothing_ran(tmp_path):
    repo = _repo(tmp_path)
    cp, out = _run(repo, _fake_ssh(tmp_path, "exit 0\n"), "--", "true")
    assert cp.returncode == rv.UNREACHED and out["ran"] is False


def test_unreachable_host_means_nothing_ran(tmp_path):
    repo = _repo(tmp_path)
    cp, out = _run(repo, _fake_ssh(tmp_path, "cat >/dev/null; exit 255\n"), "--host", "h", "--", "true")
    assert cp.returncode == rv.UNREACHED and out["ran"] is False


def test_runs_the_committed_snapshot_and_returns_the_remote_code(tmp_path):
    repo = _repo(tmp_path)
    (repo / "marker.txt").write_text("uncommitted\n")
    # The fake host is this machine: run the remote shell text locally.
    env = _fake_ssh(tmp_path, 'for a; do last=$a; done\nexec sh -c "$last"\n')
    cp, out = _run(repo, env, "--host", "h", "--", "sh", "-c", "grep -q snapshot marker.txt && exit 7")
    assert cp.returncode == 7 and out["ran"] is True and out["dirty"] is True
    assert not list(Path("/tmp").glob(f"bl-remote-repo-{out['rev'][:12]}-*"))


def test_a_hung_remote_command_times_out_and_is_cleaned_up(tmp_path):
    repo = _repo(tmp_path)
    env = _fake_ssh(tmp_path, 'for a; do last=$a; done\nexec sh -c "$last"\n')
    cp, out = _run(repo, env, "--host", "h", "--timeout", "1", "--", "sleep", "4")
    assert "cleanup" not in out
    assert cp.returncode == rv.TIMED_OUT and out["ran"] is True
    assert "timed out" in out["reason"] and out["seconds"] < 10
    assert not list(Path("/tmp").glob(f"bl-remote-repo-{out['rev'][:12]}-*"))


def test_timeout_reports_unconfirmed_cleanup_when_ssh_fails(tmp_path):
    repo = _repo(tmp_path)
    env = _fake_ssh(tmp_path, 'for a; do last=$a; done\n'
                    'case "$last" in "sh -s") exit 255;; *tar*) cat >/dev/null;; *) exec sleep 4;; esac\n')
    cp, out = _run(repo, env, "--host", "h", "--timeout", "1", "--", "sleep", "4")
    assert cp.returncode == rv.TIMED_OUT
    assert "not confirmed" in out["cleanup"]
