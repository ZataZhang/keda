# 进展、停滞和接管

2027-01-03，基线 fedcb6f5，代码 1698513b1d0ddf7813a65a8b8faa49dbd25538a8，树 412ea1ab49a71bb595fca954e528c3d9facc5980。隔离 macOS HOME，kc、Git 和 SQLite 使用真实进程，模型与托管端使用确定性替身。

三组使用相同配置，上限为 6 次恢复。第一组真实修改 entry.py 的 implemented 值，每次少一个失败，首次执行后五轮修复，最后提交前再验一次。第二组只改耗时，没有修复，三次检查后只读诊断一次并停止。第三组在第二次实现中由外部客户端添加 human/taken-over，日志确认已由人工接管，无第三次执行。跨执行器不重置预算另由 test_switch_keeps_used_rounds_and_new_evidence 在冻结图上验证。

```text
progress ['exit 0', 'calls 6 checks 7', 'drafts 1'] diagnoses 0
implemented=6
stalled ['exit 1', 'calls 4 checks 3', 'drafts 0'] diagnoses 1
takeover ['exit 1', 'calls 2 checks 1', 'drafts 0'] diagnoses 0
```

## 真实换人与冻结额度

独立运行 kc run，第一执行器用相同实现复跑后仍失败，诊断选择 switch。第二执行器切换到实现节点，诊断两次选择 continue。以下五列为候选、轮次、剩余额度、现场变化、失败集合减少。每个 Git 提交对应的实现版本和真实失败编号取自验证进程。即使有进展，额度用尽后也未继续派发。上文五轮修复走常规恢复预算，此组另测耗尽常规预算后的诊断。

```text
[('codex', 1, 2, None, False), ('claude', 2, 1, True, False), ('claude', 3, 0, True, True)]
85fd000fd72d1d37944649367926919812667c2e 1 [1, 2, 3, 4, 5]
85fd000fd72d1d37944649367926919812667c2e 1 [1, 2, 3, 4, 5]
3f5291ad80e30f8d4a4ef13dbc8e09c252a56848 2 [2, 3, 4, 5]
7095d7357e3abdfefe7fdecbbc9024b18ad33164 3 [3, 4, 5]
4ea300415e479ca3db2e944dca3a68ea50b6ebd5 4 [4, 5]
unmerged True
```

## 人工接管窗口的反例

第二轮复核后按同样的 takeover 场景增加写入前后快照。用本地 scripts/last.py takeover 观察全部文件的 SHA-256 和修改时间，含临时提交请求。两次 Git HEAD 均为 2bb50b0d8bb9e6b24cec35e65748332aa981a889，状态均为 README.md 修改、entry.py 未跟踪。所有文件内容相同。接管标记设置后，在途执行器原样重写了临时提交请求，最后写入时间发生变化。没有新的调用、提交、推送或 PR。严格的无写入断言失败，因此保留阻塞。

```text
change ['.agent-runner/commit-request.json']
sha256 before/after fb73575f950de643d2ace151e76f598e590ec9f2abd4fc923fcd3caa67cf0a2a
mtime_ns before 1798908664530455199
takeover cutoff_ns 1798908666596181000
mtime_ns after 1798908669449599914
exit 1
calls 2 checks 1
drafts 0
AssertionError
```
