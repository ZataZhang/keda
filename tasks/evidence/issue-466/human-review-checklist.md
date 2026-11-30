# Issue #466 人工复核

- **人工决定：** 本地真实 Runner/Chromium 全流程已通过，请复核并决定是否接受；跨仓验收仍需环境支持。
- **Issue / 分支 / PR：** [#466 Support file uploads in kc browser](https://github.com/ZataZhang/keda/issues/466)；分支 `issue-466`；尚无 PR。
- **改动：** 提供 `kc browser upload <path>...`、工作树内普通文件与 symlink 边界校验、无效 chooser 错误处理（含导航后上下文销毁）；同步 CLI help、浏览器指南与 bundled `kedacode-operator` 参考。
- **关键证据：** [结构化 manifest](evidence.json)；[门禁 oracle 输出（seatbelt 内可复现）](rv-1-verify.txt)；[真实 Runner 浏览器输出（exit 0）](rv-1-browser-upload.txt)；[transcript 负向控制](rv-1-negative-control.txt)；[路径拒绝控制](rv-1-upload-path-controls.txt)；[宿主回归测试](rv-1-browser-host-regression-tests.txt)。历史失败现场保留于 [页面断言](rv-1-browser-upload-runner-failure.txt)、[模态状态](rv-1-browser-upload-modal-state.txt)、[标签页状态](rv-1-browser-upload-tab-state.txt)。
- **已运行命令及结果：** 门禁命令 `uv --cache-dir tasks/evidence/issue-466/scripts/uv-cache run python tasks/evidence/issue-466/scripts/rv-1-verify.py` 通过（exit 0：23 项 BrowserHost 上传回归 + 真实浏览器 transcript 文件级断言）；负向控制 `... rv-1-verify.py --negative-control` 观察到 `EXPECTED_FAIL` 红灯；`KC_RV_BROWSER=1 ... rv-1-browser-upload.py` 在非沙箱环境通过（exit 0，真实 Runner/Chromium 单文件、多文件、标签隔离、导航失效 chooser 与单选多文件负向控制全部匹配）；`uv run pytest --no-testmon -q tests/test_browser_host.py` 通过（23 passed）；`just test all` 通过（5788 passed, 3 skipped）。
- **沙箱边界：** 独立 verifier 使用 codex `--sandbox workspace-write`（macOS seatbelt），子进程继承的限制会拒绝 Chromium 的 `bootstrap_check_in ... MachPortRendezvousServer`（`Permission denied (1100)`），因此真实浏览器流程无法由该 verifier 独立启动。按 `docs/ai-standards/testing.md` 第 38 条，门禁 oracle 采用无浏览器 fallback（代码级回归 + builder 真实 transcript 断言），真实浏览器复跑用 `KC_RV_BROWSER=1` 显式开启。
- **尚未验证：** 跨仓 `dewell-ai-assistant-team/ai-assistant#157` 聊天上传、发送与阅读文档回复未执行；当前没有该仓库测试环境。
- **下一步：** 若跨仓测试环境可用，完成 Issue #157 的上传、发送与读取回复场景；否则按需求披露环境限制并保留复验项。
- **Issue 关闭条件：** 本地真实 Runner/Chromium 检查全绿并留证（已完成）；跨仓场景通过，或按需求披露环境限制并保留复验项；人工复核接受。
