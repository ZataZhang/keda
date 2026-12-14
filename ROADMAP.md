# Roadmap

KedaCode 的方向是把 `kc` 做成主 Agent 按需调用的协作 CLI。简单任务由主 Agent 直接完成。需要委派实现、独立审查或跨工具交接时，主 Agent 通过 `kc` 调用 Claude、Codex 等子 Agent，并在执行中调整分工。衡量收益的标准是 **在验收通过率相当的前提下，降低每次合格交付的成本**。

当前最值得降低的成本是**任务中断后，维护者必须查日志、换执行器或手动恢复的时间**。把真实故障做成可重复的评测题，同时核对交付质量、费用和被迫接管次数。

更新于 2026-12-14。实线表示已有路径，虚线表示本轮计划补齐的行为。

```mermaid
flowchart LR
    main[主 Agent] -->|直接完成| result[简单任务结果]
    main -->|委派、查询、改派| kc[kc CLI]
    kc -->|实现与局部返工| implement[实现 Agent]
    kc -->|审查指定提交| review[审查 Agent]
    kc <-->|读取认领与交付状态、回写结果| github[GitHub Issue、PR 与 checks]
    kc --> recovery[运行记录、检查点与恢复对账]
    recovery -.->|自停后核对归属并重新认领| kc
    kc -.->|确认额度耗尽后切换或停止| candidates[当前阶段获准的执行器]
    kc -.->|修复后按新提交刷新一次证据| github
    recovery -.->|脱敏并复现故障| replay[系统行为 Eval]
    replay -.->|固定评测器对照新旧版本| decision[维护者核对退化与收益]
    decision -.->|授权后采用| kc
```

即兴、流式或无 Issue 的任务由主 Agent 直连原生 Agent CLI 或自有工具；经 `kc` 的委派以 Issue 交付与改派为主。详见 [产品边界 · 主 Agent 与执行器调用边界](docs/project/product-boundaries.md#主-agent-与执行器调用边界)。

三个方向共用验收标准。**自主交付**先让任务在故障后安全继续。**自我改进**要求候选版本证明没有损失已有能力。**数字员工**要证明在同样的总预算下，分工能减少人的主动投入。验收看真实交付，离线对照用于选择策略。评测通过不改变权限、合并或部署决定。

## 现在 · 减少任务中断后的人工接管

复用现有的 [Issue 到 PR 交付链][runner]、后台 Loop Memory 和 `main` CI 失败自动修复。内置 [Console][console-delivery] 继续作为默认前端。恢复时先核对谁还能写、已有工作走到了哪一步。人工已接管、接受、合并或关闭的任务按原决定收尾。

12 月 1 日至 14 日上午，本机 5 个仓库的 120 次运行涉及 80 个 Issue，其中 42 个曾失败或阻塞。13 次认领失效集中在 Keda 以外两个仓库的 4 个 Issue，均紧邻唤醒。一次中断可能重复出现，也可能自行恢复。详见[样本范围、代码复核与接管统计][improvement]。

| 优先级与执行入口 | 为什么现在做 | 如何认定完成 |
| --- | --- | --- |
| P0 [失去认领后的安全恢复][lease] | 旧执行已停，守护进程仍存活，任务可能长时间无人继续。 | 有人接手时旧执行不再写。无人接手且租期届满后，重新认领并复用进度。已有同版本 PR 时只补交接。 |
| P1 [明确额度耗尽就停止原地重试][quota] | 当前分类器漏掉历史中文限额提示，末位监督者还可能反复调用。 | 同轮同一候选只调用一次。按已有授权切换或报告实际原因，普通崩溃仍可重试。 |
| P1 [修复后按新提交刷新证据][evidence] · [#599](https://github.com/ZataZhang/keda/issues/599) | [PR #603](https://github.com/ZataZhang/keda/pull/603) 已合入并获人工确认。复核还发现取错比较基准和 PR 正文丢失任务信息的问题。 | 两个入口在有有效材料时各发布一次。错版不发，发布失败保留推送结果与原审查条件。 |
| P1 [系统行为 Eval][replay] · [#602](https://github.com/ZataZhang/keda/issues/602) · [#607 已合入](https://github.com/ZataZhang/keda/pull/607) | 持续失败和稍后恢复可以有完全相同的前两轮表现。只看重试次数会奖励提前放弃。 | `kc eval replay` 已识别提前停止、跳检和接管后写入。独立复核通过，可用于比较恢复策略。 |
| P1 [按进展恢复检查][progress] · 固定回放已通过 | 同一故障仅改变耗时就可能耗尽重试。 | 固定回放中持续故障从 5 次检查降到 3 次，延迟恢复仍能交付，接管后停止追加检查。线上接管率待观察。 |

**认领恢复仍为 P0**。额度和证据修复可独立交付。用主线冻结的[系统行为回放][design]对照恢复改动。先确认评测器能拒绝会丢失交付的候选，再比较检查成本。#599 处理修复后的证据，执行期间遇到的重复检查另作评测素材。各项按自身 PRD 走真实入口和独立复核。

**对照通过后看真实结果**。沿用接下来 20 个开发任务的观察计划，巡检单列。分版本报告验收结果、被迫接管次数、主动处理时间和记录覆盖率。不能从多跑几遍同一道题推算节省的人工时间。

**巡检与看板先观察现行版本**。巡检自阻塞、单条状态刷新和部分快照关闭回写已有改动。只有新证据表明同一问题重复打扰人、误派工或遗漏接手时，才扩展功能。跨任务共享额度冷却需要先识别实际额度池和恢复条件。

## 下一步 · 用配对评测决定哪些工作值得委派

[`kc handoff` 已验收归档][handoff]。本轮故障回放通过且有接管基线后，沿用[现有配对评测][comparison]的题集、判分方法与 2026-12-08 首轮基线，补测真实 GitHub 任务中的中途追加需求。

1. 两组使用同一份 PRD、模型选择、工具权限和时间上限。原生 Claude 或 Codex 组也可使用自己的子 Agent。
2. 实现者开 PR，独立审查者核对指定提交。两组在相同阶段收到同一条追加需求。Keda 组用 `kc logs --issue <N>` 查进度，用 `kc handoff` 补充要求或改派，核对下一次交接的消费记录。
3. 复用仍适用的改动，局部返工。核对新增要求、修复提交和针对新提交的复审结论，按相同标准验收。按[评测方案][improvement]记录费用和主动处理时间。

**每次合格交付的模型成本 = 同批全部尝试的模型费用 ÷ 合格交付数。** 费用计入主 Agent 协调、子 Agent 实现与审查、失败、重试和返工。报告费用覆盖率，费用缺失时单列已知费用。另报端到端耗时、人工接管次数和人工处理时间。只有在重复任务中通过率相当、单位成本稳定下降，且等待和人工投入均可接受时，才扩大使用范围。

模型层面同理：**暂缓小参数模型微调**，先把可验证的评测题与真实轨迹做成资产，并在运行时用大小模型分工降成本；重新评估条件见[可验证交付与数据资产策略](docs/project/verifiable-delivery-strategy.md)。

## 后续 · 跨仓库复用、RSI 与员工形态的轻量验证

系统行为题稳定后再逐步扩大范围，按以下结果决定下一步投入。

| 候选 | 何时开始 | 值得继续的证据 |
| --- | --- | --- |
| 从运行记录提取候选题 | 人工整理多次遇到同类故障，且可去除私有信息 | 第二台机器可独立复现，维护者确认预期与反例后才入库。 |
| 自主改进提案 | 评测器已能拒绝错误候选，有独立留出题 | 在已授权范围内给出可撤回的修改及对照证据，由维护者决定是否采用。 |
| 数字员工协作评测 | 单 Agent 已有稳定交付与成本基线 | 同题、同权限和总预算，计入交接与返工，验收不退化且人工投入或成本有稳定改善。 |

1. **FreshAI 跨仓库复用**：首条流程验证成本收益、且 FreshAI 的 Worker Contract 稳定后，推进[本机执行器连接器][freshai]。FreshAI 管理工作项与评审，Keda 负责本机执行与结果回传，首个复用目标是让第二个仓库直接采用同一套实现、审查和改派流程，无需重写交接逻辑。
2. **RSI 与员工形态**：RSI 只依赖评测闭环与工程护栏。员工侧不做组织结构，只验证轻量形态——每个员工是一个稳定身份（永不改名的引用、权限与预算边界、独立记忆命名空间、可审计账本）加一个收件箱和一条可插话的消息流；员工之间通过标准工具异步委派子任务，只传任务单与交付物，不建多轮对话群。岗位记忆沿用两层治理（日常/岗位记忆免审批生效、全仓正式 Skill 高门槛可回滚）。群组协作 PRD 已于 2026-12-10 移入 `tasks/hold/`；**重新评估该形态的条件**：轻量委派实际运行后确认「单次委派不够用，员工之间必须围绕模糊需求多轮来回」，届时先按真实使用经验修订该 PRD 的群聊边界与护栏，再移回 `tasks/pending/`。

[产品边界与候选方向][boundaries] · [路线历史][history]

[runner]: docs/guides/agent-runner.md
[lease]: tasks/pending/P0-BUG-20261214-112143-resume-fenced-daemon-claims.md
[quota]: tasks/pending/P1-BUG-20261214-112342-stop-retries-on-confirmed-executor-quota.md
[evidence]: tasks/archive/P1-BUG-20261214-112741-refresh-post-repair-evidence-once.md
[design]: docs/architecture/runner-behavior-eval.md
[replay]: tasks/archive/P1-FEAT-20261214-132650-replay-runner-recovery.md
[progress]: tasks/archive/P1-BUG-20261214-132704-recover-checks-by-progress.md
[handoff]: tasks/archive/P1-FEAT-20261208-110500-kc-handoff-midrun-reassignment.md
[comparison]: docs/dev/evaluation-ablation.md
[console-delivery]: tasks/archive/P1-FEAT-20260910-111901-iar-console-bundled-web-terminal.md
[improvement]: docs/project/agent-improvement.md
[freshai]: tasks/hold/P2-FEAT-20261107-162227-freshai-local-executor-connector.md
[boundaries]: docs/project/product-boundaries.md
[history]: docs/project/roadmap-history.md
