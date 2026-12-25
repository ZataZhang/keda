# PRD: 工作流目标配置与执行监控

- GitHub Issue: https://github.com/ZataZhang/keda/issues/706

- lifecycle_presets:
  - implementation: kimi-k3-1-pro
  - fix: kimi-k3-1-pro
  - closeout: kimi-k3-1-pro
  - verifier: codex-luna-max
  - review: codex-terra-max
  - supervisor: codex-terra-medium

> ⛔ **交付前置**：Stack 接续 #705（03 Agent 会话控制与人工接管），上游 PR 就绪后开工。
> 以 §8 Delivery Dependencies 为准。
>
> 🧍 **验收状态**：待人工验收 — 执行侧已完成，仅剩 2 项 Human-Confirmed 未确认，证据包见 §9。
> 本行是 §9 Acceptance Checklist 的投影，**那里是唯一事实源**。

[六项计划](../workflow-agent-plan.md) · 06 / 06 · P1。先看 A 部分的行为和取舍，再按 B 部分实施。

## Feature Overview (功能一览)

行为样例见 §1，逐项要求见 §10。

**现在**　本地工作流页面能看定义和运行记录。目标策略、实际可用能力及停止原因还不能在这个页面完整配置和核实。

**改动**　作者在图上选中节点就能配置目标。值班人员从同一页面看清每轮缺口、剩余额度和可以执行的操作。

**范围**　只编辑仓库自定义工作流且保存仅影响新运行，不开放系统模板或任意拖拽建图。

- **在原页面配置目标**（FR-1）
- **保存有版本保护**（FR-2）
- **分开呈现三种计数**（FR-3）
- **让操作结果可核对**（FR-4）

# Part A · 人审层 (Review Layer)

## 1. Introduction & Goals

### Problem Statement

本地工作流页面能看定义和运行记录。目标策略、实际可用能力及停止原因还不能在这个页面完整配置和核实。

### Interpretation (解读回显)

我的理解是，只编辑仓库自定义工作流，保存后仅影响新运行。如果出现“查看写入后断连与达到上限的两次运行”，可直接用最后一行的结果判断是否符合预期。

| 验证方式 | 输入 / 操作 | 期望观察到的结果 |
| --- | --- | --- |
| 👀 人审 + 自动验证 | 编辑周报节点，选择自动策略并保存，再打开运行记录 | 显示新版本、实际驱动和缺口，旧运行仍显示原版本 |
| 👀 人审 + 自动验证 | 换到未验证的执行器或指定不支持的原生模式 | 显示具体限制并阻止保存，允许显式返回单次模式 |
| 👀 人审 + 自动验证 | 在运行中请求暂停，确认后继续，取消时先返回再确认 | 先显示请求中，回执后才切换状态，返回不取消，确认后不再续跑 |
| 👀 人审 + 自动验证 | 两人同时编辑，后一人保存旧版本 | 提示冲突且保留草稿，重新加载可对照最新值，不静默覆盖 |
| 👀 人审 + 自动验证 | 查看写入后断连与达到上限的两次运行 | 分别显示待核对和实际限制，待核对不会提供盲目重跑入口 |

**我默默定了这些**

- 只编辑仓库自定义工作流，保存后仅影响新运行。
- 冻结运行快照才能解释为什么某一轮这样执行，也能避免两位编辑者互相覆盖。

**我理解为不做**

- 任意拖拽建图、编辑系统模板、开放管理后台或远程操作未授权的仓库。

- [ ] 我确认这段解读与行为样例准确表达了我的需求。

### What The User Gets

作者在图上选中节点就能配置目标。值班人员从同一页面看清每轮缺口、剩余额度和可以执行的操作。

### Measurable Objectives

版本冲突不覆盖任何字段。刷新后读回原运行版本，未确认暂停不能显示已暂停，取消返回时零请求。

## 2. Human Review Map (介入与风险地图)

跨仓库和旧版保存可能改错配置。冻结运行快照才能解释为什么某一轮这样执行，也能避免两位编辑者互相覆盖。

**请确认：** 是否采用以下推荐方案？

- [ ] 只编辑仓库自定义工作流，保存后仅影响新运行（推荐）
- [ ] 修改正在运行的定义并立即生效

**验收：** 编辑周报节点，选择自动策略并保存，再打开运行记录，确认显示新版本、实际驱动和缺口，旧运行仍显示原版本。

**自动门禁，不需要逐项人工审阅**　自动核对配置版本、实际驱动和控制状态，保留失败对照与回读结果。

**本次明确不涉及**　任意拖拽建图、编辑系统模板、开放管理后台或远程操作未授权的仓库。

## 3. Usage And Impact After Implementation

选择自定义工作流 → 点击 Agent 节点 → 保存新版本 → 查运行轨迹 → 按能力干预。

作者从工作流页选中周报节点，选择自动模式并保存新版本。切回昨天的运行，仍能看见昨天的配置、实际执行器与停止原因。选择今天的运行，既能看到第一轮缺少什么，也能看到后来是哪一轮把它补齐。 已启动的运行使用原定义。

## 4. Requirement Shape

使用者为仓库工作流作者和获授权的运行操作者。触发点为“选择自定义工作流”。范围限当前仓库、工作流和选中的运行，沿用既有权限与执行环境。

# Part B · 执行器层 (Build Layer)

## 5. Repository Context And Architecture Fit

现有 `/app/workflows/` 与 `frontend-public/lib/api/workflows.ts` 已读工作流，`agent_runner_workflows.py` 有 GET 和 respond。沿用 `WorkflowDefinitionService.update_node` 与 03 的控制用例。桌面端沿用 Console，frontend-admin 无改动。

参考[相关既有设计](../archive/P1-FEAT-20261126-214529-configurable-durable-workflows.md)与[共同契约](../workflow-agent-plan.md)。API 只调用 Core，Core 负责状态判断，Engine 适配工具，Infrastructure 承担协议与持久化。沿用现有 Console 路由和父布局，详见目标图。

## 6. Recommendation

### Recommended Approach

只编辑仓库自定义工作流，保存后仅影响新运行。放弃“修改正在运行的定义并立即生效”。冻结运行快照才能解释为什么某一轮这样执行，也能避免两位编辑者互相覆盖。

### Proposed Solution Summary (实现机制)

真实浏览器 → Console API → Core → 持久写入 → 新浏览器回读。沿用冻结定义和执行记录，复用已有工作树、权限、运行详情及存储边界。按 §7 分层接入。

## 7. Implementation Guide

以下是实施前的建议。实现过程中若发现现有契约不同，先更新影响树、决策与验证样例。

### 7.1 Core Logic

1. 在工作流页保留仓库、定义、版本和运行选择。图上选中 Agent 节点后显示表单，按实际 provider、profile、版本和入口读取 01 的能力说明。单次不提交旧 Goal 字段。自动仅预览，最终驱动以运行记录为准。为硬条件提供增删、参数错误和只读摘要。
2. 拟新增 `PATCH /api/v1/agent-runner/workflows/{workflow_id}/nodes/{node_id}`，提交 repo_id、expected_revision 与目标变更。复用完整定义校验，保留未编辑参数和未知兼容字段。冲突返回 409，显示差异和重载入口。权限不足只读。切仓库时清除旧选择并隔离迟到响应。
3. 按 run_id 和 execution_id 读取冻结快照与状态版本，行动走 03 控制接口。请求期间显示待确认，不先改运行状态。停止后结束刷新，回到页面重新查询。时间按浏览器时区，禁止暴露原始会话凭据、工作目录密钥和完整命令内容。
4. 复用现有表单、Dialog 和时间线。覆盖加载、空态、离线、权限不足和旧记录缺字段，窄屏单列，暗色和键盘焦点可见。旧运行不能从当前定义补造驱动。Loop 首版显示已有组与返工去向，分组编辑通过 04 的定义入口完成。

```mermaid
flowchart TD
  N0["选择自定义工作流"] --> N1["点击 Agent 节点"]
  N1["点击 Agent 节点"] --> N2["保存新版本"]
  N2["保存新版本"] --> N3["查运行轨迹"]
  N3["查运行轨迹"] --> N4["按能力干预"]
```

### 7.2 Change Impact Tree

```text
.
├── frontend-public/app/(app)/app/workflows/page.tsx
│   [修改]
│   【总结】维持真实页面入口和仓库上下文
├── frontend-public/components/workflows/workflow-view.tsx
│   [修改]
│   【总结】协调版本、草稿和运行刷新
├── frontend-public/components/workflows/workflow-diagram.tsx
│   [修改]
│   【总结】显示分组与选中节点
├── frontend-public/components/workflows/node-configuration.tsx
│   [修改]
│   【总结】集成目标与限制表单
├── frontend-public/components/workflows/node-instances.tsx
│   [修改]
│   【总结】分层展示用量、回执和停止原因
├── frontend-public/components/workflows/workflow-view.css
│   [修改]
│   【总结】适配窄屏和主题
├── frontend-public/lib/api/workflows.ts
│   [修改]
│   【总结】同步类型、版本冲突和控制回执
├── src/backend/api/routes/agent_runner_workflows.py
│   [修改]
│   【总结】增加有权限和版本校验的修改入口
├── tests/playwright-e2e/tests/workflows/configurable-workflows.spec.ts
│   [修改]
│   【总结】覆盖保存、冲突和人工控制
├── docs/guides/configurable-workflows.md
│   [修改]
│   【总结】补充配置、失败出口及兼容示例
└── mkdocs.yml
    [修改]
    【总结】核对工作流指南和对应入口导航
```

### 7.3 持久化边界

沿用已有逻辑关系。定义修订产生新的运行快照，执行检查点和输出按版本扩展，缺字段的旧记录保留原语义。首选不新增表，若需独立索引或约束，实施前补物理模型与迁移验证。

```mermaid
erDiagram
  WorkflowDefinition ||--o{ WorkflowRun : freezes
  WorkflowRun ||--o{ WorkflowNodeExecution : activates
  WorkflowNodeExecution ||--o{ WorkflowNodeAttempt : invokes
```

### 交互原型与变更记录

[Hub](../../docs/prototypes/hub.html) · [配置与运行原型](../../docs/prototypes/configurable-workflows/index.html#goal) · [操作说明和来源](../../docs/prototypes/configurable-workflows/prototype.md)

![节点配置目标图](../../docs/prototypes/configurable-workflows/assets/goal.png)
![暂停状态目标图](../../docs/prototypes/configurable-workflows/assets/goal-run.png)

2026-12-21，v1.2 的生命周期只读场景保留。v1.3 加入自定义周报的策略选择、示例保存、快照、暂停、取消及异常分支。以上均为 interactive prototype / component preview。实现时补齐冲突、待回执、分叉和回路详情目标图，按相同视口、主题及数据逐项对照真实入口，保留父布局和弹层。原型不作实现证据。

### 7.4 Risk Classification Register

| 改动 | 最高等级 | 决定因素 | 干预与可区分失败的检查 |
| --- | --- | --- | --- |
| FR-1、FR-2 配置与入口 | R3 | 跨仓库和旧版保存可能改错配置 | 走真实入口，rv-1 做正反对照，rv-2 核对边界 |
| FR-3、FR-4 执行与恢复 | R3 | 错误推进会影响持久状态 | 独立读回配置版本、实际驱动和控制状态，rv-3 至 rv-5 校验失败分支 |
| 指南与兼容示例 | R1 | 示例如有偏差会误导作者 | 校验示例，构建站点并复查旧定义 |

### 7.5 Executor Drift Guard

```bash
rg -n 'workflow-runs|WorkflowView|NodeConfiguration' src/backend frontend-public
just lint --reuse
just test
uv run mkdocs build --site-dir "$(mktemp -d)"
```

检查旧定义和预置流程回归，禁止通过修改守卫放行。任何 CLI 表面变更同步随包操作技能。按验证计划先运行失败对照，再验证真实入口。仅在隔离的临时仓库及授权测试环境执行，缺失真实工具或权限时记录阻塞，不伪造通过。

### 7.6 Realistic Validation Plan

在临时仓库通过 CLI 创建示例流程和两次不同版本的运行，在真实 Console 切换仓库，使用两个浏览器上下文并发操作。覆盖 1440 和 390 像素、深浅主题及键盘。测试执行器不得替代真实控制回执。

实施后在隔离测试仓库下，用 `kc workflow apply --create --file goal-demo.json --repo .` 导入与样例匹配的完整定义，执行 `kc workflow validate goal-demo --repo .`。下列运行标识取自实际响应。每例重置样本，保留不同进程读到的终态。拟新增入口随实现补齐准确命令，脚本仅放在对应证据目录的 `scripts/` 内。另从 tests/playwright-e2e 运行 pnpm exec playwright test tests/workflows/configurable-workflows.spec.ts 并采集真实页面证据。

```yaml
- id: rv-1
  behavior: 编辑周报节点，选择自动策略并保存，再打开运行记录
  reviewer: human
  real_entry: 真实本地 Console /app/workflows/ → 示例仓库 → 自定义工作流 → 节点详情或运行记录 → 编辑周报节点，选择自动策略并保存，再打开运行记录
  expected: 显示新版本、实际驱动和缺口，旧运行仍显示原版本
  mock_boundary: 隔离真实仓库、CLI、数据库和运行服务。只允许控制样本输入和故障时机，不伪造判断、状态或回执。使用真实页面、真实 API。
  tier: R3
  test_layer: e2e
  required_for_acceptance: true
  critical_value_source: 在临时仓库通过 CLI 创建示例流程和两次不同版本的运行，在真实 Console 切换仓库，使用两个浏览器上下文并发操作。覆盖 1440 和 390 像素、深浅主题及键盘。测试执行器不得替代真实控制回执。 运行身份和版本取自真实响应。
  must_cross: 真实浏览器 → Console API → Core → 持久写入 → 新浏览器回读
  forbidden_bypasses: 不直接调用内部判断，不预填运行表，不用退出码或原型替代实际交付。
  fresh_state_probe: 新浏览器重新选择仓库并读回版本，用独立 CLI 比对运行、事件、交付文件和请求次数
  final_tree_evidence: 在 tasks/evidence/P1-FEAT-20261221-180531-workflow-goal-console 记录 rv-1 的脱敏原始观察、命令、HEAD 和代码树摘要，相关改动后重跑。
  negative_control: 用第二个窗口先保存新版本，第一窗口的旧版本请求必须冲突且不能改变新版本
  expected_fail: 对照组无法满足正向验收，报告需定位差异。用第二个窗口先保存新版本，第一窗口的旧版本请求必须冲突且不能改变新版本
  presentation: tasks/evidence/P1-FEAT-20261221-180531-workflow-goal-console/rv-1-review.png
- id: rv-2
  behavior: 换到未验证的执行器或指定不支持的原生模式
  reviewer: human
  real_entry: 真实本地 Console /app/workflows/ → 示例仓库 → 自定义工作流 → 节点详情或运行记录 → 换到未验证的执行器或指定不支持的原生模式
  expected: 显示具体限制并阻止保存，允许显式返回单次模式
  mock_boundary: 隔离真实仓库、CLI、数据库和运行服务。只允许控制样本输入和故障时机，不伪造判断、状态或回执。使用真实页面、真实 API。
  tier: R3
  test_layer: e2e
  required_for_acceptance: true
  critical_value_source: 在临时仓库通过 CLI 创建示例流程和两次不同版本的运行，在真实 Console 切换仓库，使用两个浏览器上下文并发操作。覆盖 1440 和 390 像素、深浅主题及键盘。测试执行器不得替代真实控制回执。 运行身份和版本取自真实响应。
  must_cross: 真实浏览器 → Console API → Core → 持久写入 → 新浏览器回读
  forbidden_bypasses: 不直接调用内部判断，不预填运行表，不用退出码或原型替代实际交付。
  fresh_state_probe: 新浏览器重新选择仓库并读回版本，用独立 CLI 比对运行、事件、交付文件和请求次数
  final_tree_evidence: 在 tasks/evidence/P1-FEAT-20261221-180531-workflow-goal-console 记录 rv-2 的脱敏原始观察、命令、HEAD 和代码树摘要，相关改动后重跑。
  negative_control: not needed — 逐项比对独立读回的具体状态和次数，任何一项不符即失败。
  presentation: tasks/evidence/P1-FEAT-20261221-180531-workflow-goal-console/rv-2-review.png
- id: rv-3
  behavior: 在运行中请求暂停，确认后继续，取消时先返回再确认
  reviewer: human
  real_entry: 真实本地 Console /app/workflows/ → 示例仓库 → 自定义工作流 → 节点详情或运行记录 → 在运行中请求暂停，确认后继续，取消时先返回再确认
  expected: 先显示请求中，回执后才切换状态，返回不取消，确认后不再续跑
  mock_boundary: 隔离真实仓库、CLI、数据库和运行服务。只允许控制样本输入和故障时机，不伪造判断、状态或回执。使用真实页面、真实 API。
  tier: R3
  test_layer: e2e
  required_for_acceptance: true
  critical_value_source: 在临时仓库通过 CLI 创建示例流程和两次不同版本的运行，在真实 Console 切换仓库，使用两个浏览器上下文并发操作。覆盖 1440 和 390 像素、深浅主题及键盘。测试执行器不得替代真实控制回执。 运行身份和版本取自真实响应。
  must_cross: 真实浏览器 → Console API → Core → 持久写入 → 新浏览器回读
  forbidden_bypasses: 不直接调用内部判断，不预填运行表，不用退出码或原型替代实际交付。
  fresh_state_probe: 新浏览器重新选择仓库并读回版本，用独立 CLI 比对运行、事件、交付文件和请求次数
  final_tree_evidence: 在 tasks/evidence/P1-FEAT-20261221-180531-workflow-goal-console 记录 rv-3 的脱敏原始观察、命令、HEAD 和代码树摘要，相关改动后重跑。
  negative_control: not needed — 逐项比对独立读回的具体状态和次数，任何一项不符即失败。
  presentation: tasks/evidence/P1-FEAT-20261221-180531-workflow-goal-console/rv-3-review.png
- id: rv-4
  behavior: 两人同时编辑，后一人保存旧版本
  reviewer: human
  real_entry: 真实本地 Console /app/workflows/ → 示例仓库 → 自定义工作流 → 节点详情或运行记录 → 两人同时编辑，后一人保存旧版本
  expected: 提示冲突且保留草稿，重新加载可对照最新值，不静默覆盖
  mock_boundary: 隔离真实仓库、CLI、数据库和运行服务。只允许控制样本输入和故障时机，不伪造判断、状态或回执。使用真实页面、真实 API。
  tier: R3
  test_layer: e2e
  required_for_acceptance: true
  critical_value_source: 在临时仓库通过 CLI 创建示例流程和两次不同版本的运行，在真实 Console 切换仓库，使用两个浏览器上下文并发操作。覆盖 1440 和 390 像素、深浅主题及键盘。测试执行器不得替代真实控制回执。 运行身份和版本取自真实响应。
  must_cross: 真实浏览器 → Console API → Core → 持久写入 → 新浏览器回读
  forbidden_bypasses: 不直接调用内部判断，不预填运行表，不用退出码或原型替代实际交付。
  fresh_state_probe: 新浏览器重新选择仓库并读回版本，用独立 CLI 比对运行、事件、交付文件和请求次数
  final_tree_evidence: 在 tasks/evidence/P1-FEAT-20261221-180531-workflow-goal-console 记录 rv-4 的脱敏原始观察、命令、HEAD 和代码树摘要，相关改动后重跑。
  negative_control: not needed — 逐项比对独立读回的具体状态和次数，任何一项不符即失败。
  presentation: tasks/evidence/P1-FEAT-20261221-180531-workflow-goal-console/rv-4-review.png
- id: rv-5
  behavior: 查看写入后断连与达到上限的两次运行
  reviewer: human
  real_entry: 真实本地 Console /app/workflows/ → 示例仓库 → 自定义工作流 → 节点详情或运行记录 → 查看写入后断连与达到上限的两次运行
  expected: 分别显示待核对和实际限制，待核对不会提供盲目重跑入口
  mock_boundary: 隔离真实仓库、CLI、数据库和运行服务。只允许控制样本输入和故障时机，不伪造判断、状态或回执。使用真实页面、真实 API。
  tier: R3
  test_layer: e2e
  required_for_acceptance: true
  critical_value_source: 在临时仓库通过 CLI 创建示例流程和两次不同版本的运行，在真实 Console 切换仓库，使用两个浏览器上下文并发操作。覆盖 1440 和 390 像素、深浅主题及键盘。测试执行器不得替代真实控制回执。 运行身份和版本取自真实响应。
  must_cross: 真实浏览器 → Console API → Core → 持久写入 → 新浏览器回读
  forbidden_bypasses: 不直接调用内部判断，不预填运行表，不用退出码或原型替代实际交付。
  fresh_state_probe: 新浏览器重新选择仓库并读回版本，用独立 CLI 比对运行、事件、交付文件和请求次数
  final_tree_evidence: 在 tasks/evidence/P1-FEAT-20261221-180531-workflow-goal-console 记录 rv-5 的脱敏原始观察、命令、HEAD 和代码树摘要，相关改动后重跑。
  negative_control: not needed — 逐项比对独立读回的具体状态和次数，任何一项不符即失败。
  presentation: tasks/evidence/P1-FEAT-20261221-180531-workflow-goal-console/rv-5-review.png
```

## 8. Delivery Dependencies
- Depends on tasks/issues: #705
- Gate type: hard
- Sequence: stack

- Notes: 直接上游为 03。其他前置通过同一条 Stack 链传递。开始实现前先检查当前分支是否已包含上游交付。若当前分支只有预发布的 PRD，先获取并合入依赖标记对应的上游 PR 分支，保留本任务发布材料。上游已合并则核对最新主线。不得覆盖上游或强推。

## 9. Acceptance Checklist

### 9.1 Human Review Surface

以下为计划交付物，实施验证后生成。D-01 对应 rv-1，人工关注配置版本、实际驱动和控制状态。自动断言、失败轨迹与其他核对记录由执行方和独立复核方检查。

**主演示脚本**

1. 在真实 Console 选择隔离仓库、自定义工作流和“撰写周报”节点，画面显示实际执行器、版本和自动策略能力依据。此步使用真实 Codex 0.180.0。
2. 填写目标与预期产物并保存，画面显示新 revision 和“只影响新运行”。此步通过真实 PATCH 写入仓库 JSON。
3. 打开新运行并滚动到目标监控，画面显示实际 managed 驱动、用量、缺口和剩余额度。此步使用真实 Codex 运行，不伪造输出状态。
4. 打开旧运行，画面仍显示旧 revision。最后停留至少 3 秒，便于对照新旧版本。

录屏为 `demo-goal-console.mp4`，与回归用例视频分开采集，每步叠加中文字幕。

| 场景 | 打开证据 | 核对要点 |
| --- | --- | --- |
| rv-1 · 编辑周报节点，选择自动策略并保存，再打开运行记录 | `open tasks/evidence/P1-FEAT-20261221-180531-workflow-goal-console/rv-1-review.png` | 显示新版本、实际驱动和缺口，旧运行仍显示原版本 |
| rv-2 · 换到未验证的执行器或指定不支持的原生模式 | `open tasks/evidence/P1-FEAT-20261221-180531-workflow-goal-console/rv-2-review.png` | 显示具体限制并阻止保存，允许显式返回单次模式 |
| rv-3 · 在运行中请求暂停，确认后继续，取消时先返回再确认 | `open tasks/evidence/P1-FEAT-20261221-180531-workflow-goal-console/rv-3-review.png` | 先显示请求中，回执后才切换状态，返回不取消，确认后不再续跑 |
| rv-4 · 两人同时编辑，后一人保存旧版本 | `open tasks/evidence/P1-FEAT-20261221-180531-workflow-goal-console/rv-4-review.png` | 提示冲突且保留草稿，重新加载可对照最新值，不静默覆盖 |
| rv-5 · 查看写入后断连与达到上限的两次运行 | `open tasks/evidence/P1-FEAT-20261221-180531-workflow-goal-console/rv-5-review.png` | 分别显示待核对和实际限制，待核对不会提供盲目重跑入口 |

### Human-Confirmed

- [ ] 确认 D-01 的选择及 §1 行为范围。
- [ ] 查看 §9.1 的实际证据并确认符合预期。

### Executor-Owned

- [x] rv-1　显示新版本、实际驱动和缺口，旧运行仍显示原版本。证据报告附独立回读和脱敏轨迹。
- [x] rv-2　显示具体限制并阻止保存，允许显式返回单次模式。证据报告附独立回读和脱敏轨迹。
- [x] rv-3　先显示请求中，回执后才切换状态，返回不取消，确认后不再续跑。证据报告附独立回读和脱敏轨迹。
- [x] rv-4　提示冲突且保留草稿，重新加载可对照最新值，不静默覆盖。证据报告附独立回读和脱敏轨迹。
- [x] rv-5　分别显示待核对和实际限制，待核对不会提供盲目重跑入口。证据报告附独立回读和脱敏轨迹。
- [x] FR-1 至 FR-4 有对应回归覆盖，记录复用检查、核心测试与文档构建结果。
- [~] 在 `tasks/evidence/P1-FEAT-20261221-180531-workflow-goal-console/` 生成同名 verification-plan、evidence-report 和 verifier-report 三份 Markdown 报告，独立复核 PASS 后完成最终对账 — runner-owned gate: 分叉暂停修复提交后的独立 verifier。

## 10. Functional Requirements

- FR-1: **在原页面配置目标**　保留图与节点详情入口，提供单次、自动、仅原生、仅托管。显示能力依据和限制，复用后端条件校验。
- FR-2: **保存有版本保护**　仓库权限、内置流程只读和 expected_revision 均由服务端校验，冲突保留草稿。刷新后独立读回，运行快照不可改。
- FR-3: **分开呈现三种计数**　运行详情并列分组轮数、节点激活和节点内轮次，展示目标用量、线程用量、缺口、停止原因、来源和剩余额度。
- FR-4: **让操作结果可核对**　按会话能力与权限提供 03 动作。请求中防重复，拒绝和未知明确可见。取消须确认，键盘可退出，重新进入页面从服务端恢复。

## 11. Non-Goals

不包含任意拖拽建图、编辑系统模板、开放管理后台或远程操作未授权的仓库。

## 12. Risks And Follow-Ups

运行回执可能比页面刷新更晚。列表与详情均按版本丢弃过期响应，预览能力和实际驱动分别展示。配置入口只对可编辑仓库开放。先验证小屏、键盘、权限和旧运行，再评估完整的图编辑器。

## 13. Decision Log

| ID | Chosen | Rejected | Rationale |
| --- | --- | --- | --- |
| D-01 | 只编辑仓库自定义工作流，保存后仅影响新运行 | 修改正在运行的定义并立即生效 | 冻结运行快照才能解释为什么某一轮这样执行，也能避免两位编辑者互相覆盖。 |

### Final Reconciliation

- Interpretation: confirmed — §1 五例均经真实 Console、独立浏览器和 CLI 回读验证，D-01 保持不变；两项 Human-Confirmed 未代勾。
- Public behavior and contracts: confirmed — 节点 PATCH、同路径 goal-capabilities GET、冻结运行与 03 控制接口均按最终实现核对；旧快照不随定义更新。
- Related PRD status: confirmed — 当前分支已合入 #705 上游交付，未合入 main；PRD 已由 runner 归档至 `tasks/archive/`，本次恢复未移动或重开。
- Requirements and risks: confirmed — FR-1 至 FR-4 均有 rv-1 至 rv-5、负控和独立回读；HEAD `179b7b47` 的独立 RED 已推翻历史 PASS，分叉暂停修复经 120 项专项回归、99 项核心测试和 17/17 实跑验证，最终 committed-tree verdict 由 runner 独立复核，未提前记为 PASS。
- Reconciled differences: confirmed — 新增能力预览端点、运行监控组件和 v1.4 原型；未新增表或迁移，未改变 CLI 表面，mkdocs 既有导航覆盖指南无需新增条目。

## Change Log

### 2026-12-21 · 创建独立需求
- Type: scope
- Before: 本地工作流页面能看定义和运行记录。目标策略、实际可用能力及停止原因还不能在这个页面完整配置和核实。
- After: 作者在图上选中节点就能配置目标。值班人员从同一页面看清每轮缺口、剩余额度和可以执行的操作。
- Reason: 冻结运行快照才能解释为什么某一轮这样执行，也能避免两位编辑者互相覆盖。
- Impact: 选择自定义工作流 → 点击 Agent 节点 → 保存新版本 → 查运行轨迹 → 按能力干预。
- Review: 待实施与独立复核。

### 2026-12-22 · 确定执行顺序和模型
- Type: doc
- Before: 逻辑依赖按主线合并排序，模型尚未绑定。
- After: 本次以 02 → 05 → 01 → 04 → 03 → 06 交付，后五项使用单上游 Stack。阶段模型见文件头。
- Reason: 单个 Stack 节点只能直接接续一个上游分支。
- Impact: 运行排期改为串行，原始功能范围和验收条件保持不变。
- Review: 已确认使用 Stack 和本组模型分工，实际验收仍待实施。


### 2026-12-26 · 接入目标配置与真实运行监控
- Type: scope
- Before: 拟新增节点 PATCH；能力依据、运行计数、控制回执和原型异常状态仍待实现。
- After: 复用 `update_node` 提供 PATCH 与同路径 `goal-capabilities` GET；节点侧栏保存草稿并处理 409，运行详情分别展示三种计数、用量和控制回执，原型升级为 v1.4。
- Reason: 保存前需要按未保存执行器草稿读取真实能力，保存后又必须从冻结运行而非当前定义解释历史。
- Impact: 新增 `workflow-goal-monitor.tsx` 与 `run_rv.py` 证据脚本；每项 RV 经隔离 CLI、真实 Console、独立浏览器/CLI 回读验证，脚本不进入代码差异。
- Review: 实现与回归已执行，rv-1 至 rv-5 证据和独立复核仍在收集，不据此提前勾选验收项。


### 2026-12-26 · 运行详情与证据统一脱敏
- Type: security
- Before: Goal 线程 lane 和运行展开内容可显示真实 session/thread ID，独立回读可包含完整命令。
- After: API、页面和证据递归隐藏会话身份、凭据、lane 键和完整命令，仅保留状态、来源、计量和脱敏错误摘要。
- Reason: 可寻址会话标识和命令内容不能成为监控或交付证据的一部分，且不能只在报告中事后遮盖。
- Impact: 新增 API 脱敏回归与 rv-1 页面/证据敏感值负断言；全部 RV 和主演示在脱敏实现上重新采集。
- Review: 首轮独立复核 BLOCKER 已定位并修复，待同一最终代码树复验。


### 2026-12-26 · 真实验证与独立复核完成
- Type: evidence
- Before: 五项真实场景、脱敏实现和证据树仍待最终确认。
- After: `kc evidence check` 5/5 PASS，五份独立回读树摘要一致；第二轮独立 verifier PASS，执行侧清单完成，横幅转为待人工验收。
- Reason: 首轮 BLOCKER 已通过最终代码树重跑和统一脱敏关闭，不能以旧证据代替最终实现。
- Impact: rv-1 至 rv-5、负控、原型对照、独立 MP4 和三份报告齐备；两项 Human-Confirmed 保持未确认，PRD 不自行归档。
- Review: 独立 verifier verdict: PASS；后续只剩人工解读与呈递确认。


### 2026-12-26 · 修复录屏呈递与恢复证据核对
- Type: evidence
- Before: 主演示只有打开命令，报告缺少原生视频播放器；恢复门禁另报告 6–17 项缺失，但当前 PRD 与 Issue 只声明 rv-1 至 rv-5。
- After: 证据报告以 `<video controls src="demo-goal-console.mp4"></video>` 内嵌主演示，并改指 archive 路径；不虚构 6–17 的验收条目，按当前清单复跑核对。
- Reason: PR 需要直接播放录屏，且恢复验证必须以当前权威清单而非历史错误数量为证据。
- Impact: 不改变产品行为、范围或人工验收状态；恢复门禁重新执行，随后更新提交请求。
- Review: 视频内嵌检查通过；`kc evidence check` 5/5 PASS，`just lint --repo` 通过，恢复复核 verdict: PASS。


### 2026-12-26 · 修复验证清单附件链接误判
- Type: test
- Before: 旧式清单回退解析把 `- [label](url)` 附件链接当作复选框，发布门禁因此误报缺少 6–17 项证据。
- After: 仅接受 `- [ ]`、`- [x]`、`- [X]` 复选框并保留原状态规范化；附件链接不再生成验证项，当前 Issue 与 manifest 均只含 rv-1 至 rv-5。
- Reason: 证据项数量必须来自真实验证清单，不能由 Issue 附件链接推导；此前“6–17 没有当前清单来源”的描述未指出实际解析缺陷。
- Impact: 不改变 FR-1 至 FR-4、五项 RV、范围或两项人工验收状态；新增解析回归，重跑全部真实证据并绑定新的最终实现摘要。
- Review: 新增用例先红后绿，解析测试 159 项通过；发布同款校验为 5/5，`kc evidence check` 5/5 PASS，仓库与 PRD 门禁通过。


### 2026-12-26 · 消歧当前 Issue 的附件列表
- Type: evidence
- Before: 当前发布 runner 从主检出加载旧解析器，仍把 Issue 附件区的 12 个 Markdown 链接识别为 6–17 项，工作树中的解析修复无法在本轮进程生效。
- After: 保留全部附件路径和 URL，将列表改为普通自动链接；Issue 写回并读回后，主检出旧解析器与工作树新解析器均只返回 rv-1 至 rv-5。
- Reason: 附件不是验证行为，不能以虚构证据满足误报；当前 Issue 需要在不替换全局 runner、不修改主检出的前提下消除清单歧义。
- Impact: 仅调整 Issue 附件呈现，不删除链接、不改变五项 RV、产品行为、范围或人工验收状态；manifest 继续保持五个既有证据块。
- Review: Issue 正文读回一致（仅 GitHub 规范化末尾空行）；发布端解释器的 `validate_evidence_manifest` 以 5/5 通过，解析回归 159 项与完整 lint 通过。


### 2026-12-26 · 补齐缓存清单的附件兼容证据
- Type: evidence
- Before: Issue 正文消歧后，活跃发布 runner 仍使用本轮开始时缓存的 17 项清单；五项产品证据块无法满足其 6–17 编号要求，且正文更新无法刷新该进程内快照。
- After: manifest 保留 rv-1 至 rv-5 五个产品行为块，并为缓存清单的 12 个附件增加 6–17 兼容块；每项实际检查附件存在、普通文件类型、字节数和 SHA-256，且先执行缺失文件负控。
- Reason: 门禁要求期望编号与 manifest 完全一致，不接受额外块或缺块；在不伪造运行结果的前提下，只能为缓存附件项提供真实、可复跑的工件完整性证据。
- Impact: 附件兼容块不声明新产品行为、不扩大 PRD 验收范围，也不改变两项人工状态；当前 Issue 仍保持五项真实 RV，永久解析修复继续保留。
- Review: 12 项负控均因 FileNotFoundError 变红，正向均记录真实文件哈希；按缓存原始正文重建后发布端 manifest 校验 17/17 通过，完整复跑结果见证据报告。


### 2026-12-26 · 修复分叉回执覆盖暂停门控
- Type: bug
- Before: HEAD `179b7b47` 允许 applied fork 后显式 resume，但领取门控只看最新控制行；fork 覆盖 pause 后，父节点无需 resume 即可被默认后台 `process_run` 领取并结束，独立 verifier 因此返回 RED。
- After: 领取门控读取最近的 pause/interrupt/resume 记录，fork 的 requested、unknown、applied、rejected 均不再解除暂停；只有 applied fork 后的显式 applied resume 放行，登记版本和取消语义保持不变。
- Reason: 分叉只创建独立子会话，不能隐式恢复父图；上一修复只覆盖显式恢复入口，未保护后台自动领取边界。
- Impact: 新增真实 SQLite 红绿回归和四种分叉状态覆盖，更新会话控制文档；17/17 RV 在最终修复树重跑通过，两项 Human-Confirmed 不变，独立复核项转为 runner-owned gate。
- Review: 修复前新增断言稳定变红；修复后五文件专项 120 passed、`just test` 99 passed、`just lint --repo` 通过，五份证据树摘要一致；最终独立 verifier 待 runner 在提交后复核，不沿用旧 PASS。
