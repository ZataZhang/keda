# rv-1 同号跨仓 merged/accepted 放行及一次启动

公开上游同号分离。仅关闭、未验收、旧版本确认、撤销均未启动。两条边满足后定向运行与 daemon 竞争，共启动一次。

[脱敏结果](rv-1-probe.txt) · [对照页](human-review-checklist.html)

隔离环境执行的命令如下。

```bash
kc issue create tasks/pending/sample.md --repo-id beta --no-ready --no-publish-prd --json
kc daemon run --repo-id beta --interval 2 --no-autopilot --agent codex
kc run --repo-id beta --issue 24
```

真实 KC、Git、Chrome 和 Console。托管 API 使用隔离传输，执行器在入口计数后停止。外部服务未被修改。
