## 人审导航 / Human Review Navigation

当前没有可呈递的 Console 实现截图或运行页面：#555 hard dependency 尚未落地，本次恢复仅修复 PRD 缺失清单，不代表功能验收通过。实现完成后由 rv-1 提供真实 Console 用户流与重启持久化呈递物。

| 人审项 | 当前状态 | 后续呈递物 |
|---|---|---|
| Console 创建员工、私聊、图文汇报、返工/放行 | 未实现；不得据此确认 | `rv-1-console-flow.png`（real user flow） |
| ADE HTTP/SSE/CLI/Webhook 接入契约 | 未实现；不得据此确认 | rv-2 HTTP 闭环与签名记录 |

## Delivery and validation status

本次修复补齐 Acceptance Checklist 与格式化 Change Log。当前工作树没有 Issue #561 功能实现，#555 仍在 `tasks/pending/`；因此 rv-1、rv-2、rv-3 与 `just test` / `just lint` / frontend gates 均未执行。参见同目录 verification plan 的阻塞和后续任务。

## Recovery 2 — 全量测试失败诊断

- 收到的命令：`just test all`；结果 `6186 passed, 3 skipped, 1 failed`（22:49）。失败为 `tests/test_agent_runner_stall_supervision.py::test_a_second_diagnosis_chance_after_a_failed_one`，writer 未在 `_wait_for_marker` 的 10 秒内报告 PID。
- 原始现场：`logs/test-failures/failures-20261210-105410-7003.log` 记载 load average `12.735 / 39.256 / 51.207` 与多个同时运行的 `kc daemon`。该证据支持高负载/调度压力假设，但尚不能证明其为唯一原因。
- 复跑：`uv run pytest tests/test_agent_runner_stall_supervision.py::test_a_second_diagnosis_chance_after_a_failed_one -q -p no:cacheprovider --no-testmon` → `1 passed`；`uv run pytest tests/test_agent_runner_stall_supervision.py -q -p no:cacheprovider --no-testmon` → `67 passed in 48.44s`。
- 命令边界：省略 `--no-testmon` 的裸 targeted pytest 在 pytest 配置阶段触发 testmon `KeyError: 'lf'`，不是用例结果；按项目配置加 `--no-testmon` 后成功执行。
- 结论：相关模块在复跑时通过，但完整 `just test all` 仍未通过；不得勾选完整测试门禁。当前改动没有触及测试或监督器实现。后续应在主机负载较低时重跑全量；若复现，再定位并修复根因。

## Recovery 3 — 根因修复与全量复验

- 第二次 `just test all` 结果为 `6184 passed, 3 skipped, 3 failed`；三个失败均来自真实 writer 子进程 marker 超时。失败现场记录高负载，但后来在 stall-supervision 模块复跑时，未修改的剩余两项也失败，说明单纯归因于机器负载不足以解释问题。
- 根因：`tests/test_agent_runner_stall_supervision.py::_supervision_request` 把 `stalled_after_seconds` 设为 0，而生产配置 `AgentRunnerStallSupervisorSettings.stalled_after_seconds` 要求 `gt=0`。观测线程和 subprocess 启动并发时，零秒阈值允许在 writer 写出 marker 前执行合法取消。
- 修复：测试夹具采用最小有效窗口 1 秒；需要观察诊断的 writer 测试运行时间改为超过窗口，迟到诊断测试调整为 writer 正常结束后才返回结论。生产代码、测试断言语义与 Issue #561 产品代码均未改动。
- 验证：针对性场景 `8 passed`；stall-supervision 整个模块 `67 passed in 52.31s`；`just test all` 最终 **`6187 passed, 3 skipped in 894.32s`**，包含完整 lint 阶段通过。测试成功后的 just 标记已绑定最终当前 tree `e130b74aed3361bcf02c99b0714ddc6cef541abe`。
- 结论：此前全量门禁失败已修复并通过；功能验收仍因 #555 hard dependency 未落地而阻塞，rv-1..rv-3 与 Console 构建未执行，不能据此宣称 Issue #561 功能完成。
