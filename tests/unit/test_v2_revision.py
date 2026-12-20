"""One author decision per supported conflict, with atomic plain-text changes."""
import pytest

from agent_app.interactive.schemas import InvestigationFinding, InvestigationReport, InvestigationStepResult
from agent_app.v2.revision import revise_once


def draft():
    return InvestigationReport(
        agent_loop=True, goal="哪个地区增长？", headline="结果", summary="只有南区增长。",
        grounded=False, summary_source="direct",
        findings=[InvestigationFinding(claim="唯一增长的是南区。", evidence_steps=[1, 3])],
        caveats=["北区基期不完整。"],
        steps=[InvestigationStepResult(step_index=i, title="检查", rationale="分区",
                                       status="failed" if i == 2 else "completed",
                                       comparison_caveats=["北区基期不完整。"] if i == 3 else [])
               for i in (1, 2, 3)],
    )


ALERT = dict(verdict="conflict", quote="唯一增长的是南区。", steps=[1, 3], reason="东区也增长。")
FIX = dict(decision="revise", reason="两区增长。", steps=[1, 3], edits=[
    dict(target="summary", before="只有南区", after="南区和东区均"),
    dict(target="findings_1", before="唯一增长", after="增量最大"),
])


def test_revise_both_occurrences_once_and_preserve_evidence():
    original = draft()
    calls = []

    def decide(alert, blocks):
        calls.append(alert)
        assert blocks["findings_1"] == alert.quote
        return FIX

    result = revise_once(original, ALERT, decide)
    assert result.status == "revised" and len(calls) == 1
    assert result.report.summary == "南区和东区均增长。"
    assert result.report.findings[0].claim == "增量最大的是南区。"
    assert result.report.findings[0].evidence_steps == [1, 3]
    assert result.report.steps == original.steps and original == draft()


@pytest.mark.parametrize("patch", [
    {"verdict": "pass"}, {"verdict": "unsure"}, {"quote": "原文没有这句话"},
    {"steps": []}, {"steps": [2]}, {"steps": [True]}, {"steps": [1, 4]}, {"verdict": "retry"},
])
def test_no_author_request_without_anchored_conflict(patch):
    original = draft()
    result = revise_once(original, {**ALERT, **patch}, lambda *_: pytest.fail("unexpected call"))
    assert result.report is original and result.status in {"skipped", "invalid_review"}


@pytest.mark.parametrize("bad", [
    dict(target="steps_1", before="检查", after="重算"),
    dict(target="findings_1", before="不存在", after="新的"),
    dict(target="findings_1", before="唯一", after="<tool_call>"),
    dict(target="findings_1", before="唯一", after="字"*501),
    dict(target="caveats_1", before="不完整", after="完整"),
    FIX["edits"][0],
])
def test_invalid_edit_never_partially_changes_report(bad):
    original = draft()
    reply = {**FIX, "edits": [*FIX["edits"], bad] if bad["target"] != "findings_1" else [FIX["edits"][0], bad]}
    result = revise_once(original, ALERT, lambda *_: reply)
    assert result.status == "invalid_decision" and result.report is original and original == draft()


def test_author_can_disagree_and_invalid_replies_are_distinct_from_keep():
    original = draft()
    keep = dict(decision="keep", reason="复核保留原文", steps=[3], edits=[])
    assert revise_once(original, ALERT, lambda *_: keep).status == "kept"
    for invalid in (None, {**keep, "edits": FIX["edits"]}, {**FIX, "steps": [2]},
                    {**FIX, "edits": FIX["edits"][:1]}):
        result = revise_once(original, ALERT, lambda *_: invalid)
        assert result.report is original and result.status == "invalid_decision"
