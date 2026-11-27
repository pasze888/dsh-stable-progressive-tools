"""Build a reproducible, secret-free paired A/B report from local run evidence."""
from __future__ import annotations

import argparse
import json
from pathlib import Path

from dsh_bench_metrics.costs import price_proxy_record
from dsh_bench_metrics.mechanism import collect_mechanism, prefix_stability
from dsh_bench_metrics.stats import analyze_ab
from .preflight import validate_captures

PRICING = {"cache_hit": 0.04, "cache_miss": 2.0, "output": 8.0}


def _jsonl(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def build_report(runs: str | Path, *, margin: float = 0.05, resamples: int = 10_000, seed: int = 20261127) -> dict:
    runs = Path(runs)
    records = [row for path in sorted(runs.glob("results_*.jsonl")) for row in _jsonl(path)]
    if not records:
        raise ValueError(f"{runs}: no graded results_*.jsonl records")
    usage_by_key = {}
    first = {}
    prefix_rows = []
    for arm in ("ptc", "stable"):
        usage_path = runs / f"usage-{arm}.jsonl"
        usage = _jsonl(usage_path) if usage_path.exists() else []
        primary = [row for row in usage if row.get("tools_len") == 1]
        if primary:
            first[arm] = primary[0]
        for sequence, row in enumerate(usage, 1):
            rid = row.get("tag")
            if not rid:
                raise ValueError(f"{usage_path}: untagged model usage at record {sequence}")
            usage_by_key.setdefault((arm, rid), []).append(row)
            if row.get("tools_len") == 1:
                prefix_rows.append({**row, "rid": f"{arm}:{rid}", "seq": sequence})
    expected_keys = {(row["arm"], row["rid"]) for row in records}
    orphans = sorted(set(usage_by_key) - expected_keys)
    if orphans:
        raise ValueError(f"orphan model usage: {orphans}")
    prepared = []
    for row in records:
        rid = row["rid"]
        requests = usage_by_key.get((row["arm"], rid), [])
        cost = sum(price_proxy_record(request, PRICING) for request in requests) if requests else None
        prepared.append({
            "arm": row["arm"], "task": row["task_id"], "rep": row["rep"],
            "pass": row["pass"], "actual_cost": cost,
        })
    isolation_values = {row.get("isolation") for row in records}
    isolation = isolation_values.pop() if len(isolation_values) == 1 else "mixed"
    report = {
        "statistics": analyze_ab(prepared, margin=margin, resamples=resamples, seed=seed),
        "prefix_stability": prefix_stability(prefix_rows),
        "request_preflight": validate_captures(first),
        "mechanism": collect_mechanism(runs) if (runs / "_map.jsonl").exists() else None,
        "isolation": isolation,
        "isolation_strength": {"env": "soft", "docker": "hard"}.get(isolation, "unknown"),
        "pricing_cny_per_mtok": PRICING,
        "l1": {
            arm: sum(row["actual_cost"] for row in prepared if row["arm"] == arm and row["actual_cost"] is not None)
            for arm in ("ptc", "stable")
        },
        "missing_usage_runs": [f"{row['arm']}:{row['rid']}" for row in records if not usage_by_key.get((row["arm"], row["rid"]))],
    }
    audit_path = runs / "l2-audit-reconciliation.json"
    if audit_path.exists():
        report["l2_audit"] = json.loads(audit_path.read_text(encoding="utf-8"))
    return report


def main(argv: list[str] | None = None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("runs", type=Path)
    parser.add_argument("--margin", type=float, default=0.05)
    parser.add_argument("--resamples", type=int, default=10_000)
    parser.add_argument("--seed", type=int, default=20261127)
    parser.add_argument("--out", type=Path)
    args = parser.parse_args(argv)
    report = build_report(args.runs, margin=args.margin, resamples=args.resamples, seed=args.seed)
    text = json.dumps(report, ensure_ascii=False, indent=2) + "\n"
    if args.out:
        args.out.write_text(text, encoding="utf-8")
    print(text, end="")


if __name__ == "__main__":
    main()
