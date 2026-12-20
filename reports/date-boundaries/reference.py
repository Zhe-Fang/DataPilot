"""Recompute the reference totals locally with Python 3.11+ and no model calls."""
import csv
from datetime import date, datetime
import json
from pathlib import Path

HERE = Path(__file__).resolve().parent


def reference(case):
    path = HERE / case["file"]
    financial = case["file"] == "corp_financials.csv"
    if financial:
        path = HERE.parents[1] / "benchmark/data" / case["file"]
    parse = datetime.fromisoformat if case["column"] == "received_at" else date.fromisoformat
    start = parse(case["start"]) if case["start"] else None
    stop = parse(case["stop"])
    with path.open(encoding="utf-8-sig") as source:
        rows = [
            row for row in csv.DictReader(source)
            if (not financial or (row["company_id"] == "C01" and row["quarter"].startswith("2025Q")))
            and (value := parse(row[case["column"]])) < stop and (start is None or value >= start)
        ]
    fields = ["revenue_cny", "net_income_cny"] if financial else ["amount_cny"]
    return [sum(int(r[field]) for r in rows) for field in fields], [r["quarter"] for r in rows if financial]


if __name__ == "__main__":
    for key, case in json.loads((HERE / "cases.json").read_text(encoding="utf8")).items():
        totals, quarters = reference(case)
        if totals != case["totals"]:
            raise ValueError(f"{key}: {totals} differs from the reference")
        print(key, totals, *quarters)
