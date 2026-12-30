# 工作流目标配置与执行监控 · 证据报告

## 人审导航 / Human Review Navigation

- 集中人审入口：`just prd review tasks/archive/P1-FEAT-20261221-180531-workflow-goal-console.md`。包含 D-01 和 §9.1 两项待决问题；执行方未代勾。
- 主演示：约 37 秒、四段中文字幕、真实 Codex，不是回归用例视频。

<video controls src="demo-goal-console.mp4"></video>

本地录屏：`open "/Users/zata/code/keda/.kc-worktrees/kc/zatazhang/keda/issue-706/tasks/evidence/P1-FEAT-20261221-180531-workflow-goal-console/demo-goal-console.mp4"`
- PR / CI：runner 尚未创建 PR 或运行远端 CI，本报告不虚构链接。以下为本地真实入口证据，均已由执行方交叉核对。
- 图片均为 `live integration / real user flow`，通过真实 `/app/workflows/`、真实 API、仓库 JSON 和 SQLite 采集；不是 component preview。

### rv-1 · 新版本、实际驱动和旧版本回读

![rv-1 新运行实际 managed 驱动、缺口和剩余额度](rv-1-review.png)

本地图片：`open "/Users/zata/code/keda/.kc-worktrees/kc/zatazhang/keda/issue-706/tasks/evidence/P1-FEAT-20261221-180531-workflow-goal-console/rv-1-review.png"`

![rv-1 新版本 revision](rv-1-version.png)

本地图片：`open "/Users/zata/code/keda/.kc-worktrees/kc/zatazhang/keda/issue-706/tasks/evidence/P1-FEAT-20261221-180531-workflow-goal-console/rv-1-version.png"`

![rv-1 旧运行保持原 revision](rv-1-old-run.png)

本地图片：`open "/Users/zata/code/keda/.kc-worktrees/kc/zatazhang/keda/issue-706/tasks/evidence/P1-FEAT-20261221-180531-workflow-goal-console/rv-1-old-run.png"`

预期核对：新版本 revision 与旧运行不同，新运行显示 `auto → managed`、用量和缺口；旧运行仍是原 revision。

### rv-2 · 原生与未验证执行器限制

![rv-2 原生限制并禁用保存](rv-2-review.png)

本地图片：`open "/Users/zata/code/keda/.kc-worktrees/kc/zatazhang/keda/issue-706/tasks/evidence/P1-FEAT-20261221-180531-workflow-goal-console/rv-2-review.png"`

预期核对：原生 max_turns 限制具体可见，保存禁用；显式单次保存后 fresh GET 不含 goal。

### rv-3 · 请求、暂停、继续与取消回执

![rv-3 已确认暂停](rv-3-paused.png)

本地图片：`open "/Users/zata/code/keda/.kc-worktrees/kc/zatazhang/keda/issue-706/tasks/evidence/P1-FEAT-20261221-180531-workflow-goal-console/rv-3-paused.png"`

![rv-3 pause、resume、cancel 已生效](rv-3-review.png)

本地图片：`open "/Users/zata/code/keda/.kc-worktrees/kc/zatazhang/keda/issue-706/tasks/evidence/P1-FEAT-20261221-180531-workflow-goal-console/rv-3-review.png"`

预期核对：回执前只显示请求中；三条真实回执均为 applied；取消返回和 Escape 零请求，确认后不再续跑。

### rv-4 · 双窗口旧版本冲突

![rv-4 409 保留草稿并对照最新值](rv-4-review.png)

本地图片：`open "/Users/zata/code/keda/.kc-worktrees/kc/zatazhang/keda/issue-706/tasks/evidence/P1-FEAT-20261221-180531-workflow-goal-console/rv-4-review.png"`

预期核对：A 草稿不变，B 最新节点可对照，采用最新 revision 不自动合并或覆盖字段。390px 深色真实侧栏。

### rv-5 · 断连待核对与轮次上限

![rv-5 写入后断连待核对](rv-5-review.png)

本地图片：`open "/Users/zata/code/keda/.kc-worktrees/kc/zatazhang/keda/issue-706/tasks/evidence/P1-FEAT-20261221-180531-workflow-goal-console/rv-5-review.png"`

![rv-5 max_turns 与剩余零轮](rv-5-limit.png)

本地图片：`open "/Users/zata/code/keda/.kc-worktrees/kc/zatazhang/keda/issue-706/tasks/evidence/P1-FEAT-20261221-180531-workflow-goal-console/rv-5-limit.png"`

预期核对：分别显示 `needs_reconciliation` 和 `max_turns`；待核对与失败记录均不提供盲目重跑入口。

## 原型与真实实现对照

原型只表示设计意图，真实截图表示 `live integration`。每对保持同状态、1440px 浅色（rv-4 为 390px 深色）和代表性数据。

### rv-1 · 成功交付

设计意图：`docs/prototypes/configurable-workflows/assets/goal-success.png`。

![原型成功交付](../../../docs/prototypes/configurable-workflows/assets/goal-success.png)

真实实现：`rv-1-review.png`（已在上文内嵌），显示真实 managed 驱动和完成记录。

### rv-2 · 原生模式禁止保存

设计意图：`docs/prototypes/configurable-workflows/assets/goal-native.png`。

![原型原生模式禁止保存](../../../docs/prototypes/configurable-workflows/assets/goal-native.png)

真实实现：`rv-2-review.png`（已在上文内嵌），显示真实版本能力限制。

### rv-3 · 已确认暂停

设计意图：`docs/prototypes/configurable-workflows/assets/goal-run.png`。

![原型已确认暂停](../../../docs/prototypes/configurable-workflows/assets/goal-run.png)

真实实现：`rv-3-paused.png`（已在上文内嵌），独立刷新后 execution=waiting、pause=applied。

### rv-4 · 旧版本冲突

设计意图：`docs/prototypes/configurable-workflows/assets/goal-conflict.png`。

![原型旧版本冲突](../../../docs/prototypes/configurable-workflows/assets/goal-conflict.png)

真实实现：`rv-4-review.png`（已在上文内嵌），同为 390px 深色和 A/B 草稿对照。

### rv-5 · 断连与上限

设计意图：`docs/prototypes/configurable-workflows/assets/goal-unknown.png` 和 `goal-limit.png`。

![原型写入后断连](../../../docs/prototypes/configurable-workflows/assets/goal-unknown.png)

![原型轮次上限](../../../docs/prototypes/configurable-workflows/assets/goal-limit.png)

真实实现：`rv-5-review.png` 与 `rv-5-limit.png`（已在上文内嵌）。

## 执行证据与负控

每项命令均先运行负控，环境错误、无测试、找不到浏览器或 CLI 用法错误不计负控通过。`rv-N-negative-control.txt` 保存红灯，`rv-N-command.txt` 保存真实正向，`rv-N-independent.txt` 保存 HEAD、实现摘要和独立 JSON 回读。

- **rv-1**：负控错误要求 revision 不变，因新旧摘要不同而失败；正向真实 PATCH、真实 Codex 和新旧 CLI 回读通过。
- **rv-2**：负控错误要求原生可保存，因按钮持续禁用而失败；正向单次保存无 goal。
- **rv-3**：负控在 100ms 回执前窗口要求 pause 已生效而失败；正向 pause/resume/cancel 均 applied，取消返回和 Escape 零请求。
- **rv-4**：负控错误要求 A 草稿被 B 覆盖而失败；正向 409、草稿保留和 fresh GET 通过。
- **rv-5**：负控错误要求出现重跑按钮而失败；正向 `needs_reconciliation`、`max_turns` 和剩余 0 轮通过。

复现命令：`uv run python tasks/evidence/P1-FEAT-20261221-180531-workflow-goal-console/scripts/run_rv.py rv1`（其余依次替换为 rv2/rv3/rv4/rv5）。

## 最终验证结果

- `kc evidence check --evidence tasks/evidence/P1-FEAT-20261221-180531-workflow-goal-console`：**17/17 PASS**，其中五项真实产品场景和十二项附件兼容检查均通过，逐项耗时均低于 300 秒门禁上限。
- `just lint --repo`：**PASS**，覆盖 full lint、jscpd、pylint duplicate-code、架构/规范检查、核心测试与严格 MkDocs。
- 清单解析与缓存兼容：`uv run pytest -q --no-testmon tests/test_agent_runner_validation.py`：**159 passed**。当前 Issue 已消歧为五项，但活跃 runner 仍使用本轮缓存的 17 项正文；manifest 现包含五个产品行为块和十二个附件兼容块。按缓存原始正文重建后，发布端 `validate_evidence_manifest` 得到 **checklist=17、manifest=17**。6–17 每项真实核对附件路径、普通文件类型、字节数和 SHA-256，先以缺失文件产生 FileNotFoundError 负控；这些块不冒充额外产品验收。
- 最终证据身份：HEAD `179b7b47a029e156278606b35d3c48b4adaf847b` 加未提交门控修复；五份 independent 与独立重算的 `implementation_diff_sha256` 均为 `c7e3939ee5410ac0a14ed3b4beac9c190dddb652ea5ce1d55c396e8a55c6f6c9`。
- 分叉暂停回归：新增真实 SQLite 用例先在 HEAD `179b7b47` 因父节点未经 resume 被领取而失败；修复后覆盖 fork 的 requested、unknown、applied、rejected 四种状态，仅 applied fork 允许显式 resume。独立验证同款五文件命令 `uv run pytest -q --no-testmon tests/test_workflow_control.py tests/test_workflow_goal_console_api.py tests/test_workflow_bounded_loop.py tests/test_workflow_execution.py tests/test_workflow_cli_recovery.py`：**120 passed**；`just test`：**99 passed**。
- `pnpm --dir frontend-public run typecheck`：**PASS**；E2E spec ESLint：**PASS**。
- PRD 结构检查：`python3 /Users/zata/.kimi-code/skills/prd/scripts/check_prd_structure.py tasks/archive/P1-FEAT-20261221-180531-workflow-goal-console.md`：**PRD structure OK**。
- 人审 HTML QC：首卡可见、翻页、结果 Markdown 生成，**pageerror=0**。
- 原型 Hub → 原型 → Hub、六类交互、键盘 Escape、390px 窄屏：**PASS**。

## 边界与剩余风险

- rv-1、rv-3 使用真实 Codex 0.180.0，只验证编排、状态和回执，不评价模型生成质量。
- rv-5 仅在外部进程边界使用 Codex 0.179.0 exec 确定性夹具；文件基线、完成判断、用量、状态机和持久化均为真实实现，不声称验证真实断连率。
- Playwright 对 rv-3 的真实控制请求仅延迟 500ms，未修改响应或状态。
- 每个场景使用独立临时 Git 仓库、`KEDACODE_CONFIG`、SQLite 和端口；未访问真实业务数据或生产系统。
- `just test` 可通过增量选择，但本交付另有非零用例数的 `--no-testmon` 定向测试与全部 RV 实跑，未以缓存空跑充当验证。

## 2026-12-27 重新验证

通过真实 Console 和 Chromium 重跑 rv-1 至 rv-5，五个负控均拒绝，五个正向用例均通过，独立进程回读的实现版本为 edcd02c6。rv-3 的暂停、继续和取消均得到 applied。rv-4 冲突时仍保留第二位操作者的版本。rv-5 的外部执行器使用确定性夹具。12 份附件保留为参考资料，不计入五个验收场景。
