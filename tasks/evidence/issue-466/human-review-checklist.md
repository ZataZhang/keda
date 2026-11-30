# Issue #466 人工复核

- **人工决定：** 实现和自动测试可供复核，但本 Issue 的真实浏览器验收尚未完成，暂不签收。
- **Issue / 分支 / PR：** [#466 Support file uploads in kc browser](https://github.com/ZataZhang/keda/issues/466)；分支 `issue-466`；尚无 PR。
- **改动：** 新增 `kc browser upload <path>...`，将上传路径解析并限制在当前工作树内的普通文件；Playwright CLI 在该工作树运行；同步 CLI help、浏览器指南、bundled `kedacode-operator` 参考，并补充路径与选项隔离测试。
- **证据：** [真实 Runner 浏览器输出](rv-1-browser-upload.txt)、[路径拒绝控制输出](rv-1-upload-path-controls.txt)、[结构化 manifest](evidence.json)。路径控制通过真实 Runner 拒绝了缺失文件、目录、工作树外路径和逃逸符号链接。浏览器启动在 macOS Chromium MachPort rendezvous 阶段以 `Permission denied (1100)` 退出，未触及页面交互。
- **已运行及结果：** `just test all`：exit 0，5,784 passed、3 skipped；`just lint --reuse`：通过；`uv run pytest --testmon-noselect tests/test_browser_host.py -q`：19 passed；`uv run mkdocs build --strict`：exit 0；发布测试定向复跑：1 passed；高亮守卫单测及全量复跑均通过。原失败诊断见 [完整测试日志](../../logs/test-failures/failures-20261130-185431-53972.log) 和 [发布用例复现日志](../../logs/test-failures/failures-20261130-185713-11058.log)。完整真实浏览器 RV 命令和 `kc evidence check --evidence tasks/evidence/issue-466` 因同一 Chromium 启动错误未通过；路径负向控制通过。
- **尚未验证：** Chromium 页面中单文件、多文件的文件名和内容、无待处理请求、标签页隔离、导航后失效请求、单选控件多文件错误；也未在 `dewell-ai-assistant-team/ai-assistant#157` 的真实聊天测试环境完成上传、发送和阅读回复。跨仓测试环境不可用，需保留复验。
- **下一步：** 在可启动 Chromium 的真实 Runner 环境重跑并保存全部 Realistic Validation 证据；有 #157 测试环境后补做跨仓验收，再提交人工签收。
- **Issue 关闭条件：** Issue 所列本地真实 Chromium 验收全部通过并有逐项证据；跨仓 #157 场景完成，或按需求披露环境限制并保留跟踪复验；人工复核接受。
