# rv-1 · 依赖门禁核对

依赖提交：PR #788 合并提交 `cded8591afe778c6356db1ed0e00f7e48e26e114`。

负控命令：`git merge-base --is-ancestor cded8591afe778c6356db1ed0e00f7e48e26e114 455a7d490462736eefb3332774c4717ae53274f4`

负控结果：退出码 1；旧基线不包含依赖提交。

正向命令：`git merge-base --is-ancestor cded8591afe778c6356db1ed0e00f7e48e26e114 HEAD`

正向结果：退出码 0；当前 HEAD `0c59f72138e57513d9880c77cc8eab41c52ec355` 包含依赖提交。当前分支以包含 #788 的基线为祖先。

范围：该证据证明 §8 的 via-main 依赖条件成立，不证明 rv-1、rv-2、rv-3 产品行为，也不证明没有引入独立服务或存储。架构边界通过当前 diff 检查：新增调用位于既有 core daemon，用既有 `EvidenceRecovery`，没有增加表、服务或账本。
