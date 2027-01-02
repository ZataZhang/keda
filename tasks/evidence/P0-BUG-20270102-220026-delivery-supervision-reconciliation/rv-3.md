# 合并已完成，客户端收到连接中断

基线 fedcb6f5f0ef634025ef9d07b4bf89dbb323e69d，代码 76c556552d97b60d95171fa2fe9a547de2c35b15，树 0d76cb48cbf543836799aabe3bb90398c046d0b1。macOS，隔离 HOME 与真实 SQLite、Git bare、kc 进程。托管 HTTPS 和外部模型使用本地替身。

从无 PR 的隔离仓库运行交付。托管端按请求核对 head，以独立克隆真实 squash 并推送，随后断开连接并暂时隐藏 PR。守护进程分别在读超时、可读但只观察和安全恢复三种条件下启动。前两次保留审核标记，第三次才清掉。按外部请求日志断言合并请求恰好一次，独立克隆合入树等于提交树。原操作记录确认为 pr:1:merged。旧实现 7fb4a092 虽清掉标记，原操作仍为 unknown，该断言会失败。

```text
kc run --repo-id demo --issue 1 --progress
kc daemon run --repo-id demo --interval 1 --autopilot --agent codex
exit 0
[('delivery', 'succeeded'), ('commit-stages', 'succeeded'), ('publication', 'succeeded'), ('pr-supervision', 'succeeded')]
['agent/automated-review-passed', 'agent/codex', 'human/awaiting-review']
starting merge daemon
lost
[('delivery', 'succeeded'), ('commit-stages', 'succeeded'), ('publication', 'succeeded'), ('pr-supervision', 'succeeded')]
['agent/automated-review-passed', 'agent/codex']
observe
[('delivery', 'succeeded'), ('commit-stages', 'succeeded'), ('publication', 'succeeded'), ('pr-supervision', 'succeeded')]
['agent/automated-review-passed', 'agent/codex']
recovered
[('delivery', 'succeeded'), ('commit-stages', 'succeeded'), ('publication', 'succeeded'), ('pr-supervision', 'succeeded')]
['agent/codex']
[('delivery', 'succeeded'), ('commit-stages', 'succeeded'), ('publication', 'succeeded'), ('pr-supervision', 'succeeded')]
['agent/codex']
m-journal 4a088b856a461d973e1430c1f4bf6cd2512f793f
home [('delivery', 'succeeded', '4a088b856a461d973e1430c1f4bf6cd2512f793f'), ('commit-stages', 'succeeded', 'a5df00aec7c80d875e53d556403a8115601514dd'), ('publication', 'succeeded', '4a088b856a461d973e1430c1f4bf6cd2512f793f'), ('pr-supervision', 'succeeded', '4a088b856a461d973e1430c1f4bf6cd2512f793f')] [('supervise', 'succeeded', 1), ('supervisor', 'succeeded', 1)] [('git_push', 'confirmed', 'refs/heads/kc/owner/repo/issue-1@4a088b856a461d973e1430c1f4bf6cd2512f793f'), ('draft_pull_request_create', 'confirmed', 'https://github.com/owner/repo/pull/1'), ('pull_request_merge', 'confirmed', 'pr:1:merged')]
merge 3ed64cbf4a3dbb71efc141d5fc08ceb446d032a0
195e8c226af65c1e3c2d63b0c9834eb02b0a2935
195e8c226af65c1e3c2d63b0c9834eb02b0a2935
```
