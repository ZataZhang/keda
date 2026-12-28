# rv-2 前置基线差异（阻塞记录）

本文件只记录 §7.6 rv-2 的实现前置核对，不是 rv-2 产品验收通过证据。

- 当前 worktree：`455a7d490462736eefb3332774c4717ae53274f4`
- 已合入 #788 的 main：`cded8591afe778c6356db1ed0e00f7e48e26e114`
- 核对命令：`git diff --name-status 455a7d490462736eefb3332774c4717ae53274f4 cded8591afe778c6356db1ed0e00f7e48e26e114 -- src/backend/core/use_cases/issue_recovery.py src/backend/core/use_cases/workflow_recovery_policy.py src/backend/core/use_cases/delivery_continuation.py`
- 实际输出：`M src/backend/core/use_cases/delivery_continuation.py`、`M src/backend/core/use_cases/issue_recovery.py`、`A src/backend/core/use_cases/workflow_recovery_policy.py`。
- 影响：PRD §8 要求先基于 #788 的恢复计划核对权限和冲突语义。旧 worktree 缺少上述改动，不能在此基线上证明“失败耗尽预算、重启换 head 后不再启动执行器”。
- 红绿状态：未运行 rv-2 产品负控或正向场景；本记录不宣称通过，也不登记为 evidence manifest item 2。
- 后续动作：在更新后 main 重建 issue-786 worktree后，按 §7.6 rv-2 运行 `kc daemon run` 的失败、重启、head 更新流程，分别保存真实红控与修复后新进程回读。
