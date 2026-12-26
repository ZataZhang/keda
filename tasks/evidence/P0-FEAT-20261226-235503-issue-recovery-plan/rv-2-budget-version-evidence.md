# rv-2 · 监督额度耗尽与新提交

**状态：验证阻塞。** 隔离配置中的 `demo` 仓库不存在；未查询或修改真实 Issue / 日常数据库。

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

负例要求先创建隔离监督样本、耗尽监督预算并追加新提交，然后申请旧 plan_id。当前没有样本，因此负例未执行；也没有证据可证明预算不重置、旧签字失效或没有修复费用。rv-2 尚无绿态证据。
