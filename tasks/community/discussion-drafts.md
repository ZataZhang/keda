# KedaCode 首批 GitHub Discussions 草稿

每节是一篇独立草稿。发布前检查链接，首篇适合置顶。中文和英文回复均欢迎。

## Announcements · Welcome to KedaCode！你想把哪个 Issue 交给 Agent？

KedaCode 让 Claude Code 或 Codex 在本地独立工作树处理 GitHub Issue。你可以看进度、补充要求，最后在 Draft PR 里检查改动和测试结果。我们想弄清楚，哪些步骤确实减少了人工接管，哪些步骤可以省掉。

第一次来？从[安装指南](https://github.com/ZataZhang/keda/blob/main/docs/getting-started/installation.md)开始。使用问题去 [Q&A](https://github.com/ZataZhang/keda/discussions/categories/q-a)，产品建议去 [Ideas](https://github.com/ZataZhang/keda/discussions/categories/ideas)，实践案例去 [Show and tell](https://github.com/ZataZhang/keda/discussions/categories/show-and-tell)。疑似漏洞请[私下报告](https://github.com/ZataZhang/keda/security/advisories/new)。

欢迎留下一句话，告诉我们你最想交给 Agent 的任务，以及合并前你一定要亲自检查的东西。

What would you delegate to an agent, and what would you still check yourself? Feel free to reply in English or Chinese.

## General · 你如何分配 Claude Code 和 Codex 的工作？

同一个 Issue，有人让一个 Agent 从头做到尾，有人把实现和复核分开。想听一个你最近真的做过的例子。

谁先动手？第二个 Agent 从哪里获得上下文？交接时最容易丢掉的是需求、代码状态，还是测试结果？只用一个 Agent 也欢迎分享原因。请省略项目名和私有代码。

## Show and tell · 用 KedaCode 开发自己，为什么要回放一次失败？

[Issue #602](https://github.com/ZataZhang/keda/issues/602) 遇到一个评测难题。连续两次检查失败之后，第三次可能仍然失败，也可能恰好恢复。单看谁重试得少，会把提前放弃当成进步。

这个任务留下了 [KC 工作草稿 #605](https://github.com/ZataZhang/keda/pull/605)。最终合入的 [PR #607](https://github.com/ZataZhang/keda/pull/607) 增加了 `kc eval replay`。它让两个本地版本遇到相同故障，再独立核对检查与交付结果。这个 PR 保留了原有恢复策略。

如果你来设计下一道回放题，会选哪种「看起来失败了，其实值得再等一下」的场景？

## General · 哪一次你不得不中途接管 Coding Agent？

我们正在收集可以用测试数据重现的中断案例。三行就够了。

- 我原来希望 Agent 完成……
- 它停在了……，当时我看到的信号是……
- 我手动做了……，之后任务才继续或安全停止。

不用贴完整日志。请删掉账号、路径、仓库地址和凭据。涉及越权或信息泄露的情况请走[私密报告](https://github.com/ZataZhang/keda/security/advisories/new)。

## Ideas · 下一步最值得减少哪一次人工操作？

[路线图](https://github.com/ZataZhang/keda/blob/main/ROADMAP.md) 目前优先关注中断恢复。如果只能先改一处，你会选电脑唤醒后恢复任务、额度耗尽时停止重复尝试，还是修复后自动更新审查证据？也可以提出别的场景。

请告诉我们最近一次发生时你做了什么，以及你希望下次看到什么结果。我们会据此判断哪些问题可以写成有明确验收示例的 Issue。
