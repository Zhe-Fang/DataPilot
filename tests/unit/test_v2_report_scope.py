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
