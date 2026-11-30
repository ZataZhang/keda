# Issue #466 人工复核

- **人工决定：** 请在最终 Keda Runner 全浏览器命令通过后复核并决定是否接受；跨仓验收仍需环境支持。
- **Issue / 分支 / PR：** [#466 Support file uploads in kc browser](https://github.com/ZataZhang/keda/issues/466)；分支 `issue-466`；尚无 PR。
- **改动：** 提供 `kc browser upload <path>...`、工作树内普通文件与 symlink 边界校验、无效 chooser 错误处理；同步 CLI help、浏览器指南与 bundled `kedacode-operator` 参考。
- **关键证据：** [结构化 manifest](evidence.json)；[真实 Runner 浏览器输出](rv-1-browser-upload.txt)；[路径拒绝控制](rv-1-upload-path-controls.txt)；[宿主回归测试](rv-1-browser-host-regression-tests.txt)；[attempt 5 标签隔离失败现场](rv-1-browser-upload-tab-state.txt)。完整浏览器输出文件会由最终命令在成功后刷新。
- **已运行命令及结果：** `UV_CACHE_DIR=/private/tmp/keda-issue466-uv-cache just test all` 通过（5787 passed, 3 skipped）；`UV_CACHE_DIR=/private/tmp/keda-issue466-uv-cache uv run pytest --no-testmon -q tests/guards/shared/test_view_server.py` 通过（50 passed）；`uv --cache-dir tasks/evidence/issue-466/scripts/uv-cache run pytest -q tests/test_browser_host.py` 通过（22 passed）；`uv --cache-dir tasks/evidence/issue-466/scripts/uv-cache run python tasks/evidence/issue-466/scripts/rv-1-browser-upload.py --path-controls-only` 通过。完整 Runner 流程前三次失败分别记录于 [页面断言](rv-1-browser-upload-runner-failure.txt)、[模态状态](rv-1-browser-upload-modal-state.txt) 与 [标签页状态](rv-1-browser-upload-tab-state.txt)；每次都据此修正 fixture 或驱动。较早全量运行的间歇高亮守卫失败日志见 [失败日志](../../../logs/test-failures/failures-20261130-221224-74852.log)，之后的完整重跑通过。
- **尚未验证：** 最新真实 Chromium 全流程的单/多文件内容断言、标签隔离与导航 stale chooser；本机 Chromium 因 MachPort `Permission denied (1100)` 无法启动，最终命令需由 Keda Runner 复跑。跨仓 `dewell-ai-assistant-team/ai-assistant#157` 聊天上传、发送与阅读文档回复未执行，当前没有其测试环境。
- **下一步：** 确认最终门禁重跑 `uv --cache-dir tasks/evidence/issue-466/scripts/uv-cache run python tasks/evidence/issue-466/scripts/rv-1-browser-upload.py` 成功并刷新主证据；若跨仓测试环境可用，再完成 Issue #157 场景。
- **Issue 关闭条件：** 本地真实 Runner/Chromium 检查全绿并留证；跨仓场景通过，或按需求披露环境限制并保留复验项；人工复核接受。
