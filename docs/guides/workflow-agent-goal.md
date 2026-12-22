# Agent 节点的 Goal 模式

自定义工作流里的某个 Codex 节点经常只报告进度、留下未完成的文件时，可以在这个节点上设置 `parameters.goal`。Codex 会在同一线程里继续工作。上游节点不必重跑。省略整个 `goal` 字段就保持原有单次执行方式。

## 示例

以下定义保存为 `report.json`。在已登录 Codex 的测试仓库中运行会调用模型并消耗额度。

```json
{
  "id": "report",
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
          "objective": "根据输入的摘要写 report.md，保留核对编号，注明尚未部署。写完后读回核对。",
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
kc workflow apply --create --file report.json --repo .
kc workflow validate report --repo .
kc workflow run report --input '{"摘要":"Q731 导出功能已合并，尚未部署"}' --repo .
kc workflow runs --standalone --repo .
```

用 `kc workflow run-show <run-id> --repo . --json` 在新进程中查看记录。Console 的节点中心用同一能力目录展示契约。配置沿用[工作流定义](configurable-workflows.md)和 CLI，未增加图形编辑控件。

## 配置与完成条件

| 字段 | 要求和用途 |
| --- | --- |
| `goal.objective` | 必填，1 到 8000 个字符。与节点指令、输入和上游结果一起发送。 |
| `goal.expected_outputs` | 必填，1 到 32 个不同的仓库相对文件名。用正斜线分隔，不支持模板、越界路径、符号链接、目录和运行态路径。 |
| `goal.max_turns` | 默认 4，取值 1 到 20。按原生轮次观察并停止，补件共用此上限。 |
| `goal.token_budget` | 默认 90000，取值 1 到 1000000。原生预算可能在单轮内超出，不能作为计费硬上限。 |
| 节点 `budget_seconds` | 用本次激活剩余时间与 Runner 时限中较短的值，未指定时默认最多 900 秒。停止进程另留清理时间。 |
| 节点 `retry_budget` | 须为 0（默认）。避免重放已有写入。 |

执行时要求配置指向支持 App Server 原生 Goal 的 Codex 可执行文件，且 run 配置与内置 Codex 一致。使用 `workspace-write` 沙箱，无交互审批。支持独立工作流仓库或 Issue 工作树中的普通写入角色，沿用 Agent 和模型预设选择。审核、规划、内容生成、监督和收尾等专用角色不能启用。启动失败或不支持时不会静默切换工具。

每次开始前读取声明文件的内容摘要。只有原生目标已完成、相关轮次都正常结束、全部声明文件本次新建或内容发生变化且非空时才返回 `success`。旧内容原样重写也算缺件。目标已报完成但缺件时，若还剩轮次、时间和可确认的额度，在原线程最多补做一次。检查仅证明文件变化和存在。需要验证字段值、测试结果或远端状态时，在成功边绑定独立检查节点。不要把发信、付款、发布等无法安全重复的操作放入目标。

## 如何处理停止

- `executions[].outputs.goal` 记录 `thread_id`、`turns`、`status`、`reason`、`tokens_used`、`corrected`、`verified_outputs` 与 `missing_outputs`。每轮结束不触发新的节点尝试。线程总用量走 `invocation_usage`，与目标预算口径不同，不能相加。
- 缺件、执行失败等走 `failed`。额度不足、阻塞、超时、轮数耗尽或明确要求人工介入时停止并走 `needs_human`。不可把这些边无条件连回原写入节点。工作流未配置对应后继时运行会失败。
- 超时或达到轮数上限时先尝试暂停活跃目标，再中断仍在运行的轮次。服务可能已经启动下一轮，轮数不构成对外部写入的硬限制。断连或无法确认结果时按已有 `needs_reconciliation` 机制核对工作树和会话，禁止盲目重放。没有新增跨进程自动恢复。
- 需要循环多个节点时使用已有图回边和 `max_activations`。本模式只控制一个节点。真实模型验证覆盖 macOS 和 Codex CLI 0.179.0，其他平台及版本需要核对本机能力。
