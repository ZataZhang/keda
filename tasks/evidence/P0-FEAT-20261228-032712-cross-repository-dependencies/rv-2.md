# rv-2 受限来源隐私、缺绑定等待与恢复核实

受限上游只保留不透明别名。拒绝读取时等待，恢复且验收有效后启动一次。移除绑定时不再返回原快照。

[脱敏结果](rv-2-probe.txt) · [对照页](human-review-checklist.html)

隔离环境执行的命令如下。

```bash
kc issue create tasks/pending/sample.md --repo-id beta --no-ready --no-publish-prd --json
kc daemon run --repo-id beta --interval 2 --no-autopilot --agent codex
kc run --repo-id beta --issue 24
```

真实 KC、Git、Chrome 和 Console。托管 API 使用隔离传输，执行器在入口计数后停止。外部服务未被修改。
