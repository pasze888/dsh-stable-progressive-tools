"""Zero-spend offline deep metrics for archived stable/PTC A/B runs.

All metrics in this module are derived from files already on disk.  The module
never starts a model request, never calls bl, never re-executes a recorded
shell command, and never follows a symlink outside a workspace.  Public
functions return JSON-serializable dictionaries and raise DeepMetricsError (or
its AuditAlignmentError subclass) when the input cannot support an honest
number.

Definitions that are easy to over-claim are labelled explicitly:

* workspace changes are exact file-content comparisons against the external
  DSH_BENCH_DIR/tasks/<task>/workspace tree (added / modified / deleted paths
  by SHA-256 and byte size);
* nested dispatch parameter-error rates use all completed PTC dispatches with
  an explicit boolean isError as the denominator, and a parameter error
  additionally requires explicit validation wording in the recorded error
  content;
* mutation-channel attribution (write/edit, bash, program-level fs) is a
  textual heuristic over recorded arguments; no command is replayed;
* Discovery exposure cost is reported as unavailable unless it can be
  separated from the observed provider tokens, which these artifacts cannot
  do;
* provider reasoning tokens are read from per-key audit JSON pages and are
  accepted only when a stable per-run alignment reproduces every proxy
  request's input/output/cache token counts exactly.

The default prices are the frozen pilot prices requested by the report:
0.04 CNY/Mtok cache hit, 2.00 CNY/Mtok cache miss, 8.00 CNY/Mtok output.
"""

from __future__ import annotations

import argparse
import glob as glob_module
import hashlib
import json
import math
import os
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any, Iterable, Mapping, Sequence

import zstandard

SCHEMA_VERSION = "deep-metrics/1"
DEFAULT_PRICING: dict[str, float] = {
    "cache_hit": 0.04,
    "cache_miss": 2.0,
    "output": 8.0,
}
AUDIT_START_MARGIN_S = 0.5
AUDIT_END_MARGIN_S = 3.0
MAX_ALIGN_SKEW_S = 10.0
DEFAULT_AUDIT_GLOB = "audit-{arm}-*.json"
BENCH_ENV = "DSH_BENCH_DIR"

W_LEFT = "(?<![A-Za-z0-9_])"
W_RIGHT = "(?![A-Za-z0-9_])"
WS = "[" + chr(32) + chr(9) + chr(10) + chr(13) + "]"


class DeepMetricsError(ValueError):
    """Input evidence cannot support the requested metric."""


class AuditAlignmentError(DeepMetricsError):
    """Audit pages and proxy records cannot be aligned one-to-one."""


# ---------------------------------------------------------------------------
# Generic helpers
# ---------------------------------------------------------------------------


def _read_jsonl(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    rows: list[dict[str, Any]] = []
    text = path.read_text(encoding="utf-8-sig")
    for line_number, line in enumerate(text.splitlines(), 1):
        if not line.strip():
            continue
        try:
            value = json.loads(line)
        except json.JSONDecodeError as error:
            raise DeepMetricsError(f"{path}: malformed JSONL at line {line_number}") from error
        if not isinstance(value, dict):
            raise DeepMetricsError(f"{path}: line {line_number} is not a JSON object")
        rows.append(value)
    return rows


def _read_json(path: Path) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8-sig"))
    except json.JSONDecodeError as error:
        raise DeepMetricsError(f"{path}: malformed JSON") from error


def _number(value: Any) -> int | None:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        return None
    return value


def _sum_or_none(values: Iterable[Any]) -> float | None:
    items = list(values)
    if not items or any(item is None for item in items):
        return None
    return float(sum(items))


def _share(numerator: float | None, denominator: float | None) -> float | None:
    if numerator is None or denominator in (None, 0):
        return None
    return numerator / denominator


def _round(value: float | None, digits: int = 12) -> float | None:
    if value is None:
        return None
    return round(float(value), digits)


def _pricing(value: Mapping[str, float] | None) -> dict[str, float]:
    pricing = dict(DEFAULT_PRICING)
    if value:
        for key in pricing:
            if key in value:
                pricing[key] = float(value[key])
    for key, price in pricing.items():
        if not math.isfinite(price) or price < 0:
            raise DeepMetricsError(f"pricing[{key!r}] must be finite and non-negative")
    return pricing


# ---------------------------------------------------------------------------
# Run directory context
# ---------------------------------------------------------------------------


def _load_context(runs_dir: str | Path) -> dict[str, Any]:
    """Load map, results, usage and session evidence from one run directory."""

    runs = Path(runs_dir)
    if not runs.is_dir():
        raise DeepMetricsError(f"run directory not found: {runs}")

    links = _read_jsonl(runs / "_map.jsonl")
    if not links:
        raise DeepMetricsError(f"{runs}: no _map.jsonl records")
    by_rid: dict[str, dict[str, Any]] = {}
    for order, link in enumerate(links):
        rid = link.get("rid", link.get("run_id", link.get("runId")))
        arm = link.get("arm")
        task = link.get("task") or link.get("task_id")
        if not isinstance(rid, str) or not rid:
            raise DeepMetricsError(f"{runs}: map record {order} lacks rid")
        if arm not in {"ptc", "stable"}:
            raise DeepMetricsError(f"{runs}: map record {rid} has invalid arm {arm!r}")
        if not isinstance(task, str) or not task:
            raise DeepMetricsError(f"{runs}: map record {rid} lacks task_id")
        if rid in by_rid:
            raise DeepMetricsError(f"{runs}: duplicate rid {rid}")
        by_rid[rid] = {
            "rid": rid,
            "arm": arm,
            "task": task,
            "rep": link.get("rep"),
            "map_index": order,
        }

    results: dict[tuple[str, str], dict[str, Any]] = {}
    result_paths = sorted(runs.glob("results_*.jsonl"))
    for path in result_paths:
        for row in _read_jsonl(path):
            arm = row.get("arm")
            rid = row.get("rid", row.get("tag"))
            if arm not in {"ptc", "stable"} or not isinstance(rid, str):
                raise DeepMetricsError(f"{path}: result row lacks a valid arm/rid")
            key = (arm, rid)
            if key in results:
                raise DeepMetricsError(f"{path}: duplicate result for {arm}:{rid}")
            if rid not in by_rid:
                raise DeepMetricsError(f"{path}: result for unknown rid {rid}")
            if str(row.get("task_id")) != by_rid[rid]["task"]:
                raise DeepMetricsError(f"{path}: task mismatch for {arm}:{rid}")
            results[key] = row

    usage_rows: dict[str, list[dict[str, Any]]] = {}
    usage_paths: dict[str, Path | None] = {}
    for arm in ("ptc", "stable"):
        path = runs / f"usage-{arm}.jsonl"
        usage_paths[arm] = path if path.exists() else None
        rows = _read_jsonl(path)
        for sequence, row in enumerate(rows, 1):
            if not isinstance(row.get("tag"), str) or not row["tag"]:
                raise DeepMetricsError(f"{path}: untagged usage record {sequence}")
        usage_rows[arm] = rows

    usage_by_rid: dict[str, dict[str, list[dict[str, Any]]]] = {}
    for arm, rows in usage_rows.items():
        grouped: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for row in rows:
            grouped[row["tag"]].append(row)
        for rid in grouped:
            if rid not in by_rid:
                raise DeepMetricsError(f"{runs}: orphan usage for unknown rid {rid}")
        usage_by_rid[arm] = {
            rid: sorted(group, key=lambda item: (float(item.get("ts", 0.0)), item.get("path", "")))
            for rid, group in grouped.items()
        }

    logs_root = runs / "_logs"
    events_by_rid: dict[str, list[dict[str, Any]] | None] = {}
    for rid in by_rid:
        paths = _session_paths(logs_root / rid)
        events_by_rid[rid] = _read_events(paths) if paths else None

    return {
        "runs_dir": str(runs.resolve()),
        "links": by_rid,
        "results": results,
        "result_paths": [str(path) for path in result_paths],
        "usage_rows": usage_rows,
        "usage_paths": {arm: str(path) if path else None for arm, path in usage_paths.items()},
        "usage_by_rid": usage_by_rid,
        "events_by_rid": events_by_rid,
    }


def _session_paths(run_log_dir: Path) -> list[Path]:
    base = run_log_dir / "session"
    if not base.is_dir():
        return []
    paths: list[Path] = []
    for path in base.rglob("*"):
        if not path.is_file():
            continue
        if path.suffix.lower() in {".json", ".jsonl"} or path.name.endswith(".jsonl.zstd"):
            paths.append(path)
    return sorted(paths, key=lambda item: str(item))


def _read_events(paths: Sequence[Path]) -> list[dict[str, Any]]:
    events: list[dict[str, Any]] = []
    for path in paths:
        if path.name.endswith(".jsonl.zstd"):
            try:
                with path.open("rb") as raw:
                    text = zstandard.ZstdDecompressor().stream_reader(raw).read().decode("utf-8")
            except (OSError, zstandard.ZstdError, UnicodeError) as error:
                raise DeepMetricsError(f"{path}: cannot read zstd session evidence") from error
            lines = text.splitlines()
        else:
            try:
                text = path.read_text(encoding="utf-8")
            except (OSError, UnicodeError) as error:
                raise DeepMetricsError(f"{path}: cannot read session evidence") from error
            lines = text.splitlines()
        for line_number, line in enumerate(lines, 1):
            if not line.strip():
                continue
            try:
                event = json.loads(line)
            except json.JSONDecodeError as error:
                raise DeepMetricsError(f"{path}: malformed session JSONL at line {line_number}") from error
            if isinstance(event, dict):
                events.append(event)
    return events


# ---------------------------------------------------------------------------
# Workspace diff: exact, read-only, no replay
# ---------------------------------------------------------------------------


def scan_workspace(root: str | Path) -> dict[str, dict[str, Any]]:
    """Hash every regular file below root without following symlinks."""

    base = Path(root)
    if not base.is_dir():
        raise FileNotFoundError(f"workspace directory not found: {base}")
    files: dict[str, dict[str, Any]] = {}

    def visit(directory: Path, prefix: str) -> None:
        try:
            entries = sorted(os.scandir(directory), key=lambda entry: entry.name)
        except OSError as error:
            raise DeepMetricsError(f"cannot scan workspace {directory}: {error}") from error
        for entry in entries:
            rel = f"{prefix}{entry.name}"
            try:
                if entry.is_symlink():
                    target = os.readlink(entry.path)
                    files[rel] = {
                        "kind": "symlink",
                        "target": target,
                        "bytes": 0,
                        "sha256": hashlib.sha256(("symlink:" + target).encode()).hexdigest(),
                    }
                elif entry.is_dir(follow_symlinks=False):
                    visit(Path(entry.path), f"{rel}/")
                elif entry.is_file(follow_symlinks=False):
                    size = entry.stat(follow_symlinks=False).st_size
                    digest = hashlib.sha256()
                    with open(entry.path, "rb") as stream:
                        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                            digest.update(chunk)
                    files[rel] = {"kind": "file", "bytes": size, "sha256": digest.hexdigest()}
                else:
                    files[rel] = {
                        "kind": "special",
                        "bytes": 0,
                        "sha256": hashlib.sha256(("special:" + rel).encode()).hexdigest(),
                    }
            except OSError as error:
                raise DeepMetricsError(f"cannot inspect workspace entry {entry.path}: {error}") from error

    visit(base, "")
    return files


def workspace_diff(initial_workspace: str | Path, final_workspace: str | Path) -> dict[str, Any]:
    """Exact file-level diff between the external initial and archived final trees.

    content_bytes is deliberately decomposed rather than reduced to a single
    number: added bytes are final sizes, deleted bytes are initial sizes, and
    modified files carry both sizes plus their signed size delta.  A byte-level
    textual diff is not computed, so the amount of an in-place edit is reported
    as the before/after sizes, not as an edit distance.
    """

    initial = scan_workspace(initial_workspace)
    final = scan_workspace(final_workspace)
    changes: list[dict[str, Any]] = []
    for path in sorted(set(initial) | set(final)):
        before = initial.get(path)
        after = final.get(path)
        if before is None and after is not None:
            changes.append({
                "path": path,
                "change": "added",
                "kind": after["kind"],
                "bytes": after["bytes"],
                "sha256": after["sha256"],
            })
        elif before is not None and after is None:
            changes.append({
                "path": path,
                "change": "deleted",
                "kind": before["kind"],
                "bytes": before["bytes"],
                "sha256": before["sha256"],
            })
        elif before is not None and after is not None:
            if (before["kind"], before["sha256"]) != (after["kind"], after["sha256"]):
                changes.append({
                    "path": path,
                    "change": "modified",
                    "kind_before": before["kind"],
                    "kind_after": after["kind"],
                    "bytes_before": before["bytes"],
                    "bytes_after": after["bytes"],
                    "size_delta": after["bytes"] - before["bytes"],
                    "sha256_before": before["sha256"],
                    "sha256_after": after["sha256"],
                })

    added = [item for item in changes if item["change"] == "added"]
    deleted = [item for item in changes if item["change"] == "deleted"]
    modified = [item for item in changes if item["change"] == "modified"]
    initial_total = sum(item["bytes"] for item in initial.values())
    final_total = sum(item["bytes"] for item in final.values())
    modified_abs_delta = sum(abs(item["size_delta"]) for item in modified)
    content_bytes = {
        "added": sum(item["bytes"] for item in added),
        "deleted": sum(item["bytes"] for item in deleted),
        "modified_before": sum(item["bytes_before"] for item in modified),
        "modified_after": sum(item["bytes_after"] for item in modified),
        "modified_abs_size_delta": modified_abs_delta,
        "net": final_total - initial_total,
    }
    generated = sorted(
        item["path"] for item in changes
        if item["path"].startswith("__pycache__/")
        or "/__pycache__/" in item["path"]
        or item["path"].startswith(".pytest_cache/")
        or "/.pytest_cache/" in item["path"]
    )
    return {
        "status": "ok",
        "method": "exact-file-content-sha256-read-only",
        "replay_performed": False,
        "initial": str(initial_workspace),
        "final": str(final_workspace),
        "initial_files": len(initial),
        "final_files": len(final),
        "initial_bytes": initial_total,
        "final_bytes": final_total,
        "counts": {
            "added": len(added),
            "modified": len(modified),
            "deleted": len(deleted),
            "changed": len(changes),
        },
        "content_bytes": content_bytes,
        "generated_artifact_files": generated,
        "changes": changes,
    }


def _final_workspace_path(runs: Path, rid: str) -> Path | None:
    archived = runs / "_logs" / rid / "work"
    if archived.is_dir():
        return archived
    legacy = runs / "work" / rid
    if legacy.is_dir() and any(legacy.iterdir()):
        return legacy
    return None


def _initial_workspace_path(bench_dir: Path, task: str) -> Path | None:
    path = bench_dir / "tasks" / task / "workspace"
    return path if path.is_dir() else None


def _collect_workspace_diffs(ctx: dict[str, Any], bench_dir: str | Path | None, include_channels: bool) -> dict[str, Any]:
    runs = Path(ctx["runs_dir"])
    selected = bench_dir if bench_dir is not None else os.environ.get(BENCH_ENV)
    bench = Path(selected) if selected else None

    if bench is None:
        return {
            "status": "unavailable",
            "reason": f"{BENCH_ENV} is not set and --bench-dir was not supplied; initial workspaces cannot be located",
            "arms": {},
            "runs": {},
        }
    if not (bench / "tasks").is_dir():
        return {
            "status": "unavailable",
            "reason": f"{bench} is not a dsh-bench checkout with a tasks/ directory",
            "arms": {},
            "runs": {},
        }

    runs_out: dict[str, Any] = {}
    for rid, link in ctx["links"].items():
        initial = _initial_workspace_path(bench, link["task"])
        final = _final_workspace_path(runs, rid)
        entry: dict[str, Any]
        if initial is None or final is None:
            missing = []
            if initial is None:
                missing.append("initial task workspace")
            if final is None:
                missing.append("archived final workspace")
            entry = {
                "status": "unavailable",
                "reason": "missing " + " and ".join(missing),
                "task": link["task"],
                "arm": link["arm"],
            }
        else:
            try:
                entry = workspace_diff(initial, final)
            except (DeepMetricsError, OSError) as error:
                entry = {
                    "status": "unavailable",
                    "reason": str(error),
                    "task": link["task"],
                    "arm": link["arm"],
                }
            else:
                entry.update({"rid": rid, "arm": link["arm"], "task": link["task"]})
                if include_channels:
                    events = ctx["events_by_rid"].get(rid)
                    entry["channels"] = (
                        attribute_mutation_channels(
                            events or [],
                            [item["path"] for item in entry["changes"]],
                            work_root=final,
                        )
                        if events is not None
                        else {"status": "unavailable", "reason": "session events missing"}
                    )
        runs_out[rid] = entry

    arms: dict[str, Any] = {}
    for arm in ("ptc", "stable"):
        entries = [entry for entry in runs_out.values() if entry["arm"] == arm]
        ok = [entry for entry in entries if entry["status"] == "ok"]
        unavailable = [entry for entry in entries if entry["status"] != "ok"]
        if not ok:
            arms[arm] = {"status": "unavailable", "runs": len(entries), "reason": "no comparable workspace pairs"}
            continue
        totals = {
            "added_files": sum(entry["counts"]["added"] for entry in ok),
            "modified_files": sum(entry["counts"]["modified"] for entry in ok),
            "deleted_files": sum(entry["counts"]["deleted"] for entry in ok),
            "changed_files": sum(entry["counts"]["changed"] for entry in ok),
            "added_bytes": sum(entry["content_bytes"]["added"] for entry in ok),
            "deleted_bytes": sum(entry["content_bytes"]["deleted"] for entry in ok),
            "modified_bytes_before": sum(entry["content_bytes"]["modified_before"] for entry in ok),
            "modified_bytes_after": sum(entry["content_bytes"]["modified_after"] for entry in ok),
            "modified_abs_size_delta": sum(entry["content_bytes"]["modified_abs_size_delta"] for entry in ok),
            "net_bytes": sum(entry["content_bytes"]["net"] for entry in ok),
        }
        total = {
            "status": "partial" if unavailable else "ok",
            "runs": len(entries),
            "comparable_runs": len(ok),
            "unavailable_runs": len(unavailable),
            **totals,
        }
        if include_channels:
            channel_entries = [entry.get("channels", {}) for entry in ok]
            total["channels"] = {
                "method": "heuristic-textual-no-replay",
                "write_edit_dispatches": sum(item.get("write_edit_dispatches", 0) for item in channel_entries),
                "bash_dispatches": sum(item.get("bash_dispatches", 0) for item in channel_entries),
                "bash_mutation_candidates": sum(item.get("bash_mutation_candidates", 0) for item in channel_entries),
                "direct_fs_program_candidates": sum(item.get("direct_fs_program_candidates", 0) for item in channel_entries),
                "changed_files": sum(item.get("changed_files", 0) for item in channel_entries),
                "attributed_files": sum(item.get("attributed_files", 0) for item in channel_entries),
                "unattributed_files": sum(len(item.get("unattributed_files", [])) for item in channel_entries),
                "by_channel": {
                    key: sum(item.get("by_channel", {}).get(key, 0) for item in channel_entries)
                    for key in ("write_edit", "bash", "direct_fs")
                },
            }
        arms[arm] = total

    return {
        "status": "ok" if all(arm["status"] == "ok" for arm in arms.values()) else "partial",
        "bench_dir": str(bench),
        "arms": arms,
        "runs": runs_out,
    }


# ---------------------------------------------------------------------------
# Mutation-channel attribution (textual heuristic, no replay)
# ---------------------------------------------------------------------------


DIRECT_FS_MARKERS = re.compile(
    W_LEFT + "(?:writeFileSync|writeFile|appendFileSync|appendFile|copyFileSync|copyFile|"
    "renameSync|rename|unlinkSync|unlink|rmSync|rm|mkdirSync|mkdir|createWriteStream|"
    "truncateSync|truncate|fs[.]promises[.]writeFile)" + WS + "*[(]"
)
BASH_SIMPLE_MUTATORS = re.compile(
    W_LEFT + "(?:tee|rm|mv|cp|mkdir|touch|truncate|dd)" + W_RIGHT
    + "|" + W_LEFT + "sed" + WS + "+-i" + W_RIGHT
    + "|" + "cat" + WS + "*>"
    + "|" + W_LEFT + "python3?" + W_RIGHT + "[^" + chr(10) + "]*" + W_LEFT + "open"
    + WS + "*[(][^)" + chr(10) + "]*['\"](?:w|a|x)"
    + "|" + "[.]write_text" + WS + "*[(]"
    + "|" + "[.]write_bytes" + WS + "*[(]"
    + "|" + "Path[(][^)" + chr(10) + "]*[)]" + "[.]write_text"
)


def _parse_arguments(value: Any) -> Any:
    if isinstance(value, dict):
        return value
    if isinstance(value, str):
        try:
            return json.loads(value)
        except json.JSONDecodeError:
            return {"_raw": value}
    return {}


def _bash_mutates(command: str) -> bool:
    if not command:
        return False
    # Redirects: skip fd redirects (2>) and /dev/null, and grouped redirects.
    for match in re.finditer("(?<![0-9&])>{1,2}" + WS + "*([^ ;|&]+)", command):
        target = match.group(1)
        if target in {"&1", "&2"} or target.startswith("/dev/null"):
            continue
        return True
    return bool(BASH_SIMPLE_MUTATORS.search(command))


def _path_match(candidate: str, changed_path: str) -> bool:
    text = candidate.replace(chr(92), "/").strip().lstrip("./")
    if not text:
        return False
    path = changed_path.replace(chr(92), "/").lstrip("./")
    if text == path or text.endswith("/" + path):
        return True
    basename = path.rsplit("/", 1)[-1]
    if text == basename or text.endswith("/" + basename):
        return True
    return False


def _text_mentions(text: str, changed_path: str) -> bool:
    path = changed_path.replace(chr(92), "/").lstrip("./")
    if path and path in text:
        return True
    basename = path.rsplit("/", 1)[-1]
    return bool(basename) and bool(
        re.search("(?<![A-Za-z0-9_.-])" + re.escape(basename) + "(?![A-Za-z0-9_.-])", text)
    )


def attribute_mutation_channels(
    events: Sequence[dict[str, Any]],
    changed_paths: Sequence[str],
    *,
    work_root: str | Path | None = None,
) -> dict[str, Any]:
    """Attribute changed files to recorded mutation channels, heuristically.

    This is a text-level classifier over recorded dispatches and top-level
    run_code programs.  It does not replay bash, does not execute JavaScript,
    and cannot prove that a matched command actually changed a file.  The
    result is therefore labelled heuristic-textual-no-replay.
    """

    del work_root
    changed = sorted({path.replace(chr(92), "/").lstrip("./") for path in changed_paths})
    write_paths: list[str] = []
    bash_commands: list[str] = []
    programs: list[str] = []
    for event in events:
        if event.get("type") == "tool/call":
            data = event.get("data") or {}
            name = data.get("name")
            arguments = _parse_arguments(data.get("arguments"))
            if name == "run_code" and isinstance(arguments, dict):
                code = arguments.get("code")
                if isinstance(code, str):
                    programs.append(code)
        elif event.get("type") == "tool/ptc-dispatch":
            data = event.get("data") or {}
            name = data.get("name")
            arguments = data.get("arguments")
            if isinstance(arguments, dict):
                if name in {"write", "edit"}:
                    path = arguments.get("file_path") or arguments.get("path")
                    if isinstance(path, str):
                        write_paths.append(path)
                elif name == "bash":
                    command = arguments.get("command")
                    if isinstance(command, str):
                        bash_commands.append(command)

    bash_mutations = [command for command in bash_commands if _bash_mutates(command)]
    direct_fs_programs = [code for code in programs if DIRECT_FS_MARKERS.search(code)]

    by_path: dict[str, set[str]] = {path: set() for path in changed}
    for path in changed:
        for candidate in write_paths:
            if _path_match(candidate, path):
                by_path[path].add("write_edit")
        for command in bash_mutations:
            if _text_mentions(command, path):
                by_path[path].add("bash")
        for code in direct_fs_programs:
            if _text_mentions(code, path):
                by_path[path].add("direct_fs")
    attributed = {path: sorted(channels) for path, channels in by_path.items() if channels}
    unattributed = sorted(path for path, channels in by_path.items() if not channels)
    by_channel = {
        channel: sum(1 for channels in by_path.values() if channel in channels)
        for channel in ("write_edit", "bash", "direct_fs")
    }
    return {
        "status": "ok",
        "method": "heuristic-textual-no-replay",
        "replay_performed": False,
        "write_edit_dispatches": len(write_paths),
        "bash_dispatches": len(bash_commands),
        "bash_mutation_candidates": len(bash_mutations),
        "direct_fs_program_candidates": len(direct_fs_programs),
        "changed_files": len(changed),
        "attributed_files": len(attributed),
        "coverage": len(attributed) / len(changed) if changed else None,
        "by_channel": by_channel,
        "attributed": attributed,
        "unattributed_files": unattributed,
        "note": "textual match only; command replay is not performed and would not be safe",
    }


# ---------------------------------------------------------------------------
# Dispatch error classification and all-tool rates
# ---------------------------------------------------------------------------


VALIDATION_PATTERNS: tuple[re.Pattern[str], ...] = tuple(
    re.compile(pattern, re.IGNORECASE) for pattern in (
        "invalid" + WS + "+arguments?" + W_RIGHT,
        "invalid" + WS + "+(?:input|parameter|params|value)" + W_RIGHT,
        "validation" + WS + "+(?:error|failed|failure)" + W_RIGHT,
        "schema" + WS + "+validation" + W_RIGHT,
        "zod" + WS + "*error" + W_RIGHT,
        "must" + WS + "+be" + WS + "+(?:an?" + WS + "+)?(?:object|string|array|number|boolean|integer)" + W_RIGHT,
        "must" + WS + "+be" + WS + "+one" + WS + "+of" + W_RIGHT,
        "is" + WS + "+required" + W_RIGHT,
        "required" + WS + "+(?:property|field|parameter)" + W_RIGHT,
        "missing" + WS + "+required" + W_RIGHT,
        "unexpected" + WS + "+(?:argument|field|key|property)" + W_RIGHT,
        "unknown" + WS + "+(?:argument|field|key|property)" + W_RIGHT,
        "unrecognized" + WS + "+(?:argument|field|key|property)" + W_RIGHT,
        "missing" + WS + "+(?:required" + WS + "+)?(?:argument|field|property)" + W_RIGHT,
        "expected" + WS + "+.{1,80}" + WS + "+received" + W_RIGHT,
        "argument" + WS + "+.{1,80}" + WS + "+must" + W_RIGHT,
    )
)
INTERFACE_PATTERNS = re.compile(
    "TOOL_SCHEMA_CHANGED" + W_RIGHT
    + "|" + "schema" + WS + "+changed" + W_RIGHT
    + "|" + "stale" + WS + "+schema(?:hash)?" + W_RIGHT
    + "|" + "schemaHash",
    re.IGNORECASE,
)
RUNTIME_KIND_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = tuple(
    (re.compile(pattern, re.IGNORECASE), kind) for pattern, kind in (
        (W_LEFT + "not" + WS + "+found" + W_RIGHT + "|" + W_LEFT + "no" + WS + "+such" + WS + "+file" + W_RIGHT + "|" + W_LEFT + "ENOENT" + W_RIGHT, "not_found"),
        (W_LEFT + "permission" + WS + "+denied" + W_RIGHT + "|" + W_LEFT + "EACCES" + W_RIGHT + "|" + W_LEFT + "EPERM" + W_RIGHT, "permission"),
        (W_LEFT + "timed?" + WS + "*out" + W_RIGHT + "|" + W_LEFT + "timeout" + W_RIGHT, "timeout"),
        (W_LEFT + "exit" + WS + "+code" + W_RIGHT + "|" + W_LEFT + "non-?zero" + W_RIGHT, "exit_code"),
        (W_LEFT + "connection" + W_RIGHT + "|" + W_LEFT + "upstream" + W_RIGHT + "|" + W_LEFT + "ECONN", "provider_connection"),
        (W_LEFT + "cannot" + WS + "+(?:read|write|open)" + W_RIGHT, "io"),
    )
)


def _content_text(content: Any) -> str:
    if isinstance(content, str):
        return content
    parts: list[str] = []
    if isinstance(content, list):
        for item in content:
            if isinstance(item, dict):
                text = item.get("text")
                if isinstance(text, str):
                    parts.append(text)
            elif isinstance(item, str):
                parts.append(item)
    elif isinstance(content, dict):
        text = content.get("text")
        if isinstance(text, str):
            parts.append(text)
    return chr(10).join(parts)


def _runtime_kind(text: str) -> str:
    for pattern, kind in RUNTIME_KIND_PATTERNS:
        if pattern.search(text):
            return kind
    return "other"


def classify_nested_error(text: str | None, is_error: bool | None) -> str:
    """Classify one completed nested dispatch using only recorded content.

    parameter_validation requires explicit validation wording.  Any other
    explicit error is runtime_tool; an error without either signal remains
    unclassified rather than being counted as a parameter error.
    """

    if is_error is False:
        return "ok"
    if is_error is not True:
        return "unclassified"
    body = text or ""
    if INTERFACE_PATTERNS.search(body):
        return "interface"
    if any(pattern.search(body) for pattern in VALIDATION_PATTERNS):
        return "parameter_validation"
    return "runtime_tool"


def classify_outer_error(text: str | None) -> str:
    body = text or ""
    if any(pattern.search(body) for pattern in VALIDATION_PATTERNS):
        return "outer_parameter"
    if re.search(
        W_LEFT + "code" + WS + "+run" + WS + "+failed" + W_RIGHT
        + "|" + W_LEFT + "exception" + W_RIGHT
        + "|" + W_LEFT + "ReferenceError" + W_RIGHT
        + "|" + W_LEFT + "TypeError" + W_RIGHT
        + "|" + W_LEFT + "SyntaxError" + W_RIGHT,
        body,
        re.IGNORECASE,
    ):
        return "outer_code"
    return "outer_runtime"


def _calls_by_id(events: Sequence[dict[str, Any]]) -> dict[str, str]:
    calls: dict[str, str] = {}
    for event in events:
        if event.get("type") != "tool/call":
            continue
        data = event.get("data") or {}
        call_id = data.get("callId")
        name = data.get("name")
        if isinstance(call_id, str) and isinstance(name, str):
            calls[call_id] = name
    return calls


def _collect_dispatch_for_run(link: dict[str, Any], events: Sequence[dict[str, Any]] | None) -> dict[str, Any]:
    base = {"rid": link["rid"], "arm": link["arm"], "task": link["task"]}
    if events is None:
        return {**base, "status": "unavailable", "reason": "session events missing"}
    calls = _calls_by_id(events)
    started = 0
    completed = 0
    by_tool: dict[str, dict[str, Any]] = defaultdict(lambda: {
        "total": 0, "ok": 0, "parameter_validation": 0,
        "runtime_tool": 0, "interface": 0, "unclassified": 0,
        "runtime_kind": Counter(),
    })
    error_events: list[dict[str, Any]] = []
    discovery = {"search_tools": 0, "describe_tools": 0}
    for event in events:
        event_type = event.get("type")
        if event_type == "tool/ptc-dispatch-start":
            started += 1
            continue
        if event_type != "tool/ptc-dispatch":
            continue
        completed += 1
        data = event.get("data") or {}
        name = str(data.get("name") or "<unknown>")
        text = _content_text(data.get("content"))
        if not text:
            text = _content_text(data.get("error"))
        classification = classify_nested_error(text, data.get("isError"))
        bucket = by_tool[name]
        bucket["total"] += 1
        if classification == "ok":
            bucket["ok"] += 1
        else:
            bucket[classification] += 1
            error_events.append({
                "time": event.get("time"),
                "tool": name,
                "class": classification,
                "runtime_kind": _runtime_kind(text) if classification == "runtime_tool" else None,
            })
        if name in discovery:
            discovery[name] += 1

    outer_calls = 0
    outer_errors: list[dict[str, Any]] = []
    for event in events:
        if event.get("type") != "tool/result":
            continue
        data = event.get("data") or {}
        message = data.get("message") or {}
        if not isinstance(message, dict):
            continue
        source = message.get("source") or {}
        call_id = message.get("toolCallId") or (source.get("callId") if isinstance(source, dict) else None)
        name = calls.get(call_id)
        if name != "run_code":
            continue
        outer_calls += 1
        if message.get("isError") is not True:
            continue
        text = _content_text(message.get("content"))
        classification = classify_outer_error(text)
        outer_errors.append({
            "time": event.get("time"),
            "class": classification,
            "runtime_kind": _runtime_kind(text) if classification == "outer_runtime" else None,
        })

    parameter = sum(bucket["parameter_validation"] for bucket in by_tool.values())
    runtime = sum(bucket["runtime_tool"] for bucket in by_tool.values())
    interface = sum(bucket["interface"] for bucket in by_tool.values())
    unclassified = sum(bucket["unclassified"] for bucket in by_tool.values())
    total_errors = parameter + runtime + interface + unclassified
    outer_code = sum(1 for item in outer_errors if item["class"] == "outer_code")
    outer_parameter = sum(1 for item in outer_errors if item["class"] == "outer_parameter")
    outer_runtime = sum(1 for item in outer_errors if item["class"] == "outer_runtime")
    normalized_by_tool = {
        name: {
            **{key: value for key, value in bucket.items() if key != "runtime_kind"},
            "runtime_kind": dict(sorted(bucket["runtime_kind"].items())),
            "parameter_error_rate": (
                bucket["parameter_validation"] / bucket["total"] if bucket["total"] else None
            ),
        }
        for name, bucket in sorted(by_tool.items())
    }
    return {
        **base,
        "status": "ok",
        "started": started,
        "completed": completed,
        "incomplete": max(0, started - completed),
        "total_errors": total_errors,
        "parameter_errors": parameter,
        "runtime_tool_errors": runtime,
        "interface_errors": interface,
        "unclassified_errors": unclassified,
        "parameter_error_rate": parameter / completed if completed else None,
        "dispatch_error_rate": total_errors / completed if completed else None,
        "by_tool": normalized_by_tool,
        "error_events": error_events,
        "discovery_dispatches": discovery,
        "outer_run_code": {
            "calls": outer_calls,
            "errors": len(outer_errors),
            "code_errors": outer_code,
            "parameter_errors": outer_parameter,
            "runtime_errors": outer_runtime,
            "code_error_rate": outer_code / outer_calls if outer_calls else None,
            "error_events": outer_errors,
        },
    }


def _collect_dispatches(ctx: dict[str, Any]) -> dict[str, Any]:
    runs_out: dict[str, Any] = {}
    for rid, link in ctx["links"].items():
        runs_out[rid] = _collect_dispatch_for_run(link, ctx["events_by_rid"].get(rid))

    arms: dict[str, Any] = {}
    for arm in ("ptc", "stable"):
        entries = [entry for entry in runs_out.values() if entry["arm"] == arm]
        ok = [entry for entry in entries if entry["status"] == "ok"]
        if not ok:
            arms[arm] = {"status": "unavailable", "runs": len(entries)}
            continue
        total = sum(entry["completed"] for entry in ok)
        parameter = sum(entry["parameter_errors"] for entry in ok)
        runtime = sum(entry["runtime_tool_errors"] for entry in ok)
        interface = sum(entry["interface_errors"] for entry in ok)
        unclassified = sum(entry["unclassified_errors"] for entry in ok)
        errors = parameter + runtime + interface + unclassified
        outer_calls = sum(entry["outer_run_code"]["calls"] for entry in ok)
        outer_code = sum(entry["outer_run_code"]["code_errors"] for entry in ok)
        by_tool: dict[str, dict[str, Any]] = {}
        for entry in ok:
            for name, bucket in entry["by_tool"].items():
                target = by_tool.setdefault(name, {
                    "total": 0, "ok": 0, "parameter_validation": 0,
                    "runtime_tool": 0, "interface": 0, "unclassified": 0,
                })
                for key in target:
                    target[key] += bucket.get(key, 0)
        for target in by_tool.values():
            target["parameter_error_rate"] = (
                target["parameter_validation"] / target["total"] if target["total"] else None
            )
            target["error_rate"] = (
                (
                    target["parameter_validation"]
                    + target["runtime_tool"]
                    + target["interface"]
                    + target["unclassified"]
                )
                / target["total"]
                if target["total"] else None
            )
        arms[arm] = {
            "status": "partial" if len(ok) != len(entries) else "ok",
            "runs": len(entries),
            "session_runs": len(ok),
            "nested": {
                "started": sum(entry["started"] for entry in ok),
                "completed": total,
                "incomplete": sum(entry["incomplete"] for entry in ok),
                "denominator_scope": "all completed nested PTC dispatches; events lacking isError remain unclassified", 
                "errors": errors,
                "parameter_errors": parameter,
                "runtime_tool_errors": runtime,
                "interface_errors": interface,
                "unclassified_errors": unclassified,
                "parameter_error_rate": parameter / total if total else None,
                "dispatch_error_rate": errors / total if total else None,
                "by_tool": dict(sorted(by_tool.items())),
            },
            "outer_run_code": {
                "calls": outer_calls,
                "code_errors": outer_code,
                "code_error_rate": outer_code / outer_calls if outer_calls else None,
                "note": "outer run_code failures are excluded from the nested denominator",
            },
            "discovery_dispatches": {
                key: sum(entry["discovery_dispatches"][key] for entry in ok)
                for key in ("search_tools", "describe_tools")
            },
        }
    return {
        "status": "ok" if all(arm["status"] == "ok" for arm in arms.values()) else "partial",
        "runs": runs_out,
        "arms": arms,
    }


# ---------------------------------------------------------------------------
# Character metrics
# ---------------------------------------------------------------------------


def _character_metrics_for_events(events: Sequence[dict[str, Any]] | None) -> dict[str, Any]:
    if events is None:
        return {"status": "unavailable", "reason": "session events missing"}
    reasoning_chars = 0
    visible_text_chars = 0
    tool_argument_chars = 0
    reasoning_blocks = 0
    assistant_messages = 0
    tool_calls = 0
    for event in events:
        event_type = event.get("type")
        if event_type == "tool/call":
            tool_calls += 1
            continue
        if event_type != "assistant/message":
            continue
        message = (event.get("data") or {}).get("message") or {}
        if not isinstance(message, dict):
            continue
        assistant_messages += 1
        for content in message.get("content") or []:
            if not isinstance(content, dict):
                continue
            kind = content.get("type")
            if kind == "reasoning":
                reasoning_blocks += 1
                reasoning_chars += len(content.get("text") or "")
            elif kind == "tool-call":
                value = content.get("arguments")
                if isinstance(value, str):
                    tool_argument_chars += len(value)
                elif isinstance(value, (dict, list)):
                    tool_argument_chars += len(json.dumps(value, ensure_ascii=False, sort_keys=True))
            elif kind == "text":
                visible_text_chars += len(content.get("text") or "")
    return {
        "status": "ok",
        "reasoning_chars": reasoning_chars,
        "visible_text_chars": visible_text_chars,
        "tool_argument_chars": tool_argument_chars,
        "reasoning_blocks": reasoning_blocks,
        "assistant_messages": assistant_messages,
        "tool_calls": tool_calls,
    }


# ---------------------------------------------------------------------------
# Costs, first request, cold/warm, retries and recovery
# ---------------------------------------------------------------------------


def _token_fields(row: Mapping[str, Any]) -> dict[str, int] | None:
    input_tokens = _number(row.get("input_tokens"))
    output_tokens = _number(row.get("output_tokens"))
    cache_read = _number(row.get("cache_read_input_tokens"))
    cache_write = _number(row.get("cache_creation_input_tokens"))
    if input_tokens is None or output_tokens is None:
        return None
    return {
        "input_tokens": input_tokens,
        "output_tokens": output_tokens,
        "cache_read_input_tokens": cache_read if cache_read is not None else 0,
        "cache_creation_input_tokens": cache_write if cache_write is not None else 0,
    }


def request_cost(row: Mapping[str, Any], pricing: Mapping[str, float] | None = None) -> dict[str, Any] | None:
    """Price one proxy record exactly as L1 does, with a component breakdown."""

    prices = _pricing(pricing)
    tokens = _token_fields(row)
    if tokens is None:
        return None
    cache_read = tokens["cache_read_input_tokens"]
    cache_write = tokens["cache_creation_input_tokens"]
    input_tokens = tokens["input_tokens"]
    path = str(row.get("path", ""))
    if "chat/completions" in path:
        uncached = input_tokens - cache_read
        if uncached < 0:
            return None
    else:
        uncached = input_tokens + cache_write
    cache_hit_cost = cache_read * prices["cache_hit"] / 1_000_000
    cache_miss_cost = uncached * prices["cache_miss"] / 1_000_000
    output_cost = tokens["output_tokens"] * prices["output"] / 1_000_000
    return {
        "total": cache_hit_cost + cache_miss_cost + output_cost,
        "cache_hit": cache_hit_cost,
        "cache_miss": cache_miss_cost,
        "output": output_cost,
        "cache_miss_tokens": uncached,
        **tokens,
    }


def _run_usage_summary(rows: Sequence[dict[str, Any]] | None, pricing: Mapping[str, float]) -> dict[str, Any]:
    if rows is None:
        return {"status": "unavailable", "reason": "usage log missing"}
    if not rows:
        return {"status": "unavailable", "reason": "no proxy requests recorded"}
    costs = [request_cost(row, pricing) for row in rows]
    if any(cost is None for cost in costs):
        return {
            "status": "unavailable",
            "reason": "one or more proxy records lack valid provider token fields",
            "requests": len(rows),
        }
    ordered = sorted(rows, key=lambda row: float(row.get("ts", 0.0)))
    primary = next((row for row in ordered if row.get("tools_len") == 1), None)
    first = primary or ordered[0]
    first_cost = request_cost(first, pricing)
    first_tokens = _token_fields(first)
    total_cost = sum(cost["total"] for cost in costs if cost)
    total_tokens = {
        key: sum(cost[key] for cost in costs if cost)
        for key in ("input_tokens", "output_tokens", "cache_read_input_tokens", "cache_creation_input_tokens")
    }
    cache_hit_cost = sum(cost["cache_hit"] for cost in costs if cost)
    cache_miss_cost = sum(cost["cache_miss"] for cost in costs if cost)
    output_cost = sum(cost["output"] for cost in costs if cost)
    cold = first_tokens is not None and first_tokens["cache_read_input_tokens"] == 0
    first_request_premium = 0.0
    if first_tokens is not None:
        first_request_premium = (
            (first_tokens["input_tokens"] + first_tokens["cache_creation_input_tokens"])
            * (pricing["cache_miss"] - pricing["cache_hit"])
            / 1_000_000
        )
    cold_premium = first_request_premium if cold else 0.0
    return {
        "status": "ok",
        "requests": len(rows),
        "total_cost": total_cost,
        "cache_hit_cost": cache_hit_cost,
        "cache_miss_cost": cache_miss_cost,
        "output_cost": output_cost,
        "tokens": total_tokens,
        "first_request": {
            "ts": first.get("ts"),
            "tools_len": first.get("tools_len"),
            "search_tools": first.get("search_tools"),
            "describe_tools": first.get("describe_tools"),
            "sys_chars": first.get("sys_chars"),
            "status_code": first.get("status"),
            "duration_s": first.get("dur_s"),
            "cold": cold,
            "cache_state": "cold" if cold else "warm",
            "tokens": first_tokens,
            "cost": first_cost["total"] if first_cost else None,
            "cost_parts": first_cost,
            "cold_start_premium": cold_premium if cold else 0.0,
            "first_request_uncached_premium": first_request_premium,
        },
        "cold_premium": cold_premium,
        "first_request_premium": first_request_premium,
        "cost_excluding_first_request_premium": total_cost - first_request_premium,
        "non_200_requests": sum(1 for row in rows if row.get("status") not in (None, 200)),
    }


def _recovery_metrics_for_run(
    rows: Sequence[dict[str, Any]],
    events: Sequence[dict[str, Any]] | None,
    pricing: Mapping[str, float],
    retried: int,
) -> dict[str, Any]:
    status_rows = [row for row in rows if row.get("status") not in (None, 200)]
    failed_cost = 0.0
    failed_output = 0
    failed_requests = 0
    failed_ok = True
    for row in status_rows:
        cost = request_cost(row, pricing)
        tokens = _token_fields(row)
        if cost is None or tokens is None:
            failed_ok = False
            break
        failed_cost += cost["output"]
        failed_output += tokens["output_tokens"]
        failed_requests += 1

    if status_rows:
        provider = {
            "status": "proxy_non_200" if failed_ok else "unavailable",
            "requests": failed_requests,
            "output_tokens": failed_output if failed_ok else None,
            "output_cost": failed_cost if failed_ok else None,
        }
    elif retried == 0:
        provider = {"status": "none_observed", "requests": 0, "output_tokens": 0, "output_cost": 0.0}
    else:
        provider = {
            "status": "unavailable",
            "reason": "result reports provider retries but no non-200 proxy record identifies which output tokens were retries",
        }

    if events is None:
        recovery: dict[str, Any] = {"status": "unavailable", "reason": "session events missing"}
    elif not rows:
        recovery = {"status": "unavailable", "reason": "no proxy requests available for a recovery window"}
    else:
        error_times: list[float] = []
        success_times: list[float] = []
        for event in events:
            event_type = event.get("type")
            time_value = event.get("time")
            if not isinstance(time_value, (int, float)):
                continue
            if event_type == "tool/ptc-dispatch":
                data = event.get("data") or {}
                if data.get("isError") is True:
                    error_times.append(float(time_value))
                elif data.get("isError") is False:
                    success_times.append(float(time_value))
            elif event_type == "tool/result":
                message = (event.get("data") or {}).get("message") or {}
                if isinstance(message, dict) and message.get("isError") is True:
                    error_times.append(float(time_value))
                elif isinstance(message, dict):
                    success_times.append(float(time_value))
        if not error_times:
            recovery = {"status": "none_observed", "requests": 0, "output_tokens": 0, "output_cost": 0.0}
        else:
            end_ms = max(float(row.get("ts", 0.0)) * 1000 for row in rows)
            intervals: list[list[float]] = []
            unbounded = 0
            for error_time in sorted(error_times):
                later = [time for time in success_times if time > error_time]
                if later:
                    end = min(later)
                else:
                    end = end_ms
                    unbounded += 1
                if end > error_time:
                    intervals.append([error_time, end])
            merged: list[list[float]] = []
            for start, end in sorted(intervals):
                if merged and start <= merged[-1][1]:
                    merged[-1][1] = max(merged[-1][1], end)
                else:
                    merged.append([start, end])
            selected: list[dict[str, Any]] = []
            for row in rows:
                ts_ms = float(row.get("ts", 0.0)) * 1000
                if any(start < ts_ms <= end for start, end in merged):
                    selected.append(row)
            costs = [request_cost(row, pricing) for row in selected]
            if any(cost is None for cost in costs):
                recovery = {
                    "status": "unavailable",
                    "reason": "recovery request lacks valid provider tokens",
                    "errors": len(error_times),
                }
            else:
                recovery = {
                    "status": "proxy",
                    "reason": "requests started between a recorded tool error and the next success",
                    "errors": len(error_times),
                    "windows": len(merged),
                    "unbounded_windows": unbounded,
                    "requests": len(selected),
                    "output_tokens": sum(
                        _token_fields(row)["output_tokens"] for row in selected if _token_fields(row)
                    ),
                    "output_cost": sum(cost["output"] for cost in costs if cost),
                }
    return {
        "status": "ok" if provider["status"] != "unavailable" and recovery.get("status") != "unavailable" else "partial",
        "provider_retry": provider,
        "tool_error_recovery": recovery,
        "reported_provider_retries": retried,
    }


def _collect_request_diagnostics(ctx: dict[str, Any], pricing: Mapping[str, float]) -> dict[str, Any]:
    runs_out: dict[str, Any] = {}
    for rid, link in ctx["links"].items():
        rows = ctx["usage_by_rid"].get(link["arm"], {}).get(rid)
        result = ctx["results"].get((link["arm"], rid)) or {}
        retried = result.get("retried")
        retried_value = retried if isinstance(retried, int) and not isinstance(retried, bool) and retried >= 0 else 0
        usage = _run_usage_summary(rows, pricing)
        recovery = _recovery_metrics_for_run(rows or [], ctx["events_by_rid"].get(rid), pricing, retried_value)
        runs_out[rid] = {
            "rid": rid,
            "arm": link["arm"],
            "task": link["task"],
            "usage": usage,
            "retry_recovery": recovery,
        }

    arms: dict[str, Any] = {}
    for arm in ("ptc", "stable"):
        entries = [entry for entry in runs_out.values() if entry["arm"] == arm]
        usage_ok = [entry for entry in entries if entry["usage"]["status"] == "ok"]
        results_for_arm = [
            ctx["results"].get((arm, rid)) or {}
            for rid in (entry["rid"] for entry in entries)
        ]
        retried_total = sum(
            item.get("retried") for item in results_for_arm
            if isinstance(item.get("retried"), int) and not isinstance(item.get("retried"), bool)
        )
        total_cost = _sum_or_none(entry["usage"].get("total_cost") for entry in entries)
        total_requests = sum(entry["usage"].get("requests", 0) for entry in usage_ok)
        first_cost_total = _sum_or_none(entry["usage"].get("first_request", {}).get("cost") for entry in usage_ok)
        cold_runs = sum(1 for entry in usage_ok if entry["usage"]["first_request"].get("cold"))
        warm_runs = len(usage_ok) - cold_runs
        cold_premium_total = sum(
            float(entry["usage"].get("cold_premium") or 0.0) for entry in usage_ok
        )
        first_premium_total = sum(
            float(entry["usage"].get("first_request_premium") or 0.0) for entry in usage_ok
        )
        complete_usage = len(usage_ok) == len(entries)
        cold_cost = (
            sum(
                float(entry["usage"].get("total_cost") or 0.0)
                for entry in usage_ok if entry["usage"]["first_request"].get("cold")
            ) if complete_usage else None
        )
        warm_cost = (
            sum(
                float(entry["usage"].get("total_cost") or 0.0)
                for entry in usage_ok if not entry["usage"]["first_request"].get("cold")
            ) if complete_usage else None
        )
        first_token_totals = {
            "cache_read": sum(
                (entry["usage"]["first_request"].get("tokens") or {}).get("cache_read_input_tokens", 0)
                for entry in usage_ok
            ),
            "input": sum(
                (entry["usage"]["first_request"].get("tokens") or {}).get("input_tokens", 0)
                for entry in usage_ok
            ),
            "output": sum(
                (entry["usage"]["first_request"].get("tokens") or {}).get("output_tokens", 0)
                for entry in usage_ok
            ),
        }
        first_prompt_total = (
            first_token_totals["cache_read"] + first_token_totals["input"]
        )
        component_totals = {
            key: _sum_or_none(entry["usage"].get(key) for entry in usage_ok)
            for key in ("cache_hit_cost", "cache_miss_cost", "output_cost")
        }
        token_totals = {
            key: _sum_or_none(entry["usage"].get("tokens", {}).get(key) for entry in usage_ok)
            for key in ("input_tokens", "output_tokens", "cache_read_input_tokens", "cache_creation_input_tokens")
        }
        passed = [ctx["results"].get((arm, entry["rid"])) or {} for entry in entries]
        pass_values = [
            row.get("pass") for row in passed
            if isinstance(row.get("pass"), bool)
        ]
        recovery_entries = [
            entry["retry_recovery"]["tool_error_recovery"]
            for entry in entries
            if entry["retry_recovery"]["tool_error_recovery"].get("status") in {"proxy", "none_observed"}
        ]
        recovery_cost = _sum_or_none(item.get("output_cost") for item in recovery_entries)
        recovery_tokens = _sum_or_none(item.get("output_tokens") for item in recovery_entries)
        provider_statuses = Counter(
            entry["retry_recovery"]["provider_retry"]["status"] for entry in entries
        )
        arms[arm] = {
            "status": "ok" if len(usage_ok) == len(entries) else "partial",
            "runs": len(entries),
            "usage_runs": len(usage_ok),
            "passes": sum(pass_values),
            "graded_runs": len(pass_values),
            "pass_rate": (sum(pass_values) / len(pass_values)) if pass_values else None,
            "requests": total_requests,
            "cost": {
                "status": "ok" if total_cost is not None else "unavailable",
                "total_cny": _round(total_cost),
                "cache_hit_cny": _round(component_totals["cache_hit_cost"]),
                "cache_miss_cny": _round(component_totals["cache_miss_cost"]),
                "output_cny": _round(component_totals["output_cost"]),
                "per_request_cny": _round(_share(total_cost, total_requests)),
                "per_pass_cny": _round(_share(total_cost, sum(pass_values))),
            },
            "tokens": token_totals,
            "first_request": {
                "cold_runs": cold_runs,
                "warm_runs": warm_runs,
                "cold_cost_cny": _round(cold_cost),
                "warm_cost_cny": _round(warm_cost),
                "first_request_cost_total_cny": _round(first_cost_total),
                "cold_start_premium_cny": _round(cold_premium_total),
                "first_request_uncached_premium_cny": _round(first_premium_total),
                "cost_excluding_first_request_premium_cny": _round(
                    total_cost - first_premium_total if total_cost is not None else None
                ),
                "first_request_cache_read_tokens": first_token_totals["cache_read"],
                "first_request_input_tokens": first_token_totals["input"],
                "first_request_output_tokens": first_token_totals["output"],
                "first_request_cache_hit_share": (
                    first_token_totals["cache_read"] / first_prompt_total if first_prompt_total else None
                ),
                "cold_state_definition": "first request cache_read_input_tokens == 0",
                "premium_definition": "first request (input + cache_creation) re-priced from miss to hit; cold_start is the subset whose first request had zero cache read",
            },
            "retry_recovery": {
                "reported_provider_retries": retried_total,
                "provider_retry_statuses": dict(sorted(provider_statuses.items())),
                "tool_error_recovery_output_cost_cny": _round(recovery_cost),
                "tool_error_recovery_output_tokens": recovery_tokens,
                "note": "recovery cost is a proxy for requests between a recorded error and the next success; no replay is used",
            },
        }
    return {"runs": runs_out, "arms": arms, "pricing_cny_per_mtok": dict(pricing)}


# ---------------------------------------------------------------------------
# Provider audit reasoning alignment
# ---------------------------------------------------------------------------


def _audit_usage(row: Mapping[str, Any]) -> dict[str, Any]:
    raw = row.get("usage")
    if raw is None:
        origin = row.get("originLog") or {}
        raw = origin.get("usage") if isinstance(origin, dict) else None
    if isinstance(raw, str):
        try:
            usage = json.loads(raw)
        except json.JSONDecodeError as error:
            raise AuditAlignmentError("audit row has malformed usage JSON") from error
    elif isinstance(raw, dict):
        usage = raw
    else:
        usage = {}
    input_tokens = _number(usage.get("input_tokens"))
    output_tokens = _number(usage.get("output_tokens"))
    if input_tokens is None or output_tokens is None:
        formatted = {
            item.get("key"): item.get("value")
            for item in row.get("formattedUsages", [])
            if isinstance(item, dict)
        }
        input_tokens = _number(formatted.get("input_tokens"))
        output_tokens = _number(formatted.get("output_tokens"))
    prompt_details = usage.get("prompt_tokens_details") or {}
    output_details = usage.get("output_tokens_details") or usage.get("completion_tokens_details") or {}
    cached = _number(prompt_details.get("cached_tokens"))
    if cached is None:
        cached = _number(usage.get("cache_read_input_tokens"))
    reasoning = _number(output_details.get("reasoning_tokens"))
    if reasoning is None:
        reasoning = _number(usage.get("reasoning_tokens"))
    text_tokens = _number(output_details.get("text_tokens"))
    return {
        "input_tokens": input_tokens,
        "output_tokens": output_tokens,
        "cached_tokens": cached if cached is not None else 0,
        "reasoning_tokens": reasoning,
        "reasoning_reported": reasoning is not None,
        "text_tokens": text_tokens,
    }


def _audit_start_ms(row: Mapping[str, Any]) -> int:
    value = row.get("startTime")
    if isinstance(value, str):
        try:
            value = int(value)
        except ValueError:
            value = None
    if isinstance(value, int) and not isinstance(value, bool):
        return value
    origin = row.get("originLog") or {}
    raw = origin.get("start_unix_timestamp") if isinstance(origin, dict) else None
    if isinstance(raw, str) and raw.isdigit():
        return int(raw)
    raise AuditAlignmentError("audit row lacks a numeric startTime")


def _audit_key(row: Mapping[str, Any]) -> str | None:
    value = row.get("apikeyId")
    if value is None:
        origin = row.get("originLog") or {}
        value = origin.get("apikey_id") if isinstance(origin, dict) else None
    return str(value) if value is not None else None


def _proxy_key(row: Mapping[str, Any]) -> tuple[int, int, int]:
    tokens = _token_fields(row)
    if tokens is None:
        raise AuditAlignmentError("proxy record lacks valid provider tokens")
    return (
        tokens["input_tokens"] + tokens["cache_read_input_tokens"] + tokens["cache_creation_input_tokens"],
        tokens["output_tokens"],
        tokens["cache_read_input_tokens"],
    )


def _audit_match_key(row: Mapping[str, Any]) -> tuple[int | None, int | None, int]:
    usage = _audit_usage(row)
    return (usage["input_tokens"], usage["output_tokens"], usage["cached_tokens"])


def align_provider_reasoning(
    proxy_rows: Sequence[Mapping[str, Any]],
    audit_rows: Sequence[Mapping[str, Any]],
    *,
    max_skew_s: float = MAX_ALIGN_SKEW_S,
    allow_reorder: bool = True,
    include_requests: bool = False,
) -> dict[str, Any]:
    """Align audit rows to proxy requests and extract reasoning tokens.

    A strict timestamp-order alignment is attempted first.  If it fails only
    because two near-concurrent requests (for example an auxiliary title
    request) reached the provider in the opposite order, a deterministic
    key-matching pass is tried within max_skew_s.  The call fails closed unless
    every proxy request has exactly one audit row with identical
    input/output/cache token counts.
    """

    if not proxy_rows:
        raise AuditAlignmentError("no proxy records to align")
    if len(proxy_rows) != len(audit_rows):
        raise AuditAlignmentError(
            f"audit/proxy count mismatch: {len(audit_rows)} audit rows for {len(proxy_rows)} proxy requests"
        )
    proxies = sorted(proxy_rows, key=lambda row: float(row.get("ts", 0.0)))
    audits = sorted(audit_rows, key=_audit_start_ms)
    paired: list[tuple[Mapping[str, Any], Mapping[str, Any]]] = []
    alignment = "strict_order"
    repairs = 0
    strict = all(_proxy_key(proxy) == _audit_match_key(audit) for proxy, audit in zip(proxies, audits))
    if strict:
        paired = list(zip(proxies, audits))
    else:
        if not allow_reorder:
            raise AuditAlignmentError("strict ordered audit/proxy token alignment failed")
        unused = set(range(len(audits)))
        for proxy in proxies:
            key = _proxy_key(proxy)
            proxy_ts = float(proxy.get("ts", 0.0))
            matches = [
                index for index in unused
                if _audit_match_key(audits[index]) == key
                and abs(_audit_start_ms(audits[index]) / 1000.0 - proxy_ts) <= max_skew_s
            ]
            if not matches:
                raise AuditAlignmentError(
                    f"no audit row matches proxy request at {proxy_ts:.3f} "
                    f"(input/output/cache={key}); refusing to guess"
                )
            index = min(
                matches,
                key=lambda candidate: (
                    abs(_audit_start_ms(audits[candidate]) / 1000.0 - proxy_ts),
                    candidate,
                ),
            )
            unused.remove(index)
            paired.append((proxy, audits[index]))
        if unused:
            raise AuditAlignmentError(f"{len(unused)} audit rows remain unassigned")
        alignment = "stable_greedy_reorder"
        audit_positions = {id(audit): position for position, audit in enumerate(audits)}
        repairs = sum(
            1 for position, (_proxy, audit) in enumerate(paired)
            if audit_positions[id(audit)] != position
        )

    reasoning_total = 0
    other_output_total = 0
    output_total = 0
    input_total = 0
    cached_total = 0
    reported = 0
    missing = 0
    max_skew = 0.0
    requests: list[dict[str, Any]] = []
    for proxy, audit in paired:
        usage = _audit_usage(audit)
        output = usage["output_tokens"]
        reasoning = usage["reasoning_tokens"]
        if output is None:
            raise AuditAlignmentError("audit row lacks output_tokens after matching")
        if reasoning is not None:
            if reasoning > output:
                raise AuditAlignmentError(
                    f"audit reasoning_tokens {reasoning} exceeds output_tokens {output}; refusing inconsistent page"
                )
            other = output - reasoning
            reported += 1
        else:
            reasoning = 0
            other = output
            missing += 1
        proxy_ts = float(proxy.get("ts", 0.0))
        skew = abs(_audit_start_ms(audit) / 1000.0 - proxy_ts)
        max_skew = max(max_skew, skew)
        if skew > max_skew_s:
            raise AuditAlignmentError(
                f"audit/proxy pair skew {skew:.3f}s exceeds {max_skew_s}s; refusing alignment"
            )
        input_total += usage["input_tokens"] or 0
        cached_total += usage["cached_tokens"]
        output_total += output
        reasoning_total += reasoning
        other_output_total += other
        if include_requests:
            requests.append({
                "proxy_ts": proxy_ts,
                "audit_start_time_ms": _audit_start_ms(audit),
                "output_tokens": output,
                "reasoning_tokens": reasoning,
                "other_output_tokens": other,
                "reasoning_reported": usage["reasoning_reported"],
                "cache_read_input_tokens": usage["cached_tokens"],
            })
    result = {
        "status": "ok",
        "requests": len(paired),
        "alignment": alignment,
        "order_repairs": repairs,
        "max_skew_s": _round(max_skew, 6),
        "input_tokens": input_total,
        "cache_read_input_tokens": cached_total,
        "output_tokens": output_total,
        "reasoning_tokens": reasoning_total,
        "other_output_tokens": other_output_total,
        "reasoning_share_of_output": reasoning_total / output_total if output_total else None,
        "reasoning_reported_requests": reported,
        "reasoning_missing_requests": missing,
        "reasoning_tokens_complete": missing == 0,
        "reasoning_tokens_lower_bound": missing > 0,
        "reasoning_upper_bound_tokens": output_total,
        "other_output_tokens_upper_bound": other_output_total,
        "reasoning_missing_treated_as_zero": True,
        "note": "absent reasoning_tokens is treated as zero reasoning for that provider request; the count of such requests is reported and reasoning_tokens is a lower bound when that count is nonzero",
    }
    if include_requests:
        result["requests_detail"] = requests
    return result


def _load_audit_pages(paths: Sequence[Path]) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for path in paths:
        value = _read_json(path)
        if isinstance(value, dict):
            items = value.get("list")
            if not isinstance(items, list):
                raise DeepMetricsError(f"{path}: audit object lacks a list")
            rows.extend(item for item in items if isinstance(item, dict))
        elif isinstance(value, list):
            rows.extend(item for item in value if isinstance(item, dict))
        else:
            raise DeepMetricsError(f"{path}: audit page is neither a list nor an object with list")
    deduped: dict[Any, dict[str, Any]] = {}
    for row in rows:
        request_id = row.get("modelRequestId")
        if not isinstance(request_id, str) or not request_id:
            request_id = (
                row.get("startTime"),
                row.get("apikeyId"),
                row.get("usage"),
            )
        deduped.setdefault(request_id, row)
    return sorted(deduped.values(), key=_audit_start_ms)


def _audit_paths_for_arm(runs: Path, arm: str, audit_globs: Mapping[str, str] | None) -> list[Path]:
    pattern = (audit_globs or {}).get(arm) or DEFAULT_AUDIT_GLOB.format(arm=arm)
    if os.path.isabs(pattern):
        matches = glob_module.glob(pattern)
    else:
        matches = glob_module.glob(str(runs / pattern))
    return sorted({Path(match) for match in matches if Path(match).is_file()})


def _infer_audit_key(
    rows: Sequence[Mapping[str, Any]],
    window_start_ms: float,
    window_end_ms: float,
    explicit: str | None,
) -> str:
    if explicit is not None:
        return explicit
    keys = Counter(
        key for key in (
            _audit_key(row) for row in rows
            if window_start_ms <= _audit_start_ms(row) <= window_end_ms
        )
        if key is not None
    )
    if len(keys) != 1:
        raise AuditAlignmentError(
            "cannot infer a single audit key for the arm's run window; "
            f"keys observed: {sorted(keys)}"
        )
    return next(iter(keys))


def _collect_reasoning(
    ctx: dict[str, Any],
    audit_globs: Mapping[str, str] | None,
    audit_keys: Mapping[str, str] | None,
) -> dict[str, Any]:
    runs = Path(ctx["runs_dir"])
    arms_out: dict[str, Any] = {}
    runs_out: dict[str, Any] = {}
    for arm in ("ptc", "stable"):
        links = [link for link in ctx["links"].values() if link["arm"] == arm]
        paths = _audit_paths_for_arm(runs, arm, audit_globs)
        if not paths:
            arms_out[arm] = {
                "status": "unavailable",
                "reason": "no per-key audit JSON pages found for this arm",
                "patterns": (audit_globs or {}).get(arm, DEFAULT_AUDIT_GLOB.format(arm=arm)),
            }
            continue
        try:
            rows = _load_audit_pages(paths)
        except DeepMetricsError as error:
            arms_out[arm] = {"status": "unavailable", "reason": str(error)}
            continue
        if not rows:
            arms_out[arm] = {"status": "unavailable", "reason": "audit pages contain no rows"}
            continue
        usage = ctx["usage_by_rid"].get(arm, {})
        run_intervals: list[tuple[dict[str, Any], list[dict[str, Any]], float, float]] = []
        for link in links:
            proxy_rows = usage.get(link["rid"])
            if not proxy_rows:
                continue
            start = min(float(row.get("ts", 0.0)) for row in proxy_rows) * 1000 - AUDIT_START_MARGIN_S * 1000
            end = max(float(row.get("ts", 0.0)) for row in proxy_rows) * 1000 + AUDIT_END_MARGIN_S * 1000
            run_intervals.append((link, proxy_rows, start, end))
        if not run_intervals:
            arms_out[arm] = {"status": "unavailable", "reason": "no proxy requests to align"}
            continue
        global_start = min(item[2] for item in run_intervals)
        global_end = max(item[3] for item in run_intervals)
        try:
            key = _infer_audit_key(rows, global_start, global_end, (audit_keys or {}).get(arm))
        except AuditAlignmentError as error:
            arms_out[arm] = {"status": "unavailable", "reason": str(error)}
            continue
        totals = {
            "requests": 0, "input_tokens": 0, "cache_read_input_tokens": 0,
            "output_tokens": 0, "reasoning_tokens": 0, "other_output_tokens": 0,
            "reasoning_reported_requests": 0, "reasoning_missing_requests": 0,
            "order_repairs": 0,
        }
        try:
            for link, proxy_rows, start, end in sorted(
                run_intervals, key=lambda item: min(float(row.get("ts", 0.0)) for row in item[1])
            ):
                candidates = [
                    row for row in rows
                    if _audit_key(row) == key and start <= _audit_start_ms(row) <= end
                ]
                if len(candidates) != len(proxy_rows):
                    raise AuditAlignmentError(
                        f"{arm}:{link['rid']}: {len(candidates)} audit rows for {len(proxy_rows)} proxy requests"
                    )
                aligned = align_provider_reasoning(proxy_rows, candidates)
                runs_out[link["rid"]] = {"status": "ok", **aligned}
                for field in totals:
                    totals[field] += aligned.get(field) or 0
        except AuditAlignmentError as error:
            arms_out[arm] = {
                "status": "failed_closed",
                "reason": str(error),
                "audit_paths": [str(path) for path in paths],
                "key_verified": True,
            }
            continue
        output_total = totals["output_tokens"]
        arms_out[arm] = {
            "status": "ok",
            "audit_paths": [str(path) for path in paths],
            "audit_rows": len(rows),
            "key_verified": True,
            **totals,
            "reasoning_share_of_output": (
                totals["reasoning_tokens"] / output_total if output_total else None
            ),
            "reasoning_tokens_complete": totals["reasoning_missing_requests"] == 0,
            "reasoning_tokens_lower_bound": totals["reasoning_missing_requests"] > 0,
            "reasoning_upper_bound_tokens": output_total,
            "note": "per-request alignment verifies provider input/output/cache tokens exactly; reasoning is a subset of output and is a lower bound when reasoning_missing_requests is nonzero",
        }
    return {
        "status": "ok" if all(arm.get("status") == "ok" for arm in arms_out.values()) else "partial",
        "arms": arms_out,
        "runs": runs_out,
    }


# ---------------------------------------------------------------------------
# Public one-section entry points
# ---------------------------------------------------------------------------


def collect_workspace_diffs(
    runs_dir: str | Path,
    bench_dir: str | Path | None = None,
    *,
    include_channels: bool = True,
) -> dict[str, Any]:
    """Exact final-vs-initial workspace diffs for every run in runs_dir."""

    return _collect_workspace_diffs(_load_context(runs_dir), bench_dir, include_channels)


def collect_dispatch_metrics(runs_dir: str | Path) -> dict[str, Any]:
    """All-tool nested dispatch parameter/runtime error metrics for runs_dir."""

    return _collect_dispatches(_load_context(runs_dir))


def collect_request_diagnostics(
    runs_dir: str | Path,
    *,
    pricing: Mapping[str, float] | None = None,
) -> dict[str, Any]:
    """Cold/warm first-request and retry/recovery diagnostics for runs_dir."""

    return _collect_request_diagnostics(_load_context(runs_dir), _pricing(pricing))


def collect_reasoning_metrics(
    runs_dir: str | Path,
    *,
    audit_globs: Mapping[str, str] | None = None,
    audit_keys: Mapping[str, str] | None = None,
) -> dict[str, Any]:
    """Provider-audit reasoning metrics for runs_dir."""

    return _collect_reasoning(_load_context(runs_dir), audit_globs, audit_keys)


# ---------------------------------------------------------------------------
# Task summaries and final assembly
# ---------------------------------------------------------------------------


def _task_summaries(runs: Sequence[dict[str, Any]]) -> list[dict[str, Any]]:
    grouped: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
    for run in runs:
        grouped[(run["task"], run["arm"])].append(run)
    summaries: list[dict[str, Any]] = []
    for (task, arm), entries in sorted(grouped.items()):
        pass_values = [
            entry["result"].get("pass") for entry in entries
            if isinstance(entry["result"].get("pass"), bool)
        ]
        usage_ok = [entry for entry in entries if entry["usage"]["status"] == "ok"]
        reasoning_ok = [entry for entry in entries if entry["reasoning"].get("status") == "ok"]
        workspace_ok = [entry for entry in entries if entry["workspace"].get("status") == "ok"]
        dispatch_ok = [entry for entry in entries if entry["dispatches"].get("status") == "ok"]
        summaries.append({
            "task": task,
            "arm": arm,
            "runs": len(entries),
            "graded_runs": len(pass_values),
            "pass_rate": sum(pass_values) / len(pass_values) if pass_values else None,
            "cost_cny": (
                _sum_or_none(entry["usage"].get("total_cost") for entry in usage_ok)
                if len(usage_ok) == len(entries) else None
            ),
            "requests": sum(entry["usage"].get("requests", 0) for entry in usage_ok),
            "output_tokens": (
                _sum_or_none(entry["usage"].get("tokens", {}).get("output_tokens") for entry in usage_ok)
                if len(usage_ok) == len(entries) else None
            ),
            "reasoning_tokens": (
                _sum_or_none(entry["reasoning"].get("reasoning_tokens") for entry in reasoning_ok)
                if len(reasoning_ok) == len(entries) else None
            ),
            "dispatch_status": "ok" if len(dispatch_ok) == len(entries) else "partial",
            "parameter_errors": (
                sum(entry["dispatches"].get("parameter_errors", 0) for entry in dispatch_ok)
                if len(dispatch_ok) == len(entries) else None
            ),
            "runtime_tool_errors": (
                sum(entry["dispatches"].get("runtime_tool_errors", 0) for entry in dispatch_ok)
                if len(dispatch_ok) == len(entries) else None
            ),
            "outer_code_errors": (
                sum(entry["dispatches"].get("outer_run_code", {}).get("code_errors", 0) for entry in dispatch_ok)
                if len(dispatch_ok) == len(entries) else None
            ),
            "workspace": {
                "status": "ok" if len(workspace_ok) == len(entries) else "partial",
                "added_files": sum(entry["workspace"].get("counts", {}).get("added", 0) for entry in workspace_ok),
                "modified_files": sum(entry["workspace"].get("counts", {}).get("modified", 0) for entry in workspace_ok),
                "deleted_files": sum(entry["workspace"].get("counts", {}).get("deleted", 0) for entry in workspace_ok),
                "added_bytes": sum(entry["workspace"].get("content_bytes", {}).get("added", 0) for entry in workspace_ok),
                "deleted_bytes": sum(entry["workspace"].get("content_bytes", {}).get("deleted", 0) for entry in workspace_ok),
            },
        })
    return summaries


def collect_deep_metrics(
    runs_dir: str | Path,
    *,
    bench_dir: str | Path | None = None,
    pricing: Mapping[str, float] | None = None,
    audit_globs: Mapping[str, str] | None = None,
    audit_keys: Mapping[str, str] | None = None,
    include_channels: bool = True,
) -> dict[str, Any]:
    """Collect every offline deep metric for one run directory."""

    prices = _pricing(pricing)
    ctx = _load_context(runs_dir)
    workspace = _collect_workspace_diffs(ctx, bench_dir, include_channels)
    dispatches = _collect_dispatches(ctx)
    requests = _collect_request_diagnostics(ctx, prices)
    reasoning = _collect_reasoning(ctx, audit_globs, audit_keys)

    runs_out: list[dict[str, Any]] = []
    for rid, link in sorted(
        ctx["links"].items(),
        key=lambda item: (item[1]["task"], item[1]["arm"], str(item[1]["rep"]), item[0]),
    ):
        result = ctx["results"].get((link["arm"], rid)) or {}
        usage = requests["runs"].get(rid, {}).get("usage", {"status": "unavailable"})
        retry_recovery = requests["runs"].get(rid, {}).get("retry_recovery", {"status": "unavailable"})
        dispatch = dispatches["runs"].get(rid, {"status": "unavailable"})
        characters = _character_metrics_for_events(ctx["events_by_rid"].get(rid))
        run_workspace = workspace["runs"].get(rid, {"status": "unavailable"})
        run_reasoning = reasoning["runs"].get(rid, {
            "status": "unavailable",
            "reason": reasoning["arms"].get(link["arm"], {}).get("reason", "audit not available for this arm"),
        })
        reasons = run_reasoning.get("reasoning_tokens")
        reasoning_chars = characters.get("reasoning_chars")
        run = {
            "rid": rid,
            "arm": link["arm"],
            "task": link["task"],
            "rep": link["rep"],
            "result": {
                "status": result.get("status"),
                "pass": result.get("pass") if isinstance(result.get("pass"), bool) else None,
                "graded": result.get("graded"),
                "wall_s": result.get("wall_s"),
                "retried": result.get("retried"),
                "provider_status": result.get("provider_status"),
                "provider_msg": result.get("provider_msg") or "",
            },
            "usage": usage,
            "cost": {
                "status": usage.get("status"),
                "total_cny": _round(usage.get("total_cost")),
                "cache_hit_cny": _round(usage.get("cache_hit_cost")),
                "cache_miss_cny": _round(usage.get("cache_miss_cost")),
                "output_cny": _round(usage.get("output_cost")),
            },
            "first_request": usage.get("first_request", {"status": "unavailable"}),
            "retry_recovery": retry_recovery,
            "dispatches": dispatch,
            "characters": characters,
            "workspace": run_workspace,
            "reasoning": run_reasoning,
        }
        if reasons is not None and reasoning_chars is not None:
            run["reasoning"]["reasoning_chars"] = reasoning_chars
            run["reasoning"]["reasoning_chars_per_reasoning_token"] = (
                reasoning_chars / reasons if reasons else None
            )
        runs_out.append(run)

    tasks = _task_summaries(runs_out)
    arms: dict[str, Any] = {}
    for arm in ("ptc", "stable"):
        arm_runs = [run for run in runs_out if run["arm"] == arm]
        arm_requests = requests["arms"][arm]
        arm_dispatches = dispatches["arms"][arm]
        arm_workspace = workspace["arms"].get(arm, {"status": "unavailable"})
        arm_reasoning = reasoning["arms"].get(arm, {"status": "unavailable"})
        arm_characters = [run["characters"] for run in arm_runs if run["characters"].get("status") == "ok"]
        character_totals = {
            key: sum(item.get(key, 0) for item in arm_characters)
            for key in ("reasoning_chars", "visible_text_chars", "tool_argument_chars", "reasoning_blocks")
        }
        arms[arm] = {
            "runs": len(arm_runs),
            "passed": arm_requests.get("passes"),
            "graded_runs": arm_requests.get("graded_runs"),
            "pass_rate": arm_requests.get("pass_rate"),
            "usage": arm_requests,
            "dispatches": arm_dispatches,
            "workspace": arm_workspace,
            "reasoning": {
                **arm_reasoning,
                **character_totals,
                "reasoning_chars_per_reasoning_token": (
                    character_totals["reasoning_chars"] / arm_reasoning["reasoning_tokens"]
                    if arm_reasoning.get("reasoning_tokens") else None
                ),
            },
            "channels": arm_workspace.get("channels", {"status": "unavailable"}),
        }

    limitations = [
        "Workspace metrics compare exact file content and sizes against the external DSH_BENCH_DIR task workspace; they do not prove which channel or command performed a change.",
        "Mutation-channel attribution is a textual heuristic over recorded arguments and top-level run_code source; no recorded shell command is replayed and no sandbox is used.",
        "Nested dispatch parameter-error rate is a recorded-error-content classification, not semantic correctness; errors without explicit validation wording stay runtime/tool errors.",
        "Outer run_code failures are counted separately and are excluded from the nested dispatch denominator.",
        "Provider audit alignment fails closed on count or token mismatch; absence of reasoning_tokens is treated as zero reasoning for that request and counted explicitly.",
        "Discovery exposure cost is unavailable because the recorded token counts cannot separate search_tools/describe_tools declaration cost from the rest of the stable system prompt.",
        "Retry/recovery cost is a proxy based on non-200 proxy records or requests between a recorded tool error and the next success; it is not provider retry accounting.",
        "Static CPU-only workspace diffs cannot attribute direct filesystem writes inside a run_code program to individual files without replay.",
    ]
    return {
        "schema_version": SCHEMA_VERSION,
        "runs_dir": ctx["runs_dir"],
        "pricing_cny_per_mtok": dict(prices),
        "bench_dir": workspace.get("bench_dir"),
        "data_quality": {
            "workspace": workspace["status"],
            "dispatches": dispatches["status"],
            "usage": "ok" if all(arm["usage"]["status"] == "ok" for arm in arms.values()) else "partial",
            "reasoning": reasoning["status"],
            "sessions": "ok" if all(ctx["events_by_rid"].get(rid) is not None for rid in ctx["links"]) else "partial",
        },
        "workspace": workspace,
        "dispatch_errors": dispatches,
        "request_diagnostics": requests,
        "reasoning_audit": reasoning,
        "tasks": tasks,
        "arms": arms,
        "runs": runs_out,
        "discovery_exposure": {
            "status": "unavailable",
            "reason": (
                "search_tools/describe_tools are embedded in the stable system prompt/tool SDK; "
                "the archived provider token counts are aggregate and cannot isolate their declaration "
                "cost from the concurrent shorter-prompt difference without a controlled prefix-only measurement"
            ),
            "dispatches": {
                arm: dispatches["arms"][arm].get("discovery_dispatches", {})
                for arm in ("ptc", "stable")
            },
            "note": "dispatch counts are identifiable; exposure cost is not and is not estimated",
        },
        "limitations": limitations,
    }


def compare_deep_metrics(
    original_dir: str | Path,
    eager_dir: str | Path,
    **kwargs: Any,
) -> dict[str, Any]:
    """Collect two run directories and emit task/arm deltas for original vs eager."""

    original = collect_deep_metrics(original_dir, **kwargs)
    eager = collect_deep_metrics(eager_dir, **kwargs)
    original_tasks = {(item["task"], item["arm"]): item for item in original["tasks"]}
    eager_tasks = {(item["task"], item["arm"]): item for item in eager["tasks"]}
    keys = sorted(set(original_tasks) | set(eager_tasks))
    task_deltas: list[dict[str, Any]] = []
    metric_names = (
        "pass_rate", "cost_cny", "requests", "output_tokens", "reasoning_tokens",
        "parameter_errors", "runtime_tool_errors", "outer_code_errors",
    )
    for key in keys:
        before = original_tasks.get(key)
        after = eager_tasks.get(key)
        delta: dict[str, Any] = {}
        for metric in metric_names:
            left = before.get(metric) if before else None
            right = after.get(metric) if after else None
            delta[metric] = (
                right - left
                if isinstance(left, (int, float)) and isinstance(right, (int, float))
                else None
            )
        task_deltas.append({
            "task": key[0],
            "arm": key[1],
            "original": before,
            "eager": after,
            "delta": delta,
            "cost_ratio_eager_over_original": (
                after["cost_cny"] / before["cost_cny"]
                if before and after and before.get("cost_cny") not in (None, 0) and after.get("cost_cny") is not None
                else None
            ),
        })
    arm_deltas: dict[str, Any] = {}
    for arm in ("ptc", "stable"):
        before = original["arms"][arm]
        after = eager["arms"][arm]
        arm_deltas[arm] = {
            "pass_rate_delta": (
                after["pass_rate"] - before["pass_rate"]
                if before.get("pass_rate") is not None and after.get("pass_rate") is not None else None
            ),
            "cost_cny_delta": (
                after["usage"]["cost"]["total_cny"] - before["usage"]["cost"]["total_cny"]
                if before["usage"]["cost"]["total_cny"] is not None
                and after["usage"]["cost"]["total_cny"] is not None else None
            ),
            "cost_ratio": (
                after["usage"]["cost"]["total_cny"] / before["usage"]["cost"]["total_cny"]
                if before["usage"]["cost"]["total_cny"] not in (None, 0)
                and after["usage"]["cost"]["total_cny"] is not None else None
            ),
            "requests_delta": after["usage"].get("requests", 0) - before["usage"].get("requests", 0),
            "output_tokens_delta": (
                after["usage"]["tokens"]["output_tokens"] - before["usage"]["tokens"]["output_tokens"]
                if after["usage"]["tokens"]["output_tokens"] is not None
                and before["usage"]["tokens"]["output_tokens"] is not None else None
            ),
            "reasoning_tokens_delta": (
                after["reasoning"]["reasoning_tokens"] - before["reasoning"]["reasoning_tokens"]
                if after["reasoning"].get("reasoning_tokens") is not None
                and before["reasoning"].get("reasoning_tokens") is not None else None
            ),
        }
    missing: list[str] = []
    for label, report in (("original", original), ("eager", eager)):
        for key, value in report["data_quality"].items():
            if value != "ok":
                missing.append(f"{label}.{key}")
    return {
        "schema_version": SCHEMA_VERSION,
        "original": original,
        "eager": eager,
        "comparison": {
            "status": "ok" if not missing else "partial",
            "missing": missing,
            "data_quality": {
                "original": original["data_quality"],
                "eager": eager["data_quality"],
            },
            "tasks": task_deltas,
            "arms": arm_deltas,
            "note": "positive deltas mean the eager-write run directory is larger than the original run directory; null deltas mean the metric was unavailable rather than zero",
        },
    }


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def _parse_assignments(values: Sequence[str] | None, label: str) -> dict[str, str]:
    result: dict[str, str] = {}
    for value in values or []:
        if "=" not in value:
            raise DeepMetricsError(f"{label} must be ARM=VALUE: {value!r}")
        arm, item = value.split("=", 1)
        if arm not in {"ptc", "stable"}:
            raise DeepMetricsError(f"{label} arm must be ptc or stable: {arm!r}")
        result[arm] = item
    return result


def _add_common(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--bench-dir", help=f"external dsh-bench checkout (default: {BENCH_ENV} environment variable)")
    parser.add_argument("--audit-glob", action="append", default=[], help="ARM=glob for audit pages")
    parser.add_argument("--audit-key", action="append", default=[], help="ARM=provider API key id used by the audit page")
    parser.add_argument("--cache-hit", type=float, default=DEFAULT_PRICING["cache_hit"])
    parser.add_argument("--cache-miss", type=float, default=DEFAULT_PRICING["cache_miss"])
    parser.add_argument("--output-price", type=float, default=DEFAULT_PRICING["output"])
    parser.add_argument("--no-channels", action="store_true", help="skip heuristic mutation-channel attribution")
    parser.add_argument("--out", type=Path, help="write JSON to this path instead of stdout")
    parser.add_argument("--indent", type=int, default=2)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    runs_parser = sub.add_parser("runs", help="analyze one archived run directory")
    runs_parser.add_argument("runs", type=Path)
    _add_common(runs_parser)
    compare_parser = sub.add_parser("compare", help="compare original and eager run directories")
    compare_parser.add_argument("original", type=Path)
    compare_parser.add_argument("eager", type=Path)
    _add_common(compare_parser)
    args = parser.parse_args(list(argv) if argv is not None else None)

    pricing = {
        "cache_hit": args.cache_hit,
        "cache_miss": args.cache_miss,
        "output": args.output_price,
    }
    audit_globs = _parse_assignments(args.audit_glob, "--audit-glob")
    audit_keys = _parse_assignments(args.audit_key, "--audit-key")
    common = {
        "bench_dir": args.bench_dir,
        "pricing": pricing,
        "audit_globs": audit_globs or None,
        "audit_keys": audit_keys or None,
        "include_channels": not args.no_channels,
    }
    try:
        if args.command == "runs":
            report = collect_deep_metrics(args.runs, **common)
        else:
            report = compare_deep_metrics(args.original, args.eager, **common)
    except (DeepMetricsError, OSError) as error:
        print(f"deep_metrics: {error}", file=sys.stderr)
        return 2
    text = json.dumps(report, indent=args.indent, sort_keys=True, ensure_ascii=False) + chr(10)
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(text, encoding="utf-8")
    else:
        sys.stdout.write(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
