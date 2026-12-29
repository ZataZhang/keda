# 上游就绪和人工接管

2540ce05，tree caf4b30284543ce6a3718c8da4e74a9288fc5f5b。两个真实 Git 工作树分别产生 #42 和 #43 的取证失败，共同依赖 #99。运行 kc daemon --repo-id repo --interval 1。gh 进程替身在两轮四次上游读取中返回 open，第四次为 #43 写入 human/taken-over，第三轮起返回 closed。模型进程也使用替身。

前两轮两项均 dispatched=false。第三轮只有 #42 获得槽位并 result=checked。独立 SQLite 读取只有 #42 的 daemon_evidence_allowance 和 local_evidence_check 各一条 confirmed，#43 零条。恢复期间没有远端写入。固定回放 identical 重复失败停止，delayed 在预期提交停止，takeover 失权停止，候选与基线检查次数相同。
