# 人审导航 / Human Review Navigation

[PR #823](https://github.com/ZataZhang/keda/pull/823) · [CI](https://github.com/ZataZhang/keda/pull/823/checks)

[观察与安全执行](rv-1.md) 对照关闭、持锁后释放、缺清单、补齐清单和重启。查看本地 demo.mp4 的脱敏日志回放。观察时零派发，开启后仅检查一次，发布仍按原流程授权。再查看[失败后换版](rv-2.md)与[等待中接管](rv-3.md)。

候选代码 2540ce05，独立 verifier 对三项分别 PASS，未代签人工验收。just test 93 项通过。实际入口 kc daemon 无需 run 子命令。三组都使用隔离的 Git、SQLite、仓库配置、调度与进程，gh 和模型使用替身。每组只在原交付后统计恢复引起的额外调用。

执行 `uv run kc eval replay --suite recovery-behavior --baseline 0c59f721 --candidate 2540ce05 --output-dir <新目录>`。八组基线和候选均通过，检查次数差均为零。固定样本未证明线上节省成本。继续按仓库观察后再决定是否开启，默认关闭。复用共享恢复检查与操作账本，无新增共享检查。
