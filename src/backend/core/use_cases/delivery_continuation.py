"""从持久交付图识别原节点。仅在运行权、工作树和冻结输入均核实后接续。"""

from __future__ import annotations

from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path
from threading import Lock

from backend.core.shared.interfaces.workflow import IWorkflowRunStore
from backend.core.shared.models.agent_runner import AppConfig, IssueSummary
from backend.core.shared.models.publish_stage import PublishStage
from backend.core.shared.models.workflow import (
    WorkflowDefinition,
    WorkflowNodeExecution,
    WorkflowRun,
    WorkflowRunState,
    matches_delivery_definition,
)
from backend.core.use_cases.agent_execution_request import AgentExecutionRequest
from backend.core.use_cases.agent_runner_commit import worktree_change_fingerprint
from backend.core.use_cases.agent_runner_git import get_current_branch, get_head_sha, has_changes
from backend.core.use_cases.agent_runner_session_store import load_agent_session_record
from backend.core.use_cases.issue_workspace import has_issue_workspace_binding
from backend.core.use_cases.publication_continuation import (
    PublicationReceipt,
    confirm_publication,
    verified_source,
)
from backend.core.use_cases.workflow_execution import WorkflowOutcomeUnknownError
from backend.core.use_cases.workflow_recovery_policy import (
    CHILD_BINDINGS,
    interruption_policy,
    recovery_policy_for_step,
)

_CONTINUATION_STORE_INIT = Lock()
ORPHANED_DELIVERY = "原执行进程已退出，请核对工作树及远端操作。"


def workspace_identity(path: Path) -> str:
    """核对同一工作树，不将本机绝对路径带入运行历史。"""
    return sha256(str(path.resolve()).encode("utf-8")).hexdigest()


def execution_identity(request: AgentExecutionRequest) -> str:
    """仅持久化模型选择与检查命令的摘要，避免在节点详情暴露命令参数。"""
    settings = (request.model_selection, request.config.runner.verification_commands)
    return sha256(repr(settings).encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class DeliveryContinuation:
    """唯一仍在途的交付入口与关联子图，两个节点必须同时保留身份。"""

    root: WorkflowRun
    entry: WorkflowNodeExecution
    child: WorkflowRun
    step: WorkflowNodeExecution
    interruptions: int
    expected_head: str
    expected_workspace_digest: str | None = None
    source: WorkflowRun | None = None

    @property
    def resumes_publication(self) -> bool:
        """是否从已验证的上游子图恢复发布现场。"""
        return self.source is not None

    @property
    def resumes_evidence(self) -> bool:
        """按冻结图中的能力确定局部处理器，不凭节点名派发。"""
        policy = recovery_policy_for_step(self.child.frozen_definition, self.step.node_id)
        return policy is not None and policy.handler == "evidence"

    def matches_commit(self, current: WorkflowDefinition) -> bool:
        """仅接受可验证的旧图，结果未明的自主写入不重新派发。"""
        action = self.step.inputs.get("repair_action")
        if action is not None and (action != "retry" or self.step.node_id != "implement"):
            return False
        return matches_delivery_definition(self.child.frozen_definition, current)

    def validate_claim(
        self, fresh: IssueSummary, config: AppConfig, publish_stage: PublishStage
    ) -> None:
        """认领前确认工单仍可领取且原图未被替换。"""
        from backend.core.use_cases.agent_runner_factory import (
            create_workflow_run_store,
            load_delivery_steps,
        )

        store = create_workflow_run_store()
        binding = child_binding(self.root, self.entry)
        if (
            not binding
            or config.labels.ready not in fresh.labels
            or config.labels.running in fresh.labels
            or not self.matches_commit(load_delivery_steps(binding[1]))
            or store.latest_issue_workflow(self.root.repository_id, fresh.number) != self.root
            or interrupted_delivery(store, self.root) != self
            or publish_stage != PublishStage.NORMAL
        ):
            raise WorkflowOutcomeUnknownError("工单已被接管或交付定义发生变化。")

    def validate_workspace(self, request: AgentExecutionRequest) -> PublicationReceipt | None:
        """恢复前及重新认领后都核对原分支、提交、档位、执行器和会话。"""
        inputs = self.step.inputs
        path = request.worktree_path
        identity = (self.source or self.child).trigger_inputs
        proof = interruption_policy(self.child.frozen_definition, self.step.node_id).proof
        if (
            max(
                self.interruptions,
                int(inputs["recovery_attempts_used" if self.source else "recovery_attempt"]),
            )
            > request.config.runner.max_recovery_attempts
            or not self.child.current_commit
            or request.before_sha != self.child.current_commit
            or not request.expected_branch
            or request.expected_branch != identity.get("branch")
            or get_current_branch(path, request.process_runner) != request.expected_branch
            or get_head_sha(path, request.process_runner) != self.expected_head
            or request.publish_stage.value != inputs.get("publish_stage")
            or request.selected_agent != identity.get("agent")
            or workspace_identity(path) != identity.get("worktree")
            or execution_identity(request) != identity.get("execution_identity")
            or request.issue.title != identity.get("title")
            or request.issue.url != self.root.trigger_inputs.get("url")
            or request.issue.body != identity.get("body")
            or request.issue.state.upper() != "OPEN"
        ):
            raise WorkflowOutcomeUnknownError(
                "交付身份、分支、提交或档位已变化，保留原节点待核对。"
            )
        if proof == "workspace":
            # 原节点接续不会再经过准备节点，重新认领前后都须按原发布材料核对现场。
            from backend.core.use_cases.issue_prd_publication import ensure_published_materials
            from backend.core.use_cases.issue_prd_resume import PublicationReuse

            base = request.config.worktree.base_branch or request.config.git.base_branch
            try:
                ensure_published_materials(
                    request.issue,
                    path,
                    request.process_runner,
                    reuse=PublicationReuse(f"refs/remotes/{request.config.git.remote}/{base}"),
                )
            except ValueError as exc:
                raise WorkflowOutcomeUnknownError("原发布材料已变化，保留工作树待核对。") from exc
        if inputs.get("repair_action") is not None:
            from backend.core.use_cases.prd_repair import restore_executor_retry

            if request.resume_step != self.step:
                raise WorkflowOutcomeUnknownError("原返工节点不匹配。")
            restore_executor_retry(request)
        if self.resumes_publication:
            return confirm_publication(request, self.step)
        if proof in {"digest", "checked_digest"}:
            expected = (
                self.expected_workspace_digest
                if proof == "checked_digest"
                else inputs.get("worktree_digest")
            )
            if expected != worktree_change_fingerprint(path, request.process_runner):
                raise WorkflowOutcomeUnknownError("检查输入已变化，保留原节点待核对。")
        elif self.resumes_evidence:
            if int(inputs["recovery_attempt"]) >= int(inputs["max_recovery_attempts"]):
                from backend.core.use_cases.recovery_evidence import has_recovered_evidence

                if not has_recovered_evidence(request, require_draft=True):
                    raise WorkflowOutcomeUnknownError("已耗尽修复额度，缺少同版草稿与取证回执。")
            if (
                not self.expected_workspace_digest
                or self.expected_workspace_digest
                != worktree_change_fingerprint(path, request.process_runner)
            ):
                raise WorkflowOutcomeUnknownError("检查通过后工作树内容已变化，保留原节点待核对。")
        elif proof == "verified_input":
            if (
                not inputs.get("commit_sha")
                or inputs.get("reexecute_evidence") != request.config.validation.reexecute_commands
                or inputs.get("independent_review") is not True
                or has_changes(path, request.process_runner)
            ):
                raise WorkflowOutcomeUnknownError("验证目标缺少已确认提交或存在未提交修改。")
        elif proof == "workspace" and not request.latest_implementation_session():
            # 没有本轮会话时只允许在双向绑定的原工作树接手，不借用其他任务的记录。
            session = load_agent_session_record(path, request.selected_agent)
            if session and (
                session.issue_number != request.issue.number
                or session.agent_name != request.selected_agent
            ):
                raise WorkflowOutcomeUnknownError("会话归属不符，保留原节点待核对。")
            if not has_issue_workspace_binding(path, request.issue, request.expected_branch):
                raise WorkflowOutcomeUnknownError("缺少原会话及可信工作树绑定，保留原节点待核对。")


def _confirmed_head(
    store: IWorkflowRunStore, child: WorkflowRun, step: WorkflowNodeExecution
) -> str | None:
    """区分图启动基线和已提交的修复起点，只信任同一子图中相互印证的记录。"""
    if step.node_id == "verifier":
        target = step.inputs.get("commit_sha")
        return target if isinstance(target, str) else None

    # 复验退回后可能又经历数轮检查失败，只采信最近一次提交与紧随的复验。
    history = store.list_executions(child.run_id)
    if not history or history[-1] != step:
        return None
    for index in range(len(history) - 2, -1, -1):
        verifier = history[index]
        if verifier.node_id == "commit" and verifier.result == "passed":
            return None  # 提交没有配对的复验记录，不能退回启动基线。
        if verifier.node_id != "verifier":
            continue
        if index == 0:
            return None
        commit = history[index - 1]
        sha = commit.outputs.get("commit_sha")
        previous_round = commit.inputs.get("recovery_attempt")
        if (
            commit.node_id != "commit"
            or commit.state != "succeeded"
            or commit.result != "passed"
            or not isinstance(sha, str)
            or verifier.state != "succeeded"
            or verifier.result != "retry"
            or verifier.inputs.get("commit_sha") != sha
            or type(previous_round) is not int
            or verifier.inputs.get("recovery_attempt") != previous_round
            or not 0 <= previous_round < step.inputs["recovery_attempt"]
        ):
            return None
        return sha
    return child.current_commit


def _interrupted_step(store: IWorkflowRunStore, run: WorkflowRun) -> WorkflowNodeExecution | None:
    """只接受确认原进程退出的唯一在途尝试，不重放人工停止及结果不明的写入。"""
    if run.state != "needs_reconciliation" or run.selection_source != "builtin_default":
        return None
    unfinished = [
        step
        for step in store.list_executions(run.run_id)
        if step.state in {"pending", "waiting", "needs_reconciliation", "running"}
    ]
    if len(unfinished) != 1:
        return None
    step = unfinished[0]
    if (
        step.state != "needs_reconciliation"
        or (step.checkpoint or {}).get("reconciliation_reason") != ORPHANED_DELIVERY
    ):
        return None
    attempts = [
        attempt
        for attempt in store.list_attempts(run.run_id)
        if attempt.execution_id == step.execution_id
    ]
    if (
        not attempts
        or attempts[-1].state != "unknown"
        or attempts[-1].error_summary != ORPHANED_DELIVERY
    ):
        return None
    return step


def delivery_commit_child(
    store: IWorkflowRunStore, root: WorkflowRun, entry: WorkflowNodeExecution
) -> WorkflowRun | None:
    """按父激活定位唯一提交图，只排除已完成的内置只读诊断。"""
    child_ids = store.workflow_children([root.run_id]).get(
        (root.repository_id, root.issue_number, root.run_id), []
    )
    matched = None
    for child_id in child_ids:
        child = store.get_run(child_id)
        if (
            child is None
            or child.repository_id != root.repository_id
            or child.trigger_inputs.get("parent_run_id") != root.run_id
            or child.trigger_inputs.get("issue_number") != root.issue_number
            or child.trigger_inputs.get("parent_execution_id") != entry.execution_id
        ):
            return None
        if (
            child.workflow_id == "diagnosis"
            and child.state == "succeeded"
            and child.selection_source == "builtin_default"
        ):
            continue
        if child.workflow_id != "commit-stages" or matched is not None:
            return None
        matched = child
    return matched


def child_binding(root: WorkflowRun, entry: WorkflowNodeExecution) -> tuple[str, str] | None:
    """从主图冻结能力取得允许的子图及其安装包定义。"""
    nodes = [node for node in root.frozen_definition.nodes if node.id == entry.node_id]
    return CHILD_BINDINGS.get(nodes[0].capability) if len(nodes) == 1 else None


def pending_child(
    store: IWorkflowRunStore, root: WorkflowRun, entry: WorkflowNodeExecution
) -> WorkflowRun | None:
    """诊断和接续共用同一父激活的唯一活动子图，不能跨 Issue 配对。"""
    binding = child_binding(root, entry)
    if not binding:
        return None
    children = [
        child
        for child in store.list_active_runs(root.repository_id)
        if child.trigger_inputs.get("parent_run_id") == root.run_id
    ]
    if len(children) != 1:
        return None
    child = children[0]
    if (
        child.workflow_id != binding[0]
        or child.repository_id != root.repository_id
        or child.selection_source != "builtin_default"
        or child.issue_number is not None
        or child.trigger_inputs.get("issue_number") != root.issue_number
        or child.trigger_inputs.get("parent_execution_id") != entry.execution_id
    ):
        return None
    return child


def interrupted_delivery(
    store: IWorkflowRunStore, root: WorkflowRun
) -> DeliveryContinuation | None:
    """将主图原激活和唯一活跃子图配对，不按工单号猜测所属调用。"""
    if root.workflow_id != "delivery" or not root.issue_number:
        return None
    entry = _interrupted_step(store, root)
    failed_evidence_resume = False
    if (
        entry is None
        and root.state in {WorkflowRunState.FAILED, WorkflowRunState.NEEDS_RECONCILIATION}
        and root.selection_source == "builtin_default"
    ):
        root_history = list(store.list_executions(root.run_id))
        latest_by_node: dict[str, WorkflowNodeExecution] = {}
        for candidate in root_history:
            latest_by_node[candidate.node_id] = candidate
        parent_step = latest_by_node.get("implement")
        unresolved = [
            candidate
            for candidate in latest_by_node.values()
            if candidate.state in {"pending", "waiting", "running", "needs_reconciliation"}
        ]
        failed = [candidate for candidate in latest_by_node.values() if candidate.state == "failed"]
        if (
            root_history
            and root_history[-1].node_id == "implement"
            and parent_step is not None
            and (
                (
                    root.state == WorkflowRunState.FAILED
                    and parent_step.state == "failed"
                    and len(failed) == 1
                    and not unresolved
                )
                or (
                    root.state == WorkflowRunState.NEEDS_RECONCILIATION
                    and parent_step.state == "needs_reconciliation"
                    and unresolved == [parent_step]
                )
            )
        ):
            entry = parent_step
            failed_evidence_resume = True
    if not entry:
        return None
    child = (
        delivery_commit_child(store, root, entry)
        if failed_evidence_resume
        else pending_child(store, root, entry)
    )
    if child is None or child.issue_number is not None:
        return None
    expected_workspace_digest = None
    checked_head = None
    source = None
    if failed_evidence_resume:
        if (
            entry.state == "needs_reconciliation"
            and (entry.checkpoint or {}).get("reconciliation_reason")
            != f"工作流 {child.run_id} 尚未完成，请核对工作树和发布结果。"
        ):
            return None
        if child.state != WorkflowRunState.FAILED:
            return None
        history = list(store.list_executions(child.run_id))
        latest_by_node: dict[str, WorkflowNodeExecution] = {}
        for candidate in history:
            latest_by_node[candidate.node_id] = candidate
        step = history[-1] if history else None
        check = latest_by_node.get("check")
        failed = [candidate for candidate in latest_by_node.values() if candidate.state == "failed"]
        unresolved = [
            candidate
            for candidate in latest_by_node.values()
            if candidate.state in {"pending", "waiting", "running", "needs_reconciliation"}
        ]
        if (
            not history
            or step is None
            or recovery_policy_for_step(child.frozen_definition, step.node_id) is None
            or step.state != "failed"
            or step.result != "failed"
            or len(failed) != 1
            or failed[0] != step
            or unresolved
            or check is None
            or check.state != "succeeded"
            or not isinstance(check.inputs.get("worktree_digest"), str)
        ):
            return None
        expected_workspace_digest = str(check.inputs["worktree_digest"])
        checked_head = check.inputs.get("checked_head")
        if checked_head and (
            not isinstance(checked_head, str)
            or check.inputs.get("recovery_attempt") != step.inputs.get("recovery_attempt")
        ):
            return None
    else:
        step = _interrupted_step(store, child)
        if not step or not interruption_policy(child.frozen_definition, step.node_id).can_continue:
            return None
    proof = interruption_policy(child.frozen_definition, step.node_id).proof
    if proof == "published_session":
        source = verified_source(store, root, child, step)
        if source is None:
            return None
        checked_head = child.current_commit
    elif not child.trigger_inputs.get("worktree"):
        return None
    recovery = step.inputs.get("recovery_attempts_used" if source else "recovery_attempt")
    maximum = step.inputs.get("max_recovery_attempts")
    if type(recovery) is not int or type(maximum) is not int or not 0 <= recovery <= maximum:
        return None
    # 取证复查不消耗实现额度，原轮次仍传入提交图，禁止重新分配修复次数。
    if (
        failed_evidence_resume
        and recovery == maximum
        and not step.inputs.get("local_recovery_contract")
    ):
        return None
    if proof == "verified_input" and not (step.checkpoint or {}).get("verification_ready"):
        return None
    interruptions = sum(
        attempt.state == "unknown" and attempt.error_summary == ORPHANED_DELIVERY
        for attempt in store.list_attempts(child.run_id)
    )
    # 进程退出沿用原激活，不能占用产品返工轮次。两种计数分别受冻结上限约束。
    interruption_limit = step.inputs.get("max_interruptions", maximum)
    if type(interruption_limit) is not int or interruptions > interruption_limit:
        return None
    expected_head = checked_head or _confirmed_head(store, child, step)
    if not expected_head:
        return None
    if proof == "checked_digest":
        # PRD 收尾可能修改现场，仅允许承接紧邻且同轮通过的检查，并在认领前后复核。
        history = store.list_executions(child.run_id)
        if len(history) < 2 or history[-1] != step:
            return None
        checked = history[-2]
        expected_workspace_digest = checked.inputs.get("worktree_digest")
        if (
            checked.node_id != "check"
            or checked.state != "succeeded"
            or checked.result != "passed"
            or checked.inputs.get("recovery_attempt") != recovery
            or not isinstance(expected_workspace_digest, str)
            or not expected_workspace_digest
        ):
            return None
    return DeliveryContinuation(
        root, entry, child, step, interruptions, expected_head, expected_workspace_digest, source
    )


def continuation_agent(repo_id: str, issue: IssueSummary, agent: str) -> str:
    """自动调度时沿用中断节点的执行器，显式改派仍交给原有校验处理。

    Args:
        repo_id: 当前仓库标识。
        issue: 本轮候选工单。
        agent: 调用方指定的执行器或 auto。

    Returns:
        原交付执行器，或未改变的调度参数。
    """
    if agent != "auto" or not repo_id or issue.explicit_executor_overrides:
        return agent
    from backend.core.use_cases.agent_runner_factory import create_workflow_run_store

    # 首次打开会建表并启用 WAL，仅串行化初始化，查询和执行仍可并行。
    with _CONTINUATION_STORE_INIT:
        store = create_workflow_run_store()
    root = store.latest_issue_workflow(repo_id, issue.number)
    if (
        not root
        or root.state != "needs_reconciliation"
        or root.trigger_inputs.get("url") != issue.url
    ):
        return agent
    continuation = interrupted_delivery(store, root)
    if not continuation:
        return agent
    identity = (continuation.source or continuation.child).trigger_inputs
    recorded = identity.get("agent")
    return recorded if isinstance(recorded, str) and recorded else agent
