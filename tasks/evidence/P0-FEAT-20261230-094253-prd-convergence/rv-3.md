# 最新失败摘要

基线 3214f917，2026-12-30 本地验证。变更代码与测试路径及内容的 SHA-256 为 `67c19ba9ca7641523d73db3ace901788c73c056abb6f404bc4f716314b23e518`。

```bash
PATH="$PWD/.venv/bin:$PATH" .venv/bin/python tests/support/workflow_delivery/goal_replay.py repeated
```

运行记录首行与本地 forge 失败评论均读到“最新入口仍缺验证”。分类为 verification_failed，保留 prd_delivery 阶段。

旧排查目标没有成为当前原因。测试 test_latest_group_survives_exhaustion 另核对看板评论解析及模拟凭据不外泄。

模型及代码托管服务使用隔离替身。以上为实施侧记录，独立验证和人审仍待完成。
