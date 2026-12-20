"""Regression cases for unit-safe observations, comparisons and report fallbacks."""
import json

import pytest
from fastapi.testclient import TestClient

from agent_app.interactive.investigator import _compute_verified_comparisons, _ground_conclusion
from agent_app.interactive.schemas import InvestigationStepResult
from agent_app.schemas.plan import Filter
from agent_app.v2.query import QueryMeasure
from test_v2_agent_api import (
    _batch, _events, _ok, _read, _run_batch, _session, _submit, _tool_response, _upload, _workbench, setup,
)


def test_rows_non_null_and_distinct_share_no_total_or_implicit_entity(setup, monkeypatch):
    # A appears in two groups. Summing distinct counts by category would yield 3 instead of 2.
    data = b"ticket_id,category,fee_cny\nA,water,3\nA,net,5\nB,net,\nB,net,4\n"
    requests = []

    def reply(req):
        requests.append(json.loads(req.content))
        if len(requests) == 1:
            return _batch(_read(), _read(column_id="c03"), _read(reducer="count_distinct", column_id="c01"))
        if len(requests) == 2:
            return _batch(_read(reducer="count_distinct", column_id="c01", group_by="c02"),
                          _read(group_by="c02"))
        return _tool_response("conclude_investigation", {
            "headline": "工单统计", "summary": "共有 4 条明细，按编号去重后有 2 张工单。",
            "findings": [], "recommendations": [],
        })

    with TestClient(_workbench(setup, monkeypatch, reply, enabled=True)) as client:
        _, headers = _session(client)
        dataset = _ok(_upload(client, headers, data), 201)
        run_id = _ok(_submit(client, headers, "工单数和明细行数是多少？", [dataset["dataset_id"]],
                             agent_loop=True), 202)["run_id"]
        assert _events(client, run_id, headers)[-1]["status"] == "SUCCEEDED"
        report = _ok(client.get(f"/api/runs/{run_id}", headers=headers))["investigation"]
    obs = [json.loads(m["content"]) for m in requests[-1]["messages"] if m["role"] == "tool"]
    assert [s["metrics"][0]["value"] for s in obs[:3]] == [4, 3, 2]
    assert [s["measure"]["description"] for s in obs[:3]] == [
        "原始记录行数", "「fee_cny」非空值数", "「ticket_id」去重值数",
    ]
    assert obs[0]["measure"]["count_mode"] == "rows"
    assert obs[1]["measure"]["count_mode"] == "non_null"
    assert obs[2]["measure"]["reducer"] == "count_distinct"
    assert sum(r["count_distinct"] for r in obs[3]["table"]["rows"]) == 3
    assert "verified_comparisons" not in json.dumps(requests)
    assert "订单数" not in json.dumps(requests, ensure_ascii=False)
    assert "2 张工单" in report["summary"]
    assert "filters" not in report["steps"][0]["measure"]


def test_ranking_fallback_precedes_exploratory_group_counts(setup, monkeypatch):
    _, report = _run_batch(setup, monkeypatch, [
        _batch(_read(reducer="sum", group_by="c04", column_id="c06", top_k=2), _read(group_by="c05")),
    ])
    fallback = _ground_conclusion(
        "按收费列出前两类", {"headline": "类别排名", "summary": "{{ev_1_1}}。{{ev_2_1}}。"},
        [InvestigationStepResult.model_validate(s) for s in report["steps"]],
        model_alias="offline", total_elapsed_ms=10,
    )
    assert "数码 40 元" in fallback.summary and "食品 40 元" in fallback.summary
    assert "region" not in fallback.summary and "订单数" not in fallback.summary


def _step(index, *, measure=None, name="sum", unit="CNY"):
    return InvestigationStepResult(
        step_index=index, title="核对", rationale="对比", status="completed", output_kind="scalar",
        metrics=[{"name": name, "unit": unit, "value": index * 10}], measure=measure,
    )


def _measure(**overrides):
    return QueryMeasure(**{
        "dataset_id": "fees", "reducer": "sum", "column_id": "c03", "output": "sum",
        "description": "费用求和", "count_mode": None, "per_id": None,
        "filters": [Filter(column_id="c02", operator="eq", value="东")], **overrides,
    })


@pytest.mark.parametrize("other", [
    _step(2, name="count", unit="count"), _step(2, unit="USD"),
    _step(2, measure=_measure(dataset_id="sales")), _step(2, measure=_measure(column_id="c04")),
    _step(2, measure=_measure(filters=[])), _step(2, measure=_measure(reducer="mean")),
    _step(2, measure=_measure(filters=[Filter(column_id="c02", operator="ne", value="东")])),
])
def test_incompatible_steps_do_not_supply_derived_numbers(other):
    first = _step(1, measure=_measure() if other.measure else None)
    comparisons = _compute_verified_comparisons([first, other])
    assert not comparisons.notes and not comparisons.derived_numbers


def test_same_measure_different_campus_remains_comparable():
    first = _step(1, measure=_measure())
    second = _step(2, measure=_measure(filters=[Filter(column_id="c02", operator="eq", value="西")]))
    note, = _compute_verified_comparisons([first, second]).notes
    assert "费用求和从 10 元 变为 20 元" in note
