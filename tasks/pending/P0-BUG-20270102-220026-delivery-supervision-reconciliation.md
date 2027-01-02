# PRD: 监督中断后核对父子任务，只接续尚未完成的步骤

> ✅ **交付前置**：无硬依赖，可独立开工。以 §8 Delivery Dependencies 为准。
>
> ⬜ **验收状态**：未开工。以 §9 Acceptance Checklist 为准。
>
> Part A 供维护者核对，Part B 供执行与验证。

## Feature Overview (功能一览)

**现在**　监督进程退出后，交付任务仍在等结果。维护者手动取消旧记录时，很难判断是否已有其他人接手。

**改动**　先查明谁仍在执行、远端已经做了什么，再把确定的结果交还给等待中的交付任务。

**范围**　仅处理同一次交付关联的监督。保留现场，不抢占执行中的任务。

- FR-1　监督已完成，结果送回前父进程退出
- FR-2　旧执行失联，另一台机器已经接管
- FR-3　合并已受理，但本地没有收到回执

# Part A · 人审层 (Review Layer)

## 1. Introduction & Goals

### Problem Statement

监督进程退出后，交付任务仍在等结果。维护者手动取消旧记录时，很难判断是否已有其他人接手。

### Interpretation (解读回显)

| 验证方式 | 输入 / 操作 | 期望观察到的结果 |
|---|---|---|
| 👀 人审 + 自动验证 | 监督已完成，结果送回前父进程退出 | 重启后只补一次结果，原审核和合并条件仍然生效。 |
| 🤖 自动验证 | 旧执行失联，另一台机器已经接管 | 旧执行者停止写入，接手者的分支和修改保持不变。 |
| 🤖 自动验证 | 合并已受理，但本地没有收到回执 | 核实已合并后只收尾，查不到结果时保持待核对。 |

**我默默定了这些**

- 只在原执行已停、归属可证、结果明确且仓库已启用安全恢复时接续。
- 状态不明时保留原始记录，说明还缺哪项依据。

**我理解为不做**

- 不重建整条流水线，不取消其他人的执行。
- 不自动批准验收、修改仓库保护或发布生产版本。

- [ ] 我确认以上解读、范围与行为样例。

### What The User Gets

先查明谁仍在执行、远端已经做了什么，再把确定的结果交还给等待中的交付任务。

### Measurable Objectives

重复扫描三次，父任务最多消费一次同一结果。已有执行者时新增派发与远端写入均为零。

## 2. Human Review Map (介入与风险地图)

### 决策 1 · 什么情况下允许无人值守接续？

已完成的监督能直接交回结果，重复运行既花费时间，也可能重复写入。请确认是否采用下方推荐方案？备选做法是一律要求维护者手动恢复。

- [ ] 同意推荐方案。只在原执行已停、归属可证、结果明确且仓库已启用安全恢复时接续。

**验收**　重启后只补一次结果，原审核和合并条件仍然生效。其余异常和权限边界由执行者自动核对，最后集中展示。

## 3. Usage And Impact After Implementation

维护者照常启动守护进程。恢复记录会说明取用了哪次监督结果、剩下哪一步、为何暂停。只观察模式给出建议，不写入或派发。

## 4. Requirement Shape

仅处理同一次交付关联的监督。保留现场，不抢占执行中的任务。以本批实际故障的脱敏回放衡量效果，避免以提前停止冒充成本改善。

# Part B · 执行器层 (Build Layer)

## 5. Repository Context And Architecture Fit

交付层 delivery_supervision.py 已验证父子关系并处理等待时间，其他非终态会抛 WorkflowOutcomeUnknownError。结合历史上监督已退出而父任务仍需核对的案例，先用最新主线重放。对照已归档 issue-recovery-plan、resume-fenced-daemon-claims、daemon-bounded-recovery，沿用认领、停写与重启预算。

基线为 809429f9。先确认故障在当前主线的表现，能由既有路径处理的场景只补回归。保持 API → Core → Engines → Infrastructure 的依赖方向，外部调用经既有端口。只使用本地登记与授权，不新增云服务。

## 6. Recommendation

**Recommended Approach**　只在原执行已停、归属可证、结果明确且仓库已启用安全恢复时接续。

**Alternatives Considered**　一律要求维护者手动恢复。已完成的监督能直接交回结果，重复运行既花费时间，也可能重复写入。

## 7. Implementation Guide

### 7.1 Core Logic

以仓库、Issue、父 run、子 run、节点尝试、PR 和 head 交叉定位。先读本地执行、租约和工作树，再按需读 PR、合入提交与检查。PID 消失只是线索。有效等待保留截止时间，未知结果不得推断成功。子任务成功只推进父级下一门禁，失败或取消按原语义传播。已合入且来源吻合时只做既有收尾，不补造审核。

复用现有所有者条件更新和持久检查点。写前重读代次与 head，竞争失败者退出。无主且已到安全恢复点时，按原策略重新认领。外部写入已发但回执丢失时先查远端，无法排除在途请求则停在需核对。禁止仅靠清除标签或取消父任务解锁。

No data model changes in this PRD. 使用现有记录和证据文件，缺少字段时采用保守路径。

### 7.2 Change Impact Tree

```text
.
├── src/backend/core/use_cases/delivery_supervision.py [修改] 【总结】区分有效等待、可消费终态和归属不明
├── src/backend/core/use_cases/agent_runner_reconcile.py [修改] 【总结】沿用活跃执行者保护并交还已知结果
├── src/backend/core/use_cases/issue_recovery.py [修改] 【总结】将核实依据和下一安全步骤写入已有恢复计划
├── tests/test_agent_runner_reconcile.py [修改] 【总结】覆盖重启、竞争与丢失回执
└── docs/guides/agent-runner.md [修改] 【总结】补充操作入口、停止原因与回退办法，同步 mkdocs.yml
```

### 7.3 Executor Drift Guard

从根目录运行 `rg -n 'WorkflowOutcomeUnknownError|supervision_run_id|reconcile_stale_attempts' src tests frontend-public`，核对调用者、并行入口及历史兼容路径。文件移动时按职责定位。不得按示例编号或错误全文硬编码。命令面变化同步随包技能和指南。禁止扩大已配置的权限、预算和复核轮数。

### 7.4 Flow Or Architecture Diagram

```mermaid
flowchart LR
    A["等待中的交付"] --> B["核对归属和远端"] --> C["可确定结果"] --> D["消费一次或保留等待"]
    B -->|证据不足| E["保留现场并说明缺项"]
```

### 7.5 Risk Classification Register

FR-1 至 FR-3 均为 R3，误判会使未验证的任务继续或产生重复操作。决策 1 对应 rv-1，其余条目由独立验证者核对。不改变既有人工确认要求。

### 7.6 Realistic Validation Plan

从最终工作树根目录执行。先按仓库指南在隔离 HOME 中登记 demo 与对照仓库，使用临时数据库、合成账号、真实工作树、本地 bare 远端与工单 1，隔离日常配置。只在测试边界控制时钟、托管服务与模型响应，不能在产品内增加故障开关。另用获准的测试仓库复核涉及托管写入或权限的真实回读，缺授权则记阻塞，不拿模拟结果代签。每项分别从干净现场正反运行，故障组须能让错误的成功断言变红。

```yaml
- id: rv-1
  behavior: "监督已完成，结果送回前父进程退出"
  expected: "重启后只补一次结果，原审核和合并条件仍然生效。"
  reviewer: "human"
  real_entry: "uv run kc daemon --repo-id demo --interval 1。在子任务真正结束后、父任务记录前停止隔离父进程，重启并扫描三轮。"
  mock_boundary: "仅隔离托管网络和外部模型允许确定性替身。真实执行 kc、Git、SQLite、检查命令。"
  tier: "R3"
  test_layer: "e2e"
  required_for_acceptance: true
  presentation: "rv-1.md，核对操作前后和反例。查看脱敏终端记录及独立读回结果。"
  critical_value_source: "子运行终态、父检查点与同一 PR 的 head。"
  must_cross: "CLI → 真实交付节点 → 监督、校验或恢复策略 → Git 与运行记录 → 独立进程读回。在子任务真正结束后、父任务记录前停止隔离父进程，重启并扫描三轮。"
  forbidden_bypasses: "禁止直接改库、预写结论、跳过权限和门禁或直接调内部函数替代入口。"
  fresh_state_probe: "新进程查两条运行记录和外部调用账本，监督执行一次，父级推进一次。"
  final_tree_evidence: "rv-1.md 记录最终 head、适用 base、树、命令、产物摘要和环境。相关输入改变须重新取证。"
  negative_control: "在重启前由另一客户端推送新提交。"
  expected_fail: "旧结果不得推进新版本，推进次数为零。"
- id: rv-2
  behavior: "旧执行失联，另一台机器已经接管"
  expected: "旧执行者停止写入，接手者的分支和修改保持不变。"
  reviewer: "verifier"
  real_entry: "uv run kc daemon --repo-id demo --interval 1。暂停原进程至租期届满，第二个独立客户端接管，再恢复旧进程。"
  mock_boundary: "仅隔离托管网络和外部模型允许确定性替身。真实执行 kc、Git、SQLite、检查命令。"
  tier: "R3"
  test_layer: "e2e"
  required_for_acceptance: true
  critical_value_source: "两台客户端的实际认领代次、工作树差异和租约。"
  must_cross: "CLI → 真实交付节点 → 监督、校验或恢复策略 → Git 与运行记录 → 独立进程读回。暂停原进程至租期届满，第二个独立客户端接管，再恢复旧进程。"
  forbidden_bypasses: "禁止直接改库、预写结论、跳过权限和门禁或直接调内部函数替代入口。"
  fresh_state_probe: "独立 Git 读回分支和未提交文件，核对旧代次写请求为零。"
  final_tree_evidence: "rv-2.md 记录最终 head、适用 base、树、命令、产物摘要和环境。相关输入改变须重新取证。"
  negative_control: "对照组令接手者退出且租期届满，保留安全检查点。"
  expected_fail: "可恢复组应只接续一次，始终拒绝的实现会失败。"
- id: rv-3
  behavior: "合并已受理，但本地没有收到回执"
  expected: "核实已合并后只收尾，查不到结果时保持待核对。"
  reviewer: "verifier"
  real_entry: "uv run kc daemon --repo-id demo --interval 1。让隔离托管端在真实 bare 合入后断开，重启并对比只观察模式。"
  mock_boundary: "仅隔离托管网络和外部模型允许确定性替身。真实执行 kc、Git、SQLite、检查命令。"
  tier: "R3"
  test_layer: "e2e"
  required_for_acceptance: true
  critical_value_source: "提交父子关系、PR 归属、远端合入记录与调用次数。"
  must_cross: "CLI → 真实交付节点 → 监督、校验或恢复策略 → Git 与运行记录 → 独立进程读回。让隔离托管端在真实 bare 合入后断开，重启并对比只观察模式。"
  forbidden_bypasses: "禁止直接改库、预写结论、跳过权限和门禁或直接调内部函数替代入口。"
  fresh_state_probe: "从独立克隆核对合入提交，重启后无第二次合并请求。"
  final_tree_evidence: "rv-3.md 记录最终 head、适用 base、树、命令、产物摘要和环境。相关输入改变须重新取证。"
  negative_control: "隐藏远端结果并返回查询超时。"
  expected_fail: "不得标记成功、释放依赖或重发合并。"
```

### 7.7 Prototype And Validation Surface

No frontend impact。沿用当前命令与摘要渠道，无新增 Console 控件。

No interactive prototype file changes in this PRD.

## 8. Delivery Dependencies

- Depends on tasks/issues:
  - none
- Gate type: none
- Sequence: via-main
- Notes: 本项独立，从最新主线建分支。

## 9. Acceptance Checklist

### 9.1 人读呈递区（Human Review Surface）

主演示脚本　启动已有交付 → 中断父进程 → 重启并核对推进次数 → 对比有人接管时的结果。交付时附脱敏终端实录 demo-delivery.txt与可打开的材料。以下均为计划产物，当前尚未生成。

| 核对内容 | 证据 | 快速自检 |
|---|---|---|
| 监督已完成，结果送回前父进程退出 | rv-1.md（交付时附实际记录） | 重启后只补一次结果，原审核和合并条件仍然生效。 |

rv-2、rv-3 的自动对照由独立验证者核对。交付消息原样呈递本表。走 PR 时在同一证据评论记录最终 head/tree、命令、摘要、独立结论、CI 和限制，明确合并的验收含义。不得代填人工决定。

### 9.2 Acceptance Evidence Package

材料目录 `tasks/evidence/P0-BUG-20270102-220026-delivery-supervision-reconciliation/`。先列阻断与反例，再列决策对照和执行明细。计划、报告、原始证据清单和最终核对分开保存。缺失材料或环境均不得算通过。

### Human-Confirmed

- [ ] 对照 rv-1 核实决策 1。只在原执行已停、归属可证、结果明确且仓库已启用安全恢复时接续。
- [ ] 查看 §9.1 主演示和全部人审行，确认结果与限制。

### Architecture Acceptance

- [ ] 对照 §7.2 差异与依赖检查，确认沿用原执行权及既有边界。

### Dependency Acceptance

- [ ] 核对 §8 和实测基线，记录主线提交与适用上游。

### Behavior Acceptance

- [ ] FR-1 重启后只补一次结果，原审核和合并条件仍然生效。（rv-1.md 及独立读回）
- [ ] FR-2 旧执行者停止写入，接手者的分支和修改保持不变。（rv-2.md 及独立读回）
- [ ] FR-3 核实已合并后只收尾，查不到结果时保持待核对。（rv-3.md 及独立读回）


### Documentation Acceptance

- [ ] 更新指南与导航，保留 `uv run mkdocs build --strict` 输出，核对回退步骤。

### Validation Acceptance

- [ ] 在 §7.6 真实入口执行三组正反场景，记录命令、退出码、独立回读和最终树，确认错误断言会失败。
- [ ] `just test`、`just lint --repo` 及相关专项通过，独立 verifier 复核通过。

### Delivery Readiness

- [ ] 对照最终树填写 Final Reconciliation，附 CI 与证据入口，按仓库规范归档，保留未确认的人工项。

## 10. Functional Requirements

- FR-1: 监督已完成，结果送回前父进程退出。重启后只补一次结果，原审核和合并条件仍然生效。（rv-1）
- FR-2: 旧执行失联，另一台机器已经接管。旧执行者停止写入，接手者的分支和修改保持不变。（rv-2）
- FR-3: 合并已受理，但本地没有收到回执。核实已合并后只收尾，查不到结果时保持待核对。（rv-3）

## 11. Non-Goals

不替业务负责人放宽条件，不改变其他仓库的调度授权，不引入独立的交付平台。

## 12. Risks And Follow-Ups

误将退出当作成功会跳过审核。任何归属冲突均停写，保留原始记录。回退到 observe 并继续人工核对。

## 13. Decision Log

2027-01-02，需求方在对话中统一确认 §1 的行为与范围、§2 的推荐选项，授权实施、测试、提交并按门禁走 PR。该决定不代表 §9 的最终验收。

| Chosen（建议，待确认） | Rejected | Rationale |
|---|---|---|
| 只在原执行已停、归属可证、结果明确且仓库已启用安全恢复时接续。 | 一律要求维护者手动恢复 | 已完成的监督能直接交回结果，重复运行既花费时间，也可能重复写入。 |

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
- Before: 监督进程退出后，交付任务仍在等结果。维护者手动取消旧记录时，很难判断是否已有其他人接手。
- After: 先查明谁仍在执行、远端已经做了什么，再把确定的结果交还给等待中的交付任务。
- Reason: 已完成的监督能直接交回结果，重复运行既花费时间，也可能重复写入。
- Impact: 仅处理同一次交付关联的监督。保留现场，不抢占执行中的任务。
- Review: 待需求方核对，尚未运行交付验证。
