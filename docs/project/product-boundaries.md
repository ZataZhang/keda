# 产品边界

KedaCode 以 `kc` CLI 为核心，编排从 GitHub Issue 到 PR 的本地交付。人和拥有相应权限的外部 Agent 都可以调用同一套命令，通过机器可读输出、语义退出码和运行时自省跟进结果。执行任务时可按阶段选用已接入的 Agent CLI。主 Agent 在交付轨与即兴轨上如何选用 `kc` 与原生 Agent CLI，见下文 [主 Agent 与执行器调用边界](#主-agent-与执行器调用边界)。命令与状态流转见 [Agent Runner 指南](../guides/agent-runner.md)，执行器接入原则见 [Agent 选型](../architecture/agent-selection.md)，分层与职责见[系统架构](../architecture/system-design.md)。产品定位不以「数字员工」或组织模拟为卖点：员工形态只提供稳定身份、收件箱与消息流，跨身份协作只传任务单与交付物。

## 用户自有记忆与能力退役

用户拥有自己的知识、偏好和工作方法，选择主 Agent 复盘任务、解释建议并按授权维护这些内容。离开 KedaCode 后，用户仍能直接阅读、修改和复用自己的记忆。

对独立工作流，KedaCode 的职责是提供可追溯的执行事实，按用户指定的范围读取经验，记录实际使用情况，并衡量它对交付的影响。主 Agent 可以建议将某次纠正延续到下一次任务，用户能查到建议的依据、适用范围和修改方式。复盘可以跳过，正常交付无需等待学习或逐条审批。本原则不改变既有 Loop 后台学习的行为。

**复盘与保存分别授权。** 用户的主 Agent 结合说话人、上下文和授权范围理解请求。程序不得通过匹配“复盘”“记住”等词、正则表达式或同义词表来启动复盘、提炼经验或写入记忆。用户说“帮我复盘”只要求分析。日志、引用和代码示例都不能代替用户授权。

用户可以主动要求回顾，也可以在自己的 Agent 中配置任务结束或定期回顾。自动回顾默认关闭。启用后可以汇集建议，只有明确授权或有效预授权覆盖具体内容、目标与操作时，主 Agent 才能写入。KedaCode 的查看入口应区分已接入、实际送达和经评测有效，查询本身不触发学习。

按[自我淘汰型软件的设计理念](https://github.com/ZataZhang/keda/blob/main/README.md#设计理念)，定期用同一批任务比较原生 Agent 与 KedaCode 工作流，分别提供和省略同一份可选经验。模型升级后重新验证。若在特定场景中省略一条经验或绕过某项编排仍能稳定维持验收质量，且每次合格交付成本、被迫接管和人工投入均未增加，就应允许用户在该场景停用它。证据不足时保留未知结论。

退役建议只影响是否使用某项能力。评测无权删除用户知识、取消明确约束、扩大授权或自动切换执行路径。独立工作流的外部记忆接入和四组对照仍在规划中。

## CLI 优先与前端插件

核心工作流优先通过 `kc` 提供，明确命令参数、机读输出和退出码。内置 Console 是默认前端，`kc console` 在本机同时托管界面和同源 HTTP API。共享会话或远程访问有具体需求时，再评估复用现有服务中的相应接口。当前结构见[前端架构](../architecture/frontend-architecture.md)。

自定义前端先按独立运行的本机插件接入。桌面插件通过本地进程调用 `kc`，Web 插件由本机服务代调预设命令并返回结构化结果。比如任务列表插件可在已配置仓库里运行 `kc issue list --state open --json`，用返回结果渲染页面。插件通过 `kc schema --json` 确认可用参数、输出格式和退出码。机读契约见 [Agent Runner 指南](../guides/agent-runner.md)。

首版先用独立客户端验证替换能力。[构想工作台 PRD](https://github.com/ZataZhang/keda/blob/main/tasks/hold/P2-FEAT-20261120-012205-cli-first-concept-workbench.md)已规划让默认界面和自建客户端读取、继续同一个会话，可作为共享状态的首个验证场景。出现多个可复用插件或集中分发需求后，再评估统一安装和管理。

## 任务准入与交付

- **人工授权。** 守护进程从 `agent/ready` 队列认领 Issue，可按标签指定 Agent。需要指定本机时，由人在本机显式运行该 Issue，无需先打就绪标签。Backlog 可按仓库配置自动推进符合条件的 PRD。配置与当前行为见 [Backlog 指南](../guides/agent-runner.md#backlog)。
- **按需澄清。** 无 PRD 的 Issue 也可执行，Issue 正文提供需求依据。复杂需求可通过评论补充背景、复现路径、预期、约束和图片，再按需讨论或生成 PRD。
- **隔离交付。** Runner 在独立 worktree 实现和验证，按发布档位创建 Draft PR。Supervisor 随 PR、CI 和讨论变化继续监督，在 `agent/supervising` 内完成对账、修复或 rebase，遇到需要人工决策的情况交回维护者。
- **任务与战略各有入口。** Console 的 Backlog 管待办和执行状态。项目的工作目标在[仓库根目录的 Roadmap](https://github.com/ZataZhang/keda/blob/main/ROADMAP.md)。

<a id="主-agent-与执行器调用边界"></a>

## 主 Agent 与执行器调用边界

日期：2026-12-11

### 背景

主 Agent 可能把 `kc` 当作「子智能体」统一入口。当前 `kc agent exec` 会等子进程结束后才输出结构化结果（`--json` 下 stdout 仅一个 JSON 对象），执行过程中的流式输出不会向外转发。Roadmap 的主线是 **GitHub Issue → PR 交付链**、中途改派（`kc handoff`）与可评测的委派成本，而不是在 `kc` 内实现通用 sub-agent 运行时。

### 决策（双轨）

1. **交付轨**：需要进仓、验证、PR、监督、改派或可审计交付时，主 Agent **经 `kc`** 调用已注册执行器（`kc run`、`kc handoff`、`kc logs`、`kc run --progress` 等）。
2. **即兴轨**：简单任务、流式对话、无 Issue 的调研或需要频繁增量反馈时，主 Agent **优先直连**原生 Agent CLI（`codex`、`claude`、`grok` 等）或自有工具（MCP、`gh`、搜索）；**不在 `kc` 内补齐**通用 sub-agent 能力（例如 `kc agent exec --progress`、统一增量事件）作为当前产品主线。
3. **`kc agent exec` 定位**：脱离 Issue 的**薄 RPC**——复用仓库 preset、`run`/`generate` profile、`--resume` 与 token 用量，适合脚本或主 Agent **只要终态 JSON** 的场景。

交互式终端对话走 [`kc session`](../guides/agent-runner.md)（不交 kc 解释对话内容）；Keda REPL 仍是独立的 `kc repl`。

### 路由表

| 意图 | 推荐入口 | 说明 |
| --- | --- | --- |
| Issue 实现 / 修复 / 审查 / 监督 | `kc run`、`kc daemon` | worktree、标签、门禁、PR、supervisor |
| 中途追加需求或改派执行器 | `kc handoff` | 在**下一次交接**生效，不向运行中的 `codex exec` 等批处理子进程热注入 |
| 只读盯进度或日志 | `kc logs --issue <N> [--follow]`、`kc events`、`kc issue …` | 不得为「看一眼」误启动 `kc run` |
| 前台交付阶段心跳 | `kc run --progress` | stderr 的 `KC_PROGRESS` 报 **runner 阶段**，不是 adhoc 任务的内容增量 |
| 终端内与执行器对话 | `kc session`（裸 `kc` 等同） | 原生执行器流式输出 |
| 脚本：preset + 终态 + `session_id` | `kc agent exec --json` | 批处理，非实时监控 |
| 即兴 / 流式 / 无 Issue | 原生 Agent CLI 或主 Agent 自有工具 | 流式协议在执行器侧 |

命令细节见 [Agent Runner 指南 · 直接调用执行器（`kc agent exec`）](../guides/agent-runner.md)；执行器注册原则见 [Agent 选型](../architecture/agent-selection.md)。

### 后果与显式不做

- Issue 绑定交付仍走统一 invocation 账本（`[kc-invocation-*]`）、评测与费用归因；**adhoc 直连原生 CLI 不自动计入**该账本——若需全量审计，应把任务纳入 Issue 交付轨。
- 与 [`kc handoff` 归档 PRD](https://github.com/ZataZhang/keda/blob/main/tasks/archive/P1-FEAT-20261208-110500-kc-handoff-midrun-reassignment.md) 一致：运行中不向非交互批处理子进程热插话；改派与补充要求在 `next_handoff` 消费。
- **当前不扩大**写死的规划入口（`kc ask` / `kc deliberate` 等在收薄）来弥补缺 sub-agent SDK；规划与即兴推理偏主 Agent 侧。

### 何时重评

若生产观测到：**adhoc 委派大量经 `kc agent exec` 且因无增量反馈导致重复 spawn、超时或成本浪费**，再评估是否为 `agent exec` 增加可选进度/流式机读协议。触发条件草案见 `tasks/inbox/ideas.md` 中 `2026-12-11 · orchestrator-native-cli-routing` 条目。

<a id="验证门禁的目标边界"></a>

## 验证门禁的目标边界（M12）

仓库维护者决定运行或观察哪些检查、哪些结果是合并和验收的必需条件。KedaCode 负责运行、等待、记录、恢复和监督。检查需要绑定某个版本时，由检查提供方报告适用版本。

仓库级配置契约和兼容迁移仍是待设计项。设计时优先复用本地验证命令、GitHub checks 和现有 verifier，明确缺配、待运行、失败、通过等状态如何处理，以及自动合并如何消费必需检查。发布档位和当前门禁以 [Agent Runner 指南](../guides/agent-runner.md)为准。

**机器可验证的内容在 `kc` 执行与交付阶段直接做完，不建独立「验收中心」。** 自动化测试、跨端集成验证、CI checks 与独立 verifier 应在单次任务交付（或合并前）完成，不后置到合并后再建一套「跨 Issue 联合验收中心 / 共享步骤执行引擎 / 平行本地验收账本」。需要偶发联合抽查多个已合并改动时，走即兴轨由主 Agent 在当前分支直接核对并汇总；后续仅当出现高频真实痛点证据时，才在现有 Backlog 视图内评估轻量批量人审，不另起炉灶。

## 候选扩展

- **FreshAI 本机执行器。** FreshAI 管理通用工作项、运行记录与评审，Keda 管理本机凭证、路径、隔离执行和 Apply 回执。先等 FreshAI 的 Worker Contract 落地，再评审 Keda 连接器。若实际使用反复需要在普通文件夹上执行与评审，首版用单机 CLI 验证复用收益。实施范围与前置条件见[连接器 PRD](https://github.com/ZataZhang/keda/blob/main/tasks/hold/P2-FEAT-20261107-162227-freshai-local-executor-connector.md)。
- **代码托管平台。** GitHub 是主工作流。其他平台的工作由[仓库平台选择](https://github.com/ZataZhang/keda/issues/398)和 [Gitea 对接](https://github.com/ZataZhang/keda/issues/416)承接。

原版工作流、FreshAI 边界图和其他设计问题可从[路线历史](roadmap-history.md)回看。
