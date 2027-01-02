# Tooling Standards

## Preferred Tools

### Python

- 包管理：`uv`
- 任务入口：`just`
- 文档：`mkdocs`

优先顺序：

- 用 `uv` 代替 `pip` / `conda`
- 用 `just` 代替手工记忆零散命令

## Common Commands

| Command | Purpose |
|---|---|
| `just sync` | 同步开发依赖 |
| `just run` | 运行主应用（后端 + 管理终端前端）；管理平台前端（admin）默认不启动，需要时用 `just run frontend`；若前端 `node_modules` 缺失会自动运行 `pnpm install` |
| `just run backend_port=8010 frontend_admin_port=13173 frontend_public_port=3001` | 使用指定端口运行主应用，并保存为当前 Git worktree 的默认端口 |
| `just run frontend-public` | 只启动管理终端前端（Next.js，端口读取当前 run-state） |
| `just frontend-public dev` | 委托 `just run frontend-public`，读取当前 run-state 端口 |
| `just console-sync` | 重新构建 frontend-public 静态导出并同步到 `src/backend/api/static/console/`，让 `kc console`（8313）面板立即用上新构建；**仅前端改动**硬刷新浏览器即可、无需重启进程。若本次还改了后端路由/接口，静态前端是按请求读盘的、会立刻变新，但 FastAPI 路由在进程启动时就已固定——必须重启 `kc console`，否则新端点返回 404 而旧界面已被替换。 |
| `just down` | 按当前 Git worktree 保存的端口停止本地开发服务 |
| `just copy <new-dir>` | 派生新项目；随机分配三个互不重叠的端口避免多副本端口冲突，并根据新项目名自动生成独立 PostgreSQL 数据库 |
| `just worktree <branch>` | 仅能从 Git primary worktree 创建；自动分配端口；`.env.local` 声明了 PostgreSQL/MySQL `DATABASE_URL` 时创建专用空库并执行迁移（否则跳过），开发与 E2E 共用该 Worktree 的数据库；CI/AI/非交互环境默认跳过子 shell（也可显式传 `enter_shell=false`） |
| `just worktree -o <worktree-name>` | 打开已有 worktree；名称接受分支全名、分支最后一段、PRD slug、PRD 文件名（可带 `.md`）与 `tasks/pending/....md` 路径，歧义时报错列候选、未命中时列可用 worktree |
| `just test-core` | 迭代时跑快速回归，不写通过标记 |
| `just test` | 本地交付时运行 lint、核心名单和本次改动的测试文件，完整增量由 CI 执行 |
| `just view [路径]` | 打开本机只读文件与改动查看器；可查看改动、暂存文件或交给系统默认应用打开，详见[查看器指南](../guides/file-viewer.md) |
| `just bench-test` | 验证 warm / after-edit 场景的 `just test` 是否满足 30 秒预算 |
| `uv run mkdocs build` | 验证文档站点 |
| `just docs-serve` | 本地预览文档 |
| `just ai check <file> [claude\|kimi]` | 用 AI 审查单个文件；使用 kimi 时会自动恢复当前工作目录的上一个会话，方便追问 |
| `just ai fix [claude\|kimi]` | 用 AI 解决当前 git 冲突（rebase/merge/cherry-pick 等） |
| `just ai commit [claude\|kimi]` | 先跑 `just test`，再用 AI 生成提交信息 |
| `just ai implement <prd-file> [claude\|kimi]` | 按 PRD 实现功能 |
| `just prd status [all\|pending\|archive] [--detail]` | PRD 状态看板：已归档且横幅为 `🧍 待人工验收` 的记录（含分支里已归档、尚待合并的）汇总成 `AWAITING HUMAN` 段并附等待时长，`tasks/pending` 里的记录列为 `PENDING` 逐条列出、其余归档记录按月折叠，展示验收清单勾选进度、影响树触达进度（FILES 列）、证据包状态与运行态（ACTIVITY 列）；`--detail` 在每个 PRD 行下方追加标题与描述摘要块 |
| `just prd start <prd-file> [--tool <名称>] [--branch <名称>]` | 领取 PRD 执行锁：他人新鲜锁拒绝开工（退出 1）并输出持锁者信息；过期锁自动接管并留档；同归属重复领锁幂等刷新 |
| `just prd heartbeat <prd-file>` | 续期当前会话持有的执行锁；锁丢失或归属不符时警告并非零退出 |
| `just prd release <prd-file> [--force]` | 释放执行锁；归属不符需显式 `--force` |
| `just prd review <prd-file> [--print]` | 打开该 PRD 的人工审查清单（证据目录分支副本优先，交互 HTML 优先于 Markdown）：未完成 Human-Confirmed 项、9.1 人读呈递区与人工待决事项的集中页；无清单时回退打开证据报告，两者皆无时列出证据目录现状 |

## 工作树的增量测试缓存

启用 pytest-testmon 的项目在本机默认范围的 `just test` 通过后，将一份 SQLite 快照原子写入
Git 公共目录的 `worktree-testmon-<环境摘要>.sqlite`。摘要来自 Python 版本和 testmon 识别的依赖清单。每个环境保留最近一份，删除来源工作树不影响复用。
新工作树按修改时间从当前环境快照、旧版 `worktree-testmon.sqlite` 和主目录的 `.testmondata` 中选取兼容的副本。使用目标环境中
testmon 2.2 的 `TestmonData._init_for_local_run` 和 `fetch_or_create_environment` 的比对口径，
检查默认环境的 Python 版本、依赖和测试记录。不会改写环境标识、覆盖目标现有缓存或复制测试通过标记。

没有兼容快照时首次运行会重新采集。缓存操作失败不阻止创建工作树或改变测试结果。
`WORKTREE_SKIP_TESTMON_SEED=true` 关闭快照读写，自定义 `TESTMON_DATAFILE` 时也不参与共享。
未安装 testmon 的项目不发布快照，仍保留原先从主目录复制已有 SQLite 缓存的行为。

## 并行会话的 Worktree 隔离

- 需要分支的任务只有在当前目录已明确分配给本任务作为独立 Git worktree 时，才可直接使用该目录。否则先按仓库文档使用 `just worktree` 创建独立 worktree，仓库未提供该命令时用 `git worktree add`，再在那里修改、验证、暂存、提交和处理 PR。无需探测是否有其他会话正在使用原目录。
- 原目录当前检出的分支由用户管理。原地切换分支或执行会更新原目录当前检出分支和工作文件的操作，须经用户明确授权。这包括 PR 合并后快进本地默认分支。可刷新远端跟踪引用来核验合并。
- 常规任务收尾只清理本任务创建的 worktree 和分支。清理前确认改动已合入目标分支、worktree 干净且无后续工作。其他会话或 KedaCode 管理的 worktree 由其所有者或明确授权的清理任务按仓库流程处理。

## 本地分支与 Worktree 清理

完成分支任务或工作收尾时，主动检查并及时清理已合并或过期且不再包含待保留工作的本地分支及关联 worktree。此要求在任务收尾时触发，不设固定日历周期。先刷新权威远端引用，并确认目标默认分支、关联 worktree 和 Issue/PR 状态。

- KedaCode 管理的 `issue-<N>` 分支优先用 `kc worktree cleanup --dry-run` 预览；按[Agent Runner 清理说明](../guides/agent-runner.md#stale-issue-worktree)，仅回收 Issue 已关闭、远端分支已删除、worktree 干净，且分支已进入远端 base 或对应 PR 已合并的候选。确认计划后再运行 `kc worktree cleanup --yes`。
- 不清理仍开放、正在执行或包含 WIP checkpoint 的 Issue 分支。不要用 `--force` 绕过 worktree 脏状态或合并检查；重跑时须保留 `issue-<N>` 分支上的 checkpoint。
- 手工创建的普通分支优先用 `just worktree --prune --dry-run --base <默认分支>` 预览再检查并执行。默认（不带 `--force`）清理两类候选：①已并入 base 的本地分支及 worktree；②**未并入 base、但其全部提交仍可由某个 remote-tracking ref 到达、且无活动 upstream、未在任何 worktree 检出**的分支——这类只删除本地引用（`git branch -D`），远端引用保留，**不需要 `--force`**。upstream 为 `[gone]` 且远端没有任何引用包含其提交的分支仍需 `--force`；无 upstream 且无远端副本的本地独有分支只列为待人工核验、不删除。执行前先 `git fetch --all --prune` 刷新远端引用，否则"远端保留"判定可能基于过期引用。
- squash/rebase merge 若未被提交图识别，先确认 PR 已合并且改动已在默认分支，再检查 worktree 干净后清理本地 worktree 与分支。清理本地工作区时不要额外删除远端分支。

## 对话中的 PR 交付与数据留存

用户单说「提交」时，验证、暂存并在本地提交本次改动后停止，不推送、不创建 Issue 或 PR，也不调用 `just ai pr`。要求「提交并推送」时，推送任务分支后停止。
用户要求「提交合并」「提交并合并」或明确要求完整 PR 交付时，按[对话中的 PR 交付](../guides/ai-pr.md)执行，直到确认 PR 已合入远端目标分支或遇到具体阻塞。用户明确限定范围时按其要求执行。只要求修改或验证时，不主动暂存、提交或发布。

在独立 worktree 中实现，避免切换用户当前分支或覆盖其工作区。由当前 Agent 准备上下文文件，再从该 worktree 调用 `just ai pr`。相关原话与 AI 整理分开，需求来源和真实验收状态必须如实填写。
没有 `just` 时，按 PR 指南用原生 `git worktree` 建立隔离目录；自动 PR 脚本仍要求 `just test`，不能把直接运行
Python 脚本当作免除该依赖的方式。
默认 `auto`，用户可选择仅创建或合并前确认；不因有权限就忽略未完成的真实验证。
多轮修复复用同一 Issue/PR 并追加观察，合并后才发现失败则创建关联修复 PR。长期数据整理约定见
[Agent 数据集构建](../guides/agent-dataset.md)。
本地检查、GitHub CI、Agent 报告的真实入口验证和人工验收分别记录，不写笼统的总体 passed。
评论只概述本轮变化，完整上下文折叠保存；未明确提供人工验收时，不自动声称用户已验收。

本仓库的 `just ai pr` 在远端合并后还会尝试切换本地默认分支。如果默认分支已在主工作树检出或本地历史分叉，先核对远端 PR 的合并状态。已合并时只按「本地分支与 Worktree 清理」收尾，不重复提交或建 PR，不改动用户的主工作树。

## PR 与 CI 的节奏

CI 只是异步门禁，不要守着它等。三条约定：

- **推完就去做下一件事。** 本地只跑 `just test`，全量交给 CI（见 testing.md 的
  「CI：PR 轻量档、main 全量档」）。不要为了「推之前更放心」在本地跑全量，那样同样的等待
  会花两次。CI 结果回来再处理。
- **已经绿了的 PR 先合，新的改动另开 PR。** 不要在已绿的 PR 上继续叠改动：每次 push 都会
  让它重跑 CI，前面的绿也作废了。小 PR 各跑各的 CI，互不阻塞。
- **main 红了先处理它。** 看到「main CI 失败」Issue 时先修复或 revert，再继续合别的 PR。

## Commit Messages

提交信息统一使用**英文**，并遵循 Conventional Commits：

- 格式：`type(scope): subject`，常见 `type` 为 `feat` / `fix` / `refactor` / `docs` / `test` / `chore`；`scope` 可省略。
- 标题行（subject）不超过 72 字符；正文用来说明 **why** 而非 **what**。
- 可以用正文列出关键改动点，但不要在标题里堆砌多条变更。
- 遵循「一次提交一个意图」：不要顺手把无关改动混进同一提交。

这条约定是 `just ai commit` / `just ai push` 生成提交信息时的默认行为（见 `justfile.shared` 中 `_ai_commit` / `_ai_push` 的 prompt），也是人工提交与各 AI 入口的共同基准。仓库目前**没有** `commit-msg` hook 或 commitlint 强制校验，因此需要自觉遵守；`frontend-admin/cz.yaml` 只配置了 commitizen 的 Conventional Commits 模板，不做语言检查。

## CLI Surface And Packaged Skill Sync

`kc` CLI 是给 agent 的一等机读执行面，定位见[产品边界](../project/product-boundaries.md)。改动子命令、旗标、退出码或机器可读输出时，必须同步以下随包资产：

- 随包 operator skill：`src/backend/engines/agent_runner/templates/skills/kedacode-operator/`（主文件 `SKILL.md` 保留共享基线与 Safety 不变量、退出码说明，子命令流程移入 `references/*.md`，命令示例随各 reference 更新）。
- 文档：`docs/`（CLI 参考与 guide），并保证 `uv run mkdocs build --strict` 通过。

真实命令树是权威来源（`kc --help` / `kc schema --json`），skill 与文档是它的随包镜像；两者不一致时以真实命令树为准并修正镜像。该约定的机器化承接是 `tasks/pending/P1-FEAT-20260930-141135-iar-agent-machine-contract.md` 的 FR-6「知识随包发」。

守卫测试 `tests/test_kedacode_operator_skill.py` 覆盖随包 skill 的安装资源与冲突保护，并抽取主文件与全部 `references/*.md` 中的反引号 `kc` 命令示例，逐项与真实命令树（`kc schema --json`）及允许旗标白名单比对——失败会点名来源文件与旗标；命令表内容漂移不再只靠人工与评审发现。

随包 operator skill 的 `SKILL.md` 全文（含 frontmatter 和空行）不得超过 **5,000 tokens、500 行**。`tiktoken` 的 `o200k_base` 是仓库固定的计数口径，首次运行测试且缓存为空时会获取词表。子命令细节通过 `references/` 按需读取，两个上限只约束主文件。

## Justfile Layering

仓库根目录下的 `just` 入口被拆分为两层，分别由模板上游和派生项目自己拥有：

- 共享测试命令（`just test`、`just test-changed`、`just test-budget`、`just test-debt`）由模板的 `justfile.shared` 和 `scripts/shared/testing/` 维护。同步时保留项目自己的 pytest 参数与预算，避免在根 `justfile` 重复定义同名命令。
- `just test-changed` 与远程 CI 共用 `test_tiers.py` 的 AST 反向依赖选集内核（无预算截断、不回退固定核心名单、不写提交标记）；明确免测时提示并退出 0，未知影响时提示 `just test all` 并退出 2。
- `just test-debt` 分析重复和耗时。`just test-budget [junit]` 可读取已有 JUnit，省略路径会先运行测试。
- 默认未配置 `test-budget.json` 时，本地只显示 JUnit 实测值。显式指定预算文件或启用 `--enforce-seconds` 时仍要求文件有效。定向补跑、名单刷新和预算采集沿用项目的 `JUST_FULL_TEST_FLAGS`，避免增量插件再次过滤选集。
- `justfile.shared`：模板上游维护的共享 recipe 集合，由 `just sync-template` 同步。所有项目无关的脚手架命令（`sync`、`lint`、`test`、`docs-serve`、`clean`、`release`、`check`、`codex-notify`、`staged_changes`、`worktree`、`implement`、`sync-template`、`e2e`、`e2e-install`、`export-env-encrypted` 以及内部 `_check-completion`）都在这里。**不要手改这个文件**——改了下次 `just sync-template` 会提示覆盖。
- `justfile`：项目私有入口，第一行启用 `set allow-duplicate-recipes` 后通过 `import 'justfile.shared'` 引入共享层，之后只保留与项目结构耦合、仅模板维护者使用，或会触达本机 AI 工具目录的 recipe：`default`、`run`、`down`、`frontend`、`ops`、`sync-local-skills`、`copy`。派生项目可以自由增删此文件中的 recipe，`just sync-template` 默认会跳过它。

行为约定：

- `import` 是 just 1.19+ 原生命名空间合并；私有 `justfile` 使用 `set allow-duplicate-recipes` 允许本地同名 recipe 覆盖共享版本。需要本地化某条共享命令时，直接在 `justfile` 中重写同名 recipe 即可，不要去改 `justfile.shared`。
- 裸 `just` 默认运行 `default` recipe；根 `justfile` 需要保留本地 `default`，并委托执行 `just --list`。
- `just sync-template` 的默认跳过名单（`scripts/shared/template/sync_template.sh` 的 `_is_skipped_by_default`）已包含 `justfile`；`justfile.shared` 仍按常规规则进入 NEW/CHANGED 候选清单。
- `just copy <dir>` 通过定位 `justfile` 中的 `# Copy template to a new directory` 段落标记，把 `copy` recipe 及其之后的内容从 destination 的 `justfile` 中 trim 掉；destination 仍保留 `set allow-duplicate-recipes`、`import 'justfile.shared'` 与 `default`/`run`/`down`/`frontend` 起始版本。该 marker 是 contract，调整 `copy` 上方注释时需保持 marker 文本不变。
- 从单文件旧版升级时，建议手工把本地 `justfile` 重写为最小私有版（`import 'justfile.shared'` + 项目特有 recipe），避免与 import 进来的共享 recipe 重复定义。

## Run Port State

`just run` 会把运行状态写入项目根目录的 `.env.run-state`。该文件不进入版本控制（被 `.env*` 规则忽略）；每个 worktree 拥有自己独立的运行状态文件，天然避免多 worktree 端口冲突。

- 未传端口且状态文件不存在时，默认使用后端 `8000`、管理平台前端 `5173`、管理终端前端 `3000`。
- 传入 `backend_port`、`frontend_admin_port` 或 `frontend_public_port` 时，会保存本次端口配置。
- 后续 `just run` 和 `just down` 会复用保存的端口。
- 前端 Vite 使用 `strictPort`，端口被占用时直接失败，避免自动漂移后 `just down` 停错端口。
- `just copy <name>` 派生新项目时，会从三个互不重叠的区间随机分配端口（后端 `8000-8999`、管理平台前端 `5180-5999`、管理终端前端 `3010-3999`），并且只写入 destination 的 `.env.run-state`；不会改写 justfile、前端配置或文档中的 fallback。首次 `just run` 会读取随机端口，所选端口也会打印到 stdout。
- `just frontend dev` 与 `just frontend-public dev` 会委托给对应的 `just run` target，因此同样读取 `.env.run-state`，不会绕过已保存端口。
- `just run docker` 会把 `.env.run-state` 作为最后一层 Compose 插值环境，动态设置三个主机端口；容器内部端口仍固定为 backend `8000`、admin `80`、public `3000`，不属于需要随机化的主机端口。

## Run Process Guard

会启动 dev server 或触发前端构建的 `just` 入口（`run`，以及项目私有 justfile 中直接调用 `pnpm` 的前端 recipe）在执行前会 source `scripts/shared/just/process_guard.sh`，为整棵进程树设置 `RLIMIT_NPROC` 上限，兜住构建工具 fork 失控的场景。

- 触发背景：`next dev`(turbopack) 在陈旧 `.next` 产物下会无上限 spawn postcss worker，每个 worker 自带 `tailwindcss-oxide` 的 rayon 线程池（50–78MB / ~9 线程）且任务完成后不回收。实测一个页面请求即 spawn 159 个，数分钟可堆到数千进程、耗尽内存把机器压进 swap。撞上上限的代价只是该次构建失败，远小于整机失去响应。
- 上限按 **当前用户进程数 + 余量** 动态计算：`RLIMIT_NPROC` 统计的是整个 uid 的进程数而非本 shell 的子进程，写死一个小值会连启动命令自身都 fork 不出来。
- 余量默认 400；用 `RUN_PROCESS_HEADROOM=<n>` 调整，`RUN_PROCESS_HEADROOM=0` 关闭保护。
- 脚本缺失、余量非法、无法统计当前进程数或 hard limit 低于目标值时，打印告警并放行，不阻断启动。

## Project Database Isolation

`just copy <name>` 派生新项目时，会读取目标目录 `.env.local` 中的 `DATABASE_URL`。如果该 URL 使用 PostgreSQL，脚本会基于新项目名称派生一个唯一的数据库名（小写、下划线连接、不超过 63 字节），替换 URL 中的数据库名部分，并尝试连接 `postgres` 维护数据库自动创建该数据库；数据库创建后会立即执行 `uv run alembic upgrade head`。这样多个派生项目不会共享同一个数据库，且复制完成后已有完整迁移结构，避免迁移版本冲突或数据串扰。

- 自动创建依赖当前环境已安装的 `psycopg2`；若不可用或连接失败，会打印手动建库命令。
- 若 `.env.local` 不存在、未配置 `DATABASE_URL` 或使用非 PostgreSQL 数据库，则跳过 PostgreSQL 建库步骤，但复制流程仍会执行 Alembic 迁移。
- 仅修改目标目录的 `.env.local`；模板源文件中的 `.env.example` 保持占位符不变。

## Worktree Database Isolation

`just worktree <branch>` 只能从 Git primary worktree 发起。创建时会复制必要环境配置，但会为目标 Worktree 重新派生唯一的 PostgreSQL 数据库名（包含分支标识和短哈希），改写**目标 Worktree** 的 `.env.local` 中 `DATABASE_URL`，然后由共享迁移入口校验目标库名，并在 Alembic 子进程中使用本地配置和该工作树的连接。复制来的 Nacos 地址仍供应用启动时使用。因此每个 Worktree 有独立的 `alembic_version` 和数据，开发服务与该 Worktree 的 E2E 测试共用这一个可丢弃的数据库。

- 不复制主开发库或生产库的数据；初始状态是空库加当前迁移及应用 bootstrap seed。
- 仅当目标 `.env.local` 声明了 PostgreSQL/MySQL `DATABASE_URL` 时才建专用库并迁移；此时创建数据库失败会让 Worktree 创建失败，避免静默回退到共享库。未声明（例如本仓库用 SQLite 保存运行数据）则没有共享库需要隔离，直接跳过建库与迁移并打印提示。
- Worktree 删除时数据库默认保留，方便排查；需要清理时手动删除对应数据库。
- 数据库隔离不解决 Alembic 源码迁移链并发：多个分支各自新增 migration 后，合并前仍必须 rebase 并运行 `uv run alembic heads`，确保仅有一个 head。

## Automatic Frontend Dependency Install

`just run`（以及 `just run frontend`、`just run frontend-public`）在启动前端服务前会检查对应目录是否存在 `node_modules/`。若缺失且系统已安装 `pnpm`，则自动运行 `pnpm install` 安装依赖；若 `pnpm` 未安装，会给出明确提示并退出。这样新克隆仓库或清理依赖后首次运行无需手动执行安装步骤。

在新检出的工作树中可直接运行 `pnpm --dir frontend-public run typecheck`。`next typegen` 先生成 `next-env.d.ts` 和路由声明，随后 `tsc --noEmit` 检查代码及 PNG 等静态导入。

## PRD Workflow Hooks

本仓库通过 `pre-commit` 调用项目本地 `hooks/shared/check_prd_acceptance_checklist.py` 维护 PRD 交付状态；PRD skill 另带 `scripts/check_prd_acceptance_checklist.py`，供 agent 按 skill 相对路径运行，或由其他仓库自行接入：

- `tasks/pending/` 下的 PRD 可以保留未完成验收项
- `tasks/` 根目录下的旧 active PRD 必须完成 `Acceptance Checklist`，`Human-Confirmed` 分组内的空框除外；显式 `⏸️ 验证阻塞` 是唯一的未完成归档例外
- 新增、复制或重命名进入 `tasks/archive/` 的 PRD 通常必须完成执行侧清单，只放行 `Human-Confirmed` 空框；若执行侧验证确实无法完成，可用 `⏸️ 验证阻塞` 归档，但必须在 Final Reconciliation 填写非空 `Validation blocker` 与 `Validation follow-up`，且不得称为待人工验收或已验收
- 已存在的历史 archive PRD 不会因为普通修改被重新套用新规则
- 验收清单标题支持英文 `Acceptance Checklist`、中文 `验收清单` 和双语标题
- skill 内 checker 还会拒绝缺失关键值来源、必经边界、禁止旁路、fresh-state probe 或最终代码树证据的可执行 oracle
- 准备归档时使用 `--check-provided --archive-ready <prd-path>`：正常路径要求执行侧完成、Final Reconciliation 完整且横幅与 §9 一致；阻塞路径额外要求上述两个字段。执行侧有空框 ⇔ `⏸️ 验证阻塞`；执行侧完成后，人属空框 → `🧍 待人工验收`，否则 → `✅ 已验收`；`⬜ 未开工`、缺横幅或未知状态都不可归档
- hook 做 `Human-Confirmed` 分组与 `⏸️ 验证阻塞` 横幅感知；完整横幅和阻塞字段一致性由 skill checker 把关。分组轻量解析仍须与 skill 的 `prd_contract` 同步

**PRD 归档动作**：通常在独立 verifier `PASS` 且执行侧条目全部完成后，随交付改动一并将 PRD 从 `tasks/pending/` 移到 `tasks/archive/`；验证受阻时也可按上述显式阻塞路径归档。归档只表示代码落地，不等于验证或人工验收完成。阻塞验证后续完成后，补新证据、勾选被证明的执行侧条目，再进入正常人工验收。人工验收若发现 PRD 自身 oracle / 范围未达成，则移回 pending 重开；需求本身变了则新开关联 PRD。`prd-auto-merge` 的既有显式授权语义保持不变。

当 agent 已加载 PRD skill 时，也可以从 skill 目录运行：

```bash
python scripts/check_prd_acceptance_checklist.py --repo-root "$PWD" --all
```

### PRD 状态看板

`just prd status` 输出 `PENDING`、`VALIDATION BLOCKED`、`AWAITING HUMAN` 与 `ARCHIVE` 分区；后两个待办分区在任何 scope 下非空时都显示，空分区不打印：

- 明细列保留优先级、类型、创建日期、清单进度、FILES、证据包、依赖与 ACTIVITY。
- **构建轴**是目录（pending → archive，归档 = 代码落地）；**验收轴**是四态横幅（`⬜ 未开工` / `⏸️ 验证阻塞` / `🧍 待人工验收` / `✅ 已验收`）。只有已归档副本才进入两个待办分区；pending 中残留的 `⏸️` 或 `🧍` 仍留在 PENDING。
- `⏸️ 验证阻塞` 记录进入 `VALIDATION BLOCKED`，提示原因与后续任务见 Final Reconciliation，ACTIVITY 显示 `⏸️ blocked <时长>`；`🧍 待人工验收` 记录进入 `AWAITING HUMAN`，显示 `🧍 waiting <时长>`。分支里已归档待合并的记录同样分区展示。
- 两类待办记录都从 ARCHIVE 月视图摘出，因此其中的空框不会被 `⚠ 有未勾完的清单` 误报为异常。剩余 `⚠` 只表示已验收但有空框、历史缺横幅或同名副本冲突等异常。
- `--detail` 在逐条视图中追加标题与描述摘要；archive 折叠视图不展开。

横幅解析只看引用块中的 `验收状态` / `Acceptance Status` 声明，取标记后最先出现的状态词；旧名 `✅ 可归档` 仍按已验收读取。没有横幅或状态未知时不进入待办分区，也不按 §9 结构反推。

**进度与证据取分支副本**：执行发生在 worktree 里，主仓库的 `tasks/pending` 副本与证据目录要等合并回主线才更新。因此存在匹配的 worktree 时，清单进度取该 worktree 内 `tasks/archive` → `tasks/pending` 的 PRD 副本，证据包按 `plan` / `report` / `verifier` 每个槽位单独「分支目录先查、主仓库目录后查」；没有匹配 worktree（例如直接在主仓库开工）时读主仓库副本。优先按 PRD slug 匹配分支；PRD 有唯一的 `GitHub Issue: .../issues/<N>` 行时，也可匹配 `issue-<N>` 分支。普通 Issue 无 PRD 关联时仍使用 Issue 命名，不会被错配到别的 PRD。例外是主线 `tasks/archive` 已有该 PRD 时一律读主线副本（归档是终态，分支上合并前的快照已过时）。副本取自哪个目录同时决定它属于哪一段，所以主线已把 PRD 重开回 `tasks/pending`、而匹配的 worktree 里还留着旧的归档副本时，看板会按那份旧副本判段；清理掉用完的 worktree 即可恢复。

**FILES 列 = 影响树触达进度（弱信号）**：验收清单要到收尾才勾，从开工到验收之间看板原本没有任何进度粒度。FILES 列解析 PRD 的 `Change Impact Tree`，把其中的文件节点与**分支上实际改动过的文件集**求交，形如 `~7/12?2`。

- 判据是「本次分支碰过没有」，取 `git diff <与主线的分叉点>` 加未 `git add` 的新文件，覆盖已提交、已改未提交与新建三种状态。**不是**「文件在磁盘上存在」——模板历史 PRD 的影响树里 57% 的节点是 `[修改]`，那些文件开工前就在磁盘上，用存在性判定会让一条尚未动工的 PRD 直接显示过半完成。
- 树里点到**目录**（`src/backend/core/fcl_sync [修改]`）时，目录下任一文件被碰过即算触达；只做文件级精确比较会让这类节点永远判不出进度。
- 可判定性只认 **git 报出的真实路径**（`git ls-files`），不做文件系统探测：`Path.is_dir()` 在 macOS/Windows 上大小写不敏感，层级标签 `Docs` 会命中真实目录 `docs/`，让 `Docs/mkdocs.yml` 混进分母却永远匹配不上；被 gitignore 的目录（如运行时 `logs/`）同样会让跨仓库路径看起来讲得通。分母不该随操作系统或本地残留文件变。
- `?n` 后缀披露本地无法判定、因而**未计入分母**的节点数：跨仓库路径、`{a,b}.py` 花括号展开、通配符、`<由 … 生成>` 占位文件名。宁可少算也不用一个假分母换好看的百分比。
- 一行写多个文件时 ` / `、` + `、`、` 都是分隔符，后续文件继承第一个文件的目录（`locales/zh.json、en.json` 会拆成两个节点）。
- 只在存在分支名匹配的 worktree 时测量；没有分支可比对、PRD 没写影响树或树内没有可判定节点时显示 `-`。
- **永不转绿。** 它与 ACTIVITY 列的 mtime 启发式同级：影响树自己声明「以上为起点而非穷尽清单」，且「文件被碰过」不等于「改对了」——executor 换一条更合理的实现路径，触达率反而会掉。看板的强信号链仍是 CHECKLIST → EVIDENCE → verifier，FILES 不参与其中。

**看板是启发式视图，不是门禁**：清单进度按 `Acceptance Checklist` / `验收清单` 小节内的 `- [ ]` 与 `- [x]` 计数，`- [~]`（runner-owned gate）不计入总数；verifier 结论取报告中最后一次出现的显式结论行（`verdict:`、`结论：` 或整行独立的 `PASS`/`REJECT`），只能从散文推断时会加 `?` 标记。真正的把关仍由 `check_prd_acceptance_checklist.py` 与独立 verifier 完成，看板只用于快速定位。

### PRD 执行锁

KedaCode 处理带 `PRD path:` 锚点的 Issue 时，复用仓库的 PRD 执行锁：开始时领锁、执行期间每分钟续期、结束后释放。若目标仓库未提供 `scripts/shared/just/prd_lock.py` 或 PRD 文件不存在，则跳过此集成。ready Issue 先完成 GitHub claim election，再由赢家领锁；输家不接触锁。fresh lock 表示另一个执行入口持有该 PRD，KedaCode 将本次 run 作为 skip 处理，不把共享 Issue 改成 failed。过期锁交给锁脚本按心跳和 worktree 活性规则接管并留档。KedaCode 继续使用 `issue-<N>` 分支名，看板通过上述 Issue 关联读取其分支副本。

执行 `tasks/pending/` 下的 PRD 前必须先领锁：`just prd start <prd-file>`（知道工具名就 `--tool` 自报）。锁语义：

- 锁是主仓库 `tasks/evidence/<prd-stem>/active.lock` 的本机 JSON 文件，被 gitignore 覆盖、不进版本库；在任意 linked worktree 内运行时经 `git rev-parse --git-common-dir` 反推主仓库根，各 worktree 共享同一份锁视图。
- 领锁原子化（排他创建）；他人**新鲜锁**硬拒绝并输出持锁者工具 / 分支 / worktree / 开始时间 / 最后心跳，想接手只能显式 `just prd release` 后重试；**过期锁**（心跳超 30 分钟）自动接管并把旧锁留档为 `active.lock.<时间戳>.stale`；同归属（worktree 相对路径一致）重复领锁幂等刷新。过期判定看心跳 + worktree 活性、不做 pid 探测——锁脚本与 agent 工具调用的会话都是短命的，pid 死亡不代表持锁会话已死；反过来，心跳过期但归属 worktree 在过期窗口内仍有文件改动时视为存活会话、拒绝接管，心跳只是无活性佐证时的兜底信号。
- 三个机械入口自动领锁：`just implement` 在校验 PRD 后、创建 worktree 前领锁（透传 `--tool` / `--branch`）；`just worktree`（`create.sh`）在分支名匹配 pending PRD 时先领锁、冲突即拒绝创建，创建成功后锁归属自动移交到新 worktree；`just worktree -o`（`open.sh`）打开已有 worktree 时同样尝试领锁（冲突仅提示持锁者、不阻塞打开），领锁记的是解析出的真实分支名。分支名 ↔ PRD 匹配规则的唯一事实源在 `scripts/shared/worktree/prd_branch_match.sh`（slug 与分支全名或分支最后一段相等即命中），与看板的文件名解析保持一致。`just worktree -o <worktree-name>` 接受看板与 PRD 流程里出现的各种名称——分支全名、分支最后一段、PRD slug、PRD 文件名（可带 `.md`）与 `tasks/pending/....md` 路径；精确分支名优先于 slug 等价匹配，命中多个 worktree 时报错并列出候选，未命中时列出当前可打开的 worktree（不猜旧约定路径 `$repo_parent/<名称>`）。
- 执行过程中每个主要步骤后运行 `just prd heartbeat <prd-file>` 续期；锁丢失或归属不符时 heartbeat 非零退出，便于 executor 发现锁已被接管。锁归属 worktree 有持续文件改动时活性探测会阻止误接管，心跳是兜底；主仓库持有的锁没有活性佐证，仍完全依赖心跳。
- 宽松兜底：提交时 `check_prd_lock_conflict` 钩子发现 staged 变更触及他人新鲜锁 PRD 的 `tasks/pending` / `tasks/evidence` 路径会输出警告，但永不阻断提交。
- 看板 ACTIVITY 列：**分支归档优先于一切锁信号**——存在分支名匹配的 worktree 且其中 `tasks/archive` 已有该 PRD 时，无论锁是新鲜还是过期（含带活性佐证的 RUNNING）一律显示绿色 `✔ branch-archived @<branch> · awaiting merge`（收尾已在分支完成，只差合并回主线；清单进度见 CHECKLIST 列，该列同样读分支副本，ACTIVITY 不再重复携带）；其余按锁状态渲染：新鲜锁显示 `RUNNING <tool> <时长> @<位置>`，位置按实际状态解析——锁归属主仓库（`worktree` 为空，例如 `just implement` 领锁后 worktree 尚未建出的窗口）显示 `@主仓库`，归属 worktree 仍存在时显示其当前实际检出的分支，目录已消失且锁里的分支也无处检出时显示归属标签本身（不照抄锁里的 `branch` 快照，否则看板会给出一个用 `just worktree -o` 打不开的名字）；过期锁但归属 worktree 仍有近期改动同样显示 `RUNNING`（活性佐证优先于心跳）；过期且无活性佐证显示 `STALE <最后心跳>`；已在主仓库归档、横幅为 `🧍 待人工验收` 且无活跃锁的记录显示黄色 `🧍 waiting <时长>`；无锁但存在分支名匹配的 worktree 且其中未归档该 PRD 显示黄色 `⚠ unlocked @<branch>`（互斥未生效，需进 worktree 补领锁）；无锁但 PRD 文件或证据目录 15 分钟内有改动显示暗色 `⚡ active <n>m ago`；其余 `-`。

### PRD 人工审查清单

当 PRD 只剩 `Human-Confirmed` 项、验收横幅翻成 `🧍 待人工验收`（此时 PRD 已随交付改动归档，人工验收不再阻塞归档）时，执行方在证据目录 `tasks/evidence/<prd-stem>/` 生成 `human-review-checklist.md`：按审查顺序集中全部未完成项，每项为人类阅读而写——**决策先行**（开头点明要拍板什么、判断错了的后果）、**自足可读**（原样引用 PRD 表述并白话展开，引用只用于核验而非理解）、**稳定锚点**（按章节引用如 `§9.2 Human-Confirmed 第 N 条`，禁止行号——PRD 一编辑行号即漂移）、**渐进披露**（一句话结论 → 引文 → 证据 → 复跑命令放最后）、**证据走人类入口**（视觉呈递物用相对路径内嵌渲染，关键报告行原文摘录，打开命令只作可选深挖）、**回复格式明确**（每项写清回"同意"还是选选项/列差异）、**术语即用即解**（内部黑话首现处给一行白话定义）。涉及拍板的分歧（接受披露 / 要求补测等）给出可勾选的选项。清单携带截图或选项项时，同目录再生成自包含交互版 `human-review-checklist.html`（无外部依赖）：逐步向导、每项点按钮作答、进度存浏览器 localStorage、末页生成可复制的审查结果——Markdown 为静态底稿，两者内容必须一致。清单是审查会话的呈现面，**不是第二事实源**：确认结果回填 PRD §9 与证据包，清单本身留作人工审查的留痕。

`just prd review <prd-file>` 打开该清单（清单槽位内交互 HTML 优先于静态 Markdown）。证据目录解析与看板共用同一套规则（worktree 按 slug 匹配、分支副本优先）——执行发生在 worktree 里，未合并前证据不在主仓库，直接按主仓库路径找会扑空。没有清单时回退打开证据报告（其「人审导航」节是呈递物入口）；两者都没有时列出证据目录现状并退出 1，绝不静默成功。`--print` 只打印解析到的路径、不调用系统打开器，供测试与脚本消费。

## Platform Notes

- Windows 下优先使用 PowerShell 语法
- 文本文件读写显式指定 UTF-8

## Playwright Exception

`tests/playwright-e2e/` 是 Node/TypeScript 包：

- 使用 `npm`
- 不使用 `uv`
- 运行方式遵循该目录自己的 `README.md`

## Lint Modes

`just lint` 是默认开发反馈命令，等价于：

```bash
uv run pre-commit run --show-diff-on-failure
```

它使用同一份 `.pre-commit-config.yaml`，并按 pre-commit 默认 staged-files 语义运行；不会默认传入 `--all-files`，不会运行 manual 重复检测 hooks，也不会写入 `.last_linted_commit`。

完整模式：

- `just lint --full`：先把未跟踪且未被 `.gitignore` 排除的文件传给 `uv run pre-commit run --files`，再运行 `uv run pre-commit run --all-files --show-diff-on-failure`，通过后写入 `.last_linted_commit`；manual 重复检测 hooks 不属于该模式。`--all-files` 只覆盖 Git 已知文件，不能替代前一趟；若 autofix 改写新文件，检查改动后重跑。
- `just lint --reuse`：显式运行 manual 重复检测 hooks：`jscpd`、`pylint-duplicate-code`，并补跑 `check-architecture`、`check-guidelines-consistency`、`check-max-file-lines`。
- `just lint --repo`：完整仓库检查入口，串行执行 `just lint --full`、`just lint --reuse`、`just test`、`uv run mkdocs build --strict`，并在最后重新确认 full lint/test 标记。

推荐顺序：

1. 本地迭代和提交前频繁运行 `just lint`。
2. 修改复用边界、架构规则、AI 规范入口或疑似重复逻辑时运行 `just lint --reuse`。
3. 普通本地交付运行 `just test` 和相关专项验证。PRD 归档、合并前或明确要求完整仓库检查时运行 `just lint --repo`。

## AI Adapter Sync

`just sync-template` 默认模式只同步上游维护的基础设施（`justfile.shared`、`scripts/shared/*`、`scripts/build/*`、`.pre-commit-config.yaml`、`hooks/shared/*`、E2E 基础设施等）。`pytest.ini` 与 `ruff.toml` 需要保留项目自己的 markers、addopts 和 lint 例外，因此归项目所有，默认不同步。默认模式也**不同步 AI 适配层文件**：

- AI 规范源：`docs/ai-standards/*`
- Copilot 入口：`.github/copilot-instructions.md`、`.github/instructions/*.md`
- Cursor 入口：`.cursor/commands/cursor.md`、`.cursor/rules/*`。派生项目使用这些路径时，默认同步会保留其定制。Keda 已移除本地 Cursor 入口，模板同步脚本仍识别这些路径。
- 跨工具入口摘要：`AGENTS.md`、`CLAUDE.md`

这些文件派生项目常会自定义（改入口指向、调整规范），默认覆盖会破坏项目定制，因此只在 `just sync-template --all` 模式才作为同步候选出现。实现见 `scripts/shared/template/sync_template.sh` 的 `_is_ai_adapter_file`。

当同步候选包含当前正在运行的 `sync_template.sh` 时，脚本会先在同目录临时目录准备新文件，再原子替换路径，避免 Bash 执行期间读到被原地截断的脚本。

模板包含 Skill 更新时，`just sync-template` 与 `just sync-local-skills` 遵守以下稳定契约：

- 显式配置的目标与当前检测到的工具适配器可以同时生效；同一批选中的 Skill 会同步到全部目标。
- 默认探测只认工具自己读取的 skills 目录（如 `~/.claude/skills`、`~/.codex/skills`），不写入需要二次转发的中间层目录：转发一旦停下，Skill 就只更新在中间层里、工具实际看不到。
- `AI_SKILLS_DIRS` 接受以冒号分隔的任意 skills 目录，供新增、临时或未内置适配的 Agent 使用。
- Skill 更新候选会忽略 `__pycache__/` 与 `*.pyc`；本地 Python 字节码缓存不会单独触发 `UPDATE`。
- 非交互的 `scripts/sync_template.sh --skill <name>` 只更新目标中**已存在**的同名 Skill，不会创建首次安装目录；没有可更新安装时明确失败。
- 首次安装仍走交互式 `just sync-local-skills`；未检测到目标时才展示当前内置适配器供选择。

内置适配器是随工具生命周期增删的便利清单，目前包含 Codex、Claude、Pi、Qoder、Kimi Code、CodeBuddy 与 KedaCode；它们不是永久支持承诺。交互安装与非交互更新必须共用 `scripts/shared/template/sync_template.sh` 中的同一份适配器注册表，守卫测试保护上述工具无关契约，不为单个适配器建立永久性断言。

## Pre-commit Configuration Sync

`.pre-commit-config.yaml` 由模板上游维护，已通过 `scripts/shared/template/sync_template.sh` 的 `_is_upstream_owned()` 纳入同步清单。派生项目**不要直接手改**该文件——本地修改会在下次 `sync_template` 时被覆盖。

同步方式：

```bash
./scripts/shared/template/sync_template.sh
```

在 TUI 中选中 `.pre-commit-config.yaml` 的更新项并应用即可。应用后建议验证：

```bash
uv run pre-commit validate-config
uv run pre-commit run --all-files
```

### 项目差异如何处理

如果某个 hook 在不同派生项目需要不同行为（例如 Alembic 迁移文件名使用 `-` 还是 `_` 作为分隔符），**不要把差异写进 `.pre-commit-config.yaml`**，而应让 hook 脚本自身支持自动探测或通用参数：

- 优先在 `hooks/shared/<hook>.py` 中增加自动探测逻辑
- 次选通过环境变量或命令行参数让脚本自适应
- 避免在 YAML 里硬编码项目特定值

这样 `.pre-commit-config.yaml` 在所有项目中保持一致，模板改动可以一键同步到所有下游仓库。

### 项目私有 hook 放哪里

如果某个项目确实需要独有的 pre-commit hook，不要塞进 `.pre-commit-config.yaml`，建议：

- 把检查逻辑做成独立脚本，放到项目私有的 `hooks/`（非 `hooks/shared/`）目录
- 在 CI 或 `justfile` 中调用，而不是 pre-commit 统一配置
- 若该 hook 具有通用价值，优先提交到上游模板，让所有派生项目受益

## Quality Check Flags

`just lint --full` 和 `just test` 会把通过状态写入 Git 目录下的本地标记文件：

- `.last_linted_commit`：绑定当前分支、HEAD 和 lint 有效 tree；未变更时，后续 `just lint --full` 走快速路径。
- `.last_tested_commit`：绑定当前分支、HEAD 和 test 有效 tree；提交前由 `check-test-flag` 校验，并在 `just test` 入口用于判断是否需要重新跑测试。
- 对于刚 `git init`、尚无首个 commit 的仓库，flag 会绑定当前分支、`no-commit` 和对应有效 tree，因此模板仓库复制后可在首次提交前正常运行 `just test` / `just lint --full` / `git commit` 流程。

`just test` 在入口处先读 `.last_tested_commit`：若分支、HEAD 和 test 有效 tree 均未变化，则直接打印提示并退出，避免重复 pytest。如果 test 标记不命中，则进一步读 `.last_linted_commit`：命中时跳过 lint 前置直接进入 pytest，未命中时才执行 `SKIP=check-test-flag just lint --full`。这种"两级快路径"是 warm tree 上 `just test` 能稳定低于 30s 的关键。CI 环境（`CI` 非空）下会禁用这两条快路径，强制走完整 lint + pytest，避免跨 job/host 的 flag 文件泄漏掩盖回归。测试成功后会同时刷新 test 标记和 full lint 标记，避免刚跑完 `just test` 后再次执行完整 full lint。本地 pytest 默认使用 `-q`，CI 下回退到 `-v`。

### `just test` 的超时兜底

`just test` 里的两个重活——`just lint --full` 前置和 `uv run pytest`——都经 `scripts/shared/just/with_timeout.py` 执行。它与 `timeout(1)` 的区别是**按进程组收尸**：无论超时还是正常退出，都会确认被包装命令的整个进程组已清空，有残留就 SIGTERM → 宽限 → SIGKILL。之所以自带一个而不直接用 `timeout`，是因为 macOS 既没有 `timeout` 也没有 `gtimeout`，写进共享 recipe 会出现"CI 正常、本地全挂"。

这么做是因为 `just test` 的真实死法不是跑得慢，而是**顶层进程退出后 lint / pytest 子树还活着**——曾出现手敲的三次 `just test` 在 14 小时后仍常驻内存，只杀顶层进程对这种情况完全无效。

| 环境变量 | 默认值 | 作用域 |
|---|---|---|
| `JUST_LINT_TIMEOUT_SECONDS` | `1800` | `just test` 内的 `just lint --full` 前置 |
| `JUST_TEST_TIMEOUT_SECONDS` | `3600` | `just test` 内的 `uv run pytest` |
| `WITH_TIMEOUT_GRACE` | `10` | SIGTERM 到 SIGKILL 的宽限秒数 |

默认值只用来把"挂死"和"跑得慢"区分开，取值刻意宽松，健康的运行不可能碰到；测试套件特别慢的项目在自己的 `.env` 或 shell 里调高即可。**超时触发时 `just test` 以退出码 124 结束**（沿用 GNU `timeout` 约定），这表示被回收而非测试失败，排查时应先看是什么卡住了。

`killpg` 前必须排除 0 号组（语义是"调用者自身所在的组"）和 1 号组（init）——两者都不可能是子进程独立建出来的组（那个组 id 恒等于子进程 pid），而误伤它们会直接打死 runner 自己。这条不变量由 `tests/guards/shared/test_with_timeout.py` 守卫。

### `just test` 的 pytest 参数

共享 recipe 通过环境变量适配项目测试策略；当前 Keda 的配置如下：

| 环境变量 | 共享默认值 | Keda 配置与作用 |
|---|---|---|
| `JUST_FULL_TEST_FLAGS` | `-n auto` | 根 `justfile` 设为 `--no-testmon`，用于 `just test all` / `just test real`，强制绕过增量缓存且避免 testmon 与 xdist 冲突 |
| `JUST_LOCAL_TEST_FLAGS` | `--no-header -p no:cacheprovider` | 根 `justfile` 设为 `--no-header`，保留 testmon 依赖的 cacheprovider |
| `JUST_LOCAL_TEST_TARGET` | `tests/` | 未覆盖；决定本地档测试目标 |

两个 `*_FLAGS` 都可设为空串表示不附加参数。`JUST_FULL_TEST_FLAGS` 中形如 `KEY=VALUE` 的
token 会被静默过滤、不传给 pytest（避免被当作位置参数或泄露凭据），不要试图在其中内嵌环境变量赋值。本地档默认 `-q`，CI 下使用 `-v`。
这些变量通过环境变量配置，因为被 import 的 just 变量不能由导入方重复定义；项目定制放在
根 `justfile`，不修改 `justfile.shared`。本地与 CI 的验证分工仍以 [测试规范](testing.md#python-test-workflow)
为准，本节不增加本地全量测试门槛。

`just lint --full` 的快速路径仍会执行轻量的 `check-test-flag`，除非调用方显式设置 `SKIP=check-test-flag`。如果 `SKIP` 跳过了除 `check-test-flag` 以外的 hook，本次 full lint 不会写入 `.last_linted_commit`。

当 Git index 中存在新增、复制或重命名进入 `tasks/archive/` 的 PRD 时，`just lint --full` 不使用快速路径，而是强制运行完整 `pre-commit`。这是因为 archive PRD 验收检查依赖 staged 状态，需要和提交阶段保持一致。

## Duplicate Detection Hooks

重复检测 hooks 被设置为 `manual` stage，不会在默认 `git commit`、`just lint` 或 `just lint --full` 中运行；需要通过 `just lint --reuse`、`just lint --repo` 或 CI/CD 的显式 reuse diagnostics 步骤运行：

- `jscpd`：跨 Python / TypeScript / JavaScript 的复制粘贴检测，版本由 `.pre-commit-config.yaml` 的 `additional_dependencies` 固定
- `pylint duplicate-code`：Python 结构级重复检测，版本由 `pyproject.toml` 与 `uv.lock` 固定

重复检测区分"候选文件"和"比较语料"：候选文件来自当前变更；`jscpd` 比较 `src/backend/`、`frontend/` 与 `frontend-public/`，`pylint duplicate-code` 比较 `src/backend/`。这样可以阻断新增重复，同时避免历史重复让干净工作区的 `just lint` 永久失败。

执行与性能约束：

- 两个重复检测 hook 均声明 `require_serial: true`。wrapper 每次调用都做一次全量语料扫描，若允许 pre-commit 按 CPU 分片并行传参，`--all-files` 会同时启动 N 份完全相同的全量扫描，内存与耗时放大 N 倍。
- `jscpd` 默认没有任何忽略规则、也不读取 `.gitignore`，wrapper 通过 `--ignore` 显式排除 `node_modules`、`dist`、`build`、`.next`、`coverage` 等依赖与构建产物目录，避免扫描产物导致单次扫描耗时数十分钟、内存数 GB。

常用调试命令：

| Command | Purpose |
|---|---|
| `just lint --reuse` | 运行所有复用、架构和规范一致性诊断 |
| `uv run pre-commit run jscpd --hook-stage manual --all-files` | 验证 jscpd hook 可执行 |
| `uv run pre-commit run pylint-duplicate-code --hook-stage manual --all-files` | 验证 pylint duplicate-code hook 可执行 |

若需要对干净工作区中的指定历史文件强制运行重复扫描，可临时设置 `DUPLICATION_CHECK_FORCE=1`。

误报处理优先级：

1. 复用已有函数或提取公共规则
2. 如果是合法相似 DTO / schema，缩小候选变更或在代码审查中说明
3. 不为绕过检测而复制逻辑或降低全局阈值

## Codex macOS 通知

macOS 用户可以把 Codex CLI 的 `notify` 事件转发到系统快捷指令：

```bash
just codex-notify install codex通知
just codex-notify test codex通知
```

该能力会把顶层 `notify` 写入 `~/.codex/config.toml`，并在 Codex 完成 `agent-turn-complete` 事件时调用 macOS 快捷指令，快捷指令输入中包含当前任务仓库名和当前 Git 分支。详细步骤见 `docs/guides/codex-notifications.md`。
