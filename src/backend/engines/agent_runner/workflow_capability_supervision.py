"""把 PR 讨论等待、CI 监控与监督修复能力从执行器中拆出。"""

from __future__ import annotations

import dataclasses
from collections.abc import Iterator
from contextlib import contextmanager, nullcontext
from datetime import UTC, datetime, timedelta
from pathlib import Path

from backend.core.shared.models.agent_labels import is_human_controlled
from backend.core.shared.models.agent_runner import AppConfig, FindingDetail, IssueSummary
from backend.core.use_cases.agent_runner_agent_selection import resolve_supervisor_agent
from backend.core.use_cases.agent_runner_events import needs_ci_recheck, parse_latest_event_marker
from backend.core.use_cases.agent_runner_git import get_current_branch
from backend.core.use_cases.agent_runner_issue_control import autopilot_hold_blocks
from backend.core.use_cases.agent_runner_workflow import transition_issue_workflow_state
from backend.core.use_cases.backlog_ci_delivery import REBASE_ACTIONS
from backend.core.use_cases.issue_workspace import resolve_issue_branch
from backend.core.use_cases.lifecycle_agent_resolution import attach_prd_lifecycle_overrides
from backend.core.use_cases.pr_supervision_nodes import (
    DECISION_APPROVED,
    DECISION_BLOCKED,
    DECISION_FAILED,
    DECISION_REBASE,
    DECISION_REPAIR_CI,
    DECISION_REPAIR_REVIEW,
    DECISION_RESOLVE_CONFLICT,
    DECISION_WAIT_FOR_CHECKS,
    PrSupervisionDecision,
    evaluate_pr_supervision_once,
    execute_pr_rework_once,
)
from backend.core.use_cases.pr_supervisor_messages import (
    build_rebase_repair_complete_comment,
    build_supervisor_result_comment,
)
from backend.core.use_cases.run_agent_once import get_head_sha, has_changes
from backend.core.use_cases.workflow_execution import (
    WorkflowExecutionContext,
    WorkflowExecutionOutcome,
    WorkflowOutcomeUnknownError,
)
from backend.engines.agent_runner.workflow_runtime import (
    WorkflowRuntimeContext,
    is_unknown_workflow_write,
)


class WorkflowSupervisionMixin:
    """在既有 Issue 运行依赖上实现 PR 等待、监控、监督与修复节点。"""

    _runtime: WorkflowRuntimeContext

    def _wait_for_discussion(self, context: WorkflowExecutionContext) -> WorkflowExecutionOutcome:
        """等待 Issue 获得现有 deliberate 标签，并持久保存评论游标。"""
        issue = self._runtime.github_client.get_issue(self._runtime.issue.number)
        labels = self._runtime.config.labels
        wait_for_rework = context.node.parameters.get("marker") == "rework_prd"
        marker = labels.rework_prd if wait_for_rework else labels.deliberate
        comments = self._runtime.github_client.list_issue_comments(
            issue.number, require_success=True
        )
        if marker in issue.labels and (
            not wait_for_rework or labels.deliberate not in issue.labels
        ):
            return WorkflowExecutionOutcome(
                result="marked",
                outputs={
                    "comment_count": len(comments),
                    "comments": comments,
                    "discussion": context.inputs.get("discussion"),
                    "marker": marker,
                },
            )
        now = datetime.now(UTC)
        return WorkflowExecutionOutcome(
            result="waiting",
            outputs={
                "comment_count": len(comments),
                "marker": marker,
            },
            state="waiting",
            checkpoint={"issue_number": issue.number, "comment_count": len(comments)},
            resume_after=(now + timedelta(seconds=30)).isoformat(),
            deadline=(now + timedelta(days=30)).isoformat(),
        )

    def _resume_published_pr(self, context: WorkflowExecutionContext) -> WorkflowExecutionOutcome:
        """只允许由已验证的发布交接入口或其冻结快照恢复监督。"""
        runtime = self._runtime
        if (
            context.run.selection_source != "publication_recovery"
            and not context.run.is_supervision_child
        ):
            raise ValueError("只有已发布 PR 的恢复入口可发起监督交接。")
        issue = runtime.issue
        pr = runtime.published_pr or runtime.github_client.get_pull_request_context_by_number(
            context.run.trigger_inputs["external_id"], require_success=True
        )
        if (
            pr is None
            or pr.head_sha != context.run.current_commit
            or pr.branch != context.run.trigger_inputs["pr_branch"]
        ):
            raise WorkflowOutcomeUnknownError("交接 PR 与已确认的提交或分支不一致。")
        if runtime.config.labels.supervising not in issue.labels:
            transition_issue_workflow_state(
                runtime.github_client,
                issue.number,
                runtime.config,
                runtime.config.labels.supervising,
            )
        marker = parse_latest_event_marker(
            runtime.github_client.list_issue_comments(issue.number, require_success=True)
        )
        if needs_ci_recheck(marker, pr.head_sha, pr.checks_state) and self._has_downstream_edge(
            context, "unchanged_success"
        ):
            return WorkflowExecutionOutcome(result="unchanged_success", outputs={})
        return WorkflowExecutionOutcome(result="confirmed", outputs={})

    def _request_human_input(self, context: WorkflowExecutionContext) -> WorkflowExecutionOutcome:
        """在监督锁内核对提交与接管状态，记录交接原因并停止自动执行。"""
        runtime = self._runtime
        client = runtime.github_client
        config = runtime.config
        head_sha = context.inputs["head_sha"]
        if not head_sha or (context.run.current_commit and head_sha != context.run.current_commit):
            raise WorkflowOutcomeUnknownError("人工交接的审查提交与工作流不一致。")
        with self._supervision_scope(config) as issue:
            current = client.get_issue(issue.number)
            pr = client.get_pull_request_context_by_number(
                context.inputs["external_id"], require_success=True
            )
            if not pr or pr.head_sha != head_sha:
                raise WorkflowOutcomeUnknownError("人工交接前 PR 提交或检查状态已变化。")
            if (
                current.state.lower() != "open"
                or is_human_controlled(current.labels)
                or config.labels.supervising not in current.labels
                or autopilot_hold_blocks(repo_id=runtime.repository_id, issue_number=issue.number)
            ):
                raise WorkflowOutcomeUnknownError("工单已退出自动监督，停止写入人工交接。")
            comments = client.list_issue_comments(issue.number, require_success=True)
            marker = parse_latest_event_marker(comments)
            if (
                not marker
                or marker.phase != "post_pr_supervisor"
                or marker.checks_state != pr.checks_state
                or marker.head_sha != head_sha
                or marker.action
                not in {"wait_for_checks", "ci_recheck_waiting", "request_human_input"}
            ):
                raise WorkflowOutcomeUnknownError("监督记录已变化，需要核对人工交接。")
            summary = str(context.node.parameters["reason"]) + str(context.inputs["summary"] or "")
            if marker.action != "request_human_input":
                client.comment_issue(
                    issue.number,
                    build_supervisor_result_comment(
                        action="request_human_input",
                        supervisor="workflow",
                        summary=summary,
                        findings_counts={},
                        verification_status="",
                        head_sha=head_sha,
                        cycle=marker.cycle,
                        checks_state=marker.checks_state,
                    ),
                )
            transition_issue_workflow_state(client, issue.number, config, config.labels.blocked)
        return WorkflowExecutionOutcome(result="blocked", outputs={"summary": summary})

    def _monitor_pull_request(self, context: WorkflowExecutionContext) -> WorkflowExecutionOutcome:
        """查询 checkpoint 中同一个 PR，并将处理中状态延迟到下次轮询。"""
        checkpoint = context.execution.checkpoint or {}
        external_id = context.inputs.get("external_id") or checkpoint.get("external_id")
        if not isinstance(external_id, (str, int)):
            raise ValueError("runner.monitor_ci 需要 external_id PR 编号。")
        pr_number = int(external_id)
        published = self._runtime.published_pr
        # 刚在锁内判定等待时先交还调度权，不能在同一次推进中重复监督。
        defer_poll = (
            published is not None
            and not checkpoint
            and published.head_sha == context.run.current_commit
        )
        pull_request = (
            published
            if defer_poll
            else self._runtime.github_client.get_pull_request_context_by_number(
                pr_number, require_success=True
            )
        )
        if pull_request is None:
            raise WorkflowOutcomeUnknownError(f"无法确认 PR #{pr_number}，请核对现有发布记录。")
        expected_head = checkpoint.get("target_commit") or context.run.current_commit
        if expected_head and pull_request.head_sha != expected_head:
            raise WorkflowOutcomeUnknownError(
                f"PR #{pr_number} 的 HEAD 已变化，无法将检查结果用于原提交，请核对。"
            )
        checks_state = (pull_request.checks_state or "pending").lower()
        outputs: dict[str, object] = {
            "external_id": pr_number,
            "head_sha": pull_request.head_sha,
            "checks_state": checks_state,
            "checks_summary": list(pull_request.checks_summary),
            "builder_agent": context.inputs.get("builder_agent"),
        }
        # 冲突可能使 CI 根本无法启动。内置监督图结束本次等待，保留真实检查状态交给监督节点。
        if (
            not defer_poll
            and context.run.workflow_id in {"pr-supervision", "delivery"}
            and pull_request.mergeable is False
        ):
            return WorkflowExecutionOutcome(result="completed", outputs=outputs)
        # 相同失败仍需新证据。成功后先交还调度权，下一轮由监督节点核对持久化复核记录。
        previous = next(
            (
                step
                for step in reversed(context.execution_history)
                if step.execution_id != context.execution.execution_id
            ),
            None,
        )
        if (
            previous is not None
            and previous.result == DECISION_WAIT_FOR_CHECKS
            and previous.outputs.get("external_id") == pr_number
            and previous.outputs.get("head_sha") == pull_request.head_sha
            and previous.outputs.get("reviewed_checks_state") == checks_state
            and previous.outputs.get("reviewed_checks_summary") == outputs["checks_summary"]
            and checkpoint.get("last_check_result", checks_state) == checks_state
        ):
            if (
                checkpoint
                and checks_state in {"success", "passed"}
                and self._has_downstream_edge(context, "unchanged_success")
            ):
                return WorkflowExecutionOutcome(result="unchanged_success", outputs=outputs)
            defer_poll = True
        if not defer_poll and checks_state in {"success", "passed"}:
            return WorkflowExecutionOutcome(result="completed", outputs=outputs)
        if not defer_poll and checks_state in {"failure", "failed", "error", "cancelled"}:
            return WorkflowExecutionOutcome(result="failed", outputs=outputs)
        now = datetime.now(UTC)
        return WorkflowExecutionOutcome(
            result="waiting",
            outputs=outputs,
            state="waiting",
            checkpoint={
                "external_id": pr_number,
                "external_target_id": pr_number,
                "target_commit": pull_request.head_sha,
                "observation_cursor": {
                    "head_sha": pull_request.head_sha,
                    "checks_state": checks_state,
                    "checks_summary": list(pull_request.checks_summary),
                },
                "last_check_result": checks_state,
                "last_checked_at": now.isoformat(),
                "contract_version": "github-pr-checks-v1",
            },
            resume_after=(now + timedelta(seconds=30)).isoformat(),
            deadline=(now + timedelta(hours=24)).isoformat(),
        )

    @contextmanager
    def _supervision_scope(self, config: AppConfig) -> Iterator[IssueSummary]:
        """监督和返修共享同一把工单锁，已持锁的调用沿用现有租约。"""
        runtime = self._runtime
        issue = attach_prd_lifecycle_overrides(
            runtime.issue,
            runtime.repository_root,
            process_runner=runtime.process_runner,
            git_remote=config.git.remote,
        )
        with (
            nullcontext(True)
            if runtime.supervision_locked
            else runtime.github_client.issue_supervision_lock(issue.number)
        ) as owns_supervision:
            if not owns_supervision:
                raise RuntimeError("该 Issue 已由另一进程监督。")
            yield issue

    def _supervision_worktree(self) -> Path:
        """发布交接已绑定工单工作树，跨进程恢复才需要从仓库重新定位。"""
        runtime = self._runtime
        if runtime.published_pr is None:
            return self._worktree()
        if (
            get_current_branch(runtime.repository_root, runtime.process_runner)
            != runtime.published_pr.branch
        ):
            raise RuntimeError("监督工作树已偏离交接的 PR 分支，停止复核与修复。")
        return runtime.repository_root

    def _supervise_pull_request(
        self, context: WorkflowExecutionContext
    ) -> WorkflowExecutionOutcome:
        """锁定指定 PR，执行**一次**监督判定，不修改分支。"""
        runtime = self._runtime
        config = runtime.config.for_next_agent_stage()
        imported = context.run.selection_source == "publication_recovery" or (
            context.run.selection_source == "builtin_default" and context.run.is_supervision_child
        )
        if not config.post_pr_supervisor.enabled and not imported:
            return WorkflowExecutionOutcome(result="skipped", outputs={})
        pr_number = context.inputs.get("external_id")
        builder_agent = context.inputs.get("builder_agent")
        if not isinstance(pr_number, int) or (not imported and not isinstance(builder_agent, str)):
            raise TypeError("PR 后监督需要上游 PR 编号与实际实现 Agent。")
        with self._supervision_scope(config) as issue:
            process_runner = runtime.process_runner
            if (
                runtime.published_pr
                and context.execution.activation_index == 1
                and runtime.published_pr.head_sha == context.run.current_commit
            ):
                worktree_path = runtime.repository_root
                pull_request = runtime.published_pr
            else:
                worktree_path = self._supervision_worktree()
                expected_branch = resolve_issue_branch(
                    runtime.repository_root, issue, worktree_path=worktree_path
                )
                pull_request = runtime.github_client.get_pull_request_context(
                    expected_branch, require_success=True
                )
                if pull_request is None or pull_request.number != pr_number:
                    raise RuntimeError("无法确认监督目标仍是该 Issue 的 PR。")
                if get_head_sha(
                    worktree_path, process_runner
                ) != pull_request.head_sha or has_changes(worktree_path, process_runner):
                    raise RuntimeError("PR 后监督需要与远端 PR 一致的干净工作树。")
            if context.run.current_commit and pull_request.head_sha != context.run.current_commit:
                raise WorkflowOutcomeUnknownError("监督 PR 的提交已改变，必须重新核对。")
            try:
                decision = evaluate_pr_supervision_once(
                    issue=issue,
                    worktree_path=worktree_path,
                    config=config,
                    github_client=runtime.github_client,
                    process_runner=process_runner,
                    pr_context=pull_request,
                    supervisor_agent=context.run.trigger_inputs.get("supervisor_agent")
                    or resolve_supervisor_agent(
                        issue, config, "auto", fallback_agent=builder_agent
                    ),
                    builder_agent=builder_agent,
                    instructions=str(context.node.parameters.get("instructions", "")),
                    repo_id=runtime.repository_id,
                    cycle=context.execution.activation_index,
                )
            except Exception as exc:
                if is_unknown_workflow_write(exc):
                    raise WorkflowOutcomeUnknownError(str(exc)) from exc
                raise
        outputs = {
            "external_id": pr_number,
            "builder_agent": builder_agent,
            "head_sha": decision.head_sha,
            "pr_branch": decision.pr_branch,
            "repair_action": _REPAIR_ACTION_BY_DECISION.get(decision.decision, ""),
            "repair_scope": decision.repair_scope,
            "findings": [dataclasses.asdict(finding) for finding in decision.findings],
            "summary": decision.summary,
        }
        if decision.decision == DECISION_WAIT_FOR_CHECKS:
            outputs["reviewed_checks_state"] = (pull_request.checks_state or "pending").lower()
            outputs["reviewed_checks_summary"] = list(pull_request.checks_summary)
        if decision.needs_repair and not self._has_downstream_edge(context, decision.decision):
            # 工作流没有为「需要修复」接下游修复节点：按 FR-3 转人工，
            # 既不修改 PR 分支，也不让这一轮静默结束。
            runtime.github_client.comment_issue(
                issue.number,
                "## Agent Runner Auto Repair Not Wired\n\n"
                f"- Decision: {decision.decision}\n"
                f"- Summary: {decision.summary or '（无摘要）'}\n"
                "- Next: 当前工作流没有连接 PR 修复节点，自动修复不会执行；"
                "需要人工处理，或在工作流里接入 `runner.repair_pr` 节点。",
            )
            transition_issue_workflow_state(
                runtime.github_client, issue.number, config, config.labels.blocked
            )
            return WorkflowExecutionOutcome(result="blocked", outputs=outputs)
        terminal_label = {
            DECISION_APPROVED: config.labels.review,
            DECISION_BLOCKED: config.labels.blocked,
            DECISION_FAILED: config.labels.failed,
        }.get(decision.decision)
        if terminal_label is not None:
            transition_issue_workflow_state(
                runtime.github_client, issue.number, config, terminal_label
            )
        return WorkflowExecutionOutcome(result=decision.decision, outputs=outputs)

    @staticmethod
    def _has_downstream_edge(
        context: WorkflowExecutionContext,
        result: str,
    ) -> bool:
        """判断当前节点是否有指向下游的结果连线。"""
        node_id = context.node.id
        return any(
            edge.source == node_id and edge.on_result == result
            for edge in context.run.frozen_definition.edges
        )

    def _confirm_rebase(
        self, context: WorkflowExecutionContext, issue: IssueSummary, receipt: dict[str, object]
    ) -> WorkflowExecutionOutcome:
        """仅回读同一 PR，等待时冻结已推送的提交，禁止重新执行变基。"""
        runtime = self._runtime
        number = context.inputs["external_id"]
        branch = context.inputs["pr_branch"]
        head = receipt["rebased_head"]
        client = runtime.github_client
        current = client.get_issue(issue.number)
        if (
            current.state.lower() != "open"
            or is_human_controlled(current.labels)
            or autopilot_hold_blocks(repo_id=runtime.repository_id, issue_number=issue.number)
        ):
            raise WorkflowOutcomeUnknownError("工单已关闭或接管，停止变基确认。")
        try:
            remote = client.get_pull_request_context(branch, require_success=True)
        except (RuntimeError, OSError):
            remote = None
        if remote and (
            remote.number != number
            or remote.branch != branch
            or remote.head_sha not in {head, context.inputs["head_sha"]}
        ):
            raise WorkflowOutcomeUnknownError("变基后远端 PR 或提交发生变化，停止回写。")
        outputs = {"external_id": number, "head_sha": head}
        if not remote or remote.head_sha != head or remote.mergeable is None:
            now = datetime.now(UTC)
            return WorkflowExecutionOutcome(
                result="waiting",
                state="waiting",
                outputs=outputs,
                checkpoint=receipt,
                resume_after=(now + timedelta(seconds=30)).isoformat(),
                deadline=receipt["confirmation_deadline"],
                current_commit=head,
            )
        if not remote.mergeable:
            client.comment_issue(
                issue.number,
                build_supervisor_result_comment(
                    action="rebase_still_conflicting",
                    supervisor="runner",
                    summary="变基后仍存在冲突，停止重复执行。",
                    findings_counts={},
                    verification_status="conflicting",
                    head_sha=head,
                    cycle=context.execution.activation_index,
                ),
            )
            transition_issue_workflow_state(
                client, issue.number, runtime.config, runtime.config.labels.blocked
            )
            return WorkflowExecutionOutcome(result="blocked", outputs=outputs, current_commit=head)
        client.comment_issue(
            issue.number,
            build_rebase_repair_complete_comment(
                action=receipt["rebase_action"],
                head_sha=head,
                rework_request_key=receipt.get("request_key"),
                verification_passed=True,
            ),
        )
        return WorkflowExecutionOutcome(result="repaired", outputs=outputs, current_commit=head)

    def _repair_pull_request(self, context: WorkflowExecutionContext) -> WorkflowExecutionOutcome:
        """执行一次 PR 修复 / 变基 / 解冲突并推送新提交。"""
        runtime = self._runtime
        config = runtime.config.for_next_agent_stage()
        pr_number = context.inputs.get("external_id")
        head_sha = context.inputs.get("head_sha")
        pr_branch = context.inputs.get("pr_branch")
        repair_action = context.inputs.get("repair_action")
        if not isinstance(pr_number, int):
            raise TypeError("PR 修复需要上游 PR 编号。")
        if not isinstance(head_sha, str) or not head_sha:
            raise TypeError("PR 修复需要上游 PR head SHA。")
        if not isinstance(pr_branch, str) or not pr_branch:
            raise TypeError("PR 修复需要上游 PR 分支名。")
        if not isinstance(repair_action, str) or not repair_action:
            raise TypeError("PR 修复需要上游修复动作。")
        builder_agent = context.inputs.get("builder_agent")
        with self._supervision_scope(config) as issue:
            process_runner = runtime.process_runner
            checkpoint = context.execution.checkpoint or {}
            if checkpoint.get("rebased_head") and checkpoint.get("rebase_action") in REBASE_ACTIONS:
                return self._confirm_rebase(context, issue, checkpoint)
            if (
                runtime.published_pr
                and context.execution.activation_index == 1
                and runtime.published_pr.head_sha == head_sha
            ):
                worktree_path = runtime.repository_root
                pull_request = runtime.published_pr
            else:
                if (
                    runtime.recovered_execution_id == context.execution.execution_id
                    and repair_action in REBASE_ACTIONS
                ):
                    from backend.core.use_cases.recover_publish import resolve_existing_worktree

                    worktree_path = resolve_existing_worktree(
                        runtime.repository_root, issue, config, process_runner
                    )
                else:
                    worktree_path = self._supervision_worktree()
                pull_request = runtime.github_client.get_pull_request_context(
                    pr_branch, require_success=True
                )
                if pull_request is None or pull_request.number != pr_number:
                    raise RuntimeError("无法确认修复目标仍是该 Issue 的 PR。")
                if get_head_sha(worktree_path, process_runner) != pull_request.head_sha:
                    from backend.core.use_cases.pr_supervisor import matches_interrupted_rebase

                    if not (
                        runtime.recovered_execution_id == context.execution.execution_id
                        and repair_action in REBASE_ACTIONS
                        and matches_interrupted_rebase(
                            worktree_path, process_runner, pr_branch, head_sha
                        )
                    ):
                        raise RuntimeError("PR 修复需要与远端 PR 一致的工作树 HEAD。")
            if pull_request.head_sha != head_sha:
                raise RuntimeError("PR 修复的上游 head SHA 已过期，需要重新判定。")
            findings = tuple(
                FindingDetail(**finding)
                for finding in _decode_findings(context.inputs.get("findings"))
            )
            decision = PrSupervisionDecision(
                decision=_DECISION_BY_REPAIR_ACTION[repair_action],
                summary=str(context.inputs.get("summary", "")),
                head_sha=pull_request.head_sha,
                repair_scope=str(context.inputs.get("repair_scope", "ci")),
                findings=findings,
                pr_branch=pr_branch,
            )
            try:
                outcome = execute_pr_rework_once(
                    issue=issue,
                    worktree_path=worktree_path,
                    config=config,
                    github_client=runtime.github_client,
                    process_runner=process_runner,
                    pr_context=pull_request,
                    decision=decision,
                    supervisor_agent=context.run.trigger_inputs.get("supervisor_agent")
                    or resolve_supervisor_agent(
                        issue, config, "auto", fallback_agent=builder_agent
                    ),
                    executor_agent=builder_agent if isinstance(builder_agent, str) else None,
                    resume_pending=runtime.recovered_execution_id == context.execution.execution_id,
                )
                if outcome.pending_action:
                    return self._confirm_rebase(
                        context,
                        issue,
                        {
                            "rebased_head": outcome.head_sha,
                            "rebase_action": outcome.pending_action,
                            "request_key": outcome.request_key,
                            "confirmation_deadline": (
                                datetime.now(UTC) + timedelta(hours=1)
                            ).isoformat(),
                        },
                    )
            except Exception as exc:
                if is_unknown_workflow_write(exc):
                    raise WorkflowOutcomeUnknownError(str(exc)) from exc
                raise
        outputs = {
            "external_id": pr_number,
            "head_sha": outcome.head_sha,
            "detail": outcome.detail,
        }
        if not outcome.applied:
            transition_issue_workflow_state(
                runtime.github_client, issue.number, config, config.labels.blocked
            )
            return WorkflowExecutionOutcome(result="blocked", outputs=outputs)
        if runtime.published_pr:
            refreshed = runtime.github_client.get_pull_request_context(pr_branch)
            if refreshed is None or refreshed.head_sha != outcome.head_sha:
                raise WorkflowOutcomeUnknownError("修复后尚无法核实 PR 的新提交。")
        return WorkflowExecutionOutcome(
            result="repaired", outputs=outputs, current_commit=outcome.head_sha
        )


#: 监督判定结论 → 修复节点动作的映射。
_REPAIR_ACTION_BY_DECISION: dict[str, str] = {
    DECISION_REPAIR_CI: "repair_pr_branch",
    DECISION_REPAIR_REVIEW: "repair_pr_branch",
    DECISION_REBASE: "rebase_pr_branch",
    DECISION_RESOLVE_CONFLICT: "resolve_conflict",
}

#: 修复节点动作 → 监督判定结论的映射。
_DECISION_BY_REPAIR_ACTION: dict[str, str] = {
    "repair_pr_branch": DECISION_REPAIR_CI,
    "rebase_pr_branch": DECISION_REBASE,
    "resolve_conflict": DECISION_RESOLVE_CONFLICT,
}


def _decode_findings(raw_findings: object) -> list[dict[str, object]]:
    """把上游节点输出的 findings 明细还原成可用的字典列表。"""
    if not isinstance(raw_findings, list):
        return []
    return [finding for finding in raw_findings if isinstance(finding, dict)]
