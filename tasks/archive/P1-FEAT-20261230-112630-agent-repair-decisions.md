# PRD: 让 Agent 节点自主选择返工、自修、委派或请求人工处理

> ✅ **交付前置**：无，可独立开工。以 §8 Delivery Dependencies 为准。

> 🧍 **验收状态**：待人工验收。以 §9 Acceptance Checklist 为准。

## Feature Overview (功能一览)

**现在**　#798 的监督者连续四次指出跨仓依赖编辑入口拒绝写入。每次检查后，原执行者都负责下一轮修复，直到预算耗尽。监督者即使知道怎么改，也没有选择自己动手的入口。

**改动**　让 Agent 在本轮获准的选项中决定下一步。第一次就可以自己修，也可以多次交回原执行者。历史缺口和剩余额度帮助判断，次数不决定谁来修。

**范围**　先用于 PRD 交付检查，同时让自定义 Agent 节点按需复用。保留只读审核、独立复核、现有预算和人工接管。

- **谁来修**（FR-1、FR-2）让节点依据现场选择，工作流作者决定开放哪些动作。
- **谁能写、谁能放行**（FR-3、FR-4）有权的执行会话才能改动，修改后重新检查。
- **为什么停止**（FR-5）区分主动求助、请求被拒、执行异常和预算耗尽，保留可恢复的进度。

# Part A · 人审层 (Review Layer)

## 1. Introduction & Goals

### Problem Statement

维护者希望监督者发现具体缺陷时能直接处理。比如 #798 的跨仓编辑入口和验收记录来源是两个问题。监督者可以判断哪些修改已有充分依据，哪些需要人做业务决定。再等两轮不会自动补足缺少的信息。

### Interpretation (解读回显)

| 验证方式 | 输入 / 操作 | 期望观察到的结果 |
|---|---|---|
| 👀 人审 + 自动验证 | 监督者首次定位到可修复的编辑缺口，选择自己修复 | 监督者在新的可写会话中修复，原检查会话保持只读，另一会话复核修改后的结果才能放行。 |
| 🤖 自动验证 | 在自定义工作流中对相同缺口先选原执行者返工，再选授权同伴修复，另跑一例持续选择原执行者 | 每次由选定的人执行，重复次数不会自动换人，未启用该能力的旧流程保持原行为。 |
| 👀 人审 + 自动验证 | 对照运行主动求助、越权委派和最后一次修复中断三个场景 | 求助时能看到具体待决问题，越权时无人写入，中断恢复不重复派发也不重置预算，三者都不会误报通过。 |

以上行为逐条作为验收条件。修正行为时同步修正对应验收预期。

**我默默定了这些**

- “自己修”沿用做出判断的 Agent 和模型预设，交接缺口、依据和当前工作，另开有写权限的会话。没有可写授权时不提供该选项。
- 工作流作者可缩小可选范围。委派仅允许从当前获准的执行者中选一位，同一时刻只允许一位写入。
- 新版内置 PRD 检查启用自主选择。存量运行沿用启动时的定义，自定义节点按需启用。

**我理解为不做**

- 不按重复次数自动升档，不绑定特定模型，不额外增加一轮询问谁来修。
- 不替 #798 实现跨仓功能，不重跑线上任务，不调整合并权限。

- [x] 我确认上述行为和范围。

### What The User Gets

维护者按原方式启动任务，遇到返工时可以核对谁提出了修复、谁实际动手、改完后谁复核。需要人介入时能直接看到缺哪项决定，以及哪些工作已经保留。

### Measurable Objectives

同一缺口既能首次自修，也能连续交回原执行者。两个场景均按当轮决定执行。越权写入、重复派发和凭自述放行均为零。实际节约多少轮次与费用，需以同类任务的合格交付记录评估。

## 2. Human Review Map (介入与风险地图)

### 决策一 · 谁能从检查转为写入？

请确认是否允许监督者从首次检查开始自行选择动手，并只在本次任务原有授权内委派？这样可能更早使用费用较高的执行者，仍受总预算限制。

- [x] 允许在授权范围内自主选择。检查会话始终只读，动手修复者不能自行签发通过。

**验收**　对照首次自修与越权委派的记录，确认谁实际写了文件、谁复核，以及被拒后没有其他人悄悄代写。

### 自动门禁

执行器自动核对连续返工、旧流程兼容、重复派发、剩余额度、检查失败和人工接管。审核故障按运行事故记录，不要求维护者替系统排查产品缺陷。

### 本次明确不涉及

不默认开放全部节点，不授予额外的发布、推送、合并或远端写入权。

## 3. Usage And Impact After Implementation

- **任务维护者**照常启动任务。通过现有运行详情和日志查看选择、实际接手人与结果。主动求助时按原有解除阻塞流程补充决定。接管后自动任务停止写入。
- **工作流作者**为支持该能力的节点选定可用动作、委派对象和后继路径。未配置的节点继续按原定义执行。
- **审核者**复核最新产物，看到修复完成仍需查看独立检查结论。

### Impact On Existing Behavior

既有命令、界面入口、人工接管和验收标准保持不变。工作流中已明确指定修复人的限制仍然有效。

## 4. Requirement Shape

- Actor: 任务维护者、工作流作者、审核者。
- Trigger: 已启用选择能力的节点完成一次判断，有足够证据通过或需要下一步处理。
- Expected behavior: Agent 选择本轮动作，系统在授权和预算内执行并复核。
- Scope boundary: PRD 检查及显式接入的自定义 Agent 节点。其他流程不自动改变。

# Part B · 执行器层 (Build Layer)

## 5. Repository Context And Architecture Fit

- 当前基线含 #859。[PRD 交付复查](../../docs/architecture/prd-delivery-metrics.md)与 [prd-convergence](../pending/P0-FEAT-20261230-094253-prd-convergence.md) 已提供缺口历史和关联项。复用事实，不将次数映射为路由。
- 内置 `commit-stages` 中 `delivery.prd` 是工具节点。它通过 `PrdClaim.confirm_implementation` 调用 `readonly_supervisor` 进行判断，未通过沿 `retry` 边回到 `delivery.implement`，修复调用使用 `req.selected_agent`。接入点是其中的 Agent 决策与下一次写调用。工具本身不获得写权限。`ensure_prd_delivery_ready` / `confirm_implementation` 另有两处非主决定调用点：`agent_runner_delivery_closeout.py`（可回滚收尾重验）和 `agent_runner_local_commit_reuse.py`（无活跃提交写图，仅只读复查）。
- [既有审核修复路由](../archive/P1-FEAT-20260917-102125-stage-repair-agent-routing.md) 已支持 self、executor 和注册名。PR 后监督与 PRD 完整性检查是不同路径。复用 `resolve_repair_agent` 的名称解析与 `verifier_led_repair.py::can_agent_write_in_run_profile` 的可写授权校验（前者不检查写权限），不把 PR 后开关、权限或额外次数带入本阶段。
- [独立验证发现者修复](../pending/P1-FEAT-20261223-003928-verifier-led-repair.md) 的 PRD 仍在 `tasks/pending/`，但对应代码（`verifier_led_repair.py` 及 `commit-stages.json` 中的 `delivery.repair` 节点）已在当前主线。[返工失败证据](../pending/P0-FEAT-20261218-160406-recovery-failure-evidence.md) 处理证据截取。本需求不依赖它们，不改独立验证器的决策职责；新增的 `prd --retry--> implement` 路径须与既有 `verifier --repair--> repair` 隔离，不得误读或覆盖 `read_latest_node_outputs("repair")`。#798 仅作脱敏场景。
- 依照 [工作流指南](../../docs/guides/configurable-workflows.md) 和 [WORKFLOW-001/002](../../docs/checks/runner/execution.md)，能力声明与连线归工作流，核心用例解析决定和执行授权，调用现有执行器。注意 `workflow_loops.py` 的显式 `loops` 仅允许 `tool.completion_check` 作为检查节点，因此自定义 `agent.lifecycle` 自主返工环采用带有限 `max_activations` 的普通有环边。No frontend impact。既有运行详情展示节点输出和调用记录，无新增页面、控件或专属渲染。

## 6. Recommendation

### Recommended Approach

在现有 Agent 回复中附带一个可选的结构化决定。共享“可选动作、选择结果、实际派发”契约，业务节点仍各自判断什么算完成。使用现有工作流边推进，保持一次检查只调用一次判断模型。

### Proposed Solution Summary (实现机制)

能力提供者声明支持的动作，工作流作者通过节点参数与连线限定可选范围。运行时依据冻结定义、真实执行身份、当前权限和预算给出有效菜单。Agent 选择后，宿主把经校验的选择交给既有路径，写动作到达授权执行节点时再次检查。只在现有节点输出、调用记录和检查点保存必要事实。

### Alternatives Considered

固定失败次数换人会错过首次可修的机会，也会干扰有进展的返工。只放宽监督提示无法让只读会话安全写入。单独增加调度服务或模型裁判会带来重复计费和第二套恢复状态。

## 7. Implementation Guide

This section is a living implementation guide based on current repository analysis. If implementation discovers additional affected files, hidden dependencies, edge cases, or a better path, update this PRD before proceeding.

### 7.1 Core Logic

**动作契约**　下表是语义约定。沿用当前节点的成功凭据与失败协议。动作来自本次成功结束的 Agent 最终结构化回复，禁止从工作树、日志、提示词引用、历史评论或自由文本提取指令。

| 动作 | 由 Agent 提供 | 宿主行为 |
|---|---|---|
| `pass` | 本节点原有的通过证据 | 仅在原检查成立时走成功边。PRD 仍需有效实现路径，缺口与通过并存视为无效。 |
| `retry` | 缺口、依据、下一步 | 交还原实际执行者，保留原会话恢复规则。 |
| `repair_self` | 可独立修复的范围与依据 | 用本次实际判断者的身份和匹配的模型设置启动独立写会话。 |
| `delegate` | 一个菜单内目标及选择理由 | 经授权后解析为指定执行者，加载其预设，禁止跨执行者继承会话或模型参数。 |
| `blocked` | 尚缺的决定或权限、已完成部分、恢复所需输入 | 沿现有阻塞路径保留现场与可回答的问题，不再自动返工。 |

1. **提供选项。** 沿用能力目录与节点 parameters，声明可选动作及受限委派候选。只有支持的节点能启用，定义校验拒绝无法执行的组合。冻结选项是上限，权限撤销即时生效。可用执行者由宿主提供，注册成功本身不代表获准写入。无合法写路径时仅允许可用的非写动作。不得让 Agent 返回任意命令、路径、模型参数或工作流目标来控制执行。
2. **自主判断。** 把当前缺口、已做尝试、剩余预算、风险和获准目标放进已有调用。节点指令说明可以首次自修、持续交回或委派，也可以在业务决定确实缺失时求助。重复次数、无进展信号仅供参考，保留现有硬预算及安全停止。没有额外决策调用。既有换会话策略不能覆盖合法的执行者选择。
3. **兼容 PRD 检查与非主决定调用点。** 旧成功证明与旧 `UNKNOWN` 按原语义处理。新版可在 `UNKNOWN` 的缺口结构旁携带失败动作、依据及可选目标，保留 #859 的 `id`、`related` 和长度边界。不能再仅凭 `parse_findings()` 是否为空判断合法性：须用独立结构化字段区分“旧回复未带动作”与“新回复携带非法动作/缺目标/冲突决定/`pass` 与缺口并存/超长截断”。新增动作字段纳入总长预算（若超出原 4096 字符上限则显式标为解析失败，不静默吞成旧格式）。非零退出或超时均不得授权写入或通过，输出可诊断的拒绝或运行事故。无权、无预算、目标失效时不静默改派。`agent_runner_delivery_closeout.py`（收尾重验）和 `agent_runner_local_commit_reuse.py`（复用已有提交）调用 `confirm_implementation()` 时不具备主决定写返工权，不得接受 `repair_self`/`delegate` 或覆盖前序 `prd` 决定。
4. **复用工作流与存量定义兼容。** PRD 修复沿现有返工边向写节点传递本轮决定，阻塞沿定义明确的停止路径处理；`_STAGE_PARAMETERS[("commit-stages", "delivery.prd")]` 同步声明新增参数。自定义 `agent.lifecycle` 通过同一契约、能力目录新增的可选动作参数与结果输出（`retry`/`repair_self`/`delegate`/`blocked` 或对应结构化决定输出）和已有可重复激活的执行节点完成路由（使用带有限 `max_activations` 的普通有环边，不走要求 `tool.completion_check` 的显式 `loops`），绑定原执行者与复核路径，无 Issue 时在运行内记录待决问题，不能依赖 PRD 字段或 GitHub 标签。分支由冻结连线决定，禁止按节点名或 Issue 号分派。现有诊断动作 `continue/switch/wait`、本地批量恢复和独立 verifier 协议保持各自边界。`commit-stages.json` 变更后，`matches_delivery_definition()` 默认只豁免空 `run_budget`/`loops`，存量运行（当前 `builtin-v5`）必须在 `workflow.py`、`delivery_continuation.py`、`workflow_bound_steps.py`、`recovery_evidence.py` 中明确按旧版冻结定义继续执行并拒绝静默升图（对应 `RECOVERY-012`）。
5. **写入、会话隔离与复核。** `readonly_supervisor()`（或新增结构化包装函数）必须连同文本一起返回本次实际解析的 `supervisor_agent` 与 `model_selection`，避免在写节点重解析导致身份/模型漂移。将实际判断者、原执行者、最新产物、缺口和验收依据交给修复节点。先用 `can_agent_write_in_run_profile()` 校验目标 `run` profile 的真实写权限，再用 `resolve_repair_agent()` 解析名称，禁止在身份缺失时猜测原执行者。`CommitWorkflowNodes.implement()` 当前在 `__init__` 按 `request.selected_agent` 固定 `self.model_selection` 并默认续传 `PHASE_IMPLEMENTATION` 会话；执行 `repair_self` 或 `delegate` 时必须：① 仅该次激活使用所选 `agent` 与匹配的 `model_selection`（不污染全局 `req.selected_agent` 或 `self.model_selection`）；② 强制 `resume_session_id=None` 且**不得覆写**原执行者的 `PHASE_IMPLEMENTATION` 会话记录；③ 下一轮若从 `check`/`evidence`/`commit`/`verifier` 再次 `retry`，仍按原策略交回 `req.selected_agent` 并保留原会话。派发前核实执行权、租约（如适用）、预算、工作树版本和人工接管。共享既有轮次、激活、时限及适用的费用限制。写完重新跑原检查，新只读会话核对最新产物，保留后续独立 verifier 和发布条件。写会话的成功自述无放行效力。
6. **中断与审计。** 将运行、节点激活、本次判断和实际调用关联。分别记录请求、获准、实际启动、结束或拒绝、脱敏原因及剩余额度。保存调用前先占用既有预算并记录派发状态。恢复时先对账，现场不明则暂停，无重复写入或额度重置。人工接管、执行权丢失后禁止继续派发或交付。预算耗尽按原失败语义保存 WIP，区别于主动求助。

### 7.2 Change Impact Tree

除下列原定位，实施时把内置单轮决定及调用分别下沉到 `prd_repair.py`、`commit_recovery_invocation.py`，自定义执行下沉到 `workflow_repair.py`。补齐本机覆盖加载、尝试身份、普通边来源、独立运行身份、冻结定义转交及单次时限测试。配置模型放在 shared，核心决定校验留在 use_cases。

```text
Core
├── src/backend/core/use_cases/repair_decision.py [新增] 共享动作契约、菜单构建、校验与诊断结果（避免继续膨胀 >1000 行的现有文件）
├── src/backend/core/shared/models/workflow.py [修改] 兼容旧版 builtin-v5 冻结定义摘要（RECOVERY-012）
├── src/backend/core/use_cases/workflow_definitions.py [修改] 能力与参数校验（含自定义有环边约束）
├── src/backend/core/use_cases/workflow_execution.py [修改] 冻结定义、派发与重放（注意现有 1057 行，新逻辑优先下沉）
├── src/backend/core/use_cases/workflow_bound_steps.py [修改] _STAGE_PARAMETERS 放行 delivery.prd 新参数与旧图匹配
├── src/backend/core/use_cases/delivery_continuation.py [修改] 核对旧版冻结定义续跑兼容
├── src/backend/core/use_cases/recovery_evidence.py [修改] 核对旧版冻结定义证据匹配
├── src/backend/core/use_cases/agent_recovery_diagnosis.py [修改] readonly_supervisor 返回实际判断者身份与 model_selection
├── src/backend/core/use_cases/agent_runner_prd_claim.py [修改] 保留核实依据、结构化动作与判断者身份
├── src/backend/core/use_cases/prd_findings.py [修改] 区分旧回复无动作与新回复非法动作/超长截断（保留 #859 边界）
├── src/backend/core/use_cases/commit_workflow_nodes.py [修改] 单轮覆盖身份/模型与会话隔离（注意现有 1030 行，新逻辑优先下沉）
├── src/backend/core/use_cases/agent_runner_delivery_closeout.py [修改] 收尾重验禁用写动作路由且不覆写前序 prd 决定
├── src/backend/core/use_cases/agent_runner_local_commit_reuse.py [修改] 无写图入口仅接受只读通过/失败
├── src/backend/core/use_cases/agent_runner_agent_selection.py [修改] resolve_repair_agent 名称解析
└── src/backend/core/use_cases/verifier_led_repair.py [复用] can_agent_write_in_run_profile 可写授权校验
Engine
├── src/backend/engines/agent_runner/workflow_capabilities.py [修改] agent.lifecycle 可选动作参数与结果输出声明
├── src/backend/engines/agent_runner/workflow_capability_executors.py [修改] 自定义 agent.lifecycle 菜单注入、决定解析、单轮覆盖与输出（注意现有 1040 行，新逻辑优先下沉）
└── src/backend/engines/agent_runner/templates/workflows/commit-stages.json [修改] 新版参数与连线（保留 builtin-v5 存量兼容）
Tests
├── tests/test_workflow_owned_delivery.py [修改] 交付回放
├── tests/test_workflow_execution.py [修改] 通用节点与旧快照
├── tests/test_delivery_continuation.py [修改] builtin-v5 存量冻结定义兼容
└── tests/test_agent_recovery_diagnosis.py [修改] 只读、实际身份返回与恢复
Docs & Skill
├── docs/guides/configurable-workflows.md [修改] 给出可运行的非 PRD 示例（普通有环边 + max_activations）
├── docs/guides/agent-runner.md [修改] 选择与派发的区别
├── src/backend/engines/agent_runner/templates/skills/kedacode-operator/references/workflow.md [修改] 同步 agent.lifecycle 参数/输出与 run-show 字段
└── mkdocs.yml [核对] 现有指南导航
```

### 7.3 Executor Drift Guard

```bash
rg -n 'readonly_supervisor|confirm_implementation|ensure_prd_delivery_ready|resolve_repair_agent|can_agent_write_in_run_profile|prd_failure_streak|recovery_task' src/backend/core tests
rg -n 'matches_delivery_definition|_STAGE_PARAMETERS|agent\.lifecycle|delivery\.prd|delivery\.implement|delivery\.repair|on_result' src/backend/engines/agent_runner src/backend/core/use_cases src/backend/core/shared/models
```

逐一核对正常提交、收尾重验、复用已有提交、恢复和自定义入口。没有执行权的复查入口（`agent_runner_delivery_closeout.py`、`agent_runner_local_commit_reuse.py`）不得凭同名能力启动写入。确认 `prd --retry--> implement` 与既有 `verifier --repair--> repair` 互不干扰。按 RECOVERY-012 对照 `builtin-v5` 旧冻结摘要。同步更新随包 `kedacode-operator` 的 `references/workflow.md` 与指南。

### 7.4 Flow Or Architecture Diagram

```mermaid
flowchart TD
    A[宿主提供可用动作和证据] --> B[Agent 在原调用中选择]
    B --> C{核对当前决定}
    C -->|通过且原证明成立| D[继续原流程]
    C -->|主动求助| E[记录待决问题]
    C -->|无效或越权| F[拒绝并记录原因]
    C -->|返工、自修或委派| G[写节点核实目标与执行权]
    G -->|允许| H[单个执行者修复]
    G -->|不足或状态不明| F
    H --> I[原测试与新会话复核]
    I --> A
```

复核是下一次判断本身，不重复调用。下图表示冻结参数和节点输出的逻辑关系，复用运行记录，无新表或迁移。

```mermaid
erDiagram
    WORKFLOW_NODE ||--o{ NODE_ACTIVATION : activates
    NODE_ACTIVATION ||--o| REPAIR_DECISION : records
    REPAIR_DECISION ||--o| REPAIR_INVOCATION : authorizes
```

### 7.5 Risk Classification Register

| 变化 | 风险 | 边界与确认 | 证据 |
|---|---|---|---|
| 只读判断者转为执行者、重新放行 | R3 | §2 决策一。不能越权或自证 | rv-1 |
| 自定义节点选择与旧定义兼容 | R2 | 在已授权集合内改变执行顺序，自动对照 | rv-2 |
| 越权、停机与并发接管 | R3 | §2 决策一。避免重复执行和误放行 | rv-3 |

No interactive prototype file changes in this PRD.

### 7.6 Realistic Validation Plan

实施期从最终候选树准备隔离 HOME、临时 Git 仓库 demo、bare 远端、真实工作树、运行库和可领取的合成 Issue 1。把候选 kc 安装到隔离 PATH。以下命令均在已隔离的 demo 根目录运行，禁止指向实际工单。每例重建现场，先反例后正例。仅在外部 Agent CLI 与 GitHub 边界使用有状态替身，按输入计划生成独立回复和文件变更，遇到未知参数立即失败。保留进程参数、角色、会话、工作目录及文件摘要的脱敏探针。回放验证路由能力，不预言真实模型会选哪条路。

```yaml
- id: rv-1
  behavior: "监督者首次定位到可修复的编辑缺口，选择自己修复"
  expected: "监督者在新的可写会话中修复，原检查会话保持只读，另一会话复核修改后的结果才能放行。"
  reviewer: human
  presentation: "rv-1.md 展示首次判断、实际写入者、补丁和独立复核的会话对照，并列出反例被拦截的位置。"
  real_entry: "kc run --repo-id demo --issue 1"
  mock_boundary: "脱敏重现 #798 的编辑拒绝行为。仅替换外部 Agent CLI 和 GitHub，执行真实编辑回读测试、工作流、Git 和验证流程。"
  tier: R3
  test_layer: e2e
  required_for_acceptance: true
  critical_value_source: "首轮监督进程的原始结构化决定、实际执行命令及预设、修复前后编辑回读结果与树摘要。"
  must_cross: "冻结提交图 → 只读监督 → 返工边 → 授权写会话 → 真实测试 → 新会话核实 → 原独立验证。"
  forbidden_bypasses: "禁止预置修复结果、复用写会话签发通过、用旧提交的报告或角色标签代替真实调用。"
  fresh_state_probe: "新进程重读调用账本，检出最终提交运行编辑保存回读，核对复核与最终版本一致；若 `repair_self` 后再次触发普通 `retry`，核对原执行者的 `PHASE_IMPLEMENTATION` 会话未被覆写且仍交回 `req.selected_agent`。"
  final_tree_evidence: "rv-1.md 绑定候选树、工作流版本、两组运行号与探针摘要，相关改动后重采。"
  negative_control: "同一命令下令写入替身只报告成功而保留编辑拒绝，另测缺口同时声称通过。"
  expected_fail: "未修复版本不能放行，冲突回复不能发起写入。"
- id: rv-2
  behavior: "在自定义工作流中对相同缺口先选原执行者返工，再选授权同伴修复，另跑一例持续选择原执行者"
  expected: "每次由选定的人执行，重复次数不会自动换人，未启用该能力的旧流程保持原行为。"
  reviewer: verifier
  real_entry: "kc workflow run repair-demo --repo . --json"
  mock_boundary: "仅替换 Agent CLI。使用真实定义装载、生命周期解析和运行库，不创建 Issue。"
  tier: R2
  test_layer: e2e
  required_for_acceptance: true
  critical_value_source: "冻结的 repair-demo 定义、每次相同缺口的实际回复、原执行者与获准目标的进程记录。"
  must_cross: "定义校验 → 自定义 agent.lifecycle → 共享动作解析 → 结果边 → 实际修复进程 → 重新检查产物。"
  forbidden_bypasses: "禁用 PRD 专用输入、直接调用解析函数、按节点名称分支或从日志推断下一步。"
  fresh_state_probe: "另启 kc 读取 run-show，逐轮匹配外部进程探针、实际产物和剩余预算，并读取旧版本保存的运行。"
  final_tree_evidence: "rv-2.md 保存候选树、旧新定义摘要、运行与调用顺序。改动解析或模板后重采。"
  negative_control: "保持代码、输入与预算相同，只移除委派能力再请求原目标。另以旧定义、旧 UNKNOWN 和无决定的原有节点回放。"
  expected_fail: "禁用委派后不能启动同伴，旧定义不能意外获得新权限。"
- id: rv-3
  behavior: "对照运行主动求助、越权委派和最后一次修复中断三个场景"
  expected: "求助时能看到具体待决问题，越权时无人写入，中断恢复不重复派发也不重置预算，三者都不会误报通过。"
  reviewer: human
  presentation: "rv-3.md 并排展示求助问题、请求与实际派发差异、恢复后的调用次数和剩余额度。"
  real_entry: "kc run --repo-id demo --issue 1"
  mock_boundary: "仅由外部 Agent CLI 和 GitHub 替身产生请求、权限变化与失联时序。通过外部进程中断并用相同入口恢复。"
  tier: R3
  test_layer: e2e
  required_for_acceptance: true
  critical_value_source: "当前授权列表、租约及人工接管记录、调用前检查点、修复进程启动探针、Git 写入记录。"
  must_cross: "选择 → 授权复查 → 等待或预算记账 → 中断对账 → 恢复或停止 → 最终状态。"
  forbidden_bypasses: "禁止手改账本、仅查退出码、以请求代替派发、把超时当作业务阻塞或从历史输出提取授权。"
  fresh_state_probe: "新进程读取运行库、工作树与远端引用，对照每个请求的实际启动次数、未决问题和停止原因。"
  final_tree_evidence: "rv-3.md 绑定最终候选树、冻结定义、各分支运行号与脱敏时序。派发或恢复改动后重采。"
  negative_control: "分别注入未获准但已注册的目标、日志内伪动作、缺字段、非零退出、派发前人工接管及最后一次写入后回执丢失。"
  expected_fail: "无有效授权时新增写调用为零，已派发且结果未知时不能再次派发，零预算不能换人继续。"
```

rv-2 使用指南交付的完整示例文件（采用带有限 `max_activations` 的普通有环边，不使用要求 `tool.completion_check` 的 `loops`），准备时运行 `kc workflow apply --create --file repair-demo.json --repo .`。不同版本使用独立现场。读回时将运行返回的实际 ID 存入 RUN_ID，执行 `kc workflow run-show "$RUN_ID" --repo . --json`（因 `needs_reconciliation` 与 `cancelled` 的退出码仍可能是 0，断言以 `run-show` 持久化状态与输出为准，不单凭 CLI 退出码判断）。按 WORKFLOW-001 再分别只改指令、结果边，核对实际提示与下一节点。按 WORKFLOW-002 将旧决定放进失败文本，确认不影响本轮动作。

故障排查从冻结菜单、真实回复、目标授权、调用身份、检查点依次核对。补充运行 `just test` 和 `uv run pytest tests/test_workflow_owned_delivery.py tests/test_workflow_execution.py tests/test_delivery_continuation.py tests/test_agent_recovery_diagnosis.py -q`。真实模型效果实验单列，固定样本和预算，记录实际选择、费用、合格交付及人工接管，不要求模型每次选择自修。无需外部资料。

## 8. Delivery Dependencies

- Depends on tasks/issues:
  - none
- Gate type: none
- Sequence: via-main
- Notes: #859 所需基础已在当前主线。#798 是行为样本，独立 verifier 的接续修复另有范围，无需等待其他工单。

## 9. Acceptance Checklist

### 9.1 人读呈递区（Human Review Surface）

无主演示。交付物是执行记录与补丁，界面无改动。下表内容已汇入 [人审清单](../evidence/P1-FEAT-20261230-112630-agent-repair-decisions/human-review-checklist.md)。

| 顺序 | 呈递物 | 重点核对 |
|---|---|---|
| 1 | [三组停止记录](../evidence/P1-FEAT-20261230-112630-agent-repair-decisions/rv-3.md) | 能否直接回答求助问题，越权请求是否零写入，恢复是否重复启动 |
| 2 | [首次自修对照](../evidence/P1-FEAT-20261230-112630-agent-repair-decisions/rv-1.md) | 判断者、实际写入者、复核者及最终版本能否一一对应 |

rv-2 的兼容性和路由矩阵由 verifier 核对，异常时列入人审清单。

### 9.2 Acceptance Evidence Package

证据目录为 `tasks/evidence/P1-FEAT-20261230-112630-agent-repair-decisions/`。已生成[验证计划](../evidence/P1-FEAT-20261230-112630-agent-repair-decisions/P1-FEAT-20261230-112630-agent-repair-decisions.verification-plan.md)、rv-1 至 rv-3、[证据报告](../evidence/P1-FEAT-20261230-112630-agent-repair-decisions/P1-FEAT-20261230-112630-agent-repair-decisions.evidence-report.md)、[独立复核报告](../evidence/P1-FEAT-20261230-112630-agent-repair-decisions/P1-FEAT-20261230-112630-agent-repair-decisions.verifier-report.md)及本地 evidence.json。原始日志和隔离脚本仅存本地，清单开头标明模拟边界和未验证项。

### Human-Confirmed

- [ ] 维护者确认首次自修后的独立复核、被拒与求助记录符合 §2 的权限决定。（rv-1、rv-3）

### Architecture Acceptance

- [x] PRD 和非 PRD 路径复用同一决定契约和路由，没有按节点名称、模型或次数写死的接管逻辑。 [证据](../evidence/P1-FEAT-20261230-112630-agent-repair-decisions/P1-FEAT-20261230-112630-agent-repair-decisions.evidence-report.md)

### Dependency Acceptance

- [x] 核对主线依赖和相邻 PRD 范围，无新增交付前置。 [证据](../evidence/P1-FEAT-20261230-112630-agent-repair-decisions/P1-FEAT-20261230-112630-agent-repair-decisions.evidence-report.md)

### Behavior Acceptance

- [x] FR-1 首次自修、连续返工、委派、通过及主动求助均有实际路径。（rv-1 至 rv-3） [证据](../evidence/P1-FEAT-20261230-112630-agent-repair-decisions/rv-1.md)
- [x] FR-2 非 PRD 节点可复用，冻结定义、旧回复和禁用对照符合预期。（rv-2） [证据](../evidence/P1-FEAT-20261230-112630-agent-repair-decisions/rv-2.md)
- [x] FR-3 权限、目标、身份、会话与人工接管限制有效。（rv-1、rv-3） [证据](../evidence/P1-FEAT-20261230-112630-agent-repair-decisions/rv-3.md)
- [x] FR-4 修复消耗已有预算，独立复核最新产物，中断无重复执行。（rv-1、rv-3） [证据](../evidence/P1-FEAT-20261230-112630-agent-repair-decisions/rv-1.md)
- [x] FR-5 记录能区分意向、实际派发、求助、拒绝和执行事故。（rv-3） [证据](../evidence/P1-FEAT-20261230-112630-agent-repair-decisions/rv-3.md)

### Documentation Acceptance

- [x] 使用指南含有效示例、升级兼容、授权说明和拒绝原因，核对导航及随包说明。 [证据](../evidence/P1-FEAT-20261230-112630-agent-repair-decisions/P1-FEAT-20261230-112630-agent-repair-decisions.evidence-report.md)

### Validation Acceptance

- [x] 隔离环境中真实 kc run 与 kc workflow run 通过三组正反例，新进程复查实际调用、产物与预算。 [证据](../evidence/P1-FEAT-20261230-112630-agent-repair-decisions/P1-FEAT-20261230-112630-agent-repair-decisions.evidence-report.md)
- [x] 本地测试和专项测试通过，最终树证据齐备，受控回放与模型效果结论分开记录。 [证据](../evidence/P1-FEAT-20261230-112630-agent-repair-decisions/P1-FEAT-20261230-112630-agent-repair-decisions.evidence-report.md)

### Delivery Readiness

- [x] 最终交付与解释一致，完成独立验证、证据呈递和归档核对。验证受阻按仓库规则保留未核实项。 [证据](../evidence/P1-FEAT-20261230-112630-agent-repair-decisions/P1-FEAT-20261230-112630-agent-repair-decisions.verifier-report.md)

## 10. Functional Requirements

- FR-1: Agent 在原判断调用内选择 pass、retry、repair_self、delegate 或 blocked 中本轮可用的动作。首次即可自修，重复缺口不强制换人。
- FR-2: 共享能力由节点声明，工作流限定动作和目标。内置 PRD 检查与自定义 Agent 节点复用，旧定义和原有回复保持兼容。
- FR-3: 宿主校验决定来源和当前权限。只读审核不变，实际写入限于授权目标、独立会话及当前任务。非法请求不得静默转派。
- FR-4: 执行共享预算并对账恢复。修复后重跑原验证，在未参与写入的新会话复核最新版本，原发布条件保持有效。
- FR-5: 通过既有记录区分请求与执行。主动求助说明缺少的具体输入，拒绝、事故、预算耗尽和人工接管按各自语义停止或恢复。

## 11. Non-Goals

不改造全部工作流，不增加接管次数阈值、额外模型裁判、独立调度服务、配置页面或跨任务执行权。不把合成回放作为真实模型节约成本的证明。

## 12. Risks And Follow-Ups

判断者可能频繁选择高成本模型，也可能持续交回原执行者。沿用既有总预算，观察同口径的每次合格交付成本、返工次数和人工介入率。若实际结果恶化，先检查提示、可选目标和权限配置。回退时对新运行关闭节点选项，旧运行按冻结版本及当前权限处理。

## 13. Decision Log

| 决策 | 选择 | 放弃的方案 | 理由 |
|---|---|---|---|
| 谁决定何时接管 | Agent 在本轮选择 | 连续两次失败自动切换 | 保留首次自修和持续返工的自由 |
| 谁实际写入 | 授权节点独立执行 | 放开只读监督会话 | 保留审核边界和独立复核 |
| 如何复用 | 共享选择契约与冻结连线 | 在 PRD 函数内特判或新增调度服务 | 自定义节点可复用，保留既有预算与记录 |
| 如何决定下一步 | 同次判断返回动作 | 每轮另起模型做裁判 | 减少调用成本和上下文丢失 |

### Final Reconciliation

- Interpretation: 维护者已确认 §1 行为范围与 §2 权限决策（2026-12-30），同意内置 `delivery.prd` 与自定义 `agent.lifecycle` 同期落地。
- Public behavior and contracts: 内置 v6 与显式启用的自定义 review 共享五种动作。通过仍需原证明。旧 UNKNOWN 与 v5 保留原路径。动作只授予单轮，写权限派发前重查。
- Related PRD status: 已核对主线 #859 缺口历史、独立 verifier 修复及失败证据范围。相邻 PRD 的归档状态未更改，不新增交付依赖。
- Requirements and risks: FR-1 至 FR-5 已按 rv-1 至 rv-3 及专项核对。模型效果、生产平台、跨机和 Windows 未测，独立确认仅覆盖未提交候选树。
- Reconciled differences: 没有按次数强制接管。本机覆盖入口允许显式委派；旧回复同样在派发前重新核权。候选树 verifier 已通过，保留 §9 人工项。

## Change Log

### 首次起草
- Type: scope
- Before: PRD 监督只能反馈缺口，返工默认回原执行者。
- After: 开放可复用的动作选择，由 Agent 自主决定，宿主执行权限和预算检查。
- Reason: #798 暴露重复返工时监督者无法直接选择修复的限制。
- Impact: 内置 PRD 交付检查与按需启用的自定义 Agent 节点。
- Review: 待审阅，未实施。

### 审查后补齐代码对齐与契约缺口（保留双路径同期落地）
- Type: scope
- Before: §7.2 漏列 `workflow_bound_steps.py`、`workflow_capability_executors.py` 等实际改动面，将 `agent_recovery_diagnosis.py` 与 `workflow.py` 标为 `[复用]`，未写清 `builtin-v5` 存量兼容、判断者身份返回、`PHASE_IMPLEMENTATION` 会话隔离、4096 字符边界、两处非主决定调用点及 `verifier --repair--> repair` 隔离。
- After: 确认保留内置 `delivery.prd` 与自定义 `agent.lifecycle` 同期落地，补齐上述全部代码对齐项、新增 `repair_decision.py` 避免继续膨胀超 1000 行的现有文件，并明确 `rv-2` 以 `run-show --json` 持久化状态断言。
- Reason: 实施前对照真实仓库代码发现的 4 项硬性缺口与边界细节，经维护者确认一次性落地。
- Impact: §5、§7.1、§7.2、§7.3、§7.6；不改变 Part A 行为预期与权限边界（Part A 仍待人工勾选确认）。
- Review: 维护者已于 2026-12-30 确认 Part A §1 行为范围与 §2 决策一，可开工实施。

### 实施与只读复核

- Type: evidence
- Before: 当前主线仅允许 PRD 缺口按旧策略回原执行者。
- After: 两条路径均可按本轮授权选择返工。新增结构化最终消息提取，兼容旧图与旧回复，单次写入保留预算和现场。
- Reason: 首轮审查发现旧回复授权刷新、单次调用时限与流式中间消息需要在真实派发入口验证。
- Impact: 本机覆盖可显式声明委派预设。受控回放、专项测试和独立只读复核已完成，未执行仓库提交或远程发布。
- Review: 仅 §9 Human-Confirmed 待维护者确认。
