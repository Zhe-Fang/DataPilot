"""Exercise V2 through HTTP, SSE and audited DSL without Docker or an external model."""

import json
from decimal import Decimal

import httpx
import pytest
from fastapi.testclient import TestClient

from agent_app.api.app import create_app
from agent_app.llm import LlmSettings, OpenAICompatibleClient
from test_llm_tool_calling import _tool_response
from test_m4_step2_api import IMAGE, _error, _events, _ok, _session, _submit, _upload, setup


def _workbench(setup, monkeypatch, handler, **settings):
    _, store, executor = setup
    monkeypatch.setattr(
        "agent_app.api.app.OpenAICompatibleClient",
        lambda config: OpenAICompatibleClient(config, transport=httpx.MockTransport(handler)),
    )
    return create_app(
        store=store, executor=executor, data_root=executor.staging_root.parent, image_id=IMAGE,
        enable_mcp=False, enable_rag=False,
        llm_settings=LlmSettings(base_url="http://127.0.0.1:1", narrate=False, **settings),
    )


@pytest.mark.parametrize(("enabled", "use_tools"), [(False, True), (True, False)])
def test_unavailable_loop_is_rejected_before_execution(setup, monkeypatch, enabled, use_tools):
    def reject_call(_):
        pytest.fail("Unavailable V2 must not reach the model")

    app = _workbench(setup, monkeypatch, reject_call, enabled=enabled, use_tool_calling=use_tools)
    with TestClient(app) as client:
        assert _ok(client.get("/api/health"))["agent_loop_available"] is False
        session, headers = _session(client)
        dataset = _ok(_upload(client, headers), 201)
        _error(_submit(client, headers, "统计总金额", [dataset["dataset_id"]], agent_loop=True), 400, "INPUT_INVALID")
        state = _ok(client.get(f'/api/sessions/{session["session_id"]}/state', headers=headers))
        assert state["runs"] == []


def test_workbench_loop_uses_verified_observation_and_persists_report(setup, monkeypatch):
    _, store, executor = setup
    requests = []
    query = {"dataset_id": "retail_orders", "column_id": "c06", "reducer": "sum"}
    answer = "全部订单金额合计为 80 元。"

    def reply(request):
        requests.append(json.loads(request.content))
        if len(requests) == 1:
            return _tool_response("summarize_data", query, call_id="sum_orders")
        return _tool_response("conclude_investigation", {
            "headline": "订单金额汇总", "summary": answer,
            "findings": [{"claim": answer, "evidence_steps": [1]}], "recommendations": [],
        }, call_id="finish")

    app = _workbench(setup, monkeypatch, reply, enabled=True)
    with TestClient(app) as client:
        assert _ok(client.get("/api/health"))["agent_loop_available"] is True
        session, headers = _session(client)
        data = _ok(_upload(client, headers), 201)
        # A simple total would normally take the single-plan route.
        run_id = _ok(_submit(
            client, {**headers, "X-Run-Lifetime": "event-stream"}, "全部订单的金额合计多少？含退款订单。",
            [data["dataset_id"]], agent_loop=True,
        ), 202)["run_id"]
        events = _events(client, run_id, headers)
        assert events[-1]["status"] == "SUCCEEDED", events
        assert [e["event_type"] for e in events if e["event_type"].startswith("step_")] == ["step_start", "step_done"]
        assert events[-1]["payload"]["model_call_count"] == len(requests) == 2
        assert store.get_run_model_usage(run_id)["call_count"] == 2
        names = {tool["function"]["name"] for tool in requests[0]["tools"]}
        assert "summarize_data" in names and "run_python_step" not in names
        assert [mode for mode, *_ in executor.tickets if mode.endswith("_run")] == ["dsl_run"]
        observation, = [m for m in requests[1]["messages"] if m["role"] == "tool"]
        assert observation["tool_call_id"] == "sum_orders"
        metric, = json.loads(observation["content"])["metrics"]
        assert Decimal(str(metric["value"])) == 80
        assert "RAW_ROW_314159" not in json.dumps(requests)

        detail = _ok(client.get(f"/api/runs/{run_id}", headers=headers))
        assert detail["outcome_kind"] == "investigation"
        report = detail["investigation"]
        assert report["agent_loop"] is True and report["verification_level"] == "verified_dsl"
        assert report["summary_source"] == "direct" and not report["grounded"]
        assert report["headline"] == "数据分析结果"
        for fmt in ("markdown", "html"):
            brief = client.get(f"/api/runs/{run_id}/brief?format={fmt}", headers=headers)
            assert brief.status_code == 200 and "未经逐句核验" in brief.text and "分析发现" in brief.text
        assert report["summary"] == answer
        assert not report["next_questions"] and not report["hypotheses"] and not report["recommendations"]
        assert report["findings"][0]["evidence_steps"] == [1]
        assert report["steps"][0]["metrics"] == [metric]
        state = _ok(client.get(f'/api/sessions/{session["session_id"]}/state', headers=headers))
        assert next(r for r in state["runs"] if r["run_id"] == run_id)["investigation"] == report


def test_loop_clarifies_before_computing_without_publishing_metrics(setup, monkeypatch):
    _, store, executor = setup
    clarification = "按订单还是按收费明细计算平均金额？"

    def reply(_):
        return _tool_response("ask_user", {"question": clarification})

    with TestClient(_workbench(setup, monkeypatch, reply, enabled=True)) as client:
        _, headers = _session(client)
        data = _ok(_upload(client, headers), 201)
        run_id = _ok(_submit(client, headers, "平均金额多少？", [data["dataset_id"]], agent_loop=True), 202)["run_id"]
        terminal = _events(client, run_id, headers)[-1]
        assert terminal["event_type"] == "terminal"
        assert clarification in terminal["payload"]["guidance"]
        detail = _ok(client.get(f"/api/runs/{run_id}", headers=headers))
        assert detail["outcome_kind"] == "guidance" and detail["guidance"] == terminal["payload"]["guidance"]
        assert detail["verification_level"] is None and detail["investigation"] is None
        assert store.get_run_model_usage(run_id)["call_count"] == 1
        assert not any(mode.endswith("_run") for mode, *_ in executor.tickets)


def test_loop_blocks_duplicate_query_and_reserves_last_turn_for_delivery(setup, monkeypatch):
    requests = []
    reducers = ["min", "min", "max", "max", "sum", "sum"]

    def reply(request):
        requests.append(json.loads(request.content))
        turn = len(requests)
        if turn <= len(reducers):
            return _tool_response("summarize_data", {
                "dataset_id": "retail_orders", "column_id": "c06", "reducer": reducers[turn - 1],
            }, call_id=f"amount_{turn}")
        return _tool_response("conclude_investigation", {
            "headline": "订单金额", "summary": "最低 10 元，最高 40 元。",
            "findings": [{"claim": "最高金额为 40 元。", "evidence_steps": [2]}], "recommendations": [],
        }, call_id="finish")

    with TestClient(_workbench(setup, monkeypatch, reply, enabled=True)) as client:
        _, headers = _session(client)
        data = _ok(_upload(client, headers), 201)
        run_id = _ok(_submit(
            client, headers, "列出订单最低和最高金额。", [data["dataset_id"]], agent_loop=True,
        ), 202)["run_id"]
        events = _events(client, run_id, headers)
        assert events[-1]["status"] == "SUCCEEDED", events
        assert len(requests) == 7
        final_tools = {tool["function"]["name"] for tool in requests[-1]["tools"]}
        assert final_tools == {"conclude_investigation", "ask_user"}
        assert sum(mode == "dsl_run" for mode, *_ in setup[2].tickets) == 3
        report = _ok(client.get(f"/api/runs/{run_id}", headers=headers))["investigation"]
        assert [Decimal(str(s["metrics"][0]["value"])) for s in report["steps"]] == [10, 40, 80]
        assert report["findings"][0]["evidence_steps"] == [2]


@pytest.mark.parametrize("extra_query", [False, True])
def test_ticket_average_is_delivered_even_if_last_turn_requests_more_data(setup, monkeypatch, extra_query):
    from test_v2_query import _OCTOBER, _REPAIRS

    requests = []
    scope = {"dataset_id": "repairs", "filters": [
        *_OCTOBER, {"column_id": "c03", "operator": "eq", "value": "已完成"},
    ]}
    queries = [
        {"reducer": "count"},
        {"reducer": "count_distinct", "column_id": "c01"},
        {"reducer": "mean", "column_id": "c04", "per_id": "c01"},
        {"reducer": "sum", "column_id": "c04"},
        {"reducer": "max", "column_id": "c04"},
        {"reducer": "min", "column_id": "c04"},
        {"reducer": "mean", "column_id": "c04"},
    ]

    def reply(request):
        requests.append(json.loads(request.content))
        turn = len(requests)
        if turn < 7 or extra_query:
            return _tool_response("summarize_data", {**scope, **queries[turn - 1]}, call_id=f"calc_{turn}")
        return _tool_response("conclude_investigation", {
            "headline": "已完成工单平均收费 300 元", "summary": "平均每张工单收费 42.86 元。",
            "findings": [{"claim": "每张工单平均收费 42.86 元。", "evidence_steps": [3]}],
            "recommendations": [],
        }, call_id="finish")

    with TestClient(_workbench(setup, monkeypatch, reply, enabled=True)) as client:
        _, headers = _session(client)
        data = _ok(_upload(client, headers, _REPAIRS.encode(), dataset_id="repairs", filename="repairs.csv"), 201)
        run_id = _ok(_submit(
            client, headers, "10 月已完成的工单平均每张收费多少？免费工单也算。",
            [data["dataset_id"]], agent_loop=True,
        ), 202)["run_id"]
        assert _events(client, run_id, headers)[-1]["status"] == "SUCCEEDED"
        assert len(requests) == 7
        assert sum(mode == "dsl_run" for mode, *_ in setup[2].tickets) == 6
        report = _ok(client.get(f"/api/runs/{run_id}", headers=headers))["investigation"]
        values = [Decimal(str(s["metrics"][0]["value"])) for s in report["steps"]]
        assert values[:2] == [8, 7]
        assert values[3] == 300
        assert values[2].quantize(Decimal("0.01")) == Decimal("42.86")
        assert "Return 1 JSON plan" not in requests[0]["messages"][0]["content"]
        if extra_query:
            assert any("42.86 元" in item["claim"] and item["evidence_steps"] == [3]
                       for item in report["findings"])
        else:
            assert "300" not in report["headline"]
            assert "42.86 元" in report["summary"]
            assert report["findings"][0]["evidence_steps"] == [3]


def test_loop_rejects_unapproved_python_and_allows_clarification(setup, monkeypatch):
    requests = []

    def reply(request):
        requests.append(json.loads(request.content))
        if len(requests) == 1:
            return _tool_response("run_python_step", {"intent": "计算总额"}, call_id="denied")
        return _tool_response("ask_user", {"question": "是否包含取消的订单？"}, call_id="ask")

    with TestClient(_workbench(setup, monkeypatch, reply, enabled=True)) as client:
        _, headers = _session(client)
        data = _ok(_upload(client, headers), 201)
        run_id = _ok(_submit(client, headers, "订单总额", [data["dataset_id"]], agent_loop=True), 202)["run_id"]
        assert _events(client, run_id, headers)[-1]["payload"]["guidance"].endswith("是否包含取消的订单？")
        assert len(requests) == 2
        assert "当前轮次不允许" in requests[-1]["messages"][-1]["content"]
        assert not any(mode.endswith("_run") for mode, *_ in setup[2].tickets)


def _batch(*calls):
    data = _tool_response("summarize_data", {}).json()
    data["choices"][0]["message"]["tool_calls"] = [
        {"id": f"read_{i}", "type": "function",
         "function": {"name": name, "arguments": json.dumps(args, ensure_ascii=False)}}
        for i, (name, args) in enumerate(calls)
    ]
    return httpx.Response(200, json=data)


def _read(**kwargs):
    return ("summarize_data", {"dataset_id": "retail_orders", "reducer": "count", **kwargs})


def _run_batch(setup, monkeypatch, answers, *, findings=None, batches=None):
    requests = []

    def reply(request):
        requests.append(json.loads(request.content))
        if len(requests) <= len(answers):
            return answers[len(requests) - 1]
        return _tool_response("conclude_investigation", {
            "headline": "汇总", "summary": "已按要求汇总。", "findings": findings or [], "recommendations": [],
        }, call_id="finish")

    with TestClient(_workbench(setup, monkeypatch, reply, enabled=True)) as client:
        _, headers = _session(client)
        data = _ok(_upload(client, headers), 201)
        run_id = _ok(_submit(client, headers, "汇总收费情况", [data["dataset_id"]], agent_loop=True), 202)["run_id"]
        events = _events(client, run_id, headers)
        assert events[-1]["status"] == "SUCCEEDED", events
        report = _ok(client.get(f"/api/runs/{run_id}", headers=headers))["investigation"]
        if batches:
            starts = [e["payload"] for e in events if e["event_type"] == "step_start"]
            assert [s["batch_index"] for s in starts] == batches
            assert all(s["batch_count"] == max(batches) for s in starts)
        assert len(requests) == len(answers) + 1
        assert sum(mode == "dsl_run" for mode, *_ in setup[2].tickets) == len(report["steps"])
        return requests, report


def test_group_three_reads_in_one_turn_and_match_observation_ids(setup, monkeypatch):
    requests, report = _run_batch(setup, monkeypatch, [
        _batch(_read(group_by="c04"), _read(group_by="c05"), _read(group_by="c07")),
    ])
    assert requests[0]["parallel_tool_calls"] is True
    messages = requests[1]["messages"]
    assistant, = [m for m in messages if m["role"] == "assistant"]
    ids = [t["id"] for t in assistant["tool_calls"]]
    assert ids == ["read_0", "read_1", "read_2"]
    assert ids == [m["tool_call_id"] for m in messages if m["role"] == "tool"]
    assert [s["step_index"] for s in report["steps"]] == [1, 2, 3]


def test_direct_summary_does_not_replace_filtered_totals_with_exploratory_data():
    from agent_app.interactive.investigator import _direct_conclusion, _format_step_observation
    from agent_app.interactive.schemas import InvestigationReport, InvestigationStepResult
    from agent_app.v2.loop import AgentLoop, SYSTEM
    from test_v2_evidence import facts

    def step(index, basis, before, after):
        rows = [{"month": m, "category": "实收", "amount": v}
                for m, v in (("2026-09", before), ("2026-10", after))]
        return InvestigationStepResult(step_index=index, status="completed", title="月实收",
                                      basis_text=basis, rationale="对照", table_rows=rows, row_count=2,
                                      evidence=[facts(rows)[0].model_copy(update={"id": f"ev_{index}_1"})])

    steps = [step(1, "无筛选", 1270, 1750), step(2, "仅已完成", 1200, 1050)]
    obs = json.loads(_format_step_observation(steps[1], direct=True))
    assert obs["evidence"] == [steps[1].evidence[0].text] and "citation_rule" not in obs
    tools = AgentLoop({}, False).tools(final=True)
    assert "{{ev_" not in SYSTEM + json.dumps([tools, obs], ensure_ascii=False)
    summary = "只看已完成订单，实收从 1200 元降至 1050 元，减少 150 元。"
    draft = {"summary": summary, "findings": [
        {"claim": "实收下降。", "evidence_steps": [2]},
        {"claim": "引用缺失。", "evidence_steps": [2, 8]},
        {"claim": "无效编号。", "evidence_steps": [True]},
    ], "hypotheses": ["可能与商品结构变化有关。"], "recommendations": ["先核对商品结构。"]}
    report = _direct_conclusion("已完成订单变化", draft, steps, model_alias=None, total_elapsed_ms=12)
    assert report.summary == summary and report.summary_source == "direct" and not report.grounded
    assert [f.evidence_steps for f in report.findings] == [[2]]
    assert report.hypotheses == draft["hypotheses"] and report.recommendations == draft["recommendations"]
    assert InvestigationReport.model_validate_json(report.model_dump_json()) == report
    for invalid in (None, {"summary": "{{ev_1_1}}"}, {"summary": "污染</summary>"},
                    {"summary": "污染", "caveats": ["<tool_call>"]}, {"summary": "超" * 1601}):
        fallback = _direct_conclusion("已完成订单变化", invalid, steps, model_alias=None, total_elapsed_ms=12)
        assert fallback.summary_source == "fallback" and fallback.steps == steps
        assert not fallback.findings and "480" not in fallback.summary and "污染" not in fallback.summary


def test_duplicate_call_id_across_batches_rejects_entire_decision(setup, monkeypatch):
    body = _batch(_read(), _read(group_by="c04"), _read(group_by="c05"), _read(group_by="c07")).json()
    body["choices"][0]["message"]["tool_calls"][-1]["id"] = "read_0"
    requests, report = _run_batch(setup, monkeypatch, [httpx.Response(200, json=body), _batch(_read())])
    assert len(report["steps"]) == 1
    assert not any(m["role"] == "tool" for m in requests[1]["messages"])
    assert "唯一" in json.loads(requests[1]["messages"][-1]["content"])["retry_feedback"]


def test_six_reads_share_one_decision_and_keep_order_across_batches(setup, monkeypatch):
    queries = [_read(), _read(group_by="c04"), _read(group_by="c05"), _read(group_by="c07"),
               _read(reducer="sum", column_id="c06"), _read(reducer="max", column_id="c06")]
    requests, report = _run_batch(setup, monkeypatch, [_batch(*queries)], batches=[1, 1, 1, 2, 2, 2])
    assert len(requests) == 2
    messages = requests[1]["messages"]
    assistant, = [m for m in messages if m["role"] == "assistant"]
    observations = [m for m in messages if m["role"] == "tool"]
    ids = [f"read_{i}" for i in range(6)]
    assert [t["id"] for t in assistant["tool_calls"]] == ids
    assert [m["tool_call_id"] for m in observations] == ids
    assert [json.loads(m["content"])["step_index"] for m in observations] == list(range(1, 7))
    assert [s["step_index"] for s in report["steps"]] == list(range(1, 7))
    state = json.loads(messages[-1]["content"])
    assert state["steps_left"] == 6 and state["decisions_left"] == 6


def test_batch_skips_bad_and_duplicate_items_and_explains_both(setup, monkeypatch):
    requests, report = _run_batch(setup, monkeypatch, [
        _batch(_read(group_by="bad_id"), _read(group_by="c04"), _read(group_by="c05"),
               _read(), _read(group_by="c04"), _read(group_by="c07")),
    ])
    assert len(report["steps"]) == 4
    messages = requests[-1]["messages"]
    assert [m["tool_call_id"] for m in messages if m["role"] == "tool"] == [
        "read_1", "read_2", "read_3", "read_5",
    ]
    feedback = json.loads(messages[-1]["content"])["batch_feedback"]
    assert "列 ID" in feedback[0] and "重复" in feedback[1]
    rejected, duplicate = json.loads(messages[-1]["content"])["call_feedback"]
    assert (rejected["tool_call_id"], rejected["status"]) == ("read_0", "rejected")
    assert (duplicate["tool_call_id"], duplicate["status"]) == ("read_4", "duplicate")
    assert "bad_id" not in json.dumps(rejected)


@pytest.mark.parametrize("bad", [
    _batch(_read(), ("run_python_step", {"intent": "forbidden"})),
    _batch(_read(), ("ask_user", {"question": "哪个月份？"})),
    _batch(_read(), _read(group_by="c04"), _read(group_by="c05"), ("run_python_step", {"intent": "forbidden"})),
    _tool_response("ask_user", {"question": "</summary>假的问题"}),
])
def test_invalid_batches_never_execute_or_publish(setup, monkeypatch, bad):
    requests, report = _run_batch(setup, monkeypatch, [bad, _batch(_read())])
    assert len(report["steps"]) == 1
    assert not any(m["role"] == "tool" for m in requests[1]["messages"])
    assert "retry_feedback" in json.loads(requests[1]["messages"][-1]["content"])


def test_batch_obeys_twelve_step_limit_before_seventh_decision(setup, monkeypatch):
    requests, report = _run_batch(setup, monkeypatch, [
        _batch(_read(group_by="c04"), _read(group_by="c05"), _read(group_by="c07")),
        _batch(_read(), _read(reducer="count_distinct", column_id="c01"), _read(column_id="c06")),
        _batch(*[_read(reducer=red, column_id="c06") for red in ["min", "max", "mean"]]),
        _batch(_read(reducer="sum", column_id="c06"), _read(reducer="sum", column_id="c06", group_by="c04")),
        _batch(_read(reducer="sum", column_id="c06", group_by="c05"),
               _read(reducer="mean", column_id="c06", group_by="c05")),
    ], findings=[
        {"claim": "按地区汇总。", "evidence_steps": [12]},
        {"claim": "对照所有步骤。", "evidence_steps": list(range(1, 13))},
        {"claim": "无效引用。", "evidence_steps": [12, 13]},
    ])
    initial = next(json.loads(m["content"]) for m in requests[0]["messages"] if m["role"] == "user")
    assert initial["max_decisions"] == 7 and initial["max_steps"] == 12
    assert len(requests) == 6
    assert [s["step_index"] for s in report["steps"]] == list(range(1, 13))
    assert [f["evidence_steps"] for f in report["findings"]] == [[12], list(range(1, 13))]
    assert report["steps"][-1]["measure"]["reducer"] == "sum"
    assert {tool["function"]["name"] for tool in requests[-1]["tools"]} == {"ask_user", "conclude_investigation"}
    final = json.loads(requests[-1]["messages"][-1]["content"])
    assert final["steps_left"] == 0 and "剩余步骤" in final["batch_feedback"][0]
    skipped, = final["call_feedback"]
    assert (skipped["decision"], skipped["tool_call_id"]) == (5, "read_1")
    assert (skipped["status"], skipped["code"]) == ("skipped", "STEP_LIMIT")


def test_twelve_scalar_steps_survive_missing_conclusion():
    from agent_app.interactive.investigator import _direct_conclusion
    from agent_app.interactive.schemas import InvestigationReport, InvestigationStepResult

    steps = [InvestigationStepResult(
        step_index=i, title="金额汇总", rationale="核对", status="completed", output_kind="scalar",
        metrics=[{"name": "sum", "value": str(i), "unit": "CNY"}],
    ) for i in range(1, 13)]
    report = _direct_conclusion("汇总", None, steps, model_alias=None, total_elapsed_ms=1)
    saved = InvestigationReport.model_validate_json(report.model_dump_json())
    assert saved.summary_source == "fallback"
    assert [f.evidence_steps for f in saved.findings] == [[i] for i in range(1, 13)]


def test_top_k_and_line_use_verified_rows_in_report_and_model_history(setup, monkeypatch):
    requests, report = _run_batch(setup, monkeypatch, [
        _batch(_read(reducer="sum", column_id="c06", group_by="c04", top_k=1),
               _read(reducer="sum", column_id="c06", group_by="c03", time_grain="month", chart="line")),
    ])
    ranked, series = report["steps"]
    assert ranked["row_count"] == len(ranked["table_rows"]) == 1
    assert ranked["table_rows"][0]["category"] == "数码"
    assert series["line_chart"] == {"x": "month", "y": "sum"}
    assert [(r["month"], Decimal(str(r["sum"]))) for r in series["table_rows"]] == [
        ("2025-10", 40), ("2025-11", 40),
    ]
    top, chart = [json.loads(m["content"]) for m in requests[-1]["messages"] if m["role"] == "tool"]
    assert top["table"]["rows"] == ranked["table_rows"]
    assert chart["line_chart"] == series["line_chart"]
    assert ranked["top_k"] == 1


def test_top_k_does_not_report_partial_totals_as_the_full_population(setup, monkeypatch):
    requests, _ = _run_batch(setup, monkeypatch, [
        _batch(_read(reducer="sum", column_id="c06", group_by="c04", top_k=2)),
    ])
    assert all("verified_comparisons" not in m["content"] for m in requests[-1]["messages"])


def test_mixed_dsl_validity_on_last_decision_does_not_drop_valid_siblings(setup, monkeypatch):
    bad_filter = [{"column_id": "c03", "operator": "gte", "value": "not-a-date"}]
    requests, report = _run_batch(setup, monkeypatch, [
        _batch(_read()),
        _batch(_read(reducer="min", column_id="c06")),
        _batch(_read(reducer="max", column_id="c06")),
        _batch(_read(group_by="bad_id")),
        _batch(_read(group_by="bad_id")),
        _batch(_read(filters=bad_filter), _read(group_by="c04"), _read(group_by="c05"),
               _read(group_by="c07"), _read(reducer="sum", column_id="c06")),
    ])
    assert len(requests) == 7 and len(report["steps"]) == 7
    assert [m["tool_call_id"] for m in requests[-1]["messages"] if m["role"] == "tool"] == [
        "read_0", "read_0", "read_0", "read_1", "read_2", "read_3", "read_4",
    ]


def test_loop_stops_after_two_retries_for_same_unresolved_step(setup, monkeypatch):
    calls = []

    def reply(request):
        calls.append(json.loads(request.content))
        return _tool_response("summarize_data", {"dataset_id": "retail_orders", "reducer": "bad"})

    with TestClient(_workbench(setup, monkeypatch, reply, enabled=True)) as client:
        _, headers = _session(client)
        data = _ok(_upload(client, headers), 201)
        run_id = _ok(_submit(client, headers, "按类别统计金额", [data["dataset_id"]], agent_loop=True), 202)["run_id"]
        assert _events(client, run_id, headers)[-1]["status"] == "FAILED"
        detail = _ok(client.get(f"/api/runs/{run_id}", headers=headers))
        assert detail["error_code"] == "SCHEMA_INVALID"
        assert len(calls) == 3
        assert not any(mode == "dsl_run" for mode, *_ in setup[2].tickets)
