# Agent 模型预设（Model Presets in the Lifecycle）

> 配套 PRD：`tasks/archive/P1-FEAT-20260930-130445-agent-model-preset-switching.md`（交付后归档路径）。

一个**命名预设 = 一组（agent + 模型 + 推理档）**。运维者在配置里定义 `plan` / `work` 之类预设；
keda 拉起 agent CLI 时按 agent 级声明式模板注入对应的模型与推理深度参数，不用再手工改各 CLI 的
全局配置。预设再通过 **阶段 → 预设绑定层** 接到各个生命周期——校验可用强模型慢推理、实现可用快
模型高推理；每个阶段只在自己的触发条件满足时读取绑定，不要求所有阶段连续执行。

完全可选：预设、绑定、命令行旗标三者都可以不设置；任何一层都没设时，各阶段的行为与过去
**逐字节一致**（argv 黄金快照零 diff）。

## 1. 定义预设

在 `config.toml`（全局）或仓库 `.kedacode.toml`（仓库级，同键覆盖全局）写：

```toml
[agent_runner.presets.plan]
agent = "codebuddy"
model = "glm-5.3-flash"
reasoning_effort = "max"

[agent_runner.presets.work]
agent = "codebuddy"
model = "deepseek-v4.1-flash"
reasoning_effort = "high"
```

- `agent` 必填，须已注册（`[agent_runner.agents.<name>]` 或内置）。
- `model` / `reasoning_effort` 可选；两者都缺省时预设只改 agent 路由，不改 argv。
- 未知预设名在解析期 fail-fast（带已定义清单），绝不静默回落——"切了模型"不能成为假象。

枚举全部预设：`kc agent presets`。

**预设属于机器，不属于默认模板。** 具体模型选择是维护者或某台机器上用户的偏好，不是产品
默认值，所以仓库根 `config.toml` 只保留**注释掉的写法示例**，不携带任何生效的
`[agent_runner.presets.*]` 或 `[agent_runner.lifecycle_presets]` 绑定；首次创建
`~/.kedacode/config.toml` 时写入的是代码内最小骨架（不含任何预设与阶段绑定，见
[配置说明](configuration.md#agent-runner-repo-config)）。把个人预设写在自己的机器级配置里，
或用 `kc agent preset set … --scope global` / `kc agent setup` 落盘；已经存在的历史配置
不会被自动改写，但其中的个人预设与本机可用性无关，指向没装的 agent 时会被启动前门禁点名
（见 [Agent Runner 使用指南](agent-runner.md#agent-pre-run-gate)）。

## 2. Agent 级模型参数模板

模型参数怎么注入由**每个 agent 自己声明**（`[agent_runner.agents.<name>]`）：

```toml
[agent_runner.agents.codebuddy]
model_args = ["--model", "{model}"]
reasoning_effort_args = ["--settings", "{\"reasoningEffort\":\"{effort}\"}"]
```

- 七个内置 agent 都声明了 `model_args`：`claude` / `codebuddy` / `qoder` 用 `--model`，
  `codex` / `kimi` / `opencode` 用 `-m/--model`，`pi` 用 `--model`（后四个以本机
  `--help` 确认，未做端到端实跑）。
- `reasoning_effort_args` 只有 `codebuddy`（`--settings reasoningEffort`）、
  `qoder`（`--reasoning-effort`）与 `pi`（`--thinking`）声明；其余 agent 保持为空。
- **为空表示"未核实语法"**：该 agent 命中带模型/推理档的绑定时直接报错
  （`ModelNotSupportedError`，指名 agent 与缺失模板），绝不静默忽略。
- 注入位置：profile `args` 之后、展开器与 `tail_args` 之前；占位符闭集扩为
  `{cwd}` / `{worktree}` / `{prompt}` / `{model}` / `{effort}`。
- 预览注入结果：`kc agent doctor <agent> --preset <名> [--json]`（doctor 是 what-if 工具，
  不做"执行 agent == 预设 agent"的丢弃判定，模板缺失时如实报错）。

## 3. 阶段 → 预设 绑定

```toml
[agent_runner.lifecycle_presets]
verifier = "plan"        # 校验用强模型慢推理
implementation = "work"  # 实现用快模型高推理
```

九键闭集与生命周期 Agent 矩阵同键（implementation / fix / closeout / verifier / review /
supervisor / planner / content_generation / deliberate）。

**绑定后该阶段整体由预设决定**：agent、模型、推理档都取预设声明——遮蔽矩阵同键的 agent
声明。生效 agent 也随之变化（`resolve_lifecycle_agent` 返回预设声明的 agent）。

优先级（高到低）：

1. 命令行显式 `--agent`（绑定让位，模型绑定由换人丢弃规则处理）；
2. 命令行 `--preset` / `--model` / `--reasoning-effort`（一次性锚定 + 同名字段覆盖）；
3. PRD 头部 `lifecycle_presets` 块（除 planner 外八键，随 Issue 流动）；
4. 仓库 `.kedacode.toml` > 全局 `config.toml`（同键仓库层赢）。

未绑定预设的阶段：继续走生命周期矩阵 / 既有散落键 / 内置默认，行为零变化。

### executor 阶段的继承

`fix` / `closeout` 未自绑预设时跟随实现者，并**继承实现阶段的模型绑定**（同一 agent、同一
模型命名空间，不算换人）。它们自绑预设时用自己的绑定。

## 4. 换人丢弃规则

不同 CLI 的模型命名空间互不相通（codebuddy 的 `--settings` 对 claude 无意义），因此：

- 执行 agent 与预设声明 agent **不一致**（跨 agent 回退、显式 `--agent` 换人）时，模型绑定
  整体丢弃并写 WARN 日志；绝不把 A CLI 的模型参数塞给 B CLI。
- 同 agent 的原地瞬态重试不换人，绑定保持有效。
- 绑定生效的 attempt 在账本（`attempt_records`，schema v6）写入实际生效的 `preset` / `model`；
  未绑定或被丢弃为 NULL。

## 5. 命令行一次性旗标

| 命令 | 锚定阶段 | 旗标 |
|---|---|---|
| `kc run` / `kc daemon` | implementation | `--preset <名> [--model <id>] [--reasoning-effort <档>]` |

| `kc ask` | planner | 同上 |
| `kc issue create` | content_generation | 同上 |
| `kc agent doctor` | what-if 预览 | `--preset` / `--model` / `--reasoning-effort` / `--lifecycle <键>` |

- `--preset` 把该阶段锚定到指定预设并**覆盖绑定同名字段**；`--model` / `--reasoning-effort`
  是预设同名字段的一次性覆盖（必须与 `--preset` 同用）。
- 仓库层 `.kedacode.toml` 的显式绑定仍会赢过 CLI 合成的全局层绑定；PRD 块（随 Issue 流动）最高。
- PRD 头部块写法（与 `lifecycle_agents` 块同型）：

```markdown
- lifecycle_presets:
  - verifier: plan
  - review: work
```

## 6. 排查与观测

在 Dashboard 打开 Issue，选择「执行配置」。页面按工作流和子流程列出 Agent 节点，可在运行前后核对以下信息。

- **尝试快照**来自本轮工作流保存的节点配置。一个节点多次尝试时，展示最近一份可用快照。
- **配置预览**用于没有快照的节点，按当前仓库设置、可读取的 PRD 覆盖和已保存的单次参数展示。没有关联运行时按默认工作流预览。条件分支可能跳过，预览也会随配置变更而变化。
- **实际调用**逐次列出执行器、下发模型、上报模型及已记录的思考强度。只有账本明确记录执行器回退时才标为回退。缺少上报时，下发值不能证明执行器实际使用了该模型。

查看其他轮次的调用请切回「执行过程 → 调用明细」。修改默认配置请前往「Repositories → 执行器与模型」。


- `kc agent presets`：列出全部预设，并附带该预设绑定的 agent 在本机**装没装**
  （机读字段 `agent_available`）。预设本身合法不代表这台机器跑得动它。
- `kc agent doctor <agent> --preset <名>`：预览将被执行的完整 argv。
- `kc agent doctor --lifecycle <键>`：按阶段视角打印"解析出的 agent + 绑定的模型参数"；
  fix / closeout 在无实现者上下文时如实返回 `follows_implementation`。
- `kc agent list` / `kc agent setup --dry-run`：打印这台机器逐个 agent 的可用性
  （`available` + 解析到的 `bin_path`，未安装为 `null`），与 Settings 页面读同一份事实。
- **绑预设的 agent 没装时，改的是预设不是矩阵**：启动前门禁按"预设优先于矩阵"解析，
  因此报错点名的是预设（`stage 'review' (preset 'fast') resolves to agent 'kimi' …`），
  要么装回该 CLI，要么换/改预设。`kc agent setup --stage <键> --preset <名>` 是引导式
  绑定入口，它只接受本机装了的 agent；`kc agent setup --agent <名>` 写矩阵时会**先解绑**
  该阶段的预设，否则新选择永远不会生效。完整口径见
  [Agent Runner 使用指南](agent-runner.md#agent-pre-run-gate)。
- attempt 账本 `attempt_records` 新增 `preset` / `model` 可空列（schema v6，自动迁移）。

## 7. 统一设置页与持久化 CLI（生命周期 Agent / 模型 / 推理深度）

上述预设与绑定过去只能在多份 TOML 与逐阶段 doctor 之间手工拼；现在有一个跨全局 / 仓库
范围的**统一设置页**和一组**持久化 CLI**，读写同一份 `presets` / `lifecycle_presets` /
回退候选事实源（不新建第二套配置、不入库）。

### 7.1 Repositories 执行器与模型页

路由 `/app/repositories/lifecycle/`（Repositories 顶层与「仓库列表」平级；点击「仓库列表」中的 `repo_id` 直接进入该仓库的配置并预选仓库，Backlog 仓库行齿轮也沿用此入口）。旧路由 `/app/settings/lifecycle/` 保留并转到新页面，同时保留查询参数。Settings 主页面 `/app/settings/` 仍管理 Agent 路由标签；生命周期设置页通过吸顶 Tab 切换以下三块，每次显示一个区块：

- **生命周期矩阵**：九阶段各自的最终生效 Agent / 模型 / 推理深度 / 绑定预设与**逐字段来源**
  （预设 / 继承 / Agent 默认 / 未支持，或来自哪一层）。缺省与不支持如实标示，不猜外部 CLI
  默认。阶段通过**绑定命名预设**设定显式值；`fix` / `closeout` 未绑定时继承实现阶段。
- **模型预设**：双列卡片 upsert `(agent, model, reasoning_effort)` 三元组，编辑前展示该共享
  预设当前绑定的所有阶段；删除预设连带解绑其阶段绑定。仍被**回退候选**引用的预设不能删除
  （保存前 422 并点名候选，需先在回退区清除候选绑定）。删除只移除当前范围层的预设表——
  仓库范围删除被全局同名预设托底的覆盖时，阶段 / 候选引用自动回落到全局预设、不算悬空；
  全局删除被仓库继承引用而仓库无自有副本时才是真正的悬空，会被拒绝。
  新建表单不内置模型目录；不确定模型标识时，可让 AI 助手根据所选 Agent 推荐模型并帮你补充预设，模型也可留空沿用 CLI 默认。
- **执行器回退候选**：有序候选链，每个候选可选绑定**同 agent** 的预设（见 §7.3）。保存时将完整候选链和最大切换次数一起写入所选范围。仓库保存非空列表后会整体覆盖全局链，清空列表后恢复继承全局候选，最大切换次数仍按仓库保存的值生效。

范围选择器在「全局」（`config.toml`）与「仓库」（该仓库 `.kedacode.toml`）间切换；仓库范围选择预设只写当前仓库。无仓库级预设绑定时，选择器显示「继承全局配置」及当前全局预设名；若阶段绑定继承自全局，清除本层绑定是无操作并提示已经继承、无需更改；需要仓库使用不同配置时，选择仓库预设覆盖。若阶段绑定声明在个人覆盖 `.kedacode.local.toml`，绑定来源标为「个人覆盖 .kedacode.local.toml」、选择器只读，直接修改该文件即可（页面只写 `.kedacode.toml`，API 对这类阶段的改写返回 422）。页面展示
的是所选**基线**，PRD 头部覆盖与单次 `--preset/--model/--reasoning-effort` 仍可在其上进一步
覆写（页面会提示，不把基线冒充成某个 PRD 的最终值）。保存只提交改动过的键，写前完整校验、
写后从磁盘重载返回新视图。

若已有配置中的阶段绑定指向未定义的预设，矩阵会保留绑定名并标明来源和未解析状态；绑定下拉也会显示
「预设未定义：名称」，不会把悬空引用伪装成未绑定。打开下拉后可选择清除该层绑定，或先重建同名预设。

<a id="cli"></a>

### 7.2 持久化 CLI

与页面调用同一 core 用例 / TOML editor。**读取可自动推断 effective 范围；所有写入必须显式
`--scope`，仓库写入必须显式给 `--repo-id`（或 `--repo`）**，避免脚本在 cwd 不明时写错文件：

```text
kc agent lifecycle list [--scope effective|global|repository] [--repo-id <id>] [--output json]
kc agent lifecycle set   <stage> --preset <name> --scope global|repository [--repo-id <id>]
kc agent lifecycle unset <stage>                --scope global|repository [--repo-id <id>]
kc agent preset set      <name> --agent <agent> [--model <id>] [--reasoning-effort <档>]
                          --scope global|repository [--repo-id <id>]
kc agent fallback list   [--scope effective|global|repository] [--repo-id <id>] [--output json]
kc agent fallback candidate add    --agent <a> [--preset <p>] [--position <n>] --scope … [--repo-id <id>]
kc agent fallback candidate preset set   <position> --preset <p> --scope … [--repo-id <id>]
kc agent fallback candidate preset unset <position>            --scope … [--repo-id <id>]
kc agent fallback candidate remove <position> --scope … [--repo-id <id>]
kc agent fallback candidate move   <position> --to <n>  --scope … [--repo-id <id>]
```

- `lifecycle list` / `fallback list` 输出固定九行 / 有序候选，`--output json`（或 `--json`）字段
  名稳定、顺序确定，含 scope / repo id 与来源；写命令成功后重新打印生效视图（写后 fresh 读）。
- `kc agent lifecycle list` 和 `kc agent setup` 会比较 `verifier`、`review`、`supervisor`
  与 `implementation` 的生效模型 ID。命中时在 stderr 合并提示一次，列出共用模型的阶段，
  建议高风险任务使用更强的模型。不同的预设名或推理强度仍算同一模型，未显式指定模型的阶段
  跳过比较。`setup --dry-run` 有写入计划时按计划结果比较。提醒不影响保存、退出码或任务运行。
- `preset set` 是 **upsert**：省略 `--model` / `--reasoning-effort` 表示该预设不显式设置该字段。
  要设三元组先 `preset set` 再 `lifecycle set` 绑定；`lifecycle unset` 只删当前层该阶段的绑定
  （仓库层清除后回落全局，全局清除后回落既有直接 Agent / legacy / 内置默认）。
- **删不掉的东西不能报成功**：`lifecycle unset` 要求该阶段在**目标层**确有绑定，删除预设要求
  该预设由**目标层**声明。在仓库范围解绑一个只由全局层绑定的阶段、或删除一个只有全局层声明的
  预设，都不会改动任何配置文件——这类请求以用法错误（2）退出并指出该改哪一层，文件字节不变。
- **个人覆盖的绑定只读**：阶段绑定声明在 `.kedacode.local.toml` 时，`lifecycle list` 的仓库视图把
  该行 `field_sources.preset` 标为 `local_override`（人读输出带 `binding:local-override`）；在仓库
  范围对它 `lifecycle set` / `unset` 以用法错误（2）退出并指明该文件，`.kedacode.toml` 不变——
  个人覆盖同键优先，写进 `.kedacode.toml` 也不会生效。
- 未知 stage、未注册 agent、未知预设、预设 agent 与候选执行器不一致、给缺 `reasoning_effort_args`
  模板的 agent 设非空 effort——都在**写文件或调用 agent 前**返回可诊断的非零退出，目标文件字节不变。
- 目标配置文件本身不是合法 TOML 时，写命令以一般错误（1）退出并提示先修复该文件；原文件一字
  不动，不会被"重写"成一份能解析但丢掉注释与其余段落的新文件。
- **同一次操作持有一把按目标路径派生的写锁**（`<config>.lock`），覆盖"读基线 → 校验 → 落盘"
  整段：`config.toml` 同时被页面保存、registry 写入与 CLI 调用改动，串行化才不会互相丢键，
  也不会用一份过期快照整体替换掉候选数组。抢锁是有界等待，等满仍被占用时以冲突（5）退出，
  文件不变——这条失败的含义是"原样重试"，不是"设置没写对"。
- `--scope global` 与 `--repo-id` / `--repo` **互斥**：全局层写的是机器级 `config.toml`，仓库选择器
  在这里没有任何作用，同时给出按用法错误退出（2），不静默落到机器级配置。预设名写入前去掉首尾
  空白，落盘键与可绑定名字始终是同一个。
- 候选命令的 `--scope repository` 写的是**该仓库配置文件**里的
  `[[agent_runner.runner.agent_fallback_candidates]]`（不是机器级文件）。数组表按**整体接管**
  合并：写入前会把该仓库当前的**生效**候选链（机器级数组，或旧 `agent_fallback_order` 的折叠
  结果）连同新候选一起物化进仓库文件，并写下该仓库的 `max_agent_switches`；此后该仓库不再跟随
  机器级候选链的改动。所以只想调整机器级链请用 `--scope global`；要让某仓库回到继承状态，删掉
  仓库文件里那一段候选表。页面「执行器回退」区也可按范围保存（见 §7.1）。
- 既有 `kc agent presets` 与 `kc agent doctor` 保持兼容；单次运行旗标不调用这些持久化命令。

### 7.3 执行器回退候选预设（FR-9 / FR-10）

回退候选链有两种写法，运行时以有序数组表为事实源：

```toml
[[agent_runner.runner.agent_fallback_candidates]]
agent  = "claude"
preset = "claude-max"     # 可选；该候选被轮到时用这个预设的模型 / 推理档

[[agent_runner.runner.agent_fallback_candidates]]
agent  = "claude"          # 同一 agent 可用不同预设再来一步
preset = "claude-high"

[agent_runner.runner]
max_agent_switches = 3     # 预算按候选步数计，同 agent 另一预设也各占一步
```

- 数组非空时整体接管候选链；为空时读旧 `agent_fallback_order` 字符串列表，折叠成**无预设**
  候选，行为逐字节不变。
- 去重单位是 `(agent, preset)`：完全相同的组合被拒绝，同一 agent 的另一预设是独立候选。
- 候选 preset 的 agent 必须与候选 agent 一致；绑定的预设若带模型 / 推理值，须有对应参数模板
  （复用生命周期预设校验）。
- 预设**只在链条轮到该候选时**应用；一次性 `--agent` 换人不消费此映射；主 agent 的模型绑定在
  换人时丢弃（各 CLI 命名空间不同），与"候选自带 preset"是两条独立路径。
- 数组表**也能按仓库声明**（该仓库 `.kedacode.toml`）：仓库数组非空时对该仓库整体接管机器级
  链，不与机器级逐条合并；为空时继续继承。写入方式见 §7.2 的 `--scope repository`。
