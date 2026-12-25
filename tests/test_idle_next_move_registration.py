"""The idle hooks cost nothing unless a repository opts in, and pass the wake code through."""
import json
import os
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
HOOKS = json.loads((ROOT / "hooks/hooks.json").read_text())["hooks"]


def entry(event):
    found = [h for g in HOOKS[event] for h in g["hooks"] if "idle_watch.py" in h["command"]]
    assert len(found) == 1
    return found[0]


def run(event, project, plugin):
    env = dict(os.environ, CLAUDE_PLUGIN_ROOT=str(plugin), CLAUDE_PROJECT_DIR=str(project))
    return subprocess.run(["bash", "-c", entry(event)["command"]], input="{}", text=True,
                          capture_output=True, env=env, cwd=project, timeout=20)


def fake_plugin(tmp_path):
    plugin = tmp_path / "plugin"
    (plugin / "scripts").mkdir(parents=True)
    (plugin / "scripts/idle_watch.py").write_text(
        "import pathlib, sys\n"
        "pathlib.Path(sys.argv[3], 'ran').write_text(sys.argv[1])\n"
        "print('wake', file=sys.stderr)\n"
        "raise SystemExit(2)\n")
    return plugin


def project(tmp_path, config):
    root = tmp_path / "my project"
    (root / ".build-loop").mkdir(parents=True)
    if config is not None:
        (root / ".build-loop/config.json").write_text(json.dumps(config))
    return root


def test_only_the_stop_hook_can_wake_and_it_outlasts_the_longest_idle_period():
    stop = entry("Stop")
    assert stop["asyncRewake"] is True and stop["timeout"] > 3000
    assert not entry("UserPromptSubmit").get("asyncRewake")
    assert entry("SessionEnd")["command"] == entry("UserPromptSubmit")["command"]


def test_a_repository_without_the_setting_never_starts_python(tmp_path):
    plugin = fake_plugin(tmp_path)
    for number, config in enumerate((None, {"autonomy": {}})):
        root = project(tmp_path / str(number), config)
        for event in ("Stop", "UserPromptSubmit", "SessionEnd"):
            assert run(event, root, plugin).returncode == 0
        assert not (root / "ran").exists()


def test_the_stop_hook_passes_the_wake_code_and_the_prompt_hook_never_blocks(tmp_path):
    plugin = fake_plugin(tmp_path)
    root = project(tmp_path, {"autonomy": {"idleNextMove": {"enabled": True}}})
    woke = run("Stop", root, plugin)
    assert (woke.returncode, woke.stderr.strip()) == (2, "wake")
    prompt = run("UserPromptSubmit", root, plugin)
    assert (prompt.returncode, prompt.stdout, prompt.stderr) == (0, "", "")
    assert (root / "ran").read_text() == "cancel"
