# rv-3 · 预览后接管与评论回执不明

**状态：验证阻塞。** 隔离配置中的 `demo` 仓库不存在；未写入真实 GitHub Issue、评论或认领。

命令：`KEDACODE_CONFIG=/tmp/keda-issue784-empty-config.toml uv run kc recover --repo-id demo --issue 42 --diagnose --json`

```json
{
  "error": "not_found",
  "message": "Repository 'demo' not found in config.",
  "suggestion": "kc registry list",
  "retryable": false,
  "exit_code": 3
}
```

负例要求预览后转移认领再确认旧计划，并在第二个场景让远端接受评论后丢弃回执。由于无隔离远端和受控响应边界，两项负例均未执行；没有评论 ID、派发次数或新进程回读证明零重复写入。rv-3 尚无绿态证据。
