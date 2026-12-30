# Agent Goal 配置目标图来源

- 2026-12-26 使用 Playwright 与 Chromium，浅色主题，1440 × 1000，设备像素比 1。
- 在 [Hub](../../hub.html) 直开 [Goal 原型](../index.html#goal)，保持默认的 Codex 自动托管预览和版本 12。关闭热点并仅在截图时隐藏评审 Dock。
- 复用 `../../assets/console-page-shell.html` 及其字体与样式，挂载逻辑见 `../page-shell.js`、`../prototype.js`、`../goal.js` 和 `../goal.css`。
- 验证层级为 `interactive prototype / component preview`。目标入口为 `/app/workflows/`，画面用模拟数据，无真实写入。共享外壳、主题或相关交互变化时重新截取。
