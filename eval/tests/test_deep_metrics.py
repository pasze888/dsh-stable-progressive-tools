"""Focused synthetic-fixture tests for offline deep metrics."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
import zstandard

from dsh_bench_metrics.deep_metrics import (
    AuditAlignmentError,
    align_provider_reasoning,
    classify_nested_error,
    collect_deep_metrics,
    collect_dispatch_metrics,
    collect_reasoning_metrics,
    collect_request_diagnostics,
    collect_workspace_diffs,
    compare_deep_metrics,
    main,
    request_cost,
    scan_workspace,
    workspace_diff,
)

TASK = "task-a"


def _write_jsonl(path: Path, rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(chr(10).join(json.dumps(row) for row in rows) + chr(10), encoding="utf-8")


def _write_session(run_dir: Path, events: list[dict]) -> None:
    path = run_dir / "session" / "proj" / "session.v4.jsonl.zstd"
    path.parent.mkdir(parents=True, exist_ok=True)
    text = chr(10).join(json.dumps(event) for event in events) + chr(10)
    path.write_bytes(zstandard.ZstdCompressor().compress(text.encode()))


def _proxy(ts: float, *, cache_read: int, input_tokens: int, output_tokens: int, status: int = 200) -> dict:
    return {
        "ts": ts,
        "tag": "unused",
        "path": "/anthropic/v1/messages",
        "model": "fake-model",
        "sys_chars": 1000,
        "sys_sha256": "sys",
        "tools_sha256": "tools",
        "tools_len": 1,
        "search_tools": False,
        "describe_tools": False,
        "input_tokens": input_tokens,
        "output_tokens": output_tokens,
        "cache_read_input_tokens": cache_read,
        "cache_creation_input_tokens": 0,
        "status": status,
        "dur_s": 1.0,
    }


def _audit(ts: float, *, cache_read: int, input_tokens: int, output_tokens: int, reasoning: int | None, key: str) -> dict:
    details = {"text_tokens": output_tokens - (reasoning or 0)}
    if reasoning is not None:
        details["reasoning_tokens"] = reasoning
    usage = {
        "input_tokens": input_tokens + cache_read,
        "output_tokens": output_tokens,
        "total_tokens": input_tokens + cache_read + output_tokens,
        "prompt_tokens_details": {"cached_tokens": cache_read},
        "output_tokens_details": details,
    }
    return {
        "startTime": int(ts * 1000),
        "apikeyId": key,
        "modelRequestId": f"req-{ts}-{key}",
        "usage": json.dumps(usage),
        "originLog": {"usage": json.dumps(usage), "start_unix_timestamp": str(int(ts * 1000))},
    }


def _build_fixture(tmp_path: Path, *, audit: bool = True, failed_request: bool = False, audit_missing_run: bool = False) -> dict:
    bench = tmp_path / "bench"
    runs = tmp_path / "runs"
    initial = bench / "tasks" / TASK / "workspace"
    initial.mkdir(parents=True)
    (initial / "keep.txt").write_text("hello", encoding="utf-8")
    (initial / "remove.txt").write_text("bye", encoding="utf-8")
    (initial / "nested").mkdir()
    (initial / "nested" / "data.bin").write_bytes(bytes([0, 1, 2, 3]))

    final = runs / "_logs" / "r1" / "work"
    final.mkdir(parents=True)
    (final / "keep.txt").write_text("hello world", encoding="utf-8")
    (final / "added.txt").write_text("new", encoding="utf-8")
    (final / "nested").mkdir()
    (final / "nested" / "data.bin").write_bytes(bytes([0, 1, 2, 3]))
    (final / "__pycache__").mkdir()
    (final / "__pycache__" / "x.pyc").write_bytes(bytes([9, 9]))

    final_stable = runs / "_logs" / "r2" / "work"
    final_stable.mkdir(parents=True)
    (final_stable / "keep.txt").write_text("hello stable", encoding="utf-8")
    (final_stable / "added.txt").write_text("new stable", encoding="utf-8")
    (final_stable / "nested").mkdir()
    (final_stable / "nested" / "data.bin").write_bytes(bytes([0, 1, 2, 3]))

    _write_jsonl(runs / "_map.jsonl", [
        {"rid": "r1", "arm": "ptc", "task_id": TASK, "rep": 0, "ts": 1000.0},
        {"rid": "r2", "arm": "stable", "task_id": TASK, "rep": 0, "ts": 2000.0},
    ])
    _write_jsonl(runs / "results_ptc_r0.jsonl", [
        {"arm": "ptc", "task_id": TASK, "rep": 0, "rid": "r1", "pass": True, "status": "ok", "retried": 0},
    ])
    _write_jsonl(runs / "results_stable_r0.jsonl", [
        {"arm": "stable", "task_id": TASK, "rep": 0, "rid": "r2", "pass": True, "status": "ok", "retried": 0},
    ])

    p1 = _proxy(1000.0, cache_read=0, input_tokens=100, output_tokens=10)
    p2 = _proxy(1001.55, cache_read=50, input_tokens=20, output_tokens=5, status=500 if failed_request else 200)
    _write_jsonl(runs / "usage-ptc.jsonl", [{**p1, "tag": "r1"}, {**p2, "tag": "r1"}])
    s1 = _proxy(2000.0, cache_read=10, input_tokens=5, output_tokens=4)
    s2 = _proxy(2002.0, cache_read=60, input_tokens=8, output_tokens=6)
    _write_jsonl(runs / "usage-stable.jsonl", [{**s1, "tag": "r2"}, {**s2, "tag": "r2"}])

    if audit:
        a1 = _audit(1001.7, cache_read=0, input_tokens=100, output_tokens=10, reasoning=4, key="key-p")
        a2 = _audit(1001.0, cache_read=50, input_tokens=20, output_tokens=5, reasoning=None, key="key-p")
        # Deliberate provider-order reversal of the two near-concurrent requests.
        (runs / "audit-ptc-0.json").write_text(
            json.dumps({"totalCount": 2, "list": [a2, a1]}), encoding="utf-8"
        )
        sa1 = _audit(2001.0, cache_read=10, input_tokens=5, output_tokens=4, reasoning=1, key="key-s")
        sa2 = _audit(2002.5, cache_read=60, input_tokens=8, output_tokens=6, reasoning=2, key="key-s")

        (runs / "audit-stable-0.json").write_text(
            json.dumps({"totalCount": 2 if not audit_missing_run else 1, "list": [sa1] if audit_missing_run else [sa1, sa2]}),
            encoding="utf-8",
        )

    code = 'const fs = await import("node:fs"); fs.writeFileSync("added.txt", "x");'
    events = [
        {"type": "tool/call", "time": 1000500, "data": {"callId": "c1", "name": "run_code", "arguments": json.dumps({"code": code})}},
        {"type": "tool/ptc-dispatch-start", "time": 1000550, "data": {"rootCallId": "c1", "name": "read", "arguments": {"file_path": "keep.txt"}}},
        {"type": "tool/ptc-dispatch", "time": 1000600, "data": {"rootCallId": "c1", "name": "read", "isError": False, "content": [{"type": "text", "text": "ok"}]}},
        {"type": "tool/ptc-dispatch", "time": 1000700, "data": {"rootCallId": "c1", "name": "write", "arguments": {"file_path": "keep.txt"}, "isError": False, "content": [{"type": "text", "text": "written"}]}},
        {"type": "tool/ptc-dispatch", "time": 1000800, "data": {"rootCallId": "c1", "name": "bash", "arguments": {"command": "printf x > added.txt"}, "isError": False, "content": [{"type": "text", "text": "ok"}]}},
        {"type": "tool/ptc-dispatch", "time": 1000900, "data": {"rootCallId": "c1", "name": "bash", "arguments": {"command": "rm remove.txt"}, "isError": False, "content": [{"type": "text", "text": "ok"}]}},
        {"type": "tool/ptc-dispatch", "time": 1001000, "data": {"rootCallId": "c1", "name": "present", "isError": True, "content": [{"type": "text", "text": 'Error: invalid arguments: "files[0]" must be an object'}]}},
        {"type": "tool/ptc-dispatch", "time": 1001100, "data": {"rootCallId": "c1", "name": "read", "isError": True, "content": [{"type": "text", "text": 'Error: cannot read "x": not found'}]}},
        {"type": "tool/result", "time": 1001500, "data": {"message": {"role": "tool", "toolCallId": "c1", "isError": True, "content": [{"type": "text", "text": "Error: code run failed (exception): ReferenceError: require is not defined"}]}}},
        {"type": "tool/ptc-dispatch", "time": 1001600, "data": {"rootCallId": "c1", "name": "read", "isError": False, "content": [{"type": "text", "text": "recovered"}]}},
        {"type": "assistant/message", "data": {"message": {"role": "assistant", "content": [
            {"type": "reasoning", "text": "think"},
            {"type": "tool-call", "name": "run_code", "arguments": '{"code":"x"}'},
            {"type": "text", "text": "visible"},
        ]}}},
    ]
    _write_session(runs / "_logs" / "r1", events)

    stable_events = [
        {"type": "tool/call", "time": 2000500, "data": {"callId": "c2", "name": "run_code", "arguments": json.dumps({"code": 'console.log(1)'})}},
        {"type": "tool/ptc-dispatch", "time": 2000600, "data": {"rootCallId": "c2", "name": "write", "arguments": {"file_path": "keep.txt"}, "isError": False, "content": [{"type": "text", "text": "ok"}]}},
        {"type": "tool/result", "time": 2000700, "data": {"message": {"role": "tool", "toolCallId": "c2", "isError": False, "content": [{"type": "text", "text": "1"}]}}},
        {"type": "assistant/message", "data": {"message": {"role": "assistant", "content": [
            {"type": "reasoning", "text": "stable think"},
            {"type": "text", "text": "done"},
        ]}}},
    ]
    _write_session(runs / "_logs" / "r2", stable_events)
    return {"runs": runs, "bench": bench}


# ---------------------------------------------------------------------------
# Workspace diff
# ---------------------------------------------------------------------------


def test_workspace_diff_exact_paths_and_bytes(tmp_path: Path) -> None:
    fixture = _build_fixture(tmp_path)
    diff = workspace_diff(
        fixture["bench"] / "tasks" / TASK / "workspace",
        fixture["runs"] / "_logs" / "r1" / "work",
    )
    assert diff["status"] == "ok"
    assert diff["replay_performed"] is False
    assert diff["counts"] == {"added": 2, "modified": 1, "deleted": 1, "changed": 4}
    assert diff["content_bytes"]["added"] == len("new".encode()) + 2
    assert diff["content_bytes"]["deleted"] == 3
    assert diff["content_bytes"]["modified_before"] == 5
    assert diff["content_bytes"]["modified_after"] == 11
    assert diff["content_bytes"]["modified_abs_size_delta"] == 6
    assert diff["generated_artifact_files"] == ["__pycache__/x.pyc"]
    by_path = {item["path"]: item for item in diff["changes"]}
    assert by_path["added.txt"]["change"] == "added"
    assert by_path["remove.txt"]["change"] == "deleted"
    assert by_path["keep.txt"]["change"] == "modified"
    assert by_path["keep.txt"]["sha256_before"] != by_path["keep.txt"]["sha256_after"]


def test_workspace_diff_does_not_execute_shell_metacharacters(tmp_path: Path) -> None:
    initial = tmp_path / "initial"
    final = tmp_path / "final"
    initial.mkdir()
    final.mkdir()
    name = "$(touch PWNED).txt"
    (initial / name).write_text("safe", encoding="utf-8")
    (final / name).write_text("safe", encoding="utf-8")
    workspace_diff(initial, final)
    assert not (tmp_path / "PWNED").exists()


def test_workspace_diff_missing_side_fails(tmp_path: Path) -> None:
    with pytest.raises(FileNotFoundError):
        workspace_diff(tmp_path / "missing", tmp_path)


# ---------------------------------------------------------------------------
# Dispatch classification and all-tool denominator
# ---------------------------------------------------------------------------


def test_dispatch_error_classification_explicit_content() -> None:
    assert classify_nested_error(None, False) == "ok"
    assert classify_nested_error(None, None) == "unclassified"
    assert classify_nested_error('Error: invalid arguments: "files[0]" must be an object', True) == "parameter_validation"
    assert classify_nested_error("Error: validation failed: expected string, received number", True) == "parameter_validation"
    assert classify_nested_error('Error: cannot read "/x": not found', True) == "runtime_tool"
    assert classify_nested_error("Error: TOOL_SCHEMA_CHANGED retry describe", True) == "interface"
    assert classify_nested_error("Error: upstream 502", True) == "runtime_tool"


def test_all_tool_dispatch_metrics_not_write_edit_only(tmp_path: Path) -> None:
    fixture = _build_fixture(tmp_path)
    report = collect_dispatch_metrics(fixture["runs"])
    nested = report["arms"]["ptc"]["nested"]
    assert nested["completed"] == 7
    assert nested["parameter_errors"] == 1
    assert nested["runtime_tool_errors"] == 1
    assert nested["parameter_error_rate"] == pytest.approx(1 / 7)
    assert nested["dispatch_error_rate"] == pytest.approx(2 / 7)
    assert nested["by_tool"]["bash"]["total"] == 2
    assert nested["by_tool"]["present"]["parameter_validation"] == 1
    assert nested["by_tool"]["present"]["parameter_error_rate"] == 1.0
    assert nested["by_tool"]["read"]["runtime_tool"] == 1
    assert nested["by_tool"]["read"]["parameter_error_rate"] == 0.0
    assert nested["by_tool"]["read"]["error_rate"] == pytest.approx(1 / 3)
    outer = report["arms"]["ptc"]["outer_run_code"]
    assert outer["calls"] == 1
    assert outer["code_errors"] == 1
    assert outer["code_error_rate"] == 1.0


# ---------------------------------------------------------------------------
# Audit alignment and reasoning tokens
# ---------------------------------------------------------------------------


def _audit_pair():
    proxy = [
        {"ts": 1000.0, "input_tokens": 100, "output_tokens": 10, "cache_read_input_tokens": 0, "cache_creation_input_tokens": 0},
        {"ts": 1002.0, "input_tokens": 20, "output_tokens": 5, "cache_read_input_tokens": 50, "cache_creation_input_tokens": 0},
    ]
    a1 = _audit(1003.0, cache_read=0, input_tokens=100, output_tokens=10, reasoning=4, key="k")
    a2 = _audit(1001.5, cache_read=50, input_tokens=20, output_tokens=5, reasoning=None, key="k")
    return proxy, [a2, a1]


def test_audit_alignment_handles_concurrent_order_and_reasoning() -> None:
    proxy, audit = _audit_pair()
    result = align_provider_reasoning(proxy, audit, include_requests=True)
    assert result["alignment"] == "stable_greedy_reorder"
    assert result["order_repairs"] == 2
    assert result["requests"] == 2
    assert result["output_tokens"] == 15
    assert result["reasoning_tokens"] == 4
    assert result["other_output_tokens"] == 11
    assert result["reasoning_reported_requests"] == 1
    assert result["reasoning_missing_requests"] == 1
    assert result["reasoning_tokens_complete"] is False
    assert result["reasoning_tokens_lower_bound"] is True
    assert result["reasoning_upper_bound_tokens"] == 15
    assert result["input_tokens"] == 170
    assert result["cache_read_input_tokens"] == 50


def test_audit_alignment_fails_on_count_mismatch() -> None:
    proxy, audit = _audit_pair()
    with pytest.raises(AuditAlignmentError, match="count mismatch"):
        align_provider_reasoning(proxy, audit[:1])


def test_audit_alignment_fails_on_token_mismatch() -> None:
    proxy, audit = _audit_pair()
    broken = [audit[0], {**audit[1], "usage": json.dumps({
        "input_tokens": 999,
        "output_tokens": 5,
        "prompt_tokens_details": {"cached_tokens": 50},
    })}]
    with pytest.raises(AuditAlignmentError, match="no audit row matches"):
        align_provider_reasoning(proxy, broken)


def test_audit_alignment_rejects_reasoning_above_output() -> None:
    proxy = [{"ts": 1000.0, "input_tokens": 1, "output_tokens": 2, "cache_read_input_tokens": 0, "cache_creation_input_tokens": 0}]
    audit = [_audit(1001.0, cache_read=0, input_tokens=1, output_tokens=2, reasoning=99, key="k")]
    with pytest.raises(AuditAlignmentError, match="exceeds output_tokens"):
        align_provider_reasoning(proxy, audit)


def test_missing_audit_is_unavailable_not_zero(tmp_path: Path) -> None:
    fixture = _build_fixture(tmp_path, audit=False)
    report = collect_deep_metrics(fixture["runs"], bench_dir=fixture["bench"])
    assert report["reasoning_audit"]["status"] == "partial"
    assert report["arms"]["ptc"]["reasoning"]["status"] == "unavailable"
    assert "reasoning_tokens" not in report["arms"]["ptc"]["reasoning"]
    assert report["arms"]["ptc"]["reasoning"]["reasoning_chars"] > 0


def test_audit_partial_run_fails_closed(tmp_path: Path) -> None:
    fixture = _build_fixture(tmp_path, audit_missing_run=True)
    report = collect_deep_metrics(fixture["runs"], bench_dir=fixture["bench"])
    assert report["reasoning_audit"]["arms"]["stable"]["status"] == "failed_closed"
    assert "audit rows" in report["reasoning_audit"]["arms"]["stable"]["reason"]
    assert report["arms"]["stable"]["reasoning"]["status"] == "failed_closed"


# ---------------------------------------------------------------------------
# Costs, cold/warm, retry diagnostics
# ---------------------------------------------------------------------------


def test_request_cost_components_and_failed_request_proxy() -> None:
    row = _proxy(1000.0, cache_read=100, input_tokens=10, output_tokens=5)
    parts = request_cost(row)
    assert parts is not None
    assert parts["cache_hit"] == pytest.approx(100 * 0.04 / 1_000_000)
    assert parts["cache_miss"] == pytest.approx(10 * 2.0 / 1_000_000)
    assert parts["output"] == pytest.approx(5 * 8.0 / 1_000_000)


def test_cold_warm_and_retry_recovery(tmp_path: Path) -> None:
    fixture = _build_fixture(tmp_path)
    report = collect_deep_metrics(fixture["runs"], bench_dir=fixture["bench"])
    ptc_first = report["arms"]["ptc"]["usage"]["first_request"]
    stable_first = report["arms"]["stable"]["usage"]["first_request"]
    assert ptc_first["cold_runs"] == 1
    assert ptc_first["cold_start_premium_cny"] == pytest.approx(100 * 1.96 / 1_000_000)
    assert stable_first["cold_runs"] == 0
    assert stable_first["cold_start_premium_cny"] == 0.0
    assert stable_first["first_request_uncached_premium_cny"] == pytest.approx(5 * 1.96 / 1_000_000)
    recovery = report["arms"]["ptc"]["usage"]["retry_recovery"]
    assert recovery["provider_retry_statuses"] == {"none_observed": 1}
    assert recovery["reported_provider_retries"] == 0
    assert recovery["tool_error_recovery_output_tokens"] == 5
    assert recovery["tool_error_recovery_output_cost_cny"] == pytest.approx(5 * 8.0 / 1_000_000)


def test_failed_proxy_request_becomes_retry_cost_proxy(tmp_path: Path) -> None:
    fixture = _build_fixture(tmp_path, failed_request=True)
    report = collect_deep_metrics(fixture["runs"], bench_dir=fixture["bench"])
    recovery = report["arms"]["ptc"]["usage"]["retry_recovery"]
    assert recovery["provider_retry_statuses"] == {"proxy_non_200": 1}
    assert recovery["tool_error_recovery_output_tokens"] == 5
    run_r1 = next(run for run in report["runs"] if run["rid"] == "r1")
    assert run_r1["retry_recovery"]["provider_retry"]["output_cost"] == pytest.approx(5 * 8.0 / 1_000_000)


def test_retry_reported_without_failed_record_is_unavailable(tmp_path: Path) -> None:
    fixture = _build_fixture(tmp_path)
    results = fixture["runs"] / "results_ptc_r0.jsonl"
    row = json.loads(results.read_text(encoding="utf-8").strip())
    row["retried"] = 2
    results.write_text(json.dumps(row) + chr(10), encoding="utf-8")
    report = collect_deep_metrics(fixture["runs"], bench_dir=fixture["bench"])
    provider = report["runs"][0]["retry_recovery"]["provider_retry"]
    assert provider["status"] == "unavailable"
    assert "output_cost" not in provider


# ---------------------------------------------------------------------------
# Channel attribution and character metrics
# ---------------------------------------------------------------------------


def test_channel_attribution_is_labelled_and_covers_examples(tmp_path: Path) -> None:
    fixture = _build_fixture(tmp_path)
    report = collect_deep_metrics(fixture["runs"], bench_dir=fixture["bench"])
    channels = next(run for run in report["runs"] if run["rid"] == "r1")["workspace"]["channels"]
    assert channels["method"] == "heuristic-textual-no-replay"
    assert channels["replay_performed"] is False
    assert channels["write_edit_dispatches"] == 1
    assert channels["bash_mutation_candidates"] == 2
    assert channels["direct_fs_program_candidates"] == 1
    assert channels["by_channel"]["write_edit"] == 1
    assert channels["by_channel"]["bash"] == 2
    assert channels["by_channel"]["direct_fs"] == 1
    assert channels["unattributed_files"] == ["__pycache__/x.pyc"]


def test_character_metrics_and_reasoning_chars() -> None:
    events = [
        {"type": "assistant/message", "data": {"message": {"content": [
            {"type": "reasoning", "text": "abc"},
            {"type": "tool-call", "arguments": "1234"},
            {"type": "text", "text": "xy"},
        ]}}},
        {"type": "tool/call", "data": {}},
    ]
    from dsh_bench_metrics.deep_metrics import _character_metrics_for_events

    metrics = _character_metrics_for_events(events)
    assert metrics == {
        "status": "ok",
        "reasoning_chars": 3,
        "visible_text_chars": 2,
        "tool_argument_chars": 4,
        "reasoning_blocks": 1,
        "assistant_messages": 1,
        "tool_calls": 1,
    }


def test_empty_audit_alignment_fails_closed() -> None:
    with pytest.raises(AuditAlignmentError, match="no proxy records"):
        align_provider_reasoning([], [])


def test_missing_usage_does_not_crash_recovery(tmp_path: Path) -> None:
    fixture = _build_fixture(tmp_path)
    (fixture["runs"] / "usage-ptc.jsonl").unlink()
    report = collect_deep_metrics(fixture["runs"], bench_dir=fixture["bench"])
    run_r1 = next(run for run in report["runs"] if run["rid"] == "r1")
    assert run_r1["usage"]["status"] == "unavailable"
    assert run_r1["retry_recovery"]["tool_error_recovery"]["status"] == "unavailable"
    assert report["data_quality"]["usage"] == "partial"


def test_public_section_entry_points(tmp_path: Path) -> None:
    fixture = _build_fixture(tmp_path)
    workspace = collect_workspace_diffs(fixture["runs"], fixture["bench"])
    requests = collect_request_diagnostics(fixture["runs"])
    reasoning = collect_reasoning_metrics(fixture["runs"])
    assert workspace["status"] == "ok"
    assert workspace["arms"]["ptc"]["changed_files"] == 4
    assert requests["arms"]["ptc"]["cost"]["status"] == "ok"
    assert requests["arms"]["ptc"]["first_request"]["cold_runs"] == 1
    assert reasoning["arms"]["ptc"]["status"] == "ok"
    assert reasoning["arms"]["ptc"]["reasoning_tokens"] == 4


# ---------------------------------------------------------------------------
# Integration, tasks, comparison, CLI
# ---------------------------------------------------------------------------


def test_collect_deep_metrics_end_to_end(tmp_path: Path) -> None:
    fixture = _build_fixture(tmp_path)
    report = collect_deep_metrics(fixture["runs"], bench_dir=fixture["bench"])
    assert report["schema_version"] == "deep-metrics/1"
    assert report["data_quality"] == {
        "workspace": "ok",
        "dispatches": "ok",
        "usage": "ok",
        "reasoning": "ok",
        "sessions": "ok",
    }
    assert report["arms"]["ptc"]["pass_rate"] == 1.0
    assert report["arms"]["ptc"]["usage"]["cost"]["total_cny"] == pytest.approx(
        (0 * 0.04 + 100 * 2.0 + 10 * 8.0 + 50 * 0.04 + 20 * 2.0 + 5 * 8.0) / 1_000_000
    )
    assert report["arms"]["ptc"]["workspace"]["added_files"] == 2
    assert report["arms"]["ptc"]["workspace"]["modified_files"] == 1
    assert report["arms"]["ptc"]["workspace"]["deleted_files"] == 1
    assert report["arms"]["ptc"]["reasoning"]["reasoning_tokens"] == 4
    assert report["arms"]["ptc"]["reasoning"]["other_output_tokens"] == 11
    assert report["arms"]["ptc"]["reasoning"]["reasoning_chars"] == len("think")
    assert report["arms"]["ptc"]["reasoning"]["order_repairs"] == 2
    run_r1 = next(run for run in report["runs"] if run["rid"] == "r1")
    assert run_r1["reasoning"]["alignment"] == "stable_greedy_reorder"
    assert report["reasoning_audit"]["arms"]["ptc"]["input_tokens"] == 170
    assert report["reasoning_audit"]["arms"]["ptc"]["cache_read_input_tokens"] == 50
    assert report["reasoning_audit"]["arms"]["ptc"]["output_tokens"] == 15
    assert report["discovery_exposure"]["status"] == "unavailable"
    tasks = {(item["task"], item["arm"]) for item in report["tasks"]}
    assert tasks == {(TASK, "ptc"), (TASK, "stable")}


def test_compare_original_and_eager(tmp_path: Path) -> None:
    original = _build_fixture(tmp_path / "original")["runs"]
    eager = _build_fixture(tmp_path / "eager")["runs"]
    result = compare_deep_metrics(original, eager, bench_dir=tmp_path / "original" / "bench")
    assert result["comparison"]["status"] == "ok"
    assert len(result["comparison"]["tasks"]) == 2
    assert result["comparison"]["arms"]["ptc"]["cost_cny_delta"] == pytest.approx(0.0)
    assert result["comparison"]["arms"]["ptc"]["requests_delta"] == 0


def test_cli_runs_and_compare(tmp_path: Path) -> None:
    fixture = _build_fixture(tmp_path)
    out = tmp_path / "report.json"
    assert main([
        "runs", str(fixture["runs"]), "--bench-dir", str(fixture["bench"]), "--out", str(out),
    ]) == 0
    report = json.loads(out.read_text(encoding="utf-8"))
    assert report["schema_version"] == "deep-metrics/1"

    compare_out = tmp_path / "compare.json"
    assert main([
        "compare", str(fixture["runs"]), str(fixture["runs"]),
        "--bench-dir", str(fixture["bench"]), "--out", str(compare_out),
    ]) == 0
    compared = json.loads(compare_out.read_text(encoding="utf-8"))
    assert compared["comparison"]["status"] == "ok"


def test_cli_failure_is_nonzero(tmp_path: Path, capsys) -> None:
    code = main(["runs", str(tmp_path / "missing")])
    captured = capsys.readouterr()
    assert code == 2
    assert "run directory not found" in captured.err


def test_scan_workspace_includes_symlink_without_following(tmp_path: Path) -> None:
    root = tmp_path / "tree"
    root.mkdir()
    outside = tmp_path / "outside"
    outside.write_text("secret", encoding="utf-8")
    (root / "link").symlink_to(outside)
    scanned = scan_workspace(root)
    assert scanned["link"]["kind"] == "symlink"
    assert scanned["link"]["bytes"] == 0
    assert "secret" not in json.dumps(scanned)
