# AI Agent Entry Guide

本文件是仓库的**跨工具 AI 入口适配层**，不是规范正文。
跨工具入口摘要见 `AGENTS.md`，统一规范源在 `docs/ai-standards/`，详细后端架构权威文档仍在 `docs/architecture/system-design.md`。

## Read Order

任何任务都先读：

1. `docs/ai-standards/index.md` — 规范地图与权威关系
2. **项目定位文件** — 先用 1–2 分钟确认当前项目是做什么的，再继续分析：
   - 首选 `README.md` / `README_CN.md`（如果有）
   - 次选 `pyproject.toml` 的 `name` / `description`
   - 辅助 `docs/getting-started/index.md` 或 `docs/architecture/system-design.md` 的 Introduction
   - 读完后用一句话在内部总结项目核心目标，再继续后续分析

然后根据任务类型按需补读下表对应的页面，**不要无差别地一次性读完所有标准页**。

## When To Read Which Standard

| 标准页 | 何时必须读 | 何时可以跳过 |
|---|---|---|
| `docs/ai-standards/index.md` | 任何任务开始时 | 永远不跳过 |
| [共享 Checks](docs/ai-standards/checks/index.md)、[Keda Checks](docs/checks/index.md) | 实现或审查变更时先看索引，按风险选条目，交付前核对证据。修复后按索引自动回传可共享的通用检查，汇报同步结果 | 纯问答、无行为描述变化的排版 |
| `docs/ai-standards/prototyping.md` | 创建或修改 UI 原型、视觉概念图、图片状态、交互草图或 Prototype Hub 条目 | 只查看已有原型且不改原型资产或说明时 |
| `docs/ai-standards/architecture.md` | 新增/修改 `src/backend/` 下的模块、调整跨层依赖、新增 engine 或 infrastructure 实现、新增对外 HTTP/CLI 入口 | 只改 `frontend-admin/`、文档、测试、构建脚本时 |
| `docs/architecture/system-design.md` | 开始**任何**新的后端功能、新增四层之间的契约、改动 composition root、新增独立服务边界 | 已经只是小范围 bugfix 或参数调整，不动层间契约时 |
| `docs/ai-standards/code-reuse.md` | **任何**新增或修改代码前；考虑提取 helper、判断是否复制粘贴、函数参数 ≥4 个、文件接近 500 行、运行 `just lint --reuse` 之前；交付前必须完成其中的 **AI 编码自检清单** | 纯文档排版或纯配置改动且无任何代码逻辑变更 |
| `docs/ai-standards/naming.md` | 新增 Python 变量、函数、类、模块；命名风格不确定时 | `tests/playwright-e2e/` 内的 TypeScript 改动 |
| `docs/ai-standards/comments-docstrings.md` | 新增/修改公共 Python API；写模块/类/函数 docstring；做文件 I/O 涉及编码问题 | 仅改私有实现细节且不涉及公共 docstring 时 |
| `docs/ai-standards/documentation.md` | 改动公共函数签名、配置项、业务流程；新增长期文档页；更新 `mkdocs.yml` 导航 | 纯内部重构且无对外行为或文档变化 |
| `docs/ai-standards/frontend-design.md` | 新增或修改前端界面的布局、视觉、主题、组件或交互；制作需贴合产品的原型 | 不涉及界面的后端、文档或构建改动 |
| `docs/ai-standards/testing.md` | 准备验证策略；改动 API/CLI/前端流程/后台任务/持久化/启动或部署；写 PRD 的 Realistic Validation Plan | 仅改注释或纯文档排版 |
| `docs/ai-standards/tooling.md` | 选择运行命令；改 `justfile` / `pre-commit` / `mkdocs` / Docker 配置；处理 PRD 归档流程；处理 lint flag 或重复检测 hooks；撰写提交信息 | 在已熟悉常用 `just` 命令、且本次不动工具链配置时 |
| `docs/ai-standards/alembic.md` | 新增、重命名或修改 Alembic migration；检查迁移链或 `down_revision` | 不涉及 `alembic/versions/` 时 |
| `docs/ai-standards/time-display.md` | 新增或改动任何时间展示 / 时间戳输出：Web 时间标签、CLI 人读输出、日志行前缀、`*_at` 字段序列化 | 纯文档排版且不动时间显示与序列化时 |

`tests/playwright-e2e/` 是独立 TypeScript/Node 包，遵循该目录自己的 `README.md`，不强制套用 Python 规范。

## Critical Summary

- **接到任何任务后，先确认项目定位，再分析具体问题。** 禁止直接跳进报错堆栈或某个文件；必须先能用自己的话一句话说出“这个仓库是做什么的”，并判断用户问题属于项目的哪一层/哪个模块。
- 当用户提到“当前项目”“这个仓库”“keda”“本项目”时，必须重新读取项目定位文件，不要依赖历史会话中的假设。
- 需要分支的任务，若当前目录未明确分配给本任务作为独立 Git worktree，则先创建独立 worktree，再修改、验证和提交。优先使用仓库提供的 `just worktree`，仓库未提供该命令时用 `git worktree add`。原地切换分支或更新原目录当前检出的分支须经用户明确授权。详见 [并行会话的 Worktree 隔离](docs/ai-standards/tooling.md#并行会话的-worktree-隔离)。
- 每次需求、方案与任务规划讨论默认评估 ROI，考虑当前收益、实施及维护成本和更低成本的替代方案，优先推荐最小有效方案；不强行量化，可选改进说明触发条件。详见 `docs/ai-standards/index.md` 的「讨论与规划的 ROI 原则」。
- 项目以 AI Agent 理解并执行指令为核心；不为追求 100% 规范遵守率而逐条增加程序校验或硬门禁。指令执行偏差先修正执行结果、指令与上下文，不默认转成校验器开发；详见 `docs/ai-standards/index.md` 的「Agent 指令与程序边界」。
- 后端必须遵守四层依赖方向：
  `src/backend/api/ -> src/backend/core/ -> src/backend/engines/ -> src/backend/infrastructure/`
  （`api/` 只可导入 `core/`，不得直接导入 `engines/` 或 `infrastructure/`；
  `core/` 的装配 facade 可静态依赖 `engines/`、`infrastructure/`，不得用 `importlib` 规避检查；
  与 `docs/ai-standards/architecture.md`、`docs/architecture/system-design.md` 一致）
- Python 项目优先使用 `uv` 和 `just`
- 修改 CLI、Console、桌面 App 或安装流程时，先核对[平台支持范围](docs/getting-started/installation.md#windows)和[桌面端指南](docs/guides/desktop-companion.md)，保留 macOS 和 Windows 已支持的行为。新增平台专用功能或开发脚本时，在对应文档中标明适用平台。
- 需要本地验证的普通代码交付或提交场景，默认直接运行 `just test`，无需询问用户（本地核心档，目标 <30 秒）；无需为普通交付在本机运行 `just test all`。全量交给 CI：PR 上跑轻量档（改动无法映射到测试时自动跑全量），合入 main 后跑全量；只有用户明确要求或排查全量相关问题时，才本地运行 `just test all`。详见 `docs/ai-standards/testing.md`
- 新增 Alembic migration **必须**通过 `just new-migration <slug>`（或其底层 `scripts/shared/alembic/new_migration.sh`）生成；禁止手工创建、命名或伪造秒级时间戳。生成后再仅用补丁填写 `upgrade()` / `downgrade()`，并执行 `uv run alembic heads` 确认唯一 head。
- 公共 Python API 使用 Google Style Docstrings；后端启用 Ruff `D100`–`D107`/`D419` 强制检查
- 内部注释、docstring、JSDoc/TSDoc 统一使用中文（专有名词除外）
- 前端启用 `eslint-plugin-jsdoc` 强制公共函数/类/方法写 JSDoc/TSDoc（当前 warn，逐步升级 error）
- Python 文本文件 I/O 必须显式写 `encoding="utf-8"`
- 变量命名必须具有来源、类型或状态语义，避免 `data`、`item`、`res`
- 新增或修改代码前先搜索现有实现；禁止复制粘贴后微调，参数超过 4 个时收敛到对象
- 除非用户明确要求，否则不要自动执行 `git add`、`git commit`、`git push` 等 Git 变更操作
- 完成分支任务或工作收尾时检查并及时清理已合并或过期且无待保留工作的本地分支及 worktree；KedaCode 管理的 `issue-*` 分支必须遵循 `kc worktree cleanup` 的关闭、远端删除、干净状态和合并条件，不要删除活动分支或 WIP checkpoint。详见 `docs/ai-standards/tooling.md` 的「本地分支与 Worktree 清理」
- 发布（改版本号、打 `v*` tag、发布 draft Release、上传 PyPI）前必须先读 `docs/guides/release-process.md`。PyPI 版本号一经上传永久占用、不能重用：推送 tag 只会生成 draft Release，**把 draft 正式发布（触发 PyPI 上传与 Homebrew tap 更新）必须有用户明确同意**，不得顺手执行
- 提交信息统一用英文并遵循 Conventional Commits（`type(scope): subject`，标题 ≤ 72 字符，正文解释 why），详见 `docs/ai-standards/tooling.md` 的 Commit Messages 小节
- 单代码文件非空行不超过 1000 行；`just lint` 会对此发出警告
- 随手想法先落 `tasks/inbox/`：只在**想法边界**捕获（用户明确要求，或话题收敛到可开 PRD 的状态），条目 = 用户原话逐字**引用** + 标注为 `AI 派生` 的背景块，**只追加**到 `tasks/inbox/ideas.md`（禁止改写已有条目）；AI 维护 `tasks/inbox/summary.md` 做总结；想法成熟后用 PRD 流程升级到 `tasks/pending/`。详见 `docs/guides/idea-inbox.md`
- 自动验证与自动修复应在请求人工审阅前完成；人工明确接受、合并、关闭或接管后，按其决定收尾，不因旧失败、标签或证据空缺重新启动验证；新改动、具体缺陷或用户明确要求才触发相关验证。详见 `docs/ai-standards/testing.md` 的「自动验证与人工介入的边界」。
- PRD 正常交付时生成验证计划、收集证据；独立 verifier `PASS` 后勾选有证据的非人工项、完成 Final Reconciliation 并归档。验证确实受阻时允许**阻塞归档**：保留执行侧空框，横幅写 `⏸️ 验证阻塞`，并在 Final Reconciliation 填非空 `Validation blocker` 与 `Validation follow-up`；不得代勾、改写 `[~]` 或称为待人工验收。**归档只代表代码落地**，不等于验证或人工验收完成。阻塞项补验后回到正常 `🧍 待人工验收 / ✅ 已验收` 路径；人工验收若发现 PRD 自身 oracle/范围未达成则重开，需求变化则新开关联 PRD
- PRD 必须包含 Realistic Validation Plan，验收清单需覆盖最高可行保真度的真实入口验证，或说明无可执行行为变更
- 前端截图必须标注验证层级；临时预览页、直接渲染组件或手工注入状态仅属于 `component preview`，不得称为真实验证。涉及 Dialog、Portal、父级布局或用户流程时，验收证据必须保留对应生产边界；无法走真实入口时必须披露限制
- 变更代码时同步更新 `docs/` 与 `mkdocs.yml`
- 改动 `kc` CLI 表面（新增/改名子命令、旗标、退出码或机器可读输出）时，必须同步随包 `kedacode-operator` skill（`src/backend/engines/agent_runner/templates/skills/kedacode-operator/SKILL.md`）与 `docs/`，避免 agent 侧知识漂移；详见 `docs/ai-standards/tooling.md` 的 CLI Surface And Packaged Skill Sync
- 时间显示统一约定：**机器输出（DB/API JSON/CLI JSON）保持 UTC 带偏移，人读展示按浏览器或执行机器本地时区**；无时区的墙钟标签与 `[HH:MM:SS]` 日志前缀原样展示、不猜测换算，详见 `docs/ai-standards/time-display.md`
- 守卫测试（`tests/guards/`，文件头标注"守卫测试（guard test）"）失败时，修复触发它的源代码或配置，不要修改守卫测试本身让测试通过；仅当约定本身变更时才改守卫测试，并同步更新对应文档。修改 `tests/guards/**` 需 `GUARD_UPDATE_ACK=1 git commit`
- 新增给密钥类的配置变量（如 `api_key_env`、密钥别名、provider 注册信息）应放到 `config.toml`，实际密钥值仍由 `.env/.env.local` 注入；默认 env 未填写时，配置加载仍须正常完成
- `.env.example` 中非密钥类变量应保持 `# KEY=默认值` 的注释状态，仅作为示例；密钥类变量（含 API key、密码、token，以及可能携带凭据的连接字符串如 `DATABASE_URL`、`REDIS_URL`）保留未注释的空值（如 `OPENAI_API_KEY=`），确保变量名可见且不会误用默认值
- `tests/playwright-e2e/` 是独立 TypeScript/Node 包，使用 `pnpm`，不强制套用 Python SSA 命名规范

## Self-Correction Prompt

在给出最终结论前，快速自检：

1. 我能用一句话说清楚这个仓库是做什么的吗？
2. 用户的问题属于项目的哪一层/哪个模块？
3. 我有没有因为某个报错、文件名或局部上下文而 prematurely dive，忽略了项目整体目标？
4. 如果用户没有明确指定路径，我是否先读了 `README.md` / `pyproject.toml` 来确认项目定位？

## Maintenance Rule

- 共享规范优先写入 `docs/ai-standards/`，不要把长篇规则重新复制回本文件
- 新增标准页时，同时在上方 **When To Read Which Standard** 表中加一行触发条件，保持入口可路由
