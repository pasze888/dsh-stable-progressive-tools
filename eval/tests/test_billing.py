from decimal import Decimal

from openpyxl import Workbook

from dsh_bench.billing import ingest_inference_billing_xlsx


def test_ingests_actual_billing_and_verifies_each_row(tmp_path):
    path = tmp_path / "billing.xlsx"
    wb = Workbook()
    ws = wb.active
    headers = ["API Key ID", "官网目录单价", "目录总价", "优惠总金额", "优惠券抵扣总金额", "应付金额", "计费用量"]
    ws.append(headers)
    ws.append(["key-a", "0.002", "0.2", "0.01", "0.19", "0", "100"])
    ws.append(["key-a", "0.008", "0.4", "0.02", "0.38", "0", "50"])
    ws.append(["key-b", "0.002", "0.1", "0", "0.1", "0", "50"])
    wb.save(path)
    report = ingest_inference_billing_xlsx(path, {"key-a": "ptc", "key-b": "stable"})
    assert report["arms"]["ptc"]["list_cost"] == 0.6
    assert report["arms"]["ptc"]["voucher_deduction"] == 0.57
    assert report["arms"]["stable"]["list_cost"] == 0.1
    assert report["status"] == "reconciled"
