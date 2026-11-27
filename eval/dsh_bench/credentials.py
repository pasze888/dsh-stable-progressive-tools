"""Read Bailian key CSV exports at run time without persisting their secrets."""
import csv
from pathlib import Path


def load_bailian_key_csv(path: str | Path) -> tuple[str, str | None]:
    with Path(path).open(encoding="utf-8-sig", newline="") as stream:
        rows = list(csv.reader(stream))
    values = [row[1].strip() for row in rows if len(row) >= 2 and row[0].strip() == "apiKey" and row[1].strip()]
    if len(values) != 1:
        raise ValueError(f"{path}: expected exactly one non-empty apiKey row")
    workspaces = [row[1].strip() for row in rows if len(row) >= 2 and row[0].strip() == "workspaceId" and row[1].strip()]
    if len(workspaces) > 1:
        raise ValueError(f"{path}: expected at most one workspaceId row")
    return values[0], workspaces[0] if workspaces else None
