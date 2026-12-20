"""Describe a calculation, not executable code. The host supplies the run-bound approval."""
from __future__ import annotations

from collections.abc import Mapping
from typing import Literal, get_args

from pydantic import Field, ValidationError

from agent_app.runtime_core.tabular import NUMERIC_KEY_TYPES, source_column
from agent_app.schemas import ProfileOut
from agent_app.schemas.common import Contract, FourIds, IdStr, ShortStr, Text
from agent_app.schemas.plan import Filters
from agent_app.v2.delivery import contains_protocol
from agent_app.v2.query import QUERY_TOOL


_OutputType = Literal["number", "integer", "decimal", "string", "boolean"]


class _Output(Contract):
    name: IdStr
    type: _OutputType
    unit: ShortStr | None = None
    nullable: bool = False


class _Calculation(Contract):
    dataset_id: IdStr
    goal: Text
    fields: list[_Output] = Field(min_length=1, max_length=16)
    key_columns: FourIds = Field(default_factory=list)
    filters: Filters = Field(default_factory=list)
    denominator: ShortStr | None = None


PYTHON_TOOL = {
    "type": "function",
    "function": {
        "name": "run_python_step",
        "description": (
            "标准汇总无法完成时单独申请沙箱计算，例如自定义占比或跨组公式。"
            "只描述任务，无需写代码。沙箱只读取原始表，无法读取前序结果。"
            "goal 用原始列 ID 写清筛选、分组、算法和空值处理，需要的中间汇总要从原表重算。"
            "每次只输出 fields 声明的一组指标或一张表，goal 不得另要第二份结果。单行指标省略 key_columns；多行表格提供唯一键。"
        ),
        "parameters": {
            "type": "object", "additionalProperties": False,
            "required": ["dataset_id", "goal", "fields"],
            "properties": {
                "dataset_id": {"type": "string"},
                "goal": {"type": "string", "minLength": 1, "maxLength": 2000},
                "fields": {"type": "array", "minItems": 1, "maxItems": 16, "items": {
                    "type": "object", "additionalProperties": False, "required": ["name", "type"],
                    "properties": {
                        "name": {"type": "string", "pattern": "^[a-z][a-z0-9_-]{0,63}$"},
                        "type": {"type": "string", "enum": list(get_args(_OutputType))},
                        "unit": {"type": "string"},
                        "nullable": {"type": "boolean"},
                    },
                }},
                "key_columns": {"type": "array", "maxItems": 4, "items": {"type": "string"},
                                "description": "表格唯一键，填写 fields 中的输出名。纯文本或布尔结果须返回表格，键名用原表列 ID 或唯一列名。"},
                "filters": QUERY_TOOL["function"]["parameters"]["properties"]["filters"],
                "denominator": {"type": "string", "description": "比率的分母口径。"},
            },
        },
    },
}


def source_column_labels(profile: ProfileOut | None) -> dict[str, str]:
    """Only send header hints. ProfileOut caps the selected table at 50 columns."""
    if profile is None:
        return {}
    labels = {}
    for column in profile.columns:
        label = " ".join(column.label.split())
        labels[column.id] = label[:64] if label.isprintable() and not contains_protocol(label) else ""
    return labels


def build_python_action(args: dict, profiles: Mapping[str, ProfileOut]) -> dict:
    try:
        request = _Calculation.model_validate(args)
    except ValidationError as exc:
        err = exc.errors(include_input=False)[0]
        field = "未声明的参数" if err["type"] == "extra_forbidden" else ".".join(map(str, err["loc"]))
        raise ValueError(f"请检查沙箱计算参数 {field}（{err['type']}）。") from None
    profile = profiles.get(request.dataset_id)
    if profile is None:
        raise ValueError("请选择可用的 dataset_id。")
    columns = {c.id for c in profile.columns}
    if any(f.column_id not in columns for f in request.filters):
        raise ValueError("筛选条件必须使用该数据集的列 ID。")
    names = {f.name for f in request.fields}
    if len(names) != len(request.fields) or not set(request.key_columns) <= names:
        raise ValueError("输出字段名必须唯一，key_columns 必须引用已声明的输出名。")
    if not request.goal.strip() or contains_protocol(request.goal) or contains_protocol(request.denominator or ""):
        raise ValueError("请提供简洁的计算目标和口径。")
    invariant = "finite_numbers"
    if not any(f.type in NUMERIC_KEY_TYPES for f in request.fields):
        # PythonIntent requires a check. For nonnumeric lists, verify the keys against the frozen source.
        labels = [column.label for column in profile.columns]
        if not request.key_columns or any(source_column(labels, key) is None for key in request.key_columns):
            raise ValueError("非数值结果请输出表格，并以原表列 ID 或唯一列名作为 key_columns 中的键。")
        invariant = "row_keys_in_source"
    fields = [{"field": f.name, "source_field": f.name, "type": f.type,
               "unit": f.unit, "nullable": f.nullable} for f in request.fields]
    return {
        "action": "python", "title": "沙箱计算", "rationale": request.goal.strip()[:320],
        "intent": {
            "goal": request.goal.strip(), "outside_dsl_reason": "custom_calculation",
            "result": {"kind": "table" if request.key_columns else "scalar",
                       "source": request.dataset_id, "fields": fields, "key_columns": request.key_columns,
                       "order_by": [], "chart": None},
            "basis_card": {"filters": [f.model_dump(mode="json") for f in request.filters],
                           "denominator": request.denominator, "deduplication": None,
                           "alignment": None, "annualization_k": None, "warning_codes": []},
            "invariants": [invariant],
        },
    }
