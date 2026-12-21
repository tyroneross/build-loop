# SPDX-FileCopyrightText: 2025-2026 Tyrone Ross, Jr
# SPDX-License-Identifier: Apache-2.0
import json
import subprocess
import pytest
import plan_verify
import reuse_plan
import worktree_guard


def git(root, *args):
    return subprocess.check_output(["git", "-C", root, *args], text=True).strip()


@pytest.fixture
def repo(tmp_path):
    git(tmp_path, "init", "-b", "main")
    (tmp_path/"Wiki/raw").mkdir(parents=True)
    (tmp_path/"Wiki/raw/item.pdf").write_bytes(b"asset")
    (tmp_path/"Wiki/reader.py").write_text("pass")
    (tmp_path/".build-loop").mkdir()
    git(tmp_path, "add", "Wiki")
    git(tmp_path, "-c", "user.name=test", "-c", "user.email=test@example.org", "commit", "-m", "base")
    return tmp_path


def test_required_and_paths(repo):
    path = repo/"plan.md"
    def issues(text):
        path.write_text(text)
        return [e for e in plan_verify.run_all(path, repo) if e["rule_id"] == "reuse-assessment"]
    text = "Build a new reader service"
    assert issues(text)
    assert issues("Create: `Wiki/exporter.py`")
    assert not issues("Correct spelling in a comment")
    assert reuse_plan.verify([(1, "Write parser")], repo, True)
    valid = text + """
## Reuse assessment
- Assessed: `Wiki/reader.py` already loads the inputs
- Decision: extend the existing reader with an output adapter
- Core: reader owns the storage interface
- Extension: report formatting only
- Isolation test: run reader checks without the report adapter
- Storage: share immutable data and expire test outputs
"""
    assert not issues(valid)
    excluded = valid.replace("without the report adapter", "with Office and AI adapters excluded")
    assert not issues(excluded)
    assert issues(excluded.replace("excluded", "enabled"))
    assert issues(excluded.replace("Office and AI adapters excluded", "integration tests excluded"))
    for phrase in ("no adapters excluded", "no plugins disabled", "adapters excluded from test coverage"):
        assert issues(excluded.replace("Office and AI adapters excluded", phrase))
    for before, after in [("Wiki/reader.py","../escape.py"),("extend","new"),("without","using"),("Core:", "Other:")]:
        assert issues(valid.replace(before, after))
    assert reuse_plan.candidates(repo,"reader")[0]["path"] == "Wiki/reader.py"
    assert reuse_plan.candidates(repo,"pass")[0]["source_match"]


def test_sparse_and_full(repo):
    (repo/".build-loop/config.json").write_text(json.dumps({"worktree":{"excludeData":["Wiki/raw"]}}))
    for slug, full in [("lean",False),("full",True)]:
        result = worktree_guard.create_guarded_worktree(repo, slug, record=False, include_data=full)
        assert result["created"] and not result["error"], result
        tree = repo/result["path"]
        assert (tree/"Wiki/reader.py").is_file()
        assert (tree/"Wiki/raw/item.pdf").exists() == full
        assert git(tree, "status", "--porcelain") == ""
        assert (repo/"Wiki/raw/item.pdf").is_file()
        if not full:
            git(tree, "sparse-checkout", "disable")
            assert (tree/"Wiki/raw/item.pdf").read_bytes()==b"asset"


@pytest.mark.parametrize("bad",["../raw","Wiki/*","Wiki","src","/raw","Wiki//raw"])
def test_bad_exclusions(repo,bad):
    (repo/".build-loop/config.json").write_text(json.dumps({"worktree":{"excludeData":[bad]}}))
    assert not worktree_guard.create_guarded_worktree(repo, "unsafe", record=False)["created"]


def test_boundary_ownership_and_removal(repo):
    import module_boundaries
    contract = repo/"module-boundaries.json"
    contract.write_text(json.dumps({"python":{"core":["Wiki/reader.py"],"render":["render.py"],"report":["report.py"]}}))
    (repo/"render.py").write_text("from Wiki import reader")
    (repo/"report.py").write_text("import reader")
    assert not module_boundaries.check(repo)
    (repo/"render.py").write_text("from . import report")
    (repo/"Wiki/reader.py").write_text("def f():\n    import render")
    assert len(module_boundaries.check(repo))==2
    plan = repo/"plan.md"
    plan.write_text("Fix typos")
    assert sum(x["rule_id"]=="module-boundaries" for x in plan_verify.run_all(plan,repo))==2
    contract.write_text('{"python":{"core":["../escape.py"]}}')
    assert module_boundaries.check(repo)


def test_greenfield_cannot_hide_existing_files(repo):
    lines = [(1,"## Reuse assessment"),(2,"- Assessed: Greenfield absent store"),(3,"- Decision: new because missing support")]
    assert any("file-backed" in e for e in reuse_plan.verify(lines,repo))
