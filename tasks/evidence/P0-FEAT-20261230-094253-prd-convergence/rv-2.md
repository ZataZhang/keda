# 进展、停滞和接管

2027-01-03，基线 fedcb6f5，代码 1698513b1d0ddf7813a65a8b8faa49dbd25538a8，树 412ea1ab49a71bb595fca954e528c3d9facc5980。隔离 macOS HOME，kc、Git 和 SQLite 使用真实进程，模型与托管端使用确定性替身。

三组使用相同配置，上限为 6 次恢复。第一组真实修改 entry.py 的 implemented 值，每次少一个失败，首次执行后五轮修复，最后提交前再验一次。第二组只改耗时，没有修复，三次检查后只读诊断一次并停止。第三组在第二次实现中由外部客户端添加 human/taken-over，日志确认已由人工接管，无第三次执行。跨执行器不重置预算另由 test_switch_keeps_used_rounds_and_new_evidence 在冻结图上验证。

```text
progress ['exit 0', 'calls 6 checks 7', 'drafts 1'] diagnoses 0
implemented=6
stalled ['exit 1', 'calls 4 checks 3', 'drafts 0'] diagnoses 1
takeover ['exit 1', 'calls 2 checks 1', 'drafts 0'] diagnoses 0
```
