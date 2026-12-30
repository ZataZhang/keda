# rv-2 · 预算恢复契约前置探针

- 检查目的：确认当前基线是否包含 PRD §8 要求先复核的 #788 恢复计划模块。
- 命令：`test -f src/backend/core/use_cases/workflow_recovery_policy.py`
- 结果：退出码 1；该路径在当前 HEAD `455a7d490462736eefb3332774c4717ae53274f4` 不存在。
- 负控命令：`uv run python -c 'from pathlib import Path; path=Path("src/backend/core/use_cases/workflow_recovery_policy.py"); print(f"recovery policy present: {path.is_file()}"); assert path.is_file(), "missing #788 recovery policy prerequisite"'`
- 负控结果：退出码 1，输出 `recovery policy present: False` 及 `missing #788 recovery policy prerequisite`。
- 结论：负控按预期变红；没有该恢复策略时，不能构造与依赖合入后契约一致的失败、重启、更新 head、预算耗尽行为。本文件不声称 rv-2 通过。
- 环境边界：本探针只读文件系统，没有启动 daemon 或写入仓库/数据库；实际失败一次后的持久化、新进程预算回读和零执行器调用均未验证。
