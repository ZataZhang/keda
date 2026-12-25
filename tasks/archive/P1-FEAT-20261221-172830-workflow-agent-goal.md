# PRD: 通用 Goal 模式与 Agent 能力选择

- GitHub Issue: https://github.com/ZataZhang/keda/issues/703

- lifecycle_presets:
  - implementation: kimi-k3-1-pro
  - fix: kimi-k3-1-pro
  - closeout: kimi-k3-1-pro
  - verifier: codex-luna-max
  - review: codex-terra-max
  - supervisor: codex-terra-medium

> ⛔ **交付前置**：Stack 接续 #702（05 执行预算与安全恢复），上游 PR 就绪后开工；先交付本项会缺少预算与恢复边界。
> 结构化声明见 §8 Delivery Dependencies，**那里是唯一事实源**。
>
> 🧍 **验收状态**：待人工验收。
> 以 §9 Acceptance Checklist 为准。

[六项计划](../workflow-agent-plan.md) · 01 / 06 · P0。先看 A 部分的行为和取舍，再按 B 部分实施。本计划按 P0 排期。首版沿用 P1 文件名以保留[原生 Goal 证据](../evidence/P1-FEAT-20261221-172830-workflow-agent-goal/P1-FEAT-20261221-172830-workflow-agent-goal.evidence-report.md)。本次已补充 Codex 双驱动与 dsh 非 Codex 托管的真实验证。

## Feature Overview (功能一览)

**现在**：首版 Codex 能在一次节点执行中继续工作，其他工具即使声明能恢复会话，也没有验证能否接着完成同一项交付。

**改动**：工作流作者可为单个节点写明目标和交付条件；助手首轮只汇报计划时，系统在同一激活、同一会话内补缺口，其他节点不重跑。

**范围**：仅显式配置 Goal 的可写节点生效；未配置时保留单次调用，不自动换模型、换工具或另开会话。

- **保留单次默认值**（FR-1）
- **按能力选择唯一驱动**（FR-2）
- **首轮说明验收，后续只补缺口**（FR-3）
- **验证第二个真实工具**（FR-4）

行为样例见 §1，逐项要求见 §10。

# Part A · 人审层 (Review Layer)

## 1. Introduction & Goals

### Problem Statement

首版 Codex 能在一次节点执行中继续工作。其他工具即使声明能恢复会话，也没有验证它们能否接着完成同一项交付。

### Interpretation (解读回显)

我的理解是，自动选择时先核对硬性轮数预算，仅在原生能严格限轮时优先原生，否则使用已验证的同会话托管。如果出现“运行上限为一轮且首轮缺件，另以显式 native 对照”，可直接用最后一行的结果判断是否符合预期。

| 验证方式 | 输入 / 操作 | 期望观察到的结果 |
| --- | --- | --- |
| 👀 人审 + 自动验证 | 让已验证的非 Codex 助手先报计划再补周报 | 在同一次激活、同一会话内补齐文件，成功后下游只执行一次 |
| 🤖 自动验证 | Codex 原生无法保证限轮，auto 与省略策略时首轮只有进度 | 仅托管在原会话补件，最多两轮完成，成功后继一次 |
| 🤖 自动验证 | 执行器只声明支持续传，未通过实测 | 启动前说明缺哪项能力，调用次数为零 |
| 🤖 自动验证 | 未设置目标，助手只报告进度 | 保留原有单次调用，自动追加次数为零 |
| 🤖 自动验证 | 运行上限为一轮且首轮缺件，另以显式 native 对照 | 托管仅启动一轮，记录缺件且无成功后继；无法保证限轮的 native 在首次调用前拒绝 |

**我默默定了这些**

- 自动选择时先核对硬性轮数预算，仅在原生能严格限轮时优先原生，否则使用已验证的同会话托管。
- 原会话可以复用已读材料。只声明支持续传无法证明上下文、权限和计量都能保留。

**我理解为不做**

- 自动切换模型、换工具、另开会话碰运气，或把单次任务默认改成多轮。

- [ ] 我确认这段解读与行为样例准确表达了我的需求。

### What The User Gets

工作流作者为单个节点写明目标和交付条件。助手首轮只汇报计划时，系统能带着缺口继续做，其他节点不重跑。

### Measurable Objectives

直接完成的样本只调用一轮。早停样本仅有一次节点激活、一次成功后继，未验证的入口零调用。

## 2. Human Review Map (介入与风险地图)

静默切换工具会丢上下文或扩大权限。原会话可以复用已读材料。只声明支持续传无法证明上下文、权限和计量都能保留。

**请确认：** 是否采用以下推荐方案？

- [ ] 自动选择时先核对硬性轮数预算，仅在原生能严格限轮时优先原生，否则使用已验证的同会话托管（推荐）
- [ ] 只允许原生目标

**验收：** 让已验证的非 Codex 助手先报计划再补周报，确认在同一次激活、同一会话内补齐文件，成功后下游只执行一次。

**自动门禁，不需要逐项人工审阅**　自动核对会话标识与驱动计数，保留失败对照与回读结果。

**本次明确不涉及**　自动切换模型、换工具、另开会话碰运气，或把单次任务默认改成多轮。

## 3. Usage And Impact After Implementation

选择实际执行器 → 核对能力 → 发出首轮目标 → 按缺口续做 → 验证交付。

给周报写作节点设定“本周合并记录全部归类，未部署项单列”。第一次请求就把检查要求发给助手。如果助手直接写好，第一轮结束。如果只说“我先去整理”，系统在原会话指出还缺周报文件。上游的合并记录查询只运行一次。 已启动的运行使用原定义。

## 4. Requirement Shape

使用者为自定义工作流作者与运行维护者。触发点为“选择实际执行器”。范围限当前仓库、工作流和选中的运行，沿用既有权限与执行环境。

# Part B · 执行器层 (Build Layer)

## 5. Repository Context And Architecture Fit

`WorkflowGoal` 限定 objective 1–8000 字符、expected_outputs 与 checks 各最多 32 项且合计至少一项、max_turns 默认 4 上限 20、token_budget 默认 90000 上限 1000000。Codex 0.179.0 标准 run 的托管路径、dsh 0.2.2-rc.5 标准 run 的托管路径已通过本次实测；`agent_spec.py` 的 supports_resume 和命令模板本身只给出未验证候选。沿用独立工作流的上下文与工作树。

参考[相关既有设计](../archive/P1-FEAT-20261209-101200-standalone-workflows-and-command-nodes.md)与[共同契约](../workflow-agent-plan.md)。API 只调用 Core，Core 负责状态判断，Engine 适配工具，Infrastructure 承担协议与持久化。No frontend impact。本项仅交付执行或接口行为。Console 展示由 06 负责，frontend-admin 不变。

## 6. Recommendation

### Recommended Approach

自动选择时先核对硬性轮数预算，仅在原生能严格限轮时优先原生，否则使用已验证的同会话托管。放弃“只允许原生目标”。原会话可以复用已读材料。只声明支持续传无法证明上下文、权限和计量都能保留。

### Proposed Solution Summary (实现机制)

实际配置 → 驱动选择 → 真实工具 → 同会话检查 → 持久后继。沿用冻结定义和执行记录，复用已有工作树、权限、运行详情及存储边界。按 §7 分层接入。

## 7. Implementation Guide

以下是实施前的建议。实现过程中若发现现有契约不同，先更新影响树、决策与验证样例。

### 7.1 Core Logic

交付拆分时，首版未合入的原生适配器、模型、测试与指南仍由本项负责。02、05 不引用本工作树独有的文件。首版早停试验保留为对照，不能代替本次的非 Codex 验收。

先用首轮就交付文件的真实样本，确认成功后没有第二轮调用。原生工具明确给出目标完成事件，托管工具正常退出并空闲，两者均需证据通过。

1. 在 `WorkflowCapabilityAdapter.prepare` 解析最终配置后读取能力快照。每项含状态 verified / unsupported / unknown、版本范围、依据与原因。原生需要目标事件、可停、可计量且续轮前能强制执行轮数上限，托管需要同会话续传、可停、可计量。版本漂移重新核对，显式策略不可用就拒绝。Claude Code 2.1.317 因 OAuth 过期继续标未知；Codex 0.179.0 原生缺少硬性限轮，Codex 与 dsh 0.2.2-rc.5 托管可参与选择。没有实测声明的执行器标 unknown，已声明候选的配置漂移标 unsupported。
2. 复用 `agent.lifecycle`、`build_agent_invocation`、工作树与提交边界。新定义允许 `goal.checks` 与旧文件列表合并，至少一条硬条件。调用前冻结基线和预算。调用后端口返回 session、turn、终止类型和可用用量，Core 决策，适配器不另跑外层循环。
3. 原生观察空闲与完成事件，活跃时不得注入第二次续传。原生宣告完成但缺件时仅允许在原线程纠正一次，计入总轮次。托管通过 `resumed_session_id` 指定原会话，仅送缺口和剩余量。返回的身份不符、断连或活动状态不清按 05 待核对。检查通过且驱动静止才提交结果。
4. 持久化 `outputs.goal` 的请求策略、实际驱动、选择依据、轮次、检查结论、停止原因和脱敏的会话引用。复用 05 的计数和取消，节点 retry_budget 为零。内部自动续传不依赖 03 的人工入口。

```mermaid
flowchart TD
  N0["选择实际执行器"] --> N1["核对能力"]
  N1["核对能力"] --> N2["发出首轮目标"]
  N2["发出首轮目标"] --> N3["按缺口续做"]
  N3["按缺口续做"] --> N4["验证交付"]
```

### 7.2 Change Impact Tree

```text
.
├── src/backend/core/shared/models/workflow_goal.py
│   [新增]
│   【总结】扩展目标策略和硬条件
├── src/backend/core/shared/models/agent_spec.py
│   [修改]
│   【总结】区分声明与实测能力
├── src/backend/core/use_cases/agent_invocation.py
│   [修改]
│   【总结】复用已验证的会话引用
├── src/backend/engines/agent_runner/workflow_capability_executors.py
│   [修改]
│   【总结】冻结实际配置和驱动
├── src/backend/engines/agent_runner/workflow_goal.py
│   [新增]
│   【总结】协调原生观察和托管续传
├── src/backend/engines/agent_runner/workflow_agent_prompt.py
│   [修改]
│   【总结】首轮提供交付条件
├── src/backend/infrastructure/codex_goal.py
│   [新增]
│   【总结】观察原生事件并限制纠正
├── tests/test_workflow_goal.py
│   [新增]
│   【总结】覆盖双驱动互斥、身份和旧定义
├── src/backend/core/use_cases/workflow_definitions.py
│   [修改]
│   【总结】校验已选策略和旧配置
├── src/backend/core/use_cases/workflow_execution.py
│   [修改]
│   【总结】把目标执行接入检查与预算控制
├── src/backend/engines/agent_runner/workflow_capabilities.py
│   [修改]
│   【总结】暴露已验证的策略项
├── docs/guides/workflow-agent-goal.md
│   [新增]
│   【总结】提供可复现的原生与托管示例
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
| FR-1、FR-2 配置与入口 | R3 | 静默切换工具会丢上下文或扩大权限 | 走真实入口，rv-1 做正反对照，rv-2 核对边界 |
| FR-3、FR-4 执行与恢复 | R3 | 错误推进会影响持久状态 | 独立读回会话标识与驱动计数，rv-3 至 rv-5 校验失败分支 |
| 指南与兼容示例 | R1 | 示例如有偏差会误导作者 | 校验示例，构建站点并复查旧定义 |

### 7.5 Executor Drift Guard

```bash
rg -n 'WorkflowGoal|build_agent_invocation|supports_resume' src/backend frontend-public
just lint --reuse
just test
uv run mkdocs build --site-dir "$(mktemp -d)"
```

检查旧定义和预置流程回归，禁止通过修改守卫放行。任何 CLI 表面变更同步随包操作技能。按验证计划先运行失败对照，再验证真实入口。仅在隔离的临时仓库及授权测试环境执行，缺失真实工具或权限时记录阻塞，不伪造通过。

### 7.6 Realistic Validation Plan

分别使用授权的真实 Codex 和非 Codex CLI，在无远端的临时仓库中提供随机周报材料。首轮要求只读并记住随机值，续传时仅发缺口，二轮结果须包含原值。另设未知能力档。

实施后在隔离测试仓库下，用 `kc workflow apply --create --file goal-demo.json --repo .` 导入与样例匹配的完整定义，执行 `kc workflow validate goal-demo --repo .`。下列运行标识取自实际响应。每例重置样本，保留不同进程读到的终态。拟新增入口随实现补齐准确命令，脚本仅放在对应证据目录的 `scripts/` 内。

```yaml
- id: rv-1
  behavior: 让已验证的非 Codex 助手先报计划再补周报
  reviewer: human
  real_entry: kc workflow run goal-demo --repo . --json → kc workflow run-show "$RUN_ID" --repo . --json → 让已验证的非 Codex 助手先报计划再补周报
  expected: 在同一次激活、同一会话内补齐文件，成功后下游只执行一次
  mock_boundary: 隔离真实仓库、CLI、数据库和运行服务。只允许控制样本输入和故障时机，不伪造判断、状态或回执。
  tier: R3
  test_layer: sandbox
  required_for_acceptance: true
  critical_value_source: 分别使用授权的真实 Codex 和非 Codex CLI，在无远端的临时仓库中提供随机周报材料。首轮要求只读并记住随机值，续传时仅发缺口，二轮结果须包含原值。另设未知能力档。 运行身份和版本取自真实响应。
  must_cross: 实际配置 → 驱动选择 → 真实工具 → 同会话检查 → 持久后继
  forbidden_bypasses: 不直接调用内部判断，不预填运行表，不用退出码或原型替代实际交付。
  fresh_state_probe: 核对会话摘要、随机内容、调用轨迹、激活数和下游计数
  final_tree_evidence: 在 tasks/evidence/P1-FEAT-20261221-172830-workflow-agent-goal 记录 rv-1 的脱敏原始观察、命令、HEAD 和代码树摘要，相关改动后重跑。
  negative_control: 对同一输入关闭 Goal，首轮只报计划，应缺少交付文件
  expected_fail: 对照组无法满足正向验收，报告需定位差异。对同一输入关闭 Goal，首轮只报计划，应缺少交付文件
  presentation: tasks/evidence/P1-FEAT-20261221-172830-workflow-agent-goal/rv-1-review.txt
- id: rv-2
  behavior: Codex 原生无法保证限轮，auto 与省略策略时首轮只有进度
  reviewer: verifier
  real_entry: kc workflow run goal-demo --repo . --json → kc workflow run-show "$RUN_ID" --repo . --json → Codex 原生无法保证限轮，auto 与省略策略时首轮只有进度
  expected: 仅托管在原会话补件，最多两轮完成，成功后继一次
  mock_boundary: 隔离真实仓库、CLI、数据库和运行服务。只允许控制样本输入和故障时机，不伪造判断、状态或回执。
  tier: R3
  test_layer: sandbox
  required_for_acceptance: true
  critical_value_source: 分别使用授权的真实 Codex 和非 Codex CLI，在无远端的临时仓库中提供随机周报材料。首轮要求只读并记住随机值，续传时仅发缺口，二轮结果须包含原值。另设未知能力档。 运行身份和版本取自真实响应。
  must_cross: 实际配置 → 驱动选择 → 真实工具 → 同会话检查 → 持久后继
  forbidden_bypasses: 不直接调用内部判断，不预填运行表，不用退出码或原型替代实际交付。
  fresh_state_probe: 核对会话摘要、随机内容、调用轨迹、激活数和下游计数
  final_tree_evidence: 在 tasks/evidence/P1-FEAT-20261221-172830-workflow-agent-goal 记录 rv-2 的脱敏原始观察、命令、HEAD 和代码树摘要，相关改动后重跑。
  negative_control: not needed — 逐项比对独立读回的具体状态和次数，任何一项不符即失败。
- id: rv-3
  behavior: 执行器只声明支持续传，未通过实测
  reviewer: verifier
  real_entry: kc workflow run goal-demo --repo . --json → kc workflow run-show "$RUN_ID" --repo . --json → 执行器只声明支持续传，未通过实测
  expected: 启动前说明缺哪项能力，调用次数为零
  mock_boundary: 隔离真实仓库、CLI、数据库和运行服务。只允许控制样本输入和故障时机，不伪造判断、状态或回执。
  tier: R3
  test_layer: sandbox
  required_for_acceptance: true
  critical_value_source: 分别使用授权的真实 Codex 和非 Codex CLI，在无远端的临时仓库中提供随机周报材料。首轮要求只读并记住随机值，续传时仅发缺口，二轮结果须包含原值。另设未知能力档。 运行身份和版本取自真实响应。
  must_cross: 实际配置 → 驱动选择 → 真实工具 → 同会话检查 → 持久后继
  forbidden_bypasses: 不直接调用内部判断，不预填运行表，不用退出码或原型替代实际交付。
  fresh_state_probe: 核对会话摘要、随机内容、调用轨迹、激活数和下游计数
  final_tree_evidence: 在 tasks/evidence/P1-FEAT-20261221-172830-workflow-agent-goal 记录 rv-3 的脱敏原始观察、命令、HEAD 和代码树摘要，相关改动后重跑。
  negative_control: not needed — 逐项比对独立读回的具体状态和次数，任何一项不符即失败。
- id: rv-4
  behavior: 未设置目标，助手只报告进度
  reviewer: verifier
  real_entry: kc workflow run goal-demo --repo . --json → kc workflow run-show "$RUN_ID" --repo . --json → 未设置目标，助手只报告进度
  expected: 保留原有单次调用，自动追加次数为零
  mock_boundary: 隔离真实仓库、CLI、数据库和运行服务。只允许控制样本输入和故障时机，不伪造判断、状态或回执。
  tier: R3
  test_layer: sandbox
  required_for_acceptance: true
  critical_value_source: 分别使用授权的真实 Codex 和非 Codex CLI，在无远端的临时仓库中提供随机周报材料。首轮要求只读并记住随机值，续传时仅发缺口，二轮结果须包含原值。另设未知能力档。 运行身份和版本取自真实响应。
  must_cross: 实际配置 → 驱动选择 → 真实工具 → 同会话检查 → 持久后继
  forbidden_bypasses: 不直接调用内部判断，不预填运行表，不用退出码或原型替代实际交付。
  fresh_state_probe: 核对会话摘要、随机内容、调用轨迹、激活数和下游计数
  final_tree_evidence: 在 tasks/evidence/P1-FEAT-20261221-172830-workflow-agent-goal 记录 rv-4 的脱敏原始观察、命令、HEAD 和代码树摘要，相关改动后重跑。
  negative_control: not needed — 逐项比对独立读回的具体状态和次数，任何一项不符即失败。
- id: rv-5
  behavior: 运行上限为一轮且首轮缺件，另以显式 native 对照
  reviewer: verifier
  real_entry: kc workflow run goal-demo --repo . --json → kc workflow run-show "$RUN_ID" --repo . --json → 运行上限为一轮且首轮缺件，另以显式 native 对照
  expected: 托管仅启动一轮，记录缺件且无成功后继；无法保证限轮的 native 在首次调用前拒绝
  mock_boundary: 隔离真实仓库、CLI、数据库和运行服务。只允许控制样本输入和故障时机，不伪造判断、状态或回执。
  tier: R3
  test_layer: sandbox
  required_for_acceptance: true
  critical_value_source: 分别使用授权的真实 Codex 和非 Codex CLI，在无远端的临时仓库中提供随机周报材料。首轮要求只读并记住随机值，续传时仅发缺口，二轮结果须包含原值。另设未知能力档。 运行身份和版本取自真实响应。
  must_cross: 实际配置 → 驱动选择 → 真实工具 → 同会话检查 → 持久后继
  forbidden_bypasses: 不直接调用内部判断，不预填运行表，不用退出码或原型替代实际交付。
  fresh_state_probe: 核对会话摘要、随机内容、调用轨迹、激活数和下游计数
  final_tree_evidence: 在 tasks/evidence/P1-FEAT-20261221-172830-workflow-agent-goal 记录 rv-5 的脱敏原始观察、命令、HEAD 和代码树摘要，相关改动后重跑。
  negative_control: not needed — 逐项比对独立读回的具体状态和次数，任何一项不符即失败。
```

## 8. Delivery Dependencies
- Depends on tasks/issues: #702
- Gate type: hard
- Sequence: stack

- Notes: 直接上游为 05。其他前置通过同一条 Stack 链传递。开始实现前先检查当前分支是否已包含上游交付。若当前分支只有预发布的 PRD，先获取并合入依赖标记对应的上游 PR 分支，保留本任务发布材料。上游已合并则核对最新主线。不得覆盖上游或强推。

## 9. Acceptance Checklist

### 9.1 人读呈递区（Human Review Surface）

无主演示：本项是 CLI 与持久记录行为，没有图形界面变更；人审直接读取真实运行文本。D-01 对应 rv-1，人工关注会话标识与驱动计数。自动断言、失败轨迹与其他核对记录由执行方和独立复核方检查，不列入人读表。

| 场景 | 打开证据 | 核对要点 |
| --- | --- | --- |
| rv-1 · 让已验证的非 Codex 助手先报计划再补周报 | `cat tasks/evidence/P1-FEAT-20261221-172830-workflow-agent-goal/rv-1-review.txt`；集中审查入口 `just prd review P1-FEAT-20261221-172830-workflow-agent-goal.md` | 在同一次激活、同一会话内补齐文件，成功后下游只执行一次 |

### 9.2 Acceptance Evidence Package

### Human-Confirmed

- [ ] 确认 D-01 的选择及 §1 行为范围。
- [ ] 查看 §9.1 的实际证据并确认符合预期。

### Executor-Owned

- [x] rv-1　在同一次激活、同一会话内补齐文件，成功后下游只执行一次。证据报告附独立回读和脱敏轨迹。
- [x] rv-2　仅托管在原会话补件，最多两轮完成，成功后继一次。证据报告附独立回读和脱敏轨迹。
- [x] rv-3　启动前说明缺哪项能力，调用次数为零。证据报告附独立回读和脱敏轨迹。
- [x] rv-4　保留原有单次调用，自动追加次数为零。证据报告附独立回读和脱敏轨迹。
- [x] rv-5　托管仅启动一轮，记录缺件且无成功后继；无法保证限轮的 native 在首次调用前拒绝。证据报告附独立回读和脱敏轨迹。
- [x] FR-1 至 FR-4 有对应回归覆盖，记录复用检查、核心测试与文档构建结果。
- [x] 在 `tasks/evidence/P1-FEAT-20261221-172830-workflow-agent-goal/` 生成同名 verification-plan、evidence-report 和 verifier-report 三份 Markdown 报告，独立复核 PASS 后完成最终对账。

## 10. Functional Requirements

- **FR-1**：**保留单次默认值**　缺少 `parameters.goal` 时原样运行。新启动的 Goal 缺少 `strategy` 时按 auto 选择。新配置显式写 auto、native 或 managed，禁止拼写错误或悄悄降级。
- **FR-2**：**按能力选择唯一驱动**　解析最终执行器、版本、入口、配置档和权限。仅 verified 路径可选。先记录选择理由，运行中禁止自动换驱动。
- **FR-3**：**首轮说明验收，后续只补缺口**　首轮提供目标、允许动作、验收和剩余预算。托管只在安全空闲且 incomplete 时原会话继续，完整交付才发 success。
- **FR-4**：**验证第二个真实工具**　除 Codex 回归外，至少一个非 Codex 工具通过真实续传、身份、用量、取消和失败对照，记录可用版本与限制。

## 11. Non-Goals

不包含自动切换模型、换工具、另开会话碰运气，或把单次任务默认改成多轮。

## 12. Risks And Follow-Ups

同一个工具的不同版本可能有不同的续传语义。先保留工具版本、真实入口和同会话测试结果，升级后重新核验。分别统计首轮通过、续做通过、额外用量与误放行。若首轮即可通过却仍启动第二轮，优先排查重复驱动。

## 13. Decision Log

| ID | Chosen | Rejected | Rationale |
| --- | --- | --- | --- |
| D-01 | 自动选择时先核对硬性轮数预算，仅在原生能严格限轮时优先原生，否则使用已验证的同会话托管 | 只允许原生目标 | 原会话可以复用已读材料。只声明支持续传无法证明上下文、权限和计量都能保留。 |

### Final Reconciliation

- Interpretation: 未配置 Goal 的任务保留单次调用，启用后只在同一会话补齐实际缺口。rv-1 至 rv-5 已逐项核对，人工确认保留。
- Public behavior and contracts: strategy 省略时按 auto 处理，原生无法保证限轮时选择已验证的托管路径，显式 native 不可用时零调用。选择理由、用量和完成检查可从 run-show 回读。
- Related PRD status: §8 依赖 #702 已关闭，主线中的预算、恢复和完成检查已纳入集成复验。
- Requirements and risks: FR-1 至 FR-4 见 evidence-report 的集成复验和 verifier-report。令牌用量在调用后结算，单次可能超预算，后续调用受限。
- Reconciled differences: 历史原生路径会多启动一轮，已按能力选择驱动。补验确认达到限额时持久化缺件、无成功后继。未代签人工项。

## Change Log

### 创建
- Type: scope
- Before: 单轮 Agent 只能通过图再次激活。
- After: 允许作者显式选择节点级 Goal。
- Reason: 正常退出可能没有交付。
- Impact: 仅自定义工作流显式配置生效。
- Review: 待独立复核。

### 核对实际接入
- Type: evidence
- Before: 只描述目标状态和预算。
- After: 区分文件交付、线程累计用量与目标计数，补充显式对照和真实路径。
- Reason: 同一执行的两类计数口径不同。
- Impact: 运行详情可分别核对，现有单次调用不变。
- Review: 已进行执行侧核验，独立复核尚未进行。

### 2026-12-21 · 扩展到多执行器
- Type: scope
- Before: 首版 Codex 能在一次节点执行中继续工作。其他工具即使声明能恢复会话，也没有验证它们能否接着完成同一项交付。
- After: 工作流作者为单个节点写明目标和交付条件。助手首轮只汇报计划时，系统能带着缺口继续做，其他节点不重跑。
- Reason: 原会话可以复用已读材料。只声明支持续传无法证明上下文、权限和计量都能保留。
- Impact: 选择实际执行器 → 核对能力 → 发出首轮目标 → 按缺口续做 → 验证交付。
- Review: 待实施与独立复核。

### 2026-12-22 · 确定执行顺序和模型
- Type: doc
- Before: 逻辑依赖按主线合并排序，模型尚未绑定。
- After: 本次以 02 → 05 → 01 → 04 → 03 → 06 交付，后五项使用单上游 Stack。阶段模型见文件头。
- Reason: 单个 Stack 节点只能直接接续一个上游分支。
- Impact: 运行排期改为串行，原始功能范围和验收条件保持不变。
- Review: 已确认使用 Stack 和本组模型分工，实际验收仍待实施。

### 2026-12-23 · 实测驱动与交付格式对账
- Type: evidence
- Before: Claude Code 是首个托管候选但未通过门槛，Codex 仅记录原生路径，PRD 概述与 FR 格式落后于当前 Machine Contract。
- After: Claude 保持 unknown；Codex 0.179.0 原生与托管、dsh 0.2.2-rc.5 托管通过真实入口，能力状态语义、指南、验证证据及 PRD 格式同步更新。
- Reason: 真实 OAuth 失败不能把声明当实测；第二个工具必须同时证明续传、身份、用量、取消与失败对照。
- Impact: 不改变 FR-1 至 FR-4 的行为范围；能力快照、测试、rv-1 至 rv-5 证据和人审材料以实际工具版本为准。
- Review: 实施侧已核对，独立复核待完成。

### 2026-12-23 · 启动前按轮数上限选择驱动
- Type: scope
- Before: 省略策略时默认原生，auto 只按版本和入口选择。原生可在停止请求生效前自行启动额外轮次。
- After: 无 Goal 仍为单次。省略策略按 auto，所有 Goal 均有硬性轮数上限（默认 4）。原生必须能在续轮前强制限轮，否则 auto 只选已验证托管，显式 native 在首次调用前拒绝。不能在执行中换驱动或创建新会话。
- Reason: F-01 已观察到一轮预算下的第二次 started，事后中断不能撤销该事件。
- Impact: 更新 FR-1、FR-2、rv-2、rv-5。预算以节点和运行剩余量的较小值为准，保留旧反例，仍须验证双轮交付、单轮停止、令牌耗尽与取消。
- Review: 用户同意按预算约束优先选择，独立复核待完成。
