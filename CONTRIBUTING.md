# Contributing to KedaCode · 参与贡献

English and Chinese are welcome. 欢迎用中文或英文参与。第一次贡献可以从补充复现步骤、修正文档或分享脱敏的失败案例开始。

| What you have · 你想做什么 | Where to start · 入口 |
| --- | --- |
| Installation or usage question · 使用求助 | [Q&A](https://github.com/ZataZhang/keda/discussions/categories/q-a) |
| A workflow or a delivery story · 分享实践 | [Show and tell](https://github.com/ZataZhang/keda/discussions/categories/show-and-tell) |
| A proposal with open questions · 讨论想法 | [Ideas](https://github.com/ZataZhang/keda/discussions/categories/ideas) |
| A reproducible bug or a scoped change · 缺陷或具体改进 | [Search issues](https://github.com/ZataZhang/keda/issues) and [open a report](https://github.com/ZataZhang/keda/issues/new/choose) |
| A possible vulnerability · 安全问题 | [Report privately · 私下报告](SECURITY.md) |

Read the [Code of Conduct](CODE_OF_CONDUCT.md). Remove tokens, private URLs, local paths, personal data and proprietary code from examples. A short description of where you took over a task is more useful than a raw agent transcript.

## Your first pull request · 第一次提交 PR

1. Check for an existing issue or PR. For larger changes, discuss the expected outcome and one acceptance example before coding. Small corrections can go straight to a PR.
2. Fork the repository, clone your fork and create a branch. For parallel work in an existing checkout, use `just worktree my-change` and enter the directory it prints.
3. Install Python 3.11+, [uv](https://docs.astral.sh/uv/) and [just](https://github.com/casey/just). UI development also needs Node.js and pnpm.

```sh
uv sync --all-extras
uv run pre-commit install
uv run kc --help
```

4. Keep the change focused. Run a targeted test and `just test` for code changes. For docs, check links and run `uv run mkdocs build --strict`. Use a test repository you control for live agent runs. These can incur model charges and write to GitHub.
5. Open a PR against `main`. Describe the user-visible outcome, link related issues and include commands, results and anything untested. Review agent-generated changes yourself. For UI work, distinguish a component preview from a real application run.

较大改动请先沟通范围和验收示例。请在自己的 fork 中开发，提交前自行审阅 Agent 生成的改动。代码改动运行针对性测试和 `just test`，文档改动检查链接并严格构建。PR 中附上实际验证结果和未验证项。

See [开发环境](README.md#参与开发), [工程规范](docs/ai-standards/index.md) and [测试策略](docs/ai-standards/testing.md). Use English Conventional Commits, for example `docs(cli): clarify when handoff takes effect`. Maintainers decide which issues to schedule. Filing an issue does not authorize an agent run.
