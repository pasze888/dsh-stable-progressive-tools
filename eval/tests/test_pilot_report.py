import json
from pathlib import Path

import pytest

from dsh_bench.report import build_report


def write_jsonl(path: Path, rows):
    path.write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")


def test_pilot_report_reconciles_runs_usage_and_prefixes(tmp_path):
    runs = tmp_path / "runs"
    runs.mkdir()
    write_jsonl(runs / "results_ptc.jsonl", [
        {"arm": "ptc", "task_id": "a", "rep": 0, "rid": "r1", "pass": True, "isolation": "env"},
    ])
    write_jsonl(runs / "results_stable.jsonl", [
        {"arm": "stable", "task_id": "a", "rep": 0, "rid": "r1", "pass": True, "isolation": "env"},
    ])
    write_jsonl(runs / "usage-ptc.jsonl", [
        {"tag": "r1", "seq": 1, "path": "/anthropic/v1/messages", "tools_len": 1, "sys_sha256": "sp", "tools_sha256": "tp", "sys_chars": 1000, "search_tools": False, "describe_tools": False, "input_tokens": 100, "output_tokens": 10},
        {"tag": "r1", "seq": 2, "path": "/anthropic/v1/messages", "tools_len": 1, "sys_sha256": "sp", "tools_sha256": "tp", "sys_chars": 1000, "search_tools": False, "describe_tools": False, "input_tokens": 100, "output_tokens": 10},
    ])
    write_jsonl(runs / "usage-stable.jsonl", [
        {"tag": "r1", "seq": 1, "path": "/anthropic/v1/messages", "tools_len": 1, "sys_sha256": "ss", "tools_sha256": "ts", "sys_chars": 400, "search_tools": True, "describe_tools": True, "input_tokens": 50, "output_tokens": 10},
        {"tag": "r1", "seq": 2, "path": "/anthropic/v1/messages", "tools_len": 1, "sys_sha256": "ss", "tools_sha256": "ts", "sys_chars": 400, "search_tools": True, "describe_tools": True, "input_tokens": 50, "output_tokens": 10},
    ])
    report = build_report(runs, resamples=100)
    assert report["statistics"]["task_count"] == 1
    assert report["statistics"]["stable_cost_total"] < report["statistics"]["ptc_cost_total"]
    assert report["prefix_stability"]["passes"] is True
    assert report["request_preflight"]["passed"] is True
    assert report["isolation"] == "env"
    assert report["isolation_strength"] == "soft"
    with (runs / "usage-ptc.jsonl").open("a", encoding="utf-8") as stream:
        stream.write(json.dumps({"tag": "orphan", "tools_len": 1}) + "\n")
    with pytest.raises(ValueError, match="orphan"):
        build_report(runs, resamples=100)
