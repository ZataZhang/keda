## 人审导航 / Human Review Navigation

| 要看什么 | 呈递物与打开方式 | 预期值、链接与交叉核对 |
|---|---|---|
| `kc run --progress` 是否实时展示阶段、自愈心跳和发布后的下一步 | 原始 CLI 输出：`tasks/evidence/P1-FEAT-20261201-172201-run-progress-and-tool-draft-pr/rv-1-progress-cli.txt`。从仓库根目录打开：`open "tasks/evidence/P1-FEAT-20261201-172201-run-progress-and-tool-draft-pr/rv-1-progress-cli.txt"`。也可从工作树运行 `just prd review tasks/archive/P1-FEAT-20261201-172201-run-progress-and-tool-draft-pr.md`。 | 预期：`schema_version: 1`；出现 `fix` 阶段；心跳消息带具体阶段与阶段耗时，并说明自动处理中无需人工介入；`run.finished` 标记 `succeeded` 并给出下一步，生命周期流此前出现 `draft_pr_published`。关联：[GitHub Issue #474](https://github.com/ZataZhang/keda/issues/474)。最终本地提交尚未推送，PR / CI review surface 尚未同步。以下摘录与原始输出逐项交叉核对。 |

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
- 2026-12-02 执行者在相同实现树上重放 `kc evidence check --evidence tasks/evidence/P1-FEAT-20261201-172201-run-progress-and-tool-draft-pr --output json`，5/5 通过且无 manifest 错误或超时；RV-1 为 89.734 秒，RV-2 至 RV-5 分别为 1.350、1.192、1.087、1.782 秒。RV-1 当前原始文件 SHA-256 为 `cc72ff3e1fd022fccd0e857750f0ea33907e83ef4b2b13413413c7e85cf97863`。
- GitHub API 和编码 Agent 作为隔离边界替身，不证明外部 GitHub 服务或真实模型的响应。rv-3 的生成内容也按 PRD 使用确定性文本替身。
- PRD 没有主演示脚本，且呈递物是命令行文本，因此未制作视频或截图。
- Runner 的 issue 状态数据库在当前受限执行环境中无法打开；`kc blocked-continue --issue 474 --repo "$PWD"` 在启动阶段报 `unable to open database file`。本次没有执行远端推送或更新 PR / CI review surface。
- Human-Confirmed 项仍未勾选。

## 门禁结果

- 最终提交 `65e09404b1919de7aa899084d2dbaec50cdc890c` 的六文件定向回归退出码为 0，共 **121 passed**：`uv run pytest tests/backend/test_cli_run_progress.py tests/backend/test_draft_pr_summary_and_anchor.py tests/backend/test_workflow_publish_pr_tool.py tests/test_kedacode_operator_skill.py tests/test_agent_runner_feedback.py tests/test_generated_content.py -q --no-testmon`。
- `CI=1 just test` 强制越过本地快路径并完成 lint，但 pytest-testmon 收集为 `0 items`（`no tests ran`）；此命令未计作测试通过证据。121 项直接定向测试提供了本次变更的非零回归覆盖。
- 全仓 pre-commit（跳过只检查本机 test 标记的 hook）通过；`just lint --reuse` 的重复代码、架构、指南一致性和文件行数检查通过。
- 独立架构复核扫描 576 个文件且无违规；`mkdocs build --strict` 通过。MkDocs 输出的未纳入导航页面为仓库既有信息提示。
- 独立 verifier 在最终提交树上重放 manifest，**5/5 通过**：RV-1 107.3 秒，RV-2 至 RV-5 每项均少于 3 秒；后续执行者复跑也为 **5/5**，RV-1 89.734 秒，全部低于单项 300 秒限制；负控按预期变红，正向 oracle 通过。
- 早期全量 `just test all` 的 5,859 passed、3 skipped（619 秒）发生在本次修复之前，不作为最终提交的测试证据。

## Closeout Evidence

最终验证绑定到 `HEAD 65e09404b1919de7aa899084d2dbaec50cdc890c`（完整 Git tree `15c1a779e887500f0ac56edc0a8b2f12afa2f8cb`）。排除 PRD 与 evidence record paths 后的 `verified_tree_sha` 为 `e8bdfef7bd64070b8947821a958826baa97e9ded`。独立 verifier 给出 `PASS`；由于 `kc blocked-continue` 无法打开 runner 本机数据库，runner 状态交接和远端 PR review surface 尚未完成。

- Architecture Acceptance: final independent architecture check scanned 576 files with no dependency violations.
- Database Acceptance: the prior read-only diff audit found no migration, table-creation, or schema change; the final two repair commits only changed PR prompt selection, markdown parsing, tests, and documentation.
- Dependency Acceptance: Starting HEAD is `d94e0fd0171741411bfa9a27467e306e193eb2f8`; §8 declares no delivery dependencies.
- Behavior Acceptance: final outputs are `rv-1-progress-cli.txt`, `rv-2-summary-consume.txt`, `rv-3-anchor-relax.txt`, `rv-4-summary-missing-fallback.txt`, and `rv-5-publish-pr-tool.txt`. RV-5 records the persisted workflow `outputs.pr_url` matching the existing fake GitHub PR URL after retry.
- Documentation Acceptance: `docs/guides/agent-runner.md` documents the conditional browser smoke prompt and shows `draft_pr_published` as a lifecycle event followed by terminal phase `complete`.
- Evidence identity: `evidence.json` SHA-256 is `bd54bdb00d7c53c23a7ceb6042ceddf2426fb5179b282df1a2db59de303f5b69`.
- Raw artifact SHA-256 at independent verification: rv-1 `ebf6744fe90696db908a956d736dbd31520231fe177b90bbe87237dfa202ca65`; rv-2 `7e2f914659abdf322411ca18c2dda802a0c3b528485027509c146029b8fc5b51`; rv-3 `5e7445ce33f282d12c27d12e27debd2a015d0a896c01648ee1c6c71126e0d1c9`; rv-4 `e9d8f7eefb84c152841ae1fdb69beaf545644d3861e02ff5e6da4ddd221390b0`; rv-5 `3bc13a8c41a65d7f84fe006cae134ee5eb1b8c5c21c2ba039713eb90481a54cc`. Latest executor RV-1 artifact SHA-256: `cc72ff3e1fd022fccd0e857750f0ea33907e83ef4b2b13413413c7e85cf97863`.
- Evidence boundary: GitHub API and model calls are isolated fixtures; RV-5 uses a local SQLite workflow store and does not establish production runner database availability.

## Pre-PR review 修复复验

- 修复无标记正文首段被误作标题而丢失的问题；保留不确定的首行并补充回归测试（`tests/test_generated_content.py`：63 passed）。
- 修复 recovery 重试时的进度阶段上报（`src/backend/core/use_cases/run_agent_execution_loop.py`），并完成 5 项 RV 复跑与合并后的代码树对齐。
- 两项早期修复及后续提示/正文保留修复均已提交；最终提交树的独立验证结论见上方 Closeout Evidence。
