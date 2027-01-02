"""在原交付节点消费已持久化的监督回执，不重发外部请求。"""

from __future__ import annotations

from dataclasses import dataclass

from backend.core.shared.interfaces.workflow import IWorkflowRunStore
from backend.core.shared.models.agent_labels import is_human_controlled
from backend.core.shared.models.workflow import WorkflowRun
from backend.core.use_cases import agent_runner_factory as factory
from backend.core.use_cases.agent_runner_issue_control import autopilot_hold_blocks
from backend.core.use_cases.agent_runner_workflow import workflow_state_labels
from backend.core.use_cases.delivery_continuation import _interrupted_step
from backend.core.use_cases.issue_recovery import IssueRecovery
from backend.core.use_cases.recover_publish import resolve_existing_worktree


@dataclass(frozen=True)
class SupervisionReceipt:
    """只允许接回当前工单、当前轮次的同一条监督结果。"""

    recovery: IssueRecovery
    store: IWorkflowRunStore
    parent: WorkflowRun

    def reconcile(self) -> bool:
        """在工单锁及父子运行认领下重读归属，最多推进一个父节点。

        Returns:
            是否发现须保留在交付图内的监督入口。
        """
        parent, store = self.parent, self.store
        number = parent.issue_number
        if not number or parent.workflow_id != "delivery":
            return False
        entry = _interrupted_step(store, parent)
        if not entry or entry.node_id != "supervise":
            return False
        context = self.recovery.context
        if context.config.daemon.recovery_mode != "safe":
            return True
        child = store.latest_issue_workflow(context.repo_id, number)
        if not (
            child
            and child.is_supervision_child
            and child.repository_id == parent.repository_id == context.repo_id
            and child.trigger_inputs.get("parent_run_id") == parent.run_id
            and child.trigger_inputs.get("issue_number") == number
            and child.run_id == entry.inputs.get("supervision_run_id")
            and child.state in {"waiting", "succeeded", "failed", "cancelled"}
            and child.current_commit
            and any(
                node.id == entry.node_id and node.capability == "delivery.supervise"
                for node in parent.frozen_definition.nodes
            )
        ):
            return True
        with self.recovery.client.issue_supervision_lock(number) as locked:
            if not locked:
                return True
            claimed = child.state != "cancelled"
            if claimed and not store.claim_run(child.run_id):
                return True
            try:
                self._consume(number, child, entry.execution_id)
            finally:
                if claimed:
                    store.release_run(child.run_id)
        return True

    def _consume(self, number: int, child: WorkflowRun, execution_id: str) -> None:
        recovery, store, parent = self.recovery, self.store, self.parent
        context, client = recovery.context, recovery.client
        issue = client.get_issue(number)
        previous = recovery.check_owner(issue)
        path = resolve_existing_worktree(context.repo_path, issue, context.config, recovery.runner)

        def verify() -> None:
            fresh = client.get_issue(number)
            labels = context.config.labels
            allowed = {labels.supervising}
            if child.state == "succeeded":
                allowed.add(labels.review)
            elif child.state in {"failed", "cancelled"}:
                allowed.update({labels.failed, labels.blocked})
            current = set(fresh.labels).intersection(workflow_state_labels(context.config))
            if (
                is_human_controlled(fresh.labels)
                or len(current) != 1
                or not current <= allowed
                or autopilot_hold_blocks(repo_id=context.repo_id, issue_number=number)
                or recovery.check_owner(fresh) != previous
                or store.latest_issue_workflow(context.repo_id, number) != child
                or store.get_run(parent.run_id) != parent
            ):
                raise RuntimeError("认领、运行或人工控制状态已变化，保留原监督记录。")
            recovery.verify_receipt_target(fresh, child, path)

        runtime = factory.WorkflowRuntimeContext(
            repository_id=context.repo_id,
            repository_root=context.repo_path,
            issue=issue,
            config=context.config,
            github_client=client,
            process_runner=recovery.runner,
            supervision_locked=True,
            recovered_execution_id=execution_id,
        )

        def reconnect() -> None:
            verify()
            entry = _interrupted_step(store, parent)
            if (
                not entry
                or entry.execution_id != execution_id
                or entry.inputs.get("supervision_run_id") != child.run_id
            ):
                raise RuntimeError("监督入口已变更。")
            store.retry_failed_steps([entry])

        from backend.core.use_cases.agent_runner_blocked_claim import (
            _acquire_blocked_claim_lock,
            _release_blocked_claim_lock,
            worktree_claim_lock_path,
        )

        lock_path = worktree_claim_lock_path(path)
        _acquire_blocked_claim_lock(lock_path, number)
        try:
            factory.create_workflow_execution_service(runtime, store=store).process_run(
                parent.run_id, path, max_nodes=1, before_dispatch=reconnect
            )
        finally:
            _release_blocked_claim_lock(lock_path)
