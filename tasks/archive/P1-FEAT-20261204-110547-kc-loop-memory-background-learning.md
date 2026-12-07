# PRD: KC 后台经验学习与 Loop 持续记忆

- GitHub Issue: https://github.com/ZataZhang/keda/issues/510

> ⛔ **交付前置**：排在 `P0-BUG-20261204-163000-decouple-sync-skill-distillation-from-publication.md` 之后开工（`Sequence: stack`）。前置止血 PRD 先移除发布路径同步蒸馏、确立强只读安全生成契约并默认关闭 `auto_promote`；上游推分支/开 PR 后，本 PRD 从上游分支叠分支推进，避免在同一批 publication/distillation/config 文件上冲突。
> 结构化声明见 §8 Delivery Dependencies，**那里是唯一事实源**。

> ⏸️ **验收状态**：验证阻塞 — 执行侧真实验证仍有开放项，阻塞原因与后续任务见 §13 Final Reconciliation。
> 本行是 §9 Acceptance Checklist 的投影，**那里是唯一事实源**。

> Part A 供需求方审阅行为与取舍；Part B 供执行器实现。用户在后续对话中已同意“Runner 自动记录事实、独立学习 worker 整理经验、执行 Agent 按需补笔记、loop 优先、取消必经 skill 沉淀节点”。这段聊天确认是核心方案的批准依据，不要求重复勾选；其余未明确确认的产品细节仍按本文显式假设审阅。本文修订不等于产品实施或终点验收。

## Feature Overview (功能一览)

本块是 §10 功能要求的投影；行为验收以 §1 样例和 §7.6 为准。

- **学习不拖垮交付**（FR-1、FR-2）：执行/验证/发布/收尾均不等待学习；独立 worker 消费持久材料，失败、延期或重启不改变交付结果，不修改业务工作目录。
- **执行专注、跨轮接续**（FR-3、FR-4）：Runner 自动记录真实交付状态，执行 Agent 仅按需补笔记；启动时读取固定摘要与最新结果，不等待学习。
- **经验自动而有边界**（FR-5、FR-6）：默认只自动采用同 loop 的低风险经验；人工规则优先，项目方法保留候选；不要求每轮产出 skill，不启用自动晋升，首期不提供正式 skill 导出命令。
- **在 kc 看得见、改得了**（FR-7、FR-8）：查看摘要、来源、采用版本和整理状态，支持纠正、停用与逻辑删除，学习与使用可独立暂停。
- **本机隔离、兼容旧记忆**（FR-9、FR-10）：跨 worktree 共用本机记忆，按仓库和 loop 身份隔离；旧自定义目录保留，历史数据只读兼容。
- **有成本记录，也有真实验收**（FR-11、FR-12）：后台调用纳入成本观测，分别用确定性产品验证和真实模型效果试验证明行为与收益。

# Part A · 人审层 (Review Layer)

## 1. Introduction & Goals

### Problem Statement

一次每日科技新闻任务已经完成文章提交，后续自动总结经验时又产生了额外文件，最终发布检查因此失败。用户要求的内容工作成功，附属学习过程却把整次任务变成失败。

现有记忆能保存单次任务的执行记录，并生成 skill 草稿，但尚不能为同一个 loop 的不同轮次提供完整交接。重复任务可能反复判断用户约定、重复处理内容，或无法区分“写完了”和“发布了”。

### Interpretation (解读回显)

| 验证方式 | 输入 / 操作 | 期望观察到的结果 |
|---|---|---|
| 🤖 自动验证 | 执行 Agent 不提交学习笔记，文章进入发布流程；独立学习进程输出错误、尝试写文件或被中断。 | Runner 仍自动保存真实结果，交付不等待学习；学习失败或停止不影响执行与调度进程，业务目录保持干净，worker 重启后接续且不重复应用。 |
| 👀 人审 + 自动验证 | 同一个 loop 在不同工作副本连续运行；上轮已发布、只提交未发布、摘要未整理三种状态分别出现。 | 新一轮带入对应交接并区分三种状态；上轮仍开放时沿用原有暂停规则，摘要落后时补入真实结果，不重复把未发布内容当成已完成。 |
| 👀 人审 + 自动验证 | 在 kc 中纠正、停用或删除一条经验，再运行同一个及另一个同名 loop，并重启后台。 | 页面和后续上下文反映新版本；停用或删除内容不再被带入，也不会被旧材料自动恢复；其他 loop 不受影响，记忆内容不写入业务仓库。 |

上表的输入和预期逐字对应 §7.6 的行为与期望；改一格即改变验收标准。自动产品测试可以控制外部执行器输出，不承诺真实模型一定产生某种内容或带来固定收益。

**我默默定了这些**

- 保留现有调度、上一轮开放任务的互斥、人工接管和恢复授权；memory 本身不触发重试或新建任务。
- 正常使用不增加确认弹窗；学习异常显示在相应任务和 loop 内，不把已成功交付改成失败。执行 Agent 不承担逐步判断、去重和维护长期经验的义务。
- 区分已推荐、已读取、声称采用与实际交付结果；不把一次成功自动归因于某条经验。
- 首期不自动清理历史原始材料；保留期限只展示占用，自动清理需单独确认，避免讨论中的“90 天建议”变成删除授权。
- 同一轮读取固定记忆版本；人工纠正在下一次上下文构建时生效，不宣称撤回已发给运行中 Agent 的内容。后台摘要未完成时读取最近真实结果，不等待模型。

**我理解为不做**

- 自动修改用户维护的项目规范、配方、技能或发布权限。
- 用记忆推断远端状态、跳过验证或重复执行已完成的发布动作。
- 默认跨机器同步、跨项目共享或构建通用业务知识库。

本需求的可否证目标是：让重复任务在现有交付规则下连续工作，后台学习独立推进，用户能知道用了什么并予以修正。是否启动某次业务任务仍由原有授权决定。学习“无感”不等于异常不可见或没有成本记录。

**实现前确认：** 可直接修改本文后勾选；这些框由用户维护。

- [x] 我确认上述解读、行为样例和明确排除的范围准确表达我的需求。

### What The User Gets

- 每日新闻、nightly 修复等重复工作能延续之前的结果和待办。
- 学习失败时无需接管已经完成的内容工作。
- 在 kc 内查看、纠正和停用经验，业务仓库不因学习产生额外提交。

### Measurable Objectives

1. 学习成功、输出错误、无安全执行器、进程重启四类场景均不污染交付目录或篡改交付终态。
2. 两个真实独立工作副本之间继承同 loop 记忆；同名但不同身份的 loop 不串用。
3. 新消费者能读取已提交的记忆版本；并发整理不覆盖人工更正或复活被删除内容。
4. 成本证据包含失败、重试、后台学习及覆盖率；真实效果试验不以预设胜率为验收条件。

## 2. Human Review Map (介入与风险地图)

核心分工、独立进程、loop 优先和取消必经 skill 节点已获聊天确认。下面保留用户可直接修改的范围选项；空框未被 Agent 代勾，不表示要求用户重复批准已确认内容。本机范围、删除和具体 API 等细节沿用明确列出的默认方案；若用户修改，须同步 Part B 与 oracle，不能暗中扩大范围。

### 决策一：本机管理，并由独立学习进程承担整理

自动生成的记忆留在 kc 的本机管理范围内，主要整理由**全机单一的独立学习进程**统一承担，轮询本机共享 SQLite 消费所有已启用仓库的待整理任务（仍严格按仓库和 loop 隔离数据与执行器配置），不在执行者或调度者内部等待模型。即使学习进程停止，事实记录和正常交付继续工作。跨工作副本共用，同名重建和其他项目隔离；原有自定义记忆位置及用户技能保留。需要新增持久记录来保存后台任务、记忆版本和删除抑制关系，以免重启丢任务、并发覆盖或旧材料恢复已删除经验。

**已有确认：** 用户已同意独立学习 worker 与交付解耦；本机范围和持久记录细节按当前默认方案保留，跨机仍是需要明确选择的范围扩展。

- [ ] 推荐：本机记忆、独立学习进程及持久化接续；仅支持显式备份导出，不自动跨机同步。
- [ ] 必须首期跨机器共享，请据此重写存储、身份与冲突方案后再确认。

```mermaid
erDiagram
    LOOP ||--o{ RUN_RESULT : records
    LOOP ||--o{ LEARNING_JOB : queues
    LOOP ||--o{ MEMORY_REVISION : owns
    MEMORY_REVISION ||--o{ MEMORY_ENTRY : contains
    RUN_RESULT }o--o{ MEMORY_ENTRY : supports
    LOOP ||--o{ SUPPRESSION : prevents_relearning
```

图表示用户可审阅的数据关系；字段和存储归属见 Part B。删除在本次指停止使用与自动重新生成，不承诺从运行日志和备份中物理擦除。

**验收：** 交付成功后即使学习失败仍保持成功；重启后能继续整理，其他任务和工作目录不受影响。

### 决策二：先把 loop 连续记忆做完整，普通任务保留原有能力

建议本次对 loop 提供完整的跨轮摘要和状态交接；所有原有 skill 蒸馏调用都迁离发布路径，普通任务继续保存事实与候选草稿，但不额外开启新的全项目自动经验采用。这样能同时消除当前失败原因，并用高频重复任务验证价值。

**已有确认：** 用户已同意 loop 优先，并以准确交接和不影响交付为首要目标；普通任务不扩大自动采用范围。

- [x] 推荐：loop 完整交接；普通任务保留事实和后台草稿，不扩大自动采用范围。
- [ ] 所有普通任务也必须首期拥有相同长期记忆行为，请扩展需求和验收后再确认。

**验收：** 连续轮次能分清已发布与待恢复；普通任务原有手写记忆和技能读取仍可用。

### 决策三：同 loop 的低风险经验自动使用，用户可纠正与撤回

低风险局部经验可自动进入下轮上下文，项目级方法先保留候选。执行 Agent 按需补充用户明确纠正、重要临场观察或中断交接；没有笔记也是正常完成，不触发补写、返工或失败。长期经验提取、去重、冲突处理由学习 worker 承担，不要求执行者每步调用记忆工具。用户明确规则优先于自动总结；没有证据支持的推测不作为事实。经验不能改变验证、发布授权或密钥处理。暂停学习和暂停使用分别控制，删掉的内容不能被旧材料再次自动生成。新经验只对后续上下文生效。

**已有确认：** 用户已同意执行者按需记笔记、后台承担主要维护、先做好 loop memory；局部自动使用和可撤回细节按当前方案保留，扩大采用范围需另行选择。

- [ ] 推荐：同 loop 低风险经验自动使用；跨 loop 或项目方法先保留候选。
- [ ] 项目内经验也要自动使用，请补齐跨 loop 冲突和回滚验收后再确认。
- [ ] 所有自动经验都需人工确认，允许因此增加管理操作。

**验收：** 在 kc 纠正或停用后，新轮次读取更新后的内容；重启或重放历史材料不恢复已删除经验。

### 自动门禁，不需要逐项人工审阅

- 后台任务的重启接续、重复事件去重、旧版本更新拒绝和文件原子写入。
- 接口身份校验、更新冲突提示、既有访问保护、平台兼容和时间展示。
- 中文匹配、零相关性过滤、文档与随包操作技能同步。

## 3. Usage And Impact After Implementation

### 重复任务使用者

打开 kc 的定时任务列表，查看某个 loop 的记忆：上一轮发布结果、未完成事项、用户约定、学习状态。下一次定时或手动触发时自动带入这些内容，正常执行无需确认学习过程。

### 管理与排障者

在任务详情查看本轮实际带入的记忆版本和来源。发现错误时修改对应条目或停用；保存后页面明确显示版本变化、是否影响当前运行及下轮的行为。学习不可用时能看到原因和待处理数量。

### Impact On Existing Behavior

- 现有交付验证与干净目录检查保留；学习不再在发布前同步运行。
- 现有开放任务阻止下一轮的规则保留；未发布工作通过原有恢复入口处理，不由 memory 自动重跑。
- 首期明确显示“本机记忆”；换机器不暗示已同步。查看、编辑与基本存储保持已支持的平台行为；依赖常驻功能的能力沿用现有平台限制。
- 逻辑删除不删除业务文件、任务、PR、原始日志或用户原有 skill。

## 4. Requirement Shape

- 类型：现有交付链的可靠性修复与 loop 持续记忆扩展；独立学习进程是明确目标，不是可选优化。
- 主要使用者：重复任务使用者、Runner 维护者。
- 交付形态：现有 Console 详情入口、CLI 管理和内部后台工作；无新网络服务或端口；学习采用单独受管进程。
- 范围凝聚性：三项决定分别影响位置、覆盖范围和自动使用，已评估拆分。保留同一 PRD，因为它们共同定义一个 loop 记忆版本的产生、持久化、消费和撤回；拆开容易形成不可管理的自动注入或重复迁移。普通任务完整自动学习、跨机器同步、自动原始材料清理和正式 skill 导出可独立批准，故不纳入本次。
- ROI 判断：已拆出前置止血 PRD（`P0-BUG-20261204-163000-decouple-sync-skill-distillation-from-publication.md`）先行合入，立刻消除发布目录污染并确立强只读生成与 `auto_promote=False` 基线；本 PRD 在此基础上聚焦完整的后台学习与 loop 持续记忆闭环，优先复用现有服务、裁剪低频边角（skill 导出、外部退避看门狗、loop 重命名）以控制交付与验证成本。无基准数据，不承诺节省百分比。

# Part B · 执行器层 (Build Layer)

## 5. Repository Context And Architecture Fit

基线：`main @ 16c06c04`，调研日期 2026-12-04；实现前需重新搜索，不把旧 PRD 的目标描述当作现状。

| 现有边界 | 核实的实现与复用点 | 本次变化 |
|---|---|---|
| `core/agent/memory/` | `protocols.py`、`memory_loader.py`、`skill_distillation.py`、`_composition.py` 已有事实、草稿和目录式注入；分词仅提取英文数字，skill 零分也可能入 top-k；`MemoryConfig.auto_promote` 默认仍为 `True`。 | 扩展 loop 精确作用域和版本读取，修正中文/正分过滤；将 `auto_promote` 默认改为 `False` 并保留旧配置字段兼容；保留既有手写 skill 的按需读取。 |
| `agent_runner_memory.py` + `agent_runner_feedback.py` | `agent_runner_memory.py` 最佳努力保存短期记录；`agent_runner_feedback.py`（`build_prompt`）、`run_agent_once.py`、`run_agent_execution_loop.py` 负责实际记忆读取与 prompt 注入。 | 预登记进行中 run 上下文供可选短笔记核验，保存 loop/run 关联与最小交接，接入冻结结果，不能把实现成功写成发布成功；在 `build_prompt` 注入固定版本摘要。 |
| `agent_runner_publication.py` | 前置 PRD 已移除 `_finish_implementation_publication` 中的同步蒸馏调用。 | 接入有界、无模型的交付事实事件记录与后台入队，不重新引入同步模型调用。 |
| `content_generators.py` + `agent_spec.py` | 前置 PRD 已基于 `AGENT_PROFILE_JUDGE` / `AGENT_PROFILE_GENERATE(read_only_enforced=True)` + 空 `TemporaryDirectory` 建立强只读安全生成入口与 `learning_agent` → `effective_fallback_candidates` 选择规则。 | 全机单一全局 `memory_worker` 直接复用该强只读安全生成入口，全部不满足时将后台任务标记为 `deferred`。 |
| `loop_fire.py`、`loop_create.py` | 配方和调度状态、Issue 创建、`loop/<id>` 标签；`agent-daemon` 模式上轮开放 Issue 会暂停；当前无重命名命令。 | 持久化稳定 `memory_scope_id` 与 occurrence 绑定，两个 manager 均接入记忆，但不扩大现有互斥语义。 |
| `infrastructure/memory/` | 短期摘要/详情分离，原子 I/O；工厂统一锚定主检出，短期默认用户目录。 | 复用存储与锚定入口，默认自动资产迁到用户目录；显式配置保留，新增版本/抑制关系。 |
| `infrastructure/persistence/console_store.py` | 本机 stdlib SQLite，WAL、busy timeout、`user_version`（当前 v19）就地迁移；`issue_run_control` 采用版本门外幂等建表防并行分支撞号。 | 扩展本机 schema 与待整理工作，遵循既有幂等建表/迁移约定；不使用 SQLAlchemy/Alembic，不新增 PostgreSQL 服务。 |
| `process_supervisor.py` + `console_processes.py` | `PidfileProcessSupervisor` 是无常驻监控循环的按需 pidfile 工具；现有常驻进程按 `(repo_id, kind)` 去重。 | 新增全机单一的 `RunnerProcessKind.MEMORY_WORKER`（全局保留标识去重，不按仓库重复起进程，停单仓不误杀）；错误退避留在 worker 进程内部，不引入复杂外部看门狗状态机。 |
| Console | `frontend-public` 为 Next.js；`console-loops-panel.tsx` 是 Dashboard 定时任务列表，`runtime-task-detail.tsx`（后端 `runtime_dashboard.py` + `agent_runner_console_runtime.py`）是运行详情，`lib/api/console.ts` 为客户端。 | 复用已有页面和 Sheet/Dialog，新增 loop 记忆详情与任务带入版本。`frontend-admin` 不受影响。 |

### Existing PRD Relationship

- **上游前置依赖**：[P0-BUG-20261204-163000-decouple-sync-skill-distillation-from-publication.md](P0-BUG-20261204-163000-decouple-sync-skill-distillation-from-publication.md)（前置止血项）：先行移除发布路径同步蒸馏、确立强只读安全生成契约并将 `auto_promote` 默认改为 `False`；本 PRD 在其合入 `main` 后再开工，直接复用该安全生成与配置基线落地完整后台学习闭环。
- `tasks/pending/P1-FEAT-20261201-211950-nightly-cleanup-keda.md`：独立运行任务，可作为后续 opt-in 实验素材；不修改其范围或抢占任务。
- `tasks/archive/P1-FEAT-20260626-093933-agent-runner-memory-persistence.md`：历史能力来源；当前文档明确自动草稿计数为零，不得照历史 PRD 宣称已有自动晋升闭环。
- `tasks/archive/P1-BUG-20260704-153640-agent-runner-memory-stable-anchoring.md`：沿用跨 worktree 稳定身份；本次改变默认自动资产位置，必须保留显式路径兼容。
- `tasks/archive/P2-FEAT-20260623-102437-iar-loop-scheduled-recurring-tasks.md`：沿用现有调度和配方。
- 除上述前置止血 PRD 外，当前 pending 未发现同范围 PRD；历史归档文档仅作为背景，不修改已归档需求以吸收新范围。

## 6. Recommendation

### Recommended Approach

在前置止血 PRD（`P0-BUG-20261204-163000-decouple-sync-skill-distillation-from-publication.md`）合入 `main` 的基线上，扩展现有 memory 用例、Console SQLite 与 `PidfileProcessSupervisor` 托管进程能力，一次性交付完整的后台经验学习与 Loop 持续记忆闭环（SQLite 版本库、全机单一全局 `memory_worker`、loop 跨轮交接与 Console/CLI 管理）。

Runner 无模型记录事实；执行 Agent 只按需提交短笔记；**全机单一的独立学习 worker** 负责主要整理，统一消费本机共享 SQLite 中所有已启用仓库的待整理队列（按任务对应仓库读取配置并严格按 `repository_identity + scope_id` 隔离数据），memory 用例负责有来源的版本。学习进程通过现有 `PidfileProcessSupervisor`（新增全局 `RunnerProcessKind.MEMORY_WORKER`）启停和记录 PID/日志，单次生成异常和退避留在 worker 内部循环处理，不把无常驻循环的 pidfile 工具改造成复杂外部看门狗；不得以同进程线程、await 后台协程或一次强制总结调用替代。无新 HTTP 服务或端口。生产 worktree 不作为学习的执行目录或可写挂载。

### Proposed Solution Summary (实现机制)

1. 每轮保留来源游标和稳定对象关联。提交、PR、合并、关闭、失败是不同事实；关闭可能是人工取消，不能自动等同合并交付。
2. 交付路径只做有界、无模型的结果记录和入队；入队失败不推翻交付。独立 worker 根据已有运行终态与已处理游标修复遗漏工作，缺来源时显示不完整，不伪造成功。
3. 独立学习进程读取冻结材料，复用仓库现有强只读/禁工具契约（`content_generators.py` + `agent_spec.py`）在空 `TemporaryDirectory` 中生成纯文本建议：**首选 `AGENT_PROFILE_JUDGE`（禁工具且 `read_only_enforced=true`）**，无 `judge` 时**允许降级到 `AGENT_PROFILE_GENERATE` 且 `read_only_enforced=true` + 空临时目录**（如 `codex`/`dsh`）；显式拒绝无 `read_only_enforced` 保障的 profile（如 `mcode`）。执行器优先取可选配置的 `memory.learning_agent`，未配置时按 `effective_fallback_candidates` 顺序挑选首个具备上述安全 profile 的已安装 agent；全部不满足时才标记 `deferred`。独立 cwd 或普通 `read_only=true` 声明均不单独构成安全隔离证明。
4. 新 loop memory 由 SQLite 持有 canonical revision、条目、tombstone 抑制记录和来源关系；Markdown 摘要与导出是派生产物，损坏可重建，不承担第二个权威状态。保留现有手写事实/skill 文件读取。
5. 每次启动从 SQLite 固定 revision 构建小型摘要、最新交付差异和按需文件目录；后台未完成不等待模型。执行器能按需读取只读快照，不能直接改 canonical store。
6. 初始后台并发上限 1、总执行超时 120 秒、每轮启动摘要预算不超过 2,000 tokens；当前代码库尚无面向文本的 token 估算 helper，新增一个确定性轻量本地估算函数（如按 ASCII/CJK 字符权重启发式估算），不得新增模型调用来计 token。不同模型下这是上限预算而非相同语义覆盖承诺。超出内容保留来源引用，关键未完成事项优先。

主要效果判据是交接准确、学习失败不影响交付。skill 不是每轮必经节点；没有新经验时 worker 可返回 no-op，不创建空 skill，`MemoryConfig.auto_promote` 默认改为 `false`（保留旧配置字段向后兼容），也不修改 usage_count 来制造晋升。首期不提供正式 skill 导出命令。

### Alternatives Considered (Only When Useful)

- 只追加 `memory.md`：成本低，但无法可靠表达交付状态、重启任务和并发撤回，不足以解决本次已知缺陷。
- 要求执行 Agent 每步学习，或在发布前强制总结：会把记忆维护重新加进交付职责，不符合本次已确认目标。
- 同进程后台线程：代码更少，但与调度/交付共享故障和生命周期边界；本次明确采用独立 worker，不以线程方案交付。
- 引入 LangMem/Letta/Mem0 服务：当前已有本机存储、调度与调用观测；引入会新增依赖和运维边界。仅在跨机或实际检索基准证明必要时重评。
- 不新增统一业务对象数据库。新闻链接台账可作 loop 附属文件，带 revision/hash 和来源；“已完成”仍核对真实文章和 PR。

## 7. Implementation Guide

### 7.1 Core Logic

**身份与来源**

- 现有 `repository_identity` 保持本机主检出隔离，同一主检出的 linked worktree 共用；同 URL 的不同本地 clone 不静默共用。
- `loop-state.json` 增加稳定 `memory_scope_id`，旧 loop 首次经写锁升级分配并持久化 UUID；并发初始化只能得到同一个值。删除重建默认新值；当前 `kc loop` 无重命名命令（若未来新增重命名能力则保留 `memory_scope_id`）；配方变化记录摘要，不自动沿用相冲突经验。
- occurrence 由调度管理器创建并保存，与远端 Issue URL、run id、任务参数版本绑定；标签仅作提示，不凭相同名称或 Issue 数字自动认亲。历史无可靠关联记录标记未知，允许显式导入，不补造完整历史。
- 冻结输入至少含真实 run id、仓库/loop 身份、发生阶段、SHA/PR URL、观察时间、验证结果、源材料引用及 hash；失败阶段也可整理，但只能总结已观察事实。

**事实记录与可选笔记**

- Runner 在开始执行前先在 SQLite 预登记一条 active run / occurrence 上下文记录（含 `run_id`、`repository_identity`、`scope_id`、`issue_url`），避免依赖收尾才写入的 `run_records`；并在既有阶段边界自动记录 run、SHA、PR、验证与实际结果，无需执行 Agent 重述或决定“值不值得记”。学习开关关闭或 worker 未运行时，已启用 memory 的事实交接继续可用；总开关关闭仍按原契约零 memory 读写。
- Runner 通过子进程环境变量（如 `KC_RUN_ID`、`KC_REPO_ID`）及可选 prompt 提示提供上下文；可选 `kc memory note [--repo-id <id> | --repo <path>] [--run <run-id>] --text <text> --json` 缺省可从环境继承 `run_id` 与仓库标识，只写带来源的观察，不直接激活长期规则、不覆盖人工条目；写入前必须核对预登记的 active/historical run 与仓库/loop 归属一致。执行者可记录明确纠正、临场观察或中断交接，也可不记。
- Prompt 只提供可选入口和少量触发示例；不逐步催写，不设置笔记完成率、缺笔记门禁、固定 skill 输出模板或额外总结阶段。笔记写入失败只披露，不请求执行 Agent 反复补写；记录不得夹带未经脱敏的密钥。
- 不等待整条业务链彻底结束才保存事实；学习窗口默认在一次运行结束后或出现新结果的空闲期触发。运行失败也可贡献交接，缺失独立验证时不能升级为“验证成功的方法”。

**独立学习进程与后台任务**

- 状态 `pending → running → done`，安全执行器不可用进 `deferred`；失败保存原因和 `next_attempt_at`。领取使用数据库事务与有期限 lease，重启回收过期 lease；所有提交复核 worker lease、源游标、scope epoch 和 expected revision。
- 幂等键 `(repository_identity, scope_id, source_run_id, source_event_id, operation)`。同 loop 整理串行，合并待处理任务只合并处理窗口，不丢未处理 run 的输入。每个有新材料窗口最多生成一次有效 revision，失败重试不重复生效。
- **全机单一受管进程**：沿用现有 `PidfileProcessSupervisor` 与 `RunnerProcessKind`（新增 `RunnerProcessKind.MEMORY_WORKER`），使用固定全局保留标识（如 `repo_id="__global__"`，跳过单仓 registry 校验）实现全机唯一进程登记、PID 探活、去重与日志管理；不按仓库各自起多个空闲 worker。单进程统一消费本机 SQLite 中所有已启用仓库的 `MEMORY_JOB` 队列（全局初始并发上限 1），处理单条任务时按该任务所属仓库读取配置校验 `memory.enabled` 与安全执行器；仓库已移除、禁用或关闭记忆时跳过释放，绝不跨仓库混用数据或凭据。SQLite 事务 lease 同时保证同 `(repository_identity, scope_id)` 串行推进。不把 worker 冒充另一个正在交付的 Issue。
- 故障与重启边界清晰分层：`PidfileProcessSupervisor` 保持无常驻监控循环的按需 pidfile 工具，不额外新建复杂外部退避重启看门狗状态机；单次模型错误/超时由 `memory_worker` 在常驻循环内部捕获并按 SQLite `next_attempt_at` 退避，不崩溃退出；进程级异常退出（如外部终止/OOM）由 `kc start` / `kc memory worker start` 显式重启（已运行则复用），或在 `kc daemon` 已运行时于主循环 tick 做非阻塞全局探活与按需拉活（绝不等待学习执行）。单次 `kc run` 不偷偷留下新常驻进程。
- 显式目标命令：`kc memory worker start|status|stop --json` 管理全机唯一的常驻受管进程（不要求传 `--repo-id`）；`kc memory process --once [--repo-id <id> | --repo <path>] --json` 用独立命令进程有限推进后退出（不传仓库则推进全机待处理队列，传入时仅定向推进该仓库，同时作为无常驻环境及 Windows 下的显式推进入口）。两个入口共用 lease 和处理规则，不复制学习实现。
- worker 崩溃/超时仅回收其自己的生成子进程，不能终止 Runner、审查器或其他仓库进程。停止单仓库常驻进程（`stop_repository_persistent_processes` / `kc stop <单仓>`）**不误杀**全机 `MEMORY_WORKER`，避免影响其他已启用仓库；仅在停止全部仓库且无其他运行中仓库，或用户显式执行 `kc memory worker stop` 时收尾该全局进程；待处理任务和事实保留。
- 权限与进程边界分别验证：后台整理复用 `content_generators.py` + `agent_spec.py` 的强只读契约，在空 `TemporaryDirectory` 中执行——首选 `AGENT_PROFILE_JUDGE`（禁工具 + `read_only_enforced=true`，如 `claude`/`codebuddy`/`qoder`/`pi`），无 `judge` 时允许降级到 `AGENT_PROFILE_GENERATE` 且 `read_only_enforced=true` + 空临时目录（如 `codex`/`dsh`）；显式拒绝无 `read_only_enforced` 保障的 profile（如 `mcode`）。执行器选择优先读可选 `[agent_runner.memory] learning_agent`（及预设），未配时按 `effective_fallback_candidates` 顺序选取首个具备安全 profile 的已安装 agent，不死绑该次 run 的 `successful_agent`；全部不满足则标记 `deferred` 并展示原因。worker 仅通过 memory 用例应用内部更新，其模型子进程不能获得业务 worktree 可写路径、Git 发布凭据或发布工具；单独 PID、cwd、普通 `read_only=true` 字段均不构成权限限制。
- 连续失败在 worker 内部自动退避，不无限调用；默认每个窗口自动重试最多 2 次，之后 `deferred` 等明确推进。记录调用次数、实际执行器、耗时与已知费用，不把未知费用记零。
- 后台学习不调用 `push`、PR、恢复或 worktree 清理用例，不能将业务工作树脏改动自动提交。前置止血 PRD 已移除 publication 中同步蒸馏路径，本 PRD 接入后台事实入队，普通任务也走后台草稿。

**读取、纠正与删除**

- 确定性事实即时可用，AI 摘要可滞后；启动时合并 `summary.covered_event_cursor` 之后的有界结果，标注覆盖范围。材料缺失不推进已覆盖游标。
- 同 loop 精确读取，相关项目手写事实/skill 复用现有目录注入；自动项目经验保持 `candidate`，不自动跨 loop 激活。关键词检索支持中文并排除零相关分；排序稳定，长度预算内优先规则和未完成项。
- 自动条目状态 `candidate/active/disabled/deleted/superseded`，人工来源另外标记。人工更正是新 revision，旧内容被替代；AI 更新不能覆盖人工条目。内容携带来源、适用条件和观察时间。
- PATCH/DELETE 必带 `expected_revision`。冲突返回 409，客户端保留用户编辑并要求刷新；不得静默 last-write-wins。
- 逻辑删除采用「事件游标防重放 + 结构化 tombstone 防语义复活」双层机制，不靠单一事件 hash 误杀同事件里的其他有效条目：
  - 已消费的 `MEMORY_EVENT` 由 `covered_event_cursor` 和事件幂等记录阻止重复整理；
  - 逻辑删除在同一事务写入 tombstone（含 `suppression_id`、`deleted_entry_id`、`entry_summary`、`source_event_ids`、`epoch`）并递增 `scope.epoch`；worker 提交旧 epoch 必须失败并重新加载，后续学习 prompt 注入有效 tombstones 作为明确的禁止恢复负向约束，且对同来源事件的再归类/显式重放做硬拦截。清除待处理派生引用并使新上下文排除内容；用户显式人工新增不受自动抑制限制；重置全部记忆需独立确认并抑制此前材料自动重建。
- 逻辑删除不宣称物理清除日志和备份。整轮暂停使用则仍可记录事实，暂停学习则不调用模型；`memory.enabled=false` 保持现有总开关的零记忆读写语义。

**存储兼容与执行能力**

- 默认自动记忆统一在 `~/.kedacode/memory/<repository_identity>/`，loop Markdown/只读快照在其下 `loops/<scope_id>/`。UI 只显示逻辑身份和可选诊断路径。
- 现有 `base_dir/skill_drafts_dir/promoted_skills_dirs` 显式自定义继续有效。仅现有默认自动资产使用用户状态目录；无法区分是否显式填默认字符串时先兼容读取两处、去重并标明来源，不自动搬移或删除。
- 所有新自动资产先采用本机默认，旧草稿只读展示为 legacy candidate；`MemoryConfig.auto_promote` 默认改为 `false`（保留既有字段避免旧配置报错）。手写项目约定和 skill 继续从原配置位置按原语义读取；不覆写安装在 Agent 工具目录的 skill。
- 平台能力：存储、查看、编辑和 `kc memory process --once` 无常驻推进支持现有可运行平台；macOS/Linux 通过现有 `PidfileProcessSupervisor` 启动独立常驻 worker。Windows 不新增依赖 POSIX 的后台常驻进程支持，未支持的常驻入口按现有约定明确拒绝且保留 pending。
- 时间：数据库与 API/CLI JSON 为 UTC 带偏移；人读 CLI 按执行机器本地时区，Web 按浏览器本地时区。无时区日志行前缀不猜测换算。

**拟新增 CLI/API 契约（均为目标态，当前不存在）**

- `kc memory` 仓库级子命令统一支持 `--repo-id <id>` 与 `--repo <path>`（与 `kc run` 一致，便于隔离临时仓库直接通过真实 CLI 验证）；全机学习进程命令不绑定单仓：
  - `kc memory show [--repo-id <id> | --repo <path>] [--loop <name>] --json`：摘要、revision、来源覆盖、使用/学习开关、待处理状态；不传 loop 只列项目原有事实与候选草稿，明确无普通任务全量自动学习。
  - `kc memory update [--repo-id <id> | --repo <path>] --loop <name> --entry <entry-id> --expected-revision <n> --text <text> --json`：更正条目；`set` 管理 `learning_enabled/use_enabled`；`disable` 停用；`delete` 逻辑删除；`note` 写入可选短笔记；`process --once [--repo-id <id> | --repo <path>]` 有限推进（不传仓库则消费全机待处理队列）；`worker start|status|stop` 管理全机单一常驻进程（无需 `--repo-id`）；均提供 `--json`。（正式 skill 导出命令首期裁剪，见 §11。）
- 以上命令沿用 `cli_exit_codes.py` 现有退出码：0 成功、2 用法、3 未找到、4 不允许、5 版本冲突；`kc schema --json` 同步，错误走现有 envelope。新操作不得借用发布、Issue 标签和 ready 队列入口。
- 后端 HTTP 路由器挂在 `app.py` 的 `/api/v1` 前缀下，完整路径为：
  - `GET /api/v1/agent-runner/console/loops/{loop_id}/memory`
  - `PATCH /api/v1/agent-runner/console/loops/{loop_id}/memory/entries/{entry_id}`（更正/停用）
  - `DELETE /api/v1/agent-runner/console/loops/{loop_id}/memory/entries/{entry_id}`（逻辑删除）
  - `PATCH /api/v1/agent-runner/console/loops/{loop_id}/memory/settings`（修改学习/使用开关）
  前端客户端沿用 `BASE_PATH="/v1/agent-runner"`（内部 `client.ts` 自动拼接 `/api`）。所有写操作必带 `expected_revision`，复用既有 Console 访问与 `LoopbackRequestGuardMiddleware` 保护。
- HTTP 决不接受任意物理目录或 repository_identity 来绕过解析；后端从 loop 注册记录解析仓库和 scope。不存在返回 404，冲突 409，无权沿用既有保护错误。
- 任务详情读取某次运行的 memory snapshot，扩展后端 `runtime_dashboard.py` / `agent_runner_console_runtime.py` 与前端 `runtime-task-detail.tsx` DTO；不能展示“当前最新摘要”冒充当时带入内容。GET 返回 `revision/summary/entries/source_coverage/last_outcome/learning_status/pending_count/machine_scope/worker_status/settings`，敏感原始材料不整段进列表响应。

### 7.2 Change Impact Tree

文件列表是当前起点；新增文件名为拟议，实现前依 §7.3 检索并优先复用已有职责，不机械拆文件。

```text
.
├── Infrastructure
│   ├── src/backend/infrastructure/persistence/console_store.py [修改]
│   │   【总结】在现有本机迁移与事务能力中注册记忆表（遵循既有幂等建表/版本迁移约定）。
│   ├── src/backend/infrastructure/persistence/console_store_memory.py [新增]
│   │   【总结】定义 SQLite 表结构并组合持久化 mixin，保留 `SqliteConsoleStore` 现有装配入口。
│   ├── src/backend/infrastructure/persistence/console_store_memory_scope.py + console_store_memory_revision.py [新增]
│   │   【总结】分别保存 loop/run/event/view/settings 状态与 revision CAS/tombstone 抑制。
│   ├── src/backend/infrastructure/persistence/console_store_memory_jobs.py + console_store_memory_rows.py [新增]
│   │   【总结】分别保存 worker job lease/retry 与 SQLite 行映射，单个模块保持在文件行数上限内。
│   ├── src/backend/infrastructure/memory/adapters.py [修改]
│   │   【总结】复用旧文件读取并输出用户目录内的只读快照。
│   ├── src/backend/infrastructure/config/agent_runner_settings_models.py + config.toml [修改]
│   │   【总结】新增可选 `memory.learning_agent` 配置；`auto_promote` 默认改为 `false` 且保留旧字段兼容。
│   └── src/backend/infrastructure/console/process_supervisor.py [修改]
│       【总结】登记 `memory_worker` 的独立进程、日志与精准退出回收，不新增外部看门狗循环。
├── Core
│   ├── src/backend/core/shared/models/agent_runner_config.py [修改]
│   │   【总结】同步 `MemoryConfig` 默认 `auto_promote=False` 与可选 `learning_agent`。
│   ├── src/backend/core/shared/interfaces/runner_console.py [修改]
│   │   【总结】在 `RunnerProcessKind` 中新增全机全局 `MEMORY_WORKER`（区别于单仓常驻进程，避免被单仓停止误杀）。
│   ├── src/backend/core/agent/memory/protocols.py [修改]
│   │   【总结】定义交接、版本、tombstone 抑制与后台处理契约，避免另建通用记忆框架。
│   ├── src/backend/core/agent/memory/memory_loader.py [修改]
│   │   【总结】组合固定 loop revision 与项目目录，修正中文和零分检索，新增轻量本地 token 估算 helper。
│   ├── src/backend/core/agent/memory/skill_distillation.py [修改]
│   │   【总结】基于冻结证据与有效 tombstones 生成更新建议，保留现有格式验证。
│   ├── src/backend/core/use_cases/agent_runner_memory.py [修改]
│   │   【总结】预登记 active run 上下文，无模型记录真实事件与采用版本；接受可选短笔记。
│   ├── src/backend/core/use_cases/agent_runner_feedback.py + run_agent_once.py + run_agent_execution_loop.py [修改]
│   │   【总结】在 `build_prompt` 与执行入口接入固定 loop revision 注入，并向子进程透传 `KC_RUN_ID`/`KC_REPO_ID`。
│   ├── src/backend/core/use_cases/agent_runner_skill_distillation.py [修改]
│   │   【总结】将生成执行迁到受 `read_only_enforced` + 空目录约束的后台工作，并按配置/fallback 链选择安全执行器。
│   ├── src/backend/core/use_cases/agent_runner_publication.py [修改]
│   │   【总结】在前置 PRD 已移除同步蒸馏的基线上，只发出有界交付事实事件与后台入队。
│   ├── src/backend/core/use_cases/loop_fire.py + loop_create.py [修改]
│   │   【总结】保存稳定 `memory_scope_id` 与 occurrence，并绑定真实 Issue。
│   ├── src/backend/core/use_cases/run_agent_daemon.py [修改]
│   │   【总结】在已运行 daemon tick 内按需对全局 `memory_worker` 做非阻塞探活/拉活，不在 tick 内执行学习。
│   ├── src/backend/core/use_cases/console_processes.py [修改]
│   │   【总结】支持全局单一 `RunnerProcessKind.MEMORY_WORKER` 启停与去重（跳过单仓校验，停单仓不误杀）。
│   ├── src/backend/core/use_cases/runtime_dashboard.py [修改]
│   │   【总结】在运行时任务详情 DTO 中聚合该次运行采用的固定记忆版本快照。
│   ├── src/backend/core/use_cases/loop_memory_worker.py + loop_memory_worker_process.py [新增]
│   │   【总结】分层实现全机单一常驻处理循环与 CLI 进程入口（消费全部已启用仓库队列、按仓选安全执行器、内置错误退避），与 `--once` 共用持久 lease 与记忆规则。
│   └── src/backend/core/use_cases/loop_memory.py [新增]
│       【总结】集中读取、纠正、停用、tombstone 抑制与受限自动采用规则。
├── Engines
│   ├── src/backend/engines/agent_runner/persistence/loop_state_json.py [修改]
│   │   【总结】在既有锁与原子持久化中保存稳定 `memory_scope_id`。
│   ├── src/backend/engines/agent_runner/factories/content_generators.py [修改]
│   │   【总结】复用 `AGENT_PROFILE_JUDGE` / `AGENT_PROFILE_GENERATE(read_only_enforced=True)` + 空 `TemporaryDirectory` 暴露后台安全生成入口。
│   └── src/backend/engines/agent_runner/factory_repository_resolver.py [修改]
│       【总结】统一解析默认与旧记忆位置，不按临时 worktree 锚定。
├── API
│   ├── src/backend/api/routes/agent_runner_console_loops.py [修改]
│   │   【总结】通过 core 用例暴露 `/api/v1/agent-runner/console/loops/{loop_id}/memory*` 受保护接口。
│   ├── src/backend/api/routes/agent_runner_console_runtime.py [修改]
│   │   【总结】透出运行详情中的历史记忆版本快照字段。
│   ├── src/backend/api/cli_registry.py + cli_process_display.py [修改]
│   │   【总结】在 `kc start`/`kc stop --all` 与进程展示中识别全局 `MEMORY_WORKER`（单仓 `kc stop` 不误杀）。
│   └── src/backend/api/cli_typer_memory.py + cli_parsed_commands/memory.py + cli_typer_app.py + cli_parser*.py + cli_schema.py [新增/修改]
│       【总结】按仓库现有 Typer + Parser 分层注册 `kc memory` 子命令树（支持 `--repo-id`/`--repo`）并同步 `kc schema --json`。
├── Frontend
│   ├── frontend-public/components/dashboard/console-loops-panel.tsx [修改]
│   │   【总结】定时任务行提供查看记忆入口，不改变触发与启停动作。
│   ├── frontend-public/components/dashboard/loop-memory-sheet.tsx [新增]
│   │   【总结】复用 Sheet/Dialog 展示摘要、来源、开关、更正与冲突。
│   ├── frontend-public/components/dashboard/runtime-task-detail.tsx [修改]
│   │   【总结】展示本轮固定记忆版本与来源覆盖。
│   └── frontend-public/lib/api/console.ts + types.ts [修改]
│       【总结】同步请求路径、版本冲突和 DTO。
├── Tests
│   ├── tests/test_agent_runner_skill_distillation.py [修改]
│   │   【总结】覆盖 `read_only_enforced` 能力选择、后台失败与不污染交付。
│   ├── tests/test_agent_runner_memory.py + test_loop_fire.py [修改]
│   │   【总结】验证跨轮关联、滞后结果、隔离、笔记归属和兼容。
│   ├── tests/test_console_memory_store.py [新增]
│   │   【总结】验证 SQLite 升级、CAS、lease、并发撤回与 tombstone 重放抑制。
│   └── tasks/evidence/P1-FEAT-20261204-110547-kc-loop-memory-background-learning/scripts/rv2_real_entry.py + rv3_manage_through_console.mjs [真实入口证据]
│       【总结】通过真实 CLI、生产 Console/API/SQLite 与浏览器父级交互执行受控 RV；脚本留在 evidence/scripts，不进入代码 diff。
└── Docs
    ├── docs/guides/agent-runner.md [修改]
    │   【总结】替换同步学习语义，解释作用域、安全执行器选择、成本、恢复和逻辑删除。
    ├── docs/getting-started/installation.md [按需修改]
    │   【总结】在既有平台表中核对 memory 命令支持范围，不新建重复说明。
    ├── src/backend/engines/agent_runner/templates/skills/kedacode-operator/SKILL.md [修改]
    │   【总结】路由新增 memory 管理并同步 references/loop.md 与 triage.md。
    └── mkdocs.yml [按需修改]
        【总结】沿用现有指南导航，新增长期页面时才增加导航。
```

### 7.3 Executor Drift Guard

| 检查 | 命令 | 期望与失败时先查 |
|---|---|---|
| 同步调用遗留 | `rg -n '_try_distill_skill_after_success|_generate_skill_candidate' src/backend` | publication 内不再执行模型；先查恢复发布路径和普通任务。 |
| 身份与默认路径 | `rg -n 'short_term_repository_identity|_anchor_memory_config|memory_scope_id' src/backend` | 单一解析入口；先查 factory 与 loop JSON 升级。 |
| UI 路由与保护 | `rg -n 'console/loops|loopback|expected_revision' frontend-public src/backend/api` | UI 使用既有 BASE_PATH 与真实保护；避免重复 /v1 前缀。 |
| 进程生命周期 | `rg -n 'MEMORY_WORKER|memory_worker|start_runner_process|stop_repository_persistent_processes' src/backend` | 只通过 `PidfileProcessSupervisor` 管理 PID，执行与调度不等待模型；停止一类进程不误杀其他进程。 |
| 安全执行器能力 | `rg -n 'read_only_enforced|AGENT_PROFILE_JUDGE|learning_agent' src/backend config.toml` | 后台学习只走 `judge` 或 `generate(read_only_enforced=True)` + 空目录；无强只读保障者进 `deferred`。 |
| 所有触发者 | `rg -n 'fire_loop|run_agent_until_committed|_finish_existing_commit_publication|build_prompt' src/backend` | 两种 manager、恢复与普通任务无同步旁路；`build_prompt` 统一走固定 revision 注入。 |
| 旧自动晋升误用 | `rg -n 'usage_count|success_count|auto_promote' src/backend docs/guides/agent-runner.md` | 不以推荐或进程成功增加采用成功率。 |

### Risk Classification Register

| change point | tier | decisive dimension/override | intervention | oracle/gate |
|---|---|---|---|---|
| 发布解耦、后台权限及持久 lease/schema | R3 | 工具写入边界、重复处理和持久状态 | 决策一 + 强负控 | rv-1 |
| loop 身份、跨轮事实与固定版本 | R2 | 跨副本持续状态及兼容 | 决策二 | rv-2 |
| 更正/删除抑制、自动采用和 UI 写入 | R3 | 并发撤回、错误经验重新生效 | 决策三 + 强负控 | rv-3 |
| 中文检索、文档与机器输出 | R1 | 有限可逆改动 | 执行器 + 判别断言 | rv-2/rv-3 附加断言 |

三条高风险 oracle 是同一“产生—消费—撤回”闭环；没有另加第四条独立高风险目标。

### 7.4 Flow Or Architecture Diagram

```mermaid
flowchart LR
    FIRE["现有 Loop 触发"] --> READ["固定记忆版本与上轮结果"]
    READ --> RUN["现有 Agent / 验证 / 发布"]
    RUN --> FACT["冻结真实交付事件"]
    FACT --> END["交付状态收尾"]
    FACT --> QUEUE["SQLite 待整理记录"]
    QUEUE --> WORKER["独立学习 worker 进程"]
    SUP["PidfileProcessSupervisor / kc start / daemon 探活"] -. "启停与探活，不跑学习" .-> WORKER
    NOTE["执行 Agent 可选短笔记 (校验 active run)"] -. "不构成交付门禁" .-> QUEUE
    WORKER --> SAFE["judge 或 read_only_enforced generate + 空目录 / 不可用则延期"]
    SAFE --> APPLY["复核 lease / epoch / revision / tombstones"]
    APPLY --> REV["Canonical memory revision"]
    REV --> READ
    UI["Console / CLI 更正与停用"] --> APPLY
```

### 7.5 ER Diagram

本机 Console SQLite 就地迁移，遵循 `console_store.py` 既有迁移与建表约定（当前 `user_version = 19`；注意本机共享库并行分支撞号风险，新表可沿用 `issue_run_control` 的幂等建表实践）；不生成 Alembic migration。新表和索引需在建表 SQL/代码中写明中文注释，迁移复用现有事务和备份约定。

```mermaid
erDiagram
    MEMORY_SCOPE ||--o{ MEMORY_EVENT : records
    MEMORY_SCOPE ||--o{ MEMORY_JOB : queues
    MEMORY_SCOPE ||--o{ MEMORY_REVISION : versions
    MEMORY_REVISION ||--o{ MEMORY_ENTRY : contains
    MEMORY_SCOPE ||--o{ MEMORY_SUPPRESSION : tombstones
    MEMORY_ENTRY }o--o{ MEMORY_EVENT : cites
    MEMORY_SCOPE {
        string repository_identity PK
        string scope_id PK
        integer revision
        integer epoch
        boolean learning_enabled
        boolean use_enabled
    }
    MEMORY_EVENT {
        string event_id PK
        string run_id
        string issue_url
        string outcome
        string source_hash
        string observed_at
    }
    MEMORY_JOB {
        string dedupe_key PK
        string status
        string source_cursor
        string lease_token
        string lease_until
        string next_attempt_at
    }
    MEMORY_REVISION {
        string scope_id PK
        integer revision PK
        string covered_event_cursor
        string summary
    }
    MEMORY_ENTRY {
        string entry_id PK
        string content
        string state
        string origin
        string supersedes_id
    }
    MEMORY_SUPPRESSION {
        string suppression_id PK
        string scope_id
        string deleted_entry_id
        string entry_summary
        string source_event_ids
        integer epoch
        string created_at
    }
```

逻辑实体不是必须六张物理表的要求：允许在现有 SQLite 中合并版本 payload 和 entry JSON（另加轻量的 active run 关联记录供 `kc memory note` 核验），前提是事务、唯一键、查询和撤回 oracle 全部成立。工作项、版本和 suppression tombstone 不允许双写文件形成第二事实源。防重放由 `covered_event_cursor` + 事件幂等表负责，`MEMORY_SUPPRESSION` 只作条目级结构化 tombstone（注入学习 prompt 负向约束并拦截同源重放），避免误杀同一事件支撑的其他条目。引用关系必须能定位支持某条记忆的事件；不要求删除原始日志。

### 7.6 Realistic Validation Plan (Oracle 块)

实施前先写判别脚本并在旧版本跑红；所有临时 RV 脚本放 `tasks/evidence/<本PRD文件名去扩展名>/scripts/`，不进入代码 diff。§9 执行结果目前均未产生。

```yaml
- id: rv-1
  behavior: 执行 Agent 不提交学习笔记，文章进入发布流程；独立学习进程输出错误、尝试写文件或被中断。
  expected: Runner 仍自动保存真实结果，交付不等待学习；学习失败或停止不影响执行与调度进程，业务目录保持干净，worker 重启后接续且不重复应用。
  real_entry: "隔离临时仓库中执行 uv run kc run --repo <临时仓库> --issue <真实建号或边界桩号> --direct-pr；由 PidfileProcessSupervisor / kc memory worker start 启动独立常驻 worker，或用 kc memory process --once --repo <临时仓库> 独立进程推进"
  mock_boundary: "仅 GitHub 外部响应和 Agent CLI 可用 tests 下 fixture；本地真实 Git/worktree、CLI 编排、SQLite、worker OS 进程及 PidfileProcessSupervisor、结果读取必须真；明确标为 controlled real-entry sandbox，不声称真实 GitHub 发布"
  tier: R3
  reviewer: verifier
  test_layer: sandbox
  required_for_acceptance: true
  critical_value_source: "CLI 真实返回的 run/Issue 关联与 git rev-parse HEAD；后台工作项引用同一来源 SHA，禁止脚本重建最终状态"
  must_cross: "kc run → 预登记 active run → 提交/发布用例 → 真实 SQLite commit → 独立 OS 进程 worker 领取 → judge / read_only_enforced generate 能力边界 → CAS/lease 提交 → 新进程 kc memory show --repo"
  forbidden_bypasses: "禁止直接调 distill helper 代替 CLI、以线程冒充独立进程、补写 Agent 笔记后才放行；禁止 fake memory store、预填成功终态、把生产目录当学习 cwd 或只检查普通 read_only 标志"
  fresh_state_probe: "从受管状态确认 worker 与 Runner/daemon 的 PID、启动身份不同；在 worker 阻塞时停止/外部终止它，Runner 和调度仍推进。重启后新的 CLI/SQLite 读状态，无 Agent 笔记仍有真实结果；git status 为空，同源事件不重复应用；无有用经验允许 no-op/零 skill 产物"
  final_tree_evidence: "rv-1-unsafe-profile.txt 记录实际 SubprocessContentGenerator 的 read_only-only 故障注入红控和生产拒绝绿测；rv-1-background.txt 记录最终实现 tree、fixture hash、实际命令和进程退出；后台入口/权限/持久化改动后重采"
  negative_control: "用实际 SubprocessContentGenerator 配置 mcode 类仅声明普通 read_only 的 generate fixture；先在隔离验证子进程故障注入绕过安全 profile 选择，证明拒绝断言会红，再运行未注入生产路径确认拒绝执行器。端到端 worker 故障在外部进程边界注入，不加生产故障开关"
  expected_fail: "故障注入后 unsafe profile 被调用，拒绝断言非零退出；未注入时执行器不被调用并标记 deferred。另验证旧版 CLI 缺少 worker 管理入口，重启后任务不丢失且不重复应用"
- id: rv-2
  behavior: 同一个 loop 在不同工作副本连续运行；上轮已发布、只提交未发布、摘要未整理三种状态分别出现。
  expected: 新一轮带入对应交接并区分三种状态；上轮仍开放时沿用原有暂停规则，摘要落后时补入真实结果，不重复把未发布内容当成已完成。
  real_entry: "通过 kc loop 注册/触发真实 recipe；不同 git worktree 的 kc run 消费两轮，启动 Agent CLI fixture 捕获收到的 prompt；Console 定时任务生产入口打开记忆详情"
  mock_boundary: "外部 GitHub/Agent 可控 fixture；scope 分配、loop manager、JSON/SQLite、prompt builder、API 和前端必须真实。不得向 prompt/前端注入预制摘要"
  tier: R2
  reviewer: human
  presentation: "rv-2-loop-memory.png，real user flow（外部 Agent/GitHub 为 fixture）；与目标 SVG 的详情态并排；约十秒自验：看上轮发布状态与摘要覆盖是否相符"
  test_layer: e2e
  required_for_acceptance: true
  critical_value_source: "生产 loop 注册结果的 scope、触发返回的 Issue URL 和 CLI 捕获的真实 run；不同 worktree 共享相同主检出身份"
  must_cross: "loop 触发 → occurrence/Issue 绑定 → 执行终态 commit → 下一轮真实 prompt → Console API → 生产 Sheet"
  forbidden_bypasses: "禁止同目录两次内部调用模拟跨副本、只凭 loop 标签认亲、直接调用摘要构建函数、关闭开放任务检查或把关闭等同合并"
  fresh_state_probe: "新 CLI/浏览器会话确认固定 revision、未完成事项和 coverage；同名重建/不同 clone 不继承；总开关关闭无新记忆读写；中文非相关候选不入 prompt"
  final_tree_evidence: "rv-2-loop.txt 与 rv-2-loop-memory.png 绑定最终 tree 和场景 manifest；身份/触发/注入/API 改动后重跑"
  negative_control: "旧版无 loop 绑定和跨轮交接，第二个真实 worktree 的 prompt 缺预期关联；不得手动补上下文让测试绿"
  expected_fail: "第二轮缺上轮结果或错误认作已发布，断言失败"
- id: rv-3
  behavior: 在 kc 中纠正、停用或删除一条经验，再运行同一个及另一个同名 loop，并重启后台。
  expected: 页面和后续上下文反映新版本；停用或删除内容不再被带入，也不会被旧材料自动恢复；其他 loop 不受影响，记忆内容不写入业务仓库。
  real_entry: "just run all 后进入 Dashboard 定时任务 → 记忆 Sheet → 编辑/停用/删除；后台存在旧 revision 工作时保存，随后新浏览器和下一轮 kc run 读取"
  mock_boundary: "仅外部执行器输出可 fixture；浏览器、客户端 BASE_PATH、真实 API 保护、SQLite 事务、后台应用和新轮次读取都不能 mock"
  tier: R3
  reviewer: human
  presentation: "rv-3-memory-edit.png、rv-3-memory-conflict.png 与专录 demo-loop-memory.mp4；real user flow，明确外部 fixture 边界；与目标 SVG 的编辑/冲突态配对"
  test_layer: e2e
  required_for_acceptance: true
  critical_value_source: "从真实 Sheet 取得 loop/entry/revision，原样编辑和提交；从浏览器网络记录获取实际 URL、method、expected_revision"
  must_cross: "生产 Dashboard → Sheet/Dialog → 既有客户端/proxy → canonical memory API/保护 → SQLite commit/epoch → 旧 worker 提交拒绝 → 新浏览器与下一轮 prompt"
  forbidden_bypasses: "禁止直接 PATCH API 冒充 UI 验证、预灌 UI 状态、重建 entry id、复用写请求内存作为持久化证据、忽略冲突或绕过 loopback 保护"
  fresh_state_probe: "新会话看到更正/停用；重启并重放旧材料后已删内容仍不出现；另一个 scope 保持原值；旧 revision 写入 409 且编辑文本保留；非法来源写入被现有保护拒绝"
  final_tree_evidence: "rv-3-baseline.txt 和 rv-3-storage-regression.txt 绑定排除 PRD/证据目录后的实现指纹；rv-3-memory-management.txt 与截图保留模块拆分前的真实生产 UI 操作，完整生产 UI/worker 生命周期尚未在最终 split tree 重跑。"
  negative_control: "先在已提交基线 ace6fb91 的隔离工作树真实运行 `kc memory show --repo-id rv3-fixture --loop rv3-fixture-loop --json`，缺少 memory CLI 时预期返回 2；另用真实生产 Dialog 保留旧 expected_revision，在真实 CLI 将 canonical revision 推进后提交 stale PATCH。不得增加生产故障开关。"
  expected_fail: "基线输出 `No such command 'memory'.` 且非零；若 CAS 缺失，stale PATCH 会成功并覆盖新 revision，旧输入草稿不会得到 409 冲突反馈。"
```

**执行命令与分工**

- 普通本地验证默认运行 `just test`，不运行 `just test all`；**按 `docs/ai-standards/testing.md` 约定，不得把 `just test` 退出码单独作为验收判据（热工作树 `--testmon` 可能 0 tests ran 仍返回 0）**，必须同时执行带 `--no-testmon` 的定向测试并记录非零用例数：`uv run pytest tests/test_agent_runner_skill_distillation.py tests/test_agent_runner_memory.py tests/test_loop_fire.py tests/test_console_memory_store.py -q --no-testmon`（最后一个为待新增测试）。
- 前端 `pnpm --dir frontend-public typecheck`、`pnpm --dir frontend-public build`；生产流 `just e2e tests/console-loop-memory.spec.ts`，遵循独立 E2E 包 README，包内使用 npm。
- SQLite 迁移用旧库样本升级、重复打开和回滚到旧二进制的兼容读取验证；先备份，不承诺自动降级 schema。不使用 Alembic heads 冒充本机 SQLite 验证。
- 无凭据时 controlled sandbox 是必需产品证据；真实模型/GitHub 为 opt-in，需用户授权的专用测试仓库，不修改已有业务 Issue。记录实际输出和失败，不追求指定成功序列。
- live effect experiment：科技新闻与 nightly 修复各至少记录连续 3 轮有记忆观察；可获得同样输入时做有/无记忆配对，否则明确非配对、不可归因。统计后台成本、重复工作、人工接管和交付结果，不设无依据节省门槛，也不为了得到好结果反复重跑。
- 失败先查 scope 解析、状态目录、fixture 是否触发真实 CLI、Console base path、daemon lease，再判断产品缺陷；验证工具不可用为 INCONCLUSIVE，不是 PASS。独立 verifier 最多两轮，仍受阻按仓库阻塞归档流程记录。

### 7.7 Low-Fidelity Prototype

目标资产：[Loop 记忆详情、编辑与冲突静态草图](../../docs/prototypes/kc-loop-memory/index.html)，图像 `docs/prototypes/kc-loop-memory/assets/target.svg`；来源记录位于 `docs/prototypes/kc-loop-memory/assets/target.source.md`。它基于现有 `console-loops-panel.tsx` 和任务详情，表示新增详情区域，不复制产品侧栏或创建独立管理中心。

验证层级：**设计草图，静态示意，不是 component preview，也不是生产验证**。包含：详情摘要、来源与学习状态；编辑与学习/使用开关；409 冲突保留文本、刷新后重新保存。浏览器检查受当前工具能力限制未完成；实施前须补齐真实交互原型（复用生产组件）和 Hub 桌面/窄屏检查，再用相同状态、主题和视口配对生产截图。静态 SVG 不能代替这些证据。

### 7.8 Interactive Prototype Change Log

No interactive prototype file changes in this PRD. 新增的是静态目标草图与说明，已登记现有 Hub 为概念原型；不声称交互验收完成。

### 7.9 External Validation

| Topic | Source | Checked On | Relevant Finding | Impact On Recommendation |
|---|---|---|---|---|
| 延迟整理 | [LangMem reflection.py](https://github.com/langchain-ai/langmem/blob/main/src/langmem/reflection.py) | 2026-12-04 | 本地优先队列、按 thread 取消旧待处理任务；进程内状态。 | 借鉴合并窗口；kc 额外持久化，不能直接把线程当作重启可靠队列。 |
| 后台经验 | [Letta lettabot 配置](https://github.com/letta-ai/lettabot/blob/main/docs/configuration.md) | 2026-12-04 | Sleeptime 可按步骤或压缩事件触发，MemFS 独立版本化。 | 借鉴隔离与版本，不引入完整服务。 |
| 分层记忆 | [OpenClaw memory](https://docs.openclaw.ai/concepts/memory) | 2026-12-04 | 紧凑长期摘要和详细日志分层，后台整理并有注入预算。 | 保留摘要+来源；交付真相另由 Runner 记录。 |
| 更正历史 | [Mem0 memory/main.py](https://github.com/mem0ai/mem0/blob/main/mem0/memory/main.py) | 2026-12-04 | 提供更新、删除、过期和修改历史。 | 借鉴可修正性；撤回与重学抑制是本 PRD 的额外要求。 |

以上是上一轮已核对的一手文档/源码事实；未运行上游项目，无性能比较。kc 的具体取舍属于设计建议，不归因于上游保证。

## 8. Delivery Dependencies
- Depends on tasks/issues: #508
- Gate type: hard
- Sequence: stack

- Notes: 采用 `stack` 依赖策略：上游前置止血 PRD（移除发布路径同步蒸馏、确立强只读安全生成契约并将 `auto_promote` 默认改为 `False`）推送任务分支并开 PR 后，本 PRD 自动基于上游任务分支叠分支推进，不必等待上游合并 `main`，同时避免在同一批 publication/distillation/config 文件上冲突。核心分工与范围收敛均已获用户确认；若实现前发现细部会改变权限、范围或数据契约，单独指出具体差异再确认，不得据已有同意扩大范围。现有 nightly 任务不是前置依赖。

## 9. Acceptance Checklist

本节所有实现与验收项保持未勾选。需求草案完成不代表产品已实施；前置确认不代替终点验收。

### 9.1 人读呈递区（Human Review Surface）

最终交付生成一个本地 review bundle，包含目标图和同状态真实入口截图、关键来源和录屏，以相对链接集中打开；PR 流程另遵循仓库证据发布规则，不公开上传私人记忆。

| 步骤 | 画面上应看到什么 | 需要真实依赖？ |
|---|---|---|
| 1 | 定时任务列表打开记忆，看到本机范围、上轮发布状态、摘要覆盖与待办。 | 否；真实产品前后端及存储，外部 Agent/GitHub fixture 标注。 |
| 2 | 更正一条规则，刷新显示新版本；学习开关与使用开关可以分别操作。 | 否；必须保存到真实本机库。 |
| 3 | 制造旧版本冲突，文本保留；停用/删除后下一轮不再带入，后台重放不恢复。 | 否；后台工作与新轮次必须真实穿过产品边界。 |

专录 `demo-loop-memory.mp4`，步骤字幕标注 fixture，结果至少停留 3 秒。不得用回归 E2E 的顺带录像充数。

| # | 你要看什么（对应 oracle） | 呈递物（实现交付时回填实际路径） | 想自己复核？ |
|---|---|---|---|
| 1 | 上下轮交接与本机作用域（rv-2） | `tasks/evidence/P1-FEAT-20261204-110547-kc-loop-memory-background-learning/review.html`、`rv-2-loop-memory.png`，与 `docs/prototypes/kc-loop-memory/assets/target.svg` 并排。 | 看“上轮结果”与“未完成事项”是否区分已发布和待恢复。 |
| 2 | 更正、撤回、冲突反馈（rv-3） | `rv-3-memory-edit.png`、`rv-3-memory-conflict.png`、`rv-3-memory-management.txt`；独立演示视频仍未生成。 | 更正后刷新，确认版本递增；冲突时编辑内容仍在。 |

`review.html` 配对呈递静态设计意图与真实生产入口截图；截图均是本地 controlled fixture 验证，不进入代码 diff。RV-3 的成功编辑截图显示真实 Dialog 保存后的人工版本；按三步中文字幕录制的独立演示仍未完成，现有冲突截图证明真实 Dialog 保留草稿并收到 HTTP 409。当前 PRD 本身的审阅入口是 §1、§2；核心分工已有聊天确认，静态图不替代生产验证。

以下项不需逐项人看：rv-1 后台故障/重启/迁移的机器证据、检索边界、构建与文档门禁，交执行器和 verifier。

### 9.2 Acceptance Evidence Package

- rv-3：基线红控输出见 `rv-3-baseline.txt`，最终模块树 SQLite/API 回归为 13 passed；已有生产 UI 更正/冲突/删除截图与报告。完整 UI 重跑、worker stop/restart 和独立演示仍待完成。
- rv-1：最终模块树上的隔离 CLI、read_only-only 执行器负控与拒绝、后台权限、交付不污染、lease 与重启幂等证据已重采。
- rv-2：最终模块树上的真实独立 worktree、固定 revision、滞后状态交接与生产 Console Sheet 证据已重采。
- Predicted → Reconciled：对照 §7 风险登记、SQLite schema、API DTO、默认位置与兼容 diff；记录未预测风险。
- 对抗自检：检查学习同步旁路、显式路径覆盖、旧材料重学、中文零分、关闭等同合并等错误实现仍能否通过。
- 通用检查：测试、前端、文档与架构结果折叠；记录最终 Git tree/dirty manifest 和 fixture hash，相关代码变化即重采。

### Human-Confirmed (来自 Part A 风险地图)

- [ ] 我接受本机管理与后台接续的实际行为和持久记录边界（决策一；终点确认）。
- [ ] 我接受 loop 持续交接与普通任务兼容范围（决策二；终点确认）。
- [ ] 我接受局部经验自动使用、人工优先与可撤回行为（决策三；终点确认）。
- [ ] 我已查看 §9.1 实际产品呈递物，理解其真实入口与外部 fixture 边界。

### Architecture Acceptance

- [ ] 同步蒸馏从所有 publication 路径移除；独立 OS worker 与 Runner/daemon 分离，崩溃或停止不影响交付与调度；学习不获得业务 worktree 写权限。证据：rv-1、遗留搜索。
- [ ] API 只依赖 core，状态解析、自动采用、CAS 与抑制规则由 core 统一，不在前端复制。证据：架构检查与代码审查。

### Dependency Acceptance

- [ ] 复用 SQLite、现有进程监督器和调用观测；新增独立 worker 进程，不新增网络服务、向量库或凭据。证据：依赖 diff。
- [ ] 历史 PRD 与 pending 关系已核对；用户所有的前置框与终点框未被执行器代勾。证据：本文及 diff。

### Behavior Acceptance

- [ ] rv-1：交付不污染、无笔记可正常完成、独立 worker 阻塞/崩溃不影响执行与调度，重启可接续且无重复应用。
- [ ] rv-2：独立副本交接、身份隔离、摘要滞后结果补入、既有调度与 disabled 兼容。
- [ ] rv-3：人工更正持久化、旧写冲突、停用/删除抑制、旧材料不复活。
- [ ] 默认位置/显式自定义/历史只读兼容均有真实旧数据样本，不删除用户资产。

### Frontend Acceptance

- [ ] Console 显示独立 worker 的运行/停止/延期状态，暂停学习不等于暂停业务 loop；定时任务 → 记忆 Sheet → 编辑/停用/冲突走真实父级、Dialog、客户端和后端保护；截图标注验证层级。
- [ ] 任务详情显示当时采用版本；与最新版本有区别，不以当前摘要覆盖历史。
- [ ] 桌面/窄屏、空记忆/加载失败/待整理/不可用执行器均有明确反馈；时间按浏览器本地显示。

### Documentation Acceptance

- [ ] 更新 agent-runner 指南、CLI 帮助/schema、随包 operator skill 与相应 references；新增页面才调整 mkdocs 导航。
- [ ] 平台限制、安全执行器选择与 `deferred` 语义、逻辑删除含义、成本未知与跨机未同步均如实说明。

### Validation Acceptance

- [ ] `just test` 与带 `--no-testmon` 的定向 `uv run pytest` 均通过且记录非零用例数（不以 local 档 0 tests ran 退出码冒充验证），前端 typecheck/build 与 `uv run mkdocs build --strict` 通过；本地不额外跑 `just test all`。
- [ ] §7.6 三条 oracle 均穿过真实产品入口与持久边界，负控能判失败，证据绑定最终实现树。
- [ ] `just e2e tests/console-loop-memory.spec.ts` 或同等真实生产入口操作完成，不以 component preview 替代。
- [ ] SQLite 旧库升级、重复打开、多进程竞争、lease 接管与 tombstone 重放抑制证据齐全。
- [ ] opt-in live 不可用时明确限制并保留 controlled 产品证据；不谎称完成 live 效果试验。

### Delivery Readiness

- [ ] 全部 FR 以最终确认范围实现；未批准替代方案没有暗中进入交付。
- [ ] 三份报告按仓库约定落盘：verification-plan.md、evidence-report.md、verifier-report.md（均以 PRD stem 为前缀）；临时 RV 脚本与原始日志/截图不进代码 diff。
- [ ] §9.1 回填真实路径和可直接打开的入口；证据报告首节是同一人审导航。
- [ ] 独立 verifier PASS，完成 §13 Final Reconciliation 后随实现归档；人工空框不阻止正常归档。
- [ ] 验证确实受阻时只走显式阻塞归档，保留执行侧空框，写 Validation blocker/follow-up，不称已验收。

## 10. Functional Requirements

- FR-1：执行/验证/发布/收尾均无必须完成的 skill 沉淀节点；Runner 无模型记录事实，Agent 无笔记仍可正常交付。后台学习成功与失败均不修改交付树、不改变业务终态。
- FR-2：主要经验整理在**全机单一的独立 OS worker 进程**运行，统一轮询本机共享 SQLite 消费所有已启用仓库的队列（按任务所属仓库校验开关与安全执行器，严格隔离数据），复用现有 `PidfileProcessSupervisor` 启停与日志管理（新增全局 `RunnerProcessKind.MEMORY_WORKER`，停单仓不误杀）；失败退避留在 worker 内部循环，配合 SQLite 持久化、去重与 lease 接管，阻塞/崩溃不影响执行和调度；不新增复杂外部看门狗状态机。普通单次命令不隐式留下新常驻进程。
- FR-3：Runner 启动前预登记 active run 上下文并按稳定仓库/loop/occurrence/run 自动保存真实结果，区分提交、发布、合并、取消和失败；执行 Agent 仅可选补充带来源短笔记（校验归属），不强制逐步维护长期经验。
- FR-4：loop 下一轮固定 revision 读取摘要与未覆盖结果；摘要滞后可接续，状态缺失如实披露并按原流程处理。
- FR-5：同 loop 有来源的低风险经验自动采用；人工优先、权限与验证规则不被自动更改，跨范围保持候选。
- FR-6：来源/版本/时间可追溯，中文检索排零分，相关内容按轻量本地估算预算加载；无新经验允许 no-op；不要求每轮产出 skill，`auto_promote` 默认改为 `false` 且保留配置兼容，首期不提供正式 skill 导出命令。
- FR-7：现有 Console 与 CLI（统一支持 `--repo-id` 与 `--repo`）提供查看、更正、停用、逻辑删除及开关；并发编辑冲突保留用户输入。
- FR-8：学习/使用可独立暂停，删除与重置通过「事件游标防重放 + 结构化 tombstone」阻止旧来源和已删条目复活；历史任务采用版本可查。
- FR-9：默认自动资产在本机 kc 状态目录，同主检出 worktree 共用，不同 scope/clone 隔离，跨机未同步标明。
- FR-10：保留显式自定义路径与用户 skill；历史自动草稿只读兼容，无自动迁移删除；平台与时间契约不回退。
- FR-11：后台调用记录真实成本/耗时/失败与覆盖率，未知费用不计零；以真实任务观测验证 ROI，无虚构节省目标。
- FR-12：CLI 机器输出、schema、Console DTO、指南与随包 skill 同步；完成真实入口、负控、持久化及独立 verifier 证据。

## 11. Non-Goals

- 全部普通任务自动长期学习、跨机器自动同步、全局个人画像或跨项目知识共享。
- 首期 `kc memory export` 正式 skill 导出（后续触发条件：用户积累出稳定可复用 loop 经验且提出跨项目分享需求时再立项）与 loop 重命名能力。
- 复杂外部退避看门狗守护进程（`PidfileProcessSupervisor` 保持无常驻循环工具定位；失败退避留在 worker 进程内部）。
- 自动原始日志保留期清理、用户技能迁移覆盖、物理隐私擦除、修改现有项目权限/验证规则。
- 新独立网络记忆服务或端口、向量库、万能业务对象 schema 或新的调度系统；本 PRD 要求的本机独立 worker 进程属于范围内。
- 修复并重跑当前 ZataTree Issue #9；其现场只作为回归证据，不被本 PRD 操作。

## 12. Risks And Follow-Ups

| 风险 | 约束与处理 |
|---|---|
| 现有 `generate` 仅普通 `read_only=true`、工具仍可写（如 `mcode`） | 仅允许 `AGENT_PROFILE_JUDGE` 或 `AGENT_PROFILE_GENERATE(read_only_enforced=True)` + 空 `TemporaryDirectory`；按 `learning_agent` → `effective_fallback_candidates` 选择安全执行器，全部不满足则 `deferred`。未来沙箱支持另评。 |
| worker 独立却仍有完整工具权限 | PID 分离不能替代强只读/禁工具限制；rv-1 同时验证进程身份和实际可写边界。 |
| 可选笔记变成执行义务，或运行中途缺 run 归属记录 | Prompt、退出码和交付门禁都不得要求笔记；Runner 启动前预登记 active run 上下文并透传 `KC_RUN_ID`/`KC_REPO_ID`，rv-1 无笔记场景必须完成。 |
| 快速交付后后台任务未入队 | 由终态游标补记；已知交付不被倒改。持久层整体损坏则标明不完整，不生成伪记忆。 |
| 删除抑制误杀同事件其他条目或被换词绕过 | 拆分事件游标防重放与条目级结构化 tombstone（注入学习 prompt 负向约束 + 递增 `scope.epoch`）。 |
| AI 把一次偶然成功当长期方法 | 来源和局部范围、人工优先；不声称证明效果。项目层保持候选。 |
| 本机路径身份限制换机/换 clone | 明示本机范围；显式导入需用户选择，不按远端 URL 自动合并。 |
| 长期存储增长 | 本次无自动删除；显示体积和来源覆盖。自动保留期/物理擦除独立需求。 |
| PRD 原型未做浏览器验证 | 静态图仅锁信息结构；实现前补交互与生产对照证据，不能声称本次产品验收完成。 |
| Windows 没有现有 daemon 能力 | 保留查看编辑与 `kc memory process --once` 支持；不对未支持的后台常驻模式做跨平台承诺。 |

## 13. Decision Log

| # | 决策问题 | 选择 | 放弃/保留的方案 | 理由与状态 |
|---|---|---|---|---|
| D-01 | 用户体验 | 后台无感、kc 内部管理、loop 持续记忆与独立 worker | 同步学习写业务目录 | 用户已在后续对话明确同意核心方案。 |
| D-02 | 位置与跨机 | 推荐本机，未批准 | 跨机器作为实质替代项 | 能复用现有身份与本地存储。 |
| D-03 | 自动采用范围 | 同 loop 优先、后台负责主要维护；具体自动采用边界按默认方案保留 | 全项目自动或全人工可选 | 控制错误经验扩散且不增加日常确认。 |
| D-04 | 存储与并发 | 现有 SQLite canonical revision + CAS/epoch + 条目级 tombstone | 单文件 last-write-wins / 单一事件 hash 抑制 | 防止旧后台覆盖人工纠正，且避免删单条误杀同事件其他经验或换词复活。 |
| D-05 | 自动清理 | 本次不做 | 90 天讨论值未视为批准 | 不推导删除授权。 |
| D-06 | 范围组织与落地节奏 | 拆出独立 `P0-BUG` 前置止血 PRD 先合 `main`，本 PRD 专注完整后台学习与 Loop 记忆闭环；首期裁剪 skill 导出、外部看门狗与 loop 重命名 | 一次性大包交付全部止血与边角功能 | 用户同意拆出独立前置止血 PRD；优先最快消除发布失败，并让两份 PRD 各自保持单一目标态与清晰依赖。 |
| D-07 | 进程监督与安全执行器 | 全机单一全局 `MEMORY_WORKER`（复用 `PidfileProcessSupervisor`，退避在 worker 内部，停单仓不误杀）；复用前置 PRD 确立的 `judge` / `generate(read_only_enforced=True)` + 空目录与 `learning_agent` → fallback 链选择 | 每仓库各起一个空闲 worker / 自建外部退避看门狗 / 死绑 `successful_agent` | 共享本机 SQLite 天然适合单 worker 统一消费，省进程与运维成本且对齐真实代码能力，避免 `codex`/`mcode` 仓库卡死在 `deferred`。 |

### Final Reconciliation (Archive Only)

- Interpretation: 核心方案、全机单一 `memory_worker` 形态、前置止血 PRD 拆分与审查收敛项已通过用户确认；用户框保持原样，未代勾；细部假设和终点验收未据此宣称已批准或完成。
- Public behavior and contracts: 当前实现提供 `kc memory` CLI、`/api/v1/agent-runner/console/loops/{loop_id}/memory` API、生产 Dashboard Sheet 与任务详情中的冻结版本。API 只接受注册 loop 身份，不接受任意物理目录。`kc memory process --once` 可显式重试 deferred job；常驻 worker 默认不自动领取 deferred job。
- Related PRD status: 本 worktree 基于已发布的 #510 PRD commit `ace6fb9157c2e1056466d5c9062749f09ee56f32`；上游 #508 关系保留，不修改历史归档 PRD。用户决定空框及终点确认框均未由执行器勾选。
- Requirements and risks: 实现包含 SQLite canonical revision/lease/tombstone、loop scope 绑定、真实运行事实、隔离 OS worker、CLI/API/Console 管理和文档同步。持久化 mixin 已拆成 schema/组合、scope、revision、jobs 和 row mapping 模块，`SqliteConsoleStore` 装配入口不变。RV-1/2 与 RV-3 store/API 红绿检查已绑定当前实现指纹 `6f9efa4747ba9ff8c7a5d92b5bced19c4f460fb0afdb22bf8ab3b360ed3e7352`；RV-3 Dashboard/Sheet 截图与交互报告先于这次模块拆分，不能充当 split tree 上完整 UI 重跑。managed worker stop/restart 和独立 verifier 仍未证明。
- Reconciled differences: 静态目标图仍是设计意图；`review.html` 配对生产截图。没有录制 RV-3 成功编辑后的独立视频，也没有真实模型 live effect experiment；现有 Agent 与 GitHub 是隔离 fixture，不对外部输出和效果作声明。
- Validation blocker: 在隔离 RV-3 fixture 中，真实 `kc memory worker stop --json` 未能完成；执行环境拒绝向 managed detached PID 发信号（EPERM），后台 worker 状态仍为 `running`，因此不能证明该路径下 worker 停止后再启动。RV-3 worker 生命周期项及独立 verifier PASS 仍开放。
- Validation follow-up: 继续跟踪当前 GitHub Issue #510；在允许对该隔离 fixture 进程发信号的 host runner 中完成 `kc memory worker stop --json` → `kc memory worker start --json` → fresh `kc memory show --json`，补录重启/接续与独立演示视频，再运行独立 verifier 并按 §9 更新最终证据及本段 reconciliation。不得用现有 partial 证据声明已验收。

## Change Log

### 创建后台学习与 Loop 持续记忆需求草案
- Type: scope
- Before: 仅有对话方案和未提交的本地决策页，尚无仓库内 PRD。
- After: 定义行为、待确认选择、架构落点、静态目标草图、持久模型及真实入口验收。
- Reason: 用户明确要求产出 PRD。
- Impact: 只新增需求与评审资产，不启动业务任务或实施生产功能。
- Review: 待用户确认 §1 解读和 §2 三项选择；全部实现验收项未勾选。

### 明确独立学习进程与执行者职责
- Type: scope
- Before: 可由现有 daemon 内部后台推进；未明确排除执行者持续维护记忆，独立进程未锁定。
- After: Runner 无模型记录事实，执行 Agent 仅按需补笔记；主要整理在受管独立 OS worker 运行，skill 无必经节点、无每轮产出义务、无自动晋升。
- Reason: 用户在对话中同意该方案，并要求优化 PRD。
- Impact: 同步人审解读、分工、生命周期、CLI、影响树、流程图、FR、rv-1 进程故障隔离及无笔记/no-op 验收；不实施功能。
- Review: 核心方案已有聊天确认；用户所有空框未代勾，终点验收未完成。权限与数据细部仍供审阅。

### 对齐代码库架构契约、改为全机单一 Worker 并拆出前置止血 PRD
- Type: scope
- Before: 发布止血与完整后台学习打包在同一份 PRD 中，且按每仓库各起一个 worker；`PidfileProcessSupervisor` 被假定为自动退避重启看门狗；未复用现有 `judge`/`read_only_enforced` 契约及执行器回退选择；删除抑制用单一 `source_fingerprint`；`kc memory note` 缺 active run 预登记与 `--repo` 支持；§7.2 漏列多项真实改动点；验收缺少 `--no-testmon` 要求；包含低频 `kc memory export` 与 loop 重命名。
- After: 拆出前置止血 PRD `tasks/pending/P0-BUG-20261204-163000-decouple-sync-skill-distillation-from-publication.md` 并在顶部横幅与 §8 声明硬依赖；本 PRD 专注完整后台学习与 Loop 持续记忆闭环，采用全机单一全局 `MEMORY_WORKER`（消费全部已启用仓库的共享 SQLite 队列，停单仓不误杀，退避留在 worker 内部）；复用前置 PRD 确立的强只读安全生成契约；拆分游标防重放与结构化 tombstone；补充 active run 预登记、`KC_RUN_ID`/`KC_REPO_ID` 透传与仓库级命令 `--repo` 兼容；补全 §7.2 真实落点、本地 token 估算口径、完整 HTTP 路由、原型旁车路径与 `--no-testmon` 验收要求；首期裁剪 `kc memory export` 与 loop 重命名。
- Reason: 经 PRD 审查与用户确认，先止血消除线上交付污染，并统一改为全机单一 worker 与精准架构契约。
- Impact: 新增前置止血 PRD 并同步本 PRD 依赖与范围，不启动实现或 Git 变更；全部用户复选框保持未勾选。
- Review: 待前置止血 PRD 合并 `main` 后再按独立实现 worktree 推进本 PRD。

### 记录实现证据与验证阻塞
- Type: evidence
- Before: §9.1 与 §9.2 均将生产 UI、跨轮运行和后台生命周期证据标为待生成，§13 记为尚未实施。
- After: 回填 controlled RV-1/RV-2/RV-3 的实际证据入口；记录当前实现边界与未通过的 worker stop/restart、演示录屏及独立 verifier 检查；验收横幅设为 `⏸️ 验证阻塞`。
- Reason: 当前 runner 环境已实际执行真实 CLI、独立工作副本、SQLite、Console API 与生产页面路径，但无法对 detached worker 进程发信号，不能把不完整验证写成 PASS。
- Impact: 保留所有 Acceptance Checklist 项与用户确认项为空框，明确代码可审查但存在执行侧验证债务；归档资格需由 runner 按显式阻塞路径处理。
- Review: 执行器记录，待独立 verifier 与 runner 复核；不表示产品验收或人工接受。

### 补充真实编辑成功截图
- Type: evidence
- Before: §9.1 只有真实 HTTP 409 冲突截图，尚无成功更正后新版本持久化的静态呈递。
- After: 新增 `tasks/evidence/P1-FEAT-20261204-110547-kc-loop-memory-background-learning/rv-3-memory-edit.png`，截图来自真实 Dashboard/Sheet/Dialog 的成功编辑与同源 API PATCH。
- Reason: 尝试录制独立演示时，当前 runner 的 macOS 视频捕获/编码不可用；成功编辑结果仍可通过生产 UI 单帧截图复核。
- Impact: §9.1 人读导航增加真实编辑成功截图；不改变行为 oracle、执行项或验收结论。
- Review: controlled real-entry fixture 截图，需独立 verifier 复核；没有录制或声称 demo 视频完成。
- Notes: 图片为 ignored evidence artifact，外部 GitHub 与 Agent 边界仍为本机 fixture。

### 对齐实现影响树与当前模块路径
- Type: evidence
- Before: §7.2 指向单体 `memory_worker.py` 与 `tests/playwright-e2e/tests/console-loop-memory.spec.ts`。
- After: §7.2 指向 `loop_memory_worker.py` + `loop_memory_worker_process.py` 的实际职责拆分；生产 Console 浏览器 oracle 由 `tasks/evidence/<PRD stem>/scripts/rv2_real_entry.py` 与 `rv3_manage_through_console.mjs` 执行，脚本不进入代码 diff。
- Reason: 实现前 map check 确认 worker 已按处理循环/CLI 进程入口拆分；按用户要求，所有 RV 脚本必须保存在 evidence/scripts 并排除代码 diff。
- Impact: 只修正执行落点，不改变需求与 §7.6 oracle；Acceptance Checklist 允许同等真实生产入口操作，因此使用真实 FastAPI/Console/Chromium 操作替代不存在的 E2E spec。
- Review: 文件与符号经当前 worktree 搜索；RV-2/RV-3 已穿过真实 CLI、生产 Console/API 与持久 SQLite，仍待独立 verifier 复核。
- Notes: 后续若补入可复用 E2E spec，应遵守独立 `tests/playwright-e2e/` 包约定，不搬入 evidence/RV 脚本。

### 拆分 loop memory SQLite store 并修复文件行数门禁
- Type: implementation
- Before: `console_store_memory.py` 同时承载所有 schema、run/scope 状态、revision CAS、job lease 与行映射；`just ci-local` 的 `max-file-lines` 首个错误报告该模块 1,029 非空行，超过 1,000 上限。
- After: 保留原 `LoopMemoryStoreMixin` 与 schema 常量导出入口，将实现拆到 scope、revision、jobs、row mapping 四个职责模块；各模块均低于行数门禁。RV-1/RV-2 已在拆分后的实现树重采；RV-3 新增当前树 SQLite/API 回归记录，但完整生产 UI 与 worker 生命周期仍未闭环。
- Reason: 修复 runner 上次执行的真实 CI preflight 失败，同时控制每个持久化模块的维护规模，不改变存储契约。
- Impact: 更新 §7.2 文件职责、rv-3 最终树证据说明和当前证据包；所有 Acceptance Checklist 项维持未勾选，状态仍为 `⏸️ 验证阻塞`。
- Review: `just lint --reuse`、`just lint --full` 与 `just ci-local` 通过；`just test` 18 passed，拆分模块相关定向套件 191 passed，RV-3 基线红控返回 2 且当前 `tests/test_console_memory_store.py` 与 `tests/test_console_loops_api.py` 13 passed。严格 MkDocs 构建通过；RV-3 完整 UI 重跑、worker stop/restart 与独立 verifier 仍待完成。

### 补齐 RV-1 不安全学习执行器故障注入负控
- Type: evidence
- Before: RV-1 记录了基线缺少 `kc memory` CLI 的红控及当前隔离 worker 写入边界，但未直接证明仅声明普通 `read_only=true` 的学习 profile 会被拒绝。
- After: 使用实际 `SubprocessContentGenerator` 配置 read_only-only `generate` fixture；验证故障注入绕过 profile 选择后拒绝断言以退出码 1 失败，未注入的当前生产选择则以退出码 0 拒绝该执行器。
- Reason: 对齐 §7.6 明确要求的强只读执行器安全边界负控，证明该检查会对错误实现变红。
- Impact: 新增 RV-1 专属验证脚本与 `rv-1-unsafe-profile.txt`，更新结构化 manifest 和验证计划；不改生产代码或验收范围。
- Review: 真实 generator 入口通过；故障注入红控与当前拒绝绿测均在隔离临时目录完成。RV-3 UI 重跑、managed worker stop/restart 和独立 verifier 仍待完成。
