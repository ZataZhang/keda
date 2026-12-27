# 人审导航 / Human Review Navigation

## 当前状态

Issue #798 的产品行为尚未实现。本地依赖回归通过不能代表跨仓依赖验收通过。当前 PRD 标记为 `⏸️ 验证阻塞`，所有验收项保留未勾选。

可复核入口：

- [验证计划](verification-plan.md)：交付依赖、三项 RV 状态及剩余真实验证顺序。
- [rv-1 URL 解析负控](rv-1-url-parser.txt)：可复制运行的命令确实以退出码 1 失败，证明当前解析器拒绝完整 GitHub Issue URL。
- [rv-2 隐私边界盘点](rv-2-privacy-surface.txt)：相关数据模型、评估器和 Console 投影路径，以及未执行的隔离负控。
- [rv-3 环路与未知状态盘点](rv-3-cycle-unknown.txt)：现有 97 个旧单仓依赖测试结果及其覆盖限制。

## 验收项结果

- rv-1：FAIL。无修复后正例，行为缺失。
- rv-2：INCONCLUSIVE。缺少产品路径与隔离环境结果。
- rv-3：INCONCLUSIVE。旧单仓测试通过；跨仓负控和正例均未执行。

没有真实 Console 截图或主演示录屏，因为依赖图跨仓功能尚未实现。不会以组件预览代替生产入口验证。
