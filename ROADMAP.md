# Roadmap

KedaCode 的方向是把 `kc` 做成主 Agent 按需调用的协作 CLI。简单任务由主 Agent 直接完成。需要委派实现、独立审查或跨工具交接时，主 Agent 通过 `kc` 调用 Claude、Codex 等子 Agent，并在执行中调整分工。衡量收益的标准是 **在验收通过率相当的前提下，降低每次合格交付的成本**。

我们要构建一个可量化、可迭代、能从真实任务中成长的 Agent harness：把交付中遇到的难题沉淀为评测题，用验收通过率、成本和人工接管次数衡量每次工作流改动的效果。

更新于 2026-12-08。下图虚线表示当前与后续演进的关键能力。

```mermaid
flowchart LR
    main[主 Agent] -->|直接完成| result[简单任务结果]
    main -.->|委派、查询、改派| kc[kc CLI]
    kc -.->|实现与局部返工| implement[实现 Agent]
    kc -.->|审查指定提交| review[审查 Agent]
    kc -->|跟进交付状态| github[GitHub Issue、PR 与 checks]
```

## 现在 · 稳定性验证与中途改派收尾

复用现有的 [Issue 到 PR 交付链][runner]。`kc handoff` 中途改派原语、后台 Loop Memory 与 `main` CI 失败自动触发修复已陆续落地。内置 [Console][console-delivery] 继续作为默认前端，独立前端可以调用同一套 CLI。

当前聚焦**稳定性验证**：用一个真实 Issue 走通以下闭环并归档 PRD：

1. 主 Agent 委派实现。实现 Agent 开 PR 后，独立的审查 Agent 针对指定提交给出意见。
2. 审查期间，用户追加一条需求。主 Agent 通过 `kc handoff` 随时查询进度、补充要求或改派，并确认调整在下一次交接点生效。
3. 实现 Agent 保留仍然适用的改动，针对受影响部分返工。新提交触发对应的复审，PR 上可以核对新增要求、修复提交和最终审查结论。

## 下一步 · 以配对评测为核心竞争力，驱动工作流迭代

**可量化、可校准的评测体系是 Keda 的核心竞争力**，也是后续 RSI（递归自我改进）和数字员工演进的发动机。沿用[现有配对评测][comparison]的题集、判分方法与 `2026-12-08` 首轮基线，在真实 GitHub 任务上补测中途追加需求场景，按[评测方案][improvement]记录费用。两组使用同一份 PRD、相同的模型选择、工具权限和时间上限，在相同阶段收到同一条追加需求，按相同标准验收。原生 Claude 或 Codex 组也可使用自己的子 Agent。

**每次合格交付的模型成本 = 同批全部尝试的模型费用 ÷ 合格交付数。** 费用计入主 Agent 协调、子 Agent 实现与审查、失败、重试和返工。报告费用覆盖率，费用缺失时单列已知费用。另报端到端耗时、人工接管次数和人工处理时间。只有在重复任务中通过率相当、单位成本稳定下降，且等待和人工投入均可接受时，才扩大使用范围。

模型层面同理：**暂缓小参数模型微调**，先把可验证的评测题与真实轨迹做成资产，并在运行时用大小模型分工降成本；重新评估条件见[可验证交付与数据资产策略](docs/project/verifiable-delivery-strategy.md)。

## 后续 · 跨仓库复用、RSI 与数字员工演进

1. **FreshAI 跨仓库复用**：首条流程验证成本收益、且 FreshAI 的 Worker Contract 稳定后，推进[本机执行器连接器][freshai]。FreshAI 管理工作项与评审，Keda 负责本机执行与结果回传，首个复用目标是让第二个仓库直接采用同一套实现、审查和改派流程，无需重写交接逻辑。
2. **数字员工与 RSI 远景**：在稳定的执行底座、分层记忆与评测闭环之上，逐步演进为「独立数字员工 + 聊天群组」协作形态——支持私聊、常驻项目群与按需创建/完结归档的员工内部小群（自主分工决策、老板全局透明旁观并可随时插话纠偏）；日常/岗位记忆免审批自动生效、团队规范高门槛可回滚，并由评测闭环持续驱动工作流递归自我改进（RSI）。具体想法持续沉淀于 [Idea Inbox](tasks/inbox/ideas.md)。

[产品边界与候选方向][boundaries] · [路线历史][history]

[runner]: docs/guides/agent-runner.md
[comparison]: docs/dev/evaluation-ablation.md
[console-delivery]: tasks/archive/P1-FEAT-20260910-111901-iar-console-bundled-web-terminal.md
[improvement]: docs/project/agent-improvement.md
[freshai]: tasks/hold/P2-FEAT-20261107-162227-freshai-local-executor-connector.md
[boundaries]: docs/project/product-boundaries.md
[history]: docs/project/roadmap-history.md
