# PRD: 降低 Runner 干预噪声（同提交阻塞熔断与失败放大器诊断）

> ✅ **交付前置**：无，可立即开工。
> 结构化声明见 §8 Delivery Dependencies，**那里是唯一事实源**。

> ✅ **验收状态**：已验收 — 验收清单已全部完成。
> 本行是 §9 Acceptance Checklist 的投影，**那里是唯一事实源**。

本 PRD 分两层：**Part A · 人审层**供需求方快速审阅问题、行为样例与关键决策，无需阅读代码路径或命令；**Part B · 执行器层**供实现者按仓库架构与验收契约落地。§1 与 §2 中的确认框归人工所有，由人工审阅并勾选后开始实现。

## Feature Overview (功能一览)

本节是 §10 Functional Requirements 的通俗投影，**并非第二事实源**；具体行为验收以 §1 行为样例表与 §7.6 为准。

- **同提交阻塞熔断，杜绝后台空转**（FR-1、FR-2）：同一 Issue 在同一代码提交（HEAD）进入阻塞（`blocked`）后，即使远端标签切换失败或未变更，后台调度也不会再反复将其作为待发布恢复任务重拾空转；仅当代码出现新提交、人工解除阻塞或显式定向运行时恢复。
- **一键定位高频失败放大器**（FR-3）：新增只读诊断命令 `kc daemon failures`，直接基于既有运行账本输出近 N 天的失败/阻塞归因分布、反复空转的 Issue 清单，以及各模型渠道的失败率与限流/断连统计，支持终端表格与 JSON 输出。
- **同步文档与随包操作技能**（FR-4）：同步更新用户文档与随包 `kedacode-operator` 技能，确保人机双方对新增诊断命令与熔断行为认知一致。
- **完整保留现有证据与质量门禁，不改前端界面、不新增配置档位**（§11）：本次不关闭或降级任何证据收集、视觉截图、独立复验或代码审查门禁，不新增数据库表，不改 Web Console 页面。

---

# Part A · 人审层 (Review Layer)

## 1. Introduction & Goals

### Problem Statement

在日常通过 KedaCode 后台流水线推进多仓库任务时，用户希望保留完整的证据包与质量门禁（用于快速理解大量 Issue 的改动意图并守住代码质量），但近期后台运行出现了严重的高频空转与故障噪声，导致大量人工时间消耗在重复救火与盲排查上。

本机运行账本（2026-11-01 至 2026-12-01）显示了两个可直接观察到的当前事实：

1. **同一提交触发阻塞后后台无限空转**：近 14 天 128 次运行中仅 19 次完成（14.8%），56 次失败（43.8%），53 次阻塞（41.4%）。其中在 2026-11-30 单日，3 个业务仓库 Issue 在发布恢复路径因外部环境缺失触发评审阻塞；当远端切换 `blocked` 标签未生效时，Issue 仍停留在 `running` 状态，且本地调度没有同提交熔断记录，导致后台每隔数分钟重复拾取同一代码提交，单日刷出 51 次重复 `blocked`。
2. **缺少一键可见的失败放大器诊断**：近 14 天 118 次失败尝试中，50.0% 源于模型渠道断连、额度耗尽或 429 限流。这些数据已落在本地运行账本里，但操作者没有现成 CLI 命令可快速看到“哪些 Issue 在空转、哪个模型渠道最不稳定、哪类阻塞最多”，只能凭体感逐个查日志。

### Interpretation (解读回显)

#### 行为样例

| 验证方式 | 输入 / 操作 | 期望观察到的结果 |
|---|---|---|
| 🤖 自动验证 | 某 `running` Issue 在本地已有干净提交，执行发布恢复时触发阻塞（例如环境缺失或人工介入需求），且远端切换 `blocked` 标签失败导致该 Issue 仍保留 `running` 标签；随后后台调度再次轮询。 | 后台调度识别到该 Issue 在当前代码提交上已有未解除的阻塞记录，直接跳过自动重拾并记录跳过日志，不再重复调用评审/复验 Agent。 |
| 🤖 自动验证 | 上述被熔断的 Issue 在本地工作树产生新的代码提交（HEAD 变化），或用户通过显式定向运行命令指定该 Issue。 | 熔断解除，调度允许对该 Issue 重新执行发布恢复或目标流程。 |
| 👀 人审 + 自动验证 | 在已有运行历史的本机执行 `kc daemon failures --days 14`（及加 `--since` / `--until` 与 `--json`）。 | 命令只读聚合指定时间窗口内的记录，输出：1）运行结果概览与失败/阻塞归因分布；2）重复失败或阻塞达到阈值（默认 ≥3 次）的空转 Issue 列表；3）按模型/执行器维度的尝试失败率与限流/断连计数。指定 `--since` / `--until` 可精确切出改动前后两个对照窗口，`--json` 输出与终端内容一致的结构化数据。 |
| 🤖 自动验证 | 在没有任何历史记录或指定不存在仓库时执行 `kc daemon failures`。 | 命令不报错崩溃，返回退出码 0 并明确提示该时间窗口内无失败/阻塞记录（JSON 模式输出空列表与零计数）。 |

以上行为样例将原样转写为 §7.6 的验收判据（oracle）；修改表中的任意单元格即直接修正最终验收标准。

#### 我默默定了这些

- `kc daemon failures` 的默认统计窗口定为最近 14 天（`--days 14`），重复空转 Issue 的高亮阈值默认定为同一时间窗内出现 ≥3 次非完成运行。
- 诊断命令归类失败原因时基于既有状态字段与错误摘要做确定性规则归类，不调用 LLM，确保秒级离线响应与零额外模型费用。
- 历史升级前已写入且不含 `head_sha` 的旧 `blocked` 记录不触发熔断，避免误拦旧任务；新触发一次阻塞后自动生效。

#### 我理解为不做

- **不关闭、不降级任何现有证据或质量门禁，不新增“轻门禁档位”配置**：证据包与截图是用户快速理解 Issue 的核心入口，独立复验、视觉证据与发布前 AI 评审的现有行为全部保持不变。
- **不做自动切换或自动屏蔽模型供应商的动态路由引擎**：本次通过诊断命令把不稳定渠道暴露出来，由人决定如何调整配置，避免引入复杂的自动降级状态机。
- **不做新的前端页面或 Web Console 图表改版**：本次只通过 CLI 提供一键失败诊断，保持最小改动范围。

#### 解读正文

我将你的诉求理解为：**在不削弱现有证据呈递与代码质量门禁的前提下，先精准消除两类最消耗人工时间的噪声——修掉同提交阻塞在后台无限空转的 Bug，并补上一条基于既有运行账本的只读失败诊断命令**，让你 10 秒看清失败放大器在哪里（如不稳定模型渠道或空转 Issue），不再靠体感盲查。

具体边界：
- **同提交阻塞熔断**解决的是“同一份代码在同一个阻塞点反复空转刷屏”的问题；若代码确实更新了或人明确要求重试，系统必须立刻恢复，不能把 Issue 永久锁死。
- **失败诊断命令**解决的是“快速按数据定位高频失败放大器”，只读消费既有运行账本，不引入新持久化表，也不改动现有质量门禁。

- [x] 我确认这段解读与行为样例准确表达了我的需求。

### What The User Gets

- **后台遇到阻塞只报一次就停住**：即使远端标签因权限或缺失未能切换到 `blocked`，同一提交遇到阻塞后后台也会立刻停手，带着已有证据与缺口说明交给人决定，不再每 5 分钟空转烧 token。
- **证据与代码质量底线零折损**：所有现有证据报告、截图要求、独立复验与发布前 AI 评审保持原样。
- **10 秒看清失败率根因**：一条 `kc daemon failures` 命令直接指出最近是“哪个模型渠道在狂报 429/断连”、“哪几个 Issue 在空转”、还是“哪类阻塞最多”，让边用边修有数据抓手。

### Measurable Objectives

1. **空转归零**：在模拟远端标签切换失败的集成测试中，同一 Issue 在同一 `HEAD` 触发阻塞后，后续连续 3 轮后台轮询对该 Issue 的重拾次数为 `0`；新提交产生或显式定向运行时重拾恢复为 `1`。
2. **诊断命令准确且离线秒出**：`kc daemon failures --days 14 --json` 在真实本机账本（或等价测试库）上正确输出近 14 天的结果汇总、归因计数、空转 Issue 列表与执行器失败率，且零网络请求、零 LLM 调用。
3. **既有门禁与证据零回归**：不修改任何门禁默认值或证据收集逻辑，既有核心回归测试全绿。

---

## 2. Human Review Map (介入与风险地图)

以下 2 项涉及核心调度行为与对外 CLI 契约，请你一次性确认。确认后实现阶段自动推进，终点统一验收。

### 决策 1：同提交阻塞后的熔断与解除规则

当一个处于 `running` 状态的 Issue 在发布恢复阶段触发阻塞（例如环境缺失或需人工介入），即便远端把标签改成 `blocked` 失败，系统也会以本地运行账本中“该 Issue 最近一次在当前代码提交上的终态为 `blocked`”作为第二道防线，跳过后续自动重拾。

风险在于如果解除条件过严，用户修复环境后可能不知道为什么后台没自动继续。因此推荐解除条件为满足以下任一即自动恢复：1）该 Issue 本地工作树出现了新的 `HEAD` 提交；2）评论线程出现了新的返工（rework）或人工解阻信号；3）用户显式运行 `kc run --issue <N>` 定向推进。

**请确认：** 是否接受“远端标签 + 本地同提交熔断”双保险，并采用上述三条自动解除条件？
**验收：** 在远端切换标签失败的复现场景下，连续后台轮询不再重拾该提交；推送新提交或显式定向运行后自动恢复。

- [x] 同意推荐方案（双保险 + 新提交/人工信号/显式定向运行即解除）
- [ ] 需要调整解除条件（请直接修改上方规则后勾选此项）

### 决策 2：失败放大器诊断入口的位置与输出形态

推荐把失败诊断命令挂在既有 `kc daemon` 子命令组下，命名为 `kc daemon failures [--days 14] [--since YYYY-MM-DD] [--until YYYY-MM-DD] [--repo <id>] [--json]`，直接复用现有的运行历史统计逻辑，不新增顶层命令，也不新增数据库表。

这样做的权衡是短期内不在 Web Console 页面新增专门面板，优先以最低维护成本提供命令行和脚本/Agent 可直接消费的 JSON 诊断能力，同时通过 `--since` / `--until` 支持改动前后的精确窗口对照。

**请确认：** 是否接受新增 `kc daemon failures`（含 `--since` / `--until` 时间窗对比参数）作为本次失败诊断的唯一入口？
**验收：** 运行 `kc daemon failures --days 14`、`--since` / `--until` 与 `--json` 能准确列出归因分布、空转 Issue 与各执行器失败率。

- [x] 同意推荐方案（新增 `kc daemon failures`，支持人读表格与 `--json`）
- [ ] 改为其他子命令名（请直接修改上方命令名后勾选此项）

### 自动门禁，不需要逐项人工审阅

以下变更属于受控内部逻辑或纯配套文档，由执行器与自动化测试门禁直接把关：
- `kc daemon failures` 的空数据、时间窗口边界与仓库过滤（单测 + CLI 集成测试）
- 仓库架构依赖检查、代码规范检查、`docs/` 与随包 `kedacode-operator` 技能同步（`just lint`、`check_architecture.py`、`mkdocs build --strict`）

### 本次明确不涉及

- 不修改任何现有验证门禁、证据收集或配置默认值（无新增配置档位）。
- 不修改数据库表结构（无 Alembic 迁移、无 SQLite schema 变更）。
- 不修改 `frontend-admin/` 与 `frontend-public/` 前端代码或 HTTP API。

---

## 3. Usage And Impact After Implementation

| 角色 | 入口变化与使用方式 | 向后兼容性 |
|---|---|---|
| **开发者 / 仓库运维者** | 1. 后台遇到环境阻塞的 Issue 不再无限空转刷屏，人工看到一次 `blocked` 后按需介入即可。<br>2. 体感失败率升高时执行 `kc daemon failures --days 14`（可加 `--repo <id>`），10 秒定位空转 Issue、高频阻塞归因与不稳定模型渠道。 | 所有现有仓库配置、门禁语义、证据包格式与 PR 流程完全不变。 |
| **主 Agent / `kedacode-operator`** | 可直接调用 `kc daemon failures --json` 获取结构化失败归因，辅助用户做渠道排查或问题分诊；随包 skill 同步更新该命令用法。 | 既有 `kc daemon status`、`kc run` 等命令签名与退出码不变。 |

---

## 4. Requirement Shape

- **Actor**：仓库运维者 / 开发者、后台调度进程（`kc daemon` / `run_once`）、主 Agent（通过 `kc` CLI）。
- **Trigger**：
  1. `run_once` / `kc daemon` 在发布恢复路径遇到 `blocked` 终态，且后续轮询再次扫描该 Issue；
  2. 用户或主 Agent 执行 `kc daemon failures`。
- **Expected Behavior**：
  1. 同 Issue 同 `HEAD` 进入 `blocked` 后停止自动重拾，直到代码变动或人工显式解阻/定向运行；
  2. `kc daemon failures` 离线只读聚合既有账本，输出归因分布、空转 Issue 列表与执行器稳定性指标。
- **Explicit Scope Boundary**：仅限后端调度防空转逻辑与 `kc daemon failures` 只读 CLI 子命令，不触碰任何质量门禁开关、证据包规则、前端界面或数据库 schema。

---

# Part B · 执行器层 (Build Layer)

## 5. Repository Context And Architecture Fit

### 现有代码路径与复用候选

| 能力 | 现有最接近路径 | 复用方式 |
|---|---|---|
| 队列扫描与 `running_publish_recovery` 选型 | `src/backend/core/use_cases/agent_runner_orchestration_queue_pass.py` | 在 `running_candidates` 分流进入 `running_publish_recovery` 前，复用既有 `run_history_store` 与 worktree `HEAD` 查询，增加同 HEAD `blocked` 熔断判断。 |
| `blocked` 落账与远端打标 | `src/backend/core/use_cases/agent_runner_orchestration_runtime.py`、`src/backend/core/use_cases/agent_runner_failure_marking.py` | 在记录 `blocked` 终态时附带当前 worktree `head_sha`（写入既有 `prd_lifecycle_events.detail_json`，不改表结构），并在 `_mark_issue_blocked` 切标签失败时显式记录结构化告警。 |
| 历史运行聚合 | `src/backend/core/use_cases/console_stats.py`、`src/backend/infrastructure/persistence/console_store_history.py` | 在 `console_stats.py` 复用 `IRunHistoryStore` 的只读查询接口，新增纯聚合函数 `build_failure_diagnostics`。 |
| CLI 参数解析与命令分发 | `src/backend/api/cli_parser_runner_commands.py`、`src/backend/api/cli_parsed_commands/runner.py` | 在 `daemon_subparsers` 下新增 `failures` 子命令，复用既有 `console_store` 装配 facade 与 JSON 输出约定。 |
| 随包操作技能与文档 | `src/backend/engines/agent_runner/templates/skills/kedacode-operator/SKILL.md`、`docs/guides/agent-runner.md` | 同步 `kc daemon failures` 与同提交阻塞熔断行为说明。 |

### 架构与依赖边界

- 严格遵守四层依赖方向：`src/backend/api/ -> src/backend/core/ -> src/backend/engines/ -> src/backend/infrastructure/`。
- `console_stats.py` 中的失败归因聚合与 `agent_runner_orchestration_queue_pass.py` 中的熔断判断均属于 `core/` 纯业务规则，仅通过 `IRunHistoryStore` 接口读取历史，不得直接导入 `sqlite3` 或具体 store 实现。
- `api/` 的 `kc daemon failures` 命令通过 `core/` 装配 facade 获取 `IRunHistoryStore`，不直接触碰 `infrastructure/`。

### Frontend Impact

`No frontend impact` — 本次改动完全位于后端 runner 调度防空转逻辑与 `kc` CLI 只读诊断命令，不修改 `frontend-admin/`（Vite + React）或 `frontend-public/`（Next.js）的任何页面、组件、路由或 HTTP API 契约。

### 现有 PRD 关系检查

已检查 `tasks/pending/` 全部 11 份待办 PRD：
- `tasks/pending/P1-FEAT-20261126-214529-configurable-durable-workflows.md`：规划通用可配置工作流节点与恢复机制，依赖尚未落地的 `agent-interruption-recovery`。本 PRD 聚焦当前调度空转 Bug 修复与只读失败诊断，**不与其重复，也不构成阻塞或依赖关系**，可独立交付。
- 其余待办 PRD 均无顺序依赖。
- 因此 §8 `Delivery Dependencies` 声明为 `none`。

---

## 6. Recommendation

### Recommended Approach

采用**两点最小改动方案**，全部挂接在现有扩展点上，不新增配置概念、不削弱质量门禁：
1. **复用既有 `run_history_store` 做同 HEAD 阻塞熔断**：不新增本地状态文件或数据库表。在 `blocked` 落账时把 `head_sha` 写入既有 `prd_lifecycle_events.detail_json`，`running_publish_recovery` 选型前查一次最近终态即可判断是否同 HEAD 阻塞。
2. **在 `console_stats.py` 增加纯函数失败诊断并挂到 `kc daemon failures`**：复用既有 `IRunHistoryStore` 查询，只读聚合，零持久化变更。

### 为什么不采用更重方案（Redundancy Gate）

- **拒绝新增 `delivery_profile` 等配置档位**：现有配置已有独立门禁开关，新增档位属于不必要的配置加法，且容易造成质量门禁与证据呈递被整体降级。
- **拒绝新增“熔断状态表 / 冷却文件”**：`console.db` 已经完整记录每次运行的 `outcome` 与生命周期事件，另建状态文件会引入双写不一致与清理负担。
- **拒绝新增自动切换模型渠道的状态机**：模型渠道 429/断连策略与账号额度强相关，先通过 `kc daemon failures` 暴露数据由人决策，ROI 更高。

### Proposed Solution Summary (实现机制)

1. **输入与事实源**：`blocked` 熔断依据由 runner 自身写入的既有运行账本事实（`prd_lifecycle_events` 终态与 `head_sha`）决定；`kc daemon failures` 只读消费既有 `run_records` 与 `attempt_records`。
2. **核心挂载点**：
   - `agent_runner_orchestration_runtime.py`：进入 `blocked` 终态写生命周期事件时，安全读取并附带当前 worktree `head_sha`（不可用时记 `None`）；
   - `agent_runner_orchestration_queue_pass.py`：在 `running_candidates` 判定进入 `running_publish_recovery` 前，查询该 Issue 最近一次终态；若为 `blocked` 且 `head_sha` 与当前 worktree `HEAD` 一致（且非显式定向 `target_issue_number`），则跳过并记日志；
   - `console_stats.py` + `cli_parser_runner_commands.py` + `cli_parsed_commands/runner.py`：新增 `build_failure_diagnostics` 与 `kc daemon failures` 子命令。
3. **刻意避免的复杂度**：不新增配置档位、不改门禁默认值、不新增 SQLite 表或迁移、不改动 Web 前端、不引入 LLM 分类器。

---

## 7. Implementation Guide

> This section is a living implementation guide based on current repository analysis. If implementation discovers additional affected files, hidden dependencies, edge cases, or a better path, update this PRD before proceeding.

### 7.1 Core Logic

#### A. 同提交 `blocked` 熔断流
1. **写侧（`agent_runner_orchestration_runtime.py`）**：当捕获 `(ForbiddenBlockedError, HumanActionRequiredError, IssueBlockedDuringNoChangeError, DependencyEnvironmentBlockedError)` 时，安全尝试读取当前 worktree `HEAD SHA`（读取失败降级为 `None`，绝不掩盖原始阻塞异常），随 `detail={"error_summary": ..., "head_sha": head_sha}` 写入 `record_lifecycle_terminal(...)`。同时 `_mark_issue_blocked` 若 `transition_issue_workflow_state` 失败，记录包含 Issue 号与原因的明确 `ERROR` 日志。
2. **读侧（`agent_runner_orchestration_queue_pass.py`）**：仅当 `target_issue_summary is None`（即守护进程自主扫描，而非用户显式 `kc run --issue <N>`）且候选即将归类为 `running_publish_recovery` 时，调用新 helper `_is_same_head_blocked_in_history(run_history_store, repo_id, issue.number, current_head_sha)`：
   - 查询该 `(repo_id, issue.number)` 最近一条终态生命周期事件；
   - 若最近终态为 `blocked`，且记录中的 `head_sha` 非空且等于 `current_head_sha`，则判定命中同提交熔断，跳过该候选并打 `INFO` 日志（提示：已有同 HEAD 阻塞记录，等待新提交或显式 `kc run --issue` / `kc blocked-continue`）。
   - 若 `current_head_sha` 发生变化，或最近终态不是 `blocked`，则放行。

#### B. `kc daemon failures` 失败放大器诊断
1. 在 `src/backend/core/use_cases/console_stats.py` 新增数据类与纯函数 `build_failure_diagnostics(run_records, attempt_records, *, days: int, repeat_threshold: int = 3)`：
   - **运行概览**：`total_runs`、`completed`、`failed`、`blocked`、`completion_rate`；
   - **运行失败/阻塞归因分布**：按确定性关键词规则归类为 `validation_or_review_blocked`、`harness_gate_validation`、`pre_pr_review_loop`、`provider_quota_or_network`、`runner_or_config_error`、`exhausted_retries`、`other`；
   - **反复空转 Issue 列表**：按 `(repo_id, issue_number)` 分组，筛选非 `completed` 次数 `>= repeat_threshold` 的条目，按次数降序给出 `(repo_id, issue_number, total_runs, failed, blocked, latest_error_summary)`；
   - **执行器/渠道稳定性排行**：基于 `attempt_records` 按 `agent` 统计 `total_attempts`、`failed_attempts`、`failure_rate`、`provider_or_network_failures`。
2. CLI 参数：`kc daemon failures [--days 14] [--since YYYY-MM-DD] [--until YYYY-MM-DD] [--repo <repo_id>] [--repeat-threshold 3] [--json]`。
   - 指定 `--since` / `--until` 时按闭开或闭区间（`[since 00:00:00Z, until 23:59:59Z]`，均按 UTC 日期解析，非法日期报错返回非零退出码）过滤，便于精确对比一次流程/门禁改动前后的窗口指标；未指定时回退到 `--days`（默认 14 天）。
   - 默认人读输出使用清晰分节表格；`--json` 输出机器可读 JSON（所有时间戳保持 UTC ISO8601，人读时间遵守 `docs/ai-standards/time-display.md`）。

### 7.2 Change Impact Tree

```text
src/backend/
├── api/
│   ├── cli_parser_runner_commands.py          # [MODIFY] daemon 子命令下注册 failures 解析器
│   └── cli_parsed_commands/
│       └── runner.py                          # [MODIFY] 新增 daemon failures 命令处理函数（经 core facade 读取历史）
├── core/
│   ├── shared/
│   │   └── interfaces/runner_console.py       # [MODIFY] 补齐按 (repo_id, issue_number) 查询最近终态生命周期事件的只读方法契约
│   └── use_cases/
│       ├── agent_runner_orchestration_runtime.py     # [MODIFY] blocked 终态落账附带当前 worktree head_sha
│       ├── agent_runner_orchestration_queue_pass.py  # [MODIFY] running_publish_recovery 选型前增加同 HEAD blocked 熔断检查
│       ├── agent_runner_failure_marking.py           # [MODIFY] _mark_issue_blocked 切标签失败时强化告警上下文
│       └── console_stats.py                          # [MODIFY] 新增 build_failure_diagnostics 聚合模型与纯函数
├── engines/
│   └── agent_runner/
│       └── templates/skills/kedacode-operator/
│           └── SKILL.md                       # [MODIFY] 同步 kc daemon failures 与同提交熔断说明
└── infrastructure/
    └── persistence/
        └── console_store_history.py           # [MODIFY] 实现查询最近终态生命周期事件

docs/
└── guides/
    └── agent-runner.md                        # [MODIFY] 文档化同提交阻塞熔断与 kc daemon failures

tests/
└── backend/
    ├── test_blocked_same_head_circuit_breaker.py   # [NEW] 同 HEAD blocked 熔断与解除集成测试
    └── test_daemon_failures_cli.py                 # [NEW] build_failure_diagnostics 与 kc daemon failures CLI 测试
```

> 以上文件清单为起点而非穷举；实现前须执行下方 Executor Drift Guard 确认全部受影响点。

### 7.3 Risk Classification Register

| Change Point | Tier | Decisive Dimension / Override | Intervention | Oracle / Gate |
|---|---|---|---|---|
| 同提交 `blocked` 熔断与自动解除（`queue_pass` + `runtime`） | `R2` | 跨组件持久化调度状态与恢复正确性（固定区：`core/` 编排） | Human confirmation + strong oracle | `rv-1`、`rv-2` |
| `kc daemon failures` 失败归因聚合与 CLI 输出 | `R1` | 只读诊断接口，单模块受控，可回滚 | Human confirmation（CLI 契约）+ failure-discriminating test | `rv-3`、`rv-4` |
| `docs/` 与随包 `kedacode-operator` 同步 | `R0` | 纯文档与技能说明同步 | Executor + automated gate | `just lint`、`check_architecture.py`、`mkdocs build --strict` |

### 7.4 Executor Drift Guard

实现前与提交前执行以下检索，确认没有遗漏的调度选型点或 CLI 分发点：

```bash
rg -n "running_publish_recovery" src/backend/
rg -n "_mark_issue_blocked" src/backend/
rg -n "daemon_subparsers|daemon.*status" src/backend/api/
```

### 7.5 Flow Diagram

```mermaid
flowchart TD
    A[kc daemon / run_once 轮询] --> B{扫描 running 候选}
    B --> C{存在本地干净 commit?}
    C -- 否 --> Z[跳过]
    C -- 是 --> D{本地账本最近终态为 blocked<br/>且 head_sha == 当前 HEAD?}
    D -- 是且非显式定向 --> E[触发同提交熔断：跳过重拾并记日志]
    D -- 否或 HEAD 已变 --> F[进入 running_publish_recovery]
    F --> G[沿用既有完整验证与证据门禁]
    G --> H{是否触发 blocked?}
    H -- 是 --> I[记录 blocked + head_sha<br/>尝试切换远端 blocked 标签]
    H -- 否 --> J[正常发布 PR]
```

### 7.6 Realistic Validation Plan

```yaml
- id: rv-1
  behavior: "某 running Issue 在本地已有干净提交，执行发布恢复时触发阻塞且远端切换 blocked 标签失败，随后后台调度再次轮询时不重复重拾"
  tier: R2
  reviewer: verifier
  real_entry: "在临时 git 仓库与真实 SQLite console.db 上调用 run_once（仅用 fake GitHubClient 模拟 transition_issue_workflow_state 抛错并保持 running 标签），连续执行 3 轮轮询"
  expected: "第 1 轮记录 blocked 及当前 worktree head_sha；第 2、3 轮调度跳过该 Issue，agent 调用总次数恒为 1（不再增加），run_records 不新增重复 blocked 行"
  mock_boundary: "仅 fake GitHubClient 传输层与 agent 子进程调用；git worktree、SQLite ConsoleStore 与 run_once 调度编排全真实"
  critical_value_source: "真实 git worktree 的 git rev-parse HEAD 与 SQLite console.db 中的真实落库记录"
  must_cross: "真实 git worktree、真实 SQLite ConsoleStore、真实 run_once 队列调度路径"
  forbidden_bypasses: "不得 mock 队列筛选函数本身或直接跳过 SQLite 持久化"
  fresh_state_probe: "每轮轮询重新实例化读写 store 查询 run_records 与 prd_lifecycle_events 计数"
  final_tree_evidence: "在最终提交树上执行 pytest 并记录测试输出到 tasks/evidence/<prd-stem>/rv-1-blocked-circuit-breaker.txt"
  negative_control: "关闭同 HEAD 熔断检查或清空账本中该 Issue 的 head_sha 后，第 2 轮会再次拾取并使调用次数变为 2"
  command: "uv run pytest tests/backend/test_blocked_same_head_circuit_breaker.py -q --no-testmon"
  test_layer: integration
  required_for_acceptance: true

- id: rv-2
  behavior: "被熔断的 Issue 在本地工作树产生新提交（HEAD 变化），或用户通过显式定向运行指定该 Issue 时，熔断解除并重新执行"
  tier: R2
  reviewer: verifier
  real_entry: "复用 rv-1 的临时 git 仓库与 SQLite console.db：场景 A 在 worktree 新建一次 git commit 后跑 run_once；场景 B 保持原 HEAD 但以 target_issue_number 显式调用 run_once"
  expected: "场景 A 与场景 B 均解除跳过，重新进入处理路径且调用计数 +1"
  mock_boundary: "仅 fake GitHubClient 传输层与 agent 子进程调用；git commit、SQLite ConsoleStore 与 run_once 入口全真实"
  critical_value_source: "真实 git commit 产出的新 HEAD SHA 与显式 target_issue_number 参数"
  must_cross: "真实 git worktree、真实 SQLite ConsoleStore、真实 run_once 入口"
  forbidden_bypasses: "不得手工删除数据库记录来伪造解除"
  fresh_state_probe: "新 store 会话验证最新 run_records 时间戳与次数递增"
  final_tree_evidence: "在最终提交树上执行 pytest 并记录输出到 tasks/evidence/<prd-stem>/rv-2-circuit-breaker-release.txt"
  negative_control: "不产生新 commit 且不传 target_issue_number 时继续跳过（见 rv-1）"
  command: "uv run pytest tests/backend/test_blocked_same_head_circuit_breaker.py -q --no-testmon"
  test_layer: integration
  required_for_acceptance: true

- id: rv-3
  behavior: "执行 kc daemon failures --days 14（及 --since/--until 与 --json）准确输出归因分布、反复空转 Issue 与执行器失败率"
  tier: R1
  reviewer: human
  presentation: "真实 CLI 终端输出捕获（tasks/evidence/<prd-stem>/rv-3-daemon-failures-output.txt），附 ~10 秒自查：确认表格与 JSON 均列出归因计数、空转 Issue 及执行器失败率"
  real_entry: "通过真实子进程调用 `uv run kc daemon failures --days 14`、`--since/--until` 与 `--json`，指向灌入跨日期典型失败/阻塞样本的临时 SQLite console.db"
  expected: "退出码 0；人读表格与 JSON 输出一致包含总览、归因分布、>=3 次空转 Issue 与按 agent 统计的失败率；--since/--until 精确切分前后窗口；无网络/LLM 调用"
  mock_boundary: "无 mock，真实 CLI 子进程读取临时 SQLite console.db"
  negative_control: "传 --since/--until 排除早期样本后，输出计数准确减少；传非法日期格式返回非零退出码"
  command: "uv run pytest tests/backend/test_daemon_failures_cli.py -q --no-testmon"
  test_layer: real_entry
  required_for_acceptance: true

- id: rv-4
  behavior: "无历史记录或指定空仓库执行 kc daemon failures 不崩溃且返回 0"
  tier: R1
  reviewer: verifier
  real_entry: "通过真实子进程对空白 SQLite console.db 执行 `uv run kc daemon failures --repo nonexistent --json`"
  expected: "退出码 0，JSON 返回 total_runs=0 及空列表"
  mock_boundary: "无 mock，真实 CLI 子进程读取空白 SQLite console.db"
  negative_control: "not needed — 边界空库输入本身即可判别是否抛异常"
  command: "uv run pytest tests/backend/test_daemon_failures_cli.py -q --no-testmon"
  test_layer: real_entry
  required_for_acceptance: true
```

---

## 8. Delivery Dependencies

### Delivery Dependencies

- Depends on tasks/issues:
  - none
- Gate type: none
- Sequence: via-main
- Notes: 本 PRD 独立于 `tasks/pending/` 中的其他任务（含可配置工作流 PRD），可直接基于最新 `main` 分支开工并合入 `main`。

---

## 9. Acceptance Checklist

### 9.1 人读呈递区（Human Review Surface）

无主演示：本 PRD 为纯后端调度修复与 CLI 诊断命令（`No frontend impact`），无前端界面交互流程，以真实 CLI 终端输出作为人读呈递。

| 对应 Oracle | 人读关注点 | 呈递产物与打开方式（交付时填入） | ~10 秒自查点 |
|---|---|---|---|
| `rv-3` | `kc daemon failures` 的终端可读性与信息密度是否适合 10 秒排障 | `tasks/evidence/P1-FEAT-20261201-112000-runner-intervention-noise-reduction/rv-3-daemon-failures-output.txt`（执行 `just prd review <prd-file>` 或 `open "<相对路径>"`） | 核对表格清晰呈现近 14 天失败归因 Top 项、空转 Issue 编号与次数、以及各执行器失败率。 |

> 说明：`rv-1`、`rv-2`、`rv-4` 为纯机器可判定的调度与空库边界断言（`reviewer: verifier`），由执行器与独立 verifier 核验，不在上表重复展开。

### 9.2 Acceptance Evidence Package

#### Human-Confirmed (来自 Part A 风险地图)

- [x] 确认 §2 决策 1（同提交 `blocked` 熔断与三条解除条件）的最终行为符合预期
- [x] 确认 §2 决策 2（`kc daemon failures` 输出布局与字段）满足日常排障需求
- [x] 已审阅 §9.1 人读呈递区产物（`rv-3` CLI 诊断输出）

#### Architecture Acceptance

- [x] `uv run python hooks/shared/check_architecture.py` 通过，四层依赖方向无违规
- [x] 未新增 SQLite 表或 Alembic 迁移，`git diff --name-only` 不含 `alembic/versions/` 变更

#### Dependency Acceptance

- [x] §8 `Delivery Dependencies` 为 `none`，确认基线为最新 `main` 且无未满足前置依赖

#### Behavior Acceptance

- [x] `rv-1`：远端切标签失败时，同 Issue 同 `HEAD` 触发 `blocked` 后连续 3 轮后台轮询不再重拾，agent 调用次数保持为 1
- [x] `rv-2`：worktree 产生新提交或显式 `target_issue_number` 运行时，熔断解除并重新进入执行
- [x] `rv-3`：真实子进程运行 `uv run kc daemon failures --days 14` 与 `--json` 返回退出码 0，准确输出概览、归因分布、空转 Issue 与执行器失败率
- [x] `rv-4`：空白数据库或无匹配仓库执行 `uv run kc daemon failures` 返回退出码 0 且输出空结构

#### Documentation Acceptance

- [x] 已更新 `docs/guides/agent-runner.md` 说明同提交阻塞熔断与 `kc daemon failures`
- [x] 已同步随包技能 `src/backend/engines/agent_runner/templates/skills/kedacode-operator/SKILL.md`
- [x] `uv run mkdocs build --strict` 通过无报错

#### Validation Acceptance

- [x] 定向集成与真实 CLI 入口测试通过且非零用例执行：`uv run pytest tests/backend/test_blocked_same_head_circuit_breaker.py tests/backend/test_daemon_failures_cli.py -q --no-testmon`
- [x] 本地核心回归与静态检查通过：`just lint --full` 与 `just test`

#### Delivery Readiness

- [x] 若通过 PR 交付，PR 正文与稳定证据评论完整呈现 §9.1 呈递内容；若本地直交，完成消息完整呈递 §9.1 内容

---

## 10. Functional Requirements

- **FR-1**: 阻塞态记录代码提交指纹 — 当 `run_once` 流程因 `ForbiddenBlockedError`、`HumanActionRequiredError`、`IssueBlockedDuringNoChangeError` 或 `DependencyEnvironmentBlockedError` 进入 `blocked` 终态时，系统须在既有生命周期终态事件中记录当前 worktree 的 `head_sha`（不可读时记 `None`）；远端标签切换失败时须输出明确告警日志。
- **FR-2**: 同提交阻塞熔断与解除 — 后台自主轮询在筛选 `running_publish_recovery` 候选时，须核对本地运行账本中该 Issue 的最近终态；若为 `blocked` 且记录的 `head_sha` 等于当前 worktree `HEAD`，则跳过本次重拾。当 `HEAD` 发生变化、存在更新的返工/解阻事件，或用户显式定向指定该 Issue 时，熔断解除。
- **FR-3**: 只读失败放大器诊断命令 — 新增 `kc daemon failures [--days 14] [--since YYYY-MM-DD] [--until YYYY-MM-DD] [--repo <id>] [--repeat-threshold 3] [--json]`，只读聚合既有 `run_records` 与 `attempt_records`，输出指定时间窗内的运行概览、确定性失败/阻塞归因分布、重复非完成次数达阈值的空转 Issue 列表，以及按执行器统计的尝试失败率与限流/断连计数，支持用 `--since` / `--until` 做改动前后的精确窗口对比。
- **FR-4**: 文档与随包技能同步 — 同步更新 `docs/guides/agent-runner.md` 与 `src/backend/engines/agent_runner/templates/skills/kedacode-operator/SKILL.md`，覆盖同提交阻塞熔断行为与 `kc daemon failures` 用法。

---

## 11. Non-Goals

1. 不新增“轻门禁交付档位（`delivery_profile`）”或任何新的配置抽象，不关闭、不降级现有证据收集、视觉截图、独立复验与发布前 AI 评审门禁。
2. 不实现自动切换或自动拉黑模型供应商的动态路由引擎。
3. 不修改 `frontend-admin/` 或 `frontend-public/` 前端界面与 HTTP 接口。
4. 不新增 SQLite 数据库表或 Alembic 迁移。
5. 不把主 Agent 交互式对话习惯编码成程序硬门禁。

---

## 12. Risks And Follow-Ups

- **风险 1（历史无 `head_sha` 记录）**：升级前已写入的旧 `blocked` 记录不含 `head_sha`。缓解方式：仅当最近 `blocked` 记录的 `head_sha` 非空且匹配当前 `HEAD` 时触发熔断，避免误拦旧记录；首次新阻塞后即生效。
- **风险 2（关键词归类随报错文案漂移）**：`kc daemon failures` 的运行级归因基于 `error_summary` 规则匹配，未来新增报错文案可能落入 `other`。缓解方式：保持规则集中在 `console_stats.py` 单一纯函数中，并在 `other` 桶附带原始摘要前缀，便于后续低成本增补。
- **可选后续（需触发条件）**：若后续用户频繁在 Web Console 查看失败归因，再复用 `build_failure_diagnostics` 暴露只读 API 并在 `frontend-public/` 增加轻量卡片；当前 CLI 已足够满足排障需求，暂缓前端投入。

---

## 13. Decision Log

| ID | Decision Question | Chosen | Rejected | Rationale |
|---|---|---|---|---|
| D-01 | 同提交 `blocked` 熔断状态存在哪里？ | 复用既有 `prd_lifecycle_events` 终态记录附带 `head_sha` | 新增 SQLite 熔断表或本地 JSON 冷却文件 | 零 schema 变更与双写风险，且与既有运行账本天然同源。 |
| D-02 | 是否新增仓库级 `delivery_profile = "light"` 配置档位？ | 不新增，完整保留现有证据收集与质量门禁 | 新增 `delivery_profile` 档位关闭复验、视觉证据与评审 | 证据包与截图是用户快速理解大量 Issue 的核心入口，且新增档位属于不必要的配置加法。 |
| D-03 | 失败放大器诊断入口放在哪里？ | `kc daemon failures`（只读聚合 `console_stats.py`） | 新增 Web Console 页面或新顶层命令 | 紧贴 `kc daemon status` 心智模型，实施与维护成本最低且可直接供 Agent `--json` 消费。 |
| D-04 | 本次是否做模型渠道自动降级切换？ | 不做，先通过诊断命令暴露渠道失败率由人收缩配置 | 实现跨供应商自动熔断与切换状态机 | 渠道额度与计费策略属人工决策边界，自动乱切会放大不可预期成本与排查复杂度。 |

---

### Final Reconciliation

- Interpretation: 同提交阻塞记录写入现有生命周期账本。后台跳过同 HEAD 的发布恢复，新提交、有效解阻信号和显式定向运行可继续。
- Public behavior and contracts: 新增 `kc daemon failures`。账本以 SQLite 只读模式打开，按运行和尝试的开始时间筛选。显式 UTC 日期包含整天，省略的一端不设边界；终端表格错误摘要压缩为单行，JSON 保留完整错误原文。
- Related PRD status: 本 PRD 无前置依赖，直接基于最新 `main` 交付并归档至 `tasks/archive/`。
- Requirements and risks: FR-1 至 FR-4 已全部实现并通过验证：定向高保真测试 16 项（`--no-testmon`）通过，`check_architecture.py` 574 个文件 0 违规，`uv run mkdocs build --strict` 通过，`just lint --full` 与 `just test`（5848 passed, 3 skipped）通过，且已在本机真实 `~/.kedacode/console.db` 实测确认。
- Reconciled differences: 补齐生产 Typer 注册与离线启动路径，独立提取 CLI 诊断渲染模块，压缩终端表格单行错误摘要并补齐 `claude` spend limit / `qoder` stream / `codex` Reconnecting 与 worktree 报错的归因模式。账本启用时扩大自主恢复发现窗口，避免队首熔断挤占后续候选。

## Change Log

### 初始创建 PRD
- Type: scope
- Before: 无对应 PRD；本机运行账本显示近 14 天失败率 43.8%、阻塞率 41.4%，存在 `running_publish_recovery` 同提交反复 `blocked` 空转、业务仓门禁冲突与缺少失败诊断命令三大痛点。
- After: 新建 `tasks/pending/P1-FEAT-20261201-112000-runner-intervention-noise-reduction.md`，定义同提交阻塞熔断、仓库级轻门禁档位与 `kc daemon failures` 方案。
- Reason: 基于本机 `console.db` 实证数据，优先消除高频人工救火放大器。
- Impact: 待人工审阅（First Touch）。
- Review: 待人工审阅

### 收窄范围：移除轻门禁档位，完整保留现有证据与质量门禁
- Type: scope
- Before: PRD 包含仓库级 `delivery_profile = "light"` 配置档位（FR-3/FR-4）及对应 `rv-3`/`rv-4` 验收项。
- After: 删除 `delivery_profile` 相关全部需求、决策与代码改动，明确保留全部现有证据收集、截图、独立复验与 AI 评审门禁；聚焦同提交阻塞熔断（FR-1/FR-2）与 `kc daemon failures` 诊断命令（FR-3）及文档同步（FR-4）。
- Reason: 用户确认证据包与截图是快速理解大量 Issue 的核心价值，且新增档位属于不必要的配置加法，容易稀释质量门禁。
- Impact: 改动面显著缩小，零配置新增、零质量门禁折损，仅保留两项人工决策待确认。
- Review: 用户已在对话中确认该范围收窄方向；待勾选 §1/§2 确认框。

### 补充 `--since` / `--until` 时间窗对照参数
- Type: scope
- Before: `kc daemon failures` 仅支持 `--days 14` 相对窗口。
- After: 增加 `--since YYYY-MM-DD` 与 `--until YYYY-MM-DD` 显式日期窗参数，并更新 `rv-3` 验收判据与负控。
- Reason: 支持对流程/门禁改动前后两个固定时间窗做精确基线对比，验证改动是否带来正向收益。
- Impact: 仅增补 CLI 过滤参数与单测，不改数据库 schema。
- Review: 用户已确认加入。

### 完成全链路验证、人工验收并归档
- Type: evidence
- Before: 处于 `tasks/pending/`，待完成 `just lint --full`、`just test` 与人工验收确认。
- After: 全部执行侧验收（16 项定向 `--no-testmon`、`check_architecture.py`、`mkdocs build --strict`、`just lint --full`、`just test` 5848 passed）与用户人工验收均已完成，状态更新为 `✅ 已验收` 并归档至 `tasks/archive/`。
- Reason: 用户审阅本机真实 `console.db` 实测结果后明确确认验收并指示归档提交。
- Impact: PRD 移入 `tasks/archive/` 随本次提交落地 `main`。
- Review: 用户已明确确认验收（2026-12-01）。
