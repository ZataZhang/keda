"""从同一交付的已验证提交和推送回执恢复发布上下文。"""

from __future__ import annotations

from contextvars import ContextVar
from dataclasses import dataclass, field

from backend.core.shared.interfaces.workflow import IWorkflowRunStore
from backend.core.shared.models.workflow import WorkflowNodeExecution, WorkflowRun
from backend.core.use_cases.active_issue_etag_poller import parse_repo_slug_from_issue_url
from backend.core.use_cases.agent_execution_request import AgentExecutionRequest
from backend.core.use_cases.agent_runner_agent_selection import resolve_reviewer_agent
from backend.core.use_cases.agent_runner_commit import worktree_change_fingerprint
from backend.core.use_cases.agent_runner_session_store import (
    AgentSessionScope,
    load_agent_session_record,
    resolve_resumable_session_id,
)
from backend.core.use_cases.workflow_execution import WorkflowOutcomeUnknownError


def verified_source(
    store: IWorkflowRunStore, root: WorkflowRun, child: WorkflowRun, step: WorkflowNodeExecution
) -> WorkflowRun | None:
    """仅信任同一父运行已通过的提交子图，拒绝从其他轮次借用工作树身份。"""
    live = (step.checkpoint or {}).get("live_session")
    attempts = [
        attempt
        for attempt in store.list_attempts(child.run_id)
        if attempt.execution_id == step.execution_id
    ]
    if (
        not isinstance(live, dict)
        or not attempts
        or live.get("attempt_id") != attempts[-1].attempt_id
        or not live.get("session_id")
    ):
        return None
    history = store.list_executions(child.run_id)
    if len(history) != 2 or history[-1] != step:
        return None
    pushed = history[0]
    if (
        not child.current_commit
        or pushed.node_id != "push"
        or pushed.state != "succeeded"
        or pushed.result != "passed"
        or pushed.outputs.get("pushed_sha") != child.current_commit
        or step.inputs.get("baseline_sha") != child.current_commit
        or step.inputs.get("publish_stage") != "normal"
    ):
        return None
    parent = store.list_executions(root.run_id)
    if len(parent) < 2 or parent[-2].node_id != "implement" or parent[-2].state != "succeeded":
        return None
    sources = []
    for run_id in store.workflow_children([root.run_id]).get(
        (root.repository_id, root.issue_number, root.run_id), []
    ):
        source = store.get_run(run_id)
        if not source or source.workflow_id != "commit-stages":
            continue
        if (
            source.state != "succeeded"
            or source.selection_source != "builtin_default"
            or source.repository_id != root.repository_id
            or source.trigger_inputs.get("parent_run_id") != root.run_id
            or source.trigger_inputs.get("parent_execution_id") != parent[-2].execution_id
            or not source.trigger_inputs.get("worktree")
            or any(
                source.trigger_inputs.get(key) != child.trigger_inputs.get(key)
                for key in ("branch", "issue_number", "url", "body", "title")
            )
        ):
            return None
        records = store.list_executions(run_id)
        if (
            not records
            or records[-1].node_id != "verifier"
            or records[-1].state != "succeeded"
            or records[-1].result != "verified"
            or records[-1].outputs.get("commit_sha") != child.current_commit
        ):
            return None
        sources.append(source)
    return sources[0] if len(sources) == 1 else None


@dataclass(frozen=True)
class PublicationReceipt:
    """仅在认领期间持有的现场证明，不把会话标识写入工作流。"""

    draft: int
    digest: str
    reviewer: str
    session_id: str = field(repr=False)


def confirm_publication(
    request: AgentExecutionRequest, step: WorkflowNodeExecution
) -> PublicationReceipt:
    """核实原审核会话、远端草稿和待决写入，不触发任何发布动作。"""
    from backend.core.use_cases.agent_runner_factory import create_runner_recovery_store

    path = request.worktree_path
    issue = request.issue
    config = request.config.for_next_agent_stage()
    reviewer = resolve_reviewer_agent(issue, config, request.selected_agent)
    scope = AgentSessionScope(issue.number, "review", step.created_at)
    record = load_agent_session_record(path, reviewer, phase=scope.phase)
    session = resolve_resumable_session_id(path, config=config, agent_name=reviewer, scope=scope)
    live = (step.checkpoint or {}).get("live_session")
    if (
        not config.pre_pr_review.enabled
        or reviewer != step.inputs.get("reviewer")
        or not isinstance(live, dict)
        or not record
        or not session
        or record.session_id != session
        or session != live.get("session_id")
    ):
        raise WorkflowOutcomeUnknownError("未确认本次审核的原会话，保留工作树。")
    client = request.github_client
    ledger = getattr(client, "recovery_store", None) or create_runner_recovery_store()
    slug = parse_repo_slug_from_issue_url(issue.url)
    if not slug or any(
        ledger.list_unresolved_operations(f"repo:{key}:issue:{issue.number}")
        for key in {request.repo_id, slug}
    ):
        raise WorkflowOutcomeUnknownError("仍有外部操作未核对，暂停接续。")
    pr = client.get_pull_request_context(request.expected_branch, require_success=True)
    if (
        not pr
        or not pr.number
        or pr.is_draft is not True
        or pr.branch != request.expected_branch
        or pr.head_sha != request.before_sha
    ):
        raise WorkflowOutcomeUnknownError("原分支没有同提交的开放草稿，暂停接续。")
    return PublicationReceipt(
        pr.number, worktree_change_fingerprint(path, request.process_runner), reviewer, session
    )


# 仅在原发布入口的动态作用域传递，退出或异常时由调用方复位。
active_publication_receipt: ContextVar[PublicationReceipt | None] = ContextVar(
    "active_publication_receipt", default=None
)
