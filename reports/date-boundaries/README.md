# Does “through Nov 2” include Nov 2?

[中文复盘](#中文复盘) · [Historical gateway run](../JOINT-EVAL.md) · [Prompts](cases.json) · [Scoring rules](rubric.md) · [Saved answers and predicates](results.json)

The [gateway run](https://github.com/Zhe-Fang/QuotaFlow/blob/main/docs/datapilot-joint-eval.md) missed a filing on Nov 2. In this follow-up **both arms included Nov 2**. Their disagreement was about which year's quarters to count.

| Direct Flash, one pass per arm | Original tool hint | Revised tool hint |
| --- | ---: | ---: |
| Correct date boundary | 8/8 | 8/8 |
| Reference totals in the delivered report, including findings | 6/8 | 8/8 |
| Of all eight, totals in the main summary alone | 6/8 | 7/8 |
| Requests · prompt / completion tokens | 17 · 47,992 / 4,419 | 16 · 44,509 / 3,614 |
| Estimated USD at project rates, before cache discounts | 0.0197004 | 0.0176895 |

These checks cover the requested amounts and boundaries. They do not measure whole-answer accuracy. The summary-only breakdown was added after seeing H. The [original benchmark](../V2-EVALUATION.md) remains separate.

## What changed

The old `summarize_data` hint said “日期范围用 gte 和 lt 两条条件。” The [revised hint](../../src/agent_app/v2/query.py) distinguishes inclusive dates from exclusive cutoffs, uses the next local midnight for a full day of timestamps, and separates reporting period from publication date. Both arms shared the same runtime and month-filter feedback. Only the tool description changed between arms.

Seven fresh sessions per arm, alternating which arm ran first by session. B followed its own A, so the two B histories differed. All seven opening requests matched after normalizing that one hint. Model `deepseek-flash`, temperature 0, thinking disabled, four requests maximum per submission. Only profiling and DSL ran in network-isolated Docker. No generated Python, retrieval or independent review. The estimate uses $0.30/$1.20 per million input/output tokens. No gateway or vendor invoice was involved in this comparison.

## Read the answers

- **A and B** · The rubric counts C01's 2025 reporting quarters disclosed by the cutoff. The original hint led to a defensible alternative reading, all filings published in 2025, including 2024Q4. A listed each quarter without totals. B identified the added 2025Q3 but summed four quarters. With the revised hint, both queries constrained `period_end` to 2025 and used `published_at <= cutoff`. B reported revenue of 4,293,049,712 yuan and net income of 449,025,922 yuan. For a real ambiguous request, state the interpretation or ask which year the user means.
- **C–G** · Both arms matched the inclusive and exclusive leap-day cases, February, Q4 and the full year. The respective totals were 184, 119, 144, 199 and 531 yuan.
- **H** · Both arms summed 161 yuan for Dec 31 in UTC+08:00, including a payment half a second before midnight. The revised arm's draft contained the right total. The verifier read the offset and clock as unsupported numbers. Only the fallback finding retained the amount. A subsequent [offline fix](../../tests/unit/test_v2_report_scope.py) preserved the original sentence on replay. The scores above are frozen before that fix.

A single pair per prompt cannot establish a reliable gain. In particular, this run did not reproduce the historical exclusive cutoff.

## Offline check

Run from the repository root with Python 3.11+. No key or Docker is needed.

```sh
python reports/date-boundaries/reference.py
python reports/date-boundaries/verify.py
```

The first script sums the [financials](../../benchmark/data/corp_financials.csv), [payments](payments.csv) and [receipts](receipts.csv) independently. The second normalizes the saved date predicates and checks the presence of whole-yuan totals. It cannot assess attribution or reasoning. See the saved summaries for manual review. Each snapshot records the shared filters of the sum queries once. Financials use c01 for company, c03 for period end and c04 for publication. Other tables use c01 for the date or timestamp.

## 中文复盘

[网关联调](../JOINT-EVAL.md#中文复盘)中，模型把“截至 11 月 2 日”写成了“小于 11 月 2 日”，漏掉当天披露的三季报。本轮直连 Flash，**新旧两版日期边界均为 8/8**。这次没有复现历史错误，无法据此断言新提示消除了漏算。

| 每版各 8 次提交 | 原工具说明 | 新工具说明 |
| --- | ---: | ---: |
| 主回答或核验结论中有正确合计 | 6/8 | 8/8 |
| 仅看主回答 | 6/8 | 7/8 |
| 模型请求 | 17 | 16 |

- **财报两轮**　“2025 年披露”可能包括 2024 年四季报。旧版首轮列出各季明细，缺少合计。追问识别了新增的三季报，但合计包含上年四季度。新版把报告期限定在 2025 年，再按实际披露日筛选，得到参考口径下的两项合计。两轮属于同一段对话，口径会沿用。
- **闰日、整月、整季、整年**　另外五题两版均正确。
- **北京时间跨年**　两版都算出 161 元。新版草稿写明了时区和起止时刻，核验程序将时刻误当成待核对的数字，导致主回答被替换。核验结论保留了金额。事后增加了仅看主回答的统计，并用同一草稿完成离线修复验证，实测成绩按修复前记录保留。

按项目单价估算 33 次请求合计 0.0373899 美元，未计缓存折扣。以上只检查日期边界和目标合计，每题每版只跑一次，不能推断整体准确率提升。
