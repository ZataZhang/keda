# PRD: 统一 Workflow 执行引擎，移除传统硬编码编排

> ✅ **交付前置**：无。依赖声明见 §8。
>
> ⏸️ **验收状态**：验证阻塞。代码随本次交付归档，未完成项见 §9 和 §13。

先看 §1 的六个例子和 §2 的升级选择。§5 给出代码审计清单，§9 定义何时可以宣布旧编排退出。

## Feature Overview (功能一览)

- 不配置也能看到默认交付流程，已有选择继续生效（FR-1）。
- 手动启动、后台领取和控制台启动遵守同一组约束（FR-2）。
- 交付、讨论、返工与发布恢复由工作流推进，删除原来的流程控制代码（FR-3、FR-4）。
- 升级保留历史、已完成成果和人工决定（FR-5）。

# Part A · 人审层 (Review Layer)

## 1. Introduction & Goals

### Problem Statement

今天，两张相同的普通工单，仅因其中一张指定了流程，系统就可能用两套不同的规则决定下一步。即使给仓库设置了默认流程，返工和发布恢复仍可另走一条路。修好一条路径上的等待问题，另一条路径未必受益。

### Interpretation (解读回显)

所有由 KedaCode 推进的任务都由工作流决定下一步。没有设置时自动使用随产品提供的流程。只要还有一条可执行的旧交付链，或某个节点内部仍能独立完成整条旧交付链，这次迁移就没有完成。

| 验证 | 操作 | 应看到的结果 |
|---|---|---|
| 👀 人审 + 自动验证 | 空白仓库从控制台启动普通工单 | 自动采用内置交付流程，能逐步查看进度，仓库无需新增配置 |
| 👀 人审 + 自动验证 | 同一批中一张指定了不存在的流程，另一张没有设置 | 前者说明原因并保持未认领，后者按内置流程继续 |
| 👀 人审 + 自动验证 | 升级时旧任务已经发布，但发布回执丢失 | 保留原成果并提示核对，确认前不再发布，确认后只补缺失步骤 |
| 👀 人审 + 自动验证 | 等待检查期间修改默认流程，重启后检查通过 | 原任务从等待处继续，仍指向原提交，新工单才使用新默认 |
| 🤖 自动验证 | 两个执行者同时领取同一工单 | 只有赢家执行，每项对外操作只发生一次 |
| 🤖 自动验证 | 开启托管维护后，后台在磁盘不足时领取默认和指定流程的工单 | 两次均未认领，恢复空间后能正常处理 |

**我默默定了这些**

- 普通交付使用内置 delivery。讨论沿用自己的触发条件，不能因仓库设置了交付默认值就开始写代码。
- 保留明确选择优先于默认值的规则。选择失效时只停止受影响的任务。
- 已存在的工作流沿用启动时的版本。旧历史缺少来源时仍显示未知。

**我理解为不做**

- 不取消现有合法的直发、聚合发布或人工接管，也不新增绕开审核的权限。
- 不改收费、团队共享、模型选择或流程编辑器布局。

- [ ] 我确认这段解读与行为样例准确表达了我的需求。

### What The User Gets

维护者只需查看一份运行记录就能知道任务为何等待、接下来做什么，以及修复后是否需要重新验证。

### Measurable Objectives

同一任务同时最多有一个有效执行者。六个例子全部通过。升级前已发布的成果零重复发布。旧交付链的可执行入口和实现均为零。

## 2. Human Review Map (介入与风险地图)

### 默认体验

建议未配置的仓库直接使用内置流程，首次运行无需初始化流程文件。风险是已有脚本依赖原来的输出和退出状态。

- [ ] 请确认：是否接受未配置的工单也显示内置流程，同时保留现有命令和退出语义？
- 验收：从新仓库启动能看见步骤和来源，错误选择不会悄悄换成默认流程。

### 升级时未完成的旧任务

建议能证明上一步结果时自动接续，无法核实时暂停该任务并提示该看哪条发布记录。这样少数旧任务需要人工核对，可避免重复提交或发布。

- [ ] 请确认：旧任务的发布结果不明时，是否接受先暂停核对，再继续缺失的步骤？
- 验收：断开发布回执后重启，原成果仍在，确认后也没有第二条合并请求。

其余兼容性、并发、删除清单和证据完整性由执行者与自动验证负责。

## 3. Usage And Impact After Implementation

- 仓库维护者从控制台待办创建并启动工单，或从命令行预览后执行。运行详情展示选中的流程及来源。临时选择不修改工单和仓库设置。
- 值班人员从后台队列查看等待原因，重启后查看同一次运行。遇到旧任务无法确认时，对照原工单和发布记录核对，使用已有恢复入口继续。人工已经接管或关闭的任务保持原决定。
- 现有仓库管理员无需复制默认流程。自定义流程、历史记录、原有权限和发布限制继续有效。已有脚本可继续按原方式判断结果。

## 4. Requirement Shape

- Actor：仓库维护者、值班人员、仓库管理员及其自动化脚本。
- Trigger：新任务启动、等待结束、失败恢复、升级后首次扫描。
- Expected behavior：一次选择、一个执行归属，按可追溯步骤完成或明确停下。
- Scope boundary：覆盖 KedaCode 的任务编排。进程管理、资源调度、单次工具调用和历史查询不承担流程决策。

# Part B · 执行器层 (Build Layer)

## 5. Repository Context And Architecture Fit

### 基线与审计方法

静态审计基于 ZataZhang/keda 的 main 提交 `e9468c89`（#622）。沿 API 入口、队列回调、能力注册、恢复扫描和模板逐项追踪。以下是源码事实和迁移建议，尚无新实现的运行证据。路径以 `src/backend/` 为根，省略的用例文件均在 `core/use_cases/`。

### 删除清单

| 现有控制点 | 删除边界与替代 | 完成证据 |
|---|---|---|
| agent_runner_orchestration_routing.py 的 _process_routed_issue | 移除仅 ready 且非 prd_target 才选图、未选择再调用 routing.process_issue 的分流。保留日志、进度和上下文 | 所有候选得到启动、续跑、等待或拒绝之一 |
| agent_runner_orchestration_queue_pass.py 的 process_issue 回调、agent_runner_orchestrate.py 的 _process_single_issue 转发链和 agent_runner_orchestration_runtime.py 的 _process_single_issue | 删除旧回调、转发、按 issue_kind 调度完整生命周期的实现。抽出仍需的恢复报告、租约与清理。run_issue_with_agent_fallback 仅保留单阶段换人能力，不得重跑整个 handler | 调用图和生产源码均找不到旧调度实现 |
| agent_runner_issue_handlers.py 的 _process_ready_issue、_process_running_rework、_process_blocked_resolution、_process_running_publish_recovery | 迁出单步操作后删掉四条跨阶段控制流，包括 direct_pr_cleanup 分支 | 逐场景提供节点轨迹，不得改名保留整段 |
| run_agent_execution_loop.py 的 execute_agent_request、run_agent_until_committed 与 agent_runner_supervisor.py 的 _run_supervisor_with_repair_loop | 清除跨实现、验证、返修、发布的循环及旧入口。检查 agent_runner_publication.py、recover_publish.py、supervisor_ci_resume.py 和旧 handler 的调用 | 失败到返修再验证可从图边还原，节点不能调用旧循环 |
| api/cli_parsed_commands/runner.py 的 _run_configurable_workflow | 移除重复选图、建运行和推进逻辑，留下参数验证、展示与退出码适配 | 预览与实际启动的选择、来源、准入一致 |

### 迁移清单

| 场景 | 当前差异 | 目标与保真要求 |
|---|---|---|
| 初次启动 | workflow_selection.py 无默认时返回 None。workflow_definitions.py 的 create 从内置模板复制 | 直接读取并校验随包模板，区分内置与仓库同名定义，不落仓库文件。保留手动、标签、仓库默认的优先级与权限复核 |
| 准入 | run_agent_daemon.py 仅在 hosted_maintenance_enabled 时传入磁盘检查。旧回调由 agent_runner_issue_admission.py 的 _process_issue_if_admitted 包装。选图后提前返回，未经过该包装 | 把适用的资源准入放在共享启动边界，核对上游已有检查。托管维护启用时 daemon 对两类流程都要执行磁盘准入，不把此配置扩展到普通 CLI，再测依赖、认领与并发 |
| PRD 与 Console | runner.py 解析 PRD 对应 Issue，但 prd_target 被排除。agent_runner_backlog.py 和 agent_runner_console.py 委托进程启动 | 保留目标解析、PRD 锁与定向范围。PRD 原本不读仓库选择，使用内置交付图，禁止借此放开非法组合。Console 按实际传入目标遵守同一规则 |
| 特殊发布 | 选图路径拒绝 aggregate、takeover 和非 normal 发布。agent_runner_batch_aggregate_queue.py 在队列末尾组合成果 | 合法旧模式用明确图入口或子图，保留 fast-merge、direct-pr、接管确认、失败清理。聚合保留成员归属，全部成功才验证并发布唯一总 PR。原本禁止的组合继续拒绝 |
| 讨论和验证 | run_agent_repositories_once.py 与 run_agent_daemon.py 另调 run_deliberation_phase。队列还先调 process_validation_gate | 盘点两种讨论触发语义，映射到 discussion 或等价图，保留原停止点，不擅自推进 PRD。验证扫描可保留事实采集，业务推进交给节点，删除独立阶段驱动 |
| 等待与监督 | process_resumable_workflows 已推进持久运行并排除所属 Issue。supervisor_ci_resume.py 对其他任务可直接启动监督循环 | 已归属运行只唤醒当前等待节点。无快照的旧监督任务按 §7.1 核对。保留 PR 身份、HEAD、锁与退避检查，移除另一套重试预算 |
| 历史与控制台 | console_store_workflows.py 从 invocation metadata 读取来源。创建弹窗仍展示“原流程” | 增加内置来源并映射人读名称，历史 unknown 不改写。保留旧运行详情、日志、成本、证据及人工操作入口 |

### 保留清单

- `workflow_execution.py` 的 WorkflowExecutionService、持久执行记录、快照、检查点、结果未知与人工响应。保留独立工作流和 digital_employee_actor.py 的已有引擎接入，复查无旁路。
- `engines/agent_runner/templates/workflows/delivery.json` 已包含认领、实现、验证、独立验证、交付门禁、审核、发布、CI、监督、修复和收尾。复用 discussion.json。模板存在不证明行为等价。
- `engines/agent_runner/workflow_capability_executors.py`、workflow_capability_supervision.py 与 pr_supervision_nodes.py 保留单步执行、单轮监督、修复和等待。保留 Git、worktree、凭据、验证器、锁、认领仲裁与执行权检查。
- `agent_runner_workflow.py` 包含权限、标签和标记函数，按职责保留。队列仍负责发现、公平性、并发和资源限制。禁止按文件名整批删除。
- API 只调用 core，由既有 factory 装配 engines 和 infrastructure。frontend-public 复用 Backlog 创建、标签编辑、运行详情与现有 API。无新增服务或独立调度器。

### Existing PRD Relationship

- 已归档 configurable-durable-workflows、standalone-workflows-and-command-nodes、#620 repository-and-issue-workflow-selection 提供引擎、独立入口和选择顺序。本项明确替换 #620 最后一档“原流程”，保留其余契约。#620 的受阻验收不能作为本项通过证据。
- pending 的 resume-fenced-daemon-claims 管失权恢复，tool-node-transient-recovery 管工具重试。沿用主线已有约束，不复制策略。node-composed-deliberation-and-sunset-planning-entries 管讨论节点内部组合及旧命令退出，本项负责消除独立调度轨道，两项共享 discussion 模板，集成时核对先合入者。
- standalone-workflow-memory-and-eval 负责独立任务记忆与评测，不阻塞执行统一。未发现已覆盖全部删除条件的 pending PRD，可独立开工。

## 6. Recommendation

### Recommended Approach

以同一份总 PRD 管理能力补齐、入口切换、旧链删除、最终复验。可分 PR 降低认领和发布回归风险，每次交付标明尚存旧入口，最后一次删除完成前保持 pending。

### Proposed Solution Summary (实现机制)

入口解析意图，core 统一判断新建或续跑，图决定下一步，能力执行一次有界操作。权限和发布安全条件独立于用户可编辑的图。复用现有执行服务与存储，减少维护两套恢复策略和重复排障的成本。

### Alternatives Considered

只改默认返回值成本低，但会触发特殊参数拒绝且保留恢复旁路。把旧流程包进一个节点仍有两套状态机。全量重写引擎则放弃既有快照和节点能力。三者均不采用。

## 7. Implementation Guide

### 7.1 Core Logic

1. **建立对照。** 在切换前对相同输入记录退出码、输出、标签、认领、PR 数、验证身份、恢复预算和事件顺序。对比普通单项、批量、多仓、PRD、讨论、返工、阻塞解除、发布恢复、直发清理、快速合并、聚合和接管。先在隔离环境重现未配置任务缺少 WorkflowRun。分支间对照用不同外部状态，禁止同一真实工单双跑。
2. **先判归属。** 以仓库身份和工单号查找当前执行权与活动运行。已归属则唤醒或报告占用，禁止重选图。无法读取归属时停该范围并告警，不能把读失败当成空结果。独立运行沿用其 run_id，不伪造工单。保留既有主机并发、依赖、人工终态、预算、磁盘、PRD 锁和认领失权约束。抢占失败不得再发布或写失败标签。
3. **新任务一次选择。** 对支持选择的普通工单按 manual → issue_label → repository_default → builtin_default。沿用最新标签事件和当前写权限校验。无设置才可取 get_builtin_template，校验入口和能力，不借同名仓库文件覆盖。配置错误、冲突、授权不明或内置包缺失时拒绝并提示。预览与执行共用只读解析，预览不建运行、不认领。认领前重读并比对来源和定义，变化则停止这次尝试。首次持久化定义、摘要及来源，继续使用原快照。
4. **补齐图。** 内置交付与讨论复用现有模板。特殊发布和旧状态续跑只允许受控业务入口，不开放任意跳节点。返工改变 HEAD 必须回到验证，原审核结论失效。聚合协调由图表达全部成员成功条件和唯一发布点。节点一次返回结果、等待、错误或待核对，跨节点跳转与重试由图和引擎负责。传输重试可保留，不能扩张业务预算。用户图不能解除授权、验证和安全发布限制。
5. **存量处理。** 已结束记录只读。旧进程仍持有效租约时等待其退出，切换前停止旧实例新领任务。无工作流快照的未完成任务先核对工单、执行权、worktree、提交、远端 PR 和最后成功标记。能够唯一证明状态时，在认领保护下幂等绑定一个运行，保留旧身份和证据引用，仅继续缺失步骤。外部调用是否成功未知时进入待核对，使用现有恢复入口重新读取事实，禁止自动重放。缺少对照依据不生成虚构成功节点。已有人工关闭、合并或接管决定优先。回滚先停止新调度并核对在途记录，禁止新旧版本并行消费。
6. **收尾。** 切断 §5 所列回调后实际删除旧实现、失效测试替身、临时开关和过时说明。CLI JSON 兼容增加来源，保留现有显式预览退出码 10 和等待退出码 5，普通队列等待按原聚合语义。Console 沿用现有弹窗、运行详情和历史入口，仅调整默认与来源文案。同步两份指南、导航与随包技能。记录判据、差异、剩余风险，不得以合入代替验收。

### 7.2 Change Impact Tree

以下为审计定位，执行时按引用补齐实际清单。标记“删除”针对注明符号，含共享职责的文件保留。

```text
src/backend/
├── api/cli_parsed_commands/runner.py [修改] 统一显式入口、预览和退出适配
├── api/routes/agent_runner_console.py [复核] 进程启动
├── api/routes/agent_runner_backlog.py [复核] PRD 启动与入队
├── core/use_cases/
│   ├── workflow_selection.py [修改] 选择、准入、唯一启动
│   ├── workflow_definitions.py [修改] 内置只读解析
│   ├── workflow_execution.py [修改] 恢复边界与受控续跑
│   ├── agent_runner_orchestrate.py [修改] 删除旧转发
│   ├── agent_runner_orchestration_queue_pass.py [修改] 删除旧回调
│   ├── agent_runner_orchestration_routing.py [修改] 删除回退
│   ├── agent_runner_orchestration_runtime.py [修改] 删除 _process_single_issue
│   ├── agent_runner_issue_handlers.py [修改] 删除四条编排
│   ├── agent_runner_issue_admission.py [修改] 保留资源检查
│   ├── run_agent_execution_loop.py [修改] 移除跨阶段循环
│   ├── agent_runner_deliberation_issues.py [修改] 消除独立调度
│   ├── agent_runner_validation_gate.py [修改] 分离事实采集与推进
│   ├── agent_runner_batch_aggregate_queue.py [修改] 组合与发布分离
│   ├── agent_runner_publication.py [修改] 发布结果交回引擎
│   ├── recover_publish.py [修改] 核对后续跑
│   ├── agent_runner_supervisor.py [修改] 删除监督修复循环
│   ├── supervisor_ci_resume.py [修改] 唤醒等待节点
│   ├── run_agent_repositories_once.py [修改] 统一归属和单次扫描
│   └── run_agent_daemon.py [修改] 统一后台扫描和恢复
├── engines/agent_runner/
│   ├── templates/workflows/delivery.json [修改] 补齐交付分支
│   ├── templates/workflows/discussion.json [复核] 讨论停止点
│   ├── workflow_capabilities.py [修改] 描述缺失单步能力
│   ├── workflow_capability_executors.py [修改] 认领复核与单步能力
│   ├── workflow_capability_supervision.py [复核] 等待及单次监督
│   ├── templates/skills/kedacode-operator/references/workflow.md [修改] 选择优先级
│   └── templates/skills/kedacode-operator/SKILL.md [修改] 默认与恢复
└── infrastructure/persistence/console_store_workflows.py [复核] 来源回读
frontend-public/
├── components/backlog/create-issue-dialog.tsx [修改] 默认说明
├── components/agent-runner/issue-label-editor.tsx [复核] 清除覆盖
├── components/agent-runner/workflow-run-detail.tsx [修改] 来源与历史
└── lib/api/types.ts [复核] 来源值
tests/
├── test_workflow_selection.py [修改] 默认、冲突、预览
├── test_agent_runner_orchestration_routing.py [修改] 入口与资源准入
├── test_workflow_execution.py [修改] 图边、重试及恢复
├── test_workflow_cli_recovery.py [修改] 存量核对
├── test_supervisor_ci_resume.py [修改] CI 唤醒
└── playwright-e2e/tests/workflows [修改] 真实控制台路径
docs/guides/configurable-workflows.md [修改] 选择、升级与核对
docs/guides/agent-runner.md [修改] 移除旧默认说明
mkdocs.yml [修改] 同步指南导航
```

### 7.3 Executor Drift Guard

在实施基线及候选树各执行一次，保存生产引用和删除差异。逐个检查别名、partial、回调注册、动态装配和新节点调用链。旧名称零命中只是必要线索，另查是否更名、复制或包裹了旧状态机。命中仍承担业务流转则继续迁移。入口已删除而测试仍替换旧符号时改测真实入口，遵守守卫测试约束。

```bash
rg -n '_process_single_issue|_process_ready_issue|_process_running_rework|_process_blocked_resolution|_process_running_publish_recovery|_run_supervisor_with_repair_loop|run_agent_until_committed' src/backend
rg -n 'process_resumable_workflows|run_deliberation_phase|process_validation_gate|complete_aggregate_queue|start_run\(|process_run\(|resolve_issue_workflow|_process_issue_if_admitted' src/backend
rg -n '原流程|默认生命周期|selection_source' frontend-public src/backend docs/guides
git diff --stat e9468c89...HEAD -- src/backend
```

涉及同一模块的在途 PR 先核对最新 main，再按职责更新清单。每个旧入口标明替代节点、测试、删除提交，未映射项不得消失在统计中。无需增加永久字符串门禁。

### 7.4 Flow and ER Diagram

```mermaid
flowchart TD
  A["CLI、Console、daemon"] --> B{"已有执行归属？"}
  B -->|新任务| C["解析意图和定义，检查准入"]
  C -->|拒绝| D["说明原因，保留队列"]
  C -->|通过| E["建立运行，按图认领"]
  B -->|已有运行| F["从原快照继续"]
  B -->|旧任务| G{"可证明续跑位置？"}
  G -->|否| H["暂停核对，禁止重放"]
  G -->|是| F
  E --> I["WorkflowExecutionService"]
  F --> I
  I --> J["执行一个能力，保存结果"]
  J -->|有后继| I
  J -->|等待或终态| K["记录原因与成果"]
```

复用现有关系与 invocation metadata，扩展来源值，不预设新表。若现有存储不能原子绑定旧身份与续跑记录，先更新本节迁移与回滚设计，再按仓库迁移规则实施。

```mermaid
erDiagram
  WorkflowRun ||--o{ WorkflowNodeExecution : records
  WorkflowRun {
    string run_id
    string selection_source
    string workflow_id
  }
  WorkflowNodeExecution {
    string execution_id
    string run_id
    string node_id
  }
```

No interactive prototype file changes in this PRD. 仅沿用现有组件改变文案。目标状态为创建时“跟随仓库默认（内置交付）”、详情“内置默认”、历史“来源未知”。复核时并列目标文案和真实页面。

### 7.5 Risk Classification Register

| 改动 | 风险与依据 | 负责人及验证 |
|---|---|---|
| 选择、授权、预览、PRD 与发布模式 | R3，错误流程可越权或发布 | 维护者确认默认体验，rv-1、rv-3 |
| 旧任务接续、等待、监督与去重 | R3，外部写入可能不可逆 | 值班人员确认暂停边界，rv-2 |
| 移除循环、讨论、聚合和执行归属 | R3，并发与跨阶段顺序 | 执行者和独立验证者，rv-3 |
| 来源展示与旧记录回读 | R2，跨版本兼容 | rv-1、rv-2 |
| 指南、导航、随包技能 | R1，可独立纠正 | 构建与命令核对 |

### 7.6 Realistic Validation Plan

必须在受控环境执行。执行者随实现交付可复跑的隔离夹具和一条启动命令，复用既有测试支持。临时 HOME、独立注册表、临时 SQLite、两个本地 Git 仓库和对应 bare remote。仅注册 fixture-a 和 fixture-b 两个测试仓，启动独立 Console 和 daemon，禁止访问日常队列。将下述命令的工作目录设为夹具仓库，安装最终树的 kc，确保工单 41 至 46 由夹具分配。CLI 和浏览器共用该隔离环境。

仅替换外部 GitHub 传输和计费 Agent，保留生产客户端、解析器、配置加载、锁、真实 Git 推送、持久化和跨进程恢复。使用脱敏录制的权限与事件响应并核对生产解析契约，未知请求立即失败。按计划注入外部故障并记录请求顺序。先运行负控，再恢复独立初态跑正例。授权沙盒补测需显式开启并提供凭据，禁止依赖某个私有仓库。无凭据时必跑受控入口，只证明本地调度与协议消费。

```yaml
- id: rv-1
  tier: R3
  reviewer: human
  behavior: 空白仓库从控制台启动普通工单
  expected: 自动采用内置交付流程，能逐步查看进度，仓库无需新增配置
  cases:
    - behavior: 同一批中一张指定了不存在的流程，另一张没有设置
      expected: 前者说明原因并保持未认领，后者按内置流程继续
  real_entry: '真实 Console /app/backlog/ 创建并入队 → kc daemon run --repo-id fixture-a → 打开运行详情。另在相同初态执行 kc run --all-ready --repo . --max-issues 2'
  test_layer: e2e
  required_for_acceptance: true
  presentation: rv-1.html 并列默认文案、真实创建与详情截图、混合批次结果和修复后重试
  mock_boundary: 仅替代外部传输和付费执行器，浏览器、后端、队列和数据库真实
  critical_value_source: 创建响应的工单号、运行列表返回的 run_id、随包模板摘要和标签事件
  must_cross: 浏览器弹窗 → API → 队列 → 选择与认领 → 引擎落库 → 新浏览器详情
  forbidden_bypasses: 注入前端状态、预建运行、预先复制默认文件、用仓库同名定义冒充内置模板
  fresh_state_probe: 新浏览器和独立 CLI 按返回的运行号核对来源、步骤及 git status
  final_tree_evidence: 保存前后端树、模板摘要、截图、运行号和认领记录，定义或 UI 变化后重跑
  negative_control: 先给第一张添加已授权但不存在的定义，另测冲突标签和低权限添加者
  expected_fail: 若错误工单被认领、静默回退或正常同批工单被阻塞则判红
- id: rv-2
  tier: R3
  reviewer: human
  behavior: 升级时旧任务已经发布，但发布回执丢失
  expected: 保留原成果并提示核对，确认前不再发布，确认后只补缺失步骤
  cases:
    - behavior: 等待检查期间修改默认流程，重启后检查通过
      expected: 原任务从等待处继续，仍指向原提交，新工单才使用新默认
  real_entry: '在迁移前版本用 kc run --issue 42 --repo . 产生旧发布，停止旧进程后用候选版 kc daemon run --repo-id fixture-a 扫描。另以工单 43 进入 CI 等待，改默认后重启同一 daemon'
  test_layer: sandbox
  required_for_acceptance: true
  presentation: rv-2.html 展示升级前后同一 PR、暂停原因、核对过程和新旧流程身份对照
  mock_boundary: 由外部服务记录成功后丢弃响应并暂拒读回，真实执行升级、Git 与进程重启
  critical_value_source: 发布端保存的 PR 编号、Git HEAD、旧交接标记、运行快照、CI 所属提交
  must_cross: 旧版发布 → 中断 → 新版扫描 → 待核对 → 恢复读取 → 续跑与监督 → 独立查询
  forbidden_bypasses: 手写成功记录、改数据库状态、跳过旧版本、让旧进程替新版收尾
  fresh_state_probe: 新进程核对远端提交、PR 数、发布请求次数、运行摘要和已完成节点
  final_tree_evidence: 绑定两版树号、隔离数据版本、事件序列与发布账本，恢复代码变化后重建现场
  negative_control: 先阻断发布读回，再送达不同 HEAD 的绿色 CI 和重复通知
  expected_fail: 未确认就写入、旧结果推动新提交、重复执行或第二次发布均判红
- id: rv-3
  tier: R3
  reviewer: verifier
  behavior: 两个执行者同时领取同一工单
  expected: 只有赢家执行，每项对外操作只发生一次
  cases:
    - behavior: 开启托管维护后，后台在磁盘不足时领取默认和指定流程的工单
      expected: 两次均未认领，恢复空间后能正常处理
  real_entry: '两份独立工作副本同时执行 kc run --issue 44 --repo . 。在隔离测试卷开启托管维护，45 无配置、46 带授权 secure 标签，执行 kc daemon run --repo-id fixture-a'
  test_layer: sandbox
  required_for_acceptance: true
  mock_boundary: 外部服务共享同一认领账本。真实锁、资源门、运行存储和进程，secure 通过 kc workflow create secure --from delivery --repo . 创建
  critical_value_source: 两个进程实际认领令牌、磁盘读数、节点执行号、远端写入事件
  must_cross: 参数解析 → 资源和依赖检查 → 竞争认领 → 节点执行 → Git 与外部操作账本
  forbidden_bypasses: 串行模拟竞争、替换准入函数、直接调用节点或跳过真实发布请求
  fresh_state_probe: 第三进程读回两边运行、认领和远端成果，分开统计失败竞选与成功写入
  final_tree_evidence: 记录最终树、执行时间线、各入口对照与删除差异，入口或锁变动后重跑
  negative_control: 在隔离卷按可用空间配置暂停和恢复水位，先低于暂停值再达到恢复值，禁止填满宿主磁盘。竞争时让失败者延迟返回
  expected_fail: 资源不足仍认领、输家写入、重复发布或旧编排执行任一发生即判红
```

额外对照由 rv-3 统一收集。逐项跑 §7.1 的合法与拒绝样例，记录每个入口实际命令、选图、节点、退出码和外部写入。每类至少一个真实入口，验证无变更关闭、直发只补交接、聚合成员失败零发布、审核改变提交重验、讨论不误交付、验证未通过不发布、待人工与已接管不重启。不同仓库使用相同工单号，确认运行不串仓。用独立运行和旧版只读历史作为兼容对照。

候选源码根目录运行以下辅助检查。浏览器套件按 tests/playwright-e2e/README.md 在隔离应用执行。失败先查运行归属、模板来源、认领记录及外部写入，再查界面显示。缺证据或验证器故障记录为 REVIEW_INCIDENT / INCONCLUSIVE，不能判绿。

```bash
just test
uv run pytest --no-testmon -q tests/test_workflow_selection.py tests/test_workflow_execution.py tests/test_agent_runner_orchestration_routing.py tests/test_workflow_cli_recovery.py tests/test_supervisor_ci_resume.py
just ci-local
uv run mkdocs build --strict --site-dir "$(mktemp -d)"
```

方案依据来自仓库源码。外部沙盒仅用于授权补测，以上受控入口是交付必验项。

## 8. Delivery Dependencies

- Depends on tasks/issues:
  - none
- Gate type: none
- Sequence: via-main
- Notes: 分步 PR 共用本清单。每次基于最新主线复核讨论、认领与恢复改动，最终移除旧实现后才可收尾。

## 9. Acceptance Checklist

### 9.1 人读呈递区（Human Review Surface）

**主演示脚本**

1. 打开新仓库的待办弹窗，创建普通工单，核对内置来源与运行步骤。
2. 对比错误选择和同批正常工单，修复后重新启动。
3. 打开升级前已发布的任务，观察暂停原因，恢复查询后确认只保留一条 PR。
4. 在检查等待中修改默认并重启，核对旧任务和新任务各自使用的流程。

已完成部分见[执行报告](../evidence/P0-REFACTOR-20261215-171434-unify-workflow-execution-and-retire-legacy-orchestration/P0-REFACTOR-20261215-171434-unify-workflow-execution-and-retire-legacy-orchestration.evidence-report.md)。下表是补验目标，升级和浏览器创建全链路仍缺证据。

| 顺序 | 在报告中打开 | 核对结果 |
|---|---|---|
| 1 | rv-2.html 的升级时间线 | 同一 PR，核对前没有第二次写入，旧等待继续使用原摘要 |
| 2 | rv-1.html 的创建与运行对照 | 目标文案与真实入口一致，错误只影响对应工单 |

rv-3 的竞争、资源、调用链和删除记录由独立验证者查验，仅异常时提请人审。

### 9.2 Acceptance Evidence Package

以 PRD 同名证据目录保存各项原始记录、脱敏报告和最终树身份。真实页面截图保留父级和弹窗，标注 real app entry 并内嵌报告。交付 PR 关联本 PRD，直接呈递人审结果与未通过项。

### Human-Confirmed

- [ ] 通过 rv-2 确认旧任务暂停核对与恢复体验可接受。
- [ ] 通过 rv-1 确认内置默认与错误隔离符合预期。

### Architecture Acceptance

- [ ] §5 删除清单每项均有删除差异、替代节点与生产调用链证据，旧实现、隐藏开关、单节点整链包装和跨阶段重复状态机全部退出。
- [ ] 调度器只发现与唤醒，图负责业务顺序。权限、资源、认领与发布门禁不可由自定义图绕开。

### Dependency Acceptance

- [ ] 对照最终主线复核并行恢复及讨论改动，没有复制重试策略或重新接入旧入口。

### Behavior Acceptance

- [ ] §1 六个场景与 §7.1 全部入口对照通过，包含已有合法模式、拒绝组合和历史只读。
- [ ] 无配置不自动写入工作流定义，来源与快照可追溯，预览无副作用，普通、显式、批量及等待退出语义兼容。

### Frontend Acceptance

- [ ] 创建弹窗、清除覆盖、运行详情、历史未知来源和待核对提示通过真实页面重读验证。

### Validation Acceptance

- [ ] rv-2 升级与重启通过，独立读回证明没有重放或重复发布。
- [ ] rv-3 并发与资源负控、特殊入口及旧代码删除复核通过。
- [ ] rv-1 真实 Console 和 CLI 批次对照通过，工单来源、权限和错误隔离有证据。
- [ ] 最终树通过本地核心测试、定向回归、构建和独立验证，证据按场景对应。

### Documentation Acceptance

- [ ] 指南、导航、CLI 帮助和随包技能一致，包含旧任务核对、恢复与回滚边界。

### Delivery Readiness

- [ ] 全部交付 PR 及删除提交已关联。完成 Final Reconciliation，按仓库规则记录验证和人工验收状态，阻塞归档不得宣称迁移验收完成。

## 10. Functional Requirements

- FR-1：未配置的普通任务直接使用随包 delivery，明确选择及权限优先，选择错误不得回退。
- FR-2：统一启动与预览解析、认领和资源准入，保留原命令、合法模式及来源展示。
- FR-3：工作流推进普通、讨论、特殊发布、返工、恢复与监督，所有执行入口均有可核对轨迹。
- FR-4：删除 §5 旧编排实现和重复控制循环，保留单步能力、调度和独立安全约束。
- FR-5：保留历史，按快照或核实后的安全位置续跑，结果不明暂停，禁止重复副作用。

## 11. Non-Goals

不重写执行器和 Git 客户端，不改商业权益，不引入新的云服务，不扩展讨论角色设计，不迁移无关的基础设施后台作业。历史展示不推测缺失字段。

## 12. Risks And Follow-Ups

最高风险是执行权竞争、未知外部结果和定制流程绕开发布限制。负控失败立即停止扩大使用范围，保留现场。对照同批任务的完成率、重复操作、人工接管次数和耗时，避免通过增加人工步骤掩盖退化。若缺少可复用的核对入口或存储约束，在同一 PRD 内补齐，不能留给旧流程兜底。

## 13. Decision Log

| 事项 | 状态 | 原因 |
|---|---|---|
| 一份总 PRD 约束旧编排退出 | 用户已同意先审计并编写 PRD | 防止只交付新增路径 |
| 内置来源命名、旧任务暂停核对 | 建议，待人审 | 区分同名模板，避免误发布 |
| 复用现有执行服务和存储 | 审计建议 | 已有节点、快照、等待与恢复能力 |

### Final Reconciliation

- Interpretation: 普通工单有内置流程，显式选择可覆盖仓库默认。交付与定制流程共用引擎。保留 Python 能力、执行资源及认领保护，移除旧的整轮处理入口。
- Public behavior and contracts: 默认来源为 builtin_default，不写仓库定义。显式选择同名 delivery 仍允许公开模板，按来源和快照区分。旧任务发布结果未知时须核对，不能推定已成功。实际入口与 §5 删除对照见执行报告和本 PR 差异。
- Related PRD status: §5 的失权恢复、工具节点重试、讨论节点与独立工作流记忆四份 PRD 仍在 pending。本次未替它们验收。
- Requirements and risks: #633 用真实 GitHub 与 Agent 验证普通交付。隔离回放覆盖同工作副本竞争和当前版本发布前中断。部分失败可能重试提交前子图，不能推断所有入口都具备单节点重试保证。合并仅表示代码落地。
- Validation blocker: 现有夹具不支持在旧版发布成功后丢弃回执并切换二进制，也没有隔离测试卷验证磁盘水位。真实仓库不能安全注入这类故障。浏览器实际建单到 daemon、跨副本竞争、等待 CI 时切换默认及完整入口矩阵尚缺证据，整份 PRD 未获独立 PASS。
- Validation follow-up: 沿用本 PRD §7.6 的 rv-1、rv-2、rv-3 作为追踪清单，先扩展双版本与双副本隔离夹具，再按验证计划补齐浏览器、故障、资源和特殊入口，交独立验证者复核，保持 §9 未完成项直至有直接证据。
