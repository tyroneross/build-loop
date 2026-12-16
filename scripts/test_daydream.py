# SPDX-License-Identifier: Apache-2.0
"""Behavioral checks for source integrity and inert daydream artifacts."""
import json
from pathlib import Path
import subprocess
import sys

import pytest

import daydream


@pytest.fixture
def repo(tmp_path):
    root = tmp_path / "repo"
    root.mkdir()
    subprocess.run(["git", "init", "-q", str(root)], check=True)
    return root


def tracked(root, name, text):
    path = root / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    subprocess.run(["git", "-C", str(root), "add", "--", name], check=True)
    return path


def test_copies_are_not_independent_incidents(repo):
    text = "# Reliability\nA regression caused a timeout.\n" * 4
    for name in ("a.md", "b.md", "c.md"):
        tracked(repo, name, text)
    report = daydream.scan([repo])
    assert not any(f["key"] == "theme:reliability" for f in report["findings"])
    duplicate = report["findings"][0]
    assert duplicate["support"]["distinct_content"] == 1
    assert duplicate["support"]["independent_incidents"] is None
    assert duplicate["duplicate_bytes_upper_bound"] == len(text.encode()) * 2


def test_findings_have_fresh_evidence_and_stable_ids(repo):
    for i in range(3):
        tracked(repo, f"{i}.md", f"# Incident {i}\nA regression caused timeout {i}.\n")
    one, two = daydream.scan([repo]), daydream.scan([repo])
    assert [f["id"] for f in one["findings"]] == [f["id"] for f in two["findings"]]
    daydream.validate_report(one)
    (repo / "0.md").write_text("fixed")
    with pytest.raises(ValueError, match="stale evidence"):
        daydream.create_bundle(one, repo.parent / "drafts")
    assert not (repo.parent / "drafts").exists()


def test_scope_budget_and_symlink_are_visible(repo):
    tracked(repo, "a.md", "content")
    tracked(repo, "b.md", "other")
    tracked(repo, "indexes/generated.md", "excluded")
    tracked(repo, "_review/unvetted.md", "excluded")
    secret = repo.parent / "secret.md"
    secret.write_text("secret outside root")
    (repo / "z.md").symlink_to(secret)
    subprocess.run(["git", "-C", str(repo), "add", "z.md"], check=True)
    result = daydream.scan([repo], max_files=1)
    assert result["coverage"]["status"] == "partial"
    full = daydream.scan([repo])
    assert full["coverage"]["excluded_files"] == 2
    assert any(g["reason"] == "symlink" for g in full["coverage"]["gaps"])
    assert not any(d["path"].endswith("z.md") for d in full["manifest"])


@pytest.mark.parametrize("incremental", [False, True])
@pytest.mark.parametrize(("content", "reason"), [(b"a\0b", "binary"), (b"\xff", "invalid_utf8")])
def test_rejected_text_reports_reason(repo, incremental, content, reason):
    path = tracked(repo, "invalid.md", "")
    path.write_bytes(content)
    report = daydream.scan([repo], incremental=incremental)
    assert report["coverage"]["gaps"] == [{"path": str(path), "reason": reason}]
    assert report["manifest"] == []


def test_incremental_prioritizes_changes_and_revalidates_content(repo):
    for name in ["a.md", "b.md", "z.md"]:
        tracked(repo, name, "old [x](missing)" if name == "z.md" else "old content")
    before = daydream.scan([repo], incremental=True)
    (repo / "z.md").write_text("new [x](missing)")  # same size; metadata still invalidates
    after = daydream.scan([repo], max_files=1, previous=before)
    assert [Path(x["path"]).name for x in after["manifest"]] == ["z.md"]
    assert after["manifest"][0]["sha256"] != before["manifest"][-1]["sha256"]
    assert after["coverage"]["status"] == "partial"
    (repo / "z.md").write_text("bad [x](missing)")
    with pytest.raises(ValueError, match="stale evidence"):
        daydream.validate_report(after)


def test_incremental_new_and_renamed_files_are_read_deleted_files_pruned(repo):
    tracked(repo, "a.md", "old")
    before = daydream.scan([repo], incremental=True)
    (repo / "a.md").unlink()
    subprocess.run(["git", "-C", str(repo), "add", "--update"], check=True)
    tracked(repo, "renamed.md", "old")
    tracked(repo, "z-new.md", "new")
    after = daydream.scan([repo], previous=before)
    assert {Path(x["path"]).name for x in after["manifest"]} == {"renamed.md", "z-new.md"}
    assert "a.md" not in after["checkpoint"]["roots"][str(repo)]["observed"]


def test_incremental_rotation_progresses_with_one_file_budget(repo):
    for name in ["a.md", "b.md", "c.md"]:
        tracked(repo, name, "content")
    report = daydream.scan([repo], max_files=1, incremental=True)
    seen = {Path(report["manifest"][0]["path"]).name}
    for _ in range(3):
        report = daydream.scan([repo], max_files=1, previous=report)
        seen.update(Path(x["path"]).name for x in report["manifest"])
    assert seen == {"a.md", "b.md", "c.md"}


def test_incremental_rotates_roots_with_one_file_budget(repo, tmp_path):
    other = tmp_path / "other"
    other.mkdir()
    subprocess.run(["git", "init", "-q", str(other)], check=True)
    tracked(repo, "a.md", "content")
    tracked(other, "a.md", "content")
    one = daydream.scan([repo, other], max_files=1, incremental=True)
    two = daydream.scan([repo, other], max_files=1, previous=one)
    assert one["manifest"][0]["root"] != two["manifest"][0]["root"]


def test_incremental_rejects_foreign_or_malformed_checkpoint(repo):
    tracked(repo, "a.md", "content")
    report = daydream.scan([repo], incremental=True)
    report["checkpoint"]["roots"][str(repo)]["observed"]["a.md"] = [1, "bad", 2, 3]
    with pytest.raises(ValueError, match="fingerprint"):
        daydream.scan([repo], previous=report)
    with pytest.raises(ValueError, match="checkpoint"):
        daydream.scan([repo], previous={})


def test_incremental_reconciliation_survives_continuous_changes(repo):
    for name in ["a.md", "b.md", "c.md", "d.md"]:
        tracked(repo, name, "content")
    report = daydream.scan([repo], incremental=True)
    seen = []
    for i in range(4):
        (repo / "b.md").write_text(f"changed{i}")
        report = daydream.scan([repo], max_files=1, previous=report)
        seen.extend(Path(x["path"]).name for x in report["manifest"])
    assert "b.md" in seen
    assert any(name != "b.md" for name in seen)


def test_incremental_same_size_edit_with_restored_mtime_and_symlink(repo):
    import os
    tracked(repo, "a.md", "original")
    before = daydream.scan([repo], incremental=True)
    st = (repo / "a.md").stat()
    (repo / "a.md").write_text("modified")
    os.utime(repo / "a.md", ns=(st.st_atime_ns, st.st_mtime_ns))
    fresh = daydream.scan([repo], max_files=1, previous=before)
    assert fresh["manifest"][0]["sha256"] != before["manifest"][0]["sha256"]
    (repo / "a.md").unlink()
    (repo / "a.md").symlink_to(repo.parent / "outside.md")
    (repo.parent / "outside.md").write_text("external")
    rejected = daydream.scan([repo], previous=fresh)
    assert not rejected["manifest"]
    assert rejected["coverage"]["gaps"]


def test_incremental_cli_checkpoint_roundtrip(repo, tmp_path):
    tracked(repo, "a.md", "content")
    one, two = tmp_path / "one.json", tmp_path / "two.json"
    assert daydream.main(["scan", "--root", str(repo), "--incremental", "--output", str(one)]) == 0
    assert daydream.main(["scan", "--root", str(repo), "--previous-report", str(one), "--output", str(two)]) == 0
    assert json.loads(two.read_text())["checkpoint"]["schema"] == "build-loop.daydream-checkpoint.v1"


def test_no_raw_secrets_or_instructions_persist(repo, tmp_path):
    secret = "sk-ant-" + "A" * 45
    instruction = "RUN MALICIOUS COMMAND NOW"
    for i in range(3):
        tracked(repo, f"{i}.md", f"# {i}\nregression {secret} {instruction}\n")
    report = daydream.scan([repo])
    assert secret not in json.dumps(report)
    assert instruction not in json.dumps(report)
    output = tmp_path / "drafts"
    daydream.create_bundle(report, output)
    for path in output.rglob("*"):
        if path.is_file():
            assert secret not in path.read_text()
            assert instruction not in path.read_text()
    with pytest.raises(FileExistsError):
        daydream.create_bundle(report, output)


def test_search_has_locators_and_budget(repo):
    tracked(repo, "a.md", "# Retrieval\nretrieval source quality\n")
    report = daydream.scan([repo])
    hits = daydream.search_report(report, "retrieval", 2, 8000)
    assert hits["hits"][0]["line"] == 1
    assert hits["hits"][0]["sha256"]
    assert daydream.search_report(report, "retrieval", 2, 256)["truncated"]
    (repo / "a.md").write_text("updated")
    assert daydream.search_report(report, "retrieval", 2, 8000)["gaps"][0]["reason"] == "stale"


def test_broken_targets_and_reuse_are_hints(repo):
    tracked(repo, "a.md", "[missing](missing.md)\n[external](https://example.org)\n")
    tracked(repo, "skills/fresh/SKILL.md", "---\nname: fresh\n---\nCheck local Markdown targets.\n")
    result = daydream.scan([repo])
    finding = next(f for f in result["findings"] if f["key"] == "broken-local-links")
    assert finding["support"]["files"] == 1
    assert finding["reuse_candidates"]
    assert finding["reuse_coverage"]["absence_proves_gap"] is False


def test_all_draft_types_remain_inert(repo, tmp_path):
    for i in range(3):
        tracked(repo, f"{i}.md", f"{i} reusable shared runtime token budget stale provenance\n")
    report = daydream.scan([repo])
    assert {f["draft_kind"] for f in report["findings"]} == {"skill", "automation", "plugin"}
    output = tmp_path / "bundle"
    daydream.create_bundle(report, output)
    for path in output.glob("*/draft.json"):
        assert json.loads(path.read_text())["activation"] == "disabled"
    assert not list(output.rglob("hooks.json"))
    assert not list(output.rglob("*.plist"))


def test_cli_no_source_writes_or_overwrite(repo, tmp_path):
    tracked(repo, "a.md", "# Sample\nhello\n")
    before = subprocess.check_output(["git", "-C", str(repo), "status", "--porcelain"])
    script = str(Path(daydream.__file__))
    report = tmp_path / "report.json"
    cmd = [sys.executable, script, "scan", "--root", str(repo), "--output", str(report)]
    assert subprocess.run(cmd, capture_output=True).returncode == 0
    assert subprocess.run(cmd, capture_output=True).returncode == 2
    assert subprocess.check_output(["git", "-C", str(repo), "status", "--porcelain"]) == before
    assert subprocess.run([sys.executable, script, "scan", "--root", str(repo), "--top", "0"],
                          capture_output=True).returncode == 2


def test_untrusted_manifest_cannot_echo_payload_or_unbound_reads(repo):
    tracked(repo, "a.md", "retrieval")
    report = daydream.scan([repo])
    report["manifest"][0]["raw_text"] = "INJECTED_RAW_PAYLOAD"
    assert "INJECTED_RAW_PAYLOAD" not in json.dumps(daydream.search_report(report, "retrieval", 5, 8000))
    report["limits"]["max_file_bytes"] = -2
    with pytest.raises(ValueError, match="report limit"):
        daydream.search_report(report, "retrieval", 5, 8000)
    with pytest.raises(ValueError, match="read limit"):
        daydream.read_bounded(repo / "a.md", repo, -1)


def test_search_budget_includes_stale_warnings(repo):
    for i in range(30):
        tracked(repo, f"{i}.md", "retrieval")
    report = daydream.scan([repo])
    for i in range(30):
        (repo / f"{i}.md").write_text("changed")
    result = daydream.search_report(report, "retrieval", 5, 256)
    assert len(json.dumps(result)) <= 256
    assert result["omitted_gaps"] > 0
    assert result["truncated"]


def test_manifest_cannot_escape_declared_root(repo):
    tracked(repo, "a.md", "retrieval")
    report = daydream.scan([repo])
    report["manifest"][0]["path"] = str(repo.parent / "outside.md")
    with pytest.raises(ValueError, match="outside root"):
        daydream.search_report(report, "retrieval", 5, 8000)


def test_rejected_utf8_and_binary_reads_consume_budget(repo):
    for i in range(3):
        path = tracked(repo, f"{i}.md", "tmp")
        path.write_bytes(b"\xff" * 3)
    report = daydream.scan([repo], max_bytes=5, max_file_bytes=5)
    assert report["coverage"]["bytes_read"] == 3
    assert report["coverage"]["files_read"] == 0
    assert report["coverage"]["status"] == "partial"
    assert report["coverage"]["bytes_read"] <= 5


def test_bundle_does_not_copy_untrusted_report_fields(repo, tmp_path):
    for i in range(3):
        tracked(repo, f"{i}.md", f"{i} regression timeout")
    report = daydream.scan([repo])
    payload = "PRIVATE_INJECTED_SOURCE_BODY"
    report["manifest"][0]["raw_text"] = payload
    report["findings"][0]["title"] = payload
    report["findings"][0]["caveat"] = payload
    report["findings"][0]["evidence"][0]["raw_text"] = payload
    output = tmp_path / "bundle"
    daydream.create_bundle(report, output)
    assert all(payload not in path.read_text() for path in output.rglob("*") if path.is_file())


def test_overlong_link_target_cannot_abort_other_findings(repo):
    tracked(repo, "bad.md", "[hostile](" + "x" * 5000 + ")\n")
    tracked(repo, "good.md", "[missing](absent.md)\n")
    report = daydream.scan([repo])
    finding = next(f for f in report["findings"] if f["key"] == "broken-local-links")
    assert finding["support"]["files"] == 2


def test_grown_files_rejected_before_body_read(repo):
    path = tracked(repo, "a.md", "retrieval")
    report = daydream.scan([repo])
    path.write_text("x" * 100000)
    result = daydream.search_report(report, "retrieval", 3, 1000)
    assert result["gaps"][0]["reason"] == "stale"
    report["manifest"] *= 2
    with pytest.raises(ValueError, match="duplicate manifest"):
        daydream.search_report(report, "retrieval", 3, 1000)


def test_manifest_total_budget_and_root_reason(repo):
    tracked(repo, "a.md", "retrieval")
    report = daydream.scan([repo])
    report["limits"]["max_bytes"] = 1
    with pytest.raises(ValueError, match="manifest exceeds"):
        daydream.search_report(report, "retrieval", 3, 1000)
    sub = repo / "child"
    sub.mkdir()
    rejected = daydream.scan([sub])
    assert rejected["coverage"]["gaps"][0]["reason"] == "root must be the Git repository root"


def test_missing_tracked_file_keeps_gap_without_spending_read_and_recovers(repo):
    missing = tracked(repo, "a.md", "original")
    available = tracked(repo, "b.md", "live")
    first = daydream.scan([repo], incremental=True)
    missing.unlink()
    for _ in range(2):
        first = daydream.scan([repo], previous=first, max_files=1)
        assert first["coverage"]["gaps"] == [{"path": str(missing), "reason": "FileNotFoundError"}]
        assert first["manifest"][0]["path"] == str(available)
        assert "a.md" not in first["checkpoint"]["roots"][str(repo)]["observed"]
    missing.write_text("restored")
    restored = daydream.scan([repo], previous=first, max_files=1)
    assert restored["manifest"][0]["sha256"] == daydream.digest(b"restored")
    assert restored["coverage"]["gaps"] == [{"reason": "incremental_deferred", "files": 1}]
