# kc events 人工验收清单

请对以下两项分别回复“同意”或说明希望调整的行为。判断错误会影响外部脚本对执行事实的解析与续读。

## 1. NDJSON 信封与游标续读

**决定：** 是否接受默认事件信封字段与 `--cursor` 续读行为？如果不符合，外部消费者可能无法可靠解析事件，或会重复处理已读事件。

PRD §9.1 Human-Confirmed item 1 原文：

> 确认 `kc events` 默认 NDJSON 输出字段与 `--cursor` 断点续读行为符合预期（对应决策 1，`rv-events-contract`）。

通俗说明：每条事件以一行 JSON 输出，包含版本、事件标识、来源、UTC 时间、payload 和不透明游标；把游标传回后只读取之后的新事件。

证据：真实 `kc` CLI 子进程读取隔离 SQLite 数据库，输出事件信封；使用输出游标再次查询时为空。 transcript 见 [`rv-events-contract.txt`](rv-events-contract.txt)。

请回复：**同意**，或列出需要调整的字段/续读行为。

## 2. 有界 `--follow` 轮询

**决定：** 是否接受 `--follow` 轮询以及达到事件数或超时后退出的行为？若不符合，调用方可能无法按预期控制等待时间或进程生命周期。

PRD §9.1 Human-Confirmed item 2 原文：

> 确认 `--follow` 有界轮询退出行为符合预期（对应决策 2，`rv-events-follow`）。

通俗说明：CLI 定期检查本地事件库；新事件写入后会输出，达到 `--max-events` 或经过 `--timeout` 后正常结束。

证据：真实 CLI 子进程与另一 SQLite 写入连接并发运行；新事件在 2 秒内被输出，进程以 0 退出。详细结果见 [`rv-events-follow.txt`](rv-events-follow.txt) 和 `tests/integration/test_cli_events.py::test_follow_cli_observes_event_written_by_separate_connection`。

请回复：**同意**，或列出希望调整的轮询/退出行为。
