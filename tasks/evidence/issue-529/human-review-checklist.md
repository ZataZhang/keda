# Issue #529 人工审查清单

**人工决策：** 审查 Draft PR 的改动和验证结果，并决定接受或请求修改。

**Issue / 分支 / PR：** [Issue #529](https://github.com/ZataZhang/keda/issues/529) 仍开放，已加 `scope/refactor`。[Draft PR #532](https://github.com/ZataZhang/keda/pull/532) 已创建，远端当前 HEAD 为 `936f63cc15c9d0896fd2f9a076df04a4eb8c177e`。本轮修复在该提交之上的本地工作树，尚待 runner 提交；远端检查尚未覆盖本轮修复。

**变更：** API 路由与 Backlog CLI 共用响应序列化器；注册四个 nightly cleanup scope 标签；修正子进程失败与超时的匹配范围，结构化多行工具事件每行保留标记，避免把命令或工作树路径里的 `429` / `529` 当成 provider 限流，同时保留真实错误；更新 supervisor 假 runner 的 stdin 参数。

**证据：** [共享序列化器](../../../src/backend/api/serialization.py)、[失败分类](../../../src/backend/core/use_cases/agent_runner_failure.py)、[多行工具事件回归测试](../../../tests/test_agent_runner_multiline_tool_failures.py)、[重复代码清理测试](../../../tests/test_api_serialization.py)、[标签指南](../../../docs/guides/loop.md)。此前全量测试中两个 supervisor 崩溃重试用例失败；原始日志仅保存在执行机器本地，执行记录见 Issue 的 Attempt History。

**原实现提交 `998f7bc6` 的验证：** `uv run --no-sync pylint --disable=all --enable=duplicate-code src/backend/` 检出 223 个重复块（exit 8）；`just lint --reuse` 通过；`uv run --no-sync pytest -q tests/test_agent_runner_failure.py::test_provider_capacity_detection_ignores_subprocess_command_path tests/test_pr_supervisor.py::test_run_post_pr_supervisor_cycle_retries_after_agent_crash tests/test_pr_supervisor.py::test_run_post_pr_supervisor_cycle_advances_to_next_candidate_after_crash_budget` 通过（3 passed）；`just test all` 通过（6,007 passed、3 skipped，665.46 秒；full lint 通过）；`git diff --check`、`uv run --no-sync mkdocs build --strict` 通过；`uv run --no-sync kc labels sync` 成功。审查补丁的验证另行记录。

**审查补丁 `936f63cc` 的本地验证：** `just lint --reuse`、`SKIP=check-test-flag just lint --full`、`uv run mkdocs build --strict` 通过；`just test` 通过（411 passed、439 deselected）。以下定向测试关闭 testmon 并实际执行了 323 个用例，覆盖 HTTP、CLI、Codex 协议中继与错误恢复；外部 GitHub 和模型执行器使用受控替身：

```bash
uv run pytest --no-testmon -q tests/test_api_serialization.py tests/test_agent_runner_failure.py tests/test_agent_review.py tests/test_agent_runner_monitor.py tests/test_backlog_ci_delivery.py tests/test_backlog_api.py tests/test_console_evaluation_api.py tests/test_agent_runner_console_api.py tests/test_agent_runner_console_issues_api.py tests/test_idea_inbox.py tests/test_agent_registry_coverage.py tests/test_process_runner.py::test_runner_run_quota_failure_is_classified_as_provider_capacity tests/test_pr_supervisor.py::test_run_post_pr_supervisor_cycle_retries_after_agent_crash tests/test_pr_supervisor.py::test_run_post_pr_supervisor_cycle_advances_to_next_candidate_after_crash_budget
```

**远端检查（`936f63cc`）：** [CI](https://github.com/ZataZhang/keda/actions/runs/47876180250)、[Install smoke](https://github.com/ZataZhang/keda/actions/runs/47876180500) 与 [Validation Gate](https://github.com/ZataZhang/keda/actions/runs/47876180380) 已完成：13 项通过，2 项按条件跳过。CI 的 Validate Template 包含 pre-commit、测试和文档构建。检查对应 PR 当前 HEAD，不覆盖本轮未提交修复。

**本轮修复的本地验证（基于 `936f63cc` 的未提交工作树）：** `just lint --reuse` 通过；对全部已跟踪文件及新测试文件分别运行 pre-commit 检查通过，跳过 `archive-tasks` 和 `check-test-flag`：前者可能暂存文件，后者依赖 `just test` 标记；`uv run --no-sync mkdocs build --strict` 通过（使用工作树内的构建目录）；`git diff --check` 通过。未直接执行 `just lint --full` 或 `just test`，因为其临时索引实现会运行本次任务明确禁止的 `git add` 并写入工作树外的 Git 元数据；runner 提交后仍需执行其常规门禁。

关闭 testmon 的两组定向测试分别实际执行 **367** 和 **297** 个用例，全部通过。第一组通过真实子进程和生产协议路由覆盖 Codex、Claude、mcode、dsh、OpenCode、pi 的工具事件、错误事件和 stderr，以及超时；外部 agent / provider 以受控 JSONL 事件替代，并非 live provider 验证。第二组覆盖本分支原有的序列化、审查、verifier、API、CLI 和 supervisor 恢复；外部 GitHub 和模型执行器使用受控替身。

```bash
uv run --no-sync pytest -q --no-testmon tests/test_agent_runner_multiline_tool_failures.py tests/test_agent_runner_failure.py tests/test_process_runner.py tests/test_dsh_output_protocol.py tests/test_mcode_output_protocol.py tests/test_output_protocol_registry.py tests/test_agent_stream_usage.py
uv run --no-sync pytest -q --no-testmon tests/test_api_serialization.py tests/test_agent_review.py tests/test_run_verifier_agent.py tests/test_agent_runner_monitor.py tests/test_backlog_ci_delivery.py tests/test_backlog_api.py tests/test_console_evaluation_api.py tests/test_agent_runner_console_api.py tests/test_agent_runner_console_issues_api.py tests/test_idea_inbox.py tests/test_agent_registry_coverage.py tests/test_pr_supervisor.py::test_run_post_pr_supervisor_cycle_retries_after_agent_crash tests/test_pr_supervisor.py::test_run_post_pr_supervisor_cycle_advances_to_next_candidate_after_crash_budget
```

验证时已跟踪源码与既有测试的差异可用 `git diff --binary HEAD -- src/ tests/test_agent_runner_failure.py | shasum -a 256` 核对，SHA-256 为 `85ad00078c4bcf6bd19202e08720b89a7e3dbeb05d6f30caaf0843f9f04b9952`；新增回归测试文件的 SHA-256 为 `21a78f2ecf22b1c3fd89b781c0d73977316de97bf9954c6f3e1355bc039d01d6`。

**未验证：** Docs 历史范围审计未执行：更高优先级的 refactor 已命中，且 Issue #478 缺少可用 checkpoint；当前范围仍 unconfirmed，`checked_through_sha` 未推进，见[范围记录评论](https://github.com/ZataZhang/keda/issues/529#issuecomment-7477945488)和 `.agent-runner/issue-529-doc-range-record.md`。未运行浏览器 smoke check（无 UI 改动）。

**下一步：** runner 提交本轮补丁并更新现有 Draft PR 后，审查者核对新的远端检查及本页所列代码树的验证结果，再决定接受或请求修改。Issue 的关闭条件是合并正文含 `Closes #529` 的 PR。
