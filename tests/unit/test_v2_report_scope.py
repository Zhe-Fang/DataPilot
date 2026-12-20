"""V2 report grounding on full dates, short correct answers and separate historical context."""
import json

import pytest
from fastapi.testclient import TestClient

from agent_app.interactive.investigator import _direct_conclusion, _ground_conclusion
from agent_app.schemas import ProfileOut
from agent_app.schemas.plan import Filter
from test_m4_step2_api import UPDATED_RETAIL
from test_v2_agent_api import _events, _ok, _session, _submit, _tool_response, _upload, _workbench, setup
from test_v2_count_scope import _measure, _step


@pytest.mark.parametrize("followups, expected", [
    ([], []),
    (["是否缺货导致下滑？"], []),
    (["按地区拆分金额", "是否缺货导致下滑？"], ["按地区拆分金额"]),
])
def test_direct_answer_never_invents_followups_or_loses_required_limits(followups, expected):
    profile = ProfileOut.model_validate({
        "profile_id": "prof_1", "dataset_id": "fees", "row_count": 2, "issue_codes": [],
        "columns": [
            dict(id=key, label=label, kind=kind, dataset_id="fees", nullable=False, null_count=0, parse_errors=0)
            for key, label, kind in [("c01", "地区", "text"), ("c02", "金额", "decimal")]
        ],
    })
    step = _step(1)
    step.comparison_caveats = ["缺少对照组，无法比较。"]
    report = _direct_conclusion(
        "费用是多少，能和上期比较吗？", {"summary": "已知金额 10 元，无法比较。", "findings": [],
                                     "next_questions": followups},
        [step], profiles={"fees": profile}, model_alias=None, total_elapsed_ms=1,
    )
    assert report.next_questions == expected
    assert report.caveats == step.comparison_caveats
    assert report.summary_source == "direct" and not report.recommendations and not report.hypotheses


def test_local_clock_labels_require_executed_bounds_and_requested_offset():
    step = _step(1, measure=_measure(filters=[
        Filter(column_id="c01", operator="gte", value="2024-12-31T00:00:00+08:00"),
        Filter(column_id="c01", operator="lt", value="2025-01-01T00:00:00+08:00"),
    ]))
    step.basis_text = "received_at ≥ 2024-12-31T00:00:00+08:00，received_at < 2025-01-01T00:00:00+08:00"
    question = "按北京时间（UTC+08:00），2024 年 12 月 31 日收到的金额是多少？"
    text = "按北京时间（UTC+08:00）筛选 2024-12-31 00:00 至 2025-01-01 00:00 之前的记录，合计 10 元。"

    def report(summary, prompt=question):
        return _direct_conclusion(prompt, {"summary": summary}, [step], model_alias=None, total_elapsed_ms=0)

    assert report(text).summary == text
    assert report(text, "统计收款").summary_source == "fallback"
    for original, wrong in [("+08", "+07"), ("01-01", "01-02"), ("00:00", "00:01"), ("10 元", "8 元")]:
        assert report(text.replace(original, wrong)).summary_source == "fallback"


def test_numeric_filter_values_are_bound_to_the_executed_predicate_only():
    profile = ProfileOut.model_validate({
        "profile_id": "prof_1", "dataset_id": "fees", "row_count": 6, "issue_codes": [],
        "columns": [dict(id="c02", label="is_refunded", kind="integer", dataset_id="fees",
                         nullable=False, null_count=0, parse_errors=0)],
    })
    step = _step(1, measure=_measure(filters=[Filter(column_id="c02", operator="eq", value=0)]))
    step.row_count = 4
    step.basis_text = "筛选：is_refunded = 0；分组：全表汇总"

    def report(text):
        return _direct_conclusion(
            "计算青禾值", {"summary": text}, [step], model_alias=None, total_elapsed_ms=0,
            profiles={"fees": profile},
        )

    summary = "青禾值（is_refunded = 0 的记录）合计 10 元，共 4 条记录。"
    assert report(summary).summary == summary
    for wrong in ("is_refunded = 1", "other_is_refunded = 0", "is_refunded > 0", "is_refunded = 0.5"):
        assert report(summary.replace("is_refunded = 0", wrong)).summary_source == "fallback"
    assert report(summary.replace("10 元", "0 元")).summary_source == "fallback"


@pytest.mark.parametrize("recomputed, cite_baseline", [(False, False), (True, False), (True, True)])
def test_previous_amount_needs_current_evidence_even_with_an_extra_count(recomputed, cite_baseline):
    previous = _step(2, measure=_measure(filters=[
        Filter(column_id="c02", operator="eq", value="东"),
        Filter(column_id="c04", operator="eq", value=0),
    ]))
    previous.basis_text = 'region = "东", is_refunded = 0'
    current = _step(1, measure=_measure())
    current.basis_text = 'region = "东"'
    current.metrics[0]["value"] = 27
    current.row_count = 20
    count = _step(3, measure=_measure(reducer="count", output="count", column_id=None),
                  name="count", unit="count")
    count.metrics[0]["value"] = 20  # Same digits as the old amount, different unit.
    steps = [current, count]
    if recomputed:
        steps.append(previous.model_copy(update={"step_index": 4}))
    answer = "东区合计 27 元，共 20 条记录。"
    change = "此前排除退款为 20 元，相差 7 元。"
    draft = {"summary": answer + change, "findings": [
        {"claim": answer, "evidence_steps": [1, 3]},
        {"claim": change, "evidence_steps": [1, 4] if cite_baseline else [1, 3]},
    ]}
    report = _direct_conclusion("这次包含退款", draft, steps, prior_scalar=previous,
                                model_alias=None, total_elapsed_ms=1)
    assert report.summary == (answer + change if recomputed else answer)
    assert [f.claim for f in report.findings] == ([answer, change] if cite_baseline else [answer])
    assert report.findings[0].evidence_steps == [1, 3]
    if not recomputed:
        assert len(report.caveats) == 1 and "上轮参考" in report.caveats[0]
        single = _direct_conclusion("这次包含退款", {"summary": answer + change}, [current],
                                    prior_scalar=previous, model_alias=None, total_elapsed_ms=1)
        assert single.summary == answer
    elif not cite_baseline:
        assert "未引用" in report.caveats[0] and "未复算" not in report.caveats[0]
    else:
        assert not report.caveats


def _report(text, end="2024-03-01", upper="lt"):
    measure = _measure(filters=[
        Filter(column_id="c02", operator="gte", value="2024-02-01"),
        Filter(column_id="c02", operator=upper, value=end),
    ])
    step = _step(1, measure=measure)
    step.basis_text = f"date ≥ 2024-02-01, date < {end}"
    return _ground_conclusion(
        "二月费用", {"summary": text, "hypotheses": ["可能和淡季有关，需核查。"]},
        [step], model_alias=None, total_elapsed_ms=1, agent_loop=True,
    )


def test_half_open_leap_month_and_hypothesis():
    text = "从2024-02-01至2024-02-29共收 10 元。"
    report = _report(text)
    assert report.summary == text and not report.caveats
    assert report.hypotheses == ["可能和淡季有关，需核查。"]


@pytest.mark.parametrize("invalid", ["2024-02-28", "2024-02-30", "2024-03-29", "2024-02-10"])
def test_unknown_or_recombined_date_does_not_pass_from_matching_digits(invalid):
    report = _report(f"共收 10 元。截止日期为 {invalid}。")
    assert report.summary == "共收 10 元。"
    assert report.caveats and invalid not in report.model_dump_json()


def test_inclusive_end_cannot_be_shifted():
    report = _report("截止日期为 2024-02-29。", upper="lte")
    assert "2024-02-29" not in report.summary and report.caveats


def test_unverified_amount_does_not_leak_to_publication():
    report = _report("合计收费 999 元。")
    assert "999" not in report.model_dump_json() and "10 元" in report.summary
    assert report.caveats


@pytest.mark.parametrize("replace_dataset", [False, True])
def test_history_is_explicitly_separate_and_scoped_to_same_version(setup, monkeypatch, replace_dataset):
    requests = []

    def reply(request):
        requests.append(json.loads(request.content))
        n = len(requests)
        if n in (1, 3):
            return _tool_response("summarize_data", {
                "dataset_id": "retail_orders", "column_id": "c06", "reducer": "sum",
                "filters": [{"column_id": "c05", "operator": "eq", "value": "东" if n == 1 else "西"},
                            {"column_id": "c07", "operator": "eq", "value": 0}],
            }, call_id=f"query_{n}")
        answer = "东区合计 30 元。" if n == 2 else "西区合计 40 元。比东区的 30 元多 10 元。"
        return _tool_response("conclude_investigation", {
            "headline": "费用", "summary": answer, "findings": [], "recommendations": [],
        }, call_id=f"done_{n}")

    with TestClient(_workbench(setup, monkeypatch, reply, enabled=True)) as client:
        _, headers = _session(client)
        data = _ok(_upload(client, headers), 201)
        for i, question in enumerate(["东区未退款总额", "西区未退款总额"]):
            if i and replace_dataset:
                data = _ok(_upload(client, headers, UPDATED_RETAIL), 201)
            run_id = _ok(_submit(client, headers, question, [data["dataset_id"]], agent_loop=True), 202)["run_id"]
            assert _events(client, run_id, headers)[-1]["status"] == "SUCCEEDED"
            report = _ok(client.get(f"/api/runs/{run_id}", headers=headers))["investigation"]
            if not i:
                assert report["summary"] == "东区合计 30 元。"
        assert report["summary"] == "西区合计 40 元。"
        assert ("上轮参考" in report["caveats"][0]) == (not replace_dataset)
        assert ("30 元" in report["caveats"][0]) == (not replace_dataset)
        if replace_dataset:
            assert "东区合计" not in json.dumps(requests[2], ensure_ascii=False)


@pytest.mark.parametrize("replace_dataset", [False, True])
def test_loop_clarification_is_only_reused_for_the_same_inputs(setup, monkeypatch, replace_dataset):
    requests = []
    prompt = "按订单还是按收费明细计算平均金额？"

    def reply(request):
        requests.append(json.loads(request.content))
        return _tool_response("ask_user", {"question": prompt})

    with TestClient(_workbench(setup, monkeypatch, reply, enabled=True)) as client:
        _, headers = _session(client)
        data = _ok(_upload(client, headers), 201)
        for i, question in enumerate(["东区平均金额是多少？", "按订单计算平均金额"]):
            if i and replace_dataset:
                data = _ok(_upload(client, headers, UPDATED_RETAIL), 201)
            run = _ok(_submit(client, headers, question, [data["dataset_id"]], agent_loop=True), 202)
            assert prompt in _events(client, run["run_id"], headers)[-1]["payload"]["guidance"]

    assert len(requests) == 2
    second = json.dumps(requests[1]["messages"], ensure_ascii=False)
    assert ("东区平均金额是多少？" in second) == (not replace_dataset)
    assert (prompt in second) == (not replace_dataset)
