# PRD: 彻底节点化 PR 修复流程并下线 CI 自动修复全局开关与 `review_daemon`/`review_once`

- GitHub Issue: https://github.com/ZataZhang/keda/issues/575

> ✅ **交付前置**：无，可立即开工。
> 结构化声明见 §8 Delivery Dependencies，**那里是唯一事实源**。

> 🧍 **验收状态**：待人工验收 — 执行侧检查与独立 Verifier 已全部通过，仅余人工确认项，详见 Final Reconciliation。
> 本行是 §9 Acceptance Checklist 的投影，**那里是唯一事实源**。

> **双海拔导读**：Part A（§1–§4）面向人工审阅——不涉及实现机制、文件路径、命令或调度元数据，只回答「要解决什么问题、怎么判断做对、哪些关键决策需要你拍板」。Part B（§5–§13）面向执行器——包含架构贴合、改动树、验证预言机与交付门禁。

## Feature Overview (功能一览)

本节是 §10 Functional Requirements 的人读投影，**那里是唯一事实源**；行为验收以 §1 行为样例表为准。

- **独立 PR 修复节点**：把原本藏在监督节点内部的修复循环拆成独立工作流节点（`runner.repair_pr`），由工作流连线决定是否自动修复并回流等待 CI（FR-1、FR-2）。
- **监督节点单次决策化**：监督节点（`runner.post_pr_supervisor`）只做单次 PR 审查与分支路由，不再在内部偷偷循环执行修复（FR-1）。
- **下线 CI 自动修复全局/单 PRD 策略开关**：移除配置文件中的 `auto_repair_ci` 开关、Issue 策略标记及 `kc backlog ci policy` / 对应 Console API，改为完全由工作流拓扑决定（FR-3、FR-4）。
- **保留防失控安全边界**：保留修复轮数上限、同提交幂等去重与上游主干失败识别，防止主干本身挂掉时盲目烧完预算（FR-2、FR-5）。
- **下线 `review_daemon` 与 `review_once`**：移除独立的 PR 审查守护进程与单次审查入口，同时把主守护进程对合并队列的触发平滑迁出（FR-6、FR-7）。
- **Console 下线入口与文档同步**：移除 Backlog 全局/单 PRD 策略控件、Dashboard「复核一轮」与旧 PR 值守状态，保留 CI 状态和显式单次修复；同步文档与 Operator Skill（FR-8、§11）。

---

# Part A · 人审层 (Review Layer)

## 1. Introduction & Goals

### Problem Statement

目前 KedaCode 虽然已经引入工作流与节点（node）模型，但 PR 发布后的“审查判断”与“执行修复”仍耦合在同一个监督节点里，且是否允许修复 CI 受制于仓库配置文件中的全局开关（默认关闭）以及 Issue 上的三态策略标记：

- **实际阻塞证据**：在 `freshai#229` 上，工作流已经走到监督阶段并判断需要 `repair_pr_branch`，却因为仓库全局默认关闭 `auto_repair_ci`，被门禁以 `blocked_ci_repair_policy` 直接拦停并标为 `agent/blocked`。
- **架构与心智错位**：在独立节点架构下，“是否自动修 CI”本应由工作流里是否接入修复节点（以及如何连线）来决定，而不是在工作流拓扑之外再维护一套 `.kedacode.toml` 布尔开关 + Issue 评论标记 + CLI/API 策略子命令。
- **历史入口冗余**：独立的 PR 审查守护进程（`review_daemon`）与单次审查命令（`review_once`）已基本不再使用，但仍绑定着主守护进程的合并队列触发逻辑与大量配置/CLI 表面。

### Interpretation (解读回显)

#### 行为样例

| 验证方式 | 输入 / 操作 | 期望观察到的结果 |
|---|---|---|
| 🤖 自动验证 | 工作流包含 `监督 -> 修复 PR -> 等待 PR 检查` 连线，且 PR 检查失败、监督判断需要修 CI | 工作流引擎按边路由到独立修复节点执行一次修复并推送新提交，随后回到等待 PR 检查节点；不再因全局未开 `auto_repair_ci` 而直接阻塞 |
| 🤖 自动验证 | 工作流不包含修复节点连线（或删掉 `repair_ci` 边），且监督判断需要修 CI | 工作流不触发自动修复，直接停止并转交人工处理（标为需要人工决策/阻塞），不修改 PR 分支 |
| 🤖 自动验证 | 同一 PR 分支的修复次数达到节点激活/修复上限，或对同一提交重复触发修复 | 拒绝继续自动修复并转交人工，不陷入死循环 |
| 🤖 自动验证 | 仓库本地配置（`.kedacode.toml`）中仍残留历史 `auto_repair_ci = false` 字段时加载配置或运行 `kc` | 正常加载不报错（兼容忽略已下线的旧键），不会因为旧配置字段阻塞启动 |
| 🤖 自动验证 | 主守护进程（`kc daemon`）运行并启用 Autopilot 自动合并队列，且 `review_daemon`/`review_once` 已下线 | 合并队列仍能正常推进已就绪的 PR，不再依赖 `review_once` |
| 🤖 自动验证 | 用户或脚本调用已下线的 `kc review-daemon` / `kc backlog ci policy`（边缘/失败场景） | 返回清晰的命令不存在或明确提示已下线的错误，不会静默执行旧策略逻辑 |

*(注：以上所有有效行为样例将原样转录为 §7.6 的可执行预言机；若修改任意单元格，即同步修正验收标准。)*

#### 我默默定了这些

- **节点默认模板开启修复连线**：内置标准交付工作流模板默认将监督节点的 `repair_ci` / `repair_review` 分支连向独立修复节点并回流等待检查；不想要自动修复的仓库/工作流只需移除该连线。
- **修复预算留在节点与防重边界**：去掉 `auto_repair_ci` 开关后，仍保留修复次数上限（由节点最大激活次数/既有上限控制）与同一提交的幂等去重，避免上游主干本身失败时无限重试。
- **下线策略不留半吊子门面**：`auto_repair_ci` 配置、`kc backlog ci policy`、相关 Console 策略接口，以及 `review_daemon` / `review_once` 直接从代码、CLI 与文档中下线，不再保留平行兼容实现（仅对仓库已有 `.kedacode.toml` 里的残留 `auto_repair_ci` 键做宽容忽略，避免现有仓库启动崩溃）。

#### 我理解为不做

- **不做跨仓库批量自动迁移 PR**：不会自动去修改用户其他外部仓库（如 `freshai`）的 `.kedacode.toml` 文件。
- **不做新的可视化工作流编辑器界面**：本次仅调整后端工作流能力、默认模板、CLI/API 与对应状态同步，不新增前端拖拽画布功能。
- **不改变提交前本地检查与独立校验器（verifier）规则**：仅重构 PR 发布后的监督、修复与审查守护进程路径。

- 我要确认这段解读与行为样例准确表达了我的需求：
  - [x] 我确认这段解读与行为样例准确表达了我的需求。

### What The User Gets

- **工作流拓扑即策略**：想让哪个工作流自动修 CI/代码审查问题，就在工作流定义里接上修复节点；不想自动修，拆掉连线即可，不再被隐藏的全局布尔开关卡成 `agent/blocked`。
- **可观测的独立修复节点**：监督判断与代码修复在工作流轨迹、激活次数与状态面板上清晰分离，不再黑盒嵌套循环。
- **更干净的 CLI 与守护进程**：去掉不再使用的 `review_daemon`、`review_once` 与 `kc backlog ci policy` 开关体系，只保留主守护进程与工作流执行器。

### Measurable Objectives

1. **节点解耦**：内置交付工作流定义中，监督节点与修复节点成为两个独立节点，监督节点单次执行不再内部循环调用修复执行器。
2. **开关下线**：仓库配置加载、Console API 与 `kc backlog ci` CLI 中不再存在 `auto_repair_ci` 门禁阻断路径；遗留 `.kedacode.toml` 中的 `auto_repair_ci` 键可被平滑忽略。
3. **旧守护进程下线且合并队列不断**：`review_daemon` 与 `review_once` 入口下线后，全量核心测试通过且主守护进程的自动合并队列仍可独立触发并推进。
4. **全量核心验证通过**：修改后本地核心验证套件、架构依赖检查、CLI 表面与文档构建全部通过。

---

## 2. Human Review Map (介入与风险地图)

本节只列出需要你拍板的重大取舍；其余常规实现与门禁由执行器按自动化检查完成。

### 决策 1：下线 `review_daemon` / `review_once` 后，主守护进程的合并队列与 PR 推进如何衔接

目前主守护进程（`kc daemon`）每轮结束后会调用 `review_once` 来顺带触发 Autopilot 合并队列。下线 `review_once` 和 `review_daemon` 后，建议改为**主守护进程直接调用独立的合并队列推进用例**，而不再保留任何单独的 PR 轮询守护进程；若某个在途 PR 仍处于非工作流旧模式，将不再由独立 `review_daemon` 接管，需通过工作流重新推进或人工处理。主要风险在于：如果仍有外部脚本或托管配置在启动 `kc supervise-daemon` / `kc review-daemon` 或调用 `review_once` Console 动作，升级后会立即收到不支持/不存在的报错。

**请确认：** 是否同意直接彻底移除 `review_daemon` 与 `review_once` 的 CLI/API/守护进程入口，并仅将合并队列触发迁入主守护进程？

**验收：** 下线 `review_daemon` 与 `review_once` 后，主守护进程仍能独立推进启用 Autopilot 的合并队列，且仓库中无残留调用旧入口的活跃路径。

- [x] 同意直接彻底下线 `review_daemon` / `review_once`，仅保留主守护进程直接推进合并队列（推荐）
- [ ] 暂不下线 `review_once` 后端接口，仅从 CLI 与文档中隐藏

### 决策 2：彻底节点化后的无修复连线行为与遗留配置兼容策略

将“是否修复 PR”交给独立修复节点与工作流连线后，当工作流**未连接**修复节点而监督节点判断需要修 CI/代码时，建议**直接将流程停在需要人工介入的状态（`agent/blocked` 或等待人工审查）并附带明确说明**，而不是静默跳过；同时，对于其他仓库 `.kedacode.toml` 里已经写死的 `auto_repair_ci = false/true`，配置加载器仅静默忽略该废弃键（不报错），不再读取其语义，也不再读取 Issue 上的历史 `kc:ci-auto-repair-policy` 标记。主要风险是：曾依赖单 PRD 标记强制关闭某个 PR 自动修复的用户，后续需要通过调整工作流或人工介入控制，而非给 Issue 加策略标记。

**请确认：** 是否同意“工作流未连修复节点即转人工阻塞”以及“彻底废弃 `auto_repair_ci` 配置与 Issue 策略标记（仅兼容忽略旧配置文件字段）”？

**验收：** 含旧 `auto_repair_ci` 键的配置文件可正常加载；有修复连线的工作流能路由到修复节点并回流等待检查，无修复连线的工作流在需修复时转交人工而不修改代码分支。

- [x] 同意上述行为与遗留配置静默忽略策略（推荐）
- [ ] 需要对历史 Issue 上的关闭标记继续保留一版周期的只读兼容

---

- **自动门禁，不需要逐项人工审阅**：节点输入输出类型校验、四层架构依赖方向检查、CLI 契约与随包 Skill 同步、工作流定义合法性校验以及全量单元测试与文档严格构建。
- **本次明确不涉及**：数据库表结构变更（无 migration）、跨仓库批量修改外部 `.kedacode.toml`、前端新增可视化工作流编排页面。

---

## 3. Usage And Impact After Implementation

- **仓库维护者 / 开发者（使用工作流交付）**：
  - 入口：工作流定义文件（如内置 `delivery` 工作流或自定义工作流）。
  - 变化：不再需要在 `.kedacode.toml` 设置 `post_pr_supervisor.auto_repair_ci = true`，也无需运行 `kc backlog ci policy`；如果工作流包含从监督节点到修复节点的连线，CI 或代码审查需要修复时会自动流转到修复节点并回到等待检查节点；若不想自动修复，从工作流定义中移除该连线即可。
  - 不变：本地校验、独立校验器（verifier）、交付门禁、Autopilot 自动合并门禁与人工最终验收流程不变。
- **KedaCode 运维 / CLI 调用方（`kc` 用户）**：
  - 入口：`kc backlog ci status` / `kc backlog ci repair` / `kc daemon` / `kc workflow`。
  - 变化：`kc backlog ci policy`、`kc supervise-daemon`（含隐藏别名 `kc review-daemon`）以及 `kc registry start --with-review-daemon/--no-review-daemon` 等相关参数下线移除；`kc daemon` 照常负责就绪队列与 Autopilot 合并队列。
  - 向后兼容：外部仓库既有 `.kedacode.toml` 中残留的 `[agent_runner.post_pr_supervisor].auto_repair_ci` 键在解析时被忽略，不会导致 `kc` 报错退出。
- **Console / API 调用方**：
  - 入口：Backlog 与 Runtime Console HTTP 接口。
  - 变化：移除 `auto-repair` 全局/单 PRD 策略读写接口与 `review_once` / `review_daemon` 进程控制动作；既有工作流监控与 Backlog 状态展示继续可用。

---

## 4. Requirement Shape

- **Actor**：仓库维护者、工作流执行器（Workflow Runner）、主守护进程（`kc daemon`）、CLI/API 调用方。
- **Trigger**：工作流执行到达 PR 后监督阶段、PR 检查完成或失败、主守护进程轮询合并队列、或调用 `kc` CLI/Console API。
- **Expected Behavior**：
  1. 监督节点执行单次 PR 审查并输出明确路由结果（通过、等待检查、需要修复、需要变基/解冲突、转人工或失败）。
  2. 独立修复节点接收修复上下文执行单次修复并推送新提交，随后沿工作流边回到等待 PR 检查节点，受节点最大激活次数与同提交去重保护。
  3. 全局 `auto_repair_ci` 开关、单 PRD 策略标记与 `review_daemon`/`review_once` 彻底下线，合并队列由主守护进程直接推进。
- **Explicit Scope Boundary**：不新增数据库表，不修改外部仓库配置文件，不改变 PR 合并前的人工确认与校验门禁语义。

---

# Part B · 执行器层 (Build Layer)

## 5. Repository Context And Architecture Fit

- **Current Relevant Modules / Files**:
  - 工作流定义与能力注册：`src/backend/engines/agent_runner/workflow_capabilities.py`、`src/backend/engines/agent_runner/workflow_capability_executors.py`、`src/backend/engines/agent_runner/templates/workflows/delivery.json`
  - PR 监督与修复编排：`src/backend/core/use_cases/review_once.py`、`src/backend/core/use_cases/agent_runner_supervisor.py`、`src/backend/core/use_cases/pr_supervisor.py`、`src/backend/core/use_cases/backlog_ci_delivery.py`
  - 守护进程与合并队列：`src/backend/core/use_cases/run_agent_daemon.py`、`src/backend/core/use_cases/agent_daemon_loops.py`、`src/backend/core/use_cases/agent_runner_merge_queue.py`、`src/backend/core/use_cases/console_processes.py`、`src/backend/core/use_cases/console_actions.py`、`src/backend/core/use_cases/interactive_decision.py`
  - 配置与端口：`src/backend/infrastructure/config/agent_runner_settings_models.py`、`src/backend/infrastructure/config/repository_settings_editor.py`、`src/backend/engines/agent_runner/factory_config_builder.py`、`src/backend/core/shared/interfaces/runner_console.py`、`src/backend/core/shared/models/agent_runner_config.py`、`src/backend/core/shared/models/backlog.py`
  - API 与 CLI：`src/backend/api/routes/agent_runner_backlog.py`、`src/backend/api/routes/agent_runner_console.py`、`src/backend/api/routes/agent_runner_console_runtime.py`、`src/backend/api/cli_typer_backlog.py`、`src/backend/api/cli_parsed_commands/backlog.py`、`src/backend/api/cli_typer_runner.py`、`src/backend/api/cli_typer_registry.py`、`src/backend/api/cli_typer_app.py`
- **Existing Architecture Pattern To Follow**:
  - 严格遵守四层依赖方向：`api/ -> core/ -> engines/ -> infrastructure/`。
  - 工作流节点通过 `WorkflowCapability`（`engines`）声明输入/输出路由，通过 `WorkflowExecutionOutcome(result=..., outputs=...)` 驱动 `delivery.json` DAG 状态流转，无需再在单个能力函数内手写 `while` / `for` 修复循环。
- **Frontend Impact**:
  - `frontend-public/`（Next.js + TypeScript，pnpm）需要非视觉布局变更的下线清理：`/app/backlog` 移除全局与单 PRD 自动修复策略控件，`/app/dashboard` 移除「复核一轮」，`/app/processes` 移除旧审查进程类型，任务详情/桌面小窗移除旧 PR 值守状态；CI 状态与显式单次修复保留。
  - API client 同步删除 `ci-repair-global`、`ci-policy` 与 `review_once` 调用及类型。`frontend-admin/` 无相关引用，不需修改。
  - 真实入口验证使用 `just e2e tests/workflows/backlog-cicd-auto-repair.no-auth.spec.ts`；Backlog API 在浏览器边界使用确定性 stub，页面、路由、组件与 API client 均为生产实现。
- **Existing PRD Relationship**:
  - 检查 `tasks/pending/` 中现有 PRD（如 `P1-FEAT-20261209-152000-realtime-status-sync-and-active-etag-polling.md`），与本任务无功能重叠或前置依赖；`standalone-workflows-and-command-nodes` 已合入当前 `main`（`8e5c2675`），本 PRD 可独立推进。
- **Potential Redundancy Risks**:
  - 若只删 `auto_repair_ci` 而不拆分 `runner.post_pr_supervisor` 内的 `_run_supervisor_with_repair_loop`，会导致工作流图无法控制修复行为，且节点预算与监督内部循环双重计费。
  - 若下线 `review_once` 时未将 `agent_runner_merge_queue` 触发迁出 `run_agent_daemon.py`，会破坏 Autopilot 自动合并队列。

## 6. Recommendation

- **Recommended Approach**:
  彻底节点化 + 清理历史策略与守护进程入口：
  1. 将 `runner.post_pr_supervisor` 改为**单次决策节点**（输出 `approved`、`wait_for_checks`、`repair_ci`、`repair_review`、`rebase`、`resolve_conflict`、`blocked`、`failed`）。
  2. 新增 `runner.repair_pr`（`WorkflowNodeKind.AGENT`）能力节点，专门执行单次 PR 修复（`repair_pr_branch` / `rebase_pr_branch` / `resolve_conflict`）并推送新 commit，完成后在 `delivery.json` 中连回 `wait_for_ci`（`runner.monitor_ci`），并用 `max_activations` 与同 `head_sha` 幂等检查兜底。
  3. 彻底移除 `auto_repair_ci` 配置逻辑、`kc:ci-auto-repair-policy` 标记解析、`kc backlog ci policy` CLI 与对应 Console API 路由（保留配置加载层对旧 `auto_repair_ci` 键的宽容忽略）。
  4. 下线 `review_daemon` / `review_once` 进程类型、CLI 命令、Console 动作与轮询循环，将 `run_agent_daemon` 末端的合并队列推进改为直接调用 `agent_runner_merge_queue` 用例。
- **Why This Is The Best Fit**:
  与当前已落地的 `WorkflowDefinition` / `WorkflowNode` / `WorkflowCapability` 架构完全一致，消灭了两套并行状态机（工作流 DAG vs 监督内部修复循环 + 旧 `review_daemon`）。
- **Rationale For Rejecting Redundant Abstractions**:
  拒绝引入“节点级策略覆盖层”或保留 `review_once` 兼容门面——工作流连线本身就是最直接、零冗余的开关。

### Proposed Solution Summary (实现机制)

- **核心机制**：`runner.post_pr_supervisor` 调用单次 PR 监督评估（复用 `pr_supervisor` 的提示词与结构化输出解析），直接将决策映射为 `WorkflowExecutionOutcome.result` 与输出上下文（`external_id`、`builder_agent`、`head_sha`、`repair_scope`、`repair_instruction`）。
- **声明与入参**：工作流模板 `delivery.json` 显式声明 `supervisor -> repair_pr -> wait_for_ci` 边与 `repair_pr.max_activations`；执行器仅消费工作流定义与监督输出，不再读取 `.kedacode.toml` 的 `auto_repair_ci` 或 Issue 上的策略 marker。
- **接入边界**：`workflow_capabilities.py` 与 `workflow_capability_executors.py` 注册并实现 `runner.repair_pr`；`run_agent_daemon.py` 直接调用 `agent_runner_merge_queue` 替代原有的 `review_once` 调用。
- **刻意避免的复杂度**：不新增数据库表或 migration，不保留 `review_daemon` 兼容分支，不给外部仓库写自动迁移脚本。

- **Alternatives Considered**:
  - *轻量化方案*：保留 `supervisor` 内部循环，仅把 `auto_repair_ci` 移入节点 `parameters`。拒绝原因：工作流 DAG 仍无法表达独立修复步骤、重试与观测指标，且后续仍需二次拆解。

## 7. Implementation Guide

> This section is a living implementation guide based on current repository analysis. If implementation discovers additional affected files, hidden dependencies, edge cases, or a better path, update this PRD before proceeding.

### Core Logic

1. **监督与修复拆分**：
   - 将原 `review_once.py` 中“单次监督判定”与“执行 rework/repair”逻辑拆分为纯净的 `core` 用例函数（如保留/提炼 `evaluate_pr_supervision_once` 与 `execute_pr_rework_once`），消除 `review_once` 独立全仓扫描入口。
   - `runner.post_pr_supervisor` 执行单次判定：
     - 若通过并可交人/合并：更新对应标签，返回 `approved`。
     - 若检查未就绪：返回 `wait_for_checks`（边连回 `wait_for_ci`）。
     - 若需修复（`repair_pr_branch`、`rebase_pr_branch`、`resolve_conflict`）：检查同 `head_sha` 是否已触发过修复（幂等去重）及未超轮数后，返回对应分支（如 `repair_ci` / `repair_review` / `rebase` / `resolve_conflict`）及上下文输出；若工作流未配置该下游边，工作流引擎在无出边时将 Issue 转入 `agent/blocked` 并留评说明需要人工处理。
     - 若需人工介入或失败：同步标签并返回 `blocked` / `failed`。
   - `runner.repair_pr` 接收上游输出，在 Issue 监督锁与干净 worktree 上执行单次修复/变基/解冲突并推送新 head，成功后返回 `repaired`（连回 `wait_for_ci` 等待新一轮 CI）。
2. **下线 `auto_repair_ci` 与策略门禁**：
   - 移除 `AgentRunnerPostPRSupervisorSettings.auto_repair_ci`（但配置加载器解析 TOML 时对残留的 `auto_repair_ci` 键做向后兼容忽略并可打一条 debug/warning 日志，不抛校验错误）。
   - 删除 `backlog_ci_delivery.py` 中的 `gate_auto_repair_decision`、`compute_effective_auto_repair`、`read_stored_policy`、`set_prd_ci_auto_repair_policy` 等策略门禁函数，保留 `count_ci_repair_rounds`（或基于节点激活/rework marker 计数）与 `request_manual_ci_repair`（显式手动修复入口）。
   - 删除 `agent_runner_backlog.py` 中 `auto-repair` 策略 GET/PUT 路由及 `cli_typer_backlog.py` / `cli_parsed_commands/backlog.py` 中的 `policy` 子命令。
3. **下线 `review_daemon` 与 `review_once`**：
   - 从 `cli_typer_runner.py`、`cli_typer_registry.py`、`cli_typer_app.py`、`cli_parsed_commands/`、`cli_parser_*` 移除 `supervise-daemon`、`review-daemon`、`--with-review-daemon`、`--no-review-daemon` 及 `review_once` 动作。
   - 从 `console_processes.py`、`console_actions.py`、`agent_runner_console.py`、`agent_runner_console_runtime.py`、`agent_daemon_loops.py` 移除 `REVIEW_DAEMON` / `REVIEW_ONCE` 进程管理与 `review_daemon_running` 状态字段。
   - 在 `run_agent_daemon.py` 中移除对 `review_once()` 的调用，改为在每轮结束后直接调用合并队列推进函数（`agent_runner_merge_queue`）。

### Change Impact Tree

*(注：以下文件列表为当前代码检索起点，并非穷举；执行时须结合下方 Executor Drift Guard 补充遗漏引用。)*

```text
.
├── src/backend/engines/agent_runner/
│   ├── workflow_capabilities.py
│   │   [修改]
│   │   【总结】更新 `runner.post_pr_supervisor` 输出路由并新增 `runner.repair_pr` 能力定义
│   │   ├── 扩展 `runner.post_pr_supervisor` outputs（approved / wait_for_checks / repair_ci / repair_review / rebase / resolve_conflict / blocked / failed）
│   │   └── 新增 `runner.repair_pr` WorkflowCapability（接收 PR、head_sha、repair_action、repair_scope）
│   ├── workflow_capability_executors.py
│   │   [修改]
│   │   【总结】拆分监督执行器为单次判定与独立修复执行器
│   │   ├── `_supervise_pull_request` 改为单次判定并返回对应工作流 result
│   │   └── 新增 `_repair_pull_request` 执行 `runner.repair_pr`
│   ├── templates/workflows/delivery.json
│   │   [修改]
│   │   【总结】将 `supervisor` 拆边连接 `repair_pr` 并回流 `wait_for_ci`
│   │   ├── 新增 `repair_pr` 节点（带 `max_activations` 预算）
│   │   └── 连接 `supervisor` -> `repair_pr` -> `wait_for_ci` 及 `wait_for_checks` 回流边
│   ├── factory_config_builder.py
│   │   [修改]
│   │   【总结】移除 `auto_repair_ci` 字段向 core 配置对象的装配传递
│   └── templates/skills/kedacode-operator/references/
│       └── ci.md / daemon.md / triage.md
│           [修改]
│           【总结】同步移除 `kc backlog ci policy` 与 `review_daemon` 相关操作说明
├── src/backend/core/
│   ├── use_cases/
│   │   ├── review_once.py
│   │   │   [修改或重构拆分]
│   │   │   【总结】拆出单次 PR 监督与单次 PR 修复核心函数，移除旧 `review_once` 批量扫描入口
│   │   ├── agent_runner_supervisor.py
│   │   │   [修改]
│   │   │   【总结】清理旧内嵌循环封装或对齐单次监督调用
│   │   ├── backlog_ci_delivery.py
│   │   │   [修改]
│   │   │   【总结】移除 `auto_repair_ci` 策略门禁与三态 marker 逻辑，保留轮数计数与显式修复
│   │   ├── run_agent_daemon.py / agent_daemon_loops.py
│   │   │   [修改]
│   │   │   【总结】移除 `review_once` / `review_daemon_running` 依赖，改为直接推进合并队列
│   │   ├── console_processes.py / console_actions.py / interactive_decision.py
│   │   │   [修改]
│   │   │   【总结】移除 `review_daemon` 与 `review_once` 进程/动作支持
│   │   └── workflow_execution.py
│   │       [修改]
│   │       【总结】确保无下游修复边时工作流能清晰转入阻塞/人工处理状态
│   └── shared/
│       ├── interfaces/runner_console.py
│       │   [修改]
│       │   【总结】移除 `read_auto_repair_ci` / `set_auto_repair_ci` 接口方法
│       └── models/agent_runner_config.py / models/backlog.py
│           [修改]
│           【总结】移除 `auto_repair_ci` 配置模型字段与策略状态 DTO 字段
├── src/backend/infrastructure/config/
│   ├── agent_runner_settings_models.py
│   │   [修改]
│   │   【总结】移除 `auto_repair_ci` 字段并兼容忽略遗留 TOML 中的该键
│   └── repository_settings_editor.py
│       [修改]
│       【总结】移除 `read_auto_repair_ci` / `set_auto_repair_ci` 写回逻辑
├── src/backend/api/
│   ├── routes/agent_runner_backlog.py / agent_runner_console.py / agent_runner_console_runtime.py
│   │   [修改]
│   │   【总结】下线 CI 自动修复策略路由及 `review_daemon` / `review_once` 运行时状态与动作
│   ├── cli_typer_backlog.py / cli_parsed_commands/backlog.py
│   │   [修改]
│   │   【总结】移除 `kc backlog ci policy` 子命令
│   └── cli_typer_runner.py / cli_typer_registry.py / cli_typer_app.py / cli_parsed_commands/runner.py / cli_parser_runner_commands.py / cli_parser_registry_commands.py
│       [修改]
│       【总结】移除 `supervise-daemon`、`review-daemon` 与相关启动选项
├── tests/
│   ├── test_backlog_ci_delivery.py / test_review_once.py / test_agent_runner_supervisor_entrypoints.py
│   │   [修改]
│   │   【总结】更新单测以验证节点化监督/修复路由与旧策略下线
│   ├── test_workflow_execution.py / test_delivery_workflow.py
│   │   [修改/新增]
│   │   【总结】验证 `delivery.json` 含修复边与不含修复边两种拓扑行为
│   └── playwright-e2e/tests/workflows/backlog-cicd-auto-repair.no-auth.spec.ts
│       [删除或改造]
│       【总结】移除已下线的 `auto-repair` 策略开关 E2E 用例
└── docs/
    ├── guides/agent-runner.md / api/references.md
    │   [修改]
    │   【总结】同步更新工作流节点化修复说明并移除下线的策略与守护进程文档
```

### Risk Classification Register

| Change Point | Tier | Decisive Dimension / Override | Intervention | Oracle / Gate |
|---|---|---|---|---|
| 拆出 `runner.repair_pr` 并由工作流边决定是否修复 | `R2 · Material` | `core/` 固定区 + 跨节点流转行为与防重/预算语义 | 人工确认 + 强预言机 | `rv-1`, `rv-2`, `rv-3` |
| 下线 `review_daemon` / `review_once` 并保留 `kc daemon` 合并队列 | `R2 · Material` | 破坏性外部 CLI/API 下线 + 守护进程关键路径 | 人工确认 + 强预言机 | `rv-5` |
| 废弃 `auto_repair_ci` 并兼容忽略遗留 TOML 字段 | `R2 · Material` | 跨仓库配置兼容性 | 人工确认 + 强预言机 | `rv-4` |
| 下线 `kc backlog ci policy`、API 路由与文档/Skill 同步 | `R1 · Contained` | 有限入口移除与文档同步 | 执行器 + 自动门禁 | `rv-6`, `just lint`, `mkdocs build --strict` |

### Executor Drift Guard

开始改动前及收尾前，执行以下检索以捕获所有隐藏引用（包括测试夹具、guard 测试、文档、Skill）：

```bash
rg -n "auto_repair_ci|ci_auto_repair|ci-auto-repair|blocked_ci_repair_policy" src/ tests/ docs/
rg -n "review_daemon|review-daemon|review_once|supervise-daemon|supervise_daemon" src/ tests/ docs/
```

- 特别注意 `tests/guards/` 下的守卫测试（如 CLI 与随包 Skill 同步守卫），若触及 CLI 表面必须同步更新 `src/backend/engines/agent_runner/templates/skills/kedacode-operator/` 与 `docs/`。
- 若存在以 `kc:ci-auto-repair-policy` 为基线的历史兼容回放测试（如 `test_marker_compat_replay.py`），需确认是清理用例还是保留历史 marker 解析宽容度，不得破坏无关回放测试。

### Flow Diagram

```mermaid
flowchart LR
    publish["runner.publish_pr"] -->|created| wait_ci["runner.monitor_ci (wait_for_ci)"]
    wait_ci -->|completed / failed| supervisor["runner.post_pr_supervisor"]
    supervisor -->|approved| done["等待人工验收 / 合并队列"]
    supervisor -->|wait_for_checks| wait_ci
    supervisor -->|"repair_ci / repair_review / rebase / resolve_conflict"| repair["runner.repair_pr"]
    repair -->|repaired| wait_ci
    supervisor -->|"无修复边或 blocked / failed"| human["agent/blocked 转人工"]
```

### ER Diagram

No data model changes in this PRD.

### Realistic Validation Plan

```yaml
- id: rv-1
  behavior: 工作流包含 supervisor 到 repair_pr 的连线且 PR 检查失败时，能路由到独立修复节点执行一次修复并回流到 wait_for_ci
  reviewer: verifier
  real_entry: "uv run pytest -q --no-testmon tests/test_workflow_repair_pr.py -k repair_pr_node_routes"
  expected: "工作流执行记录依次经过 supervisor -> repair_pr -> wait_for_ci，不因全局未开 auto_repair_ci 而阻断，且修复提交推送到隔离测试仓库分支"
  mock_boundary: "仅替身外部 LLM Agent 执行器返回预设修复决策与代码改动；工作流定义加载、Git worktree、分支推送与状态流转全部真实执行"
  tier: R2
  test_layer: integration
  required_for_acceptance: true
  critical_value_source: "workflow_capability_executors 输出的 external_id 与 head_sha"
  must_cross: "WorkflowExecutionService -> workflow_capability_executors -> core PR 修复用例 -> Git worktree 提交"
  forbidden_bypasses: "不得跳过工作流引擎直接调用内部修复函数替代端到端节点流转"
  fresh_state_probe: "工作流结束后从全新 Git 读取目标分支 HEAD 与工作流运行状态，确认新 commit 已生成且激活计数增加"
  final_tree_evidence: "合入前最终代码树上运行通过并留存终端输出到 tasks/evidence/<prd-stem>/rv-1-workflow-repair.txt"

- id: rv-2
  behavior: 工作流不包含 repair_pr 连线时，监督判断需修 CI 不会修改 PR 分支，而是直接转交人工处理
  reviewer: verifier
  real_entry: "uv run pytest -q --no-testmon tests/test_workflow_repair_pr.py tests/test_pr_supervision_nodes.py -k without_repair_edge"
  expected: "PR 分支 HEAD 保持不变，工作流停止并标记为阻塞/待人工处理"
  mock_boundary: "仅替身外部 LLM Agent 决策返回 repair_pr_branch；工作流路由与状态落盘真实执行"
  tier: R2
  test_layer: integration
  required_for_acceptance: true
  critical_value_source: "工作流定义节点与边集合"
  must_cross: "WorkflowDefinition -> WorkflowExecutionService -> 无匹配下游边处理"
  forbidden_bypasses: "不得使用旧 auto_repair_ci 布尔配置来模拟无边场景"
  fresh_state_probe: "全新读取工作流运行状态与 Git 分支 HEAD，确认无新提交且状态停在阻塞/待人工"
  final_tree_evidence: "合入前最终代码树上运行通过并留存输出到 tasks/evidence/<prd-stem>/rv-2-no-repair-edge.txt"

- id: rv-3
  behavior: 修复节点达到最大激活次数或同一 head_sha 重复触发时，停止自动修复不死循环
  reviewer: verifier
  real_entry: "uv run pytest -q --no-testmon tests/test_workflow_repair_pr.py tests/test_pr_supervision_nodes.py -k 'repair_node_activation_budget or deduplicates_same_head or enforces_shared_budget'"
  expected: "超限或同 head 重入时拒绝再次触发修复节点并转交人工"
  mock_boundary: "替身外部 LLM 输出；工作流激活计数与幂等标记校验真实执行"
  tier: R2
  test_layer: integration
  required_for_acceptance: true
  critical_value_source: "节点 max_activations 与 PR 当前 head_sha"
  must_cross: "WorkflowExecutionService 激活门禁 -> repair_pr 执行前幂等校验"
  forbidden_bypasses: "不得硬编码跳过真实工作流引擎计数"
  fresh_state_probe: "重启/重入工作流检查激活记录与 Issue 状态，确认未产生多余修复执行"
  final_tree_evidence: "合入前最终代码树上运行通过并留存输出到 tasks/evidence/<prd-stem>/rv-3-budget-dedup.txt"

- id: rv-4
  behavior: 仓库 .kedacode.toml 仍残留废弃的 auto_repair_ci 字段时，配置加载与 CLI 命令仍可正常执行不报错
  reviewer: verifier
  real_entry: "uv run kc --help && uv run pytest -q --no-testmon tests/test_backlog_ci_delivery.py -k legacy_auto_repair_toml"
  expected: "配置加载成功并忽略废弃键，退出码为 0"
  mock_boundary: "在临时仓库目录写入含 auto_repair_ci = false 的 .kedacode.toml，通过真实配置加载入口解析"
  tier: R2
  test_layer: integration
  required_for_acceptance: true
  critical_value_source: "临时仓库真实 .kedacode.toml 文件内容"
  must_cross: "TOML 文件读取 -> infrastructure/config 模型解析 -> core AppConfig 构建"
  forbidden_bypasses: "不得手工构造 Python dict 绕过 TOML 解析"
  fresh_state_probe: "独立子进程加载该配置并读取仓库信息，确认无 ValidationError"
  final_tree_evidence: "合入前最终代码树上运行通过并留存输出到 tasks/evidence/<prd-stem>/rv-4-legacy-toml-compat.txt"

- id: rv-5
  behavior: 下线 review_daemon / review_once 后，主守护进程仍可直接推进 Autopilot 合并队列，且旧命令明确不可用
  reviewer: verifier
  real_entry: "uv run pytest -q --no-testmon tests/test_daemon_merge_queue_stage.py tests/test_claim_authors_filter.py -k merge_queue && (! uv run kc review-daemon --help 2>/dev/null)"
  expected: "主守护进程在不调用 review_once 的前提下正常推进合并队列；kc review-daemon 返回非零退出码"
  mock_boundary: "GitHub 合并接口使用本地受控替身，主守护进程循环与合并队列编排真实执行"
  tier: R2
  test_layer: integration
  required_for_acceptance: true
  critical_value_source: "kc daemon 轮询状态与合并队列 PR 列表"
  must_cross: "CLI/Daemon 入口 -> run_agent_daemon -> agent_runner_merge_queue"
  forbidden_bypasses: "不得通过隐藏调用 review_once 来通过测试"
  fresh_state_probe: "检查调用轨迹确认未进入 review_once，且合并队列推进记录已持久化"
  final_tree_evidence: "合入前最终代码树上运行通过并留存输出到 tasks/evidence/<prd-stem>/rv-5-daemon-merge-queue.txt"

- id: rv-6
  behavior: 已下线的 kc backlog ci policy 与旧策略代码彻底移除，且核心测试、架构检查、严格文档构建及 Console 真实页面验证全绿
  reviewer: verifier
  real_entry: "just test && uv run python hooks/shared/check_architecture.py && uv run mkdocs build --strict && pnpm --dir frontend-public run typecheck && just e2e tests/workflows/backlog-cicd-auto-repair.no-auth.spec.ts"
  expected: "全部通过（exit code 0），Console 无旧策略控件，且仓库检索无残留活跃 auto_repair_ci 门禁或 review_daemon 入口"
  mock_boundary: "本地工具链全真实执行；浏览器内仅 Backlog API 使用确定性 stub，生产页面、路由、组件与 API client 不替换"
  tier: R1
  test_layer: integration
  required_for_acceptance: true
```

- **Failure triage note**：若 `just test` 或 `check_architecture.py` 失败，优先检查 `tests/guards/` 是否报 CLI 与 `kedacode-operator` skill 不同步，或 `core/` 是否反向引用了 `engines/`。

### Low-Fidelity Prototype

No visual or UI prototype required (`No frontend impact`).

### Interactive Prototype Change Log

No interactive prototype file changes in this PRD.

### External Validation

No external validation required; repository evidence was sufficient.

---

## 8. Delivery Dependencies

- Depends on tasks/issues:
  - none
- Gate type: none
- Sequence: via-main
- Notes: 本 PRD 基于当前 `main`（已包含 `standalone-workflows-and-command-nodes`）独立规划，无前置阻塞任务；从最新 `main` 拉出独立 worktree 实施并在完成后合并回 `main`。

---

## 9. Acceptance Checklist

### 9.1 人读呈递区（Human Review Surface）

**主演示脚本**（`demo-node-based-ci-repair.mp4`，Backlog API 为确定性 mock，未验证真实 GitHub）：

1. 打开真实 `/app/backlog` 生产页面，画面标注「全局自动修复开关已移除」；应只看到 Autopilot 与 PRD 列表，不出现旧全局策略控件。
2. 打开 PRD 的 CI/CD 标签，画面标注「单 PRD 三态策略已移除」；应看到原始失败检查与问题卡，不出现 inherit/on/off 或 effective 文案。
3. 展示「立即修复此问题（一次）」按钮，画面标注「显式单次手动修复保留」；结果停留至少 3 秒。

![真实 Backlog 页面：策略开关移除、CI 状态与手动修复保留（real user flow；Backlog API mock）](rv-6-backlog-no-policy.png)

- 本地图片与录屏：`open "tasks/evidence/P1-REFACTOR-20261210-005000-node-based-ci-repair-and-sunset-review-daemon/rv-6-backlog-no-policy.png"`；主演示为 `open "tasks/evidence/P1-REFACTOR-20261210-005000-node-based-ci-repair-and-sunset-review-daemon/demo-node-based-ci-repair.mp4"`。
- 十秒自检：在 CI/CD 标签确认「检查未通过」、问题卡和单次修复按钮存在，且页面没有全局/单 PRD 自动修复策略控件。
- 已刻意隐藏的 `reviewer: verifier` 组：`Architecture Acceptance`、`Dependency Acceptance`、`Behavior Acceptance`、`Documentation Acceptance`、`Validation Acceptance`（均由执行器自检与独立 verifier 核对，仅在失败时呈递详情）。

### 9.2 Acceptance Evidence Package

#### Human-Confirmed (来自 Part A 风险地图)

- [ ] 确认 §2 决策 1：彻底下线 `review_daemon` / `review_once` 入口，仅由主守护进程直接推进合并队列（对应 `rv-5`）
- [ ] 确认 §2 决策 2：工作流未连修复节点时转人工处理，且彻底废弃 `auto_repair_ci` 与 Issue 策略标记（仅兼容忽略旧 TOML 键）（对应 `rv-1`、`rv-2`、`rv-4`）
- [ ] 确认已完成对 §9.1 人读呈递区及验证结果摘要的审阅

#### Architecture Acceptance

- [x] 严格遵守四层依赖方向：`uv run python hooks/shared/check_architecture.py` 退出码为 0
- [x] `runner.post_pr_supervisor` 与 `runner.repair_pr` 在 `workflow_capabilities.py` 与 `workflow_capability_executors.py` 中职责分离，无 `core` 反向依赖 `engines`

#### Dependency Acceptance

- [x] `tasks/pending/` 无阻塞依赖冲突，合并前确认独立 worktree 基于最新 `main`

#### Behavior Acceptance

- [x] `delivery.json` 包含独立 `repair_pr` 节点与 `supervisor -> repair_pr -> wait_for_ci` 连线（对应 `rv-1`）
- [x] 无修复连线时，监督需修复决策转人工不改分支（对应 `rv-2`）
- [x] 节点最大激活次数与同 `head_sha` 去重有效拦截无限循环（对应 `rv-3`）
- [x] 遗留 `.kedacode.toml` 含 `auto_repair_ci` 字段可正常加载不报错（对应 `rv-4`）
- [x] `review_daemon`、`review_once` 与 `kc backlog ci policy` 已从 CLI/API/Daemon 中移除，且主守护进程合并队列正常推进（对应 `rv-5`、`rv-6`）

#### Documentation Acceptance

- [x] 同步更新 `docs/guides/agent-runner.md`、`docs/api/references.md` 与 `src/backend/engines/agent_runner/templates/skills/kedacode-operator/`，`uv run mkdocs build --strict` 退出码为 0

#### Validation Acceptance

- [x] `rv-1` 至 `rv-6` 全部通过真实入口与受控边界验证，证据文件留存于 `tasks/evidence/<prd-stem>/` 并绑定最终代码树
- [x] 仓库搜索确认无残留的活跃 `auto_repair_ci` 门禁、`kc backlog ci policy` 命令及 `review_daemon` / `review_once` 运行时入口

#### Delivery Readiness

- [x] 推荐方案已完整落地，无遗留临时兼容门面或未关闭回归；PR 证据评论（若有 PR）或最终回复完整呈递 §9.1 内容

---

## 10. Functional Requirements

- **FR-1（监督节点单次决策化）**：`runner.post_pr_supervisor` 仅执行单次 PR 审查与状态判定，并输出明确的工作流分支结果（通过、等待检查、需要修复、需变基/解冲突、转人工、失败），不再在内部循环执行修复。
- **FR-2（独立 PR 修复节点）**：新增 `runner.repair_pr` 工作流能力与执行器，接收待修复 PR 上下文执行单次修复/变基/解冲突并推送新提交；内置 `delivery` 工作流模板连接 `supervisor -> repair_pr -> wait_for_ci`，并通过节点 `max_activations` 与同 `head_sha` 幂等去重防止死循环。
- **FR-3（无修复连线安全回退）**：当工作流定义未给监督节点的修复分支配置下游修复节点时，工作流将 Issue 转入需人工处理/阻塞状态并附带原因，不修改代码分支。
- **FR-4（下线 CI 自动修复策略开关）**：移除 `post_pr_supervisor.auto_repair_ci` 配置字段、`kc:ci-auto-repair-policy` Issue 标记、Console 策略读写接口与 `kc backlog ci policy` CLI 子命令；同时在配置解析时宽容忽略外部仓库 `.kedacode.toml` 中残留的 `auto_repair_ci` 键。
- **FR-5（保留显式手动修复与防失控上限）**：保留显式请求单次修复能力及修复轮数上限，确保主干上游失败或异常场景不会无休止自动重跑。
- **FR-6（下线 `review_daemon` 与 `review_once`）**：移除 `review_daemon` / `supervise-daemon` / `review_once` 的守护进程管理、CLI 命令、Console 动作与运行态字段。
- **FR-7（主守护进程合并队列独立推进）**：`kc daemon` 在每轮结束时直接调用合并队列推进逻辑（`agent_runner_merge_queue`），不再依赖 `review_once`。
- **FR-8（Console、文档、Skill 与测试同步）**：移除 `frontend-public` 的旧策略控件、复核动作与 PR 值守状态，保留 CI 状态与显式手动修复；同步更新用户文档、API 参考、随包 `kedacode-operator` skill 及对应真实浏览器与后端自动化测试。

---

## 11. Non-Goals

- 不修改或批量提交外部用户仓库（如 `freshai`）的 `.kedacode.toml`。
- 不改变 `frontend-admin/` 现有界面功能，不新增可视化工作流拖拽编辑器。
- 不更改数据库表结构或新增 Alembic migration。
- 不修改本地执行检查、独立校验器（verifier）与交付门禁规则。

---

## 12. Risks And Follow-Ups

- **外部脚本调用风险**：若用户个人脚本或旧定时任务仍在显式调用 `kc supervise-daemon`、`kc review-daemon` 或 `kc backlog ci policy`，升级后会直接报错提示未知命令，需要人工改用工作流或 `kc daemon`。
- **上游主干失败误耗预算风险**：去掉全局默认关闭开关后，若某仓库开启了 `repair_pr` 连线且恰逢上游主干 CI 挂掉，修复节点仍会按上限尝试。后续如有需要，可在独立优化中强化 Supervisor 对“非本 PR 引入失败直接转人工”的提示词约束，但不阻塞本次节点化拆分。

---

## 13. Decision Log

| ID | Decision Question | Chosen | Rejected | Rationale |
|---|---|---|---|---|
| D-01 | 如何实现“由 node 决定是否修复 CI” | 将 `runner.post_pr_supervisor` 拆为单次决策节点 + 新增独立 `runner.repair_pr` 节点，由工作流边连接 | 在原黑盒 `supervisor` 节点内部保留循环，仅把 `auto_repair_ci` 改为节点参数 | 只有拆出独立节点，工作流拓扑才真正可见并可控制修复步骤、激活预算与回流等待 |
| D-02 | 如何处理旧 `auto_repair_ci` 配置与策略入口 | 彻底下线 `kc backlog ci policy`、API 与 Issue marker，仅在 TOML 解析时宽容忽略残留 `auto_repair_ci` 键 | 长期保留两套开关并行的兼容门面 | 避免双源真相导致行为难以预测，同时保证已有外部仓库配置不报错 |
| D-03 | 如何处理不再使用的 `review_daemon` 与 `review_once` | 彻底下线两者入口，将 `kc daemon` 末端的合并队列推进改为直接调用合并队列用例 | 保留 `review_once` 仅服务 `kc daemon` | 消除历史单仓全量审查耦合，让主守护进程与工作流执行边界清晰 |

### Final Reconciliation

- Executor gates: `just test`（70 passed, full lint）、`uv run python hooks/shared/check_architecture.py`（603 files, exit 0）、`uv run mkdocs build --strict`（exit 0）、`SKIP=check-test-flag uv run pre-commit run --all-files` 全部通过；`rv-1` 至 `rv-6` 证据已留存并经独立 Verifier 核验为 `PASS`。
- Remaining human confirmation: §9.2 `Human-Confirmed`（3 项）待人工在 PR 审阅时确认；合并前可按需由 GitHub / 合并流程同步最新 `main`（当前 `merge-base` 为 `8e5c2675`）。

## Change Log

### Correct Console impact and executable validation entries
- Type: scope
- Before: PRD 将前端影响写为 `No frontend impact`，rv-1 至 rv-4 指向不存在或不匹配的旧测试选择器，rv-6 未覆盖 Console 真实入口。
- After: 明确 `frontend-public` 的策略控件、复核动作与旧值守状态下线；rv-1 至 rv-5 对齐实际测试，rv-6 增加前端类型检查和真实浏览器验证；§9.1 增加带 mock 标注的主演示与真实页面截图。
- Reason: 实现检索证明 Console 仍有旧入口，验收必须覆盖用户实际可见的下线行为，且证据命令必须能在最终代码树执行。
- Impact: 不削弱任何后端、兼容性或安全要求；新增 Console 清理和真实入口验证，保留显式手动修复。
- Review: 已按 PRD Machine Contract 记录；最终验收状态以 §9 和 Final Reconciliation 为准。
