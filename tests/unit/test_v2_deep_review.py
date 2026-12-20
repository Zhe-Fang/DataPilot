"""Exercise optional V2 review over HTTP, local audited DSL, SSE and the model usage ledger."""
import json
from decimal import Decimal

import httpx
import pytest
from fastapi.testclient import TestClient

from test_llm_tool_calling import _tool_response
from test_m4_step2_api import _error, _events, _ok, _session, _submit, _upload, setup
from test_v2_agent_api import _workbench


_EAST = "东区订单最多。"
_WEST = "西区订单最多。"
_ALERT = {"verdict": "conflict", "quote": _WEST, "steps": [1], "reason": "东区有两行，西区只有一行。"}
_PATCH = {
    "decision": "revise", "steps": [1], "reason": "按行计数，东区最多。",
    "edits": [{"target": key, "before": _WEST, "after": _EAST} for key in ("summary", "findings_1")],
}


def _json_reply(data):
    return httpx.Response(200, json={
        "model": "deepseek-flash",
        "choices": [{"finish_reason": "stop", "message": {
            "role": "assistant", "content": json.dumps(data, ensure_ascii=False),
        }}],
        "usage": {"prompt_tokens": 150, "completion_tokens": 50, "prompt_cache_hit_tokens": 32},
    })


def _run(setup, monkeypatch, *checks, answer=_EAST, enabled=True, limit=8):
    _, store, executor = setup
    requests = []
    responses = [
        _tool_response("summarize_data", {
            "dataset_id": "retail_orders", "group_by": "c05", "reducer": "count",
        }),
        _tool_response("conclude_investigation", {
            "summary": answer, "findings": [{"claim": answer, "evidence_steps": [1]}],
        }, call_id="done"),
        *[r if isinstance(r, httpx.Response) else _json_reply(r) for r in checks],
    ]

    def reply(request):
        requests.append(json.loads(request.content))
        return responses[len(requests) - 1]

    # Explicit prices make the local mock subject to the daily billed-call cap.
    app = _workbench(setup, monkeypatch, reply, enabled=True, model="deepseek-flash",
                     input_price_per_1m_usd=Decimal("0.30"), output_price_per_1m_usd=Decimal("1.20"),
                     daily_max_calls=limit)
    with TestClient(app) as client:
        session, headers = _session(client)
        data = _ok(_upload(client, headers), 201)
        run_id = _ok(_submit(client, headers, "按行统计，哪个地区订单最多？", [data["dataset_id"]],
                             agent_loop=True, deep_review=enabled), 202)["run_id"]
        terminal = _events(client, run_id, headers)[-1]
        assert terminal["status"] == "SUCCEEDED", terminal
        usage = store.get_run_model_usage(run_id)
        assert terminal["payload"]["model_call_count"] == len(requests) == len(responses) == usage["call_count"]
        assert [mode for mode, *_ in executor.tickets if mode.endswith("_run")] == ["dsl_run"]
        for req in requests[2:]:
            assert req["model"] == "deepseek-flash" and "tools" not in req
            assert req["response_format"] == {"type": "json_object"}
            assert "RAW_ROW_314159" not in json.dumps(req)
        report = _ok(client.get(f"/api/runs/{run_id}", headers=headers))["investigation"]
        state = _ok(client.get(f'/api/sessions/{session["session_id"]}/state', headers=headers))
        assert next(r for r in state["runs"] if r["run_id"] == run_id)["investigation"] == report
        brief = client.get(f"/api/runs/{run_id}/brief?format=markdown", headers=headers)
        assert brief.status_code == 200 and report["summary"] in brief.text
        return report, usage


def test_conflict_revises_once_before_publication_and_accounts_for_both_calls(setup, monkeypatch):
    report, usage = _run(setup, monkeypatch, _ALERT, _PATCH, answer=_WEST)
    assert report["review_status"] == "revised" and report["summary"] == _EAST
    assert report["findings"] == [{"claim": _EAST, "evidence_steps": [1]}]
    assert {row["region"]: row["count"] for row in report["steps"][0]["table_rows"]} == {"东": 2, "西": 1}
    assert usage["input_tokens"] == 2 * 300 + 2 * 150
    assert usage["output_tokens"] == 2 * 80 + 2 * 50
    assert usage["cached_input_tokens"] == 2 * 128 + 2 * 32


@pytest.mark.parametrize("verdict,status", [("pass", "passed"), ("unsure", "unsure")])
def test_no_rewrite_without_a_conflict(setup, monkeypatch, verdict, status):
    report, _ = _run(setup, monkeypatch, {"verdict": verdict, "quote": "", "steps": [], "reason": "未确认冲突。"})
    assert report["review_status"] == status and report["summary"] == _EAST


def test_author_can_refuse_a_bad_suggestion(setup, monkeypatch):
    objection = {**_ALERT, "quote": _EAST, "reason": "西区金额较大，西区订单应更多。"}
    decision = {"decision": "keep", "reason": "按行而非金额判断。", "steps": [1], "edits": []}
    report, _ = _run(setup, monkeypatch, objection, decision)
    assert report["review_status"] == "kept" and report["summary"] == _EAST


@pytest.mark.parametrize("checks,limit", [
    ([{**_ALERT, "quote": "原报告没有这句话。"}], 8),
    ([httpx.Response(503)], 8),
    ([], 2),
    ([_ALERT], 3),
    ([_ALERT, {**_PATCH, "steps": [42]}], 8),
])
def test_invalid_or_unavailable_review_preserves_the_draft(setup, monkeypatch, checks, limit):
    report, _ = _run(setup, monkeypatch, *checks, answer=_WEST, limit=limit)
    assert report["review_status"] == "unavailable" and report["summary"] == _WEST
    assert report["findings"] == [{"claim": _WEST, "evidence_steps": [1]}]


def test_disabled_review_has_no_extra_calls(setup, monkeypatch):
    report, _ = _run(setup, monkeypatch, enabled=False)
    assert report.get("review_status") is None and report["summary"] == _EAST


def test_review_requires_loop_and_never_runs_for_clarification(setup, monkeypatch):
    requests = []

    def reply(request):
        requests.append(json.loads(request.content))
        return _tool_response("ask_user", {"question": "按订单还是明细算？"})

    with TestClient(_workbench(setup, monkeypatch, reply, enabled=True)) as client:
        _, headers = _session(client)
        ids = [_ok(_upload(client, headers), 201)["dataset_id"]]
        _error(_submit(client, headers, "平均金额？", ids, deep_review=True), 400, "INPUT_INVALID")
        run_id = _ok(_submit(client, headers, "平均金额？", ids, agent_loop=True, deep_review=True), 202)["run_id"]
        terminal = _events(client, run_id, headers)[-1]
        assert terminal["payload"]["outcome_kind"] == "guidance"
        assert len(requests) == setup[1].get_run_model_usage(run_id)["call_count"] == 1
