# DataPilot × QuotaFlow · Live integration case study

[中文复盘](#中文复盘) · [Synthetic financial statements](../benchmark/data/corp_financials.csv) · [Synthetic orders](v2/channel-sales.csv)

[Joint report and request ledger](https://github.com/Zhe-Fang/QuotaFlow/blob/main/docs/datapilot-joint-eval.md) · [Demo](https://github.com/Zhe-Fang/QuotaFlow/blob/main/docs/assets/datapilot-quotaflow-demo.gif) · [Subsequent direct Flash comparison](date-boundaries/README.md)

**All 16 gateway requests matched the ledger. One financial answer still missed an entire quarter.** This run used DeepSeek Flash through [QuotaFlow](https://github.com/Zhe-Fang/QuotaFlow) in two conversations. The five questions are separate from the [original evaluation](V2-EVALUATION.md). All business amounts below are in CNY.

## What the agent did

For company C01, count only 2025 reporting quarters disclosed **through** the cutoff. For sales, exclude refunded orders.

| Question | Observed result and independent check |
| --- | --- |
| Financials 1 · Through Nov 1, 2025 | Q1–Q2 revenue 2,728,097,617 and net income 277,507,173 matched. The tool used `published_at < 2025-11-01`. No filing fell on that day, hiding the error. |
| Financials 2 · Move the cutoff forward one day | The agent used `published_at < 2025-11-02` and reported no change. Q3 was disclosed on Nov 2. Including it gives revenue **4,293,049,712** and net income **449,025,922**. |
| Sales 1 · Monthly trend | October 2025 through March 2026 totaled 11,475,000. February peaked at 2,380,000. Both matched. |
| Sales 2 · Explain the March change | Stores −540,000, distributors −30,000 and online +80,000 add up to −490,000. The report attributed the entire decline to stores even though distributor sales also fell. Independent review missed this contradiction. |
| Sales 3 · March order statistics | Python ran in a network-isolated container. The order count (6), median (300,000) and linearly interpolated P90 (450,000) all matched the source data. |

For the date-only column, `published_at <= 2025-11-02` and `published_at < 2025-11-03` both include Nov 2. Checking the selected rows and filter alongside the final number exposes the first turn's error.

## Request accounting

| Traffic | Calls | Tenant charge (µUSD) |
| --- | ---: | ---: |
| DataPilot · financials, JSON | 6 | 5,196 |
| DataPilot · sales, JSON | 9 | 5,254 |
| Standalone gateway SSE check | 1 | 15 |
| **Total** | **16** | **10,465** |

The five questions generated **15 JSON requests**. The separate SSE request tested streaming directly at the gateway. Each request ID matched one ledger entry. QuotaFlow rounded input and output charges up separately per request at 150 and 450 µUSD per 1,000 tokens respectively. These are tenant charges. The provider invoice was outside this check.

## 中文复盘

[联合报告与逐笔对账](https://github.com/Zhe-Fang/QuotaFlow/blob/main/docs/datapilot-joint-eval.md) · [联调动图](https://github.com/Zhe-Fang/QuotaFlow/blob/main/docs/assets/datapilot-quotaflow-demo.gif) · [后续直连 Flash 对照](date-boundaries/README.md#中文复盘)

两组对话共五题，使用 DeepSeek Flash 和合成数据。**16 笔网关请求均能逐笔对账，但财报追问漏掉了一个季度。** 本次联调单独记录，原评测成绩保持不变。

- **财报第 1 题**　截至 2025 年 11 月 1 日，C01 已披露的 2025 年一、二季度营收合计 2,728,097,617 元，净利润合计 277,507,173 元。工具排除了截止日，当天恰好没有披露记录，金额仍然正确。
- **财报第 2 题**　追问把截止日推到次日。工具使用 `published_at < 2025-11-02`，报告称没有新增。当天披露的三季报应计入，营收应为 **4,293,049,712 元**，净利润应为 **449,025,922 元**。对该日期列，可用小于等于 11 月 2 日或严格小于 11 月 3 日表达同一口径。
- **销售第 1 题**　排除退款后，2025 年 10 月至 2026 年 3 月销售额合计 1,147.5 万元，峰值为 2 月的 238 万元，均与源表一致。
- **销售第 2 题**　3 月直营减少 54 万元，经销减少 3 万元，线上增加 8 万元，净减少 49 万元。模型把降幅全部归给直营，独立审查也没有指出经销渠道同样下降。
- **销售第 3 题**　断网容器中的 Python 算出 3 月未退款订单 6 笔，中位数 30 万元，线性插值 P90 为 45 万元，均与源表一致。

DataPilot 的 15 次 JSON 请求合计扣费 10,450 微美元。另有 1 次独立的网关 SSE 测试，扣费 15 微美元，与工作台的进度推送分开统计。合计 10,465 微美元为网关租户扣费，未核对模型供应商账单。
