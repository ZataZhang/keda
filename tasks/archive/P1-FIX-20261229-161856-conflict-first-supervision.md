# PRD: PR 监督冲突优先处理与自动恢复

> ✅ **交付前置**　无上游依赖。§8 Delivery Dependencies 是唯一事实源。

> 🧍 **验收状态**：待人工验收 — 执行侧已完成，保留 1 项 Human-Confirmed。

## Feature Overview (功能一览)

让监督器先解决阻止 PR 合并的分支冲突，并按新提交重新判断代码问题。维护者可以在原 Issue 中核对动作和次数。

# Part A · 人审层 (Review Layer)

## 1. Introduction & Goals
### Problem Statement
冲突任务被派给禁止合并基线的普通修复执行器。改动文件后即使测试通过，分支仍可能无法合并。
### Interpretation (解读回显)

|验证|场景|预期|
|---|---|---|
|RV-1|冲突与 CI 失败并存|先变基，再检查新提交|
|RV-2|只有落后|不主动变基|
|RV-3|对端并发推送或结果未知|不覆盖，不据此宣告成功|
|RV-4|阻塞后新提交已解冲突|safe 只接回监督，保留历史额度|

**我默默定了这些**

- 保留旧记录，变基与代码修复各自按提交去重，历史记录不改写。

**我理解为不做**

- 不自动合并业务 PR，不重置历史额度，不扩大普通修复执行器的 Git 权限。

### What The User Gets
无需人工反复要求执行器同步基线。只对已授权任务分支操作。
### Measurable Objectives
每个动作类别在同一提交至多一个请求，默认各两轮。查询不计轮次。

## 2. Human Review Map (介入与风险地图)
### 允许自动恢复的范围
维护者确认是否接受仅在新提交、绑定一致、冲突消失且未接管时重启监督。风险为对错误分支发起执行。
### 自动门禁
动作、锁、版本、远端及额度由回归验证。

## 3. Usage And Impact After Implementation
默认 safe 复核满足条件的阻塞。off 和 observe 不主动解除阻塞。
### Impact On Existing Behavior
保留人工接管、已有 CI 计数、普通修复的 Git 权限边界。

## 4. Requirement Shape
执行器选择、监督与自动恢复的行为修复，涉及外部 Git 写入。

## 5. Repository Context And Architecture Fit
core 负责动作与恢复策略，engine 适配持久节点，现有 Git 与平台客户端执行读写。

## 6. Recommendation
### Recommended Approach
保留原监督图，复用现有变基执行器、租约和等待节点。
### Proposed Solution Summary (实现机制)
平台提供可合并性和分支版本。Keda 同步、验证并推送，Agent 只修改代码。历史请求标记按实际动作计费。
### Alternatives Considered
放开普通修复执行器的推送权限会绕开租约。单纯增加重试仍可能重复执行错误动作。

# Part B · 执行层 (Execution Layer)

## 7. Implementation Guide
### 7.1 Core Logic
冲突优先于代码修复，等待远端回读后再继续。旧记录按已有动作保守处理。
### 7.2 Change Impact Tree
监督节点 → 返工意图与执行器 → 原 PR 检查。守护进程 → 锁内复核 → 原监督入口。
### 7.3 Executor Drift Guard
无新授权时不改目标分支、不跳过检查、不重置历史。
### 7.4 Flow Or Architecture Diagram
确认冲突 → 变基 → 验证与受保护推送 → 复核 → 监督。
### 7.5 Risk Classification Register
高风险为并发覆盖、误恢复和重复执行。分别验证租约、新提交和持久请求。
### 7.6 Realistic Validation Plan
见同名验证计划。以仓库测试、隔离 Git 远端和真实受阻任务的只读复核为证据，部署后核对实际接续。

```yaml
- id: rv-1
  behavior: "合并冲突与 CI 失败并存"
  expected: "先变基，原意图续跑只计一轮"
  reviewer: verifier
  real_entry: "uv run pytest --no-testmon -q tests/test_conflict_first_supervision.py tests/test_supervisor_ci_resume.py tests/test_pr_supervisor.py tests/test_github_client.py"
  mock_boundary: "隔离 Git 远端及临时 SQLite，平台、模型或工作树探针按各测试替换。生产只读探针另行记录。"
  tier: R2
  test_layer: integration
  required_for_acceptance: true
  critical_value_source: "事件、执行次数、持久节点和 Git 引用"
  must_cross: "监督判定 → 变基执行 → SQLite 等待与重启"
  forbidden_bypasses: "不能只看退出码或模拟预期断言。"
  fresh_state_probe: "检查执行历史和最终引用，核对先变基，原意图续跑只计一轮。"
  final_tree_evidence: "tasks/evidence/P1-FIX-20261229-161856-conflict-first-supervision/P1-FIX-20261229-161856-conflict-first-supervision.verification-report.md"
  negative_control: "重启时平台仍回报旧版本"
  expected_fail: "重复执行变基或重复扣减额度即失败。"
- id: rv-2
  behavior: "仅落后或代码故障"
  expected: "保留普通修复路径"
  reviewer: verifier
  real_entry: "uv run pytest --no-testmon -q tests/test_conflict_first_supervision.py tests/test_supervisor_ci_resume.py tests/test_pr_supervisor.py tests/test_github_client.py"
  mock_boundary: "隔离 Git 远端及临时 SQLite，平台、模型或工作树探针按各测试替换。生产只读探针另行记录。"
  tier: R2
  test_layer: integration
  required_for_acceptance: true
  critical_value_source: "事件、执行次数、持久节点和 Git 引用"
  must_cross: "监督判定 → 修复执行器 → 调用记录"
  forbidden_bypasses: "不能只看退出码或模拟预期断言。"
  fresh_state_probe: "检查执行历史和最终引用，核对保留普通修复路径。"
  final_tree_evidence: "tasks/evidence/P1-FIX-20261229-161856-conflict-first-supervision/P1-FIX-20261229-161856-conflict-first-supervision.verification-report.md"
  negative_control: "只改为分支落后"
  expected_fail: "未确认冲突却强制改写分支即失败。"
- id: rv-3
  behavior: "并发推送或远端状态未知"
  expected: "拒绝覆盖，未确认时只等待"
  reviewer: verifier
  real_entry: "uv run pytest --no-testmon -q tests/test_conflict_first_supervision.py tests/test_supervisor_ci_resume.py tests/test_pr_supervisor.py tests/test_github_client.py"
  mock_boundary: "隔离 Git 远端及临时 SQLite，平台、模型或工作树探针按各测试替换。生产只读探针另行记录。"
  tier: R2
  test_layer: integration
  required_for_acceptance: true
  critical_value_source: "事件、执行次数、持久节点和 Git 引用"
  must_cross: "真实 Git 变基 → 租约推送 → 远端引用回读"
  forbidden_bypasses: "不能只看退出码或模拟预期断言。"
  fresh_state_probe: "检查执行历史和最终引用，核对拒绝覆盖，未确认时只等待。"
  final_tree_evidence: "tasks/evidence/P1-FIX-20261229-161856-conflict-first-supervision/P1-FIX-20261229-161856-conflict-first-supervision.verification-report.md"
  negative_control: "推送前另行更新远端引用"
  expected_fail: "覆盖并发提交或错误声明完成即失败。"
- id: rv-4
  behavior: "阻塞后出现已解除冲突的新提交"
  expected: "仅符合条件时接回监督"
  reviewer: verifier
  real_entry: "uv run pytest --no-testmon -q tests/test_conflict_first_supervision.py tests/test_supervisor_ci_resume.py tests/test_pr_supervisor.py tests/test_github_client.py"
  mock_boundary: "隔离 Git 远端及临时 SQLite，平台、模型或工作树探针按各测试替换。生产只读探针另行记录。"
  tier: R2
  test_layer: integration
  required_for_acceptance: true
  critical_value_source: "事件、执行次数、持久节点和 Git 引用"
  must_cross: "原工作流历史 → 锁内复核 → 同一 PR 新一轮监督"
  forbidden_bypasses: "不能只看退出码或模拟预期断言。"
  fresh_state_probe: "检查执行历史和最终引用，核对仅符合条件时接回监督。"
  final_tree_evidence: "tasks/evidence/P1-FIX-20261229-161856-conflict-first-supervision/P1-FIX-20261229-161856-conflict-first-supervision.verification-report.md"
  negative_control: "人工接管或更换 PR 编号"
  expected_fail: "接管后仍触发新监督即失败。"
```

### 7.9 External Validation
私有任务标识与日志留在本地，外部交付仅记录脱敏结果。

## 8. Delivery Dependencies
依赖已有 Git、平台 API、工作流与执行槽，无新服务。

## 9. Acceptance Checklist
### 9.1 人读呈递区（Human Review Surface）
主演示脚本
1. 在冲突 PR 上查看 Issue 的返工动作，确认变基优先。
2. 比较推送前后的提交与检查状态，确认只认新版本。
3. 在阻塞后提交已解决冲突的版本，查看是否接回监督。

### 9.2 Acceptance Evidence Package
运行 `uv run pytest --no-testmon -q tests/test_conflict_first_supervision.py`，核对对应证据报告。
### Human-Confirmed
- [ ] 复核 §9.1 的恢复范围与权限边界，确认可以接受默认 safe 条件。
### Architecture Acceptance
- [x] 复用变基、监督锁与调度，无独立执行通道。
### Dependency Acceptance
- [x] 无新增服务依赖。
### Behavior Acceptance
- [x] RV-1 冲突优先、独立预算、续跑不重复扣费。
- [x] RV-2 普通代码问题保持原路径。
- [x] RV-3 推送有保护，未知等待，未解决时不报告成功。
- [x] RV-4 人工接管或版本不符不唤醒，仅新版本已解除冲突时接续。
### Documentation Acceptance
- [x] 指南解释配置与恢复条件。
### Validation Acceptance
- [x] 独立核对回归与 Git 证据。
### Delivery Readiness
- [x] 本地检查通过，记录实际验证边界。

## 10. Functional Requirements
- FR-1: 合并冲突与 CI 失败并存时，先变基，原意图续跑只计一轮。
- FR-2: 仅落后或代码故障时，保留普通修复路径。
- FR-3: 并发推送或远端状态未知时，拒绝覆盖，未确认时只等待。
- FR-4: 阻塞后出现已解除冲突的新提交时，仅符合条件时接回监督。

## 11. Non-Goals
不自动合并业务 PR，不发布版本。
## 12. Risks And Follow-Ups
外部平台迟延时等待。无法验证分支身份时由维护者处理。
## 13. Decision Log
优先使用原流程以缩小维护范围。
### Final Reconciliation
- Interpretation: confirmed — 已确认冲突先变基，普通修复只处理新版本仍存在的问题。
- Public behavior and contracts: confirmed — 新增 max_rebase_rounds，默认两轮，原有修复额度沿用。只有 safe 可接回已解除冲突的阻塞。
- Related PRD status: confirmed — 本单独立归档，未代替维护者验收，未改变其他需求状态。
- Requirements and risks: confirmed — 独立验证覆盖真实 Git 租约、持久化接续、平台替身和负控，真实任务另经平台只读核对。
- Reconciled differences: confirmed — 开放 PR 列表缺少可合并性字段时补读同一版本详情，等待回读需持久化并显示为等待。部署后跟踪接续，不承诺后续 CI 或人工审核结果。
## Change Log
2026-12-29 按会话确认的范围建单。
