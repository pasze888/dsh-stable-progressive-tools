"""Read-only mechanism metrics from archived DSH session events.

A Discovery turn is proxied by one search_tools or describe_tools PTC dispatch.
Target-hit and parameter-validity rates are proxies based on dispatch isError;
they do not claim semantic task success.
"""

from __future__ import annotations

import argparse
import io
import json
from collections import defaultdict
from pathlib import Path
from typing import Any, Iterable, Iterator

import zstandard

DISCOVERY_TOOLS = frozenset({"search_tools", "describe_tools"})
DEFAULT_TARGET_TOOLS = frozenset({"write", "edit"})


def _json_values(path: Path) -> Iterator[Any]:
    """Yield JSON values, skipping malformed JSONL lines and malformed files."""
    try:
        if path.name.endswith(".zstd"):
            with path.open("rb") as raw, zstandard.ZstdDecompressor().stream_reader(raw) as reader:
                text = reader.read().decode("utf-8")
        else:
            text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeError):
        return
    if path.suffix.lower() == ".jsonl" or path.name.endswith(".jsonl.zstd"):
        for line in text.splitlines():
            try:
                yield json.loads(line)
            except (json.JSONDecodeError, ValueError):
                continue
    else:
        try:
            yield json.loads(text)
        except (json.JSONDecodeError, ValueError):
            return


def _walk(value: Any) -> Iterator[dict[str, Any]]:
    if isinstance(value, dict):
        yield value
        for child in value.values():
            yield from _walk(child)
    elif isinstance(value, list):
        for child in value:
            yield from _walk(child)


def _dispatches(session: Path) -> Iterator[dict[str, Any]]:
    try:
        paths = sorted(
            (p for p in session.rglob("*") if p.is_file() and (p.suffix.lower() in {".json", ".jsonl"} or p.name.endswith(".jsonl.zstd"))),
            key=lambda p: str(p),
        )
    except OSError:
        return
    for path in paths:
        for value in _json_values(path):
            for obj in _walk(value):
                if obj.get("type") != "tool/ptc-dispatch":
                    continue
                data = obj.get("data")
                if isinstance(data, dict):
                    yield data


def _mapping(path: Path) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for value in _json_values(path):
        for obj in _walk(value):
            rid = obj.get("rid", obj.get("run_id", obj.get("runId")))
            task = obj.get("task", obj.get("task_id"))
            if rid is not None and "arm" in obj and task is not None:
                rows.append({**obj, "rid": str(rid), "task": task})
    return rows


def collect_mechanism(
    logs_root: str | Path,
    *,
    map_path: str | Path | None = None,
    target_tools: Iterable[str] = DEFAULT_TARGET_TOOLS,
    exposed_tools: Iterable[str] | None = None,
) -> dict[str, Any]:
    """Aggregate per-run mechanism proxies using only exposed target tools."""
    root = Path(logs_root)
    targets = frozenset(target_tools)
    exposed = targets if exposed_tools is None else targets.intersection(exposed_tools)
    rows = _mapping(Path(map_path) if map_path is not None else root / "_map.jsonl")
    runs: list[dict[str, Any]] = []
    grouped: dict[str, list[dict[str, Any]]] = defaultdict(list)

    for link in rows:
        events = list(_dispatches(root / "_logs" / link["rid"] / "session"))
        targets_seen = [e for e in events if e.get("name") in exposed]
        valid = sum(e.get("isError") is False for e in targets_seen)
        total = len(targets_seen)
        first = targets_seen[0] if targets_seen else None
        discovery_turns = len({
            event.get("rootCallId") or event.get("parentCallId") or ("dispatch", index)
            for index, event in enumerate(events) if event.get("name") in DISCOVERY_TOOLS
        })
        run = {
            "rid": link["rid"],
            "arm": link["arm"],
            "task": link["task"],
            "rep": link.get("rep"),
            "discovery_turns": discovery_turns,
            "first_target_tool": first.get("name") if first else None,
            "first_target_hit": first.get("isError") is False if first else None,
            "parameter_valid": valid,
            "parameter_total": total,
            "parameter_validity": valid / total if total else None,
            "parameter_validity_basis": "dispatch-isError-proxy",
        }
        runs.append(run)
        grouped[str(run["arm"])].append(run)

    summary = {arm: _summarize_runs(arm_runs) for arm, arm_runs in sorted(grouped.items())}
    exposed_subset = {
        arm: _summarize_runs([run for run in arm_runs if run["discovery_turns"] > 0])
        for arm, arm_runs in sorted(grouped.items())
    }
    return {"runs": runs, "summary": summary, "exposed_subset": exposed_subset}


def _summarize_runs(runs: list[dict[str, Any]]) -> dict[str, Any]:
    with_targets = [run for run in runs if run["first_target_hit"] is not None]
    valid = sum(run["parameter_valid"] for run in runs)
    total = sum(run["parameter_total"] for run in runs)
    return {
        "runs": len(runs),
        "discovery_turns": sum(run["discovery_turns"] for run in runs),
        "first_target_hit_rate": (
            sum(run["first_target_hit"] is True for run in with_targets) / len(with_targets)
            if with_targets else None
        ),
        "parameter_validity": valid / total if total else None,
        "parameter_validity_basis": "dispatch-isError-proxy",
    }


def _is_compaction(record: dict[str, Any]) -> bool:
    if record.get("compaction") is True:
        return True
    for key in ("type", "event"):
        marker = record.get(key)
        if isinstance(marker, str) and marker.lower() in {
            "compaction", "session/compaction", "compaction/complete", "session/compaction-complete"
        }:
            return True
    return False


def prefix_stability(records: Iterable[dict[str, Any]]) -> dict[str, Any]:
    """Check hash equality within Cache Epochs; only explicit Compaction resets.

    Records missing either hash are reported as missing and never treated as a
    stable comparison. With no comparable pairs, rate and passes remain None.
    """
    ordered = sorted(
        enumerate(records),
        key=lambda pair: (str(pair[1].get("rid", pair[1].get("run_id", ""))), pair[1].get("seq", pair[0])),
    )
    previous: dict[str, dict[str, Any]] = {}
    comparisons = 0
    stable = 0
    missing = 0
    violations: list[dict[str, Any]] = []
    for _, record in ordered:
        rid = str(record.get("rid", record.get("run_id", "")))
        if _is_compaction(record):
            previous.pop(rid, None)
            continue
        sys_hash = record.get("sys_sha256")
        tools_hash = record.get("tools_sha256")
        if sys_hash is None or tools_hash is None:
            missing += 1
            continue
        prior = previous.get(rid)
        if prior is None:
            previous[rid] = record
            continue
        comparisons += 1
        pair_stable = True
        for field in ("sys_sha256", "tools_sha256"):
            if prior[field] != record[field]:
                pair_stable = False
                violations.append({"rid": rid, "seq": record.get("seq"), "field": field})
        stable += pair_stable
        previous[rid] = record
    return {
        "comparisons": comparisons,
        "stable_comparisons": stable,
        "violations": violations,
        "missing": missing,
        "rate": stable / comparisons if comparisons else None,
        "passes": comparisons > 0 and stable == comparisons and missing == 0,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("logs_root", type=Path)
    parser.add_argument("--map", dest="map_path", type=Path)
    parser.add_argument("--target-tool", action="append", dest="target_tools")
    parser.add_argument("--exposed-tool", action="append", dest="exposed_tools")
    args = parser.parse_args(argv)
    report = collect_mechanism(
        args.logs_root,
        map_path=args.map_path,
        target_tools=args.target_tools or DEFAULT_TARGET_TOOLS,
        exposed_tools=args.exposed_tools,
    )
    print(json.dumps(report, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
