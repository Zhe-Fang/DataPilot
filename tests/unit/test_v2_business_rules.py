"""Exercise explicit business rules through the HTTP API and the V2 planner wire."""
import json

import pytest
from fastapi.testclient import TestClient

from agent_app.semantic.business_rules import matching_rules, rule_key
from test_llm_tool_calling import _tool_response
from test_m4_step2_api import RETAIL, UPDATED_RETAIL, _events, _ok, _session, _submit, _upload, api, setup
from test_v2_agent_api import _workbench


RULE = {"name": "净单均价", "definition": "排除退款，按订单号汇总后求均值，免费订单计入分母。"}


def test_match_named_rules_once_by_longest_name_and_limit_prompt_size():
    rules = [
        {"name": name, "name_key": rule_key(name), "definition": name}
        for name in ("均价", "均价差", "GMV", "A+B", "退款", "复购")
    ]
    assert not matching_rules("AGMV 和 gmv_total", rules)
    matches = matching_rules("均价差、均价差、ＧｍＶ、A+B、退款、复购", rules)
    assert [item["name"] for item in matches] == ["均价差", "GMV", "A+B", "退款"]


def _rules(headers):
    return f"/api/sessions/{headers['X-Session-Id']}/business-rules"


def _profile(client, headers, data=RETAIL, *, auto=False, **opts):
    path = f"/api/sessions/{headers['X-Session-Id']}/datasets"
    if auto:
        response = client.post(path, headers=headers, files={"file": ("retail_orders.csv", data)})
    else:
        response = _upload(client, headers, data, **opts)
    dataset = _ok(response, 201)
    _ok(client.post(f"{path}/{dataset['dataset_id']}/profile", headers=headers))
    return {key: dataset[key] for key in ("dataset_id", "version", "sha256")}


@pytest.fixture
def workbench(setup, monkeypatch):
    requests = []

    def reply(request):
        requests.append(json.loads(request.content)["messages"])
        return _tool_response("ask_user", {"question": "需要指定统计日期吗？"})

    with TestClient(_workbench(setup, monkeypatch, reply, enabled=True)) as client:
        def prompt(headers, *datasets, question="帮我算净单均价"):
            before = len(requests)
            run = _ok(_submit(client, headers, question, list(datasets), agent_loop=True), 202)
            assert _events(client, run["run_id"], headers)[-1]["status"] == "SUCCEEDED"
            assert len(requests) == before + 1
            return json.loads(requests[-1][-2]["content"])

        yield client, prompt


@pytest.mark.parametrize("auto", [True, False])
def test_rule_follows_compatible_uploads_and_is_editable_and_removable(workbench, auto):
    client, prompt = workbench
    _, a = _session(client, "orders_a")
    source = _profile(client, a, auto=auto)
    body = {**source, **RULE, "name": "  净单均价  "}
    saved = _ok(client.post(_rules(a), headers=a, json=body), 201)["rule"]
    assert saved["name"] == RULE["name"] and saved["source_name"] == "retail_orders.csv"
    assert saved["sheet"] is None and saved["updated_at_utc"]

    _, b = _session(client, "orders_b")
    current = _profile(client, b, UPDATED_RETAIL, auto=auto)
    dataset = current["dataset_id"]
    assert source["sha256"] != current["sha256"]
    assert (source["dataset_id"] != dataset) == auto
    listed, = _ok(client.get(_rules(b), headers=b))["rules"]
    assert listed["id"] == saved["id"] and listed["matching_dataset_ids"] == [dataset]
    assert "saved_business_rules" not in prompt(b, dataset, question="共有多少条记录？")
    assert prompt(b, dataset)["saved_business_rules"] == [RULE]

    item = f"{_rules(b)}/{saved['id']}"
    edited = {**RULE, "definition": "按订单汇总，包含退款。"}
    _ok(client.put(item, headers=b, json=edited))
    assert prompt(a, source["dataset_id"])["saved_business_rules"] == [edited]
    assert _ok(client.delete(item, headers=b))["deleted"]
    assert _ok(client.get(_rules(a), headers=a))["rules"] == []
    assert prompt(b, dataset)["saved_business_rules"] == []


def test_wide_table_projects_columns_named_only_in_the_saved_definition(workbench):
    client, prompt = workbench
    _, headers = _session(client)
    labels = [f"attr{i}" for i in range(24)] + ["net_amount"]
    data = (",".join(labels) + "\n" + ",".join(["1"] * len(labels)) + "\n").encode()
    source = _profile(client, headers, data)
    body = {**source, **RULE, "definition": "对 net_amount 求均值。"}
    _ok(client.post(_rules(headers), headers=headers, json=body), 201)
    state = prompt(headers, source["dataset_id"])
    assert len(state["available_columns"]) == 24
    assert "net_amount" in {col["label"] for col in state["available_columns"]}


def test_scope_change_requires_explicit_rebinding_and_multi_table_runs_skip_rules(workbench):
    client, prompt = workbench
    _, a = _session(client)
    source = _profile(client, a)
    saved = _ok(client.post(_rules(a), headers=a, json={**source, **RULE}), 201)["rule"]
    other = _profile(client, a, dataset_id="second")
    assert "saved_business_rules" not in prompt(a, other["dataset_id"])
    assert "saved_business_rules" not in prompt(a, source["dataset_id"], other["dataset_id"])

    _, b = _session(client, "another_file")
    renamed = _profile(client, b, filename="other.csv")
    assert "saved_business_rules" not in prompt(b, renamed["dataset_id"])
    changed = _profile(client, a, RETAIL.replace(b"amount_cny", b"fee_cny"))
    old, = _ok(client.get(_rules(a), headers=a))["rules"]
    assert old["matching_dataset_ids"] == []
    assert "saved_business_rules" not in prompt(a, changed["dataset_id"])
    rebound = _ok(client.put(f"{_rules(a)}/{saved['id']}", headers=a, json={**RULE, **changed}))["rule"]
    assert rebound["matching_dataset_ids"] == [changed["dataset_id"]]
    assert prompt(a, changed["dataset_id"])["saved_business_rules"] == [RULE]


def test_import_options_invalidate_scope_even_when_text_column_kind_is_unchanged(workbench):
    client, prompt = workbench
    _, headers = _session(client)
    source = _profile(client, headers)
    _ok(client.post(_rules(headers), headers=headers, json={**source, **RULE}), 201)
    path = f"/api/sessions/{headers['X-Session-Id']}/datasets/{source['dataset_id']}/options"
    revised = _ok(client.patch(path, headers=headers, json={"text_columns": ["c01"]}))["dataset"]
    assert revised["sha256"] == source["sha256"] and revised["version"] > source["version"]
    assert "saved_business_rules" not in prompt(headers, source["dataset_id"])
    stale = {**source, **RULE, "name": "新增均价"}
    assert client.post(_rules(headers), headers=headers, json=stale).status_code == 409


def test_rule_mutations_validate_session_snapshot_and_uniqueness(api):
    client, *_ = api
    _, a = _session(client)
    _, b = _session(client, "other_session")
    path = _rules(a)
    body = {**_profile(client, a), **RULE}
    assert client.get(path, headers=b).status_code == 403
    assert client.post(path, headers=b, json=body).status_code == 403
    for invalid in ({"name": "   "}, {"definition": "  "}, {"name": "长" * 49}, {"definition": "长" * 257}):
        assert client.post(path, headers=a, json={**body, **invalid}).status_code == 400
    assert client.post(path, headers=a, json={**body, "sha256": "0" * 64}).status_code == 409
    saved = _ok(client.post(path, headers=a, json=body), 201)["rule"]
    assert client.post(path, headers=a, json=body).status_code == 409
    item = f"{path}/{saved['id']}"
    assert client.put(item, headers=b, json=RULE).status_code == 403
    assert client.delete(item, headers=b).status_code == 403
    assert _ok(client.get(path, headers=a))["rules"] == [saved]
