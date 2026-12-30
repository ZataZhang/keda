## 人审导航 / Human Review Navigation

| 审查项 | 实际呈递与打开方式 | 已交叉核对的预期值 |
| --- | --- | --- |
| rv-1：首轮缺来源，第二轮通过 | [rv-1-review.txt](rv-1-review.txt)；`open "tasks/evidence/P1-FEAT-20261221-180531-workflow-bounded-loop/rv-1-review.txt"` | 「人审摘要」：collect=1、draft=1、review=2、revise=1、deliver=1；两个文件计数均为 1；第二轮 exit_reason=complete |

执行方已把上述摘要与新进程 `run-show` 原始回读、Agent 进程探针和循环外文件计数交叉核对。PR/CI 链接由 runner 发布后补充；本地证据不要求启动应用。其余四项为 verifier 导向，按 PRD 约定不在人审导航逐项展开。

## 交付身份

- Issue：#704，工作流 Loop 分组与有界返工。
- HEAD：`6a1bff4531dee2ed7a4f538df6170f04f050f6e2`。
- 最终 RV source diff SHA-256：`e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855`（修复提交后的干净源码树）。
- `kc evidence check --evidence tasks/evidence/P1-FEAT-20261221-180531-workflow-bounded-loop`：5/6 通过，rv-6 在 300 秒时超时，底层脚本随后通过全部五项检查。
- 真实边界：kc CLI、临时 Git 仓库、SQLite、冻结定义、调度进程和原子后继事务。外部 Agent 与 GitHub 使用确定性本地进程夹具，未接触真实业务数据。

## rv-1：缺件后只返工一轮

- 正向原始证据：`rv-1-review.txt`；命令摘要：`rv-1-command.txt`。
- 实际结果：`succeeded`；collect=1、draft=1、review=2、revise=1、deliver=1，第二轮 `exit_reason=complete`。
- 返工输入含 `loop_id=writing-review`、`iteration=2`、首轮 review execution ID 和结构化 sources 缺口；修订后再复核，未重新收集。
- 负控：`rv-1-negative-control.txt` 记录不存在的检查可执行文件使实际激活只剩 collect/draft/review 各一次，正向次数断言以 `AssertionError` 变红，证明工具故障不会返工。

## rv-2：首轮完成不返工

- 正向原始证据：`rv-2-first-complete.txt`；命令摘要：`rv-2-command.txt`。
- 实际结果：第一轮 verdict=complete，review=1、revise=0、deliver=1，Agent 探针只有 draft。
- 负控：`rv-2-negative-control.txt` 记录换入返工样本后出现 review=2、revise=1，首轮完成断言变红。

## rv-3：第二轮仍缺件停在上限

- 正向原始证据：`rv-3-iteration-limit.txt`；命令摘要：`rv-3-command.txt`。
- 实际结果：run=failed，review=2、revise=1、deliver=0；最后 `iteration=2`、`exit_reason=max_iterations`，gaps 非空，无第三次 review。
- 负控：`rv-3-negative-control.txt` 记录第二轮修复后 deliver=1，无交付断言变红。

## rv-4：异常、审批和未知均不返工

- 正向原始证据：`rv-4-failure-exits.txt`；命令摘要：`rv-4-command.txt`。
- 检查可执行文件无法启动：run=needs_reconciliation，verdict=unknown，review=1、revise=0、deliver=0。
- GitHub 权限拒绝：run=failed，review result=needs_human，verdict=blocked，loop exit_reason=needs_human，零返工和交付。
- GitHub 网络结果未知：run=needs_reconciliation，verdict=unknown，零返工和交付。
- 负控：`rv-4-negative-control.txt` 记录可修复样本产生 review=2、revise=1、deliver=1，零返工断言变红。

## rv-5：重启保持冻结版本与既有轮次

- 正向原始证据：`rv-5-restart-frozen.txt`；命令摘要：`rv-5-command.txt`。
- 第一轮后以 `--max-nodes 3` 退出，独立回读显示 review 已记录 `rework`，revise 的第 2 轮 checkpoint 已持久化但尚未执行。
- 修改定义后，两个独立 resume 进程推进旧运行；旧 run 保持原 revision、definition digest 和 trigger=local，review=2、revise=1、collect=1、deliver=1，重复 resume 不新增激活。
- 另开的新运行使用不同 revision、definition digest 和 trigger=updated-trigger；新旧运行各自只收集、修订、交付一次。
- 负控：`rv-5-negative-control.txt` 记录把新运行错误要求为旧 revision 时的 `AssertionError`，并列出两个不同 revision，证明版本对照会失败。

## 自动化回归与文档

- rv-6 直接 pytest 执行 226 项 Workflow/Goal/Completion/Skill 回归；`rv-6-repair-probes.txt` 另以真实 CLI 验证成功结果绕检、返工成功路径及入口兼返工目标激活额度。focused workflow/Goal/completion/selection/operator-skill 测试：195 项通过；恢复重构后的 focused suite 159 项通过；随后 `just test` 88 项通过。
- rv-6 负控通过真实 CLI 拒绝不可重复的 `tool.command` 组员，证据为 `rv-6-negative-control.txt`。
- `just ci-local`：uv lock、Alembic 单 head 与 max-file-lines 预检通过。
- `just lint --reuse`：复制检测、架构、规范一致性和文件行数全部通过。
- 严格 MkDocs 构建通过；工作流指南已有导航，无需修改 `mkdocs.yml`。
- PRD structure checker：通过（只表示结构合规，不表示验收）。
- 文档与随包 operator skill 已说明 loops 配置、可重复能力、缺口门槛、退出原因、冻结恢复和结果读取方式。

## Checks 效果记录

- `RECOVERY-001 · PASS | 相同缺口与轮次上限场景 | 无进展在第二轮停止，max_iterations 优先于继续分配 | rv-3 与 tests/test_workflow_bounded_loop.py | 无`
- `RECOVERY-002 · PASS | 同一来源检查与重复 resume | 原子后继只创建一次，重复恢复没有新激活或交付 | rv-5-restart-frozen.txt | 无`
- `RECOVERY-004 · PASS | 第一轮后退出并换进程恢复 | 已提交轮次可恢复，旧定义不漂移，新运行才用新定义 | rv-5-restart-frozen.txt | 未模拟进程崩溃，只覆盖正常进程退出后的恢复`
- `WORKFLOW-001 · PASS | 修改连线结果、上限与冻结定义 | 实际激活由图和节点额度驱动，执行读取冻结快照 | rv-1 至 rv-5、just test | 无`

现有 Checks 已覆盖本次风险，无需新增或回传通用检查项。

## 前次独立审查发现与修复

前次独立 verifier 对提交 `1a9b5a3a` 判 RED，指出成功结果绕检、入口兼返工目标额度不足、负控双向非零误判，以及无缓存测试失败。提交 `62d8a2d0` 已修复产品校验、测试进程依赖与随包 Skill 长度；当前 rv-6 负控只在真实拒绝时退出 0，接受非法定义会立即非零。`rv-6-repair-probes.txt` 保存真实 CLI 修复探针，226 项无缓存消费者测试通过。独立复核已确认本地行为通过，自动门禁的超时仍单独记录。

## 独立复核状态

独立 verifier 是 runner-owned gate；本报告不自我宣告独立通过。runner 将在提交后的干净工作树核对五项 RV 的关键值来源、真实边界、禁止旁路、fresh-state 回读与最终代码树，并写入 verifier 报告。
