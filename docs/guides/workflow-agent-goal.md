# Agent 节点的 Goal 模式

自定义工作流的可写 `agent.lifecycle` 节点可以设置 `parameters.goal`，让一次节点激活在真实交付不完整时继续工作。上游节点不会因此重跑。省略整个 `goal` 字段就保持原有单次执行方式，即使助手只回复计划也不会自动追加调用。

## 选择驱动

`goal.strategy` 接受三个值：

| 值 | 行为 |
| --- | --- |
| `native` | 要求原生驱动在开始下一轮前强制执行轮数上限。Codex 0.179.0 不支持这一约束，首次调用前拒绝并说明原因。 |
| `managed` | 正常退出且证据不完整时，在原会话只发送缺口和剩余预算。当前 Codex 与 DeepSeek Harness（dsh）标准 run 配置通过实测。 |
| `auto` | 默认值。仅在能严格限轮时优先选择已验证的原生能力，否则选择已验证的同会话托管能力。一次运行只使用一个驱动，不在运行中切换。 |

系统在实际执行器、run 配置、续传参数和 CLI 版本解析后读取能力快照。只有 `verified` 才能选择。`supports_resume` 只是命令声明，不等于 Goal 已验证；只有声明但没有实测记录时，启动前报错且 Agent 调用次数为零。显式策略不可用也会报错，不会静默降级。版本或权限配置变化后必须重新核验。

当前实测版本为 Codex CLI 0.179.0（托管）和 dsh 0.2.2-rc.5（托管）。Claude Code 2.1.317 因真实 OAuth 会话过期仍标为 `unknown`，不能用于 Goal。其他执行器和其他版本同样保持未验证。

迁移旧工作流时，未填写策略的 Goal 新运行使用 `auto`，默认上限为 4 轮。显式填写 `native` 的配置需要作者决定是否修改。已开始的运行不能切换驱动。轮数限制约束发起调用的次数，令牌预算依据返回用量决定是否继续，不能防止单次调用超额。

## 示例

以下定义保存为 `goal-demo.json`。它使用 `auto`；在已登录 Codex 的隔离测试仓库中会调用真实模型并消耗额度。

```json
{
  "id": "goal-demo",
  "revision": "pending",
  "trigger": "manual",
  "nodes": [
    {
      "id": "write",
      "name": "整理报告",
      "kind": "agent",
      "capability": "agent.lifecycle",
      "budget_seconds": 600,
      "parameters": {
        "role": "writer",
        "agent": "codex",
        "goal": {
          "strategy": "auto",
          "objective": "根据输入摘要写 report.md，保留核对编号并注明尚未部署。",
          "expected_outputs": ["report.md"],
          "max_turns": 4,
          "token_budget": 90000
        }
      }
    }
  ],
  "edges": []
}
```

```bash
kc workflow apply --create --file goal-demo.json --repo .
kc workflow validate goal-demo --repo .
kc workflow run goal-demo --input '{"摘要":"Q731 导出功能已合并，尚未部署"}' --repo . --json
kc workflow run-show <run-id> --repo . --json
```

使用 dsh 的托管示例只需把 `agent` 改为 `dsh`、`strategy` 改为 `managed`。首轮收到目标、允许动作、验收条件和剩余预算；后续只收到当前缺口与剩余预算。续传返回的会话身份必须与首轮一致，否则进入待核对，不会另开会话碰运气。

托管节点等待续做时会保存执行器、入口、预设、模型和推理档。若重新加载配置后这些值发生变化，或旧检查点无法核对原会话，节点会在调用前拒绝续做。CLI 拒绝续传或调用中断时，先核对原会话和工作树。普通单次节点的恢复行为保持不变。

托管预设指定模型或推理档时，系统还会核对本次命令用到的 `model_args` 或 `reasoning_effort_args`。模板缺失或偏离实测配置时，启动前即拒绝调用。等待后会再次核对这些模板与原会话的绑定。原生 Codex 直接向线程传递模型和推理档。

可对照 `attempts[].effective_agent_config.goal` 和 `executions[].outputs.goal` 核对调用前的选择与最终结果。Codex 的标准 `run` 配置用于能力核验，托管路径使用 `exec` 和 `exec resume`。原生路径使用 `app-server --stdio`，创建线程时指定 `workspace-write` 和 `approvalPolicy=never`。能力快照中的标准配置参数不能当作原生线程的实际沙箱权限。

## 配置与完成条件

| 字段 | 要求和用途 |
| --- | --- |
| `goal.objective` | 必填，1 到 8000 个字符。 |
| `goal.expected_outputs` | 0 到 32 个不同的仓库相对文件名；每项按 `changed_nonempty` 检查。 |
| `goal.checks` | 可合并文件、Git、Issue 或批准的只读命令检查。`checks` 与 `expected_outputs` 合计至少一项。 |
| `goal.max_turns` | 默认 4，取值 1 到 20。原生事件轮次或托管调用共用上限。 |
| `goal.token_budget` | 默认 90000，取值 1 到 1000000。单轮可能超出，达到后不再发起下一轮。 |
| `goal.no_progress_turns` | 默认 2。证据位置没有变化才计空转，回复措辞不刷新进展。 |
| 节点 `budget_seconds` | 与运行期限和 Runner 时限取更早者；Goal 默认 900 秒。 |
| 节点 `retry_budget` | 须为 0（默认），避免重放已有写入。 |

文件检查拒绝越界路径、模板、符号链接、目录和运行态路径。只有全部硬条件通过、驱动已经静止且计量可信时才返回 `success`。旧文件原样重写不算交付；需要验证字段值、测试结果或远端状态时，使用 `checks` 或独立检查节点。不要把发信、付款、发布等无法安全重复的操作放入 Goal。

设置 `run_budget` 时，运行余额会扣除上游 Goal 和当前激活已用的轮次与 token。驱动与提示词取运行余额和节点余额中更小的值，沿用更早的绝对期限。例如运行只剩 1 轮，即使节点允许 4 轮，托管驱动也不能在首轮后追加补件。

对于将来通过限轮核验的原生驱动，目标自报完成但缺件且仍有预算时，只在原线程纠正一次。纠正指令只发送缺口和更新后的预算。纠正后仍缺件则记录 `missing_outputs` 并进入 `failed`，不会进入成功边。

托管模式在正常退出且空闲时才按缺口续做。助手明确回复 `KC_RESULT: needs_human` 或 `KC_RESULT: failed` 后停止自动续传，保留检查结果和用量，不进入成功边。断连、会话身份不符、活动状态不清或计量不可信时进入 `needs_reconciliation`，禁止盲目重放。

## 运行记录、停止与取消

`executions[].outputs.goal` 保存：

- `requested_strategy`、`driver`、`selection_reason` 和两种候选的 `capabilities`；
- `turn_count`、`check_verdict`、`checks`、`gaps`、`stop_reason` 与停止原因列表；
- 脱敏会话引用、逐项用量和 `usage` 分栏；
- 原生 `thread_id`、`turns`、`corrected`、`verified_outputs` 与 `missing_outputs`。

托管追加发生在同一节点激活内，运行记录会有多次节点尝试，但不会新增激活。成功边只执行一次。托管每轮用量按唯一事件累加；原生线程累计与 Goal 预算口径分开，不能相加。缺少可信用量、累计倒退或身份不明时不会把缺失当作零。

`kc workflow cancel <run-id> --repo . --json` 会停止自动续做并防止旧写入提交；取消不是暂停，之后不能恢复同一运行。超时或达到轮数上限时，原生适配器先尝试暂停目标，再中断活跃轮次。单轮预算不构成对外部写入的硬限制。

需要多个节点循环时使用既有图回边和 `max_activations`。本模式只控制一个节点，Console 展示和 frontend-admin 均不变。
