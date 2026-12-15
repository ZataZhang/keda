# 前端设计规范

适用于 `frontend-public/`（Next.js App Router + Tailwind）与 `frontend-admin/` 的界面代码。  
`tests/playwright-e2e/` 是独立 TypeScript 包，不强制套用本页。

本页只写**已经在本仓库里生效的约定**，以及给新界面定口味时需要一致的那几件事。它不是  
设计系统文档，不重复 Tailwind 自身语义；新增视觉约定先改这里，再改代码。

## 总原则

1. **颜色永远伴随文字**：状态徽章、异常提示、外链胶囊都要有可读文案，颜色只做加速识别。  
   读屏与色觉障碍用户必须仅凭文字拿到同样信息（见 `components/dashboard/runtime-task-list.tsx`）。
2. **只扩展现有语义**：不引入新的状态色系，也不为「更好看」给同一语义换色。
3. **密集界面优先一致性**：看板、表格、列表页宁可牺牲留白，也不为单行元素发明新的圆角/字号。

## 颜色语义

中性骨架优先使用 `globals.css` 的语义 token：`background` / `foreground`、
`card` / `card-foreground`、`muted` / `muted-foreground`、`border` / `input`。
主操作、选中项和焦点统一使用 `primary` / `ring`（当前为紫色），不要给各页单独指定蓝色、
天空色或紫色主调。状态色与外链色保留独立语义，不跟随主色改色。
现存 `slate` 中性类可渐进迁移，新共享控件使用 token。语义色对照表：

| 语义          | Tailwind 家族            | 典型用途                            |
| ----------- | ---------------------- | ------------------------------- |
| 就绪 / 成功     | `emerald`              | `agent/ready`、通过校验              |
| 运行中         | `amber`                | `agent/running`、进行中的队列          |
| 评审 / 等待     | `blue`（评审）、`sky`（监督中）  | PR 审查、待人工处理                     |
| 失败 / 错误     | `red`                  | `agent/failed`、CI 红灯            |
| 阻塞 / 未知     | `slate`（400/500 边框与文字） | 依赖阻塞、状态未知                       |
| Issue 外链    | `sky`                  | 看板行右侧 `Issue #N`                |
| PR / 合并请求外链 | `violet`               | 看板行右侧 `PR #N`（沿用 GitHub 合并请求配色） |

徽章配色只在 `components/ui/badge.tsx` 的 `badgeVariantClasses` 里维护，页面不要手写状态色。

## 圆角阶梯

| 层级                          | token          | 用途                       |
| --------------------------- | -------------- | ------------------------ |
| 关闭按钮 / 贴边图标按钮               | `rounded-xs`   | Dialog、Sheet 右上角关闭       |
| 菜单项 / 列表项内小块                | `rounded-sm`   | Dropdown 选项、内联小块         |
| 按钮 / 输入框 / 徽章 / 下拉面板 / 外链胶囊 | `rounded-md`   | 默认层级，绝大多数元素              |
| 对话框                         | `rounded-lg`   | Dialog 容器                |
| 卡片                          | `rounded-xl`   | `components/ui/card.tsx` |
| 头像 / 状态圆点 / 纯装饰圆形           | `rounded-full` | 仅限真正的圆                   |

**胶囊类元素（可跳转 / 可复制的外链标签）用 `rounded-md`，不要用 `rounded-full`**：  
它和同一行的按钮、徽章并排，全圆角会让行高与视觉基线都显得突兀。

## 字号与行高

| 字号              | 用途                      |
| --------------- | ----------------------- |
| `text-xl`（20px） | 页面标题                    |
| `text-sm`（14px） | 正文、表格、按钮                |
| `text-xs`（12px） | 徽章、默认元信息                |
| `text-[11px]`   | 高密度元信息：看板行右侧外链、表格小字、时间列 |

`text-[11px]` 的元素必须显式写行高（`leading-4`），否则继承的 `line-height` 会随父级字号漂移，  
同一行的两个胶囊就会出现高度差。数值、时间、命令一律 `font-mono`。

## 间距节奏

- 页面内边距由 `AppShell` 唯一提供：`p-4 lg:p-6`；页面不要再嵌套 `container`、最大宽度或额外四周内边距。区块之间 `gap-4`。
- 卡片：`py-6` + 内容 `px-6`（来自 `Card` 组件，不要在外面重复内边距）。
- 列表行：密集行 `px-3 py-2`；行内元素 `gap-2`；按钮组 `gap-1`。
- 表格：单元格 `py-2 pr-3`，表头 `text-xs text-slate-500`。

## 管理终端页面骨架

`frontend-public` 的十个管理页面（含生命周期设置与 Nodes 能力目录）使用
`components/layout/console-page.tsx`：

- `ConsolePage`：纵向 `gap-4`，保持内容可收缩；Backlog 的工作区高度由页面自身约束。
- `ConsolePageHeader`：唯一 `h1`，20px / 600 / 28px 行高；说明 14px / 24px 行高。
  不为单页添加渐变 Hero、装饰标签或独立的大标题字号。
- `ConsoleToolbar`：筛选与操作 `gap-2`，窄屏允许换行。紧凑工具栏控件使用 32px（`Button size="sm"`、`Input` / `NativeSelect` 加 `h-8`），表单默认 36px。
- `ConsoleSectionTabs` 与 `consoleTabClassName`：区块导航的吸顶、边框、选中态和键盘焦点统一维护。
  Settings、生命周期设置与 Stats 复用；Stats 保留自己的锚点滚动与区块高亮逻辑。
- 卡片使用 `Card`，标题默认 14px / 600；原生下拉使用 `NativeSelect`。
  按钮、输入框、卡片、菜单和 Dialog / Sheet 的中性颜色从语义 token 获取。

这套骨架适用于管理终端，公开首页、登录页与独立 `frontend-admin` 不强制套用终端布局。

## 管理终端滚动布局

`frontend-public` 的 AppShell 在 `md` 及以上宽度限制为视口高度：左侧导航保持可见，
右侧主内容独立滚动；侧栏不被内容挤窄。窗口较矮时只滚动侧栏菜单，品牌、主题与收起按钮
仍留在侧栏顶部。`md` 以下继续使用顶部导航与文档滚动，避免挤占窄屏内容区域。

控制台使用工作台原型的中性色和紫色强调色。桌面侧栏展开宽 184px、图标栏宽 60px，图标栏以链接名称和悬停提示保留导航语义。

展开时侧栏品牌标记直接复用 `frontend-public/app/apple-icon.png` 中的正式 PNG 图标，不另绘制图形或套主色底；
旁边保留「KedaCode」文字，确保图标与品牌名称同时可见。

## 深色模式

优先使用会自动切换浅深主题的语义 token，无需再叠加 `dark:`。手写色值或状态色类时，
每个浅色类必须配一个 `dark:` 对偶，不允许只写一半：

| 浅色                     | 深色                                  |
| ---------------------- | ----------------------------------- |
| `bg-white`             | `dark:bg-slate-950`                 |
| `bg-<color>-50`        | `dark:bg-<color>-950/50`（带透明度，保持层次） |
| `text-<color>-700`     | `dark:text-<color>-300`             |
| `border-<color>-200`   | `dark:border-<color>-900`           |
| `hover:bg-<color>-100` | `dark:hover:bg-<color>-900/60`      |
| `text-slate-900`       | `dark:text-slate-50`                |
| `border-slate-200`     | `dark:border-slate-800`             |

## 交互约定

- **外链**：`target="_blank"` + `rel="noreferrer"`，点击走 `lib/open-external.ts` 的  
  `openExternalUrl`（桌面端要转给系统浏览器）；带修饰键（Cmd/Ctrl/Shift/Alt）的点击保留浏览器默认行为。
- **可复制**：复制按钮只写剪贴板，**不触发跳转**；成功后 1.5 秒内图标切成 `Check`，不弹 toast。  
  实现参考 `components/agent-runner/copyable-command.tsx` 与 `ExternalLinkPill`。
- **行内操作**：不要把 `<a>` / 次级 `<button>` 嵌进行级 `role=button`，否则会被降成整行一个按钮；  
  链接和操作要作为行容器的兄弟节点。
- **图标**：统一 `lucide-react`；与文字同行时 `size={11}`–`14` 并加 `aria-hidden`；  
  纯图标按钮必须同时有 `aria-label` 和 `title`。

## 不要做

- 不要用 AI 生成的界面截图当验证证据（截图必须是真实入口跑出来的，见 `docs/ai-standards/testing.md`）。
- 不要为单个页面新造状态色或圆角档位。
- 不要用颜色单独表达状态、异常或成败。
- 不要把外链胶囊做成全圆角，也不要给 `text-[11px]` 元素留空行高。

## 自检

改完界面后至少做一次真实入口观察，并量关键元素的计算样式（高度、颜色、边框）：

```bash
# 起前端，用 Playwright 读 computed style / bounding box 对比
just run frontend-public
```

看板这类同排元素，重点确认两侧胶囊高度一致（例如 `getBoundingClientRect().height` 相等）。
