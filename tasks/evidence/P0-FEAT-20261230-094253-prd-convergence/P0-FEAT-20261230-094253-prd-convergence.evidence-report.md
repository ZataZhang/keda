# 收敛行为验证

2027-01-03，基线 fedcb6f5，代码 1698513b1d0ddf7813a65a8b8faa49dbd25538a8，树 412ea1ab49a71bb595fca954e528c3d9facc5980。隔离 macOS HOME，kc、Git 和 SQLite 使用真实进程，模型与托管端使用确定性替身。

[FR-1 多项反馈](rv-1.md) · [FR-2 三组执行轨迹](rv-2.md) · [FR-3 末轮摘要](rv-3.md) · [FR-4 上游与中断工作树](rv-4.md) · [FR-5 统计](rv-5.md)

沿用既有诊断图、执行权和发布材料检查，未增加授权、轮数或依赖。文档及导航已更新。修复前真实反例为 tamper 退出 0 并发布草稿，修复后不再派发。冲突、接管、无进展不计为交付。以下为本地回归摘录，模型质量和真实成本收益未下结论。人审待确认。

```text
........................................................................ [ 94%]
....                                                                     [100%]
76 passed in 33.38s
133 passed in 22.65s
✅ just lint --full flag valid: fix/kc-convergence-budget @ 1698513b; skipping lint.
90 passed in 0.46s
INFO    -  Documentation built in 12.28 seconds
✅ just lint --full flag valid: fix/kc-convergence-budget @ 1698513b
```
