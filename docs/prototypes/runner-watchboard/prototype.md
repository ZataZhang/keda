# 值守看板异常诊断与恢复

[打开交互原型](index.html) · [返回原型目录](../hub.html)

本页是 **interactive prototype / component preview**，用五条示意任务说明“现在卡在哪里”和“上次执行结果”的区别。沿用值守看板和右侧详情，聚焦任务表格。侧栏仅说明页面位置。

## 任务中心 · 待我决定

[打开新版交互原型](decisions.html) · [返回 Prototype Hub](../hub.html)

新版沿用 Dashboard → 任务中心 → 值守看板。在原有表格、分栏切换旁增加“待我决定”。它只筛出需要人判断的任务，执行状态仍显示阻塞、失败或等待依赖。下面的单仓恢复示意保留原样。

1. 选择“待我决定”，从十条样例中找出三条需介入的任务。也可以通过状态列选择同一筛选。搜索仓库名区分两条同号任务。点击任务标题或行内空白，打开现有详情的“状态与操作”。原型工具可切换热点或重置演示。
2. 在 atlas #380 查看已试过的方案和仍未解决的问题。展开三个下游，选择推荐项、保留原要求或填写意见。先预览，可返回修改或按 Escape 取消。模拟提交后仅记录选择，当前任务仍阻塞，下游仍等待。关闭抽屉可见待决定数减少。
3. 重置，提交前勾选模拟版本变化。旧决定被拒绝，当前页面保留提示。切换分栏查看 atlas #802 选择审计来源。lumen #380 只说明所缺权限，不提供提权按钮。窄屏自动用抽屉。
4. 在普通浏览器用底部评审工具返回 Hub。zview 的独立预览只开放当前目录，在工具栏内查看操作说明。

| 画面 | 截图 | 采集记录 |
|---|---|---|
| 任务列表 | [目标图](assets/decisions.png) | [来源](assets/decisions.source.md) |
| 表格与决定抽屉 | [目标图](assets/decisions-preview.png) | [来源](assets/decisions-preview.source.md) |
| 记录选择 | [目标图](assets/decisions-result.png) | [来源](assets/decisions-result.source.md) |
| 版本已变 | [目标图](assets/decisions-stale.png) | [来源](assets/decisions-stale.source.md) |
| 分栏核对 | [目标图](assets/decisions-split.png) | [来源](assets/decisions-split.source.md) |
| 窄屏详情 | [目标图](assets/decisions-mobile.png) | [来源](assets/decisions-mobile.source.md) |

**实现与边界**　interactive prototype。使用 frontend-public 的 AppShell、AppSidebar、ConsolePage、TaskWorkspace、RuntimeTaskList、TaskInspector 和主题。与当前主线 ac785542 核对过，上述组件和工作树基线 809429f9 一致。构建时由 build-decisions.mjs 在内存中加入筛选、详情插槽及离线适配。JSX 和 CSS 驱动交互，截图只作对照。已安装 frontend-admin 及 frontend-public 依赖时，从本目录运行 `node build-decisions.mjs`。生成物可直接用浏览器打开。

批次和权限为示意，决定只保存在当前页面。未连接后台或 GitHub。同步、人工接管、合并、授权、无关导航和部分详情页签不在演示范围。未验证生产环境的持久化、并发和调度。正式实现须复验真实入口与无权、失效、超时和重复提交。

## 试一次混合恢复

1. 对比第 44 项的“阻塞”和“实现成功”。点击标题直达处置建议，点击行内其他区域查看详情。监督额度已用完，不能再执行。按 Escape 或点击关闭按钮返回。
2. 在全部任务中点击“预览恢复”。第 41、42 项可选，其他项显示不能一起执行的原因。默认不选中任何任务。
3. 勾选第 41、42 项，再勾选“演示确认前 #42 被他人接管”。确认后，第 41 项显示“已受理”，第 42 项显示“已被接管”。返回看板，两个任务都不能再次派发。不勾选接管演示时，两项都显示已受理。
4. 从底部原型工具重置。点击第 41 项标题可单独模拟取证。搜索和筛选限制预览范围。原型目录里点击名称或缩略图直接进入，点击其他区域可看说明。

![默认列表](assets/recovery.png)

![模拟确认结果](assets/result.png)

[列表截图来源](assets/recovery.source.md) · [结果截图来源](assets/result.source.md)

## 适用边界

参考生产入口 `/app/dashboard`、RuntimeTaskList、RuntimeTaskDetail 和既有看板原型。使用浏览器本地示意状态，刷新会还原。没有接入后端或 GitHub，没有执行代码、验证授权或测试真实接管。生产实现还须验证跨仓隔离、真实受理回执、刷新顺序、分栏、权限和持久化。原型中的接管开关只用于评审。

## 旧版顶部筛选演示

- 入口：[交互原型](index.html?legacy)；返回 [Prototype Hub](../hub.html)。
- 形式与验证层级：code-native 交互原型（component preview）。
- 预览图：[overview.png](assets/overview.png)；[采集记录](assets/overview.source.md)。
- 依据：`frontend-public/app/(app)/app/dashboard/page.tsx` 的值守看板、`RuntimeTaskList` 状态/来源筛选，以及 `RuntimeTaskDetail` 的右侧 Sheet。任务内容来自用户提供的真实页面截图；数量和错误摘要为评审用固定快照。
- 目标：将状态和来源筛选分别放入对应列标题，搜索放入任务列表标题区；保持任务列表与从右侧打开详情的既有交互。
- 演示：点击任务行打开右侧详情；点击关闭按钮、遮罩或按 Escape 返回列表；状态列、来源列的下拉筛选和标题区搜索可操作。当前示例中 Loop 数为 0，选择「仅 Loop」会显示空结果。顶部其他页签仅展示原型范围提示，证据按钮仅展示说明，不连接真实数据。
- 限制：本页不是生产入口，不验证真实同步、Issue/PR 外链、运行日志或后端行为。窄屏布局为本原型示意，生产页仍以真实实现为准。
- 后续实现：正式页面将阶段、上次结果、执行与时间、标签放在任务行的独立列中，并可通过「显示内容」隐藏这些列；本原型保留最初评审时的六列布局，作为设计过程记录。
