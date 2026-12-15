# PRD: 仓库默认 Workflow 与单个 Issue 的流程选择

- GitHub Issue: https://github.com/ZataZhang/keda/issues/620

> ✅ **交付前置**：无上游依赖。结构化声明见 §8 Delivery Dependencies。
>
> ⏸️ **验收状态**：验证阻塞。真实 GitHub / Console / daemon 验证所需的隔离测试仓库与不同权限身份尚未提供；详见 §13 Final Reconciliation。

Part A 用于确认行为，Part B 供实现与复验。2026-12-15 用户在会话中确认 §1 与 §2 两项建议并要求入队 kc，授权实施。保留用户勾选框原状，交付验收另行记录。

## Feature Overview (功能一览)

- **配置一次，自动执行**（FR-1、FR-3）。每个仓库可以有自己的交付流程，手动和自动启动遵循相同顺序。
- **只改一张工单**（FR-2）。维护者可以覆盖或恢复默认选择，其他任务不受影响。
- **能解释，也能接续**（FR-4）。记录实际选择与来源，错误可定位，已开始的任务沿用原版本。

# Part A · 人审层 (Review Layer)

## 1. Introduction & Goals

### Problem Statement

目前用户可以为仓库创建多个流程，也可以手动指定某张工单使用哪一个。自动调度能接续已启动的流程，但新工单仍走原有生命周期。维护者要让某个仓库持续执行安全评审，就得反复手动指定。

### Interpretation (解读回显)

以下样例同时用于 §7.6 验收，修改一格就会改变验收预期。

| 操作 | 应看到的结果 |
|---|---|
| 甲库默认 standard，乙库默认 secure，各自动领取一张普通工单 | 甲用 standard，乙用 secure，来源均为仓库 |
| 甲库维护者给一张工单选择 fast-fix，再对另一张工单清除覆盖 | 前者用 fast-fix，后者跟随 standard |
| 启动时给已有 fast-fix 覆盖的工单临时指定 secure | 本次用 secure，工单仍保留 fast-fix |
| 默认流程文件被删除，同批另一仓库没有配置 | 前者报错且不执行，后者照常走原流程 |
| 外部作者只在正文写入 fast-fix，仓库默认 secure | 仍用 secure，说明该建议未经确认 |
| 等待人工响应时更改默认流程并重启调度器 | 原运行沿用冻结版本，下一张新工单使用新默认值 |

**我默默定了这些**

- 选择顺序为本次手动指定、维护者确认的工单选择、仓库默认、原流程。清除覆盖后跟随仓库未来的修改。
- 只有首次启动读取选择。已确认的选择失效时停止该工单并提示修复，其他工单继续。
- 正文可被再次编辑。建议以受控标签保存维护者的决定，正文标记仅作建议，见决策一。

**我理解为不做**的内容包括 AI 自动分类、云端团队策略和独立任务的默认流程。

**解读**：开源用户应能让同一队列里的不同工单自动使用不同流程。无配置时保留原行为。所有流程仍需通过原有认领、依赖和发布检查。

- [x] 我确认上述解读与样例，或已直接修正表格。

### What The User Gets

维护者可以看到将采用的流程及来源，既能在创建时选择，也能在排队期间改回默认。一次性手动运行不会改动后续选择。

### Measurable Objectives

两仓库混排样例无需逐张手工启动，全部命中预期流程。重复领取产生零次重复执行，错误选择产生零次静默降级。记录需要人工指定流程的次数，不预设成本降幅。

## 2. Human Review Map (介入与风险地图)

### 决策一：谁能改变工单的交付流程？

建议由维护者在 Console 或 GitHub 设置专用标签。正文保留为建议，修改文字不会改变已经授权的选择。标签也可能来自自动化，无法核实授权时应暂停该工单。这样做需要维护标签，但能避免外部作者自行跳过评审。

- [x] 采用受控标签保存选择，正文只提供建议。

### 决策二：已选流程找不到时怎么办？

建议停下这一张并显示错误来源、流程名和修复方式。修复后再调度。自动换用其他流程可能漏掉仓库要求的检查。

- [x] 选择无效时暂停该工单，不自动换流程。

**执行器与自动检查**覆盖优先级、并发认领、断点恢复、旧配置兼容及界面回读。本次不调整套餐权益或增加组织级配置。

## 3. Usage And Impact After Implementation

维护者为仓库设置默认流程并共享定义。创建工单时默认显示“跟随仓库默认”，选其他流程只影响当前工单。编辑时可清除覆盖。批量启动逐张解析。运行详情显示实际来源，后续更改只对新运行生效。已有仓库无需迁移。

## 4. Requirement Shape

这是一次贯穿创建、排队、启动、接续的选择。只增加下拉框会导致后台忽略选择，只改调度器又无法让维护者核对授权。两端共用同一套规则，一次交付。

# Part B · 执行器层 (Build Layer)

## 5. Repository Context And Architecture Fit

- Existing Path：`cli_parsed_commands/runner.py` 以显式 workflow 分支启动单 Issue。`run_agent_repositories_once.py` 的 `process_resumable_workflows` 处理已有运行。见 [现有指南](../../docs/guides/configurable-workflows.md)。
- Reuse Candidates：复用仓库配置加载、定义校验、认领与持久运行快照、Console launch-options 及 Issue 标签写入审计。不要复制 CLI 的执行逻辑到 daemon。
- Architecture Constraints：API 负责入参，core 负责选择与准入，engine 执行，基础设施读写配置、GitHub 和运行记录。通过既有装配入口连接。
- Frontend Impact：Next.js 的 frontend-public 承载 Console。创建弹窗、既有 Issue 标签编辑入口和运行详情受影响。Vite 的 frontend-admin 不涉及。仓库默认先在文件中维护。
- Existing PRD Relationship：已归档 #458 提供持久工作流。已查 pending，认领恢复、工具节点重试、独立工作流记忆均可并行，合入时复验交界。无同题或硬依赖。
- Potential Redundancy Risks：避免新增流程注册中心、独立调度队列、前端优先级实现或第二份定义存储。

## 6. Recommendation

### Recommended Approach

在已有单 Issue 启动边界抽取共用决策，普通队列每次领取前调用。保留显式单 Issue 模式的既有限制。

### Proposed Solution Summary (实现机制)

根目录 `.kedacode.toml` 中新增可选项，示例如下。

```toml
[agent_runner.workflow]
default = "standard"
```

仓库共享 `.kedacode/workflows/<id>.json`。仅放行定义文件，继续忽略其他运行态。建议标签为 `kc:workflow/<id>`。正文 `<!-- kc:workflow id="fast-fix" -->` 只给维护者提示，不自动写标签。选中依据和定义摘要随运行保存。

### Alternatives Considered

只靠命令参数无法减少自动调度接管。直接信任正文无法区分外部编辑和维护者决定。另建云数据库会引入联网与同步依赖。受控标签可复用现有跨机器可见的工单状态，代价是需要核实标签授权。

## 7. Implementation Guide

### 7.1 Core Logic

1. 对已存在的运行先按 run ID 恢复。针对新 Issue 在对应 repo 上读取最新状态，检查依赖、关闭、占用和原有安全策略。未设置与空串、非法 ID、缺失定义分开处理。
2. 显式 `--workflow` 仍限单 Issue。否则按 Issue 覆盖、仓库默认、原生命周期解析。只校验命中的层级。多个专用标签或无法确认标签来源时报错。只允许有仓库写权限的操作者明确设置，核对当前有效标签对应的最近添加事件与操作者权限，不以 Issue 作者身份代替。自动化代写须能证明授权，否则拒绝。无覆盖不查事件。禁止将提示正文交给模型自动授权。
3. 创建时先保存选择再允许入队，失败展示已创建的 Issue 并保持不可领取。编辑只改专用标签，保留其他标签，发生并发变动时重新读取并提示冲突。普通标签编辑同样受控。列表来自当前仓库，切换仓库清空旧选择。没有默认时显示“跟随仓库默认（原流程）”。
4. 普通 `kc run`、`--all-ready`、Console 启动及 daemon 对新任务复用同一决策。显式参数与批量组合仍拒绝。PRD 路径和独立运行保持原语义。dry-run 无副作用，预览显示选择或冲突。命中自定义流程时拒绝不兼容的发布旁路和 takeover，不丢弃参数。
5. 校验定义和 Issue 入口约束后复用既有认领，仅一个执行者获得启动权。认领后复核选择，变动则安全释放本次认领并重排。冻结定义、revision、摘要、来源和 Issue 归属。失败按原有对账机制收尾，禁止再走旧路径。错误去重，修复后可再试。旧记录来源未知不得按当前配置推测。
6. 复用现有运行元数据，详情与 CLI JSON 加性展示来源和实际 ID。优先保留现有存储格式，验证旧库可读。配置回滚通过删除默认值与覆盖完成，保留存量运行。

### 7.2 Change Impact Tree

以下为定位入口，沿现有调用链补齐实际加载器、队列分发器、客户端类型和测试，交付前更新清单。

```text
.
├── src/backend/
│   ├── core/shared/models/agent_runner_config.py、workflow.py [修改]【总结】声明可选仓库默认值并记录运行选择来源。
│   ├── core/use_cases/workflow_selection.py [新增]【总结】集中解析覆盖/默认、入口约束并启动持久运行。
│   ├── core/use_cases/workflow_definitions.py [复用]【总结】沿用定义发现与校验，不新增注册中心。
│   ├── core/use_cases/run_agent_repositories_once.py、agent_runner_orchestration_queue_pass.py、agent_runner_orchestration_routing.py [修改]【总结】普通新任务复用选择器，保留既有运行恢复与准入。
│   ├── core/use_cases/run_agent_daemon.py [核对]【总结】确认后台领取与恢复互斥，不新增循环。
│   ├── core/use_cases/issue_label_actions.py、sync_labels.py [修改]【总结】为当前仓库定义同步标签，约束新增并允许清理失效覆盖。
│   ├── core/use_cases/console_issue_creation.py [修改]【总结】完成授权选择后才允许进入队列。
│   ├── api/cli_parsed_commands/runner.py [修改]【总结】复用启动逻辑，保留显式参数限制。
│   ├── api/routes/agent_runner_console_issues.py [修改]【总结】提供选项、授权校验、冲突回读和审计。
│   ├── engines/agent_runner/workflow_capability_executors.py、infrastructure/persistence/console_store_workflows.py [修改]【总结】认领前复核并持久化来源，旧记录读取为 unknown。
│   └── engines/agent_runner/templates/skills/kedacode-operator/references/workflow.md [修改]【总结】同步选择与排错说明。
├── frontend-public/components/
│   ├── backlog/create-issue-dialog.tsx [修改]【总结】新增可清除的流程选择。
│   ├── agent-runner/issue-label-editor.tsx [修改]【总结】显示并修改现有 Issue 覆盖。
│   └── agent-runner/workflow-run-detail.tsx [修改]【总结】展示冻结来源。
├── .gitignore [修改]【总结】与 kc init 生成规则同步，仅放行共享定义。
├── docs/guides/configurable-workflows.md [修改]【总结】补充选择顺序与错误示例，核对 mkdocs.yml 导航。
└── tests/ [扩展]【总结】覆盖选择矩阵、授权、认领、恢复及 Playwright 真实入口。
```

### 7.3 Executor Drift Guard

先搜索 `_run_configurable_workflow`、`runner.claim`、`process_resumable_workflows`、`launch-options` 和 `.kedacode/`。不得把 CLI handler 导入 core，不启用第二个轮询器。若无法验证标签操作者，不可放宽为检查作者或按名称信任机器人。检查 macOS 和 Windows 路径、旧仓库 ignore 迁移提示与新克隆可用性。

### 7.4 Flow and ER Diagram

```mermaid
flowchart LR
 A[任务] --> B{已有运行}
 B -->|有| C[冻结快照接续]
 B -->|无| D[准入与选择]
 D -->|未配置| E[原流程]
 D -->|已选择| F[校验并认领后复核]
 F -->|成功| G[冻结并启动]
 D -->|冲突| H[提示修复]
 F -->|失败| H
```

```mermaid
erDiagram
 REPOSITORY ||--o{ ISSUE : owns
 REPOSITORY ||--o{ DEFINITION : defines
 ISSUE ||--o{ RUN : starts
 DEFINITION ||--o{ RUN : snapshots
 REPOSITORY { string default_workflow_id }
 ISSUE { string workflow_label }
 RUN { string workflow_id string selection_source string revision string digest }
```

逻辑关系图只表达配置、远端标签和本地快照，无新增业务表计划。

**低保真目标图**。使用现有创建弹窗及标签编辑器的单字段布局。下列静态图可直接渲染对照，实施时按同一视口配对真实入口截图，覆盖默认、覆盖、冲突、运行详情。

```text
创建 Issue     工作流  [跟随仓库默认 · standard  ▾]
编辑 Issue     工作流  [fast-fix                ▾]  恢复默认
选择冲突       存在多个工作流标签，请只保留一个。  重新读取
运行详情       fast-fix     来源 工单覆盖     版本 3
```

No interactive prototype file changes in this PRD.

### 7.5 Risk Classification Register

| 变化 | 等级 | 依据 | 介入与验证 |
|---|---|---|---|
| 选择权限、标签写入、正文隔离 | R3 | 可改变交付检查 | 决策一，rv-1 |
| 队列优先级、异常与跨仓库隔离 | R3 | 静默回落会跳过已选检查 | 决策二，rv-2 |
| 持久化、并发和接续 | R2 | 跨进程重复执行 | 自动，rv-3 |
| 单字段布局、文档及忽略规则 | R1 | 可逆且可直接比对 | rv-1 和 §9 回归 |

### 7.6 Realistic Validation Plan

使用隔离的两个测试仓库、独立本地状态和不同权限的测试身份。保持真实 Git、GitHub 权限事件、Console API、SQLite 与队列，限制外部执行器为无发布副作用的确定性样本。每行样例分别保留原始结果。先运行 `just test`，再按 tests/playwright-e2e/README.md 从真实 Console 页面执行。禁止使用日常队列。证据绑定最终 Git tree，缺少测试权限要记录阻塞。

```yaml
- id: rv-1
  tier: R3
  reviewer: human
  behavior: 甲库维护者给一张工单选择 fast-fix，再对另一张工单清除覆盖
  expected: 前者用 fast-fix，后者跟随 standard
  cases:
    - behavior: 外部作者只在正文写入 fast-fix，仓库默认 secure
      expected: 仍用 secure，说明该建议未经确认
  real_entry: Console Backlog 创建 Issue → 工单标签编辑 → 自动领取 → 运行详情
  test_layer: e2e
  required_for_acceptance: true
  mock_boundary: 仅替代外部 Agent，浏览器、授权、标签和启动均真实
  presentation: rv-1.html 展示目标图与真实创建、清除、冲突和来源截图
  critical_value_source: 创建响应的 Issue 号、GitHub 标签添加事件操作者和当前写权限
  must_cross: 浏览器 → Console API → GitHub 写入和重读 → daemon → 运行详情
  forbidden_bypasses: 直接注入 UI 状态、伪造权限或预置运行
  fresh_state_probe: 新浏览器重新打开 Issue 与运行详情，独立读取标签及授权事件
  final_tree_evidence: 记录前后端树、测试身份角色与运行号，权限或路由改动后重跑
  negative_control: 外部作者仅改正文，再构造多个冲突标签
  expected_fail: 正文改变执行或冲突标签仍启动即判红
- id: rv-2
  tier: R3
  reviewer: human
  behavior: 甲库默认 standard，乙库默认 secure，各自动领取一张普通工单
  expected: 甲用 standard，乙用 secure，来源均为仓库
  cases:
    - behavior: 启动时给已有 fast-fix 覆盖的工单临时指定 secure
      expected: 本次用 secure，工单仍保留 fast-fix
    - behavior: 默认流程文件被删除，同批另一仓库没有配置
      expected: 前者报错且不执行，后者照常走原流程
  real_entry: 'kc daemon run --all；独立轮次执行 kc run --all-ready --repo .、kc run --issue <N> --repo . 和 kc run --issue <N> --workflow secure --repo .'
  test_layer: sandbox
  required_for_acceptance: true
  mock_boundary: 只固定外部 Agent 回复，保留真实仓库、配置、认领与执行
  presentation: rv-2.html 并排呈现两库实际来源、缺失定义提示和修复后结果
  critical_value_source: 新克隆中的 TOML、定义文件摘要、真实 Issue 编号和命令实参
  must_cross: 入口 → 逐仓加载 → 逐工单选择 → 准入与认领 → 执行记录
  forbidden_bypasses: 用显式参数模拟默认路径、直接调用解析器或跳过队列
  fresh_state_probe: 新进程查运行快照、GitHub 状态和执行日志，确认失败项无执行且其他项继续
  final_tree_evidence: 保存树号、两库版本和脱敏命令输出，选择或调度代码变化后重跑
  negative_control: 移除命中定义，另测空值和非法 ID
  expected_fail: 任一错误选择进入旧路径或阻塞整批即判红
- id: rv-3
  tier: R2
  reviewer: verifier
  behavior: 等待人工响应时更改默认流程并重启调度器
  expected: 原运行沿用冻结版本，下一张新工单使用新默认值
  real_entry: 'kc daemon run --all → kc workflow respond --run <run-id> --decision approved --repo . → 重启同一 daemon'
  test_layer: sandbox
  required_for_acceptance: true
  mock_boundary: 仅固定外部 Agent，真实等待、重启、竞争认领及数据库
  critical_value_source: 首次运行实际 run ID、冻结摘要和激活记录
  must_cross: 首次认领 → 持久等待 → 改配置与定义 → 响应并重启 → 重新读取快照
  forbidden_bypasses: 预写快照、直接改库或用新运行冒充接续
  fresh_state_probe: 独立进程核对旧运行 ID 和摘要未变，新工单使用新摘要，竞争者未重复激活
  final_tree_evidence: 保存树号、重启前后记录与认领日志，存储或恢复代码变化后重跑
```

## 8. Delivery Dependencies

- Depends on tasks/issues:
  - none
- Gate type: none
- Sequence: via-main
- Notes: 与认领恢复并行时在最新主线上复验竞争与重启。

## 9. Acceptance Checklist

### 9.1 人读呈递区（Human Review Surface）

**主演示脚本**

1. 打开双仓示例，核对默认流程和来源。
2. 创建覆盖，清除另一张工单的覆盖，再查看外部作者的建议。
3. 移除默认定义，观察单项报错、另一仓库继续，修复后重试。

实施后通过 `just prd review tasks/pending/P1-FEAT-20261215-135337-repository-and-issue-workflow-selection.md` 打开本地报告。现有 rv-1 / rv-2 HTML 仍标为 BLOCKED；另已从运行中的 frontend-public + backend 打开真实 Backlog 创建弹窗并保存默认跟随与显式 `delivery` 选择截图。截图只证明真实页面上的创建选择控件可见，不证明 Issue 创建、标签授权、GitHub 持久化或调度结果。rv-1 / rv-2 / rv-3 的验收仍未执行。

| 入口 | 复核重点 |
|---|---|
| 报告内 rv-1.html | 对照界面目标与真实截图，核对维护者选择和外部建议 |
| 报告内 rv-2.html | 查看双仓来源、失败提示及修复结果 |

rv-3 的竞争日志、旧库兼容和构建结果由验证者检查，异常时呈递。

### 9.2 Acceptance Evidence Package

### Human-Confirmed

- [ ] 决策一。通过 rv-1 确认只有维护者授权的选择生效。
- [ ] 决策二。通过 rv-2 确认错误可修复且未误执行其他流程。

### Architecture Acceptance

- [ ] 三个入口共用选择逻辑，未复制队列或绕过依赖与认领检查。

### Behavior Acceptance

- [ ] 六行样例全部成立，覆盖清除、旧记录、并发修改和参数冲突有回归证据。
- [ ] 新克隆能读取共享定义，运行态与密钥仍被忽略。

### Validation Acceptance

- [ ] rv-1 通过真实浏览器和 GitHub 授权正反例，附同视口对照。
- [ ] rv-2 通过真实 CLI、批量及 daemon，含错误隔离和未配置回归。
- [ ] rv-3 通过重启和竞争认领，核对无重复副作用。
- [~] just test 及前端相关检查通过，最终树证据经独立验证者复核。— runner-owned gate: 独立 verifier 绑定最终提交树并复核本地/前端检查。

### Documentation Acceptance

- [ ] 指南、随包 skill、CLI 帮助和配置示例一致，旧仓库升级说明可操作。

### Delivery Readiness

- [~] 核对证据与最终树、完成 Final Reconciliation 并按验收状态归档。— runner-owned gate: 最终提交树核对与 PRD 归档状态由 runner 在提交阶段确认。

## 10. Functional Requirements

- FR-1：按仓库读取可选默认值，共享定义并隔离运行态。
- FR-2：维护者可保存、修改和清除单 Issue 覆盖，正文建议无执行权限。
- FR-3：手动、批量和自动调度按相同顺序选择，错误隔离且保留原有准入规则。
- FR-4：展示来源、冻结版本并安全接续，旧运行兼容。

## 11. Non-Goals

不增加 AI 路由、云依赖、套餐限制、独立任务选择或通用工作流编辑器。

## 12. Risks And Follow-Ups

标签来源查询可能受限或增加请求成本，仅对有覆盖的新任务核实，失败需可诊断。关注队列暂停量、错误恢复时间和需要人工指定的次数。若团队出现跨仓库统一策略需求，另评估 Cloud 配置。

## 13. Decision Log

| 决策 | 状态 | 理由 |
|---|---|---|
| 开源仓库内统一选择 | 方向已同意 | 自动调度减少重复指定 |
| 标签记录授权，正文作建议 | 会话已确认 | 避免正文编辑直接改变流程 |
| 已选流程无效时暂停单项 | 会话已确认 | 保留预期审查与其他任务进度 |

### Final Reconciliation

- Interpretation: 实现保留六行样例与既定优先级；手动选择、受控标签、仓库默认及原流程的解析已接入，共用启动路径保留原准入与认领边界。正文标记不参与选择。真实跨仓库与授权样例仍未验证。
- Public behavior and contracts: 新增 `.kedacode.toml` 的 `agent_runner.workflow.default`、共享 `.kedacode/workflows/*.json` 白名单、Console 创建/标签编辑选择、CLI 来源输出及运行详情来源字段。来源使用既有 invocation metadata 持久化，旧运行回读为 `unknown`，未新增数据库列。
- Related PRD status: #458 的持久工作流存储与恢复能力被复用；本次本地测试未替代与认领恢复相关变更的真实跨进程复验。
- Requirements and risks: FR-1 至 FR-4 已有代码与定向测试覆盖；`just test`、前端类型/ lint、架构与复用检查通过。权限判定、跨仓隔离、Console 真实入口、daemon 重启与竞争仍属于高风险未验证项，Acceptance Checklist 保持未勾选。
- Reconciled differences: 选择来源存入现有 invocation metadata 以兼容旧 SQLite schema；Console 工作流标签更新携带预期标签快照，冲突时回读；失效定义标签仍可移除。没有变更用户确认的范围或 oracle。
- Validation blocker: 当前 `gh auth status --hostname github.com` 仅显示一个已登录身份 `ZataZhang`。只发现一个专用私有验证仓库 `kedacode-validation-sandbox`，其中已有 `agent/ready` Issue #16；没有第二隔离仓库、独立队列配置或外部作者/低权限身份。为避免 `kc daemon run --all` 触及该既存测试任务，rv-1 的授权正反例和真实 Console 流程、rv-2 的双仓 CLI/批量/daemon 混排、rv-3 的真实等待/重启/竞争均未执行；红色负控与绿色通过结果均未取得。工作区当前 HEAD 为 `395355a3a7b96752363a386d7baef0735d278c08`，未提交工作树尚无最终提交树身份。
- Validation follow-up: Issue #620 后续恢复尝试需先提供第二份专用隔离 GitHub 测试仓库、独立队列配置和可用于外部作者/维护者权限对照的身份，再按 §7.6 逐项执行真实入口、先负控后正常路径、生成 rv-1/rv-2 人读呈递和 rv-3 重启日志，并由独立 verifier 对最终提交树复核后再解决本清单。

## Change Log

### Add real-entry screenshots for workflow selection UI
- Type: evidence
- Before: evidence package had no screenshot or recording; the real Backlog creation dialog had not been visually captured.
- After: recorded the running Backlog dialog with repository-default selection and explicit `delivery` selection; documented that these images prove UI rendering only.
- Reason: preserve the visible frontend result through the real application entry point without claiming the blocked GitHub, authorization, persistence, or dispatch validations passed.
- Impact: executor-owned validation items remain open; Delivery Readiness is marked `[~]` because final-tree review and archive state are runner-owned. The blocked banner remains required pending the isolated repositories and permission identities listed in Final Reconciliation.
- Review: local screenshots in the evidence report; runner and human review remain pending.

### Record implementation and blocked realistic validation
- Type: evidence / implementation
- Before: 验收状态为未开工，§13 Final Reconciliation 尚未核对。
- After: 记录已实现的选择、配置、Console/CLI、运行来源持久化与本地验证；验收状态改为验证阻塞，保留所有未证明的 Acceptance Checklist 项。
- Reason: 完成实现审阅后确认功能代码与定向检查已完成，但当前只有一个 GitHub 身份，无法执行 PRD 要求的隔离双仓、授权正反例、真实 Console 和 daemon 重启验证。
- Impact: 不改变任何用户行为预期或验证要求；要求补齐真实 RV 和独立验证后再解决执行侧清单。
- Review: 执行器记录，待 runner 独立 verifier 与人审。
