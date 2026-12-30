# 人审导航

[对照页](human-review-checklist.html) · [同号与放行](rv-1.md) · [权限恢复](rv-2.md) · [三仓回边与限流](rv-3.md)

CLI 与编辑器复用 marker。核心评估按授权表和稳定仓库节点核实来源，等待、领取、恢复与发布复查同一契约。Console 读本机授权投影。未新增服务、数据库表或自动合并权限。生产 Console 由 kc console 启动，真实 Chrome 操作，工单托管和执行器是隔离替身。项目原型提供布局参考，局部关系以 PRD 为准，右图显示实际任务名。窄屏需滚动列表。读回用例记录次数与时间，未测生产增量时延、真实跨机权限或高并发吞吐，不据此估算节省比例。

`just test` 527 项，专项 418 项，修正后二次 just test 111 项通过，前端 pnpm typecheck、pnpm build 与 mkdocs 严格构建成功。额外在本仓已关闭的公开任务只读核对 GitHub GraphQL 关联查询。清单命令复测本地断言。历史诊断文件保留作追溯。

| §7.4 设计目标 | Console 实拍 |
|---|---|
| 依赖图 · 两个 #17 指向订单导出，并列出可见后续 ![目标](../../../docs/prototypes/kc-workbench/assets/dependencies.png) | ![实拍](rv-1-board.png) |
| 键盘进入详情 · 两个 #17 指向订单导出，并列出可见后续 ![目标](../../../docs/prototypes/kc-workbench/assets/dependencies.png) | ![实拍](rv-1-detail.png) |
| 返回后切换列表 · 两个 #17 指向订单导出，并列出可见后续 ![目标](../../../docs/prototypes/kc-workbench/assets/dependencies.png) | ![实拍](rv-1-list.png) |
| 390px 窄屏列表 · 两个 #17 指向订单导出，并列出可见后续 ![目标](../../../docs/prototypes/kc-workbench/assets/dependencies.png) | ![实拍](rv-1-mobile.png) |
| 依赖图 · 只显示匿名等待及授权检查提示 ![目标](../../../docs/prototypes/kc-workbench/assets/dependencies.png) | ![实拍](rv-2-board.png) |
| 键盘进入详情 · 只显示匿名等待及授权检查提示 ![目标](../../../docs/prototypes/kc-workbench/assets/dependencies.png) | ![实拍](rv-2-detail.png) |
| 返回后切换列表 · 只显示匿名等待及授权检查提示 ![目标](../../../docs/prototypes/kc-workbench/assets/dependencies.png) | ![实拍](rv-2-list.png) |
| 390px 窄屏列表 · 只显示匿名等待及授权检查提示 ![目标](../../../docs/prototypes/kc-workbench/assets/dependencies.png) | ![实拍](rv-2-mobile.png) |

## 最终复核

归档及报告收尾前的本地树 `2d1138816c763b0eaca1e88d3ba90124e421c5d1`。真实 CLI、daemon、Console、Chrome 和隔离 Git。三项证据回放，just test 527 项、专项 418 项，最后增量 just test 111 项，前端类型检查与构建、MkDocs 严格构建通过。 [独立复核](P0-FEAT-20261228-032712-cross-repository-dependencies.verifier-report.md)。
