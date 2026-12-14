# PRD: 把审议与决策从写死阶段改为工作流节点组合，并下线 kc ask 与写死辩论轨道

> ✅ **交付前置**：无，可立即开工。
> 结构化声明见 §8 Delivery Dependencies，**那里是唯一事实源**。

> ⬜ **验收状态**：未开工。
> 本行是 §9 Acceptance Checklist 的投影，**那里是唯一事实源**。

> 本 PRD 分两个 altitude，分别服务不同读者，自上而下阅读：
>
> - **Part A · 人审层 (Review Layer)** — 需求方 / 验收人读这部分，决定"该不该做、做得对不对"，并通过风险地图知道**哪些地方必须亲自确认**。Part A 不出现实现机制、文件路径、命令。
> - **Part B · 执行器层 (Build Layer)** — 实现者（人或 Agent）读这部分动手。人只在 Part A 风险地图**点名处**下钻审查，其余默认交执行器 + 自动门禁（hook / 测试 / 架构检查）。

---

## Feature Overview (功能一览)

> 本节是 §10 Functional Requirements 的白话投影，**那里是唯一事实源**；行为验收以 §1 的行为样例表为准。

- **一个节点的结果可以同时流向多个节点，多个上游可以汇合成一次下游执行**（FR-1、FR-2）
- **扇出分支可以声明并行，默认仍是串行，并发只发生在同一个进程内**（FR-11）
- **"等人回 Issue 评论"成为通用等待能力，不再绑死讨论标记**（FR-3）
- **多角色审议由工作流定义拼出来：角色、轮次、综合者都写在定义里，改流程不改代码**（FR-4、FR-5）
- **内置讨论模板改成纯节点组合，写死的辩论引擎不再被任何节点引用**（FR-5）
- **`kc ask` 与 `kc deliberate` 两个写死入口下线**（FR-6、FR-7）
- **写死轨道（daemon 讨论调度、生命周期"辩论"与"决策"两个阶段键、辩论配置段）一并移除**（FR-7、FR-8）
- **Console 的生命周期矩阵与能力目录不再出现已下线项**（FR-9）
- **交付主链（实现 / 修复 / 收尾 / 校验 / 审核 / 监督）行为保持不变**（FR-10）

---

# Part A · 人审层 (Review Layer)

## 1. Introduction & Goals

### Problem Statement

现在"审议"和"决策"在 kc 里有两套并行实现，而且两套都写死：

1. **写死轨道**：daemon 会自动驱动带"讨论"标记的 Issue 走一轮多角色辩论，有独立的命令行入口、独立的生命周期阶段、独立的标签和独立的配置段。
2. **工作流轨道**：工作流里确实已经有一个"多 Agent 辩论"节点能力，内置讨论模板也接了它——但这个节点只是把同一套写死引擎包了一层。角色、轮次、综合者都来自配置段而不是工作流定义，所以想改审议流程仍然要改配置和代码，定义里改不动。

引擎层面还有一个更基础的限制：定义校验**拒绝同一个结果流向多个目标**，所以"三个角色各自独立审议"这种形状在当前引擎里根本表达不出来——这正是写死引擎一直没法被节点替代的根因。

仓库可观察的现状事实：

- 讨论产物目录里最新一份停在 **2026-07-05**（距今约 5 个月），`kc ask` 的审计目录**从未出现过**——两条轨道实际上都没在用。
- 但它们的维护面很大：审议相关引用在 `src/` 里跨 64 个文件、375 处，生命周期阶段是九键闭集里的一键（导入期强校验），标签、daemon 调度、内置模板、配置段、文档、随包 skill 都跟着它走。
- 已有的工作流执行器其实**已经按"匹配到的边"生成后继列表**，也就是说扇出只差校验规则这一道门。

### Interpretation (解读回显)

这是你**前置批准**的对象，也是唯一能拦住"解读错了"的关卡——oracle 和实现都是同一份解读的产物，解读错了它们会互相印证，下游检查全绿在错的行为上。散文没法逐条否证，所以先给可以逐格改的具体样例。

| 验证方式 | 输入 / 操作 | 期望观察到的结果 |
|---|---|---|
| 👀 人审 + 自动验证 | 打开管理面板的生命周期设置页与能力目录页 | 两处都不再出现"辩论"与"决策"阶段、"多 Agent 辩论"能力；其余阶段与能力原样保留 |
| 🤖 自动验证 | 一份定义让"评审"节点的成功结果同时连到"架构师""怀疑者""实现者"三个节点，三者再都连到声明"等全部上游"的"综合"节点，然后启动运行 | 三个角色节点各执行一次，"综合"只执行一次且输入包含三者输出，运行最终成功 |
| 🤖 自动验证 | 同一份定义里"综合"节点**不**声明等全部上游 | 行为与今天一致：每条入边各激活一次，不静默改变既有语义 |
| 🤖 自动验证 | 执行 `kc ask` 与 `kc deliberate` | 两者都不再是命令，返回未知命令的非零退出码，且不写任何审计或讨论产物 |
| 🤖 自动验证 | 对一份引用已下线"多 Agent 辩论"能力的自定义定义执行校验 | 明确报"未知能力"并点名该能力，不静默通过 |
| 🤖 自动验证 | 用默认流程跑一个就绪 Issue 走完实现、校验、审核、监督 | 各阶段行为与今天一致，没有阶段被静默改道 |

表中各行的"输入 / 操作"和"期望观察到的结果"会原样转成 §7.6 的验收 oracle——改这里的一格，等于改对应的验收标准。

**我默默定了这些**（没问你、我自己定的歧义点）

- 保留每个 agent 的 `deliberate` 调用档位（profile）：校验、审核、决策等角色共用它，删掉会打断交付主链；下线的是"辩论"阶段与能力，以及按决策四处理的"决策"键。
- 扇出分支默认仍由执行循环依次推进；是否允许声明并行按决策五处理，角色独立性始终靠"输入不引用兄弟节点输出"保证。
- 不迁移、不清理历史讨论产物与历史 Issue 评论。
- 节点模型新增的字段保持可选，定义格式版本号不变，旧定义继续可读可跑。
- 引擎语义变更只对**新建或显式声明**的定义生效，既有定义的行为逐字不变。

**我理解为不做**（你可能想要、但我读成不在范围内的）

- 不做"运行中的工作流迁移到新定义版本"——在途运行仍然冻结定义。
- 不做通用 DAG 调度器或多进程分片推进同一运行；是否允许单进程内的声明式并行按决策五处理。
- 不把 `kc ask` 的规划能力改造成给主 Agent 用的提示词模板——那是主 Agent 侧的事，不在 kc 里做。

读成"把写死的审议与决策轨道换成由通用节点拼出来，并把入口一起下线"，不是"再做一个更强大的辩论引擎"，也不是"给辩论能力换个名字保留下来"。会改变方案含义的关键边界有四条：交付主链的阶段与行为不变；`deliberate` 调用档位不动；扇出与汇合是引擎语义变更但既有定义逐字不变；已下线的能力必须报明确错误而不是静默通过或静默忽略。

**实现前确认：** 请直接在本 PRD 中确认；若内容不准确，先修改再勾选。

- [ ] 我确认这段解读与行为样例准确表达了我的需求。

### What The User Gets

改完之后，想让几个角色各自独立审议再综合，只需要写一份工作流定义：每个角色是一个普通节点，提示词、用哪个 Agent、跑几轮、谁来做综合、等人回评论后怎么继续，全部写在定义里，改流程不用改代码也不用改配置。写死的两个入口（`kc ask`、`kc deliberate`）和自动讨论调度不再存在，kc 的命令面、配置面和管理面板都少掉一整块；同时交付主链的行为一点不变。

### Measurable Objectives

- 一份声明了扇出与汇合的定义能通过校验并真实跑通：三个角色节点各执行一次，汇合节点只执行一次。
- 未声明汇合的定义，其节点激活次数与改动前逐字一致（既有定义零行为漂移）。
- `kc ask` 与 `kc deliberate` 不再是命令；命令清单里不再列出它们。
- 引用已下线能力的定义在校验时报出明确的"未知能力"错误。
- 管理面板的生命周期设置页与能力目录页不再出现"辩论"与"决策"阶段、"多 Agent 辩论"能力。
- 声明并行的定义在运行记录里出现并发分支，且任一分支先完成时运行状态不会被提前判定。
- 默认流程跑一个就绪 Issue 的阶段行为与改动前一致。

---

## 2. Human Review Map (介入与风险地图)

这一节只列需要人判断的决策。文件移动、代码检查、构建和回归测试由执行器完成，不要求 reviewer 逐项阅读实现细节。

### 决策一：扇出与汇合的引擎语义

建议同时做两件事：允许同一个结果连到多个目标节点；并让节点可以**显式声明**"等所有入边都完成后再执行一次"。不声明的节点保持今天的行为——每条入边各激活一次。

为什么必须显式声明：今天一个节点有两条入边时会被激活两次，超过激活上限会直接把整次运行判失败。如果把"多条入边自动变成等全部上游"，那么仓库里已有的、靠多次激活工作的定义会静默改变行为。显式声明让新语义只对写了新字段的定义生效。

主要风险：这是运行状态机的语义变更。汇合节点在等待期间必须保持"等待"而不是"失败"，并且它的输入要能从全部上游的完成记录里解析出来；做错会让运行卡住或把成功判成失败。

**请确认：** 接受"扇出 + 可选的等全部上游汇合"这个组合吗？还是这一轮只放开扇出、汇合留到以后？

**实现前选择：** 把推荐项标出来但不要预先勾选。

- [ ] （推荐）扇出 + 节点可选声明"等全部上游"，未声明时保持现有语义
- [ ] 只放开扇出，汇合用后续单独的能力解决
- [ ] 这一轮不改引擎，接受"串行多角色"的弱化审议形态

**验收：** 一份带三个角色扇出和汇合的定义，用真实命令启动运行后，运行记录里三个角色各执行一次、综合节点只执行一次；另有一份不声明汇合的定义，激活次数与改动前一致。

### 决策二：等待 Issue 评论的能力形态与人工响应契约

建议新增一个通用的"等待 Issue 评论"等待能力，替换掉现在只能等"讨论标记"的那个专用能力，并且让现有人工响应入口（命令行与 HTTP）都能唤醒它。

为什么不直接沿用现有专用能力：它把"讨论"这个具体流程写死进了能力契约（只能等两种固定标记），别的流程用不了，继续保留就等于把写死的轨道换个地方留着。

主要风险：人工响应入口是对外契约。扩展它会影响命令清单、机器可读输出和面板的只读展示；如果这一轮不想动对外契约，就只能先用现有的人工确认能力加手动响应，把"自动读评论"留到以后。

**请确认：** 接受扩展人工响应入口来支持新的等待能力吗？

**实现前选择：**

- [ ] （推荐）新增通用等待评论能力，并扩展人工响应入口支持它
- [ ] 保留现有专用等待能力，只把它从"讨论专用"放宽成通用参数
- [ ] 这一轮不做等待评论能力，讨论流程先用现有人工确认能力手动推进

**验收：** 用新能力拼出的讨论流程真实启动后停在等待状态；评论到达后同一次运行继续推进并把结果写回 Issue；人工响应入口对该等待节点生效。

### 决策三：下线范围与兼容策略

建议一步到位：`kc ask`、`kc deliberate` 两个命令直接下线，不留过渡期；"多 Agent 辩论"能力下线，引用它的定义在校验时明确报错；"讨论"标签**保留在标签集合里但不再被调度**，这样历史 Issue 上已有的标签不会变成无法识别的标签。

依据是仓库里的使用痕迹：`kc ask` 的审计目录从未出现，讨论产物最新一份停在 5 个月前。留过渡期只会把双轨状态延长一倍时间。

主要风险：这是破坏性的命令面与能力面变更。外部 Agent 如果依赖命令清单里的 `ask`，升级后会直接失败；把标签从同步集合里移除，会让历史 Issue 上的标签在队列视图和标签校验里变成未知标签。

**请确认：** 直接下线不留过渡期，还是保留一个版本的提示期？讨论标签是保留还是从同步集合移除？

**实现前选择：**

- [ ] （推荐）直接下线两个命令与辩论能力；标签保留但不再被调度
- [ ] 保留一个版本的提示期后再下线；标签保留但不再被调度
- [ ] 直接下线两个命令与辩论能力；标签同时从同步集合移除

**验收：** 两个命令不再存在且不写任何产物；命令清单里不再列出它们；引用已下线能力的定义校验时明确报"未知能力"；带讨论标签的历史 Issue 不会因为标签未知而报错。

### 决策四：生命周期闭集收到七键（含"决策"键与 standalone 分组）

建议把"决策"键（`planner`）与"辩论"键一起从九键闭集里摘掉，闭集变成七键，并同时移除只装了"决策"键的 standalone 触发入口分组。

依据是复核结果：`kc ask` 下线后，"决策"键在矩阵层已经没有独立价值——工作流里的规划节点不依赖它，删键后走自定义角色路径（用节点上的 `agent` 参数或 runner 默认 Agent），节点上的 `preset` 也不受影响。要连带处理三处：standalone 分组会变成空组而被导入期校验拒绝，必须一起删；PRD 级覆盖对它的排除逻辑可以简化成"全部键可覆盖"；它回落到交互式决策配置段的分支要随配置段一起删。

主要风险：这是配置面的破坏性变更——机器级配置里现在确实写着这个键，删键后会在配置加载期报错，必须同轮清理配置、文档与测试；另外矩阵层将失去"给规划角色指定 Agent 或预设"的能力，只能写在节点参数里。

**请确认：** 是否连"决策"键一起删（闭集收七键）？还是保留它、只删"辩论"（闭集收八键）？

**实现前选择：**

- [ ] （推荐）"决策"与"辩论"一起删，闭集收七键并移除 standalone 分组
- [ ] 只删"辩论"，保留"决策"键与 standalone 分组（闭集收八键）

**验收：** 生命周期设置页只剩七个阶段；配置或 PRD 头部写已移除的键会在加载期明确报错并点名该键；工作流里规划角色的节点仍能执行，Agent 来自节点参数或 runner 默认。

### 决策五：扇出分支是否并发执行

建议做成**声明式并行、默认串行**：扇出的分支可以在定义里声明并行，默认仍由执行循环依次推进；并行只发生在同一个进程内，不引入多进程分片或通用调度器。

依据是复核结果：运行存储已经支持一次结果入队多个后继、按状态原子认领单个执行、在同一事务里结束激活并创建后继，所以并发的门槛比原先假设的低；真正的收益是省墙钟时间（三个角色各跑几分钟，串行要等三倍）。但并发会带出三项必须先解决的约束——运行状态不能在还有分支在跑时被提前判定、同一工作树里的并发写会互相踩、并发会同时占用多个 Agent 额度——这三项都写进了 Part B。

主要风险：角色独立性并不依赖并发（靠输入不引用兄弟输出即可），所以并发是"更快"而不是"更对"；约束处理不干净的话，会把一次可预期的串行失败变成难以复现的并发失败。

**请确认：** 扇出分支是否允许声明并行？

**实现前选择：**

- [ ] （推荐）声明式并行、默认串行，并按 Part B 的三项约束实现
- [ ] 扇出分支一律并行，不加声明
- [ ] 保持串行，本 PRD 不做并发，留到后续

**验收：** 声明并行的定义在运行记录里出现多个同时在跑的分支，任一分支先完成时运行不会被提前判成成功或失败，汇合节点仍然只执行一次；未声明并行的定义行为与改动前一致。

### 自动门禁，不需要逐项人工审阅

- 定义校验与执行循环的改动由现有工作流测试加新增的扇出、汇合、未知能力用例覆盖。
- 下线入口的清理由仓库级搜索断言覆盖：确认没有残留的命令注册、配置段、能力注册和文档引用。
- 交付主链回归由既有测试与面板端到端用例覆盖。
- 文档、随包 skill 与命令清单的同步由文档与 skill 的搜索断言覆盖。

### 本次明确不涉及

本次不涉及数据库结构迁移、不涉及鉴权与计费、不涉及破坏性数据操作；讨论产物的历史文件与历史 Issue 评论一律不动。

---

## 3. Usage And Impact After Implementation

写 PRD 时即填写，描述实现后的**目标态使用脚本**（消费者视角），作为构建目标和回头验证的依据；不是事后日志。

### 主 Agent（通过 kc 命令行驱动 kc 的外部 Agent）

从命令行进入：读工作流列表与能力目录，决定用现成定义还是新建一份，然后启动运行、轮询进度、对等待节点做人工响应。变化：`kc ask` 与 `kc deliberate` 不再可用，多角色审议要通过工作流定义表达；能力目录里不再有"多 Agent 辩论"，改为通用 Agent 节点加等待评论能力。不变：启动、续跑、查询运行、响应的命令形态与机器可读输出保持不变。

### kc 使用者 / 运维（跑守护进程、看队列）

从守护进程与队列视图进入。变化：守护进程不再自动驱动带讨论标记的 Issue，也不再装配辩论执行器；配置里不再有交互式决策段与辩论段。不变：认领、实现、校验、审核、监督、发布与 PR 值守的调度行为不变。

### 管理面板用户（生命周期设置页、能力目录页）

从面板进入，查看与编辑阶段绑定的 Agent 与模型预设、浏览能力目录。变化：生命周期矩阵少掉"辩论"与"决策"两行，能力目录少掉"多 Agent 辩论"与讨论标记等待两项。不变：其余阶段的编辑能力、只读视图的呈现方式与页面布局不变。

### 工作流定义维护者（写或改仓库里的定义文件）

从仓库里的定义文件进入。变化：可以写扇出与汇合，可以把"等人回评论"写成通用等待节点，多角色审议用普通 Agent 节点拼出来。不变：定义文件位置、版本校验规则（先读版本号再写）、既有定义的行为。

### Impact On Existing Behavior

- 既有工作流定义与在途运行逐字不变：新增字段可选，定义格式版本号不变，未声明汇合的节点激活次数不变。
- 每个 agent 的 `deliberate` 调用档位保留，校验、审核、决策等角色的调用方式不变。
- 生命周期闭集按决策四收到七键：配置或 PRD 头部再写已移除的键会在加载期明确报错；工作流里规划角色的节点仍可执行，其 Agent 改由节点参数或 runner 默认解析。
- 已下线的两个命令与"多 Agent 辩论"能力对所有仓库生效；引用该能力的自定义定义会在校验时报错而不是静默通过。
- 讨论标签按决策三处理；若选择保留，它仍会被同步和校验，但不再触发任何调度。

---

## 4. Requirement Shape

- Actor: 主 Agent（外部 Agent）、kc 使用者 / 运维、管理面板用户、工作流定义维护者。
- Trigger: 需要多角色独立审议或需要"等人回评论后继续"的流程时，由定义维护者写或改一份工作流定义并启动运行；以及升级到本 PRD 落地后的版本时，命令面与配置面发生下线。
- Expected behavior: 引擎允许扇出与显式汇合；审议流程由通用节点拼出；等待评论成为通用能力；写死轨道与两个入口下线并报明确错误；交付主链行为不变。
- Scope boundary: 不做在途运行迁移到新定义版本、不做通用 DAG 调度器或多进程分片推进同一运行、不做主 Agent 侧提示词模板、不迁移历史讨论产物、不改交付主链阶段；单进程内的声明式并行按决策五处理。

---

# Part B · 执行器层 (Build Layer)

> 以下供实现者（人或 Agent）使用。人只在 Part A 风险地图点名处下钻审查；其余默认交执行器 + 自动门禁。

## 5. Repository Context And Architecture Fit

- Existing path: 工作流定义校验（`src/backend/core/use_cases/workflow_definitions.py`）、执行循环（`src/backend/core/use_cases/workflow_execution.py`）、能力目录与适配器（`src/backend/engines/agent_runner/workflow_capabilities.py`、`workflow_capability_executors.py`）、定义读写（`src/backend/infrastructure/config/workflow_definitions.py`）、命令面（`src/backend/api/cli_typer_workflow.py`、`src/backend/api/cli_parsed_commands/workflow.py`）。
- Reuse candidates: 生命周期闭集模型（`src/backend/core/shared/models/lifecycle_agent.py`）、标签定义（`src/backend/core/shared/models/agent_labels.py`）、节点与运行模型（`src/backend/core/shared/models/workflow.py`）、能力适配器分发（`workflow_capability_executors.py` 里按 capability id 分派）、工作流规划器（`src/backend/engines/agent_runner/workflow_planner.py`，继续复用规划器，只删入口）。
- Architecture pattern to preserve: 四层依赖方向 `api -> core -> engines -> infrastructure`；能力目录是校验与运行调度的唯一能力来源；定义校验与执行共用同一份能力映射。
- Frontend impact: `frontend-public`（Next.js，随 `kc console` 分发）。受影响的是生命周期设置页（`components/agent-runner/lifecycle-settings-page.tsx`、`lifecycle-agent-matrix.tsx`、`lifecycle-matrix-row.tsx`）、能力目录（`components/agent-runner/workflow-capability-catalog.tsx`）、两个只读页面（`app/(app)/app/nodes/page.tsx`、`app/(app)/app/repositories/lifecycle/page.tsx`）以及类型与客户端（`lib/api/types.ts`、`lib/api/lifecycleSettings.ts`）。改动性质是数据驱动的行减少，无布局与交互变化。
- Existing PRD relationship: `tasks/pending/` 现有三份（实时状态同步、评测套件注册统一、评测套件说明）均与本 PRD 无关；`tasks/archive/` 中 `P1-FEAT-20261126-214529-configurable-durable-workflows.md`、`P1-FEAT-20261209-101200-standalone-workflows-and-command-nodes.md`、`P1-REFACTOR-20261210-005000-node-based-ci-repair-and-sunset-review-daemon.md` 是本 PRD 依赖的已交付前置；`20260524-005848-prd-deliberation-live-agent-output.md`、`P1-FEAT-20260622-193742-deliberate-issue-async-discussion.md`、`P1-BUG-20260622-162748-deliberation-agent-failure-resilience.md` 提供历史背景，其行为随本 PRD 下线。
- Redundancy risks: 不要为审议再造第二套引擎（角色节点就是普通 Agent 节点）；不要把扇出扩成新的调度器；不要为已下线能力保留兼容适配器。

---

## 6. Recommendation

### Recommended Approach

- Approach: 扩现有校验与执行循环（执行器已按匹配边生成后继列表，扇出只差校验规则），新增一个通用等待评论能力，用通用节点组合重写内置讨论模板，然后删除写死轨道与两个入口。
- Why this is the best fit: 扇出在执行器侧已经是列表语义，改动集中在一条校验规则加一个可选节点字段；审议角色本来就是 Agent 节点能表达的东西；等待能力泛化后，讨论标记专用能力自然失去存在理由。
- Rejected redundancy: 不引入通用 DAG 调度器或多进程分片；不保留"多 Agent 辩论"作为兼容能力；不为下线命令保留过渡适配层。

### Proposed Solution Summary (实现机制)

核心机制是**把流程形状交还给定义，把执行语义收敛到引擎**。

- 定义侧：节点模型新增一个可选字段，表达"等全部入边完成后只激活一次"；校验放开"同一结果只能有一个去向"，改为允许多个目标，并校验汇合声明与入边数量的关系。系统只消费显式声明，不推断：不写这个字段就是今天的行为。
- 执行侧：结果入队已经遍历所有匹配边生成后继；汇合节点在入边未全部完成时保持等待而不生成新激活，全部完成后激活一次，输入从全部上游完成记录解析。执行循环仍然一次推进一个节点，不引入并发。
- 能力侧：能力目录新增通用"等待 Issue 评论"能力，移除"多 Agent 辩论"与讨论标记等待；人工响应入口按决策二扩展。
- 流程侧：内置讨论模板改为"角色节点扇出 → 汇合综合节点 → 等待评论节点 → 写回节点"的组合，角色提示词与 Agent 写在节点参数里。
- 下线侧：删除两个命令入口、daemon 讨论调度、生命周期"辩论"阶段键、交互式决策配置段与辩论配置段；保留每个 agent 的 `deliberate` 调用档位。
- 刻意避免的复杂度：不新增存储表、不新增调度器、不改运行状态机的既有状态集合、不为已下线能力留兼容层。

### Alternatives Considered (Only When Useful)

- Alternative: 保留写死辩论引擎，只删 `kc ask` 与 `kc deliberate` 两个入口。
- Why not chosen: 双轨和 64 文件的维护面都还在，节点能力仍然是空壳，"改流程要改代码"这个根因没解决。

- Alternative: 用串行多角色节点先落地审议，并行留到以后。
- Why not chosen: 串行会让后一个角色看到前一个角色的输出，审议的"独立视角"价值消失；而且扇出只差一条校验规则，代价远小于它带来的语义损失。

- Alternative: 把多角色审议做成一个独立的审议服务或新引擎。
- Why not chosen: 角色节点已经能表达，通用能力加扇出/汇合就够，再造引擎是重复抽象。

---

## 7. Implementation Guide

This section is a living implementation guide based on current repository analysis. If implementation discovers additional affected files, hidden dependencies, edge cases, or a better path, update this PRD before proceeding.

### 7.1 Core Logic

定义的校验与执行共用同一份能力映射：定义校验拒绝未知能力、重复节点 ID、悬空连接、不可解析输入和无界循环；执行器在启动时把定义连同版本与摘要冻结进运行记录，之后全程读冻结定义。

扇出与汇合的改动落在两处：

1. 校验：现在按 `(source, on_result)` 唯一性拒绝多去向；改为允许多个目标，并新增"声明等全部上游的节点必须有多于一条入边"的校验。既有两条规则保持不变——循环节点必须声明激活上限、整图必须有入口节点。
2. 执行：结果处理已经遍历所有匹配边生成后继列表；汇合节点需要在入边未全部完成时不生成新激活，全部完成后生成一次激活，输入从全部上游的完成记录解析。未声明并行的分支仍由执行循环一次认领一个待执行节点；声明并行的分支按决策五在同一进程内并发推进。

并发执行的三项约束（按决策五实现时必须同时满足）：

1. **运行状态**：当前判定运行状态时只看后继与处于待执行或等待的存量执行，没有把"正在跑的兄弟分支"算进去；并发后必须把在跑的分支计入，否则先完成的分支会把整次运行提前判成成功或失败。
2. **共享工作树**：同一次运行的所有节点都在同一个工作树里，工具节点的工作目录与产物路径、Agent 节点的提交都落在仓库内；并行分支必须互不写同一路径——声明并行的节点要么不写工作树，要么显式声明互不重叠的产物路径，校验要拒绝重叠声明。
3. **并发成本**：并行会同时占用多个 Agent 额度；需要可配置的并发上限，超限时退回串行而不是失败。

等待评论能力：新增一个等待类能力，声明输入（Issue 编号与可选的上游讨论结果）、输出（评论到达、评论内容、仍在等待、失败）与恢复约定（重启后轮询同一个 Issue 与同一条等待位置）。人工响应入口按决策二扩展到该能力。

审议流程节点化：内置讨论模板改为通用节点组合——角色节点用普通 Agent 节点并显式写角色提示词，扇出后汇合到综合节点，再接等待评论节点，最后用既有的内容写入节点写回 Issue。

下线：删除两个命令的注册、参数解析与分发；删除 daemon 与单次运行里的讨论调度；把生命周期闭集从九键收到七键（摘掉"辩论"与"决策"两个键），同步移除只含 `planner` 的 standalone 触发入口分组、PRD 级覆盖对 `planner` 的排除逻辑，以及 `planner` 回落 `interactive_decision.default_agent` 的分支；删除交互式决策配置段与辩论配置段；删除工作流侧的辩论适配器与讨论标记等待能力。

### 7.2 Change Impact Tree

```text
.
├── src/backend/core/shared/models/
│   └── workflow.py
│       [修改]
│       【总结】节点模型新增可选汇合字段，定义摘要与冻结快照随之包含它，定义格式版本号不变。
│
│       ├── WorkflowNode 增加可选 join 字段，缺省为空即保持"每条入边各激活一次"
│       └── workflow_definition_digest 自然覆盖新字段，不新增第二份摘要规则
│
│   └── lifecycle_agent.py / agent_labels.py
│       [修改]
│       【总结】生命周期闭集摘掉"辩论"与"决策"两个键并移除 standalone 分组，PRD 覆盖过滤随之简化；讨论标签按决策三处理。
│
│       ├── LIFECYCLE_AGENT_KEYS 收到七键，同步 ENTRY_GROUPS、TRIGGERS、STAGE_LABELS 与 AUTO_DESCRIPTIONS
│       ├── 删除只含 planner 的 standalone 分组（空组会被导入期校验拒绝）
│       └── LIFECYCLE_AGENT_PRD_OVERRIDE_KEYS 去掉对 planner 的排除，简化为全部键
│
├── src/backend/core/use_cases/
│   └── workflow_definitions.py / workflow_execution.py
│       [修改]
│       【总结】校验放开同一结果多去向并校验汇合声明；执行器按汇合语义决定激活次数。
│
│       ├── 校验：允许同一 (source, on_result) 指向多个目标；声明等全部上游的节点必须有多条入边
│       ├── 执行：汇合节点在入边未全部完成前保持等待，全部完成后只激活一次
│       └── 保留"循环节点必须声明激活上限"与"整图必须有入口节点"两条既有规则
│
│   └── agent_runner_deliberation_issues.py / run_agent_deliberation.py
│       [删除]
│       【总结】写死的 Issue 讨论调度与辩论执行用例随轨道下线移除。
│
│   └── interactive_decision.py / workflow_planner.py
│       [修改]
│       【总结】保留工作流规划节点复用的规划器，删除 kc ask 入口路径与讨论动作。
│
│   └── lifecycle_agent_resolution.py
│       [修改]
│       【总结】删除 planner 与 deliberate 的既有配置键回落分支，并同步未知生命周期键的报错文案。
│
│   └── run_agent_daemon.py / run_agent_repositories_once.py / agent_runner_factory.py
│       [修改]
│       【总结】守护进程与单次运行不再调度讨论 Issue，也不再装配辩论执行器。
│
├── src/backend/engines/agent_runner/
│   └── workflow_capabilities.py / workflow_capability_executors.py
│       [修改]
│       【总结】能力目录新增通用等待评论能力，移除多 Agent 辩论与讨论标记等待，并同步适配器分发与注册。
│
│   └── workflow_deliberation.py
│       [删除]
│       【总结】写死辩论引擎的工作流适配器随能力下线移除。
│
│   └── templates/workflows/discussion.json
│       [修改]
│       【总结】内置讨论模板改为通用节点组合：角色节点扇出、汇合综合、等待评论、写回。
│
├── src/backend/api/
│   └── cli_typer_agent.py / cli_parser_session_commands.py / cli_parsed_commands/agent.py / cli_parsed_commands/__init__.py
│       [修改]
│       【总结】移除 kc ask 与 kc deliberate 的命令注册、参数解析与分发。
│
│   └── cli_typer_workflow.py / cli_parsed_commands/workflow.py / routes/agent_runner_workflows.py
│       [修改]
│       【总结】人工响应命令与 HTTP 端点按决策二扩展到新的等待能力。
│
├── src/backend/infrastructure/config/
│   └── agent_runner_settings_models.py / settings.py / agent_runner_repository_settings.py / workflow_definitions.py
│       [修改]
│       【总结】删除交互式决策与辩论配置段，定义读写支持新的节点字段。
│
├── frontend-public/
│   └── components/agent-runner/lifecycle-settings-page.tsx / lifecycle-agent-matrix.tsx / lifecycle-matrix-row.tsx / workflow-capability-catalog.tsx
│       [修改]
│       【总结】生命周期矩阵与能力目录不再渲染已下线的阶段与能力，其余行保持原样。
│
│   └── app/(app)/app/nodes/page.tsx / app/(app)/app/repositories/lifecycle/page.tsx
│       [修改]
│       【总结】两个只读页面跟随能力目录与生命周期视图的数据变化。
│
│   └── lib/api/types.ts / lib/api/lifecycleSettings.ts
│       [修改]
│       【总结】类型与客户端同步移除已下线键，前端不保留第二份键清单。
│
├── tests/
│   └── test_interactive_decision.py / test_workflow_execution.py / test_lifecycle_agent_routing.py / test_agent_runner_cli.py / test_repl_session.py
│       [修改]
│       【总结】删除两个入口的用例，新增扇出、汇合、未知能力报错与交付主链回归用例。
│
│   └── playwright-e2e/tests/workflows/lifecycle-settings.spec.ts
│       [修改]
│       【总结】生命周期设置页端到端断言不再包含"辩论"阶段。
│
└── docs/
    └── docs/guides/agent-runner.md / docs/guides/configuration.md / docs/guides/configurable-workflows.md / docs/guides/lifecycle-agent-matrix.md / docs/guides/model-presets.md / docs/api/references.md / README.md / mkdocs.yml
        [修改]
        【总结】文档与导航同步下线入口、能力与配置段，并写明扇出、汇合与新的等待能力。

    └── src/backend/engines/agent_runner/templates/skills/kedacode-operator/SKILL.md / references/workflow.md / references/triage.md / references/watch.md
        [修改]
        【总结】随包 skill 同步命令表面变化，避免 agent 侧知识漂移。
```

### 7.3 Risk Classification Register

| Change point | Tier | Why | Gate |
|---|---:|---|---|
| 定义校验放开同一结果多去向、新增汇合声明校验 | R2 | 跨定义校验与执行两层，错误会让非法定义通过或让合法定义被拒，影响所有仓库的定义 | `rv-1` 真实命令跑扇出与汇合定义 + 未声明汇合的语义不变断言 |
| 执行器按汇合语义决定激活次数 | R2 | 持久运行状态与激活上限判定，出错会让运行卡住或把成功判成失败 | `rv-1` 运行记录里的激活次数断言 + `rv-5` 既有工作流回归 |
| 并发分支下的运行状态判定 | R2 | 先完成的分支可能把仍在跑的运行提前判成成功或失败 | `rv-1` 声明并行时运行状态不被提前判定 + `rv-5` 回归 |
| 并行分支的共享工作树写冲突 | R2 | 同一工作树内并发写产物或提交会互相覆盖，且难以复现 | `rv-1` 并行分支产物路径不重叠的校验断言 |
| 并发成本与并发上限 | R1 | 无上限或超限处理不当会同时占用多个 Agent 额度 | `rv-1` 并发上限生效与超限退回串行断言 |
| 新增等待评论能力并扩展人工响应契约 | R2 | 对外命令与 HTTP 契约变更，影响命令清单、机器可读输出与面板只读展示 | `rv-2` 真实命令跑节点组合讨论流程 + 响应入口生效断言 |
| 下线两个命令、辩论能力与讨论调度 | R2 | 破坏性命令面与能力面变更，外部 Agent 与历史定义会受影响 | `rv-3` 命令不存在、命令清单不含、未知能力明确报错 |
| 生命周期闭集从九键收到七键并移除 standalone 分组 | R2 | 导入期强校验的闭集，空组会被直接拒绝，漏改分组、触发时机或回落分支会让模块导入即抛错或配置加载失败 | `rv-3` 配置写已移除键明确报错 + `rv-5` 回归与仓库搜索断言 |
| 面板生命周期矩阵与能力目录少渲染若干行 | R1 | 仅数据驱动的行减少，布局与交互不变，可由页面断言直接验证 | `rv-4` 真实面板页面端到端与截图 |
| 文档、随包 skill 与命令清单同步 | R1 | 纯文本与注册面同步，遗漏会让 agent 侧知识漂移 | 仓库搜索断言 + `rv-3` 命令清单断言 |

### 7.4 Executor Drift Guard

The file list above is the expected implementation surface from current repository analysis. During implementation, treat it as a starting point and use these repository searches to catch hidden references or drift before marking the PRD complete.

| Check | Command | Expected Result | If It Fails, Inspect First |
|---|---|---|---|
| 已下线能力无残留注册与执行引用 | `rg -n "runner\.deliberation\|runner\.discussion_wait" src tests docs` | 只剩"已下线"的明确报错文案与文档说明，无能力注册、适配器分发或模板引用 | 能力目录、适配器分发表、内置模板目录 |
| 写死轨道无残留 | `rg -n "deliberation\|interactive_decision" src/backend` | 只剩工作流规划节点复用的规划器、每个 agent 的 deliberate 调用档位与相关文档说明 | 配置模型、守护进程调度、工厂装配、CLI 解析 |
| 两个命令无残留注册 | `rg -n "\"ask\"\|\"deliberate\"" src/backend/api` | 无命令注册、参数解析与分发 | Typer 注册、argparse 子命令、解析命令映射表 |
| 生命周期闭集无残留键 | `rg -n "deliberate\|planner" src/backend/core/shared/models/lifecycle_agent.py src/backend/core/use_cases/lifecycle_agent_resolution.py` | 闭集、分组、触发时机、展示名、自动路由描述与回落分支里都不再有这两个键 | 生命周期模型、解析函数、只读视图、面板类型 |
| 配置面无残留键声明 | `rg -n "^(planner\|deliberate)\s*=" config.toml .kedacode.toml` | 机器级与仓库级配置里都不再声明已移除的生命周期键 | 全局配置、仓库配置、示例注释 |
| 前端不持有第二份键清单 | `rg -n "LIFECYCLE_AGENT_KEYS\|deliberate\|planner" frontend-public` | 前端不再硬编码已下线的阶段键或能力名 | 面板类型定义、生命周期客户端、只读页面 |

风险命令排查：先用 `just test` 定位后端回归；面板相关用 `just e2e`（或复用已启动服务的 `PLAYWRIGHT_SKIP_STACK_BOOT=1 just e2e`）；文档用 `uv run mkdocs build` 查坏链。若实现中发现汇合语义需要改运行存储的表结构，先停下更新本 PRD，不要顺手加迁移。

### 7.5 Flow Or Architecture Diagram

```mermaid
flowchart TD
    subgraph NOW["现状：双轨 + 空壳节点"]
        DAEMON["daemon 讨论调度"] --> ENGINE["写死辩论引擎"]
        CLI["kc deliberate / kc ask"] --> ENGINE
        NODE["runner.deliberation 节点"] --> ENGINE
        CFG["辩论配置段：角色 / 轮次 / 综合者"] --> ENGINE
    end

    subgraph TARGET["目标：通用节点组合"]
        DEF["工作流定义"] --> ROLES["角色节点（普通 Agent 节点）"]
        ROLES --> JOIN["汇合综合节点（等全部上游）"]
        JOIN --> WAIT["等待 Issue 评论节点"]
        WAIT --> WRITE["内容写回节点"]
    end

    VALIDATE["定义校验：允许扇出 + 校验汇合声明"] --> DEF
    EXEC["执行循环：默认一次推进一个节点；声明并行的分支在同进程内并发，汇合只激活一次"] --> ROLES
```

#### 7.5.1 ER Diagram（数据模型变化）

不新增实体或表；节点模型新增一个可选字段，定义文件与运行记录里的冻结定义随之包含它，无需数据库结构迁移。

```mermaid
erDiagram
    WORKFLOW_DEFINITION ||--o{ WORKFLOW_NODE : contains
    WORKFLOW_DEFINITION ||--o{ WORKFLOW_EDGE : contains
    WORKFLOW_RUN ||--|| WORKFLOW_DEFINITION : freezes
    WORKFLOW_RUN ||--o{ WORKFLOW_NODE_EXECUTION : activates
    WORKFLOW_NODE_EXECUTION ||--o{ WORKFLOW_NODE_ATTEMPT : records
    WORKFLOW_NODE {
        string id
        string capability
        string kind
        string join "新增可选：等全部入边"
        int max_activations
    }
    WORKFLOW_EDGE {
        string source
        string on_result
        string target
    }
```

### 7.6 Realistic Validation Plan

```yaml
- id: rv-1
  behavior: "一份定义让一个节点的成功结果同时流向三个角色节点，三个角色都连到声明等全部上游的综合节点；运行后三个角色各执行一次，综合节点只执行一次且输入含三者输出；另一份不声明汇合的定义激活次数与改动前一致；声明并行的定义里分支并发推进且运行状态不被提前判定。"
  reviewer: verifier
  real_entry: "uv run kc workflow apply --create --file <扇出汇合定义.json> --repo . --json && uv run kc workflow validate <id> --repo . && uv run kc workflow run <id> --input '{}' --repo . --json && uv run kc workflow run-show <run-id> --repo . --json"
  expected: "run-show 的 executions 里三个角色节点各有一次成功激活，综合节点只有一次激活且 inputs 含三个上游输出，运行状态为 succeeded；未声明汇合的定义里，多入边节点的激活次数与改动前逐字一致；声明并行的定义里出现多个同时在跑的分支，任一分支先完成时运行状态不会被提前判成成功或失败，并发上限超限时退回串行而不是失败。"
  mock_boundary: "定义校验、定义落盘、运行冻结快照、运行存储与执行循环必须真实；角色节点允许在 tests/ 下用受控 Agent 适配器替身，并行断言用可控耗时的替身，不得替换校验、调度或状态机。"
  tier: R2
  test_layer: integration
  required_for_acceptance: true
  critical_value_source: "run-show --json 输出的 executions[].node_id、activation_index 与 inputs，必须取自真实命令输出，不得由测试重建。"
  must_cross: "定义 JSON -> apply 校验与落盘 -> 运行冻结快照 -> 执行循环入队与激活 -> 运行存储 -> 独立进程 run-show 读取"
  forbidden_bypasses: "不得直接调用定义服务或执行服务代替命令行；不得在测试里手工构造执行记录；不得绕过冻结定义直接读磁盘定义。"
  fresh_state_probe: "运行结束后由独立进程执行 run-show 读取持久运行，而不是复用执行进程内的内存对象。"
  final_tree_evidence: "证据记录 run-id 与定义 revision；校验或执行循环的最后一次改动后必须重跑。"
  negative_control: "not needed — 实现前同一份扇出定义会被校验以同一结果多去向拒绝，同一断言必然为红。"

- id: rv-2
  behavior: "用通用节点拼出的讨论流程真实跑通：角色节点扇出、汇合综合、等待 Issue 评论到达后继续，并把问题清单写回 Issue；人工响应入口对该等待节点生效。"
  reviewer: verifier
  real_entry: "uv run kc workflow apply --create --file <节点组合讨论定义.json> --repo . --json && uv run kc workflow run <id> --input '{\"issue_number\": <N>}' --repo . --json，随后在等待节点上执行 uv run kc workflow respond <run-id> --decision approved --repo . --json"
  expected: "运行先停在等待评论节点且状态为 waiting；唤醒后同一次运行继续，综合结果写入 Issue 评论，运行最终状态与节点执行记录一致。"
  mock_boundary: "定义校验、运行存储、执行循环、等待与写回必须真实；仅允许在 GitHub 端口边界使用 tests/ 下的受控替身，真实 Agent 加真实 GitHub 的整轮运行作为 opt-in。"
  tier: R2
  test_layer: integration
  required_for_acceptance: true
  critical_value_source: "run-show --json 的等待节点状态与 Issue 评论正文，必须取自真实命令输出与端口返回，不得由测试重建。"
  must_cross: "定义 JSON -> apply 校验 -> 运行冻结快照 -> 等待节点激活 -> 人工响应入口 -> 同一运行继续 -> 内容写回 -> 独立进程 run-show 读取"
  forbidden_bypasses: "不得跳过等待节点直接推进；不得用旧的讨论标记等待能力冒充新能力；不得在测试里直接写运行存储。"
  fresh_state_probe: "唤醒后由独立进程 run-show 确认同一 run-id 的节点状态与最终运行状态。"
  final_tree_evidence: "证据记录 run-id、定义 revision 与等待节点的恢复位置；等待能力或响应入口改动后必须重跑。"
  negative_control: "not needed — 实现前该定义引用未注册能力，会被校验拒绝，同一断言必然为红。"

- id: rv-3
  behavior: "kc ask 与 kc deliberate 不再是命令且不写任何产物；命令清单不再列出它们；引用已下线能力的定义在校验时明确报未知能力；配置里写已移除的生命周期键在加载期明确报错。"
  reviewer: verifier
  real_entry: "uv run kc ask \"探测\" ; uv run kc deliberate ; uv run kc schema --json ; uv run kc workflow validate <引用已下线能力的定义> --repo . ; uv run kc workflow list --repo . --config <写有已移除生命周期键的配置>"
  expected: "前两条返回未知命令的非零退出码且不产生审计或讨论产物；命令清单输出不含这两个命令；校验报未知能力并点名该能力；最后一条在配置加载期报错并点名已移除的键。"
  mock_boundary: "命令注册、参数解析、命令清单与定义校验必须真实；不得用打桩掉命令注册来伪造结果。"
  tier: R2
  test_layer: integration
  required_for_acceptance: true
  critical_value_source: "命令清单输出与校验错误文案，必须取自真实命令输出。"
  must_cross: "命令行入口 -> 命令注册与解析 -> 定义校验 -> 错误输出"
  forbidden_bypasses: "不得只删文档而保留注册；不得让校验对未知能力静默通过；不得用兼容层把已下线能力映射到别的能力。"
  fresh_state_probe: "在独立进程里分别执行这些命令确认结果，而不是复用同一进程状态。"
  final_tree_evidence: "证据记录命令清单输出片段与校验错误文案；命令面最后一次改动后必须重跑。"
  negative_control: "not needed — 实现前这两个命令存在、该能力已注册，同一断言必然为红。"

- id: rv-4
  behavior: "管理面板的生命周期设置页与能力目录页不再出现辩论与决策阶段、多 Agent 辩论能力，其余阶段与能力原样保留。"
  reviewer: human
  real_entry: "just e2e（或手动执行 kc console 后打开生命周期设置页与能力目录页）"
  expected: "两个页面都没有辩论与决策阶段行、没有多 Agent 辩论能力；实现、修复、收尾、校验、审核、监督、内容生成七个阶段与其余能力仍在，页面布局不变。"
  mock_boundary: "页面、后端只读视图与数据必须真实；不得用组件预览或手工注入状态代替生产页面。"
  tier: R1
  test_layer: e2e
  required_for_acceptance: true
  presentation: "真实面板页面截图 tasks/evidence/<prd-stem>/rv-4-lifecycle-and-nodes.png（标注验证层级）；自检：打开两个页面确认没有辩论行、决策行与该能力。"
  negative_control: "not needed — 实现前页面仍显示该行与该能力，同一断言必然为红。"

- id: rv-5
  behavior: "交付主链与既有工作流行为不变；闭集收窄后规划角色的工作流节点仍能执行。"
  reviewer: verifier
  real_entry: "just test 与 tests/playwright-e2e 既有工作流用例"
  expected: "全部通过；默认流程的阶段行为与内置交付模板的节点执行记录与改动前一致；规划角色的节点仍能执行，其 Agent 来自节点参数或 runner 默认。"
  mock_boundary: "被测代码与既有夹具必须真实；不得为了通过而放宽既有断言。"
  tier: R1
  test_layer: integration
  required_for_acceptance: true
```

Failure triage:

- `rv-1` / `rv-2` 跑挂，先查定义文件里的节点 ID、结果名与汇合声明是否与能力目录声明的输出一致，再查运行存储里的执行记录；不要先改引擎策略。
- `rv-2` 的真实 Agent 加真实 GitHub 整轮运行是 opt-in；无凭据时用端口边界的受控替身完成必需路径，并在证据里标明哪一层是替身。
- `rv-3` 跑挂，先查命令注册表与解析命令映射，再查能力目录是否还留着已下线能力。
- `rv-4` 跑挂，先查后端只读视图下发的数据，再查前端是否还硬编码阶段键。
- 禁止为了让任何一条 oracle 能变红去改生产代码（故障注入开关、失败模式、test-only 配置项、计数器、观测钩子）。

### 7.7 Low-Fidelity Prototype

- 无需原型图：本次面板改动是数据驱动的行减少，不改变布局、交互或视觉层级；验收以真实页面截图为准（见 `rv-4`）。

### 7.8 Interactive Prototype Change Log

- No interactive prototype file changes in this PRD.

### 7.9 External Validation

- No external validation required; repository evidence was sufficient.

---

## 8. Delivery Dependencies

- Depends on tasks/issues:
  - none
- Gate type: none
- Sequence: via-main
- Notes: 无外部依赖。PRD 内部有实现顺序：先做引擎的扇出与汇合和新等待能力，再把内置讨论模板改成节点组合，最后下线两个命令与写死轨道。顺序颠倒会出现"能力已删但节点还表达不了"的空窗，因此三段必须在同一次交付里按此顺序完成。

---

## 9. Acceptance Checklist

本节分两层读者：**9.1 是给人看的**——验收时只看这一层，目标是几分钟内看完；**9.2 起是给 verifier 和未来回溯用的机器证据**，默认不用打开，出问题再下钻。每项必须带证据（命令输出 / 观察 / 工件引用），不是裸勾。

### 9.1 人读呈递区（Human Review Surface）

**主演示脚本**（给人看的那一段录屏，人验收时最先看到）

执行者照这张表单独录一段演示，不拿回归端到端顺带录的视频充数；每步叠加字幕、结果停留 3 秒以上；「需要真实依赖」为是的步骤拿不到凭据时，照录但字幕写「mock，未验证」。

| 步骤 | 画面上应看到什么 | 需要真实依赖？ |
|---|---|---|
| 1 | 打开管理面板的生命周期设置页：阶段列表里没有"辩论"与"决策"，其余七个阶段都在 | 否 |
| 2 | 打开能力目录页：没有"多 Agent 辩论"与讨论标记等待，改为能看到通用等待评论能力 | 否 |
| 3 | 终端执行 `kc ask` 与 `kc deliberate`：两条都报未知命令，不产生任何文件 | 否 |
| 4 | 终端用一份扇出加汇合的定义启动运行，再用运行详情查看：三个角色各一次、综合一次 | 否（角色节点用受控替身） |
| 5 | 终端校验一份引用已下线能力的定义：明确报未知能力并点名该能力 | 否 |

| # | 你要看什么（对应 oracle） | 呈递物（交付时填实际路径） | 想自己复核？ |
|---|---|---|---|
| 1 | 面板两个页面都不再出现辩论与决策阶段、多 Agent 辩论能力，其余保持原样（`rv-4`） | 真实面板页面截图（交付时填路径，落在 `tasks/evidence/<prd-stem>/`） | 打开生命周期设置页与能力目录页，确认没有"辩论"行、"决策"行与该能力 |

**以下项不需要你看**（`reviewer: verifier`，agent 自验 + verifier 复核，挂了会自己红）：扇出与汇合的真实运行、节点组合讨论流程、下线命令面与未知能力报错、交付主链回归。它们的证据在 §9.2。

### 9.2 Acceptance Evidence Package（机器证据 · verifier 入口，人默认跳过）

1. **人审项的 oracle 跑绿证据**：`rv-4` 的真实页面端到端输出与截图（标注验证层级）。
2. **verifier-only 项结果**：`rv-1`、`rv-2`、`rv-3`、`rv-5` 的命令输出与断言结果。
3. **风险地图对账 Predicted → Reconciled**：实现中是否触发了未预测到的高风险面（例如汇合语义需要改运行存储），以及如何处理。
4. **对抗自检**：对"既有定义行为不变""已下线能力必须明确报错""并发不提前判定运行状态、不写重叠产物路径"三条的反方检查结论。
5. **对锁定契约的 diff**：命令清单、HTTP 人工响应端点、能力目录与节点模型相对改动前的差异。
6. **低风险门禁结果（折叠）**：`just test`、`just lint`、面板类型检查与既有端到端用例。

### Human-Confirmed (来自 Part A 风险地图)

> Part A 第 2 节每个"必须人工确认"的决策点，这里都有对应的确认项；oracle 跑绿是机器层前提，**不是**人工勾选对象。
> 本组条目归**人**回答：在你回复之前它们一直保持 `- [ ]`，执行工具不得代勾、也不得改写成 `[~]`。
> 本组**不拦归档**：归档只要求本组之外的条目全部 `[x]`/`[~]`。

- [ ] 决策一（扇出与汇合语义）已按 §2 勾选的结果实现，且实现与勾选一致
- [ ] 决策二（等待评论能力与人工响应契约）已按 §2 勾选的结果实现，且实现与勾选一致
- [ ] 决策三（下线范围与兼容策略）已按 §2 勾选的结果实现，且实现与勾选一致
- [ ] 决策四（生命周期闭集收到七键并移除 standalone 分组）已按 §2 勾选的结果实现，且实现与勾选一致
- [ ] 决策五（扇出分支是否并发执行）已按 §2 勾选的结果实现，且实现与勾选一致
- [ ] §9.1 呈递区各项已亲眼看过（截图 / 自验，二选一或都做）

### Architecture Acceptance

- [ ] 扇出与汇合只改定义校验与执行循环两处，没有引入新的调度器、多进程分片或新的运行状态；并发按决策五限定在同一进程内
- [ ] 节点模型新增字段为可选，定义格式版本号未变，既有定义文件无需迁移即可通过校验
- [ ] 审议角色由普通 Agent 节点表达，没有保留第二套辩论引擎或兼容适配器
- [ ] 四层依赖方向未被破坏（`api -> core -> engines -> infrastructure`）

### Dependency Acceptance

- [ ] 能力目录是校验与运行调度的唯一能力来源；已下线能力不再出现在目录、适配器分发与内置模板中
- [ ] 工作流规划节点继续复用既有规划器，没有因为删除入口而断链；闭集收窄后它走自定义角色路径仍可执行
- [ ] 每个 agent 的 `deliberate` 调用档位保留，校验、审核、决策等角色的调用路径不变

### Behavior Acceptance

- [ ] 声明汇合的定义：多个角色节点各激活一次，汇合节点只激活一次且输入含全部上游输出
- [ ] 未声明汇合的定义：多入边节点的激活次数与改动前逐字一致
- [ ] `kc ask` 与 `kc deliberate` 不再是命令，不产生审计或讨论产物；命令清单不再列出它们
- [ ] 引用已下线能力的定义在校验时报明确的未知能力错误，不静默通过
- [ ] 配置或 PRD 头部写已移除的生命周期键在加载期明确报错并点名该键
- [ ] 守护进程与单次运行不再调度讨论 Issue
- [ ] 默认流程跑就绪 Issue 的实现、修复、收尾、校验、审核、监督行为与改动前一致

### Frontend Acceptance

- [ ] `frontend-public` 的生命周期设置页不再渲染"辩论"与"决策"阶段，其余阶段可编辑能力不变
- [ ] 能力目录页不再渲染已下线能力，并能显示新的等待评论能力
- [ ] 前端类型与客户端不再硬编码已下线的阶段键或能力名
- [ ] 两个只读页面（能力目录、仓库生命周期视图）跟随数据变化正常渲染

### Documentation Acceptance

- [ ] `docs/guides/` 的运行器、配置、可配置工作流、生命周期矩阵、模型预设文档与 `docs/api/references.md`、README、`mkdocs.yml` 同步下线入口、能力与配置段
- [ ] 文档写明扇出与汇合的声明方式、新等待能力的输入输出与恢复约定
- [ ] 随包 `kedacode-operator` skill 的 SKILL 与 references 同步命令表面变化

### Validation Acceptance

- [ ] `just test` 通过
- [ ] `rv-1` 用真实命令跑通扇出与汇合定义，并证明未声明汇合时语义不变
- [ ] `rv-2` 用真实命令跑通节点组合讨论流程的等待与唤醒；真实 Agent 加真实 GitHub 的整轮运行若未执行，证据里标明替身边界
- [ ] `rv-3` 证明两个命令不存在、命令清单不含、未知能力明确报错
- [ ] `rv-4` 通过仓库端到端命令或手动启动面板确认真实页面行为
- [ ] `rv-5` 证明交付主链与既有工作流行为不变
- [ ] §7.4 的仓库搜索断言全部通过：已下线能力、写死轨道、命令注册、生命周期键、前端硬编码均无残留
- [ ] 证据记录 run-id、定义 revision 与命令输出片段，并在最后一次相关改动后重新采集

### Delivery Readiness

- [ ] 推荐方案已完整实现，没有引入未批准的并行抽象
- [ ] 没有遗留的回归或上线阻塞
- [ ] §9.1 呈递区的呈递物路径已全部回填，且完成回复已原样带上呈递表内容
- [ ] 每个呈递物都带可直接执行的打开方式与逐项期望值
- [ ] 证据报告首节是同一份人审导航，含就地嵌图、打开命令、逐项期望值与"已替你核对过什么"

---

## 10. Functional Requirements

- FR-1: 定义校验允许同一个节点的同一个结果连接多个目标节点，执行器按定义激活全部后继。
- FR-2: 节点可以显式声明"等全部入边完成后只激活一次"；未声明时保持每条入边各激活一次的既有语义。
- FR-3: 能力目录提供通用的"等待 Issue 评论"等待能力，声明其输入、输出与恢复约定；人工响应入口按决策二支持它。
- FR-4: 多角色审议由普通 Agent 节点表达，角色提示词、Agent 与模型预设在节点参数里声明。
- FR-5: 内置讨论模板改为通用节点组合（角色扇出、汇合综合、等待评论、写回），不再引用写死的辩论能力；该能力从目录与执行分发中移除。
- FR-6: `kc ask` 命令下线：命令注册、参数解析、分发、配置段、文档与随包 skill 同步移除。
- FR-7: `kc deliberate` 命令与守护进程的讨论调度下线；讨论标签按决策三处理，不再触发调度。
- FR-8: 生命周期闭集移除"辩论"与"决策"两个阶段键（九键收七键），同步移除 standalone 触发入口分组、PRD 级覆盖对决策键的排除与它的回落分支；辩论配置段移除；每个 agent 的 `deliberate` 调用档位保留。
- FR-9: 管理面板的生命周期设置页、能力目录页与两个只读页面不再呈现已下线的阶段与能力，前端不保留第二份键清单。
- FR-10: 交付主链的阶段行为、既有工作流定义与在途运行的语义保持不变。
- FR-11: 扇出分支可以在定义里声明并行，默认保持串行；并行限定在同一进程内，并同时满足运行状态判定计入在跑分支、并行分支产物路径互不重叠、并发上限可配置且超限退回串行三项约束。

---

## 11. Non-Goals

- 不做在途运行迁移到新的定义版本（运行仍然冻结定义）。
- 不做通用 DAG 调度器，也不做多进程分片推进同一运行；单进程内的声明式并行按决策五处理。
- 不做主 Agent 侧的决策提示词模板或复用判据。
- 不迁移、不清理历史讨论产物与历史 Issue 评论。
- 不改交付主链的阶段划分与默认流程行为。
- 不为已下线能力保留兼容适配器或静默回退路径。

---

## 12. Risks And Follow-Ups

- 汇合语义改变运行状态机的激活判定：写错会让运行长时间停在等待或把成功判成失败；缓解是显式声明加"未声明即旧语义"的回归断言。
- 下线是破坏性变更：依赖命令清单里 `ask` 的外部 Agent 升级后会失败；缓解是文档与随包 skill 同步，以及在决策三里明确是否留提示期。
- 等待评论依赖外部评论时序：可能出现"评论已到但运行尚未恢复"的窗口；缓解是沿用"重启后轮询同一个 Issue 与同一条等待位置"的恢复约定。
- 节点组合的审议在真实 Agent 下的输出质量不在本 PRD 的验证范围内：本 PRD 只验证编排、等待、写回与下线面，质量由后续真实使用评估。
- 并发会把可预期的串行失败变成难以复现的并发失败：缓解是默认串行、显式声明才并行，并要求并行分支产物路径互不重叠、并发有上限。

---

## 13. Decision Log

每条记录对应本 PRD 中做出的一个关键决策，归档后作为永久参考。

| # | 决策问题 | 选择 | 放弃的方案 | 理由 |
|---|---|---|---|---|
| D-01 | 多角色审议如何表达 | 用普通 Agent 节点扇出加显式汇合节点拼出来 | 保留或重写一套辩论引擎 | 角色节点已能表达，通用能力加扇出与汇合即可，再造引擎是重复抽象 |
| D-02 | 扇出与汇合的引擎语义 | 允许同一结果多目标，节点可选声明等全部上游（§2 决策一待确认） | 只做扇出；或这一轮不改引擎接受串行形态 | 执行器已按匹配边生成后继列表，校验是唯一阻塞点；显式声明可保证既有定义零行为漂移 |
| D-03 | 等待 Issue 评论的能力形态 | 新增通用等待能力并扩展人工响应入口（§2 决策二待确认） | 沿用讨论标记专用能力；或只用现有人工确认能力 | 专用能力把讨论流程写死进契约，别的流程用不了 |
| D-04 | 下线策略 | 直接下线两个命令与辩论能力，校验明确报错（§2 决策三待确认） | 保留一个版本的提示期 | 仓库内无使用痕迹，提示期只会把双轨状态延长一倍 |
| D-05 | 讨论标签 | 保留在标签集合但不再调度（§2 决策三待确认） | 从同步集合移除 | 历史 Issue 仍带该标签，移除会变成无法识别的标签 |
| D-06 | 每个 agent 的 `deliberate` 调用档位 | 保留 | 随辩论阶段一并删除 | 校验、审核、决策等角色共用该档位，删除会打断交付主链 |
| D-07 | 扇出分支是否并发执行 | 声明式并行、默认串行，并限定在同一进程内（§2 决策五待确认） | 扇出分支一律并行；或本轮不做并发 | 运行存储已支持多后继与原子认领，门槛低于原先假设；默认串行加显式声明可同时保住既有定义行为与可复现性 |
| D-08 | "决策"生命周期键是否保留 | 与"辩论"一起删，闭集收七键并移除 standalone 分组（§2 决策四待确认） | 保留"决策"键只删"辩论"（闭集收八键） | 工作流规划节点不依赖该键，删后走自定义角色路径；保留它等于为一个已下线的入口留配置面 |

### Final Reconciliation (Archive Only)

- Interpretation: [confirmed / corrected — summary]
- Public behavior and contracts: [confirmed / corrected — summary]
- Related PRD status: [confirmed / corrected — summary]
- Requirements and risks: [confirmed / corrected — summary]
- Reconciled differences:
  - [none，或列出已经反向修正到正文的差异]
