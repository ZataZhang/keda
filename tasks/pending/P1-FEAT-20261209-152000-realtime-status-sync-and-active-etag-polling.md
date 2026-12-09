# PRD: 本机状态直推单条快照与活跃任务 ETag 轻量轮询

- GitHub Issue: https://github.com/ZataZhang/keda/issues/569

> 🚦 **交付前置**：无阻塞前置依赖（`none`）。
> ⏳ **验收状态**：未开始实施。

Part A 供需求方审阅行为与选择。Part B 供执行器实施。

## Feature Overview (功能一览)

- **本机状态跃迁即时刷新单条快照**（FR-1）：复用现有 `monitor_issue_refresh.py` 的单条局部刷新能力，在 `kc daemon` / `kc run` / `kc recover` / `review_once` 的关键状态跃迁点（开始认领、进入/离开 `waiting_for_checks`、创建 Draft PR、切换工作流标签、运行结束/阻塞）即时更新本地 `console.db` 监控快照，消除本机已推进但看板仍显示数分钟前旧状态的延迟。
- **活跃任务 ETag 条件轻量轮询**（FR-2）：在 `MonitorSyncScheduler` 与 GitHub REST 客户端上新增面向活跃任务（`running` / `waiting_for_checks` / `supervising`）的短周期（默认 15~30 秒）`If-None-Match`（ETag）条件轮询；远端返回 `304 Not Modified` 时不消耗 GitHub API 限流配额，一旦 CI 结束或 Issue/PR 在网页端发生状态变化，十几秒内自动局部刷新快照并触发下一步调度/回写。
- **保留现有全仓周期同步与离线容错**（FR-3）：全仓周期同步继续负责发现新 Issue 与兜底对账；ETag 轮询或单条刷新失败时降级记日志，绝不阻塞主执行链或破坏现有快照。

---

# Part A · 人审层 (Review Layer)

## 1. Introduction & Goals

### Problem Statement

当前 KedaCode 的值守看板与后台调度经常出现明显的状态滞后感，核心来自两层延迟：

1. **本机状态变化未即时同步到快照**：`kc daemon`、`kc recover` 与 `kc console` 运行在同一台机器、共用 `~/.kedacode/console.db`，但 `daemon` 在开始认领、建完 Draft PR、从 `waiting_for_checks` 唤醒进入下一轮监督等关键跃迁点，没有立即把单条快照同步到 `console.db`，导致看板仍停留在数分钟前的旧快照（例如 daemon 已开始执行，看板仍显示「等待 CI」）。
2. **远端 CI 与网页端变更感知慢**：CI checks 跑完或用户在 GitHub 网页手动关闭 Issue / 合并 PR 后，必须等下一次全仓周期扫描（默认数分钟）才能感知，导致任务停在「等待 CI」或旧状态。

相比引入需要公网 HTTPS 隧道与多仓配置的 GitHub Webhook，**本机直推单条快照 + 仅对活跃任务做 ETag（`If-None-Match`）轻量轮询**无需公网运维成本，即可解决绝大多数状态不同步问题。

### Interpretation (解读回显)

| 验证方式 | 输入 / 操作 | 期望观察到的结果 |
|---|---|---|
| 🤖 自动验证 | `kc daemon` / `review_once` 将某 Issue 从 `waiting_for_checks` 唤醒进入新一轮处理，或 `kc run` 认领并创建 Draft PR。 | 关键跃迁发生后立即触发该单条 Issue 的快照局部刷新，`console.db` 中对应 Issue 快照在 1 秒内更新，看板读取到的状态不再停留在旧的 `waiting_for_checks` 或旧阶段。 |
| 🤖 自动验证 | 存在 2 个活跃任务（`agent/supervising` 且 `waiting_for_checks`），后台活跃轮询器带 `If-None-Match` 发起条件请求；第一次远端返回 `304 Not Modified`，第二次 CI 通过并返回 `200 OK` + 新 ETag。 | `304` 响应不重写快照、不触发冗余写入；`200` 响应更新 ETag 缓存并局部刷新该单条 Issue 快照（若远端已关闭则同时触发终态回写）。 |
| 🤖 自动验证 | 活跃任务 ETag 轮询遇到网络异常或 403/5xx 错误。 | 错误仅记录告警日志并保留原有快照，不影响全仓周期同步与正常 `kc daemon` 执行。 |

### Out of Scope (不做)

- **不做 GitHub Webhook / 公网隧道接入**：本机个人使用场景运维成本高于收益，留待未来公网常驻 Console 场景再独立评估。
- **不提高全仓全量扫描频率**：仅对当前处于活跃态的少量 Issue/PR 做 ETag 条件轮询，避免无谓消耗 GitHub API 配额。

---

# Part B · 执行层 (Build Layer)

## 2. Architecture & Reuse Plan

遵循四层架构 `api/ -> core/ -> engines/ -> infrastructure/`：

1. **复用单条快照刷新基础设施**（`src/backend/core/use_cases/monitor_issue_refresh.py`）：
   - 已有 `refresh_monitor_issue`、`apply_issue_refresh` 与 `bind_monitor_issue_refresh_context`。
   - 检查并补齐以下关键跃迁点的单条刷新调用（确保异步/异常容错，不拖慢主链）：
     - `agent_runner_orchestration_runtime.py`：任务被认领开始执行、进入 `needs_human` 切 `agent/blocked`、运行结束。
     - `review_once.py`：进入 `waiting_for_checks`、从 `waiting_for_checks` 唤醒进入下一轮监督/修复、监督结束。
     - `recover_publish.py`：发布恢复成功创建/复用 Draft PR 或恢复失败切阻塞。
2. **新增条件请求（ETag）支持**（`src/backend/infrastructure/`）：
   - 在 GitHub REST 读取层为单条 Issue 与 PR checks 查询提供可选 `etag: str | None` 入参，发送 `If-None-Match` 请求头；
   - 区分 `304 Not Modified`（返回未变化标记，保留原 ETag）与 `200 OK`（返回新 payload 与新 `ETag`）。
3. **新增活跃任务轻量轮询**（`src/backend/core/use_cases/monitor_snapshots.py`）：
   - 在 `MonitorSyncScheduler` 中增加活跃任务短周期检查（默认间隔 20s，可通过配置调整，最低 10s）：
   - 从本地快照筛选当前活跃的 Issue（标签含 `agent/running` / `agent/supervising` 或状态为 `waiting_for_checks`），上限保护（如单轮最多 20 条）；
   - 带内存 ETag 缓存查询单条 Issue / PR checks；仅在返回 `200`（内容确有变化）时调用 `refresh_monitor_issue` / `apply_issue_refresh` 更新单条快照，并在 Issue 已关闭时复用 `persist_monitoring_result` 的闭环回写逻辑。

## 3. Realistic Validation Plan & Acceptance Checklist

### Validation Plan

1. **单元测试与集成测试**：
   - `tests/test_monitor_snapshots.py` / `tests/test_runtime_dashboard.py`：覆盖 ETag `304` 跳过写入、`200` 局部刷新快照、活跃任务筛选边界、异常降级不破坏旧快照。
   - `tests/test_review_once.py` / `tests/test_agent_runner_orchestration*.py`：覆盖认领开始、`waiting_for_checks` 跃迁与唤醒、`recover` 完成后即时触发单条快照刷新。
2. **真实入口验证**：
   - 运行 `just test` 确保 lint、架构守卫与核心测试全绿。
   - 启动本地 Console / 调度器在受控 mock GitHub REST 响应下验证：单条跃迁后 `GET /agent-runner/runtime-dashboard`（或对应快照接口）立刻反映新状态，ETag `304` 不重复写库、`200` 立刻更新。

### Acceptance Checklist

- [ ] FR-1：`daemon` / `review_once` / `recover` 关键状态跃迁即时触发单条快照局部刷新，异常不阻断主流程。
- [ ] FR-2：GitHub REST 读取支持 `If-None-Match`（ETag）与 `304 Not Modified`；`MonitorSyncScheduler` 对活跃任务按短周期做 ETag 条件轮询并在 `200` 变更时局部刷新快照。
- [ ] FR-3：远端异常、无活跃任务或离线状态下优雅降级，保留旧快照且不破坏全仓周期同步。
- [ ] 补齐自动化回归测试并运行 `just test` 全部通过。
