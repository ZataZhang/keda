"""Agent Runner 事后监督循环（尚未节点化的旧发布路径）。

本模块包含 PR 发布后的监督逻辑，用于在 Draft PR 创建后检查代码质量、
请求修复、执行 rebase 等操作。

主要函数：
- `_run_supervisor_with_repair_loop`: 主监督循环入口

监督的「单次判定」与「单次修复」两个独立用例住在
:mod:`backend.core.use_cases.pr_supervision_nodes`；本模块只负责把两者
串成循环，供**尚未节点化**的旧发布路径使用。工作流路径的
``runner.post_pr_supervisor`` 节点只消费单次判定，修复由独立的
``runner.repair_pr`` 节点执行——是否修复由工作流连线决定，不再读取任何
全局开关或 Issue 策略标记。
"""

from __future__ import annotations

import logging
from pathlib import Path

from backend.core.shared.interfaces.agent_runner import (
    IGitHubClient,
    IProcessRunner,
)
from backend.core.shared.models.agent_runner import (
    AppConfig,
    IssueSummary,
    PullRequestContext,
)
from backend.core.use_cases.agent_runner_workflow import (
    transition_issue_workflow_state,
)
from backend.core.use_cases.pr_supervision_nodes import (
    DECISION_APPROVED,
    DECISION_BLOCKED,
    DECISION_FAILED,
    DECISION_WAIT_FOR_CHECKS,
    evaluate_pr_supervision_once,
    execute_pr_rework_once,
)

_logger = logging.getLogger(__name__)


def _run_supervisor_with_repair_loop(
    *,
    issue: IssueSummary,
    worktree_path: Path,
    config: AppConfig,
    github_client: IGitHubClient,
    process_runner: IProcessRunner,
    pr_context: PullRequestContext,
    supervisor_agent: str,
    executor_agent: str | None = None,
    repo_id: str | None = None,
) -> None:
    """运行 PR 事后监督修复循环。

    在 Draft PR 创建后运行，监督者（也是 AI Agent）检查 PR 内容，
    决定：
    - approve_for_human_review: 批准进入人工 review
    - request_human_input: 请求人工输入
    - repair_pr_branch: 执行代码修复
    - resolve_conflict: 解决冲突
    - rebase_pr_branch: 执行 rebase
    - mark_failed: 标记失败

    每轮循环由「单次判定」+「单次修复」两个用例组成（见
    :mod:`backend.core.use_cases.pr_supervision_nodes`）；修复轮数上限与同一
    ``head_sha`` 的幂等去重由单次修复用例兜底。

    Args:
        issue: Issue 对象
        worktree_path: worktree 目录
        config: 应用配置
        github_client: GitHub 客户端
        process_runner: 进程运行器
        pr_context: PR 上下文（URL、分支、SHA）
        supervisor_agent: 监督者 Agent
        executor_agent: 本次实现者；``None`` 表示本入口拿不到，
            ``repair_agent='executor'`` 时按 Issue 标签回落并记录来源
        repo_id: 注册表仓库 ID；``None`` 时闸门按 Issue 编号兜底查询，查不到证据
            一律按有闸门处理（FR-5 fail closed）。该 Issue 处于人工接管闸门
            （``autopilot_hold``）时**不启动**任何监督 Agent 审查或修复，直接返回——
            闸门只由同 head 的全新 verifier GREEN 清除。
    """
    max_repair = max(0, config.post_pr_supervisor.max_repair_attempts)
    current_pr_context = pr_context

    # 进入 supervisor 的 post-PR 路径后，修复/rebase 也始终属于 supervising 阶段。
    if config.labels.supervising not in issue.labels:
        transition_issue_workflow_state(
            github_client, issue.number, config, config.labels.supervising
        )

    # 循环：最多 max_repair + 1 次修复尝试
    for cycle in range(1, max_repair + 2):
        try:
            decision = evaluate_pr_supervision_once(
                issue=issue,
                worktree_path=worktree_path,
                config=config,
                github_client=github_client,
                process_runner=process_runner,
                pr_context=current_pr_context,
                supervisor_agent=supervisor_agent,
                builder_agent=executor_agent,
                repo_id=repo_id,
                cycle=cycle,
            )
        except Exception:
            raise

        if decision.decision == DECISION_APPROVED:
            transition_issue_workflow_state(
                github_client, issue.number, config, config.labels.review
            )
            return
        if decision.decision == DECISION_WAIT_FOR_CHECKS:
            # 判定已写入审计评论；Issue 留在 supervising，等检查结果变化后的下一轮。
            return
        if decision.decision == DECISION_BLOCKED:
            transition_issue_workflow_state(
                github_client, issue.number, config, config.labels.blocked
            )
            return
        if decision.decision == DECISION_FAILED:
            transition_issue_workflow_state(
                github_client, issue.number, config, config.labels.failed
            )
            return

        rework_outcome = execute_pr_rework_once(
            issue=issue,
            worktree_path=worktree_path,
            config=config,
            github_client=github_client,
            process_runner=process_runner,
            pr_context=current_pr_context,
            decision=decision,
            supervisor_agent=supervisor_agent,
            executor_agent=executor_agent,
        )
        if not rework_outcome.applied:
            transition_issue_workflow_state(
                github_client, issue.number, config, config.labels.blocked
            )
            return

        # 更新完整 PR 上下文后再继续循环，避免未知 mergeability 被批准。
        refreshed_pr_context = github_client.get_pull_request_context(current_pr_context.branch)
        if refreshed_pr_context is None:
            _logger.warning(
                "Deferring post-rework supervisor for Issue #%d branch %s: "
                "complete PR context is unavailable.",
                issue.number,
                current_pr_context.branch,
            )
            return
        current_pr_context = refreshed_pr_context

    # 循环耗尽仍未批准：标记为 blocked
    transition_issue_workflow_state(github_client, issue.number, config, config.labels.blocked)


__all__ = ["_run_supervisor_with_repair_loop"]
