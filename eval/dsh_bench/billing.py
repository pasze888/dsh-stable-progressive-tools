"""Read provider inference billing XLSX without relying on audit-token estimates."""
from decimal import Decimal
from pathlib import Path

from openpyxl import load_workbook


def _decimal(value) -> Decimal:
    return Decimal(str(value or "0"))


def ingest_inference_billing_xlsx(path: str | Path, arm_map: dict[str, str]) -> dict:
    worksheet = load_workbook(path, read_only=True, data_only=True).active
    rows = worksheet.iter_rows(values_only=True)
    headers = list(next(rows))
    index = {name: headers.index(name) for name in headers}
    required = {"API Key ID", "官网目录单价", "目录总价", "优惠总金额", "优惠券抵扣总金额", "应付金额", "计费用量"}
    if not required.issubset(index):
        raise ValueError(f"billing workbook lacks columns: {sorted(required - index.keys())}")
    arms = {}
    row_count = 0
    for row in rows:
        row_count += 1
        key = str(row[index["API Key ID"]])
        if key not in arm_map:
            raise ValueError(f"billing row {row_count} has unmapped API Key ID")
        arm = arm_map[key]
        price = _decimal(row[index["官网目录单价"]])
        usage = _decimal(row[index["计费用量"]])
        total = _decimal(row[index["目录总价"]])
        if usage * price != total:
            raise ValueError(f"billing row {row_count}: usage × unit price != list total")
        bucket = arms.setdefault(arm, {
            "list_cost": Decimal(0), "discount": Decimal(0), "voucher_deduction": Decimal(0),
            "amount_due": Decimal(0), "rows": 0,
        })
        bucket["list_cost"] += total
        bucket["discount"] += _decimal(row[index["优惠总金额"]])
        bucket["voucher_deduction"] += _decimal(row[index["优惠券抵扣总金额"]])
        bucket["amount_due"] += _decimal(row[index["应付金额"]])
        bucket["rows"] += 1
    normalized = {
        arm: {
            "list_cost": float(values["list_cost"]),
            "discount": float(values["discount"]),
            "voucher_deduction": float(values["voucher_deduction"]),
            "amount_due": float(values["amount_due"]),
            "rows": values["rows"],
        }
        for arm, values in arms.items()
    }
    result = {"level": "L3", "arms": normalized, "status": "reconciled" if arms else "missing"}
    if "ptc" in normalized and "stable" in normalized and normalized["ptc"]["list_cost"]:
        result["list_cost_ratio"] = normalized["stable"]["list_cost"] / normalized["ptc"]["list_cost"]
    return result
