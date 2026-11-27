import json

import pytest
import zstandard

from dsh_bench.compare_variants import session_metrics


def write_session(runs, rid, reasoning):
    session = runs / "_logs" / rid / "session" / "nested"
    session.mkdir(parents=True)
    event = {"type": "assistant/message", "data": {"message": {"content": [{"type": "reasoning", "text": reasoning}]}, "usage": {"outputTokens": 2}}}
    (session / "session.jsonl.zstd").write_bytes(zstandard.ZstdCompressor().compress((json.dumps(event) + "\n").encode()))


def test_uncertainty_counts_runs_and_distinct_tasks_with_repeats(tmp_path):
    (tmp_path / "_map.jsonl").write_text(
        '{"rid":"a","arm":"stable","task_id":"same","rep":0}\n'
        '{"rid":"b","arm":"stable","task_id":"same","rep":1}\n', encoding="utf-8"
    )
    write_session(tmp_path, "a", "There is no write tool declared")
    write_session(tmp_path, "b", "There is no write tool declared")
    metrics = session_metrics(tmp_path)["stable"]
    assert metrics["interface_uncertainty_runs"] == 2
    assert metrics["interface_uncertainty_task_count"] == 1


def test_missing_session_is_not_silently_zero_uncertainty(tmp_path):
    (tmp_path / "_map.jsonl").write_text('{"rid":"missing","arm":"stable","task_id":"t","rep":0}\n')
    with pytest.raises(ValueError, match="missing compressed session"):
        session_metrics(tmp_path)
