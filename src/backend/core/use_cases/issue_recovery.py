"""按工单当前归属选择恢复路径，监督接续前核对原运行及外部状态。"""

from __future__ import annotations

import hashlib
import json
import socket
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from backend.core.shared.interfaces.agent_runner import IGitHubClient, IProcessRunner
from backend.core.shared.interfaces.runner_claim_guard import clear_active_runner_claim_guard
from backend.core.shared.interfaces.runner_live_view import NoOpRunnerLiveView
from backend.core.shared.interfaces.workflow import IWorkflowRunStore
from backend.core.shared.models.agent_labels import is_human_controlled
from backend.core.shared.models.agent_runner import (
    IssueSummary,
    PublishRecoveryResult,
    PullRequestContext,
    RepositoryRunContext,
)
from backend.core.shared.models.agent_runner_config import AppConfig
from backend.core.shared.models.workflow import WorkflowNodeExecution, WorkflowRun, WorkflowRunState
from backend.core.use_cases import agent_runner_claim_arbitration, agent_runner_issue_control
from backend.core.use_cases import agent_runner_factory as factory
from backend.core.use_cases.agent_runner_claim_lease import (
    _latest_trusted_claim,
    assert_claim_still_owned,
    classify_remote_lease,
    is_local_claim,
)
from backend.core.use_cases.agent_runner_commit import worktree_change_fingerprint
from backend.core.use_cases.agent_runner_git import get_current_branch, get_head_sha, has_changes
from backend.core.use_cases.agent_runner_output_routing import (
    _OutputRoutedProcessRunner,
    issue_output_routing,
)
from backend.core.use_cases.agent_runner_reclaim import is_pid_alive
from backend.core.use_cases.agent_runner_reconcile import reconcile_stale_attempts
from backend.core.use_cases.agent_runner_stale_attempt import StaleAttemptDisposition
from backend.core.use_cases.agent_runner_workflow import (
    transition_issue_workflow_state,
    workflow_state_labels,
)
from backend.core.use_cases.backlog_prd_worktree import list_worktrees
from backend.core.use_cases.coordination_heartbeat import (
    active_coordination_heartbeat,
    current_machine_id,
)
from backend.core.use_cases.issue_workspace import resolve_issue_branch

ORPHANED_SUPERVISION = "监督执行进程已退出，请核对认领、工作树及远端 PR。"


@dataclass(frozen=True)
class RecoveryPlanRuntime:
    """只读计划核对当前仓库工作树及监督预算所需的运行上下文。"""

    repo_path: Path
    process_runner: IProcessRunner
    config: AppConfig
    client: IGitHubClient | None = None
    queue_review: bool = False
    require_manifest: bool = False


def _run_workspace(
    run: WorkflowRun, runtime: RecoveryPlanRuntime | None, *, branch: str | None = None
) -> tuple[Path, str, str] | None:
    """按被冻结的分支和工作树身份定位唯一真实工作树。"""
    if runtime is None:
        return None
    from backend.core.use_cases.backlog_prd_worktree import WorktreeQueryStatus
    from backend.core.use_cases.delivery_continuation import workspace_identity

    worktrees = list_worktrees(runtime.process_runner, runtime.repo_path)
    if worktrees.status is not WorktreeQueryStatus.AVAILABLE:
        return None
    expected_identity = run.trigger_inputs.get("worktree")
    expected_branch = (
        branch or run.trigger_inputs.get("branch") or run.trigger_inputs.get("pr_branch")
    )
    candidates = [
        entry
        for entry in worktrees.entries
        if (not expected_branch or entry.branch == expected_branch)
        and (
            not isinstance(expected_identity, str)
            or workspace_identity(entry.path) == expected_identity
        )
    ]
    if len(candidates) != 1:
        return None
    path = candidates[0].path
    try:
        return (
            path,
            get_head_sha(path, runtime.process_runner),
            worktree_change_fingerprint(path, runtime.process_runner),
        )
    except (OSError, RuntimeError):
        return None


def _supervision_budget(
    store: IWorkflowRunStore,
    run: WorkflowRun,
    executions: list[WorkflowNodeExecution],
    runtime: RecoveryPlanRuntime | None,
) -> dict[str, int] | str:
    """按持久 repair 节点次数计算监督额度；无配置时不猜测。"""
    if runtime is None:
        return "unknown"
    from backend.core.use_cases.backlog_ci_delivery import (
        REBASE_ACTIONS,
        count_ci_repair_rounds,
        count_rebase_rounds,
    )

    repairs = [step for step in executions if step.node_id in {"repair", "repair_pr"}]
    syncing = bool(
        repairs and getattr(repairs[-1], "inputs", {}).get("repair_action") in REBASE_ACTIONS
    )
    policy = runtime.config.post_pr_supervisor
    maximum = max(0, policy.max_rebase_rounds if syncing else policy.max_repair_attempts)
    attempted_execution_ids = {attempt.execution_id for attempt in store.list_attempts(run.run_id)}
    used_execution_ids = {
        step.execution_id
        for step in repairs
        if (getattr(step, "inputs", {}).get("repair_action") in REBASE_ACTIONS) == syncing
        and (
            step.state in {"running", "needs_reconciliation", "succeeded", "failed"}
            or step.execution_id in attempted_execution_ids
        )
    }
    used = len(used_execution_ids)
    if runtime.client and run.trigger_inputs.get("external_id") and used < maximum:
        try:
            comments = runtime.client.list_issue_comments(
                int(run.trigger_inputs["issue_number"]), require_success=True
            )
        except (KeyError, TypeError, ValueError, RuntimeError, OSError):
            return "unknown"
        # 同一轮修复同时出现在监督子图和远端事件中，不能重复扣减。
        used = max(
            used, count_rebase_rounds(comments) if syncing else count_ci_repair_rounds(comments)
        )
    return {"used": used, "limit": maximum, "remaining": max(0, maximum - used)}


def build_recovery_plan(
    store: IWorkflowRunStore,
    repository_id: str,
    issue_number: int,
    runtime: RecoveryPlanRuntime | None = None,
) -> dict[str, object]:
    """从持久化工作流事实构建只读恢复计划与稳定计划标识。

    Args:
        store: 只读工作流运行记录存储。
        repository_id: 注册仓库的稳定标识。
        issue_number: 目标 Issue 编号。

    Returns:
        包含可信进度、步骤历史、建议动作和事实绑定计划标识的字典。
    """
    run = store.latest_issue_workflow(repository_id, issue_number)
    if run is None:
        return {
            "version": 1,
            "repo_id": repository_id,
            "issue_number": issue_number,
            "current_state": "unknown",
            "reason": "未找到持久化工作流记录",
            "action": "request_human",
            "owner": "unknown",
            "safe": False,
            "history": [],
            "plan_id": "unknown",
        }
    executions = list(store.list_executions(run.run_id))
    latest_by_node: dict[str, WorkflowNodeExecution] = {}
    for execution in executions:
        latest_by_node[execution.node_id] = execution
    latest_failed = next(
        (
            step
            for step in reversed(executions)
            if latest_by_node[step.node_id] == step and step.state == "failed"
        ),
        None,
    )
    unresolved = [
        step
        for step in latest_by_node.values()
        if step.state in {"running", "needs_reconciliation"}
    ]
    parent_step = latest_by_node.get("implement")
    from backend.core.use_cases.delivery_continuation import (
        delivery_commit_child,
        interrupted_delivery,
        pending_child,
    )

    continuation = (
        interrupted_delivery(store, run)
        if run.workflow_id == "delivery"
        and getattr(run, "selection_source", "unknown") == "builtin_default"
        else None
    )
    linked_evidence_resume = bool(
        continuation
        and continuation.resumes_evidence
        and parent_step == continuation.entry
        and (not unresolved or unresolved == [parent_step])
    )
    owner = "runner"
    if linked_evidence_resume:
        action = "resume_evidence"
        reason = "检查输入和提交仍一致；仅接续失败的取证节点，之后仍需独立验证"
    elif run.state.value in {"succeeded", "cancelled"}:
        action, owner, reason = "wait", "none", "运行已结束，不再派发"
    elif len(unresolved) > 0:
        action = "reconcile"
        reason = "存在运行中或待对账节点，必须先核对外部操作"
        owner = "human"
    elif sum(step.state == "failed" for step in latest_by_node.values()) > 1:
        action, owner, reason = "request_human", "human", "存在多个失败候选，无法唯一确定恢复入口"
    elif latest_failed is None:
        action = "wait" if run.state.value in {"succeeded", "cancelled"} else "request_human"
        reason = "没有唯一可接续的失败节点"
        owner = "none" if action == "wait" else "human"
    elif run.workflow_id == "pr-supervision" and run.state.value == "failed":
        action = "resume_supervision"
        reason = f"监督节点 {latest_failed.node_id} 失败；由既有监督恢复入口持锁复查后接续"
    elif run.workflow_id == "delivery" and latest_failed.node_id in {"publish", "existing"}:
        action = "resume_publish"
        reason = f"发布节点 {latest_failed.node_id} 失败；复用现有发布恢复入口"
    elif run.workflow_id == "delivery" and latest_failed.node_id == "implement":
        children = store.workflow_children([run.run_id]).get(
            (repository_id, issue_number, run.run_id), []
        )
        if children:
            action, owner, reason = (
                "request_human",
                "human",
                "子流程缺少唯一有效的检查证明，停止整项重排",
            )
        else:
            action = "repair_code"
            reason = "实现节点失败；恢复入口将按既有 Issue 授权重新排队实现与验证"
    else:
        action = "request_human"
        reason = f"失败节点 {latest_failed.node_id} 尚无通用安全接续契约"
        owner = "human"
    diagnostic_child = None
    diagnostic_steps = []
    if (
        parent_step
        and parent_step.state in {"failed", "needs_reconciliation"}
        and not linked_evidence_resume
        and run.workflow_id == "delivery"
        and run.state in {"failed", "needs_reconciliation"}
    ):
        diagnostic_child = delivery_commit_child(store, run, parent_step)
        if diagnostic_child:
            diagnostic_steps = list(store.list_executions(diagnostic_child.run_id))
            last = diagnostic_steps[-1] if diagnostic_steps else None
            if (
                last
                and last.state in {"failed", "needs_reconciliation"}
                and (not unresolved or unresolved == [parent_step])
            ):
                failure_type = last.outputs.get("failure_type")
                if failure_type == "environment_blocked":
                    action, reason = "repair_environment", "先修复环境，保留原检查点"
                elif last.node_id == "prd":
                    action, reason, owner = (
                        "request_human",
                        "PRD 门禁未通过，先核对实现、验证证据和验收清单，再继续交付",
                        "human",
                    )
                elif last.node_id == "check" and failure_type == "verification_failed":
                    action, reason, owner = (
                        "request_human",
                        "检查已有失败反例，请先修复代码再验证",
                        "human",
                    )
                elif last.node_id == "check":
                    action, reason = "resume_check", "先核对检查环境与输入，再接续检查"
                elif last.node_id == "verifier" and last.outputs.get("risk") != "red":
                    action, reason = (
                        "resume_verifier",
                        "独立验证未形成有效结论，核对原提交及额度后复验",
                    )
                if action in {"repair_environment", "resume_check", "resume_verifier"}:
                    owner = "human"
                    reason += "；只提供建议，本计划不授权派发"
    if (
        run.workflow_id == "delivery"
        and getattr(run, "selection_source", None) == "builtin_default"
        and run.state == "needs_reconciliation"
        and len(unresolved) == 1
        and not diagnostic_child
        and not linked_evidence_resume
    ):
        diagnostic_child = pending_child(store, run, unresolved[0])
        if diagnostic_child:
            diagnostic_steps = list(store.list_executions(diagnostic_child.run_id))
            if diagnostic_steps and action == "reconcile":
                last = diagnostic_steps[-1]
                reason = f"{diagnostic_child.workflow_id}.{last.node_id} 中断，"
                reason += (
                    "后台重新认领前仍须核对原会话、工作树及远端草稿"
                    if continuation and continuation.resumes_publication
                    else "缺少可确认的接续依据，请核对原节点和外部操作"
                )
    child = continuation.child if linked_evidence_resume and continuation else None
    child_observed_head = None
    child_observed_digest = None
    if child is not None:
        observed = _run_workspace(child, runtime)
        if observed is None:
            action = "request_human"
            reason = "取证子图的原工作树不可唯一定位，不能确认检查输入仍有效"
            owner = "human"
        else:
            _path, observed_head, observed_workspace_digest = observed
            child_observed_head = observed_head
            child_observed_digest = observed_workspace_digest
            if observed_head != continuation.expected_head:
                action = "request_human"
                reason = (
                    f"取证记录提交 {continuation.expected_head} 与当前提交 {observed_head} 不同；"
                    "旧检查结果不能沿用"
                )
                owner = "human"
            elif observed_workspace_digest != continuation.expected_workspace_digest:
                action = "request_human"
                reason = "检查通过后工作树内容发生变化，旧检查结果不能沿用"
                owner = "human"
            else:
                action = "resume_evidence"
                reason = "检查输入和提交仍一致；仅接续失败的取证节点，之后仍需独立验证"
    # 老交付主图只冻结 Issue URL，不能用仓库唯一的工作树代替任务分支。
    observed_run = None
    delivery_pr = None
    pending_lock = False
    if (
        runtime
        and run.workflow_id == "delivery"
        and not child
        and not run.trigger_inputs.get("branch")
        and not run.trigger_inputs.get("worktree")
    ):
        inputs = run.trigger_inputs
        if inputs.get("url") and run.state.value in {"failed", "needs_reconciliation"}:
            issue = IssueSummary(
                issue_number,
                str(inputs.get("title", "")),
                str(inputs["url"]),
                str(inputs.get("body", "")),
                (),
            )
            try:
                from backend.core.use_cases.agent_runner_lifecycle import resolve_lifecycle_prd_path

                prd = Path(resolve_lifecycle_prd_path(issue))
                if prd.parts[:2] == ("tasks", "pending") and ".." not in prd.parts:
                    pending_lock = (
                        runtime.repo_path / "tasks/evidence" / prd.stem / "active.lock"
                    ).is_file()
                branch = resolve_issue_branch(runtime.repo_path, issue)
                observed_run = _run_workspace(run, runtime, branch=branch)
                if runtime.client and action in {
                    "reconcile",
                    "request_human",
                    "repair_environment",
                    "resume_check",
                }:
                    candidate = runtime.client.get_pull_request_context(
                        branch, require_success=True
                    )
                    if (
                        candidate
                        and candidate.branch == branch
                        and candidate.number
                        and candidate.head_sha
                    ):
                        delivery_pr = candidate
            except (RuntimeError, OSError, ValueError):
                pass
    else:
        observed_run = _run_workspace(run, runtime)
    if unresolved and action == "reconcile":
        pending_ids = {step.execution_id for step in unresolved}
        if any(
            "GitHub write outcome remains unknown" in (attempt.error_summary or "")
            for attempt in store.list_attempts(run.run_id)
            if attempt.execution_id in pending_ids
        ):
            reason = "GitHub 写入回执未知，请按操作标记核对远端记录。未找到标记也不能证明未发送，禁止重复写入。"

    observed_head = observed_run[1] if observed_run else None
    observed_digest = observed_run[2] if observed_run else None
    if (
        run.current_commit
        and observed_head
        and observed_head != run.current_commit
        and action not in {"request_human", "reconcile"}
    ):
        action = "request_human"
        reason = f"记录提交 {run.current_commit} 与当前提交 {observed_head} 不同；旧结果失效"
        owner = "human"
    remaining_budget: dict[str, int] | str = "unknown"
    remote_head = None
    if pending_lock:
        reason = "PRD 活动锁仍在，请先核对持有者与工作树改动，勿重复认领。" + reason
    if delivery_pr:
        reason = reason.rstrip("。")
        remote_head = delivery_pr.head_sha
        reason += f"；已找到同分支 PR #{delivery_pr.number}，请沿用该 PR 核对交付进度"
        if observed_head and observed_head != remote_head:
            reason += "；工作树与 PR 提交不同，请先核对本地成果"
    if run.workflow_id == "pr-supervision" and run.state.value not in {"cancelled", "succeeded"}:
        if runtime and runtime.client and run.trigger_inputs.get("external_id"):
            branch = str(run.trigger_inputs.get("pr_branch") or "")
            try:
                pr = (
                    runtime.client.get_pull_request_context(branch, require_success=True)
                    if branch
                    else None
                )
            except (OSError, RuntimeError, ValueError):
                pr = None
            if pr and pr.number == run.trigger_inputs["external_id"] and pr.branch == branch:
                remote_head = pr.head_sha
            if not remote_head or remote_head != run.current_commit:
                action, owner = "request_human", "human"
                reason = f"记录提交 {run.current_commit}，远端提交 {remote_head or 'unknown'}，旧结果失效"
        remaining_budget = _supervision_budget(store, run, executions, runtime)
        if isinstance(remaining_budget, dict) and remaining_budget["remaining"] == 0:
            reason = (
                f"监督修复额度已耗尽（{remaining_budget['used']}/{remaining_budget['limit']}）；"
                "不会重新调用监督或修复执行器"
            )
            if observed_head and run.current_commit and observed_head != run.current_commit:
                reason += f"；记录提交 {run.current_commit}，当前提交 {observed_head}，旧结果失效"
            if remote_head and remote_head not in {observed_head, run.current_commit}:
                reason += f"；记录提交 {run.current_commit}，远端提交 {remote_head}，旧结果失效"
            action = "request_human"
            owner = "human"
        elif remaining_budget == "unknown" and action == "resume_supervision":
            action = "request_human"
            reason = "无法从持久化事实确认监督额度，停止可能产生新调用费用的接续"
            owner = "human"
        elif action == "resume_supervision" and observed_head is None:
            action = "request_human"
            reason = "无法定位原监督分支的当前提交，不能确认监督结果仍适用"
            owner = "human"
    history = [
        {
            "run_id": run.run_id,
            "execution_id": step.execution_id,
            "node_id": step.node_id,
            "state": step.state.value,
            "result": step.result or "unknown",
            "input_fingerprint": step.input_fingerprint,
        }
        for step in executions
    ]
    history_child = child or diagnostic_child
    if history_child is not None:
        history.extend(
            {
                "run_id": history_child.run_id,
                "parent_run_id": run.run_id,
                "execution_id": step.execution_id,
                "node_id": step.node_id,
                "state": step.state.value,
                "result": step.result or "unknown",
                "input_fingerprint": step.input_fingerprint,
            }
            for step in (diagnostic_steps or store.list_executions(history_child.run_id))
        )
    proof: dict[str, object] = {}
    if action == "resume_evidence" and continuation and runtime and runtime.client and observed:
        from backend.core.use_cases.recovery_evidence import local_evidence_facts

        context = RepositoryRunContext(
            repository_id, repository_id, runtime.repo_path, runtime.config
        )
        try:
            proof = local_evidence_facts(
                continuation,
                observed[0],
                IssueRecovery(context, runtime.client, runtime.process_runner),
                require_manifest=runtime.require_manifest,
            )
        except (RuntimeError, OSError, ValueError):
            action, owner, reason = (
                "request_human",
                "human",
                "无法确认当前执行权、草稿或证据，请核对后重试",
            )
    if proof and runtime and runtime.queue_review and proof.get("draft"):
        proof["queue_review"] = True
        proof["impact"] = (
            "本地取证通过后将原任务改为 ready，由 Runner 重新认领并接续原图。后续独立验证可能调用模型。"
        )
    plan_facts = {
        "proof": proof,
        "owner": owner,
        "repo_id": repository_id,
        "issue_number": issue_number,
        "run_id": run.run_id,
        "revision": run.revision,
        "definition_digest": run.definition_digest,
        "current_commit": (child_observed_head or observed_head or run.current_commit) or "unknown",
        "recorded_commit": (continuation.expected_head if continuation else run.current_commit)
        or "unknown",
        "observed_commit": observed_head or "unknown",
        "observed_workspace_digest": observed_digest or "unknown",
        "child_observed_commit": child_observed_head or "unknown",
        "child_observed_workspace_digest": child_observed_digest or "unknown",
        "state": run.state.value,
        "history": history,
        "action": action,
        "remaining_budget": remaining_budget,
        "remote_commit": remote_head or "unknown",
    }
    plan_id = hashlib.sha256(
        json.dumps(plan_facts, sort_keys=True, ensure_ascii=False).encode("utf-8")
    ).hexdigest()[:24]
    return {
        "repo_id": repository_id,
        "issue_number": issue_number,
        "plan_id": plan_id,
        "current_state": run.state.value,
        "trusted_progress": (
            continuation.step.node_id
            if linked_evidence_resume and continuation
            else diagnostic_steps[-1].node_id
            if diagnostic_steps
            else latest_failed.node_id
            if latest_failed
            else "unknown"
        ),
        "history": history,
        "run_id": run.run_id,
        "current_commit": (child_observed_head or observed_head or run.current_commit) or "unknown",
        "recorded_commit": (continuation.expected_head if continuation else run.current_commit)
        or "unknown",
        "observed_commit": child_observed_head or observed_head or "unknown",
        "revision": run.revision,
        "reason": reason,
        "action": action,
        "owner": owner,
        "remaining_budget": remaining_budget,
        "remote_commit": remote_head or "unknown",
        "version": 1,
        "operation_key": proof.get("operation"),
        "claim_id": proof.get("claim"),
        "draft_number": proof.get("draft"),
        "wait_condition": reason if owner != "runner" else "none",
        "impact": proof.get("impact")
        or (
            "缺少认证的本地取证契约，不能按本计划派发。"
            if action == "resume_evidence"
            else "恢复入口可能执行既有授权的外部写入或调用监督模型"
        ),
        "queue_review": bool(proof.get("queue_review")),
        "safe": bool(proof) and not proof.get("queue_review"),
        "skip_reason": "" if proof else "缺少内置本地校验契约或当前授权",
    }


def failed_supervision_step(run: WorkflowRun) -> WorkflowNodeExecution | None:
    """筛选能核对的唯一失败监督节点或已确认中断的独立修复节点。"""
    if run.workflow_id != "pr-supervision":
        return None
    if not run.is_supervision_child and run.selection_source != "publication_recovery":
        return None
    store = factory.create_workflow_run_store()
    if run.state == WorkflowRunState.NEEDS_RECONCILIATION:
        from backend.core.use_cases.backlog_ci_delivery import REBASE_ACTIONS

        unresolved = [
            step
            for step in store.list_executions(run.run_id)
            if step.state in {"needs_reconciliation", "running"}
        ]
        if len(unresolved) != 1:
            return None
        step = unresolved[0]
        if (
            step.state == "needs_reconciliation"
            and (not run.is_supervision_child or step.inputs.get("repair_action") in REBASE_ACTIONS)
            and (step.checkpoint or {}).get("reconciliation_reason") == ORPHANED_SUPERVISION
            and any(
                node.id == step.node_id and node.capability == "runner.repair_pr"
                for node in run.frozen_definition.nodes
            )
        ):
            return step
        return None
    if run.state != WorkflowRunState.FAILED:
        return None
    failed = [
        step
        for step in store.list_executions(run.run_id)
        if step.state == "failed" and step.result == "failed" and step.outputs.get("error_summary")
    ]
    if len(failed) != 1:
        return None
    step = failed[0]
    capabilities = {node.id: node.capability for node in run.frozen_definition.nodes}
    if capabilities.get(step.node_id) not in {"runner.repair_pr", "runner.post_pr_supervisor"}:
        return None
    return step


@dataclass(frozen=True)
class IssueRecovery:
    """显式恢复及守护进程共用的单仓库恢复策略。"""

    context: RepositoryRunContext
    client: IGitHubClient
    runner: IProcessRunner

    def check_owner(self, issue: IssueSummary, *, local_supervision: bool = False) -> int:
        """核实旧认领已过期，返回用于二次核对的评论编号。"""
        record, claim, lease = _latest_trusted_claim(self.client, issue.number)
        local = is_local_claim(
            claim_host=claim.host,
            lease=lease,
            machine_id=current_machine_id() if lease else None,
            host=socket.gethostname(),
        )
        if local and is_pid_alive(claim.pid):
            raise RuntimeError("本机原执行进程仍在运行。")
        if local and local_supervision and lease is not None:
            return record.comment_id
        if lease is None:
            if claim.host != socket.gethostname():
                raise RuntimeError("无法确认原执行进程已退出。")
        elif (
            classify_remote_lease(
                updated_at=record.updated_at, lease=lease, now=datetime.now(UTC)
            ).state
            != "expired"
        ):
            raise RuntimeError("仍有有效认领，请等待原执行者释放。")
        return record.comment_id

    def recover_running(
        self, issue: IssueSummary, *, expected_claim: int | None = None
    ) -> PublishRecoveryResult:
        """沿用守护进程的会话、工作树和预算对账，按原路径排队。"""
        previous = self.check_owner(issue)
        if expected_claim is not None and previous != expected_claim:
            raise RuntimeError("原检查已被重新认领。")
        labels = self.context.config.labels
        failed = labels.failed in issue.labels

        def confirm_recovery() -> None:
            fresh = self.client.get_issue(issue.number)
            if (
                self.check_owner(issue) != previous
                or fresh.state.lower() != "open"
                or is_human_controlled(fresh.labels)
                or set(fresh.labels).intersection(workflow_state_labels(self.context.config))
                != {labels.failed if failed else labels.running}
                or agent_runner_issue_control.autopilot_hold_blocks(
                    repo_id=self.context.repo_id, issue_number=issue.number
                )
            ):
                raise RuntimeError("执行权或任务状态已变更，停止恢复。")

        if failed:
            confirm_recovery()
            transition_issue_workflow_state(
                self.client, issue.number, self.context.config, labels.ready
            )
            return PublishRecoveryResult(
                issue.number, "", "", "", False, detail="已重新排队，继续实现和验证。"
            )

        outcomes = reconcile_stale_attempts(
            repo_path=self.context.repo_path,
            config=self.context.config,
            github_client=self.client,
            process_runner=self.runner,
            issue_number=issue.number,
            repo_id=self.context.repo_id,
            run_history_store=factory.create_console_store(),
            machine_id=current_machine_id(),
            confirm_recovery=confirm_recovery,
        )
        if not outcomes or not outcomes[0].applied:
            raise RuntimeError("未确认执行已中断，保留当前认领和工作树。")
        outcome = outcomes[0]
        if outcome.disposition == StaleAttemptDisposition.FAIL:
            raise RuntimeError(f"无法自动接续，已标记失败。{outcome.reason}")
        detail = (
            "已排队，下一轮从原会话继续。"
            if outcome.disposition == StaleAttemptDisposition.RESUME
            else "已重新排队，Runner 将核对工作树和验证进度。"
        )
        return PublishRecoveryResult(issue.number, "", "", "", False, detail=detail)

    def verify_receipt_target(self, issue: IssueSummary, run: WorkflowRun, path: Path) -> None:
        """只读核对本地分支和远端合入来源，禁止由旧回执发起写入。

        Args:
            issue: 锁内读取的工单。
            run: 原监督子运行。
            path: 已存在的工作树。

        Raises:
            RuntimeError: 无法证明提交、工作树或 PR 归属。
        """
        branch = resolve_issue_branch(self.context.repo_path, issue, worktree_path=path)
        if (
            branch != run.trigger_inputs.get("pr_branch")
            or get_current_branch(path, self.runner) != branch
            or get_head_sha(path, self.runner) != run.current_commit
            or has_changes(path, self.runner)
        ):
            raise RuntimeError("监督工作树已变化。")
        pr = self.client.get_pull_request_context(branch, require_success=True)
        number = run.trigger_inputs.get("external_id")
        if pr is None and isinstance(number, int) and run.state != "waiting":
            pr = self.client.get_pull_request_context_by_number(number, require_success=True)
            if (
                not pr
                or not pr.pr_url
                or not pr.merge_commit_sha
                or pr.merged_base != self.context.config.git.base_branch
                or self.client.find_merged_pr_by_head(branch, require_success=True) != pr.pr_url
            ):
                raise RuntimeError("无法确认原 PR 已合入。")
        elif issue.state.lower() != "open":
            raise RuntimeError("原工单已关闭，未核实合入。")
        if (
            not pr
            or not number
            or pr.number != number
            or pr.branch != branch
            or pr.head_sha != run.current_commit
        ):
            raise RuntimeError("监督回执与当前 PR 不一致。")

    def _verify_target(
        self, issue: IssueSummary, run: WorkflowRun, path: Path, *, claimed: bool = False
    ) -> PullRequestContext:
        config = self.context.config
        fresh = self.client.get_issue(issue.number)
        expected = config.labels.supervising
        if not claimed and config.labels.failed in issue.labels:
            expected = config.labels.failed
        if (
            fresh.state.lower() != "open"
            or is_human_controlled(fresh.labels)
            or set(fresh.labels).intersection(workflow_state_labels(config)) != {expected}
            or agent_runner_issue_control.autopilot_hold_blocks(
                repo_id=self.context.repo_id, issue_number=issue.number
            )
        ):
            raise RuntimeError("任务已移交或监督状态已变化，停止恢复。")
        branch = resolve_issue_branch(self.context.repo_path, fresh, worktree_path=path)
        pr = self.client.get_pull_request_context(branch, require_success=True)
        from backend.core.use_cases.agent_runner_events import parse_latest_pending_rework_marker
        from backend.core.use_cases.backlog_ci_delivery import REBASE_ACTIONS
        from backend.core.use_cases.issue_workspace import has_issue_workspace_binding
        from backend.core.use_cases.pr_supervisor import matches_interrupted_rebase

        interrupted = False
        if pr and run.state == "needs_reconciliation" and pr.head_sha == run.current_commit:
            step = failed_supervision_step(run)
            if (
                step
                and step.inputs.get("repair_action") in REBASE_ACTIONS
                and has_issue_workspace_binding(path, fresh, branch)
                and matches_interrupted_rebase(path, self.runner, branch, pr.head_sha)
            ):
                marker = parse_latest_pending_rework_marker(
                    [
                        body
                        for _, body in self.client.list_issue_comment_entries(
                            issue.number, trusted_only=True, require_success=True
                        )
                    ]
                )
                interrupted = bool(
                    marker
                    and marker.action in REBASE_ACTIONS
                    and marker.head_sha == pr.head_sha
                    and marker.pr_branch == branch
                )
        if (
            not pr
            or not pr.head_sha
            or not pr.number
            or pr.number != run.trigger_inputs.get("external_id")
            or pr.branch != branch
            or branch != run.trigger_inputs.get("pr_branch")
            or pr.head_sha != run.current_commit
            or (
                not interrupted
                and (
                    get_current_branch(path, self.runner) != branch
                    or get_head_sha(path, self.runner) != pr.head_sha
                    or has_changes(path, self.runner)
                )
            )
        ):
            raise RuntimeError("原 PR、分支或提交已变化，或工作树有未提交修改，请先核对。")
        return pr

    def resume_supervision(
        self, issue: IssueSummary, path: Path, expected_run: str | None
    ) -> PublishRecoveryResult:
        """持有工单锁和工作树锁时，重新仲裁并从原审核或修复节点接续。"""
        config = self.context.config
        store = factory.create_workflow_run_store()
        run = store.latest_issue_workflow(self.context.repo_id, issue.number)
        if (
            not run
            or (expected_run and run.run_id != expected_run)
            or not config.post_pr_supervisor.enabled
        ):
            raise RuntimeError("没有匹配的监督运行或监督已停用。")
        step = failed_supervision_step(run)
        if not step or run.trigger_inputs.get("issue_number") != issue.number:
            raise RuntimeError("未找到可安全接续的监督节点，请检查工作流。")
        attempts = [
            a for a in store.list_attempts(run.run_id) if a.execution_id == step.execution_id
        ]
        last_attempt = attempts[-1] if attempts else None
        if (
            not last_attempt
            or (step.state == "failed" and last_attempt.state != "failed")
            or (
                step.state == "needs_reconciliation"
                and (
                    last_attempt.state != "unknown"
                    or last_attempt.error_summary != ORPHANED_SUPERVISION
                )
            )
        ):
            raise RuntimeError("节点结果不确定或恢复次数已用完。")
        root = run
        steps = [step]
        if run.is_supervision_child:
            from backend.core.use_cases.delivery_continuation import ORPHANED_DELIVERY

            parent = store.get_run(str(run.trigger_inputs["parent_run_id"]))
            if (
                not parent
                or parent.workflow_id != "delivery"
                or parent.state != step.state
                or parent.issue_number != issue.number
                or parent.repository_id != run.repository_id
                or parent.selection_source != "builtin_default"
            ):
                raise RuntimeError("无法确认监督子图所属的交付主运行。")
            entries = [
                entry
                for entry in store.list_executions(parent.run_id)
                if entry.node_id == "supervise"
                and entry.state == step.state
                and (
                    entry.state == "failed"
                    or (entry.checkpoint or {}).get("reconciliation_reason") == ORPHANED_DELIVERY
                )
                and entry.inputs.get("supervision_run_id") == run.run_id
            ]
            if len(entries) != 1:
                raise RuntimeError("无法确认原监督入口。")
            steps.extend(entries)
            root = parent
        previous = self.check_owner(issue, local_supervision=expected_run is None)
        pr = self._verify_target(issue, run, path)
        if (
            step.inputs.get("external_id") != pr.number
            or step.inputs.get("head_sha", pr.head_sha) != pr.head_sha
            or step.inputs.get("pr_branch", pr.branch) != pr.branch
        ):
            raise RuntimeError("失败节点与当前 PR 不匹配。")
        exhausted = len(attempts) > config.runner.max_recovery_attempts
        lost_lease = step.outputs.get("error_summary") == (
            f"Issue #{issue.number} claim lease was lost while its agent was running."
        )
        if expected_run and (exhausted or (step.state == "failed" and not lost_lease)):
            # 普通失败只对账，不自动重跑。未知外部结果留给原核对流程。
            if step.state != "failed":
                raise RuntimeError("节点结果不确定或恢复次数已用完。")
            if (
                store.latest_issue_workflow(self.context.repo_id, issue.number) != run
                or self.check_owner(issue) != previous
            ):
                raise RuntimeError("任务已由其他执行接手。")
            self._verify_target(issue, run, path)
            transition_issue_workflow_state(self.client, issue.number, config, config.labels.failed)
            return PublishRecoveryResult(
                issue.number,
                pr.branch,
                pr.head_sha,
                pr.pr_url,
                True,
                detail="已同步监督失败状态，未自动重试。",
            )
        if exhausted:
            raise RuntimeError("恢复次数已用完。")
        heartbeat = active_coordination_heartbeat()
        if not heartbeat:
            raise RuntimeError("无法建立恢复认领，请检查协调心跳。")
        registered = False

        def claim_and_retry() -> None:
            nonlocal registered
            if (
                self.check_owner(issue, local_supervision=expected_run is None) != previous
                or store.latest_issue_workflow(self.context.repo_id, issue.number) != run
            ):
                raise RuntimeError("任务已由其他执行接手。")
            bid = agent_runner_claim_arbitration.arbitrate_first_claim(
                issue_number=issue.number,
                github_client=self.client,
                config=config,
                selected_agent=str(
                    run.trigger_inputs.get("supervisor_agent") or config.runner.default_agent
                ),
                target_label=config.labels.supervising,
                on_won=lambda: self._verify_target(issue, run, path),
            )
            registered = True
            assert_claim_still_owned(
                github_client=self.client,
                issue_number=issue.number,
                own_comment_id=bid.comment_id,
                machine_id=heartbeat.machine_id,
            )
            self._verify_target(issue, run, path, claimed=True)
            sink(f"接续 Issue #{issue.number} 的 PR #{pr.number} 监督节点 {step.node_id}\n")
            store.retry_failed_steps(steps)

        try:
            with issue_output_routing(
                repo_id=self.context.repo_id,
                issue_number=issue.number,
                log_base=self.context.log_base or self.context.repo_path / "logs",
                output_view=NoOpRunnerLiveView(),
            ) as sink:
                runtime = factory.WorkflowRuntimeContext(
                    repository_id=self.context.repo_id,
                    repository_root=self.context.repo_path,
                    issue=issue,
                    config=config,
                    github_client=self.client,
                    process_runner=_OutputRoutedProcessRunner(self.runner, sink),
                    recovery_store=getattr(self.client, "recovery_store", None),
                    supervision_locked=True,
                    recovered_execution_id=step.execution_id,
                )
                # 调度认领与失败重排必须共用持有父运行令牌的实例。
                service = factory.create_workflow_execution_service(runtime, store=store)

                result = service.process_run(
                    root.run_id, path, fail_if_claimed=True, before_dispatch=claim_and_retry
                )
        finally:
            if registered:
                clear_active_runner_claim_guard()
                heartbeat.release_claim(github_client=self.client, issue_number=issue.number)
        if result.state not in {WorkflowRunState.SUCCEEDED, WorkflowRunState.WAITING}:
            raise RuntimeError(f"已尝试恢复，监督仍未完成（{result.state.value}）。")
        detail = (
            "监督已接续，等待检查。" if result.state == "waiting" else "监督已接续，原运行已完成。"
        )
        return PublishRecoveryResult(
            issue.number, pr.branch, pr.head_sha, pr.pr_url, True, detail=detail
        )
