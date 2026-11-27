"""Offline L1/L2/L3 cost ingestion and reconciliation.

L1 is proxy-estimated cost, L2 is exported bl usage JSON/JSONL, and L3 is
provider billing CSV. Arm aliases: arm, arm_id, armId, variant, experiment_arm,
experimentArm. Cost aliases: actual_cost/actualCost, cost, estimated_cost/
estimatedCost, total_cost/totalCost, amount, charged_amount/chargedAmount,
billing_amount/billingAmount, total_amount/totalAmount. Missing/blank costs are
counted and produce a null arm total, never an implicit zero. No network I/O.
"""

from __future__ import annotations

import argparse
import csv
import json
import math
from pathlib import Path
from typing import Any, Iterable, Iterator

ARM_FIELDS = ("arm", "arm_id", "armId", "variant", "experiment_arm", "experimentArm")
IDENTITY_FIELDS = (
    "api_key_env", "apiKeyEnv", "api_key", "apiKey", "key_id", "keyId",
    "workspace", "workspace_id", "workspaceId", "workspace_name", "workspaceName",
)
COST_FIELDS = (
    "actual_cost", "actualCost", "cost", "estimated_cost", "estimatedCost",
    "total_cost", "totalCost", "amount", "charged_amount", "chargedAmount",
    "billing_amount", "billingAmount", "total_amount", "totalAmount",
)


def _field(row: dict[str, Any], aliases: Iterable[str]) -> Any:
    normalized = {str(key).lower(): value for key, value in row.items()}
    for alias in aliases:
        if alias in row:
            return row[alias]
        if alias.lower() in normalized:
            return normalized[alias.lower()]
    return None


def _number(value: Any) -> float | None:
    if value is None or (isinstance(value, str) and not value.strip()):
        return None
    if isinstance(value, bool):
        raise ValueError("cost cannot be boolean")
    if isinstance(value, str):
        value = value.strip().replace(",", "").removeprefix("$")
    result = float(value)
    if not math.isfinite(result):
        raise ValueError("cost must be finite or missing")
    return result


def _walk(value: Any) -> Iterator[dict[str, Any]]:
    if isinstance(value, dict):
        yield value
        for child in value.values():
            yield from _walk(child)
    elif isinstance(value, list):
        for child in value:
            yield from _walk(child)


def _json_rows(path: Path, allow_identity: bool = False) -> Iterator[dict[str, Any]]:
    text = path.read_text(encoding="utf-8-sig")
    values: list[Any] = []
    if path.suffix.lower() == ".jsonl":
        for line_number, line in enumerate(text.splitlines(), 1):
            if not line.strip():
                continue
            try:
                values.append(json.loads(line))
            except json.JSONDecodeError as error:
                raise ValueError(f"{path}: malformed JSONL at line {line_number}") from error
    else:
        values.append(json.loads(text))
    for value in values:
        for row in _walk(value):
            if _field(row, ARM_FIELDS) is not None or (allow_identity and _field(row, IDENTITY_FIELDS) is not None):
                yield row


def _aggregate(rows: Iterable[dict[str, Any]], level: str, arm_map: dict[str, str] | None = None) -> dict[str, Any]:
    arms: dict[str, dict[str, Any]] = {}
    for row in rows:
        raw_arm = _field(row, ARM_FIELDS)
        if raw_arm is None:
            identity = _field(row, IDENTITY_FIELDS)
            raw_arm = (arm_map or {}).get(str(identity)) if identity is not None else None
        if raw_arm is None or not str(raw_arm).strip():
            raise ValueError(f"{level} record has no arm")
        arm = str(raw_arm)
        cost = _number(_field(row, COST_FIELDS))
        bucket = arms.setdefault(arm, {"total": 0.0, "observed_total": 0.0, "records": 0, "missing": 0})
        bucket["records"] += 1
        if cost is None:
            bucket["missing"] += 1
            bucket["total"] = None
        else:
            bucket["observed_total"] += cost
            if bucket["total"] is not None:
                bucket["total"] += cost
    return {
        "level": level,
        "arms": arms,
        "status": "missing" if any(a["total"] is None for a in arms.values()) else "ok",
    }


def ingest_l1(source: str | Path) -> dict[str, Any]:
    """Ingest local proxy cost JSON/JSONL (no pricing or network fallback)."""
    return _aggregate(_json_rows(Path(source)), "L1")


def price_proxy_record(row: dict[str, Any], pricing: dict[str, float], source: str = "proxy") -> float:
    input_tokens = row.get("input_tokens")
    cache_read = row.get("cache_read_input_tokens", 0)
    cache_write = row.get("cache_creation_input_tokens", 0)
    output = row.get("output_tokens")
    if any(not isinstance(value, int) or isinstance(value, bool) or value < 0
           for value in (input_tokens, cache_read, cache_write, output)):
        raise ValueError(f"{source}: missing/invalid provider usage")
    if "chat/completions" in row.get("path", ""):
        uncached = input_tokens - cache_read
        if uncached < 0:
            raise ValueError(f"{source}: cache_read above input")
    else:
        uncached = input_tokens + cache_write
    return (cache_read * pricing["cache_hit"] + uncached * pricing["cache_miss"]
            + output * pricing["output"]) / 1_000_000


def ingest_l1_proxy(source: str | Path, arm: str, pricing: dict[str, float]) -> dict[str, Any]:
    """Calculate list-price L1 cost from raw proxy usage for one arm."""
    path = Path(source)
    rows = []
    for line_number, line in enumerate(path.read_text(encoding="utf-8-sig").splitlines(), 1):
        if not line.strip():
            continue
        try:
            row = json.loads(line)
        except json.JSONDecodeError as error:
            raise ValueError(f"{path}: malformed JSONL at line {line_number}") from error
        cost = price_proxy_record(row, pricing, f"{path}: line {line_number}")
        rows.append({"arm": arm, "actual_cost": cost})
    return _aggregate(rows, "L1")


def ingest_l2(source: str | Path, arm_map: dict[str, str] | None = None) -> dict[str, Any]:
    """Ingest a local bl usage JSON/JSONL export with optional identity mapping."""
    return _aggregate(_json_rows(Path(source), allow_identity=True), "L2", arm_map)


def ingest_l3(source: str | Path, arm_map: dict[str, str] | None = None) -> dict[str, Any]:
    """Ingest provider billing CSV using documented arm/amount aliases."""
    with Path(source).open(newline="", encoding="utf-8-sig") as stream:
        return _aggregate(csv.DictReader(stream), "L3", arm_map)


def reconcile_costs(
    l1: dict[str, Any],
    l2: dict[str, Any],
    l3: dict[str, Any],
    *,
    absolute_tolerance: float = 1e-6,
    relative_tolerance: float = 0.01,
) -> dict[str, Any]:
    """Compare per-arm totals, returning reconciled/missing/mismatch statuses."""
    levels = {"L1": l1, "L2": l2, "L3": l3}
    names = sorted(set().union(*(set(report["arms"]) for report in levels.values())))
    arms: dict[str, Any] = {}
    for arm in names:
        totals = {level: levels[level]["arms"].get(arm, {}).get("total") for level in levels}
        missing = [level.lower() for level, total in totals.items() if total is None]
        if missing:
            status = "missing_" + ",".join(missing)
        else:
            values = list(totals.values())
            matches = all(
                math.isclose(value, values[0], abs_tol=absolute_tolerance, rel_tol=relative_tolerance)
                for value in values[1:]
            )
            status = "reconciled" if matches else "mismatch"
        arms[arm] = {**totals, "status": status}
    return {
        "arms": arms,
        "status": "reconciled" if arms and all(a["status"] == "reconciled" for a in arms.values()) else "incomplete",
        "absolute_tolerance": absolute_tolerance,
        "relative_tolerance": relative_tolerance,
    }


def reconcile_raw_l1(ptc: Path, stable: Path, pricing: dict[str, float]) -> dict[str, Any]:
    reports = [ingest_l1_proxy(ptc, "ptc", pricing), ingest_l1_proxy(stable, "stable", pricing)]
    arms = {arm: report["arms"][arm] for report in reports for arm in report["arms"]}
    return {"level": "L1", "arms": arms, "status": "missing" if any(a["total"] is None for a in arms.values()) else "ok"}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--l1", type=Path, help="Pre-aggregated proxy cost JSON/JSONL")
    parser.add_argument("--ptc-proxy", type=Path, help="Raw ptc proxy usage JSONL")
    parser.add_argument("--stable-proxy", type=Path, help="Raw stable proxy usage JSONL")
    parser.add_argument("--cache-hit", type=float, default=0.04)
    parser.add_argument("--cache-miss", type=float, default=2.0)
    parser.add_argument("--output", type=float, default=8.0)
    parser.add_argument("--arm-map", type=Path, help="JSON map of provider key/workspace id to arm")
    parser.add_argument("--l2", required=True, type=Path, help="bl usage JSON/JSONL")
    parser.add_argument("--l3", required=True, type=Path, help="Billing CSV")
    parser.add_argument("--absolute-tolerance", type=float, default=1e-6)
    parser.add_argument("--relative-tolerance", type=float, default=0.01)
    args = parser.parse_args(argv)
    arm_map = json.loads(args.arm_map.read_text(encoding="utf-8")) if args.arm_map else None
    pricing = {"cache_hit": args.cache_hit, "cache_miss": args.cache_miss, "output": args.output}
    if args.l1 and (args.ptc_proxy or args.stable_proxy):
        parser.error("use either --l1 or raw per-arm proxy inputs, not both")
    if not args.l1 and not (args.ptc_proxy and args.stable_proxy):
        parser.error("provide --l1 or both --ptc-proxy and --stable-proxy")
    l1 = ingest_l1(args.l1) if args.l1 else reconcile_raw_l1(args.ptc_proxy, args.stable_proxy, pricing)
    result = reconcile_costs(
        l1, ingest_l2(args.l2, arm_map), ingest_l3(args.l3, arm_map),
        absolute_tolerance=args.absolute_tolerance,
        relative_tolerance=args.relative_tolerance,
    )
    print(json.dumps(result, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
