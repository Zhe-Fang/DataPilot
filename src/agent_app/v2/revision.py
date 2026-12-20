"""Opt-in, single-pass revision of V2 direct reports. No transport or publication here."""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Literal

from pydantic import Field, ValidationError

from agent_app.interactive.schemas import InvestigationReport
from agent_app.schemas.common import Contract
from agent_app.v2 import MAX_STEPS
from agent_app.v2.delivery import contains_protocol


class Review(Contract):
    verdict: Literal["pass", "conflict", "unsure"]
    quote: str = Field(max_length=1600)
    reason: str = Field(min_length=1, max_length=160)
    steps: list[int] = Field(max_length=MAX_STEPS)


class Edit(Contract):
    target: str = Field(min_length=1, max_length=32)
    before: str = Field(min_length=1, max_length=1600)
    after: str = Field(min_length=1, max_length=1600)


class Decision(Contract):
    decision: Literal["keep", "revise"]
    reason: str = Field(min_length=1, max_length=160)
    steps: list[int] = Field(min_length=1, max_length=MAX_STEPS)
    edits: list[Edit] = Field(max_length=16)


@dataclass(frozen=True)
class RevisionResult:
    report: InvestigationReport
    status: Literal["skipped", "invalid_review", "invalid_decision", "kept", "revised"]


def report_blocks(report: InvestigationReport) -> dict[str, str]:
    """Stable names within one report. Backend comparison warnings are read-only."""
    blocks = {"summary": report.summary}
    for i, finding in enumerate(report.findings, 1):
        blocks[f"findings_{i}"] = finding.claim
    for name in ("hypotheses", "recommendations", "caveats", "next_questions"):
        for i, value in enumerate(getattr(report, name), 1):
            blocks[f"{name}_{i}"] = value
    return blocks


def revise_once(
    report: InvestigationReport,
    review: object,
    decide: Callable[[Review, dict[str, str]], object],
) -> RevisionResult:
    """Call the supplied author at most once. Transport and budget failures belong to the caller."""
    if not report.agent_loop or report.summary_source != "direct" or report.grounded:
        return RevisionResult(report, "skipped")
    try:
        alert = Review.model_validate(review)
    except ValidationError:
        return RevisionResult(report, "invalid_review")
    if alert.verdict != "conflict":
        return RevisionResult(report, "skipped")
    blocks = report_blocks(report)
    ids = {s.step_index for s in report.steps if s.status != "failed"}
    if (not alert.quote.strip() or not alert.reason.strip() or not alert.steps or not set(alert.steps) <= ids
            or not any(alert.quote in text for text in blocks.values()) or contains_protocol(alert.reason)):
        return RevisionResult(report, "invalid_review")

    raw = decide(alert, blocks.copy())
    invalid = RevisionResult(report, "invalid_decision")
    try:
        decision = Decision.model_validate(raw)
    except ValidationError:
        return invalid
    if not set(decision.steps) <= ids or not decision.reason.strip():
        return invalid
    if decision.decision == "keep":
        return invalid if decision.edits else RevisionResult(report, "kept")

    protected = {note for s in report.steps for note in s.comparison_caveats}
    updates: dict[str, str] = {}
    touched_quote = False
    for edit in decision.edits:
        text = blocks.get(edit.target)
        if (text is None or text in protected or edit.target in updates or not edit.before.strip()
                or not edit.after.strip() or edit.before == edit.after or text.find(edit.before) < 0
                or text.find(edit.before) != text.rfind(edit.before)):
            return invalid
        changed = text.replace(edit.before, edit.after, 1)
        if contains_protocol(changed) or "{{" in changed or "}}" in changed:
            return invalid
        touched_quote |= changed.count(alert.quote) < text.count(alert.quote)
        updates[edit.target] = changed
    if not touched_quote:
        return invalid

    # Construct a candidate only after checking every edit. Preserve excluded runtime metadata.
    candidate = report.model_copy(deep=True)
    for key, value in updates.items():
        if key == "summary":
            candidate.summary = value
            continue
        field, index = key.rsplit("_", 1)
        pos = int(index) - 1
        if field == "findings":
            candidate.findings[pos].claim = value
        else:
            getattr(candidate, field)[pos] = value
    try:
        InvestigationReport.model_validate(candidate.model_dump())
    except ValidationError:
        return invalid
    return RevisionResult(candidate, "revised")
