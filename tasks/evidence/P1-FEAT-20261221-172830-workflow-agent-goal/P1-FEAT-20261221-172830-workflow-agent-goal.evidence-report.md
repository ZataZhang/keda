# Goal 驱动验证报告

## 人审导航 / Human Review Navigation

| 呈递 | 打开方式 | 执行侧已核对的值 |
| --- | --- | --- |
| rv-1 真实 dsh 同会话补件 | `cat tasks/evidence/P1-FEAT-20261221-172830-workflow-agent-goal/rv-1-review.txt`；集中入口 `just prd review P1-FEAT-20261221-172830-workflow-agent-goal.md` | 一次激活、两次同会话调用、周报保留随机值、下游一次 |
| rv-1 真实取消 | `cat tasks/evidence/P1-FEAT-20261221-172830-workflow-agent-goal/rv-1-cancellation.txt` | 取消状态经新进程回读，仅一次调用、无下游 |

没有产品图形界面变更，因此没有截图或主演示录屏。PR 与远端 CI 由 runner 后续发布流程处理；本报告不预先声称它们通过。

## 验证边界与最终复跑

每项均使用隔离临时 Git 仓库、真实 kc CLI、SQLite 和真实执行器。新进程 `run-show`、只读数据库及磁盘文件提供独立回读。没有 TestClient、预填运行表或替代产品判断。真实模型仅处理随机周报材料，不触达生产系统或真实业务数据。

最终运行 `.venv/bin/kc evidence check --evidence tasks/evidence/P1-FEAT-20261221-172830-workflow-agent-goal`，五项全部重新执行并通过：**Result: 5/5 passed**。耗时分别约 33、87、4、9、44 秒，均低于单项 300 秒门禁。以下观察来自这次最终复跑。

## rv-1 · 非 Codex 同会话补件、用量与取消

真实 dsh 0.2.2-rc.5：`write_activation_index=1`、`write_attempts=2`、`turn_count=2`、`driver=managed`。首轮 `resumed_session_id=null`，第二轮该值等于持久 `session_id`；续传提示不含首轮随机值，周报包含该值且非空。下游激活与计数均为 1。增量用量来自两个唯一事件，合计 89,914 tokens。

`rv-1-negative-control.txt` 记录同输入省略 Goal：只有一次 Agent 调用且周报缺失，不能满足正向断言。`rv-1-cancellation.txt` 记录另一真实运行从调用开始事件发起 `workflow cancel`，新进程状态为 `cancelled`，只有一次调用、无下游和周报。

## rv-2 · 双驱动可用时只选原生

真实 Codex 0.179.0 的显式 managed 对照先完成两轮，证明托管路径可用且有用量。随后 auto 的两种能力都为 `verified`，实际 `driver=native`、`native_turn_count=2`、`managed_invocation_count=0`。写入节点仅一次尝试和一次激活，周报包含随机值，下游一次。若错选 managed，驱动和账本断言会直接失败。

## rv-3 · 声明能力但未实测

Kimi 只有 `supports_resume` 声明。真实入口在启动前返回 `managed=unknown: 没有该驱动的真实 Goal 验收记录`，运行失败且调用账本为 0。`rv-3-negative-control.txt` 使用已验证 dsh，观察到两次真实调用，同一零调用断言按预期变红。

## rv-4 · 无 Goal 保留单次默认

真实 dsh 只报计划时，无 Goal 的运行仍只有一次 write 尝试、一次调用，`resumed_session_id=null`，没有 Goal 输出和周报。`rv-4-negative-control.txt` 启用 Goal 后出现两次调用和续传身份，同一单次断言按预期变红。旧语义的普通 success 边没有被本项偷偷改成缺件失败。

## rv-5 · 原生完成声明后仍缺件

真实 Codex 写出周报并自报完成，但 `reports/preexisting.md` 的外部故障注入恢复旧内容，使最终基线检查仍未变化。持久记录为 `driver=native`、`turn_count=3`、`corrected=true`、`stop_reason=missing_outputs`，缺件仅该文件，运行和节点均 `failed`，下游执行数为 0。两次外部恢复对应首轮和唯一一次纠正，没有第二次纠正。

`rv-5-negative-control.txt` 不恢复旧内容，真实补件成功并进入下游，同一缺件失败断言按预期变红。

## 自动化回归与文档

- `uv run pytest --no-testmon -q tests/test_workflow_goal.py tests/test_workflow_goal_recovery.py tests/test_workflow_completion.py tests/test_workflow_execution.py tests/test_workflow_cli_recovery.py tests/test_kedacode_operator_skill.py`：**153 passed**。
- `uv run mkdocs build --strict --site-dir "$(mktemp -d)"`：通过；仅有仓库既存的未导航原型提示。
- 从 `docs/guides/workflow-agent-goal.md` 提取 JSON 示例并交给真实定义校验器：`GOAL_GUIDE_EXAMPLE_PASS`。
- `python3 /Users/zata/.kimi-code/skills/prd/scripts/check_prd_structure.py tasks/pending/P1-FEAT-20261221-172830-workflow-agent-goal.md`：结构通过。
- `python3 /Users/zata/.kimi-code/skills/prd/scripts/check_human_review_checklist.py --fail-on-warning tasks/evidence/P1-FEAT-20261221-172830-workflow-agent-goal/human-review-checklist.md`：通过。
- `just prd review P1-FEAT-20261221-172830-workflow-agent-goal.md --print`：正确解析到本目录的人审清单。
- `uv run pytest --no-testmon -q tests/test_agent_spec_config.py`：**18 passed**。
- `uv run pytest --no-testmon -q tests/test_agent_runner_agent_invocation.py tests/test_agent_invocation_tracing.py`：**73 passed**。
- `just lint --full`：通过（在 `just test` 前置阶段实际执行）。
- `just lint --reuse`：通过，包含重复检测、架构与规范一致性检查。
- `git diff --check`：通过。

`just test`：**6693 passed, 3 skipped**（1079.49 秒），test/lint 标记均更新。独立代码审查入口曾在 240 秒超时且未给出结论，记为 REVIEW_INCIDENT / INCONCLUSIVE；诊断显示 Codex 等待 stdin EOF，后续 verifier 显式关闭 stdin 重试，不把输入通道故障当作产品缺陷或通过。

## 最终代码树身份

本次工作树基线 HEAD 为 `acba6b843859c975fe61c9ff6375e6ed4ea24d43`，Stack 上游 MERGE_HEAD 为 `93a9710c94444c9122296e67d373cc0227316898`（#702）。真实证据对应包含这些上游改动及以下 Goal 实现的当前工作树；不是只引用旧 Codex 原型。

关键文件 SHA-256：

```text
36e73012a7062f10d8c28121332e763ee7250d6fbaf6802ce1618445e7d64df8  agent_spec.py
6ccb93cde99136b103899546d54f2d97204f22d986b34eb0ffbfa569e87bf47c  workflow.py
e25a430b86125ccd609c994a189f987123a712a2bb22d24a7d481ed781a2ec81  workflow_goal.py
207e6826da697724bb698018b167a799a03ef0f23388954c8aa95597f3f66909  workflow_capability_executors.py
1bdd587b1e3c2510646d2304c4e563ba90c21d78761891f31615fee4176c1295  workflow_local_capabilities.py
e5db2c87e649ea22337efb390cdfbd0f221580e459f50e90b082163d29c62de0  test_workflow_goal.py
```

## Checks 与剩余限制

- WORKFLOW-001 · PASS：真实定义分别改变 strategy 和 Goal 开关，冻结快照、实际驱动、调用与后继一致。
- RECOVERY-001 / 005 · PASS：预算与停止原因保留逐项缺口，既有 153 项回归覆盖限制、进展和恢复。
- RECOVERY-009 · PASS：真实续传保持会话身份；测试另覆盖身份变化时进入待核对而非新会话。
- 未产生需要回传的新通用 Check；现有条目已覆盖本次风险。

证据只覆盖 Codex 0.179.0 和 dsh 0.2.2-rc.5 的标准 run 配置。真实模型样本不用于推断普遍成功率或成本；版本、权限或协议变化必须重新核验。Claude 2.1.317 的 OAuth 失败保持 unknown，未用替身冒充通过。
