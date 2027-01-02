# 追加尝试的结果优先

2027-01-03，基线 fedcb6f5，代码 1698513b1d0ddf7813a65a8b8faa49dbd25538a8，树 412ea1ab49a71bb595fca954e528c3d9facc5980。隔离 macOS HOME，kc、Git 和 SQLite 使用真实进程，模型与托管端使用确定性替身。

goal_replay.py repeated 退出 1。两项重复缺口后出现新的 FR-3。独立 SQL 读取 run_records，首行不含旧的排查目标。原脚本同时断言最新入口仍缺验证在最终评论内，PR 仍为草稿，所有节点的 review_passed 均为假。四元组含义与第一组相同。

```text
repeated [(2, 0, 0, False), (2, 2, 0, False), (2, 2, 0, False), (1, 0, 0, False)]
latest only True
```

## 缺少最新依据

在追加轮将外部评审结果换成 UNKNOWN，没有提供缺口、目标或方法。独立读取最终摘要首行，保留尚未核实的事实，不沿用旧的排查目标。检查四轮均未通过且草稿未合入。

```text
failed 首要缺口：prd_delivery · PRD delivery check failed. 尚未核实实现已落地，先完成可独立验证的交付物，保留 WIP。。诊断后追加 1 次尝试仍失败，停止自动恢复。
reviews [False, False, False, False]
PR [(True, None)]
```
