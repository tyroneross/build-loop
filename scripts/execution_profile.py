#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Tyrone Ross, Jr
# SPDX-License-Identifier: Apache-2.0
# capability:
#   purpose: Measure execution efficiency from local host transcripts.
#   application: optimization
#   status: active
"""Measure one explicit local JSONL trace. Never echo commands, paths or messages."""
import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path
import re

SHELL = {"Bash", "run_command", "exec_command", "run_shell_command"}
READ = {"Read", "read_file", "view_file", "read_many_files"}
WAITS = {"wait", "wait_agent", "write_stdin", "command_status", "TaskOutput"}
CODEX_TOTALS = ("input_tokens", "cached_input_tokens", "cache_write_input_tokens",
                "output_tokens", "reasoning_output_tokens", "total_tokens")


def profile(lines):
    seen, fingerprints = set(), set()
    measures = Counter()
    hosts = set()
    usage = {}
    codex_snapshot = {}

    def skip_call(*key):
        if any(isinstance(part, (dict, list)) for part in key):
            measures["malformed"] += 1
            return True
        if key[-1] is None or key[-1] == "":
            return False
        if key in seen:
            return True
        seen.add(key)
        return False

    for line in lines:
        try:
            row = json.loads(line)
        except (ValueError, UnicodeError):
            measures["malformed"] += 1
            continue
        if not isinstance(row, dict):
            measures["malformed"] += 1
            continue
        # Codex repeats cumulative snapshots, including during an active turn.
        # Keep one complete input/output pair, never a sum of events or deltas.
        if row.get("type") == "event_msg":
            event = row.get("payload")
            if isinstance(event, dict) and event.get("type") == "token_count":
                info = event.get("info")
                totals = info.get("total_token_usage") if isinstance(info, dict) else None
                if isinstance(totals, dict):
                    fields = {k: totals[k] for k in CODEX_TOTALS
                              if type(totals.get(k)) is int and totals[k] >= 0}
                    if "input_tokens" in fields and "output_tokens" in fields:
                        codex_snapshot = fields
                        hosts.add("codex")
            continue
        # Read final host totals once. Streaming deltas and cached input
        # use different accounting rules across vendors.
        if row.get("type") == "result" or row.get("event") == "result":
            receipt = row if row.get("type") == "result" else row.get("result")
            if isinstance(receipt, dict) and isinstance(receipt.get("usage"), dict):
                usage = {k: v for k, v in receipt["usage"].items()
                         if k in ("input_tokens", "output_tokens", "cache_read_tokens",
                                  "cache_creation_input_tokens", "cache_read_input_tokens")
                         and type(v) is int and v >= 0}
                for k in ("duration_ms", "duration_seconds", "num_turns"):
                    value = receipt.get(k)
                    if type(value) in (float, int) and 0 <= value < float("inf"):
                        usage[k] = value
            continue
        calls = []
        if row.get("event") == "step_update":
            step = row.get("step_update")
            if not isinstance(step, dict) or step.get("state") != "DONE":
                continue
            host = "antigravity"
            if skip_call(host, step.get("conversation_id"), step.get("step_index")):
                continue
            if step.get("step_type") == "agent_response":
                measures["response_steps"] += 1
            if step.get("step_type") == "tool":
                info = step.get("tool_info")
                calls.append((step.get("tool_name"), info.get("parameters") if isinstance(info, dict) else None))
        elif row.get("type") == "assistant" and isinstance(row.get("message"), dict):
            host = "claude"
            blocks = row["message"].get("content")
            for block in blocks if isinstance(blocks, list) else []:
                if isinstance(block, dict) and block.get("type") == "tool_use":
                    if skip_call(host, block.get("id")):
                        continue
                    calls.append((block.get("name"), block.get("input")))
        elif row.get("type") == "response_item" and isinstance(row.get("payload"), dict):
            host = "codex"
            item = row["payload"]
            if item.get("type") in ("custom_tool_call", "function_call"):
                if skip_call(host, item.get("call_id")):
                    continue
                args = item.get("arguments", item.get("input"))
                if isinstance(args, str) and item.get("name") == "exec_command":
                    try:
                        args = json.loads(args)
                    except ValueError:
                        measures["malformed"] += 1
                calls.append((item.get("name"), args))
        else:
            continue
        hosts.add(host)
        for name, args in calls:
            if not isinstance(name, str):
                measures["malformed"] += 1
                continue
            measures["tool_calls"] += 1
            if name == "exec":
                # One host orchestration request may include several shell commands.
                measures["orchestration_calls"] += 1
            if name in WAITS:
                measures["wait_calls"] += 1
            if name in READ:
                measures["read_calls"] += 1
            if name in SHELL:
                measures["shell_calls"] += 1
                if not isinstance(args, dict):
                    continue
                command = args.get("command") or args.get("CommandLine") or args.get("cmd")
                if not isinstance(command, str):
                    continue
                try:
                    digest = hashlib.sha256(command.encode()).digest()
                except UnicodeEncodeError:
                    measures["malformed"] += 1
                    continue
                if digest in fingerprints:
                    measures["repeated_shell_text"] += 1
                fingerprints.add(digest)
                if re.match(r"^\s*export\s+\w+=", command):
                    measures["export_prefixes"] += 1
    result = {"hosts": sorted(hosts), "observed": bool(measures["tool_calls"]),
              "counts": dict(measures), "host_receipt": usage}
    if codex_snapshot:
        result["codex_usage_snapshot"] = codex_snapshot
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("trace", type=Path)
    args = parser.parse_args()
    if not args.trace.is_file():
        parser.error("provide a local JSONL trace")
    with args.trace.open("rb") as trace:
        result = profile(trace)
    print(json.dumps(result, sort_keys=True))
    raise SystemExit(0 if result["observed"] else 1)
