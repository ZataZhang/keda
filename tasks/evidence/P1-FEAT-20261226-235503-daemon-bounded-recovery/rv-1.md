# 从观察到一次本地检查

候选 2540ce05，Git tree caf4b30284543ce6a3718c8da4e74a9288fc5f5b。隔离 HOME 内通过真实交付入口产生 #42 取证失败，提交 c7b119b，使用本地 bare 远端。只有 gh 和模型进程是替身。

按仓库配置依次以 off、observe、safe 启动 `kc daemon --repo-id repo --interval 1`。外部进程持有真实监督文件锁，观察首轮后释放。观察日志持续显示 dispatched=false。临时移走 evidence.json，在 safe 模式轮询六轮，无执行槽使用、无额度回执。放回清单后仅一次 result=checked model_calls=0。重启六轮仍只有一次。独立 SQLite 会话按任务、操作、状态分组如下。

```text
42|daemon_evidence_allowance|confirmed|1
42|local_evidence_check|confirmed|1
```

恢复期 gh 调用中写入为零。没有再次调用实现器。后续独立验证与发布仍由原流程授权。演示 demo.mp4 为本地脱敏运行日志回放，带真实 SQLite 回读。未验证生产 GitHub。
