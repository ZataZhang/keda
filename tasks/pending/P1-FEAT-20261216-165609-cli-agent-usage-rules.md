# PRD: 在 kc CLI 中配置、试算和采集自定义执行器的 Token 用量

> ✅ **交付前置**：无上游依赖。结构化声明见 §8 Delivery Dependencies。
>
> ⬜ **验收状态**：未开工。以 §9 Acceptance Checklist 为准。

Part A 说明用户如何验证数字可信。Part B 给出拟新增命令、规则和验收方法。本文是方案，新增入口尚未实现。

## Feature Overview (功能一览)

- 用终端为新旧执行器配置用量规则，预览后再保存，随时恢复默认（FR-1）。
- 用真实格式的样本检查字段和计算结果，定位解析失败原因（FR-2）。
- 直接调用和工作流使用同一套规则，已入账的用量可离线查询（FR-3、FR-4）。

# Part A · 人审层 (Review Layer)

## 1. Introduction & Goals

### Problem Statement

用户已经可以在终端注册 Grok 这样的自定义执行器。注册时可以选择回复格式，却无法告诉 kc 从哪里读取新的用量字段。一次 Kimi 验证在本机会话里有 19 条用量记录，原调用账本里没有。按执行器单独补代码，下一种格式仍会遇到同样的问题。

### Interpretation (解读回显)

**行为样例**

| 验证方式 | 输入 / 操作 | 期望观察到的结果 |
|---|---|---|
| 👀 人审 + 自动验证 | 注册一个新工具，在终端用两条逐次用量和一条最终汇总试算。 | 命中两条，非缓存输入 15、输出 5、缓存读 10、写 0，总量 30。汇总不再加一次。试算不启动工具。 |
| 👀 人审 + 自动验证 | 输入总数 25 已含缓存读取 10，输出 5 已含推理 2。 | 非缓存输入 15，总量仍为 30。若映射指向不存在的字段，指出字段并保留原配置。 |
| 🤖 自动验证 | 复用同一个本地会话执行两次，第二次产生新记录。 | 第二次只取本轮。目录不符或找到多份候选时不给出数字，原任务照常结束。 |
| 🤖 自动验证 | 工作流结束后删除临时会话并修改规则，重新查询。 | 仍能查到原来 30 个 Token，调用数为 1。未配置的工具保持原有行为。 |

**我默默定了这些**

- 用户可编辑文本规则并用脚本配置，默认只预览。修改影响之后启动的调用。
- 试算只读样本。正式采集只使用明确选择的来源。无可靠值时显示原因，真实的零保留为零。

**我理解为不做**

- 不要求打开 Console，不新增网页配置页，不执行用户提供的解析脚本，不自动改写历史用量。

**可证伪解读**：如果接入另一种字段名仍要改 kc 源码，或样本能算出 30 而真实调用没有记录，这次交付就不成立。

- [ ] 我确认以上解读和边界。

### What The User Gets

用户拿到 CLI 输出样本即可独立配置、验证、启用和撤销。无需为每个新品牌安装插件。

### Measurable Objectives

全程关闭 Console。两种数据来源均通过真实子进程验证。试算与实际调用的各项计数一致。缺失、重复和跨会话的反例均有明确结果。

## 2. Human Review Map (介入与风险地图)

### 是否允许新工具自动读取本机会话？

**建议**：默认仅观察工具输出。用户在本机显式指定该工具的会话目录后，允许读取本次调用对应的文件。项目里的配置不能扩大权限。否则不可信仓库可能诱导用户读取无关文件。

**请确认：** 是否接受按工具授权本地目录，以及会话归属不明确时放弃本次统计？

- [ ] 接受上述限制，支持本地会话和标准输出（推荐）。
- [ ] 只开放标准输出，保留现有内置的会话读取行为。

**验收：** 同名会话、越界目录和无法区分的轮次均不得产生错误用量或泄露内容。

执行器与自动验证负责字段换算、配置回滚、重复计数、跨平台兼容和命令输出。远端用量接口及模型单价维护不在范围内。

## 3. Usage And Impact After Implementation

维护者注册工具后导出示例，按厂商输出修改字段，先用脱敏样本试算，再保存并运行一次。脚本可读取结构化结果。已有工具无需迁移。统计失败时仍能获得原任务结果，按诊断调整规则即可，无需为补账重跑任务。

## 4. Requirement Shape

一个完整能力覆盖配置、试算、采集、入账和查询。标准输出和本地会话共用同一计算规则，差别在获取记录的方式。只有能可靠识别本次调用的数据才参与统计。

# Part B · 执行器层 (Build Layer)

## 5. Repository Context And Architecture Fit

- 现有 `kc agent add --output-protocol` 选择已注册的输出协议。`AgentProfileSpec` 和 `get_output_protocol_registry` 负责回复提取。保留其职责。`agent_onboarding.py` 已有全局配置预览和写入模式。
- `process_runner.py` 在存在输出协议时创建 `StreamUsageCollector`。`agent_stream_usage.py` 兼容逐条事件及最终结果。普通输出路径还观察 stderr，不能直接将合并后的文本当作自定义 stdout 输入。
- `agent_direct_exec.AgentExecResult` 已返回 `token_usage`。`agent_invocation_tracing.py` 写调用结束事件。`kc tokens` 读取统计，直调结果和 Issue 账本是两条不同出口。
- 当前工作树的 `agent_session_content.py` 有 Kimi 工作树和会话匹配，`_finish_detail` 有历史缺失时的只读补充。实现前核对目标分支，存在则复用，缺失则以脱敏 Kimi 样本验证同一规则。不得依赖未合并页面改动。
- **Existing PRD Relationship**：检索 `tasks/pending/` 无同范围交付。归档的 `agent-token-usage-stats`、`agent-token-usage-cli` 已建立用量统计和终端查询。本次只扩展采集入口。符合 ROADMAP 的低成本交付目标。
- **No frontend impact**：本次新增交互全部在 CLI。保留 Console 消费的既有统计字段，无新增 HTTP 接口和数据库表。

## 6. Recommendation

### Recommended Approach

在 `kc agent` 下增加 `usage` 命令组。使用有版本的声明式 TOML 规则。注册、回复协议、模型报价和用量映射分别维护。一个执行器一份生效规则，内置与自定义名称均可绑定。

### Proposed Solution Summary (实现机制)

来源读取器只交付属于此次调用的记录。纯函数按过滤条件选行、提取字段并归一到 `TokenUsage`。试算和运行共用函数，持久化仅发生在已有调用记账路径。运行开始冻结规则摘要，完成时输出计数和来源。

### Alternatives Considered

| 方案 | 取舍 |
|---|---|
| 每个 CLI 新写 Python 分支 | 单次快，但新增字段名就要发版，无法由用户独立配置。 |
| 让用户编写插件或 shell 脚本 | 能处理复杂格式，但引入代码执行权限和跨平台依赖。 |
| 声明式规则配受限来源（推荐） | 覆盖结构化输出和 Kimi 类文件，能离线测试。无法可靠匹配的格式交给已有专用适配器。 |

## 7. Implementation Guide

### 7.1 Core Logic

#### 终端流程

以下 `usage` 子命令均为拟新增。`mycli` 代表已安装的外部程序。已经注册的 Grok 跳过第一行，规则按其实际输出填写。

```bash
kc agent add demo --bin mycli --output-protocol plain --write --yes
kc agent usage template stdout-jsonl > demo.toml
# 按下方样例编辑 demo.toml，并将三行事件保存为 sample.jsonl
kc agent usage test demo --rule demo.toml --sample sample.jsonl --json
kc agent usage set demo --rule demo.toml
kc agent usage set demo --rule demo.toml --write --yes
kc agent usage show demo --json
kc agent exec --agent demo --json "只回复 OK"
# 以下查询要求 demo-repo 的工单 42 已通过工作流运行
kc tokens --repo-id demo-repo --issue 42 --json
kc agent usage reset demo --write --yes
```

- `template` 还提供 `session-jsonl` 和 `kimi`。默认 stdout 为可编辑 TOML。`test` 省略 `--rule` 时取当前有效规则，`--sample -` 从标准输入读取。只解析明确传入的样本，不启动 CLI、不扫描本机、不写账本。文件规则试算注明“未验证运行归属”。
- `set/reset` 默认预览差异，写入沿用 `agent add` 的确认与无交互约束。`show` 返回模式、来源、规则版本、规范化摘要和映射。恢复默认仅移除当前覆盖。所有新命令支持 `--json`，失败按现有 stderr 信封，参数或样本无效为 2，执行器不存在为 3，越权为 4，冲突为 5。
- 规则保存到全局用户配置的拟新增 `[agent_runner.usage_rules.<name>]`，独立于内置注册块。只接受本机用户层，拒绝项目层注入。核对现有配置写入路径，复用已有保护并补齐缺少的锁和原子替换，校验失败保留原文件。新进程读取新配置，常驻 runner 于下一次调用重新读取该用户层，单次调用期间不热切换。

#### 样例与规则语义

```toml
version = 1
source = "stdout_jsonl"
aggregation = "sum"
input_includes = ["cache_read"]

[match]
type = "step.done"

[fields]
model = "model"
input = "usage.in"
output = "usage.out"
cache_read = "usage.hit"
cache_write = "usage.write"
reasoning = "usage.think"
```

```jsonl
{"type":"step.done","model":"demo-v1","usage":{"in":18,"out":3,"hit":8,"write":0,"think":1}}
{"type":"step.done","model":"demo-v1","usage":{"in":7,"out":2,"hit":2,"write":0,"think":1}}
{"type":"result","usage":{"in":25,"out":5,"hit":10,"write":0,"think":2}}
```

预期 `test --json` 核心字段如下。只输出白名单计数和诊断，禁止回显原始行。

```json
{"matched":2,"ignored":1,"model":"demo-v1","token_usage":{"input_tokens":15,"output_tokens":5,"cache_read_input_tokens":10,"cache_creation_input_tokens":0,"reasoning_tokens":2,"total_tokens":30},"warnings":[]}
```

- 路径只支持对象键的点分访问。`match` 所有键精确相等，拒绝表达式、脚本、未知选项和负数、布尔、浮点计数。输入和输出必填。未映射缓存按现有四项结构贡献 0，同时标记未提供字段，不能误称实测零。已配置字段缺失则该次不可完整计量，返回字段路径和行号。推理可缺省，缺失为未知，不能超过输出。
- `sum` 只累加逐次增量。`last` 只取本次调用最终快照。`delta` 仅适用于有明确起点和终点的累计计数，两者之差逐字段非负，基线缺失或重置拒算。先求各项增量，再扣 `input_includes` 明列的缓存读、写。扣后不得为负。总量为非缓存输入、输出、缓存读、缓存写之和。推理属于输出。单调用多模型拒绝合并计价。
- 未配置时沿用现有自动采集。配置后用量只取指定来源，不叠加自动解析或用默认猜测覆盖失败。原有会话 ID、回复及模型识别保持独立。自定义模型与已有报告冲突时不给出错误归属。采集失败保留原退出码和文本，`token_usage=null`，附加 `usage_observation` 给出来源、规则摘要、命中数、未提供字段和稳定原因码。`kc agent exec --json` 与结束事件复用诊断，旧记录兼容。禁止记录样本、原文和绝对路径。

#### 会话文件和实际运行

`template kimi` 提供如下来源片段。`session_id` 沿用已识别的会话 ID。新工具也可配置 `session_id_field` 从 stdout JSON 对象提取唯一标识。通用模板允许不用分桶目录，规则里的 `*` 最多一个完整目录段。状态文件与记录使用同一个解析出的会话目录。

```toml
version = 1
source = "session_jsonl"
aggregation = "sum"
input_includes = []

[session]
root = "~/.kimi-code/sessions"
directory = "*/{session_id}"
state = "state.json"
id_field = "id"
cwd_field = "cwd"
records = "agents/main/wire.jsonl"
time_field = "time"
time_unit = "unix_ms"

[match]
type = "usage.record"
agentId = "main"
usageScope = "turn"

[fields]
model = "model"
input = "usage.inputOther"
output = "usage.output"
cache_read = "usage.inputCacheRead"
cache_write = "usage.inputCacheCreation"
```

- 只展开本机用户目录，限定专用根，禁止整盘、整个用户目录、父级跳转、递归匹配和链接逃逸。会话 ID 只允许单个安全路径段。验证状态文件 ID 和规范化工作目录，按本次进程起止时间筛选。并发同会话窗口无法唯一归属时拒算。限定候选数、单文件 16 MiB 和读取时限。Windows 同时检查目录联接。样本试算和实际寻址分别验证。
- 将规则快照经 agent 调用描述和进程接口传到 `process_runner`，覆盖直调、工作流和异常退出。自定义 stdout 只观察过滤前的 stdout，按行只消费一次，防止流式读取再解析完整缓冲。session 在进程结束、写完成事件之前读取。不能把 stderr、上下文副本或父子工作流均当作另一份用量。
- 保留原有 `CommandResult.token_usage` 和账本结构，诊断放可选摘要。已写用量永远优先。存在新规则的失败诊断时禁止旧 Kimi 回退重新猜算。旧记录维持原读取行为。直接调用从 `exec --json` 查看。`tokens --issue` 只验证真实 Issue 工作流，不能为了演示伪造 Issue 归属。

### 7.2 Change Impact Tree

```text
src/backend/
  api/cli_typer_agent.py + cli_parsed_commands/   注册命令、帮助、输出和错误
  core/shared/models/ + interfaces/              规则快照、观测摘要与进程参数
  core/use_cases/agent_onboarding.py             复用注册名校验和用户配置写入
  core/use_cases/agent_direct_exec.py            直调 JSON 保留旧字段
  core/use_cases/agent_invocation_tracing.py     结束事件持久化与异常结果
  engines/agent_runner/                         各调用路径传递同一份规则
  infrastructure/config/                        加载可信用户层
  infrastructure/agent_stream_usage.py          复用内置采集与计数模型
  infrastructure/agent_usage_rules.py            新增受限字段解析，供试算与运行共用
  infrastructure/process_runner*.py             原始流和退出后文件读取
tests/                                          新增命令、计算、进程及工作流验收
docs/guides/agent-runner.md + mkdocs.yml         接入步骤、失败排查
src/backend/engines/agent_runner/templates/skills/kedacode-operator/SKILL.md
                                                同步命令、退出码和机器输出
```

### 7.3 Executor Drift Guard

按 §7.1 的三行样本先写失败测试。不得按品牌名分支替代通用规则，不得在统计页解析原文。核对 `kc schema --json`、帮助、既有输出协议和全局配置格式。通过 core 的装配入口调用底层，API 不直接导入 infrastructure。不得在真实用户配置内测试。

### 7.4 Flow and ER Diagram

```mermaid
flowchart LR
  A[用户规则] --> B[校验并冻结]
  B --> C[样本或本次运行记录]
  C --> D[过滤与计数归一]
  D --> E[离线试算]
  D --> F[直接调用结果]
  D --> G[工作流调用结束事件]
  G --> H[kc tokens]
```

无新增实体关系或数据库迁移。样本只走试算出口。

### 7.5 Risk Classification Register

| 变更 | 级别及原因 | 介入与检查 |
|---|---|---|
| 本地目录授权与归属 | R3，跨目录读取会泄漏本机数据 | §2 用户选择，rv-2 越界反例 |
| 配置保存、规则算法、直调 | R2，静默重复计数会影响成本 | rv-1 样本和新进程逐字段核验 |
| 记账和兼容 | R2，持久化错误影响历史统计 | rv-3 清理文件后独立查询 |
| 帮助及文档 | R1，入口可发现性 | rv-4 命令与文档对照 |

### 7.6 Realistic Validation Plan

从仓库根执行。实现时新增配置试算、会话隔离和工作流记账三组测试到 `tests/test_agent_usage_cli.py`。每个测试用临时 HOME、USERPROFILE、配置和数据库，给 PATH 加入临时 demo 外部 CLI。它只输出 §7.1 样本或生成临时会话，不替换 kc。测试在隔离子进程中逐条执行下列真实命令并留存脱敏输出。demo-repo 是沙箱注册仓库，42 是本地测试工单。实际工作流使用项目已有 runner 测试装配提供工单，禁止发起真实发布。外部厂商实跑可选，无密钥路径必须通过。

```yaml
- id: rv-1
  behavior: 终端试算、保存、直接执行与撤销
  reviewer: human
  tier: R2
  test_layer: e2e
  required_for_acceptance: true
  real_entry: "uv run kc agent usage test demo --rule demo.toml --sample sample.jsonl --json && uv run kc agent usage set demo --rule demo.toml --write --yes && uv run kc agent exec --agent demo --json OK"
  expected: "命中两条，总量30，推理2，试算与直调四项相等。错字段指出行号。非法版本保存失败，原配置不变。reset 恢复自动模式。"
  mock_boundary: "仅外部程序按样本发流，另发 stderr 干扰行。真实配置和 CLI。"
  critical_value_source: "§7.1 两条 step.done 和一条 result，由样本文件与外部 CLI 分别提供"
  must_cross: "CLI → 用户配置 → 新进程 → stdout → CommandResult → JSON"
  forbidden_bypasses: "不得直接构造 TokenUsage 或把试算结果注入执行结果"
  fresh_state_probe: "新进程运行 uv run kc agent usage show demo --json 并复跑 exec"
  final_tree_evidence: "记录最终树、配置摘要与 stdout，采集或命令变动即重跑"
  presentation: "rv-1.txt，核对 matched=2 与两次 total_tokens=30"
- id: rv-2
  behavior: 文件只归入本轮，越界和不确定归属安全失败
  reviewer: verifier
  tier: R3
  test_layer: sandbox
  required_for_acceptance: true
  real_entry: "uv run kc agent usage set demo --rule session.toml --write --yes && uv run kc agent exec --agent demo --json OK"
  expected: "有效轮次30。越界、同名多目录、工作目录错误、超限和缺基线均无用量，有诊断，业务结果保持 OK。"
  mock_boundary: "仅替代外部 CLI，使用实际文件系统、状态文件和子进程"
  critical_value_source: "沙箱 CLI 输出会话 ID，按实际 cwd 和时间写两轮记录，前一轮另含 999"
  must_cross: "全局规则 → 进程会话 ID → 真实目录和时间验证 → 聚合 → 结束结果"
  forbidden_bypasses: "不直接传已筛选记录，不替换路径校验，不读取开发者主目录"
  fresh_state_probe: "新进程复用同一会话，检查结果不含上轮数据和文件内容"
  final_tree_evidence: "记录最终树和 macOS、Windows 文件系统结果，寻址变更重跑"
  negative_control: "uv run pytest --no-testmon -q tests/test_agent_usage_cli.py -k session_boundary"
  expected_fail: "将有效 state 的 cwd 改为其他仓库后原成功断言必须变红，正式测试断言归属失败且无用量"
- id: rv-3
  behavior: 工作流一次入账，历史与规则文件解耦
  reviewer: verifier
  tier: R2
  test_layer: e2e
  required_for_acceptance: true
  real_entry: "uv run kc run --repo-id demo-repo && uv run kc tokens --repo-id demo-repo --issue 42 --json"
  expected: "一次调用总量30，清理会话和修改规则后不变。未配置规则的原协议测试保持通过。"
  mock_boundary: "仅隔离远端工单和外部 CLI，实际运行调度、追踪、数据库和统计查询"
  critical_value_source: "真实工作流启动的 demo 子进程，工单42，输出两条增量及汇总"
  must_cross: "runner → 进程 → 结束事件 → 关闭数据库 → 新 CLI 查询"
  forbidden_bypasses: "不预写用量，不用 exec 代替工作流，不通过 Console 补算"
  fresh_state_probe: "删除沙箱会话和规则后新进程运行 uv run kc tokens --repo-id demo-repo --issue 42 --json"
  final_tree_evidence: "绑定最终树与事件摘要，工作流或统计变动重跑"
- id: rv-4
  behavior: 命令发现与帮助一致
  reviewer: verifier
  tier: R1
  test_layer: smoke
  required_for_acceptance: true
  real_entry: "uv run kc agent usage --help && uv run kc schema --json"
  expected: "五个子命令及其参数和文档相符"
  mock_boundary: "不替换命令注册"
```

先区分规则未加载、没有命中、归属失败与写账失败。执行 `uv run pytest --no-testmon -q tests/test_agent_usage_cli.py`、`just test`、`just lint --repo`，记录实际用例数。补测空流、0、负值、累计回退、重复汇总、stderr、超时和非零退出。保留最终代码树标识与未提交变更摘要，关键路径变化后重采。

## 8. Delivery Dependencies

- Depends on tasks/issues:
  - none
- Gate type: none
- Sequence: via-main
- Notes: 仅依赖已有 CLI 及调用账本。与时间线工作树合并时复核只读补充路径。

## 9. Acceptance Checklist

### 9.1 人读呈递区（Human Review Surface）

**主演示脚本**

1. 关闭 Console，查看 demo 的三行样本。
2. 查看试算命中数和各字段，核对汇总行被忽略。
3. 对照保存后的真实调用，确认总量一致，再检查错误字段提示和撤销结果。

| 用户结果 | 交付后查看 | 自查 |
|---|---|---|
| rv-1 只用终端完成接入 | `cat tasks/evidence/P1-FEAT-20261216-165609-cli-agent-usage-rules/rv-1.txt` | 比较试算与直调的 30，核对错误路径与恢复默认。 |

rv-2、rv-3、rv-4 的隔离、账本及命令检查由独立验证者核验，失败才呈递。当前为计划，证据尚未生成。

### 9.2 Acceptance Evidence Package

先核验 rv-2 的目录与归属，再看 rv-1、rv-3 的数值和独立读取，最后检查 rv-4 与常规门禁。证据目录为 `tasks/evidence/P1-FEAT-20261216-165609-cli-agent-usage-rules/`。

### Human-Confirmed

- [ ] 确认按工具授权本机目录、归属不明时放弃统计的实际边界符合 §2（rv-2.txt）。
- [ ] 复核 §9.1 终端体验，可独立完成配置并理解诊断（rv-1.txt）。

### Architecture Acceptance

- [ ] 试算和真实执行共用规则，保留四层依赖和原回复协议（rv-1.txt、lint.txt）。

### Behavior Acceptance

- [ ] 完成来源隔离、计算、恢复默认、失败不改业务结果和历史不重算（rv-1.txt、rv-2.txt、rv-3.txt）。

### Validation Acceptance

- [ ] 真实 CLI、子进程和落库后独立查询均通过，含越界反例与兼容回归（rv-1.txt 至 rv-4.txt）。

### Documentation Acceptance

- [ ] 帮助、机器契约、操作指南、导航和随包技能同步（rv-4.txt）。

### Delivery Readiness

- [ ] 独立验证通过，核对最终树和证据报告，完成消息原样呈递 §9.1（verifier-report.md、evidence-report.md）。

## 10. Functional Requirements

- FR-1：支持模板、离线试算、预览、持久化、查看和撤销。只允许可信用户配置生效。
- FR-2：支持 JSONL 事件匹配、点路径、三种聚合和缓存口径。逐项诊断未知、缺失和不合法值。
- FR-3：直接执行与工作流在同一调用边界选择单一来源。会话授权和归属检查通过后才能读取记录。
- FR-4：工作流结束保存标准用量和来源摘要。旧调用、无配置工具和失败退出语义保持兼容。

## 11. Non-Goals

不新增 GUI、远端查询、任意正则或代码执行、AI 推断、历史补写和新计价体系。原生交互式终端未被 kc 捕获的输出不在范围内。

## 12. Risks And Follow-Ups

格式漂移会导致缺数，保留稳定诊断和可复验样本。文件过晚写完时报告缺失，禁止阻塞主任务。若真实接入反复需要一种新协议，再扩展来源类型。若用户选择仅 stdout，同步删去会话范围和对应验收后再实施。

## 13. Decision Log

| ID | 问题 | Chosen | Rejected | Rationale |
|---|---|---|---|---|
| D-01 | 谁配置 | kc agent usage | 每个工具单独开发 | 新品牌可用终端独立接入。 |
| D-02 | 如何解析 | 受限声明式规则 | 用户脚本 | 离线试算能复用真实计算且不执行任意代码。 |
| D-03 | 何时统计 | 调用结束写账 | 每次打开页面重扫文件 | 清理会话后仍可追溯。 |

### Final Reconciliation

- Interpretation: 待核对最终 §1 和 §2。
- Public behavior and contracts: 待核对命令、退出码、规则及统计。
- Related PRD status: 待核对既有统计与时间线兼容。
- Requirements and risks: 待核对 FR-1 至 FR-4 及目录边界。
- Reconciled differences: 方案阶段，尚未实施。
