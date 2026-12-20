"""Check what the model actually receives across a series of workbench submissions."""
import json

from fastapi.testclient import TestClient

from test_llm_tool_calling import _tool_response
from test_m4_step2_api import UPDATED_RETAIL, _events, _ok, _session, _submit, _upload, setup
from test_v2_agent_api import _read, _workbench


def _turn(client, headers, dataset, question):
    run = _ok(_submit(client, headers, question, [dataset], agent_loop=True), 202)
    assert _events(client, run["run_id"], headers)[-1]["status"] == "SUCCEEDED"


def test_long_dialogue_switch_and_replacement_do_not_imply_false_recency(setup, monkeypatch):
    prompts = []

    def reply(request):
        prompts.append(json.loads(request.content)["messages"])
        return _tool_response("ask_user", {"question": "请选择月份。"})

    with TestClient(_workbench(setup, monkeypatch, reply, enabled=True)) as client:
        _, headers = _session(client)
        a = _ok(_upload(client, headers), 201)["dataset_id"]
        b = _ok(_upload(client, headers, dataset_id="other"), 201)["dataset_id"]
        questions = [f"统计门店{i}的销售额" for i in range(7)]
        for q in questions:
            _turn(client, headers, a, q)
        _turn(client, headers, b, "汇总专柜营业额")
        _turn(client, headers, a, "按照上一问的口径统计")
        _turn(client, headers, a, "选三月")
        _ok(_upload(client, headers, UPDATED_RETAIL), 201)
        _turn(client, headers, a, "新表用同样的口径")

    assert len(prompts) == 11
    assert [m["content"] for m in prompts[6][1:-2:2]] == questions[:6]
    assert len(prompts[7]) == len(prompts[8]) == len(prompts[10]) == 3
    assert [m["content"] for m in prompts[9][1:-2:2]] == ["按照上一问的口径统计"]
    assert "专柜" not in json.dumps(prompts[8], ensure_ascii=False)
    assert "previous_scalar_scope" not in json.loads(prompts[8][-2]["content"])


def test_tail_correction_and_applied_scope_survive_short_answer_and_preference_reset(setup, monkeypatch):
    prompts = []

    def reply(request):
        prompts.append(json.loads(request.content)["messages"])
        if len(prompts) == 1:
            return _tool_response(*_read(column_id="c06", reducer="sum", filters=[
                {"column_id": "c05", "operator": "eq", "value": "东"},
                {"column_id": "c07", "operator": "eq", "value": 0},
            ]))
        if len(prompts) == 2:
            return _tool_response("conclude_investigation", {"summary": "合计 30 元。", "findings": []})
        return _tool_response("ask_user", {"question": "确认按西区统计？"})

    with TestClient(_workbench(setup, monkeypatch, reply, enabled=True)) as client:
        _, headers = _session(client)
        dataset = _ok(_upload(client, headers), 201)["dataset_id"]
        _ok(client.put("/api/preferences", json={"default_exclude_refunded": True}, headers=headers))
        question = "原计划统计西区。" + "补充背景。" * 60 + "最终只统计东区金额。"
        _turn(client, headers, dataset, question)
        _ok(client.put("/api/preferences", json={}, headers=headers))
        _turn(client, headers, dataset, "沿用刚才的统计口径，改为西区。")
        _turn(client, headers, dataset, "需要确认什么？")

    assert json.loads(prompts[0][-2]["content"])["question"] == question
    remembered = prompts[2][1]["content"]
    assert len(remembered) <= 256 and "省略" in remembered and remembered.endswith("最终只统计东区金额。")
    state = json.loads(prompts[2][-2]["content"])
    assert "user_preferences" not in state
    scope = state["previous_scalar_scope"]
    assert "is_refunded = 0" in scope["basis"] and "东" in scope["basis"]
    assert set(scope) == {"dataset_id", "measure", "basis"}
    assert "30" not in json.dumps(scope, ensure_ascii=False) and "RAW_ROW" not in json.dumps(prompts)
    assert "previous_scalar_scope" not in json.loads(prompts[3][-2]["content"])
