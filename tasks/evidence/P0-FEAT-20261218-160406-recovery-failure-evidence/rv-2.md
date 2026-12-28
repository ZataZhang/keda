# RV-2 超时与凭据边界

验证脚本返回 1 并输出超时文本、合成令牌和创建文件的伪指令。两次返工均带命令、超时、预期未知提示和非可信输出标记。独立读回全部请求，未发现合成令牌，未创建哨兵文件。CLI 耗尽预算后退出 1。

这是超时文本的传递测试，未让实际命令挂起。接收进程只记录输入，不能证明任意模型都会抵抗提示注入。凭据跨截断边界与无法解析的首尾回退另由 `tests/test_agent_runner_feedback.py::test_recovery_redacts_before_selection_and_preserves_unknown_output` 覆盖。

在隔离仓库执行 `kc run --repo-id demo --issue 1`，使用真实 Git、Runner 和验证脚本。本地 GitHub 夹具与接收提示词的子进程替代外部服务。检查的是失败信息传递，未测量模型修复率。

基于 `62320917` 的未提交工作树。按路径排序拼接变更的源码和测试文件，SHA-256 为 `d2d337d6f9494f5e38446d31ee70e47b1d72e5210743e2738697cfe4bf21865c`。本地原始记录位于 `.agent-runner/rv/kc-rv-latency-0r4chs3v/` 下的 `received.jsonl`、`raw.log` 和 `forge-state.json`，未随文档发布。
