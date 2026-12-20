"""Trace regressions from the first holdout, using the workbench and local DSL executor."""
import json
from dataclasses import replace

from fastapi.testclient import TestClient

from agent_app.interactive import investigator
from test_llm_tool_calling import _tool_response
from test_m4_step2_api import _events, _ok, _session, _submit, _upload, setup
from test_v2_agent_api import _batch, _read, _run_batch, _workbench


def test_category_lookup_preserves_distinct_spellings_and_target_filters(setup, monkeypatch):
    data = (
        "region,order_date,is_refunded,amount_cny\n"
        "东,2025-10-01,0,90\n东区,2025-10-02,0,13\n"
        "东区,2025-10-03,1,7\n东区,2025-11-01,0,25\n"
    ).encode()
    requests = []
    filters = [
        {"column_id": "c01", "operator": "eq", "value": "东区"},
        {"column_id": "c02", "operator": "gte", "value": "2025-10-01"},
        {"column_id": "c02", "operator": "lt", "value": "2025-11-01"},
        {"column_id": "c03", "operator": "eq", "value": 0},
    ]

    def reply(request):
        requests.append(json.loads(request.content)["messages"])
        if len(requests) == 1:
            return _tool_response(*_read(group_by="c01"), call_id="lookup")
        if len(requests) == 2:
            return _tool_response(*_read(column_id="c04", reducer="sum", filters=filters), call_id="total")
        return _tool_response("conclude_investigation", {
            "summary": "东区未退款金额为 13 元。",
            "findings": [{"claim": "东区未退款金额为 13 元。", "evidence_steps": [2]}],
        })

    with TestClient(_workbench(setup, monkeypatch, reply, enabled=True)) as client:
        _, headers = _session(client)
        dataset = _ok(_upload(client, headers, data), 201)
        run = _ok(_submit(client, headers, "2025 年 10 月东区未退款金额合计？",
                          [dataset["dataset_id"]], agent_loop=True), 202)
        assert _events(client, run["run_id"], headers)[-1]["status"] == "SUCCEEDED"
        report = _ok(client.get(f"/api/runs/{run['run_id']}", headers=headers))["investigation"]

    lookup, = [m for m in requests[1] if m["role"] == "tool"]
    rows = json.loads(lookup["content"])["table"]["rows"]
    assert {r["region"]: r["count"] for r in rows} == {"东": 1, "东区": 3}
    assert [m["tool_call_id"] for m in requests[2] if m["role"] == "tool"] == ["lookup", "total"]
    assert int(report["steps"][1]["metrics"][0]["value"]) == 13
    assert report["findings"][0]["evidence_steps"] == [2]


def test_rejected_count_is_not_the_successful_max_in_the_same_decision(setup, monkeypatch):
    bad = _read(filters=[{"column_id": "c06", "operator": "gte", "value": "100"}])
    requests, report = _run_batch(setup, monkeypatch, [
        _batch(_read(group_by="c04")),
        _batch(_read(reducer="max", column_id="c06", group_by="c04"), bad),
    ])
    messages = requests[-1]["messages"]
    assert len(report["steps"]) == 2
    observations = [m for m in messages if m["role"] == "tool"]
    assert len(observations) == 2
    last = json.loads(observations[-1]["content"])
    assert observations[-1]["tool_call_id"] == "read_0"
    assert last["status"] == "completed" and last["measure"]["reducer"] == "max"
    rejected, = json.loads(messages[-1]["content"])["call_feedback"]
    assert rejected["decision"] == last["decision"] == 2
    assert rejected["tool_call_id"] == "read_1" and rejected["status"] == "rejected"
    assert rejected["tool"] == "summarize_data" and rejected["reducer"] == "count"
    assert rejected["filters"] == [["c06", "gte"]]
    assert "100" not in json.dumps(rejected) and "step_index" not in rejected


def test_middle_rejection_survives_batch_split_but_does_not_repeat(setup, monkeypatch):
    bad = _read(filters=[{"column_id": "c03", "operator": "gte", "value": "not-a-date"}])
    requests, report = _run_batch(setup, monkeypatch, [
        _batch(_read(), bad, _read(group_by="c04"), _read(group_by="c05")),
        _batch(_read(group_by="c07")),
    ])
    assert len(report["steps"]) == 4
    rejected, = json.loads(requests[1]["messages"][-1]["content"])["call_feedback"]
    assert rejected["decision"] == 1 and rejected["tool_call_id"] == "read_1"
    assert "not-a-date" not in json.dumps(rejected)
    assert "call_feedback" not in json.loads(requests[2]["messages"][-1]["content"])


def test_failed_step_does_not_shift_published_citations_or_export(setup, monkeypatch):
    real_run = investigator.run_dsl_plan
    attempts, requests = [], []

    def corrupt_one(*args, **kwargs):
        result = real_run(*args, **kwargs)
        attempts.append(result.plan_sha256)
        return replace(result, plan_sha256="0" * 64) if len(attempts) == 3 else result

    monkeypatch.setattr(investigator, "run_dsl_plan", corrupt_one)

    def reply(request):
        requests.append(json.loads(request.content))
        if len(requests) == 1:
            return _batch(_read(), _read(group_by="c04"), _read(group_by="c05"),
                          _read(reducer="min", column_id="c06"), _read(reducer="max", column_id="c06"))
        return _tool_response("conclude_investigation", {
            "summary": "最小值见步骤4，最大值见步骤5。",
            "findings": [{"claim": "极值见步骤4、5。", "evidence_steps": [4, 5]},
                         {"claim": "引用了失败记录。", "evidence_steps": [3, 5]}],
        }, call_id="done")

    with TestClient(_workbench(setup, monkeypatch, reply, enabled=True)) as client:
        _, headers = _session(client)
        d = _ok(_upload(client, headers), 201)
        rid = _ok(_submit(client, headers, "查金额极值", [d["dataset_id"]], agent_loop=True), 202)["run_id"]
        events = _events(client, rid, headers)
        assert events[-1]["status"] == "SUCCEEDED"
        obs = [json.loads(m["content"]) for m in requests[-1]["messages"] if m["role"] == "tool"]
        assert [(o["step_index"], o["status"]) for o in obs if o["status"] == "failed"] == [(3, "failed")]
        report = _ok(client.get(f"/api/runs/{rid}", headers=headers))["investigation"]
        assert [s["step_index"] for s in report["steps"]] == [1, 2, 4, 5]
        assert "步骤5" in report["summary"]
        finding, = report["findings"]
        assert finding["evidence_steps"] == [4, 5]
        for fmt in ("markdown", "html"):
            response = client.get(f"/api/runs/{rid}/brief?format={fmt}", headers=headers)
            assert response.status_code == 200
            assert "步骤 5" in response.text and "步骤 3" not in response.text
