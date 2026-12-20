<div align="center">

# DataPilot

**用自然语言分析业务和财务表格，点开结论就能检查计算步骤。**

[![CI](https://github.com/Zhe-Fang/DataPilot/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/Zhe-Fang/DataPilot/actions/workflows/ci.yml)
[![Python](https://img.shields.io/badge/Python-3.11%2B-3776AB?logo=python&logoColor=white)](pyproject.toml)
[![React](https://img.shields.io/badge/React-19-087EA4?logo=react&logoColor=white)](frontend/package.json)
[![Docker](https://img.shields.io/badge/Docker-断网执行-1868DB?logo=docker&logoColor=white)](docker/sandbox/Dockerfile)
[![MIT](https://img.shields.io/badge/License-MIT-326A5A)](LICENSE)

[English](README.md)　·　**简体中文**　·　[快速开始](#快速开始)　·　[评测报告](reports/V2-EVALUATION.md)　·　[系统架构](#系统架构)

</div>

## “那只看东区呢？”

用户把“青禾值”定义为未退款订单的金额合计。换个会话，上传新一期订单，Agent 沿用这个口径，算出全部地区合计 **60 元**。接着，用户只问了一句“那只看东区呢？”

第一次按“东区”筛选，**一行也没查到**。Agent 于是按地区分组，发现表里写的是“东”和“西”。它改用“东”重新查询，保留未退款条件，得到 **3 条明细，共 20 元**。点开步骤 3 就能核对两个筛选条件。

[![真实 Flash 追问实录，从空结果到查明地区取值并重新计算](assets/showcase/agent-live.gif)](assets/showcase/agent-live.mp4)

**[完整实录 · 1 分 42 秒](assets/showcase/agent-live.mp4)** · [核对筛选条件](assets/showcase/live-memory.png) · [查看 Python 结果](assets/showcase/live-python.png) · [下载示例订单](reports/v2/orders.csv)

<sub>动图以 1.5 倍速展示追问片段。完整视频保留原速，使用合成订单，现场调用 DeepSeek Flash。从 01:16 开始，可以看到业务词典检索、断网容器中的 Python 计算和独立审查。按订单汇总后，三笔金额分别为 0、20、40 元，线性插值得到 P90 为 36 元。</sub>

## 从一个数字查到原始证据

**全馆人次只增加 51，海星队为什么能增加 101？** 海星队增加 101，启明队增加 17，星河队减少 67。打开回放的 Q3，点「步骤 4」，就能检查三个队、两个月的六行数据。这些数据能解释增量来自哪里，无法说明观众为什么到场。

[![天文馆讲座人次分解，点击查看回放文件](reports/v2/preview.png)](reports/v2/index.html)

**免安装体验**　打开 [六题回放文件](reports/v2/index.html)，点击 GitHub 的 **Download raw file**，在浏览器打开下载的 HTML。无需密钥。Q2 展示修订后仍不完整的引用，Q5 展示正确均值旁边的错误附注。

## 评测结果

在合成业务表上调用 DeepSeek Flash。首测前固定题目、评分规则和独立参考答案。下表每行回答不同的问题，不能合并成一个准确率。

| 问题 | 实际结果 | 如何核对 |
| --- | --- | --- |
| 能否交付完整答案？ | **9/12** 个新任务完整通过。共提交 14 次，含两组追问。另 3 题的附加说明或引用有误。 | [逐题评分](reports/V2-EVALUATION.md) |
| 加一轮独立审查有用吗？ | 另 6 题审查前后均为 **4/6**。一次修订纠正了推断，引用仍有缺漏。平均每题多约 0.8 秒，默认关闭。 | [初稿与修订结果](reports/v2/results.json) |
| 连续追问能否沿用正确口径？ | V2.1 的 9 轮连续对话中，6 个计算目标均算对，3 份总结被误拦，3 次应澄清时有 2 次正确澄清。主回答完整交付 **5/9**。 | [复现步骤与修复边界](reports/V2.1-MEMORY.md) |

[离线核对评测快照](reports/v2/README.md) · [历史 Tool Calling 对照](reports/LIVE-EVAL-REPORT.md) · [固定规划器回归规范](benchmark/EVAL-SPEC.md)

## 系统架构

```mermaid
flowchart TD
    UI["React 工作台 · 上传与追问"] <-->|HTTP / SSE| API["FastAPI 会话运行时"]
    DB[("SQLite · 数据版本与业务口径")] --> API
    API --> LOOP["Agent Loop · 最多 7 轮决策、12 步计算"]
    LOOP <-->|工具选择与结果| LLM["兼容 OpenAI 的模型"]
    LOOP --> DSL["受限 DSL 汇总"]
    LOOP -->|单次授权| PY["模型生成 Python"]
    DSL --> BOX["断网 Docker · 限制资源"]
    PY --> BOX
    BOX --> CHECK["检查结果结构、计算约束与来源"]
    CHECK -->|返回工具结果| LOOP
    LOOP --> OUT["澄清或带步骤引用的报告"]
    OUT --> API
```

| 设计 | 关键取舍 |
| --- | --- |
| [工具调度](src/agent_app/v2/loop.py) | 独立只读查询去重、分批执行。需要前一步结果才能决定的查询留到下一轮。常用聚合走 DSL，生成 Python 需要单独授权。 |
| [追问上下文](src/agent_app/v2/context.py) | 按大小保留同一数据快照下最近最多 6 轮连续问答。切表或版本变化就截断。旧表格可按列顺序压缩，最新一批结果与步骤编号保留。 |
| [业务口径记忆](src/agent_app/semantic/business_rules.py) | 在「业务口径 → 偏好记忆」手动保存。单表追问按名称最多匹配 4 条。匹配文件名、工作表、字段结构、导入设置和手动指定的表 ID。工作区内可编辑、改绑或删除，旧报告保留。 |
| [计算与引用](src/agent_app/interactive/investigator.py) | 用调用 ID 关联请求与结果，保留原步骤号。跨轮比较需要重新查对照值。核验计算步骤不能保证自然语言推断正确。 |
| [财务数据](src/agent_app/dsl/validator.py) | 标识列可按文本锁定，保留前导零。时点分析按实际披露日限制可见信息，不能用报告期末替代披露日。 |
| [执行边界](docker/sandbox/Dockerfile) | 表格解析与计算使用锁定镜像、非 root 用户、只读根文件系统和资源限额。开启远程模型后，问题、字段、命中的定义和工具结果可能发给模型服务商。 |

<details>
<summary>展开查看本次实录截图和早期 Excel 演示</summary>

**导入旧表，保存口径。** 旧表首行金额为 112 元，新会话上传的表里改成了 12 元。

![合成订单的首次导入预览](assets/showcase/live-import.png)

**对照保存的口径检查步骤 3。** 求和结果上方能看到地区和退款状态两个条件。

![右侧为保存的口径，左侧为东区汇总依据](assets/showcase/live-memory.png)

**只为这一次提问授权 Python。** 同时开启业务词典和深度审查，展开计算步骤可核对三个结果。

![单次 Python 授权与可选功能](assets/showcase/live-controls.png)
![中位数、P90 和订单数](assets/showcase/live-python.png)

**查看本次会话的用量。** 面板中的运行成功率统计任务是否执行完成，回答质量另见下方评测。

![三次提交共调用 Flash 十一次](assets/showcase/live-metrics.png)

[早期 Excel 完整演示](assets/showcase/demo-walkthrough.mp4) · [图表与对应证据](assets/showcase/interactive-chart-evidence.png)

</details>

## 快速开始

### 环境要求
- **Python 3.11+** 与 [`uv`](https://docs.astral.sh/uv/)
- **Node.js 22.6+**（工作台和前端单测）
- **Docker Desktop**（Linux 容器模式）

### 1. 克隆仓库并安装依赖
> **Windows 注意**：出于沙箱安全边界（`src/agent_app/sandbox/policy.py`），系统禁止绑定挂载 `C:\Users\...` 下的目录。在 Windows 上请将仓库克隆到非 `Users` 路径，例如 `D:\work\DataPilot` 或 `C:\work\DataPilot`。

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
# Windows PowerShell 5.1 / 7（请在非 C:\Users\ 目录下执行）
New-Item -ItemType Directory -Path D:\work -Force
Set-Location D:\work
git clone https://github.com/Zhe-Fang/DataPilot.git
Set-Location DataPilot
uv sync --dev
Set-Location frontend
npm ci
Set-Location ..
```

### 2. 构建并锁定沙箱镜像
```bash
docker build -f docker/sandbox/Dockerfile -t agent-sandbox:m1 .
```
将本地镜像摘要写入 `docker/sandbox/image-lock.json`：
```bash
# macOS / Linux / Git Bash
IMAGE_ID="$(docker image inspect --format '{{.Id}}' agent-sandbox:m1)"
printf '{"image": "agent-sandbox:m1", "image_id": "%s"}' "$IMAGE_ID" > docker/sandbox/image-lock.json
```
```powershell
# PowerShell（Windows，写入无 BOM UTF-8；smoke.py 同时也兼容 UTF-8 BOM）
$id = docker image inspect --format "{{.Id}}" agent-sandbox:m1
$json = "{`"image`": `"agent-sandbox:m1`", `"image_id`": `"$id`"}"
[System.IO.File]::WriteAllText((Resolve-Path docker/sandbox/image-lock.json), $json, [System.Text.UTF8Encoding]::new($false))
```

### 3. 离线启动，无需密钥
在进程环境显式关闭实时 LLM 并启动后端（终端 1）：
```bash
# macOS / Linux / Git Bash
AGENT_LLM_ENABLED=false uv run python -m agent_app.cli serve --host 127.0.0.1 --port 8000
```
```powershell
# PowerShell (Windows)
$env:AGENT_LLM_ENABLED = "false"
uv run python -m agent_app.cli serve --host 127.0.0.1 --port 8000
```
启动前端工作台（终端 2）：
```bash
cd frontend
npm run dev
```
浏览器打开 `http://127.0.0.1:5173`。离线模式**无需配置任何 API Key**，即可体验完整沙箱上传预览、内置确定性演示、Route B 授权审批、交互式图表与已发布结果证据抽屉。

### 4. （可选）接入实时 OpenAI 兼容大模型
先停止离线后端，复制 [`.env.example`](.env.example) 为 `.env`，将 `AGENT_LLM_ENABLED` 设为 `true` 并填入模型配置（支持 DeepSeek、通义千问、OpenAI 或本地 Ollama；接入未内置价格的远程计费模型时**必须同时设置** `AGENT_LLM_INPUT_PRICE_PER_1M_USD` 与 `AGENT_LLM_OUTPUT_PRICE_PER_1M_USD`）：
```dotenv
AGENT_LLM_ENABLED=true
AGENT_LLM_BASE_URL=https://api.deepseek.com/v1
AGENT_LLM_API_KEY=your-api-key
AGENT_LLM_MODEL=deepseek-flash
AGENT_LLM_USE_TOOL_CALLING=true
```
如果在同一个 PowerShell 终端里执行过第 3 步，重启后端前请先清除进程环境变量：
```powershell
Remove-Item Env:AGENT_LLM_ENABLED -ErrorAction SilentlyContinue
uv run python -m agent_app.cli serve --host 127.0.0.1 --port 8000
```
> `.env` 已被 `.gitignore` 忽略。在**进程环境**显式设置 `AGENT_LLM_ENABLED=false` 时程序会直接跳过 `.env`（0 次文件打开）；若仅在 `.env` 文件内写入 `AGENT_LLM_ENABLED=false`，程序仍会先读取 `.env` 以检查该开关，随后保持离线模式运行。

开启模型后，在工作台勾选「Agent Loop」。普通离线模式可以打开内置讲座回放，无法生成新的模型决策。若要复现首页案例，请按[订单示例](reports/V2.1-MEMORY.md)保存口径并提问。

## 验证与开发

[CI](.github/workflows/ci.yml) 覆盖离线单测、模型关闭时的配置隔离、前端测试与构建、Docker 集成和 24 题固定规划器回归。固定规划器检查执行链路，真实模型的表现见[独立评测](reports/V2-EVALUATION.md)。

```bash
uv run python reports/v2/verify.py
cd frontend
npm test
npm run build
```

<details>
<summary>后端测试、Docker 基准与 MCP 服务命令</summary>

```bash
# 离线单元测试（无需启动 Docker）
AGENT_LLM_ENABLED=false uv run pytest tests/unit/ -q

# 真实 Docker 沙箱安全与 Route B 集成测试（19 项）
uv run pytest tests/integration/test_docker_profile.py tests/integration/test_docker_sandbox_smoke.py tests/integration/test_m3_route_b_docker.py -q

# 运行 24 题 M3 Docker 基准评测（离线固定规划器回归）
uv run python -m agent_app.cli eval-m3 --output-dir tmp/eval-m3-run

# 启动独立 MCP stdio 服务（可接入 Claude Desktop / Cursor / Windsurf）
uv run python -m agent_app.api.mcp_stdio

# 可选：启动服务时同时挂载 7 工具扩展端点 /mcp/agent（默认 /mcp 保留 RFC 3 工具）
uv run python -m agent_app.cli serve --host 127.0.0.1 --port 8000 --enable-extended-mcp
```

</details>

<details>
<summary>仓库结构与运行约束</summary>

```text
.
├── .github/workflows/ci.yml        # 三作业 CI：单测与 .env 隔离、前端构建、Docker 安全与 24 题基准
├── assets/showcase/                # 工作台高清截图与端到端演示动图
├── benchmark/                      # 24 题商业/财务基准数据与评测器（只读红线）
├── docker/sandbox/                 # 锁定版 Python 3.13 沙箱镜像、入口脚本与 SHA-256 镜像锁
├── frontend/                       # React 19 + TypeScript + Vite 工作台（导入预览、多图表、语义/偏好、运行观测）
├── reports/                        # 真实模型评测与 v2/ 离线回放、合成表和复核脚本
├── scripts/                        # Live 评测脚本（eval_interactive_agent.py、live_eval_m3.py、analyze_live_eval.py）
├── src/agent_app/
│   ├── api/                        # FastAPI 路由、SSE 推送、产物发布、上传校验、FastMCP（/mcp、/mcp/agent、mcp_stdio）
│   ├── dsl/                        # 确定性规划器与基于冻结画像的校验器（含 date_trunc）
│   ├── evals/                      # 独立 Live-LLM 交互评测套件与 Scorecard 渲染器
│   ├── graph/                      # LangGraph 状态机（PROFILE → PLAN → EXEC → VERIFY → SYNTHESIZE）与 Trace
│   ├── interactive/                # 会话运行时、Phase 2 混合多步归因、并发锁、澄清/审批中断机制
│   ├── llm/                        # OpenAI 兼容客户端、Tool Calling 适配、规划器、Route B 代码生成与发布后解读
│   ├── observability.py            # Prompt Cache 命中率、P50/P95 延迟、Token/费用与失败分类聚合器
│   ├── rag/                        # 本地 Chroma 指标口径检索与溯源
│   ├── runtime_core/               # 纯标准库表格解析、画像（v2）与 DSL 执行引擎（含 date_trunc）
│   ├── sandbox/                    # Docker 安全策略检查、容器执行器、产物收集与冒烟闸门
│   ├── semantic/                   # 轻量业务语义层（会话指标口径、预设包）与跨会话偏好记忆
│   ├── storage/                    # SQLite 状态库、不可变版本摄取与内容寻址快照
│   ├── synthesize/                 # 零 LLM 结果汇总器与可审计 Markdown/HTML 简报导出器
│   ├── v2/                         # 决策循环、工具、审查和局部修订
│   └── verify/                     # 独立核验器、源表行键审计与原子两阶段发布器
└── tests/
    ├── unit/                       # 快速离线单元测试
    └── integration/                # 真实 Docker 安全、Route B 与 M1–M3 基准门禁测试
```

---

## 核心工程红线

1. **宿主机零 `.xlsx` 解析**：所有 Excel 读取均在具备严格 CPU/内存/PIDs/文件系统配额的 `agent-sandbox:m1` 内完成。
2. **纯标准库 `runtime_core`**：`src/agent_app/runtime_core/` 零第三方依赖（审计 PNG 的 `matplotlib` 渲染隔离在 `docker/sandbox/entrypoint.py`）。
3. **不可变版本与 Route A 确定性回放**：在默认 `auto_profile=true` 下，数据集选项更新须先通过沙箱画像验证再原子发布 `v+1`，历史报告严格绑定原始快照与 `v2` 画像版本；Route A 支持确定性计划重放，Route B 重跑会重新生成沙箱脚本以核验可复现性并维持 `sandbox_audited` 级别。
4. **严格发布边界**：`SYNTHESIZE` 阶段零模型调用，任何候选表格或图表未通过独立核验均不得对外发布。

</details>

[架构调研](01-oss-architecture-benchmark.md) · [早期设计 RFC](02-my-agent-rfc.md) · [MIT 许可证](LICENSE)
