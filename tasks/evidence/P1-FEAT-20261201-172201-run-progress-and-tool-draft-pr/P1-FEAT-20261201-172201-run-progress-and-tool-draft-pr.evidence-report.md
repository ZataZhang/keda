## 人审导航 / Human Review Navigation

| 要看什么 | 呈递物与打开方式 | 预期值、链接与交叉核对 |
|---|---|---|
| `kc run --progress` 是否实时展示阶段、自愈心跳和发布后的下一步 | 原始 CLI 输出：`tasks/evidence/P1-FEAT-20261201-172201-run-progress-and-tool-draft-pr/rv-1-progress-cli.txt`。从仓库根目录打开：`open "tasks/evidence/P1-FEAT-20261201-172201-run-progress-and-tool-draft-pr/rv-1-progress-cli.txt"`。也可从工作树运行 `just prd review tasks/archive/P1-FEAT-20261201-172201-run-progress-and-tool-draft-pr.md`。 | 预期：`schema_version: 1`；出现 `fix` 阶段；心跳消息带具体阶段与阶段耗时，并说明自动处理中无需人工介入；`run.finished` 标记 `succeeded` 并给出检查 Draft PR/CI 的下一步，生命周期流此前出现 `draft_pr_published`。关联：[GitHub Issue #474](https://github.com/ZataZhang/keda/issues/474)。PR 与 CI 尚由 runner 创建，当前没有可链接的 PR/CI 记录。执行者已把下方摘录与原始输出逐项交叉核对；这不替代独立 verifier。 |

以下事件字段直接摘自真实 `kc run --progress` 捕获结果：

```json
{"event":"run.progress","phase":"fix","phase_elapsed_seconds":26,"detail":"Fix Agent 正在修复检查失败；当前为自动处理中，无需人工介入","needs_human":false,"message":"正在执行 fix（已用时 26s）：Fix Agent 正在修复检查失败；当前为自动处理中，无需人工介入","schema_version":1}
{"event":"run.finished","phase":"complete","detail":"本次 Issue 处理已完成","next_action":"检查当前 Issue 的 Draft PR 与 CI 状态，再按检查结果推进。","status":"succeeded","schema_version":1}
```

## 自动证据摘要

| RV | 负控红灯 | 修复后绿灯 | 原始证据 |
|---|---|---|---|
| rv-1 | 同一真实 CLI 场景移除 Agent 执行延迟后仍完成并发布隔离 Draft PR，但缺少 30 秒 `fix` 心跳，oracle 以退出码 1 报红。 | 正常 CLI 全流程先输出 `implementation` 心跳，再输出 `fix` 心跳（阶段已用时 26 秒、`needs_human=false`、说明无需人工介入），随后运行验证与发布；终态事件包含可执行的 Draft PR/CI 下一步动作，schema 仍为 1。 | `rv-1-progress-cli.txt` |
| rv-2 | 摘要读取被禁用后，内容生成器被调用 1 次且正文走回退内容。 | 从真实临时 Git worktree 读取摘要发布；生成器调用 0 次，PR 正文含摘要与 `Closes #474`，Git 状态干净。 | `rv-2-summary-consume.txt` |
| rv-3 | 注入旧式严格锚点门禁后，source 转为 fallback，AI 正文被丢弃。 | 缺失锚点正文及小写 `fixes #474` 正文都保留原内容并补上规范锚点。 | `rv-3-anchor-relax.txt` |
| rv-4 | 摘要加载异常注入阻断创建。 | 摘要确实不存在、生成配置禁用时，真实 `create_draft_pr` 仍发布确定性正文，补齐锚点并保持 Git 状态干净。 | `rv-4-summary-missing-fallback.txt` |
| rv-5 | 向真实工作流执行边界注入旧生成器透传，调用计数为 1。 | `WorkflowExecutionService`、SQLite、Git 与工具节点真实执行；生成器调用 0 次。未知网络结果后复用已创建 PR，创建尝试为 1；冗余目标已移除。 | `rv-5-publish-pr-tool.txt` |

## 验证限制

- 真实 CLI、RunProgressStream、生命周期流程、临时 Git worktree、create_draft_pr、工作流服务、SQLite 和本地 Git 均经过各自真实入口。
- GitHub API 和编码 Agent 作为隔离边界替身，不证明外部 GitHub 服务或真实模型的响应。rv-3 的生成内容也按 PRD 使用确定性文本替身。
- PRD 没有主演示脚本，且呈递物是命令行文本，因此未制作视频或截图。
- 当前工作树尚未提交；独立 verifier 必须对 runner 最终提交重新验证并绑定证据哈希。Human-Confirmed 项未勾选。

## 门禁结果

- 最新精确 PRD 定向命令：35 passed。最新 `just test`：2,356 passed、1,500 deselected（195.25 秒），并在测试开始前通过完整 lint。
- Recovery 阶段回归修复：在恢复 Agent 调用前发出 `fix` 子阶段，并将恢复 Agent invocation 标记为 `fix`，避免调用启动事件把心跳阶段重置为 `implementation`。RV-1 已在该源码树重新执行，负控按预期报红、真实 CLI 绿测通过。
- Recovery 验证：首次 `just test all` 在未修改的 `tests/guards/shared/test_view_server.py::test_source_is_served_verbatim_with_line_numbers` 间歇性失败（5858 passed、3 skipped）。同一测试单独重跑通过；该守卫模块在当前分支重跑通过。将 `HEAD` 安全导出到临时基线快照后，同一模块也出现 `highlighted=False`（1 failed、49 passed），而 viewer 源码和守卫测试均未被本 Issue 修改。随后原命令 `UV_CACHE_DIR=/private/tmp/keda-uv-cache-issue474 just test all` 完整重跑通过：5859 passed、3 skipped，619 秒。证据指向既存的间歇性基线失败，而非本分支回归。
- `just lint --full`、`just lint --reuse` 与 `just ci-local` 均通过；本地 CI 的 max-file-lines 检查已通过。
- 架构检查扫描 576 个文件并通过；`mkdocs build --strict`、`just lint --reuse` 通过。严格文档构建报告的未纳入导航页面为既有信息提示。
- 最终 `kc evidence check --evidence tasks/evidence/P1-FEAT-20261201-172201-run-progress-and-tool-draft-pr` 重放全部五项并通过（5/5）；RV-1 用时 84.7 秒，其余项目均在 2 秒内，未超过单条 300 秒限制。运行器日志处理器无法写入工作树外的日志文件并输出非阻塞警告。
- 独立 verifier 与 PR/CI 发布是 runner-owned，尚未声称通过。

## Closeout Evidence

本次继续工作重跑了 RV-1 真实 CLI、PRD 精确定向测试、`just test`、复用检查、架构检查与严格文档构建；RV-2 至 RV-5 的生产代码未受本次 recovery-phase 修复影响。报告更新后，最终 `kc evidence check` 已对全部五项重放并通过。

- Architecture Acceptance: verification plan 的 Repository Gates 记录 `check_architecture.py` 通过；本报告记录最终检查通过、扫描 576 个文件。verification plan 记录 574 个文件，两份记录的扫描数不同但均为 PASS；runner verifier 仍需在最终提交树复核。
- Database Acceptance: 只读变更清单检查未发现 `alembic/versions/` 路径；代码差异中未匹配到 `CREATE TABLE`、`create_table(`、`__tablename__`、`op.create_table` 或 Alembic revision 声明。唯一变化的 shared model 文件为 `src/backend/core/shared/models/agent_runner_progress.py`。
- Dependency Acceptance: verification plan 的 Starting HEAD 为 `d94e0fd0171741411bfa9a27467e306e193eb2f8`；closeout Git ref 检查得到当前 `HEAD`、`main` 和跟踪 ref `zata/main` 均为该提交，且 `merge-base HEAD zata/main` 相同。§8 声明依赖为 `none`。
- Behavior Acceptance: 五个原始产物均存在且被直接检查：`rv-1-progress-cli.txt`、`rv-2-summary-consume.txt`、`rv-3-anchor-relax.txt`、`rv-4-summary-missing-fallback.txt`、`rv-5-publish-pr-tool.txt`。它们分别保留真实 CLI 心跳与负控、摘要发布调用计数与干净状态、锚点变体结果、无摘要回退结果、工作流零生成调用和重试复用结果。
- Documentation Acceptance: 当前变更包含 `docs/guides/agent-runner.md` 的进度/摘要/锚点说明、`docs/guides/configurable-workflows.md` 的纯工具发布说明及对应 `mkdocs.yml` 导航更新。随包技能变更包含 `SKILL.md`、`references/run-once.md` 与 `references/workflow.md`。
- Strict documentation build and core regressions: the latest `mkdocs build --strict`, full lint (through `just test`), and `just test` all passed. The exact §9 focused command, including `tests/test_kedacode_operator_skill.py`, passed 35 tests and closes the earlier focused-command gap.
- Final tree binding: RV-1 was recollected after the recovery-phase source change. The runner must bind these outputs and hashes to its repair commit; independent verification remains pending and is not claimed here.

## Pre-PR review 修复复验

- 修复无标记正文首段被误作标题而丢失的问题；保留不确定的首行并补充回归测试（`tests/test_generated_content.py`：63 passed）。
- 修复 recovery 重试时的进度阶段上报（`src/backend/core/use_cases/run_agent_execution_loop.py`），并完成 5 项 RV 复跑与合并后的代码树对齐。
- 以上两项修复已合并到同一分支提交树；独立 verifier 仍由 runner 在最终提交的干净树上执行并记录结论。
