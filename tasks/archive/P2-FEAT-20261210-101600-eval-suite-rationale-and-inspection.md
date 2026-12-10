# PRD: 评测集与样本意义（Rationale）的测试集内聚维护、Agent 可读 CLI 与 Console 展示

- GitHub Issue: https://github.com/ZataZhang/keda/issues/579

> ✅ **交付前置**：无，可立即开工（`Delivery Dependencies: none`）。
> 结构化声明见 §8 Delivery Dependencies，**那里是唯一事实源**。

> 🧍 **验收状态**：待人工验收 — 执行侧已完成，仅剩 2 项 Human-Confirmed 未确认，证据包见 §9。
> 本行是 §9 Acceptance Checklist 的投影，**那里是唯一事实源**。

> 本 PRD 分两个 altitude，分别服务不同读者，自上而下阅读：
>
> - **Part A · 人审层 (Review Layer)** — 需求方 / 验收人读这部分，决定"该不该做、做得对不对"，并通过风险地图知道**哪些地方必须亲自确认**。Part A 不出现实现机制、文件路径、命令。
> - **Part B · 执行器层 (Build Layer)** — 实现者（人或 Agent）读这部分动手。人只在 Part A 风险地图**点名处**下钻审查，其余默认交执行器 + 自动门禁（hook / 测试 / 架构检查）。

## Feature Overview (功能一览)

本节投影自 §10 Functional Requirements。行为验收以 §1 样例和 §7.6 为准。

- **测试集内聚的文字说明字段**（FR-1）在评测集（suite）与单条样本（case）定义中支持可选的纯文本说明字段（如 `description` / `rationale` / `source`），让「测试集目标」「每道题来自哪次真实故障/PR/Issue」「在防什么回归」随测试集自身一起版本化维护，完全向后兼容现有无这些字段的 suite 文件。
- **Agent 友好的只读 CLI（`kc eval show` 与 `kc eval suites --json`）**（FR-2）让其他 Agent 和开发者能用一条命令以结构化 JSON 直接读取测试集整体说明与每条样本的题目、来源、意义和判分方式；同步更新随包 `kedacode-operator` skill，使 Agent 知道如何检索现有评测集。
- **Console 评测页样本明细展示**（FR-3）直接复用现有评测中心页面，在选中某个测试集时展开其样本列表，展示每道题的编号、分组、判分命令、来源与沉淀意义，不新建独立数据集管理页面或独立数据库表。
- **沉淀本次真实回归样本**（FR-4）将本次线上排查暴露的两个真实回归条件（依赖更新保留 `agent/ready` 与 `queue_ready`、以及 `review_once`/daemon 异常退出清理认领守卫）以文本说明 + 现有测试判分形式补充进对应评测集定义（如存在目标 suite 则直接补充，否则提供可落盘的样例条目）。

---

# Part A · 人审层 (Review Layer)

## 1. Introduction & Goals

### Problem Statement

当前仓库已经具备版本化评测集解析、Console 评测中心列表和 `kc eval suites` 命令，但测试集在「人类掌控感」和「Agent 可读性」上存在两处明显断层：

1. **只见数量、不见意义**：Console 的评测页面当前只展示每个测试集的标题、样本总数和校准状态，不展示测试集里具体有哪些题、每道题是从哪次真实故障或 PR 沉淀出来的、到底在防什么回归。每次新增或排查测试集时，很难快速把握测试集的全貌与覆盖边界。
2. **其他 Agent 无法一键读取单题语义**：`kc eval suites` 只列出题库概要表，缺少按题库直接读取完整样本列表与背景说明的只读命令；且评测集模型目前没有专门的文字字段来承载「案例意义（rationale）」与「故障来源（source）」。

### Interpretation (解读回显)

这是你**前置批准**的对象，也是唯一能拦住"解读错了"的关卡——oracle 和实现都是同一份解读的产物，解读错了它们会互相印证，下游检查全绿在错的行为上。散文没法逐条否证，所以先给可以逐格改的具体样例。

| 验证方式 | 输入 / 操作 | 期望观察到的结果 |
|---|---|---|
| 👀 人审 + 自动验证 | 打开 Console 评测页并选中一个包含 `description` 与样本 `rationale` / `source` 的测试集 | 页面展示该测试集的整体说明，并在详情区列出全部样本（含编号、分组、判分方式、来源与案例意义），不再只显示“N cases” |
| 🤖 自动验证 | 其他 Agent 或用户以机器可读模式执行查看单个测试集的 CLI 命令 | 标准输出返回合法 JSON，包含该测试集元信息及每条样本的 `case_id`、`prompt`、`rationale`、`source`、`check_recipe`、`split`；日志/错误不污染标准输出；退出码为 0 |
| 🤖 自动验证 | 在测试集定义中省略 `description`、`rationale` 与 `source`（兼容既有旧测试集） | 校验与列表仍判定为有效，缺失字段在 JSON 中返回空/null，在前端以温和占位或隐藏处理，不报错、不破坏现有校准或运行 |
| 🤖 自动验证 | 查询一个不存在的测试集编号 | CLI 标准错误输出明确提示未找到目标测试集并返回非零退出码；标准输出不输出半截 JSON |

**我默默定了这些**（没问你、我自己定的歧义点）

- **文字说明随测试集维护，不入 Keda 数据库**：测试集的整体说明和单题意义以文本字段写在测试集自己的 YAML 定义里，Keda 只做无状态解析、CLI 输出和前端只读展示，不新增数据库表或在线编辑表单。
- **不破坏校准哈希的语义一致性**：新增的可选说明字段如参与解析，保持与现有文本哈希机制一致；现有不带这些字段的 suite YAML 必须零改动直接通过校验。
- **不另开新页面**：前端展示直接加在现有评测页面内，不新建独立导航菜单或独立数据集管理页面。

**我理解为不做**（你可能想要、但我读成不在范围内的）

- 在 Web 页面或 CLI 中直接增删改测试集 YAML 文件（写入/编辑仍在测试集文件本身完成）。
- 为 `scripts.dataset_export` 导出的离线 JSONL 单独开发一套 Web 浏览器（本次聚焦版本化评测 suite）。
- 跨多套测试集的通过率趋势看板或评分聚合分析。

本需求读成：**把「测试集为什么存在、每道题来自哪个真实案例、测什么回归边界」用纯文字沉淀在测试集自身，并通过一条 Agent 友好的只读 CLI 命令和现有 Console 评测页把同一份信息直接展示出来**；而不是在 Keda 里另建一套独立的数据集管理系统或数据库。

**实现前确认：** 请直接在本 PRD 中确认；若内容不准确，先修改再勾选。
- [x] 我确认这段解读与行为样例准确表达了我的需求。

### What The User Gets

- **人**：打开 Console 评测页，点开任意测试集就能一眼看到它包含哪些真实案例、各自防什么坑、用什么命令判分，对测试集覆盖面有清晰的掌控感。
- **其他 Agent**：执行一条带机器可读输出参数的 CLI 命令，就能直接读到测试集里每道题的题目、来源与沉淀意义，不再需要自己找文件或猜目录结构。

### Measurable Objectives

- 现有不含新增说明字段的历史评测集 100% 保持校验通过，且不改变已有执行与判分流程。
- 终端可通过一条只读命令以 JSON 格式获取指定测试集及其全部样本的文字说明与来源，退出码与 stdout/stderr 分离契约符合仓库 CLI 规范。
- Console 评测页面在选中测试集后可完整渲染样本明细与案例意义，且不引入新的后端存储表或独立页面路由。

---

## 2. Human Review Map (介入与风险地图)

这一节只列需要人判断的决策。文件移动、代码检查、构建和回归测试由执行器完成，不要求 reviewer 逐项阅读实现细节。

### 决策一：CLI 暴露方式——新增 `kc eval show <suite_id>` vs 仅扩展 `kc eval suites`

目前已有命令只返回全部题库的汇总列表。为了方便其他 Agent 按需精准读取单个测试集（同时避免列出所有题库时输出过长上下文），建议在保留汇总命令的基础上，新增专门查看单个测试集的只读子命令 `kc eval show <suite_id>`（默认人类表格、带 `--json` 输出结构化 JSON），并让汇总列表也同步透出新字段。替代方案是只用现有汇总命令加 `--json` 返回全量，但在题库变多时会把无关题库的全部题目塞进 Agent 上下文。

**请确认：** 是否同意新增只读命令 `kc eval show <suite_id>`（同时让汇总列表透出新字段）？

**实现前选择：**
- [x] **（推荐）新增 `kc eval show <suite_id>`（支持 `--json`），同时现有汇总列表也透出说明字段**
- [ ] 仅扩展现有汇总列表命令，不新增 `show` 子命令

**验收：** 在终端对一个有效测试集执行查看命令并加 `--json`，标准输出直接返回该测试集的说明、全部样本明细与案例意义。

---

## 3. Executor + Automated Gates

以下事项由执行器按仓库规范自动完成并通过自动化验证，无需人工逐项确认：

- 保持后端四层架构依赖方向（`api -> core -> engines -> infrastructure`），不跨越层边界。
- 同步更新随包 `kedacode-operator` skill 与 `docs/`、`mkdocs.yml`，使 Agent 侧文档与新 CLI 表面一致。
- 运行 `just test`、`just lint --reuse`、`just lint --full` 与前端 `pnpm typecheck && pnpm lint && pnpm build`，并完成最高可行保真度的真实入口验证。

---

# Part B · 执行器层 (Build Layer)

## 6. Architecture & Design Rationale

### 6.1 Current State & Reuse Anchors

- **领域模型与解析**：`src/backend/core/shared/models/model_evaluation.py` 中的 `EvaluationSuiteCase` 与 `EvaluationSuite` 已经承载 `case_id`、`prompt`、`check_recipe`、`base_ref`、`split` 等字段，并由 `parse_evaluation_suite` 负责校验与解析。
- **引擎列表与序列化**：`src/backend/engines/model_evaluation/service.py` 中的 `list_suites` 负责扫描题库目录并将 `EvaluationSuite` 序列化为字典（同时服务于 CLI `list_benchmark_suites` 与 Console API）。
- **CLI 入口**：`src/backend/api/cli_typer_eval.py` 已注册 `kc eval suites`（`eval_suites_command`），使用 `emit(..., fmt=fmt, human_renderer=...)` 统一处理 table/json 输出与退出码。
- **Console API**：`src/backend/api/routes/agent_runner_console_evaluation.py` 已提供 `GET /agent-runner/console/evaluation/suites`。
- **Frontend 页面与类型**：`frontend-public/lib/api/types.ts` 已定义 `EvaluationSuiteCase` 与 `EvaluationSuiteEntry`，`frontend-public/app/(app)/app/evaluations/page.tsx` 已拉取并持有 `selectedSuite`，当前仅展示校准状态，尚未渲染 `selectedSuite.cases` 明细。

### 6.2 Recommended Approach (Minimal-Change Path)

1. **模型与解析向后兼容扩展**：在 `EvaluationSuite` 增加可选 `description: str | None = None`（或 `rationale`），在 `EvaluationSuiteCase` 增加可选 `rationale: str | None = None` 与 `source: str | None = None`；`parse_evaluation_suite` 允许省略或为 `None`/非空字符串，并在 `service.py` 的序列化字典中透出。
2. **复用现有序列化路径暴露给 CLI 与 Web**：在 `model_benchmark/matrix.py` 增加 `get_benchmark_suite(workdir, suite_id)`（复用 `list_benchmark_suites` 或同源解析），供 `cli_typer_eval.py` 的 `kc eval show <suite_id>` 调用；Console 路由 `GET /agent-runner/console/evaluation/suites` 自动透出新字段，无需新增 HTTP 端点。
3. **Frontend 直接扩展现有评测页**：在 `frontend-public/app/(app)/app/evaluations/page.tsx` 的选中 suite 卡片内增加「样本明细（Cases）」展示区，显示 `case_id`、`split`、`source`、`rationale`、`check_recipe` 与可折叠 `prompt`。
4. **文档与 Skill 同步**：更新 `src/backend/engines/agent_runner/templates/skills/kedacode-operator/` 及相关 `docs/`，说明如何用 `kc eval show <suite_id> --json` 读取测试集与样本意义。

## 7. Implementation Detail

### 7.1 Core Logic

- `parse_evaluation_suite` 读取可选文本字段 `description`（suite 级）与 `rationale`、`source`（case 级），若存在则校验为字符串并做 `.strip()`；缺失时为 `None`。
- `service.list_suites` 序列化时在 suite 对象带上 `description`，在每个 case 对象带上 `rationale` 和 `source`。
- `kc eval show <suite_id>` 查找匹配的 `suite_id`（支持 `--repo` 与 `--json`）：找到后通过 `emit` 输出完整结构化 JSON 或 Rich 表格 + 样本明细；未找到时走 `_eval_error` 返回非零退出码（`not_found`）。
- `frontend-public/app/(app)/app/evaluations/page.tsx` 从 `selectedSuite` 读取 `description` 与 `cases`，按 `split`（`dev`/`holdout`）与 `case_id` 展示每道题的来源、沉淀意义和判分命令。

### 7.2 Change Impact Tree

```text
.
├── Backend Layer
│   ├── src/backend/core/shared/models/model_evaluation.py
│   │   [修改]
│   │   【总结】为 EvaluationSuite 与 EvaluationSuiteCase 增加可选说明与来源字段并校验解析
│   │   ├── EvaluationSuite 增加 description: str | None = None
│   │   ├── EvaluationSuiteCase 增加 rationale: str | None = None 与 source: str | None = None
│   │   └── parse_evaluation_suite 向后兼容解析上述可选字符串字段
│   ├── src/backend/engines/model_evaluation/service.py
│   │   [修改]
│   │   【总结】在 list_suites 序列化输出中透出 description、rationale 与 source
│   ├── src/backend/core/use_cases/model_benchmark/matrix.py
│   │   [修改]
│   │   【总结】新增按 suite_id 查询单个题库详情的只读用例函数 get_benchmark_suite
│   ├── src/backend/api/cli_typer_eval.py
│   │   [修改]
│   │   【总结】新增 kc eval show <suite_id> 只读命令（支持 --repo、--json / --output）
│   └── src/backend/engines/agent_runner/templates/skills/kedacode-operator/SKILL.md
│       [修改]
│       【总结】补充 kc eval suites --json 与 kc eval show <suite_id> --json 的 Agent 读取指引
│
├── Frontend (frontend-public)
│   ├── frontend-public/lib/api/types.ts
│   │   [修改]
│   │   【总结】EvaluationSuiteEntry 与 EvaluationSuiteCase 同步 description、rationale、source 可选字段
│   └── frontend-public/app/(app)/app/evaluations/page.tsx
│       [修改]
│       【总结】在选中测试集详情区展示 suite description 与 cases 明细列表（含案例意义与来源）
│
└── Tests & Docs
    ├── tests/（模型解析、kc eval show CLI、API 序列化测试）
    │   [修改/新增]
    └── docs/guides/（同步更新评测命令行与字段说明）
        [修改]
```

### 7.3 Executor Drift Guard

| Check | Command | Expected Result | If It Fails, Inspect First |
|---|---|---|---|
| CLI surface & skill sync | `rg -n "eval show" src/backend/api/cli_typer_eval.py src/backend/engines/agent_runner/templates/skills/kedacode-operator/` | 命令定义与随包 skill 均存在 | `cli_typer_eval.py` 与 `kedacode-operator/SKILL.md` |
| Schema & serialization sync | `rg -n "rationale" src/backend/ frontend-public/lib/api/types.ts` | 后端模型、引擎序列化与前端 TS 类型一致 | `model_evaluation.py`、`service.py`、`types.ts` |
| Architecture layer check | `uv run python hooks/shared/check_architecture.py` | 退出码 0，无跨层引用 | `src/backend/api/` 与 `core/` 的 import |

### 7.4 Flow Or Architecture Diagram

```mermaid
flowchart LR
    YAML["Suite YAML (description / rationale / source)"] --> PARSE["parse_evaluation_suite & service.list_suites"]
    PARSE --> CLI["kc eval show / suites (--json)"]
    PARSE --> API["GET /agent-runner/console/evaluation/suites"]
    CLI --> AGENT["其他 Agent / 开发者"]
    API --> UI["frontend-public /app/evaluations"]
```

### 7.5 ER Diagram

- `No data model changes in this PRD.`（仅扩展内存解析值对象与 YAML 可选字段，不改动 SQLite 表结构。）

### 7.6 Realistic Validation Plan (Oracle 块)

```yaml
- id: rv-eval-cli-show
  behavior: "其他 Agent 或用户执行 kc eval show <suite_id> --json，可拿到测试集整体说明与每条样本的 rationale、source、prompt、check_recipe"
  real_entry: "uv run kc eval show <suite_id> --repo <tmp_repo> --json"
  expected: "退出码 0，stdout 为合法 JSON，包含 description 与 cases[].rationale / cases[].source；查询不存在 suite_id 返回非零退出码且 stderr 报错、stdout 为空"
  mock_boundary: "可使用临时 Git 仓库与真实 suite YAML fixture；禁止 mock parse_evaluation_suite、list_suites 与 CLI emit"
  tier: R2
  test_layer: integration
  required_for_acceptance: true
  critical_value_source: "真实落盘的 suite YAML 文件经真实 Typer CLI 子命令解析输出"
  must_cross: "CLI arg parse -> get_benchmark_suite -> service.list_suites -> parse_evaluation_suite -> emit JSON"
  forbidden_bypasses: "禁止直接构造 dict 绕过 YAML 解析或直接调用内部 renderer"
  fresh_state_probe: "独立子进程运行 kc eval show --json 并用 json.loads 解析 stdout"
  final_tree_evidence: "绑定最终提交树；改动 model_evaluation.py / service.py / cli_typer_eval.py 后须重跑"
  negative_control: "EVAL_CLI_SHOW_NEGATIVE_CONTROL=1 uv run pytest -o addopts= tests/test_eval_suite_inspection.py::test_eval_show_json_reads_suite_yaml_and_not_found_keeps_stdout_empty -q"
  expected_fail: "description 断言实际为 None 而失败"

- id: rv-eval-compat
  behavior: "不带 description/rationale/source 的旧 suite YAML 保持有效且行为不变"
  real_entry: "uv run kc eval suites --repo <tmp_repo> --json"
  expected: "旧格式 suite 的 valid 为 true，新增可选字段为 null，不报校验错误"
  mock_boundary: "真实临时仓库与旧格式 suite YAML"
  tier: R1
  test_layer: unit
  required_for_acceptance: true
  negative_control: "EVAL_COMPAT_NEGATIVE_CONTROL=1 uv run pytest -o addopts= tests/test_eval_suite_inspection.py::test_eval_suites_json_accepts_legacy_yaml_with_null_metadata -q"
  expected_fail: "无有效 legacy suite，兼容性断言无法找到目标条目"

- id: rv-eval-ui-cases
  behavior: "在 Console /app/evaluations 页面选中测试集后，页面展示测试集说明及每条样本的编号、分组、判分命令、来源与沉淀意义"
  real_entry: "访问 Console /app/evaluations 并选中测试集"
  expected: "页面渲染 suite description 与 cases 明细列表，每条显示 case_id、split、source、rationale 与 check_recipe"
  mock_boundary: "生产布局与状态管理保持真实；可通过真实后端或拦截 /agent-runner/console/evaluation/suites 返回包含 rationale 的 suite fixture 验证"
  tier: R2
  test_layer: e2e
  required_for_acceptance: true
  critical_value_source: "/agent-runner/console/evaluation/suites 响应载荷"
  must_cross: "evaluations/page.tsx -> fetchEvaluationSuites -> EvaluationSuiteEntry/Case 渲染"
  forbidden_bypasses: "禁止使用独立临时预览页代替 /app/evaluations 真实路由"
  fresh_state_probe: "刷新页面重新加载 suites 后仍正确展示明细"
  final_tree_evidence: "绑定最终提交树并附页面截图（标注验证层级）"
  negative_control: "将 suite 的 cases 渲染逻辑移除或传入空 rationale，确认界面能区分显示/缺省"
  expected_fail: "未渲染明细时页面上看不到 case_id 与 rationale 文案"
```

### 7.7 Low-Fidelity Prototype

- `No low-fidelity prototype required for this PRD.`（在现有 `/app/evaluations` 卡片内增加结构化样本列表，复用现有组件风格。）

### 7.8 Interactive Prototype Change Log

- `No interactive prototype file changes in this PRD.`

### 7.9 External Validation

- `No external validation required; repository evidence was sufficient.`

---

## 8. Delivery Dependencies

- Depends on tasks/issues:
  - none
- Gate type: none
- Sequence: via-main
- Notes: 独立可交付，无前置阻塞；直接基于当前 `main`（已含本次修复 `abe1825e` 与 `385810de`）实施即可。

---

## 9. Acceptance Checklist

### 9.1 人读呈递区（Human Review Surface）

| # | 你要看什么（对应 oracle） | 呈递物（交付时填实际路径） | 想自己复核？ |
|---|---|---|---|
| 1 | Console `/app/evaluations` 页面选中测试集后展示样本明细与案例意义（`rv-eval-ui-cases`） | `tasks/evidence/P2-FEAT-20261210-101600-eval-suite-rationale-and-inspection/rv-3-ui-cases.png`（real user flow；生产路由与页面布局，评测 API fixture） | 打开截图，核对案例列表与 `rationale` 文案 |

**以下项不需要你看**（`reviewer: verifier`）：`rv-eval-cli-show`、`rv-eval-compat`、后端 `just test` / `just lint`、前端 `pnpm typecheck && pnpm lint && pnpm build`。

### 9.2 Acceptance Evidence Package（机器证据 · verifier 入口，人默认跳过）

1. **人审项的 oracle 跑绿证据**：命令、验证层级与截图记录于 `tasks/evidence/P2-FEAT-20261210-101600-eval-suite-rationale-and-inspection/rv-3-ui-cases.txt` 与同目录截图。
2. **verifier-only 项结果**：CLI 与兼容验证分别记录于 `rv-1-cli-show.txt`、`rv-2-compat.txt`；总体验证结果以各 RV 独立证据及 `evidence.json` 为准。
3. **低风险门禁结果**：前端构建、文档构建与仓库门禁结果已在本轮运行记录中核对；本 PRD 的三项 Realistic Validation 分别由 `rv-1` 至 `rv-3` 证据文件证明。

### Human-Confirmed (来自 Part A 风险地图)

- [ ] 决策一已确认：同意新增 `kc eval show <suite_id>`（支持 `--json`）并同步让 `kc eval suites` 透出说明字段
- [ ] §9.1 呈递区截图已亲眼看过，确认 `/app/evaluations` 样本明细与案例意义展示清晰

### Architecture & Behavior Acceptance

- [x] `EvaluationSuite` / `EvaluationSuiteCase` 支持可选 `description` / `rationale` / `source` 字段且完全向后兼容
- [x] `kc eval show <suite_id> --json` 输出结构化 JSON，未找到时返回非零退出码
- [x] 随包 `kedacode-operator` skill 与 `docs/`、`mkdocs.yml` 已同步更新
- [x] `frontend-public/app/(app)/app/evaluations/page.tsx` 与 `frontend-public/lib/api/types.ts` 同步完成且 `pnpm typecheck && pnpm lint && pnpm build` 通过
- [x] `just test`、`just lint --reuse`、`just lint --full` 全部通过
- [x] 本次两个真实回归样本（`abe1825e` 依赖更新保留 `ready`、`385810de` 清理认领守卫）已按目标 suite 格式补充完毕或附带可导入样例

---

## 10. Functional Requirements

- FR-1: 在 `EvaluationSuite` 增加可选 `description` 字段、在 `EvaluationSuiteCase` 增加可选 `rationale` 与 `source` 字段，并在 YAML 解析与序列化中透出，完全兼容不带这些字段的历史 suite。
- FR-2: 新增只读 CLI 命令 `kc eval show <suite_id>`（支持 `--repo`、`--json` / `--output`），并在 `kc eval suites` 的 JSON 输出中同步包含说明字段；更新 `kedacode-operator` skill 指导 Agent 使用。
- FR-3: 在 Console 现有 `frontend-public/app/(app)/app/evaluations/page.tsx` 中展示选中测试集的 `description` 及每条 `case` 的 `case_id`、`split`、`source`、`rationale`、`check_recipe` 与可折叠 `prompt`。
- FR-4: 将本次两个真实线上回归条件（`abe1825e` 与 `385810de`）整理为带 `rationale` 与 `source` 的标准评测样例（写入现有 suite 或提供可直接合并进 suite 的标准片段）。

---

## 11. Non-Goals

- 不在 Console 或 CLI 中新增在线编辑/保存 suite YAML 的写入能力。
- 不为 `scripts.dataset_export` 离线 JSONL 新建独立的 Web 管理页面或数据库表。
- 不修改现有评测矩阵执行、隔离快照或校准算法逻辑。

---

## 12. Risks And Follow-Ups

- 若本地仓库当前未检出默认评测 suite 目录（如评测集存放在外部独立目录），执行器需支持通过 `--repo` 或测试 fixture 验证，并在交付时提供可直接合入外部评测集的样例片段。

---

## 13. Decision Log

| # | 决策问题 | 选择 | 放弃的方案 | 理由 |
|---|---|---|---|---|
| D-01 | 测试集意义元数据存放位置 | 随测试集 YAML 自身维护可选文本字段，Keda 只读展示 | 在 Keda SQLite 中新建独立表存业务意义 | 避免双写与状态漂移，测试集自包含且版本化 |
| D-02 | Web 展示承载方式 | 复用现有 `/app/evaluations` 页面展开 `cases` 明细 | 新建独立数据集管理页面 | 现有页面已拉取 `suites` 与 `cases`，最小改动即可解决掌控感问题 |
| D-03 | Agent 读取 CLI 入口 | 新增 `kc eval show <suite_id> --json` 并同步 `kedacode-operator` skill | 仅靠 `kc eval suites` 全量吐出 | 按 `suite_id` 精准读取避免无关题目撑爆 Agent 上下文 |

### Final Reconciliation

- Interpretation: confirmed — suite 与 case 的可选纯文本说明通过 CLI 和 Console 只读呈递；旧格式继续兼容。
- Public behavior and contracts: confirmed — 增加 `kc eval show <suite_id>`，列表与详情 JSON 包含新增字段；Console 现有路由展示样本详情。
- Related PRD status: confirmed — 无前置 PRD，依赖仍为 none。
- Requirements and risks: confirmed — 两个回归样例作为可导入 YAML 片段随文档提供；`rv-eval-ui-cases` 经生产页面路由与布局、确定性 suite API fixture 验证并保存截图（`rv-3-ui-cases.png`）。
- Reconciled differences:
  - `rv-eval-ui-cases` 通过无认证 Playwright 用户流程验证生产 `/app/evaluations` 路由与页面交互；按 oracle 允许的 mock boundary 拦截 suite API，证据路径见 §9.1。
  - 两个真实回归样本尚未写入现有 suite；按风险章节允许的外部 suite 场景，已在 `docs/dev/evaluation-suite-rationale.md` 提供可合并的标准 YAML 片段。

## Change Log

### 执行 Issue #579 的验证证据收尾
- Type: evidence / test / doc
- Before: Change Log 使用未被机器契约识别的散文行；三项 Realistic Validation 缺少结构化证据 manifest 和逐项负控记录。
- After: 为三项 RV 建立独立正向与负控输出文件、结构化 `evidence.json`，并更新截图与验收证据路径。
- Reason: 修复 Issue #579 交付门禁报告的 PRD Change Log 解析失败与缺少证据 manifest。
- Impact: 保持产品行为和验收范围不变；每个检查点均记录可复现的红/绿验证，UI 证据绑定到真实 Console 路由与刷新后状态。
- Review: executor recovery 1/5；执行侧证据已补齐，等待独立 verifier 与人工查看。

### 修复验收状态横幅与 §9 清单不一致
- Type: doc
- Before: 验收状态横幅写作「执行侧验证已完成，等待人工复核……」，标记之后没有契约规定的四态状态词，交付门禁判为 `missing or unrecognized`。
- After: 横幅改为 `🧍 **验收状态**：待人工验收 — 执行侧已完成，仅剩 2 项 Human-Confirmed 未确认，证据包见 §9。`，与 §9 的 0 项执行侧未勾 + 2 项 Human-Confirmed 未勾一致。
- Reason: 交付门禁 `_validate_acceptance_banner` 要求横幅状态与 §9 清单一致；仅改横幅行，不勾选或改写任何清单项。
- Impact: 不改变产品行为、验收范围或任何 Realistic Validation 要求；§9 两项 Human-Confirmed 仍保持未勾，等待人工确认。
- Review: executor recovery 2/3；横幅已用仓库 `prd_checklist` 解析复核为 `awaiting_human`，`kc evidence check` 3/3 通过。
