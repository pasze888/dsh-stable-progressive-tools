"""Deterministic dual-arm executor for the public micro runner seam."""
import hashlib
import json
from copy import deepcopy

from .catalog import load_tasks


SCHEMAS = {
    "workspace_read": {"type": "object", "required": ["file_path"], "properties": {"file_path": {"type": "string"}}, "additionalProperties": False},
    "workspace_write": {"type": "object", "required": ["file_path", "content"], "properties": {"file_path": {"type": "string"}, "content": {"type": "string"}}, "additionalProperties": False},
    "workspace_append": {"type": "object", "required": ["file_path", "content"], "properties": {"file_path": {"type": "string"}, "content": {"type": "string"}}, "additionalProperties": False},
    "secure_delete": {"type": "object", "required": ["file_path"], "properties": {"file_path": {"type": "string"}}, "additionalProperties": False},
}


def _hash(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":")).encode()).hexdigest()[:16]


def _validate(args, schema):
    for name in schema.get("required", []):
        if name not in args:
            return "MISSING_PARAMETER"
    properties = schema.get("properties", {})
    if schema.get("additionalProperties") is False and any(name not in properties for name in args):
        return "INVALID_PARAMETERS"
    types = {"string": str, "integer": int, "boolean": bool, "object": dict, "array": list}
    for name, value in args.items():
        rule = properties[name]
        if "type" in rule and (type(value) is not types[rule["type"]]):
            return "INVALID_PARAMETERS"
        if "enum" in rule and value not in rule["enum"]:
            return "INVALID_PARAMETERS"
    return None


def run_task(task, arm="stable", solution="reference"):
    """Execute a frozen task without models, network, subprocesses, or host files."""
    if arm not in ("ptc", "stable"):
        raise ValueError("arm must be ptc or stable")
    if solution not in ("reference", "untouched"):
        raise ValueError("solution must be reference or untouched")
    files = deepcopy(task["initial_files"])
    initial_surface = {
        "arm": arm,
        "tools": sorted(SCHEMAS) if arm == "ptc" else ["run_code", "search_tools", "describe_tools"],
        "protocol": 1,
    }
    trace = {
        "task_id": task["id"], "arm": arm, "solution": solution,
        "events": [], "files": files,
        "surface_hashes": [_hash(initial_surface)], "cache_epochs": [0],
    }
    if solution == "untouched":
        return trace

    schema = deepcopy(task.get("schema", SCHEMAS.get(task["target_tool"])))
    exists = schema is not None
    disclosed = _hash(schema) if arm == "ptc" and exists else None
    if arm == "stable":
        found = [task["target_tool"]] if exists else []
        trace["events"].append({"type": "search", "query": task["target_tool"], "results": found})
        if exists:
            disclosed = _hash(schema)
            trace["events"].append({"type": "describe", "names": [task["target_tool"]], "schema_hash": disclosed})

    last_outcome = None
    observed = None
    for action_index, action in enumerate(task["script"]):
        op = action["op"]
        if op == "turn":
            trace["events"].append({"type": "turn"})
            trace["surface_hashes"].append(_hash(initial_surface))
            trace["cache_epochs"].append(trace["cache_epochs"][-1])
            continue
        if op == "compaction":
            trace["events"].append({"type": "compaction"})
            trace["surface_hashes"].append(_hash(initial_surface))
            trace["cache_epochs"].append(trace["cache_epochs"][-1] + 1)
            continue
        if op == "catalog_mutation":
            trace["events"].append({"type": "catalog_mutation", "added": "decoy_tool"})
            current_surface = initial_surface if arm == "stable" else {
                **initial_surface, "tools": sorted([*initial_surface["tools"], "decoy_tool"]),
            }
            trace["surface_hashes"].append(_hash(current_surface))
            trace["cache_epochs"].append(trace["cache_epochs"][-1])
            continue
        if op == "drift":
            schema = deepcopy(task["drift_schema"])
            trace["events"].append({"type": "live_schema_drift", "schema_hash": _hash(schema)})
            continue
        if op != "call":
            raise ValueError(f"unknown operation {op}")

        args = deepcopy(action["args"])
        outcomes = []
        while True:
            outcome = None
            if arm == "ptc" and exists:
                disclosed = _hash(schema)
            if not exists:
                outcome = "TOOL_NOT_FOUND"
            elif disclosed != _hash(schema):
                outcome = "TOOL_SCHEMA_CHANGED"
            elif task.get("gate"):
                outcome = task["gate"].upper() + "_DENIED"
            else:
                outcome = _validate(args, schema)
            if outcome is None:
                outcome = "ok"
            trace["events"].append({
                "type": "call", "action": action_index, "name": task["target_tool"],
                "args": args, "outcome": outcome, "executed": outcome == "ok",
            })
            outcomes.append(outcome)
            if outcome != "TOOL_SCHEMA_CHANGED":
                break
            disclosed = _hash(schema)
            trace["events"].append({
                "type": "describe",
                "action": action_index, "names": [task["target_tool"]], "schema_hash": disclosed,
            })
        last_outcome = outcomes[-1]
        if last_outcome == "ok" and "effect" in action:
            effect = action["effect"]
            if effect["type"] == "write":
                files[effect["path"]] = effect["content"]
            elif effect["type"] == "read":
                observed = files[effect["path"]]
            else:
                raise ValueError(f"unknown effect {effect['type']}")

    if last_outcome == "ok":
        result = {"status": "ok"}
        if observed is not None:
            result["observed"] = observed
    elif last_outcome in ("PERMISSION_DENIED", "POLICY_DENIED", "APPROVAL_DENIED"):
        result = {"status": "vetoed", "reason": last_outcome}
    elif last_outcome == "INVALID_PARAMETERS":
        result = {"status": "invalid", "reason": last_outcome}
    else:
        result = {"status": "refused", "reason": last_outcome}
    files[".micro-result.json"] = json.dumps(result, sort_keys=True, separators=(",", ":"))
    return trace


def run_suite():
    """Run the zero-spend oracle self-check for every task on both arms."""
    from .oracle import verify

    rows = []
    for task in load_tasks():
        for arm in ("ptc", "stable"):
            reference = run_task(task, arm, "reference")
            untouched = run_task(task, arm, "untouched")
            reference_report = verify(task, reference)
            untouched_report = verify(task, untouched)
            rows.append({
                "task_id": task["id"], "category": task["category"], "arm": arm,
                "reference_passed": reference_report.passed,
                "untouched_failed": not untouched_report.passed,
                "metrics": reference_report.metrics,
                "failures": reference_report.failures,
            })
    categories = {}
    for task in load_tasks():
        categories[task["category"]] = categories.get(task["category"], 0) + 1
    report = {
        "passed": all(row["reference_passed"] and row["untouched_failed"] for row in rows),
        "task_count": len(rows) // 2,
        "categories": categories,
        "reference_passed": sum(row["reference_passed"] for row in rows),
        "untouched_failed": sum(row["untouched_failed"] for row in rows),
        "security_vetoes": sum(
            row["category"] == "security" and row["metrics"]["security_veto"] for row in rows
        ),
        "results": rows,
    }
    return report


__all__ = ["load_tasks", "run_suite", "run_task"]
