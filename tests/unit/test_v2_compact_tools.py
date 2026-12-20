"""V2 contract through the real HTTP + SSE boundary, using an offline model and a fixed code fixture."""
import json

import httpx
import pytest
from fastapi.testclient import TestClient

from test_llm_tool_calling import MARGIN_CSV, _MARGIN_PYTHON_CODE
from test_v2_agent_api import _events, _ok, _session, _submit, _tool_response, _upload, _workbench, setup


CALC = {
    "dataset_id": "margin_sales", "goal": "按渠道计算毛利率 (sum(c04) - sum(c05)) / sum(c04) * 100",
    "fields": [{"name": "channel", "type": "string"}, {"name": "margin_pct", "type": "number", "unit": "%"}],
    "key_columns": ["channel"], "denominator": "sum(revenue_cny) per channel",
}


def _run(setup, monkeypatch, reply):
    requests = []

    def handler(req):
        payload = json.loads(req.content)
        requests.append(payload)
        return reply(payload, len(requests))

    with TestClient(_workbench(setup, monkeypatch, handler, enabled=True)) as client:
        _, headers = _session(client)
        data = _ok(_upload(client, headers, MARGIN_CSV, dataset_id="margin_sales", filename="margin.csv"), 201)
        run_id = _ok(_submit(client, headers, "按渠道计算毛利率", [data["dataset_id"]],
                             agent_loop=True, authorize_python=True), 202)["run_id"]
        events = _events(client, run_id, headers)
        detail = _ok(client.get(f"/api/runs/{run_id}", headers=headers))
    return requests, events, detail


def test_compact_python_uses_host_approval_and_returns_audited_table(setup, monkeypatch):
    def reply(payload, n):
        if n == 1:
            return _tool_response("run_python_step", CALC, call_id="py_1")
        if not payload.get("tools"):
            return httpx.Response(200, json={
                "model": "deepseek-flash", "choices": [{"finish_reason": "stop", "message": {
                    "role": "assistant", "content": json.dumps({"python": _MARGIN_PYTHON_CODE}),
                }}], "usage": {"prompt_tokens": 300, "completion_tokens": 110, "total_tokens": 410},
            })
        answer = "各渠道毛利率均为40%。"
        return _tool_response("conclude_investigation", {
            "headline": "渠道毛利率", "summary": answer,
            "findings": [{"claim": answer, "evidence_steps": [1]}], "recommendations": [],
        }, call_id="done")

    requests, events, detail = _run(setup, monkeypatch, reply)
    assert events[-1]["status"] == "SUCCEEDED", [(e["event_type"], e["status"]) for e in events]
    assert len(requests) == events[-1]["payload"]["model_call_count"] == 3
    assert {t["function"]["name"] for t in requests[0]["tools"]} == {
        "ask_user", "summarize_data", "run_python_step", "conclude_investigation",
    }
    assert "approval_id" not in json.dumps(requests)
    codegen = json.loads(requests[1]["messages"][-1]["content"])
    assert codegen["source_columns"]["c04"] == "revenue_cny"
    assert "margin_pct" not in codegen["source_columns"].values()
    for p in (requests[0], requests[-1]):
        assert not any(k in json.dumps(p) for k in ("run_dsl_step", "basis_card", "outside_dsl_reason"))
    report = detail["investigation"]
    assert report["verification_level"] == "sandbox_audited"
    step, = report["steps"]
    assert step["route"] == "python"
    assert [float(row["margin_pct"]) for row in step["table_rows"]] == [40, 40]


@pytest.mark.parametrize("prior", [False, True])
def test_codegen_unavailable_stops_without_heal_or_synthesis(setup, monkeypatch, prior):
    def reply(payload, n):
        if prior and n == 1:
            return _tool_response("summarize_data", {
                "dataset_id": "margin_sales", "column_id": "c04", "reducer": "sum",
            }, call_id="revenue")
        if payload.get("tools"):
            return _tool_response("run_python_step", CALC, call_id="py_1")
        return httpx.Response(503, json={"error": {"message": "offline"}})

    requests, events, detail = _run(setup, monkeypatch, reply)
    assert len(requests) == 2 + int(prior)
    assert not any(mode == "python_run" for mode, *_ in setup[2].tickets)
    if prior:
        assert events[-1]["status"] == "SUCCEEDED"
        assert "仅展示" in detail["investigation"]["caveats"][0]
        assert "仅完成部分" in detail["investigation"]["headline"]
        assert len(detail["investigation"]["steps"]) == 1
    else:
        assert events[-1]["status"] == "FAILED"
        assert detail["error_code"] == "PROVIDER_ERROR"


@pytest.mark.parametrize(("tool", "args"), [
    ("run_dsl_step", {"plan": {}}),
    ("run_python_step", {**CALC, "approval_id": "fake"}),
    ("run_python_step", {**CALC, "python": "pass"}),
])
def test_v2_rejects_raw_plans_and_model_authorization(setup, monkeypatch, tool, args):
    def reply(_, n):
        if n == 1:
            return _tool_response(tool, args, call_id="bad")
        return _tool_response("ask_user", {"question": "如何计算毛利率？"})

    requests, events, _ = _run(setup, monkeypatch, reply)
    assert len(requests) == 2 and events[-1]["status"] == "SUCCEEDED"
    assert not any(mode.endswith("_run") for mode, *_ in setup[2].tickets)
    assert all(t["function"]["name"] != "run_dsl_step" for p in requests for t in p["tools"])
