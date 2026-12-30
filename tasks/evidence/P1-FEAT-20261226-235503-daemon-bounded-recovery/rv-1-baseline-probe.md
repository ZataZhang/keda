# rv-1 · 旧基线真实入口探针

- 检查目的：确认当前 `kc daemon run` 入口是否提供 PRD 所需的按仓库恢复模式。
- 命令：`uv run kc daemon run --help`
- 结果：命令退出码 0，显示真实 CLI 入口及其现有 flags；输出没有 `--recovery-mode`。
- 负控命令：`uv run python -c 'from dataclasses import fields; from backend.core.shared.models.agent_runner_config import DaemonConfig; names=[field.name for field in fields(DaemonConfig)]; print("DaemonConfig fields:", ", ".join(names)); assert "recovery_mode" in names, "missing recovery_mode"'`
- 负控结果：退出码 1，输出 `DaemonConfig fields: reconcile_stale_attempts, reclaim_ttl_seconds, hosted_maintenance_enabled, disk_low_watermark_bytes, disk_resume_watermark_bytes, presence_enabled, lease_ttl_seconds`，随后断言 `missing recovery_mode` 失败。
- 结论：旧基线不能执行 observe/safe 配置行为；负控按预期变红。没有对应产品实现，因此本文件不声称 rv-1 通过，也没有正向绿灯证据。
- 环境边界：未启动长驻 daemon、未连接 GitHub 或模型；PRD 要求的受控替身与真实工作流/认领/预算/持久化跨界仍未验证。
