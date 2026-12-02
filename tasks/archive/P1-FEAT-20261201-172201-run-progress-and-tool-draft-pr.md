# PRD: 实时执行进度透传与纯 Tool 化 Draft PR 发布

- GitHub Issue: https://github.com/ZataZhang/keda/issues/474

> ✅ **交付前置**：无，可立即开工。
> 结构化声明见 §8 Delivery Dependencies，**那里是唯一事实源**。

> 🧍 **验收状态**：待人工验收 — 执行侧已完成，仅剩 3 项 Human-Confirmed 未确认，证据包见 §9。
> 本行是 §9 Acceptance Checklist 的投影，**那里是唯一事实源**。

本 PRD 分两层：**Part A · 人审层**供需求方快速审阅问题、行为样例与关键决策，无需阅读代码路径或命令；**Part B · 执行器层**供实现者按仓库架构与验收契约落地。§1 与 §2 中的确认框归人工所有，由人工审阅并勾选后开始实现。

## Feature Overview (功能一览)

本节是 §10 Functional Requirements 的通俗投影，**并非第二事实源**；具体行为验收以 §1 行为样例表与 §7.6 为准。

- **实时透出当前步骤、卡点与下一步动作**（FR-1、FR-2）：`kc run --progress` 在子阶段切换和每 30 秒心跳中动态播报正在执行的阶段（实现、本地检查、自动修复、发布 PR 等）、已耗时、卡点/自愈原因以及是否需要人工介入；任务结束时明确输出停在何处与下一步动作。
- **实现阶段顺手产出 PR 摘要（方式 A）**（FR-3）：实现或修复 Agent 在收尾时顺手写出一份面向人类审阅者的 Draft PR 摘要，发布阶段直接消费该摘要，免去发布前再冷启动一个编码 Agent 翻仓库猜测改动意图。
- **放宽 PR 正文门禁并由代码兜底补全锚点**（FR-4）：AI 生成了有效 PR 正文但漏写或使用变体关闭关键字（如 `Fixes #N`、`Resolves #N`）时，不再整篇作废回退模板，而是由代码自动补齐 `Closes #N` 锚点并理顺默认提示词的标题/正文格式。
- **将工作流中的 `draft_pr` 发布彻底纯化为 `tool` 节点**（FR-5）：发布 Draft PR 节点只做确定性的 Git 推送、锚点补全与幂等建 PR，不再在 `tool` 节点内部暗藏慢速 LLM 调用；同时收敛重复的 Draft PR 内容输出分支，并同步文档与操作技能（FR-6）。
- **保留现有质量门禁与前端界面不动**（§11）：不新增或削弱任何独立复验与审查门禁，不修改数据库表结构，不改动 Web Console 前端页面。

---

# Part A · 人审层 (Review Layer)

## 1. Introduction & Goals

### Problem Statement

在真实业务仓库（如 FreshAI #160）的端到端实跑中，KedaCode 已经能够自动认领 Issue、创建隔离工作树、在遇到本地配置冲突时自动触发修复并最终发布 Draft PR，但盯盘与交付体验暴露出三类具体摩擦：

1. **进度反馈只报活、不报事**：当前前台进度流在 30 秒心跳中固定输出静态文本 `"任务仍在执行"`，且中间长耗时子阶段（实现、本地检查、自动修复、文案生成）未透传到进度流。在约 1 小时的等待过程中，人类或外层主 Agent 无法仅凭状态判断任务是在跑测试、在自动修复、还是卡在外部条件等待介入，只能频繁翻看底层日志文件。
2. **PR 文案生成既慢又容易被机器锚点一票否决**：当仓库开启 `draft_pr` AI 生成时，发布阶段会冷启动一个编码 Agent（超时上限 1200 秒），常耗时数分钟；而门禁只认严格大小写的 `Closes #N`，一旦 AI 漏写或写了 `Fixes #N`、或受默认提示词中英文标题与首行 `Closes #N` 的冲突影响导致解析偏差，整篇人类可读的 PR 描述会被直接丢弃并回退到冷冰冰的模板。
3. **工作流发布节点职责混杂**：可配置工作流中的发布 Draft PR 节点虽然声明为工具类型（`tool`），内部却仍可能触发同步的 AI 文案生成，同时还存在平行的内容输出分支，导致重试与恢复边界不干净。
4. **普通 Issue 缺少轻量真实入口自验引导**：不走重型 PRD 轨道的普通 Issue（涉及路由、鉴权或中间件改动时），若未配置浏览器 E2E 命令，容易只跑过单测就提交，导致真实页面跳转问题拖到人工打开浏览器才发现。

### Interpretation (解读回显)

#### 行为样例

| 验证方式 | 输入 / 操作 | 期望观察到的结果 |
|---|---|---|
| 👀 人审 + 自动验证 | 使用 `kc run --issue <N> --progress` 执行一个包含「实现 → 本地检查失败 → 自动修复 → 发布 PR」的完整任务。 | 进度流在每次子阶段切换时立即输出当前步骤名称；30 秒心跳不再只打印“任务仍在执行”，而是包含当前步骤、已耗时、当前是否处于自动修复（如第几次修复及无需人工介入说明）；结束事件明确写出停在 Draft PR 已发布及下一步动作（等 CI / 后台监督或人工接手）。 |
| 🤖 自动验证 | 实现 Agent 完成代码修改并留下人类可读的 PR 摘要文件后，进入 Draft PR 发布阶段。 | 发布阶段直接消费该摘要文件并创建 Draft PR，整个发布过程不启动任何额外的 AI 文案生成子进程；PR 正文保留摘要内容。 |
| 🤖 自动验证 | AI 生成的 PR 正文内容完整可读，但未使用严格 `Closes #N`（例如漏写关闭引用，或使用了 `fixes #N` / `resolves #N`）。 | 系统不丢弃 AI 正文，不回退到默认模板；代码自动补齐 `Closes #N` 后正常发布 Draft PR。 |
| 🤖 自动验证 | 实现阶段未留下 PR 摘要文件且 `draft_pr` 配置为禁用或生成失败（边界兜底场景）。 | 系统平稳降级到既有的模板或确定性事实正文，并补齐 `Closes #N` 与验收清单，不阻塞 PR 发布。 |
| 🤖 自动验证 | 在可配置工作流中执行“发布 Draft PR”工具节点，并模拟网络失败后恢复重试。 | 该工具节点仅执行确定性推送与建 PR 账本操作，不发起 LLM 调用；重试时直接复用或核对既有 PR，不重复生成文案。 |

以上行为样例将原样转写为 §7.6 的验收判据（oracle）；修改表中的任意单元格即直接修正最终验收标准。

#### 我默默定了这些

- 实现 Agent 产出的 PR 摘要写入当前工作树内已被 Git 忽略的临时元数据目录（`.kedacode/`），确保不污染工作树干净状态校验，也不进入最终代码提交。
- 放宽后的关闭引用校验兼容 `close/closes/closed/fix/fixes/fixed/resolve/resolves/resolved`（忽略大小写），缺失时由代码在正文顶部统一补加 `Closes #<N>`。
- 面向无 PRD 普通 Issue 的浏览器自验仅通过提示词轻量引导（当本机浏览器入口可用且改动涉及路由/鉴权/页面时顺手冒烟并写入 PR 摘要），不强行绑定重型独立验收门禁。

#### 我理解为不做

- **不关闭或移除 AI 生成 PR 描述的能力**：保留人类可读的 AI PR 摘要生成，而是通过“实现者顺手产出 + 放宽机器锚点门禁”解决慢和误回退问题。
- **不新增独立配置开关或数据库表来存储进度**：所有阶段与自愈信息复用既有进程内生命周期/调用追踪边界，不引入新的持久化表或迁移。
- **不改动 Web Console 前端页面**：本次优先改善 CLI 前台进度流与工作流工具节点边界，不扩展前端可视化面板。

#### 解读正文

我将你的诉求理解为：**在不关闭 AI 写人话 PR 描述的前提下，打通“盯盘可见性”和“发布轻量化”两件事——让 `kc run --progress` 实时报出当前步骤、自愈状态与下一步动作；同时让实现 Agent 顺手产出 PR 摘要、放宽 PR 锚点门禁由代码兜底补全，并把工作流里的 Draft PR 发布彻底收敛为纯确定性的工具节点。**

具体边界：
- 进度透传不得改变原有退出码与 `stdout` 数据契约，所有实时进度继续走既有的标准错误流事件通道。
- `draft_pr` 工具节点必须保持幂等与纯确定性：有上游摘要就用上游摘要，没有就走既有回退路径，不在工具节点内部偷偷发起慢速大模型调用。

- [x] 我确认这段解读与行为样例准确表达了我的需求。

### What The User Gets

- **不用翻日志也能看懂任务在干嘛**：终端和调用方 Agent 随时知道当前在写代码、跑测试、自动修错还是发 PR，清楚分辨“正在自愈无需介入”和“确实卡住需要人工接手”。
- **Draft PR 既有可读性又秒级发布**：改代码的实现者最了解改动背景、踩坑点和自验结果，顺手产出的 PR 摘要直接上 PR；不再为了补一行 `Closes #N` 把写好的人话正文整篇打回模板，也省去几分钟的额外冷启动等待。
- **更干净的工作流节点边界**：工作流编排里的 Draft PR 发布节点成为真正可幂等重试的确定性工具节点。

### Measurable Objectives

1. **实时进度含步骤与状态**：在包含实现、检查失败修复与发布的集成运行中，`KC_PROGRESS` 事件流至少包含具体子阶段名称、非静态心跳描述（含阶段与耗时）以及终态下一步动作指引，且不破坏既有 `schema_version: 1` 兼容性。
2. **方式 A 零额外冷启动发布**：实现阶段留下摘要文件后，发布 Draft PR 全程调用外部内容生成 Agent 的次数为 `0`，PR 正文保留摘要核心内容并包含 `Closes #<N>`。
3. **放宽门禁不误杀**：传入缺少 `Closes #N` 或使用小写 `fixes #N` 的 AI PR 正文时，校验/补全流程 100% 保留原正文并自动补全 `Closes #<N>`，不再回退模板。
4. **纯工具节点与既有测试全绿**：工作流发布工具节点不触发 LLM 调用，既有核心单元测试与架构检查全部通过。

---

## 2. Human Review Map (介入与风险地图)

以下 2 项涉及核心执行提示词约定与工作流能力契约变更，请你一次性确认。确认后实现阶段自动推进，终点统一验收。

### 决策 1：实现阶段顺手产出 PR 摘要（方式 A）的交接方式与兜底策略

推荐让实现/修复阶段 Agent 在提交代码前，把一份精简的 PR 摘要（标题、改动概要、自验结论、审阅注意事项）写入工作树内被 Git 忽略的约定位置（`.kedacode/draft-pr-summary.md`）。发布阶段优先读取该文件并由代码自动补齐 `Closes #N`、PRD 锚点与验收清单；若实现 Agent 未生成该文件，再按仓库配置回退到原有的内容生成或确定性模板。

这样做的权衡是相比“强制在发布前再跑一次独立生成节点”，省去了冷启动和二次读代码的几分钟耗时与费用，且由刚改完代码的上下文直接总结质量更高；风险是部分外部或旧提示词配置可能未写该文件，因此必须保留“无文件时平稳回退”的兼容路径，绝不因缺摘要文件而阻断 PR 发布。

**请确认：** 是否同意采用「工作树内 Git 忽略的摘要文件传递 + 缺失时平稳回退」作为方式 A 的标准交接机制？
**验收：** 在真实工作树中写入该摘要文件后触发 Draft PR 发布，零额外 AI 生成调用即发布出带完整摘要与 `Closes #N` 的 PR；删除该文件时自动走既有兜底路径成功发 PR。

- [x] 同意推荐方案（工作树内 Git 忽略摘要文件传递，缺失时回退既有路径）
- [ ] 改为其他方式（请直接修改上方说明后勾选此项）

### 决策 2：工作流中 `draft_pr` 节点的纯工具化边界

目前可配置工作流模板里，“创建或复用 Draft PR”虽然标为工具节点（`tool`），但内部仍可能触发同步的 AI 文案生成；同时“内容产物写入”能力里也存在一套平行的 `draft_pr` 目标分支，两者功能重叠且后者缺少独立验证结论发布逻辑。

推荐将“创建或复用 Draft PR”彻底纯化为只做 Git 推送、锚点补全和幂等建 PR 的工具节点（只消费上游节点传入的 `pr_content` 或决策 1 的摘要文件，绝不内部调用 LLM）；同时移除“内容产物写入”中冗余的 `draft_pr` 分支，让工作流对 Draft PR 发布保持单一权威工具入口。如果未来某个自定义工作流确实需要独立节点专门润色 PR 文案，仍可在该工具节点前显式串联一个内容生成 Agent 节点并把输出连入工具节点。

**请确认：** 是否同意将“创建或复用 Draft PR”纯化为无 LLM 调用的确定性工具节点，并移除内容输出工具中重复的 `draft_pr` 分支？
**验收：** 执行工作流发布工具节点时内容生成器零调用；工作流能力校验与既有 `delivery` 模板校验全部通过。

- [x] 同意推荐方案（纯化发布工具节点，并收敛移除重复的 `draft_pr` 输出分支）
- [ ] 保留重复分支（请说明原因后勾选此项）

### 自动门禁，不需要逐项人工审阅

以下变更属于受控内部实现或配套文档同步，由执行器与自动化测试门禁直接把关：
- `kc run --progress` 阶段事件透传、动态心跳文案与终态下一步动作输出
- PR 正文关闭关键字正则放宽、代码自动补全 `Closes #N` 与默认 `config.toml` 提示词格式理顺
- 无 PRD 普通 Issue 的 `kc browser` 轻量冒烟提示词补充
- 仓库四层架构检查、文档与随包 `kedacode-operator` 技能同步

### 本次明确不涉及

- 不修改任何 SQLite 或 PostgreSQL 数据库表结构（无 Alembic 迁移）。
- 不修改 `frontend-admin/` 与 `frontend-public/` 前端界面或 HTTP/WebSocket 接口。
- 不削弱独立复验、PR 前代码审查或发布后监督门禁。

---

## 3. Usage And Impact After Implementation

| 角色 | 入口变化与使用方式 | 向后兼容性 |
|---|---|---|
| **开发者 / 盯盘人员** | 运行 `kc run --issue <N> --progress`（或外层终端观察）时，能直接看到当前子阶段、自动修复轮次及耗时，结束时看到明确停在何处与下一步建议；生成的 Draft PR 保留清晰的人读摘要与 `Closes #N`。 | 不带 `--progress` 的命令输出格式保持不变；未产生摘要文件的旧流程自动走既有回退路径。 |
| **主 Agent / `kedacode-operator`** | 解析 `stderr` 上的 `KC_PROGRESS` JSON 流时，除 `run.started` / `run.lifecycle` / `run.finished` 外，心跳 `run.progress` 与阶段事件会携带可读 `phase`、`detail` 与 `next_action` 字段，无需再频繁调用 `kc logs` 猜状态。 | `schema_version: 1` 保持向后兼容，只增补可选字段，不删除或重命名既有字段。 |
| **工作流编排使用者** | 在 `.kedacode/workflows/*.json` 中使用 `runner.publish_pr` 工具节点时，该节点行为完全确定性且幂等；如需自定义生成节点，可显式串联生成节点输出 `pr_content` 到 `runner.publish_pr`。 | 内置 `delivery` 模板直接受益，无需修改模板结构；仅移除未在内置模板使用的 `runner.content_output(target="draft_pr")` 冗余分支。 |

---

## 4. Requirement Shape

- **Actor**：盯盘开发者、外层主 Agent（通过 `kc` CLI 调用）、实现/修复子 Agent、工作流执行引擎。
- **Trigger**：
  1. 执行 `kc run --issue <N> --progress` 或工作流运行时进入各个生命周期/工具子阶段；
  2. 实现/修复 Agent 完成任务准备退出并提交代码；
  3. 发布阶段调用 `create_draft_pr` 或工作流执行 `runner.publish_pr` 节点。
- **Expected Behavior**：
  1. 进度流实时反映当前子阶段、自愈状态与终态下一步动作；
  2. 实现 Agent 顺手写入受忽略的 PR 摘要文件，发布时直接消费并自动补齐 `Closes #N`，不额外冷启动 LLM；
  3. AI 产出的非空 PR 正文即使漏写或使用变体关闭引用，也由代码补全保留正文而非回退模板；
  4. `runner.publish_pr` 作为纯粹的确定性 `tool` 节点执行推送与幂等建 PR。
- **Explicit Scope Boundary**：仅限后端执行进度流、PR 文案生成/校验/消费链路、实现提示词及工作流发布工具节点重构与配套文档技能；不涉及前端、数据库迁移或质量门禁放宽。

---

# Part B · 执行器层 (Build Layer)

## 5. Repository Context And Architecture Fit

### 现有代码路径与复用候选

| 能力 | 现有最接近路径 | 复用与扩展方式 |
|---|---|---|
| 前台进度流与心跳 | `src/backend/api/cli_run_progress.py`、`src/backend/core/shared/models/agent_runner_progress.py`、`src/backend/core/use_cases/agent_runner_lifecycle_progress.py` | 扩展 `RunProgressEvent` 与 `RunProgressStream`，增加“当前活跃子阶段/自愈状态”的轻量状态追踪，让 30 秒心跳和终态事件输出具体步骤、卡点原因与下一步建议。 |
| 子阶段执行与调用追踪 | `src/backend/core/use_cases/agent_invocation_tracing.py`、`src/backend/core/use_cases/run_agent_execution_loop.py`、`src/backend/core/use_cases/agent_runner_orchestration_runtime.py` | 在 `start_invocation` / 检查命令执行 / `fix` 重试循环 / `create_draft_pr` 边界向既有 `emit_lifecycle_progress`（或同族轻量进度通道）发送子阶段事件，不新增平行追踪系统。 |
| 实现阶段提示词与工作树忽略路径 | `src/backend/core/use_cases/agent_runner_feedback.py`、`src/backend/core/use_cases/agent_runner_validation.py` | 在 `build_prompt` / `build_fix_prompt` 中注入 PR 摘要产出指令（写入 `.kedacode/draft-pr-summary.md`），并在无 PRD 普通 Issue 下补充 `kc browser` 可用时的轻量冒烟提示；复用 `.kedacode/` 的现有 `info/exclude` / `.gitignore` 隔离约定。 |
| PR 文案解析、校验与默认提示词 | `src/backend/core/use_cases/generated_content.py`、`config.toml` | 放宽 `_validate_pr_body` 识别 `close/fix/resolve`（忽略大小写），非空正文缺锚点时自动补加 `Closes #{issue_number}`；修正 `config.toml` 中 `draft_pr` 提示词互相矛盾的首行/英文标题要求。 |
| Draft PR 创建与契约锚点补齐 | `src/backend/core/use_cases/agent_runner_publish.py` | 在 `create_draft_pr` 中优先读取工作树内的 `.kedacode/draft-pr-summary.md`（存在且非空时直接构造 `GeneratedPrContent`，不触发 `content_generator`），保留 `append_missing_contract_anchors` 等既有收尾逻辑。 |
| 工作流发布工具节点 | `src/backend/engines/agent_runner/workflow_capability_executors.py`、`src/backend/engines/agent_runner/workflow_capabilities.py`、`src/backend/engines/agent_runner/workflow_content_output.py` | `runner.publish_pr` 接收可选上游 `pr_content` 输入，调用 `create_draft_pr(..., content_generator=None)` 保持纯工具语义；从 `workflow_capabilities.py` 与 `WorkflowContentOutputAdapter` 移除冗余的 `target="draft_pr"` 分支。 |
| 随包技能与文档 | `src/backend/engines/agent_runner/templates/skills/kedacode-operator/`、`docs/guides/agent-runner.md`、`docs/guides/configurable-workflows.md` | 同步 `KC_PROGRESS` 新增字段、方式 A 摘要约定及 `runner.publish_pr` 纯工具节点输入说明。 |

### 架构与依赖边界

- 严格遵守四层依赖方向：`src/backend/api/ -> src/backend/core/ -> src/backend/engines/ -> src/backend/infrastructure/`。
- PR 摘要解析、锚点补全与进度事件模型属于 `core/` 领域逻辑，不得反向导入 `api/` 或 `engines/`。
- `engines/` 中的 `WorkflowCapabilityExecutors` 调用 `core/` 的 `create_draft_pr` 完成发布，符合 `core/ -> engines/` 或 `engines/` 通过契约协作的既有结构（需通过 `hooks/shared/check_architecture.py` 检查）。

### Frontend Impact

`No frontend impact` — 本次改动全部位于后端 CLI 进度输出、Agent runner 用例编排、内容生成校验与工作流工具适配器，不修改 `frontend-admin/`（Vite + React）或 `frontend-public/`（Next.js）的组件、路由、状态或 API 契约。

### 现有 PRD 关系检查

已检查 `tasks/pending/` 中所有待办 PRD：
- 刚合入的 `P1-FEAT-20261126-214529-configurable-durable-workflows.md` 已位于 `tasks/archive/`。
- `tasks/pending/P2-FEAT-20261107-162227-freshai-local-executor-connector.md` 聚焦 FreshAI 跨仓库连接器，与本 PRD 的 KedaCode 自身进度透传及 PR 发布机制互相独立、不构成前置阻塞。
- 其余待办 PRD 均无顺序依赖。
- 因此 §8 `Delivery Dependencies` 声明为 `none`。

---

## 6. Recommendation

### Recommended Approach

采取**最小侵入、复用既有边界**的方案：
1. **进度透传**：不新建追踪数据库或事件总线，直接复用 `lifecycle_progress_scope` + `RunProgressStream`，把 `start_invocation`、本地检查、修复重试与发布阶段的切换实时喂给 `RunProgressStream`，让心跳动态渲染当前阶段、耗时与自愈提示。
2. **PR 文案方式 A + 门禁放宽**：利用工作树内已被忽略的 `.kedacode/` 目录作为实现 Agent 与发布工具之间的轻量交接面（`.kedacode/draft-pr-summary.md`），无需修改 Git 提交历史或新增数据库字段；在 `generated_content.py` 中对有效 AI 正文自动补全 `Closes #N` 而不是丢弃回退。
3. **工作流发布纯化**：`runner.publish_pr` 显式禁用内部 `content_generator`，仅消费上游 `pr_content` 或 `.kedacode/draft-pr-summary.md` 或确定性事实模板，并清理 `runner.content_output` 中重复的 `draft_pr` 分支。

### 为什么不采用更重方案（Redundancy Gate）

- **拒绝引入独立的 SQLite 进度表或日志解析守护进程**：`RunProgressStream` 已经在进程内通过 `ContextVar` 订阅了实时事件，补齐中间子阶段的事件投递即可零持久化成本解决盯盘不可见问题。
- **拒绝强制要求实现 Agent 修改标准输出 JSON 格式来传递 PR 摘要**：不同编码 CLI（Claude / Codex / Kimi）的终端输出协议各异，强制改写 stdout 结构容易破坏现有响应提取；写入约定路径 `.kedacode/draft-pr-summary.md` 对所有 Agent 工具通用且易于测试验证。
- **拒绝保留两套平行的 Draft PR 发布节点**：`runner.content_output(target="draft_pr")` 与 `runner.publish_pr` 功能重叠且前者缺少独立验证证据联动，直接收敛到 `runner.publish_pr` 更符合单一职责。

### Proposed Solution Summary (实现机制)

1. **进度流增强**：`RunProgressEvent` 增加可选的 `detail` / `next_action`（或等价结构化字段），`RunProgressStream` 维护线程安全的最新活跃阶段快照（阶段名、开始单调时钟、当前描述），`_emit_heartbeats` 每次触发时渲染动态消息（如 `"正在执行 fix（已用时 2m10s）：修复本地检查失败，自动处理中无需人工介入"`），`finish` 时根据退出码/终态标签附加 `next_action` 提示。
2. **方式 A 摘要交接与门禁放宽**：`build_prompt` / `build_fix_prompt` 指导实现者在完成修改后写出 `.kedacode/draft-pr-summary.md`（第一行可为标题，正文包含改动说明、验证与风险）；`create_draft_pr` 若未收到 `prepared_content`，先检查并解析该文件（解析逻辑复用 `_strip_markdown_preamble` 与标题提取，并在发布后清理或保留均不影响 git clean 状态）；`generated_content.py` 中的 `_validate_pr_body` 改为宽容匹配任意关闭关键字（`close/fix/resolve` 忽略大小写），若缺失则自动前置 `Closes #{issue_number}`。
3. **纯 `tool` 化 `runner.publish_pr`**：`workflow_capabilities.py` 为 `runner.publish_pr` 增加可选输入 `pr_content`；`WorkflowCapabilityExecutors._publish_pull_request` 将 `pr_content` 转为 `GeneratedPrContent` 传给 `create_draft_pr(..., content_generator=None, prepared_content=...)`；移除 `WorkflowContentOutputAdapter` 中的 `draft_pr` 目标分支。
4. **刻意避免的复杂度**：不新增数据库表、不改前端、不新增配置开关、不改变既有 `kc run` 默认退出码与 `stdout` 契约。

### Alternatives Considered

- **在 `runner.publish_pr` 前默认串联一个独立的轻量 LLM 生成节点（方式 B）**：虽然职责分离，但每次发布仍需额外冷启动一次 Agent（耗费时间与 Token），且对代码修改背景的了解不如刚完成实现的实现 Agent 充分。方式 A 作为默认路径性价比最高；如有需要，纯化后的 `runner.publish_pr` 依然天然兼容在工作流中由上游生成节点传入 `pr_content`。

---

## 7. Implementation Guide

> This section is a living implementation guide based on current repository analysis. If implementation discovers additional affected files, hidden dependencies, edge cases, or a better path, update this PRD before proceeding.

### 7.1 Core Logic

#### A. 实时子阶段透传与动态心跳
1. 扩展 `RunProgressEvent`（`src/backend/core/shared/models/agent_runner_progress.py`），增加可选字段：`detail: str | None = None`、`next_action: str | None = None`（默认值 `None` 保持兼容）。
2. 在 `src/backend/api/cli_run_progress.py` 的 `RunProgressStream` 中：
   - 维护 `_active_phase`、`_active_detail` 与 `_phase_started_monotonic`（受 `_write_lock` 保护）；
   - `emit_lifecycle_event` 更新当前活跃阶段（当 `phase` 变化时重置 `_phase_started_monotonic`），并向 `stderr` 输出包含 `detail` 的 `run.lifecycle` JSON；
   - `_emit_heartbeats` 拼接可读消息，例如：`f"正在执行 {self._active_phase}（已用时 {phase_elapsed}s）：{self._active_detail}"`，并在结构化 payload 中附带 `phase`、`phase_elapsed_seconds`、`needs_human`（默认 `False`，除非处于等待人工态）；
   - `finish` 事件根据终态或最近阶段输出 `next_action`（如成功发布 PR 后提示“Draft PR 已发布，等待 PR checks 或后台监督推进；如需人工接管可执行 `gh pr view`”）。
3. 在 `agent_invocation_tracing.py` / `run_agent_execution_loop.py` / `agent_runner_publish.py` 的关键边界（开始实现、运行仓库验证命令、进入 `fix` 修复循环、推送建 PR），当 `has_lifecycle_progress_sink()` 为真时，通过 `emit_lifecycle_progress` 投递对应子阶段事件（旁路容错，绝不中断主流程）。

#### B. PR 文案门禁放宽与代码自动补全锚点
1. 在 `src/backend/core/use_cases/generated_content.py`：
   - 新增辅助函数 `ensure_pr_closing_anchor(body: str, issue_number: int) -> str`：使用忽略大小写的 `rf"(?:close|fix|resolve)(?:e?[sd])?:?\s*#\s*{issue_number}\b"` 在 `strip_code_fences(body)` 中检查；若已存在有效关闭锚点则原样返回，若缺失则在正文首部（或紧接标题之后）自动补加 `f"Closes #{issue_number}\n\n"`。
   - 更新 `_validate_pr_body`：只要剥离围栏后的正文非空即视为通过内容检查（或与 `ensure_pr_closing_anchor` 配合，确保最终输出必含 `Closes #{issue_number}`），不再因为缺少 `Closes #N` 而丢弃 AI 生成的正文回退模板。
2. 更新 `config.toml` 中 `[agent_runner.generated_content.draft_pr]` 的默认 `prompt`，去掉“首行必须是 `Closes #{issue_number}`”与“标题必须为英文”的互相冲突要求，明确第一行输出简短英文 PR 标题，其余为 `Summary` / `Validation` / `Risk` / `Reviewer Notes` 正文，关闭引用由代码或正文自然携带。

#### C. 方式 A：实现阶段顺手产出 PR 摘要 + 轻量自验引导
1. 在 `src/backend/core/use_cases/agent_runner_feedback.py`：
   - 定义受忽略的摘要相对路径常量（如 `.kedacode/draft-pr-summary.md`），并在 `build_prompt` 与 `build_fix_prompt` 中追加清晰指令：完成实现与自验后，将面向人类审阅者的 PR 标题（首行 `# <英文标题>`）和摘要（改动原因、关键设计、自验结果与注意事项）写入 `.kedacode/draft-pr-summary.md`。
   - 对无 PRD 的普通 Issue，当 `validation_line` 为空且改动涉及路由/鉴权/前端页面时，提示若当前环境 `kc browser` 可用，可顺手对真实入口做一次最小冒烟并将结果写入摘要。
2. 在 `src/backend/core/use_cases/agent_runner_publish.py` 的 `create_draft_pr` 中：
   - 当 `prepared_content is None` 时，先检查 `worktree_path / ".kedacode/draft-pr-summary.md"` 是否存在且非空；
   - 若存在，复用 `_strip_markdown_preamble` / `_extract_pr_title_annotation` / `_parse_markdown_output` 与 `ensure_pr_closing_anchor` 解析出 `GeneratedPrContent(..., source="implementer_summary")`，**跳过 `generate_pr_content` 中的 LLM 调用**；
   - 若不存在或解析为空，再回退到现有的 `generate_pr_content` / `fallback_body` 流程。

#### D. 纯 `tool` 化 `runner.publish_pr`
1. 在 `src/backend/engines/agent_runner/workflow_capabilities.py`：
   - 为 `runner.publish_pr` 增加可选输入 `"pr_content": "可选:上游节点生成的 Draft PR 标题与正文"`；
   - 从 `runner.content_output` 的 `parameters.target.enum` 中移除 `"draft_pr"`。
2. 在 `src/backend/engines/agent_runner/workflow_capability_executors.py` 的 `_publish_pull_request`：
   - 读取 `context.inputs.get("pr_content")`，构造 `prepared_content`（如有）；
   - 调用 `create_draft_pr(..., content_generator=None, prepared_content=prepared_content)`，确保工具节点内部永不触发异步/同步 LLM 生成。
3. 在 `src/backend/engines/agent_runner/workflow_content_output.py` 中移除 `target_value == "draft_pr"` 分支及相关死代码。

### 7.2 Change Impact Tree

```text
config.toml
    [修改]
    【总结】理顺 draft_pr 默认提示词中标题与正文的格式约定，消除自相矛盾

src/backend/core/shared/models/agent_runner_progress.py
    [修改]
    【总结】扩展 RunProgressEvent，增加 detail 与 next_action 可选字段

src/backend/core/use_cases/
├── agent_runner_feedback.py
│   [修改]
│   【总结】在实现与修复提示词中加入 .kedacode/draft-pr-summary.md 产出约定及普通 Issue 轻量浏览器冒烟引导
├── agent_runner_prompt_handoffs.py
│   [新增]
│   【总结】集中放置 PRD 锚点解析与人审/PR 摘要提示交接，控制反馈编排文件大小
├── generated_content.py
│   [修改]
│   【总结】放宽 PR 正文关闭引用校验并增加 ensure_pr_closing_anchor 自动补全逻辑
├── agent_runner_publish.py
│   [修改]
│   【总结】在 create_draft_pr 中优先消费工作树内的摘要文件并自动补全关闭锚点
├── run_agent_execution_loop.py
│   [修改]
│   【总结】在检查与修复循环边界调用实时子阶段进度提示
├── agent_runner_lifecycle_progress.py
│   [修改]
│   【总结】通过现有 lifecycle sink 构造和投递执行验证/修复阶段事件
└── agent_invocation_tracing.py
    [修改]
    【总结】在顶层 Agent 调用启动时向进度流同步当前阶段与详情

src/backend/api/cli_run_progress.py
    [修改]
    【总结】维护活跃子阶段快照，让 30 秒心跳和终态事件输出具体步骤、耗时、自愈说明与下一步动作

src/backend/engines/agent_runner/
├── workflow_capabilities.py
│   [修改]
│   【总结】为 runner.publish_pr 增加 pr_content 输入并移除 runner.content_output 的 draft_pr 枚举
├── workflow_capability_executors.py
│   [修改]
│   【总结】纯化 _publish_pull_request 为无 LLM 调用的确定性工具执行器
├── workflow_pr_content.py
│   [新增]
│   【总结】把可选上游 pr_content 确定性转换为发布用 GeneratedPrContent
├── workflow_content_output.py
│   [修改]
│   【总结】移除冗余的 draft_pr 输出分支
└── templates/skills/kedacode-operator/
    ├── SKILL.md
    │   [修改]
    │   【总结】同步 KC_PROGRESS 心跳/阶段增强字段说明
    └── references/
        ├── run-once.md
        │   [修改]
        │   【总结】同步前台进度流字段与方式 A 摘要行为说明
        └── workflow.md
            [修改]
            【总结】同步 runner.publish_pr 纯工具节点输入说明

docs/guides/
├── agent-runner.md
│   [修改]
│   【总结】记录方式 A PR 摘要文件约定、放宽的锚点补全与增强版进度流
└── configurable-workflows.md
    [修改]
    【总结】更新 runner.publish_pr 与内容生成节点的边界说明

tests/backend/
├── test_cli_run_progress.py
│   [新增]
│   【总结】验证 kc run --progress 子阶段事件、动态心跳文案与终态下一步动作
├── test_draft_pr_summary_and_anchor.py
│   [新增]
│   【总结】验证方式 A 摘要文件消费、关闭锚点自动补全与缺失回退逻辑
└── test_workflow_publish_pr_tool.py
    [新增]
    【总结】验证工作流 runner.publish_pr 纯工具节点不触发 LLM 且支持上游 pr_content
```

> 以上文件清单为起点而非穷举；实现前须执行下方 Executor Drift Guard 确认全部受影响点。

### 7.3 Risk Classification Register

| Change Point | Tier | Decisive Dimension / Override | Intervention | Oracle / Gate |
|---|---|---|---|---|
| 方式 A PR 摘要文件交接与门禁放宽（`agent_runner_publish.py` + `generated_content.py`） | `R2` | 跨阶段状态传递与对外 GitHub PR 正文契约（固定区：`core/` 编排） | Human confirmation + strong oracle | `rv-2`、`rv-3`、`rv-4` |
| 工作流 `runner.publish_pr` 纯工具化与冗余分支清理 | `R2` | 工作流能力契约与幂等恢复边界 | Human confirmation + strong oracle | `rv-5` |
| `kc run --progress` 实时子阶段与动态心跳输出 | `R1` | 单向旁路观测输出，不改变调度决策与退出码 | Executor + failure-discriminating test | `rv-1` |
| 实现提示词、文档与随包 `kedacode-operator` 技能同步 | `R0` | 纯提示词与文档同步 | Executor + automated gate | `just lint`、`check_architecture.py`、`mkdocs build --strict` |

### 7.4 Executor Drift Guard

实现前与提交前执行以下检索，确认没有遗漏 `draft_pr` 消费点、进度回调点或技能引用：

```bash
rg -n "_validate_pr_body|generate_pr_content|create_draft_pr" src/backend/ tests/
rg -n "content_target.*draft_pr|target.*draft_pr" src/backend/ docs/ tests/
rg -n "任务仍在执行|KC_PROGRESS" src/backend/ tests/
```

### 7.5 Flow Diagram

```mermaid
flowchart LR
    Impl["实现 / 修复 Agent<br/>(顺手写入 .kedacode/draft-pr-summary.md)"] -->|"阶段切换与耗时事件"| Progress["RunProgressStream<br/>(KC_PROGRESS 动态心跳)"]
    Impl --> Check["本地检查与自愈循环"]
    Check -->|"阶段切换与修复原因"| Progress
    Check --> Pub["runner.publish_pr<br/>(纯 tool 节点: 零 LLM 调用)"]
    Pub -->|"1. 优先读取摘要文件或上游 pr_content<br/>2. 代码自动补齐 Closes #N<br/>3. 缺失则回退既有模板"| GH["GitHub Draft PR"]
    Pub -->|"终态 + 下一步动作"| Progress
```

### 7.6 Realistic Validation Plan

```yaml
- id: rv-1
  behavior: "kc run --progress 在子阶段切换和 30 秒心跳中输出具体阶段、耗时与自愈说明，结束时输出下一步动作"
  reviewer: human
  presentation: "tasks/evidence/<prd-stem>/rv-1-progress-cli.txt（附 ~10 秒自查：确认 stderr 出现含 phase/detail 的 run.progress 心跳行及含 next_action 的 run.finished 行）"
  real_entry: "通过真实 `kc run --issue <N> --progress`（配合测试目录与可控假执行器，触发实现→检查失败→修复→发布流）捕获完整 stderr 输出"
  expected: "stderr 上除 run.started 外，出现携带具体 phase 与非静态文案的心跳或阶段事件，run.finished 包含明确 next_action"
  mock_boundary: "仅 fake 底层编码 Agent 与 GitHub API 传输层；RunProgressStream、生命周期回调与 CLI 参数入口全真实"
  tier: R1
  test_layer: integration
  required_for_acceptance: true
  negative_control: "在真实 `kc run --progress` 子进程通过隔离 sitecustomize 注入旧实现行为：生命周期回调不更新活跃 phase/detail；同一进度 oracle 必须变红"
  expected_fail: "KC_PROGRESS 缺少 run.lifecycle 阶段事件，动态心跳与终态阶段信息无法匹配；恢复正常 RunProgressStream 后完整 CLI oracle 变绿"

- id: rv-2
  behavior: "实现阶段写入 .kedacode/draft-pr-summary.md 后，create_draft_pr 直接消费该摘要发布 Draft PR 且零额外 LLM 调用"
  reviewer: verifier
  real_entry: "在真实临时 git worktree 中写入 .kedacode/draft-pr-summary.md，调用 create_draft_pr（注入带调用计数的 content_generator 替身）"
  expected: "content_generator 调用次数为 0；git status --porcelain 仍为干净；创建的 PR 正文保留摘要内容并包含 Closes #<N>"
  mock_boundary: "仅 fake GitHubClient 传输层与带计数断言的 content_generator；git worktree、文件读取与正文拼装逻辑全真实"
  tier: R2
  test_layer: integration
  required_for_acceptance: true
  critical_value_source: "临时 git worktree 内真实磁盘文件 .kedacode/draft-pr-summary.md"
  must_cross: "git worktree 干净检查 -> create_draft_pr 读取摘要 -> ensure_pr_closing_anchor -> GitHubClient.create_draft_pr 载荷"
  forbidden_bypasses: "不得通过 prepared_content 参数绕过磁盘文件读取"
  fresh_state_probe: "从 fake GitHubClient 记录的已创建 PR 载荷对象中读取最终提交的 title 与 body"
  final_tree_evidence: "在最终代码树上运行真实 create_draft_pr 场景并保存至 tasks/evidence/<prd-stem>/rv-2-summary-consume.txt"
  negative_control: "摘要文件存在时，在隔离场景禁用摘要文件读取路径，再运行 create_draft_pr 并观察生成器调用计数与最终正文"
  expected_fail: "摘要读取路径被禁用后内容生成器被调用 1 次，最终正文来自回退生成内容而不保留实现者摘要"

- id: rv-3
  behavior: "AI 生成的 PR 正文漏写 Closes #N 或使用小写 fixes #N 时，不回退模板而是自动补全 Closes #N 并保留正文"
  reviewer: verifier
  real_entry: "向 generate_pr_content 传入缺少关闭引用的有效 Markdown 正文与小写 fixes #N 正文"
  expected: "返回 source='agent'，body 保留原始正文且包含可被 GitHub 识别的 Closes #<N>（非代码块内）"
  mock_boundary: "仅 fake content_generator 返回预设文本；解析、围栏剥离与锚点补全全真实"
  tier: R2
  test_layer: unit
  required_for_acceptance: true
  critical_value_source: "content_generator 返回的原始 Markdown 文本"
  must_cross: "_generate_repository_content -> _strip_markdown_preamble -> ensure_pr_closing_anchor -> generate_pr_content 返回值"
  forbidden_bypasses: "不得在测试中手工拼接 Closes #N 后再断言"
  fresh_state_probe: "断言返回的 GeneratedPrContent.source 与最终 body 正则匹配"
  final_tree_evidence: "在最终代码树上运行真实 generate_pr_content 场景并保存至 tasks/evidence/<prd-stem>/rv-3-anchor-relax.txt"
  negative_control: "在 generate_pr_content 路径注入只接受严格 Closes #N 的旧门禁，再传入非空且缺少规范锚点的 AI 正文"
  expected_fail: "旧门禁将 source 变为 fallback 并丢弃原 AI 正文；修复后缺锚点正文与小写 fixes #N 正文均保留并补全规范锚点"

- id: rv-4
  behavior: "工作树不存在 .kedacode/draft-pr-summary.md 时，create_draft_pr 平稳回退既有流程并成功发布"
  reviewer: verifier
  real_entry: "在无摘要文件的临时 git worktree 中调用 create_draft_pr"
  expected: "不报错抛出，按配置生成或渲染事实正文并补全 Closes #<N> 后发布 Draft PR"
  mock_boundary: "仅 fake GitHubClient 传输层"
  tier: R1
  test_layer: integration
  required_for_acceptance: true
  final_tree_evidence: "在最终代码树上运行无摘要文件的真实 create_draft_pr 场景并保存至 tasks/evidence/<prd-stem>/rv-4-missing-summary-fallback.txt"
  negative_control: "无摘要文件时，在隔离场景注入摘要加载器读取错误，并确认发布边界未成功创建 Draft PR"
  expected_fail: "摘要加载异常若未被回退处理，create_draft_pr 抛错且不会创建带 Closes #<N> 的 Draft PR；正常缺失文件路径应成功发布"

- id: rv-5
  behavior: "工作流执行 runner.publish_pr 工具节点时绝不触发内部 LLM 调用，且移除冗余 content_output(draft_pr) 入口"
  reviewer: verifier
  real_entry: "加载内置 delivery 工作流并执行 runner.publish_pr 节点（传入或省略 pr_content），同时校验 workflow_capabilities 目录"
  expected: "content_generator 调用次数恒为 0；runner.content_output 的 target 枚举不再包含 draft_pr；内置 delivery 工作流校验通过"
  mock_boundary: "仅 fake GitHubClient 传输层与带计数断言的 content_generator；工作流引擎与节点执行器全真实"
  tier: R2
  test_layer: integration
  required_for_acceptance: true
  critical_value_source: "workflow_capability_catalog() 真实导出契约与 WorkflowCapabilityExecutors._publish_pull_request 执行结果"
  must_cross: "工作流节点调度 -> _publish_pull_request -> create_draft_pr(content_generator=None) -> GitHubClient"
  forbidden_bypasses: "不得绕过 WorkflowCapabilityExecutors 直接调用底层函数"
  fresh_state_probe: "检查工作流节点输出 outputs['pr_url'] 与 fake GitHubClient 记录的 PR 载荷"
  final_tree_evidence: "在最终代码树上运行真实工作流服务与发布节点场景并保存至 tasks/evidence/<prd-stem>/rv-5-publish-pr-tool.txt"
  negative_control: "在真实工作流发布执行器边界注入旧式 content_generator 透传，再执行 runner.publish_pr 并读取调用计数"
  expected_fail: "旧式透传使内容生成器调用次数变为 1，纯工具 oracle 变红；修复后调用次数为 0，且 content_output 的 draft_pr 目标不再存在"
```

> 排查提示：若 `rv-2` 中 `git status --porcelain` 报脏，优先检查 `.kedacode/` 是否已写入目标临时仓库的 `.gitignore` 或 `.git/info/exclude`；若 `rv-5` 校验失败，先核对 `tests/test_kedacode_operator_skill.py` 与工作流模板是否同步更新。

### 7.7 ER Diagram

No data model changes in this PRD.

### 7.8 Interactive Prototype Change Log

No interactive prototype file changes in this PRD.

### 7.9 External Validation

No external validation required; repository evidence was sufficient.

---

## 8. Delivery Dependencies

### Delivery Dependencies

- Depends on tasks/issues:
  - none
- Gate type: none
- Sequence: via-main
- Notes: 本 PRD 独立于 `tasks/pending/` 中所有待办任务，可直接基于最新 `main` 分支开工并合入 `main`。

---

## 9. Acceptance Checklist

### 9.1 人读呈递区（Human Review Surface）

无主演示：本 PRD 为后端 CLI 进度输出、PR 文案生成策略与工作流节点纯化改动（`No frontend impact`），以真实终端进度流文本作为人读呈递。

| 对应 Oracle | 人读关注点 | 呈递产物与打开方式（交付时填入） | ~10 秒自查点 |
|---|---|---|---|
| `rv-1` | 盯盘进度流是否能直接看清当前步骤、自愈状态与终态下一步动作 | `tasks/evidence/P1-FEAT-20261201-172201-run-progress-and-tool-draft-pr/rv-1-progress-cli.txt`（执行 `just prd review tasks/archive/P1-FEAT-20261201-172201-run-progress-and-tool-draft-pr.md` 或 `open "tasks/evidence/P1-FEAT-20261201-172201-run-progress-and-tool-draft-pr/rv-1-progress-cli.txt"`） | 核对心跳消息不再是静态“任务仍在执行”，而是带有具体阶段、耗时与结束时的 `next_action`。本地提交已验证；远端 PR / CI review surface 尚待 runner 同步。 |

> 说明：`rv-2`、`rv-3`、`rv-4`、`rv-5` 为机器可判定的文件交接、锚点补全与工作流契约断言（`reviewer: verifier`），由执行器与独立 verifier 核验，不在上表重复展开。

### 9.2 Acceptance Evidence Package

#### Human-Confirmed (来自 Part A 风险地图)

- [ ] 确认 §2 决策 1（方式 A：`.kedacode/draft-pr-summary.md` 摘要交接与缺失回退）的最终行为符合预期
- [ ] 确认 §2 决策 2（工作流 `runner.publish_pr` 纯工具化并移除冗余 `content_output(draft_pr)`）符合预期
- [ ] 已审阅 §9.1 人读呈递区产物（`rv-1` 终端进度流输出）

#### Architecture Acceptance

- [x] `uv run python hooks/shared/check_architecture.py` 通过，四层依赖方向无违规 — evidence: `tasks/evidence/P1-FEAT-20261201-172201-run-progress-and-tool-draft-pr/P1-FEAT-20261201-172201-run-progress-and-tool-draft-pr.evidence-report.md` records the final architecture check passing across 576 files.
- [x] 未新增 SQLite/PostgreSQL 表或 Alembic 迁移 — evidence: closeout diff audit recorded in the evidence report found no `alembic/versions` paths or table-creation declarations in the change set.

#### Dependency Acceptance

- [x] §8 `Delivery Dependencies` 为 `none`，确认基于最新 `main` 独立交付 — evidence: §8 declares `none`; the verification plan's Starting HEAD and closeout Git ref check show HEAD, `main`, and tracked `zata/main` all at `d94e0fd0171741411bfa9a27467e306e193eb2f8`.

#### Behavior Acceptance

- [x] `rv-1`：`kc run --progress` 实时输出子阶段变化、动态心跳（含阶段/耗时/自愈状态）与终态 `next_action` — evidence: `tasks/evidence/P1-FEAT-20261201-172201-run-progress-and-tool-draft-pr/rv-1-progress-cli.txt` records the real CLI negative control and 21 passing progress events, including a 24-second phase heartbeat and terminal `next_action`.
- [x] `rv-2`：存在 `.kedacode/draft-pr-summary.md` 时，`create_draft_pr` 零额外 LLM 调用直接消费并保持工作树干净 — evidence: `tasks/evidence/P1-FEAT-20261201-172201-run-progress-and-tool-draft-pr/rv-2-summary-consume.txt` records zero generator calls, preserved summary content, and clean Git status.
- [x] `rv-3`：AI 生成有效 PR 正文但缺失 `Closes #N` 或使用变体关键字时，保留原正文并由代码自动补齐 `Closes #N` — evidence: `tasks/evidence/P1-FEAT-20261201-172201-run-progress-and-tool-draft-pr/rv-3-anchor-relax.txt` records both the missing-anchor and lowercase-`fixes` cases passing with the original body preserved.
- [x] `rv-4`：缺失摘要文件时 `create_draft_pr` 平稳回退既有模板/生成路径 — evidence: `tasks/evidence/P1-FEAT-20261201-172201-run-progress-and-tool-draft-pr/rv-4-missing-summary-fallback.txt` records successful deterministic fallback and a canonical closing anchor when the summary is absent.
- [x] `rv-5`：工作流 `runner.publish_pr` 工具节点零 LLM 调用且 `runner.content_output` 已移除 `draft_pr` 冗余分支 — evidence: `tasks/evidence/P1-FEAT-20261201-172201-run-progress-and-tool-draft-pr/rv-5-publish-pr-tool.txt` records zero generator calls, successful retry reuse, and removal of the `draft_pr` target.

#### Documentation Acceptance

- [x] 已更新 `docs/guides/agent-runner.md` 与 `docs/guides/configurable-workflows.md` — evidence: the changed CLI progress and Draft PR publication sections are present in both guide diffs.
- [x] 已同步随包技能 `src/backend/engines/agent_runner/templates/skills/kedacode-operator/`（`SKILL.md` 及对应 `references/`） — evidence: `SKILL.md`, `references/run-once.md`, and `references/workflow.md` contain the matching progress, summary handoff, and tool-only publication guidance.
- [x] `uv run mkdocs build --strict` 通过无报错 — evidence: the repository gates table in the verification plan records a successful strict build; the evidence report also records it passing.

#### Validation Acceptance

- [x] 定向集成与单元测试通过且非零用例执行：六文件定向命令 — evidence: `tasks/evidence/P1-FEAT-20261201-172201-run-progress-and-tool-draft-pr/P1-FEAT-20261201-172201-run-progress-and-tool-draft-pr.verification-plan.md` records the final independent replay with 121 passed.
- [x] 静态与复用检查通过：全仓 pre-commit 与 `just lint --reuse` — evidence: the verification plan records all hooks and reuse diagnostics passing. `CI=1 just test` selected 0 testmon items, so that command is not counted as test evidence.

#### Delivery Readiness

- [~] 若通过 PR 交付，PR 正文与稳定证据评论完整呈现 §9.1 呈递内容；若本地直交，完成消息完整呈递 §9.1 内容 — runner-owned gate: PR publication and evidence presentation

---

## 10. Functional Requirements

- **FR-1**: 实时子阶段进度透传 — `kc run --progress` 必须将执行过程中的关键子阶段切换（实现、本地检查、自动修复、发布 PR）实时写入 `KC_PROGRESS` 事件流。
- **FR-2**: 动态心跳与终态下一步指引 — 30 秒周期心跳必须携带当前活跃子阶段、阶段已耗时与自愈状态说明；`run.finished` 事件必须附带明确的 `next_action` 下一步指引。
- **FR-3**: 实现阶段 PR 摘要交接（方式 A） — 实现与修复提示词须引导 Agent 在收尾时产出 `.kedacode/draft-pr-summary.md`（Git 忽略）；`create_draft_pr` 优先消费该摘要文件，缺失时平滑回退既有路径。
- **FR-4**: 放宽 PR 锚点门禁与代码自动补全 — 只要 AI 产出的 PR 正文非空有效，即使缺少 `Closes #N` 或使用了其他大小写/关闭关键词，也不得丢弃正文回退模板，而应由代码自动补齐 `Closes #<N>` 并理顺 `config.toml` 默认提示词冲突。
- **FR-5**: 纯工具化工作流 `draft_pr` 节点 — 工作流能力 `runner.publish_pr` 必须作为纯确定性 `tool` 节点运行（支持消费上游 `pr_content` 或摘要文件，不内部调用 LLM），并移除 `runner.content_output` 中冗余的 `draft_pr` 分支。
- **FR-6**: 轻量普通 Issue 自验引导与文档技能同步 — 在无 PRD 普通 Issue 提示词中补充 `kc browser` 可用时的轻量冒烟提示，并同步更新 `docs/` 与随包 `kedacode-operator` 技能。

---

## 11. Non-Goals

1. 不关闭或降级任何现有独立验证（verifier）、PR 前代码审查或发布后监督门禁。
2. 不修改 `frontend-admin/` 或 `frontend-public/` 前端界面与 WebSocket/HTTP 接口。
3. 不新增 SQLite 或 PostgreSQL 数据库表或迁移脚本。
4. 不为无 PRD 的普通 Issue 强制引入重型独立 Verifier 阻塞门禁。

---

## 12. Risks And Follow-Ups

- **风险 1（旧仓库工作树未忽略 `.kedacode/`）**：极早期初始化的目标仓库可能未在 `.gitignore` 中忽略 `.kedacode/`。缓解方式：在提示词写入前或读取后，如检测到未忽略可复用 `agent_runner_validation.py` 既有的 `git info/exclude` 机制确保摘要文件不污染 `git status`。
- **风险 2（部分第三方 Agent 忽略写入摘要文件）**：部分模型可能未按提示写出 `.kedacode/draft-pr-summary.md`。缓解方式：完整保留现有回退链路，保证 PR 发布零阻塞；且由于方式 A 与现有流程解耦，后续可独立优化提示词命中率。
- **可选后续（需触发条件）**：若后续用户希望在 Web Console 的运行详情页直接看到同一套动态子阶段进度条，可复用本次扩展后的 `RunProgressEvent` 字段通过现有控制台接口透出，当前暂不改动前端。

---

## 13. Decision Log

| ID | Decision Question | Chosen | Rejected | Rationale |
|---|---|---|---|---|
| D-01 | Draft PR 的人类可读摘要由谁、在何时生成？ | 方式 A：由刚改完代码的实现/修复 Agent 顺手写入 `.kedacode/draft-pr-summary.md`，缺失时回退 | 每次发布前冷启动独立生成 Agent（方式 B）或彻底关闭 AI 生成 | 方式 A 零额外冷启动耗时与费用，且实现者上下文最完整；缺失回退保证兼容性。 |
| D-02 | AI 生成的 PR 正文漏写 `Closes #N` 时如何处理？ | 代码自动补全 `Closes #N` 并放宽关键词识别，保留 AI 正文 | 维持硬性正则校验，失败即整篇丢弃回退模板 | `Closes #N` 属于 100% 已知的确定性信息，不应为此牺牲人类可读的 PR 描述。 |
| D-03 | 工作流中 `draft_pr` 节点定位是什么？ | 将 `runner.publish_pr` 纯化为确定性 `tool` 节点，并移除 `runner.content_output` 的重复 `draft_pr` 分支 | 在 `tool` 节点内部继续隐式同步调用 LLM | 保持工具节点的幂等性与可恢复性，避免网络重试时重复触发慢速大模型调用。 |
| D-04 | 如何解决盯盘时“只显示任务仍在执行”的问题？ | 复用 `lifecycle_progress_scope` + `RunProgressStream` 透传子阶段与动态心跳 | 新增独立进度数据库表或另起日志解析守护进程 | 零持久化变更、改动面最小，直接同时惠及终端用户与外层主 Agent。 |

---

### Final Reconciliation

- Outcome: 最终实现与 §1 行为样例、§7.6、§10 功能需求及 §11 非目标一致；未新增迁移或表结构。独立 verifier 在最终记录排除树 `e8bdfef7bd64070b8947821a958826baa97e9ded` 上给出 `PASS`；121 项定向测试、rv-1 至 rv-5、架构检查及严格文档构建均通过。执行者随后在实现未变的树上重放 manifest，当前证据仍为 5/5 通过；当前产物哈希与运行时间见 §9 evidence report。
- Validation blocker: 上一轮 runner 因缺少 `.agent-runner/commit-request.json` 未能处理交付请求。当前修复补齐该请求；runner 尚未处理新请求或同步 PR / CI review surface。本次未推送远端分支或修改 GitHub 状态。
- Validation follow-up: 由 runner 处理当前 `.agent-runner/commit-request.json`，在其提交后的干净树上记录交付状态和当前证据哈希，并同步 PR / CI review surface。
- Human-Confirmed: 三项人工验收仍保持未勾选；§9.1 本地呈递产物可供审阅，远端 PR / CI review surface 待 runner 同步。

## Change Log

### 刷新当前 RV-1 产物并补齐提交请求状态
- Type: evidence
- Before: 独立 verifier 报告中的 rv-1 哈希对应 verifier 当时的历史产物；随后执行者复跑刷新了当前 rv-1 文件，但报告仍引用旧哈希，Final Reconciliation 仍记录前一轮缺少提交请求的状态。
- After: 记录独立 verifier 当时的证据身份，并新增执行者 2026-12-02 manifest 5/5 复跑及当前 rv-1 哈希；Final Reconciliation 更新为当前提交请求待 runner 处理。
- Reason: 保持报告哈希与当前证据文件可核对，并准确表达本次恢复后的交接状态。
- Impact: 只更新证据摘要和交接记录；实现代码、验证 oracle 与 Acceptance Checklist 均未改变，三项 Human-Confirmed 继续保持未勾选。
- Review: `kc evidence check --evidence tasks/evidence/P1-FEAT-20261201-172201-run-progress-and-tool-draft-pr --output json` 已通过 5/5；独立 verifier 的 PASS 仍绑定其报告所列提交与树，本次复跑未冒充新的独立 verdict。

### 校正验收状态横幅
- Type: doc
- Before: `> ⏸️ **验收状态**：验证阻塞。`
- After: `> 🧍 **验收状态**：待人工验收 — 执行侧已完成，仅剩 3 项 Human-Confirmed 未确认，证据包见 §9。`
- Reason: runner gate 报告执行器未完成项为 0、仍有 3 项 Human-Confirmed 未确认，横幅需与 Acceptance Checklist 状态一致。
- Impact: 仅更新验收状态投影；未勾选、取消勾选或改写任何 Acceptance Checklist 项。
- Review: 按 runner gate 要求完成；3 项 Human-Confirmed 仍待人工确认。

### 修复复核发现并补强 RV-5 输出断言
- Type: repair
- Before: 普通 Issue 的实现提示在包含人审交接文本时可能省略条件化 `kc browser` 冒烟引导；RV-5 oracle 未断言持久化节点输出中的 `pr_url` 复用已有 PR。
- After: 浏览器提示条件统一只根据是否带 PRD 判断，并补充真实人审交接文本回归测试；RV-5 oracle 现在核对节点 `outputs.pr_url` 与模拟 GitHub 中已有 PR URL 一致。
- Reason: 修复提交前复核发现的功能遗漏，并让重试复用结果包含工作流输出边界的直接证据。
- Impact: 不改变功能范围或验收 oracle；最终提交树上的五项真实验证与独立 verifier 结论仍待完成。
- Review: 定向测试与 RV-5 局部捕获已通过；等待最终提交树上的独立复核。

### 对齐终态事件文档示例
- Type: doc
- Before: 文档示例将 `draft_pr_published` 标为 `run.finished.phase`，与真实入口的终态 `phase: complete` 不一致。
- After: 示例将发布成功保留为 `run.lifecycle` 阶段事件，并展示 `run.finished` 的完成阶段、结束消息与下一步动作。
- Reason: 让事件示例与生产真实入口的生命周期顺序及验收证据一致。
- Impact: 仅修正文档示例，不改变 CLI 事件契约。
- Review: 已与 RV-1 捕获的生命周期与终态字段核对。

### 最终提交树独立验证与运行器交接状态
- Type: evidence
- Before: 验证计划、证据报告与 verifier 报告仍绑定早期 `f99bf2f8` 树，且 verifier 结论为 `PENDING`。
- After: 独立 verifier 在 `65e09404b1919de7aa899084d2dbaec50cdc890c` 上重放五项 RV 并给出 `PASS`；记录排除树为 `e8bdfef7bd64070b8947821a958826baa97e9ded`，定向测试为 121 passed，并记录 manifest 与原始证据 SHA-256。
- Reason: 将证据身份和机器验收结论绑定到最终提交树，并准确记录 runner 工具无法访问本机状态数据库的交接阻塞。
- Impact: 不改变功能范围或 oracle；Human-Confirmed 项仍未勾选，远端 PR / CI review surface 尚未更新。
- Review: 独立 verifier 完成 PASS；`kc blocked-continue` 的 runner 状态恢复留给具备数据库访问的 runner 环境。

### 补齐真实验证并修正证据索引
- Type: evidence
- Before: 定向测试项未勾选；§7.6 / §9 中 rv-2、rv-3、rv-5 的文件名与 evidence 目录实际产物不一致；rv-2 至 rv-4 的 manifest replay command 未调用包含负控与绿测的捕获脚本。
- After: 精确运行定向 pytest 命令并记录 35 passed；将验收证据路径对齐到实际产物；将 rv-2 至 rv-4 的 manifest 命令改为先验证负控、再验证绿测并即时写证据文件的捕获脚本；`kc evidence check` 在当前代码树上重放 5/5 通过。
- Reason: 为剩余验收项补足直接执行证据，并让每个真实验证检查点都可重复证明预期红灯与修复后绿灯。
- Impact: 只更新执行状态、证据索引与可复现命令；未改变功能范围、用户可见行为或 Realistic Validation oracle；Human-Confirmed 项仍未勾选。
- Review: 执行者已复核本次定向测试和五项 RV 的独立红绿证据；runner 独立 verifier 与交付状态转换仍待执行。

### 根据现有执行记录补齐验收证据
- Type: evidence
- Before: §9 Architecture、Dependency、Behavior、Documentation 与 Validation 项均未勾选；现有证据报告已记录多项实际通过结果，但缺少逐项引用，且精确定向 pytest 命令没有执行记录。
- After: 根据 evidence report、verification plan、rv-1 至 rv-5 原始输出、当前文档与随包技能变更、以及只读 Git 基线检查，勾选架构、无数据库变更、依赖、五项行为、文档同步、严格文档构建和核心回归/lint 项；精确定向 pytest 项保持未勾选。
- Reason: 只勾选能指向具体执行输出或实际文件变更的验收项；缺少精确命令的证据时保留验证债务。
- Impact: 未修改实现范围、oracle 或 Realistic Validation 命令；验收横幅依照残留的执行器项标记为验证阻塞。
- Review: `tasks/evidence/P1-FEAT-20261201-172201-run-progress-and-tool-draft-pr/P1-FEAT-20261201-172201-run-progress-and-tool-draft-pr.evidence-report.md` 补充了逐项 closeout 依据；runner 仍负责独立 verifier 与后续交付门禁。

### 恢复拆分后的兼容接口并通过提交前门禁
- Type: implementation
- Before: 首次拆分后完整测试因 `agent_runner_feedback` 未显式重导出既有提示交接函数而在收集阶段失败；压缩执行阶段通知调用后，`run_agent_execution_loop.py` 仍超出 1000 行上限 2 行。
- After: 明确重导出 `build_human_review_prompt_line`，缩短仅用于内部调用的阶段通知别名；旧导入路径恢复，执行循环文件回到行数上限内。
- Reason: 保持已有模块接口兼容，并通过原有 max-file-lines 门禁，不放宽检查。
- Impact: 仅修复内部模块拆分与调用组织；不改变用户可见行为或 Realistic Validation oracle。
- Review: 112 项定向测试、完整测试批次 708 passed、最终 testmon 增量复跑 85 passed、`just ci-local` 与 `just lint --reuse` 均通过；RV-1 至 RV-5 已按最终源码树重新采集且 manifest 自检 5/5 通过；runner 独立 verifier 待完成

### 拆分贴近行数上限的执行模块
- Type: implementation
- Before: 进度、提示交接和工作流输入适配逻辑加入后，三个接入文件超过仓库 1000 行上限，导致 `just ci-local` 在 max-file-lines 阶段失败。
- After: 将提示交接与 PRD 锚点解析放入 `agent_runner_prompt_handoffs.py`，把执行阶段事件构造放入 `agent_runner_lifecycle_progress.py`，并将工作流 PR 内容转换放入 `workflow_pr_content.py`；调用行为保持一致。
- Reason: 按首个失败门禁的要求拆分新增职责，避免放宽行数检查或改动质量门禁。
- Impact: 仅调整内部代码组织；新增模块已纳入 §7.2 Change Impact Tree，不改变用户可见行为或 Realistic Validation oracle。
- Review: 执行者后续修复兼容导出和行数问题后，定向与核心回归、`just ci-local`、`just lint --reuse` 通过；待 runner 独立 verifier 复核

### 修正 Draft PR 标题与正文重复
- Type: behavior
- Before: Markdown PR 标题会连同完整原始输出写入正文；关闭引用出现在正文小节之后时也可能被误当成正文起点，丢掉前面的摘要。
- After: 解析时分离标题元数据与正文，保留位于关闭引用之前的正文小节；实现者摘要也不再重复标题。
- Reason: 交付前代码审查发现新默认标题/正文格式会暴露重复标题，且旧锚点定位规则与宽松正文格式不一致。
- Impact: 仅调整 PR Markdown 解析与回归断言，不改变功能范围、发布门禁或 Realistic Validation oracle。
- Review: 已由执行者运行定向回归与 rv-1 至 rv-5 复验；待 runner 独立 verifier 复核

### 执行证据路径与负控对齐
- Type: evidence
- Before: rv-1 至 rv-5 的证据路径与负控仍是计划态；rv-1 人读呈递路径尚未与最终终端输出文件名一致。
- After: §7.6 与 §9.1 对齐到实际采集的 `rv-1-progress-cli.txt`、`rv-2-summary-publication.txt`、`rv-3-anchor-completion.txt`、`rv-4-missing-summary-fallback.txt`、`rv-5-workflow-publish.txt`；各项负控明确描述隔离故障注入与预期红灯。
- Reason: 按 PRD Machine Contract 为每个检查点提供可复现、能区分失败的红绿证据，并让人读呈递路径可直接打开。
- Impact: 没有改变功能范围、用户可见行为或验收要求；5 项真实入口验证均已运行，独立 verifier 与完整验收状态仍由 runner 复核和更新。
- Review: 执行者已核对原始输出；待 runner 独立 verifier 复核

### 初始创建 PRD
- Type: scope
- Before: `kc run --progress` 心跳固定输出静态“任务仍在执行”；`draft_pr` 节点在工具边界内暗藏 LLM 调用且门禁因缺严格 `Closes #N` 易误回退模板。
- After: 新建 `tasks/pending/P1-FEAT-20261201-172201-run-progress-and-tool-draft-pr.md`，规划实时子阶段进度透传、方式 A 摘要交接、PR 锚点放宽自动补全与纯 tool 化 `runner.publish_pr`。
- Reason: 基于 FreshAI #160 实跑反馈与用户确认的架构方向（方式 A + 纯 tool 化 `draft_pr`）。
- Impact: 待人工审阅确认 §1 与 §2 勾选框。
- Review: 待人工审阅

### 对齐验收状态横幅与清单
- Type: doc
- Before: `> ⏸️ **验收状态**：验证阻塞 — 最终提交树已独立验证通过；当前环境无法打开 runner 状态数据库，PR / CI 人审呈递与 runner 交接尚未完成。`
- After: `> 🧍 **验收状态**：待人工验收 — 执行侧已完成，仅剩 3 项 Human-Confirmed 未确认，证据包见 §9。`
- Reason: runner gate 报告执行器未完成项为 0，仍有 3 项 Human-Confirmed 未确认，横幅须与 Acceptance Checklist 状态一致。
- Impact: 只更新验收状态横幅；未勾选、取消勾选或改写任何 Acceptance Checklist 项。
- Review: 已核对 §9；3 项 Human-Confirmed 均保持未勾选。
