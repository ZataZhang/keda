# rv-1 · 依赖门禁核对

- 检查对象：PRD §8 要求依赖 #784 先经 main 合入。
- 依赖提交：PR #788 合并提交 `cded8591afe778c6356db1ed0e00f7e48e26e114`；GitHub PR #788 状态为 MERGED，合入时间为 2026-12-28 09:11:56 UTC。
- 负控命令：`git merge-base --is-ancestor cded8591afe778c6356db1ed0e00f7e48e26e114 455a7d490462736eefb3332774c4717ae53274f4`
- 负控预期：退出码 1；旧任务基线不包含依赖合并提交。
- 正向命令：`git merge-base --is-ancestor cded8591afe778c6356db1ed0e00f7e48e26e114 main`
- 正向结果：退出码 0；`main` 包含 #784 的合并提交，§8 的 via-main 依赖已满足。
- 限制：本证据只核实依赖门禁。当前 worktree HEAD 仍为 `455a7d4`，不是更新后的 main；#788 实际改动了 issue recovery、evidence、CLI 与相关测试。此证据不代表 issue-786 的产品行为已实现，也不能替代 rv-1、rv-2、rv-3。
- 后续：从更新后的 main 重建 issue-786 worktree 后，复核合入计划、权限与冲突语义，再按 §7.6 收集三项真实入口证据。
