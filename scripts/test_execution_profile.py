# SPDX-FileCopyrightText: 2026 Tyrone Ross, Jr
# SPDX-License-Identifier: Apache-2.0
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).parent))
from execution_profile import profile


def test_host_specific_accounting_without_content():
    claude = {"type": "assistant", "message": {"content": [
        {"type": "tool_use", "id": i, "name": "Bash", "input": {"command": "export PRIVATE=value"}}
        for i in ["one", "two"]]}}
    neon = [{"event": "step_update", "step_update": {
        "state": state, "step_type": "tool", "step_index": 1, "tool_name": "read_file"}}
        for state in ["ACTIVE", "DONE", "DONE"]]
    codex = {"type": "response_item", "payload": {"type": "custom_tool_call",
             "name": "exec", "call_id": "one", "input": "PRIVATE"}}
    result = profile(map(json.dumps, [claude, claude, *neon, codex, codex, {"type": "event_msg"}]))
    assert result["counts"] == {"tool_calls": 4, "shell_calls": 2, "repeated_shell_text": 1,
                                "export_prefixes": 2, "read_calls": 1, "orchestration_calls": 1}
    assert "PRIVATE" not in json.dumps(result)


def test_missing_evidence_is_not_an_efficiency_win():
    assert profile(["{", "[]", "{}"]) == {"observed": False, "hosts": [], "counts": {"malformed": 2}, "host_receipt": {}}


def test_malformed_fields_do_not_hide_later_calls():
    rows = [
        {"type": "response_item", "payload": {"type": "function_call", "call_id": []}},
        {"event": "step_update", "step_update": {"state": "DONE", "conversation_id": {}}},
        {"type": "assistant", "message": {"content": [
            {"type": "tool_use", "id": {}, "name": "Read"},
            {"type": "tool_use", "id": "a", "name": "Bash", "input": {"command": "\ud800"}},
            {"type": "tool_use", "id": "b", "name": "Read"},
        ]}},
    ]
    assert profile(map(json.dumps, rows))["counts"] == {
        "malformed": 4, "shell_calls": 1, "read_calls": 1, "tool_calls": 2}


def test_final_usage_only_no_inferred_costs():
    final = {"event": "result", "result": {"duration_seconds": 1.2, "usage": {
        "input_tokens": 90, "cache_read_tokens": 42, "text": "PRIVATE"}}}
    result = profile([json.dumps(final)] * 2)
    assert result["host_receipt"] == {"duration_seconds": 1.2, "input_tokens": 90,
                                      "cache_read_tokens": 42}


def test_codex_cumulative_snapshots_are_never_summed_or_treated_as_final():
    def event(**totals):
        return {"type": "event_msg", "payload": {"type": "token_count", "info": {
            "total_token_usage": totals, "last_token_usage": {"input_tokens": 7}}}}

    latest = event(input_tokens=100, cached_input_tokens=90, output_tokens=20,
                   reasoning_output_tokens=3, total_tokens=120, private="PRIVATE")
    result = profile(map(json.dumps, [
        event(input_tokens=93, output_tokens=16), latest, latest,
        {"type": "event_msg", "payload": {"type": "token_count", "info": None}},
        event(input_tokens=True, output_tokens=-1), event(input_tokens=1),
    ]))
    assert result["codex_usage_snapshot"] == {
        "input_tokens": 100, "cached_input_tokens": 90, "output_tokens": 20,
        "reasoning_output_tokens": 3, "total_tokens": 120}
    assert result["hosts"] == ["codex"]
    assert result["host_receipt"] == {} and not result["observed"]
    assert "PRIVATE" not in json.dumps(result)
