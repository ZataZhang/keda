[简体中文](README.md) · [English](README.en.md) · [社区讨论](https://github.com/ZataZhang/keda/discussions) · [贡献指南](CONTRIBUTING.md)

<h1 align="center">
  <img src="assets/diagrams/kedacode-cover.svg" width="100%" alt="KedaCode · Agent Delivery CLI · kc run --issue 42">
</h1>

<p align="center">
  <strong>KedaCode · 让本机 Agent 从 Issue 接力到 PR</strong>
</p>

<p align="center">
  <a href="https://pypi.org/project/kedacode/"><img alt="PyPI 版本" src="https://img.shields.io/pypi/v/kedacode?style=flat-square&amp;label=PyPI&amp;labelColor=182338&amp;color=65e6ce"></a>
  <a href="pyproject.toml"><img alt="Python 3.11+" src="https://img.shields.io/badge/Python-3.11%2B-91baff?style=flat-square&amp;labelColor=182338"></a>
  <a href="LICENSE"><img alt="Apache 2.0" src="https://img.shields.io/badge/License-Apache_2.0-b7a1ff?style=flat-square&amp;labelColor=182338"></a>
</p>

<p align="center">
  <a href="#快速开始"><strong>快速开始</strong></a> ·
  <a href="#任务交接">交接</a> ·
  <a href="#设计理念">理念</a> ·
  <a href="#参与开发">开发</a> ·
  <a href="ROADMAP.md">路线图</a>
</p>

你和主 Agent 都可以用 `kc` 把 GitHub Issue 交给 Claude Code 或 Codex。执行器在独立工作树里修改代码，完成后提交 Draft PR，供你核对测试结果和审查意见。

<img src="assets/diagrams/kc-delivery.svg" width="100%" alt="交付流程：认领 Issue，在独立工作树里实现和验证，失败可修复再验，通过后创建 Draft PR。中途可用 kc handoff 补充要求。">

<p align="center">
  <a href="#快速开始"><code>kc run</code> 指定任务</a> ·
  <a href="#任务交接"><code>kc handoff</code> 中途改派</a> ·
  <a href="#评估交付效果"><code>kc eval</code> 对照评测</a>
</p>

> **[自我淘汰型软件](#设计理念)** · 当模型变强，KedaCode 也要能证明哪些步骤已经可以省去。

## 快速开始

### 01　安装 CLI

用 [uv](https://docs.astral.sh/uv/) 安装，要求 Python 3.11+。无需克隆源码。

```bash
uv tool install kedacode
kc --version
kc --help
```

运行 `kc console` 即可打开本机面板，查看已登记仓库的任务、日志和运行历史。正式发行包内置 Web 界面，无需安装 Node.js。

<details>
<summary><strong>其他安装方式 · 平台支持 · 桌面 App</strong></summary>

`kc` 和 `kedacode` 指向同一个入口。也可以用 `pipx install kedacode`，macOS 还支持 `brew install ZataZhang/tap/kedacode`。安装脚本、版本升级和 shell 补全见[安装指南](docs/getting-started/installation.md)。首次交互运行时可能出现可选安装提示。若选择安装补全，按提示重载 shell 后重新运行命令。

在任意目录执行 `kc console --no-browser` 可以只启动服务。

从旧版 IAR 升级时，请先阅读[迁移指南](docs/guides/migrating-from-iar.md)。
原有 `.iar-worktrees/` 下的工作树需先迁入 `.kc-worktrees/`，才能由 `kc worktree cleanup` 管理。

| 平台 | 使用范围 |
|---|---|
| macOS、Linux | 支持单次执行、常驻守护进程和本地评测。macOS 可选装菜单栏 App。 |
| Windows 原生 | 支持初始化、Issue、单次执行、Console 和系统托盘 App。暂不支持 `kc daemon`、`kc preview`、`kc container`。评测可查看题集和报告，校准与真实执行需要 macOS 或 Linux。 |

macOS 和 Windows 可用 `kc desktop install` 安装[桌面 App](docs/guides/desktop-companion.md)。Windows 仓库脚本使用 Git for Windows 的 Bash，详见[平台限制](docs/getting-started/installation.md#windows-支持范围)。

</details>

<details>
<summary>让现有 Agent 帮你安装和配置</summary>

把下面的提示词发给你的 Agent。

```text
请按 https://github.com/ZataZhang/keda/blob/main/docs/getting-started/installation.md 安装 KedaCode。
先检查系统、现有 kc、Git、gh 和 Agent CLI，不读取或输出密钥。保留已有可用安装。
请确认我要接入的仓库和执行器。只安装 CLI 时，用 kc --version 和 kc --help 验证即可。
接入仓库时，先检查 Git 状态和已有配置。新仓库先运行 kc init --dry-run，
说明本地文件、用户级 Skills 和 GitHub 标签的变化，得到确认后再初始化。不要覆盖已有配置。
用 kc agent setup --local --dry-run --json 检查执行器，经确认后只写本机的仓库覆盖。
不要启动守护进程、执行队列、创建 Issue 或 PR。最后汇报安装版本、配置与未验证项。
```

</details>

### 02　接入 GitHub 仓库

进入要交付任务的本地 Git 仓库。准备好 Git、已登录的 GitHub CLI（`gh`）和至少一个已授权的执行器 CLI。先检查环境并预览初始化计划。

```bash
gh auth status
kc init --dry-run
```

如果尚未登录 GitHub，先运行 `gh auth login -h github.com`。确认计划后运行 `kc init`。它会写入仓库配置 `.kedacode.toml`、维护 `.gitignore`、登记仓库、安装用户级 Skills 并尝试同步 GitHub 标签。**已有配置的仓库可跳过初始化。**

```bash
kc init
kc agent setup --local --dry-run --json
```

检查当前实现阶段的执行器和本机候选。若已有合适的配置，直接进入下一步。要为本机的这个仓库指定 Codex，可运行 `kc agent setup --local --agent codex --yes`。个人覆盖写入 `.kedacode.local.toml`。发现可执行文件只说明它在 PATH 中，登录状态和模型权限仍需单独确认。

### 03　运行第一个 Issue

下面以当前仓库中已开放的 Issue `42` 为例。请替换为实际编号。Issue 正文可以直接描述需求、复现步骤和验收条件。已有 PRD 的项目也可以从 PRD 创建 Issue。

```bash
kc issue list --state open
kc run --issue 42 --dry-run
```

确认目标、执行器和仓库的验证命令后，再开始实际交付。这一步会调用 Agent，可能修改远端 Issue、推送分支并创建 PR。

```bash
kc run --issue 42 --progress
```

<details>
<summary><strong>从 PRD 创建任务、运行队列或启动守护进程</strong></summary>

**`kc run` 必须指定目标。** 点名执行不要求 `agent/ready` 标签，仍需满足认领条件。队列模式只挑选符合条件的就绪任务。以下入口按需选择。

| 目的 | 命令 |
|---|---|
| 从 PRD 创建 Issue 并加入就绪队列 | `kc issue create tasks/pending/example.md --ready` |
| 运行已关联 Issue 的 PRD | `kc run tasks/pending/example.md` |
| 预览当前仓库的就绪队列 | `kc run --all-ready --dry-run` |
| 单次轮询，最多处理一个就绪任务 | `kc run --all-ready --max-issues 1` |
| 持续轮询并监督 PR（macOS / Linux） | `kc daemon run` |

</details>

## 任务交接

以修复文件下载为例。Agent 已经开始工作，你才想起本地使用 MinIO，生产环境使用 OSS。打开另一个终端，先查进度，再把遗漏的验收要求写回 Issue。

```bash
kc logs --issue 42
kc handoff --issue 42 --message "请分别验证 MinIO 和 OSS 的预签名下载"
```

如果还需要改派，改用下面这条命令指定下一位执行器。

```bash
kc handoff --issue 42 --agent codex --message "请接手复核下载链接并补充验证证据"
```

### 改派何时生效？

**收到回执时，改派指令已写入 Issue，原执行器仍会继续工作。** 只有后续符合条件的实现调用读取这条指令时，Codex 才会接手。`kc handoff` 本身不会中断当前调用，也不会自动启动新一轮复核。

<img src="assets/diagrams/kc-handoff.svg" width="100%" alt="你向 KedaCode 请求改派并收到写入回执。原执行器照常返回结果。若后续实现调用读取改派指令，KedaCode 再把任务交给 Codex。">

默认 PR 流程会创建 Draft PR。独立校验、审查和自动修复取决于仓库配置。守护进程中的监督器会跟进 CI 和评论，合并权限及自动化范围由仓库策略决定。详见 [Issue 交付指南](docs/guides/agent-runner.md)。

<details>
<summary><strong>遇到失败或阻塞？按阶段恢复任务</strong></summary>

| 现象 | 下一步 |
|---|---|
| 找不到某个阶段需要的执行器 | 用 `kc agent list` 核对可用 CLI，按[生命周期配置](docs/guides/lifecycle-agent-matrix.md)检查对应阶段和预设。 |
| 守护进程中的任务失败或阻塞 | 用 `kc daemon status` 查看进程，`kc daemon failures --days 14` 汇总近期记录，再查对应 Issue 日志。 |
| 触及禁止修改的路径 | 核实并解决阻塞原因后，用 `kc blocked-continue --issue 42` 继续。 |
| 已完成实现，但推送或发布 PR 失败 | 先核对远端状态，再用 `kc recover --issue 42` 恢复发布，避免重新实现。 |

保留仍在执行的任务和 WIP 检查点。清理前用 `kc worktree cleanup --dry-run` 预览。仅在 Issue 已关闭、远端分支已删除、工作树干净，且分支已合入远端基线或对应 PR 已合并时，确认候选后再执行 `kc worktree cleanup --yes`。详见[交付与恢复指南](docs/guides/agent-runner.md)。

</details>

## 设计理念

### 自我淘汰型软件 · Self-Obsoleting Software

> **我们希望构建一款能够自我淘汰的软件。它有能力证明自己的价值，也有勇气证明自己已经不再被需要。**

| 理念 | 核心问题 |
|---|---|
| **自我进化（Self-Evolution）** | 从真实任务的失败和返工中，能看出 KedaCode 还缺少哪些能力？ |
| **自我评估（Self-Evaluation）** | 有哪些证据表明某项功能提高了交付质量，或降低了交付成本？ |
| **自我淘汰（Self-Obsolescence）** | 在哪些模型和场景下，可以证明某项功能已经不再需要？ |

我们不把 KedaCode 的长期价值押在 AI 永远不够聪明这个前提上。随着模型变强，KedaCode 应该能用证据回答一个问题：自己的哪些功能已经可以拿掉了？

每当模型升级，我们希望用同一批真实任务做[配对评测](docs/dev/evaluation-ablation.md)，分别启用和关闭某项功能。如果在特定模型和场景下，去掉它仍能稳定达到同样的交付质量，无需更多人工接管，且每次合格交付的成本没有上升，这项功能就可以在该场景中退役。

我们把这样的退役也视为一次产品进步。

### 尊重模型的能力边界

KedaCode 不追求让所有模型解决所有问题。我们关心的是，团队用自己选定的模型完成真实任务时，能否少犯错、少接管，降低每次合格交付的成本。

有些问题，换一个更合适的模型就能解决。我们不会为了弥补个别模型的不足，持续给所有人增加流程和维护成本。

**模型越强，软件应该有机会变得越简单。**

## 评估交付效果

我们关注**验收通过率相当时，每次合格交付需要多少成本**。模型费用要计入失败、重试和返工，另看端到端耗时、人工接管次数和主动处理时间。

### 两次失败后，还值得再试一次吗？

下面两种情况的前两次检查完全一样。同一个 pytest 用例报错，只有耗时在变。原策略可能用完 5 次检查预算。新策略在预算允许时再确认一次。

<img src="assets/diagrams/kc-replay.svg" width="100%" alt="离线回放结果：持续失败时检查次数从 5 次降到 3 次。第 3 次恢复的任务仍能通过后续复验并交付一次。">

**读图**　叉号表示检查失败，对勾表示恢复。第 3 次仍然失败时，新策略省下两次重复检查。若第 3 次恢复，任务仍可继续交付。

这是[固定故障回放的结果](tasks/archive/P1-BUG-20261214-132704-recover-checks-by-progress.md#final-reconciliation)，仅适用于图中的场景。线上成本和人工接管率还要用真实任务衡量。

### 如何复验

- **比较交付方式。** 在有评测题集的源码仓库运行 `kc eval suites --json`。用[配对评测](docs/dev/evaluation-ablation.md)比较原生 Codex、开启或关闭 PR 前审查的 KedaCode，在相同时间预算下观察差异。
- **比较故障恢复策略。** 在 macOS 或 Linux 上用 [`kc eval replay`](docs/architecture/runner-behavior-eval.md) 对两个可信的本地提交回放相同的故障序列，无需调用真实模型。回放能发现提前停止或重复检查，实际节省的人工时间还要回到真实任务中衡量。

## 配置与扩展

[产品边界](docs/project/product-boundaries.md) · [安装指南](docs/getting-started/installation.md) · [Agent Runner 指南](docs/guides/agent-runner.md)

| 工作 | 入口 |
|---|---|
| 直接与执行器对话 | 在交互终端中输入 `kc` 或 `kc session` 进入默认执行器的原生界面。用 `kc session --agent codex` 临时指定执行器。 |
| 管理多个仓库 | `kc registry list` 查看登记结果。用 `kc issue list --repo-id <id>` 选定仓库，或用 `--repo` 指定路径。 |
| 配置执行器 | `config.toml` 提供基础设置，`.kedacode.toml` 保存仓库约定，`.kedacode.local.toml` 保存个人覆盖。密钥通过环境变量或本地环境文件注入。见[配置说明](docs/guides/configuration.md)和[模型预设](docs/guides/model-presets.md)。 |
| 接入主 Agent 或脚本 | 用 `kc schema --json` 查询当前安装版本的命令、参数和退出码。支持机读输出的命令可加 `--json`，例如 `kc issue list --state open --json`。详见[机读契约](docs/guides/agent-runner.md#面向-agent-的机读契约)。 |
| 管理 Skills | `kc skill install --dry-run` 预览用户级安装。`prd` 和 `code-reviewer` 来自远程模板，`kedacode-operator` 随包提供。见[Skill 生命周期](docs/guides/skill-lifecycle.md)。 |
| 组织复杂任务 | 从[想法收件箱](docs/guides/idea-inbox.md)整理 [PRD](docs/guides/prd-standard.md)，按需配置[工作流](docs/guides/configurable-workflows.md)与[审查流程](docs/guides/review-workflow.md)。 |
| 定期执行与经验复用 | `kc loop` 管理[周期任务](docs/guides/loop.md)，`kc memory` 查看和管理本地 Loop 记忆。 |
| 验证界面 | 在受管的可写 Agent 调用中使用 [`kc browser`](docs/guides/browser-validation.md) 操作浏览器并留存证据。 |

## 社区与反馈

欢迎使用中文或英文。安装和使用问题到 [Q&A](https://github.com/ZataZhang/keda/discussions/categories/q-a)，新想法到 [Ideas](https://github.com/ZataZhang/keda/discussions/categories/ideas)，工作流和交付故事可发到 [Show and tell](https://github.com/ZataZhang/keda/discussions/categories/show-and-tell)。也可以查看[公告](https://github.com/ZataZhang/keda/discussions/categories/announcements)或参与[综合讨论](https://github.com/ZataZhang/keda/discussions/categories/general)。

有复现步骤或明确验收示例时，请[创建 Issue](https://github.com/ZataZhang/keda/issues/new/choose)。公开反馈前请先脱敏，疑似漏洞请[私下报告](SECURITY.md)。首次参与请参阅[贡献指南](CONTRIBUTING.md)和[社区行为准则](CODE_OF_CONDUCT.md)。

## 参与开发

以下步骤用于修改 KedaCode 源码。准备 Python 3.11+、[uv](https://docs.astral.sh/uv/) 和 [just](https://github.com/casey/just)。运行前端或浏览器测试还需要 Node.js 和 pnpm。

```bash
git clone https://github.com/ZataZhang/keda.git
cd keda
uv sync --all-extras
uv run pre-commit install
uv run kc --help
```

源码开发可用 `uv run kc` 调用当前检出的版本。需要全局可编辑安装时，在仓库根目录运行 `uv tool install --reinstall --editable .`。可选依赖组 `db`、`llm`、`backup` 分别提供数据库驱动与迁移、模型集成和云备份支持。

| 任务 | 命令 |
|---|---|
| 创建独立开发工作树 | 在主工作树运行 `just worktree feature-example` |
| 启动后端与 Console 开发服务 | `just run`。如需管理平台，在另一个终端用 `just run frontend` 单独启动。 |
| 停止当前工作树的开发服务 | `just down` |
| 将 Console 前端改动同步到本地静态目录 | `just console-sync` |
| 本地核心测试 | `just test`。全量通常交给 CI，需要本地全量诊断时用 `just test all`。 |
| 浏览器冒烟测试 | 首次运行 `just e2e-install`，再运行 `just e2e smoke`。见 [Playwright 指南](tests/playwright-e2e/README.md)。 |
| 预览和构建文档 | `just docs-serve`、`uv run mkdocs build --strict` |

后端分为 `api`、`core`、`engines` 和 `infrastructure` 四层。`api` 只依赖 `core`，`core` 负责用例编排和实现装配。改动前请阅读[系统设计](docs/architecture/system-design.md)、[工程规范](docs/ai-standards/index.md)、[测试策略](docs/ai-standards/testing.md)和[工具说明](docs/ai-standards/tooling.md)。

## 许可证与项目说明

KedaCode 使用 [Apache License 2.0](LICENSE)。本项目与 CNCF 的 KEDA（Kubernetes 事件驱动自动扩缩）无关。

## 致谢

- [FastAPI](https://github.com/tiangolo/fastapi) · [Typer](https://github.com/tiangolo/typer) · [Rich](https://github.com/Textualize/rich) — 后端 & CLI 栈
- [uv](https://github.com/astral-sh/uv) · [just](https://github.com/casey/just) — 工具链
- [MkDocs Material](https://github.com/squidfunk/mkdocs-material) — 文档站
- [Anthropic Claude](https://www.anthropic.com/) · [OpenAI Codex](https://openai.com/) — 驱动 `kc` 的 AI Agent

---

<p align="center"><a href="#快速开始">快速开始 ↑</a>　·　<a href="https://github.com/ZataZhang/keda/issues">反馈问题</a>　·　<a href="https://github.com/ZataZhang/keda/releases">版本发布</a></p>
