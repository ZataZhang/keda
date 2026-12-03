# Agent Runner 值守看板顶部改版

- 入口：[交互原型](index.html)；返回 [Prototype Hub](../hub.html)。
- 形式与验证层级：code-native 交互原型（component preview）。
- 预览图：[overview.png](assets/overview.png)；[采集记录](assets/overview.source.md)。
- 依据：`frontend-public/app/(app)/app/dashboard/page.tsx` 的值守看板、`RuntimeTaskList` 状态/来源筛选，以及 `RuntimeTaskDetail` 的右侧 Sheet。任务内容来自用户提供的真实页面截图；数量和错误摘要为评审用固定快照。
- 目标：将状态和来源筛选分别放入对应列标题，搜索放入任务列表标题区；保持任务列表与从右侧打开详情的既有交互。
- 演示：点击任务行打开右侧详情；点击关闭按钮、遮罩或按 Escape 返回列表；状态列、来源列的下拉筛选和标题区搜索可操作。当前示例中 Loop 数为 0，选择「仅 Loop」会显示空结果。顶部其他页签仅展示原型范围提示，证据按钮仅展示说明，不连接真实数据。
- 限制：本页不是生产入口，不验证真实同步、Issue/PR 外链、运行日志或后端行为。窄屏布局为本原型示意，生产页仍以真实实现为准。
- 后续实现：正式页面将阶段、上次结果、执行与时间、标签放在任务行的独立列中，并可通过「显示内容」隐藏这些列；本原型保留最初评审时的六列布局，作为设计过程记录。
