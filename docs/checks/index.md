# Keda Checks

先看[共享 Checks](../ai-standards/checks/index.md)，按变更选择相关主题。删除实现或回归测试时，用 [REFACTOR-001](../ai-standards/checks/engineering/refactoring.md) 追踪旧行为的去向。涉及 KedaCode 执行循环时，再从下表选择项目检查。

| 变更线索 | 打开主题 | 需要回答的问题 |
|---|---|---|
| 改派命令、回执、执行器选择、README 动画 | [HANDOFF-001](runner/execution.md#handoff-001) | 用户能区分指令已记录和执行器已接手吗？ |
| 认领撤销、续期、执行权转移 | [HANDOFF-002](runner/execution.md#handoff-002) | 旧执行停止写回了吗？ |
| pytest 失败判重、检查预算、提前停止 | [RETRY-001](runner/execution.md#retry-001) | 第三次才恢复的任务还能交付吗？ |
| 工作流分支、节点参数、重试策略、Agent 指令 | [WORKFLOW-001](runner/execution.md#workflow-001) | 只改节点参数或连线，实际执行会随之改变吗？ |
| 失败分类、错误文案、CI 注解和恢复动作 | [WORKFLOW-002](runner/execution.md#workflow-002) | 改写提示或引用旧错误会改变决策吗？ |

例如，修改备份端点时用共享的 [S3-001](../ai-standards/checks/storage/s3.md#s3-001) 核对 `scripts/backup_service/s3_client.py` 的实际请求。修改执行循环的停滞判断时，同时检查共享的 [RECOVERY-001](../ai-standards/checks/reliability/recovery.md#recovery-001) 和项目的 RETRY-001，同一次回放可为两条检查提供证据。

沿用共享索引的格式与结论，项目主题标记为 `scope: project`。本次结论写入对应任务或 PR。将值得复测的案例追加到[效果与试用记录](trials.md)，保留验证边界。
