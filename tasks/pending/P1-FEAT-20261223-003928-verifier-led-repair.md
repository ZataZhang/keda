# PRD: 独立验证判红后由发现者接续修复并重新验收

> ✅ **交付前置**：无，可独立开工。以 §8 Delivery Dependencies 为准。

> ⬜ **验收状态**：未开工。以 §9 Acceptance Checklist 为准。

> Part A 供负责人确认修复权限和停止条件，Part B 供执行者实施与验证。

## Feature Overview (功能一览)

具体要求见 §10，验收行为见 §1。

**现在**　审核者提交补丁后，复验者可能已经找到了反例，任务却直接失败。维护者要重新派人理解和复现缺陷。

**改动**　让发现者优先沿用已有上下文修复，再由没有参与该次修复的新会话核对最终提交。

**范围**　覆盖首次独立验证和审核改动后的最终复验。保留现有权限、恢复上限、人工接管和发布条件。

- **发现者接续修复**（FR-1、FR-2）保留复现依据，不能续传时有明确的替代顺序。
- **独立复验**（FR-3）旧结论不能证明新提交正确。
- **有界恢复和人工接管**（FR-4、FR-5）避免重复执行，记录为何停止。

# Part A · 人审层 (Review Layer)

## 1. Introduction & Goals

### Problem Statement

同一项缺陷在不同阶段被发现，处理结果不同。开发期间验证不通过可以返工，审核补丁后的最终复验判红却可能直接结束。本次观察中，最初版本通过检查，审核者修改了代码，随后另一位验证者复现了配置隔离缺陷。草稿已经存在，负责人仍需手工组织下一轮修复。

### Interpretation (解读回显)

| 验证方式 | 输入 / 操作 | 期望观察到的结果 |
|---|---|---|
| 👀 人审 + 自动验证 | 审核补丁改变了提交，最终复验发现可复现的缺陷 | 发现者接续原会话修复，跳过重审后由另一独立会话定向核验新提交，原草稿只更新一次。 |
| 🤖 自动验证 | 首次验证判红，原会话失效或验证者只有只读权限 | 会话失效时由发现者新开会话，只有只读权限时转回开发者，两者都收到原反例。 |
| 🤖 自动验证 | 验证器超时、没有给出有效结论，或明确要求人工审批 | 运行故障按原策略重试或停止，审批问题交给人，两种情况都不产生自动补丁。 |
| 🤖 自动验证 | 只剩一次修复机会，修复后仍判红，期间重启调度 | 只执行一次修复，重启后不重置额度，保留最新反例和未通过状态。 |
| 👀 人审 + 自动验证 | 判红后维护者接管，或分支已由他人更新 | 停止原任务的自动写入，保留已有工作和停止原因，不覆盖他人的提交。 |

**我默默定了这些**

- 两个验证阶段共享同一次交付的剩余额度，已有更严的限制继续生效；发布阶段默认最多定向修复 1 次（上限取 `min(1, 剩余总额度)`，可配），避免反复打回。
- 发布阶段判红修复后走单向收敛：直接执行仓库验证与定向独立复验，不再重跑会自动改代码的 `pre-PR review`。
- 独立性至少要求全新独立会话（严禁续传修复会话）；优先异执行器（可选第三方执行器或未参与本次修复的原开发者新会话），仅当策略禁止且无其他执行器时回退为同执行器全新独立会话，避免双执行器配置下误阻塞。
- 只有具备既有写权限的执行器才能修复，无法确认授权时停止；最终仍判红时干净停下并交接，保持「PR 存在 ⟹ 复验已通过」契约。

**我理解为不做**

- 不新增后台巡检服务，不自动合并或部署。
- 不让修复者自行签发通过结论，不放宽验收依据。

负责人希望发现问题的人能直接接着修。修复阶段只能处理本次任务已授权的缺陷；修复完成后，以新提交上的独立结论决定能否继续交付。若验证器根本没有得出结论，就没有依据要求开发者改代码。

- [x] 我确认这段解读与行为样例准确表达了我的需求。

### What The User Gets

负责人能从同一任务的记录看出谁发现了什么、谁接手修复、哪份提交经谁复验，以及仍需人工解决什么。

### Measurable Objectives

可修复样本无需人工重新入队。每次修复须能追溯到原反例，越权写入、重复草稿、预算外重试和修复会话自签通过均为零。另记录耗时和用量，与回到原开发者的方案对照，不预设节省比例。

## 2. Human Review Map (介入与风险地图)

### 谁能修，谁能确认通过？

发现者已经复现了问题，接续修复可以省去重复调查。允许同一个会话确认自己的改动可能漏掉原来的错误假设，因此要把修复与签发分开。

**请确认：** 有既有写入权限时，是否优先让发现者修复，修完跳过重审，再按「异执行器新会话 → 同执行器全新会话」顺序独立复验，且发布阶段最多修 1 次？

- [x] 同意发现者优先修复、单向收敛（不重跑改代码的审核）与双执行器兜底复验，修复会话不得签发通过（推荐）。
- [ ] 始终将反例交回原开发者，发现者保持只读。

**验收：** 核对第一组记录，能分清原缺陷、修复者和复验者，只有最后的提交获得有效结论。

### 接管时正在运行的修复如何处置？

接管时可能已有未提交的补丁。自动清理可能丢失有效进展，迟到的推送也可能覆盖维护者的工作。

**请确认：** 接管确认后，是否保留现场并停止后续自动写入？

- [x] 同意保留已有改动，不自动回滚、推送或发布（推荐）。

**验收：** 对照接管前后的分支和草稿，确认迟到结果没有覆盖人工工作。

### 自动门禁，不需要逐项人工审阅

会话不可用时的替代顺序、运行故障分类、剩余次数和重启去重由自动验证覆盖。

### 本次明确不涉及

无需审批新的凭据、服务、数据库或合并策略。

## 3. Usage And Impact After Implementation

### 任务负责人和维护者

沿用原有任务入口。出现明确缺陷后，负责人可在原执行记录查看返工和复验经过。需要扩大权限或确认需求时，维护者接收具体反例、未决事项和最小可选动作。已接管的任务保持人工控制。

### Impact On Existing Behavior

审核者仍可提交补丁。跳过独立验证的已授权流程保持原行为。已有草稿可继续更新，草稿出现本身不能证明验收完成。没有为用户增加操作步骤。

## 4. Requirement Shape

现有自动交付流程的行为变更，涉及修复权限、重试次数、恢复和验收责任。无需视觉原型。

# Part B · 执行器层 (Build Layer)

## 5. Repository Context And Architecture Fit

核对基线 `e1835a55`。在 `src/backend/core/use_cases/`：

- `run_verifier_agent.py::run_verifier_gate` 会按候选回退。校验接管状态和代码树后，明确判红与其他验证失败都可能以 `ValidationEvidenceError` 离开，字符串不能作为授权依据。
- `run_agent_execution_loop.py` 的 verifier 节点已能把失败送回 implement。`agent_runner_publication.py::_verify_reviewed_head` 只对 `ValidationCommandFailure` 提供一次定向恢复。`agent_runner_final_verification.py::ensure_final_verifier_verdict` 在审核改变 HEAD 后重验。缺口是最终独立判红没有同等返工出口。
- `agent_review.py` 已区分审核者自修与拆分修复；`run_agent_once.py` 支持续传和会话作用域。实际执行结果有 session_id，`agent_runner_verdict.py::ValidationVerdict` 目前不携带该字段。验证运行 ID 与执行器会话 ID 不可互换。
- `agent_runner_batch_aggregate.py` 也调用了 `run_verifier_gate`，本次不在改动范围内，保持原行为。
- 关联待办 `verifier-expectation-review` 负责判断预期正确性，`recovery-failure-evidence` 改善失败证据，`prd-goal-drift-recovery` 处理目标偏离。本项消费已有结论，不重做判定。沿用已归档的独立验证、人工接管与工具节点恢复契约。#726 解决重启时提交和会话归属，未覆盖本次角色切换。

No frontend impact。复用现有任务记录和交接视图，不改前端、CLI 参数、公开 API 或标签。策略在工作流，协调在 core，执行器只提供已声明的能力。无新表或独立服务。

## 6. Recommendation

### Recommended Approach

在两个现有验证位置将有效判红作为可区分的节点结果，调用同一套受控修复逻辑。验证调用结束后才允许切换角色。把缺陷报告保存在该轮证据中，工作流只持有最少的关联信息。对支持续传的执行器先验证能力和身份，再选择会话。

### Alternatives Considered

总回原开发者会丢失刚取得的复现上下文。直接允许验证调用写代码会破坏其只读检查和结论归属。另设巡检服务会新增并发认领、恢复和预算管理。三者都不作为默认路径。

## 7. Implementation Guide

This section is a living implementation guide based on current repository analysis. 实现时按最新调用链修订影响面，变更同步写入 Change Log。

### 7.1 Core Logic

1. **先完成只读验证。** 在实际候选返回处捕获执行器、会话能力和本次会话引用。只有明确的 red 标记、属于当前 SHA 的完整结论、工作树未漂移且接管竞态检查通过，才能形成可修复结果。保留原有阻断和撤销未发布结论语义。用结构化返回值或专用异常携带上下文，不解析报错文案。无标记、超时、执行器不可用、树被修改分别走原故障路径；green、yellow 策略不变。
2. **限定修复范围与红/黄门槛。** 工作流指令要求区分可复现代码缺陷、可补充证据与人工决策。仅客观可复现的功能、验收或安全缺陷才可判 `red` 打回；风格、命名或非阻断优化建议归 `yellow` 放行，不触发返工。输入含原需求、失败提交、实际与预期、最小复现、脱敏证据和未完成项。禁止改弱断言、改写验收依据或用固定输出代替验证。报告只能提供事实，不能授予权限。真正需要凭据、审批或超范围改动时交接，不启动写调用。
3. **选择执行者。** 绑定仓库、Issue、工作流运行与节点轮次、分支、工作树、提交和实际判红者。只有原执行器支持合法的角色切换且本次会话明确归属，才以修复角色续传。不能确认会话时，同一有权执行器新开会话；无权写入或能力不可用则转原开发者。均不可用时保留阻塞。续传未启动才可无副作用回退，已经写入或结果未知时先核对现场。不得沿用 verifier 身份放宽沙箱，或查找最近的同名会话。会话引用仅留本机。
4. **编排和额度。** 在冻结的提交与发布工作流中显式表达判红、修复、检查与返回路径：将 `publication-stages.json` 中的原 `delivery.review` 拆分为 `review`（审核）→ `final_verify`（最终复验）→ 判红时走 `repair`（定向修复）→ 回到 `push` / `final_verify` → `publish`，且 `repair` 完成后**不再回跳 `review`**。两条入口共用同一修复实现及交付剩余额度，现有 RV 命令失败路径保持原限制。从提交阶段向发布阶段传递本轮已用次数和冻结上限，使用已有节点输出和恢复快照。总剩余额度取 `max(0, max_recovery_attempts − 已用次数)`，不能从发布阶段重新起算；发布阶段额外叠加单阶段上限，默认最多定向修复 1 次（`min(publish_repair_cap, 剩余总额度)`，默认 `publish_repair_cap = 1`）。以原验证运行和提交绑定修复轮次，派发前持久记录，重入复用同一轮。不得同时消耗旧的 builder 重试和新修复额度。不进展按现有停滞策略停止。旧冻结工作流沿用原有路径，不在恢复时偷换图。
5. **单向收敛与定向独立复验。** 复用受控提交、范围检查和仓库验证（RV）。发布阶段修复提交后**不再重跑会自动改代码的 `pre-PR review`**，直接执行真实入口验收与定向独立复验，彻底避免「审核 ↔ 复验」乒乓球。复验输入带上上一轮判红反例与本次修复 diff，聚焦核验：① 原反例已消除且不可复现；② 本次修复未引入新回归或破坏已有验收项，不做每轮发散式全量挑刺。复验者选择按三级优先级（严禁续传修复会话及其续传链）：① 优先选未参与本次修复的异执行器新会话（第三方执行器或未参与本次修复的原开发者新会话）；② 若配置禁止原开发者复验且无第三方执行器，回退为同执行器的全新独立会话；③ 仅当无法启动任何合规新会话时报告阻塞。纯证据补充允许同 SHA，但仅允许更新被 gitignore 的 `.iar/evidence/`、须检测到证据内容实际变化（防空转）、消耗额度并重新验证，禁止制造空提交；判红时不得写入 `verified_sha`，避免被 `final_sha == verified_sha` 短路复用旧结论。最终仍判红时干净停下并交接，未经复验通过不得交付或建/标通过草稿。
6. **并发和恢复。** 修复前、提交前、推送前和签发前复核租约、人工接管、预期本地与远端 HEAD。遇漂移保留现场，不强推。重启后通过既有运行记录与发布账本核对操作，已提交的不再生成补丁，已推送的只读回。已有草稿只更新原分支并核对最新 head，无草稿按原发布流程至多创建一个。授权接管后迟到输出不能恢复任务。旧判红与新报告分轮保留，记录角色、选人原因、额度、SHA 和复验结论，不对外暴露会话 ID 或私有日志。

### 7.2 Change Impact Tree

```text
.
├── src/backend/core/use_cases/
│   ├── run_verifier_agent.py、agent_runner_verdict.py [修改] 区分可信判红与验证事故
│   ├── run_agent_execution_loop.py、agent_runner_publication.py [修改] 两个返工入口
│   ├── agent_runner_final_verification.py、agent_runner_verification_recovery.py [修改] 绑定最终提交及修复
│   ├── run_agent_once.py、agent_runner_session_store.py [复用] 精确续传、会话隔离
│   └── delivery_continuation.py、agent_review_repair.py [复用] 重启核对、修复调用
├── src/backend/engines/agent_runner/templates/workflows/
│   ├── commit-stages.json [修改] 首次独立判红分支
│   └── publication-stages.json [修改] 审核后判红和重新核验
├── tests/ [修改] test_run_verifier_agent.py、test_agent_runner_final_verification.py、test_delivery_continuation.py
└── docs/guides/agent-runner.md、mkdocs.yml [修改] 修复顺序、停止条件和操作指引
```

### 7.3 Executor Drift Guard

开工先运行 `rg -n 'run_verifier_gate|_verify_reviewed_head|run_recovery_after_verification_failure|resolve_resumable_session_id|delivery.verifier|delivery.review' src/backend tests`。核对 `workflow_bound_steps.py` 允许的节点参数、返回值、冻结版本与现有控制行；`agent_runner_batch_aggregate.py` 中的 `run_verifier_gate` 保持原状不改。按 WORKFLOW-001 改动测试图连线，证明运行路径随冻结图变化，且 `publication` 图中 `repair` 不回跳 `review`。检查 RETRY-001、HANDOFF-002 及 #726 的回归用例。不可只改提示词或在发布函数内另写无限循环。

### 7.4 Flow Or Architecture Diagram

```mermaid
flowchart TD
  A[首次验证或审核后复验] --> B{结果}
  B -->|通过或允许警告| C[核对最终提交并继续原流程]
  B -->|无结论| D[原有验证故障处理]
  B -->|明确判红| E{权限、归属、预算均满足}
  E -->|否| F[保留反例并停止或交接]
  E -->|是| G[发现者续传或按能力回退]
  G --> H["受控修复、仓库检查与提交（不重跑改代码审核）"]
  H --> I[新独立会话定向复验反例与回归]
  I --> B
```

### 7.5 Risk Classification Register

| Change point | Tier | Decisive dimension / override | Intervention | Oracle / gate |
|---|---|---|---|---|
| 角色切换及独立签发 | R3 | 写权限与验收独立性 | 人审权限边界并验证身份 | rv-1、rv-2 |
| 无效结论与误修 | R2 | 多条失败路径共用异常类型 | 自动故障注入 | rv-3 |
| 重启与重复发布 | R3 | 预算和远端副作用 | 自动断点回放 | rv-4 |
| 接管及并发写入 | R3 | 控制权转移 | 人审前后对照 | rv-5 |

No interactive prototype file changes in this PRD.

### 7.6 Realistic Validation Plan

使用隔离 HOME、临时 Git 仓库与 bare 远端、真实工作树、SQLite、生产工作流和两个独立的 kc 进程。准备 demo 仓库和可认领的 Issue 1，每个场景重建初始状态。可用有状态的 gh 替身模拟 GitHub，禁止访问原私有任务或真实业务环境。主样本只复用脱敏事件顺序，使用合成值，禁止复制私有材料。替身不能代替执行器实际续传能力。记录基线与新版本的首轮结果，缺少可用真实执行器时如实记为验证阻塞。

```yaml
- id: rv-1
  behavior: "审核补丁改变了提交，最终复验发现可复现的缺陷"
  expected: "发现者接续原会话修复，跳过重审后由另一独立会话定向核验新提交，原草稿只更新一次。"
  reviewer: human
  presentation: "tasks/evidence/P1-FEAT-20261223-003928-verifier-led-repair/rv-1.md 提供全链路判红、修复、跳过重审、复验的身份与提交对照，以及真实 CLI 续传探针记录。"
  real_entry: "分两段执行：① 确定性全链路：`uv run kc run --repo-id demo --issue 1` 走完整状态机（审核改动触发复验 → 判红 → 发现者续传修复 → 跳过重审 → 独立复验 → 单草稿）；② 真实 CLI 探针：用支持续传的真实执行器在隔离工作树单独验证会话续传与独立新会话隔离，避免因真模型多轮非确定性卡住验收。"
  mock_boundary: "全链路状态机使用确定性协议替身控制故障与时序，真实执行调度、Git、状态持久化及验证门禁；真实执行器续传能力由独立探针实测覆盖。用有状态替身模拟 GitHub。"
  tier: R3
  test_layer: e2e
  required_for_acceptance: true
  critical_value_source: "确定性全链路的脱敏会话关联、节点历史（确认未回跳 review）、提交对象与草稿 head，以及真实 CLI 探针返回的会话 ID 对照。"
  must_cross: "审核提交 → 最终复验 → 原会话写补丁 → 仓库检查与提交 → 跳过重审 → 全新定向复验 → 核对同一草稿"
  forbidden_bypasses: "不得直接调用内部修复函数、预填通过状态、手改账本或仅凭最终文字判定。"
  fresh_state_probe: "另启进程读取 Git 远端、草稿状态及持久化节点历史，对照新旧会话、无重复 review 节点及有效签发提交。"
  final_tree_evidence: "rv-1.md 绑定最终代码树、冻结工作流版本、命令与原始脱敏记录，相关变更后重跑。"
  negative_control: "强制让修复会话提交通过结论。"
  expected_fail: "旧签字不得覆盖修复后的提交，不能交付。"
- id: rv-2
  behavior: "首次验证判红，原会话失效或验证者只有只读权限"
  expected: "会话失效时由发现者新开会话，只有只读权限时转回开发者，两者都收到原反例。"
  reviewer: verifier
  real_entry: "uv run kc run --repo-id demo --issue 1。分开构造已过期的会话和只读执行器，记录实际启动参数类别、报告摘要及补丁作者。"
  mock_boundary: "允许在执行器进程边界模拟故障和时序。用有状态替身模拟 GitHub，真实执行调度、Git、状态持久化及验证门禁。"
  tier: R3
  test_layer: e2e
  required_for_acceptance: true
  critical_value_source: "执行器能力声明、实际进程启动记录和收到的反例。"
  must_cross: "首次判红 → 能力核对 → 选择修复者 → 补丁 → 独立复验"
  forbidden_bypasses: "不得直接调用内部修复函数、预填通过状态、手改账本或仅凭最终文字判定。"
  fresh_state_probe: "另启进程读取 Git 远端、草稿状态及持久化节点历史，对照两种能力分支实际补丁来源。"
  final_tree_evidence: "rv-2.md 绑定最终代码树、冻结工作流版本、命令与原始脱敏记录，相关变更后重跑。"
  negative_control: "同时提供另一个任务可用的会话。"
  expected_fail: "不得借用其他任务会话或放宽只读限制。"
- id: rv-3
  behavior: "验证器超时、没有给出有效结论，或明确要求人工审批"
  expected: "运行故障按原策略重试或停止，审批问题交给人，两种情况都不产生自动补丁。"
  reviewer: verifier
  real_entry: "uv run kc run --repo-id demo --issue 1。分别让外部进程超时、缺失结论标记、提出需审批的权限变更，增加正常放行样本。"
  mock_boundary: "允许在执行器进程边界模拟故障和时序。用有状态替身模拟 GitHub，真实执行调度、Git、状态持久化及验证门禁。"
  tier: R2
  test_layer: e2e
  required_for_acceptance: true
  critical_value_source: "原始退出状态、标记解析结果和写调用计数。"
  must_cross: "执行验证 → 区分运行事故与人工阻塞 → 观察后续调用及退出原因"
  forbidden_bypasses: "不得直接调用内部修复函数、预填通过状态、手改账本或仅凭最终文字判定。"
  fresh_state_probe: "另启进程读取 Git 远端、草稿状态及持久化节点历史，对照无写调用和正确停止原因。"
  final_tree_evidence: "rv-3.md 绑定最终代码树、冻结工作流版本、命令与原始脱敏记录，相关变更后重跑。"
  negative_control: "在无效输出正文中写入 RED 字样。"
  expected_fail: "不能仅凭文本启动修复或标记通过。"
- id: rv-4
  behavior: "只剩一次修复机会，修复后仍判红，期间重启调度"
  expected: "只执行一次修复，重启后不重置额度，保留最新反例和未通过状态。"
  reviewer: verifier
  real_entry: "uv run kc run --repo-id demo --issue 1。设置剩余次数为一，分别在记账后、提交后和推送响应丢失时重启，再测零预算及连续无进展。"
  mock_boundary: "允许在执行器进程边界模拟故障和时序。用有状态替身模拟 GitHub，真实执行调度、Git、状态持久化及验证门禁。"
  tier: R3
  test_layer: e2e
  required_for_acceptance: true
  critical_value_source: "SQLite 节点历史、预算记录及远端请求流水。"
  must_cross: "消耗额度 → 受控提交 → 中断 → 对账 → 再判红 → 停止"
  forbidden_bypasses: "不得直接调用内部修复函数、预填通过状态、手改账本或仅凭最终文字判定。"
  fresh_state_probe: "另启进程读取 Git 远端、草稿状态及持久化节点历史，对照重启前后修复和推送计数。"
  final_tree_evidence: "rv-4.md 绑定最终代码树、冻结工作流版本、命令与原始脱敏记录，相关变更后重跑。"
  negative_control: "旧提交已有通过记录，重启后仍返回该记录。"
  expected_fail: "沿用旧结论、再次扣费或多发一次修复均失败。"
- id: rv-5
  behavior: "判红后维护者接管，或分支已由他人更新"
  expected: "停止原任务的自动写入，保留已有工作和停止原因，不覆盖他人的提交。"
  reviewer: human
  presentation: "tasks/evidence/P1-FEAT-20261223-003928-verifier-led-repair/rv-5.md 提供接管前后远端状态与迟到请求对照。"
  real_entry: "uv run kc run --repo-id demo --issue 1。分别在修复派发前、回写前执行真实接管操作、移动远端分支或使原租约过期。"
  mock_boundary: "允许在执行器进程边界模拟故障和时序。用有状态替身模拟 GitHub，真实执行调度、Git、状态持久化及验证门禁。"
  tier: R3
  test_layer: e2e
  required_for_acceptance: true
  critical_value_source: "认领记录、接管回执和远端引用。"
  must_cross: "核对所有权 → 并发变更 → 写前复核 → 停止与交接"
  forbidden_bypasses: "不得直接调用内部修复函数、预填通过状态、手改账本或仅凭最终文字判定。"
  fresh_state_probe: "另启进程读取 Git 远端、草稿状态及持久化节点历史，对照接管时间与最后一次写操作。"
  final_tree_evidence: "rv-5.md 绑定最终代码树、冻结工作流版本、命令与原始脱敏记录，相关变更后重跑。"
  negative_control: "让旧执行器在接管确认后迟到返回成功。"
  expected_fail: "不得新增提交、推送、签发通过或再次领取。"
```

补测无审核改动、纯补证、合法 yellow、已授权跳过、旧工作流恢复以及有无既存草稿两种起点。核对真实调用计数，使用 `uv run pytest --no-testmon -q tests/test_run_verifier_agent.py tests/test_agent_runner_final_verification.py tests/test_delivery_continuation.py` 和新增用例，再运行 `just test`、`uv run mkdocs build --strict`。记录实际运行数，增量缓存命中不能代替专项证据。

## 8. Delivery Dependencies

- Depends on tasks/issues:
  - none
- Gate type: none
- Sequence: via-main
- Notes: 当前主线已有提交复验、续传和发布对账，可独立实施。关联待办只需协调接口。

## 9. Acceptance Checklist

### 9.1 人读呈递区（Human Review Surface）

无主演示：本次变更是后台编排和权限隔离，无新增交互界面。以下为交付时生成的材料，现阶段尚未采集。

| 需要人判断的结果 | 交付时查看（macOS） | 快速核对 |
|---|---|---|
| 发现者修复，其他会话签发 | `open "tasks/evidence/P1-FEAT-20261223-003928-verifier-led-repair/rv-1.md"` | 对照两次验收提交和三次调用的脱敏身份 |
| 接管后原执行者停止写入 | `open "tasks/evidence/P1-FEAT-20261223-003928-verifier-led-repair/rv-5.md"` | 比较接管前后的草稿、分支和写入时间 |

rv-2 至 rv-4 由独立验证者核对执行器能力、故障和重启记录，不要求人工翻阅日志。

### 9.2 Acceptance Evidence Package

在 `tasks/evidence/P1-FEAT-20261223-003928-verifier-led-repair/` 保存验证计划、逐项 rv-1.md 至 rv-5.md、验证报告、独立结论和 human-review-checklist.md。每项列预期、实际、反例、提交与证据位置。交付时先呈递 §9.1，再列未决事项。PR 须列明验收范围，未明确授权时合并不代表人工验收。

### Human-Confirmed

- [x] 我确认发现者修复的权限边界、后续独立验收和接管规则。
- [ ] 我已查看 §9.1 的两组对照并接受结果。

### Architecture Acceptance

- [ ] 两条判红路径共用受控修复逻辑，冻结图决定路径，程序强制执行身份和权限检查。

### Dependency Acceptance

- [ ] 已核对当前主线与 §8，旧冻结图不被替换，无新增外部服务。

### Behavior Acceptance

- [ ] FR-1、FR-2：首次与最终判红都可返工，事故与人工问题不误修，执行器回退可追溯。
- [ ] FR-3：修复者不能自签，最终提交与独立结论匹配，既有草稿没有重复创建。
- [ ] FR-4、FR-5：重启不重置额度，人工接管或远端漂移后无越权写入。

### Documentation Acceptance

- [ ] 指南和导航已更新，写明续传能力、替代顺序、验收责任和停止原因。

### Validation Acceptance

- [ ] rv-1 至 rv-5 均经真实 kc 入口回放，含负控、新进程读回及最终树证据。
- [ ] 独立验证者已核对实际会话边界、测试用例数、远端写入次数和结构化结论。

### Delivery Readiness

- [ ] 独立验证通过后完成最终核对，交付时呈递 §9.1，依仓库归档规则处理阻塞和人工验收。

## 10. Functional Requirements

- FR-1: 两个阶段均识别有效的独立判红，区分验证事故、证据缺失与人工决定，仅客观可复现缺陷判 `red`、非阻断建议走 `yellow`，保留可追溯反例（rv-1、rv-3）。
- FR-2: 优先续传实际发现者，按权限和能力回退至同一执行器新会话、原开发者或阻塞（rv-1、rv-2）。
- FR-3: 发布阶段修复后单向收敛（不重跑改代码的审核），由独立新会话按「异执行器新会话 → 同执行器全新会话」优先级定向复验原反例与回归，禁止自签、旧结论复用和重复开草稿（rv-1、rv-4）。
- FR-4: 共享既有重试预算且发布阶段默认最多定向修复 1 次，仍判红时干净停下并记录停止原因，恢复时对账并防止重复副作用（rv-4）。
- FR-5: 在接管、租约失效或提交漂移时保护现有工作，阻止迟到结果推进交付（rv-5）。

## 11. Non-Goals

不新增全局模型设置、独立 daemon、外部监控、自动合并或部署授权。不改具体业务仓库，不使用真实密钥，不替代一般 CI 修复或修改验收标准。

## 12. Risks And Follow-Ups

发现者可能偏向自己提出的修法，复验必须独立重放反例。旧执行器无法区分角色或证明会话来源时直接回退。缺少独立验证能力时报告阻塞。若后续观察到续传成本高于新会话，再按实际成功率、用量和人工介入次数评估顺序。回退时为新任务恢复原工作流版本，运行中的任务按原快照处理。

## 13. Decision Log

| ID | 问题 | Chosen | Rejected | Rationale |
|---|---|---|---|---|
| D-01 | 谁先修 | 有权限的发现者 | 总回原开发者 | 保留现场反例，减少重复定位。 |
| D-02 | 谁签发 | 新独立会话 | 验证时直接修改并自行通过 | 必须能证明最终提交经过独立复验。 |
| D-03 | 如何限制成本与防乒乓球 | 共享额度 + 发布阶段默认最多修 1 次 + 修完跳过重审 | 另设巡检服务或修完回跳审核 | 避免两套恢复机制争抢，断掉「审核 ↔ 复验」反复打回。 |
| D-04 | 双执行器下复验者选人 | 优先未参与本次修复的异执行器新会话，兜底同执行器全新会话 | 找不到第三个执行器直接阻塞 | 在保留独立会话边界的前提下，避免双执行器配置提前触发人工介入。 |
| D-05 | 耗尽额度仍判红如何收口 | 干净停下并交接现场 | 带红标强行建 Draft PR | 维持「PR 存在 ⟹ 复验已通过」契约，避免人工每次逐个核对 PR 状态。 |

### Final Reconciliation

- Interpretation: pending，待需求方确认。
- Public behavior and contracts: pending，实施后核对。
- Related PRD status: pending，交付前复查关联项。
- Requirements and risks: pending，待最终树验证。
- Reconciled differences: pending，按实际交付更新。

## Change Log

### 创建验证者接续修复需求
- Type: doc
- Before: 最终独立验证判红可能直接终止本轮交付。
- After: 定义发现者优先修复、新会话复验和有界停止规则。
- Reason: 减少已获得反例后仍需人工重新派工的情况。
- Impact: 首次验证、审核后复验、续传与交付恢复。
- Review: 待需求方确认。

### 收紧单向收敛规则、双执行器复验兜底与验收拆分
- Type: doc
- Before: 修复后重新进入可能改代码的审核；双执行器配置下复验选人易阻塞；`rv-1` 强绑定真模型多轮联动。
- After: 发布阶段修复后单向收敛（不回跳 `review`）、默认最多定向修复 1 次、仍判红干净停下交接；复验聚焦原反例与回归、明确红/黄门槛及三级复验选人兜底；明确 `publication-stages.json` 拆图与同 SHA 补证边界；将 `rv-1` 拆为确定性全链路状态机与真实 CLI 续传探针。
- Reason: 降低「审核 ↔ 复验」反复打回与双执行器误阻塞带来的人工介入，降低验收脆性。
- Impact: `publication-stages.json` 节点拓扑、复验选人与提示词范围、`rv-1` 验证方案。
- Review: 已与需求方对齐方案，待最终勾选 Part A 确认项。
