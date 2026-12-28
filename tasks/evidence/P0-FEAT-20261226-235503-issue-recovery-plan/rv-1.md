# 本地取证恢复与并发确认

候选版本为 92bab62e 上的未提交工作树。运行 `uv run pytest -o addopts='' -s -q tests/test_recovery_selection.py`。演示文件 `demo.mp4` 是本次隔离 CLI 输出的字幕回放，非线上录屏。GitHub 为 mock，未验证线上行为。

父子图由测试夹具通过实际工作流构造，故障步骤受控。原检查、实现和取证历史在确认前后一致。远端草稿始终为 71，两次单项确认只有一次实际校验。再次批量确认读取原回执。修改忽略目录内的证据内容会使回执不可复用，旧计划退出 5。回执只能供重获执行权的原取证节点复核，不能替代独立验证或授权重新排队。

## 运行摘要

```text
kc recover --all-failed --dry-run exit 10 []
kc recover --issue 42 --dry-run exit 10 []
   [('prepare', 'succeeded'), ('implement', 'succeeded'), ('check', 'succeeded'), ('prd', 'succeeded'), ('evidence', 'failed')]
   resume_evidence draft 71 safe True 0787b418a3d555b21d6d8c01
kc recover --all-failed --safe-only --apply-plan selection.json exit 5 ['计划已变化，请重新预览。']
kc recover --all-failed --safe-only --apply-plan selection.json exit 5 ['计划已变化，请重新预览。']
kc recover --all-failed --safe-only --apply-plan selection.json exit 5 ['评论回执尚未查清，停止派发。']
kc recover --issue 42 --apply-plan 0787b418a3d555b21d6d8c01 exit 5 ['任务正由其他执行者持有。']
kc recover --issue 42 --apply-plan 0787b418a3d555b21d6d8c01 exit 0 ['已复查本地证据，独立验证仍待执行。']
kc recover --all-failed --safe-only --apply-plan selection.json exit 0 ['已读取上次本地校验回执，未重复执行。独立验证仍待执行。']
kc recover --issue 42 --diagnose exit 0 []
   [('prepare', 'succeeded'), ('implement', 'succeeded'), ('check', 'succeeded'), ('prd', 'succeeded'), ('evidence', 'failed')]
   resume_evidence draft 71 safe True 0787b418a3d555b21d6d8c01
SQLite [('issue_comment', 'confirmed', '902'), ('local_evidence_check', 'confirmed', None)]
gh POST 1
kc recover --all-failed --safe-only --apply-plan selection.json exit 5 ['计划已变化，请重新预览。']
.
2 passed in 48.23s
```

尚未验证从真实实现器失败到独立验证入口的完整链路。这里的回放与辅助断言不足以勾选完整 PRD 验收。
