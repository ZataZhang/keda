# PRD: 工作流 Loop 分组与有界返工

- GitHub Issue: https://github.com/ZataZhang/keda/issues/704

- lifecycle_presets:
  - implementation: kimi-k3-1-pro
  - fix: kimi-k3-1-pro
  - closeout: kimi-k3-1-pro
  - verifier: codex-luna-max
  - review: codex-terra-max
  - supervisor: codex-terra-medium

> ⛔ **交付前置**：Stack 接续 01 通用 Goal 模式与 Agent 能力选择，上游 PR 就绪后开工。
> 以 §8 Delivery Dependencies 为准。
>
> ⬜ **验收状态**：未开工。
> 以 §9 Acceptance Checklist 为准。

[六项计划](../workflow-agent-plan.md) · 04 / 06 · P1。先看 A 部分的行为和取舍，再按 B 部分实施。

## Feature Overview (功能一览)

工作流已允许有上限的回边。作者仍需自己拼接检查失败、返工次数和终止条件，容易把服务错误也送回写作节点。

作者把撰写、复核、修订组织在一个有次数限制的回路中。只在复核给出可修正的缺口时回到指定节点。

- **用现有图表达回路**（FR-1）
- **明确返工门槛**（FR-2）
- **计数和退出可重建**（FR-3）
- **限制重复副作用**（FR-4）

行为样例见 §1，逐项要求见 §10。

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
│   【总结】添加可选分组元数据
├── src/backend/core/use_cases/workflow_definitions.py
│   [修改]
│   【总结】检查可达性、激活上限与副作用
├── src/backend/core/use_cases/workflow_execution.py
│   [修改]
│   【总结】根据缺件和运行额度选择后继
├── src/backend/infrastructure/persistence/console_store_workflows.py
│   [修改]
│   【总结】持久化分组计数及后继
├── tests/test_workflow_bounded_loop.py
│   [新增]
│   【总结】覆盖边界轮次、旧图和竞争调度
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

### 9.1 Human Review Surface

以下为计划交付物，实施验证后生成。D-01 对应 rv-1，人工关注分组轮数及交付次数。自动断言、失败轨迹与其他核对记录由执行方和独立复核方检查。

| 场景 | 打开证据 | 核对要点 |
| --- | --- | --- |
| rv-1 · 第一轮复核指出缺少来源，第二轮复核通过 | `cat tasks/evidence/P1-FEAT-20261221-180531-workflow-bounded-loop/rv-1-review.txt` | 只重复修订和复核，初始收集与最终交付各一次，记录两轮 |

### Human-Confirmed

- [ ] 确认 D-01 的选择及 §1 行为范围。
- [ ] 查看 §9.1 的实际证据并确认符合预期。

### Executor-Owned

- [ ] rv-1　只重复修订和复核，初始收集与最终交付各一次，记录两轮。证据报告附独立回读和脱敏轨迹。
- [ ] rv-2　直接走成功出口，修订次数为零。证据报告附独立回读和脱敏轨迹。
- [ ] rv-3　停在上限并保留缺口，没有第三轮或成功交付。证据报告附独立回读和脱敏轨迹。
- [ ] rv-4　均不走返工边，分别保留失败、等待人工或待核对原因。证据报告附独立回读和脱敏轨迹。
- [ ] rv-5　旧运行继续使用冻结版本和已有计数，同一轮不会重复调度。证据报告附独立回读和脱敏轨迹。
- [ ] FR-1 至 FR-4 有对应回归覆盖，记录复用检查、核心测试与文档构建结果。
- [ ] 在 `tasks/evidence/P1-FEAT-20261221-180531-workflow-bounded-loop/` 生成同名 verification-plan、evidence-report 和 verifier-report 三份 Markdown 报告，独立复核 PASS 后完成最终对账。

## 10. Functional Requirements

- FR-1 **用现有图表达回路**　定义可选 loops，以 id、members、entry、check、rework_target 和 max_iterations 标注现有节点与唯一回边。旧图不变。
- FR-2 **明确返工门槛**　仅检查节点 failed 且 verdict 为 incomplete 时才评估返工。缺口作为结构化输入传入目标，其他异常禁止借道。
- FR-3 **计数和退出可重建**　首次进入计一轮，返工前原子预留下一轮，不重置运行预算。激活次数、轮次和预算任一先到即停。
- FR-4 **限制重复副作用**　拒绝重叠、嵌套、绕过检查的回边和不支持重复执行的组员。写外部系统的最终交付放在成功出口外。

## 11. Non-Goals

不包含无限或嵌套循环、定时巡检、重复发布、替换节点内部的 Goal。

## 12. Risks And Follow-Ups

多个角色独立使用 Goal 会放大调用成本。监控每轮新增证据和总用量，先把组内激活限制在必要角色。确有两层返工需求后再讨论嵌套，避免现在引入第二套图执行器。

## 13. Decision Log

| ID | Chosen | Rejected | Rationale |
| --- | --- | --- | --- |
| D-01 | 沿用图上的边和激活上限，增加显式返工条件和分组 | 新增可以递归执行任意子图的循环节点 | 现有引擎已经记录每次激活。沿用这些记录便于计费、重启和定位。 |

### Final Reconciliation

- Interpretation: pending — 按 §1 逐例复核。
- Public behavior and contracts: pending — 核对 §7 与最终入口。
- Related PRD status: pending — 交付前复核 §8。
- Requirements and risks: pending — 逐项关联 §9 证据。
- Reconciled differences: pending — 记录实际偏差及处理结果。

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
