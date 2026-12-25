# Agent Goal 暂停待回执目标图来源

- 2026-12-26 使用 Playwright 与 Chromium，浅色主题，1440 × 1000，设备像素比 1。
- 从 Hub 直开 Goal 原型，打开运行记录，点击“请求暂停”，在模拟回执到达前截取“暂停请求中”。关闭热点并仅在截图时隐藏评审 Dock。
- 复用 `../goal.js`、`../goal.css` 与共享 Console 外壳；验证层级为 `interactive prototype / component preview`，模拟回执，不证明生产时序。
- 共享外壳、主题、控制状态或相关交互变化时重新截取。
