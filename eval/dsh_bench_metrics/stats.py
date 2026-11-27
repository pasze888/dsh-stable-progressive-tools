"""Frozen paired task-level statistics for the stable/ptc A/B experiment.

Pass rates average replicates within each task. Cost ratios use the sum of all
assigned replicates per task (including failures, timeouts, and retries), then
sum resampled task totals. Missing cost invalidates cost inference, never zero.
"""

from __future__ import annotations

import argparse
import json
import math
import random
import statistics
from collections import defaultdict
from pathlib import Path
from typing import Any, Iterable

DEFAULT_BOOTSTRAP_RESAMPLES = 10_000
DEFAULT_SEED = 0
COST_RATIO_THRESHOLD = 0.90


def _percentile(values: list[float], probability: float) -> float:
    """Linearly interpolated percentile, equivalent to numpy's linear method."""
    ordered = sorted(values)
    position = (len(ordered) - 1) * probability
    lower = math.floor(position)
    upper = math.ceil(position)
    if lower == upper:
        return ordered[lower]
    return ordered[lower] * (upper - position) + ordered[upper] * (position - lower)


def _interval(values: list[float]) -> list[float]:
    return [_percentile(values, 0.025), _percentile(values, 0.975)]


def _cost(record: dict[str, Any]) -> float | None:
    value = record.get("actual_cost", record.get("cost"))
    if value is None:
        return None
    result = float(value)
    if not math.isfinite(result):
        raise ValueError("cost must be finite or missing")
    return result


def _paired_tasks(records: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
    grouped: dict[str, dict[str, dict[Any, dict[str, Any]]]] = defaultdict(
        lambda: defaultdict(dict)
    )
    for record in records:
        arm = record.get("arm")
        if arm not in {"stable", "ptc"}:
            raise ValueError("arm must be 'stable' or 'ptc'")
        task = str(record["task"])
        rep = record["rep"]
        if rep in grouped[task][arm]:
            raise ValueError(f"duplicate record for {task}/{arm}/{rep}")
        grouped[task][arm][rep] = record

    tasks: list[dict[str, Any]] = []
    for task in sorted(grouped):
        arms = grouped[task]
        if set(arms) != {"stable", "ptc"}:
            raise ValueError(f"unpaired task: {task}")
        if set(arms["stable"]) != set(arms["ptc"]):
            raise ValueError(f"unpaired replicates for task: {task}")
        item: dict[str, Any] = {"task": task}
        for arm in ("stable", "ptc"):
            runs = list(arms[arm].values())
            passes = [run.get("passed", run.get("pass")) for run in runs]
            if any(type(value) is not bool for value in passes):
                raise ValueError(f"pass outcome must be a boolean for {task}/{arm}")
            item[f"{arm}_pass"] = sum(passes) / len(passes)
            costs = [_cost(run) for run in runs]
            item[f"{arm}_cost"] = sum(costs) if all(c is not None for c in costs) else None
        item["pass_delta"] = item["stable_pass"] - item["ptc_pass"]
        item["cost_ratio"] = (
            item["stable_cost"] / item["ptc_cost"]
            if item["stable_cost"] is not None and item["ptc_cost"] not in (None, 0)
            else None
        )
        tasks.append(item)
    if not tasks:
        raise ValueError("at least one paired task is required")
    return tasks


def analyze_ab(
    records: Iterable[dict[str, Any]],
    *,
    margin: float = 0.05,
    resamples: int = DEFAULT_BOOTSTRAP_RESAMPLES,
    seed: int = DEFAULT_SEED,
) -> dict[str, Any]:
    """Compute deterministic paired bootstrap estimates and both frozen gates."""
    records = list(records)
    if not 0 <= margin <= 1:
        raise ValueError("margin must be supplied as a probability in [0, 1]")
    if not isinstance(resamples, int) or isinstance(resamples, bool) or resamples <= 0:
        raise ValueError("resamples must be a positive integer")
    tasks = _paired_tasks(records)
    outcome_pairs: dict[tuple[str, Any], dict[str, bool]] = defaultdict(dict)
    for record in records:
        outcome = record.get("passed", record.get("pass"))
        outcome_pairs[(str(record["task"]), record["rep"])][record["arm"]] = outcome
    stable_only = sum(pair["stable"] and not pair["ptc"] for pair in outcome_pairs.values())
    ptc_only = sum(pair["ptc"] and not pair["stable"] for pair in outcome_pairs.values())
    deltas = [task["pass_delta"] for task in tasks]
    stable_total = (
        sum(task["stable_cost"] for task in tasks)
        if all(task["stable_cost"] is not None for task in tasks) else None
    )
    ptc_total = (
        sum(task["ptc_cost"] for task in tasks)
        if all(task["ptc_cost"] is not None for task in tasks) else None
    )
    ratio = stable_total / ptc_total if stable_total is not None and ptc_total not in (None, 0) else None

    task_ratios = [task["cost_ratio"] for task in tasks if task["cost_ratio"] is not None]
    comparable_cost_tasks = [task for task in tasks if task["stable_cost"] is not None and task["ptc_cost"] is not None]
    stable_cheaper_share = (
        sum(task["stable_cost"] < task["ptc_cost"] for task in comparable_cost_tasks) / len(comparable_cost_tasks)
        if comparable_cost_tasks and len(comparable_cost_tasks) == len(tasks) else None
    )
    rng = random.Random(seed)
    boot_deltas: list[float] = []
    boot_ratios: list[float] = []
    for _ in range(resamples):
        sample = [tasks[rng.randrange(len(tasks))] for _ in tasks]
        boot_deltas.append(sum(t["pass_delta"] for t in sample) / len(sample))
        if stable_total is not None and ptc_total not in (None, 0):
            sampled_ptc = sum(t["ptc_cost"] for t in sample)
            boot_ratios.append(
                sum(t["stable_cost"] for t in sample) / sampled_ptc
                if sampled_ptc else math.nan
            )
    finite_ratios = [value for value in boot_ratios if math.isfinite(value)]
    lower = _percentile(boot_deltas, 0.05)
    upper = _percentile(finite_ratios, 0.95) if len(finite_ratios) == resamples and finite_ratios else None
    return {
        "tasks": tasks,
        "task_count": len(tasks),
        "stable_pass_rate": sum(t["stable_pass"] for t in tasks) / len(tasks),
        "ptc_pass_rate": sum(t["ptc_pass"] for t in tasks) / len(tasks),
        "pass_delta": sum(deltas) / len(deltas),
        "pass_delta_ci95": _interval(boot_deltas),
        "pass_delta_lower95": lower,
        "margin": margin,
        "noninferior": lower > -margin,
        "mcnemar": mcnemar_exact(stable_only, ptc_only),
        "stable_cost_total": stable_total,
        "ptc_cost_total": ptc_total,
        "cost_ratio": ratio,
        "cost_ratio_ci95": _interval(finite_ratios) if len(finite_ratios) == resamples and finite_ratios else None,
        "cost_ratio_upper95": upper,
        "cost_gate": upper <= COST_RATIO_THRESHOLD if upper is not None else None,
        "cost_status": "ok" if ratio is not None else "missing",
        "median_task_cost_ratio": statistics.median(task_ratios) if len(task_ratios) == len(tasks) else None,
        "stable_cheaper_task_share": stable_cheaper_share,
        "bootstrap_resamples": resamples,
        "seed": seed,
    }


def mcnemar_exact(stable_only: int, ptc_only: int) -> dict[str, Any]:
    """Exact two-sided binomial McNemar test on discordant paired outcomes."""
    if any(not isinstance(v, int) or isinstance(v, bool) or v < 0 for v in (stable_only, ptc_only)):
        raise ValueError("discordant counts must be non-negative integers")
    n = stable_only + ptc_only
    if n == 0:
        p_value = 1.0
    else:
        tail = min(stable_only, ptc_only)
        p_value = min(1.0, 2.0 * sum(math.comb(n, k) for k in range(tail + 1)) / (2 ** n))
    return {"stable_only": stable_only, "ptc_only": ptc_only, "p_value": p_value}


def _read_records(path: Path) -> list[dict[str, Any]]:
    text = path.read_text(encoding="utf-8")
    if path.suffix.lower() == ".jsonl":
        return [json.loads(line) for line in text.splitlines() if line.strip()]
    value = json.loads(text)
    return value["records"] if isinstance(value, dict) else value


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("records", type=Path, help="JSON array/object or JSONL run records")
    parser.add_argument("--margin", type=float, default=0.05)
    parser.add_argument("--resamples", type=int, default=DEFAULT_BOOTSTRAP_RESAMPLES)
    parser.add_argument("--seed", type=int, default=DEFAULT_SEED)
    args = parser.parse_args(argv)
    result = analyze_ab(
        _read_records(args.records), margin=args.margin, resamples=args.resamples, seed=args.seed
    )
    print(json.dumps(result, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
