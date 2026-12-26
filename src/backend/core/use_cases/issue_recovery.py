"""按工单当前归属选择恢复路径，监督接续前核对原运行及外部状态。"""

from __future__ import annotations

import hashlib
import json
import socket
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from backend.core.shared.models.agent_labels import is_human_controlled
from backend.core.shared.interfaces.runner_live_view import NoOpRunnerLiveView
from backend.core.use_cases.agent_runner_output_routing import (
    _OutputRoutedProcessRunner,
    issue_output_routing,
)
from backend.core.shared.interfaces.agent_runner import IGitHubClient, IProcessRunner
from backend.core.shared.interfaces.runner_claim_guard import clear_active_runner_claim_guard
from backend.core.shared.interfaces.workflow import IWorkflowRunStore
from backend.core.shared.models.agent_runner import (
    IssueSummary,
    PublishRecoveryResult,
    RepositoryRunContext,
    PullRequestContext,
)
from backend.core.shared.models.workflow import WorkflowRun, WorkflowRunState, WorkflowNodeExecution
from backend.core.use_cases import agent_runner_factory as factory
from backend.core.use_cases import agent_runner_claim_arbitration
from backend.core.use_cases.agent_runner_claim_lease import (
    _latest_trusted_claim,
    classify_remote_lease,
    is_local_claim,
    assert_claim_still_owned,
)
from backend.core.use_cases.agent_runner_git import get_current_branch, get_head_sha, has_changes
from backend.core.use_cases import agent_runner_issue_control
from backend.core.use_cases.agent_runner_reclaim import is_pid_alive
from backend.core.use_cases.agent_runner_reconcile import reconcile_stale_attempts
from backend.core.use_cases.agent_runner_stale_attempt import StaleAttemptDisposition
from backend.core.use_cases.agent_runner_workflow import (
    workflow_state_labels,
    transition_issue_workflow_state,
)
from backend.core.use_cases.coordination_heartbeat import (
    active_coordination_heartbeat,
    current_machine_id,
)
from backend.core.use_cases.issue_workspace import resolve_issue_branch


ORPHANED_SUPERVISION = "监督执行进程已退出，请核对认领、工作树及远端 PR。"


def build_recovery_plan(
    store: IWorkflowRunStore, repository_id: str, issue_number: int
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
    if len(unresolved) > 0:
        action = "reconcile"
        reason = "存在运行中或待对账节点，必须先核对外部操作"
    elif latest_failed is None:
        action = "wait" if run.state.value in {"succeeded", "cancelled"} else "request_human"
        reason = "没有唯一可接续的失败节点"
    elif run.workflow_id == "pr-supervision" and run.state.value == "failed":
        action = "resume_supervision"
        reason = f"监督节点 {latest_failed.node_id} 失败；由既有监督恢复入口持锁复查后接续"
    elif run.workflow_id == "delivery" and latest_failed.node_id in {"publish", "existing"}:
        action = "resume_publish"
        reason = f"发布节点 {latest_failed.node_id} 失败；复用现有发布恢复入口"
    elif run.workflow_id == "delivery" and latest_failed.node_id == "implement":
        action = "repair_code"
        reason = "实现节点失败；恢复入口将按既有 Issue 授权重新排队实现与验证"
    else:
        action = "request_human"
        reason = f"失败节点 {latest_failed.node_id} 尚无通用安全接续契约"
    history = [
        {
            "execution_id": step.execution_id,
            "node_id": step.node_id,
            "state": step.state.value,
            "result": step.result or "unknown",
            "input_fingerprint": step.input_fingerprint,
        }
        for step in executions
    ]
    plan_facts = {
        "repo_id": repository_id,
        "issue_number": issue_number,
        "run_id": run.run_id,
        "revision": run.revision,
        "definition_digest": run.definition_digest,
        "current_commit": run.current_commit or "unknown",
        "state": run.state.value,
        "history": history,
        "action": action,
    }
    plan_id = hashlib.sha256(
        json.dumps(plan_facts, sort_keys=True, ensure_ascii=False).encode("utf-8")
    ).hexdigest()[:24]
    return {
        "repo_id": repository_id,
        "issue_number": issue_number,
        "plan_id": plan_id,
        "current_state": run.state.value,
        "trusted_progress": latest_failed.node_id if latest_failed else "unknown",
        "history": history,
        "run_id": run.run_id,
        "current_commit": run.current_commit or "unknown",
        "revision": run.revision,
        "reason": reason,
        "action": action,
        "owner": "unknown",
        "remaining_budget": "unknown",
        "impact": "恢复入口可能执行既有授权的外部写入",
        "safe": False,
        "skip_reason": "现有步骤未声明可安全批量执行契约",
    }


def failed_supervision_step(run: WorkflowRun) -> WorkflowNodeExecution | None:
    """筛选能核对的唯一失败监督节点或已确认中断的独立修复节点。"""
    if run.workflow_id != "pr-supervision":
        return None
    if not run.is_supervision_child and run.selection_source != "publication_recovery":
        return None
    store = factory.create_workflow_run_store()
    if (
        run.state == WorkflowRunState.NEEDS_RECONCILIATION
        and run.selection_source == "publication_recovery"
    ):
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
        if (
            local_supervision
            and lease is not None
            and is_local_claim(
                claim_host=claim.host,
                lease=lease,
                machine_id=current_machine_id(),
                host=socket.gethostname(),
            )
        ):
            if is_pid_alive(claim.pid):
                raise RuntimeError("本机监督进程仍在运行。")
            return record.comment_id
        if lease is None:
            if claim.host != socket.gethostname() or is_pid_alive(claim.pid):
                raise RuntimeError("无法确认原执行进程已退出。")
        elif (
            classify_remote_lease(
                updated_at=record.updated_at, lease=lease, now=datetime.now(timezone.utc)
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
        if (
            not pr
            or not pr.head_sha
            or not pr.number
            or pr.number != run.trigger_inputs.get("external_id")
            or pr.branch != branch
            or branch != run.trigger_inputs.get("pr_branch")
            or pr.head_sha != run.current_commit
            or get_current_branch(path, self.runner) != branch
            or get_head_sha(path, self.runner) != pr.head_sha
            or has_changes(path, self.runner)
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
            parent = store.get_run(str(run.trigger_inputs["parent_run_id"]))
            if (
                not parent
                or parent.workflow_id != "delivery"
                or parent.state != "failed"
                or parent.issue_number != issue.number
                or parent.repository_id != run.repository_id
                or parent.selection_source != "builtin_default"
            ):
                raise RuntimeError("无法确认监督子图所属的交付主运行。")
            entries = [
                entry
                for entry in store.list_executions(parent.run_id)
                if entry.node_id == "supervise"
                and entry.state == "failed"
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
