# PRD: 用 kc 一条命令插入工作流节点并保留原有数据来源

- GitHub Issue: https://github.com/ZataZhang/keda/issues/744

> ✅ **交付前置**　无上游依赖。§8 Delivery Dependencies 是唯一事实源。
>
> ⏸️ **验收状态**：验证阻塞。executor-owned 清单项仍缺少完整且可复核的证据；以 §9 Acceptance Checklist 为准。

> Part A 供仓库维护者确认插入位置、数据来源和冲突处理。Part B 供实现者与验证者执行。

## Feature Overview (功能一览)

具体要求见 §10，验收行为见 §1。

**现在**　维护者想在实现与检查之间加一次安全评审，照指南修改连线后，工作流却找不到原实现者。分开保存节点和连线还可能让新节点提前启动。

**改动**　选择一条已有连线，给出脚本、评审指令或人工审批要求，一次保存完整改动。下一次运行按新顺序执行。

**范围**　适用于仓库可编辑的工作流。系统内部交付步骤和已经启动的运行保持原样。

- **一步插入**（FR-1、FR-2）常见节点免写整张图，复杂节点可复用已有规格。
- **保留数据来源**（FR-3、FR-4）检查仍能识别真正的实现者，评审或命令不通过就不继续。
- **防止误改**（FR-5、FR-6）分支不唯一时要求指明，发现他人已修改时保留对方版本，旧运行继续原路线。

# Part A · 人审层 (Review Layer)

## 1. Introduction & Goals

### Problem Statement

安装后的用户可以添加节点，但必须自己判断哪条线需要拆开、哪些结果代表通过、下游数据由谁提供。现有安全评审示例改完就被拒绝。即使评审和实现都能输出执行者身份，拿评审者替代实现者也会让独立验证排除错人。

### Interpretation (解读回显)

**行为样例**

| 验证方式 | 输入 / 操作 | 期望观察到的结果 |
|---|---|---|
| 👀 人审 + 自动验证 | 在实现与检查之间插入安全评审，分别让评审通过和拒绝 | 通过时依次执行实现、评审和检查，检查收到原实现者身份。拒绝时不启动检查。 |
| 👀 人审 + 自动验证 | 两人基于同一版本在同一条线上加节点，再尝试在多条分支间省略选择 | 只有一次写入成功，另一人看到版本冲突。分支不明确时列出候选，文件保持原样。 |
| 🤖 自动验证 | 插入一条带空格参数的本地命令，再让该命令退出失败 | 保存时没有执行命令。运行时参数原样传递一次，命令成功才继续，失败不触发后续步骤。 |
| 🤖 自动验证 | 在交付前加入人工确认，分别批准和要求返工，同时接续编辑前已创建的运行 | 新运行在确认处等待，批准后才交付，要求返工不交付。旧运行继续原路线。 |
| 🤖 自动验证 | 尝试替换依赖直接上一步的连线，或让某条路径绕过必需的数据来源 | 拒绝不安全的插入或整图更新，指出受影响的输入和来源。原版本仍可使用。 |

以上样例逐行作为验收依据。修改操作或结果时同步修正对应的验证标准。

**我默默定了这些**

- 一次只改一条已有连线。多条候选列出来源、结果和去向，用户选定后再保存。
- 提示词快捷方式默认用于评审，只有明确通过才继续。命令沿用本地命令节点的工作目录和权限。
- 省略版本号时使用本次读取的版本。脚本也能显式指定期望版本，冲突时由调用者重读。
- 允许同一份节点规格在不同工作流重复使用，复制后各自维护。
- 对处在返修回路上的新节点，要求作者明确指定最多执行次数。

**我理解为不做**

- 不开放系统提交、发布子流程，也不增加原生插件加载、模板市场或在线编辑器。
- 不自动启动任务、批准请求、安排返工或改写历史记录。

我理解的交付目标是让安装用户能直接在一条明确的分支上加步骤，保留原有检查、执行者身份和失败处理。若插入会改变数据来源或覆盖另一人的编辑，整次操作停止并说明如何处理。

- [ ] 我确认这段解读与行为样例准确表达了我的需求。

### What The User Gets

用户能看清改了哪条线、什么结果会继续、失败时如何修正。高级用户仍能整图编辑，其他人拿到仓库中的定义即可按相同规则使用。

### Measurable Objectives

三类常用节点各用一次编辑命令完成插入。成功时新增一个节点，原连线变两条，入口数量不变。失败时不写入候选图。评审前后的原实现者一致，两次竞争保存至多成功一次。

## 2. Human Review Map (介入与风险地图)

### 评审通过后，检查应该认谁为实现者？

推荐保留明确指定的原始来源。所有到达检查的路线都必须先经过该来源，且本次运行确有对应输出。若下游要求直接上一步的数据，插入会改变其含义，应停止并请作者显式调整。不能拿评审者身份代替实现者，也不能拿历史运行补缺。

**请确认：** 是否只允许来源可证明的插入，遇到可能换人的连接直接拒绝？

- [ ] 同意保留原始来源，无法保证时拒绝插入（推荐）。

**验收：** 对比两名不同执行者的记录，评审通过后检查仍指向实现者。不能安全接线时原流程保持可用。

### 能否由命令自动选线和读取版本？

推荐只在候选唯一时自动选线，并以读取时的版本保护本次保存。另一人抢先保存时，即使新图上仍能找到同名节点，也要提示冲突。否则命令可能把检查加到另一条分支上。

**请确认：** 是否接受唯一连线自动选择、并发冲突后重读再试的默认行为？

- [ ] 同意自动选唯一连线，遇到分支歧义或过期版本就停止（推荐）。

**验收：** 两个终端只能有一个先保存成功。冲突方能看到重读提示，未指定的分支保持原样。

### 自动门禁，不需要逐项人工审阅

自动核对参数传递、结果分流、等待与恢复、冻结版本、文件完整性和安装包帮助。

### 本次明确不涉及

不改变数据库结构、执行器权限、仓库默认选择和发布策略。

## 3. Usage And Impact After Implementation

### 仓库维护者

先复制公开交付模板，再在“实现成功”这条线上插入评审。终端会展示原路线和新路线。查看定义时能看到新节点，后续再按平常方式选择该工作流。修改工作流本身不会运行脚本或调用模型。

### 审核者和任务发起人

审核者仍从已有人工响应入口批准或要求返工。发起人查看运行记录时能区分本次走的是新图还是旧图，评审未通过时原后续步骤不会启动。

### 自动化脚本和集成维护者

脚本可传入版本和复用的节点规格，读取机器输出决定是否重读、补充条件或报告失败。原来的新增节点、更新、连接和整图应用入口继续可用。

### Impact On Existing Behavior

存量合法定义无需迁移。旧运行继续使用启动时冻结的版本。使用新跨步引用的仓库需要先升级负责校验和运行的客户端，旧客户端可能拒绝新定义。没有新增全局配置。

## 4. Requirement Shape

- **Actor**　仓库维护者、任务发起人、审核者和自动化脚本作者。
- **Trigger**　希望在已存在的一条路径上增加一个检查或等待步骤。
- **Expected behavior**　一次保存正确连线和完整输入关系，后续运行按结果推进。
- **Scope boundary**　只编辑选定仓库的可写定义。无法证明安全时不给出猜测结果。

# Part B · 执行器层 (Build Layer)

## 5. Repository Context And Architecture Fit

[PR #743](https://github.com/ZataZhang/keda/pull/743) 已合入主线（`e4a27761`），其节点类拆分服务于系统交付。可编辑定义走另一条调用链。用该 PR 的 wheel 在 macOS ARM、Python 3.11 的临时仓库复测，`kc workflow capabilities` 返回 19 种公开能力，`node` 只有 `add/update`。仓库指南的整图插入示例返回 2，指出 `check.builder` 与 `implement` 之间没有连接。重读 revision 未变。这个现象在拆分前也存在。

| 位置 | 已有职责与本次约束 |
|---|---|
| `api/cli_typer_workflow.py`、`api/cli_parser_ops_commands.py`、`api/cli_parsed_commands/workflow.py` | 注册命令、解析仓库和节点规格，输出统一错误及机器结果。新增入口沿用两套解析和同一分派。 |
| `core/use_cases/workflow_definitions.py` | `add_node` 和 `connect` 各自保存一次。`_validate_input_references` 只接受直接相连的节点，连接还要求来源与结果组合唯一。 |
| `core/use_cases/workflow_execution.py` | `start_run` 激活全部无入边节点。`_record_outcome` 按结果建后继。`_resolve_bindings` 可读本次运行输出，执行前还会解析输入，须防止重启或再次激活时换值。 |
| `engines/agent_runner/workflow_capability_executors.py` | 检查传递 builder，独立验证据此排除实际实现者。评审本身也产出 effective_agent，不能混用。 |
| `infrastructure/config/workflow_definitions.py` | `JsonWorkflowDefinitionRepository.save_definition` 已有文件锁、版本比较、摘要与原子替换。保持唯一写入路径。 |

以上路径均相对 `src/backend/`。API 只解析输入，core 负责选边和校验，继续通过已有接口保存。No frontend impact。前台 Next.js Console 已从定义和运行记录展示节点，后台 Vite 管理端无编辑入口。本次不改 HTTP、页面或桌面外壳。

已查 `tasks/pending/` 的 `standalone-workflow-memory-and-eval` 和 `node-composed-deliberation-and-sunset-planning-entries`，分别涉及记忆和讨论编排，没有提供通用插入命令。归档的 `configurable-durable-workflows`、`standalone-workflows-and-command-nodes`、`workflow-completion-check` 已提供版本、命令及证据基线。沿用其契约，无待交付依赖或反向阻塞。

## 6. Recommendation

### Recommended Approach

将最常遇到的“新增节点并改一条线”收为一次定义变更，复用现有持久化和能力目录。优先解决当前指南失效和额外入口风险，用户可以沿用仓库中的脚本与节点 JSON。收益用编辑次数、引用保真和冲突后是否丢失编辑衡量。

### Proposed Solution Summary (实现机制)

调用者提供工作流、锚点与新节点。服务从已读取的定义挑出唯一匹配边，生成新图，按同一规则校验 `insert` 与 `apply`，一次调用 `apply` 保存。仅对具名输出扩展可证明的间接引用。执行沿用当前运行的激活与输入快照。系统私有能力继续由所属 Runner 绑定。

### Alternatives Considered

- 只修指南或包装连续的 `node add` 和 `connect` 仍会产生额外入口，也无法替换已有结果边。
- 把任意可达节点的最后一次输出交给下游，可能从另一分支取值。自动把 builder 改指评审者还会破坏独立验证。
- 独立的模板注册中心和 Python 插件框架会引入分发、信任和兼容成本。单文件 `--spec` 先覆盖跨流程复用，新增原生能力留在现有注册机制内。

## 7. Implementation Guide

This section is a living implementation guide based on current repository analysis. If implementation discovers additional affected files, hidden dependencies, edge cases, or a better path, update this PRD before proceeding.

### 7.1 Core Logic

以下命令和参数是目标契约。示例假设已配置名为 audit 的评审执行器。第一行使用已有命令，后面三行使用拟新增的 `insert`。

```bash
kc workflow create secure --from delivery --repo .
kc workflow node insert secure --after implement --id security-review --agent audit --prompt "检查改动是否引入安全风险" --repo .
kc workflow node insert secure --before publish --id approve --type human-review --repo .
kc workflow node insert secure --after claim --id env-check --command "git --version" --repo .
```

1. **选择定义和连线。** 沿用 `--repo`、`--repo-id`、`--json`。仅接受来源为 repository 的定义。至少给 `--after <source>` 或 `--before <target>` 之一，可同时给出，`--on <result>` 进一步筛选原边。必须恰好一条。无匹配或多匹配返回 2，列出原节点、结果、目标以及补参方式。没有旧连线的首尾扩展仍用现有命令。
2. **提供节点。** 快捷方式要求 `--id`，`--name` 省略时取 ID。下表四种方式互斥。禁止把未知成功结果猜成 success。规格文件给出完整节点，用其自身 ID，不叠加快捷参数。
3. **构造候选图。** 对选中的 `A --r→ B`，换成 `A --r→ N` 与 `N --pass→ B`。原结果名、其他分支、预算、输入、触发器及原入口集合不变。重复 ID、未注册能力和无界环均拒绝。新节点若落入回路必须通过规格显式声明正数 `max_activations`。不复制权限，不继承额外失败边。
4. **校验来源。** 直接具名引用沿用既有规则。对非直接具名引用，来源必须可从入口到达、声明该输出且不同于目标。以候选图中全部零入边节点为起点，证明目标原本可达，移除来源后从这些起点均无法再到达目标。使用有访问集的图遍历处理回路，不能把删除来源后新出现的零入边节点当入口。逐层检查嵌套引用。原图的实现节点符合条件，因为即使检查有多条修复回边，首次进入仍必经实现。保留 `check.inputs.builder = {"node":"implement","output":"effective_agent"}`。不得为个别 ID 开例外。专用完成检查的 baseline_ref 必须保持与原生产者直接相连，跨越该边的插入须拒绝，保留基线身份校验。
5. **区分直接上一步。** `{"source":"previous"}` 依赖触发该次激活的直接前驱。插入会更换此来源时拒绝快捷操作，报告字段和旧前驱，即使新节点恰好输出同名字段。需要主动改变来源时作者可整图编辑，沿用 previous 的直接父节点和顶层字段约束。
6. **保存与执行。** 编辑期间不运行节点。将候选图和读取时的 revision 一并交给既有保存服务。允许 `--expected-revision` 锁定更早的读取，过期返回 5，禁止覆盖或隐式重试。文件或工作流不存在返回 3，非法参数、引用及私有能力返回 2。内置同名定义拒绝写入并提示先复制。成功返回 0，人读输出显示改线前后和新版本，JSON 至少含 `definition`、`source`、`replaced_edge` 和 `inserted_edges`。失败沿用 stderr 标准错误信封，stdout 不混入诊断。
7. **运行隔离。** 具名输入在调度后继时取该运行当前路径上最近已完成的对应来源，绑定到本次激活。消费、重试或跨进程恢复时保持已保存的来源值，不随新输出漂移。来源缺少所需输出时停止，不触发后继副作用，不回扫更老的非空值。其他运行和冻结图保持现状。人工返工只记录决定与反馈，未配置返工路径时不自动指定去向，也不能将该决定解释成批准。

| 输入方式 | 映射与继续条件 |
|---|---|
| `--command "python scripts/check.py"` | `tool.command`，仅 `succeeded` 继续。按 POSIX 引号规则拆成 argv，不插值、不展开通配符、不调用隐式 shell。保留空格参数。复杂引用和 Windows 原生路径可用规格中的精确 argv。工作目录仍取该能力的仓库根及受限 cwd，帮助中明示。 |
| `--prompt "..."`，可配 `--agent <name>` | `agent.lifecycle` 的 `security_review` 角色和 instructions，沿用 deliberate profile 与已配置的执行器选择，只有明确 `approved` 继续。失败、缺标记和需要人工处理不放行。 |
| `--type human-review` | `wait.human_review`，复用 `respond`。只有 `approved` 进入旧目标。 |
| `--spec <node.json> --continue-on <result>` | 复用原 `WorkflowNode` 及其参数、输入和预算。显式指定节点正常继续结果，必须是能力可返回的实际通过结果，不接受数据字段、等待、拒绝或失败作为通过。无法确认语义时提示使用完整 `apply`。 |

### 7.2 Change Impact Tree

```text
.
├── Core
│   ├── src/backend/core/use_cases/workflow_definitions.py [修改]【总结】选边、组装候选图、校验间接引用，复用 apply 的版本保护。
│   └── src/backend/core/use_cases/workflow_execution.py [修改]【总结】锁定间接引用的本次激活输入，保留存量直接绑定和恢复语义。
├── API
│   ├── src/backend/api/cli_typer_workflow.py [修改]【总结】注册 insert 和常用参数，更新帮助。
│   ├── src/backend/api/cli_parser_ops_commands.py [修改]【总结】同步解析器的命令和互斥参数。
│   ├── src/backend/api/cli_parsed_commands/__init__.py [修改]【总结】沿用工作流分派。
│   └── src/backend/api/cli_parsed_commands/workflow.py [修改]【总结】读取规格、调用一次插入、输出差异和标准错误。
├── Tests
│   ├── tests/test_workflow_execution.py [修改]【总结】覆盖必经来源、修复回路、previous、竞争和快照。
│   ├── tests/test_workflow_cli_recovery.py [修改]【总结】通过独立进程执行三类节点及冻结运行恢复。
│   └── tests/test_workflow_node_insert.py [新增]【总结】隔离安装包、整图示例和 Issue 身份链，复用现有 CLI 测试设施。
└── Docs & operator
    ├── docs/guides/configurable-workflows.md [修改]【总结】修复安全评审示例并给出三种快捷方式与冲突恢复。
    ├── mkdocs.yml [修改]【总结】在现有工作流导航标明插入节点。
    ├── src/backend/engines/agent_runner/templates/skills/kedacode-operator/SKILL.md [修改]【总结】指向插入、选择与重读流程。
    └── src/backend/engines/agent_runner/templates/skills/kedacode-operator/references/workflow.md [修改]【总结】同步语法、输出、限制与结果名称。
```

### 7.3 Executor Drift Guard

先执行 `rg -n 'node-add|workflow node add|_validate_input_references|_resolve_bindings|record_execution_inputs|save_definition' src/backend tests`。对照 `kc schema --json` 和能力执行器的实际结果。能力 outputs 混有数据字段，不能仅凭字段存在选继续条件。检查现有 CLI 解析和帮助测试，按真实影响补树。禁止绕过校验、直接写定义文件、修改守卫以消除失败或把私有 delivery 操作注册到公共目录。

### 7.4 Flow Or Architecture Diagram

```mermaid
flowchart LR
  A["CLI 读取仓库定义与版本"] --> B{"唯一连线？"}
  B -->|否| X["说明原因，保留原文件"]
  B -->|是| C["用两条连线替换原线"]
  C --> D{"数据来源与版本有效？"}
  D -->|否| X
  D -->|是| E["锁内比较并原子保存"]
  E --> F["新运行冻结新图"]
  F --> G["实现"] --> H["安全评审"]
  H -->|通过| I["检查"]
  G -.原实现者身份.-> I
  H -->|拒绝| J["停止该路径"]
```

### 7.5 Risk Classification Register

| 变更点 | 层级 | 决定因素 | 介入 | 验证 |
|---|---|---|---|---|
| 原实现者、分支和输入身份 | R3 | 核心编排和独立验证正确性 | §2 第一项 | rv-1、rv-5 |
| 单次写入、选线和并发 | R3 | 丢失编辑或错误放行 | §2 第二项 | rv-2 |
| 本地命令参数和状态 | R2 | 复用原执行权限，无新执行通道 | 执行器与独立验证 | rv-3 |
| 人工等待和冻结图 | R2 | 复用既有批准语义和存量快照 | 执行器与独立验证 | rv-4 |

### 7.6 Realistic Validation Plan

在独立临时 Git 仓库、独立配置和 SQLite 上运行。安装最终树构建的 wheel，移除源码 PYTHONPATH，记录入口路径和版本。先用旧包重放指南及缺失命令，随后用新包跑相同输入。沿用 `tests/test_workflow_cli_recovery.py` 的隔离方式。准备手动图 local，produce 和 deliver 均用真实命令，成功边为 succeeded。produce 生成每次运行唯一值，deliver 消费该值并写专属产物。用 `kc workflow apply --create --file local.json --repo .` 建立基线。独立运行无需公网。Issue 路径只替换外部边界，验证消费的结果标记与真实提示协议一致。所有 ID 取 CLI 响应，每项在干净副本从头开始。

以下为 POSIX shell 示例，使用 jq 读取真实返回值。Windows 用等价进程参数及 JSON 解析，不能更改通过条件。rv-1 准备隔离工单 77 与 audit 执行器，分别返回 approved 和 failed，对照旧指南和修订后的整图命令。rv-2 预先复制 secure，记录两次退出码时关闭 shell 的遇错退出。check 的 passed 边处于返修回路，快捷方式补齐分支后仍须提示缺少激活上限。改用下方有限规格才可保存。rv-3 的 check.py 把参数写到测试目录，反例改为退出 1。rv-4 的等待状态退出 5 仍要读取运行 ID。rv-5 从 rv-1 保存后的 secure 生成 bypass.json，加入一个可独立启动并直达 check 的命令节点。rv-2 和 rv-5 用下列命令生成同一份带激活上限的节点规格。复用时在两个独立图上各插入一次，更改文件后确认已保存图不联动。第二条命令仅用于 rv-2 歧义与上限反例之后的正例。

```bash
printf '%s\n' '{"id":"lint","name":"环境检查","kind":"tool","capability":"tool.command","parameters":{"argv":["git","--version"]},"max_activations":4}' > lint.json
kc workflow node insert secure --after check --on passed --spec lint.json --continue-on succeeded --repo . --json
```

```yaml
- id: rv-1
  behavior: "在实现与检查之间插入安全评审，分别让评审通过和拒绝"
  expected: "通过时依次执行实现、评审和检查，检查收到原实现者身份。拒绝时不启动检查。"
  reviewer: human
  tier: R3
  test_layer: e2e
  required_for_acceptance: true
  real_entry: "kc workflow create secure --from delivery --repo . && kc workflow node insert secure --after implement --id security-review --agent audit --prompt \"检查改动是否引入安全风险\" --repo . --json && kc workflow validate secure --repo . && kc run --issue 77 --workflow secure --repo . --progress"
  mock_boundary: "隔离 Git 远端、真实工作树和 SQLite。只用有状态的 GitHub 边界及不同身份的实现、审核和验证 Agent 可执行文件替身，记录实际收到的指令和返回标记。"
  critical_value_source: "implement 实际输出 effective_agent、评审不同的 agent 和结果、check.inputs.builder、验证器收到的排除身份。"
  must_cross: "安装包 CLI → 定义保存与重载 → Issue 准入 → 实现 → 评审 → 检查 → 独立验证选择"
  forbidden_bypasses: "不手填身份，不跳过认领，不调用内部节点代替 CLI，不用同一个 Agent 冒充两个角色。"
  fresh_state_probe: "从新进程 run-show 读取同次激活、身份和顺序，核对审核失败时无 check 激活，再比较 apply 与 insert 的相关节点和边。"
  negative_control: "先在改动前的 wheel 重放指南。通过用例再用只有失败标记的评审替身重跑。"
  expected_fail: "旧版 apply 报 builder 断链。拒绝用例若进入 check，或通过用例把审核者当实现者，断言失败。"
  presentation: "rv-1.md 展示实际 CLI 连线变更、通过与拒绝时间线和实现者身份对照。"
  final_tree_evidence: "rv-1.md 保存最终 Git 树、wheel 摘要、命令、脱敏原始观察和反例。相关代码或定义变更后重跑。"
- id: rv-2
  behavior: "两人基于同一版本在同一条线上加节点，再尝试在多条分支间省略选择"
  expected: "只有一次写入成功，另一人看到版本冲突。分支不明确时列出候选，文件保持原样。"
  reviewer: human
  tier: R3
  test_layer: e2e
  required_for_acceptance: true
  real_entry: "rev=$(kc workflow show secure --repo . --json | jq -er .definition.revision); for id in first second; do (kc workflow node insert secure --after claim --id \"$id\" --command \"git --version\" --expected-revision \"$rev\" --repo . --json; echo \"$?\" > \"../$id.rc\") & done; wait; kc workflow node insert secure --after check --id lint --command \"git --version\" --repo . --json"
  mock_boundary: "真实文件锁、临时仓库和多进程 CLI，不替换持久层。"
  critical_value_source: "同一次 show --json 的 definition.revision、两进程退出码、目标文件字节和 check 出边集合。"
  must_cross: "show → 两个 insert → 锁内版本比较 → 原子替换 → 新进程 show 和 validate"
  forbidden_bypasses: "禁用串行模拟并发、覆盖冲突、事后修补文件或仅检查成功退出。"
  fresh_state_probe: "核对 0 和 5 各一次，只有胜者节点。歧义返回 2，明确选择只改变 passed 路径。反复读文件只能看到完整旧图或完整新图。 对同一命令补 --on passed 并切换到显式上限的规格再执行，确保只替换该分支。"
  negative_control: "保存成功后再次提交原版本，即使当前连线仍唯一也尝试插入。"
  expected_fail: "旧版本必须冲突。第二个节点出现、读到半张图或误改 failed 分支均判失败。"
  presentation: "rv-2.md 展示两个终端结果、冲突后的重读指引和分支选择前后差异。"
  final_tree_evidence: "rv-2.md 保存最终 Git 树、wheel 摘要、命令、脱敏原始观察和反例。相关代码或定义变更后重跑。"
- id: rv-3
  behavior: "插入一条带空格参数的本地命令，再让该命令退出失败"
  expected: "保存时没有执行命令。运行时参数原样传递一次，命令成功才继续，失败不触发后续步骤。"
  reviewer: verifier
  tier: R2
  test_layer: e2e
  required_for_acceptance: true
  real_entry: "kc workflow node insert local --after produce --id inspect --command 'python check.py \"two words\"' --repo . --json && kc workflow run local --repo . --json"
  mock_boundary: "真实命令进程与文件，脚本记录 argv、调用次数和 cwd，不需要 GitHub。"
  critical_value_source: "原始命令参数、脚本产物、节点 succeeded 或 failed 结果和消费端标记文件。"
  must_cross: "终端 → CLI → JSON → tool.command → 进程 → SQLite → 下游产物"
  forbidden_bypasses: "禁止用 shell=True 拼接、手建消费标记或只验证图。"
  fresh_state_probe: "新进程检查产物、run-show 和副作用次数。补测字面量分号、带空格路径和无效引号。"
  negative_control: "把成功命令换成非零退出。"
  expected_fail: "仍产生消费标记或参数被拆散即失败。"
  final_tree_evidence: "rv-3.md 保存最终 Git 树、wheel 摘要、命令、脱敏原始观察和反例。相关代码或定义变更后重跑。"
- id: rv-4
  behavior: "在交付前加入人工确认，分别批准和要求返工，同时接续编辑前已创建的运行"
  expected: "新运行在确认处等待，批准后才交付，要求返工不交付。旧运行继续原路线。"
  reviewer: verifier
  tier: R2
  test_layer: e2e
  required_for_acceptance: true
  real_entry: "old=$(kc workflow run local --detach --repo . --json | jq -er .run.run_id); kc workflow node insert local --before deliver --id approve --type human-review --repo . --json; fresh=$(kc workflow run local --repo . --json | jq -er .run.run_id); kc workflow respond \"$fresh\" --decision approved --repo . --json; kc workflow resume --run \"$old\" --repo . --json"
  mock_boundary: "真实 CLI、等待、响应、SQLite 与文件交付标记，无外部依赖。"
  critical_value_source: "每次启动返回的 run_id、frozen_definition、等待状态和各运行独立目录中的交付标记。"
  must_cross: "旧图冻结 → 插入保存 → 新图等待 → 独立进程响应或接续 → 产物"
  forbidden_bypasses: "不改库或等待时间，不能把退出码 0 当作交付证据。"
  fresh_state_probe: "各用新进程 run-show 比对新旧 revision、等待次数和 deliver 是否实际触发。"
  negative_control: "只对新运行执行 resume，未提交批准。对另一次同配置运行用 respond --decision rework 并读取反馈。"
  expected_fail: "若自动越过等待或旧运行出现新节点则失败。"
  final_tree_evidence: "rv-4.md 保存最终 Git 树、wheel 摘要、命令、脱敏原始观察和反例。相关代码或定义变更后重跑。"
- id: rv-5
  behavior: "尝试替换依赖直接上一步的连线，或让某条路径绕过必需的数据来源"
  expected: "拒绝不安全的插入或整图更新，指出受影响的输入和来源。原版本仍可使用。"
  reviewer: verifier
  tier: R3
  test_layer: e2e
  required_for_acceptance: true
  real_entry: "rev=$(kc workflow show secure --repo . --json | jq -er .definition.revision); kc workflow node insert secure --after supervisor --on repair_ci --spec lint.json --continue-on succeeded --repo . --json; kc workflow apply --file bypass.json --expected-revision \"$rev\" --repo . --json; kc workflow validate secure --repo . --json"
  mock_boundary: "真实定义校验和 CLI。将已插入评审的图增加可绕过 implement 直达 check 的独立入口，另测无关来源与无界环。"
  critical_value_source: "show 返回的原始 inputs、边及版本，保存前后文件摘要，错误信封和新进程读取的定义。"
  must_cross: "CLI → 选边 → 引用及有界环校验 → 拒绝落盘 → 新进程回读"
  forbidden_bypasses: "禁止改用最近同名输出、去掉必填输入或自行修改已保存文件。"
  fresh_state_probe: "校验原文件摘要不变。正例复测合法修复回路和多次激活，确认使用本次生产者，缺输出不得取前一次值。"
  negative_control: "为通过图增加可独立到达检查的入口，再尝试以 delivery.check 作为节点能力。"
  expected_fail: "任一非法图被接受、覆盖原版本、误连 previous 或使用其他运行的值均判失败。"
  final_tree_evidence: "rv-5.md 保存最终 Git 树、wheel 摘要、命令、脱敏原始观察和反例。相关代码或定义变更后重跑。"
```

失败时先核对 `kc` 路径、仓库选择、revision、冻结图和实际触发的结果名，再核对输入快照、命令参数和独立验证排除项。输出保存在 `tasks/evidence/<本 PRD 文件名去扩展名>/`。缺少真实入口或证据时报告阻塞，不能以单元测试代替。独立复核以最终代码树为准。

## 8. Delivery Dependencies

- Depends on tasks/issues:
  - none
- Gate type: none
- Sequence: via-main
- Notes: 系统节点拆分已随 #743 合入 main。可编辑定义独立工作，无须等待记忆或讨论流程需求。

## 9. Acceptance Checklist

### 9.1 人读呈递区（Human Review Surface）

**主演示脚本**

1. 一次插入安全评审，查看终端给出的改线前后对照。只多一个节点，没有新入口。由人核对。
2. 对照通过和拒绝两次运行。通过时检查仍指向原实现者，拒绝时检查未运行。由人核对。
3. 两个终端同时保存，观察一方成功、一方收到重读提示。再省略分支选择，确认错误列出候选。由人核对。
4. 自动验证命令失败、等待和返工与旧图接续。异常才需要展开机器记录。

| 要看的结果 | 交付时呈递 | 快速复查 |
|---|---|---|
| 评审是否改变实现者，拒绝后有没有继续 | rv-1.md 中的前后连线、两次时间线和身份对照，已记录 | 在隔离仓库查看 `kc workflow show secure --repo .` |
| 冲突方能否知道该怎么做，其他分支是否保持原样 | rv-2.md 中的两个终端结果和文件差异，已记录 | 检查原失败分支仍通往修复 |

命令参数和副作用次数、冻结运行、非法输入及拒绝路径由验证者核对，正常时无需逐项阅读。

### 9.2 Acceptance Evidence Package

先交付两项决策与 R3 反例（rv-1、rv-2、rv-5），再列 R2 命令和恢复证据（rv-3、rv-4）。最后附命令契约差异、安装包来源、测试结果与最终版本核对记录。

### Human-Confirmed

- [ ] 查看 rv-1 的身份对照和拒绝路径，确认新增评审保留了真正的实现者。
- [ ] 查看 rv-2 的候选分支和并发差异，确认自动选线与冲突规则符合预期。
- [ ] 已看完 §9.1 的演示与实际呈递物，确认安装用户能独立完成操作。

### Architecture Acceptance

- [ ] 由调用链差异和 `just lint --reuse` 证明选边、输入校验归 core，写入仍经现有保存接口，无重复文件写入器。

### Dependency Acceptance

- [ ] 对照 §8、依赖文件和变更清单，确认没有新增运行时依赖、迁移、插件加载或私有能力暴露。

### Behavior Acceptance

- [ ] rv-1、rv-5 证明两种编辑方式均可保留原实现者，非法来源、缺失值、无界循环及 previous 换源均未误放行。
- [ ] rv-2 记录候选边、两个进程的退出码和文件摘要，确认冲突与选线歧义均未覆盖原图。
- [ ] rv-3、rv-4 核对命令参数、等待、批准、返工及不同冻结版本，脚本和交付动作次数符合预期。

### Documentation Acceptance

- [ ] 逐条执行指南示例，核对 `kc workflow node insert --help`、`kc schema --json`、随包 operator 指南和 `mkdocs.yml` 导航，保存 `uv run mkdocs build --strict` 结果。

### Validation Acceptance

- [ ] 在目标 wheel 上完成 §7.6 全部真实 CLI 用例，记录从 show 提取的版本、启动响应的运行 ID、真实执行器参数、锁内保存结果及新进程 run-show 的输入和产物。rv-1.md 至 rv-5.md 与最终树及 wheel 摘要一致。
- [ ] 保存 `uv run pytest --no-testmon -q tests/test_workflow_execution.py tests/test_workflow_cli_recovery.py tests/test_workflow_node_insert.py`、`just test` 与跨平台命令参数验证报告，包含旧版失败和新版通过的证据。

### Delivery Readiness

- [ ] 独立 verifier 对最终树给出 PASS，§13 已据实核对。交付回复逐字呈递 §9.1 结果表与可打开的证据。若经 PR 交付，关联唯一 PRD 和已发布的验证摘要，保留人工确认边界。

## 10. Functional Requirements

- FR-1：允许安装用户在可编辑定义中以来源、去向和原结果精确选中一条边，位置不唯一就列出候选。
- FR-2：支持本地命令、Agent 评审、人工确认和独立节点规格。按实际通过结果连接，不引入隐式 shell 或额外执行权限。
- FR-3：对明确引用的输出保留原生产者，整图与快捷方式采用一致的来源校验。拒绝绕过生产者、丢失必需输出和隐式切换直接来源。
- FR-4：只让通过的节点进入原目标。等待、返工、拒绝、命令失败及评审缺少明确批准均不得执行原后续步骤。
- FR-5：以原子写入和预期版本防止覆盖，保留原有入口及未选中分支，区分歧义、缺失和冲突，返回可核对的差异。
- FR-6：编辑只作用于后续运行。保留已冻结快照、原有命令和系统私有边界，保持文档与随包操作指南一致。

## 11. Non-Goals

不修改默认系统交付子图，不引入模板注册服务、原生插件、图形编辑、自动审批或跨工作流实时联动。不把任意历史输出当作可用输入。

## 12. Risks And Follow-Ups

混用旧版客户端时可能拒绝间接具名引用。文档需说明先升级执行端，并可用原定义配合当前版本号恢复未来运行。若后续多个团队确需集中升级同一份模板，再评估独立的版本分发机制。

## 13. Decision Log

| ID | 决策 | Chosen | Rejected | Rationale |
|---|---|---|---|---|
| D-01 | 写入方式 | 一次构图并调用 apply | 连续 add 和 connect | 避免留下可启动的新入口。 |
| D-02 | 输入身份 | 原始具名来源必须可证明 | 任意可达或替换为评审者 | 独立验证要排除真正的实现者。 |
| D-03 | 冲突策略 | 自动读取版本并允许显式锁定 | 自动重试覆盖 | 冲突后同名边的业务含义可能已经改变。 |
| D-04 | 节点复用 | 复制现有节点规格 | 集中插件与模板服务 | 足以复用仓库脚本并维持现有信任边界。 |

### Final Reconciliation

- Interpretation: §1、§2 的三项确认仍由需求方负责，未代为勾选。
- Public behavior and contracts: 最终树 wheel 的 insert help 与 schema 命令本轮成功；rv-1 至 rv-5 脚本均运行通过，但 rv-1 fixture 含另一任务的 verifier 提示，不能作为本 Issue 的完整独立验证证据。
- Related PRD status: §8 记录无上游依赖；本轮未改动依赖关系。
- Requirements and risks: 定向 pytest、just test-core、just lint --reuse、mkdocs strict build 通过；just test 命中有效标记而跳过，Windows 未验证。
- Reconciled differences: 证据目录现有 Markdown 摘要和 wheel 回放已复跑；尚缺逐项负向控制 manifest、可信 rv-1 verifier 证据及 runner 独立 verifier PASS。
- Validation blocker: rv-1 的专属脚本导入 Issue #457 的 harness（其 Issue/PRD/verifier fixture 与 #744 不同），此前 rv-1 日志摘要也与实际 SHA-256 不符；本轮未重建 #744 自包含 harness。rv-5 CLI 尚未覆盖同一运行多次激活时 null 与缺字段的区别。Windows 命令参数、未缓存的 `just test`、严格 MkDocs 构建和 runner 独立 verifier 尚无本轮可复核结果。
- Validation follow-up: 为 #744 重建独立 rv-1 fixture，运行批准/拒绝路径并核对 check 与 verifier 的实现者排除身份；扩展 rv-5 真实 CLI 覆盖同一运行多次激活、null 与缺字段；在 Windows 复测命令参数；重跑严格 MkDocs 和未缓存 `just test`。随后由 runner 检查最终树及结构化 manifest，并执行独立 verifier。Human-Confirmed 项保留人工处理。

## Change Log

### 创建节点插入与数据来源保护需求
- Type: doc
- Before: 维护者需要手工改图，原安全评审示例会切断实现者输入。
- After: 约定单次插入、来源验证、冲突保护及真实入口验收。
- Reason: 降低安装用户增加常用节点的成本，避免评审破坏独立验证。
- Impact: 仓库工作流定义、CLI、操作指南与回归验证。
- Review: 待需求方确认。

### 勘误 rv-1 真实运行命令
- Type: doc
- Before: rv-1 的 real_entry 以 `kc run --issue 77 --workflow secure --repo . --json` 结束。
- After: 同一入口改为 `kc run --issue 77 --workflow secure --repo . --progress`。`kc workflow` 子命令仍使用 `--json`。
- Reason: `kc run` 的 `--json` 只适用于 `--dry-run`；真实执行使用 `--progress`。不改 `kc run` 输出契约。
- Impact: 仅修正 rv-1 验收命令，不改变插入行为或其他验收项。
- Review: 按交接勘误同步，待需求方确认。

### 更正本轮验证证据范围
- Type: doc
- Before: Final Reconciliation 记载 rv-1 至 rv-5 脚本均运行通过，但没有说明 rv-1 harness 跨用了其他 Issue 的夹具，rv-5 缺少同一运行多次激活 CLI 证据。
- After: 明确 rv-1 既有日志不能作为 #744 验收证据；记录本轮可复核的 rv-5 CLI 和专项 pytest 结果，并保留未完成项。
- Reason: 依据脚本常量、fixture 内容、原始日志哈希及本轮重跑结果纠正证据范围。
- Impact: 只修订验证状态陈述，不降低任何行为或验证要求。
- Review: executor 本轮核查；待 runner 独立复核。
