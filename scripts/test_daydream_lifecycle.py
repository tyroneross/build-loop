# SPDX-License-Identifier: Apache-2.0
import json
import pytest

import daydream_lifecycle as life


def draft(root, run, name, value):
    path = root / run / "drafts" / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value))
    return path


def test_history_is_explicit_and_idempotent(tmp_path):
    draft(tmp_path, "first", "p.json", {"status": "verified", "active": True})
    draft(tmp_path, "second", "extra.json", {"extends": "p"})
    draft(tmp_path, "third", "receipt.json", {"new_drafts": 0})
    assert life.report(tmp_path)["counts"] == {"draft": 1}
    source = tmp_path / "results.json"
    source.write_text(json.dumps({"before": {"failures": 3, "opportunities": 6, "tokens": 600},
                                  "after": {"failures": 1, "opportunities": 4, "tokens": 320},
                                  "cohort": "matched task", "token_method": "test"}))
    with pytest.raises(ValueError, match="transition"):
        life.record(tmp_path, "p", "verified", source)
    for stage in ["implemented", "adopted", "verified", "measured"]:
        for _ in range(2):
            life.record(tmp_path, "p", stage, source)
    row = life.report(tmp_path)["proposals"][0]
    assert len(row["history"]) == 4
    metrics = row["history"][-1]["comparison"]
    assert metrics["recurrence_rate"]["delta"] == -0.25
    assert metrics["tokens_per_opportunity"]["delta"] == -20
    draft(tmp_path, "fourth", "p.json", {"id": "p"})
    assert life.report(tmp_path)["proposals"][0]["drafts_changed"]
    life.record(tmp_path, "p", "rolled_back", source)
    assert life.report(tmp_path)["counts"] == {"rolled_back": 1}


@pytest.mark.parametrize("change", [{"opportunities": 0}, {"failures": True}, {"failures": 2},
                                     {"tokens": 3}, {"work_seconds": -1}])
def test_invalid_comparisons(change):
    arm = {"failures": 0, "opportunities": 1}
    with pytest.raises(ValueError):
        life.comparison({"cohort": "test", "before": arm, "after": {**arm, **change}})


def test_cli_rejects_symlinks_and_preserves_output(tmp_path):
    real = draft(tmp_path, "one", "foo/draft.json", {"finding_id": "foo"})
    (real.parent.parent / "link.json").symlink_to(real)
    output = tmp_path / "out.json"
    args = ["--root", str(tmp_path), "--output", str(output)]
    life.main(args)
    result = json.loads(output.read_text())
    assert len(result["gaps"]) == 1
    assert result["counts"] == {"draft": 1}
    assert output.stat().st_mode & 0o777 == 0o600
    with pytest.raises(SystemExit):
        life.main(args)
