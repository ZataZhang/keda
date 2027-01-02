"""发布工作流（``publication``）的显式节点类，消除嵌套闭包与进程内状态共享。

每个节点方法通过 ``record_delivery_outputs`` 与 ``read_latest_node_outputs``
在 SQLite 工作流存储中读写跨节点交接状态（``pushed_sha``、``pr_url``、
``branch``、``verdict_*``、``publication_status`` 与恢复预算），不再依赖
外层函数的 ``nonlocal`` 变量。
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, replace
from pathlib import Path

from backend.core.shared.interfaces.agent_runner import (
    IContentGenerator,
    IGitHubClient,
    IProcessRunner,
)
from backend.core.shared.models.agent_runner import (
    AppConfig,
    AttemptResult,
    CommandResult,
    IssueSummary,
)
from backend.core.shared.models.publish_stage import PublishStage
from backend.core.use_cases.agent_runner_publication_comments import (
    build_implementation_complete_comment,
)
from backend.core.use_cases.agent_runner_direct_pr_label import (
    DirectPrLabelPublicationRequest,
    DirectPrPublicationCandidate,
)
from backend.core.use_cases.agent_runner_final_verification import FinalVerificationRequest
from backend.core.use_cases.agent_runner_git import get_head_sha
from backend.core.use_cases.agent_runner_verdict import (
    ValidationVerdict,
    VerifierRedVerdictError,
)
from backend.core.use_cases.delivery_node_record import record_delivery_outputs
from backend.core.use_cases.loop_memory import record_active_loop_memory_fact
from backend.core.use_cases.verifier_led_repair import VerifierRepairCoordinator
from backend.core.use_cases.agent_runner_agent_selection import resolve_reviewer_agent
from backend.core.use_cases.workflow_bound_steps import (
    DeliveryOperation,
    active_workflow_run_id,
    deserialize_verdict_outputs,
    read_latest_commit_verdict,
    read_latest_node_outputs,
    resolve_delivery_recovery_budget,
    serialize_verdict_outputs,
)


@dataclass(frozen=True)
class PublicationNodeCallbacks:
    """发布阶段各外部动作回调，保持调用点可测性与既有 monkeypatch 兼容。"""

    push_changes: Callable[[object], None]
    make_push_callback: Callable[[object], Callable[[], None]]
    build_push_request: Callable[..., object]
    build_review_request: Callable[..., object]
    build_verified_pr: Callable[..., object]
    run_review_stage: Callable[[object], None]
    verify_and_create_pr: Callable[[object], object | None]
    publish_verified_pr: Callable[[object], bool]
    consume_direct_pr_label: Callable[[DirectPrLabelPublicationRequest], None]


@dataclass(frozen=True)
class PublicationNodeContext:
    """发布工作流各节点共享的不可变输入上下文。"""

    issue: IssueSummary
    worktree_path: Path
    config: AppConfig
    selected_agent: str
    github_client: IGitHubClient
    process_runner: IProcessRunner
    expected_branch: str
    after_sha: str
    verification_results: list[CommandResult]
    attempt_results: list[AttemptResult]
    initial_verdict: ValidationVerdict | None
    content_generator: IContentGenerator | None
    publish_stage: PublishStage
    direct_pr_label: str | None
    repo_id: str | None
    recovered: bool
    callbacks: PublicationNodeCallbacks
    verified_sha: str | None = None

    @property
    def workflow_repository_id(self) -> str:
        """返回工作流存储中归属本仓库的稳定标识。"""
        return self.repo_id or self.worktree_path.name


class PublicationWorkflowNodes:
    """``publication`` 冻结图的显式节点处理器，跨节点状态均落工作流存储。"""

    def __init__(self, context: PublicationNodeContext) -> None:
        """初始化发布节点处理器与判红修复协调器。"""
        self.context = context
        resolved_verdict = context.initial_verdict
        if resolved_verdict is None:
            persisted = read_latest_commit_verdict(
                repository_id=context.workflow_repository_id,
                issue_number=context.issue.number,
            )
            if isinstance(persisted, ValidationVerdict):
                resolved_verdict = persisted
        self.base_verification_request = FinalVerificationRequest(
            issue=context.issue,
            github_client=context.github_client,
            worktree_path=context.worktree_path,
            config=context.config,
            process_runner=context.process_runner,
            selected_agent=context.selected_agent,
            verified_sha=(
                context.verified_sha
                if context.verified_sha is not None or context.recovered
                else context.after_sha
            ),
            verifier_verdict=resolved_verdict,
            publish_stage=context.publish_stage,
            repo_id=context.repo_id,
        )
        self.repair_coordinator = VerifierRepairCoordinator.for_final_verification(
            self.base_verification_request,
            expected_branch=context.expected_branch,
        )
        self.published_branch: str | None = None
        self.published_ok: bool = False

    def _build_push_callback(self) -> Callable[[], None]:
        push_request = self.context.callbacks.build_push_request(
            issue=self.context.issue,
            worktree_path=self.context.worktree_path,
            config=self.context.config,
            github_client=self.context.github_client,
            process_runner=self.context.process_runner,
            expected_branch=self.context.expected_branch,
        )
        return self.context.callbacks.make_push_callback(push_request)

    def _latest_pushed_sha(self) -> str | None:
        repair_outputs = read_latest_node_outputs("repair")
        if isinstance(repair_outputs.get("pushed_sha"), str):
            return str(repair_outputs["pushed_sha"])
        review_outputs = read_latest_node_outputs("review")
        if isinstance(review_outputs.get("reviewed_head_sha"), str):
            return str(review_outputs["reviewed_head_sha"])
        push_outputs = read_latest_node_outputs("push")
        if isinstance(push_outputs.get("pushed_sha"), str):
            return str(push_outputs["pushed_sha"])
        return None

    def stage_inputs(self, _node_id: str) -> dict[str, object]:
        """为每个节点提供从工作流存储实时汇总的预算与档位输入快照。"""
        budget = resolve_delivery_recovery_budget(
            repository_id=self.context.workflow_repository_id,
            issue_number=self.context.issue.number,
            default_max_attempts=max(0, self.context.config.runner.max_recovery_attempts),
        )
        ctx = self.context
        return {
            **(
                {
                    "reviewer": resolve_reviewer_agent(
                        ctx.issue, ctx.config.for_next_agent_stage(), ctx.selected_agent
                    )
                }
                if _node_id == "review" and ctx.config.pre_pr_review.enabled
                else {}
            ),
            "publish_stage": self.context.publish_stage.value,
            "recovery_attempts_used": budget.used_attempts,
            "max_recovery_attempts": budget.max_attempts,
        }

    def push(self) -> str:
        """节点 ``push``：评论实现完成并推送提交，将 ``pushed_sha`` 写入节点输出。"""
        ctx = self.context
        ctx.github_client.comment_issue(
            ctx.issue.number,
            build_implementation_complete_comment(
                agent=ctx.selected_agent,
                branch=ctx.expected_branch,
                head_sha=ctx.after_sha,
                verification_results=ctx.verification_results,
                attempt_results=ctx.attempt_results,
            ),
        )
        push_request = ctx.callbacks.build_push_request(
            issue=ctx.issue,
            worktree_path=ctx.worktree_path,
            config=ctx.config,
            github_client=ctx.github_client,
            process_runner=ctx.process_runner,
            expected_branch=ctx.expected_branch,
        )
        ctx.callbacks.push_changes(push_request)
        record_delivery_outputs(pushed_sha=ctx.after_sha)
        record_active_loop_memory_fact({"submission_status": "pushed"})
        return "passed"

    def review(self) -> str:
        """节点 ``review``：执行发布前代码审核并记录审核后 HEAD。"""
        push_outputs = read_latest_node_outputs("push")
        if not push_outputs.get("pushed_sha"):
            raise RuntimeError("尚未完成推送。")
        ctx = self.context
        ctx.callbacks.run_review_stage(
            ctx.callbacks.build_review_request(
                verification_request=self.base_verification_request,
                github_client=ctx.github_client,
                expected_branch=ctx.expected_branch,
                verification_results=ctx.verification_results,
                push_callback=self._build_push_callback(),
                content_generator=ctx.content_generator,
            )
        )
        reviewed_head = get_head_sha(ctx.worktree_path, ctx.process_runner)
        record_delivery_outputs(reviewed_head_sha=reviewed_head)
        return "passed"

    def final_verify(self, *, max_repair_attempts: int) -> str:
        """节点 ``final_verify``：最终复验并建/复用 Draft PR，结果写入节点输出。"""
        if not read_latest_node_outputs("push").get("pushed_sha"):
            raise RuntimeError("尚未完成推送。")
        ctx = self.context
        repair_outputs = read_latest_node_outputs("repair")
        has_repaired = bool(repair_outputs.get("repaired"))
        stage_verification_request = replace(
            self.base_verification_request,
            verified_sha=None if has_repaired else self.base_verification_request.verified_sha,
            reverify_constraints=self.repair_coordinator.reverify_constraints,
            force_reverify=has_repaired,
        )
        try:
            reviewed_pr = ctx.callbacks.verify_and_create_pr(
                ctx.callbacks.build_review_request(
                    verification_request=stage_verification_request,
                    github_client=ctx.github_client,
                    expected_branch=ctx.expected_branch,
                    verification_results=ctx.verification_results,
                    push_callback=self._build_push_callback(),
                    content_generator=ctx.content_generator,
                )
            )
        except VerifierRedVerdictError as exc:
            budget = resolve_delivery_recovery_budget(
                repository_id=ctx.workflow_repository_id,
                issue_number=ctx.issue.number,
                default_max_attempts=max(0, ctx.config.runner.max_recovery_attempts),
            )
            return self.repair_coordinator.route_red(
                exc,
                expected_remote_sha=self._latest_pushed_sha(),
                remaining_budget=budget.remaining_for_publication(max_repair_attempts),
                used_attempts=budget.used_attempts,
                max_attempts=budget.max_attempts,
            )
        if reviewed_pr is None:
            record_active_loop_memory_fact({"publication_status": "submitted_unpublished"})
            return "closed"
        record_delivery_outputs(
            pr_url=getattr(reviewed_pr, "pr_url", ""),
            branch=getattr(reviewed_pr, "branch", ctx.expected_branch),
            verified_head_sha=get_head_sha(ctx.worktree_path, ctx.process_runner),
            **serialize_verdict_outputs(getattr(reviewed_pr, "verdict", None)),
        )
        return "passed"

    def repair(self) -> str:
        """节点 ``repair``：执行受控定向修复、必要时推送并将新提交写入节点输出。"""
        ctx = self.context
        budget = resolve_delivery_recovery_budget(
            repository_id=ctx.workflow_repository_id,
            issue_number=ctx.issue.number,
            default_max_attempts=max(0, ctx.config.runner.max_recovery_attempts),
        )
        outcome = self.repair_coordinator.run_repair(
            expected_remote_sha=self._latest_pushed_sha(),
            used_attempts=budget.used_attempts,
            max_attempts=budget.max_attempts,
        )
        if not outcome.evidence_only:
            self._build_push_callback()()
            pushed_sha = get_head_sha(ctx.worktree_path, ctx.process_runner)
            record_delivery_outputs(pushed_sha=pushed_sha)
        return "passed"

    def publish(self) -> str:
        """节点 ``publish``：从 ``final_verify`` 持久化输出读取 PR 与结论并完成发布。"""
        verify_outputs = read_latest_node_outputs("final_verify")
        pr_url = verify_outputs.get("pr_url")
        branch = verify_outputs.get("branch")
        if not isinstance(pr_url, str) or not pr_url or not isinstance(branch, str) or not branch:
            raise RuntimeError("缺少已审核的 PR。")
        ctx = self.context
        verdict = deserialize_verdict_outputs(verify_outputs)
        reviewed_pr = ctx.callbacks.build_verified_pr(
            verification_request=self.base_verification_request,
            github_client=ctx.github_client,
            branch=branch,
            pr_url=pr_url,
            verdict=verdict,
        )
        if ctx.callbacks.publish_verified_pr(reviewed_pr) is False:
            record_active_loop_memory_fact({"publication_status": "external_state_changed"})
            return "closed"
        head_sha = get_head_sha(ctx.worktree_path, ctx.process_runner)
        record_active_loop_memory_fact(
            {
                "publication_status": "published",
                "pr_url": pr_url,
                "published_head_sha": head_sha,
            }
        )
        ctx.callbacks.consume_direct_pr_label(
            DirectPrLabelPublicationRequest(
                github_client=ctx.github_client,
                issue_number=ctx.issue.number,
                direct_pr_label=ctx.direct_pr_label,
                candidate=DirectPrPublicationCandidate(branch=branch, head=head_sha),
                pr_url=pr_url,
            )
        )
        self.published_branch = branch
        self.published_ok = True
        record_delivery_outputs(
            publication_status="published",
            publication_run_id=active_workflow_run_id() or "",
        )
        return "passed"

    def as_operations(self) -> dict[str, DeliveryOperation]:
        """返回供 ``run_bound_steps("publication", ...)`` 绑定的节点映射。"""
        return {
            "push": self.push,
            "review": self.review,
            "final_verify": self.final_verify,
            "repair": self.repair,
            "publish": self.publish,
        }


__all__ = [
    "PublicationNodeCallbacks",
    "PublicationNodeContext",
    "PublicationWorkflowNodes",
]
