# Issue #529 人工审查清单

**人工决策：** 审查 Draft PR 的改动和验证结果，并决定接受或请求修改。

**Issue / 分支 / PR：** [Issue #529](https://github.com/ZataZhang/keda/issues/529) 仍开放，已加 `scope/refactor`。分支 `kc/zatazhang/keda/issue-529` 相对 `zata/main` 落后 1 个提交；尚无 PR，runner 负责提交和发布。

**变更：** 五个 API 路由改用共享响应序列化器；注册四个 nightly cleanup scope 标签；修正 `CalledProcessError` 匹配范围，避免把命令或工作树路径里的 `529` 当成 provider 限流，并更新 supervisor 假 runner 的 stdin 参数。

**证据：** [共享序列化器](../../../src/backend/api/serialization.py)、[失败分类](../../../src/backend/core/use_cases/agent_runner_failure.py)、[回归测试](../../../tests/test_agent_runner_failure.py)、[重复代码清理测试](../../../tests/test_api_serialization.py)、[标签指南](../../../docs/guides/loop.md)。此前失败日志：[failures-20261207-175507-90247.log](../../../logs/test-failures/failures-20261207-175507-90247.log)。

**验证：** `uv run --no-sync pylint --disable=all --enable=duplicate-code src/backend/` 检出 223 个重复块（exit 8）；`just lint --reuse` 通过；`uv run --no-sync pytest -q tests/test_agent_runner_failure.py::test_provider_capacity_detection_ignores_subprocess_command_path tests/test_pr_supervisor.py::test_run_post_pr_supervisor_cycle_retries_after_agent_crash tests/test_pr_supervisor.py::test_run_post_pr_supervisor_cycle_advances_to_next_candidate_after_crash_budget` 通过（3 passed）；`just test all` 通过（6,007 passed、3 skipped，665.46 秒；full lint 通过）；`git diff --check`、`uv run --no-sync mkdocs build --strict` 通过；`uv run --no-sync kc labels sync` 成功。

**未验证：** 尚无 Draft PR，因此远端 CI 未运行。Docs 历史范围审计未执行：更高优先级的 refactor 已命中，且 Issue #478 缺少可用 checkpoint；当前范围仍 unconfirmed，`checked_through_sha` 未推进，见[范围记录评论](https://github.com/ZataZhang/keda/issues/529#issuecomment-7477945488)和 `.agent-runner/issue-529-doc-range-record.md`。未运行浏览器 smoke check（无 UI 改动）。

**下一步：** 等待 runner 提交并创建 Draft PR，再按 PR 证据进行人工审查。Issue 的关闭条件是合并正文含 `Closes #529` 的 PR。
