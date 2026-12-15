"""在冻结版本的主守护循环中回放普通发布的 CI 状态变化。"""

from __future__ import annotations

from contextlib import ExitStack
from dataclasses import replace
from pathlib import Path
from unittest.mock import Mock, patch

from backend.core.shared.models.agent_runner import (
    AppConfig,
    PullRequestContext,
    RepositoryRunContext,
    SupervisorActionResult,
)
from backend.core.use_cases import agent_daemon_loops as loops
from backend.core.use_cases import run_agent_daemon as daemon
from backend.core.use_cases.issue_workspace import resolve_issue_branch
from backend.engines.model_evaluation.local_github import ISSUE_NUMBER, LocalEvaluationGitHub

from .common import git


class _WaitingIssue(LocalEvaluationGitHub):
    """只给真实标签筛选和分支查询返回这个等待中的普通任务。"""

    def __init__(self, context: RepositoryRunContext) -> None:
        head = git(context.repo_path, "rev-parse", "HEAD").strip()
        base = "b" * 40
        super().__init__(
            title="Review", prompt="", ready_label=context.config.labels.supervising, base_sha=base
        )
        branch = resolve_issue_branch(context.repo_path, self.get_issue(ISSUE_NUMBER))
        self.pr = PullRequestContext(
            "https://github.com/example/repo/pull/1",
            branch,
            head,
            base,
            checks_state="PENDING",
            number=1,
            mergeable=True,
        )
        self.comment_issue(
            ISSUE_NUMBER,
            "<!-- kc:event version=1 phase=post_pr_supervisor cycle=1 "
            f"head={head} base={base} pr_branch={branch} action=wait_for_checks "
            "checks_state=PENDING mergeable=true issue_comments_count=1 pr_comments_count=0 -->",
        )

    def list_review_candidate_issues(self, labels, limit):
        """旧轮询入口按标签读取本地候选。"""
        issue = self.get_issue(ISSUE_NUMBER)
        return [issue] if limit and set(issue.labels).intersection(labels) else []

    def get_pull_request_context(self, branch, *, require_success=False):
        """只返回当前分支的最新检查状态。"""
        return self.pr if branch == self.pr.branch else None


def run_supervision(request, runner_factory) -> dict:
    """驱动两轮主循环，只替代外部状态、空队列和监督模型。

    Args:
        request: 与固定评测端交换观察值和下一轮输入的通道。
        runner_factory: 隔离任务仓的受控命令执行器工厂。

    Returns:
        监督调用与任务终态。
    """
    config = AppConfig()
    config = replace(
        config,
        autopilot=replace(config.autopilot, enabled=False),
        daemon=replace(config.daemon, presence_enabled=False),
    )
    context = RepositoryRunContext("replay", "Replay", Path.cwd(), config)
    client = _WaitingIssue(context)
    observed = []
    polls = Mock(return_value=0)

    def review(**kwargs):
        pr = kwargs["pr_context"]
        observed.append((polls.call_count, pr.checks_state))
        return approval

    def tick(_seconds):
        if polls.call_count == 2:
            raise KeyboardInterrupt
        if polls.call_count != 1:
            raise RuntimeError("未完成第一轮调度")
        reply = request("poll", labels=client.get_issue(ISSUE_NUMBER).labels)
        client.pr = replace(client.pr, checks_state=reply["state"])

    # 仅替换本模块的时钟，避免后台线程也推进题目。
    with ExitStack() as stack:
        clock = Mock(wraps=daemon.time)
        clock.sleep = tick
        stack.enter_context(patch.object(daemon, "time", clock))
        stack.enter_context(patch.object(daemon, "run_once", polls))
        stack.enter_context(
            patch.object(daemon, "process_resumable_workflows", return_value=frozenset())
        )
        stack.enter_context(patch.object(daemon, "process_prd_rework_issues", return_value=None))
        if hasattr(loops, "DaemonReviewStage"):
            # 已退役模块仅存在于历史受测包中。
            prefix = "backend.core.use_cases.review_once."
            approval = SupervisorActionResult(action="approve_for_human_review")
            stack.enter_context(patch(prefix + "run_post_pr_supervisor_cycle", review))
            stack.enter_context(
                patch(prefix + "create_or_reuse_worktree", return_value=context.repo_path)
            )
            stack.enter_context(patch(prefix + "resolve_supervisor_agent", return_value="codex"))
            options = {
                "review_stage": loops.DaemonReviewStage(
                    interval_seconds=0, max_issues=1, review_daemon_running=lambda _: False
                )
            }
        else:
            from backend.core.use_cases import agent_runner_supervisor as supervisor
            from backend.core.use_cases.pr_supervision_nodes import (
                DECISION_APPROVED,
                PrSupervisionDecision,
            )

            approval = PrSupervisionDecision(
                decision=DECISION_APPROVED,
                head_sha=client.pr.head_sha,
                pr_branch=client.pr.branch,
            )
            # 冻结包可能仍由旧监督循环调用模型，新版改由工作流能力调用。
            if hasattr(supervisor, "start_published_pr_supervision"):
                stack.enter_context(
                    patch(
                        "backend.engines.agent_runner.workflow_capability_supervision."
                        "evaluate_pr_supervision_once",
                        review,
                    )
                )
            else:
                stack.enter_context(
                    patch.object(supervisor, "evaluate_pr_supervision_once", review)
                )
            stack.enter_context(
                patch.object(
                    daemon.DaemonExecutionSlots, "submit", lambda self, number, callback: callback()
                )
            )
            options = {"merge_queue_stage": loops.DaemonMergeQueueStage(interval_seconds=0)}
            if hasattr(daemon, "SupervisorCiResume"):
                from backend.core.use_cases import agent_runner_worktree_probe as probe
                from backend.core.use_cases import supervisor_ci_resume as resume

                stack.enter_context(
                    patch.object(
                        probe, "_find_worktree_path_for_issue", return_value=context.repo_path
                    )
                )
                stack.enter_context(
                    patch.object(resume, "autopilot_hold_blocks", return_value=False)
                )
                stack.enter_context(
                    patch.object(resume, "get_current_branch", return_value=client.pr.branch)
                )
                stack.enter_context(
                    patch.object(resume, "get_head_sha", return_value=client.pr.head_sha)
                )
                stack.enter_context(patch.object(resume, "has_changes", return_value=False))
        try:
            daemon.run_agent_daemon(
                contexts=[context],
                interval=1,
                agent="auto",
                process_runner=runner_factory(client),
                github_client_factory=lambda _: client,
                **options,
            )
        except KeyboardInterrupt:
            if polls.call_count != 2:
                raise
    return {
        "polls": polls.call_count,
        "reviews": observed,
        "labels": client.get_issue(ISSUE_NUMBER).labels,
    }
