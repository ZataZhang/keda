# rv-1 安全评审和实现者身份

本次采用 #744 专用的节点插入夹具。隔离仓库的工单号为 77，PRD 使用 workflow-node-insert 路径。执行器和 GitHub 为本地替身，安装包中的 kc 负责工作流编排。夹具的 verifier 角色检验样例文件，不能代替本 PR 的独立验收。

旧指南整图编辑被拒绝，修订后的 apply 与 insert 均保留 implement.effective_agent。拒绝路径没有启动 check。批准路径里安全评审是 audit，check 和 verifier 的 builder 都为 implementer。通过新进程 run-show 核对执行顺序。

```text
git_tree=988b704e697c282b29a5a879ebbf13ac918ba5ce+worktree:d9d6cdadbd9758de3194f7165ce7e22e59dcea41e44491470fa8cda65480db74
new_wheel_sha256=bb85850f7aac9c1a2776a8dadce4e56300fe58fadbbdab37b56a27dc66ce2a33
OLD_APPLY_EXIT 2
CORRECTED_APPLY_EXIT 0
INSERT_BUILDER {'node': 'implement', 'output': 'effective_agent'}
APPLY_BUILDER {'node': 'implement', 'output': 'effective_agent'}
FAIL_RUN_ID b95638c2-6040-4575-b366-e15b2b08ee58
FAIL_NODES ['claim', 'implement', 'security-review']
PASS_RUN_ID d2949c3f-28f8-4db9-9fc8-953daa52551f
PASS_NODES ['claim', 'implement', 'security-review', 'check', 'verifier', 'gate', 'review', 'publish', 'wait_for_ci', 'supervisor']
AGENT_EXECUTORS ['implementer', 'audit', 'verifier']
AGENT_ROLES ['implementation', 'security_review', 'verifier']
RV1_OK
```

本地复跑命令为 `uv run python tasks/evidence/P1-FEAT-20261223-135746-workflow-node-insert/scripts/rv1_security_review.py`。本轮 rv-1-security-review.txt 的 SHA-256 为 `7a2b02c910c39240a55d1203394a455d85cbf9ca85b5680e967b4736f64384a5`。旧夹具结果不再作为本项证据。
