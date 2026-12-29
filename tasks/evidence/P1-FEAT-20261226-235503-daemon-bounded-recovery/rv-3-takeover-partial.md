# rv-3 当前部分证据

## 已执行绿灯

命令：`uv run pytest tests/test_recovery_plan.py -q -k failed_step_is_reported_without_claiming_safe_replay --no-testmon --no-header`

退出码：0；输出：`1 passed, 4 deselected in 1.88s`。

该局部计划测试确认没有本地恢复许可的失败节点返回 `request_human` 且 `safe=false`。这不是第三轮就绪与并发人工接管验证。

## 未执行的失败控制与完整验收

PRD §7.6 的 rv-3 需要真实 daemon 三轮检查、第二客户端接管其中一项，以及新进程核对接管后没有写入。本轮没有可运行的隔离仓库脚本，因而没有执行能让该完整 oracle 变红的故障注入，也没有完整场景绿灯。负控预期为 fresh consumer 在接管任务时间线或远端写入中发现接管后的新写入；此结果尚未采集。

限制：rv-1 的 safe 派发负控不属于 rv-3 接管证据。第三轮延迟恢复及接管竞态保持阻塞。
