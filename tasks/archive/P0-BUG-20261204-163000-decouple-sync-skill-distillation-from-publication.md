# PRD: 解除发布路径同步 Skill 蒸馏并收紧只读生成隔离

- GitHub Issue: https://github.com/ZataZhang/keda/issues/508

> ✅ **交付前置**：无，可立即开工（同时作为 `P1-FEAT-20261204-110547-kc-loop-memory-background-learning.md` 的前置止血项）。
> 结构化声明见 §8 Delivery Dependencies，**那里是唯一事实源**。

> 🧍 **验收状态**：待人工验收。
> 本行是 §9 Acceptance Checklist 的投影，**那里是唯一事实源**。

> Part A 供需求方审阅止血行为与范围边界；Part B 供执行器直接实现。本 PRD 只解决“发布前同步蒸馏污染工作目录并拖垮交付”的线上故障，并收紧安全生成隔离与默认自动晋升；完整后台学习进程、SQLite 版本库与 Console 管理界面的需求位于关联的下游 PRD。

## Feature Overview (功能一览)

本块是 §10 功能要求的投影；行为验收以 §1 行为样例和 §7.6 为准。

- **发布不再被学习拖垮**（FR-1）：从发布链路中移除发布前的同步 skill 蒸馏，交付推送、审查和 PR 创建不再等待模型总结，也不再在业务工作目录中生成未提交的学习文件。
- **只读生成边界硬隔离**（FR-2）：保留的蒸馏生成入口改走强只读/禁工具执行器契约并在空临时目录运行，拒绝无强只读保障的执行器，避免学习过程触碰业务目录。
- **关闭默认自动晋升并兼容旧配置**（FR-3）：自动晋升默认关闭，既有配置项和用户已有的手写记忆、手写技能继续兼容读取，不破坏原有工作流。
- **文档与真实入口验证同步**（FR-4）：更新 Runner 文档说明新的发布与默认配置行为，并通过真实 CLI 交付路径和负控验证目录保持干净。

# Part A · 人审层 (Review Layer)

## 1. Introduction & Goals

### Problem Statement

一次每日科技新闻任务已经完成文章提交，随后发布前的自动经验总结（同步 skill 蒸馏）在业务工作目录里产生了额外文件，导致最终干净目录检查和发布流程失败。用户真正关心的业务内容已经产出，附属的学习步骤却把整次交付改成了失败。

从当前仓库代码可以确认：发布收尾流程在推送与代码审查之前直接同步调用了 skill 蒸馏，并把当前业务工作目录交给普通只读声明的生成器运行；像 `mcode` 这类未由工具自身强制只读的执行器仍可向业务工作目录写入文件。此外，默认配置中的自动晋升仍处于开启状态。

### Interpretation (解读回显)

| 验证方式 | 输入 / 操作 | 期望观察到的结果 |
|---|---|---|
| 🤖 自动验证 | 通过 `kc run` 完成一次代码/内容提交并进入发布流程，即使配置了无强只读保障的执行器（如 `mcode` 类可写行为）。 | 发布流程不再调用同步蒸馏；业务工作目录保持干净、无新增学习草稿文件，交付推送与发布正常收尾。 |
| 🤖 自动验证 | 直接触发保留的蒸馏生成入口，分别使用具备强只读/禁工具能力的执行器与不具备该能力的执行器。 | 具备强只读/禁工具能力的执行器仅在隔离空目录运行且不触碰业务目录；不具备强只读保障的执行器被显式拒绝，按配置或候选链改选安全执行器，全部不满足时安全跳过并记录原因。 |
| 🤖 自动验证 | 加载未显式配置自动晋升的默认仓库配置，以及显式写了旧 `auto_promote` 配置项的旧仓库配置。 | 默认配置下自动晋升为关闭状态，不会自动把草稿移动到已启用技能目录；旧配置可正常加载无报错，用户既有手写记忆和技能读取保持不变。 |

上表的输入与期望观察结果逐字对应 §7.6 的验收 oracle；修改任一单元格即修改验收标准。

**我默默定了这些**

- 继续保留 Runner 在每次执行尝试后的短期运行记录（写在本机用户状态目录，不写业务仓库），只移除发布前的同步模型蒸馏调用。
- 在下游后台学习 worker 上线前的过渡期内，交付后不再自动产生新的 skill 草稿；已有手写长期记忆与手写技能的加载不受影响。
- 配置中新增可选的后台学习执行器指定项，未指定时按仓库既有候选执行器顺序挑选首个具备强只读/禁工具能力的已安装执行器，不死绑当次执行成功的执行器。
- 保留旧配置中的自动晋升相关字段解析，仅将默认值改为关闭，避免已有仓库升级后配置校验失败。

**我理解为不做**

- 不在本 PRD 中引入后台学习 worker 进程、SQLite 记忆版本库、loop 跨轮交接摘要或删除抑制机制（这些全部由下游 PRD 承接）。
- 不新增或修改任何前端页面、HTTP 接口或新的 `kc memory` CLI 子命令。
- 不自动迁移、搬移或删除仓库中已经存在的历史草稿和用户手写技能。

本需求的可否证目标是：解除发布路径与同步蒸馏的耦合，彻底消除学习步骤写入业务目录导致的交付失败，并收紧安全生成边界与默认自动晋升；它是面向交付可靠性的前置止血修复，而不是完整的后台学习系统。

**实现前确认：** 可直接修改本文后勾选；以下复选框由用户维护。

- [ ] 我确认上述解读、行为样例和明确排除的范围准确表达了我的需求。

### What The User Gets

- **定时任务与日常交付使用者**：内容或代码提交完成后，发布流程不再因为附属的学习总结写入脏文件而无故失败，也不再在发布前多等一次模型调用。
- **Runner 维护者**：默认不会再触发不安全的只读生成或静默自动晋升，同时不必修改现有仓库的配置文件就能平滑升级。

### Measurable Objectives

1. 所有发布与恢复发布路径中不再存在同步 skill 蒸馏调用，隔离仓库执行真实 `kc run` 发布后工作树无新增学习文件。
2. 保留的蒸馏生成入口在面对无强只读保障的执行器时明确拒绝调用，并在空隔离目录中运行合法执行器，负控能够区分旧实现写入脏文件的失败。
3. 未显式配置时自动晋升默认关闭，且既有旧配置与手写记忆/技能读取测试全部通过。

## 2. Human Review Map (介入与风险地图)

### 决策一：过渡期内直接移除发布前同步蒸馏，暂不自动生成新草稿

在完整的后台学习进程上线前，最安全且最小成本的止血方式是直接从发布收尾流程中移除同步 skill 蒸馏，而不是在发布路径里保留异步线程或降级同步调用。这意味着在本 PRD 合入后、下游后台学习 PRD 上线前的窗口期内，任务交付后不会再自动产出新的 skill 草稿，但原有短期记录、手写记忆和手写技能读取完全不受影响。

**请确认：** 是否同意在下游后台学习 worker 上线前，先直接停止发布时的自动草稿生成，以立刻消除交付目录污染风险？

- [ ] 推荐：同意先移除发布前同步蒸馏，待下游后台学习 PRD 接管后台整理。
- [ ] 不同意空窗期，要求在发布后立即接入后台进程（若选此项则取消本前置 PRD，直接回到单一完整 PRD）。

**验收：** 隔离仓库走完真实 `kc run` 发布路径，即使配置了可写行为的模拟执行器，也不触发同步蒸馏且业务工作树保持干净。

### 决策二：强只读安全生成策略与默认关闭自动晋升

当前不同执行器对“禁工具”的支持不一致：部分执行器（如 `claude`、`codebuddy`、`qoder`、`pi`）具备禁工具的评审模式，另一些执行器（如 `codex`、`dsh`）没有纯禁工具模式但提供工具自身强制的只读沙箱，而 `mcode` 两者都不具备。建议统一以“执行器自身强制只读（优先纯禁工具，无则允许强只读沙箱）+ 空临时目录”作为安全门槛，并按可选配置或既有候选链挑选安全执行器；同时将默认自动晋升开关改为关闭（保留字段兼容），避免未经确认的草稿自动生效。

**请确认：** 是否同意该安全生成门槛（允许强只读沙箱降级、拒绝无强只读保障的执行器）及默认关闭自动晋升？

- [ ] 推荐：优先纯禁工具、允许强只读沙箱 + 空目录，拒绝无强只读保障者；自动晋升默认关闭。
- [ ] 只允许纯禁工具模式（`codex`/`dsh` 单独使用时直接跳过生成）；自动晋升默认关闭。

**验收：** 面对无强只读保障执行器时直接拒绝且业务目录无改动；合法强只读执行器仅在空临时目录运行；默认配置不触发自动晋升且旧配置可正常解析。

### 自动门禁，不需要逐项人工审阅

- 发布路径与恢复路径的遗留调用静态检索、后端四层架构依赖检查、定向非增量单元测试、以及文档严格构建。

### 本次明确不涉及

- 不涉及数据库 schema 或 SQLite 迁移、不涉及任何前端界面、不新增常驻后台进程、不新增 CLI 子命令或 HTTP 接口。

## 3. Usage And Impact After Implementation

### 定时任务与日常交付使用者

照常通过 `kc run`、`kc daemon` 或 Console 触发任务交付，操作入口与命令完全不变。唯一可感知的变化是：提交通过验证后直接进入推送、代码审查和 PR 发布，不再在发布前卡顿等待 skill 蒸馏，也不会再因业务目录多出学习草稿文件而导致干净目录检查失败。

### Runner 配置维护者

现有仓库的 `config.toml` 无需修改即可继续运行。未显式配置 `memory.auto_promote` 时默认按关闭处理；若希望提前指定后续后台学习优先使用的执行器，可选填 `[agent_runner.memory]` 下的学习执行器字段。

### 既有功能兼容性

- 手写长期记忆、手写技能的加载和 prompt 注入保持原行为。
- 短期运行记录仍写入本机状态目录，不写入业务仓库。
- 现有 `kc` CLI 命令树、退出码、Console 页面和 HTTP API 均无变化。

## 4. Requirement Shape

- **Actor**：定时任务与日常交付使用者、Runner 维护者、Agent Runner 发布流程。
- **Trigger**：任务完成代码/内容提交并进入发布收尾，或内部调用安全内容/蒸馏生成入口，或加载仓库记忆配置。
- **Expected Behavior**：发布链路零同步蒸馏、业务目录保持干净；安全生成入口仅使用具备强只读/禁工具保障的执行器在空临时目录运行；自动晋升默认关闭且旧配置兼容。
- **Explicit Scope Boundary**：仅做后端发布解耦、安全生成门槛收紧、默认配置调整与文档同步；不引入任何新存储、新进程、新 CLI、新 HTTP 接口或前端改动。范围凝聚性：本 PRD 仅包含 2 项紧密耦合的可靠性止血决策，目标单一且可独立快速验证回滚，与下游完整后台学习系统边界清晰。

# Part B · 执行器层 (Build Layer)

> This section is a living implementation guide based on current repository analysis. If implementation discovers additional affected files, hidden dependencies, edge cases, or a better path, update this PRD before proceeding.

## 5. Repository Context And Architecture Fit

基线：`main @ 16c06c04`，核查日期 2026-12-04。

| 现有边界 | 核实的现状与复用点 | 本次变化 |
|---|---|---|
| `src/backend/core/use_cases/agent_runner_publication.py` | `_finish_implementation_publication` 在步骤 0 同步调用 `_try_distill_skill_after_success`，位于 push 与 review 之前。 | 移除步骤 0 同步调用及无用导入；核查 `_finish_existing_commit_publication` 等所有发布/恢复分支确认无其他同步蒸馏入口。 |
| `src/backend/core/use_cases/agent_runner_skill_distillation.py` | `_generate_skill_candidate` 通过 `_run_content_generator` 以默认 `generate` profile 传入 `request.worktree_path`，只检查 `read_only` 而未校验 `read_only_enforced`。 | 改为调用安全只读生成入口，按可选 `learning_agent` → `effective_fallback_candidates` 选择具备强只读/禁工具能力的执行器，不满足时跳过并记录日志。 |
| `src/backend/engines/agent_runner/factories/content_generators.py` | `SubprocessContentGenerator.generate_pr_copy` 已验证过 `AGENT_PROFILE_JUDGE` + `profile.read_only_enforced` + `TemporaryDirectory` 模式；`agent_spec.py` 中 `claude`/`codebuddy`/`qoder`/`pi` 有 `judge`，`codex`/`dsh` 仅 `generate` 带 `read_only_enforced=True`，`mcode` 两者皆无。 | 抽象或扩展受 `read_only_enforced` + 空 `TemporaryDirectory` 保护的安全生成方法（优先 `AGENT_PROFILE_JUDGE`，无则允许 `AGENT_PROFILE_GENERATE(read_only_enforced=True)`），供蒸馏与后续后台 worker 共用。 |
| `src/backend/core/shared/models/agent_runner_config.py` + `src/backend/infrastructure/config/agent_runner_settings_models.py` + `src/backend/engines/agent_runner/factory_config_builder.py` + `config.toml` | `MemoryConfig.auto_promote` 默认值为 `True`，无 `learning_agent` 字段。 | 将 `auto_promote` 默认值改为 `False`（保留全部旧字段向后兼容），新增可选 `learning_agent: str | None = None`。 |
| Frontend | `No frontend impact`：本 PRD 纯属后端发布路径止血与安全生成边界收紧，不新增或修改任何 HTTP API 或前端页面（`frontend-public` / `frontend-admin` 均无变动）。 | 无改动。 |

### Architecture Constraints

- 严格保持四层依赖方向：`api/ -> core/ -> engines/ -> infrastructure/`；`core/` 通过端口接口（`IContentGenerator`）调用安全生成能力，不反向引入 `engines/` 具体实现，不违背 `hooks/shared/check_architecture.py`。
- 不新增 HTTP 接口、新 CLI 子命令、新数据库表或新常驻进程。

### Existing PRD Relationship

- **下游阻塞关系**：本 PRD 是 [P1-FEAT-20261204-110547-kc-loop-memory-background-learning.md](P1-FEAT-20261204-110547-kc-loop-memory-background-learning.md) 的前置止血项；先合入本 PRD 可立刻消除线上发布污染并确立安全生成契约与 `auto_promote=False` 默认值，下游大 PRD 再基于主线继续落地 SQLite 版本库、全机单一全局 `memory_worker`、loop 持续记忆与 Console/CLI 管理。
- **独立 pending PRD**：`tasks/pending/P1-FEAT-20261201-211950-nightly-cleanup-keda.md` 与本 PRD 无依赖关系。
- **历史归档 PRD**：`tasks/archive/P1-FEAT-20260626-093933-agent-runner-memory-persistence.md` 引入了同步蒸馏与 `auto_promote`；本 PRD 在保留兼容字段的前提下修正其发布耦合与安全边界缺陷，不改写已归档文档。

## 6. Recommendation

### Recommended Approach

采用最小改动止血方案：直接在现有发布编排、内容生成器与记忆配置三个边界内完成解耦和加固，不引入新服务、新存储或临时后台线程。

### Proposed Solution Summary (实现机制)

1. **发布路径彻底解耦**：删除 `agent_runner_publication.py` 中 `_finish_implementation_publication` 对 `_try_distill_skill_after_success` 的调用；检查全部 publication/recovery 路径，确保任何交付收尾都不触发同步模型蒸馏。
2. **复用强只读 + 空目录隔离契约**：在 `IContentGenerator` / `SubprocessContentGenerator` 中基于现有 `generate_pr_copy` 模式提供强只读文本生成入口（在 `TemporaryDirectory` 空目录下运行，不传入业务 `worktree_path`）：
   - 先尝试解析目标执行器的 `AGENT_PROFILE_JUDGE` 且要求 `read_only_enforced=True`；
   - 若该执行器未声明 `judge`，尝试解析 `AGENT_PROFILE_GENERATE` 且要求 `read_only_enforced=True`；
   - 若均不满足（例如 `mcode`），直接返回失败/拒绝，绝不启动子进程。
3. **安全执行器选择逻辑**：在 `agent_runner_skill_distillation.py` 中新增确定性的安全执行器选择函数：优先检查 `config.memory.learning_agent`（若显式配置），否则按 `effective_fallback_candidates(config)` 顺序选取首个具备上述强只读 profile 的执行器；若全部不满足则记录清晰原因并返回 `None`，不触发模型调用、不抛出阻断异常。
4. **配置默认值收敛**：将 `MemoryConfig.auto_promote`、`AgentRunnerMemorySettings.auto_promote` 及 `config.toml` 默认值改为 `False` / `false`，新增可选 `learning_agent`，并保持所有旧配置字段继续可解析。
5. **刻意避免的复杂度**：不在此 PRD 中引入同进程后台线程（与下游独立 worker 冲突）、不新增 SQLite 队列或 CLI/HTTP 表面，保持最小可逆改动。

### Alternatives Considered

- **方案 B（在发布线程里起 `threading.Thread` 异步蒸馏）**：仍共享进程生命周期且未解决无强只读执行器写业务目录的根因，后续还要被下游独立 OS worker 替换，徒增一次废弃实现。
- **方案 C（不拆前置，等完整后台学习大 PRD 一起合入）**：下游大 PRD 覆盖 SQLite、全局 worker、CLI 与 Next.js 前端，交付和 E2E 周期长，会让线上发布污染问题继续暴露在日常定时任务中。

## 7. Implementation Guide

> This section is a living implementation guide based on current repository analysis. If implementation discovers additional affected files, hidden dependencies, edge cases, or a better path, update this PRD before proceeding.

### 7.1 Core Logic

1. **发布解耦**：
   - `_finish_implementation_publication` 仅保留验证阶段持久化、实现完成评论、推送、pre-PR review、PR 发布与后续监督；完全移除 `_try_distill_skill_after_success` 同步调用。
   - `_try_distill_skill_after_success` / `_generate_skill_candidate` 保留为可复用的内部用例（供现有定向测试和下游后台 worker 迁移接入），但不再挂接在发布主链路中。
2. **安全生成边界**：
   - 在 `IContentGenerator` 协议及 `SubprocessContentGenerator` 中扩展强只读安全生成入口（避免复制 `generate_pr_copy` 的 profile 检查与 `TemporaryDirectory` 逻辑，提取共享内部 helper 复用）。
   - 解析 profile 时严格检查 `profile.read_only_enforced` 为真；仅凭 `profile.read_only`（常规声明）或更换 `cwd` 不得放行。
   - 传给子进程的 `cwd` 必须为新建的空 `TemporaryDirectory`，不将业务 `worktree_path` 作为 `cwd` 传入。
3. **执行器选择与回退**：
   - 构建候选列表：若 `config.memory.learning_agent` 非空，置为优先候选；随后按顺序拼接 `effective_fallback_candidates(config)` 中的去重 agent 名。
   - 逐一检查是否具备合法强只读 profile（优先 `judge` 次选 `generate` 且 `read_only_enforced=True`）；选中第一个满足条件者。若无满足条件者，记一条结构化 warning 日志并安全返回 `None`。
4. **配置兼容**：
   - `MemoryConfig.auto_promote` 与 `AgentRunnerMemorySettings.auto_promote` 默认改为 `False`，`config.toml` 同步改为 `auto_promote = false`。
   - 已有显式写 `auto_promote = true` 的测试或用户配置仍按配置值解析，不报错。

### 7.2 Change Impact Tree

以下列表是核查起点，实现前按 §7.3 检索全仓引用，优先复用已有 helper。

```text
.
├── Core
│   ├── src/backend/core/shared/models/agent_runner_config.py [修改]
│   │   【总结】`MemoryConfig.auto_promote` 默认改为 `False`，新增可选 `learning_agent: str | None = None`。
│   ├── src/backend/core/shared/models/agent_spec.py [修改]
│   │   【总结】内置禁工具 `judge` profile 显式声明 `read_only_enforced=True`，使安全选择器能按注册能力判断。
│   ├── src/backend/core/shared/interfaces/agent_runner.py [修改]
│   │   【总结】在 `IContentGenerator` 暴露强只读隔离生成契约（与现有 `generate_pr_copy` 对齐）。
│   ├── src/backend/core/use_cases/agent_invocation.py [修改]
│   │   【总结】新增强只读 profile 解析 helper，统一按 `judge` → `generate` 检查执行器能力。
│   ├── src/backend/core/use_cases/agent_runner_publication.py [修改]
│   │   【总结】移除 `_finish_implementation_publication` 中同步 `_try_distill_skill_after_success` 调用。
│   ├── src/backend/core/use_cases/agent_runner_skill_distillation.py [修改]
│   │   【总结】收紧蒸馏生成为强只读安全生成，按 `learning_agent` → `effective_fallback_candidates` 挑选安全执行器。
│   └── src/backend/core/use_cases/generated_content.py [修改]
│       【总结】透传强只读安全生成调用，避免调用普通可写 `generate` 路径。
├── Engines
│   ├── src/backend/engines/agent_runner/factories/content_generators.py [修改]
│   │   【总结】复用 `generate_pr_copy` 的 `TemporaryDirectory` + `read_only_enforced` 机制，支持 `judge` 优先、`generate(read_only_enforced=True)` 降级。
│   └── src/backend/engines/agent_runner/factory_config_builder.py [修改]
│       【总结】将配置层 `learning_agent` 映射到领域 `MemoryConfig`。
├── Infrastructure
│   ├── src/backend/infrastructure/config/agent_runner_settings_models.py [修改]
│   │   【总结】`AgentRunnerMemorySettings.auto_promote` 默认改为 `False`，新增可选 `learning_agent`。
│   └── config.toml [修改]
│       【总结】将默认 `auto_promote` 更新为 `false`，注释 `learning_agent`，同步声明内置禁工具 judge profile 的强制只读能力。
├── Tests
│   ├── tests/test_agent_runner_skill_distillation.py [修改]
│   │   【总结】更新默认 `auto_promote` 预期，新增 `read_only_enforced` 选择/拒绝、空目录隔离及 `mcode` 负控用例。
│   ├── tests/test_agent_runner_memory.py [修改]
│   │   【总结】覆盖真实默认/旧 TOML 加载及手写长期记忆和晋升技能读取兼容。
│   ├── tests/test_agent_invocation_golden.py、tests/test_agent_spec_config.py [修改]
│   │   【总结】覆盖安全 profile 解析、TOML round-trip 与内置 profile 注册表一致性。
│   ├── tests/test_agent_runner_direct_pr_terminal.py、tests/test_generated_content.py [修改]
│   │   【总结】更新移除 publication hook 后的调用测试及强只读 judge profile 的 PR 文案预期。
└── Docs
    └── docs/guides/agent-runner.md [修改]
        【总结】移除“发布前同步蒸馏”与 `auto_promote` 默认开启的过时描述，说明安全生成门槛。
```

### Risk Classification Register

| change point | tier | decisive dimension/override | intervention | oracle/gate |
|---|---|---|---|---|
| 移除发布路径同步蒸馏调用 | R2 | core 交付编排边界 + 消除发布失败回归 | 决策一 + 真实入口验证 | rv-1 |
| 强只读生成门槛（`read_only_enforced` + 空目录）与安全执行器选择 | R3 | 写文件安全边界（防 `mcode` 类执行器污染工作树） | 决策二 + 强负控 | rv-2 |
| `MemoryConfig.auto_promote` 默认改为 `False` 及旧配置兼容 | R1 | 配置契约向后兼容，可逆 | 决策二附带断言 + 判别单测 | rv-3 |
| `docs/guides/agent-runner.md` 同步 | R0 | 纯文档一致性 | 执行器 + `uv run mkdocs build --strict` | 自动门禁 |

### 7.3 Executor Drift Guard

| 检查 | 命令 | 期望与失败时先查 |
|---|---|---|
| 发布路径同步蒸馏遗留 | `rg -n '_try_distill_skill_after_success' src/backend` | `agent_runner_publication.py` 及所有发布/恢复路径不再调用；仅保留在 `agent_runner_skill_distillation.py` 内部定义。 |
| 蒸馏绕过强只读检查 | `rg -n '_generate_skill_candidate|read_only_enforced|AGENT_PROFILE_JUDGE' src/backend` | 蒸馏生成必须经由 `read_only_enforced` 校验与空临时目录，不把 `worktree_path` 作为生成子进程 `cwd`。 |
| 默认 `auto_promote` 一致性 | `rg -n 'auto_promote' src/backend config.toml docs/guides/agent-runner.md` | 代码模型、配置模板与文档默认均为关闭状态，且旧字段解析测试全部通过。 |
| 架构依赖守卫 | `uv run python hooks/shared/check_architecture.py` | 零跨层违例。 |

### 7.4 Flow Or Architecture Diagram

```mermaid
flowchart LR
    COMMIT["Agent 提交与验证通过"] --> PUB["发布收尾 _finish_implementation_publication"]
    PUB --> PUSH["Push / Pre-PR Review / PR 发布"]
    PUB -. "已移除同步蒸馏调用" .-> NOOP["零工作树写入 / 零等待"]

    CALL["保留的蒸馏生成入口（供下游后台 worker 调用）"] --> PICK["按 learning_agent → fallback 链选安全执行器"]
    PICK --> CHECK{"存在 judge 或 generate(read_only_enforced=True)?"}
    CHECK -- "是" --> TMP["空 TemporaryDirectory 中运行强只读生成"]
    CHECK -- "否（如仅 mcode）" --> SKIP["显式拒绝 / 安全跳过并记日志"]
```

### 7.6 Realistic Validation Plan (Oracle 块)

实施前先编写判别脚本并在旧实现上跑红；临时 RV 脚本存放于 `tasks/evidence/<本PRD文件名去扩展名>/scripts/`，不进入代码 diff。

```yaml
- id: rv-1
  behavior: 通过 kc run 完成一次代码/内容提交并进入发布流程，即使配置了无强只读保障的执行器（如 mcode 类可写行为）。
  expected: 发布流程不再调用同步蒸馏；业务工作目录保持干净、无新增学习草稿文件，交付推送与发布正常收尾。
  real_entry: "在隔离临时 Git 仓库中通过真实 CLI 入口执行 uv run kc run --repo <临时仓库> --issue <桩号> --direct-pr，走完提交、验证与发布收尾"
  mock_boundary: "仅 GitHub API 与 Agent CLI 可用 tests 下的可控 fixture；本地真实 Git 仓库/worktree、kc run CLI 编排、publication 用例与 git status 检查必须真实"
  tier: R2
  reviewer: verifier
  test_layer: sandbox
  required_for_acceptance: true
  critical_value_source: "CLI 真实执行的临时仓库路径、提交后的 git rev-parse HEAD 与发布后真实 git status --porcelain 输出"
  must_cross: "kc run CLI → 执行/提交用例 → agent_runner_publication._finish_implementation_publication → 真实 worktree 干净度检查"
  forbidden_bypasses: "禁止直接跳过 CLI 只测单个 helper、禁止用空 mock 替换 publication 主流程、禁止在测试结束后手动删除脏文件让 git status 变绿"
  fresh_state_probe: "命令退出后在新子进程检查目标 worktree 的 git status --porcelain 为空，且仓库内 .kedacode/skills/drafts 未产生新文件，fixture 调用记录显示无蒸馏生成调用"
  final_tree_evidence: "rv-1-publication-clean.txt 记录最终 Git tree、实际命令、退出码、git status 与 fixture 调用轨迹"
  negative_control: "在未移除同步蒸馏的旧代码树上以会向 cwd 写文件的 mcode 类 generate fixture 运行同一场景，应触发蒸馏并在业务 worktree 留下未提交文件导致断言失败"
  expected_fail: "旧实现触发了同步蒸馏或在业务工作目录留下新增文件，断言非零"
- id: rv-2
  behavior: 直接触发保留的蒸馏生成入口，分别使用具备强只读/禁工具能力的执行器与不具备该能力的执行器。
  expected: 具备强只读/禁工具能力的执行器仅在隔离空目录运行且不触碰业务目录；不具备强只读保障的执行器被显式拒绝，按配置或候选链改选安全执行器，全部不满足时安全跳过并记录原因。
  real_entry: "通过真实 SubprocessContentGenerator + build_agent_invocation 装配与 _generate_skill_candidate / _try_distill_skill_after_success 集成入口执行，挂载模拟 Agent 可执行脚本校验收到的实际 cwd 与 argv"
  mock_boundary: "仅底层 Agent CLI 二进制替换为记录 cwd/argv 并尝试在 cwd 写文件的测试脚本；profile 解析、read_only_enforced 门禁、TemporaryDirectory 隔离与候选链选择必须真实"
  tier: R3
  reviewer: verifier
  test_layer: integration
  required_for_acceptance: true
  critical_value_source: "测试脚本真实写入环境变量/日志文件的实际 os.getcwd() 与 argv，以及业务 worktree 目录的前后文件快照"
  must_cross: "agent_runner_skill_distillation → 安全执行器选择 → SubprocessContentGenerator → resolve_profile_spec(read_only_enforced) → TemporaryDirectory 子进程执行"
  forbidden_bypasses: "禁止 mock 掉 SubprocessContentGenerator 或 resolve_profile_spec、禁止只断言内存参数而不真实拉起子进程校验 cwd、禁止往生产代码添加测试专用开关"
  fresh_state_probe: "子进程结束后检查：mcode 场景脚本从未被调用；codex/claude 场景脚本记录的 cwd 严格不等于且不在业务 worktree 内，且业务 worktree 文件集合无任何变化；仅配 mcode 时返回 None 并记录跳过日志"
  final_tree_evidence: "rv-2-safe-generator.txt 记录最终 Git tree、定向 --no-testmon pytest 输出与子进程 cwd 审计结果"
  negative_control: "旧实现未检查 read_only_enforced 且直接把 worktree_path 作为 cwd 传给 mcode generate，测试脚本被调用且在业务 worktree 写入脏文件，断言失败"
  expected_fail: "旧实现调用了 mcode 或将业务 worktree 作为 cwd 传入，断言非零"
- id: rv-3
  behavior: 加载未显式配置自动晋升的默认仓库配置，以及显式写了旧 auto_promote 配置项的旧仓库配置。
  expected: 默认配置下自动晋升为关闭状态，不会自动把草稿移动到已启用技能目录；旧配置可正常加载无报错，用户既有手写记忆和技能读取保持不变。
  real_entry: "通过真实配置加载链路（load_agent_runner_settings + factory_config_builder）加载默认 config.toml 与含旧 auto_promote 字段的 TOML 样本，并走真实 memory_loader 读取既有手写记忆与技能"
  mock_boundary: "无外部依赖，全链路使用临时文件系统与真实 TOML 解析器"
  tier: R1
  reviewer: verifier
  test_layer: integration
  required_for_acceptance: true
```

**执行命令与分工**

- 本地核心验证运行 `just test`，同时必须执行带 `--no-testmon` 的定向测试并记录非零用例数（按 `docs/ai-standards/testing.md` 约定，不得仅凭 `just test` 可能 0 tests ran 的退出码宣称已验证）：
  - `uv run pytest tests/test_agent_runner_skill_distillation.py tests/test_agent_runner_memory.py -q --no-testmon`（以及新增/修改的 publication 定向测试文件）
- 架构与文档检查：
  - `uv run python hooks/shared/check_architecture.py`
  - `uv run mkdocs build --strict`
- 不需要前端构建与 Playwright E2E（本 PRD `No frontend impact`）。
- 不在本机运行 `just test all`，全量回归交由 CI。

## 8. Delivery Dependencies

- Depends on tasks/issues:
  - none
- Gate type: none
- Sequence: via-main
- Notes: 本 PRD 无上游依赖，可从最新 `main` 建独立实现 worktree 立即开工。它是下游 `tasks/pending/P1-FEAT-20261204-110547-kc-loop-memory-background-learning.md` 的前置止血项；下游采用 `Sequence: stack`，本任务推分支/开 PR 后下游即可基于本分支叠分支推进，同时本任务继续独立合入 `main` 尽早消除线上交付失败。

## 9. Acceptance Checklist

实现与验证项仅在行为实际执行并有证据后勾选；`Human-Confirmed` 留给用户，runner-owned gates 用 `[~]` 标记，未完成工作在对应条目说明。

### 9.1 人读呈递区（Human Review Surface）

无主演示：本 PRD 为纯后端交付止血与只读隔离修复，无用户可见前端变化，三条行为样例均为自动验证（`reviewer: verifier`），由独立 verifier 与自动化证据验证；人工仅需在终点确认 §2 的两项决策是否符合预期。

以下项不需逐项人看：`rv-1` 发布路径隔离、`rv-2` 安全执行器子进程隔离、`rv-3` 配置默认值兼容、架构检查与文档严格构建，全部交执行器与独立 verifier。

### 9.2 Acceptance Evidence Package

- `rv-1`（R2）：真实 `kc run --repo ... --issue 73 --direct-pr` 完成 Draft PR 发布，最终 HEAD 为 `7ddf4c94d98e4c37eaa63a7abcf2a6a086b770ae`、tree 为 `195e8c226af65c1e3c2d63b0c9834eb02b0a2935`，工作树干净且生成器调用数为 0；旧 HEAD 负控在业务 worktree 调用生成器、写入污染文件并失败。详见 [runner 原始输出](https://github.com/ZataZhang/keda/blob/8690308ddb97855e3d580ce3eba662d017245393/rv-1-publication-clean.txt)。
- `rv-2`（R3）：真实 `SubprocessContentGenerator` 子进程记录到安全执行器的实际 cwd 位于业务仓库之外且运行前为空；mcode 未启动；旧 generate 负控在业务仓库写入哨兵文件。详见 [runner 原始输出](https://github.com/ZataZhang/keda/blob/8690308ddb97855e3d580ce3eba662d017245393/rv-2-safe-generator.txt)。
- `rv-3`（R1）：真实默认 `config.toml`、旧显式 TOML 字段、手写长期记忆和已晋升技能读取用例通过。详见 [runner 原始输出](https://github.com/ZataZhang/keda/blob/8690308ddb97855e3d580ce3eba662d017245393/rv-3-config-compat.txt)。
- 通用门禁：`uv run python hooks/shared/check_architecture.py` 与 `uv run mkdocs build --strict` 均通过；六个受影响测试文件的定向 `--no-testmon` 回归为 167 passed；`just test` 最终复跑 exit 0；rv-1/rv-2/rv-3 共用 source diff SHA-256 `8d5ed96e16acf4f39e17cac4c8ffadc47587a47cb9c7f0ce58d0338459b3feeb`。

### Human-Confirmed (来自 Part A 风险地图)

- [ ] 我接受在下游后台学习 worker 上线前，先直接移除发布前同步蒸馏的止血行为（决策一；终点确认）。
- [ ] 我接受强只读生成门槛（优先 `judge`、允许 `generate(read_only_enforced=True)` + 空目录、拒绝无强只读保障者）及默认关闭 `auto_promote` 的行为（决策二；终点确认）。

### Architecture Acceptance

- [x] 发布与恢复路径中彻底移除 `_try_distill_skill_after_success` 同步调用；`core/` 仅经由端口调用强只读生成，`uv run python hooks/shared/check_architecture.py` 通过。

### Dependency Acceptance

- [x] 无新增第三方依赖、数据库表、HTTP 接口、CLI 子命令或常驻进程；已同步下游 PRD 的 §8 Delivery Dependencies。

### Behavior Acceptance

- [x] `rv-1`：真实 `kc run` 发布路径不再触发同步蒸馏，业务 worktree 保持干净。
- [x] `rv-2`：保留的蒸馏入口仅在空 `TemporaryDirectory` 中调用具备 `read_only_enforced=True` 的安全执行器，显式拒绝无强只读保障者且负控可判失败。
- [x] `rv-3`：默认 `auto_promote` 为 `False`，显式配置旧字段仍可兼容解析，手写记忆与手写技能加载不变。

### Documentation Acceptance

- [x] `docs/guides/agent-runner.md` 已同步移除发布前同步蒸馏和 `auto_promote` 默认开启的描述，`uv run mkdocs build --strict` 通过。

### Validation Acceptance

- [x] `just test` 与带 `--no-testmon` 的定向 `uv run pytest` 均通过；定向回归记录 167 passed（非零），没有把 0 tests ran 当作验证；本地未运行 `just test all`。
- [x] `rv-1`、`rv-2` 的正负控记录已绑定 verifier 提交，见 §13。

### Delivery Readiness

- [x] 全部 FR（FR-1 至 FR-4）按当前 PRD 范围实现；三份报告按仓库约定落盘（`verification-plan.md`、`evidence-report.md`、`verifier-report.md`），临时 RV 脚本与原始日志不进代码 diff。
- [x] 独立 verifier 复核通过，证据与提交对照见 Final Reconciliation。

## 10. Functional Requirements

- FR-1：从所有发布与恢复发布路径（包括 `_finish_implementation_publication`）移除同步 skill 蒸馏调用；交付推送、审查与 PR 发布不得等待模型蒸馏，也不得在业务 worktree 产生学习草稿文件。
- FR-2：保留的蒸馏生成入口必须经由受 `read_only_enforced=True` 约束的强只读/禁工具契约在空 `TemporaryDirectory` 中执行（首选 `AGENT_PROFILE_JUDGE`，无则允许 `AGENT_PROFILE_GENERATE(read_only_enforced=True)`）；执行器按可选 `memory.learning_agent` → `effective_fallback_candidates` 顺序选取，全部不满足时显式拒绝/安全跳过并记录日志，不得将业务 `worktree_path` 传入生成子进程 `cwd`。
- FR-3：`MemoryConfig.auto_promote`、`AgentRunnerMemorySettings.auto_promote` 与 `config.toml` 默认值改为关闭（`False`/`false`），保留 `auto_promote`、`auto_promote_threshold`、`auto_promote_min_success_rate` 字段以保持旧配置向后兼容；手写长期记忆与手写技能读取保持不变。
- FR-4：同步更新 `docs/guides/agent-runner.md` 移除过时的同步蒸馏与默认自动晋升描述，并完成真实入口与负控验证。

## 11. Non-Goals

- 不包含全机单一全局 `memory_worker` 后台常驻进程、SQLite 记忆版本库、loop `memory_scope_id`、跨 worktree 交接摘要、删除抑制或中文检索修复（全部归属下游 `P1-FEAT-20261204-110547-kc-loop-memory-background-learning.md`）。
- 不新增或修改任何前端界面、HTTP 接口或 `kc memory` CLI 子命令。
- 不自动清理、迁移或覆写仓库内已存在的旧草稿或用户手写技能。

## 12. Risks And Follow-Ups

| 风险 | 约束与处理 |
|---|---|
| 过渡期内任务不再自动生成新草稿 | 属于预期止血权衡（决策一）；下游后台学习 PRD 合并后由全机单一 `memory_worker` 接管后台整理。 |
| 仓库只配置了无 `read_only_enforced` 保障的执行器（如仅 `mcode`） | 安全生成入口直接拒绝并记录清晰日志，宁可跳过也不允许可写执行器触碰业务目录。 |
| 旧测试默认依赖 `auto_promote=True` 或发布中自动蒸馏 | 同步更新受影响测试的显式配置与断言，保留显式 `auto_promote=True` 兼容路径的覆盖测试。 |

## 13. Decision Log

| # | 决策问题 | 选择 | 放弃/保留的方案 | 理由与状态 |
|---|---|---|---|---|
| D-01 | 是否独立拆出发布止血前置 PRD | 拆为独立 `P0-BUG` 前置 PRD 先合入 `main` | 与完整后台学习大 PRD 打包一次性交付 | 立刻消除线上发布被学习文件污染的真实故障，改动极小、验证快、风险低；用户已同意拆分。 |
| D-02 | 过渡期发布路径如何处理蒸馏 | 直接移除发布前同步蒸馏调用 | 在发布链路内起后台线程或保留同步降级 | 避免重复造过渡态后台线程，直接与下游独立 worker 架构衔接。 |
| D-03 | 安全生成门槛与执行器选择 | 优先 `AGENT_PROFILE_JUDGE`，允许降级 `AGENT_PROFILE_GENERATE(read_only_enforced=True)` + 空临时目录，按 `learning_agent` → fallback 链选择 | 仅允许 `judge`（排除 `codex`/`dsh`）或继续信任普通 `read_only=true` | 兼顾安全隔离与常见执行器可用性，同时彻底拦下 `mcode` 类可写 profile。 |
| D-04 | `auto_promote` 默认值 | 默认改为 `False` 并保留旧字段兼容 | 保持 `True` 或直接删除配置字段 | 杜绝静默自动晋升，同时不破坏已有仓库配置解析。 |

### Final Reconciliation (Archive Only)

- Interpretation: FR-1 至 FR-4 已按本 PRD 实现。§1 与 §2 的 Human-Confirmed 项保持未勾选，留给用户终点确认。
- Public behavior and contracts: 发布流程移除同步蒸馏；保留的生成入口只使用 `read_only_enforced=True` profile 与空临时目录；`auto_promote` 默认关闭；没有新增 CLI、HTTP、数据库或前端表面。
- Related PRD status: [#510 §8 Delivery Dependencies](https://github.com/ZataZhang/keda/blob/ace6fb9157c2e1056466d5c9062749f09ee56f32/tasks/pending/P1-FEAT-20261204-110547-kc-loop-memory-background-learning.md#L560-L565) records `#508`, `hard`, and `stack`.
- Requirements and risks: rv-1、rv-2、rv-3 自动验证证据已落盘；六文件 no-testmon 定向回归 167 passed，`just test` 最终复跑 exit 0，架构检查与严格文档构建通过。人工确认未代勾。
- Reconciled differences: 执行时发现内置 `judge` profile 虽声明关闭工具，却未设置 `read_only_enforced=True`，因此无法按 PRD 门槛作为安全候选；现已在共享 profile 构造器中补充该声明并由 profile golden 测试覆盖。
- Verifier: Independent verifier qoder: **PASS** at `205fb670656ae8b98d1a2f27c67ad5fb89bef551` (tree `e8b46c303f66739c0ce068e8ae50c4c0fa9bd4e7`). PR HEAD `69e6d6e7015102a09a0d5a791f705b2dd64d712d` (tree `2dbe1aa4b016cceae5dfdd3f0cb1dffd4cbe2904`) differs only in the evidence and verifier reports. [Compare commits](https://github.com/ZataZhang/keda/compare/205fb670656ae8b98d1a2f27c67ad5fb89bef551...69e6d6e7015102a09a0d5a791f705b2dd64d712d).

## Change Log

### 起草发布路径去同步蒸馏前置止血 PRD
- Type: scope
- Before: 发布止血与完整后台学习打包在同一份大 PRD 中，需要等待完整 SQLite、worker 与前端实现才能合入。
- After: 拆出独立的 `P0-BUG` 前置止血 PRD，聚焦移除发布前同步蒸馏、收紧 `read_only_enforced` + 空目录隔离、默认关闭 `auto_promote` 与文档同步。
- Reason: 经 PRD 审查并获用户同意，优先以最小改动快速消除线上交付失败，并与下游大 PRD 建立清晰的先后依赖。
- Impact: 仅新增本 PRD 文档，不启动实现或 Git 变更；全部复选框保持未勾选。
- Review: 待确认 §1 解读与 §2 两项选择后按独立 worktree 启动实施。

### 实现发布解耦与安全学习生成隔离
- Type: implementation and evidence
- Before: 发布收尾同步调用 skill 蒸馏；生成器可在业务 worktree 运行且只检查声明式 `read_only`；自动晋升默认开启。
- After: 发布链路移除同步蒸馏；保留的生成入口按 `learning_agent` 与有效回退链选择强只读 profile，并在空 `TemporaryDirectory` 中运行；自动晋升默认关闭并兼容旧配置。
- Reason: 按 §7 与 §7.6 落实止血和安全隔离要求；执行中确认内置 judge profile 需要补齐强只读声明。
- Impact: 更新 core/engine/config、Agent Runner 文档和回归测试；新增 rv-1/rv-2/rv-3 与通用门禁证据。下游 P1 PRD 当前缺失，依赖同步尚未完成；Human-Confirmed 未更改。
- Review: 等待 runner-owned 独立 verifier；验证阻塞与后续处理见 Final Reconciliation。

### 登记真实入口验证并保留最终树确认
- Type: acceptance evidence
- Before: rv-1 / rv-2 的真实入口与旧实现负控已有运行记录，但 Validation Acceptance 未注明 runner 提交树确认状态。
- After: 标记自动执行证据完成，并将不可变 commit/tree fingerprint 复核保留为 runner-owned gate。
- Reason: 两项 RV 的当前实现、业务目录状态、子进程 cwd 与旧实现污染负控均已记录；source diff SHA-256 与本工作树源码一致。
- Impact: 不改变实现范围或验收 oracle；独立 verifier、最终提交树确认、下游 PRD 依赖同步及两项 Human-Confirmed 仍未完成。
- Review: executor evidence only; independent verification remains not run.
