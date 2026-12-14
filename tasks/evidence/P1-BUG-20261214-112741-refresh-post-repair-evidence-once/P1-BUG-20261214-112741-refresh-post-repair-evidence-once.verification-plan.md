# 验证计划

## 范围

- RV-1：共享修复路径将推送的 `desired_sha` 传给证据发布；仅当成功验证的本轮新建或更新材料时发布；发布前核对开放 PR 分支/head，且上传后再核对。
- RV-2：running rework 的普通修复只由共享路径刷新；rebase 仍由原外层刷新。
- RV-3：PR 前进或证据评论写入失败时不发布错版评论、不回滚已推送修复；日志不泄漏凭据。

## 定向命令

```bash
uv run pytest -o addopts= -q tests/test_pr_supervisor_repair.py tests/test_pr_supervision_nodes.py tests/test_agent_runner_rework_guard.py tests/test_agent_runner_validation.py
just test all
uv run mkdocs build --strict
```

逐项命令和保存输出见本目录的 `evidence.json`。每条单项 pytest 命令均在 300 秒内自终止。各项 negative control 在临时 backend 副本中注入回归，单项 pytest 按预期 exit 1；正向树的对应命令通过。

## 验证限制

PRD 定义的必选 real entry 是隔离环境中的 `kc daemon run`，并要求真实临时 Git/裸远端、SQLite、受控 GitHub 传输、外部执行器边界、独立进程读回，以及先红负控后绿正例。本轮只完成了真实 Git 逻辑之外的 pytest 处理器/发布器测试；未搭建该 daemon 场景，未执行负控，也未取得 PR 评论原文或证据分支读回。因此 RV-1 至 RV-3 的 PRD 验收仍开放，测试日志不能替代这些验收。

## 失败定位顺序

先看修复 SHA 与 PR head，再看 running rework 发布次数，最后检查证据上传、评论写入和脱敏告警。完整 daemon 场景完成后需将日志及远端读回绑定最终代码树并重跑独立验证。
