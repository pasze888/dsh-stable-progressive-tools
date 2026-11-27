import json

from dsh_bench.runner import interleaved_schedule, materialize_config


def test_schedule_alternates_ab_ba_for_every_assigned_task():
    schedule = interleaved_schedule(["a", "b"], [0, 1])
    assert [(row["task_id"], row["rep"], row["order"]) for row in schedule] == [
        ("a", 0, ["ptc", "stable"]),
        ("a", 1, ["stable", "ptc"]),
        ("b", 0, ["stable", "ptc"]),
        ("b", 1, ["ptc", "stable"]),
    ]


def test_materialized_config_uses_external_bench_and_explicit_soft_isolation(tmp_path):
    template = tmp_path / "config.template.json"
    template.write_text(json.dumps({
        "arms": {"ptc": {"patches": ["${EVAL_DIR}/dsh-bench/presets/ptc.yml"]}},
        "isolation": "env",
    }))
    bench = tmp_path / "external" / "dsh-bench"
    (bench / "bench").mkdir(parents=True)
    (bench / "tasks").mkdir()
    (bench / "bench" / "run_bench.py").write_text("")
    result = materialize_config(template, bench)
    assert result["arms"]["ptc"]["patches"][0].endswith("/eval/dsh-bench/presets/ptc.yml")
    assert result["dsh_bench_dir"] == str(bench)
    assert result["isolation"] == "env"
    assert result["isolation_strength"] == "soft"
