"""Compile real summaries and run them through the trusted test sandbox and DSL audit."""

from decimal import Decimal

import pytest

from agent_app.dsl.validator import validate_plan
from agent_app.llm.planner import parse_plan_proposal
from agent_app.sandbox.dsl_runner import run_dsl_plan
from agent_app.sandbox.profile_runner import run_profile_dataset
from agent_app.schemas import Context
from agent_app.storage.intake import ingest_csv
from agent_app.v2.evidence import build_facts
from agent_app.v2.query import build_query
from agent_app.verify.verifier import audit_dsl_result
from test_m4_step2_api import IMAGE, setup


_ORDERS = (
    "ticket,service_date,repair_type,fee_cny,count\n"
    "R01,2026-09-30,门窗,98.00,1\n"
    "R02,2026-10-01,门窗,0.00,1\n"
    "R03,2026-10-02,水电,5.00,1\n"
    "R03,2026-10-02,水电,10.00,1\n"
    "R04,2026-10-30,网络,,2\n"
    "R05,2026-11-01,门窗,66.00,2\n"
)


@pytest.fixture
def summarize(tmp_path, setup, request):
    _, store, executor = setup
    store.init_db()
    path = tmp_path / "orders.csv"
    path.write_text(getattr(request, "param", _ORDERS), encoding="utf8")
    root = tmp_path / "snapshots"
    record = ingest_csv(path, store, root, session_id="test", dataset_id="orders")
    profiles = {"orders": run_profile_dataset(
        executor, store, IMAGE, session_id="test", dataset_id="orders", inputs_root=root,
    ).profile}

    def run(*, with_facts=False, **kwargs):
        action = build_query({"dataset_id": "orders", **kwargs}, profiles)
        assert action["action"] == "query"
        assert action.get("_top_k") == kwargs.get("top_k")
        assert action.get("_line_chart", False) == (kwargs.get("chart") == "line")
        plan, _ = parse_plan_proposal(action["plan"], allow_table_overview=True)
        ctx = Context(
            run_id="run_summary", policy_id="m1", datasets=[record.dataset],
            remaining_ms=10_000, plan_retry_count=0, heal_count=0,
        )
        checked = validate_plan(plan, ctx=ctx, profiles=profiles)
        result = run_dsl_plan(
            executor, store, IMAGE, session_id="test", ctx=ctx, validated=checked,
            profiles=profiles, dataset_records=[record], inputs_root=root,
        )
        audit = audit_dsl_result(result, checked, [record])
        if with_facts:
            labels = {c.id: c.label for c in profiles["orders"].columns}
            return audit, build_facts(1, plan, plan.steps, audit.table, labels)
        return audit

    return run


_OCTOBER = [
    {"column_id": "c02", "operator": "gte", "value": "2026-10-01"},
    {"column_id": "c02", "operator": "lt", "value": "2026-11-01"},
]


@pytest.mark.parametrize("category, kind, amount", [
    ("门窗", "scalar", 0), ("油漆", "decision", None), ("网络", "scalar", None),
])
def test_zero_no_rows_and_missing_value_are_distinct(summarize, category, kind, amount):
    filters = [*_OCTOBER, {"column_id": "c03", "operator": "eq", "value": category}]
    result = summarize(reducer="sum", column_id="c04", filters=filters)
    assert result.kind == kind
    if kind == "decision":
        assert result.manifest.boundary.reason_code == "no_matching_rows"
    assert result.scalar["sum"]["unit"] == "CNY"
    value = result.scalar["sum"]["value"]
    assert (Decimal(value) if value is not None else None) == amount


@pytest.mark.parametrize("summarize", [
    "paid_on,amount_cny\n2024-02-28,10\n2024-02-29,20\n2024-03-01,40\n",
], indirect=True)
@pytest.mark.parametrize("op, cutoff, total", [
    ("lte", "2024-02-29", 30), ("lt", "2024-03-01", 30), ("lt", "2024-02-29", 10),
])
def test_leap_day_cutoff(summarize, op, cutoff, total):
    result = summarize(reducer="sum", column_id="c02", filters=[
        {"column_id": "c01", "operator": op, "value": cutoff},
    ])
    assert Decimal(result.scalar["sum"]["value"]) == total


@pytest.mark.parametrize("summarize", [
    "received_at,amount_cny\n2024-12-30T15:59:59Z,17\n2024-12-30T16:00:00Z,29\n"
    "2024-12-31T15:59:59.500000Z,78\n2024-12-31T16:00:00Z,90\n",
], indirect=True)
def test_local_day_includes_fractional_second_but_excludes_next_midnight(summarize):
    result = summarize(reducer="sum", column_id="c02", filters=[
        {"column_id": "c01", "operator": "gte", "value": "2024-12-31T00:00:00+08:00"},
        {"column_id": "c01", "operator": "lt", "value": "2025-01-01T00:00:00+08:00"},
    ])
    assert Decimal(result.scalar["sum"]["value"]) == 107


def test_grouped_row_count_explores_categories(summarize):
    result = summarize(reducer="count", group_by="c03", filters=_OCTOBER)
    assert {r["c03"]: r["count"] for r in result.table["rows"]} == {"水电": 2, "网络": 1, "门窗": 1}


def test_group_label_matching_reducer_keeps_both_values(summarize):
    result = summarize(reducer="count", group_by="c05")
    assert {r["c05"]: r["summary_count"] for r in result.table["rows"]} == {1: 4, 2: 2}


@pytest.mark.parametrize("reducer,column,expected", [
    ("count", None, 4), ("count", "c04", 3), ("count_distinct", "c01", 3),
    ("mean", "c04", 5), ("max", "c04", 10), ("min", "c04", 0),
])
def test_summary_count_modes_and_numeric_values(summarize, reducer, column, expected):
    result = summarize(reducer=reducer, column_id=column, filters=_OCTOBER)
    assert Decimal(result.scalar[reducer]["value"]) == expected


@pytest.mark.parametrize("options", [
    {"top_k": 1}, {"top_k": 0, "group_by": "c03"}, {"top_k": 11, "group_by": "c03"},
    {"top_k": True, "group_by": "c03"}, {"top_k": 1, "group_by": "c02", "chart": "line"},
    {"top_k": 2, "group_by": "c03", "reducer": "min", "column_id": "c01"},
    {"chart": "pie", "group_by": "c02"}, {"chart": "line"}, {"chart": "line", "group_by": "c03"},
    {"time_grain": "year", "group_by": "c02"}, {"time_grain": "month", "group_by": "c03"},
    {"group_by": "c02", "series_by": "c03"},
    {"time_grain": "month", "group_by": "c02", "series_by": "c02"},
    {"time_grain": "month", "group_by": "c02", "series_by": "c99"},
    {"time_grain": "month", "group_by": "c02", "series_by": "c03", "chart": "line"},
    {"time_grain": "month", "group_by": "c02", "series_by": "c03", "top_k": 1},
    {"dataset_id": "other"}, {"column_id": "c99"}, {"group_by": "c98"},
    {"filters": [{"column_id": "c97", "operator": "eq", "value": 1}]},
    {"filters": [{"column_id": "c03", "operator": "eq", "value": None}]},
    {"per_id": "c01"}, {"reducer": "mean", "column_id": "c05", "per_id": "c05"},
    {"reducer": "mean", "column_id": "c05", "per_id": "c01", "group_by": "c03"},
    {"reducer": "mean", "column_id": "c04", "per_id": "c01"},
    {"reducer": "sum"}, {"reducer": "mean", "column_id": "c03"}, {"unknown": "field"},
])
def test_bad_summary_arguments_are_rejected(summarize, options):
    with pytest.raises(ValueError):
        summarize(**{"reducer": "count", **options})


_REPAIRS = (
    "ticket,service_date,status,fee_cny\n"
    "R01,2026-10-01,已完成,70.00\n"
    "R01,2026-10-01,已完成,30.00\n"
    "R02,2026-10-02,已完成,10.00\n"
    "R03,2026-10-03,已完成,80.00\n"
    "R04,2026-10-04,已完成,60.00\n"
    "R05,2026-10-05,已完成,0.00\n"
    "R06,2026-10-06,已完成,40.00\n"
    "R07,2026-10-07,已完成,10.00\n"
    "R08,2026-10-08,已取消,400.00\n"
    "R09,2026-11-01,已完成,100.00\n"
)


@pytest.mark.parametrize("summarize", [_REPAIRS], indirect=True)
def test_mean_per_ticket_uses_seven_totals_including_zero_not_eight_lines(summarize):
    filters = [*_OCTOBER, {"column_id": "c03", "operator": "eq", "value": "已完成"}]
    result = summarize(reducer="mean", column_id="c04", per_id="c01", filters=filters)
    assert result.kind == "scalar"
    assert result.scalar["mean"]["unit"] == "CNY"
    assert abs(Decimal(result.scalar["mean"]["value"]) * 7 - 300) < Decimal("0.00001")


@pytest.mark.parametrize("summarize", [_REPAIRS], indirect=True)
def test_empty_ticket_selection_returns_no_matching_rows(summarize):
    filters = [{"column_id": "c03", "operator": "eq", "value": "待处理"}]
    result = summarize(reducer="mean", column_id="c04", per_id="c01", filters=filters)
    assert result.kind == "decision"
    assert result.manifest.boundary.reason_code == "no_matching_rows"
    assert result.scalar["mean"]["value"] is None


@pytest.mark.parametrize("summarize", [_REPAIRS.replace("R02,", ",")], indirect=True)
def test_missing_ticket_id_rejected(summarize):
    with pytest.raises(ValueError, match="无缺失"):
        summarize(reducer="mean", column_id="c04", per_id="c01")


def test_top_k_ranks_full_audited_result_and_breaks_ties_by_group(summarize):
    result = summarize(reducer="count", group_by="c03", top_k=2, filters=_OCTOBER)
    assert result.kind == "table"
    assert result.table["rows"] == [
        {"c03": "水电", "count": 2}, {"c03": "网络", "count": 1}, {"c03": "门窗", "count": 1},
    ]


def test_top_k_orders_by_numeric_amount_before_missing_values(summarize):
    result = summarize(reducer="sum", column_id="c04", group_by="c03", top_k=2, filters=_OCTOBER)
    assert [(r["c03"], Decimal(r["sum"]) if r["sum"] is not None else None) for r in result.table["rows"]] == [
        ("水电", 15), ("门窗", 0), ("网络", None),
    ]


@pytest.mark.parametrize("summarize", [_ORDERS.replace("2026-09-30", "")], indirect=True)
def test_line_chart_requires_complete_dates(summarize):
    with pytest.raises(ValueError, match="日期列"):
        summarize(reducer="count", group_by="c02", chart="line")


def test_monthly_line_sorts_numeric_totals_after_filtering(summarize):
    result = summarize(reducer="sum", column_id="c04", group_by="c02", time_grain="month", chart="line",
                       filters=[{"column_id": "c03", "operator": "ne", "value": "网络"}])
    assert result.kind == "table"
    assert [(r["month"], Decimal(r["sum"])) for r in result.table["rows"]] == [
        ("2026-09", 98), ("2026-10", 15), ("2026-11", 66),
    ]


@pytest.mark.parametrize("summarize", [(
    "ticket,service_date,category,fee_cny,status\n"
    "R01,2026-10-12,B,0.00,ok\n"
    "R02,2026-10-05,A,30.00,ok\n"
    "R03,2026-09-20,B,10.00,ok\n"
    "R04,2026-09-02,A,10.00,ok\n"
    "R04,2026-09-02,A,5.00,ok\n"
    "R05,2026-09-04,B,99.00,cancelled\n"
)], indirect=True)
def test_monthly_series_keeps_filter_and_provides_ordered_attribution_evidence(summarize):
    result, facts = summarize(
        reducer="sum", column_id="c04", group_by="c02", time_grain="month", series_by="c03",
        filters=[{"column_id": "c05", "operator": "eq", "value": "ok"}], with_facts=True,
    )
    assert result.table["key_columns"] == ["month", "c03"]
    assert [(r["month"], r["c03"], Decimal(r["sum"])) for r in result.table["rows"]] == [
        ("2026-09", "A", 15), ("2026-09", "B", 10), ("2026-10", "A", 30), ("2026-10", "B", 0),
    ]
    assert [(f.group, Decimal(f.difference), f.source_rows) for f in facts] == [
        ("A", 15, [1, 3]), ("B", -10, [2, 4]),
    ]


def test_monthly_series_preserves_numeric_category_and_avoids_name_collision(summarize):
    result = summarize(reducer="count", group_by="c02", time_grain="month", series_by="c05", filters=_OCTOBER)
    assert result.table["rows"] == [
        {"month": "2026-10", "c05": 1, "summary_count": 3},
        {"month": "2026-10", "c05": 2, "summary_count": 1},
    ]


def test_daily_line_uses_ordered_date_keys(summarize):
    result = summarize(reducer="count", group_by="c02", chart="line", filters=_OCTOBER)
    assert result.table["rows"] == [
        {"c02": "2026-10-01", "count": 1}, {"c02": "2026-10-02", "count": 2},
        {"c02": "2026-10-30", "count": 1},
    ]
