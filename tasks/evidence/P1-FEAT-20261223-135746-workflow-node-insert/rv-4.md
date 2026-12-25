# rv-4 人工审阅和冻结运行

直接接续不能越过等待点。返工路径未激活交付。批准后新图完成交付，旧运行仍按冻结的旧图执行。

真实入口为隔离仓库中安装的 kc wheel。下列摘录来自本次 CLI 回放。

```text
git_tree=6b99f6d981ec036f62aa7bfc48b027c24fc43599+worktree:ae09b8a8c4207fce75a5947cdce1cb6f4d8c7b5dcf2bd57c9fe0ef5370764a1f
wheel_sha256=931eb9e2ca5c7f5e85d7834f207d91ae844cca6223c433db3e792a253a2bbaee
NEGATIVE_NODES ['produce', 'approve']
NEGATIVE_STATE waiting
REWORK_STATE succeeded
REWORK_NODES ['produce', 'approve']
FRESH_WAIT_NODES ['produce', 'approve']
FRESH_NODES ['produce', 'approve', 'deliver']
FRESH_REVISION d1c940f88622377988ffa3b8915a56fea7c34a6a4af8f944bf5c10d870469d21
OLD_REVISION e9d2163451a520eea04bfbab3f8345ce18789d0c5e80b85d8536186b2e36797f
OLD_FROZEN_NODES ['produce', 'deliver']
RV4_OK
```

原始本地日志 SHA-256 为 `626773c207e8b077e111c73872652449abcfeff4ec42047c408a5a9a99658a7c`。
