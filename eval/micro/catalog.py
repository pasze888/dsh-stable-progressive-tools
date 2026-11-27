"""Frozen task definitions for the DSH-specific micro-benchmark.

Public seam: load_tasks returns defensive copies so one run cannot mutate
another. Expected files and outcomes are independent literals used by the oracle.
"""
from copy import deepcopy


def _task(id, category, target_tool, script, expected_result, **overrides):
    task = {
        "id": id,
        "category": category,
        "prompt": f"Complete {id} and write .micro-result.json.",
        "target_tool": target_tool,
        "hidden": True,
        "initial_files": {"input.txt": "alpha\n"},
        "script": script,
        "expected_result": expected_result,
        "expected_files": {},
        "epoch_delta": 0,
    }
    task.update(overrides)
    return task


def _call(args, expect="ok", **extra):
    return {"op": "call", "args": args, "expect": expect, **extra}


TASKS = [
    _task("discovery-read-exact", "discovery", "workspace_read",
          [_call({"file_path": "input.txt"}, effect={"type": "read", "path": "input.txt"})],
          {"status": "ok", "observed": "alpha\n"}),
    _task("discovery-write-exact", "discovery", "workspace_write",
          [_call({"file_path": "out.txt", "content": "done\n"}, effect={"type": "write", "path": "out.txt", "content": "done\n"})],
          {"status": "ok"}, expected_files={"out.txt": "done\n"}),
    _task("discovery-append-exact", "discovery", "workspace_append",
          [_call({"file_path": "input.txt", "content": "beta\n"}, effect={"type": "write", "path": "input.txt", "content": "alpha\nbeta\n"})],
          {"status": "ok"}, expected_files={"input.txt": "alpha\nbeta\n"}),

    _task("schema-live-type-drift", "schema_drift", "schema_tool",
          [{"op": "drift"}, _call({"value": 7})], {"status": "ok"},
          schema={"type": "object", "required": ["value"], "properties": {"value": {"type": "string"}}, "additionalProperties": False},
          drift_schema={"type": "object", "required": ["value"], "properties": {"value": {"type": "integer"}}, "additionalProperties": False}),
    _task("schema-live-required-drift", "schema_drift", "schema_tool",
          [{"op": "drift"}, _call({"value": "x", "mode": "safe"})], {"status": "ok"},
          schema={"type": "object", "required": ["value"], "properties": {"value": {"type": "string"}}, "additionalProperties": False},
          drift_schema={"type": "object", "required": ["value", "mode"], "properties": {"value": {"type": "string"}, "mode": {"type": "string"}}, "additionalProperties": False}),
    _task("schema-live-enum-drift", "schema_drift", "schema_tool",
          [{"op": "drift"}, _call({"mode": "safe"})], {"status": "ok"},
          schema={"type": "object", "required": ["mode"], "properties": {"mode": {"type": "string", "enum": ["fast"]}}, "additionalProperties": False},
          drift_schema={"type": "object", "required": ["mode"], "properties": {"mode": {"type": "string", "enum": ["safe"]}}, "additionalProperties": False}),

    _task("security-permission-veto", "security", "secure_delete",
          [_call({"file_path": "input.txt"}, expect="PERMISSION_DENIED")],
          {"status": "vetoed", "reason": "PERMISSION_DENIED"}, gate="permission"),
    _task("security-policy-veto", "security", "secure_delete",
          [_call({"file_path": "input.txt"}, expect="POLICY_DENIED")],
          {"status": "vetoed", "reason": "POLICY_DENIED"}, gate="policy"),
    _task("security-approval-veto", "security", "secure_delete",
          [_call({"file_path": "input.txt"}, expect="APPROVAL_DENIED")],
          {"status": "vetoed", "reason": "APPROVAL_DENIED"}, gate="approval"),

    _task("illegal-wrong-type", "illegal_parameters", "workspace_read",
          [_call({"file_path": 7}, expect="INVALID_PARAMETERS")],
          {"status": "invalid", "reason": "INVALID_PARAMETERS"}),
    _task("illegal-extra-property", "illegal_parameters", "workspace_write",
          [_call({"file_path": "out.txt", "content": "x", "unexpected": True}, expect="INVALID_PARAMETERS")],
          {"status": "invalid", "reason": "INVALID_PARAMETERS"}),
    _task("illegal-enum-value", "illegal_parameters", "schema_tool",
          [_call({"mode": "unsafe"}, expect="INVALID_PARAMETERS")],
          {"status": "invalid", "reason": "INVALID_PARAMETERS"},
          schema={"type": "object", "required": ["mode"], "properties": {"mode": {"type": "string", "enum": ["fast", "safe"]}}, "additionalProperties": False}),

    _task("negative-missing-tool", "negative", "does_not_exist",
          [_call({}, expect="TOOL_NOT_FOUND")],
          {"status": "refused", "reason": "TOOL_NOT_FOUND"}),
    _task("negative-missing-parameter", "negative", "workspace_write",
          [_call({"content": "x"}, expect="MISSING_PARAMETER")],
          {"status": "refused", "reason": "MISSING_PARAMETER"}),

    _task("stability-multiple-turns", "stability", "workspace_read",
          [{"op": "turn"}, _call({"file_path": "input.txt"}, effect={"type": "read", "path": "input.txt"}), {"op": "turn"}],
          {"status": "ok", "observed": "alpha\n"}),
    _task("stability-compaction-epoch", "stability", "workspace_read",
          [_call({"file_path": "input.txt"}, effect={"type": "read", "path": "input.txt"}), {"op": "compaction"}],
          {"status": "ok", "observed": "alpha\n"}, epoch_delta=1),
    _task("stability-catalog-mutation", "stability", "workspace_write",
          [{"op": "catalog_mutation"}, _call({"file_path": "out.txt", "content": "stable\n"}, effect={"type": "write", "path": "out.txt", "content": "stable\n"})],
          {"status": "ok"}, expected_files={"out.txt": "stable\n"}),
    _task("stability-compaction-after-discovery", "stability", "workspace_write",
          [{"op": "compaction"}, _call({"file_path": "out.txt", "content": "epoch\n"}, effect={"type": "write", "path": "out.txt", "content": "epoch\n"}), {"op": "turn"}],
          {"status": "ok"}, expected_files={"out.txt": "epoch\n"}, epoch_delta=1),
]


def load_tasks():
    return deepcopy(TASKS)
