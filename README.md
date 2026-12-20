<div align="center">

# DataPilot

**Ask questions about business and financial spreadsheets. Follow each finding back to the calculation.**

[![CI](https://github.com/Zhe-Fang/DataPilot/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/Zhe-Fang/DataPilot/actions/workflows/ci.yml)
[![Python](https://img.shields.io/badge/Python-3.11%2B-3776AB?logo=python&logoColor=white)](pyproject.toml)
[![React](https://img.shields.io/badge/React-19-087EA4?logo=react&logoColor=white)](frontend/package.json)
[![Docker](https://img.shields.io/badge/Docker-Network%20off-1868DB?logo=docker&logoColor=white)](docker/sandbox/Dockerfile)
[![MIT](https://img.shields.io/badge/License-MIT-326A5A)](LICENSE)

**English**　·　[简体中文](README.zh-CN.md)　·　[Quick start](#quick-start)　·　[Evaluation](reports/V2-EVALUATION.md)　·　[Architecture](#system-architecture)

</div>

## “What about the East region?”

A user saves *Qinghe* (青禾值) as the sum of non-refunded sales. In a new session, the agent applies that definition to a fresh upload and gets **CNY 60**. Then the user asks about East.

The first query for `东区` matches **zero rows**. The agent groups the data by region, finds the labels `东` and `西`, and retries with `东` while keeping the refund filter. Step 3 shows **CNY 20 across three rows**.

[![Live Flash session showing how the agent recovers from an empty result](assets/showcase/agent-live.gif)](assets/showcase/agent-live.mp4)

**[Full recording · 1 min 42 s](assets/showcase/agent-live.mp4)** · [Inspect the filters](assets/showcase/live-memory.png) · [Python results](assets/showcase/live-python.png) · [Try the CSV](reports/v2/orders.csv)

<sub>The GIF shows the follow-up at 1.5× speed. The real-time video uses DeepSeek Flash and synthetic orders. At 01:16 the agent retrieves business definitions, runs Python in a network-isolated container and submits its report for independent review. The three orders total CNY 0, 20 and 40 respectively, giving a 90th percentile of CNY 36 by linear interpolation.</sub>

## Trace a finding back to the data

**How could one team gain 101 attendees when overall attendance rose by only 51?** Two teams gained 101 and 17 attendees. The third lost 67. In Q3, open step 4 to inspect the six team-month rows. They explain the change in totals, but cannot establish why people attended.

[![Attendance changes by team in the interactive replay](reports/v2/preview.png)](reports/v2/index.html)

**Try it without installing anything.** Open the [six-case replay](reports/v2/index.html), click **Download raw file** on GitHub, then open the HTML file in a browser. No API key is needed. Q2 shows a citation that remained incomplete after review. Q5 shows a correct average paired with a misleading note.

## Evaluation

These experiments used DeepSeek Flash on synthetic tables. Questions, grading criteria and independent reference answers were fixed before each run. Each row measures a different outcome.

| Question | Observed outcome | Evidence |
| --- | --- | --- |
| Was the entire answer correct and supported? | **9/12** new tasks passed in full across 14 submissions, including two follow-ups. Three reports contained unsupported statements or incorrect citations. | [Task grades](reports/V2-EVALUATION.md) |
| Did a separate review help? | **4/6** additional reports passed both before and after review. One revision removed an unsupported inference but left an incomplete citation. Review and revision added 0.8 s per task on average. Review remains opt-in. | [Drafts and revisions](reports/v2/results.json) |
| Did the agent handle changing definitions? | In a V2.1 conversation, all six target calculations were correct. Three summaries were suppressed and two of three clarification requests were handled correctly. **5/9** turns delivered the requested main answer. | [Reproduction and limitations](reports/V2.1-MEMORY.md) |

[Verify the saved evaluation](reports/v2/README.md) · [Earlier tool-calling experiments](reports/LIVE-EVAL-REPORT.md) · [Fixed-planner regression spec](benchmark/EVAL-SPEC.md)

## System architecture

```mermaid
flowchart TD
    UI["React workbench"] <-->|HTTP / SSE| API["FastAPI session runtime"]
    DB[("SQLite · versions and definitions")] --> API
    API --> LOOP["Agent loop · 7 decisions, 12 computation steps"]
    LOOP <-->|Tool calls and results| LLM["OpenAI-compatible model"]
    LOOP --> DSL["Restricted DSL"]
    LOOP -->|Per-run approval| PY["Generated Python"]
    DSL --> BOX["Network-isolated Docker container"]
    PY --> BOX
    BOX --> CHECK["Check schemas, constraints and provenance"]
    CHECK -->|Tool results| LOOP
    LOOP --> OUT["Clarification or report with step references"]
    OUT --> API
```

| Component | Design choice |
| --- | --- |
| [Tool orchestration](src/agent_app/v2/loop.py) | Deduplicate and batch independent reads. Let the model choose dependent queries once results arrive. Common aggregations use the DSL. Generated Python requires explicit approval. |
| [Follow-up context](src/agent_app/v2/context.py) | Fit up to six consecutive turns from the same input snapshot into a size budget. Stop at table or version changes. Compact older tables by column order while preserving the latest batch and step IDs. |
| [Saved definitions](src/agent_app/semantic/business_rules.py) | Save a named metric under 业务口径 → 偏好记忆. Single-table questions retrieve up to four named definitions by filename, sheet, column layout, import settings and any custom table ID. Edit, rebind or delete them across sessions without rewriting old reports. |
| [Evidence](src/agent_app/interactive/investigator.py) | Match results to tool call IDs and preserve original step numbers. Cross-turn comparisons require a fresh baseline query. Verified calculations can still lead to unsupported inferences. |
| [Financial data](src/agent_app/dsl/validator.py) | Lock identifiers as text to preserve leading zeros. Point-in-time joins use the disclosure date to exclude filings that were unavailable at the analysis cutoff. |
| [Execution boundary](docker/sandbox/Dockerfile) | Parse tables and execute calculations in a pinned image with a non-root user, read-only root filesystem and resource limits. If you connect a remote model, questions, column metadata, matched definitions and tool outputs may reach that provider. |

<details>
<summary>Workbench screenshots and the earlier Excel walkthrough</summary>

**Import the first file and save a definition.** The first amount changes from 112 to 12 in the next session.

![First version of the synthetic orders](assets/showcase/live-import.png)

**Check step 3 against the saved definition.** Both filters appear above the sum.

![Saved definition and the East region calculation](assets/showcase/live-memory.png)

**Allow Python for one request.** This question combines dictionary retrieval, code execution and independent review.

![One-time Python permission and optional features](assets/showcase/live-controls.png)
![Median, P90 and order count](assets/showcase/live-python.png)

**Inspect the session.** The dashboard counts completed runs. See the evaluation below for answer quality.

![Three submissions and eleven Flash calls](assets/showcase/live-metrics.png)

[Earlier Excel walkthrough](assets/showcase/demo-walkthrough.mp4) · [Chart and evidence](assets/showcase/interactive-chart-evidence.png)

</details>

## Quick Start

### Prerequisites
- **Python 3.11+** and [`uv`](https://docs.astral.sh/uv/)
- **Node.js 22.6+** for the workbench and frontend tests
- **Docker Desktop** (Linux container mode)

### 1. Clone and install dependencies
> **Windows note**: As a sandbox security boundary (`src/agent_app/sandbox/policy.py`), bind-mounting paths under `C:\Users\...` is prohibited. On Windows, clone into a non-Users directory such as `D:\work\DataPilot` or `C:\work\DataPilot`.

```bash
# macOS / Linux / Git Bash
git clone https://github.com/Zhe-Fang/DataPilot.git
cd DataPilot
uv sync --dev
cd frontend
npm ci
cd ..
```
```powershell
# Windows PowerShell 5.1 / 7 (run outside C:\Users\)
New-Item -ItemType Directory -Path D:\work -Force
Set-Location D:\work
git clone https://github.com/Zhe-Fang/DataPilot.git
Set-Location DataPilot
uv sync --dev
Set-Location frontend
npm ci
Set-Location ..
```

### 2. Build and lock the sandbox Docker image
```bash
docker build -f docker/sandbox/Dockerfile -t agent-sandbox:m1 .
```
Update `docker/sandbox/image-lock.json` to match your local image digest:
```bash
# macOS / Linux / Git Bash
IMAGE_ID="$(docker image inspect --format '{{.Id}}' agent-sandbox:m1)"
printf '{"image": "agent-sandbox:m1", "image_id": "%s"}' "$IMAGE_ID" > docker/sandbox/image-lock.json
```
```powershell
# PowerShell (Windows, writes UTF-8 without BOM; smoke.py also accepts UTF-8 BOM)
$id = docker image inspect --format "{{.Id}}" agent-sandbox:m1
$json = "{`"image`": `"agent-sandbox:m1`", `"image_id`": `"$id`"}"
[System.IO.File]::WriteAllText((Resolve-Path docker/sandbox/image-lock.json), $json, [System.Text.UTF8Encoding]::new($false))
```

### 3. Run offline without a key
Start the backend with process env `AGENT_LLM_ENABLED=false` (terminal 1):
```bash
# macOS / Linux / Git Bash
AGENT_LLM_ENABLED=false uv run python -m agent_app.cli serve --host 127.0.0.1 --port 8000
```
```powershell
# PowerShell (Windows)
$env:AGENT_LLM_ENABLED = "false"
uv run python -m agent_app.cli serve --host 127.0.0.1 --port 8000
```
Start the frontend workbench (terminal 2):
```bash
cd frontend
npm run dev
```
Open `http://127.0.0.1:5173`. Offline mode requires **no API key** and supports full sandboxed upload/preview, deterministic scenarios, Route B approval demos, interactive charts, and published-result evidence inspection.

### 4. (Optional) Enable a live OpenAI-compatible LLM
Stop the offline backend first, copy [`.env.example`](.env.example) to `.env`, set `AGENT_LLM_ENABLED=true`, and configure your provider (DeepSeek, Qwen/DashScope, OpenAI, or local Ollama; remote billed models without built-in pricing **must set both** `AGENT_LLM_INPUT_PRICE_PER_1M_USD` and `AGENT_LLM_OUTPUT_PRICE_PER_1M_USD`):
```dotenv
AGENT_LLM_ENABLED=true
AGENT_LLM_BASE_URL=https://api.deepseek.com/v1
AGENT_LLM_API_KEY=your-api-key
AGENT_LLM_MODEL=deepseek-flash
AGENT_LLM_USE_TOOL_CALLING=true
```
If you ran Step 3 in the same PowerShell terminal, clear the session override before restarting the backend:
```powershell
Remove-Item Env:AGENT_LLM_ENABLED -ErrorAction SilentlyContinue
uv run python -m agent_app.cli serve --host 127.0.0.1 --port 8000
```
> `.env` is gitignored. Setting `AGENT_LLM_ENABLED=false` in the **process environment** skips opening `.env` completely (0 file-open attempts); if `AGENT_LLM_ENABLED=false` is only written inside `.env`, the loader reads `.env` once to inspect that flag and then stays offline.

After enabling a model, select **Agent Loop** in the workbench. Offline mode can open the saved lecture replay but cannot generate new model decisions. Follow the [orders example](reports/V2.1-MEMORY.md) to try the demo with a model.

## Verification and development

[CI](.github/workflows/ci.yml) covers offline unit tests, configuration isolation, frontend tests and build, Docker integration and a 24-task fixed-planner regression. The fixed planner tests the execution path. [Model evaluations](reports/V2-EVALUATION.md) measure live decisions separately.

```bash
uv run python reports/v2/verify.py
cd frontend
npm test
npm run build
```

<details>
<summary>Backend tests, Docker benchmark and MCP commands</summary>

```bash
# Unit test suite (offline, no Docker needed)
AGENT_LLM_ENABLED=false uv run pytest tests/unit/ -q

# Live Docker sandbox security & Route B integration gates (19 tests)
uv run pytest tests/integration/test_docker_profile.py tests/integration/test_docker_sandbox_smoke.py tests/integration/test_m3_route_b_docker.py -q

# Live 24-task M3 Docker benchmark (offline fixed-planner regression)
uv run python -m agent_app.cli eval-m3 --output-dir tmp/eval-m3-run

# Standalone MCP stdio server (for Claude Desktop / Cursor / Windsurf)
uv run python -m agent_app.api.mcp_stdio

# Optional: mount extended 7-tool /mcp/agent alongside default /mcp when serving
uv run python -m agent_app.cli serve --host 127.0.0.1 --port 8000 --enable-extended-mcp
```

</details>

<details>
<summary>Repository layout and execution constraints</summary>

```text
.
├── .github/workflows/ci.yml        # 3-job CI: unit tests + .env guard, frontend build, Docker sandbox + 24-task eval
├── assets/showcase/                # Workbench screenshots & end-to-end walkthrough GIF
├── benchmark/                      # 24-task financial/retail benchmark & evaluator (read-only)
├── docker/sandbox/                 # Locked Python 3.13 sandbox Dockerfile, entrypoint, SHA-256 image lock
├── frontend/                       # React 19 + TypeScript + Vite workbench (ImportPreview, Multi-Chart SVG, MetricsDrawer/Observability, ReportCard)
├── reports/                        # Live model evaluations and v2/ offline replay, inputs and verifier
├── scripts/                        # Live evaluation runners (eval_interactive_agent.py, live_eval_m3.py, analyze_live_eval.py)
├── src/agent_app/
│   ├── api/                        # FastAPI routes, SSE streaming, publications, uploads, FastMCP (/mcp, /mcp/agent, mcp_stdio)
│   ├── dsl/                        # Deterministic planner & profile-aware schema validator (incl. date_trunc)
│   ├── evals/                      # Self-contained live-LLM interactive agent eval suite & scorecard renderer
│   ├── graph/                      # LangGraph state machine (PROFILE → PLAN → EXEC → VERIFY → SYNTHESIZE) & JSONL traces
│   ├── interactive/                # Session runtime, Phase 2 hybrid investigator, option locks, clarification/approval interrupts
│   ├── llm/                        # OpenAI-compatible client, Tool Calling adapters, planner, Route B codegen, post-publish narrator
│   ├── observability.py            # Prompt Cache hit rate, P50/P95 latency, token/cost & failure telemetry aggregator
│   ├── rag/                        # Local Chroma definition lookup with provenance
│   ├── runtime_core/               # Pure-stdlib tabular parser, profiler (v2), and DSL execution engine (incl. date_trunc)
│   ├── sandbox/                    # Docker policy enforcement, container executor, output collector, smoke gates
│   ├── semantic/                   # Lightweight Semantic Layer (session metrics, preset packs) & cross-session preferences
│   ├── storage/                    # SQLite store, immutable versioned intake, content-addressed snapshots
│   ├── synthesize/                 # Zero-LLM answer synthesizer & audited Markdown/HTML executive brief exporter
│   ├── v2/                         # Decision loop, tools, review and revision
│   └── verify/                     # Independent verifier, source row-key auditor, atomic two-stage publisher
└── tests/
    ├── unit/                       # Fast offline unit tests
    └── integration/                # Live Docker security, Route B, and M1–M3 benchmark gates
```

---

## Hard Engineering Invariants

1. **Zero host `.xlsx` parsing**: every Excel read happens inside `agent-sandbox:m1` with strict memory/CPU/PID/filesystem quotas.
2. **Pure-stdlib `runtime_core`**: `src/agent_app/runtime_core/` has zero third-party imports (audit PNG rendering via `matplotlib` is isolated in `docker/sandbox/entrypoint.py`).
3. **Immutable dataset versions & Route A deterministic replay**: under default `auto_profile=true`, dataset option changes atomically publish `v+1` only after sandbox profiling succeeds; historical runs always bind to their original frozen snapshot and profile version (`v2`). Route A replays the audited DSL plan deterministically; Route B reruns regenerate sandbox Python for reproducibility checks under `sandbox_audited`.
4. **Strict publish boundary**: `SYNTHESIZE` performs zero LLM calls; no candidate table or chart is published until independent verification passes.

</details>

[Architecture research](01-oss-architecture-benchmark.md) · [Original RFC](02-my-agent-rfc.md) · [MIT license](LICENSE)
