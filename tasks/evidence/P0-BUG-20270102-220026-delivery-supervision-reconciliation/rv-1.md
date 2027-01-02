# 父任务重启后有没有重复执行

基线 fedcb6f5f0ef634025ef9d07b4bf89dbb323e69d，代码 76c556552d97b60d95171fa2fe9a547de2c35b15，树 0d76cb48cbf543836799aabe3bb90398c046d0b1。macOS，隔离 HOME 与真实 SQLite、Git bare、kc 进程。托管 HTTPS 和外部模型使用本地替身。

外部探针在子图返回、父节点尚未提交时终止进程，退出码 77。等待 120 秒后重启守护进程。第一组原 head 未动，扫描 6 轮，只读查询看到一次 supervisor 成功、一次原始 supervise 未知、一次 supervise 成功。仍需人工审核。第二组用另一克隆提交 new.txt 并推送，扫描 5 轮，父任务未消费原结果。若断言两组均完成，第二组会失败。

## 终端实录及独立读回

```text
kc run --repo-id demo --issue 1 --progress
kc daemon run --repo-id demo --interval 1 --no-autopilot --agent codex

receipt-current
exit 77
[('delivery', 'running'), ('commit-stages', 'succeeded'), ('publication', 'succeeded'), ('pr-supervision', 'succeeded')]
['agent/automated-review-passed', 'agent/codex', 'human/awaiting-review']
[('delivery', 'succeeded'), ('commit-stages', 'succeeded'), ('publication', 'succeeded'), ('pr-supervision', 'succeeded')]
['agent/automated-review-passed', 'agent/codex', 'human/awaiting-review']

receipt-moved
exit 77
[('delivery', 'running'), ('commit-stages', 'succeeded'), ('publication', 'succeeded'), ('pr-supervision', 'succeeded')]
['agent/automated-review-passed', 'agent/codex', 'human/awaiting-review']
[('delivery', 'needs_reconciliation'), ('commit-stages', 'succeeded'), ('publication', 'succeeded'), ('pr-supervision', 'succeeded')]
['agent/automated-review-passed', 'agent/codex', 'human/awaiting-review']

end-current 58a5b0d28c5e29a0398ae51fcd4c3996cd21a094
home [('delivery', 'succeeded', '58a5b0d28c5e29a0398ae51fcd4c3996cd21a094'), ('commit-stages', 'succeeded', '437fe605689d582e46fcbe0e60983bbf3639d876'), ('publication', 'succeeded', '58a5b0d28c5e29a0398ae51fcd4c3996cd21a094'), ('pr-supervision', 'succeeded', '58a5b0d28c5e29a0398ae51fcd4c3996cd21a094')] [('supervise', 'succeeded', 1), ('supervise', 'unknown', 1), ('supervisor', 'succeeded', 1)] [('git_push', 'confirmed', 'refs/heads/kc/owner/repo/issue-1@58a5b0d28c5e29a0398ae51fcd4c3996cd21a094'), ('draft_pull_request_create', 'confirmed', 'https://github.com/owner/repo/pull/1')]
passes 6
end-moved d03552f30e9a3d47c4fc4731ac4f1b42e0a3ca5a
home [('delivery', 'needs_reconciliation', None), ('commit-stages', 'succeeded', '437fe605689d582e46fcbe0e60983bbf3639d876'), ('publication', 'succeeded', '58a5b0d28c5e29a0398ae51fcd4c3996cd21a094'), ('pr-supervision', 'succeeded', '58a5b0d28c5e29a0398ae51fcd4c3996cd21a094')] [('supervise', 'unknown', 1), ('supervisor', 'succeeded', 1)] [('git_push', 'confirmed', 'refs/heads/kc/owner/repo/issue-1@58a5b0d28c5e29a0398ae51fcd4c3996cd21a094'), ('draft_pull_request_create', 'confirmed', 'https://github.com/owner/repo/pull/1')]
passes 5
```
