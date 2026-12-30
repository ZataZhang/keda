# PRD: 跨仓库协调合并：联合预检、顺序执行与失败恢复

- GitHub Issue: https://github.com/ZataZhang/keda/issues/802

> ✅ **交付前置**：P1-FEAT-20261228-032712-dependency-readiness-probes 和 P1-FEAT-20261228-032712-cross-repository-stack 均已合入主线并包含在本工作树基线中。以 §8 Delivery Dependencies 为准。

> ⬜ **验收状态**：未开工。以 §9 Acceptance Checklist 为准。

> Part A 供需求方确认，Part B 供实施与验证。以下案例描述预期，尚未执行。

## Feature Overview (功能一览)

需求见 §10，验收场景见 §1。

**现在**　现有合并队列按单个 PR 检查和执行。两个仓库需要一起变更时，首个 PR 合并后另一个可能失去资格。

**改动**　维护者预览一组 PR 的实际顺序、权限和阻塞项，明确批准后按顺序推进。中断时可查已完成部分并从核实过的位置恢复。

**范围**　只协调已授权的独立合并。允许出现部分完成，不承诺跨仓原子性，不自动回滚。

- **只读计划**（FR-1）输入稳定仓库身份、PR、目标分支及顺序，显示合并资格、具体阻塞、兼容要求和预计影响。
- **联合预检**（FR-2）所有成员具备有效权限、审查、CI、分支保护、最终来源验证与必要依赖后，显式批准固定计划。
- **按序合并**（FR-3）单写者逐项复查，携带预期 head 发起合并。
- **恢复**（FR-4）新进程对账后跳过已核实项。

# Part A · 人审层 (Review Layer)

## 1. Introduction & Goals

### Problem Statement

现有合并队列按单个 PR 检查和执行。两个仓库需要一起变更时，首个 PR 合并后另一个可能失去资格。维护者很难判断哪些仓库已经改变、哪些仍可安全继续。

### Interpretation (解读回显)

| 验证方式 | 输入 / 操作 | 期望观察到的结果 |
|---|---|---|
| 👀 人审 + 自动验证 | 三项中一项缺授权，或者审批后某个候选提交发生改变 | 只读预览不改变任何远端状态。首次合并前发现不符时整组零合并，并指出具体条件。 |
| 👀 人审 + 自动验证 | 第一步成功，第二步失败。随后演练远端成功但回包丢失 | 立即停止，保留第一步，第三步未执行。新进程对账后只继续未完成步骤，不自动回滚。 |
| 🤖 自动验证 | 另一队列同时尝试处理成员，随后取消计划 | 同一成员不得由两个执行者推进。取消保留已合入历史，未参与的普通任务继续。 |

以上行为样例直接成为验收条件。纠正样例时同步修改对应验证。

**我默默定了这些**

- 仅支持已注册且允许合并的 GitHub 仓库，首版每仓最多一个 PR。
- 计划必须明确指定顺序，默认只读预览。人工批准不替代各仓已有审查、保护和验证。
- 首版仅允许一个明确的协调者执行，有竞争者或控制权不明时停止。

**我理解为不做**

- 跨仓事务保证
- 强推或自动反向提交
- 自动发版和生产部署。

每个远端写入都是单独一次有条件的操作。系统只在当前步骤仍获授权时推进，并能说明已经发生的不可逆变化。

- [ ] 我确认这段解读与行为样例准确表达了我的需求。

### What The User Gets

一份明细同时列出已合入的提交、未执行的 PR、停在哪一步、恢复需要重新核对的条件。

### Measurable Objectives

- 只读预览不改变任何远端状态。首次合并前发现不符时整组零合并，并指出具体条件。
- 立即停止，保留第一步，第三步未执行。新进程对账后只继续未完成步骤，不自动回滚。
- 同一成员不得由两个执行者推进。取消保留已合入历史，未参与的普通任务继续。

## 2. Human Review Map (介入与风险地图)

### 首个仓库已经改变而后续失败时怎么办？

建议先联合预检，每一步再核实版本和授权。失败后保留已合入结果，停止剩余步骤。身份、内容或顺序变更要重新批准，不能自动替用户撤销线上变更。

- [ ] 请确认：是否要求显式批准整组计划，遇到部分成功时停止并核对远端，禁止自动回滚和盲重试？

**验收**　第二步失败后第一步仍保留，第三步没有执行；修复并获准续跑后已完成项不会再次写入。

### 自动门禁

同一成员不得由两个执行者推进。取消保留已合入历史，未参与的普通任务继续。

### 本次明确不涉及

跨仓事务保证、强推或自动反向提交、自动发版和生产部署。

## 3. Usage And Impact After Implementation

交付负责人先查看只读计划和兼容窗口，再明确批准。各仓审查人仍按原流程验收。接管者核查托管记录、更新失败项、重新批准变动部分后继续。

### Impact On Existing Behavior

未参加计划的单仓 PR 走原队列。加入计划不赋予合并权限，任何成员缺权限都阻止首次写入。

## 4. Requirement Shape

- Actor — 交付负责人、各仓审查人和故障接管者
- Trigger — 一组相互兼容的变更需要按既定顺序合入。
- Expected behavior — 第二步失败后第一步仍保留，第三步没有执行；修复并获准续跑后已完成项不会再次写入。
- Scope boundary — 只协调已授权的独立合并。允许出现部分完成，不承诺跨仓原子性，不自动回滚。

# Part B · 执行器层 (Build Layer)

## 5. Repository Context And Architecture Fit

`src/backend/core/use_cases/agent_runner_merge_queue.py` 的 process_merge_queue 与 _process_one 处理单项合并。`agent_runner_merge_queue_readiness.py` 与 `agent_runner_merge_authorization.py` 已有资格判断，`infrastructure/github_pr_ops.py` 负责托管操作。核查预检中可能改变 Draft、签核或标签的路径。

## 6. Recommendation

### Proposed Solution Summary (实现机制)

为现有合并队列增加明确受控的计划与恢复入口，复用单项授权及托管调用。先建立整组可恢复记录，再按顺序提交受当前 head 约束的合并。

### Alternatives Considered

- 保证采用「可追溯的顺序合并」。放弃「宣称跨仓事务」。不同远端缺少共用事务。
- 授权采用「固定成员与提交的单独批准」。放弃「从 ready 标签推断授权」。开始开发不等于允许合并。
- 失败采用「停止并核对远端」。放弃「失败立即反向提交」。自动撤销可能破坏已依赖的提交。

## 7. Implementation Guide

> This section is a living implementation guide based on current repository analysis. If implementation discovers additional affected files, hidden dependencies, edge cases, or a better path, update this PRD before proceeding.

### 7.1 Core Logic

1. 提供 CLI 只读计划、显式执行、状态、恢复和取消入口，具体命名以实际 CLI 规范为准。输入来自已注册仓库，不从 PR 文字执行命令。排除重复仓库、歧义、依赖环和互斥顺序。核查中间版本可兼容。若组内存在必须先合入或上线才能完成的硬条件，拆成多次计划，不能把计划内顺序当作已满足。

2. 只读预检所有 PR 的 base、head、目标仓库、审批与当前 checks、人工确认要求、最终来源和可用性。不得调用会自动勾选、改 Draft、发评论或排队的副作用路径。预览列影响、每仓失败原因和不能自动回退的边界，审批绑定有序成员、仓库授权、base/head、策略版本和计划摘要。任何成员不符合条件则零合并。

3. 执行前获取可恢复的唯一协调权并对成员设置各仓调度者均可识别的保留状态。遵循原仓自动合并与人工授权策略。其他旧客户端、远端原生自动合并或竞争调度者无法互斥时拒绝开始。预留失败释放自有预留。不得阻止人工接管。私有成员信息只保存在批准范围。

4. 每步先持久化带唯一编号的意图，再重新检查授权、计划摘要、基线和当前 PR，使用托管端 expected head 限制。远端证实已合入指定目标后记录 merge SHA，才能继续。不能保证远端 base 原子锁定，发现漂移立即停止。有人抢先合并时单独标识并复核归属，不能冒认本次成功。

5. 崩溃、超时和重启先远端对账。响应未知不重发。确认已完成的步骤不重复，明确未发生的失败须经显式续跑。内容、授权或顺序发生变化须重新预检和批准剩余计划。暂停与取消不触碰已合入历史。停止后未完成成员保持可见阻塞，明确解除协调后才回到普通队列。输出逐步结果和必要的手动恢复指引。

实施时同步验证三条链路。rv-1 对应 FR-1、FR-2，rv-2 对应 FR-3、FR-4，rv-3 覆盖抢占与旧流程。 保持既有单仓用法。记录增量耗时、外部请求数及人工接管次数，证据不足不推断规模收益。

### 7.2 Change Impact Tree

- CLI → 核心合并编排和只读检查 → 现有托管端口。复用本地运行记录保存计划、步骤及事件，使用已有持久化适配器。若需变更表结构先补齐迁移、回退和数据核对方案。
- 监督及单仓队列 → 检查受控成员状态，禁止重复推进。旧记录缺计划时保持单仓语义。
- No frontend impact。首版使用 CLI 文本、JSON 和脱敏审计报告，不新增 Console 控制项。
- 更新 docs/guides/agent-runner.md、相关 CLI 帮助、随包 kedacode-operator 和测试。遵循 API → core → engines → infrastructure 边界，核心判断不直接访问网络或操作凭据。沿用 macOS 与 Windows 支持范围。

实施进度：已增加 `kc pr coordinate plan` 和 GitHub 只读元数据端口。该入口目前明确报告不可执行；令牌有效权限、完整审查与保护、本地验证、禁改扫描、成员预留、审批、执行及恢复仍待实现。不能把预览摘要当作批准记录。现有本机 daemon 锁及恢复账本不能证明跨机器成员互斥，继续实现前需为所有可写入口设计共享且可恢复的协调权，并在旧客户端或控制权不可核实时阻塞。

### 7.3 Executor Drift Guard

先在仓库根目录核对所有调用点与配置覆盖，特别检查恢复和旁路。若路径移动，按语义追踪并先更新本节。禁止为负控向生产应用添加开关。

```sh
rg -n 'process_merge_queue|can_auto_merge_issue|ensure_pull_request_ready|merge_pull_request|_apply_auto_sign_off' src/backend tests
```

### 7.4 Flow Or Architecture Diagram

```mermaid
flowchart TD
    A[只读预检] --> B[批准固定计划] --> C[预留并复查]
    C --> D[执行一步并对账]
    D -->|成功且还有成员| C
    D -->|失败或未知| E[停止并保存现场] --> F[人工核实后恢复]
    F --> C
    D -->|全部核实| G[完成]
```

```mermaid
erDiagram
    PLAN ||--|{ STEP : orders
    PLAN ||--o{ APPROVAL : binds
    STEP ||--o{ ATTEMPT : records
    ATTEMPT ||--o| REMOTE_RESULT : reconciles
```

### 7.5 Risk Classification Register

| 变更点 | 最高风险与原因 | 介入方式 | 可判失败的检查 |
|---|---|---|---|
| 三项中一项缺授权，或者审批后某个候选提交发生改变 | R3 · 权限或并发错误可导致越权或错误交付 | 负责人确认边界，独立复核 | rv-1 · 任一项被合并、预览改变标签或签核即失败 |
| 第一步成功，第二步失败。随后演练远端成功但回包丢失 | R3 · 权限或并发错误可导致越权或错误交付 | 负责人确认边界，独立复核 | rv-2 · 重复提交、第三步提前执行或误报全部成功即失败 |
| 另一队列同时尝试处理成员，随后取消计划 | R3 · 权限或并发错误可导致越权或错误交付 | 执行者与自动验证 | rv-3 · 重复远端写入、绕过预留或阻断无关任务即失败 |
| 指南与入口 | R0 · 使用说明 | 执行者 | 按指南从干净环境复现首项，缺入口即失败 |

### 7.6 Realistic Validation Plan

提供可移植的双仓隔离样例 alpha、beta（必要时增加 gamma），使用独立主目录、注册表、Git 远端和临时凭据。任务编号由样例预置。真实命令仅对样例执行，结束后清理本次进程及临时资源。使用三个本地 bare 远端和托管协议样例，每个仓库一条 PR。通过实际安装的 CLI 帮助找到新增计划入口，依次预览、批准、执行、停止与恢复。交付时补入最终可执行命令。让协议端对真实 Git 完成合并后断开连接，核对所有请求与目标提交。不得在日常仓库演练。 托管服务可用且另有授权时补充沙箱实测，协议替身不得声称验证了真实托管服务。

下列均阻塞验收。按先负控、再正例的顺序收集，在独立环境中恢复样例。禁止向日常账号、队列或生产站点写入。每项用对应编号单独记录，标明替身边界和未覆盖面。

```yaml
- id: rv-1
  behavior: "三项中一项缺授权，或者审批后某个候选提交发生改变"
  reviewer: human
  real_entry: "kc --help → 新增协调合并 CLI → 选择 alpha、beta、gamma 三项并预览，审批后执行"
  expected: "只读预览不改变任何远端状态。首次合并前发现不符时整组零合并，并指出具体条件。"
  mock_boundary: "真实 CLI、计划持久化、Git、进程竞争和授权检查。仅托管网络用本地协议替身，写入真实隔离 Git 远端，模拟限流及丢包。"
  tier: R3
  test_layer: e2e
  required_for_acceptance: true
  presentation: "tasks/evidence/P2-FEAT-20261228-032712-coordinated-merge/rv-1.md，核对审批摘要和零写入预览"
  critical_value_source: "三仓实际 PR 状态、授权与审批摘要、远端目标 refs 和写入明细"
  must_cross: "CLI → 全组预检 → 审批绑定 → 互斥与复核 → 远端合并 → 重启对账"
  forbidden_bypasses: "仅看日志自报成功、伪造权限、直接写计划终态或跳过普通队列"
  fresh_state_probe: "独立进程读取实际远端历史与请求计数，对照恢复前后逐步记录和批准版本"
  final_tree_evidence: "保存候选提交、实际树摘要、配置、脱敏事件与输入版本。最后一次相关变更后重采本项并废弃旧结论。"
  negative_control: "审批后替换第三项 head 并撤回权限，核对全部目标 refs"
  expected_fail: "任一项被合并、预览改变标签或签核即失败"
- id: rv-2
  behavior: "第一步成功，第二步失败。随后演练远端成功但回包丢失"
  reviewer: human
  real_entry: "协调合并 CLI 实际执行入口 → 第二项失败 → 新进程查询并显式恢复"
  expected: "立即停止，保留第一步，第三步未执行。新进程对账后只继续未完成步骤，不自动回滚。"
  mock_boundary: "真实 CLI、计划持久化、Git、进程竞争和授权检查。仅托管网络用本地协议替身，写入真实隔离 Git 远端，模拟限流及丢包。"
  tier: R3
  test_layer: e2e
  required_for_acceptance: true
  presentation: "tasks/evidence/P2-FEAT-20261228-032712-coordinated-merge/rv-2.md，检查第二步两种结果与首次写入次数"
  critical_value_source: "三仓实际 PR 状态、授权与审批摘要、远端目标 refs 和写入明细"
  must_cross: "CLI → 全组预检 → 审批绑定 → 互斥与复核 → 远端合并 → 重启对账"
  forbidden_bypasses: "仅看日志自报成功、伪造权限、直接写计划终态或跳过普通队列"
  fresh_state_probe: "独立进程读取实际远端历史与请求计数，对照恢复前后逐步记录和批准版本"
  final_tree_evidence: "保存候选提交、实际树摘要、配置、脱敏事件与输入版本。最后一次相关变更后重采本项并废弃旧结论。"
  negative_control: "第二步真实合并后丢弃回包并终止本地进程"
  expected_fail: "重复提交、第三步提前执行或误报全部成功即失败"
- id: rv-3
  behavior: "另一队列同时尝试处理成员，随后取消计划"
  reviewer: verifier
  real_entry: "kc daemon --repo-id beta 与协调合并 CLI 并发，核对本仓普通队列和受控成员"
  expected: "同一成员不得由两个执行者推进。取消保留已合入历史，未参与的普通任务继续。"
  mock_boundary: "真实 CLI、计划持久化、Git、进程竞争和授权检查。仅托管网络用本地协议替身，写入真实隔离 Git 远端，模拟限流及丢包。"
  tier: R3
  test_layer: e2e
  required_for_acceptance: true
  critical_value_source: "三仓实际 PR 状态、授权与审批摘要、远端目标 refs 和写入明细"
  must_cross: "CLI → 全组预检 → 审批绑定 → 互斥与复核 → 远端合并 → 重启对账"
  forbidden_bypasses: "仅看日志自报成功、伪造权限、直接写计划终态或跳过普通队列"
  fresh_state_probe: "独立进程读取实际远端历史与请求计数，对照恢复前后逐步记录和批准版本"
  final_tree_evidence: "保存候选提交、实际树摘要、配置、脱敏事件与输入版本。最后一次相关变更后重采本项并废弃旧结论。"
  negative_control: "并发启动普通队列与第二协调者，检查任务预留和请求数"
  expected_fail: "重复远端写入、绕过预留或阻断无关任务即失败"
```

## 8. Delivery Dependencies

- Depends on tasks/issues:
  - P1-FEAT-20261228-032712-dependency-readiness-probes
  - P1-FEAT-20261228-032712-cross-repository-stack
- Gate type: hard
- Sequence: via-main
- Notes: 等待上述上游全部合入目标 main，确认合并记录后从更新后的 main 创建任务分支。若上游只关闭未合入，报告阻塞，不在旧接口上实现。吸收最新变更后复跑 §7.6，再按独立 PR 交付。

## 9. Acceptance Checklist

### 9.1 人读呈递区（Human Review Surface）

**主演示脚本**

1. 查看三项预检，撤掉其中一项授权，确认没有仓库被合并。
2. 在隔离环境让第二步失败，核对第一步保留、第三步未开始。
3. 恢复后对照远端提交和请求次数，确认第一步没有重复。

以下为实施后应交付的本地入口，当前尚未生成。

| 要观察的结果 | 打开证据 | 快速自查 |
|---|---|---|
| 只读预览不改变任何远端状态。首次合并前发现不符时整组零合并，并指出具体条件。 | `open tasks/evidence/P2-FEAT-20261228-032712-coordinated-merge/human-review-checklist.html` | 第 1 项，核对审批摘要和零写入预览 |
| 立即停止，保留第一步，第三步未执行。新进程对账后只继续未完成步骤，不自动回滚。 | `open tasks/evidence/P2-FEAT-20261228-032712-coordinated-merge/human-review-checklist.html` | 第 2 项，检查第二步两种结果与首次写入次数 |

rv-3 由 verifier 复核，仅失败时展开。交付时在本节和证据报告内嵌所有静态图，标注来源、验证层级及受限范围，前端逐状态并排呈现设计目标与真实结果。CLI 与后台结果提供可读的脱敏记录。

### 9.2 Acceptance Evidence Package

在 `tasks/evidence/P2-FEAT-20261228-032712-coordinated-merge/` 按风险先呈递 rv-1.md、rv-2.md 和原始对照，再提供 rv-3.md。折叠低风险日志。提供同名 PRD 的 verification-plan、evidence-report、verifier-report 三份 Markdown，证据报告以人审导航开头，记录最终树和命令。原图仅在获准边界内呈递。

### Human-Confirmed

- [ ] 核对 §9.1 两项对照，确认「首个仓库已经改变而后续失败时怎么办？」的执行符合 §2 的选择（rv-1.md、rv-2.md）。

### Architecture Acceptance

- [ ] 对照 §7.2 的实际调用链和变更清单，核实复用边界、未改入口及兼容行为，附 evidence-report。

### Dependency Acceptance

- [ ] 按 §8 核对来源版本、开工条件与交付顺序，记录到 verification-plan。

### Behavior Acceptance

- [ ] 只读预览不改变任何远端状态。首次合并前发现不符时整组零合并，并指出具体条件。（rv-1.md）
- [ ] 立即停止，保留第一步，第三步未执行。新进程对账后只继续未完成步骤，不自动回滚。（rv-2.md）
- [ ] 同一成员不得由两个执行者推进。取消保留已合入历史，未参与的普通任务继续。（rv-3.md）

### Documentation Acceptance

- [ ] 按 §7.2 更新指南和相关导航，记录复现步骤、停用办法与隐私限制，核对文档构建结果。

### Validation Acceptance

- [ ] 从 §7.6 指定真实入口完成所有场景及负控，记录最后一次变更后的证据。代码改动运行 `just test`，文档执行 `uv run mkdocs build --strict`。
- [ ] 独立复核最终版本。能力或环境故障记 REVIEW_INCIDENT / INCONCLUSIVE，不能算作产品失败或通过。仅 BLOCKER 触发返工，最多两轮验证。

### Delivery Readiness

- [ ] 完成 Final Reconciliation，按证据勾选执行侧项目。PR 呈递 §9.1 原文与证据，未发 PR 时在交付消息原样呈递。真实阻塞按仓库规则记录原因和补验安排。

## 10. Functional Requirements

- FR-1: **只读计划**　输入稳定仓库身份、PR、目标分支及顺序，显示合并资格、具体阻塞、兼容要求和预计影响。预览不改远端状态。

- FR-2: **联合预检**　所有成员具备有效权限、审查、CI、分支保护、最终来源验证与必要依赖后，显式批准固定计划。禁止其他 KC 自动队列绕过计划。

- FR-3: **按序合并**　单写者逐项复查，携带预期 head 发起合并。遇漂移、授权撤销、未知响应或失败立即停止并保存分项事实。

- FR-4: **恢复**　新进程对账后跳过已核实项。只允许显式续跑已满足条件的剩余步骤。输出脱敏审计、人工处置与取消结果。

## 11. Non-Goals

跨仓事务保证、强推或自动反向提交、自动发版和生产部署。

## 12. Risks And Follow-Ups

托管系统不提供跨仓事务。跨版本不兼容时拒绝组合。保留已完成历史和隔离审计，不把未知响应当失败重发。停用前须先对账并明确解除剩余预留。

## 13. Decision Log

| ID | 决策 | 采用 | 放弃 | 理由 |
|---|---|---|---|---|
| D-01 | 保证 | 可追溯的顺序合并 | 宣称跨仓事务 | 不同远端缺少共用事务。 |
| D-02 | 授权 | 固定成员与提交的单独批准 | 从 ready 标签推断授权 | 开始开发不等于允许合并。 |
| D-03 | 失败 | 停止并核对远端 | 失败立即反向提交 | 自动撤销可能破坏已依赖的提交。 |

### Final Reconciliation

- Interpretation: 待实施后回核 §1 与 §2。
- Public behavior and contracts: 待核实际入口、兼容与失败分支。
- Related PRD status: 待核 §8 的实际交付记录。
- Requirements and risks: 待核 §10、风险、决策及功能一览。

## Change Log

### 依赖基线与只读预览进度
- Type: implementation
- Before: 两项前置尚待核实，协调计划没有 CLI 入口。
- After: 两项前置已合入 main；增加不授权执行的只读预览，并明确列出未完成门禁。
- Reason: 接续 #802 的已授权实施，同时避免把不完整检查视为合并资格。
- Impact: 验收标准不变；审批、协调执行与全部 rv 场景仍未完成。
- Review: 保留 §1、§2 和最终人工验收的原有待确认框。

### 首次起草
- Type: scope
- Before: 现有合并队列按单个 PR 检查和执行。两个仓库需要一起变更时，首个 PR 合并后另一个可能失去资格。
- After: 维护者预览一组 PR 的实际顺序、权限和阻塞项，明确批准后按顺序推进。中断时可查已完成部分并从核实过的位置恢复。
- Reason: 不同远端缺少共用事务。
- Impact: 只协调已授权的独立合并。允许出现部分完成，不承诺跨仓原子性，不自动回滚。
- Review: 需求方向已确认，具体选择与最终验收保持未勾选。
