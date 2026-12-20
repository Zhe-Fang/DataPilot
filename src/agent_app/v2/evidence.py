"""Bounded, report-local facts from audited two-month DSL sums."""
from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP, localcontext

from agent_app.schemas.common import Contract
from agent_app.schemas.plan import PlanOut, Step
from agent_app.v2.query import QueryMeasure


class PeriodFact(Contract):
    # The containing step carries the plan digest, filters and published step index.
    id: str
    metric: str
    column: str
    dimension: str | None
    group: str | None
    unit: str | None
    periods: list[str]
    source_rows: list[int]  # 1-based in the audited, ordered table, not the preview
    values: list[str]
    difference: str
    text: str


_LABELS = {"profit_cny": "利润", "sales_cny": "销售额", "amount_cny": "金额",
           "profit": "利润", "sales": "销售额", "category": "品类", "store_id": "门店"}
_REF = re.compile(r"\{\{(ev_\d+_\d+)\}\}")
_MONTH = re.compile(r"\d{4}-(?:0[1-9]|1[0-2])")


def _number(value: Decimal) -> str:
    return format(value, "f").rstrip("0").rstrip(".") if value.as_tuple().exponent < 0 else format(value, "f")


def _percent(value: Decimal) -> str:
    return _number((value * 100).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)) + "%"


def _label(name: str) -> str:
    return _LABELS.get(name.lower(), name)


def reconcile_facts(
    step_index: int, measure: QueryMeasure, targets: list[dict], table: dict,
    labels: Mapping[str, str], caveats: list[str],
) -> list[PeriodFact]:
    """Partition the complete audited monthly cube. Row numbers refer to the original table."""
    rows = table["rows"]
    a, b = targets
    x, y = a["column_id"], b["column_id"]
    if table["truncated"] or table["total_rows"] != len(rows) or set(table["key_columns"]) != {"month", x, y}:
        caveats.append("分组表不完整，未对账。请缩小时间或数据范围。")
        return []
    periods = {r["month"] for r in rows}
    if len(periods) != 2 or not all(isinstance(m, str) and _MONTH.fullmatch(m) for m in periods):
        caveats.append("对账需要恰好两个月的记录，请核对日期筛选。")
        return []
    months = sorted(periods)
    left, right = set(), set()
    amounts = {}
    for i, row in enumerate(rows, 1):
        try:
            amount = Decimal(str(row[measure.output]))
        except InvalidOperation:
            amount = Decimal("NaN")
        if not amount.is_finite() or not all(isinstance(row[k], str) and row[k].strip() for k in (x, y)):
            caveats.append("金额或分组值缺失，未对账。")
            return []
        amounts[i] = amount
        if row[x] == a["value"]:
            left.add(i)
        if row[y] == b["value"]:
            right.add(i)
    if not left or not right:
        caveats.append("至少一个目标值在两个月中均无记录，请核对分类取值和筛选范围。")
        return []
    both, union = left & right, left | right
    rest = set(amounts) - union
    dimension = f'{labels[x]}={a["value"]}，{labels[y]}={b["value"]}'
    metric = labels[measure.column_id]
    unit = table["units"].get(measure.output)
    parts = [(f'{labels[x]}={a["value"]}', left), (f'{labels[y]}={b["value"]}', right),
             ("两组交集", both), ("两组并集（已去重）", union), ("并集之外", rest), ("筛选范围合计", set(amounts))]
    facts = []
    with localcontext() as ctx:
        ctx.prec = 64
        for name, indices in parts:
            sources = sorted(indices)
            by_month = [[i for i in sources if rows[i - 1]["month"] == m] for m in months]
            missing = [m for m, matches in zip(months, by_month) if not matches]
            if missing:
                caveats.append(f"{name}在{'、'.join(missing)}无记录，未计算该组变化。")
                continue
            before, after = [sum(amounts[i] for i in matches) for matches in by_month]
            delta = after - before
            suffix = "元" if unit == "CNY" else ""
            facts.append(PeriodFact(
                id=f"ev_{step_index}_{len(facts)+1}", metric=metric, column=measure.column_id,
                dimension=dimension, group=name, unit=unit, periods=months,
                source_rows=sources, values=[str(before), str(after)], difference=str(delta),
                text=(f"{name}的{metric}从 {months[0]} 的 {_number(before)}{suffix}变为 "
                      f"{months[1]} 的 {_number(after)}{suffix}，净变化 {_number(delta)}{suffix}"),
            ))
    return facts


def build_facts(
    step_index: int, plan: PlanOut, chain: Sequence[Step], table: dict, labels: Mapping[str, str],
    *, caveats: list[str] | None = None,
) -> list[PeriodFact]:
    """Use the plan's source columns, never a model-selected alias, to identify a sum."""
    rows = table["rows"]
    if table["truncated"] or len(rows) != table["total_rows"] or len(rows) < 2:
        return []
    # Reject top-k, joins and post-aggregate filters: totals over their rows need other semantics.
    if any(s.op not in {"filter", "select", "date_trunc", "aggregate", "sort"} for s in chain):
        return []
    aggregates = [i for i, s in enumerate(chain) if s.op == "aggregate"]
    buckets = [s.options.date_trunc for s in chain if s.op == "date_trunc"]
    if len(aggregates) != 1 or len(buckets) != 1:
        return []
    pos = aggregates[0]
    if any(s.op not in {"sort", "select"} for s in chain[pos + 1:]):
        return []
    bucket = buckets[0]
    agg = chain[pos].options
    keys = list(agg.group_by)
    if bucket.unit != "month" or bucket.output not in keys or len(keys) not in (1, 2):
        return []
    fields = {f.source_field: f for f in plan.result.fields}
    if not all(k in fields for k in keys) or {fields[k].field for k in keys} != set(table["key_columns"]):
        return []
    period = fields[bucket.output].field
    dim = next((k for k in keys if k != bucket.output), None)
    dimension = labels.get(dim, dim) if dim else None
    if dimension and len(dimension) > 64:
        return []
    groups: dict[str | None, dict[str, int]] = {}
    for i, row in enumerate(rows):
        month = row[period]
        key = row[fields[dim].field] if dim else None
        if not isinstance(month, str) or not _MONTH.fullmatch(month):
            return []
        if dim and (key is None or not str(key).strip() or len(str(key)) > 64):
            return []
        group = str(key) if dim else None
        pair = groups.setdefault(group, {})
        if month in pair:
            return []
        pair[month] = i
    # The first group may itself be missing one of the two months.
    months = sorted({month for pair in groups.values() for month in pair})
    if len(months) != 2:
        return []
    earlier, later = (f"{m[:4]} 年 {int(m[5:])} 月" for m in months)
    if months[0][:4] == months[1][:4]:
        earlier = f"{int(months[0][5:])} 月"
    facts = []
    with localcontext() as ctx:
        ctx.prec = 64
        for item in agg.aggregations:
            if item.reducer != "sum" or item.filters or item.output not in fields:
                continue
            field = fields[item.output]
            metric = labels.get(item.column)
            if not metric or len(metric) > 64:
                continue
            values: dict[int, Decimal] = {}
            for i, row in enumerate(rows):
                try:
                    value = Decimal(str(row[field.field]))
                except InvalidOperation:
                    continue
                if value.is_finite():
                    values[i] = value

            changes = []
            gaps = []
            for group, pair in groups.items():
                missing = [m for m in months if pair.get(m) not in values]
                if missing:
                    subject = f"{group}{_label(dimension)}" if dimension else "该指标"
                    gaps.append(f"{subject}缺少 {'、'.join(missing)} 的{_label(metric)}数据")
                    continue
                a, b = (pair[m] for m in months)
                changes.append((values[b] - values[a], group, a, b))

            # A partial sum is not a denominator for the whole table.
            if gaps:
                if caveats is not None and len(caveats) < 6:
                    detail = "，".join(gaps[:6])
                    if len(gaps) > 6 or len(detail) > 250:
                        detail = f"{gaps[0]}等，共 {len(gaps)} 组不完整"
                    caveats.append(f"{detail}。缺失组无法比较两期变化，本表不计算该指标的贡献率或排名。")
                net = None
                changes.sort(key=lambda c: -abs(c[0]))
            else:
                net = sum(d for d, *_ in changes)
                changes.sort(key=lambda c: c[0] if net < 0 else -c[0])
            unit = " 元" if field.unit == "CNY" else f" {field.unit}" if field.unit else ""
            for delta, group, a, b in changes[:3]:
                before, after = values[a], values[b]
                subject = f"{group}{_label(dimension)}的" if dimension else ""
                text = (f"{later}{subject}{_label(metric)}为 {_number(after)}{unit}，"
                        f"较 {earlier}的 {_number(before)}{unit}")
                if delta:
                    text += f"{'减少' if delta < 0 else '增加'} {_number(abs(delta))}{unit}"
                    if before > 0:
                        text += f"，{'降幅' if delta < 0 else '增幅'} {_percent(abs(delta) / before)}"
                    if dim and net and delta * net > 0:
                        text += f"，占总{'降幅' if net < 0 else '增幅'}的 {_percent(delta / net)}"
                        if len(changes) > 1 and delta == changes[0][0] and delta != changes[1][0]:
                            text += "，在各组中贡献最大"
                    elif dim and net and delta * net < 0:
                        text += "，抵消了部分" + ("下降" if net < 0 else "增长")
                else:
                    text += "持平"
                if len(text) > 490 or "{" in text or "}" in text:
                    continue
                facts.append(PeriodFact(
                    id=f"ev_{step_index}_{len(facts)+1}", metric=metric, column=item.column,
                    dimension=dimension, group=group, unit=field.unit, periods=months,
                    source_rows=[a+1, b+1], values=[str(before), str(after)],
                    difference=str(delta), text=text,
                ))
                if len(facts) == 6:
                    return facts
    return facts


_DATE = re.compile(r"(?<![\d.])(?:(\d{4})\s*年\s*)?(1[0-2]|0?[1-9])\s*月|(?<![\d.])(\d{4}-\d{2})(?![\d.-])")
_ORDINAL = re.compile(r"^\s*(?:[1-8][、.)）](?!\d)|[（(][1-8][）)])\s*")
# A reference proves a comparison, not a causal relationship. These are common
# overclaims, not a semantic verifier. Free prose is always labelled as interpretation.
_CAUSE = re.compile(r"导致|造成|所致|根因|原因是|是.{0,8}原因|源于|证明|必然|完全抵消")


def render(text: str, index: Mapping[str, tuple[int, PeriodFact]], limit: int) -> tuple[str, list[int]] | None:
    """Resolve a single cited statement. Only host records determine the step IDs."""
    refs = _REF.findall(text)
    if not refs or len(refs) > 8 or any(ref not in index for ref in refs):
        return None
    facts = [index[ref][1] for ref in refs]
    prose = _ORDINAL.sub("", _REF.sub(" ", text))
    for date in _DATE.finditer(prose):
        year, month, iso = date.groups()
        if not all(any(p == iso if iso else (not year or p[:4] == year) and int(p[5:]) == int(month)
                       for p in fact.periods) for fact in facts):
            return None
    if re.search(r"[\d{}]", _DATE.sub("", prose)) or _CAUSE.search(prose):
        return None
    if any(f.group and f.group in prose and any(x.group != f.group for x in facts) for _, f in index.values()):
        return None
    for name in ("利润", "销售额"):
        if name in prose and any(_label(f.metric) != name for f in facts):
            return None
    if re.search(r"最大|排名|首位|第一|主要拖累", prose) and not all("贡献最大" in f.text for f in facts):
        return None
    if "抵消" in prose and not all("抵消" in f.text for f in facts):
        return None
    result = _REF.sub(lambda m: index[m[1]][1].text, text)
    if len(result) > limit:
        return None
    return result, sorted({index[ref][0] for ref in refs})


def cited_parts(text: str, index: Mapping[str, tuple[int, PeriodFact]], limit: int):
    """Keep complete statements and their evidence IDs. Never split a decimal or a fact."""
    seen: set[str] = set()
    parts = []
    dropped = False
    for raw in re.split(r"(?<=[。！？!?；;])|\n+", text):
        sentence = raw.strip()
        if not sentence:
            continue
        refs = _REF.findall(sentence)
        if not sentence.endswith(("。", "！", "？", "!", "?")):
            sentence = sentence.rstrip("；;") + "。"
        resolved = render(sentence, index, limit)
        if not resolved or seen.intersection(refs) or len(seen) + len(refs) > 8:
            dropped = True
            continue
        parts.append((resolved[0], refs))
        seen.update(refs)
        limit -= len(resolved[0])
    return parts, dropped
