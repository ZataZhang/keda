# PRD: 执行预算与安全恢复

- GitHub Issue: https://github.com/ZataZhang/keda/issues/702

- lifecycle_presets:
  - implementation: kimi-k3-1-pro
  - fix: kimi-k3-1-pro
  - closeout: kimi-k3-1-pro
  - verifier: codex-luna-max
  - review: codex-terra-max
  - supervisor: codex-terra-medium

> ⛔ **交付前置**：Stack 接续 #701（02 工作流完成检查节点），上游 PR 就绪后开工。
> 以 §8 Delivery Dependencies 为准。
>
> 🧍 **验收状态**：待人工验收。
> 以 §9 Acceptance Checklist 为准。

[六项计划](../workflow-agent-plan.md) · 05 / 06 · P0。先看 A 部分的行为和取舍，再按 B 部分实施。

## Feature Overview (功能一览)

**现在**：原生目标已有轮次和用量上限，但工具可能单轮超支。进程中断后，最后一条日志也无法证明外部写入是否发生。

**改动**：操作者可以限制投入。系统知道何时继续、何时停下，并能在重启后说明最后确认到哪一步。

**范围**：只自动恢复已经核实安全的工作，不改变现有守护进程的全局重试政策，也不承诺跨设备迁移或精确费用封顶。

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
│   [修改] 定义 run_budget、Goal 和冻结约束
├── src/backend/core/shared/interfaces/workflow.py
│   [修改] 约定认领版本、取消和执行前操作意图
├── src/backend/core/use_cases/workflow_budget.py
│   [新增] 统一绝对期限、用量高水位与进展判定
├── src/backend/core/use_cases/workflow_execution.py
│   [修改] 启动前排除取消/未知副作用，原子保存确认位置
├── src/backend/engines/agent_runner/workflow_local_capabilities.py
│   [修改] 接入 Goal 轮次和命令只读回执
├── src/backend/engines/agent_runner/workflow_completion_capabilities.py
│   [修改] 复用完成证据读取，合并 Goal 必需产物
├── src/backend/engines/agent_runner/workflow_capability_executors.py
│   [修改] 独立与 Issue 工作树共用 Goal 适配
├── src/backend/api/cli_typer_workflow.py 及既有 CLI 分发模块
│   [修改] 增加 cancel 与 run --max-nodes
├── src/backend/infrastructure/persistence/console_store_workflows.py
│   [修改] 原子更新认领令牌、版本、检查点和完成结果
├── tests/test_workflow_goal_recovery.py
│   [新增] 覆盖预算、重复计量、竞争写入与人工接管
├── tests/test_workflow_cli_recovery.py
│   [修改] 真实 CLI 两轮回归与旧中断零重放
├── docs/guides/configurable-workflows.md
│   [修改] 补充配置、失败出口及兼容示例
├── src/backend/engines/agent_runner/templates/skills/kedacode-operator/references/workflow.md
│   [修改] 同步命令示例和结果读取方式
└── src/backend/engines/agent_runner/templates/skills/kedacode-operator/SKILL.md
    [修改] 同步随包技能的工作流入口
```

`mkdocs.yml` 已有 `guides/configurable-workflows.md` 导航，因此无需修改。用量解析继续复用 `agent_stream_usage.py` 的实报值，去重归属集中在 Core，不在解析层另写预算状态。

### 7.3 持久化边界

沿用已有逻辑关系且不新增表。定义修订产生新的运行快照，执行检查点和输出按版本扩展，缺字段的旧记录保留原语义。既有 `workflow_run_claims` 在打开存储时幂等补充 `owner_token` 与 `claim_version`，旧行以原 host、pid、claimed_at 生成只读兼容身份；释放保留无主墓碑以维持版本高水位。专项回归覆盖旧表迁移、唯一持有者和旧写入者拒绝提交。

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
  negative_control: uv run python tasks/evidence/P0-FEAT-20261221-180531-workflow-goal-budget-recovery/scripts/rv2_budget_limits.py --negative-control
  expected_fail: 把 no_progress_turns 改成 3 后第三轮实际执行，要求两轮停止的断言以 AssertionError 退出 1。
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
  negative_control: uv run python tasks/evidence/P0-FEAT-20261221-180531-workflow-goal-budget-recovery/scripts/rv3_concurrent_recovery.py --negative-control
  expected_fail: 撤掉 reconcile_argv 后已写入运行保持 needs_reconciliation、后继为零，正向成功断言以 AssertionError 退出 1。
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
  negative_control: uv run python tasks/evidence/P0-FEAT-20261221-180531-workflow-goal-budget-recovery/scripts/rv4_unknown_and_takeover.py --negative-control
  expected_fail: 省略取消且回执明确 missing 时恢复实际补写并成功，要求 cancelled 的断言以 AssertionError 退出 1。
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
  negative_control: uv run python tasks/evidence/P0-FEAT-20261221-180531-workflow-goal-budget-recovery/scripts/rv5_usage_restart.py --negative-control
  expected_fail: 去掉会话累计语义后两个合法增量累加为 200，要求高水位 100 的断言以 AssertionError 退出 1。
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

- [x] rv-1　给一次补做机会，通过后立即结束，轮次和用量可追溯。证据报告附独立回读和脱敏轨迹（`rv-1-review.txt`、`rv-1-negative-control.txt`）。
- [x] rv-2　保留缺口和具体停止原因，不发起额外轮次。证据报告附独立回读和脱敏轨迹（`rv-2-budget-limits.txt`、`rv-2-negative-control.txt`）。
- [x] rv-3　核对到唯一写入记录后只提交一次结果，不重复写入或分配后继。证据报告附独立回读和脱敏轨迹（`rv-3-concurrent-recovery.txt`、`rv-3-negative-control.txt`）。
- [x] rv-4　前者待核对，后者尊重接管，两者的自动续传次数都为零。证据报告附独立回读和脱敏轨迹（`rv-4-unknown-and-takeover.txt`、`rv-4-negative-control.txt`）。
- [x] rv-5　没有重复扣减，既有消耗和截止时间均不重置。证据报告附独立回读和脱敏轨迹（`rv-5-usage-restart.txt`、`rv-5-negative-control.txt`）。
- [x] FR-1 至 FR-4 有对应回归覆盖，记录复用检查、核心测试与文档构建结果（见 evidence-report「自动验证记录」）。
- [~] 在 `tasks/evidence/P0-FEAT-20261221-180531-workflow-goal-budget-recovery/` 生成同名 verification-plan、evidence-report 和 verifier-report 三份 Markdown 报告，独立复核 PASS 后完成最终对账。 — runner-owned gate: 独立 verifier 复核与交付归档门禁（三份报告已生成，手动启动的独立复核已记录，Runner 发布门禁单独判定）

## 10. Functional Requirements

- **FR-1**：统一计量。持久化目标轮数、累计用量与增量、开始时间、绝对截止和无进展计数。图、节点和执行器限制取最先约束者。
- **FR-2**：允许首轮早停，限制重复空转。首个无进展轮次可以继续，默认连续两轮相同缺口且无可验证变化才停止。声明完成或改变措辞不能刷新进度。
- **FR-3**：保证只有一个执行者。执行前记录意图、执行身份和所有权版本。恢复时原子认领，过期写入者不得提交。无法核实旧进程静止时禁止启动新写入。
- **FR-4**：按事实恢复。先核对会话和外部回执。已完成只补记，明确未发生且可安全重试才续做，未知进入待核对。人工决定覆盖自动策略。

## 11. Non-Goals

不包含无限续跑、保证精确费用封顶、跨设备迁移和改变现有守护进程的全局重试政策。

## 12. Risks And Follow-Ups

部分工具恢复会话时会直接开始工作，累计用量也可能延迟上报。无法只读核对的工具保留人工处理路径。统计重复写入次数、待核对次数与完成后补记次数，防止以少报异常换取更高恢复率。

## 13. Decision Log

| ID | Chosen | Rejected | Rationale |
| --- | --- | --- | --- |
| D-01 | 只自动恢复已经核实安全的工作 | 看到任务未完成就自动重放最后一步 | 重试可能多发一次发布或重复扣费。先查现状能恢复可确认的结果，同时避免重复写入。 |

### Final Reconciliation

- Interpretation: 已核对 — §1 五例均按“只自动恢复已经核实安全的工作”由真实 CLI 验证；D-01 未改，Human-Confirmed 两项保留给人审。
- Public behavior and contracts: 已核对 — 最终入口为 `kc workflow run`、`resume`、`run-show`、`apply`、`validate`、`cancel` 与 `run --max-nodes`；CLI schema 已核对含 `cancel` 和 `max-nodes`，随包 kedacode-operator skill 与 workflow 参考已同步，无前端改动。
- Related PRD status: 已核对 — 上游 #701（02 工作流完成检查节点）改动已包含在当前工作树（`workflow_completion.py`、`workflow_completion_capabilities.py`、`test_workflow_completion.py` 及归档 PRD）；本项不改动 #701 验收结论，归档由 runner 执行。
- Requirements and risks: 已核对 — FR-1 至 FR-4 由修复进程身份异常后的 268 条专项回归及 rv-1 至 rv-5 真实入口证据支撑；互斥和写入进程组静止核对限同机 POSIX，其他平台失败闭合，不承诺精确费用封顶，与 §11 Non-Goals 一致。
- Reconciled differences: 记录如下实际偏差并已处理：(1) §7.2 之外新增 `console_store_workflow_schema.py`（表结构与行解析）并将期限/激活计数 helper 放入 `workflow_budget.py`，用于满足 1000 非空行门禁，四层依赖方向不变；(2) 全量核心档曾暴露共享 store 实例单 `_claim_token` 槽位在嵌套子运行释放后被清空导致父认领泄漏与误拒写，已改为按 `run_id` 隔离的 `_claim_tokens` 并补回归测试；(3) `run --max-nodes` 在 parsed command 路径用 `getattr(..., "max_nodes", 100)` 兼容旧测试命令对象，并在创建运行前拒绝非正数；(4) §7.6 原写 `negative_control: not needed` 的 rv-2 至 rv-5 已补齐实际执行的负控命令与 `expected_fail`，与 `evidence.json` 一致；(5) 中断复核发现父 CLI 被杀后旧写入子进程仍可能晚写，新增 `on_spawn` 记录真实写入进程组、missing 回执重放前的静止核对、输出路由透传与不支持时失败闭合；该轮产品源码指纹 `8b4a9ab05e366194ba7b5701d5a2f6828141ec1a69020f7891e89691dfddb055` 下已重采全部 RV。

- 合入主线后复核结果见[独立验证报告](../evidence/P0-FEAT-20261221-180531-workflow-goal-budget-recovery/P0-FEAT-20261221-180531-workflow-goal-budget-recovery.verifier-report.md)。合入主线 `6c1af113` 并修复固定命令参数被展开的问题后，重新验证了五项业务场景和计划附件，六组正负控均符合预期。后续补验写入进程身份无法落盘的场景，确认不触发重试和失败分支，仍保留待核对操作。两项人工确认仍待审阅。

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

### 2026-12-22 · 落地预算、认领版本与安全恢复
- Type: scope
- Before: 计划复用既有认领和检查点，但旧中断工具仍可能在显式恢复时重放，且没有独立运行的人工取消入口。
- After: 增加版本化 Goal/操作检查点、认领令牌与单调版本、只读回执恢复、workflow cancel 和 run --max-nodes；既有认领表原地兼容迁移，不新增表。
- Reason: 实际崩溃验证要求执行前已有稳定操作身份，且人工决定必须在后续启动和旧写入提交两处同时生效。
- Impact: FR-1 至 FR-4 的验收范围不缩减；新增入口用于真实恢复与跨进程计量取证，旧定义和无操作身份的中断记录保持失败闭合。
- Review: 执行侧回归与真实 RV 已完成，最终 runner 独立复核待交付门禁执行。

### 2026-12-22 · 修正等待期限与尝试关联
- Type: behavior
- Before: 等待期间到期会走通用节点失败，丢失 Goal 的结构化缺口；完成或等待时 outputs.goal 可能保留上一轮 last_attempt_id。
- After: 新尝试创建前先核对 Goal 全部限额，到期保留缺口且不产生空调用 attempt；保存时让 Goal 摘要与当前真实 attempt 对齐。
- Reason: 最终实现审查发现暂停恢复和机读审计两条边界未被既有场景覆盖。
- Impact: 不改变预算、恢复范围或 CLI 契约；新增真实 CLI 到期回归，并复采五项 RV 证据。
- Review: 84 条定向回归与 evidence check 5/5 已通过，完整仓库门禁待收尾。

### 2026-12-22 · 修复嵌套认领令牌隔离并完成全量门禁与证据复采
- Type: test
- Before: store 实例以单个 `_claim_token` 字段记录当前令牌，父子运行共享 store 嵌套认领时子运行覆盖父令牌；释放子运行后父运行写事务报“当前执行者不是运行认领持有者”，`PowerLoss` 场景父认领泄漏，9 条既有回归失败；两个存储/执行文件超过 1000 非空行上限；PRD 横幅仍为未开工、负控字段与实测不一致。
- After: 认领令牌改为按 `run_id` 隔离的 `_claim_tokens` 字典并新增嵌套认领隔离回归；表结构与行解析移入 `console_store_workflow_schema.py`，期限与激活计数 helper 移入 `workflow_budget.py`；补齐 rv-2 至 rv-5 负控字段，勾选有证据的 Executor-Owned 项并将 runner 独占的独立复核门禁标为 `[~]`，横幅置为 `🧍 待人工验收`，完成执行侧 Final Reconciliation。
- Reason: 嵌套子运行释放不得破坏父运行认领，过期写入者拒绝提交的安全语义必须在跨测试套件中同时成立；最终代码改动后必须重采证据并如实反映执行侧完成度。
- Impact: 不缩减 FR-1 至 FR-4、安全或范围要求，未勾选 Human-Confirmed 项，未代写独立 verifier PASS，PRD 仍留在 `tasks/pending/` 由 runner 归档（注：随后 runner 已正常将本文件移入 `tasks/archive/`，此处保留当时记录）。
- Review: 定向回归 86 passed、核心档 `just test` 353 passed、`just ci-local`、`just lint --reuse`、严格 MkDocs 构建及 `kc evidence check` 5/5 均通过；独立 verifier 复核待 runner 执行。

### 2026-12-22 · 补齐 Issue 解析清单槽位 6 的结构化证据块
- Type: evidence
- Before: runner 归档 PRD 后执行证据门禁报 `Structured evidence manifest is missing blocks for checklist item(s): 6`。核对线上 Issue 正文与 `extract_realistic_validation_items`：回退解析把 `## Realistic Validation` 小节尾部 `<!-- kc:attachments -->` 下的 Markdown 链接行 `- [tasks/workflow-agent-plan.md](...)` 当作复选框（`startswith("- [")`），使清单被解析为 6 项，而 manifest 只有 5 个块。运行中的 daemon 从主检出加载旧解析器代码，修改本工作树解析器不会改变本次门禁的清单数量。
- After: 在 `evidence.json` 追加 `item_number: 6` 的真实证据块（`scripts/rv6_plan_contract.py`），对槽位 6 链接指向的真实文件 `tasks/workflow-agent-plan.md` 做完整读取，核对交付顺序、05 行链接与价值口径、05 计量共同契约五条款，并交叉核对 canonical PRD 的 FR-1..FR-4 / rv-1..rv-5 及真实 `kc schema --json` 中的 `cancel` 与 `max-nodes`；先跑篡改“重启不刷新额度”条款的负控（退出 1）再跑正例。同步更新证据报告、验证计划与 verifier 槽位说明。
- Reason: 在不修改 GitHub Issue 外部状态、不伪造证据、不缩减 rv-1 至 rv-5 覆盖的前提下，让 manifest 精确覆盖当前 runner 实际解析出的 6 个清单槽位，并让第 6 槽位对应其真实引用的附件内容验证。
- Impact: 仅增加 manifest 第 6 块与 2 个原始证据文件（均不入代码 diff）；FR-1 至 FR-4 范围、安全要求、验收标准与 Human-Confirmed 空框均不变，PRD 保留在 runner 已归档的 `tasks/archive/` 位置。
- Review: 负控以 `AssertionError: 05 共同契约缺少条款：重启不刷新额度` 退出 1，正例输出 `RV6_PASS`；`kc evidence check` 6/6 PASS，并用 worktree 与 daemon 两个解释器分别跑通 `validate_evidence_manifest`（blocks 1..6）；PRD 通过 runner 清单与 Change Log 校验。

### 2026-12-23 · 阻止旧写入进程晚写并补齐路由安全契约
- Type: behavior
- Before: 回执为 missing 时只凭回执重放，父 CLI 被杀后仍存活的旧写入子进程可能稍后落账，造成恢复者与原写入者重复写入；输出路由未透传工作流环境白名单和写入身份回调，`--max-nodes 0` 会先创建无效运行。
- After: `IProcessRunner.on_spawn` 在真实 plain 子进程启动后记录 PID/PGID，missing 回执只有在原写入进程组确认静止后才允许补写；输出路由完整透传 `env_profile`、`env_allow_extra` 与 `on_spawn`，底层缺参时拒绝执行，非 plain 协议不伪造身份；非正数 `--max-nodes` 在建运行前拒绝。rv-3 增加晚写对抗并汇总两个负控失败，全部 RV 在指纹 `8b4a9ab05e366194ba7b5701d5a2f6828141ec1a69020f7891e89691dfddb055` 下重采。
- Reason: 恢复核对以真实 SIGKILL 复现了父进程退出不等于写入进程组静止；仅查询回执无法排除尚未落地的旧写入，静默丢弃环境白名单或身份回调也会破坏失败闭合。
- Impact: FR-1 至 FR-4 和验收条件不缩减；旧写入仍存活、身份缺失或非 POSIX 无法核对时保持 `needs_reconciliation`，进程组静止且 committed 时只补记；Human-Confirmed 空框和 runner 独立复核槽位不变，PRD 保留在原归档位置。
- Review: 新增输出路由反例先以 `TypeError` / `AssertionError` 变红再转绿；工作流与随包技能定向 120 passed、输出路由 21 passed、进程执行器 74 passed、首轮核心档 6662 passed / 3 skipped，`just lint --reuse`、严格 MkDocs、PRD 结构与归档检查及 `kc evidence check` 6/6 均通过；独立 verifier 结论仍由 runner 填写。

### 2026-12-23 · 主线冲突处理与恢复复核
- Type: evidence
- Before: 查询中接管和已释放执行者仍可能绕过执行权检查，补记可能丢失写前基线，失败调用可能绕过预算。原分支与 #701 落地后的主线存在冲突。
- After: 在启动前复核执行权，拒绝释放后的旧写入。补记沿用原始基线，非零退出及调用后异常保留已知消耗。合入主线后保留 #701 的命令隔离和路径检查。只有声明回执查询的命令模板才展开操作标识，批准命令参数保持原样。
- Reason: 重启与接管必须遵守同一份执行权、预算及外部事实。
- Impact: FR-1 至 FR-4 及原五项业务验收范围不变，计划附件单独取证。没有代签人审或更改发布权限。
- Review: 合入主线后 267 条专项回归及 6/6 证据复跑通过，独立只读复核 PASS。晚写场景两次间歇性失败后复测通过，原因未确定，详见执行侧报告。

### 2026-12-23 · 写入已启动但身份保存失败
- Type: behavior
- Before: 写入进程启动后保存身份报错，子进程仍能执行，普通失败路径也可能将工作流推进到成功。
- After: 回调失败时尝试终止进程树、关闭管道并回收直接子进程。工作流保留未决操作与未知尝试，在核对前不重试、不派发后继。
- Reason: 即刻终止进程无法排除已发生的外部写入。
- Impact: 修复 FR-3、FR-4 的异常路径，保留 CLI 退出码和人工确认范围。
- Review: 真实 CLI 复现后回归通过。独立只读复核和六项证据复跑通过，原始记录见证据目录的 identity-failure 子目录。
