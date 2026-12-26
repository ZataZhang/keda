# rv-3 · 预览后接管与评论回执不明

**状态：验证阻塞。** 当前只运行了既有 live-claim 单元测试；未通过 `kc recover` 真实入口模拟预览后接管，也未运行评论保存后丢回执的隔离 forge 场景。

已执行命令：

```bash
uv run pytest --no-testmon -q tests/test_delivery_continuation.py::test_live_claim_blocks_recovery
```

结果：`1 passed`，原始输出见 `rv-3-live-claim-test.txt`。它证明既有续跑路径会挡住活跃认领，但不证明确认计划时会重新核验接管状态，也不证明未知远端评论结果会对账而不重发。

负向控制尚未执行。完整复验需要隔离 forge、独立 HOME/SQLite 和真实 `kc recover` CLI：先转移认领再应用旧计划；另让评论落到 forge 后丢弃响应，使用新进程回读评论 ID、执行次数和认领记录。没有触碰真实 GitHub。
