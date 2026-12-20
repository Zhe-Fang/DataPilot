"""Evidence must depend on audited rows, not on a coincidentally matching number."""
import json
import runpy

import httpx
import pytest

from agent_app.interactive import investigator as inv
from agent_app.interactive.schemas import InvestigationReport, InvestigationStepResult
from agent_app.llm.client import OpenAICompatibleClient
from agent_app.llm.config import LlmSettings
from agent_app.llm.planner import parse_plan_proposal
from agent_app.storage.db import RunStore
from agent_app.storage.intake import ingest_csv
from agent_app.v2.evidence import build_facts, render
from test_llm_tool_calling import _tool_response
from test_m4_step2_api import IMAGE, REPO, LocalExecutor


def monthly(grouped=True):
    keys = ["month", "c02"] if grouped else ["month"]
    fields = [{"field": "month", "source_field": "month", "type": "string", "nullable": False}]
    if grouped:
        fields.append({"field": "category", "source_field": "c02", "type": "string", "nullable": False})
    fields.append({"field": "amount", "source_field": "total", "type": "decimal", "unit": "CNY", "nullable": True})
    return {
        "route": "dsl",
        "steps": [
            {"id": "m", "op": "date_trunc", "inputs": ["sales"], "columns": ["c01"],
             "options": {"date_trunc": {"column_id": "c01", "unit": "month", "output": "month"}}},
            {"id": "a", "op": "aggregate", "inputs": ["m"], "columns": [*keys, "c03"],
             "options": {"group_by": keys, "aggregations": [{"output": "total", "reducer": "sum", "column": "c03"}]}},
        ],
        "result": {"kind": "table", "source": "a", "fields": fields,
                   "key_columns": [f["field"] for f in fields[:-1]]},
    }


def facts(rows, *, truncated=False, total=None, caveats=None):
    plan, _ = parse_plan_proposal(monthly(), allow_table_overview=True)
    return build_facts(2, plan, plan.steps, {
        "rows": rows, "total_rows": len(rows) if total is None else total,
        "truncated": truncated, "key_columns": ["month", "category"],
    }, {"c02": "category", "c03": "profit_cny"}, caveats=caveats)


def test_complete_table_and_zero_base():
    rows = [{"month": month, "category": str(i), "amount": val}
            for i in range(11) for month, val in [("2026-03", -i), ("2026-02", 0)]]
    top = facts(rows)[0]
    assert top.source_rows == [22, 21] and top.group == "10"
    assert top.difference == "-10" and "18.18%" in top.text and top.text.count("%") == 1
    assert not facts(rows, truncated=True)
    assert not facts(rows[:20], total=22)
    assert {f.group for f in facts(rows[:-1])} == {"9", "8", "7"}
    assert not facts(rows + rows[:1])
    rows[0]["amount"] = None
    partial = facts(rows)
    assert partial and all("占总" not in f.text for f in partial)


@pytest.mark.parametrize("gap", ["absent", "null", "zero"])
def test_partial_month_comparison(gap):
    rows = [{"month": "2026-02", "category": "服装", "amount": 30}]
    if gap != "absent":
        rows.append({"month": "2026-03", "category": "服装", "amount": None if gap == "null" else 0})
    rows += [{"month": m, "category": g, "amount": value}
             for g, old, new in [("数码", 70, 15), ("食品", 90, 49)]
             for m, value in [("2026-02", old), ("2026-03", new)]]
    caveats = []
    result = facts(rows, caveats=caveats)
    diffs = {f.group: f.difference for f in result}
    if gap == "zero":
        assert diffs["服装"] == "-30" and "43.65%" in result[0].text and not caveats
        return
    assert diffs == {"数码": "-55", "食品": "-41"}
    assert all("占总" not in f.text and "贡献最大" not in f.text for f in result)
    assert "78.57%" in result[0].text
    assert len(caveats) == 1 and "服装" in caveats[0] and "2026-03" in caveats[0]
    step = InvestigationStepResult(step_index=2, title="按品类", rationale="核对变化", status="completed",
                                   evidence=result, comparison_caveats=caveats)
    assert json.loads(inv._format_step_observation(step))["comparison_caveats"] == caveats
    for draft in [None, {"summary": "分品类看，{{ev_2_1}}。"}]:
        report = inv._ground_conclusion("品类变化", draft, [step], model_alias=None, total_elapsed_ms=0)
        assert report.caveats == caveats and "减少 55 元" in report.summary
    assert not facts(rows + [{"month": "2026-04", "category": "食品", "amount": 0}])


def test_ties_and_offsets():
    rows = [{"month": m, "category": g, "amount": v}
            for g in ["甲", "乙"] for m, v in [("2026-01", 10), ("2026-02", 5)]]
    tied = facts(rows)
    assert len(tied) == 2 and all("贡献最大" not in f.text and "50%" in f.text for f in tied)
    rows[-1]["amount"] = 15
    assert all("占总" not in f.text for f in facts(rows))


def test_preview_and_negative_total():
    step = InvestigationStepResult(step_index=1, title="利润", rationale="核对合计", status="completed",
        output_kind="table", table_columns=["category", "profit_sum"], row_count=21,
        table_units={"profit_sum": "CNY"}, table_rows=[{"category": f"品类{i}", "profit_sum": 1} for i in range(20)])
    assert not inv._compute_verified_comparisons([step]).notes
    step.row_count = 3
    step.table_rows = [{"category": f"品类{i}", "profit_sum": v} for i, v in enumerate([10, 20, -5])]
    note, = inv._compute_verified_comparisons([step]).notes
    assert "合计 25 元" in note and "%" not in note


@pytest.mark.parametrize("tools", [False, True])
def test_investigation_references(tmp_path, monkeypatch, tools):
    monkeypatch.syspath_prepend(str(REPO / "src" / "agent_app"))
    entry = runpy.run_path(str(REPO / "docker" / "sandbox" / "entrypoint.py"))["main"]
    monkeypatch.setitem(entry.__globals__, "prepare_matplotlib", lambda: None)
    store = RunStore(tmp_path / "db.sqlite")
    store.init_db()
    store.create_or_get_session("sess_ev", title="Evidence")
    path = tmp_path / "sales.csv"
    path.write_text("order_date,category,profit_cny\n2026-02-01,数码,70.00\n2026-02-10,食品,90.00\n"
                    "2026-03-11,数码,15.00\n2026-03-21,食品,49.00\n", encoding="utf8")
    record = ingest_csv(path, store, tmp_path / "inputs", session_id="sess_ev", dataset_id="sales")
    calls = []

    def answer(messages):
        calls.append(messages)
        if len(calls) <= 2:
            return {"action": "query", "title": "月利润", "rationale": "核对变动", "plan": monthly(len(calls) == 2)}
        prompt = json.dumps(messages, ensure_ascii=False)
        assert "{{ev_1_1}}" in prompt and "{{ev_2_1}}" in prompt, prompt[-900:]
        return {"action": "conclude", "headline": "利润下降", "summary": "整体来看，{{ev_1_1}}。分品类看，{{ev_2_1}}。",
                "findings": [{"claim": "主要变化来自这里，{{ev_2_1}}。", "evidence_steps": [1]},
                             {"claim": "食品减少55元。", "evidence_steps": [2]},
                             {"claim": "{{ev_9_1}}", "evidence_steps": [1]}],
                "recommendations": ["检查退货记录。"]}

    def handler(request):
        proposal = answer(json.loads(request.content)["messages"])
        name = "run_dsl_step" if proposal.pop("action") == "query" else "conclude_investigation"
        return _tool_response(name, proposal, call_id=f"call_{len(calls)}")

    settings = LlmSettings(enabled=True, api_key="test-only", model="deepseek-flash")
    client = OpenAICompatibleClient(settings, transport=httpx.MockTransport(handler))
    try:
        outcome = inv.run_investigation(
            executor=LocalExecutor(store, tmp_path, entry), store=store, image_id=IMAGE,
            session_id="sess_ev", run_id="run_evidence", question="为什么三月利润下降？按品类拆解",
            dataset_records=[record], published_root=tmp_path / "published", inputs_root=tmp_path / "inputs",
            llm_client=client if tools else None, llm_settings=settings if tools else None,
            step_proposer=None if tools else lambda messages, idx: answer(messages),
        )
    finally:
        client.close()
    assert outcome.failure is None and len(calls) == 3
    report = InvestigationReport.model_validate_json(outcome.published_path.read_bytes())
    assert report == outcome.report
    assert "整体来看" in report.summary and "减少 96 元" in report.summary and "60%" in report.summary
    assert "数码" in report.summary and "57.29%" in report.summary
    finding, = report.findings
    assert finding.evidence_steps == [2] and "减少 55 元" in finding.claim
    assert "贡献最大" in finding.claim
    assert report.steps[1].evidence[1].difference == "-41.00"
    assert "{{" not in report.model_dump_json()

    # Old drafts cannot smuggle numbers or unresolvable references into a new report.
    draft = {"summary": "食品减少55元，{{ev_2_1}}。", "findings": [{"claim": "{{ev_9_1}}"}]}
    fallback = inv._ground_conclusion(report.goal, draft, report.steps, model_alias=None, total_elapsed_ms=0)
    assert "食品减少55元" not in fallback.summary and "57.29%" in fallback.summary
    assert "{{" not in fallback.model_dump_json()
    index = {f.id: (1, f) for f in report.steps[1].evidence}
    assert render("{{ev_2_1}}", index, 500)[1] == [1]  # remapped after an earlier failed step
    assert render("{{ev_2_1}}", index, 5) is None
    assert render("食品方面，{{ev_2_1}}", index, 500) is None
    assert render("捏造{{ev_9_1}}", index, 500) is None
    assert render("食品减少55元，{{ev_2_1}}", index, 500) is None
    if not tools:
        # A failed audit must not leak a step into the pool of approved facts.
        from dataclasses import replace
        run = inv.run_dsl_plan

        def corrupt(*args, **kwargs):
            return replace(run(*args, **kwargs), plan_sha256="0" * 64)

        monkeypatch.setattr(inv, "run_dsl_plan", corrupt)
        failed = inv.run_investigation(
            executor=LocalExecutor(store, tmp_path, entry), store=store, image_id=IMAGE,
            session_id="sess_ev", run_id="run_bad_evidence", question="分析利润变化",
            dataset_records=[record], published_root=tmp_path / "published", inputs_root=tmp_path / "inputs",
            max_steps=1, step_proposer=lambda *args: {"action": "query", "title": "月利润",
                                                      "rationale": "核对变动", "plan": monthly()},
        )
        assert failed.report is None and failed.failure is not None
        row = store.get_run("inv_" + "run_bad_evidence"[-12:] + "_1")
        assert row["status"] == "FAILED" and row["error_code"] == "INVARIANT_VIOLATION"


def test_mixed_sentences_retain_only_cited_interpretation():
    rows = [{"month": m, "category": g, "amount": v}
            for g, old, new in [("家居", 80, 10), ("运动", 20, 40)]
            for m, v in [("2026-02", old), ("2026-03", new)]]
    a, b = facts(rows)
    step = InvestigationStepResult(step_index=1, title="按品类", rationale="核对", status="completed",
                                   evidence=[a, b])
    draft = {
        "headline": "退款导致下降",
        "summary": "1. 2026年3月重点看家居，{{ev_2_1}}。虚构999元，{{ev_2_2}}；错引{{ev_8_1}}。"
                   "（2）运动方面，{{ev_2_2}}。",
        "findings": [{"claim": "错引{{ev_8_1}}。有风险的解读，{{ev_2_1}}。", "evidence_steps": [7]}],
        "hypotheses": ["折扣可能变化，需核对折扣记录。", "退款999元", "{{ev_8_1}}"],
    }
    report = inv._ground_conclusion("利润", draft, [step], model_alias=None, total_elapsed_ms=0)
    assert report.summary_source == "partial" and not report.grounded
    assert "重点看家居" in report.summary and "运动方面" in report.summary and "抵消了部分下降" in report.summary
    assert report.hypotheses == draft["hypotheses"][:1]
    assert "退款导致" not in report.headline and "999" not in report.model_dump_json()
    assert "{{" not in report.model_dump_json() and "错引" not in report.summary
    finding, = report.findings
    assert finding.evidence_steps == [1] and finding.claim == a.text + "。"
    for summary, expected in [("分组观察，{{ev_2_1}}。", "model"), ("凭空编造", "fallback")]:
        outcome = inv._ground_conclusion("利润", {"summary": summary}, [step], model_alias=None, total_elapsed_ms=0)
        assert outcome.summary_source == expected
        assert a.text in outcome.summary and b.text in outcome.summary
    legacy = report.model_dump(exclude={"hypotheses", "summary_source"})
    assert InvestigationReport.model_validate(legacy).hypotheses == []


def test_evidence_context_is_local_to_the_reference():
    rows = [{"month": m, "category": g, "amount": v}
            for g, old, new in [("数码", 70, 15), ("食品", 90, 49)]
            for m, v in [("2026-02", old), ("2026-03", new)]]
    index = {f.id: (1, f) for f in facts(rows)}
    for text in ["2月到3月，{{ev_2_1}}", "2026-03，{{ev_2_2}}", "1、{{ev_2_1}}"]:
        assert render(text, index, 500)
    for text in ["2025年3月，{{ev_2_1}}", "12月，{{ev_2_1}}", "1.25元，{{ev_2_1}}",
                 "食品，{{ev_2_1}}，数码，{{ev_2_2}}", "销售额变化，{{ev_2_1}}",
                 "退款是直接原因，{{ev_2_1}}", "食品贡献最大，{{ev_2_2}}", "数码完全抵消了下滑，{{ev_2_1}}"]:
        assert render(text, index, 500) is None
    partial = {f.id: (1, f) for f in facts(rows + [{"month": "2026-02", "category": "服装", "amount": 10}])}
    assert render("数码贡献最大，{{ev_2_1}}", partial, 500) is None
    assert render("服装贡献最大，{{ev_2_1}}", partial, 500) is None
