# Issue #529 人工审查清单

**人工决策：** 审查 Draft PR 的改动和验证结果，并决定接受或请求修改。

**Issue / PR：** [Issue #529](https://github.com/ZataZhang/keda/issues/529) 已选择 `scope/refactor`。[Draft PR #532](https://github.com/ZataZhang/keda/pull/532) 包含多行工具事件修复提交 [`fba960c9`](https://github.com/ZataZhang/keda/commit/fba960c9d1432a56df907ed00b8dd0aadbcee9d5)。最新 HEAD 和检查状态以 [PR 页面](https://github.com/ZataZhang/keda/pull/532)及其[检查列表](https://github.com/ZataZhang/keda/pull/532/checks)为准；每次新提交的检查须单独核对。

**变更：** API 路由与 Backlog CLI 共用响应序列化器；注册四个 nightly cleanup scope 标签；修正子进程失败与超时的匹配范围，结构化多行工具事件每行保留标记，避免把命令或工作树路径里的 `429` / `529` 当成 provider 限流，同时保留真实错误；更新 supervisor 假 runner 的 stdin 参数。

**证据：** [共享序列化器](../../../src/backend/api/serialization.py)、[失败分类](../../../src/backend/core/use_cases/agent_runner_failure.py)、[多行工具事件回归测试](../../../tests/test_agent_runner_multiline_tool_failures.py)、[重复代码清理测试](../../../tests/test_api_serialization.py)、[标签指南](../../../docs/guides/loop.md)。此前全量测试中两个 supervisor 崩溃重试用例失败；原始日志仅保存在执行机器本地，执行记录见 Issue 的 Attempt History。

**原实现提交 `998f7bc6` 的验证：** `uv run --no-sync pylint --disable=all --enable=duplicate-code src/backend/` 检出 223 个重复块（exit 8）；`just lint --reuse` 通过；`uv run --no-sync pytest -q tests/test_agent_runner_failure.py::test_provider_capacity_detection_ignores_subprocess_command_path tests/test_pr_supervisor.py::test_run_post_pr_supervisor_cycle_retries_after_agent_crash tests/test_pr_supervisor.py::test_run_post_pr_supervisor_cycle_advances_to_next_candidate_after_crash_budget` 通过（3 passed）；`just test all` 通过（6,007 passed、3 skipped，665.46 秒；full lint 通过）；`git diff --check`、`uv run --no-sync mkdocs build --strict` 通过；`uv run --no-sync kc labels sync` 成功。审查补丁的验证另行记录。

**审查补丁 `936f63cc` 的本地验证：** `just lint --reuse`、`SKIP=check-test-flag just lint --full`、`uv run mkdocs build --strict` 通过；`just test` 通过（411 passed、439 deselected）。以下定向测试关闭 testmon 并实际执行了 323 个用例，覆盖 HTTP、CLI、Codex 协议中继与错误恢复；外部 GitHub 和模型执行器使用受控替身：

```bash
uv run pytest --no-testmon -q tests/test_api_serialization.py tests/test_agent_runner_failure.py tests/test_agent_review.py tests/test_agent_runner_monitor.py tests/test_backlog_ci_delivery.py tests/test_backlog_api.py tests/test_console_evaluation_api.py tests/test_agent_runner_console_api.py tests/test_agent_runner_console_issues_api.py tests/test_idea_inbox.py tests/test_agent_registry_coverage.py tests/test_process_runner.py::test_runner_run_quota_failure_is_classified_as_provider_capacity tests/test_pr_supervisor.py::test_run_post_pr_supervisor_cycle_retries_after_agent_crash tests/test_pr_supervisor.py::test_run_post_pr_supervisor_cycle_advances_to_next_candidate_after_crash_budget
```

**历史远端检查：** `936f63cc` 的 [CI](https://github.com/ZataZhang/keda/actions/runs/47876180250)、[Install smoke](https://github.com/ZataZhang/keda/actions/runs/47876180500) 与 [Validation Gate](https://github.com/ZataZhang/keda/actions/runs/47876180380) 已完成：13 项通过，2 项按条件跳过。`fba960c9` 的 [CI](https://github.com/ZataZhang/keda/actions/runs/47884499036)、[Install smoke](https://github.com/ZataZhang/keda/actions/runs/47884499049) 与 [Validation Gate](https://github.com/ZataZhang/keda/actions/runs/47884499296) 均成功。上述结果只对应各自提交，不代表之后提交的检查状态。

**提交 `fba960c9` 的本地验证（提交前基于 `936f63cc` 的工作树）：** `just lint --reuse` 通过；对全部已跟踪文件及新测试文件分别运行 pre-commit 检查通过，跳过 `archive-tasks` 和 `check-test-flag`：前者可能暂存文件，后者依赖 `just test` 标记；`uv run --no-sync mkdocs build --strict` 通过（使用工作树内的构建目录）；`git diff --check` 通过。该次未直接执行 `just lint --full` 或 `just test`，因为其临时索引实现会运行当时任务明确禁止的 `git add` 并写入工作树外的 Git 元数据。

关闭 testmon 的两组定向测试分别实际执行 **367** 和 **297** 个用例，全部通过。第一组通过真实子进程和生产协议路由覆盖 Codex、Claude、mcode、dsh、OpenCode、pi 的工具事件、错误事件和 stderr，以及超时；外部 agent / provider 以受控 JSONL 事件替代，并非 live provider 验证。第二组覆盖本分支原有的序列化、审查、verifier、API、CLI 和 supervisor 恢复；外部 GitHub 和模型执行器使用受控替身。

```bash
uv run --no-sync pytest -q --no-testmon tests/test_agent_runner_multiline_tool_failures.py tests/test_agent_runner_failure.py tests/test_process_runner.py tests/test_dsh_output_protocol.py tests/test_mcode_output_protocol.py tests/test_output_protocol_registry.py tests/test_agent_stream_usage.py
uv run --no-sync pytest -q --no-testmon tests/test_api_serialization.py tests/test_agent_review.py tests/test_run_verifier_agent.py tests/test_agent_runner_monitor.py tests/test_backlog_ci_delivery.py tests/test_backlog_api.py tests/test_console_evaluation_api.py tests/test_agent_runner_console_api.py tests/test_agent_runner_console_issues_api.py tests/test_idea_inbox.py tests/test_agent_registry_coverage.py tests/test_pr_supervisor.py::test_run_post_pr_supervisor_cycle_retries_after_agent_crash tests/test_pr_supervisor.py::test_run_post_pr_supervisor_cycle_advances_to_next_candidate_after_crash_budget
```

验证时已跟踪源码与既有测试的差异，可用固定提交复核；下列指纹只覆盖所列路径，并非整个代码树：

```bash
git diff --binary 936f63cc fba960c9 -- src/ tests/test_agent_runner_failure.py | shasum -a 256
# 85ad00078c4bcf6bd19202e08720b89a7e3dbeb05d6f30caaf0843f9f04b9952
git show fba960c9:tests/test_agent_runner_multiline_tool_failures.py | shasum -a 256
# 21a78f2ecf22b1c3fd89b781c0d73977316de97bf9954c6f3e1355bc039d01d6
```

**本次交接修订的本地验证：** 代码仍为 `fba960c9`，重新执行上方第一组关闭 testmon 的协议与失败分类测试，367 passed；`just lint --reuse`、`uv run --no-sync mkdocs build --strict` 和 `git diff --check` 通过。`SKIP=archive-tasks,check-test-flag uv run --no-sync pre-commit run --all-files --show-diff-on-failure` 通过其余适用检查；由于本次同样禁止 `git add` 和写入工作树外的 Git 元数据，未运行内部执行这些操作的 `just lint --full` 和 `just test`。测试使用工作树内临时目录与受控外部事件，未调用 live provider。

**未验证：** Docs 历史范围审计未执行：更高优先级的 refactor 已命中，且 Issue #478 缺少可用 checkpoint；当前范围仍 unconfirmed，`checked_through_sha` 未推进，见[范围记录评论](https://github.com/ZataZhang/keda/issues/529#issuecomment-7477945488)和 `.agent-runner/issue-529-doc-range-record.md`。未运行浏览器 smoke check（无 UI 改动）。

**下一步：人工审查。** 审查者在 [Draft PR #532](https://github.com/ZataZhang/keda/pull/532) 核对实际 HEAD、[对应检查](https://github.com/ZataZhang/keda/pull/532/checks)及本页所列验证结果，重点检查序列化、多行工具事件与真实 429/529 错误分类、四个 scope 标签，再决定接受或请求修改。Issue 的关闭条件是合并正文含 `Closes #529` 的 PR。
