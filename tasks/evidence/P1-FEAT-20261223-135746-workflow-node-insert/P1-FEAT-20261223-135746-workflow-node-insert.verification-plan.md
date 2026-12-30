# #744 节点插入验证计划

在隔离仓库安装最终 wheel，记录树与包摘要。按 §7.6 逐项运行 real_entry，保存退出码、文件摘要与新进程回读。2026-12-26 已在 6b99f6d9 的 wheel 复跑五组命令。各组观察结果见同目录 rv-1.md 至 rv-5.md。Windows、同一运行多次激活的 CLI 负例与最终独立签核仍待补齐。

- rv-1 按交接 ho-36ab73cb78 使用 `kc run --issue 77 --workflow secure --repo . --progress`。运行前依次创建 delivery 副本、插入 security-review、validate。对照实际执行器参数、check.inputs.builder 与验证排除身份，确认原实现者保持不变。
- rv-2 从 `kc workflow show secure --repo . --json` 取版本，两个进程同版本插入，保存双方退出码与文件摘要。歧义选边应列候选且不写入。
- rv-3 用带空格参数的命令插入后运行，核对真实 argv、来源与调用次数，覆盖 macOS 和 Windows。
- rv-4 启动旧运行后插入人审节点，分别批准、返工和恢复，使用 `kc workflow run-show` 比较新旧运行版本、等待状态和交付次数。
- rv-5 分别用 node insert 和 apply 测试非法来源、缺失值、无界循环和 previous 换源，拒绝时版本与文件保持不变。

运行 `uv run pytest --no-testmon -q tests/test_workflow_execution.py tests/test_workflow_cli_recovery.py tests/test_workflow_node_insert.py`，记录旧版反例和新版结果。执行 `just test`、`just lint --reuse`，审查调用链、依赖及迁移差异。逐条执行指南示例，对照 `kc workflow node insert --help`、`kc schema --json`、随包指南和导航，运行 `uv run mkdocs build --strict --site-dir "$(mktemp -d)"`。保存 rv-1 至 rv-5 和证据报告，独立复核后对账并呈递 §9.1，保留三项人工确认。
