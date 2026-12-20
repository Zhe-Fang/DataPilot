"""Check the published snapshot offline. Human report grades are inputs."""

import csv
import json
from collections import Counter, defaultdict
from decimal import Decimal
from pathlib import Path
from statistics import median

HERE = Path(__file__).resolve().parent


def load_rows(name):
    with (HERE / name).open(encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def check(label, actual, expected):
    if actual != expected:
        raise ValueError(f"{label}: got {actual!r}, expected {expected!r}")


def check_batch(tasks, prefixes, partial, expected):
    ids = [f"{prefix}{n}" for prefix in prefixes for n in range(1, 7)]
    check("Task IDs", sorted(t["id"] for t in tasks), sorted(ids))
    calls = 0
    durations = []
    for task in tasks:
        key = task["id"]
        check(key, task["grade"], "partial" if key in partial else "pass")
        if prefixes == "Q":
            durations.append(task["seconds"])
            calls += task["calls"]
        else:
            count = 2 if key in {"P6", "R6"} else 1
            check(key, (len(task["turns"]), len(task["submissions"])), (count, count))
            for turn in task["submissions"]:
                durations.append(turn["seconds"])
                calls += turn["requests"]
    stats = len(durations), calls, f"{median(durations):.2f}"
    check("Submissions, model calls, median seconds", stats, expected)
    passed = sum(t["grade"] == "pass" for t in tasks)
    print(f"{prefixes}: {passed}/{len(tasks)} passed, {stats[0]} submissions, "
          f"{calls} calls, {stats[2]} s median")
    return {t["id"]: t for t in tasks}


def check_review(questions):
    calls = load_rows("review-calls.csv")
    expected = [(key, "review") for key in questions] + [("Q2", "revision")]
    check("Review calls", Counter((r["task_id"], r["phase"]) for r in calls), Counter(expected))
    check("Revised reports", [k for k, q in questions.items() if q["review_status"] == "revised"], ["Q2"])
    total = sum(Decimal(r["seconds"]) for r in calls)
    check("Review and revision seconds", total, Decimal("4.823"))
    print(f"Review + revision: {total} s / {len(questions)} tasks = {total / len(questions):.4f} s/task")


def check_first_batch(tasks):
    rentals = load_rows("rentals.csv")
    april = [r for r in rentals if r["pickup_date"].startswith("2026-04") and r["state"] == "已归还"]
    count = len({r["booking_id"] for r in april})
    total = sum(int(r["rental_cny"]) for r in april)
    check("R2", (count, total), (9, 1070))
    check("R2 reference", tasks["R2"]["reference"], [f"{count} 笔，平均 {total}/{count} ≈ {total/count:.2f} 元。"])
    check("R2 active rentals", [r["pickup_date"][:7] for r in rentals if r["state"] == "租用中"], ["2026-05"])
    print(f"R2: {total}/{count} = {total/count:.2f} CNY per booking. Only May has an active rental.")

    jobs = sorted(load_rows("printing.csv"), key=lambda r: r["run_date"])
    for month, expected in [("2026-03", (5, 190, 60)), ("2026-04", (4, 320, 225))]:
        failed = [r for r in jobs if r["run_date"].startswith(month) and r["status"] == "失败"]
        minutes = sum(int(r["minutes"]) for r in failed)
        m1 = sum(int(r["minutes"]) for r in failed if r["machine"] == "M1")
        check("P2 " + month, (len(failed), minutes, m1), expected)
        print(f"P2 {month}: {len(failed)} failures, mean {minutes / len(failed):g} min, M1 total {m1} min")
    attempts = defaultdict(list)
    for job in jobs:
        attempts[job["part_id"]].append(job["status"])
    first_failed = {k: v for k, v in attempts.items() if v[0] == "失败"}
    recovered = sorted(k for k, v in first_failed.items() if "成功" in v[1:])
    check("P3", (len(first_failed), recovered), (7, ["T02", "T03", "T10", "T12"]))
    print(f"P3: {len(recovered)}/{len(first_failed)} recovered: {', '.join(recovered)}")


def check_lectures(tasks):
    rows = load_rows("lectures.csv")
    held = [r for r in rows if r["status"] == "已举办"]
    october = [r for r in held if r["event_date"].startswith("2026-10")]
    moon = [r for r in held if r["event_date"].startswith("2026-09") and r["topic"] == "月球"]
    travel = sum(Decimal(r["travel_cny"]) for r in moon)
    check("Q1", tasks["Q1"]["reference"], {
        "events": len(moon), "travel_cny": f"{travel:.2f}", "event_ids": [r["event_id"] for r in moon],
    })
    known = [r for r in october if r["travel_cny"] != ""]
    missing = [r["event_id"] for r in october if r["travel_cny"] == ""]
    check("Q4", tasks["Q4"]["reference"], {
        "known_events": len(known),
        "known_travel_cny": f"{sum(Decimal(r['travel_cny']) for r in known):.2f}",
        "missing_ids": missing, "complete_total_known": not missing,
        "zero_ids": [r["event_id"] for r in known if Decimal(r["travel_cny"]) == 0],
    })
    for team in ("星河队", "启明队"):
        group = [r for r in october if r["topic"] == "月球" and r["team"] == team]
        amount = sum(Decimal(r["travel_cny"]) for r in group) if group else None
        check("Q6 " + team, tasks["Q6"]["reference"][team], {
            "events": len(group), "event_ids": [r["event_id"] for r in group],
            "travel_cny": None if amount is None else f"{amount:.2f}",
        })
    print(f"Q1: {len(moon)} events, {travel:.2f} CNY. Q4: missing {missing}. Q6: empty vs. zero verified.")
    schools = defaultdict(set)
    for row in october:
        schools[row["team"]].add(row["school_id"])
    visits = Counter(school for ids in schools.values() for school in ids)
    counts = {k: len(v) for k, v in schools.items()}
    shared = sorted(k for k, n in visits.items() if n > 1)
    check("Q2", tasks["Q2"]["reference"], {
        "schools_by_team": counts, "distinct_schools": len(visits),
        "sum_of_team_counts": sum(counts.values()), "shared_schools": shared,
    })
    refs = tasks["Q2"]["final"]["findings"][2]["evidence_steps"]
    check("Q2 third finding citations", refs, [4, 5])
    print(f"Q2: {sum(counts.values())} team-school pairs, {len(visits)} distinct schools, shared {shared}")

    by_team = {}
    for team in schools:
        sep, oct_ = [sum(int(r["attendance"]) for r in held
                         if r["team"] == team and r["event_date"].startswith(month))
                     for month in ("2026-09", "2026-10")]
        by_team[team] = {"september": sep, "october": oct_, "delta": oct_ - sep}
    overall = {k: sum(t[k] for t in by_team.values()) for k in ("september", "october", "delta")}
    check("Q3 teams", by_team, tasks["Q3"]["reference"]["by_team"])
    check("Q3 overall", overall, tasks["Q3"]["reference"]["overall"])
    print(f"Q3: {overall['september']} -> {overall['october']}, net {overall['delta']:+d}")

    attendance = sum(int(r["attendance"]) for r in october)
    avg = f"{Decimal(attendance) / len(october):.2f}"
    check("Q5", tasks["Q5"]["reference"]["overall"],
          {"attendance": attendance, "events": len(october), "mean": avg})
    cancelled = Counter(r["event_date"][:7] for r in rows if r["status"] == "已取消")
    check("Q5 cancellations", cancelled, {"2026-09": 1, "2026-10": 2})
    print(f"Q5: {attendance}/{len(october)} = {avg}. Cancellations: "
          f"{cancelled['2026-10']} in October, {sum(cancelled.values())} overall.")


if __name__ == "__main__":
    snapshot = json.loads((HERE / "results.json").read_text(encoding="utf-8"), parse_float=Decimal)
    page = (HERE / "index.html").read_text(encoding="utf-8")
    embedded = page.partition('<script type="application/json" id="tasks">')[2].partition("</script>")[0]
    if json.loads(embedded, parse_float=Decimal) != snapshot["lectures"]["tasks"]:
        raise ValueError("The offline replay and the lecture scorecard differ.")
    first = check_batch(snapshot["rentals_printing"]["tasks"], "RP", {"R2", "P2", "P3"}, (14, 55, "5.97"))
    second = check_batch(snapshot["lectures"]["tasks"], "Q", {"Q2", "Q5"}, (6, 31, "9.40"))
    check_review(second)
    check_first_batch(first)
    check_lectures(second)
    print("Snapshot checks passed. No model was called. No reports were regraded.")
