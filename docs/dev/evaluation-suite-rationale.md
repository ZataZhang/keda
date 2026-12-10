# 评测集说明与样本意义

评测 suite 可在 YAML 顶层写 `description`，每条 case 可写 `rationale`（要防止的回归）和 `source`（来源 PR/Issue）。这些字段是可选纯文本，不参与执行或校准算法；省略时解析为 `null`。

Agent 可运行 `kc eval suites --json` 获取题库列表，再用 `kc eval show <suite_id> --json` 读取完整题库。Console `/app/evaluations` 选择 suite 后显示整体说明、每道题的分组、来源、意义、判分命令和可折叠题目。

以下片段可合并进适用的 suite `cases` 列表。根据目标 suite 的 `check_recipe` 和项目测试组织调整判分路径；来源和 rationale 应保留。

```yaml
- id: issue-579-dependency-ready-state
  prompt: 更新 Issue 依赖关系后，已有的 agent/ready 标签与 queue_ready 状态必须保留；只根据依赖变化更新依赖状态，不得清除独立的就绪状态。
  check_recipe: uv-pytest
  rationale: 防止依赖更新意外撤销已批准执行的 Issue，导致任务从自动队列中消失。
  source: "Issue #579; regression fixed by abe1825e"
- id: issue-579-review-claim-cleanup
  prompt: daemon 合并队列/评审阶段与 daemon pass 退出（正常或异常）、以及 per-issue worker 入口退出时，都必须清理本轮持有的 active claim guard；清理本轮认领不能影响其他仍活动的认领。（review_once 入口已下线，现由 run_agent_daemon 与 agent_runner_orchestration_runtime 的 finally 路径承担。）
  check_recipe: uv-pytest
  rationale: 防止异常退出遗留认领守卫，永久阻止后续 reviewer 或 daemon 继续处理任务。
  source: "Issue #579; regression fixed by 385810de"
```
