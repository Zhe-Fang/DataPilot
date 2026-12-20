"""Exercise V2 Python output contracts against frozen inputs without running generated code."""

import json

import pytest

from agent_app.dsl.validator import validate_python_intent
from agent_app.llm.planner import parse_plan_proposal
from agent_app.sandbox.collector import collect_outputs
from agent_app.sandbox.python_runner import PythonRunOutcome
from agent_app.v2.python_tool import build_python_action
from agent_app.verify.verifier import VerificationError, verify_and_publish_python
from test_m3_route_b import APPROVALS, IMAGE, scenario


def _plan(scenario, fields, keys):
    profiles = {"facts": scenario.profile}
    action = build_python_action({
        "dataset_id": "facts", "goal": "查找符合条件的记录",
        "fields": [{"name": k, "type": v} for k, v in fields.items()],
        "key_columns": keys,
    }, profiles)
    plan, _ = parse_plan_proposal({**action["intent"], "route": "python", "approval_id": "approved"},
                                  approval_id="approved", allow_table_overview=True)
    return validate_python_intent(plan, ctx=scenario.context(), profiles=profiles,
                                  authorized_python_approvals=APPROVALS)


def _publish(scenario, fields, row):
    keys = ["company_id"]
    checked = _plan(scenario, fields, keys)
    output = scenario.root / "output"
    output.mkdir()
    summary = {"kind": "table", "status": "ok", "total_rows": 1, "truncated": False}
    (output / "result.json").write_text(json.dumps({"output": summary}), encoding="utf8")
    (output / "table.json").write_text(json.dumps({
        "columns": {k: {"type": v} for k, v in fields.items()}, "units": {}, "key_columns": keys,
        "total_rows": 1, "truncated": False, "rows": [row],
    }), encoding="utf8")
    record = scenario.record
    scenario.store.start_run_attempt("run_test", session_id="session", dataset_id=record.dataset_id,
                                     dataset_version=record.version)
    result = PythonRunOutcome(
        run_id="run_test", attempt=1, image_digest=IMAGE, outputs=collect_outputs(output, scenario.root),
        elapsed_ms=0, container_start_ms=0, exec_ms=0, collect_ms=0, cleanup_ms=0, plan_sha256=checked.plan_sha256,
        code_sha256="a" * 64, code_id="code_" + "a" * 16, dataset_identities=((record.dataset, record.version),),
        exit_code=0,
    )
    return verify_and_publish_python(
        result, validated=checked, profiles={"facts": scenario.profile}, dataset_records=[record],
        store=scenario.store, inputs_root=scenario.root / "inputs", published_root=scenario.root / "published",
        executor=scenario.executor, image_id=IMAGE,
    )


@pytest.mark.parametrize("extra, values", [
    ({}, {}),
    ({"first_date": "string", "later_success": "boolean"}, {"first_date": "2024-03-31", "later_success": False}),
])
def test_nonnumeric_tables_audit_source_keys_instead_of_numbers(scenario, extra, values):
    row = {"company_id": "A", **values}
    result = _publish(scenario, {"company_id": "string", **extra}, row)
    assert result.table_data["rows"] == [row]
    assert result.replay_manifest["invariants_checked"] == ["row_keys_in_source"]


def test_string_table_rejects_fabricated_key(scenario):
    with pytest.raises(VerificationError, match="absent from the frozen inputs") as exc:
        _publish(scenario, {"company_id": "string"}, {"company_id": "fabricated"})
    assert exc.value.code == "INVARIANT_VIOLATION"


@pytest.mark.parametrize("kind", ["integer", "decimal", "number"])
def test_numeric_scalar_and_mixed_table_keep_finite_checks(scenario, kind):
    assert _plan(scenario, {"metric": kind}, []).invariants == ("finite_numbers",)
    assert _plan(scenario, {"company_id": "string", "metric": kind}, ["company_id"]).invariants == ("finite_numbers",)


@pytest.mark.parametrize("keys", [[], ["derived_key"]])
def test_no_verifiable_source_key_returns_planning_feedback(scenario, keys):
    with pytest.raises(ValueError, match="原表"):
        _plan(scenario, {"derived_key": "string"}, keys)
