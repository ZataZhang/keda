# 来源记录

- 类型：手工可编辑 SVG 设计草图，非浏览器截图。
- 日期：2026-12-04。
- 画布：1440×1000；三个局部状态并排用于审阅信息结构，生产端逐状态显示。
- 真实代码依据：`frontend-public/components/dashboard/console-loops-panel.tsx`、`runtime-task-detail.tsx`、`frontend-public/lib/api/console.ts` 和现有 Sheet/Dialog 组件。
- 方式：在 SVG 中绘制拟议详情内容；所有样例数据均为说明用，不连接 API。
- 验证层级：设计草图。已检查 XML/文件链接，浏览器视觉检查未完成，不构成 component preview 或 E2E。
- 可维护源：target.svg；图内文字和坐标均可编辑。
- 失效条件：PRD 的交付状态、自动使用、更正/删除语义或对应生产组件发生变化时重审。

2026-12-04 修订：目标方案明确独立学习 worker，Runner 自动保存事实，执行 Agent 仅按需记笔记；草图新增 worker 状态文字，仍未连接真实 API 或完成浏览器检查。
