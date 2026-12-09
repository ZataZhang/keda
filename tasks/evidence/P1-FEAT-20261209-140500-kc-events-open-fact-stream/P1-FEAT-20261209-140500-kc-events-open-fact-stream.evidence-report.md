## 人审导航 / Human Review Navigation

请审阅两项仍需需求方决定的行为：信封字段与游标续读，以及 `--follow` 的有界轮询。以下 transcript 来自真实 `kc` 子进程和隔离 SQLite 账本；示例行包含 `schema_version: "1"`、UTC `occurred_at`、事件身份、来源、payload 与续读游标。

- 人工预期：事件以单行 NDJSON 输出；把游标传回后不重复消费，账本无新增时为零行。
- 呈递物：[`rv-events-contract.txt`](rv-events-contract.txt)。打开命令：`open "tasks/evidence/P1-FEAT-20261209-140500-kc-events-open-fact-stream/rv-events-contract.txt"`。
- follow 断言：另一进程写入后真实 CLI 在 2 秒内输出一条新事件并以 0 退出；见 [`rv-events-follow.txt`](rv-events-follow.txt) 和 `tests/integration/test_cli_events.py::test_follow_cli_observes_event_written_by_separate_connection`。
- 人工答复：请在 PRD §9.1 对两项 Human-Confirmed 分别勾选，或指出需要调整的行为。

## 机器验证结果

| Oracle | 结果 | 证据 |
|---|---|---|
| `rv-events-contract` | PASS：真实 `kc` 进程输出合法 NDJSON，游标续读为空。 | `rv-events-contract.txt` |
| `rv-events-follow` | PASS：真实命令与独立写入进程组合验证；从写入进程确认落盘到输出耗时 0.616 秒，小于 2 秒；空闲跟随超时以 0 退出且 stdout 为空。 | `rv-events-follow.txt` 与集成测试 `test_follow_cli_observes_event_written_by_separate_connection` |
| `rv-events-filter-and-edge` | PASS：空库零行；非法游标和 `--limit 0` 非零退出且 stdout 为空；过滤及 text 渲染由集成测试验证。 | `rv-events-filter-and-edge.txt` 与集成测试 |
| `rv-lint-and-core-tests` | PASS：`just test` 通过（3 passed，testmon 选择受影响的集成模块），`just lint --full` 通过，`just test all` 通过（6198 passed、3 skipped）。事件/输出/skill 聚焦套件 61 passed。 | `just test all` 完整套件结果；`just test` 与 `just lint --full` 命令结果。 |

其他验证：`SKIP=check-test-flag uv run pre-commit run --all-files --show-diff-on-failure` 全部通过；`uv run python hooks/shared/check_architecture.py` 通过，扫描 603 个文件；`uv run mkdocs build` 成功，只有仓库既有的未入导航页面提示。

## 限制与后续

执行侧的自动化命令已通过。此报告记录执行证据，不代替独立 verifier 或人审。Human-Confirmed 项仍由需求方作答。
