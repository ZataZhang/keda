# PRD: 认领失效后安全交班，让仍在线的守护进程恢复无人接手的任务

- GitHub Issue: https://github.com/ZataZhang/keda/issues/652

> ✅ **交付前置**：无。以 §8 Delivery Dependencies 为唯一事实源。
>
> 🧍 **验收状态**：待人工验收。本行是 §9 Acceptance Checklist 的投影。

先看 Part A 的三个场景与两项选择。Part B 说明恢复条件和验收方法。

## Feature Overview (功能一览)

本节概括 §10 的功能，行为以 §1 样例为准。

- **旧执行者及时退出**（FR-1）。失去任务执行权后，停止发布，保留未完成的交接。
- **只恢复已退出的那次执行**（FR-2、FR-3）。守护进程仍然存活，也能识别自己已放弃的任务。
- **沿用现有工作**（FR-4、FR-5）。已有的 PR 只补交接，无法确认归属或外部写入结果时暂缓。

# Part A · 人审层 (Review Layer)

## 1. Introduction & Goals

### Problem Statement

电脑休眠会打断执行权的定期续约。当前系统能停止旧执行者，但在记录直发 PR 的进度时，这类中断可能被当成普通发布错误。守护进程本身还活着，也可能使已退出的执行长时间得不到处理。

### Interpretation (解读回显)

| 验证方式 | 输入或操作 | 预期结果 |
| --- | --- | --- |
| 🤖 自动验证 | 直发 PR 保存进度时失去执行权，另一台机器已接手 | 旧执行非成功退出，不再发布、不改接手者的标签，不报告普通实现失败。 |
| 🤖 自动验证 | 守护进程还活着，旧执行已退出，原认领已过期，无人接手 | 下次符合条件的对账只处置一次。新认领成功后恢复原工作，重放同一轮不重复派工。 |
| 🤖 自动验证 | PR 已创建，交接确认前中断，首次恢复时读不到远端 | 读不到时保留现场，恢复可读且归属明确后只补交接。不重复开 PR，不再调用实现者。 |

**我默默定了这些**

- 只在仓库已开启自动对账时主动恢复。单次手动运行仍报告中断。
- 先等原认领确实过期，再允许新一轮接手。宁可多等一次轮询，也不让两个执行者同时发布。

**我理解为不做**

- 不改变系统休眠设置，不延长所有任务的租期。
- 不自动抢占其他机器的任务，不恢复已经由人接管或关闭的工作。

这项改动只让系统识别已经停止的那一轮。恢复必须重新取得执行权，并遵守原来的恢复次数限制。

- [x] 我确认这段解读与行为样例准确表达了我的需求。

### What The User Gets

维护者无需为单次休眠重启整个守护进程。接手者可以信任旧执行者不会覆盖自己的处理结果。

### Measurable Objectives

同一失效认领最多产生一次有效对账处置。交接中断的已发布任务保留同一条 PR。每个被拒绝的分支都有明确的观察依据。

## 2. Human Review Map (介入与风险地图)

### 失去执行权的边界

建议旧执行立即停写，即使只差最后一条交接记录。旧执行继续留言或改标签可能覆盖新负责人的决定。

**请确认：** 是否同意保留失败退出信号，同时禁止旧执行将原任务标成普通失败？

- [x] 同意旧执行停写，保留本次中断记录。

**验收：** 新负责人、任务标签和远端提交保持原样，旧执行可查到中断原因。

### 自动恢复的边界

建议仅让已启用自动对账的同一守护进程处理明确失效的本机认领。仅凭机器在线、任务安静或旧进程仍在都不足以判断。

**请确认：** 是否同意等到旧执行结束、租期届满且没有新持有者后再按原预算恢复？

- [x] 同意按上述条件恢复，证据不足时等待。

**验收：** 无人接手时能继续，已接手、已关闭或远端不可读时不抢占、不重复发布。

自动检查覆盖竞态、重放和预算。范围不含修改人工授权或放宽合并条件。

## 3. Usage And Impact After Implementation

- 维护者沿用现有守护进程，恢复开关仍由仓库决定。任务仍在等待时，保留已有工作区。
- 主 Agent 仍按单次运行结果处理失败退出，不能把中断当作已交付。审阅者继续查看原 PR。
- 其他机器沿用既有接手机制，不读取原机器私有的会话内容。控制台和桌面端入口不变。

## 4. Requirement Shape

**Actor** 为仓库维护者、主 Agent 和运行中的守护进程。仅当已登记的认领丢失并完成本地退出时，才考虑提前进入对账。成功恢复的前提是再次取得合法认领。无法证明安全就保留现状。

# Part B · 执行器层 (Build Layer)

## 5. Repository Context And Architecture Fit

核对基线为 `7dad2ef3`。[#522](https://github.com/ZataZhang/keda/pull/522) 已实现休眠后自停。`385810de` 已清理轮次退出时的认领保护。两个行为都应保留。

- `coordination_heartbeat.py` 的 `_renew_if_due` 在距离成功续租超过或达到半个租期时停止旧执行，`release_claim` 会移除内存记录。这个时刻早于远端完整租期届满。
- `agent_runner_direct_pr_round.py` 的 `save_direct_pr_selection` 在受控写入抛出 `ClaimLeaseLost` 时实测得到 `DirectPrRoundError`。`_save_round` 也兜底包装异常，导致上层可能错过专用退出路径。
- `agent_runner_reconcile.py` 区分本机与远端。本机判定依赖 PID 和认领年龄。本仓 `.kedacode.toml` 的回收阈值为 18,000 秒，默认认领租期为 1,200 秒。不能为了这条路径普遍缩短回收阈值。

**Existing PRD Relationship**。复用已归档的 [跨机租约](../archive/P1-FEAT-20261024-161425-cross-machine-presence-and-claim-lease.md)、[崩溃对账](../archive/P1-FEAT-20260930-225000-daemon-crash-reconciliation-session-resume.md) 与 [副作用账本](../archive/P1-FEAT-20261024-162357-agent-interruption-recovery.md)。已查 pending，状态快照、规划入口重构、评测集与候选切换均不决定任务归属，无先后依赖。

**No frontend impact**。只改后端执行与对账，不改变控制台、桌面端、管理站、CLI 参数或退出码。后台场景在 macOS/Linux 验证，不新增 Windows daemon 支持。

## 6. Recommendation

### Recommended Approach

在现有心跳与对账之间传递一次明确的退出事实。保留原有的安全退出、仲裁、工作区锁和恢复预算。将异常传播与退出后的安全恢复一同验收，避免只改报错却继续让任务悬空。

### Proposed Solution Summary (实现机制)

从本机已登记的认领取得仓库、Issue、机器和认领评论 ID。在释放心跳前记住这次确定的自停，由同进程对账读取。外部读取失败引起的归属不确定不能伪造自停事实。新一轮只有核对远端及在途执行后才允许走现有对账。进程重启沿用原崩溃恢复，不引入新表、服务或远端协议。

## 7. Implementation Guide

本节是基于当前仓库的动态实施指南。若发现额外影响、隐藏依赖、边界情况或更优路径，先更新本 PRD 再继续。

### 7.1 Core Logic

1. 审计直发轮次读写、候选关联与外层清理。显式透传 `ClaimLeaseLost` 至专用出口，保留普通格式错误和网络错误的原语义。失权后旧执行不得再写评论、改标签、推送或创建 PR。保留非零结果和本地诊断。
2. 在现有心跳生命周期内按精确认领保存短期事实。仅接纳明确已自停且已离开执行槽、无存活子任务的记录。并发访问沿用原锁，网络调用放在锁外。释放普通认领、同号异仓、旧回调不得污染新认领。消费、被替代、关闭或进程退出后清理。
3. 在 `reconcile_stale_attempts` 既有开关和排除集内，检查开放状态、running 标签、最新可信评论 ID、机器和服务端更新时间。仅当匹配本机自停事实且完整租期已过，才替代本机 PID 存活判断。读取不全保留待查。新持有者、人工决定、关闭或标签已变则撤销旧意图。普通活任务、工作流占用、远端认领和旧格式保持既有策略。
4. 复用 `decide_stale_attempt_disposition`、去重标记与标签条件更新。写前复核归属，竞争失败立即退出。仅新仲裁获胜者可继续交付，不能复活旧写权限。优先处理同轮未完交接，已有 PR 核验分支、提交与轮次，未知写入先查账。仍有返工、无有效工作区或预算耗尽时沿用原有处置，不能靠重领清零。断点复用必须满足原有代码树和验证前提。

### 7.2 Change Impact Tree

```text
src/backend/core/use_cases/
├── coordination_heartbeat.py、run_agent_once.py             自停与退出事实
├── agent_runner_direct_pr_round.py、agent_runner_orchestration_runtime.py  失权传播与收尾
├── run_agent_daemon.py、agent_runner_reconcile.py           在途排除与精确匹配
└── agent_runner_stale_attempt.py、agent_runner_recovery_selection.py  沿用判定与只补交接
tests/ → test_coordination_heartbeat.py、test_agent_runner_direct_pr_round.py、test_agent_runner_reconcile.py
docs/guides/agent-runner.md → 解释自停与回收的两个时钟
```

编排留在 core，远端调用走现有 GitHub 端口，持久化仍用恢复账本。无新表或对外协议。

### 7.3 Executor Drift Guard

从仓库根运行 `rg -n 'ClaimLeaseLost|DirectPrRoundError|release_claim|_reconcile_one_issue|in_flight_issue_numbers' src/backend/core/use_cases`。核对所有宽泛捕获、并发退出顺序和已发布清理路径。若自停事实无法精确绑定到评论，先修订设计。

### 7.4 Flow

```mermaid
flowchart LR
    A[心跳自停] --> B[旧执行退出并释放执行槽]
    B --> C{同一认领且已过期}
    C -->|未知或未到期| D[等待后重新读取]
    C -->|已被替代或人工收尾| E[放弃本机恢复]
    C -->|是| F[原对账与仲裁]
    F -->|新认领成功| G[沿用返工或补交接]
```

### 7.5 Risk Classification Register

| 变化 | 等级 | 判定依据 | 介入 | 验证 |
| --- | --- | --- | --- | --- |
| 失权传播与停止写入 | R3 | 跨机并发写 | 人确认第一项 | rv-1 |
| 自停记录、条件回收与交接 | R3 | 重复派工、重复发布 | 人确认第二项 | rv-2、rv-3 |
| 说明与历史行为 | R1 | 误判两个时钟 | 自动 | 文档构建与既有回归 |

### 7.6 Realistic Validation Plan

以下为实施时的必验计划。先在 `tasks/evidence/P0-BUG-20261214-112143-resume-fenced-daemon-claims/scripts/` 编写隔离场景，每项用独立的临时 HOME、真实 Git 仓库、bare 远端和 SQLite。只替换外部 gh 服务和模型进程，未知调用立即失败。脚本在临时仓库里运行下列真实命令，以轮询条件和超时控制退出。设测试仓库租期 120 秒，回收阈值 18,000 秒，启用对账。用受控远端持续拒绝续约触发真实自停，随后恢复读取，按完整租期等待。保留睡眠墙钟单测，禁止让真实工作机休眠。负控在测试边界或旧树运行，正向场景在独立干净状态重建。

```yaml
- id: rv-1
  behavior: 直发 PR 保存进度时失去执行权，另一台机器已接手
  reviewer: verifier
  real_entry: "kc daemon run --repo . --interval 2 --concurrency 1"
  expected: 旧执行非成功退出，不再发布、不改接手者的标签，不报告普通实现失败。
  tier: R3
  test_layer: sandbox
  required_for_acceptance: true
  mock_boundary: "只替换 gh 和模型进程。令直发检查点写入前丢失认领，保留生产归属检查与异常处理。"
  critical_value_source: "从实际认领评论获取 ID，受控远端追加不同机器的可信认领，记录写请求来源。"
  must_cross: "daemon → 心跳自停 → 直发选择或更新 → 单任务失权出口 → 下轮对账"
  forbidden_bypasses: "不得直接调用异常处理器、手写最终标签，或把 daemon 进程退出当作单任务退出。"
  fresh_state_probe: "新进程读取远端评论、标签、Git refs 与本地日志，确认新持有者未被覆盖且旧任务已退出。"
  final_tree_evidence: "rv-1-ownership.log 记录最终 tree、两条认领 ID、最后一次旧写和退出信号。认领或异常路径改变须重跑。"
  negative_control: "在改动前的树上令写检查点前的真实归属检查失败，并在另一轮只破坏远端响应格式。"
  expected_fail: "旧树将失权包装成普通直发错误。普通响应错误若也进入失权出口则失败。"
- id: rv-2
  behavior: 守护进程还活着，旧执行已退出，原认领已过期，无人接手
  reviewer: verifier
  real_entry: "kc daemon run --repo . --interval 2 --concurrency 1"
  expected: 下次符合条件的对账只处置一次。新认领成功后恢复原工作，重放同一轮不重复派工。
  tier: R3
  test_layer: sandbox
  required_for_acceptance: true
  mock_boundary: "同一真实 daemon 跨过续租故障与恢复，不重启。控制 gh 续租响应与模型进程输出。"
  critical_value_source: "首次运行写出的机器、评论 ID、服务端更新时间、工作区文件和会话记录。"
  must_cross: "旧执行释放 → 在途排除 → 本机对账 → 条件更新 → 新认领 → 恢复执行"
  forbidden_bypasses: "不杀父进程、不压低回收阈值、不手改标签或直接播种自停记录。"
  fresh_state_probe: "新进程对照原 PID、远端认领序列、恢复次数和执行器启动记录，连续两次轮询后核对保留的工作。"
  final_tree_evidence: "rv-2-resume.log 绑定最终 tree、租期、对账时序与预算。调度或去重变更后重跑。"
  negative_control: "用同机同 PID 的正常续约任务作对照，再分别禁用对账、耗尽原预算。"
  expected_fail: "若活任务被重领、禁用后自动恢复、耗尽后再派工，或正例一直等待 PID 消失，均失败。"
- id: rv-3
  behavior: PR 已创建，交接确认前中断，首次恢复时读不到远端
  reviewer: verifier
  real_entry: "kc daemon run --repo . --interval 2 --concurrency 1"
  expected: 读不到时保留现场，恢复可读且归属明确后只补交接。不重复开 PR，不再调用实现者。
  tier: R3
  test_layer: sandbox
  required_for_acceptance: true
  mock_boundary: "受控远端保存实际开 PR 请求，先拒绝读取后恢复，保留真实直发轮次与恢复账本。"
  critical_value_source: "首次创建返回的 PR、直发轮次、分支和 Git 实际提交。"
  must_cross: "直发发布 → 交接失权 → 对账 → 再准入 → 查找已发布轮次 → 补交接"
  forbidden_bypasses: "不预填已交接状态，不手工重开 Issue，不跳过恢复仲裁。"
  fresh_state_probe: "独立读取远端 PR 数、请求序列、交接标记和执行器记录，核对同轮只创建一次。"
  final_tree_evidence: "rv-3-handoff.log 摘录最终 tree、远端 PR 身份和读写顺序。交接逻辑变化后重跑。"
  negative_control: "独立场景让同分支返回不同提交的 PR，并在另一场景人工关闭原 Issue。"
  expected_fail: "错误复用异版本 PR、读失败时重发或关闭后重启均判失败。"
```

失败先区分心跳自停、线程仍在执行、远端未过期和对账未开启。复跑命令写入证据清单，单项控制在仓库超时内。先跑 `uv run pytest -o addopts= -q tests/test_coordination_heartbeat.py tests/test_agent_runner_claim_lease.py tests/test_agent_runner_reconcile.py tests/test_agent_runner_direct_pr_round.py`，再跑 `just test` 与 `uv run mkdocs build --strict`。

## 8. Delivery Dependencies

- Depends on tasks/issues:
  - none
- Gate type: none
- Sequence: via-main
- Notes: 无上游任务。从最新 main 独立分支实施。合入前同步主线，重跑受影响的认领与恢复场景。

## 9. Acceptance Checklist

### 9.1 人读呈递区（Human Review Surface）

无主演示：只改变后台归属判定。rv-1 至 rv-3 是执行日志与远端读回，由 verifier 核查。人只需核对两项边界决策。

### 9.2 Acceptance Evidence Package

在 `tasks/evidence/P0-BUG-20261214-112143-resume-fenced-daemon-claims/` 保存 `evidence.json`、三份日志、验证计划、证据报告和独立验证报告。`P0-BUG-20261214-112143-resume-fenced-daemon-claims.evidence-report.md` 以 `## 人审导航 / Human Review Navigation` 开始，先列停写和恢复的实际结论、失败对照与最终 tree，再附回归结果。

### Human-Confirmed

- [ ] 认可旧执行失权后停写且保留中断信号的边界，依据为报告中的两台机器写入顺序。
- [ ] 认可仅在前置条件全部满足后恢复的策略，依据为报告中的到期、只补交接与拒绝接手样例。

### Behavior Acceptance

- [x] 失权异常完整透传，普通直发错误仍按原分类处理。旧任务无后续发布或失败标签写入。
- [x] 只处置同一认领一次。保留原预算、在途排除、人工终态和跨机仲裁。

### Validation Acceptance

- [x] rv-1 通过 `kc daemon run` 覆盖直发选择和更新两个位置，记录旧执行非成功结果。
- [x] rv-2 在同一守护进程内完成正反对照，证明未重派活任务。
- [x] rv-3 独立读回原 PR，确认读失败没有触发重复发布。

### Documentation Acceptance

- [x] 指南区分自停与过期回收，记录定向回归、本地核心测试及文档构建结果。

## 10. Functional Requirements

- FR-1：失权信号穿过直发检查点读写，旧执行非成功结束且不触发普通失败写入。
- FR-2：只保留能绑定到精确认领的本机自停事实，确认退出后才可供对账使用。
- FR-3：尊重对账开关、可信最新归属、完整租期、人工决定、在途排除和重新仲裁。
- FR-4：复用原恢复预算、工作区、返工与检查点。未知写入须先对账。
- FR-5：已有同轮同版本 PR 时仅补交接，过期事实清理后重放无重复动作。

## 11. Non-Goals

不调整系统电源策略、默认租期或并行上限。不跨机同步工作区，不新增后台服务、CLI、数据库表或绕过权限的恢复入口。

## 12. Risks And Follow-Ups

服务端时间和本地时钟偏差、交接中途换人都可能造成误判。沿用租期判定并在写入前复核。出现重复发布或误抢时撤回提前对账入口，保留自停和旧恢复逻辑。若仍反复发生休眠中断，再评估常在线执行环境。

## 13. Decision Log

| ID | 选择 | 放弃 | 原因 |
| --- | --- | --- | --- |
| D-01 | 失权后由新认领继续 | 原进程醒来直接发布 | 睡眠期间可能已有其他持有者。 |
| D-02 | 同一进程内保留精确退出事实 | 全仓统一降低回收阈值 | 长任务仍可能健康运行，进程崩溃已有独立处理。 |

### Final Reconciliation

- Interpretation: 两项边界仍待人确认；实现按已勾选的解读执行。
- Public behavior and contracts: 直发失权改为 `ClaimLeaseLost` 非成功退出；自停后的本机对账新增 `self_fenced`，不改 CLI 退出码契约。
- Related PRD status: 复用既有租约、对账和直发交接，无新协议。
- Requirements and risks: 单元测试覆盖失权透传、槽位清空后的一次性自停对账和租期未满等待。rv-1 至 rv-3 已用 `kc daemon run` 跑完。
- Reconciled differences: 直发选择与更新的失权出口和三条沙箱日志一致。两项 Human-Confirmed 仍待人确认。
- Validation blocker: 无。三条 `kc daemon run` 沙箱已通过。
- Validation follow-up: 自动验证已完成，保留两项 Human-Confirmed 待验收。

## Change Log

### 记录验证阻塞
- Type: evidence
- Before: 验收状态为未开工，Final Reconciliation 未填写阻塞原因。
- After: 行为项按单元测试勾选；验收状态改为验证阻塞，并写明 rv-1 至 rv-3 尚未用 `kc daemon run` 取证。
- Reason: 真实入口沙箱依赖受控远端和完整租期等待，本轮没有跑完，不能把单元测试写成 Realistic Validation。
- Impact: 执行器验收项里的三条验证保持未勾选，不进入待人工验收。
- Review: 待补跑沙箱后由执行器更新。

### 补齐三条守护进程沙箱
- Type: evidence
- Before: Final Reconciliation 写 rv-1 至 rv-3 未执行，Validation Acceptance 三项未勾选。
- After: 三份 `kc daemon run` 日志与当前实现一致。rv-1 同时覆盖直发选择和更新，失权从检查点退出。验收状态改为待人工验收，两项 Human-Confirmed 仍留空。
- Reason: 直发检查点写入被普通错误包住时，要在写入失败后再次核对已经自停的认领。
- Impact: 真实入口证据可以复核；人仍需确认两项边界。
- Review: 由 verifier 对照 `tasks/evidence/P0-BUG-20261214-112143-resume-fenced-daemon-claims/`。

### 补齐跨机接手与待返工的回归验证

- Type: evidence
- Before: 新持有者租约也过期时，旧的自停记录可能让队列一直跳过待返工任务。
- After: 可信新认领替换旧记录，确认关闭或移除运行标签后清理。读取失败保留现场。
- Reason: 独立复核指出旧记录的清理只覆盖了部分本机对账路径。
- Impact: 三条新增失败用例已通过。五个生命周期用例、三条沙箱与五组对照的结果见同名证据目录。
- Review: 独立复核通过，保留两项人工验收。
