# Verification Plan · P1-FEAT-20261228-032712-cross-repository-stack

- 认领基线 HEAD：`4089050701b7d564c1fc58a18c7ee07d46894671`（含前置 #810 合入提交 `60373861d373228f4c0fe33f2afb4505867c5f6e`）。
- 对照判据：PRD §1 行为样例与 §7.6 rv-1 / rv-2 / rv-3（action / expected 原文未改），本次实现不改变 Part A 范围与人审勾选。

## 1. §8 来源版本、开工条件与交付顺序核验（Dependency Acceptance）

执行命令与实测输出：

```sh
git merge-base --is-ancestor 60373861d373228f4c0fe33f2afb4505867c5f6e HEAD  # exit 0
git show -s --format='%H %s' 60373861d373228f4c0fe33f2afb4505867c5f6e      # feat(backlog): enforce authorized cross-repository delivery gates (#810)
git rev-list --count HEAD..main                                             # 0
```

- 开工条件：PRD 顶部交付横幅已将「等待 P0 合入」更新为已通过 #810 合入当前祖先；§8 `Gate type: hard`、`Sequence: via-main` 的顺序要求（先等 P0 合入 main，再在其基线上实现）满足。
- 分支来源核对：当前任务分支基线包含 #810 合入提交（merge 祖先链 `60373861` → 当前 HEAD 的祖先可达），本分支后续合入发生在 `40890507 chore(board): carry issue #801 materials onto merged dependency base`，`git rev-list --count HEAD..main` 为 `0`（当前 main 无未吸收的新提交）。未在本次任务中执行 merge main、切换分支或推送。
- 交付顺序：本次按独立代码变更交付，不合并上游候选分支进下游 git 历史（FR-4 依赖合入的是 alpha 远端 main 的 merge commit，而非下游 git 分支 rebase）。

## 2. 可执行验证矩阵（负控优先、再正例，每次命令独立新场景）

| rv | 真实入口与命令 | 负控注入与预期变红 | 正例判据 | 证据文件 |
|---|---|---|---|---|
| rv-1 | `uv run --no-sync python tasks/evidence/P1-FEAT-20261228-032712-cross-repository-stack/scripts/run_rv_1.py`（内部启动真实 `kc daemon run --repo-id beta --interval 1 --no-autopilot --agent codex --concurrency 2` 与 `kc run`） | 移走任务 venv 内候选包与任务 npm 包，系统保留同名 G venv 与主检出旧包 G：候选消费 `verify.py` 与 `python -I` 导入必须非零退出，不得读到 G，`recheck_publication` 拒绝，下游 PR 数 0。 | 任务 24 四类消费者标识全 A、任务 26 全 B、Agent 调用时间窗重叠；全局 G 与主检出 G 不变，`.gitconfig`/`.npmrc` 字节不变，子进程无 GH_TOKEN；产品清理停自有服务并删运行目录，预置未提交文件保留。 | `rv-1-consumers.txt`、`rv-1-probe.json`、`rv-1.md` |
| rv-2 | `uv run --no-sync python tasks/evidence/P1-FEAT-20261228-032712-cross-repository-stack/scripts/run_rv_2.py`（多次独立 `kc run --repo-id beta --issue 24` 子进程 + 新进程 `recheck_publication`） | (a) 候选 A 阶段交付门禁必须拒绝；(b) head 从 A 推到 B 未重备时提交代理必须在 staging 前拒绝；(c) squash M 业务行为与候选不同时首次正式验证必须 `final_failed` 且不继承 B 绿灯。 | 旧 A 报告 `frozen` 归档、旧服务停止；正式报告 `mode=final,status=final_verified,checks_passed=true`、四类标识全 M、`merge_sha` 等于合入对象且 `created_at` 晚于候选与负控报告；随后推送分支并创建 Draft PR，新进程 recheck 放行。 | `rv-2-revalidation.txt`、`rv-2-probe.json`、`rv-2.md` |
| rv-3 | `uv run --no-sync python tasks/evidence/P1-FEAT-20261228-032712-cross-repository-stack/scripts/run_rv_3.py`（Agent SIGKILL 崩溃 + 取消上游后两次新进程 `kc run --repo-id beta --issue 25`） | 注入同名无关 `service.py` 进程并把旧租约 service pid/pgid 改为无关 pid；误杀进程、丢失未提交文件、再次启动 Agent 或交付放行任一发生即脚本非零退出。 | 负控与正例中无关进程始终存活、未提交文件逐字节不变、Agent 新调用为 0、租约/报告转 `cancelled` 且子进程环境清空、标签保持 `agent/waiting`、自有服务被清理、`recheck_publication` 始终拒绝。 | `rv-3-recovery.txt`、`rv-3-probe.json`、`rv-3.md` |

## 3. 替身边界与未覆盖面

- 真实执行：kc CLI / daemon 完整进程、生产 `GitHubCliClient` 与 `GitHubDeliveryReader` 解析、本地 git 裸远端 fetch/clone/checkout/merge-base 祖先核对、uv 离线构建/安装 venv、npm pack/install、真实 Python/Node/HTTP 消费探针、回环 HTTP 服务与 psutil 进程归属核验、提交代理与 `recheck_publication`/`push_changes`/`create_draft_pr` 门禁。
- 替身（PRD §7.6 明确允许）：`gh` 可执行文件替代托管 API 传输（读写场景内 JSON 状态并加锁记录每次调用到传输日志），编程 Agent 可执行文件替代模型调用（在 runner 子进程环境中真实消费四类候选并写下游文件/commit-request）。未声称验证真实 GitHub 账号或真实外部 LLM 行为。
- 平台边界：候选隔离进程组依赖 POSIX `killpg`/`setsid`，在 macOS 实测；Windows 原生按平台约束失败关闭等待，未在 Windows 实机运行。
- 安全隔离边界：进程组管理不构成沙箱。当前候选构建、服务、消费者和 Agent 没有宿主文件与网络隔离；macOS 可见 `sandbox-exec` 和 Docker 命令不代表本项目已将它们接入受限执行链。Linux/Windows 也没有已验证的 fail-closed 适配器。此项仍是 FR-2 验收阻塞。

## 4. 回归、文档与证据自检命令

- `CI=1 just test`：绕过 warm-pass 标记，运行最终代码树的 AST 增量档（6,055 项，记录结果于 evidence-report）。
- `uv run pytest tests/test_cross_repo_candidate.py ...`：新增 14 项隔离/生命周期/策略测试与受影响模块定向回归（累计 540 项定向测试通过）。
- `uv run mkdocs build --strict`：严格文档构建。
- `uv run python hooks/shared/check_architecture.py`：四层依赖方向检查。
- `uv run --no-sync kc evidence check --evidence tasks/evidence/P1-FEAT-20261228-032712-cross-repository-stack`：按交付门禁同源复跑全部 3 条 RV 命令与 stdout 断言。
- 使用 prd skill 自带 `scripts/check_prd_structure.py` 执行 PRD 结构检查（另以仓库 `hooks/shared/check_prd_acceptance_checklist.py` 核对清单与横幅一致性）。
