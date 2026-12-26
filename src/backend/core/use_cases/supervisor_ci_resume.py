"""接续普通发布路径中明确等候 CI 的监督轮次。"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from functools import partial

from backend.core.shared.models.agent_labels import is_human_controlled
from backend.core.shared.interfaces.agent_runner import IGitHubClient, IProcessRunner
from backend.core.shared.models.agent_runner import (
    RepositoryRunContext,
    ReviewEventMarker,
    PullRequestContext,
    IssueSummary,
)
from backend.core.use_cases.agent_runner_agent_selection import resolve_supervisor_agent
from backend.core.use_cases.agent_runner_events import needs_ci_recheck, parse_latest_event_marker
from backend.core.use_cases.agent_runner_git import get_current_branch, get_head_sha, has_changes
from backend.core.use_cases.agent_runner_issue_control import autopilot_hold_blocks
from backend.core.use_cases.agent_runner_supervisor import start_published_pr_supervision
from backend.core.use_cases.agent_runner_workflow import workflow_state_labels
from backend.core.use_cases.daemon_execution_slots import DaemonExecutionSlots
from backend.core.use_cases.issue_workspace import resolve_issue_branch
from backend.core.use_cases.lifecycle_agent_resolution import attach_prd_lifecycle_overrides

_logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class SupervisorCiResume:
    """单仓库的 CI 等待接续入口，沿用现有监督锁与执行槽。"""

    context: RepositoryRunContext
    github_client: IGitHubClient
    process_runner: IProcessRunner
    agent: str

    def _ready_pr(
        self, issue: IssueSummary, marker: ReviewEventMarker | None
    ) -> PullRequestContext | None:
        """接续变化的检查、成功后的单次复核或中断的复核交接。"""
        if (
            not marker
            or marker.phase != "post_pr_supervisor"
            or marker.action not in {"wait_for_checks", "ci_recheck_started", "ci_recheck_waiting"}
            or not marker.head_sha
        ):
            return None
        branch = resolve_issue_branch(self.context.repo_path, issue)
        pr = self.github_client.get_pull_request_context(branch, require_success=True)
        if (
            pr
            and pr.branch == branch
            and pr.head_sha == marker.head_sha
            and pr.checks_state in {"SUCCESS", "FAILURE"}
            and (
                pr.checks_state != marker.checks_state
                or needs_ci_recheck(marker, pr.head_sha, pr.checks_state)
                or marker.action in {"ci_recheck_started", "ci_recheck_waiting"}
            )
        ):
            return pr
        return None

    def schedule(
        self, slots: DaemonExecutionSlots, ceiling: int, workflow_issues: frozenset[int]
    ) -> None:
        """仅将有本地工作树且无其他执行者的等待任务提交到空闲槽。"""
        config = self.context.config
        if not config.post_pr_supervisor.enabled or len(slots.in_flight_issue_numbers()) >= ceiling:
            return
        candidates = self.github_client.list_issues_by_label(
            config.labels.supervising, 100, state="open"
        )
        for issue in candidates:
            busy = slots.in_flight_issue_numbers()
            if len(busy) >= ceiling:
                break
            if is_human_controlled(issue.labels) or issue.number in busy:
                continue
            try:
                from backend.core.use_cases.agent_runner_factory import create_workflow_run_store
                from backend.core.use_cases.issue_recovery import failed_supervision_step

                run = create_workflow_run_store().latest_issue_workflow(
                    self.context.repo_id, issue.number
                )
                if (
                    run
                    and run.workflow_id == "pr-supervision"
                    and (
                        run.state == "needs_reconciliation"
                        or (run.state == "failed" and issue.number not in workflow_issues)
                    )
                ):
                    if failed_supervision_step(run):
                        slots.submit(
                            issue.number,
                            partial(self._recover_interrupted, issue.number, run.run_id),
                        )
                    continue
                if issue.number in workflow_issues:
                    continue
                marker = parse_latest_event_marker(
                    self.github_client.list_issue_comments(issue.number, require_success=True)
                )
                if marker and self._ready_pr(issue, marker):
                    slots.submit(issue.number, partial(self._resume, issue.number, marker))
            except Exception:
                _logger.exception(
                    "Cannot check CI for Issue #%d; retrying next pass.", issue.number
                )

    def _recover_interrupted(self, number: int, run_id: str) -> int:
        """自动接续只允许预检时看见的那一轮监督，禁止降级到发布。"""
        from backend.core.use_cases.recover_publish import (
            PublishRecoveryRequest,
            recover_publish_issue,
        )

        try:
            result = recover_publish_issue(
                request=PublishRecoveryRequest(number, supervision_run_id=run_id),
                repo_path=self.context.repo_path,
                config=self.context.config,
                github_client=self.github_client,
                process_runner=self.process_runner,
                repo_id=self.context.repo_id,
            )
            _logger.info("Issue #%d 监督核对：%s", number, result.detail)
        except RuntimeError as exc:
            _logger.info("Issue #%d 暂未恢复监督：%s", number, exc)
            return 1
        return 0

    def _resume(self, number: int, marker: ReviewEventMarker) -> int:
        """锁内重新核实权限、事件、开放 PR 与本机工作树，禁止用旧结果批准新提交。"""
        from backend.core.use_cases.agent_runner_worktree_probe import _find_worktree_path_for_issue

        config = self.context.config
        client = self.github_client
        with client.issue_supervision_lock(number) as acquired:
            if not acquired or autopilot_hold_blocks(
                repo_id=self.context.repo_id, issue_number=number
            ):
                return 0
            issue = client.get_issue(number)
            if (
                is_human_controlled(issue.labels)
                or issue.state.lower() != "open"
                or set(issue.labels).intersection(workflow_state_labels(config))
                != {config.labels.supervising}
            ):
                return 0
            if (
                parse_latest_event_marker(client.list_issue_comments(number, require_success=True))
                != marker
            ):
                return 0
            pr = self._ready_pr(issue, marker)
            if pr is None:
                return 0
            path = _find_worktree_path_for_issue(
                self.context.repo_path, issue, config, self.process_runner
            )
            if (
                get_current_branch(path, self.process_runner) != pr.branch
                or get_head_sha(path, self.process_runner) != pr.head_sha
                or has_changes(path, self.process_runner)
            ):
                _logger.warning("Cannot resume Issue #%d: dirty or mismatched worktree.", number)
                return 0
            issue = attach_prd_lifecycle_overrides(issue, path, process_runner=self.process_runner)
            config = config.for_next_agent_stage()
            start_published_pr_supervision(
                issue=issue,
                worktree_path=path,
                config=config,
                github_client=client,
                process_runner=self.process_runner,
                pr_context=pr,
                supervisor_agent=resolve_supervisor_agent(issue, config, self.agent),
                repo_id=self.context.repo_id,
            )
        return 0
