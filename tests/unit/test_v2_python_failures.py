"""V2 codegen failure handling with real budget reservations and no external calls or Python execution."""
import pytest

from agent_app.budget import (
    BudgetConfig, BudgetGuard, DeliveryUncertainError, ModelCallMetadata, TransportRetryableError,
)
from agent_app.dsl.validator import validate_python_intent
from agent_app.interactive import investigator
from agent_app.llm.client import LlmClientError
from agent_app.sandbox.python_runner import PythonRunnerError
from agent_app.schemas import Candidate
from test_m3_route_b import APPROVALS, IMAGE, intent, scalar_candidate, scenario


class Script:
    def __init__(self, *responses):
        self.responses = iter(responses)
        self.requests = []

    def model_metadata(self, stage):
        return ModelCallMetadata("local_priced", "standard", "test", "test", max_output_tokens=300,
                                 usage_source="estimated")

    def generate_code(self, request):
        self.requests.append(request)
        reply = next(self.responses)
        if isinstance(reply, Exception):
            raise reply
        if reply is None:
            # The provider checks the candidate before returning the response.
            return Candidate.model_validate({})
        return reply

    heal_code = generate_code

    def consume_last_usage_detail(self):
        return 150, 30, "provider", 10


def run_step(scenario, provider, **limits):
    profiles = {"facts": scenario.profile}
    validated = validate_python_intent(intent(), ctx=scenario.context(), profiles=profiles,
                                       authorized_python_approvals=APPROVALS)
    scenario.store.create_run("parent", session_id="session")
    guard = BudgetGuard(scenario.store, run_id="parent", config=BudgetConfig(**limits))
    result, triggered, calls, runs = investigator._execute_python_investigation_step(
        executor=scenario.executor, store=scenario.store, image_id=IMAGE, session_id="session",
        step_run_id="child", step_index=1, step_title="custom", step_rationale="test",
        validated_intent=validated, profiles=profiles, dataset_records=[scenario.record],
        inputs_root=scenario.root / "inputs", step_published_root=scenario.root / "published",
        codegen_provider=provider, authorized_python_approvals=APPROVALS, col_labels={}, guard=guard,
        deadline_monotonic=None, remaining_ms=lambda: 60000,
    )
    usage = scenario.store.get_run_model_usage("parent")
    assert result.status == "failed" and result.route == "python"
    assert calls == len(provider.requests) == usage["call_count"]
    assert not triggered and runs == 0
    return result.error_code, usage["rows"]


def test_codegen_denied_before_dispatch_includes_prompt_in_reservation(scenario):
    provider = Script()
    provider.serialized_request_for_budget = lambda request: "x" * 6000
    error, rows = run_step(scenario, provider)
    assert error == "BUDGET_EXHAUSTED" and rows == []


@pytest.mark.parametrize(("failure", "status", "billed"), [
    (DeliveryUncertainError("lost reply"), "uncertain", True),
    (TimeoutError("timeout"), "uncertain", True),
    (TransportRetryableError("not sent"), "failed", False),
    (LlmClientError("provider unavailable"), "failed", True),
])
def test_provider_failure_never_triggers_code_healing(scenario, failure, status, billed):
    error, rows = run_step(scenario, Script(failure))
    assert error == "PROVIDER_ERROR"
    row, = rows
    assert row["status"] == status and bool(row["billed"]) is billed
    assert (row["input_tokens"] > 0) is billed


def test_malformed_provider_completion_keeps_usage_and_can_be_repaired(scenario, monkeypatch):
    def denied(*args, **kwargs):
        raise PythonRunnerError("POLICY_DENIED", "blocked")

    monkeypatch.setattr(investigator, "run_python_candidate", denied)
    provider = Script(None, scalar_candidate())
    error, rows = run_step(scenario, provider)
    assert error == "POLICY_DENIED"
    assert [r["stage"] for r in rows] == ["CODEGEN", "SELF_HEAL"]
    assert rows[0]["input_tokens"] == 150 and rows[0]["output_tokens"] == 30
    repair = provider.requests[1]
    assert repair.failure.code == "SCHEMA_INVALID" and repair.previous_candidate is None


def test_budget_denial_before_repair_does_not_count_as_dispatch(scenario):
    error, rows = run_step(scenario, Script(Candidate(python="def bad(")), max_run_calls_python=1)
    assert error == "BUDGET_EXHAUSTED" and len(rows) == 1


def test_post_response_usage_limit_stops_before_execution(scenario, monkeypatch):
    provider = Script(scalar_candidate())
    provider.consume_last_usage_detail = lambda: (7000, 30, "provider", 0)
    monkeypatch.setattr(investigator, "run_python_candidate", lambda *a, **kw: pytest.fail("over budget"))
    error, rows = run_step(scenario, provider)
    assert error == "BUDGET_EXHAUSTED" and rows[0]["input_tokens"] == 7000
