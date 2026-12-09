# PRD: `kc events` 开放只读事实流协议（NDJSON + Cursor）

- GitHub Issue: https://github.com/ZataZhang/keda/issues/567

> 🚦 **交付前置**：无前置阻塞（`Delivery Dependencies: none`），独立可交付；与 `#561`（数字员工 ADE MVP）互补，可作为其底层事件信封参考。
> 🧍 **验收状态**：待人工验收 — 执行侧已完成，仅剩 2 项 Human-Confirmed 未确认，证据包见 §9。
> 本行是 §9 Acceptance Checklist 的投影，**那里是唯一事实源**。

Part A 供需求方审阅行为与选择。Part B 供执行器实施。§1 与 §2 的确认框属于用户，确认后即可进入实施。

## Feature Overview (功能一览)

本节投影自 §10 Functional Requirements。行为验收以 §1 样例和 §7.6 为准。

- **统一只读事实流信封**（FR-1）将 `kc` 本地已落盘的执行事实（Agent 调用事件、PRD 生命周期事件、审计日志）统一投影为标准 JSON 事件信封（含 `schema_version`、`cursor`、`event_id`、`event_type`、`occurred_at`、`repo_id`、`issue_number`、`run_id`、`payload`），所有时间字段保持 UTC 带偏移。
- **增量拉取与过滤（`kc events`）**（FR-2）提供 `kc events` CLI 子命令，默认输出 NDJSON（每行一条事件），支持 `--cursor` 断点续读、`--repo-id`、`--issue`、`--run-id`、`--type`、`--since`、`--limit` 过滤，以及人类可读摘要格式（`--format text`）。
- **有界实时跟踪（`--follow`）**（FR-3）支持 `--follow` 增量监听新事件，并提供 `--interval`、`--max-events`、`--timeout` 有界退出选项，方便主 Agent、外部脚本或数字员工产品以子进程方式安全消费，避免阻塞或卡死。
- **确定性游标与故障语义**（FR-4）游标（`cursor`）为不透明 Base64URL 令牌，保证同源事件严格单调不重不漏；数据库为空时正常退出（退出码 0、零行输出），传入非法游标或参数时返回明确非零退出码与错误说明。

---

# Part A · 人审层 (Review Layer)

## 1. Introduction & Goals

### Problem Statement

当前 `kc` 已经把关键执行事实落盘到 `console_store`（如 `agent_invocation_events`、`prd_lifecycle_events`、`audit_logs`），但外部调用方（主 Agent、自动化脚本、FreshAI、或第三方数字员工产品）缺少一个**无需启动 Console HTTP 服务、开箱即用、支持断点续读的只读事实流出口**：

1. **只能翻散落日志或查私有 SQLite 表**：外部工具想实时感知「某个 Issue 进入了哪个阶段、调用了哪个 Agent、是否失败或等待人工」，必须耦合内部表结构或轮询多个命令。
2. **缺少增量游标（Cursor）**：每次全量拉取历史记录既浪费 Token，又容易在多 Agent 并发场景下出现重复消费或漏事件。

### Interpretation (解读回显)

#### 行为样例（验收标准直接转录自下表；改错任何一格即同步改验收口径）

| 场景 | 输入 / 操作 | 预期可观察结果 |
|---|---|---|
| 默认全量/最近拉取 | 执行 `kc events --limit 5` | stdout 输出最多 5 行合法 JSON（NDJSON），按时间与内部序号升序排列；每行包含 `schema_version`、`cursor`、`event_id`、`event_type`、`occurred_at`（UTC 带偏移）、`payload`；退出码 0 |
| 游标断点续读 | 取上一条输出的 `cursor`，执行 `kc events --cursor <token>` | 仅返回严格晚于该游标的新事件，不重复返回旧事件；无新事件时输出 0 行，退出码 0 |
| 维度过滤 | 执行 `kc events --repo-id <repo> --issue 42 --type invocation_started` | 仅返回同时满足仓库、Issue 号与事件类型的记录 |
| 有界实时监听 | 执行 `kc events --follow --max-events 1 --timeout 5` 并在另一进程写入一条新事件 | 新事件落盘后在 1~2 秒内输出到 stdout 并立即以退出码 0 结束；若 5 秒内无新事件则干净超时退出（退出码 0） |
| 人类可读模式 | 执行 `kc events --limit 5 --format text` | 以单行紧凑文本输出，时间戳按本机本地时区展示（机器 NDJSON 模式保持 UTC） |
| 空库边界 | 在尚无任何运行记录的新数据库上执行 `kc events` | 输出 0 行，不报错、不崩溃，退出码 0 |
| 负向边界 | 执行 `kc events --cursor invalid_token` 或 `--limit 0` | stderr 输出明确错误提示，stdout 不输出半截 JSON，返回非零退出码 |

#### 我默默定了这些

- **严格只读、零副作用**：`kc events` 只查询本地持久化存储，不修改任何任务状态、不写库、不自动启动 daemon 或 Console 服务。
- **默认输出面向机器（NDJSON）**：`kc events` 默认输出 NDJSON（一行一个 JSON 对象），方便 `jq`、Python 或 Agent 流式解析；人工查看使用 `--format text`。
- **不绑定数字员工表**：首期只投影当前仓库已存在的 `agent_invocation_events`、`prd_lifecycle_events`、`audit_logs` 三类事实；待 `#561` 落地后，数字员工事件可按同一信封规范无缝接入。
- **时间显示遵循仓库规范**：NDJSON 中 `occurred_at` 保持 UTC 带偏移；`--format text` 按执行机器本地时区展示（见 `docs/ai-standards/time-display.md`）。

#### 读作范围之外

- 主动推送（Webhook / SSE / WebSocket）与入站触发（已由 `#561` 数字员工 ADE MVP 负责）。
- 跨机器网络事件同步或远程订阅（首期仅面向本机 `console_store`）。
- 修改 `frontend-public/`（Console 前端）界面（本次为纯 Backend / CLI 能力）。

> 请确认以上解读与行为样例是否符合预期（可直接修改文字后勾选）：
> - [x] 我已确认 §1 解读、行为样例与范围边界

---

## 2. Human Decisions

### 决策 1：事件存储方式——复用现有表只读投影 vs 新建统一事件表

为了用最小成本交付且避免引入双写一致性风险，建议直接复用 `console_store` 中已有的三张事实表（`agent_invocation_events`、`prd_lifecycle_events`、`audit_logs`）做只读联合查询与游标分页，而不是新建一张 `fact_events` 表并在所有业务写入点补双写逻辑。这样零迁移风险、零写入开销，且立即可回溯既有历史数据；缺点是跨三张表合并排序时游标需编码三路高水位（对调用方仍是不透明的单一 `cursor` 字符串）。如果未来事件源显著增多或需要独立保留策略，再演进为独立账本表。

- [x] **（推荐）直接复用现有 3 张事实表做只读投影 + 不透明复合 `cursor`**（零双写、零表结构迁移、立即可查历史）
- [ ] 新增统一 `fact_events` 表并在各业务链路增加双写（架构更统一，但改动面大、需处理历史回填与双写失败）

*请确认*：是否采用推荐的「复用现有表只读投影」方案？
*验收*：不新增 SQLite 表、不改动现有写入链路的前提下，`kc events` 可稳定输出三类历史与新增事件，且 `--cursor` 连续拉取无重复、无遗漏。

### 决策 2：`--follow` 实时监听的实现方式

`--follow` 需要让外部 Agent 或脚本能低延迟感知新事件，同时不引入额外的常驻守护进程或平台相关的 IPC 套接字（需同时兼容 macOS 与 Windows）。建议采用基于 `cursor` 的轻量本地轮询（默认 1 秒，支持 `--interval` 调整），并强制支持 `--max-events` 与 `--timeout` 有界退出。

- [x] **（推荐）基于 `cursor` 的轻量本地轮询 + `--max-events` / `--timeout` 有界退出**（跨平台零额外进程，天然适配 SQLite WAL）
- [ ] 引入本地 Unix Domain Socket / Named Pipe 推送总线（延迟更低，但跨平台复杂度与运维成本高）

*请确认*：是否采用推荐的「轻量轮询 + 有界退出」方案？
*验收*：`kc events --follow --max-events 1 --timeout 5` 在另一进程写入事件后 2 秒内输出并干净退出，无新事件时按 `--timeout` 正常退出。

---

## 3. Executor + Automated Gates

以下事项由执行器按仓库规范自动完成并通过自动化验证，无需人工逐项确认：

- 遵守后端四层依赖方向（`api/ -> core/ -> engines/ -> infrastructure/`），只读查询封装在 `infrastructure/persistence/`，事件信封投影与游标编解码在 `core/`，CLI 参数解析与输出在 `api/`。
- 同步更新随包 `kedacode-operator` skill（`src/backend/engines/agent_runner/templates/skills/kedacode-operator/SKILL.md`）以及 `docs/` 与 `mkdocs.yml`。
- 公共 Python API 补齐中文 Google Style Docstrings，文件 I/O 显式指定 `encoding="utf-8"`，单文件非空行不超过 1000 行。
- 运行 `just test` 与 `just lint` 通过。

---

# Part B · 构建层 (Build Layer)

## 7. Technical Plan & Validation

### 7.1 Repository Context & Frontend Impact

- **Existing Path**：
  - CLI 入口与子命令注册：`src/backend/api/cli_typer_app.py`、`src/backend/api/cli_typer.py`、`src/backend/api/cli_parser.py`、`src/backend/api/cli.py`
  - 既有事实表：`src/backend/infrastructure/persistence/console_store.py`（`audit_logs`、`prd_lifecycle_events`）与 `src/backend/infrastructure/persistence/console_store_invocations.py`（`agent_invocation_events`）
  - 现有 `kc` 机器输出工具：`src/backend/api/cli_output.py`、`src/backend/api/cli_exit_codes.py`
- **Reuse Candidates**：
  - 直接复用 `ConsoleStore` 连接管理与三张既有表的索引，新增只读查询方法。
  - 直接复用 `cli_typer` 命令注册模式与 `cli_output` 的 JSON/UTC 序列化工具。
- **Architecture Constraints**：
  - 严格遵守 `api/ -> core/ -> engines/ -> infrastructure/`；`api/` 不得直接访问 SQLite，必须经 `core/` 用例调用持久化接口。
  - 机器输出（NDJSON）时间戳保持 UTC 带偏移；`--format text` 按执行机器本地时区展示。
- **Frontend Impact**：**Backend-only** — `No frontend impact`：本次仅新增只读 CLI 事实流原语，不改动 `frontend-public/`（Console）或任何 Web UI。
- **Existing PRD Relationship**：独立于 `tasks/pending/P1-FEAT-20261209-101200-standalone-workflows-and-command-nodes.md`（`#555`）与 `tasks/pending/P1-FEAT-20261209-114000-digital-employee-ade-actor-mvp.md`（`#561`），无阻塞依赖（`Delivery Dependencies: none`）。
- **Potential Redundancy Risks**：不得新建平行数据库连接池或第二套事件写入表；不得在 `cli_typer_events.py` 中直接拼接 SQL。

### 7.2 Change Impact Tree

- `src/backend/core/shared/models/fact_events.py`（新增）
  - 定义 `FactEvent`、`FactEventQuery`、`FactEventCursor`（Base64URL 编解码三路高水位 `{inv, prd, audit}`，校验版本与类型）。
- `src/backend/infrastructure/persistence/console_store_events.py`（新增）
  - 实现只读联合查询：按三路高水位 `id > last_id` 与过滤条件（`repo_id`、`issue_number`、`run_id`、`event_type`、`since`）增量读取并按 `(occurred_at, source_rank, source_id)` 确定性归并排序。
- `src/backend/infrastructure/persistence/console_store.py`
  - 暴露 `list_fact_events(...)` 只读方法委托给 `console_store_events.py`。
- `src/backend/core/use_cases/fact_events.py`（新增）
  - 实现单次增量查询与 `--follow` 有界轮询迭代器（支持 `interval`、`max_events`、`timeout`、优雅响应 `KeyboardInterrupt`）。
- `src/backend/api/cli_typer_events.py`（新增）& `src/backend/api/cli_typer_app.py` / `src/backend/api/cli_parser.py` / `src/backend/api/cli.py`
  - 注册 `kc events` 命令及选项（`--cursor`、`--repo-id`、`--issue`、`--run-id`、`--type`、`--since`、`--limit`、`--format ndjson|text`、`--follow`、`--interval`、`--max-events`、`--timeout`）。
- `src/backend/engines/agent_runner/templates/skills/kedacode-operator/SKILL.md` & `docs/` & `mkdocs.yml`
  - 同步补充 `kc events` 用法与事件信封说明。
- `tests/unit/test_fact_events.py` & `tests/integration/test_cli_events.py`（新增）
  - 覆盖游标编解码、三表归并排序、断点续读不重不漏、过滤、`--follow` 有界退出、空库与非法参数负向边界。

### 7.3 Risk Classification Register (Internal)

| Change Point | Tier | Decisive Dimension / Override | Intervention | Oracle / Gate |
|---|---|---|---|---|
| 事件信封格式与游标契约（`FactEvent` / `FactEventCursor`） | `R2 · Material` | External CLI contract + ordering correctness | Human confirmation (Decision 1) + contract tests | `rv-events-contract` |
| `--follow` 有界轮询与并发读行为 | `R1 · Contained` | Contained CLI loop, clean rollback | Human confirmation (Decision 2) + CLI integration test | `rv-events-follow` |
| 只读 SQL 查询与参数过滤 | `R1 · Contained` | Read-only query, no schema/data mutation | Executor + unit/integration tests | `rv-events-filter-and-edge` |
| CLI 文档与 `kedacode-operator` skill 同步 | `R0 · Trivial` | Documentation only | Executor + `just lint` | `rv-lint-and-core-tests` |

### 7.6 Realistic Validation Plan

| ID | Tier | Reviewer | Entry Point | Oracle / Expected Result | Mock Boundary | Negative Control |
|---|---|---|---|---|---|---|
| `rv-events-contract` | `R2` | `human` | Real CLI: `uv run kc events --limit 5` & `--cursor <token>` against real SQLite `console_store` | Outputs valid NDJSON with `schema_version`, `cursor`, `event_id`, `event_type`, UTC `occurred_at`, `payload`; follow-up with `--cursor` returns strictly newer events with zero duplicates or gaps. Presentation: sample NDJSON transcript in PR/review bundle. | None (real SQLite file + real `kc` CLI process) | Run before implementation (`kc events` unknown command -> non-zero exit) |
| `rv-events-follow` | `R1` | `verifier` | Real CLI: `uv run kc events --follow --max-events 1 --timeout 5` with concurrent writer process | Captures newly written event within 2s and exits 0; exits 0 cleanly on timeout when idle. | None (real SQLite WAL + real subprocess) | Not needed — entry point does not exist before implementation |
| `rv-events-filter-and-edge` | `R1` | `verifier` | Real CLI: `--repo-id`/`--issue`/`--type`/`--format text`, empty DB, invalid `--cursor`, `--limit 0` | Filters match accurately; `--format text` renders local time; empty DB exits 0 with 0 lines; invalid cursor/limit exits non-zero with clean stderr. | None | Not needed — covered by discriminating negative assertions |
| `rv-lint-and-core-tests` | `R0` | `verifier` | `just test` & `just lint` | All unit/integration/guard tests and lint checks pass. | Standard test suite | Standard CI/local gate |

---

## 8. Delivery Dependencies

- `none`（独立可交付；与 `#555`、`#561` 无硬依赖）

---

## 9. Acceptance Checklist

### 9.1 Human Review Surface

### Human-Confirmed
- [ ] 确认 `kc events` 默认 NDJSON 输出字段与 `--cursor` 断点续读行为符合预期（对应决策 1，`rv-events-contract`）。
- [ ] 确认 `--follow` 有界轮询退出行为符合预期（对应决策 2，`rv-events-follow`）。

### 9.2 Automated & Verifier Gates
- [x] `rv-events-contract` 通过且证据完整 — `tasks/evidence/P1-FEAT-20261209-140500-kc-events-open-fact-stream/rv-events-contract.txt`
- [x] `rv-events-follow` 通过 — `tests/integration/test_cli_events.py::test_follow_cli_observes_event_written_by_separate_connection`（真实 `kc` 进程 + 并发 SQLite 写入）
- [x] `rv-events-filter-and-edge` 通过 — `tasks/evidence/P1-FEAT-20261209-140500-kc-events-open-fact-stream/rv-events-filter-and-edge.txt`
- [x] `rv-lint-and-core-tests`（`just test`、`just lint --full`）通过 — `tasks/evidence/P1-FEAT-20261209-140500-kc-events-open-fact-stream/P1-FEAT-20261209-140500-kc-events-open-fact-stream.evidence-report.md`
- [x] `kedacode-operator` skill 与 `docs/` 已同步
- [~] Independent verifier PASS — runner-owned gate: runner 独立验证

---

## 10. Functional Requirements

- **FR-1（统一事件信封）**：每条事件必须包含 `schema_version`（`"1"`）、`cursor`、`event_id`、`event_type`、`source`（`invocation` | `prd_lifecycle` | `audit`）、`occurred_at`（UTC ISO-8601 带偏移）、`repo_id`、`issue_number`（可空）、`run_id`（可空）、`payload`（JSON 对象）。
- **FR-2（增量拉取与过滤）**：`kc events` 支持 `--cursor`、`--repo-id`、`--issue`、`--run-id`、`--type`、`--since`、`--limit`（默认 50，必须 ≥ 1）、`--format`（`ndjson` 默认 | `text`）。
- **FR-3（有界实时跟踪）**：`--follow` 支持 `--interval`（默认 `1.0` 秒，必须 > 0）、`--max-events`（可选，达到条数后退出码 0 结束）、`--timeout`（可选秒数，超时后退出码 0 结束）。
- **FR-4（确定性与错误处理）**：空库返回 0 行且退出码 0；非法 `--cursor` 或非法参数返回非零退出码并在 stderr 输出清晰错误信息，不向 stdout 写入畸形 JSON。

---

## 11. Risks & Mitigations

- **三表合并排序的边界时钟偏移**：不同表记录的 `occurred_at` 可能存在毫秒级相近值。缓解：以 `(occurred_at, source_rank, source_id)` 确定性排序，游标记录三张表各自已消费的最大整数 `id`（单调自增），确保即使时钟微抖也绝不重复或漏读。
- **长 JSON 行在 Agent 上下文中过大**：缓解：默认 `--limit 50`，且 `payload` 直接透出精简结构化字段，不嵌入大段原始日志正文。

---

## 12. Decision Log

- 2026-12-09：起草轻量 PRD，推荐复用 `console_store` 现有三张事实表做只读投影 + 基于 `cursor` 的有界轮询 `--follow`，零表迁移成本独立交付。

---

## 13. Final Reconciliation

- Status: Awaiting human acceptance after executor validation
- Validation blocker: N/A — all executor-owned checklist items are complete. The independent verifier verdict remains INCONCLUSIVE until the runner performs its independent verification gate.
- Validation follow-up: Runner performs independent verification against the final tree; human reviews and answers both §9.1 Human-Confirmed items.

## Change Log

### Implement read-only fact stream and record validation blocker
- Type: implementation / evidence / status
- Before: No `kc events` implementation; executor gates unchecked; banner said Part A confirmed and awaiting implementation.
- After: Added a read-only CLI projection across the three existing SQLite fact tables, resumable Base64URL cursors, filters, local-time text output, and bounded polling. Initial repository validation was blocked by a missing shared `view` recipe.
- Reason: Complete the approved Issue #567 behavior and record the actual validation outcome.
- Impact: No schema or fact-write-path changes. Human confirmation stays unchecked.
- Review: Implementation and evidence recorded; independent verifier and human review pending.

### Restore shared viewer recipes and complete executor validation
- Type: configuration / evidence / status
- Before: `tests/guards/shared/test_view_launch_entry.py` could not find the `view` recipe in `justfile.shared`, causing `just test` to fail.
- After: Restored the `view` and `diff` recipes; the focused guard, `just test`, `just lint --full`, all-file pre-commit, and the focused events/output/skill suite pass.
- Reason: Repair the source configuration identified by the failing guard and complete the required executor validation.
- Impact: Restores the repository's local viewer command contract. No guard tests were modified.
- Review: Executor checks passed; independent verifier and human review pending.

### Correct human-owned checklist grouping and hand off runner verification
- Type: checklist / status
- Before: Human-owned items were under `9.1 Human Review Surface` without a `Human-Confirmed` group, so the delivery checker treated them as executor-owned. The independent verifier was also described as pending but absent from the checklist.
- After: Added the required `Human-Confirmed` group, kept both decisions unchecked, recorded the independent verifier as a runner-owned `[~]` gate, and aligned the banner with the two remaining human decisions.
- Reason: Make checklist ownership machine-readable without claiming human acceptance or verifier success.
- Impact: No behavior or validation requirements were weakened; the runner still owns independent verification.
- Review: Checklist structure follows the PRD Machine Contract; human acceptance remains pending.

### Correct follow latency evidence and pass the full suite
- Type: test / evidence / validation
- Before: The follow test measured elapsed time from CLI launch and included a join timeout, so it could fail before the follower had completed cold startup; the previous full suite also observed the subprocess emit an event but not exit within its timeout under load.
- After: The test starts the follower before writing, waits for cold startup, records a monotonic timestamp immediately after the independent writer persists the row, and measures event-to-output latency. Real CLI evidence records 0.616 seconds from persistence to output and a clean idle timeout. `just test all` passes with 6198 passed and 3 skipped.
- Reason: Measure the PRD's specified event-to-output latency at the correct interval and keep the real subprocess exit assertion.
- Impact: Test validation is more faithful to the 1–2 second behavior requirement; no product behavior or acceptance threshold changed.
- Review: Focused integration and full test suite pass; human confirmation remains open and the independent verifier gate remains runner-owned.
