# PRD: Tool Node 瞬时故障自动恢复与安全续跑

- GitHub Issue: https://github.com/ZataZhang/keda/issues/659

> 🟡 **交付前置**：建议先合入认领失效交班（`P0-BUG-20261214-112143-resume-fenced-daemon-claims`），无硬性阻塞。以 §8 Delivery Dependencies 为唯一事实源。
>
> ⏸️ **验收状态**：验证阻塞。本行是 §9 Acceptance Checklist 的投影。

- Source Idea Refs: idea-20261214101610-351e23

先看 Part A 的三个例子和自动恢复边界。Part B 说明如何复现故障、完成交接并证明没有重复发布。

## Feature Overview (功能一览)

本节概括 §10 的要求，具体行为以 §1 的样例为准。

- **保留超时原因**（FR-1）。即使在最后一次等待中用完时间，也能识别出暂时读不到远端。
- **只继续受影响的步骤**（FR-2、FR-3）。恢复前保留进度，重启后沿用原来的重试次数和时限。
- **已有 PR 只补交接**（FR-4）。核对归属和提交，避免再次派工或发布。
- **不能安全继续时说明原因**（FR-5）。权限不足、版本冲突或重试用尽时，让维护者知道卡在哪一步。

# Part A · 人审层 (Review Layer)

## 1. Introduction & Goals

### Problem Statement

ZataTree 的每日新闻任务 #27 已生成内容，草稿 PR #28 的构建也通过了。随后，执行器在读取任务评论、确认 PR 是否发布时超时，任务被标为失败。评论恢复可读后，交接仍未完成。下一次定时更新又因为上一张任务未关闭而跳过。维护者只能手工核对进度，判断能否安全继续。

### Interpretation (解读回显)

| 验证方式 | 输入或操作 | 期望观察到的结果 |
| --- | --- | --- |
| 👀 人审 + 自动验证 | 直发草稿 PR 后读取评论超时，等待期间重启守护进程，随后网络恢复 | 原任务自动补完交接，仍指向同一条 PR。实现者只运行一次，维护者无需重新排队。 |
| 🤖 自动验证 | 工作流发布工具暂时读不到远端，分别允许再试一次和禁止重试 | 允许时到期只重试发布步骤，沿用原提交。禁止时不追加尝试。两种情况都不重跑上游。 |
| 🤖 自动验证 | 创建请求可能已送达但暂时查不到 PR，随后分别出现匹配、冲突或一直查不清 | 等待期间只核对结果。匹配后继续，冲突时立即停下，始终不明时在预算内停止并留下接手依据。三个分支都不重复创建。 |

表中每行直接对应 §7.6 的验收条件，修改任一格即修改相应验收要求。

**我默默定了这些**

- 自动唤醒依赖已运行或重新启动的守护进程。单次执行保留进度，退出后不自行启动后台服务。
- 覆盖普通直发任务和可配置工作流中能证明安全的工具操作。工具可申请的恢复方式取决于该操作能否重复，以及能否查清上一次写入结果。
- 只要原提交、验证前提或执行权发生变化，就重新判断准入。确认不了时停止推进。

**我理解为不做**

- 不批量重启历史失败任务，不直接操作 ZataTree #27 或合并 #28。
- 不调整每日任务的出单规则，不把补完交接视为已经合并。
- 不给任意本地命令、结果未知的模型调用或人工审批增加自动重放。

这次要消除的是短暂断网造成的人工接管。恢复止于原任务获准执行的下一步。只要缺少安全重发的证据，即使重试次数还有剩余，也不能再发一次创建请求。

- [ ] 我确认这段解读与行为样例准确表达了我的需求。

### What The User Gets

维护者能看到原有工作继续推进。需要介入时，可以从记录辨别远端暂时不可读、写入结果不明、权限不足和提交冲突，避免误点重跑。

### Measurable Objectives

正常恢复样例中，人工重新排队、额外实现调用、额外建 PR 请求均为零，且交接从未完成变为已完成。预算为零、到期前或已失去执行权时，额外发布次数均为零。

## 2. Human Review Map (介入与风险地图)

### 远端没有返回结果时，允许系统自己做到哪一步？

建议允许系统在既有预算内自动回查。查到确属本次发布的 PR 就完成交接。只有能证明请求未送达、确认远端未创建，或收到明确允许重试的拒绝时，才可按原授权补发。单次查询为空不能证明创建失败，重发可能产生第二条 PR。

**请确认：** 是否接受在查不清时保留现场，到达上限后交给维护者处理？

- [x] 同意自动回查和复用已确认的成果。无法证明安全时停下，保留原记录。

**验收：** 查看同一任务中断前后的记录，原 PR 编号和提交不变，交接已完成。结果不明时能查到停下的原因，远端没有第二次创建请求。

**自动门禁，不需要逐项人工审阅**。执行器和独立验证者核对超时边界、重启、重复轮询、认领冲突、权限拒绝、次数与截止时间。

**本次明确不涉及** 新增合并权限、放宽验证条件、修改界面或调整数据库结构。

## 3. Usage And Impact After Implementation

- **任务发起人和审阅者**沿用原 Issue 和 PR。服务恢复后继续在原 PR 审阅，合并、关闭与下一期任务仍按原规则推进。
- **守护进程维护者**继续运行原仓库的后台调度。等待中的任务释放执行资源，下一次符合条件的轮询继续处理，其他任务仍可运行。
- **单次运行者和工作流作者**沿用原入口、工具配置和次数限制。通过任务记录或工作流详情查看等待与失败，已有定义无需补参数，未设置后台调度时需主动接续。

## 4. Requirement Shape

- **Actor** 包括任务发起人、审阅者、守护进程维护者、单次运行者和工作流作者。
- **Trigger** 为发布相关工具遇到短时外部故障，或前一次请求的结果未能确认。
- **Expected behavior** 为按操作安全性和剩余预算继续原步骤，交接完成后仅进入一次原有后续流程。
- **Scope boundary** 限于恢复过程。保持现有认领、审批、验证、关闭和排队约定。

# Part B · 执行器层 (Build Layer)

## 5. Repository Context And Architecture Fit

**已核实的现场。** [#27 的失败评论](https://github.com/ZataZhang/ZataTree/issues/27#issuecomment-7665480197) 记录了读取评论退出 124。检查点轮次 `7653630683` 的 `head` 与 [PR #28](https://github.com/ZataZhang/ZataTree/pull/28) 相同（`e93716d8da615c1cf74a61eec8b6625935327eb4`），但 `pr_url=null`、`handoff_complete=false`。这组事实不能单独证明 PR 归属，也不能还原当时每次退避的时长。

**本地复现。** 在 `7dad2ef3` 调用真实 `read_direct_pr_round` 和 `GitHubCliClient`，仅替换进程执行器与单调时钟。让子进程抛 `TimeoutExpired`，在 60 秒总预算内模拟以下三种情况。它们是受控反例，未对现场运行做计时推断。

| 故障发生时机 | 在 `7dad2ef3` 的结果 | 需要保留的语义 |
| --- | --- | --- |
| 快速超时，达到 5 次尝试上限 | `GitHubApiUnavailableError` | 可延期的读取故障 |
| 已过 59.9 秒，最后 0.1 秒退避用完预算 | 循环退出后抛 `CalledProcessError(124)`，最终包装成 `DirectPrRoundError`，错误文本与现场同形 | 同上 |
| 单次超时后已过 60.1 秒 | `GitHubApiUnavailableError` | 同上 |

**当前执行路径（主线 `f2278471`）。** #637 已让普通直发和可配置工作流共用 `WorkflowExecutionService`。两者的执行上下文和交接时机不同。

- **发现与准入。** `agent_runner_orchestration_queue_pass` 排除活跃工作流已占用的 Issue。`_has_published_direct_pr_handoff` 捕获异常后返回假，调用方无法区分暂时不可查与确认没有待交接项。`GitHubCliClient._run_with_retry` 在退避耗尽后仍可能直接抛出 `last_exc`。
- **内置直发。** `builtin_default` 通过 `run_delivery_graph` 执行主图，发布子图 `publication` 绑定当前工作树和进程内操作。`execute_bound_graph` 调用 `process_run(..., propagate_failure=True)`，返回状态未成功时会抛 `WorkflowOutcomeUnknownError`。已发布候选可经 `direct_pr_cleanup` 进入内置 `recovery` 图。
- **交接窗口。** 发布子图确认 PR 后消费直发标签。`after_delivery` 将交接回调存入内存，主图成功后才切换 Issue 状态并调用 `complete_direct_pr_round`。此时进程退出可能留下已成功的主图和未完成的轮次。主图成功、直发标签消失都不足以证明交接完成。
- **可配置工作流。** 显式选用从 `delivery` 模板复制的定义时，发布能力为 `runner.publish_pr`。引擎的 `_handle_execution_failure` 在预算内立即重排，执行时抛出的 `WorkflowOutcomeUnknownError` 转待对账。`process_resumable_workflows` 跳过待对账运行。它能推进到期的持久等待，无法凭冻结定义重建内置图的进程内回调。
- 按[恢复架构](../../docs/architecture/system-design.md)复用 core 的 `runner_recovery_policy`、`runner_recovery_operations` 和严格账本接口。engines 提供工具实际操作与核对方式，infrastructure 负责外部调用和 SQLite 事务。API 沿用现有装配。
- **No frontend impact**。`frontend-admin/` 与 `frontend-public/` 均无新增字段、控件或路由。已有状态和报告承载恢复结果。

**关联范围。** 本项是 [#457 分域恢复](../archive/P1-FEAT-20261024-162357-agent-interruption-recovery.md) 的关联回归，复用 [#458 持久工作流](../archive/P1-FEAT-20261126-214529-configurable-durable-workflows.md) 与[纯工具发布](../archive/P1-FEAT-20261201-172201-run-progress-and-tool-draft-pr.md)。原有验证未覆盖上述退避边界。 [P0 认领失效交班](P0-BUG-20261214-112143-resume-fenced-daemon-claims.md) 处理原执行失权后谁能接手，本项在执行权正常时也能复现。两者共享轮次核验和交接逻辑。P0 的失权用例不能替代本项在认领有效时的超时与交接验证。额度耗尽、修复后证据刷新、讨论流程组装均不改变本项的触发条件。

## 6. Recommendation

### Recommended Approach

现在修复两个入口共同依赖的故障分类和续跑决策。在共享引擎内判断工具操作能否安全继续，按内置图与可配置工作流各自的上下文恢复。手工恢复能救回单次任务，但不能减少下一次无人值守期间的接管。故障频率未知，以一次受控中断能否免接管且不重复执行衡量收益。

### Proposed Solution Summary (实现机制)

能力适配器根据实际操作提供读写性质、调用结果和核对依据。框架据此决定延期、只读对账、继续或停止，复用原执行身份与预算。一次工具调用中可能先读后写，不能仅按节点名称、退出码 124 或错误字符串判定可重放。图内失败由引擎统一分类。可配置工作流续跑原激活，内置直发结合恢复账本和可信轮次补交接。每次延期只由一个入口负责唤醒，切换入口时沿用原预算。

### Alternatives Considered

- 只改 GitHub 客户端的最后一个异常出口，无法保证发现阶段、节点调度和重启之后仍能正确处理该信号。
- 扫描全部失败标签重新入队，无法区分临时故障、明确拒绝和人工决定。
- 新建统一调度服务并迁移全部节点会重复现有等待、认领和账本机制，且增加跨版本迁移成本。

## 7. Implementation Guide

> 本节是基于当前仓库分析的动态实施指南。实施中若发现其他受影响文件、隐含依赖、边界情况或更优路径，先更新本 PRD 再推进。

### 7.1 Core Logic

1. **保留错误类型。** 在 `GitHubCliClient._run_with_retry` 覆盖次数用尽、调用中超时、退避后无剩余时间三个出口。只对已判定为瞬时的请求统一收尾。`check=True` 抛出带原始原因的类型化异常，`check=False` 沿用失败结果契约。限流保留服务端暂停信息，明确权限、参数、认领丢失、关停均保留原语义。真实子进程主动返回 124 的情况另测。
2. **由框架选择动作。** 沿用 `RecoveryDecision` 与工具适配器的恢复约定。为现有 Tool 能力逐项记录实际操作、可复用依据和不允许自动重放的条件。只读瞬时失败可延期，目标状态写入先回读，创建类操作优先查原 `operation_key`。无安全判据的能力保持现有保守行为，不从 `recovery` 展示字符串猜测。引擎在异常转换为摘要前保留类型，发现阶段和主图执行完毕后的交接也复用同一决策。
3. **内置直发与交接。** 区分“找到匹配的待交接 PR”“确认无待交接项”“暂时无法核对”。发现阶段未读到结果时不能退回普通实现或发布。只在有依据的相关候选上记延期，隔离本轮其他任务。执行阶段保留可信评论读取、保存后回读、关联查询和完成交接的异常原因，避免用 `is_write=True` 一概处理只读请求。沿用 `record_failure` 的同轮预算、`resume_at`、报告及现有轮询。到期前不重复执行失败步骤，跨进程不能重置次数或无期限等待。
   - 图内延期时，明确由谁持有 Issue。若原运行仍活跃，保持普通队列排除，禁止通用调度器直接重放缺少绑定的节点。将可延期的工具故障与执行结果未知分开处理，不能让外层把等待改报为成功或待人工对账。
   - 主图成功前须能从持久记录识别未完成的交接。优先复用可信轮次与已有恢复入口。主图成功后即使标签已消费、回调已丢失，也要能发现同轮未完成记录，重新核验后只补缺失动作。不得重开成功主图、重跑发布子图或依赖反序列化回调。对执行结果未知且无可靠证据的孤立运行保留原有待对账行为。
4. **可配置工作流。** 在 `prepare` 与 `execute` 的异常分流中，先处理失权和结果未知，再判断瞬时读错。已确认安全的工具等待沿用原 `execution_id`、输入指纹、尝试记录、`retry_budget` 和最早截止时间。截止时间缺省时受现有恢复时限约束。零预算不重放。不得将失败尝试记为成功，不创建后继，直到真正拿到原能力声明的成功结果。`runner.publish_pr` 没有 `waiting` 输出，框架内部延期不得伪造业务结果或修改冻结定义。
5. **区分暂时不可查与未知操作。** 仅对有可靠核对器、稳定目标与剩余预算的操作调度只读回查。对账本中可能已发送的创建请求，单次空列表、读失败和进程消失都不能证明未创建。保留 `github_pr_ops.create_draft_pr` 对同一 head/base 的两次完整分页核验与原有防重条件，禁止把这一例外推广到任意创建操作。没有核对依据时保留 `needs_reconciliation` 或既有人工交接状态。禁止全局自动接续该状态。账本不可用时停止业务写入。
6. **验明归属再补交接。** 沿用 `lookup_associated_direct_pr` 与 `finish_direct_pr_handoff`，复核仓库、Issue、可信未结束轮次、发布前无旧 PR 的记录、分支、提交、PR 标记和开放 PR 地址。工作流使用其原操作标记、目标分支和验证身份，不强求直发专用标记。写前重查执行权、当前工作树和验证前提，沿用已确认步骤，只补缺失的标签转换、交接记录与完成标记。重复轮询、竞争认领均不能重复写入。关闭、人工接管、提交变化或冲突时不得沿用旧授权。
7. **停止条件。** 等待释放 worker。次数或时限先到者生效，遵守更晚的限流恢复时间，不能为赶截止时间抢跑。耗尽后普通任务按现有人工报告处理，工作流走已有失败或待核对出口，明确原因、步骤、保留成果和下一步。权限或参数明确错误立即停止该类重试。不能因重启恢复已结束的预算周期。

### 7.2 Change Impact Tree

```text
.
├── Infrastructure
│   ├── src/backend/infrastructure/github_client.py [修改] 【总结】统一传输重试耗尽时的异常和返回值。
│   ├── src/backend/infrastructure/github_issue_ops.py [核对] 【总结】严格评论读取保留故障原因，不以空列表替代失败。
│   └── src/backend/infrastructure/persistence/console_store_workflows.py [修改] 【总结】原子记录失败尝试与可恢复等待，保留正常等待语义。
├── Core
│   ├── src/backend/core/shared/models/runner_recovery_policy.py [修改] 【总结】按操作确定性共用恢复决策，保持原有写入账本约束。
│   ├── src/backend/core/shared/interfaces/workflow.py [修改] 【总结】让现有等待端口区分本次尝试失败与正常轮询。
│   ├── src/backend/core/use_cases/workflow_bound_steps.py [核对] 【总结】区分绑定图等待、未知结果和主图成功后的交接。
│   ├── src/backend/core/use_cases/agent_runner_issue_handlers.py [核对] 【总结】核对内置交付与仅补交接的路由。
│   ├── src/backend/core/use_cases/agent_runner_publication.py [修改] 【总结】保留发布子图结束到交接完成之间的恢复依据。
│   ├── src/backend/core/use_cases/agent_runner_recovery_selection.py [核对] 【总结】按同轮证据跳过已完成的交接动作。
│   ├── src/backend/core/use_cases/run_agent_repositories_once.py [核对] 【总结】确保到期唤醒与普通队列互斥。
│   ├── src/backend/core/use_cases/agent_runner_direct_pr_round.py [修改] 【总结】区分读写超时、结果未知和轮次冲突。
│   ├── src/backend/core/use_cases/agent_runner_issue_admission.py [修改] 【总结】将发布状态暂不可查传给候选调度方。
│   ├── src/backend/core/use_cases/agent_runner_orchestration_queue_pass.py [修改] 【总结】隔离无法核对的候选，避免误派工。
│   ├── src/backend/core/use_cases/agent_runner_orchestration_runtime.py [修改] 【总结】使用原预算和报告延期，区分读写性质。
│   └── src/backend/core/use_cases/workflow_execution.py [修改] 【总结】工具节点在同一激活内按预算等待和恢复。
├── Engines
│   └── src/backend/engines/agent_runner/workflow_capability_executors.py [修改] 【总结】发布适配器提供安全回查依据，保留原操作身份。
├── Tests
│   ├── tests/test_github_client.py [修改] 【总结】补足退避恰好用完时间的反例与非抛错调用。
│   ├── tests/test_agent_runner_direct_pr_round.py [修改] 【总结】验证可信轮次的保存、查询和重复交接。
│   ├── tests/test_agent_runner_direct_pr_discovery.py [修改] 【总结】覆盖候选读取失败和其他任务继续推进。
│   ├── tests/test_workflow_owned_delivery.py [修改] 【总结】覆盖主图成功后中断，保留孤立运行不重放的约束。
│   └── tests/test_workflow_execution.py [修改] 【总结】覆盖能力间共用策略、预算和重启。
└── Docs
    ├── docs/guides/agent-runner.md [修改] 【总结】说明直发延期、人工报告与历史失败处置。
    └── docs/guides/configurable-workflows.md [修改] 【总结】列明工具恢复条件、限制与观察入口。
```

沿用现有导航。No data model changes in this PRD. No interactive prototype file changes in this PRD.

### 7.3 Executor Drift Guard

```bash
rg -n '_run_with_retry|last_exc|_list_issue_comment_payloads' src/backend/infrastructure
rg -n '_has_published_direct_pr_handoff|read_direct_pr_round|DirectPrRoundError|cleanup_only|_record_recovery_failure' src/backend/core
rg -n 'run_delivery_graph|execute_bound_graph|after_delivery|complete_direct_pr_round|run_publication_recovery_graph' src/backend/core
rg -n 'WorkflowNodeKind.TOOL|WorkflowOutcomeUnknownError|save_waiting_checkpoint|process_resumable_workflows|execute_journaled_write' src/backend
```

开工时对照主线复查 #637 后的主子图、交接回调及 P0 的认领和异常路径。直接复用已落地的失权停写逻辑。检查全部等待端口调用者、已有工具及失败分支，确认普通等待、人工审批、无 Issue 的本地命令、Agent 与旧定义的行为不变。禁止在各个适配器另加无限循环或绕开原交接判据。

### 7.4 Flow

```mermaid
flowchart TD
    H["主图成功，可信轮次交接未完成"] --> A
    A["工具操作或交接中断"] --> B{"仍获授权且在预算内？"}
    B -->|否| S["停止推进，保留诊断"]
    B -->|是| C{"上次操作的结果"}
    C -->|暂时读取失败或确认可补发| W["记录进度和下次时间，释放执行资源"]
    C -->|写入可能已发生| Q["按原操作身份只读核对"]
    C -->|明确拒绝且不可重试| S
    Q -->|匹配| F["复核执行权与提交，只补未完成的交接"]
    Q -->|暂时查不清且可回查| W
    Q -->|冲突或无法核对| S
    W --> D{"唯一负责的入口到期唤醒，重新核对权限与预算"}
    D -->|不再符合条件| S
    D -->|写入仍待确认| Q
    D -->|确认可安全重试| R["重试原操作"]
    R -->|成功| F
    R -->|中断| A
```

### 7.5 Risk Classification Register

| 变更点 | 等级与主因 | 介入 | 可区分失败的验证 |
| --- | --- | --- | --- |
| 超时分类、候选隔离、跨重启交接 | R3，误判可能再次发布 | §2 与独立验证 | rv-1 检查原 PR、调用次数和完成标记 |
| 工具节点延期、截止时间与记账 | R2，跨进程恢复可能漏跑或超预算 | 自动验证 | rv-2 对照零次与一次重试 |
| 不确定写入、归属冲突与停写 | R3，重复外部写入或越权 | §2 与独立验证 | rv-3 比较创建请求、回查与停写记录 |
| 文档与行为对齐 | R1，错误引导可能导致手工重跑 | 自动验证 | 构建并比对两份指南中的恢复入口和上限 |

### 7.6 Realistic Validation Plan

下列为实施时的必验计划。隔离脚本放在 `tasks/evidence/P1-BUG-20261214-141236-tool-node-transient-recovery/scripts/`，随证据保存，排除出代码差异。每组用独立临时 HOME、仓库配置、真实 Git 工作树、bare 远端与文件 SQLite。将最终工作树安装的 `kc` 放到 PATH 前端，只在外部 `gh` 和模型进程边界使用有状态替身。记录每次调用、请求体摘要、返回值、退出与时间，未识别调用立即报错。以仓库现有 GitHub 夹具与真实请求解析校准响应。不得依赖个人仓库、凭据或修改在线任务。下列命令均在各自临时仓库根目录执行。

先用 §5 的三个时间点写确定性回归测试。真实入口另用进程阻塞触发实际超时，记录有效子进程超时、传输调用次数和退避日志。让目标读取在总时限将尽时返回可重试的网络错误，确保剩余时间小于最短退避，覆盖循环顶部退出。两种故障都要验证，不能只返回普通退出码 124。先采旧树反例，再用相同输入在最终树重跑。

**rv-1 使用两个独立场景。** A 在创建后首次回读轮次时触发上述传输故障，验证原认领有效时的延期。B 在交接期间中断进程，验证回调丢失后的恢复。两组都用无工作流覆盖的内置直发，分别统计实现、创建和留言次数。

场景 B 让外部 `gh` 在交接回调已将 Issue 标签切换到审阅状态、响应尚未返回时阻塞。独立连接读回主图与发布子图已成功，核对直发标签已移除、同轮 `handoff_complete=false`，再终止隔离的 daemon 及其子进程。若未命中该窗口，本次样本无效。重启后遵守原认领与租期限制，确认新进程从持久记录找到该轮，核对已生效的状态转换和原 PR 留言，只补完成标记。原持有进程已退出时，恢复进程必须通过现有 CAS 仲裁重新取得合法认领；新的 `kc:claim` marker 应指向新持有者，不能复用已死亡进程的 marker。若原持有者仍有效或租期限制未满足，则必须等待且不得执行交接写入。记录主子运行 ID、认领变化和实际写请求，重复轮询不得重复切换状态、留言或创建 PR。若实现调整了交接顺序，用等价的已发布、交接未完成窗口验证，并记录顺序变化。

```yaml
- id: rv-1
  behavior: "直发草稿 PR 后读取评论超时，等待期间重启守护进程，随后网络恢复"
  reviewer: human
  real_entry: "kc daemon run --repo . --interval 2 --concurrency 1"
  expected: "原任务自动补完交接，仍指向同一条 PR。实现者只运行一次，维护者无需重新排队。"
  mock_boundary: "限外部 gh 和 Agent 进程。用带 direct-pr 的就绪任务开始，A 在创建请求落盘后阻塞可信评论读取，等待实际超时与延期落盘，重启后先观察到期前一轮再恢复读取。B 按上文在交接标签切换生效后中断并重启。"
  tier: R3
  test_layer: e2e
  required_for_acceptance: true
  presentation: "tasks/evidence/P1-BUG-20261214-141236-tool-node-transient-recovery/rv-1-handoff.txt，顶部对照同轮中断前后 PR、提交、交接状态、实现调用与建 PR 请求数。"
  critical_value_source: "从实际创建请求、返回 URL、Git 提交和执行器写出的 kc:direct-pr-round 评论取仓库、Issue、轮次、分支与 head。"
  must_cross: "daemon 认领 → 内置 delivery 主图与 publication 子图 → A 客户端进程超时并记录延期，或 B 主图成功后交接中断 → 新进程轮询 → 重新核对同轮 PR 和交接进度 → 补完交接。"
  forbidden_bypasses: "禁止预填已完成记录、手改标签、调用 recover、直接调用交接函数或伪造成功 PR 身份。"
  fresh_state_probe: "新进程读回远端文件和 SQLite，原轮次 handoff_complete 从 false 到 true，URL 和 head 对应原 PR，直发标签已消费，正常后继只出现一次。再轮询两次，核对创建、实现与交接留言各一次。"
  final_tree_evidence: "rv-1-handoff.txt 分列 A、B 的 Git tree、夹具摘要、重启前后进程和同轮时间线。客户端、调度、交接或断言变更后重采。"
  negative_control: "在修复前的代码树重放退避跨过截止点的提交后读取故障，记录错误链。另在测试远端将同名分支的 PR head 改成其他提交。"
  expected_fail: "旧树无法保持可延期分类，或不能自动完成交接。换提交的样例必须使同轮交接成功断言失败，且不得新增成功留言。"
- id: rv-2
  behavior: "工作流发布工具暂时读不到远端，分别允许再试一次和禁止重试"
  reviewer: verifier
  real_entry: "kc run --repo . --issue 27 --workflow recovery-probe --json"
  expected: "允许时到期只重试发布步骤，沿用原提交。禁止时不追加尝试。两种情况都不重跑上游。"
  mock_boundary: "临时仓库的 27 为本地夹具。由 kc workflow create recovery-probe --from delivery --repo . --json 复制内置定义，两组仅调整发布节点 retry_budget 为 1 或 0。仅替换外部模型与 gh，在发布写入前的远端读取制造瞬时失败，之后恢复。启动同仓库 rv-1 的 daemon 命令接续。"
  tier: R2
  test_layer: e2e
  required_for_acceptance: true
  critical_value_source: "从真实运行输出取 run_id，从冻结定义和运行详情取 execution_id、已验证提交、输入指纹、首次失败时间和剩余次数。"
  must_cross: "CLI 加载定义 → 上游步骤 → runner.publish_pr → 公共工具失败分流 → SQLite 等待事务 → daemon 的 process_resumable_workflows → 原激活继续或按预算停止。"
  forbidden_bypasses: "禁止测试直接写执行记录、强制 resume、替换工作流执行服务、改时钟提前到期或在普通队列代跑。"
  fresh_state_probe: "以返回值设置 RUN_ID，新进程执行 kc workflow run-show \"$RUN_ID\" --repo . --json 并核对独立进程日志。预算 1 时原发布激活恰有两次尝试，首个为失败且次个在到期后，后继收到同一 PR。预算 0 时只尝试一次，无成功后继。"
  final_tree_evidence: "rv-2-workflow.txt 记录最终 Git tree、冻结定义摘要、原始运行详情和调用数。工作流、存储、调度或断言变更后重采。"
- id: rv-3
  behavior: "创建请求可能已送达但暂时查不到 PR，随后分别出现匹配、冲突或一直查不清"
  reviewer: verifier
  real_entry: "kc run --repo . --issue 27 --workflow recovery-probe --json"
  expected: "等待期间只核对结果。匹配后继续，冲突时立即停下，始终不明时在预算内停止并留下接手依据。三个分支都不重复创建。"
  mock_boundary: "沿用 rv-2 的隔离入口和 daemon。外部 gh 保存真实建 PR 请求后丢失响应，首次核对让分页读取失败。分别恢复原对象、返回冲突对象、持续读失败至次数耗尽。另测直发认领易主和明确权限拒绝。"
  tier: R3
  test_layer: e2e
  required_for_acceptance: true
  critical_value_source: "从实际创建请求正文提取操作标记，从持久账本取得原 operation_key 与目标，从远端请求记录核实所有创建尝试。"
  must_cross: "发布适配器 → 记账 → gh 创建已送达 → 只读回查失败 → 等待落盘 → 到期重新核对 → 复用或停止。"
  forbidden_bypasses: "不得直接设置 UNKNOWN 或完成态、清空账本、伪造核对返回值、假设响应丢失即未发送或仅按最终 PR 数判定。"
  fresh_state_probe: "新进程检查远端请求历史、原操作状态和节点详情。三组都收到一次创建，均实际发起回查。只有匹配组返回原 URL 并推进。冲突和耗尽组给出原因，额外轮询无业务写入，重启不重置预算。"
  final_tree_evidence: "rv-3-reconcile.txt 保存 Git tree、场景摘要、实际读写时序和脱敏停止原因。任何操作身份、核对或调度变更后重采。"
  negative_control: "让受控远端对第二次创建也返回同一 URL，给离线断言输入追加这次重复请求的对照副本。另以正确操作标记但错误提交运行冲突组。"
  expected_fail: "即使只有一个远端对象，重复发送对照仍因创建请求数为二而失败。错误提交不得通过复用断言。"
```

**补充回归与定位。** 先看传输退出位置，再看异常链、候选分流、原始操作身份、到期时间和认领。补测等待期间另一条任务前进、节点时限先到、非发布 Tool 复用同一安全判断、普通命令退出 124、限流、持久化失败、关停、明确拒绝和人工接管。保留既有二次完整分页确认不存在后的补发测试。外部实网只作可选复核。

```bash
uv run pytest -o addopts= -q tests/test_github_client.py tests/test_agent_runner_direct_pr_round.py tests/test_agent_runner_direct_pr_discovery.py tests/test_runner_recovery_store.py tests/test_workflow_owned_delivery.py tests/test_workflow_execution.py tests/test_workflow_cli_recovery.py
just test
uv run mkdocs build --strict
```

无需外部产品资料，结论依据仓库、故障记录与本地受控复现。

## 8. Delivery Dependencies

- Depends on tasks/issues:
  - P0-BUG-20261214-112143-resume-fenced-daemon-claims
- Gate type: soft
- Sequence: via-main
- Notes: 建议 P0 合入主线后再实施，复用失权停写和同轮核验。有效认领下的超时可独立复现。若并行开发，集成后重跑 rv-1、失权停写和租期未满不得接手的回归。

## 9. Acceptance Checklist

### 9.1 人读呈递区（Human Review Surface）

**主演示脚本**

1. 看中断前的任务编号、提交和 PR 地址。
2. 看评论读取失败后任务处于等待，期间守护进程重启。
3. 对照恢复后的同一条 PR，检查交接已完成，创建请求和实现者调用各一次。

| 观察结果 | 交付时提供的入口 | 快速核对 |
| --- | --- | --- |
| 原任务恢复后沿用同一 PR，维护者没有重新排队 | `cat tasks/evidence/P1-BUG-20261214-141236-tool-node-transient-recovery/rv-1-handoff.txt` | 顶部前后对照中 URL 和提交相同，完成标记从 false 变成 true。 |

工作流尝试明细和写入异常分支由独立验证者检查，不列入人工演示。

### 9.2 Acceptance Evidence Package

先看 §2 对应的 rv-1 和 rv-3，核对原 PR 的成功交接与失败时的停写，再看 rv-2 的预算与重启记录。最后核对定向测试和文档构建。以上产物均待实施后采集。

### Human-Confirmed

- [ ] 我接受 §2 的自动核对与停写边界。§9.1 的实际对照能说明沿用的是原 PR，未发起第二次实现或创建。

### Architecture Acceptance

- [ ] 内置绑定图和可配置工作流共用引擎的故障与写入确定性判断，能力适配器提供核对依据。声明不充分的工具无法获得额外重放权限。
- [ ] 现有恢复账本和工作流等待事务保留原身份，不新增调度服务或数据库表，既有工作流无需迁移。

### Behavior Acceptance

- [ ] rv-1 覆盖实际读取超时和退避耗尽，发现与持有认领后的核对均能保留原因，任务到期恢复。另验证主图成功、交接标签已切换但轮次未完成时重启，只补缺失动作，状态转换、原 PR 留言、实现和创建各一次。
- [ ] rv-3 覆盖响应丢失、归属冲突、权限拒绝和预算耗尽，未确认写入不盲目重发，失权后没有业务写入。
- [ ] rv-2 的两组发布尝试分别为两次和一次，不提前唤醒，不重复激活，不重跑上游。

### Validation Acceptance

- [ ] 最终树上的真实 `kc daemon run` 和 `kc run --workflow` 在隔离仓库产生原始轮次、操作标记、提交和 PR 地址。新进程跨重启读回同一身份的远端记录与 SQLite，证据文件与 §7.6 一致。
- [ ] 时间边界、声明未覆盖的工具、重复请求负控、并发认领和截止时间均有可区分失败的断言。定向测试与 `just test` 结果已记录。

### Documentation Acceptance

- [ ] 两份指南说明单次运行与后台恢复的区别、工具重试限制、不能自动补发的情况和人工接续入口，文档严格构建通过。

### Delivery Readiness

- [ ] 证据报告以人审导航开头，绑定最终实现树，所有受影响证据已重采，独立 verifier 给出 PASS。交付消息附 §9.1 的演示和可用入口。
- [ ] 完成 §13 核对，横幅与验收清单一致。如验证确实受阻，遵守仓库阻塞归档规则并保留未证实项。

## 10. Functional Requirements

- **FR-1**：同类瞬时故障通过不同传输预算出口时，保留可恢复语义和原始原因。不得将所有 124、认证失败或格式错误视为网络超时。
- **FR-2**：框架按工具的具体操作和结果确定性选择恢复动作。普通直发与可配置工作流均覆盖安全读取、已确认写入及未决创建，原有更严格的策略优先。
- **FR-3**：保存本次步骤的进度、次数、最早恢复时间与截止时间，重启后受原预算约束。等待释放执行资源，其他任务可推进。无后台调度时保留可接续记录。
- **FR-4**：已确认同轮发布时只补交接。未确认时只在具备可靠依据的情况下回查，遵守原写入安全条件、验证前提和认领权，已完成的上游步骤不重复执行。
- **FR-5**：权限或前提明确不满足时停止自动推进。过期或耗尽后保留可操作的诊断和既有成果，不能将无法核实的状态报告为成功。

## 11. Non-Goals

不自动清扫历史失败，不修改 Loop 的去重规则、模型额度策略、失效认领回收规则或人工审批。无新 CLI 旗标、合并策略、数据库迁移及全局重试开关。

## 12. Risks And Follow-Ups

- **进程退出会丢失交接回调**。核对主图状态、可信轮次与远端交接动作，禁止仅凭主图成功判定任务完成。
- **双重调度**会重复处理一个 Issue。重启和竞争测试必须检查工作流排除集合、认领赢家与实际请求次数。
- **隐式重放**可能藏在工具内部。检查旧操作与新请求正文不同、分页不完整和同分支历史 PR。现有已确认不存在的补发路径继续独立回归。
- **长时间中断**会超过预算。保留原任务，由维护者核对后显式继续。只有真实数据表明预算普遍过短时再评估调整。

## 13. Decision Log

| ID | 决策 | 选择 | 放弃的方案 | 理由 |
| --- | --- | --- | --- | --- |
| D-01 | 修复范围 | 两条入口共用故障判断 | 只改客户端最后一个出口 | 上层仍可能把读失败当成无记录。 |
| D-02 | 谁负责续跑 | 复用当前任务的调度器和预算 | 建新服务或遍历失败标签 | 已有持久身份，能避免双重领取和启动历史任务。 |
| D-03 | 创建结果不明时如何处理 | 优先回查，按原安全条件复用或补发 | 整个节点立即重跑 | 同一请求可能已在远端生效。 |
| D-04 | 主图已成功但交接中断 | 从可信轮次和远端结果补交接 | 重跑成功主图 | 进程内回调无法跨重启保留，重跑可能重复发布。 |

### Final Reconciliation

- Interpretation: rv-1 A/B 的隔离真实入口已通过：实际评论读取超时在重启后补完同轮交接；交接标签删除已生效而响应未返回时终止 daemon，重启后只补完成标记。rv-2 两个预算场景也已通过真实 kc CLI 与新 daemon：预算 1 到期后恢复同一发布激活，预算 0 不追加尝试。rv-3 的匹配、marker 冲突、持续不可读、权限拒绝与认领失权场景已通过隔离入口。
- Public behavior and contracts: GitHub CLI `check=True` 的瞬时故障继续以 `GitHubApiUnavailableError` 暴露；`check=False` 保留失败结果。PR 查找调用透传只读瞬时异常；发布能力遇到未决写入时按原账本等待并只读核对，只有安全判据确认后才复用；权限拒绝、冲突或预算耗尽停止。未声明的工具仍不获额外重放权限。直发发现读取错误 fail-closed，待交接同轮可由 review 队列恢复。
- Related PRD status: 本次只复用既有恢复账本与工作流执行路径；没有验证 #457、#458 与 P0 认领失效交班的完整集成。
- Requirements and risks: FR-1 与 rv-1 的真实超时、重启交接及防重复断言有证据；rv-2 的 retry_budget 1/0、截止前不唤醒、原 execution_id 和输入指纹有证据；rv-3 有操作键持久化、响应丢失后匹配复用、冲突/权限/读故障/失权停写断言。适配器共用安全判据、声明未覆盖能力、完整时间边界与独立验证仍待确认。
- Reconciled differences: review 与 human-review 状态候选扫描均可找回标签已消费的未完成直发轮次；同轮 PR 核验成功后进入 cleanup-only 恢复，并保留已经生效的审阅状态。对已完成操作身份的远端状态不得通过人工回退模拟崩溃窗口。
- Validation blocker: 最终树 `a05c8f70e63c4ae96947afde6a412cb2febcda87` 上，`kc evidence check --evidence tasks/evidence/P1-BUG-20261214-141236-tool-node-transient-recovery` 本轮复跑 3/3 PASS；定向测试 211 passed，`just test` 294 passed，严格文档构建退出 0（有既存未纳入导航的 prototype 页面提示）。rv-3 在先前完整门禁中曾偶发未进入 waiting/直接进入 failed，但单项重跑及后续完整复跑通过；需 verifier 判断该时序是否还需收敛。独立 verifier 上次 RED 指出重启 claim marker 不同；按 P0 fencing 规则这是旧 runner 退出后合法重新认领，已更正 oracle 并记录新旧 marker。尚未完成完整时间边界、未声明工具、错误 head 与重复请求负控、并发认领和截止时间断言；无主演示录屏；修复后的独立 verifier 尚未复核。故验证验收与交付就绪保持未完成。
- Validation follow-up: runner 对最终树重新启动独立 verifier，特别复核旧 owner 退出后合法重新认领、旧 `needs_reconciliation` publication 与 cleanup-only run 共存、同一 round comment 的安全回读重试，以及 rv-3 初始对账时序；补齐时间边界、未声明工具、错误 head/重复请求、并发认领及截止时间的可区分断言后重采受影响证据，并安排主演示录屏。完成后再更新证据报告、清单与 §13；Acceptance Checklist 保持未勾选。

## Change Log

### Record partial recovery work and validation blocker
- Type: evidence
- Before: Acceptance Status 为未开工，Final Reconciliation 待实施后回填。
- After: 状态标记为验证阻塞；记录已落地的窄修复、未完成要求和具体验证后续。
- Reason: 本轮确认关键跨入口恢复行为和 §7.6 真实入口证据未完成，不能按正常验收路径归档。
- Impact: 不改变 FR、范围或验收条件；所有未证明的 Acceptance Checklist 项保持未勾选。
- Review: 执行记录，等待后续实现与独立验证。

### Record rv-1 real daemon recovery evidence
- Type: evidence
- Before: Final Reconciliation 记载 rv-1 跨重启交接场景尚未执行。
- After: 记录 rv-1 A/B 隔离真实 daemon 场景通过；Acceptance Checklist 仍保持未勾选，整体状态仍为验证阻塞。
- Reason: B 场景改为在标签删除已远端生效、响应尚未返回时终止真实 daemon；重启后同一 PR/head 的轮次完成，创建、实现和留言各一次。完整 rv-2/rv-3 与 verifier 仍未完成。
- Impact: 不改变验收条件或产品范围，仅更新已执行证据及剩余 blocker。
- Review: 执行证据已更新，等待剩余验证与独立复核。

### Record rv-2 durable workflow retry evidence
- Type: evidence
- Before: Final Reconciliation 记载 retry_budget 1/0 的真实 CLI 续跑尚未验证；发布查找异常也可能被包装为普通失败。
- After: PR 查找只读瞬时故障可由共享执行器分类；隔离 kc CLI 场景证明预算 1 到期后沿用原 execution_id、预算 0 不追加发布尝试。Acceptance Checklist 仍保持未勾选，整体仍为验证阻塞。
- Reason: 修复 `create_draft_pr` 将 `GitHubApiUnavailableError` 包装为 `DraftPRCreationError` 的路径；该包装丢失只读恢复类别。RV-2 记录了截止前不唤醒、跨 daemon 续跑与单 PR 结果。
- Impact: 不改变验收条件或产品范围，仅修复故障类型透传并更新已执行证据。
- Review: 定向回归通过，等待 rv-3、manifest 自检和独立复核。

### Record rv-3 uncertain publication reconciliation evidence
- Type: evidence
- Before: Final Reconciliation 记载创建响应丢失后的真实入口对账矩阵尚未执行；工作流引擎对发布节点未知写入使用待核对终态。
- After: `runner.publish_pr` 能在原 retry budget 内保存未知写入等待，并在 daemon 恢复后以原执行身份重入适配器；隔离场景覆盖匹配复用、marker 冲突、持续读取失败、权限拒绝和认领失权。所有 Acceptance Checklist 项仍保持未勾选，等待最终树复验和独立 verifier。
- Reason: 只有声明了现有发布账本核对能力的适配器可以启用该续入；未声明工具和未知 Agent 调用不变。匹配须确认 operation key，不能仅凭 PR 存在推断成功。
- Impact: 不改变 FR、产品范围、预算或安全边界；修复等待路径并记录实际执行证据。
- Review: 定向用例和独立隔离场景通过，最终证据自检及 verifier 待执行。

### Resume verified handoff from an unknown bound publish state
- Type: behavior
- Before: 内置绑定图的发布子图进入 `needs_reconciliation` 后会被持久工作流排除；即使可信 Direct PR 轮次已记录同轮 PR 且仅缺交接完成标记，daemon 也无法发现该 cleanup-only 工作。
- After: 周期调度只对可信同轮 PR 核验成功的未完成直发交接释放工作流排除，由现有队列以 cleanup-only 路由补完；其他未知工作流仍留在排除/待核对状态。RV-1 B 真实进程中断场景通过，清单保持未勾选等待最终证据与独立复核。
- Reason: 主图和发布子图可能在交接回调完成前失去进程。必须沿用现有同轮 PR、head 与认领核验，只补缺失动作，不能重跑发布。
- Impact: 不改变公开入口、数据模型或一般 `needs_reconciliation` 策略；仅释放有可信 PR 证据的直发交接候选。
- Review: 新增工作流排除回归，RV-1 B 隔离 `kc daemon run` 重启验证通过。

### Record final realistic validation and remaining review blockers
- Type: evidence
- Before: rv-2/rv-3 真实入口与门禁复跑未确认；Final Reconciliation 的证据状态尚未对齐本轮执行结果。
- After: rv-1/rv-2/rv-3 的隔离命令均由 `kc evidence check` 复跑并通过，定向测试 210 passed，`just ci-local`、严格文档构建与 pre-commit 通过。Acceptance Checklist 保持未勾选，横幅仍为验证阻塞。
- Reason: runner 门禁曾发现 rv-2 的工作流截止时间过短，以及 rv-3 对混合请求日志格式的假设；已分别扩大隔离场景截止时间和过滤非 CLI 日志记录，重新采集并经门禁复跑通过。
- Impact: 不改变产品范围或验收条件。完整时间边界、未声明工具、错误 head/重复请求负控、并发认领/截止时间、主演示录屏及独立 verifier 仍未完成。
- Review: executor-side evidence only；独立 verifier 未运行，不声明 PASS。

### Preserve human-review state during interrupted direct-PR handoff
- Type: behavior
- Before: 真实交接中断探针只在 `direct-pr` 标签删除后阻塞，未到达 PRD 指定的审阅状态已切换窗口；恢复队列也只扫描自动审阅标签。
- After: 隔离替身在审阅标签已写入且 `agent/running` 已移除后阻塞。恢复队列扫描自动与人工审阅状态，并在 cleanup-only 恢复时保留已生效的审阅标签；rv-1 B 通过，原 PR/head、创建次数与实现调用次数不变。
- Reason: 旧探针没有验证 PRD 要求的崩溃窗口；按真实状态复跑发现人工审阅标签未进入 cleanup-only 队列，且重算状态可能改变已生效审阅授权。
- Impact: 不改变 PRD 的范围、公共入口或状态授权；只找回可信同轮未完成交接，并保留已有审阅状态。所有 Acceptance Checklist 项仍未勾选。
- Review: 最终实现树的三项 Realistic Validation 门禁 3/3 PASS；独立 verifier 与扩展负控矩阵仍待执行。

### Clarify claim ownership after runner restart
- Type: validation
- Before: rv-1 要求记录重启前后的认领变化，但没有明说已退出的持有进程不得沿用原 `kc:claim` marker；独立 verifier 将 marker 字面一致作为通过条件。
- After: rv-1 明确要求恢复进程在旧持有进程退出后按现有 CAS 仲裁重新取得认领，并验证新 marker 指向新持有者；活跃持有者或未满足租期限制时不得提前接管或写交接。
- Reason: 原 marker 标识具体持有进程。复用已退出进程的 marker 会绕过认领 fencing；正确的安全续跑沿用同一恢复记录和 PR 轮次，同时重新验证执行权。
- Impact: 不改变产品范围、恢复预算或授权边界；将错误的 marker 字面连续性 oracle 修正为验证合法重新认领及未授权时停写。
- Review: 依据现有 `resolve_recovery_selection` 的 claim-before-handoff 路径、rv-1 实际入口和 P0 认领失效交班规则修正；待新增认领时间线证据与独立 verifier 复核。

### Resume cleanup-only handoff beside an unresolved publish run
- Type: behavior
- Before: 虽然调度器已为可信未完成直发交接释放 Issue 排除，但 SQLite 的同 Issue 唯一活动运行约束仍拒绝 cleanup-only 恢复图，因为旧发布运行必须保留为 `needs_reconciliation`。
- After: 内置 `recovery` 图仅在调用明确标记 `direct_pr_cleanup_only` 且所有同 Issue 未终结运行均为 `needs_reconciliation` 时允许登记；普通新运行、其他未知运行、以及任何 pending/running/waiting 运行仍受互斥保护。Issue 身份保留在 cleanup run 中，远端写入仍需现有认领和同轮 PR 核验。
- Reason: rv-1 B 在审阅状态切换后杀进程，真实重启命中旧发布运行阻塞，无法补写同轮完成标记。不能把旧未知运行改报成功，也不能让任意新工作绕过互斥。
- Impact: 无新表、迁移、入口或一般 `needs_reconciliation` 恢复；仅为有可信 PR 证据的内置 cleanup-only handoff 开放独立记录。
- Review: 新增 SQLite/内置图回归后定向测试通过；rv-1 与完整 realistic validation 门禁待重采。

### Reconcile verifier claim finding and final evidence rerun
- Type: validation
- Before: 独立 verifier 要求 daemon 重启前后的 `kc:claim` marker 字面相同；rv-1 证据同时曾因 reviewer retry 中断/超时未复跑完成。cleanup-only recovery 也可能被旧 `needs_reconciliation` 发布运行与不确定的 round-comment 更新阻塞。
- After: 按 P0 claim fencing 语义，rv-1 验证旧持有进程退出后新进程取得不同 claim marker，并按合法 CAS 继续；内置 cleanup-only run 仅在旧活动运行全部为 `needs_reconciliation` 时可登记；同一可信 DIRECT round comment 从 `handoff_complete=false` 到 `true` 的更新仅在 fresh read 确认同一评论身份及原状态后允许有限重试。最终 `kc evidence check` 通过 3/3，定向测试 211 passed、`just test` 294 passed、`mkdocs build --strict` 退出 0。
- Reason: 保留执行权 fencing 和未知运行的审计记录，同时恢复已证明属于同一轮的缺失交接；验证失败后先从原始 rv-1/rv-3 输出定位并修复，不以命令退出码代替行为断言。
- Impact: 不改变恢复预算、公共入口或一般未知运行策略；扩展仅限可信 cleanup-only 直发交接和可核实的 round marker 写入。Acceptance Checklist 仍未勾选。
- Review: executor evidence 复跑通过。rv-3 门禁曾一次未落入 waiting 后又通过单项及完整重跑；修复后的独立 verifier、剩余负控矩阵和主演示仍待完成。
