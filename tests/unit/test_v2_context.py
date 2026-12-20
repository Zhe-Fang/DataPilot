"""Context boundaries at the planner wire and the published report."""
import json
from copy import deepcopy

from fastapi.testclient import TestClient

from agent_app.interactive.investigator import _step_observation
from agent_app.interactive.schemas import InvestigationStepResult, TurnMemory
from agent_app.v2 import context
from test_llm_tool_calling import _tool_response
from test_m4_step2_api import _events, _ok, _session, _submit, _upload, setup
from test_v2_agent_api import _batch, _read, _run_batch, _workbench


def test_scoped_history_retains_a_contiguous_tail_of_complete_pairs(monkeypatch):
    turns = [TurnMemory(question=f"第{i}个月", summary="用同一口径", status="completed") for i in range(6)]
    assert len(context.recent_messages(turns)) == 12
    turns[-2] = TurnMemory(question="补充条件", summary="栏" * 320, status="clarification")
    monkeypatch.setattr(context, "TURN_TARGET", 500)
    tail = context.recent_messages(turns)
    assert tail == [{"role": "user", "content": "第5个月"}, {"role": "assistant", "content": "用同一口径"}]
    assert context.recent_messages(turns[:-1])[-1]["content"] == "栏" * 320
    assert not context.recent_messages([])


def test_pressure_preserves_cells_provenance_latest_decision_and_failures(monkeypatch):
    rows = [{"金额": v, "订单": f"2026-05-订单-00{i}"} for i, v in enumerate([None, 0, "-0.0000045", 3.2] * 5)]
    step = InvestigationStepResult(
        step_index=1, title="总额", rationale="核对分组金额", status="completed", basis_text="地区=东",
        table_columns=["订单", "金额"], table_units={"金额": "CNY"}, table_rows=rows, row_count=55,
        comparison_caveats=["不含退款"],
    )
    obs = _step_observation(step, direct=True, decision=1)
    assert obs["table"]["preview_only"]
    obs["evidence"] = ["引用第 1 步"]
    failed = {"step_index": 2, "status": "failed", "decision": 2, "error_code": "BAD_FILTER"}
    history = [obs, failed, dict(obs, decision=3, step_index=3), dict(obs, decision=3, step_index=4)]
    original = deepcopy(history)
    size = sum(len(json.dumps(o, ensure_ascii=False, separators=(",", ":")).encode()) for o in history)
    monkeypatch.setattr(context, "OBSERVATION_TARGET", size)
    assert [json.loads(t) for t in context.encode_observations(history)] == original
    monkeypatch.setattr(context, "OBSERVATION_TARGET", size - 1)
    compact = [json.loads(t) for t in context.encode_observations(history)]
    table = compact[0]["table"]
    table["rows"] = [dict(zip(table["columns"], row, strict=True)) for row in table.pop("rows_in_column_order")]
    assert compact == history == original


def test_nonrectangular_rows_are_not_reinterpreted(monkeypatch):
    monkeypatch.setattr(context, "OBSERVATION_TARGET", 0)
    obs = {"decision": 1, "status": "completed", "table": {
        "columns": ["a", "b"], "rows": [{"a": 0, "other": 3}] * 10,
    }}
    messages = context.encode_observations([obs, dict(obs, decision=2)])
    assert json.loads(messages[0]) == obs


def test_compact_wire_keeps_tool_pairs_and_original_report(setup, monkeypatch):
    monkeypatch.setattr(context, "OBSERVATION_TARGET", 0)
    requests, report = _run_batch(setup, monkeypatch, [
        _batch(_read(group_by="c04"), _read(group_by="c05")),
        _tool_response(*_read(reducer="sum", column_id="c06"), call_id="total"),
    ])
    messages = requests[-1]["messages"]
    calls = [c["id"] for m in messages for c in m.get("tool_calls", [])]
    tools = [m for m in messages if m["role"] == "tool"]
    assert calls == [m["tool_call_id"] for m in tools] == ["read_0", "read_1", "total"]
    for message, step in zip(tools[:2], report["steps"][:2], strict=True):
        packed = json.loads(message["content"])["table"]
        assert packed["rows_in_column_order"] == [
            [row[c] for c in step["table_columns"]] for row in step["table_rows"]
        ]
    assert json.loads(tools[-1]["content"])["metrics"] == report["steps"][-1]["metrics"]
    assert "rows_in_column_order" not in json.dumps(report)


def test_comparison_is_sent_once_outside_individual_tool_results(setup, monkeypatch):
    requests, _ = _run_batch(setup, monkeypatch, [
        _batch(*[_read(reducer="sum", column_id="c06", filters=[
            {"column_id": "c05", "operator": "eq", "value": region},
        ]) for region in ("东", "西")]),
    ])
    messages = requests[-1]["messages"]
    assert all("verified_comparisons" not in m["content"] for m in messages[:-1])
    assert len(json.loads(messages[-1]["content"])["verified_comparisons"]) == 1


def test_workspace_defaults_cross_sessions_without_importing_answers(setup, monkeypatch):
    requests = []

    def reply(request):
        requests.append(json.loads(request.content)["messages"])
        return _tool_response("ask_user", {"question": "按订单还是明细？"})

    with TestClient(_workbench(setup, monkeypatch, reply, enabled=True)) as client:
        prefs = {"default_exclude_refunded": True, "custom_notes": ["免费工单计入分母"]}
        for i, question in enumerate(["东区平均费用", "西区平均费用，包含退款", "南区平均费用"]):
            _, headers = _session(client, f"session_pref_{i}")
            if i != 1:
                _ok(client.put("/api/preferences", headers=headers, json=prefs if i == 0 else {}))
            data = _ok(_upload(client, headers), 201)
            run = _ok(_submit(client, headers, question, [data["dataset_id"]], agent_loop=True), 202)
            assert _events(client, run["run_id"], headers)[-1]["status"] == "SUCCEEDED"

    assert len(requests) == 3
    system, current, follow = requests[1]
    assert json.loads(follow["content"])["completed_steps"] == 0
    assert "当前问题明确的口径优先" in system["content"]
    state = json.loads(current["content"])
    assert state["question"] == "西区平均费用，包含退款"
    assert state["user_preferences"] == {"default_exclude_refunded": True, "notes": ["免费工单计入分母"]}
    assert "东区" not in current["content"]
    assert "user_preferences" not in json.dumps(requests[2])
