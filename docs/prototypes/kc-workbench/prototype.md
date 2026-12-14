# 任务工作台

[打开交互原型](index.html) · [返回 Prototype Hub](../hub.html)

流程图与正式 Console 复用 `frontend-public/components/workflows/workflow-diagram.tsx`。修改绘图组件后在此目录执行 `node build.mjs` 更新静态资源。原型的运行轨迹仍为示例。

用于评审从 Dashboard 发现任务异常到定位证据版本差异的操作成本。桌面默认展开 #599 作为失败示例，窄屏从列表开始。除下方注明的题库和实测文档摘录外，任务、日志和费用均为示例。验证层级为 interactive prototype，无线上数据读写、实时订阅、重试或权限校验。

## v0.16 工作流目录与运行回放

- [工作流列表](index.html#workflows)统一展示两份 KC 内置定义和两份原型示例。代码交付只出现一次。名称和「流程图」打开同一份定义，搜索支持节点、能力 ID 和版本。仓库选择影响示例运行数量及历史。
- [代码交付版本对比](index.html#workflows/versions/delivery)以 Git 提交 `619efa72` 中的 builtin-v6 为基准，旧版数量和变更说明为静态摘录，当前版本从模板读取。讨论流程只显示已收录的版本。
- [回放 #599](index.html#workflows/run/599)复用 13 节点的内置图。五个演示阶段按顺序映射到实现、实现、执行检查、独立校验和交付门禁。「实现」累计已回放的两个阶段用时。已映射的连续节点间高亮连线，红色表示待处理。尚未回放的阶段可点击跳转。无记录的节点可查看定义，无法据此推断是否执行。该图不代表真实运行快照。
- [列表截图](assets/workflow-list.png) · [来源](assets/workflow-list.source.md) · [回放截图](assets/workflows.png) · [来源](assets/workflows.source.md)

## v0.15 内置工作流拓扑图

- 从 Workflows 表格点击名称进入[代码交付](index.html#workflows/graph/delivery)或[讨论与内容生成](index.html#workflows/graph/discussion)。前者为 builtin-v7，共 13 个节点和 23 条条件，后者为 builtin-v5，共 8 个节点和 7 条条件。
- 节点、输入、重试预算和条件取自随包 JSON 模板。布局和中文标签由原型指定。代码交付图中，灰色实线为主路径，橙色为异常分支，紫色虚线为返回上游。相同起止点的条件合并画线，点击节点可逐项核对原始条件和跳转目标。
- 支持放大、缩小、拖动空白处、双击空白处切换缩放、全屏和键盘选择。窄屏默认呈现全图，放大后可滑动查看。从 Nodes 可直达对应的内置节点。任务阶段与内置定义的对应关系见 v0.16。
- [交付截图](assets/workflow-delivery.png) · [来源](assets/workflow-delivery.source.md) · [讨论截图](assets/workflow-discussion.png) · [来源](assets/workflow-discussion.source.md)

## v0.14 节点目录与工作流回放

- [Nodes](index.html#nodes) 支持搜索、Agent / Tool / Wait 筛选和表格、卡片切换。构建时从本地 `workflow_capability_catalog()` 读取 16 项能力，点击节点查看输入、参数、输出、恢复策略、工作流引用和示例执行。已结束的尝试计入成功率分母，执行中、审查中不计入。耗时包含进行中的阶段，费用按任务估价和阶段耗时比例分摊。
- [Workflows](index.html#workflows) 保留内容生成与 PR 监督两份示例定义。选择[人工确认节点](index.html#workflows/definition/content/1)查看退回分支和能力契约。可查看相邻示例版本的节点顺序与差异。仓库管理保留独立生命周期原型，并提供当前仓库的工作流入口。
- [回放 #599](index.html#workflows/run/599) 默认定位证据版本不一致的节点。可逐步查看日志和恢复策略，再返回任务的日志、证据或成本。运行历史复用 Dashboard 的八条代码交付任务，另两份定义没有运行样例。示例定义和运行记录仅供演示，未加载生产定义、调用 Agent 或实际推进流程。

## v0.13 预设表现与按日回看

- [打开表现分析](index.html?eval=analysis#evaluations)，可按仓库、预设和关键词筛选。选择「共同题」可在同一题库版本下对比各预设都尝试过的题目。点击预设回到对应历史，浏览器后退恢复分析范围。
- 每条记录分原生、关闭审查、开启审查三组统计。全通过要求该组所有检查均通过，中止计入尝试。平均耗时和平均输出 Token 只纳入已记录的值。每次全通过耗时为全部尝试总耗时除以全通过次数，中止、耗时缺失或零次全通过时留空。
- 按日回看可切换两批实测。不同日期的题目和预设并不一致，不能据此推断长期趋势。当前摘录没有完整计费数据，未估算每次成功的金额。

[分析截图](assets/evaluation-analysis.png) · [来源](assets/evaluation-analysis.source.md)

## v0.12 实测对比与筛选恢复

- [打开同题对比](index.html?eval=history&evCompare=keda-behavior-v2%2Fv1.2.1%2Fprotocol-cancellation#evaluations)。切换执行耗时和输出 Token，按原生、关闭审查、开启审查分别核对通过项。当前可对比三种预设或端口复用的两次运行。仅在筛选结果中有同数据集、同版本、同题的多条记录时显示入口。中止和缺失指标不画条形，单次结果不推算模型排名。
- 搜索 `protocol-cancellation`，进入 3 条实测。切换仓库保留预设与关键词。刷新恢复筛选，浏览器后退返回刚才的题目列表。页签、筛选、样本范围和对比题目写入网址，分享前留意搜索词。显示列和排序分别保存在本机浏览器中。
- 数据集显示当前匹配题目中有历史记录的题数。历史版本可能与当前版本不同，此比例不能作为当前版本通过率。题库和实测仍为构建时快照。

[对比截图](assets/evaluation-compare.png) · [来源](assets/evaluation-compare.source.md)

## v0.11 数据集与仓库分组

- [按数据集](index.html#evaluations)仍是默认视图。[按仓库](index.html?eval=repos#evaluations)按题库 YAML 的 `repo_path` 分组。当前 4 份题库指向 keda，共 27 道开发题、9 道留出题。另有 2 道开发题属于占位样例，单列为「未绑定样例」。不读取或显示绝对路径，仓库筛选在题库与历史页面间共用。
- 在仓库视图点「执行与恢复」，可查看对应数据集的匹配题目。再勾选「仅看有实测的题目」，进入实测列表核对 3 条记录。移除样本范围可查看当前仓库中其他题目的实测。能力标签由原型按公开开发题归纳，不代表正式题库字段或质量评级。
- 未绑定样例的 Agent 请求会先要求确认目标仓库。分组只影响浏览，未改变题库归属、运行参数或后端数据结构。当前没有多个真实仓库的联合执行验证。

[仓库分组截图](assets/evaluation-repos.png) · [来源](assets/evaluation-repos.source.md)

## v0.10 数据集与实测历史

- [模型评测](index.html#evaluations)默认打开数据集。左侧选择题库，窄屏用下拉菜单。可跨库搜索题号、题面或判分方式，也可只查看有实测记录的公开题。构建时从 `tasks/evaluation-suites/*.yaml` 提取五份定义（含一份样例），收录 29 道开发题。9 道留出题仅计数，页面不打包其编号、题面、隐藏测试或参考补丁。
- 搜索 `protocol-cancellation`，点样本标题看当前题面、基线及三条历史记录。点「复制给 Agent」生成含题号与版本的请求，交由用户决定是否发送。只要求准备待执行评测，不自动调用 Agent、创建运行或授权外发。
- [实测历史](index.html?eval=history#evaluations)支持按日期、版本、样本、预设和结论查找。来源为 `docs/dev/evaluation-ablation.md` 的实测表五条和 Console 端口复用的两轮端到端实跑。后两条由原文整理，未计入单独的审查回放。七条记录覆盖四道题，均来自 v1.2.1，不能当作当前 v1.3.0 的成绩。保留中止状态，缺失项以横线表示。此处未连接本机账本。
- 原有对比和重跑位于「模拟记录」，「手动创建」仅创建模拟题库的示例记录。全局命令可直接打开数据集、实测历史或指定示例 Run。

[题库](assets/evaluations.png) · [来源](assets/evaluations.source.md) · [样本详情](assets/evaluation-case.png) · [来源](assets/evaluation-case.source.md) · [实测历史](assets/evaluation-history.png) · [来源](assets/evaluation-history.source.md)

## v0.9 模型评测与设置

- [打开模型评测](index.html#evaluations)。选择「模拟记录」。Run #17 对比两个预设的检查通过数和示例成本。每次通过成本为总开销除以通过次数，含未通过项开销，无通过项时显示横线。对比基线为更早创建且已完成的最近一次同配置完整运行，评测集、候选集合、评审预设和重复次数需一致。价格不同时仅比较通过数。
- 点「1 次未通过，查看原因」，勾选「仅看未通过」，核对预期、实际结果和未通过的轮次。重跑只为这一题和这一候选创建一次待执行记录。保留原运行的名称和价格，点击「模拟执行」后才生成示例结果。单题重跑不作整套评测基线。
- 「复用配置」把评测集、执行预设、评审预设和重复次数带入新建区，按当前单价试算。创建后可查看当时的配置与单价。运行历史支持按编号、评测集、执行预设或状态筛选。全局命令可输入 Run #17 定位记录。
- [打开设置](index.html#settings)，修改名称即时预览。选择「成本估算」，调整单价，对照全部八条示例任务的总额和执行器分项。页签小点表示存在草稿。切页保留草稿，放弃更改回到本次会话已应用值，恢复默认值先填入默认草稿，仍需应用。统计页可直达估算单价，全局命令可搜索「调整估算单价」和「管理执行预设」。
- 检查结果、开销及故障均为固定演示，不能用于判断实际模型能力。重跑未必通过。创建、执行和预览均不访问模型、发送评审或产生账单。刷新后清空示例变更。

[题库总览](assets/evaluations.png) · [来源](assets/evaluations.source.md) · [未通过项](assets/check-failure.png) · [来源](assets/check-failure.source.md) · [单价试算](assets/rate-preview.png) · [来源](assets/rate-preview.source.md)

## v0.8 仓库与托管进程

- [打开仓库管理](index.html#repositories)，筛选「异常退出」，在 api 行点击「日志」，搜索 error 查看示例队列超时。可以模拟重新启动 daemon。仓库按最近一次 daemon 记录归类，运行进程数包括单次运行。
- 点击「进程」或仓库详情中的管理按钮进入[托管进程](index.html#processes)，列表只显示该仓库，启动目标同步选中。可用「显示全部仓库」解除范围限制。启动区的仓库选择仅改变启动目标，批量操作始终针对所有可启动仓库。
- 进程页保留历史 PID，区分运行中、手动停止、异常退出和正常结束。重启后再打开旧的失败日志，可看到当前运行的 PID。批量启动时确认面板会列出跳过的仓库。
- 所有日志和状态变化均为本地演示，不读取本机日志，不启动或停止真实进程。刷新或重置后还原示例状态。

[仓库状态](assets/repositories.png) · [来源](assets/repositories.source.md) · [进程历史](assets/processes.png) · [来源](assets/processes.source.md) · [异常日志](assets/process-error.png) · [来源](assets/process-error.source.md)

## v0.7 Backlog 交付依赖

- [打开 Backlog](index.html#backlog)，按仓库、关键词、优先级或归档范围缩小列表，查看各类前置条件的任务数。在「等待前置」中，#612 正在执行，交付还要等待 #599。点前置编号可以直接查看最早未完成的前置任务。
- 切换「依赖图」查看 #608 → #599 → #612。链中保留已归档和筛选范围外的前置任务，同一路径只展示一次。按节点打开详情，从前置任务或直接后续跳转。切换到时间轴时保留筛选，示例耗时只表示已执行的阶段。
- 「一句话建 Issue」可选仓库、P0 到 P3 优先级和一项已有前置任务。取消不影响列表条件。添加后返回列表并清除关键词、优先级、仓库和前置筛选。新建项标为待排期，刷新后清空。未接入 GitHub，也不会触发调度或更改已有任务。

[Backlog 列表](assets/backlog.png) · [来源](assets/backlog.source.md) · [交付依赖图](assets/dependencies.png) · [来源](assets/dependencies.source.md)

## v0.6 统计与成本

- [打开统计与成本](index.html#stats)，在「按 Issue」查看每日用量。紫色代表 Codex，青色代表 Claude。日期按浏览器本地时区展示，示例用量按天分布，未执行任务的日期保留空位。窄屏可横向滑动图表。
- 点「峰值」查看区间内用量最高的一天，并列时选择最早一天。悬停日期查看各执行器的数值。桌面显示每个执行器的单项均值，选中执行器后，其他执行器的柱段变浅。明细金额下方的线长相对查询范围内最高单项成本计算。
- 点日期或执行器筛选明细，再点一次或点明细旁的 × 取消。每次选择一个维度，顶部总计、图表和占比仍对应整个查询范围。切换成本与 Token 后，明细小计也随之更新。Token 为输入与输出之和。
- 选择 Claude，按成本最高排序，点第一条 #607 核对估算，再查看执行过程。浏览器返回后检查筛选、计量方式、排序与滚动位置。所有金额先按原始精度汇总，再保留三位小数，仅作演示。

[统计总览](assets/stats.png) · [来源](assets/stats.source.md) · [执行器筛选](assets/ledger.png) · [来源](assets/ledger.source.md)

## v0.5 组合搜索

- [打开表格](index.html?view=table)，输入 `Codex keda`，检查三条结果中的执行器与仓库高亮。空格分词，所有词都要匹配同一条任务，不要求顺序。关键词忽略大小写，支持仓库别名、编号、标题、执行器、来源、标签和至少四位的示例提交前缀。分栏、全局命令、Backlog 和统计使用同一匹配规则，列表只高亮可见的匹配文本。
- 再选「审查中」，此时没有结果。点「移除 Codex」保留 keda 和审查中，得到 #607。若改为移除审查中，则恢复原先三条结果。提示数量由当前样例实时计算，仅推荐移除后能得到结果的条件。
- 点击条件旁的 × 单独移除，焦点回到搜索框，按 Enter 查看首条结果。「清空筛选」同时重置关键词、状态与来源，保留排序和列设置。

[组合搜索截图](assets/search.png) · [来源](assets/search.source.md) · [调整筛选截图](assets/recover.png) · [来源](assets/recover.source.md)

## v0.4 连续查看任务

- [打开表格](index.html?view=table)，搜索 Codex，按最近时间排序。在搜索框按 Enter 打开首条任务，选择交付证据，用 J / K 或详情顶部的上下按钮切换任务。表格按当前排序切换，分栏按状态分组顺序切换，到首尾时停止。
- 连续切换保留当前页签，日志内容随任务更新。按 Esc 返回原列表并聚焦刚查看的任务。通过全局命令打开不匹配当前筛选的任务时，顶部显示「筛选外」，返回时保留搜索条件。
- 选择成本，查看输入与输出 Token、每百万 Token 单价和费用占比。统计页和任务详情共用计价规则，用量由示例耗时推算，总额在分项相加后取整到小数点后三位。
- 在输入框外按 ? 或点列表底部的快捷键按钮查看操作说明。上下方向键也能切换任务，聚焦日志滚动区时仍用于滚动。

[成本截图](assets/cost.png) · [来源](assets/cost.source.md) · [快捷键截图](assets/shortcuts.png) · [来源](assets/shortcuts.source.md)

## v0.3 评审路径

- [打开表格](index.html?view=table)。默认按可用宽度把相关字段上下排列，任务标题在横向滚动时固定。点击「自适应」可切回原始列。较窄区域（不足 830 像素）改为紧凑行，保留标题、状态、关联和可见的执行器、耗时与时间。手动列宽优先，桌面可横向滚动。
- 搜索 Codex，选择排序、列宽和显示字段，点击「视图」命名保存。同名可覆盖，也可删除。切换条件再打开视图，检查搜索、状态、来源、布局、排序和分栏宽度。已保存视图、列偏好、主题、分栏宽度、排序、自动合列偏好和命令最近访问记录保存在此浏览器。刷新不自动启用命名视图。
- 打开全局命令，输入 599 后按方向键选择执行日志，回车打开。还可输入「切换到表格」「待我处理」「一句话建 Issue」或仓库名。最近任务显示最近访问的五条不同任务。聚焦模态窗口时请先关闭该窗口。
- 在任务 #599 的日志中查找 commit，用 Enter 和 Shift+Enter 切换匹配行。按阶段、执行器或 Runner 筛选，点击定位错误可切回全部日志并高亮错误。复制上下文包含提交、当前命中或错误行及附近原始行。运行中的 #612 可暂停和继续跟随，每两秒追加一条演示行，最多 60 条。历史日志固定。
- 在统计按 api 筛选并打开任务，浏览器返回时检查条件和滚动位置。统计、Backlog、仓库与进程的常用筛选在当前会话保留。重置清空会话演示状态，不删除已保存的本地偏好。

[命令面板截图](assets/commands.png) · [来源](assets/commands.source.md) · [保存视图截图](assets/views.png) · [来源](assets/views.source.md)

## 浏览路径

- 在任务中心的「分栏」与「表格」间切换。两种视图共享搜索、状态和来源。可试 keda#599、API 服务、loop/sync、恢复或 Codex。
- 表格可以按状态、来源、标题或最近时间排序。用「显示内容」调整列顺序、显隐和同列排列。拖动表头分隔线改宽度，双击还原该列。列设置由原组件保存在原型站点的浏览器存储中，恢复默认布局可清除。
- 表格中点行预览、点标题展开，Esc 回到表格。关联列仅显示任务标识，不访问真实 Issue 或 PR。状态和来源仅覆盖示例，排序在刷新后保留。

- 点任务行预览，点标题展开。桌面拖动分隔线或聚焦后按方向键调整宽度。窄屏点列表返回。
- 点阶段查看对应日志，可改选全部阶段。点交付证据核对版本，再定位失败日志。直接点其他任务行时回到执行过程。
- ⌘K 或 Ctrl+K 打开全局命令，/ 聚焦当前页面搜索框。在搜索框内按 Esc 清空搜索词，在详情中按 Esc 关闭详情。日月图标切换主题，底部原型工具可重置。
- 侧栏切换七个页面。窄屏从页头展开导航，任务详情先返回列表。侧栏保留当前主题，跨页返回任务中心保留搜索和筛选，从其他页面打开具体任务时直接显示详情，保留原列表条件。

## 实现与来源

复用 [Console 外壳快照](../assets/console-page-shell.source.md)、Tailwind 样式和 frontend-public 的 shadcn Button、RuntimeColumnSettings、列布局与列宽 hooks 及任务来源判定。工作台由 React 渲染，参照 frontend-public 的 dashboard 页面和 RuntimeTaskDetail 设计，未接入生产路由。图片仅作预览，见[默认状态来源](assets/overview.source.md)、[失败日志来源](assets/log.source.md)和[表格来源](assets/table.source.md)。

仓库根目录安装工作区依赖并用 uv 同步项目 Python 环境（含 PyYAML）后运行 `node docs/prototypes/kc-workbench/build.mjs` 更新静态脚本。构建会根据工作台样式和脚本的内容更新 index.html 中的资源版本号。只修改 CSS 后也要重新构建，避免重复打开原型时复用旧缓存。用 `python3 -m http.server 48673 --bind 127.0.0.1 --directory docs/prototypes` 启动并访问 /kc-workbench/。

## Console 页面联动

下列路径从[工作台](index.html)侧栏进入。表格的文字按钮打开详情，行内操作按按钮名称执行。抽屉可用 Esc 或关闭按钮退出。窄屏上新增页面将表格转为逐条字段展示。

| 入口 | 评审步骤 |
| --- | --- |
| [Backlog](index.html#backlog) | 按仓库搜索和排序，切换列表、依赖图与时间轴。点标题查看前置任务，再点查看执行过程。新建 Issue 仅追加本地示例。 |
| [托管进程](index.html#processes) | 选择仓库与类型，模拟启动、查看日志、确认停止。批量启动跳过已运行的 daemon。 |
| [仓库管理](index.html#repositories) | 扫描示例目录或填写仓库 ID。新仓库可在托管进程页选择。生命周期入口链接到独立的已有工作流原型。 |
| [统计与成本](index.html#stats) | 按仓库、日期、任务筛选，比较用量趋势与价格。点仓库名查看 Issue，点任务标题核对估算并进入任务中心。 |
| [Nodes](index.html#nodes) | 筛选能力类型，查看输入输出与使用该能力的工作流。 |
| [Workflows](index.html#workflows) | 浏览示例版本和运行，定位失败节点并回到任务。 |
| [模型评测](index.html#evaluations) | 浏览题库、题目和历史实测。右上角可手动创建模拟记录。 |
| [设置](index.html#settings) | 修改示例名称并在模型评测中核对，或修改单价并在统计中核对。名称不可为空或重复，单价为非负数。 |

原型复用 Console 的框架快照与现有组件，侧栏为 React 导航。任务与执行状态、依赖、耗时、历史用量、校准情况和评测结果均为演示样例。重置或刷新清除模拟记录，表格列偏好由原组件保留。未实现生产级全量功能，包括全局调度、真实目录选择、账户和密钥操作、评测留出集及真实外发授权、在线同步与鉴权。没有真实仓库、进程、账单或模型变更。

### 八页预览来源
- [Nodes](assets/nodes.png) · [采集说明](assets/nodes.source.md)
- [Workflows](assets/workflows.png) · [采集说明](assets/workflows.source.md)
- [backlog](assets/backlog.png) · [采集说明](assets/backlog.source.md)
- [processes](assets/processes.png) · [采集说明](assets/processes.source.md)
- [repositories](assets/repositories.png) · [采集说明](assets/repositories.source.md)
- [stats](assets/stats.png) · [采集说明](assets/stats.source.md)
- [evaluations](assets/evaluations.png) · [采集说明](assets/evaluations.source.md)
- [settings](assets/settings.png) · [采集说明](assets/settings.source.md)
