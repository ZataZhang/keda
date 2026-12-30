# 可配置工作流

`kc workflow` 管理仓库级 JSON 工作流定义。新建或复制定义只影响后续启动的运行；每个运行会冻结定义正文、revision 与摘要，之后更新文件不会改写已有运行。工作流也可以不绑定 GitHub Issue，作为本地持久任务运行。

## 交付主运行、节点与尝试

同一 Issue 的内置交付在中断接续时沿用原主运行、提交子图和节点实例。展开节点可以区分中断前的尝试和恢复后的尝试。若实现节点已明确失败，工单再次获准执行时会在原主运行追加返工入口，保留原失败记录。历史独立运行不会被合并。自定义工作流、独立发布恢复和监督仍按各自的恢复规则执行。

## Agent 节点执行策略

在节点的 `parameters.execution_policy` 中按需覆盖执行时限和同会话续接次数。字段逐个继承，优先级为节点、阶段、全局 Runner。以下节点单次最多运行 30 分钟，静默 10 分钟会提前超时，允许在原会话额外续接一次。两次调用还要共享 45 分钟的节点总预算。

```json
{
  "id": "review",
  "name": "审核补丁",
  "kind": "agent",
  "capability": "agent.lifecycle",
  "budget_seconds": 2700,
  "parameters": {
    "role": "review",
    "execution_policy": {
      "timeout_seconds": 1800,
      "inactivity_timeout_seconds": 600,
      "timeout_resume_attempts": 1
    }
  }
}
```

| 字段 | 取值与行为 |
| --- | --- |
| `timeout_seconds` | 正整数。每次进程启动前按节点和运行剩余时间取较小值。 |
| `inactivity_timeout_seconds` | 非负整数，0 关闭。普通输出刷新静默计时，结构化流的 `Reconnecting...` 提示不会刷新。长时间无输出也可能是正常编译。 |
| `timeout_resume_attempts` | 非负整数，0 关闭超时续接。执行器须支持续接并返回可用的会话 ID。换人和节点 `retry_budget` 分别计数。 |

使用 `kc workflow capabilities --json` 查看支持策略的能力，包括实现、PR 前审核、独立验证、收尾、监督、修复和自定义 Agent 节点。普通命令仍使用 `tool.command` 自身的超时参数。Goal 支持单次时限，静默与续做由自身协议控制。规划、内容生成与多方辩论支持时限，不提供通用超时续接。保存时会拒绝不支持的正数配置、未知字段、布尔值、字符串和显式 null。省略字段即可继承。

## Agent 自主返工 {#agent-repair}

在已有 Git 提交的本地仓库中，准备可写的 `codex` 和两个已配置的 Agent 预设 `judge`、`peer`。在 `[agent_runner.presets.<名称>]` 中用 `agent` 指向已注册的执行器。判断者必须有强制只读的 `generate`，自修或接受委派还需有可写的 `run`。先在隔离仓库试跑，示例会修改 `brief.md`。

把以下完整定义保存为 `repair-demo.json`。三条写边共享一个修订节点，每次只选一条。使用普通有环边，为审核和修订分别设置有限的 `max_activations`，给最后一次修订留一次复核。这里无需声明 `loops`。

```json
{
  "id": "repair-demo", "revision": "pending", "trigger": "local",
  "nodes": [
    {"id":"draft","name":"起草","kind":"agent","capability":"agent.lifecycle","parameters":{"role":"implementation","agent":"codex","instructions":"把简介写入 brief.md，结束时回复 KC_RESULT: success。"}},
    {"id":"review","name":"核对","kind":"agent","capability":"agent.lifecycle","max_activations":4,
      "parameters":{"role":"review","preset":"judge","instructions":"核对 brief.md 是否包含入口和退出方式。",
        "repair_decision":{"actions":["pass","retry","repair_self","delegate","blocked"],"delegates":["peer"]}}},
    {"id":"revise","name":"修订","kind":"agent","capability":"agent.lifecycle","max_activations":3,
      "parameters":{"role":"implementation","instructions":"修正 brief.md，只回复 KC_RESULT: success 或 KC_RESULT: failed。"}}
  ],
  "edges": [
    {"source":"draft","on_result":"success","target":"review"},
    {"source":"review","on_result":"retry","target":"revise"},
    {"source":"review","on_result":"repair_self","target":"revise"},
    {"source":"review","on_result":"delegate","target":"revise"},
    {"source":"revise","on_result":"success","target":"review"}
  ]
}
```

```bash
kc workflow apply --create --file repair-demo.json --repo .
kc workflow run repair-demo --repo . --json
# 将上一条输出中的 run.run_id 赋给 RUN_ID
kc workflow run-show "$RUN_ID" --repo . --json
```

- 只在 `role=review` 上启用 `repair_decision`。原实现用 `success` 进入检查。通过只回复 `KC_RESULT: approved`。否则首行回复 `KC_RESULT: failed`，次行给单行 JSON，如 `{"action":"delegate","target":"peer","reason":"简介缺退出方式，请按帮助页补齐"}`。总长不超过 4096 字符。
- `pass` 必须保留。首次可以选 `repair_self`，也可以连续 `retry` 交回原执行者。委派仅能选列在 `delegates` 的一个预设，关闭委派时同步删除动作、名单和边。写入者另开会话，修订节点只从审核动作进入，不再显式指定执行者或重试次数。修订完成后用 `success` 返回同一审核节点。检查和修订单次执行受节点、运行截止时间和静默超时限制。不要配置正数 `timeout_resume_attempts`，结果不明时先对账。
- `blocked` 在原因中说明已完成的部分、待决问题和如何恢复。无 Issue 时运行停止，查看 `executions[].outputs.repair_choice.reason`。撤权、会话来源不明、超预算、回复冲突或工作树改变时停止派发，不能改由默认执行者代写。
- 核对 `run.state`、`run.frozen_definition` 和 `executions[].result`。用 `outputs.repair_remaining`、`repair_choice`、`repair_status` 区分选择和授权，用修订节点的 `inputs.repair_source` 对应判断，再按 `execution_id` 查看 `attempts[].effective_agent_config`、调用记录与复核结果。退出码为零也可能需要对账。对结果不明的写入先查实际文件和运行记录。
- 未声明此参数的定义保留旧行为。更新配置只会收窄既有授权，重新定义的动作和边适用于新运行。内置提交图的区别见 [Agent Runner](agent-runner.md#prd-agent)。

## 仓库默认与工单覆盖

仓库可在根目录 `.kedacode.toml` 中选默认流程：

```toml
[agent_runner.workflow]
default = "secure"
```

共享定义保存在 `.kedacode/workflows/<id>.json`。`kc init` 会忽略该目录中的运行态，同时放行 JSON 定义进入 Git；旧仓库若有单独的 `.kedacode/` 规则，请将该行替换为下面四行，保留其他运行态与私密文件的忽略规则。

```gitignore
.kedacode/*
!.kedacode/workflows/
.kedacode/workflows/*
!.kedacode/workflows/*.json
```

运行 `kc labels sync` 后，Console 标签编辑器会列出当前仓库可用的 `kc:workflow/<id>` 标签。

普通 ready Issue 的新运行按以下顺序选流程：本次 `kc run --workflow <id>`、唯一且添加者具有仓库写权限的 `kc:workflow/<id>` 标签、仓库默认、随包内置的 `delivery`。无配置时直接加载内置定义，不生成仓库文件。正文中的 `<!-- kc:workflow id="..." -->` 仅是建议，不会授权。Console 建单可选择工作流；标签编辑器可设置覆盖或选择“恢复仓库默认”。多个覆盖标签、无法验证标签添加者/权限、默认定义缺失或无效时，该 Issue 停止并报错，不回退到内置流程；同批其他仓库/Issue 继续处理。

显式工作流参数仍只适用于单 Issue，且只影响本次运行。PRD 定向交付使用内置模板。独立工作流按指定定义执行。已有运行恢复时读取冻结快照，同仓库同工单有未结束的运行时拒绝重复启动。唯一的互斥例外是内置直发恢复：同轮 PR 已可信核验、仅缺交接完成标记时，内部 cleanup-only 子运行可在旧 `needs_reconciliation` 记录保留的情况下补交接；其他声明式工作流及仍在执行或等待的运行保持互斥。dry-run 会显示解析出的 ID 与来源，不启动运行。工作流详情的 `selection_source` 为 `manual`、`issue_label`、`repository_default`、`builtin_default`、`publication_recovery` 或 `unknown`；旧运行显示来源未知，不按当前配置推断。

### 内置交付的运行记录

未配置流程时，`delivery` 主运行持有工单。它先认领、准备工作树、核对本地提交，再按结果进入实现或复用已有提交。遇到无变更关闭、人工接管或已交接的直发 PR 时，不重复发布。PRD 定向、返修、解阻和恢复发布只开放对应的内置入口。

- `commit-stages` 记录实现、仓库检查、PRD 检查、证据检查、提交和复验。失败返修沿图中的重试边执行，默认继承仓库的恢复预算。
- `publication` 记录推送、审核和发布。
- `pr-supervision` 记录监督审核、修复、等待 CI 和复核。普通交付启用监督且取得 PR 上下文后，从发布或复用提交节点进入监督。三个子流程各有运行编号，均通过 `trigger_inputs.parent_run_id` 指向同一个主运行，工单号保存在 `trigger_inputs.issue_number`。等待 CI 时主流程和监督子流程一起等待，释放执行槽。时间线只展示每个监督和 CI 等待节点的最新轮询状态，完整尝试保留在运行回放中。daemon 到期只调度主运行，由它接续原监督子流程，不重复发布。独立恢复和旧版监督保留 `publication_recovery` 入口。GitHub 摘要只列失败或待完成项，成功时为空很常见，跳过的检查也不能据此当作已执行。监督要求继续等待时，相同 PR、提交和未变化的检查结果不会立即触发重复审查。
- `discussion` 在回复问题后停止，等用户回复才处理下一轮。`validation` 按当前 PR 的 HEAD 核对验收项和证据。`aggregate` 记录成员编号，任一成员失败就停止，不生成总 PR。

恢复耗尽或检查停滞且确需只读诊断时，交付主运行还会关联 `diagnosis` 子运行。查看其 `diagnose` 节点可核对冻结的诊断指令和结果。实施阶段的无产出连线、恢复指令与停滞次数见 [Agent Runner](agent-runner.md)。这些系统定义不接受仓库 JSON 覆盖。

内置交付依赖本轮认领和工作树，私有步骤不能直接用于仓库 JSON。显式选择名为 `delivery` 的流程仍按公开模板或仓库定义执行，可通过来源和冻结版本区分。仓库已有同名文件不会替换未配置时的内置图。

`kc run --workflow` 是单次运行入口；它会持久化等待状态，但退出后不会自行启动后台服务。已运行或重新启动的 `kc daemon run` 到期后会处理可恢复的同一激活。能力适配器明确声明的 `runner.publish_pr` 可按节点 `retry_budget` 等待只读 GitHub 故障；发布写入结果不明时，续跑先用原操作键查询账本与远端身份，只在既有创建适配器证明远端不存在后才可能补发。预算为零时不追加调用，上游步骤不重跑。其他能力及未声明的外部写操作不会获得自动重放权限。

GitHub 只读查询的瞬时超时保留原错误原因，并沿同一 `execution_id`、输入指纹、尝试记录和预算等待。进程监督器只有在实际运行到配置的超时边界时才把退出码 124 归为超时；快速主动返回 124 的命令仍按普通失败处理。`runner.publish_pr` 的未决创建写入会在原预算内等待只读核对；权限拒绝、预算耗尽或没有安全核对依据时进入 `needs_reconciliation` 或失败状态。其他能力的未知写入仍停止自动续跑。先查看运行详情、操作身份和远端目标，再按人工报告入口接续；不因超时盲目重发。

### 交付子图如何从中断处继续 {#delivery-interruption}

后台确认原进程已退出后，按主图激活和唯一关联子图定位中断点。提交和发布子图共用能力策略、预算检查和重新认领流程。策略由内置能力注册，仓库不能靠修改节点名称取得写入权限。父子节点在同一事务中恢复，继续使用原激活，新增尝试并保留旧尝试的未知结果。

| 中断策略 | 可继续的条件 |
| --- | --- |
| `retry` | 检查输入未变、PRD 前置检查仍有效，或独立验证已保存前置回执并且提交干净。各能力分别核验。 |
| `resume` | 发布前审核只续传本次尝试记录的原审核会话。 |
| `resume_or_retry` | 实现优先续传，原会话不可用时须核实工作树双向绑定才可另开会话。 |
| `reconcile` | 提交、推送和远端发布等动作需核对回执。结果未知时不重复写入。 |
| `manual` | 没有可信恢复契约时保留现场。 |

审核中断时，Runner 核对提交子图的验证结果、推送记录、当前分支和同一提交的开放草稿 PR。原审核会话必须和该次尝试的实时记录相符。存在未决写入、认领期间本地改动发生变化或原会话无法确认时，保留待核对。旧运行缺少实时会话记录时，不能从实现会话推测审核会话。

审核恢复后保留原工作树，跳过已完成的推送和实现完成评论，沿冻结图继续最终复验。CI 失败本身不授予重放权限。`kc recover --issue <N> --repo-id <id> --diagnose --json` 的 `history` 和 `trusted_progress` 可定位关联子图的中断节点。诊断不启动模型，也不替代后台认领。

### 调整内置提交节点的恢复策略 {#commit-recovery-policy}

如果只想调整返工指令或限制尝试次数，可在当前用户主目录创建 `~/.kedacode/workflow-overrides/commit-stages.json`。它对本机该用户的所有仓库生效，无需改安装包。只写要覆盖的字段，删除文件即可恢复默认值。下面的例子让执行器先检查真实入口，并分别限制返工和进程接续次数。

```json
{
  "implement": {
    "recovery_policy": {
      "implementation": "先复现未交付的行为，沿入口补齐调用和测试，再更新验收记录。",
      "max_repairs": 3,
      "max_interruptions": 2,
      "fresh_session_after": 2
    }
  },
  "prd": {
    "implementation_instructions": "逐项核对原始责任和实际调用点。仅有测试、文档或清单时，核实它们是否满足原始交付目标。"
  }
}
```

| 位置 | 生效范围 |
|---|---|
| `implement.recovery_instructions` | 每次实现返工的通用指令 |
| `implement.recovery_policy` 中的 `implementation`、`baseline`、`prd_delivery`、`evidence`、`verification` | 分别针对实现未核实、认领基线缺失、PRD 收尾、验收证据、仓库验证。未识别的失败沿用验证指引 |
| `prd_context`、`stalled` | 同属 `recovery_policy`，分别补充原始责任核对和连续停滞时的提示 |
| `diagnose_after` | 相同 PRD 失败和工作树连续出现指定次数后提前诊断，默认 3。设置为 `null` 关闭提前诊断，旧定义缺少该字段时沿用原流程 |
| `fresh_session_after` | 正整数。相同 PRD 错误或同一工作树的重复验证失败达到指定次数时换会话，默认 2。适用于验证返工和诊断节点授权的检查修复 |
| `max_repairs`、`max_interruptions` | 非负整数或 `null`。两项独立计数，分别取节点值与仓库 `max_recovery_attempts` 的较小值。`null` 继承仓库设置，0 关闭对应的常规返工或中断接续。耗尽后的独立诊断仍按原规则处理 |
| `prd.repair_decision` | 整体替换动作范围。例如 `{"actions":["pass","retry","repair_self","delegate","blocked"],"delegates":["peer"]}` 开放一个委派预设。只有本轮可写的目标才出现在菜单中。显式决定沿现有预算执行，旧式缺口仍执行停滞诊断。 |
| `prd.implementation_instructions` | 只读核实的判断指引。只读权限、回复解析、交付文件核对与归档门禁仍由程序执行 |

文件必须是普通 UTF-8 JSON 文件，最多 128 KiB。覆盖目录和文件不接受符号链接。指令不能为空，每项最多 8000 个字符。未知字段、非法值和更改能力或连线的配置会被拒绝。指令随定义保存且可在 Console 查看，请勿写入凭据。

新任务读取生效参数，当前提交图按冻结版本运行。进程中断后，接续仍需核对原始定义和执行现场。如果调整参数或升级使提交图正文发生变化，旧运行会暂停核对，不能直接套用新定义。建议在没有待接续任务时调整。需要新增 Agent、命令或人工确认节点时，使用下文的 `kc workflow node insert`，它们不会获得内置提交节点的私有权限。

### 诊断节点的恢复预算 {#diagnosis-policy}

暂存前的检查命令失败在尝试历史中记为 `verification_failed`，即使 HEAD 尚未变化。诊断节点用 `check_failure` 表示检查故障。相同工作树、失败命令、退出码和输出共享连续次数 `verification_streak`，忽略可识别的 pytest 摘要耗时。诊断后重新进入提交图也保留计数和上次诊断。

达到 `check.stalled_after` 后，如果诊断授权继续修复检查故障，但执行器没有改变工作树，Runner 记录停滞并返回诊断，不再重复执行整组检查，也不会放行交付。新改动、无法核实工作树或临时环境等待后仍执行检查。修复应先提供失败用例的新证据，再通过原有门禁。

在 `~/.kedacode/workflow-overrides/diagnosis.json` 覆盖本机的诊断预算，文件约束与提交图相同。下例为随包默认值。

```json
{
  "diagnose": {
    "policy": {
      "max_rounds": 3,
      "stalled_after": 2,
      "allow_switch": true,
      "wait_seconds": 30
    }
  }
}
```

- `max_rounds` 限制同一交付链调用诊断的轮数，`stalled_after` 限制追加后连续未证实进展的轮数，均为 1 至 20 的整数。每轮最多授权一次追加，追加执行没有内部返工额度。
- `allow_switch` 只控制诊断提出的换人，仍须有已配置的候选执行器。明确的执行器故障按照原有回退规则处理。
- `wait_seconds` 为 0 到 300 的整数，0 禁止等待。等待属于当前任务，仍占用执行位。
- 可覆盖 `diagnose.instructions`。本机参数不能新增命令、授权发布或改写连线。首次诊断后冻结本链策略。节点记录轮次、剩余额度、类别、目标和进展，原始日志不会写入节点输出。

## 在 Console 查流程与回放

- 在 **Workflows → 工作流** 按仓库、工作流 ID、版本、节点名或能力 ID 查找定义。每项定义只有一个流程图入口，表格中的节点数和图来自同一份定义。全局目录展示服务端默认目录下的定义，系统流程只供查看，和同名内置模板分开计数、对比。系统「代码交付主流程」中点击「AI 开发与验证」「代码审核与发布」或「监督与修复」，可原位展开紫色、蓝色或绿色子流程框。主图连线接到子流程的首尾节点，点击框标题即可收起并恢复原节点。三个子流程可同时展开，框内可查看节点契约或单独打开流程。回放中只展开已关联的子运行，使用该次运行的冻结定义。跨仓库运行按定义类别和工作流 ID 计数。如需区分同名工作流，请先选择仓库。
- 进入流程图可拖动画布、缩放或全屏查看。打开节点可查看参数、重试预算和上下游条件，也可进入 **Nodes** 查能力契约和引用它的其他工作流。节点能力来自当前注册表。
- 在 **运行历史** 查看当前范围最近 100 条记录，按工作流、状态、仓库或 Issue 筛选。更早的运行可输入完整运行 ID 直接打开。任务详情中的“工作流记录”会带入仓库和 Issue。主运行回放显示子流程最近阶段、激活次数及已完成步骤，可进入子运行并返回。任务执行时间线按实际开始时间排列节点事件和调用，共用同一时间刻度。子图节点及其调用在名称列缩进显示。从时间线顶部点击「查看工作流」，交付和解阻交付回放默认展开已关联的提交、发布和监督子图，并定位到当前步骤。运行中的停滞诊断沿用被检查节点的运行、执行和尝试编号，单独展示诊断耗时。旧调用缺少节点身份时保留原记录，不按时间重叠推断归属。监督子流程通过父运行编号关联。旧记录按仓库、工单、分支和接手时的提交确认唯一 PR，将对应的监督审核、修复和复核接到同一条时间线上。监督保留自己的运行编号。新一轮交付开始后，后续监督不归入上一轮。无法确认归属时保留独立记录。
- 回放使用运行启动时冻结的定义。回放控制栏支持拖动进度条和打开步骤列表。按左右方向键切换，Home 和 End 跳到首尾，空格每两秒播放一步或暂停，Esc 退出全屏。输入和弹窗操作期间保留控件原有快捷键。上一步、下一步和阶段选择按激活顺序跨提交、发布和监督子图回放。已展开为实际步骤的父容器不重复计数，同一节点的多次激活分别列出。节点详情只显示选中激活的尝试、耗时和调用，停滞诊断随所属节点展示。只有上一步结果和下一次激活都匹配时才高亮对应连线。可展开输入、输出与产物、检查点及实际调用配置。未记录的步骤不推断为失败。查看回放不会启动、重试或批准任务。
- 如果能确认当前定义与运行属于同一仓库，或存在同名内置模板，可以查看节点和条件差异。切换仓库或版本不会改写历史。也可以从定义进入“版本对比”，分别选取同仓库同工作流的两次历史快照。节点与连线结构编辑使用下方 CLI；仓库自定义 Agent 节点的 Goal 可在本页编辑。
- **Nodes → 节点实例** 按当前工作流定义列出节点 ID、引用能力、重试和超时。多个实例可以引用同一能力，例如实现和修复都能使用生命周期 Agent。点击实例查看流程图，点击能力查看目录。这里的实例指流程中的定义位置，历史激活以回放里的冻结版本为准。
- **Nodes → 运行分析** 可按执行阶段、节点能力或节点实例查看。阶段是调用发生时的业务步骤，能力是可复用的执行逻辑。普通 Runner 在已接入的步骤记录原生身份（`runner.lifecycle`），不会因此生成同名工作流。旧调用只在阶段可识别时展示候选关联，推断与未关联调用单列，不计入精确统计。
- **统计范围** 分开统计工作流节点尝试和看板阶段调用。普通 `kc run` 和 daemon 的调用可能只出现在看板，工作流运行数为零时仍可展开阶段查看调用。看板按仓库筛选，只读取每个任务当前或最近一次有时间范围的运行，按任务和调用 ID 去重。成功率以正常退出次数除以正常退出、报错和超时的总次数，不代表交付成功率。工作流只按冻结定义关联能力。两组数据可能重叠，请勿相加。单价和用量不完整时，已知估价只覆盖可计价的样本。
- **调用追溯** 看板调用的 `node_identity` 说明来源、工作流、节点与能力。工作流详情的 `invocations` 按运行、激活和尝试 ID 关联到冻结节点。一次尝试可能没有模型调用，也可能因重试产生多次调用。展开「实际调用」查看执行器、模型、Token 和实际调用 ID。尝试中的 `workflow:` 计划标识不能用作进程日志 ID。
- **Nodes → 执行配置** 选择全局或仓库后查看工作流各阶段的生命周期配置和字段来源。生命周期节点指定的预设优先，显式执行器不同会清除不匹配的模型与思考强度。专用节点展示对应阶段默认值，未能解析的配置留空。Issue、生成目标、恢复和回退可改变实际执行配置，请以历史调用为准。
- **Nodes → 节点详情 → 关系图** 按工作流分支展示当前能力的引用阶段。点击工作流可折叠，点击阶段进入同一仓库的流程图。连线表示引用关系，不表示执行顺序。
- **Nodes → 节点详情 → 使用详情** 单独展示当前能力的看板调用和工作流尝试。看板沿用运行分析的任务窗口，优先显示精确关联，没有精确记录时单列历史推断。可按阶段、任务、模型、执行器和结果筛选，展开查看调用 ID 和 Token 明细，点击任务回到对应调用。工作流按冻结定义归属能力，首次读取最近 100 次运行，点击“加载更早的运行”可分批追溯历史。按本地日期查看成功率并筛选当天尝试。接口 `GET /api/v1/agent-runner/workflow-runs` 接受非负 `offset`，按创建时间与运行 ID 倒序分页。成功率按成功与失败尝试计算，重试分开计数。平均耗时只计有起止时间的尝试。已知估价按当前本机单价和上报用量计算，优先按尝试汇总实际调用，缺少调用用量时才把激活产出的用量归入最后一次成功尝试。缺用量或单价记为未知。尝试行展示可用的执行器、模型、思考强度、Token 和估价，缺测不补零。点击尝试可回到对应激活。有 Issue 和调用 ID 时可进入任务时间线定位该次调用，仅在该任务的时间范围内匹配。回放时按已回放的激活累计该节点已结束的尝试耗时，不计未结束或无时间记录的尝试。绑定 Issue 的运行可进入任务日志、交付证据与成本，带调用 ID 时优先定位该次调用。独立运行没有这些任务入口。

## 何时使用工作流与工具节点

一次性或探索性任务（例如临时调几次 CLI 验证想法）直接由 Agent 自行调用工具更简单，无需编排工作流。仅当具备以下特征时，将确定性步骤拆为独立工具节点并编排为工作流才有明确收益：

- **省 Token 与确定性**：格式转换、媒体合成、渲染、校验等固定命令拆为工具节点后，零 LLM Token 消耗且参数行为稳定，避免模型自由发挥或遗漏参数。
- **断点续跑与局部返工**：长耗时任务或需要跨时段人工审片/验收时，工作流持久化每步产物，打回只需重跑受影响节点，不必重花前置步骤成本。
- **批量与 SOP 固化**：多条同类任务并行推进时，可通过 CLI 与 Console 统一追踪每条任务所在节点与阻塞状态。
- **阶段职责与模型隔离**：不同节点可独立配置模型预设与权限边界（例如轻量模型起草、强模型评审、固定工具执行），互不干扰。

## 查看能力和模板

```bash
kc workflow capabilities --json --repo .
kc workflow list --json --repo .
kc workflow show delivery --json --repo .
kc workflow validate delivery --repo .
```

可以不复制模板，直接应用一份完整 JSON 定义。创建时使用 `--create`；更新已有定义时必须读取并传回 `--expected-revision`，两者不能同时使用。`kc workflow show` 的表格输出会显示节点与连线摘要，`--json` 结构保持不变。

```bash
kc workflow apply --create --file video-pipeline.json --repo .
kc workflow validate video-pipeline --repo .
kc workflow show video-pipeline --repo .
```

`tool.command` 使用非 shell 的参数数组执行，支持 `cwd`、1–3600 秒超时、最多 4096 字符的 stdout/stderr 尾部和预期产物校验。子进程默认使用安全白名单环境，只有系统基础变量与 `env_allowlist` 显式列出的额外变量会传入。参数和预期产物路径中的 `{{inputs.path.to.value}}` 从该节点解析后的输入映射取值；`cwd` 必须位于目标仓库内，产物目录可由输入指定。空命令会在定义校验时拒绝。

### 完成证据检查

`tool.completion_check` 只读取证据，不调用 Agent、不修改上游产物，也不自行决定返工。它必须与一个已经执行的生产节点连接，并通过 `baseline_ref` 输入显式引用该节点的同名输出。`tool.command` 会在生产命令执行前保存 HEAD、生产者执行标识和每个 `expected_outputs` 文件的 SHA-256；`changed` / `changed_nonempty` 检查未声明在 `expected_outputs` 中的文件会因缺少基线而进入待对账，不会拿检查时的现场冒充起点。`exists` / `nonempty` 不依赖文件摘要基线。路径会先归一化，因此 `./report.md` 与 `report.md` 指向同一条件。

```json
{
  "id": "check",
  "name": "周报完成检查",
  "kind": "tool",
  "capability": "tool.completion_check",
  "inputs": {"baseline_ref": {"node": "write", "output": "baseline_ref"}},
  "parameters": {
    "checks": [
      {"id": "report", "type": "file", "path": "report.md", "rule": "changed_nonempty"},
      {"id": "sections", "type": "command", "check_id": "weekly-sections"},
      {"id": "commit", "type": "git"},
      {"id": "issue", "type": "issue", "repository": "owner/repo", "number": 123, "state": "open"}
    ]
  }
}
```

`checks` 必须有 1–32 项且 `id` 唯一，只接受以下条件及各自字段，不能混入其他参数：

| 类型 | 必需字段 | 通过条件 |
| --- | --- | --- |
| `file` | `path`、`rule` | `exists` 要求普通文件存在；`nonempty` 还要求非空；`changed` 要求摘要相对基线变化；`changed_nonempty` 同时要求变化和非空。路径必须是仓库内相对路径，任何符号链接、路径逃逸或特殊文件都会被拒绝。 |
| `git` | 无其他字段 | 基线 HEAD 与当前 HEAD 不同，且基线是当前 HEAD 的祖先。没有新提交是 `incomplete`；历史分叉或提交图不可读是 `unknown`。 |
| `issue` | `repository`、`number`、`state` | 只读获取精确 owner/repo 和编号对应的 Issue，核对返回 URL 与 `open` / `closed` 状态。权限拒绝是 `blocked`；读取或身份无法确认是 `unknown`。独立运行仅在声明此条件时装配 Issue 客户端，因此需要正常 GitHub 认证，但不要求 Git 提交。 |
| `command` | `check_id` | 只执行 `.kedacode/completion-checks.json` 中已批准的固定 argv；未批准或配置不可读是 `unknown`，非零退出或超时是 `incomplete`。 |

命名命令示例：

```json
{
  "schema_version": 1,
  "checks": {
    "weekly-sections": {
      "argv": ["uv", "run", "python", "scripts/check_weekly.py", "report.md"],
      "cwd": ".",
      "timeout_seconds": 30,
      "env_allowlist": [],
      "read_only": true
    }
  }
}
```

注册表最多 64 项；`argv` 不使用 shell，也不支持输入占位符或 Agent 文本拼接。`cwd` 必须位于仓库内，超时为 1–300 秒，额外环境变量仍需白名单。本节点只接受 `read_only = true` 的命令，并始终在临时工作副本中执行：副本包含当前普通文件，保留空目录，排除 Git 元数据（包括工作树的 `.git` 指针文件）、`.kc-worktrees`、`.agent-runner`、依赖与构建产物、`.env*` 和符号链接，检查结束后销毁。命令在副本工作目录中的写入不会进入上游；临时副本不提供操作系统级沙箱，仍须信任并审查命令，避免通过绝对路径写入外部文件。可执行文件无法启动或副本不可用时，该条件为 `unknown`，并保留逐项输出。

检查输出保存在节点的 `outputs.completion`，包含 `verdict`、逐项 `checks`、未满足项 `gaps` 和原样保留的 `baseline_ref`。每项记录条件 ID、状态、来源和脱敏摘要。优先级为 `unknown > blocked > incomplete > complete`，全部条件完整才进入 `success` 连线：

| verdict | 节点结果与运行行为 |
| --- | --- |
| `complete` | `success`；仅由定义中的成功连线进入后继。 |
| `incomplete` | `failed`；没有匹配失败连线时运行失败。检查节点本身不会自动返工。 |
| `blocked` | `needs_human`；运行失败并等待人工处理，不走普通 `failed` 返工边。 |
| `unknown` | 运行进入 `needs_reconciliation`，保存同一份 `outputs.completion`，不创建后继。该运行状态的 CLI 退出码仍可能是 0，必须读取 `run-show`，不能凭退出码判断完成。 |

### Loop 分组与有界返工

需要把撰写、复核和修订组成显式回路时，在定义顶层添加可选 `loops`。它只标注现有节点和连线，不创建递归子图，也不改变未声明 `loops` 的旧式有界回路。每个分组包含唯一 `id`、`members`、`entry`、`check`、`rework_target` 和正数 `max_iterations`。首次进入 `entry` 是第 1 轮；只有检查节点返回 `failed` 且 `outputs.completion.verdict` 为 `incomplete` 时，才沿唯一 `failed` 返工边进入 `rework_target` 并预留下一轮。

```json
{
  "schema_version": 1,
  "id": "goal-demo",
  "revision": "pending",
  "trigger": "local",
  "nodes": [
    {"id": "collect", "name": "收集", "kind": "tool", "capability": "tool.command", "parameters": {"argv": ["python", "collect.py"]}},
    {"id": "draft", "name": "撰写", "kind": "agent", "capability": "agent.lifecycle", "parameters": {"role": "implementation"}, "max_activations": 1},
    {"id": "review", "name": "复核", "kind": "tool", "capability": "tool.completion_check", "inputs": {"baseline_ref": {"source": "previous"}}, "parameters": {"checks": [{"id": "sources", "type": "file", "path": "sources.md", "rule": "nonempty"}]}, "max_activations": 2},
    {"id": "revise", "name": "修订", "kind": "agent", "capability": "agent.lifecycle", "parameters": {"role": "implementation"}, "max_activations": 1},
    {"id": "deliver", "name": "交付", "kind": "tool", "capability": "tool.command", "parameters": {"argv": ["python", "deliver.py"]}}
  ],
  "edges": [
    {"source": "collect", "on_result": "succeeded", "target": "draft"},
    {"source": "draft", "on_result": "success", "target": "review"},
    {"source": "review", "on_result": "success", "target": "deliver"},
    {"source": "review", "on_result": "failed", "target": "revise"},
    {"source": "revise", "on_result": "success", "target": "review"}
  ],
  "loops": [{
    "id": "writing-review",
    "members": ["draft", "review", "revise"],
    "entry": "draft",
    "check": "review",
    "rework_target": "revise",
    "max_iterations": 2
  }]
}
```

检查节点的 `baseline_ref` 可绑定固定生产节点，也可使用 `{"source":"previous"}`：首次复核读取 `draft` 的基线，返工后的复核读取 `revise` 的基线。独立 `agent.lifecycle` 与 `tool.command` 都会保存生产者执行标识、HEAD 和声明文件摘要。显式分组成员只允许可重复激活的 `agent.lifecycle` 和只读 `tool.completion_check`；`tool.command`、发布、通知、外部写入和等待节点必须留在分组外。最终交付应只连接检查的成功出口。所有组员必须能从唯一入口到达，首轮必须沿成功结果到达检查，非检查节点不能绕过检查离开分组；重叠分组、额外回边和不可重放能力会在 `workflow validate` 阶段拒绝。

每个组员的 `max_activations` 必须有限且足够：去掉检查 `failed` 返工边后，只看组员之间的边，分别计算从入口和返工目标可达的组员集合；组员在首轮段可达则计 1 次，在返工段可达则每个返工段计 1 次（最多 `max_iterations - 1` 个返工段），两者相加且至少为 1。因此常规链路的检查节点为 `max_iterations` 次、返工目标为 `max_iterations - 1` 次（兼任入口时为 `max_iterations` 次），而位于返工回路上的中间组员同样至少需要 `max_iterations - 1` 次，首轮与返工共同经过的组员至少需要 `max_iterations` 次。节点激活上限、分组轮次和运行预算任一先到即停；连续复核仍返回相同缺口时以 `no_progress` 停止，不继续消耗轮次。`blocked`、`unknown`、缺少或矛盾的 verdict、系统故障均不进入返工边。运行详情的 `checkpoint.workflow_loop` 保存 `loop_id`、`iteration`、来源执行和结构化缺口，返工目标同时在 `inputs.loop` 收到这些缺口；检查节点的 `outputs.loop` 另保存 `exit_reason`，常见值为 `rework`、`complete`、`max_iterations`、`no_progress`、`invalid_verdict`、`invalid_gaps`、`attempt_error`、`activation_limit`、`run_budget`、`needs_human` 或 `unknown`。定义更新只影响新运行，恢复中的运行继续使用冻结定义和已提交轮次，同一来源检查只分配一次返工后继。

### Goal 轮次、运行预算与安全恢复

未声明 `goal` 的 Agent 节点仍保持单次调用。新运行未写 `strategy` 时默认 `auto`；新配置可显式选择 `native`、`managed` 或 `auto`。`auto` 只选一条已验证路径，满足硬性轮数上限时原生优先，否则选同会话托管，运行中不切换驱动；显式策略不可用或只有 `supports_resume` 声明而未实测时，在 Agent 调用前失败。当前 Codex 0.179.0 原生无法保证 max_turns，显式 native 在首次调用前拒绝。Codex 0.179.0 与 dsh 0.2.2-rc.5 的托管通过实测，其他工具与版本需重新核验。每轮真实 Agent 退出都会读取完成证据：首轮缺件可以在同一激活内补做；默认连续两轮证据位置没有变化才停止，回复措辞、自报完成和日志长度不刷新进展。`expected_outputs` 中的每个文件都会成为 `changed_nonempty` 条件，并与 `checks` 共用上一节的真实证据源。完整配置和失败出口见 [Goal 模式](workflow-agent-goal.md)。

```json
{
  "id": "goal-demo",
  "revision": "pending",
  "trigger": "manual",
  "run_budget": {"seconds": 1800, "tokens": 90000, "max_turns": 4},
  "nodes": [{
    "id": "write",
    "name": "撰写周报",
    "kind": "agent",
    "capability": "agent.lifecycle",
    "budget_seconds": 900,
    "parameters": {
      "role": "implementation",
      "agent": "codex",
      "goal": {
        "strategy": "auto",
        "objective": "按本周合并记录写周报，列出来源。",
        "expected_outputs": ["reports/weekly.md"],
        "max_turns": 4,
        "token_budget": 90000,
        "no_progress_turns": 2
      }
    }
  }],
  "edges": []
}
```

`run_budget` 的三个字段均可选，分别限制从运行创建时刻计算的绝对秒数、所有 Goal 的 token 总量和总轮次。每个 Goal 的 `token_budget` 只计入本次激活的用量。例如两个串联的 Goal 各有 100 token，第一个用完 100 并完成后，第二个仍可使用自己的 100。若同时设置 `run_budget.tokens=100`，第二个 Goal 就不会发起调用。节点 `budget_seconds` 继续有效；Goal 未配置时默认 900 秒。运行、节点和 Goal 中更早的约束先生效，暂停与重启不会延长截止。单轮可以超额，但达到时间、token、轮次或空转上限后不再发起下一轮。声明 token 预算而执行器没有可信计量、累计值倒退或计量形状无效时，运行进入 `needs_reconciliation`，不会把缺失当作零。

运行详情的 `outputs.goal` 保存 `requested_strategy`、`driver`、`selection_reason`、`capabilities`、`turn_count`、`no_progress_count`、`deadline`、`gaps`、`stop_reasons`、`session_id` 和 `usage`。用量按来源与会话分栏：累计事件使用高水位，同一事件重放不重复扣减；可信增量按唯一事件累加。原生 Goal 与线程累计不得混为同一栏相加。托管追加只增加同一激活内的尝试数，成功后继仍只执行一次。`max_activations` 和既有分组限制仍然有效，正常早停不消耗节点 `retry_budget`。

Agent 返回后，若解析用量、提取回复或读取完成证据时抛出异常，系统仍记录该轮和已核实的用量，并保留原始基线。完成结论为 `unknown`，运行进入 `needs_reconciliation`。即使还有重试次数，也不会自动重放该调用。

Agent 以非零码退出时，即使输出声称成功，也按失败调用记录本轮和可信用量。只有完成检查仍有缺口、错误重试次数有剩余且各项预算均允许时，才会重试。例如 `retry_budget=1` 且节点或运行的 `max_turns=1` 时，首次调用失败后不会启动第二次调用。声明了 token 预算却无法核实用量时，保留本轮检查点并等待核对。

`tool.command` 默认仍不能安全恢复未知写入。未声明回执查询的命令和已批准的固定检查命令会原样保留 `{{operation_id}}`。需要跨进程核对时，额外声明 `reconcile_argv`，并在写入命令和查询命令中使用同一个 `{{operation_id}}` 占位符。系统在执行前保存版本化操作意图、基线、attempt 与所有权版本；查询命令必须只读，并输出精确匹配该标识的 JSON：`{"operation_id":"...","status":"committed"}` 或 `"status":"missing"`。已提交只补记结果，并沿用写入前保存的 `baseline_ref`，供下游 `changed_nonempty` 核对。若首次查询返回 `missing`，系统会先确认原写入进程组已静止，再查询同一操作。复查已提交则只补记。复查仍为 `missing` 时，启动写入前再次核对认领令牌、版本、运行和节点状态。查询期间人工取消成功后，不启动补写或后继。释放认领后，即使尚无新持有者，旧执行者也不能提交结果。POSIX 系统在子进程启动时记录其独立进程组身份。如果启动后无法保存身份，执行器会尝试终止并回收进程，保留操作意图并进入待核对，禁止自动重试或进入失败分支。父 CLI 被杀但写入进程组仍存活、身份缺失或当前平台无法核对静止时，均进入待核对，禁止重放。非零退出、超时、无效 JSON、身份不符或其他状态同样进入待核对。没有该查询能力或写入身份的旧中断记录保持只读处理。

### 独立运行与人工响应

`workflow run` 使用 `--input` JSON 对象或 `@file.json`，立即启动本地持久运行；`--detach` 只创建运行，稍后可用 `workflow resume --run <run-id>` 在新进程中续跑。独立运行不需要 GitHub 登录；绑定 Issue 的运行仍需仓库初始化和 GitHub 认证。要通过 HTTP API 和 Console 管理注册仓库的运行，请使用 `--repo-id <注册 ID>` 启动和续跑：`--repo <路径>` 使用的临时仓库 ID 可能与注册 ID 不同，导致 Console 列表与 HTTP 响应端点无法关联该运行。运行详情可在 CLI 查询，Console 按当前仓库列出最近运行，并显示节点产物路径。`wait.human_review` 会挂起运行，响应 `approved` 或带反馈的 `rework` 后沿定义连线继续执行。

```bash
kc workflow run video-pipeline --input '{"topic":"测试短片"}' --repo .
kc workflow run goal-demo --max-nodes 2 --repo . --json
kc workflow runs --standalone --repo .
kc workflow run-show <run-id> --repo .
kc workflow cancel <run-id> --repo . --json
kc workflow respond <run-id> --decision rework --feedback "字幕太快" --repo .
kc workflow respond <run-id> --decision approved --repo .
```

`kc workflow control` 的 cancel 动作先关闭续做，再向当前尝试绑定的持有者发送中断。回执为 unknown 时，工作流已经取消，但仍需核对在途写入。未绑定当前会话时只关闭续做，不会中断历史线程。

`--max-nodes <N>` 只限制本次前台进程推进的节点调用数，N 必须为正数，不提高任何持久预算；在等待边界退出后可由新进程 `resume`。`workflow cancel` 是人工接管入口：它把选中的运行置为 `cancelled`，记录 `manual_takeover`，将仍在途的尝试标为未知，并阻止旧执行者提交。重复取消幂等；之后 `resume` 返回非零且不会新增查询、写入或后继。取消不是暂停，也不会恢复为自动运行。

HTTP API 提供 `GET /api/v1/agent-runner/workflow-runs` 列表、原有 `GET /api/v1/agent-runner/workflow-runs/{run_id}` 详情，以及 `POST /api/v1/agent-runner/workflow-runs/{run_id}/respond`（JSON: `{"decision":"rework","feedback":"..."}`）。Console 不提供审片表单；目标配置和会话控制使用下方专用入口，不复用人工响应接口。

- 列表端点支持 `repo_id`、`workflow_id`、`state`、`standalone`、`limit` 查询参数：`standalone=true|false` 按是否绑定 Issue 过滤；`limit` 默认 100，合法区间 1–1000，超出返回 422；`state` 是自由字符串，取 `pending` / `running` / `waiting` / `needs_reconciliation` / `succeeded` / `failed` / `cancelled`，拼错时静默返回空列表。结果按 `created_at DESC, run_id DESC` 排序。
- `respond` 返回 404 表示运行不存在，或其所属仓库未注册 / 未启用；返回 409 表示该运行当前没有等待中的 `wait.human_review` 节点、正由另一个本机进程推进，或等待节点状态已变化（需重新查询运行）。`decision` 只接受 `approved` / `rework`，多余字段会被拒绝。
- `kc workflow run` / `kc workflow respond` 的退出码：`succeeded` → `0`；`waiting` / `pending` / `running` → `5`；`failed` → `1`；**`needs_reconciliation` 与 `cancelled` 目前也返回 `0`**，不代表运行完成，脚本必须用 `kc workflow run-show <run-id>` 读取真实状态，不能只看退出码。

首批内置模板为 `delivery` 和 `discussion`。讨论模板先认领 Issue，再等待讨论标记。标记到达后，辩论节点按仓库配置运行多 Agent 讨论，在 Issue 发布澄清问题。维护者移除讨论标签并添加 PRD 返工标签后，综合意见与最新评论传入 Issue 正文生成，更新原讨论 Issue 的正文后，其地址与正文传入 PRD 生成。返工节点把 PRD 发布到该 Issue 的 Draft PR，回填 PRD 路径，移除返工标签并进入待执行队列。内容生成 Agent 使用只读配置，创建 Issue 与写入 PRD 由后续工具节点执行。交付模板先在干净的已提交工作树上检查验证证据并重跑验证命令，再将实现节点实际使用的 Agent 传给独立证据验证器作为排除项。Console 人工接管会终止该验证，并将 Issue 交给人工处理。独立证据门禁拒绝且工作树仍干净时，原实现 Agent 收到验证反馈并最多修复两轮，修复后重新检查。仅允许可收尾的门禁错误进入专用收尾。规范 PRD 的归档或收尾产生提交后，回到验证节点。PR 前审核复用仓库的审核与修复策略，审核产生的新提交回到验证节点。发布前核对 Git HEAD 仍与独立验证提交一致，并要求工作树干净。发布节点从运行记录读取独立验证结论，核对远端 PR 的 HEAD 后写入通过标签或黄色警告，再返回 PR 编号供 CI 等待使用，检查结束后按仓库配置进入 PR 后监督，先确认同一个开放 PR 和提交，再调用既有监督与修复策略。能力目录列出可用的 Agent、工具与等待节点、参数、输入输出和恢复约定。

### CI 通过后仍要求等待

内置 `delivery` 从 `builtin-v8` 起将复核画成独立节点。`supervisor` 返回 `wait_for_checks` 后，`wait_for_ci` 先保存检查记录并交还调度权。下次轮询时，同一 PR、同一提交和相同检查摘要仍为成功，节点返回 `unchanged_success`。相同失败继续等待新证据，检查重新排队后再完成则回到常规监督。

- `unchanged_success` 连接到 `recheck`。它复用 `runner.post_pr_supervisor`，补充提示词保存在节点的 `parameters.instructions` 中。
- 复核仍返回 `wait_for_checks` 时，连线进入 `human_input`。该工具核对提交、最新监督记录和人工接管状态，再写入交接原因并标记阻塞。复核通过时仍按原审批路径处理。
- 两个监督节点共用 `repair_pr`。其顶层输入 `{"source":"previous"}` 取触发这次执行的直接上游的同名输出。所有直接上游都必须声明该输出，恢复时沿用已保存的输入。
- 每次等待后复核一次由连线表达。`max_activations` 限制整个运行中的激活次数。默认修复最多三次，复核最多四次，覆盖初始提交和修复后的提交。

旧版普通发布由 daemon 接入新监督子图。已冻结的工作流和仓库自定义定义保留原有连线。没有 `unchanged_success` 连线时，相同的检查结果不会触发复核。

## 创建与修改定义

从内置模板复制到 `.kedacode/workflows/<workflow-id>.json`：

```bash
kc workflow create secure-delivery --from delivery --repo . --json
```

工作流节点可以复用已注册的能力。新节点不会自动获得安全批量接续权限。内置交付图按冻结的能力 ID 和节点类别读取 `WorkflowCapability.local_recovery`，由程序绑定处理器。策略必须明确排除源码修改、模型调用与远端写入。当前只有内置 `delivery.evidence` 的本地检查符合条件。自定义命令、Agent、未审计参数、旧配置和工作流版本变化均不能借同名节点取得授权。新增处理器时同步声明影响、检查输入和版本，并用改名、变更输入与重复确认测试核对边界。

把安全评审插在实现和检查之间时，用 `workflow node insert` 一次保存节点和连线。默认模板的 `implement / success` 已连向 `check`。插入后检查仍引用 `implement` 的 `effective_agent`，不会改成评审者身份。

```bash
kc workflow create secure-delivery --from delivery --repo .
kc workflow node insert secure-delivery --after implement --id security-review --agent audit --prompt "检查改动是否引入安全风险" --repo .
kc workflow validate secure-delivery --repo .
```

省略 `--expected-revision` 时，命令使用本次读取的版本。另一处编辑抢先保存后，旧版本返回 5，需要重新 `kc workflow show` 再决定是否插入。匹配到多条连线时返回 2，并列出候选来源、结果和去向；补上 `--on` 后再保存。

本地命令、人工确认和完整节点规格也可以一次插入：

```bash
kc workflow node insert secure-delivery --after claim --id env-check --command "git --version" --repo .
kc workflow node insert secure-delivery --before publish --id approve --type human-review --repo .
kc workflow node insert secure-delivery --after check --on passed --spec lint.json --continue-on succeeded --repo .
```

`--command` 按 POSIX 引号拆成参数数组，不启动隐式 shell，工作目录仍是该能力的仓库根及受限 `cwd`。`--prompt` 使用 `security_review` 角色，只有明确 `approved` 才继续。`--type human-review` 复用 `kc workflow respond`，只有批准才进入原目标。规格文件使用节点自身 ID，并要求 `--continue-on` 为该能力的实际通过结果。处在回路上的新节点必须在规格中声明正数 `max_activations`。

评审通过后才进入原有的检查节点。评审失败或需要人工介入时，流程停在评审节点。依赖 `{"source":"previous"}` 的连线不能用快捷插入替换。完成检查的 `baseline_ref` 必须继续与生产者直接相连。

节点规格使用稳定节点 ID、显示名称、已注册 `capability`、能力参数和输入绑定。输入可直接提供字面量，也可引用触发上下文或上游输出。验证会拒绝未知能力、重复 ID、悬空连接、不可解析输入和没有激活上限的回路。对完整定义进行批量编辑可用 `workflow apply --file <json> --expected-revision <revision>`。

`agent.lifecycle` 的 `content_target` 可选择 `issue`、`prompt_issue`、`issue_body`、`prd` 或 `draft_pr`。节点按目标输出结构化正文；PRD 节点还要输出 `tasks/pending/**/*.md` 下的仓库相对路径。路径在生成结果检查和写入时共用同一条规则校验。`runner.content_output` 只处理 Issue 内容与 PRD 文件；`prd` 目标只在 Issue worktree 内原子写入，并通过 runner 的受控提交入口记录成果提交。

自定义工作流的可写 `agent.lifecycle` 可以设置 [Goal 模式](workflow-agent-goal.md)，在同一线程内继续执行并核对交付文件。默认保持单次调用。

无 Issue 的 `agent.lifecycle` 节点会收到完整的 `--input` 触发数据，并按生命周期设置解析 Agent 和模型预设；节点显式指定的 Agent 优先，切换 Agent 时不会沿用其他 Agent 的模型参数。自定义角色（如 `security_review`）没有生命周期配置时使用实现阶段的默认 Agent。进程非零退出视为失败，即使输出含有成功标记。`content_generation` 使用所选 Agent 的 `generate` profile，`verifier`、`review`、`security_review`、`planner` 和 `deliberate` 使用 `deliberate` profile，其他角色使用 `run` profile；未配置对应 profile 时节点失败，不回退到可写 profile。profile 的实际只读约束取决于 Agent 的配置与实现。

## 启动与接续

`kc run --issue <N> --workflow <id>` 走明确单 Issue 入口；支持 `--dry-run --json` 预览，退出码为 10。显式指定时不能搭配 `--all-ready`、PRD 路径、接管或发布旁路旗标。普通运行和 daemon 逐张选择，未配置时使用内置 `delivery`。启动前使用普通定向运行的认领准入，并读取 Issue 依赖状态。目标已关闭、被他处占用、阻塞未解除或上游依赖未满足时，不创建工作流运行。退出码 `0` 表示运行完成，`5` 表示等待或运行状态冲突，其他失败保持非零。

```bash
kc run --issue 123 --workflow secure-delivery --repo . --progress
kc workflow resume --run <run-id> --repo . --json
```

定义版本、节点激活、尝试、有效 Agent 配置、checkpoint 和输出写入本机 Console SQLite。启动时传入的一次性实现预设与模型覆盖会随运行持久保存，接续时继续使用该快照；普通阶段配置仍按阶段刷新。监控与人工等待使用持久 checkpoint；常驻 daemon 会接续已到期的等待节点。普通队列和崩溃对账跳过本轮由持久工作流推进的 Issue。显式 `resume` 可要求立即查询等待节点；对于中断的工具节点，适配器先读取已保存目标和恢复账本。未决 Draft PR 创建只按原操作键回查；读不到结果时等待到期再核对，不会立即重复创建。匹配结果会确认原账本；冲突、权限拒绝或预算耗尽进入待核对状态。未知 Agent 调用不会自动重放，需先核对会话与工作树。
`wait.human_review` 的等待**没有到期时间**（`resume_after` 与 `deadline` 都设在约 10 年后），因此 daemon 不会自动接续它；显式 `kc workflow resume` 虽会强制认领该运行，但重跑节点只会重新挂起同一个人工等待。**只有 `kc workflow respond` 或 `POST .../respond` 能推进人工等待节点。**

## Console 查看

生命周期设置页继续提供原有模型预设、阶段绑定、时限和回退编辑；工作流结构与能力详情从同一 API 呈现。运行详情按 run ID 查询冻结 revision、节点执行、checkpoint 和每次尝试的有效配置。只有仓库自定义 Agent 节点开放 Goal 编辑，内置模板、系统流程与冻结运行始终只读。

左侧栏的 **Nodes（节点中心）** 只读展示与 `kc workflow capabilities` 同源的能力目录。仓库选择决定工作流引用和运行记录的范围。表格和卡片共享搜索与 Agent、Tool、Wait 筛选，支持按能力 ID、工作流、节点名和恢复策略查找。点击工作流引用定位到图中的具体阶段。点击能力名称查看恢复说明、原始策略、各阶段声明的执行配置与重试预算，在「输入与输出」查看参数和契约。未声明超时不代表运行时没有限制。

工作流在 `kc` 本机后台调度下继续执行。调度器停止时，等待仍保存在 SQLite；重新启动 daemon 后，已到期的等待会继续。声明了可靠核对器的发布节点可在预算内续入未决写入并只读核对；没有相应能力声明的未知写操作保留待核对状态，未知 Agent 调用不会自动重放。草稿 PR 创建结果未知时，即使分支名和操作标记相同，远端提交与创建时不一致也会停在原节点等待核对，不会再次创建。

绑定 Issue 的工作流 `planner` 角色和 `kc ask` 共用仓库上下文、只读规划器与动作校验；工作流节点将计划写入 `plan` 输出，供后续节点引用。独立运行的 `planner` 则按节点指令处理通用任务，在 `response` 中返回文本，不构造或校验 `kc ask` 的动作计划。

内容节点按生成目标读取 `generated_content.issue_from_prompt`、`issue_from_prd`、`prd_from_issue` 或 `draft_pr` 的 Agent、模板、超时和回退设置。

发布自定义 Draft PR 时，可把生成节点的 `pr_content` 绑定到 `runner.publish_pr` 的 `pr_content` 输入，以沿用生成的标题和正文。`runner.publish_pr` 是纯工具节点：它执行 Git 推送、锚点补全与幂等创建或复用 PR，不会调用内容生成 Agent。未传入上游内容时，它优先读取 `.kedacode/draft-pr-summary.md`；该摘要缺失或为空时沿用确定性回退正文。需要额外润色时，在发布节点前显式串联一个 `agent.lifecycle` 内容生成节点。

### Console 目标配置与执行监控

在 **Workflows → 工作流** 选择注册仓库和自定义流程，点击 Agent 节点即可编辑 Goal。执行方式包括单次、自动、仅原生和仅托管；单次保存不会携带旧 `goal` 字段。目标、预期产物和完成硬条件沿用完整定义校验，硬条件可增删并查看只读摘要。能力预览按当前仓库的实际执行器、profile、入口和 CLI 版本给出依据；未实测执行器、超出已验证版本或不支持的原生模式会显示具体限制并禁止保存。自动策略只预览候选，实际驱动以运行记录为准。

保存入口为 `PATCH /api/v1/agent-runner/workflows/{workflow_id}/nodes/{node_id}`，载荷包含 `repo_id`、`expected_revision` 和完整 `node`。服务端再次校验注册仓库、内置只读边界、能力和 revision，未编辑的节点参数、输入与连线保持不变。冲突返回 409，并在 `current.definition` 携带最新定义；页面保留草稿、展示差异，只有用户明确选择后才采用最新 revision 重试。保存成功只影响新运行。能力预览入口为同路径下的 `goal-capabilities` GET，支持 `repo_id`、`strategy` 和可选未保存 `agent` 草稿。

运行详情并列显示 Loop 分组轮数、节点激活次数和节点内 Goal 轮次，不把三种计数相加。Goal 区域显示实际驱动、选择依据、用量、线程分栏、缺口、停止原因及剩余轮次/token；旧运行缺字段时明确显示未记录，不从当前定义补造历史驱动。`needs_reconciliation` 显示待核对，不提供盲目重跑按钮。

### Agent 会话控制

运行中的精确激活可按实时会话能力请求暂停，确认暂停后可继续，活跃运行也可取消。请求期间按钮防重复，页面只显示“请求中”；收到回执后才分别显示已生效、已拒绝或结果未知，并独立重读运行。取消对话框的“返回”和 Escape 不发送请求。终态停止自动刷新，重新打开页面仍从服务端恢复。控制走 `POST /api/v1/agent-runner/workflow-runs/{run_id}/control`，不复用 `respond`。运行详情、控制响应和页面展开内容会递归脱敏可寻址会话 ID、凭据和完整命令；线程用量只显示来源、计量和数值，不显示 lane 中的会话标识。

已确认暂停后，分叉请求等待回执、结果未知、成功或被拒绝都不会自动续跑父运行。成功分叉后，可用最新回执版本显式恢复父运行；分叉结果待核对或被拒绝时，不能据此恢复。

先用 `kc workflow run-show RUN_ID --json` 核对执行、尝试和控制回执。只对目标尝试发送
`kc workflow control RUN_ID --action pause --execution EXECUTION_ID --attempt ATTEMPT_ID --expected-state-version VERSION --request-id REQUEST_ID`。
支持的动作包括 steer、pause、resume、interrupt、cancel 和 fork。用 `--message` 传递指导内容。
相同请求重试沿用原请求 ID。遇到冲突或结果未知时先回读状态，禁止把请求自动转发到新一轮。

托管会话在绑定线程之前也受进程取消探针保护。控制端点同时核对线程和端点凭据。只读分叉保留父节点暂停状态，需显式恢复。
