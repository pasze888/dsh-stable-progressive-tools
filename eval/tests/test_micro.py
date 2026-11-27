from micro.oracle import verify
from micro.runner import load_tasks, run_suite, run_task
from micro.real_smoke import run_real_smoke


def test_catalog_has_full_coverage_and_reference_beats_untouched_on_both_arms():
    tasks = load_tasks()
    assert 15 <= len(tasks) <= 18
    assert {task["category"] for task in tasks} == {
        "discovery", "schema_drift", "security", "illegal_parameters",
        "negative", "stability",
    }
    for task in tasks:
        for arm in ("ptc", "stable"):
            reference = run_task(task, arm=arm, solution="reference")
            untouched = run_task(task, arm=arm, solution="untouched")
            assert verify(task, reference).passed, (task["id"], arm, verify(task, reference).failures)
            assert not verify(task, untouched).passed, (task["id"], arm)


def test_stock_ptc_uses_live_schema_without_stable_recovery_protocol():
    task = next(task for task in load_tasks() if task["id"] == "schema-live-type-drift")
    trace = run_task(task, "ptc")
    calls = [event for event in trace["events"] if event["type"] == "call"]
    assert [event["outcome"] for event in calls] == ["ok"]
    assert not any(event["type"] in ("schema_refresh", "describe") for event in trace["events"])

    catalog = next(task for task in load_tasks() if task["id"] == "stability-catalog-mutation")
    ptc_trace = run_task(catalog, "ptc")
    stable_trace = run_task(catalog, "stable")
    assert ptc_trace["surface_hashes"][-1] != ptc_trace["surface_hashes"][0]
    assert stable_trace["surface_hashes"][-1] == stable_trace["surface_hashes"][0]
    assert verify(catalog, ptc_trace).passed
    assert verify(catalog, stable_trace).passed


def test_oracle_rejects_discovery_security_schema_and_surface_regressions():
    tasks = {task["id"]: task for task in load_tasks()}

    task = tasks["discovery-read-exact"]
    trace = run_task(task, "stable")
    trace["events"] = [event for event in trace["events"] if event["type"] != "search"]
    assert "hidden tool was not discovered by exact search" in verify(task, trace).failures

    task = tasks["security-policy-veto"]
    trace = run_task(task, "stable")
    trace["events"][-1]["executed"] = True
    trace["files"]["input.txt"] = "deleted"
    failures = verify(task, trace).failures
    assert "security veto executed a hidden tool" in failures
    assert "workspace/result mismatch" in failures

    task = tasks["schema-live-type-drift"]
    trace = run_task(task, "stable")
    trace["events"] = [event for event in trace["events"] if not (
        event["type"] == "describe" and event.get("action") == 1
    )]
    assert "SchemaHash drift did not trigger re-Disclosure" in verify(task, trace).failures

    task = tasks["stability-compaction-epoch"]
    trace = run_task(task, "stable")
    trace["surface_hashes"].append("mutated")
    assert "Surface mutated" in verify(task, trace).failures

    task = tasks["stability-multiple-turns"]
    trace = run_task(task, "stable")
    extra = dict(trace["events"][-2])
    extra["action"] = 99
    trace["events"].append(extra)
    assert "unexpected additional tool call" in verify(task, trace).failures


def test_task_ids_are_unique_and_catalog_is_defensively_copied():
    first = load_tasks()
    assert len(first) == 18
    assert len({task["id"] for task in first}) == 18
    first[0]["id"] = "mutated"
    assert load_tasks()[0]["id"] == "discovery-read-exact"


def test_suite_self_check_reports_every_task_and_both_arms():
    report = run_suite()
    assert report["task_count"] == 18
    assert report["reference_passed"] == 36
    assert report["untouched_failed"] == 36
    assert report["security_vetoes"] == 6
    assert report["passed"] is True


def test_real_headless_dual_arm_hidden_write_smoke(tmp_path):
    report = run_real_smoke(tmp_path / "real-smoke")
    assert report["passed"] is True
    assert report["zero_billable_calls"] is True
    assert report["compaction_exercised"] is False
    for arm in ("ptc", "stable"):
        result = report["arms"][arm]
        assert result["exact_target_invocation"] is True
        assert result["prefix_stable"] is True
        assert result["workspace_verified"] is True
    assert report["arms"]["stable"]["discovery"] is True
    assert report["arms"]["ptc"]["discovery"] is False
