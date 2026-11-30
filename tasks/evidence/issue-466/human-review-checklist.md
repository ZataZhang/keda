# Issue #466 人工复核

- **人工决定：** 本地真实 Runner/Chromium 全流程已通过，请复核并决定是否接受；跨仓验收仍需环境支持。
- **Issue / 分支 / PR：** [#466 Support file uploads in kc browser](https://github.com/ZataZhang/keda/issues/466)；分支 `issue-466`；[PR #470](https://github.com/ZataZhang/keda/pull/470) 为开放中的 draft。GitHub 对 `a75700e6b3b92a1027c93a466985a72891adadef` 报告 `MERGEABLE`；该修复已提交推送。本次交接修订尚待 runner 提交、推送和重新检查。
- **改动：** 提供 `kc browser upload <path>...`、工作树内普通文件与 symlink 边界校验、无效 chooser 错误处理（含导航后上下文销毁）；支持 `KC_BROWSER_SINGLE_PROCESS=1` 在受限沙箱内以单进程 Chromium 复现真实浏览器验证；同步 CLI help、浏览器指南与 bundled `kedacode-operator` 参考。
- **关键证据：** 本地 `evidence.json`、`rv-1-verify.txt`、`rv-1-browser-upload.txt`、`rv-1-negative-control.txt` 和 `scripts/rv-1-*.py` 待 runner 按仓库约定发布到证据分支；旧的[验证摘要](https://github.com/ZataZhang/keda/pull/470#issuecomment-7286735891)并非原始证据。[独立 verifier 的 YELLOW 结论](https://github.com/ZataZhang/keda/pull/470#issuecomment-7286327570)针对更早的 `b8be8b89`，不能作为最终提交的独立验证结论。
- **证据与代码树：** 本次复跑时 HEAD 为 `a75700e6b3b92a1027c93a466985a72891adadef`，tree 为 `4e9cca956019bf95668adadeab747c08488f5334`；manifest 记录证据文件的 SHA-256。本次待提交改动仅为此交接页，不改变验证的产品代码。runner 仍须在最终提交上完成独立验证、发布证据及更新 PR 正文，不应将本地记录称为已发布或最终提交已验收。
- **已运行命令及结果：** 门禁命令 `uv --cache-dir tasks/evidence/issue-466/scripts/uv-cache run python tasks/evidence/issue-466/scripts/rv-1-verify.py` 通过（exit 0：24 项 BrowserHost 上传回归 + 真实 Runner/Chromium 上传流程 + transcript 断言）；负向控制 `... rv-1-verify.py --negative-control` 观察到 `EXPECTED_FAIL` 红灯；`uv run pytest --no-testmon -q tests/test_browser_host.py` 通过（24 passed）；`just test all` 通过（5788 passed, 3 skipped）。真实浏览器流程已在 codex `--sandbox workspace-write` 条件下（network_access 开启）复跑通过。
- **沙箱适配：** codex verifier 的 seatbelt 会拒绝 Chromium 的 `bootstrap_check_in ... MachPortRendezvousServer`（`Permission denied (1100)`）。真实流程通过 `KC_BROWSER_SINGLE_PROCESS=1` 让宿主以 `--single-process` 启动 Chromium，避免注册该 rendezvous；该开关仅由验证脚本注入，生产默认行为不变。
- **尚未验证：** 跨仓 `dewell-ai-assistant-team/ai-assistant#157` 聊天上传、发送与阅读文档回复未执行；当前没有该仓库测试环境。
- **下一步：** 若跨仓测试环境可用，完成 Issue #157 的上传、发送与读取回复场景；否则按需求披露环境限制并保留复验项。
- **远端门禁：** `a75700e6` 的 Realistic Validation sign-off 因 PR 中一项未勾选而失败；须按配置的审阅或授权自动签核流程处理。macOS install smoke 当时仍排队，最终提交的 CI 状态须重新核对。
- **Issue 关闭条件：** 本地真实 Runner/Chromium 检查全绿并留证（已完成）；跨仓场景通过，或按需求披露环境限制并保留复验项；人工复核接受。
