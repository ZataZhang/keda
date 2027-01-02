# 版本已变 · 采集记录

- 2027-01-02，桌面 Chrome，Playwright 从本地 [Prototype Hub](../../hub.html) 点击[任务中心原型](../decisions.html)。浅色，1440 × 900，设备像素比 1。
- 状态准备：重置，重新打开 atlas #380，选择维持原要求并预览，勾选模拟版本变化后提交。关闭热点，截图时临时添加 capture-product-only 隐藏原型工具。
- 层级为 interactive prototype。数据由 decisions.jsx 提供，页面通过构建复用真实组件，未连接后台。
- 若 decisions.html、decisions.jsx、decision-controls.jsx、离线适配器、build-decisions.mjs、assets/decisions.js 或 decisions.css、共享 prototype-chrome、AppShell、TaskWorkspace、RuntimeTaskList、TaskInspector 或全局样式影响画面，重新构建后采集。
