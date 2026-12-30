# PRD: Agent 会话控制与人工接管

- GitHub Issue: https://github.com/ZataZhang/keda/issues/705

- lifecycle_presets:
  - implementation: kimi-k3-1-pro
  - fix: kimi-k3-1-pro
  - closeout: kimi-k3-1-pro
  - verifier: codex-luna-max
  - review: codex-terra-max
  - supervisor: codex-terra-medium

> ⛔ **交付前置**：Stack 接续 04 工作流 Loop 分组与有界返工，上游 PR 就绪后开工。
> 以 §8 Delivery Dependencies 为准。
>
> ⏸️ **验收状态**：验证阻塞。
> 以 §9 Acceptance Checklist 为准。

[六项计划](../workflow-agent-plan.md) · 03 / 06 · P1。先看 A 部分的行为和取舍，再按 B 部分实施。

## Feature Overview (功能一览)

现有等待节点可以接收回复。正在工作的助手能否被引导、暂停或分叉，取决于具体执行器和会话状态。

操作者可以给当前轮补充约束，让任务停在安全位置，或在确认后继续。每次动作都能核对实际回执。

- **区分动作语义**（FR-1）
- **精确定位与去重**（FR-2）
- **区分已接收和已生效**（FR-3）
- **隔离探索与写入**（FR-4）

行为样例见 §1，逐项要求见 §10。

# Part A · 人审层 (Review Layer)

## 1. Introduction & Goals

### Problem Statement

现有等待节点可以接收回复。正在工作的助手能否被引导、暂停或分叉，取决于具体执行器和会话状态。

### Interpretation (解读回显)

我的理解是，只开放该会话已验证的动作，收到回执才显示生效。如果出现“人工取消后旧的自动续做请求到达”，可直接用最后一行的结果判断是否符合预期。

| 验证方式 | 输入 / 操作 | 期望观察到的结果 |
| --- | --- | --- |
| 👀 人审 + 自动验证 | 运行中追加范围说明，暂停后再继续 | 说明进入原会话且只发送一次，暂停期间不启动下一轮，继续后目标和已用预算保留 |
| 🤖 自动验证 | 重复提交相同的继续请求，随后用旧状态发起中断 | 返回首次回执，旧请求被拒绝，没有第二个写入者 |
| 🤖 自动验证 | 执行器不支持暂停，或中断请求一直未确认 | 前者说明能力缺口且不发请求，后者显示待核对，不显示已停止 |
| 🤖 自动验证 | 从已暂停的会话分叉以比较方案 | 子会话有独立身份且只读，父会话保持暂停，工作树内容不变 |
| 🤖 自动验证 | 人工取消后旧的自动续做请求到达 | 取消保留已发生的写入，旧请求不能恢复执行 |

**我默默定了这些**

- 只开放该会话已验证的动作，收到回执才显示生效。
- 暂停请求可能仍在传递，误报成功会让人误以为写入已停止。

**我理解为不做**

- 跨仓库接管、修改既有历史、自动合并分叉或把终止伪装成暂停。

- [ ] 我确认这段解读与行为样例准确表达了我的需求。

### What The User Gets

操作者可以给当前轮补充约束，让任务停在安全位置，或在确认后继续。每次动作都能核对实际回执。

### Measurable Objectives

同一请求最多一次投递。暂停确认期间无新增工作，过期操作零投递，只读分叉对父工作树零修改。

## 2. Human Review Map (介入与风险地图)

迟到控制可能中断错误会话。暂停请求可能仍在传递，误报成功会让人误以为写入已停止。

**请确认：** 是否采用以下推荐方案？

- [ ] 只开放该会话已验证的动作，收到回执才显示生效（推荐）
- [ ] 所有工具显示相同按钮，收到请求就显示完成

**验收：** 运行中追加范围说明，暂停后再继续，确认说明进入原会话且只发送一次，暂停期间不启动下一轮，继续后目标和已用预算保留。

**自动门禁，不需要逐项人工审阅**　自动核对控制对象与请求回执，保留失败对照与回读结果。

**本次明确不涉及**　跨仓库接管、修改既有历史、自动合并分叉或把终止伪装成暂停。

## 3. Usage And Impact After Implementation

选择目标轮次 → 校验权限及版本 → 投递控制动作 → 读取真实回执 → 重新核对会话。

周报撰写过程中发现统计范围有误，操作者给当前轮补一句“排除草稿”。需要检查文件时先请求暂停，确认静止后再查看。继续沿用原有会话和剩余额度。如果工具只能在两轮之间停下，界面应说明这一限制。 已启动的运行使用原定义。

## 4. Requirement Shape

使用者为仓库工作流作者和获授权的运行操作者。触发点为“选择目标轮次”。范围限当前仓库、工作流和选中的运行，沿用既有权限与执行环境。

# Part B · 执行器层 (Build Layer)

## 5. Repository Context And Architecture Fit

复用 `workflow-runs/{run_id}/respond` 的鉴权与范围解析，不改变等待节点语义。已有 handoff 管理任务接手，当前工作流控制面需单独绑定实际执行实例。Codex 试验提示恢复可能自动触发工作，历史分叉不等于工作树隔离。

参考[相关既有设计](../archive/P1-FEAT-20261208-110500-kc-handoff-midrun-reassignment.md)与[共同契约](../workflow-agent-plan.md)。API 只调用 Core，Core 负责状态判断，Engine 适配工具，Infrastructure 承担协议与持久化。No frontend impact。本项仅交付执行或接口行为。Console 展示由 06 负责，frontend-admin 不变。

## 6. Recommendation

### Recommended Approach

只开放该会话已验证的动作，收到回执才显示生效。放弃“所有工具显示相同按钮，收到请求就显示完成”。暂停请求可能仍在传递，误报成功会让人误以为写入已停止。

### Proposed Solution Summary (实现机制)

控制请求 → 权限和版本 → 执行持有者 → 工具回执 → 状态回读。沿用冻结定义和执行记录，复用已有工作树、权限、运行详情及存储边界。按 §7 分层接入。

## 7. Implementation Guide

以下是实施前的建议。实现过程中若发现现有契约不同，先更新影响树、决策与验证样例。

### 7.1 Core Logic

1. 拟新增 `kc workflow control` 和 `POST /api/v1/agent-runner/workflow-runs/{run_id}/control`，同一个 Core 用例校验请求。按仓库解析目标，调用端不接受任意外部 session ID。原始补充文本只传目标，审计保存脱敏摘要。
2. 复用 05 的所有权版本与持久检查点。先查同请求回执，再原子核对预期状态和权限，登记意图后交由持有者投递。进程退出后不能仅凭 requested 重发。能力按动作分别声明，单独验证原生暂停和轮间暂停，界面须区分两者。
3. steer 绑定活跃轮次，过期不自动转为下一轮。pause 先关自动续做再等静止回执。resume 只从已确认的暂停点恢复，观察会话是否已经启动，再决定是否下发新轮。interrupt 未停止目标时保持待核对。cancel 终态拒绝后续自动或手动恢复。
4. fork 仅在已暂停且工具支持独立历史和只读沙箱时创建。保存父子关系与退出状态，禁止写入、发布和驱动父图。人工接管后释放自动执行权，新的显式授权才能继续。

```mermaid
flowchart TD
  N0["选择目标轮次"] --> N1["校验权限及版本"]
  N1["校验权限及版本"] --> N2["投递控制动作"]
  N2["投递控制动作"] --> N3["读取真实回执"]
  N3["读取真实回执"] --> N4["重新核对会话"]
```

### 7.2 Change Impact Tree

```text
.
├── src/backend/api/cli_parsed_commands/workflow.py
│   [修改]
│   【总结】增加按执行实例发起控制的入口
├── src/backend/api/routes/agent_runner_workflows.py
│   [修改]
│   【总结】校验仓库范围并返回回执
├── src/backend/core/use_cases/workflow_control.py
│   [新增]
│   【总结】核对版本、动作与请求身份
├── src/backend/engines/agent_runner/workflow_goal.py
│   [修改]
│   【总结】按当前轮次分发已验证动作
├── src/backend/infrastructure/codex_goal.py
│   [修改]
│   【总结】读取会话及暂停回执
├── src/backend/infrastructure/persistence/console_store_workflows.py
│   [修改]
│   【总结】原子登记意图和回执
├── tests/test_workflow_control.py
│   [新增]
│   【总结】模拟迟到回执与竞争操作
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
| FR-1、FR-2 配置与入口 | R3 | 迟到控制可能中断错误会话 | 走真实入口，rv-1 做正反对照，rv-2 核对边界 |
| FR-3、FR-4 执行与恢复 | R3 | 错误推进会影响持久状态 | 独立读回控制对象与请求回执，rv-3 至 rv-5 校验失败分支 |
| 指南与兼容示例 | R1 | 示例如有偏差会误导作者 | 校验示例，构建站点并复查旧定义 |

### 7.5 Executor Drift Guard

```bash
rg -n 'respond|resumed_session_id|interrupt' src/backend frontend-public
just lint --reuse
just test
uv run mkdocs build --site-dir "$(mktemp -d)"
```

检查旧定义和预置流程回归，禁止通过修改守卫放行。任何 CLI 表面变更同步随包操作技能。按验证计划先运行失败对照，再验证真实入口。仅在隔离的临时仓库及授权测试环境执行，缺失真实工具或权限时记录阻塞，不伪造通过。

### 7.6 Realistic Validation Plan

在临时仓库用真实工具启动可暂停的长任务。两个独立客户端以同一版本发请求，使用真实控制入口逐一执行动作，另选不支持的配置档。用本地传输代理只丢弃回执。

实施后在隔离测试仓库下，用 `kc workflow apply --create --file goal-demo.json --repo .` 导入与样例匹配的完整定义，执行 `kc workflow validate goal-demo --repo .`。下列运行标识取自实际响应。每例重置样本，保留不同进程读到的终态。拟新增入口随实现补齐准确命令，脚本仅放在对应证据目录的 `scripts/` 内。

```yaml
- id: rv-1
  behavior: 运行中追加范围说明，暂停后再继续
  reviewer: human
  real_entry: 拟新增 kc workflow control，使用当前运行、执行、尝试和状态版本 → kc workflow run-show "$RUN_ID" --repo . --json → 运行中追加范围说明，暂停后再继续
  expected: 说明进入原会话且只发送一次，暂停期间不启动下一轮，继续后目标和已用预算保留
  mock_boundary: 隔离真实仓库、CLI、数据库和运行服务。只允许控制样本输入和故障时机，不伪造判断、状态或回执。
  tier: R3
  test_layer: sandbox
  required_for_acceptance: true
  critical_value_source: 在临时仓库用真实工具启动可暂停的长任务。两个独立客户端以同一版本发请求，使用真实控制入口逐一执行动作，另选不支持的配置档。用本地传输代理只丢弃回执。 运行身份和版本取自真实响应。
  must_cross: 控制请求 → 权限和版本 → 执行持有者 → 工具回执 → 状态回读
  forbidden_bypasses: 不直接调用内部判断，不预填运行表，不用退出码或原型替代实际交付。
  fresh_state_probe: 从第二个客户端核对回执、会话、预算和工作树，对照底层调用次数和父子关系
  final_tree_evidence: 在 tasks/evidence/P1-FEAT-20261221-180531-workflow-agent-session-control 记录 rv-1 的脱敏原始观察、命令、HEAD 和代码树摘要，相关改动后重跑。
  negative_control: 保留上一轮的状态版本再投递一次控制，预期拒绝且当前轮无新增指令
  expected_fail: 对照组无法满足正向验收，报告需定位差异。保留上一轮的状态版本再投递一次控制，预期拒绝且当前轮无新增指令
  presentation: tasks/evidence/P1-FEAT-20261221-180531-workflow-agent-session-control/rv-1-review.txt
- id: rv-2
  behavior: 重复提交相同的继续请求，随后用旧状态发起中断
  reviewer: verifier
  real_entry: 拟新增 kc workflow control，使用当前运行、执行、尝试和状态版本 → kc workflow run-show "$RUN_ID" --repo . --json → 重复提交相同的继续请求，随后用旧状态发起中断
  expected: 返回首次回执，旧请求被拒绝，没有第二个写入者
  mock_boundary: 隔离真实仓库、CLI、数据库和运行服务。只允许控制样本输入和故障时机，不伪造判断、状态或回执。
  tier: R3
  test_layer: sandbox
  required_for_acceptance: true
  critical_value_source: 在临时仓库用真实工具启动可暂停的长任务。两个独立客户端以同一版本发请求，使用真实控制入口逐一执行动作，另选不支持的配置档。用本地传输代理只丢弃回执。 运行身份和版本取自真实响应。
  must_cross: 控制请求 → 权限和版本 → 执行持有者 → 工具回执 → 状态回读
  forbidden_bypasses: 不直接调用内部判断，不预填运行表，不用退出码或原型替代实际交付。
  fresh_state_probe: 从第二个客户端核对回执、会话、预算和工作树，对照底层调用次数和父子关系
  final_tree_evidence: 在 tasks/evidence/P1-FEAT-20261221-180531-workflow-agent-session-control 记录 rv-2 的脱敏原始观察、命令、HEAD 和代码树摘要，相关改动后重跑。
  negative_control: not needed — 逐项比对独立读回的具体状态和次数，任何一项不符即失败。
- id: rv-3
  behavior: 执行器不支持暂停，或中断请求一直未确认
  reviewer: verifier
  real_entry: 拟新增 kc workflow control，使用当前运行、执行、尝试和状态版本 → kc workflow run-show "$RUN_ID" --repo . --json → 执行器不支持暂停，或中断请求一直未确认
  expected: 前者说明能力缺口且不发请求，后者显示待核对，不显示已停止
  mock_boundary: 隔离真实仓库、CLI、数据库和运行服务。只允许控制样本输入和故障时机，不伪造判断、状态或回执。
  tier: R3
  test_layer: sandbox
  required_for_acceptance: true
  critical_value_source: 在临时仓库用真实工具启动可暂停的长任务。两个独立客户端以同一版本发请求，使用真实控制入口逐一执行动作，另选不支持的配置档。用本地传输代理只丢弃回执。 运行身份和版本取自真实响应。
  must_cross: 控制请求 → 权限和版本 → 执行持有者 → 工具回执 → 状态回读
  forbidden_bypasses: 不直接调用内部判断，不预填运行表，不用退出码或原型替代实际交付。
  fresh_state_probe: 从第二个客户端核对回执、会话、预算和工作树，对照底层调用次数和父子关系
  final_tree_evidence: 在 tasks/evidence/P1-FEAT-20261221-180531-workflow-agent-session-control 记录 rv-3 的脱敏原始观察、命令、HEAD 和代码树摘要，相关改动后重跑。
  negative_control: not needed — 逐项比对独立读回的具体状态和次数，任何一项不符即失败。
- id: rv-4
  behavior: 从已暂停的会话分叉以比较方案
  reviewer: verifier
  real_entry: 拟新增 kc workflow control，使用当前运行、执行、尝试和状态版本 → kc workflow run-show "$RUN_ID" --repo . --json → 从已暂停的会话分叉以比较方案
  expected: 子会话有独立身份且只读，父会话保持暂停，工作树内容不变
  mock_boundary: 隔离真实仓库、CLI、数据库和运行服务。只允许控制样本输入和故障时机，不伪造判断、状态或回执。
  tier: R3
  test_layer: sandbox
  required_for_acceptance: true
  critical_value_source: 在临时仓库用真实工具启动可暂停的长任务。两个独立客户端以同一版本发请求，使用真实控制入口逐一执行动作，另选不支持的配置档。用本地传输代理只丢弃回执。 运行身份和版本取自真实响应。
  must_cross: 控制请求 → 权限和版本 → 执行持有者 → 工具回执 → 状态回读
  forbidden_bypasses: 不直接调用内部判断，不预填运行表，不用退出码或原型替代实际交付。
  fresh_state_probe: 从第二个客户端核对回执、会话、预算和工作树，对照底层调用次数和父子关系
  final_tree_evidence: 在 tasks/evidence/P1-FEAT-20261221-180531-workflow-agent-session-control 记录 rv-4 的脱敏原始观察、命令、HEAD 和代码树摘要，相关改动后重跑。
  negative_control: not needed — 逐项比对独立读回的具体状态和次数，任何一项不符即失败。
- id: rv-5
  behavior: 人工取消后旧的自动续做请求到达
  reviewer: verifier
  real_entry: 拟新增 kc workflow control，使用当前运行、执行、尝试和状态版本 → kc workflow run-show "$RUN_ID" --repo . --json → 人工取消后旧的自动续做请求到达
  expected: 取消保留已发生的写入，旧请求不能恢复执行
  mock_boundary: 隔离真实仓库、CLI、数据库和运行服务。只允许控制样本输入和故障时机，不伪造判断、状态或回执。
  tier: R3
  test_layer: sandbox
  required_for_acceptance: true
  critical_value_source: 在临时仓库用真实工具启动可暂停的长任务。两个独立客户端以同一版本发请求，使用真实控制入口逐一执行动作，另选不支持的配置档。用本地传输代理只丢弃回执。 运行身份和版本取自真实响应。
  must_cross: 控制请求 → 权限和版本 → 执行持有者 → 工具回执 → 状态回读
  forbidden_bypasses: 不直接调用内部判断，不预填运行表，不用退出码或原型替代实际交付。
  fresh_state_probe: 从第二个客户端核对回执、会话、预算和工作树，对照底层调用次数和父子关系
  final_tree_evidence: 在 tasks/evidence/P1-FEAT-20261221-180531-workflow-agent-session-control 记录 rv-5 的脱敏原始观察、命令、HEAD 和代码树摘要，相关改动后重跑。
  negative_control: not needed — 逐项比对独立读回的具体状态和次数，任何一项不符即失败。
```

## 8. Delivery Dependencies
- Depends on tasks/issues: #704
- Gate type: hard
- Sequence: stack

- Notes: 直接上游为 04。其他前置通过同一条 Stack 链传递。开始实现前先检查当前分支是否已包含上游交付。若当前分支只有预发布的 PRD，先获取并合入依赖标记对应的上游 PR 分支，保留本任务发布材料。上游已合并则核对最新主线。不得覆盖上游或强推。

## 9. Acceptance Checklist

### 9.1 Human Review Surface

以下为计划交付物，实施验证后生成。D-01 对应 rv-1，人工关注控制对象与请求回执。自动断言、失败轨迹与其他核对记录由执行方和独立复核方检查。

| 场景 | 打开证据 | 核对要点 |
| --- | --- | --- |
| rv-1 · 运行中追加范围说明，暂停后再继续 | `cat tasks/evidence/P1-FEAT-20261221-180531-workflow-agent-session-control/rv-1-review.txt` | 说明进入原会话且只发送一次，暂停期间不启动下一轮，继续后目标和已用预算保留 |

### Human-Confirmed

- [ ] 确认 D-01 的选择及 §1 行为范围。
- [ ] 查看 §9.1 的实际证据并确认符合预期。

### Executor-Owned

- [ ] rv-1　说明进入原会话且只发送一次，暂停期间不启动下一轮，继续后目标和已用预算保留。证据报告附独立回读和脱敏轨迹。
- [ ] rv-2　返回首次回执，旧请求被拒绝，没有第二个写入者。证据报告附独立回读和脱敏轨迹。
- [ ] rv-3　前者说明能力缺口且不发请求，后者显示待核对，不显示已停止。证据报告附独立回读和脱敏轨迹。
- [ ] rv-4　子会话有独立身份且只读，父会话保持暂停，工作树内容不变。证据报告附独立回读和脱敏轨迹。
- [ ] rv-5　取消保留已发生的写入，旧请求不能恢复执行。证据报告附独立回读和脱敏轨迹。
- [ ] FR-1 至 FR-4 有对应回归覆盖，记录复用检查、核心测试与文档构建结果。
- [ ] 在 `tasks/evidence/P1-FEAT-20261221-180531-workflow-agent-session-control/` 生成同名 verification-plan、evidence-report 和 verifier-report 三份 Markdown 报告，独立复核 PASS 后完成最终对账。

## 10. Functional Requirements

- FR-1 **区分动作语义**　steer 补充当前轮，pause 保留目标，resume 接续同一会话，interrupt 结束当轮并禁止自动接续，cancel 终止本次运行，fork 创建只读分支。
- FR-2 **精确定位与去重**　动作绑定 run_id、execution_id、attempt_id、预期状态版本、request_id 和操作者。重放相同请求返回历史结果，内容冲突拒绝。
- FR-3 **区分已接收和已生效**　按动作记录 requested、applied、rejected、unknown，回执丢失不得假设已经暂停。拒绝无权、失效、跨仓库和终态操作。
- FR-4 **隔离探索与写入**　分叉只读、计算量计入共同预算，不继承写权限，不改父节点结果。接管优先于自动续做。

## 11. Non-Goals

不包含跨仓库接管、修改既有历史、自动合并分叉或把终止伪装成暂停。

## 12. Risks And Follow-Ups

控制请求可能与节点结束同时发生。迟到指令保留原执行标识，不能转投下一轮。若某工具无法安全暂停或分叉，只关闭对应动作，保留可验证的其余能力。

## 13. Decision Log

| ID | Chosen | Rejected | Rationale |
| --- | --- | --- | --- |
| D-01 | 只开放该会话已验证的动作，收到回执才显示生效 | 所有工具显示相同按钮，收到请求就显示完成 | 暂停请求可能仍在传递，误报成功会让人误以为写入已停止。 |

### Final Reconciliation

- Interpretation: 控制请求按会话接收回执，不将未确认的中断当作已停止。
- Public behavior and contracts: CLI 与 API 共用请求版本和幂等规则，分叉保留父级暂停。
- Related PRD status: #704 已合入，#706 接续同一持久化实现。
- Requirements and risks: 先前真实会话有延迟写入，修复后已重放绑定前进程取消，仍需原生会话复查。
- Reconciled differences: 发布时共享计划的四条待办链接已经随上游归档，正文需求未变。
- Validation blocker: 最终树缺真实 Codex 活跃轮中断后超过 39 秒的独立工作树回读与独立验收。
- Validation follow-up: 沿 #705 的 rv-5 在隔离仓库重新验证活动线程和延迟写入窗口，保留独立复核结果。

## Change Log

### 2026-12-27 · 取消与暂停修复
- Type: evidence
- Before: 绑定之前无法取消托管子进程，分叉可能解除暂停。
- After: 托管进程持有取消探针，控制端校验线程，分叉后需明确恢复。
- Reason: 避免错误接管及取消后写入。
- Impact: 父进程监督、控制端点、SQLite 领取。
- Review: 已复核上述代码修复，原生场景待补验。


### 2026-12-21 · 创建独立需求
- Type: scope
- Before: 现有等待节点可以接收回复。正在工作的助手能否被引导、暂停或分叉，取决于具体执行器和会话状态。
- After: 操作者可以给当前轮补充约束，让任务停在安全位置，或在确认后继续。每次动作都能核对实际回执。
- Reason: 暂停请求可能仍在传递，误报成功会让人误以为写入已停止。
- Impact: 选择目标轮次 → 校验权限及版本 → 投递控制动作 → 读取真实回执 → 重新核对会话。
- Review: 待实施与独立复核。

### 2026-12-22 · 确定执行顺序和模型
- Type: doc
- Before: 逻辑依赖按主线合并排序，模型尚未绑定。
- After: 本次以 02 → 05 → 01 → 04 → 03 → 06 交付，后五项使用单上游 Stack。阶段模型见文件头。
- Reason: 单个 Stack 节点只能直接接续一个上游分支。
- Impact: 运行排期改为串行，原始功能范围和验收条件保持不变。
- Review: 已确认使用 Stack 和本组模型分工，实际验收仍待实施。
