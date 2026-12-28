# 验证计划

## 范围

通过 `kc recover` 真实 CLI 诊断持久化父子工作流，确认取证失败只显示为 `resume_evidence`，并核对检查通过记录、工作树内容及 HEAD 漂移时旧计划会失效。通过独立 SQLite 和真实本地 Git worktree 检验监督额度耗尽与分支新提交。真实远端认领、Issue 标签、PR 草稿与评论回执必须在隔离 GitHub 环境中验证；本次没有该环境，因此不执行远端写入。

## 已执行

- `uv run pytest tests/test_recovery_plan.py tests/test_delivery_continuation.py tests/test_recover_publish.py tests/test_cli_schema.py -q --no-testmon`：66 passed。
- `just test`：113 passed；测试与 lint 标记绑定到当前 worktree 内容。
- `just lint --reuse`：重复、架构、规范一致性和文件行数检查通过。
- `SKIP=check-test-flag just lint --full`：全仓 pre-commit lint 通过。
- `uv run mkdocs build --strict`：构建成功，输出仅包含仓库已有未纳入 nav 的 prototype 页面提示。
- `uv run python tasks/evidence/P0-FEAT-20261226-235503-issue-recovery-plan/scripts/rv1_recovery_cli_probe.py --item 1` 与 `--item 2`：从真实 `kc` CLI 读取隔离 SQLite 持久化记录，并使用临时 Git worktree 和独立 HOME。
- 取证样本诊断返回 `resume_evidence`；历史显示 `check=succeeded`、`prd=succeeded`、`evidence=failed`。
- 从检查节点记录移除 `worktree_digest` 后，旧计划以 exit 5 冲突拒绝，新诊断为 `reconcile`。
- 预览后增添未跟踪文件或新建 Git commit，再应用旧计划均以 exit 5 冲突拒绝；工作树复原后诊断回到 `resume_evidence`。
- 监督样本预置两次修复激活并在记录旧提交后创建新提交；CLI 显示 `used=2, limit=2, remaining=0`、新旧提交及 `request_human`。应用计划以 exit 4 拒绝，SQLite 仍为两条预置记录。
- `test_failed_evidence_dispatches_only_evidence_then_independent_verifier` 验证受控阶段边界下续跑只执行 evidence、commit、verifier、publish，保留已通过的 check。
- `uv run python tasks/evidence/P0-FEAT-20261226-235503-issue-recovery-plan/scripts/rv3_recovery_cli_probe.py`：预览 exit 10；接管方新提交后旧计划 exit 5；fresh process 为 `request_human`，execution=1、attempts=0。原始输出见 `rv-3-cli-takeover-evidence.txt`。
- `uv run pytest --no-testmon -q tests/test_recover_publish.py tests/test_delivery_continuation.py tests/test_recovery_plan.py tests/test_workflow_cli_recovery.py`：85 passed in 66.03s。
- 本轮 `uv run pytest --no-testmon -q tests/test_recovery_plan.py tests/test_delivery_continuation.py tests/test_agent_runner_cli.py::test_cli_parser_recover_missing_issue tests/test_cli_schema.py`：39 passed；首轮测试捕获到额度耗尽时 owner 仍是 runner，修复为 human 后复跑通过。
- 本轮 `uv run kc evidence check --evidence tasks/evidence/P0-FEAT-20261226-235503-issue-recovery-plan`：manifest 三项复跑 3/3 passed。

## 未完成

- 没有运行真实远端 `--apply-plan`，因此没有证明 Issue 连续确认两次只派发一次、原草稿状态被保留或新的独立验证在远端完成。
- 预览后他人接管的版本漂移已在真实 CLI + 隔离 SQLite/Git worktree 下验证；没有在隔离远端测试评论写入成功但回执丢失的竞态或权限分支；没有触碰真实 GitHub。
- recovery plan 的 owner 现按动作输出 runner/human/none；`recover --all-failed --dry-run` parser 回归通过。安全批量 apply 仍未实现三元组选项文件、逐项锁内复查和可认证安全步骤，因此保留权限拒绝。
- rv-1 与 rv-2 的真实 CLI 原始输出分别为 `rv-1-cli-recovery-probe.json` 和 `rv-2-budget-cli-probe.json`。rv-3 单测不穿过 `kc recover` CLI 或隔离远端。

rv-1/2 的本地 fail-closed 反例已采集，rv-3 的接管版本漂移负向控制已执行，但评论丢回执控制未执行，完整 §7.6 验收仍未完成。所有 PRD 验收框保持未勾选，状态继续为验证阻塞；最终独立验证须重新运行完整入口并保留新进程回读。按 PRD §7.6，rv-3 允许在临时 PATH 中提供有状态的 gh 进程替身，无需独立 forge 服务。先补齐 FR-4 选项文件解析与逐项锁内复查，再通过真实批量入口验证接管和回执丢失。

## Recovery attempt 6 · 当前复核

- 重跑真实 CLI 探针：rv-1 检查证明移除、工作树内容漂移及 commit 漂移均使旧计划返回 5；rv-2 观察预算 2/2、剩余 0，apply 返回 4 且 repair 记录数仍为 2；rv-3 预览返回 10，接管提交后旧计划返回 5，fresh process 读回 `request_human`、executions=1、attempts=0。
- `uv run kc evidence check --evidence tasks/evidence/P0-FEAT-20261226-235503-issue-recovery-plan`：3/3 passed。
- `just test` 因既有有效标记跳过，本轮不记为测试通过。`just test-core`：277 passed in 30.59s。
- `uv run kc schema --json` 成功；该输出体积较大，仅确认命令返回成功，不作为行为验收证据。
- 未知/未完成条件：没有隔离 forge 端点及其可路由真实 CLI `gh` 的配置，评论丢回执与权限拒绝不可安全验证；现有恢复步骤没有可认证的安全批量契约，因此 `safe` 仍为 false，批量 apply 继续拒绝。需要 runner 提供隔离 forge 配置，并实现有可验证无源码修改、无付费调用、无交付副作用边界的步骤契约后才能继续这两项。

## Recovery attempt 7 · 当前复核

- 重放 `uv run kc evidence check --evidence tasks/evidence/P0-FEAT-20261226-235503-issue-recovery-plan`，3/3 passed。三条命令分别运行真实 CLI 计划探针、预算与版本探针、接管漂移探针；这只证明声明的局部断言通过，不代表三个 PRD 行为完整验收。
- 直接运行 `just test-core`，277 passed in 21.76s；终端输出保存于 `rv-1-core-test-run.md`，并加入 item 1 的 manifest 命令。随后 `just test` 命中现有有效标记并跳过，不作为本轮测试通过证据。
- 本轮没有独立 forge、真实远端监督服务或可录制的端到端主流程。评论丢回执/权限拒绝、rv-1 双次远端接续及草稿回读、主演示、安全批量步骤契约和独立 verifier 继续阻塞。Acceptance Checklist 保持未勾选。

## Recovery attempt 8 · 当前复核

- 重新执行 rv-1 stale-plan 真实 CLI 探针：首轮输出表明检查证明移除、工作树改动与提交漂移均使旧计划返回 5；后续一次重复采集长时间无输出，被中止，不算新通过证据。已有通过输出仍保留在 `rv-1-cli-recovery-probe.json`。
- 在临时 HOME 与独立 `GH_CONFIG_DIR` 下执行 `gh auth status`，退出 1，输出确认该隔离客户端未登录；见 `rv-1-apply-plan-blocker.txt`。本轮没有隔离 forge 路由，故未触发远端 apply，也未使用共享 GitHub 凭据。
- `uv run kc evidence check --evidence tasks/evidence/P0-FEAT-20261226-235503-issue-recovery-plan` 实际重放 manifest：item 1 86.2s、item 2 14.3s、item 3 9.3s，3/3 passed。item 1 中 `just test-core` 277 passed；此门禁证明 manifest 命令和局部断言可复跑，不代表完整验收项全部成立。
- 加入真实批量拒绝回读后，再次实际重放 manifest：item 1 81.3s、item 2 12.4s、item 3 19.6s，3/3 passed。item 3 现在会复跑接管负控和 safe-only 批量 exit 4 断言。
- `just test` 命中有效标记并跳过测试，不计通过。`uv run mkdocs build --strict` 成功；输出仍有仓库既有的未纳入 nav 原型页与 `ai-pr.md` 到 `agent-runner.md` 的失效锚点提示。
- 真实执行 `kc recover --repo-id keda --all-failed --safe-only --apply-plan issue-784-batch-selection.json --json`，返回 permission_denied/exit 4，stdout/stderr 合并回读见 `rv-3-batch-apply-boundary.txt`。这证明当前拒绝边界，不能证明选项文件接收、逐项复查或安全步骤接续已实现。
- 未完成的产品行为：安全批量选择文件、步骤级安全契约、逐项持锁复查及回执仍不存在；当前批量 apply 明确权限拒绝。未录制主呈演示，未运行完整 `just test` 或独立 verifier。所有验收项继续保持未勾选。

## Recovery attempt 10 · 当前工作树复核

- 裸 `uv run pytest -q tests/test_recovery_plan.py tests/test_delivery_continuation.py tests/test_agent_runner_cli.py` 被项目默认 testmon 选择为 `189 deselected`，没有执行测试。明确关闭 testmon 后，`uv run pytest -q --no-testmon tests/test_recovery_plan.py tests/test_delivery_continuation.py tests/test_agent_runner_cli.py` 实际运行并通过 189 项，原始输出为 `rv-1-recovery-tests.txt`。
- 更新结构化 manifest item 1，将隔离 rv-1 CLI 探针和 `--no-testmon` 目标测试纳入同一可复现命令，并加 stdout 断言要求出现 ` passed`、禁止出现 `deselected`。`uv run kc evidence check --evidence tasks/evidence/P0-FEAT-20261226-235503-issue-recovery-plan` 实际重放三项并报告 3/3 passed（item 1 51.9s，item 2 19.3s，item 3 62.2s）。
- `just test` 因有效标记跳过测试，不能作为完整测试通过证据。`uv run mkdocs build --strict` 成功，但仍有仓库已有未纳入导航的原型页和失效锚点提示；`git diff --check` 通过。
- GitHub Issue #784 的只读查询显示 issue 仍 open，带 `agent/running` 与 `status/backlog`；没有修改 GitHub 状态。
- 尚无可由真实 CLI `gh` 子进程访问的隔离 forge。rv-1 双次 apply-plan/草稿与验证回读、rv-2 实际监督调用、rv-3 评论丢回执和权限分支仍未验证。保留所有验收框未勾选，不把局部负控或 fail-closed 拒绝升格为完整行为验收。

## Recovery attempt 11 · 最终 manifest 与增量门禁

- 修订 rv-3 manifest 命令，只复跑接管后旧计划拒绝探针；移除与该 oracle 无关的批量拒绝命令。三项分项证据分别记录在 `rv-1-manifest-replay.md`、`rv-2-manifest-replay.md`、`rv-3-manifest-replay.md`。
- 修改 manifest 后再次运行 `uv run kc evidence check --evidence tasks/evidence/P0-FEAT-20261226-235503-issue-recovery-plan`：item 1 70.6s、item 2 20.6s、item 3 11.6s，3/3 passed。
- `CI=1 just test`：full lint passed；实际 AST 增量测试 5,512 passed，用时 601.16s。常规 `just test` 命中有效标记并跳过，不计为测试证据。
- `uv run mkdocs build --strict` 成功；输出保留既有 prototype 页面 nav 提示及 `ai-pr.md` 到 `agent-runner.md` 的失效锚点提示。`git diff --check` 通过。
- rv-1 双次远端 apply-plan 与原草稿回读、rv-2 完整监督入口、rv-3 隔离 forge 评论保存后丢回执/权限分支、FR-4 安全批量契约和独立 verifier 仍未完成；没有对真实 GitHub 发写请求，所有 PRD 验收项保持未勾选。

## Recovery attempt 13 · 本轮复核

- 当前运行 `uv run kc evidence check --evidence tasks/evidence/P0-FEAT-20261226-235503-issue-recovery-plan`：3/3 passed，item 1/2/3 分别 35.4s、18.9s、10.2s；逐项输出范围见对应 `rv-*-manifest-replay.md`。
- 复核 `run_recover_command`：批量 apply 仍在生成预览计划后直接权限拒绝。选项文件解析、步骤级安全契约、逐项锁内复查和逐项回执都未实现；因此 FR-4 仍是产品缺口，不能归因于缺少真实 GitHub 账号。
- GitHub 只读回读：Issue #784 仍 open，包含 `agent/running` 标签。隔离 HOME 的 `gh auth status` 既有失败记录只证明该客户端未登录；状态化 `gh` 进程替身覆盖目标评论路径仍未验证，条件状态为 unknown。
- 没有运行完整 §7.6、主演示或独立 verifier；所有 Acceptance Checklist 项继续未勾选。
