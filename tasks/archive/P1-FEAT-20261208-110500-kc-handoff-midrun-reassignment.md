# `kc handoff`：结构化中途补充要求与改派原语

> ✅ **交付门禁**：无交付依赖。
> ✅ **验收状态**：已验收（实现已通过 PR `#535`、`#537`、`#539`、`#541` 合入 `main`，2026-12-08 经人工确认归档）。

## Feature Overview (功能一览)

为主 Agent 与操作员提供统一 CLI 命令 `kc handoff`，在不打断运行中子进程的前提下，向 GitHub Issue 写入结构化的中途补充要求或改派指令（可选 `--agent` / `--preset`），返回明确的生效时机回执（`effective_at`），并由下一次实现/返工交接自动读取与回写消费记录。

---

# Part A · Review Layer

## 1. Introduction & Goals

在 [ROADMAP.md](../../ROADMAP.md) 的「GitHub 交付链中途改派」演练（Issue `#520` / `#530`）中暴露出一个核心缺口：当任务处于执行中或 PR 审查期间，主 Agent 若需要追加需求或更换执行器/预设，当前只能裸发 GitHub 评论并自行猜测运行状态，既没有确定的生效时机回执，也没有结构化契约保证下一轮交接优先读取并核对落实。

本 PRD 为 `kc` 补充一个薄而确定的控制原语 `kc handoff`，让主 Agent 负责路由判断、改派决策与对人汇报，`kc` 负责把交接指令可靠地落到 GitHub 总线与下一次执行/返工中。

### Interpretation (解读回显)

> 以下行为示例会原样转入 Section 7.6 验收条件；直接修改其中任意一格即等于修改验收标准。

| 验证 | 场景 | 预期 |
|---|---|---|
| 🤖 自动验证 | 对空闲或已开 PR 的 Issue 执行 `kc handoff --issue N --message "..." --json` | 写入带结构化标记的 GitHub 评论，返回 `effective_at: "next_handoff"`、唯一 `handoff_id` 与当前 Issue 状态 |
| 🤖 自动验证 | 对正在运行（`agent/running` 且存在活跃 claim）的 Issue 执行 `kc handoff --issue N --message "..." --preset P --json` | 不中断当前子进程，写入交接评论，回执明确返回 `effective_at: "next_handoff"` 及当前活跃 holder 信息；当前阶段结束后在同轮下一个阶段交接点（开 PR 前 / 审查后）自动读取并局部返工 |
| 🤖 自动验证 | 对已开 PR 且有 `kc daemon` 在跑、或随后手动触发下一轮 `kc run --issue N` 的 Issue | Daemon PR supervisor 巡检或下一轮 `kc run` 自动读取所有未消费的 `kc:handoff-instruction` 并拼入本轮提示词；若指定了 `--agent` / `--preset`，按该覆盖路由本轮执行 |
| 🤖 自动验证 | 本轮提交并更新 PR 后 | 在 Issue/PR 上写入带消费标记的回执，标明已消费的 `handoff_id` 与对应提交 SHA，后续轮次不再重复注入已消费指令 |
| 🤖 自动验证 | 目标 Issue 不存在、已关闭，或 `--message` 为空 | 拒绝写入 GitHub，按 `kc` 退出码规范返回 `3 not_found` 或 `2 usage_error`（JSON 模式下 stderr 输出标准错误信封） |

**我默默定了这些（Decisions taken silently）**
- **不做运行中子进程热注入**：`codex exec` / `claude` 等均为非交互单次执行，强行热注入成本高且脆弱；所有交接指令统一在**下一次交接/返工**生效，并在回执中明确声明。
- **不新增独立数据库表**：沿用 GitHub Issue 评论 + `<!-- kc:... -->` HTML marker 作为唯一事实源，天然支持跨机器、跨进程恢复。
- **单命令合并补充要求与改派**：用同一个 `kc handoff` 命令同时承载 `--message` 与可选 `--agent` / `--preset`，不拆分 `kc feedback` 和 `kc reassign` 两个平行命令。
- **无前端改动（No frontend impact）**：本次为面向主 Agent 与操作员的 CLI 原语，不新增或修改 `frontend-public/` 页面。

**明确不在本次范围（Read as out of scope）**
- 向正在运行的非交互批处理子进程（`codex exec` / `claude -p`）内部实时插话或热中断（需改造为持久交互协议，暂不纳入；若必须立刻中断仍由操作员显式中止）。
- Console 独立任务对话框 UI 或阶段性图文播报流（已在 `tasks/inbox/ideas.md` 另行跟踪）。

- [ ] 确认以上解读与行为示例。

## 2. Human Review Map (介入与风险地图)

以下两项决定会影响 CLI 表面与路由语义，请在开工前确认（其余实现与测试由执行侧 + 自动化门禁负责）：

### 决策 1：命令命名
- [ ] **（推荐）顶层命令 `kc handoff --issue <N> --message "<要求>" [--agent ...] [--preset ...] [--json]`** — 与 `kc run`、`kc blocked-continue` 平级，主 Agent 调用最短、语义最直白。
- [ ] 挂在 `kc issue` 子命令组下：`kc issue handoff --issue <N> ...`。

### 决策 2：多条未消费交接指令同时指定 `--agent` / `--preset` 时的覆盖规则
- [ ] **（推荐）按时间顺序拼接全部未消费 `--message`，`--agent` / `--preset` 取最新一条非空值** — 符合“后面追加的改派覆盖前面”的直觉，同时不丢失任何补充要求。
- [ ] 仅消费最新一条交接指令，忽略更早未消费的 `--message`。

## 3. Usage And Impact After Implementation

- **主 Agent**：在任何时候需要追加需求或改派执行器，调用 `kc handoff --issue <N> --message "..." [--agent/--preset] --json`，立即拿到 `effective_at` 与当前 holder 的确定回执，不再裸发评论或猜状态。
- **操作员**：在 GitHub Issue/PR 评论区可以直接看到人可读的交接说明、以及落实后回写的消费记录和对应 commit SHA，方便核对「新增要求 → 修复提交 → 最终审查结论」。

## 4. Requirement Shape

- **调用方**：主 Agent（`--json` 机器模式）或操作员（人类可读表格/摘要模式）。
- **输入**：目标仓库（默认当前仓，支持 `--repo` / `--repo-id`）、`--issue <N>`、`--message <text>`、可选 `--agent <name>`、`--preset <name>`、`--dry-run`、`--json`。
- **输出**：写入结果、生成的 `handoff_id`、`effective_at`（`next_handoff`）、当前 Issue 状态与活跃 claim 摘要（若有）。

---

# Part B · Build Layer

## 5. Repository Context And Architecture Fit

- **Existing Path & Reuse Candidates**：
  - Marker 编解码复用 `src/backend/core/use_cases/agent_runner_events.py` 与 `agent_runner_claim_arbitration.py` 的 HTML 注释 marker 约定。
  - 活跃 claim 检测复用 `agent_runner_claim_arbitration.py` / `agent_runner_workflow.py` 现有读路径。
  - Prompt 拼装复用 `src/backend/core/use_cases/agent_runner_feedback.py`（参考 `truncate_failure_context_for_prompt` 的限量内联模式）。
  - CLI 接入复用 `src/backend/api/cli_typer_app.py`、`src/backend/api/cli_parsed_commands/` 与 `kc schema --json` 自省机制。
- **Architecture Constraints**：严格遵守 `api -> core -> engines -> infrastructure` 四层依赖方向；`api` 层只做参数校验、调用 `core` 用例并格式化输出，不直接拼装 GitHub 评论文本或解析 marker。
- **Frontend Impact**：`No frontend impact` — 纯 CLI + Runner 后端能力，不修改 `frontend-public/`。
- **Existing PRD Relationship**：`none`（当前 `tasks/pending/` 无其它进行中的相关 PRD）。

## 6. Recommendation

采用最小改动路径：新增 `core` 用例模块处理交接指令的写入、解析、未消费筛选与消费标记，并在 `kc run` / PR 返工入口消费该列表。

```mermaid
flowchart LR
    Main[主 Agent / 操作员] -->|kc handoff --json| CLI[CLI api 层]
    CLI --> Core[core: handoff use case]
    Core -->|查 Issue 与活跃 claim| GH[(GitHub Issue 评论)]
    Core -->|写 kc:handoff-instruction| GH
    Core -->|返回 effective_at=next_handoff| Main
    Runner[下一轮 kc run / 返工] -->|读未消费指令| GH
    Runner -->|拼入 prompt + 覆盖 agent/preset| Exec[实现/返工 Agent]
    Exec -->|新提交后写 kc:handoff-consumed| GH
```

## 7. Implementation Guide

### 7.1 Core Logic

1. **定义交接指令与消费 marker（`src/backend/core/use_cases/agent_runner_handoff.py`）**：
   - 定义 `<!-- kc:handoff-instruction id="<id>" agent="<opt>" preset="<opt>" -->` 与 `<!-- kc:handoff-consumed id="<id>" commit="<sha>" -->` 的渲染与解析函数。
   - 提供 `create_handoff_instruction(...)`（校验 Issue 存在且未关闭、检查活跃 claim、`--dry-run` 预览不写入、正常写入并返回结构化结果）与 `collect_pending_handoffs(comments)`（按时间顺序返回未消费指令列表与最新非空 `--agent`/`--preset` 覆盖）。
2. **接入 3 个确定交接消费点**：
   - **同轮阶段交接点**：在 `run_agent_once.py` / `agent_runner_orchestration_runtime.py` 的阶段边界（实现完成后开 PR 前、`pre_pr_review` 结束后）检查 `collect_pending_handoffs()`，若存在未消费指令则在同轮内自动进入一次局部返工。
   - **PR supervisor 自动巡检**：在 `review_once.py` / `agent_review_repair.py` 巡检已开 PR 时识别未消费的 `kc:handoff-instruction`，自动触发返工并应用 `--agent` / `--preset` 覆盖。
   - **下一轮 `kc run`**：在 `agent_runner_feedback.py` 构建执行 prompt 时，将未消费指令按时间顺序内联，并在本轮产生新提交后写入 `kc:handoff-consumed` 标记记录 `handoff_id` 与 head SHA。
3. **注册 CLI 命令与同步文档/Skill**：
   - 在 `cli_typer_app.py` 与 `cli_parsed_commands/` 注册 `kc handoff`（支持 `--issue`、`--message`、`--agent`、`--preset`、`--dry-run`、`--json`、`--repo`、`--repo-id`）。
   - 同步更新 `kedacode-operator` skill 与 `docs/guides/agent-runner.md`。

### 7.2 Change Impact Tree

```text
src/backend/
├── api/
│   ├── cli_typer_app.py                                    # [MODIFY] 注册 kc handoff 子命令与参数定义
│   ├── cli_parsed_commands/
│   │   └── handoff.py                                      # [ADD] 解析参数、调用 core 用例、输出表格或纯净 JSON
│   └── cli_schema.py                                       # [VERIFY] 确认 kc schema --json 自动导出新命令
├── core/use_cases/
│   ├── agent_runner_handoff.py                             # [ADD] marker 编解码、create_handoff_instruction、collect_pending_handoffs、消费标记写入
│   ├── agent_runner_feedback.py                            # [MODIFY] 构建执行/返工 prompt 时限量内联未消费交接指令
│   ├── run_agent_once.py                                   # [MODIFY] 同轮阶段交接点（开 PR 前 / pre_pr_review 后）检查未消费交接指令并触发局部返工
│   ├── agent_runner_orchestration_runtime.py               # [MODIFY] 新提交发布/更新后写入 kc:handoff-consumed 标记
│   └── agent_review_repair.py / review_once.py             # [MODIFY] PR supervisor 巡检识别未消费交接指令并自动触发返工
└── engines/agent_runner/templates/skills/kedacode-operator/
    └── SKILL.md                                            # [MODIFY] 同步 kc handoff CLI 表面与退出码说明

docs/
└── guides/agent-runner.md                                  # [MODIFY] 补充 kc handoff 用法、生效时机与交接标记说明

tests/
└── test_agent_runner_handoff.py                            # [ADD] 覆盖 CLI 退出码/JSON、活跃 claim 非中断回执、同轮阶段交接点/PR 返工消费与幂等
```

> **Frontend Impact**：`No frontend impact` — `frontend-public/` 无改动。

### 7.3 Executor Drift Guard

- **不要**新增数据库表或本地 SQLite 状态来存交接队列；GitHub Issue 评论 marker 是唯一事实源。
- **不要**在 `api/` 层直接拼装 marker 字符串或直接解析 GitHub 评论列表；所有业务规则必须留在 `core/use_cases/agent_runner_handoff.py`。
- **不要**尝试向运行中的 `codex exec` / `claude -p` 子进程 stdin 写入或发送信号中断。
- **不要**改动既有 `kc run`、`kc blocked-continue`、`kc issue` 的默认行为与退出码。

### 7.4 Flow Or Architecture Diagram

见 Section 6 流程图。

### 7.5 Risk Classification Register

| 改动 | 等级 | 理由 | 验证 |
|---|---|---|---|
| `kc handoff` 写入、参数校验与 `--json` 回执 | R1 | 新增 CLI 入口与 marker 写入，不改既有命令行为 | rv-1 |
| 活跃 claim 状态下非中断回执 | R1 | 只读检查 claim 状态，不触碰运行中子进程 | rv-2 |
| 同轮阶段交接点 / PR supervisor / 下轮 `kc run` 消费与幂等 | R2 | 涉及跨轮与同轮状态衔接、路由覆盖与防重复注入 | rv-3 |

### 7.6 Realistic Validation Plan

- **rv-1（CLI 入口与错误边界）**：通过真实 `kc handoff` CLI 入口（含 `--dry-run`、`--json`、空 `--message`、不存在/已关闭 Issue）验证退出码（`0`/`10`/`2`/`3`）、stdout 纯净 JSON 与 stderr 错误信封。
- **rv-2（运行中非中断回执）**：构造带活跃 `kc:claim` 评论的 Issue，运行 `kc handoff --json`，断言不修改 claim/标签、写入 `kc:handoff-instruction` 评论，且返回 `effective_at == "next_handoff"` 与活跃 holder 信息。
- **rv-3（交接消费与幂等）**：使用本地夹具/单测走通「写入 2 条交接指令（含 `--preset` 覆盖）→ 同轮阶段交接点 / PR supervisor / 下一轮 prompt 构建包含两条指令且采用最新覆盖 → 提交后写入 `kc:handoff-consumed` → 再次读取未消费列表为空」。
- **仓库核心回归**：运行 `just test` 与 `just lint` 全绿，验证 `kc schema --json` 包含新命令定义。

## 8. Delivery Dependencies

- `none`

## 9. Acceptance Checklist

### 9.1 人读呈递区（Human Review Surface）
- 待实现完成后，在关联 PR 中附上 `kc handoff --json` 实跑输出样例、GitHub Issue/PR 评论区渲染原文，以及 `just test` / `just lint` 验证摘要。

### 9.2 Acceptance Evidence Package
- [ ] `rv-1`：`kc handoff` CLI 正常写入、`--dry-run` 与错误退出码验证通过（verifier）
- [ ] `rv-2`：活跃 claim 状态下非中断写入与 `effective_at: "next_handoff"` 回执验证通过（verifier）
- [ ] `rv-3`：同轮阶段交接点、PR supervisor 与跨轮 prompt 注入、覆盖规则及消费幂等验证通过（verifier）

### Human-Confirmed (来自 Part A 风险地图)
- [ ] 确认 `kc handoff` 命令体验、生效回执与 PR 评论呈现符合预期（human）

### Architecture Acceptance
- [ ] 严格遵守 `api -> core -> engines -> infrastructure` 依赖方向，无新增持久化表

### Behavior Acceptance
- [ ] Section 1 行为示例全部通过对应自动化测试

### Documentation Acceptance
- [ ] `kc schema --json`、`kedacode-operator` skill 与 `docs/guides/agent-runner.md` 同步完成

### Validation Acceptance
- [ ] `just test` 与 `just lint` 全部通过

### Delivery Readiness
- [ ] PR 包含完整验收证据包与明确合并即验收声明

## 10. Functional Requirements

- **FR-1**：提供 `kc handoff` 命令，支持 `--issue`、`--message`、`--agent`、`--preset`、`--dry-run`、`--json`、`--repo`、`--repo-id`。
- **FR-2**：写入带唯一 `handoff_id` 的 `kc:handoff-instruction` 评论，并在 JSON/人类输出中返回 `effective_at: "next_handoff"` 与当前活跃 claim 信息。
- **FR-3**：在同轮阶段交接点、daemon PR supervisor 巡检及下一轮 `kc run` 中自动读取未消费指令，按时间顺序拼接 `--message` 并应用最新非空 `--agent`/`--preset` 覆盖。
- **FR-4**：落实提交后写入 `kc:handoff-consumed` 标记（含 `handoff_id` 与 commit SHA），保证幂等不重复注入。

## 11. Non-Goals

- 不改造非交互子进程为持久交互会话或热中断。
- 不新增 Console 对话框 UI 或阶段性图文播报流。

## 12. Risks And Follow-Ups

- **风险**：若同一轮在阶段交接点连续收到多次追加，需限制单轮自动返工次数（复用现有返工预算上限），避免无限循环。
- **后续**：验证本原语在真实 GitHub 中途改派场景跑通后，再按 [evaluation-ablation.md](../../docs/dev/evaluation-ablation.md) 做配对评测，并视需要推进 `task-milestone-feedback-thread`。

## 13. Decision Log

- 2026-12-08：确立分工——主 Agent 负责路由决策、改派判断与人机接口，`kc` 提供薄而确定的交接原语；采用 GitHub marker + 3 个确定交接点（同轮阶段交接点、PR supervisor、下轮 `kc run`），不做运行中子进程热注入。
