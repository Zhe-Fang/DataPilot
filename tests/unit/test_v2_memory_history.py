"""Agent Loop history is bounded after matching the exact selected input snapshot."""

from agent_app.schemas.plan import TableOverview
from agent_app.storage.intake import ingest_csv
from test_m4_step1_session_runtime import SESSION, THREAD, _pause, _submit, _write_dataset, setup


def _history(runtime, *records, current="run_current"):
    return runtime._load_recent_turns(SESSION, current, records, agent_loop=True)


def test_loop_keeps_regular_turns_only_on_their_input_version(setup, tmp_path):
    runtime, record, _, _, _ = setup
    assert _submit(runtime, record).result(10).failure is None
    assert _submit(runtime, question="你好").guidance
    _, pending = _pause(runtime, record)
    runtime.cancel_clarification(THREAD, session_id=SESSION, interrupt_id=pending["interrupt_id"])
    turns = _history(runtime, record)
    assert [turn.status for turn in turns] == ["completed", "guidance", "clarification"]
    assert "retail.csv" in turns[1].summary

    updated = ingest_csv(
        _write_dataset(tmp_path / "retail.csv", amount=35), runtime.store, runtime.inputs_root,
        session_id=SESSION, dataset_id=record.dataset_id,
    )
    assert _history(runtime, updated) == []
    assert _history(runtime) == []


def test_history_keeps_six_and_stops_at_unknown_inputs(setup):
    runtime, record, _, _, _ = setup
    questions = ["你好", "您好", "在吗", "hi", "hello", "帮助", "怎么用", "你能做什么"]
    handles = [_submit(runtime, record, question=q) for q in questions]
    turns = _history(runtime, record, current=handles[-1].run_id)
    assert [turn.question for turn in turns] == questions[1:-1]
    for index, refs in enumerate([None, "broken", "null", "[]", "[{}]", "{}", None]):
        runtime.store.create_guidance_run(
            f"run_legacy_{index}", session_id=SESSION, thread_id=THREAD, question="legacy",
            guidance="旧表数据", input_refs_json=refs,
        )
        assert _history(runtime, record) == []
    assert runtime._load_recent_turns(SESSION, "run_current", [record])[-1].summary == "旧表数据"


def test_history_requires_both_inputs_in_the_same_order(setup, tmp_path):
    runtime, first, _, _, _ = setup
    second = ingest_csv(
        tmp_path / "retail.csv", runtime.store, runtime.inputs_root, session_id=SESSION, dataset_id="other",
    )
    assert first.sha256 == second.sha256
    assert runtime.submit_run(SESSION, THREAD, question="帮助", dataset_records=[first, second]).guidance
    assert [turn.question for turn in _history(runtime, first, second)] == ["帮助"]
    assert _history(runtime, first) == []
    assert _history(runtime, second, first) == []


def test_overview_of_one_table_remembers_the_full_selection(setup, tmp_path, monkeypatch):
    runtime, record, planner, _, _ = setup
    second = ingest_csv(
        tmp_path / "retail.csv", runtime.store, runtime.inputs_root, session_id=SESSION, dataset_id="other",
    )
    monkeypatch.setattr(planner, "propose_plan", lambda *args, **kwargs: TableOverview(
        route="table_overview", dataset_id=record.dataset_id, column_ids=["c01"],
    ))
    outcome = runtime.submit_run(
        SESSION, THREAD, question="看看第一张表的字段", dataset_records=[record, second],
    ).result(10)
    assert outcome.guidance
    assert _history(runtime, record, second)[0].summary.startswith(outcome.guidance[:80])
    assert _history(runtime, record) == []
