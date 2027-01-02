# 交付监督恢复证据

基线 fedcb6f5f0ef634025ef9d07b4bf89dbb323e69d，代码 76c556552d97b60d95171fa2fe9a547de2c35b15，树 0d76cb48cbf543836799aabe3bb90398c046d0b1。macOS，隔离 HOME 与真实 SQLite、Git bare、kc 进程。托管 HTTPS 和外部模型使用本地替身。

尚待真实托管端核对、独立复核、CI 和人审。未将模拟网络计为 GitHub 验收。当前合并回执恢复依赖审核队列仍能枚举原工单。

- FR-1 [不变和移动 head](rv-1.md)
- FR-2 [认领失效](rv-2.md)
- FR-3 [请求不重发](rv-3.md)

## 自动检查摘录

```text
........................................................................ [ 87%]
..........                                                               [100%]
82 passed in 19.02s
90 passed in 0.99s
INFO    -  Documentation built in 18.85 seconds
✅ 所有变更均为非代码文件，跳过 just test 检查。
✅ just lint --full flag valid: fix/kc-supervision-reconcile @ 76c55655
```

监督接续沿用父子锁及原工作流。合并意图在发送前持久化，读回采用同一操作的条件更新。指南及导航已更新，回退时切为 observe 并保留凭据以外的回执记录。无新增 CLI、数据库迁移或前端。
