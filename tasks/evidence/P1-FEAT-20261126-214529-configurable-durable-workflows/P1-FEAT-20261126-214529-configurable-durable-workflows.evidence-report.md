# 最终验收证据 · 2026-12-01

独立复核的产品提交为 `827947e9`，Git tree 为 `5a97b41ed398e671a895002ea45c8bbb50ab8ff2`。维护者分别确认了主演示和恢复记录。[四步演示](demo.webm) · [浏览器原始录屏](final/browser-resume.webm)

| 行为 | 观察结果 |
|---|---|
| rv-1 | 真实 CLI 创建安全评审节点，页面读到持久版本及实际模型。运行期间从真实设置 API 切换模型，下一阶段读取新值，历史尝试保留旧值。[页面运行](final/rv1-browser.txt) · [阶段刷新](final/stage-refresh.txt) · [旧 CLI 负控](validation-20261201/rv1-baseline.txt) |
| rv-2 | 监控在等待时保存 PR、游标和期限。新进程沿用相同 run 与 activation，页面在完成后还显示后续节点。[页面运行](final/rv2-browser.txt) · [真实 Playwright 测试](final/playwright.txt) · [游标负控](validation-20261201/controls.txt) |
| rv-3 | 两个独立 CLI 恢复同一次未知写入，最终一次创建、一个 PR；强行盲写产生两个 PR，同一唯一性断言拒绝该结果。[正向日志](final/rv3-negative.txt) · [负控日志](final/rv3-duplicate.txt) |
| 讨论与内容 | 讨论保留原 Issue，生成澄清问题，人工切换标签后回填 PRD 并创建唯一 Draft PR，最后移除 running 与 rework 标签。[最终实跑](final/discussion.txt) |
| 问答及交付 | 独立 `kc ask` 和工作流 planner 调用相同安全规划入口；前置审核及 PR 后监督均启用。[planner](final/planner.txt) · [审核与监督](final/delivery.txt) |
| 独立验证 | 验证失败后经修复转绿，发布一次并设置验证标签；持续失败用尽两次修复预算；另一进程接管后交由人工处理。[修复并发布](final/verifier-red-green.txt) · [持续红色](final/verifier-red-red.txt) · [人工接管](final/verifier-takeover.txt) |
| SQLite | 旧库三条历史记录保留，重复初始化没有虚构节点，备份可还原完整等待快照。降级前须暂停调度并备份 SQLite。[实跑记录](final/sqlite.txt) |

全量回归在提交 `4a39990d` 上通过 5,814 项，3 项跳过。之后的 claim 标签修复在最终产品提交上通过真实 CLI 返工场景与 `just test`。架构、规范一致性和严格文档构建通过。[架构](final/architecture.txt) · [规范](final/guidelines.txt) · [测试摘要](final/tests.txt)

## 页面与原型对照

| 同一监控场景，浅色主题 | 原型（component preview） | 实现（real user flow） |
|---|---|---|
| 等待，1440 × 1000 | [原型](final/prototype-waiting-desktop.png) | [真实面板](rv-2-waiting.png) |
| 完成，1440 × 1000 | [原型](final/prototype-resumed-desktop.png) | [真实面板](rv-2-resumed.png) |
| 等待，390 × 844 | [原型](final/prototype-waiting-mobile.png) | [真实页面](final/rv-2-waiting-mobile.png) |
| 完成，390 × 844 | [原型](final/prototype-resumed-mobile.png) | [真实页面](final/rv-2-resumed-mobile.png) |

桌面实现图裁取真实运行面板，窄屏图保留整个视口。原型用表格展示节点，实际页用可展开记录显示真实游标和期限。外部模型、GitHub 和 CI 为隔离 fixture。verifier 接管从另一进程调用生产用例；该项证据覆盖服务端和进程终止。

## 以下为历史执行记录

## 人审导航 / Human Review Navigation

**状态：验证阻塞。** 已取得后台真实入口和部分真实页面证据，完整模板兼容、主演示录屏及独立复核仍待完成。

早期恢复没有取得真实页面截图。此前 Chromium 在启动时被 macOS 拒绝，未渲染、检查或截取页面；headless WebKit 也在启动时 Abort trap。Recovery attempt 2 和本次两次重试均启动了真实 backend 与 public frontend，但 Playwright / `just e2e` 在页面断言前以退出码 101 结束；本次还用 `PWDEBUG=console` headed 模式重试，结果相同。CUA 浏览器宿主不可用，Edge 与 Safari 应用访问被拒。没有页面断言或截图。下图只记录设计意图，不能作为运行证据。

以上为早期恢复记录。当前页面证据和覆盖边界见文末。

Recovery attempt 5 的最新真实入口结果已补录：隔离 HOME 的一次尝试启动了 backend 与 frontend，但 `just e2e` 在页面断言前退出 101；随后尝试失败在服务就绪前，因 Next 检测到端口 3513 上已有 PID 13860。`lsof` 确认该监听仍在，受限 shell 对 `kill -0 13860` 收到 `operation not permitted`。Firefox `about:blank` 启动探针 SIGABRT，未生成页面图像。参见 `rv-1-page-blocker.txt` 与 `rv-1-browser-access-blocked.txt`。不把这些失败计作 UI 证据。

此前的静态入口探针记录生命周期路由与 API 返回 HTTP 200；这只证明入口可达，不构成页面观察或视觉验证。

2026-11-30 closeout 重试：隔离启动 worktree backend，并从与五个受影响前端文件逐字节一致的源码副本启动 `next dev --webpack`，健康检查和生命周期路由都返回 HTTP 200。真实 rv-1 harness 随后启动本地服务，但 Firefox 在页面断言前无法启动；单独 Chromium 截图尝试也在页面加载前因 `MachPortRendezvousServer` 权限错误退出。CUA 浏览器宿主不可用，自动审批拒绝 Edge / Safari 控制。没有页面观察、截图或录屏。完整命令和结果见 `rv-1-closeout-browser-attempt.txt`。

清理时，临时前端已退出；后端 PID 28585 仍在 `127.0.0.1:59320` 监听。`just down backend` 与 SIGTERM 均未获进程信号权限，详情见同一记录。重用该端口前需在有权限的终端停止它。

![目标原型：可配置工作流概览（design intent，仅原型）](../../../docs/prototypes/configurable-workflows/assets/overview.png)

原型文件：`docs/prototypes/configurable-workflows/assets/overview.png`。从仓库根目录运行 `open "docs/prototypes/configurable-workflows/assets/overview.png"` 查看。当前没有对应的生产页面截图，不能将原型与实现配对或据此确认 UI 验收。

| 人要看的结果 | 目前可打开的材料 | 预期值与状态 |
|---|---|---|
| rv-1：真实 CLI 定义和安全评审节点在生产设置页可见，且运行轨迹对应实际调用 | `open "tasks/evidence/P1-FEAT-20261126-214529-configurable-durable-workflows/rv-1-definition-cli.txt"`；最新页面阻塞记录：`open "tasks/evidence/P1-FEAT-20261126-214529-configurable-durable-workflows/rv-1-page-blocker.txt"`；本次浏览器启动记录：`open "tasks/evidence/P1-FEAT-20261126-214529-configurable-durable-workflows/rv-1-closeout-browser-attempt.txt"` | CLI 定义切片有 `workflow_id`、revision 和新进程读取结果；页面与 API 的 HTTP 200 仅证明入口可达。rv-1 Playwright 和 Chromium 均在页面断言或加载前退出，CUA 未获准操作浏览器；没有页面检查、Agent 实际调用、覆盖清单、`rv-1-overview.png` 或 `rv-1-run.png`。此项未通过。 |
| rv-2：监控等待在调度进程重启后沿用相同任务、游标和预算 | `open "tasks/evidence/P1-FEAT-20261126-214529-configurable-durable-workflows/rv-2-blocked.txt"` | 真实等待与重启场景未运行；同一任务、游标、预算和后续节点尚无观察值。此项未通过。 |

在允许启动浏览器的桌面终端中，可重跑真实页面 harness：`node tasks/evidence/P1-FEAT-20261126-214529-configurable-durable-workflows/scripts/rv1_real_page.mjs`。当前工作树没有生产页面截图可打开；不要把此命令或原型图当作截图证据。

当前已知的本机清理命令是 `kill -TERM 13860`（终端进程管理权限被限制时需在正常桌面终端运行），随后在工作树根目录重跑上述 harness。即使端口冲突解决，仍需确认浏览器能实际启动并生成页面截图。

rv-3 由 verifier 审阅，不作为人读呈递项：其双进程、远端对象数及固定 revision 的真实场景未运行，见 `rv-3-blocked.txt`。PR：尚未创建（发布由 runner 处理）。CI：尚无本次 PR 运行。

主演示应按 §9.1 单独录制 3–6 步并在画面叠加字幕；本轮浏览器未启动，未生成截图或视频，也没有创建 `primary_demo` manifest 字段。请勿把 Playwright 回归录制或原型当作主演示。

## Evidence by oracle

### rv-1 — CLI definitions and production page

- `rv-1-negative-control.txt`：修复前真实 `kc workflow create` 因不存在子命令退出 2。
- `rv-1-definition-cli.txt`：修复后真实 CLI 复制模板、添加安全评审节点、更新连接、校验并由新进程重新读取定义。
- `rv-1-page-blocker.txt` 和 `rv-1-e2e-retry.txt`：记录 Chromium 的 Mach 服务权限拒绝、WebKit 启动 Abort trap、重试命令在无 HTTP 响应的前端端口上被中止，以及本轮普通 / headed harness 在启动真实本地栈后以退出码 101 结束；都没有页面断言或截图。
- `rv-1-closeout-browser-attempt.txt`：记录本次真实 backend / 当前 frontend 源码路由返回 HTTP 200，但 rv-1 Firefox harness 和 direct Chromium screenshot 均在页面断言 / 加载前被进程权限阻断；没有截图。
- Recovery attempt 5: the isolated-HOME harness reported the real services ready once, then Playwright exited 101 before page assertions. A subsequent run stopped before readiness because a Next dev server already occupied port 3513; process inspection identified PID 13860, but shell process signaling was denied. Firefox launch probe ended with SIGABRT. Neither run captured a screenshot.
- `rv-1-browser-access-blocked.txt`：记录 Recovery attempt 2 的 CUA 浏览器宿主不可用和 Edge 访问拒绝；没有页面状态或截图。
- 结论：只证明 CLI 定义切片；没有证明真实运行消费、旧能力全覆盖、页面读取或兼容矩阵。恢复尝试 5 的一次运行启动真实 backend 与 frontend 后仍在页面断言前退出，后续运行又被现存 Next 进程阻断；均不能作为 UI 通过或视觉证据。

### rv-2 — monitor wait and daemon restart

- `rv-2-blocked.txt`：真实 CLI、checkpoint 持久化、停止与重启 daemon 的场景和负控均未运行。
- 结论：无绿色证据；当前 open。

### rv-3 — unknown PR outcome and concurrent recovery

- `rv-3-blocked.txt`：两个独立恢复进程、外部服务提交后丢响应和错误对账负控均未运行。
- 结论：无绿色证据；当前 open。

## Verification summary

- `just lint --reuse`、Recovery attempt 2 的 `UV_CACHE_DIR=.venv/uv-cache just lint --full`、`just test`（13 passed）、`tests/test_workflow_execution.py` 定向回归（13 passed）、PRD 列明的旧生命周期／发布回归（272 passed）、前端 typecheck 和严格 MkDocs build 均通过。修复浏览器宿主测试对真实用户 home 的写入依赖后，Recovery attempt 2 的 `UV_CACHE_DIR=.venv/uv-cache just test all` 以退出码 0 完成（5,788 passed、3 skipped）。命令与结果见 `P1-FEAT-20261126-214529-configurable-durable-workflows.verification-plan.md`。
- 当前 `agent.lifecycle` 执行器仍以通用 prompt 执行多个角色，没有证明保留 verifier、closeout、post-PR supervisor、deliberation 等专用旧路径语义。
- #457 硬前置 PRD 已归档代码，但自己的验收状态仍为 `⏸️ 验证阻塞`。
- 没有独立 verifier verdict。以上执行方记录不构成 `PASS`。
- `UV_CACHE_DIR=.venv/uv-cache uv run python hooks/shared/check_prd_acceptance_checklist.py tasks/archive/P1-FEAT-20261126-214529-configurable-durable-workflows.md` — passed under the explicit validation-blocked path; this checks the archive checklist/banner contract, not the missing UI evidence.

## Closeout retry

- `PLAYWRIGHT_TEST_RESULTS_DIR=tasks/evidence/P1-FEAT-20261126-214529-configurable-durable-workflows/runs/rv1-production-page UV_CACHE_DIR=/private/tmp/keda-issue458-uv-cache node tasks/evidence/P1-FEAT-20261126-214529-configurable-durable-workflows/scripts/rv1_real_page.mjs` — 真实 backend 和 public frontend 启动；`just e2e` 在页面断言前退出 101，没有截图。
- `PWDEBUG=console PLAYWRIGHT_TEST_RESULTS_DIR=tasks/evidence/P1-FEAT-20261126-214529-configurable-durable-workflows/runs/rv1-production-page-headed UV_CACHE_DIR=/private/tmp/keda-issue458-uv-cache node tasks/evidence/P1-FEAT-20261126-214529-configurable-durable-workflows/scripts/rv1_real_page.mjs` — headed 模式重试；真实服务启动，Playwright 仍在页面断言前退出 101，没有截图。完整诊断见 `rv-1-page-blocker.txt`。
- 当前前端源码静态构建 + 真实 backend 静态入口 — `/app/repositories/lifecycle/`、`/api/v1/agent-runner/workflow-capabilities`、`/api/v1/agent-runner/lifecycle-settings?scope=global` 均返回 HTTP 200；CUA 的 Microsoft Edge 控制请求被自动审批拒绝，未进行页面交互或截图。详细状态见 `rv-1-page-blocker.txt`。
- `PLAYWRIGHT_BROWSERS_PATH=/Users/zata/Library/Caches/ms-playwright ./tests/playwright-e2e/node_modules/.bin/playwright screenshot --browser chromium --viewport-size=1440,1200 --full-page --wait-for-selector='[data-testid="lifecycle-settings-page"]' --timeout=30000 http://127.0.0.1:59321/app/repositories/lifecycle/ tasks/evidence/P1-FEAT-20261126-214529-configurable-durable-workflows/rv-1-overview.png` — 真实路由服务返回 HTTP 200；Chromium 在页面加载前因 `MachPortRendezvousServer` 权限错误退出，没有生成截图。详见 `rv-1-closeout-browser-attempt.txt`。
- `uv run python hooks/shared/check_prd_acceptance_checklist.py tasks/archive/P1-FEAT-20261126-214529-configurable-durable-workflows.md` — passed after marking the independent verifier and conditional PR publication as runner-owned `[~]` gates; the blocked banner still matches the open executor-owned items. This is a PRD checklist check, not UI evidence.


## 本地 CI 修复与 CLI 定义复跑

- 两个 Windows 作业在检出同一份 rv-1 错误上下文时失败。将该历史记录移到证据目录的短路径，保留原始内容。见 [rv-1 错误上下文](rv-1-no-auth-error-context.md)。
- PRD 发布定向测试使用真实的仓库上下文类型补齐仓库身份。PRD 发布与工作流执行定向测试共通过 26 项。
- 在独立临时仓库通过真实 `kc workflow create` 复制 delivery 模板。用 `kc workflow node add` 添加 `security-review` 节点，修订从 `81df0b84` 变为 `162c5972`。独立 `kc workflow show` 进程读回同一修订、节点角色和指令。验证覆盖 CLI 定义的保存和重新读取。运行轨迹、真实页面及其截图仍待验证。
- 本地 `just test` 通过，共 5,791 项通过、3 项跳过。Windows 检出仍需远端验证。


## 持久工作流接续复跑

- 启动前走定向 Issue 准入和依赖检查。90 项定向回归覆盖闭单、阻塞、活跃认领以及恢复启动时的一次性预设。
- 真实 daemon 之前未调用工作流接续调度。用同一 TLS forge 验证时，进程重启后监控节点持续等待直到探针超时。接入调度后，真实 daemon 在节点到期时使用原 PR、激活与截止时间收尾，两个显式 CLI 进程也读到了同一游标。原始输出见 [修复前](rv-2-backend-before-fix.txt) 和 [修复后](rv-2-backend-restart.txt)。105 项后台和队列定向回归通过。
- 在隔离的真实 Git、SQLite 和 TLS forge 中，远端 PR 创建后终止原 kc 进程，再保存新定义并同时启动两个恢复进程。一个进程以冲突退出，另一个复用原 PR，原运行保留冻结版本。服务端最终只收到一次创建、保存一个 PR，Agent 未重跑。远端查询保持失败时，运行和发布节点均维持待核对；恢复查询后才继续。77 项发布相关定向回归通过。见 [恢复探针](rv-3-backend-recovery.txt)。
- 以上是后台真实入口证据。浏览器呈现见下文，完整模板兼容、rv-3 盲目重发负控以及独立 verifier 仍需补齐。真实场景签核保持未完成。


### rv-2 页面呈现

- 验证层级为真实用户流程。Chrome 浅色，视口 1440 × 1000。进入 Console 的生命周期设置页，粘贴真实 CLI 返回的运行 ID，通过生产 API 读取同一 SQLite 运行。
- 隔离 TLS forge 控制外部 GitHub 检查状态，真实 CLI、daemon、后端、页面和路由共同执行。页面等待及接续后显示同一目标、游标、截止时间和节点激活，接续后新增一次成功尝试。
- [等待截图](rv-2-waiting.png) · [恢复截图](rv-2-resumed.png)


### rv-1 安全评审节点切片

- 验证层级为真实用户流程。Chrome 浅色，视口 1440 × 1000。通过真实 CLI 复制模板、添加安全评审节点并运行；Chrome 在生命周期设置页读取该定义、打开节点详情，并用真实运行 ID 读取执行记录。
- GitHub 传输由本地 TLS forge 提供，外部 Agent CLI 使用只读测试进程。真实执行器收到 `--model fixture-security-model --effort high`，返回评审通过。页面读到同一 revision，并显示实际模型、预设、推理档和角色。HTTP 请求中未出现重复的 `/api/api/` 前缀。
- [定义截图](rv-1-overview.png) · [运行截图](rv-1-run.png) · [页面断言](rv-1-browser-assertions.txt) · [rv-2 页面断言](rv-2-browser-assertions.txt)
- 该切片覆盖新增节点定义与真实执行轨迹。默认九角色及专用交付路径还没有完整证据。


## 2026-12-01 集中验证

运行前生产源码为 `62a921d4`，提交 tree 为
`cdf378408818179708a6339fa8ad9cc4be721730`。本轮改动限验证探针及报告。

- rv-1 的原 CLI 基线以退出码 2 拒绝 `workflow create`。修复分支的真实
  Console 重新读取了 CLI 创建的安全评审节点和执行参数。
- rv-2 同一真实运行 `b82a9391-a641-4404-94da-0c6d4776a8a2` 经 daemon
  重启后激活后继节点，Chrome 从原页面读取同一运行和两项完成结果。保留
  1440 × 1000 的约 42 秒 [demo.webm](demo.webm) 和
  [等待](validation-20261201/rv-2-waiting.png)、
  [接续后](validation-20261201/rv-2-resumed.png) 截图。SQLite 拒绝写检查点
  时，真实 CLI 返回非零并且未报告已可靠等待、未激活后继节点。
- rv-3 的正常路径由两个恢复者竞争，服务端仅一次创建、一个 PR。测试侧
  绕开账本后恰好新增一个 PR，同一唯一性断言以退出码 1 拒绝该对照。
- 默认讨论模板在真实 CLI 返回退出码 2。默认交付模板仍缺少要求的专用
  verifier、review、supervisor 路径及 CI 等待。独立 verifier 给出 REJECT，
  完整签核保持开放。原始验证文件保存在本地证据目录。
- `just test all` 通过，5,809 项通过、3 项跳过。严格文档构建通过。
