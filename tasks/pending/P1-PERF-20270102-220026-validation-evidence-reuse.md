# PRD: 交付变更后逐项核对验证证据，避免重复运行未受影响的检查

> ✅ **交付前置**：建议接在 P0-FEAT-20270102-220026-supervisor-incident-routing 后，可独立开工。以 §8 Delivery Dependencies 为准。
>
> ⬜ **验收状态**：未开工。以 §9 Acceptance Checklist 为准。
>
> Part A 供维护者核对，Part B 供执行与验证。

## Feature Overview (功能一览)

**现在**　功能已通过验证，只补了一条验收记录，维护者仍需手动比对两次交付。相反，文件名相同也不能证明测试用的是同一个安装包。

**改动**　每项检查都给出沿用、重跑或阻塞的理由，同时保留原始验证版本与当前版本。

**范围**　只处理同一仓库、同一任务和同一 PR 中获准复用的本地验证材料。远端必需检查和独立签核照常执行。

- FR-1　只追加同一任务的验收记录后再次检查
- FR-2　源码版本号没变，但安装包或授权逻辑改变
- FR-3　核验中主线更新，或原始材料缺失

# Part A · 人审层 (Review Layer)

## 1. Introduction & Goals

### Problem Statement

功能已通过验证，只补了一条验收记录，维护者仍需手动比对两次交付。相反，文件名相同也不能证明测试用的是同一个安装包。

### Interpretation (解读回显)

| 验证方式 | 输入 / 操作 | 期望观察到的结果 |
|---|---|---|
| 👀 人审 + 自动验证 | 只追加同一任务的验收记录后再次检查 | 能同时看到原始验证版本和当前版本，符合条件的场景不重复运行。 |
| 🤖 自动验证 | 源码版本号没变，但安装包或授权逻辑改变 | 重新验证受影响的完整场景及拒绝路径，旧通过记录不能放行。 |
| 🤖 自动验证 | 核验中主线更新，或原始材料缺失 | 撤销过期判断，按最新版本补验，不能补验时明确阻塞。 |

**我默默定了这些**

- 仅沿用明确允许且输入完整一致的结果。高风险变化和无法证明等效的检查按原规则复验。
- 状态不明时保留原始记录，说明还缺哪项依据。

**我理解为不做**

- 不跨任务共享证据，不替代必须针对最新提交运行的检查。
- 不自动批准验收、修改仓库保护或发布生产版本。

- [ ] 我确认以上解读、范围与行为样例。

### What The User Gets

每项检查都给出沿用、重跑或阻塞的理由，同时保留原始验证版本与当前版本。

### Measurable Objectives

仅追加验收记录时，可复用样例少执行一次产品场景。改变实际安装包、权限或验收语义时，过期结果被沿用的次数为零。与全量复验对照记录命令、时间和费用。

## 2. Human Review Map (介入与风险地图)

### 决策 1 · 哪些结果可以跨版本沿用？

验收口径、权限说明和测试脚本也可能位于文档目录，按目录跳过会遗漏真实变化。请确认是否采用下方推荐方案？备选做法是只要变动在文档目录就沿用全部结果。

- [ ] 同意推荐方案。仅沿用明确允许且输入完整一致的结果。高风险变化和无法证明等效的检查按原规则复验。

**验收**　能同时看到原始验证版本和当前版本，符合条件的场景不重复运行。其余异常和权限边界由执行者自动核对，最后集中展示。

## 3. Usage And Impact After Implementation

在原 PR 证据摘要中查看每项的来源版本、当前版本、复用原因和重跑结果。没有可信依据时显示缺项，不要求用户手工比较两个目录。

## 4. Requirement Shape

只处理同一仓库、同一任务和同一 PR 中获准复用的本地验证材料。远端必需检查和独立签核照常执行。以本批实际故障的脱敏回放衡量效果，避免以提前停止冒充成本改善。

# Part B · 执行器层 (Build Layer)

## 5. Repository Context And Architecture Fit

compute_pr_change_fingerprint 已计算 PR 变化标识。EvidenceMarkerV2、原始证据快照与验证发布器分别承载身份、文件和呈递。沿用 refresh-post-repair-evidence-once 的发布顺序，补足逐项输入比较。先用同一分支上安装包漂移和仅改归档的两次真实 Git 变化重放。

基线为 809429f9。先确认故障在当前主线的表现，能由既有路径处理的场景只补回归。保持 API → Core → Engines → Infrastructure 的依赖方向，外部调用经既有端口。只使用本地登记与授权，不新增云服务。

## 6. Recommendation

**Recommended Approach**　仅沿用明确允许且输入完整一致的结果。高风险变化和无法证明等效的检查按原规则复验。

**Alternatives Considered**　只要变动在文档目录就沿用全部结果。验收口径、权限说明和测试脚本也可能位于文档目录，按目录跳过会遗漏真实变化。

## 7. Implementation Guide

### 7.1 Core Logic

先读仓库规则及可信历史验证记录。以仓库不可变身份、Issue、PR、原 base/head/合入树、场景 ID 和生产者定位来源。以原要求和当前要求的严格并集判断门禁，逐项对比实际执行入口、依赖闭包、测试与断言、锁文件、运行平台、工具版本、非敏感配置和产物实测摘要。原始文件必须可读且逐字节验真。禁止使用 PR 自述声明等效。

仅允许识别可证明的纯记录变化，例如同一任务归档移动且正文不变或仅追加已核实的人审记录。未追踪依赖、动态输入、时间敏感现场、跨来源、旧格式缺字段、重命名混改均走原复验。安全或授权变化触发相关完整套件及反例。发布前复读 base、head、必需检查及策略，变化则丢弃本次判断。保留原验证时间和提交，另列当前比对结果。重复发布沿用同一证据评论。不能重跑则阻塞。

No data model changes in this PRD. 使用现有记录和证据文件，缺少字段时采用保守路径。

### 7.2 Change Impact Tree

```text
.
├── src/backend/core/use_cases/agent_runner_validation_identity.py [修改] 【总结】核对原始来源、实际安装包和当前场景的输入
├── src/backend/core/use_cases/agent_runner_validation_gate.py [修改] 【总结】缺项或禁止复用时回到原验证路径
├── src/backend/core/use_cases/agent_runner_validation_publication.py [修改] 【总结】逐项显示来源提交与当前比对结论
├── tests/test_agent_runner_validation_identity.py [修改] 【总结】对照归档移动、依赖变化与缺失文件
└── docs/guides/agent-runner.md [修改] 【总结】补充操作入口、停止原因与回退办法，同步 mkdocs.yml
```

### 7.3 Executor Drift Guard

从根目录运行 `rg -n 'compute_pr_change_fingerprint|EvidenceMarkerV2|build_evidence_comment' src tests frontend-public`，核对调用者、并行入口及历史兼容路径。文件移动时按职责定位。不得按示例编号或错误全文硬编码。命令面变化同步随包技能和指南。禁止扩大已配置的权限、预算和复核轮数。

### 7.4 Flow Or Architecture Diagram

```mermaid
flowchart LR
    A["读取可信验证材料"] --> B["逐项比较实际输入"] --> C["允许引用或重新验证"] --> D["复读版本后呈递"]
    B -->|证据不足| E["保留现场并说明缺项"]
```

### 7.5 Risk Classification Register

FR-1 至 FR-3 均为 R3，误判会使未验证的任务继续或产生重复操作。决策 1 对应 rv-1，其余条目由独立验证者核对。不改变既有人工确认要求。

### 7.6 Realistic Validation Plan

从最终工作树根目录执行。先按仓库指南在隔离 HOME 中登记 demo 与对照仓库，使用临时数据库、合成账号、真实工作树、本地 bare 远端与工单 1，隔离日常配置。只在测试边界控制时钟、托管服务与模型响应，不能在产品内增加故障开关。另用获准的测试仓库复核涉及托管写入或权限的真实回读，缺授权则记阻塞，不拿模拟结果代签。每项分别从干净现场正反运行，故障组须能让错误的成功断言变红。

```yaml
- id: rv-1
  behavior: "只追加同一任务的验收记录后再次检查"
  expected: "能同时看到原始验证版本和当前版本，符合条件的场景不重复运行。"
  reviewer: "human"
  real_entry: "uv run kc run --repo-id demo --issue 1。用真实 CLI 生成初次验证和隔离 PR，追加验收记录后从原交付入口接续。"
  mock_boundary: "仅隔离托管网络和外部模型允许确定性替身。真实执行 kc、Git、SQLite、检查命令。"
  tier: "R3"
  test_layer: "e2e"
  required_for_acceptance: true
  presentation: "rv-1.md，核对操作前后和反例。查看脱敏终端记录及独立读回结果。"
  critical_value_source: "原始报告、Git 对象、安装后读取的产物摘要和命令计数。"
  must_cross: "CLI → 真实交付节点 → 监督、校验或恢复策略 → Git 与运行记录 → 独立进程读回。用真实 CLI 生成初次验证和隔离 PR，追加验收记录后从原交付入口接续。"
  forbidden_bypasses: "禁止直接改库、预写结论、跳过权限和门禁或直接调内部函数替代入口。"
  fresh_state_probe: "独立克隆读取发布说明，对照全量复验结果及每项调用数。"
  final_tree_evidence: "rv-1.md 记录最终 head、适用 base、树、命令、产物摘要和环境。相关输入改变须重新取证。"
  negative_control: "同一文档再改变一条验收预期。"
  expected_fail: "原场景必须重新执行，旧结论不可冒充当前结果。"
- id: rv-2
  behavior: "源码版本号没变，但安装包或授权逻辑改变"
  expected: "重新验证受影响的完整场景及拒绝路径，旧通过记录不能放行。"
  reviewer: "verifier"
  real_entry: "uv run kc run --repo-id demo --issue 1。分别替换同版本 wheel、改变授权判断、改变锁文件，保留同名证据。"
  mock_boundary: "仅隔离托管网络和外部模型允许确定性替身。真实执行 kc、Git、SQLite、检查命令。"
  tier: "R3"
  test_layer: "e2e"
  required_for_acceptance: true
  critical_value_source: "实际进程导入的模块、安装包字节和权限负控响应。"
  must_cross: "CLI → 真实交付节点 → 监督、校验或恢复策略 → Git 与运行记录 → 独立进程读回。分别替换同版本 wheel、改变授权判断、改变锁文件，保留同名证据。"
  forbidden_bypasses: "禁止直接改库、预写结论、跳过权限和门禁或直接调内部函数替代入口。"
  fresh_state_probe: "新进程检查导入路径、模块摘要、真实拒绝结果和验证次数。"
  final_tree_evidence: "rv-2.md 记录最终 head、适用 base、树、命令、产物摘要和环境。相关输入改变须重新取证。"
  negative_control: "在旧包未重建时尝试提交通过结果。"
  expected_fail: "安装内容与源码不一致应阻塞，不能只核对版本号。"
- id: rv-3
  behavior: "核验中主线更新，或原始材料缺失"
  expected: "撤销过期判断，按最新版本补验，不能补验时明确阻塞。"
  reviewer: "verifier"
  real_entry: "uv run kc run --repo-id demo --issue 1。在比对后由独立客户端更新 base，另一次移除隔离证据副本。"
  mock_boundary: "仅隔离托管网络和外部模型允许确定性替身。真实执行 kc、Git、SQLite、检查命令。"
  tier: "R3"
  test_layer: "e2e"
  required_for_acceptance: true
  critical_value_source: "最新远端 base/head、可获取的历史文件、当前策略与必需检查。"
  must_cross: "CLI → 真实交付节点 → 监督、校验或恢复策略 → Git 与运行记录 → 独立进程读回。在比对后由独立客户端更新 base，另一次移除隔离证据副本。"
  forbidden_bypasses: "禁止直接改库、预写结论、跳过权限和门禁或直接调内部函数替代入口。"
  fresh_state_probe: "重新拉取证据引用与 PR 状态，确认没有新签核或重复评论。"
  final_tree_evidence: "rv-3.md 记录最终 head、适用 base、树、命令、产物摘要和环境。相关输入改变须重新取证。"
  negative_control: "用另一仓库的同名场景和相同编号替代缺失材料。"
  expected_fail: "拒绝该来源，无法补验时仍阻塞。"
```

### 7.7 Prototype And Validation Surface

No frontend impact。沿用当前命令与摘要渠道，无新增 Console 控件。

No interactive prototype file changes in this PRD.

## 8. Delivery Dependencies

- Depends on tasks/issues:
  - P0-FEAT-20270102-220026-supervisor-incident-routing
- Gate type: soft
- Sequence: via-main
- Notes: 建议在故障分类后实施，可独立从最新主线开工。若上游先合入，合并前按最新故障语义复验。

## 9. Acceptance Checklist

### 9.1 人读呈递区（Human Review Surface）

主演示脚本　核对原证据 → 仅改验收记录 → 查看实际执行次数 → 替换同版本安装包并检查拒绝。交付时附脱敏终端实录 demo-delivery.txt与可打开的材料。以下均为计划产物，当前尚未生成。

| 核对内容 | 证据 | 快速自检 |
|---|---|---|
| 只追加同一任务的验收记录后再次检查 | rv-1.md（交付时附实际记录） | 能同时看到原始验证版本和当前版本，符合条件的场景不重复运行。 |

rv-2、rv-3 的自动对照由独立验证者核对。交付消息原样呈递本表。走 PR 时在同一证据评论记录最终 head/tree、命令、摘要、独立结论、CI 和限制，明确合并的验收含义。不得代填人工决定。

### 9.2 Acceptance Evidence Package

材料目录 `tasks/evidence/P1-PERF-20270102-220026-validation-evidence-reuse/`。先列阻断与反例，再列决策对照和执行明细。计划、报告、原始证据清单和最终核对分开保存。缺失材料或环境均不得算通过。

### Human-Confirmed

- [ ] 对照 rv-1 核实决策 1。仅沿用明确允许且输入完整一致的结果。高风险变化和无法证明等效的检查按原规则复验。
- [ ] 查看 §9.1 主演示和全部人审行，确认结果与限制。

### Architecture Acceptance

- [ ] 对照 §7.2 差异与依赖检查，确认沿用原执行权及既有边界。

### Dependency Acceptance

- [ ] 核对 §8 和实测基线，记录主线提交与适用上游。

### Behavior Acceptance

- [ ] FR-1 能同时看到原始验证版本和当前版本，符合条件的场景不重复运行。（rv-1.md 及独立读回）
- [ ] FR-2 重新验证受影响的完整场景及拒绝路径，旧通过记录不能放行。（rv-2.md 及独立读回）
- [ ] FR-3 撤销过期判断，按最新版本补验，不能补验时明确阻塞。（rv-3.md 及独立读回）


### Documentation Acceptance

- [ ] 更新指南与导航，保留 `uv run mkdocs build --strict` 输出，核对回退步骤。

### Validation Acceptance

- [ ] 在 §7.6 真实入口执行三组正反场景，记录命令、退出码、独立回读和最终树，确认错误断言会失败。
- [ ] `just test`、`just lint --repo` 及相关专项通过，独立 verifier 复核通过。

### Delivery Readiness

- [ ] 对照最终树填写 Final Reconciliation，附 CI 与证据入口，按仓库规范归档，保留未确认的人工项。

## 10. Functional Requirements

- FR-1: 只追加同一任务的验收记录后再次检查。能同时看到原始验证版本和当前版本，符合条件的场景不重复运行。（rv-1）
- FR-2: 源码版本号没变，但安装包或授权逻辑改变。重新验证受影响的完整场景及拒绝路径，旧通过记录不能放行。（rv-2）
- FR-3: 核验中主线更新，或原始材料缺失。撤销过期判断，按最新版本补验，不能补验时明确阻塞。（rv-3）

## 11. Non-Goals

不替业务负责人放宽条件，不改变其他仓库的调度授权，不引入独立的交付平台。

## 12. Risks And Follow-Ups

错误复用可能让旧版本通过。任一对照结论与完整复验不一致时，停用复用路径并按原规则全量重验。

## 13. Decision Log

2027-01-02，需求方在对话中统一确认 §1 的行为与范围、§2 的推荐选项，授权实施、测试、提交并按门禁走 PR。该决定不代表 §9 的最终验收。

| Chosen（建议，待确认） | Rejected | Rationale |
|---|---|---|
| 仅沿用明确允许且输入完整一致的结果。高风险变化和无法证明等效的检查按原规则复验。 | 只要变动在文档目录就沿用全部结果 | 验收口径、权限说明和测试脚本也可能位于文档目录，按目录跳过会遗漏真实变化。 |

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
- Before: 功能已通过验证，只补了一条验收记录，维护者仍需手动比对两次交付。相反，文件名相同也不能证明测试用的是同一个安装包。
- After: 每项检查都给出沿用、重跑或阻塞的理由，同时保留原始验证版本与当前版本。
- Reason: 验收口径、权限说明和测试脚本也可能位于文档目录，按目录跳过会遗漏真实变化。
- Impact: 只处理同一仓库、同一任务和同一 PR 中获准复用的本地验证材料。远端必需检查和独立签核照常执行。
- Review: 待需求方核对，尚未运行交付验证。
