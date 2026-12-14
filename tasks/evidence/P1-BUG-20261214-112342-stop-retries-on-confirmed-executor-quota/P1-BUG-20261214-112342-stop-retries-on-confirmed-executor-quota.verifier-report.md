# 独立验证报告：执行器明确报出额度耗尽时停止原地重试

## 状态：未完成（真实入口验证阻塞）

未执行独立 verifier，因此本报告不声明 PASS。已收集的 red-green 探针验证生产分类函数和监督 use-case 编排，但没有覆盖 PRD 要求的 `kc run`、`kc daemon run`、隔离 Git 与 SQLite 状态读回。

## 已观察结果

- rv-1 分类基线对 mcode 中文 Token Plan 用量上限返回 false；当前实现返回 true。
- rv-2 基线候选链对两个候选各调用三次；当前实现各调用一次，失败摘要区分末位候选调用数与全链调用数。
- rv-3 当前实现识别真实错误，不把 `[agent tool]` 引用或裸 2056 作为额度信号。
- 定向测试 266 项通过；本地核心档 88 项通过、91 项未选；`just ci-local` 和严格文档构建通过。

## 未解决的验证问题

PRD §7.6 的 R2 真实入口 oracle 要求临时 HOME、真实 Git 与 SQLite、受控 gh、执行器子进程、调用身份探针和新进程读回。本轮没有完成该隔离 harness，也没有独立 verifier 复核。因此 §9 Behavior、Validation 与 Documentation Acceptance 中尚未被直接证据覆盖的项目保持未勾选，PRD 验收状态为 `⏸️ 验证阻塞`。

## 复核建议

继续按同目录 `verification-plan.md` 实施 rv-1 至 rv-3 的隔离入口复跑；每个场景先证明基线负控失败，再在最终代码树重跑修复路径，并将 evidence manifest 的命令交给 `kc evidence check` 自检。之后由独立 verifier 判定，不沿用本报告作为独立结论。
