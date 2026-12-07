# Issue #529 人工审查清单

**人工决策：** 审查 Draft PR 的改动和验证结果，并决定接受或请求修改。

**Issue / 分支 / PR：** [Issue #529](https://github.com/ZataZhang/keda/issues/529) 仍开放，已加 `scope/refactor`。分支 `kc/zatazhang/keda/issue-529` 相对 `zata/main` 落后 1 个提交；尚无 PR，runner 负责提交和发布。

**变更：** API 路由与 Backlog CLI 共用响应序列化器；注册四个 nightly cleanup scope 标签；修正子进程失败与超时的匹配范围，避免把命令或工作树路径里的 `429` / `529` 当成 provider 限流，并更新 supervisor 假 runner 的 stdin 参数。

**证据：** [共享序列化器](../../../src/backend/api/serialization.py)、[失败分类](../../../src/backend/core/use_cases/agent_runner_failure.py)、[回归测试](../../../tests/test_agent_runner_failure.py)、[重复代码清理测试](../../../tests/test_api_serialization.py)、[标签指南](../../../docs/guides/loop.md)。此前全量测试中两个 supervisor 崩溃重试用例失败；原始日志仅保存在执行机器本地，执行记录见 Issue 的 Attempt History。

**原实现提交 `998f7bc6` 的验证：** `uv run --no-sync pylint --disable=all --enable=duplicate-code src/backend/` 检出 223 个重复块（exit 8）；`just lint --reuse` 通过；`uv run --no-sync pytest -q tests/test_agent_runner_failure.py::test_provider_capacity_detection_ignores_subprocess_command_path tests/test_pr_supervisor.py::test_run_post_pr_supervisor_cycle_retries_after_agent_crash tests/test_pr_supervisor.py::test_run_post_pr_supervisor_cycle_advances_to_next_candidate_after_crash_budget` 通过（3 passed）；`just test all` 通过（6,007 passed、3 skipped，665.46 秒；full lint 通过）；`git diff --check`、`uv run --no-sync mkdocs build --strict` 通过；`uv run --no-sync kc labels sync` 成功。审查补丁的验证另行记录。

**审查补丁验证：** `just lint --reuse`、`SKIP=check-test-flag just lint --full`、`uv run mkdocs build --strict` 通过；`just test` 通过（411 passed、439 deselected）。以下定向测试关闭 testmon 并实际执行了 323 个用例，覆盖 HTTP、CLI、Codex 协议中继与错误恢复；外部 GitHub 和模型执行器使用受控替身：

```bash
uv run pytest --no-testmon -q tests/test_api_serialization.py tests/test_agent_runner_failure.py tests/test_agent_review.py tests/test_agent_runner_monitor.py tests/test_backlog_ci_delivery.py tests/test_backlog_api.py tests/test_console_evaluation_api.py tests/test_agent_runner_console_api.py tests/test_agent_runner_console_issues_api.py tests/test_idea_inbox.py tests/test_agent_registry_coverage.py tests/test_process_runner.py::test_runner_run_quota_failure_is_classified_as_provider_capacity tests/test_pr_supervisor.py::test_run_post_pr_supervisor_cycle_retries_after_agent_crash tests/test_pr_supervisor.py::test_run_post_pr_supervisor_cycle_advances_to_next_candidate_after_crash_budget
```

**未验证：** 尚无 Draft PR，因此远端 CI 未运行。Docs 历史范围审计未执行：更高优先级的 refactor 已命中，且 Issue #478 缺少可用 checkpoint；当前范围仍 unconfirmed，`checked_through_sha` 未推进，见[范围记录评论](https://github.com/ZataZhang/keda/issues/529#issuecomment-7477945488)和 `.agent-runner/issue-529-doc-range-record.md`。未运行浏览器 smoke check（无 UI 改动）。

**下一步：** 等待 runner 提交并创建 Draft PR，再按 PR 证据进行人工审查。Issue 的关闭条件是合并正文含 `Closes #529` 的 PR。
