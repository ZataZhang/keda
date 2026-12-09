# PRD: 独立工作流、通用命令节点与本地任务管理

- GitHub Issue: https://github.com/ZataZhang/keda/issues/555

> 🚦 **交付前置**：无阻塞前置依赖（`none`）。
> ⏳ **验收状态**：未开始实施。请先在 Part A 确认 §1 解读与 §2 决策。

Part A 供需求方审阅行为与选择。Part B 供执行器实施。§1 与 §2 的确认框属于用户，确认后即可进入实施。

## Feature Overview (功能一览)

本节投影自 §10 Functional Requirements。行为验收以 §1 样例和 §7.6 为准。

- **从零创建工作流**（FR-1）支持直接新建自定义工作流定义，不再强制从 `delivery` / `discussion` 内置模板复制。
- **通用命令与 Agent 节点**（FR-2）新增 `tool.command` 通用本地命令节点，并让 `agent.lifecycle` 支持脱离 GitHub Issue 独立运行，承接 `ffmpeg`、渲染脚本、生图/生视频/TTS CLI 等视频制作步骤。
- **脱离 GitHub Issue 独立运行**（FR-3）支持通过 `kc workflow run <workflow_id> --input ...` 直接发起本地持久化的工作流运行（`issue_number` 可为空），不强依赖代码仓 Issue、worktree 或 PR。
- **本地任务管理与通用人工等待响应**（FR-4）提供 `kc workflow runs` / `run-show` / `respond` 及对应 HTTP API，以无 UI 耦合的通用契约管理本地工作流任务、查询产物路径并提交人工响应（通过或带意见返工），便于上层 CLI、Console 或未来数字员工对话框统一接入；Console 保持只读兼容无 Issue 运行。
- **保持既有研发交付链兼容**（FR-5）现有 `delivery` / `discussion` 模板、GitHub Issue 绑定运行与 SQLite 历史记录继续正常工作，零破坏升级。

---

# Part A · 人审层 (Review Layer)

## 1. Introduction & Goals

### Problem Statement

当前 `kc workflow` 虽然已支持可配置节点与持久恢复（已归档 [P1-FEAT-20261126-214529-configurable-durable-workflows.md](../archive/P1-FEAT-20261126-214529-configurable-durable-workflows.md)），但仍被三个硬耦合限制在 GitHub 研发交付场景内：

1. `kc workflow create` 强制 `--from <builtin>`，`kc workflow apply` 强制 `--expected-revision`，无法从零新建自定义工作流；
2. 已注册的 12 个工具能力全部绑定 GitHub Issue / PR / CI / Verifier，缺少可执行本地命令（如 `ffmpeg`、渲染/配音脚本）的通用工具节点；
3. `WorkflowRun.issue_number` 与 SQLite `workflow_runs.issue_number` 均为必填非空整数，无法脱离 GitHub Issue 独立启动和管理非代码任务（如视频生成与剪辑）。

用户希望新建一条面向**视频生成与剪辑**的自定义工作流，同时保留清晰的任务管理、产物追踪和人工审片返工能力，而无需为每条视频去代码仓建 GitHub Issue 或开 PR。

### 为什么不全部交给 Agent 直接调用 CLI（适用边界）

一次性或探索性任务直接由 Agent 自行调用 CLI 更简单；将确定性步骤拆为 `tool.command` 并纳入 `kc workflow` 的核心价值在于以下四类场景：

1. **省 Token 与确定性**：`ffmpeg` 合成、转码、压字幕、渲染等固定步骤拆为 `tool.command` 后，零 LLM Token 消耗且每次参数行为一致，避免模型自由发挥或遗漏参数。
2. **断点续跑与局部返工**：长耗时生成/渲染或跨时段人工审片时，workflow 持久化每步产物，审片打回只需重跑受影响节点，避免重复消耗前置素材生成成本。
3. **批量与 SOP 固化**：多条同类任务并行推进时，通过 CLI 与 Console 统一查看每条任务所处节点与阻塞点，无需人工盯多个对话会话。
4. **阶段职责与模型隔离**：不同节点可独立配置模型预设（如轻量模型起草、强模型质检、固定命令渲染），互不干扰。

### Interpretation (解读回显)

以下行为样例将逐字映射到 §7.6 的验收标准（Oracle）。修改表格中任意一格即同步修改验收标准。

| 验证方式 | 输入 / 操作 | 期望观察到的结果 |
|---|---|---|
| 👀 人审 + 自动验证 | 从零创建一条名为 `video-pipeline` 的工作流（包含：`agent.lifecycle` 脚本策划节点 → `tool.command` 本地命令节点生成/合成视频产物 → `wait.human_review` 人工审片节点 → 通过结束 / 退回重做），并通过 `kc workflow validate video-pipeline` 校验。 | 不需要复制 `delivery` 模板即可创建并保存该工作流；`kc workflow list` 与 Console 均可见 `video-pipeline`；校验通过，无 GitHub Issue 相关报错。 |
| 👀 人审 + 自动验证 | 执行 `kc workflow run video-pipeline --input '{"topic":"测试短片","output_dir":"..."}'` 启动一次本地运行，等待其停在 `wait.human_review` 节点，通过 CLI / HTTP API 查看运行详情与产出文件路径，提交“退回并附修改意见”触发一次返工，最后提交“通过”。 | 运行脱离 GitHub Issue 成功创建并持久化（`issue_number` 为空）；`tool.command` 实际执行本地命令并产出文件；`kc workflow respond` / HTTP API 提交退回后沿有界返工边重新执行并带入修改意见，提交通过后运行状态变为 `succeeded`。 |
| 🤖 自动验证 | 启动一条包含 `tool.command` 的工作流，故意让命令返回非零退出码或超时；随后再检查一次已有的 `delivery`（带 `issue_number`）工作流运行记录。 | 失败的 `tool.command` 按退出码/超时准确进入 `failed` 分支并记录 stderr/退出码摘要，不会静默吞错；已有带 `issue_number` 的历史运行记录与 `delivery` 流程行为完全不变。 |
| 🤖 自动验证 | 尝试在 `kc workflow apply --create` 提交一个已存在的 `workflow_id`，或对 `tool.command` 传入被禁止的空命令/非法路径。 | 重复创建被明确拒绝（需走带 `--expected-revision` 的更新路径），非法命令规格在 `validate` / `apply` 阶段即被拦截，不产生脏运行记录。 |

#### 我默默定了这些

- **本地 Run 承担任务管理，GitHub Issue 变为可选绑定**：非代码任务默认以本地 `WorkflowRun` 管理，不污染代码仓 Issue；研发类 workflow 继续沿用 Issue 绑定。
- **首个落地验证样例使用自包含本地命令（如调用本机 `python3` / `ffmpeg` 或等价可控脚本生成最小视频/媒体产物）**：验收不强制依赖付费云端生视频 API 密钥，保证在任意协作者机器和 CI 环境可复现。
- **单线 + 分支 + 有界返工循环即可满足首版视频流程**：并行扇出汇聚（多镜头并发生成再合片）暂不纳入本次范围。
- **顺手改进 `kc workflow show <id>` 默认表格输出**：展示节点与连线摘要（保持 `--json` 结构不变），方便人工核对新建的自定义流程。

#### 我理解为不做

- **不做并行汇聚（fan-out/fan-in）与嵌套子工作流**：多镜头并行生成留待串行跑顺、真被耗时卡住时再独立立项。
- **不做可视化拖拽编辑器**：本次以 CLI 创建/编辑工作流定义为主，Console 负责查看任务列表、运行轨迹、产物路径与人工审片操作。
- **不内置具体视频模型/云厂商 SDK 封装**：具体生图/生视频/TTS/剪辑命令由用户在 `tool.command` 或 `agent.lifecycle` 指令中调用本地已有 CLI（如 `bl`、`ffmpeg`、`hyperframes` 等）。

本需求把 `kc workflow` 从“仅限 GitHub Issue 交付链”扩展为“支持从零建流、调用通用本地命令、脱离 Issue 独立运行并用本地 Run + Console 管理任务与人工审片”的通用最小底座；研发交付链保持完全兼容。

- [ ] 我确认这段解读与行为样例准确表达了我的需求。

### What The User Gets

- 可以直接从零创建面向视频生成/剪辑（或其他非代码任务）的自定义 workflow，无需套用 `delivery` 模板。
- 可以把确定性的剪辑/渲染/媒体 CLI 步骤放进 `tool.command` 节点，把策划/文案/提示词/质检放进 `agent.lifecycle` 节点，再接上 `wait.human_review` 人工审片节点。
- 可以用一条 `kc workflow run` 命令启动本地任务，在 CLI 和 Console 里统一查看任务列表、进度、产出文件，并随时审片放行或打回返工。

### Measurable Objectives

- 从零创建并校验一条非 GitHub workflow 只需 1 条创建/应用命令，无需先复制内置模板。
- 脱离 GitHub Issue 启动的本地运行能完整持久化并在进程重启后恢复，同时不破坏任何已有带 `issue_number` 的运行记录。
- `tool.command` 节点支持超时控制、stdout/stderr 截断捕获、退出码分流（`succeeded` / `failed`）以及声明式产物路径输出。
- 人工审片节点 `wait.human_review` 支持在 CLI 与 Console 中提交 `approved` / `rework`（附意见）并继续推进工作流。

---

## 2. Human Review Map (介入与风险地图)

除下方需要您拍板的 2 项决策外，其余实现细节（SQLite 兼容迁移、能力目录注册、CLI 参数解析、回归测试与 Console 列表渲染）均由执行器与自动化门禁保障。

### 决策一 · `tool.command` 的执行方式与安全边界

`tool.command` 需要在本机执行用户配置的命令（如 `ffmpeg`、`hyperframes`、`python3` 脚本）。为了兼顾易用性与安全，需要确定命令的执行方式：

- [ ] **（推荐）使用参数列表（`argv` 数组，默认 `shell=False`）执行，显式声明工作目录、超时与允许引用的上游变量占位符**。避免 shell 注入，跨 macOS/Windows 更稳定；需要管道或复杂脚本时，把逻辑放进脚本文件再由 `argv` 调用。
  - *验收*：传入参数数组时正常执行并产出文件；非法/空命令在校验阶段被拒绝。
- [ ] **允许直接写一整段 shell 字符串（`shell=True`）**。写管道和重定向更顺手，但存在上游输入拼进 shell 字符串引发命令注入的风险，且 Windows/macOS 行为差异更大。

### 决策二 · 通用人工等待（`wait.human_review`）的交互入口范围

`wait.human_review` 面向所有需要人工确认/返工的通用场景（视频审片只是其中之一），且需为未来数字员工对话框预留无 UI 耦合的底层接口：

- [ ] **（推荐）先只做通用的 CLI（`kc workflow respond <run_id> ...`）+ HTTP API，Console 仅保持只读兼容无 Issue 运行**。改动最小，接口完全通用，未来数字员工对话框或自定义前端可直接复用同一套 API/CLI。
  - *验收*：通过 CLI 与 HTTP API 对等待中的运行提交退回意见与通过结论，流程按分支继续推进，无视频专用硬编码字段。
- [ ] **同期在 Console 运行详情页增加人工审片操作表单**。增加前端表单开发与维护成本。

---

# Part B · 构建层 (Build Layer)

## 7. Architecture & Implementation Plan

### 7.1 Repository Context & Architecture Gate

- **Existing Path**：
  - 定义管理：`src/backend/core/use_cases/workflow_definitions.py` + `src/backend/infrastructure/config/workflow_definitions.py`
  - 能力目录：`src/backend/engines/agent_runner/workflow_capabilities.py`
  - 执行与恢复：`src/backend/core/use_cases/workflow_execution.py` + `src/backend/infrastructure/persistence/console_store_workflows.py`
  - CLI 入口：`src/backend/api/cli_typer_workflow.py`、`src/backend/api/cli_parsed_commands/workflow.py`、`src/backend/api/cli_parsed_commands/workflow_output.py`
  - HTTP API：`src/backend/api/routes/agent_runner_workflows.py`
- **Reuse Candidates**：
  - 直接扩展 `WorkflowDefinitionService`（新增从零创建 / `apply --create`）、`WorkflowExecutionService`（允许 `issue_number: int | None = None` 并新增 `submit_human_review` / `start_standalone_run`）和 `workflow_capability_catalog()`（新增 `tool.command` 与 `wait.human_review`，放宽 `agent.lifecycle` 的 `issue_number` 为可选）。
  - 复用 `SqliteWorkflowRunStore` 同一张 `workflow_runs` 表，启动时检测旧表 `issue_number NOT NULL` 约束并做无损表重建迁移，不引入新数据库或独立任务表。
  - 复用现有 Console 工作流详情与能力展示组件（`frontend-public/components/agent-runner/workflow-run-detail.tsx`、`frontend-public/lib/api/workflows.ts`）。
- **Architecture Constraints**：
  - 严格遵守后端四层依赖方向：`api/ -> core/ -> engines/ -> infrastructure/`。
  - `tool.command` 的进程执行必须通过 `infrastructure/`（如 `process_runner` 或专用安全子进程封装）提供，不得在 `core/` 中直接 `subprocess.run`。
  - 改动 `kc workflow` CLI 表面时，必须同步更新随包 `kedacode-operator` skill（`src/backend/engines/agent_runner/templates/skills/kedacode-operator/SKILL.md`）与 `docs/`。
- **Frontend Impact**：**Backend-only（含只读类型兼容）**
  - 本次仅交付通用 CLI 与 HTTP API，不在 `frontend-public/` 新增审片表单或交互页面；仅确认 `frontend-public/lib/api/workflows.ts` 等现有只读视图对 `issue_number: null` 不报错（无新增前端功能面）。
- **Existing PRD Relationship**：独立于当前 `tasks/pending/`（当前为空），承接已归档 [P1-FEAT-20261126-214529-configurable-durable-workflows.md](../archive/P1-FEAT-20261126-214529-configurable-durable-workflows.md)。
- **Potential Redundancy Risks**：避免为“本地工作流任务”另建一套独立任务表或独立状态机，全部复用 `WorkflowRun` / `WorkflowNodeExecution` / `WorkflowNodeAttempt`。

### 7.2 Change Impact Tree

- `src/backend/core/shared/models/workflow.py`
  - `WorkflowRun.issue_number`: `int` → `int | None = None`
- `src/backend/core/use_cases/workflow_definitions.py`
  - 支持从零创建（如 `apply(..., create_if_missing=True)`，或在 `create` 支持最小定义/空模板）；保持 `WorkflowDefinition.nodes` 非空校验不弱化。
- `src/backend/core/use_cases/workflow_execution.py`
  - `start_run` 支持 `issue_number: int | None = None`；
  - 新增推进本地运行与提交 `wait.human_review` 人工响应的方法，将人工意见写入节点 outputs 供下游返工节点读取。
- `src/backend/engines/agent_runner/workflow_capabilities.py`（及对应 executor 注册）
  - `agent.lifecycle`：`issue_number` 改为可选，无 Issue 时直接基于 `prompt` / `instructions` / `context` / `trigger_inputs` 运行；
  - 新增 `tool.command`（`kind=TOOL`）：参数支持 `argv`（或按决策一）、`cwd`、`timeout_seconds`、`env_allowlist`、`expected_outputs`；输出 `succeeded` / `failed`、`exit_code`、`stdout_tail`、`stderr_tail`、`artifacts`；
  - 新增 `wait.human_review`（`kind=WAIT`）：挂起运行并保存待审产物摘要与提示，等待外部响应后按 `approved` / `rework` 分流，并透传 `feedback`。
- `src/backend/infrastructure/persistence/console_store_workflows.py`
  - `workflow_runs.issue_number` 允许 `NULL`，并对已有旧表提供幂等无损迁移；支持按 `workflow_id` / `state` / `standalone` 查询运行列表。
- `src/backend/api/cli_typer_workflow.py`、`src/backend/api/cli_parsed_commands/workflow.py`、`src/backend/api/cli_parsed_commands/workflow_output.py`
  - `kc workflow apply --create`（允许新建不存在的 `workflow_id`）
  - `kc workflow run <workflow_id> [--input <json|@file>] [--wait / --detach]`
  - `kc workflow runs [--workflow <id>] [--state <state>]`
  - `kc workflow run-show <run_id>`
  - `kc workflow respond <run_id> --decision <approved|rework> [--feedback <text>]`
  - `kc workflow show <workflow_id>` 默认 `table` 模式输出节点与连线摘要
- `src/backend/api/routes/agent_runner_workflows.py`
  - 暴露本地运行列表、运行详情（兼容 `issue_number: null`）及人工审片提交端点。
- `frontend-public/lib/api/workflows.ts` & `frontend-public/components/agent-runner/workflow-run-detail.tsx`
  - 展示无 `issue_number` 的本地工作流运行、产物路径与人工审片交互。
- `src/backend/engines/agent_runner/templates/skills/kedacode-operator/SKILL.md` & `docs/`
  - 同步新增 CLI 子命令与能力文档。

### 7.6 Realistic Validation Plan

| ID | Risk Tier | Reviewer | 验证目标（对应 §1 行为样例） | 真实入口与命令 / 观察点 | Mock / 外部边界与 Presentation |
|---|---|---|---|---|---|
| `rv-1` | `R2` | `human` | 从零创建 `video-pipeline` 工作流（含 `agent.lifecycle` → `tool.command` → `wait.human_review`）并通过校验，在 CLI 与 Console 可见 | 真实 CLI：`uv run kc workflow apply --create --file <video-pipeline.json>`、`uv run kc workflow validate video-pipeline`、`uv run kc workflow show video-pipeline`；打开 Console 查看该工作流图 | 无 Mock；Presentation：CLI 输出记录 + Console 展示 `video-pipeline` 流程图的真实截图 |
| `rv-2` | `R3` | `human` | 脱离 GitHub Issue 启动 `video-pipeline`，执行 `tool.command` 产出本地媒体文件，停在 `wait.human_review`，通过 CLI / HTTP API 查看产物并提交退回意见触发返工，再提交通过完成运行 | 真实 CLI 启动 `uv run kc workflow run video-pipeline --input ...`；通过 `kc workflow run-show` / HTTP API 查看运行详情与产物路径，用 `kc workflow respond` 提交 `rework` + 意见，再提交 `approved`；新进程查询 `kc workflow run-show <run_id>` 确认状态 `succeeded` | `agent.lifecycle` 可用受控本地 stub 替代付费 LLM，`tool.command` 执行真实本地脚本/ffmpeg 生成真实产物文件；Presentation：CLI/API 交互记录 + 生成的产物文件校验 |
| `rv-3` | `R2` | `verifier` | `tool.command` 非零退出码/超时准确走 `failed` 分支并记录 stderr；同时验证旧库（含 `issue_number NOT NULL` 的历史 `delivery` 记录）无损迁移且原功能不回归 | 真实 SQLite 迁移回归测试 + 真实 CLI 执行失败命令节点与既有 `delivery` 回归用例（`just test`） | 无外部网络依赖；verifier 核对退出码、错误摘要持久化及旧记录完整性 |
| `rv-4` | `R1` | `verifier` | 重复 `--create` 已存在工作流被拒绝，非法/空 `tool.command` 在校验阶段拦截 | 真实 CLI 负向调用 + 单元测试 | 无外部依赖；verifier 核对非零退出码与明确错误信息 |

---

## 8. Delivery Dependencies

- `none`

---

## 9. Acceptance Evidence Package

### 9.1 Human Review Surface

*(交付时由执行器填入真实 Console 截图/录屏与本地审阅入口)*

### Human-Confirmed

- [ ] 确认从零创建的 `video-pipeline` 工作流在 CLI 与 Console 中结构清晰可见（`rv-1`）
- [ ] 确认脱离 GitHub Issue 运行、本地命令产出文件、Console 人工审片退回返工与通过收尾符合预期（`rv-2`）

### Executor-Owned

- [ ] `rv-1`：真实 CLI 创建/校验/展示 `video-pipeline` 并在 Console 渲染通过
- [ ] `rv-2`：真实脱离 Issue 运行、产物生成、Console 审片返工与通过、跨进程持久化核对通过
- [ ] `rv-3`：`tool.command` 失败/超时处理及 SQLite 历史 `delivery` 记录无损迁移回归通过
- [ ] `rv-4`：重复创建与非法命令规格负向拦截通过
- [ ] `just test` 与 `just lint` 通过，且 `kedacode-operator` skill 与 `docs/` 已同步

---

## 10. Functional Requirements

- **FR-1（从零创建工作流）**：支持不依赖内置模板直接新建工作流定义（如 `kc workflow apply --create`），已存在同名工作流时拒绝覆盖并提示使用乐观锁更新。
- **FR-2（通用命令与无 Issue Agent 节点）**：注册 `tool.command` 能力（支持命令配置、超时、工作目录、退出码与产物输出），并使 `agent.lifecycle` 在 `issue_number` 为空时可正常运行。
- **FR-3（脱离 GitHub Issue 独立运行）**：`WorkflowRun` 与 SQLite 持久化层支持 `issue_number` 为空，提供 `kc workflow run` 直接基于输入 JSON 启动运行。
- **FR-4（本地任务管理与人工审片）**：提供 `kc workflow runs` / `run-show` / `respond` 及对应 HTTP API 与 Console 视图，支持列出/查看本地运行、查看产物路径及对 `wait.human_review` 提交 `approved` / `rework` 响应。
- **FR-5（向后兼容）**：已有 `delivery` / `discussion` 工作流、GitHub Issue 绑定运行及旧 SQLite 数据库无损兼容。

---

## 11. Non-Goals

- 并行汇聚（fan-out/fan-in）与嵌套子工作流。
- Console 可视化拖拽编排器。
- 内置特定云厂商视频生成/剪辑 SDK（由 `tool.command` 或 `agent.lifecycle` 调用本机已有 CLI 承担）。
- 跨机器分布式调度。

---

## 12. Risks & Mitigations

- **SQLite 旧库 `issue_number NOT NULL` 迁移风险**：已有用户的本机 Console SQLite 表存在 `NOT NULL` 约束。缓解：在 `SqliteWorkflowRunStore` 初始化时检测列约束，在事务内执行建新表→拷贝→替换，并配回归测试覆盖含历史记录的旧库。
- **`tool.command` 命令注入与失控风险**：若直接拼接 shell 字符串可能被上游输入注入，或进程挂死占满资源。缓解：默认 `argv` 列表 + `shell=False`、强制超时上限、截断 stdout/stderr 落盘大小。

---

## 13. Decision Log & Change Log

- **2026-12-09**：创建 PRD 初稿，待用户在 Part A §1 与 §2 确认解读与两项决策。
- **2026-12-09**：按用户要求将交互范围收口为通用的 CLI + HTTP API（不做 Console 审片表单），明确视频剪辑仅为首个验证样例，底座为未来数字员工对话框预留无 UI 耦合接口。
