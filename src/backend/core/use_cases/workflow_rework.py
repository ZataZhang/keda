"""在已核对的 PR 分支上绑定返修、变基和证据交接节点。"""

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
    ReviewEventMarker,
)
from backend.core.use_cases.agent_runner_claim_arbitration import arbitrate_first_claim
from backend.core.use_cases.agent_runner_events import rework_request_key
from backend.core.use_cases.agent_runner_git import (
    get_current_branch,
)
from backend.core.use_cases.agent_runner_rework import build_missing_worktree_comment
from backend.core.use_cases.agent_runner_supervisor import start_published_pr_supervision
from backend.core.use_cases.agent_runner_validation import (
    publish_validation_evidence_best_effort,
)
from backend.core.use_cases.agent_runner_workflow import (
    transition_issue_workflow_state,
)
from backend.core.use_cases.agent_runner_worktree_branch import _ensure_worktree_branch
from backend.core.use_cases.agent_runner_worktree_probe import _find_worktree_path_for_issue
from backend.core.use_cases.backlog_ci_delivery import REBASE_ACTIONS
from backend.core.use_cases.pr_supervisor import (
    execute_rebase,
    execute_repair,
)
from backend.core.use_cases.pr_supervisor_findings import _load_previous_findings
from backend.core.use_cases.pr_supervisor_messages import build_rebase_repair_complete_comment
from backend.core.use_cases.run_agent_once import (
    choose_agent,
    get_head_sha,
    resolve_repair_agent,
)
from backend.core.use_cases.workflow_bound_steps import DeliveryTarget, run_bound_steps

_logger = logging.getLogger(__name__)


def run_rework_graph(
    *,
    issue: IssueSummary,
    repo_path: Path,
    config: AppConfig,
    agent: str,
    github_client: IGitHubClient,
    process_runner: IProcessRunner,
    marker: ReviewEventMarker,
    repo_id: str | None = None,
    supervisor_owned: bool = False,
    **kwargs: object,
) -> None:
    """处理带 rework 标记的 Issue。

    runner 恢复旧的 ``agent/running`` 返工时，生命周期仍走 runner 状态；Supervisor
    自己恢复或执行修复时，始终保持 ``agent/supervising``，并把后续复审留给下一轮。

    Args:
        issue: Issue 对象
        repo_path: 仓库根目录
        config: 应用配置
        agent: Agent 覆盖
        github_client: GitHub 客户端
        process_runner: 进程运行器
        marker: 事件标记（包含动作类型和分支信息）
        repo_id: 稳定仓库标识（Issue #278），透传给 rework 后的监督循环做
            人工接管闸门（``autopilot_hold``）检查。
        supervisor_owned: 是否由 post-PR supervisor 执行；为真时不进入 running，也不
            在当前 review pass 内再次启动 supervisor cycle。
    """
    pr_branch = marker.pr_branch
    if pr_branch is None:
        raise RuntimeError("Rework marker missing pr_branch")

    completed = False
    waiting_remote = False
    worktree_path = repo_path
    expected_head = ""
    action = ""
    supervisor_agent = ""
    verification_results = []

    def prepare() -> str:
        nonlocal worktree_path, expected_head, action, supervisor_agent
        if supervisor_owned:
            supervisor_agent = choose_agent(issue, config, agent)
            arbitrate_first_claim(
                issue_number=issue.number,
                github_client=github_client,
                config=config,
                selected_agent=supervisor_agent,
                target_label=config.labels.supervising,
            )

        # 定位 worktree；缺失时进入 blocked 并给出可操作的恢复说明。
        try:
            worktree_path = _find_worktree_path_for_issue(repo_path, issue, config, process_runner)
        except FileNotFoundError as exc:
            message = str(exc)
            prefix = "(path_command output): "
            suffix = ". path_command return_code="
            expected_path = message
            if prefix in message and suffix in message:
                expected_path = message.split(prefix, 1)[1].split(suffix, 1)[0]
            github_client.comment_issue(
                issue.number,
                build_missing_worktree_comment(
                    issue=issue,
                    pr_branch=pr_branch,
                    expected_path=expected_path,
                ),
            )
            transition_issue_workflow_state(
                github_client, issue.number, config, config.labels.blocked
            )
            return "closed"

        # worktree 可能因上一次 runner 在 rebase 中途中断而停在 detached HEAD；
        # 先治愈回目标分支再校验，避免对中断状态直接硬失败、把 Issue 打成 failed。
        _ensure_worktree_branch(worktree_path, pr_branch, issue, config, process_runner)

        current_branch = get_current_branch(worktree_path, process_runner)
        if current_branch != pr_branch:
            raise RuntimeError(f"Rework aborted: on branch {current_branch}, expected {pr_branch}")

        expected_head = marker.head_sha or get_head_sha(worktree_path, process_runner)
        action = marker.action or "repair_pr_branch"
        supervisor_agent = choose_agent(issue, config, agent)
        # rework 路径拿不到本次实现者，``repair_agent='executor'`` 会按 Issue 标签
        # 回落（解析器内部记录来源）；findings 取跨 cycle 落盘的未解决清单。
        return "passed"

    def repair() -> str:
        nonlocal verification_results, waiting_remote
        repair_agent = resolve_repair_agent(
            config.post_pr_supervisor.repair_agent,
            issue=issue,
            config=config,
            reviewing_agent=supervisor_agent,
        )

        # 执行修复或 rebase
        if action in REBASE_ACTIONS:
            from backend.core.use_cases.agent_runner_validation_publication import parse_pr_number

            original_number = parse_pr_number(github_client.find_open_pr_by_head(pr_branch) or "")
            if not original_number:
                raise RuntimeError("无法确认待变基的原 PR。")
            verification_results = execute_rebase(
                issue=issue,
                worktree_path=worktree_path,
                config=config,
                process_runner=process_runner,
                pr_branch=pr_branch,
                expected_head=expected_head,
                supervisor_agent=supervisor_agent,
                github_client=github_client,
            )
            rebase_sha = get_head_sha(worktree_path, process_runner)
            try:
                observed = github_client.get_pull_request_context(pr_branch, require_success=True)
            except (RuntimeError, OSError):
                observed = None
            if (
                not rebase_sha
                or rebase_sha == expected_head
                or (
                    observed
                    and (
                        observed.number != original_number
                        or observed.branch != pr_branch
                        or observed.head_sha not in {rebase_sha, expected_head}
                        or (observed.head_sha == rebase_sha and observed.mergeable is False)
                    )
                )
            ):
                transition_issue_workflow_state(
                    github_client, issue.number, config, config.labels.blocked
                )
                waiting_remote = True
                return "passed"
            if not observed or observed.head_sha != rebase_sha or observed.mergeable is None:
                if not config.post_pr_supervisor.enabled:
                    transition_issue_workflow_state(
                        github_client, issue.number, config, config.labels.blocked
                    )
                    waiting_remote = True
                    return "passed"
                from backend.core.use_cases.pr_supervisor_messages import (
                    build_supervisor_result_comment,
                )

                github_client.comment_issue(
                    issue.number,
                    build_supervisor_result_comment(
                        action="wait_for_mergeability",
                        pr_number=original_number,
                        supervisor=supervisor_agent,
                        summary="变基已推送，等待同一分支与提交的可合并性确认。",
                        findings_counts={},
                        verification_status="unknown",
                        head_sha=rebase_sha,
                        cycle=marker.cycle,
                    ),
                )
                transition_issue_workflow_state(
                    github_client, issue.number, config, config.labels.supervising
                )
                waiting_remote = True
                return "passed"
            github_client.comment_issue(
                issue.number,
                build_rebase_repair_complete_comment(
                    action=action,
                    head_sha=rebase_sha,
                    verification_passed=all(
                        result.return_code == 0 for result in verification_results
                    ),
                    rework_request_key=rework_request_key(marker),
                ),
            )
        else:
            verification_results = execute_repair(
                issue=issue,
                worktree_path=worktree_path,
                config=config,
                process_runner=process_runner,
                pr_branch=pr_branch,
                expected_head=expected_head,
                repair_agent=repair_agent,
                github_client=github_client,
                findings=_load_previous_findings(worktree_path, config, issue.number),
            )
            repair_sha = get_head_sha(worktree_path, process_runner)
            github_client.comment_issue(
                issue.number,
                build_rebase_repair_complete_comment(
                    action=action,
                    head_sha=repair_sha,
                    verification_passed=all(
                        result.return_code == 0 for result in verification_results
                    ),
                    rework_request_key=rework_request_key(marker),
                ),
            )

        # 修复提交已由 execute_repair 在确认推送后发布对应证据；变基不经过该共享修复路径。
        return "passed"

    def handoff() -> str:
        nonlocal worktree_path, completed
        if action in REBASE_ACTIONS:
            rework_pr_url = github_client.find_open_pr_by_head(pr_branch)
            if rework_pr_url is not None:
                publish_validation_evidence_best_effort(
                    issue=issue,
                    worktree_path=worktree_path,
                    config=config,
                    github_client=github_client,
                    process_runner=process_runner,
                    pr_url=rework_pr_url,
                    head_sha=get_head_sha(worktree_path, process_runner),
                )

        if waiting_remote:
            return "passed"
        # 标记为 supervising 并获取 PR 上下文
        transition_issue_workflow_state(
            github_client, issue.number, config, config.labels.supervising
        )

        # Review daemon 的这次调用已经是 supervisor 触发的 repair。让下一轮按 PR/head/check
        # 变化重新评审，避免在同一调用栈里重复启动 cycle 或把返工转交给 runner。
        completed = True
        return "passed"

    run_bound_steps(
        "rework",
        {"prepare": prepare, "repair": repair, "handoff": handoff},
        request=DeliveryTarget(issue, repo_path, repo_id, pr_branch),
    )
    if not completed:
        return
    if supervisor_owned:
        return

    # 修复后再次运行监督循环
    if config.post_pr_supervisor.enabled:
        pr_context = github_client.get_pull_request_context(pr_branch)
        if pr_context is None:
            _logger.warning(
                "Deferring post-rework supervisor for Issue #%d branch %s: "
                "complete PR context is unavailable.",
                issue.number,
                pr_branch,
            )
            return
        start_published_pr_supervision(
            issue=issue,
            worktree_path=worktree_path,
            config=config,
            github_client=github_client,
            process_runner=process_runner,
            pr_context=pr_context,
            supervisor_agent=supervisor_agent,
            repo_id=repo_id,
        )
    else:
        transition_issue_workflow_state(github_client, issue.number, config, config.labels.review)
