"""Check this saved pair only. No model, server or third-party dependency."""
import json
import re
from datetime import date, datetime, timedelta

from reference import HERE, reference


def window_ok(case, filters):
    # The financial cases isolate the disclosure cutoff from the reporting year.
    financial = case["column"] == "published_at"
    timestamp = case["column"] == "received_at"
    column = "c04" if financial else "c01"
    parse = datetime.fromisoformat if timestamp else date.fromisoformat
    tick = timedelta(microseconds=1) if timestamp else timedelta(days=1)
    starts, stops = [], []
    for key, op, raw in filters:
        if key != column:
            continue
        point = parse(raw)
        if op in {"gte", "gt"}:
            starts.append(point + tick if op == "gt" else point)
        elif op in {"lt", "lte"}:
            stops.append(point + tick if op == "lte" else point)
        else:
            raise ValueError(f"Unrecognized range operator {op}")
    start = parse(case["start"]) if case["start"] else None
    return min(stops, default=None) == parse(case["stop"]) and (
        financial or max(starts, default=None) == start
    )


def mentions(text, totals):
    # Amounts in this snapshot use whole yuan. Read the summaries to verify attribution.
    numbers = re.findall(r"(?<![\d.])\d+(?![\d.])", text.replace(",", ""))
    return all(str(amount) in numbers for amount in totals)


if __name__ == "__main__":
    cases = json.loads((HERE / "cases.json").read_text(encoding="utf8"))
    results = json.loads((HERE / "results.json").read_text(encoding="utf8"))
    if results.keys() != cases.keys() or len(cases) != 8:
        raise ValueError("Expected eight pairs")
    for arm in ("old", "new"):
        windows = summaries = reports = calls = 0
        for key, case in cases.items():
            item = results[key][arm]
            totals, _ = reference(case)
            if totals != case["totals"]:
                raise ValueError(f"{key}: reference mismatch")
            valid = window_ok(case, item["sum_filters"])
            main = mentions(item["summary"], totals)
            visible = main or mentions(item.get("finding", ""), totals)
            print(arm, key, "window", valid, "summary", main, "summary or finding", visible)
            windows += valid
            summaries += main
            reports += visible
            calls += item["calls"]
        print(arm, windows, summaries, reports, "calls", calls)
