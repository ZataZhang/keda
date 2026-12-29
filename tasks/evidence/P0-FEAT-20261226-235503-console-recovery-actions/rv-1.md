# 同仓逐项确认

浏览器验证层级为 production composition，Chromium 进入 /app/dashboard，使用模拟 API。选 19、20、21，预览后只提交 19、20，19 受理，20 显示已接管，21 保持跳过。仅一次批量请求。窄屏 390 × 844 下回执可见。录屏、网络 trace 和截图保留在本地 demo.mp4 和 rv-1/。模拟接口未覆盖的看板请求可能显示服务不可用。

服务端另用 tests/test_recovery_selection.py 在隔离仓库运行真实 kc、Git、SQLite 与新进程 FastAPI TestClient，替换 gh 与执行器。覆盖人工接管后拒绝、评论响应丢失和权限失败、同计划跨进程去重、过期 409 和原草稿保留。不向真实 GitHub 写入。两层证据独立，尚未以同一场景贯通浏览器和三个真实工作流。
