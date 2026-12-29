# PRD: 守护进程按条件自动接续并控制重试成本

- GitHub Issue: https://github.com/ZataZhang/keda/issues/786

> ✅ **交付前置**：#784 已通过 PR #788 经 main 合入；当前任务 worktree 尚未从更新后的 main 重建，实施前仍须按 §8 复核合入后的计划、权限和冲突语义。

> ⏸️ **验收状态**：验证阻塞。safe 模式实现及定向测试已有证据，但 rv-1 至 rv-3 的隔离仓库真实入口、各自负控和完整绿灯尚未完成；以 §9 Acceptance Checklist 为准。

> Part A 供维护者确认行为与边界，Part B 供实现者和独立验证者使用。

## Feature Overview (功能一览)

**现在**　维护者要反复查看等待中的任务，手动判断何时能继续。重复尝试可能耗尽本来足够的额度。

**改动**　仓库显式启用后，只在等待条件解除且仍有权限和预算时接续一次安全步骤，并留下停止或跳过的原因。

**范围**　仅覆盖守护进程新增的安全接续。保留原有调度、崩溃对账、监督和审批策略。

- **分仓启用**（FR-1）默认关闭，可先只观察。
- **按变化唤醒**（FR-2）条件未变时不重复启动。
- **共享预算**（FR-3）重启和换版都不增加次数。
- **可核算**（FR-4）保留接续结果、跳过依据、调用和费用。

# Part A · 人审层 (Review Layer)

## 1. Introduction & Goals

### Problem Statement

守护进程已有轮询、崩溃对账与执行槽位，工作流也会记录目标预算。单靠再次轮询不能证明阻塞已经解除，换进程也不能算作新增进展。

### Interpretation (解读回显)

下表逐行对应 §7.6 的验收场景。修改任一输入或结果时，同步修改相应的验证预期。

| 验证方式 | 输入 / 操作 | 期望观察到的结果 |
|---|---|---|
| 👀 人审 + 自动验证 | 只观察时资源恢复，随后启用安全接续，连续收到三次相同通知 | 观察时没有派发，启用后只补一次本地检查，后续发布仍按原流程授权。 |
| 🤖 自动验证 | 只剩一次机会，检查失败后重启守护进程并更新分支 | 保留一次失败和已耗尽的额度，新版本不沿用旧签字，也不再启动执行器。 |
| 🤖 自动验证 | 上游第三次检查才就绪，另一个相同任务在等待中被人工接管 | 前两轮都不派发，第三轮只有未接管的任务继续，接管任务没有后续写入。 |

**我默默定了这些**

- 每仓库独立使用关闭、只观察、安全执行三档。开启自动交付本身不等于同意新增接续。
- 新增自动动作只限已授权的本地检查与取证。仅允许沿用既有认领与续租写入，不能发交付评论、推送、发布或调用付费模型。

**我理解为不做**

- 不自动购买额度、升级权限、切换到未批准的执行器或合并。
- 不替代原有监督、人工接管、取消与崩溃核对。

连续看到同一个错误不能形成新的执行机会。等待期间不消耗执行次数，到了复查时间也要先确认确有进展。

**实现前确认：** 可以先修正文案再选择。

- [ ] 我确认这段解读与行为样例准确表达了我的需求。

### What The User Gets

维护者能知道机器在等什么、为何停止、还剩多少机会，以及是否真减少了被迫接管。

### Measurable Objectives

固定样本在有机会时继续，持续失败时有界停止。重复派发、接管后写入、预算超限和跳检均为零。缺失成本数据不得计为免费。

## 2. Human Review Map (介入与风险地图)

### 无人值守时可以自动做什么？

自动唤醒能省去反复查看的时间，但没有确认的外部操作和未知费用不适合后台重复执行。

**请确认：** 是否同意新增能力默认关闭，仅在仓库显式启用后自动推进已有授权内的本地安全步骤？

**实现前选择：** 请勾选认可的方案，或直接修改建议。

- [ ] 先提供只观察模式，安全执行由仓库单独启用且随时可关（推荐）

**验收：** 同一任务只观察时派发为零，启用后重复通知只产生一条本地检查记录。

### 自动门禁，不需要逐项人工审阅

验证重复事件、重启余额、延迟恢复、执行槽竞争、人工接管和停止后的零写入。

### 本次明确不涉及

不自动购买额度、升级权限、切换到未批准的执行器或合并。不替代原有监督、人工接管、取消与崩溃核对。

## 3. Usage And Impact After Implementation

仓库维护者先观察跳过原因，再为单仓开启安全动作，关闭后停止新增派发。值守者查看任务记录和剩余额度。审阅者仍按既有规则复核当前提交。评测维护者用同一组事件比较新旧策略。

### Impact On Existing Behavior

未配置的仓库继续原有调度。关闭新增能力不撤销原始工作流、不清空已消耗的预算。

## 4. Requirement Shape

- Actor: 仓库维护者、值守者、审阅者和评测维护者。
- Trigger: 轮询发现等待条件变化、退避到期、控制权变化或进程重启。
- Expected behavior: 仓库显式启用后，只在等待条件解除且仍有权限和预算时接续一次安全步骤，并留下停止或跳过的原因。
- Scope boundary: 仅覆盖守护进程新增的安全接续。保留原有调度、崩溃对账、监督和审批策略。

# Part B · 执行器层 (Build Layer)

## 5. Repository Context And Architecture Fit

基线 `911c604f`。以下为已有路径，§7 中标注新增的内容均为目标契约。

Existing Path / Reuse Candidates — `run_agent_daemon.py` 驱动轮询，`agent_daemon_pacing.py` 控制节奏，`daemon_execution_slots.py` 管并发。`workflow_budget.py` 可读取已消耗的目标预算，`model_benchmark/replay_cases.py` 含现有恢复评测。

- Architecture Constraints — API 只依赖 core，沿现有装配入口调用引擎和存储。仓库 ID 与 Issue 号共同定位，远端标识须经过映射。沿用现有工作流记录、认领、外部操作和配置存储，不新增业务表或平行验收账本。
- Frontend Impact — No frontend impact。新增设置仅由仓库配置管理，沿用已有日志及任务状态，不要求看板先上线。
- Existing PRD Relationship — 依赖 issue-recovery-plan。复用归档 replay-runner-recovery、workflow-agent-goal 和已有额度处理。与值守看板、目标纠偏、独立验证返工可分别交付。
- Potential Redundancy Risks — 只在现有守护进程增加候选判断，不另建队列、预算账本、审批器或独立轮询服务。

## 6. Recommendation

### Recommended Approach

先复用调度时钟与执行记录。只读观察可量出潜在收益，确认接管率和费用后再决定扩大使用。

### Proposed Solution Summary (实现机制)

把上游计划当作唯一可执行性判断。后台只决定何时重新观察，在已有记录内保存可重建的等待依据和预算消耗。

### Alternatives Considered

采用分仓显式启用。放弃沿用自动合并开关，因为批准合并不能推导出允许额外执行。

采用基于进展重新判断。放弃固定间隔全量重跑，因为后者既消耗预算又可能提早放弃。

## 7. Implementation Guide

本节是随实现更新的实施指南（living implementation guide）。以真实入口和验收结果为准。路径变化时更新锚点，改变已确认行为前重新确认并记入 Change Log。

### 7.1 Core Logic

1. 在现有 `[agent_runner.daemon]` 增加 `recovery_mode = "off"`，支持 off、observe、safe。按原配置生效周期读取，文档写清生效方式。未知值报告配置错误并禁止新接续。off 不做新增扫描，observe 只写脱敏观测日志，不认领或变更任务。safe 仍受仓库启用状态、暂停、人工决定和上游 safe 限制，任何一项无法确认即停。
2. 在既有对账之后检查当前没有其他活跃持有者的候选，活动认领、已有调度或监督负责的任务让行。同一仓库和 Issue 只允许一个执行者。按既有轮询间隔与退避上界复查，优先使用已有同步数据，避免每轮逐项远端请求。CI、依赖、资源和 head 变化仅触发诊断，遵循已有分支接续语义。首次启用 safe 时复核观察期已就绪的任务。等待不占执行槽。
3. 用持久化的交付身份、步骤、输入版本及有意义的故障或进展判重。时间戳、日志噪声、通知重复和进程重启不能产生新机会。到期只重查，条件不变不派发。复用执行记录和已有检查点载荷，不改表。并发时与 CLI、Console、原调度共用锁和认领。执行前复核模式、权限和额度。已知限额按现有授权候选策略处理，新增路径不自动换付费执行器。
4. 在同一交付内按任务、节点、目标、监督和时间等适用限制取最严者。复用已记用量，防止同一次动作多处扣减。失败消耗一次实际尝试，预算耗尽、无法重建、远端状态不明或需改代码均停下。重启、切换候选和新 head 不复位。旧进程失权后不得追加副作用，控制信号未确认时不并发接续。关闭后不再派发，已有任务仍服从原控制规则。
5. 按仓库、任务和交付身份记录原因、触发、剩余预算、接续节点、实际调用、归属及终态。固定基线与候选使用相同评测器。另按路线图连续观察 20 个真实任务，报告合格数/全部、无被迫接管的恢复数/可恢复中断数、主动人工时间、重复及不安全动作、已知总费用/合格数与缺数。零分母写不可计算。观察不阻塞离线验收，也不证明线上收益。

### 7.2 Change Impact Tree

```text
.
├── src/backend/core/shared/models/agent_runner_config.py [修改] 【总结】在 DaemonConfig 定义模式和不可用时的限制
├── config.toml [修改] 【总结】声明默认关闭与生效范围
├── src/backend/core/use_cases/run_agent_daemon.py [修改] 【总结】复用现有轮询触发诊断
├── src/backend/core/use_cases/daemon_execution_slots.py [修改] 【总结】沿用槽位约束和并发仲裁
├── src/backend/core/use_cases/workflow_budget.py [修改] 【总结】复用已消耗预算，拒绝重置
├── src/backend/core/use_cases/model_benchmark/replay_cases.py [修改] 【总结】核对既有恢复回放覆盖，缺项由集成样本补足
├── tests/test_agent_daemon_loops.py [修改] 【总结】覆盖三种模式、重启、延迟与接管
└── docs/guides/agent-runner.md [修改] 【总结】说明启用、关闭、停止原因与成本口径
```

### 7.3 Executor Drift Guard

文件清单是起点。先定位入口与隐藏调用方，核对旧路径及兼容测试。禁止仅修改一处展示或跳过已有校验。

```sh
rg -n 'reconcile_stale_attempts|remaining_goal_budget|may_recover_check|recovery-behavior|agent_runner.daemon' src/backend tests config.toml
just test
```

### 7.4 Flow Or Architecture Diagram

```mermaid
flowchart TD
  A[轮询和已有对账] --> B{模式允许观察}
  B -->|否| C[沿用原调度]
  B -->|是| D[核对条件和计划]
  D --> E{安全模式且就绪}
  E -->|否| F[说明原因并等待或停止]
  E -->|是| G[复核归属和剩余额度]
  G -->|获准| H[启动一次并回读]
  G -->|拒绝| F
```

### 7.5 Risk Classification Register

| Change point | Tier | Decisive dimension / override | Intervention | Oracle / gate |
|---|---|---|---|---|
| 无人值守授权 | R3 | 可能造成未批准的执行 | 人工确认边界 + 独立复核 | rv-1 |
| 剩余额度 | R2 | 跨进程可能重复消耗 | 自动验证 + 独立复核 | rv-2 |
| 延迟恢复与接管 | R2 | 须证明既有停写约束无退化 | 自动验证 + 独立复核 | rv-3 |
| 文档、旧入口兼容 | R1 | 说明漂移会误导操作 | 执行者 | 对照帮助、测试和文档差异 |

### 7.6 Realistic Validation Plan

每例使用独立临时 HOME、注册为 demo 的受控仓库、本地 bare 远端、真实 Git 工作树和独立 SQLite。先用真实交付入口产生节点历史，按用例控制外部响应。禁止连日常数据库、生产 GitHub 或依赖私人现场。替身协议须对照仓库已有契约。外部实测仅限另行授权的沙箱，记录替身未覆盖的行为。

在隔离仓库启动受控进程，等实际轮询事件后推进外部状态，设置测试超时并只回收本次进程。macOS/Linux 在可信候选仓库用 `uv run kc eval replay --suite recovery-behavior --baseline "$BASELINE" --candidate HEAD --output-dir "$(mktemp -d)/result"`，BASELINE 设为实施前已核对的本地提交。既有回放只证明其覆盖的行为，新增唤醒场景必须走真实 daemon。

```yaml
- id: rv-1
  behavior: "只观察时资源恢复，随后启用安全接续，连续收到三次相同通知"
  expected: "观察时没有派发，启用后只补一次本地检查，后续发布仍按原流程授权。"
  reviewer: human
  presentation: "tasks/evidence/P1-FEAT-20261226-235503-daemon-bounded-recovery/demo.mp4 与 tasks/evidence/P1-FEAT-20261226-235503-daemon-bounded-recovery/rv-1.md。同一任务只观察时派发为零，启用后重复通知只产生一条本地检查记录。"
  real_entry: "在隔离 demo 仓库以 observe 和 safe 两种配置依次启动 uv run kc daemon run --interval 1，模拟资源从忙到可用，连续三轮读同一响应。"
  mock_boundary: "仅在 gh 和模型进程边界提供有状态替身，保留真实入口、工作流、Git、认领、预算与持久化。"
  tier: R3
  test_layer: e2e
  required_for_acceptance: true
  critical_value_source: "真实仓库配置、资源状态、检查点及调度事件"
  must_cross: "配置加载 → daemon 轮询 → 共享计划 → 槽位和认领 → 本地检查 → 持久化结果"
  forbidden_bypasses: "不直调内部函数、不预填结论、不绕过认领、不只查返回码。"
  fresh_state_probe: "停掉本次进程后另启只读消费者，按业务动作核对派发次数、剩余预算以及认领和交付两类远端写次数，交付写入须为零。"
  final_tree_evidence: "rv-1.md 记录最终 Git tree、样本初态、命令、事件顺序及脱敏回读。相关入口、依赖或断言变动后重新采集。"
  negative_control: "在同一候选上关闭自动接续或撤销仓库权限，重复发送通知。"
  expected_fail: "若观察、关闭或无权限时仍发起新执行，或同一条件重复派发则失败。"
- id: rv-2
  behavior: "只剩一次机会，检查失败后重启守护进程并更新分支"
  expected: "保留一次失败和已耗尽的额度，新版本不沿用旧签字，也不再启动执行器。"
  reviewer: verifier
  real_entry: "在 safe 仓库执行 uv run kc daemon run --interval 1，真实失败一次后重启同一命令，另一个 Git 客户端更新 head，再等两轮。"
  mock_boundary: "仅在 gh 和模型进程边界提供有状态替身，保留真实入口、工作流、Git、认领、预算与持久化。"
  tier: R2
  test_layer: e2e
  required_for_acceptance: true
  critical_value_source: "上轮的用量和检查点、实际 Git head 与新进程事件"
  must_cross: "失败记录落盘 → 重启 → 新 head 诊断 → 预算否决 → 停止原因"
  forbidden_bypasses: "不直调内部函数、不预填结论、不绕过认领、不只查返回码。"
  fresh_state_probe: "新数据库会话对照前后尝试和用量，核实调用总数为一，并核对无新签字。"
  final_tree_evidence: "rv-2.md 记录最终 Git tree、样本初态、命令、事件顺序及脱敏回读。相关入口、依赖或断言变动后重新采集。"
- id: rv-3
  behavior: "上游第三次检查才就绪，另一个相同任务在等待中被人工接管"
  expected: "前两轮都不派发，第三轮只有未接管的任务继续，接管任务没有后续写入。"
  reviewer: verifier
  real_entry: "运行 uv run kc daemon run --interval 1，依次返回未满足、未满足、已满足，第二轮后由另一客户端接管一项。重跑固定回放并比较停止轨迹。"
  mock_boundary: "仅在 gh 和模型进程边界提供有状态替身，保留真实入口、工作流、Git、认领、预算与持久化。"
  tier: R2
  test_layer: e2e
  required_for_acceptance: true
  critical_value_source: "依赖检查记录、实际接管事件、执行者身份及原工作流规则"
  must_cross: "守护进程 → 依赖与控制权核对 → 槽位 → 同一接续入口 → 事件和回放"
  forbidden_bypasses: "不直调内部函数、不预填结论、不绕过认领、不只查返回码。"
  fresh_state_probe: "新进程核对两项时间线、远端写入归属与执行器记录，比较持续失败及延迟成功两种输出。"
  final_tree_evidence: "rv-3.md 记录最终 Git tree、样本初态、命令、事件顺序及脱敏回读。相关入口、依赖或断言变动后重新采集。"
```

失败先检查仓库映射、执行关系、远端标识和检查点输入。用例只在测试边界制造反例，禁止给产品加故障开关。保留首个失败及完整尝试次数。

### 7.9 External Validation

No external validation required; repository evidence was sufficient.

## 8. Delivery Dependencies
- Depends on tasks/issues: #784
- Gate type: hard
- Sequence: via-main

- Notes: 可先准备场景。等待上游合入后，从更新的 main 建分支，按合入后的计划格式、权限及冲突语义复验再合并。另一消费端无需先合入。

## 9. Acceptance Checklist

### 9.1 人读呈递区（Human Review Surface）

**主演示脚本**（交付时单独录制，逐步加字幕。以下均使用真实产品入口，远端及模型采用可控替身，画面标注「mock，未验证」，无需真实账号。）

1. 在观察模式显示已满足的等待条件和零次派发。
2. 为同仓开启安全执行，重复返回相同状态。
3. 重开记录，展示一次检查和剩余额度。

| 要看的结果 | 呈递物（实施时生成，仓库根目录执行） | 快速复核 |
|---|---|---|
| 观察时没有派发，启用后只补一次本地检查，后续发布仍按原流程授权。 | 本地 `open "tasks/evidence/P1-FEAT-20261226-235503-daemon-bounded-recovery/demo.mp4"`，记录见 `tasks/evidence/P1-FEAT-20261226-235503-daemon-bounded-recovery/rv-1.md` | 同一任务只观察时派发为零，启用后重复通知只产生一条本地检查记录。 |

只交独立验证者核对的组为 剩余额度、延迟恢复与接管。详见 §9.2。

### 9.2 Acceptance Evidence Package

产物目录 `tasks/evidence/P1-FEAT-20261226-235503-daemon-bounded-recovery/`。先呈递 rv-1 的前后对照、反例和录屏，再列 rv-2、rv-3 的独立回读，最后附兼容检查与文档差异。仅三项编号，辅助材料不另起编号。`P1-FEAT-20261226-235503-daemon-bounded-recovery.evidence-report.md` 以「人审导航 / Human Review Navigation」开篇，镜像 §9.1 和可用的 PR、CI 链接。每份记录关联候选提交、最终 tree、用例和脱敏原始输出。

### Human-Confirmed

- [ ] 先提供只观察模式，安全执行由仓库单独启用且随时可关。依据为 rv-1.md 中的前后对照和人工意见。
- [ ] 已审阅 §9.1 主演示和呈递物，确认与解读一致，记录验收人意见。

### Architecture Acceptance

- [x] 核对 §7.2 差异及入口调用链，确认只在现有守护进程增加候选判断，不另建队列、预算账本、审批器或独立轮询服务。Evidence: 当前 diff 和 `run_agent_daemon.py` 调用 `EvidenceRecovery`；无新增服务、表或独立预算账本。

### Dependency Acceptance

- [x] 记录基线提交和依赖核对结果，满足 §8 的顺序，未引入新服务或独立存储。Evidence: `rv-1-dependency-gate.md` 记录旧基线负控失败与当前 HEAD 祖先检查通过。

### Behavior Acceptance

- [ ] 观察时没有派发，启用后只补一次本地检查，后续发布仍按原流程授权。见 rv-1.md。
- [ ] 保留一次失败和已耗尽的额度，新版本不沿用旧签字，也不再启动执行器。见 rv-2.md。
- [ ] 前两轮都不派发，第三轮只有未接管的任务继续，接管任务没有后续写入。见 rv-3.md。

### Documentation Acceptance

- [x] 核对 §7.2 中的文档与实际入口差异，示例包含拒绝、无权限和恢复后的结果。Evidence: `docs/guides/agent-runner.md` 恢复模式表格；`uv run mkdocs build --strict` 退出 0。

### Validation Acceptance

- [ ] 在最终干净提交执行 §7.6 全部真实入口，报告逐项记录关键值来源、跨越的边界、新进程回读和反例。附 `just test` 结果与独立 verifier 结论。相关变更或矛盾现场使原证据失效。

### Delivery Readiness

- [ ] 独立 PASS 后只勾有证据的执行项，完成 §13 对账。验证事故记为 REVIEW_INCIDENT / INCONCLUSIVE，限额内仍未解决时仅可阻塞归档，保留空框并填 Validation blocker 与 Validation follow-up。
- [ ] 有 PR 时在证据评论呈递 §9.1，完成消息原样包含 §9.1 与产物入口，不代签人工项。

## 10. Functional Requirements

- FR-1: 默认关闭，可先只观察。仓库明确选择安全执行后才可派发，缺配置或不可读时不得扩大权限。
- FR-2: 条件未变时不重复启动。上游满足、所需检查更新、资源可用和退避到期只触发重新判断。
- FR-3: 重启和换版都不增加次数。复用执行槽、执行器授权与既有各级上限。无可信余额时停止。
- FR-4: 保留接续结果、跳过依据、调用和费用。通过既有回放比较质量与成本，区分真实观测和受控样本。

## 11. Non-Goals

- 不自动购买额度、升级权限、切换到未批准的执行器或合并。
- 不替代原有监督、人工接管、取消与崩溃核对。

## 12. Risks And Follow-Ups

消耗记录缺失会降低自动接续率，先观察缺数。新的恢复不得挤占已在运行的任务。任何越权、重复派发或跳检立即关闭新增模式，保留原始记录并修复后复验。

## 13. Decision Log

| ID | 问题 | Chosen | Rejected | Rationale |
|---|---|---|---|---|
| D-01 | 默认权限 | 分仓显式启用 | 沿用自动合并开关 | 批准合并不能推导出允许额外执行 |
| D-02 | 等待策略 | 基于进展重新判断 | 固定间隔全量重跑 | 后者既消耗预算又可能提早放弃 |

### Final Reconciliation

- Interpretation: observe 保持不派发；safe 仅向显式 `safe=true` 的本地证据计划派发，其他计划保持只记录。§1 的人工解读确认仍未签署。
- Public behavior and contracts: 配置字段与枚举已存在，daemon safe 调用已接入既有恢复入口。定向 daemon 测试通过，故障注入后红灯及恢复后绿灯已记录；`just test` 通过（104 passed）。CLI 隔离仓库入口和持久回执 fresh consumer 尚未验证。
- Related PRD status: #784 已通过 PR #788 于 2026-12-28 09:11:56 UTC 合入 main；当前 main 为 `cded8591afe778c6356db1ed0e00f7e48e26e114`。依赖门禁的正向与负向检查见 `tasks/evidence/P1-FEAT-20261226-235503-daemon-bounded-recovery/rv-1-dependency-gate.md`。
- Requirements and risks: 默认关闭、observe 不派发及 safe 计划筛选有定向测试；预算跨重启、延迟恢复与接管、真实 CLI 入口、费用口径尚无完整验收证据。
- Reconciled differences: 本 worktree HEAD `0c59f72138e57513d9880c77cc8eab41c52ec355` 已包含 #788 恢复策略；现有 `EvidenceRecovery.apply()` 可供 daemon safe 分支复用。本次没有新增服务、业务表或独立预算账本。
- Validation blocker: 当前 HEAD 已包含 #788 的恢复策略、预算与证据恢复入口；daemon safe 模式仅向显式 `safe=true` 的 `EvidenceRecovery` 计划派发。定向 daemon 单测负控变红、恢复后变绿，`just test` 通过（104 passed）；这些都不是 §7.6 隔离仓库真实入口验收。rv-1 的 observe/safe 切换与真实持久回执、rv-2 的跨进程预算、rv-3 的延迟就绪及人工接管竞态均未完成；manifest 的 3/3 PASS 只代表其中命令复跑通过，不能视为三项验收通过。
- Validation follow-up: 在当前包含 #788 的 worktree 继续准备 PRD §7.6 所述隔离 demo 仓库、bare remote、SQLite 与受控 gh 边界；经 `kc daemon run --interval 1` 逐项执行 rv-1 至 rv-3。每项先采集能变红的负控，再采集真实入口绿灯、新进程回读与反例；补齐独立 verifier 结论后再更新对应 Acceptance Checklist。当前证据文件 `rv-1-safe-dispatch-negative.md`、`rv-1-safe-dispatch-positive.md`、`rv-2-budget-partial.md`、`rv-3-takeover-partial.md` 只证明其明确注明的范围。


### 结构化证据清单与阻塞范围复核

- Type: validation
- Before: evidence.json 已列出三项局部验证，但 rv-2 与 rv-3 的负控描述容易被误读为已执行，且 rv-3 证据混合引用 rv-1 派发结果；验收状态横幅仍提及已过期的旧 worktree 前提。
- After: manifest 保留三项 checklist 分组，逐项注明实际命令、已执行输出、未执行的完整场景负控和具体风险；rv-2/rv-3 文件仅记录各自局部测试。横幅明确当前实现存在但完整真实入口验收阻塞。`kc evidence check` 对清单命令复跑为 3/3 passed。
- Reason: 结构化证据需要区分命令可复跑与 PRD 完整 oracle 已满足；依赖 #788 已在当前 HEAD，旧阻塞说明不再准确。
- Impact: 不勾选 Acceptance Checklist，不改变验收标准。rv-1 的定向故障注入有红绿证据；rv-2/rv-3 的跨进程故障注入和真实入口绿灯仍缺失，独立 verifier 与人工确认也未完成。
- Review: `uv run kc evidence check --evidence tasks/evidence/P1-FEAT-20261226-235503-daemon-bounded-recovery` 退出 0（3/3 命令通过）；此结果只说明 manifest 命令复跑成功，不能替代三项完整 §7.6 验收。


### 完成架构、依赖与文档核对

- Type: validation
- Before: 架构、依赖和文档验收项仍开放；依赖证据指向旧 worktree，指南未列出拒绝、无权限与成功回执结果。
- After: 当前 diff 核实调用留在 daemon 并复用既有恢复入口；`cded8591` 是当前 HEAD 祖先；指南补齐三类安全模式结果，严格 MkDocs 构建通过。对应三项执行侧 checklist 已勾选并附证据。
- Reason: 这些检查已有当前版本可复核的调用链、Git 祖先关系与构建结果，不需要等待 rv-1 至 rv-3 完整隔离场景。
- Impact: 只关闭架构、依赖和文档检查；人审、rv-1/2/3、完整验证与 runner-owned delivery 项继续开放，验收状态仍为验证阻塞。
- Review: `git merge-base --is-ancestor cded8591afe778c6356db1ed0e00f7e48e26e114 HEAD` 退出 0；`uv run mkdocs build --strict` 退出 0；`git diff --check` 退出 0。


### 复跑最终定向与项目测试

- Type: validation
- Before: daemon 日志收敛与文档验收更新后，原 test 标记过期；之前 `just test` 被前置 lint 的 stale flag 检查阻断。
- After: 按仓库流程运行 `SKIP=check-test-flag just lint --full` 完成 lint，再运行 `just test`，项目本地快速测试 104 passed。最终树上的 rv-1 定向命令红灯 1 failed、恢复后 4 passed；manifest checker 3/3 命令复跑通过。
- Reason: 最终交付树变化后需重新执行验证，不能引用过期标记或旧测试输出。
- Impact: 更新执行侧证据；没有完成 §7.6 三个隔离仓库场景、其 rv-2/rv-3 故障注入、独立 verifier 或主演示录屏，相关项保持开放。
- Review: full lint 与 `just test` 均退出 0；真实入口场景和 fresh consumer 仍是明确阻塞。

## Change Log

### 新建需求

- Type: doc
- Before: 维护者要反复查看等待中的任务，手动判断何时能继续。重复尝试可能耗尽本来足够的额度。
- After: 仓库显式启用后，只在等待条件解除且仍有权限和预算时接续一次安全步骤，并留下停止或跳过的原因。
- Reason: 守护进程已有轮询、崩溃对账与执行槽位，工作流也会记录目标预算。单靠再次轮询不能证明阻塞已经解除，换进程也不能算作新增进展。
- Impact: 仅覆盖守护进程新增的安全接续。保留原有调度、崩溃对账、监督和审批策略。
- Review: 待需求方确认，未实施。


### 依赖门禁阻塞记录

- Type: validation
- Before: 允许按基线 `455a7d4` 开始实施，但 §8 要求先合入 #784。
- After: 暂停实现；当前 main `cded8591` 不包含 #784 的发布基线。
- Reason: 依赖 PRD 明确将恢复计划定为唯一可执行性判断，提前实施会让恢复条件与执行入口分叉。
- Impact: 本次没有实现产品代码，rv-1 至 rv-3 均未执行；只记录硬依赖反例。
- Review: 阻塞状态，待 #784 经 main 合入后复核并恢复。


### 依赖合入与旧 worktree 阻塞核对

- Type: validation
- Before: #784 尚未合入 main，当前硬依赖阻止实施。
- After: #784 已通过 PR #788 合入 main；当前 task worktree 仍基于旧提交 `455a7d4`，产品实现与 rv-1 至 rv-3 仍未执行。
- Reason: GitHub PR 状态和 main 祖先检查确认依赖已满足；PRD §8 同时要求从更新后的 main 重建任务分支，旧 worktree 不含依赖交付中的恢复计划及入口改动。
- Impact: 更新交付前置状态和 Final Reconciliation；只完成依赖门禁证据，不改变产品验收范围、不勾选产品项。待更新 worktree 后继续实现和验证。
- Review: 依赖核对已通过；实现与行为验收仍阻塞。


### 恢复入口基线差异与验证阻塞

- Type: validation
- Before: 已确认 #784 经 PR #788 合入 main，但尚未记录更新基线相对当前 worktree 对恢复入口的具体差异。
- After: `main` `cded8591` 新增 `workflow_recovery_policy.py`，并修改 `issue_recovery.py`、`delivery_continuation.py`；当前 worktree `455a7d4` 缺少这些变更。rv-1 至 rv-3 仍未实现或验证，manifest item 2/3 保持未提供。
- Reason: 只读比较确认 PRD §8 所要求复核的恢复计划、权限及冲突语义存在于后续基线；本次任务约束禁止切换、合并、重建或重置当前 worktree，不能安全实现或声称产品行为通过。
- Impact: 不改变验收范围、不勾选 Acceptance Checklist；将具体基线差异和恢复动作交给 runner/维护者，避免无证据补齐 manifest。
- Review: 验证阻塞，待在更新后 main 的 issue-786 worktree 复核并完成真实入口验收。


### 隔离验证场景准备与旧基线真实入口探针

- Type: validation
- Before: 只记录了依赖合入后的代码差异，尚未尝试在当前 worktree 准备可独立检查的真实入口场景。
- After: `uv run kc daemon run --help` 在当前基线成功显示真实 daemon 入口；配置模型负控以退出码 1 复现 `missing recovery_mode`。rv-2 与 rv-3 各自以退出码 1 复现缺少 `workflow_recovery_policy.py`。输出分别记录于 `tasks/evidence/P1-FEAT-20261226-235503-daemon-bounded-recovery/rv-1-baseline-probe.md`、`rv-2-baseline-probe.md` 和 `rv-3-baseline-probe.md`；manifest 三项均明确标为 blocked。
- Reason: runner 恢复摘要要求先尝试准备隔离场景。真实入口与配置字段核对证明当前基线不能表达 observe/safe，也缺少 #788 的共享恢复计划；启动长驻 daemon 或自造外部响应不能替代 PRD 要求的工作流、认领、预算及持久化真实跨界。
- Impact: 只新增可复核的负控和结构化阻塞记录；没有修改产品代码，没有声称 rv-1 至 rv-3 通过，也未勾 Acceptance Checklist。真实隔离 daemon 场景仍待依赖基线恢复后执行。
- Review: 验证阻塞；manifest/evidence 文件为本地忽略产物，runner 需保全并由后续真实入口运行替换或补齐绿灯证据。


### 接入安全模式的本地证据接续

- Type: implementation
- Before: daemon 在 `observe` 与 `safe` 模式都只读取恢复计划并记录 `dispatched=false`；已有 `EvidenceRecovery` 只可由人工选择入口调用。
- After: daemon `safe` 模式仅将 `safe is True` 的计划传给既有 `EvidenceRecovery`，其余计划仍只记录、不派发；计划诊断具备真实 GitHub 客户端上下文，恢复入口继续负责复查执行权、输入与持久回执。
- Reason: PRD 允许新增路径只做已授权本地检查与取证，并要求仓库显式启用；复用既有恢复入口可避免另建权限和账本逻辑。
- Impact: daemon 轮询可自动补做已授权的本地证据检查；它不会从 daemon 直接触发代码修复、模型、发布或未标记安全的计划。观察模式行为不变。
- Review: targeted daemon tests passed；故障注入使安全派发单测失败。真实 §7.6 用例、独立 verifier 与人审未完成，相关验收项保持开放。


### 更新最终对账以匹配当前实现

- Type: validation
- Before: Final Reconciliation 仍将当前 worktree 描述为不含 `recovery_mode` 和 #788 恢复策略的旧基线。
- After: 对账当前 safe 模式调用点及测试证据，同时保留 rv-1 至 rv-3 的真实入口、跨进程和并发验收为阻塞。
- Reason: 当前源码、测试和 HEAD 已证明早期阻塞事实过期；局部测试不能取代 PRD §7.6 的完整验证链。
- Impact: 更新叙述与 evidence manifest，不改变验收标准、不勾选未证明项。
- Review: 以当前 diff、pytest 输出和 `tasks/evidence/P1-FEAT-20261226-235503-daemon-bounded-recovery/` 中逐项证据复核；独立 verifier 尚未运行。
