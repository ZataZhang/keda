# PRD: 让需求交付在反复审查后持续推进并可核对成效

> ✅ **交付前置**：无，见 §8。
>
> 🛠️ **验收状态**：实施中，待独立验证。

## Feature Overview (功能一览)

**现在**　任务多轮返工后可能只剩一条过时原因，巡检成功和重复认领还会扭曲交付统计。

**改动**　集中反馈、按进展恢复、保护工作树、用独立需求衡量结果。

**范围**　既有本地运行器、工作流、失败摘要及离线报告。

- FR-1　首次核实发现多个关联缺口
- FR-2　连续复查同一问题或发现新问题
- FR-3　追加尝试失败，原诊断已过期
- FR-4　复用交付工作树，文档导航新增正常条目，或前置任务已入主线
- FR-5　同一需求多次认领失败，另有巡检成功

# Part A · 人审层 (Review Layer)

## 1. Introduction & Goals

### Problem Statement

维护者无法区分新发现、无效重试和框架阻塞，重复投入后仍需人工接管。

### Interpretation (解读回显)

下表逐行对应 §7.6，修正任一格即修正验收预期。

| 验证方式 | 输入 / 操作 | 期望观察到的结果 |
|---|---|---|
| 🤖 自动验证 | 首次核实发现多个关联缺口 | 执行器一次收到多项带定位的反馈，仍需独立完整验收。 |
| 🤖 自动验证 | 连续复查同一问题或发现新问题 | 诊断能对比跨轮证据，重复无进展时改变策略或停止，真实进展受总预算约束。 |
| 🤖 自动验证 | 追加尝试失败，原诊断已过期 | 最终摘要优先体现最新核实结果，未知时明确留空，不沿用旧目标。 |
| 🤖 自动验证 | 复用交付工作树，文档导航新增正常条目，或前置任务已入主线 | 仅安全增量可续跑，干净的串行依赖分支吸收主线，冲突或租约丢失保留现场。 |
| 🤖 自动验证 | 同一需求多次认领失败，另有巡检成功 | 按仓库和需求去重，分别报告交付、接管、成本、消除、重复和框架阻塞，缺数据标为未知。 |

**我默默定了这些**

- 实现复查使用有界列表，缺口消失不代表修复。保留总预算、权限边界和独立验收。
- 保留发布提交的祖先关系。统计先用本地只读报告，缺失字段不折算为零。

**我理解为不做**

- 不代替业务仓库解决具体缺陷。
- 不修改生产历史或授权自动合并。

- [ ] 我确认上述行为和范围。

### What The User Gets

同一问题只换说法、连续三轮没有实现差异时，明确记录策略已耗尽或为何在授权范围内换人。反例中五轮发现五个不同缺陷，只要有新证据且预算允许就继续。

维护者能看到最近一次有效核实，执行器能集中修复问题。

### Measurable Objectives

五组反例均可重放。跟踪每个合格交付的投入和人工接管，真实改善需要后续同口径样本。



## 2. Human Review Map (介入与风险地图)

### 决策 1 · 保持验收底线

请确认是否保留独立验收？

- [ ] 保持原预算和独立验收。

**验收**　关联缺口集中反馈，未通过前不可交付。

需求歧义和权限缺口交给负责人，执行器无权放宽验收。自动核对见 §7.6。

## 3. Usage And Impact After Implementation

按原方式启动任务和查看失败记录。维护者按指南运行离线统计。旧单条反馈仍可读取。

## 4. Requirement Shape

跨节点行为与可靠性改进，无新增可视交互。

# Part B · 执行器层 (Build Layer)

## 5. Repository Context And Architecture Fit

复用 PrdClaim、DiagnosisChain、PublishedMaterials 和 SQLite 节点记录。保持四层方向。frontend-public 使用 Next.js 和 pnpm dev，沿用现有摘要展示，无需新增页面。待办失败证据摘录、历史题库、验证者修复分别覆盖日志、评测及终验，均可独立进行。归档的恢复预算约束继续生效。

## 6. Recommendation

### Recommended Approach

在原节点传递结构化线索并记录有限事实。按实际资源决定是否继续。

### Alternatives Considered

无条件放宽预算会增加重复成本。另建审核节点会重复读库和模型调用。

## 7. Implementation Guide

### 7.1 Core Logic

将提交与未提交差异、失败断言、已解决和新增的稳定缺口、实际执行结果一起对照。仅改变措辞、时间戳和排序不算进展。只读调查若排除了根因，可以算进展。不能以三轮或五轮硬编码停止。耗尽原策略后由既有决策路径选择不同办法、获准人选或停止；换人前复查所有权，沿用同一工作树、总预算和独立验收。没有替代候选时明示停止依据。监督服务异常交故障分类路径，不计作代码缺陷。

按 §10 实施。触及工作树前验证归属与租约，历史反馈不得授权交付。

### 7.2 Change Impact Tree

- 工作流模板 → 核实、诊断、交接与摘要
- 准备工作树 → 发布材料、主线与冲突
- SQLite → 离线指标与文档

### 7.3 Executor Drift Guard

禁止按工单、仓库、失败文案路由。保持人审和最终门禁。

### 7.4 Flow Or Architecture Diagram

准备 → 实现 → 核实 → 有界返工或验收 → 结果对账。

### 7.5 Risk Classification Register

高风险为错误覆盖任务和误放行，中风险为重复计数。未知状态保留证据并停止危险写入。

### 7.6 Realistic Validation Plan

使用隔离工作树、本地远端和 SQLite，模型与远端服务可用确定性替身。另跑只读历史统计。

```yaml
- id: rv-1
  behavior: "首次核实发现多个关联缺口"
  expected: "执行器一次收到多项带定位的反馈，仍需独立完整验收。"
  reviewer: verifier
  real_entry: "uv run kc run --repo-id demo --issue 1，任务分支同时缺少两个入口"
  mock_boundary: "仅外部模型及 GitHub 可替代，使用真实 Git 或 SQLite。"
  tier: R3
  test_layer: e2e
  required_for_acceptance: true
  critical_value_source: "实际节点记录、分支对象或报告输出。"
  must_cross: "任务分支同时缺少两个入口 → 生产入口 → 核对结果"
  forbidden_bypasses: "禁止预写通过结果或修改验收条件。"
  fresh_state_probe: "独立进程读回工作树及 SQLite，核对执行前后差异。"
  final_tree_evidence: "rv-1.md 保留最终树版本、命令和脱敏事实。"
  negative_control: "伪造通过路径"
  expected_fail: "不得据此宣称合格交付或自动扩大授权。"
- id: rv-2
  behavior: "连续复查同一问题或发现新问题"
  expected: "诊断能对比跨轮证据，重复无进展时改变策略或停止，真实进展受总预算约束。"
  reviewer: verifier
  real_entry: "uv run kc run --repo-id demo --issue 1，分别重放三轮无变化、五轮逐项修复和中途被接管，记录每次选择的依据"
  mock_boundary: "仅外部模型及 GitHub 可替代，使用真实 Git 或 SQLite。"
  tier: R3
  test_layer: e2e
  required_for_acceptance: true
  critical_value_source: "各轮工作树差异、独立命令退出码、缺口集合及候选调用轨迹。"
  must_cross: "分别重放三轮无变化、五轮逐项修复和中途被接管，记录每次选择的依据 → 生产入口 → 核对结果"
  forbidden_bypasses: "禁止预写通过结果或修改验收条件。"
  fresh_state_probe: "独立进程读回工作树及 SQLite，比对每轮有效差异、换人前后剩余额度及原执行者最后写入。"
  final_tree_evidence: "rv-2.md 保留最终树版本、命令和脱敏事实。"
  negative_control: "只改日志措辞并换人，另组保持同一错误文字但减少失败断言。"
  expected_fail: "重置预算、无改变仍重复派发、提前停止进展组或接管后继续写入均失败。"
- id: rv-3
  behavior: "追加尝试失败，原诊断已过期"
  expected: "最终摘要优先体现最新核实结果，未知时明确留空，不沿用旧目标。"
  reviewer: verifier
  real_entry: "uv run kc run --repo-id demo --issue 1，设置一次追加机会再变更缺口"
  mock_boundary: "仅外部模型及 GitHub 可替代，使用真实 Git 或 SQLite。"
  tier: R3
  test_layer: e2e
  required_for_acceptance: true
  critical_value_source: "实际节点记录、分支对象或报告输出。"
  must_cross: "设置一次追加机会再变更缺口 → 生产入口 → 核对结果"
  forbidden_bypasses: "禁止预写通过结果或修改验收条件。"
  fresh_state_probe: "独立进程读回工作树及 SQLite，核对执行前后差异。"
  final_tree_evidence: "rv-3.md 保留最终树版本、命令和脱敏事实。"
  negative_control: "移除本轮证据"
  expected_fail: "不得据此宣称合格交付或自动扩大授权。"
- id: rv-4
  behavior: "复用交付工作树，文档导航新增正常条目，或前置任务已入主线"
  expected: "仅安全增量可续跑，干净的串行依赖分支吸收主线，冲突或租约丢失保留现场。"
  reviewer: verifier
  real_entry: "uv run kc run --repo-id demo --issue 1，真实临时 Git 远端与任务分支"
  mock_boundary: "仅外部模型及 GitHub 可替代，使用真实 Git 或 SQLite。"
  tier: R3
  test_layer: e2e
  required_for_acceptance: true
  critical_value_source: "实际节点记录、分支对象或报告输出。"
  must_cross: "真实临时 Git 远端与任务分支 → 生产入口 → 核对结果"
  forbidden_bypasses: "禁止预写通过结果或修改验收条件。"
  fresh_state_probe: "独立进程读回工作树及 SQLite，核对执行前后差异。"
  final_tree_evidence: "rv-4.md 保留最终树版本、命令和脱敏事实。"
  negative_control: "修改已发布正文或制造冲突"
  expected_fail: "不得据此宣称合格交付或自动扩大授权。"
- id: rv-5
  behavior: "同一需求多次认领失败，另有巡检成功"
  expected: "按仓库和需求去重，分别报告交付、接管、成本、消除、重复和框架阻塞，缺数据标为未知。"
  reviewer: verifier
  real_entry: "uv run python -m scripts.diagnostics.prd_delivery_metrics --db fixture.db，独立 SQLite 文件含两类任务"
  mock_boundary: "仅外部模型及 GitHub 可替代，使用真实 Git 或 SQLite。"
  tier: R3
  test_layer: e2e
  required_for_acceptance: true
  critical_value_source: "实际节点记录、分支对象或报告输出。"
  must_cross: "独立 SQLite 文件含两类任务 → 生产入口 → 核对结果"
  forbidden_bypasses: "禁止预写通过结果或修改验收条件。"
  fresh_state_probe: "独立进程读回工作树及 SQLite，核对执行前后差异。"
  final_tree_evidence: "rv-5.md 保留最终树版本、命令和脱敏事实。"
  negative_control: "删除费用和接管证据"
  expected_fail: "不得据此宣称合格交付或自动扩大授权。"
```

## 8. Delivery Dependencies

- Depends on tasks/issues:
  - none
- Gate type: none
- Sequence: via-main
- Notes: 已有交付与恢复节点可复用。

## 9. Acceptance Checklist

### 9.1 人读呈递区（Human Review Surface）

无新增 UI。核对历史统计、最新失败摘要和冲突后工作树状态。

### 9.2 Acceptance Evidence Package

证据放在 tasks/evidence/P0-FEAT-20261230-094253-prd-convergence/，含验证计划、实际结果与未验证边界。

### Human-Confirmed

- [ ] 维护者接受真实运行结果。

### Architecture Acceptance

- [ ] 复用既有节点和权限机制。

### Dependency Acceptance

- [ ] 无额外依赖。

### Behavior Acceptance

- [ ] FR-2（rv-2.md）并排给出无变化、实际修复与接管三组轨迹，换人不重置额度，真实进展未被次数截断。

- [ ] FR-1 执行器一次收到多项带定位的反馈，仍需独立完整验收。（rv-1）
- [ ] FR-2 诊断能对比跨轮证据，重复无进展时改变策略或停止，真实进展受总预算约束。（rv-2）
- [ ] FR-3 最终摘要优先体现最新核实结果，未知时明确留空，不沿用旧目标。（rv-3）
- [ ] FR-4 仅安全增量可续跑，干净的串行依赖分支吸收主线，冲突或租约丢失保留现场。（rv-4）
- [ ] FR-5 按仓库和需求去重，分别报告交付、接管、成本、消除、重复和框架阻塞，缺数据标为未知。（rv-5）

### Documentation Acceptance

- [ ] 指南说明口径、边界和使用方法。

### Validation Acceptance

- [ ] 对照验证与反例通过。

### Delivery Readiness

- [ ] 独立验证完成后核对交付。

## 10. Functional Requirements

- FR-1: 执行器一次收到多项带定位的反馈，仍需独立完整验收。（rv-1）
- FR-2: 诊断能对比跨轮证据，重复无进展时改变策略或停止，真实进展受总预算约束。（rv-2）
- FR-3: 最终摘要优先体现最新核实结果，未知时明确留空，不沿用旧目标。（rv-3）
- FR-4: 仅安全增量可续跑，干净的串行依赖分支吸收主线，冲突或租约丢失保留现场。（rv-4）
- FR-5: 按仓库和需求去重，分别报告交付、接管、成本、消除、重复和框架阻塞，缺数据标为未知。（rv-5）

## 11. Non-Goals

不发布或重试线上任务，不修改业务仓库。

## 12. Risks And Follow-Ups

历史信息不全，后续比较同来源、同预算和同验收标准的真实需求。

## 13. Decision Log

2027-01-02，需求方在对话中统一确认 §1 的行为与范围、§2 的推荐选项，授权实施、测试、提交并按门禁走 PR。该决定不代表 §9 的最终验收。

沿用原诊断图与硬上限，冻结定义兼容旧协议。

### Final Reconciliation

- Interpretation: 已确认总体方向。
- Public behavior and contracts: 待验证。
- Related PRD status: 独立实施。
- Requirements and risks: 待验证。
- Reconciled differences: 待核对。

## Change Log

### 创建需求交付改进计划
- Type: doc
- Before: 逐个反馈，难以核对最新进展。
- After: 将五组交付行为纳入验收。
- Reason: 减少人工接管。
- Impact: 本地交付流程与统计。
- Review: 待验证。

### 区分原地重复、实际进展和换人
- Type: doc
- Before: 已有验收未明确覆盖跨执行器交接的对照组。
- After: 同一问题只换说法、连续三轮没有实现差异时，明确记录策略已耗尽或为何在授权范围内换人。反例中五轮发现五个不同缺陷，只要有新证据且预算允许就继续。
- Reason: 减少重复尝试，避免把换人当成重新开始。
- Impact: 补充现有场景，不调整原任务的次数、权限、依赖或人审结论。
- Review: 待需求方核对，尚未运行交付验证。
