# Testing Standards

## 自动验证与人工介入的边界 {#testing-human-intervention-boundary}

自动验证与自动修复应在请求人工审阅前完成。Agent 应主动完成适用的测试、证据收集、独立验证与 CI；需要人工决定时，呈递已有结果、具体阻塞及最小决策项。

人工明确接受、合并、关闭或接管任务后，按人工决定完成收尾；不得仅因历史验证失败、旧状态标签或证据清单未补齐而重新启动自动验证。人工作出的收尾决定优先于默认的验证重试与补验流程。自动阶段未完成的验证应如实保留为历史记录，不伪造通过结论，也不把它重新变成人工决定后的阻塞。

只有出现新改动、具体缺陷或用户明确要求时，才启动与其相关的验证。普通询问、进度查看或讨论不等于人工接受或接管；人工介入前仍应完成自动闭环。人工明确接管后，依照其指令协作，不擅自恢复自动验证循环。

## Validation Is Mandatory

完成实现前，必须运行与改动范围相匹配的验证。

优先策略：

- 小改动跑最相关的 targeted tests
- 文档或规范改动至少跑一致性检查和 `mkdocs build`
- 后端行为变更跑对应的 `pytest`
- 会改变 API、CLI、前端流程、后台任务、持久化、启动或部署行为时，补充最高可行保真度的真实入口验证

## Realistic Validation

测试分层应覆盖“逻辑正确”和“真实入口可用”两件事。

常见层级：

- unit：验证纯逻辑、边界条件和错误分支
- integration：验证模块组合、存储适配、配置解析和跨层契约
- real entry：通过项目实际入口验证行为，例如 HTTP API、CLI、应用启动、worker job、migration、service composition root
- user flow：通过 Playwright 或等价端到端流程验证用户可见行为
- sandbox/live：仅在外部服务行为无法用本地替身证明时使用，且必须显式 opt-in

规则：

- 不要求所有变更都上 live 外部服务，但必须说明最高可行保真度是什么。
- mock 可以用于慢速、昂贵或不稳定依赖；关键边界本身需要尽量保持真实，例如路由、配置加载、序列化、数据库迁移或启动装配。
- 需要凭据、沙箱账号或外部服务时，验证命令必须用环境变量显式开启，并记录无凭据时仍需通过的 fallback 验证。
- **跨人/跨机自包含**：必选的 `rv-*` 验收项必须面向任何协作者和 runner 机器都能自包含复现的受控仓库、本地夹具或公开目标；发起人私有仓库或仅个人环境可访问的原始故障现场（如某个外部私有 Issue）只能写入问题背景或作为可选的人工/发起人补充复核项，不得作为阻断自动交付的必选前提。
- PRD 或 planning 任务必须写明真实入口、mock 边界、数据/环境需求、命令或人工沙箱流程，以及该验证是否阻塞验收。

## Test Double Boundaries

替身（fake server、stub、注入的 completion callable）可以替掉慢、贵或不稳定的依赖，但**不得替一个不受我们控制的外部系统凭空断言它的输出形状**。

区分两种替身：

- **替传输**：替掉网络、时延、计费和不确定性，数据形状仍由我们这侧的契约决定。合法。
- **发明契约**：替身手写出一份"外部系统应该长这样"的响应，而没有任何东西验证过生产代码真的能引出这个形状。这不是测试，是把假设固化成了绿灯。

规则：

1. 替身产出的数据若本应由外部系统（LLM、第三方 API、硬件）生成，则必须另有一道检查把**生产侧的指令或 schema**与**消费侧的解码器**绑在一起。这道检查的词汇表要从解码器常量派生，不要重抄一份——两份手写描述迟早漂移，那正是事故的形状。
2. 替身不得是某段生产代码的唯一执行者。只有替身路径会绕开的代码（提示词构造、schema 生成、请求组装）必须有自己的用例。
3. 缺凭据、缺配置或缺外部服务时，**停下来报告并交人补齐**，不得用替身顶上去再宣称完成了真实入口验证。此时正确的结论是"未验证 + 阻塞原因"，而不是"通过"。
4. 依赖"环境恰好没有某项配置"的跳过守卫等同于没有守卫。守卫里的环境变量名必须与配置层真实读取的名字一致；更好的做法是在用例内用 `monkeypatch` 显式构造出该状态，让用例在任何机器上都真的运行。

> 例如，fake server 返回了解码器需要的键名，但生产提示词从未声明这些键名；若所有用例又都注入 completion 替身，测试就可能长期全绿而真实 LLM 路径不可用。应覆盖生产请求构造与消费契约的衔接。

## Frontend Visual Validation Fidelity

前端截图或录屏必须标注验证层级。不得把组件预览、临时路由或手工注入状态称为真实入口验证。

验证层级：

- `component preview`：直接渲染组件、使用 Storybook、创建临时预览路由，或手工注入 props/state
- `production composition`：使用生产中的 Dialog、Portal、Provider、布局容器和响应式约束，但允许替换后端数据
- `real user flow`：从项目真实页面入口操作，通过真实路由和交互到达目标状态
- `live integration`：真实用户流程连接真实后端及必要外部服务

规则：

1. 前端视觉改动至少验证到 `production composition`。涉及弹窗、浮层、Portal、父级布局、滚动容器或响应式约束时，单独的 `component preview` 不得作为验收证据。
2. 改动用户流程、请求结果状态或跨组件交互时，应优先通过 Playwright 或等价方式从真实页面入口到达目标状态。无法完成时，必须记录阻塞条件、实际验证层级和未覆盖风险。
3. 后端依赖可以 mock，但与目标改动相关的生产布局边界不得 mock，包括实际父容器、Dialog/Portal、Provider、主题、字体、视口和响应式断点。
4. 临时预览页只能用于开发诊断，不得单独证明真实入口可用，且必须在交付前删除。
5. 视觉证据必须记录验证层级、进入目标状态的操作路径、mock 或手工注入边界、浏览器、视口、主题，以及截图对应的具体断言。
6. 未执行真实用户流程时，结论必须写成“组件预览通过”或“生产组合验证通过”，不得写“真实验证通过”“完整流程通过”或“E2E 通过”。
7. 涉及响应式布局或可变内容长度时，必须覆盖与风险对应的代表性边界，例如窄视口、长文本、多行内容或滚动状态。
8. 生成截图本身不等于视觉验收通过。Agent 必须检查最终渲染结果，并说明证据如何证明目标问题已经解决。

## Python Test Workflow

需要本地验证的普通代码交付或提交场景，Agent 默认可以直接运行 `just test`，无需先询问用户。
本机 `just test` 运行 lint 和项目快速档。通过 `JUST_LOCAL_TEST_MODULE=scripts.shared.testing.local_core`
选择 `tests/core_set.txt` 中的核心文件及工作区新增或修改的 `tests/**/test_*.py`，包含暂存、
未暂存和未跟踪的测试，排除已删除文件。只改源码、配置或文档时仍跑核心文件。差异读取失败、
核心清单缺失或无效时终止。通过标记绑定实际清单摘要，防止复用旧选集的结果。

快速档可能漏掉间接影响。涉及共享模块或子进程时按需运行专项验证，`just test-changed` 可在本地
按 AST 展开影响范围。PR 和主干推送继续完整执行 AST 增量计划，未知影响及按需 Nightly 跑全量。

这项默认许可只覆盖 `just test` 本地档。`just test all` 是显式的本地全量诊断命令，
仅在用户要求或排查本地/全量测试问题时运行，不作为常规交付的本地门槛。它运行 `tests/`
中所有标记的测试；CI 使用自己的完整套件命令与 marker 策略，两者范围可能不同。
CI 的 `ci.yml` 与手动触发的归档 workflow `cd.yml` 都会运行测试，因而应在测试前安装同一版本的 `just`：
部分 guard test 会启动真实 Justfile recipe，仅有 Python 依赖的 runner 环境无法运行这些用例。

`just test` 的项目快速档与 `just test-changed` 的 AST 增量档都使用 `--no-testmon`。当前的 `-m` 过滤已让
testmon 停止选测，关闭额外采集不会改变标记范围。直接运行 `uv run pytest` 仍使用项目默认配置。

AST 对类型导入的处理仅限于模块顶层连续导入区明确从 `typing` 导入 `TYPE_CHECKING` 后，忽略紧接的
`if TYPE_CHECKING:` 正分支里的直接导入。保留 `else`、延迟导入与绑定不明的路径。
变更源码无法映射时，`just test-changed` 会返回 2，远程 CI 回退全量。本地 `just test` 仍跑快速档。

### 迭代时的快速回归

`just test-core` 使用与本地 `just test` 相同的名单和标记过滤，跳过 lint，不写提交标记。

优先使用仓库现有命令：

- `just test`（本地 lint 和快速档）
- `just test-changed`（只跑工作区改动关联的 AST 增量测试，不写提交标记）
- `uv run pytest ...`

需要本地全量诊断时才使用：

- `just test all`

验证架构和规范时，也常用：

- `uv run python hooks/shared/check_architecture.py`
- `uv run python hooks/shared/check_guidelines_consistency.py`
- `uv run mkdocs build`

### 原型静态资源选测

`docs/prototypes/` 直属 HTML 和 `prototype-registry.js` 仅免 Python 测试。
以下文件改动选中 `tests/guards/shared/test_prototype_assets.py`，与其他路径的测试取并集。

- 公共资源 `assets/prototype.js`、`assets/prototype.css` 和 `assets/prototype-*.js`、`assets/prototype-*.css`。
- 一级原型目录的 `index.html`，以及有此入口时同目录及其 `assets/` 直属的 JS、CSS。

守卫检查页面中相对引用的本地脚本和样式表是否存在、资源是否非空。它不执行脚本，不替代交互验收。
未覆盖的 JSX、构建脚本、资源删除和其他未知路径仍回退全量。混合改动不因包含原型而免测。

### 动态依赖与专项测试

根目录 `.gitignore` 的变更交给守卫测试，`tasks/evidence/<任务>/evidence.json` 关联证据守卫。
仅处理现存普通文件，其他未知 JSON 和未覆盖的删除仍回退全量。

项目可以在 `tests/ci-test-map.json` 中按组列出 `paths` 和 `tests` 两个非空数组。
两者都使用仓库相对完整路径，不接受通配匹配。示例为
`[{"paths":["src/forms/schema.json"],"tests":["tests/test_forms.py"]}]`。
所有命中组与 AST 关联测试取并集。修改映射本身、映射损坏、命中组缺少测试、
全局配置变化或存在未知影响时执行全量。新增脚本和资源需单独登记，不能直接豁免整个目录。

项目映射覆盖 Codex 输出协议、提交工作流模板、目标回放辅助脚本和标记兼容基线。
运行时配置和未接入自动化浏览器回归的原型保留原有回退。共享模型继续沿完整静态依赖图选测。

### CI：PR 与 main 常规推送纯增量及按需 Nightly

PR 与 `main` 常规推送共用 `scripts/shared/testing/test_tiers.py` 的 AST 反向依赖纯增量内核，
不再每次改动都跑全量；静态 import 难以捕捉的动态回归由每日按需 Nightly 全量统一兜底（窗口 ≤ 24h）：

- `Choose test tier` 步骤调用 `scripts/shared/testing/test_tiers.py ci-plan`，PR 以
  `HEAD^1`（合并提交第一父提交）、`main` push 以 `before` 为基线收集改动，输出 `mode=incremental|skip|full`
  与选中测试文件清单，并写入 `$GITHUB_STEP_SUMMARY`。
- `mode == 'incremental'`：`Run incremental test suite` 读取清单数组，单次执行
  `uv run pytest "${selected_tests[@]}" -v --no-testmon -m "not slow and not real_api and not redis"`。
- `mode == 'skip'`：纯文档/图片、仅修改根目录 `mkdocs.yml` 已有顶层 `nav` 列表、或纯前端 PR 跳过 Python
  测试步骤，仍运行 lint / pre-commit、MkDocs 严格构建、发布包冒烟与前端构建/浏览器回归。
  CI 通过 `TEST_TIERS_FRONTEND_PATTERNS` 声明前端专项范围（`frontend-public/{app,components,hooks,lib}/` 的 TS/TSX/CSS、
  `tests/playwright-e2e/tests/smoke/` 免登录 spec 及 Issue 559 的两个 CJS 脚本）。
- `mode == 'full'`：全局 Python 运行时配置（`tests/conftest.py`、`pyproject.toml`、`uv.lock`、`.pre-commit-config.yaml`）、
  基线缺失/补拉失败、变更文件语法错误或无映射源码回退到 `Run full test suite` 执行常规全量。
- **按需 Nightly 与手动全量**：`.github/workflows/ci.yml` 声明 `schedule`（`0 19 * * *` UTC，北京时间次日 03:00）
  与 `workflow_dispatch.inputs.run_full_suite`（默认 `true`），concurrency group 包含 `github.event_name`。
  `nightly-precheck` job 调用 `test_tiers.py nightly-check` 比较当前 `main` `HEAD` 与最近一次成功 Nightly 的
  `head_sha`：相同则跳过下游重 job，不同/无历史/API 失败则执行全量。
- `main` 推送、按需 Nightly 或手动 `workflow_dispatch` 失败时，`report-main-failure`（`always() && failure()`）
  自动创建或追加「main CI 失败」Issue。看到它就修复或 revert 引入问题的 PR，不要在红的 main 上继续叠改动。

### CI 测试统计

在 `Validate Template` 的运行摘要中，计划内全量与未知影响回退分开展示。增量和全量都用
pytest 的 JUnit 报告记录实际用例数（含跳过）和测试耗时。增量另列选中文件数与用例数占
主干全量的比例。该比例仅描述测试规模，判断提速时应对照同一提交的两次运行，分别查看
pytest 步骤和整个工作流的耗时。

仅当 `main` 推送或 Nightly 的全量校验任务成功时才保存用例数基线。增量只读基线，
首次运行或缓存不可用时仍展示本次结果。统计失败不阻断 CI，pytest 失败仍会使任务失败。
本项目不启用模板的墙钟预算门禁。

## 验证失败后的修复顺序

先定位失败的具体命令、用例或检查、第一条可操作错误与受影响文件；包装命令只给摘要时，查看底层检查输出。用证据区分环境/准备失败、既有失败与本次回归，不能仅凭“看起来无关”认定既有失败。必要时在隔离工作树安全复现基线，不重置当前工作树。

先用最小相关检查复现，修复根因并跑受影响检查，再执行现有最终验证门禁。局部错误不要求从头重做实现。分类用于确定修复范围，不豁免失败，不跳过、缓存或弱化所需检查，不伪造通过标记；无法完成的检查保留为明确阻塞。

审查应先完整收集可操作 findings、合并重复根因，再集中修复。后续审查聚焦修复差异、已有 findings 与受影响边界，也要核对新增回归及最终代码树所需的验证和独立证据，不能沿用不同代码树的旧结论。

## Guard Tests

`tests/guards/` 下的测试是**守卫测试**：它们断言仓库自身的约定、hook 行为、
构建脚本契约和公共 API 契约没被破坏，而不是验证业务功能逻辑。业务功能测试
放在 `tests/` 根目录或 `tests/backend/`。

### 失败时如何处理

**守卫测试失败，修复触发它的源代码、配置或脚本，不要修改守卫测试本身来让
测试通过。** 改测试让失败消失等于拆掉规则本身——失败本来就是在告诉你有人
破坏了约定。例如 `test_alembic_migration_naming.py` 失败，说明某个迁移文件
名违反了命名约定，正确做法是改那个迁移文件名，而不是放宽测试断言。

仅当**约定本身需要变更**时才修改守卫测试，且必须同步更新对应的约定文档。

### 为什么单独成目录

守卫测试和业务测试混在一起时，AI 编码代理无法区分二者：它的默认目标是"让
测试通过"，而改测试是最短路径。集中到 `tests/guards/` 并在每个文件头标注
guard test，是为了让代理第一眼识别"这是规则本身，不是被规则约束的对象"。
每个守卫测试的 module docstring 都以"守护 X 的守卫测试（guard test）"开头，
并指向本节。守卫测试清单见 `tests/guards/README.md`。

### 提交保护

修改 `tests/guards/**` 会触发 pre-commit hook `check-guard-test-modification`：
默认拒绝提交，提示确认这是有意的规则更新。确认后设置环境变量再提交：

```bash
GUARD_UPDATE_ACK=1 git commit ...
```

AI 代理默认不会设置该变量，因此会被 hook 拦下——这是"指令被忽略"时的最后一
道硬门禁。

## Playwright Boundary

`tests/playwright-e2e/` 是**独立的 TypeScript/Node.js 包**。

规则：

- 包管理器使用 `npm`
- 不要对该目录强加 Python SSA 命名规则
- 先看 `tests/playwright-e2e/README.md` 和 `docs/guides/e2e.md` 的适配说明

### 模板同步边界

E2E 基础设施（runner、配置、共享 support/fixtures/page-objects/scripts、README）是上游模板维护的共享层，`just sync-template` 会自动提示同步。项目特定的测试用例放在 `tests/playwright-e2e/tests/`，默认被 `config.toml` 的 `project_skip_paths` 排除，不会被模板覆盖。运行时产物（`.auth/`、`node_modules/`、`playwright-report/`、`test-results/`、`.env.e2e.local`）永远不会出现在同步列表中。

### E2E 数据清理

E2E 可能复用开发服务及其数据库，`just e2e` 结束时只停服务、**不清数据**。用例自己创建的持久化数据（测试任务、用户、上传的文件、授权记录等）必须由用例自己清理，否则每跑一轮就在共享库里多一批测试数据，直接出现在公开列表和管理后台里。

- 优先在 `afterEach` / fixture teardown 里清理，保证用例失败时也会执行；复用 `support/cleanup.ts` 的 `CleanupRegistry`，按创建的逆序执行。
- 优先走产品自带的删除入口（如带同源头的认证写接口或管理端删除）。逻辑删除能让数据从用户可见的列表消失就够用；不要为了清理在 E2E 里直连数据库。
- 一次性数据用带时间戳或随机后缀的标识命名，便于事后按前缀定位和手动清理。
- 确实无法清理的数据（产品无删除入口、物理删除需要直连库等），在用例文件头注释写明会留下什么、以及如何手动清理。
- 自己写流程、不走 `session.fixture.ts` 的用例同样适用：fixture 自带清理，手写流程要自己接。

本节是规范，不是校验器：不新增检查前后行数的守卫。发现残留时，先判断是用例漏了清理，还是产品缺少删除入口，再决定补用例还是另开任务。

### AI Agent 常用命令

`just e2e` 是单命令入口，会自动启停 `backend + admin 前端 + public 前端`。服务已在运行时直接复用，跑完自动 `just down` 清理。

```bash
# 首次运行先安装依赖
just e2e-install

# 最稳妥：无需登录的测试，一行跑通
just e2e no-auth

# 跑单个文件 / 目录
just e2e tests/smoke/public-home.no-auth.spec.ts
just e2e tests/smoke

# 有头模式（弹出浏览器），--headed 可放在任意位置
just e2e tests/smoke/public-home.no-auth.spec.ts --headed
just e2e --headed tests/smoke/public-home.no-auth.spec.ts

# 全量测试（需要凭据，见下文）
just e2e

# smoke 测试
just e2e smoke

# 查看 HTML 报告
just e2e-report
```

### 凭据

`no-auth` 测试不需要凭据。

涉及登录的测试（`smoke` / `chromium` / `admin` project）默认从项目根目录 `.env.local` 读取种子凭据，后端启动时会自动创建对应用户：

```bash
# public 用户
APP_BOOTSTRAP_EMAIL=user@example.com
APP_BOOTSTRAP_PASSWORD=user123

# admin 用户
AUTH_ADMIN_BOOTSTRAP_USERNAME=admin
AUTH_ADMIN_BOOTSTRAP_PASSWORD=admin
```

如需覆盖，可在 `tests/playwright-e2e/.env.e2e.local` 中设置：

```bash
PLAYWRIGHT_IDENTIFIER=<public 邮箱>
PLAYWRIGHT_PASSWORD=<密码>
PLAYWRIGHT_ADMIN_IDENTIFIER=<admin 用户名>
PLAYWRIGHT_ADMIN_PASSWORD=<密码>
```

`.env.e2e.local` 优先级高于 `.env.local`。缺少凭据时，相关 setup 会失败，此时应改跑 `just e2e no-auth` 或先配置凭据。

### 测试结果

`just e2e` 会把视频、截图、trace、junit.xml 写入按运行时间戳命名的目录：

```text
tests/playwright-e2e/test-results/2026-07-02T11-31-08/
```

HTML 报告仍固定在 `tests/playwright-e2e/playwright-report/`，可用 `just e2e-report` 打开。

`just test`（local 档）会先读 `.last_tested_commit` 与 `.last_linted_commit` 两个本地通过标记：test 标记同时校验前三行（分支、HEAD、有效 test tree）与第 4 行选集策略版本（基础版本 `ast-incremental-v3`，项目快速档另绑定模块名和清单摘要），命中时直接跳过 pytest；lint 标记命中时跳过 lint 前置。当 `just test` 真正运行测试并通过（或明确免测且 lint 通过）后，会同时刷新 test（含第 4 行策略版本与第 5 行运行模式 `incremental`/`skip`/`guards-fallback`/`full`/`real`）与 full lint 标记。本地调用默认使用 `pytest -q` 以压低启动/格式化开销，CI 环境（`CI` 非空）下回退到 `-v` 以保留每条用例的结果输出。CI 环境同时禁用这两条快路径，避免跨 job/host 的 flag 文件泄漏掩盖回归。提交门禁仍会检查 `just test` 标记。

交付前建议：

- 日常迭代先跑 `just lint`，确认 staged 变更与真实 pre-commit hook 一致。
- 涉及复用边界、架构、AI 规范入口或重复风险时补跑 `just lint --reuse`。
- 普通本地交付运行 `just test` 和相关专项验证。文档受影响时运行 `uv run mkdocs build --strict`。PRD 归档、合并前或明确需要完整仓库检查时运行 `just lint --repo`。

## AI 实现后的验证证据

使用 `just ai implement` 实现 PRD 时，Agent 必须生成可审查的证据包，而不是直接勾选 Acceptance Checklist。验证确实受阻时不得伪造证据或验收：只能以 `⏸️ 验证阻塞` 保留未勾执行侧条目，并在 Final Reconciliation 记录 `Validation blocker` 与 `Validation follow-up` 后归档；这不等于待人工验收，后续仍须补验证并回到正常门禁。

> **证据留存策略**：`tasks/evidence/` 的 Markdown 报告（`*.verification-plan.md`、`*.evidence-report.md`、`*.verifier-report.md`）可以进入代码变更；`evidence.json` manifest 保持本地可读，由证据发布流程单独上传；原始证据产物（截图、录屏、命令输出、大日志、脚本）不进代码 diff，避免二进制膨胀与密钥泄漏永久化。verifier 与 `check_prd_evidence.sh` 在实现期仍针对本地文件运行。**本地 `just ai implement` 流与 kc daemon 的 Issue→PR 流使用同一约定**：daemon 流同样写入 `tasks/evidence/<prd-stem>/`（无 PRD 的 Issue 兜底 `tasks/evidence/issue-<N>/`），三份 `.md` 报告随 PR 进版本库，其余证据文件额外发布到 PR 评论与 orphan 证据分支，见 `docs/guides/agent-runner.md`。显式配置 `validation.evidence_dir = ".iar/evidence"` 的 legacy 仓库保持整目录排除的旧行为。

流程：

1. **生成验证计划**：executor 在 `tasks/evidence/<prd-basename>/<prd-basename>.verification-plan.md` 中列出每条验收项对应的可执行验证命令或 e2e 用例。
2. **收集证据**：executor 执行验证命令，把命令输出、测试日志、截图、录屏按 `rv-id` 命名保存到 `tasks/evidence/<prd-basename>/`。
3. **写证据报告**：executor 在 `<prd-basename>.evidence-report.md` 中解释每条证据对应哪个验收项、证据显示了什么、为什么能证明验收项成立。
4. **独立 verifier 审查**：`just ai implement` 自动启动一个 verifier Agent，默认使用与 executor 不同的 AI 工具；verifier 只读审查证据与 PRD 验收项的匹配度，输出 `<prd-basename>.verifier-report.md`，结论为 `PASS` 或 `REJECT`。
5. **循环**：verifier 输出 `REJECT` 时，executor 必须修复问题并重新收集证据，再次进入 verifier 审查。
6. **前端强制视觉证据**：如果 PRD 涉及 `frontend-admin/` 或 `frontend-public/` 改动，证据目录必须包含至少一个 `.png`、`.jpg` 或 `.webm` 文件。
7. **图必须就地嵌进报告**：证据目录里的每张静态图（`.png` / `.jpg`）都必须在 `<prd-basename>.evidence-report.md` 里用 `![<说明>](<相对路径>)` 嵌入——报告与图片同目录，本地 Markdown 预览直接渲染。图片被 `.gitignore` 排除、在 GitHub 上是坏图，所以嵌图旁要标注「本地图片」并附 `open "<绝对路径>"`；标注与命令是嵌图的补充，不是替代品。只写一行 `open` 命令、让人粘完命令才看得见截图，不算呈递。录屏无法内联渲染，免嵌图。
8. **最终校验**：verifier 通过后，`just ai implement` 运行 `scripts/shared/just/check_prd_evidence.sh`，确认静态图都已就地嵌入、且前端视觉证据存在，缺任一项都阻止流程结束。
9. **工具不可用**：verifier 默认工具不可用时，降级到与 executor 相同工具；相同工具也不可用时，流程暂停并提示人工，不自动回退到 executor 自检。

### 证据链完整性

可执行 oracle 除了 `real_entry` 与预期结果，还必须记录关键值来源、必须穿过的真实边界、禁止的旁路、fresh-state 独立观察，以及证据对应的最终代码树。具体要求：

- UI 显示或复制的 URL、token、ID、命令、载荷必须从 UI 原样提取并用于后续动作，禁止重构等价值或硬编码替代路径。
- 写 API 返回成功后，必须用新的 browser/request/process/DB session 经消费者入口读取，证明事务提交与持久化已经完成。
- 前端流程必须断言浏览器实际请求的 canonical path、method 与 contract；已知 legacy/重复前缀需有负断言。
- 影响入口、关键值构造、代理/路由、事务、存储、消费者或断言的相关改动会使旧证据失效，必须在最终代码树重新收集。
- runner 的独立 verifier 只审已提交且干净的工作树。pre-PR review 若产生新提交，创建 PR 前须在新 HEAD 上复跑 RV 并重新取得 verifier 结论；旧提交的绿灯或黄灯不得用于新提交。
- 真实运行或现场报告反驳已归档的 verifier `PASS` 时，旧验收立即失效；重开或创建关联回归 PRD，修复并重新独立验收后才能再次归档。人工验收时发现 PRD 自身的 oracle / 范围未达成同属此类：把 PRD 移回 `tasks/pending/` 重开（横幅 `⬜ 未开工`、Change Log 记录发现了什么）；交付与 PRD 一致但需求本身变了，则保留已归档 PRD 作交付记录、新开关联 PRD。归档后只允许写验收记录，不原地修补。

人工终点审查时，按风险地图顺序查看证据包，重点抽查高风险 oracle 结果、前端截图/录屏和 verifier report。

### 失败呈现与跨 claim 交接类改动的取证边界

（`P1-FEAT-20260922-000431-blocked-draft-pr-validation-failure` 归纳，供同类 PRD 参考）

"把失败交班给下一轮"这类改动，判别力来自**同一份 payload 穿过两个出口与一条 claim 边界**，因此取证边界与普通功能改动不同：

- **记录是事实转述，不是判定**：交接内容由 verifier 判定文本、attempt 历史、缺失呈递物与快照 SHA 组装，**没有**失败分类器。因此不存在"分类矩阵"式 oracle，也不该去补一个——判据仍是既有的 `validation/verifier-passed` 标签与当前 tree 的证据。想为"失败性质"写机器断言，等于把被否决的脚手架再搬回来。
- **正反断言成对出现**：交接挂在的 `except` 元组往往同时覆盖限流与用户中断。只断言"耗尽时写了记录"不构成判别力——必须同时断言 `ProviderCapacityError` / `KeyboardInterrupt` 走同一条分支时**零副作用**（无评论、无 PR、原异常照常上抛）。
- **放宽的安全检查用白名单钉住**：形如 `require_prd_archived=False` 的唯一放宽项，要用一条静态审计断言列出全部允许点。默认值断言（仍为 `True`）与落点白名单是两件事，都要写。
- **"不能通过"依赖既有门禁时不要新写 oracle**：若改动刻意不碰门禁，则签核/合并/归档被拒属既有测试的射程；另写一套门禁测试会造出第二个事实源。这类"组合行为"要显式标为人工手动验证，并说明 runner 不因缺该证据而拦下交付。
- **回灌限量要有负断言**：跨 claim 注入的 prompt 必须断言"过期记录的关键内容不出现"和"无记录时 prompt 与基线逐字相等"，否则"只取最近一条"退化成一句注释。

### 完成度判定加固类改动的 oracle 示例

（`P1-FEAT-20260705-161739-completeness-judgment-hardening` 归纳的写法，供同类 PRD 参考）

这类改动的判别力来自"补上缺失的那一刀"，oracle 必须同时给出**正例**和**负控**：

```yaml
- id: rv-1
  behavior: RV 命令含 [ -d x ] || true 兜底时，新版 kc 复跑必须抓到假绿灯
  real_entry: "在临时 worktree 的 tasks/evidence/issue-<N>/evidence.json 里声明 stdout_assertions:"
              "{"pattern": "REAL_OUTPUT", "must_match": true}，命令写成 `[ -d /tmp/missing ] || true`，"
              "再跑 ensure_validation_commands_pass"
  expected: "抛 ValidationEvidenceError，消息含 pattern 与 source"
  mock_boundary: "IProcessRunner 必须真跑 subprocess；manifest 解析器真跑"
  negative_control: "删掉 stdout_assertions → exit 0 通过（证明断言才是判别力，不是退出码）"
  expected_fail: "删断言后通过、加断言后失败"
  test_layer: integration
  required_for_acceptance: true
```

要点：把"补上的那一刀"（这里是 `stdout_assertions`）作为唯一变量，其余输入保持不变；负控必须能被同一条命令复现，否则无法证明改动真的起作用。跨 cycle 累积类改动同理——负控是"删掉 artifact 后 prompt 里不再出现累积段"。

## Change Recording

当任务带有 PRD 或 planning 记录时，记录实际执行的验证命令和结果。

## 测试成本排查

测试成本增长时，先对照同一 CI 入口的用例数和实际耗时，定位重复场景、建库或服务启动等准备工作。合并准备步骤时保留原断言和用例间隔离。用原预算复验；只有新增覆盖仍需额外成本时才调整对应指标，并在变更中记录优化前后数据和原因。 可用 `uv run python scripts/shared/testing/test_debt_report.py` 查看重复项。

## 共享测试预算脚本

本项目未启用全量档预算门禁。接入 `scripts/shared/testing/check_test_budget.py` 时，用例条数（含跳过）只作统计，不参与判定。CI 显式传入 `--enforce-seconds`，仅在整档墙钟耗时超过 `test-budget.json` 的 `ceilings.seconds` 时触发预算失败。本地默认只出报告。测试失败仍由 pytest 阻断。
共享脚本可通过 `TEST_COUNT_CACHE` 指定条数基线文件，读取后写入本轮总数。文件缺失或不可用时不影响耗时判定。

## CI 前置检查与 PR 结果复用

main 推送时，`nightly-precheck` 核对同仓已合并 PR、推送前的第一父提交、PR 运行标题中的基线、PR 头与合并结果的 Git 文件树，并检查合并前最近一次匹配运行和工作流列出的必需任务均成功。全部匹配才复用，来源链接见任务摘要。直接推送、证据不全、接口异常或文件树不同都会执行原检查。PR、手动运行和定时全量不使用该快捷路径。变更任务名或矩阵时同步调整 `verified_pr.py` 的调用参数。复用时不写入新的全量用例数基线。

CI 的全量测试（含未知影响回退、Nightly 和手动全量）以及达到 32 个文件的 AST 增量批次使用 4 个 pytest-xdist worker，按文件调度并保留文件内测试顺序。全量仍收集整个 `tests/`，沿用原有标记过滤、单项 120 秒超时和步骤 12 分钟上限。较小增量批次、发布和本地测试沿用原命令。32 是控制启动开销的初始阈值，未限制 AST 依赖深度或测试数量。失败时保留原始报告，可用同一文件清单串行复现。
