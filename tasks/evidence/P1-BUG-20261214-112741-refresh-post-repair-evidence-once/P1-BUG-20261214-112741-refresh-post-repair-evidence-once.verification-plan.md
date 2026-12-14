# 验证计划

## 范围

- RV-1：真实 `kc daemon run` 经监督决策、修复执行、Git A→B push、证据发布；fresh gh 进程和裸远端读回 B 评论、材料及唯一新增记录。补充同长度替换且恢复 mtime 的对抗用例。
- RV-2：daemon 接手 running rework，验证共享修复路径只上传一次、完成记录绑定 B；处理器对照保留 rebase 外层刷新。
- RV-3：daemon 修复推送 B 后由另一个 Git writer 推到 C，fresh readback 确认保留完成记录且无错版评论或证据分支 push；另用裸远端 update hook 拒绝证据引用，与允许上传的独立仓库比较 Trace2 退出码、远端 B、评论、标签、PR 正文、检查和告警。定向检查评论失败、上传期间前进及 claim guard。

## 可复现命令

逐项自终止命令、预期红控和关联输出在 `evidence.json`。Real-entry scripts 位于本目录 `scripts/`，使用临时裸 Git remote、隔离 SQLite/仓库状态、fail-loud `gh` 传输 shim 和确定性外部 Agent fixture。命令从仓库根运行：

```bash
uv run python tasks/evidence/P1-BUG-20261214-112741-refresh-post-repair-evidence-once/scripts/negative_control.py --item 1 --fault metadata_only
uv run pytest -o addopts= -q tests/test_pr_supervisor_repair.py::test_execute_repair_publishes_once_with_the_sha_sent_to_push tests/test_pr_supervisor_repair.py::test_execute_repair_skips_unchanged_evidence_from_before_the_repair tests/test_pr_supervisor_repair.py::test_execute_repair_detects_same_size_evidence_change_with_restored_mtime tests/test_agent_runner_validation.py::test_repair_evidence_publishes_matching_pr_head_once tests/test_agent_runner_validation.py::test_repair_evidence_refuses_mismatched_pr_head_before_upload tests/test_pr_supervisor_repair.py::test_repair_preserves_claim_loss tests/test_agent_runner_validation.py::test_build_evidence_comment_uses_structured_rendering
uv run python tasks/evidence/P1-BUG-20261214-112741-refresh-post-repair-evidence-once/scripts/rv1-real-daemon.py
uv run python tasks/evidence/P1-BUG-20261214-112741-refresh-post-repair-evidence-once/scripts/rv2-real-daemon.py
uv run python tasks/evidence/P1-BUG-20261214-112741-refresh-post-repair-evidence-once/scripts/rv3-real-daemon.py
uv run python tasks/evidence/P1-BUG-20261214-112741-refresh-post-repair-evidence-once/scripts/rv3-upload.py
```

其他 RV 的正反命令见 manifest。负控脚本只复制并修改临时 backend 源码，不修改生产目录；其 exit 1 表示嵌套 pytest 按预期变红。

## 判定与限制

三个场景均读取脚本执行时的宿主提交、提交树和修复相关源码及测试的差异摘要。最终复跑要求工作区干净，摘要对应空差异。A、B、C 由场景的临时仓库生成，不能当成交付 PR 的提交。每次重放只比较本次生成的引用。

第一组同时核对 A 的旧材料仍在、B 的评论恰好一条且没有 A 的原文。另用 e8252497 重跑直接修复，观察缺少 head_sha 的警告与 B 评论缺失。第二组保留变基对照。第三组在上传前后、指纹计算和评论时注入认领失效，核对失权异常传回调用方。使用独立二次读取确认竞态结果。

外部 GitHub 和模型由受控进程代替。验证使用真实 daemon、SQLite、runner 工作区、Git 及裸远端。独立复核见同目录 verifier-report，人工项保留给用户。
