# rv-1 · 同一提交取证步骤失败

**状态：验证阻塞。** 本次只实际观察到缺少样本时的拒绝与旧计划冲突，尚未生成只取证失败的真实交付链样本，不能证明“只启动一次取证、保留检查和草稿、独立验证待完成”。

命令：`uv run kc recover --issue 42 --diagnose --json`

```json
{
  "repo_id": "keda",
  "issue_number": 42,
  "current_state": "unknown",
  "reason": "未找到持久化工作流记录",
  "action": "request_human",
  "owner": "unknown",
  "safe": false,
  "history": [],
  "plan_id": "unknown"
}
```

负例命令：`uv run kc recover --issue 42 --apply-plan stale-plan --json`

```json
{
  "error": "conflict",
  "message": "Recovery facts changed since preview; request a new diagnosis.",
  "retryable": false,
  "exit_code": 5
}
```

该负例验证计划事实不匹配会被拒绝；它不是取证幂等验收。预期的失败注入（撤销取证输入证明后旧计划仍派发）未执行，因为当前没有隔离的真实工作流样本。rv-1 尚无绿态证据。
