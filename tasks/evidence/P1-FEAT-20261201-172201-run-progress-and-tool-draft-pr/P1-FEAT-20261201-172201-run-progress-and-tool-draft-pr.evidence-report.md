## 人审导航 / Human Review Navigation

| 要看什么 | 呈递物与打开方式 | 预期值、链接与交叉核对 |
|---|---|---|
| `kc run --progress` 是否实时展示阶段、自愈心跳和发布后的下一步 | 原始 CLI 输出：`tasks/evidence/P1-FEAT-20261201-172201-run-progress-and-tool-draft-pr/rv-1-progress-cli.txt`。从仓库根目录打开：`open "tasks/evidence/P1-FEAT-20261201-172201-run-progress-and-tool-draft-pr/rv-1-progress-cli.txt"`。也可从工作树运行 `just prd review tasks/archive/P1-FEAT-20261201-172201-run-progress-and-tool-draft-pr.md`。 | 预期：`schema_version: 1`；出现 `fix` 阶段；心跳消息带具体阶段与阶段耗时，并说明自动处理中无需人工介入；`run.finished` 明确显示 Draft PR 已发布及 `next_action`。关联：[GitHub Issue #474](https://github.com/ZataZhang/keda/issues/474)。PR 与 CI 尚由 runner 创建，当前没有可链接的 PR/CI 记录。执行者已把下方摘录与原始输出逐项交叉核对；这不替代独立 verifier。 |

以下事件字段直接摘自真实 `kc run --progress` 捕获结果：

```json
{"event":"run.progress","phase":"implementation","phase_elapsed_seconds":26,"detail":"实现 Agent 正在修改代码；当前为自动处理中，无需人工介入","needs_human":false,"message":"正在执行 implementation（已用时 26s）：实现 Agent 正在修改代码；当前为自动处理中，无需人工介入","schema_version":1}
{"event":"run.lifecycle","phase":"fix","detail":"上一步失败，runner 正在准备自动修复或重试","schema_version":1}
{"event":"run.finished","phase":"draft_pr_published","detail":"Draft PR 已创建并确认","next_action":"Draft PR 已发布；等待 PR checks 或后台监督推进，如需人工接管可执行 `gh pr view`。","message":"Draft PR 已发布","schema_version":1}
```

## 自动证据摘要

| RV | 负控红灯 | 修复后绿灯 | 原始证据 |
|---|---|---|---|
| rv-1 | 同一个真实 `kc run --progress` 进程注入生命周期事件抑制，oracle 报缺少 `run.lifecycle`。 | CLI 全流程创建隔离 Draft PR，发出 21 个兼容版本 1 的进度事件；动态心跳含 26 秒阶段耗时、自愈说明，终态含下一步动作。 | `rv-1-progress-cli.txt` |
| rv-2 | 摘要读取被禁用后，内容生成器被调用 1 次且正文走回退内容。 | 从真实临时 Git worktree 读取摘要发布；生成器调用 0 次，PR 正文含摘要与 `Closes #474`，Git 状态干净。 | `rv-2-summary-publication.txt` |
| rv-3 | 注入旧式严格锚点门禁后，source 转为 fallback，AI 正文被丢弃。 | 缺失锚点正文及小写 `fixes #474` 正文都保留原内容并补上规范锚点。 | `rv-3-anchor-completion.txt` |
| rv-4 | 摘要加载异常注入阻断创建。 | 摘要确实不存在、生成配置禁用时，真实 `create_draft_pr` 仍发布确定性正文，补齐锚点并保持 Git 状态干净。 | `rv-4-missing-summary-fallback.txt` |
| rv-5 | 向真实工作流执行边界注入旧生成器透传，调用计数为 1。 | `WorkflowExecutionService`、SQLite、Git 与工具节点真实执行；生成器调用 0 次。未知网络结果后复用已创建 PR，创建尝试为 1；冗余目标已移除。 | `rv-5-workflow-publish.txt` |

## 验证限制

- 真实 CLI、RunProgressStream、生命周期流程、临时 Git worktree、create_draft_pr、工作流服务、SQLite 和本地 Git 均经过各自真实入口。
- GitHub API 和编码 Agent 作为隔离边界替身，不证明外部 GitHub 服务或真实模型的响应。rv-3 的生成内容也按 PRD 使用确定性文本替身。
- PRD 没有主演示脚本，且呈递物是命令行文本，因此未制作视频或截图。
- 当前工作树尚未提交；独立 verifier 必须对 runner 最终提交重新验证并绑定证据哈希。Human-Confirmed 项未勾选。

## 门禁结果

- 最终定向回归（进度、摘要、工作流与提示词）：112 passed。完整 `just test`：708 passed、1213 deselected；行数修复后 testmon 增量复跑：85 passed、305 deselected。
- Recovery 验证：首次 `just test all` 在未修改的 `tests/guards/shared/test_view_server.py::test_source_is_served_verbatim_with_line_numbers` 间歇性失败（5858 passed、3 skipped）。同一测试单独重跑通过；该守卫模块在当前分支重跑通过。将 `HEAD` 安全导出到临时基线快照后，同一模块也出现 `highlighted=False`（1 failed、49 passed），而 viewer 源码和守卫测试均未被本 Issue 修改。随后原命令 `UV_CACHE_DIR=/private/tmp/keda-uv-cache-issue474 just test all` 完整重跑通过：5859 passed、3 skipped，619 秒。证据指向既存的间歇性基线失败，而非本分支回归。
- `just lint --full`、`just lint --reuse` 与 `just ci-local` 均通过；本地 CI 的 max-file-lines 检查已通过。
- 架构检查扫描 576 个文件并通过；`mkdocs build --strict` 与 `git diff --check` 通过。
- `kc evidence check --evidence tasks/evidence/P1-FEAT-20261201-172201-run-progress-and-tool-draft-pr` 对最终源码树重新执行全部 5 条命令并通过，单条命令均在 300 秒门禁内。运行器日志处理器因日志目录位于工作树外打印了非阻塞警告；证据复验结果仍为 5/5。
- 独立 verifier 与 PR/CI 发布是 runner-owned，尚未声称通过。

## Closeout Evidence

本次 closeout 只核对现有执行记录与工作树内容，没有重跑测试或验证命令。

- Architecture Acceptance: verification plan 的 Repository Gates 记录 `check_architecture.py` 通过；本报告记录最终检查通过、扫描 576 个文件。verification plan 记录 574 个文件，两份记录的扫描数不同但均为 PASS；runner verifier 仍需在最终提交树复核。
- Database Acceptance: 只读变更清单检查未发现 `alembic/versions/` 路径；代码差异中未匹配到 `CREATE TABLE`、`create_table(`、`__tablename__`、`op.create_table` 或 Alembic revision 声明。唯一变化的 shared model 文件为 `src/backend/core/shared/models/agent_runner_progress.py`。
- Dependency Acceptance: verification plan 的 Starting HEAD 为 `d94e0fd0171741411bfa9a27467e306e193eb2f8`；closeout Git ref 检查得到当前 `HEAD`、`main` 和跟踪 ref `zata/main` 均为该提交，且 `merge-base HEAD zata/main` 相同。§8 声明依赖为 `none`。
- Behavior Acceptance: 五个原始产物均存在且被直接检查：`rv-1-progress-cli.txt`、`rv-2-summary-publication.txt`、`rv-3-anchor-completion.txt`、`rv-4-missing-summary-fallback.txt`、`rv-5-workflow-publish.txt`。它们分别保留真实 CLI 事件、摘要发布调用计数与干净状态、锚点变体结果、无摘要回退结果、工作流零生成调用和重试复用结果。
- Documentation Acceptance: 当前变更包含 `docs/guides/agent-runner.md` 的进度/摘要/锚点说明、`docs/guides/configurable-workflows.md` 的纯工具发布说明及对应 `mkdocs.yml` 导航更新。随包技能变更包含 `SKILL.md`、`references/run-once.md` 与 `references/workflow.md`。
- Strict documentation build and core regressions: verification plan 的 Repository Gates 与本报告的门禁结果记录 `mkdocs build --strict`、`just lint --full` 和 `just test` 通过；核心测试记录 708 passed、1213 deselected，最终 testmon 增量复跑 85 passed。
- Focused test Acceptance remains open: recorded 112-pass command differs from the exact §9 command; it includes `test_agent_runner_feedback.py`, `test_agent_runner_prompt.py`, and `test_generated_content.py`, while the required `tests/test_kedacode_operator_skill.py` invocation has no recorded output. Leave this item unchecked pending the runner's exact-command rerun.

## Pre-PR review 修复复验

- 修复无标记正文首段被误作标题而丢失的问题；保留不确定的首行并补充回归测试。
- PRD §9 精确定向命令 `UV_CACHE_DIR=/private/tmp/keda-uv-cache-issue474 uv run pytest tests/backend/test_cli_run_progress.py tests/backend/test_draft_pr_summary_and_anchor.py tests/backend/test_workflow_publish_pr_tool.py tests/test_kedacode_operator_skill.py -q --no-testmon`：35 passed。
- `UV_CACHE_DIR=/private/tmp/keda-uv-cache-issue474 uv run pytest tests/test_generated_content.py -q --no-testmon`：63 passed；`just test`：63 passed；`uv run mkdocs build --strict` 和 `git diff --check`：通过。
- `kc evidence check --evidence tasks/evidence/P1-FEAT-20261201-172201-run-progress-and-tool-draft-pr`：五项全部通过；日志文件处理器因工作树外目录权限受限发出非阻塞警告。
- 以上针对未提交的修复树。runner 仍须在最终提交的干净树上重新采集证据并取得独立 verifier 结论；不沿用本次复跑代替独立验证。
