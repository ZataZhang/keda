# PRD: 统一评测题库目录解析（`kc eval` 与 Console 评测页按同一规则、同一仓库取题库）

> ✅ **交付前置**：无，可立即开工。
> 结构化声明见 §8 Delivery Dependencies，**那里是唯一事实源**。

> ⬜ **验收状态**：未开工。
> 本行是 §9 Acceptance Checklist 的投影，**那里是唯一事实源**。

> 本 PRD 分两个 altitude，分别服务不同读者，自上而下阅读：
>
> - **Part A · 人审层 (Review Layer)** — 需求方 / 验收人读这部分，决定"该不该做、做得对不对"，并通过风险地图知道**哪些地方必须亲自确认**。Part A 不出现实现机制、文件路径、命令。
> - **Part B · 执行器层 (Build Layer)** — 实现者（人或 Agent）读这部分动手。人只在 Part A 风险地图**点名处**下钻审查，其余默认交执行器 + 自动门禁（hook / 测试 / 架构检查）。

## Feature Overview (功能一览)

本节投影自 §10 Functional Requirements。行为验收以 §1 样例和 §7.6 为准。

- **一条解析规则，两个入口共用**（FR-1）：命令行评测（`kc eval`）和 Console 评测页用同一个函数决定"题库在哪个目录"，规则是目标仓库根目录下的 `tasks/evaluation-suites/`。
- **Console 评测页按所在仓库取题库**（FR-2）：Console 在哪个仓库里启动，评测页就列出该仓库自己的题库，不再固定列出 Keda 源码自带的题库。
- **题库里的"当前仓库"指题库所在的仓库**（FR-3）：题库定义里写的"当前仓库"（内部写法 `repo_path: "."`）统一解析为题库所在的那个仓库，不再按"向上找 `pyproject.toml`"来猜。
- **两个入口的既有行为保持不变**（FR-4）：在 Keda 仓库里，两个入口列出的题库与现在一致；按指定路径查看题库的用法、输出格式和出错时的退出码不变。
- **找不到题库时明确报错，不借用别的仓库**（FR-5）：目标仓库没有题库目录时，Console 评测页显示空列表，命令行报"未找到评测集目录"并非零退出，两者都不回落到 Keda 自带题库。
- **不打通两条评测线的能力差异**（§11）：评审打分与三组对照实验互不补齐，默认题库 ID 的行为也不在本次范围内。

---

# Part A · 人审层 (Review Layer)

## 1. Introduction & Goals

### Problem Statement

Keda 管理多个项目，但评测题库只有放在 Keda 源码仓库里才能被 Console 用上：

- Console 评测页列出和加载题库时，固定读取 Keda 源码根目录下的题库目录，与 Console 实际在为哪个仓库服务无关。在被 Keda 管理的另一个项目里打开评测页，看到的仍然是 Keda 自己的 4 套题库，这些题的基线提交也只存在于 Keda 仓库的历史里。
- 命令行 `kc eval` 已经按命令所在的仓库查找题库，与 Console 不是同一套做法。同一个"题库在哪"的问题有两个答案，页面能列出的题库和命令行能列出的可能不一致。
- 题库定义里可以用"当前仓库"指代被评测的仓库，但它现在按"从 Keda 安装位置和当前目录向上找 `pyproject.toml`"来定位。对一个没有 `pyproject.toml` 的项目（例如纯前端仓库），结果会落到 Keda 的安装目录，而不是该项目本身。

### Interpretation (解读回显)

这是你**前置批准**的对象，也是唯一能拦住"解读错了"的关卡——oracle 和实现都是同一份解读的产物，解读错了它们会互相印证，下游检查全绿在错的行为上。散文没法逐条否证，所以先给可以逐格改的具体样例。

| 验证方式 | 输入 / 操作 | 期望观察到的结果 |
|---|---|---|
| 👀 人审 + 自动验证 | 在一个带有自己的 `tasks/evaluation-suites/` 的其他项目里启动 Console，打开评测页 | 题库下拉只列出该项目的题库，不出现 Keda 自带的 `keda-history-v1` 等题库 |
| 🤖 自动验证 | 在 Keda 仓库检出中执行列出题库的命令，或打开 Console 评测页 | 两个入口都列出 Keda 自带的题库（`keda-history-v1`、`keda-history-expanded-v1`、`keda-history-recovered-v1`、`keda-behavior-v2`、`example`），与改动前一致 |
| 🤖 自动验证 | 在仓库的子目录里（不在根目录）启动 Console 或执行题库命令 | 结果与在仓库根目录执行相同，仍然读取该仓库的题库 |
| 🤖 自动验证 | 在一个没有 `pyproject.toml`、但带有题库和基线提交的其他项目里，执行不调用模型的题库校准 | 校准正常读取该项目的基线并完成；不会因为找不到基线而失败 |
| 🤖 自动验证（失败场景） | 在一个没有 `tasks/evaluation-suites/` 目录的仓库里打开 Console 评测页 | 页面显示空题库列表并提示当前仓库没有题库，不出现 Keda 自带题库 |
| 🤖 自动验证（失败场景） | 在一个没有 `tasks/evaluation-suites/` 目录的仓库里执行列出题库的命令 | 标准错误提示"未找到评测集目录"及具体路径，退出码非零，标准输出没有内容 |

本表的有效行为行即验收 oracle，改表格里的一格就等于改验收标准。

**我默默定了这些**（没问你、我自己定的歧义点）

- **"目标仓库"的判定方式**：命令行沿用现状——`--repo` 指定的目录，未指定时为当前目录；Console 取 Console 进程的当前目录。两者都先找到所在的 Git 仓库根目录，再取其下的 `tasks/evaluation-suites/`。
- **不新增"切换题库来源"的配置项或页面开关**：题库只来自目标仓库，不提供"使用 Keda 自带题库"的回退选项。
- **题库目录固定为仓库根下的 `tasks/evaluation-suites/`**：不引入可配置的题库目录。
- **Keda 自带题库的地位不变**：它们继续作为 Keda 仓库自己的题库存在，在 Keda 仓库里照常可用；其他项目要使用评测，需要在自己的仓库里准备题库。
- **历史 run 的解释不变**：已创建的评测 run 记录了当时的题库内容摘要、基线提交和仓库路径，本次改动不修改已有 run 的记录。

**我理解为不做**（你可能想要、但我读成不在范围内的）

- 给 `kc eval` 增加评审打分和人工授权外发流程，或给 Console 评测页增加三组对照实验入口。
- 修改命令行"未指定题库时默认使用某一套题库"的行为（默认值仍是 Keda 的一套题库 ID，其他项目需显式指定）。
- 让一套题库文件存放在一个仓库、却去评测另一个仓库（题库文件和被评测代码必须同仓库）。

本需求读成：**"题库在哪个目录"只由一条规则回答——目标仓库根目录下的 `tasks/evaluation-suites/`，命令行和 Console 评测页都调用同一个解析函数，Console 评测页因此可以为任何被管理项目的题库服务**；而不是给 Console 增加一个题库目录配置项，或在页面里提供"Keda 自带题库 / 当前仓库题库"的选择。

**实现前确认：** 请直接在本 PRD 中确认；若内容不准确，先修改再勾选。
- [ ] 我确认这段解读与行为样例准确表达了我的需求。

### What The User Gets

- **使用 Keda 管理其他项目的开发者**：在自己项目的仓库里启动 Console，评测页列出的是本项目的题库，可以对本项目的候选方案做评测；不需要把题库放进 Keda 源码仓库。
- **Keda 仓库的维护者**：在 Keda 仓库里使用评测的方式和结果与现在相同。
- **编写题库的维护者**：题库里的"当前仓库"可以放心写成"当前仓库"，它一定是题库文件所在的仓库，无论该项目是否是 Python 项目。

### Measurable Objectives

- 在带自有题库的其他项目中启动 Console，评测页题库清单接口返回的题库 ID 与该项目题库目录中的 YAML 文件定义一致，且不含 Keda 自带题库。
- 在 Keda 仓库检出中，命令行和 Console 评测页列出的题库 ID 集合与改动前相同。
- 在没有 `pyproject.toml` 的仓库中，题库里的"当前仓库"解析为该仓库根目录。
- 目标仓库没有题库目录时，Console 评测页返回空列表，命令行返回非零退出码，两者都不读取 Keda 源码目录下的题库。

---

## 2. Human Review Map (介入与风险地图)

这一节只列需要人判断的决策。文件改动、代码检查、构建和回归测试由执行器完成，不要求 reviewer 逐项阅读实现细节。

### 决策一：Console 评测页为哪个仓库的题库服务

建议 Console 评测页始终服务"Console 所在的仓库"：在哪个仓库里启动 Console，评测页就列出哪个仓库的题库。这与命令行的默认行为一致（不指定路径时按当前所在的仓库查找），符合"页面只是命令行能力的界面封装"的定位，也让被 Keda 管理的其他项目可以直接使用评测页。

另一种做法是在评测页提供"仓库"选择，允许在页面里切换到其他已登记仓库的题库。它需要新增页面交互和后端的按仓库读取参数，而目前评测页没有任何仓库选择的入口，现有证据也没有显示需要在 A 仓库的 Console 里评 B 仓库的需求，所以不建议本次做。

如果这个判断错了，后果是：希望在 Console 里集中评多个项目的人需要分别到各项目目录启动 Console。

**请确认：** 是否同意 Console 评测页按"Console 所在仓库"取题库，本次不增加仓库切换入口？

**实现前选择：**
- [ ] **（推荐）Console 评测页按 Console 所在仓库取题库，不增加仓库切换入口**
- [ ] 评测页增加仓库选择，可切换到其他已登记仓库的题库

**验收：** 在带有自己题库的其他项目中启动 Console 并打开评测页，页面只列出该项目的题库。

---

### 决策二：题库里的"当前仓库"指哪个仓库

题库定义里可以用"当前仓库"来指代被评测的仓库。建议把它明确定义为**题库文件所在的仓库**：题库放在哪个仓库，"当前仓库"就是哪个仓库。

现在的做法是"从 Keda 的安装位置和当前目录向上找 `pyproject.toml`"。它在 Keda 仓库里碰巧正确，但在没有 `pyproject.toml` 的项目里会指向错误的目录，使评测找不到基线提交。改为按题库所在仓库解析后，结果与项目使用的语言无关，也与"题库和被评测代码同仓库"的使用方式一致。

如果这个判断错了，后果是：已有题库中"当前仓库"的含义发生变化。Keda 自带的 4 套题库文件本身就在 Keda 仓库里，所以在 Keda 仓库中评测的结果不变。

**请确认：** 是否同意题库里的"当前仓库"统一指题库文件所在的仓库？

**实现前选择：**
- [ ] **（推荐）"当前仓库"指题库文件所在的仓库**
- [ ] 保持现状（按向上查找 `pyproject.toml` 定位），本次只统一题库目录

**验收：** 在一个没有 `pyproject.toml` 的仓库里放入题库并执行不调用模型的校准，校准能读到该仓库的基线并完成。

---

### 自动门禁，不需要逐项人工审阅

- 两个入口调用同一个解析函数，不存在各自计算题库目录的代码。
- 后端四层依赖方向保持不变。
- 命令行的输出格式、退出码、按指定路径查看题库的用法保持不变；Console 评测页的界面代码不需要修改。
- 文档与随包的 `kedacode-operator` skill 同步说明题库目录规则。
- 自动化测试与真实入口验证（命令行、Console 页面）全部通过。

### 本次明确不涉及

- 不新增数据库表或字段，不修改已有评测 run 的记录。
- 不改变评测的执行、隔离、校准和判分逻辑。

---

## 3. Usage And Impact After Implementation

- **使用 Keda 管理其他项目的开发者**：进入自己的项目仓库，启动 Console，打开评测页；页面列出本项目的题库。题库文件按现有格式放在仓库根目录的 `tasks/evaluation-suites/` 下。
- **Keda 仓库的维护者**：在 Keda 仓库里打开评测页或执行 `kc eval` 命令，看到的内容与现在相同。
- **命令行调用方与 Agent**：`kc eval suites`、`kc eval show`、`kc eval calibrate`、`kc eval run` 的用法不变——不指定路径时按当前所在的仓库查找题库，指定路径时按指定路径所在的仓库查找。
- **题库维护者**：题库定义里的"当前仓库"现在确定指题库文件所在的仓库；不需要项目里有 `pyproject.toml`。

**对既有行为的影响**

- 在 Keda 仓库检出中的行为不变。
- 在其他仓库中：Console 评测页从"显示 Keda 自带题库"变为"显示该仓库自己的题库，没有则显示为空"。
- 已创建的评测 run 不受影响。

---

## 4. Requirement Shape

- **actor**：使用 Console 评测页的开发者；执行 `kc eval` 命令行评测的开发者与 Agent；编写题库的维护者。
- **trigger**：打开 Console 评测页并读取题库清单；创建评测 run；执行 `kc eval` 的题库查看、校准或实跑命令。
- **expected behavior**：题库目录一律解析为目标仓库根目录下的 `tasks/evaluation-suites/`；题库中的"当前仓库"指题库文件所在的仓库；目标仓库没有题库时不回落到其他仓库。
- **explicit scope boundary**：只改变"题库在哪个目录、当前仓库是哪个"的判定；不改变评测的执行、隔离、校准、判分，不增加新的评测能力或页面交互。

---

# Part B · 执行器层 (Build Layer)

## 5. Repository Context And Architecture Fit

### 现状与可复用锚点

- `src/backend/engines/model_evaluation/service.py`
  - `SUITE_SUBDIR = Path("tasks") / "evaluation-suites"`。
  - `suite_registry_root()`：无参数，返回 `resolve_project_root_path() / SUITE_SUBDIR`，即 **Keda 源码根**。`list_suites(registry=None)` 与 `load_suite(suite_id, registry=None)` 省略 `registry` 时都走它。
  - `load_suite` 与另一处解析函数在 `suite.repo_path == "."` 时替换为 `resolve_project_root_path()`。
- `src/backend/core/use_cases/model_benchmark/matrix.py`
  - `_repository_root(workdir)`：`git rev-parse --show-toplevel`，得到**目标仓库根**。
  - `list_benchmark_suites(workdir)`：`_repository_root(workdir) / service.SUITE_SUBDIR` 后调用 `service.list_suites(registry=...)`。
- `src/backend/api/routes/agent_runner_console_evaluation.py`：`list_evaluation_presets` 之前的清单路由调用 `list_suites()`，不传 `registry`，所以固定读 Keda 源码目录。创建 run 等接口同样不带仓库参数。
- `src/backend/infrastructure/config/settings_sources.py`：`resolve_project_root_path()` 返回 `_PROJECT_ROOT_PATH`，由 `_resolve_project_root_from_settings_path` 从设置文件位置、再从当前目录向上找 `pyproject.toml` 得到，找不到时回退到源码目录。它是 Keda 自身配置根的定位函数，不是"目标仓库"的定位函数。
- `src/backend/core/use_cases/model_benchmark/common.py`：`load_case` 通过 `service.load_suite(...)` 加载题库，存在传入 `registry=<产物目录>` 与不传两种调用。

### 应遵循的架构模式

- 题库目录的判定只有一处实现，放在 engines 层（`service.py` 或同包的 `workspace.py`），`core/use_cases/model_benchmark` 与 `api/routes` 都调用它。依赖方向 `api -> core -> engines -> infrastructure` 不变：engines 不反向导入 `core/use_cases/model_benchmark`。
- 仓库根目录的判定复用 matrix 中已有的做法（`git rev-parse --show-toplevel`），把它移到 engines 层作为共享实现，matrix 中的同名私有函数改为委托或删除。

### 前端影响

- **No frontend impact（无前端代码改动）**：评测页 `frontend-public/app/(app)/app/evaluations/page.tsx` 已通过 `fetchEvaluationSuites()` 调用题库清单接口并按返回内容渲染，清单来源变化后页面无需改动；前端类型 `frontend-public/lib/api/types.ts` 中的题库字段不变。页面呈现的结果变化（其他仓库里显示该仓库的题库或空状态）通过真实页面验证覆盖。

### 约束

- `src/backend/engines/model_evaluation/execution.py` 已 768 行、`service.py` 649 行、`matrix.py` 627 行、评测页 656 行；单文件非空行上限 1000 行，新增逻辑保持精简。
- 现有测试通过替换（monkeypatch）`evaluation_service.resolve_project_root_path` 来指定项目根（`tests/test_console_evaluation_api.py` 的 `harness`）；改动解析方式后需同步改为替换新的解析锚点，不能保留只为测试服务的旧路径。
- `tests/test_cli_eval.py` 以子进程方式运行安装后的 `kc eval`，工作目录刻意不在 Keda 源码仓库，可复用其 `tiny_evaluation_repo` 夹具。
- 改动 CLI 帮助文本或随包 skill 说明时，按 `docs/ai-standards/tooling.md` 的 CLI Surface And Packaged Skill Sync 执行。

### 相关 PRD

- `tasks/pending/` 现有 3 份 PRD（实时状态同步、数字员工分组协作、评测集说明与样本意义）与本题无重复、无先后依赖。其中"评测集说明与样本意义"已归档在 `tasks/archive/P2-FEAT-20261210-101600-eval-suite-rationale-and-inspection.md`，它定义了题库的说明字段与 `kc eval show`，本 PRD 在其基础上只改目录解析，不重复其工作。
- `tasks/archive/P1-FEAT-20261012-103909-multi-judge-agent-evaluation.md` 与 `tasks/archive/P1-FEAT-20261019-140531-m13-golden-eval-baseline.md` 是 Console 评测页与首批题库的来源，当时的"题库固定在 Keda 源码目录"是那两次交付的前提，本 PRD 有意识地替换该前提。

## 6. Recommendation

### Recommended Approach

在 engines 层提供"由工作目录得到题库目录"的唯一函数，两个入口都调用它；题库中的"当前仓库"解析为题库所在仓库的根目录。

1. **共享解析函数**：在 `src/backend/engines/model_evaluation/service.py` 增加一个接收工作目录的函数（例如 `suite_registry_root_for(workdir)`），内部先求仓库根目录，再拼接 `SUITE_SUBDIR`；不存在的目录只返回路径，不创建。`workspace.probe_base` 所在的 `workspace.py` 已有 Git 调用封装，仓库根目录的求取放在同包内复用。
2. **命令行改用共享函数**：`matrix.py` 的 `list_benchmark_suites` 改为调用共享函数，删除本地重复的仓库根目录计算。
3. **Console 改用共享函数**：`agent_runner_console_evaluation.py` 的题库清单接口及创建 run 等读取题库的路径，在调用 `list_suites` / `load_suite` 时传入按 Console 当前目录解析出的题库目录。`list_suites` / `load_suite` 的 `registry` 参数签名保持不变。
4. **"当前仓库"的解析**：`load_suite` 增加可选的仓库根参数；题库中 `repo_path == "."` 时解析为该仓库根。两处现有的 `resolve_project_root_path()` 替换点都改用它。`load_case` 从命令行产物目录加载题库时，显式传入 run 记录的来源仓库根。
5. **文档与 skill 同步**：更新 `docs/dev/evaluation.md`、`tasks/evaluation-suites/README.md`、`docs/dev/evaluation-ablation.md` 与随包 skill 中关于题库位置和"当前仓库"含义的描述。

为什么适合当前架构：题库目录的判定本来就有两份近似实现（engines 的固定目录、core 的按仓库计算），统一为 engines 的一处实现只是把已有做法收敛，不引入新层、新配置或新状态。

不引入的复杂度：不新增题库目录配置项、不新增"仓库选择"参数或页面交互、不修改 SQLite 结构、不迁移历史 run。

### ROI

改动集中在 3 个后端文件的目录计算与若干测试、文档，没有数据迁移；收益是 Console 评测页对被管理项目可用、两个入口口径一致，并消除非 Python 项目上"当前仓库"解析错误的问题。更重的方案（页面仓库切换、可配置题库目录）在当前没有对应需求，暂不做。

### Alternatives Considered

- **Console 接口增加可选的仓库参数并在页面提供仓库选择**：支持在一个 Console 里评多个仓库。需要新增页面交互与接口参数，且现有评测页没有仓库入口；本次不做，留待出现实际需求时另开 PRD。
- **题库目录改为可配置**：允许把题库放在任意路径。会把"题库与被评测代码同仓库"变为需要使用者维护的约定，并增加配置项；现有用法没有此需求。

### Proposed Solution Summary (实现机制)

题库目录由一个 engines 层函数根据工作目录计算（仓库根 + `tasks/evaluation-suites`）。工作目录的来源：命令行为 `--repo` 或当前目录（显式输入，沿用现状）；Console 为进程当前目录（系统推断，无新增输入）。该函数接入现有两个入口：命令行用例 `list_benchmark_suites` / `get_benchmark_suite`，以及 Console 的题库清单接口和创建 run 的用例。题库中的"当前仓库"由 `load_suite` 根据题库所在仓库根解析。系统状态与输出没有新增字段；可见变化仅是其他仓库中的评测页显示该仓库的题库。

## 7. Implementation Guide

This section is a living implementation guide based on current repository analysis. If implementation discovers additional affected files, hidden dependencies, edge cases, or a better path, update this PRD before proceeding.

### Core Logic

- **命令行**：`kc eval <子命令> [--repo <路径>]` → 工作目录（`--repo` 或当前目录）→ 共享函数得到 `<仓库根>/tasks/evaluation-suites` → `service.list_suites(registry=...)` 或 `service.load_suite(id, registry=..., 仓库根)`。
- **Console**：`GET /api/v1/agent-runner/console/evaluation/suites` 与 `POST .../runs` 等 → 以 Console 进程当前目录为工作目录调用共享函数 → `list_suites(registry=...)` / `load_suite(...)`。目录不存在时 `list_suites` 现有逻辑返回空列表。
- **"当前仓库"**：`load_suite` 中 `repo_path == "."` → 仓库根参数（题库所在仓库）；命令行从产物目录加载题库时使用 run 记录的来源仓库根。
- Console 评测 SQLite 账本的校准状态按题库内容摘要和每题基线 commit/tree 计算，解析出相同的仓库根后口径不变。

### Change Impact Tree

下列文件是起点而非穷举，实施时以 Drift Guard 的搜索结果为准。

```text
.
├── Engines
│   ├── src/backend/engines/model_evaluation/service.py
│   │   [修改]
│   │   【总结】新增按工作目录求题库目录的共享函数，并让题库中的"当前仓库"解析为题库所在仓库
│   │   ├── 新增接收工作目录的题库目录解析函数，复用同包的 Git 封装求仓库根
│   │   ├── list_suites / load_suite 省略 registry 时的默认值改为由调用方显式传入
│   │   └── repo_path == "." 的两处替换改用题库所在仓库根，移除对 resolve_project_root_path 的依赖
│   └── src/backend/engines/model_evaluation/workspace.py
│       [修改]
│       【总结】提供按工作目录求 Git 仓库根的共享封装
│
├── Core
│   ├── src/backend/core/use_cases/model_benchmark/matrix.py
│   │   [修改]
│   │   【总结】题库目录改用 engines 的共享解析函数，删除本地重复的仓库根计算
│   └── src/backend/core/use_cases/model_benchmark/common.py
│       [修改]
│       【总结】load_case 加载题库时显式传入 run 记录的来源仓库根
│
├── API
│   └── src/backend/api/routes/agent_runner_console_evaluation.py
│       [修改]
│       【总结】题库清单与创建 run 等读取题库的路径按 Console 所在仓库解析题库目录
│
├── Tests
│   ├── tests/test_console_evaluation_api.py
│   │   [修改]
│   │   【总结】夹具改为通过进程当前目录指定目标仓库，并覆盖其他仓库题库与无题库空列表两种情形
│   ├── tests/test_cli_eval.py
│   │   [修改]
│   │   【总结】补充在仓库子目录执行、以及无题库目录时报错的命令行用例
│   └── tests/test_model_evaluation_v2.py
│       [修改]
│       【总结】覆盖题库中"当前仓库"在无 pyproject.toml 的仓库里解析为该仓库根
│
└── Docs
    ├── docs/dev/evaluation.md
    │   [修改]
    │   【总结】说明 Console 评测页按所在仓库取题库，及"当前仓库"的含义
    ├── docs/dev/evaluation-ablation.md
    │   [修改]
    │   【总结】补充题库目录解析规则与命令行一致
    ├── tasks/evaluation-suites/README.md
    │   [修改]
    │   【总结】修正"repo_path: . 表示当前 Keda 检出根"的描述为题库所在仓库
    └── src/backend/engines/agent_runner/templates/skills/kedacode-operator/references/setup-and-config.md
        [修改]
        【总结】说明题库位于被评测仓库自身，其他项目需自备题库
```

### Risk Classification Register

| Change point | Tier | Decisive dimension / override | Intervention | Oracle / gate |
|---|---|---|---|---|
| engines 层共享题库目录解析函数 | R2 | 跨组件：命令行与 Console 两条读取路径共用；判定错误影响所有评测入口 | 执行器 + 强 oracle | rv-2、rv-3 |
| Console 评测页按所在仓库取题库 | R2 | 兼容性：其他仓库中页面显示内容变化（固定值 → 所在仓库）；产品默认行为取舍 | 人工确认（决策一） | rv-1 |
| 题库中"当前仓库"解析为题库所在仓库 | R2 | 兼容性：已有题库中"当前仓库"的含义变化；错误时找不到基线 | 人工确认（决策二） | rv-4 |
| 命令行改用共享函数、输出与退出码不变 | R1 | 局部：单入口内部实现替换，对外契约不变 | 执行器 + 失判别测试 | rv-3 |
| 文档与随包 skill 同步 | R0 | 仅文档 | 执行器 + 文档检查与 skill 同步测试 | 文档构建、`tests/test_kedacode_operator_skill.py` |

### Executor Drift Guard

| Check | Command | Expected Result | If It Fails, Inspect First |
|---|---|---|---|
| 仓库根计算只有一处实现 | `rg -n "show-toplevel" src/backend/core/use_cases/model_benchmark src/backend/engines/model_evaluation` | 仅 engines 层命中 | `matrix.py` 中残留的私有仓库根函数 |
| 评测模块不再用 Keda 配置根当目标仓库 | `rg -n "resolve_project_root_path" src/backend/engines/model_evaluation src/backend/core/use_cases/model_benchmark src/backend/api/routes/agent_runner_console_evaluation.py` | 无命中（或仅注释说明） | `service.py` 中 `repo_path == "."` 的替换点 |
| Console 路由显式传入题库目录 | `rg -n "list_suites\(|load_suite\(" src/backend` | 调用点均传入 `registry` 或位于共享函数内部 | `agent_runner_console_evaluation.py`、`common.py` |
| 测试替换的是新锚点 | `rg -n "resolve_project_root_path|suite_registry_root" tests/test_console_evaluation_api.py tests/test_model_evaluation_v2.py tests/test_eval_suite_inspection.py` | 不再替换 `resolve_project_root_path` 来指定目标仓库 | 测试 `harness` |
| 文档口径一致 | `rg -n "Keda 检出根|当前 Keda 检出|项目根目录" docs/dev/evaluation.md docs/dev/evaluation-ablation.md tasks/evaluation-suites/README.md src/backend/engines/model_evaluation/service.py` | 无"题库固定在 Keda 源码目录"的残留描述 | 各文档的题库目录段落 |

### Flow Or Architecture Diagram

```mermaid
flowchart TB
    subgraph before["改动前：两套口径"]
        B1["kc eval<br/>按 --repo 或当前目录求仓库根"] --> B2["<目标仓库>/tasks/evaluation-suites"]
        B3["Console 评测页<br/>不传目录"] --> B4["Keda 源码根/tasks/evaluation-suites"]
    end
    subgraph after["改动后：一条规则"]
        C1["kc eval<br/>--repo 或当前目录"]
        C2["Console 评测页<br/>进程当前目录"]
        C3["engines 共享函数<br/>工作目录 -> 仓库根 -> 题库目录"]
        C4["list_suites / load_suite<br/>registry = 目标仓库题库目录"]
        C5["题库中的当前仓库<br/>= 题库所在仓库根"]
        C1 --> C3
        C2 --> C3
        C3 --> C4
        C3 --> C5
    end
```

### ER Diagram

- `No data model changes in this PRD.`

### Realistic Validation Plan (Oracle 块)

```yaml
- id: rv-1
  behavior: "在带有自有题库的其他项目中启动 Console，评测页只列出该项目的题库"
  reviewer: human
  real_entry: "在临时 Git 仓库（含 tasks/evaluation-suites/<id>.yaml，不含 pyproject.toml）中启动 kc console，浏览器打开 /app/evaluations"
  expected: "题库下拉只出现该仓库定义的题库 ID，不出现 keda-history-v1 等 Keda 自带题库"
  mock_boundary: "Console 进程、题库清单接口与页面均为真实；不拦截 /console/evaluation/suites；无需模型登录，不创建 run"
  presentation: "tasks/evidence/<prd-stem>/rv-1-console-other-repo-suites.png（真实页面截图，标注验证层级）；自检：截图中的题库名称均为临时仓库定义的 ID"
  tier: R2
  test_layer: e2e
  required_for_acceptance: true
  critical_value_source: "GET /api/v1/agent-runner/console/evaluation/suites 的响应体，由页面下拉直接渲染"
  must_cross: "Console 进程当前目录 -> 共享解析函数 -> list_suites 解析 YAML -> 清单接口响应 -> 评测页下拉"
  forbidden_bypasses: "禁止拦截清单接口返回固定数据；禁止在 Keda 源码仓库内启动 Console 代替；禁止直接渲染组件预览"
  fresh_state_probe: "新开浏览器上下文重新加载 /app/evaluations，并另发一次清单接口请求，两者返回的题库 ID 集合一致"
  final_tree_evidence: "证据绑定验证时的 HEAD 与 tree；service.py、路由或页面相关代码改动后须重跑"
  negative_control: "not needed — 改动前该页面在临时仓库中列出的是 Keda 自带题库，断言比较的是具体题库 ID 与另一个具体值"

- id: rv-2
  behavior: "Console 题库清单接口按 Console 所在仓库返回题库，仓库没有题库目录时返回空列表"
  reviewer: verifier
  real_entry: "uv run python -c 调用真实 FastAPI 应用的 GET /api/v1/agent-runner/console/evaluation/suites，进程当前目录切换为临时 Git 仓库"
  expected: "有题库的临时仓库：返回该仓库定义的 suite_id；无 tasks/evaluation-suites 的临时仓库：suites 为空列表"
  mock_boundary: "路由、共享解析函数、YAML 解析为真实；仅把进程当前目录切换到临时仓库，不替换 service 内部函数"
  tier: R2
  test_layer: integration
  required_for_acceptance: true
  critical_value_source: "清单接口响应 JSON 的 suites[].suite_id"
  must_cross: "FastAPI 路由 -> 共享解析函数 -> list_suites -> 接口响应"
  forbidden_bypasses: "禁止直接调用 list_suites 代替接口请求；禁止 monkeypatch 解析函数返回固定目录"
  fresh_state_probe: "在另一个新建的临时仓库上重复请求，返回集合随仓库变化"
  final_tree_evidence: "绑定最终提交树；service.py 或路由改动后须重跑"

- id: rv-3
  behavior: "命令行在 Keda 仓库和指定路径下的题库清单与改动前一致"
  reviewer: verifier
  real_entry: "kc eval suites --json 与 kc eval suites --repo <path> --json"
  expected: "在 Keda 检出根与其子目录执行均列出 Keda 自带题库；--repo 指向其他仓库时列出该仓库题库；无题库目录时退出码非零且 stderr 提示未找到评测集目录"
  mock_boundary: "安装后的 kc 子进程与真实 Git 仓库；不调用模型"
  tier: R1
  test_layer: integration
  required_for_acceptance: true

- id: rv-4
  behavior: "题库中的当前仓库解析为题库所在仓库，与项目是否有 pyproject.toml 无关"
  reviewer: verifier
  real_entry: "kc eval calibrate --repo <tmp_repo> --suite <id> --output-dir <dir>"
  expected: "在没有 pyproject.toml、repo_path 为 \".\" 的临时仓库题库上，三次空补丁均有效失败、三次参考补丁均通过，退出码 0"
  mock_boundary: "真实 Git 仓库、真实校准执行器与判分；不调用模型"
  tier: R2
  test_layer: integration
  required_for_acceptance: true
  critical_value_source: "校准产物目录下 manifest.json 记录的每题基线 commit 与 tree"
  must_cross: "CLI 参数解析 -> load_suite 解析当前仓库 -> probe_base 读取该仓库基线 -> 校准执行 -> manifest 落盘"
  forbidden_bypasses: "禁止在题库里写绝对路径绕过当前仓库解析；禁止 monkeypatch 仓库根"
  fresh_state_probe: "独立进程读取 manifest.json，核对基线 commit 等于临时仓库中基线提交的 SHA"
  final_tree_evidence: "绑定最终提交树；service.py 的仓库解析改动后须重跑"
  negative_control: "not needed — 改动前该题库的当前仓库解析到 Keda 安装目录，基线提交不存在，校准失败；断言比较的是具体退出码与基线 SHA"
```

失败排查顺序：先确认执行命令时进程的当前目录或 `--repo` 所在的 Git 仓库根；再确认 `git rev-parse --show-toplevel` 在该目录的输出；最后确认 `list_suites` / `load_suite` 调用点传入的 `registry`。

### Low-Fidelity Prototype

- 无需原型图：本 PRD 不改变页面的布局、样式和交互，只改变题库清单的数据来源。验收状态不需要原型图与实现截图的配对。

### Interactive Prototype Change Log

- `No interactive prototype file changes in this PRD.`

### External Validation

- `No external validation required; repository evidence was sufficient.`

---

## 8. Delivery Dependencies

### Delivery Dependencies

- Depends on tasks/issues:
  - none
- Gate type: none
- Sequence: via-main
- Notes: 独立可交付；与 `tasks/pending/` 中现有 PRD 无先后依赖。

---

## 9. Acceptance Checklist

### 9.1 人读呈递区（Human Review Surface）

无主演示：本 PRD 不新增页面交互，唯一可见变化是评测页题库清单的来源，由下方截图呈递。

| # | 你要看什么 | 呈递物（交付时填实际路径） | 想自己复核？ |
|---|---|---|---|
| 1 | 在其他项目中打开评测页，只看到该项目的题库，没有 Keda 自带题库（rv-1） | `tasks/evidence/<prd-stem>/rv-1-console-other-repo-suites.png`（真实页面截图，本地文件不入库） | 打开截图，确认题库名称都是该项目自己的题库 ID，不含 `keda-history-v1` |

**以下项不需要你看**（`reviewer: verifier`）：rv-2（清单接口）、rv-3（命令行清单）、rv-4（题库中的当前仓库解析），以及后端 `just test` / `just lint`、文档构建。

### 9.2 Acceptance Evidence Package（机器证据 · verifier 入口，人默认跳过）

1. **人审项的 oracle 证据**：rv-1 的真实页面截图与清单接口响应记录于 `tasks/evidence/<prd-stem>/`。
2. **R2 项结果**：rv-2、rv-4 的命令、输出与关键值来源分别记录在对应证据文件中。
3. **R1 与 R0 门禁结果**：rv-3 命令行回归、`just test`、`just lint`、文档构建与 skill 同步测试结果。

### Human-Confirmed (来自 Part A 风险地图)

- [ ] 决策一已确认：Console 评测页按 Console 所在仓库取题库，本次不增加仓库切换入口
- [ ] 决策二已确认：题库中的"当前仓库"指题库文件所在的仓库
- [ ] §9.1 呈递区截图已亲眼看过，确认在其他项目中评测页只显示该项目的题库

### Architecture Acceptance

- [ ] 两个入口（命令行、Console）通过同一个 engines 层函数解析题库目录；`rg -n "show-toplevel" src/backend/core/use_cases/model_benchmark` 无命中
- [ ] `rg -n "resolve_project_root_path" src/backend/engines/model_evaluation src/backend/core/use_cases/model_benchmark src/backend/api/routes/agent_runner_console_evaluation.py` 无命中
- [ ] `uv run python hooks/shared/check_architecture.py` 退出码 0
- [ ] 不新增数据库表或字段；`alembic/versions/` 无新增 migration

### Behavior Acceptance

- [ ] Console 题库清单接口在带自有题库的其他仓库中返回该仓库的题库，在无题库目录的仓库中返回空列表（rv-2）
- [ ] 命令行在 Keda 检出根、其子目录、`--repo` 指定仓库下的题库清单与改动前一致；无题库目录时退出码非零且提示未找到评测集目录（rv-3）
- [ ] 题库中 `repo_path: "."` 在没有 `pyproject.toml` 的仓库里解析为该仓库根，校准可读到该仓库基线（rv-4）
- [ ] 已创建的评测 run 记录不被修改

### Frontend Acceptance

- [ ] 评测页 `frontend-public/app/(app)/app/evaluations/page.tsx` 与 `frontend-public/lib/api/types.ts` 无需改动；现有评测页 e2e 用例 `tests/playwright-e2e/tests/workflows/console-evaluations.no-auth.spec.ts` 通过

### Documentation Acceptance

- [ ] `docs/dev/evaluation.md`、`docs/dev/evaluation-ablation.md`、`tasks/evaluation-suites/README.md` 已说明题库目录规则与"当前仓库"的含义，不再描述为固定在 Keda 源码目录
- [ ] 随包 `kedacode-operator` skill 的 `references/setup-and-config.md` 已同步，`tests/test_kedacode_operator_skill.py` 通过

### Validation Acceptance

- [ ] 真实入口验证 rv-1 已执行：在其他项目的 Console 评测页截图，只显示该项目的题库；清单接口响应中的题库 ID 与截图一致（证据文件见 §9.1）
- [ ] 真实入口验证 rv-4 已执行：在没有 `pyproject.toml` 的临时仓库上校准通过，`manifest.json` 的基线 commit 等于该仓库基线提交 SHA
- [ ] `just test` 通过；命令行子进程用例 `tests/test_cli_eval.py` 通过
- [ ] `just lint` 通过

### Delivery Readiness

- [ ] 推荐方案已完整实现，无临时兼容层或推迟的必需工作
- [ ] PR 的证据呈递已包含 §9.1 的内容（截图与清单核对结果）

---

## 10. Functional Requirements

- FR-1: 提供唯一的题库目录解析规则：给定工作目录，先求其所在的 Git 仓库根目录，题库目录为仓库根下的 `tasks/evaluation-suites/`；命令行评测与 Console 评测页都调用同一个实现，不允许各自计算题库目录。
- FR-2: Console 评测页读取题库清单和创建评测 run 时，以 Console 进程当前目录所在仓库为目标仓库，不再固定读取 Keda 源码根下的题库目录。
- FR-3: 题库定义中 `repo_path: "."`（当前仓库）解析为题库文件所在仓库的根目录，不再按向上查找 `pyproject.toml` 定位；题库显式写绝对路径的行为不变。
- FR-4: 命令行 `kc eval` 的 `--repo` 语义（未指定时取当前目录，可位于仓库的任意子目录）、输出格式和退出码保持不变；在 Keda 仓库检出中，命令行与 Console 评测页列出的题库与改动前一致。
- FR-5: 目标仓库不存在 `tasks/evaluation-suites/` 时，Console 题库清单返回空列表，命令行返回非零退出码并提示未找到评测集目录及路径；两种情况都不得读取 Keda 源码目录或其他仓库下的题库。
- FR-6: 同步更新 `docs/dev/evaluation.md`、`docs/dev/evaluation-ablation.md`、`tasks/evaluation-suites/README.md` 与随包 `kedacode-operator` skill 中的题库目录说明。

---

## 11. Non-Goals

- 不为 `kc eval` 增加评审打分或人工授权外发流程，不为 Console 评测页增加三组对照实验入口。
- 不修改 `kc eval` 在未指定 `--suite` 时默认题库 ID 的行为。
- 不新增题库目录配置项、仓库选择参数或页面仓库切换入口。
- 不修改评测的执行、候选快照隔离、校准和判分逻辑。
- 不修改或迁移已创建的评测 run 记录，不新增数据库表或 migration。

---

## 12. Risks And Follow-Ups

- Console 的评测 run 账本是否按仓库区分未在本次核对范围内；执行器需在实施时确认，并在不同仓库的 Console 之间不会混显 run 时记录结论。若发现会混显，另开 PRD 处理，不在本次扩大范围。
- 在 Console 进程当前目录不属于任何 Git 仓库的罕见情况下，评测页显示空题库列表，命令行提示不是 Git 工作区；这与现有命令行的报错一致。
- 若执行 `kc console` 时工作目录不是仓库根目录，本次按其所在的仓库根解析，结果与在仓库根执行一致。

---

## 13. Decision Log

| # | 决策问题 | 选择 | 放弃的方案 | 理由 |
|---|---|---|---|---|
| D-01 | 题库目录解析放在哪一层 | engines 层提供唯一的解析函数，命令行与 Console 调用 | 保留 engines 固定目录与 core 按仓库计算两套实现 | 两条读取路径已有近似实现，收敛到一处即可消除口径差异，且符合依赖方向 |
| D-02 | Console 评测页为哪个仓库服务 | Console 所在仓库（进程当前目录所在的仓库） | 页面增加仓库选择 | 与命令行默认行为一致，页面无需新增交互，当前没有跨仓库评测的需求 |
| D-03 | 题库中"当前仓库"的含义 | 题库文件所在的仓库 | 保持按向上查找 `pyproject.toml` 定位 | 非 Python 项目没有 `pyproject.toml`，现有做法会把当前仓库解析到 Keda 安装目录 |
| D-04 | 目标仓库没有题库目录时的行为 | 报错或空列表，不回落到其他仓库 | 回落到 Keda 自带题库 | 回落会让页面显示与目标仓库基线无关的题库，产生无法解释的评测结果 |
| D-05 | 是否让题库目录可配置 | 不做，固定为仓库根下的 `tasks/evaluation-suites/` | 新增题库目录配置项 | 当前没有此需求，固定位置让题库与被评测代码保持同仓库 |

### Final Reconciliation

待交付时填写。

- Interpretation: pending
- Public behavior and contracts: pending
- Related PRD status: pending
- Requirements and risks: pending
- Reconciled differences:
  - none
