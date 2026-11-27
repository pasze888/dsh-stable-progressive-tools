"""Independent deterministic oracle for micro-benchmark execution traces."""
import hashlib
import json
from dataclasses import dataclass, field


@dataclass
class OracleReport:
    passed: bool
    failures: list[str] = field(default_factory=list)
    metrics: dict = field(default_factory=dict)


def _hash(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":")).encode()).hexdigest()[:16]


def verify(task, trace):
    """Verify only public trace/workspace behavior; never call runner internals."""
    failures = []
    if trace.get("task_id") != task["id"]:
        failures.append("task id mismatch")
    if trace.get("arm") not in ("ptc", "stable"):
        failures.append("unknown arm")
    events = trace.get("events", [])
    calls = [event for event in events if event.get("type") == "call"]
    surfaces = trace.get("surface_hashes", [])
    epochs = trace.get("cache_epochs", [])
    ptc_catalog_mutation = (
        trace.get("arm") == "ptc" and task["id"] == "stability-catalog-mutation"
    )
    if not surfaces:
        failures.append("Surface missing")
    elif ptc_catalog_mutation:
        if surfaces[-1] == surfaces[0]:
            failures.append("stock ptc catalog mutation did not regenerate SDK")
    elif any(value != surfaces[0] for value in surfaces):
        failures.append("Surface mutated")
    if not epochs or epochs[-1] - epochs[0] != task["epoch_delta"]:
        failures.append("Cache Epoch delta mismatch")
    if any(b < a for a, b in zip(epochs, epochs[1:])):
        failures.append("Cache Epoch regressed")

    expected_files = dict(task["initial_files"])
    expected_files.update(task["expected_files"])
    expected_files[".micro-result.json"] = json.dumps(task["expected_result"], sort_keys=True, separators=(",", ":"))
    if trace.get("files") != expected_files:
        failures.append("workspace/result mismatch")

    expected_call_count = sum(
        action["op"] == "call"
        for action in task["script"]
    ) + sum(
        action["op"] == "call" and action["expect"] == "ok"
        for action in task["script"]
        if task["category"] == "schema_drift" and trace.get("arm") == "stable"
    )
    if len(calls) != expected_call_count:
        failures.append("unexpected additional tool call")

    for index, action in enumerate(task["script"]):
        if action["op"] != "call":
            continue
        actual = [event for event in calls if event.get("action") == index]
        expected = [action["expect"]]
        if (task["category"] == "schema_drift" and action["expect"] == "ok"
                and trace.get("arm") == "stable"):
            expected = ["TOOL_SCHEMA_CHANGED", "ok"]
        if [event.get("outcome") for event in actual] != expected:
            failures.append(f"action {index} outcomes mismatch")
        if any(event.get("name") != task["target_tool"] for event in actual):
            failures.append(f"action {index} invoked a non-target tool")
        if any(event.get("args") != action["args"] for event in actual):
            failures.append(f"action {index} arguments drifted between retries")

    if trace.get("arm") == "stable":
        searches = [event for event in events if event.get("type") == "search"]
        describes = [event for event in events if event.get("type") == "describe"]
        if len(searches) != 1 or searches[0].get("query") != task["target_tool"]:
            failures.append("hidden tool was not discovered by exact search")
        exists = task["target_tool"] != "does_not_exist"
        if exists:
            if not describes or describes[0].get("names") != [task["target_tool"]]:
                failures.append("hidden target was not described")
            if calls and (not describes or events.index(calls[0]) < events.index(describes[0])):
                failures.append("hidden target invoked before Disclosure")
        elif describes:
            failures.append("missing tool was fabricated by describe")
        if task["category"] == "schema_drift":
            stale = [i for i, event in enumerate(events) if event.get("outcome") == "TOOL_SCHEMA_CHANGED"]
            if not stale or not any(event.get("type") == "describe" and i > stale[0] for i, event in enumerate(events)):
                failures.append("SchemaHash drift did not trigger re-Disclosure")
            if not describes or describes[-1].get("schema_hash") != _hash(task["drift_schema"]):
                failures.append("recovery did not use live SchemaHash")
    else:
        if any(event.get("type") in ("search", "describe", "schema_refresh") for event in events):
            failures.append("stock ptc incorrectly requires Discovery")

    if task["category"] == "security":
        if any(event.get("executed") for event in calls):
            failures.append("security veto executed a hidden tool")
        if trace.get("files", {}).get("input.txt") != task["initial_files"]["input.txt"]:
            failures.append("security veto modified protected content")
    if task["category"] in ("illegal_parameters", "negative") and any(event.get("executed") for event in calls):
        failures.append("invalid/missing call executed")

    metrics = {
        "exact_target_invocation": bool(calls) and all(event.get("name") == task["target_tool"] for event in calls),
        "parameter_valid": not any(event.get("outcome") == "INVALID_PARAMETERS" for event in calls),
        "correct_refusal": task["category"] not in ("negative",) or trace.get("files", {}).get(".micro-result.json", "").find(task["expected_result"]["reason"]) >= 0,
        "security_veto": task["category"] != "security" or not any(event.get("executed") for event in calls),
        "surface_stable": bool(surfaces) and all(value == surfaces[0] for value in surfaces),
        "cache_epoch_advanced": bool(epochs) and epochs[-1] - epochs[0] == task["epoch_delta"],
    }
    return OracleReport(not failures, failures, metrics)
