# RV-1 长日志中段断言

验证脚本在两段各 16,000 字符的输出之间打印以下内容，然后以 1 退出。接收进程两次均读到失败命令、退出码和下列原文。

```text
input 1: grok-4.7
input 2: '   '
rule: README.md section 2
AssertionError: expected grok-4.7, actual null
```

仅保留末尾 12,000 字符时上述差异消失。另读模拟 GitHub 的评论，未出现中段模型名。执行器按设计持续失败，CLI 耗尽预算后退出 1。覆盖摘要路径另由 `tests/test_workflow_node_state_handoff.py::test_verification_recovery_process_receives_current_excerpt` 以真实验证命令和子进程验证，未通过 CLI 人为改写摘要。

在隔离仓库执行 `kc run --repo-id demo --issue 1`，使用真实 Git、Runner 和验证脚本。本地 GitHub 夹具与接收提示词的子进程替代外部服务。检查的是失败信息传递，未测量模型修复率。

基于 `62320917` 的未提交工作树。按路径排序拼接变更的源码和测试文件，SHA-256 为 `d78effa68d440319654cc2662d75e0dd259fad958c62015aec101d69faa9d48b`。本地原始记录位于 `.agent-runner/rv/kc-rv-sample-2uq46a7z/` 下的 `received.jsonl`、`raw.log` 和 `forge-state.json`，未随文档发布。
