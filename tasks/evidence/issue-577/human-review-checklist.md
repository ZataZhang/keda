# Human review checklist — Issue #577

**Human decision:** 审阅本轮人工接管的交付：stall-supervision 测试竞态修复 + nightly docs 行为检查（20 提交、16 处文档修复），决定是否合并 PR #583 并关闭本 Issue。

**Issue:** https://github.com/ZataZhang/keda/issues/577

## 本轮背景（人工接管）

- 原 runner 失败原因：base `9d28f572` 上 `workflow_capability_executors.py` 1109 非空行超过 1000 行守卫。该超限已由上游 #585（`6e5dfe9b`）拆分修复（现 823 行）。
- 本会话接管后把分支 rebase 到 `7433fa344ff2fbb970d7c8edcabd35f5d40bc644`（当前 main），守卫失败随之消除。
- Post-PR supervisor 的三项发现全部处置：
  1. （high）base 行数守卫失败 → rebase 拾取上游 #585 修复。
  2. （high）PR 未交付所选 docs scope → 本轮完成 20 个 first-parent 提交的行为级 docs 检查并修复 16 处发现（见下）。
  3. （medium）marker 存在≠内容写完的竞态 → writer 改为原子发布（staging + `os.replace`），存在即完整。

## Changes and evidence

### 测试竞态修复（tests/test_agent_runner_stall_supervision.py）

- 原修复只等 marker 文件存在；writer 先创建文件后写 JSON，注入延迟可让监督在 marker 为空时杀掉启动中的 writer（supervisor 已复现）。
- 本轮改为原子发布：`staging.write_text(...)` → `os.replace(staging, marker)`，所有 `marker.exists()` 门（两处测试 + `_wait_for_marker`）一次性覆盖。
- 探针验证：在 staging 写入与 rename 之间注入 0.3s 延迟的临时副本上，两个目标测试仍通过（探针文件已删除）；原失败模式不再复现。

### Docs 行为检查（nightly docs scope）

- 固定上界 `head_sha=7433fa344ff2fbb970d7c8edcabd35f5d40bc644`。无有效 `checked_through_sha`（#553 记录检查点缺失，历史范围未确认）；本轮不推进检查点。
- 检查范围：最近 20 个 first-parent 提交（`5c56b2fa..7433fa34`，含合并结果 diff），4 组并行只读审查 + 主会话逐项源码核实。
- 修复 16 处发现（全部文档/skill 参考/tasks 链接，无生产代码改动）：
  - `configurable-workflows.md` + skill `workflow.md`：workflow-runs HTTP 路径补 `/api` 前缀（照抄原文会 404）。
  - `agent-runner.md` + skill `daemon.md`：合并队列只处理 `agent/automated-review-passed`；`agent/supervising` 由工作流节点推进。
  - `agent-runner.md` + skill `triage.md`：旧 `agent/review` 无自动迁移（review daemon 已下线），需人工改贴。
  - `agent-runner.md` + skill `create-issue.md`：`dependencies set` 保留已有队列就绪状态；`status_label` 可为 null。
  - `agent-runner.md`：纯 Markdown 改动跳过提交前验证（staging 后验证仍运行）；20 秒活跃任务 ETag 轮询及其配额语义。
  - `evaluation-suite-rationale.md`：eval 样本不再指向已下线的 `review_once`，改述现存 daemon/orchestration finally 路径。
  - `digital-employees.md`：出站 webhook 实际覆盖（里程碑/错误消息不推送、payload `type=message.created`）；投递共 3 次尝试（首次+2 重试）；HTTP 表补 webhook CRUD 与 deliveries；入站 1MB/413 上限。
  - `installation.md`：Windows 支持表补 `kc eval show`。
  - `references.md`：suites 端点字段补 `description` / case 级 `rationale`/`source`。
  - `loop.md`：pre_command 以 `/bin/sh -c`（POSIX sh）执行、手跑复现须用 `sh -c`；巡查计数至多 4 次查询；内置模板已输出 `state_read_error` 的区分。
  - `loop-blocker-monitor.md` + skill `loop.md`：指纹缓存路径与删除文件强制重触发。
  - `configuration.md`：`WORKTREE_SKIP_TESTMON_SEED` 与 `.testmondata` 种子；修正相邻既存漂移（未声明 PostgreSQL/MySQL URL 时跳过建库而非失败）。
  - `tooling.md`：worktree 行补 testmon 种子；`JUST_FULL_TEST_FLAGS` 过滤 `KEY=VALUE` token。
  - `tasks/pending/P2-FEAT-20261209-114100-…group-collaboration.md`：依赖链接改指 `../archive/`（目标已随 7433fa34 归档）。

## Commands run and results

- 两个目标 stall-supervision 测试 — `2 passed`；注入 0.3s 延迟探针副本 — `2 passed`。
- `uv run pytest tests/test_agent_runner_stall_supervision.py -q` — `65 passed, 2 deselected`。
- `just test` — 通过（exit 0，刷新提交标记）。
- `uv run pytest tests/test_kedacode_operator_skill.py -q --no-testmon` — `30 passed`。
- `uv run python hooks/shared/check_guidelines_consistency.py` — 通过。
- `uv run mkdocs build --strict` — 通过（12.93s）。
- `git diff --check` — 通过。
- `just ci-local` — 见 PR 验证评论（本轮接管后重跑）。

## Remaining unverified / 遗留

- 历史 docs 范围仍未确认：`cbcc03b7` 之前的检查点缺失（#478 关闭时无记录）；本轮未推进 `checked_through_sha`。
- 剩余待查：`b86ae014..af0996bb` 共 16 个 first-parent 提交（本轮 20 上限之外）+ #553 样本中仅 diff triage/部分检查的条目。
- `8e5c2675`（workflow standalone runs）为**部分检查**：`workflow_execution.py` 内部状态迁移与 `console_store_workflows.py` 持久化细节未逐行验证（API/CLI 表面已验证）；下轮须先补完该提交再谈推进。
- `configuration.md` 严格模式段落属相邻既存漂移（非本轮受查提交引入），已一并修正并在此披露。

## Next human action

审阅 PR #583 的文档修复与测试竞态修复；合并后本 Issue 可关闭。docs 检查点缺失与剩余范围由下一轮 nightly 继续携带，不因本 PR 合并视为完成全量 docs 同步。
