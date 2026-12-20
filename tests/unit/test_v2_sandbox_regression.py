"""Frozen parcel regressions. No live model requests or generated code execution."""
import pytest

from agent_app.interactive import investigator as inv
from agent_app.interactive.schemas import InvestigationStepResult
from agent_app.sandbox.python_runner import PythonRunnerError
from test_m3_route_b import scalar_candidate, scenario
from test_v2_python_failures import Script, run_step


@pytest.mark.parametrize("changed", [False, True])
def test_repair_is_accounted_but_only_changed_code_reaches_the_runner(scenario, monkeypatch, changed):
    dispatched = []

    def reject(*args, **kwargs):
        dispatched.append(kwargs["checked"].code_sha256)
        if len(dispatched) == 1:
            raise PythonRunnerError("TYPE_ERROR", "bad column")
        raise PythonRunnerError("POLICY_DENIED", "stop")

    monkeypatch.setattr(inv, "run_python_candidate", reject)
    provider = Script(scalar_candidate(), scalar_candidate("2" if changed else "1"))
    error, rows = run_step(scenario, provider)
    assert [row["stage"] for row in rows] == ["CODEGEN", "SELF_HEAL"]
    assert len(dispatched) == (2 if changed else 1)
    assert error == ("POLICY_DENIED" if changed else "TYPE_ERROR")


def _report(question, text, **outputs):
    step = InvestigationStepResult(step_index=1, status="completed", title="计算", rationale="分析",
                                   route="python", verification_level="sandbox_audited", **outputs)
    return inv._ground_conclusion(question, {"summary": text}, [step], model_alias=None,
                                  total_elapsed_ms=1, agent_loop=True)


def test_user_percentile_and_index_are_parameters_but_values_need_evidence():
    valid = "第 90 百分位数（下标 (n-1)×0.9）为 48.20 小时。"
    report = _report("按 (n-1)×0.9 插值求第90百分位数", valid +
                     "第 95 百分位数为 48.20 小时。实际耗时为 90 小时。另一个值是 48.25 小时。",
                     output_kind="scalar", metrics=[dict(name="p90_h", value="48.20", unit="小时")])
    assert report.summary == valid
    assert report.caveats


def test_rounding_uses_display_precision_including_scaled_units():
    valid = "平均 12.35 元，合计 9.94 万元。"
    report = _report("费用", valid + "平均 12.36 元。合计 9.945 万元。", output_kind="scalar",
                     metrics=[dict(name="mean", value="12.345"), dict(name="total", value="99444.25")])
    assert report.summary == valid


def test_share_and_rank_are_scoped_to_the_table():
    valid = "前 4 件累计 233 元，占比 44%。前 5 件累计 274 元，占比 52%。"
    report = _report("累计占比", valid + "累计 52 元。占比 51%。前 6 件共 274 元。", output_kind="table",
                     table_columns=["cum_charge", "cum_share"], row_count=5,
                     table_rows=[dict(cum_charge=c, cum_share=s) for c, s in
                                 [(79, "0.15"), (134, "0.26"), (185, "0.35"), (233, "0.44"), (274, "0.52")]])
    assert report.summary == valid


@pytest.mark.parametrize(("field", "unit"), [("pearson", None), ("share", "CNY")])
def test_plain_decimal_is_not_share(field, unit):
    report = _report("指标", "计算值 0.52。占比 52%。", output_kind="scalar",
                     metrics=[dict(name=field, unit=unit, value="0.52")])
    assert report.summary == "计算值 0.52。"


def test_short_date_requires_a_known_complete_date():
    report = _report("窗口", "05-08 收入 102 元。05-09 收入 102 元。", output_kind="table",
                     table_columns=["day", "income"], row_count=1,
                     table_rows=[dict(day="2026-05-08", income=102)])
    assert report.summary == "05-08 收入 102 元。"


def test_share_precision_uses_unrounded_amounts_only_for_percentages():
    valid = "累计 233 元占 44.4%。累计 274 元占 52.2%。更精确为 52.19%。"
    rows = [dict(cum_charge="233.00", cum_share="0.44", total_charge="525.00"),
            dict(cum_charge="274.00", cum_share="0.52", total_charge="525.00")]
    report = _report("累计占比", valid + "占 52.3%。占 52.20%。金额 52.2 元。",
                     output_kind="table", table_columns=list(rows[0]), table_rows=rows, row_count=2,
                     table_units={"cum_charge": "CNY", "total_charge": "CNY", "cum_share": "ratio"})
    assert report.summary == valid


@pytest.mark.parametrize(("changes", "unit"), [
    ({"total_charge": None}, "CNY"), ({"total_charge": "0"}, "CNY"),
    ({"cum_share": "0.51"}, "CNY"), ({}, "kg"),
    ({"cum_weight": "274", "total_weight": "525"}, "CNY"),
])
def test_ratio_requires_consistent_unambiguous_same_unit_values(changes, unit):
    row = {"cum_charge": "274", "total_charge": "525", "cum_share": "0.52", **changes}
    report = _report("占比", "累计 274 元。占 52.2%。", output_kind="table", row_count=1,
                     table_columns=list(row), table_rows=[row],
                     table_units={"cum_charge": "CNY", "total_charge": unit, "cum_share": "ratio"})
    assert report.summary == "累计 274 元。"
