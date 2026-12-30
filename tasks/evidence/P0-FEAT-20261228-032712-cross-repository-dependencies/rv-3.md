# rv-3 环路拒绝、未知状态不占槽及旧任务兼容

三仓循环编辑拒绝。限流时定向运行和 daemon 没有执行器调用，单仓任务在独立隔离配置中进入执行。

[脱敏结果](rv-3-probe.txt) · [对照页](human-review-checklist.html)

隔离环境执行的命令如下。

```bash
kc issue create tasks/pending/sample.md --repo-id beta --no-ready --no-publish-prd --json
kc daemon run --repo-id beta --interval 2 --no-autopilot --agent codex
kc run --repo-id beta --issue 24
kc issue dependencies set 24 --repo-id beta --depends-on-delivery https://github.com/org/alpha/issues/17 --json
```

真实 KC、Git、Chrome 和 Console。托管 API 使用隔离传输，执行器在入口计数后停止。外部服务未被修改。
