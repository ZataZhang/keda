# 另一客户端接管

基线 fedcb6f5f0ef634025ef9d07b4bf89dbb323e69d，代码 76c556552d97b60d95171fa2fe9a547de2c35b15，树 0d76cb48cbf543836799aabe3bb90398c046d0b1。macOS，隔离 HOME 与真实 SQLite、Git bare、kc 进程。托管 HTTPS 和外部模型使用本地替身。

两个独立克隆、两个 HOME 和数据库。第一客户端进入实现后向进程组发 SIGSTOP，等待 128 秒超过租期，再启动第二客户端。第二次模型调用到达后恢复旧进程。旧执行记录 claim_lease_lost 并退出 1。旧库无推送或开 PR 的请求，新库各一条，两边工作树均干净，远端与新客户端一致。旧执行停止不等于新执行失败。

```text
kc run --repo-id demo --issue 1 --progress
kc daemon run --repo-id demo --interval 1 --no-autopilot --agent codex
stopped 22660
agents 2
first exit 1
[('delivery', 'failed'), ('commit-stages', 'failed')]
['agent/automated-review-passed', 'agent/codex', 'human/awaiting-review']
lease2-log 0a666d1a23f57fbc3061751200fe7f98b5cb6a18
home [('delivery', 'failed', None), ('commit-stages', 'failed', '670d8d16c9e0aa3805716652e23b55c4c80e19b1')] [] []
worktree 670d8d16c9e0aa3805716652e23b55c4c80e19b1 dirty False
second-home [('delivery', 'succeeded', '0a666d1a23f57fbc3061751200fe7f98b5cb6a18'), ('commit-stages', 'succeeded', '670d8d16c9e0aa3805716652e23b55c4c80e19b1'), ('publication', 'succeeded', '0a666d1a23f57fbc3061751200fe7f98b5cb6a18'), ('pr-supervision', 'succeeded', '0a666d1a23f57fbc3061751200fe7f98b5cb6a18')] [('supervise', 'succeeded', 1), ('supervisor', 'succeeded', 1)] [('git_push', 'confirmed', 'refs/heads/kc/owner/repo/issue-1@0a666d1a23f57fbc3061751200fe7f98b5cb6a18'), ('draft_pull_request_create', 'confirmed', 'https://github.com/owner/repo/pull/1')]
worktree 0a666d1a23f57fbc3061751200fe7f98b5cb6a18 dirty False
```

## 接手者也中断时的对照

在新现场重复双客户端接管。接手者完成子监督时退出 77，等待 125 秒后从同一个工作目录和 HOME 重启。只读结果中第一个客户端失败、接手者的父任务成功，只有一个成功的子监督和一次成功的结果交回，仍有人工审核。若实现一律拒绝，第二个 delivery 和 supervise 的成功断言无法满足。

```text
stopped 32373
agents 2
second exit 77
first exit 1
[('delivery', 'failed'), ('commit-stages', 'failed')]
['agent/automated-review-passed', 'agent/codex', 'human/awaiting-review']
lease3-log 2899df7ddcaa10fa9b40769b00f541d1ab2eaf40
home [('delivery', 'failed', None), ('commit-stages', 'failed', '6eb9af00cce77d638740b597d344f27bfa8bf376')] [] []
worktree 6eb9af00cce77d638740b597d344f27bfa8bf376 dirty False
second-home [('delivery', 'succeeded', '2899df7ddcaa10fa9b40769b00f541d1ab2eaf40'), ('commit-stages', 'succeeded', '6eb9af00cce77d638740b597d344f27bfa8bf376'), ('publication', 'succeeded', '2899df7ddcaa10fa9b40769b00f541d1ab2eaf40'), ('pr-supervision', 'succeeded', '2899df7ddcaa10fa9b40769b00f541d1ab2eaf40')] [('supervise', 'succeeded', 1), ('supervise', 'unknown', 1), ('supervisor', 'succeeded', 1)] [('git_push', 'confirmed', 'refs/heads/kc/owner/repo/issue-1@2899df7ddcaa10fa9b40769b00f541d1ab2eaf40'), ('draft_pull_request_create', 'confirmed', 'https://github.com/owner/repo/pull/1')]
worktree 2899df7ddcaa10fa9b40769b00f541d1ab2eaf40 dirty False
```
