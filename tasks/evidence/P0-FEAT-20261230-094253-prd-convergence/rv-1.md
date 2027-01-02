# 两个入口缺口同时交给实现者

2027-01-03，基线 fedcb6f5，代码 1698513b1d0ddf7813a65a8b8faa49dbd25538a8，树 412ea1ab49a71bb595fca954e528c3d9facc5980。隔离 macOS HOME，kc、Git 和 SQLite 使用真实进程，模型与托管端使用确定性替身。

执行 goal_replay.py batch。CLI 退出 0。检查同一份实收返工请求同时包含补齐入口示例和补齐退出说明，下一轮核实拿到原两个标识的消除记录。只创建一份草稿。下列各列依次为发现、重复、消除和复查是否通过。未以执行器自述替代独立验收。

```text
batch [(2, 0, 0, False), (0, 0, 2, True)]
repeated [(2, 0, 0, False), (2, 2, 0, False), (2, 2, 0, False), (1, 0, 0, False)]
```
