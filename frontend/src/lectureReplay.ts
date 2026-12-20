import type { InvestigationReport } from './types.ts';

// Synthetic planetarium evaluation, Q3. Frozen V2 report, without backend-only step metadata.
export const lectureReplay: InvestigationReport = {
  "agent_loop": true,
  "review_status": "passed",
  "goal": "有人说 2026 年 10 月天文馆流动讲座比 9 月多出的人次全靠一支队伍。只看已举办的讲座，按 attendance 求和，给出全馆和各队两个月的到场人次及变化，指出哪支队伍增量最大，并判断还有没有其他队伍也增长了。",
  "headline": "数据分析结果",
  "summary": "只看已举办的讲座、按 attendance 求和：全馆 9 月 412 人次，10 月 463 人次，增加 51 人次（+12.4%）。\n\n各队两个月到场人次及变化：\n- 海星队：132 → 233，+101（+76.5%）\n- 启明队：140 → 157，+17（+12.1%）\n- 星河队：140 → 73，−67（−47.9%）\n\n增量最大的是海星队（+101 人次）。但\"全靠一支队伍\"的说法不成立：启明队也增长了 17 人次，只是被星河队减少的 67 人次部分抵消，才使全馆净增 51 人次。也就是说，10 月比 9 月多出的人次并非只来自一支队伍，而是海星队与启明队共同增长、星河队下滑后的净结果。",
  "grounded": false,
  "summary_source": "direct",
  "hypotheses": [],
  "verification_level": "verified_dsl",
  "findings": [
    {
      "claim": "全馆已举办讲座到场人次 9 月 412、10 月 463，净增 51 人次（+12.4%）。",
      "evidence_steps": [
        3
      ]
    },
    {
      "claim": "海星队 132→233（+101），为增量最大队伍；启明队 140→157（+17）也实现增长；星河队 140→73（−67）下降。",
      "evidence_steps": [
        4
      ]
    },
    {
      "claim": "三队变化合计 +101+17−67 = +51，与全馆净增一致，说明净增由海星队与启明队共同贡献、被星河队部分抵消。",
      "evidence_steps": [
        3,
        4
      ]
    }
  ],
  "recommendations": [],
  "caveats": [
    "统计仅含 status = 已举办 的讲座，已取消的 3 条记录未计入。",
    "按 attendance 求和口径，未按讲座场次做平均。"
  ],
  "steps": [
    {
      "step_index": 1,
      "title": "按「status」分组，原始记录行数",
      "rationale": "data 使用全部记录，核对原始记录的行数结果。",
      "status": "completed",
      "route": "dsl",
      "verification_level": "verified_dsl",
      "basis_text": "筛选：无筛选；分组：status",
      "plan_sha256": "6c79513884bf94f47cb0311ac02dc1c71e6da0e9f16f898d1dccc0a6460528e3",
      "output_kind": "table",
      "metrics": [],
      "table_columns": [
        "status",
        "count"
      ],
      "table_rows": [
        {
          "status": "已举办",
          "count": 21
        },
        {
          "status": "已取消",
          "count": 3
        }
      ],
      "table_units": {
        "count": "count"
      },
      "line_chart": null,
      "top_k": null,
      "row_count": 2,
      "elapsed_ms": 564,
      "error_code": null
    },
    {
      "step_index": 2,
      "title": "按「team」分组，原始记录行数",
      "rationale": "data 使用全部记录，核对原始记录的行数结果。",
      "status": "completed",
      "route": "dsl",
      "verification_level": "verified_dsl",
      "basis_text": "筛选：无筛选；分组：team",
      "plan_sha256": "4025e039edc34be9a8c1714d4784ca4043241f624c5091173816dcd8c6861916",
      "output_kind": "table",
      "metrics": [],
      "table_columns": [
        "team",
        "count"
      ],
      "table_rows": [
        {
          "team": "海星队",
          "count": 8
        },
        {
          "team": "启明队",
          "count": 8
        },
        {
          "team": "星河队",
          "count": 8
        }
      ],
      "table_units": {
        "count": "count"
      },
      "line_chart": null,
      "top_k": null,
      "row_count": 3,
      "elapsed_ms": 518,
      "error_code": null
    },
    {
      "step_index": 3,
      "title": "按「event_date」逐月汇总，「attendance」求和",
      "rationale": "data 应用 3 个筛选条件后，核对「attendance」的求和结果。",
      "status": "completed",
      "route": "dsl",
      "verification_level": "verified_dsl",
      "basis_text": "筛选：status = \"已举办\"，event_date ≥ \"2026-09-01\"，event_date < \"2026-11-01\"；分组：month",
      "plan_sha256": "c2361f941fb76ad9bba9287a179e61392be0983b778674bb0b949fa4214c30e5",
      "output_kind": "table",
      "metrics": [],
      "table_columns": [
        "month",
        "sum"
      ],
      "table_rows": [
        {
          "month": "2026-09",
          "sum": 412
        },
        {
          "month": "2026-10",
          "sum": 463
        }
      ],
      "table_units": {},
      "line_chart": null,
      "top_k": null,
      "row_count": 2,
      "elapsed_ms": 524,
      "error_code": null
    },
    {
      "step_index": 4,
      "title": "按「event_date」逐月分「team」汇总，「attendance」求和",
      "rationale": "data 应用 3 个筛选条件后，核对「attendance」的求和结果。",
      "status": "completed",
      "route": "dsl",
      "verification_level": "verified_dsl",
      "basis_text": "筛选：status = \"已举办\"，event_date ≥ \"2026-09-01\"，event_date < \"2026-11-01\"；分组：month、team",
      "plan_sha256": "44d676a36ad4366671adebf020b3cc0da0c9a37c43a2caad689e903b241694ae",
      "output_kind": "table",
      "metrics": [],
      "table_columns": [
        "month",
        "team",
        "sum"
      ],
      "table_rows": [
        {
          "month": "2026-09",
          "team": "启明队",
          "sum": 140
        },
        {
          "month": "2026-09",
          "team": "星河队",
          "sum": 140
        },
        {
          "month": "2026-09",
          "team": "海星队",
          "sum": 132
        },
        {
          "month": "2026-10",
          "team": "启明队",
          "sum": 157
        },
        {
          "month": "2026-10",
          "team": "星河队",
          "sum": 73
        },
        {
          "month": "2026-10",
          "team": "海星队",
          "sum": 233
        }
      ],
      "table_units": {},
      "line_chart": null,
      "top_k": null,
      "row_count": 6,
      "elapsed_ms": 509,
      "error_code": null
    }
  ],
  "next_questions": [],
  "total_elapsed_ms": 8426,
  "model": "deepseek-flash",
  "rag_sources": []
};
