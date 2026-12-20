"""Last-mile checks for V2 publications. A discarded draft never supplies fallback values."""
from __future__ import annotations

import re
from html import unescape

from agent_app.interactive.schemas import InvestigationFinding, InvestigationReport, InvestigationStepResult


# Match protocol tokens, not ordinary comparisons, prose mentioning XML, or arbitrary HTML.
_PROTOCOL = re.compile(
    r"[|｜]+\s*DSML\s*[|｜]+|"
    r"<\s*/?\s*(?:DSML|parameter|invoke|function_calls?|tool_calls?|summary|headline|findings|"
    r"recommendations|evidence_steps|caveats|hypotheses|next_questions)(?=[\s>=/]|$)",
    re.IGNORECASE,
)
_MEAN = re.compile(r"平均|均值|\b(?:mean|average|avg)\b", re.IGNORECASE)


def contains_protocol(text: str) -> bool:
    return bool(_PROTOCOL.search(unescape(text)))


def _field(name: str, value: object, unit: object) -> str:
    if value is None:
        return f"{name} 缺失"
    suffix = "元" if unit == "CNY" else "" if unit in (None, "count") else str(unit)
    return f"{name} {value} {suffix}".rstrip()


def _preview(step: InvestigationStepResult) -> str:
    """Render only whole facts. Do not infer the semantics of model-chosen aliases."""
    if step.status == "empty":
        return "无匹配记录。"
    if step.evidence:
        parts = [fact.text for fact in step.evidence]
    elif step.metrics:
        parts = [_field(str(m.get("name", "")), m.get("value"), m.get("unit")) for m in step.metrics]
    else:
        parts = ["，".join(_field(key, value, step.table_units.get(key)) for key, value in row.items())
                 for row in step.table_rows]
    complete = []
    for part in parts:
        if not part or contains_protocol(part) or sum(map(len, complete)) + len(part) + 2 * len(complete) > 460:
            break
        complete.append(part)
    if not complete:
        return "请展开步骤查看核验结果。"
    result = "。".join(complete) + "。"
    if len(complete) < len(parts) or (step.table_rows and not step.evidence and step.row_count > len(parts)):
        result += "其余结果见步骤明细。"
    return result


def _unanswered_mean(report: InvestigationReport) -> InvestigationStepResult | None:
    # When the mean was removed during grounding, a status breakdown can otherwise
    # displace the single-row aggregate that actually supports the user's request.
    if not _MEAN.search(report.goal) or any(step.evidence for step in report.steps):
        return None
    if any(_MEAN.search(text) for text in (report.headline, report.summary, *(f.claim for f in report.findings))):
        return None
    for step in report.steps:
        names = [*step.table_columns, *(str(m.get("name", "")) for m in step.metrics)]
        if any(_MEAN.search(name.replace("_", " ")) for name in names):
            return None
    return next((s for s in reversed(report.steps)
                 if s.status == "completed" and s.row_count == 1 and len(s.table_rows) == 1
                 and len(s.table_columns) >= 2 and "count" in s.table_units.values()), None)


def protect_report(report: InvestigationReport, draft: dict | None) -> InvestigationReport:
    """Keep grounded prose by default. Rebuild contaminated output from audited steps only."""
    prose = [report.headline, report.summary, *report.hypotheses, *report.recommendations,
             *report.next_questions, *report.caveats, *(f.claim for f in report.findings)]
    contaminated = any(contains_protocol(item) for item in prose) or contains_protocol(str(draft or {}))
    missing_mean = _unanswered_mean(report)
    if not contaminated and missing_mean is None:
        return report

    steps = [s for s in report.steps if s.status != "failed"]
    selected = [missing_mean] if missing_mean else list(reversed(steps))
    findings = [InvestigationFinding(claim=_preview(s), evidence_steps=[s.step_index]) for s in selected]
    notice = ("本次未得到已核验的均值，仅列出工具返回的汇总数据。" if missing_mean else
              "模型返回的文本格式异常，以下仅展示已核验的结果。")
    caveats = [note for s in steps for note in s.comparison_caveats if not contains_protocol(note)]
    return report.model_copy(update={
        "headline": "均值尚未核验" if missing_mean else "已核验的计算结果",
        "summary": notice + (findings[0].claim if findings else ""),
        "summary_source": "fallback",
        "grounded": True,
        "findings": findings,
        "hypotheses": [], "recommendations": [], "next_questions": [],
        "caveats": list(dict.fromkeys(caveats))[:6],
    })
