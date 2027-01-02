# 追加尝试的结果优先

2027-01-03，基线 fedcb6f5，代码 1698513b1d0ddf7813a65a8b8faa49dbd25538a8，树 412ea1ab49a71bb595fca954e528c3d9facc5980。隔离 macOS HOME，kc、Git 和 SQLite 使用真实进程，模型与托管端使用确定性替身。

goal_replay.py repeated 退出 1。两项重复缺口后出现新的 FR-3。独立 SQL 读取 run_records，首行不含旧的排查目标。原脚本同时断言最新入口仍缺验证在最终评论内，PR 仍为草稿，所有节点的 review_passed 均为假。四元组含义与第一组相同。

```text
repeated [(2, 0, 0, False), (2, 2, 0, False), (2, 2, 0, False), (1, 0, 0, False)]
latest only True
```
