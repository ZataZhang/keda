# rv-1 · 候选隔离与四种消费者实际加载

验证层级：真实入口 e2e（`kc run`、`kc daemon run` 真实子进程 + 真实 Git 远端 + 离线 wheel/npm 构建 + 回环服务）。

替身边界：托管传输以隔离 `gh` 程序替代（后端为本地 JSON 状态并记录每次请求），编程 Agent 以本机探针脚本替代；Python/npm/CLI/HTTP 消费均由真实解释器与 Node 执行，并核对实际解析路径与制品摘要。

- 负控（隔离环境缺候选包、系统存在同名旧版 G）：`RED_CONFIRMED (未回落 G，候选交付未放行)`
- 正例（任务 24 并发读 A、任务 26 并发读 B、全局对照仍为 G）：`GREEN_CONFIRMED`
- 交付资格：候选阶段 `recheck_publication` 是否均拒绝 `True`，下游 PR 数 `0`
- 临时资源清理后：自有服务/目录是否释放 `[{'cleanup': {'stopped_services': 1, 'removed_run_dirs': 1}, 'env_after': {}}, {'cleanup': {'stopped_services': 1, 'removed_run_dirs': 1}, 'env_after': {}}]`，未提交文件是否保留 `True`

原始记录：[rv-1-consumers.txt](rv-1-consumers.txt) · [rv-1-probe.json](rv-1-probe.json)
