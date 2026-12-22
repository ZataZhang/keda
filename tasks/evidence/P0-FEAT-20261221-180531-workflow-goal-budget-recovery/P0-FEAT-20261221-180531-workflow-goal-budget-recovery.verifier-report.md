# 执行预算与安全恢复 · 独立验证报告

verdict: PENDING — runner-owned independent verification

本文件是独立 verifier 的报告槽位。执行方已补齐五项真实入口证据，并在最终产品源码上复跑完整 manifest（6 个清单槽位块）为 6/6 PASS；`kc evidence check` 与发布期 `validate_evidence_manifest` 均通过。执行方不能代替独立 verifier 宣告 PASS，也不在本槽位预填 PASS。

清单槽位 6 说明（供独立复核核对，不是隐藏额外 oracle）：runner 的 `extract_realistic_validation_items` 把线上 Issue 正文 `## Realistic Validation` 尾部 `<!-- kc:attachments -->` 下的链接行 `- [tasks/workflow-agent-plan.md](...)` 计为第 6 项（可用 daemon 的 Python 直接调用该函数复现 `count=6`）。manifest 因此含 `item_number: 6` 块，真实验证该链接指向的 `tasks/workflow-agent-plan.md` 与 05 共同契约、PRD FR 标记和真实 CLI schema 的一致性（正负控文件 `rv-6-plan-contract.txt`、`rv-6-negative-control.txt`）；rv-1 至 rv-5 业务覆盖未做任何缩减。

独立复核需逐项回答：

1. 运行 ID、attempt、操作标识、预算与回执是否来自真实 CLI 和生产者，而非内部函数直调或预填记录。
2. 是否穿过执行权、真实进程、写入端点、中断、认领、只读核对、SQLite 提交和 fresh-process run-show。
3. 是否存在仍可让错误实现变绿的旁路，尤其是退出码代替状态、无操作身份重放、重复后继、取消后续写和重复计量。
4. 每个负对照是否先显示可区分的失败（`rv-*-negative-control.txt` 中退出码 1 与对应 `AssertionError`），再由正向样本证明通过。
5. 证据是否绑定实现 HEAD `ec84a474e7bf1ab57571faf1d7134c3fe84e739a` 与产品源码指纹 `product_source_sha256=ec166457236f5d41549ac71027f2d55d3fe31f8ba2fc01cc1c61500de0cca1aa`（10 个 `.txt` 内记录一致，且等于采集后当前 `src/backend` 树指纹）；PRD 仍由 runner 归档。

执行方额外说明（供独立复核重点检查）：

- 修复了共享 `SqliteWorkflowRunStore` 实例在嵌套父子运行认领时互相覆盖 `_claim_token` 导致父认领泄漏与父写入被拒的问题，现按 `run_id` 维护 `_claim_tokens`；释放保留无主墓碑以维持 `claim_version` 高水位。既有 `test_delivery_continuation.py` 等 9 条失败回归及新增隔离回归均已通过。
- 为满足 1000 非空行限制，表结构与行解析迁移到 `console_store_workflow_schema.py`，期限与激活计数 helper 迁移到 `workflow_budget.py`；四层依赖方向不变。

执行方入口：`P0-FEAT-20261221-180531-workflow-goal-budget-recovery.evidence-report.md`；结构化复跑：`evidence.json`。
