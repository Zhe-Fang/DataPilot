"""V2 report publication after numerical grounding."""
import pytest

from agent_app.interactive.investigator import _ground_conclusion
from agent_app.interactive.schemas import InvestigationReport, InvestigationStepResult
from agent_app.v2.delivery import contains_protocol, protect_report


def _table(index, rows, units):
    return InvestigationStepResult(
        step_index=index, title="汇总", rationale="核对", status="completed", output_kind="table",
        table_columns=list(rows[0]), table_rows=rows, table_units=units, row_count=len(rows),
    )


def _report(goal, draft, steps):
    return _ground_conclusion(goal, draft, steps, model_alias=None, total_elapsed_ms=1)


@pytest.mark.parametrize("fragment", [
    '</summary>\n<｜｜DSML｜｜ parameter name="findings" string="false">',
    "<|DSML|invoke", "<parameter name='answer'>", "&lt;/tool_calls&gt;", "</findings>",
])
def test_protocol_recognition(fragment):
    assert contains_protocol("文本" + fragment)


@pytest.mark.parametrize("text", ["参数 parameter", "A < B 且 B > C", "XML 与 DSML 格式", "1 < summary_count"])
def test_ordinary_text_is_not_a_protocol_marker(text):
    assert not contains_protocol(text)


def test_tainted_draft_rebuilt_from_verified_rows_without_reusing_generated_prose():
    step = _table(1, [{"type": "网络", "fee": "190.00"}, {"type": "门窗", "fee": "0.00"}], {"fee": "CNY"})
    step.comparison_caveats = ["金额仅包括已完成记录。"]
    draft = {
        "headline": "错误标题",
        "summary": '网络 190 元。</summary><｜｜DSML｜｜ parameter name="findings">伪造数据',
        "findings": [{"claim": "错误解释", "evidence_steps": [1]}],
        "recommendations": ["<parameter name='action'>"], "next_questions": ["<tool_call>"],
        "hypotheses": ["污染"], "caveats": ["污染"],
    }
    before = _report("汇总收费", draft, [step])
    after = protect_report(before, draft)
    assert "错误标题" in before.headline
    assert after.summary_source == "fallback" and after.steps == before.steps
    assert "190.00 元" in after.summary and "0.00 元" in after.summary
    assert after.findings[0].evidence_steps == [1]
    assert after.caveats == step.comparison_caveats
    assert not after.hypotheses and not after.recommendations and not after.next_questions
    assert not contains_protocol(after.model_dump_json())
    assert not any(s in after.model_dump_json() for s in ("错误", "伪造数据", "污染"))
    assert InvestigationReport.model_validate_json(after.model_dump_json()) == after


def test_mean_removed_by_grounding_keeps_complete_aggregates_not_unrelated_breakdown():
    status = _table(1, [{"state": "完成", "count": 13}, {"state": "取消", "count": 2}], {"count": "count"})
    totals = _table(2, [{"ids": 7, "rows": 8, "total": "300.00"}],
                    {"ids": "count", "rows": "count", "total": "CNY"})
    draft = {"headline": "平均收费 42.86 元", "summary": "平均每张收费 42.86 元。"}
    before = _report("每张工单平均收费多少？", draft, [status, totals])
    after = protect_report(before, draft)
    assert "未得到已核验的均值" in after.summary
    assert all(token in after.summary for token in ("ids 7", "rows 8", "total 300.00 元"))
    assert "42.86" not in after.model_dump_json() and "13" not in after.summary
    assert after.findings[0].evidence_steps == [2] and after.steps == [status, totals]


def test_valid_mean_and_non_average_request_pass_through():
    totals = _table(1, [{"n": 2, "total": "25.00"}], {"n": "count", "total": "CNY"})
    mean = InvestigationStepResult(
        step_index=2, title="均值", rationale="计算均值", status="completed", output_kind="scalar",
        metrics=[{"name": "mean", "value": "12.50", "unit": "CNY"}],
    )
    for question, steps in [("平均价格？", [totals, mean]), ("查总额", [totals])]:
        report = _report(question, None, steps)
        assert protect_report(report, None) is report
