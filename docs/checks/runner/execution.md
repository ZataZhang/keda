---
topic: KedaCode 执行循环
tags: [runner, handoff, claim, pytest, retry, replay]
scope: project
---

# 执行循环与交接

## HANDOFF-001 · 指令已记录，还是新执行器已经接手？

- 触发：改派、回执、提示词、执行器选择，或说明交接时序的界面和图示发生变化。
- 排除：仅改图示配色或排版，角色、方向、文案和时序均不变。
- 检查：区分写入 Issue、读取指令和启动调用。`next_handoff` 不打断当前执行，也不保证下一轮发生。对照下一次普通实现调用与已有 `prompt_override` 的调用，核对图中箭头方向和角色。
- 证据：对照 `agent_runner_handoff.py`、`run_agent_execution_loop.py` 和 `tests/test_agent_runner_handoff.py`。改运行逻辑时在隔离任务观察前后执行器、提示词与调用次数。仅凭回执无法证明接手。

## HANDOFF-002 · 认领撤销后旧执行还会写回吗？

- 触发：改变认领续期、执行权转移或撤销后的停止条件。
- 排除：仅展示认领状态，不改变执行权、停止判断或写回路径。
- 检查：在验证期间撤销认领，与认领持续有效的任务对照。确认旧执行停止，正常任务仍可交付。
- 证据：对照认领状态、停止原因和远端写回记录。仅观察本地进程退出无法证明未写回。

## RETRY-001 · 少做的检查会不会让任务过早停止？

- 触发：修改 pytest 失败指纹、停滞判断、重试预算，或以检查次数证明优化效果。
- 排除：仅调整测试报告展示，内容不参与判重或停止决策。
- 检查：固定工作树、阶段与预算，让同一失败仅改变摘要耗时。一组持续失败，另一组第三次恢复。预算允许时保留第三次确认，恢复组仍须完成后续检查。逐字相同的输出另测。用例、断言值或工作树改变时不沿用旧计数。
- 证据：运行 `uv run pytest --no-testmon -q tests/test_agent_runner_check_progress.py`，按[离线回放指南](../../architecture/runner-behavior-eval.md)比较检查阶段、次数与最终提交。提交回放不覆盖未提交改动。

交接语义见[交接指南](../../guides/agent-runner.md)。回放在 macOS 或 Linux 上使用可信提交，历史样例见[试用记录](../trials.md)。
