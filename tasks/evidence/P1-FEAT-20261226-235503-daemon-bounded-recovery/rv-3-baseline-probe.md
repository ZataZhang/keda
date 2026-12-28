# rv-3 · 延迟恢复与接管前置探针

- 检查目的：确认当前基线是否包含 #788 的共享恢复策略入口，以便验证上游连续未满足、随后就绪及并发接管。
- 命令：`test -f src/backend/core/use_cases/workflow_recovery_policy.py`
- 结果：退出码 1；当前 HEAD `455a7d490462736eefb3332774c4717ae53274f4` 不含该模块。
- 负控命令：`uv run python -c 'from pathlib import Path; path=Path("src/backend/core/use_cases/workflow_recovery_policy.py"); print(f"shared recovery policy present: {path.is_file()}"); assert path.is_file(), "missing shared recovery policy prerequisite"'`
- 负控结果：退出码 1，输出 `shared recovery policy present: False` 及 `missing shared recovery policy prerequisite`。
- 结论：负控按预期变红；当前基线无法用 #788 的共享计划与控制权语义判定第三轮就绪和人工接管竞争。本文件不声称 rv-3 通过。
- 环境边界：未启动受控 GitHub 替身、daemon 或第二客户端；前两轮零派发、第三轮单项继续及接管后零写入仍未验证。
