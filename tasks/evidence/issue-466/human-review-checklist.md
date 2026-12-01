# Issue #466 人工复核

[Issue #466](https://github.com/ZataZhang/keda/issues/466) 的交付分支为 `issue-466`。草稿 PR 已解决与 `main` 的合并冲突。 [PR #470](https://github.com/ZataZhang/keda/pull/470)

- **改动**　`kc browser upload <path>...` 支持在当前标签的文件选择请求中上传工作树内普通文件，校验实际路径与符号链接边界。CLI help、浏览器指南和随包 operator 参考已同步。
- **本地真实验证**　在 PR 源码 `a75700e6` 上，通过真实 `kc` CLI、BrowserHost 和 Chromium 复验。单文件、多文件和前导连字符路径的文件名和内容均与预期一致。无请求、无效路径、单选控件、切换标签和导航后的负控通过。 [复跑脚本](https://github.com/ZataZhang/keda/blob/20c93c12fd37da401681cfd09eb933e32a45df4e/scripts/rv-1-browser-file-upload.py) · [原始输出](https://github.com/ZataZhang/keda/blob/20c93c12fd37da401681cfd09eb933e32a45df4e/rv-1-browser-file-upload.txt) · [证据清单](https://github.com/ZataZhang/keda/blob/20c93c12fd37da401681cfd09eb933e32a45df4e/evidence.json)
- **证据门禁**　`kc evidence check --evidence tasks/evidence/issue-466` 独立复跑通过，1/1 项。
- **回归测试**　在同一提交上运行 `.venv/bin/pytest --no-testmon -q tests/test_browser_host.py tests/test_issue_prd_publication.py`，34 项通过。
- **跨仓复验**　`ai-assistant#157` 的聊天上传、发送及读取文档后回复仍待验证。本机 3070 和 8240 端口均拒绝连接。
- **签核**　请审阅上述证据。PR 保留原签核流程。此前的独立复核结论为 YELLOW，针对旧提交。 [独立复核记录](https://github.com/ZataZhang/keda/pull/470#issuecomment-7286327570)

## 复跑

从证据分支下载脚本至仓库同名证据目录下的 `scripts/`。前置条件为本机安装 `playwright-cli 0.1.20` 及 Chromium。首先运行 `uv sync --frozen`，然后从仓库根目录执行以下命令。

```sh
env -u KC_BROWSER_URL -u KC_BROWSER_TOKEN KC_BROWSER_SINGLE_PROCESS=1 uv run --frozen python tasks/evidence/issue-466/scripts/rv-1-browser-file-upload.py
```
