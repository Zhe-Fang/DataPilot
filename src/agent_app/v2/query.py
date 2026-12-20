"""Compile a compact aggregation request into an ordinary, independently checked DSL plan."""

from collections.abc import Mapping
from typing import Literal, get_args

from pydantic import Field, ValidationError

from agent_app.schemas import ProfileOut
from agent_app.schemas.common import Contract, IdStr
from agent_app.schemas.plan import Filter, Filters


_Reducer = Literal["count", "count_distinct", "sum", "mean", "min", "max"]


class QueryMeasure(Contract):
    """Meaning of the single value column produced by summarize_data."""
    dataset_id: IdStr
    reducer: _Reducer
    output: IdStr
    column_id: IdStr | None
    per_id: IdStr | None
    count_mode: Literal["rows", "non_null"] | None
    description: str
    # Compare filters during this run without publishing the raw operands.
    filters: Filters | None = Field(default=None, exclude=True)

    def comparable_to(self, other: "QueryMeasure") -> bool:
        if (self.dataset_id, self.reducer, self.column_id, self.per_id, self.count_mode) != (
            other.dataset_id, other.reducer, other.column_id, other.per_id, other.count_mode
        ):
            return False
        if self.filters is None or other.filters is None:
            return False
        # A period or campus may change. Do not vary several dimensions at once.
        def scope(filters):
            result = {}
            for f in filters:
                result.setdefault((f.column_id, f.operator), []).append(f.model_dump_json())
            return {key: sorted(values) for key, values in result.items()}

        a, b = scope(self.filters), scope(other.filters)
        return a.keys() == b.keys() and len({k[0] for k in a if a[k] != b[k]}) <= 1


class ReconcileTarget(Contract):
    column_id: IdStr
    value: str = Field(min_length=1, max_length=64)


class _Query(Contract):
    dataset_id: IdStr
    reducer: _Reducer
    column_id: IdStr | None = None
    group_by: IdStr | None = None
    per_id: IdStr | None = None
    top_k: int | None = Field(default=None, strict=True, ge=1, le=10)
    time_grain: Literal["month"] | None = None
    series_by: IdStr | None = None
    reconcile_by: list[ReconcileTarget] | None = Field(default=None, min_length=2, max_length=2)
    chart: Literal["line"] | None = None
    filters: Filters = Field(default_factory=list)


QUERY_TOOL = {
    "type": "function",
    "function": {
        "name": "summarize_data",
        "description": (
            "按同一数据集的列 ID 筛选汇总。count 省略 column_id 时统计行数，指定时统计非空值，"
            "按标识去重用 count_distinct 和对应 column_id。其余算法需 column_id。用 group_by + count 可先探索类别。"
            "“截至D/含D”包含当天，date 用 lte D（或 lt 次日）；“D之前（不含）”用 lt D。"
            "timestamp 按指定时区（默认 UTC）写完整时间，含当天用 lt 次日零点，不含用 lt 当日零点。"
            "完整月、季、年用 gte 期初和 lt 下期初。财报可见性看实际披露日，报告期另筛。追问改变截止日时重新查可见季度。"
            "前几名用 group_by + top_k。月度折线图用 group_by 指定日期列、time_grain=month、chart=line。"
            "按月拆解类别变化用 group_by=日期列 ID、time_grain=month、series_by=分类列 ID，保留原筛选。"
            "按明细平均用 mean。按单平均用 mean + per_id，直接返回均值，不要自行相除。"
        ),
        "parameters": {
            "type": "object", "additionalProperties": False,
            "required": ["dataset_id", "reducer"],
            "properties": {
                "dataset_id": {"type": "string"},
                "reducer": {"type": "string", "enum": list(get_args(_Reducer))},
                "column_id": {"type": "string"},
                "group_by": {"type": "string"},
                "per_id": {
                    "type": "string",
                    "description": (
                        "仅 mean，按 ID 汇总后对各 ID 总额取平均，包含零元。例：订单号 c01、商品金额 c04，"
                        "每单平均消费填 reducer=mean, column_id=c04, per_id=c01。不可与 group_by 同用，两列须完整。"
                    ),
                },
                "top_k": {
                    "type": "integer", "minimum": 1, "maximum": 10,
                    "description": "分组后按汇总数值降序取前 K 项，并列按分组键升序。不可与 chart 同用。",
                },
                "time_grain": {
                    "type": "string", "enum": ["month"],
                    "description": "以 group_by 指定的日期或时间戳列按年月汇总，默认按时间升序。",
                },
                "series_by": {
                    "type": "string",
                    "description": "逐月汇总时再按此分类列分组。仅限 time_grain=month，不与 chart 或 top_k 同用。",
                },
                "reconcile_by": {
                    "type": "array", "minItems": 2, "maxItems": 2,
                    "description": "两个可能重叠的分组对账。用 sum、日期 group_by、time_grain=month，筛选到两个月。填两个不同文本列及各自目标值，返回交集、并集、其余与合计。不要再按目标值筛选或用 series_by。",
                    "items": {"type": "object", "additionalProperties": False, "required": ["column_id", "value"],
                              "properties": {"column_id": {"type": "string"},
                                             "value": {"type": "string", "minLength": 1, "maxLength": 64}}},
                },
                "chart": {
                    "type": "string", "enum": ["line"],
                    "description": "将按日期或时间戳分组的数值结果按时间升序绘制成折线图。",
                },
                "filters": {"type": "array", "maxItems": 12, "items": {
                    "type": "object", "additionalProperties": False,
                    "required": ["column_id", "operator", "value"],
                    "properties": {
                        "column_id": {"type": "string"},
                        "operator": {"type": "string", "enum": list(get_args(Filter.model_fields["operator"].annotation))},
                        "value": {"description": "标量，in 用数组，is_null 和 is_not_null 用 null。"},
                    },
                }},
            },
        },
    },
}


def _field(name, kind, *, nullable, unit=None):
    if kind in {"text", "date", "timestamp"}:
        kind = "string"
    if kind == "unknown":
        raise ValueError("列类型未知，不能作为分组键或直接输出。")
    return {"field": name, "source_field": name, "type": kind, "unit": unit, "nullable": nullable}


def _aggregate(step_id, source, groups, column, reducer, output, count_mode=None):
    selected = list(dict.fromkeys(groups + ([column] if column else [])))
    return {
        "id": step_id, "op": "aggregate", "inputs": [source], "columns": selected,
        "options": {"group_by": groups, "aggregations": [{
            "output": output, "reducer": reducer, "column": column,
            "count_mode": count_mode, "filters": [], "quantile": None,
        }]},
    }


def build_query(args: dict, profiles: Mapping[str, ProfileOut]) -> dict:
    """The caller still runs parse_plan_proposal, validate_plan, the sandbox and the auditor."""
    try:
        q = _Query.model_validate(args)
    except ValidationError as exc:
        error = exc.errors(include_input=False)[0]
        location = "字段名" if error["type"] == "extra_forbidden" else ".".join(map(str, error["loc"]))[:64]
        raise ValueError(f"请检查 summarize_data 参数 {location} ({error['type']})。") from None

    profile = profiles.get(q.dataset_id)
    if profile is None or profile.dataset_id != q.dataset_id:
        raise ValueError("请指定本次可用的 dataset_id。")
    columns = {column.id: column for column in profile.columns}
    groups = [q.group_by] if q.group_by else []
    selected = [key for key in (q.group_by, q.column_id, q.per_id, q.series_by) if key]
    targets = [t.column_id for t in q.reconcile_by or ()]
    used = list(dict.fromkeys(selected + targets + [f.column_id for f in q.filters]))
    if any(key not in columns for key in used):
        raise ValueError("请使用该数据集中的列 ID，包括分组和筛选列。")
    column = columns.get(q.column_id)
    if column is None and q.reducer != "count":
        raise ValueError("只有 count 可以省略 column_id。")

    if q.per_id:
        if q.reducer != "mean" or groups or q.per_id == q.column_id:
            raise ValueError("per_id 仅适用于 mean，须与数值列不同且不能与 group_by 同用。")
        key = columns[q.per_id]
        if key.kind not in {"text", "integer"}:
            raise ValueError("per_id 需要文本或整数 ID 列。")
        if any(c.nullable or c.parse_errors for c in (key, column)):
            raise ValueError("per_id 要求 ID 和数值列全列无缺失、无解析错误。")

    count_mode = None
    counting = q.reducer in {"count", "count_distinct"}
    if counting:
        output_kind, unit = "integer", "count"
        if q.reducer == "count":
            count_mode = "non_null" if column else "rows"
    else:
        if q.reducer in {"sum", "mean"} and column.kind not in {"integer", "decimal"}:
            raise ValueError("sum 和 mean 需要数值列。")
        output_kind = "decimal" if q.reducer == "mean" else column.kind
        numeric = output_kind in {"integer", "decimal"}
        unit = "CNY" if numeric and column.label.casefold().endswith("_cny") else None
    group = columns.get(q.group_by)
    if q.top_k and (group is None or q.chart):
        raise ValueError("top_k 需要 group_by，且不可与 chart 同用。")
    if (q.top_k or q.chart) and output_kind not in {"integer", "decimal"}:
        raise ValueError("top_k 和 chart 仅支持数值型汇总结果。")
    if q.time_grain or q.chart:
        if not group or group.kind not in {"date", "timestamp"}:
            raise ValueError("time_grain 和 chart 需要 group_by 指定日期或时间戳列。")
        if q.chart and (group.nullable or group.parse_errors):
            raise ValueError("折线图的日期列须无缺失、无解析错误。")
    series = columns.get(q.series_by)
    if series and (not q.time_grain or q.chart or q.top_k or q.series_by == q.group_by):
        raise ValueError("series_by 要求按月分组并指定另一分类列，不能与 chart 或 top_k 同用。")
    if targets:
        if q.reducer != "sum" or not q.time_grain or series or q.chart or q.top_k:
            raise ValueError("reconcile_by 仅支持按月求和，不能同时指定 series_by、chart 或 top_k。")
        if len(set(targets)) != 2 or any(columns[k].kind != "text" for k in targets):
            raise ValueError("对账需要两个不同的文本分类列。")
        if any(f.column_id in targets for f in q.filters):
            raise ValueError("对账须保留两组之外的记录，请移除对目标列的筛选。")
        if any(columns[k].nullable or columns[k].parse_errors for k in [*targets, q.column_id, q.group_by]):
            raise ValueError("对账所用日期、分类和金额列须完整且无解析错误。")
    if q.time_grain:
        groups = ["month_bucket" if series and series.label.strip() == "month" else "month"]
    fields = [_field(key, "text" if q.time_grain else group.kind, nullable=group.nullable) for key in groups]
    if series:
        groups.append(series.id)
        fields.append(_field(series.id, series.kind, nullable=series.nullable))
    for key in targets:
        groups.append(key)
        fields.append(_field(key, "text", nullable=False))
    # The investigator maps group IDs to labels. Keep its result cells distinct.
    output = q.reducer
    if output in groups or any(c and output == c.label.strip() for c in (group, series)):
        output = f"summary_{output}"
    if targets and len({groups[0], output, *(columns[k].label.strip() for k in targets)}) != 4:
        raise ValueError("对账分组列名重复或与 month、sum 冲突。")
    fields.append(_field(output, output_kind, nullable=not counting, unit=unit))

    order = []
    if q.top_k:
        order.append({"column_id": output, "direction": "desc"})
    if q.top_k or q.time_grain or q.chart:
        order.extend({"column_id": key, "direction": "asc"} for key in groups)

    # Keep filters upstream so the existing planner can bind empty_rows to matched rows.
    ids = (f"q{i}" for i in range(1, len(profiles) + 4) if f"q{i}" not in profiles)
    steps = []
    source = q.dataset_id
    if q.filters:
        source = next(ids)
        steps.append({
            "id": source, "op": "filter", "inputs": [q.dataset_id], "columns": used,
            "options": {"filters": [f.model_dump(mode="json") for f in q.filters]},
        })
    if q.time_grain:
        bucket_id = next(ids)
        steps.append({
            "id": bucket_id, "op": "date_trunc", "inputs": [source], "columns": [q.group_by],
            "options": {"date_trunc": {"column_id": q.group_by, "unit": q.time_grain, "output": groups[0]}},
        })
        source = bucket_id
    value_id = q.column_id
    if q.per_id:
        subtotal_id = next(ids)
        value_id = "per_id_total"
        steps.append(_aggregate(subtotal_id, source, [q.per_id], q.column_id, "sum", value_id))
        source = subtotal_id
    result_id = next(ids)
    steps.append(_aggregate(result_id, source, groups, value_id, q.reducer, output, count_mode))
    plan = {
        "route": "dsl", "steps": steps, "boundary": None,
        "result": {
            "kind": "table" if groups else "scalar", "source": result_id, "fields": fields,
            "key_columns": groups, "order_by": order, "chart": None,
        },
    }
    label = f"「{column.label}」" if column else "原始记录"
    operation = {"count": "非空值数" if column else "行数", "count_distinct": "去重值数", "sum": "求和",
                 "mean": "均值", "min": "最小值", "max": "最大值"}[q.reducer]
    prefix = f"按「{group.label}」分组，" if group else ""
    if q.time_grain:
        dimension = f"分「{series.label}」" if series else ""
        prefix = f"按「{group.label}」逐月{dimension}汇总，"
    if targets:
        prefix = "逐月交叉对账，"
    if q.per_id:
        label = f"按「{columns[q.per_id].label}」分别汇总后，计算{label}"
    measure = QueryMeasure(
        dataset_id=q.dataset_id, reducer=q.reducer, output=output, column_id=q.column_id,
        per_id=q.per_id, count_mode=count_mode, description=f"{label}{operation}"[:160], filters=q.filters,
    )
    if q.top_k:
        operation += f"（前 {q.top_k} 项）"
    scope = f"应用 {len(q.filters)} 个筛选条件后" if q.filters else "使用全部记录"
    return {
        "action": "query", "title": f"{prefix}{label}{operation}"[:160],
        "rationale": f"{q.dataset_id} {scope}，核对{label}的{operation}结果。",
        "plan": plan, "_measure": measure,
        # Rank the complete result in the DSL. The host applies display options only after audit.
        **({"_reconcile_by": [t.model_dump() for t in q.reconcile_by]} if targets else {}),
        **({"_top_k": q.top_k} if q.top_k else {}),
        **({"_line_chart": True} if q.chart else {}),
    }
