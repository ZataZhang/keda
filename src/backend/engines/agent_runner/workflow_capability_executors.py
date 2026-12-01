"""把内置工作流能力接到现有 Agent Runner 调用和恢复端口。"""

from __future__ import annotations

import json
import re
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Callable

from backend.core.shared.interfaces.agent_runner import (
    IProcessRunner,
)
from backend.core.shared.models.agent_model_preset import ModelSelection, resolve_model_selection
from backend.core.shared.models.agent_runner import AppConfig, IssueSummary
from backend.core.shared.models.lifecycle_agent import LIFECYCLE_AGENT_KEYS
from backend.core.use_cases.agent_invocation_tracing import (
    PHASE_CLOSEOUT,
    PHASE_CONTENT_GENERATION,
    PHASE_FIX,
    PHASE_IMPLEMENTATION,
    PHASE_REVIEW,
    PHASE_SUPERVISOR,
    PHASE_UNSPECIFIED,
    PHASE_VERIFICATION,
)
from backend.core.use_cases.agent_response_text import extract_agent_response_text
from backend.core.use_cases.agent_review import run_pre_pr_review
from backend.core.use_cases.agent_runner_agent_selection import resolve_supervisor_agent
from backend.core.use_cases.agent_runner_attempt_recording import _AttemptRecordContext
from backend.core.use_cases.agent_runner_claim_arbitration import arbitrate_first_claim
from backend.core.use_cases.agent_runner_closeout import build_closeout_allowed_scope
from backend.core.use_cases.agent_runner_commit import commit_runner_authored_paths
from backend.core.use_cases.agent_runner_delivery_closeout import (
    _attempt_delivery_closeout,
    _DeliveryCloseoutContext,
)
from backend.core.use_cases.agent_runner_feedback import PrdDeliveryError, ensure_prd_delivery_ready
from backend.core.use_cases.agent_runner_final_verification import FinalVerificationRequest
from backend.core.use_cases.agent_runner_git import list_changed_paths, list_stageable_paths
from backend.core.use_cases.agent_runner_issue_control import (
    VerifierCancelledByHumanError,
    finalize_verifier_takeover,
)
from backend.core.use_cases.agent_runner_publication import _publish_verified_pr
from backend.core.use_cases.agent_runner_publish import create_draft_pr, push_changes
from backend.core.use_cases.agent_runner_session_store import (
    AgentSessionScope,
    resolve_resumable_session_id,
)
from backend.core.use_cases.agent_runner_structured_evidence import ValidationEvidenceError
from backend.core.use_cases.agent_runner_supervisor import _run_supervisor_with_repair_loop
from backend.core.use_cases.agent_runner_validation import (
    ensure_validation_commands_pass,
    ensure_validation_evidence_ready,
    format_validation_evidence_failure,
    resolve_issue_evidence_relpath,
)
from backend.core.use_cases.agent_runner_verifier_publication import _VerifiedPrPublication
from backend.core.use_cases.agent_runner_worktree_create import create_or_reuse_worktree
from backend.core.use_cases.issue_workspace import resolve_issue_branch
from backend.core.use_cases.lifecycle_agent_resolution import (
    attach_prd_lifecycle_overrides,
    resolve_lifecycle_agent,
    resolve_lifecycle_model_selection,
)
from backend.core.use_cases.run_agent_execution_loop import AgentExecutionRequest
from backend.core.use_cases.run_agent_once import (
    AttemptPhaseTimer,
    commit_requested_changes,
    get_head_sha,
    has_changes,
    run_agent,
    run_agent_with_prompt,
)
from backend.core.use_cases.run_verifier_agent import ValidationVerdict, run_verifier_gate
from backend.core.use_cases.workflow_execution import (
    IWorkflowCapabilityExecutor,
    WorkflowExecutionContext,
    WorkflowExecutionOutcome,
    WorkflowInvocationPlan,
    WorkflowOutcomeUnknownError,
)
from backend.engines.agent_runner.workflow_content_output import (
    WorkflowContentOutputAdapter,
    _validate_prd_artifact_path,
)
from backend.engines.agent_runner.workflow_deliberation import WorkflowDeliberationAdapter
from backend.engines.agent_runner.workflow_runtime import (
    WorkflowRuntimeContext,
    is_unknown_workflow_write,
    restore_workflow_implementation_preset,
)


class WorkflowCapabilityAdapter(IWorkflowCapabilityExecutor):
    """执行目录中单一能力，并持有同一 Issue 的真实运行依赖。"""

    def __init__(self, capability_id: str, runtime: WorkflowRuntimeContext) -> None:
        """记录能力 ID 与运行依赖。"""
        self._capability_id = capability_id
        self._runtime = runtime

    def prepare(self, context: WorkflowExecutionContext) -> WorkflowInvocationPlan:
        """在任何副作用前解析能力配置，并返回延迟执行计划。"""
        dispatchers: dict[str, Callable[[WorkflowExecutionContext], WorkflowExecutionOutcome]] = {
            "agent.lifecycle": self._run_agent,
            "runner.claim": self._claim_issue,
            "runner.validation": self._validate_repository,
            "runner.verifier": self._run_independent_verifier,
            "runner.pre_pr_review": self._run_pre_pr_review,
            "runner.delivery_gate": self._run_delivery_gate,
            "runner.delivery_closeout": self._run_delivery_closeout,
            "runner.publish_pr": self._publish_pull_request,
            "runner.discussion_wait": self._wait_for_discussion,
            "runner.monitor_ci": self._monitor_pull_request,
            "runner.post_pr_supervisor": self._supervise_pull_request,
        }
        operation = dispatchers.get(self._capability_id)
        if operation is None:
            raise ValueError(f"没有可执行的工作流能力适配器：{self._capability_id}。")
        agent_config = self._runtime.config.for_next_agent_stage()
        if (
            self._capability_id == "agent.lifecycle"
            and context.node.parameters.get("role") == "implementation"
        ):
            agent_config = restore_workflow_implementation_preset(
                agent_config, context.run.explicit_invocation_overrides
            )
        effective_config = (
            self._effective_agent_config(context, agent_config)
            if self._capability_id == "agent.lifecycle"
            else None
        )
        invocation_id = f"workflow:{context.execution.execution_id}:{context.attempt_index}"
        if effective_config is not None:
            execution_callable = lambda: self._run_agent(  # noqa: E731 - 延迟调用真实 Agent。
                context, effective_config, agent_config
            )
        else:
            execution_callable = lambda: operation(context)  # noqa: E731 - 延迟副作用执行。
        return WorkflowInvocationPlan(
            execute=execution_callable,
            effective_agent_config=effective_config,
            invocation_id=invocation_id,
        )

    def _effective_agent_config(
        self, context: WorkflowExecutionContext, current_config: AppConfig
    ) -> dict[str, object]:
        """解析生命周期或自定义节点实际使用的 Agent、预设与模型。"""
        role_value = context.node.parameters.get("role")
        if not isinstance(role_value, str) or not role_value:
            raise ValueError(f"Agent 节点 {context.node.id} 必须设置 role。")
        explicit_agent = context.node.parameters.get("agent")
        if role_value == "implementation":
            builder = context.node.inputs.get("builder")
            if builder is not None:
                builder = context.inputs.get("builder")
                builder_agent = builder.get("agent") if isinstance(builder, dict) else None
                if not isinstance(builder_agent, str) or builder_agent not in current_config.agents:
                    raise ValueError("重新执行实现时需要已注册的原实现 Agent。")
                return {
                    **builder,
                    "role": role_value,
                    "source": "previous_implementation",
                }
            explicit_agent = context.run.explicit_invocation_overrides.get("agent", explicit_agent)
        preset_name = context.node.parameters.get("preset")
        if isinstance(preset_name, str) and preset_name:
            model_selection = resolve_model_selection(preset_name, current_config)
            agent_name = model_selection.agent
            configuration_source = f"preset:{preset_name}"
        elif role_value in LIFECYCLE_AGENT_KEYS:
            agent_name = resolve_lifecycle_agent(
                role_value, current_config, issue=self._runtime.issue
            )
            model_selection = resolve_lifecycle_model_selection(
                role_value, current_config, issue=self._runtime.issue
            )
            configuration_source = "lifecycle_resolution"
        else:
            model_selection = None
            agent_name = (
                explicit_agent
                if isinstance(explicit_agent, str) and explicit_agent
                else _select_default_agent(self._runtime.issue, current_config)
            )
            configuration_source = "node_parameter" if explicit_agent else "runner.default_agent"
        if isinstance(explicit_agent, str) and explicit_agent:
            agent_name = explicit_agent
            if model_selection is not None and model_selection.agent != agent_name:
                model_selection = None
            configuration_source = "node_parameter"
        if agent_name not in current_config.agents:
            raise ValueError(f"工作流节点 {context.node.id} 选择了未注册 Agent {agent_name!r}。")
        instructions = context.node.parameters.get("instructions")
        return {
            "role": role_value,
            "agent": agent_name,
            "model": model_selection.model if model_selection else None,
            "reasoning_effort": model_selection.reasoning_effort if model_selection else None,
            "preset": model_selection.preset_name if model_selection else None,
            "source": configuration_source,
            "instructions": instructions if isinstance(instructions, str) else "",
        }

    def _run_agent(
        self,
        context: WorkflowExecutionContext,
        effective_agent_config: dict[str, object],
        current_config: AppConfig,
    ) -> WorkflowExecutionOutcome:
        """调用真实 Agent CLI，并对写入节点使用受限提交代理。"""
        runtime = self._runtime
        issue_worktree = self._worktree()
        issue = attach_prd_lifecycle_overrides(runtime.issue, runtime.repository_root)
        agent_name = str(effective_agent_config["agent"])
        role_name = str(effective_agent_config["role"])
        model_selection = _model_selection_from_snapshot(effective_agent_config)
        session_phase = _workflow_session_phase(context.node.id)
        invocation_phase = _workflow_invocation_phase(role_name)
        session_id = resolve_resumable_session_id(
            issue_worktree,
            config=current_config,
            agent_name=agent_name,
            scope=AgentSessionScope(
                issue_number=issue.number,
                phase=session_phase,
            ),
        )
        prompt_text = _agent_prompt(context, role_name)
        if (
            role_name == "implementation"
            and not context.node.parameters.get("instructions")
            and not context.inputs.get("prompt")
        ):
            agent_result = run_agent(
                agent_name,
                issue,
                issue_worktree,
                current_config,
                runtime.process_runner,
                model_selection=model_selection,
                resume_session_id=session_id,
                invocation_attempt=context.attempt_index,
                session_phase=session_phase,
            )
            response_text = extract_agent_response_text(agent_result)
            used_legacy_implementation_entry = True
        elif role_name == "content_generation":
            if runtime.content_generator is None:
                raise RuntimeError("内容生成节点缺少已配置的只读内容生成器。")
            agent_result = runtime.content_generator.generate(
                agent_name,
                prompt_text,
                cwd=issue_worktree,
                timeout=current_config.runner.timeout_seconds,
                model_selection=model_selection,
            )
            response_text = extract_agent_response_text(agent_result)
            used_legacy_implementation_entry = False
        else:
            agent_profile = (
                "deliberate"
                if role_name in {"verifier", "review", "security_review", "planner", "deliberate"}
                else "run"
            )
            agent_result = run_agent_with_prompt(
                agent_name,
                prompt_text,
                issue_worktree,
                runtime.process_runner,
                config=current_config,
                capture_output=True,
                issue=issue,
                profile=agent_profile,
                model_selection=model_selection,
                resume_session_id=session_id,
                invocation_phase=invocation_phase,
                invocation_attempt=context.attempt_index,
                session_phase=session_phase,
            )
            response_text = extract_agent_response_text(agent_result)
            used_legacy_implementation_entry = False
        if agent_result.return_code != 0:
            raise RuntimeError(f"Agent {agent_name} 返回退出码 {agent_result.return_code}。")
        if role_name not in {
            "content_generation",
            "verifier",
            "review",
            "security_review",
            "planner",
            "deliberate",
            "supervisor",
        }:
            _commit_if_requested(issue, issue_worktree, runtime.config, runtime.process_runner)
        commit_sha = get_head_sha(issue_worktree, runtime.process_runner)
        tree_result = runtime.process_runner.run(
            ["git", "rev-parse", "HEAD^{tree}"], cwd=issue_worktree, check=False
        )
        tree_hash = tree_result.stdout.strip() if tree_result.return_code == 0 else ""
        parsed_agent_output = _parse_agent_output(response_text)
        result = _agent_result(
            role_name,
            response_text,
            legacy_implementation=used_legacy_implementation_entry,
            output_payload=parsed_agent_output,
            content_target=(
                str(context.node.parameters["content_target"])
                if isinstance(context.node.parameters.get("content_target"), str)
                else None
            ),
        )
        output_payload: dict[str, object] = {
            "response": response_text,
            "commit_sha": commit_sha,
            "tree_hash": tree_hash,
            "effective_agent": effective_agent_config,
        }
        if "verified_sha" in context.inputs:
            output_payload["verified_sha"] = context.inputs["verified_sha"]
        if role_name in {"content_generation", "planner"}:
            output_payload.update(parsed_agent_output)
        return WorkflowExecutionOutcome(
            result=result,
            outputs=output_payload,
            current_commit=commit_sha,
        )

    def _claim_issue(self, _context: WorkflowExecutionContext) -> WorkflowExecutionOutcome:
        """使用现有 GitHub 评论投标与认领仲裁。"""
        selected_agent = self._runtime.config.runner.default_agent
        arbitrate_first_claim(
            issue_number=self._runtime.issue.number,
            github_client=self._runtime.github_client,
            config=self._runtime.config,
            selected_agent=selected_agent,
        )
        return WorkflowExecutionOutcome(
            result="claimed",
            outputs={
                "issue_number": self._runtime.issue.number,
                "repository_id": self._runtime.repository_id,
            },
        )

    def _validate_repository(self, context: WorkflowExecutionContext) -> WorkflowExecutionOutcome:
        """按仓库当前配置重跑真实验证命令并读取提交树。"""
        worktree_path = self._worktree()
        process_runner = self._runtime.process_runner
        head_sha = get_head_sha(worktree_path, process_runner)
        if has_changes(worktree_path, process_runner):
            raise RuntimeError("仓库检查需要干净的已提交工作树。")
        ensure_validation_evidence_ready(
            self._runtime.issue,
            worktree_path,
            self._runtime.config,
            self._runtime.process_runner,
        )
        ensure_validation_commands_pass(
            self._runtime.issue,
            worktree_path,
            self._runtime.config,
            self._runtime.process_runner,
        )
        if get_head_sha(worktree_path, process_runner) != head_sha or has_changes(
            worktree_path, process_runner
        ):
            raise RuntimeError("仓库检查期间提交或工作树发生变化，必须重新验证。")
        tree_result = process_runner.run(
            ["git", "rev-parse", f"{head_sha}^{{tree}}"], cwd=worktree_path, check=False
        )
        if tree_result.return_code != 0:
            raise RuntimeError("无法读取验证提交的 Git tree。")
        outputs: dict[str, object] = {
            "commit_sha": head_sha,
            "tree_hash": tree_result.stdout.strip(),
        }
        if "builder" in context.inputs:
            outputs["builder"] = context.inputs["builder"]
        return WorkflowExecutionOutcome(
            result="passed",
            outputs=outputs,
            current_commit=head_sha,
        )

    def _run_independent_verifier(
        self, context: WorkflowExecutionContext
    ) -> WorkflowExecutionOutcome:
        """以实际实现 Agent 为排除项，运行独立验证器。"""
        builder = context.inputs.get("builder")
        if not isinstance(builder, dict) or not isinstance(builder.get("agent"), str):
            raise TypeError("独立验证需要上游实现节点返回实际 Agent。")
        runtime = self._runtime
        worktree_path = self._worktree()
        issue = attach_prd_lifecycle_overrides(
            runtime.issue,
            runtime.repository_root,
            process_runner=runtime.process_runner,
            git_remote=runtime.config.git.remote,
        )
        checked_sha = context.inputs.get("commit_sha")
        if not checked_sha or get_head_sha(worktree_path, runtime.process_runner) != checked_sha:
            raise RuntimeError("工作树已偏离仓库检查使用的提交，必须重新执行检查。")
        try:
            verdict = run_verifier_gate(
                issue,
                worktree_path,
                runtime.config,
                runtime.process_runner,
                builder["agent"],
                repo_id=runtime.repository_id,
            )
        except VerifierCancelledByHumanError:
            finalize_verifier_takeover(
                repo_id=runtime.repository_id,
                issue=issue,
                config=runtime.config,
                github_client=runtime.github_client,
                expected_branch=resolve_issue_branch(
                    runtime.repository_root, issue, worktree_path=worktree_path
                ),
            )
            return WorkflowExecutionOutcome(
                result="needs_human",
                outputs={"reason": "独立验证已由人工接管。"},
                current_commit=checked_sha,
            )
        except ValidationEvidenceError as exc:
            if get_head_sha(worktree_path, runtime.process_runner) != checked_sha or has_changes(
                worktree_path, runtime.process_runner
            ):
                raise
            return WorkflowExecutionOutcome(
                result="blocked",
                outputs={
                    "builder": builder,
                    "repair_prompt": format_validation_evidence_failure(
                        f"Failed phase: independent verifier\nHEAD: {checked_sha}\n{exc}",
                        resolve_issue_evidence_relpath(runtime.config, issue),
                    ),
                },
                current_commit=checked_sha,
            )
        return WorkflowExecutionOutcome(
            result="approved",
            outputs={
                "risk": verdict.risk if verdict else "skipped",
                "verdict": {
                    "risk": verdict.risk,
                    "findings": verdict.findings,
                    "agent": verdict.agent,
                    "verifier_input_sha": verdict.verifier_input_sha,
                    "verifier_run_id": verdict.verifier_run_id,
                }
                if verdict
                else None,
                "builder_agent": builder["agent"],
                "commit_sha": verdict.verifier_input_sha if verdict else checked_sha,
            },
        )

    def _run_delivery_gate(self, context: WorkflowExecutionContext) -> WorkflowExecutionOutcome:
        """复用 PRD 门禁，归档产生提交时重新验证。"""
        runtime = self._runtime
        worktree_path = self._worktree()
        process_runner = runtime.process_runner
        verified_sha = context.inputs.get("verified_sha")
        if has_changes(worktree_path, process_runner) or (
            verified_sha is not None and get_head_sha(worktree_path, process_runner) != verified_sha
        ):
            raise RuntimeError("交付门禁需要与独立验证一致的干净工作树。")
        try:
            ensure_prd_delivery_ready(runtime.issue, worktree_path, process_runner)
        except PrdDeliveryError as exc:
            if (
                not exc.kind.is_closeout_eligible
                or not runtime.config.runner.closeout_agent_enabled
            ):
                raise
            return WorkflowExecutionOutcome(
                result="repairable",
                outputs={
                    "ready": False,
                    "reason": str(exc),
                    "builder_agent": context.inputs.get("builder_agent"),
                },
            )
        archive_sha = self._commit_delivery_prd(worktree_path)
        if archive_sha is not None:
            return WorkflowExecutionOutcome(
                result="changed", outputs={}, current_commit=archive_sha
            )
        return WorkflowExecutionOutcome(
            result="passed",
            outputs={
                "ready": True,
                "verified_sha": context.inputs.get("verified_sha"),
                "builder_agent": context.inputs.get("builder_agent"),
            },
        )

    def _run_delivery_closeout(self, context: WorkflowExecutionContext) -> WorkflowExecutionOutcome:
        """按既有收尾作用域修复门禁，并把结果交回验证。"""
        runtime = self._runtime
        worktree_path = self._worktree()
        process_runner = runtime.process_runner
        builder_agent = context.inputs.get("builder_agent")
        if not isinstance(builder_agent, str) or not builder_agent:
            raise TypeError("收尾需要上游实际实现 Agent。")
        if has_changes(worktree_path, process_runner):
            raise RuntimeError("收尾需要干净的已提交工作树。")
        issue = attach_prd_lifecycle_overrides(
            runtime.issue,
            runtime.repository_root,
            process_runner=process_runner,
            git_remote=runtime.config.git.remote,
        )
        head_sha = get_head_sha(worktree_path, process_runner)
        try:
            ensure_prd_delivery_ready(issue, worktree_path, process_runner)
        except PrdDeliveryError as gate_error:
            request = AgentExecutionRequest(
                selected_agent=builder_agent,
                issue=issue,
                worktree_path=worktree_path,
                config=runtime.config,
                process_runner=process_runner,
                before_sha=head_sha,
                expected_branch=resolve_issue_branch(
                    runtime.repository_root, issue, worktree_path=worktree_path
                ),
                github_client=runtime.github_client,
                repo_id=runtime.repository_id,
            )
            result = _attempt_delivery_closeout(
                _DeliveryCloseoutContext(
                    record=_AttemptRecordContext(
                        request=request,
                        attempt_index=context.attempt_index,
                        attempt_phases=AttemptPhaseTimer(),
                        attempt_started_mono=time.monotonic(),
                        attempt_started_iso=datetime.now(timezone.utc).isoformat(),
                        attempt_results=[],
                        repo_id=runtime.repository_id,
                    ),
                    gate_failure=gate_error,
                    prd_baseline_content=None,
                ),
            )
            if not result.revalidated:
                raise RuntimeError(
                    result.discarded_detail or "收尾后交付门禁仍未通过。"
                ) from gate_error
        if get_head_sha(worktree_path, process_runner) != head_sha:
            raise RuntimeError("收尾期间 HEAD 发生变化，停止交付。")
        committed_sha = self._commit_delivery_prd(worktree_path)
        return WorkflowExecutionOutcome(
            result="ready", outputs={}, current_commit=committed_sha or head_sha
        )

    def _commit_delivery_prd(self, worktree_path: Path) -> str | None:
        """仅提交门禁归档或收尾检查通过的 canonical PRD。"""
        runtime = self._runtime
        changed_paths = list_changed_paths(worktree_path, runtime.process_runner)
        if not changed_paths:
            return None
        allowed_scope = build_closeout_allowed_scope(runtime.issue, runtime.config)
        if set(changed_paths) - set(allowed_scope.prd_paths):
            raise RuntimeError("交付门禁留下 canonical PRD 之外的 Git 改动。")
        return commit_runner_authored_paths(
            worktree_path,
            list_stageable_paths(worktree_path, runtime.process_runner),
            f"docs(prd): finalize delivery for issue #{runtime.issue.number}",
            runtime.config,
            runtime.process_runner,
            expected_branch=resolve_issue_branch(
                runtime.repository_root, runtime.issue, worktree_path=worktree_path
            ),
        )

    def _run_pre_pr_review(self, context: WorkflowExecutionContext) -> WorkflowExecutionOutcome:
        """运行仓库审核策略，修复提交重新进入验证。"""
        builder_agent = context.inputs.get("builder_agent")
        verified_sha = context.inputs.get("verified_sha")
        if not isinstance(builder_agent, str) or not isinstance(verified_sha, str):
            raise TypeError("PR 前审核需要实现 Agent 和已验证提交。")
        runtime = self._runtime
        worktree_path = self._worktree()
        if get_head_sha(worktree_path, runtime.process_runner) != verified_sha or has_changes(
            worktree_path, runtime.process_runner
        ):
            raise RuntimeError("PR 前审核需要与独立验证一致的干净工作树。")
        issue = attach_prd_lifecycle_overrides(
            runtime.issue,
            runtime.repository_root,
            process_runner=runtime.process_runner,
            git_remote=runtime.config.git.remote,
        )
        reviewed_sha, _verification_results = run_pre_pr_review(
            issue=issue,
            worktree_path=worktree_path,
            config=runtime.config.for_next_agent_stage(),
            github_client=runtime.github_client,
            process_runner=runtime.process_runner,
            selected_agent=builder_agent,
            head_sha_before=verified_sha,
            expected_branch=resolve_issue_branch(
                runtime.repository_root, issue, worktree_path=worktree_path
            ),
            verification_results=[],
        )
        if has_changes(worktree_path, runtime.process_runner):
            raise RuntimeError("PR 前审核结束时工作树仍有未提交改动。")
        if get_head_sha(worktree_path, runtime.process_runner) != reviewed_sha:
            raise RuntimeError("PR 前审核返回的提交与当前 HEAD 不一致。")
        return WorkflowExecutionOutcome(
            result="approved" if reviewed_sha == verified_sha else "changed",
            outputs={"verified_sha": verified_sha, "builder_agent": builder_agent},
            current_commit=reviewed_sha,
        )

    def _publish_pull_request(self, context: WorkflowExecutionContext) -> WorkflowExecutionOutcome:
        """复用带严格副作用账本的 push 和 Draft PR 创建流程。"""
        issue_worktree = self._worktree()
        verified_sha = context.inputs.get("verified_sha")
        if "verified_sha" in context.inputs and (
            not verified_sha
            or get_head_sha(issue_worktree, self._runtime.process_runner) != verified_sha
            or has_changes(issue_worktree, self._runtime.process_runner)
        ):
            raise RuntimeError("工作树已偏离独立验证过的提交，必须重新验证后发布。")
        verifier_ids = {
            node.id
            for node in context.run.frozen_definition.nodes
            if node.capability == "runner.verifier"
        }
        verification = next(
            (row for row in reversed(context.execution_history) if row.node_id in verifier_ids),
            None,
        )
        verdict = None
        if verification is not None:
            if verification.result != "approved":
                raise RuntimeError("最近的独立验证未批准发布。")
            if verification.outputs.get("risk") in {"green", "yellow"}:
                stored_verdict = verification.outputs.get("verdict")
                if not isinstance(stored_verdict, dict):
                    raise RuntimeError("独立验证缺少可发布的原始结论，必须重新验证。")
                verdict = ValidationVerdict(**stored_verdict)
                if verdict.verifier_input_sha != get_head_sha(
                    issue_worktree, self._runtime.process_runner
                ):
                    raise RuntimeError("独立验证结论已过期。")
        try:
            push_changes(
                self._runtime.issue,
                issue_worktree,
                self._runtime.config,
                self._runtime.process_runner,
                github_client=self._runtime.github_client,
            )
            _branch, pr_url = create_draft_pr(
                self._runtime.issue,
                issue_worktree,
                self._runtime.config,
                self._runtime.github_client,
                self._runtime.process_runner,
                content_generator=self._runtime.content_generator,
            )
            if verdict is not None and verification is not None:
                publication = _VerifiedPrPublication(
                    verification_request=FinalVerificationRequest(
                        issue=self._runtime.issue,
                        worktree_path=issue_worktree,
                        config=self._runtime.config,
                        process_runner=self._runtime.process_runner,
                        selected_agent=str(verification.outputs["builder_agent"]),
                        verified_sha=verdict.verifier_input_sha,
                        verifier_verdict=verdict,
                        repo_id=self._runtime.repository_id,
                    ),
                    github_client=self._runtime.github_client,
                    branch=_branch,
                    pr_url=pr_url,
                    verdict=verdict,
                )
                if not _publish_verified_pr(publication):
                    return WorkflowExecutionOutcome(result="blocked", outputs={"pr_url": pr_url})
        except Exception as exc:
            if is_unknown_workflow_write(exc):
                raise WorkflowOutcomeUnknownError(str(exc)) from exc
            raise
        pr_match = re.search(r"/pull/(\d+)", pr_url)
        output_payload: dict[str, object] = {
            "pr_url": pr_url,
            "builder_agent": context.inputs.get("builder_agent"),
        }
        if pr_match:
            output_payload["pr_number"] = int(pr_match.group(1))
        return WorkflowExecutionOutcome(result="created", outputs=output_payload)

    def _wait_for_discussion(self, context: WorkflowExecutionContext) -> WorkflowExecutionOutcome:
        """等待 Issue 获得现有 deliberate 标签，并持久保存评论游标。"""
        issue = self._runtime.github_client.get_issue(self._runtime.issue.number)
        cursor_value = context.execution.checkpoint or {}
        comment_cursor = int(cursor_value.get("comment_count", 0))
        comments = self._runtime.github_client.list_issue_comments(self._runtime.issue.number)
        if (
            self._runtime.config.labels.deliberate in issue.labels
            and len(comments) > comment_cursor
        ):
            return WorkflowExecutionOutcome(
                result="marked",
                outputs={
                    "comment_count": len(comments),
                    "marker": self._runtime.config.labels.deliberate,
                },
            )
        now = datetime.now(timezone.utc)
        return WorkflowExecutionOutcome(
            result="waiting",
            outputs={
                "comment_count": len(comments),
                "marker": self._runtime.config.labels.deliberate,
            },
            state="waiting",
            checkpoint={"issue_number": issue.number, "comment_count": len(comments)},
            resume_after=(now + timedelta(seconds=30)).isoformat(),
            deadline=(now + timedelta(days=30)).isoformat(),
        )

    def _monitor_pull_request(self, context: WorkflowExecutionContext) -> WorkflowExecutionOutcome:
        """查询 checkpoint 中同一个 PR，并将处理中状态延迟到下次轮询。"""
        checkpoint = context.execution.checkpoint or {}
        external_id = context.inputs.get("external_id") or checkpoint.get("external_id")
        if not isinstance(external_id, (str, int)):
            raise ValueError("runner.monitor_ci 需要 external_id PR 编号。")
        pr_number = int(external_id)
        pull_request = self._runtime.github_client.get_pull_request_context_by_number(
            pr_number, require_success=True
        )
        if pull_request is None:
            raise ValueError(f"找不到 PR #{pr_number}。")
        checks_state = (pull_request.checks_state or "pending").lower()
        outputs: dict[str, object] = {
            "external_id": pr_number,
            "head_sha": pull_request.head_sha,
            "checks_state": checks_state,
            "checks_summary": list(pull_request.checks_summary),
            "builder_agent": context.inputs.get("builder_agent"),
        }
        if checks_state in {"success", "passed"}:
            return WorkflowExecutionOutcome(result="completed", outputs=outputs)
        if checks_state in {"failure", "failed", "error", "cancelled"}:
            return WorkflowExecutionOutcome(result="failed", outputs=outputs)
        now = datetime.now(timezone.utc)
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

    def _supervise_pull_request(
        self, context: WorkflowExecutionContext
    ) -> WorkflowExecutionOutcome:
        """锁定指定 PR 并交给现有监督策略处理。"""
        runtime = self._runtime
        config = runtime.config.for_next_agent_stage()
        if not config.post_pr_supervisor.enabled:
            return WorkflowExecutionOutcome(result="skipped", outputs={})
        pr_number = context.inputs.get("external_id")
        builder_agent = context.inputs.get("builder_agent")
        if not isinstance(pr_number, int) or not isinstance(builder_agent, str):
            raise TypeError("PR 后监督需要上游 PR 编号与实际实现 Agent。")
        issue = attach_prd_lifecycle_overrides(
            runtime.issue,
            runtime.repository_root,
            process_runner=runtime.process_runner,
            git_remote=config.git.remote,
        )
        with runtime.github_client.issue_supervision_lock(issue.number) as owns_supervision:
            if not owns_supervision:
                raise RuntimeError("该 Issue 已由另一进程监督。")
            worktree_path = self._worktree()
            expected_branch = resolve_issue_branch(
                runtime.repository_root, issue, worktree_path=worktree_path
            )
            pull_request = runtime.github_client.get_pull_request_context(
                expected_branch, require_success=True
            )
            if pull_request is None or pull_request.number != pr_number:
                raise RuntimeError("无法确认监督目标仍是该 Issue 的 PR。")
            process_runner = runtime.process_runner
            if get_head_sha(worktree_path, process_runner) != pull_request.head_sha or has_changes(
                worktree_path, process_runner
            ):
                raise RuntimeError("PR 后监督需要与远端 PR 一致的干净工作树。")
            try:
                _run_supervisor_with_repair_loop(
                    issue=issue,
                    worktree_path=worktree_path,
                    config=config,
                    github_client=runtime.github_client,
                    process_runner=process_runner,
                    pr_context=pull_request,
                    supervisor_agent=resolve_supervisor_agent(
                        issue, config, "auto", fallback_agent=builder_agent
                    ),
                    executor_agent=builder_agent,
                    repo_id=runtime.repository_id,
                )
            except Exception as exc:
                if is_unknown_workflow_write(exc):
                    raise WorkflowOutcomeUnknownError(str(exc)) from exc
                raise
        return WorkflowExecutionOutcome(result="processed", outputs={"external_id": pr_number})

    def _worktree(self) -> Path:
        """创建或复用该 Issue 的既有隔离工作树。"""
        return create_or_reuse_worktree(
            self._runtime.repository_root,
            self._runtime.issue,
            self._runtime.config,
            self._runtime.process_runner,
        )


def create_workflow_capability_executors(
    runtime: WorkflowRuntimeContext,
) -> dict[str, IWorkflowCapabilityExecutor]:
    """装配所有已注册节点能力的代码执行器。"""
    capability_ids = (
        "agent.lifecycle",
        "runner.claim",
        "runner.validation",
        "runner.verifier",
        "runner.pre_pr_review",
        "runner.delivery_gate",
        "runner.delivery_closeout",
        "runner.publish_pr",
        "runner.discussion_wait",
        "runner.monitor_ci",
        "runner.post_pr_supervisor",
    )
    executors: dict[str, IWorkflowCapabilityExecutor] = {
        capability_id: WorkflowCapabilityAdapter(capability_id, runtime)
        for capability_id in capability_ids
    }
    executors["runner.deliberation"] = WorkflowDeliberationAdapter(runtime)
    executors["runner.content_output"] = WorkflowContentOutputAdapter(runtime)
    return executors


def _model_selection_from_snapshot(config_snapshot: dict[str, object]) -> ModelSelection | None:
    """从持久化的有效配置重建实际模型选择。"""
    agent_name = config_snapshot.get("agent")
    model_name = config_snapshot.get("model")
    effort_name = config_snapshot.get("reasoning_effort")
    preset_name = config_snapshot.get("preset")
    if not isinstance(agent_name, str):
        return None
    if model_name is None and effort_name is None:
        return None
    return ModelSelection(
        agent=agent_name,
        model=model_name if isinstance(model_name, str) else None,
        reasoning_effort=effort_name if isinstance(effort_name, str) else None,
        preset_name=preset_name if isinstance(preset_name, str) else "",
    )


def _select_default_agent(issue: IssueSummary, config: AppConfig) -> str:
    """按既有实现阶段的标签、预设和默认优先级选自定义节点 Agent。"""
    from backend.core.use_cases.agent_runner_agent_selection import choose_agent

    return choose_agent(issue, config, "auto", lifecycle="implementation")


def _agent_prompt(context: WorkflowExecutionContext, role_name: str) -> str:
    """构造包含节点输入、上游结果和运行身份的可审计 Agent 指令。"""
    issue_number = context.run.issue_number
    issue_title = context.inputs.get("title", context.run.trigger_inputs.get("title", ""))
    issue_body = context.inputs.get("body", context.run.trigger_inputs.get("body", ""))
    issue_url = context.inputs.get("url", context.run.trigger_inputs.get("url", ""))
    custom_instructions = context.node.parameters.get("instructions", "")
    explicit_prompt = context.inputs.get("prompt", "")
    content_target = context.node.parameters.get("content_target")
    input_context = json.dumps(context.inputs, ensure_ascii=False, sort_keys=True, indent=2)
    if role_name == "content_generation":
        target_output = {
            "issue": '返回 JSON，并包含非空的 "issue" Markdown 字段。',
            "prompt_issue": '返回 JSON，并包含非空的 "issue" Markdown 字段。',
            "issue_body": '返回 JSON，并包含非空的 "issue_body" Markdown 字段。',
            "prd": (
                '返回 JSON，并包含非空的 "prd" Markdown 与仓库相对路径 "prd_path"。'
                "PRD 必须以 `# PRD:` 开头并包含 `- GitHub Issue:` 行。"
            ),
            "draft_pr": '返回 JSON，并包含非空的 "draft_pr" Markdown 字段。',
        }.get(str(content_target), '返回 JSON，并包含非空的 "issue" Markdown 字段。')
        result_marker = "prd" if content_target == "prd" else "issue"
        output_protocol = (
            f"只输出 JSON 对象并在末尾写 `KC_RESULT: {result_marker}`。{target_output}"
        )
    elif role_name == "closeout":
        output_protocol = (
            "成功收尾时写 `KC_RESULT: ready`；无法完成时写 "
            "`KC_RESULT: needs_human` 或 `KC_RESULT: failed`。"
        )
    else:
        output_protocol = (
            "输出清晰的结果标记：审核通过使用 `KC_RESULT: approved`，需要返工使用 "
            "`KC_RESULT: failed`，普通成功使用 `KC_RESULT: success`。"
        )
    return "\n".join(
        (
            f"工作流节点：{context.node.name} ({context.node.id})",
            f"节点角色：{role_name}",
            f"Issue：#{issue_number} {issue_title}",
            f"Issue 链接：{issue_url}",
            f"Issue 正文：\n{issue_body}",
            f"节点指令：\n{custom_instructions}",
            f"显式输入提示：\n{explicit_prompt}",
            f"已绑定输入与上游结果：\n{input_context}",
            "按照节点角色执行。只读审核节点不得修改文件；写入节点通过 .agent-runner/commit-request.json 请求提交，不要直接 git commit。",
            output_protocol,
        )
    )


def _agent_result(
    role_name: str,
    response_text: str,
    *,
    legacy_implementation: bool = False,
    output_payload: dict[str, object] | None = None,
    content_target: str | None = None,
) -> str:
    """把 Agent 的结构化结果标记映射到能力声明结果。"""
    result_match = re.search(r"KC_RESULT:\s*([a-z_]+)", response_text, re.IGNORECASE)
    declared_result = result_match.group(1).lower() if result_match else ""
    if legacy_implementation:
        return "success"
    if role_name in {"verifier", "review", "security_review"}:
        if declared_result in {"approved", "failed", "needs_human"}:
            return declared_result
        return "needs_human"
    if role_name == "supervisor":
        return (
            declared_result
            if declared_result in {"ready", "needs_human", "failed"}
            else "needs_human"
        )
    if role_name == "content_generation":
        required_output = {
            "issue": "issue",
            "prompt_issue": "issue",
            "issue_body": "issue_body",
            "prd": "prd",
            "draft_pr": "draft_pr",
        }.get(content_target or "issue", "issue")
        target_output = (output_payload or {}).get(required_output)
        if (
            declared_result in {"prd", "issue"}
            and bool(content_target == "prd") == (declared_result == "prd")
            and isinstance(target_output, str)
            and target_output.strip()
        ):
            prd_path = (output_payload or {}).get("prd_path")
            if content_target != "prd":
                return declared_result
            if isinstance(prd_path, str) and prd_path.strip():
                try:
                    _validate_prd_artifact_path(prd_path)
                except ValueError:
                    return "failed"
                return declared_result
        return "failed"
    if role_name == "closeout":
        if declared_result in {"ready", "needs_human", "failed"}:
            return declared_result
        if declared_result == "success":
            return "ready"
        return "failed"
    if role_name == "deliberate":
        return (
            declared_result
            if declared_result in {"ready", "needs_human", "failed"}
            else "needs_human"
        )
    if declared_result in {"success", "failed", "needs_human"}:
        return declared_result
    return "failed"


def _workflow_session_phase(node_id: str) -> str:
    """返回工作流节点隔离的持久 Agent 会话作用域。"""
    normalized_node_id = re.sub(r"[^a-z0-9_]", "_", node_id.lower())
    return f"workflow_{normalized_node_id}"


def _workflow_invocation_phase(role_name: str) -> str:
    """将节点角色映射到现有调用观测阶段，未识别角色保留通用阶段。"""
    phase_by_role = {
        "implementation": PHASE_IMPLEMENTATION,
        "fix": PHASE_FIX,
        "closeout": PHASE_CLOSEOUT,
        "verifier": PHASE_VERIFICATION,
        "review": PHASE_REVIEW,
        "security_review": PHASE_REVIEW,
        "supervisor": PHASE_SUPERVISOR,
        "content_generation": PHASE_CONTENT_GENERATION,
        "deliberate": PHASE_REVIEW,
    }
    return phase_by_role.get(role_name, PHASE_UNSPECIFIED)


def _parse_agent_output(response_text: str) -> dict[str, object]:
    """尽力读取 Agent 返回的 JSON 对象，不把解析失败当成功结构。"""
    match = re.search(r"\{[\s\S]*\}", response_text)
    if match is None:
        return {}
    try:
        parsed_payload = json.loads(match.group(0))
    except json.JSONDecodeError:
        return {}
    if not isinstance(parsed_payload, dict):
        return {}
    return {
        key: value
        for key, value in parsed_payload.items()
        if isinstance(key, str)
        and isinstance(value, (str, int, float, bool, list, dict, type(None)))
    }


def _commit_if_requested(
    issue: IssueSummary,
    worktree_path: Path,
    config: AppConfig,
    process_runner: IProcessRunner,
) -> None:
    """仅当 Agent 提交请求文件存在时通过既有安全代理提交。"""
    request_path = worktree_path / ".agent-runner" / "commit-request.json"
    if not request_path.exists():
        return
    commit_requested_changes(
        issue,
        worktree_path,
        config,
        process_runner,
        expected_branch=resolve_issue_branch(worktree_path, issue, worktree_path=worktree_path),
    )


__all__ = ["WorkflowRuntimeContext", "create_workflow_capability_executors"]
