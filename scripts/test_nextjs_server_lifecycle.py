# SPDX-FileCopyrightText: 2026 Tyrone Ross, Jr <46267523+tyroneross@users.noreply.github.com>
# SPDX-License-Identifier: Apache-2.0
"""Ownership boundaries for Next.js route probes."""
import os
from unittest.mock import Mock

import pytest

from runtime_smoke_adapters import nextjs


@pytest.mark.skipif(os.name != "posix", reason="Next dev server discovery uses POSIX process identity")
def test_lock_requires_matching_checkout_and_listener(tmp_path, monkeypatch):
    lock = tmp_path / ".next/dev/lock"
    lock.parent.mkdir(parents=True)
    lock.write_text('{"pid":123,"port":4321}')
    inspect = Mock()
    monkeypatch.setattr(nextjs.subprocess, "check_output", inspect)
    for cwd, listener, expected in [
        (tmp_path.parent, 4321, None),
        (tmp_path, 1234, None),
        (tmp_path, 4321, (123, 4321)),
    ]:
        inspect.side_effect = ["next-server (v16)", f"n{cwd.resolve()}", f"n127.0.0.1:{listener}"]
        assert nextjs._existing_server(tmp_path, ["app/page.js"]) == expected


def test_probe_error_closes_only_owned_server(tmp_path, monkeypatch):
    (tmp_path / "package.json").write_text('{"dependencies":{"next":"16"}}')
    spawn, stop = Mock(), Mock()
    monkeypatch.setattr(nextjs.subprocess, "Popen", spawn)
    monkeypatch.setattr(nextjs, "_stop_owned", stop)
    monkeypatch.setattr(nextjs, "_wait_for_server", Mock(return_value=True))
    monkeypatch.setattr(nextjs, "_check_route", Mock(side_effect=OSError("probe failed")))
    for existing in [(123, 4321), None]:
        monkeypatch.setattr(nextjs, "_existing_server", Mock(return_value=existing))
        result = nextjs.run(["app/page.js"], tmp_path)
        assert result["status"] == "fail" and "probe failed" in result["reason"]
        if existing:
            spawn.assert_not_called()
            stop.assert_not_called()
        else:
            stop.assert_called_once_with(spawn.return_value)
