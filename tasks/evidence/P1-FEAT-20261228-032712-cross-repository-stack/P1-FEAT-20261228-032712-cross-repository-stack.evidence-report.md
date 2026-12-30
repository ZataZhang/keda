# Evidence Report · P1-FEAT-20261228-032712-cross-repository-stack

## 人审导航 / Human Review Navigation

本包按 PRD §9.1 呈递两项 `reviewer: human` 对照；`rv-3` 为 `reviewer: verifier` 项，默认不占用首页对照（对照页内已折叠）。验证层级均为**真实入口 e2e**，托管 `gh` 传输与编程 Agent 使用隔离替身，未写入真实 GitHub 账号。

主演示录屏（3 步，每步画面停留约 4.5 秒，总时长 13.75 秒；含中文字幕与托管/Agent 替身标注，验证层级：真实 kc/Git/消费者 + 隔离传输与 Agent 替身）：

<video controls src="demo-cross-repo-stack.mp4"></video>

- 录屏打开命令：`open "tasks/evidence/P1-FEAT-20261228-032712-cross-repository-stack/demo-cross-repo-stack.mp4"`（本地证据文件，gitignore 排除）
- 人审对照页：`tasks/evidence/P1-FEAT-20261228-032712-cross-repository-stack/human-review-checklist.html`（已用真实浏览器打开验证：两张人审卡可见、rv-3 折叠、链接齐全）
  - 打开命令：`open "tasks/evidence/P1-FEAT-20261228-032712-cross-repository-stack/human-review-checklist.html"`

| 要观察的结果（PRD §9.1 原文） | 证据与快速自查 | 实测关键值（已在复跑中交叉核对） |
|---|---|---|
| 每个消费者读到自己的候选，系统版本、另一任务和用户配置都不受影响。 | 打开 `rv-1.md` 或对照页第 1 项；`open "tasks/evidence/P1-FEAT-20261228-032712-cross-repository-stack/rv-1.md"`；快速自查：第 1 项，核对四种消费者实际路径与标识 | 任务 24 Python/npm/CLI/HTTP 服务标识全为 **A** 且路径位于任务 24 `run_dir`；任务 26 全为 **B** 且位于不同 `run_dir`，Agent 并发时间窗重叠为 True；全局 G venv 为 **G**、主检出旧 npm 包仍为 G；`.gitconfig` 与 `.npmrc` 字节未变；构建、服务和验证辅助子进程不含 `GH_TOKEN`。候选 Agent 本身仍继承 runner 环境，宿主文件/网络隔离未证明。 |
| 旧成绩失效，候选阶段无法合并；正式来源重验通过后才恢复交付资格。 | 打开 `rv-2.md` 或对照页第 2 项；`open "tasks/evidence/P1-FEAT-20261228-032712-cross-repository-stack/rv-2.md"`；快速自查：第 2 项，核对候选变更、正式版本与验证时间 | 候选 A 与 B 阶段新进程 `recheck_publication` 均拒绝、下游 PR 数 0、无推送分支；A→B 漂移后旧 A 报告产生 `status=frozen` 归档且旧服务停止；未重备直接提交在 `git add` 前被拦、未提交文件保留；行为改变的 M 首次正式验证 `final_failed`（实际读 M）且不交付；对齐后正式 M `final_verified`、`merge_sha` 与候选 B head 不同、`created_at` 更晚，随后推送分支并创建 Draft PR，新进程 recheck 放行。 |

补充人读文件：[rv-1.md](rv-1.md)、[rv-2.md](rv-2.md)、[rv-3.md](rv-3.md)（原始 `.txt`/`.json` 与录屏留在本地证据目录，由 runner 证据机制发布；Markdown 随代码提交）。已核对无静态 `.png` 文件落在本证据目录（截图过程稿在 gitignored 的 `.agent-runner/` 下），因此无坏图链接。

## 1. 最终树与代码变更摘要

- 代码基线 HEAD：`4089050701b7d564c1fc58a18c7ee07d46894671`（未自行提交，提交与推送由 runner 按协议执行；提交前已复跑 `kc evidence check`、`just test` 与 `mkdocs build --strict`）。
- 新增领域与策略：`src/backend/core/shared/models/cross_repo_candidate.py`、`core/use_cases/cross_repo_candidate_policy.py`、`cross_repo_candidate_store.py`。
- 构建与生命周期编排：`cross_repo_candidate_build.py`、`cross_repo_candidate_git.py`、`cross_repo_candidate_prepare.py`、`cross_repo_candidate_gates.py`，门面 `cross_repo_candidate_runtime.py`。
- 基础设施适配：`src/backend/infrastructure/candidate_service.py`（回环动态端口、监听归属与 pid/pgid/create_time/argv 核对后停止）、`github_delivery.py` GraphQL 字段扩展。
- 门禁与入口接线：`agent_runner_dependencies.py`（跨仓 Stack 开发门禁、单候选形状、本地其他依赖照常关闭检查）、`delivery_dependency_edit.py`、`create_issue_from_prd.py`（放开受控单候选跨仓 stack 创建）、`upstream_delivery.py`（`read_upstream_candidate`、`candidate_graph_is_acyclic`、`recheck_publication` 正式来源门禁）、`agent_runner_worktree_create.py`（跨仓 Stack 不 fork 上游分支、不链接主检出 `node_modules`，调用候选准备）、`agent_runner_git.py`（验证强制使用候选/正式环境及白名单无凭据环境）、`agent_runner_commit.py`（staging 前核对、禁直发跳过验证、提交后绑定 HEAD/tree）、`run_agent_once.py`（Agent 子进程环境覆盖）、`agent_runner_publish.py`（`push_changes`/`create_draft_pr` 底层出口统一门禁）、`agent_runner_publication.py`、`agent_runner_issue_handlers.py`、`agent_runner_merge_queue.py`（rebase 前复核与 rebase 后刷新绑定）、`agent_runner_orchestration_queue_pass.py` 与 `agent_runner_orchestration_runtime.py`（候选暂停归 `agent/waiting`、定向失败任务恢复重核依赖并收敛、执行中依赖失效转 waiting）、`commit_workflow_nodes.py` 与 `agent_review.py`（候选暂停透传不触发 Fix Agent 误循环）。
- 新增测试：`tests/test_cross_repo_candidate.py`（14 项，含真实离线 wheel/npm/回环服务/CLI 构建与消费、负控不回落 G、漂移提交门、租约篡改与同名无关进程、正式 squash M 行为变化负控、最终 diff 锁文件/候选路径负控）。
- 文档与 skill：`docs/guides/agent-runner.md`（新增「跨仓候选试用」小节、配置、四类契约、停用与隐私/平台边界，修正旧「跨仓不能 stack」描述）、`docs/guides/cross-repository-development.md`、`--sequence` CLI 帮助、随包 `kedacode-operator/references/create-issue.md`。

## 2. 架构核对（Architecture Acceptance，对照 §7.2）

- 实际调用链：PRD §7.6 真实入口 → `agent_runner_orchestration_queue_pass` / `can_claim_cross_repository_issue`（`evaluate_dependencies`）→ `create_or_reuse_worktree`（fork 下游自身 base，`prepare_cross_repo_stack_environment`）→ `cross_repo_candidate_prepare` / `cross_repo_candidate_build` → `CandidateServiceManager` / `SubprocessRunner`（`IProcessRunner`）→ 提交代理 `commit_requested_changes`（staging 前 `ensure_cross_repo_candidate_commit_ready` + 候选/正式环境 `run_verification`）→ 发布与合并队列 `recheck_publication` → `push_changes` / `create_draft_pr` 底层统一门禁。
- 复用边界：复用 P0 `delivery-sources.toml` 与 `delivery_sources`/`delivery_snapshot` 端口、`_source` 授权匹配（提取公开 `authorized_source_for` 共用，未复制授权规则）、`_node_error`/`_issue_dependencies` 抽取复用、既有 `process_start_time`（psutil 进程创建时刻）、`workflow_command` 白名单环境、既有提交代理/验证命令/依赖等待标记与去重评论。未新增数据库表、未新增常驻共享服务、未改 FastAPI 路由、No frontend impact。
- 兼容行为：单仓 `stack` 分支解析/ fork 上游分支逻辑在 `not declaration.references` 条件下保持原样；跨仓 `via-main` 与 `accepted` 仍走 `verified_delivery_graph`；非跨仓任务的 `run_verification` 仍用原 `bash -lc` 且无额外 kwargs（相关替身断言全绿）；`push_changes`/`create_draft_pr` 非跨仓 stack 直接返回不增加远程调用。
- 已改 CLI 表面仅 `--sequence` 帮助文本语义澄清（无新增子命令/旗标/退出码），已同步随包 operator 参考。

## 3. §7.6 真实入口证据结果摘要（最后一次代码变更后由 `kc evidence check` 重放产生）

### rv-1（R3，reviewer: human）

- 负控：任务候选环境缺包 + 系统存在同名 G 时，候选 `verify.py` 与候选 venv `python -I` 导入均非零退出，未读取 G；新进程 `recheck_publication` 拒绝，下游 PR 数 0。负控文件 `rv-1-consumers.txt` 上半段与 `rv-1-probe.json` 的 `negative_control`。
- 正例：真实 `kc daemon run --repo-id beta`（`--concurrency 2`）同时承载任务 24（上游 issue 17 / PR 51）与任务 26（上游 issue 18 / PR 52）。两类任务 Agent 调用时间窗重叠 `overlap=True`；四类消费者在新进程中加载路径分别属于各自 `run_dir`、标识分别为 A 与 B；全局 G venv 与主检出 G 包不变，`.gitconfig` 与 `.npmrc` 字节未变；候选阶段 `downstream_pr_count=0`、无推送分支；`cleanup_candidate_owned_environment` 停掉 2 个自有服务并移除运行目录后 `load_candidate_env_overrides` 为空且预置未提交文件内容不变。原始证据见 `rv-1-consumers.txt`、`rv-1-probe.json`。
- 性能/接管事实记录（不外推规模收益）：报告内 `elapsed_ms` 实测记录在 `rv-1-consumers.txt`，构建参数全部离线（`external_requests` 记为 0，托管读取经替身传输计数未冒充外部真实请求测量），全流程人工接管次数 0（自动夹具）。未做不同候选并发规模压测，因此不推断规模收益。
- 安全边界：`rv-1.md` 记录本次证据的限度。当前候选构建/探针只净化环境变量，服务与 Agent 都是普通本机子进程；没有宿主文件拒绝、外网拒绝或 Agent 主进程凭据隔离负控，因此该真实入口的版本隔离正例不能证明 FR-2 沙箱要求。

### rv-2（R2，reviewer: human）

- 候选阶段（A 与 B）：`recheck_publication` 拒绝，下游 PR 数 0，`beta-remote.git` 无任务分支推送。
- 漂移负控：A→B 远端 head 已变、本地报告未重备时，真实提交代理返回 `CandidateStackPausedError`，暂存区改动为空、`wip-uncommitted-drift.txt` 与 commit-request 均原样保留；新进程 `recheck_publication` 仍拒绝。
- 漂移正例：重跑 `kc run` 后旧 A 报告出现 `status="frozen"` 归档，租约代数递增且 `lease_id` 更新，旧自有服务 PID 不再存活，四类消费者读到 B。
- 合入负控：squash M 业务行为改为 `merge-behavior-changed` 后，首次正式验证实际构建并加载 M（consumer_proofs 标识全为 M），`status=final_failed`、`checks_passed=false`、`child_env` 为空，`recheck_publication` 拒绝，未继承 B 绿灯。
- 交付恢复正例：下游对齐正式 M 期望后再次 `kc run` 退出码 0，报告 `mode=final,status=final_verified,checks_passed=true`、`merge_sha` 等于合入提交且不同于候选 B head、`created_at` 晚于候选与负控报告；分支已推送到 beta 裸远端、创建 Draft PR，新进程独立 `recheck_publication` 打印 `RECHECK_PUBLICATION_OK`。数据见 `rv-2-probe.json`、`rv-2-revalidation.txt`。

### rv-3（R2，reviewer: verifier）

- 崩溃现场：Agent 在候选环境被 SIGKILL 后 `kc run` 非零退出，候选自有回环服务仍存活，未提交文件 `uncommitted-crash-work.txt` 存在。注：runner 既有 WIP 检查点机制会在恢复预算耗尽后尝试本地提交；本次在 `push_changes` 与 `create_draft_pr` 底层出口挂门禁后，远端分支推送和 Draft PR 创建均被拒绝（实测下游 PR 数 0，未提交文件磁盘内容保持不变）。
- 负控（同名无关 `service.py` 进程 + 旧租约写入指向无关进程的 pid/pgid）：两次真实 `kc run` 后无关进程仍存活、未提交文件逐字节不变、Agent 调用增量为 0、标签含 `agent/waiting`、`recheck_publication` 抛异常拒绝（门禁变红），下游 PR 数 0。
- 正例：恢复自有租约后从新进程 `kc run`，自有服务进程被停止，租约 `cancelled`、报告 `cancelled` 且子进程环境为空，同名无关进程仍存活，未提交文件不变，二次恢复仍不启动 Agent 且保持暂停交付。数据见 `rv-3-probe.json`。

## 4. 测试与构建回执

- `just test`：默认入口命中与当前 HEAD/测试树匹配的既有通过标记并跳过；为避免复用旧结果，执行 `CI=1 just test` 强制本地 AST 增量档，lint 全绿，284 个关联测试文件收集 6,055 项，全部通过（15:39）。
- 专项回归：`tests/test_cross_repo_candidate.py` 14 项通过；与依赖、orchestration、merge queue、publish、commit、worktree、review、issue update、skill 相关定向测试累计 540+ 项通过。
- `uv run mkdocs build --strict`：通过（严格模式构建成功；仅报告仓库既有 prototypes 未加入 nav 的提示）。
- `uv run python hooks/shared/check_architecture.py`：通过（四层方向无违规）。
- `kc evidence check --evidence tasks/evidence/P1-FEAT-20261228-032712-cross-repository-stack`：最终代码树上 3/3 passed，三项 `stdout_assertions` 全过，单项耗时 29.1–57.0 秒，低于 300 秒门禁上限。该结果只覆盖 manifest 声明的 RV 判据，不消除上述沙箱缺口。
- 完整 AST 增量档首次运行暴露 17 项失败；修正生命周期心跳回调注入及迁移后测试替身的绑定位置后，17 项定向复跑通过，随后完整 `CI=1 just test` 6,055 项通过。

## 5. Checks 核对记录（按共享 Checks 索引格式）

- `RECOVERY-004 · PASS | 跨仓候选中断与取消恢复（真实 kc run 崩溃/恢复子进程） | 恢复前核对租约与进程身份，仅清自有服务、保留本地未提交文件；替换租约或 PID 归属不符时不发信号；候选阶段不推送远端分支 | rv-3-recovery.txt、run_rv_3.py（负控与正例） | 未模拟多台机器并发争抢同一远端 claim CAS，沿用既有 arbitrate_first_claim 测试`
- `RECOVERY-013 · PASS | 跨仓依赖等待与编辑授权隔离 | 依赖编辑的跨仓队列就绪沿用原 `cross_repo` 保守语义；`can_claim_cross_repository_issue` 在认领评论前实时重评 `evaluate_dependencies` 并核对声明未变；仅依赖满足不授予合并权限（发布仍需正式来源复验） | tests/test_cross_repository_gate.py、tests/test_issue_dependency_update.py、rv-2 候选阶段交付拒绝 | 无`
- `CONFIG-001 · N/A | delivery-sources.toml 只读加载 | 候选实现只读取机器管理员维护的授权 TOML，不提供写回路径，不在 Issue 正文推断绑定 | upstream_delivery.py / github_delivery.py | 无`

无无检查对照实测（按索引要求留空，不宣称增益）。
