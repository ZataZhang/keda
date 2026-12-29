# rv-1 · safe 派发负控

故障注入：将 daemon 派发判定中的 `recovery_mode == "safe"` 临时改为 `recovery_mode == "never"`，运行下方命令后恢复源代码。

命令：`uv run pytest tests/test_agent_runner_daemon_ttl.py -q -k 'recovery_observation or safe_recovery_dispatches' --no-testmon --no-header`

退出码：1。

```text
...F                                                                     [100%]
FAILED tests/test_agent_runner_daemon_ttl.py::test_safe_recovery_dispatches_only_explicit_safe_plan
1 failed, 3 passed, 10 deselected in 0.38s
```

失败断言：`EvidenceRecovery` 预期调用一次，实际调用 0 次；日志显示安全计划 `dispatched=false`。此负控证明显式 safe 派发条件被移除时该定向检查会变红。
