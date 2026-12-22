# PRD: 执行预算与安全恢复

- GitHub Issue: https://github.com/ZataZhang/keda/issues/702

- lifecycle_presets:
  - implementation: kimi-k3-1-pro
  - fix: kimi-k3-1-pro
  - closeout: kimi-k3-1-pro
  - verifier: codex-luna-max
  - review: codex-terra-max
  - supervisor: codex-terra-medium

> ⛔ **交付前置**：Stack 接续 02 工作流完成检查节点，上游 PR 就绪后开工。
> 以 §8 Delivery Dependencies 为准。
>
> ⬜ **验收状态**：未开工。
> 以 §9 Acceptance Checklist 为准。

[六项计划](../workflow-agent-plan.md) · 05 / 06 · P0。先看 A 部分的行为和取舍，再按 B 部分实施。

## Feature Overview (功能一览)

原生目标已有轮次和用量上限，但工具可能单轮超支。进程中断后，最后一条日志也无法证明外部写入是否发生。

操作者可以限制投入。系统知道何时继续、何时停下，并能在重启后说明最后确认到哪一步。

- **统一计量**（FR-1）
- **允许首轮早停，限制重复空转**（FR-2）
- **保证只有一个执行者**（FR-3）
- **按事实恢复**（FR-4）

行为样例见 §1，逐项要求见 §10。

# Part A · 人审层 (Review Layer)

## 1. Introduction & Goals

### Problem Statement

原生目标已有轮次和用量上限，但工具可能单轮超支。进程中断后，最后一条日志也无法证明外部写入是否发生。

### Interpretation (解读回显)

我的理解是，只自动恢复已经核实安全的工作。如果出现“同一累计用量事件到达两次，重启后继续收到更新”，可直接用最后一行的结果判断是否符合预期。

| 验证方式 | 输入 / 操作 | 期望观察到的结果 |
| --- | --- | --- |
| 👀 人审 + 自动验证 | 首轮只报计划，下一轮补齐交付物 | 给一次补做机会，通过后立即结束，轮次和用量可追溯 |
| 🤖 自动验证 | 连续两轮没有可核对的进展，或达到时间、轮次、用量任一上限 | 保留缺口和具体停止原因，不发起额外轮次 |
| 🤖 自动验证 | 写入已发生，确认之前进程退出，两个执行器同时恢复 | 核对到唯一写入记录后只提交一次结果，不重复写入或分配后继 |
| 🤖 自动验证 | 写入回执丢失且无法核对，或人工已经接管 | 前者待核对，后者尊重接管，两者的自动续传次数都为零 |
| 🤖 自动验证 | 同一累计用量事件到达两次，重启后继续收到更新 | 没有重复扣减，既有消耗和截止时间均不重置 |

**我默默定了这些**

- 只自动恢复已经核实安全的工作。
- 重试可能多发一次发布或重复扣费。先查现状能恢复可确认的结果，同时避免重复写入。

**我理解为不做**

- 无限续跑、保证精确费用封顶、跨设备迁移和改变现有守护进程的全局重试政策。

- [ ] 我确认这段解读与行为样例准确表达了我的需求。

### What The User Gets

操作者可以限制投入。系统知道何时继续、何时停下，并能在重启后说明最后确认到哪一步。

### Measurable Objectives

两次空转后不再追加。并发恢复最多一个写入者，已确认的外部操作只发生一次，累计用量不翻倍。

## 2. Human Review Map (介入与风险地图)

双持有者可能重复写入。重试可能多发一次发布或重复扣费。先查现状能恢复可确认的结果，同时避免重复写入。

**请确认：** 是否采用以下推荐方案？

- [ ] 只自动恢复已经核实安全的工作（推荐）
- [ ] 看到任务未完成就自动重放最后一步

**验收：** 首轮只报计划，下一轮补齐交付物，确认给一次补做机会，通过后立即结束，轮次和用量可追溯。

**自动门禁，不需要逐项人工审阅**　自动核对外部操作数与预算高水位，保留失败对照与回读结果。

**本次明确不涉及**　无限续跑、保证精确费用封顶、跨设备迁移和改变现有守护进程的全局重试政策。

## 3. Usage And Impact After Implementation

核对所有权 → 检查剩余额度 → 执行并持久记录 → 重启核对 → 安全接续或停止。

如果首轮没有文件，第二轮写出了正确的周报，就正常交付。如果在提交记录之前进程退出，恢复者先读已有的操作凭据。确认已写入就补记结果。证据不够时显示最后确认点和需要核对的操作，避免重复写入。 已启动的运行使用原定义。

## 4. Requirement Shape

使用者为自定义工作流作者与运行维护者。触发点为“核对所有权”。范围限当前仓库、工作流和选中的运行，沿用既有权限与执行环境。

# Part B · 执行器层 (Build Layer)

## 5. Repository Context And Architecture Fit

`SqliteWorkflowRunStore.claim_run`、`finish_execution`、`mark_needs_reconciliation` 和节点 checkpoint 已提供持久边界。复用已有 daemon 异常核对和工具瞬时恢复经验，正常早停不消耗错误重试次数。

参考[相关既有设计](../archive/P1-FEAT-20260930-225000-daemon-crash-reconciliation-session-resume.md)与[共同契约](../workflow-agent-plan.md)。API 只调用 Core，Core 负责状态判断，Engine 适配工具，Infrastructure 承担协议与持久化。No frontend impact。本项仅交付执行或接口行为。Console 展示由 06 负责，frontend-admin 不变。

## 6. Recommendation

### Recommended Approach

只自动恢复已经核实安全的工作。放弃“看到任务未完成就自动重放最后一步”。重试可能多发一次发布或重复扣费。先查现状能恢复可确认的结果，同时避免重复写入。

### Proposed Solution Summary (实现机制)

执行权 → 真实进程 → 写入端点 → 中断 → 认领 → 核对。沿用冻结定义和执行记录，复用已有工作树、权限、运行详情及存储边界。按 §7 分层接入。

## 7. Implementation Guide

以下是实施前的建议。实现过程中若发现现有契约不同，先更新影响树、决策与验证样例。

### 7.1 Core Logic

本项交付通用检查点和判定逻辑，用现有工作流和本地受控命令独立验证。01 另行负责原生与托管工具的事件映射，04 负责分组计数。

1. 以 run_id、execution_id、attempt_id、轮序号和所有权版本关联记录。在现有 checkpoint 内引入带版本的预算、进展指纹、会话引用、操作标识、最后确认位置与租约。运行总量在持有运行锁时按唯一执行汇总并原子预留。跨轮 CAS 先校验持有者、取消与人工接管。旧记录缺身份只读核对。
2. 定义可选 `run_budget`，含 seconds、tokens、max_turns。Goal 使用节点 budget_seconds（缺省 900 秒）、max_turns 与 token_budget，默认 no_progress_turns=2。绝对时限包含暂停和重启，持久时间 UTC 带偏移。分组上限和既有 max_activations 始终有效。续传不能增加总额度。
3. 总量按同一来源和会话的高水位取差。原生目标用量与线程累计分栏，不相加。托管按可信增量累计。计量丢失、计数倒退需核对。记录单轮超额，达到限额禁止再发，超时先停自动目标再中断，回执未知保持待核对。进展取必需条件、来源摘要和确认游标的变化，不以日志长度为据。
4. 每次启动先排除取消、接管、未知副作用和其他执行者。完整证据已确认时只补记完成。否则按时间、用量、轮次、无进展顺序记录首个限制和全部命中项。恢复不以启动会话探测状态，优先用无副作用查询。无法保证不自动开工时禁止重新附着。若既有存储无法原子写入，先更新设计并走仓库迁移流程。

```mermaid
flowchart TD
  N0["核对所有权"] --> N1["检查剩余额度"]
  N1["检查剩余额度"] --> N2["执行并持久记录"]
  N2["执行并持久记录"] --> N3["重启核对"]
  N3["重启核对"] --> N4["安全接续或停止"]
```

### 7.2 Change Impact Tree

```text
.
├── src/backend/core/shared/models/workflow.py
│   [修改]
│   【总结】定义运行预算和检查点版本
├── src/backend/core/shared/interfaces/workflow.py
│   [修改]
│   【总结】约定认领和条件写入
├── src/backend/core/use_cases/workflow_budget.py
│   [新增]
│   【总结】统一额度与进展判定
├── src/backend/core/use_cases/workflow_execution.py
│   [修改]
│   【总结】启动前核对恢复资格
├── src/backend/infrastructure/persistence/console_store_workflows.py
│   [修改]
│   【总结】原子更新租约、检查点和完成结果
├── src/backend/infrastructure/agent_stream_usage.py
│   [修改]
│   【总结】按来源提供可去重的用量事件
├── tests/test_workflow_goal_recovery.py
│   [新增]
│   【总结】注入重启和竞争写入
├── docs/guides/configurable-workflows.md
│   [修改]
│   【总结】补充配置、失败出口及兼容示例
├── mkdocs.yml
│   [修改]
│   【总结】核对工作流指南和对应入口导航
├── src/backend/engines/agent_runner/templates/skills/kedacode-operator/references/workflow.md
│   [修改]
│   【总结】同步命令示例和结果读取方式
└── src/backend/engines/agent_runner/templates/skills/kedacode-operator/SKILL.md
    [修改]
    【总结】同步随包技能的工作流入口
```

### 7.3 持久化边界

沿用已有逻辑关系。定义修订产生新的运行快照，执行检查点和输出按版本扩展，缺字段的旧记录保留原语义。首选不新增表，若需独立索引或约束，实施前补物理模型与迁移验证。

```mermaid
erDiagram
  WorkflowDefinition ||--o{ WorkflowRun : freezes
  WorkflowRun ||--o{ WorkflowNodeExecution : activates
  WorkflowNodeExecution ||--o{ WorkflowNodeAttempt : invokes
```

### 7.4 Risk Classification Register

| 改动 | 最高等级 | 决定因素 | 干预与可区分失败的检查 |
| --- | --- | --- | --- |
| FR-1、FR-2 配置与入口 | R3 | 双持有者可能重复写入 | 走真实入口，rv-1 做正反对照，rv-2 核对边界 |
| FR-3、FR-4 执行与恢复 | R3 | 错误推进会影响持久状态 | 独立读回外部操作数与预算高水位，rv-3 至 rv-5 校验失败分支 |
| 指南与兼容示例 | R1 | 示例如有偏差会误导作者 | 校验示例，构建站点并复查旧定义 |

### 7.5 Executor Drift Guard

```bash
rg -n 'claim_run|mark_needs_reconciliation|finish_execution' src/backend frontend-public
just lint --reuse
just test
uv run mkdocs build --site-dir "$(mktemp -d)"
```

检查旧定义和预置流程回归，禁止通过修改守卫放行。任何 CLI 表面变更同步随包操作技能。按验证计划先运行失败对照，再验证真实入口。仅在隔离的临时仓库及授权测试环境执行，缺失真实工具或权限时记录阻塞，不伪造通过。

### 7.6 Realistic Validation Plan

使用独立配置、真实 SQLite、临时仓库与可审计本地写入端点。以真实子进程在写入前、写入后和提交记录后分别终止，启动两个恢复进程。用本地调用记录复核次数，另用真实执行器采集计量样本。

实施后在隔离测试仓库下，用 `kc workflow apply --create --file goal-demo.json --repo .` 导入与样例匹配的完整定义，执行 `kc workflow validate goal-demo --repo .`。下列运行标识取自实际响应。每例重置样本，保留不同进程读到的终态。拟新增入口随实现补齐准确命令，脚本仅放在对应证据目录的 `scripts/` 内。

```yaml
- id: rv-1
  behavior: 首轮只报计划，下一轮补齐交付物
  reviewer: human
  real_entry: kc workflow run goal-demo --repo . --json → kc workflow run-show "$RUN_ID" --repo . --json → 首轮只报计划，下一轮补齐交付物
  expected: 给一次补做机会，通过后立即结束，轮次和用量可追溯
  mock_boundary: 隔离真实仓库、CLI、数据库和运行服务。只允许控制样本输入和故障时机，不伪造判断、状态或回执。
  tier: R3
  test_layer: sandbox
  required_for_acceptance: true
  critical_value_source: 使用独立配置、真实 SQLite、临时仓库与可审计本地写入端点。以真实子进程在写入前、写入后和提交记录后分别终止，启动两个恢复进程。用本地调用记录复核次数，另用真实执行器采集计量样本。 运行身份和版本取自真实响应。
  must_cross: 执行权 → 真实进程 → 写入端点 → 中断 → 认领 → 核对
  forbidden_bypasses: 不直接调用内部判断，不预填运行表，不用退出码或原型替代实际交付。
  fresh_state_probe: 新进程重读运行与操作标识，独立查询写入端点计数、所有权、预算和下游记录
  final_tree_evidence: 在 tasks/evidence/P0-FEAT-20261221-180531-workflow-goal-budget-recovery 记录 rv-1 的脱敏原始观察、命令、HEAD 和代码树摘要，相关改动后重跑。
  negative_control: 撤掉写入查询权限并断开回执，任何新增写入或成功后继都应使测试失败
  expected_fail: 对照组无法满足正向验收，报告需定位差异。撤掉写入查询权限并断开回执，任何新增写入或成功后继都应使测试失败
  presentation: tasks/evidence/P0-FEAT-20261221-180531-workflow-goal-budget-recovery/rv-1-review.txt
- id: rv-2
  behavior: 连续两轮没有可核对的进展，或达到时间、轮次、用量任一上限
  reviewer: verifier
  real_entry: kc workflow run goal-demo --repo . --json → kc workflow run-show "$RUN_ID" --repo . --json → 连续两轮没有可核对的进展，或达到时间、轮次、用量任一上限
  expected: 保留缺口和具体停止原因，不发起额外轮次
  mock_boundary: 隔离真实仓库、CLI、数据库和运行服务。只允许控制样本输入和故障时机，不伪造判断、状态或回执。
  tier: R3
  test_layer: sandbox
  required_for_acceptance: true
  critical_value_source: 使用独立配置、真实 SQLite、临时仓库与可审计本地写入端点。以真实子进程在写入前、写入后和提交记录后分别终止，启动两个恢复进程。用本地调用记录复核次数，另用真实执行器采集计量样本。 运行身份和版本取自真实响应。
  must_cross: 执行权 → 真实进程 → 写入端点 → 中断 → 认领 → 核对
  forbidden_bypasses: 不直接调用内部判断，不预填运行表，不用退出码或原型替代实际交付。
  fresh_state_probe: 新进程重读运行与操作标识，独立查询写入端点计数、所有权、预算和下游记录
  final_tree_evidence: 在 tasks/evidence/P0-FEAT-20261221-180531-workflow-goal-budget-recovery 记录 rv-2 的脱敏原始观察、命令、HEAD 和代码树摘要，相关改动后重跑。
  negative_control: not needed — 逐项比对独立读回的具体状态和次数，任何一项不符即失败。
- id: rv-3
  behavior: 写入已发生，确认之前进程退出，两个执行器同时恢复
  reviewer: verifier
  real_entry: kc workflow run goal-demo --repo . --json → kc workflow run-show "$RUN_ID" --repo . --json → 写入已发生，确认之前进程退出，两个执行器同时恢复
  expected: 核对到唯一写入记录后只提交一次结果，不重复写入或分配后继
  mock_boundary: 隔离真实仓库、CLI、数据库和运行服务。只允许控制样本输入和故障时机，不伪造判断、状态或回执。
  tier: R3
  test_layer: sandbox
  required_for_acceptance: true
  critical_value_source: 使用独立配置、真实 SQLite、临时仓库与可审计本地写入端点。以真实子进程在写入前、写入后和提交记录后分别终止，启动两个恢复进程。用本地调用记录复核次数，另用真实执行器采集计量样本。 运行身份和版本取自真实响应。
  must_cross: 执行权 → 真实进程 → 写入端点 → 中断 → 认领 → 核对
  forbidden_bypasses: 不直接调用内部判断，不预填运行表，不用退出码或原型替代实际交付。
  fresh_state_probe: 新进程重读运行与操作标识，独立查询写入端点计数、所有权、预算和下游记录
  final_tree_evidence: 在 tasks/evidence/P0-FEAT-20261221-180531-workflow-goal-budget-recovery 记录 rv-3 的脱敏原始观察、命令、HEAD 和代码树摘要，相关改动后重跑。
  negative_control: not needed — 逐项比对独立读回的具体状态和次数，任何一项不符即失败。
- id: rv-4
  behavior: 写入回执丢失且无法核对，或人工已经接管
  reviewer: verifier
  real_entry: kc workflow run goal-demo --repo . --json → kc workflow run-show "$RUN_ID" --repo . --json → 写入回执丢失且无法核对，或人工已经接管
  expected: 前者待核对，后者尊重接管，两者的自动续传次数都为零
  mock_boundary: 隔离真实仓库、CLI、数据库和运行服务。只允许控制样本输入和故障时机，不伪造判断、状态或回执。
  tier: R3
  test_layer: sandbox
  required_for_acceptance: true
  critical_value_source: 使用独立配置、真实 SQLite、临时仓库与可审计本地写入端点。以真实子进程在写入前、写入后和提交记录后分别终止，启动两个恢复进程。用本地调用记录复核次数，另用真实执行器采集计量样本。 运行身份和版本取自真实响应。
  must_cross: 执行权 → 真实进程 → 写入端点 → 中断 → 认领 → 核对
  forbidden_bypasses: 不直接调用内部判断，不预填运行表，不用退出码或原型替代实际交付。
  fresh_state_probe: 新进程重读运行与操作标识，独立查询写入端点计数、所有权、预算和下游记录
  final_tree_evidence: 在 tasks/evidence/P0-FEAT-20261221-180531-workflow-goal-budget-recovery 记录 rv-4 的脱敏原始观察、命令、HEAD 和代码树摘要，相关改动后重跑。
  negative_control: not needed — 逐项比对独立读回的具体状态和次数，任何一项不符即失败。
- id: rv-5
  behavior: 同一累计用量事件到达两次，重启后继续收到更新
  reviewer: verifier
  real_entry: kc workflow run goal-demo --repo . --json → kc workflow run-show "$RUN_ID" --repo . --json → 同一累计用量事件到达两次，重启后继续收到更新
  expected: 没有重复扣减，既有消耗和截止时间均不重置
  mock_boundary: 隔离真实仓库、CLI、数据库和运行服务。只允许控制样本输入和故障时机，不伪造判断、状态或回执。
  tier: R3
  test_layer: sandbox
  required_for_acceptance: true
  critical_value_source: 使用独立配置、真实 SQLite、临时仓库与可审计本地写入端点。以真实子进程在写入前、写入后和提交记录后分别终止，启动两个恢复进程。用本地调用记录复核次数，另用真实执行器采集计量样本。 运行身份和版本取自真实响应。
  must_cross: 执行权 → 真实进程 → 写入端点 → 中断 → 认领 → 核对
  forbidden_bypasses: 不直接调用内部判断，不预填运行表，不用退出码或原型替代实际交付。
  fresh_state_probe: 新进程重读运行与操作标识，独立查询写入端点计数、所有权、预算和下游记录
  final_tree_evidence: 在 tasks/evidence/P0-FEAT-20261221-180531-workflow-goal-budget-recovery 记录 rv-5 的脱敏原始观察、命令、HEAD 和代码树摘要，相关改动后重跑。
  negative_control: not needed — 逐项比对独立读回的具体状态和次数，任何一项不符即失败。
```

## 8. Delivery Dependencies
- Depends on tasks/issues: #701
- Gate type: hard
- Sequence: stack

- Notes: 直接上游为 02。其他前置通过同一条 Stack 链传递。开始实现前先检查当前分支是否已包含上游交付。若当前分支只有预发布的 PRD，先获取并合入依赖标记对应的上游 PR 分支，保留本任务发布材料。上游已合并则核对最新主线。不得覆盖上游或强推。

## 9. Acceptance Checklist

### 9.1 Human Review Surface

以下为计划交付物，实施验证后生成。D-01 对应 rv-1，人工关注外部操作数与预算高水位。自动断言、失败轨迹与其他核对记录由执行方和独立复核方检查。

| 场景 | 打开证据 | 核对要点 |
| --- | --- | --- |
| rv-1 · 首轮只报计划，下一轮补齐交付物 | `cat tasks/evidence/P0-FEAT-20261221-180531-workflow-goal-budget-recovery/rv-1-review.txt` | 给一次补做机会，通过后立即结束，轮次和用量可追溯 |

### Human-Confirmed

- [ ] 确认 D-01 的选择及 §1 行为范围。
- [ ] 查看 §9.1 的实际证据并确认符合预期。

### Executor-Owned

- [ ] rv-1　给一次补做机会，通过后立即结束，轮次和用量可追溯。证据报告附独立回读和脱敏轨迹。
- [ ] rv-2　保留缺口和具体停止原因，不发起额外轮次。证据报告附独立回读和脱敏轨迹。
- [ ] rv-3　核对到唯一写入记录后只提交一次结果，不重复写入或分配后继。证据报告附独立回读和脱敏轨迹。
- [ ] rv-4　前者待核对，后者尊重接管，两者的自动续传次数都为零。证据报告附独立回读和脱敏轨迹。
- [ ] rv-5　没有重复扣减，既有消耗和截止时间均不重置。证据报告附独立回读和脱敏轨迹。
- [ ] FR-1 至 FR-4 有对应回归覆盖，记录复用检查、核心测试与文档构建结果。
- [ ] 在 `tasks/evidence/P0-FEAT-20261221-180531-workflow-goal-budget-recovery/` 生成同名 verification-plan、evidence-report 和 verifier-report 三份 Markdown 报告，独立复核 PASS 后完成最终对账。

## 10. Functional Requirements

- FR-1 **统一计量**　持久化目标轮数、累计用量与增量、开始时间、绝对截止和无进展计数。图、节点和执行器限制取最先约束者。
- FR-2 **允许首轮早停，限制重复空转**　首个无进展轮次可以继续，默认连续两轮相同缺口且无可验证变化才停止。声明完成或改变措辞不能刷新进度。
- FR-3 **保证只有一个执行者**　执行前记录意图、执行身份和所有权版本。恢复时原子认领，过期写入者不得提交。无法核实旧进程静止时禁止启动新写入。
- FR-4 **按事实恢复**　先核对会话和外部回执。已完成只补记，明确未发生且可安全重试才续做，未知进入待核对。人工决定覆盖自动策略。

## 11. Non-Goals

不包含无限续跑、保证精确费用封顶、跨设备迁移和改变现有守护进程的全局重试政策。

## 12. Risks And Follow-Ups

部分工具恢复会话时会直接开始工作，累计用量也可能延迟上报。无法只读核对的工具保留人工处理路径。统计重复写入次数、待核对次数与完成后补记次数，防止以少报异常换取更高恢复率。

## 13. Decision Log

| ID | Chosen | Rejected | Rationale |
| --- | --- | --- | --- |
| D-01 | 只自动恢复已经核实安全的工作 | 看到任务未完成就自动重放最后一步 | 重试可能多发一次发布或重复扣费。先查现状能恢复可确认的结果，同时避免重复写入。 |

### Final Reconciliation

- Interpretation: pending — 按 §1 逐例复核。
- Public behavior and contracts: pending — 核对 §7 与最终入口。
- Related PRD status: pending — 交付前复核 §8。
- Requirements and risks: pending — 逐项关联 §9 证据。
- Reconciled differences: pending — 记录实际偏差及处理结果。

## Change Log

### 2026-12-21 · 创建独立需求
- Type: scope
- Before: 原生目标已有轮次和用量上限，但工具可能单轮超支。进程中断后，最后一条日志也无法证明外部写入是否发生。
- After: 操作者可以限制投入。系统知道何时继续、何时停下，并能在重启后说明最后确认到哪一步。
- Reason: 重试可能多发一次发布或重复扣费。先查现状能恢复可确认的结果，同时避免重复写入。
- Impact: 核对所有权 → 检查剩余额度 → 执行并持久记录 → 重启核对 → 安全接续或停止。
- Review: 待实施与独立复核。

### 2026-12-22 · 确定执行顺序和模型
- Type: doc
- Before: 逻辑依赖按主线合并排序，模型尚未绑定。
- After: 本次以 02 → 05 → 01 → 04 → 03 → 06 交付，后五项使用单上游 Stack。阶段模型见文件头。
- Reason: 单个 Stack 节点只能直接接续一个上游分支。
- Impact: 运行排期改为串行，原始功能范围和验收条件保持不变。
- Review: 已确认使用 Stack 和本组模型分工，实际验收仍待实施。
