# PRD: 工作流 Loop 分组与有界返工

- GitHub Issue: https://github.com/ZataZhang/keda/issues/704

- lifecycle_presets:
  - implementation: kimi-k3-1-pro
  - fix: kimi-k3-1-pro
  - closeout: kimi-k3-1-pro
  - verifier: codex-luna-max
  - review: codex-terra-max
  - supervisor: codex-terra-medium

> ⛔ **交付前置**：Stack 接续 #703（01 通用 Goal 模式与 Agent 能力选择），上游 PR 就绪后开工。
> 以 §8 Delivery Dependencies 为准。
>
> 🧍 **验收状态**：待人工验收 — 执行侧已完成，仅剩 2 项 Human-Confirmed 未确认，证据包见 §9。
> 本行是 §9 Acceptance Checklist 的投影，**那里是唯一事实源**。

[六项计划](../workflow-agent-plan.md) · 04 / 06 · P1。先看 A 部分的行为和取舍，再按 B 部分实施。

## Feature Overview (功能一览)

行为样例见 §1，逐项要求见 §10。

**现在**　工作流已允许有上限的回边。作者仍需自己拼接检查失败、返工次数和终止条件，容易把服务错误也送回写作节点。

**改动**　作者把撰写、复核、修订组织在一个有次数限制的回路中。只在复核给出可修正的缺口时回到指定节点。

**范围**　沿用现有图、激活记录和冻结定义；不做无限或嵌套循环，旧图与旧式有界回路保持原语义。

- **用现有图表达回路**（FR-1）
- **明确返工门槛**（FR-2）
- **计数和退出可重建**（FR-3）
- **限制重复副作用**（FR-4）

# Part A · 人审层 (Review Layer)

## 1. Introduction & Goals

### Problem Statement

工作流已允许有上限的回边。作者仍需自己拼接检查失败、返工次数和终止条件，容易把服务错误也送回写作节点。

### Interpretation (解读回显)

我的理解是，沿用图上的边和激活上限，增加显式返工条件和分组。如果出现“第一轮结束后重启，并同时修改工作流定义”，可直接用最后一行的结果判断是否符合预期。

| 验证方式 | 输入 / 操作 | 期望观察到的结果 |
| --- | --- | --- |
| 👀 人审 + 自动验证 | 第一轮复核指出缺少来源，第二轮复核通过 | 只重复修订和复核，初始收集与最终交付各一次，记录两轮 |
| 🤖 自动验证 | 第一轮就满足全部要求 | 直接走成功出口，修订次数为零 |
| 🤖 自动验证 | 最多两轮，第二轮仍缺件 | 停在上限并保留缺口，没有第三轮或成功交付 |
| 🤖 自动验证 | 复核命令异常、需要审批或结果未知 | 均不走返工边，分别保留失败、等待人工或待核对原因 |
| 🤖 自动验证 | 第一轮结束后重启，并同时修改工作流定义 | 旧运行继续使用冻结版本和已有计数，同一轮不会重复调度 |

**我默默定了这些**

- 沿用图上的边和激活上限，增加显式返工条件和分组。
- 现有引擎已经记录每次激活。沿用这些记录便于计费、重启和定位。

**我理解为不做**

- 无限或嵌套循环、定时巡检、重复发布、替换节点内部的 Goal。

- [ ] 我确认这段解读与行为样例准确表达了我的需求。

### What The User Gets

作者把撰写、复核、修订组织在一个有次数限制的回路中。只在复核给出可修正的缺口时回到指定节点。

### Measurable Objectives

两轮样本中收集一次、复核两次、修订一次、交付一次。达到上限后无第三轮，系统故障不触发修订。

## 2. Human Review Map (介入与风险地图)

回边可能重复发布。现有引擎已经记录每次激活。沿用这些记录便于计费、重启和定位。

**请确认：** 是否采用以下推荐方案？

- [ ] 沿用图上的边和激活上限，增加显式返工条件和分组（推荐）
- [ ] 新增可以递归执行任意子图的循环节点

**验收：** 第一轮复核指出缺少来源，第二轮复核通过，确认只重复修订和复核，初始收集与最终交付各一次，记录两轮。

**自动门禁，不需要逐项人工审阅**　自动核对分组轮数及交付次数，保留失败对照与回读结果。

**本次明确不涉及**　无限或嵌套循环、定时巡检、重复发布、替换节点内部的 Goal。

## 3. Usage And Impact After Implementation

进入分组 → 运行组内节点 → 检查交付 → 按缺口有限返工或退出。

把资料收集留在循环外。撰写后交由另一个角色核对来源。复核不通过时只把缺口交给修订者，修订后再复核。两轮仍未解决就列出缺口交还作者，避免重复发布或反复收集资料。 已启动的运行使用原定义。

## 4. Requirement Shape

使用者为自定义工作流作者与运行维护者。触发点为“进入分组”。范围限当前仓库、工作流和选中的运行，沿用既有权限与执行环境。

# Part B · 执行器层 (Build Layer)

## 5. Repository Context And Architecture Fit

`WorkflowDefinition`、`WorkflowEdge.on_result`、`WorkflowNode.max_activations` 与激活历史已存在。沿用工作流定义校验和执行推进，独立工作流记忆与评估、节点化讨论另有 PRD，不作为运行依赖。

参考[相关既有设计](../archive/P1-FEAT-20261126-214529-configurable-durable-workflows.md)与[共同契约](../workflow-agent-plan.md)。API 只调用 Core，Core 负责状态判断，Engine 适配工具，Infrastructure 承担协议与持久化。No frontend impact。本项仅交付执行或接口行为。Console 展示由 06 负责，frontend-admin 不变。

## 6. Recommendation

### Recommended Approach

沿用图上的边和激活上限，增加显式返工条件和分组。放弃“新增可以递归执行任意子图的循环节点”。现有引擎已经记录每次激活。沿用这些记录便于计费、重启和定位。

### Proposed Solution Summary (实现机制)

冻结定义 → 激活 → 检查 → 回边预留 → 最终交付。沿用冻结定义和执行记录，复用已有工作树、权限、运行详情及存储边界。按 §7 分层接入。

## 7. Implementation Guide

以下是实施前的建议。实现过程中若发现现有契约不同，先更新影响树、决策与验证样例。

### 7.1 Core Logic

1. 例如 `collect → draft → review`，review.success → deliver，review.failed → revise → review。组成员 draft、review、revise，入口 draft，检查 review，返工目标 revise，上限 2。review 允许两次激活，revise 一次。节点需有足够且有限的激活额度。单次执行节点及旧式回路继续按旧规则解析。
2. 定义校验使用图可达性检查单入口、唯一检查节点和唯一返工边，拒绝其他重入路径、组间交叠与组内不可重放的发布、通知或外部写入。默认未知副作用不可重复。组内文件写入限制在同一受控工作树。
3. 在选中 failed 边前验证检查输出，缺 verdict 或系统故障保持失败。借助 05 的执行权与检查点将 `loop_id,iteration,source_execution_id,gaps,exit_reason` 和下一激活一并提交。对同一来源执行只分配一次。冻结定义不随上游编辑漂移。
4. complete 沿唯一成功出口。blocked、unknown、耗尽或无进展停止并写原因，最终检查优先于再分配额度。同一组内的 Goal 轮次只影响自己的激活以及共享预算，绝不累计成多次返工。

```mermaid
flowchart TD
  N0["进入分组"] --> N1["运行组内节点"]
  N1["运行组内节点"] --> N2["检查交付"]
  N2["检查交付"] --> N3["按缺口有限返工或退出"]
```

### 7.2 Change Impact Tree

```text
.
├── src/backend/core/shared/models/workflow.py
│   [修改]
│   【总结】添加可选分组元数据与能力重复激活声明
├── src/backend/core/use_cases/workflow_loops.py
│   [新增]
│   【总结】集中分组结构校验、轮次重建、缺口门槛和退出原因
├── src/backend/core/use_cases/workflow_definitions.py
│   [修改]
│   【总结】检查可达性、激活上限与副作用
├── src/backend/core/use_cases/workflow_execution.py
│   [修改]
│   【总结】根据缺件和运行额度选择后继并原子提交
├── src/backend/engines/agent_runner/workflow_capabilities.py
│   [修改]
│   【总结】声明可重复组员能力与 Agent 基线输出
├── src/backend/engines/agent_runner/workflow_completion_capabilities.py
│   [修改]
│   【总结】核对触发本次检查的直接生产者基线
├── src/backend/engines/agent_runner/workflow_local_capabilities.py
│   [修改]
│   【总结】保存独立 Agent 的生产者基线
├── tests/test_workflow_bounded_loop.py
│   [新增]
│   【总结】覆盖边界轮次、失败门槛、旧图和恢复幂等
├── docs/guides/configurable-workflows.md
│   [修改]
│   【总结】补充完整配置、失败出口及兼容示例
├── mkdocs.yml
│   [核对，无需修改]
│   【总结】现有导航已包含工作流指南
├── src/backend/engines/agent_runner/templates/skills/kedacode-operator/references/workflow.md
│   [修改]
│   【总结】同步分组配置和结果读取方式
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
| FR-1、FR-2 配置与入口 | R3 | 回边可能重复发布 | 走真实入口，rv-1 做正反对照，rv-2 核对边界 |
| FR-3、FR-4 执行与恢复 | R3 | 错误推进会影响持久状态 | 独立读回分组轮数及交付次数，rv-3 至 rv-5 校验失败分支 |
| 指南与兼容示例 | R1 | 示例如有偏差会误导作者 | 校验示例，构建站点并复查旧定义 |

### 7.5 Executor Drift Guard

```bash
rg -n 'max_activations|on_result' src/backend frontend-public
just lint --reuse
just test
uv run mkdocs build --site-dir "$(mktemp -d)"
```

检查旧定义和预置流程回归，禁止通过修改守卫放行。任何 CLI 表面变更同步随包操作技能。按验证计划先运行失败对照，再验证真实入口。仅在隔离的临时仓库及授权测试环境执行，缺失真实工具或权限时记录阻塞，不伪造通过。

### 7.6 Realistic Validation Plan

在临时仓库应用含收集、撰写、复核、修订和交付的定义，用受控本地命令生成报告和记录交付次数。首轮后重启调度进程，更新定义并另开新运行。

实施后在隔离测试仓库下，用 `kc workflow apply --create --file goal-demo.json --repo .` 导入与样例匹配的完整定义，执行 `kc workflow validate goal-demo --repo .`。下列运行标识取自实际响应。每例重置样本，保留不同进程读到的终态。拟新增入口随实现补齐准确命令，脚本仅放在对应证据目录的 `scripts/` 内。

```yaml
- id: rv-1
  behavior: 第一轮复核指出缺少来源，第二轮复核通过
  reviewer: human
  real_entry: kc workflow run goal-demo --repo . --json → kc workflow run-show "$RUN_ID" --repo . --json → 第一轮复核指出缺少来源，第二轮复核通过
  expected: 只重复修订和复核，初始收集与最终交付各一次，记录两轮
  mock_boundary: 隔离真实仓库、CLI、数据库和运行服务。只允许控制样本输入和故障时机，不伪造判断、状态或回执。
  tier: R3
  test_layer: sandbox
  required_for_acceptance: true
  critical_value_source: 在临时仓库应用含收集、撰写、复核、修订和交付的定义，用受控本地命令生成报告和记录交付次数。首轮后重启调度进程，更新定义并另开新运行。 运行身份和版本取自真实响应。
  must_cross: 冻结定义 → 激活 → 检查 → 回边预留 → 最终交付
  forbidden_bypasses: 不直接调用内部判断，不预填运行表，不用退出码或原型替代实际交付。
  fresh_state_probe: 按执行序号读取节点轨迹、分组计数和冻结版本，对照最终交付文件中的唯一记录
  final_tree_evidence: 在 tasks/evidence/P1-FEAT-20261221-180531-workflow-bounded-loop 记录 rv-1 的脱敏原始观察、命令、HEAD 和代码树摘要，相关改动后重跑。
  negative_control: 保持 failed 结果但将缺件换成检查工具故障，修订调用必须为零
  expected_fail: 对照组无法满足正向验收，报告需定位差异。保持 failed 结果但将缺件换成检查工具故障，修订调用必须为零
  presentation: tasks/evidence/P1-FEAT-20261221-180531-workflow-bounded-loop/rv-1-review.txt
- id: rv-2
  behavior: 第一轮就满足全部要求
  reviewer: verifier
  real_entry: kc workflow run goal-demo --repo . --json → kc workflow run-show "$RUN_ID" --repo . --json → 第一轮就满足全部要求
  expected: 直接走成功出口，修订次数为零
  mock_boundary: 隔离真实仓库、CLI、数据库和运行服务。只允许控制样本输入和故障时机，不伪造判断、状态或回执。
  tier: R3
  test_layer: sandbox
  required_for_acceptance: true
  critical_value_source: 在临时仓库应用含收集、撰写、复核、修订和交付的定义，用受控本地命令生成报告和记录交付次数。首轮后重启调度进程，更新定义并另开新运行。 运行身份和版本取自真实响应。
  must_cross: 冻结定义 → 激活 → 检查 → 回边预留 → 最终交付
  forbidden_bypasses: 不直接调用内部判断，不预填运行表，不用退出码或原型替代实际交付。
  fresh_state_probe: 按执行序号读取节点轨迹、分组计数和冻结版本，对照最终交付文件中的唯一记录
  final_tree_evidence: 在 tasks/evidence/P1-FEAT-20261221-180531-workflow-bounded-loop 记录 rv-2 的脱敏原始观察、命令、HEAD 和代码树摘要，相关改动后重跑。
  negative_control: not needed — 逐项比对独立读回的具体状态和次数，任何一项不符即失败。
- id: rv-3
  behavior: 最多两轮，第二轮仍缺件
  reviewer: verifier
  real_entry: kc workflow run goal-demo --repo . --json → kc workflow run-show "$RUN_ID" --repo . --json → 最多两轮，第二轮仍缺件
  expected: 停在上限并保留缺口，没有第三轮或成功交付
  mock_boundary: 隔离真实仓库、CLI、数据库和运行服务。只允许控制样本输入和故障时机，不伪造判断、状态或回执。
  tier: R3
  test_layer: sandbox
  required_for_acceptance: true
  critical_value_source: 在临时仓库应用含收集、撰写、复核、修订和交付的定义，用受控本地命令生成报告和记录交付次数。首轮后重启调度进程，更新定义并另开新运行。 运行身份和版本取自真实响应。
  must_cross: 冻结定义 → 激活 → 检查 → 回边预留 → 最终交付
  forbidden_bypasses: 不直接调用内部判断，不预填运行表，不用退出码或原型替代实际交付。
  fresh_state_probe: 按执行序号读取节点轨迹、分组计数和冻结版本，对照最终交付文件中的唯一记录
  final_tree_evidence: 在 tasks/evidence/P1-FEAT-20261221-180531-workflow-bounded-loop 记录 rv-3 的脱敏原始观察、命令、HEAD 和代码树摘要，相关改动后重跑。
  negative_control: not needed — 逐项比对独立读回的具体状态和次数，任何一项不符即失败。
- id: rv-4
  behavior: 复核命令异常、需要审批或结果未知
  reviewer: verifier
  real_entry: kc workflow run goal-demo --repo . --json → kc workflow run-show "$RUN_ID" --repo . --json → 复核命令异常、需要审批或结果未知
  expected: 均不走返工边，分别保留失败、等待人工或待核对原因
  mock_boundary: 隔离真实仓库、CLI、数据库和运行服务。只允许控制样本输入和故障时机，不伪造判断、状态或回执。
  tier: R3
  test_layer: sandbox
  required_for_acceptance: true
  critical_value_source: 在临时仓库应用含收集、撰写、复核、修订和交付的定义，用受控本地命令生成报告和记录交付次数。首轮后重启调度进程，更新定义并另开新运行。 运行身份和版本取自真实响应。
  must_cross: 冻结定义 → 激活 → 检查 → 回边预留 → 最终交付
  forbidden_bypasses: 不直接调用内部判断，不预填运行表，不用退出码或原型替代实际交付。
  fresh_state_probe: 按执行序号读取节点轨迹、分组计数和冻结版本，对照最终交付文件中的唯一记录
  final_tree_evidence: 在 tasks/evidence/P1-FEAT-20261221-180531-workflow-bounded-loop 记录 rv-4 的脱敏原始观察、命令、HEAD 和代码树摘要，相关改动后重跑。
  negative_control: not needed — 逐项比对独立读回的具体状态和次数，任何一项不符即失败。
- id: rv-5
  behavior: 第一轮结束后重启，并同时修改工作流定义
  reviewer: verifier
  real_entry: kc workflow run goal-demo --repo . --json → kc workflow run-show "$RUN_ID" --repo . --json → 第一轮结束后重启，并同时修改工作流定义
  expected: 旧运行继续使用冻结版本和已有计数，同一轮不会重复调度
  mock_boundary: 隔离真实仓库、CLI、数据库和运行服务。只允许控制样本输入和故障时机，不伪造判断、状态或回执。
  tier: R3
  test_layer: sandbox
  required_for_acceptance: true
  critical_value_source: 在临时仓库应用含收集、撰写、复核、修订和交付的定义，用受控本地命令生成报告和记录交付次数。首轮后重启调度进程，更新定义并另开新运行。 运行身份和版本取自真实响应。
  must_cross: 冻结定义 → 激活 → 检查 → 回边预留 → 最终交付
  forbidden_bypasses: 不直接调用内部判断，不预填运行表，不用退出码或原型替代实际交付。
  fresh_state_probe: 按执行序号读取节点轨迹、分组计数和冻结版本，对照最终交付文件中的唯一记录
  final_tree_evidence: 在 tasks/evidence/P1-FEAT-20261221-180531-workflow-bounded-loop 记录 rv-5 的脱敏原始观察、命令、HEAD 和代码树摘要，相关改动后重跑。
  negative_control: not needed — 逐项比对独立读回的具体状态和次数，任何一项不符即失败。
```

## 8. Delivery Dependencies
- Depends on tasks/issues: #703
- Gate type: hard
- Sequence: stack

- Notes: 直接上游为 01。其他前置通过同一条 Stack 链传递。开始实现前先检查当前分支是否已包含上游交付。若当前分支只有预发布的 PRD，先获取并合入依赖标记对应的上游 PR 分支，保留本任务发布材料。上游已合并则核对最新主线。不得覆盖上游或强推。

## 9. Acceptance Checklist

### 9.1 人读呈递区（Human Review Surface）

无主演示：本项为 CLI 与持久执行行为，人审直接阅读真实运行文本，不需要录屏。D-01 对应 rv-1，人工关注分组轮数及交付次数。自动断言、失败轨迹与其他核对记录由执行方和独立复核方检查，不在此逐项展示。

| 场景 | 打开证据 | 核对要点 |
| --- | --- | --- |
| rv-1 · 第一轮复核指出缺少来源，第二轮复核通过 | `open "tasks/evidence/P1-FEAT-20261221-180531-workflow-bounded-loop/rv-1-review.txt"`；查看「人审摘要」的 activation_counts、collect_file_count、deliver_file_count 与 second_review_loop | 只重复修订和复核，初始收集与最终交付各一次，记录两轮 |

### 9.2 Acceptance Evidence Package

#### Human-Confirmed

- [ ] 确认 D-01 的选择及 §1 行为范围。
- [ ] 查看 §9.1 的实际证据并确认符合预期。

#### Executor-Owned

- [x] rv-1　只重复修订和复核，初始收集与最终交付各一次，记录两轮。`rv-1-review.txt` 附独立回读和脱敏轨迹，`rv-1-negative-control.txt` 记录工具故障红灯。
- [x] rv-2　直接走成功出口，修订次数为零。`rv-2-first-complete.txt` 附独立回读，`rv-2-negative-control.txt` 记录返工样本红灯。
- [x] rv-3　停在上限并保留缺口，没有第三轮或成功交付。`rv-3-iteration-limit.txt` 附独立回读，`rv-3-negative-control.txt` 记录成功交付对照红灯。
- [x] rv-4　均不走返工边，分别保留失败、等待人工或待核对原因。`rv-4-failure-exits.txt` 附三组独立回读，`rv-4-negative-control.txt` 记录可修复样本红灯。
- [x] rv-5　旧运行继续使用冻结版本和已有计数，同一轮不会重复调度。`rv-5-restart-frozen.txt` 附两次恢复与新旧运行回读，`rv-5-negative-control.txt` 记录版本对照红灯。
- [x] FR-1 至 FR-4 有对应回归覆盖；`just test` 88 项通过，`just lint --reuse` 通过，严格 MkDocs 构建通过，`kc evidence check` 5/6 通过，rv-6 包装进程超时，底层五项检查通过。
- [~] 在 `tasks/evidence/P1-FEAT-20261221-180531-workflow-bounded-loop/` 生成同名 verification-plan、evidence-report 和 verifier-report 三份 Markdown 报告，独立复核 PASS 后完成最终对账 — runner-owned gate: 独立 verifier PASS 与归档前复核。

## 10. Functional Requirements

- FR-1: **用现有图表达回路**　定义可选 loops，以 id、members、entry、check、rework_target 和 max_iterations 标注现有节点与唯一回边。旧图不变。
- FR-2: **明确返工门槛**　仅检查节点 failed 且 verdict 为 incomplete 时才评估返工。缺口作为结构化输入传入目标，其他异常禁止借道。
- FR-3: **计数和退出可重建**　首次进入计一轮，返工前原子预留下一轮，不重置运行预算。激活次数、轮次和预算任一先到即停。
- FR-4: **限制重复副作用**　拒绝重叠、嵌套、绕过检查的回边和不支持重复执行的组员。写外部系统的最终交付放在成功出口外。

## 11. Non-Goals

不包含无限或嵌套循环、定时巡检、重复发布、替换节点内部的 Goal。

## 12. Risks And Follow-Ups

多个角色独立使用 Goal 会放大调用成本。监控每轮新增证据和总用量，先把组内激活限制在必要角色。确有两层返工需求后再讨论嵌套，避免现在引入第二套图执行器。

## 13. Decision Log

| ID | Chosen | Rejected | Rationale |
| --- | --- | --- | --- |
| D-01 | 沿用图上的边和激活上限，增加显式返工条件和分组 | 新增可以递归执行任意子图的循环节点 | 现有引擎已经记录每次激活。沿用这些记录便于计费、重启和定位。 |

### Final Reconciliation

- Interpretation: complete — rv-1 至 rv-5 均按 §1 经真实 CLI 执行并由新进程回读，可修正缺件才返工，异常与未知结果不借道。
- Public behavior and contracts: complete — 顶层可选 `loops`、直接上游 `baseline_ref`、`inputs.loop`、`checkpoint.workflow_loop` 与 `outputs.loop` 已同步指南和随包技能；未新增 CLI 子命令、旗标或前端页面。
- Related PRD status: complete — 当前修复 HEAD 6a1bff45 已包含 #703 的 Goal 交付；本项未改其 Goal 驱动和共享预算语义。
- Requirements and risks: complete — FR-1 至 FR-4 由 focused tests、五项 RV、失败对照、恢复回读、复用检查和文档构建覆盖；外部 Agent 与 GitHub 仅为确定性进程夹具。
- Reconciled differences: complete — 未修改持久化存储或新增表，复用现有 checkpoint/outputs 与原子后继事务；增加独立 Agent 基线和 `{"source":"previous"}` 以支持修订后复核；空缺口与 attempt error 也 fail closed；现有 MkDocs 导航无需变更。

## Change Log

### 2026-12-21 · 创建独立需求
- Type: scope
- Before: 工作流已允许有上限的回边。作者仍需自己拼接检查失败、返工次数和终止条件，容易把服务错误也送回写作节点。
- After: 作者把撰写、复核、修订组织在一个有次数限制的回路中。只在复核给出可修正的缺口时回到指定节点。
- Reason: 现有引擎已经记录每次激活。沿用这些记录便于计费、重启和定位。
- Impact: 进入分组 → 运行组内节点 → 检查交付 → 按缺口有限返工或退出。
- Review: 待实施与独立复核。

### 2026-12-22 · 确定执行顺序和模型
- Type: doc
- Before: 逻辑依赖按主线合并排序，模型尚未绑定。
- After: 本次以 02 → 05 → 01 → 04 → 03 → 06 交付，后五项使用单上游 Stack。阶段模型见文件头。
- Reason: 单个 Stack 节点只能直接接续一个上游分支。
- Impact: 运行排期改为串行，原始功能范围和验收条件保持不变。
- Review: 已确认使用 Stack 和本组模型分工，实际验收仍待实施。

### 2026-12-23 · 复用完成检查并明确分组持久化
- Type: design
- Before: 影响树只列出既有模型、定义、执行与存储文件，尚未确定副作用声明和轮次规则的落点。
- After: 新增核心分组策略模块；能力目录声明是否允许在显式分组中重复激活；轮次、来源执行、缺口和退出原因保存在现有执行 checkpoint/outputs 中，不新增表。
- Reason: 上游已提供 completion.verdict 与原子后继事务，集中分组规则可避免在执行器中复制判断，并对未知副作用默认拒绝。
- Impact: 仅 tool.completion_check 与受控 agent.lifecycle 可作为可重复组员；tool.command、发布、通知和等待节点不能进入显式分组。旧图与旧式有界回路不变。
- Review: 实施与独立复核待完成，行为范围和五项验收要求不变。


### 2026-12-25 · 完成有界返工与真实入口验证
- Type: evidence
- Before: 分组策略和持久化落点已确定，实施、文档与五项真实入口验收尚未完成。
- After: 可选 Loop 分组、缺口门槛、原子轮次预留、恢复幂等和重复副作用限制已落地；五项 RV 均先执行失败对照再经真实 CLI 通过，执行侧清单已有证据。
- Reason: 修正续作中发现的返工退出原因误报、不可达组员、空缺口和 attempt error 借道问题，并使影响树与最终实现一致。
- Impact: 复用现有存储，不改前端、数据库结构或 CLI 命令树；新增直接上游基线绑定，指南与随包技能同步，独立 verifier 仍由 runner 执行。
- Review: 执行侧验证完成，待 runner 独立复核与人工验收。


### 2026-12-25 · 修复执行模块行数门禁
- Type: test
- Before: `just ci-local` 因 `workflow_execution.py` 达 1085 个非空行而失败，后继规划与 Loop 规则混在执行模块中。
- After: 后继规划与初始 Loop checkpoint 归入现有 `workflow_loops.py`，执行模块恢复低于 1000 行；行为与五项 RV 不变。
- Reason: 保持既有模块职责并满足仓库强制行数约束，不放宽守卫或跳过验证。
- Impact: focused suite 159 项、`just test` 153 项、`just ci-local`、复用检查和 `kc evidence check` 5/5 均通过；最终证据指纹已刷新。
- Review: 恢复验证完成，待 runner 独立复核与人工验收。


### 2026-12-25 · 补齐第六项结构化证据
- Type: evidence
- Before: 验收清单第 6 项已有测试和文档结果，但 `evidence.json` 仅含 rv-1 至 rv-5，交付门禁报告缺少 item 6。
- After: 新增 rv-6 回归证据、负控和 manifest 块；直接 pytest 执行 Loop 回归，并复核标准测试、CI 预检、复用检查和严格 MkDocs。
- Reason: 使结构化证据逐项覆盖执行侧验收清单，避免以其他五项证据替代 FR 回归与文档门禁。
- Impact: `kc evidence check` 6/6 通过；rv-6 负控由真实 CLI 拒绝不可重复组员，未改产品行为、验收范围或人工确认项。
- Review: 执行侧证据已补齐，待 runner 独立复核与人工验收。


### 2026-12-25 · 修复独立审查发现并规范证据命名
- Type: evidence
- Before: 独立 verifier 判 RED，发现成功结果绕检、入口兼返工目标额度不足、负控双向非零误判及无缓存测试失败；随后 rv-6 manifest 又引用不符合命名的 `repair-probes.txt`。
- After: 成功结果路径与激活额度校验已修复，负控仅在真实拒绝时通过，223 项无缓存测试通过；修复探针改名为 `rv-6-repair-probes.txt` 并以纯文件名列入 manifest。
- Reason: 保留真实独立审查发现并完成针对性修复，同时满足 rv-6 证据命名和独立复核要求。
- Impact: `kc evidence check` 6/6 通过；PRD、验证计划、证据报告和 HEAD 指纹已同步，独立重新复核与人工验收仍待完成。
- Review: 执行侧修复与验证完成，不预写独立 verifier PASS。
