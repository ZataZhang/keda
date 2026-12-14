# 验证计划

## 范围

- RV-1：真实 `kc daemon run` 经监督决策、修复执行、Git A→B push、证据发布；fresh gh 进程和裸远端读回 B 评论、材料及唯一新增记录。补充同长度替换且恢复 mtime 的对抗用例。
- RV-2：daemon 接手 running rework，验证共享修复路径只上传一次、完成记录绑定 B；处理器对照保留 rebase 外层刷新。
- RV-3：daemon 修复推送 B 后由另一个 Git writer 推到 C，fresh readback 确认保留完成记录且无错版评论或证据分支 push；另用裸远端 update hook 拒绝证据引用，与允许上传的独立仓库比较 Trace2 退出码、远端 B、评论、标签、PR 正文、检查和告警。定向检查评论失败、上传期间前进及 claim guard。

## 可复现命令

逐项自终止命令、预期红控和关联输出在 `evidence.json`。Real-entry scripts 位于本目录 `scripts/`，使用临时裸 Git remote、隔离 SQLite/仓库状态、fail-loud `gh` 传输 shim 和确定性外部 Agent fixture。命令从仓库根运行：

```bash
uv run python tasks/evidence/P1-BUG-20261214-112741-refresh-post-repair-evidence-once/scripts/negative_control.py --item 1 --fault metadata_only
uv run pytest -o addopts= -q tests/test_pr_supervisor_repair.py::test_execute_repair_publishes_once_with_the_sha_sent_to_push tests/test_pr_supervisor_repair.py::test_execute_repair_skips_unchanged_evidence_from_before_the_repair tests/test_pr_supervisor_repair.py::test_execute_repair_detects_same_size_evidence_change_with_restored_mtime tests/test_agent_runner_validation.py::test_repair_evidence_publishes_matching_pr_head_once tests/test_agent_runner_validation.py::test_repair_evidence_refuses_mismatched_pr_head_before_upload
uv run python tasks/evidence/P1-BUG-20261214-112741-refresh-post-repair-evidence-once/scripts/rv1-real-daemon.py
uv run python tasks/evidence/P1-BUG-20261214-112741-refresh-post-repair-evidence-once/scripts/rv2-real-daemon.py
uv run python tasks/evidence/P1-BUG-20261214-112741-refresh-post-repair-evidence-once/scripts/rv3-real-daemon.py
uv run python tasks/evidence/P1-BUG-20261214-112741-refresh-post-repair-evidence-once/scripts/rv3-upload.py
```

其他 RV 的正反命令见 manifest。负控脚本只复制并修改临时 backend 源码，不修改生产目录；其 exit 1 表示嵌套 pytest 按预期变红。

## 执行结果与限制

RV-1、RV-2、RV-3 daemon 正向场景均已重跑并通过，证据记录相同的修复源 diff SHA-256。所有必需负控已在该源码上重跑并变红，对应正向测试通过。shim 仅替代外部 GitHub CLI 网络接口，Agent 使用确定性 fixture；daemon、队列、runner worktree、Git 提交/推送、证据分支和 fresh-process 读回执行真实代码。

独立工作树复核为 INCONCLUSIVE。正式复核须在 runner 提交后的干净 HEAD 复跑。执行侧与人工清单均留空。
