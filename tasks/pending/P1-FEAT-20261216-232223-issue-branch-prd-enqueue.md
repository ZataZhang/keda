# PRD: 统一任务分支发布与跨设备 PRD 入队

> ✅ **交付前置**：无。以 §8 Delivery Dependencies 为唯一事实源。
>
> 🚧 **验收状态**：已实现，按要求未运行本地验证，待验收。本行是 §9 Acceptance Checklist 的投影。

## Feature Overview (功能一览)

- **一次入队**（FR-1、FR-2）。主分支禁止直推时，照常发布新增或修订的需求，保留同事的修改。
- **中断后接续**（FR-3）。再次入队沿用原工单，需求完整可读后才允许认领。
- **跨设备查看与执行**（FR-4）。同事可以在执行前查看已发布需求，执行器按入队时确定的版本工作。
- **安全收尾**（FR-5）。交付后不重复派工，保留后续草稿。

# Part A · 人审层 (Review Layer)

## 1. Introduction & Goals

### Problem Statement

#659 已经创建了工单，却没能一次入队。仓库主分支上有旧版需求，本机修改过它。发布器发现两份文字不同就停止，需要人工把修订版推到任务分支，再指定原工单恢复。团队成员还需要在自己的设备上看见同一份需求，不能依赖发起人的工作目录。

### Interpretation (解读回显)

| 验证方式 | 输入或操作 | 期望观察到的结果 |
| --- | --- | --- |
| 👀 人审 + 自动验证 | 主分支禁止直推，修改已有需求并带上配图，在一台设备入队，另一台设备查看并认领 | 一次入队成功，主分支不变。两台设备看到同一版需求和配图，执行器沿用该版本。 |
| 🤖 自动验证 | 发布途中断网，再次入队。另让两人修改需求的同一段 | 中断后复用原工单，发布完整前不能认领。真实冲突时双方内容都保留，并指出冲突位置。 |
| 🤖 自动验证 | 通过看板和自动调度分别入队，交付前在本地继续修改一份草稿 | 各入口遵守同一发布策略。交付后原任务不再排队，后续草稿仍可找回。 |

**我默默定了这些**

- 保留现有命令和看板入口。未配置策略时使用任务分支，允许直推的团队可显式保留原模式。
- 仅发布也能共享给有仓库读取权限的同事。正式入队时复用已发布版本，后续编辑不会悄悄改变执行依据。
- 需求和实现随同一条合并请求进入主分支。沿用现有审批、验证和合并权限。

**我理解为不做**

- 本次继续支持 Markdown 需求及显式选择的配套文件。多格式需求包、在线协同编辑和独立共享存储另行讨论。
- 不上传整个工作目录，不自动发布未选中的草稿，不为入队探测或修改分支保护规则。

成功标准是复现 #659 时人工推送、手工恢复和额外建单均为零。若不能确定执行依据，保留现场并说明原因。

- [ ] 我确认这段解读与行为样例准确表达了我的需求。

## 2. Human Review Map (介入与风险地图)

**升级后默认往哪里发布？** 建议未配置策略的仓库统一使用任务分支。旧团队如果依赖主分支提前出现待办文件，需要在升级前显式选择原模式。首次使用时说明实际目标和切回方式。

- [ ] 同意未配置策略时使用任务分支，并保留显式直推模式。

**两个人同时修订时，哪些变更可以自动发布？** 建议接受可无冲突合并且仍满足需求约束的修改，展示合并差异。若双方改了同一决策、验收条件互相矛盾或无法确定版本，则暂停，请维护者处理。

- [ ] 同意自动合并可确认兼容的修改，冲突时保留双方内容，禁止强推。

交付时查看 §9.1 的双设备演示。断网、重复请求、权限拒绝、旧配置和本地草稿保护交给自动验证。

## 3. Usage And Impact After Implementation

发起人仍可选择仅发布或直接入队。协作者从工单或看板打开固定版本，无需切换分支。自动调度遵循同样的发布顺序。旧工具依赖主分支待办目录时，维护者可保留原模式。

## 4. Requirement Shape

一次发布对应同一仓库的一份需求及其选定附件。只有确认远端材料完整、工单引用正确并且请求入队，任务才可被认领。用户明确仅发布、人工接管、取消或关闭时尊重原决定。

# Part B · 执行器层 (Build Layer)

## 5. Repository Context And Architecture Fit

基线为 keda 主线 `af934d19`。复用[受保护分支发布与恢复](../archive/P1-FIX-20261119-180000-prd-publication-on-protected-main.md)的固定提交、任务分支和恢复机制。本项有意调整其 FR-4 的默认值。#659 的首次发布因已有文件内容不同而中止，后经手工推送与恢复绑定到 `cad96bee`。不操作线上工单。

- `create_issue_from_prd` 已写入发布标记。`issue_prd_publication._publish_prd_commit` 在目标 PRD 与本地新旧文本均不同时拒绝发布，首次从主线建分支也进入该判断。`issue_prd_companions.stage` 已用共同祖先、临时索引和三方应用处理附件。
- `backlog_actions._create_issue_for_prd` 仍按主分支发布，已有链接可能直接进入 `_ensure_ready_label`。CLI 恢复与普通创建分流，需核对本机通知修复是否已合入。
- `read_published_issue_prd_text`、`agent_runner_worktree_create` 和 `lifecycle_agent_resolution` 已有固定版本读取能力。`backlog_prd_scanner` 和 `prd_content_reader` 侧重本地文件，不能据此证明另一台设备能发现、打开需求。
- 前端复用现有 Console 工单关联、需求详情、操作反馈与差异展示入口。验证实际页面，不新增独立需求中心。仓库权限与 Git 远端沿用现有配置，不依赖云端改造。

## 6. Recommendation

### Recommended Approach

用一次任务分支发布替代默认直推。受保护仓库和普通仓库共享流程，省去额外的需求 PR、保护规则探测和人工补推。成本集中在版本一致性、恢复与本地收尾。现有一例可复现，暂不推算故障频率。

### Proposed Solution Summary (实现机制)

core 统一解析策略、确定提交内容和恢复资格。CLI、Console、自动调度传递相同的发布意图，复用现有 Git 和 GitHub 端口。工作树隔离写入，远端版本由仓库、Issue、路径、提交及配套清单确定。

### Alternatives Considered

单独需求 PR 引入第二次合并等待。直推失败再切换会让权限错误与半完成写入更难区分。额外共享分支需要长期同步和清理，本次不引入。

## 7. Implementation Guide

### 7.1 Core Logic

1. **统一策略。** 新增仓库配置 `[agent_runner.prd] publish_strategy = "issue_branch"`，允许 `base_branch`。优先级为显式兼容选项、仓库配置、默认值。保留 `--publish-to-issue-branch`、`--recover-issue`、`--no-ready`、`--no-publish-prd` 现有显式语义与互斥约束。无 PRD 建单不受影响。无效配置在写入前拒绝。升级提示走人读输出或 stderr，不污染 JSON。旧版已发布任务按原标记接续，拒绝后不得静默换策略。
2. **确定材料。** 发布前冻结本地选定文件内容，记录源 HEAD、路径及内容指纹。以源 HEAD 与新鲜远端目标的共同祖先为基线，区分已有任务分支和首次从配置的 base 建分支。复用附件三方合并能力。把自动写回的 Issue 链接与用户正文分开处理，只写一次可信链接。拒绝路径越界、链接歧义、错误仓库和未选中文件。不得提交源工作区暂存内容或覆盖用户编辑。

| 相对共同祖先的变化 | 发布规则 |
| --- | --- |
| 仅本地新增或修改 | 使用本地内容，覆盖 #659 的旧版主线场景 |
| 仅远端修改 | 使用远端版本并提示差异，不回退到旧稿 |
| 双方相同 | 复用，避免空提交 |
| 双方不同但可合并 | 展示差异，重新校验合并后的范围、决策、依赖、验收和附件，再生成对应 Issue 摘要与执行信息 |
| 无法确定基线、同名异内容新增、删除与修改冲突、二进制或正文冲突 | 保留双方材料，指出文件及可定位的冲突段，禁止自动覆盖或 ready |

3. **发布和接续。** 建单前按同仓可信关联和发布身份查重。新单先写 pending 标记且不带 ready。隔离提交并普通推送，核对远端提交和清单，写回固定 SHA 链接及 published 标记，读回一致后按明确意图入队。重复入队须先识别未完成发布，再走恢复。仅发布成功后显式入队应复用同一版。无论哪一入口都不能只凭本地链接加标签。明确拒绝停写，瞬时故障沿用有限预算。创建响应丢失时先只读核对，单次空查询不能证明未创建。并发候选不唯一、身份不明、材料变化或任务已有执行时停止，保留诊断。重复操作不得覆盖执行提交、重开终态或重复派工。
4. **通知与跨设备读取。** 成功后复用单 Issue 快照刷新，入队时请求本机 daemon 轮询。通知失败不能重复发布。另一台设备通过已有远端同步发现已发布 Issue，按固定提交读取正文和附件，保留原有未入队任务的展示边界。无本地文件也能通过工单关联进入需求详情。已发布版本与本地草稿分开显示。校验仓库、路径、提交可读性与实际工作树中的材料；执行分支可前进，禁止以可变分支顶端或本地同名文件冒充固定版本。材料不一致时停止执行并提示。
5. **交付收尾。** 仅在核实关联 PR 已合入且归档与原需求一致后消除重复待办。比较发布时本地快照与当前内容，区分本地原稿、自动链接及远端合并结果。无差异时优先通过状态去重和正常 Git 更新收尾；有后续修改、暂存差异或缺少基线时保留文件，显示可找回的差异与处理入口。不得自动清空索引、重置分支或删除未跟踪文件。草稿不自动再次入队。

### 7.2 Change Impact Tree

```text
.
├── src/backend/core/shared/models/agent_runner_config.py [修改] 仓库发布策略及默认值
├── src/backend/core/use_cases/
│   ├── create_issue_from_prd.py [修改] 统一意图与发布前检查
│   ├── issue_prd_publication.py [修改] 主文档合并、发布核验和接续
│   ├── issue_prd_companions.py [核对] 复用受限路径和三方合并
│   ├── backlog_actions.py [修改] 统一手工、自动和已有关联的准入
│   ├── backlog_prd_scanner.py [核对] 区分草稿、发布版本和归档
│   ├── prd_content_reader.py [核对] 区分本地与远端固定版本
│   ├── agent_runner_worktree_create.py [核对] 跨设备执行与材料一致性
│   └── lifecycle_agent_resolution.py [核对] 固定版本执行器覆盖
├── src/backend/api/cli_parsed_commands/labels_issue.py [修改] 统一选择及本机通知
├── src/backend/api/cli_typer_issue.py [核对] 兼容选项与帮助
├── src/backend/api/routes/agent_runner_backlog.py [核对] 入队与内容读取
├── frontend-public/ [核对] 已发布需求入口、差异和冲突反馈
├── tests/ [修改] 发布、Backlog、跨设备、通知及交付回归
├── src/backend/engines/agent_runner/templates/skills/kedacode-operator/references/create-issue.md [修改] 默认策略和接续说明
├── docs/guides/agent-runner.md [修改] 操作与升级说明
└── mkdocs.yml [核对] 指南导航
```

优先复用已有发布标记和存储。开工核对配置加载、Console 实际组件及本地指纹持久化位置，若需修改数据模型先回填影响树和迁移方案。

### 7.3 Executor Drift Guard

```bash
rg -n 'publish_to_issue_branch|recover_issue_prd_publication|_notify_created_issue_locally|_ensure_ready_label' src/backend
rg -n 'read_published_issue_prd_text|published_issue_prd_branch|enqueue-ready|publish_strategy' src frontend-public
rg -n 'publish-to-issue-branch|recover-issue|no-publish-prd' tests docs/guides
```

核对旧默认值的测试、依赖分支及聚合入口，保留已有权限与发布保护。不得把默认值变化解释为允许强推或放宽未知写入恢复。

### 7.4 Flow

```mermaid
flowchart TD
 A[发布或入队] --> B{可信关联}
 B -->|不存在且可安全创建| C[创建未就绪工单]
 B -->|唯一且未完成| D[核对进度与材料]
 B -->|已发布| E[核对固定版本]
 B -->|歧义或在执行| S[保留现场并说明原因]
 C --> D
 D -->|冲突| S
 D -->|可继续| F[按策略发布并固定引用]
 F --> E
 E -->|未通过| S
 E -->|通过| G[按意图仅发布或入队并刷新]
 G --> H[跨设备查看与执行]
 H --> I[合并后核对归档和本地草稿]
```

### 7.5 Risk Classification Register

| 风险 | 等级 | 判据 |
| --- | --- | --- |
| 改变默认写入目标或执行错版 | R3 | §2 第一项及 rv-1 的推送日志与跨设备指纹 |
| 误覆盖、重复建单、提前认领 | R3 | §2 第二项及 rv-2 的冲突和断网对照 |
| 调度绕过发布、交付后丢稿 | R3 | rv-3 核对入队顺序、文件与索引 |

### 7.6 Realistic Validation Plan

三组均为必验项。用两个隔离 HOME、独立 clone 和 Console 数据库，共用本地 bare 远端。通过 pre-receive 拒绝主分支直推并记录所有尝试。只替换外部 GitHub 和模型进程，按现有夹具校准响应。记录 Git refs、实际请求序列和进程退出码。每组重建现场，证据保存在 `tasks/evidence/P1-FEAT-20261216-232223-issue-branch-prd-enqueue/`。不依赖线上 #659。双环境模拟跨设备，披露未验证的真实平台差异。

```yaml
- id: rv-1
  behavior: "主分支禁止直推，修改已有需求并带上配图，在一台设备入队，另一台设备查看并认领"
  expected: "一次入队成功，主分支不变。两台设备看到同一版需求和配图，执行器沿用该版本。"
  reviewer: human
  presentation: "tasks/evidence/P1-FEAT-20261216-232223-issue-branch-prd-enqueue/rv-1.md，展示两端需求、附件摘要、工单及版本对照。"
  real_entry: "A 运行 kc issue create tasks/pending/demo.md --include assets/demo.png --repo-id demo --json，B 同步 Console 打开工单需求，再运行 kc run --repo-id demo --issue <实际编号>。"
  mock_boundary: "仅替换 gh 和模型进程。以真实 Git 提交旧版，A 修改正文并新增配图。另测主线完全没有该文件及仅发布后再入队。"
  tier: R3
  test_layer: e2e
  required_for_acceptance: true
  critical_value_source: "从真实 Issue 正文取固定 SHA 和路径，从 bare 远端读 blob，与 A 的修订、B 详情及执行器实际输入核对。"
  must_cross: "创建 → 隔离提交与推送 → 固定链接 → ready → B 的 Console 远端同步与详情 → 认领和工作树准备。"
  forbidden_bypasses: "禁止预推任务分支、向 B 手拷文件、预填快照、直接调用恢复或跳过实际详情入口。"
  fresh_state_probe: "第三个干净 clone 核对原主分支零推送、任务提交和附件；独立读取请求日志确认一个 Issue、发布前零认领。"
  final_tree_evidence: "rv-1.md 记录最终实现树、两端版本和真实页面证据层级。发布、读取或断言变动后重采。"
  negative_control: "旧树以显式任务分支模式重放旧版主线场景。另让任务分支顶端改写需求。"
  expected_fail: "旧树拒绝本地修订。错版不得被当作固定版本执行。"
- id: rv-2
  behavior: "发布途中断网，再次入队。另让两人修改需求的同一段"
  expected: "中断后复用原工单，发布完整前不能认领。真实冲突时双方内容都保留，并指出冲突位置。"
  reviewer: verifier
  real_entry: "连续两次 kc issue create tasks/pending/demo.md --repo-id demo --json；并行运行 kc daemon run --repo . --interval 2 --concurrency 1 观察准入。"
  mock_boundary: "gh 保存创建后丢响应、推送后回写失败、ready 写入后断开分别注入。用第二个 clone 制造同段冲突及无冲突对照。"
  tier: R3
  test_layer: e2e
  required_for_acceptance: true
  critical_value_source: "从 gh 实收请求取建单次数、标记和标签顺序，Git 取共同祖先、两方 blob 与推送结果。"
  must_cross: "真实创建 → 故障 → 新进程识别发布身份 → 对账或三方合并 → 读回后准入。"
  forbidden_bypasses: "不得传恢复编号、预写链接或 ready、清空历史、只按最终 Issue 数判断。"
  fresh_state_probe: "新进程核对创建请求仅一次、认领晚于固定链接、冲突双方文件和远端引用不变。无冲突时比对双边修改均保留。"
  final_tree_evidence: "rv-2.md 保存实现树、分支图、各断点请求时序和差异；重试、标记、合并规则变化后重采。"
  negative_control: "加入另一个同路径但身份不同的候选，并让创建结果暂时不可见。"
  expected_fail: "不得误关联、重复创建或授权认领，记录不确定原因。"
- id: rv-3
  behavior: "通过看板和自动调度分别入队，交付前在本地继续修改一份草稿"
  expected: "各入口遵守同一发布策略。交付后原任务不再排队，后续草稿仍可找回。"
  reviewer: verifier
  real_entry: "运行 kc console --no-browser，通过实际 Backlog 入队；独立环境运行 kc backlog advance --repo-id demo。完成隔离 PR 合并及归档，重启并再次推进。"
  mock_boundary: "仅 gh 与外部模型替身。分别测试未配置策略、允许直推时选择 base_branch、已链接 pending 及仅发布。"
  tier: R3
  test_layer: e2e
  required_for_acceptance: true
  critical_value_source: "读取真实路由请求、配置文件、远端接收记录、PR 合并提交和用户编辑前后文件及索引指纹。"
  must_cross: "生产页面 → 入队 API 或自动推进 → 共享发布 → 本地快照 → 合并归档 → 重启后扫描。"
  forbidden_bypasses: "禁止手改数据库、前端注入状态、手工移除草稿或直接调用去重函数。"
  fresh_state_probe: "重启后读取看板、Git 状态与请求历史，未完成发布无 ready，已交付任务无新工单，修改稿和无关暂存仍在。"
  final_tree_evidence: "rv-3.md 记录最终树、真实页面与请求证据、重启前后差异；入口或收尾逻辑变化后重采。"
  negative_control: "本地同名稿含交付后新增内容，另造已关闭但未合并的 PR。"
  expected_fail: "不能清理新稿，也不能仅凭关闭判定已交付。"
```

补测显式恢复、并发重试、仅远端变化、无共同祖先、非法配置、未授权推送、附件冲突和通知失败。保留单次运行与自动调度原有启动边界。执行前核对 CLI 帮助，保留 macOS 和 Windows 行为。

```bash
uv run pytest -o addopts= -q tests/test_issue_prd_publication.py tests/test_backlog_api.py tests/test_backlog_advance.py tests/test_backlog_prd_content.py tests/test_kedacode_operator_skill.py
just test
uv run mkdocs build --strict
```

## 8. Delivery Dependencies

- Depends on tasks/issues:
  - none
- Gate type: none
- Sequence: via-main
- Notes: #659 是现场案例，不是交付前置。若本机通知修复已合入则直接复用。

## 9. Acceptance Checklist

### 9.1 人读呈递区（Human Review Surface）

**主演示脚本**

1. 在 A 展示远端旧版和本机修订，执行一次入队。
2. 在 B 的真实看板打开需求，核对修订、配图和工单编号。
3. 核对认领使用的版本与固定链接一致，主分支未被推送。标明双环境模拟及外部替身。

| 观察结果 | 交付时提供的入口 | 快速核对 |
| --- | --- | --- |
| rv-1 两台设备使用同一版 | `cat tasks/evidence/P1-FEAT-20261216-232223-issue-branch-prd-enqueue/rv-1.md` | 修订文字、附件指纹及提交相同，主分支推送次数为零 |

rv-2 和 rv-3 的异常时序、草稿保护与兼容矩阵由独立验证者检查。

### 9.2 Acceptance Evidence Package

先呈递双设备对照，再提供冲突与恢复请求时间线、两类配置和交付前后本地差异。所有证据待实施后采集。

### Human-Confirmed

- [ ] 我接受升级默认目标及显式保留原发布方式的效果。
- [ ] 我接受自动合并范围与真实冲突时的提示和停写行为。
- [ ] 我在 §9.1 确认第二台设备能找到并使用入队版本。

### Architecture Acceptance

- [ ] 三类入口共享策略与恢复准入，未引入额外服务或强推路径。

### Behavior Acceptance

- [ ] rv-1 证明新增及修订需求可一次发布、跨设备读取和接续，无主分支写入。
- [ ] rv-2 证明安全合并、真实冲突保护、断点恢复、未知写入与防重均符合 §7.1。
- [ ] rv-3 证明配置兼容、已有链接不绕过发布、交付后不重复入队且用户修改无损。

### Validation Acceptance

- [ ] 最终树真实入口、负控、定向回归和本地核心测试结果可追溯，页面证据注明验证层级。

### Documentation Acceptance

- [ ] 升级说明、示例配置、CLI 帮助、指南和随包技能一致，严格构建通过。

### Delivery Readiness

- [ ] 完成独立验证、最终核对与人审导航，按仓库归档规则处理验收状态。

## 10. Functional Requirements

- **FR-1**：所有 PRD 入队入口默认发布到任务分支，显式保留原模式。对已有仓库提示变化。
- **FR-2**：按共同祖先处理选定材料，安全合并并展示差异，冲突停写，保护本地和远端修改。
- **FR-3**：发布中断后自动识别可恢复工单，先核验材料和固定引用再入队，禁止盲目重发。
- **FR-4**：支持仅发布、跨设备发现和读取固定版本，成功后刷新本机状态，实际入队才唤醒 daemon。
- **FR-5**：交付后消除重复待办，保留并提示后续修改，不自动重排历史任务。

## 11. Non-Goals

不建设独立需求存储、不更改审批权限、不迁移历史工单、不自动切换本机分支、不开放任意工作区文件上传。

## 12. Risks And Follow-Ups

文本合并成功仍可能改变需求含义。优先校验已有结构与人工决策，无法确认时提供差异并停下。远端读取不完整时宁可等待或说明阻塞。跟踪真实冲突、人工恢复和重复派工频次，再评估共享需求存储。

## 13. Decision Log

| ID | 决策 | 选择 | 理由 |
| --- | --- | --- | --- |
| D-01 | 默认发布位置 | 任务分支，允许仓库显式直推 | 统一受保护与普通仓库的操作 |
| D-02 | 跨设备依据 | 固定提交与选定材料 | 避免分支前进改变授权版本 |
| D-03 | 发布中断 | 复用可信原工单 | 减少重复建单和人工接续 |

### Final Reconciliation

- Interpretation: 待核对 §1 场景及 §2 最终决定。
- Public behavior and contracts: 待核对默认值、旧选项与各入口行为。
- Related PRD status: 待核对受保护分支发布和本机通知修复。
- Requirements and risks: 待按最终树证据核对 FR-1 至 FR-5。
- Reconciled differences: 待实施后记录差异及处置。
