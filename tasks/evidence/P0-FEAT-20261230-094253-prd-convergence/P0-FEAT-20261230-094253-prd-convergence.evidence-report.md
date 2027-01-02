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

## 实现树逐项复核

1698513b 是运行器受验提交，4a41d859 仅变动证据。af8fedab 修复统计中没有覆盖的接管数据，已在该版本重验统计入口。下列为提交、树、两次 src 对象以及对比的全部非证据路径。验证脚本与运行器在两个版本间没有差异。

```text
af8fedabca208b6b642a4347314086a56cc341d5
c617485bb0ff0e60fbfbb96e8692bc5a1bfe8815
8259263dc1a0c69f2c413fa7c1ade3dfc6d42161
8259263dc1a0c69f2c413fa7c1ade3dfc6d42161
docs/architecture/prd-delivery-metrics.md
scripts/diagnostics/prd_delivery_metrics.py
tests/test_prd_delivery_metrics.py
91 passed in 0.46s
✅ just lint --full flag valid: fix/kc-convergence-budget @ af8fedab; skipping lint.
90 passed in 0.41s
INFO    -  Documentation built in 9.97 seconds
✅ just lint --full flag valid: fix/kc-convergence-budget @ af8fedab
```

## 未通过项

第二轮独立复核 REJECT，接管组补验发现远端标签变更与本机发现之间仍有在途写入。详见 rv-2.md 最后一节。尚未获人工裁决，不合并、不归档。
