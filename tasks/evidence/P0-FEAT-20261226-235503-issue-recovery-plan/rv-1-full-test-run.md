# rv-1 · 本地增量 lint 与测试门禁

- 命令：`CI=1 just test`
- 结果：退出 0；full lint passed。CI 环境关闭本地有效标记快路径，AST 增量计划选择 267 个测试文件；pytest 实际执行 5,512 项，全部 passed，用时 601.16s。
- 范围：本地增量回归证据，不包含 PRD 要求的远端双次 apply-plan、原草稿回读、真实监督服务或隔离 forge 评论丢回执流程。
