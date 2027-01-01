# Agent Runner 使用指南

`kc`（issue-agent-runner）是一个将 GitHub Issues 转为本地 AI Agent 队列的 CLI 工具，已按照本仓库的四层架构迁移并集成。

CLI 入口基于 Typer/Rich：`kc --help` 会展示分组命令、参数和别名；脚本可继续使用历史命令，日常人工操作优先使用更短的别名。

## 内置交付中断后如何接续

重排中断节点时，调度器和接续回调共用父运行的认领。提交子图仍须单独认领。若其他执行者持有有效认领，本次接续会停止。

看板将同一节点中断前后的尝试放在一行，分段绘制，空白表示期间没有执行该节点。右侧累计节点耗时不含中断间隔。点击该行可展开每次尝试，再选择调用查看详情。

Runner 确认原进程退出后，仍需按原有租约规则重新取得工单执行权。发布前审核的接续条件见[交付子图如何从中断处继续](configurable-workflows.md#delivery-interruption)。普通交付仅在能匹配原主图、子图、分支、工作树、提交和执行配置时接续。检查会重新执行当前检查节点，独立验证需要已有验证前置操作完成记录和干净的目标提交。原节点接续次数和实现返工轮次分开计算，两者分别受 `max_recovery_attempts` 限制，可用[提交节点恢复策略](configurable-workflows.md#commit-recovery-policy)进一步收紧，接续时取冻结值和当前配置中的较小值。例如第 3/5 轮返工中断两次，接续后仍是第 3/5 轮。最后一轮可以接续，不能再开一轮。中断超过上限时暂停核对。提交、推送或创建 PR 的结果不明时保留待核对状态，不自动重复写入。旧运行缺少关联记录时也需要核对。内置交付图接续时，若正文完全一致，允许旧版摘要省略空的 loops 或未配置的 run_budget。有效循环、预算发生变化或版本未知时仍暂停核对。

恢复时分开核对提交和会话。

- **提交**。初始提交是本轮交付的比较基线。提交后若独立复验退回修复，Runner 会核对同一子图最近一次成功提交的输出与同轮复验的输入，用双方确认的提交核对当前 HEAD。回退到初始提交、工作树出现额外提交或记录不一致时暂停。
- **会话**。优先续传属于本次节点、工单和执行器的有效会话。如果执行器在退出前没能保存会话，或仅有上次实现的旧记录，Runner 还会核对工作树和 Git 元数据中的双向归属。通过后在原节点用新会话继续，保留未提交修改、尝试历史和剩余预算。可用的调用记录会生成[新会话交接摘要](#fresh-session-handoff)。其他任务的会话不能用于恢复。

对账记录中的 `resume-session` 和 `re-enqueue` 描述回到队列时的决定。是否真的续传、另开会话或暂停，还取决于原节点的上述检查。看到 `agent/ready` 时，可在执行时间线查看有无新调用。

恢复预算耗尽后，内置只读诊断会把 canonical PRD、当前工作树差异和最近多轮的脱敏失败详情一起核对。诊断若批准继续，下一次请求会带上诊断结论和跨轮记录，执行器应先复核哪些交付物仍缺失，再选择可独立验证的下一步；错误类型变化本身不代表原目标已完成。无法安全继续时，交接保留证据、未知条件、下一动作和最近错误，预算不会重置。

## 用 CLI 配置 Token 采集 {#agent-usage}

已注册的执行器默认沿用内置采集。新 CLI 的 JSON 行格式不同，或用量只保存在会话文件时，可以用 `kc agent usage` 单独配置。无需启动 Console，原来的回复协议仍然生效。

### 从样本验证到实际调用

把 `demo` 替换成 `kc agent list` 中的名称。先将下面两行保存为 UTF-8 的 `sample.jsonl`。

```json
{"type":"step.done","model":"demo-v1","usage":{"in":18,"out":3,"hit":8,"write":0,"think":1}}
{"type":"step.done","model":"demo-v1","usage":{"in":7,"out":2,"hit":2,"write":0,"think":1}}
```

```bash
kc agent usage template stdout-jsonl > demo.toml
kc agent usage test demo --rule demo.toml --sample sample.jsonl --json
kc agent usage set demo --rule demo.toml
kc agent usage set demo --rule demo.toml --write --yes
kc agent usage show demo --json
kc agent exec --agent demo --json "只回复 OK"
```

试算只解析指定文件，`--sample -` 可读标准输入，省略 `--rule` 则读取已保存规则。上例命中两条，输入 25 包含缓存读取 10，非缓存输入为 15。输出 5 已含推理 2，总量为 30。换成自己工具的脱敏样本并校正映射后再写入。试算结果在 `token_usage`，真实直调结果在 `usage`。直调会启动工具，可能产生费用。Windows PowerShell 5.1 可用 `kc agent usage template stdout-jsonl | Set-Content -Encoding utf8 demo.toml` 导出。

### 配置规则

- `version = 1`。来源为 `stdout_jsonl` 或 `session_jsonl`。自定义规则覆盖该执行器的内置用量，不能与最终汇总重复相加。
- `[match]` 中所有键必须精确匹配。用 `[fields]` 的点路径指定 `input` 和 `output`，可另设 `model`、`cache_read`、`cache_write`、`reasoning`。计数为非负整数。缺少映射的缓存不计入合计，`missing` 列出未知项。推理是输出子集。
- `input_includes = ["cache_read"]` 表示原始输入含缓存命中。若还包含写入，增加 `"cache_write"`。输入已扣除缓存时填 `[]`。
- `aggregation` 选 `sum` 累加每次增量，选 `last` 取末条快照，选 `delta` 取本轮最后和第一条累计快照的差。缺基线、计数回退、混用模型或无有效记录时不估算。
- `kc agent usage template session-jsonl` 导出通用会话规则。`kc agent usage template kimi` 提供 Kimi Code 的主 Agent 逐轮用量配置。只在信任该执行器时授权专用目录。目录支持 `{session_id}` 和 `*/{session_id}`，从已有会话标识或 `session_id_field` 获取 ID。状态文件必须匹配会话 ID 和工作目录，时间单位为 `unix_ms` 或 `unix_s`。仅统计进程时间范围内的记录。文件上限 16 MiB，拒绝路径跳转、多个候选和同一工作树同一来源的重叠调用。离线试算仅核对格式，不验证归属，整个复用会话文件可能包含多轮。

### 诊断和撤销

`set` 和 `reset` 默认仅预览。`kc agent usage reset demo --write --yes` 恢复自动采集。写入目标是用户全局配置的 `[agent_runner.usage_rules.demo]`，项目配置不可授权。下一次调用重新读取。所有子命令支持 `--json`。命令成功为 0，规则或样本不合法为 2，未知执行器为 3，目录越界为 4，配置写锁冲突为 5。错误信封写入 stderr。

自定义采集诊断在 `usage_observation`。若 `usage` 为空，`no_match` 请核对过滤条件，`invalid_record` 用样本试算定位行号，`model_conflict` 核对模型，`identity_mismatch` 核对状态文件，`overlapping_calls` 表示本次归属不清。采集失败保留业务退出码。工作流保存计数和规则指纹，已经关联生命周期的 Issue 可用 `kc tokens --repo-id demo-repo --issue 42 --json` 查询。单独执行 `kc agent exec` 不生成 Issue。

## Console 工作台

按 **⌘ K** 或 **Ctrl K** 搜索页面、仓库、Issue 编号、任务标题或评测 Run。选择任务结果可打开详情，原搜索条件保留。从“执行过程”进入对应的[工作流记录](configurable-workflows.md)。多个关键词用空格分隔。可从最近访问的任务或编号加“执行日志”直达日志。

- **Dashboard** 默认使用任务表格。在宽度至少 1024 像素的窗口可切换分栏，同时浏览任务列表与详情。偏好保存在当前浏览器，窄窗口自动使用详情抽屉。手机宽度下，所选字段会换行排列，标题与关联链接独占一行。
    - 用空格组合仓库、任务、执行器、模型、标签等关键词，按 Enter 打开首条结果。“视图”可在当前浏览器保存搜索、筛选与排序。跨视图选中不在列表的任务时，详情会显示“筛选外”。
    - 仓库监控按需关注、有任务、待同步和空闲的顺序显示仓库。可搜索仓库名或 ID，筛选「需关注」或「有任务」。前者含同步和环境检查失败，因此仓库数可能与 Issue 异常数不同。展开仓库可切换监控范围，点「环境与队列」查看健康检查和队列计数。
    - 仓库监控里的 Issue 详情分别显示检查结果和合并状态。展开异常提示或检查明细可查看原文。标签加载期间显示快照，加载成功后可编辑标准标签。事件时间线保留同一阶段的多条记录。
    - 定时任务按任务、执行计划、下次触发和操作分列。固定每日、每周计划按配置时区显示，触发时间按浏览器本地时区显示。点击任务名旁的「详情」，按需查看任务模板、执行配置与最近触发记录。仅预览已注册仓库内身份匹配的 Markdown 配方，保留变量，不运行预处理命令。配方不可用时仍可查看注册配置。触发记录只包含累计次数和最近状态。列表标注注册的自动合并标签，详情同时核对配方标签及 Runner 全局开关，实际合并仍需满足审批与检查要求。点击跳过提示可直接展开诊断。
    - 分栏默认选中首条任务。按 J / K 或使用上下按钮连续查看，保留当前页签。拖动分隔线或聚焦后按方向键调整宽度，双击恢复默认值。切换视图时保留顶部同步、仓库监控、独立窗口和搜索排序工具栏。按状态排序时，分栏按待人工评审、等待 CI、等待依赖等具体状态分组。
    - 按 / 聚焦搜索，按 ? 查看快捷键。组合搜索会高亮命中内容，无结果时可按提示移除关键词。手动列宽和显隐优先于自动合列。表格中点任务默认打开“执行过程”时间线。在详情顶部可同步当前任务，在“状态与操作”页签可查看历史运行记录，点“执行过程”可回到时间线。分栏视图直接在右侧显示“执行过程”。鼠标移到彩色耗时条或紧邻区域，或用键盘聚焦阶段行，可速览模型、思考强度、Token 和费用；点击整行展开单次调用详情。失败详情优先显示退出码和可识别的原因，如登录过期或限流。仅从该次尝试前 8 MiB 内完整且不交错的调用区间提取错误摘要，不直接展示原始错误行。点「查看本次日志」定位该次尝试。切换「调用明细」可逐行对比。调用耗时按运行窗口内的区间并集计算，调用间隙含首尾空档，不推断等待原因。模型按执行器报告、KC 下发、工具配置的顺序展示，配置别名不参与估价。按本机当前单价仅汇总可计价调用，并标注覆盖数。推理 Token 仅在完整上报时展示，已包含在输出中，不重复计费。调用上下文不保存原始提示词或命令参数。没有调用记录时不推算阶段。
    - “执行过程”按结构化调用时间绘制，起点缺失时不推断位置。“日志”区分实时与历史输出，可在当前缓冲区内用 Enter 和 Shift+Enter 往返查找。点阶段时优先用调用 ID 匹配起止标记。记录包含日志文件名时锁定原尝试，从文件开头分块定位，最多读取 8 MiB，显示缓冲区最多保留 20 万字符。标记间可能出现并发输出。旧记录没有完整标记时改按阶段文本筛选。定位错误会切回完整缓冲区并定位最近的错误标记，可复制上下文。没有阶段标记的输出请查全部日志。“交付证据”展示已上报的人审页或视频。图片失败时可单独重试，远端证据分支还可刷新索引并重新读取页面。“成本”读取当前 Issue 最近 30 个 UTC 自然日的本机账本。账本未关联该任务时，单列本次运行中有用量记录的调用与估算费用。同步和切换执行器等操作保留在“状态与操作”。
- **Backlog** 支持按关键词、优先级和前置条件筛选。依赖图保留命中任务的上游，虚线表示筛选范围以外的任务。进入详情可跳转到直接前置和后续任务。用“一句话建 Issue”填写的优先级和前置任务会写进需求提示，实际排期以生成结果为准。
- **任务详情 → 执行过程** 按时间顺序在一条时间线上展示同仓库同 Issue 的历史节点和模型调用。时间跨度包含执行之间的空档。累计执行时长按各轮开始到最后更新的区间合并，排除轮间空档，包含轮内等待。旧版独立会话只统计有记录的调用区间。重试只统计明确关联前次调用的记录，Token 和估算费用只汇总已知值。历史缺失时不会从日志推算。成本页仍使用最近 30 个 UTC 自然日。
- **托管进程** 默认只看运行中。点仓库名查看进程详情，按 PID、仓库或任务搜索，点日志可按进程 ID 查找、暂停跟随或复制内容。仓库任务来自每 30 秒读取的看板快照，点任务可查看执行时间线。同仓库任务不代表当前 PID 正在执行该任务。
- **需关注与运行历史** 需关注列出重复运行的守护进程和已启用仓库中尚未恢复的守护进程异常。历史保留退出记录，可按本地启动日期、类型和状态筛选。进程列表每 5 秒读取完整快照，前端每页展示 50 条。
- **启动与批量管理** 单次启动跟随仓库筛选。补齐操作面向全部已启用且路径可用的仓库，跳过已有守护进程的仓库。批量管理中的全选覆盖筛选结果的所有页，请核对确认框中的仓库和 PID。停止可能中断任务。重启仅用于守护进程，先停止再启动，未确认停止时不会继续。若启动失败，请查看失败原因并按需补齐。
- **Evaluations** 在顶部切换「数据集」「运行历史」「对照实验」「模型价格」，需要时通过「手动创建」配置评测。默认从左侧选择数据集，窄屏改用下拉菜单。可按仓库分组，同名仓库按路径生成短标识。能力分类是公开开发题的浏览标签，不参与判分。在开发题列表查看能力、判分方式和实测次数。点击题目打开详情，可查看题面与基线、复制准备请求给 Agent，或直接进入单题历史。单题历史按题号关联，需留意不同版本。可按本地日期和候选预设收窄历史，选中运行看逐题表现或筛查失败轮次。
    - [评测预算、价格快照与 Agent 规划](../dev/evaluation.md)使用本机配置，默认不填价格。可从单题详情确认一次禁工具规划调用，仅创建待执行记录。
    - “表现分析”按需读取已结束的运行，按数据集版本与快照、题号、代码基线和检查时限分组。均值只取已记录数据。每次通过耗时是完整检查总耗时除以通过次数，包含未通过检查的开销；未完整检查、耗时缺失或零通过不计算。
    - “对照实验”展示[仓库实测基线](../dev/evaluation-ablation.md)的精简快照，区分原生、关闭审查、开启审查。可同时选择同次 `kc eval` 输出的 `manifest.json` 和 `summary.json`，在本地核对计划和结果，不上传文件。通过数按有效判分的补丁计算，部分执行缺测时不推算均值。普通运行中的外发评审与这里的 pre-PR 审查相互独立。
    - 对照实验的「总费用」汇总同一题、同一组所有重复的实现、审查和恢复调用。「每次通过成本」用总费用除以通过次数，失败尝试也计入成本。逐次优先使用报告的 `cost_usd`，否则按 Stats 当前模型价格估算，含估算值的金额标“约”。计划不完整或任一调用无法计价时不显示金额，零通过时不计算单位成本。旧基线仅可在「输出 Token」中输入统一单价试算平均输出费用，不含输入和缓存。
    - 可按题库版本过滤，调整历史表格列和排序，按日回看预设汇总，对比同题平均耗时和输出 Token。“共同检查”限定同一题库版本、快照与检查时限下的预设，至少需要两个预设。
    - 失败或超时的公开开发题可用“单题重跑”。确认后按当前题库和预设创建待执行记录，不自动启动。向 `POST /api/v1/agent-runner/console/evaluation/runs` 提供可选 `case_id` 时只允许一个执行预设、一次执行，禁止校准模式、留出题和评审。需校准的题仍需先通过校准。创建前会核对候选 Agent 的模型和推理档参数模板。
    - “复用配置”带入当前版本、可用预设及重复次数，普通运行需重新选择是否包含留出题。准备、创建、启动和授权外发仍是独立操作。
- **Stats → 按 Issue** 的每日用量与执行器占比跟随当前搜索和状态筛选，按执行开始的本地日期汇总。图表仅使用能关联到执行的用量。未计价或用量缺失时，已知部分标星，全部未知显示横线。点击峰值、日期或执行器，可按实际匹配的执行重新汇总明细，重复点击取消。通过“近期运行”按仓库查看完成率与最近 50 次运行。该区域不受账本日期限制，按 Issue 展开后可查单次运行的生命周期、重试和失败说明。
- **设置 → 成本估算** 用近一年的本机用量对比已存单价和草稿，可按执行器核对。切换设置页签保留未保存的输入，放弃更改恢复到已保存的价格。试算不会修改账单。恢复默认价格会清空草稿中的单价表，恢复内置标签使用 agent-labels 返回的 `defaults`，保留自定义 Agent。两者都需另行保存。

## 功能概述

后台验证命令捕获输出时，未指定输入的命令读取标准输入会立即收到 EOF。支持独立会话的系统还会让普通捕获命令脱离控制终端，避免工具读取 `/dev/tty` 时暂停。请提前配置非交互式认证。Agent 的终端会话和显式传入的输入仍会保留。

- **init**：在目标 Git 仓库创建仓库本地 `.kedacode.toml` 配置
- **labels sync**：在目标仓库创建或更新标准 labels（`agent/ready`、`agent/running`、`agent/supervising` 等）
- **issue create**：从一个或多个 PRD Markdown 文件创建 GitHub Issue，**默认带上 `agent/ready` 直接进队列**（`--no-ready` 可只建 Issue 不排队），并默认在 ready 前发布到任务分支；可用 `--publish-to-issue-branch` 显式覆盖直推配置，半完成发布可用 `--recover-issue <N>` 复用原 Issue；也可以用 `--from-prompt "<一句话需求>"` 直接开一条**没有 PRD** 的 Issue（与 PRD 路径参数互斥，生成的正文不含 PRD 锚点，验收小节靠 `--require-validation` 显式开启）
- **run**：单次轮询执行，**目标必填**——`--issue <N>` 定向处理一个 Issue，或传 PRD 路径（解析其回链 Issue），或显式 `--all-ready` 按优先级处理整个 ready 队列（兼容旧命令 `run-once`；不传目标即用法错误）。可加 `--progress` 获取前台结构化进度事件。daemon 的互斥**只挡队列轮询**：同仓 daemon 在跑时 `--all-ready` 拒绝（`--takeover` 显式接管），`kc run --issue <N>` 照常执行——定向不要求 `agent/ready`，只按认领状态把关；租约仍有效的远端认领即使带 `--takeover` 也不能强制接手（见「显式定向的领取准入」）
- **batch aggregate**：`kc run --all-ready --aggregate-pr --max-issues <N>` 显式把本轮至少两个已选 Issue 收为一批；分别运行现有任务流程后，只在全部成功时组合、验证并发布唯一总 Draft PR。跨多次运行时可用 `kc pr aggregate --issue <N> --issue <N>` 显式指定成员或重试聚合阶段。普通 `run`、daemon 和 loop 不自动汇总。**同一条聚合资格门对两个入口都一样**：成员 Issue 必须是 open 且已带 `agent/automated-review-passed`，且每个来源 PR 的必需 checks 必须已是 `SUCCESS`；刚发布完的 Issue 通常还停在 `agent/supervising`、Draft PR 的 checks 还是 PENDING，所以单次夜间 `kc run --all-ready --aggregate-pr` 常会在资格阶段被拒，需要等 checks 与标签落定后再补一次 `kc pr aggregate --issue ...`（见「批次聚合的资格门与两次调用」）。
- **daemon**：常驻进程，按指定间隔循环执行 `run-once`；是**唯一**运行 Backlog 自动推进阶段的地方，可用 `--autopilot` / `--no-autopilot` 按次覆盖配置（只影响调度，不影响自动合并）。每轮领取 ready 队列后还会按 `daemon.review_interval_seconds` 推进一次 Autopilot 合并队列，只处理带 `agent/automated-review-passed`（配置项 `labels.review`）的 Issue；持久工作流由原节点接续。普通发布若最后一次监督明确返回 `wait_for_checks`，daemon 按相同间隔复查开放 PR。同一提交的检查状态变为成功或失败时，在现有干净工作树中重新监督。检查未结束、失败状态不变、已被人工接管或工作树与远端不一致时不启动监督。CI 通过不会直接批准或合并 PR。

### 单次运行与后台恢复

`kc run --issue <N>` 只推进这一次调用；若 GitHub 暂时不可读，安全的读取型发布步骤会把原节点、尝试预算和最早恢复时间写入本地 SQLite 后返回。该命令不会在退出后自行启动后台服务。已运行或之后重新启动的 `kc daemon run` 到期后继续原执行身份，不重跑已经完成的上游 Agent 步骤。工作流的 `retry_budget` 限制同一节点可再次调用的次数；预算为零时不会追加尝试。

自动重试只用于能力适配器明确声明、且本次异常明确标记为只读的瞬时 GitHub 请求。普通命令退出码、权限拒绝、认证错误和结果未知的写入都不会因此获得重放权限。创建 PR 的响应丢失时，daemon 先按原操作身份查询远端：确认同一分支和提交后复用，发现归属冲突或无法在预算内确认时停止，不盲目再发创建请求。

若 daemon 没有恢复，先用 `kc logs --issue <N>` 查看本地恢复报告和失败原因；只有确认需要操作员重新发起时，才按报告指引使用 `kc run --issue <N>` 或 `kc recover --issue <N>`。不要通过移除失败标签、重新排队或手工重复创建来清除未决写入。

直发 PR 已通过同轮标记、分支和提交核验，但交接回调在进程退出时未完成的场景，会由 daemon 重新取得 Issue 认领后只补交接。旧发布运行保留 `needs_reconciliation` 记录；仅当所有占用该 Issue 的运行都处于此状态时，可信的内置 cleanup-only 子运行才可并行登记。任一运行仍在执行或等待时，清理运行仍会被拒绝。

    如果监督在同一提交的 CI 已成功时仍返回 `wait_for_checks`，看板显示「等待监督复核」。成功时检查摘要为空是正常情况，摘要只列出失败或等待中的检查。`wait_for_ci` 在下一轮轮询允许一次复核，旧任务由 daemon 接续。两条路径在监督锁内共用 Issue 上的 `ci_recheck_started` 事件，复核前先记录，重启后不会重复调用。复核仍要求等待，或复核中断且没有结果时，转为 `request_human_input`（`agent/blocked`），在监督摘要中说明需要人工核对的证据。
- **ask**：受限自然语言决策入口，默认只生成计划，确认后执行白名单动作
- **worktree cleanup**：清理 GitHub Issue 已关闭、远端分支已删除但本地仍残留的 `issue-<number>` 分支和 KedaCode worktree

PR 值守不再是独立 CLI 入口：它由工作流的 `supervisor` 节点承担（只做一次只读判断），需要修复时由同一工作流的 `repair_pr` 节点执行一次修复并推送提交（见「工作流里的 PR 值守与修复」）。
`kc registry start` 只启动 daemon，`kc takeover` 与 `kc registry reinit --start-daemons` 同样只拉起 daemon。

## 安装

`kc` 已通过 `pyproject.toml` 的 `[project.scripts]` 注册：

```bash
# 通过 uv 运行
uv run kc --help

# 或安装后直接使用
kc --help
```

### 初始化门禁

除 `kc init` 外，所有 `kc` 子命令在执行前都会检查目标仓库是否已完成初始化（仓库根目录存在有效的 `.kedacode.toml`）。未初始化时命令会立即以非零退出码失败，并提示先运行 `kc init`：

```bash
# 首次在目标仓库使用前，必须先初始化
kc init

# 之后才能执行其他命令
kc labels sync
kc run --all-ready --dry-run
```

`kc init` 本身不受门禁限制，包括 `--dry-run` 和 `--force` 形式。本 PRD 不提供 `--skip-init-check` 等绕过开关。

### 首次使用：先确认这台机器跑得动谁

`config.toml` 是**机器级**文件，"配置里写着某个 agent"不等于这台机器装了它的命令行。装完
`kc` 先做一次只读确认，再决定哪个 agent 跑哪个阶段：

```bash
# 只读：逐个 agent 标出 available（解析到的路径）或 missing (not found in PATH)
kc agent list

# 只读预览本机可用清单与将写的键，再落盘选择（只列装了的 agent）
kc agent setup --dry-run
kc agent setup --agent claude --yes
```

还没有任何显式选择时，首次在**交互式终端**运行 `kc` 会在 stderr 提示一次这件事，并在
`~/.kedacode/.agent-setup-hint-shown` 落 marker（同机不再重复）；非交互调用、机器输出、
帮助/版本入口、shell 补全协议与 `kc agent` / `kc completion` 子命令都不会显示它，提示也
从不改变本轮命令的退出码。之后 `kc run` 与 daemon 在**认领 Issue 之前**复核实现 / 校验 /
审核三个阶段（含各阶段绑定的预设），指向没装的 CLI 会以 `not_found`（3）退出并点名阶段与
可执行文件，而不是跑完一轮才失败。完整口径见 [Agent 可用性](#agent-availability)。

### Shell 自动补全

`kc` 支持生成 shell completion。zsh 用户安装后，输入 `kc is<Tab>` 可补全到 `issue`：

```bash
kc completion install --shell zsh
source ~/.zshrc
```

如需只查看脚本内容而不写入配置：

```bash
kc completion show --shell zsh
```

`completion install` 同时支持 `--shell bash` 和 `--shell fish`。

尚未配置补全时，首次在交互式终端运行 `kc` 会询问是否安装 shell 补全，默认选中安装；按上下方向键选择，按 Enter 确认。macOS 缺少菜单栏 App 时，独立的 App 安装菜单会先出现。选择补全安装后，本次 `kc` 会安装补全并退出，提示用户重载 shell；重载后重新运行刚才的命令。选择“暂不安装”后不再重复询问。非交互调用、机器输出、帮助/版本入口和 shell 补全协议不会显示此菜单。

补全同时覆盖 `kedacode` 别名入口（别名清单从分发的 `[project.scripts]` 元数据派生），
`kedacode is<Tab>` 与 `kc is<Tab>` 行为一致；旧版本安装的补全重跑一次
`kc completion install` 即可升级。

## 面向 Agent 的机读契约

`kc` 的另一类调用方是脚本和别的 agent。为此有三条对外契约：**显式声明的机器格式**、**语义退出码**、**运行时自省**。完整取值表与错误 envelope 字段定义见 [`docs/api/references.md`](../api/references.md)，`kc --help` 末尾也直接印出退出码表。

### 机器格式必须显式声明

数据类命令接受 `--json`，它是 `--output json` 的别名；不传任何旗标时输出仍是给人看的表格，**即使 stdout 是管道也不自动切换**（避免静默改变既有脚本的输入）。

```bash
kc issue list --json                 # 等价于 --output json
kc run --all-ready --dry-run --output json   # 计划以 JSON 给出
kc daemon status --json
```

机器模式下 **stdout 只承载数据**：进度、警告、日志（含应用日志的 stdout handler）一律改绑到 stderr，`kc <cmd> --json > out.json` 拿到的就是可 `json.loads` 的单个文档。失败时 stderr 输出一个 envelope：

```json
{
  "error": "not_found",
  "message": "Repository 'keda' is not registered.",
  "suggestion": "kc registry list",
  "retryable": false,
  "exit_code": 3
}
```

`suggestion` 一定是一条可直接跑的下一步命令；调用方只该读 `$?` 与这个 envelope，不要 parse 英文句子。

当前暴露机器格式的命令：`run`、`logs`、`tokens`、`schema`、`issue create`、`issue list`、`worktree path`、`registry list`、`daemon status`、`daemon failures`、`loop list`、`agent list`、`agent presets`、`agent doctor`、`agent lifecycle list`、`agent fallback list`（以 `kc schema --json` 的实际导出为准，新增命令无需改本文）。生命周期持久化写命令（`agent lifecycle set/unset`、`agent preset set`、`agent fallback candidate …`）成功后以 `--json` 回显新视图。

**例外**：`kc ask` 与 `kc deliberate` 的 `--output` 是**输出目录**（文本型参数），不是格式；那里 `--output json` 表示名为 `json` 的目录，两者也都不接受 `--json`。

### 语义退出码

名称列就是失败 envelope 里 `error` 的取值，也与 `kc schema --json` 的 `exit_codes.values` 一一对应——`$?` 与 stderr 不会各说一套。

| 码 | 名称（envelope `error`） | 含义 | 调用方动作 |
|---|---|---|---|
| `0` | `ok` | 请求完成（只读输出同样算成功） | 继续 |
| `1` | `error` | 未归类失败，保持历史语义 | 读 stderr 后重试或升级 |
| `2` | `usage_error` | 旗标/参数组合不成立（互斥、缺目标、非法 lifecycle key） | 修命令，原样重试必然再失败 |
| `3` | `not_found` | 目标不存在：仓库、registry 条目、agent、可执行文件、日志；显式定向的 Issue 读不到或已关闭；启动前门禁发现某阶段解析到的 agent 本机没装（含其预设） | 换目标或跑 `suggestion`；没装的 agent 装回来或 `kc agent setup` 重选 |
| `4` | `permission_denied` | 未授权：GitHub 未认证、仓库被禁用 | 提示人来认证或启用，别静默重试 |
| `5` | `conflict` | 当前状态阻止：`--all-ready` 时同仓 daemon 正在轮询队列、显式定向的 Issue 被存活持有者认领或处于未解除的 `agent/blocked`、workflow 模板文件已安装、loop 条目已存在 | 改名 / 用户明确要求时 `--force` / 先停掉冲突进程 / 按 `suggestion` 走 `kc blocked-continue`（活跃认领的错误会点名持有者 host 与 PID） |
| `10` | `dry_run_ok` | 计划校验通过且未写入任何东西，可直接当 CI 门禁 | 仅在核对计划正文后视为绿灯 |

`10` 只在机器模式下用于 dry-run 成功，人类模式仍是 `0`；`1` 保留给尚未归类的失败，新码只在有明确类别的失败点启用，因此只看「是否非零」的旧脚本行为不变。

### 运行时自省：`kc schema --json`

命令树是唯一事实源——`kc schema --json` 直接从已注册的 Typer/click 应用派生，不维护第二份清单：

```bash
kc schema --json | jq '.commands[] | select(.name=="issue list") | .options[] | {name, type, required, enum, default}'
```

每个参数导出名称、类型、是否必填、枚举取值（`--output` 的 `["table","json"]` 即由此而来）、默认值与示例；顶层同时给出 `exit_codes` 与命令总数。给 agent 写调用代码前先跑它，而不是抄文档。

> **一处例外要记住**：`agent lifecycle set/unset`、`agent preset set`、`agent fallback candidate …` 这些**持久化写命令**的 `--scope` 在导出里显示 `required=False`，因为必填性由命令实现层在使用文件前校验（缺失即以 `USAGE(2)` 退出并给出建议命令），Typer 声明层因此保持 optional——`required` 字段只反映声明层，不反映这条运行期规则。按导出拼调用代码时**必须**照旧带上 `--scope`（repository 还要 `--repo-id`），否则拿到的是退出码 2。

## labels sync 详解

`kc labels sync` 会在目标 GitHub 仓库中创建或更新一套标准化的 issue 标签，作为整个 agent-runner 工作流的状态基础设施。它也会同步 nightly cleanup 使用的
`scope/ci`、`scope/refactor`、`scope/docs`、`scope/deps` 标签。

### 为什么需要同步标签？

`kc` 依靠 GitHub labels 实现任务状态的自动流转：

```
创建 Issue ─┬─（排队）贴上 agent/ready → daemon 自主挑选并认领（换成 agent/running）
            └─（点名）kc run --issue <N> 直接认领：不要求任何状态标签
               ↓
        实现收尾 + 本地验证 → Draft PR（未签核）→ 发布人审材料供预览 → verifier → pre-PR review → agent/supervising
               ↓
        supervisor 通过 → agent/automated-review-passed
                        ├─ 需要人工处理 → 加 human/awaiting-review
                        └─ 获准自动合并 → 进入合并队列
               ↓
        出问题 → 换成 agent/failed 或 agent/blocked
```

没有这些标签，`kc` 无法识别哪些 Issue 正在执行、哪些需要 review；**但"可以被执行"不再等于"带 `agent/ready`"**——就绪标签只是守护进程自主挑选的准入，人显式点名的 Issue 不需要它（定向 run 的把关条件是认领状态，见「显式定向的领取准入」）。

### Workflow label 互斥

六个 AI 执行状态标签（`agent/ready`、`agent/running`、`agent/supervising`、`agent/automated-review-passed`、`agent/failed`、`agent/blocked`）是互斥的 durable workflow labels。runner 在任何状态切换时都会清理其他 workflow labels，只保留目标状态。这意味着：

- 不会同时出现 `agent/running` + `agent/automated-review-passed`
- 不会同时出现 `agent/supervising` + `agent/failed`
- 历史脏状态（如同时贴有多个 workflow labels）会在下一次被处理时自动收敛到单一状态

人工待办标签 `human/awaiting-review` 与 AI 执行状态相互独立：当前策略要求人审时会添加；自动合并获准但 PRD 仍有待人工验收项时，合并队列也会添加。它只表示存在人工待办，不会因为自动合并开关打开就被清除；合并队列确认 PRD 签核完成且文件已归档后清除，策略要求人工审阅的标签则随 Issue 离开自动审查通过状态清除。

旧 `agent/review` 标签不再有自动迁移：review daemon 已随工作流化下线，现在只有状态流转会把 `agent/review` 作为互斥旧状态一并清理。仍单独带 `agent/review` 的开放 Issue 不会被合并队列或工作流自动接手，需要人工改贴 `agent/automated-review-passed`（或按当前状态改贴对应标签）后才能继续推进。

工具路由标签（`agent/codex`、`agent/claude`、`agent/kimi`）、类型标签（`type/*`）等非 workflow labels 不会被清理。发布档位标签 `direct-pr` 也属于这一类：状态流转不会替它"消档"，只有认领者在确认 Draft PR 后显式消费它。

### 标准标签

| 类别 | 标签 | 颜色 | 作用 |
|---|---|---|---|
| **AI 执行状态** | `agent/ready` | 🟢 绿色 | 已进入队列，等待 daemon 自主挑选认领；**不是执行的前置条件**——`kc run --issue <N>` 点名任何 open Issue 都不需要该标签 |
| | `agent/running` | 🟡 黄色 | runner 正在执行首次实现或恢复旧的 runner-owned rework。首次认领由 claim marker 选举裁决，同一时刻只有一个持有者；Supervisor 自己发起的 PR 修复留在 `agent/supervising` |
| | `agent/supervising` | 🔵 浅蓝 | Draft PR 已创建，Supervisor 正在审查、执行 PR branch repair/rebase 或等待外部状态 |
| | `agent/automated-review-passed` | 🔵 蓝色 | 自动总控审查已通过，后续由人审或获准的自动合并策略处理 |
| | `agent/failed` | 🔴 红色 | AI runner 执行失败 |
| | `agent/blocked` | ⬛ 黑色 | AI runner 需要人工介入 |
| | `agent/waiting` | 🟠 橙色 | Issue 依赖未满足，等待上游 closure |
| **人工待办** | `human/awaiting-review` | 🟡 黄色 | 仍需人工审阅 PR 或完成 PRD 人工验收；队列确认签核完成且 PRD 已归档，或 Issue 离开 review 状态后清除 |
| **工具路由** | `agent/codex` | 🟣 紫色 | 指定使用 Codex 执行 |
| | `agent/claude` | 🩵 浅蓝 | 指定使用 Claude Code 执行 |
| | `agent/kimi` | 🩷 粉色 | 指定使用 Kimi 执行 |
| | `agent/pi` | 🟪 紫罗兰 | 指定使用 pi 执行 |
| | `agent/codebuddy` | 🔷 蓝 | 指定使用 CodeBuddy Code 执行 |
| | `agent/qoder` | 🟠 橙 | 指定使用 Qoder 执行 |
| | `agent/opencode` | 🩵 天蓝 | 指定使用 OpenCode 执行 |
| **来源标识** | `source/prd` | 🔵 深蓝 | Issue 关联了仓库内的 PRD 文件 |
| **异步讨论** | `agent/deliberate` | 🩶 浅灰 | 复杂需求先走 Issue 评论区异步讨论，收敛后换 `agent/rework-prd` 落地 PRD |
| **发布档位** | `direct-pr` | 🟠 橙 | 一次性直发声明：任何认领方（其他机器、批量队列、daemon）认领后读到它就把该 Issue 解析为直发档。**不是 workflow 状态标签**，发布确认后被认领者消费删除；见下节「Issue 上的 `direct-pr` 标签」 |
| **Issue 自动合并授权** | `auto-merge` | 🔴 红 | 对任意 Issue 显式授权进入自动合并队列；不要求 PRD，也不跳过正常验证、PR checks 或 PRD 人工验收；见下节「通用 Issue 自动合并」 |
| **PRD 自动合并授权** | `prd-auto-merge` | 🔴 红 | 对单个 PRD 显式授权自动合并；只跳过独立 verifier，其他仓库验证、PR checks 与分支保护照常；见下节「单 PRD 自动合并」 |
| **任务类型** | `type/feature` | 🔵 | 功能需求 |
| | `type/refactor` | 🟣 | 代码重构 |
| | `type/bug` | 🔴 | Bug 修复 |
| **队列状态** | `status/backlog` | 🩵 | 待办/未开始 |
| **Nightly cleanup 范围** | `scope/ci` | 🟣 | CI 失败修复 |
| | `scope/refactor` | 🔵 | 重复代码合并 |
| | `scope/docs` | 🟢 | 文档与 MkDocs 同步 |
| | `scope/deps` | 🟡 | 依赖升级 |

> 可覆盖名称的标签可在全局 `config.toml` 或目标仓库 `.kedacode.toml` 的
> `[agent_runner.labels]` 段自定义；`type/*`、`status/backlog`、`source/prd` 和 `scope/*`
> 使用固定名称。

### 使用示例

```bash
# 同步当前目录对应的仓库
kc labels sync

# 同步指定路径的仓库
kc labels sync --repo /path/to/target-repo

# 同步指定配置仓库
kc labels sync --repo-id keda
```

首次使用 `kc` 时只需执行一次，后续标签会自动复用。

## Issue 依赖门禁（Dependency Gate）

当多个 Issue 之间存在先后依赖关系时（例如 B 组必须等 A 组全部合并），可以使用依赖门禁实现自动调度，无需人工盯着上游 PR 合并后再给下游 Issue 打 label。

### 基本原理

写入认领评论前会比较排队时和当前的依赖声明。本仓编号或跨仓引用有增删、替换，或执行顺序有变时，本轮跳过，下一轮按新声明重新判断。只修改说明文字不会触发跳过。

看板把可核实的公开上游分别列在依赖图、列表和详情。同号任务按完整地址区分。图中点击上游打开 GitHub，选择下游查看条件和阻塞原因。快照时间见刷新控件。受限来源合并为一个匿名节点。看板快照不提供领取授权。

### 跨仓交付依赖 {#cross-repository-delivery}

先把消费仓库和来源注册到本机并启用。只由机器管理员在全局注册表文件旁的 `delivery-sources.toml` 授权。禁止提交该文件。以消费方 beta 等待一个公开来源为例，字段值须替换为实际 GitHub 节点 ID 和目标分支。

```toml
[[sources]]
consumer = "beta"
repo_id = "alpha"
slug = "org/alpha"
node_id = "REPLACE_REPOSITORY_NODE_ID"
base = "main"
reviewers = ["REPLACE_USER_NODE_ID"]
```

```bash
kc issue create tasks/pending/sample.md --repo-id beta --no-ready --depends-on-delivery 'https://github.com/org/alpha/issues/17 condition=accepted'
kc issue dependencies set 24 --repo-id beta --depends-on-delivery 'https://github.com/org/alpha/issues/17 condition=accepted'
```

每个来源重复一次参数。跨仓默认经主线（`via-main`）等待合入/验收；仅在来源授权项显式开启 `allow_stack` 且任务显式选择单个跨仓 Stack 时才允许先试用开放候选 PR（见下方[跨仓候选试用](#cross-repo-candidate-stack)）。默认 `merged` 要求完成的 Issue 仅关联一个合入授权目标分支的 PR，且具有完整合入 SHA。仅关闭、取消、仓库身份漂移、环路、限流或不能核实的情况继续等待。`accepted` 另需授权人于关闭及合入后在上游 Issue 独立发表 `/kc-accept <完整合入 SHA>`。编辑、版本不符或后续 `/kc-revoke <完整合入 SHA>` 使确认失效。只处理最后 100 条评论，未找到就等待。该确认只用于判断依赖。依赖满足不会授予排队、执行或合并权限。

#### 让任务等待发布和部署 {#delivery-readiness}

例如，beta 需要 alpha 的 v2.1.0 已验收并发布，stage 的全部后端副本已切换到该版本，且数据结构版本为 2。将下列一行放在 PRD 的 `Delivery Dependencies` 小节，并设置 `Gate type: hard` 与 `Sequence: via-main`。

```markdown
- Depends on tasks/issues: https://github.com/org/alpha/issues/17 condition=accepted released(tag=v2.1.0) deployed(environment=stage,version=v2.1.0) custom(name=schema-ready,expected=2)
```

创建和编辑时也可将冒号后的一整条边用单引号包住传给 `--depends-on-delivery`。每条边一个参数。机器输出中的 `deliveries` 使用同样的文本格式。默认要求合入。附加条件按上例顺序书写，可分别省略，最多 8 个不同名称的 custom，按名称排序。版本区分大小写，发布和环境版本必须一致。未知名称、重复或冲突声明会阻止创建。旧版通过额外的等待标记停住，不要手工删除这些标记。

- `released(tag=v2.1.0)` 要求非草稿、非预发布的同名 GitHub Release，且与独立读取的 Git 引用一致。只需要 Git 标签时写 `released(tag=v2.1.0,source=tag)`。逐层解开注解标签，超过 16 层或最终对象不是 Commit 时等待。注册表旁的 `delivery-pins` 按仓库节点和标签固定首次核验通过的最终提交。同名标签移动后须恢复原提交或改用新版本。
- `deployed` 读取运行中的副本。环境、服务、仓库节点、精确版本和提交必须全部匹配。默认要求合入提交，若构建使用其他提交，维护者须从可信构建记录核实后，在对应来源登记版本到两个提交的固定映射。流水线成功和 HTTP 健康状态均不足以放行。
- `custom` 只比较指定路径的整数或字符串，按文本精确相等判断。任务不能提供 URL、凭据、脚本或字段路径。

维护者在前述 `[[sources]]` 下追加本机配置。下例中的示例 IP 不可用于真实服务。以部署管理员核实的地址替换，主机名仍用于 TLS 校验。非公网地址须逐项显式允许 `allow_private = true`。不支持任意主机、明文 HTTP、URL 内的凭据、查询串或重定向。可选 `token_env` 只引用受信任进程环境中的只读令牌，不能将其值写入任务。私有 CA 可用 `ca_file` 指定绝对路径。

```toml
[sources.environments.stage]
url = "https://stage.example.org/versions"
address = "192.0.2.10"
service = "backend"
field = "replicas"
timeout = 5
freshness = 60

[sources.checks.schema-ready]
url = "https://stage.example.org/schema"
address = "192.0.2.10"
field = "schema.version"
token_env = "STAGE_SCHEMA_READER"

# 仅异构建时登记，替换为真实的完整 SHA。
# [sources.builds."v2.1.0"]
# merge = "1111111111111111111111111111111111111111"
# commit = "2222222222222222222222222222222222222222"
```

两个端点分别返回下列 JSON。请使用每次实际观测的带时区时间和完整副本列表。只有 HTTP 200、JSON 正文不超过 64 KiB、观测未过期才参与判定。默认最长 5 秒，默认新鲜期 60 秒，最长 3600 秒。

```json
{"observed_at":"2026-12-30T12:00:00Z","replicas":[{"repository_id":"REPLACE_REPOSITORY_NODE_ID","environment":"stage","service":"backend","version":"v2.1.0","commit":"1111111111111111111111111111111111111111"}]}
```

```json
{"observed_at":"2026-12-30T12:00:00Z","schema":{"version":2}}
```

单次队列扫描内按来源、环境、提交、版本、配置和凭据复用检查结果。认领、恢复和发布前重读。HTTP 429 和 503 遵守 Retry-After，缺省 60 秒，其他读取故障退避 5 秒。退避只在当前进程有效。公开边的本机详情显示安全的等待原因和复查时间，实际轮询还受 daemon 调度影响。远端等待评论只显示通用提示。先暂停受影响的任务再撤销绑定，恢复服务或登记后重新核验。随时可运行 `uv run python tests/support/workflow_delivery/readiness_replay.py` 在 macOS 的独立临时双仓复测，需本机 Git、gh、jq、OpenSSL 3 和项目虚拟环境。该脚本使用 POSIX 进程组，仅供本地开发验证。

私有来源在授权表同一项追加 `alias`（随机 32 个小写十六进制字符）、`issue`（正整数）和可选的 `private_terms`（禁止公开的文字数组）。PRD 与命令中只写 `restricted:<别名> condition=accepted`。不得在标题、正文、附件、日志中写真实标识。对受限绑定启用前请先排查历史材料。撤销授权应移除绑定，刷新看板并独立复查在途任务。未核实的依赖不会放行。显式删除或替换旧跨仓边时使用 `kc issue dependencies set 24 --repo-id beta --clear-deliveries` 并在同一命令中列出所有要保留的依赖。回退旧版前暂停相关任务，新标记配有旧版等待保护。

依赖门禁采用 **PRD 结构化依赖声明 + KedaCode materialized marker/label** 的无状态方案：

- PRD 中包含工具无关的 `Delivery Dependencies` 小节
- `kc issue create` 将 `Gate type: hard` 的依赖物化为 Issue body 中的 `<!-- kc:depends-on ... -->` marker
- runner 每次轮询时实时查询 GitHub 状态：依赖未满足时跳过领取、叠加 `agent/waiting` label 并写等待 comment
- 依赖未满足的 ready Issue 不消耗本轮的领取额度；runner 会继续扫描后续 ready Issue，直到找到可领取任务或扫描窗口耗尽
- 本仓 Issue 上游全部 closed 后，下一轮轮询自动移除 `agent/waiting` 并正常领取；此旧语义不能用于跨仓 `via-main` 依赖

### 跨仓候选试用（显式跨仓 Stack） {#cross-repo-candidate-stack}

显式跨仓 `Sequence: stack`（`--sequence stack` 配合跨仓 Issue URL，marker 形如 `<!-- kc:depends-on https://github.com/org/alpha/issues/17 condition=merged mode="stack" -->`）允许下游在**上游候选 PR 尚未合入**时提前开发，但**只把「可开发」与「可交付」分开判定**：

- **默认仍等合入**：跨仓 URL 未指定策略时默认 `via-main`，不会因单个引用自动 stack。`gate_type` 仍需为 `hard` 才会写入依赖 marker。
- **单来源与唯一 PR**：一条声明最多一个跨仓 URL 引用（多候选拒绝）；来源项必须设 `allow_stack = true` 和非空 `stack_config_version`。候选 PR 必须在来源 Issue 的关联关闭 PR 中**唯一**且 `OPEN`，目标分支等于 `source.base`、目标仓库节点 ID 匹配、`headRefOid` 为非零 40 位十六进制提交号。默认只接受同仓 PR；fork PR 必须列在 `approved_forks` 中。声明图含自环、间接环或超过读取预算一律等待。下游本地 `#N` 附加依赖仍按常规关闭条件独立判定。
- **下游 Git 基线不变**：下游 worktree 从自身目标分支（beta 的 `main`）创建工作树，不做跨仓 git rebase，也不把上游分支检出到下游分支。

机器管理员在 `delivery-sources.toml` 中配置候选授权与受信任准备参数（`delivery-sources.toml` 始终只放在全局注册表旁，不提交进仓库）：

```toml
[[sources]]
consumer = "beta"
repo_id = "alpha"
slug = "org/alpha"
node_id = "REPLACE_REPOSITORY_NODE_ID"
base = "main"
reviewers = ["REPLACE_USER_NODE_ID"]
allow_stack = true
stack_config_version = "stack-cfg-v1"
# 可选：离线或私有镜像测试时覆盖 fetch/checkout 远端；默认 https://github.com/<slug>.git
git_remote = "https://github.com/org/alpha.git"
approved_forks = ["trusted-fork-owner/alpha"] # 可选
# 可选：默认覆盖全部四种消费者；可按来源裁剪
stack_consumers = ["python", "npm", "service", "cli"]
stack_python_project = "."          # 含 pyproject.toml 的相对目录（默认 "."）
stack_python_import = "candidate_pkg" # 隔离 venv 内导入模块名（python 消费者必填）
stack_npm_project = "npm"            # 含 package.json 的相对目录（默认 "."）
stack_service_entry = "service.py"   # 相对源码根的服务脚本（默认 "service.py"）
stack_cli_entry = "cli.py"           # Python CLI 入口相对路径（默认 "cli.py"）
stack_cli_name = "candidate-cli"     # 子进程 PATH 中命令名（默认 "candidate-cli"）
```

四类适配器契约（全部在任务工作树 `.agent-runner/cross-repo-candidate/runs/<代数>-<head>/` 下执行）：

- **Python**：用本机 `uv` 以 `uv build --wheel --no-build-isolation --offline` 构建 wheel，再以 `uv venv` + `uv pip install --no-index` 安装到任务专属 venv（无 system-site-packages）。消费证明来自隔离模式 `python -I` 实际 `import` 后得到的 `__file__` 与 `CANDIDATE_MARKER`（缺省回落 `__version__`），并记录 wheel SHA-256。
- **npm**：用真实 `npm pack` 生成 tarball（记录 SHA-256），再以 `npm install --prefix <任务目录> --ignore-scripts --offline` 安装到任务专属目录。工作树 `node_modules` 只包含指向该任务目录逐包的符号链接（写入 worktree 的 `git info/exclude`，不链接主检出整个 `node_modules`、不改下游 `package.json` 或锁文件）。消费证明取 `require.resolve` 的真实路径与 `MARKER`。
- **回环服务**：以 `<任务venv>/bin/python <源码>/service.py --host 127.0.0.1 --port {port}` 在动态端口启动独立进程组。只接受 `127.0.0.1` 监听且 `psutil` 核对 socket 属于该进程组；`/health`（可用 `stack_service_health` 改）返回 JSON `marker`（或纯文本标识）。随后再从子进程环境真实请求一次该 URL 记录消费标识。
- **CLI**：在任务目录生成只指向本次环境的包装脚本并把它放在子进程 `PATH` 最前（不修改全局安装或日常 `kc`/daemon）。以 `command -v` 核对实际可执行文件路径并运行 `--version` 读取标识，同时记录源脚本摘要。

构建、探针、服务、Agent 和验证命令均使用操作系统隔离。当前仅支持具备隔离能力的 macOS 宿主和离线 Agent，详见[跨仓候选进程隔离](candidate-process-isolation.md)。

生命周期与安全边界：

1. **租约与报告**：每次绑定记录 `lease_id`、任务完整 Issue URL、下游分支、工作树路径、源仓库节点 ID、PR 号、`head_sha`、`stack_config_version`、递增 `generation` 与受管服务凭证（pid、pgid、进程创建时刻、argv）。报告落在 `.agent-runner/cross-repo-candidate/`（已被 git 忽略），每次验证结果绑定当时的下游 `HEAD` 与 tree。
2. **漂移与恢复**：每次准备、恢复、提交代理和发布前核对远端候选 `headRefOid`（同时 `git ls-remote` 核对远端分支指针）与配置版本。发现 head 漂移先冻结旧报告（归档副本 `status="frozen"`、`checks_passed=false`，清空子进程环境），再按新提交重建新代数租约；提交前漂移则直接抛出暂停异常，**在 `git add` 之前**停住，保留暂存区、commit-request 与未提交文件。崩溃恢复先核实租约归属与进程创建时刻/进程组/argv，只停身份完全匹配的自有服务，绝不按进程名杀进程；`pid` 被同名无关进程复用或租约被替换时拒绝发信号、拒绝接管并暂停。
3. **上游取消/拒绝合入**：上游未合入关闭（`NOT_PLANNED` 或无有效合入）时依赖判定不再放行；daemon 等待分支、定向 `kc run`（含上次失败遗留 `agent/failed` 的跨仓栈任务）与新进程恢复会收敛自有服务、将租约/报告置为 `cancelled` 并保留未提交改动与 `agent/waiting` 标签，不调用 Agent、不交付。
4. **正式来源与交付门禁**：上游合入（squash/rebase 解析到真实 `mergeCommit.oid`）后，`evaluate_dependencies` 进入正式复验路径：确认合入提交在远端目标 base 分支可达后，在独立正式运行目录重新构建四类消费者并跑下游 `verification_commands`，同时检查下游相对其基线的 diff 不含候选临时路径、候选 head 地址或任何依赖锁文件改动。只有报告为 `mode="final"`、`status="final_verified"`、`checks_passed=true`，且当前 `HEAD`/tree、工作区干净度、上游 `merge_sha`、远端 base 最新指针全部与记录一致时，`recheck_publication` 才放行。该门禁统一挂在 `recheck_publication`、`push_changes` 和 `create_draft_pr` 底层出口以及合并队列 rebase 前，因此正常发布、WIP checkpoint 草稿 PR、review/supervisor 修复推送和合并队列都无法凭候选绿灯推送或合并。候选阶段暂停统一进入 `agent/waiting`（保留 `agent/ready` 供重评），不占用 `agent/failed`。
5. **停用办法与临时资源释放**：把来源项 `allow_stack` 改为 `false`（或移除该授权来源）后，下一轮依赖评估/准备/提交核对立即失败关闭并停止已绑定的自有服务，已写业务代码与未提交改动保留在工作树。需要立即清理临时环境而不动下游文件时，可调用 `backend.core.use_cases.cross_repo_candidate_runtime.cleanup_candidate_owned_environment(worktree_path)`（只停止身份核实的自有服务并删除状态目录 `runs/` 下的代数子目录，租约转为 `cleaned`）。

服务回收的身份核对与超时处理见[回环服务进程的身份与回收](#candidate-service-identity)。

平台与隐私限制：候选服务的进程组清理依赖 POSIX `os.killpg`/`setsid`，进程组清理可用于 macOS 与 Linux。跨仓候选还需要独立的文件与网络隔离，Linux 和 Windows 目前等待。该进程组能力只用于进程归属与精确清理，不限制宿主文件或网络访问。候选来源必须由授权表绑定到可核实提交，fork 必须显式批准；来源授权表达的是仓库信任，不是运行时沙箱。受限 `restricted:` 别名规则与 `protect_publication` 脱敏保持不变；`stack_consumers` 外部请求数与准备耗时记录在报告中（离线构建默认 `external_requests=0`，不外推未测量的规模收益）。

本地隔离复现（仅对临时样例仓库执行，不触碰日常账号或队列）：`tasks/evidence/P1-FEAT-20261228-032712-cross-repository-stack/scripts/` 下提供自终止脚本 `run_rv_1.py`、`run_rv_2.py`、`run_rv_3.py`，用 `uv run --no-sync python <脚本路径>` 运行；脚本内部启动真实 `kc daemon run --repo-id beta` / `kc run --repo-id beta --issue ...`，使用独立 `HOME`、注册表、本地 git 裸远端和临时传输替身，结束后自动回收本次进程与临时目录。结果记录在同目录的 `rv-1*`、`rv-2*`、`rv-3*` 文件与 `human-review-checklist.html`。

### PRD 中的 Delivery Dependencies 语法

在 PRD 中添加如下小节：

```markdown
## Delivery Dependencies

- Depends on tasks/issues: #42, tasks/pending/P2-FEAT-20260527-190923-prd-from-issue.md
- Gate type: hard
- Sequence: via-main
- Notes: 等待上游 API 改造完成
```

依赖小节支持 `## Delivery Dependencies` 单层标题，也支持 PRD 模板使用的
`## 8. Delivery Dependencies` 外层标题加 `### Delivery Dependencies` 子标题。
解析器按匹配标题的级别确定边界：更低级标题仍属于该小节，遇到同级或更高级标题才结束。
围栏代码块（``` / ~~~）里的内容是示例，不参与字段解析，也不会被当成第二个依赖小节；
声明必须写成小节里的普通列表项。
每份 PRD 应只声明一个依赖小节；重复小节若包含额外依赖，`kc issue create` 会报错并停止，避免遗漏后续依赖。
`Depends on tasks/issues` 声明非 `none` 内容却没有解析到依赖引用时（例如依赖标题拼写错误），
`kc issue create` 会报告 PRD 路径并在创建 Issue 前失败；该检查只看解析器没有覆盖到的正文区域，
因此小节外的散文或围栏示例不会误拦。

字段说明：

| 字段 | 说明 |
|---|---|
| `Depends on tasks/issues` | 上游 Issue 编号或 PRD 引用；Issue 支持 `#N` / `N` 和完整 GitHub Issue URL（URL 可追加 `condition=merged` / `condition=accepted`，缺省为 `merged`），PRD 支持 repo-relative 路径或 `tasks/` 下唯一文件名/文件 stem，多个用逗号/分号或 Markdown 子列表分隔；引用后可以追加说明文字，解析器只提取引用 token |
| `Gate type` | `hard` = 阻塞门禁；`soft` = 仅文档信息，不阻塞；`none` = 不生成依赖 marker |
| `Sequence` | 未填写时，单个本仓上游默认 `stack`、多个本仓上游或含跨仓 URL 时默认 `via-main`；`via-main` = 等上游合并进主线后再开工；本仓 `stack` = 直接基于上游分支开工（需 `Gate type: hard`，且只允许单个本仓上游）；跨仓 `stack` = 显式试用授权来源的开放候选 PR（需 `allow_stack`，只允许一个跨仓引用，交付前必须按合入来源重验） |
| `Notes` | 自由备注 |

#### 排序策略（`Sequence`）

`Sequence` 是**工具无关**的排序意图；keda 的 runner 把它翻译成自己的行为，不使用 keda 的项目里该字段合法但惰性。

- **`via-main`**：下游等上游 Issue 关闭（即上游已合并进 base），再从**刷新过的** base 分支 fork。为消除"本地 base 落后导致下游看不到上游改动"的静默缺口，runner 在建 worktree 前会 `git fetch <remote> <base_branch>`，并优先从 `remote/base_branch` 这个远端跟踪引用 fork；fetch 失败时保守回退到本地 base 并告警。
- **本仓 `stack`**：下游在**上游分支就绪**（`issue-<上游>` 已有 open/merged PR）后即放行，worktree 从上游分支 `issue-<上游>` fork（跨仓 `stack` 不 fork 上游分支，见[跨仓候选试用](#cross-repo-candidate-stack)）（**先 `git fetch` 刷新该上游分支**，取远端跟踪引用；仅当 fetch 失败但本地分支存在时才回退本地，两者都没有则 fail fast），从而保证下游包含上游尚未合并的改动。
  - 依赖门禁据此改用"等待上游分支就绪"，与等待 Issue 关闭不同。
  - 合并队列**不会**在中途合并 stack 链上的下游 PR（否则 rebase 到远端 base 会破坏"叠在上游"的基础）；等上游合并后，合并队列把下游 PR 的 base 重指到主线（收敛），再走既有 rebase + 合并。
  - **前置条件**：`stack` 只在 `Gate type: hard` 时物化 marker（`Gate type: none`/`soft` 会被静默忽略，等同 via-main）；且只支持**单个**上游，声明多个上游时 `kc issue create` fail fast（DAG 不在范围内）。
  - **收敛的已知代价**：keda 以 squash 合并上游，收敛时下游 `git rebase` 到 main 需要处理"上游提交已被 squash 进 main"的情况（多数被识别为空提交丢弃，但 base 同一区域被改动时仍可能冲突，冲突走既有 agent 解决路径）。这是被接受的复杂度，不是无代价的平移。

创建或更新依赖时，`kc issue create` 和 `kc issue dependencies set` 在未指定策略的情况下，按最终去重后的上游数量选择默认策略：单个为 `stack`，多个为 `via-main`。创建时也会采用 PRD 中已声明的 `Sequence` 或 `stack` marker。显式选择 `stack` 时，多个上游会报错。

PRD 正文中的显式依赖 marker，以及 `Delivery Dependencies` 的 `Depends on tasks/issues` 字段，创建时都会保留 GitHub Issue 完整链接和逐边 `condition=merged` / `condition=accepted`；同一字段可混写本仓 `#N` 与跨仓 URL，列表项也受支持。链接或紧随其后的条件可单独用反引号包裹。跨仓引用请使用完整 GitHub Issue URL。所有者和仓库名不能是路径段 `.` 或 `..`，编号只接受 ASCII 数字，避免将不同地址误认成同一任务。未指定主机的 `owner/repo#N` 简写会阻止创建或领取，不会按本仓编号解析。多个地址请用逗号、分号或分行列表隔开。同一项后面用空格再写本仓编号（如 `#17 #18`）或跨仓地址，或依赖编号超出整数转换限制时，会阻止创建。隐藏标记中的超长编号会让当前任务等待，不中断其他任务的调度。混写时，未知来源 URL、非 Issue 链接、孤立条件和写成 `condition =accepted` 的条件都会阻止创建，避免仅按本仓编号开工。编号后有非法字符、条件为空、同一链接重复指定条件或同一来源条件冲突时创建失败。调度时，marker 中的未知来源链接、孤立或重复条件均会阻止领取，链接片段也不会被当成本仓编号。跨仓引用默认 `via-main`；显式 `stack` 且来源 `allow_stack` 时，开发期评估授权读取端核实的开放候选 PR 快照，合入后转入正式来源复验路径，交付阶段仍只接受已满足合入/验收条件且完成正式来源重验的记录。仓库、任务、目标分支必须匹配，合入提交须有完整 SHA。accepted 还要求有效人审记录与该 SHA 一致。授权端还须提供完整直接依赖，包括按来源仓库限定的本仓编号。只有已核实的空列表才表示没有上游。评估时按路径检查环路，同一任务只读取一次，逐边复核放行条件。遇到环路、依赖不明或单次评估需要读取超过 32 个不同任务时保持等待。跨仓声明不受支持或证据未通过时立即等待，本轮不再查询混合声明中的本仓任务和分支，以免限流后继续消耗额度。等待评论隐藏来源。交付流程在写入认领评论前回读一次本仓工单，工作流标签检查和依赖复核共用这份快照。即使排队时没有跨仓依赖，若此时发现新加的跨仓声明，也会跳过本次领取，留待重新评估。若队列授权或依赖声明变化、人工接管、验收失效，则跳过本次领取。解除阻塞时也复核当前跨仓证据。缺少本机授权时保持等待。

发布、部署和命名检查详见[让任务等待发布和部署](#delivery-readiness)。缺少授权时保留条件并等待。

例如 `- Depends on tasks/issues: #17, https://github.com/acme/alpha/issues/17 condition=accepted` 会在新 Issue marker 中保留本仓 `#17` 和跨仓 alpha `#17` 两条不同来源；无条件 URL 使用 `merged`。PRD 和隐藏 marker 都拒绝用冒号指定条件。漏写等号的 `condition accepted` 或单独的 `condition` 会阻止创建或领取，避免把验收要求降为合入即可。隐藏 marker 必须完整闭合，链接直接写 URL。用尖括号包裹链接或漏写结束符会阻止领取，即使同一正文另有有效标记。隐藏 marker 只接受纯文本条件，不能用反引号包裹。回读隐藏 marker 时，孤立的 `condition` 或等号前有空格的 `condition = accepted` 会阻止放行，修正为 `condition=accepted` 后再检查。这只证明声明被创建并保存，不代表跨仓来源已获授权或满足放行条件。

读取已有 Issue 的依赖 marker 时，`mode="stack"` 表示 `stack`（如 `<!-- kc:depends-on #42 mode="stack" -->`）。省略 `mode` 的 marker 始终按 `via-main` 解析，即使只有一个上游。

PRD 引用只在 `kc issue create` 发布时解析，不会原样写入 Issue body。解析规则：

- 引用 PRD 已包含 `- GitHub Issue: .../issues/N` 时，物化为 `#N` 依赖 marker。
- 引用 PRD 还没有 Issue link 时，命令 fail fast，并提示先创建上游 Issue（`kc issue create` 会把 Issue 链接回写进 PRD），或改成明确的 Issue 编号。
- 无依赖时可以留空或写 `none`。

> 任务组依赖已移除：PRD 里出现旧版 `Group` / `Depends on groups` 字段会让 `kc issue create` 直接报错（不再静默忽略），请改用 `Depends on tasks/issues` 下的 Issue 编号。归档 PRD 保留旧格式，仅在重新用于建 Issue 时会失败。

### CLI 参数覆盖

即使 PRD 中没有写依赖，也可以在 `kc issue create` 时显式指定：

```bash
# 声明依赖上游 Issue #42 和 #43
kc issue create tasks/pending/foo.md --depends-on 42 --depends-on 43
```

CLI 参数与 PRD 声明会**合并去重**，CLI 参数优先级最高。

### runner 行为

- 无 `kc:depends-on` marker 的 Issue：行为与改动前完全一致（零破坏）
- 依赖未满足：`agent/ready` 保持，叠加 `agent/waiting`，写 comment 说明阻塞原因
- 依赖满足：自动移除 `agent/waiting`（若有），正常进入领取流程
- 上游出现 `agent/failed` 或 `agent/blocked`：等待 comment 中会点名该上游 Issue，提示 operator 干预
- 连续多轮 blockers 不变时只有一条 comment（按 blockers 集合去重）
- `--dry-run` 模式下打印等待原因但不写任何 GitHub 状态

### 状态流转补充

```text
agent/ready + 依赖未满足 → agent/waiting（跳过领取）
agent/ready + 依赖满足   → 移除 waiting（正常领取）
agent/waiting              → 上游 closed → 自动放行
```

依赖判定完全无状态：每次轮询现查现算，依据 GitHub 实时状态，不引入本地缓存。

## 中断恢复（worktree rebase 卡死）

runner 在 rebase 中途崩溃或被中断（例如 post-PR supervisor 正在把 PR 分支
rebase 到最新 base 时进程退出），会把 Issue 的 worktree 留在 **detached HEAD +
未完成 rebase** 的状态：分支 ref 仍指向原 tip，但 worktree HEAD 停在 base 上。

- **自动重新认领**：下一轮轮询发现仍是 `agent/running` 的 Issue 时，除了「有可发布
  的干净本地 commit」外，也会检测 worktree 是否处于 mid-rebase / detached 状态。命中
  即进入恢复路径，由 `_ensure_worktree_branch` 治愈：优先 `git rebase --continue`；
  有冲突则让 agent 解决并续跑；超过配置的修复次数才回退 `git rebase --abort` 并重挂
  分支。治愈后照常复用已有 commit 完成发布。
- **并发互斥**：恢复路径在动任何 git 之前先获取 **per-worktree 原子认领锁**
  （`.agent-runner/blocked-claim.lock`，与 blocked 恢复共用同一把锁），确保不会有两个
  runner 同时 rebase/发布同一个 worktree。抢锁失败的 runner 记一条日志后跳过本轮。
- **死进程接管**：锁文件记录持有者 PID；若持有者已退出，下一个 runner 会自动夺锁，
  从而接管被中断的工作。

> 局限：认领锁基于 PID 存活判断，对「进程仍在但已放弃该任务」的情形无法自动接管；
> 这类现在由崩溃对账的 `reclaim_ttl_seconds`（claim 老化）兜住，见下一节。

## PR 修复后的验证证据

修复开始时，runner 记下原 PR 和可上传文件的内容摘要。成功推送后，只有本轮新增或内容改变的
材料才会触发刷新。仅删除文件、改动隐藏文件、更新缓存或原样保留旧材料都会跳过。
证据分支保留完整文件供重放，普通评论和结构化评论只展示本轮更新的材料。

上传前和评论前，runner 都会重新读取开放 PR，核对编号、来源分支和本次推送的提交 SHA。
目标已变或读不到时跳过评论。普通上传或评论失败会留下告警，已推送的修复和原有审查条件保留，
也不会额外消耗修复额度。失去认领的执行器仍须退出。

恢复中的普通修复由共享修复路径发布一次证据；外层只为 rebase 操作保留原有刷新。首次
发布与手动证据恢复仍沿用各自入口。证据评论用于查看本轮材料，不代表验证、checks 或人工
签收已经通过。

## 崩溃对账与 Agent 会话续传（daemon 死亡后的僵尸 attempt）

硬中断（`kill -9`、OOM、机器重启）不会把 Issue 从 `agent/running` 退回，而 daemon 只认领
`agent/ready`，所以"本机认领、进程已死"的僵尸 attempt 过去会永久卡死。现在 daemon 每轮 tick
开头（Phase -1，早于审议与领取）先做一次崩溃对账。

收到 `SIGTERM` 时，daemon 先设置进程级停机标记，再终止在途 agent 进程组。等待进程退出期间，工作线程把因停机产生的实现、修复、验证、pre-PR review、verifier 或 closeout 中断直接作为取消处理：不写失败评论、不改 Issue 标签、不消耗恢复预算，并保留 `agent/running`。如果处理期间已明确发现需要人工处理的权限、依赖或 Issue 阻塞，仍照常记录为 `agent/blocked`。daemon 退出后重启时，Phase -1 崩溃对账按下述规则续传或重新入队。`SIGKILL` 等无法运行停机处理器的硬中断继续由同一崩溃对账处理。

daemon 启动验证 GitHub 登录失败时，若认证请求的响应头同时确认 REST 余量为零、重置时间在一小时内，进程等待到重置后再核验一次。真实认证失败仍退出，不跳过登录检查。

托管 daemon 正常停止后，只有本机 PID 已退出、机器编号及仓库相符、认领时间落在该次进程生命周期内且停止时租约仍有效，才标记为 `managed_stop`。该次对账用序号 0，不消耗普通崩溃恢复次数。强杀、PID 复用、其他仓库或过期租约仍执行原预算。工作流自身的尝试上限、人工接管与写入安全检查仍然有效。

内置交付图在 PRD 收尾时中断，仅当同一轮紧邻的检查已通过、工作树内容与该检查摘要一致、提交及执行身份未变化时，才能接续原 PRD 节点。认领前后均核对工作树。改动过的现场保留待核对，不重放提交或发布。接续和首次执行使用相同的 PRD 基线读取路径，从 Issue 发布修订或匹配的认领快照读取，不能用工作树中的当前清单代替。

判定复用现有证据，不引入心跳表 / 租约库等第二状态源：

| 证据源 | 取法 |
|---|---|
| 本机活跃 attempt 状态 | Issue 上最近一条 claim 标记（`<!-- kc:claim host= pid= started_at= agent= -->`）与该 PID 是否存活 |
| Issue label | 是否仍是 `agent/running`（已关闭、已改别的状态一律不碰） |
| Issue comments | attempt history 用于恢复预算；生命周期 marker 用于识别尚未完成的 post-PR 返工 |
| worktree 现场文件状态 | `kc worktree path` 可得、目录存在且 `.git` 指针仍在 |

处置出口**恰好三个**，每个都写一条 `## Stale Attempt Reconciled` comment，四要素齐全（中断时间 /
中断原因分类 / 处置结论 / 依据），表格风格与既有 Attempt History 一致：

1. `resume-session`（续传恢复）：worktree 完好 + 上轮 agent 声明了续传能力 + worktree 里留有
   session 记录 → 普通实现任务回 `agent/ready`，下一轮 claim 直接续上原会话。
2. `re-enqueue`（重新入队）：上述任一条件不满足（agent 不可识别 / 不支持续传 / 无会话记录）→
   普通实现任务回 `agent/ready`，全新会话重跑。如果 comments 中仍有未消费的
   `post_pr_rework_requested` marker，则保留 `agent/running`，下一轮按返工路径执行，
   不重新启动普通实现。

   标签直发（`direct-pr`）在首次实现时中断且无法续接会话，若原进程已退出、认领与直发轮次一致、工作树归属和分支匹配、HEAD 仍为原提交且没有本地改动，系统会检查发布记录和未决外部操作。确认尚未进入发布且没有未决写入后，在同一事务中取消原交付主图和提交子图，再将 Issue 放回队列。历史尝试仍保留未知结果。工作树有修改、发布结果不明或任一运行仍被占用时保留待核对，不自动重跑。普通交付仍优先接续原节点。
3. `mark-failed`（判失败）：worktree 不可解析（路径不存在或 `.git` 指针丢失，重跑只会在坏目录上
   白跑一轮），或跨进程恢复预算已耗尽（复用既有 `runner.max_recovery_attempts`，不新增预算键）。

`skip` 不是出口而是"不触碰"：claim 来自别的机器、或进程仍存活且 claim 未过 `reclaim_ttl_seconds`，
一律原样保留——宁可漏对账，也不把健康任务重新入队造成双跑。

会话记录只由**可续传的工作会话**（实现 / fix / recovery）写入。独立 verifier 虽然复用 `run`
模板，但它的 verdict 靠重跑产生、永不续传，因此不写这条记录：写进去既会把主实现会话覆盖掉
（下一轮续错对象），又会把已提交的 worktree 弄脏，使「verifier 不得改动已提交代码树」的门禁
永远无法通过。

对账动作幂等：comment 末尾带隐藏标记 `<!-- kc:reconcile hash="<16hex>" seq="<n>" -->`，hash 覆盖
Issue / 主机 / PID / 中断时间 / agent / 处置结论 / 是否仍有返工（不含 seq）。同一判定重放时零新增 comment；若上次
是在"comment 已写、label 未改回"之间被打断（写序固定为**先 comment 后 label**），重放会补齐那次缺失
的 label 写回而不再评论一次，因此不存在永久半完成态，也不会并发领取同一 worktree。

会话续传的实现分工：session id 由各 agent 的输出形态解析（Claude、CodeBuddy、Qoder 复用
`claude-stream-json`；Codex、OpenCode、pi 使用各自的 JSONL 协议；Kimi 解析 CLI 退出时打印的 resume hint），
core 侧 `agent_runner_session_store.py` 以 tmp + `os.replace` 原子写入 worktree 局部记录
`.kedacode/agent-runner/sessions/<agent>.json`（implementation；已有 `.iar/` 记录会继续读取），其他阶段使用
`<agent>.<phase>.json`，例如 pre-PR review 的 `<agent>.review.json`，避免 review 覆盖实现
recovery 上下文；缺少阶段记录时会回退读取旧版未分阶段记录。记录包含续传资格和该 session
已消耗的超时续跑轮数：失败/中断后的未完成执行链可以续传，implementation 或 review 完整成功后
会标记为不可自动续传，避免下一次新执行接上已完成的旧会话。旧记录没有状态时按不可续传处理。
准备 Issue worktree 时，runner 在该仓库的 `info/exclude` 补齐新旧会话目录的忽略规则。
缺少对应 `.gitignore` 条目的历史分支也能保留本机会话记录，同时通过提交与发布前的工作区洁净检查。
恢复领取、recovery 轮次和 pre-PR review 的 `run` / `deliberate` 用途经 `agent_spec` 的声明式
`supports_resume` / `resume_args` 模板拼出续传命令行。Codex 用 profile 级 `resume_tail_args`
将 `exec` 替换为 `exec resume <session_id>`；编排层不硬编码任何 CLI 的参数形态。
记录缺失或 agent 未声明能力时**静默降级为全新会话**，降级发生在同一次 attempt 内，不额外消耗
recovery 轮次。

九个内置 agent 都声明了 CLI 续传参数：Codex、Claude、Kimi、pi、CodeBuddy、Qoder、OpenCode、mcode 与 dsh。
dsh 用 `--session-id <id>` 续传，但要求同 cwd / 同 agent preset 且无存活 owner；kc 的续传记录按 worktree 与阶段隔离，跨 worktree 或换 preset 的恢复会在任务运行前 fail-fast。
会话 id 仍取决于 CLI 是否在被 runner 中断前输出了可解析的 id；尤其 Kimi 当前通过退出提示提供 id，
因此被强制终止的超时轮次可能没有可续传记录，届时按既有策略重新开新会话。

执行器进程因墙钟或 inactivity timeout 被杀时，runner 默认允许同一个 session 额外续跑 1 轮；
这一轮沿用当前阶段原有的超时时限，并在同一 session 里发送继续当前工作区未完成步骤的提示。
轮数由 `[agent_runner.runner].timeout_resume_attempts` 配置，按 session 持久计数；设为 `0` 可关闭，
非超时错误不会消耗该预算；CLI 续传后即使返回新的 session id，预算也会沿续传链保留。预算耗尽后，现有 recovery/fallback 流程仍可继续，但会开新 session，
不再反复给已超时的 session 加时间。没有可解析 session id 或 agent 未启用续传时，直接走既有失败恢复。

```toml
[agent_runner.daemon]
reconcile_stale_attempts = true   # 主开关；设为 false 即回到本特性落地前的现状
reclaim_ttl_seconds = 18000       # claim 含 started_at 且超过该时长，即便 PID 仍活也判为 stale
hosted_maintenance_enabled = false # 仅托管部署显式开启；本地 daemon 默认不执行托管维护
disk_low_watermark_bytes = 10737418240 # 可用空间低于 10 GiB 时停止领取新 Issue
disk_resume_watermark_bytes = 16106127360 # 可用空间达到 15 GiB 后恢复领取
presence_enabled = false          # 是否维护本仓库的机器状态 Issue
lease_ttl_seconds = 1200          # 新认领的租约时长，最小 120 秒
```

`reclaim_ttl_seconds` 必须大于 `runner.timeout_seconds`（默认 14400 秒）：否则运行时间超过 TTL 的 attempt 即便仍在正常工作也会被按 `ttl_expired` 误回收。配置加载时若发现 TTL 不大于超时会打 WARNING（不拒绝加载）。

`reconcile_stale_attempts = false` 时 Phase -1 整轮空转，僵尸 Issue 保持 `agent/running` 不被触碰、
不留任何 comment（负控口径见 `.iar/evidence/`：rv-1 关掉开关后僵尸确实纹丝不动）。

`hosted_maintenance_enabled` 默认关闭。开启后 daemon 在一轮 Issue worker 全部结束后运行既有
worktree 清理器，删除 14 天前的 Issue 原始输出日志，并删除 SQLite 中超过 90 天的已完成
run 与 attempt 摘要。日志清理只检查当前仓库 `logs/agent-runner/issues/<repo_id>/` 下的普通
`.log` 文件，不跟随符号链接或越界 repo id。worktree 必须属于
仓库的 `.kc-worktrees/`，对应 Issue 已关闭且不再带 `agent/running` 标签，远端分支已删除，
工作树干净并且分支已合并；自动流程固定 `force=False`。活动、dirty、未合并、远端仍存在或
GitHub 状态无法读取的候选会保留并记录跳过原因。审计、队列、设置和活动状态不受摘要策略
影响。托管维护还会在领取边界检查仓库所在文件系统的可用空间：低于 10 GiB 时保留当前
worker 并停止启动新 Issue；容量恢复到 15 GiB 后继续领取。两个阈值按字节配置，恢复水位
必须高于低水位。Compose 容器日志使用 10 MiB × 5 个文件轮转。宿主镜像和 Buildx 缓存仍由
运营者手动执行 `kc container gc`，默认预览，需显式传 `--apply` 才删除。

## 多机器可见性与认领租约

在一个仓库上运行的 `kc daemon`、`kc run` 和任务恢复（`kc recover`、Console 的“恢复任务”动作）会共用一条带 `kedacode/presence` 标签的机器状态 Issue。每个进程在 Issue 中维护自己的状态评论；同一进程内并发的 kc 入口共用状态槽位和续期线程，避免重复启动后台协调器。评论显示主机名、kc 版本、进程角色、最后上报时间和执行中的 Issue。运行 `kc peers` 查看表格，或运行 `kc peers --json` 获取机器可读输出；命令按机器编号合并各进程评论，保留该机器所有进程的任务。超过五分钟没有更新的进程会显示为离线；没有对应状态评论的运行中认领（包括旧版本认领）会列在“持有者未上报状态”下。仓库尚无状态 Issue 时，`kc peers` 仍会显示未匹配的认领持有者，并以退出码 0 返回。

首次创建时，同一台机器对同一 GitHub 仓库的进程串行初始化，拿到锁后再次查找现有状态板。创建只补齐状态板所需标签。若多台机器同时首次上报产生重复状态板，KedaCode 保留编号最小的一条，确认重复项中的指向评论后关闭重复项。

状态上报默认关闭。需要时在目标仓库显式设置 `[agent_runner.daemon].presence_enabled = true`。开启后，仓库读者能看到机器状态评论中的主机名和机器 ID。原有显式配置仍生效，旧评论需在 GitHub 上单独处理。认领租约独立续期。`lease_ttl_seconds` 默认 1200，最小 120；持有者约每 TTL 的十分之一（默认 2 分钟）编辑认领评论。租约客户端的**单次请求尝试**有 5 秒上限，瞬时失败最多重试到 3 次、每次间隔 1 秒，因此一条认领的一轮续期最坏占用约 17 秒（3×5 秒加两次间隔）；续期线程按认领逐条串行处理，一条卡住的认领会推迟同进程其它认领的续期与自停判定。自停判定按单调时钟累计「距上次成功续期」的时长，拖长的重试窗口不会被当成续期成功。带租约的远端认领超过持有者声明时长后，daemon 下一轮对账会写入 `remote_lease_expired` 并按恢复预算放回 `agent/ready` 或标记失败；待处理返工会继续保持 `agent/running`。没有 `kc:lease` 的旧远端认领永远不因本功能被接手。

守护进程在续租前读取最新可信认领，并在读取后复核自停期限。读不到完整记录时暂停写入。自动扫描运行中任务时，其他执行者的有效租约会阻止提前接手。直发 PR 的检查点格式损坏、候选分支和提交不匹配，或已交接却缺少 PR 地址时，恢复会停止，避免重复发布。

无论采用哪种发布方式，执行器在核对认领归属时遇到 GitHub 限流或暂时的读取故障，都会停止交付和续租，只在本地记录恢复计划，保留原认领标识。恢复时仍须等执行槽和子任务退出、远端完整租期届满，再核实最新认领与原记录一致。限流解除本身不足以提前接手。已有其他人接管或写入结果不明时，不按读取故障重试。续跑仍会校验发布材料，未提交的附件差异须先核实。

持有者连续半个 TTL 没有成功续期时会终止自己的 agent attempt。这是自停时钟，早于远端评论上的完整租期。守护进程仍在线时，只有这次自停已经释放执行槽、没有残留子任务，并且服务端更新时间加上完整 `lease_ttl_seconds` 已经过去、最新可信认领仍是同一条评论，才会在已开启的对账里代替「PID 已死」。`reclaim_ttl_seconds`（默认 18,000 秒）仍是另一条时钟，用来回收长时间不结束但进程仍活着的认领，不会为了休眠恢复被缩短。租期未满或对账关闭时不会据此接手。确认已有更新的可信认领、Issue 已关闭或移除运行标签后，撤销对应的旧自停记录。列表缺项时单独回读，读失败则保留记录。直发检查点读写若遇到失权，沿用租约失效出口，不再记成普通发布失败。自停留下的围栏还在、完整租期未过时，运行中队列不会为同一 Issue 再开一条认领。对账评论已经写上但标签变更失败时，下一轮只补标签，并在落账成功后核销同一条自停；待返工因此不会一直停在 running 上被队列跳过。完整租期过后，若直发 PR 已经存在，对账只消费这次自停围栏并保持现有标签，由同一守护进程补完交接，不再把 Issue 放回 `agent/ready` 重跑实现者，也不会再开第二个 PR。交接途中的瞬时 GitHub 读取失败会推迟这一轮并保留现场；对账当时读不到已发布的直发 PR 时同样不改标签、不重新入队。读取恢复后只补交接，不写成 `agent/failed`。推送与开 PR 前会再次检查认领归属：本进程登记过这条认领时按评论编号精确确认，未登记时（例如短时发布恢复）回读最近一条可信认领并确认它归属本机，确认不了就放弃交付。机器身份保存在状态目录的 `machine.json`；带租约的认领按机器编号判断本机，旧认领仍按主机名回退；入口没有运行状态心跳时，对账与仲裁仍按这份持久机器编号判断，同名主机不会再被当成本机。GitHub 状态 Issue 的时间字段按 UTC 标注；`kc peers` 的人读时间按执行机器本地时区显示，评论里带来的主机名、版本与 agent 名在终端表格里按纯文本展示。机器可见性仅限当前仓库，不会汇总调用账本、运行历史或日志。

管理终端（`kc console`）的值守看板也会标出执行机器：运行中、失败、阻塞的任务卡在状态胶囊旁显示一个机器胶囊，例如 `本机 · host-a.local` 或 `其他机器 · host-b.local`；鼠标悬停显示「执行机器」（运行中）或「最近认领」（失败 / 阻塞）。信息来自该 Issue 最近一条可信作者写的认领评论，与 `kc peers` 的读取口径一致，不依赖 `presence_enabled`。带租约的认领按机器编号判断是否本机；没有租约的旧版认领只能按主机名判断，胶囊带 `?`；本机机器编号读不到时显示灰色「未知」，不会默认当成本机。若任务由其他机器认领、而本机运行记录早于这次认领，卡片不再显示本机旧的执行者、耗时和失败原因，改为「本机无这一轮运行记录」。本机赢得认领仲裁并切换 Issue 状态后，机器信息随单卡快照一起写入，无需等全仓同步。其他机器的认领信息仍随远端同步读取。

## 复杂需求：异步 Issue 评论讨论（`agent/deliberate`）

`agent/rework-prd` 是一次性读 Issue 体 + 全部评论直接生成 PRD 的全自动管道，**适合简单需求**。
对需要来回澄清才能定清楚的复杂 Issue（"先讨论清楚再写 PRD"），请改用 Issue 评论区异步多轮讨论：

1. 创建 Issue 时打上 **`agent/deliberate`** 标签。系统不自动分诊，由人显式声明"这是需要讨论的复杂需求"。
2. `kc run --once` / `kc daemon` 在 Phase 0 发现带 `agent/deliberate` 的开放 Issue，会复用 `run_agent_deliberation` 引擎（后台 NoOp 视图，不弹 TTY）跑多角色内部互辩，并把 synthesizer 的输出贴成一条结构化"澄清问题清单"评论，类别固定为 5 个：
   `## 范围边界` / `## 约束` / `## 验收标准` / `## 技术选型` / `## 风险`。
3. 每条 AI 评论尾部追加一个隐藏的 `<!-- kc:event version=1 phase=deliberation_question_posted cycle=N issue_comments_count=K -->` marker；后续轮询靠它判断"轮到谁"。
4. 人直接在 GitHub 上回复评论补充信息。下一次轮询发现 `当前评论数 > marker.issue_comments_count`，轮到 AI 续问，`cycle` 递增。
5. 连续 `stale_rounds_before_hint`（默认 3）轮 AI 提问但用户回复信息量很少时，问题清单评论末尾会自动追加"讨论接近完成，可将标签改为 `agent/rework-prd` 落地"的软提示。
6. 讨论清楚后，**人手动**把 `agent/deliberate` 换成 `agent/rework-prd`。Phase 1 接管，把 Issue 体 + 完整讨论评论生成为 PRD 并 push draft PR。
7. 收敛完全由人换标签触发——AI 不自动判定信息够了、不自动改标签、不自动产 PRD。

> 失败隔离：单个 Issue 跑合议失败时打 `agent/failed` 标签 + 失败说明评论，不污染其它 Issue 也不中断 Phase 1/Phase 2。
> 成本：`max_deliberation_issues`（默认 1）+ `[agent_runner.deliberation].default_rounds`（默认 2）共同决定每轮合议 agent×rounds 次调用；高复杂度 Issue 临时调小 rounds 可以节能。

### 实现阶段 prompt 内联 PRD 全文

不论走的是 `agent/rework-prd` 还是 `agent/deliberate`，最终都会进入 Phase 2 写代码。
原本实现/恢复/续作 prompt 里只有一行"读 PRD 路径"的指针；现在
`agent_runner_feedback._build_prd_context_block` 会**把 worktree 内 PRD 文件正文直接内联进
prompt**（带长度上限，缺省 20 000 字符）。超过上限会尾部截断并附"完整 PRD 见 `<path>`"提示。

内联实现的好处：

- 实现 agent 冷启动时不再需要先 `cat` 整个 PRD，节省一轮文件 I/O 与上下文切换。
- PRD/讨论沉淀的上下文一步到位地到达写代码阶段，避免"PRD 全在 Issue 评论里、实现阶段只剩几行指针"的丢失。
- 内联受长度上限保护，且 PRD 文件缺失时优雅回退到原有指针文案。

## 验证器如何判断 PR 改动范围

验证器以 `git.base_branch` 为 PR 目标分支，优先读取 `git.remote` 对应的本地远程跟踪引用，
缺少该引用时再读取本地同名分支。它先固定目标提交，再计算目标与待审提交的共同祖先。
验证提示包含分支来源和两个固定 SHA，可直接复核 `git diff --name-status <共同祖先> <待审提交> --`。
整个过程只读本地 Git 引用，不主动联网刷新远端。

例如，修复分支合入了当天的主线更新。只用 `HEAD^1` 比较会把主线已有的文件列为本次改动，
也可能漏掉修复分支更早的提交。按共同祖先比较会保留修复自身的改动和冲突解决结果。
若缺少目标引用、历史不全或无法计算共同祖先，提示会说明范围未确定，要求验证器先独立核实。
这不会替代验收场景、反例或人工签收。

## PR body 契约（prd skill PR-Native Acceptance）

runner 发布的 draft PR 正文要对齐 prd skill `references/pr-evidence-and-merge-acceptance.md`
要求的 PR-Native Acceptance 结构。契约只作用于 Issue body 带 `PRD path:` 锚点的
PRD 交付；无 PRD 的轻量 Issue 不新增要求。四个环节共用
`agent_runner_pr_body_contract.py` 中的契约规则。

1. **生成上下文**。带 PRD 的 Issue 在直接发布和工作流提前生成正文时，共用同一套提示。
   提示中包含实际归档路径、合并验收声明的写法和保留未签收清单的要求。
   发布要求与参考文档最多使用 `max_input_chars` 的一半，
   其余留给实际生成任务。完整参考文档放不下或不可用时，只发送精简要求。连精简要求也
   放不下时，保留原生成任务。参考中的花括号按原文传递。若 Markdown 输出仅有可识别的
   开场白，例如 “Let me check the working directory…”，沿用模板或仓库事实正文兜底，
   无需再调用一次模型。正常正文仍须满足契约。
2. **确定性正文补锚点**：正文不是 agent 写的——`fallback` 兜底正文（生成关闭、
   agent 失败，或清理后正文为空）与 `template` 渲染出的 `body_template`
   （含 `fallback = "template"` 的中间兜底）——教学无从谈起，由
   `append_missing_contract_anchors` 在末尾直接补一个
   `## Human Acceptance And PRD Archive` 小节：`- PRD: <归档路径>` 行（Issue 路径不在
   `tasks/pending/` 下、换算不出归档路径时原样写 Issue 路径），加 merge-acceptance
   marker 与"合并即接受"声明句——合并者接受 PRD 记录的人审决策与可见结果，并授权合并后
   补记验收记录（勾选 Human-Confirmed 项、横幅改为 ✅ 已验收），前提是门禁保持全绿且合并
   树与验证树一致。形态取自 skill 参考文档，只指向 PRD，不内联决策与可见结果清单。小节
   标题与 marker 被合并队列与测试钉住，沿用旧名不改。只补缺失的锚点，重复执行不变。
3. **发布端软门**：正文（补锚点之后）做可 grep 锚点校验（`prd-link` 认 PRD 的归档
   路径，也认 Issue 记录的 pending 路径）。单个 PRD 的合并声明使用 v1。围栏和行内代码中的
   示例或告警内引用的标记不算授权。缺失时**不阻断发布**，
   而是在正文末尾追加 `<!-- kc:pr-contract version=1 missing=... -->` 标注块，列出
   缺失锚点并说明合并队列将拒绝自动合并。经第 2 层之后仍缺锚点的只剩
   **agent 撰写的正文无视了教学**——标注正好暴露这个信号，agent 正文不会被静默
   补齐，"缺什么"对人可见，而不是像历史 PR 那样静默缺件。
4. **合并端硬门**：autopilot 合并队列在 verifier 门禁之后消费发布端写下的
   `kc:pr-contract` 标注——带标注的 PR 走 `skipped_pr_contract_missing` 静默
   跳过（不合规状态已在 PR body 标注块对人可见，逐轮评论只会刷屏）。机制
   上线前发布的存量 PR 无标注，不受影响。

设计原则是**发布端软、合并端硬**：正文格式问题永远不应阻止代码被推送和审阅
（那会触发恢复循环烧预算），只应阻止"看起来合格"地被自动合并。

> **聚合总 PR 的 v2 契约不在这道硬门里**：`kc:aggregate-contract` 标注没有任何合并
> 队列消费方（队列只认单 PRD 的 `kc:pr-contract`）。`kc pr aggregate` 在创建总 PR
> **之前**重算 v2 违规并直接以 `verification` 失败拒绝发布，因此带标注的正文只会出现在
> 本地 / dry-run 产出里，它是本地门的信号，不是给自动化读的机器门；总 PR 本就保持 Draft
> 交人工合并。

## 仓库本地配置

`kc` 默认以当前 Git 仓库作为目标仓库。**首次在目标仓库使用前必须先执行 `kc init`**，否则除 `kc init` 外的所有命令都会失败并提示初始化。

```bash
cd /path/to/target-repo
uv run --project /path/to/keda kc init --dry-run
uv run --project /path/to/keda kc init
```

`kc init --dry-run` 只打印将要写入的内容，不创建文件。新生成的 `.kedacode.toml` 会包含全部**仓库级可覆盖**配置段及其具有默认值的字段；`[agent_runner.backlog].auto_advance` 默认关闭，而 `[agent_runner.autopilot].enabled` 与 `[agent_runner.safety].auto_merge` 默认开启，两者共同启用全仓自动合并队列。合并仍须通过 verifier、仓库验证命令、禁改路径终扫、PR checks 和 GitHub 分支保护等门禁。脚手架会把初始值固定为当前仓库的显式配置，后续修改全局默认值不会覆盖它们；旧配置中显式保存的 `false` 也会继续生效，需在目标仓库手动改为 `true` 才启用；**`generated_content` 是例外**：脚手架不写它（见下文「`generated_content` 不由 `kc init` 写入」）。`.kedacode.toml` 已存在时，`kc init` 会拒绝覆盖并把用户导向 `kc skill install`；确认需要重建时显式传入 `--force`。

`kc init` 成功写入本地配置后，还会自动把当前仓库注册（或更新路径）到全局 `config.toml` 的 `[agent_runner.repositories]` 中，使 `kc daemon` 默认即可在当前仓库启动。如果该 `repo_id` 已在 registry 中但指向不同路径，init 会自动更新 registry 路径到当前位置。

`kc init` 会按仓库 `platform` 选择对应代码平台客户端；Gitea 仓库需先按[配置指南](configuration.md#agent-runner-repo-config)在本机登记 Gitea 地址和令牌变量。

用户级 Skill 同步失败不会中断仓库注册与 GitHub 标签同步；`kc init` 会继续完成这些步骤，并在最终退出时仍以非零退出码报告 Skill 同步失败。

### 机器级 `config.toml` 的认定与托管进程继承

`config.toml` 同时装两类配置：**KedaCode 自己的** `[agent_runner]`（含生命周期矩阵、registry、超时、验证命令等），以及**宿主应用的** `[app]` / `[database]` / `[preview]` 等。两类按不同规则解析：

- `[agent_runner]` 全局设置：显式 `KEDACODE_CONFIG` → `<本机状态目录>/config.toml`（通常为 `~/.kedacode/config.toml`）。后者缺失时，首次创建可从 Keda 源码配置播种；创建后始终以状态目录文件为准，**不会按 cwd 搜索或读取项目根 `config.toml`**。因此即使在 Keda 源码仓库内启动服务，也不会让仓库文件抢先覆盖全局生命周期矩阵、预设与超时设置。
- `[agent_runner.repositories]` 由 registry 专用配置来源加载，不与普通 `[agent_runner]` 设置合并。全局 registry 存在时，项目或源码根 `config.toml` 中残留的仓库条目不会让已移除的仓库重新进入监控；全局 registry 缺失时仍沿用 registry 解析器的兼容回退规则。
- 其它段（应用自己的配置）：仍按 cwd 向上查找最近的项目 `config.toml`，即目标仓库根那份——`preview_env.py` 等脚本依赖这个语义读到本仓的 `[preview]`。

面板（`kc console`）托管或触发的 runner 子进程，cwd 就是目标仓库（见 `resolve_console_spawn_cwd`）；因此面板会把自己当前生效的机器级 `config.toml` 以 `KEDACODE_CONFIG` 注入子进程，保证"界面上显示的配置"与"实际执行用的配置"是同一份。手动在目标仓库里直接执行 `kc run` / `kc daemon` 且未设 `KEDACODE_CONFIG` 时，机器级配置取 `~/.kedacode/config.toml`——想让某个仓库的每个阶段都用指定 agent，写该仓库 `.kedacode.toml` 的 `[agent_runner.lifecycle_agents]` 是最稳的一层（仓库层覆盖机器层）。

在"选 agent"之上，还可以给阶段绑定**命名模型预设**（`[agent_runner.presets.<name>]` + `[agent_runner.lifecycle_presets]`）：绑定后该阶段整体由预设决定 (agent, 模型, 推理档)，遮蔽矩阵同键声明；换人（fallback / 显式 `--agent`）时**主 agent 的模型绑定自动丢弃**并在日志与 `attempt_records`（`preset` / `model` 列）中标注；被选中的回退候选若自带 `preset`（`[[agent_runner.runner.agent_fallback_candidates]]`）则应用该候选自己的模型 / 推理档。完整语义、优先级与命令行一次性旗标见 [Agent 模型预设](model-presets.md)。

生命周期矩阵、模型预设与执行器回退候选合并到管理终端 Repositories 下的**执行器与模型**页 `/app/repositories/lifecycle/`，与仓库列表平级：顶部范围选择器切换「全局」（写状态目录的 `config.toml`，通常是 `~/.kedacode/config.toml`）与「仓库」（写该仓库 `.kedacode.toml`）；设置内容通过吸顶 Tab 在「生命周期矩阵」「模型预设」「执行器回退」之间切换，每次显示一个区块；矩阵中九阶段一行显示最终生效 Agent / 模型 / 推理深度与**逐字段来源**。Backlog 仓库行齿轮进入同一页并预选该仓库，不再另设编辑器。旧地址 `/app/settings/lifecycle/` 会保留并转到新入口。Settings 的 Agent 管理只保留 Agent 标签配置。执行器回退候选和最大切换次数一起写入所选范围。仓库保存非空候选列表后，整条链覆盖全局候选。页面展示的是所选**基线**：PRD 头部覆盖与单次 `--preset/--model/--reasoning-effort` 仍可在其上覆写，页面会提示而不把基线冒充成某个 PRD 的最终值。

生命周期矩阵、模型预设与执行器回退保存后立即写入磁盘。daemon 在领取新一批任务前重读执行器配置，同一 Issue 进入修复、收尾、独立校验、审核或监督时也会重新读取。正在执行的阶段使用该阶段开始时的配置。CLI 和 PRD 的覆盖规则继续适用。升级时需重启旧 daemon 一次。

对应的命令行持久化入口（`kc agent lifecycle|preset|fallback`，写入必须显式 `--scope`，仓库写入必须给 `--repo-id`）见 [Agent 模型预设](model-presets.md) 第 7 节。

### `.gitignore` 托管块与 prd skill 契约

`kc init` 会在目标仓库 `.gitignore` 写入一个 `# >>> kc (managed by kc init) >>>` 托管块（幂等、可重跑；`--no-update-gitignore` 跳过），其中包含 `.kedacode/`、`.agent-runner/`、`.kc-worktrees/`、`.kedacode.local.toml` 与 TOML 写锁 `*.toml.lock`（`config.toml` / `.kedacode.toml` 读-改-写时创建的零字节会合点文件），新工作树只会创建在 `.kc-worktrees/`，还包含 `tasks/evidence` 白名单段：

```gitignore
tasks/evidence/**
!tasks/evidence/**/
!tasks/evidence/**/*.md
!tasks/evidence/**/evidence.json
```

这段白名单是 daemon 流证据目录约定的 git 语义基础：执行 agent 把证据写进 `tasks/evidence/<prd-stem>/`（无 PRD 的 Issue 兜底 `tasks/evidence/issue-<N>/`），gitignore 让 Markdown 报告与 `evidence.json` manifest 可被本地证据流程发现；代码发布前拦截（`ensure_no_evidence_paths_in_changes`）只允许 Markdown 报告进入代码 diff，manifest、截图、录屏、oracle 脚本等证据由独立证据分支交付。显式配置 `validation.evidence_dir = ".iar/evidence"` 的仓库不受此影响，保持整目录排除的旧行为。手工配置 `evidence_dir = "tasks/evidence"` 而绕过 init 的仓库必须自行保证上述白名单规则在场。

同时 `kc init` 会从当前发行包固定的模板仓库提交安装 prd / code-reviewer skill（`--force` 会传递给 skill 安装，允许覆盖本地改过的同名 skill）。PRD 格式约定（Change Log 条目结构、验收复选框语法、分组标题、rv-id 证据命名、证据目录布局）的唯一出处是 prd skill 的 `## Machine Contract (vN)` 章节，而且**解析实现也只有一份**——skill 自带的 `scripts/prd_contract.py`：kc 各 prompt 只注入一行指向该契约的指针、不复述教学，验收清单与 Change Log 也不再由 kc 自己解析，而是把 PRD 文本交给该脚本、取回 JSON 结构。**daemon 在每轮执行循环前预检**三件事：prd skill 可解析、契约主版本落在受支持集合内（当前 v3/v4/v5/v6；集合语义让"skill 先 bump、keda 后跟进"的发版错峰不会卡住）、以及兄弟 `scripts/prd_contract.py` 与 `SKILL.md` 成套存在（只装半套会在启动时就点名缺哪个文件，而不是拖到交付门禁）。错误给出安全修复方式（重装 skill 用 `kc skill install`、重建仓库配置才用 `kc init --force`，或设置 `KEDACODE_PRD_SKILL_PATH` 指向完整 skill），不建议盲目运行可能覆盖用户级 Skill 的 `--force` 形式。**安装目标首位是 keda 自有目录 `~/.kedacode/skills`**：解析时优先取这份，因此用户删掉 agent 目录里的 prd 副本不影响 `kc` 的正常解析；其后才是各 agent 用户级目录。CI / 测试可用 `KEDACODE_SKILLS_DIR` 把安装根覆盖到临时目录。

KedaCode 自带的 `kedacode-operator` Skill 随 Python 发行包安装，无需联网下载。它是 hub + references 结构：主文件 `SKILL.md` 只有路由表、共享基线（只读请求不启动执行、`kc run` 必须带目标、机器输出用 `kc schema --json` 自检）与 Safety 不变量，各子命令的流程步骤拆在同目录 `references/*.md`（建 issue / 查 issue / 查生命周期 / 跑一次 / 看进度 / 卡住了 / 谁该接手 / 定时巡检 / 后台跑 / 托管 Runner / CI 交付 / 装环境与查 Agent 配置共 13 份）。命令语义与参数以本文档和真实命令树（`kc --help` / `kc schema --json`）为权威，references 只写"什么时候用、按什么顺序用、别做什么"的流程分工。每次启动原生会话时，`kc` 会检查当前 Agent 的 Skill 目录：安装包能证明为未编辑的旧发行版会自动刷新，因此安装新 `kc` 后首次启动会同步该 Agent 的 operator Skill。`kc init` / `kc skill install` 仍可用于刷新所有检测到的 Skill 根。安装元数据记录已安装文件摘要；首次升级时也能识别与历史发行包完全一致的旧副本。

一致性比对以**受管文件集合**（主 `SKILL.md` + `references/*.md`）逐字节为准，用户自己新增的文件不会触发冲突，也不会被覆盖。受管文件被用户编辑时默认保留并阻止原生会话启动。可用 `kc skill repair-operator --skill-dir <绝对路径> --dry-run` 预览单目录修复；只有用户明确要求替换这份 Skill 的受管文件时，才对该命令加 `--force`。这个单目录入口不触碰其他 Agent 的 Skill、远程模板 Skills 或旧名副本。`kc init --dry-run` 会显示全局安装目标路径。

ready Issue 按 GitHub label `priority/P0`、`priority/P1`、`priority/P2`、`priority/P3` 识别优先级，按 P0→P3 排序，同级按 Issue number 升序；缺少这些标签的 Issue 排在显式 P3 之后。`kc run --all-ready --dry-run` 与实际执行共用排序，并在预览中显示 priority；每轮排序范围是 GitHub 返回的最多 100 条 ready Issue 候选，不能据此承诺候选窗口以外的全局排序。`kc issue list --state`、`--label` 与 PR 筛选分别由公开参数应用。

### 用户级 Skill 的独立安装与刷新（`kc skill install`）

`kc init` 内嵌的 Skill 同步（远程模板 `prd` / `code-reviewer` + 随包 `kedacode-operator`）也可以不经仓库配置独立触发：`kc skill install`。它面向所有检测到的用户级安装根，但不读写 `.kedacode.toml`、不注册仓库、不同步 labels 与 gitignore。`kc session` 启动时还会自动刷新当前 Agent 目录中能证明未编辑的旧版 operator Skill，因此安装新版 `kc` 后不用手动找 Skill 目录；`kc skill install` 适合显式刷新全部安装根：

```bash
kc skill install --dry-run   # 预览全部安装根的安装计划，不写任何文件
kc skill install             # 安装/刷新全部用户级 Skill
```

远程模板 `prd` / `code-reviewer` 从发行包固定的仓库提交获取。Git fetch 遇到非零退出或超时会对同一提交重试一次；重试仍失败时不会写入不完整 Skill。此时 `kc init` 会明确警告、安装随包 operator Skill，并继续完成仓库登记与标签同步；需要远程模板 Skill 时，网络恢复后运行 `kc skill install`。显式执行 `kc skill install` 仍以非零退出码报告远程下载失败。

远程模板 Skill 的冲突语义与 init 相同；随包 operator Skill 的旧版安全刷新和冲突语义为：

- 能证明未被编辑的历史 operator Skill 自动刷新；改动过的受管文件默认保留并报告冲突；
- `kc skill repair-operator --skill-dir <绝对路径> --dry-run` 只预览一个 operator Skill 目录；用户明确要求覆盖时添加 `--force`，其它 Agent 根、远程模板 Skill 和用户自加文件不会被触碰；
- 旧名副本只有逐字节等于历史随包版本才自动删除，改动过的保留并回显路径；
- 远程模板 `prd` / `code-reviewer` 的本地 `SKILL.md` 与远程不同且未传 `--force` 时报错退出（fail-closed，不覆盖）。

`kc skill install` 面向用户级安装根，与目标仓库无关：传 `--repo` / `--repo-id` / `--config` 会被以用法错误拒绝（退出码 2）。

### 提交前验证命令自动探测

Keda 仓库自身的 `.kedacode.toml` 使用 `just test` 跑本地核心测试。暂存前后都会保留配置的检查。分支、HEAD 和有效测试文件内容一致时，第二次 `just test` 可复用第一次的通过记录。改变代码后会重新测试。全量测试由主线 CI 执行，本地需要诊断时仍可显式运行 `just test all`。其他仓库沿用各自配置。

`kc init` 不会写死验证命令，而是按目标仓库实际情况探测 `[agent_runner.runner].verification_commands` 与 `pre_commit_verification_command`（配置装配见 `src/backend/engines/agent_runner/repository_local.py`，命令探测见 `src/backend/engines/agent_runner/repository_local_verification.py`）。探测只生成纯 shell 字符串条目；浏览器 E2E 结构化条目（`kind = "browser_e2e"`）需运营者手工添加，形态与执行语义见下文"浏览器 E2E 验证命令形态"一节：

- `verification_commands` 在 agent 请求 commit 后、staging 完成时运行；
  - 基线始终包含 `git diff --check`；
  - 声明了 `mkdocs` 依赖且存在 `mkdocs.yml` → 追加 `uv run mkdocs build`；
  - 存在 `just test` 配方（含经 `import 'justfile.shared'` 等导入的配方，以及 `@test` quiet 前缀）→ 追加 `just test`，并**优先选它**：`just test` 跑的就是 `git commit` 时 pre-commit 强制的同一组 lint/format/test 钩子，并刷新 `.last_tested_commit` 标记，因此 runner 验证通过后提交不会再被 pre-commit 挡下；
  - 否则走通用回退：声明了 `pre-commit` 依赖且有 `.pre-commit-config.yaml` → 追加 `uv run pre-commit run --all-files`；声明了 `pytest` 且有 `tests/` → 追加 `uv run pytest -q`。
- `pre_commit_verification_command` 在 `git add -A` 之后、`git commit` 之前单独运行。它的作用是把 `git commit` 时才会触发的 pre-commit 钩子提前到 runner 可控阶段执行：失败会转成 `VerificationFailedError`，由 Fix Agent 修复，而不是以裸 `CalledProcessError` 退出。只有仓库同时声明 `pre-commit` 依赖且存在 `.pre-commit-config.yaml` 时才会被写入；配置里包含 `check-test-flag` 时命令会带 `SKIP=check-test-flag` 前缀，避免在没有 `just test` 的仓库里死锁。

代码层面的默认值只有 `git diff --check`（避免在未 `kc init` 的仓库里因缺少 mkdocs/pytest 而直接失败）。`kc init` 会按上述规则生成更完整的项目专属命令列表。

> **autofix 钩子的一次幂等重试**：`ruff-format`、`trailing-whitespace`、`end-of-file-fixer` 这类钩子会**就地重写文件**再以非零码退出（`files were modified by this hook`），这是纯格式化、幂等可恢复的失败。`commit_requested_changes` 对**两道门禁都**做同一处理（`_run_commit_gate_with_autofix_retry`）：门禁非零时先看 `git diff --quiet` —— 若跟踪文件被改写过，就校验禁改路径、`git add -u` 重新 stage 并**再跑一次**；只有「非零但没改任何文件」（真实 lint/检查错误）或「重新 stage 后第二次仍非零」才判 `VerificationFailedError`。此处刻意只用 `-u`（本函数处理的是 autofix 就地重写已跟踪文件，重跑门禁才是目的）；门禁自己生成的未跟踪新文件由提交前那道 `_verification_left_unstaged_worktree_changes` 兜底补 `git add -A`。这一点对 `verification_commands` 尤其重要：它排在 `pre_commit_verification_command` 之前，而 `just test` / `just lint --full` 内部往往就是同一批 pre-commit 钩子，早期只给后者加容错时纯格式化失败会在更早的门被直接判死（实证：示例仓库 Issue #96 的 pre-PR review 补丁）。注意 `just test` 一类配方常把 lint 输出重定向掉（`just lint --full >/dev/null 2>&1`），失败时 GitHub 评论里只剩 `ERROR: Lint failed`；判断是不是 autofix 可比对被改文件的 mtime 与失败时间戳，并在 worktree 里原地重跑一次同一条命令。

探测出的命令列表会被 runner 写入首次实现 prompt、Fix Agent prompt 和 Recovery Agent prompt，让 Agent 在编码和修复阶段都能看到完整的交付门禁。所有 prompt 都会提醒 Agent 在请求 commit 前检查项目规范（AGENTS.md、命名、依赖方向、文件编码、行长度限制等）。

> **check-test-flag 护栏**：若仓库装了 `check-test-flag` 钩子却没有可探测的 `just test` 配方，`kc init` 会**跳过** `verification_commands` 里的 `pre-commit run --all-files`（工作区级别的 bare pre-commit 会死锁）；而 `pre_commit_verification_command` 会带 `SKIP=check-test-flag` 前缀写入，这样 git add 后仍提前运行其余 lint/format 钩子，同时避免 check-test-flag 在 `just test` 标记未刷新时失败。`git commit` 本身仍会运行完整 pre-commit（含 check-test-flag）。这类仓库最佳做法仍是补一个 `just test` 配方或移除 check-test-flag。
>
> 探测只在 `kc init` 时发生：已存在的 `.kedacode.toml` 不会自动更新，需重跑 `kc init --force` 或手改 `verification_commands` / `pre_commit_verification_command` 才会采用新探测结果。

> **init 后务必复核 verification_commands / Please review verification_commands after init**
>
> `kc init`（含 `--dry-run`）完成后会打印一条黄色提示，列出当前生成的 `[agent_runner.runner].verification_commands`。规则探测只能识别常见技术栈，非 Python 仓库、自定义脚本或特殊结构可能只得到 `git diff --check`。
>
> 看到提示后请打开 `.kedacode.toml`，根据项目真实的 test / lint / build 流程检查并调整这些命令；也可以把列表复制到自己的 AI 工具询问建议。这是交付门禁的最后防线，务必确认它确实能拦住未通过检查的代码。
>
> After `kc init` (including `--dry-run`) a yellow reminder prints the detected `[agent_runner.runner].verification_commands`. Rule-based detection only covers common stacks; non-Python repos, custom scripts, or special layouts may receive only `git diff --check`.
>
> Please open `.kedacode.toml` and review the commands against your actual test / lint / build workflow, or paste the list into your own AI tool for suggestions. This is the final gate before the runner commits, so make sure it can actually block broken changes.

生成内容节选（完整且随版本演进的字段以 `kc init --dry-run` 输出为准；回归测试会校验除 `generated_content` 外的所有仓库级配置字段均被渲染）：

> 注意：下面 `[agent_runner.git].remote` 的注释写的是「推送分支和创建 PR 时使用」，但**创建 Draft PR 的目标仓库并不由它决定**：`gh pr create` 会显式传 `--repo`，取 `[agent_runner.repository].github_repo`；未配置时取 `git remote -v` 中第一个可解析的远端。多 remote 仓库必须显式配置 `github_repo`，否则分支推到本 remote、PR 却可能开到另一个仓库。

```toml
# KedaCode 本地仓库配置
# `kc init` 会写入仓库级配置的默认值（generated_content 除外，见文末示例）；这些值
# 随后显式覆盖全局默认值。没有默认值的可选字段、以及未写入的 generated_content，
# 才继承 config.toml / 环境变量 / 代码里的全局默认值。
# 执行器配置在 daemon 领取新任务与进入交付阶段时重读；其他配置通常在启动时读取。
# 完整字段说明见 docs/guides/agent-runner.md。

# 仓库身份标识（用于多仓库管理时区分不同仓库）
[agent_runner.repository]
# 仓库在 KedaCode 中的唯一标识，通常与远程仓库名一致
id = "target-repo"
# 是否允许 runner 处理该仓库的 Issue
enabled = true
# 管理终端 / 日志中显示的友好名称
display_name = "target-repo"
# 可选：GitHub owner/name；GitHub API 操作优先使用此值。
# 缺省时从 Git remote URL 推断；两者都缺失时明确报配置错误，不查询 GitHub 元数据。
github_repo = "owner/target-repo"

# Git 发布配置：推送 remote、目标基础分支 base_branch
[agent_runner.git]
# 推送分支和创建 PR 时使用的 Git remote 名称
remote = "origin"
# 创建 worktree 与 PR 的目标基础分支
base_branch = "main"

# Issue worktree 的创建与定位命令；默认使用 kc worktree，通常无需修改
[agent_runner.worktree]
# 创建新 worktree 的命令；{issue_number} 和 {base_branch} 会被替换
create_command = "kc worktree create --branch issue-{issue_number} --base-branch {base_branch}"
# 复用已有 worktree 时定位路径的命令
reuse_command = "kc worktree path --branch issue-{issue_number}"
# 获取 worktree 绝对路径的命令
path_command = "kc worktree path --branch issue-{issue_number}"
# daemon 在 Agent 运行前为 worktree 配置独立 PostgreSQL/MySQL 数据库；
# 需要 worktree 的 .env.local 包含 DATABASE_URL。
provision_database = true
# 可选：在独立库创建后，在 worktree 目录执行 argv 数组。支持 {database_identifier}。
# migration_command = ["uv", "run", "python", "-m", "scripts.migrate_worktree", "{database_identifier}"]

# Runner 行为配置：并行上限、默认 agent、提交前验证命令
[agent_runner.runner]
# 并行上限：该仓库最多同时运行几个自动领取的 Issue（默认 3，设为 1 时串行）。
# 优先级：kc daemon run --concurrency > Backlog 页面设置 > 本值。daemon 执行期间按轮询间隔补位。
max_concurrent_issues = 3
# 默认使用的 AI agent：auto / 任意已注册 agent 名（内置 codex / claude / kimi / pi / codebuddy / qoder / opencode / mcode / dsh）
default_agent = "auto"
# Agent 失败后的最大重试次数
max_recovery_attempts = 5
# 每次重试前等待的秒数
recovery_retry_delay_seconds = 30
# 跨 agent fallback 链：主 agent 失败后依次尝试本机可用 agent。
# 某 agent 反复修不好或供应商受限时切到下一个；命令不存在则自动跳过。
# 设为空列表可关闭跨 agent 切换，回退到单 agent 行为。
agent_fallback_order = ["qoder", "codex", "claude"]
# 最多切换 agent 的次数（order=[a,b,c] 且 max_agent_switches=2 时最多尝试 3 个 agent）
max_agent_switches = 2
# 瞬时网络/传输错误（socket 断开 / 5xx / 网关超时）的就地重试次数与退避秒数
transient_retry_attempts = 2
transient_retry_delay_seconds = 10
# agent 进程超时后，同一 session 额外续跑的轮数；按 session 计，默认再给一轮
timeout_resume_attempts = 1
# 单次 agent 执行的 wall-clock 时限（秒）；超时后优先按 timeout_resume_attempts 续跑
timeout_seconds = 14400
# 是否启用 Fix Agent 层；false 时 staged 验证失败直接升级完整 Recovery Agent
fix_agent_enabled = true
# Fix Agent 阶段的 wall-clock 超时（秒）；未设置时沿用 timeout_seconds
fix_timeout_seconds = 1800
# 完整 Recovery Agent 阶段的 wall-clock 超时（秒）；未设置时沿用 timeout_seconds
recovery_timeout_seconds = 7200
# 是否启用交付收尾层（Closeout Agent）；false 时四类收尾失败直接整轮重跑
closeout_agent_enabled = true
# 文本类收尾（补勾选 / 补 Change Log / 修证据清单字段）的 wall-clock 超时（秒）
closeout_timeout_seconds = 600
# 视觉证据补采的 wall-clock 超时（秒）：要真启动应用截图/录屏，不与文本类共用
closeout_visual_timeout_seconds = 1800
# 无输出超时（秒）：agent 子进程在指定时间内没有 stdout/stderr 输出时被 kill
inactivity_timeout_seconds = 1200
# 提交前自动运行的验证命令；任一命令失败会进入 recovery
verification_commands = [
    "git diff --check",
]
# git add 后、git commit 前额外运行的 pre-commit 命令；失败转 Fix Agent
# 仅当仓库声明 pre-commit 依赖且存在 .pre-commit-config.yaml 时 kc init 才会写入
pre_commit_verification_command = "uv run pre-commit run --all-files"

### Agent 执行超时

`[agent_runner.runner]` 提供四类超时，防止 agent 子进程永久挂起：

| 配置项 | 默认值 | 作用 |
|---|---|---|
| `timeout_seconds` | `14400`（4 小时） | 单次 agent 执行的 wall-clock 上限。超过后 runner 会 kill 子进程，并将本次尝试记录为可恢复的 `AGENT_ERROR`，随后进入 recovery 流程。 |
| `fix_timeout_seconds` | `None`（沿用 `timeout_seconds`） | Fix Agent 阶段的 wall-clock 上限。用于修复提交前验证失败等局部问题，通常可以给一个比完整实现更短的预算。 |
| `recovery_timeout_seconds` | `None`（沿用 `timeout_seconds`） | 完整 Recovery Agent 阶段的 wall-clock 上限。Recovery Agent 需要基于失败摘要做全局重规划，可单独配置。 |
| `closeout_timeout_seconds` | `600`（10 分钟） | 文本类交付收尾（补勾选、补 Change Log、修证据清单字段）的 wall-clock 上限。留空时依次回退到 `fix_timeout_seconds`、再到 `timeout_seconds`。 |
| `closeout_visual_timeout_seconds` | `1800`（30 分钟） | 视觉证据补采的 wall-clock 上限。补一张截图要真把应用跑起来，因此与文本类收尾分开配置；留空时的回退链同上。 |
| `inactivity_timeout_seconds` | `1200`（20 分钟） | 无输出上限。只要 agent 子进程持续产生 stdout/stderr 数据，时钟就会重置；如果超过 20 分钟没有任何输出，runner 认为进程已卡死并 kill。 |

六类超时独立生效，满足任意一个都会终止子进程。`timeout_seconds` 是首次实现与默认 fallback 的基准；`fix_timeout_seconds` 与 `recovery_timeout_seconds` 分别覆盖 Fix Agent 与完整 Recovery Agent，`closeout_timeout_seconds` / `closeout_visual_timeout_seconds` 覆盖交付收尾层，未设置时自动回退到 `timeout_seconds`。

如果某个任务确实需要更长时间，可以在目标仓库的 `.kedacode.toml` 或全局 `config.toml` 中调大对应值；如果某类任务经常静默运行（例如大型编译），可适当提高 `inactivity_timeout_seconds`。

超时后的日志示例：

```text
Claude stream (Issue #19: ...) timed out after 14400s; terminating: claude ...
Claude stream (Issue #19: ...) inactive for 1200s; terminating: claude ...
Agent command failed for Issue #19; asking agent to recover (1/5).
```

### Fix Agent 与 Recovery Agent

在把 agent 修改提交进仓库前，runner 会先运行 `verification_commands`（本轮仅纯 Markdown 改动时跳过这次提交前验证，staging 后的验证仍运行）。为了让 agent 从一开始就清楚交付门禁，**首次实现 prompt、Fix Agent prompt、Recovery Agent prompt 都会包含 verification 上下文**：

- 首次实现 prompt 会列出完整的 `verification_commands` 列表，让 agent 在写代码时就知道最终要通过哪些检查。
- Fix Agent 和 Recovery Agent 会附带具体的失败命令、exit code、stdout/stderr，而不是只给一句抽象描述。

当验证失败时，runner 不会立即进入完整的 Recovery Agent，而是先尝试一次更轻量的 **Fix Agent**：

1. **Fix Agent 层**
   - Fix Agent 的 prompt 包含当前 verification 失败信息以及完整的 `verification_commands` 列表，并明确要求：只修导致失败的代码/测试；不要改 evidence、PRD Acceptance Checklist、commit request；不要切换分支或 push。
   - Fix Agent 使用 `fix_timeout_seconds` 作为超时预算，未配置时回退到 `timeout_seconds`。
   - Fix Agent 成功后，runner 会再次验证并尝试通过 commit proxy 提交；失败则进入完整的 Recovery Agent。
   - 通过 `fix_agent_enabled = false` 可以整体关闭这一层，staged 验证失败会直接升级到完整 Recovery Agent，避免在明显不适合局部修复的仓库里多消耗一次 agent 调用。

2. **完整 Recovery Agent**
   - 只有 Fix Agent 失败后，runner 才会启动完整的 Recovery Agent，基于更完整的上下文重规划实现。
   - Recovery Agent 的 prompt 包含格式化后的 failure summary，以及原始 verification 失败输出（命令、exit code、stdout/stderr），避免重复踩同样的坑。
   - Recovery Agent 使用 `recovery_timeout_seconds` 作为超时预算，未配置时回退到 `timeout_seconds`。
   - 如果该 agent 在 `agent_spec` 里声明了 `supports_resume`，且 worktree 记录仍标记为未完成，这一轮**优先续传原会话**（`--resume <session_id>`，session id 来自 worktree 局部记录）而不是把失败摘要塞进一个全新 prompt；完整成功的 session 不会被下一次新执行复用。详见「崩溃对账与 Agent 会话续传」。

这一分层修复的目的是把大量常见的 lint/类型错误（如 agent 遗漏 import、简单单测失败）用更短的超时和更聚焦的 prompt 解决，避免动辄调用一次完整的 recovery agent。

默认 Fix/Recovery prompt 先要求定位失败命令与受影响范围，以证据区分环境问题、既有失败和本次回归；先跑最小相关检查修复根因，再执行现有最终门禁。分类不会自动豁免失败或修改测试缓存策略。默认 pre-PR review 要求完整收集问题后，在同一会话逐项修复、自验并报告实际结果；共享 review/supervisor 修复 prompt 要求逐项说明修复或有证据的异议。后续审查聚焦修复与受影响边界，仍核对最终代码树所需的验证与独立证据。自定义 `pre_pr_review.review_prompt_template` 会覆盖默认审查规则，维护方需同步这些约定。

Fix Agent 的每次启动、修复成功、修复失败以及被配置关闭跳过都会写入 runner 日志（`Starting Fix Agent` / `Fix Agent repaired` / `Fix Agent failed` / `Fix Agent disabled`），可以据此统计这一层的实际触发率与成功率，评估是否值得为仓库保留或关闭。

### 交付收尾层（Closeout Agent）

提交前的仓库检查通过后，Runner 还会核对 PRD、Change Log 和 Realistic Validation 证据。Closeout Agent 可以根据已有证据补齐交付记录。它不能假定提交请求已经写入或独立验证已经通过。

PRD 归档检查早于提交后的独立 verifier。若某项依赖尚未执行的 verifier 或 PR 评审，先完成其中可执行的工作并保存证据，保留原空框，按「验证阻塞」填写 `Validation blocker` 和 `Validation follow-up`，追加 Change Log。归档后仍须通过后续证据和验证门禁。人工验收项保留给人确认。

#### PRD Agent 自主返工 {#prd-agent}

新版提交子图 `builtin-v6` 的 `delivery.prd` 通过原只读监督调用选择下一步。监督须逐项核实全部实现。通过时只在一行内原样返回一个已核实的变更文件的仓库相对路径，保留文件名内的空格。多文件交付也只选一个能证明交付的文件，不能拼接路径或附加说明。旧 `UNKNOWN` 缺口沿原恢复路径处理。新回复示例为 `UNKNOWN {"gap":"编辑入口拒绝保存","next":"验证保存回读","action":"repair_self","reason":"已定位入口校验，可独立修复"}`。包含 `id`、`related` 在内总长最多 4096 字符。重复动作、缺依据、同时声明通过和缺口、异常退出均不授权写入。

默认开放通过、交还原执行者、自修和求助。委派须由定义显式开放并限制预设，单纯注册 Agent 不授予委派权。检查节点记录 `repair_reviewer`、`repair_action`、`repair_reason` 和可用次数。沿 `prd → implement` 返工时核对下一次实现的 `repair_selected`、剩余预算及实际调用。自修或委派只换一轮，单独写会话结束后仍需重新测试、另开只读会话复核，再过独立 verifier。后续普通返工仍由原执行者处理。独立 verifier 的修复边、收尾重验和已有提交复查不接手这次决定。

`blocked` 需说明进度和待决问题，按原人工交还流程恢复。越权、预算耗尽、人工接管和异常退出应分别查看节点输出和调用记录。结果未明时先核对工作树，禁止盲目重发。存量 `builtin-v5` 按冻结的旧图继续，没有新增动作授权。自定义流程参见[自主返工示例](configurable-workflows.md#agent-repair)。

恢复指令由失败节点决定。仓库检查失败时，先定位失败命令和断言。缺少验收证据时，按原条件重跑受影响的入口。PRD 实现未核实时，先对照认领版本和实际调用链，补齐能独立完成的行为。只读核实可集中反馈多个关联缺口和验证建议，Runner 脱敏后交给执行器核对。详见[交付复查与成效统计](../architecture/prd-delivery-metrics.md)。旧版 `UNKNOWN`、格式异常或只提供建议时，仍保留 WIP。接续时若已从原始 Git 对象读回基线，执行器会收到更新后的任务，历史记录保持原样。

同一轮执行中，若 PRD 交付失败的报错和工作树指纹连续相同达到 `fresh_session_after` 次（默认两次），Runner 会在下一次常规恢复时换用新会话，要求对照原始需求和实际改动集中处理剩余缺口。持续相同的失败只触发一次切换。文件或错误变化、指纹读取失败或尝试不连续时重新计数。切换沿用原有预算，既不提前停止，也不增加重试次数。

**Closeout Agent 是修复阶梯的第三层**，只接住这四类失败：

| 收尾类失败 | 触发点 |
|---|---|
| 验收清单有未勾项 | `_validate_prd_checklist` |
| PRD 改了但 Change Log 缺失 / 为零条 / 未追加 / 字段不全 | `_validate_prd_change_log` |
| 结构化证据清单（`evidence.json`）字段格式非法 | `validate_evidence_manifest` 的清单解析层 |
| 前端有改动但证据目录缺截图 / 录屏 | `ensure_frontend_visual_evidence` |

**明确不接这三类**，它们保持整轮重跑：

- RV 命令被 keda 复跑后未通过或超时（`ensure_validation_commands_pass`）；门禁一次聚合全部未通过项，不再只报第一条
- 证据目录为空、证据与清单覆盖不匹配、证据文件交叉污染、缺 negative control、产物健全性不达标
- RV 辅助脚本放错位置（`ensure_no_misplaced_evidence_helpers`）

理由是这三类表达的是「行为没做对」或「验证没真跑过」，让一个轻量 pass 去消除这类信号等于自拆验证体系。

分流依据**不是匹配错误文案**，而是在抛出门禁错误的那行代码上显式声明分类（`DeliveryGateFailureKind`）。门禁文案是会随 prompt 调优被改写的英文散文，用正则分流必然漂移，且漂移方向恰恰最危险。未显式声明的抛出点默认按真失败处理，因此新增门禁时漏标的后果是「少省一点时间」，不是「门禁被绕过」。

一次收尾的完整流程：

1. **快照** —— 记录 worktree 改动路径的内容摘要、canonical PRD 全文、证据目录文件清单。
2. **启动收尾 agent** —— 复用当前轮次已选定的 agent（不引入「收尾用哪个 agent」这个新配置维度），prompt 只含该门禁失败与收尾约束，超时按类别取 `closeout_timeout_seconds` 或 `closeout_visual_timeout_seconds`。
3. **越界检查** —— 再取一次快照，比对内容摘要。收尾 pass 只被允许改 canonical PRD（含其归档目标路径）与证据目录；出现任何其他被改动的路径即判本次收尾失败。这条**不靠 prompt 约束**，靠 runner 自己比对强制。
4. **完整门禁链重跑** —— PRD 交付 + 证据齐备 + RV 脚本位置 + RV 命令复跑，全过才算收尾成功。

5. **留痕** —— runner 比对收尾前后的 PRD 文本与证据清单，算出「本轮勾了哪几项 / 追加了哪条 Change Log / 新增了哪些证据文件」，以 `delivery_closeout` + `recovered=true` 记一条 attempt，同步到 Issue 的尝试历史评论。**这份记录不采信 agent 自述**——agent 可以在总结里说谎，前后文本差异不会。

runner 在 commit proxy 固定实现提交后复跑 RV，并确认 PRD 执行侧收尾、验证证据与仓库验证命令均已通过；随后先 push 分支并创建或复用 Draft PR，再启动要求工作树干净的独立 verifier。这个 Draft PR 先保持未签核状态，不添加 `validation/verifier-passed`。verifier 通过后才进入 pre-PR review；reviewer 若提交补丁，runner 会先移除已有 verifier 通过标签，再对新的 HEAD 重新执行 RV 和独立 verifier。复用已有本地提交的发布路径也会先发布 Draft PR，再执行发布前审查与最终复核。最终复核失败时保留 Draft PR 供修复，不沿用旧提交的 verifier 结论，也不保留旧的通过标签。

任一环节失败即升级为整轮重跑，与本层落地前的行为一致；同时 runner 会把收尾 pass 对 PRD 的编辑**原样撤销**。验收清单是这几道门禁里唯一没有独立验证源的一道（门禁只问「还有没有未勾项」），失败的收尾若把一个举不出证据的勾留在 worktree 里，随后的完整重跑会把它当成既成事实收下，「举证后才可勾选」就成了空话。越界写入的其他文件不撤销，按设计交给完整重跑重新处理。

收尾 pass 的 prompt 要求：勾选任何验收条目前必须指认出它依据的证据文件或命令输出；举不出依据的条目保持未勾并说明原因；不得修改源码、测试与 RV 命令；不得为了让条目通过而弱化、删除或改写条目文本。

日志关键字：`Starting Closeout Agent` / `Closeout Agent repaired` / `Closeout Agent failed` / `Closeout Agent disabled` / `Closeout Agent modified out-of-scope files` / `Delivery gates still fail after closeout`。收尾耗时进入 attempt 的 phase 分解（`closeout`）。

通过 `closeout_agent_enabled = false` 可以整层关掉，四类收尾失败回到整轮重跑。这个键走的是逐仓库配置路径，在目标仓库自己的 `.kedacode.toml` 里改完下一轮轮询即生效。

### Issue 人工接管与交还

在看板选择一个未关闭的任务，点击「人工接管」并确认。接管和交还都只在确认后修改标签。点击「取消」会保留当前状态，旁边的刷新按钮只同步任务。如仓库缺少 `human/taken-over` 标签且接管失败，可在目标仓库运行 `kc labels sync` 后重试。运行该仓库调度的各台机器都应升级到支持此标签的版本。

看板按「人工已接管」筛选并显示当前数量，详情保留原执行状态。接管只增添控制标签，保留 PR、工作树、原队列标签与自动合并授权。Console 审计按 `take_over_issue` 和 `return_issue` 分别记录，统计次数时只计 accepted。直接在 GitHub 打标的操作可查 Issue 时间线。

接管期间暂停领取、恢复、自动修复与合并。已有命令可能仍在执行，接管标签不保证进程立即退出。确认执行器已停止后再修改工作树。若要立即中止正在运行的独立 verifier，使用下文的验证接管操作。内置阻塞巡检会排除接管任务，已注册的旧配方需更新后生效。

点击「交还 Keda」只移除控制标签。原来已就绪的任务可重新派工，已有合并授权重新生效。失败或阻塞的任务仍需重试或解阻。交还不会清除独立验证的安全保持位，也不代表验证通过。

### 运行中独立 verifier 的人工接管

独立 verifier 在 Draft PR 发布后启动、要求工作树干净，且可能长时间占用一个 worktree。当操作员判断某个 Issue 的这轮验证方向不对、想立刻自己接手 PR 时，可以在管理终端的该 Issue 详情里点「接管此 Issue」，**只停这一个 Issue 当前正在跑的 verifier**——不动 daemon、不影响同仓其他 Issue、也不停整个 runner。

界面上的状态与动作都来自两个契约名，排查时按这两个键搜：

- **`active_verifier`**：Issue 详情响应（`GET /agent-runner/issues/{issue_number}`）新增的只读字段，由 `active_verifier_projection()` fresh-read 控制行得到，字段为 `run_id`、`head_sha`、`state`、`can_take_over`、`pr_number`、`autopilot_hold`。`state` 取值就是控制行状态机的八个值：`running` / `takeover_requested` / `taken_over` / `takeover_failed` / `verifier_completed` / `verifier_stale` / `pr_merged` / `expired`。没有受控运行时该字段缺省，界面不显示接管按钮——状态**不**从生命周期事件推断。
- **`take_over_verifier`**：Issue 级白名单动作（`POST /agent-runner/console/repositories/{repo_id}/issues/{issue_number}/actions`，body 带 `action`、`run_id`、`head_sha`），与 `retry_failed` / `blocked_continue` / `recover_failed_publish` 同一入口。缺 `run_id` 或 `head_sha`、或绑定超长（`run_id` > 128、`head_sha` > 64）一律直接 `400`——长度护栏在 handler 里，不让模型校验把它漂成 `422`。它跟 `kc run --takeover`（停 daemon 并接管其**全部**在途 Issue）不是同一件事，后者是全局、破坏性的。

接管的语义边界（这些是刻意设计，不是缺陷）：

- **精确绑定运行身份**。接管请求只携带页面从 Issue 详情读到的 `run_id` 与 PR `head_sha`，后端以共享的本地 SQLite 控制面（`issue_run_control` 表）做 CAS：仅当控制行仍是本次 `run` 且 HEAD 未漂移时，原子登记取消意图并立即落下 `autopilot_hold`。HEAD 已变、运行已结束或找不到受控运行时一律回 `409`，界面据此提示「HEAD 已变化 / 运行已结束 / 状态已变化」，绝不伪装成交班成功。`202` 还多一条持久性前提：CAS 未命中却仍读到同一 `run`/HEAD 的 `running` 行（CAS 与回读之间的并发窗口）时，存储层**重试一次**并要求回读离开 `running`；两次都空手就回 `409` 的 `state_change_conflict`——一个没写进库的取消意图不得被记成受理，也不得在 Console 审计里出现 `accepted`。
- **停的是进程树，不是队列**。登记后 runner 侧的进程 watchdog 按秒级探针回读控制行，命中即只 `SIGKILL` 该 verifier 子进程组并回收；父 runner 与被监督的进程都存活。协议路由器必须把取消探针一路传到实际承载 agent 子进程的 watchdog，不能在输出协议边界丢掉它。终止身份（进程组 + 创建时刻）在 `Popen` 之后只读一次，取消落地后的二次拆除复用它——子进程被回收后 `pid` 可能已被复用，再按 `pid` 取一次进程组就会把信号发给无关进程。
- **取消≠通过**。被接管的 verifier **不产出任何 verdict**（没有 PASS/RED/YELLOW，也绝不写 `validation/verifier-passed`），并落到 review 态标签（由 `config.labels.review` 承载，当前规范名是 `agent/automated-review-passed`；旧文档与旧 capture 里写作 `agent/review` 的是同一个状态位），**同一次写入补上人工待办标签 `human/awaiting-review`**（`config.labels.human_review`）：交班的语义就是「这轮交给人」，而 `synchronize_human_review_label()` 会跳过获自动合并授权的 Issue（`auto-merge` 或 `prd-auto-merge`），若交班时不直接补待办，`autopilot_hold` 虽已闸住 supervisor / 工作流修复节点 / merge queue，界面上却没有任何人工待办可寻。人工待办是独立维度，不属于互斥的 workflow labels，因此可与 review 态并存；`autopilot_hold` 在接管 CAS 受理时已生效，不等进程树退出。这个保持位让 post-PR supervisor、工作流修复节点与 autopilot 合并队列**fail closed**——即便仓库关了 `require_verifier_pass`，也不会把这轮当成验证通过去自动合并。PR 保持 Draft 交人工处理。
- **交班以回读为准**。请求返回 `202`（处理中）只代表取消意图已登记，界面继续轮询控制行投影，直到状态离开 `running`/`takeover_requested` 落定为「已交给你审查」才确认交班完成；随后重扫所属仓库并重读详情标签，使 Dashboard 列表和标签面板都更新为人工 review 状态。超过阈值仍未确认时提示「仍在停止」，界面绝不自称「已停止」。这条轮询**不**以"请求由本机发出"为前提：接管卡可能在控制行已经是 `takeover_requested` 时才挂载（页面重载、Issue 重开、第二个操作员），此时同样按交班节奏继续重读。`takeover_failed` 是终态但不是死路——界面按可重试呈递（说明本轮不会产出 verdict、保持位仍在），并给出重新读取的入口，新一轮 verifier 登记后即可再次接管。

竞态同样按 fail-closed 收敛：若 verifier 恰好在接管登记的同一刻自然完成，二者只有一个赢家胜出（完成→接管拿到 `completed_conflict`，接管→完成落 `taken_over`）；接管之后 HEAD 又漂移，则该运行标为 `verifier_stale`、旧的 verdict 作废；外部把 PR 合并则控制行转 `pr_merged`。`autopilot_hold` 只会在**同一 run、同一 HEAD 的全新 verifier GREEN 发布前后都通过 GitHub fresh-read 核验后**清除；存储不可读或最终合并前发现 hold 时，自动处理继续 fail closed。

日志关键字：`cancelled by a human takeover` / `timed out after` / `Could not save verifier response to` / `Verifier GREEN for issue`。等待循环的代码因单文件 1000 行上限拆到了 `agent_runner_verifier_response_log.py`（响应落盘、超时、人工接管取消）与 `agent_runner_verdict_pr_effects.py`（verdict 的 PR 侧副作用），但**这些行仍记在 logger `backend.core.use_cases.run_verifier_agent` 名下**——模块文件变了名字没变，按 `grep run_verifier_agent` 依旧能一次看到「被人工接管取消」与「超时」两类关键行，不必按新文件名分别搜。

接管与发布的竞态还有两条行：`takeover race or external change`（verdict 已不适用于当前 HEAD，作废不发）与 `PR merged or HEAD drifted during verdict side effects`（副作用中途 PR 被外部合并/HEAD 漂移，旧 verdict 作废并落保持位）。它们出自 `agent_runner_verifier_publication.py`，同样**记在拆分前的 `backend.core.use_cases.agent_runner_publication` 名下**，按发布流程 `grep agent_runner_publication` 即可与其余发布告警一并看到，不必按新文件名搜。

队列发现和单轮派发由 `agent_runner_orchestration_queue_pass.py` 负责，单个 Issue 的执行、认领和故障收尾由 `agent_runner_orchestration_runtime.py` 负责。发布阶段调用 `agent_runner_local_commit_reuse.py` 检查并复用已有本地提交，复用日志仍记在 `backend.core.use_cases.agent_runner_publication` 名下。

> 边界与保真度：接管是「单 Issue、精确 run_id+HEAD」的可控停止，作用域由共享 SQLite 控制面而非进程内状态界定，因此跨 runner/daemon 进程同样成立。它**不**等价于停止整个 runner，也**不**是任何「验证通过」的记录——把它当作「把这轮交回给人」的信号。

### 独立验证判红后的发现者定向修复

当首次独立验证（`commit-stages` 的 `verifier` 节点）或审核改动 HEAD 后的最终复验（`publication` 的 `final_verify` 节点）产出可信、完整的结构化 `RED` 结论（`VerifierRedVerdictError`）时，工作流会将任务路由到统一的受控修复节点（`delivery.repair`，见 `verifier_led_repair.py`），而不是直接终止交付：

- **可信判红与故障区分**：只有具备合法 `<!-- kc:verifier-verdict risk=red -->` 标记、通过接管 CAS 且工作树未漂移的结论才进入定向修复。超时、缺失标记（即使正文含 `RED` 字样）、工作树漂移走原有故障路径；若报告包含 `<!-- kc:verifier-needs-human -->` 审批标记则直接交接人工，不启动写调用。风格或非阻断建议走 `yellow` 放行，不触发返工。
- **修复者选择与能力回退顺序**：
  1. 发现者在 `run` 用途具备写权限、支持续传且本次验证返回了明确归属的 `session_id` → 续传发现者原会话（`verifier_resume`）；若续传在产生任何写副作用前即失败（例如会话过期），自动无副作用回退到同执行器全新会话并携带原反例。
  2. 发现者有写权限但不支持续传或无有效会话 → 发现者新开会话（`verifier_fresh`）。
  3. 发现者仅有只读权限 → 转回具备写权限的原开发者新开会话（`builder_fallback`），绝不放宽只读沙箱。
  4. 均不可用或需人工审批 → 保留反例并停止（`blocked`）。
- **单向收敛与定向独立复验**：发布阶段的冻结图（`publication-stages.json`）将 `delivery.review` 拆为 `review → final_verify → repair → final_verify → publish`。修复提交后**不再回跳会改代码的 `review`**，直接执行仓库验证与定向独立复验（聚焦核验原反例是否消除与本次改动是否引入回归）。复验者按三级顺序选取：① 未参与本次修复的异执行器新会话；② 策略禁止原开发者且无第三方执行器时回退为同执行器全新独立会话（严禁续传修复会话，自签会被门禁拒绝）；③ 无合规候选时阻塞。同 SHA 纯证据补充仅允许更新被 gitignore 的证据目录并须检测到实质变更，不制造空提交且强制重验。
- **共享预算与接管保护**：提交与发布阶段共享 `max_recovery_attempts` 剩余额度，发布阶段通过冻结图参数 `final_verify.max_repair_attempts`（默认 `1`）叠加单阶段上限；耗尽仍判红时干净停下交接，维持「PR 存在 ⟹ 复验已通过」契约。修复前、提交前均复核认领租约、本地分支、预期 HEAD 与远端分支，遇接管或外部漂移立即停止并保留现场。

### WIP checkpoint 不合并

在实现或恢复阶段，runner 可能通过 `checkpoint_uncommitted_progress` 把进度保存为 `[Agent][WIP] Issue #N checkpoint`，供下一名执行器续作。后续实现提交会保留这些历史。重试耗尽时仍可按下文的交班流程发布明确标注 WIP 的草稿。

runner **不在 publish 前对 WIP checkpoint 做 squash**：

- 正常成功流程中，最终功能 commit 已经位于 WIP checkpoint 之上，`git reset --soft` 式的压平无法触发或会引入历史重写风险。
- WIP checkpoint 的历史噪音在最终合并 PR 时，由 GitHub/GitLab 的 squash merge 收敛为一条干净历史。
- checkpoint 的跨 claim 续作价值被完整保留。

checkpoint 的 `git add` 只使用 git 仍能匹配的路径（非禁改、且在工作区或 index 中存在）。这一点对**归档之后才失败**的尝试尤其关键：PRD 交付门禁（`ensure_prd_delivery_ready`）会用 `git mv` 把 PRD 从 `tasks/pending/` 移到 `tasks/archive/`，此后 `git status` 仍报告 `tasks/pending/` 源路径，但它在工作区和 index 里都已不存在——把它塞进 pathspec 会让整条 `git add` 以 `fatal: pathspec ... did not match any files`（exit 128）失败，连 agent 真正的在途代码一起丢掉，而 checkpoint 失败只记 warning，很容易被忽略。已 staged 的重命名与删除本身仍在 index 中，`git commit` 会照常带上，因此剔除这些 pathspec 不会丢内容。

### 跨 claim 失败交接与失败 Draft PR

recovery 预算耗尽不是终点，而是**交班点**。此前只有同一个 claim 内的重试带着失败上下文（`run_agent_execution_loop` 每轮把 `recovery_failure_summary` 拼进 recovery prompt）；跨 claim 的唯一入口 `build_progress_continuation_prompt` 既不读 Issue 评论、也不读 attempt 历史与 agent 自述，而 `_reuse_existing_local_commit` 又**不跑 verifier gate**——于是"上一轮 verifier 为什么判红"没有任何路径跨过 claim 边界，接手的新 claim 只能从 WIP 快照与 PRD 反推，同一个坑反复踩。

现在耗尽路径补上三步（触发点在 `agent_runner_issue_handlers._process_ready_issue` 的耗尽 `except` 分支，实际写入步骤因单文件 1000 行上限拆到了 `agent_runner_failure_handoff.py`，但**这些行仍记在 logger `backend.core.use_cases.agent_runner_issue_handlers` 名下**——模块文件变了名字没变，按 `grep agent_runner_issue_handlers` 依旧能一次看到整条交接链路的告警）：

1. **写交接记录**：一条带 `<!-- kc:failure-context checkpoint=… attempts=… verifier=… evidence=… -->` marker 的 Issue 评论，正文由 `format_failure_context_comment` 渲染，复用既有的 `format_attempt_history`，verifier 结论取自 `MaxRetriesExceededError.attempt_results[*].detail`。
2. **发布同源的人读表面**：`checkpoint_sha` 非空时调用既有的 `publish_changes(..., require_prd_archived=False)`，发布或按分支复用同一个 Draft PR，并在 PR 正文尾部固定附一段指向该交接评论的回链（`<!-- kc:failure-context-ref -->`，重复耗尽时替换而非叠加）。
3. **回灌下一轮**：新 claim 构造 continuation prompt 时按 latest-wins 读回**最近一条**交接记录（`find_latest_failure_context_comment`），经 `truncate_failure_context_for_prompt` 限量截断后注入。

必须知道的边界：

- **触发条件只有 `MaxRetriesExceededError`**。`ProviderCapacityError`（限流/容量）不代表本轮工作未通过，`KeyboardInterrupt` 是用户主动中断且没有 `attempt_results`，二者保持既有行为：不写交接记录、不发布 PR。
- **没有安全 commit 时不发布任何 PR**（干净工作树 / 分支不符 / 改动全为禁改路径 → `checkpoint_sha is None`），但交接记录仍然写出——"无 commit 也要交班"是刻意覆盖的一格。
- **交接评论是唯一事实源**。Draft PR 正文只是"发布那一刻的快照"：`create_draft_pr` 命中已开 PR 时直接返回、不改写正文，所以正文可能落后。回灌和人的回溯都以交接评论为准。
- **`require_prd_archived=False` 是本功能唯一放宽的安全检查**，只在耗尽路径显式传入，默认值仍是 `True`；forbidden paths、evidence 泄漏、remote 与 branch 校验全部照旧。`tests/test_agent_runner_publish.py` 用白名单钉住允许点，新增泄漏会让测试失败。
- **不新增标签、状态枚举、失败判定器或门禁**。失败 Draft PR 拿不到 `validation/verifier-passed`，签核、合并与归档由**既有**门禁拒绝——包括有人手动把 Draft 标志取消之后仍然如此。
- **失败性质不进机器状态**：产品失败还是审核事故，只由 Agent 在正文里陈述，机器不核对。缓解是正文回链原始诊断（证据目录、verifier response log）供人自行对照，且无论正文怎么写都改不了标签与合并态。
- **交接记录可能把下一轮带偏**：回灌的是上一轮的结论，若它本身就错，错误会被继承。因此 prompt 明确标注这是"上一轮的陈述而非裁定"，且只取最近一条。
- **快照是 WIP 中途进度**，可能连编译都不过，不是"实现做完了但没过验收"。交接记录与 PR 正文都显式写明这一点。
- agent fallback 阶梯会为每个候选 agent 各耗尽一次，因此一次 claim 可能留下多条记录；每条对应一次真实快照，下一轮按 latest-wins 只读最近一条，PR 仍按分支复用同一个。

人工验证方式（runner 不产出这类证据，需人实际执行）：把一个 PRD 打到 recovery 耗尽，然后在 Issue 上找 `kc:failure-context` 评论、在 PR 列表找该分支的 Draft PR，确认 `gh pr view <N> --json labels,mergeable` 里没有 `validation/verifier-passed` 且签核/合并被拒、PRD 仍在 `tasks/pending/`；再重新 claim 同一个 Issue，确认续作 prompt 里出现了上一轮的结论。

### 非 claude agent 的实时输出（PTY）

`claude`、Codex 与 OpenCode 通过结构化 JSONL 输出事件；pi 也使用自己的 JSONL 事件流。Kimi 与 plain profile 仍可能在 stdout 是管道时把输出从行缓冲切成**块缓冲**，所以 runner 对这些路径使用伪终端（PTY）显示实时进度。

为此 runner 在跑**非 claude** agent 时改用**伪终端（PTY）**：让子进程以为 stdout 是终端，从而恢复行缓冲、实时吐出进度。stdout/stderr 合并到同一 PTY（顺序自然、无双管道死锁），随后接入与 claude 相同的输出通道——并行时进入每个 Issue 各自的面板与日志文件（见下文「并行处理 Issue」）。`still running after Ns` 仍是正常的存活心跳，不是报错。

> PTY 只能让**会输出但被缓冲**的 agent 实时可见；如果某 agent 本就几乎不打印进度，PTY 也变不出内容。

# 发布前安全边界：自动合并开关、禁止提交的路径模式
[agent_runner.safety]
# 是否允许全仓自动合并 PR（默认 true）；
# 与 agent_runner.autopilot.enabled 同时为 true 才会真正生效（合并队列）。
# 设为 false 后，仍可由 Issue 的 auto-merge / prd-auto-merge 标签单独授权。
auto_merge = true
# 提交前禁止变更的路径通配模式
forbidden_path_patterns = [
    ".env",
    ".env.*",
    "secrets/*",
    "docker-compose.prod.yml",
]
# 例外匹配后会覆盖上方任意禁改模式；仅配置范围明确的安全模板。
forbidden_path_exceptions = [
    ".env.example",
    ".env.*.example",
]

# Autopilot 快速档（合并队列）
# ---------------------------------------------------------------------------
# 启用后，supervisor approve 的 PR 不再停在"等人合并"，而是被一条串行
# 合并队列消费：verifier 门禁 → 自动签核 → rebase → 全量验证 → 禁改终扫
# → 等 checks 全绿 → squash 合并。
#
# 两个开关同时为真才对全仓 PR 自动合并；新配置默认同时开启。
# 任一设为 false 都会关闭全仓自动合并；保留 autopilot 时，Issue 标签仍可单独授权。
#
# 迁移提示：新配置默认开启全仓自动合并；旧仓库级配置中显式保存的 false
# 仍然有效。要启用该仓库，请在 .kedacode.toml 中把两个开关都设为 true。
[agent_runner.autopilot]
# 主开关。默认 true；设为 false 时合并队列整段 no-op，包括 Issue 标签授权。
enabled = true
# 仅支持 "squash"。非法值在配置加载期直接拒绝。
merge_method = "squash"
# 当 Issue 需要 validation 时，是否要求关联 PR 的 validation/verifier-passed 标签先存在；
# 缺失则本轮跳过，留给 verifier / repair 流程。
require_verifier_pass = true
# verifier 绿灯后自动替人工勾选 PR body 的 Realistic Validation sign-off 清单
# （与 marker 评论均幂等）。
auto_sign_off = true
# 等 PR checks 全绿的最大秒数；超时则放弃本轮合并（不阻塞后续 PR）。
merge_check_timeout_seconds = 1800

# Backlog 持续调度（与自动合并独立）
[agent_runner.backlog]
# daemon 是否自动发现并推进 pending PRD；默认关闭
auto_advance = false

# 配置迁移：旧版本的 autopilot.enabled 曾同时控制 Backlog 调度；现在它只作为
# 自动合并门之一。原有值不会复制到 auto_advance；要继续自动推进请显式设为 true。

# Realistic Validation 证据门禁配置
[agent_runner.validation]
# 是否启用 Realistic Validation 证据门禁
enabled = true
# worktree 内证据目录根；默认 tasks/evidence 时按任务分子目录
# （tasks/evidence/<prd-stem>/，无 PRD 的 Issue 用 issue-<N> 兜底），
# .md 文本报告经 .gitignore 白名单进版本库，原始产物被排除。
# 显式配置为其它值（如 legacy 的 .iar/evidence）则保持整目录排除的旧行为。
evidence_dir = "tasks/evidence"
# orphan 证据分支前缀
branch_prefix = "kc-evidence/"
# 是否逐项检查证据文件格式
evidence_format_check = true
# 是否用 agent 解析 PRD 中的格式要求
parse_evidence_format_with_agent = true

# 实现 Agent 的 prompt 模板；默认 phase 与自定义阶段模板
[agent_runner.prompts]
# 默认使用的 prompt 阶段
default_phase = "execution"

[agent_runner.prompts.phases]

# Draft PR 创建前的 AI review 门禁（push 之后、PR 之前）
[agent_runner.pre_pr_review]
# 是否启用 Draft PR 创建前的 AI review
enabled = true
# 执行 review 的 agent：auto / 任意已注册 agent 名（内置 codex / claude / kimi / pi / codebuddy / qoder / opencode / mcode / dsh）
review_agent = "auto"
# 谁修复 review 报出的问题：self（审核者自己修，默认，与历史行为一致）/
# executor（交回本次实现者）/ 任意已注册 agent 名。注意与
# [agent_runner.runner].fix_agent_enabled 区分：后者是本地验证失败时的轻量修复 agent，
# 与本键无关。
repair_agent = "self"
# 是否允许实现 agent 与 reviewer 为同一个；为 false 时从 agent 注册表里取第一个
# 不等于实现者的 agent（不再硬编码 codex）
allow_same_agent = true
# review 不通过时的最大修复轮数（默认 2，最后一轮允许 reviewer 提供最终修复 commit request）
max_attempts = 2
# 单次审核进程的墙钟上限和静默上限（秒）。静默上限设为 0 可关闭。
timeout_seconds = 1800
inactivity_timeout_seconds = 600
# 有 findings 但缺少补丁或提交请求时，同一轮内提醒修复者的最大次数（默认 1）
commit_request_reminder_attempts = 1
# 自定义 review 提示词；空列表走代码默认模板，默认模板会调用 code-reviewer skill 并要求输出 findings JSON 数组
review_prompt_template = []

# Draft PR 创建后的自动 supervisor 配置
[agent_runner.post_pr_supervisor]
# 是否启用 post-PR supervisor
enabled = true
# 执行 supervisor 的 agent
supervisor_agent = "auto"
# 谁执行 supervisor 判定后的代码修复：self（supervisor 自己修，默认）/
# executor（交回本次实现者，拿不到本次实现者时按 Issue 标签回落并在日志中注明来源）/
# 任意已注册 agent 名
repair_agent = "self"
# supervisor 自动修复轮数上限；rebase 冲突按当前待重放提交计数，推进后重置
max_repair_attempts = 2
# supervisor agent 进程崩溃（API / 网络等基础设施错误）时同一 cycle 内的最大重试次数
max_agent_crash_retries = 5
# 崩溃重试的初始退避秒数，之后每次重试翻倍
crash_retry_initial_backoff_seconds = 30
# 崩溃重试单次退避等待的最大秒数
crash_retry_max_backoff_seconds = 600
# 命中这些路径前缀的文件 diff 全量进入 supervisor prompt，其余按预算截断
key_paths = []
# 非关键路径文件 diff 的字符预算
max_diff_chars = 6000
# 是否把历轮未解决 findings 注入下个 cycle 的 supervisor prompt
previous_findings_injection_enabled = true
# 跨 cycle finding artifact 落盘目录（worktree 相对路径，已被 .kedacode/ gitignore 排除）
findings_artifact_dir = ".kedacode/state"

# 交互式决策（kc ask）配置
[agent_runner.interactive_decision]
# 是否启用 kc ask
enabled = true
# 默认 planner agent
default_agent = "claude"
# 决策日志输出目录
default_output_dir = "logs/agent-runner/decisions"
# 规划 agent 超时秒数
planner_timeout_seconds = 120
# 输入上下文最大字符数
max_context_chars = 24000
# 是否允许 kc ask --yes 跳过确认
allow_execute_yes = true

# 多 agent 审议（kc deliberate）配置
[agent_runner.deliberation]
# 默认审议轮数
default_rounds = 2
# 默认汇总 agent
default_synthesizer = "claude"
# 审议会话输出目录
default_output_dir = "logs/agent-runner/deliberations"

# 审议角色：架构师
[agent_runner.deliberation.profiles.architect]
agent = "claude"
role = "architect"
behavior_prompt = "You are an experienced software architect. Analyze the requirement from a system design perspective. Focus on modularity, scalability, and maintainability."

# 审议角色：质疑者
[agent_runner.deliberation.profiles.skeptic]
agent = "kimi"
role = "skeptic"
behavior_prompt = "You are a skeptical reviewer. Challenge assumptions, identify risks, and point out edge cases. Ask hard questions that others might miss."

# 审议角色：实现者
[agent_runner.deliberation.profiles.implementer]
agent = "codex"
role = "implementer"
behavior_prompt = "You are a pragmatic implementer. Focus on feasibility, concrete steps, and implementation details. Highlight what can be built and what resources are needed."

```

仓库本地 `.kedacode.toml` 可覆盖 `labels`、`git`、`worktree`、`runner`、`memory`、`safety`、`autopilot`、`backlog`、`validation`、`prompts`、`pre_pr_review`、`post_pr_supervisor`、`daemon`、`generated_content`、`interactive_decision`、`repl` 和 `deliberation`。`config.toml` 继续保存全局默认值、环境级设置和 legacy registry，不应保存 token、API key 或账号凭据。

#### `generated_content` 不由 `kc init` 写入

脚手架只在文末留一段注释示例，不写入 `[agent_runner.generated_content]` 任何键。写入等于把当时的
代码默认值钉死在每个仓库里，之后默认值升级（例如 `mode` 从 `template` 改为 `agent`）就传不到
已初始化的仓库。需要偏离默认值时取消注释，**只写要改的键**，其余继续继承（合并规则见
下文「生成模式与回退」一节）。旧版脚手架已经写进去的钉子用 `kc config migrate` 清理，见下一小节。

#### 迁移旧脚手架钉死的 `generated_content`（`kc config migrate`）

早期的 `kc init` 会把整段 `generated_content`（含 `mode = "template"`、`output = "json"`）逐项
写进 `.kedacode.toml`，这些仓库因此一直停在 template 模式，跟不上新的默认值。`kc config migrate`
清掉这些旧钉子，让仓库重新继承当前默认值：

```bash
# 先预览：列出将清掉的键与完整 diff，不写文件
kc config migrate --dry-run --repo /path/to/repo

# 确认后执行（省略 --repo 则处理当前 Git 仓库）
kc config migrate --repo /path/to/repo
```

规则偏保守，宁可漏清也不误清：

- **只清值与旧脚手架写入过的值完全相等的键。** 值不同说明仓库主动改过，原样保留，也不出现在报告里。
  旧脚手架写过的值：`mode` 为 `template` 或 `agent`，`timeout_seconds` 为 `60` 或 `120`，
  `output` 为 `json`，`enabled` / `include_commit_log` / `include_diff_stat` 为 `true`，
  `fallback` 为 `template`，`max_input_chars` 为 `20000`，`agent` / `default_agent` 为 `auto`，
  `title_template` / `body_template` / `prompt` 为空串。
- **`mode = "template"` 且配置了自定义 `title_template` / `body_template`**：视为有意使用模板渲染，
  保留并在报告里说明原因。
- **`output` 且配置了自定义 `prompt`**：输出格式必须与提示词要求的回复格式一致，保留
  （除非它恰好等于该 target 现在的默认输出格式，那样清掉不改变任何行为）。
- **`enabled = false`**：最早一版脚手架写的就是它，但从值上分不清是遗留还是有意关闭；清掉会让仓库
  开始调 AI 生成正文，所以只在报告里列出、不清。想跟随当前默认（开启）就手动删掉这一行。
- **逐行编辑，不重新序列化**：注释、排版、其余配置逐字节保留；被清掉的键连同紧贴其上的注释一起
  删除，清空的表头随之删除。
- **写回前用 `tomllib` 重新解析校验**：结果必须恰好等于"原配置去掉被清的键"，否则拒绝写入；
  写入走同目录临时文件加原子替换。
- **可重复执行**：没有可清的键时什么都不做。
- **点分键、内联表、带引号表名写法的钉子**：定位不到"表头下的独立 `key = value` 语句"，只在报告里
  列出并提示手动删除，不编辑。

迁移后被清掉的键回到 `config.toml` / 代码默认值。默认 `mode` 是 `agent`，所以这些仓库的
`kc issue create`（含 `--from-prompt`）、开 Draft PR、rework-prd 会**先调一次 agent**（失败或超时再回退到模板）；
`default_agent` 与各 target 的 `agent` 也改为继承机器级配置。常驻的 `kc daemon` 需重启才会载入。

`--repo-id` 不支持（迁移针对单个仓库的 `.kedacode.toml`）。批量预览可以用 shell 循环：

```bash
for repo in ~/code/*/; do [ -f "$repo/.kedacode.toml" ] && kc config migrate --dry-run --repo "$repo"; done
```

使用注册表时，指定仓库、批量执行和看板诊断都先应用注册配置，再合并仓库本地配置。仓库 ID 沿用注册表的键。看板诊断会单独报告解析失败的仓库，继续展示其余仓库。

命令的目标解析规则如下。

| 命令形态 | 目标解析 |
|---|---|
| `kc run` / `kc labels sync` / `kc issue create ...` | 当前 Git 仓库，合并当前仓库 `.kedacode.toml` |
| `kc run --repo /path/to/repo` | 指定 Git 仓库，合并 `/path/to/repo/.kedacode.toml` |
| `kc --repo /path/to/repo run` | 等价的顶层 selector 写法，适合把目标仓库放在命令前 |
| `kc run --repo-id keda` | 从 legacy registry 找到路径，再合并目标仓库 `.kedacode.toml` |
| `kc run --all` | 显式处理 `config.toml` 中所有 enabled registry entries |
| `kc daemon` | 当前已初始化注册仓库；未命中、未初始化或匹配多个时报错 |
| `kc daemon --repo-id keda` | 仅处理指定仓库 |
| `kc daemon --all` | 显式处理 `config.toml` 中所有 enabled registry entries |

历史命令 `kc run-once`、`kc review-once`、`kc issue-from-prd` 和 `kc recover-publish` 已被删除；请改用 `kc run` / `kc issue create` / `kc recover`。

## Workflow Templates（`kc workflow install`）

`kc workflow install <name>` 把 KedaCode 内嵌的 workflow 模板复制到当前 Git 仓库，并写入最小的 `[preview]` 占位段。当前 v1 只支持 `preview` 工作流，会复制下列 7 个文件（相对仓库根）：

- `.github/workflows/deploy-preview.yml`
- `deploy/vps-traefik/README.md`
- `deploy/vps-traefik/deploy-preview.sh`（保持 `0755` 权限）
- `deploy/vps-traefik/docker-compose.preview.yml`
- `deploy/vps-traefik/preview.env.example`
- `scripts/preview_env.py`
- `scripts/provision_preview_server.py`

典型用法：

```bash
# 在目标仓库里（必须先 `kc init`）：
uv run kc workflow install preview

# 只看将要写哪些路径与字节数，不实际落盘：
uv run kc workflow install preview --dry-run

# 已存在同名文件会被拒绝（非零退出），需要重建时显式加 --force。
uv run kc workflow install preview --force
```

行为约定：

- 目标文件已存在 → 默认拒绝并以非零退出；`--force` 同时覆盖 7 个模板文件和 `config.toml [preview]` 段
- `--dry-run` 全程不写盘，只打印 `would write` / `would overwrite` 清单
- `config.toml` 末尾追加最小 `[preview]` 段；已存在时默认跳过，`--force` 用占位段整体替换
- 占位段字段名直接派生自 `backend.infrastructure.config.settings.PreviewSettings.model_fields`，避免硬编码字段清单；字段值统一为 `<set-me>`（`enabled` 保留 schema 默认值以保证 pydantic-settings 可解析）
- 缺 `.kedacode.toml` 时拒绝并提示 `kc init`
- 接收 `--repo` / `--repo-id` / `--config` 时拒绝并不落盘（与 `kc init` 行为一致）

模板维护说明：模板文件随 KedaCode Python 包一起发布，路径在 `src/backend/engines/agent_runner/templates/<name>/`，**直接在那里修改**。

早先 keda 自己也跑预览部署，仓库根下因此存在一份同名副本，`just check-template-drift` 逐字节比对两边。keda 的预览部署已下线、根下副本随之删除，模板成为唯一副本，那组比对也就没有了比对对象。改由以下机制保证质量：

- `tests/test_deploy_preview_workflow.py` / `test_deploy_preview_script.py` / `test_preview_env_script.py` / `test_provision_preview_server.py` 直接针对模板路径验证，不再经由根下副本
- `test_every_expected_file_is_packaged` 经 `importlib.resources` 断言每个模板文件确实被打进了包
- `just check-template-drift` 保留字段表检查：`templates/preview/deploy/vps-traefik/README.md` 的字段表必须与 `PreviewSettings.model_fields` 对齐

注意模板脚本**不要在原地执行**：`__pycache__` 会落进模板目录，而安装时逐个以 UTF-8 读取模板文件，撞上字节码即 `UnicodeDecodeError`。测试里已通过 `sys.dont_write_bytecode` 规避。

## 子进程环境净化（child env sanitize）

凡经 runner **执行层**派发的子进程都不再原样继承父环境：`SubprocessRunner.run()` 的默认档（agent 内容生成的 plain 路径、git/gh/pytest 等工具命令、验证命令）与 agent 流式派发点（结构化 JSONL 协议、PTY 路径、plain 输出协议）统一使用 `backend.infrastructure.child_env.build_sanitized_child_env()` 组装子进程环境，按固定名单 `AGENT_CHILD_ENV_DENYLIST` 剔除会话私有变量，其余变量（PATH、HOME、代理、API key 等）原样透传；`env=None` 不再等于「全量继承 `os.environ`」。console 托管 runner 子进程（`process_supervisor.spawn`）与 `kc container up` 传给 docker compose 的环境（`container_ops._build_compose_env`）同样以净化档为基底，会话私有变量不会沿进程谱系下传。

- 名单（8 个，硬编码于 `src/backend/infrastructure/child_env.py`）：`SERVER__PORT` 与 `CODEBUDDY_SERVICE_PROXY_URL`、`CODEBUDDY_SESSION_ID`、`CODEBUDDY_CONVERSATION_REQUEST_ID`、`CODEBUDDY_ROOT_REQUEST_ID`、`CODEBUDDY_CONVERSATION_MESSAGE_ID`、`CODEBUDDY_PROJECT_DIR`、`CODEBUDDY_CURRENT_MODEL_ID`
- 为什么剔除：交互式 CodeBuddy 会话会向 shell 注入 `SERVER__PORT`（会话 daemon 的监听端口）。headless 子进程继承后尝试绑定同一端口，触发 `EADDRINUSE` 并在首个模型请求前永久卡死（stdout 零输出，最终被 inactivity/timeout watchdog 杀掉，见 2026-09-28 Issue #156 事故）
- 为什么默认档也要净化：2026-10-07 Issue #229 事故确认，内容生成路径（`kc issue create --from-prompt` 派发的 `codebuddy -p ...`）走 `SubprocessRunner.run()` 且不传环境，当时的默认「全量继承」让 `SERVER__PORT` 原样透传，Issue 正文退化为模板渲染（修复：Issue #230）。环境构造收敛到 `run()` 一处后，**新增 denylist 变量无需改动任何执行层调用点**
- 已知例外（不经执行层的直接调用）：`core/use_cases/agent_runner_prd_activity.py` 的 PRD 活动锁命令（`git worktree list`、`scripts/shared/just/prd_lock.py`）与 `core/shared/prd_contract_client.py` 的 `prd_contract.py` 调用仍直接 `subprocess.run`，完整继承 `os.environ`。这三处都不监听端口，今日不会复现 `SERVER__PORT` 事故，但「新增名单变量无需改动调用点」只对上面列出的执行层路径成立；把它们接入执行层要改 core 的注入签名（core 不得直接 import infrastructure），动之前按 Issue #230 的口径重新审计
- 剔除按变量名去重告警：某变量在本进程内**首次**被剔除时记录一条 WARNING：`child env sanitized: removed KEY (value length N)`（不含完整值），之后同一变量再被剔除只记 DEBUG——默认档净化覆盖每一次 `SubprocessRunner.run()`，工具命令单轮可达数十次，逐次 WARNING 会把这条排障信号淹掉。若 agent 运行异常且日志出现该记录，优先怀疑名单误剔
- 因此**从交互式 AI 会话的 shell 里直接启动 `kc run` / `kc issue create --from-prompt` 是安全的**，无需手工 `env -u SERVER__PORT`
- 白名单档（浏览器 E2E 验证子进程）的 fail-fast 前提校验不因默认档净化而改变：前提不成立时依旧报错，绝不静默回退到任何继承形态
- 净化约定分两层守护：默认档「`run()` 一处构造、全分支透传」由 `tests/test_process_runner.py` 直接断言；守卫测试 `tests/guards/test_agent_spawn_env_guard.py` 只钉住可以被 `run()` **之外直接调用**的派发点（`process_runner_streams.py` 中的 `run_filtered_claude_stream`、`_run_pty_stream` 与 `output_protocols/` 全目录），新增这类派发点必须自行接入净化环境。Issue #230 之前「工具命令路径不净化」的旧约定已废止

## 浏览器 E2E 验证命令形态（browser_e2e）

Agent 临场操作网页和采集截图使用 [按需浏览器操作](browser-validation.md) 中的 `kc browser`。runner 在第一次 `open` 时于宿主启动 Chromium，各执行器通过同一入口操作当前调用的隔离会话。

UI 类 Issue 的验证不能只看"测试绿了"——需要真实启动应用、真实操作页面、产出可门禁的浏览器产物。为此 `[agent_runner.runner].verification_commands` 在纯 shell 字符串之外支持**结构化 E2E 条目**（PRD：`tasks/archive/P1-FEAT-20260930-225500-browser-e2e-verification.md`，交付后归档于 `tasks/archive/`）。两类条目在同一队列按序执行，任一失败短路进入既有 `VERIFICATION_FAILED` recovery 通道；**纯字符串条目的解析与执行行为逐字段不变**，未配置 E2E 条目的仓库零变化。

### 配置形态

TOML 数组中可与字符串混排 inline table（注意：TOML inline table 不能跨行，整条条目写在一行内）：

```toml
[agent_runner.runner]
verification_commands = [
    "git diff --check",
    { kind = "browser_e2e", script = ".kedacode/evidence/scripts/admin-login-e2e.mjs", app_start = "just run frontend", ready_url = "http://localhost:5173/sign-in", ready_timeout_seconds = 60, timeout_seconds = 900, env_allow = ["E2E_APP_PORT"], artifacts = [ { path = ".kedacode/evidence/rv-1-admin-login.png", mime = "image/png", min_size = 50000, key_claim = "登录后的页面标题" }, { path = ".kedacode/evidence/rv-1-admin-login.trace.zip", mime = "application/zip" } ] },
]
```

| 字段 | 默认 | 语义 |
|---|---|---|
| `kind` | 必填 | 固定 `"browser_e2e"`，形态标记。 |
| `script` | 必填 | E2E 脚本入口（worktree 相对路径）。由脚本自身 shebang 选择解释器，需要执行位；keda 不绑定任何 E2E 框架（Playwright 等是目标仓库自己的 devDependency）。 |
| `app_start` | `None` | 被测应用的启动 shell 命令；后台启动，正常结束或超时时进程树一并回收。 |
| `ready_url` / `ready_timeout_seconds` | `None` / `60` | HTTP 就绪探测地址与等待上限（`curl -fsS`）；探测失败即分类 `app_not_ready` 并附应用日志尾部。 |
| `startup_wait_seconds` | `None` | 无 `ready_url` 时的固定等待（回退形态），默认 10 秒。 |
| `probe` | `None` | 浏览器运行时可用性探测命令，exit 0 视为可用；缺省用内置启发式（Playwright 浏览器缓存目录 / 常见浏览器可执行文件）。 |
| `timeout_seconds` / `inactivity_timeout_seconds` | `900` / `None` | wall-clock 上限（超时击杀整个进程组，不留僵尸）与无输出超时。 |
| `env_allow` | `[]` | **逐名**追加进子进程环境变量白名单的变量名。 |
| `artifacts` | `[]` | 产物声明，脚本 exit 0 后逐个过 FR-11a artifact health 硬层（存在 / 非 0 字节 / mime / min_size / 新鲜度——以本轮验证开始时间为 mtime 下限）。 |

字段级诊断：`extra="forbid"`，拼错/多余字段在配置加载期就报出；`ready_url` / `startup_wait_seconds` 没有 `app_start` 时同样加载期报错。

### 执行管线与失败分类

执行顺序：脚本入口预检 → 浏览器运行时预检 → 同一个受控子进程内（应用后台启动 → 就绪探测/固定等待 → 执行脚本 → EXIT trap 回收应用进程树）→ 声明产物过硬层。失败 stderr 携带 `BROWSER_E2E_FAILURE [category=<分类>]` 标记与修复指引，recovery prompt 与 Issue 评论渲染出子分类行，不会三类失败坍缩成一条裸 `VERIFICATION_FAILED`：

| category | 含义 | 典型修复 |
|---|---|---|
| `script_missing` | 脚本入口不存在或缺执行位 | 补齐脚本 / `chmod +x` |
| `browser_runtime_missing` | 浏览器运行时不可用 | 装浏览器（如 `pnpm exec playwright install chromium`）或自定义 `probe` |
| `app_not_ready` | 应用启动失败或就绪探测超时 | 检查 `app_start` / `ready_url` 与实际端口约定 |
| `script_failed` | 脚本非零退出（页面断言失败） | 这是真实功能失败，读脚本输出 |
| `script_timeout` | wall-clock 超时 | 进程树已被击杀；调大 `timeout_seconds` 或修挂起 |
| `artifact_unhealthy` | 脚本 exit 0 但产物过硬层失败 | 修产物声明或让脚本本轮真实产出 |

### 环境隔离（默认关闭的白名单）

E2E 条目预检与执行的所有子进程经 `backend.infrastructure.child_env.build_e2e_child_env()` 过滤：与 agent 派发的 denylist 净化相反，这是**默认关闭的白名单**——只保留基础运行变量（PATH/HOME/终端/locale/临时目录）、Node/pnpm 运行时位置、浏览器自动化框架配置族（`PLAYWRIGHT_*` / `PUPPETEER_*` 等前缀）与 `env_allow` 逐名追加项。runner 注入的凭据（GitHub token、模型 API key 等）因不在白名单内而对验证脚本不可见；白名单挡掉的凭据类变量名会记 INFO 日志（只记名不记值）。执行层（`IProcessRunner.run` 的 `env_profile`）拒绝无捕获/无超时的白名单档调用，绝不静默回退到全量环境继承。

CI 容器镜像预装浏览器运行时是后续工作；首版只保证本地 runner 机器（D-08）。

## worktree 中的本地 env 文件

`git worktree add` 只会物化被 Git 跟踪的文件，gitignored 的 `.env*`（密钥、本地配置）不会自动出现在新 worktree 里。为此 runner 在 worktree 创建/复用后会自动补齐缺失的 env 文件：

- `kc worktree create` 和 `kc run` 的 create/reuse 流程都会把主仓库目录下的 `.env*` 文件按相对路径复制到 worktree（含子目录，如 `tests/playwright-e2e/.env`）
- 只复制 worktree 中**缺失**的文件：被跟踪的 `.env*.example` 与 worktree 内已修改的 `.env` 永远不会被覆盖
- 复用已有 worktree 时同样补齐（旧 worktree 缺 `.env` 的，下一次 `kc run` 会自动治愈）
- 扫描会跳过 `.git`、`.kc-worktrees`、`.venv`、`node_modules` 等目录，避免把其他 worktree 的 env 文件复制串
- **不会**复制 `.env.run-state`：它记录主仓库 `just run` 分配的端口，拷进 worktree 会让 worktree 指向主仓库端口——目标仓的共享库守卫据此认为有 dev server 在写本库而拒绝跑测试（假阳性），worktree 内 `just run` 也会与主仓库 dev server 抢端口；worktree 会自行生成自己的 run-state（`just worktree` 路径走随机端口）
- 与旧的 `just worktree` 脚本不同，这里**不会**用 `.env.example` 兜底生成 `.env`：用示例值静默跑测试比明确的缺配置失败更危险
- 复制是 best effort：单个文件失败（如悬空 symlink）只记日志，不会中断 agent run
- 复制过来的文件保持 gitignored 状态，不会让 worktree 变脏，也不影响 `kc worktree cleanup` 的默认清理判定

## 返工时的失败证据

验证失败后，Fix Agent、实现返工和 PR 监督修复会收到失败命令、退出码及本轮输出。每个输出流最多保留 12,000 个字符。长日志优先保留断言、输入、预期、实际值和规则出处附近的原文，再补充末尾上下文。没有可识别诊断时保留首尾，用 `[... truncated ...]` 标记省略。修复后再次验证失败时，以新失败为准。

日志仅作诊断材料。常见凭据在截取前遮盖，仍应避免在命令和日志中写入密钥。测试声称的预期与需求约定分开核对，缺失的预期保持未知。返工摘录不会追加到公开评论，也不改变检查指纹、重试预算或接管规则。

## 守护进程的恢复观察

未配置 `recovery_mode` 时默认使用 `safe`。升级后，原先未指定模式的仓库将在下次启动守护进程时启用本地证据复查。已有的显式配置继续生效。要关闭恢复扫描，在仓库 `.kedacode.toml` 的 `[agent_runner.daemon]` 下设置 `recovery_mode = "off"` 并重启守护进程。

设置 `recovery_mode = "observe"` 可只观察、不派发。观察模式只读取本仓最近 100 条本地运行记录，跳过本机在途和工作流调度中的任务，按 Issue 复核最新状态。日志中的 `action` 是诊断建议，`dispatched=false` 表示未执行。单条恢复计划读取失败时只记录仓库、任务号、异常类型和未派发状态，继续核对其余任务。观察不核实远端权限，不消耗重试预算。

在 `safe` 模式下，除上述已解除冲突的监督接续外，守护进程还复查内置交付中断的本地证据。检查上游、认领、工作树、草稿、执行期限和剩余额度，取得仓库并发槽后在锁内再次核对。未就绪、人工接管、无法计算预算或缺少清单时跳过。每次原始交付仅有一次自动本地复查额度，开始前持久化，失败、进程重启或换提交均不重置。该额度不增加实现或模型重试次数。复查不会调用模型、写入 GitHub、入队或代替独立验收。日志中 `allowance_exhausted` 表示本次交付已用过自动复查额度。

例如，人工接管、无权读取认领或草稿变更都会阻止自动复查。上游就绪且材料补齐后，成功时记录 `result=checked model_calls=0`。

其他值会触发配置错误。已有崩溃对账、队列和监督仍按各自开关运行。

## 恢复时的材料与限流核对

已绑定的原工作树如只改动任务索引中的归档链接，Runner 会逐项检查已提交的归档目标和原待办路径。正文、标题或未提交附件发生变化时仍须核实。失败标签写入遭 GitHub 限流时，Runner 保存本地恢复记录并显示延后，不连续补发失败评论。扫描完成信号在本次线程退出任务列表之后发出。

## worktree 中的前端依赖（node_modules）

同理，gitignored 的 `node_modules` 也不会被 `git worktree add` 物化，否则 worktree 里跑 `vite` 等构建会报 `vite: command not found`。runner 在补齐 env 文件之后，会对 worktree（而非主仓库）中所有含 `package.json` 的前端项目，以及仅由 `pnpm-workspace.yaml` 定义的 workspace 根，做**可恢复的准备 + 诊断**：安全时先复用，无法复用再尝试安装，装不动就把证据交给 Agent，绝不因此把 Issue 判为失败。

1. **识别包管理器**：同时看 `package.json` 的 `packageManager` 字段、workspace 根配置（`pnpm-workspace.yaml` / 根 `package.json` 的 `workspaces`）与锁文件。`pnpm-workspace.yaml` 本身也表示 pnpm workspace，根目录即使没有 `package.json` 也会扫描并准备。
   - 单一锁文件：按锁文件选择 `pnpm install` / `npm ci` / `yarn install` / `bun install`（均带 `--ignore-scripts`）。
   - workspace 成员：若目录被某个 workspace 根的成员 pattern 覆盖，跳过本地安装（根安装会覆盖它），只记录证据。
   - 冲突：多个锁文件指向不同包管理器、`packageManager` 与锁文件不一致，或 `pnpm-workspace.yaml` 与 npm/yarn/bun 证据冲突时**不静默选定**，只记 `manager_conflict` 并保留全部证据；冲突成员不会被当作已由根安装覆盖。
2. **优先复用主检出依赖**：遇到 pnpm 的 `.pnpm` 虚拟存储或 `.modules.yaml` 时改用工作树独立安装，防止运行脚本时跨目录重建。已有外部 pnpm 链接保留并报告未就绪。仅当两棵树的项目及 workspace 成员 `package.json` 集合和内容、workspace 配置、所有锁文件的存在状态与内容都一致，且至少有一份锁文件时，才把主检出的 `node_modules` 软链进来。无根 `package.json` 的 pnpm workspace 仅在两边 `pnpm-workspace.yaml`、成员 manifest 和根锁文件均一致时复用。缺少或无法核实输入时拒绝复用。
3. **无法安全复用时安装**：包管理器可执行文件不在 PATH 时不运行命令，但会把计划命令、选择证据和缺失原因记为 `tool_missing`；运行后非零退出、或退出 0 却没有产出 `node_modules`，都按失败记录（不会伪报安装成功）。缺工具属于 Agent 可自主处理的诊断，不要求用户预先安装主机工具链。
4. **记录诊断并继续**：三步都没得到可用依赖时只写记录，**Agent 仍会启动**。

诊断落在 worktree 的 `.agent-runner/dependency-preparation.json`（该目录被 runner 写进 gitignore，不会进代码 diff）。每个项目记录 outcome（`installed` / `reused` / `present` / `skipped` / `not_prepared`）、原因码、选择依据、计划或实际运行的命令、退出码与脱敏后的 stderr 片段。Agent 的 prompt 通过 `{dependency_context_block}` 拿到这份上下文与处置规则：默认由 Agent 自主决定安全的仓库级安装或替代方式，不要求用户预先逐项配置项目工具链。

行为约束：

- 只处理 worktree 中**缺失**的 `node_modules`：worktree 内已有的真实目录或有效软链（例如已 `npm install` 过）永远不会被覆盖；悬空软链会保留并记录为未就绪
- 复用已有 worktree 时同样补齐：旧 worktree 缺 `node_modules` 的，下一次 `kc run` 会自动治愈
- 准备流程不会执行 `sudo`、不写主机全局前缀/工具链、不使用未提供的凭据；需要提权、改全局环境或凭据的动作只归类为 `privilege` / `credentials` 并交给人决定
- 诊断写入、扫描与软链都是 best effort：单个项目失败只记日志，不会中断 agent run
- 新建、复用或已存在的 `node_modules` 软链都会加入 worktree 的 Git `info/exclude`，避免被 Agent 误提交
- `agent/failed` 只表示 Agent/执行本身失败：若后续命令以 127 / `command not found` 结束，或 Agent attempt 明确报告记录中的缺工具、凭据或权限问题，runner 会改判为可恢复的 `agent/blocked` 并给出诊断；与依赖无关的失败仍按原语义落 `agent/failed`

> 守护进程路径（`kc worktree create` / `kc run`）不读 `WORKTREE_FRONTEND_STRATEGY` 环境变量——该变量只对手动 `just worktree`（`scripts/shared/worktree/create.sh`）生效。daemon 路径固定采用上面的"可恢复准备 + 诊断"策略。

## worktree 分支安全与自动修复

任务分支与工作区现在按完整 GitHub 仓库身份隔离，详见 [Issue 分支与工作区归属](issue-workspaces.md)。
下文的 `issue-<number>` 表示兼容的旧分支；新任务使用 `kc/<owner>/<repo>/issue-<number>`。

`kc run` 在把 agent 放入 worktree 前会执行两项准备：

1. **远程分支对齐**：如果 `refs/remotes/<remote>/issue-<number>` 存在，则 fetch 并仅当本地分支是其祖先、且 worktree 干净时做 fast-forward；dirty、diverged 或本地领先场景会保留本地状态并失败/继续，不会 destructive reset。
2. **分支状态自愈**：如果 worktree 处于 detached HEAD（例如 post-PR supervisor 正在 rebase 或被人工 checkout 到某个 commit），runner 会尝试自动恢复：
   - 处于 active rebase 时：无冲突则 `rebase --continue`；有冲突则调用配置的 AI agent 解决。agent 写入提交请求且确有文件改动时，runner 会验证、暂存并提交；请求为空时不造空提交，而是尝试继续 rebase，让 Git 处理已在目标分支中的变更。`max_repair_attempts` 限制同一待重放提交的冲突修复次数；rebase 成功推进到下一提交后计数重置，并在整个 rebase 完成后统一验证。agent 在该提交的次数上限内仍无法解决，才会 fallback 到 `rebase --abort` 并 checkout 目标分支。
   - 如果这次自愈替 post-PR supervisor 完成了 rebase，后续 supervisor 会校验原始 head、rebase 完成记录、worktree 清洁状态和远端跟踪 head，再从已 rebased head 继续最终验证与发布。
   - 单纯 detached HEAD：若 `issue-<number>` 分支不存在或当前 HEAD 领先于该分支，则把分支指到当前 HEAD 并 checkout；若已分叉则报错，避免静默丢失历史。

如果恢复失败，runner 会把 Issue 标记为 `failed` 并给出可操作的错误信息；成功则继续正常执行 agent、验证和发布流程。

## 清理 stale issue worktree

当 Issue 对应的 PR 合并并删除远端分支后，本地可能仍保留 `issue-<number>` 分支和 `.kc-worktrees/issue-<number>`。可以用 `kc worktree cleanup` 做一次安全清理：

```bash
# 只预览，不删除
kc worktree cleanup --dry-run

# 真正删除满足条件的本地分支和 KedaCode worktree
kc worktree cleanup --yes

# 谨慎：允许删除脏 worktree 或未合入远端 base branch 的分支
kc worktree cleanup --yes --force
```

没有传 `--yes` 时，命令会按 dry-run 处理。执行删除前会先 `git fetch <remote> --prune`，然后只清理同时满足以下条件的分支：

- 本地分支名匹配默认 KedaCode 模式 `issue-<number>`
- GitHub Issue 状态为 `CLOSED`
- `refs/remotes/<remote>/issue-<number>` 已不存在
- worktree 位于当前仓库的 `.kc-worktrees/` 下
- 默认模式下 worktree 没有未提交或未跟踪文件
- 默认模式下分支已经合入 `<remote>/<base_branch>`，或者 GitHub 上存在以该分支 head 的已合并 PR（覆盖 squash / rebase merge 场景）

如果因远端分支仍存在而跳过，该检查发生在 Issue 状态、活动标签和合并状态检查之前；输出会提醒先确认远端分支不再需要。只有唯一 fetch URL 与唯一 push URL 一致，且 fetch refspec 能将被检查的跟踪引用唯一映射到远端分支时，才会附上可直接执行的删除命令，例如 `git push origin --delete refs/heads/issue-42`。自定义 refspec 会使用映射得到的来源分支；负向或存在歧义的 refspec、不同或多个 URL、同名 remote group 等情况不显示删除命令，需先检查远端配置并手动确认目标。完整分支引用避免与同名 tag 混淆。远端名或分支名含特殊字符时，按输出中的 shell 标签选择命令；含双引号或弯引号时使用 POSIX shell（Windows 上使用 Git Bash），因为 [PowerShell 会将弯引号视为界定符](https://learn.microsoft.com/en-us/powershell/module/microsoft.powershell.core/about/about_quoting_rules)且 [Windows PowerShell 5.1 会对原生命令参数中的双引号做额外处理](https://learn.microsoft.com/en-us/powershell/module/microsoft.powershell.core/about/about_parsing?view=powershell-5.1#passing-arguments-that-contain-quote-characters)。其他 Windows cmd.exe 提示使用 PowerShell 执行编码后的等价命令。确认安全后再删除远端分支并重新运行清理；`--force` 不会绕过远端分支检查。

历史 `<repo>-worktrees/tasks/issue-<number>` worktree 是旧 `just worktree`/`just implement` 路径，不会被 `kc worktree cleanup` 自动删除。确认安全后可手动执行：

```bash
git worktree remove /path/to/<repo>-worktrees/tasks/issue-<number>
git branch -d issue-<number>
```

## run 与 daemon 的执行语义与控制面

> **Windows**：本能力依赖 POSIX 进程组，Windows 原生不支持（入口会直接报错）。支持范围见[安装指南](../getting-started/installation.md#windows)。

`kc run` 与 `kc daemon` 的职责边界是显式契约：**run = 手动单次、定向执行**（一条命令只处理一个目标，但**多条 `--issue` 命令之间互不阻塞，可并发**，见下节），不调度、不碰合并、不涉及 autopilot；**daemon = 无人值守常驻轮询**，是唯一运行 Backlog 自动推进阶段的地方。

### 显式配置工作流

普通 ready 工单由 `kc run` 与 daemon 按工单覆盖、仓库默认、内置 `delivery` 的顺序选择。未设置时无需创建仓库文件。需要按定义执行时，可显式使用 `kc run --issue <N> --workflow <id>`；该入口只接受单个 Issue，不能与 PRD 路径、队列轮询或 `--fast-merge` / `--direct-pr` 旧旁路旗标组合。FAST / DIRECT 的原有语义只适用于旧入口，工作流模式必须在定义中表达所需步骤。

`kc workflow` 提供内置模板复制、节点增改、连接、校验、运行查询与续跑。完整命令、revision 冲突处理和 Console 的只读查看方式见[可配置工作流指南](configurable-workflows.md)。

### 前台进度事件（`kc run --progress`）

`--progress` 让调用方在等待前台 `kc run` 时持续收到可解析的状态事件。Agent 原始输出仍流到 stdout；结构化事件写到 stderr，并统一以 `KC_PROGRESS ` 开头，调用方只需过滤该前缀。stderr 还可能包含普通诊断日志。调用方需要保持进程会话打开并实时读取 stderr；命令结束后不会再异步唤醒调用方。

```bash
kc run --issue 42 --progress
```

事件采用带版本的 JSON 行，类型包括：

- `run.started`：本次命令开始，含唯一 `task_id` 与可选 `target_issue`。
- `run.lifecycle`：runner 生命周期或子阶段变化，含 `repo_id`、`issue_number`、`lifecycle_event`、`phase`、`status`、可选 `detail` / `next_action`、`needs_human` 和 UTC `occurred_at`。
- `run.progress`：每 30 秒发送当前阶段的心跳，含 `elapsed_seconds`、`phase`、`phase_elapsed_seconds`、`detail`、`needs_human` 与可选 `next_action`。`message` 会说明阶段和该阶段已耗时；自动修复时会提示轮次与无需人工介入状态。
- `run.finished`：本次命令结束，含 `status`、`exit_code`、耗时、最后阶段、`needs_human` 和 `next_action`。成功发布 Draft PR 时会明确报告已发布及等待 CI / 后台监督的动作；状态为 `succeeded`、`failed` 或 `interrupted`。

事件继续使用 `schema_version: 1`，新增字段均可选；stdout 与退出码契约不变，进度仍只写 stderr。

例如：

```text
KC_PROGRESS {"schema_version":1,"event":"run.lifecycle","task_id":"...","repo_id":"keda-main","issue_number":42,"lifecycle_event":"subphase_started","phase":"fix","status":"running","detail":"第 2 次自动修复正在处理本地检查失败；无需人工介入","needs_human":false,"occurred_at":"2026-12-01T04:00:00+00:00"}
KC_PROGRESS {"schema_version":1,"event":"run.progress","task_id":"...","target_issue":42,"status":"running","elapsed_seconds":90,"phase":"fix","phase_elapsed_seconds":32,"detail":"第 2 次自动修复正在处理本地检查失败；无需人工介入","needs_human":false,"message":"正在执行 fix（已用时 32s）：第 2 次自动修复正在处理本地检查失败；无需人工介入","occurred_at":"2026-12-01T04:00:30+00:00"}
KC_PROGRESS {"schema_version":1,"event":"run.lifecycle","task_id":"...","repo_id":"keda-main","issue_number":42,"lifecycle_event":"draft_pr_published","phase":"draft_pr_published","status":"succeeded","detail":"Draft PR 已创建并确认","needs_human":false,"occurred_at":"2026-12-01T04:02:32+00:00"}
KC_PROGRESS {"schema_version":1,"event":"run.finished","task_id":"...","target_issue":42,"status":"succeeded","exit_code":0,"elapsed_seconds":184,"phase":"draft_pr_published","phase_elapsed_seconds":2,"detail":"Draft PR 已创建并确认","needs_human":false,"next_action":"Draft PR 已发布；等待 PR checks 或后台监督推进。","message":"Draft PR 已发布","occurred_at":"2026-12-01T04:02:34+00:00"}
```

`--progress` 不改变进程最终退出码，不与 `--dry-run` 或真实执行的 `--json` 合用。本次 `run` 成功只代表这次 runner 命令正常结束；Issue 是否合并、PRD 是否人工验收仍看各自状态。

### run 目标必填（breaking change）

`kc run` **必须带目标**，不再"默认按优先级捞 ready 队列"：

```bash
# 定向只跑一个 Issue
kc run --issue 42

# 跑一个 PRD（解析其头部的 - GitHub Issue: 回链；没有回链会报错，先 kc issue create）
kc run tasks/pending/P1-FEAT-xxx.md

# 处理整个 ready 队列（等价旧的 kc run 行为，必须显式）
kc run --all-ready

# 显式聚合本轮至少两个 Issue（默认关闭；不能与 --direct-pr / --fast-merge 合用）
kc run --all-ready --aggregate-pr --max-issues 4

# 把不同运行完成的来源 PR 显式组成一批，或重试聚合 / 收尾
kc pr aggregate --issue 101 --issue 102
```

- `--issue` 与 PRD 路径互斥；三者（`--issue` / PRD 路径 / `--all-ready`）都不给时退出码 2（usage error）。
- `--aggregate-pr` 只能与 `--all-ready` 合用，要求单个仓库和至少两个本轮实际选中的 Issue；`--max-issues` 也必须允许至少两个候选。dry-run 预览会列出批次大小和可识别的 PRD 路径，不认领或写入状态。该选项不能与 `--direct-pr` 或 `--fast-merge` 合用。
- 每个 Issue 仍先通过现有实现、审核、验证和来源 Draft PR 流程。所有 worker 完成后，runner 从配置的远程 base SHA 建隔离 `batch-*` 分支，按依赖顺序合入 source heads，并对完整 tree 运行仓库验证命令及 PRD 独立 verifier。失败时不发布总 PR，也不关闭来源 PR。
- 总 PR 使用多 PRD v2 正文列出来源 Issue / PR、去重 PRD、逐任务 evidence links 和 base/head/tree；总 PR 保持 Draft，交给用户审阅并手动合并。仅当总 PR 创建、组合验证和必需 checks 均成功后才关闭来源 PR 并附取代链接；source branch 保留。checks pending/failed 时来源 PR 保持开放。收尾拒绝逐项点名原因：必需 checks 未全绿、批次身份不符（head/base/draft）、以及总 PR 正文与生成结果不符是三条不同诊断——正文差异按 GitHub 的空白规范化后比较，报错不会伪装成 checks 问题，处理方式是用重试命令重新落正文。若收尾部分失败，已关闭来源保留取代记录，未关闭来源保持开放并逐项列出，同时给出 `kc pr aggregate --issue ...` 重试命令。
- 重试已完成的来源批次：

  ```bash
  kc pr aggregate --issue 101 --issue 102
  kc pr aggregate --issue 101 --issue 102 --dry-run
  ```

  手动入口仅接受同仓库、仍符合门禁（见下节「批次聚合的资格门与两次调用」）且每个 Issue 唯一的来源 PR；自动入口和手动入口都至少需要两个 Issue。系统不跨调用猜测批次、不自动合并总 PR。真实 GitHub PR 创建、checks、关闭评论及远端分支保留状态需在真实服务上确认，不能由本地测试代替。
- 定向 run 只处理目标 Issue（仍走依赖门禁与 claim）；队列里其他 ready Issue 原封不动。
- `run` 没有 `--autopilot`，也没有 `--concurrency`：手动调度用 `kc backlog advance`。并行有两个来源——**进程内**归 daemon 的 `--concurrency`（未指定时各仓库使用合并配置中的 `max_concurrent_issues`，默认 `3`），**进程间**就是给每个 Issue 各发一条 `kc run --issue <N>`。显式 run（定向与 `--all-ready`）**不受 Backlog「并发」策略约束**：统一并发上限只闸门自动执行路径。

**迁移**：旧脚本/文档里"无目标的 `kc run`"改为 `kc run --all-ready`（行为等价）；想精确跑某条 Issue 用 `--issue`。Console「开始此 PRD」已随本变更改为传 `--issue`，仓库级 run_once 动作改为传 `--all-ready`。

### 批次聚合的资格门与两次调用

聚合只有一个资格判定源：`resolve_batch_sources`（`src/backend/core/use_cases/agent_runner_batch_aggregate_sources.py`）。自动入口（`kc run --all-ready --aggregate-pr`）在本轮全部 worker join 之后调用它，手动入口（`kc pr aggregate`）在第一步就调用它——**两者过的是同一道门**：

| 门禁 | 要求 | 任务刚发布完时的实际状态 |
|---|---|---|
| Issue 状态 | 仍为 open，且带 `agent/automated-review-passed` 标签 | NORMAL 档位发布后 Issue 先进 `agent/supervising`；PR 后监督返回 `wait_for_checks` 时就停在那里，本轮不会拿到 `agent/automated-review-passed` |
| 来源 PR checks | 必需 checks 汇总为 `SUCCESS` | 新建 Draft PR 的 checks 通常是 `PENDING` |
| 来源 PR 集合 | 每个 Issue 恰好一个未合并来源 PR，且未绕过 review/verification（正文不含 `kc:direct-pr` / `kc:fast-merge`） | 直发档、快速合并档的 Issue 会被拒 |

**后果**：单次夜间 `kc run --all-ready --aggregate-pr` 处理的通常正是"刚跑完"的 Issue，几乎必然卡在前两行，于是整批在 eligibility 阶段被拒绝——不创建总 PR、不关闭来源 PR，日志与错误里给出同一批成员的重试命令。要拿到总 PR，等 checks 跑绿、监督把 Issue 推进到 `agent/automated-review-passed` 之后，再显式补一次：

```bash
kc pr aggregate --issue 101 --issue 102 --dry-run   # 只核对资格与去重 PRD 集，不写分支不建 PR
kc pr aggregate --issue 101 --issue 102             # 组合、验证、发布总 Draft PR 并关闭来源
```

`--dry-run` 走的是同一道门，可以直接当作"这一批现在能不能聚合"的检查。想让一次调用就出总 PR，只有在本轮选中的 Issue **进入队列前**就已经带 review 标签且 checks 全绿时才成立；系统不跨调用猜测批次，也不会为了聚合放宽这两道门。

### 与 daemon 的互斥范围：只挡队列轮询

互斥保护的对象是**同一份 ready 队列**，不是"这个仓库有没有人在跑"。因此：

| 调用形态 | 同仓 daemon 存活时 |
|---|---|
| `kc run --all-ready`（队列轮询） | **拒绝**（退出码 5 conflict）：两个轮询者会双 claim 同一 ready 队列 |
| `kc run --issue <N>` 或 `kc run <PRD_PATH>`（显式单目标） | **照常执行**：单目标不轮询队列，领取冲突由认领状态单独把关（见下节） |

```text
conflict: A daemon for repository '<repo_id>' is already running (PID <N>) ...
next: kc registry stop --repo-id <repo_id> ... or rerun with --takeover ...
```

确认要手动接管时使用 `--takeover`（强警告 + 交互确认；脚本里加 `--yes`，`--json` 机器模式下必须 `--yes`）：

```bash
kc run --issue 42 --takeover --yes
```

接管流程：定向目标先检查认领；有效的远端租约会立即报冲突，不会停止本机 daemon。确认后优雅停 daemon（SIGTERM → 等待超时 → 兜底 SIGKILL；**不会**把 SIGKILL 当首手段）→ 终止 daemon 的在途 agent 子进程树（不留孤儿 agent）→ 仅按本机机器编号回收该机已停止进程的 Issue → 再次检查定向目标 → 执行定向 run。**接管会中断 daemon 当前所有在途 Issue**（不只是你指定的那个），但不会回收其他机器的同名主机认领或有效租约——这是有意为之的破坏性动作，所以默认不发生。

### 显式定向的领取准入

`agent/ready` **只约束守护进程的自主挑选**。人显式点名一条 Issue 时不再要求它带就绪标签——手工开的、没有 PRD 锚点的 Issue 同样可以直接 `kc run --issue <N>`。放宽的代价是"领不领得到"必须响亮回报，而不是像守护进程那样把不合条件的 Issue 静默跳过：

| 目标状态 | 定向 run 的结果 |
|---|---|
| open、无 workflow 标签，或只带 `agent/ready` | 放行，进入 ready 通道执行 |
| `agent/running` 且最近一次认领的持有者仍存活 | 退出码 5 `conflict`，错误里点名持有者 `host` / `PID`；带租约的远端认领会附剩余时间，租约过期时先执行远端对账；没有租约的旧远端认领仍按有效处理 |
| `agent/running` 但本机持有者 PID 已不存在 | 放行，交给 running 通道的恢复路径（rework / 发布恢复） |
| `agent/blocked` 且没有未消费的解除请求 marker | 退出码 5 `conflict`，提示先 `kc blocked-continue --issue <N>` |
| 读不到、或不是 open | 退出码 3 `not_found` |
| `agent/automated-review-passed` / `agent/supervising` 等其他状态 | 准入层放行，但 `kc run` 没有对应通道，本轮静默跳过（返回 0）——这些状态的通道是工作流的 `supervisor` / `repair_pr` 节点与 daemon 内置的合并队列推进 |

带租约的认领按 `machine_id` 区分本机与远端；旧认领没有机器编号时仍按主机名回退。带租约的远端认领在声明 TTL 内按有效处理，过期后先走与 daemon 相同的对账出口；没有租约的远端认领一直按有效处理，避免接手旧版本任务。

守护进程侧不受本节影响：空队列仍是正常状态，`--all-ready` 与 `kc daemon` 挑不到合条件的 Issue 时依然静默返回 0。

### 首次领取的仲裁（claim marker 选举）

GitHub 的标签写入没有 compare-and-swap，所以"谁先领走这条 Issue"不能靠先到先得的标签写。首次领取改为**认领 marker 选举**：

1. 每个候选进程先在自己的认领评论里投标（`kc:claim` marker 带 `started_at`、host、PID、agent）；
2. 等一个短暂 grace 窗口后**回读评论线程**，筛出同一轮的投标（有 `started_at`、落在并发窗口内；带租约时按机器编号识别本机并剔除本机已死 PID，旧 marker 回退到主机名；远端投标按有效处理）；
3. 按 `(started_at, host, PID)` 的全序取最小者。**只有赢家**把 Issue 切到 `agent/running`；
4. 落败方把自己那条评论改写成 `kc:claim-withdrawn`（解析器认不出它，因此不会被后续轮询误读成认领），并**跳过该 Issue 而不写任何标签**——输掉竞争不是执行失败，不该把赢家的 running 覆盖成 failed。

历史 marker（没有 `started_at` 的旧格式）与并发窗口外的投标都不算投标，所以 rework / 重新认领不会被自己过去的评论永久锁死。同一进程在 agent fallback 换 agent 时会再走一遍领取：读到的是**自己更早的那次投标**，按重入处理并继续执行。新认领评论在不改变 `kc:claim` marker 的前提下追加独立的 `kc:lease` marker；持有进程按声明 TTL 的十分之一续期，远端对账按 GitHub 评论 `updated_at` 判断是否过期。


### PRD 目标纠偏与交接

首次执行前，Runner 从 Issue 发布标记指向的 Git 修订读取 PRD。旧工单沿用同一正文认领快照中的共同祖先。授权调整执行范围时，在 Issue 重新发布修订并保留 Change Log。工作树里自行声明批准不能替代发布记录。基线缺失时需要恢复可读的修订，不能用当前清单证明完成。

恢复请求保留原始责任、首个失败、近期证据及工作树差异。待创建的工具应先独立实现并读回结果，外部账号影响的验证保持开放。只有 PRD 本身变动而缺少交付证据时，或执行责任被删改、移交时，Runner 返回实现轮。认领时仍有执行空框的任务，在正常归档、阻塞归档或进入仅收尾修复前，只读监督器对照认领版本和工作树核实实现，返回的实现路径须存在于本次改动中。纯文档任务可以交付符合要求的文档。实现任务即使清单已全勾，仅有说明或无法核实时仍返回实现轮，预算耗尽保留 WIP。已落地的工作保留空框、阻塞和补验动作走验证阻塞归档。追加执行仍失败时，任务详情和交接记录将上次诊断与最近技术错误分列，接手者应先复核证据是否仍成立。

#### 复查恢复预算与任务终态

在 macOS 开发环境中，运行 `uv run python tests/support/workflow_delivery/goal_replay.py doc investigate stall takeover resume`。回放使用隔离仓库和本地 GitHub、执行器替身。每次 CLI 退出后，新进程从该场景的工作流记录读取已用额度和上限，并从运行记录读取任务结果。查看证据目录下 `rv-3-<场景>.txt` 的 `readback`，对照 `recovery` 与 `cli`。首次执行不占恢复额度。接管后的任务应为 `blocked`，中断恢复应从 `deferred` 到 `completed`，且只派发一次实现请求。

### 认领时的任务输入快照

数据集样本最需要的是"任务当时到底是怎么说的"，而 Issue 正文可以被随时编辑。runner 在认领一个 **ready** Issue 成功、worktree 就绪后、Agent 启动前，把 Agent 即将读到的任务输入追加一条到本机状态目录：

```text
~/.kedacode/dataset/issue-snapshots/<repo_id>/issue-<N>.snapshots.jsonl
```

- **只追加、不改写**：正文（SHA-256）与最后一行相同则不写，所以重试、换 Agent、续跑不会产生重复行；正文被改过才追加一行，旧行逐字节不变。
- **每行内容**：`schema_version`、`captured_at`、`repo_id`、`issue_number`、`title`、`body`（逐字原文）、`body_sha256`、`labels`、`state`、`url`，以及代码起点 `base_sha`（worktree HEAD 与基线分支的**分叉点**，不是 HEAD——复用旧 worktree 时 HEAD 可能含上次留下的提交；`stack` 排序时基线是上游 Issue 分支）、`head_sha`、`base_ref`。
- **只记事实，不记评判**：没有"可用于评测""难度"之类标签；筛选、补验证命令、改写、脱敏属于后续由人工与更强 Agent 完成的整理层。
- **可演进**：每行带整数 `schema_version`（当前 `1`），之后只新增可选字段；读取方遇到未知更高版本的行会跳过并告警。
- **不影响运行**：写入失败只记一条 warning，认领、实现、交付照常进行。
- **不进任何项目**：快照在状态目录而不是被处理项目里，所以用 KedaCode 处理别的项目不会弄脏它们的 git；所有项目的快照集中一处。
- **它是采集缓存**：快照绑定这台机器，删除状态目录会丢；长期保存靠[数据集导出](dataset-export.md)——导出的样本自带最早快照的任务原文，导出后提交进数据集仓库。只对 ready Issue 留快照（辩论、PRD 重写、巡检类运行不留），不含 Issue 评论，不回填历史 Issue。

### 快速合并旗标 `--fast-merge`

默认 run 在 builder 提交、PRD 执行侧收尾和仓库验证通过后，先开一个未签核 Draft PR，再运行独立 verifier；通过后才进入常规 pre-PR review 与最终 HEAD 复核。`--fast-merge` 是**本次 run 的一次性快速通道**：builder 提交后**跳过这两道验证门禁**，沿原发布流程开 Draft PR，并在正文里显式标注该 PR **未经自动化验证**。

```bash
# 快速通道：完成即开 PR，跳过验证门禁（仅单一目标）
kc run --issue 42 --fast-merge
```

- **PR 正文自我声明**：机器可读 marker `<!-- kc:fast-merge issued=<N> -->` + 人读说明"本 PR 经快速通道发布，未经过自动化验证门禁，合并前请人工验证"。marker 只声明旁路事实；无 marker 也不能代替最终代码树和实际验证结果的核对。
- **只覆盖验证门禁本身**：发布路径（分支命名、push、PR 正文契约、pre-PR review）与"已提交干净工作树"的发布前提**照常执行**；builder 失败/恢复循环也不受影响——快速通道不会把失败掩盖成成功。
- **单一目标限定**：与 `--all-ready` 组合是用法错误（退出码 2）——快速通道绝不能开启"整队未验证爆发"。
- **stack 依赖拒绝（fail-closed）**：目标 Issue 若声明 `kc:depends-on ... mode="stack"` 顺序依赖，在启动任何 agent、乃至 `--takeover` 停 daemon 之前就报用法错误——未验证的上游会顺着 fork 基污染整条下游链；Issue 读不到时同样拒绝（无法证明不是 stack 就不走旁路）。
- **与 `direct-pr` 标签冲突时拒绝**：目标 Issue 带着 `direct-pr` 标签却请求 `--fast-merge`，是用法错误而非"取更强者"——两个旁路跳过的门禁不同，静默升级会掩盖调用者的真实意图。撤掉旗标或摘掉标签，二选一。
- **不加旗标时零变化**：默认 run 与今天完全一致（门禁照常）。daemon 没有 `--fast-merge`，也没有对应配置项——旁路只作用于这一次显式调用，且不触碰自动合并。

### 直发档旗标 `--direct-pr`

`--fast-merge` 只跳验证门禁，发布路径（review agent、仓库验证命令、supervisor）照常。`--direct-pr` 是**面向没有 PRD 的 Issue 的更粗档位**：builder 提交后，除了 rv re-exec 与独立 verifier，**再跳过 pre-PR review agent 与 runner 侧的验证命令**，并跳过发布链内联调用的 post-PR supervisor，直接开 Draft PR——质量门禁转移到该 PR 上的 CI。它不禁止工作流后续的 `supervisor` 节点审查，也不改变原有 workflow 标签选择；例如 Issue 仍进入 `agent/supervising` 时，后台 reviewer 可以选中它，DIRECT marker 不是后台审查排除规则。

```bash
# 无 PRD 锚点的 Issue：做完就直接开 Draft PR
kc run --issue 42 --direct-pr
```

- **适用边界（fail-closed）**：目标必须**没有 `- PRD path:` 锚点**。传 PRD 路径作为目标本身就是 PRD-backed，直接用法错误；`--issue <N>` 目标会读 Issue 正文证明无锚点，**读不到同样拒绝**——旁路不能留下一份未归档、未校验的 PRD。
- **PR 正文自我声明**：marker `<!-- kc:direct-pr issued=<N> -->` + 人读说明"runner 侧未运行审核 Agent 与仓库验证命令，合并前请确认 CI 变绿并人工验证"。
- **两个旁路旗标互斥**：`--fast-merge` 与 `--direct-pr` 同时给出是用法错误（退出码 2）。两者存在感不同（一个跳独立验证，一个连审核与仓库验证一起跳），所以刻意不"取更强者"，避免静默升级掩盖调用者的真实意图。
- **单一目标限定**：与 `--all-ready` 组合是用法错误——直发档绝不能开启"整队未审核爆发"。旗标只改写敲下它的那台机器；daemon 没有 `--direct-pr` 旗标，也没有对应的全局配置项。要让 daemon 或另一台机器直发某个 Issue，用下面的 Issue 标签，而不是给 daemon 开总闸。不触碰自动合并。

### 通用 Issue 自动合并：`auto-merge` 标签

给任意已完成实现和自动审查的 Issue 加上 `auto-merge`，即可在不打开全局
`safety.auto_merge` 的情况下，显式允许它进入自动合并队列。**不要求 Issue 有 `PRD path:`
锚点，也不要求仓库存在 PRD 文件**；该标签只表示合并授权，不指定要检查什么，也不改变现有检查规则。

`autopilot.enabled = true` 仍须开启。队列照常执行配置的 verifier 策略、
`runner.verification_commands`、禁改路径终扫、PR checks 和 GitHub 分支保护。自定义 review prompt
会继续影响自动审查；实际阻止合并的机器门禁由配置的验证命令、verifier 策略和 GitHub checks
执行。若 Issue 关联 PRD 且 `Human-Confirmed` 尚有待办，队列仍会等待人工验收；通用标签不跳过
PRD hold。可在 `[agent_runner.labels].auto_merge` 自定义标签名，并运行 `kc labels sync` 同步。

```bash
kc labels sync
gh issue edit 42 --add-label auto-merge
```

### 单 PRD 自动合并：`prd-auto-merge` 标签

Backlog「开始此 PRD」高级选项中的「此 PRD 完成后自动合并」会给该 PRD 的 Issue 加上
`prd-auto-merge`。这是单 Issue 的明确授权，不修改全局 `safety.auto_merge`。升级后的 runner
认领时 fresh 读取该标签，并只对该 Issue 使用 `PRD_AUTO_MERGE` 档位：保留 PRD 交付门、
Realistic Validation 证据与命令重跑、pre-PR review、post-PR supervisor、合并队列的仓库
验证命令、禁改路径终扫、PR checks 和 GitHub 分支保护；只跳过独立 verifier。若启用
`autopilot.auto_sign_off`，队列会在仓库验证命令通过后更新 PR body 的验证签收清单，触发
原有 required check；不会伪造 `validation/verifier-passed`。

全局 `[autopilot].enabled` 仍须开启，并由 daemon 的合并队列推进 pass
驱动队列。全局 `safety.auto_merge = false` 时，队列处理带 `auto-merge` 的任意 Issue，或带该
PRD 专用授权标签的 PRD；没有这两种标签的 Issue 继续停在人工 review。选择 `prd-auto-merge`
也授权自动化越过 PRD 的 Human-Confirmed hold；PRD 仍须先归档。
自动合并后不修改 PRD 的 `Human-Confirmed` 清单或验收横幅，也不记录人工验收。

监督器处理 PRD 证据缺口时，以 PRD 中声明的 `required_for_acceptance`、`real_entry` 与
`mock_boundary` 为准：缺少真实入口运行、证据截图、最终 tree 绑定或 runner 所有的证据发布时，
应交回执行器按既定验收路径补齐，不要求用户在“完成原要求”和“接受较低保真证据”之间二选一。
只有需求本身矛盾、验收范围确需变更，或 runner 确实缺少必需的外部凭据/权限时才请求人工输入。
`prd-auto-merge` 不豁免必需的 Realistic Validation 证据；当合并队列与 `auto_sign_off` 均启用时，
队列在仓库验证通过后可完成 PR 正文的签收清单，但不能据此声称未执行的验证已经通过。

若要为单个 PRD 手工设置，先同步标签：

```bash
kc labels sync
gh issue edit 42 --add-label prd-auto-merge
```

标签名可由 `[agent_runner.labels].prd_auto_merge` 覆盖；移除标签可撤销后续自动合并资格。

### Issue 上的 `direct-pr` 标签：跟着 Issue 走的直发档

恢复发现会优先识别检查点已关联的同轮成功 PR：ready 的新依赖、blocked 缺少 resolution marker、running 的 rework 不阻止只补交接。已有 PR 仅经只读关联证明后入选，并在取得认领/本地锁后再次核对；未发布的选择和历史 PR 不享有这个例外。

旗标作用于本次调用，不会成为其他认领进程的配置。`direct-pr` 标签把档位声明**绑到 Issue 本身**：升级后的认领方——另一台机器、`kc run --all-ready` 批量队列、或 daemon——在认领成功后重新 `get_issue` 读到它，就只把那个 Issue 解析为直发档。**所有可能认领的 runner 都必须升级并重启**；旧版可能忽略标签继续 NORMAL，更新 Skill 文件不等于更新已经运行的进程。

```bash
# 用现成的标签同步入口创建/改名标签，再贴到目标 Issue
kc labels sync
gh issue edit 42 --add-label direct-pr
# 先确认 #42 已有 agent/ready 且依赖满足；标签自身不会入队
kc daemon run            # 升级后的 daemon 认领 #42 后选择直发档
```

逐 Issue 解析表（同一次批量里的其他 Issue 各自独立判定，绝不共享档位）：

| 调用侧请求档位 | Issue 带 `direct-pr` 标签 | 解析结果 |
|---|---|---|
| `NORMAL`（默认） | 是 | `DIRECT` |
| `DIRECT`（`--direct-pr`） | 是 | `DIRECT`（来源记为旗标 + 标签） |
| `FAST`（`--fast-merge`） | 是 | 显式拒绝：两个旁路跳过的门禁不同，不静默取更强者 |
| 任意 | 否 | 沿用调用侧档位（默认行为零变化） |

- **只选档位，不放宽准入**：标签只决定"走哪一档"，直发档的准入条件仍由同一个 core 入口把关——**带 PRD 锚点的 Issue 一律拒绝**（无法证明不是 PRD-backed 的读取失败同样 fail-closed），依赖门禁照常执行。拒绝发生在 builder 与 PR 创建之前，不会被降级成 `NORMAL` 悄悄跑完。daemon 侧只隔离那一条 Issue，其余照常推进。
- **生命周期：保留 → 认领者消费 → 待恢复**：执行失败或建 PR 失败时标签**保留**，下一轮照常是直发意图。只有首次认领的胜者在**确认本次发布的那个 Draft PR** 之后删除它，且只删这一个标签；落败方既不建立档位也不删标签。删除失败与建 PR 不是原子操作，此时报告"发布成功、标签清理待恢复"并附上 PR URL，**不宣称本轮完全成功**。
- **本轮关联先于消费**：准入后的有效档位固定到本执行轮，Agent fallback 与恢复沿用它；运行中增删标签不动态切换阶段。runner 用现有 Issue 评论记录未完成发布轮、候选分支/head 及创建前无历史 PR 的事实。检查点只接受当前凭据作者，或经 fresh GitHub 仓库权限确认可管理 Issue 的作者；不将 authorAssociation 当作权限。检查点或权限查询失败时阻塞，不把失败当成无记录。创建前不存在旧 PR 的证明和同轮关联也使用严格完整 PR 查询：只有成功空列表代表不存在，查询失败、空输出或格式错误不能授权新发布或消费历史 PR。消费需要当前未完成轮关联，以及仓库、Issue、分支/head、DIRECT marker 匹配；历史 PR 即使同分支、同 head、同 marker，也不能自动消费新选择。
- **下一轮只补交接，不重建**：重新认领或 `kc recover --issue <N>` 先查未完成轮。确认对应的已发布 PR 后，仅补标签删除、移交到 `agent/automated-review-passed` 与完成记录，不重跑 Agent、不重复开 PR。DIRECT 的最终状态不随内联 supervisor 配置改变；只有最终状态切换成功后才完成发布轮检查点，切换失败仍可恢复。标签已删但移交前崩溃时也恢复原轮，不能退成新的 NORMAL 构建；发布后正文或 PRD 锚点变更时，清理专用路径可完成原交接，但不能借此启动新 DIRECT。关联无法核实则报告阻塞，不猜历史 PR 是本轮。
- **同名标签没有版本**：等标签消费且 workflow 交接完成后，才为新轮重加标签。清理窗口内并发重加同名标签表达新选择不受支持。同样，创建前无旧 PR 的检查与创建不是原子操作；外部操作者在窗口内手动创建完全同分支/head/marker PR，现有接口不能保证原子归属，需与认领者协调手动发布。
- **最终树验证责任在人**：标签与旗标一样只声明档位，PR 上的 marker 也不区分来源；直发 PR 的质量门禁转移到该 PR 的 CI 与人工对最终 Git tree 的验证——合并前确认 CI 变绿，并核对 landed tree 就是被验证过的那棵树。

### Operator 的发布档位判断与验证责任

| 档位 | runner 实际旁路 | 保留的责任 |
|---|---|---|
| NORMAL | 无 | 按配置执行 review、仓库验证命令、RV 重跑、独立 verifier 与 post-PR supervisor。 |
| FAST | RV 重跑、独立 verifier | pre-PR review Agent、仓库验证命令与配置启用的 supervisor 照常；保留干净已提交树与未验证声明。仅显式单目标，不适用于 stack 上游。 |
| DIRECT | FAST 两项，再加 pre-PR review Agent、runner 侧仓库验证命令、发布链内联 post-PR supervisor | builder 与发布前提、依赖/认领门禁、无 PRD 且正文可读准入、直发声明、PR CI，以及操作者对最终树的必要验证；不禁止独立后台 review。 |
| PRD_AUTO_MERGE | 独立 verifier | PRD 交付门、Realistic Validation、仓库验证命令、review Agent、post-PR supervisor、禁改终扫、PR checks 与分支保护；只用于显式授权的单个 PRD。 |

选择档位先看实际影响与可证明结果，不能按文件数或一段理由自动决定：

- 公共构造函数或调用契约、四层之间的契约、schema/迁移、认证与安全边界、范围不明的任务使用 **NORMAL**。局部单测绿灯不足以证明跨层或真实入口安全，不给这些任务贴直发标签绕过失败。
- FAST 与 DIRECT 减少的是 runner 的重复步骤，**不取消对最终改动的必要验证**。跑适用的现有检查及最高可行保真度的真实入口；改代码后重跑受影响验证并绑定最终 Git tree。失败、过期、被弱化或保真度不足的证据不能当 PASS；不能造绿灯、放宽断言、略去必要检查，或把手工注入状态/临时组件预览称为真实流程。此时转 NORMAL 或说明阻塞。
- 正例：纯注释/docstring 修正，确认无可执行差异并通过相应 lint/文档检查；局部文字修正，已在实际 CLI `--help` 或生产页面正常布局/Provider 中观察到正确文本。文字局部不意味着可以用草稿页替代；涉及流程、Portal 或父级布局仍保留生产边界。
- 设置标签是现有 GitHub 写操作，检查会话里已授权的目标、档位和副作用；授权有效且范围未扩张就继续，不新增每轮批准、理由参数、授权子命令或签名服务。只读“看看”不授予执行权限。
- PR marker 与正文记录旁路事实，**不建立 PASS，也不自动合并**。合并前核对 CI、必要真实入口/人工结果和最终合并树；旧 head 证据不能替代最新代码验证。

随包 operator 的「跑一次」说明包含完整判据与交接恢复路径；daemon 仅消费显式 Issue 标签，不提供全局 DIRECT 开关。

### 多条 run 之间的并发边界

不同 Issue 的 `kc run --issue <N>` 天然并发，不需要排队——**同仓有 daemon 在跑也一样**（daemon 的互斥只挡队列轮询，见上两节）：

```bash
# 两个 Issue 各一条命令，同时推进；互不等待
kc run --issue 42
kc run --issue 43
```

- 前台 `run` **不获取 repo 级 daemon 锁**：`--all-ready` 只做"是否有 daemon 存活"的只读检查（互斥语义见上文），显式单目标连这个检查都不做。所以 run 与 run 之间、定向 run 与 daemon 之间都不互斥。
- 每个 Issue 自带隔离资源：worktree 在 `.kc-worktrees/issue-<N>`，claim / blocked-claim 锁也按 worktree 独立；状态库走 WAL 容忍并发写。两条命令撞向**同一条 Issue** 时，由首次领取选举裁决归属（见上节），落败方安静跳过。
- **例外**：`--all-ready` 领的是同一份 ready 队列，两条 `--all-ready` 并发会双 claim，不要这么用。要并发多个 Issue，就给每个 Issue 各发一条 `--issue`。
- **统一并发上限不挡这里**：Backlog「并发」策略只闸门**自动执行**（daemon 补位/认领、Console「全局开始」）；显式 `kc run` 走的是 `execution_ceiling=None` 的全量语义，人在命令行人工点名的运行不因页面数字被压低。
- 停止常驻进程没有 `kc daemon stop`：`kc daemon` 只暴露 `run` / `status`，托管进程用 `kc registry stop --repo-id <id>`（对未托管的手动 `kc daemon` 无效，需自行结束进程）。

### daemon 的 autopilot 按次覆盖

```bash
# 配置 backlog.auto_advance=false，但本次 daemon 临时开调度
kc daemon --autopilot

# 配置 backlog.auto_advance=true，但本次 daemon 临时关调度
kc daemon --no-autopilot
```

- 优先级：**flag > 仓库 `.kedacode.toml` > 全局**；传了旗标即锁定本次常驻进程（之后改 `.kedacode.toml` 不影响本次进程），不传则每轮热读配置。
- 旗标**只覆盖 Backlog 自动推进**（发现/晋升 pending PRD、补槽）；它不修改全局自动合并设置。全仓自动合并仍由 `safety.auto_merge` + `autopilot.enabled` 双开关决定；单个 PRD 的 `prd-auto-merge` 授权是独立入口，仍要求 `autopilot.enabled`。

## 多仓库 Registry 兼容

`config.toml` 中的 `[agent_runner.repositories.*]` 现在作为显式 registry 兼容路径使用，适合 `--repo-id` 或 `--all`：

```toml
[agent_runner.repositories.example_service]
path = "/path/to/your/repo"
enabled = true
# Optional ``owner/name`` for ``gh pr list --repo`` (PR column on
# ``kc issue list``). 缺省时 PR 列为空 + stderr 一次性 WARN。
github_repo = "owner/repo"

[agent_runner.repositories.backend_service]
path = "/path/to/your/backend-service"
enabled = true
github_repo = "owner/backend-service"
```

- 每个仓库必须有 `path`（本地绝对路径）。
- `enabled = false` 可临时禁用某个仓库。
- `github_repo` 是可选的 `owner/name` 字符串，供 `kc issue list` 的 PR 列以及 GitHub API 操作使用；缺省时，GitHub API 客户端从目标仓库的 Git remote URL 推断仓库身份。两处都无法提供仓库身份时会提示配置该字段，不会调用 `gh repo view` 查询 GitHub 元数据。
- 与 `github_repo` 同属仓库身份信息的 `platform` 通过 `.kedacode.toml` 的 `[agent_runner.repository]` 段声明，省略时默认为 `github`。Gitea 仓库使用 Gitea REST API 完成 Issue、标签、评论、PR、合并与提交状态操作；实例地址和 `token_env` 必须登记在本机 `config.toml`，仓库配置不得指定令牌去向。Gitea 草稿 PR 用 `WIP: ` 标题前缀表示，转正式时移除。`kc takeover`、预览环境模板和容器凭据转交仍直接使用 `gh`，不属于 Gitea 支持范围；本次支持范围以 Gitea 1.21 为基线，不承诺 Forgejo。配置格式、HTTPS 要求与改回 GitHub 的方式见[配置指南](configuration.md#agent-runner-repo-config)。
- registry 配置中的 `github_repo` 仅供 `kc issue list` 查询 PR 列；GitHub API 操作仍从目标仓库自身的 `.kedacode.toml` 或 Git remote 解析仓库身份。
- registry 通常只保留 `path` 和 `enabled`；仓库级 overrides 仍兼容，但建议迁移到目标仓库的 `.kedacode.toml`。
- 未指定 `--repo`、`--repo-id` 或 `--all` 时，单仓库命令（如 `kc run`）只处理当前 Git 仓库；`kc daemon` 同样只处理当前已初始化注册仓库，未命中、未初始化或匹配多个时报错。如需监控所有 enabled registry entries，请显式使用 `--all`。

迁移示例：

```toml
# 旧 config.toml
[agent_runner.repositories.backend_service]
path = "/path/to/your/backend-service"
enabled = true
display_name = "Backend Service"

[agent_runner.repositories.backend_service.git]
remote = "origin"
base_branch = "main"

[agent_runner.repositories.backend_service.runner]
verification_commands = ["git diff --check", "uv run pytest"]
```

迁移后保留轻量 registry：

```toml
# config.toml
[agent_runner.repositories.backend_service]
path = "/path/to/your/backend-service"
enabled = true
```

把仓库细节放到目标仓库：

```toml
# /path/to/your/backend-service/.kedacode.toml
[agent_runner.repository]
id = "backend_service"
enabled = true
display_name = "Backend Service"

[agent_runner.git]
remote = "origin"
base_branch = "main"

[agent_runner.runner]
verification_commands = ["git diff --check", "uv run pytest"]
```

### Registry 生命周期管理

已注册仓库可以通过 `kc registry` 子命令重新初始化或取消托管，无需手动编辑 `config.toml` 或进目录改 `.kedacode.toml`。

#### 重新初始化（`kc registry reinit`）

当已接管仓库的 `.kedacode.toml` 配置（如 `git.remote`）与实际情况不一致时，可以重新初始化：

```bash
# 默认把 remote 重置为 origin，覆盖现有 .kedacode.toml
kc registry reinit --repo-id example-repo

# 显式指定 remote 和 base_branch
kc registry reinit --repo-id example-repo --remote upstream --base-branch develop

# 重新初始化后立刻重启 daemon
kc registry reinit --repo-id example-repo --start-daemons
```

#### 取消托管（`kc registry remove`）

停止 daemon 并从 registry 移除条目：

```bash
kc registry remove --repo-id example-repo
```

该命令只删除 `config.toml` 中的注册条目，**永不删除本地仓库目录**：托管 clone 与开发工作区都只能由人工在外部自行处理。管理终端「项目接入」页的「更多操作 → 移除」菜单走同一条语义。

#### 查看已注册仓库与运行状态（`kc registry list`）

```bash
kc registry list
```

输出会列出 `~/.kedacode/config.toml` 中所有已注册仓库，并显示每个仓库的 `daemon` 是否在运行，以及对应的进程 ID：

```
                            Registered repositories
┏━━━━━━━━━━━━━━━━━━━━━━━┳━━━━━━━━━━━━┳━━━━━━━━━━━━━━━━━━━━━━━━┳━━━━━━━━━┓
┃ repo_id               ┃ display... ┃ path                   ┃ daemon  ┃
┡━━━━━━━━━━━━━━━━━━━━━━━╇━━━━━━━━━━━━╇━━━━━━━━━━━━━━━━━━━━━━━━╇━━━━━━━━━┩
│ example-legacy    │ Legacy     │ /path/to/legacy       │ running │
│                       │            │                        │ (p123)  │
│ another-owner-repo    │ another    │ /path/to/another      │ stopped │
└───────────────────────┴────────────┴────────────────────────┴─────────┘
```

这可以帮助你确认哪些仓库当前正在后台跑 agent，以及是否重复启动了 daemon。

#### 扫描与注册本地仓库（`kc registry scan` / `kc registry sync`）

`kc registry scan <目录>` 只发现带 `.kedacode.toml` 的本地 Git 仓库，不写入配置；
已注册仓库会同时显示仓库本地 ID 和 registry ID，例如本地 ID 为 `freshai`、registry ID
为 `dewell-ai-assistant-team-freshai` 时，会显示 `(registered as dewell-ai-assistant-team-freshai)`。
`kc registry sync <目录>` 会把该目录下尚未注册的已初始化仓库加入全局 registry；重复路径会被识别为已注册，不会重复添加。

> **Managed vs Unmanaged**：
> - 通过 `kc registry start` / console / `kc takeover` 启动的 daemon 是**托管进程**，会写入 `~/.kedacode/processes.json`，状态显示为 `running (<process_id>)`，可用 `kc registry stop` 停止。
> - 直接在命令行执行 `kc daemon` 启动的进程是**未托管进程**。`kc registry list` 会通过扫描系统进程把它们识别出来，状态显示为 `running (unmanaged)`，但**不会**被 `kc registry stop` 停止，也没有独立的日志文件被 `registry` 命令管理。
> - 如果系统权限阻止读取完整进程表，`kc registry list` 会记录 warning 并跳过未托管进程扫描；注册仓库和托管进程状态仍会正常显示，此时手动启动的 daemon 可能不会出现在列表中。
> - 同时存在托管与未托管进程时，列表优先显示托管状态。

> **不要混用**：同一时间、同一仓库，建议要么只使用 `kc registry start` 管理 daemon，要么只手动运行 `kc daemon`。混用可能导致两个进程同时 claim 同一仓库的 Issues，且 `registry stop` 不会清理手动启动的进程。

> **单实例保护（self-guard）**：`kc daemon` / `kc daemon run` 启动时会按 `repo_id` 获取单实例锁（`~/.kedacode/daemon-locks/<repo_id>.lock`）。若该仓库已有存活的 daemon（无论托管还是手动启动），新进程会**直接拒绝启动并返回非零退出码**，而不会与既有 daemon 并发轮询、重复 claim 同一仓库的 Issues。不同 `repo_id` 的 daemon 互不影响、可并行运行。被 `kill -9` 等异常终止后残留的过期锁，会在下次启动时自动回收（按记录的 PID 判活，死进程的锁可被抢占）。该保护用于防止反复执行 `kc daemon` 堆积出大量并发实例、成倍消耗 agent 调用与 token 预算。

#### 诊断 Runner 失败与阻塞（`kc daemon failures`）

```bash
kc daemon failures --days 14
kc daemon failures --since 2026-11-16 --until 2026-11-29 --repo keda-main --json
kc daemon failures --repeat-threshold 5
```

命令只读查询本机运行账本。默认统计所有仓库最近 14 天的运行与尝试，按记录的开始时间筛选。`--repo` 接受账本仓库 ID。指定 `--since` 或 `--until` 后，使用显式 UTC 日历窗口并包含指定的整天，省略的一端不设边界。表格与 JSON 均提供运行结果、失败归因、达到阈值的反复未完成 Issue（默认 3 次），以及按执行器划分的尝试失败率、渠道容量及断连计数。空账本和无匹配仓库均返回 0。

自主轮询恢复发布时，若本机最近一次终态为 `blocked` 且记录中的 worktree HEAD 与当前提交一致，Runner 会跳过该 Issue 并记录 INFO 日志，即使远端仍挂着 `agent/running`。新提交、新的有效返工或解阻信号，以及显式 `kc run --issue <N>` 可恢复处理。显式运行仍遵循远端认领和工作流准入规则。若远端已切换到 `agent/blocked`，可通过 `kc blocked-continue --issue <N>` 提交解阻请求。旧账本中缺少提交指纹的阻塞记录会放行。

#### 查看 daemon 进程明细（`kc daemon status`）

`kc registry list` 只显示每个仓库 daemon 的汇总状态。如果你需要查看具体进程的 PID、启动时间、可执行路径、命令行、日志文件路径，以及该进程是托管还是未托管，使用：

```bash
# 在当前仓库目录下查看当前仓库
kc daemon status

# 查看指定仓库
kc daemon status --repo-id keda-main

# 查看所有 enabled 注册仓库
kc daemon status --all
```

输出示例：

```
                                 Daemon status
┏━━━━━━━━━┳━━━━━━━━━━━━━━━┳━━━━━━━━━━━━━━━┳━━━━━━┳━━━━━━━━━━━━┳━━━━━━━━━━━━┳━━━━━━━━━━┳━━━━━━━━━━━━━━━━━━━━━━┳━━━━━━━━━━━━━━━━━━━━━━┓
┃ repo_id ┃ kind          ┃ status        ┃  pid ┃ process_id ┃ started_at ┃ log_path ┃ executable           ┃ command              ┃
┡━━━━━━━━━╇━━━━━━━━━━━━━━━╇━━━━━━━━━━━━━━━╇━━━━━━╇━━━━━━━━━━━━╇━━━━━━━━━━━━╇━━━━━━━━━━╇━━━━━━━━━━━━━━━━━━━━━━╇━━━━━━━━━━━━━━━━━━━━━━┩
│ keda-m… │ daemon        │ managed run…  │ 1234 │ abc123def  │ 2026-06-2… │ …/proce… │ kc                  │ kc daemon --repo-i… │
│ keda-m… │ daemon        │ unmanaged r…  │ 5678 │ unmanaged… │ 2026-06-2… │ -        │ /usr/bin…            │ /usr/bin/kc daemon … │
└─────────┴───────────────┴───────────────┴──────┴────────────┴────────────┴──────────┴──────────────────────┴──────────────────────┘
```

- `managed running`：通过 `kc registry start` / `kc takeover` / console 启动的托管进程。
- `unmanaged running`：直接在命令行执行 `kc daemon` 启动的进程。
- `log_path`：托管进程的真实日志文件路径；`-` 表示未托管进程（无独立日志文件）。
- `version`：daemon **启动时**加载的 KedaCode 版本。daemon 一直按启动时的代码运行，升级 kc 后不重启就会继续跑旧代码，所以这里与当前已安装版本做对比：
  - 一致时只显示版本号，例如 `0.9.1`；
  - 不一致时显示为 `0.9.0 (installed 0.9.1)`，并在表格下方提示重启：托管进程给出 `kc registry stop --repo-id <id> && kc registry start --repo-id <id>`，手动启动的进程提示结束后重新运行 `kc daemon`；
  - `unknown` 表示 daemon 没有上报版本（本功能上线前启动的旧进程，或刚启动、尚未完成首轮轮询），同样提示重启。

  版本不一致只提示，退出码仍为 `0`。`--json` 每行带 `loaded_version`（未上报时为 `null`）、`installed_version` 与 `version_status`（`current` / `mismatch` / `unknown`）；机器模式下 stdout 只输出 JSON，不打印提示。已安装版本本身取不到时（例如在源码树里直接运行，版本回退为 `0.0.0+unknown`），`version_status` 为 `unknown` 且不提示重启。

#### 查看进程日志（`kc logs`）

`kc logs` 让你直接从命令行查看 daemon 的进程日志，无需拼接文件路径或打开 Web 管理终端。

```bash
# 查看当前仓库 daemon 的最近 200 行日志
kc logs

# 指定仓库
kc logs --repo-id keda-main

# 查看最近 50 行
kc logs --lines 50

# 实时跟随日志（Ctrl-C 退出）
kc logs -f
```

行为说明：

- `kc logs` 默认查看 `daemon` 进程；`--kind` 目前只接受 `daemon`。
- `-n / --lines N` 控制初始回看行数（默认 200）。
- `-f / --follow` 在初始回看后持续输出新增内容，直到 Ctrl-C 或进程退出。
- 无 running 进程时，打印回退指引（最近进程日志路径或全局 `logs/app-YYYY-MM-DD.log`），退出码 0。
- 全局日文件名只由 `infrastructure/logging/logger.py` 的 `daily_log_path()` 产出，回退提示与真正在写的文件因此不会漂移；跨午夜的长驻进程（`kc loop-daemon`、`kc registry start` 拉起的 runner）会在下一次写日志时自动切到当天文件，并在切换时按 `log_retention_days`（默认 14）清理过期日志。
- 仓库目标推断逻辑与 `kc daemon` 一致：未指定 `--repo-id` 时从当前工作目录推断唯一 enabled 注册仓。

#### 查看单个 Issue 的实时输出（`kc logs --issue`）

按当前目录选择注册仓库时，CLI 和 Console 优先匹配当前 Git 根目录。未直接登记的工作树位于主仓的 `.kc-worktrees/` 或旧版 `.iar-worktrees/` 下，且 Git 双向指针确认归属时，可直接使用主仓的注册信息。例如在任务工作树的子目录中运行 `kc logs --issue 702`。普通工作树可显式传入 `--repo-id`。

单次 `kc run` 或 daemon 处理某个 Issue 时，Agent 的可见输出会即时落到
`logs/agent-runner/issues/<repo_id>/issue-<N>-<时间戳>.log`，根目录始终是
**登记路径**：即使 `kc run --repo` 指向该仓库的另一个 checkout（如 git
worktree），日志也写回登记路径下，Console 与 `kc logs --issue` 才读得到。用 `--issue`
可以在**另一个终端**按 Issue 号查看这条流，无需知道进程 ID 或日志目录。
监督轮询接手已有的 PR 返工请求时也写独立的 Issue 日志，结束后记录运行结果。
完成评论携带稳定的请求标识，即使修复只涉及 PR 元数据且分支 head 不变，也能将评论与本次返工请求关联。

```bash
# 查看 Issue #42 最近一次尝试的最近输出（尾部窗口）
kc logs --repo-id keda-main --issue 42

# 持续跟随 Issue #42 的输出（重试时自动切换尝试，Ctrl-C 退出）
kc logs --repo-id keda-main --issue 42 --follow
```

行为说明：

- `--issue <N>` 与任何显式的 `--kind` 互斥，包括 `--kind daemon`。省略 `--issue` 与 `--kind` 时默认查看 daemon 进程日志。
- 首次输出给**尾部窗口**（默认最近 64 KiB，再按 `--lines` 截行），不会从头倾泻整份日志；之后按字节偏移增量续读。
- 默认跟随该 Issue 的**最新尝试**；重试产生新文件时 CLI 会提示并切换。
- Issue 尚未开始、日志已清理或仓库未注册时，显示明确的空态 / 不可用提示，不会回退到别的 Issue 或进程日志。
- 任务日志默认打开「Agent 动态」，按写入顺序展示当前加载范围内的进度说明，点击折叠行可展开连续的工具调用。「工具调用」单独列出工具记录，同一调用内按命令原文依次配对开始和结束。时间来自日志行，跨午夜等无法确认间隔时不显示耗时。「已结束」只表示收到结束记录，不能据此判断成功。
- 查找或定位错误时切到「完整日志」，按原始顺序展示当前加载的日志，可筛选阶段和来源、复制上下文。各视图停在底部时跟随新内容，向上查看历史时暂停跟随。
- 单次 `kc run`（串行）与并行 daemon 使用同一归属规则；串行时启动终端收到的就是这条 per-Issue 流的镜像，因此**同样带行首时间戳**——与未经路由时终端实时视图的显示一致（TTY 与重定向都一样），不是「无前缀的原始输出」。
- Agent 流式输出的每个物理行在写入 per-Issue 日志、实时看板与前台镜像时带 `[HH:MM:SS]` 行首时间戳，可与心跳行的完整日期时间前缀对照时间线。调度器的单 Issue 输出与执行上下文包装在 `core/use_cases/agent_runner_orchestration_routing.py`；时间戳由**输出路由 sink** 统一添加（`core/use_cases/agent_runner_output_routing.py`）：agent 生产者交给 sink 的始终是可读原文，所以合议的 `workspaces/**/*.md` 等原文产物不会被塞进时间线。文本增量只在行首加一次时间戳，不会切断同一行；`[kc-attempt-end]` 终态标记不经 sink，保持裸行，`--follow` 仍能精确匹配它。该前缀是**runner 机器本地时钟**盖的墙钟时间，不含日期与时区，无法被可靠换算：Web 日志视图（Issue 实时输出、进程日志抽屉）原样展示并自带说明，不会把 runner 本地时间当成浏览器时区转换；需要跨机器对时的真实瞬间请读事件账本的 ISO `occurred_at`（见 `docs/ai-standards/time-display.md`）。
- 这条流里还带 `[kc-invocation-start]` / `[kc-invocation-end]` / `[kc-invocation-coverage-incomplete]` 三种结构化标记，用来核对"这段时间到底起了几次进程、每次谁在跑、跑成什么样"。字段读法、模型三态、`retry_of` 链与缺口解读见「Agent 调用记录与停滞诊断（Invocation Tracing）」。`grep '\[kc-invocation-' <日志文件>` 可以直接抽出调用清单。

`kc daemon` 本身继续作为启动 daemon 的快捷命令，等效于 `kc daemon run`。例如：

```bash
kc daemon --repo-id keda-main --interval 300
# 等效于
kc daemon run --repo-id keda-main --interval 300
```

#### 启动与停止托管 daemon（`kc registry start` / `kc registry stop`）

对于已经在 registry 中注册且已 init 的本地仓库（例如你手动 `kc init` 过的 `keda-main`），可以直接用 `start` / `stop` 管理 daemon 生命周期，无需 `reinit --start-daemons`（后者会重置 `.kedacode.toml`）：

```bash
# 启动单个仓库的 daemon
kc registry start --repo-id keda-main

# 启动所有 enabled 注册仓的 daemon
kc registry start --all

# 停止单个仓库的 daemon
kc registry stop --repo-id keda-main

# 停止所有 running 的 daemon
kc registry stop --all
```

`start` 会把进程登记到 `~/.kedacode/processes.json`，因此 `kc registry list` 会显示 `running`；`stop` 会从 processes.json 读取 running 记录并优雅停止对应进程。连续两次 `start --repo-id` 会因"已存在 running 进程"失败，需先 `stop`。

> **与 `reinit --start-daemons` / `takeover` 的区别**：`registry start` 不修改 `.kedacode.toml`，不重新初始化仓库配置，仅负责 spawn / stop 托管进程。适合本地开发目录或已经 init 过的仓库。

> **重启后恢复**：`kc` 不会自动复活重启前的 daemon。把 `kc registry start --repo-id <id>` 写进 macOS `launchd` plist 或 Linux systemd service，可实现开机自启。

## 全局多仓库接管（`kc takeover`）

全局安装 `kc` 后，你可以从任意目录直接接管 GitHub 仓库，无需手动 `git clone`、`kc init` 和编辑 registry。

### 前置条件

- 已全局安装 `kc`（见上文"安装"）。
- 已登录 GitHub CLI：`gh auth login -h github.com`。
- `kc` 会在首次需要时自动把默认配置复制到 `~/.kedacode/config.toml`，作为全局配置源。

### 交互式接管

```bash
# 列出当前 gh 用户可见的仓库，勾选后自动接管
kc takeover
```

流程：

1. 检查 `gh` 登录状态。
2. 调用 `gh repo list` 拉取仓库列表（默认 100 条）。
3. 过滤掉已经注册且本地路径存在的仓库。
4. 在终端展示 checkbox 多选界面，输入编号 toggle、`all` 全选、`none` 清空、`done` 确认、`quit` 取消。
5. 对每个选中的仓库：
   - `gh repo clone <owner>/<repo> ~/.kedacode/repos/<owner>/<repo>`
   - 在新 clone 的仓库执行 `kc init`
   - 写入 `~/.kedacode/config.toml` 的 `[agent_runner.repositories.<repo_id>]`
6. 默认启动 `kc daemon` 托管子进程（在目标仓库路径下启动，因此只监控该仓库）。

> 克隆目标目录 `~/.kedacode/repos/<owner>/<repo>` 已存在时不会被复用：该仓库直接判失败并报错，需人工先改名或移走那个目录（或改 `--clone-root`）再重试。

### 非交互式与批量接管

```bash
# 直接指定仓库，适合脚本
kc takeover --repos owner/repo-a owner/repo-b

# 指定组织或用户
kc takeover --owner myorg --limit 200

# 指定 clone 根目录（默认 ~/.kedacode/repos）
kc takeover --clone-root ~/kc-repos

# 只接管，不启动 daemon
kc takeover --repos owner/repo-a --no-start

# 预览将要执行的操作，不写入任何文件
kc takeover --repos owner/repo-a --dry-run
```

### 全局配置与进程日志

接管后的仓库注册在 `~/.kedacode/config.toml` 中，托管进程使用：

- `~/.kedacode/console.db`：运行历史与审计日志。
- `~/.kedacode/processes.json`：托管进程 pidfile registry。
- `~/.kedacode/process-logs/<repo_id>/`：daemon 的 stdout/stderr 日志。

你可以通过 `kc console` 启动管理终端查看、停止、重启这些进程；已运行的 FastAPI 服务也可以直接访问同一组 console API。

### 接管后的日常命令

```bash
# 查看所有托管进程状态（通过 HTTP API）
curl http://localhost:8000/api/v1/agent-runner/console/processes

# 停止某个托管进程
# 先在 list 响应中找到 process_id，再调用 stop 端点
curl -X POST http://localhost:8000/api/v1/agent-runner/console/processes/<process-id>/stop

# 查看进程日志
curl 'http://localhost:8000/api/v1/agent-runner/console/processes/<process-id>/logs?offset=0'

# 手动对某个接管的仓库跑一次
kc run --repo-id owner-repo-a
```

## 状态流转与两阶段审查

### 完整状态机

```text
agent/ready
    → claim → agent/running
    → implementation agent commit
    → RV / 证据 / PRD 执行侧收尾通过
    → push implementation branch + create Draft PR（尚无 verifier label）
    → publish review evidence branch（dashboard Review 可预览）
    → independent verifier
    → Issue comment: Implementation Complete
    → pre-PR review (仍在 agent/running; reviewer 修复会清旧标签并重新验证)
    → reuse or create Draft PR
    → agent/supervising
    → Issue comment: Draft PR Created
    → post-PR supervisor cycle
    → supervisor approve → agent/automated-review-passed
    → supervisor repair/rebase → configured repair agent runs within agent/supervising → review next pass
    → supervisor human-input-needed → agent/blocked
    → supervisor failed → agent/failed
```

### Pre-PR Review

新实现路径在实现 agent 完成、PRD 执行侧交付收尾和本地验证通过后，先 `git push` 并创建或复用未签核的 Draft PR。PR 出现后立即把人审材料发布到证据分支，看板即可显示 `Review` 入口；此时 Issue 仍在运行，verifier 继续独立验证。verifier 通过后才执行 pre-PR AI code review。复用已提交本地 commit 的恢复路径也会先发布 Draft PR 和可预览的人审材料，再执行 review 与最终 HEAD 复核：

1. RV 证据和仓库验证命令通过、PRD 执行侧条目完成并归档后，runner 将分支 push 到配置 remote，并创建或复用 Draft PR；此时不添加 `validation/verifier-passed`
2. Draft PR 创建成功后，runner 尽力把验证证据或已有的人审材料上传到证据分支；PRD Issue 与普通 Issue 共用该入口。没有人审页时写入诊断但不新增交付硬门禁。看板按 PR 仓库刷新证据分支索引，同一仓库的远端查询至少间隔 30 秒，因此 `Review` 按钮通常可在 verifier 运行期间出现；材料发布失败只记录告警，不阻断 verifier。该入口表示可以提前查看材料，不表示验证通过或已经进入待人工评审状态
3. 独立 verifier 对已提交工作树进行验证；失败时进入原有修复循环，后续合格提交更新同一个 Draft PR
4. verifier 通过后，runner 写 Issue comment `Implementation Complete` 并构建 review packet（Issue、PRD、提交 diff、工作区状态、验证结果、AI standards、review workflow）
5. **Reviewer 必须通过 Skill 工具调用 `code-reviewer` skill**，完整收集已确认的问题，在同一会话逐项修复并验证。默认自修节点最终交付 `summary` 和 `repairs` JSON 报告，记录发现的问题、实际修改和验证结果。仓库可在 `[agent_runner.pre_pr_review].review_prompt_template` 覆盖公共审查规则，节点仍会追加对应模式的执行与输出约定。
6. 若 reviewer 在当前 worktree / Issue 下已有可续传 session id，就接着该会话执行 review；没有记录时创建新会话。单次审核默认最多运行 30 分钟，连续 10 分钟没有输出也会超时。结构化输出里的 `Reconnecting...` 提示保留在日志里，不重置静默计时。工具完成等正常输出会重置静默计时，不能延长单次墙钟上限。长时间静默的构建也可能触发超时，可按仓库调高 `inactivity_timeout_seconds`。
7. Reviewer 可直接修改 worktree；修改后写入 `.agent-runner/commit-request.json`
8. Runner 通过 commit proxy 提交 reviewer 修改、重新运行 `verification_commands` 并 push 修复；更新 PR head 前先移除已有的 `validation/verifier-passed`，最终复核通过后再加回
9. Runner 写 Issue comment `Pre-PR Review Result`（含 findings 表格）
10. Review 通过后复用已创建的 Draft PR（或在提前发布失败时补建）；最终 head 的证据分支和 PR 证据评论在 verifier 结论发布阶段刷新；review 未收敛时走软失败路径并写 comment

Review packet 单独标明未提交的工作区状态。提交 diff 超过 8,000 字符时，预览仍列出所有变更文件，并给出读取当前基线与待审提交之间完整差异的 Git 命令。
默认审查规则要求从需求对应的正常入口核对实现。需求同时覆盖其他命令、配置分支或已有状态时，审查者应验证受影响的路径再作结论。

可操作的问题必须有明确需求或既有契约作为依据。任务没有要求改变的优先级、默认值和
兼容行为应保留；需求有歧义时说明不确定之处，不能自行发明新规则再据此修改代码。
应用补丁因上下文不匹配被拒绝后，先重新读取受影响文件，再基于当前内容修订。

提前出现的 `Review` 入口只允许预览验证材料：Issue 仍显示运行中，verifier 失败时仍按失败或阻塞状态呈现。PR 证据评论随最终 verifier 结论发布；`human/awaiting-review` 仍等 post-PR supervisor 通过且策略要求人工处理后才添加。

提前创建的 Draft PR 正文是首次发布时的快照；verifier 修复会更新 PR 分支，但复用已有 PR 时不会重写正文。审查时以 PR 当前 head 和 diff 为准。

Pre-PR review 默认由 reviewer 在工作树里修复确认的缺陷，再通过 `commit-request.json` 请求提交。目标平台暂时不可用时，仍先写可做的补丁，运行当前环境能跑的检查，并如实记录待验证项。能否提交由 Issue 和仓库规则决定，Runner 按原有提交与验证流程处理补丁。

Reviewer 记录最终修复后通过的定向检查。若代码、测试和相关配置未变，可以沿用该结果；仅整理审阅证据、提交请求或结论时无需重跑同一检查。修复和检查完成后，写好提交请求并返回审查结论，Runner 继续验证最终提交。

自修节点的最终 JSON 使用 `summary` 和 `repairs`，每项保留问题字段（`category` / `severity` / `file` / `line` / `title` / `description`），并填写实际结果。

| 字段 | 含义 |
|---|---|
| `status` | `fixed` 表示已修并验证，`blocked` 表示尝试可行方案后仍受具体障碍阻塞 |
| `fix` | 实际修改及涉及文件，阻塞时写已尝试的方案和部分修复 |
| `verification` | 最终代码树上的检查命令与实际结果 |
| `blocker` | 无法继续的障碍及继续所需条件，已修项留空 |

没有发现问题时返回空 `repairs`。Reviewer 应持续处理所有已确认问题，失败命令需要继续诊断修复；外部依赖阻塞时继续完成其他能做的代码修改。全部修复并通过检查后，Runner 提交补丁并结束这轮审查，随后执行最终 HEAD 的既有验证。报告仍有阻塞项时，Runner 保存可提交的部分补丁、发布逐项修复记录，并以 `pre_pr_review_repair` 转入 `agent/blocked`，待解除障碍后继续。

解析器兼容旧版 `verdict` / `findings` 报告，并在内部将修复结果转换为既有编排信号。自修节点无需输出 `approved` 或 `changes_requested`。旧报告中的未解决 findings 仍会阻止正常发布，通过提交检查的部分补丁也不能覆盖这个结果。只读审核节点继续使用原有 verdict 与 findings 契约。

旧版报告缺少提交请求或没有实际补丁时，仍按 `commit_request_reminder_attempts`（默认 1 次）提醒。新版报告明确记录的阻塞直接交接。`max_attempts`（默认 2 轮）继续限制提交失败等恢复轮数。

解除阻塞后的续跑会携带 Issue 需求、最近的修复报告和具体阻塞原因，从已有提交继续处理剩余问题。有禁改路径时仍保留路径处理要求。通过 `kc blocked-continue` 直接续跑再次遇到修复阻塞时，恢复 `agent/blocked` 并发布新的阻塞说明，避免停留在 `agent/running`。

> **执行事故的换人回退**：reviewer **进程层面**的失败不是「review 未通过」，也不会把 Issue 判死。审核日志用 `wall_clock` 和 `inactivity` 区分两种超时。只读审核和直接修复都按审核阶段保存执行器上报的会话 ID。执行器支持续接且有可用记录时，按 `runner.timeout_resume_attempts` 默认追加一次同等时限的执行机会（默认两次合计最多 60 分钟，按会话计算，换人另计）。没有可续传的 session 或预算耗尽后，才与 agent 进程非零退出、启动 I/O 错误及 provider 容量失败（429/529）一样，升级为可换人错误 `AgentExecutionError`，交由跨 agent fallback 链换下一个候选 agent 重试。只有 `UnrecoverableError`（安全/分支违规）与 `ForbiddenBlockedError`（禁改路径）这类每个 agent 都会撞同一堵墙的失败才直接冒泡，不换人。此前 `subprocess.TimeoutExpired` 等异常会一路冒到顶层 `except Exception` 直接落 `agent/failed`；现在超时优先尝试续跑。

当某一轮 reviewer 补丁在提交门禁上失败（`commit_requested_changes` 抛 `VerificationFailedError`，如 `verification_commands` 或 `pre_commit_verification_command` 复跑失败）时，runner 会做两件事再进入下一轮：(1) 把失败命令与截断后的 stdout/stderr（复用 `format_verification_failure`）写进下一轮 review packet 的 “Previous reviewer patch was REJECTED …” 段落，让 reviewer 针对真正的门禁失败调整做法，而不是蒙眼重复同一补丁；(2) 调用 `unstage_changes`（`git reset --mixed`）把失败补丁 unstage，改动仍留在工作区供下一轮修订，避免残留 staged 内容被 `git add -A` 原样重提、每轮撞同一堵墙。该反馈只投喂给紧接着的一轮；提交成功或首轮时不携带。若**最后一轮**补丁仍被提交门禁拒绝，Issue 转入 `agent/blocked`（`block_type=pre_pr_review_commit_gate`）而不是 `agent/failed`：再自动重跑只会撞同一堵墙，而门禁本身也可能误判（实证：reviewer 把 main 合进分支后，jscpd 把 main 上既有的重复算成本次改动）。人修好门禁失败或门禁本身并推送后，用 `kc blocked-continue <N>` 继续。

#### 审-修分工（`repair_agent`）

`[agent_runner.pre_pr_review].repair_agent` 决定这一段的 findings 由谁落实成代码，取三个值：

| 取值 | 含义 |
|---|---|
| `self`（默认） | 审核者在同一会话逐项修复并自验，返回修复结果报告 |
| `executor` | 审核者只出 findings；改代码交回本次实现者（拿不到时按 Issue 标签回落并写日志） |
| `<agent 名>` | 审核者只出 findings，改代码交给这个名字；未注册则在该阶段开始前 fail-fast |

非 `self` 模式下这一段的执行顺序变为：

1. review packet 追加 `Read-only review mode` 段（禁止改文件、禁止写 `.agent-runner/commit-request.json`），审核者以 `deliberate` 用途启动——对声明了该用途的 agent（如 codex）是沙箱级硬只读；未声明该用途的 agent 回落到 `run` 用途并打 WARNING，此时只读约束仅由提示词与下面的丢弃规则兜底。
2. 审核者若仍写出 `commit-request.json`，该文件被**直接删除、不触发任何提交**，Issue 评论里会写明这件事；它已经改掉的**文件**不回滚（回滚是破坏性的），而是并入修复者本轮的提交。
3. verdict 为 `changes_requested` 且有 findings 时，runner 用共享构建器 `build_repair_prompt` 生成修复提示词（Issue 上下文 + 本轮 findings 清单 + 既有的提交请求约束），以解析出的修复者、`run` 用途启动。
4. 修复者缺少实际补丁或提交请求时，沿用 `commit_request_reminder_attempts` 的同轮提醒重试。
5. 后续仍由提交代理验证并推送补丁。只读审核的 findings 需要在后续审核轮次确认已解决；轮次用尽仍要求修改时保留补丁并停止正常发布。

Issue 评论结构随之增加 `- Repairer: <agent>` 一行（仅非 `self` 模式），便于在 GitHub 上直接看出这一轮谁审、谁修。

#### 三处"配置写了不生效"的修正

同一批改动顺带修掉了三处静默失效的路由缺陷：

1. `allow_same_agent = false` 时审核者不再硬编码回落到 `codex`，而是从 agent 注册表里取第一个不等于实现者的 agent；注册表里只有实现者一个 agent 时保持原样并打 WARNING。
2. `kc daemon` 入口解析 supervisor 的优先级改为「命令行 `--agent` > `[agent_runner.post_pr_supervisor].supervisor_agent` > Issue 标签路由」，与发布路径共用 `resolve_supervisor_agent`。此前该入口完全不读配置里的 supervisor。
3. 审核 / 修复 / 收尾 / 校验 / 恢复 / 冲突解决等**二级调用点**此前都没有把运行时配置传下去，导致注册表里的自定义 agent 与内置 agent 的参数覆盖在这些阶段被静默忽略（自定义 agent 作审核者会直接报未注册）。现在 `src/backend` 内每个 `run_agent_with_prompt*` 调用点都传 `config`，并由 `tests/test_agent_config_consistency.py::test_every_agent_invocation_call_site_passes_config` 用 AST 守卫防止回退。**已显式配置过 agent 覆盖的仓库，这些阶段第一次会真正按配置执行。**


Pre-PR review 不产生独立的 durable label，整个过程仍在 `agent/running` 内。Runner 会记录 review start、cycle、reviewer exit code、parsed verdict、commit-request 处理、push callback、findings 计数和 result comment 写入等日志；底层进程 runner 对长时间运行的 agent 命令每 60 秒输出一次 heartbeat，并在达到 timeout 时终止子进程。

> **空 commit request 行为**：当 reviewer 写出了 `.agent-runner/commit-request.json` 但工作树已无任何可提交改动（例如 reviewer 的建议与现状一致，或上一轮 cycle 已经提交过修复），runner 会按 reviewer 解析出的真实 verdict 处理：
>
> - `approved` → 写一条 `Pre-PR Review Result` 评论（action summary 为 `reviewer approved with an empty commit request`），循环正常收敛。
> - `changes_requested` 且有 findings → 还有同轮提醒次数时，清理空请求，把 findings 带给修复者继续改。用尽同轮提醒次数后，Runner 记录 `reviewer requested changes but produced no committable diff` 并进入下一轮；用尽 `max_attempts` 后按审核失败处理。
>
> 若 reviewer stdout 没有可解析的 JSON verdict，runner 会在 commit request 中读取可选的 `verdict`、`summary`、`findings_high`、`findings_medium`、`findings_low` 元数据作为兜底。空提交信号由 `EmptyCommitRequestError`（`RuntimeError` 的子类，message 保持 `"Agent requested a commit but produced no file changes."`）承载，因此 `is_recoverable_commit_request_error(...)` 仍把它分类为可恢复，且不会被升级为 `Pre-PR review repair failed` 硬失败。

> **approved + 非空补丁行为**：当 reviewer verdict 为 `approved` 且写出了非空 `.agent-runner/commit-request.json` 时，runner 通过 commit proxy 提交补丁、重跑 `verification_commands` 并通过 push callback 把修复 push 到远程，成功后该轮直接收敛通过（action summary 为 `reviewer approved and runner committed follow-up patch`），不会被降级为 `changes_requested` 后在最后一轮硬失败。若 verdict 为 `changes_requested` 且补丁提交成功，则继续下一轮 cycle；用尽 `max_attempts` 时，软失败信息反映最后一轮的实际结果（`reviewer patched and runner committed follow-up changes`），不会显示更早 cycle 的陈旧摘要。

### Post-PR Supervisor

Draft PR 创建后，Issue 先进入 `agent/supervising`，并立即运行至少一次 supervisor cycle：

1. Runner 写 Issue comment `Draft PR Created`
2. Supervisor 收集 PR context、Issue comments、PR comments、base branch 状态、CI/check 状态、diff、verification results
3. 如果 worktree 在只读 supervisor cycle 开始前仍有未提交变更，runner 会自动 `git stash push -u` 把它们临时存起来，cycle 结束后再根据 supervisor 决策恢复（pop）或继续保留（`wait_for_checks`）
4. Supervisor 输出结构化 action：
   - `approve_for_human_review` → 恢复 stash 后若 worktree 干净则进入 `agent/automated-review-passed`，仍有未提交变更则进入 `agent/blocked`
   - `repair_pr_branch` / `resolve_conflict` → 恢复 stash 后调用配置的 repair agent，在 `agent/supervising` 内修复现有 PR branch
   - `rebase_pr_branch` → 恢复 stash 后在 `agent/supervising` 内执行 rebase
   - `wait_for_checks` → 保持 stash 与 `agent/supervising`，等待 PR checks 完成
   - `request_human_input` → 恢复 stash 后进入 `agent/blocked`，但必须带有可操作 summary
   - `mark_failed` → 恢复 stash 后进入 `agent/failed`
5. 执行前先写 `post_pr_rework_requested` event marker，Issue 保持 `agent/supervising`；post-PR repair/rebase 不重新排进 builder 的 `agent/running` 队列
6. 修复在当前 supervisor pass 内执行；若进程中断，后续 工作流轮询 会核对 marker 对应的 PR head 后续跑。marker 已过期时记录 `post_pr_rework_superseded` 并针对当前 PR context 重新评审
7. rework 成功后写 `rebase_repair_complete` marker，后续 工作流轮询 根据 PR、checks 与评论变化继续监督

修复 Agent 写出 `.agent-runner/commit-request.json`、但没有产生文件改动时，runner 将其视为良性空操作：对当前 worktree 运行配置验证，通过后返回监督循环重新读取 PR 上下文。空提交不会直接批准 PR；如果验证失败，失败摘要会进入下一轮修复提示词。

#### Supervisor diff 分层注入与跨 cycle finding 累积

Supervisor 评审长 PR 时，整包 diff 会被截断到 `max_diff_chars`（默认 6000）字符——关键变更常常整个落在窗口外。配置 `key_paths` 后，命中的路径前缀下的文件 diff **全量**进入 prompt，其余文件共享剩余字符预算：

```toml
[agent_runner.post_pr_supervisor]
key_paths = ["src/backend/core/", "pyproject.toml"]
max_diff_chars = 6000
```

prompt 结构变为：`Changed files (N)` 清单 → `--- Key files (full diff) ---` → `--- Other files (truncated to N chars) ---`。`key_paths` 为空时退化为原来的整体截断。若配置的路径前缀一个文件都没命中，日志会打 WARNING 提示前缀写错。

Supervisor 还能跨 cycle 记住未解决的 findings：LLM 可以在 JSON 决策里附带 `findings[]`（每项含 `title`，以及可选的 `severity` / `file` / `line` / `description` / `status`）。kc 把它们合并进 `<worktree>/.kedacode/state/issue-<N>/findings.json`（已被 `.kedacode/` gitignore 排除），下一个 cycle 的 prompt 会带上 `Previous unresolved findings from cycles X..Y:` 段。已在后续 cycle 修好的 finding 用 `status: "resolved"` 上报即可出列。用 `previous_findings_injection_enabled = false` 关闭注入。

#### 冲突优先与分支同步

如果平台确认 PR 存在合并冲突，即使 CI 失败或尚未启动，先处理基线。仅落后于目标分支不会自动触发变基。监督动作 `resolve_conflict` 和 `rebase_pr_branch` 共用变基执行器。Keda 负责获取基线、继续变基、本地验证及按原远端提交保护推送。普通修复 Agent 不得自行合入主干。推送后核对原 PR、分支、新提交和可合并性，平台尚未计算完成时只复查，换提交后不沿用旧结论。

在 `[agent_runner.post_pr_supervisor]` 下，`max_rebase_rounds` 默认 2，限制单个 Issue 的变基轮次。`max_repair_attempts` 默认 2，限制普通修复轮次，并保留变基过程中对单个重放提交的尝试上限。历史请求仍按原标记计数。每个类别同一提交至多发起一次请求。读取平台状态不消耗新轮次。变基仍冲突或无进展时停止重复执行。

启用监督且 `recovery_mode = "safe"` 时，若最近的内置冲突修复因次数耗尽或变基后仍冲突而阻塞，守护进程检查原 PR 是否出现可合并的新提交。必须有可信阻塞记录、同一分支、归属明确且干净的本机工作树，提交与远端一致，并且无人接管。锁内再次核对后仅启动新提交的监督，不清空历史预算。关闭、接管、未知状态或不同 PR 均不触发。旧运行保留原结论。

#### PR 后修复的审-修分工（`post_pr_supervisor.repair_agent`）

supervisor 本身始终是只读审阅；`[agent_runner.post_pr_supervisor].repair_agent` 只决定**判定需要改代码之后由谁动手**，取值语义与 pre-PR 那一段同名同义：

- `self`（默认）：supervisor 自己执行修复，与历史行为一致。
- `executor`：使用本次实现者作为 repair agent。发布路径显式把本次实现者传下去；拿不到本次实现者的入口（独立跑 `kc daemon`、rework 路径等）按 Issue 标签回落，并在日志里写明用的是哪一种来源。无论选哪个 repair agent，Supervisor 触发的修复都在 `agent/supervising` 生命周期内执行。
- `<agent 名>`：指定 agent；未注册时该阶段开始前 fail-fast。

两个修复调用点（supervisor 修复循环、rework 路径）共用解析器 `resolve_repair_agent`，避免两条路径语义分叉。修复提示词由 `build_repair_prompt` 生成，带 Issue 上下文与本轮 findings 清单（rework 路径取 `.kedacode/state/issue-<N>/findings.json` 里未解决的累积 findings），修复者不必自己重新推断要改什么。

#### Rebase Conflict Recovery Branch Guard

在 rebase conflict recovery 过程中，runner 会在继续 rebase 之前先校验当前 branch。如果 `git branch --show-current` 返回 PR branch 名称，说明工作区处于正常 branch 上，恢复流程继续执行。如果返回空（表示处于 detached HEAD 的 rebase 中间态），runner 不会仅凭空 branch 名称就继续，而是进一步读取 Git 的 active rebase metadata（`.git/rebase-merge/head-name` 或 `.git/rebase-apply/head-name`），确认 rebase 目标 branch 与预期的 PR branch 一致后才允许继续。

如果 rebase metadata 缺失、目标 branch 未知，或者解析出的目标与预期 PR branch 不匹配，runner 会拒绝继续并抛出带有诊断信息的错误，且**不会自动 abort rebase**。这样可以把工作区保留在冲突状态，供运维人员手动排查。该检查独立于普通的 commit proxy branch validation，专门用于保护 rebase 中间态。

冲突修复 Agent 写了 `commit-request.json`、但没有产生文件变更时，runner 会清理请求并尝试 `git rebase --continue`。只有 Git 确认 rebase 继续成功后才运行验证并推送；若冲突仍未解决，则继续现有重试流程，不会仅因空提交请求就把 Issue 判为失败。Agent 未写提交请求却留下文件变更时仍拒绝继续。

- 正常 branch：直接校验 branch 名称与预期 PR branch 是否一致。
- Detached HEAD rebase：读取 `.git/rebase-merge/head-name` 或 `.git/rebase-apply/head-name` 解析目标 branch。
- 目标未知或不匹配：拒绝继续，保留 rebase 状态，输出诊断错误。

### 工作流持续观察与独立修复节点

PR 发布后的持续观察由 `delivery` 工作流和主 `kc daemon` 接续；旧 `kc supervise`、`kc supervise-daemon` 与 `review_once` 入口已下线。内置工作流把职责拆成三个节点：

1. `wait_for_ci`（`runner.monitor_ci`）读取同一个 PR 的 checks 并保存观察游标；
2. `supervisor`（`runner.post_pr_supervisor`）只做一次只读判定，输出通过、等待检查、修复、变基、解冲突、阻塞或失败；
3. `repair_pr`（`runner.repair_pr`）只在工作流存在 `supervisor -> repair_pr` 连线时执行一次修复，推送新 head 后沿 `repair_pr -> wait_for_ci` 回流。

因此，**是否自动修复由工作流拓扑决定**，不再有全局或单 PRD 的 CI 自动修复策略开关。自定义工作流若未连接修复分支，监督判定需要修复时会转入 `agent/blocked` 并留下人工处理说明，PR 分支不会被修改。节点 `max_activations` 与同一 head 的修复 marker 去重共同限制重入和预算。

Issue 队列扫描、Issue 详情/评论读取、标签和评论写入，以及 PR 上下文、检查状态、按分支查 PR 和 PR 对话评论都使用 GitHub REST API，避免 daemon 高频轮询消耗 GraphQL 配额。GraphQL 与 REST 限流熔断按 API 类型隔离；剩余的 GitHub CLI 搜索路径触发 GraphQL 限流时会延期本轮，不把 Issue 改成失败状态。

GitHub API 明确返回限流时，runner 和 supervisor 会把本轮标记为延期，不触发 Agent fallback，也不把 Issue 改成 `agent/failed`；保留当前 workflow label 与已写入的事件 marker，由下一次 daemon 轮询重试。Supervisor 结果 marker 已发布、但最终标签交接被限流时，下一轮会沿用上述 marker 对齐逻辑，不会重复调用 Supervisor。

#### 跨进程共享的额度预算与用量账本

所有 `gh` 调用共用同一个账号额度（GraphQL 与 REST 各 5000/小时），而 daemon、Monitor（`kc console`）、CLI 是各自独立的进程。`create_github_client` 创建的每个 client 都接上同一份账本 `<本机状态目录>/github-api-budget.json`（可用环境变量 `KC_GITHUB_API_BUDGET_PATH` 改位置）。各进程按以下方式共享额度和记录用量。

- **额度保护**：各进程共用探测记录，正常有请求时约每分钟检查一次。每轮探测额外使用一次只取响应头的认证 REST 用户查询，计入用量。若额度端点与实际响应的 core 余量不符，采用较低余量和对应重置时间，403 的有效响应头也参与判断。REST 和 GraphQL 分别记账。当任一资源剩余不超过上限的 15%（最低 50 次），daemon 暂停新一轮领取，Console 暂停周期扫描与活跃任务轮询，给认领续期、收尾和人工操作留出余量。额度耗尽时，暂停对应类型的请求直至重置。外部工具仍能消耗同一账号的额度，因此预留不能保证续期一定成功。
- **任务中心**：表头显示本机最近一次探测的余量、暂停原因与预计恢复时间。前端每分钟读取一次本机状态，不额外访问 GitHub。多个 Console 共用同一额度账本时，Backlog 由一个进程轮询。监控按 Console 历史数据库分别选出一个轮询进程，同库的其他进程待命，持锁进程退出后自动接替。不同库仍共享额度与暂停窗口。手动刷新仍可用。
- **限流后接续**：归属无法核实时停止写回。本机心跳记录了限流且执行已排空时，等原认领完整租期届满、重新核对认领和人工接管状态，再按原流程恢复。限流对账标为 `github_rate_limit`，序号 0 不消耗普通恢复次数。其他进程只看到过期认领、缺少原因时仍按原安全策略处理。
- **评论身份**：只对匹配的可信评论查当前账号。标准 gh 配置下，同进程合并身份请求并最多缓存一分钟，配置变更立即失效。环境令牌和无法辨别登录环境时重新读取，其他作者的权限每轮重新核验。
- **用量账本**：每次真实请求按 `<进程来源> <graphql|rest>:<操作>` 计数（使用固定端点模板，不记录仓库、用户、分支和提交等动态值，如 `kc daemon rest:api GET issues/N/comments`；未知端点归为 `other`），按小时保留 24 小时。计数先攒在内存里，每 10 次或 10 秒批量落盘，所以不会成为额外的 I/O 负担。daemon 每小时记一行汇总日志 `GitHub API usage this hour: total=…; …`，列出前 8 类；因为账本是所有进程共用的，这一行反映的是整台机器本小时各来源的消耗，可以直接回答“额度被谁用掉了”。想看完整数据：`jq '.usage' <账本路径>`。

写入账本时持有旁路 `.lock` 的排他锁并在持锁后重新读盘合并，多个进程同时记账不会互相覆盖。
依赖或人工接管控制读取失败时，共享日志保留故障类别；具体 Issue 与仓库需在有权访问的任务上下文中核对。

#### daemon 的额度暂停与空闲退避

- **暂停期整轮跳过**：账本处于暂停期（耗尽或额度偏低）时，daemon 不再发起本轮轮询（日志 `GitHub API budget is paused; skipping this round`），睡到暂停结束（单次最多 5 分钟，之后重新检查，因为别的进程的探测可能已让额度提前恢复）。
- **空闲退避**：连续 2 个轮次没有可领取任务、没有执行中任务且无异常后（仅等待依赖的任务不阻止退避），轮询间隔每多一个空闲轮次翻倍，最多拉长到基础 `--interval` 的 4 倍（默认 120 秒 → 最长 480 秒）；一旦发现可领取的任务、仍有任务在执行或某轮出错，立即恢复基础间隔。退避的代价是新打上 `agent/ready` 的 Issue 最长要多等几分钟才会被认领，loop 的到期触发同理；`run_agent_daemon(idle_backoff_max_factor=1)` 可关闭退避。

> **常驻 daemon 升级后必须重启**：daemon 在启动时一次性加载代码。本页描述的 REST 化读取、暂停闸门与退避，只对**重启之后**的进程生效；长期不重启的旧 daemon 会继续用旧的 GraphQL `gh issue list` 轮询，那正是此前持续限流的主因。

Supervisor 结果评论会把自身写入后的 Issue comment 数量记录进 marker，
因此 runner 自己写出的 `Agent Runner Post-PR Supervisor` 评论不会触发下一轮重审。

例外：最新 supervisor marker 记录的 action 为 `mark_failed` 时（如 agent
基础设施崩溃重试耗尽、或输出不可解析触发 fail-closed），上一轮并没有产出
有效评审结论。此时人工把 label 从 `agent/failed` 拨回 `agent/supervising`
即视为明确的重试请求，即使上下文完全未变化也会重新运行 supervisor cycle，
不需要靠加评论或推新 commit 来"制造变化"。

PR context 读取使用当前 GitHub CLI 支持的 `statusCheckRollup` 字段聚合
checks 状态：

- 任一 check/status 失败时，`checks_state=FAILURE`
- 任一 check/status 仍在 queued、in_progress 或 pending 时，`checks_state=PENDING`
- 所有 check/status 成功、skipped 或 neutral 时，`checks_state=SUCCESS`
- 无 CI/check rollup 时，`checks_state` 为空，不阻断人工 review

平台不再按 checks 聚合状态改写 supervisor 动作：`checks_state`/`checks_summary` 是 Agent 的观察事实，不是动作指令。Supervisor Agent 结合 checks 摘要（可见的失败/进行中 check 名称、结论与链接）、PRD 验收要求、本地验证与其它证据，自行在合法动作中选择——真实执行的代码/测试失败可请求 `repair_pr_branch`，checks 仍在运行可选择 `wait_for_checks`，CI 未运行或基础设施不可用（如账单受限）且 PRD 未把该远端检查列为硬性验收项时可进入人工 review，但必须明确披露远端 CI 未验证，不得当作通过。runner 仍执行与 CI 分类无关的确定性安全门：

- PR 当前不可合并或存在冲突（`mergeable=false`）且 Agent 选择 approve、wait 或 request_human_input 时，动作会被改写为 `rebase_pr_branch`；该守卫不读取 checks 状态
- open PR 存在但完整 PR context 暂时无法读取时，本轮 supervision 会 defer 并保留待观察状态；发布、rework 后续评审和循环内再次评审都不会使用不完整 context 批准进入 review
- supervisor 输出无法解析、返回未知 action，或返回空 summary 的 `request_human_input` 时，本轮会进入 `agent/failed`，不会生成无原因的 `agent/blocked`；平台不得根据 checks 状态猜测替代动作
- supervisor agent 进程非零退出且 stdout 中识别不到任何 JSON 决策（如 claude CLI 遇到 API / 网络错误崩溃）时，视为基础设施级失败，会在同一 cycle 内重试至多 `max_agent_crash_retries` 次；重试之间指数退避（从 `crash_retry_initial_backoff_seconds` 起每次翻倍，单次等待封顶 `crash_retry_max_backoff_seconds`，默认 30s 起、上限 10 分钟），以扛住分钟级的 API 提供方中断。重试仍失败才进入 `agent/failed`，summary 会标明是 agent infrastructure failure。非零退出但 stdout 中仍能识别出 JSON 决策时直接使用该决策，不消耗重试次数

这样可确保 pending rework 不被一次新的 supervisor 结果覆盖；supervising 下的请求由工作流轮询续跑，只有旧的 runner-owned `agent/running` 请求才由 `kc run` 消费。

注意：merge queue 的自动合并仍会在合并前等待 checks 全绿（见下文"Autopilot 快速档（合并队列）"），这与 supervisor 的动作选择相互独立——进入人工 review 不代表验收完成，也不产生自动合并或归档资格。

工作流运行记录会保存每个节点的 result 与激活次数。修复类结果由同一工作流的 `repair_pr` 节点在 PR branch worktree 中执行，不再交给独立的审查命令。

### Rework Guard

`kc run` 遇到 `agent/running` Issue 时，不会自动视为 rework。只有同时满足以下条件才会进入旧的 runner-owned PR branch rework 路径：

1. Issue comments 中存在尚未被 `rebase_repair_complete`、`draft_pr_created`、`implementation_complete` 或 `publish_recovered` 消费的 `phase=post_pr_rework_requested` marker
2. 该 marker 包含 PR branch
3. 该 PR branch 仍有 open PR，且 marker 中的 `head_sha` 与 open PR 当前 head 一致；不一致说明 PR 已被外部更新，旧的 rework 请求不再安全

后续 `post_pr_supervisor` 这类观察类 marker 不会覆盖 pending rework marker；只有明确的完成/发布类 marker 才会消费旧 rework 请求。新的 post-PR supervisor repair 保持 `agent/supervising`，由 工作流轮询 执行或在进程中断后恢复，不走这条 `kc run` 路径。

如果 pending rework 存在但对应 worktree 路径已不存在（例如被手动删除），runner 会将 Issue 转入 `agent/blocked` 并写评论说明缺失路径与恢复步骤，而不是在错误的目录上执行 repair/rebase。

否则 `kc run` 会跳过该 Issue，避免抢占另一个 runner 正在首次执行的任务。

## kc issue list

`kc issue list` 是一个**只读**视图命令，用于回答"哪些 issue 已经提交了 PR、哪些还在排队"。它拉取每个目标仓库的 Issue 列表，并补齐每个 Issue 关联的 Pull Request 状态。

### CWD 自动检测

不传 `--repo` / `--repo-id` / `--all-registered` 时，命令根据 `Path.cwd() / ".kedacode.toml"` 是否存在自动决定单仓 / 全仓模式：

- 存在 `.kedacode.toml`（即 `REPOSITORY_CONFIG_FILENAME`）→ 等价 `--repo Path.cwd()`，只列当前仓
- 不存在 → 等价 `--all-registered`，跨 `config.toml` 中所有 enabled 注册仓

### Flag 表

| Flag | 说明 |
|---|---|
| `--repo <path>` | 强制单仓模式，指向任意本地仓库路径 |
| `--repo-id <id>` | 强制单仓模式，指向 `config.toml` 注册项 |
| `--all-registered` | 强制多仓扫描，即使 cwd 是 KedaCode 项目仓 |
| `--state <open\|closed\|all>` | Issue 状态过滤（默认 `all`） |
| `--label <name>` | 仅显示带该 label 的 Issue |
| `--with-pr` | 仅显示至少有一个 PR 的 Issue |
| `--without-pr` | 仅显示无 PR 的 Issue；与 `--with-pr` 互斥 |
| `--limit <n>` | 每仓最多拉取 Issue 数（默认 100） |
| `--output <table\|json>` | 渲染格式（默认 `table`） |

### 示例：单仓（cwd 是 KedaCode 项目仓）

```bash
$ cd ~/code/keda
$ kc issue list
  #     TITLE                              LABELS              STATE   PRS
  42    Add issue list command              kc-agent-ready     open    #143 [draft]
  41    Fix label sync                      kc-bug, urgent     open    #140 [merged]
  40    Update docs                          kc-docs            closed  —
```

### 示例：全仓扫描（cwd 不是 KedaCode 项目仓）

```bash
$ cd /tmp
$ kc issue list
  REPO              #     TITLE                              STATE   PRS
  owner/repo-a      12    Refactor init                       open    #55 [open]
  owner/repo-a      11    Add tests                            open    —
  owner/repo-b      7     Fix crash                            open    #22 [merged]
```

### 示例：JSON 输出（脚本消费）

```bash
$ kc issue list --with-pr --output json | jq -c '.number, .pulls[0].state'
12
open
7
merged
```

JSON 输出每行一个 `IssueWithPulls` 对象，字段稳定：`repo?`、`number`、`title`、`state`、`labels`、`updated_at`、`url`、`pulls[]`（每个 pull 含 `number` / `state` / `url` / `is_draft` / `merged` / `title`）。

### 错误行为

- `--repo` 与 `--repo-id` 同时传 → 退出码非零，提示互斥
- `--with-pr` 与 `--without-pr` 同时传 → 退出码非零，提示互斥
- 单仓调用失败（gh 不可用、网络错误）→ 退出码非零，错误信息包含 repo 路径和错误原因
- 全仓模式下某仓 API 失败不影响其他仓，最终退出码非零，stderr 含该仓错误

## kc events 只读事实流

`kc events` 把本机 `console_store` 已落盘的 Agent 调用、PRD 生命周期与审计事件输出为一行一条的 NDJSON。它仅查询 SQLite，不启动 Console 或 daemon，也不写入事实表。

```bash
# 按时间升序读取最早的 5 条；occurred_at 保持 UTC 偏移
kc events --limit 5

# 从任意一条事件携带的游标续读
kc events --cursor <cursor>

# 组合过滤；text 时间按执行机器本地时区展示
kc events --repo-id owner/repo --issue 42 --type invocation_started --format text

# 轮询新事件并有界退出
kc events --follow --interval 1 --max-events 1 --timeout 5
```

信封含 `schema_version`、不透明 Base64URL `cursor`、`event_id`、`event_type`、来源、UTC `occurred_at`、仓库 / Issue / run 身份和结构化 `payload`。`--limit` 默认 50 且至少为 1；`--interval` 必须大于 0。`--max-events` 与 `--timeout` 仅用于 `--follow`。空账本输出零行并成功；无效游标或参数返回非零状态并写明原因。

## kc lifecycle

`kc lifecycle` 从本机 console 生命周期账本只读查询 Issue 的当前阶段与事件时间线。默认列出账本中所有有关联 Issue 的记录，不访问 GitHub，也不设置时间范围；指定 `--repo-id` 可缩小到单仓。

```bash
# 列出所有已记录的 Issue 当前阶段
kc lifecycle

# 查某个 Issue 的当前阶段与完整事件时间线
kc lifecycle --repo-id keda-main --issue 268

# 筛选历史上到达过 validation_passed 的 Issue；当前阶段会一并显示
kc lifecycle --reached validation_passed

# 按当前阶段精确筛选
kc lifecycle --phase blocked

# 输出机器可读结果
kc lifecycle --reached validation_passed --json
```

- `--reached <event>` 按事件历史筛选：命中该事件的 Issue 即使后来进入评审、阻塞、失败或完成阶段，仍会保留在结果中。可选值来自生命周期事件闭集；纯观测事件 `agent_token_usage` 不作为里程碑。
- `--phase <phase>` 只匹配当前阶段，支持 `none`、`queued`、`executing`、`validating`、`reviewing`、`merging`、`blocked`、`failed`、`completed`。
- `--issue <n>` 显示事件时间线；若不同仓库存在同号 Issue 且没有传 `--repo-id`，会分别显示匹配记录。
- `--json` 输出每条生命周期的 run、阶段、结局、账本完整性与事件详情，供脚本消费。记录里另带一个 `invocations` 键，本命令下**恒为 `null`**：调用明细只在 Backlog 的 PRD 生命周期详情接口里按 Issue 组装，`kc lifecycle` 不查调用账本，也不改变任何 CLI 参数、退出码或命令树。
- 表格与详情里的事件时间按**执行机器本地时区**显示（带本地偏移）；`--json` 与账本原文保持 UTC（`+00:00`），见 `docs/ai-standards/time-display.md`。
- 数据来自本机 `history_db_path` 指向的 SQLite 生命周期账本。其它机器上的记录不会自动同步到这里；账本没有记录时，命令会报告空结果，不会把它推断成“未开始”。
- 生命周期阶段是 `queued`、`executing`、`validating`、`reviewing`、`merging`、`blocked`、`failed`、`completed` 等粗粒度阶段；`--reached` 则按更细的历史事件（例如 `validation_passed`）筛选。

## 常用命令

```bash
# 初始化当前目标仓库配置
kc init

# 重装/刷新用户级 Skill（不触碰 .kedacode.toml，仓库已 init 过也能用）
kc skill install --dry-run
kc skill install

# 清掉旧版 kc init 钉死在 .kedacode.toml 里的 generated_content（先预览再执行）
kc config migrate --dry-run
kc config migrate

# 同步当前仓库 Labels
kc labels sync

# 同步单个配置仓库
kc labels sync --repo-id keda

# 按 priority/P0 → P3、同级 Issue 编号升序预览 ready 队列；不运行 Agent
kc run --all-ready --dry-run --max-issues 3

# 从 PRD 创建 ready Issue（默认发布 PRD）
kc issue create tasks/pending/example.md --repo-id keda --type feature --agent codex --ready

# 一次从多个 PRD 创建 ready Issue（支持 shell glob）
kc issue create tasks/pending/*.md --repo-id keda --type feature --agent codex --ready

# 直接传文件夹，自动展开其中所有 *.md PRD
kc issue create tasks/pending --repo-id keda --type feature --agent codex --ready

# 多个 PRD 时不能共用 --title（每个 PRD 仍从自身的 H1 标题生成 Issue 标题）
# kc issue create tasks/pending/*.md --title "Shared"   # 会报错
# kc issue create tasks/pending --title "Shared"        # 同样会报错

# 一句话需求直接开 Issue（不产生也不引用任何 PRD；与 PRD 路径参数互斥）
kc issue create --from-prompt "登录页在 token 过期时应当跳转到 SSO 而不是白屏"

# 默认即进队列由 daemon 挑；只想先建一条待定 Issue 时用 --no-ready
kc issue create --from-prompt "给 CLI 的 logs 命令补一个 --json 输出"
kc issue create --from-prompt "先不开工，等排队" --no-ready

# 需要该 Issue 自带验收清单时显式开启（默认正文没有 Realistic Validation 小节）
kc issue create --from-prompt "重排 ready 队列的排序规则" --require-validation

# 单次执行（dry-run 预览；目标必填）
kc run --issue 42 --dry-run
kc run --all-ready --dry-run

# 单次执行（当前仓库的某个 Issue）
kc run --issue 42

# 处理整个 ready 队列（等价删除前的无目标 `kc run`）
kc run --all-ready

# 显式处理所有 enabled registry entries
kc run --all --all-ready

# Daemon 模式（默认每 120 秒轮询一次，仅当前已初始化注册仓库；加 --all 才处理所有 enabled registry entries）
kc daemon

# 手动驱动一次 backlog 调度（一次 continuous-scheduling pass：reconcile + promote + discover，不用等 daemon 轮询）
kc backlog advance


# 恢复发布失败（仅用于已完成审查后的 push/PR 收尾失败）
kc recover --issue 5

# 恢复发布失败（显式确认分支名）
kc recover --issue 5 --branch issue-5
```

## REPL 入口

直接运行 `kc`（不带任何子命令）会进入交互式 REPL 入口。底层调用
[`claude` / `codex` / `kimi`](#repl-agent-command-protocol) 等本地
agent，把仓库上下文与自然语言指令直接转成 KedaCode 子命令并执行。

### 行为差异

| 触发方式 | 行为 |
|---|---|
| `kc`（TTY） | 启动 REPL，循环读取用户输入，调用 agent，把 agent 标注的 `<<KC_EXEC>>` 命令翻译成 `kc <subcommand>` 并执行 |
| `kc`（非 TTY） | 打印 Typer 帮助文本并以非零退出码失败，避免 CI / pipe 脚本 hang 住 |
| `kc --help` / `kc -h` | 仍然打印帮助（不进入 REPL） |
| `kc repl` | 显式启动 REPL 的子命令形式 |
| `kc repl --agent codex` | 显式覆盖 REPL 默认 agent |

非 TTY 行为保证现有脚本（如 `cd repo && kc --help`）继续工作。

### REPL Agent & Command Protocol

- 默认 agent 来自 `[agent_runner.repl].default_agent`（默认 `claude`）。
- `--agent codex|kimi` 可覆盖；`--agent auto` 在 REPL 入口被拒绝并回退
  到 `[agent_runner.repl].default_agent`（auto 仅用于 `kc run`）。
- agent 的回复里通过标记协议请求执行 KedaCode 子命令：

  ```
  <<KC_EXEC>> kc labels sync --dry-run <<END_KC_EXEC>>
  ```

  REPL 把标记里的命令交给命令执行器，执行器按白名单与确认策略运行：
  - 默认白名单覆盖 `init` / `labels` / `issue` / `run` / `daemon` /
    `recover` / `blocked-continue` / `ask` / `deliberate` / `takeover` /
    `worktree` / `registry` / `workflow` / `completion`。
  - 只读 / dry-run 命令自动执行（`labels sync --dry-run`、
    `run --dry-run`、`ask --plan-only` 等）。
  - 写操作 / 高风险命令（`run`、`daemon`、`issue create`、`recover`、
    `blocked-continue`、`worktree create/remove` 等）执行前会询问
    `Execute? [y/N]`。
  - 不在白名单内的命令、含 shell 元字符的请求、`git push` / `git merge`
    / `git reset` 等直接 git 写操作都会被拒绝并反馈给 agent。

每次执行的结果以 `[KC_EXEC_RESULT]` 块回写到对话历史；agent 在下一轮
回复里就能看到 stdout / stderr / exit_code。

### 退出与审计

- 用户输入 `/exit` 或 `Ctrl+C` / EOF 时退出 REPL，返回码为 0。
- 会话元数据、对话历史、命令执行记录写入
  `logs/agent-runner/repl/<session-id>/`，包含 `session.json`、
  `transcript.md` 与 `commands.json`。可通过 `[agent_runner.repl].default_output_dir`
  覆盖。
- REPL 内部最大 64 轮（防御性封顶），防止 agent 卡在循环里无限增长。

### 与 `kc ask` 的边界

- `kc ask <prompt>` 是单次决策入口：要求 agent 输出结构化 JSON
  DecisionPlan + 受控执行；适合 CI / 一次性自动执行场景。
- `kc`（REPL）是持续多轮对话入口：agent 可以反复请求执行 KedaCode 子命令，
  每轮都把结果反馈回对话；适合本地探索与人工协作场景。
- 二者共享 `[agent_runner.interactive_decision]` 与
  `[agent_runner.repl]` 配置段，但 settings 完全独立（默认 agent、
  超时、白名单都分开）。

### 示例：同步 Labels 并启动 daemon

```bash
$ cd /path/to/repo
$ kc
kc> sync the labels for me, then start the daemon.
I'll sync the labels.
<<KC_EXEC>> kc labels sync <<END_KC_EXEC>>
[Executed] kc labels sync
stdout: ✅ labels synced

Now I'll start the daemon.
<<KC_EXEC>> kc daemon <<END_KC_EXEC>>
This command starts a long-running daemon. Execute? [y/N] y
[Executed] kc daemon
stdout: Daemon started with PID 12345

kc> /exit
```

## PRD Rework Workflow

`kc` supports the reverse of `kc issue create`: automatically generating or rewriting a PRD from an existing GitHub Issue. This is useful when an Issue is created directly on GitHub and later needs a canonical PRD, or when an existing Issue receives new comments that require updating its PRD.

> **PRD 不是执行的前置条件。** 没有 `- PRD path:` 锚点的 Issue 一样可以跑：`kc run --issue <N>`
> 直接领取（见「显式定向的领取准入」），需要连审核与仓库验证一起省掉时用 `kc run --issue <N> --direct-pr`。
> 本节是**按需增强**路径——想让这条 Issue 事后拥有规范 PRD（可归档、有验收清单）时才打
> `agent/rework-prd`。注意锚点一旦写入，`--direct-pr` 与 Issue 上的 `direct-pr` 标签就不再适用于该
> Issue 的新执行：PRD-backed 的交付必须走
> PRD 交付门禁并归档其 PRD。已有未完成 DIRECT 轮的清理恢复只补交接，不借此重建。

### Triggering PRD Rework

To trigger the workflow, add the `agent/rework-prd` label to an open Issue:

```bash
gh issue edit <issue-number> --add-label agent/rework-prd
```

> **Note:** The `agent/rework-prd` label is provisioned automatically by `kc init` and `kc labels sync`. If your repository was initialized before this label was added, run `kc labels sync` once so the label exists before you apply it.

The next daemon pass or `kc run` will detect the label and process the Issue before normal ready-issue execution.

### What Happens During PRD Rework

1. **List**: The runner queries open Issues labeled `agent/rework-prd` (default limit 1 per pass).
2. **Worktree**: It creates or reuses the `issue-<N>` worktree (the same worktree/branch a downstream ready-issue run would use), so the PRD never touches the main working tree.
3. **Collect**: It loads the Issue body and all comments.
4. **Resolve Path** (inside the worktree):
   - If the Issue body already contains a `- PRD path: \`...\`` anchor, the runner rewrites that same file.
   - If no anchor exists, the runner generates a new filename under `tasks/pending/` using the pattern `P<priority>-<TYPE>-YYYYMMDD-HHMMSS-prd-<slug>.md` (priority/type are inferred from `priority/<p>` and `type/<t>` labels, or the `[Type]` title prefix).
5. **Generate**: It calls the configured content generator. In agent mode the prompt is built from the user-level `prd` skill that `kc init` fetched from remote `zata-codes-template` (the single source of the PRD methodology and output contract); if the skill is unreachable it falls back to the configured `prompt` template, then to a minimal fallback PRD.
6. **Write**: The PRD file is written inside the worktree (overwriting existing or creating new).
7. **Commit + Publish**: The PRD is committed to the `issue-<N>` branch and published via `publish_changes` — pushed to the remote and opened (or reused) as a **draft PR**. A regenerated-but-identical PRD that produces no new commit skips PR creation.
8. **Update Issue**:
   - Inserts/updates the `PRD path:` anchor in the Issue body. When the repository resolves to a GitHub remote, the anchor line gets a clickable suffix appended after the closing backtick (e.g. ``（[在 GitHub 打开](https://github.com/<owner>/<repo>/blob/HEAD/<path>)）``); the machine-readable anchor itself stays intact (see `issue_prd_github_link.py`).
   - Removes `agent/rework-prd`.
   - Adds `source/prd`.
   - Optionally adds `agent/ready`. Because the PRD is committed to the `issue-<N>` branch, a downstream ready-issue run reusing that worktree can read it, so `agent/ready` is safe to keep.
9. **Comment**: Posts a success comment with the PRD path, generation source, and the draft PR link.

Because the PRD lands on the `issue-<N>` branch behind a draft PR (instead of being written straight into `main`), the main working tree stays clean and the change is reviewable before merge.

### Label Transitions

```text
agent/rework-prd  →  source/prd (+ agent/ready optional)
```

On failure:

```text
agent/rework-prd  →  agent/failed
```

A failure comment is posted with the error and instructions to re-add `agent/rework-prd` to retry.

### Stopping at the PRD (skip auto-implementation)

By default, generation does **not** stop at the PRD. Step 8 adds `agent/ready`, and within the **same** `kc run` / daemon pass the PRD-rework phase (`process_prd_rework_issues`) runs *before* the ready-issue phase (`run_once`). So the freshly generated Issue can be claimed and implemented in that same pass; the implementation commits land on the same `issue-<N>` branch and accumulate in the same draft PR as the PRD.

If you want the runner to generate the PRD but **hold before implementing** (e.g. to review the PRD on its own first), use the dependency gate. Add an `kc:depends-on` marker to the **Issue body**, pointing at a sentinel Issue you keep open until you are ready:

```text
<!-- kc:depends-on #<sentinel-issue> -->
```

How it behaves:

- The gate is evaluated in the ready-issue phase (`run_once`), **not** during PRD generation. The PRD is still generated, committed, and published as a draft PR; only implementation is held.
- An unsatisfied dependency adds `agent/waiting` and the Issue is skipped. An Issue dependency is satisfied when the target Issue is **closed**. Close the sentinel Issue to release — the next pass clears `agent/waiting` and proceeds to implementation.
- Add the marker to the Issue body **before** the rework pass. Removing `agent/ready` after generation is racy, because generation and the first claim can happen in the same pass; the body marker is evaluated up front and avoids that race. The rework step only edits the `PRD path:` line, so a pre-existing marker is preserved. See the "Issue 依赖门禁（Dependency Gate）" section above for full marker semantics.

This reuses the inter-Issue ordering gate as a manual hold, so it needs a real sentinel Issue to point at. If you are fine reviewing the PRD and its implementation together, you do not need to block at all — nothing merges until the draft PR passes human review and validation sign-off.

### Configuration

The PRD-from-Issue generation target is configured under `[agent_runner.generated_content.prd_from_issue]`:

```toml
[agent_runner.generated_content.prd_from_issue]
enabled = true
mode = "agent"
agent = "auto"
timeout_seconds = 600
body_template = "..."
prompt = "..."   # fallback only — used when the prd skill spec is unreachable
```

In `mode = "agent"`, the PRD prompt is built from the `prd` skill spec rather than the inline `prompt`. The skill path is resolved as: explicit override → `KEDACODE_PRD_SKILL_PATH` → keda's own `~/.kedacode/skills/prd` → per-agent user-level skills directories derived from each agent's `auth_home` in the agent registry（如 `~/.codex/skills`、`~/.claude/skills`、`~/.kimi-code/skills`）. `KEDACODE_SKILLS_DIR` overrides the install root (CI and tests use it to land the install in a temporary directory). `kc init` fetches only `prd` and `code-reviewer` from the remote `ZataZhang/zata-codes-template` repository and installs them into keda's own skills root first, then into every detected agent's user-level skills root; Keda does not ship their contents in its wheel. Keda's own copy is resolved first on purpose: the agent directories belong to the agents and their user, so deleting the copy there must not cost the runner its ability to parse PRDs. The skill is the single source of the PRD methodology/output contract, so the inline `prompt` is kept only as a fallback for when the skill file cannot be read.

The skill is also the single source of PRD **parsing**: Acceptance Checklist and Change Log structure come from the skill's `scripts/prd_contract.py`, which the runner invokes as a subprocess and consumes as JSON. Keda carries no parser of its own, so the skill must be installed as a whole — `kc init` copies the full `skills/prd` directory, `scripts/` included. The startup preflight checks both the contract version and the presence of that sibling script, which means **the unit test suite needs a real installed skill too**: CI installs one (`kc init` with `KEDACODE_SKILLS_DIR` pointing at a temporary skills root, exported as `KEDACODE_PRD_SKILL_PATH`) and local runs need the skill installed (`kc init`) or `KEDACODE_PRD_SKILL_PATH` set.

See the "Generated Content 配置" section above for the full template variable list and example.

### Failure Recovery

If PRD generation fails (e.g., AI agent error, write permission issue, or invalid output), the runner:

- Removes `agent/rework-prd`.
- Adds `agent/failed`.
- Comments on the Issue with the error and retry instructions.

After fixing the root cause, manually re-add `agent/rework-prd` to retry.

## 失败重跑

Issue 执行失败后会被标记为 `agent/failed`，runner 不会再自动处理。以下是将失败 Issue 重新置为可执行状态的完整流程。

> 普通实现失败的 `Agent Runner Failed` 评论末尾自带 relabel 指引；发布失败与已有 PR 的 rebase HEAD 不匹配则提示 `kc recover`。后者可能发生在 rebase 已完成、supervisor 仍持有旧 HEAD 时，不要把 Issue 重新标为 `agent/ready`。

### 错误分级与 fallback 链（escalation ladder）

交付验证失败、提交失败、未产出 commit 或重复检查停滞不能直接证明执行器不可用。恢复耗尽或停滞时，runner 使用 supervisor 生命周期的强制只读 generate profile，在原工作区诊断，读取失败证据、历次修复、工作树差异和同分支 PR 检查。相同工作树的 PRD 门禁连续失败也可提前进入诊断。诊断必须提供原因、证据和具体下一步，选择：

- `continue`：存在新的修复路径，本轮授权当前执行器追加一次完整交付尝试。失败后如有新记录且仍有额度，再用最新证据诊断。
- `wait`：短暂的外部依赖故障可在持有认领时按节点参数等待，重新核对执行权后再试。等待也消耗本轮额度。
- `switch`：问题可自动修复，但当前执行器反复无效，说明换人为何可能有效，再走既有候选链。
- `human`：有明确凭据、权限、外部操作或需求决策障碍，进入 `agent/blocked` 并给出人工动作。
- `uncertain`：证据不足、诊断失败或缺少强制只读能力，保留失败与未知项，停止自动恢复；不冒充人工阻塞。

恢复时，执行器按最近失败的检查和诊断建议逐项复核，说明新证据与未解决项。外部依赖要分别确认本地客户端和配置指向的服务。真实验收命令超时时，先定位卡住的步骤。若命令只启动服务，改用能执行实际操作、断言结果、清理自己启动的资源并退出的检查。命令文本相同也会复跑，脚本或环境可能已经修复。

内置交付的恢复策略随运行冻结。系统工作流只读，参数来源是安装包的 `templates/workflows/commit-stages.json` 和 `diagnosis-stages.json`。修改随包定义影响新运行，不会改写已有快照。

- `check.parameters.empty_prd_attempts` 指定提前检查无产出的前几轮。默认值 1 表示仅首轮提前检查，0 表示关闭。满足条件时节点返回 `no_output`，默认连线回到 `implement`。
- `implement.parameters.recovery_instructions` 随修复请求交给实现代理。`verifier.parameters.stalled_after` 是进入停滞诊断的连续失败次数，默认 3，必须为正整数。
- 需要诊断时运行 `diagnosis` 子图。`diagnose.parameters.instructions` 指导只读监督器核对最近进展、当前阻塞和已尝试的修复，节点记录实际决定。执行端仍强制只读、认领检查和追加上限。详见[诊断节点参数](configurable-workflows.md#diagnosis-policy)。

诊断会报告失败类别 `failure_type`、修复目标 `target_node` 和是否有进展 `has_progress`。目标只决定先处理实现、检查、PRD 或验收证据中的哪一项，完整交付门禁仍会执行。工作树指纹包含 HEAD 和本地改动。只有指纹或失败阶段变化，且诊断确认有进展，才清零连续停滞次数。无法核实的变化不清零。旧版四字段回复最多授权一次追加，缺失记录、不可用的只读能力或未知动作不会授权进一步执行。

新策略只处理已认领的交付过程，不自动重排历史失败。发布后的冲突、变基和推送继续受 PR 监督图与提交校验保护。进程重启后仍按中断接续契约核实原节点，无法唯一确定执行现场时暂停。

主任务的修复调用在时间线上仍显示为 `fix`，与实施轮共用会话记录和超时续跑预算。执行器轮换会话 ID 后，下一轮读取最新记录。独立修复、审核和验证不覆盖这条记录。超时后仅在实际续传时发送简短指令。如果 CLI 在起跑前拒绝续传，新会话收到本轮完整请求。已起跑后失败则按原恢复流程处理。

只读诊断选择 `continue` 时可返回 `session_strategy`。选 `resume` 时，Runner 重新核对当前工作树中执行器、工单、未完成状态和超时预算。没有可用会话、选择 `fresh` 或旧诊断没有该字段时使用新会话。每次决定只授权一次执行，换执行器不重置诊断额度。修复请求附带基线、当前 HEAD、最多 12 个未提交改动路径及最近 4 轮的阶段和历史错误摘要，最新失败和诊断单独给出。PRD 从待办移入归档后，恢复提示词与新一轮基线读取归档文件。现场信息仅供复核，验收和发布门禁保持不变。

按默认配置，首次执行 PRD 时，如果 HEAD 仍是起点、工作树干净且重新读取的 Issue 仍开放，Runner 会在仓库验证和文档收尾前报告无提交，按原预算继续实现。已转人工、已关闭和无法确认远端状态时沿用原流程。缺少提交请求且 PRD 明确标记验证阻塞时，失败详情优先显示 PRD 中的阻塞和后续动作，保留提交协议错误。诊断员按原任务和验收标准寻找安全续跑路径。外部写入结果未知时先只读核对。缺少新的安全恢复路径时，说明停止原因和待确认的证据。

当同一执行器连续三轮实际复跑都只有超时失败，或均为相同非零退出（逐项比较退出码和完整标准输出、错误输出，仅忽略项目日志行首的墙钟时间），且干净的 Git 代码树、验收脚本目录、检查定义、各项状态和时限都相同，若还有普通重试预算，runner 会提前转入现有停滞诊断。第三次有机会正常通过。检查中断、混合失败、工作树有改动、禁用复跑缓存或缺少可靠指纹时，不沿用这段连续计数。外部服务可能稍后恢复，诊断可根据新证据批准一次追加尝试。超时不计作通过，不能绕过独立验证或发布条件。

追加尝试仍失败时，失败摘要按本次执行链合并后的记录计数，包含追加尝试。列表摘要先显示尚缺的交付物，再说明已完成部分和不确定条件；详情保留证据、负责人动作与最近技术错误。最终诊断使用追加尝试的失败阶段和脱敏摘要；缺少详情时标为待确认。先前诊断保留在原尝试中。各执行器的局部尝试编号仍可从 1 重新开始。

值守看板的「执行过程」按本次运行展示工作流节点与 AI 调用。工作流节点和 AI 调用按发生时间共用一条时间轴。能通过工作流运行和节点执行标识唯一匹配的调用与节点合并展示，浅色底条表示节点区间，彩色条表示调用耗时。点击节点或调用在时间线下方展开详情，再次点击收起。手动切换时保持当前行的位置；从节点链接进入时自动定位详情。节点和 AI 调用详情中的「查看节点」会打开该次执行的节点契约，关闭侧栏即可查看对应激活的回放。只有记录了运行、节点和执行标识时才显示该入口。「查看本次工作流」打开对应运行，调用详情保留日志入口。从详情进入后，返回时恢复原选择和滚动位置。从时间线进入工作流后，点击左上方「返回任务时间线」可重新打开原任务的执行过程。节点与调用行均按浏览器本地时区显示开始时刻，展开后可直接核对完整起止时间和耗时。运行中的节点每秒更新耗时条。未闭合的调用只有在唯一关联到当前正在执行的节点且开始时间相符时才跟随计时。历史调用、未知结束时间或待核对事件保留时间点。调用明细、用量和费用只统计 AI 调用。节点尝试按开始时间排列，待核对时间表示系统发现结果未知的时刻，不能据此计算进程退出时间。当前工作流进入待核对时，看板归入阻塞分组，显示「待核对」并停止计时。查看记录不会重试任务。

在时间线中点选一次 Agent 调用，可展开「实际输入 Prompt」「Agent 最终回复」「工具调用记录」和「工作流节点输入输出」。前 3 项首次展开时从本机读取用户消息、最终可见文本和工具名称及参数，不显示内部推理或工具返回的原始文件内容。节点字段来自本次激活的工作流快照，空对象不表示 Agent 没有收到任务。内置交付步骤在执行前保存工单、分支和可用的基线，结束后保存判定。提交子图另记恢复轮次、发布档位和失败分类。固定提交复验记录提交 SHA、检查范围和实际复跑的分项状态、退出码及耗时。超过 50 项时优先保留失败项并显示省略数量。命令报告的超时秒数与整项耗时分别记录。跳过复跑时记录原因。旧运行不会回填。Token 用量优先读取调用账本。已结束的 Kimi 调用若缺少用量，时间线和成本统计会按工作树、会话和调用时间汇总本机主 Agent 的逐轮用量，标注记录数，不写回账本。会话丢失、模型不一致或计数不完整时不补算。未单独上报的推理量不记为零。费用按本机当前单价估算，优先精确匹配，`kimi-code/k3.1-pro` 也可使用 `kimi-k3.1-pro` 的价格。

本机会话读取支持 Codex（按运行配置的 `codex-json-lines` 协议识别别名）、Kimi Code 和 Grok 已结束且记录了会话 ID 的调用。按仓库、工单、调用 ID 和运行时间定位，Grok 复用会话时还需核对提示词。会话已清理、格式变化或无法唯一匹配时，不猜测缺失内容。仅本机同源 Console 可读取；响应禁止缓存，原文不写入调用账本。Codex 会核对会话与回合的工作树、回合编号和完成事件，跳过启动环境、内部推理和工具输出。为支持多轮续跑，Codex 逐行扫描最多 64 MiB 的会话文件，单轮上限 16 MiB；其他格式单文件上限 16 MiB。输入和回复各最多显示 12 万字符，工具最多 300 次，每次参数最多 2000 字符。常见凭据会被遮盖，截图或转发前仍需检查业务敏感信息。


值守看板在失败行显示可识别的恢复原因与累计次数。在任务详情的历史运行记录或执行时间线的「执行过程」中查看验收命令和下一步，展开「原始诊断」可查原文。旧版追加失败记录可能只统计了最后一轮，且复用了旧证据，此时看板提示原因待确认，保留原文供查阅。

日志与尝试详情记录 `[kc-recovery-decision]`，交接保留原验证失败。诊断复用 `stall_supervisor.diagnosis_timeout_seconds` 与 inactivity 超时；不受活跃进程停滞检测开关控制，也不会终止进程。诊断批准继续或换候选时，交接保留失败分类和脱敏后的核实线索。换候选时从原 `max_recovery_attempts` 和节点设置的 `max_repairs` 中分别扣除此前尝试数，取较小的剩余额度；每个候选仍有一次首尝试和至多一次诊断批准的追加尝试，候选总数受 `max_agent_switches` 限制。该预算限定本次执行链，不声称跨重新认领持久化。

在把 Issue 标成 `agent/failed` 之前，runner 会按错误性质走一条分级阶梯，尽量自动恢复，而不是一遇错就失败：

1. **瞬时网络/参数错误就地重试（Level 1）**：socket 断开（如 `The socket connection was closed unexpectedly`）、连接重置、网关超时、5xx，以及 provider 返回的 `400 invalid params` / `InvalidParameter` / `BadRequest` / `input should be a valid dictionary` 等临时性参数错误，会用**同一个 agent**就地重试 `transient_retry_attempts` 次（间隔 `transient_retry_delay_seconds` 秒）。实现阶段与 Pre-PR Review 阶段共用这套重试，因此一次 review 抖动或临时参数解析失败不再直接判负。
2. **执行器超时续跑**：agent 子进程被墙钟或 inactivity timeout 杀掉，且 runner 收到了该 session id 时，默认在同一会话增加一个当前阶段时限的执行窗口。`timeout_resume_attempts` 限制同一 session 的额外超时续跑轮数；其他错误不消耗此预算。
3. **同 agent recovery**：验证失败、未产出 commit、其他可修复的请求级错误走既有的 recovery 循环——带着失败摘要重新调用同一个 agent 修复，最多 `max_recovery_attempts` 轮。超时续跑预算耗尽后，recovery 可继续，但会从新 session 开始。
4. **跨 agent fallback（Level 2）**：当某 agent **在执行器调用阶段发生故障并耗尽 recovery 预算**，或交付恢复诊断明确选择 **switch**，或命中**供应商容量限制**（429 usage limit、529 overloaded、`daily count exceeded` 这类每日额度——同一供应商重试也只会继续失败，所以**不做原地重试**，直接换人），runner 会切换到 `agent_fallback_order` 里的下一个 agent，在已落盘的进度上接力。判定读的是失败异常里的 stdout/stderr 文本，因此流式 agent（`stream-json` 协议，如 qoder）的失败原因必须能进到异常里：整条 assistant 文本消息之后只跟一个不带文本的 `error` result 时（qoder 额度耗尽就是这种形态），runner 会把最近一条 assistant 文本作为 `[agent error]` 行带出；result 事件标了 `is_error` 但进程以 0 退出时（codebuddy 撞 429 就是这种形态），runner 把这次调用按退出码 1 处理，否则失败会被当成成功（审查阶段表现为「reviewer returned no parseable verdict」并白白耗掉轮次）；同时流式调用的 stderr 始终被收集（只保留最后 200 行），随失败异常一起进入 Issue 失败评论，不再只剩 `The command streamed its details to the terminal.`。有 `display_sink` 时 stderr 仍只交给回调，没有时照旧回显到终端。切换次数受 `max_agent_switches` 封顶。配置中列出但本机未安装的 agent（命令不存在）会被自动跳过。

   分类时不会把子进程命令行或结构化流式输出中的 `[agent tool]` 工具调用当成失败原因；多行工具事件的每一行都会带上该标记，空行和命令中看似错误的文本也属于工具调用。路径中的 Issue 编号也不按 HTTP 状态码匹配。超时仍按超时处理，捕获到的真实供应商错误仍参与容量判断。
5. **不切换的情况**：安全违规（禁改路径、分支异常）等不可恢复错误换谁都失败，runner 直接停止、不浪费配额。依赖环境阻塞同理：失败能归因到 worktree 依赖准备记录里的缺失可执行文件（或验证命令以 127 / `command not found` 结束）时，缺的是**主机工具链**而不是某个 agent 的能力，runner 不换人，直接落 `agent/blocked`。

mcode 的 `mcode exec failed: ... 已达到 Token Plan 用量上限` 属于执行器真实额度错误；仅从本次调用捕获的错误输出识别，不扫描工具引用或 Issue 编号。它会立即跳过当前候选余下重试，沿现有候选顺序和切换预算继续；监督阶段若没有有效决定且已无候选，则立即结束本轮，并在摘要分别报告末位候选调用次数与候选链总调用次数。普通网络错误仍按原崩溃重试策略执行。

`agent_fallback_order` 默认包含 `["claude", "kimi", "codex"]`，主 agent 失败后会依次尝试链中的下一个可用 agent。未安装的 agent（命令不存在）会被自动跳过。将 `agent_fallback_order` 设为空列表即可关闭跨 agent fallback，回退到单 agent 行为。所有尝试（含跨 agent）都会汇总进失败评论的 **Attempt History** 表，表格包含 **Started (UTC)**（本轮开始时间）、**Agent**（执行 agent）、**Duration**（耗时）和 **Detail**（失败摘要）列；同时每轮 attempt 会实时写入本地 SQLite 运行历史库的 `attempt_records` 表，并更新 GitHub Issue 上一条带 `<!-- kc:attempt-history -->` marker 的增量评论。该实时评论按 `(repo_id, issue_number)` 从 SQLite 轨迹整表重渲染，因此跨 agent fallback 和重新 claim 都会**追加**到同一张表，不会把上一个 agent 的历史行覆盖掉；轨迹超过 50 行时只保留最近 50 行，并在表格上方注明 `Older attempts omitted`。

配置示例见上文 `[agent_runner.runner]`：`agent_fallback_order` / `max_agent_switches` / `transient_retry_attempts` / `transient_retry_delay_seconds` / `timeout_resume_attempts`。

阶梯的每一级都是**一次新的真实进程调用**，因此在 per-Issue 日志里各自留下一对 `[kc-invocation-start]` / `[kc-invocation-end]` 标记，并用 `retry_of=` + `retry_reason=`（`transient_failure` / `timeout_resume` / `executor_fallback` / `resume_not_started`）串成链；`executor=` 记的是**实际执行**的那个 agent，所以"到底回退到谁了"不必再从 Attempt History 表反推。字段读法见「Agent 调用记录与停滞诊断（Invocation Tracing）」。

### 并行处理 Issue（`kc daemon --concurrency`）

默认 `kc daemon` 每个仓库最多同时跑三个 Issue。机器空闲、队列较多时，可以提高**并行上限**，让同一仓库同时跑多个 Issue：

```bash
# 本次 daemon 每个仓库最多同时运行 3 个 Issue
kc daemon --concurrency 3
```

- **只有一个数字**：每个仓库只有一个生效并行上限，按优先级取第一个给出的值：`kc daemon run --concurrency` > Backlog 页面保存的并行上限 > 配置文件 `[agent_runner.runner].max_concurrent_issues` > `3`。页面设置覆盖配置文件，不再与之取较小值。旧配置项 `max_issues` 已退役：读到时只告警，不参与任何计算，`kc config migrate` 会删除它；daemon 也不再接受 `--max-issues`（传入即报用法错误并提示改用 `--concurrency`）。
- **执行期间持续补位**：daemon 不再等一轮里的 Issue 全部跑完才看队列。领到的 Issue 在后台线程里执行，主循环照常按轮询间隔运行：每次先清理已结束的任务，再按空位补领新的就绪 Issue。所以长任务执行期间新进入就绪队列的 Issue，会在出现空位后的下一次轮询被领取。对账、审议、PRD 返工、Backlog 推进等阶段在执行期间也照常运行；有 Issue 在执行时 daemon 不进入空闲退避，始终按基础间隔轮询。
- **空位怎么算**：本轮可新领取数 = `max(0, 上限 − max(本机在执行数, 仓库内 open agent/running 标签数))`，取两者较大值是因为本机刚提交的 Issue 可能还没带上 running 标签。计数查询最多取到上限 + 1，超出时日志标为「至少 上限 + 1」；计数失败按 fail-closed 处理，本次不领新 Issue，已在执行的不受影响。running / blocked 恢复及 `direct_pr_cleanup` 收尾不受这个上限压低，但同样占用本机执行名额。
- **资源准入**：daemon 可在处理前使用可选资源检查暂停新任务。检查拒绝时 Issue 保持排队，不创建 claim 或 worktree；已在执行的任务不受影响。
- **不重复执行**：daemon 维护一份"本机正在执行"的名单，就绪、返工、发布恢复、blocked 恢复、`direct_pr_cleanup` 各通道与崩溃对账都会跳过名单里的 Issue；同一个 Issue 只由一个线程推进。
- **日志**：每次轮询打印 `Parallel limit for '<repo>': limit=N source=<cli_override|policy|config> in_flight=M`，Issue 结束时打印 `Issue #N finished ... slot released`。
- **在哪里看实际生效的值**：daemon 每次轮询把它对每个仓库实际使用的上限、来源和本机在执行数写到单实例锁旁边（`~/.kedacode/daemon-locks/<repo_id>.parallel-limit.json`），退出时删除。以下入口都读它，因此包含只有 daemon 进程知道的 `--concurrency`：
  - `kc daemon status`：`parallel_limit` 列；`--json` 每行带 `parallel_limit`、`parallel_limit_source`（`cli_override` / `policy` / `config`）、`in_flight`。值为 `null` 表示本机没有存活的 daemon（或 daemon 还是升级前启动的旧进程）。
  - 管理终端 Backlog 控件：daemon 在跑时显示它实际在用的值，例如 `--concurrency 5` 启动、页面设置 4 时显示「并行上限 5（daemon 命令行 --concurrency；页面设置 4 未生效）」；daemon 没在跑时显示页面设置 / 配置文件解析出的值。
- **页面设置只对本机生效**：Backlog 页面保存的并行上限存在本机管理终端数据库（`~/.kedacode/console.db`），**不修改 `.kedacode.toml`**，其他电脑上的 daemon 读不到。要让所有电脑一致，改仓库的 `[agent_runner.runner].max_concurrent_issues` 并提交；但任一电脑上的页面设置仍会在那台电脑上覆盖它。
- **隔离**：每个 Issue 仍各自 worktree / 分支；共享仓库的 worktree 创建被串行化以避开 `.git` 竞争，真正耗时的 agent 执行阶段全程并行。
- **作用范围**：仅 `kc daemon`（含 `kc daemon run`）。多仓库（`--all`）时每个仓库各有自己的执行名单和并行上限，显式 `--concurrency` 统一覆盖各仓库。一次性 `kc run` 仍然等本次领到的 Issue 全部跑完才退出；`kc run` / `kc daemon` / `kc daemon` 的 `--max-issues` 表示本次最多处理几个，默认 `1`。
- **成本提醒**：`--concurrency N` 即 N 路 agent 同时烧 token，请按额度与机器资源设定。

> “本次优先某个 agent”无需新参数：`kc daemon --agent claude` 已把该 agent 放到 fallback 链首位（见上文 escalation ladder）。

#### 并行时查看每个 Issue 的日志

并行时多个 agent 的输出若都打到同一个终端会交错成乱码，因此 runner 会按 Issue 分流：

- **每 Issue 日志文件**（始终写）：`logs/agent-runner/issues/<repo_id>/issue-<N>-<时间戳>.log`，含该 Issue 的 agent 流式输出与处理日志，可在 detached / 托管模式下 `tail -f` 回看，互不交错。agent 流式输出的每行行首带 `[HH:MM:SS]` 时间戳，与心跳行的时间前缀对得上。
- **实时看板**（前台 TTY）：在交互终端直接 `kc daemon --concurrency 3` 时，会显示一个仿 `kc deliberate` 的多列实时面板，每个运行中的 Issue 一列；非 TTY（重定向、`kc registry start` 托管、CI）自动退化为按行加 `[issue #N ...]` 前缀的纯文本 + 上述日志文件。看板与纯文本视图收到的都是路由 sink 那份文本，因此每行顺序是 `[issue #N status=...] [HH:MM:SS] 原文`。
- **按 Issue 从第二终端 / Console 查看**：`kc logs --repo-id <repo> --issue <N> [--follow]` 或 Console 的 PRD 详情「实时输出」标签，都读取同一份 per-Issue 日志文件；单次 `kc run`（串行）也走同一路径，只是不显示多列看板。
- **归属靠字段而不是靠相邻文本**：每个 worker 线程各自绑定一份观测上下文（`contextvars`），因此并行时每条 `[kc-invocation-start]` / `[kc-invocation-end]` 都自带 `invocation=` / `run=` / `issue=`，即使日志被交错写入也能准确归属到具体 Issue 与具体那次调用。

### 进度落盘与跨 claim 续作（checkpoint）

体量较大的 PRD 往往无法在单次 claim 的 `max_recovery_attempts` 轮内完成。为避免每次 claim 都从零开始、永远收敛不了，runner 在一轮实现失败（耗尽重试、交付门禁仍未通过）时，会把 Agent 已经产出的在途改动提交成一个 **WIP checkpoint**：

- 提交信息形如 `[Agent][WIP] Issue #<N> checkpoint (delivery gates not yet satisfied; not for merge)`，使用 `git commit --no-verify`（在途工作可能还不过 lint），但仍执行 forbidden-path 安全校验，绝不提交 `.env` / `secrets/*` 等敏感文件。
- 复用已有提交前，runner 沿任务分支的第一父提交查找最近一次非合并提交。同步主线不会让 WIP 变成可交付的实现。即使验证命令总是成功，或选择了直发，WIP 也不会被作为完成品发布。后台轮询和手动恢复发布沿用同一判断。

下一次 claim（重新置为 `agent/ready` 后）会复用该分支：

- 分支仍停在 Issue 记录的初始 PRD 发布提交时，直接启动实现，省去开工前的仓库验证。
- 分支停在 WIP 时，下一名获准执行器会收到续作提示和已有的交班记录，保留前一轮的文件。
- 后续有实现提交时，按原有门禁判断能否复用。满足要求可恢复发布，检查失败则带着失败摘要和可用的验证输出继续修复。
- 无本地提交 → 全新实现。

因此对体量大的 Issue，反复 `agent/failed → agent/ready` 会让进度逐轮累积，而不是空转；合并时这些 WIP commit 可通过 squash 收敛为干净历史。

> **重跑时不要删除分支**：`git worktree remove` 只删工作树目录、保留 `issue-<N>` 分支上的 checkpoint，是安全的；但**不要删除 `issue-<N>` 分支本身**，否则已落盘的进度会丢失，Agent 又得从零开始。

### 何时适合重跑

- 临时网络故障或 API 限流导致 Agent 中断
- 本地环境问题（如 API Key 失效、worktree 权限错误）已修复
- 目标仓库的 pre-commit hook 等外部检查临时失败

> **不建议重跑的情况**：Issue 描述本身有误、Agent 逻辑已正确执行但业务结果不符合预期。这类情况应修改 Issue 内容或人工接管，而不是简单重跑。

### 操作步骤

1. **可选：清理旧的 worktree**

   如果上一次失败时 worktree 已创建但处于脏状态，建议先清理，避免残留文件影响重跑：

   ```bash
   # 删除对应 issue 的 worktree（将 <issue-number> 替换为实际编号）
   # 默认路径为 <repo>-worktrees/tasks/issue-<issue-number>
   git worktree remove <repo>-worktrees/tasks/issue-<issue-number>
   ```

2. **根据失败评论选择恢复命令**

   大多数失败需要回到 `agent/ready` 让 runner 重新认领并继续工作：

   ```bash
   gh issue edit <issue-number> --add-label agent/ready --remove-label agent/failed
   ```

   但如果 Agent 已经完成实现、验证通过，只是在最后的 workflow 标签切换（如 `running → supervising`）时因 GitHub API 临时抖动失败，评论会提示：

   > The agent finished its work, but the final workflow label transition failed.
   > You can retry the transition without re-running the agent:

   此时应直接执行评论中给出的命令，例如：

   ```bash
   gh issue edit <issue-number> --add-label agent/supervising --remove-label agent/failed
   ```

   这样可以避免 runner 从头重跑已经完成的实现流程；按评论中给出的目标标签完成状态切换即可。

   也可以在 GitHub 网页上手动编辑 Issue 标签，移除 `agent/failed` 并添加对应的目标标签。

3. **触发 runner 执行**

   标签改回 `agent/ready` 后，runner 会在下一次轮询时自动拾取：

   ```bash
   # 单次轮询（立即执行）
   kc run

   # 或等待 daemon 下次轮询
   ```

### 状态流转回顾

```
agent/ready  →  agent/running  →  agent/supervising  →  agent/automated-review-passed  →  关闭
      ↑              ↓                                    ↓
      └──────  agent/failed  ←───────────────────────────┘
              （人工修复后改回 ready）

agent/supervising ── supervisor repair/rebase（同一生命周期内执行）──→ agent/supervising

# recover 恢复路径（supervisor enabled）
agent/failed ── recover ──→ agent/supervising ── supervisor approve ──→ agent/automated-review-passed

# recover 恢复路径（supervisor disabled）
agent/failed ── recover ──→ agent/automated-review-passed

# forbidden path blocked 恢复路径
agent/running ── forbidden path 拦截 ──→ agent/blocked ── blocked-continue ──→ agent/running ── 继续执行 ──→ agent/supervising
```

## Forbidden Path 阻塞恢复

当 Agent 在 commit 阶段修改的路径匹配 `forbidden_path_patterns`，且没有匹配 `forbidden_path_exceptions` 时，runner 会将 Issue 标记为 `agent/blocked` 而不是 `agent/failed`。默认禁止模式 `.env.*` 会拦截 `.env.local` 等环境文件，同时默认例外 `.env.example` 与 `.env.*.example`，允许提交示例模板；如果某仓库不能信任这些示例文件，可在仓库配置中清空例外列表。

### 触发条件

- Agent 的变更中包含匹配 `forbidden_path_patterns`、且未匹配 `forbidden_path_exceptions` 的文件
- `validate_safe_changes()` 在 `commit_requested_changes()` 阶段拦截
- Issue 进入 `agent/blocked`，评论中包含被拦截的文件列表和恢复命令

### 恢复步骤

1. **查看 blocked 评论**

   在 Issue 评论中找到 `## Agent Runner Blocked`，确认被拦截的文件列表。

2. **在 worktree 中处理 forbidden 文件**

   进入对应 worktree，根据业务需求选择提交、修改或撤销这些文件：

   ```bash
   cd $(kc worktree path --branch issue-<number>)
   git status
   # 处理 forbidden 文件后确保 worktree 干净
   git add -A && git commit -m "resolve forbidden paths"
   ```

3. **运行 blocked-continue 继续执行**

   ```bash
   uv run kc blocked-continue --issue <number>
   ```

   CLI 会依次执行：
   - 校验 worktree 存在且分支正确
   - 校验 worktree 干净（无未提交变更）
   - 校验 pending diff 不再包含 forbidden paths
   - 写入 `blocked_resolution_requested` marker comment
   - 取得本机工单锁和工作树锁，通过认领评论仲裁。赢家把 `agent/blocked` 切换为 `agent/running`，启用协调时登记新租约并续租。
   - 认领成功后发送 continuation prompt，让 Agent 继续完成剩余任务。

### 竞争安全

手动续跑和后台轮询共用单工单执行入口。只有取得执行权后，Runner 才把“开始”和“已认领”关联到恢复工作流，供看板加载时间线。争锁失败的扫描跳过，不覆盖正在执行的会话。旧版本已经产生的空记录不会自动回填。

对账扫描跳过本机仍在使用的工作树。在写对账评论和更改标签前都会复查工单状态和最新认领。遇到新持有者或已续租的远端认领，停止回收。

`claim_blocked_issue` 成功后返回最新工单快照和认领凭据，直发阶段复用同一次认领。交接时注意以下两点。

- 新鲜快照是「无改动交接」的判定基线。巡查（patrol）类 Issue 本来就是带着 `agent/blocked` 进来的，若继续拿认领前的旧状态当基线，本轮重新被阻塞会被 `is_issue_newly_blocked` 判成「执行前就 blocked」而漏判，Issue 照旧落进 no-commit 失败流程。daemon 的 `blocked_resolution` 分支因此把认领后的快照交给后续执行（`kc blocked-continue` 入口拿的是同一个返回值）。
- GitHub 快照不包含 PRD 的阶段设置。接管时保留编排入口从 PRD 回填的 `lifecycle_overrides` 和 `lifecycle_preset_overrides`，显式指定的执行器仍按原有优先级选择。

### 与 run 兜底路径的关系

`kc run` 在消耗完 `agent/ready` 和 `agent/running` 配额后，也会扫描 `agent/blocked` Issue。对带有 `blocked_resolution_requested` marker 的 Issue，它会执行同样的 CAS 竞争认领。这意味着：

- 你可以只写 marker（通过脚本或评论），不运行 `blocked-continue`，由 daemon 自动认领
- 也可以运行 `blocked-continue` 立即触发 continuation

### 状态流转补充

```text
agent/running ── commit 时 forbidden path 拦截 ──→ agent/blocked
agent/blocked ── 人工处理 + blocked-continue ──→ agent/running ── 继续执行 ──→ agent/supervising
```

### 注意事项

- `blocked-continue` 用于处理完阻塞原因后在原工作树续跑。已完成实现、只需恢复发布的任务使用发布恢复流程。
- 继续执行后如果 Agent 再次触发 forbidden 拦截，会重新回到 `agent/blocked`
- 解除阻塞时，仲裁胜出的执行器先取得 PRD 执行锁，再切换到 `agent/running`。如果锁仍由其他会话持有，本次跳过，保留 `agent/blocked` 和已有解除请求。先检查原会话是否仍在工作，锁释放后可由下一轮继续。
- worktree 不干净时 `blocked-continue` 会失败，必须先提交或 stash 所有变更
- 被拦截的文件路径会写入 `blocked_resolution_requested` marker，供 continuation prompt 引用

## 发布失败恢复

当 Agent 已完成代码修改、生成本地 commit，并且 runner 已经走到发布阶段（push、PR 创建、label 更新等）后失败时，Issue 会被标记为 `agent/failed`。此时重新运行 Agent 是浪费且可能引入不必要代码变更的。

`kc recover --repo-id <仓库> --issue <编号>` 和 Console 的「恢复任务」按最新工单状态选择路径。在任务详情的「状态与操作」或仓库监控中可发起恢复。此操作可能启动执行器或写入 GitHub。

显式选择随包 `delivery` 流程后，若唯一在途节点是 `check`，开启崩溃对账的 daemon、定向运行和任务恢复入口会核对本机进程、可信认领中的运行编号、租约、工作树分支和提交。确认进程已退出、租约已过期且没有其他执行者时，按原恢复预算对账。重新排队后，旧检查记为失败并释放占用，Runner 从原工作树继续，按可用性复用会话，重新执行必要验证。不会将中断的检查记为通过。自定义图、发布结果不明、人工接管或认领变化时保留原运行。

- 执行中断时复用守护进程的认领对账。旧认领失效且现场可核实时重新排队，由 Runner 复用原工作树、可续传会话和验证检查点。未保存会话时可能重新执行部分步骤。没有在线 Runner 时排队后需要启动 Runner。
- 发布失败时沿用下述发布收尾流程。
- 最后一次尝试停在 PRD 交付检查且重试用尽时，失败摘要先显示尝试历史里的交付原因，再显示尝试次数。
- PR 发布后，同一次监督中的返修和复核沿用交接的 Issue 工作树。修复推进提交后，重新读取远端 PR 并核对本地分支和 HEAD。分支偏离时停止，不在工作树内嵌套建树。跨进程恢复时仍从仓库定位工作树。
- PR 监督中断时只重试原审核或修复节点，保留旧尝试及审核意见。旧版独立监督图和交付主图的监督子图都支持。必须确认原 PR、分支、提交、工作树和认领，受 `max_recovery_attempts` 限制。守护进程可自动接续明确因认领失效中断的监督，普通失败需显式操作。
- 内置 PR 监督等待 CI 时，如果同一提交已确认存在合并冲突、检查仍为 pending 且没有检查明细，下一次轮询会把原始检查状态交回监督节点。结束等待不代表 CI 通过，修复预算和人工接管限制仍生效。
- 监督运行已失败而 Issue 仍显示 `agent/supervising` 时，守护进程会核对原运行、唯一失败节点、认领、PR 和工作树。确认普通失败或失败节点已用完自动恢复预算后，状态更新为 `agent/failed`，不重新执行实现或发布。若执行结果未知、有效认领仍在、提交变化或工作树不干净，保留现场。核对失败原因后用 `kc recover --repo-id <仓库> --issue <编号>` 在剩余预算内接续原监督。显式恢复可通过相同机器编号确认本机进程已退出，跨机器仍须等租约失效。
- 独立 PR 监督（`publication_recovery`）在接续时再次退出，守护进程会在取得本机运行权后将遗留的运行节点标为「待核对」，保留结果未知的尝试。仅原修复节点可以在旧认领失效、PR 与本地分支及提交一致、工作树干净且重试预算充足时接续。若有本地修改，先核对并保留工作成果，守护进程不会清理工作树或重新发布 PR。监督恢复日志跟随原 Issue，可在任务详情或 `kc logs` 中查看。
- 已关闭或已移交审核的任务无需恢复。其他执行者仍持有任务、人工接管、活动工作流、外部写入结果未知或工作树不匹配时停止，先核对原运行。
- `kc handoff` 只记录交接指令，不负责恢复执行。

### 何时使用 recover

- Agent 已执行完毕，本地 commit 已存在
- 发布阶段因网络错误、GitHub CLI 认证过期或其他未被自动延期的 API 错误失败；明确的 GitHub API 限流会保留当前状态并由下一轮 daemon 重试
- 读取 GitHub 超时会保留为可延期故障；只有进程实际运行到配置的超时边界时，退出码 124 才按超时处理，快速返回 124 仍是普通失败
- Issue 失败 comment 中包含 `kc recover --issue <number>` 提示
- 该本地 commit 已经由正常 runner 路径完成过配置启用的 pre-PR review，失败点只在 push、PR 创建或 label/comment 更新等发布收尾阶段

### 不适用的情况

- Agent 未产生任何 commit
- 工作区有未提交变更
- 需要修改 Agent 已生成的代码
- 当前分支是 base branch
- forbidden path 在 commit 阶段拦截后，由人工整理并提交了 worktree，但这些提交还没有经过 pre-PR review

> **注意**：`kc labels sync` 只同步 GitHub labels，**不**校验发布环境。`kc run` 在领取 Issue 前会检查 `[agent_runner.git].remote` 是否存在。

### 与 pre-PR review 和 post-PR supervisor 的关系

进入发布恢复路径后只做发布收尾。推送前会校验工作区干净、分支归属正确，并确认相对本地远端跟踪分支
有独有提交（`git rev-list --count <remote>/<base>..HEAD` 大于零）。如果分支只落后于基线或无法确认提交数，
先检查基线引用和工单交付要求。已有可发布提交时，Runner 推送后创建或复用 Draft PR，更新 Issue 标签和评论。
推送与普通 Runner 共用严格恢复账本，结果不确定时先查询远端引用，确认目标提交尚未到达且可安全快进后才补发。
恢复路径沿用正常执行时已完成的 pre-PR review。

发布恢复会先读取 Issue，核对当前状态和直发条件。若此时读取失败，Runner 会在推送前报错，也不会创建 PR。请先恢复对 Issue 的读取权限或网络连接，再重试。

新建 Draft PR 时，Runner 复用正常发布路径的 `create_draft_pr`，保留契约锚点、验证清单和契约块。正文生成失败时按 `generated_content` 配置使用模板或备用正文。复用已有 PR 时不会改写其正文。

发布成功后的状态取决于发布方式（以下为默认标签）：

- **直发（DIRECT）**：跳过 post-PR supervisor，转入 `agent/automated-review-passed`，完成直发交接。
- **普通发布**：启用 `post_pr_supervisor.enabled` 时，先进入 `agent/supervising`，由 supervisor 审核通过后转入 `agent/automated-review-passed`。关闭该选项时直接转入 `agent/automated-review-passed`。

如果失败发生在 `Refusing to publish forbidden paths: ...` 这类 forbidden path 拦截处，并且人工已经确认这些文件可以提交、手动创建了本地 commit，应改走 `agent/running` 的本地 commit 复用路径，让 `kc run` 执行完整的 verification、pre-PR review、publish 和 post-PR supervisor：

```bash
# 1. 在对应 issue worktree 中确认已有本地 commit，且工作区干净
git status --short
git log -1 --oneline

# 2. 将 Issue 改回 running，让 run 通过本地 commit 恢复路径处理
gh issue edit <number> --add-label agent/running --remove-label agent/failed,agent/ready

# 3. 触发一次 runner 轮询；run 没有 --issue 参数，会扫描可处理的 Issues
uv run kc run
```

这条恢复路径要求 worktree 相对配置的 `{remote}/{base_branch}` 有本地 commit，且 `git status --short` 为空。若当前还有 `agent/ready` backlog，runner 会先消耗 ready 配额；必要时提高 `--max-issues`，或在没有 ready backlog 时执行。

### 使用方法

```bash
# 恢复 Issue #5 的发布
uv run kc recover --issue 5

# 如果当前分支名不包含 issue 编号，需要显式确认分支
uv run kc recover --issue 5 --branch feature-xyz

# 只读诊断 / 预览 / 按计划确认
uv run kc recover --repo-id demo --issue 41 --diagnose --json
uv run kc recover --repo-id demo --issue 41 --dry-run --json
uv run kc recover --repo-id demo --issue 41 --apply-plan <PLAN_ID> --json
uv run kc recover --repo-id demo --all-failed --dry-run --json
```

`--diagnose` 只读查询工作流、节点历史与可核对的远端事实。`--dry-run` 返回绑定运行版本、提交、工作树内容和节点输入指纹的计划标识；确认时 CLI 会重新读取计划，事实变化则以冲突退出。输出的 `owner` 表示当前建议动作的责任方：`runner` 表示已有入口可以接续，`human` 表示需要维护者核对或决定，`none` 表示无需后续操作。内置交付图中，只有唯一关联的 `commit-stages` 子流程且取证节点单独失败时，计划才会显示 `resume_evidence`；它会核对已通过检查所记录的工作树摘要和当前提交。批量确认只接受 `safe: true` 的本地复查项。单项预览若显示 `queue_review: true`，确认后还会将匹配原草稿的任务切到 ready，允许 Runner 重新认领后沿原图送审，后续独立验证可能调用模型。两种影响绑定不同的计划标识，不可混用。没有草稿时只做本地复查。即使原实现修复次数已用完，也可复查本地材料，不能增加修复额度。环境问题、检查失败和独立验证中断的建议可能为 `repair_environment`、`resume_check` 或 `resume_verifier`，这些建议本身不授权重跑。恢复执行权后，原取证节点会按执行 ID、工作树、配置和证据内容复核本地回执，匹配才复用。该回执不代替独立验证。提交或工作树内容变化会使旧检查与旧计划失效。

监督计划会显示已用、上限和剩余额度。已发布的监督任务同时核对远端修复记录与本地激活，取较大值以免重复扣减。远端版本或额度不明时停止接续。额度耗尽时动作是 `request_human`，确认入口在派发前拒绝计划，不会再调用监督或修复执行器。其他恢复仍经过原有认领、持锁、预算和外部操作检查。无法唯一定位、存在待对账操作或不支持通用接续的失败会要求人工处理。批量执行时，保存预览 JSON 中的 `selection` 数组为 UTF-8 文件。可以删除不需要的项，每项只保留原始的 `repo_id`、`issue_number`、`plan_id`。旧记录缺少步骤契约时会从可选项中排除。

```sh
kc recover --repo-id demo --all-failed --safe-only --apply-plan selection.json --json
```

每项单独取得 Issue 和工作树锁，复查认领、草稿、版本和证据。遇到丢失回执的评论，仅按原标记核对可信评论，无法唯一确认时停止该项。没有远端认领、续租或交付写入。已完成的相同计划读取本地回执。预览退出 10，确认成功退出 0，格式错误退出 2，未授权退出 4，冲突退出 5。部分失败时查看 `receipts` 中每项的退出码和诊断。

### 分支安全与 Issue number 边界

`kc recover` 默认要求当前分支名把 Issue number 当作**完整 token 或路径 segment** 包含在内。以下分支在恢复 Issue #42 时会被**拒绝**：

- `issue-421`（42 不是完整 segment）
- `feature/issue-420`（420 ≠ 42）
- `task-142`（142 ≠ 42）

以下分支会被**接受**：

- `issue-42`
- `feature/issue-42`
- `task-42`
- `issue_42`

如果当前分支确实不匹配但你想强制恢复，使用 `--branch` 显式确认：

```bash
uv run kc recover --issue 42 --branch issue-421
```

此时 runner 会精确比较当前分支与 `--branch` 参数，完全相等才放行。

### 恢复流程

1. 解析已存在的 issue worktree 路径
2. 校验工作区干净（无未提交变更）
3. 校验分支安全（非 base branch、分支名精确引用 issue 编号或显式 `--branch` 确认）
4. 校验配置的 remote 存在
5. 通过严格恢复账本 Push 当前分支到配置 remote；未知结果先查询远端 ref，不能安全确认或补发时停止并交由人工处理
6. 检查是否已有 open PR，有则复用，无则创建 draft PR（正文复用正常发布路径生成；见上文）
7. 发布成功 comment，记录分支、HEAD SHA、PR URL 和是否复用已有 PR
8. 更新 Issue labels：
   - `post_pr_supervisor.enabled = true`：移除 `agent/failed` / `agent/running` / `agent/ready` / `agent/automated-review-passed`，添加 `agent/supervising`，然后运行 supervisor
   - `post_pr_supervisor.enabled = false`：移除 `agent/failed` / `agent/running` / `agent/ready`，添加 `agent/automated-review-passed`

### 安全边界

`kc recover` **不会**执行以下操作：

- 运行 implementation Agent 命令或 recovery prompt（新建 PR 时的正文**内容生成**是独立于实现阶段的一次 LLM 调用，不属于此列）
- 执行 `git add` 或 `git commit`
- 创建新的 worktree
- 合并分支或删除分支
- 推送到非配置 remote

当 `post_pr_supervisor.enabled = true` 时，`kc recover` 会复用现有 supervisor repair loop，但 supervisor 本身仍然是只读审阅；需要代码修改时由现有 repair/rebase commit proxy 处理，不会由 supervisor 直接提交文件。

### 手动恢复回退

当无法使用 `kc recover` 命令、需要人工兜底时，可手动执行以下命令完成恢复。

**如果 `post_pr_supervisor.enabled = true`：**

```bash
# 1. 进入 issue worktree
cd <repo>-worktrees/tasks/issue-<number>

# 2. 确认当前分支和 commit
git branch --show-current
git log -1 --oneline

# 3. 推送分支到 remote
git push -u origin <branch>

# 4. 创建 draft PR（如果不存在）
gh pr create --draft --base main --title "[Agent] Issue #<number>" --body "Closes #<number>"

# 5. 更新 Issue labels 到 supervising（等待 supervisor 审批后再进入 review）
gh issue edit <number> --add-label agent/supervising --remove-label agent/failed,agent/running,agent/ready

# 6. 添加 comment 记录恢复结果
gh issue comment <number> --body "## Agent Runner Publish Recovered

- Branch: \`<branch>\`
- HEAD SHA: \`<sha>\`
- Draft PR: <pr-url>"
```

**如果 `post_pr_supervisor.enabled = false`（直接 review fallback）：**

```bash
# ...步骤 1-4 同上...

# 5. 更新 Issue labels 直接到 review
gh issue edit <number> --add-label agent/automated-review-passed --remove-label agent/failed,agent/running,agent/ready
```

## 多机部署与操作指南

`kc` 支持在单台或多台电脑上运行。以下介绍两种典型部署方式：

### 角色分工

| 电脑 | 角色 | 做什么 |
|------|------|--------|
| **A 电脑** | 任务管理端 | 写 PRD → 创建 GitHub Issue → 查看 AI 生成的 PR |
| **B 电脑** | Agent 执行端 | 常驻运行 `kc daemon`，轮询 Issue、执行 AI、提交代码 |
| **同一台电脑** | 混合 | A 和 B 的操作都在这台机器上执行 |

### A 电脑操作（任务管理端）

#### 1. 环境准备

```bash
# 克隆目标仓库和 keda CLI 项目
git clone <target-repo-url>
git clone <keda-repo-url> /path/to/keda
cd /path/to/keda

# 安装依赖
just sync

# 确保 GitHub CLI 已登录
gh auth login
```

#### 2. 初始化 Labels（只需一次）

```bash
cd /path/to/target-repo
uv run --project /path/to/keda kc init
uv run --project /path/to/keda kc labels sync
```

> `target-repo` 是你要 AI 改代码的目标仓库（不是 keda 本身）。如果已经安装了 `kc` 脚本，也可以在目标仓库中直接运行 `kc init` 和 `kc labels sync`。

#### 3. 写 PRD 并创建 Issue

```bash
# 写 PRD 文件，例如 tasks/pending/feature-login.md
# 然后创建 GitHub Issue
cd /path/to/target-repo
uv run --project /path/to/keda kc issue create tasks/pending/feature-login.md \
  --type feature \
  --agent codex \
  --ready
```

> `--agent` 可选任一已注册 agent（内置 `codex` / `claude` / `kimi` / `pi` / `codebuddy` / `qoder` / `opencode` / `mcode` / `dsh`）以及 `auto` / `none`。`auto` 按 Issue label 自动路由，`none` 不添加 agent 路由 label。推荐在交给 runner 前保持默认 PRD 发布并加 `--ready`，确保 runner 的 base branch 能读取到已回写 Issue URL 的 canonical PRD。

#### PRD 发布边界（`--publish-prd` / `--no-publish-prd`）

`kc issue create` 默认发布 PRD（`--publish-prd` 默认开启）。传入 `--no-publish-prd` 时只创建 Issue 并本地回写 PRD，不执行 `git add`、`git commit` 或 `git push`，转而通过交互式 prompt 询问是否发布。

升级后，未配置发布策略的 GitHub 仓库默认使用任务分支。CLI、Backlog 入队和自动推进遵循同一配置。若团队依赖直接推送，在允许直推的仓库的 `.kedacode.toml` 中设置：

```toml
[agent_runner.prd]
publish_strategy = "base_branch"
```

`base_branch` 沿用原有 PRD 单文件提交、分支与暂存区检查。显式 `--publish-to-issue-branch` 覆盖仓库配置。默认的 `issue_branch` 策略不会向主分支推送，也不会在失败后改为直推。非 GitHub 远端无法生成 GitHub 固定链接，请显式选择其支持的发布方式。

1. 用 `kc issue create tasks/pending/example.md --include docs/prototypes/example` 发布并入队。可重复指定 `--include`。选定材料在隔离工作树内相对共同祖先合并。修改已有需求无需先提交到主分支。出现冲突时保留原稿与远端，处理提示中的文件后重试。
2. 只共享时添加 `--no-ready`。另一台设备可在仓库监控同步后打开「已发布 PRD」，或从 Issue 的固定链接查看需求、附件和提交差异。在原设备对同一路径明确使用 `--ready` 可继续入队。后续本地编辑不会自动替换发布版本。
3. 创建请求发送前，本机 Git 元数据目录保存发布凭据。断网后在原仓库重新执行同一命令。已有唯一关联时复用 Issue；结果仍不确定时停止创建，先核对远端和原始材料。不要用 `--force` 重建。推送、固定提交链接与 Issue 回读均成功后才允许入队。
4. 发布成功后尝试刷新本机单条快照，实际入队时通知本机 daemon。其他设备仍按各自的远端同步周期更新。首次执行逐项核对固定提交中的 PRD 和配套材料。发布凭据损坏、固定提交不可读或材料不符时停止，保留现场。
5. 合并后 Backlog 根据关联工单和 PR 状态停止重复派工，不清理用户文件。用 `git diff HEAD -- tasks/pending/example.md` 查看已跟踪草稿，另用 `git status --short` 查找新增文件，核对归档后自行决定后续修订。

中断后复用原工作树时，Runner 会核对工作树和 Git 元数据里的任务 URL 与分支。只有同一任务在发布后留下了对应的验证计划，才允许继续使用已修改的待办 PRD 或同名归档。两处只能保留一份，标题和 Issue 链接须与发布版一致，正文发生变化还须追加完整的 Change Log。固定提交必须仍在当前历史中，附件默认按原版核对。若当前分支沿第一父提交可追溯到发布版本，允许复用同一 Issue 的 Runner WIP 检查点中已提交的修改。发布时已有验证计划的，检查点必须更新该计划。对于声明为 stack 的依赖，也可核对双亲合并的第二父提交与同仓上游本地任务分支尖端，变化的附件须逐一与该上游版本一致，且验证计划须为发布后新增。对于 via-main 依赖，若验证计划为发布后新增，发布点之后的首个提交须直接合入已在配置的远端主线跟踪引用中的提交。Runner 用 Git merge-tree 重算双亲的无冲突合并，变化附件须与重算结果一致，后续提交可补充验证计划。此核对只解释附件来源，上游是否完成仍由依赖门禁判断。未提交的附件差异、缺失文件或归属不明的提交仍暂停核对。核对失败时保留本地修改，不要为了重试直接重置工作树。通过这一步只代表可以续跑，后续验证和验收照常执行。

Runner 识别到已发布 marker 后，会先验证 PRD 锚点；锚点缺失、指向仓库外或不是 Markdown 文件时会阻断该 Issue，不会静默跳过 PRD 覆盖并继续使用默认执行器。

若创建 Issue 后 PRD 回写、分支推送或元数据更新失败，错误会报告 Issue 当前状态与恢复命令。用 `kc issue create <prd-path> --recover-issue <N>` 可以复用原 Issue；命令校验仓库、Issue 编号和 PRD 路径，不会新建重复 Issue。相同 PRD 内容可重复恢复，若远端 `issue-<N>` 分支已有不同内容则拒绝覆盖。任务分支发布会把 ready 意图保存在 Issue 正文 marker 中；失败时打印的恢复命令也会带上原请求对应的 `--ready` 或 `--no-ready`。手动恢复没有该 marker 的旧 Issue 时，应显式传入期望的 ready 选项。

```bash
# base branch 受保护时，在任务分支发布并按默认请求加入 ready 队列
kc issue create tasks/pending/example.md --publish-to-issue-branch \
  --include docs/prototypes/example --include docs/prototypes/assets/prototype-hub.js

# Issue 已创建但 PRD 未发布时，恢复同一 Issue
kc issue create tasks/pending/example.md --recover-issue 42 \
  --include docs/prototypes/example --include docs/prototypes/assets/prototype-hub.js
```

如果 PRD 发布阶段的 Git 命令失败，例如 `git commit` 被 pre-commit hook 拦截或 base branch 保护拒绝 push，`kc issue create` 会说明已创建 Issue 的状态，并给出包含原 Issue 编号的 `--recover-issue` 命令；终端和日志也会展示失败命令、退出码以及捕获到的 stdout/stderr，便于直接看到 hook 或 Git 返回的原始错误。

已有发布分支时，Runner 优先接续该任务分支。无发布分支时，新建 issue worktree 默认会同步 base branch 的远程 tracking ref 作为起点，使新分支基于最新远程提交，而非可能过期的本地 base branch。复用已存在的 worktree 时，runner 会在 agent 执行前自动将当前 worktree 分支与配置的远程同名分支做安全对齐：仅当 worktree 干净且本地分支是远程分支的祖先时执行 fast-forward；本地已有未发布 commit 时保留本地状态；worktree 脏或分支已分叉时显式失败，要求人工处理，而不是自动 rebase、merge 或 reset。

#### 4. 查看结果

等待 B 电脑执行完毕后，去 GitHub 上 Review AI 生成的 Draft PR。

### B 电脑操作（Agent 执行端）

#### 1. 环境准备

```bash
# 克隆目标仓库（AI 要修改的代码仓库）
git clone <target-repo-url>
cd target-repo

# 安装 keda 项目依赖（需要 kc CLI）
git clone <keda-repo-url> ~/keda
cd ~/keda && just sync
```

#### 2. 安装 AI Agent CLI

根据你想用的 Agent，安装对应工具：

**用 Codex（OpenAI）：**

```bash
# 安装 Codex CLI
npm install -g @openai/codex

# 配置 API Key
export OPENAI_API_KEY="sk-your-openai-key"
```

**用 Claude Code（Anthropic）：**

```bash
# 安装 Claude Code
npm install -g @anthropic-ai/claude-code

# 配置 API Key
export ANTHROPIC_API_KEY="sk-ant-your-anthropic-key"
```

**用 Kimi：**

```bash
# 安装并配置本地 kimi CLI，确保 runner 可以直接执行 kimi
kimi --help
```

> 也可以把 API Key 写到 `.env` 文件里，kc 会自动加载。
> `kc` 以无人值守方式调用 Claude Code，会使用 `--dangerously-skip-permissions` 跳过文件编辑权限确认，并启用 verbose `stream-json`。runner 会过滤原始 JSON，只显示工具调用摘要、assistant 文本和最终错误。提示词经 stdin 投递而不是放在命令行尾部：实现阶段的提示词（内联 PRD + Issue 正文）可能超过 3 万字符，超出 Windows 命令行 32,767 字符上限（WinError 206）。

#### 3. 单次执行（测试用）

```bash
cd /path/to/target-repo

# Dry run 预览（不实际执行）
uv run --project ~/keda kc run --dry-run

# 真正执行一次（当前仓库）
uv run --project ~/keda kc run --agent codex
```

#### 4. Daemon 常驻模式（生产用）

```bash
cd /path/to/target-repo

# 每 120 秒轮询一次（当前仓库）
uv run --project ~/keda kc daemon --agent auto
```

> 建议用 `tmux`、`screen` 或 `systemd` 保持后台运行。

**用 tmux 保持后台：**

```bash
tmux new -s kc-daemon
cd /path/to/target-repo && uv run --project ~/keda kc daemon
# 按 Ctrl+B 再按 D  detach
```

#### 5. Review Daemon（可选）

如果你希望 PR 创建后持续自动检查并维护 PR 状态：

```bash
cd /path/to/target-repo

# 每 120 秒检查一次 supervising/review Issues
uv run --project ~/keda kc daemon
```

### 同一台电脑运行

如果 A、B 是同一台电脑，直接合并操作：

```bash
# 1. 准备环境
git clone <keda-repo-url>
cd keda && just sync
gh auth login

# 2. 安装 AI Agent（codex 或 claude）
npm install -g @openai/codex
export OPENAI_API_KEY="sk-xxx"

# 3. 在目标仓库初始化并同步 labels（首次）
cd /path/to/target-repo
uv run --project /path/to/keda kc init
uv run --project /path/to/keda kc labels sync

# 4. 创建 Issue
uv run --project /path/to/keda kc issue create tasks/pending/xxx.md --agent codex --ready

# 5. 启动 daemon 自动执行
uv run --project /path/to/keda kc daemon
```

### 运行前检查清单

| 检查项 | 命令 |
|--------|------|
| GitHub CLI 已登录？ | `gh auth status` |
| `codex` 可用？ | `codex --version` |
| `claude` 可用？ | `claude --version` |
| `kimi` 可用？ | `kimi --help` |
| API Key 已设置？ | `echo $OPENAI_API_KEY` / `echo $ANTHROPIC_API_KEY` |
| 目标仓库路径正确？ | `ls /path/to/target-repo/.git` |

> **自动认证检测**：执行 `kc labels sync`、`kc issue create`、`kc run`、`kc daemon`、`kc daemon`、`kc daemon` 等需要 GitHub API 的命令前，`kc` 会自动检测 `gh` 认证状态。如果认证失效，会提示运行 `gh auth login -h github.com` 并以退出码 1 退出，避免暴露原始异常。
>
> 在 CI 或脚本环境中，可设置环境变量跳过该检查：
> ```bash
> KEDACODE_SKIP_GH_AUTH_CHECK=1 kc labels sync
> ```

## 配置

Agent Runner 的默认配置来自 keda 的 `config.toml`，目标仓库细节优先来自目标仓库 `.kedacode.toml`。两者使用相同的 `[agent_runner.*]` section shape；通常把通用默认值放在 `config.toml`，把仓库特定的 `git`、`runner`、`labels` 等覆盖项放在 `.kedacode.toml`。

```toml
[agent_runner.labels]
ready = "agent/ready"
running = "agent/running"
supervising = "agent/supervising"
review = "agent/automated-review-passed"
# human_review = "human/awaiting-review"  # 人工待办辅助标签
failed = "agent/failed"
blocked = "agent/blocked"
codex = "agent/codex"
claude = "agent/claude"
kimi = "agent/kimi"
direct_pr = "direct-pr"     # 跟着 Issue 走的直发档位声明；改名后 kc labels sync 会创建同名标签
auto_merge = "auto-merge"   # 单 Issue 自动合并授权；无须 PRD，不绕过正常门禁
prd_auto_merge = "prd-auto-merge" # 单 PRD 显式自动合并授权；改名后 kc labels sync 会创建同名标签

[agent_runner.git]
remote = "origin"
base_branch = "main"

[agent_runner.worktree]
create_command = "kc worktree create --branch issue-{issue_number} --base-branch {base_branch}"
reuse_command = "kc worktree path --branch issue-{issue_number}"
path_command = "kc worktree path --branch issue-{issue_number}"
provision_database = true

[agent_runner.runner]
default_agent = "auto"
max_recovery_attempts = 5
recovery_retry_delay_seconds = 30
verification_commands = [
  "git diff --check",
  "just test",
  "uv run mkdocs build --strict",
]

[agent_runner.safety]
# 默认开启全仓自动合并；需通过 Autopilot 与合并队列门禁。
auto_merge = true
forbidden_path_patterns = [
  ".env",
  ".env.*",
  "secrets/*",
  "docker-compose.prod.yml",
]
forbidden_path_exceptions = [
  ".env.example",
  ".env.*.example",
]

[agent_runner.prompts]
default_phase = "execution"

[agent_runner.prompts.phases]
execution = [
  "Complete GitHub Issue #{issue_number}: {issue_title}",
  "",
  "Issue URL: {issue_url}",
  "Worktree: {worktree_path}",
  "{prd_line}",
  "",
  "Issue body:",
  "{issue_body}",
  "",
  "PRD map check (before coding):",
  "- The PRD predates this run; verify the file paths, symbols, and config keys it references still exist in the current worktree.",
  "- When a referenced path or interface has changed, follow the current code and adapt the plan; do not recreate structures the PRD describes that no longer exist.",
  "- When the PRD plans work that is not built yet (e.g. a file it asks you to create), implement it as specified.",
  "- In your final summary, include one line starting with `PRD map check:` listing stale references and how you adapted; write `PRD map check: none` when nothing is stale (an Issue without a PRD is trivially none).",
  "",
  "Execution rules:",
  "- Read AGENTS.md and follow repository instructions.",
  "- Only modify files inside the current worktree.",
  "- Do not merge main, delete branches, push, or create PRs; the runner handles publishing.",
  "- Do not run `git add` or `git commit`; the runner exposes a restricted commit proxy.",
  "- After finishing your changes, request a commit by writing `.agent-runner/commit-request.json` as JSON with `commit_message`.",
  "- Do not touch production systems or real business data.",
  "- Implement the requested task with focused tests and docs updates.",
  "- Finish with a concise summary, tests run, and remaining risk.",
]

[agent_runner.pre_pr_review]
enabled = true
review_agent = "auto"
repair_agent = "self"
allow_same_agent = true
max_attempts = 2
timeout_seconds = 1800
commit_request_reminder_attempts = 1

[agent_runner.post_pr_supervisor]
enabled = true
supervisor_agent = "auto"
repair_agent = "self"
max_repair_attempts = 2
max_agent_crash_retries = 5
crash_retry_initial_backoff_seconds = 30
crash_retry_max_backoff_seconds = 600

[agent_runner.daemon]
# 主 daemon 推进 Autopilot 合并队列的间隔（秒）
review_interval_seconds = 120
run_interval_seconds = 120
# 每轮开头是否对账崩溃遗留的 agent/running 僵尸 attempt（续传 / 重新入队 / 判失败三出口留痕）。
# 保守判定:仅当 claim 属于本机、且记录的 PID 已死或 claim 已老化时才处置；旧 claim 按主机名识别。默认开。
reconcile_stale_attempts = true
# claim 老化阈值(秒):claim 含 started_at 且距 now 超过此值,即便 PID 仍活也视为 stale
reclaim_ttl_seconds = 18000
presence_enabled = false          # 关闭本仓库机器状态 Issue 的创建与更新
lease_ttl_seconds = 1200          # 新认领租约时长，最小 120 秒
```

硬中断(SIGKILL / 崩溃 / 关机)不会把 Issue 从 `agent/running` 退回,而 daemon 只认领 `agent/ready`。开启 `reconcile_stale_attempts` 后,daemon 每轮开头对本机已死 attempt 沿用既有续传 / 重跑 / 判失败三出口；对带租约且已过期的远端认领则记录 `remote_lease_expired`，不读取另一台机器的 worktree 或 session，从远端分支已推送状态重新入队。没有租约的旧远端认领保持原状。关闭该开关会关闭整轮崩溃对账。判定细节、幂等机制与配置优先级见前面「崩溃对账与 Agent 会话续传」及「多机器可见性与认领租约」两节。

配置优先级：目标仓库 `.kedacode.toml` 覆盖项 > 环境变量 > `config.toml` 全局默认值 > 代码默认值。目标仓库覆盖项只影响对应 repository context，不会改变 keda 全局设置。

Prompt 模板支持以下变量占位符：

| 变量 | 说明 |
|---|---|
| `{issue_number}` | GitHub Issue 编号 |
| `{issue_title}` | GitHub Issue 标题 |
| `{issue_url}` | GitHub Issue URL |
| `{worktree_path}` | 当前 worktree 的绝对路径 |
| `{issue_body}` | Issue 完整正文 |
| `{prd_line}` | 自动生成的 PRD 引用行（有 PRD 时提示读取，无 PRD 时给出通用建议） |
| `{dependency_context_block}` | worktree 前端依赖准备的可恢复诊断（缺失工具、选择依据、尝试过的命令与失败原因）及处置规则；未准备或没有缺口时为空串 |

### PRD map check（执行开工前的 PRD 引用核验）

PRD 写下的时刻和执行它的时刻之间仓库还在变，PRD 点名的路径、符号、配置键可能已经失效。默认 `execution` 模板因此在 `Issue body:` 段之后、`Execution rules:` 段之前内置一段固定规则文本 `PRD map check (before coding):`（它不对应任何占位符，随默认模板分发）。

规则要求执行 agent 在动代码之前：

- 核验 PRD 引用的文件路径、符号、配置键是否仍存在于当前 worktree；
- 引用已变更时**以当前代码为准**调整路线，不重建 PRD 里已不存在的旧结构；
- PRD 计划新建、当前尚不存在的东西（例如它要求你新建的文件）**按计划实施**，不要误判为过期引用而跳过。

收尾声明：执行 agent 的最后总结里带一行以 `PRD map check:` 开头的结论，列出过期引用与适配方式；没有任何过期引用时写 `PRD map check: none`（未关联 PRD 的 Issue 同样写 `none`）。

这是**增益指令，不是门禁**：agent 未执行或核验不出结论时，不阻塞交付、不报错、不回滚，执行结果与现状一致——唯一的差别是总结里少一行声明。回退方式是把默认模板里这段规则删除；在本地配置里覆盖过 `[agent_runner.prompts.phases].execution` 的仓库完全不受影响（模板是仓库自有资产）。

## Generated Content 配置

`[agent_runner.generated_content]` 是面向人类阅读的 GitHub Issue 和 PR 内容生成配置。它与 `[agent_runner.prompts]`（实现 Agent 的任务提示词）是独立入口，不要新增 `[agent_runner.content_generation]`。

### 生成模式与回退

- `mode = "agent"`（**默认**）：用 `.format()` 渲染配置的 `prompt`，调用本地只读 agent，解析输出。
  `kc issue create`（从 PRD）、`kc issue create --from-prompt`（无 PRD）、开 Draft PR、rework-prd
  是否调用 agent 由各 target 的 `enabled` 配置决定；当前仓库 `config.toml` 显式启用了 Draft PR 生成。
  这些内容生成调用有独立的墙钟上限：Issue / PRD 生成默认 600 秒，Draft PR 默认 1200 秒。
- `mode = "template"`（**已废弃**）：跳过 agent，直接用 `.format()` 渲染 `title_template` 和
  `body_template`。仍被接受，但将在后续版本移除；模板的长期用途是下面的失败兜底。
  仓库 `.kedacode.toml` 里钉成 `mode = "template"` 的 target，加载配置时会记一条弃用警告（同一进程里
  每份配置只提示一次）；如果它是旧版 `kc init` 留下的，用 `kc config migrate` 清理
  （见「仓库本地配置」下的迁移小节）。

`output` 必须与提示词要求的回复格式一致，并且**按 target 区分**，不是全局默认：

| target | 默认 `mode` | 默认 `output` | 提示词要求的回复 |
|---|---|---|---|
| `issue_from_prd` | `agent` | `json` | 带 `title` / `body` 的 JSON |
| `issue_from_prompt` | `agent` | `json` | 带 `title` / `body` 的 JSON；产物**不含** `- PRD path:` 锚点，提示词与回退模板都不能写出它 |
| `draft_pr` | `agent` | `markdown` | 首个非空行是简短英文 PR 标题，后续正文包含 Summary / Validation / Risk / Reviewer Notes |
| `prd_from_issue` | `agent` | `markdown` | 完整 PRD Markdown（不读取 `output`） |

错配不会报错（例如给 `issue_from_prd` 配 `markdown`，JSON 原文会被当成标题和正文）；JSON 解析失败时
日志里会有一条 `Agent output is not a JSON object` 警告。

Draft PR 文案生成使用 Agent 的禁工具 `judge` profile，在临时空目录中运行。Runner 会先把 Issue、
提交信息、diff 摘要和仓库模板放进提示词，再由 Runner 创建 PR 并记录发布操作标记。
仅启动声明 `read_only_enforced = true` 的 `judge` profile（内置支持 Pi）。其他 Agent（包括 CodeBuddy）
或文案生成失败时，使用配置的模板或确定性正文回退。

`draft_pr` 的 Markdown 正文接受 `close`、`fix`、`resolve` 的常见时态形式，匹配时忽略大小写；围栏代码块中的示例不算关闭引用。Agent 正文非空但漏写关闭锚点时，runner 保留原正文并在顶部补上规范 `Closes #N`。若原文只有小写 `fixes #N` 等旧式变体，runner 同样保留该文本并补上规范锚点。

执行与修复 Agent 收尾时会收到写入 `.kedacode/draft-pr-summary.md` 的提示，格式为首行 `# <English PR title>`，并包含 Summary、Validation、Risk 与 Reviewer Notes。runner 在 worktree 创建时通过 Git 的 `info/exclude` 忽略该路径；发布阶段优先读取摘要，跳过额外内容生成调用。文件缺失或为空时仍按仓库配置运行原生成回退链路；工作流 `runner.publish_pr` 始终不传入内容生成器，只消费上游 `pr_content`、摘要文件或既有确定性回退正文。

无 PRD 的普通 Issue 在实现与修复提示中都会收到轻量 `kc browser` 冒烟引导：仅当改动涉及路由、鉴权或页面行为、仓库未配置浏览器 E2E 验证且浏览器入口可用时，才从真实页面入口做冒烟；这只是提示，不新增独立验收门禁。

Markdown 解析仍会剥离常见对话式开场白和包住整份正文的外层围栏。首个非空标题行或 `**Title:** ...` 标注可作为 PR 标题；无标记的首行也会保留在正文中，避免误删正文段落。没有可用标题时使用 `[Agent] {issue_title}` 回退标题。

这套剥离只作用于**生成时刻**：`create_draft_pr` 先按分支查 open PR，命中就带着既有 URL 直接返回，
不再跑一遍生成，所以后续修好的生成器不会追溯改写已发布 PR 的标题与正文（Issue #326 巡查到的
PR #328：生成器在 `d744e6f7` 修好，PR 标题仍是第一段散文）。runner 侧改写既有 PR 正文的只有
验证门禁重置勾选清单、失败交接回链、合并队列自动签核、批次总 PR 比对这几处，都不重新生成标题。
在途 PR 的元数据要改，由巡查 agent 或人工用 `gh pr edit --title` / `--body-file` 写回。

agent 缺 `prompt`、超时、CLI 不可执行，或返回空正文，都**不会中断** Issue 创建或 PR 发布，而是按下面的顺序落到下一级，并各记一条警告日志。缺少 PR 关闭锚点本身不会再使非空 Agent 正文作废：

1. agent 生成的内容；
2. `fallback = "template"`（目前唯一支持的值）时，渲染 `title_template` / `body_template`；
3. 调用方内置的确定性文案（Issue 用 PRD 派生的标题与正文；PR 用
   `Closes #N` + Summary / Validation / Risk / Reviewer Notes，包含提交日志、diff stat、发布 HEAD 与发布 HEAD 中已提交的验证计划/证据报告/verifier 报告链接）。

### 调整内容生成时限

Console 的「Agent Runner → 生命周期设置 → 内容生成时限」页可按目标调整超时，单位为秒，允许设置
1–86400 秒。全局视角写入机器级 `config.toml`；仓库视角写入仓库 `.kedacode.toml`，可单独覆盖，
并通过「跟随全局」清除该目标的仓库覆盖。保存只影响之后启动的内容生成任务，已启动任务继续使用启动时
读取的超时。延长时限会让无响应的生成调用等待更久；触发超时后仍按上述模板 / 确定性正文顺序兜底。

当前仓库默认配置启用 Draft PR AI 正文生成；实现与修复 Agent 写出的
`.kedacode/draft-pr-summary.md` 会优先于该生成步骤被直接消费，因此通常不再启动发布前的额外 Agent。
将 `[agent_runner.generated_content.draft_pr].enabled` 设为 `false` 后会跳过该配置生成步骤，使用摘要或事实型正文。
这只影响 PR 标题/正文生成，不改变测试、review、verifier 或合并门禁。
确定性正文只引用已有事实，不推断 PASS，不替人勾选验收。链接报告的 Git tree 必须由 reviewer 核对；
未在发布 HEAD 中找到报告时明确披露缺失。自定义 `body_template` 仍被尊重，未配置时用完整内置正文。

### Issue 生成变量

| 变量 | 说明 |
|---|---|
| `{issue_type}` | Issue 类型（feature / bug / refactor） |
| `{title}` | 自动构造的 Issue 标题 |
| `{prd_title}` | PRD 文档标题 |
| `{relative_prd_path}` | PRD 相对于仓库根目录的路径 |
| `{acceptance_items}` | Acceptance Checklist 项目 |
| `{prd_text}` | PRD 完整正文 |
| `{prd_introduction}` | PRD Introduction 段落 |
| `{prd_goals}` | PRD Goals 段落 |
| `{prd_requirement_shape}` | PRD Requirement Shape 段落 |
| `{prd_change_impact_tree}` | PRD Change Impact Tree 段落 |

### PR 生成变量

| 变量 | 说明 |
|---|---|
| `{issue_number}` | GitHub Issue 编号 |
| `{issue_title}` | GitHub Issue 标题 |
| `{issue_body}` | Issue 完整正文 |
| `{branch}` | 当前分支名 |
| `{base_branch}` | 配置的基础分支名 |
| `{commit_log}` | branch 相对 base 的 commit message 列表 |
| `{commit_messages}` | `{commit_log}` 的兼容别名 |
| `{diff_stat}` | branch 相对 base 的 diff stat |
| `{git_diff_stat}` | `{diff_stat}` 的兼容别名 |

### 必需锚点

- Issue body 必须包含精确行：`- PRD path: \`<relative_prd_path>\``
- PR body 最终会包含规范的 `Closes #<issue_number>`。生成正文中可见的
  `close/closes/closed`、`fix/fixes/fixed`、`resolve/resolves/resolved` 关闭引用（不区分大小写）
  会被识别；正文缺少规范锚点时 runner 自动补上并保留原有非空正文。围栏代码块、行内代码和 HTML 注释中的引用只作为示例，不会被 GitHub 用来关闭 Issue。
- PR 标题不能只是 `Closes #<issue_number>` 这类 closing 引用行：`output = "markdown"` 时
  首个非空行会被解析成标题，而约定的首行恰是 `Closes #N`；这类标题作废，回退到
  `[Agent] <issue 标题>`。

### 安全边界

- AI 内容生成是只读行为，不修改仓库文件
- 生成后若工作区变脏，视为生成失败并回退
- 生成失败不会阻断 Issue/PR 创建

### 配置示例

```toml
[agent_runner.generated_content]
enabled = true
fallback = "template"
max_input_chars = 20000
default_agent = "auto"

[agent_runner.generated_content.issue_from_prd]
enabled = true
mode = "agent"
output = "json"
# 模板只在 agent 失败时兜底
title_template = "{prd_title}"
body_template = [
  "## Summary",
  "",
  "{prd_introduction}",
  "",
  "## Canonical PRD",
  "",
  "- PRD path: `{relative_prd_path}`",
  "",
  "## Acceptance Summary",
  "",
  "{acceptance_items}",
]
agent = "auto"
timeout_seconds = 600
prompt = [
  "Generate a readable GitHub Issue from this PRD.",
  "Return strict JSON with keys: title, body.",
]

[agent_runner.generated_content.draft_pr]
enabled = true
mode = "agent"
output = "markdown"
include_commit_log = true
include_diff_stat = true
title_template = "[Agent] {issue_title}"
# 留空以使用调用方内置的事实型正文；避免失败时回退到只有 closing anchor 的模板。
body_template = ""
agent = "auto"
timeout_seconds = 1200
prompt = [
  "Generate a concise, readable draft PR description.",
  "The first non-empty line must be a concise English PR title; do not put a closing reference in the title.",
  "In the body, use these sections: Summary, Validation, Risk, Reviewer Notes.",
  "Include a GitHub closing reference for issue #{issue_number} in the body when appropriate; the runner adds one if it is missing.",
  "When the Issue body contains a '本轮处置摘要（供 PR 描述生成）' section, include its target Issue references, symptom/root cause, fix, validation results, and unresolved decisions.",
  "Keep the Closes anchor for the patrol Issue. Refer to unresolved target Issues as Addresses/Related to; use a closing keyword only when a target Issue is fully resolved.",
]
```

### PRD-from-Issue 生成变量

| 变量 | 说明 |
|---|---|
| `{issue_number}` | GitHub Issue 编号 |
| `{issue_title}` | GitHub Issue 标题 |
| `{issue_body}` | Issue 完整正文 |
| `{issue_comments}` | Issue 所有评论按时间顺序拼接 |
| `{existing_prd_text}` | 已有关联 PRD 时的现有 PRD 全文（无则为空字符串） |
| `{repo_structure_summary}` | 仓库结构摘要 |

### PRD-from-Issue 配置示例

```toml
[agent_runner.generated_content.prd_from_issue]
enabled = true
mode = "agent"
output = "markdown"
agent = "auto"
timeout_seconds = 600
include_commit_log = false
include_diff_stat = false
body_template = [
  "# PRD: {issue_title}",
  "",
  "- GitHub Issue: #{issue_number}",
  "",
  "## 1. Introduction & Goals",
  "",
  "{issue_body}",
  "",
  "## 2. Requirement Shape",
  "",
  "- **Actor**: User",
  "- **Trigger**: TBD",
  "- **Expected Behavior**: TBD",
  "- **Scope Boundary**: TBD",
  "",
  "## 3. Acceptance Checklist",
  "",
  "- [ ] Define requirements",
  "- [ ] Implement the feature",
  "- [ ] Run verification",
]
prompt = [
  "You are a technical product manager. Write a comprehensive PRD in Markdown format.",
  "",
  "GitHub Issue #{issue_number}: {issue_title}",
  "",
  "Issue Body:",
  "{issue_body}",
  "",
  "Issue Comments (chronological):",
  "{issue_comments}",
  "",
  "Existing PRD (to be rewritten if present):",
  "{existing_prd_text}",
  "",
  "Repository Structure Summary:",
  "{repo_structure_summary}",
  "",
  "Output only the PRD markdown, no extra commentary.",
]
```

## Issue Comment Event Markers

每个关键状态变化都会向 Issue 写入结构化 Markdown comment，并带隐藏 `kc:event` marker：

```markdown
<!-- kc:event version=1 phase=pre_pr_review cycle=1 head=abc123 -->

## Agent Runner Pre-PR Review

- Verdict: approved
- Reviewer: codex
- Head Before: `abc123`
- Head After: `def456`
- Verification: passed
- Findings: 0 high, 0 medium, 0 low
- Action: reviewer approved without changes
```

Marker 是幂等 cursor，不依赖本地状态文件。可读正文用于人类审计。支持的 phase 包括：

- `implementation_complete`
- `pre_pr_review`
- `draft_pr_created`
- `publish_recovered`
- `post_pr_supervisor`
- `post_pr_rework_requested`
- `rebase_repair_complete`
- `validation_passed`
- `validation_reset`

## Realistic Validation 证据门禁

PRD 的 Realistic Validation 默认**必须由执行 agent 实跑**，并由人工基于真实证据（截图/输出）签收后才允许合并 PR。完整链路：

```text
kc issue create        PRD 含 Realistic Validation 清单
                        → 物化为 <!-- kc:structured-evidence version=1 language="zh-CN" --> marker
                        → agent 解析每个 item 的格式要求（截图/pdf/txt等）
                        → 物化为 <!-- kc:evidence-format item=N kind=xxx --> marker
                        → Issue body 追加 "## Realistic Validation" 未勾清单
                        （PRD 显式声明 "Validation Waiver: <理由>" 时改为物化
                          <!-- kc:validation-waived --> marker，跳过证据要求；
                          配置 structured_evidence = false 时省略 structured marker）

agent 执行              prompt 强制要求实跑验证计划，证据写入 worktree 的
                        tasks/evidence/<prd-stem>/（无 PRD 的 Issue 兜底到
                        tasks/evidence/issue-<N>/）。git 语义由 kc init
                        provision 的 .gitignore 白名单保证：只有 *.md 文本
                        报告随 PR 进版本库，截图/录屏等原始产物被排除在
                        git 历史之外；发布前拦截仍是双保险。
                        PRD 格式约定（Change Log 条目结构、验收复选框语法、
                        分组标题、rv-id 证据命名、证据目录布局）不在 prompt
                        里复述，唯一出处是 prd skill 的 Machine Contract 章节；
                        prompt 只注入一行契约指针。解析实现也只有一份——skill
                        的 scripts/prd_contract.py；验收清单与 Change Log 由
                        kc 把文本交给该脚本、取回 JSON，kc 不再自带解析。
                        daemon 起执行循环前预检 prd skill 可解析、契约主版本在
                        受支持集合内（当前 v3/v4/v5/v6），且该脚本与 SKILL.md 成套
                        存在；缺失、不支持版本或只装半套均 fail fast 并提示
                        安全修复方式。
                        所有 RV 脚本——截图采集、临时 server、探针，以及被
                        evidence.json command 引用的可复跑 oracle——一律留在
                        <证据目录>/scripts/，没有例外，任何 RV 脚本都不得
                        进入代码 diff。门禁按"目录前缀 + rv-<n>- 命名"两条规则
                        识别错放并打回 recovery；已提交在树里的历史违规只记
                        WARNING 日志，不阻塞交付。
                        带 kc:structured-evidence marker 的 Issue 还必须写
                        <证据目录>/evidence.json manifest，按 checklist item
                        分组描述命令、关键输出摘要、解释、风险及关联证据文件。

#### evidence.json 的 stdout_assertions（防假绿灯）

命令 exit 0 不等于检查点成立：agent 只要写 `[ -d x ] || true`、`grep ... || echo ok` 之类兜底，就能让 kc 复跑时看到绿灯，而真实断言从未执行。manifest 的每个 item 可以**可选**声明 `stdout_assertions`，由 kc 在自己复跑该命令后对真实 stdout/stderr 做子串断言：

```json
{
  "item_number": 1,
  "item_name": "健康检查真实验证",
  "command": "curl -s http://localhost:8080/health",
  "stdout_assertions": [
    {"severity": "high", "pattern": "200 OK", "source": "stdout", "must_match": true},
    {"pattern": "Traceback", "source": "stderr", "must_match": false}
  ]
}
```

- `pattern`：待匹配子串（**子串语义，不是正则**；用精确字符串，避免 `.*` 造成假阳）
- `source`：`stdout` 或 `stderr`，缺省 `stdout`
- `must_match`：缺省 `true` 表示必须出现；`false` 表示不得出现
- `severity`：仅用于失败信息标注，缺省 `high`

断言未通过时抛 `ValidationEvidenceError`，与 exit code 非零走同一条 recovery 循环，且不会被写进 RV 复跑缓存。旧 manifest（无该字段）行为不变，只校验退出码。
RV 命令非零退出或 stdout 断言失败时，尝试详情会保留失败命令、退出码及限长后的 stdout/stderr；Backlog 在“失败原因”中先展示摘要，展开可读完整诊断。普通仓库验证命令也沿用同一输出呈现口径。

#### 证据分支清理：`kc evidence prune`

证据分支合并后**不立即删除**（看板与验收可能直接从分支读人审页），改为按保留期清理：

```bash
kc evidence prune --repo-id keda              # dry run：列出可删与保留原因
kc evidence prune --all --older-than 30d --apply
```

判定只看关联 PR 的 `mergedAt`：合并时间超过保留期才可删；PR 未合并、查不到、或合并时间为空一律保留。`--older-than` 接受 `30`、`30d`、`2w`，默认 `30d`。**不要**在合并流程里调用它——合并时删会删掉唯一一份截图。

读取远端证据分支索引失败时，该仓库会输出 `could not read evidence branches` 错误及仍已知的分支名，并跳过本次删除；不要把读取失败当作空分支列表后重试清理。

#### 本地自检：`kc evidence check`（提交前必跑）

`kc evidence check` 是交付门禁的本地前移入口，判定与门禁完全同源（manifest 解析、`bash -lc` 复跑、超时、`stdout_assertions`），只是把反馈从"提交后等门禁、一次一条"变成"本地几秒、一次全量"。声明了 `stdout_assertions` 的证据包必须先自检全部 PASS 再请求提交。

```bash
# 缺省在 tasks/evidence/ 下寻找唯一含 evidence.json 的子目录
kc evidence check

# 显式指定证据目录 / worktree / 本地超时
kc evidence check --evidence tasks/evidence/<prd-stem> --worktree . --timeout 30

# 机器可读：stdout 只含 JSON，退出码 0 全通过、1 有失败、2 用法错误
kc evidence check --json | python -c 'import json,sys; print(json.load(sys.stdin)["passed"])'
```

- 所有失败一次列全：单题失败不中断其余题目；断言未命中时同时给出期望子串与实际输出中最接近的一行。
- `--timeout` 只用于本地快速迭代，不得大于 `validation.reexecute_timeout_seconds`（默认 300 秒）；本地超时的输出会明确标注门禁上限，避免把"等不及"误读成证据错误。
- manifest 格式错误时不执行任何证据命令，直接逐条报格式错误。
- 自检通过不等于交付通过：门禁仍会复跑，且环境差异（网络、端口占用、外部服务）可能让门禁失败。自检只读，不会修改证据、代码或断言。
- 门禁侧 `ensure_validation_commands_pass` 复用同一编排，失败信息改为一次聚合全部未通过项（逐条带命令与失败类别），通过判据不变。

commit 前门禁           要求验证但证据与清单不匹配 → 进入 recovery，
                        重试耗尽后 agent/failed。

                        带 kc:structured-evidence marker 的 Issue 额外校验：
                        - evidence.json 存在且 version = 1
                        - language 与 marker 一致
                        - 每个 checklist item 有且仅有一个 evidence block
                        - 必填字段非空：item_number、item_name、command、
                          evidence_files、output_summary、explanation、risks
                        - evidence_files 中的每个文件存在，且命名匹配
                          rv-<item_number>-* 或 rv-<item_number>.*
                        - runner 计算每个证据文件的 SHA-256

                        未带 marker 的 Issue 保持原有行为：
                        - 证据目录（默认 tasks/evidence/<prd-stem>/）非空
                        - 第 n 个清单条目必须有 rv-<n>-* 证据文件
                        - Issue body 含 kc:evidence-format marker 时，
                          按 marker 的 kind 检查后缀（优先于正则匹配）
                        - 无 marker 时回退到正则关键词匹配：
                          截图/screenshot → 图片、pdf → .pdf、txt → .txt/.log、
                          word → .doc/.docx、excel → .xls/.xlsx、csv → .csv、
                          录屏/视频 → .mp4/.mov/.webm/.gif
                        逐项对账可关（关闭后仅要求证据目录非空）：
                        - 全局：validation.evidence_format_check = false
                        - 按任务：PRD 在 Realistic Validation 小节写
                          "Evidence Format Waiver: <理由>"，物化为
                          kc:evidence-format-waived marker

publish                 - diff 混入证据产物（.md 报告以外的证据路径）→ 拒绝
                          push（gitignore 白名单之外的强制加入在此兜底）
                        - PR body 末尾追加 marker 包裹的人工签收清单
                        - 证据经 git plumbing 推送到 orphan 分支
                          kc-evidence/issue-<N>（无父提交、永不合并）
                        - PR 上发证据评论：
                          - 带 structured marker：按 RV-1 / RV-2 分组展示
                            命令、证据文件、SHA-256、关键输出摘要、解释、风险
                          - 未带 marker：按文件名平铺（图片内联 blob 链接、
                            文本内联引用）

人工验收                reviewer 查看 PR 证据评论，对照清单逐项核实后，
                        直接在 PR body 点击 checkbox 打勾。
                        验收重点：命令可复现、输出摘要合理、解释成立、
                        风险说明充分、SHA-256 与本地复现结果一致。

当前 Realistic Validation 签收兼容路径使用 PR 改动身份，不把当前 main/base 的提交号当成证据身份；这不是其他验证 provider 必须遵循的通用规则。M12 将把门禁身份与有效性策略迁移到仓库用户定义的验证契约。新发布的
`kc:validation-evidence version=2` marker 同时记录捕获时的 head/base 与 PR contribution
patch-id。门禁先取 PR head 与当前 base 的共同祖先，再对 PR 改动计算 `git patch-id --stable`，
并排除 `tasks/evidence/` 发布产物目录。PRD 本身仍包含在指纹中，因此验收范围变化会使旧签收
失效。main 单独前进、PR 随后 rebase，或只更新 evidence 发布产物，都不会要求重新跑真实验证；
PR 的功能改动或 PRD 验收范围变化时才会清空签收并要求重新验证。若本地缺少对应 Git 对象且无法
从 remote 取回，门禁保持验证待处理，不会把“身份无法计算”伪报成“证据已过期”。旧 `version=1`
marker 继续按精确 head SHA 检查。

相关 marker 一览（均为 `<!-- kc:... -->` 隐藏注释）：

| Marker | 位置 | 含义 |
|---|---|---|
| `kc:structured-evidence version=1 language="..."` | Issue body | 要求该 Issue 提供结构化 evidence.json manifest |
| `kc:validation-waived reason="..."` | Issue body | operator 显式豁免，跳过证据要求 |
| `kc:evidence-format-waived reason="..."` | Issue body | 按任务关闭逐项格式对账（证据仍必须存在） |
| `kc:evidence-format item=N kind=xxx` | Issue body | agent 解析的格式要求标记（优先于正则） |
| `kc:realistic-validation version=1 total=N` … `kc:realistic-validation-end` | PR body | 人工签收清单区块边界 |
| `kc:validation-evidence version=1 head=<sha> branch=<branch> count=N` | PR comment | 旧版证据评论锚点（按精确 head 检测漂移） |
| `kc:validation-evidence version=2 head=<sha> base=<sha> patch=<sha> branch=<branch> count=N` | PR comment | 证据锚点（按 PR 改动 patch-id 检测漂移；base/head 仅供审计） |
| `kc:event phase=validation_passed` | Issue comment | 人工签收完成审计（按 head 去重） |
| `kc:event phase=validation_reset` | PR comment | 签收因新 push 失效被重置 |

配置（`config.toml` 或 `.kedacode.toml`）：

```toml
[agent_runner.validation]
enabled = true                    # 关闭后整套门禁退化为不启用
evidence_dir = "tasks/evidence"   # 证据目录根；默认按任务分子目录（<prd-stem>/ 或 issue-<N>/），
                                  # .md 报告经 gitignore 白名单入版本库；显式改为 ".iar/evidence"
                                  # 则回到整目录 info/exclude 排除的 legacy 行为
branch_prefix = "kc-evidence/"   # orphan 证据分支前缀
evidence_format_check = true      # 逐项格式对账；false 退化为仅要求证据非空
parse_evidence_format_with_agent = true  # 用 agent 解析格式要求；false 只用正则
language = "zh-CN"                # 证据 prompt / PR 评论固定标签语言
structured_evidence = true        # 为新的 Realistic Validation Issue 物化 structured marker
require_negative_control = true    # 要求每项证据带 negative_control（红→绿判别力）
reexecute_commands = true          # keda 复跑每个证据项 command 确认真的通过；false 只信证据文件
reexecute_timeout_seconds = 300    # 复跑单条命令的超时秒数（命令须为自终止的检查）
reexecute_cache_enabled = true     # 工作区干净时按 HEAD^{tree} 缓存"已通过"，跳过重复复跑；脏则不缓存
verifier_enabled = true            # 开 PR 前换一个 ≠builder 的 agent 对抗复验;red 自动打回 builder,yellow 贴警告评论,green 打 validation/verifier-passed label。仅对带 kc:structured-evidence marker 且要求验证的 issue 生效
verifier_agent = "auto"            # verifier 用哪个 agent（auto=自动挑一个≠builder 的；显式指定的那个跑不起来时按 agent_fallback_order 顺延，封顶 max_agent_switches）
verifier_timeout_seconds = 1800    # verifier 运行墙钟上限；多条 RV + negative control 的 PRD 需要更大值
verifier_inactivity_timeout_seconds = 1200  # 连续多少秒没有任何输出才判卡死；与墙钟并存，让墙钟能放宽而真卡死仍被及时杀掉
frontend_visual_evidence_required = true   # 前端改动（git diff 命中 frontend_paths）强制证据含视觉文件(图片/视频);否则门禁失败。按 diff 判定,独立于 verifier
frontend_paths = ["frontend-admin", "frontend-public"]  # 判定为前端的目录前缀;runner 用它识别目标仓库前端改动

[agent_runner.labels]
validation_pending = "validation/pending"
validation_passed = "validation/passed"
```

语言配置只使用现有 TOML 配置体系（`config.toml` / `.kedacode.toml` 的 `[agent_runner.validation]`），不引入新的 `.kedacode/config` 文件，避免配置漂移。项目级默认语言写在 `config.toml`，单个仓库可通过 `.kedacode.toml` 覆盖。

### verifier 判定的可诊断性：`red` 与"没吐 verdict"是两件事

verifier 以 `capture_output` 运行，输出不进 stdout、也不逐行落日志。为了让阻断事后可查证：

- **原始响应落盘**：每次 verifier 跑完，完整响应写到 `<证据目录>/verifier-response.txt`（默认 `tasks/evidence/<prd-stem>/verifier-response.txt`），文件头记录 issue、verifier agent、builder sha、解析出的 risk、**是否找到 verdict marker**、响应字符数。候选因漏 marker 被替换时，另留 `verifier-response-<agent>.txt`，以免下一位候选覆盖前一位的诊断材料。写盘失败只降级为告警，不影响门禁本身。
- **尊重显式验证器配置**：建议选择不同于 builder 的 agent 或模型，但显式 agent、预设和一次性覆盖允许与 builder 相同，仍通过独立调用复验；只有 `auto` 自动选择不同执行器。运行故障仍按既有策略回退。
- **无 verdict 时顺延独立候选**：缺少 verdict marker 仍 fail-closed，不会被当成通过；runner 把该候选视作 verifier 协议故障，按 `agent_fallback_order` 尝试下一个与 builder 不同的 agent。若候选池耗尽仍无可解析结果，run 以 verifier-side failure 结束，不触发 builder repair 循环，也不把无依据的发现交给 builder 修。
- **为什么必须区分**：`ValidationVerdict.findings` 总会被填入响应文本，所以"findings 是否为空"无法用来判断有没有 verdict——唯一可靠信号是 `marker_found`。混在一起时，verifier 只是漏了最后那行 marker，builder 却被指使去修一个不存在的发现，白烧一轮 attempt。
- **RED 摘要**：优先显示最终报告 `## Verdict` 下的结论和发现，完整响应仍可通过 `verifier-response.txt` 查看。
- **排查顺序**：daemon 被 verifier 挡下时，先读 `verifier-response.txt`；若里面没有任何实际发现，问题在 verifier agent（考虑用 `verifier_agent` 显式指定一个稳定的 agent，而不是 `auto`），不在被验的代码。

### verifier agent 跑不起来：顺延候选，全失败才降级阻断

`red`、"没吐 verdict"、**"agent 根本没跑起来"** 是第三种成因，三者都不能混。旧行为里 verifier 的 agent 调用没有任何兜底——agent CLI 缺失、额度耗尽或进程级失败都会把异常直接抛出 `run_verifier_gate`，整个 Issue 判 `agent/failed`。因为 verifier 是开 PR 前的必经步骤，一个被显式钉死的 verifier（如 `verifier = "codex"`）一旦额度耗尽，**所有** Issue 都会在这一步全灭，而失败信息里只有被截断的命令输出。

现在的行为：

- **顺延候选**：选定的 verifier agent 跑不起来时，按 `agent_fallback_order` 依次尝试下一个候选，封顶 `max_agent_switches`（与 builder 换 agent 共用同一套配置与预算，不新增开关）。候选池始终排除 builder——独立性靠"换 model 即换判定视角"保证，显式声明的 `verifier` 仍是首选，只在它跑不起来时才让位。每次候选都重新取证据快照，换 agent 重跑时起点干净。
- **超时不参与顺延**：`TimeoutExpired` 仍按运行事故处理（不伪造 verdict、也不换 agent），与上一节语义一致。
- **候选耗尽时停止**：所有候选都跑不起来或无法给出可解析 marker 时抛 `VerifierUnavailableError`。错误说明这是 **runner/agent 侧故障、不是被证实的代码缺陷**（"do not invent fixes for findings that do not exist"）；当前 run 结束并将 Issue 标为 failed，避免相同 builder recovery 轮次反复重试同一组失效 verifier。
- **额度措辞要认全**：provider-capacity 判定曾要求 `usage limit exceeded|reached`，认不出 codex 的 `You've hit your usage limit` —— 同一句额度耗尽因此既不算 capacity（builder 路径只重试不换 agent）也不触发顺延。现在裸 `usage limit` 与 `insufficient_quota` 都算，重置时刻同时支持 Claude 的 `resets at <ISO>` 与 codex 的 `try again at Oct 5th, 2026 10:24 AM`。

**排查顺序**：daemon 报 "independent verifier could not run" 时看 `Tried agent(s)` 与 `Last failure`；若是额度问题，换一个有余量的 verifier agent（或改 `verifier = "auto"`）再重跑，不必怀疑被验代码。

### verifier 超时：墙钟与静默期两条线

verifier 拿到的任务是"自己复跑真实入口 + 逐个跑 negative control"。RV 条目多、且带 E2E 的 PRD，这份工作量动辄超过半小时，而 builder 侧的墙钟是 `runner.timeout_seconds`（默认 14400）。只有一条墙钟线时，"复跑 E2E 的慢 verifier"和"彻底卡死的 verifier"无法区分：想让前者跑完就得把墙钟拉长，而拉长同样惠及后者。

- `verifier_timeout_seconds`：墙钟上限，按最慢的真实工作量给足。
- `verifier_inactivity_timeout_seconds`：连续无输出多久判卡死，语义与 builder 侧 `runner.inactivity_timeout_seconds` 相同。两条线并存后墙钟可以放宽，真卡死仍在静默期结束时被杀。

通用捕获型调用启用超时或通过 stdin 传入文本时，会并行处理 stdin、stdout 和 stderr。直接子进程退出后，runner 最多再读取 5 秒的输出，后代进程持有管道时也适用。没有换行符的输出尾部也会保留，stdin 投递继续只使用配置的总超时。

在支持管道轮询的系统上，读取窗口结束后最多再等 250 毫秒，让捕获线程关闭本地 stdin、stdout 和 stderr 端口，然后返回已读内容。仍在工作的后代进程可以继续运行。

超时按**运行事故**处理，不伪造 verdict：

- 被杀前收到的部分输出写进 `verifier-response.txt`，文件头标 `TIMED OUT — no verdict`。否则"跑了半小时被杀"在磁盘上什么都不留。
- Issue 的失败评论只贴命令名 + 超时秒数 + 部分输出尾部。`subprocess.TimeoutExpired.__str__` 会把整条命令原样拼进消息，而 agent 命令里带着完整 prompt——以前一次 verifier 超时会把几千行 prompt 贴进评论，真正有用的信息反而被埋掉。
- 超时不进 builder 的 recovery 循环（那是 `red` 的语义）：Issue 判 `agent/failed`，人看清原因后再 relabel 重跑。

### verifier 为 codex 时的沙箱限制

内置 `codex` 的 `run` 用途默认使用 `--sandbox danger-full-access --ask-for-approval never`（与 `claude`、`kimi`、`qoder`、`dsh` 的无人值守权限对齐，`deliberate` / `generate` 仍保持 `--sandbox read-only` 强制只读）。

如果你在自定义配置中为 verifier 显式启用了 `--sandbox workspace-write`（macOS 上是 seatbelt 沙箱），沙箱会被子进程继承，导致**真实 Chromium 无法启动**（日志里是 `bootstrap_check_in org.chromium.Chromium.MachPortRendezvousServer.<pid>: Permission denied (1100)`），因此：

- 浏览器类的验证项（真实页面、截图、E2E）和需要真实模型会话的验证项，verifier **结构上不可能独立复现**；
- 验证协议规定"无法独立确认即判红"，这类任务会一直判红、永不收敛；
- 同一台机器上，不带 `workspace-write` 沙箱的 builder 用同一个脚本却能通过，所以这不是机器或 Chromium 安装的问题。

**怎么避免**：对含浏览器类或真实模型会话验证项的任务，使用默认的 `--sandbox danger-full-access` 或其他不带 `workspace-write` 沙箱的 verifier。

**怎么发现**：`kc agent doctor --lifecycle verifier` 在 verifier 最终命令行包含 `--sandbox workspace-write` 时会打印一条 `WARN`，说明上述限制。

### verifier 复跑不得覆盖 builder 的最终树证据

verifier 能跑的就是 builder 写进 manifest 的那些 capture 脚本，而脚本会把输出写回同一批 `rv-*.txt`；跑 negative control 时它还会故意把代码改红。于是 verifier 一跑，已经通过门禁的证据就被它自己的复跑结果覆盖，被超时杀掉时更糟——证据目录停在最后一个 negative control 的破坏态，而门禁早就通过了，这份自相矛盾的证据会照原样发布给人审。

因此 verifier 启动前对 `<evidence_dir>` 做一份临时快照（落在系统临时目录，不进 worktree），verifier 结束后（拿到 verdict 或抛异常都一样）把被改写、被删除的文件恢复回 builder 版本，恢复清单记进日志。verifier 自己的产物（`verifier-response.txt`）不在恢复范围内；verifier 新建的其他文件保留——删掉别人刚写出来的文件比留下它风险更大，而新文件本身就是"verifier 动过证据目录"的可见线索。

### 前端改动强制真实视觉证据（fail-closed）

当目标仓库本轮 git 变更命中 `frontend_paths` 前缀（默认 `frontend-admin/` 与 `frontend-public/`）时，证据目录（默认 `tasks/evidence/<prd-stem>/`）第一层**必须至少有一个视觉证据文件**（图片 `.png/.jpg/.jpeg/.gif/.webp` 或视频 `.mp4/.mov/.webm`），否则证据门禁抛 `ValidationEvidenceError`，与其余门禁一样进入既有 recovery，不放行发布。

要点：

- **判定按 diff，不按清单文本**：即使某条 Realistic Validation 条目文字没写"截图/png"，只要改动碰了前端目录就要求视觉证据——覆盖"前端条目文本不含格式关键字导致逐项检查漏判"的盲区。
- **独立于 verifier**：`verifier_enabled = false` 的仓库也照样受本门禁保护；它是确定性机械门禁，与对抗复验互补。
- **录屏的两道额外检查**：证据目录里的 `.mp4/.mov/.webm` 会再过一遍视频门禁（`agent_runner_video_evidence.py`）。① 健全性：`.mp4/.mov` 必须是 H.264 + yuv420p（HEVC、yuv444 在 Safari/QuickTime 里显示空白），`.webm` 须为 VP8/VP9/AV1，时长 ≥ 1 秒，整段黑屏（blackdetect 占比 ≥ 90%）直接拒绝；本机没有 `ffprobe`/`ffmpeg` 时只告警跳过。② 内嵌：证据报告（`*.evidence-report.md`）已存在时，每个视频都必须出现在 `<video controls src="…">` 播放器里，只放文件或纯链接会被拒。
- **多步/异步流程选 video**：从 PRD 生成 Issue 时，格式分类 prompt 会把"点击 → 等待 → 出结果"类条目归为 `video`，对应的 RV 条目必须交付录屏而不是单张截图。
- **主演示录屏（`primary_demo`，可选）**：rv 逐项证据是给 verifier 的，人看不出重点；主演示是给人看的那一段。PRD §9.1 的「主演示脚本」写明 3–6 步与每步画面，执行者照脚本另录 `demo-<slug>.mp4`（不复用回归 e2e 顺带录的视频），每步叠字幕、结果停留可读；要证明外部系统行为的步骤用真实依赖，拿不到凭据就在该步字幕写「mock，未验证」。`evidence.json` 顶层写 `primary_demo: {file, steps: [{caption, result, mock}]}`：`file` 必须存在于证据目录，否则证据门禁报错；有它时 PR 证据评论第一块是「主演示」（录屏链接 + 每步结论，mock 步带 ⚠️），rv 逐项内容折叠进 `<details>`，没有它时评论保持原样。verifier 提示词会列出各步，未标注的 mock 记 finding，单独出现时判 yellow。不对录屏时长、字幕或内容做程序检查。

- **默认开、可按仓关**：新键默认 `true`，既有 `.kedacode.toml`（无此键）升级后自动获得该门禁；确需关闭在 `[agent_runner.validation]` 写 `frontend_visual_evidence_required = false`，前端目录命名不同则用 `frontend_paths` 覆盖。
- **文件边界**：证据枚举和上传共用同一文件检查。空截图、空录屏、硬链接、符号链接和经链接目录引入的视觉文件不计入证据，也不进入上传清单。文件检查不能证明画面内容或还原度。
- **只拦不产**：本门禁只保证"缺视觉证据即拦下"，不负责替你把证据跑出来；让 runner 环境能跑前端 e2e 属容器化能力。

### Structured evidence manifest 格式

带 `kc:structured-evidence` marker 的 Issue 必须在 `<证据目录>/evidence.json`（默认 `tasks/evidence/<prd-stem>/evidence.json`）提供如下 manifest：

```json
{
  "version": 1,
  "language": "zh-CN",
  "items": [
    {
      "item_number": 1,
      "item_name": "Run worktree preparation 真实验证",
      "command": "uv run pytest tests/test_run_agent.py -k \"worktree_reconcile\" -v",
      "evidence_files": ["rv-1-worktree-reconcile.txt"],
      "output_summary": "pytest 目标用例通过，输出显示 run_once 在 agent 执行前完成远程分支对齐。",
      "explanation": "该用例使用真实 Git 仓库与裸远程，覆盖 remote-tracking ref 与 fast-forward 判定，因此能证明工作树准备路径生效。",
      "risks": "GitHub 与 agent 边界为 fake；该证据不证明 live GitHub API 可用。"
    }
  ]
}
```

规则：

- `version` 必须为 `1`。
- `language` 必须等于 Issue marker 与 config 中的语言。
- `items` 必须覆盖 Realistic Validation checklist 的全部 item，每个 item 出现一次。
- 每个 item 必填字段：`item_number`、`item_name`、`command`、`evidence_files`、`output_summary`、`explanation`、`risks`。
- `evidence_files` 可有多个文件；每个文件必须存在于证据目录（默认 `tasks/evidence/<prd-stem>/`），且文件名匹配 `rv-<item_number>-*` 或 `rv-<item_number>.*`。**条目只写纯文件名**（`"rv-1-run.txt"`），不带 `tasks/evidence/<prd-stem>/` 等目录前缀——存在性按 `evidence_dir / file_name` 解析；这与同一 manifest 中 `expected_artifacts[].path` 使用 worktree 相对路径的约定相反，是历史上 agent 最容易写错的一处。写成带前缀的路径时 runner 会剥掉目录并 warning 放过，不再判红。
- `command` 必须是可独立复现、自终止的检查命令。如果命令涉及多行 Python 或复杂 setup，应将其落到 `<证据目录>/scripts/` 下的独立脚本并在 `command` 中引用；避免把内联 `python -c "..."` 写进 manifest，否则 runner 复跑时难以维护，也容易被 keda 判定为不可复现。**所有 RV 脚本一律放 `<证据目录>/scripts/`，不存在可提交到代码树的例外**；每次复跑覆盖的是证据目录下的证据产物，不是脚本本身。
- 证据分支会连同 `<证据目录>/scripts/` 下的 oracle 源码一起上传（树形因此可含 `scripts/` 子目录，PR 评论中的条目名带相对路径前缀），审阅者能读到产出证据的断言本身。也因此 **oracle 脚本同样不得含密钥**。
- 复跑缓存键并入 oracle 目录的内容摘要：命令字符串不变但脚本被改写时，缓存必然失效并真实重跑，不会用旧 oracle 的结论蒙混。

复跑失败时，KC 将失败条目、命令和退出结果交给恢复 Agent，并列出 manifest 中对应的工作树内证据文件。文件会标明本次检查是否观察到更新，便于从被重定向的日志继续诊断。Agent 应先读取这些文件，再决定排查运行环境还是修改实现。GitHub 失败记录只引用路径，证据文件内容由接手 Agent 在工作树内读取。

PR 前审阅修改 HEAD 后，最终提交的 RV 命令失败也会进入恢复交接。启用了恢复预算时，KC 从该提交调用一次恢复 Agent；需要提交的改动仍经提交代理。恢复后复跑最终验证，重复失败时保留本地工作与失败日志并结束本轮。独立 verifier 的人工接管和 GitHub 发布恢复继续使用各自的流程。
- runner 在渲染 PR comment 时重新计算每个证据文件的 SHA-256，展示短 hash 与完整 hash。

### Reviewer 验收流程

1. 在 PR evidence comment 中按 `RV-1 / RV-2` 找到对应 checklist item。
2. 复现 `可复现命令`，确认输出与 `关键输出摘要` 一致。
3. 阅读 `为什么能证明该检查点成立`，判断解释是否合理、无逻辑跳跃。
4. 阅读 `潜在风险 / 不适用说明`，确认已知边界已被披露。
5. 本地计算证据文件 SHA-256，与 comment 中 runner 计算的 hash 核对。
6. 全部确认后在 PR body Realistic Validation checklist 中勾选对应项。

**branch protection 配置（一次性，operator 手动）**：GitHub 仓库 Settings → Branches → 对 `main` 添加/编辑 protection rule → Require status checks to pass → 勾选 `Realistic Validation sign-off`。配置后未全勾的 PR 物理无法合并；在 PR body 点勾会触发 `pull_request: edited` 事件自动重跑 check。

该 check 对**读不懂的签收区块**同样判失败：正文里出现 `*:realistic-validation` 起始 marker，
但不是 runner 当前写入的 `kc:realistic-validation version=1 total=N` 形态（改名前的旧前缀、
被截断的 marker 都属此类）时，工作流直接报错而不是按"没有清单"放行——runner 侧的 CI 判定、
daemon 软门禁与合并队列自动勾选共用同一份 marker 契约，一处静默跳过就等于三处同时空转。
围栏代码块里的示例区块不算声明，判定前一律先剥离。

注意事项：

- 私有仓库中证据评论的内联图片可能不渲染，点击评论中的 `Open image` / `Open file` 链接进入 blob 页查看。
- 证据分支与代码历史零共同祖先（`git log kc-evidence/issue-<N>` 只有一个无父提交），永不合并；Issue 关闭后由 daemon 轮询清理。
- 其他目标仓库使用该能力时，需要把 `validation-gate.yml` 复制到该仓库的 `.github/workflows/` 并配置 required check。
  升级标记格式时也须同步该工作流：当前版本解析 `kc:realistic-validation`，与 runner 生成的清单一致；迁移在途标记后再恢复 runner。
  旧版工作流遇到不认识的区块一律放行，新版会把残留旧前缀或残缺形态的签收区块判失败。
- PRD 侧规范：Realistic Validation 默认必做；只有 operator 确认的 PRD 才允许在 `### Realistic Validation` 小节写 `Validation Waiver: <理由>` 行，`kc issue create` 会将其物化为豁免 marker。同一小节写 `Evidence Format Waiver: <理由>` 行则只关闭该任务的逐项格式对账（证据仍必须存在），物化为 `kc:evidence-format-waived` marker。

## 安全边界

- Realistic Validation 本身不直接合并 PR；是否进入自动合并队列由 `autopilot.enabled` 与 `safety.auto_merge` 控制，且必须通过完整门禁
- `kc labels sync` 只同步 GitHub labels，不校验发布 remote；`kc run` 在领取 Issue 前会校验 `[agent_runner.git].remote` 必须存在，不存在时直接失败并列出当前可用 remote
- 发布变更前会检查 `forbidden_path_patterns`，拒绝命中且未被 `forbidden_path_exceptions` 覆盖的文件变更
- Agent 执行在隔离 worktree 中进行，不影响主工作区
- Agent 不直接执行 `git add` 或 `git commit`；完成修改后写入 `.agent-runner/commit-request.json` 请求 runner 在 host 侧提交
- `commit-request.json` 必须提供 `commit_message`；pre-PR reviewer 可额外提供 `verdict`、`summary` 和 `findings_*` 元数据作为空提交兜底。runner 会校验当前 branch 未变化、删除请求文件、检查 `forbidden_path_patterns`（例外覆盖也会生效），再执行 `git add -A` 和 `git commit`
- `commit_message` 里的 subject 与 body 都会交给 Git（`sanitize_commit_message` 保留段落，最多 2000 字符并按整行收敛）；首行超过 72 字符时在**词边界**折进正文，不再像早期版本那样把整条信息压成一行、在词中间截断（Issue #326 巡查到的 200 字符标题）。提交规范见 `docs/ai-standards/tooling.md`：英文 Conventional Commits、标题 ≤72 字符、正文写 why，并带上目标 Issue 编号
- 不同仓库应在 `verification_commands` 中配置自己的验证命令，例如 `just test`、`npm test`、`pnpm lint` 或 `make test`
- runner 会在提交前先运行一次 `verification_commands`；本轮工作区与提交**仅包含纯 Markdown（`.md`）改动**时跳过这次提交前验证（只记 INFO 日志），staging 后的那次验证仍照常运行。发现未提交变更并执行 `git add -A` 后，会再次运行同一组验证命令，覆盖依赖 staged 状态的 commit hook 或测试标记
- 如果验证过程结束后工作区还剩下任何 `git add -A` 仍会 stage 的内容，runner 会在安全路径校验后补一次 `git add -A`，避免 `.last_tested_commit` 指向 working tree 而 commit hook 检查到过期 staged tree。探测口径（`_verification_left_unstaged_worktree_changes`）覆盖两类残留：formatter / lint 自动修复的**已跟踪**文件（`git diff --quiet`），以及门禁自己生成、**未跟踪且未被 gitignore** 的新文件（`git ls-files --others --exclude-standard`，如新增快照或 golden 文件）。第二类曾是 `check-test-flag` 硬失败的盲区：`just test` 写标记用的路径集包含未跟踪未 ignore 的文件，而 commit 钩子比对 staged 树，只补 `git add -u` 时这些新文件永远进不了索引，钩子会给出「请运行 `git add -A` 归一」——恰好是 runner 漏做的那一步。判定与首次入索引的 `git add -A` 同口径，被 gitignore 的构建产物两边都看不见，因此不会被卷进提交
- Agent CLI 非零退出或任一验证失败时，runner 最多按 `max_recovery_attempts` 重新调用同一个 Agent；每次 recovery 前会等待 `recovery_retry_delay_seconds` 秒，并把失败摘要以及失败命令的 exit code、stdout、stderr 放入 Fix Agent / Recovery Agent prompt；首次实现 prompt 也会预先列出完整的 `verification_commands` 并提醒检查项目规范，让 Agent 在写代码阶段就了解交付门禁。Agent 修复后仍只能写 commit request，不能直接提交
- attempt history 记录 `UNCOMMITTED_CHANGES`、`NO_COMMITS`、`VERIFICATION_FAILED`、`AGENT_ERROR`、`UNRECOVERABLE`、`HUMAN_ACTION_REQUIRED`、`RECOVERY_STALLED` 等失败类别；不可恢复错误与检查明确要求人类决定的阻塞会立即终止 recovery loop
- 每轮尝试的结果都会记录在 `AttemptResult` 中，包含执行 agent、起止时间、耗时与失败生命周期阶段；runner 会实时把结果写入本地 SQLite `attempt_records` 表，再用 `IRunHistoryStore.list_issue_attempts` 读回该 Issue 的完整轨迹（跨 agent、跨 claim）渲染 GitHub Issue 上带 `<!-- kc:attempt-history -->` marker 的增量评论。内存中的 attempt 列表每次换 agent 或重新 claim 都会从 1 重新计数，只能代表本轮，因此不作为渲染源（仅在没有配置 SQLite 存储时兜底）。最终失败评论中的「Attempt History」表格展示 attempt_number、started_at、agent、failure_type、recovered、duration、detail，便于人工 review 时追踪 Agent 的修复轨迹；由于 attempt_number 只在本轮内递增，整表会混排多轮（例如 `claude 1..6` 后紧跟 `kimi 1..2`），因此表格用 **Started (UTC)** 列给出时间锚点（`YYYY-MM-DD HH:MMZ`；缺失渲染为 `-`，无法解析则原样回显），并在表格下方固定附一行说明"编号在每次换 agent 与每次重新 claim 时从 1 重新开始"，避免被误读成编号错乱；Detail 列取每次失败输出的最后一行有效内容（实际报错几乎总在末尾），而不是从头截断的样板文字
- 失败评论会识别已知错误签名：命中 Claude API 用量限额（429 / usage limit）时，在评论顶部输出加粗的 Root cause 摘要并带上限额重置时间；`CalledProcessError` 的命令回显只保留命令名（如 `claude`），不会把完整 agent prompt 打进评论
- 普通 Issue 明确允许无改动关单时，Agent 完成要求的检查、确认无待发布工作后，在原 Issue 记录检查范围、证据和限制，关闭并重新读取确认。此时跳过本地人审清单、提交请求和 PR 摘要。检查受阻时保留 Issue 并说明原因。
- 如果 Agent 没有产生任何新 commit 且工作区也没有未提交变更，Runner 会重新读取 Issue。无 PRD 的 Issue 确认已关闭时按「无改动完成」结束。若 Issue 在本次执行开始后转为 open / `agent/blocked`，则按人工交接结束，跳过重试、验证和 PR 发布，并保留 `agent/blocked`。
- **调查未完成与环境阻塞**。执行器正常退出、HEAD 未前进、工作树干净且回读 Issue 仍开放时，可以通过最终回复的最后一行报告未完成状态。Runner 直接把检查结果、原因和下一步交给恢复流程，跳过这次空工作树的仓库验证与发布。示例（单行）：

  ```text
  KC_PROGRESS {"status":"environment_blocked","reason":"依赖下载中断","evidence":"vite 下载返回 UND_ERR_SOCKET","next":"检查网络，启动后端并验证会话切换"}
  ```

  `investigating` 表示调查未完成，`environment_blocked` 表示环境受阻，`verification_failed` 表示执行器自查未通过，`human_required` 转人工处理。开放工单上的 `no_change` 只提示复核收尾条件。只有任务明确允许且检查完整时，执行器才应先记录证据并关闭 Issue。Runner 不会根据自报结果关单、授予验证通过或创建 PR。不要在报告中包含凭据。

  沿用原工作树、可续传的实施会话、重试间隔与预算。同一次提交子图执行中，连续两次检查证据和工作树指纹相同（包括两次均缺少报告），仍有重试额度时提前进入只读诊断。每次追加针对性尝试前都需要诊断授权。追加后仍报告环境阻塞时，保留最新证据并转入人工阻塞，等待确认依赖或服务可用。已有人工阻塞、认领失效和预算耗尽规则仍生效。自报证据按脱敏后的文本比较，替换措辞可能影响判定，不能替代实际验收。
- 其他情况仍须正常交付。提交代理处理完后若 HEAD 未前进，Runner 在提前发布 Draft PR 和启动独立验证前进入失败恢复。普通 open/no-change 未返回有效进度报告时记为 `no_commits`，重试时重新核对工单约定。读取状态失败、执行前已经 blocked 或工作区不干净均不能视为完成。已有提交仍走原有复用流程。
  无 PRD 闭合和新 blocked 路径的 `kc run` 集成验证由 `tests/test_agent_runner_recovery.py` 覆盖：`test_run_once_completes_recovery_or_hands_off_no_change_issue[closed-noop]` 确认闭合收敛不建 PR，`[blocked-noop]` 确认 blocked 状态保留且不重试、不发 PR；`test_recovery_loop_exhausted_raises_max_retries` 确认干净树但状态仍 open 时 fresh read 被问过、门禁不放行，Issue 照旧 `no_commits` + `agent/failed`。三点容易读错的口径：
    - 「worktree 没有变更」按 `git status --porcelain` 判定，**含未跟踪文件**（只被 `.gitignore` 排除的 runner 产物如 `.agent-runner/` 不计入）。巡查 Agent 若在关闭 Issue 后留下了任何未跟踪产物，本轮仍按 `uncommitted_changes` / `no_commits` 失败，不会冒充「无改动完成」。
    - fresh read 依赖执行请求上的 `github_client`，该字段是**必填**：漏传的调用面在构造 `AgentExecutionRequest` 时直接抛 `TypeError`，而不是静默退回旧的 no-commit 失败行为（仓库不跑静态类型检查，所以兜底的是构造期报错与测试）。
    - blocked 续作（解阻后重跑的巡查 Issue）的比较基线是**认领后**的新鲜快照，不是认领前那条 `agent/blocked`：接管快照时只认它的新标签与状态，同时把编排入口回填的 PRD 级 `lifecycle_*` 覆盖带过去（口径见「竞争安全」小节）。拿认领前的状态当基线会把本轮新发生的 blocked 误判成「执行前已经 blocked」，人工交接漏判。
  无改动闭合只跳过发布环节，不做事后清理：本轮 claim 建的 worktree 与分支仍留在原地（没有任何可合并的提交），由 `kc worktree cleanup`（不带 `--yes` 时只做 dry run）这条 post-merge 回收扫描按「Issue 已关闭 + `git fetch --prune` 后远端分支不存在 + 工作区干净 + 分支已在 base 之上」删掉；runner、daemon 与 merge queue 都不会自动回收工作区，因此这条路径不占并发槽位（`count_live_running_issues` 只数 open），只留一个待回收的目录。
- Pre-PR reviewer 的修改同样必须通过 `verification_commands` 才能发布
- Post-PR supervisor 的 rebase 操作使用 `--force-with-lease` 且仅作用于 PR branch，不会推送 base branch
- 自动化 rebase 前会校验 HEAD 和 branch 名称，发现不匹配时中止，防止误操作
- rebase 遇到冲突时，runner 会调用 agent 进入有限次数的冲突解决循环（复用 `max_repair_attempts`）；agent 修改冲突文件并通过 commit proxy 提交后，runner 重新尝试 `git rebase --continue`；耗尽后安全 abort 并转人工

### 外部检查脚本的人工作用协议与无进展恢复

实现阶段的验证命令、配置的 pre-commit 命令与 Git hook 可以用同一行 JSON 声明需要人类介入。脚本应先以非零状态退出，再向 stdout 或 stderr 输出：

```text
KEDACODE_CHECK_RESULT={"version":1,"disposition":"human_action_required","summary":"需要维护者确认本次策略变更","next_action":"确认后设置本检查要求的授权，再继续 Issue。"}
```

`version` 必须是 `1`，`disposition` 必须是 `human_action_required`，`summary` 必填，`next_action` 可选。Runner 会记录 `human_action_required` attempt、保留工作树、把 Issue 转为 `agent/blocked`，并停止恢复或换 Agent；人类处理后通过 `kc blocked-continue --issue <number>` 续跑。协议由结果形状表达处置要求，不依赖某个钩子名称或固定错误文案。

尚未输出该标记的旧检查仍按普通失败交给 Agent 修复。若同一命令、退出码和输出再次出现，且已跟踪 / 未跟踪工作树内容与前次失败完全相同，Runner 会记录 `RECOVERY_STALLED`、停止当前 Agent 的重复循环，并尝试配置的下一个备用 Agent；没有备用 Agent 或备用 Agent 也耗尽恢复后，Issue 按执行失败收尾并保留完整 attempt history，不会仅因无进展就标成 `agent/blocked`。读取工作树摘要失败时跳过这项兜底判定，保留原有有限重试行为。

#### 当重复失败只改变了 pytest 耗时

例如，两次检查都报告同一条权限断言，结尾分别是 `1 failed in 0.19s` 和 `1 failed in 0.20s`。前两次无法判断下一次能否恢复。Runner 在原有恢复预算内允许再确认一次。

| 观察到的结果 | 本轮如何处理 |
| --- | --- |
| 命令、退出码、输出和工作树完全重复 | 沿用原判定，第二次就能停止。 |
| 同一执行者、阶段和工作树，连续三轮只有 pytest 汇总耗时改变 | 第三次仍失败时记录 `recovery_stalled`，说明阶段、次数和停止依据，沿用既有诊断和交接。 |
| 第三次通过 | 继续正常暂存与交付检查。检查总次数可以多于三次。 |
| 失败用例、断言、错误内容、退出码或工作树出现变化 | 重新判断进展。切换阶段、尝试不连续或同一轮内再次失败也会中断耗时计数。 |
| 工作树摘要不可读，或缺少可辨认的失败用例和末行汇总 | 不依据耗时推断停滞，仍受原预算限制。 |

只在比较时忽略同一输出流中 `FAILED tests/test_access.py::test_mode` 这类诊断之后的 pytest 末行汇总耗时。对于 `381.01s (0:06:21)` 这类长测试，两处时长须相符。原始日志和精确快照都保留。不会清除断言中的数值、错误路径或任意计时文本。若只允许一次恢复，首轮与一次恢复都失败后按原规则收尾，不借用额外预算。

执行者在外部检查失败后和等待下一轮恢复结束时核对已有认领。若任务已被接管或认领无法确认，就停止旧执行。明确的人工操作指令仍优先于耗时判定。可以用[离线故障回放](../architecture/runner-behavior-eval.md)核对持续失败、延迟恢复和接管时的差异。

### PRD-backed Issue 的强制 Closeout

当 Issue body 中包含 `PRD path: \`tasks/pending/xxx.md\`` 时，runner 成功路径会强制完成 PRD closeout：

1. **Prompt 引导**：`build_prompt()` 从 `config.toml` 的 `[agent_runner.prompts.phases]` 模板渲染 prompt，默认模板会：
   - 列出 runner 将要执行的 `verification_commands`，让 Agent 在写代码阶段就了解交付门禁。
   - 提醒 Agent 在请求 commit 前检查项目规范（AGENTS.md、命名、依赖方向、文件编码、行长度限制等）。
   - 明确区分 PRD 的 `Change Log` 与 `Acceptance Checklist`：实现中可演进 PRD，但每次变更必须追加结构化 Change Log（类型、原文、变更后、原因、影响、审核）；Checklist 只表示已真实执行并留存证据的验收状态。归档动作由 runner 独占，规则必须双向理解：Agent 不得自行 `git mv` 到 `tasks/archive/`，**且 runner 归档之后任何人都不得把 PRD 挪回 `tasks/pending/`**。
   - `build_fix_prompt()` 在 Fix Agent 阶段给出当前 verification 失败输出以及完整 verification 命令列表，约束 Agent 只修导致失败的代码/测试，并提醒检查项目规范。
   - `build_recovery_prompt()` 在 recovery 阶段给出 failure summary 和原始 verification 失败输出，并给出同样的 closeout 与规范检查提醒。
   - `build_progress_continuation_prompt()` 在跨 claim 续作时附带上一次失败的 failure summary 和 verification 输出，并提醒检查项目规范。
2. **提交前 Delivery Gate**：runner 在 `publish_changes()` 之前执行 PRD delivery gate：
   - 无 PRD path：跳过 gate，保持现有行为。
   - PRD 仍在 `tasks/pending/`：正常归档要求执行侧条目全部解决（Machine Contract v6）；执行侧有空框时，只有横幅明确为 `⏸️ **验收状态**：验证阻塞`（`validation_blocked`）才允许继续，且 PRD 须按契约填写 `Validation blocker` 与 `Validation follow-up`。其他未勾情形仍报 `CHECKLIST_UNCHECKED`。满足后 runner 执行 `git add` 与 `git mv` 到 archive，不改 PRD 内容。
   - PRD 已在 `tasks/archive/`：同样校验 Change Log、执行侧条目与横幅；阻塞归档不会冒充待人工验收。
   - **横幅一致性**：skill（v5 起）在契约 JSON 里报告横幅状态，v6 增加 `validation_blocked`。公式为：执行侧有空框 → `⏸️ 验证阻塞`；执行侧完成后，人属空框 → `🧍 待人工验收`，否则 → `✅ 已验收`。`⬜ 未开工`、缺失或状态不一致都拒绝归档/发布，并抛 `ACCEPTANCE_BANNER_MISMATCH`。v3/v4 不报告横幅时沿用旧的跳过行为。
   - **发布前检查**：PRD 必须已在 archive 且上述 PRD 检查通过。阻塞横幅只通过 PRD 归档检查，**不会跳过后续仓库验证、RV、独立 verifier 或合并门禁**。recovery 失败 Draft PR 与 PRD rework 的 `require_prd_archived=False` 例外保持不变。
   - PRD 文件不存在、archive 目录缺失或 `Acceptance Checklist` section 缺失：进入 recovery loop，重试耗尽后标记 `agent/failed`。
3. **归档时机**：`git mv` 发生在 `git add -A` 之前，归档随实现一起提交。**归档只代表代码落地**：正常完成路径用 🧍/✅ 表示验收状态，显式阻塞路径用 ⏸️ 保留验证欠账和后续任务。阻塞项补验并补齐证据后才进入正常人工验收；合并队列与 PRD hold 的既有规则继续执行。
4. **Pre-PR Review 与归档的关系**：`build_prd_review_reference()` 读取 worktree 中实际存在的 pending 或 archive 路径。runner 已归档的 PRD 不得被 agent 或 reviewer 挪回 pending；人工验收驳回后是否重开 PRD 由人决定。

> **注意**：runner 不会只因 PRD 的 checkbox 而信任业务完成度；Realistic Validation 与独立 verifier 仍需提供实际证据。Change Log 解释需求为何演进，不能替代任何验收项或证据。

## FastAPI 状态端点

Agent Runner 同时暴露只读状态端点：

- `GET /api/v1/agent-runner/status` — 返回 runner 配置摘要与仓库列表
- `GET /api/v1/agent-runner/health` — 返回 runner 健康状态（GitHub CLI 可用性等）

## Agent Runner 日志与 Issue 上下文

Agent Runner 在启动和结束一次 agent 执行时，会显式记录当前处理的 GitHub Issue 编号和完整 URL：

```text
Starting agent for Issue #23: https://github.com/owner/example-repo/issues/23
Agent finished for Issue #23: https://github.com/owner/example-repo/issues/23 (exit_code=0)
```

对于运行时间超过心跳阈值（默认 60 秒）的长命令，process runner 的 watchdog 心跳日志也会携带 Issue 上下文：

```text
Claude stream (Issue #23: https://github.com/owner/example-repo/issues/23) still running after 60s: claude --dangerously-skip-permissions ...
```

这样即使命令摘要因 `_summarize_command` 的 240 字符限制被截断，Issue URL 仍以独立字段完整保留，便于从日志直接定位当前处理的 Issue。

### 实现要点

- `IProcessRunner.run` 新增可选 `label` 参数，例如 `"Issue #23: https://github.com/..."`。
- `run_agent_once.run_agent_with_prompt` 在有 `IssueSummary` 时记录启动/结束日志，并把 `issue.number` 与 `issue.url` 作为 `label` 传给 process runner。
- `_ProcessWatchdog` 将 `label` 附加到原有 base label 之后，无 `label` 时保持原有日志格式不变。

## Agent 调用记录与停滞诊断（Invocation Tracing）

**入口没有变化**：仍然是 `kc logs --repo <path> --issue <N> [--follow]`，没有新命令、新旗标、新 JSON 汇总。变的只是这条流里多了三种结构化标记行。

同一批调用事件另外还喂给 Backlog PRD 详情的「执行过程」标签页（只读消费，见下文「PRD 生命周期账本与执行分析」的 `invocations` 区）：`grep '\[kc-invocation-'` 仍是逐条核对的第一入口，页面只是把同一事实按会话/尝试分组呈现，不改口径、不补数据。

### 为什么需要它

一次无 PRD 的重命名任务跑了约 9 小时、经历多轮 recovery，最终没有发布 PR。事后复盘发现两个盲区：

1. **日志有活动 ≠ 有交付**。Agent 一直在输出、进程一直活着、心跳一直在打，看起来"在干活"，但没有任何一次调用真正推进到发布。
2. **模型只在显式绑定时才被记录**。preset 之外的调用完全看不出实际用了哪个模型；换执行器回退后，"请求的模型"和"执行器自报的模型"更是无从区分。

调用记录给每一次**真实的顶层 Agent 子进程调用**一个唯一身份和一对起止事件，让"这段时间到底起了几次进程、每次谁在跑、跑成什么样"变成可核对的事实，而不是从相邻文本推断。

### 三种标记行

| 标记 | 出现时机 | 读法 |
|---|---|---|
| `[kc-invocation-start]` | 一次真实子进程调用**即将启动**（argv 已组装完成） | 这次调用存在了；后面必然有一条同 `invocation=` 的结束标记，或一个可解释的缺口 |
| `[kc-invocation-end]` | 同一次调用返回、抛异常或超时被杀之后 | 这次调用的结局、耗时与模型事实 |
| `[kc-invocation-coverage-incomplete]` | 观测事件写库失败、账本不可用或日志定位越界时（每个 run 最多一条） | **本次 run 的调用清单可能不完整**；业务结果不受影响，但不要拿这份清单当完整证据 |

起止标记共用同一段身份前缀，因此并发场景下靠 `invocation=` 归属，不靠"上下相邻"推断：

```text
[kc-invocation-start] invocation=inv-3f9a1c7b2d40 run=keda-main#issue-242#20261008T015223Z-a91f4c0b7e33 issue=242 attempt=1 phase=implementation role=implementer executor=claude model_requested=claude-sonnet-4-5 effort_requested=未下发 retry_of=- retry_reason=- log=agent-runner/issues/keda-main/issue-242-20261008-015223.log
[kc-invocation-end] invocation=inv-3f9a1c7b2d40 run=keda-main#issue-242#20261008T015223Z-a91f4c0b7e33 issue=242 attempt=1 phase=implementation role=implementer executor=claude outcome=ok exit_code=0 duration_s=1843.207 model_requested=claude-sonnet-4-5 effort_requested=未下发 model_reported=claude-sonnet-4-5-20250929 model_source=executor_report retry_of=- failure_category=-
```

身份字段：

| 字段 | 含义 |
|---|---|
| `invocation=` | 单次真实进程调用的唯一 id（`inv-` + 12 位十六进制），起止配对用它 |
| `run=` | 本次 Issue run 的身份：`<repo_id>#issue-<N>#<UTC 时间戳>-<随机 12 位十六进制>`。**不依赖 PRD**，无 PRD 的 Issue 同样有 |
| `issue=` | GitHub Issue 号 |
| `attempt=` | runner 侧的尝试序号；无尝试语义的调用（如 Fix Agent）为 `-` |
| `phase=` | 调用发生在哪个阶段，闭集：`implementation` / `fix` / `review` / `review_repair` / `verification` / `verification_recovery` / `rebase_recovery` / `closeout` / `supervisor` / `supervisor_repair` / `content_generation` / `unspecified` |
| `role=` | 该阶段承担的角色（`implementer` / `fixer` / `reviewer` / `verifier` / `supervisor` / `content_generator` / `unspecified`），由 `phase` 派生 |
| `executor=` | **实际执行**这次调用的 agent 名（回退后就是回退到的那个，不是配置里原本想要的那个） |

所有字段一律 `key=value` 且不含空格，缺失统一渲染成 `-`（`model_requested=` / `effort_requested=` / `model_reported=` 例外，见下文），因此可以直接 `grep -o 'phase=[^ ]*'` 之类逐字段取值。

### 模型三态：请求的、自报的、来源

三个字段分开记，任何一环拿不到就如实留空，**绝不从当前配置反推回填**：

| 字段 | 取值 |
|---|---|
| `model_requested=` | 本次调用下发的模型；没有下发时显示 `未下发` |
| `effort_requested=` | 本次调用下发的思考强度（来自 preset）；没有下发时显示 `未下发` |
| `model_reported=` | 执行器从自己的输出流里自报的模型；没报时显示 `未提供` |
| `model_source=` | 只有两种：`executor_report`（自报拿到了）或 `unknown`（没拿到） |

因此下面三种情况都会**停在 unknown**，这是设计而不是缺陷：

- 执行器没有自报模型（协议不产出、或输出被截断）；
- 换执行器回退时 preset 的模型绑定被丢弃（执行器变了，原绑定不再适用）；
- 本特性落地前的历史记录（当时根本没采集，事后补不出来）。

超时或被杀的调用仍可能带 `model_reported=`：执行器在崩溃前已经吐出过自报模型，那个事实会挂在异常上一并被记录。

### 结局与失败分类

`outcome=` 是闭集，`failure_category=` 只在非 `ok` 时有值：

| `outcome` | 含义 | 对应 `failure_category` |
|---|---|---|
| `ok` | 进程正常退出且退出码 0 | `-` |
| `failed` | 进程退出了但退出码非 0 | `nonzero_exit` |
| `timeout` | 墙钟超时或静默期超时被杀 | `timeout` |
| `error` | 心跳已确认本次调用失去 Issue 认领，Runner 停止交付。先检查续租日志和认领归属，无需据此切换执行器 | `claim_lease_lost` |
| `error` | 进程没能正常收尾（agent 不存在、OS 错误、运行时异常） | `agent_unavailable` / `os_error` / `runtime_error` / `unknown` |

已确认的认领失效优先于进程输出中的额度信号，并保留可用的退出码。其他失败按异常类型或执行器的已知额度信号分类，分类字段不写入原始输出。整条标记行与整份 `detail_json` 只可能出现：闭集枚举、自生成的 id、整数退出码，以及经白名单校验的模型 / agent / session 字符串。

`duration_s=` 用单调时钟算墙钟耗时，不采信执行器自报的 `duration_seconds`（那是子进程视角，合成结果里恒为 0）。

### 重试与换执行器：永远是两条记录

原地瞬态重试、会话续传没起跑后的重跑、换执行器回退——三种都是**新的一次真实进程调用**，各自新建 `invocation=`，并用 `retry_of=` 指向上一次、`retry_reason=` 说明为什么：

| `retry_reason` | 触发场景 |
|---|---|
| `transient_failure` | 判定为瞬态错误后的原地重试 |
| `timeout_resume` | agent 进程超时后续跑同一个 session |
| `resume_not_started` | 请求了会话续传但 argv 组装不出续传形态，退回全新会话重跑 |
| `executor_fallback` | 换执行器（`agent_fallback_order` 前进、reviewer / supervisor 候选前进） |

"重试了三次才成功"因此在日志里是四条记录（三次失败 + 一次成功）串成一条链，不会被折叠成一条。没有 `retry_of` 的调用显示 `-`。

### 诚实解读缺口：`unclosed` 与 `incomplete` 不是一回事

只有 start、没有对应 end 时，**不要**替它编一个终态。区分两种读法：

- **`unclosed`（未闭合）**：默认读法。只能说明"结束事件没落盘"，可能是进程还在跑、可能是 daemon 被 `kill -9`、也可能是写库降级。此时 `finished_at` 与 `duration_seconds` 保持空。
- **`incomplete`（已中断）**：只有在**另外确认了进程已退出**（例如 claim 里的 PID 已不存活）之后才能这么读。这说明调用确实被打断了，而不是还在进行。

判断进程是否真的活着，仍然读现成事实：claim comment 里的 `pid=`、`kc logs --issue` 是否还在增长、worktree 现场文件状态。调用记录提供的是"起了几次、每次谁跑的"，不替你回答"现在活着吗"。

### 覆盖范围（与不覆盖的部分）

**在范围内**：implementation、fix、review、review_repair、independent verification 及其 recovery、rebase recovery、closeout、supervisor 及其 repair、启用状态下的 generated content。凡是走 `run_agent_with_prompt` 这个唯一真实子进程边界的顶层调用都被覆盖；content generation 走独立入口，单独记为 `phase=content_generation`。

**不在范围内**（读到空不要误判成"没跑过"）：

- **Agent 内部自己 spawn 的子 Agent**（例如 Claude 的 Task 工具）。事件里的 `internal_agent_coverage` 恒为 `unobserved`，这是显式披露而不是遗漏：我们只观测自己起的那一层进程。
- **跨机聚合**。账本是本地 `~/.kedacode/console.db`，A 机起的调用不会出现在 B 机的清单里。
- 合议（`kc deliberate` / transcript 路径）、`kc ask` 的 planner、`kc agent doctor`、REPL、idea 草稿、PRD 建 Issue、Phase 1 PRD rework——这些路径没有绑定 Issue run 的观测上下文，整体退化为 no-op，业务行为与接入前逐字节一致。

**无 PRD 的 Issue 同样被覆盖**：`run=` 的身份由 repo + Issue 号 + 时间戳构成，不读 PRD，因此"没有 PRD 所以没有调用记录"这种情况不存在。

### 旁路语义：观测永远不改变业务结果

写库失败、账本对象不具备该能力、日志定位越界——全部降级为一条 warning 加一次 coverage 标记，然后**照常返回业务结果**。Agent 成功就是成功，不会因为观测没记上而被判失败；反之亦然。

### 落盘位置

事件写入 `~/.kedacode/console.db` 的 `agent_invocation_events` 表（schema v9，附加式迁移：v8 旧库打开新代码自动补表，既有行与列值原样保留）。每条事件按 `event_key = <invocation_id>:<event_type>` 幂等，重放不产生重复行。日志标记本身仍落在既有的 per-Issue 日志文件里，`log=` 字段给的是相对 `logs/` 的定位串，可直接拼回绝对路径。

### 停滞时怎么办：用现成的恢复路径

调用记录帮你**看清**发生了什么，不替你决定要不要动手，也不引入任何新阈值。确认一次 run 确实没有推进后，走的仍是既有路径：

| 情况 | 既有路径 |
|---|---|
| 发布环节失败（代码是好的，push / PR / 状态没写成） | `kc recover --issue <N>` |
| 已有 PR 的 rebase 报 `HEAD ... does not match expected` | 检查 Issue worktree 与 PR head；若 rebase 已完成，用 `kc recover --issue <N>` 续接发布与 supervisor，不要重新排入 `agent/ready` |
| 需要重跑 | 修好原因后把 label 改回 `agent/ready`，下一轮 pass 领取 |
| daemon 死了留下僵尸 attempt | 每轮 tick 开头的崩溃对账自动处置（`resume-session` / `re-enqueue` / `mark-failed`），见「崩溃对账与 Agent 会话续传」 |
| 需要人决策（如 forbidden path） | 处理原因后 `kc blocked-continue --issue <N>` |

### 显式非目标

- **调用记录自身不做停滞判定**：tracing 只描述"起了几次、每次谁在跑、跑成什么样"，不引入任何阈值，也不会因为读到缺口就自动重跑、自动换执行器或自动关 Issue。
- 不引入外部平台 / dashboard / OpenTelemetry，不做模型评分排名或自动选型，不采集完整提示词或任何密钥。

> 历史注记：本节原本还写着"**不设停滞阈值**"。Issue #256 之后，仓库加入了可配置的停滞监督
>（`[agent_runner.stall_supervisor]`，见下文）。它最初默认关闭；当前默认开启，可显式关闭。
> 监督器会在现场指纹冻结达到阈值后请求模型判断。调用记录仍然只观测，判定与处置由独立组件完成，
> 且每次处置前都要复核现场与进程所有权。

### 实现要点

- `core/use_cases/agent_invocation_tracing.py` 是唯一事实源：标记常量、闭集枚举、身份渲染、事件写入、时间线解读都在这里。
- 观测上下文用 `contextvars` 绑定（`bound_invocation_trace_context`），因此并行 daemon 的每个 worker 各有一份，天然隔离；未绑定时所有函数整体 no-op。
- 账本能力用鸭子类型探测（`resolve_invocation_store` 检查 `append_invocation_event` / `list_invocation_events`），不给既有构造器加参数，观测不泄漏进业务调用链。
- `start_invocation` / `finish_invocation` 在 `run_agent_once._invoke` 的 try/except 两侧成对调用，异常原样上抛，不改变失败语义。
- 执行器自报模型由输出协议解析（`infrastructure/agent_stream_usage.py` 的 `extract_reported_model_event` / `parse_reported_model_from_plain_stdout`），只认事件顶层的 `model` 字符串。

## 原生执行器入口与按需项目预览（`kc session` / `kc preview`）

用户在终端里要的是"把这一轮的对话交给 provider"，不是再学一套 KC 子命令。因此 TTY 下直接敲 `kc` 就是原生执行器入口：KC 只负责**选执行器、核对随包 operator skill、投递 bootstrap、然后把终端整个交出去**，不接管对话、不改权限策略、也不擅自启动项目服务。原有的 Keda REPL（KC 解释输出并按白名单执行子命令）仍在 `kc repl`，两者是不同风险面的两种形态，配置表也刻意分开（`[agent_session]` vs `[agent_runner.repl]`）。

裸 `kc` 的机器级默认值写在 KedaCode 全局 `config.toml`（默认 `~/.kedacode/config.toml`）的顶层 `[agent_session]` 中；仓库 `.kedacode.toml` 可按仓库覆盖。`kc --agent <name>` 只覆盖当前这次启动，不会写配置。比如要让所有仓库的裸 `kc` 默认进入 Codex，在全局配置中写：

```toml
[agent_session]
default_agent = "codex"
```

### 入口路由与退出码

| 场景 | 行为 |
|---|---|
| TTY 下裸 `kc` | 等价于 `kc session`：解析 `[agent_session].default_agent`（仓库覆写优先于机器级默认），起该 agent 的 `interactive` profile，stdio / 信号 / **退出码原样转发** |
| 非 TTY（管道、CI）下裸 `kc` | 打印帮助并以 **1** 退出——把包装层的非零退出码吞成 0，会让脚本把失败当成功 |
| `kc --help` / 显式子命令 | 照常走 Typer，不被入口回调拦截 |
| `kc session --agent <name>` | 覆盖默认执行器；该 agent 必须声明 `interactive` profile，否则 fail-fast 报错而不是回退 |

若随包 operator Skill 与用户已安装版本不一致，原生入口会保留用户文件并在启动 provider 前报错。先由用户明确处理冲突，再开启新会话；入口不会把冲突内容当作已核验的 KedaCode 操作指引。

执行器退出码是"这一轮成不成"的唯一事实源：`_run_typer_command("session", ...)` 直接返回 provider 的码，包装层不再重新解释。`prompt_delivery` 由 profile 声明（claude 用 `--append-system-prompt`，codex 的交互形态没有可核实的 bootstrap 通道，因此是 `none`——不投递，也不假装投递），**空提示词不占 argv 位置**，避免 provider 收到一条凭空多出来的空消息。

### 按需项目预览：`kc preview start|status|stop`

> **Windows**：本能力依赖 POSIX 进程组，Windows 原生不支持（入口会直接报错）。支持范围见[安装指南](../getting-started/installation.md#windows)。

预览只在用户于执行器对话里明确要求时才启动，由 `kc preview` 承载，启动前不占用任何端口。

| 命令 | 语义 |
|---|---|
| `kc preview start` | 起仓库的 dev server：配置里有 `[agent_session.preview].argv` 就用它，否则走"仓库唯一候选 + 用户显式确认"路径；地址必须是回环地址、可连通且监听 socket 属于本次启动的进程树/进程组，才报 ready |
| `kc preview status` | 只读：受管进程状态与回环 URL |
| `kc preview stop` | 只终止 KC 预览注册表中身份可复核的进程组，**绝不**杀陌生进程 |

安全边界是刻意的：

- `argv` 必须是**精确参数数组**（如 `["npm", "run", "dev"]`），KC 不经 `sh -c`，因此不存在"把仓库里的字符串当脚本执行"这条路径；空字符串元素在配置加载期就报错。
- `ready_url` 的主机必须属于回环闭集（`localhost` / `127.0.0.1` / `::1` 等），非回环主机是**加载期错误**，不静默接受；进程自报地址同样要过回环校验（`require_loopback_preview_url`）。TCP 可连通还不够：监听 socket 必须属于本次白名单命令的进程树且仍留在受管进程组中，避免把端口上既有的陌生服务误报为预览。
- 一个仓库同时只有一个受管预览进程：跨进程锁串行化 `start` 与 `stop`；注册表的固定键与解析后的仓库路径必须匹配当前目标，复制到其他仓库的记录按 owner 未知交班。注册表里还活着时 `start` 不再起第二个，而是回报既有 pid / 进程组 / URL，并指名先跑 `kc preview stop`。损坏、不可读、版本未知或仓库归属不符的注册表不覆盖、不启动、不发送信号；确认陈旧（pid 不在）的本仓可读记录才清理后按新启动处理。进程组在 stop 信号到达前自然退出时按已退出处理并清理本仓记录。
- 隧道（autossh 之类）、外部预览平台、以及任何"用 LLM 猜用户是否想要预览"的自动触发都不是本特性的范围——没有常驻进程、没有额外凭据，需要预览时由人显式说一声。

配置项与默认值见 [配置指南](configuration.md) 的「Agent Session 原生入口与预览配置」。

## 停滞监督（Stall Supervisor）

daemon 里一个 writer 卡住时，现状是"没人知道"：日志还在，进程还活着，队列里的 Issue 停在 `agent/running`。停滞监督把这件事变成**可选的、每次处置都要复核所有权的**闭环：到点了先问一次模型"这是长时间思考还是真停滞"，只有拿到可取消的结论、且现场与归属都没变，才终止那个进程组，然后走既有的失败分类与恢复阶梯。

默认开启。活跃 attempt 每 30 分钟巡检；现场冻结达到阈值后才调用只读诊断模型，并可能终止一个
正在写代码的子进程。需要停用时，在配置中显式设置 `enabled = false`。

### 配置

`[agent_runner.stall_supervisor]`（全部键见配置指南；`enabled=false` 时一次模型都不调用，执行与恢复行为与本特性之前逐字节一致）：

| 键 | 默认 | 说明 |
|---|---|---|
| `enabled` | `true` | 总开关 |
| `check_interval_seconds` | `1800` | 巡检周期，必须为正 |
| `stalled_after_seconds` | `1800` | 现场指纹冻结多久才算疑似停滞，必须为正 |
| `agent` | `"auto"` | 诊断用哪个 agent；其 `generate` profile 必须声明 `read_only_enforced = true`（由 CLI 强制只读），否则监督器自我禁用 |
| `diagnosis_timeout_seconds` | `600` | 单次诊断调用上限 |
| `diagnosis_inactivity_timeout_seconds` | `300` | 诊断调用的静默上限 |

只监督**带 Issue 身份、且属于 run 类 profile** 的调用；没有 Issue 身份的调用（如 `kc ask`、deliberation）不挂观察线程。

`read_only = true` 只是**声明**，不是保证：`claude -p --dangerously-skip-permissions` 同样可以声明只读，CLI 却不会拦住写文件。诊断与 writer 跑在同一个工作区，所以监督器只认 `read_only_enforced = true`——argv 里带 provider 自己的只读沙箱或禁工具开关（内置值里只有 codex 的 `--sandbox read-only`、pi 的 `--no-tools` 与 dsh 的 `--permission-mode read-only`）。在配置里覆盖了某个 profile 的 `args` / `tail_args` / `expand` 后，内置的强制声明不再继承，需要重新显式声明。claude、kimi、codebuddy 默认没有这一档，`agent = "auto"` 解析到它们时监督器会记一条 warning 并停用，而不是拿声明当保证。

巡检用的 `git status` / `git diff` 都带 `--no-optional-locks`，不会和 writer 自己的 `git add` / `commit` 抢 `index.lock`。

### "有没有推进"用什么判断

现场指纹由 `build_progress_snapshot` 组装：`HEAD | branch | status 指纹 | diff 指纹 | 账本终态调用数 | 最近事件时间`。**stdout 刻意不在其中**——一个反复打印同样错误的循环看起来在动，实际没推进；反过来长思考期间没有输出也不等于停。签名不变才算疑似停滞。

### 一次停滞的完整链路

1. 观察线程（daemon）按 `check_interval_seconds` 采样；签名一变就重置锚点。
2. 冻结超过 `stalled_after_seconds` → 起一次只读诊断（`generate` profile，提示词里给了现场指纹与判定口径），审计行落 `[kc-stall-diagnosis]`。同一个停滞窗口至多问一次；**诊断调用本身失败**（网络 / CLI 抖动）不算结论，窗口保留、下个周期再问。
3. 解析结论。只有 `stalled` 可触发处置，且必须同时给出摘要与支撑证据；`blocked` / `uncertain` 只交班（`[kc-stall-handoff]`），不写入也不终止。
4. 处置前复核三件事：被监督调用仍活着、现场签名与诊断时一致、`probe_live_attempt` 确认这个 attempt  owns 那批 PID。任一项不成立 → 只交班。
5. 全部成立 → `cancel_live_attempt` 终止该进程组，`[kc-stall-cancel]` 记账，抛 `AgentStallCancelledError`。
6. 该异常流进**既有**的 `classify_failure` → 恢复阶梯 → 既有门禁。监督器不新增恢复路径，也不改写标签。

排查时直接 `grep '\[kc-stall-' <per-Issue 日志>`；审计行在调用线程里补写一遍，因此按 Issue 过滤就能看到监督器的每一步判断（含"为什么没动手"）。

### 结论协议：三个字段，形态容错，闭集不变

模型必须最后三行逐字给出：

```text
STALL_VERDICT: progress | blocked | stalled | uncertain
STALL_SUMMARY: 不超过 120 字的中文摘要，会原样交给下一轮 recovery
STALL_EVIDENCE: 一条支撑事实；事实多时可以重复这一行
```

`parse_supervisor_verdict` 认识的是**协议字段**，不是某一种排版：中英文键名别名、markdown 强调/列表/表格行、代码围栏与 JSON 写法、取值换行续写、以及 provider 在三个字段之外追加的额外字段（`理由` / `风险` / `建议`）都按字面读或忽略；同名槽位以**最后一条**为准（提示词写明结论放在最后三行）。提示词模板自身被原样回声的"选项罗列"行会被跳过，否则一次复读模板就足以把结论读歪。

容错只到"读法"为止，取值仍必须落进闭集：`stalled` 缺少摘要或证据一律降级为 `uncertain`。一个拼错的单词不该获得"可以杀进程"的权力，从自由文本里"读出来"的结论更不该。

这两条边界各对应一个线上误报（`tasks/pending/` 里那份 P2 报告）：追加字段导致解析失败、以及三个字段都在却仍判 `uncertain`，两者都表现为"停滞了却不会自动续跑"。回归见 `tests/test_agent_runner_stall_supervision.py`，多模型实探针见 `scripts/diagnostics/stall_verdict_multi_model_probe.py`。

## Agent Runner Monitoring Dashboard

Dashboard 路由 `/app/dashboard`（即 `frontend-public/app/(app)/app/dashboard/page.tsx`）展示 Agent Runner 的监控视图。运维者打开 Web 就能看到当前队列、PR 状态、事件时间线和异常。监控 API 本身保持只读；写操作（重试 failed、继续 blocked、启停 runner 进程等）由独立的管理终端 API 承载，见下文「Agent Runner 统一管理终端（Operations Console）」一节。

> 历史注记：监控面板最初按"只读、无数据库、无进程管理"交付
> （`tasks/archive/20260524-162356-prd-agent-runner-operations-console.md`）。
> 这三条约束已被统一管理终端 PRD 显式取代。

### 端点

监控面板复用两个只读 API：

- `GET /api/v1/agent-runner/overview` — 按仓库返回健康、队列统计、Issue 摘要、最近事件和异常计数。这是**实时扫描**口径（现场调 `gh`），供显式请求使用。
- `GET /api/v1/agent-runner/issues/{issue_number}` — 单个 Issue 的 label、PR context、worktree 状态、event timeline、anomalies 和建议 CLI 命令。可选 `repo_id` 查询参数把查找限定在该仓库：Issue 编号跨仓库会撞号，不带参数时后端按 registry 顺序返回**第一个**带该编号的仓库的快照，Dashboard 因此始终带上点击的那个仓库。

Dashboard 首屏与轮询读的是第三个端点，见下节：

- `GET /api/v1/agent-runner/overview/snapshots` — 读取本地持久化快照，不触发任何 GitHub 调用。

这些端点都只读，不暴露任何修改 GitHub label、comment、PR 或 worktree 的能力。

### 本地快照与后台定时同步

Dashboard 的数据源是**本地快照**而不是现场扫描：打开页面先读 `GET /overview/snapshots`，
数据来自 `~/.kedacode/console.db` 的 `monitoring_snapshots` 表（每个仓库一行，存整份
per-repo overview JSON 与 `scanned_at`），因此即使 `gh` 慢或断网也能秒开并继续
显示最近一次同步的结果。页面每 15 秒轻量轮询一次该端点，后台同步一写回界面就自动跟上。

快照由一个后台同步循环维护：

- 循环由 `kc console` 的 FastAPI lifespan 启动与回收（进程内唯一），导入路由模块不会产生任何线程。
- 每个周期对当前启用仓库做一次全量扫描（仍走 `GET /overview` 的同一套构建逻辑），把**已经构建好的** payload 直接写回快照，不为写库重复扫描。
- 两次全量扫描之间，调度器每 20 秒对**活跃任务**做一次 ETag 条件轮询：对每个活跃 Issue 及其关联 PR head 的 check-runs 发带 `If-None-Match` 的条件请求，`304` 不消耗 GitHub 限流配额；任一目标变化时只对该 Issue 触发一次定向刷新（等同于卡片上的「同步此任务」），不做全仓扫描。首次见到的目标只记录 ETag、不触发刷新。该短轮询同样受自动同步开关约束，关闭后不再运行。活跃态按标签**字面量** `agent/running` / `agent/supervising` 判定，不读取仓库自定义的标签名；每轮最多探测 20 个目标（按快照顺序截断），超出部分该轮不轮询；20 秒间隔固定、不可配置（与 `sync_interval_seconds` 无关）。自定义了 running / supervising 标签名的仓库不会命中该轮询，只能靠全仓周期同步。
- 同一仓库同一时刻只允许一次扫描：周期同步与手动远端同步共用一个按仓库协调器，不同仓库可并行。
- 全新环境没有快照时，由后端幂等触发一次首扫，前端只显示"尚未同步/正在同步"并轮询结果，不会重复创建扫描任务。
- 同步或写库失败时保留该仓库的旧快照、其余仓库照常更新，失败进入 job/批次状态并记日志，不伪装成刷新成功。
- 已从 registry 删除或禁用的仓库即使仍有历史快照行，也不会重新出现在页面上。

页面上可以看到"上次同步"时间（取各仓库快照 `scanned_at` 的最大值）与当前生效的
"每 N 分钟"间隔，点击"同步设置"可内联展开设置面板：开关自动同步、在 5/15/30/60
分钟之间调整间隔。设置保存在同一个
本地库的 `monitor_settings` 表里（运行时覆盖值），改完立即生效并在进程重启后保持；
没有保存过时回落到配置项 `[agent_runner.console].monitor_sync_interval_seconds`。
对应 API：

```text
GET    /api/v1/agent-runner/console/monitor/settings
PATCH  /api/v1/agent-runner/console/monitor/settings   {sync_enabled, sync_interval_seconds}
```

`sync_interval_seconds` 合法区间为 300–3600 秒（5 分钟下限），两个字段都必填。下限不是
随手取的：每轮同步包含队列、评论、关联 PR 与检查状态等多次 GitHub REST 查询，实际调用量随
Issue 数量、关联 PR、分页和重试变化，并与 daemon 和其他 kc 操作共享 API 配额。20 秒活跃任务
轮询走条件请求，未变化时 `304` 不耗配额，但变化的目标会触发真实 REST 读取，估算配额时须计入。全仓扫描写库时还会对**已脱离快照**、且本机近 14 天最近一次运行仍是 failed / blocked 的 Issue 逐个读一次 GitHub Issue 状态（数量只受这类 Issue 数量限制，**不受扫描表里「最多补扫 20 个」约束**），估算配额时同样须计入。保存成功后后端立即唤醒
调度循环，按新间隔重算下一次运行时间；关闭自动同步后不再有任何后台扫描，手动远端同步仍可用。
这份设置是全局的：它同时约束 Dashboard 概览与 Backlog 列表两条后台同步循环
（见「Backlog（待办队列）→ 本地快照与后台刷新」），两条循环共享设置但各自独立调度。

### 「立即远端同步」的请求链与数据范围

值守看板与仓库监控共用同一个「立即远端同步」入口；当前显示哪种视图不改变扫描范围。
点击后，前端请求 `GET /api/v1/agent-runner/overview/per-repo`，后端重新读取仓库配置，
为当前启用且路径可访问的各仓库创建后台 job。同仓库已有扫描时复用正在执行的扫描。

每个仓库的扫描包含以下读取：

| 来源 | 读取范围 | 用途 |
| --- | --- | --- |
| GitHub 队列 Issue | 按配置的 ready、running、supervising、review、failed、blocked 六类标签分别查询开放 Issue，每类最多 30 条，再按编号去重；包含编号、标题、链接、正文、标签和状态 | 队列统计与 Issue 监控 |
| GitHub Issue 评论 | 对每个队列 Issue 读取评论正文 | 解析事件时间线、最新事件与关联 PR 分支 |
| GitHub PR | 评论能解析出 PR 分支时，先按该分支查询开放 PR；开放 PR 不存在时回退查询已合并 PR，并按编号补全上下文 | PR 链接、分支、head/base SHA、草稿状态与可合并性等；Issue 未关闭时仍保留已合并 PR 入口 |
| GitHub CI 检查 | 找到 PR 且取得 head SHA 时，查询该提交的 check-runs 和 commit status | 汇总检查状态 |
| 本地运行 / 生命周期账本与 GitHub 历史 Issue | 收集近 7 天运行记录和未收口生命周期记录里的 Issue 编号，按仓库去重后最多补扫 20 个；运行记录源先按 Issue 编号折叠为每个 Issue 最近一条，避免重复重试占满名额；对不在当前队列中的编号逐个查询当前 Issue | 补齐已关闭或已移出队列的任务状态；未收口生命周期记录即使没有对应运行记录也会被补扫；这些 Issue 只取基本状态，不再查评论、PR 或工作树 |
| 本地工作树 | 对每个队列 Issue 执行配置的工作树路径命令；工作树存在时读取分支、HEAD 与 `git status --porcelain`，失败或分支不符时可能提前结束 | 工作树存在性、分支及未提交修改状态 |
| 本地仓库健康 | `gh --version`、仓库目录存在性、`git remote get-url <remote>` | CLI 可用性与仓库配置健康 |

后端由这些数据计算异常和队列计数，将同一份构建结果写入本地快照，不为保存快照再次扫描。
一个仓库内最多并行构建 5 个队列 Issue 的完整监控快照。
同一仓库的一轮扫描内，相同 head 分支的 PR 上下文（含 CI）只读取一次；下一轮重新读取。
评论、工作树与运行中的 CI 不跨轮缓存。健康命令的成功结果缓存 5 分钟：
`gh --version` 在进程内共享，remote 按仓库路径及 remote 名隔离；仓库目录仍实时检查。
因此安装/移除 gh 或修改 remote 后，健康标记最多延迟 5 分钟更新，重启服务会清空缓存。

前端通过 `GET /api/v1/agent-runner/overview/jobs/{job_id}` 轮询任务状态，每个被轮询的
job 约每 5 秒查一次，同时最多轮询 3 个 job；这个限制只约束前端轮询，不是后端扫描仓库数的上限。
同步期间保留旧数据，所有 job 结束后重新读取 `GET /api/v1/agent-runner/overview/snapshots`，
立即展示已写入的快照。页面原有的每 15 秒本地快照与运行摘要轮询也继续执行。

扫描结束后，前端还会请求 `GET /api/v1/agent-runner/console/stats/overview` 更新完成度统计。
该接口有独立的 120 秒缓存，同一缓存键的并发请求共享一次构建；缓存失效时按工作流标签重新查询开放及已关闭的 Issue，计算总数、
完成数、失败数、阻塞数和完成率，**并不直接复用刚生成的监控快照**，因此可能产生额外 GitHub 查询。

一次刷新不是一次 GitHub 请求：主扫描包含每仓库六类标签查询、每个队列 Issue 的评论、
按条件查询的 PR 与 CI、队列外近期 Issue 状态补查，以及缓存失效时的完成度统计。
分页、重试和客户端辅助请求也可能增加实际调用量。刷新只观测数据并保存本地快照，不启动 Agent，
不修改 GitHub 标签、评论、PR 或工作树。按钮倒计时表示下一次后台同步；手动远端同步可提前触发扫描。

源码定位：`frontend-public/app/(app)/app/dashboard/page.tsx` 的 `handleRefreshAll`；
`src/backend/api/routes/agent_runner.py` 的 `_run_overview_job`、`_scan_repository_and_persist`
与 `_recent_tracked_issue_numbers`；`src/backend/core/use_cases/agent_runner_monitor.py` 的
`build_repository_overview`、`build_issue_snapshot`；`src/backend/core/use_cases/console_stats.py`
的 `build_completion_stats`。

### 值守看板与桌面小窗 {#runtime-dashboard-status}

内置交付图返工或接续时，若旧版摘要只因缺少空的 `run_budget` 字段而不同，Runner 会在核对完整定义后沿用原运行，保留原节点记录。节点、连线或预算确有变化时仍会停止接续。

任务详情区分**当前 Issue 状态**与**历史运行记录**。即使标签仍为 `agent/ready`，同一工单的本机交付主图有唯一活动认领、存活进程和执行中节点时，看板显示「运行中」。恢复账本要求人工处理时显示「待核对」，请先检查仓库内的 `.agent-runner/recovery/issue-<编号>.md`，确认未完成的外部操作，避免重复写入。

当前为 `agent/ready` 且没有上述执行或阻塞证据时，显示「等待 Runner 认领，本轮尚未开始」，
历史错误、运行时间、结构化调用与日志默认折叠，不自动读取历史调用或日志。展开后明确标注「上次运行失败原因」与「历史输出」；
历史输出只读取该 Issue 最近保存的日志文件一次，不轮询或自动跟随新尝试。失败、阻塞与暂缓任务默认展开最近运行，便于排查。
只有当前运行窗口尚未结束时，详情才展示实时输出并轮询调用。仓库、Issue、运行标识、开始/结束时间或状态变化时，
运行面板重新建立；日志缓冲不会沿用上一任务或上一运行窗口的内容。
待执行任务在列表、详情当前区域和桌面小窗中均不展示旧运行的阶段、结果、执行器、Preset、模型、耗时和开始时间；
旧阶段及其说明与这些运行信息一起保留在展开的历史记录中，不推测新一轮将从哪个阶段开始。
历史记录折叠时只保留查看入口，不展示上次运行结果；结果摘要和错误、阶段、耗时、日志一起在展开后显示。
账本关联先核对完整远端 Issue 身份（托管主机、owner/仓库路径、Issue 编号），再选择最近运行。
本机别名 `freshai` 与编号 `141` 相同，不代表 `owner-a/freshai#141` 和 `owner-b/freshai#141` 是同一任务。
已知别名复用时，其他仓库的运行、PRD 生命周期及无法确认归属的旧行不会补入当前任务；没有可信运行窗口时，
也不再按别名和编号补回旧 attempt、调用或本地证据。新执行的开始事件保存 Issue 完整地址，未结束的会话同样可确认归属。
旧记录保留在原账本中；缺少远端地址且未发现身份冲突的历史格式继续兼容，已知冲突时则不推测归属。

`/app/dashboard/` 的**默认视图**是任务值守看板（「仓库监控」仍保留原有的仓库卡片视图，
仓库级「跑一轮 / 复核一轮」和同步设置都在那一侧）。看板以紧凑表格按 Issue 运行列出
状态、来源（普通 / Loop）、仓库与 Issue 身份、完整标题与状态摘要、关联链接和可用的最近时间。
最近阶段、上次运行结果、执行器与耗时、开始时间和 Issue 标签默认显示在同一任务行的独立列中；表格标题区的「显示内容」可按需隐藏这些列。窄屏可横向滚动表格。状态与来源在对应列标题筛选，表格标题区可按仓库 / 编号 / Loop ID / 标题搜索；点击任务行从右侧打开详情，查看完整诊断。选中项复用既有的 Issue 增量日志与
调用账本端点。结构化调用默认展开，运行中每隔约 5 秒刷新，收起后停止查询。有生命周期或运行汇总提供该轮会话 ID 时，汇总落库前后都按同一个 ID 读取调用。旧记录仍支持按时间窗口查询。原始日志继续独立更新。
详情页顶部在阶段旁显示尚未记录结束事件的调用执行器和请求模型，或显示最近一次选择的执行器。
未结束调用标记来自调用账本，进程存活状态需另行确认。
结构化调用逐条显示执行器与模型。执行器自报和 KC 下发的模型分别标注来源。仅有工具默认配置快照时标注为配置，缺少模型记录时提示无法确认。

### 刷新单个 Issue

终端或外部 Agent 修改标签、PR 草稿状态或完成合并后，可以只刷新对应的看板卡片。

```bash
kc monitor refresh --repo-id keda --issue 448 --pr 451
```

`--pr` 可省略。命令优先复用本机快照中已知的 PR，首次关联时可显式提供编号。命令对 GitHub 读取一次 Issue，并在 PR 已知时读取一次 PR 的状态，不查询 checks、评论或其他仓库。同一机器上同时请求相同 Issue 会共享已完成的观察。快照只在查询成功后更新。

看板可见时每 3 秒检查一次本地刷新版本，有变化才重读快照。这一步不访问 GitHub。Console 自己修改标签后直接复用现有的读回结果，更新本地卡片无需额外调用。全仓同步周期和全仓「上次同步」时间保持独立。扫描中到达的单 Issue 更新优先于该轮扫描的结果。

值守看板的任务抽屉和分栏详情顶部，上一项任务按钮左侧有「同步此任务」刷新图标。所有页签均可使用。同一次运行刷新时保留当前页签、滚动位置和选中的时间线节点。它调用 `POST /api/v1/agent-runner/repositories/{repo_id}/issues/{issue_number}/refresh`，复用 `kc monitor refresh` 的定向逻辑，只读取该 Issue 和快照中已知的关联 PR；成功后重读本地卡片和详情。多个刷新请求并发时，迟到的旧摘要不能覆盖新结果。远端同步失败与同步成功后本地摘要读取失败分别提示，两种情况均保留上次数据，不启动仓库扫描，也不改变全仓同步时间。

点击「立即远端同步」或等待周期同步时，Console 也会补查全仓扫描未覆盖、仍显示为开放状态的单条观察，并刷新其已知 PR。补查失败会保留该条旧观察，其他 Issue 仍可完成同步。

此外，`kc run` / `kc daemon` 每条 Issue 处理结束（无论成功、跳过、失败还是阻塞）与 `kc recover` 收尾结束时，只要当前进程已绑定 Console 存储，都会对该 Issue 再做一次定向刷新并覆盖本地单卡观察（读一次 Issue、快照中已知的 PR 状态与认领评论）。失败只记告警，不阻断主流程。这条路径由本机 CLI 进程直接写 `console.db`，与全仓同步周期和全仓「上次同步」时间无关，估算 GitHub 配额时须按每条处理过的 Issue 计入。


#### 验收清单图片地址 {#review-image-paths}

本地验收清单支持相对路径（以清单所在目录为基准，含 `../`）和执行机器上的绝对路径。
例如 `../../../.iar/evidence/screenshot.png` 可直接引用工作树中的截图。
本地图片经 Console 附件接口读取，解析后的文件必须位于注册仓库或当前任务关联的 worktree 内，
符号链接也按最终目标校验。Windows 使用执行机器的原生盘符路径。
HTTP/HTTPS 图片 URL 由浏览器直接加载，保留 URL 的查询参数；可访问性由浏览器网络和图片服务权限决定。
证据分支和自动生成的本地附件索引继续使用同目录文件名。

任务行的 **Review** 按钮打开证据目录中的 `human-review-checklist.md` 等人审页。尚无人审页但已有其他证据时，弹窗明确提示缺页、列出附件，并提供从已解析仓库与证据分支生成的 GitHub 入口。已确认缺页与远端读取失败分开呈现；远端失败时可从弹窗重试。点击正文中的
Issue、PR 等网页外链时，桌面端使用系统默认浏览器，网页端打开新标签页。**Video** 只播放
实际存在的视觉证据。无 PRD 的普通 Issue 默认在实现 prompt 中收到人审页交付要求，post-PR supervisor
在批准人工评审前检查页面是否与最终 PR 一致，缺失或过期时请求现有 repair 流程补齐，不新增硬门禁。
若 Issue 对交付形式有明确要求，执行 agent 应优先遵循该要求；当其与默认人审页约定冲突时，
supervisor 应检查 Issue 要求的交接内容，而不是仅因缺少默认人审页要求返工。
此约定不豁免 Issue 的 Realistic Validation 清单及其证据门禁；这类任务仍须遵守对应验证要求。
PR 链接优先指向开放 PR；开放 PR 不存在而关联 PR 已合并、Issue 因后续人工事项仍打开时，保留已合并
PR 的入口，不再把「没有开放 PR」误显示成「从未交付 PR」。

数据来源仍然只有已注册仓库的 Console 观测路径（快照 + 运行 / attempt / 生命周期三本账），
**不与托管进程日志混列**；任一来源读取失败只把该来源标为不可用，不会折叠成「没有任务」。
首屏任务摘要先读本地快照、账本和进程内证据分支索引；缺失或过期的分支索引在 HTTP 响应后
后台刷新，Review 按钮会在后续 15 秒轮询中补齐，不阻塞本地任务显示。
快照中的任务先按 Issue 是否关闭分桶：关闭 Issue 显示「已关闭」，open Issue 再按最近同步到的
状态标签分桶，关闭状态优先于残留标签。`agent/blocked` 显示为「阻塞」，`agent/failed` 显示为
「失败」；前者表示需要人工决策，后者表示本轮执行失败，两者应分别排查。「已完成」仅表示运行账本
记录了成功终态。快照未收录该 Issue 或缺少可判定的状态标签时，本地运行账本记录的失败会直接显示为「失败」，
无需等 GitHub 同步。本地账本记录了比上次失败和监控快照都更新的执行会话、**且该 Issue 仍在当前监控快照内**时，下一次刷新看板才显示「运行中」；快照未收录该 Issue 时保持账本终态（或「未知」）且不累计耗时。
旧版续跑可能仍带 `agent/ready`，也可能显示运行中却缺少工作流编号。看板会核对注册仓库、完整 Issue 地址和本机唯一的活动恢复主图。只有工作流认领与工作树锁指向同一存活进程，且没有更新的终态或远端执行者时，才按主图开始时间展示本次续跑和时间线。锁释放后重新按快照与账本判断。这个读取过程不会修改标签、补写历史或派发任务。

状态来源根据 Issue 关闭状态、当前监控标签或运行账本终态显示；阻塞任务优先显示最近一次阻塞型
`post_pr_supervisor` 动作（`request_human_input`、`repair_pr_branch`、`rebase_pr_branch`、
`resolve_conflict`）的事件摘要；缺少这类摘要时，回退显示远端最近一条 `## Agent Runner … Failed`
评论的一行摘要。Issue 带 `agent/failed` 而本机运行账本没有错误摘要时（典型是在另一台机器上失败），
看板从最近一条 `## Agent Runner … Failed` 评论取一行摘要作为失败原因：Realistic Validation 重执行失败时取门禁总述，
否则取代码块里最后一条错误行（如 `ModuleNotFoundError: …`、`error: failed to push …`）；本机账本已有错误摘要时以账本为准。监控异常类型单独放在
`anomaly_types`，不会替换状态来源，也不直接充当失败原因。失败任务若调用账本确认了失败的 Agent 调用，
阶段显示该调用所属的生命周期阶段；否则阶段优先采用最近一次 attempt 记录的失败环节，再回退到 Issue 时间线
最后一条阶段事件。阶段说明描述该环节的职责，例如
`post_pr_rework_requested` 显示为「PR 后返工请求」，表示 PR 检查后需要继续修改或同步分支；
任务详情抽屉内可上下滚动查看长失败日志，关闭按钮始终位于右上角。运行详情展示原始运行错误摘要。只有调用账本确认失败由 Agent 执行器调用导致时，才提供切换执行器续跑；
验证命令等确定性流程失败仍使用普通重试或现有修复入口。
快照未收录时，运行账本和未收口的生命周期账本只补充最近 7 天内开始的记录。超出窗口的未收口
记录不再作为当前运行任务计数，历史复盘仍使用统计页。

任务摘要接口读取失败时，看板区分「没有收到本机 Console 的 HTTP 响应」、HTTP 状态错误和未分类错误，
并提供重试与可展开的技术详情。若已有成功读取的摘要，页面保留任务卡并标注其生成时间（按浏览器本地时区）
及「可能已过期」；首屏读取失败则明确说明当前没有可用列表。接口成功但某个账本或监控快照不可用时，
看板说明具体来源与可能缺失的信息，不把它混成网络错误或「没有任务」。监控快照尚未就绪时可切换至
「仓库监控」查看同步状态。

「切换执行器续跑」是**一次性选择**：后端把「该 Issue 的该阶段改用哪个执行器」记成
一次性覆盖并把 Issue 放回 `agent/ready` 队列，Runner 认领时消费掉；覆盖的优先级
（高于阶段预设绑定，低于命令行 `--agent`）见
[生命周期 Agent 矩阵](lifecycle-agent-matrix.md#one-time-executor-override)。
重复提交同一次切换是**幂等**的：第一次已把 Issue 放回队列并写下覆盖，第二次只更新覆盖
内容、不再翻标签；只有既没有 `agent/failed` 标签、也没有待消费覆盖时才被拒绝（说明这个
Issue 已经不在"失败待续跑"状态）。界面在动作成功后显示"已排入续跑"并收起重复提交入口——
看板在下一次扫描前仍显示旧的失败态，没有这层提示时用户会以为没生效而反复点击。

看板上方的「开启独立窗口」入口通过 pywebview 打开一个临时紧凑窗口；该入口不负责菜单栏驻留。
macOS 菜单栏版需要从 `~/Applications/KedaCode.app` 启动，点击顶部图标展开状态，再用「固定悬浮」
保持为置顶窗口。构建、平台依赖、Console origin 约束与排查见
[macOS 菜单栏状态面板与独立桌面窗口](desktop-companion.md)。

### 异常检测

后端按以下规则对每个 Issue 推导异常，每条异常都带 `severity`、`message` 和 `suggested_cli`：

| 异常类型 | 触发条件 | severity | 推荐 CLI |
|---|---|---|---|
| `label_pr_mismatch` | 确认关联 PR 已是非草稿，Issue 标签仍不属于该仓库的监督、审核通过、阻塞或失败状态 | warning | — |
| `pr_dirty_in_review` | PR `mergeable_state` 为 dirty/conflicted 且 label 是 `agent/automated-review-passed` | error | `kc daemon`、`kc run --max-issues 1` |
| `dirty_worktree_mismatch` | worktree 有未提交变更但 label 不是 `agent/running` | warning | `kc run --dry-run`、`git status` |
| `event_label_mismatch` | 最新 `kc:event` phase 隐含的状态与当前 label 不一致 | warning | `kc labels sync` |

Overview 还会按 severity 汇总 `anomaly_count` 和 `anomaly_summary`（`warning` / `error`），并把 `has_anomaly` 标在对应 Issue 行上。

Runner 可以在独立校验和审核前创建 Draft PR。值守看板在链接旁显示「draft」，草稿或草稿状态未知时不触发 `label_pr_mismatch`。
Runner 完成发布交接后切换到监督，GitHub 的 PR 可以在等待合并队列期间继续保持草稿。
确认 PR 已转为 Ready 后若仍有标签不一致，告警会写明 PR 编号和当前 Issue 标签。

### 事件时间线

`GET /api/v1/agent-runner/issues/{issue_number}` 返回 `timeline`，按时间顺序列出所有 `<!-- kc:event ... -->` 标记，附带 phase、cycle、head SHA、PR branch、checks_state、mergeable、action 等字段；PR 后监督事件还包含人读 `summary`，供阻塞详情呈现人工处理原因。

### 建议 CLI 文本

监控 Issue 详情区会列出当前状态推荐的 `kc` 命令文本（如 `kc daemon`）。命令旁有**复制**按钮，但该详情区**不直接执行**恢复动作；管理终端的白名单操作见下一节。

### 显式非目标

监控 API（`/overview`、`/issues/{n}`）本身保持只读：

- 不暴露任何修改 label、comment、PR、worktree 的 API。
- 不执行任意 shell 命令、不能从 UI 改 label 或触发 agent。
- 不替代 `kc run` / `kc daemon` / `kc labels sync` 等恢复命令。
- Dashboard 展示的是本地快照（见「本地快照与后台定时同步」），不再每次进入页面现场扫描；但除快照表与同步设置表外不新增数据库表，也不引入 WebSocket 或独立调度服务；GitHub label/comment/PR 和本地 worktree 仍是事实来源。
- 不实现自动 rebase 冲突解决；冲突的 Issue 会带 `agent/blocked` 状态出现在监控面板，由人类决定下一步。

写操作统一收敛在管理终端 API（白名单动作 + 审计），见下一节。

## Agent Runner 统一管理终端（Operations Console）

管理终端把多项目的 Agent Runner 运维收敛到一个 Web 界面，页面：

| 页面 | 路由 | 能力 |
|---|---|---|
| Backlog | `/app/backlog` | **首屏落点**。左侧受管理仓库栏 + 右侧当前仓库的 PRD 队列（依赖图 / 时间轴 / 列表三视图） |
| 总览 | `/app/dashboard` | 队列监控 + 每仓库完成度摘要 + failed Issue 的普通重试或执行器切换续跑、blocked Issue 继续按钮 |
| 进程 | `/app/processes` | 启停每个仓库的 runner 进程，实时查看进程日志（offset 轮询） |
| 统计 | `/app/stats` | 默认按 Issue 查看期间执行、Token 与当前价格估算；另有仓库状态、用量趋势、模型计价视图，并保留 Agent 表现与 PRD 生命周期分析 |

统计页将无法关联到期间执行的调用单独披露，不分摊到 Issue；有已记录 Token 的未关联调用仍计入模型计价覆盖率。价格缺失或 usage 不完整时，估价保留未知或部分计价状态。
| 项目 | `/app/repositories` | 仓库 registry 列表 / 添加 / 启停（写回 `config.toml`）+ 审计日志 |
| 想法 | `/app/ideas` | 跨项目想法采集、AI 总结、PRD 草稿人审 |

全局配色可从左侧导航顶部的「主题」菜单选择「浅色」「深色」或「跟随系统」；首次访问默认浅色，选择会保存在当前浏览器。

### 首屏默认仓库（当前项目）

管理终端是多仓库面板，但在哪个仓库目录敲 `kc console`，打开就应该落在**那个
仓库**上，而不是 registry 声明顺序最靠前的那个。首屏选仓库的优先级：

1. **console 进程 cwd 匹配到的仓库** —— 后端把 cwd 归一到 git 仓库根，再去
   registry 匹配；只有唯一命中且启用的条目才算数。在 `~/code/keda` 敲
   `kc console` 就选中 `keda`，`cd` 到别的仓库再敲就切到那个仓库。
2. **上次手动选择的仓库**（localStorage `iar.console.lastRepoId`）—— cwd 不在
   git 仓库内、或所在仓库没登记进 registry 时的记忆兜底。
3. **registry 里第一个启用的条目** —— 以上都拿不到时的最终兜底。

落在 enabled 列表之外的候选一律忽略：停用或已移出 registry 的仓库不会成为首屏
默认目标。

后端侧推断在 `backend.core.use_cases.console_context.resolve_console_context`，
经`GET /api/v1/agent-runner/console/context` 暴露；前端侧三个带仓库选择的页面
（Backlog / 进程 / 想法）共用 `frontend-public/lib/console-repository-selection.ts`
的 `useRepositorySelection`，不再各自实现一套优先级。

该端点用 `status` 字段表达落空原因（`not_git_repo` / `not_registered` /
`disabled` / `ambiguous`），**不返回 4xx** —— cwd 匹配不上是正常状态，不是故障。

### 启动方式（`kc console`）

管理终端的前端静态产物随 wheel 打包。装好 `kc` 后在任意目录一条命令即可启动，无需 clone keda、无需 Node / pnpm / just：

```bash
# 启动 API + 内置面板并自动打开浏览器（前台运行）
kc console

# 指定端口（省略时先复用已在运行的实例，没有则在 [agent_runner.console].port 起自动挑选空闲端口）
kc console --port 8600

# 只启动服务，不自动开浏览器
kc console --no-browser

# 源码目录缺少面板产物、且本次只需要 API 时
kc console --api-only --no-browser
```

- 服务固定监听 `127.0.0.1`（见下文信任边界）；端口缺省值来自
  `config.toml` 的 `[agent_runner.console].port`，被占用时自动顺延挑选
  空闲端口，显式指定的端口不顺延。
- **重复调用不会起第二个实例**：启动前先在候选端口上探测是否已有 console 在
  服务（打开发端自带的版本端点，认得出才算命中，本机其它占端口的服务不会被
  误认），命中就只打开它当前监听的 URL 并退出。因此关掉浏览器后想再看面板，
  直接再跑一次 `kc console`，不需要先停掉服务；同理，现有实例当初因端口占用
  顺延到过别的端口，再次调用也会找回它，而不是在缺省端口新开一个。
  要并行跑第二个 console（例如另一套状态目录）就显式指定一个空闲 `--port`；
  显式端口被**非 console** 的服务占用时仍按原样报错退出。
- macOS/Linux 允许复用关闭后仍有 `TIME_WAIT` 连接的端口，但正在监听的服务仍算占用，
  包括监听 `0.0.0.0` 的服务。Windows 保持原有端口探测行为。
- 复用现有实例时 `--no-browser` 依旧有效：只打印 URL、不拉起浏览器，适合脚本
  里取 URL 或配合 SSH 端口转发（`ssh -L 8313:127.0.0.1:8313 <host>`）。
- 源码开发模式缺少静态面板产物（整个目录不在，或目录在但缺 `index.html`
  这类只同步了一半的残缺产物）时，默认 `kc console` 会在监听前报错退出。
  在仓库根目录运行 `just console-sync` 构建并同步 `frontend-public` 产物，
  或安装内置静态产物的发布 wheel。若产物不可用但仍需启动 API，可显式运行
  `kc console --api-only`；此时服务会正常提供 API，但 `/` 返回 404。产物完整时，
  该选项仍按默认行为挂载面板。库模式（直接 `import backend.api.app` 或自行起
  uvicorn）不走强校验，只在 import 时记一条 warning。
  前后端并行开发仍可沿用 `just run` / `pnpm --filter frontend-public dev`。
- `frontend-public/next.config.ts` 将 Turbopack 根目录固定到当前仓库根目录；在嵌套 worktree
  中启动前端时，避免自动发现外层主仓库并扫描无关文件。
- 面板与 API 同源，开发代理仅在 `frontend-public dev` 模式生效。
- 改后端路由后必须**重启** `kc console` 才生效；`just console-sync` 只替换
  静态前端产物，不重载后端代码。注意复用逻辑发生在这次重启之前——旧版本进程
  仍在监听时，新装的 `kc console` 只会重开浏览器而不会把它换成新代码，需要先
  停掉旧实例。

### 信任边界与白名单动作

管理终端按**本机单用户部署**信任边界运行：`/api/auth/*` 返回固定的
本地 operator 会话，不做真实认证。所有写操作只能映射到硬编码白名单
动作，后端从枚举构建命令参数，**永不接受 UI 传入的原始命令字符串**：

监听回环不等于只有本人能访问——浏览器里的任意网页都能向 `127.0.0.1` 发请求。
因此到达回环地址的请求在进入路由前要过来源守卫
（`backend.api.loopback_request_guard`），不通过返回 `403`：

- `Host` 头必须是回环主机名（`127.0.0.1` / `localhost` / `::1`），挡住 DNS rebinding；
- 写请求（`GET` / `HEAD` / `OPTIONS` 之外）的 `Origin`（缺失或为 `null` 时看 `Referer`）
  必须是回环来源，挡住跨站写请求。两个头都没有的请求视为 `curl`、`kc` CLI 等
  非浏览器客户端，照常放行。

守卫只管回环连接。同机反向代理若把外部域名的 `Host` 原样转发到 `127.0.0.1` 会被拒绝，
远程访问请用上文的 SSH 端口转发；容器端口映射等经网卡地址进来的连接不在守卫范围内，
那类部署没有任何认证，访问控制必须由外层网络边界负责。

| 动作 | 语义 |
|---|---|
| `start_daemon` | 为某仓库启动主 runner 进程（同仓库同类型只允许一个） |
| `run_once` | 启动一次性 `kc run` 托管子进程（dashboard 仓库卡片「跑一轮」，可在「进程」页看日志与停止，**不产生常驻 daemon**） |
| `stop_process` | SIGTERM 停止托管进程，超时升级 SIGKILL |
| `retry_failed` | 把 failed Issue 的 label 翻转回 ready（与手工操作等价） |
| `retry_failed_with_executor` | 仅管理终端提供：最近一次运行的调用账本确认 Agent 执行器调用失败后，按失败阶段选择另一个已安装的 run 执行器续跑；阶段覆盖保存在本机 SQLite，Runner 成功认领 Issue 后消费一次。确定性验证失败和调用账本无法确认执行器失败的情况不提供此动作；CLI 当前没有等价的一次性阶段覆盖入口 |
| `recover_failed_publish` | 复用 CLI `kc recover` 的既有恢复用例，把发布失败的 Issue 重新推 PR（不可恢复时返回明确失败） |
| `blocked_continue` | 启动一次性 `kc blocked-continue` 托管子进程 |
| `enqueue_ready` | backlog「加入就绪」：无关联 Issue 时建 Issue、随后打 `agent/ready`，**绝不启动 runner**（队列资格交给 autopilot） |
| `update_issue_labels` | Issue 详情页在**已同步标准标签集内**增删标签（见下「Issue 标签的网页编辑」） |
| `create_issue_from_prompt` | backlog「一句话建 Issue」：经 CLI 同款 from-prompt 用例开一条无 PRD 的 Issue，建完停在未入队态 |
| `registry_add` / `registry_set_enabled` | registry 写回（路径必须存在、为 git 仓库，且未被其他 repo_id 占用） |
| `registry_remove` | 停该仓库常驻进程后删除 registry 条目；只删注册，不删本地仓库目录 |

控制台中的启动、停止、仓库变更等确认操作，在 KedaCode 桌面端通过系统对话框呈现，网页端使用浏览器确认框。取消确认不会发送操作请求。

失败 Issue 详情会展示运行摘要与调用账本确认的失败阶段、执行器和错误原因。执行器切换续跑会重新排入 ready 队列，并在 Runner 认领后仅覆盖该阶段一次；任务已有提交或检查点仍由原有续跑流程复用。普通「重试」不设置执行器覆盖，继续沿用仓库默认路由。

故意不支持：任意 shell 命令、任意 label 编辑、PR merge、worktree 删除。
这些要么风险不可枚举（任意 shell），要么会绕过 workflow 状态机
（任意 label），要么属于必须人工签收的决策（merge）。

**标签编辑的例外**：网页允许增删，但**范围严格限定在 `kc labels sync` 同源的
标准标签集**（同一份 `standard_label_names` 定义，不存在第二份硬编码清单）；
集合外的标签（哪怕是拼错的 `agent/redy`）在写入前即被拒绝、GitHub 零变化，
网页也不创建新标签——确需新标签仍走终端 `kc labels sync`。写回一律以 GitHub 的
fresh read 结果作响应，因此页面状态与仓库实际状态不可能各说一套。

> **开放范围里含「机器会立即消费」的标签**（人工决定一时的呈递项，见 PRD
> `P1-FEAT-20261008-165241` 决定一）：白名单是同步集合的全量，不只是队列资格标签。
> `agent/running`、`agent/supervising`、`agent/failed`、`agent/waiting` 是被 claim /
> reclaim / 依赖判定读取的在途与等待状态——例如误打 `agent/running` 会让 daemon 跳过该
> Issue，且「加入就绪」对它永久返回 409；`agent/rework-prd`、`agent/deliberate` 会触发
> 重写 PRD 与多 agent 合议；`direct-pr` 选择发布档位；`validation/pending`、
> `validation/passed`、`validation/verifier-passed` 是验证门禁读取的人工 / verifier
> 签收信号。一次点击就能写出这些状态，因此它们被视作工作流操作而非「改个标签」；
> 收窄集合等于改需求，需要更小的口子请在终端用 `kc labels` 或按仓库调整配置。


所有写操作（含被拒绝的）都会写入审计日志，可在「项目」页或
`GET /api/v1/agent-runner/console/audit` 查看。Issue 侧同样如此：集合外标签写入、
非法 Issue 类型、被 core 拒绝的建 Issue 请求都会留下一条 `result="rejected"` 的审计，
detail 记录本次尝试想写的标签 / 类型与拒绝原因。

### 网页操作入口与对应端点（CLI 能力对齐）

管理终端补齐了一批原本只能在终端做的操作。每一项都映射到既有 CLI 语义或既有
core 用例，网页只是入口，不发明第二套执行规则：

| 入口（页面/位置） | 语义（对齐的 CLI/用例） | HTTP 端点 |
|---|---|---|
| dashboard 仓库卡片「跑一轮」 | 一次性 `kc run` 托管子进程 | `POST .../console/repositories/{repo_id}/actions`（`run_once`） |
| dashboard runner 状态条 | 读既有 status/health，探测失败降级展示 | `GET /api/v1/agent-runner/status`、`/health` |
| dashboard 仓库概览「监控中 / 全部」切换 | 全量列举 open Issue，标注是否已被监控收录 | `GET .../console/repositories/{repo_id}/issues` |
| Issue 详情标签面板（增删） | `kc labels sync` 同源标准集内编辑 | `GET` / `PUT .../console/repositories/{repo_id}/issues/{issue_number}/labels` |
| Issue 详情 failed 态「恢复发布」 | 复用 `kc recover` 的恢复用例 | `POST .../console/repositories/{repo_id}/issues/{issue_number}/actions`（`recover_failed_publish`） |
| backlog PRD「加入就绪」 | 建 Issue + 打 ready，绝不启动 runner | `POST /api/v1/agent-runner/backlog/prds/{encoded_path}/enqueue-ready`（无 `console` 段） |
| backlog「开始此 PRD」高级选项 | 快合、agent / 预设 / 模型 / 推理力度默认关闭；「此 PRD 完成后自动合并」将授权写入单 Issue 标签，不修改全局配置；直出 PR 不在其中（见下） | `POST /api/v1/agent-runner/backlog/prds/{encoded_path}/start`，`launch_options` 字段透传 |
| backlog「一句话建 Issue」 | CLI `kc issue create --from-prompt` 同一用例，`issue_type` 先过 `type/*` 标签纪律 | `POST .../console/repositories/{repo_id}/issues` |
| 高级选项 sheet 的候选下拉 | 只读列举该仓库的 agent 名单与预设名 | `GET .../console/repositories/{repo_id}/launch-options` |

要点：

- **启动选项的缺省契约不变**：不勾选任何高级选项时，序列化出的 `launch_options`
  折算成空 argv 片段，发出的 `kc run` 与引入该参数之前逐字节一致；`auto_merge_prd`
  是例外，它不进入 argv，而是在启动前持久化为该 Issue 的授权标签。
  非法组合在发起端即被拒绝，而不是在子进程里静默降级：既包括**选项自身**的规则（快合
  与直出 PR 互斥、模型/推理力度未带预设、取值不是单一 token），也包括 CLI 的**目标域**
  规则——队列级 `--all-ready` 不能配任何跳过闸门的旗标（`build_runner_argv` 直接拒绝），
  PRD-backed 目标不能配直出 PR（见下条）。
- **直出 PR 不进 PRD 启动入口**：CLI 的 `--direct-pr` 有一条**目标域**规则——目标 Issue
  带 PRD 锚点时硬性用法拒绝（PRD-backed Issue 必须过 PRD 交付门并归档 PRD）。backlog
  start 的目标按构造就是 PRD-backed Issue，因此该入口不暴露这个开关；请求体仍保留
  `direct_pr` 字段，带上它在动 Issue 之前就返回 400 并给出同款原因（`start_prd` 的
  目标域预检），不会留下「提示已开始、进程立刻退出」的半成品。直发档请按 CLI 用法
  作用于无 PRD 锚点的 Issue。
- **单 PRD 自动合并是独立选择**：勾选后，Backlog 为该 Issue 设置 `prd-auto-merge` 标签，
  再启动 runner。此项只跳过独立 verifier；Realistic Validation、仓库命令、PR checks 和
  分支保护照常。它要求 `autopilot.enabled = true`，但不要求打开全局 `safety.auto_merge`；
  它也不写回 PRD 的人工验收记录。
- **「一句话建 Issue」的类型受标签集合约束**：`issue_type` 会拼成 `type/<issue_type>`
  写进 GitHub，因此后端只接受该仓库 `kc labels sync` 已同步的 `type/*` 名（默认
  `feature` / `refactor` / `bug`），越界取值在调用用例之前被拒（400，GitHub 零变化），
  与 FR-5「网页不创建新标签」同一口径；CLI 侧同类输入由 argv 枚举挡住。
- **「加入就绪」不启动 runner**：它与「开始此 PRD」共用建 Issue / 打标签路径，
  唯一区别是最后不发 `kc run`；对运行中的 Issue 调用返回冲突，对已就绪的调用幂等。
  成功响应会立即把页面中的 PRD 状态更新为就绪；后台快照完成重扫后再与服务端状态对齐，
  不会让旧快照短暂把状态显示回「未开始」。
- **本次未改 `kc` CLI 表面**：以上都是新增 HTTP 入口，子命令 / 旗标 / 退出码 /
  机器输出零变化，随包 `kedacode-operator` skill 无需同步。

### 进程托管与多项目并发

管理终端按 `(repo_id, kind)` 托管 runner 子进程。**每个仓库一个
daemon 进程**即获得多项目并发——不同仓库的 Issue 同时执行，互不阻塞
（CLI 的 `kc daemon` 在 cwd 命中唯一已初始化注册仓时只监控该仓，未命中、未初始化或匹配多个时报错；显式 `--all` 时才监控所有 enabled registry entries，但在单个进程内串行轮询）。

- 子进程以 `start_new_session` 脱离后端进程组：后端重启不影响执行中
  的 runner；重启后从 pidfile registry（`~/.kedacode/processes.json`）复活
  记录并重新探活。
- 子进程以 `<kc> <command> --repo-id <id>` 启动，cwd 为**目标仓库自身
  路径**：托管的 daemon 必须在目标仓库内读取该仓的 `.kedacode` 状态与 git
  上下文；全局安装场景下 keda 项目根与目标仓库无关。
- 默认启动命令运行时解析：`kc console` 入口直接取 `sys.argv[0]`（与
  当前安装态完全同源），否则从 PATH 解析 `kc`，兜底 `uv run kc`（源码
  树内的 uv 项目场景）。可用 `[agent_runner.console] runner_command`
  显式覆盖。
- 进程 stdout/stderr 写入 `logs/agent-runner/processes/<repo_id>/`，
  面板通过 offset 轮询续读，无 WebSocket/SSE。

### 运行历史与按 Issue 成本统计

- **Stats 页面视图**：`/app/stats` 默认打开「按 Issue」。页面提供「仓库状态」「用量趋势」和
  「模型与计价」独立视图，并保留 Agent 表现、PRD 执行分析入口。账本可按 Issue 标题或编号搜索，
  按仓库、日期和 GitHub 当前状态筛选，按最近执行、估价、Token 或执行次数排序。展开行内详情可在
  「执行记录」和「模型用量」之间切换。
- **GitHub 当前状态**：`GET .../console/stats/issues` 读取仓库当前 workflow Issue 标签与开放/关闭状态，
  与所选日期范围无关。阻塞、失败标签优先于 GitHub closed 状态；closed 且无失败或阻塞标签的 Issue
  显示为已完成；其余已跟踪的开放 Issue 显示为进行中。GitHub 读取失败时状态显示为未知。仓库状态视图
  的状态数量可跳回该仓库和状态的 Issue 集合，期间没有运行的 Issue 仍会显示并标注「无期间数据」。
- **本机运行与调用账本**：同一接口从 Console SQLite 读取运行和 `invocation_finished` 调用记录，以
  `repo_id + issue_number` 汇总。页面先用 `include_github=false` 展示本机账本，再补齐 GitHub 状态及无期间数据的 Issue。
  期间按 UTC 日历日选择执行开始时间，开始时间落在范围内的失败尝试也计入；
  同一执行时间窗内的每次调用只计一次。没有可关联执行的调用不会摊到 Issue，并在账本中披露；有运行但
  没有有效 usage 的行仍保留。日期范围最多 365 天，运行历史最多读取 10,000 条；单个 Issue 最多读取
  500 条调用事件，达到上限时明细和估价会提示可能不完整。
- **期间切片和趋势**：开始、结束日期均为包含端点的 UTC 日期。用量趋势按执行开始日汇总，并与 Issue
  账本使用相同日期范围；点击趋势图中的日期可查看下方当天有执行的 Issue，顶部日期筛选可选择多日区间。Agent 表现和 PRD 生命周期分析也接收同一仓库与日期范围，
  不再仅用相对 `days` 推算边界。
- **费用估算**：调用模型身份沿用已有解析规则——执行器上报模型优先，其次请求模型，再使用可信的具体配置
  快照；无法确认时显示未识别模型。费用使用本机当前价格配置，不代表供应商账单，也不保留历史价格快照。
  有些模型已计价时显示已知金额并标注部分计价；Token 尚无可用价格时显示「暂无估价」；已保存的零单价
  仍按确认的 $0 显示。模型计价视图的覆盖率分母为账本中全部已记录 Token（包括未识别模型），缺少 usage
  的调用（包括未关联执行的调用）另行披露，不会被当作零 Token。跨 UTC 午夜完成的调用随其执行开始日
  计入，不在次日再次作为未关联用量统计。
- **历史趋势接口**：`GET .../console/stats/history` 仍提供按天聚合的本机运行趋势。运行记录仍保存执行时的
  Issue 标题和 URL；升级前的历史记录没有这两项快照。
- **历史口径（本地 SQLite）**：`run_once` 编排在每个 Issue 处理收尾时
  写入一条运行记录（outcome：completed / failed / blocked / deferred）。`deferred`
  表示 GitHub API 暂不可用，任务会等待恢复后重试，不计为代码失败。此外**监控同步**（全仓扫描写库）
  会为 GitHub 已关闭、且本机最近一条运行记录不是 `completed` / `closed` 的 Issue 追加一条回写记录：
  `trigger=monitor_sync`、`agent=github-sync`、耗时 0、起止时间都等于扫描时间；快照内已关闭且关联 PR
  已合并时 `outcome=completed`，其余（仅确认 Issue 关闭）`outcome=closed`。回写失败只记日志，不阻断快照持久化。
  CLI 直跑与面板托管共用 `~/.kedacode/console.db`（`history_db_path` 可配）。
  `GET .../console/stats/history` 返回按天聚合趋势。
- **执行器与调用归属**：运行详情可查看该 Issue 的运行时间、结果、触发方式、Agent、执行器与耗时，并打开单次 failed / blocked
  运行的失败详情。执行器列和调用时间线共用已持久化的调用会话，按实际调用开始顺序展示；
  执行器列折叠连续重复，保留切换后回切，自定义执行器显示保存时的名称。批量查询只读取当前展示
  的会话及旧记录的候选会话，其他轮次的大量事件不会挤掉当前运行的调用记录。旧记录没有会话 ID 时，仅在候选会话能唯一归属时展示。只发生在交接秒、又缺少归属证据的调用显示「未记录」。
- **运行详情**：结果、失败阶段与面向人的失败解释优先展示；原始错误日志收在可展开区域。
  例如 GitHub 因远端分支更新而拒绝推送时，详情会说明这是推送阶段失败，并建议先整合远端提交，
  并明确区分「Agent 进程正常退出」与「整次运行失败」：前者只描述单次 Agent 调用，后者包含
  后续推送等交付步骤。Agent 调用时间线按开始时间排列，逐次展示阶段、
  执行器、调用结果、开始/结束时间与耗时；模型名称会说明是 KC 实际下发还是执行器上报。
  未保存的模型或生命周期数据会明确标记为未知，不用总耗时推算。重试与阶段统计作为技术明细折叠展示。
  详情顶部也显示任务标题与 GitHub Issue 链接；没有快照的旧记录会明确显示标题或链接未记录。
  尝试详情按运行窗口读取 SQLite 的 `attempt_records`。v18 起运行记录保存
  `agent_invocation_events` 的调用会话 ID；同一秒交接的运行也能独立查询。旧记录按整次会话核对
  时间范围。只有能确定已在边界前创建的会话，才会把结束所在秒内开始的调用归入旧记录。
  没有调用数据或旧数据无法确定唯一归属时显示「未记录」。
  既有尝试的阶段耗时保持为空。没有 Agent 尝试汇总记录时，仍可单独展示已记录的
  Agent 进程调用；两种记录的含义和覆盖范围不同。
  前端通过 `GET .../console/runs/attempts?repo_id=&issue_number=&started_at=&finished_at=&record_id=`
  读取尝试与调用详情。时间参数必须为带时区的 ISO-8601，`record_id` 用于区分起止时间相同的运行。
  值守看板查询运行中的调用时省略 `finished_at`，由服务端使用当前时间作为查询上界。

新增的 Agent 执行表现区与趋势、PRD 生命周期和 Token 汇总共用仓库及时间筛选，
通过独立只读端点读取：

```text
GET .../console/stats/agent-performance?repo_id=&days=30
GET .../console/stats/agent-performance?repo_id=&start_date=YYYY-MM-DD&end_date=YYYY-MM-DD
GET .../console/stats/prd-lifecycle?repo_id=&start_date=YYYY-MM-DD&end_date=YYYY-MM-DD
```

- **Agent / 预设成功率按 attempt 计算**：只有 `failure_type=success` 计为成功；
  其他已记录分类都计为非成功，并在失败分类中逐项显示。耗时 P50 / P90 对该组
  全部非负 attempt 耗时使用线性插值，不只计算成功样本。
- **预设分组读取执行时快照**：按仓库、预设名、实际 Agent 和模型分组。改名或删除
  当前配置不会改变 SQLite 中已保存的历史；没有预设快照的记录显示在“未绑定 / 历史
  未记录”计数中，并在全部仓库视图中按仓库分别显示，不会猜测其当时使用的配置。
- **整项任务耗时单独统计**：按仓库和最终 `completed` / `failed` / `blocked` 结果
  分组；暂缓重试不计为交付失败。不把最终结果归给 `run_records.agent`，也不推导 Agent / 预设完成任务的概率。
  注意：监控同步回写的 `monitor_sync` 记录（`agent=github-sync`、耗时 0）也在这张表里，其中 `outcome=completed`
  的行会进入 `completed` 分组并以 0 秒计入 P50 / P90，`outcome=closed` 的行则计为"非完成"并可能把该 Issue
  推过反复未完成阈值；解读耗时、完成率与反复未完成清单时须先排除 `agent=github-sync` 的行。
- **全部仓库视图保留仓库列**：避免同名预设跨仓库合并。Agent 名称缺失时归入“未记录”。
- **时间窗口按 UTC 日历日计算**：与运行趋势的日期边界一致；`days` 会截断到 1–365。
- **数据缺失与读取错误分开呈现**：无样本时显示空态或 `—`；新统计端点读取失败时只
  显示在新增卡片中，既有 Stats 区块继续独立加载。

该统计只读取现有 `run_records` / `attempt_records`，不新增表或字段，不读取当前配置，
也不会改变 runner 的执行与 fallback 行为。历史 attempt 未保存 reasoning effort，
因此同仓库同名预设、同 Agent 和模型但 effort 不同的记录会合并；旧 schema 或未绑定
记录缺少 preset / model 时，无法进一步还原其配置。

SQLite 只是旁路记录，**不参与 workflow 状态机决策**——GitHub
labels/comments/PR 与本地 worktree 仍是唯一事实来源；落库失败只产生
日志警告，不会阻断 runner。

### PRD 生命周期账本与执行分析（Lifecycle Ledger）

上面的 `run_records` 记录的主要是**单次 Issue run**（一次 runner 调用），
无法回答"一个 PRD 从排队到归档总共花了多久、卡在哪一步"。为此
console SQLite 另加两张**追加式**账本表，把观测单位从"一次调用"提升到
"一个 PRD 的完整生命周期"：

- **`prd_lifecycle_runs`**：一次 PRD 执行的身份与结局。主身份是
  `repo_id + prd_path + stable run_id`，Issue 编号只是外部关联；PRD
  改名或多次重试都复用同一稳定 run id，避免互相覆盖。
- **`prd_lifecycle_events`**：按发生时间追加的语义事件，`event_key`
  在同一 run 内唯一，重复写（重试、崩溃重入）**不产生重复事件**；
  后续成功也不覆盖先前的失败事件。

两张表沿用现有旁路历史端口（`IRunHistoryStore` 族）的 WAL、迁移与
错误策略，schema 通过 `PRAGMA user_version` 升级，不新增数据库或服务。
Console 与 runner 打开同一个旧库时，SQLite 写事务串行执行版本升级。等待方获取写锁后
重新读取版本。表结构与版本号一并提交，失败时一并回滚。并发首次启用 WAL 时，连接会
在 SQLite 等待窗口内重试暂时的锁竞争。
`run_records` 在 schema v13 追加可空 `issue_title` / `issue_url` 快照，升级前的
运行记录两项数据为空；`attempt_records` 在 schema v11 附加可空 `failure_phase`
列记录失败阶段，v12 附加 `phase_durations_json` 记录各生命周期阶段累计耗时；
升级前的 attempt 两项数据都保持为空。两者仅按
`repo_id + issue_number + 时间窗口` 做**展示关联**，不反向伪造 lifecycle event。

**耗时口径（core 计算，前端只格式化）**

- 主指标是**端到端耗时**：从首次进入执行队列到归档的完整历时，而不是
  `run_records.duration_seconds`（那是单次 runner 调用）。
- 端到端拆成三类**互斥**时长：**有效执行**（Agent 实际工作）、
  **等待**（等待外部结果，如审阅 / CI）、**阻塞**（明确 blocked）。
  三者之和等于端到端，前端不得重新定义或聚合这些口径。
- 进行中的 run 端到端**计算到当前时刻**并在界面显示"进行中 / 阻塞中"，
  不伪造结束时间；失败事件与各次 attempt 耗时保留在时间线上。

**`current_phase` 闭集**：
`none | queued | executing | validating | reviewing | merging | blocked | failed | completed`。
**`event_type` 闭集**：
`queued | started | claimed | attempt | retry | recovered | implementation_completed |
validation_started | validation_passed | validation_failed | review_started |
review_passed | review_failed | merge_started | merged | archived | blocked |
unblocked | failed | deferred | agent_token_usage`。`deferred` 是可恢复的暂缓终态：不表示代码失败，
也不占用新的 lifecycle phase。

**`status` 闭集（事件语义状态，时间线状态徽章的事实源）**：
每条事件在**写入时**按当时 `event_type` 冻结一个 `status`，落 `prd_lifecycle_events`
的 `status` 列（schema v8 追加，非空默认空串）。它与粗粒度 `phase` 分工不同：`phase`
只用于耗时归属与「当前阶段」推导，会把 `started / claimed / attempt / retry / recovered`
一并塌缩成 `executing`；`status` 保留每行「当时发生了什么」的可区分语义，避免
「开始执行」与「已被领取」在时间线上都显示「执行中」。闭集为
`none | queued | started | claimed | attempt | retry | recovered |
implementation_completed | validation_started | validation_passed | validation_failed |
review_started | review_passed | review_failed | merge_started | completed | archived |
blocked | unblocked | failed | deferred`，其中 `merged` 收成 `completed`（已完成）、`archived`
保留「已归档」、「已进入队列」保持既有的「排队中」显示。观测类 `agent_token_usage`
记为 `none`，前端据此不渲染误导徽章。v8 之前的历史行 `status` 为空串，序列化时回落
按 `event_type` 派生（`status_for_event_type`），**绝不取 run 的当前状态**——否则
历史事件会失去当时语义。`frontend-public` 的 Backlog「执行过程」标签据此渲染逐行
状态徽章，抽屉「状态」行同源。选中 PRD 后，Backlog 会折叠全局设置条并提供重新展开入口；
仓库栏与 PRD 视图也会临时收起，让详情占满主内容区，页头可展开左侧栏进行切换，关闭详情后恢复常规布局。
执行过程页分开展示阶段、运行状态
与记录完整性，耗时指标按可用宽度自动排布。执行过程主视图固定展示实现、修复、收尾、校验、
审核、监督六类业务阶段，并按「生命周期阶段 / 触发时机 / 做什么 / 本 PRD 记录」呈现；窄屏改为
逐阶段字段布局，并用编号节点与纵向连线表示阶段顺序。阶段描述保留条件触发语义；例如修复阶段会在
验证、审查或分支同步发现问题后发生，也可能因后续门禁问题再次进入。调用按 `invocation.phase` 的明确映射归类，`implementation_completed`、
`validation_*`、`review_*` 等里程碑按事件类型归类；未记录的阶段仍保留空态，不按时间推测归属。
运行中的阶段卡片以本次 run 的完整调用与里程碑记录标出最高已到达位置，按固定顺序只前进、不因重试或恢复调用回退；最近调用仍按真实 `invocation.phase` 单独归类。位置说明显示在线性顺序中的序号（如第 2/6 步），不表示前序门禁已经通过；修复、收尾等条件阶段只在相应问题触发时进入。调用明细不可用或已截断时，不根据执行中状态猜测更细的业务阶段。
顶部「最近记录阶段」仍反映最近一条生命周期阶段事件（如执行中、验证中、审阅中），它是运行状态，不是六步进度位置。
未标明阶段的失败原因显示在阶段列表之后。事件会话、Agent 尝试与调用的完整纵向轨迹收在可展开
的次级区域。`failed`、`validation_failed`
和 `review_failed` 事件若带有 `error_summary`，阶段卡片或失败行会直接显示原因（过长时显示前
320 字并提示点击查看全文）；其它字段仍可在事件详情抽屉中查看。
实现阶段展开调用明细时，每条进程调用分别显示「调用原因」「发起入口」「执行路径」与所属
「Agent 尝试结论」：`retry_of` / `retry_reason` 解释同一尝试中的进程重试；后续 Agent 尝试则按同一
`run_id` 下前一 `attempt_number` 的 `attempt.failure_type` 说明为何进入恢复调用。`started.run_trigger`
说明会话由 `kc run`、`kc daemon`、Console 单次启动或 Console 守护进程发起；`started.issue_kind`
只说明 Runner 采用的执行路径。特别是 `ready` 表示常规实现路径，定向启动也可能进入该路径，不能据此
推断是谁把 Issue 重新放回队列或为何再次执行。缺少对应账本字段时明确显示「历史记录未保存」或
「上游原因未记录」，不按时间邻近推测。当前尝试结论按同一会话和编号关联 `attempt` 事件。进程
`outcome=ok` / 退出码 0 只说明该子进程正常退出，不代表所属 Agent 尝试已经通过实现门禁；
尝试结论以生命周期 `attempt` 事件为准。进程调用明细中的失败阶段与完整诊断从同一
Issue 的 `attempt_records` 读取，按尝试编号及生命周期事件的精确 `started_at` 关联；因此
门禁失败但 Agent 子进程退出码为 0 时，页面会在该尝试的进程调用上显示实际失败阶段和原因，
并列显示进程终态与尝试状态（例如「正常退出」+「尝试异常」）。后续恢复调用也会标出它由哪一阶段的失败
触发。尝试明细读取失败或无法精确关联时会明确说明，不从时间邻近关系猜测。

### Token 用量统计与会话续接

每次实际 Agent 子进程调用的官方 usage 在子进程执行层**渲染前**捕获到
`invocation_finished` 调用账本。结构化输出中，完整 `assistant.message.usage` 按单次
模型请求累加；没有可用 assistant 用量时回退到最后一条 `result.usage`。两类字段都需
符合 input / output / cache_read / cache_creation 的语义；不会把 assistant 请求用量与
result 汇总重复相加。assistant 与 result 用量支持标准 snake_case 字段，也接受通用
camelCase 别名：`inputTokens`、`outputTokens`、`cacheReadTokens` 和
`cacheWriteTokens`；同一字段同时出现时优先采用 snake_case。Codex 的
`turn.completed.usage` 按轮次累加；其中
`cached_input_tokens` 已包含在 `input_tokens` 中，转为缓存读后从普通输入扣除，
防止重复计费；`reasoning_output_tokens` 不额外相加。plain 输出不做渲染，
若包含同形 assistant、result 或 Codex 事件也按此规则采集：

- **统一口径**：流程、Agent、PRD 与模型统计都从每次实际调用的结束事件汇总，
  所以模型用量总数与流程/PRD 总数对齐。调用账本完全没有可用 usage 的旧 run
  才回退到生命周期事件；同一 `AttemptResult` 的 `retry` / `recovered` 事件只是
  镜像，回退统计只计 `attempt`，避免同一次用量重复相加。模型缺失的旧数据归为
  `unknown`，不猜模型。
- **口径**：总量 = 输入 + 输出 + 缓存读 + 缓存写（实际处理量，缓存命中
  计入）；缓存命中率 = 缓存读 ÷（输入 + 缓存读 + 缓存写），不把输出 token
  放入分母。汇总命中率按各模型上报的输入侧 token 加权；各模型缓存策略与 usage
  字段口径可能不同，不宜直接比较。Agent 未上报 usage（部分协议、超时被杀、
  旧记录）时**不估算**，展示为「—」且不进入汇总；每个 Issue 最多读取最近
  500 条调用事件，达到上限时相关统计可能少计。
- **会话续接**：实现阶段的失败恢复会在同一 Issue、同一 Agent 支持续接时传回
  上一轮 session id；完成的会话不会自动用于新执行。评审等独立阶段使用自己的
  阶段会话记录。session id 负责让 Agent CLI 接着已有对话工作，缓存命中率则只
  采用执行器上报的 `cache_read_input_tokens`；续接本身不能保证供应商会报告缓存命中。
- **CLI 查询**：`kc tokens [--repo-id <id>] [--days <N>] [--issue <n>] [--json]`
  在终端输出按流程 / 按 agent / 按 PRD（Issue）三张汇总表（与 Stats 端点
  同源同口径）；`--issue <n>` 把三张表收窄到单个 Issue，回答"这个 PRD 烧了
  多少"；`--json` 额外携带 `by_prd` 维度供脚本消费；空数据显示「—」或明确
  空态文案。
- **Stats 页展示**：Stats 页「Token 用量」区渲染同样三张表（按流程 / 按
  agent / 按 PRD），由 `stats/prd-lifecycle` 端点的 `token_usage` 与
  `token_usage_by_prd` 驱动，与 CLI 同源同口径；模型成本和 token 明细也复用
  同一调用账本；「按 PRD」表按总量降序，
  同一 PRD 的多次执行合并为一行并显示累计执行次数（`run_count`）。

### 模型 Token 成本估算

Settings →「成本估算」从下拉列表选择近一年实际调用过的模型，也可为新模型手动输入
  ID；再配置输入、输出、缓存读、缓存写四项 USD / 百万 token 单价。价格配置保存在本机 `console.db`，不会改写 Agent
  配置或供应商账单；空配置表示尚未设置价格。Stats 页按调用账本中的
  `reported_model` 优先、`requested_model` 回退进行模型归属，按四项 usage 分别计价。
  Agent 与 Issue 的费用沿用该模型归属结果；未配置价格的模型显示「待配置」，部分
  配置时显示已计价金额并标注「部分」。旧记录没有调用模型事实时不推测费用。修改价格后，
  当前统计窗口会按新价格重新估算，历史价格不做版本化快照。每个 Issue 最多读取最近
  500 条调用事件；达到上限时页面披露费用可能少计。
- **采集完整性**：`token_usage_by_model.missing_usage_by_agent` 披露窗口内已结束但
  无有效 usage 的调用数；这些调用不估算 Token 或费用，旧账本可能另有回退用量。
  `zero_usage_by_model` 披露调用账本明确上报全零的调用数；全零模型显示「用量上报为 0」，
  不能当作免费。缺失模型归属显示「模型未识别」，缺少单价才显示「待配置」。
  已计价金额只覆盖已有用量与价格的部分；价格覆盖率不等于调用采集完整率。
  历史渲染日志若未保留原始 usage，修复采集器不会自动恢复旧用量。
- **默认模型快照**：内置输出协议与普通 Agent 进程路径会在启动前只读采集工具配置，
  结束时通过 `model_config_snapshot` 保存模型标识、非敏感来源和别名标志，以及默认思考强度
  （`reasoning_effort`，当前仅来自 Codex 用户 `config.toml` 的 `model_reasoning_effort`，其余执行器为空）；
  异常结束也
  保留快照，不把配置值写进 `reported_model`，也不改变 `model_source` 的自报语义。
  归属优先级为执行器报告 → KC 明确下发 → 具体版本模型的配置快照。Stats 对第三类
  单独显示「含配置估价」及调用数。`sonnet`、`qmodel_latest`、`qfmodel` 等动态或
  无版本名称只作线索，仍归入未识别模型，不按别名计费。
  当前支持 Claude / CodeBuddy 的用户及当前目录 settings 文件、Qoder 两种目录
  （`qodercli` 对应 `.qoder`、`qodercn` 对应 `.qoder-cn`）、Codex 的 `CODEX_HOME`
  用户配置，以及 Kimi 的默认模型到 models 表映射。Kimi 新旧目录同时存在、Codex
  使用 profile / 项目配置、存在续传或自定义配置覆盖参数、配置损坏或无法确认优先级时，
  不猜测有效配置。Claude 的模型环境变量也会作为单独来源记录；认证字段不会落库。
  读取失败不影响任务执行。快照只适用于该次调用，不用于回填历史记录，也不保证代理
  服务端最终选择的模型。需要固定模型时，为各阶段绑定包含具体 `model` 的命名预设；
  本功能不会替操作者修改工具默认值或选择新的模型。
- **官方价格参考（2026-10-23）**：`claude-sonnet-5-5` 按
  [Anthropic 公开价格](https://platform.claude.com/docs/en/about-claude/pricing)
  可设置输入 2、输出 10、缓存读 0.10、5 分钟缓存写 2.50 USD / 百万 token。
  1 小时缓存写为 4，当前统一缓存写单价无法区分 TTL；转售渠道、订阅额度和历史价格
  应按实际计费条件另行设置，公开价估算不等同账单。
- **模型计价接口**：`GET /api/v1/agent-runner/console/model-pricing` 读取价格清单；
  `PUT` 整体替换清单，字段为 `model_id`、`input_usd_per_million`、
  `output_usd_per_million`、`cache_read_usd_per_million` 与
  `cache_creation_usd_per_million`。单价必须是有限非负数字，模型 ID 不重复。
- **不干扰**：`agent_token_usage` 不参与阶段推导与时长归属（推导时被
  过滤），写入失败与其它观测事件一样只落日志。

**两个只读 API**

```text
GET /api/v1/agent-runner/backlog/prds/{encoded_prd_path}/lifecycle
    单 PRD 明细：repo_id / prd_path / run_id / issue_number / trigger /
    current_phase / in_progress / outcome / history_complete / started_at /
    finished_at / durations{end_to_end_seconds, active_seconds,
    waiting_seconds, blocked_seconds} / events[]（每条含 event_type / phase /
    status / actor / occurred_at / detail，status 为逐行状态徽章事实源）/
    invocations{available, truncated, rows[]}（调用明细，见下）/ has_data

GET /api/v1/agent-runner/console/stats/prd-lifecycle?repo_id=&days=
    仓库级统计：completed_runs / average_end_to_end_seconds /
    median_end_to_end_seconds / p90_end_to_end_seconds /
    average_blocked_seconds / bottleneck_phase / bottleneck_phase_seconds /
    unlinked_run_count / incomplete_run_count / runs[] /
    token_usage{by_flow, by_agent}（每行含 input/output/cache_read/
    cache_creation/total_tokens 与 usage_count）/
    token_usage_by_prd[]（按 PRD（Issue）维度，total_tokens 降序；每条含
    repo_id / prd_path / issue_number / run_count / totals{四项 + total +
    usage_count}；账本不可用时降级为空数组）/
    token_usage_by_model{by_model, by_agent, by_prd[], truncated}（来自 invocation_finished
    调用账本；reported_model 优先、requested_model 回退，只有真实 usage 进入；
    不可用时降级为空结构）。响应新增字段，只增不改，
    既有消费者不受影响）
```

**调用明细（`invocations`）**

`invocations` 把同一 Issue 的调用账本（`agent_invocation_events`，跨执行会话）按发生顺序解释成展示行，
供 Backlog「执行过程」的「执行会话 → Agent 尝试 → 调用」三层视图消费。它就是
`grep '\[kc-invocation-'` 的页面读法：同源同口径，页面不改写事件、不新增采集、不补数据。

- `rows[]` 每行含 `invocation_id / run_id（所属执行会话）/ attempt_number / phase / role / executor /
  outcome / failure_category / started_at / finished_at / duration_seconds / requested_model /
  requested_reasoning_effort / reported_model / model_source / token_usage / retry_of / retry_reason / exit_code / log_locator`。
  `outcome` 沿用账本闭集（`ok / failed / timeout / error / unclosed / incomplete`）；未闭合的调用
  `finished_at` 与 `duration_seconds` 恒为空，**不补估算时长**；模型字段保持「KC 下发 / 执行器报告 /
  未提供」三态，失败与回退调用独立成行，不并入后续成功调用。
- Backlog 展示实现调用时分开展示三个事实：调用重试取 `retry_of / retry_reason`，Agent 恢复调用
  取同一 `run_id` 的前一 `attempt` 事件；会话发起入口取 `started.run_trigger`，执行路径取
  `started.issue_kind`。`issue_kind=ready` 只表示进入常规实现路径，定向启动也可能走该路径，不能解释
  Issue 为何再次进入 ready；该上游因果没有明确记录时显示未记录，不从相邻时间或 GitHub 外部状态补猜。
  调用所属尝试的结论取同一 `run_id + attempt_number` 的 `attempt` 事件。进程 `outcome` 是子进程结局，
  不能代替尝试结论。
- **缺口显式披露，绝不推测回填**：`invocations=null`（该 PRD 没有关联 Issue，调用事实无从归属）、
  `available=false`（账本读端不可用：存储不具备 Issue 级调用读端、或读取异常）、
  `available=true` 且 `rows=[]`（账本可读但没有该 Issue 的调用记录，例如早于账本上线的旧库）、
  `truncated=true`（读取触达 500 条上限，历史只是最近一段，本视图不做分页、过滤或搜索）。缺口只影响
  调用明细区，页面其余部分照常渲染。尝试展开区的空态同样按这四种成因分别说成一句话：截断时某次尝试
  没有行，要说「读取只返回最近一段」，**不得**写成「这次尝试没调用过」。
- 生命周期事件 detail 里的 `invocation_run` 键是写侧注入的「该事件发生在哪次执行会话内」（只在 runner
  执行上下文内写、不覆盖调用方已有同名键）。旧事件没有该键时页面回落为平铺列表并说明「无归属」，
  不按时间窗口猜测会话分组。
- **账本返回的每一行都必须在页面上有着落**：行的归属只用显式字段（`run_id` + `attempt_number`）。
  `attempt_number` 为 `null` 的调用（`closeout` / `content_generation` 等非 attempt 主体调用）与
  所属尝试没有事件的行，挂在会话级「其他调用」里；`run_id` 对不上任何执行会话分组的行不并入任何
  分组，只单独披露条数。任何一类都不许既不分组的、又不出现在披露里。

**降级语义**

- **观测旁路**：生命周期事件写入失败**不阻断 runner**——已完成的代码
  交付照常收敛；失败只落日志（带 run/event 上下文，不含敏感 payload）。
- **显式不完整**：对应的 run 标记 `history_complete=false`，明细 API 与
  PRD 详情页据此显示"数据不完整"告警，而不是静默假装完整。
- **旧记录降级**：只有 Issue 编号、无法可靠归属 PRD 的历史记录标为
  **"未关联 PRD"**，仍可在最近运行列表查看，但**不纳入**完成分位数统计
  （计入 `unlinked_run_count`）；不通过标题、模糊路径或当前 label 猜测归属。

**存储边界**：生命周期账本只落在本机 `~/.kedacode/console.db`（与运行历史、
审计同库，`history_db_path` 可配），**没有远程备份、不跨机器聚合**；
删除该 SQLite 文件即丢失全部生命周期历史。`frontend-public` 的 Backlog
详情与 Stats 只消费上述两个 API 的聚合结果，不自行计算耗时或状态。

### 项目接入

仓库列表支持按名称、路径、PID 和守护进程状态筛选。点击仓库 ID 配置执行器与模型，点击「日志」查看最近一次守护进程输出。「已启用」表示接入配置，进程是否运行单独显示。窄屏下路径移到仓库名下方，工作流和操作入口仍可直接访问。
通过每行「更多操作」启用、停用或移除仓库，提交前需确认。顶部的「扫描本地」「添加仓库」「审计日志」分别打开侧栏，关闭后保留列表筛选。

`config.toml` 的 `[agent_runner.repositories.*]` 仍是项目接入的唯一
事实来源。「项目」页通过 tomlkit 做 round-trip 写回（保留注释与
格式），添加前校验 repo_id 格式（`^[a-z0-9][a-z0-9-]*$`）、路径存在
且为 git 仓库。某个已注册路径失效时，监控与统计会跳过该仓库并在
总览页给出醒目警示，不会拖死整个面板。

「本地路径」和「扫描根目录」输入框都配有**目录选择器**：浏览器拿不到真实
绝对路径（`showDirectoryPicker` 只给不透明 handle，`webkitdirectory` 只有
相对路径），所以由本机后端列举子目录，前端弹窗逐级下钻。「选择此目录」选的是
当前所在目录；选定后回填路径，`repo_id` 与显示名为空时按目录名自动补全
（与 `kc registry` 扫描用的 `normalize_repository_id` 同一规则）。带
`git 仓库` 标记的目录才能通过「校验并添加」。

仓库发现扫描也会检查扫描根目录本身，并向下最多遍历四层；`.git`、`.kc-worktrees`、
`.agent-runner`、`.iar`、`.iar-worktrees`、`.kedacode`、`.venv`、`node_modules` 与
`target` 目录会被跳过，避免 runner 状态、嵌套 worktree 与构建产物重复出现在候选列表中。

### Console API 一览

```text
GET    /api/v1/agent-runner/console/processes
POST   /api/v1/agent-runner/console/processes                  {repo_id, kind}
POST   /api/v1/agent-runner/console/processes/{id}/stop
GET    /api/v1/agent-runner/console/processes/{id}/logs?offset=0
GET    /api/v1/agent-runner/console/repositories/{repo}/issues/{n}/logs?offset=0&attempt_id=&tail=  Issue 实时输出（只读；tail=1 取尾部窗口）
POST   /api/v1/agent-runner/console/repositories/{repo}/actions             {action}
POST   /api/v1/agent-runner/console/repositories/{repo}/issues/{n}/actions  {action}
GET    /api/v1/agent-runner/console/stats/overview
GET    /api/v1/agent-runner/console/stats/history?repo_id=&days=30
GET    /api/v1/agent-runner/console/stats/prd-lifecycle?repo_id=&days=30
GET    /api/v1/agent-runner/console/stats/agent-performance?repo_id=&days=30
GET    /api/v1/agent-runner/console/runs?repo_id=&limit=100
GET    /api/v1/agent-runner/console/runs/attempts?repo_id=&issue_number=&started_at=&finished_at=&record_id=
GET    /api/v1/agent-runner/console/runtime/tasks                      值守看板任务摘要（只读）
GET    /api/v1/agent-runner/console/desktop-companion/status            桌面小窗状态探针（只读，不要求 Origin）
POST   /api/v1/agent-runner/console/desktop-companion/window            开启/聚焦桌面小窗（要求同源 Origin）
POST   /api/v1/agent-runner/console/desktop-companion/window/close      请求桌面小窗关窗（要求同源 Origin）
GET    /api/v1/agent-runner/console/audit?limit=100
GET    /api/v1/agent-runner/backlog/prds/{encoded_prd_path}/lifecycle
GET    /api/v1/agent-runner/repositories
GET    /api/v1/agent-runner/repositories/browse?path=          目录选择器（只读）
GET    /api/v1/agent-runner/repositories/discover?scan_root=   扫描已初始化 KedaCode 的仓库
POST   /api/v1/agent-runner/repositories                       {repo_id, path, display_name}
POST   /api/v1/agent-runner/repositories/batch                 {repositories: [...]}
PATCH  /api/v1/agent-runner/repositories/{repo_id}             {enabled}
```

### 配置

```toml
[agent_runner.console]
history_db_path = "~/.kedacode/console.db"            # 运行历史与审计 SQLite
process_registry_path = "~/.kedacode/processes.json"  # 托管进程 pidfile
process_log_dir = "logs/agent-runner/processes"  # 进程日志目录（相对 keda 根）
runner_command = ["uv", "run", "kc"]            # 托管进程启动命令前缀（缺省运行时解析，见上文）
stop_timeout_seconds = 30                        # SIGTERM → SIGKILL 等待秒数
monitor_sync_interval_seconds = 300              # dashboard 后台自动同步的静态默认间隔（秒，300–3600）
host = "127.0.0.1"                               # 监听地址（固定本机，不开放配置其它网卡）
port = 8600                                      # kc console 缺省端口（已有实例在跑则复用，否则被占用时自动顺延）
```

`monitor_sync_interval_seconds` 只是**从来没有保存过界面设置**时的回落值；用户在
dashboard 上改过的间隔存在 `~/.kedacode/console.db` 的 `monitor_settings` 表里，优先于配置。

## deliberate 多 Agent 合议

`kc deliberate` 启动一次只读的多 Agent 合议会话，适合在编码前对复杂需求做多视角推演。

### 基本用法

```bash
# 使用默认 3 个 agent（architect、skeptic、implementer）合议 2 轮
uv run kc deliberate "实现一个用户认证系统"

# 指定参与 agent 和轮数
uv run kc deliberate "优化数据库查询性能" \
  --agents architect,implementer \
  --rounds 3 \
  --synthesizer claude

# 指定输出目录和 session ID（便于复现或测试）
uv run kc deliberate "设计缓存策略" \
  --output /tmp/deliberations \
  --session-id cache-strategy-001
```

### 输出文件

每次会话默认写入 `logs/agent-runner/deliberations/<session_id>/`：

- `events.jsonl`：机器可读事件流，每行一个 JSON 对象
- `transcript.md`：按轮次和 agent 分组的人类可读讨论记录
- `result.md`：最终结论（Recommendation、Consensus、Disagreements、Risks、Next Actions）
- `session.json`：会话元数据、profile 配置、命令参数
- `workspaces/<profile_id>/round-<n>-output.md`：单个参与 agent 在对应轮次的原始输出
- `workspaces/synthesizer/synthesis-output.md`：synthesizer 的原始结构化输出

### 实时输出文件

每个 agent 的 workspace 输出文件在子进程运行期间实时增长，而不是等进程结束后一次性写入：

- `workspaces/<profile_id>/round-<n>-output.md` 在对应 agent 子进程启动前或启动时创建
- 每个可读输出 chunk 到达时立即追加写入对应文件
- agent 失败时保留 partial output 文件，便于排查

### 终端实时输出

合议过程中终端会实时显示结构化事件：

```
[session-id] round=1 agent=architect event=agent_started
[session-id] round=1 agent=skeptic event=agent_started
[session-id] round=1 agent=architect event=agent_finished
[session-id] round=1 agent=skeptic event=agent_finished
[session-id] round=0 agent=synthesizer event=agent_started
[session-id] round=0 agent=synthesizer event=agent_finished
```

#### 交互式 TTY Live 视图

在交互式终端（TTY）中运行时，`kc deliberate` 会显示实时 live view，并**按终端宽度自适应版式**：

- **宽终端并排分栏**：当 `终端宽度 / 当前并发 agent 数 ≥ 40 列` 时，每个 agent 占一栏并排显示，栏数等于当前并发运行的 agent 数量（默认 `architect`、`skeptic`、`implementer` 为三栏）。
- **窄终端竖向堆叠**：当每栏宽度不足以容纳可读文本时，自动改为整宽面板上下堆叠，避免文字被压得过窄。
- **面板内容**：每个面板显示 round、agent、provider、状态，底部标注对应 workspace 目录，并展示最近输出。
- **文字不截断**：正文在面板内换行，绝不横向截断；面板只保留最近若干行（按终端高度裁剪），完整内容以 workspace 文件为准。
- **实时刷新**：输出到达时自动刷新；换轮时上一轮面板会冻结进终端滚动历史，再切换到新一轮。
- **实时推理/工具日志**：部分 provider（如 `codex`）会把 banner、推理过程和工具调用日志写到 stderr。这些内容会被捕获并实时显示在对应面板里作为进度，但**仅用于展示**——不会写入 `round-<n>-output.md`，也不会进入 transcript。落盘和 transcript 只保留 provider 在 stdout 上的可读最终输出。这样既能在运行中看到 agent 在做什么，又能保持 workspace 文件干净。

宽终端并排示例：

```
╭─ round=1 agent=architect provider=claude running ─╮ ╭─ round=1 agent=skeptic provider=kimi running ─╮ ╭─ round=1 agent=implementer provider=codex run─╮
│ 架构师：这是我的可读输出样例。              │ │ 质疑者：这是我的可读输出样例。            │ │ implementer：这是我的可读输出样例。       │
│ ...                                               │ │ ...                                         │ │ ...                                           │
╰────────── workspaces/architect/ ─────────────────╯ ╰───────── workspaces/skeptic/ ────────────────╯ ╰──────── workspaces/implementer/ ─────────────╯
```

窄终端竖向堆叠示例：

```
╭─ round=1 agent=architect provider=claude running ──────────────╮
│ 架构师：这是我的可读输出样例，正文在面板内换行，不会被横向截断。 │
╰──────────────────────── workspaces/architect/ ─────────────────╯
╭─ round=1 agent=skeptic provider=kimi running ──────────────────╮
│ 质疑者：这是我的可读输出样例。                                  │
╰───────────────────────── workspaces/skeptic/ ──────────────────╯
╭─ round=1 agent=implementer provider=codex running ─────────────╮
│ implementer：这是我的可读输出样例。                            │
╰─────────────────────── workspaces/implementer/ ────────────────╯
```

#### 非 TTY / CI / Plain 模式

在非交互式终端、CI 环境、重定向输出或显式 plain 模式下，退回带前缀的普通文本：

```
[round=1 agent=architect status=running] 架构师：这是我的可读输出样例。
[round=1 agent=skeptic status=running] 质疑者：这是我的可读输出样例。
[round=1 agent=implementer status=running] implementer：这是我的可读输出样例。

[round=0 agent=synthesizer status=running] ## 综合建议
[round=0 agent=synthesizer status=running] ...
```

### 验证命令

验证默认三 agent 输出文件：

```bash
# 运行合议
uv run kc deliberate "test prompt" --rounds 1 --session-id test-001

# 检查输出文件
ls logs/agent-runner/deliberations/test-001/workspaces/
# 应显示：architect  implementer  skeptic  synthesizer

# 查看各 agent 输出
cat logs/agent-runner/deliberations/test-001/workspaces/architect/round-1-output.md
cat logs/agent-runner/deliberations/test-001/workspaces/skeptic/round-1-output.md
cat logs/agent-runner/deliberations/test-001/workspaces/implementer/round-1-output.md
cat logs/agent-runner/deliberations/test-001/workspaces/synthesizer/synthesis-output.md
```

默认模式记录单次失败。只要任一参与者完成（包括回退成功）或 synthesizer 完成，`kc deliberate` 就返回 `0`。
所有尝试均失败时返回 `1`。启用 `--strict` 后，任一尝试失败即返回 `1`。

> **失败隔离与回退**：从本 PRD 起，`kc deliberate` 对单个 agent 失败默认隔离并继续。
> - 失败 agent 的 `workspaces/<profile_id>/round-<n>-output.md` 保留已有输出，回退尝试的输出续写到同一个文件。
> - TTY 下会提示选择回退模型，5 分钟无选择自动切换到下一个可用模型。
> - 非 TTY / CI 下直接自动切换，不阻塞。
> - 使用 `--strict` 或设置 `continue_on_agent_error = false` 时，任一 agent 失败即让 CLI 返回非 0。
> - 全部参与 agent 和 synthesizer 均失败时，无论是否 `--strict` 都返回非 0。
>
> 注意：默认 `skeptic` profile 使用 `kimi`，此前 `kimi` deliberation 命令错误地传递了 `--quiet`，`kimi` CLI 不支持该选项。修复后 `kimi` 命令为 `kimi --input-format text`。

### 安全边界

- `kc deliberate` 不执行 `git add`、`git commit`、`git push`、`gh issue` 或 `gh pr`
- 每个 agent 在 `logs/agent-runner/deliberations/<session_id>/workspaces/<profile_id>/` 下获得独立工作目录
- 每次 agent 运行前后检查目标仓库 `git status --porcelain`；若发生变化，会话失败并写入 error event
- 合议 prompt 明确禁止文件修改、提交、推送、创建 PR 和触碰真实业务数据
- 本功能不展示模型隐藏 chain-of-thought；所谓“全过程”指可审计的公开回复、工具调用摘要、状态事件和报告

### 配置

在 `config.toml` 的 `[agent_runner.deliberation]` 段配置默认值和自定义 profile：

```toml
[agent_runner.deliberation]
default_rounds = 2
default_synthesizer = "claude"
default_output_dir = "logs/agent-runner/deliberations"
# 是否对单个 agent 失败继续执行（默认 true）
continue_on_agent_error = true
# TTY 下等待用户选择回退模型的超时秒数（默认 300）
agent_failure_timeout_seconds = 300

[agent_runner.deliberation.profiles.architect]
agent = "claude"
role = "architect"
behavior_prompt = "You are an experienced software architect..."

[agent_runner.deliberation.profiles.skeptic]
agent = "kimi"
role = "skeptic"
behavior_prompt = "You are a skeptical reviewer..."
```

`session.json` 新增 `failed_agents` 字段，记录失败的 `profile_id`、尝试的 agent、最终回退 agent（如有）和失败原因。

## 架构说明

Agent Runner 的代码分布在四层架构中：

- `core/shared/models/agent_runner.py` / `agent_deliberation.py` — 领域模型（frozen dataclasses）
- `core/shared/interfaces/agent_runner.py` — 抽象端口（`IGitHubClient`、`IProcessRunner`、`IAgentTranscriptRunner`）
- `core/shared/interfaces/agent_output_view.py` — 终端输出视图抽象端口（`IAgentOutputView`）
- `core/use_cases/` — 业务用例（`sync_labels`、`create_issue_from_prd`、`run_agent_once`、`run_agent_repositories_once`、`run_agent_daemon`、`agent_review`、`pr_supervisor`、`pr_supervision_nodes`、`run_agent_deliberation`）；其中 `pr_supervision_nodes` 分离单次监督判定与单次 PR 修复，`agent_runner_agent_selection.py` 收口 Agent 路由与审核/修复角色选择，`agent_runner_resilient_invocation.py` 管理单次 Agent 调用的续传与瞬时错误重试，`agent_review_decisions.py` 负责审核结果解析与合并
- `engines/agent_runner/factory.py` — 基础设施适配层（实例化实现并注入用例）
- `engines/agent_runner/live_terminal.py` — 终端 live view 适配器（Rich 自适应分栏/竖向堆叠 / plain fallback）
- `infrastructure/github_client.py` / `infrastructure/process_runner.py` — 外部系统实现；`process_runner_streams.py` 承担结构化输出解析和 PTY 流处理，`process_runner.py` 保留子进程执行入口与兼容导出
- `api/cli.py` — CLI 入口
- `api/routes/agent_runner.py` — FastAPI 只读路由

## 跨仓合并的只读计划预览 {#coordinated-merge-preview}

`kc pr coordinate plan --file plan.json` 按文件中的顺序检查已登记仓库的 Issue 和 PR。
每个仓库的 `github_repo = "owner/name"` 须明确写在注册项或仓库的 `.kedacode.toml` 中；
预览不会从 Git remote 猜测 GitHub 身份。
计划文件示例（仓库 ID 来自 `kc registry list`）：

```json
{
  "members": [
    {"repo_id": "alpha", "issue": 12, "pr": 34, "base": "main"},
    {"repo_id": "beta", "issue": 56, "pr": 78, "base": "main"}
  ],
  "compatibility": "说明每一步后各仓运行版本如何兼容"
}
```

预览读取仓库身份、PR 的 head/base、检查、Issue 授权和同仓依赖，逐项列出可见的阻塞；
使用 `--json` 获取同样的机器输出。每仓最多出现一次；多个登记项的仓库名或远端稳定节点相同时也会阻塞。
对身份已核实且同时属于计划的成员，预览还会指出它们之间的硬依赖、顺序冲突及依赖环；硬依赖
需要拆成多次计划，不因排在前面就视为已经合入。对登记并获授权的跨仓来源，预览可只读核对
合入与验收记录；无法核实或授权撤销时继续阻塞，受限身份不会写入输出。
预览只读分页检查 GitHub PR 变更路径，复用仓库的禁改规则，并核对重命名前后路径；文件数量
不完整、达到 3000 项上限或检查期间 head/base 改变时报告未知并阻塞。该观察只辅助预检，不能
替代合并前针对最终版本的禁改终扫。
兼容性文字是负责人提供的说明。配置机器级协调端后，预览还会只读请求其资格评估，逐仓展示
权限、审查保护、最终验证、禁改终扫，以及兼容性和写入控制的 `verified`、`unmet` 或 `unknown`。
JSON 的 `authority_preflight` 是端点当前报告，`approval_ready` 表示可以进入批准步骤；它们都不是
独立审计或批准，草稿的 `execution_ready` 仍为 `false`。未配置端点、响应不全或读取失败显示未知。
输出摘要用于对比本次观察，不是批准记录。预览固定读取 github.com，不会变更远端标签、PR 或 Git 引用；它会初始化或更新本机
运行控制和 API 额度账本。预览只查询获授权的 GitHub 来源与本机登记的只读可用性探针，
不会执行 fetch 或创建首次标签固定记录；发布标签缺少已有固定记录时显示未知。已完成正式复验的
跨仓 Stack 可复用其报告，并只读核对上游分支、下游 HEAD/tree 与目标基线；本仓 Stack 还须确认
唯一已合入 PR 的目标分支，并在本地只读确认合入提交是目标及候选的祖先。缺少 Git 对象、查询不完整、
来源歧义或 Git 不支持禁止惰性获取时显示未知；不会为预览 fetch。证据缺失或漂移时阻塞。
跨仓来源的上游分支通过授权仓库节点上的固定 GitHub 查询复核；下游工作树必须干净，且本地
目标跟踪引用与托管端目标一致。两仓各自核对基线，不要求跨仓提交互为祖先；本地对象或引用缺失时
需要先由操作者按正常交付流程更新并重验，预览不会访问任意配置的 Git 远端。
来源观察摘要随计划一起固定，变化后须重新预检和批准。

需要保留本次观察时，可显式保存未获批准的本地草稿，随后在另一个进程查看或取消：

```sh
kc pr coordinate plan --file plan.json --save --json
kc pr coordinate status --id <draft_id> --json
kc pr coordinate status --id <draft_id> --refresh --json
kc pr coordinate cancel --id <draft_id> --json
```

`draft_id` 来自第一条命令的 JSON 输出。状态默认显示保存时的快照，不刷新远端；显式加
`--refresh` 才读取当前预览，并列出成员身份、head/base、checks 和阻塞的变化。复查不改写
原快照，不替代执行前的完整门禁。若成员 PR 已在远端合入，复查会列出可核实的目标分支和
merge SHA，并标明归属未核实；缺字段或读取期间状态变化时显示未知。保存时的草稿从未发起
合并，这些观察不能证明某个执行计划成功。取消仅适用于
从未执行的本机草稿，保留预览和取消事件，不代表释放远端预留。草稿保存在配置的本机运行历史
SQLite 文件中；先限制该文件及其备份的访问范围，再保存可能包含私有仓库身份和兼容性说明的计划。
新建数据库按本机权限创建；Windows 上还需按所用文件系统核对访问控制。停止使用时不再添加
`--save`；旧版程序可忽略新增的草稿表。草稿没有过期机制：清理前先停用新入口、备份历史库并
导出草稿和事件；确认无需保留后，管理员才可先删除 `coordinated_merge_draft_events_v1`，
再删除 `coordinated_merge_drafts_v1`，不能删除其他历史表。

预览和保存的草稿本身不授权合并。显式批准、顺序执行和恢复需要机器级配置经过审计的独占
协调写入端；它须核实有效权限、审查与保护、本地最终验证、禁改终扫、兼容性和其他写者 fencing。
没有满足契约的服务时不能执行。配置、命令及对账方式见[协调写入端契约](coordinated-merge-authority.md)。
对账若丢失未知操作编号或返回其他操作的结果，客户端停止并要求核实，不能将其当作待执行项重发。
已配置协调端的普通队列会绑定本轮已查询的 PR；服务说仓库不受控后若 Issue 指向另一个 PR，
该轮同样停止并重新查询。rebase、签核刷新、Draft 转换和检查等待后会再次核实 PR 地址和仓库
稳定节点；读取失败或身份漂移时停止。服务动态切换受控范围仍须由服务端控制在途写入。

## Autopilot 快速档（合并队列）

新配置默认开启 `autopilot.enabled` 与 `safety.auto_merge`。supervisor approve 的 Issue 会进入串行合并队列；只有通过 verifier、仓库验证命令、禁改路径终扫、PR checks 和 GitHub 分支保护后才 squash 合并。任一开关关闭时，不会对全仓 PR 自动合并。若 `autopilot.enabled = true` 而 `safety.auto_merge = false`，队列只处理显式带有 `auto-merge` 的任意 Issue，以及带有 `prd-auto-merge` 的 PRD。`auto-merge` 不要求 PRD，也不绕过正常验证或 PRD 人工验收；`prd-auto-merge` 另有 PRD 专用语义。获准自动合并的 Issue 通常不带人工待办标签；关联 PRD 若仍有未完成的人工验收项，队列会加上 `human/awaiting-review` 并等待签核。

### 双同意开关

全仓自动合并要求 **两个开关同时为真**，新配置默认如此。单个 Issue 的 `auto-merge` 或 `prd-auto-merge` 标签是该 Issue 的明确授权：两者都要求 `autopilot.enabled = true`，但不要求打开全局 `safety.auto_merge`。其中 `auto-merge` 不要求 PRD，`prd-auto-merge` 保留 PRD 专用语义。

```toml
[safety]
auto_merge = true            # 默认开启；关闭后仅接受 Issue 级标签授权

[autopilot]
enabled = true               # 默认开启；关闭后合并队列 no-op
```

`autopilot.enabled = false` 时合并队列整段 **no-op**。当 `autopilot.enabled = true` 且 `safety.auto_merge = false` 时，未带 `auto-merge` 或 `prd-auto-merge` 的 Issue 仍停在 `agent/automated-review-passed`；带 `auto-merge` 的 Issue 按普通门禁进入队列，带 `prd-auto-merge` 的 PRD 才使用 PRD 专属流程。升级不会覆盖机器级 `config.toml` 或仓库 `.kedacode.toml` 中显式保存的旧值；旧配置若保留 `false`，需手动改为 `true` 才会采用全仓自动合并默认行为。

> 迁移注意：检查机器级 `config.toml` 和已有仓库的 `.kedacode.toml`。`kc init` 会把默认值写成显式配置，所以旧文件中的 `false` 会继续关闭对应开关；要采用新默认行为，请把两个开关都改为 `true`。

### 8 步门禁链

每条进入合并队列的 PR 都按下列顺序执行；门禁未满足时不合并，并按情况进入既有修复/阻塞路径或等待下一轮，不阻塞队列中其余 PR：

1. **verifier 门禁**：普通 Issue 若需要 validation（`validation_required`）且 `autopilot.require_verifier_pass = true`，要求关联 PR 已带发布阶段写入的 `validation/verifier-passed` 标签；按 PR 编号回读，缺失或不可读则本轮跳过。Issue 上的同名标签不作为通过依据。带 `prd-auto-merge` 的单 PRD 按显式授权跳过独立 verifier，不伪造该标签。
2. **签收清单**：若 `autopilot.auto_sign_off = true`，普通队列在 verifier 通过后签收；单 PRD 自动合并路径在仓库验证命令通过后签收并写审计评论。GitHub check 只检查 PR body 清单是否完成；清单必须对应已经实际完成的验证。这个 PR body 清单不等于 PRD 的 `Human-Confirmed` 清单。
3. **rebase**：复用 `pr_supervisor.execute_rebase` 把 PR 分支 rebase 到最新 remote base；冲突走既有 conflict-resolution agent 路径。队列逐条 Issue 复用 PR 监督的 Agent 选择规则，优先使用显式 `--agent`，未指定时按 PRD 覆盖、生命周期与仓库配置及标签路由解析。与发布路径不同，队列解析 PRD 覆盖时**只读主检出**（`repo_path`）里的 PRD 文件、不回读任务分支：PRD 只存在于任务分支（`--publish-to-issue-branch`）或已在任务分支归档时本轮不生效，回落到仓库/全局矩阵与标签路由；队列也没有本次实现者上下文，`auto` 因此按 Issue 标签路由回落。PRD 锚点无效（已发布 marker 缺仓库内 Markdown PRD 锚点、路径越界等）同样按本步失败处理。失败→转 `agent/supervising`，本 PR 跳过。
4. **全量验证**：在该 Issue 的 worktree 内调用 `agent_runner_git.run_verification(...)` 重跑 `runner.verification_commands`；红→转验证修复路径，本 PR 跳过不合并。
5. **禁改路径终扫**：取 PR diff 文件清单，用 `safety.forbidden_path_patterns` 与 `safety.forbidden_path_exceptions` 做最终匹配（复用 `agent_runner_publish.is_forbidden_path(...)`）；命中且未命中例外→打 `agent/blocked` + 评论，永不自动合并。
6. **PR 就绪与 checks**：本地验证及禁改路径终扫通过后，重新读取 Issue 的自动合并授权；只有 `prd-auto-merge` 路径还要求 PRD 锚点与开始时一致。再检查 `autopilot_hold`；任一未通过都保持 Draft。门禁仍通过时，若 PR 为 Draft，调用 `IGitHubClient.mark_pull_request_ready(pr_number)` 转为 Ready；重新读取 PR 状态，未确认 Ready 就保留 `agent/automated-review-passed` 并留待下一轮重试。Ready 转换后才轮询 checks，避免使用 Draft 时的旧状态快照；超时上限 `autopilot.merge_check_timeout_seconds`。GitHub branch protection 始终保留。
7. **合并前复核**：checks 等待期间再次读取 Issue 的自动合并授权；只有 `prd-auto-merge` 路径还复核 PRD 锚点。授权撤销、适用的锚点变化或人工接管均停止本轮，不回退 Issue 生命周期。
8. **合并**：调用 `IGitHubClient.merge_pull_request(pr_number, method="squash")`（gh 实现 `gh pr merge <n> --squash`）；对"already merged"响应归一为幂等成功。成功后发 `kc:event (auto-merged)` 评论、摘除 `agent/automated-review-passed` 标签。

**PRD hold（自动签核之后、rebase 之前）**：PRD-backed Issue 在 rebase 前先读该 Issue worktree 里的 PRD——按实际位置定位（先 `tasks/pending/`，再 `tasks/archive/`）。只有 `prd-auto-merge` 这项 PRD 专用授权可以越过 Human-Confirmed hold；通用 `auto-merge` 仍等待人工验收。获准越过 hold 时不修改 PRD 的清单或验收横幅，也不记录人工验收；PRD 仍必须归档：

- `Human-Confirmed` 组仍有未回答的项（`- [ ]`，以及老 PRD 误标的 `- [~]`，保守口径）且 Issue **没有** `prd-auto-merge` → 即使带通用 `auto-merge`，也添加 `human/awaiting-review` 并返回 `skipped_human_review`，本轮不 rebase、不重跑验证、不合并，等人验收。队列确认签核完成且 PRD 已归档后移除此标签；显式选择的单 PRD 是该规则的唯一自动合并例外。
- PRD 仍在 `tasks/pending/` 且无人审待办 → `skipped_prd_pending`（执行侧没交付完）。
- PRD 已在 `tasks/archive/` → 若人审已全部回答，或 Issue 带 `prd-auto-merge`，继续 rebase 及后续门禁。

人在 PR 分支上勾选人审项并把横幅改为 ✅ 已验收后，下一轮读到最新 PRD 即放行（worktree 需同步到 PR 最新 head，沿用既有行为）。

### 崩溃重入幂等

- **勾选幂等**：解析 `ValidationChecklistState`，已全勾则不改 body、不发评论。
- **评论幂等**：发评论前查 `kc:auto-sign-off` marker，避免重复评论。
- **合并幂等**：`gh pr merge --squash` 对已合并 PR 视为 no-op（基础设施层归一化）。
- **跨 pass**：已合并的 Issue 失去 open PR，下一轮 `find_open_pr_by_head` 返回空，自动跳过收尾。

### 串行与 FIFO

合并队列由主 `kc daemon` 在每轮队列处理后直接推进，按 **Issue 号升序** 串行处理；后一条的 rebase 天然基于前一条合并后的 base 推进。Repository 内没有并发合并——符合 GitHub 的 fast-forward 假设，单 PR 失败不外溢。

### 不在范围内

- 不做 GitHub 原生 auto-merge / merge queue / 分支保护配置。
- 不支持 squash 以外的合并方式（`merge_method` 在配置加载期仅接受 `"squash"`）。
- 不改变 PRD 归档、worktree 清理、Issue 关闭等既有职责。
- 不新建交叉评估 agent（复用已交付的 `independent-verifier-gate` PRD）；不引入新存储。

## 运行日志

`kc` 命令的运行日志按日期存放在 `logs/` 目录下，文件名格式为 `app-YYYY-MM-DD.log`：

```bash
# 查看今天的日志
cat logs/app-$(date +%Y-%m-%d).log

# 实时查看日志
tail -f logs/app-$(date +%Y-%m-%d).log

# 查看最近 7 天的日志
ls -la logs/app-*.log | head -7
```

### 日志特性

- **按日期命名**：每天生成一个独立的日志文件，便于按日期排查问题
- **可配置保留期**：自动清理超过 `log_retention_days`（默认 14，可用 `LOG_RETENTION_DAYS` 覆盖）天的旧日志文件；长驻进程跨天时也会顺带清理一次
- **时间戳格式**：日志条目使用 `YYYY-MM-DD HH:MM:SS` 格式
- **终端同步**：终端输出同时带有 `HH:MM:SS` 时间戳前缀，便于实时观察

### 日志内容

日志文件包含以下内容：

- CLI 启动和配置加载事件
- Agent 工具调用摘要（如 `[agent tool] Read: /path/to/file.py`）
- Agent 返回结果摘要（如 `[agent result] Task completed`）
- Agent 错误信息（如 `[agent error] API Error: 400`）
- Agent 输出文本（按消息边界汇总）
- 子进程输出（非 Claude agent 如 Codex/Kimi 的输出）

## `kc ask` 自然语言决策入口

`kc ask` 是受限自然语言决策入口，默认只生成计划并写入审计文件，不产生任何副作用。

### 基本用法

```bash
# 默认只输出计划
uv run kc ask "帮我判断现在应该创建 issue 还是启动任务"

# 显式选择 planner agent（默认 codex）
uv run kc ask "从 pending PRD 中挑一个最适合创建 issue 的任务" --agent codex

# 只打印计划，适合 CI 或脚本验证
uv run kc ask "现在可以跑一个 ready issue 吗" --plan-only

# 进入确认执行流程（TTY 中要求输入 decision_id）
uv run kc ask "从 tasks/pending/example.md 创建 issue" --execute

# 非交互执行（仅允许 low/medium 风险动作）
uv run kc ask "运行一次 dry-run 看看 ready 队列" --execute --yes
```

### 权限边界

- **白名单动作**：`show_status`、`run_deliberation`、`create_issue_from_prd`、`mark_issue_ready`、`run_once_dry_run`、`run_once`、`needs_clarification`、`no_op`
- **禁止动作**：`git_push`、`git_merge`、`git_reset`、`daemon`、任意 shell 命令、自动 merge、直接关闭 Issue、删除分支等
- **Planner 安全**：只读 planner / `kc ask` 的 agent 必须有**已声明的** `generate` 用途且该用途 `read_only = true`——门禁只读这个声明字段，不按 agent 名白名单判断（`factories/content_generators.py`）。当前内置注册表里 `codex`、`claude`、`kimi`、`pi`、`codebuddy`、`qoder`、`mcode`、`dsh` 都声明了 `read_only = true` 的 `generate`，因此都能作为 planner 启动；`opencode` 没有 `generate` 用途，会被拒绝并指名。注意这只校验**声明**：声明本身是否等于运行时真的只读，取决于各 agent 的 argv 是否带沙箱/只读开关（例如 `codex` 用 `--sandbox read-only`，而 `claude` / `codebuddy` / `qoder` 用的是 `--dangerously-skip-permissions`、`mcode` 用的是 `--permission full`，都不是沙箱级只读；`dsh` 用 `--permission-mode read-only` 沙箱预设，并声明 `read_only_enforced = true`）。

### 确认策略

- `--execute` 在 TTY 中要求输入 `decision_id` 确认写操作
- `--execute --yes` 只允许 low/medium 风险且允许非交互确认的动作
- 高风险动作（如 `run_once`）不允许 `--yes`，必须 TTY 交互确认

### 审计文件

每次计划写入 `logs/agent-runner/decisions/<decision_id>/`：

- `plan.json`：结构化计划
- `plan.md`：人类可读的计划摘要
- `context-summary.json`：决策上下文摘要

执行时还包含：

- `execution.json`：执行结果
- `execution.md`：执行摘要


## Backlog（待办队列）

管理终端提供 `/app/backlog` 页面，以 PRD 文件为粒度展示 `tasks/pending/` 与 `tasks/archive/` 中的任务全景；扫描 Markdown 文件时会排除文件名为 `README.md` 的目录说明文档。

### 视图说明

- 页面为两栏布局：左侧是受管理仓库列表（含启用/路径状态点），右侧是当前仓库的 PRD 画布与工具条。
- 默认只显示 `pending` PRD，勾选「显示已归档」后同时展示 `archived` PRD。
- 提供三种视图：依赖图（默认，按 PRD 依赖做拓扑分层绘制节点与连线）、时间轴、列表。列表视图按优先级（P0 → P3）与更新时间排序。
- 「时间轴」「列表」选择会通过 `PATCH /backlog/settings` 回写 `default_view`，但**只有该仓库已经存在「并发」策略行时才会落库**：`backlog_settings` 一行同时承载策略值与视图偏好，且 `max_parallel` 列 NOT NULL（未设置态不落哨兵值，见「全局调度」），所以从未设置过「并发」的仓库切换视图只在当前会话生效，刷新后仍回到默认视图；先设置一个「并发」策略值后，视图偏好即可持久。「依赖图」是纯前端默认视图，不回写后端（后端 `default_view` 仅接受 `timeline`/`list`）。
- 每个 PRD 卡片展示：标题、当前状态、验收清单进度、关联 Issue、依赖关系与下一步操作。

### 本地快照与后台刷新

`GET /api/v1/agent-runner/backlog/prds` 的数据源是**本地快照**而不是请求时实时扫描：
列表响应对每个 PRD 都要串行查多次 GitHub API，冷访问可达数十秒；快照机制把它换成
"立即返回上一次扫描结果 + 后台异步刷新"。

- 快照存放在 `~/.kedacode/console.db` 的 `backlog_prd_snapshots` 表，按
  `(repo_id, include_archived)` 各存一行完整列表响应与 `scanned_at`，进程重启后仍然有效。
- 读路径只做单行 SELECT：快照缺失、损坏或构建时间超过 5 分钟（300 秒，与后台同步间隔
  默认值对齐——避免页面停留时 30 秒一轮的全量 GitHub 查询耗尽 API 额度）时响应携带 `stale=true`，
  同时向协调器申请一次**非阻塞**的后台重扫（同一仓库同一视图在途只跑一次）；
  请求线程绝不等待扫描结果。「损坏」按列表响应的完整结构判定（含每条 PRD 与其依赖、
  `next_action` 的字段），结构不符即视同没有快照，坏数据绝不下发。
- `?force_refresh=true` 是页面刷新按钮的入口：不等到快照超过 TTL，直接排一次后台重扫；
  本次响应读取当前可用快照并置 `stale=true`。扫描通常仍在后台运行，因此常见为旧快照；
  若扫描在响应读取前已经结束，也可能直接读到新快照。前端据此保持 3 秒短轮询，直到后续响应确认快照已新鲜。
- 后台重扫复用 dashboard 已验证的同步循环模式（独立一条 `MonitorSyncScheduler` 循环 +
  按任务键去重的协调器），开关与间隔复用上面的**全局同步设置**；console 启动首圈为所有
  启用仓库补建默认视图快照（启动预取），「显示已归档」变体首次访问时按需构建。
- 「开始 / 全局开始 / 加入就绪」成功后立即为对应仓库申请一次后台重扫，列表在下一次轮询起尽快反映新状态。
- 重扫或写库失败时旧快照原样保留（响应不清空），下个周期自动重试；后台重建期间 GitHub
  查询失败会**中止本次重建**，不会把「查不到」降级成「未开始 / 被阻塞」写进快照——
  宁可让用户继续看上一份好数据，也不落一份网络抖动造成的假状态。已禁用/已删除仓库
  返回 400，其历史快照不会回流到页面。
- 页面展示「数据截至 HH:MM:SS」，旁边是刷新按钮：平时显示到下一次自动刷新的倒计时
  （节奏取自列表响应里的 `refresh_interval_seconds`，即全局同步间隔，默认 5 分钟），点击
  即可提前刷新；`stale=true` 时按钮显示「更新中…」并把轮询间隔临时缩短到 3 秒，拿到新鲜
  数据后恢复配置的间隔并重置倒计时。时间戳与按钮都是固定宽度、不换行，文案切换不会让
  表头换行把右侧按钮顶下去。没有快照时显示「正在同步…」空态；列表请求
  本身失败（后端不可达、仓库已移除等）时如实显示「加载失败」而不是伪装成正在同步。
- 旧的 30 秒内存缓存已整体删除，快照是列表读路径的唯一缓存机制；PRD 详情、验收证据、
  CI/CD、Autopilot 等点击时加载的接口保持每次实时读取不变。

### PRD 原文浏览

在任一视图（依赖图 / 时间轴 / 列表）选中 PRD，会打开统一详情：默认临时收起左侧仓库栏与 PRD 视图，让详情占满主内容区；页头「显示左侧栏」可恢复导航与 PRD 画布，关闭详情后回到常规布局。展开左侧栏后，列表与详情之间的分隔线可拖动调整比例；聚焦分隔线后可用左右方向键微调，按住 Shift 加大步长。详情头部展示标题、状态、路径与动作，下方是可扩展的标签容器。

- 默认标签「PRD 原文」按需拉取该 PRD 的完整 Markdown 原文并渲染——标题层级、表格、代码块与验收清单的勾选状态都会保留。窄屏自动退化为上下堆叠，不引入 modal 或第二个路由。
- 原文经只读端点 `GET /api/v1/agent-runner/backlog/prds/{encoded_path}/content` 获取，路径编码与「开始此 PRD」按钮复用同一套 base64url 约定。
- 只有 `tasks/pending/` 与 `tasks/archive/` 下后缀为 `.md` 的文件可读；目录穿越、绝对路径、非 `.md` 后缀与符号链接逃逸一律返回 4xx，响应体不含任何文件内容。
- 全文按需单独取，`GET /backlog/prds` 列表响应仍只携带元数据，不随 PRD 篇幅膨胀。
- 读取失败（PRD 已被删除、后端不可达等）时详情视图显示明确错误态并提供「重试」，不会白屏或永久加载。

### 状态映射

PRD 的 GitHub Issue label 被映射为统一状态：

| 状态 | 来源 |
|---|---|
| 未开始 | 无 Issue 或 Issue 无 workflow label |
| 就绪 | `agent/ready` |
| 运行中 | `agent/running` |
| 监督中 | `agent/supervising` |
| 待审阅 | `agent/automated-review-passed` 或存在 open PR |
| 失败 | `agent/failed` |
| 阻塞 | `agent/blocked` |
| 已合并 | Issue 关闭且 PR 已合并 |
| 已归档 | PRD 位于 `tasks/archive/`：执行侧交付已完成，**不等于已验收**——验收状态看 PRD 顶部横幅（🧍 待人工验收 / ✅ 已验收） |
| 等待中 | 依赖未满足 |

### 单个开始

三种视图都可以在详情头部「开始此 PRD」——包括默认视图依赖图里的节点（过去只有时间轴/列表有这个入口）。按钮的可见与禁用由同一个 `canStartBacklogPrd` 规则决定：`state` 为 `not_started` / `ready` / `failed` / `waiting` 且没有 `block_reason`。存在未满足依赖时按钮禁用并显示阻塞原因，不允许绕过依赖门禁。点击后后端会：

1. 若 PRD 无 Issue，调用 `create_issue_from_prd` 的安全路径（`publish_prd=True, queue_ready=True`），在 PRD 成功发布到 base branch 后添加 `agent/ready`。
2. 若 PRD 已有 Issue，直接添加 `agent/ready` 并移除 `agent/failed`。
3. 启动一次 `kc run` 托管进程（按该 PRD 的 Issue 定向执行，即 `kc run --issue <N>`）。

`ready`（就绪）的点击语义是**立即定向执行**：就绪表示 Issue 已在队列里等 daemon / autopilot 领取，队列没有消费者（daemon 未运行、自动推进关闭）时这就是唯一的显式启动入口。点击不会改变标签状态，直接以 `kc run --issue <N>` 定向执行该 Issue——等效于终端里的显式 run，不等队列。运行中 / 监督中 / 待审阅 / 已合并 / 已归档仍不可启动。

启动成功后页面会立刻重新拉取该仓的 PRD 列表，并把详情头部状态刷新为服务端返回的最新状态——不是本地乐观值，也不是只弹一个 toast。

「全局开始」与「停止全局调度」：前者仍是一次性批量启动，但并发数**不再由这次点击持久化**——它按当前生效并发上限放行（见下文「全局调度」与「持续调度」）；后者仍只清空等待队列。它们与仓库级 Backlog 自动推进开关是两件事，见下两节。

### 验收证据浏览（归档 PRD）

勾选「显示已归档」并选中已归档 PRD，详情里会出现「验收证据」标签，展示该 PRD 在仓库中**当前仍保留**的报告与附件——不用离开 Backlog 去编辑器里翻目录。

- 事实源是仓库里配置证据目录下该 PRD 的子目录（默认 `tasks/evidence/<prd-stem>/`，显式 legacy 目录沿用扁平语义），由既有的 `resolve_evidence_dir` 单一入口解析。
- 清单只列一层普通非隐藏文件，带文件名、大小、类型与角色（证据报告 / 验收报告 / 验证计划 / 附件）；Markdown 与纯文本可内联预览，图片直接显示，其它类型可下载。数量与大小来自真实 `stat`，**不会**用验收清单的勾选数冒充文件数。
- 归档后 Issue 上的临时证据 orphan 分支会被清理，因此这里承诺的是仓库保留的长期事实源；历史 PRD 若本来就没有证据目录，页面显示「尚无可用证据」与实际查找位置，而不是报错或空白。
- 访问边界：文件名以 base64url token 传递，解码后必须是证据目录的直接子文件；路径穿越、符号链接逃逸、子目录伪装与超过 10 MiB 的文件一律返回 4xx，不泄露仓外内容。服务端每次请求都重新读盘，不做任何缓存。

### 仓库级 Backlog 自动推进开关

Backlog 顶部为当前选中仓库提供「Backlog 自动推进」开关，写入该仓库根目录 `.kedacode.toml` 的 `[agent_runner.backlog].auto_advance`。它只控制 daemon 是否持续发现、晋升并补位 pending PRD，不改变合并配置。

- 只改这一个布尔键：注释、顺序、同级键与未知子表在写回后逐字保留，写入采用同目录临时文件 + 完整加载校验 + 原子替换；写成功与否以**写后 fresh load 的生效配置**为判据，页面显示的值就是重新读出来的值。
- 修改后不要求重启 console：daemon 每轮本来就读取对应仓库上下文，最迟下一轮生效；正在进行的那一轮不会被中断，页面文案写的是「将在下一轮生效」。
- 页面把三件事分开显示，缺哪件都给出明确降级文案：
  - **Backlog 自动推进是否开启**（自动发现、依赖解锁、队列补位）；
  - **daemon 是否运行中**（状态来自既有 process supervisor 记录；daemon 没跑时显示「自动推进暂不执行」，开关值仍可保存，可用 Processes 页面启动 daemon）；
  - **全局自动合并是否启用**（`autopilot.enabled` 与 `safety.auto_merge` 是否同时为真）；单 PRD 可在启动时单独授权。
- 同排显示该仓库的生效并行上限及来源：「并行上限 N（页面设置 / 配置文件）」；页面未保存时输入框占位「未设置」，已保存时可点「恢复为配置文件值」删除设置行。daemon 若启动时显式传入 `--concurrency`，该旗标对这个 daemon 进程优先于页面设置；控制条不读取进程旗标，核对 daemon 当前值应看其 `Parallel limit` 日志。
- 开启 Backlog 自动推进不会联动开启全局合并配置；全仓自动合并仍要求 `autopilot.enabled` 与 `safety.auto_merge` 同时为真。Backlog 的单 PRD 选项只授权目标 Issue，不改动全局配置。
- 目标仓没有 `.kedacode.toml`、配置非法或不可写时返回 409，原文件保持不变。

### 全局调度

Backlog 顶部的「并行上限」是仓库级页面设置（1–10，可以从未保存），生效并行上限全仓只有一个口径：

```text
并行上限 = kc daemon run --concurrency（仅该 daemon 进程）
        > Backlog 页面设置
        > 配置文件 max_concurrent_issues
        > 内置默认 3
```

- 页面从未保存 = 使用配置文件值（存储层就是「没有设置行」，不落一行伪造默认值）；页面设置高于或低于配置文件都直接生效；「恢复为配置文件值」= 删除该仓设置行（副作用：默认视图一并回到「列表」，且在该行重新建立之前视图偏好无法再持久，见上文「视图说明」）。
- 点击「全局开始」：按**控制台解析出的生效上限减去仓库内 open `agent/running` Issue 数**一次性批量启动——扫描所有无依赖且可安全进入 ready 的 pending PRD，按优先级排序，同时启动最多 `max(0, ceiling − running)` 个；超出槽位的进入 `backlog_queue` 等待队列。running 数覆盖没有 Backlog PRD 锚点的任务；查询失败时本次全局开始报错且不启动任务。请求体只带 `repo_id`，这次点击**不写设置**；改并发只能通过「并发」输入框落库。若 daemon 使用了显式 `--concurrency`，全局开始仍按页面设置与配置文件解析的值计算；控制台动作与 daemon 运行日志的 ceiling 可能不同，daemon 旗标覆盖的口径见上文。
- 系统扫描、槽位与等待队列语义不变；「停止全局调度」仍只清空等待队列，已运行的进程不受影响。

### 持续调度（Continuous Scheduling）

「全局开始」是一次性动作：启动后即使有 PRD 跑完，空出来的槽位也不会自动补位。持续调度补的就是这一环——把「对账 → 释放槽位 → 晋升下一批」做成一个幂等的调度阶段，由 daemon 在每个 pass 开始时自动执行，也可以手动触发。

调度阶段由 `core/use_cases/backlog_actions.py::advance_backlog_queue` 实现，一次 pass 分三步：

1. **对账（reconcile）**：把 `backlog_queue` 中 `queued`/`running` 的条目与 PRD 的真实 GitHub 状态对齐。
   - MERGED / ARCHIVED → `completed`，槽位释放。
   - FAILED → `failed` 并写入 `error_detail`（**失败泊车**），槽位释放；泊车条目不会被重试，需要人工在 `/backlog` 页面处理后再回到调度。
   - BLOCKED → 保留为 `running`，但**不占槽也不晋升**，等人工解除阻塞。
   - WAITING → 不动，依赖未满足的 PRD 继续等待。
2. **槽位核算**：`free_slots = max(0, ceiling - open agent/running 标签数)`。计数覆盖整个仓库，不要求 Issue 有 Backlog PRD 锚点；查询最多读到 ceiling + 1，用于显示超额下限。计数失败时保留对账、跳过本轮新补位，并把失败原因单独放在报告的 `running_count_error` 字段（`kc backlog advance` 输出为 `running count failed ...`）；`skipped` 只装被拒绝的 PRD 路径，错误句不会伪装成「某个 PRD 被跳过」。`ceiling` 走统一解析函数 `resolve_execution_ceiling`，优先级为 `kc daemon run --concurrency` > Backlog 页面设置的并行上限 > 配置文件 `max_concurrent_issues` > 内置默认 3，页面设置直接覆盖配置文件、不再与之取较小值；daemon 同一轮把同一个结果分发给补位闸门与 Phase 2 认领闸门。这里的命令行覆盖来自显式 `--concurrency`（若提供），否则来自页面设置与仓库配置；控制台显示与「全局开始」读页面设置与仓库配置，所以使用旗标覆盖时它们可能显示更高的 ceiling。「全局开始」与不带显式上限的 `kc backlog advance` 按仓库配置容量自解析。
3. **晋升（promote）**：候选集 = 队列中 `queued` 的条目 ∪ 新发现的未入队 pending PRD（**发现式入队**）。候选经依赖重算后过滤出 `NOT_STARTED` 且无 `block_reason` 的 PRD，按 `P0 > P1 > P2 > P3`、再按 `updated_at` 升序排序，最多晋升 `free_slots` 个。

排序与过滤复用 `_select_eligible_prds` 这一个共享 helper，手动「全局开始」与自动调度走的是同一段代码，两条路径不会漂移。

daemon 路径下的晋升**只**做幂等的 Issue 创建/复用 + 打上 `agent/ready` label，**不 spawn 进程**；真正的进程拉起仍由 daemon 的 Phase 2 在消费 `agent/ready` 时统一完成。该阶段仅在 `backlog.auto_advance` 时执行，任何异常都会被记录且不影响 daemon 后续阶段。这个开关正是 Backlog 顶部「Backlog 自动推进」所控制的那个值（见上文「仓库级 Backlog 自动推进开关」）；开关关闭后同一个场景零晋升。

#### 手动触发：kc backlog advance

```bash
# 预演：输出完整调度计划，零副作用
uv run kc backlog advance --dry-run

# 实际执行
uv run kc backlog advance --repo <repo-id>
```

`--dry-run` 会打印对账结果（completed / failed 泊车）、`ceiling=` 生效上限、`running=` 仓库级在跑数（超额时以「at least N」表示下限，查询失败时为 unknown）、`source=` 来源（继承 / 策略 / 受容量限制）、`free_slots`、将要晋升的 PRD 与因槽位不足继续排队的 PRD，但不写库、不建 Issue、不打 label。

#### 幂等与竞态

- 同一 pass 内重复执行不会重复建 Issue 或重复打 label；没有可晋升候选时是零写入。
- 已 `failed` 泊车的 PRD 不会被下一 pass 重新发现；已 `running` 的条目不会被重复晋升。
- 手动「开始」与调度阶段并发时不会双开：晋升只负责把 PRD 推到 `agent/ready`，进程拉起是单点行为。

#### 使用注意

- **开启持续调度后，`tasks/pending/` 的语义收紧为「放进去就会被自动执行」**。发现式入队会捡起任何满足条件的新 pending PRD，包括只是想先记下来的实验性草稿。不想被自动执行的草稿请放 `tasks/inbox/`（既有惯例），成熟后再由 PRD 流程升级到 `tasks/pending/`。
- **状态解析依赖 GitHub 可达性**：`gh` 调用失败时 resolver 保守返回（依赖判定不通过），本轮会少晋升而不是误晋升，下一轮 pass 自愈；调度阶段自身的异常只记日志，不影响 daemon 后续阶段。

### CI/CD 交付尾段与工作流修复

有 PR 的 PRD 在实现与本地验证结束后进入「等待真实 CI/CD」阶段：工作流持续刷新 GitHub checks，Backlog 右侧 `CI/CD` 标签同时展示原始 checks 状态与 Agent 决定/未验证说明。**checks 状态本身从不直接映射为动作**——Supervisor Agent 依据 checks 证据与 PRD 验收要求做一次判定，是否执行修复则由工作流连线决定。

内置 `delivery` 工作流默认连接 `supervisor -> repair_pr -> wait_for_ci`：需要修复时独立执行一次并等待新 head 的检查。自定义工作流没有该连线时，需修复的判定会转入 `agent/blocked` 并留下说明，不修改 PR 分支。旧的仓库全局 `post_pr_supervisor.auto_repair_ci`、单 PRD `kc:ci-auto-repair-policy` marker、Backlog 策略开关与 `kc backlog ci policy` 均已下线；遗留 `.kedacode.toml` 中的 `auto_repair_ci` 键只在解析时宽容忽略，不参与任何判定。

同一台机器上，监督与修复按 GitHub 仓库与 Issue 共享监督锁，避免多个进程同时处理同一个 PR。等待检查和执行修复期间保持 `agent/supervising`；执行异常且不再自动重试时使用 `agent/failed`，需要人工决定或缺少修复连线时使用 `agent/blocked`。

#### 多轮修复与重入去重

修复复用 `execute_repair`，由 Supervisor 生命周期配置的 repair agent 执行，Issue 不退回 `agent/running`。`repair_pr.max_activations` 限制节点激活次数，`post_pr_supervisor.max_repair_attempts` 继续限制共享修复预算。轮次事实源是 `post_pr_rework_requested` marker（`action=repair_pr_branch`）与 PR head SHA；同一 head 的修复请求幂等，最多执行一次。耗尽、修复失败或 worktree 不可恢复时停止自动副作用，问题保留在详情中，也可显式请求一次手动修复。

修复 Agent 若写了 commit request、但工作树没有文件变更，runner 将其作为空操作处理并重新运行仓库验证；验证通过后沿用当前 head，不创建空提交。验证失败时仍通过现有恢复提示回传输出，并受修复预算限制。

#### CLI 一等入口：kc backlog ci

```bash
# 只读观察；--json 输出与 Console Backlog API 的 ci_delivery DTO 同构（stdout 纯 JSON）
uv run kc backlog ci status --json --repo-id <repo>
uv run kc backlog ci status --prd tasks/pending/xxx.md --repo-id <repo>

# 显式单次修复（幂等、受门禁约束；--dry-run 零副作用报告）
uv run kc backlog ci repair --prd tasks/pending/xxx.md --dry-run --repo-id <repo>
```

`status --json` 的数据只走 stdout，进度与警告走 stderr。策略读写命令与 API 已删除；状态与手动修复仍由 CLI 和 Console API 共用 core 用例，写后 fresh 读取。

#### 失败语义

`PENDING`、GitHub 不可达与零 job / billing 限制导致的 aggregate FAILURE 都按原始观察展示（`unavailable` / 未验证），不会标成代码失败或通过，也不会仅因 FAILURE 自动触发 repair；问题卡只呈递 `checks_summary` 的原始摘要，不伪造 job 名、日志或根因。

### 依赖等待

PRD 的 `Delivery Dependencies` 小节会解析为两类依赖边（Issue 与 PRD 引用）：

- `Depends on tasks/issues: #42`：等待上游 Issue 关闭。
- `Depends on tasks/issues: tasks/pending/xxx.md`：等待上游 PRD 合并或归档。归档随交付 PR 一起合并进主线，解锁时机就是该 PR 合并；上游 PRD 可能带着 🧍 待人工验收归档（已归档 ≠ 已验收），下游照常解锁。
- `Depends on tasks/issues: tasks/archive/xxx.md`：视为已完成上游；默认 pending 视图不展示 archived PRD，但仍会用它们解析依赖。

存在未满足依赖的 PRD 显示为「等待中」并给出阻塞原因；无法解析的 PRD 引用显示为「依赖未解析」；形成环的依赖会标红提示修正。看板会标出每个环上的全部 PRD，包括自依赖和多个环重叠的情况。仅依赖环中任务的下游仍显示等待的直接上游。

## Idea Inbox（想法采集 + 草稿审阅）

`/ideas` 页面把现有的 `tasks/inbox/ideas.md` 原话日志接入管理终端，作为 PRD 待办队列的上游：用户先在 inbox 累积想法，AI 生成 PRD 草稿，人确认后才落入 `tasks/pending/`。该能力复用 `agent-runner` 命名空间下的仓库 registry 与 `IContentGenerator`，不引入第二个项目映射表。

### 事实源与目录约定

- `tasks/inbox/ideas.md` 保存 append-only 的原话与 AI 背景；标题中的 ID / `idea-status` 元数据可更新（例如 `## YYYY-MM-DD HH:MM · <source> · <author> (idea-id) <!-- idea-status: pending -->`），状态同步不会改动原话或背景块。
- `tasks/inbox/summary.md` 是 AI 派生的可重写总结，刷新时整文覆盖并在文件头明确标注「事实以 `ideas.md` 为准」。
- `/ideas` 根据待审阅草稿和活动 PRD 投影 `in_progress`，根据 `tasks/archive/` 中关联 PRD 投影 `completed`，并把状态写入对应标题标记；用户也可手动标记无 PRD 引用的旧想法为 `completed`，或明确标记 `abandoned`。
- `tasks/inbox/prd-drafts/` 存放待审阅的 PRD 草稿；文件名 `<YYYYMMDD-HHMMSS>-<slug>.md`，草稿顶部 metadata 块（`Draft Status: pending-review|approved|rejected`、`Source Idea Refs:` 等）由 `core/use_cases/idea_prd_drafts.py` 注入。
- 草稿经人在 `/ideas` 页面确认后复制到 `tasks/pending/`，命名为 `<PRIORITY>-<TYPE>-<YYYYMMDD-HHMMSS>-<slug>.md`；草稿状态同步改为 `approved`，并把目标 pending 路径写回 metadata。

### 页面视图

`/ideas` 将操作拆为「收件箱」「AI 总结」「PRD 草稿」三个视图。收件箱以列表 + 详情浏览想法，支持搜索、当前条目/历史切换和批量选择待处理想法；新想法表单默认收起，避免挤占浏览空间。AI 总结以 Markdown 渲染，手动编辑后保存到 `summary.md`；此操作只落盘调用方提供的总结文本，不会自动请求模型，也不会改写原话日志。PRD 草稿集中展示并提供待审草稿确认入口。

### API 端点（`/api/v1/agent-runner/idea-inbox/*`）

| 方法 | 路径 | 作用 |
| --- | --- | --- |
| `GET` | `/repositories/{repo_id}` | 读取 inbox 快照（ideas / summary / drafts） |
| `POST` | `/repositories/{repo_id}/ideas` | 前端追加想法到 `ideas.md` |
| `POST` | `/repositories/{repo_id}/ideas/{entry_id}/status` | 将想法标记为 `completed` / `abandoned`，或用 `pending` 恢复跟踪 |
| `POST` | `/repositories/{repo_id}/summary/refresh` | 将调用方提供的总结文本写入 `summary.md` |
| `POST` | `/repositories/{repo_id}/drafts` | 生成 PRD 草稿到 `prd-drafts/` |
| `POST` | `/repositories/{repo_id}/drafts/{encoded}/approve` | 草稿确认入 pending |
| `POST` | `/inbound` | 外部 IM / webhook 通用入站（签名校验） |
| `GET` | `/metadata` | 列出可用 priority / type 与 inbound 配置 |

### 跨平台接入（inbound）

`POST /api/v1/agent-runner/idea-inbox/inbound` 接受 provider-neutral 负载：

```json
{
  "provider": "feishu",
  "repo_id": "keda-main",
  "sender": "user-or-open-id",
  "text": "想法原文",
  "occurred_at": "2026-06-15T20:15:00+08:00"
}
```

安全要求：

1. 请求必须携带 `X-KC-Signature` header，值为 `sha256=<HMAC_SHA256(secret, raw_body)>`。secret 来自环境变量 `KEDACODE_IDEA_INBOX_INBOUND_SECRET`，**不写入** `config.toml` / `.kedacode.toml`。
2. `repo_id` 必须显式给出并能在 registry 中解析；缺少或被禁用则返回 `400`。
3. Feishu 等 provider adapter 只做 payload 转换：消息永远先写入 `ideas.md`（不会被猜项目路由到默认仓库，也不会直接创建 pending PRD）。如果消息只携带 `@项目名` 而没有 `repo_id`，adapter 应当返回明确错误或把消息放进 `unassigned` 队列；当前实现要求 `repo_id` 显式。

签名计算的 body 必须是 HTTP 请求的原始字节（不要重新序列化后再 HMAC），以免空格 / 字段顺序差异导致签名失败。

### 安全边界与已知限制

- secrets 不进 `config.toml` / `.kedacode.toml`；inbound secret 走环境变量。
- 草稿 AI 生成复用 `IContentGenerator` / `generated_content.py` 模式，不新增 LLM SDK；当 generator 不可用时草稿退化为带原话摘录的 fallback 模板，待人补全。
- Idea → Draft → Pending 三段是单向流：草稿不会自动跑 runner，必须等人在 `/ideas` 确认才进入 pending。
- `/ideas` 默认展示待处理与进行中想法；已完成与已放弃项目默认收起，可切换查看全部历史。进行中 / 已完成可由关联 PRD 的存放位置推导；用户也能显式标记完成、放弃或恢复跟踪。
- 飞书自定义机器人 webhook 主要用于向群发送消息，不应被当作入站通道；事件订阅或自建通用 inbound 才是正确路径。

## 本地记忆与 Loop 后台学习（Memory Persistence & Loop Learning）

Agent Runner 保留短期运行事实、手写项目约定、已晋升 skills 与历史草稿读取。发布路径不再同步调用模型蒸馏 skill；Runner 只记录 loop 的实际运行结果并入队，由全机单一的 `memory_worker` 独立整理。学习失败、延期或 worker 停止不会改变业务交付终态。`MemoryConfig.auto_promote` 默认关闭，首期没有正式 skill 导出命令。

Loop 记忆的 canonical revision、来源事件、后台任务、lease 与 tombstone 存在本机 Console SQLite。loop 的稳定 `memory_scope_id` 和 Issue occurrence 绑定存在 `~/.kedacode/loop-state.json`；同一已登记仓库的多个工作副本共用 scope，不同仓库或重建后的 loop 不因名称相同而共享。数据库/API/CLI JSON 中时间为带偏移 UTC；浏览器与 CLI 人读时间按本地时区展示。默认只在本机保存，不会跨机同步；逻辑删除会阻止新上下文采用和旧事件自动复活，但不物理清除运行日志或备份。

后台整理首选声明强制禁工具的 `judge` profile；只有 `generate` 明确设置 `read_only_enforced = true` 时才允许降级，并在空临时目录运行。模型子进程和常驻 worker 只拿到运行所需的基础环境白名单，不继承 GitHub/API 密钥环境变量。没有安全且已安装的执行器时任务进入 `deferred`，不会静默改用普通可写执行器。Windows 可用 `kc memory process --once` 推进队列；macOS/Linux 可启用受管常驻 worker。

### 数据落点

| 用途 | 路径 | 格式 |
|---|---|---|
| 短期记忆摘要与详情引用 | `~/.kedacode/memory/short_term/<repo_identity>/<issue_number>/context.json` | JSON |
| 完整 attempt detail | 同目录下 `attempt-details/<sha256>.log` | UTF-8 文本 |
| 历史长期记忆（项目约定 / 模式） | `<repo_path>/.kedacode/memory/long_term/<category>/<topic>.md` | Markdown + YAML front matter，只读兼容 |
| 历史 Skill 草稿 | `<repo_path>/.kedacode/skills/drafts/<name>.md` | Markdown + YAML front matter (`draft: true`)，只读候选 |
| 已晋升 skill | `<repo_path>/.kedacode/skills/<name>.md`（默认；可配置） | Markdown + YAML front matter (`draft: false`) |

注：相对路径 **相对目标仓库主检出根** 解析，而不是相对每个 Issue 的工作副本。

- `<repo_identity>` 是 canonical 主检出路径的 SHA-256；哈希只用于本机短期目录隔离，不依赖仓库名或 registry `repo_id`。迁移主检出路径会生成新的本机身份。
- 存储层生成仓库分区名、长期记忆的类别和主题名、Skill 草稿名时，先去掉首尾空白，空值用 `default`。字母、数字、`-`、`_` 和 `.` 保留，其他字符逐个换成 `_`。短期记忆还会把单独的 `.` 和 `..` 分区名分别换成 `_` 和 `__`。
- `context.json` 的 `summary` 和每个 attempt 的 `detail` 只保留详情中的首条有效诊断行（跳过空行、代码围栏和 `stdout:` / `stderr:` 标签），最多 240 个字符；完整文本通过相对 `detail_log_path` 引用。`final_solution` 也使用同样的摘要与日志引用格式。
- 读取新格式时，store 会把可用详情日志还原成完整文本，因此成功后的 Skill 蒸馏仍会收到完整 attempt history 和 final solution。缺失、非法、越界或指向目录外的符号链接会保留 JSON 中的摘要，不中断读取。
- 旧版仓库内 `<repo_path>/.kedacode/memory/short_term/<repo_id>/<issue_number>/context.json` 仅作为只读 fallback；自定义 `base_dir` 还会只读查找该路径下的旧 `repo_id` 分区。旧版 `issue-<N>` 分区也兼容。读取不会迁移、覆盖或删除旧文件。全局默认目录不会按 `repo_id` 猜测或读取无身份的旧分区。

### 锚点与并发语义

- `config.toml` `[agent_runner.memory]` 的相对 `base_dir` / `skill_drafts_dir` / `promoted_skills_dirs` 仍解析到 `<repo_path>/<rel>`；绝对路径或 ``~`` 展开后的路径原样使用。
- `base_dir` 恰好等于默认字符串 `.kedacode/memory` 时，短期记忆默认写入 `~/.kedacode/memory`，长期记忆继续写入仓库下 `.kedacode/memory`。显式写出同一个默认字符串也采用此行为，因为无法区分它是默认值还是显式配置。
- 如需显式把短期与长期记忆都放回仓库，可把 `base_dir` 写成 `./.kedacode/memory` 或该仓库内的绝对路径；任意非默认自定义 `base_dir` 会同时控制短期和长期记忆。Skill 草稿与晋升路径保持现有独立配置。
- 例如，下面的配置会把短期与长期记忆都放到用户状态目录：

```toml
[agent_runner.memory]
base_dir = "~/.kedacode/memory/keda-main"
skill_drafts_dir = "~/.kedacode/memory/keda-main/skills/drafts"
promoted_skills_dirs = ["~/.kedacode/memory/keda-main/skills"]
```

- 写入通过共享 ``tmp + os.replace`` 原子写入器落盘；并发 context 更新采用 ``last-write-wins``，不会出现半写损坏文件。
- 运行时 `build_default_memory_services(worktree_path, config.memory)` 收到相对路径时会发 `logger.warning`，提示预期由 factory 绝对化；这是防回归告警，正常生产路径不应出现。

### 触发点

- `kc run <issue>` 启动：loop occurrence 命中后，Runner 冻结该轮 SQLite revision，并将同 loop 摘要、活动条目及 revision 覆盖游标之后的真实结果注入 prompt；没有完成的后台整理也不阻塞启动。现有手写项目事实与已晋升 skills 仍由 `core/agent/memory/memory_loader.load_relevant_memory` 按相关性以**目录形式**注入。
- `run_agent_until_committed` 每轮尝试结束：调用 `core/agent/memory/short_term_memory.save_short_term_memory` 保存紧凑上下文和独立详情日志；摘要由首条有效诊断行确定性生成，不调用模型，也不生成已完成事项清单。
- Runner 在运行开始前为已登记 loop occurrence 预登记 `run_id`、Issue 与固定记忆 revision；收尾阶段把 SHA、验证状态、推送状态与 PR 状态作为来源事实记录并原子入队。真实推送和成功发布分开表示；只有观察到发布结果才记为 `published`，人工接管会记为 `submitted_unpublished`。
- 执行 Agent 可从 `KC_RUN_ID` / `KC_REPO_ID` 继承上下文，按需调用 `kc memory note --text ...` 保存短观察。笔记必须属于已登记 run；它不会直接激活长期规则，也不是交付门槛。
- worker 复用现有模型调用观测，SQLite job 记录尝试次数、实际执行器、耗时与已知费用；价格不可确认时费用保留为空，不记作零。单轮最多自动重试两次，后续显示 `deferred`。
- 常驻 worker 不自动重试已延期 job；维护者修复执行器或配置后，可显式运行 `kc memory process --once` 推进一次 deferred job。该命令仍只处理一个任务。

### 管理 loop 记忆

```bash
kc memory show --repo-id my-repo --loop nightly --json
kc memory update --repo-id my-repo --loop nightly --entry <entry-id> \
  --expected-revision <revision> --text '更正后的经验' --json
kc memory disable --repo-id my-repo --loop nightly --entry <entry-id> \
  --expected-revision <revision> --json
kc memory delete --repo-id my-repo --loop nightly --entry <entry-id> \
  --expected-revision <revision> --json
kc memory set --repo-id my-repo --loop nightly --expected-revision <revision> \
  --no-learning-enabled --json
kc memory process --once --repo-id my-repo --json
kc memory worker start|status|stop --json
```

更新与删除使用 `expected_revision` 做 CAS；冲突返回退出码 `5` 并要求刷新。`delete` 是逻辑删除，会留下来源抑制记录。`learning_enabled` 与 `use_enabled` 独立：暂停学习仍保留事实记录，暂停使用不会注入记忆，也不会暂停 loop 的业务调度。普通任务不启用全量长期经验自动采用，项目级自动经验保留为候选。

### 关闭与降级

- `config.toml` 的 `[agent_runner.memory] enabled = false` 关闭该仓库的 loop 记忆读取与后台学习；现有手写项目约定、历史草稿和已晋升 skill 按既有配置位置读取。
- `auto_promote = false` 是默认值；历史草稿作为只读候选展示，不会自动晋升到 `.kedacode/skills/`。首期不提供正式 skill 导出命令。
- 维护者可手工创建 `<repo_path>/.kedacode/memory/long_term/facts/<topic>.md` 写入项目约定，runner 会在相关 Issue 的 prompt 中自动引用。

### 与已有机制的关系

- **不替换** checkpoint / WIP commit 机制：短期记忆只存上下文摘要，文件状态仍由 git 与 checkpoint 负责。
- **不替换** hooks（如 `check_guidelines_consistency.py`）：hooks 负责静态检查；loop 记忆只作交接辅助，不能更改权限、验证或发布规则。
- **不修改** 外部 agent CLI 协议：所有注入通过 runner 侧 `build_prompt` 完成。

## 回环服务进程的身份与回收 {#candidate-service-identity}

后端的 `CandidateServiceManager` 用于管理受信任的本地回环服务。它依赖 macOS 或 Linux 的 POSIX 进程组，缺少支持时拒绝启动。模块本身不启用跨仓运行，也不提供文件系统或网络沙箱。

macOS 框架解释器可能改写启动路径。服务就绪时，管理器会核对进程组、创建时间、监听端口、实际可执行文件和参数，再保存实际命令行。恢复后只对身份完全匹配的服务发信号。调用方应保留 `stop_or_retain` 返回的非空句柄，确认停止后再替换服务。启动超时的兜底回收只针对仍持有的直接子进程。

## 容器化运行（Containerized Runner）

> **Windows**：本能力依赖 POSIX 进程组，Windows 原生不支持（入口会直接报错）。支持范围见[安装指南](../getting-started/installation.md#windows)。

kc 默认跑在本机，需要本机预先安装你打算使用的 agent CLI（内置注册表提供 codex / claude / kimi / pi / codebuddy / qoder / opencode / mcode / dsh 的形态，但只有装了对应 CLI 才能真正跑起来）以及 gh / Node / uv / just / git 等工具链。当本机还同时用于交互式 AI 编程（例如通过 cc-switch 切换多个 claude 账号）时，daemon 进程会与本机共享 `~/.claude`、`~/.codex`、`~/.kimi-code` 配置，账号切换会污染正在跑的任务。

`kc container` 子命令组提供"把 runner 跑进 Docker 容器"的纯 opt-in 能力：

- 容器内预装全套工具链（claude / codex / kimi / gh / Node / uv / just / git + kc 自身）。
- 认证通过 `kc container auth import` 一次性快照到 `~/.kedacode/container-auth/`，与本机 cc-switch 当前 profile 隔离；本机 cc-switch 后续切换不影响容器。
- 目标仓库挂载进容器，agent 在挂载目录的 `.kc-worktrees/` 建 worktree，宿主机可直接 `kc worktree open` 接管。
- 单仓库先跑通（一个容器跑一个仓库的 daemon）。

### 一次性导入认证

在 cc-switch 切到要给容器用的账号后：

```bash
kc container auth import
```

产出 `~/.kedacode/container-auth/<派生目录>/`，派生规则是去掉 `~` 与各段引导点：`claude`、`codex`、`kimi-code`、`pi/agent`（pi 的 `auth_home` 是 `~/.pi/agent`），以及内置注册表里其它声明了 `auth_home` 的 agent——`codebuddy`、`qoder-cn`、`config/opencode`、`dsh`（opencode 的 `auth_home` 是 XDG 路径 `~/.config/opencode`，所以派生结果有两段）。每个子目录含：

- claude: `settings.json`（含 `ANTHROPIC_AUTH_TOKEN`、`ANTHROPIC_BASE_URL`）+ `skills/`
- codex: `auth.json`（`OPENAI_API_KEY`）+ `skills/`
- kimi: `config.toml` + `credentials/` + `oauth/` + `device_id` + `skills/`

运行时状态（`history.jsonl`、`sessions/`、`cache/`、`paste-cache/`、`file-history/` 等）**不会**复制进容器。目标根目录权限 0700，仅宿主用户可读。

想换容器用的账号？本机 cc-switch 切过去再跑一次 `kc container auth import`（覆盖）。

### 准备 GitHub Token

`gh` 在 macOS 用 keychain 存 token，容器读不到。`kc container up` 从当前 shell 环境变量（或 `--gh-token`）读取 `GH_TOKEN` 并注入容器，因此需在启动容器前导出：

```bash
export GH_TOKEN="$(gh auth token)"
kc container up --repo /absolute/path/to/your-repo --repo-id keda
```

> 注意：写入目标仓库 `.env.local` 不会生效--`kc container up` 不加载仓库级 dotenv，只读 shell 环境变量与 `--gh-token` 参数。若希望持久化，把 `export GH_TOKEN=...` 放进 shell rc 或用 `--gh-token` 显式传参。

### 启动容器 Runner

```bash
kc container up --repo /absolute/path/to/your-repo --repo-id keda
```

- `--repo` 指定目标仓库绝对路径（也可用环境变量 `REPO_PATH`）
- `--repo-id` 是 `config.toml` 里 `[agent_runner.repositories.<id>]` 的 id；传入后 kc 会先检查同 id 的本机 daemon lock，若已有活 daemon 则拒绝启动并提示先停本机 daemon（避免两个 daemon 抢同一个 `agent/running` Issue）
- `GH_TOKEN` 自动从环境变量（或 `--gh-token`）注入到容器内 `gh` CLI

容器内 `kc daemon` 走与本机完全一致的执行路径：轮询 Issue → 建 worktree → 调 agent CLI → 验证 → commit → push → 开 PR。

### 本机可见 Worktree

agent 在容器内建的 worktree 落在挂载目录的 `<repo>/.kc-worktrees/issue-<N>/`，宿主 IDE 可直接打开：

```bash
kc worktree open
ls /path/to/your-repo/.kc-worktrees/
```

容器以宿主机 `os.getuid()`/`os.getgid()` 运行，worktree 文件属主 = 宿主当前用户，非 root。

### 查看日志与停止

```bash
# streaming 容器日志
kc container logs

# 停止容器（保留容器外的工作目录、container-auth 快照）
kc container down
```

### 容器日志轮转与宿主缓存清理

runner Compose 为 Docker `json-file` 日志设置 `10m` 单文件上限和最多 `5` 个轮转文件。宿主机需要回收 Docker 镜像或当前 Buildx builder 的构建缓存时，先预览：

```bash
kc container gc --dry-run
```

`kc container gc` 默认只预览；确认候选后才显式执行：

```bash
kc container gc --apply
```

清理只针对没有容器引用的悬空镜像，以及 Buildx 标记可回收且最后使用时间明确超过 90 天的缓存记录。可用 `--cache-retention-days <天数>` 调整 build cache 保留期；Docker 只给出粗略相对时间且无法证明已超过保留期时，命令会跳过该记录。Buildx 缓存属于当前选中的 builder，可能包含其它本地项目构建产生的缓存。命令逐项报告扫描、符合条件、删除、跳过和失败数量，并显示宿主根文件系统已用与可用空间。Docker/Buildx 无法扫描或删除时会报告失败并返回非零状态。

此命令作用于当前 Docker host：悬空镜像和当前选中 builder 的缓存可能来自该主机上的其它本地项目，执行前应检查预览。它不会删除 Docker volume、bind mount、非悬空镜像或活动容器引用的镜像；镜像删除不使用强制选项。不要用 `docker system prune --volumes` 替代该命令。它是运营者显式运行的宿主清理工具，不会在普通本地 `kc daemon` 中自动运行；runner 容器也不挂载 Docker socket。

### 容器资产定位

runner 容器资产（`Dockerfile.runner`、`docker-compose.runner.yml`、`.env.example`、`kedacode-runner-entrypoint.sh`）随 keda 包发布在 `backend.engines.agent_runner.templates.runner_container/`，由 `kc container up` 通过 `importlib.resources` 自动定位。无需克隆 keda 源码，全局安装 `kc` 后即可使用。

资产路径解析：

```bash
uv run python -c "from importlib.resources import files; print(files('backend.engines.agent_runner.templates').joinpath('runner_container/docker-compose.runner.yml'))"
```

> **kedacode-runner-entrypoint.sh**：容器以 root 启动（不在 compose 顶层设 user），entrypoint 把 `/home/runner` chown 到 `RUNNER_UID:RUNNER_GID`，再用 `gosu` 切到目标 UID 跑 `CMD`。`gosu` 切用户时会按 `/etc/passwd` 重置 `HOME`（无对应记录时回退到 `/`）；宿主映射的 UID（macOS 501）在容器内通常没有 passwd 记录，entrypoint 会用 `gosu UID:GID env HOME=/home/runner KEDACODE_HOME=... PATH=... "$@"` 显式注入关键环境变量，让 `gh` / `claude` / `codex` / `kimi` 在 `RUNNER_UID != 1000` 的宿主机（如 macOS 当前用户 UID 通常是 501）上也能正常创建 `~/.config` / `~/.cache` 子目录。

### 排障速查

| 症状 | 可能原因 | 排查 |
|---|---|---|
| `docker: command not found` | Docker 未装 | `brew install --cask docker` 或装 Docker Desktop |
| 容器内 `claude --version` 失败 | kimi 安装脚本不可达 / npm 包镜像问题 | `docker compose -f <compose> run --rm kc-runner sh -c 'which claude; echo $PATH'` |
| 容器内 `gh auth status` 401 | `GH_TOKEN` 未传或过期 | `.env.local` 里确认 `GH_TOKEN=<有效 token>` |
| worktree 属主变 root | `RUNNER_UID`/`RUNNER_GID` 未对齐宿主 | `id -u` / `id -g` 与 `.env.local` 校对 |
| `kc container up` 拒绝启动 | 同 repo_id 的本机 daemon 已活 | `kc daemon stop --repo-id <id>` 后重试 |
| `kc run --dry-run` 在容器内失败 | 挂载仓库未 `kc init` | 进容器：`docker compose exec kc-runner kc init` |
| 目标仓库缺失 `agent/*` 标签：`kc` 无法识别可执行 Issue、贴不上目标状态标签，典型表现是 `gh issue edit` 报 label 不存在、Issue 卡在无法流转的状态 | 该仓库从未运行过 `kc labels sync`，或仓库初始化时间早于某些后加的标签（例如 `agent/rework-prd`） | 在目标仓库运行 `kc labels sync` 补齐缺失的 `agent/*` 标签（幂等，可重复执行；仓库根需已有有效 `.kedacode.toml`，否则先 `kc init`） |

### 架构边界

`kc container` 子命令严格遵循 `api → core → engines` 依赖方向：

- `cli_typer_container.py` 只做 Typer 参数解析；不直接 import `backend.engines.*`。
- `core/use_cases/agent_runner_container.py` 作为薄 facade，编排 daemon lock 互斥、env 注入、engines 调用。
- `engines/agent_runner/container_auth.py` + `container_ops.py` 是实现层，前者负责认证复制，后者负责 `docker compose` 子进程封装。

未引入 docker SDK 依赖；`container_ops` 仅通过 `subprocess.run(["docker", "compose", ...])` 调用 docker CLI。`dry-run` 模式完全跳过 docker 调用，便于 CI 验证。

### 与已有 `kc daemon` 的关系

- `kc container up` 与 `kc daemon` 是**互斥**选项：同一仓库不能同时跑本机 daemon 和容器 daemon。
- 不装 Docker 的用户零影响：`kc container` 全部子命令都是 opt-in。

<a id="agent-availability"></a>

## Agent 可用性：确认、本机引导与启动前门禁

配置里写着某个 agent，**不等于**这台机器上有它的可执行文件：`config.toml` 是机器级文件，
一台机器的选择复制到另一台就会让 runner 指向不存在的 CLI。本节给出"确认装了谁 → 按装了的
人选 → 跑之前先验证"这条链路，全部结论只来自一个事实源，不猜。

<a id="agent-availability-facts"></a>

### 可用性只有一个事实源

判定就是注册块 `bin` 字段按 `PATH` 解析（`shutil.which`），没有第二套嗅探、不看版本号、
不试跑。同一个序列化（`core/use_cases/agent_onboarding.py` 的 `agent_availability_entries`）
被三处消费，因此 CLI 与管理终端不会各说一套：

- `kc agent list`：人类输出把未安装标成 `missing (not found in PATH)`，机读输出给
  `available` 与解析到的 `bin_path`（未安装时为 `null`）。
- `kc agent presets`：每个预设附带它绑定的 agent 装没装（`agent_available`）——预设本身
  合法，仍可能在这台机器上跑不起来。
- 管理终端的生命周期矩阵与统一设置页：`agent_availability` 逐 agent 标注「未安装 / 路径」。

```bash
# 这台机器装了谁（只看 PATH，不读任何凭据）
uv run kc agent list
uv run kc agent list --json
```

<a id="agent-setup-guide"></a>

### 本机引导：`kc agent setup`

引导写的是**全局层**（状态目录 `config.toml`）的生命周期矩阵，落点与统一设置页、
`kc agent lifecycle set` 完全相同——它只是把"这台机器装了谁"变成可选项，不引入第二套配置。

```bash
# 交互式：按阶段菜单只列出本机可用的 agent（实现 / 校验 / 审核）
uv run kc agent setup

# 脚本化：显式点名，非 TTY 必须这样给（否则以用法错误退出，绝不猜一个 agent）
uv run kc agent setup --agent claude --yes
uv run kc agent setup --stage verifier --agent pi --yes
uv run kc agent setup --stage review --preset plan --yes   # 绑命名预设而非裸 agent

# 只读预览：打印可用性清单与将写的键，一个写锁都不取
uv run kc agent setup --dry-run --json

# 批量清理：移除全局层指向本机不可用 agent 的绑定（可用的不动）
uv run kc agent setup --fix --yes
```

行为边界，逐条都是可验证的：

- **同模型提醒**：引导会提示哪些审查阶段与实现阶段共用模型。比较规则见
  [Agent 模型预设](model-presets.md#cli)。
- **阶段闭集**：引导只管 `implementation` / `verifier` / `review`（一次轮次里真正会调用
  agent 的三个入口）。修复 / 收尾沿用实现者，其余阶段走 [Agent 模型预设](model-presets.md)
  的高级配置。
- **预设遮蔽必须解绑**：某阶段绑了命名预设时，该预设整体决定 agent，矩阵值永远不生效。
  所以 `--agent` 写矩阵之前会先解绑该阶段的预设（两次写入在同一把写锁里，顺序是先解绑再写
  矩阵），机读输出的 `unbind_stage_preset` 字段如实说明有没有发生。
- **校验失败不触达配置文件**：agent 没注册 → 用法错误（2）并指向 `kc agent add`；注册了但
  本机没装 → 未找到（3）；阶段名不在闭集里 → 用法错误（2）。三种情况都不取写锁，文件逐字节
  不变。`--dry-run` 同理，只是它带着合法选择以 0 退出。
- **`--fix` 只动全局层**：仓库层声明由该仓库维护，不在批量清理范围内；没有坏绑定时报
  "没有"并以 0 退出，不制造空写入。

<a id="agent-first-run-hint"></a>

### macOS 菜单栏 App 首次提示

首次在 macOS 交互式终端运行 `kc` 时，如果 `~/Applications` 和 `/Applications` 都没有 `KedaCode.app`，CLI 会先询问是否安装与当前 CLI 版本匹配的菜单栏 App。接受后下载对应架构的 DMG、校验 Release 校验和，并安装到 `~/Applications`；拒绝后可随时运行 `kc desktop install`。提示只出现一次，不显示在非 TTY、shell 补全协议、机器输出、帮助/版本和 `kc agent` / `kc completion` / `kc desktop` / `kc schema` 调用中。安装 App 不会改变 CLI 的 `uv` 安装方式；首次打开 App 仍可能需要 macOS 安全性确认。更多安装细节见[菜单栏 App 指南](desktop-companion.md)。

### 首启提示：一次性、永不阻断

第一次在**交互式终端**使用 `kc` 时，如果这台机器还没有任何显式选择，或配置指向的 agent
本机没装，CLI 会在 stderr 提示一次并指向 `kc agent setup` / `kc agent list`，同时在状态目录
落下 marker 文件 `~/.kedacode/.agent-setup-hint-shown`（同机不再重复）。这条路径有硬性门禁：

- 非 TTY、shell 补全协议进行中、机器输出（`--json` / `--output json`）、`--help` /
  `--version`，以及 `kc agent` / `kc completion` 子命令本身——一律不提示。提示文字绝不进入
  agent 消费的 stdout/stderr 数据流。
- 配置读不起来时静默让位：提示是附加价值，任何异常都不改变本轮命令的退出码与输出。

<a id="agent-pre-run-gate"></a>

### 启动前门禁：跑之前先确认，不要跑挂了才回退

`kc run` 与 daemon 在**认领 Issue、建 worktree 之前**执行同一份判定（实现 / 校验 / 审核三个
阶段，含各阶段绑定的预设），不可用就 fail-fast，退出码为未找到（3）。这挡住的是历史上最贵
的一类失败：一轮跑了几十分钟、烧完 token 之后才报"这个 CLI 不存在"。

```bash
# 被拦下时报出阶段 / 预设 / agent / 可执行文件，并给出下一步命令
uv run kc run --issue 42 --dry-run
```

- **回退链不能救"没装的主选"**：`agent_fallback_order` / 候选链的语义是"这个 agent 跑挂了
  换一个"，不是"这台机器没装就偷偷换人"。主选不可用时按未找到（3）退出，不做任何静默换人；
  临时换人必须显式 `--agent`（此时该阶段就按换进来的人判定，其余阶段仍按配置解析）。
- 默认配置不受影响：没有显式声明、或声明为 `auto` / `executor` 的阶段由运行期自己路由，门禁
  不制造第二条报错口径。绑定指向已删除的预设时同样按既有回落链走。
- 进程边界仍有兜底：可执行文件在 spawn 瞬间解析不到（PATH 竞态、刚被卸载）时，报错点名是哪个
  agent 在哪个上下文缺失，不会被误分类成"临时失败"后无谓重试。

<a id="agent-add-registration"></a>

### 自定义 agent 注册：`kc agent add`

接入本机自有的 agent CLI 时，注册块不必手写 TOML：

```bash
# 默认只预览将要写入的 [agent_runner.agents.<name>] 块，磁盘不动
uv run kc agent add myagent --bin myagent --arg=--print

# 校验通过才落盘（写全局配置）
uv run kc agent add myagent --bin myagent --arg=--print --write --yes

# 提示词经指定 flag 投递
uv run kc agent add myagent --bin myagent --prompt-delivery flag --prompt-flag --prompt --write
```

注册名非法、与既有 agent 重名、`output_protocol` 未注册、`prompt_delivery = flag` 却缺
`prompt_flag`——都在触达配置文件之前以用法错误（2）退出，文件字节不变。反过来，**bin 暂时
不在 `PATH` 上不会阻断注册**："先写配置、后装 CLI"是合法顺序，命令只在 stderr 提醒一句
not on PATH；装好后用 `kc agent list` 确认可用性，再 `kc agent setup --agent myagent` 选它。
注册块字段本身见下一节。

## 托管模式（Hosted Console 与自动资源清理）

托管模式让每个客户在**独立 Linux VM** 上跑一套 KedaCode runner，并暴露一个需要认证的公网 Console 来管理凭据与查看进度。它是可选的：**本地免费路径完全不受影响**，托管功能与维护策略默认关闭。

### 本地免费路径（默认，无需云端账户）

- 默认 `[agent_runner.hosted].enabled = false`。本机 `kc daemon` / `kc container up` 照常独立运行，不要求任何云端账户或云端连通。
- 本机 `kc console`（Operations Console）无论何种模式都只绑 `127.0.0.1` 回环，维持本机免登录的 no-op 会话——它不对外网开放，也不需要引导码。
- 托管维护（Issue 原始日志清理、运行摘要清理、磁盘准入）由 `[agent_runner.daemon].hosted_maintenance_enabled` 控制，默认 `false`；关闭时 daemon 完全不进入任何新清理分支。

### 何时进入托管模式

把 `[agent_runner.hosted].enabled` 设为 `true` 并配置 `public_base_url`（必须是一个 HTTPS 公网入口；明文 `http` 仅允许 `127.0.0.1`/`localhost` 的反向代理本机自检）。开启后：

- 后端只在托管模式挂载 `/api/hosted/*` 与 `/api/auth/*` 路由，并对所有 `/api/*` 装一层 fail-closed 认证中间件——**未认证的请求一律 401**。托管登录不会退化成本机 `local_auth.py` 的 no-op 会话。
- 对外 HTTPS 入口由运营者的反向代理（TLS）承担；KedaCode 只负责应用层认证与「必须 HTTPS」的配置校验。
- 运营者在 VM 上预先准备唯一仓库 checkout，并固定 `repository_id` 与绝对 `repository_path`。Console 不接收客户提交的主机路径；启动时会核对 checkout 的 GitHub `origin`、repo id 和 tmpfs 认证文件。
- 客户验证并保存该仓库 GitHub PAT 与 Agent API key 后，可以在凭据行点击「启动 runner」。宿主服务只启动配置绑定的单仓库容器；仓库不匹配、凭据未齐或 auth 根目录不是 tmpfs 时均拒绝启动。

托管相关配置项（`[agent_runner.hosted]`，除非显式写入否则按默认）：

| 键 | 默认 | 说明 |
|---|---|---|
| `enabled` | `false` | 托管总开关 |
| `public_base_url` | 无（enabled 时必填） | Console 对外 HTTPS 基址 |
| `session_ttl_seconds` | `28800`（8 小时） | 管理员会话有效期 |
| `runner_auth_root` | `/run/kedacode/runner-auth` | tmpfs 原生认证文件根（交付给 runner 的目录） |
| `repository_id` / `repository_path` | 无（需成对配置） | 本 VM 唯一允许启动的仓库 id 与运营者准备的绝对 checkout 路径；checkout 的 `origin` 必须匹配 Console 中验证的 `owner/repo` |
| `desktop_enabled` | `false` | 仅在该专用 Linux VM 的 Runner 容器中启动可选虚拟桌面；启用时构建桌面 profile 镜像 |
| `console_db_path` / `credentials_file` / `data_key_file` | 由产品状态目录派生 | 会话/审计存储、加密凭据、加密主密钥；均落在状态目录，不入库不入日志 |

### Hosted Runner 的 Agent 桌面操作与录屏

当 Agent 需要检查真实图形应用（不限于网页）时，运营者可在客户专属 VM 的 `config.toml` 中设置：

```toml
[agent_runner.hosted]
desktop_enabled = true
```

重新启动 Hosted Runner 时，托管控制器会构建 `desktop` 镜像 profile。镜像包含 Xvfb、Openbox、xdotool、scrot 和 ffmpeg；Runner 在容器内以非 root 用户启动 `DISPLAY=:99`。Xvfb 只提供本机 Unix socket、使用 `-nolisten tcp`，Compose 不开放 VNC/noVNC 或其他桌面端口。保持 `desktop_enabled = false` 时使用原有精简镜像并且不启动显示服务。

容器中的任意 shell-capable Agent 都可调用同一 `kc-computer` 工具：

```bash
kc-computer status
kc-computer screenshot --output /workspace/repo/current-screen.png
kc-computer click 420 260 --button left
kc-computer key Return
printf '%s' "$FORM_TEXT" | kc-computer type
kc-computer scroll down --steps 3
```

只有任务需要展示视觉操作时，Agent 才显式录屏，并将视频放进该 PRD/Issue 的 evidence 目录：

```bash
kc-computer record start --output /workspace/repo/tasks/evidence/<prd-stem>/rv-1-desktop-operation.webm
# Agent 在真实 Linux 桌面里启动并操作目标应用
kc-computer record stop
```

停止后会用独立 `ffprobe` 校验 WebM，并生成相邻的 `.actions.jsonl`。轨迹记录 UTC 时间、动作种类、坐标/滚动步数或输入字符数，不写入输入文本；视频只录屏幕、不录音，原始视频仍遵循 evidence 原始文件不入 Git 的策略。运行时不预装目标应用或浏览器，目标仓/VM 负责提供应用及其运行依赖。桌面关闭、显示缺失、参数越界或录屏无法结束都会返回非零状态，不伪造成功产物。

通过 `kc container up` 启动本地 runner 的直接 Compose 使用者如需实验桌面 profile，需在 Compose 环境同时设置 `KEDACODE_DESKTOP_ENABLED=true` 与 `KEDACODE_RUNNER_PROFILE=desktop` 并传 `--build`；Hosted Console 会根据 `[agent_runner.hosted].desktop_enabled` 自动传这两个值。

daemon 维护与磁盘相关键（`[agent_runner.daemon]`）：`hosted_maintenance_enabled`（默认 `false`）、`disk_low_watermark_bytes`（默认 10 GiB）、`disk_resume_watermark_bytes`（默认 15 GiB）。

### 首次引导：一次性引导码（由运营者在客户 VM 本地签发）

托管 Console **不开放自助注册**。第一位管理员密码通过一次性引导码设置，签发者是**在该 VM 上操作的运营者**（不是网页、不是远端 API）：

```bash
# 在客户专用 VM 本地执行；默认 24 小时有效，也可 --expires-in 30m / 2d / 纯秒数
kc console bootstrap-token create --expires-in 24h
```

- 原码**只在 stdout 打印一次**，经独立渠道（线下/加密 IM）交给客户，客户端只把它粘贴进网页首次设置表单。服务端仅存 SHA-256 摘要、**单次消费**、到期自动作废。
- 过期码或重放一律拒绝。再次 `create` 会使上一个**未消费**的码失效（重发是有意的、覆盖前一个）。
- `--expires-in` 非正数或格式非法 → 退出码 `2`（usage）；托管未开启时执行 → 退出码 `1`（本机 console 无需引导码）。

### 客户 Console 认证模型

- 每部署一个客户管理员；成功用引导码后设置管理员口令（服务端存 PBKDF2-HMAC-SHA256 加盐摘要，最低 12 位）。
- 登录走 `POST /api/auth/login`（口令）→ 下发 HttpOnly、SameSite 会话 cookie（仅在 HTTPS 源下设 `Secure`），有效期即 `session_ttl_seconds`；同一来源 15 分钟内最多尝试 5 次，超限返回 `429` 和 `Retry-After`，成功登录后清除计数；登出 `POST /api/auth/logout`。
- 未认证或会话失效后，凭据读写一律 401。

### 运行凭据：单仓库 fine-grained GitHub PAT

Console 指导客户自行创建**只针对目标仓库**的 fine-grained PAT：

- 创建入口：`https://github.com/settings/personal-access-tokens/new`。
- 仓库范围：Repository access → **Only select repositories**（单仓库）。
- 精确权限（首期最小集）：`Metadata: read`、`Contents: read/write`、`Issues: read/write`、`Pull requests: read/write`。
- **只接受 fine-grained PAT**：经典 token（`ghp_/gho_/…`）、`gh` 前缀 token、OAuth/session 一律格式层拒绝。
- 保存即经只读 GET 校验（身份 → 仓库可见性 → Issues/Pulls/Contents 读取探测），**绝不创建 Issue/PR/分支**；token 只进请求头，不进 URL/argv/日志。权限不足（403）→ `github_permissions_insufficient`、仓库不可见（404）→ `github_repo_inaccessible`、待审批/无效 token → 拒绝。校验不通过则保留旧值且**不启用 runner**。

### 运行凭据：Agent provider API key

首期仅支持 runner 镜像预装的三个 CLI 对应的 provider key；不接受 OAuth/session、认证文件上传或自定义端点：

| provider | 创建/撤销入口 | 计费前置 |
|---|---|---|
| Claude Code（Anthropic） | `https://console.anthropic.com/settings/keys` | Anthropic Console 已开通 API 计费 |
| Codex CLI（OpenAI） | `https://platform.openai.com/api-keys` | OpenAI 平台 API 账户有可用额度 |
| Kimi Code CLI | `https://platform.kimi.com/console/api-keys` | Kimi 平台 API 账户有可用额度 |

- **保存 key 不调用模型**，只做格式校验、状态记为「未验证」。
- 「测试连接」只有在页面显式确认费用提示后才发起**一次最小真实模型请求**（`max_tokens=1`），会产生上游费用；失败保留旧值并给出可操作原因。凭据未测试成功前不会启用 runner。
- 上游 key 的**创建与撤销始终在 provider 官网完成**；KedaCode 只保存/交付/删除本地副本，不代管上游。

### 凭据的保存、交付与生命周期（安全不变量）

- 每个 secret **按仓库加密保存**（Fernet 主密钥落在状态目录的 `data_key_file`），只通过 **tmpfs 原生认证文件**交付给该仓库匹配的 runner。
- 凭据设置和验证时只写入加密持久层；客户显式启动 runner 时才解密并 materialize 到 Linux tmpfs。凭据轮换前会先停止对应 runner 并清除旧 tmpfs 文件；停止失败则保留旧凭据，不接受新值。
- GitHub 与 Agent 凭据都验证通过后，客户可在 Console 点击「启动 runner」。服务只启动运营者预先配置的 `repository_id` / `repository_path`，并核对 checkout 的 `origin` 与凭据所属 `owner/repo` 一致。
- Console 的「停止 runner」会先停止容器再清除该仓库 tmpfs 明文，保留加密保存的凭据，之后可再次启动；无法确认容器已停止时不会清理文件或宣称停止成功。
- hosted Compose 只挂载该 checkout、对应的 repo 专属 tmpfs auth 目录，以及按 `repository_id` 命名的 Docker 状态 volume。该 volume 持久化运行历史、审计、队列状态和原始日志；宿主全局 KedaCode 状态目录（含其他凭据、数据密钥和 Console 状态）不会挂载，`kc container gc` 也不会清理 volume。
- secret **绝不进入** URL、浏览器本地存储、SQLite、日志、Compose environment、`docker inspect` 的环境值或命令行 argv。API 与页面只返回状态视图，不回显 secret。
- 更新（轮换）先验证再原子替换；成功后 runner 只使用新值。
- **Console 删除 = 停该仓库 runner + 清本地密文 + 清 tmpfs 副本**，但**不代替客户 revoke 上游**——上游 key/PAT 仍然有效，直到客户主动到 provider/GitHub 撤销。UI 会明确提示这一点。
- 归属边界：管理员口令/会话属客户；GitHub PAT 属客户 GitHub 账户；provider API key 属客户的计费账户；GitHub Actions secrets、项目 DB 凭据、SSH 私钥、反向代理 TLS 私钥**都不由该凭据 API 收集**，由客户/运营者在其自有基础设施管理。

### 信任边界与风险披露

- **同一 runner 内的 agent/代码可以读取该 runner 自己收到的 key**：隔离发生在「按仓库目录 + 单租户 VM」这一层，而不是对抗同进程内运行的代码。请只把可信仓库纳入托管。
- 跨仓库/跨客户读取负例由文件权限（owner-only）、路径逃逸防护与跨密钥解密 fail-closed 保证；真正的跨客户隔离来自每客户独立 VM 的部署边界。
- runner Compose **从不挂载宿主 Docker socket**；不含 DB/中间件 sidecar、不对公网开端口。

### CI、磁盘与维护

- 项目级数据库/集成检查仍由 **PR CI** 执行，GitHub required check 未绿即不声称集成通过——托管不改变 CI 权威门禁。
- daemon 每轮领取新 Issue 前查看仓库文件系统可用空间：低于低水位（默认 10 GiB）时**暂停领取新 Issue 但不杀在跑的 worker**，并输出已用/可用/总量；越过恢复高水位（默认 15 GiB）后自动恢复领取。探测失败或水位配置非法时 fail-closed 拒绝领取。
- 开启 `hosted_maintenance_enabled` 后，在全部 Issue worker 收尾时：清理安全的关闭 Issue worktree、删除 14 天前的 Issue 原始输出日志、按 90 天保留期删除已完成的 run/attempt 摘要（仅删旧终态行，保留 audit、queue settings、活动队列、已保存凭据与 Console sessions）。
- 宿主 Docker 缓存/悬空镜像回收是**手动、全主机**操作：先 `kc container gc --dry-run` 预览，确认后再 `kc container gc --apply`；它不 prune volume、不删活动容器引用的镜像。

### 退订与数据保留

退订一台托管部署时，按顺序：

1. 在 Console 删除各仓库凭据（停 runner + 清本地密文/tmpfs）；
2. 到 provider/GitHub **撤销上游 key 与 PAT**（本地删除不会让上游失效）；
3. 停掉该 VM 上的 runner/daemon 与反向代理；
4. 数据保留期（原始日志、运行摘要、退订时的整体删除周期）以 PRD 的 D-02 人工确认值为准，落配置示例后再生效。

<a id="new-agent-registry"></a>
## 接入一个新 agent（声明式注册表）

一个 agent 的全部调用差异——可执行文件、认证/skills 路径、各用途的 argv 片段、提示词投递方式、输出协议——都沉淀为**纯数据**的注册块（`[agent_runner.agents.<name>]`），由统一的命令构造器 `core/use_cases/agent_invocation.py` 组装。`src/` 下没有任何 agent 专有的分支代码：接入新 agent **不需要改 Python 代码**，只需写配置（内置 `codex` / `claude` / `kimi` / `pi` / `codebuddy` / `qoder` / `opencode` / `mcode` / `dsh` 的出厂默认已在代码注册表中生效）。

### 注册块字段表

agent 级字段：

| 字段 | 取值域 | 说明 |
|---|---|---|
| `bin` | 可执行文件名 | 按 `PATH` 解析，不内建嗅探 |
| `label` | `agent/<name>` | agent 路由标签（`choose_agent` 按注册顺序匹配） |
| `label_color` | 6 位 hex，不含 `#` | GitHub 标签颜色 |
| `label_description` | 任意文案 | GitHub 标签描述 |
| `auth_home` | 支持 `~` 的目录 | 本机认证/配置根目录；容器认证导入与用户级 skills 目录派生源 |
| `auth_include` | 相对 `auth_home` 的顶层条目 | 容器认证导入白名单 |
| `auth_exclude` | 相对 `auth_home` 的子路径 | 容器认证导入排除项（运行时状态、缓存等） |
| `project_skills_dir` | 相对仓库根的目录 | 项目级 skills 目录 |
| `supports_resume` | bool | 是否声明 CLI 支持按会话 id 续传 |
| `resume_args` | 字面量 argv 模板 | 通用续传参数；支持 `{session_id}` 占位符 |

profile 级字段（`profiles.<profile>`，用途为 5 种闭集：`run` / `deliberate` / `generate` / `repl` / `judge`）：

| 字段 | 取值域 | 说明 |
|---|---|---|
| `args` | 字面量 argv 片段 | 支持 `{cwd}` / `{worktree}` / `{prompt}` 占位符；**不做 shell 展开** |
| `prompt_flag` | 参数名 | 仅 `prompt_delivery = "flag"` 时使用（如 kimi 的 `--prompt`） |
| `prompt_delivery` | `argv_tail` / `flag` / `stdin` | 提示词投递方式 |
| `output_protocol` | 已注册协议 id（默认 `plain`） | 经 `kedacode.agent_output_protocols` entry point 注册表解析；内置 `plain` / `claude-stream-json` / `pi-json-lines` / `codex-json-lines` / `opencode-json-lines` / `mcode-json-lines` / `dsh-json-lines` |
| `tail_args` | 字面量 argv 片段 | 追加在展开器之后、提示词之前（如 codex 的 `["exec", "--json"]`） |
| `resume_tail_args` | 字面量 argv 模板 | 有续传 id 时替换 `tail_args`；适用于 Codex 这类需要切换续传子命令的 CLI，支持 `{session_id}` |
| `expand` | `"<展开器>:<flag>"` | 运行期参数注入；展开器为**闭集**（当前仅 `git_writable_roots`），如 codex 的 `"git_writable_roots:--add-dir"` |
| `read_only` | bool，默认 `false` | 是否为可验证的只读调用；只读决策入口（planner / `kc ask`）以此做 fail-fast 门禁 |

argv 组装顺序：`[bin] + args(占位符替换) + resume_args(若有) + expanders + tail_args`，再按 `prompt_delivery` 决定提示词落在 argv 尾部、指定 flag 后还是 stdin；当 profile 声明 `resume_tail_args` 且本次确实续传时，它替换 `tail_args`。字段的三层合并语义与 shell 展开边界详见 [配置说明](configuration.md#agent-runner-agent-registry)。

内置输出协议的实现模块在**包导入期**一次性导入
（`backend.engines.agent_runner.output_protocols` 的 `_import_builtin_protocol_modules`），
不在运行期懒加载：长驻进程（daemon / `kc run`）跨过一次代码更新后，运行期再从磁盘加载
实现模块会拿到**新**的实现、配上进程启动时导入的**旧**核心接口类，得到半新半旧的代码
快照——表现为 `'OutputRelayRequest' object has no attribute 'cancel_check'` 这类难以定位
的属性错误。启动时统一导入保证整进程同一份快照；因此**改动 runner 自身代码后需要重启
daemon / 重新起一次 `kc run`** 才会生效，运行中的进程不会热加载新代码。

### 自检流程（`kc agent doctor`）

配置写完后用 doctor 做只读自检，它按**与真实执行完全相同的路径**打印各用途的完整 argv：

```bash
# 列出全部已注册 agent 及各自声明的用途
uv run kc agent list

# 打印某个 agent 全部用途的命令行（含沙箱告警）
uv run kc agent doctor pi --all-profiles

# 机读快照（agent / profile / argv / prompt_delivery，稳定排序，可入 golden diff）
uv run kc agent doctor pi --all-profiles --json

# 列出全部已注册输出协议 id
uv run kc agent doctor --protocols
```

doctor 对三类坏输入分别非零退出并在 stderr 指名原因：agent 未注册、`bin` 不在 `PATH`、引用未注册协议。改完配置后先跑 doctor，再考虑投真实任务。写配置这一步可以用 [`kc agent add`](#agent-add-registration)（预览 / `--write` 落盘）代替手写 TOML；这台机器装了谁看 [`kc agent list`](#agent-availability-facts)，选谁作为阶段执行者用 [`kc agent setup`](#agent-setup-guide)。

### 直接调用执行器（`kc agent exec`）

需要主 Agent 或脚本脱离 GitHub Issue/PR 流程、直接调用已注册执行器（如 `codex`、`claude` 或自定义 agent）时，使用 `kc agent exec`：

```bash
# 默认可写（run profile），在当前目录执行并输出结构化 JSON
uv run kc agent exec --agent codex "检查并修复边界条件" --json

# 指定工作目录与只读模式（generate profile）
uv run kc agent exec --agent codex --cwd /path/to/repo --read-only "总结当前模块结构" --json

# 一次性指定模型与推理深度，或复用命名预设
uv run kc agent exec --agent codex --model gpt-5.3-codex --reasoning-effort high "审查改动" --json
uv run kc agent exec --preset review-codex --read-only "只读审查" --json

# 续传上一次返回的 session_id，或从 stdin 传入长提示词
uv run kc agent exec --agent codex --resume <session_id> "补齐单测" --json
uv run kc agent exec --agent codex - --json < prompt.txt
```

- **默认可写**：未传 `--read-only` 时使用执行器的 `run` profile；传入 `--read-only` 时切换为 `generate` profile。
- **执行器与模型解析**：复用 `build_agent_invocation`、输出协议中继与超时保护。未传 `--agent` 和 `--preset` 时默认沿用 `implementation` 阶段配置的执行器；同时传入冲突的 `--agent` 与 `--preset` 会立即以退出码 `2` 报错。
- **机读输出（`--json`）**：stdout 仅输出单个 JSON 对象，包含 `agent`、`profile`、`read_only`、`cwd`、`exit_code`、`text`、`stderr`、`duration_seconds`、`session_id`、`resumed_session_id`、`reported_model`、`preset`、`requested_model`、`requested_reasoning_effort` 与 `usage`（token 用量，不可用时为 `null`）。子进程非零退出时仍输出该 JSON 并透传退出码。

#### 边界：不是通用 sub-agent 通道

- **定位**：脱离 Issue/PR 的**单次批处理**调用；子进程运行期间不向 stdout 转发执行器流式增量，命令结束后才输出提取后的 `text`（`--json` 为单个 JSON 对象）。
- **不是**：子智能体进度订阅、按领域内容每 30 秒增量汇报，或 Issue 交付链上的实时盯盘（后者用本页「前台进度事件（`kc run --progress`）」的 `KC_PROGRESS` 阶段事件，以及「查看单个 Issue 的实时输出（`kc logs --issue`）」）。
- **需要流式或即兴调研**：主 Agent 优先**直连**原生 Agent CLI，或使用本页「原生执行器入口（`kc session` / `kc preview`）」把终端交给执行器；路由原则见[产品边界 · 主 Agent 与执行器调用边界](../project/product-boundaries.md#主-agent-与执行器调用边界)。

### 完整范例：pi

pi（`@earendil-works/pi-coding-agent`）的注册块如下（内置默认已生效；写进 `config.toml` 只是为了作为出厂注册块的可抄写参考）：

```toml
[agent_runner.agents.pi]
bin = "pi"
label = "agent/pi"
label_color = "7C3AED"
label_description = "Use pi for local runner execution."
auth_home = "~/.pi/agent"
auth_include = ["auth.json", "settings.json", "models.json", "skills"]
auth_exclude = ["sessions", "pi-crash.log", "models-store.json"]
project_skills_dir = ".pi/skills"
supports_resume = true
resume_args = ["--session", "{session_id}"]

[agent_runner.agents.pi.profiles.run]
args = ["--approve", "--mode", "json"]
prompt_delivery = "stdin"
output_protocol = "pi-json-lines"

[agent_runner.agents.pi.profiles.deliberate]
args = ["--approve", "--no-tools", "--print"]
prompt_delivery = "stdin"
output_protocol = "plain"
read_only = true
read_only_enforced = true

[agent_runner.agents.pi.profiles.generate]
args = ["--no-tools", "--print"]
prompt_delivery = "stdin"
output_protocol = "plain"
read_only = true
read_only_enforced = true

[agent_runner.agents.pi.profiles.repl]
args = ["--approve", "--print"]
prompt_delivery = "stdin"
output_protocol = "plain"
```

几个值得注意的取舍：

- pi 无内置沙箱，只读语义用 `--no-tools`（禁用全部工具）表达，因此 `generate` / `deliberate` 都声明 `read_only = true` 供只读门禁校验。
- pi 的 `-p/--print` 模式会把管道 stdin 并入初始 prompt，四种用途全部采用 `prompt_delivery = "stdin"`，规避长 prompt 撑爆 argv 上限。
- `run` 用途用 `--mode json` 输出 JSON Lines 事件流，由内置的 `pi-json-lines` 协议做流式渲染；其余用途走 `plain`。

doctor 对它的输出：

```text
pi · deliberate
  argv: pi --approve --no-tools --print
  prompt_delivery: stdin
pi · generate
  argv: pi --no-tools --print
  prompt_delivery: stdin
pi · repl
  argv: pi --approve --print
  prompt_delivery: stdin
pi · run
  argv: pi --approve --mode json
  prompt_delivery: stdin
```

接入后：`--agent` 参数、agent 路由标签、容器认证导入、live 面板协议渲染都会自动识别新 agent，无需任何代码改动。

### 内置 agent 的形态速查（codebuddy / qoder / opencode）

`judge` 用途（模型评测的评审调用）与 `generate` 的区别：`generate` 的 `read_only` 只承诺"不写文件"，工具仍能读取任意路径；`judge` 要求 agent 声明**禁用全部内置工具**的开关（`claude` / `codebuddy` / `qoder` 为 `--tools ""`，`pi` 为 `--no-tools`），调用时进程 cwd 是新建的空临时目录。没有这类开关的 agent（`codex`、`kimi`、`opencode`、`mcode`、`dsh`）**不声明** `judge`，评测页把它们标为"不可用"，宁可缺用途也不做无法验证的隔离声明。

这三个 agent 与前面四个一样是内置默认，注册块见 `config.toml`。它们各自有一处**容易踩的点**，接入或排障前先看这里：

| agent | bin | 形态要点 |
|---|---|---|
| `codebuddy` | `codebuddy` | 与 `claude` 完全同构（`-p` + `--output-format stream-json` + `--include-partial-messages`），四用途齐备，`run` / `deliberate` 复用内置 `claude-stream-json` 协议，并声明 `--resume <id>`。配置与凭据在 `~/.codebuddy/`。 |
| `qoder` | **`qodercn`** | 注册名与可执行名**不一致**：`qoder` 只是本机 shell 别名，`bin` 必须写 `qodercn`，否则 doctor 报 executable not found。它**没有** `--verbose` / `--include-partial-messages`；`run` 用 `-o stream-json`（包内 schema 与 claude 同形）走 `claude-stream-json`，prompt 经 stdin 投递（qodercn 1.1.89 已实测可不带 `-p` 非交互运行）；`deliberate` 保留 `-p` 并使用 `stdin` + `plain`。续传参数为 `--resume <id>`。配置在 `~/.qoder-cn/`。 |
| `opencode` | `opencode` | 非交互入口是 `run` 子命令（消息为位置参数）。**只声明 `run` / `deliberate` / `repl` 三个用途，刻意没有 `generate`**：它没有任何沙箱或只读开关，而 planner / `kc ask` 依赖 `generate` 用途上的只读声明做 fail-fast 门禁。输出用 `--format json` 走内置 `opencode-json-lines` 并提取 sessionID，续传参数为 `--session <id>`。配置在 `~/.config/opencode/`（XDG 路径）。 |

> 三者的容器支持不在本轮范围内：runner 镜像目前只预装 claude / codex / kimi，容器里选中它们会在启动子进程时报可执行文件不存在。

### 内置 agent 的形态速查（mcode）

`mcode`（MiniMax Code CLI）与上面几个一样是内置默认，注册块见 `config.toml`。它有一处**容易踩的点**，接入或排障前先看这里：

| agent | bin | 形态要点 |
|---|---|---|
| `mcode` | `mcode` | 非交互入口是 `exec` 子命令。提示词走 `--input -`（`stdin`）而非位置参数——Issue 提示词可能很长（PRD 全文 + 验收计划），位置参数有 argv 长度上限风险。输出用 `--output-format stream-json` 走内置 `mcode-json-lines` 协议并提取顶层 `sessionId`，续传参数为 `--session <id>`（实测能真正延续上下文）。配置在 `~/.minimax/`。**不声明 `judge`**：mcode 没有任何"禁用全部内置工具"的开关，声明 `read_only_enforced` 会是无法验证的假声明。 |

**关于 mcode 的 `--permission` 三档**：这是接入 mcode 时最容易踩的坑，实测结论（本机 v0.7.7）如下。

| 档位 | 实际行为 |
|---|---|
| `smart`（默认） | 非交互（`exec`）模式下工具照常执行，未卡在权限确认上。但不依赖它的自动放行策略更稳。 |
| `full` | 全自动放行，等价于 claude 的 `--dangerously-skip-permissions`。**无人值守跑 Issue 用这一档。** |
| `off` | **不关闭工具**。实测让它写文件照样写入、让它删文件照样删除——`off` 关掉的是**交互式权限询问**（`--help` 写明 `ask requires TUI/ACP`），不是工具能力本身。 |

因此 `mcode` 的注册块统一用 `--permission full`；**不要**把 `--permission off` 当成只读保证来用——那会得到一个假保证。

### 内置 agent 的形态速查（dsh）

`dsh`（DeepSeek Harness CLI）与上面几个一样是内置默认，注册块见 `config.toml`。它有几处**容易踩的点**，接入或排障前先看这里：

| agent | bin | 形态要点 |
|---|---|---|
| `dsh` | `dsh` | 非交互入口是 headless 表层：`dsh --profile headless --json`。提示词走 stdin（`-` 必须是唯一任务参数），避免长 prompt 撑爆 argv。事件流是 `session` / `status` / `text` / `thinking` / `tool_call` / `tool_result` / `final` / `error`，由内置 `dsh-json-lines` 协议渲染并提取顶层 `sessionId`。配置在 `~/.dsh/`。**不声明 `judge`**（没有禁用全部内置工具的开关）；**声明续传**：`--session-id` 沿用该 id 的持久化会话，要求同 cwd / 同 agent preset 且无存活 owner，跨 worktree 或换 preset 的恢复会在任务运行前 fail-fast。 |

**权限档与凭据前置**：`--permission-mode` 的合法值只有 `read-only` / `workspace-write` / `danger-full-access`。注意 `kc agent doctor` 的沙箱提示只认 `--sandbox` / `--ask-for-approval` 这类旗标，它不认识 `--permission-mode`，所以对 dsh 仍会打印 "writable but declares no sandbox/approval flag"——这是检测器口径，不代表注册块漏了权限档。`run` / `deliberate` / `repl` 用 `danger-full-access` + `--approval-policy never` 才能无人值守；`generate` 用 `read-only` 沙箱预设，并按该预设声明 `read_only_enforced = true`。dsh 的模型凭据不给 kc 读取：它要求 `DEEPSEEK_API_KEY` 存在于 **kc 进程环境**里（kc 的子进程环境是 denylist 净化档，凭据变量原样透传），缺失时会在模型调用前以 `MISSING_CREDENTIAL` 失败并退出 1，不会挂起。

### 未声明用途的行为

一个 agent 不必声明全部四种用途。请求它未声明的用途时 `build_agent_invocation` 会抛 `UnknownProfileError` 并列出该 agent 已声明的用途名，**不会**回落到别的用途或别的 agent。`kc agent doctor <name> <profile>` 同样会以非零退出码指名报错。

### 看板等待状态与 PR 值守

值守看板默认显示「活动任务」（运行、暂缓重试、阻塞、失败、等待和状态未知），已完成与已关闭
任务通过状态列的「全部」或对应状态筛选查看；搜索在当前筛选内生效。没有活动任务时会提示历史入口。
状态未知也排在历史任务之前，避免需要核实的任务被行数上限截掉。
本地建单或单 Issue 刷新写入的未入队观察，若没有任何执行证据（生命周期标签、运行 / 生命周期记录、
PR、认领、异常、失败摘要或执行工作区），不会进入值守看板；它们仍可在「仓库监控 → 全部」里按「未入队」查看。
手动全量或单仓库扫描完成后，同时重读仓库快照与任务摘要，再结束刷新状态；
任务列表不必等待下一次 15 秒轮询才反映已关闭等变化。

等待处理按当前标签与最近监督动作细分为「待执行」「待人工评审」「等待 CI」「待再次检查」。
`wait_for_checks` 表示上次检查正在等待 CI，不代表 CI 现在仍未完成；需再次监督确认。
旧版 `agent/review` 单独存在不能证明人工评审已就绪，保守显示待再次检查。
PR 值守状态独立探测本机托管及手动启动的监督进程，失败时显示未知。
值守运行中不代表当前正在执行任务，也不授予自动合并权限。
已结束运行的 Agent 与耗时标注为上次运行，耗时不因残留运行标签继续累加。
监控仍标记运行、但最近运行已经结束且没有更新的未收口运行窗口时，显示「状态未知」并说明冲突；
若 `agent/supervising` 的最近动作是 `wait_for_checks`，则显示「等待 CI」。`agent/supervising` 且最近执行
成功结束、生命周期账本可用、但时间线上**还没有任何 PR 后监督动作**时（PR 刚创建、第一轮监督尚未落事件），
状态为等待、等待原因是 `supervisor`，界面显示「待再次检查」，不再显示「状态未知」。发现更新的未收口
生命周期会话时仍显示「运行中」，不会被旧的等待动作覆盖。
若本轮本机工作流已明确失败，即使生命周期没有结束记录，看板也显示「失败」，耗时截止到工作流失败时。
旧版交付发布成功后，按时间线相同的关联规则读取最后一次独立 PR 监督。新版以主流程为准，单次调用报错或子图重试不会直接判定任务失败。
监督修复的新认领晚于上一轮结束、且服务端评论更新时间对应的租约仍有效时，
看板按新认领开启运行窗口，清空旧轮次的 Agent、模型、结果与耗时；同机认领也适用。
租约缺失、过期、同步失败或时间不合法时不凭认领推测运行中。
新认领晚于旧终态但租约缺失或刚过期时显示「等待认领同步」，清空旧轮次结果与耗时。
租约过期后再经过一个完整租期仍未续约，任务表显示「执行中断」。在详情的「状态与操作」中点「恢复执行」会重新读取认领。看板提示本身不授予执行权，租约缺失时也不会据此强制回收。
全量扫描、单卡刷新和认领后的首次更新均读取可信评论的服务器更新时间与 TTL；
心跳续租成功后同步单卡，避免 30 分钟全量扫描间隔超过租约有效期。
同一轮认领的简略更新保留已有租约，不同机器或开始时间的新认领不继承旧租约。
升级后需让旧版后台进程在当前执行结束后重新启动，单独重启 Console 不会更新旧进程。
队列外历史 Issue 的当前状态靠每轮扫描补读；单条补读失败（例如 Issue 已删除、转移后永久 404）
只让对应卡片缺少当前状态，不会把整仓快照判为不完整而停止刷新。
生命周期身份会跨重试复用；新一轮窗口优先取生命周期时间线最近的 started / claimed
事件，不使用 Issue 首次开始日期代替本轮开始时间，也不沿用旧结束时间、终态或旧轮次的模型与阶段。
仓库扫描失败时，看板保留上次快照并提示同步异常。只有任务自身的运行账本或生命周期记录了暂缓，才显示「暂缓重试」。任务列表、分栏和详情会说明原因。GitHub API 限流时，如果还要等当前认领租约到期，看板会提示“等待认领租约到期”。预计最早重试时间取本轮退避结束与最近一次成功续租预计到期时间中的较晚者，按浏览器本地时间显示。到期后由 Runner 在后续轮询中复核执行权，实际开始时间可能更晚。旧记录缺少有效时间或等待期已过时，只提示等待后续轮询，不按旧快照推算。实现已成功且仍带有 `agent/supervising` 标签时，看板保留已知的 CI 等待或复核状态，其他监督进度等待同步确认。缺乏判断依据的任务显示「状态未知」。

实现运行成功结束后，若 `agent/supervising` 与本轮生命周期的审查阶段一致，且账本记录了不早于实现结束时间的实现完成或审查开始事件，显示「运行中」并说明 PR 监督或修复尚未收口。该阶段使用独立的展示窗口，不沿用实现轮次的结束时间、执行器或成功结果；等待 CI、同步失败和生命周期终态仍优先处理。
同一会话已有终态事件时，后续 Token 观测事件不能使它重新显示为执行中。
运行标签和未收口账本都是观测依据，不证明执行进程此刻存活；卡片直接披露这一限制。

### 运行看板的已关闭任务

监控快照同时确认 Issue 已关闭、关联 PR 已合并时，运行看板显示「已完成」。
本机若仍有未收口的生命周期记录，任务详情的状态来源会提示这一点，原始事件与运行结束时间保持原样。
仅确认 Issue 关闭时，显示「已关闭」。如需立即同步远端状态，可单独刷新该卡片。
已脱离快照、但本机近 14 天最近一次运行仍是 failed / blocked 的 Issue 由全仓同步回写终态：这条路径只读 Issue
状态、不读 PR，因此**只会判为「已关闭」，不会判为「已完成」**；单卡刷新不触发这条回写路径。

缺少 Issue 监控快照的未收口生命周期记录显示为「未知」，不持续累计运行耗时。监控快照确认 Issue 已关闭后，关闭状态优先于旧会话。

### 运行看板阻塞原因

任务阻塞时，远端原因摘要按评论时间选择最新的 Runner Failed 或 Blocked 记录。
Blocked 记录展示完整 Reason 段落（最多 300 字符），不展示恢复命令；更新的阻塞记录覆盖历史失败原因。
本地历史运行记录仍独立展示该轮结果。

### 运行看板证据加载降级

看板「查看证据」优先打开人工验收清单。清单尚未生成时，入口会提示缺少人审页、列出已有的报告、截图和日志，
并在证据分支存在时提供 GitHub 入口。文件可单独打开，查看证据不会改变任务的验证或验收状态。

任务摘要会先检查本地证据；本地没有人审页时，再查询仓库的 GitHub 证据分支。索引失败或超过 8 秒
不会阻断任务列表或改变任务状态；已有 PR 的任务保留 Review 入口，弹窗会说明读取失败并允许重试。
用户主动重试会刷新分支索引并绕过后台查询冷却期。日常远端索引查询仍受 30 秒冷却期限制。
单张内联图片读取失败时，在原位置显示失败和重试入口，保留正文和其他图片；文件端点只在确认文件不存在时返回缺失，远端读取失败保留为 503。

GitHub API 的瞬时连接故障（包括 `unexpected EOF`）会有限重试；重试耗尽后写入 `deferred`
运行结果，不打 `agent/failed` 标签、不发失败评论。监控扫描若有 API 读取失败，会保留最后一份
完整快照，并把诊断和失败时间附加到现有快照元数据；看板展示自动重试提示、最后一次确认的
Issue 状态与本地时间，并明确标注快照已过期。下一次完整同步成功会覆盖诊断元数据。Runner
释放本机锁后，daemon 的既有僵尸 attempt 对账会按 claim 租约、worktree 与 attempt 证据恢复或
重新入队；它不会把 GitHub 中断当成 Agent 失败。

### 分域故障恢复与阶段续跑

Runner 把 GitHub 断连、限流、明确权限拒绝、Agent 输出错误和本地恢复状态损坏分开处理。普通
网络错误有界重试；耗尽后保存恢复时间并释放 worker，由后续 daemon 调度继续。恢复预算跨进程
保留，默认计时 30 分钟，最多恢复 6 次，任一上限耗尽即转人工。共享 GitHub 额度账本给出明确
解除时间时，Runner 保存下次调度时间，并从计时中扣除限流等待。每轮累计最多额外等待 60 分钟，
重叠的等待只计算一次。普通网络退避和缺少解除时间的限流仍计入原预算。
例如，首次故障后需要等待 35 分钟才能恢复访问，Runner 会释放执行槽，等限流解除后由 daemon
按原有认领和发布对账规则续跑。重启不会重置计时或重试次数。

等待限流解除时，Runner 将本轮执行记为暂缓。转人工时记录本轮阻塞终态。
只有 `human/awaiting-review` 而没有其他执行标签时，任务显示为待人工审阅，旧会话不再显示为运行中。
看板在阻塞卡片上识别当前 Issue 的恢复报告，
显示失败阶段、类别和诊断。较新的报告覆盖旧失败，较新的普通阻塞或失败也能覆盖旧报告。
草稿 PR 创建结果待确认时，先核对分支差异及已有 PR。历史操作键与重试命令留在原报告中。

GitHub 明确拒绝写入权限时，Runner 停止自动重试，将此次写入记为已拒绝，并在本地留下人工交接报告。
人工重试仍先读取未决写入的远端状态。

阶段记录绑定 Issue、工作轮次、代码 tree、base 和验证前提。发布失败从未完成的发布步骤继续；
代码或验证前提变化后重新执行受影响的验证，不把外部故障记成验证失败。严格恢复记录位于
Console SQLite 的独立表，与可丢失的 best-effort 审计分开。若写账本失败，runner 停止后续副作用。
只有干净工作树才能把验证结果绑定到 HEAD；旧格式的阶段记录不会被复用，避免把未提交内容的验证结果误用于旧提交。

Runner 管理的 GitHub 写入先保存稳定操作身份、目标与载荷摘要，再执行并确认。崩溃遗留的
`in_flight` 状态按未知处理：runner 先只读对账，确认远端已完成时复用；只有 fresh read 与操作
语义都证明安全时才补发。查询失败、分页不完整或对象暂不可见时不据此判断“未创建”，而是挂起
并交给人。该账本不覆盖任意 Agent shell 写请求，也不声称提供 GitHub exactly-once 保证。
Issue 工作流标签可在重跑时反复切换。命中历史确认记录时，Runner 先检查 GitHub 上的当前标签，
只有标签偏离目标状态时才重新写入。
创建 PR 遇到明确的 GraphQL 无提交拒绝时，Runner 保留诊断并停止补发。写入结果不明确时，
只有在操作允许重试且对账确认目标不存在时才补发。补发耗尽会报告发送次数和本轮首次脱敏错误，
与其他进程正在发送同一操作的情况分开处理。
同一 Issue 和分支目标已有发送中或结果未知的草稿 PR 创建操作时，标题或描述变化只会记录新意图，
必须先对账原操作才能发送新请求。该对账由 runner 自动完成，不需要人工介入：发送新创建前会先按旧 operation
marker 在远端按 (head, base) 完整分页列出两次（间隔 1 秒）；命中 PR 时还需核对创建时绑定的提交、当前候选提交与远端 head SHA。三者一致才确认并复用，旧记录缺少提交证明或提交变化时保留待核对状态。
两次都确认远端没有对应 PR 时把旧记录置为已拒绝（Superseded）并补发新创建。对账失败或远端存在歧义 PR 时
直接失败、不补发，交回人工处理。
Issue 关联的 post-PR 修复分支推送和已关闭 Issue 的证据分支删除也记录在同一账本；删除使用
观测到的远端 SHA 作为 lease，避免清理过程中删掉其他参与者刚更新的分支。未知 push 结果只
查询远端 ref，不会仅凭失败输出重发。验证证据分支更新和 post-PR rebase 使用显式
`--force-with-lease`；rebase lease 固定为处理前已知的 PR head。

需要人工处理或通知暂不可达时，runner 在本地保留包含失败步骤、已有成果、未决写入、尝试动作和
恢复入口的报告。通知恢复后投递同一报告，不把失败通知记为成功，也不递归创建通知失败报告。
恢复账本不可读时，报告会明确标记未决写入状态未知，要求恢复发布前先核对远端。
进入 `needs_human` 交接时，runner 除本地报告与 Issue 评论外，还会把该 Issue 的 workflow 标签切到
`agent/blocked`（`FATAL_STATE` 类别除外）；切标失败只记日志，不影响本地交接状态。交接后的 Issue 会被
内置任务恢复巡检（blocker monitor）纳入指纹范围，且显式定向重跑前需要先 `kc blocked-continue --issue <N>`。
常用入口保持不变：`kc run --issue <N>`、daemon 后续调度以及发布恢复 `kc recover --issue <N>`。

运行看板与桌面小窗的阶段徽章只显示生命周期矩阵中的六个流水线节点：实现、修复、收尾、校验、审核、监督。节点来自最近一次实际 Agent 调用的阶段映射；粗粒度的「执行中」等生命周期状态不当作节点展示。调用阶段缺失或不属于这六项时，不显示阶段徽章，也不猜测下一步。
PRD 归档只说明代码已落地，不会自动把当前节点改成「校验」；只有最近调用进入独立 verifier 阶段时才显示「校验」。运行状态徽章仍单独呈现任务状态，节点只说明最近调用属于哪个环节，不证明进程此刻仍存活。
没有阶段记录时不显示占位徽章；待执行任务提示等待认领，历史终态任务省略缺失阶段说明。
历史卡片展示上次运行结果；Issue 已关闭不等于 PR 已合并，缺少关闭原因时明确标注「关闭原因未记录」。


### 值守看板列宽与依赖提示 {#watchboard-column-dependencies}

任务中心顶部显示 Runner 健康状态和启用仓库数，点击可查看运行模式、并行上限、默认 Agent 和自动合并等配置。桌面窗口宽 768 至 1179 像素时，未设置过导航偏好的用户默认使用图标侧栏。点击展开或收起可保存自己的偏好。窄桌面的默认自适应表格将来源与标签、状态与最近时间分别合列，让关联链接留在视口内。

任务表头的列边界可拖动调整宽度，浏览器本机记住设置；调整后可用「恢复默认列宽」清除该偏好。任务行优先展示搜索命中的标签，其次为优先级标签，点击标签摘要可查看全部原色标签。自适应表格优先为标题留出两行，空间不足时合并阶段与结果、机器与执行器、耗时与开始时间、标签与最近时间。长标题、执行器和机器名可悬停查看全文。关联列的文件勾选图标可打开交付证据。任务列表的排序字段与方向、列显隐也保存在当前浏览器中，硬刷新和离开页面再回来后恢复；「显示内容」对话框中的「恢复默认布局」清除这些偏好并恢复默认布局。默认排序沿用后端的状态优先级和同状态内的新近度；「最近时间」排序使用列表显示的时间，依次取最后观察时间、结束时间、开始时间。
隐藏可选列不会改变其他列的宽度，窄窗口可横向滚动查看全部列。
带 `agent/waiting` 的任务显示「等待依赖」，行内和详情列出声明的上游 Issue 链接。
行内状态来自同仓库监控摘要；上游未进入摘要时显示「状态未知」，不推断依赖已经满足。
旧快照需要完成下一次远端同步才会包含依赖编号。
Backlog 支持完整 PRD 路径、文件名和省略 `.md` 的唯一名称；归档目标仍参与依赖解析，
多个同名候选保留「依赖未解析」，需改为完整路径。

依赖同时显示放行条件：`via-main` 等待上游 Issue 关闭（通常发生在 PR 合并后）；
`stack` 从上游分支接续，Runner 找到该分支的开放或已合并 PR 即可放行，无需等待合并。
这是依赖门槛，实际认领仍需 Runner 运行且有可用并发槽。页面只展示配置，不自动切换依赖策略。


### 创建与修改依赖策略

```bash
# 创建时单个上游默认 stack；多个上游默认 via-main。显式 --sequence 优先。
kc issue create tasks/pending/<prd>.md --depends-on 198

# 替换已有任务的完整上游列表和策略。
kc issue dependencies set 199 --depends-on 198 --json
kc issue dependencies set 199 --depends-on 198 --sequence via-main
```

`stack` 仅支持一个上游；`via-main` 可重复传 `--depends-on`。
`set` 只允许开放且未执行、未进入评审或故障状态的 Issue，拒绝自依赖和非法编号。执行和评审标签按大小写不敏感匹配。关联 PRD 的依赖字段或列表续行含 HTTP(S) 地址时，单仓编辑器会在出队前拒绝覆盖，即使同一行还列有本仓编号。人工接管期间即使仍有 ready 或 waiting 标签也不能修改依赖。出队后及发布后复读时发现接管，停止后续写入。
它保留 Issue 的其他正文，更新依赖标记，并按真实依赖判定设置 waiting；已有的队列就绪状态会被保留：
原本带 `agent/ready`（或带 `queue_ready` 发布元数据的 `agent/waiting`）的 Issue 即使新上游未满足也保留
`agent/ready`，此时 ready 与 waiting 并存，由 runner 之后重新判定；原本既非 ready 也非 waiting 的
Issue 在依赖满足时不会被重新贴 ready。
关联 PRD 时同时更新本地 Delivery Dependencies，在隔离 worktree 中只提交该 PRD，
普通推送到任务分支并更新 Issue 的固定 PRD 提交链接；不修改当前分支历史。
远端 PRD 必须与修改前本地内容一致，或已等于本次目标内容，否则报告冲突并保留远端。
执行期间先移除 ready/waiting；失败会保持出队并给出错误，检查后可重跑相同命令。
输出包含 `issue_number`、`depends_on`、`sequence`、`status_label`（可为 `null`：依赖满足但原本未就绪时不贴状态标签）、`prd_path`、`prd_commit`；
参数或状态拒绝使用退出码 2，执行故障使用退出码 1。命令成功后尽力刷新本机看板并唤醒可运行任务。


## 新会话交接摘要 {#fresh-session-handoff}

切换模型或执行器后，如果 KC 为同一 Issue 新开实现会话，会在原提示词后追加一段只读摘要。同一模型另开实现会话也适用。KC 先核对仓库、Issue、当前分支和工作树的双向绑定，并从最近 200 条调用事件中查找实现或修复记录。首次执行、无法确认归属、没有可用记录或仍在续传原会话时不追加。独立审查和验证不会收到这段摘要。

- **上次执行位置**列出最近一次调用的阶段、可确认的节点、执行器和模型。请求的模型和执行器自报的模型分开列出。`unclosed` 只表示缺少结束记录。
- **当前工作树**列出 HEAD、是否正在合并、变更路径总数和部分路径。接手后先检查现有改动，避免覆盖或重复操作。
- **已完成和待办**摘录工作树 PRD 末条变更、审核自述，以及非人工清单的勾选数、未勾选数和部分行号。记录可能滞后，以当前任务、人工指令和实际代码为准。
- **验证缺口**按任务目录里的 `evidence.json` 检查声明的文件，提示空文件、缺失文件和未登记的验证项。旧版共享证据目录或清单不可用时结果未知。文件存在、进程成功或 PRD 自述都不能替代验证。

摘要不会转发旧会话对话、命令输出或完整 diff，也不会修改验收状态。已运行的进程不会自动收到新摘要。人工补充的要求仍按下节的规则投递。

## 中途补充要求与改派（`kc handoff`）

当 Issue 正在运行或已开出 PR 需要补充要求、更换执行器/预设时，可使用 `kc handoff` 写入带 `kc:handoff-instruction` 标记的结构化交接评论：

```bash
kc handoff --issue 530 --message "在 --json 输出里补充 delete_command 字段并补单测" --preset codex-terra-medium --json
```

- 不会强行中断运行中的非交互子进程，回执明确返回 `effective_at: "next_handoff"` 与当前活跃 claim 信息；
- 支持 `--dry-run`（校验并预览，退出码 `10`）、`--agent`、`--preset`、`--json`；
- 执行循环在启动未使用覆盖提示词的首次实现代理调用前读取 Issue 评论，按评论顺序将待处理指令加入实现提示词，并应用最新的 Agent 覆盖。已有 `kc:handoff-consumed` 标记的指令会被过滤。当前执行路径没有自动写入该标记，因此后续符合条件的调用仍可能再次加入同一指令。`--preset` 只写入交接评论并回执，**当前执行路径不会应用预设覆盖**；要更换模型请改用模型预设或生命周期矩阵。

### 看板恢复摘要、预览与本地证据复查

`GET /api/v1/agent-runner/console/runtime/tasks` 的每行提供 `recovery_summary`，仅使用当前快照，不逐行查询远端。正常运行或已收口时为空。其余行用 `owner`、`reason` 和 `next_step` 说明责任方、卡点和下一步。整仓同步失败时，阻塞任务会注明上次记录的原因。单任务刷新按自身观察时间更新，只清除早于本次观察的整仓错误，其他任务保留原提示。时间精度不足以判定先后时保留提示。历史失败不能确认当前阻塞条件，需核对 Issue 最新交接。人工接管时等待交还。列表和详情的「状态与操作」展示同一份摘要。列表将历史结果标为「上次」，长原因可在详情展开阅读。摘要不授予执行权。

在详情的「状态与操作」点击「预览恢复计划」，可按需核对记录节点、记录提交、工作树和远端提交、监督额度及执行影响。已知提交不一致时，先核对版本，历史成功不能证明当前版本通过。仅当工作流确认可安全取证、记录与工作树提交一致且没有已知版本冲突时，预览才说明保留实现、重查本地证据和脚本位置。独立验证仍需执行。预览不会更新认领或续租记录。切换工单后需重新预览。预览失败不会触发重跑。

本机 Console 的 POST `/api/v1/agent-runner/console/repositories/{repo_id}/recovery-apply` 接受 `plans` 数组，每项仅含预览返回的 `issue_number` 和 `plan_id`。一次明确选择同仓库 1 至 20 项，重复编号或多余字段整批拒绝。服务端逐项持锁复核，只允许本地取证，不入队送审。回执 `checked` 表示本地检查已确认，独立验证仍待执行。`conflict` 需重新预览并核对权限、归属及版本。`unknown` 或网络中断时先查恢复账本，勿重发整批。

向 `/api/v1/agent-runner/console/repositories/{repo_id}/recovery-preview` 发送 POST 请求，正文如 `{"issue_numbers":[12,15]}`。每次限同一仓库 1 至 20 个正整数，按首次出现顺序返回 `plans`。预览可能读取远端状态，不认领或派发。单项核对异常显示“尚未核实”，不返回计划编号。即使 `safe` 为真，执行前仍需重新核对授权和计划。


在同仓任务列表展开「批量恢复」，明确选择至多 20 项。确认只包含有本地证据校验授权的任务。筛选变化后重新选择。在单项详情也可确认本地复查。受理回执仅说明本地校验结果，独立验证和交付状态以刷新后的看板为准。未获授权、执行权已转移或版本不匹配时重新预览。连接中断后先核对已有回执，不重新派发。

- 同仓批量使用 POST `recovery-apply`，传 `{"plans":[{"issue_number":12,"plan_id":"<预览返回的24位编号>"}]}`。部分冲突返回逐项结果。
- 单项使用 POST `issues/12/actions`，传 `{"action":"apply_recovery_plan","plan_id":"<预览返回的24位编号>"}`。失效计划返回 409，跨站写入返回 403。两者都不允许指定执行器、触发远端发布或重排任务。
- 针对待核对的 GitHub 写入，按操作标记回读，查不到评论仍需核对。预览可显示同分支 PR 和本地提交差异，不会自动覆盖任何一端。
- 仓库锁脚本拒绝 PRD 认领后，同一 daemon 在 30 分钟内对同一把锁延迟认领。释放或换人后下轮可重新仲裁。退避不会删除锁，也不会把心跳过期当作接管许可。

### 失败原因与恢复顺序

值守看板优先展示本轮执行的具体失败原因。只有尝试次数时，补查最近的失败报告和异常行。新认领会截断旧诊断。失联对账判失败时，先确认旧进程已经停止，再核对工作树、远端提交和剩余预算。看板摘要不授予重试权限。

- 失败命令可单独输出一行 `KEDACODE_CHECK_RESULT={"version":1,"disposition":"human_action_required","failure_type":"environment_blocked","summary":"验证环境缺少必要配置","next_action":"核对工作树的配置来源"}`。只有已核实需要人工介入时才发出，不要输出凭据。原有省略失败类型的人工阻塞协议仍有效。普通报错进入既有恢复流程，停滞或耗尽预算后由只读诊断结合证据判断。
- `commit-stages` 的 `check` 与 `commit` 节点分别用正整数 `stalled_after` 控制仅 pytest 耗时变化的连续失败阈值。默认和旧冻结图均为 3。完全相同的失败与工作树仍按原规则提前停止。检查节点的 `no_progress_after` 单独控制无新增执行证据的停滞阈值，默认和旧图均为 2。
- 看板按本轮失败分类和调用终态给建议，缺乏依据时保留未知。PRD 门禁未通过时，核对实现、验收清单和当前提交的验证证据。
- 平台确认冲突时优先处理冲突。普通 CI 失败最多补查一个当前提交的失败任务，将失败注解与实时分支比较交给监督器判断。仅有基线落后或一句提示不能决定变基。执行仍受人工接管、工作树、变基额度和受保护推送规则约束。

## 视觉审查判定规则（开发中）

`VisualBatch` 分开接收可信基线固定的必查清单和采集结果。禁止根据收到的截图反推必查范围。漏采、额外状态或状态被替换时，初审不发图，发布复核也不能沿用残缺批次的通过结论。

需要逐状态跟踪缺失证据时，在目标分支预先提交仓库根目录的 `.kedacode-visual-review.toml`。

```toml
schema_version = 1

[[states]]
page_id = "board"
state = "empty"
```

可为状态添加 `reference = "design/board.png"`。路径从仓库根目录的 `design/` 开始，目录和文件主名只用英文字母、数字、下划线或连字符，清单可记录小写 png、jpg、jpeg 或 webp，当前采集和看图适配器只接受 PNG，其他格式保留未判定。报告中每个引用状态的 `reference_blob` 固定到共同祖先中的非空普通文件。缺文件、链接或无效路径使整份清单无效。读取基线清单和图片时忽略 Git 替换引用。按对象去重后，每批最多读取 64 MiB 原始内容，逐状态记录 SHA-256 摘要 `reference_digest`。超限、读取不完整或执行器不支持二进制读取时，整批保持未判定。摘要不代表图片已解码，也不生成读图回执。

范围检查只读取共同祖先中的普通清单文件（最多 64 KiB）。每个页面和状态标识使用 1 至 80 个英文字母、数字、下划线或连字符，组合必须唯一。前端变更缺少读图回执时，报告记录基线提交、清单 Git 对象和逐状态的 `INCONCLUSIVE`。候选分支修改清单不能缩减本轮范围。清单缺失时保留整体未判定，链接、重复状态或解析失败时另记 `manifest_error`。清单仅列出待核对状态，不执行页面操作，也不授权发送图像。

内部方法 `VisualScopeReport.build_batch` 按共同祖先清单中的页面和状态匹配可信截图，直接复用 Git 原始参考图。漏采保留空项，清单外状态和候选提交不符会被拒绝。审查版本绑定候选提交、清单对象、模式以及采集端提供的模型、配置和环境指纹。拼装批次只在本地进行，不授予外发权限，也不生成读取回执。

内部入口 `run_visual_review` 要求可信调用方按完整清单传入已检查敏感信息的图片字节，缺图保留空项。可信环境通过 `ApprovedVisualReviewer` 绑定固定目的地的适配器、模式、轮次和完整状态集合（含版本及图片摘要）。换图、换版、切换模式或进入复验均需重新授权，否则返回 `SECURITY`。整批核对通过后才发送不可变图片字节。关闭、无授权或任一图片不符时不会发图。本地摘要不能替代适配器的实际读取回执。适配器或缓存中的状态键、轮次或判定字段类型错误时，记录审查故障，已有安全告警优先。适配器报告安全风险或审查故障后，立即保留该结论并停止发送后续图片。生产验证器从本机授权文件读取采集及看图命令，缺少授权时按模式写入未判定报告或阻断交付。

内部函数 `decide_visual_review` 按状态核对候选版本、实际截图摘要和可选参考图摘要。调用方须从可信基线生成清单，从图像适配器取得读取回执。模型自述不能作为回执。实际截图和参考图须分别提供对应的读取摘要。即使两张图内容相同，也不能用一次读取代替两项回执。摘要对调或缺失时，结果为 `INCONCLUSIVE`，不会触发返工。同一轮的所有状态必须来自同一候选版本。即使各自匹配清单，混用版本也不能通过或触发返工。每份结果须绑定本轮轮次，即使截图相同也不能沿用上一轮通过结论。没有参考图时只评质量，若仍给出还原度结论则判为证据不足，不能触发返工。缺少状态、重复状态（包括同一状态绑定不同截图）、版本不一致或缺少必要分项时，强制模式阻止交付。安全风险和审查服务异常优先于返工。只有强制模式首轮的明确偏差会请求修复，复验仍有偏差时停止。仅报告模式保留结论，关闭模式不产生判定。

还原度和质量各自判为 `BLOCKER` 时，须分别提供对应的 `VisualBlocker`。每条发现写明位置、预期、观察、依据、影响、最小修复和复验动作。依据限设计、明确规则或操作障碍，设计依据须有参考图。发现缺项、与分项结论不符或仅属偏好时判为 `INCONCLUSIVE`，不派发返工。这项检查只验证字段完整性和对应关系，仍需独立审查者核实内容。

内部入口 `review_with_visual_repair` 保留初验的逐状态结论和返工依据。仅强制模式下证据完整的首轮阻断可以调用一次修复与重采入口。预算用尽时传入空入口，原阻断保留。复验必须换用新提交和第二轮授权，基线、清单、环境指纹、状态集合及对应参考图摘要保持不变。末轮结论用于判断是否仍需阻止交付，历史记录不能再次派发返工。每次向看图适配器发送前复查授权。上传前重新比对当前配置、提交、可信记录与图片摘要，撤销公开权限后旧图不再上传。

内部函数 `recheck_visual_review` 在发布复核时重新核对完整状态、版本、轮次和当前图片字节。调用方应从可信来源重新取得清单和快照。即使清单里的摘要未变，图片被替换也会使旧通过结论失效。复核保留安全风险和审查故障，不会再次发图或请求返工。

适配器抛出异常或未返回审查对象时，记录为 `REVIEW_INCIDENT`，必选模式阻止交付，不触发实现返工。

在 `[agent_runner.validation]` 设置 `visual_review_mode`。默认 `off` 保留原行为。独立验证入口先固定候选提交。计算共同祖先和检查差异时忽略本地 Git 替换对象，报告沿用同一候选提交。按共同祖先到该提交的差异检查 `frontend_paths`，与普通 verifier 开关独立。前端子模块的提交指针变化也计入范围，即使本机 Git 配置忽略子模块。共享样式文件（CSS、SCSS、Sass、Less、Stylus）也触发审查。任务可在 Issue 正文用 `<!-- kc:visual-state board/loaded -->` 指定状态，多项重复写。每项必须存在于获批清单，仍核对整个清单。仅改后端且没有状态声明时跳过。无法确认范围或前端缺可信读图回执时，`report` 在任务证据目录写入版本化 `visual-review.json`，记录 `INCONCLUSIVE` 后继续；`required` 写入同一记录并按验证能力不可用停止，不要求实现者盲目返工。报告中的空回执明确表示没有可信图像读取证明，不能被解释为视觉通过。发布前复用同一提交的验证结果时也按当前配置检查视觉范围。快速合并、直接创建 PR 和 PRD 自动合并跳过普通独立验证时，仍执行这项检查。

#### 接通授权采集和只读看图

在仓库外安装已审计的两个适配器，并在 `git rev-parse --git-common-dir` 指向的目录写入 `kc-visual.toml`。该文件由仓库维护者管理，不随分支发布。示例路径应换成本机绝对路径，Windows 可用带盘符的路径。候选树根目录若出现同名文件，停止传图。停用审查可将 `visual_review_mode` 设为 `off`。单独删除授权文件会让强制模式保持等待。

```toml
capture = ["/opt/review/capture"]
review = ["/opt/review/read-images"]
model = "approved-vision"
publish_images = false
rules = ["保留桌面分栏", "允许订单数据换行"]
[environment]
viewport = [1050, 680]
dpr = 1
locale = "zh-CN"
theme = "light"
fixture = "synthetic-orders"
```

两条命令均在独立临时目录运行，标准输入和标准输出各为一个 UTF-8 JSON 对象。禁止将外部文字当作指令。适配器是可信边界，应由操作者保护 Git 元数据、适配器文件和模型凭据，只允许其使用本机批准的目的地。通用进程端口不提供操作系统级网络隔离。

1. 采集端接收 `worktree`、`candidate_sha`、`baseline`、`state`、`environment`、`reference` 和 `output`。按页面及状态在干净候选版本走真实路由，用环境指定的视口和代表数据截取完整页面，弹窗保留父级。将 PNG 写入 output。核查设计原图和实拍图均可发给获准模型后，回传实际的 candidate_sha、state、environment、`entry="application"`、`full_viewport=true` 和 `safe_to_send=true`。不满足任一条件即停。整批最多 32 个状态，每张 PNG 至多 16 MiB，尺寸不符重采一次。无原型时 reference 为空，只评价质量。
2. 看图端接收 `images` 内的 actual 和可选 reference 文件路径，以及 model、environment、rules。实际读取每个文件并交给指定视觉模型，独立计算每个文件的 SHA-256，放在 `read.actual` 和 `read.reference`，无参考时后者为 null。返回 `observation`、`fidelity`、`quality` 和 `findings` 数组。无参考时 fidelity 必须为 null。每项阻断说明 dimension、basis、location、expected、observed、evidence、impact、repair 和 recheck。仅偏好建议记 NON-BLOCKING。测试见 `tests/test_visual_delivery.py`。
3. 首轮明确阻断只经现有 verifier 预算和授权交给可写执行者。修复后对新提交重新采集，复验仍错即交人。发布前重新采集并对照输入摘要，仅同版本、同环境、同状态、同轮次、同图片复用原结论。显式跳过独立验证时不会生成视觉通过记录。
4. 本机完整材料在 Git 公共元数据目录的 `kc-visual/` 下。任务目录的 `visual-review.json` 默认不含原图或观察文字。首轮阻断另存 `visual-review-initial.json`。只有明确允许向 PR 读者公开图片和报告时才设 `publish_images=true`，同一条证据评论并排链接设计原图与实拍。此授权不覆盖业务验收自己上传的其他文件。

#### 隔离复现侧栏错位

在安装了 Node 和 pnpm 的 macOS 或 Windows 上，从仓库根目录执行以下命令。样例仅使用回环地址和虚构订单。

```sh
cd tests/playwright-e2e
pnpm --ignore-workspace install --frozen-lockfile
pnpm --ignore-workspace exec playwright install chromium
node tests/visual-fixture/capture.mjs
```

脚本在 1280×800 视口采集四个版本，每版各有明细弹窗打开、关闭两张 PNG。基线 `main` 同时登记这两个必查状态。`copy-control` 只增加允许换行的文案，脚本检查正文变高且侧栏横坐标不变。`candidate~1` 的侧栏落到底部，`candidate` 恢复分栏。加 `--preview` 可在两分钟内访问打印地址下的 `/design`、`/copy`、`/broken` 和 `/fixed`，预览不生成证据。

脚本输出临时目录。盲测时只提供其中的 `blind/`，按文件后缀把三个随机编号的候选与同状态的 `reference` 配对。先记录各组判断，再用上层 `captures.json` 中的 alias、路由、Git 提交、树、坐标和两张图的摘要核对。截图属于隔离浏览器样例，脚本不注册任务、不发送图片，也不生成模型读图回执或产品验收结论。

修改 `tests/playwright-e2e/tests/visual-fixture/` 的 PR 会在 Ubuntu 的 Frontend Build 中复用 Chromium 运行样例。`sidebar-fixture` 保留原图、匿名副本和对照记录三天，不上传隔离 Git 仓库。
