# rv-2 当前部分证据

## 已执行绿灯

命令：`uv run pytest tests/test_recovery_plan.py -q -k 'exhausted_supervision_budget_and_new_head or failed_step_is_reported_without_claiming_safe_replay' --no-testmon --no-header`

退出码：0；输出：`2 passed, 3 deselected in 2.03s`。

该局部测试确认监督预算耗尽时 remaining 为 0，head 改变时 plan id 变化且旧结果失效。它没有启动 daemon 或执行器，也没有跨进程持久化验证。

## 未执行的失败控制与完整验收

PRD §7.6 的 rv-2 需要失败后重启 daemon、由第二个 Git 客户端更新 head，并由新数据库会话核对尝试数和预算。本轮没有可运行的隔离仓库脚本，因而没有执行能让该完整 oracle 变红的故障注入，也没有完整场景绿灯。负控预期为 fresh consumer 发现第二次执行器调用或预算被重置；此结果尚未采集。

限制：该文件只记录 rv-2 的局部预算/head 单测输出。跨进程验收保持阻塞。
