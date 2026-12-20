"""Raw inputs available to sandbox generation and repair. No model or container calls."""
import json

import pytest

from agent_app.llm.codegen import OpenAICompatibleCodegen
from agent_app.llm.config import LlmSettings
from agent_app.sandbox.python_runner import make_failure
from agent_app.schemas import Candidate, CodegenIn, HealIn
from agent_app.v2.python_tool import PYTHON_TOOL, source_column_labels
from test_m3_route_b import intent, scenario


@pytest.mark.parametrize("table, expected", [(False, ["result.json"]), (True, ["result.json", "table.json"])])
def test_raw_headers_reach_codegen_and_repair_without_samples_or_runtime_errors(scenario, table, expected):
    ctx = scenario.context()
    plan = intent(table=table)
    plan.result.source = scenario.profile.dataset_id
    labels = source_column_labels(scenario.profile)
    provider = OpenAICompatibleCodegen(None, LlmSettings())
    requests = (
        CodegenIn(ctx=ctx, plan=plan, source_columns=labels, sdk_version="sandbox_py_v1"),
        HealIn(ctx=ctx, plan=plan, source_columns=labels, previous_candidate=Candidate(python="pass"),
               failure=make_failure("TYPE_ERROR", "EXECUTE", "sensitive runtime data")),
    )
    for request in requests:
        payload = provider.serialized_request_for_budget(request)
        system, user = json.loads(payload)
        assert "No earlier step tables" in system["content"]
        data = json.loads(user["content"])
        assert data["output_files"] == expected
        assert data["source_columns"] == {
            "c01": "company_id", "c02": "period_end", "c03": "published_at", "c04": "units",
        }
        assert "2024-04-15" not in payload and "sensitive runtime data" not in payload
        assert "approval_id" not in payload
    assert "无法读取前序结果" in PYTHON_TOOL["function"]["description"]
    legacy = CodegenIn(ctx=ctx, plan=plan, sdk_version="sandbox_py_v1")
    assert "source_columns" not in legacy.model_dump()
    legacy_payload = provider.serialized_request_for_budget(legacy)
    assert "source_columns" not in legacy_payload and "output_files" not in legacy_payload


def test_header_hints_preserve_ids_and_filter_unsafe_labels(scenario):
    assert source_column_labels(None) == {}
    for column, label in zip(scenario.profile.columns, (
        "运费\n金额", "<tool_call>x", "x" * 120, "sample-key",
    ), strict=True):
        column.label = label
    labels = source_column_labels(scenario.profile)
    assert labels == {"c01": "运费 金额", "c02": "", "c03": "x" * 64, "c04": "sample-key"}
    provider = OpenAICompatibleCodegen(None, LlmSettings(api_key="sample-key"))
    plan = intent()
    plan.result.source = scenario.profile.dataset_id
    request = CodegenIn(ctx=scenario.context(), plan=plan, source_columns=labels, sdk_version="sandbox_py_v1")
    assert "sample-key" not in provider.serialized_request_for_budget(request)
