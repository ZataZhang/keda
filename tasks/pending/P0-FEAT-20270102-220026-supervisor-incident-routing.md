# PRD: 区分监督故障和实现缺陷，按原权限恢复失败阶段

> ⛔ **交付前置**：等待「监督中断后核对父子任务，只接续尚未完成的步骤」（P0-BUG-20270102-220026-delivery-supervision-reconciliation）合入。以 §8 Delivery Dependencies 为准。
>
> ⬜ **验收状态**：未开工。以 §9 Acceptance Checklist 为准。
>
> Part A 供维护者核对，Part B 供执行与验证。

## Feature Overview (功能一览)

**现在**　监督服务超时后，维护者只看到修复未获授权。重新启动整个开发流程可能改坏已通过的代码。

**改动**　标明失败发生在哪一步、依据是什么、还能尝试什么。只重做未取得可信结果的步骤。

**范围**　覆盖交付监督和独立验证调用。保留审核独立性、原有修复上限和仓库授权。

- FR-1　监督服务超时，第二位获准审核者可用
- FR-2　执行器报告额度耗尽，或返回格式损坏的结果
- FR-3　监督明确指出实现缺陷，随后又发生服务故障

# Part A · 人审层 (Review Layer)

## 1. Introduction & Goals

### Problem Statement

监督服务超时后，维护者只看到修复未获授权。重新启动整个开发流程可能改坏已通过的代码。

### Interpretation (解读回显)

| 验证方式 | 输入 / 操作 | 期望观察到的结果 |
|---|---|---|
| 👀 人审 + 自动验证 | 监督服务超时，第二位获准审核者可用 | 只恢复监督，保留已完成的实现，能看到换人的原因。 |
| 🤖 自动验证 | 执行器报告额度耗尽，或返回格式损坏的结果 | 耗尽者本轮不再调用，损坏结果不能授权修改或通过审核。 |
| 🤖 自动验证 | 监督明确指出实现缺陷，随后又发生服务故障 | 有效缺陷继续保留，服务故障不触发新的代码修改。 |

**我默默定了这些**

- 只在同一职责的获准候选中切换，保留总预算和独立审核要求。没有合适候选就说明原因并停下。
- 状态不明时保留原始记录，说明还缺哪项依据。

**我理解为不做**

- 不改变真实缺陷的修复人选和轮次上限。
- 不自动批准验收、修改仓库保护或发布生产版本。

- [ ] 我确认以上解读、范围与行为样例。

### What The User Gets

标明失败发生在哪一步、依据是什么、还能尝试什么。只重做未取得可信结果的步骤。

### Measurable Objectives

注入监督故障时新增实现提交为零。额度明确耗尽的执行器在本轮不被再次调用。真实缺陷只进入授权的修复路径。

## 2. Human Review Map (介入与风险地图)

### 决策 1 · 监督服务不可用时能否自动换人？

服务错误没有说明代码有缺陷，重复修改会使已有证据失效。请确认是否采用下方推荐方案？备选做法是每遇调用错误就重新开始实现。

- [ ] 同意推荐方案。只在同一职责的获准候选中切换，保留总预算和独立审核要求。没有合适候选就说明原因并停下。

**验收**　只恢复监督，保留已完成的实现，能看到换人的原因。其余异常和权限边界由执行者自动核对，最后集中展示。

## 3. Usage And Impact After Implementation

从原任务的失败摘要查看阶段、最近一次可信结论、已尝试的候选和下一步。更正权限后从原检查点继续。

## 4. Requirement Shape

覆盖交付监督和独立验证调用。保留审核独立性、原有修复上限和仓库授权。以本批实际故障的脱敏回放衡量效果，避免以提前停止冒充成本改善。

# Part B · 执行器层 (Build Layer)

## 5. Repository Context And Architecture Fit

agent_runner_prd_claim.py 在只读监督调用异常时会记录 incident 后抛出 RepairRejected。保留拒绝写入的语义。复用现有配额分类、重试预算和交付对账。关联 stop-retries-on-confirmed-executor-quota、prd-convergence 和 verifier-led-repair。此处只判定故障来源及允许路径。

基线为 809429f9。先确认故障在当前主线的表现，能由既有路径处理的场景只补回归。保持 API → Core → Engines → Infrastructure 的依赖方向，外部调用经既有端口。只使用本地登记与授权，不新增云服务。

## 6. Recommendation

**Recommended Approach**　只在同一职责的获准候选中切换，保留总预算和独立审核要求。没有合适候选就说明原因并停下。

**Alternatives Considered**　每遇调用错误就重新开始实现。服务错误没有说明代码有缺陷，重复修改会使已有证据失效。

## 7. Implementation Guide

### 7.1 Core Logic

按顺序检查接管或失租、写入结果是否确定、调用是否成功、输出契约是否完整、结论是否绑定当前提交。失租和未知写入交回对账。服务超时在既有预算内退避，遵守提供方重试时间。明确额度耗尽只选下一获准候选，权限缺失不借换人绕开。格式损坏只请求重述已有只读证据，缺证据则重新核实。

有效 BLOCKER 交原修复决策，真实 RED 不得被更换审核者抹去。无结论记 incident 或 inconclusive。区分调用次数与有效复核轮次，两种预算均不得重置。交接沿用原 run、角色、head、脱敏事实和已尝试集合。新候选不得是本轮修改者。日志文本不能授权执行，未知分类默认停止。

No data model changes in this PRD. 使用现有记录和证据文件，缺少字段时采用保守路径。

### 7.2 Change Impact Tree

```text
.
├── src/backend/core/use_cases/agent_runner_prd_claim.py [修改] 【总结】保留拒绝写入并区分调用异常与有效审查结果
├── src/backend/core/use_cases/agent_candidate_fallback.py [修改] 【总结】过滤角色、权限和已耗尽候选
├── src/backend/core/use_cases/agent_runner_failure_format.py [修改] 【总结】输出可恢复阶段及停止原因
├── tests/test_agent_runner_recovery.py [修改] 【总结】对照真实缺陷、调用失败及换人边界
└── docs/guides/agent-runner.md [修改] 【总结】补充操作入口、停止原因与回退办法，同步 mkdocs.yml
```

### 7.3 Executor Drift Guard

从根目录运行 `rg -n 'RepairRejected|readonly_supervisor|ClaimLeaseLost|record_delivery_outputs' src tests frontend-public`，核对调用者、并行入口及历史兼容路径。文件移动时按职责定位。不得按示例编号或错误全文硬编码。命令面变化同步随包技能和指南。禁止扩大已配置的权限、预算和复核轮数。

### 7.4 Flow Or Architecture Diagram

```mermaid
flowchart LR
    A["监督请求"] --> B["检查归属与调用结果"] --> C["核对证据和剩余预算"] --> D["同阶段恢复或明确停止"]
    B -->|证据不足| E["保留现场并说明缺项"]
```

### 7.5 Risk Classification Register

FR-1 至 FR-3 均为 R3，误判会使未验证的任务继续或产生重复操作。决策 1 对应 rv-1，其余条目由独立验证者核对。不改变既有人工确认要求。

### 7.6 Realistic Validation Plan

从最终工作树根目录执行。先按仓库指南在隔离 HOME 中登记 demo 与对照仓库，使用临时数据库、合成账号、真实工作树、本地 bare 远端与工单 1，隔离日常配置。只在测试边界控制时钟、托管服务与模型响应，不能在产品内增加故障开关。另用获准的测试仓库复核涉及托管写入或权限的真实回读，缺授权则记阻塞，不拿模拟结果代签。每项分别从干净现场正反运行，故障组须能让错误的成功断言变红。

```yaml
- id: rv-1
  behavior: "监督服务超时，第二位获准审核者可用"
  expected: "只恢复监督，保留已完成的实现，能看到换人的原因。"
  reviewer: "human"
  real_entry: "uv run kc run --repo-id demo --issue 1。限定首位只读候选超时且剩余额度允许切换，第二位返回完整结果。"
  mock_boundary: "仅隔离托管网络和外部模型允许确定性替身。真实执行 kc、Git、SQLite、检查命令。"
  tier: "R3"
  test_layer: "e2e"
  required_for_acceptance: true
  presentation: "rv-1.md，核对操作前后和反例。查看脱敏终端记录及独立读回结果。"
  critical_value_source: "真实调用的角色、候选、退出原因和被审提交。"
  must_cross: "CLI → 真实交付节点 → 监督、校验或恢复策略 → Git 与运行记录 → 独立进程读回。限定首位只读候选超时且剩余额度允许切换，第二位返回完整结果。"
  forbidden_bypasses: "禁止直接改库、预写结论、跳过权限和门禁或直接调内部函数替代入口。"
  fresh_state_probe: "新进程比对提交树、调用顺序和剩余预算，核对未重跑实现。"
  final_tree_evidence: "rv-1.md 记录最终 head、适用 base、树、命令、产物摘要和环境。相关输入改变须重新取证。"
  negative_control: "让唯一备用候选成为本轮修改者。"
  expected_fail: "拒绝自审并停下，不得扩大候选范围。"
- id: rv-2
  behavior: "执行器报告额度耗尽，或返回格式损坏的结果"
  expected: "耗尽者本轮不再调用，损坏结果不能授权修改或通过审核。"
  reviewer: "verifier"
  real_entry: "uv run kc run --repo-id demo --issue 1。分别返回明确限额、普通崩溃和缺少结论标记的响应，随后重启。"
  mock_boundary: "仅隔离托管网络和外部模型允许确定性替身。真实执行 kc、Git、SQLite、检查命令。"
  tier: "R3"
  test_layer: "e2e"
  required_for_acceptance: true
  critical_value_source: "候选调用日志、进程退出状态、原始结果标记与预算。"
  must_cross: "CLI → 真实交付节点 → 监督、校验或恢复策略 → Git 与运行记录 → 独立进程读回。分别返回明确限额、普通崩溃和缺少结论标记的响应，随后重启。"
  forbidden_bypasses: "禁止直接改库、预写结论、跳过权限和门禁或直接调内部函数替代入口。"
  fresh_state_probe: "核对重启前后调用账本及原预算，三种原因分别显示。"
  final_tree_evidence: "rv-2.md 记录最终 head、适用 base、树、命令、产物摘要和环境。相关输入改变须重新取证。"
  negative_control: "让普通失败日志含有引用的额度示例。"
  expected_fail: "不得把引用当成确证，不能误停所有候选。"
- id: rv-3
  behavior: "监督明确指出实现缺陷，随后又发生服务故障"
  expected: "有效缺陷继续保留，服务故障不触发新的代码修改。"
  reviewer: "verifier"
  real_entry: "uv run kc run --repo-id demo --issue 1。先返回有定位的阻断结论，下一次复核断连，再模拟接管。"
  mock_boundary: "仅隔离托管网络和外部模型允许确定性替身。真实执行 kc、Git、SQLite、检查命令。"
  tier: "R3"
  test_layer: "e2e"
  required_for_acceptance: true
  critical_value_source: "当前提交的缺陷编号、监督结果、执行者和实际写入记录。"
  must_cross: "CLI → 真实交付节点 → 监督、校验或恢复策略 → Git 与运行记录 → 独立进程读回。先返回有定位的阻断结论，下一次复核断连，再模拟接管。"
  forbidden_bypasses: "禁止直接改库、预写结论、跳过权限和门禁或直接调内部函数替代入口。"
  fresh_state_probe: "重启查看缺陷未被抹去，接管后无新增执行。"
  final_tree_evidence: "rv-3.md 记录最终 head、适用 base、树、命令、产物摘要和环境。相关输入改变须重新取证。"
  negative_control: "换成已过期提交上的通过结论。"
  expected_fail: "不得覆盖当前阻断或开启合并。"
```

### 7.7 Prototype And Validation Surface

No frontend impact。沿用当前命令与摘要渠道，无新增 Console 控件。

No interactive prototype file changes in this PRD.

## 8. Delivery Dependencies

- Depends on tasks/issues:
  - P0-BUG-20270102-220026-delivery-supervision-reconciliation
- Gate type: hard
- Sequence: via-main
- Notes: 等待上游合入后从更新的主线建分支，复验未知结果回交与接管。

## 9. Acceptance Checklist

### 9.1 人读呈递区（Human Review Surface）

主演示脚本　显示原提交 → 触发监督超时 → 查看审核者交接 → 对比没有合格候选时的停写。交付时附脱敏终端实录 demo-delivery.txt与可打开的材料。以下均为计划产物，当前尚未生成。

| 核对内容 | 证据 | 快速自检 |
|---|---|---|
| 监督服务超时，第二位获准审核者可用 | rv-1.md（交付时附实际记录） | 只恢复监督，保留已完成的实现，能看到换人的原因。 |

rv-2、rv-3 的自动对照由独立验证者核对。交付消息原样呈递本表。走 PR 时在同一证据评论记录最终 head/tree、命令、摘要、独立结论、CI 和限制，明确合并的验收含义。不得代填人工决定。

### 9.2 Acceptance Evidence Package

材料目录 `tasks/evidence/P0-FEAT-20270102-220026-supervisor-incident-routing/`。先列阻断与反例，再列决策对照和执行明细。计划、报告、原始证据清单和最终核对分开保存。缺失材料或环境均不得算通过。

### Human-Confirmed

- [ ] 对照 rv-1 核实决策 1。只在同一职责的获准候选中切换，保留总预算和独立审核要求。没有合适候选就说明原因并停下。
- [ ] 查看 §9.1 主演示和全部人审行，确认结果与限制。

### Architecture Acceptance

- [ ] 对照 §7.2 差异与依赖检查，确认沿用原执行权及既有边界。

### Dependency Acceptance

- [ ] 核对 §8 和实测基线，记录主线提交与适用上游。

### Behavior Acceptance

- [ ] FR-1 只恢复监督，保留已完成的实现，能看到换人的原因。（rv-1.md 及独立读回）
- [ ] FR-2 耗尽者本轮不再调用，损坏结果不能授权修改或通过审核。（rv-2.md 及独立读回）
- [ ] FR-3 有效缺陷继续保留，服务故障不触发新的代码修改。（rv-3.md 及独立读回）


### Documentation Acceptance

- [ ] 更新指南与导航，保留 `uv run mkdocs build --strict` 输出，核对回退步骤。

### Validation Acceptance

- [ ] 在 §7.6 真实入口执行三组正反场景，记录命令、退出码、独立回读和最终树，确认错误断言会失败。
- [ ] `just test`、`just lint --repo` 及相关专项通过，独立 verifier 复核通过。

### Delivery Readiness

- [ ] 对照最终树填写 Final Reconciliation，附 CI 与证据入口，按仓库规范归档，保留未确认的人工项。

## 10. Functional Requirements

- FR-1: 监督服务超时，第二位获准审核者可用。只恢复监督，保留已完成的实现，能看到换人的原因。（rv-1）
- FR-2: 执行器报告额度耗尽，或返回格式损坏的结果。耗尽者本轮不再调用，损坏结果不能授权修改或通过审核。（rv-2）
- FR-3: 监督明确指出实现缺陷，随后又发生服务故障。有效缺陷继续保留，服务故障不触发新的代码修改。（rv-3）

## 11. Non-Goals

不替业务负责人放宽条件，不改变其他仓库的调度授权，不引入独立的交付平台。

## 12. Risks And Follow-Ups

错误分类可能引发无限重试或自审。遇到不明冲突立即停写，禁用自动切换后保留诊断。

## 13. Decision Log

2027-01-02，需求方在对话中统一确认 §1 的行为与范围、§2 的推荐选项，授权实施、测试、提交并按门禁走 PR。该决定不代表 §9 的最终验收。

| Chosen（建议，待确认） | Rejected | Rationale |
|---|---|---|
| 只在同一职责的获准候选中切换，保留总预算和独立审核要求。没有合适候选就说明原因并停下。 | 每遇调用错误就重新开始实现 | 服务错误没有说明代码有缺陷，重复修改会使已有证据失效。 |

### Final Reconciliation

- Interpretation: 待对照 §1。
- Public behavior and contracts: 待实现后复核。
- Related PRD status: 待核对 §8。
- Requirements and risks: 待逐项比对。
- Reconciled differences: 待记录。
- Validation blocker: 未开始验证。
- Validation follow-up: 实施后执行 §7.6 并更新 §9。

## Change Log

### 建立需求与验收基线
- Type: doc
- Before: 监督服务超时后，维护者只看到修复未获授权。重新启动整个开发流程可能改坏已通过的代码。
- After: 标明失败发生在哪一步、依据是什么、还能尝试什么。只重做未取得可信结果的步骤。
- Reason: 服务错误没有说明代码有缺陷，重复修改会使已有证据失效。
- Impact: 覆盖交付监督和独立验证调用。保留审核独立性、原有修复上限和仓库授权。
- Review: 待需求方核对，尚未运行交付验证。
