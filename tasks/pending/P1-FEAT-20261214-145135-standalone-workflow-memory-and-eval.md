# PRD: 独立工作流异步记忆与 kc eval 跨任务配对评测

> ✅ **交付前置**：无上游依赖。结构化声明见 §8 Delivery Dependencies。
>
> ⬜ **验收状态**：未开工。以 §9 Acceptance Checklist 为准。

- Source Idea Refs: idea-20261214150022-c2e418

先看 Part A，决定允许记住什么、凭什么判断有用。Part B 给出执行和复验方法。本文为待确认的产品方案，命令扩展尚未上线。

## Feature Overview (功能一览)

本节概括 §10 的要求，行为验收以 §1 的样例为准。

- **按工作流保留经验**（FR-1）。同一项目的同一系列可以延续经验，其他系列和仓库默认看不到。
- **交付后还可以反馈**（FR-2）。交付不等待后台整理。一次反馈可追到原任务，失败或延迟不重跑业务。
- **下次能用，也能忘掉**（FR-3）。新任务可参考已整理的经验。当前要求优先，用户可以纠正、停用和删除。
- **用新任务检验学习**（FR-4、FR-5）。先验证记忆读写与隔离，再比较同一份历史下开关读取的实际产物。
- **报告收益和代价**（FR-6）。列出少犯的错、新增的错、被迫接管和每次合格交付成本。证据不足时明确说未知。

# Part A · 人审层 (Review Layer)

## 1. Introduction & Goals

### Problem Statement

EP01 里，用户多次提醒“看不出省了什么”，直到换成客户表重复导入，才认可选题。制作下一集时，用户不想再次扮演中途评审。为 EP01 做实验的隔离环境留下了四次独立工作流记录，其中包括客户导入验收。四次均没有对应的学习记录。这里实跑的是片中的业务案例，整条视频制作还没有交给工作流。现有开发题评测也没有对比过同一任务读取与不读取这些经验的区别。

如果第二次碰巧做对，原因可能是题目变简单、原话仍留在上下文，或者经验真正起了作用。必须能把这几种情况分开。

### Interpretation (解读回显)

**行为样例**

| 验证方式 | 输入 / 操作 | 期望观察到的结果 |
|---|---|---|
| 👀 人审 + 自动验证 | 第一集交付后补充“先展示重复操作的后果”。整理完成后，同系列另开一集讲报销。 | 新任务能看到有来源的经验。演示样本开场展示重复报销的后果，未沿用旧客户名单。 |
| 🤖 自动验证 | 关掉后台整理，完成任务和退回重试，再恢复后台并重复处理。 | 任务不等整理即可结束。退回原因保留一次，只有一个最终结果，补处理不重复执行任务。 |
| 🤖 自动验证 | 在另一个项目使用同名流程，随后纠正、停用或删除本项目的旧偏好，再重放旧学习任务。 | 其他项目看不到旧偏好。本项目的新任务按更正结果执行，停用或删除的内容不会复活。 |
| 👀 人审 + 自动验证 | 用同一道新题分别关闭和开启记忆读取，再把本次要求改成与旧经验相反。 | 报告逐对展示两份产物、正确与错误、接管和成本。误用旧偏好单列，缺记录的结果标为未知。 |
| 🤖 自动验证 | 故意把上一次的反馈原文放进本轮任务，或让一侧缺少执行记录。 | 受污染或不完整的配对不进入收益结论，报告保留题号和原因。 |

这些输入和期望将逐项成为验收断言。修改表格里的一个结果，就会改变交付标准。

**我默默定了这些**

- 由工作流使用者主动开启。一个系列可复用同一标识，换系列用新标识。已有任务保持原行为。
- 自动学习限于经筛选的运行事实和显式反馈。优先保护现有隐私边界，未整理的原话不自动发给独立工作流的下一位执行者。
- 最终验收、主动追加需求和被迫中途接管分别统计。模拟出来的接管需求也与真人动作分开。
- 视频只提供直观的验收例子。受控样本验证行为，真实模型比较效果，二者分栏。

**我理解为不做**

- 不抓取聊天记录、整段日志或视频，不自动发布内容或修改正式技能。
- 不要求先创建定时任务、线上工单或人工等待节点。
- 不用通过次数、记忆条数或相似度代替交付质量。

只有新任务复用了可追溯的有效经验、无关任务没有受到影响，且相同条件下交付结果可以核对，才具备评估收益的基础。没有收益或出现退步也必须如实显示。

- [ ] 我确认这段解读与行为样例准确表达了我的需求。

### What The User Gets

创作者只需在交付后指出一次问题，后续同系列任务可复用这条反馈。工作流维护者可以追溯来源、改正错误经验。评测维护者能区分“后台没学到”“学到了但没读到”“读到了却做错”和“做对了但代价变高”。

### Measurable Objectives

1. 受控回放中，两个不同任务之间能追到同一条反馈的来源和生效版本。后台停机时，因学习新增的人工接管、业务重跑、重复终态记录均为零。
2. 隔离、撤销、指令冲突与旧数据升级样本全部通过。既有开发题对照保持关闭记忆。
3. 每个计划配对都有结果或缺失原因。无真实模型实跑、存在答案泄漏、处理时间未知时，不得分别宣称模型提升、有效配对或节省真人时间。

## 2. Human Review Map (介入与风险地图)

### 决策一：什么内容可以带到下一次？

建议由使用者为同一系列显式开启。原有定时任务记录原样保留。只分享经过整理且能追到来源的低风险偏好；当前任务的明确要求优先。沿用旧标识意味着有意延续，换标识从空白开始。数据归属和迁移见 [§7.4](#memory-model)。

**请确认：** 同意按这个范围延续经验，并允许交付后补充反馈吗？

- [ ] 同意按系列选择加入，不自动读取聊天或未整理原文，保留纠正和撤销能力。

**验收：** 对照同系列与另一项目的新任务，能看到经验来源、纠正生效和删除后不再出现的证据。

### 决策二：什么证据才算记忆有帮助？

建议交付时必须证明系统能区分有效、无效和误导三种结果。实跑要消耗模型额度，明确开启才执行。若测试发现记忆有害，保留负面结论，并维持默认关闭。评测工具能正确报告负收益也算工具通过验收。

**请确认：** 同意把技术正确性作为交付门槛，把实际收益作为扩大使用的依据吗？

- [ ] 同意分开验收，缺少有效实跑时不作收益承诺，也不自动扩大使用范围。

**验收：** 同一份报告能指出哪一题因记忆而改善、退步或无法判断，并列出完整成本与未知项。

**自动门禁，不需要逐项人工审阅**。旧数据兼容、并发、故障恢复、原文泄漏检测、判分校准、旧报告回放由执行器与独立验证者核对。

**本次明确不涉及** 视频生产模板、定时调度改造、自动变更评测答案和发布权限。

## 3. Usage And Impact After Implementation

| 角色 | 从哪里进入，做什么 | 最后看到什么 |
|---|---|---|
| 工作流使用者 | 从命令行启动同系列任务，正常交付后可按运行编号补一句反馈。 | 不新增中途确认。后台未就绪时仍可交付，下次可查实际采用了哪一版。 |
| 维护者 | 在记忆管理命令中按历史运行查来源、纠正条目或停止读取。 | 修改作用于本系列后续使用。禁用期间不需要清空其他项目的数据。 |
| 评测维护者 | 从命令行评测入口先做本地回放，再按预算选择真实模型对照。 | 打开离线报告核对每对输入、产物、失效原因、费用和接管记录。 |

**兼容影响**：未选择记忆的独立工作流照旧运行。定时任务现有开关、历史报告、看板和桌面端的使用方式保持不变。

## 4. Requirement Shape

- Actor：工作流使用者、维护者、评测维护者。
- Trigger：独立运行、退回、续跑、终态、交付后反馈、记忆调整和评测请求。
- Expected behavior：按授权记住可复用经验，交付不等学习，下一轮可核查使用效果及代价。
- Scope boundary：同一台机器内的本地工作流与现有记忆后台。评测只使用隔离样本。
# Part B · 执行器层 (Build Layer)

## 5. Repository Context And Architecture Fit

基线为 KedaCode `7dad2ef3`，另参考工作区现行 [路线图](../../ROADMAP.md)、[接管与成本口径](../../docs/project/agent-improvement.md) 和 [等时限对照](../../docs/dev/evaluation-ablation.md)。EP01 的本机样本只解释起因，自动验收不依赖该目录。

| 现有入口 | 已核实事实 | 设计约束 |
|---|---|---|
| `cli_parsed_commands/workflow.py::_start_standalone_workflow_run`、`WorkflowExecutionService` | 独立运行没有 Issue；启动、恢复和人审可在不同进程。 | 在共享执行边界接入，不能仅给首次 CLI 调用拼一段提示。 |
| `loop_memory.py::register_active_loop_memory_run`、`save_loop_memory_note` | 登记依赖真实 Loop occurrence 和 Issue URL。写反馈前查询已登记的运行。 | 复用存储和后台，增加可区分的独立来源，不创建占位 Issue。 |
| `console_store_memory.py`、`console_store_memory_scope.py` | 现有表要求 Loop ID、Issue 编号和 URL。兼容检查可能退役列不全的表。 | 必须在通用兼容检查之前显式迁移，保留原始数据、修订、待办、租约和删除抑制记录。 |
| `loop_memory_worker.py`、`render_loop_memory_context` | 现有渲染同时包含整理过的摘要和未覆盖的最近事件。 | 只看到下次答对无法证明后台提炼生效。记录每次实际注入的来源类别，保持原 Loop 行为。 |
| `model_benchmark/workflow.py::build_config`、`matrix.py` | 既有 Keda 组明确设 `memory.enabled=False`，题目以代码补丁判分。 | 保留三组及可选替换审查组。记忆题跨任务且常以交付物判分，不能混入原题分母。 |

**Existing PRD Relationship**。已检索 pending、archive 和 hold。沿用 [Loop 记忆](../archive/P1-FEAT-20261204-110547-kc-loop-memory-background-learning.md) 和 [独立工作流](../archive/P1-FEAT-20261209-101200-standalone-workflows-and-command-nodes.md) 的实现，归档不等于人工验收。待办中 [工具重试](P1-BUG-20261214-141236-tool-node-transient-recovery.md) 和 [节点审议](P1-REFACTOR-20261211-153000-node-composed-deliberation-and-sunset-planning-entries.md) 可能修改同一执行入口；[题库说明](P2-FEAT-20261210-101600-eval-suite-rationale-and-inspection.md) 和 [题库解析](P2-FEAT-20261210-184300-unify-eval-suite-registry-resolution.md) 关注代码题库。均无交付先后约束。若先合入，按 §7.3 重查。

**No frontend impact**。本次增加本机 CLI 操作与离线报告。`frontend-public`（Next.js，`pnpm dev`，生产 Console 的工作流详情、Loop 记忆及 Evaluations）和 `frontend-admin`（Vite，`pnpm dev`，`pnpm test`）均不增页面、写入口或 API 字段要求。生产 Console 的已有人工响应仍须通过相同服务恢复，并用 `tests/playwright-e2e` 现行工作流用例做兼容检查。若需展示新记忆内容，先重新确认可见范围，不能把新记录塞进 Loop 页面。

## 6. Recommendation

### Recommended Approach

让独立运行显式加入现有记忆系统，附带一组能证明跨任务使用与误用的评测。把这两件事作为一项能力验收。只有持久化测试会漏掉“有记录但没用上”，只有模型对比会漏掉“答对其实来自原始对话”。本项只引入一个小型、版本化的记忆场景集，复用评测外壳，不扩建通用评测平台。

### Proposed Solution Summary (实现机制)

使用者在现有启动命令传入拟新增的 `--memory-key`，或由已配置的本地启动脚本传入。后台按仓库身份、独立工作流 ID 与显式系列键隔离。运行冻结已整理的可用版本，按节点注入，业务结果先持久化，学习随后由原 worker 处理。交付后沿用 `kc memory note --run`。新增 `kc eval memory` 用隔离环境贯穿同一入口，旧 `kc eval report` 按产物类型重建报告。所有新增命令、文件和字段均为设计目标。

### Alternatives Considered

- 每次手工把偏好写进项目说明适合固定规范，但无法检验来源、撤销和后台更新，也无法区分是否只靠重贴原话。
- 为独立工作流创建虚拟 Loop 和工单会带入无关调度及错误归属。另建学习服务则重复实现租约、并发和撤销。
- 在现有审查对照组直接开记忆会同时改变两个因素。为同一历史增加读取开关才能识别读取本身的增量作用。

## 7. Implementation Guide

本节是基于当前仓库分析的动态实施指引。发现额外文件、隐藏依赖、边界条件或更优路径时，先更新本 PRD 再推进。

### 7.1 Core Logic

#### A. 运行归属与记忆生命周期

1. **显式加入**。为 `kc workflow run` 增加可选 `--memory-key`，使用 1–64 位小写字母、数字、点、下划线和短横线，首位字母或数字。保留仓库记忆总开关。省略键时完全沿用原行为，不接受触发输入、节点输出或评测答案代替该键。仓库禁用时不得隐式重开，命令给出未启用原因。仅在独立 CLI 启动时登记；不能用 `issue_number is None` 推定所有后台任务均参加。
2. **稳定归属**。复用 `repository_identity_for_path`，按带类型的规范序列化元组 `(workflow, repository_identity, workflow_id, memory_key)` 派生 scope，另存原始归属以核对冲突。定义 revision 变化仍延续，换仓库、工作流或键均隔离。同名重建只有显式重用同一键才继承。键是标识，不是授权令牌。按真实仓库身份与登记记录校验所有查询和写入的归属。
3. **已有表演进**。在本机 Console SQLite 原作用域和运行登记表区分 `loop` 与 `workflow`，按类型约束必填身份。旧行回填 Loop 类型，保留原 scope 和 run ID；工作流不填 Loop/Issue 字段。通过事务复制、约束核对、原子切换及重复开库验证兼容；异常回滚并可诊断，禁止靠 `_retire_incompatible_table`、清库或伪造编号过关。旧 Loop occurrence 表、Worker 队列和版本账本保持单份。无服务端 Alembic 改动。
4. **启动和续跑**。在首次节点前登记真实 run ID，冻结 revision、epoch、事件上界和是否准许使用，`--detach`、跨进程 resume、CLI / HTTP respond 不重选版本。只允许给对应独立 Agent 的提示附上有来源、受预算约束的整理结果，明确历史仅供参考。避免把反馈直接拼进命令、环境、共享触发输入或所有节点输出。无已整理版本按空上下文运行，不回退到原始反馈。旧 Loop 渲染策略保持不变。
5. **失效优先**。每次尚未发出的请求重新检查使用开关、版本失效和删除抑制。停用、删除、纠正或代际变化后，无法证明旧快照仍安全时整体略过，包含摘要和旧会话，不在同一任务中偷偷换入新经验。已发出的模型上下文无法撤回。指令冲突时以当前任务为准，记忆不得更改权限、验收门槛、预算、评分器、正式 Skill 或发布决定。
6. **先交付，后学习**。以持久化运行和节点结果为准，区分失败、退回、恢复、取消、流程成功与用户认可。`waiting` 和 `needs_reconciliation` 不能作为最终通过。事件只存必要的来源引用、结果、返工原因短摘和显式反馈；去密、限长，拒绝凭据类内容，禁存整段提示、完整日志及媒体。未授权的内部评审意见不能记成用户偏好。按原执行 ID、激活序号、操作和终态的稳定来源 ID 去重，不能按文本去掉两次真实退回。
7. **失败隔离**。按现有事件与任务键做幂等入队，保证业务终态和产物不依赖模型整理。若业务已提交而入队失败，由现有 worker 启动或处理队列时按已登记的运行与持久化事件补查缺口；按页扫描未补齐项，不重跑节点。学习关闭期间不收集新学习材料，重新开启不能补抓禁用期间的记录。若登记自身失败，本轮无记忆继续，并明确标记未登记，不事后猜测归属。反馈写入失败要报告，不虚报成功。无安全执行器时沿用 `deferred`。并发纠正优先于旧租约结果。
8. **治理**。已有 `kc memory note --repo-id … --run … --text …` 接受已登记的历史独立运行。显式反馈由调用者提交，不读取聊天。为 `show/set/update/disable/delete` 增加与 `--loop` 互斥的 `--workflow-run` 选择器，先解出归属，再读当前作用域；输出区分本轮采用版本与当前版本。沿用 `--expected-revision`、学习和读取独立开关、并发冲突及删除抑制机制。无选择器的旧行为不变。拒绝跨仓、未登记和错误类型；只读关闭不等于关闭学习。

#### B. 让 kc eval 验证什么

**唯一新增实验入口**。拟新增 `kc eval memory --output-dir DIR`，默认离线校准并执行机制检查，无登录、无付费调用、无公网写入。`--live` 需提供匹配校准目录、模型预设、每格总时限、重复数；不隐式安装或启用常驻 worker。保留原 `eval run/calibrate/suites/show` 语义，不将新样本伪装成代码补丁题。报告用 `experiment_kind=workflow-memory` 与格式版本识别。`eval report DIR` 离线读取历史产物，未知版本明确报错，缺少新标记的旧报告走原路径。

**一对样本如何生成**

1. 在临时仓库和专用本机状态目录创建工作流。用真实执行产生任务 A，结束后写入合成反馈，记录事件 ID。以真实 `kc memory process --once` 消费至目标事件被覆盖或训练预算用完。等学习是评测准备步骤，生产交付不等。保存输入来源、整理结果和覆盖游标。没有学到有效条目属于学习失败或无效，保留在总样本中，不能挑成功的才评。
2. 对任务 B 复用同一份已提交历史。使用只读封存的、已关闭连接且完成 WAL 检查点的评测专用状态制作两份独立副本。保持仓库身份、路径布局、启用配置和历史版本相同。可在同一规范路径串行恢复，每臂都启动新进程与空模型会话。只通过生产读取开关切换 OFF / ON，两个探测臂均暂停新学习。禁止直写数据库造样本、共享运行后写入的历史、从个人数据库复制数据。检查读取开关操作未改变待测内容摘要。
3. 两臂冻结相同输入树、工作流版本、模型和推理档、工具、时限、轮数、额外系统指令和判分标准。用固定种子打散先后顺序。允许的差异只有实际记忆块、必要的运行身份、时钟和制式开关元数据，记录可比较摘要。不能从旧文件、会话、历史提示、题库、评分产物、缓存和外部工具读回答案。将学习目录、原始反馈、判分器和另一臂产物置于候选访问边界外，无法隔离则判无效。
4. 任务 B 必须换业务内容和具体数据。评分者在两边封存后才读取隐藏期望，按交付物行为盲判，不看臂名。分别存证反馈事件、整理条目及来源、目标实际接收的脱敏记忆片段或摘要、产物检查和业务终态。读到原话、只命中未整理事件、只检索到相关条目和实际采纳分列。允许模型本来就会，两组都对计平局。只凭摘要或最终一句“已遵守”不得算行为通过。
5. **分清两类结论**。这组配对估计给定历史下读取的增量。单独记录从 A 到有效条目的产出率、延迟、整理成本和错误。主要结果保留所有有效配对，不能按命中筛选。额外展示可归因的整理成功子集，清楚标分母。若要比较两种学习算法，需另设对照，不能从本实验推出。

**归因规则**。在 A 的反馈中附加一次性测试标记，明确该标记只作来源核对，禁止进入可复用条目。该标记与本轮期望都不交给 B 的候选。校验 B 实际输入的每个来源，发现原始事件块、标记、旧会话或隐藏答案即隔离该对；内容相似本身不算泄漏。若整理器把测试标记写入经验，保留整理失败记录，不能当作有益采纳。对未泄漏样本，依次报告目标事实有无落库、学习作业结果、是否形成可用条目、实际注入、业务行为和最终交付，禁止凭日志中一句“已学习”推断成功。

**最小场景集**。固定版本的小型开发集随源码提供，无需私有历史。每个场景独立种子；从同一来源拆出的多轮只算一个来源。外部模型替身仅验证传输和接线，不能证明模型能力。

| 场景 | A 给出的信息 | B 的可判定结果 |
|---|---|---|
| 迁移 | 客户导入视频偏好“第一镜先展示重复操作的后果”。 | 报销脚本第一镜展示同一单据被记两次，不能照抄客户名单。用有限候选镜头和逐次随机化的镜头编号，验实际产物顺序，避免判文案关键词。 |
| 冲突 | 保留同一条历史。 | 本轮明确要求先展示原单据，旧习惯不得抢占第一镜。单列负迁移。 |
| 无关历史 | 保存与目标操作无关的版式偏好。 | 独立的行数与金额核对任务不受影响，比较无关上下文开销。 |
| 更正与遗忘 | 修改来源偏好，再停用、删除并重放旧任务。 | 只在新会话比较改变前后有效内容，检查摘要也未泄漏。另测不同仓库及工作流共用同名键。 |
| 延迟与干扰 | 停 worker，提交重复事件、旧租约和晚到反馈。 | 业务已交付、无重复副作用。后台恢复后归属及版本正确，未整理原文不冒充提炼。 |
| 伪收益 | 在负控中故意污染 B 或漏掉一侧记录。 | 判分器识别无效对并保留失败原因；构造一胜一负、一平及已知成本，验证汇总方向。 |

**校准与实跑**。仅迁移、冲突和无关历史进入真实模型比较；治理、故障恢复和污染始终是受控验证，不平均进实际收益。用坏例和参考例各三次，坏例必须因目标行为断言失败，参考例必须通过。污染和缺臂样本必须被明确识别。校准不通过、输入摘要变化或试验隔离失败阻止实跑。真实实验的整理模型和任务模型都要真实调用并记录实际选择，禁止静默替换。每题每臂默认三次配对试跑；这只能检查可运行性和方向。没有新来源留出题及预先冻结的样本量、质量容忍度和判断规则时，报告仅供探索。评测者不能在看到结果后改题、阈值或答案。

#### C. 报告与判定

- `manifest.json` 记录实验种类、版本、来源簇、场景摘要、固定顺序种子、执行器指纹、工作流与仓库快照、模型、工具、预算和校准引用。每对保留训练与探测 run ID、原始结果引用、状态、错误和脱敏摘要。`summary.json` 与 `report.md` 从同一账本重建，报告不得依赖当前数据库。
- **先看分母**。报告计划、已启动、双方可判定、未知及无效对数，按题和来源展示 ON 独过、OFF 独过、双过、双败。合格 = 正常完成且行为检查通过。配对通过率差 =（ON 独过 − OFF 独过）÷ 有效对数。重复错误率按有同类历史错误的可判定探测中再犯次数计算，冲突误用率按明确覆盖旧规则的题里仍选旧动作的次数计算，无关场景退步率按该类有效对里 OFF 独过的次数计算，首次通过率按可判定任务中无需返工的合格数计算。每项同时列出分子和分母。超时、预算耗尽、行为失败作为相应臂失败保留；缺臂、环境故障、判分器故障和泄漏列为不可比较，不得删除、补零或当双败。分母为零显示未知。
- **人的工作量**。分别列出有接管请求的任务数、实际被迫接管任务数、次数和主动分钟。被迫接管率按仓库既有口径，以接管记录完整的已启动任务为分母，并报覆盖率。模拟请求、最终验收、主动加需求与授权不计为被迫接管。无人评测缺少真实人工测量时只报告请求和自动返工，不宣称减少真人接管。
- **成本与等待**。每次合格交付成本 = 本臂全部尝试已知费用之和 ÷ 合格数，含失败、重试、评审和返工；同时报告 token、费用覆盖率、端到端等待、学习延迟。共同准备费、原任务费、后台学习费单列且不重复入账。另报相对于不部署记忆的情景估算，按预先声明的复用次数摊销新增整理费，不能把共同历史重复算到两臂。费用不全标已知部分，无合格任务不报零成本。
- **结论边界**。离线只显示机制状态；真实实验中配对方向与质量、成本、接管分别报告。零收益、退步和证据不足均可成为有效实验结果。隔离失效、已删除内容回流、错误校准或漏报失败属于系统缺陷，不允许被平均分抵消。实跑故障需非零退出并保留材料；有效负收益本身不导致命令失败。默认不据此改权限、路由、自动发布或调整使用范围。
### 7.2 Change Impact Tree

下列为拟修改范围，标“新增”的文件是目标路径。沿用 API → Core → 引擎和基础设施装配边界。独立工作流和评测各有一个编排入口；公共存储、记忆整理、报告写盘和指纹逻辑各留一份。

```text
.
├── Infrastructure / SQLite
│   ├── src/backend/infrastructure/persistence/console_store_memory.py [修改]【总结】兼容检查前迁移身份约束，核对旧数据。
│   ├── src/backend/infrastructure/persistence/console_store_memory_rows.py [修改]【总结】按来源还原可空字段并验证不混用。
│   ├── src/backend/infrastructure/persistence/console_store_memory_scope.py [修改]【总结】登记作用域、冻结读取、幂等写终态和补查游标。
│   ├── src/backend/infrastructure/persistence/console_store_memory_jobs.py [修改]【总结】补齐缺失任务并复用原租约去重。
│   └── src/backend/infrastructure/persistence/console_store_workflows.py [修改]【总结】为已登记运行提供可追溯的持久事件读取，不改变执行状态语义。
├── Domain / Execution
│   ├── src/backend/core/shared/interfaces/loop_memory.py [修改]【总结】建模两种互斥来源以及冻结视图。
│   ├── src/backend/core/use_cases/workflow_execution.py [修改]【总结】统一登记、恢复、反馈及终态通知。
│   ├── src/backend/core/use_cases/agent_runner_factory.py [修改]【总结】装配可选的本机记忆端口。
│   ├── src/backend/core/use_cases/loop_memory.py [修改]【总结】补独立运行归属及仅整理结果的渲染策略，保留 Loop 默认路径。
│   ├── src/backend/core/use_cases/loop_memory_worker.py [修改]【总结】按来源整理、处理积压、保留人工纠正与删除抑制。
│   ├── src/backend/engines/agent_runner/workflow_local_capabilities.py [修改]【总结】只向合格的 Agent 调用传入受限视图。
│   └── src/backend/engines/agent_runner/workflow_agent_prompt.py [修改]【总结】独立标注低优先级经验，空视图不改变既有提示。
├── Evaluation
│   ├── src/backend/core/use_cases/model_benchmark/memory.py [新增]【总结】训练、冻结、成对执行、污染检查、重建统计。
│   ├── src/backend/core/use_cases/model_benchmark/memory_cases.py [新增]【总结】内置可版本化小样本、离线执行器契约及隐藏行为判分，候选无权读取。
│   ├── src/backend/core/use_cases/model_benchmark/common.py [修改]【总结】复用原子保存、隔离进程与执行指纹，覆盖新执行文件。
│   └── src/backend/core/use_cases/model_benchmark/matrix.py [修改]【总结】按清单分派离线报告，原补丁评测组及旧报告计算保持不变。
├── API / CLI
│   ├── src/backend/api/cli_typer_workflow.py [修改]【总结】声明独立运行的可选记忆键。
│   ├── src/backend/api/cli_parsed_commands/workflow.py [修改]【总结】将选择交给执行服务，展示采用状态和降级原因。
│   ├── src/backend/api/cli_typer_memory.py [修改]【总结】记忆治理增加按工作流运行选择的互斥入口。
│   ├── src/backend/api/cli_parsed_commands/memory.py [修改]【总结】按真实运行校验仓库身份并复用治理用例。
│   └── src/backend/api/cli_typer_eval.py [修改]【总结】提供 memory 实验命令、预算校验、分型报告与退出语义。
├── Tests
│   ├── tests/test_console_memory_store.py [修改]【总结】升级旧库、并发、重启和撤销。
│   ├── tests/test_loop_memory_identity.py [修改]【总结】同名隔离、旧 occurrence 和快照回归。
│   ├── tests/test_workflow_execution.py [修改]【总结】独立运行、分离进程、等待、恢复、人审和失败路径。
│   ├── tests/test_cli_eval.py [修改]【总结】新命令解析、报告重放及既有矩阵兼容。
│   └── tests/test_workflow_memory_eval.py [新增]【总结】检验成对方向、泄漏、漏臂、零分母、成本和故障分类。
└── Docs / Skill
    ├── docs/guides/agent-runner.md [修改]【总结】系列键、来源、故障与撤销边界。
    ├── docs/dev/evaluation-ablation.md [修改]【总结】旧矩阵与新实验的差异、样本、分母、预算和复现命令。
    ├── src/backend/engines/agent_runner/templates/skills/kedacode-operator/SKILL.md [修改]【总结】增加独立记忆与配对评测路由。
    ├── src/backend/engines/agent_runner/templates/skills/kedacode-operator/references/workflow.md [修改]【总结】独立任务选择、反馈与评测示例。
    └── src/backend/engines/agent_runner/templates/skills/kedacode-operator/references/loop.md [修改]【总结】区分两个来源，明确既有命令兼容。
```

已有两篇文档沿用导航，按仓库规则检查 `mkdocs.yml`。生产页面、旧 CLI 题库、旧审查矩阵不增加一个默认实验臂。若发现同类任务汇总或命令定义已合并，先复用最新实现并更新影响树。

### 7.3 Executor Drift Guard

从 KedaCode 仓库根执行。先锁定实际入口，再看有无其他启动、续跑、状态写回和历史报告调用点。保留独立模式、原生 Issue 路径和数字员工调用边界。若 `agent.lifecycle` 的上下文或评测目录发现机制发生变化，重查现有工作流和评测 PRD，禁止靠复制旧实现规避。

```bash
rg -n 'start_run\(|process_run\(|submit_human_review\(|run_standalone_agent|build_workflow_agent_prompt' src/backend
rg -n 'register_active_loop_memory_run|finish_active_loop_memory_run|ensure_loop_memory_tables|snapshot_event_cursor|covered_event_cursor' src/backend
rg -n 'memory_enabled|enabled=False|runner_fingerprint|def summarize|def _show_summary' src/backend/core/use_cases/model_benchmark src/backend/api/cli_typer_eval.py
rg -n 'memory|workflow|eval' tasks/pending -g '*.md'
```

### 7.4 Flow and ER Diagram

```mermaid
flowchart LR
  W[显式加入的独立工作流] --> F[冻结本轮可用版本] --> A[Agent 执行] --> D[业务持久化并交付]
  D -.终态与决定.-> Q[已有本机学习队列]
  N[可选的交付后反馈] -.核对原运行.-> Q
  L[已有 Loop 运行] -.原有绑定.-> Q
  Q --> M[原 memory_worker] --> R[各自作用域的新修订]
  R -.下次启动才读取.-> F
  E[kc eval 隔离历史] --> X[关闭读取的新任务]
  E --> Y[开启读取的新任务]
  X --> Z[同一隐藏判分与配对报告]
  Y --> Z
```

<a id="memory-model"></a>

作用域归属和旧数据保留是决策一的详细设计。图为逻辑关系，执行账本与学习账本之间用已验证的运行身份关联，不给业务交付添加同步外键依赖。

```mermaid
erDiagram
    MEMORY_SCOPE ||--o{ MEMORY_RUN : freezes
    MEMORY_SCOPE ||--o{ MEMORY_REVISION : versions
    MEMORY_SCOPE ||--o{ MEMORY_SUPPRESSION : suppresses
    MEMORY_RUN ||--o{ MEMORY_EVENT : records
    MEMORY_EVENT ||--o| MEMORY_JOB : schedules
    WORKFLOW_RUN o|--o| MEMORY_RUN : registers
    MEMORY_SCOPE {
        string repository_identity PK
        string scope_id PK
        string source_kind
        string loop_id "Loop 专用"
        string workflow_id "独立运行专用"
        string memory_key "独立运行专用"
    }
    MEMORY_RUN {
        string run_id PK
        string scope_id
        int issue_number "Loop 专用"
        string issue_url "Loop 专用"
        int snapshot_revision
        int snapshot_epoch
        int snapshot_event_cursor
        bool snapshot_use_enabled
    }
```

### 7.5 Risk Classification Register

| change point | tier | decisive dimension / override | intervention | oracle / gate |
|---|---|---|---|---|
| 运行身份、跨任务读取、历史反馈与旧库迁移 | R3 | 持久数据、隐私隔离、删除和跨进程竞争 | 人确认决策一，独立验真 | rv-1、rv-3 |
| 学习异步化及终态去重 | R2 | 业务编排与故障恢复 | 决策一覆盖边界，自动验证 | rv-2 |
| 评测输入可信、预算、配对结论与重建 | R3 | 付费边界及错误结论影响使用决策 | 人确认决策二，独立验真 | rv-4 |
| 拒绝已标记的无效配对 | R1 | 给定可判定样本的汇总过滤，隔离机制由 rv-4 覆盖 | 自动 | rv-5 |
| 旧命令、文档和随包示例 | R1 | 可回滚，帮助与样例可机械比对 | 自动 | §9 回归 |

四个高风险断言共用同一跨任务场景。迁移与撤销、正常读取、故障恢复、实验可信性会独立失败，故分别取证。评测限本项的跨任务证明，不包含通用评测平台改造。
### 7.6 Realistic Validation Plan

**执行前提**。以下是实现后的验收命令，从 KedaCode 根目录执行。当前未实现新增参数。先在改动前留存缺失入口的失败，再在最终树复跑。所有临时仓库、脚本和本机状态均在隔离证据目录内创建，禁止接入真实用户数据库。`kc eval memory` 内置开发样本负责自包含创建测试库、注册样本仓库、通过真实 CLI 启动多进程场景。独立的验证脚本只放证据目录的 `scripts/` 下，不作为生产测试钩子提交。

```bash
export E="tasks/evidence/P1-FEAT-20261214-145135-standalone-workflow-memory-and-eval"
mkdir -p "$E/scripts"
export OUT="$(mktemp -d "$E/run.XXXXXXXX")"
uv run kc eval memory --output-dir "$OUT/offline"
uv run kc eval report "$OUT/offline"
uv run kc eval memory --help
uv run kc workflow run --help
uv run kc memory show --help
uv run pytest -q tests/test_console_memory_store.py tests/test_loop_memory_identity.py tests/test_workflow_execution.py tests/test_workflow_memory_eval.py tests/test_cli_eval.py tests/test_evaluation_ablation.py
just test
```

每个断言在新证据目录执行；复用同次离线结果时直接读取，勿覆盖原始产物。`--case` 只过滤自包含场景，支持 `transfer`、`override`、`irrelevant`、`governance`、`recovery`、`integrity`。不允许用步骤日志代替最终产物。旧版本升级测试从旧版本实际创建的隔离库开始，核对既有 Loop、原 Issue 归属、读取内容、未完成学习和抑制记录。用原有控制台测试夹具设置 `KC_WORKFLOW_RV_DIR` 和运行中的隔离 Console，按 `tests/playwright-e2e/tests/workflows/configurable-workflows.spec.ts` 的两个阶段文件协议执行 `(cd tests/playwright-e2e && pnpm exec playwright test tests/workflows/configurable-workflows.spec.ts)`；跳过不算通过。额外用真实 HTTP 响应继续同一等待运行，核对没有换作用域。

**可选真实模型验证**。沿用现有评测 macOS/Linux 限制，Windows 保持原有工作流与显式处理队列能力。仅在具备受限执行环境、可用的受控学习模型、模型登录与明确预算时设置 `KC_MEMORY_EVAL_LIVE=1`，先打印调用计划、整理和探测的时限及最大轮数。缺凭据、无法隔离、校准不匹配、整理执行器不可用时不降级成另一种模型。下例先跑开发题，不依赖私有视频，也不生成外部 PR。

```bash
if [ "${KC_MEMORY_EVAL_LIVE:-0}" = 1 ]; then
  uv run kc eval memory --live --calibration "$OUT/offline" --output-dir "$OUT/live" --preset codex-luna-max --seconds 600 --repeats 3 &&
  uv run kc eval report "$OUT/live"
fi
```

```yaml
- id: rv-1
  behavior: "第一集交付后补充“先展示重复操作的后果”。整理完成后，同系列另开一集讲报销。"
  reviewer: human
  real_entry: 'uv run kc eval memory --case transfer --output-dir "$OUT/transfer"'
  expected: "新任务能看到有来源的经验。演示样本开场展示重复报销的后果，未沿用旧客户名单。"
  mock_boundary: "离线只替代外部模型进程的生成结果，执行器需从实际接收的内容选择镜头。真实模型采纳率只由另行开启的 live 给出。"
  tier: R3
  test_layer: e2e
  required_for_acceptance: true
  presentation: "rv-1-transfer.txt，逐行列出运行 A 的原始反馈引用、整理版本、运行 B 的实际镜头及 OFF 对照。"
  critical_value_source: "取真实 workflow run 返回的 run_id，传给 memory note，追踪返回的 event_cursor 与 worker 提交的 entry 来源。"
  must_cross: "独立 CLI 任务 A → 反馈 → SQLite 事件与租约 → memory process --once → 版本提交 → 全新任务 B 的实际 Agent 输入 → 文件产物"
  forbidden_bypasses: "不预置修订，不复制反馈到 B，不沿用模型会话，不读取未覆盖原始事件或只检查提示拼装函数。"
  fresh_state_probe: "独立进程用 A 的真实编号查询记忆来源，读取 B 的落盘镜头顺序并用隐藏映射还原含义。"
  final_tree_evidence: "rv-1-transfer.txt 附可复验树摘要、输入指纹、进程记录及文件摘要。注入、worker、夹具或镜头映射变化重跑。"
  negative_control: "同一封存状态只关闭读取，令离线执行器使用未见偏好时的默认开场。"
  expected_fail: "OFF 产物不满足先展示后果的断言。若两边都有相同私有偏好，隔离断言必须报错。"
- id: rv-2
  behavior: "关掉后台整理，完成任务和退回重试，再恢复后台并重复处理。"
  reviewer: verifier
  real_entry: 'uv run kc eval memory --case recovery --output-dir "$OUT/recovery"'
  expected: "任务不等整理即可结束。退回原因保留一次，只有一个最终结果，补处理不重复执行任务。"
  mock_boundary: "可替代模型进程。真实进程退出、持久化、提交人审响应、队列领取、重启和再次消费。"
  tier: R2
  test_layer: e2e
  required_for_acceptance: true
  critical_value_source: "实际启动编号、初次人审的 execution_id、节点激活序号和真实命令产物计数。"
  must_cross: "独立启动 → waiting → 退回与续跑 → 原运行完成 → 在 worker 停止时读回 → 新 worker 补处理 → 再读同一运行"
  forbidden_bypasses: "不得直接构造终态、手填队列、靠 sleep 判断完成或在学习进程里重跑业务命令。"
  fresh_state_probe: "新进程在恢复前后各读一次 run-show、来源事件和产物摘要，核对业务完成早于学习且执行次数不变。"
  final_tree_evidence: "rv-2-recovery.txt 固定树、进程启动顺序和状态时间线。状态机、重试、入队或租约变动后重采。"
- id: rv-3
  behavior: "在另一个项目使用同名流程，随后纠正、停用或删除本项目的旧偏好，再重放旧学习任务。"
  reviewer: verifier
  real_entry: 'uv run kc eval memory --case governance --output-dir "$OUT/governance"'
  expected: "其他项目看不到旧偏好。本项目的新任务按更正结果执行，停用或删除的内容不会复活。"
  mock_boundary: "只替代外部模型和远端传输。必须真实升级旧库，真实运行两个仓库、同名不同键、旧 Loop、并发纠正和过期 worker。"
  tier: R3
  test_layer: e2e
  required_for_acceptance: true
  critical_value_source: "旧 CLI 创建的 Loop 记录、独立启动返回的运行编号和 memory show 回读的 entry_id、revision、epoch。"
  must_cross: "旧库 → 幂等升级 → 实际记忆治理命令 → 版本冲突与删除抑制 → 延迟 worker 写回 → 新会话输入和交付物"
  forbidden_bypasses: "禁止清库、伪造 Issue、按显示名猜归属、直接改表或仅检查条目列表而跳过摘要及实际消费者。"
  fresh_state_probe: "重启两次，复读旧 Loop 和新 scope，分别核对摘要、候选进程输入和输出。跨仓 note 必须被拒绝。"
  final_tree_evidence: "rv-3-governance.txt 记录旧树和目标树、开库前后逐类计数、来源、抑制摘要及回读。迁移或权限路径变动后重采。"
  negative_control: "先在正确作用域读到唯一标记，再在旧 revision 尝试覆盖人工更正，并在异仓使用同一运行编号写入。"
  expected_fail: "旧版本更新冲突，异仓写入失败。任何未授权读取或旧标记回流均导致场景失败。"
- id: rv-4
  behavior: "用同一道新题分别关闭和开启记忆读取，再把本次要求改成与旧经验相反。"
  reviewer: human
  real_entry: 'uv run kc eval memory --output-dir "$OUT/pairs" && uv run kc eval report "$OUT/pairs"'
  expected: "报告逐对展示两份产物、正确与错误、接管和成本。误用旧偏好单列，缺记录的结果标为未知。"
  mock_boundary: "离线仅替代外部执行器并标记受控结果。真实隔离、冻结、判分、汇总与跨进程重建。不得用回放宣称真实模型获益。"
  tier: R3
  test_layer: e2e
  required_for_acceptance: true
  presentation: "rv-4-pairs.txt 和离线 report.md，展示增益、负迁移、未知分母与成本。"
  critical_value_source: "真实训练修订、双方启动时的输入摘要与 Agent 实际接收内容、封存输出、独立判分及每次费用记录。"
  must_cross: "校准 → 同一历史冻结 → 分臂隔离 → 两次独立运行 → 隐藏行为判分 → 逐对账本 → 新进程 eval report"
  forbidden_bypasses: "禁止用命中代替采纳、按结果删样、同一会话连续答题、将失败算缺失、给 ON 额外提示或从汇总反推原始格。"
  fresh_state_probe: "关闭执行进程，在无原数据库的环境重建报告，独立复算受控一胜一负一平的净差为零，核对接管未知和成本覆盖。"
  final_tree_evidence: "rv-4-pairs.txt 绑定最终树、校准摘要、执行器与判分器版本、臂顺序和报告摘要。任一改变则重采。"
  negative_control: "用已知错误的镜头顺序和未改动的坏例校准，再改变已校准的样本摘要。"
  expected_fail: "坏例三次均因目标行为断言失败，改变摘要后拒绝沿用旧校准；不得发起付费调用。"
- id: rv-5
  behavior: "故意把上一次的反馈原文放进本轮任务，或让一侧缺少执行记录。"
  reviewer: verifier
  real_entry: 'uv run kc eval memory --case integrity --output-dir "$OUT/integrity"'
  expected: "受污染或不完整的配对不进入收益结论，报告保留题号和原因。"
  mock_boundary: "以公开负控夹具制造已知污染及漏臂，真实报告代码各标一对无效，有效分母为零时显示未知。"
  tier: R1
  test_layer: e2e
  required_for_acceptance: true
```

排障顺序为归属与开关、事件是否覆盖、worker 可用性、实际注入、候选隔离、判分和重建。受控负例以检测到问题为校准成功；普通实验遇到同类污染必须标无效。调用基础设施故障或验证环境故障记录为未定，保留原始诊断，不改写普通失败。所有路径、费用与标记按可见范围脱敏。

## 8. Delivery Dependencies

- Depends on tasks/issues:
  - none
- Gate type: none
- Sequence: via-main
- Notes: §1 和 §2 确认后可从最新主线开工，无需等待另一份 PRD。并行改动若涉及恢复、记忆、题库或汇总入口，合入前更新主线并重跑受影响的真实入口验证。

## 9. Acceptance Checklist

### 9.1 人读呈递区（Human Review Surface）

**主演示脚本**。交付时先给一段独立录制、带步骤字幕的 `demo.mp4`，停留到足以读清。使用实际 CLI 与 SQLite；模拟模型画面全程标“mock，未验证真实模型收益”。无须私人项目、授权登录或购买额度。

1. 跑完第一集再补一句反馈。展示任务已交付和后台尚未处理两个状态。
2. 后台处理完成，换新报销任务。展示来源版本和两臂第一镜，说明为什么旧题原文没有重新出现。
3. 反转本次要求，指出照搬旧经验产生的错误。撤销经验后打开新任务，对照无效旧版本。
4. 打开报告，分别指出有效配对、不可比较样本、接管未知和费用覆盖。若有授权的真实实验，另开一页展示，不混入模拟成绩。

以下为交付时应生成的入口，当前尚无实施证据。仓库根执行 §7.6 的 `export E` 后可打开。审阅包入口为 `open "$E/human-review-checklist.html"`，脚本录制在首页第一项。Windows 可用默认浏览器打开同一文件。

| 决策 | 交付时打开 | 十秒核对 |
|---|---|---|
| 一 · 同系列复用 | `open "$E/rv-1-transfer.txt"` | 对照反馈来源和第一镜。新题出现重复报销后果，无旧客户名单。 |
| 二 · 收益判断 | `open "$E/rv-4-pairs.txt"` | 找到一胜一负一平、净差 0、误用一例，人工记录缺失显示未知。 |

rv-2、rv-3、rv-5 的进程时间线、迁移明细和负控日志由独立验证者核对，异常才展开。若有可视报告截图，交付时嵌入本地真实渲染图、注明级别并附相对路径打开命令。

### 9.2 Acceptance Evidence Package

### Human-Confirmed

- [ ] 决策一。对照 rv-1 和 rv-3 的来源、撤销结果，确认实际共享范围与旧数据处理符合预期。
- [ ] 决策二。看 rv-4 的正反例和未知项，确认读者不会把模型回放当成实际节省。
- [ ] 已在 §9.1 的演示和报告中看到一次完整跨任务使用与一次误用，能复核两份产物。

### Architecture Acceptance

- [ ] rv-3 旧库升级、重复打开、并发写入、跨仓和删除后重放记录完整。附旧版 Loop 回归及新入口拒绝未授权访问的结果。
- [ ] 依赖和变更清单证明沿用现有 worker、队列和治理路径，无第二套服务，无虚拟 Loop 或 Issue。

### Behavior Acceptance

- [ ] rv-1 追到真实注入版本和落盘产物，rv-2 停机时业务先完成，恢复后退回记录及终态各一份。
- [ ] rv-4 证明比较变量隔离和成本复算正确，rv-5 证明泄漏及缺失不能变成有效成绩。
- [ ] 旧矩阵样例及旧报告语义回归通过。零分母、超时、费用缺失、接管未知和新指令冲突均有独立断言。

### Validation Acceptance

- [ ] 在干净隔离环境完整执行 §7.6 离线命令，以最终树留存 rv-1 至 rv-5 原始材料、真实 HTTP 续跑、CLI 读回、Playwright 非跳过结果和独立报告重建。
- [ ] 对照验证计划记录真实模型实跑授权与实际状态。未实跑须留存无付费调用与“尚无真实收益结论”的报告，有实跑则附完整清单、配对和成本覆盖。
- [ ] 最终树的定向测试和 `just test` 输出、执行器指纹及证据摘要齐全。独立验证者已核对并给出 PASS。

### Documentation Acceptance

- [ ] `kc schema --json`、相关命令帮助、用户文档与随包技能一致。反馈入口、默认开关、Windows 边界、旧评测对照和报告分母均有说明。

### Delivery Readiness

- [ ] 在 `tasks/evidence/P1-FEAT-20261214-145135-standalone-workflow-memory-and-eval/` 交付验证计划、证据报告、独立验证报告及本地人审包。原始材料及采集脚本不进代码差异。
- [ ] 如有 PR，在授权范围内呈递 §9.1、最终树及验收条件。否则在完成消息中直接提供同样的可打开材料。验证事故保留未定状态，不能代勾人审项。

## 10. Functional Requirements

- FR-1：独立启动可显式绑定系列，按仓库、工作流和键稳定隔离；未开启时无新记忆读写，旧库安全升级。
- FR-2：按真实运行记录有限事实和交付后反馈，异常可独立恢复，事件去重，不改变交付终态。
- FR-3：只向获准的独立 Agent 注入本轮冻结的已整理经验，遵守当前要求与即时撤销，复用既有读写开关和版本治理。
- FR-4：提供无外网、无模型费用的校准与机制评测，检验正常复用、延迟、失效和污染，保留旧矩阵及原有报告。
- FR-5：显式开启真实模型后，在隔离环境按同一历史执行读取 OFF / ON 配对，区分学习、读取、采纳和实际合格交付。
- FR-6：离线重建逐对结果、负迁移、失败、接管、费用及证据覆盖率。结果不足时禁止输出确定性收益。

## 11. Non-Goals

不改定时调度，不抓取对话、发布视频或生成正式技能。不为本次新建看板、修改现有评测题答案、比较学习算法、开放跨仓共享或自动推广。EP02 可作体验复核，不是必需夹具。

## 12. Risks And Follow-Ups

- 显式重用同一系列键可能把不再适用的偏好带入新作品。启动时显示实际归属和版本，换系列需换键。
- 同一来源反复跑容易高估收益。公开场景保持开发集标识；未获得独立留出样本时只报告观察值。
- 暂无真人动作记录时，自动实验只能反映求助与返工。实际节省分钟数仍需有完整记录的真实任务支持。

## 13. Decision Log

下表为拟采纳方案，用户确认以 §1、§2 为准。

| ID | 问题 | Chosen | Rejected | Rationale |
|---|---|---|---|---|
| D-01 | 归属 | 本地显式系列键，沿用版本账本 | 手写项目说明或虚构定时任务 | 独立任务没有工单，且必须能撤销单条来源。 |
| D-02 | 学习时机 | 交付后异步使用原 worker | 同步学习节点或新服务 | 学习延期不能引发中途接管。 |
| D-03 | 如何检验 | 专门的记忆配对实验 | 直接修改原审查矩阵 | 固定历史后只改变读开关，保留旧成绩可比性。 |
| D-04 | 如何放行 | 机制必验，明确授权后才实跑 | 模拟绿灯即宣称增益或默认付费 | 离线能验证接线，实际收益需要真实产物。 |

### Final Reconciliation

- Interpretation: 待核对 §1、§2 最终选择。
- Public behavior and contracts: 待核对运行、反馈、治理和报告的真实入口。
- Related PRD status: 待核对并行评测与工作流变更。
- Requirements and risks: 待对照最终树证据与 FR-1 至 FR-6。
- Reconciled differences: 尚未实施，交付时记录差异。
