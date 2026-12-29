"""只允许内置交付图的本地证据校验，绝不进入修复、提交和发布分支。"""

from __future__ import annotations

import hashlib
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from backend.core.shared.interfaces.runner_recovery import IRunnerRecoveryStore
from backend.core.shared.models.agent_labels import is_human_controlled
from backend.core.shared.models.agent_runner import AppConfig, IssueSummary
from backend.core.shared.models.runner_recovery import OperationIntent, OperationState
from backend.core.shared.models.runner_recovery_operations import (
    build_operation_intent,
    operation_marker,
)
from backend.core.shared.models.workflow import WorkflowNodeExecution, matches_delivery_definition
from backend.core.use_cases import agent_runner_factory as factory
from backend.core.use_cases.active_issue_etag_poller import parse_repo_slug_from_issue_url
from backend.core.use_cases.agent_execution_request import AgentExecutionRequest
from backend.core.use_cases.agent_runner_blocked_claim import (
    _acquire_blocked_claim_lock,
    _release_blocked_claim_lock,
    worktree_claim_lock_path,
)
from backend.core.use_cases.agent_runner_commit import worktree_change_fingerprint
from backend.core.use_cases.agent_runner_git import get_head_sha
from backend.core.use_cases.agent_runner_issue_control import autopilot_hold_blocks
from backend.core.use_cases.agent_runner_validation import (
    ValidationEvidenceError,
    ensure_no_misplaced_evidence_helpers,
    ensure_validation_evidence_ready,
    resolve_issue_evidence_dir,
    validation_required,
)
from backend.core.use_cases.agent_runner_workflow import workflow_state_labels
from backend.core.use_cases.delivery_continuation import DeliveryContinuation, interrupted_delivery
from backend.core.use_cases.issue_recovery import (
    IssueRecovery,
    RecoveryPlanRuntime,
    _run_workspace,
    build_recovery_plan,
)

from backend.core.use_cases.workflow_recovery_policy import (
    recovery_contract,
    recovery_policy_for_step,
)

IMPACT = "仅复查本地证据与脚本位置，记录本地回执。无远端认领、续租、发布、源码修改或模型调用。独立验证仍待执行。"


def daemon_allowance(continuation: DeliveryContinuation) -> OperationIntent:
    """按原交付绑定自动取证额度，独立于易变的提交和证据内容。"""
    return build_operation_intent(
        repository_id=continuation.root.repository_id,
        issue_number=continuation.root.issue_number,
        operation_kind="daemon_evidence_allowance",
        target=continuation.root.run_id,
        payload_text="local_evidence_check",
    )


def _evidence_digest(path: Path, config: AppConfig, issue: IssueSummary) -> str:
    root = resolve_issue_evidence_dir(path, config, issue)
    digest = hashlib.sha256()
    if not root.resolve().is_relative_to(path.resolve()) or root.is_symlink():
        raise EvidenceRecoveryConflict("证据目录不属于当前工作树。")
    for artifact in sorted(root.rglob("*")):
        if artifact.is_symlink():
            raise EvidenceRecoveryConflict("证据文件不属于当前工作树。")
        if not artifact.is_file():
            continue
        digest.update(artifact.relative_to(root).as_posix().encode("utf-8") + b"\0")
        with artifact.open("rb") as stream:
            digest.update(hashlib.file_digest(stream, "sha256").digest())
    return digest.hexdigest()


def _check_intent(
    context: RecoveryPlanRuntime, issue: IssueSummary, repo_id: str, step: WorkflowNodeExecution
) -> OperationIntent:
    """认领可变，实际校验身份只绑定原激活、工作树、检查策略与完整材料。"""
    inputs = (
        issue.url,
        issue.title,
        issue.body,
        step.inputs["local_recovery_contract"],
        worktree_change_fingerprint(context.repo_path, context.process_runner),
        _evidence_digest(context.repo_path, context.config, issue),
    )
    return build_operation_intent(
        repository_id=repo_id,
        issue_number=issue.number,
        operation_kind="local_evidence_check",
        target=step.execution_id,
        payload_text=repr(inputs),
    )


def has_recovered_evidence(request: AgentExecutionRequest, *, require_draft: bool = False) -> bool:
    """仅在原节点重新取得执行权且全部输入仍一致时复用本地校验。"""
    step = request.resume_step
    if not request.repo_id or not step or not step.inputs.get("local_recovery_contract"):
        return False
    run = factory.create_workflow_run_store().get_run(step.run_id)
    policy = recovery_policy_for_step(run.frozen_definition, step.node_id) if run else None
    if (
        not policy
        or policy.handler != "evidence"
        or step.inputs.get("local_recovery_contract") != recovery_contract(policy, request.config)
    ):
        return False
    runtime = RecoveryPlanRuntime(request.worktree_path, request.process_runner, request.config)
    intent = _check_intent(runtime, request.issue, request.repo_id, step)
    receipt = factory.create_runner_recovery_store().get_operation(intent.operation_key)
    if not receipt or receipt.intent != intent or receipt.state != OperationState.CONFIRMED:
        return False
    if require_draft and not receipt.remote_reference:
        return False
    if receipt.remote_reference:
        draft = request.github_client.get_pull_request_context(
            request.expected_branch, require_success=True
        )
        if (
            not draft
            or draft.is_draft is not True
            or draft.head_sha != get_head_sha(request.worktree_path, request.process_runner)
            or draft.branch != request.expected_branch
            or str(draft.number) != receipt.remote_reference
        ):
            raise EvidenceRecoveryConflict("原草稿已变化，停止复用本地取证回执。")
    return True


def _verify_issue(
    recovery: IssueRecovery, continuation: DeliveryContinuation
) -> tuple[IssueSummary, int]:
    context = recovery.context
    number = continuation.root.issue_number
    issue = recovery.client.get_issue(number)
    inputs = continuation.child.trigger_inputs
    if is_human_controlled(issue.labels):
        raise RecoveryTakenOver("人工已接管，请等待交还。")
    if (
        issue.number != number
        or issue.state.lower() != "open"
        or set(issue.labels).intersection(workflow_state_labels(context.config))
        != {context.config.labels.failed}
        or autopilot_hold_blocks(repo_id=context.repo_id, issue_number=number)
        or issue.url != continuation.root.trigger_inputs.get("url")
        or issue.url != inputs.get("url")
        or issue.body != inputs.get("body")
        or issue.title != inputs.get("title")
        or not validation_required(issue.body, context.config)
    ):
        raise EvidenceRecoveryConflict("任务归属、要求或状态已变化。")
    previous = recovery.check_owner(issue)
    return issue, previous


def local_evidence_facts(
    continuation: DeliveryContinuation,
    path: Path,
    recovery: IssueRecovery,
    *,
    require_manifest: bool = False,
) -> dict[str, object]:
    """核对已冻结的能力与输入，绑定实时认领及草稿，不公开任务正文。"""
    config = recovery.context.config
    step = continuation.step
    policy = recovery_policy_for_step(continuation.child.frozen_definition, step.node_id)
    if (
        not policy
        or policy.handler != "evidence"
        or step.inputs.get("local_recovery_contract") != recovery_contract(policy, config)
        or step.inputs.get("publish_stage") != "normal"
        or not continuation.child.trigger_inputs.get("branch")
        or not continuation.expected_workspace_digest
        or not matches_delivery_definition(
            continuation.child.frozen_definition, factory.load_delivery_steps("commit")
        )
        or not matches_delivery_definition(
            continuation.root.frozen_definition, factory.load_delivery_steps("delivery")
        )
    ):
        return {}
    issue, previous = _verify_issue(recovery, continuation)
    if (
        require_manifest
        and not (resolve_issue_evidence_dir(path, config, issue) / "evidence.json").is_file()
    ):
        return {}
    branch = str(continuation.child.trigger_inputs["branch"])
    pr = recovery.client.get_pull_request_context(branch, require_success=True)
    if pr and (
        pr.is_draft is not True
        or pr.branch != branch
        or not pr.number
        or pr.head_sha != continuation.expected_head
    ):
        raise EvidenceRecoveryConflict("草稿分支或提交不一致。")
    return {
        "contract": recovery_contract(policy, config),
        "claim": previous,
        "draft": pr.number if pr else None,
        "labels": sorted(issue.labels),
        "operation": _check_intent(
            RecoveryPlanRuntime(path, recovery.runner, config),
            issue,
            recovery.context.repo_id,
            step,
        ).operation_key,
        "impact": IMPACT,
    }


class EvidenceRecoveryConflict(RuntimeError):
    """可对外显示的固定诊断，不携带远端原文或路径。"""


class RecoveryTakenOver(EvidenceRecoveryConflict):
    """持锁复查前任务已切换到人工控制。"""


def _reconcile_comments(
    store: IRunnerRecoveryStore, recovery: IssueRecovery, issue: IssueSummary
) -> None:
    repository = parse_repo_slug_from_issue_url(issue.url)
    if not repository:
        raise EvidenceRecoveryConflict("无法确认远端仓库。")
    for repo_id in sorted({repository, recovery.context.repo_id}):
        for record in store.list_unresolved_operations(f"repo:{repo_id}:issue:{issue.number}"):
            intent = record.intent
            if (
                intent.operation_kind != "issue_comment"
                or intent.target != f"repos/{repository}/issues/{issue.number}/comments"
                or record.state == OperationState.IN_FLIGHT
                or repo_id != repository
            ):
                raise EvidenceRecoveryConflict("存在未核实的外部操作，请先对账。")
            marker = operation_marker(intent.operation_key)
            entries = recovery.client.list_issue_comment_entries(
                issue.number, trusted_only=True, body_contains=marker, require_success=True
            )
            matches = [
                comment_id for comment_id, body in entries if marker in body and comment_id > 0
            ]
            if len(matches) != 1 or not store.transition_operation(
                intent.operation_key,
                [record.state],
                OperationState.CONFIRMED,
                remote_reference=str(matches[0]),
            ):
                raise EvidenceRecoveryConflict("评论回执尚未查清，停止派发。")


@dataclass(frozen=True)
class _LocalCheck:
    step: WorkflowNodeExecution
    intent: OperationIntent
    target: RecoveryPlanRuntime
    draft_number: int | None


@dataclass(frozen=True)
class EvidenceRecovery:
    """每项独立持锁并在现有恢复账本内去重。"""

    recovery: IssueRecovery
    issue_number: int
    plan_id: str
    queue_review: bool = False
    authorize: Callable[[DeliveryContinuation], None] | None = None

    def apply(self) -> str:
        """只执行一次认证的本地校验，未知结果不得重复派发。"""
        context = self.recovery.context
        store = factory.create_workflow_run_store()
        runtime = RecoveryPlanRuntime(
            context.repo_path,
            self.recovery.runner,
            context.config,
            self.recovery.client,
            queue_review=self.queue_review,
            require_manifest=self.authorize is not None,
        )
        with self.recovery.client.issue_supervision_lock(self.issue_number) as owned:
            if not owned:
                raise EvidenceRecoveryConflict("任务正由其他执行者持有。")
            root = store.latest_issue_workflow(context.repo_id, self.issue_number)
            continuation = interrupted_delivery(store, root) if root else None
            workspace = _run_workspace(continuation.child, runtime) if continuation else None
            if not continuation or not workspace:
                raise EvidenceRecoveryConflict("原取证节点已不可用。")
            path = workspace[0]
            lock = worktree_claim_lock_path(path)
            _acquire_blocked_claim_lock(lock, self.issue_number)
            try:
                issue, previous = _verify_issue(self.recovery, continuation)
                ledger = factory.create_runner_recovery_store()
                _reconcile_comments(ledger, self.recovery, issue)
                fresh = build_recovery_plan(store, context.repo_id, self.issue_number, runtime)
                if (
                    fresh["plan_id"] != self.plan_id
                    or not (fresh["safe"] or self.queue_review and fresh.get("queue_review"))
                    or fresh.get("claim_id") != previous
                ):
                    raise EvidenceRecoveryConflict("持锁复查发现计划已变化。")
                target = RecoveryPlanRuntime(path, self.recovery.runner, context.config)
                intent = _check_intent(target, issue, context.repo_id, continuation.step)
                if fresh.get("operation_key") != intent.operation_key:
                    raise EvidenceRecoveryConflict("证据输入已变化。")
                if self.authorize is not None:
                    if self.queue_review or ledger.get_operation(intent.operation_key) is not None:
                        raise EvidenceRecoveryConflict("本次校验已有记录或包含额外派发。")
                    evidence = resolve_issue_evidence_dir(path, context.config, issue)
                    if not (evidence / "evidence.json").is_file():
                        raise EvidenceRecoveryConflict("等待本地证据清单。")
                    self.authorize(continuation)
                    # 同一次交付只允许一次自动本地取证。版本、重启与材料变化不能刷新额度。
                    allowance = daemon_allowance(continuation)
                    if ledger.begin_operation(
                        allowance
                    ).state != OperationState.PENDING or not ledger.transition_operation(
                        allowance.operation_key,
                        [OperationState.PENDING],
                        OperationState.CONFIRMED,
                        remote_reference=intent.operation_key,
                    ):
                        raise EvidenceRecoveryConflict("本轮自动取证额度已耗尽。")
                detail = self._check(
                    ledger,
                    issue,
                    _LocalCheck(continuation.step, intent, target, fresh.get("draft_number")),
                )
                if self.queue_review:
                    confirmed = build_recovery_plan(
                        store, context.repo_id, self.issue_number, runtime
                    )
                    if confirmed["plan_id"] != self.plan_id:
                        raise EvidenceRecoveryConflict("取证后任务事实发生变化，停止交接。")
                    self.recovery.recover_running(issue, expected_claim=previous)
                    return detail + "已交回原工作流，等待 Runner 认领送审。"
                return detail
            finally:
                _release_blocked_claim_lock(lock)

    def _check(
        self,
        ledger: IRunnerRecoveryStore,
        issue: IssueSummary,
        operation: _LocalCheck,
    ) -> str:
        context = self.recovery.context
        target = operation.target
        path = target.repo_path
        step, intent = operation.step, operation.intent
        receipt = ledger.begin_operation(intent)
        if receipt.state == OperationState.CONFIRMED:
            expected = str(operation.draft_number) if operation.draft_number else None
            if receipt.intent != intent or receipt.remote_reference != expected:
                raise EvidenceRecoveryConflict("取证回执与当前草稿不一致，请重新核对。")
            return "已读取上次本地校验回执，未重复执行。独立验证仍待执行。"
        if not ledger.transition_operation(
            intent.operation_key, [OperationState.PENDING], OperationState.IN_FLIGHT
        ):
            raise EvidenceRecoveryConflict("上次取证失败或结果未知，请先核对。")
        try:
            ensure_validation_evidence_ready(issue, path, context.config, self.recovery.runner)
            ensure_no_misplaced_evidence_helpers(path, context.config, self.recovery.runner)
        except ValidationEvidenceError as exc:
            ledger.transition_operation(
                intent.operation_key, [OperationState.IN_FLIGHT], OperationState.REJECTED
            )
            raise EvidenceRecoveryConflict("证据校验未通过，未调用实现器。") from exc
        if intent != _check_intent(target, issue, context.repo_id, step):
            ledger.transition_operation(
                intent.operation_key, [OperationState.IN_FLIGHT], OperationState.REJECTED
            )
            raise EvidenceRecoveryConflict("校验期间输入已变化。")
        if not ledger.transition_operation(
            intent.operation_key,
            [OperationState.IN_FLIGHT],
            OperationState.CONFIRMED,
            remote_reference=str(operation.draft_number) if operation.draft_number else None,
        ):
            raise EvidenceRecoveryConflict("证据回执状态不明，请先核对。")
        return "已复查本地证据，独立验证仍待执行。"
