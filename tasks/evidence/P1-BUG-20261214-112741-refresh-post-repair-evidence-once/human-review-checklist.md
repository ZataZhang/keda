# 修复后发布的证据对应哪一次提交

## 修复成功后只看本次提交的证据

对应 PRD §2 和 §9 Human-Confirmed。请核对直接修复的评论与新提交，并判断证据发布失败时是否同意保留代码修复和原审查条件。

> 核对 rv-1 的证据评论与新提交，并认可发布失败时保留修复及原签收条件。

在[本次 PR](https://github.com/ZataZhang/keda/pull/603) 最新的 Realistic Validation Evidence 评论中，先将开头的代码提交与 PR 当前提交比对。旧评论保留，代表当时的版本。进入本次评论所链接的证据分支后，在同一份材料中完成以下核对。

1. 打开 `rv-1-real-daemon.txt`，找到 `Direct supervisor repair head B`。与 `rv-1-comment.txt` 第一行 `head` 对照，两者须相同。每次演练生成的新提交可能不同。
2. 确认评论所引用的 `rv-1-direct-repair.txt` 展示下列本轮独有内容，且修复后各有一次上传和评论。

```text
RV-1-DIRECT-REPAIR-EVIDENCE-CONTENT
```

3. 打开 `rv-3-upload.txt` 对比 `rejected` 和 `control`。拒收组证据推送退出码为 1，证据评论为 0。正常组退出码为 0，证据评论为 1。两组均保留各自的修复提交、完成记录和原有人工审查条件。

这些 A、B、C 来自隔离仓库。真实 daemon、Git 与 SQLite 负责执行，外部模型和 GitHub 请求由受控进程应答。演练里的示例仓库地址不指向本次交付 PR。

## 回复方式

确认或指出不符合预期的版本、评论或失败行为。本文没有代签验收项。
