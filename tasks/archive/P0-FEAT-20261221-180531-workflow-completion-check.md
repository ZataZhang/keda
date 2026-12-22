# PRD: 工作流完成检查节点

- GitHub Issue: https://github.com/ZataZhang/keda/issues/701

- lifecycle_presets:
  - implementation: kimi-k3-1-pro
  - fix: kimi-k3-1-pro
  - closeout: kimi-k3-1-pro
  - verifier: codex-luna-max
  - review: codex-terra-max
  - supervisor: codex-terra-medium

> ✅ **交付前置**：无，可立即开工。
> 以 §8 Delivery Dependencies 为准。
>
> 🧍 **验收状态**：待人工验收 — 执行侧已完成，仅剩 2 项 Human-Confirmed 未确认，证据包见 §9。
> 本行是 §9 Acceptance Checklist 的投影，**那里是唯一事实源**。

[六项计划](../workflow-agent-plan.md) · 02 / 06 · P0。先看 A 部分的行为和取舍，再按 B 部分实施。

## Feature Overview (功能一览)

程序可以正常退出，周报仍可能是上周的旧文件。不同任务要求的证据也不同，巡检无需为了通过检查制造提交。

本项作者可独立放置检查节点，检查结果会列出已满足和待补的条件；同一套条件放进 Goal 目标节点由后续 01 接入，本项复用同一判断函数但不提前实现该入口。

- **公开一种只检查的工具节点**（FR-1）
- **支持四类可复查条件**（FR-2）
- **让未完成和异常有不同出口**（FR-3）
- **保留可重查的来源**（FR-4）

行为样例见 §1，逐项要求见 §10。

# Part A · 人审层 (Review Layer)

## 1. Introduction & Goals

### Problem Statement

程序可以正常退出，周报仍可能是上周的旧文件。不同任务要求的证据也不同，巡检无需为了通过检查制造提交。

### Interpretation (解读回显)

我的理解是，全部必需证据通过才放行。如果出现“要求新提交和检查命令通过，只有旧提交或命令返回失败”，可直接用最后一行的结果判断是否符合预期。

| 验证方式 | 输入 / 操作 | 期望观察到的结果 |
| --- | --- | --- |
| 👀 人审 + 自动验证 | 周报只改了一行且缺少规定章节，随后补齐再检查 | 第一次指出缺少章节，第二次通过，只有后者进入成功分支 |
| 🤖 自动验证 | 文件原样保留、置空或换成指向仓库外的链接 | 旧文件和空文件不通过，越界读取被拒绝 |
| 🤖 自动验证 | 只要求工单巡检，未产生提交 | 只读核实指定仓库和工单状态，满足即通过 |
| 🤖 自动验证 | 查询被拒绝或写入回执丢失 | 权限不足交由人处理，回执未知待核对，两种情况均不自动返工 |
| 🤖 自动验证 | 要求新提交和检查命令通过，只有旧提交或命令返回失败 | 明确列出未通过的条件，没有默认成功或重复写入 |

**我默默定了这些**

- 全部必需证据通过才放行。
- 文件、提交、工单与检查命令提供可复查的依据。证据拿不到时要保留不确定性。

**我理解为不做**

- 通用脚本解释器、公开内置交付流程的私有节点、自动发布或用模型覆盖硬条件。

- [ ] 我确认这段解读与行为样例准确表达了我的需求。

### What The User Gets

本项作者可独立放置检查节点，检查结果会列出已满足和待补的条件；同一套条件放进 Goal 目标节点由后续 01 接入，本项复用同一判断函数但不提前实现该入口。

### Measurable Objectives

旧文件、空文件、越界路径和未通过的命令均不能误放行。只要求读取工单的样本在零提交下通过。

## 2. Human Review Map (介入与风险地图)

用陈旧证据放行会误交付。文件、提交、工单与检查命令提供可复查的依据。证据拿不到时要保留不确定性。

**请确认：** 是否采用以下推荐方案？

- [ ] 全部必需证据通过才放行（推荐）
- [ ] 允许助手自述完成就放行

**验收：** 周报只改了一行且缺少规定章节，随后补齐再检查，确认第一次指出缺少章节，第二次通过，只有后者进入成功分支。

**自动门禁，不需要逐项人工审阅**　自动核对基线、缺口和分支计数，保留失败对照与回读结果。

**本次明确不涉及**　通用脚本解释器、公开内置交付流程的私有节点、自动发布或用模型覆盖硬条件。

## 3. Usage And Impact After Implementation

声明必需证据 → 记录起点 → 读取现状 → 输出每一项判断 → 交给节点或图决定下一步。

周报流程可以在写作和发布之间插入一次独立检查，核对本周内容与来源。纯巡检则只要求读取指定工单并记录当前阻塞原因。巡检发现仍需人工决策，如果它的目标是如实汇报，报告完整即可交付。 已启动的运行使用原定义。

## 4. Requirement Shape

使用者为自定义工作流作者与运行维护者。触发点为“声明必需证据”。范围限当前仓库、工作流和选中的运行，沿用既有权限与执行环境。

# Part B · 执行器层 (Build Layer)

## 5. Repository Context And Architecture Fit

复用 `workflow_local_capabilities.py` 的本地工具边界及工作树解析，参考独立工作流命令节点。旧 Goal 只检查非空变更。`WorkflowExecutionService` 可能把未处理的自定义结果当作成功，需用既有失败结果承载缺件。

参考[相关既有设计](../archive/P1-BUG-20261214-141236-tool-node-transient-recovery.md)与[共同契约](../workflow-agent-plan.md)。API 只调用 Core，Core 负责状态判断，Engine 适配工具，Infrastructure 承担协议与持久化。No frontend impact。本项仅交付执行或接口行为。Console 展示由 06 负责，frontend-admin 不变。

## 6. Recommendation

### Recommended Approach

全部必需证据通过才放行。放弃“允许助手自述完成就放行”。文件、提交、工单与检查命令提供可复查的依据。证据拿不到时要保留不确定性。

### Proposed Solution Summary (实现机制)

基线 → 真实证据源 → 完成检查 → 工作流出口。沿用冻结定义和执行记录，复用已有工作树、权限、运行详情及存储边界。按 §7 分层接入。

## 7. Implementation Guide

以下是实施前的建议。实现过程中若发现现有契约不同，先更新影响树、决策与验证样例。

### 7.1 Core Logic

1. 在能力目录声明 `parameters.checks` 和输出结构。只接受静态类型、允许参数与最多 32 条具名条件。文件路径相对工作树并先归一化，拒绝路径逃逸、符号链接和非普通文件。`tool.command` 先于生产者为其 `expected_outputs` 记录 digest 与 HEAD，独立节点用显式 `baseline_ref` 上游执行引用，禁止拿检查时现场充当起点。只有 changed/changed_nonempty 需要文件摘要基线，exists/nonempty 不需要；旧 expected_outputs 等价于 changed_nonempty。
2. Git 确认原基线到当前 HEAD 的可达新提交。Issue 使用绑定仓库、编号和只读客户端，并核对这些事实来自声明的 owner/repo。命令只引用 `.kedacode/completion-checks.json` 中批准的检查 ID 与固定 argv，复用超时、输出限额和安全环境，禁止将 Agent 文本插入 shell。本项只接受显式 `read_only = true` 的命令，并始终在不含 Git 元数据、依赖产物、`.env*` 和符号链接的临时副本执行，副本写入随检查结束销毁，不得修改上游。命令无法启动时保留逐项 unknown。语义评审只补充提示，不能覆盖失败。
3. 输出 `outputs.completion={verdict,checks,gaps,baseline_ref}`，逐项记录 id、状态、来源、脱敏摘要。优先级 unknown > blocked > incomplete > complete。缺件映射 failed，受阻映射 needs_human，未知经现有待对账出口阻断图并保存同一份 completion 输出，完整才 success。系统故障 failed 无可返工判定。独立节点缺件只有匹配 04 条件的边可发起返工。
4. 独立检查默认不改上游。下游同一输入重读证据不产生副作用。需求中只声明 Issue 时没有 Git 前置条件。测试旧图、无出边、非法条件与证据冲突。

```mermaid
flowchart TD
  N0["声明必需证据"] --> N1["记录起点"]
  N1["记录起点"] --> N2["读取现状"]
  N2["读取现状"] --> N3["输出每一项判断"]
  N3["输出每一项判断"] --> N4["交给节点或图决定下一步"]
```

### 7.2 Change Impact Tree

```text
.
├── src/backend/core/use_cases/workflow_definitions.py
│   [修改]
│   【总结】校验条件和上游绑定
├── src/backend/core/use_cases/workflow_execution.py
│   [修改]
│   【总结】在未知出口保存逐项输出并分流
├── src/backend/core/shared/interfaces/workflow.py
│   [修改]
│   【总结】为既有待对账端口增加可选输出快照
├── src/backend/infrastructure/persistence/console_store_workflows.py
│   [修改]
│   【总结】原子保存未知节点的输出快照，不新增表
├── src/backend/engines/agent_runner/workflow_capabilities.py
│   [修改]
│   【总结】注册公开检查和结果
├── src/backend/engines/agent_runner/workflow_capability_executors.py
│   [修改]
│   【总结】接入完成检查适配器
├── src/backend/engines/agent_runner/workflow_local_capabilities.py
│   [修改]
│   【总结】捕获生产者基线并执行受限的证据读取
├── src/backend/engines/agent_runner/workflow_completion_capabilities.py
│   [新增]
│   【总结】实现四类证据适配，避免本地命令文件持续膨胀
├── src/backend/infrastructure/github_issue_ops.py
│   [修改]
│   【总结】保留权限拒绝的异常类型供完成检查分流
├── src/backend/api/cli_parsed_commands/workflow.py
│   [修改]
│   【总结】仅为声明 Issue 条件的独立运行装配只读客户端
├── src/backend/core/use_cases/workflow_completion.py
│   [新增]
│   【总结】共享条件校验、逐项判断与优先级
├── tests/test_workflow_completion.py
│   [新增]
│   【总结】验证四类条件和无出边失败
├── docs/guides/configurable-workflows.md
│   [修改]
│   【总结】补充配置、失败出口及兼容示例
├── mkdocs.yml
│   [核对]
│   【总结】既有导航已包含工作流指南，无需修改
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
| FR-1、FR-2 配置与入口 | R3 | 用陈旧证据放行会误交付 | 走真实入口，rv-1 做正反对照，rv-2 核对边界 |
| FR-3、FR-4 执行与恢复 | R3 | 错误推进会影响持久状态 | 独立读回基线、缺口和分支计数，rv-3 至 rv-5 校验失败分支 |
| 指南与兼容示例 | R1 | 示例如有偏差会误导作者 | 校验示例，构建站点并复查旧定义 |

### 7.5 Executor Drift Guard

```bash
rg -n 'WorkflowOutcomeUnknownError|workflow_local_capabilities' src/backend frontend-public
just lint --reuse
just test
uv run mkdocs build --site-dir "$(mktemp -d)"
```

检查旧定义和预置流程回归，禁止通过修改守卫放行。任何 CLI 表面变更同步随包操作技能。按验证计划先运行失败对照，再验证真实入口。仅在隔离的临时仓库及授权测试环境执行，缺失真实工具或权限时记录阻塞，不伪造通过。

### 7.6 Realistic Validation Plan

临时 Git 仓库准备旧文件、分支和检查脚本，选择已获授权的只读测试 Issue 及无权限对照。用命令节点生成不同交付物，独立检查和公共判断函数共享同一组样本。

实施后在隔离测试仓库下，用 `kc workflow apply --create --file goal-demo.json --repo .` 导入与样例匹配的完整定义，执行 `kc workflow validate goal-demo --repo .`。下列运行标识取自实际响应。每例重置样本，保留不同进程读到的终态。拟新增入口随实现补齐准确命令，脚本仅放在对应证据目录的 `scripts/` 内。

```yaml
- id: rv-1
  behavior: 周报只改了一行且缺少规定章节，随后补齐再检查
  reviewer: human
  real_entry: kc workflow run goal-demo --repo . --json → kc workflow run-show "$RUN_ID" --repo . --json → 周报只改了一行且缺少规定章节，随后补齐再检查
  expected: 第一次指出缺少章节，第二次通过，只有后者进入成功分支
  mock_boundary: 隔离真实仓库、CLI、数据库和运行服务。只允许控制样本输入和故障时机，不伪造判断、状态或回执。
  tier: R3
  test_layer: sandbox
  required_for_acceptance: true
  critical_value_source: 临时 Git 仓库准备旧文件、分支和检查脚本，选择已获授权的只读测试 Issue 及无权限对照。用命令节点生成不同交付物，独立检查和公共判断函数共享同一组样本。 运行身份和版本取自真实响应。
  must_cross: 基线 → 真实证据源 → 完成检查 → 工作流出口
  forbidden_bypasses: 不直接调用内部判断，不预填运行表，不用退出码或原型替代实际交付。
  fresh_state_probe: 比对新进程读取的逐项结果、Git 提交、文件摘要、Issue 只读快照和后继执行列表
  final_tree_evidence: 在 tasks/evidence/P0-FEAT-20261221-180531-workflow-completion-check 记录 rv-1 的脱敏原始观察、命令、HEAD 和代码树摘要，相关改动后重跑。
  negative_control: 保留成功退出码但删去要求的周报章节，成功后继必须消失
  expected_fail: 对照组无法满足正向验收，报告需定位差异。保留成功退出码但删去要求的周报章节，成功后继必须消失
  presentation: tasks/evidence/P0-FEAT-20261221-180531-workflow-completion-check/rv-1-review.txt
- id: rv-2
  behavior: 文件原样保留、置空或换成指向仓库外的链接
  reviewer: verifier
  real_entry: kc workflow run goal-demo --repo . --json → kc workflow run-show "$RUN_ID" --repo . --json → 文件原样保留、置空或换成指向仓库外的链接
  expected: 旧文件和空文件不通过，越界读取被拒绝
  mock_boundary: 隔离真实仓库、CLI、数据库和运行服务。只允许控制样本输入和故障时机，不伪造判断、状态或回执。
  tier: R3
  test_layer: sandbox
  required_for_acceptance: true
  critical_value_source: 临时 Git 仓库准备旧文件、分支和检查脚本，选择已获授权的只读测试 Issue 及无权限对照。用命令节点生成不同交付物，独立检查和公共判断函数共享同一组样本。 运行身份和版本取自真实响应。
  must_cross: 基线 → 真实证据源 → 完成检查 → 工作流出口
  forbidden_bypasses: 不直接调用内部判断，不预填运行表，不用退出码或原型替代实际交付。
  fresh_state_probe: 比对新进程读取的逐项结果、Git 提交、文件摘要、Issue 只读快照和后继执行列表
  final_tree_evidence: 在 tasks/evidence/P0-FEAT-20261221-180531-workflow-completion-check 记录 rv-2 的脱敏原始观察、命令、HEAD 和代码树摘要，相关改动后重跑。
  negative_control: not needed — 逐项比对独立读回的具体状态和次数，任何一项不符即失败。
- id: rv-3
  behavior: 只要求工单巡检，未产生提交
  reviewer: verifier
  real_entry: kc workflow run goal-demo --repo . --json → kc workflow run-show "$RUN_ID" --repo . --json → 只要求工单巡检，未产生提交
  expected: 只读核实指定仓库和工单状态，满足即通过
  mock_boundary: 隔离真实仓库、CLI、数据库和运行服务。只允许控制样本输入和故障时机，不伪造判断、状态或回执。
  tier: R3
  test_layer: sandbox
  required_for_acceptance: true
  critical_value_source: 临时 Git 仓库准备旧文件、分支和检查脚本，选择已获授权的只读测试 Issue 及无权限对照。用命令节点生成不同交付物，独立检查和公共判断函数共享同一组样本。 运行身份和版本取自真实响应。
  must_cross: 基线 → 真实证据源 → 完成检查 → 工作流出口
  forbidden_bypasses: 不直接调用内部判断，不预填运行表，不用退出码或原型替代实际交付。
  fresh_state_probe: 比对新进程读取的逐项结果、Git 提交、文件摘要、Issue 只读快照和后继执行列表
  final_tree_evidence: 在 tasks/evidence/P0-FEAT-20261221-180531-workflow-completion-check 记录 rv-3 的脱敏原始观察、命令、HEAD 和代码树摘要，相关改动后重跑。
  negative_control: not needed — 逐项比对独立读回的具体状态和次数，任何一项不符即失败。
- id: rv-4
  behavior: 查询被拒绝或写入回执丢失
  reviewer: verifier
  real_entry: kc workflow run goal-demo --repo . --json → kc workflow run-show "$RUN_ID" --repo . --json → 查询被拒绝或写入回执丢失
  expected: 权限不足交由人处理，回执未知待核对，两种情况均不自动返工
  mock_boundary: 隔离真实仓库、CLI、数据库和运行服务。只允许控制样本输入和故障时机，不伪造判断、状态或回执。
  tier: R3
  test_layer: sandbox
  required_for_acceptance: true
  critical_value_source: 临时 Git 仓库准备旧文件、分支和检查脚本，选择已获授权的只读测试 Issue 及无权限对照。用命令节点生成不同交付物，独立检查和公共判断函数共享同一组样本。 运行身份和版本取自真实响应。
  must_cross: 基线 → 真实证据源 → 完成检查 → 工作流出口
  forbidden_bypasses: 不直接调用内部判断，不预填运行表，不用退出码或原型替代实际交付。
  fresh_state_probe: 比对新进程读取的逐项结果、Git 提交、文件摘要、Issue 只读快照和后继执行列表
  final_tree_evidence: 在 tasks/evidence/P0-FEAT-20261221-180531-workflow-completion-check 记录 rv-4 的脱敏原始观察、命令、HEAD 和代码树摘要，相关改动后重跑。
  negative_control: not needed — 逐项比对独立读回的具体状态和次数，任何一项不符即失败。
- id: rv-5
  behavior: 要求新提交和检查命令通过，只有旧提交或命令返回失败
  reviewer: verifier
  real_entry: kc workflow run goal-demo --repo . --json → kc workflow run-show "$RUN_ID" --repo . --json → 要求新提交和检查命令通过，只有旧提交或命令返回失败
  expected: 明确列出未通过的条件，没有默认成功或重复写入
  mock_boundary: 隔离真实仓库、CLI、数据库和运行服务。只允许控制样本输入和故障时机，不伪造判断、状态或回执。
  tier: R3
  test_layer: sandbox
  required_for_acceptance: true
  critical_value_source: 临时 Git 仓库准备旧文件、分支和检查脚本，选择已获授权的只读测试 Issue 及无权限对照。用命令节点生成不同交付物，独立检查和公共判断函数共享同一组样本。 运行身份和版本取自真实响应。
  must_cross: 基线 → 真实证据源 → 完成检查 → 工作流出口
  forbidden_bypasses: 不直接调用内部判断，不预填运行表，不用退出码或原型替代实际交付。
  fresh_state_probe: 比对新进程读取的逐项结果、Git 提交、文件摘要、Issue 只读快照和后继执行列表
  final_tree_evidence: 在 tasks/evidence/P0-FEAT-20261221-180531-workflow-completion-check 记录 rv-5 的脱敏原始观察、命令、HEAD 和代码树摘要，相关改动后重跑。
  negative_control: not needed — 逐项比对独立读回的具体状态和次数，任何一项不符即失败。
```

## 8. Delivery Dependencies

- Depends on tasks/issues:
  - none
- Gate type: none
- Sequence: via-main
- Notes: 可独立交付。以总览界定的输入和输出为边界，兼容旧图。

## 9. Acceptance Checklist

### 9.1 Human Review Surface

以下为实施验证后生成的交付物。D-01 对应 rv-1，人工关注基线、缺口和分支计数。自动断言、失败轨迹与其他核对记录由执行方和独立复核方检查；集中审查入口为 `just prd review tasks/archive/P0-FEAT-20261221-180531-workflow-completion-check.md`。

| 场景 | 打开证据 | 核对要点 |
| --- | --- | --- |
| rv-1 · 周报只改了一行且缺少规定章节，随后补齐再检查 | `cat tasks/evidence/P0-FEAT-20261221-180531-workflow-completion-check/rv-1-review.txt` | 第一次 `sections=incomplete` 且成功后继 0；第二次 `complete` 且成功后继 1 |

rv-2 至 rv-6 的路径、Issue、权限、提交、命令和仓库门禁结果由执行方与独立复核方检查，不列入人工逐项呈递。

### Human-Confirmed

- [ ] 确认 D-01 的选择及 §1 行为范围。
- [ ] 查看 §9.1 的实际证据并确认符合预期。

### Executor-Owned

- [x] rv-1　第一次指出缺少章节，第二次通过，只有后者进入成功分支。证据 `rv-1-review.txt` 附独立回读和脱敏轨迹。
- [x] rv-2　旧文件和空文件不通过，越界读取被拒绝。证据 `rv-2-files.txt` 附独立回读和脱敏轨迹。
- [x] rv-3　只读核实指定仓库和工单状态，满足即通过。证据 `rv-3-issue.txt` 附独立回读和脱敏轨迹。
- [x] rv-4　权限不足交由人处理，回执未知待核对，两种情况均不自动返工。证据 `rv-4-recovery.txt` 附独立回读和脱敏轨迹。
- [x] rv-5　明确列出未通过的条件，没有默认成功或重复写入。证据 `rv-5-commit-command.txt` 附独立回读和脱敏轨迹。
- [x] FR-1 至 FR-4 有对应回归覆盖；最终产品树 155 项专项测试通过，提交前核心档 918 项通过，复用检查及严格文档构建通过，详见证据报告。
- [~] 在 `tasks/evidence/P0-FEAT-20261221-180531-workflow-completion-check/` 生成同名 verification-plan、evidence-report 和 verifier-report 三份 Markdown 报告，独立复核 PASS 后完成最终对账 — runner-owned gate: 独立 verifier 复核与归档前最终对账。

## 10. Functional Requirements

- **FR-1**：公开一种只检查的工具节点。注册 `tool.completion_check`，与内嵌 Goal 共用判断函数。至少一个具名条件，标识唯一。本项交付独立节点与可复用的判断函数，01 负责接入 Goal。检查本身不调度下一轮。
- **FR-2**：支持四类可复查条件。文件按声明检查存在、非空或相对基线变化，Git 校验新增提交，Issue 查精确范围与状态，命令引用仓库批准的只读检查。
- **FR-3**：让未完成和异常有不同出口。输出 complete / incomplete / blocked / unknown 和逐项证据。缺省不通过，不把未知值映射成成功。
- **FR-4**：保留可重查的来源。保留条件标识、基线引用、脱敏观测摘要和缺口。缺失基线或证据冲突时拒绝猜测。

## 11. Non-Goals

不包含通用脚本解释器、公开内置交付流程的私有节点、自动发布或用模型覆盖硬条件。

## 12. Risks And Follow-Ups

“文件已变化”无法证明周报内容可信。高风险交付需要额外的来源或语义审阅。命令条件限定在批准清单内。未来有多类任务需要相同的语义检查时，再单独评估增加审阅能力。

## 13. Decision Log

| ID | Chosen | Rejected | Rationale |
| --- | --- | --- | --- |
| D-01 | 全部必需证据通过才放行 | 允许助手自述完成就放行 | 文件、提交、工单与检查命令提供可复查的依据。证据拿不到时要保留不确定性。 |

### Final Reconciliation

- Interpretation: 五个 §1 样例均经真实 CLI 执行；缺章节、旧文件、空文件、越界链接、旧提交和失败命令均不误放行，Issue 零提交巡检通过，权限与未知回执分流且不自动返工。
- Public behavior and contracts: 公开 tool.completion_check、parameters.checks、显式 baseline_ref 和 outputs.completion；complete/incomplete/blocked/unknown 分别进入 success/failed/needs_human/needs_reconciliation。批准命令位于 .kedacode/completion-checks.json，仅接受 read_only=true 固定 argv，并始终在临时副本执行，副本写入不进入上游；命令启动失败保留逐项 unknown。文件路径先归一化，exists/nonempty 无需摘要基线；旧图无该节点时行为不变。
- Related PRD status: §8 无前置依赖，本项可独立交付；01 将复用核心判断函数并负责 Goal 内嵌入口，04 决定图上返工，06 负责 Console 展示，本项未提前实现这些下游范围。
- Requirements and risks: FR-1 至 FR-4 由 tests/test_workflow_completion.py 和 rv-1 至 rv-6 对应；物理文件变化不证明语义可信，批准命令信任边界和外部 gh 替身限制已在证据报告披露。
- Reconciled differences: tool.command 捕获 expected_outputs 基线；既有待对账端口增加可选输出快照且不新增表；Issue 权限异常原样透传；仓库外产物无伪基线、符号链接注册表拒绝执行；独立 verifier 发现的隔离写入、点斜线路径和启动未知已修复并补真实探针；已更新工作流导航。独立 verifier 已复核修复后的产品树并给出 PASS，六项真实验证均已复跑。

## Change Log

### 2026-12-21 · 创建独立需求
- Type: scope
- Before: 程序可以正常退出，周报仍可能是上周的旧文件。不同任务要求的证据也不同，巡检无需为了通过检查制造提交。
- After: 本项作者可独立放置检查节点，检查结果会列出已满足和待补的条件；同一套条件放进 Goal 目标节点由后续 01 接入，本项复用同一判断函数但不提前实现该入口。
- Reason: 文件、提交、工单与检查命令提供可复查的依据。证据拿不到时要保留不确定性。
- Impact: 声明必需证据 → 记录起点 → 读取现状 → 输出每一项判断 → 交给节点或图决定下一步。
- Review: 待实施与独立复核。

### 2026-12-22 · 确定执行顺序和模型
- Type: doc
- Before: 逻辑依赖按主线合并排序，模型尚未绑定。
- After: 本次以 02 → 05 → 01 → 04 → 03 → 06 交付，后五项使用单上游 Stack。阶段模型见文件头。
- Reason: 单个 Stack 节点只能直接接续一个上游分支。
- Impact: 运行排期改为串行，原始功能范围和验收条件保持不变。
- Review: 已确认使用 Stack 和本组模型分工，实际验收仍待实施。

### 2026-12-22 · 对齐基线与未知输出契约
- Type: design
- Before: 实施建议未指定批准命令的存储位置，并假设现有未知出口会保存节点输出。
- After: 生产者由 tool.command 在调用前记录 expected_outputs 摘要与 HEAD；批准命令位于 .kedacode/completion-checks.json 且仅接受 read_only=true；既有待对账端口增加可选输出快照。
- Reason: 仓库现状只在未知节点保存错误文本，若不扩展可选输出会丢失本需求要求的逐项证据；独立运行也需要按声明条件装配只读 Issue 客户端。
- Impact: 不新增表、不改变旧定义和既有未知写操作语义；新增 completion_check、命名命令配置和 baseline_ref 输入输出，验收行为与五个 RV 场景保持不变。
- Review: 执行中设计对账，待核心回归、真实入口证据与独立复核。

### 2026-12-22 · 修正权限分类并收紧路径边界
- Type: behavior
- Before: GitHub Issue 读取把权限异常包装成普通运行错误，rv-4 将 403 误分为 unknown；仓库外产物和符号链接注册表也缺少明确拒绝。
- After: 权限异常原样透传并映射 blocked；仓库外产物不生成伪基线，符号链接注册表不读取也不执行；新增独立证据适配模块和对应回归。
- Reason: 真实 rv-4 暴露异常分类丢失，最终代码审查发现两处可能误用证据的路径边界。
- Impact: 完成检查的四种出口与五个验收场景不变；mkdocs.yml 既有导航经核对无需修改。
- Review: 定向回归和 rv-4 真实入口已通过，最终树全量证据与独立复核待完成。

### 2026-12-22 · 完成真实验证与执行侧对账
- Type: evidence
- Before: 五个 RV 尚无最终树证据，Acceptance Checklist 和 Final Reconciliation 均为待办。
- After: 五项真实 CLI 证据复采且 evidence check 5/5 PASS；最终相关树 151 passed、核心档 6640 passed / 3 skipped、just lint --repo 通过；执行侧六项已证实，独立 verifier 项转为 runner-owned gate，横幅为待人工验收。
- Reason: 真实入口、负对照、新进程回读和最终差异摘要均已核对，不能继续把执行侧验收标为未开工，也不能代替人工或独立 verifier 签核。
- Impact: 不改变功能范围、公共行为或验收标准；新增三份验证报告和人工审查清单，两个人工确认项保持未勾选，PRD 仍留 pending 由 runner 归档。
- Review: 执行侧对账完成，独立 verifier 与人工验收待 runner/人处理。

### 2026-12-22 · 修正 FR 机器可读格式
- Type: doc
- Before: Functional Requirements 的 FR 标识位于行首加粗标题之外，归档结构检查无法识别。
- After: FR-1 至 FR-4 的标识与标题统一加粗，正文和验收含义不变。
- Reason: prd skill 的 archive-ready checker 要求可机械识别的 FR 条目。
- Impact: 仅排版修正，不改变范围、行为、证据或勾选状态。
- Review: 文档格式修正，待同一检查器复核。

### 2026-12-22 · 修复独立复核发现的证据边界
- Type: behavior
- Before: read_only=true 仅作声明，命令可直接写上游；./report.md 与 report.md 基线键不同；命令无法启动时丢失逐项输出；存在性规则也被强制要求摘要基线。
- After: 批准命令始终在临时普通文件副本执行并销毁副本写入；文件路径先归一化；启动失败保留逐项 unknown；exists/nonempty 无需摘要基线。Goal 内嵌入口明确仍由 01 交付，本项不扩大范围。
- Reason: 独立 verifier 的真实 CLI 探针证明前三种行为违反完成检查契约，第四类探针暴露同类基线误判；Part A 的 Goal 描述需要与 FR-1 的 01 分工一致。
- Impact: 保持 FR-1 至 FR-4、五个原始行为样例和 Human-Confirmed 不变；rv-6 增加四个真实回归场景，相关测试更新为 155 passed，文档与随包技能同步隔离规则。
- Review: 执行修复和真实探针已通过，全部 RV、最终门禁及下一轮独立 verifier 待完成。

### 2026-12-22 · 接管后复核工作副本与主线兼容性

- Type: implementation
- Before: 临时副本可能保留工作树的 Git 指针文件，空目录未保留。
- After: 排除 Git 指针、环境文件、运行记录和嵌套工作树，保留普通空目录。独立工作流可查 Issue，绑定任务继续遵守人工接管保护。
- Reason: 工作树的 Git 元数据入口可能是文件；命令的合法工作目录也可能为空。
- Impact: 保持 FR-1 至 FR-4 的范围。临时副本仅隔离工作目录内的相对写入，命令仍须可信。
- Review: 隔离回归先失败再通过，六项场景和独立复核均通过，人工确认项保留。
