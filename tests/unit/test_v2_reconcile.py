"""Two-month overlap accounting with real DSL execution and offline model responses."""
import json
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient

from agent_app.v2.evidence import reconcile_facts
from agent_app.v2.loop import AgentLoop
from agent_app.v2.query import QueryMeasure
from test_llm_tool_calling import _tool_response
from test_m4_step2_api import _events, _ok, _session, _submit, _upload, setup
from test_v2_agent_api import _workbench
from test_v2_query import summarize

SALES = """date,channel,category,paid_cny,status
2026-07-01,直播,数码,400,完成
2026-07-02,直播,数码,300,完成
2026-07-01,直播,家居,260,完成
2026-07-01,门店,家居,80,完成
2026-08-01,直播,数码,150,完成
2026-08-01,直播,家居,120,完成
2026-08-01,门店,数码,160,完成
2026-08-01,门店,家居,280,完成
2026-08-01,门店,家居,300,取消
"""
TARGETS = [{"column_id": "c02", "value": "直播"}, {"column_id": "c03", "value": "数码"}]
QUERY = {"dataset_id": "sales", "reducer": "sum", "column_id": "c04", "group_by": "c01",
         "time_grain": "month", "reconcile_by": TARGETS,
         "filters": [{"column_id": "c05", "operator": "eq", "value": "完成"}]}


def test_loop_reconciles_same_scope_from_one_audited_query(setup, monkeypatch):
    requests = []

    def reply(request):
        requests.append(json.loads(request.content))
        if len(requests) == 1:
            return _tool_response("summarize_data", QUERY, call_id="overlap")
        return _tool_response("conclude_investigation", {
            "summary": "并集减少530元，其他增加200元，合计减少330元。",
            "findings": [{"claim": "合计减少330元。", "evidence_steps": [1]}],
        }, call_id="finish")

    with TestClient(_workbench(setup, monkeypatch, reply, enabled=True)) as client:
        _, headers = _session(client)
        data = _ok(_upload(client, headers, SALES.encode(), dataset_id="sales", filename="sales.csv"), 201)
        run_id = _ok(_submit(client, headers, "核对直播和数码的实收变化", [data["dataset_id"]],
                             agent_loop=True), 202)["run_id"]
        events = _events(client, run_id, headers)
        assert events[-1]["status"] == "SUCCEEDED", events[-1]
        step, = _ok(client.get(f"/api/runs/{run_id}", headers=headers))["investigation"]["steps"]
    assert len(requests) == 2 and sum(m == "dsl_run" for m, *_ in setup[2].tickets) == 1
    tool, = [m for m in requests[-1]["messages"] if m["role"] == "tool"]
    observation = json.loads(tool["content"])
    facts = step["evidence"]
    assert observation["evidence"] == [f["text"] for f in facts]
    assert "channel=直播" in observation["basis"] and "category=数码" in observation["basis"]
    assert [Decimal(f["difference"]) for f in facts] == [-690, -390, -550, -530, 200, -330]
    union, rest, total = [set(f["source_rows"]) for f in facts[-3:]]
    assert union.isdisjoint(rest) and union | rest == total == set(range(1, 8))
    assert all(f["unit"] == "CNY" for f in facts)


@pytest.mark.parametrize("overrides", [
    {"reducer": "mean"}, {"top_k": 1}, {"chart": "line"}, {"series_by": "c02"},
    {"reconcile_by": [TARGETS[0]] * 2},
    {"filters": [{"column_id": "c02", "operator": "eq", "value": "直播"}]},
])
@pytest.mark.parametrize("summarize", [SALES], indirect=True)
def test_rejects_invalid_scopes_before_execution(summarize, overrides):
    with pytest.raises(ValueError):
        summarize(**{**QUERY, "dataset_id": "orders", **overrides})


def test_different_values_on_same_cube_are_distinct_queries():
    loop = AgentLoop({}, False)
    action = {"action": "query", "plan": {}, "_reconcile_by": TARGETS}
    assert not loop.repeated(action)
    assert loop.repeated(action)
    assert not loop.repeated({**action, "_reconcile_by": [TARGETS[0], dict(TARGETS[1], value="家居")]})


def _check(rows, truncated=False):
    measure = QueryMeasure(dataset_id="sales", reducer="sum", column_id="c04", output="sum",
                           description="实收", count_mode=None, per_id=None)
    table = {"key_columns": ["month", "c02", "c03"], "units": {"sum": "CNY"},
             "truncated": truncated, "total_rows": len(rows) + int(truncated), "rows": [
                 dict(month=m, c02=a, c03=b, sum=value) for m, a, b, value in rows]}
    notes = []
    facts = reconcile_facts(1, measure, TARGETS, table,
                            {"c02": "渠道", "c03": "类别", "c04": "实收"}, notes)
    return {f.group: f for f in facts}, notes


def test_disjoint_scopes_and_real_zero_use_exact_amounts():
    rows = [("2026-01", "直播", "家居", "0"), ("2026-02", "门店", "数码", "0.30"),
            ("2026-01", "门店", "家居", "-0.1"), ("2026-02", "其他", "其他", "0.20")]
    facts, notes = _check(rows)
    assert "两组交集" not in facts and any("交集" in n and "无记录" in n for n in notes)
    assert facts["两组并集（已去重）"].values == ["0", "0.30"]
    assert Decimal(facts["筛选范围合计"].difference) == Decimal("0.60")
    assert not _check(rows, truncated=True)[0]
    assert not _check(rows[:1])[0]
    assert not _check(rows + [("2026-03", "门店", "家居", "1")])[0]
    assert not _check(rows + [("2026-02", "直播", "数码", None)])[0]
    assert not _check(rows[1:])[0]
