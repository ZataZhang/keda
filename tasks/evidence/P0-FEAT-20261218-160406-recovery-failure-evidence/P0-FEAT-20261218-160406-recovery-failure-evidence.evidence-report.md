# 独立复核材料

2027-01-03，基线 fedcb6f5，代码 63b5b4627f12a941a128ec20ececc657f1be3f37，树 2863ceb41d534153bc7e22ffcceebbeb050384cc。macOS 隔离 HOME，真实 Git、SQLite、kc 和验证子进程。仅托管网络与外部模型使用确定性替身。

- FR-1 对照 [rv-1](rv-1.md)，长输出与无格式失败。故障组只取尾部不能找到输入。
- FR-2 对照 [rv-2](rv-2.md)，检查超时、伪指令、截断边界。公开工单没有增加返工专用内容。
- FR-3 对照 [rv-3](rv-3.md)，实收请求只携带相符版本和脱敏的操作建议。当前失败摘录仅在执行链内存中传递。提交变化时重新取证，诊断决定和既有候选权限仍由原流程处理。

无前置依赖，无新服务。指南和导航已同步。自动核对范围不包括人工接受、独立结论及远端 CI。原始脚本和记录保留在本机，仅提交脱敏摘录。

```text
........................................................................ [ 65%]
......................................                                   [100%]
110 passed in 9.03s
174 passed in 2.84s
✅ just lint --full flag valid: fix/kc-evidence-context @ 63b5b462; skipping lint.
90 passed in 0.46s
INFO    -  Documentation built in 8.96 seconds
✅ just lint --full flag valid: fix/kc-evidence-context @ 63b5b462
```

## 新进程读回与代码一致性

三个验证脚本均在同一代码树运行。补验提交只变更 tasks/evidence 下的报告。以下为只读结果与实现 Git 对象。

```text
fearly configured command equals received: yes; same cwd: yes; checks: 2
{'caller': 'invoke_commit_recovery', 'override': True, 'prior_size': 4000, 'prior_has_assertion': False, 'summary_has_assertion': True, 'heading': 'Verification before staging failed.'}
flater configured command equals received: yes; same cwd: yes; checks: 2
{'caller': 'invoke_commit_recovery', 'override': True, 'prior_size': 4000, 'prior_has_assertion': False, 'summary_has_assertion': True, 'heading': 'Verification after runner staged changes with git add -A failed.'}
timeoutfinal configured command equals received: yes; same cwd: yes; checks: 2
fswitch3 configured command equals received: yes; same cwd: yes; checks: 3
same head, README.md pending, repeated verification x2, actual null; removal controls rejected: 6
implementation delta: empty
183a07452906c97bb0cac901ba1dadd0aac0c630
183a07452906c97bb0cac901ba1dadd0aac0c630
1186dac69ad4ef91318a188187eabea959a50fe3
1186dac69ad4ef91318a188187eabea959a50fe3
```

## 独立复核状态

第二轮 REJECT。两次命令行观察都是 invoke_commit_recovery 的当轮覆盖摘要，暂存前后不等于默认和覆盖路径。独立复核要求分别证明两条路径。保留阻塞，未归档，未代签。详见同目录 verifier-report.md。
