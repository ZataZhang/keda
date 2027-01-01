## 人审导航 / Human Review Navigation

**最新状态（2026-12-31 超时根因修复后，同一工作树最终候选）**：`kc evidence check` 重放 `evidence.json` 三项命令结果为 **3/3 passed**（报告项耗时 75.3s / 49.5s / 27.7s，完整输出见 [rv-evidence-check-current.txt](rv-evidence-check-current.txt)）；`just test`（含全量 lint 与未跟踪新文件检查）通过 **167 项**；`uv run mkdocs build --strict` 通过。三项呈递与最新单独运行结果：

| 要观察的结果 | 证据呈递（人读） | 原始输出与打开命令 | 实际观察（隔离协调端替身） |
|---|---|---|---|
| 只读预览不改变远端；撤权或 head 改变时首次写入前整组零合并 | [rv-1-read-only-preview.md](rv-1-read-only-preview.md) | [rv-1-current-cli.txt](rv-1-current-cli.txt)；`open "tasks/evidence/P2-FEAT-20261228-032712-coordinated-merge/human-review-checklist.html"` 第 1 项 | 27.38s 通过；撤权与 head 漂移后三仓 main refs 不变、零 merge/acquire，负控先证 oracle 会拒绝。 |
| 第二步失败停止；远端成功丢回包后新进程对账并只续跑未完成项 | [rv-2-sequential-recovery.md](rv-2-sequential-recovery.md) | [rv-2-current-cli.txt](rv-2-current-cli.txt)；`open "tasks/evidence/P2-FEAT-20261228-032712-coordinated-merge/human-review-checklist.html"` 第 2 项 | 33.47s 通过；alpha 保留、第三步未提前执行；强杀后新 HOME 对账续跑，merge 请求 `[0, 1, 1, 2]`。 |
| 同一成员不被两个执行者推进；取消保留已合入历史且普通任务继续 | [rv-3-competition-cancel.md](rv-3-competition-cancel.md)（reviewer: verifier，失败时展开） | [rv-3-current-cli.txt](rv-3-current-cli.txt) | 竞争与取消后 alpha 已合入保留，无关普通 PR #4 经 `gh pr merge` 写入 beta bare Git main。 |

**上述 3/3 仍只证明客户端 + 隔离协调协议替身闭环，不是 §7.1 要求的产品协调服务端到端验收。** 产品 `GitHubCoordinatedHost` 对有效权限、本地验证、兼容性和写入独占仍返回 `unknown` 并在批准/执行时失败关闭；真实 GitHub App 凭据独占、旧客户端/原生自动合并 fencing、生产分支规则与登记 ACL 未审计，Windows 未复现。因此 Behavior Acceptance 三项、Validation Acceptance 两项和 Delivery Readiness 保持未勾选，横幅维持 `⏸️ 验证阻塞`，提交后独立 verifier 由 runner 执行。主演示录屏（真实隔离 CLI 与 Git，托管端 mock）：`open "tasks/evidence/P2-FEAT-20261228-032712-coordinated-merge/demo-coordinated-merge.mp4"`。

此前两轮记录的超时（`rv-1-gate-recovery2.txt`、`rv-2-gate-recovery2.txt` 等）根因已定位为 `execute` 每步在意图前后重复做全组预览刷新（共 7 次、约 231 次 `gh` 子进程调用）叠加测试 `gh` 替身每次调用多派生 3 个 Git 子进程，并非无法解释的负载。产品代码改为先持久化意图再做单次合并前复查（保留获取保留前预检），测试替身改为按需读取 Git ref，未修改任何 30s / 15s 超时限制。

源码、测试与指南候选输入摘要（41 个文件，不含 PRD/证据，非 Git tree）为 `6ae75a678287875bc7110b7595bb02cba53086ac34b8359508eaddd4d0cf051c`，重算命令 `python3 tasks/evidence/P2-FEAT-20261228-032712-coordinated-merge/scripts/candidate-fingerprint.py`；基线 HEAD `f982aab6ba7aa70fa30bcf34c7ae2c7e5b340add`、tree `090b78699a1b6663142f40553f49b06efbb9e19c`。runner 须将未跟踪产品模块一并纳入提交并从干净提交树重采证据与运行独立 verifier。

产品协调服务的独立禁改终扫、Git 懒取与 gitlink 负控补充证据：真实 `kc` 连接产品服务装配与私有机器登记时，`.env` 候选被判 `unmet` 且 refs 不变，恢复后终扫 `verified` 而独占仍 `unknown`，见 [产品入口记录](rv-1-product-factory-current.txt) 与 [终扫专项](rv-1-final-scan-current.txt)。

## 历史记录：上轮产品服务组件

2026-12-31 本次恢复：产品树新增显式配置的协调服务进程、受限 HTTP、持久预留与意图账本、GitHub 条件写入及只读保护/审批检查。真实 `kc` 连接独立产品服务时，未证明的控制权与终扫阻止批准；[rv-1 产品负例](rv-1-product-authority.txt) 未证明产品端正例。[rv-2 产品组件](rv-2-product-components.txt) 覆盖部分失败、持久意图、错误操作号及隔离 Git 丢包，但尚未贯通产品三仓 CLI。[rv-3 产品账本](rv-3-product-ledger.txt) 覆盖事务争用和取消归属，普通队列托管写入仍未接入 fencing。最终候选的 `kc evidence check` 在并行复用检查和该检查结束后两次均为 **0/3**：三项均在单个 CLI 的 30 秒限制处超时（最新的 [rv-1](rv-1-gate-failure.txt)、[rv-2](rv-2-gate-failure.txt)、[rv-3](rv-3-gate-failure.txt)）；重试时机器 10 核的系统负载约 358，但超时根因未确认，早前通过不能替代本次失败。真实托管服务、凭据独占、Windows、最终提交树及 runner 独立 verifier 均未核实。

当前代码、测试和指南逐字节复制到工作树内部的隔离检出，基线 `f982aab6ba7aa70fa30bcf34c7ae2c7e5b340add`；该副本 `just test` 通过 136 项，`just lint --reuse` 与 `uv run mkdocs build --strict` 通过。最终代码的 33 个源码、测试和文档文件已与副本逐字节比对。产品服务及相关来源的专项回归在工作树通过 67 项，之后新增的跨进程争用测试与账本其他测试共 11 项通过。隔离检出和工作树都不是 runner 的最终提交树，上述通过也不覆盖未完成的真实验收。

本次基线 tree 为 `090b78699a1b6663142f40553f49b06efbb9e19c`；33 个改动的源码、测试和指南按路径与文件内容计算的 SHA-256 为 `7e6cb767f1fb84752ef9c37c9c2c4d133aeb61a91ecc7d333f59a5a3cfafe295`，可运行 `python3 tasks/evidence/P2-FEAT-20261228-032712-coordinated-merge/scripts/candidate-fingerprint.py` 复核。该输入摘要不包含 PRD 或证据文件，不是候选 Git tree；最终 tree 必须由 runner 提交后重新绑定。

产品组件调用边界：独立入口读取私有机器配置并由 core 装配服务；HTTP 边界调用 core 协调用例，用例经端口访问 SQLite 账本和 GitHub 适配器。GitHub 网络层仅接受固定审批查询及条件 squash 操作；真实托管请求和本地业务仓库未在本轮执行。普通队列 acquire/release 现经产品服务分发，但普通合并写入仍沿原有直接托管路径，服务尚未核验或携带该写入的租约代次；host 无法证明旧客户端 fencing 时会拒绝受管预留。架构检查和专项测试的通过只证明对应实现边界，不构成完整行为验收。

2027-01-01 本轮追加产品普通队列专项：产品 core service 与 SQLite ledger 覆盖受管成员保留、竞争拒绝、原租约释放及范围外 `unmanaged`；GitHub host fencing 未知的负控确认拒绝受管保留。见 [rv-3-product-ordinary-service.txt](rv-3-product-ordinary-service.txt) 与 [rv-3-product-fencing-refusal.txt](rv-3-product-fencing-refusal.txt)。`just test` 通过 169 项，架构依赖检查通过，严格文档构建通过。该专项不能证明普通队列写入 fencing 或真实三仓产品端到端场景，rv-3 仍阻塞。

## 历史记录：产品协调服务之前的来源预览修复

2026-12-31 接续：在 HEAD `f982aab6` 的工作树修复了跨仓来源预览的上、下游基线混淆及深层标签续查。原反例见 `rv-1-cross-source-before.txt`，修复后真实 Git 与固定查询专项见 `rv-1-cross-source-current.txt`（71 项通过）。该阶段的三项隔离 CLI 记录不能替代上方最新候选的证据门禁；协调服务为替身。下方验证数字、HEAD 及“当前”描述均为历史记录。

基线 Git tree 为 `090b78699a1b6663142f40553f49b06efbb9e19c`；`git diff --binary HEAD -- src/backend docs/guides tests` 的 SHA-256 为 `83dd91bcc20a3cf6215137f038b360c1bca37529d92454691f92fc87c1af6a4d`。后者只是本轮代码、指南和测试差异的摘要，不是最终 Git tree。

本轮 `kc evidence check` 在 300 秒单项预算内报告 3/3 通过；`uv run mkdocs build --strict` 通过。为避免修改共享 Git 元数据，另在 worktree 内的独立克隆叠加当前改动运行 `just test`：lint 通过，108 项通过。该克隆不代表提交后的最终树。首次克隆验证将临时目录放入了 Git 候选范围，虽然命令返回 0，但末尾发生索引错误，因此丢弃该次结果；移入忽略目录并清除克隆内标记后重跑通过。

RECOVERY-014 · PASS（限定于来源预览）：来源身份、上游目标、下游 head/tree、目标引用、工作树与报告读取中漂移分别按专项断言保持未知；来源回归及固定查询负控见 `rv-1-cross-source-current.txt`。生产协调端对权限和写入口的控制仍为 UNKNOWN。

本次使用实际 CLI、三个隔离 bare Git 远端和托管协议替身。该结果不证明真实 GitHub 的权限、分支保护、旧客户端或原生自动合并 fencing；rv-3 的无关普通 PR 已经由真实 daemon 队列入口调用 `gh pr merge`，并从隔离 bare Git main ref 读回 merge SHA。生产协调服务未提供，Windows 和提交后的独立 verifier 尚未完成。

| 要观察的结果 | 本地入口 | 实际观察 |
|---|---|---|
| 撤权或批准后 head 改变时首次写入前全组零合并 | `open "tasks/evidence/P2-FEAT-20261228-032712-coordinated-merge/human-review-checklist.html"`，第 1 项；[rv-1](rv-1-read-only-preview.md) | 权限、head、端点策略和本仓 Stack 来源变化分别阻塞；受阻前目标 refs 不变。 |
| 第二步失败、丢包后对账和续跑 | `open "tasks/evidence/P2-FEAT-20261228-032712-coordinated-merge/human-review-checklist.html"`，第 2 项；[rv-2](rv-2-sequential-recovery.md) | alpha 保留；新 HOME 对账 beta 后续跑；请求序号为 0、1、1、2。 |

主演示（真实隔离 CLI 与 Git，托管端 mock，未验证真实 GitHub）：`open "tasks/evidence/P2-FEAT-20261228-032712-coordinated-merge/demo-coordinated-merge.mp4"`。录屏单独运行 §9.1 的三步，结果画面各保留 4.5 秒并带中文字幕；它将真实命令结果呈现在浏览器中，不是回归用例的视频。录屏时长 49.56 秒，H.264 / yuv420p；三张抽帧已检查清晰度和 mock 标记。

[rv-3](rv-3-competition-cancel.md) 记录真实 daemon、两个重叠计划、取消及无关 PR 的隔离结果。普通 PR #4 的 `gh pr merge` 在租约有效时以 head 匹配更新 bare Git main；取消后 alpha 已合入历史保持不变，beta main 指向该普通 PR 的 merge SHA。原始输出见 [rv-3-ordinary-queue-merge.txt](rv-3-ordinary-queue-merge.txt)，各项命令、负控和边界列于 [evidence.json](evidence.json)。普通队列身份漂移与对账编号回退仍由各自专项复核；刷新上下文测试中 PR #11 的合并日志来自 FakeGitHubClient，未实际写入 Git。没有静态图。

本次 HEAD `b5ec3cb34d327f8488221a9b6f500f12a9db188e`；非证据工作文件 SHA-256 摘要 `d43a2bdd57a241f0eebceebff5bebe86d84a37a2a0d1f47512932550e11ccbe6`，清单位于 `.agent-runner/issue-802-working-files.json`。它是文件快照而非 Git tree；runner 必须在提交后绑定最终树并重跑。HEAD 导出叠加候选文件的单项输出为 `rv-*-clean-export.txt`，不是提交后的干净检出。

## 本次实现与验证边界

未知操作对账若丢失编号、退回待执行或归因到另一编号，客户端立即停止；停止计划须显式续跑。真实 CLI 测试在第二次 Git 写入后丢包，注入不完整对账回包并观察停止，再读取真实隔离回执恢复而没有重发。旧实现的单元负控实际发起重复合并；旧版本真实 CLI 在同一隔离场景中因 base 已变化停止，但没有指出操作编号丢失，见 `rv-2-reconcile-cli-negative.txt`。

已配置协调端的普通队列即使获得非受控答复也保持 PR 身份绑定；rebase、签核刷新、Draft 转换和检查等待后重新核对 PR 地址与目标仓库节点。未配置协调端的单仓旧路径不增加这些读取。完整普通队列的基本成功路径新增三次身份核对，每次读取仓库及 PR 两个托管端点；签核或 Draft 刷新另有核对，实际请求总数还包含额度探测。缺少可比基线耗时和人工接管次数，不推断规模收益。

当前仓库只有 HTTP 客户端和隔离协议样例；客户端不能独立证明端点返回的真实权限、保护、兼容性和排他声明。未经审计的端点若错误报告满足条件，客户端可能尝试真实合并，因此不得配置此类生产端点。服务控制受控范围切换和在途写入仍是外部实现责任。

批准摘要现在包含实际授权来源、PRD 锚点及候选 head 中 PRD blob 的指纹；预检会把本机 PRD 文件与 `git show <candidate-head>:<anchor>` 的只读结果比对，摘要变化会在批准刷新时拒绝。其负控/正例正在按当前树复跑；这不解除生产端点审计和托管 fencing 阻塞。

最终候选专项 76 项通过；`just test` 在工作树内隔离副本通过 378 项（369.17 秒），61 个源码、测试和文档文件与原工作树逐字节一致。`just lint --reuse`、`just ci-local` 与 `uv run mkdocs build --strict` 通过。结构化证据重放 3/3 通过，各项分别 62.7、52.0、71.2 秒；声明人审 HTML 后的最终重放见 `.agent-runner/issue802-round3-evidence-check-review-page.log`。只读调用证据收集器确认 manifest、人审页和视频均会被发现。执行者自检不能代替 runner 的最终独立 verifier。

新增客户端模块和 `tests/` 样例仍为未跟踪文件，原索引为空；导出副本将它们叠加到 HEAD 后运行三项命令。只读核对 `agent_runner_commit.py` 的提交代理与其专项测试表明 runner 在后续提交阶段处理未忽略的新文件；本轮未暂存，不能以此声称最终提交树已包含这些文件。证据 manifest 和视频按仓库配置由后续证据分支流程收集。

以下是历史开发记录，不代表本次完整验收。

## 第三次恢复：来源核对和远端状态观察

`kc pr coordinate plan` 对本机授权的跨仓来源复用交付图规则，核对目标仓库、唯一合入、可信人审及传递依赖。固定的 GitHub GraphQL 查询经过版本指纹、参数、主机和输入结构限制；重复 JSON 键、任意 mutation、其他主机及变化后的内置查询均有负控。授权表或依赖声明在读取期间变化会阻塞；发布、部署、自定义探针及 Stack 正式来源仍未核实。验证中使用模拟私有文本检查错误与共享额度记录，没有回显该文本（LOG-001 / LOG-002）。

从实际 CLI 对三个隔离 bare Git 远端和托管协议替身执行开发烟测：上游未合入、未验收时来源为 `unknown`，合入并出现可信验收后才为 `verified`；撤销本机来源授权后再次为 `unknown`，且不再查询该来源。另由独立进程更新 beta 的真实隔离目标引用，再读取草稿状态：显示实际提交、目标与 `attribution=unverified`，没有把合入冒认为本草稿执行。客户端操作前后 refs 无额外变化，原始脱敏输出保存在 `.agent-runner/issue-802-sources-cli-smoke.txt`。协议替身提供 PR 和验收信息，不证明真实 GitHub 托管行为；这些检查不是 rv-1/rv-2/rv-3。

专项测试通过 264 项，覆盖授权撤销、错误目标、验收撤销、固定查询防变更、传递探针禁止访问、远端状态漂移及 SHA 缺失。本轮更新后的 26 个变更 Python 文件与工作树内隔离副本逐字节一致；该副本运行 `just test` 通过 222 项，`just lint --reuse` 的重复代码、架构、规范一致性及行数检查通过，原 worktree 索引不变；`just ci-local`、严格文档构建和 PRD 结构检查通过。隔离副本日志分别位于 `.agent-runner/issue-802-round3-just-test.txt` 和 `.agent-runner/issue-802-round3-lint-reuse.txt`，仅证明开发检查，不替代 runner 的交付门禁。协调审批、跨机器互斥、按序写入和重启对账仍缺失，故不构造虚假的验收成功文件，也不请求提交。

本轮结束时的 HEAD、变更文件 SHA-256 和未跟踪文件清单保存在 `.agent-runner/issue-802-round3-working-tree.json`；它是工作树快照而非提交或 Git tree，忽略文件另行列出。后续任何代码变化均需重新采集验收证据。

## 第二次恢复：本地草稿和复查

本次在既有 Console 本机历史库新增草稿和事件表，显式 `kc pr coordinate plan --file <plan> --save` 保存不可执行快照；`status` 跨进程读取，`status --refresh` 对照当前只读预览，`cancel` 仅取消从未执行的草稿且保留快照和事件。本地记录不是跨机器预留或批准。新版帮助已列出 `plan`、`status`、`cancel`；批准、执行、对账恢复和执行中计划的取消仍缺失。

第二次恢复时从实际工作树运行 `PYTHONPATH=src uv run python tasks/evidence/P2-FEAT-20261228-032712-coordinated-merge/scripts/preview-smoke.py`，该本地开发脚本使用三个隔离 bare Git 远端、独立历史库和只允许 GET 的托管协议替身。实际 CLI 在独立进程保存、读取和两次取消同一草稿；目标不存在返回退出码 3，重复取消只保留一条取消事件。对 gamma 的真实隔离 ref 改写并撤销 beta 的模拟写角色后，显式复查分别报告 head 变化和新增阻塞，保存时的 head 不变，其他远端 refs 未受 CLI 影响。当时预览、保存、状态和取消期间没有非 GET 的托管请求；这些观察不包含批准或合并，不能代替 §7.6 的 rv-1 至 rv-3。脚本使用 Git 对象和 refs 构造样例，不改动 Git index。原始开发日志保存在本机 `.agent-runner/issue-802-draft-cli-smoke.txt`，不作为验收文件。

专项测试以 SQLite 触发器让创建事件或取消事件写入失败，确认相应状态变更回滚；还核对并发取消、旧历史表及 `user_version` 不变、数据库完整性、损坏快照拒绝读取和重排成员拒绝复查。只有完成共享协调权、当前资格、执行与对账后，才能重采真实验收。此前 runner 的最近交付错误是 `PRD delivery check failed`：功能尚未落地；本次没有将该错误或 `kc evidence check` 失败视作通过。

只读预览还通过 GitHub 文件分页检查复用禁改规则：隔离协议替身在 beta 注入 `.env` 后出现具体阻塞，改回允许的文件后该观察清除，且最终禁改终扫仍被要求。专项覆盖不完整分页、重复路径、重命名前的路径、服务端 3000 项上限和扫描期间 head 改变；未知均阻塞。托管 API 只为样例使用协议替身，未验证真实 GitHub 的合并行为。相关专项最近一次 `pytest --no-testmon` 为 186 项通过；其范围不是三项完整验收。

新的 PR 文件分页请求使用固定的 `pulls/N/files` 额度分类；额度账本专项用独立进程读取本地记录，核对模拟仓库名和 PR 编号没有落入共享用量记录（LOG-002）。依赖图沿用已有 REFACTOR-005 覆盖；RECOVERY-003/004 的远端丢包与接管场景仍待协调执行实现后验证。本次没有新增通用 Check，故没有需要回传模板的条目。

第二次恢复时工作树的 21 个变更 Python 文件逐字节复制到工作树内部的隔离副本；该副本执行 `just test` 通过 197 项，`just lint --reuse` 通过，避免修改原 worktree 的 Git 索引和仓库外运行标记。专项、只读 CLI 烟测、`just ci-local` 和 `uv run mkdocs build --strict` 已在工作树运行通过；PRD 结构检查通过仅说明格式正确。以上验证均不能替代 runner 后续在最终交付版本上的门禁。

## 2026-12-31 恢复检查

`just ci-local` 的失败可复现：`github_pr_ops.py` 从任务基线的 962 非空行增至 1004 行。将协调预览的 GitHub 元数据读取移到专用适配模块后，该文件为 962 行；原有客户端入口保留。重新执行 `PYTHONPATH=src just ci-local` 已通过 lock、Alembic 单 head 和后端 1000 行检查，前端因无相关变更跳过。

只读烟测从真实 `kc pr coordinate plan` 入口注入 alpha/gamma 相互依赖，观察到环和逆序阻塞；移除 alpha 的依赖后环阻塞消失，gamma 对 alpha 的硬依赖仍要求拆组。每次预览前后独立比较三个隔离 Git 远端的 refs，均无变化；仅托管网络使用状态驱动的 `gh` 替身。专项测试还验证不同登记名指向同一稳定节点时整组阻塞。预览、backlog、GitHub 客户端、额度及随包 skill 的专项测试通过 192 项；最后一次调整后重跑预览、backlog 和 GitHub 客户端专项，114 项通过。测试中的临时主目录与 Git 远端均位于本工作树的隔离目录。

为遵守不修改原 Git 索引和工作树外文件的要求，在工作树内部建立与当前改动逐文件一致的隔离副本，并在该副本中运行 `just test`（125 项）及 `just lint --reuse`，均通过；`uv run mkdocs build --strict` 与 PRD 结构检查也通过。副本中的测试标记不替代 runner 对原工作树的提交前验证。复用检查首次因新缓存的 nodeenv 误选 Node 预发布版失败；复用本机已有的 `jscpd 4.1.1` 到工作树内缓存后重跑通过，未安装到系统前缀。

首次恢复时实际 `kc pr coordinate --help` 只列出 `plan`；`kc pr coordinate execute --help` 返回退出码 2、`No such command 'execute'`。当前新增的 `status` 和 `cancel` 仅适用于未执行的本地草稿，不能证明批准后零合并、部分成功恢复或竞争取消。`evidence.json` 的旧内容错误地将依赖门槛当作 item 1，且字段不符合现有解析器；现保留三个待验证项目并清空已通过项目。`kc evidence check` 返回 manifest 缺少非空 `items`，未运行证据命令；完整功能与对应真实验收完成前不得把它作为通过的 manifest。

## 只读预览开发烟测（历史记录）

从当前工作树运行 `PYTHONPATH=src uv run python tasks/evidence/P2-FEAT-20261228-032712-coordinated-merge/scripts/preview-smoke.py`。隔离场景使用三个真实本地 bare Git 远端和按状态响应的 `gh` 协议替身，真实 CLI 独立进程读取仓库注册、GitHub 响应及本地控制账本。替身拒绝未知或非 GET 请求；用 Git 的独立读取比较每次预览前后的远端 refs。

观察：beta 的写角色撤销与恢复改变对应阻塞；更新 gamma 的真实 topic ref 后，预览读取到新 head 且观察摘要改变。四次预览均没有修改远端 refs；共 101 次只读 `gh` 请求（99 次身份、权限及业务 GET，2 次额度探测）。环境中设置了不同的 `GH_HOST`，替身核实所有请求仍显式指定 github.com；只读权限的评论作者追加的分支信息没有覆盖可信评论。gamma 声明跨仓依赖时预览将其标记为未核实；本地 `reference-transaction` hook 在独立提交的负控中触发、在预览中没有触发。最后移除 alpha 的显式身份并将 remote 指向非 GitHub 地址，预览拒绝推测且未向任一该成员仓库发送请求。开发烟测原始输出和原依赖基线记录移至本地 `.agent-runner/`，避免将其误认为 rv-1 验收文件。

另以只读客户端查询真实 GitHub 的公开 PR #877，在设置不同 `GH_HOST` 时确认返回 `ZataZhang/keda` 的已合并 PR，仓库和 PR 目标节点一致。此检查仅核实只读 API 字段及目标主机，不验证 GitHub 合并行为。隔离烟测不证明令牌的有效合并权限，也不执行批准、互斥、远端合并、取消或恢复。

该阶段待补：跨仓依赖与正式来源、令牌有效权限、完整审查和保护规则、本地验证及禁改扫描；跨机器成员预留、旧客户端互斥、批准、按序执行、未知回包对账，以及执行计划的状态与取消。当前入口始终明确报不可执行；普通单仓队列复用提取后的同仓 Stack 合入判断，其余流程不变。此后来源核对与初步禁改检查的进展见本报告开头。

LOG-002 · PASS（专项，非 Issue 验收）：`tests/test_github_api_budget.py` 用模拟仓库、用户、分支、提交和未知路径发起真实客户端调用，再由新进程读取本机共享账本，断言模拟身份不落盘且固定分类与计数保留。`tests/test_coordinated_merge_preview.py` 还核对依赖与接管读取失败的共享日志；额度探针测试覆盖 403 含零余额时仍暂停共享预算，同时不回显模拟私有正文。

互斥边界：独立复核在临时数据库中复现两个独立恢复账本各自成功领取同一操作，同一个共享文件内才有本机 CAS 互斥；模拟另一机器读取时既有恢复存储会把在途记录转成未知。仓库还有以 GitHub Issue 评论实现的认领仲裁与租约，但其仲裁依赖对并发评论的可见性，普通合并写入边界没有检查协调计划成员预留；两者均不足以阻止旧客户端或 GitHub 原生自动合并。现有队列、认领与恢复记录均不能据此保证跨机器成员 fence。需先实现可恢复的共享协调权和所有写入口的受控保留，再验证旧客户端及未知控制权下的拒绝行为。

该阶段增量验证（仅覆盖当时已实现部分）：`PYTHONPATH=src just test` 通过 200 项；预览、额度账本、依赖、人工接管、单仓合并、恢复账本和随包 skill 的专项 pytest 通过 337 项；`PYTHONPATH=src just lint --reuse` 与 `PYTHONPATH=src uv run mkdocs build --strict` 通过。随后为满足单文件行数上限，将用量分类规则整体移入已有的 GitHub 辅助模块；该调整后的 `just test` 通过 90 项，受影响专项通过 142 项，并重新执行只读烟测。PRD structure checker 通过结构检查，不代表验收通过。

## Dependency Gate

只读核对 GitHub PR 元数据：PR #877 已合入 `main`，merge commit `19a708c0d2ecf4ae01771b1cb89ed44a9d1afe4d`；PR #869 已合入 `main`，merge提交 `87d6dce349bdc6bbc106bb810efdc2fb42a6e005`。历史合并提交 `f6a2e37aa9032969b2ada170ec7cfa408aded79d` 的第二父提交是 `87d6dce349bdc6bbc106bb810efdc2fb42a6e005`，第一父提交为 #802 PRD 发布提交 `114ab81457e88b05bef931fe641f81ef87a8803d`。

可复核命令：

```sh
gh pr view 877 --repo ZataZhang/keda --json number,title,state,mergedAt,baseRefName,mergeCommit,url
gh pr view 869 --repo ZataZhang/keda --json number,title,state,mergedAt,baseRefName,mergeCommit,url
git show -s --format='%H%n%P%n%s' f6a2e37a
```

此依赖证据只证明依赖顺序门槛，不证明协调合并功能。rv-1、rv-2、rv-3 和独立复核均未完成。

### 恢复基线

两项依赖合入后，从更新后的 `main`（`87d6dce3`）新建任务分支 `feat/coordinated-merge-802`，以其为第一父提交，在 `53e71672` 纳入认领材料。原 kc 工作树快进到该基线。可用 `git show -s --format=%P 53e71672`、`git diff --stat 87d6dce3 53e71672` 核对。只有已发布的需求文档，未在旧接口上开展功能实现。

唯一协调权是 §7.1 的实施内容。应从只读 CLI 和预检负例开始，执行前验证持久化争用与各写入口互斥，无法证明时拒绝写入。真实入口验证使用隔离仓库，不操作业务 PR。除已核实的依赖门槛外，其余验收项仍须逐项验证。
