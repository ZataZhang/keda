# 人审导航

[按轮次打开对照](human-review-checklist.html) · [分栏](rv-1.md) · [偏好](rv-2.md) · [无法判定](rv-3.md) · [模式](rv-4.md)

生产 kc run → verifier 范围 → 本机授权采集和独立看图 → 既有返工与发布。未增加新的调度器。默认关闭。真实 Chrome 在隔离订单应用运行。设计与实际均为合成数据，非客户图片。每轮 JSON 保留版本、读取回执、模型、环境摘要和候选。新进程按摘要复读图像和报告并调用生产评论构建器，见 rv-1-render.txt。GitHub 外部传输与无关执行器为替身，未验证真实托管端上传、计费或任意模型的准确率。历史 HTTP 410 和早期模型超时为环境故障，保留旧 txt 供追溯，本轮使用隔离工单。

`just test` 310 通过，视觉及 verifier 等专项 430 通过，`uv run mkdocs build --strict` 成功。回归命令不重新调用付费模型。

| 场景 | 获批设计 | Chrome 实际页面 |
|---|---|---|
| swap 第 1 轮 | ![reference](rv-1-swap-1-reference.png) | ![actual](rv-1-swap-1-actual.png) |
| swap 第 2 轮 | ![reference](rv-1-swap-2-reference.png) | ![actual](rv-1-swap-2-actual.png) |
| twice 第 1 轮 | ![reference](rv-1-twice-1-reference.png) | ![actual](rv-1-twice-1-actual.png) |
| twice 第 2 轮 | ![reference](rv-1-twice-2-reference.png) | ![actual](rv-1-twice-2-actual.png) |
| copy 第 1 轮 | ![reference](rv-2-copy-1-reference.png) | ![actual](rv-2-copy-1-actual.png) |
| dialog 第 1 轮 | ![reference](rv-3-dialog-1-reference.png) | ![actual](rv-3-dialog-1-actual.png) |
| report 第 1 轮 | ![reference](rv-4-report-1-reference.png) | ![actual](rv-4-report-1-actual.png) |

## 最终复核

归档及报告收尾前的本地树 `b3ee913c379c19b6f3630a4ff809e5a2396c1b5e`。真实 KC 与 Chrome、隔离 Git 和独立看图模型。9 个隔离场景，14 张图像回执，证据回放 4/4。just test 310 项，专项 430 项，补测无原型后适配器 12 项及 just test 102 项通过。MkDocs 严格构建通过。 [独立复核](P0-FEAT-20261227-211045-visual-design-review.verifier-report.md)。
