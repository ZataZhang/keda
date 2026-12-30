# Agent 自主返工 · 候选树证据

基线 `0928afe75d58f3afa511d5088314325d5c503656`，候选清单摘要 `e1aec6f73a3191304845ad982f91ce7a3d3af2673fedd93f8e5f038056bd2c2d`。取基线外 src、tests、docs 和 mkdocs.yml 的已修改与新增文件，按相对路径排序后对路径及各文件 SHA-256 的 JSON 取 SHA-256。共 35 个文件。排除 PRD 与报告自身。修订提交前重采。CLI 调用使用该工作树的可编辑安装和独立临时 HOME，外部 Agent 与 GitHub 为替身。旧版本运行使用基线导出的 src。

| 证据 | 核查结论 |
|---|---|
| [rv-1 首次自修](rv-1.md) | FR-1/3/4。4 个现场。真实编辑回读、最终 Git 版本、原检查和独立复核一致。普通检查失败交回原执行者，假成功与冲突被拦截。 |
| [rv-2 自定义流程与兼容](rv-2.md) | FR-1/2。11 个现场。独立进程按 run-show 持久状态而非退出码核对，冻结动作、原执行者、次数和文件匹配。含旧版代码保存的运行。 |
| [rv-3 停止与恢复](rv-3.md) | FR-3/4/5。9 个现场。审核日志、异常、越权、无额度和人工接管未触发越权派发。成功委派为正对照。末次写入回执丢失后停在对账状态。 |
| [人审核对](human-review-checklist.md) | §9 的唯一人工项留空，依次呈递停止与自修记录。 |

**实现对照**　共享 RepairPolicy 的纯数据约束位于工作流模型，repair_decision.py 实施共同的解析、菜单、授权及有界连线校验。内置图由 PrdRepair 交接单轮决定，自定义图通过本次判断的 execution_id 绑定返工，均不读独立 verifier 修复节点的身份。沿用 #859 缺口历史，未引入新的仓库依赖。两处非主判断只接受原检查凭据。内置默认无委派，显式本机名单覆盖才开放。指南示例、导航和随包说明已更新。

**验证**　`just test` 含完整 lint，初次 299 项通过，修订后 90 项通过。专项含 Goal 关闭增量筛选后 277 项通过。覆盖会话 ID、模型、授权撤回、非零退出、Codex JSONL 工具混入、超时策略与旧图 SQLite 四阶段中断接续。命令如下。

```bash
uv run pytest -o addopts='' tests/test_workflow_goal.py tests/test_workflow_owned_delivery.py tests/test_workflow_execution.py tests/test_delivery_continuation.py tests/test_agent_recovery_diagnosis.py tests/test_agent_runner_closeout.py tests/test_delivery_diagnosis.py tests/test_workflow_agent_policy.py -q
kc evidence check --evidence tasks/evidence/P1-FEAT-20261230-112630-agent-repair-decisions --worktree . --json
```

证据命令用新进程重查原现场，3/3 通过。原始记录和重查脚本按仓库规则仅存本机，临时目录清理后需重新生成。真实供应商会话、生产 GitHub、跨机器恢复、真实成本和 Windows 未验。演示只覆盖授权与路由，不代表模型能自主修好 #798。模拟发布仅用于走过既有门禁，不证明云端发布成功。

首次提交将三个高行数入口的非空行收敛到 955、1000、999。首次提交前再次执行上述验证并重采 24 个现场，另以 `uv run pytest -o addopts='' tests/test_workflow_cli_recovery.py -q -k 'standalone or agent_node_policy_isolation or cli_failure_branch or cli_detach_resume'` 补测独立流程、策略隔离、分支与接续，18 项通过。Chrome 实测人审页首项可见，两个证据锚点可用，0 条页面异常。

首次独立复核完成后，执行者核对最终 `just lint --reuse` 日志，jscpd、Pylint 重复检查、架构、规范一致性和文件行数全部通过。沿用 WORKFLOW-001、WORKFLOW-002 和 RECOVERY-012，无新增通用检查项。
