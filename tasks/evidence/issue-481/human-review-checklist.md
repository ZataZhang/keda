# Issue #481 人工复核清单

**需要的决定：** 请审阅这项测试修复是否保留了依赖解析覆盖；若认可，待 runner 发布 Draft PR 后按 PR 检查结果处理。若有问题，请指出需要调整的测试场景。

- Issue：[#481 — Main CI nightly check](https://github.com/ZataZhang/keda/issues/481)，当前为 open。
- 分支：`kc/zatazhang/keda/issue-481`。PR：尚未创建；本轮先请求 runner 提交。
- 改动：`tests/test_agent_runner_dependencies.py` 不再读取已删除的 M13 pending PRD；双层标题、PRD 路径依赖、hard gate、`via-main` 顺序和 notes 改用内联测试样例。

## 证据与验证

- [失败的 main CI run #46666213849 / Validate Template job](https://github.com/ZataZhang/keda/actions/runs/46666213849/job/142708970200)：2 个依赖解析用例因读取已删除文件而失败；同一作业有 5,851 项通过、2 项失败、3 项跳过。
- [伴随的 Install smoke run #46666213652](https://github.com/ZataZhang/keda/actions/runs/46666213652)：整体结论为 failure；`install.sh plan + editable install on macos-latest` job 被取消且没有记录步骤，其余所列安装检查通过。
- 修复文件：`tests/test_agent_runner_dependencies.py`。

实际运行的命令与结果：

- 修复前：`UV_CACHE_DIR=/tmp/keda-uv-cache uv run pytest tests/test_agent_runner_dependencies.py::TestParseDeliveryDependencies::test_parses_real_m13_two_level_delivery_dependencies tests/test_agent_runner_dependencies.py::TestParseDeliveryDependencies::test_matches_upstream_shared_delivery_dependency_samples_or_issue_fallback -q`：2 failed，均为 `FileNotFoundError`，复现了 CI 根因。
- `UV_CACHE_DIR=/tmp/keda-uv-cache uv run pytest tests/test_agent_runner_dependencies.py::TestParseDeliveryDependencies::test_parses_two_level_hard_via_main_delivery_dependencies tests/test_agent_runner_dependencies.py::TestParseDeliveryDependencies::test_matches_upstream_shared_delivery_dependency_samples_or_issue_fallback -q`：2 passed。
- `UV_CACHE_DIR=/tmp/keda-uv-cache PRE_COMMIT_HOME=/tmp/keda-pre-commit just test`：5,851 passed，3 skipped，2 deselected。
- `SKIP=check-test-flag UV_CACHE_DIR=/tmp/keda-uv-cache PRE_COMMIT_HOME=/tmp/keda-pre-commit just lint --full`：passed。
- `UV_CACHE_DIR=/tmp/keda-uv-cache PRE_COMMIT_HOME=/tmp/keda-pre-commit just lint --reuse`：未通过；pre-commit 在安装 `jscpd` 环境时尝试 Node `27.0.0-alpha`，旧版 `nodeenv` 解析失败。其余 reuse 检查通过。`UV_CACHE_DIR=/tmp/keda-uv-cache uv run python hooks/shared/run_jscpd_duplication_check.py tests/test_agent_runner_dependencies.py` 返回“无候选文件”；该扫描器不覆盖 `tests/`。
- `git diff --check`：passed。

## 尚未验证与下一步

最新 `main` 仍指向导致失败的 `529d7338`；修复尚未推送，因此新分支 CI、Install smoke 取消 job 是否能完成都未验证。目前没有 PR。待 runner 处理提交请求并发布 Draft PR 后，请审阅改动并检查 PR 的 CI；若 Install smoke 再次取消或失败，应先重跑或查明原因。

Issue 的关闭条件：Draft PR 引用 #481 和失败 run，正文包含 `Closes #481`，修复及所需 CI 检查通过并合并后关闭 Issue。本清单用于交接，不增加验收门槛。
