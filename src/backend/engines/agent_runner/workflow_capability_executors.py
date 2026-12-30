"""把内置工作流能力接到现有 Agent Runner 调用和恢复端口。"""

from __future__ import annotations

import re
import time
from dataclasses import replace
from datetime import datetime, timezone
from functools import partial
from pathlib import Path
from typing import Callable

from backend.core.shared.interfaces.agent_runner import (
    IProcessRunner,
)
from backend.core.shared.models.agent_model_preset import resolve_model_selection
from backend.core.shared.models.agent_runner import (
    AppConfig,
    IssueSummary,
)
from backend.core.shared.models.lifecycle_agent import LIFECYCLE_AGENT_KEYS
from backend.core.shared.models.workflow_goal import workflow_goal
from backend.core.use_cases.agent_response_text import extract_agent_response_text
from backend.core.use_cases.agent_review import run_pre_pr_review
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
from backend.core.use_cases.agent_runner_resilient_invocation import (
    run_node_agent as run_agent_with_prompt,
)
from backend.core.use_cases.agent_runner_session_store import (
    AgentSessionScope,
    resolve_resumable_session_id,
)
from backend.core.use_cases.agent_runner_structured_evidence import ValidationEvidenceError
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
)
from backend.core.use_cases.run_verifier_agent import ValidationVerdict, run_verifier_gate
from backend.core.use_cases.workflow_agent_policy import agent_session_phase, node_execution_policy
from backend.core.use_cases.workflow_execution import (
    IWorkflowCapabilityExecutor,
    WorkflowExecutionContext,
    WorkflowExecutionOutcome,
    WorkflowInvocationPlan,
    WorkflowOutcomeUnknownError,
)
from backend.engines.agent_runner.workflow_agent_prompt import (
    build_workflow_agent_prompt,
    workflow_agent_profile,
)
from backend.engines.agent_runner.workflow_capability_results import parse_workflow_agent_output
from backend.engines.agent_runner.workflow_capability_results import (
    workflow_agent_result as _agent_result,
)
from backend.engines.agent_runner.workflow_capability_supervision import (
    WorkflowSupervisionMixin,
)
from backend.engines.agent_runner.workflow_completion_capabilities import run_completion_check
from backend.engines.agent_runner.workflow_content_output import (
    WorkflowContentOutputAdapter,
)
from backend.engines.agent_runner.workflow_deliberation import WorkflowDeliberationAdapter
from backend.engines.agent_runner.workflow_goal import (
    GoalInvocation,
    _read_cli_version,
    run_workflow_goal,
)
from backend.engines.agent_runner.workflow_local_capabilities import (
    StandaloneAgentDependencies,
    prepare_local_command,
    run_standalone_agent,
    run_standalone_goal,
    standalone_agent_config,
    wait_for_human_review,
    workflow_usage_output,
)
from backend.engines.agent_runner.workflow_phases import (
    workflow_invocation_phase as _workflow_invocation_phase,
)
from backend.engines.agent_runner.workflow_phases import (
    workflow_session_phase as _workflow_session_phase,
)
from backend.engines.agent_runner.workflow_pr_content import build_prepared_pr_content as _pr
from backend.engines.agent_runner.workflow_runtime import (
    WorkflowRuntimeContext,
    is_unknown_workflow_write,
    restore_workflow_implementation_preset,
    workflow_model_selection,
)


class WorkflowCapabilityAdapter(WorkflowSupervisionMixin, IWorkflowCapabilityExecutor):
    """执行目录中单一能力，并持有同一 Issue 的真实运行依赖。"""

    def __init__(self, capability_id: str, runtime: WorkflowRuntimeContext) -> None:
        """记录能力 ID 与运行依赖。"""
        self._capability_id = capability_id
        self._runtime = runtime

    def prepare(self, context: WorkflowExecutionContext) -> WorkflowInvocationPlan:
        """在任何副作用前解析能力配置，并返回延迟执行计划。"""
        if self._capability_id == "tool.command":
            return prepare_local_command(context, self._runtime.process_runner)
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
            "runner.pr_handoff": self._resume_published_pr,
            "runner.request_human_input": self._request_human_input,
            "runner.monitor_ci": self._monitor_pull_request,
            "runner.post_pr_supervisor": self._supervise_pull_request,
            "runner.repair_pr": self._repair_pull_request,
        }
        if self._capability_id == "tool.completion_check":
            operation = partial(
                run_completion_check,
                process_runner=self._runtime.process_runner,
                github_client=self._runtime.github_client,
            )
        elif self._capability_id == "wait.human_review":
            operation = wait_for_human_review
        else:
            operation = dispatchers.get(self._capability_id)
        if operation is None:
            raise ValueError(f"没有可执行的工作流能力适配器：{self._capability_id}。")
        agent_config = self._runtime.config.for_next_agent_stage()
        if self._capability_id == "agent.lifecycle":
            from backend.engines.agent_runner.workflow_repair import LifecycleRepair, is_repair_node

            if context.node.parameters.get("role") == "implementation":
                agent_config = restore_workflow_implementation_preset(
                    agent_config, context.run.explicit_invocation_overrides
                )
            standalone = getattr(context.run, "issue_number", 1) is None
            effective_config = (
                standalone_agent_config(context, agent_config)
                if standalone
                else self._effective_agent_config(context, agent_config)
            )
            if is_repair_node(context):
                path = context.repository_root if standalone else self._worktree()
                repair = LifecycleRepair(context, agent_config, self._runtime, path)
                return repair.plan(effective_config)
            goal = workflow_goal(context.node)
            if goal is not None:
                # 原生和托管 Goal 共用此配置，已有剩余轮数、令牌与绝对期限仍然生效。
                limit = node_execution_policy(context.node).get("timeout_seconds")
                if limit is not None:
                    agent_config = replace(
                        agent_config, runner=replace(agent_config.runner, timeout_seconds=limit)
                    )
                invocation = GoalInvocation.resolve(
                    context, effective_config, agent_config, self._runtime
                )
                effective_config["goal"] = invocation.public_config()
                execution_callable = partial(self._run_goal, context, invocation)
            elif standalone:
                execution_callable = partial(
                    run_standalone_agent,
                    context,
                    effective_config,
                    agent_config,
                    self._runtime.process_runner,
                )
            elif effective_config["role"] == "implementation" and not context.inputs.get("builder"):
                execution_callable = partial(
                    self._implement_with_fallback, context, effective_config, agent_config
                )
            else:
                execution_callable = partial(
                    self._run_agent, context, effective_config, agent_config
                )
        else:
            effective_config = None
            execution_callable = partial(operation, context)
        return WorkflowInvocationPlan(
            execute=execution_callable,
            effective_agent_config=effective_config,
            invocation_id=f"workflow:{context.execution.execution_id}:{context.attempt_index}",
            retry_transient_reads=self._capability_id == "runner.publish_pr",
            reconcile_unknown_writes=self._capability_id == "runner.publish_pr",
        )

    def _prepare_issue_agent(self, context: WorkflowExecutionContext) -> tuple[IssueSummary, Path]:
        """复用 Issue 隔离、PRD 覆盖以及首次实现前的输入快照。"""
        runtime = self._runtime
        issue_worktree = self._worktree()
        issue = attach_prd_lifecycle_overrides(runtime.issue, runtime.repository_root)
        if context.node.id == "implement" and context.attempt_index == 1:
            from backend.core.use_cases.agent_runner_issue_snapshot import (
                IssueSnapshotRequest,
                record_issue_input_snapshot,
            )

            record_issue_input_snapshot(
                IssueSnapshotRequest(
                    issue=issue,
                    repo_id=runtime.repository_id,
                    worktree_path=issue_worktree,
                    config=runtime.config,
                    process_runner=runtime.process_runner,
                )
            )
        return issue, issue_worktree

    def _agent_revision(self, issue_worktree: Path) -> tuple[str, str]:
        runtime = self._runtime
        commit_sha = get_head_sha(issue_worktree, runtime.process_runner)
        tree_result = runtime.process_runner.run(
            ["git", "rev-parse", "HEAD^{tree}"], cwd=issue_worktree, check=False
        )
        tree_hash = tree_result.stdout.strip() if tree_result.return_code == 0 else ""
        return commit_sha, tree_hash

    def _run_goal(
        self, context: WorkflowExecutionContext, invocation: GoalInvocation
    ) -> WorkflowExecutionOutcome:
        runtime = self._runtime
        if context.run.issue_number is None:
            issue, root = None, context.repository_root
        else:
            if runtime.issue is None or runtime.issue.number != context.run.issue_number:
                raise ValueError("Goal 所属 Issue 与执行环境不一致。")
            issue, root = self._prepare_issue_agent(context)
        goal_context = replace(context, repository_root=root)
        if invocation.driver == "native":
            outcome = run_workflow_goal(goal_context, invocation, root, runtime.process_runner)
        else:
            goal_dependencies = StandaloneAgentDependencies(
                config=invocation.config,
                process_runner=runtime.process_runner,
                github_client=runtime.github_client,
                goal_mode=True,
                codex_managed_app_server=(
                    invocation.effective.get("agent") == "codex"
                    and _read_cli_version(
                        invocation.config.agents["codex"].bin,
                        root,
                        runtime.process_runner,
                    )
                    == "0.180.0"
                ),
            )
            outcome = run_standalone_goal(goal_context, invocation.effective, goal_dependencies)
            if outcome.checkpoint is not None:
                bound_checkpoint = dict(outcome.checkpoint or {})
                bound_checkpoint["goal_binding"] = invocation.resume_binding()
                bound_checkpoint["goal_selection_reason"] = invocation.selection_reason
                outcome = replace(outcome, checkpoint=bound_checkpoint)
        goal_summary = outcome.outputs.get("goal")
        if isinstance(goal_summary, dict):
            outcome = replace(
                outcome,
                outputs={
                    **outcome.outputs,
                    "goal": {**goal_summary, **invocation.selection_output()},
                },
            )
        if issue is None or outcome.result != "success":
            return outcome
        _commit_if_requested(issue, root, runtime.config, runtime.process_runner)
        commit_sha, tree_hash = self._agent_revision(root)
        return replace(
            outcome,
            current_commit=commit_sha,
            outputs={**outcome.outputs, "commit_sha": commit_sha, "tree_hash": tree_hash},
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
            builder = context.inputs.get("builder") if role_value == "fix" else None
            selected_agent = builder.get("agent") if isinstance(builder, dict) else None
            agent_name = resolve_lifecycle_agent(
                role_value,
                current_config,
                issue=self._runtime.issue,
                selected_agent=selected_agent if isinstance(selected_agent, str) else None,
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
        if role_value == "content_generation" and not preset_name:
            from backend.engines.agent_runner.workflow_generated_content import content_target_name

            target = str(context.node.parameters.get("content_target") or "issue")
            target_settings = getattr(
                current_config.generated_content,
                content_target_name(target, self._runtime.issue.body),
            )
            if target_settings.agent != "auto":
                agent_name = target_settings.agent
                if model_selection and model_selection.agent != agent_name:
                    model_selection = None
                configuration_source = "generated_content.target"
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

    def _implement_with_fallback(
        self,
        context: WorkflowExecutionContext,
        primary: dict[str, object],
        config: AppConfig,
    ) -> WorkflowExecutionOutcome:
        """仅在实现节点内切换执行器，不重复认领、验证或发布。"""
        from backend.core.use_cases.agent_runner_orchestrate import run_issue_with_agent_fallback

        result: WorkflowExecutionOutcome | None = None

        def invoke(*, agent: str, fallback_preset: str | None = None, **options: object) -> None:
            nonlocal result
            candidate = primary
            if agent != primary["agent"] or fallback_preset:
                preset = (
                    resolve_model_selection(fallback_preset, config) if fallback_preset else None
                )
                candidate = {
                    **primary,
                    "agent": agent,
                    "model": preset.model if preset else None,
                    "reasoning_effort": preset.reasoning_effort if preset else None,
                    "preset": fallback_preset,
                    "source": "fallback",
                }
            adjusted = options.get("config")
            result = self._run_agent(
                context, candidate, adjusted if isinstance(adjusted, AppConfig) else config
            )

        run_issue_with_agent_fallback(
            issue=self._runtime.issue,
            config=config,
            agent=str(primary["agent"]),
            process_for_agent=invoke,
        )
        if result is None:
            raise RuntimeError("实现节点未返回执行结果。")
        return result

    def _run_agent(
        self,
        context: WorkflowExecutionContext,
        effective_agent_config: dict[str, object],
        current_config: AppConfig,
    ) -> WorkflowExecutionOutcome:
        """调用真实 Agent CLI，并对写入节点使用受限提交代理。"""
        runtime = self._runtime
        issue, issue_worktree = self._prepare_issue_agent(context)
        agent_name = str(effective_agent_config["agent"])
        role_name = str(effective_agent_config["role"])
        model_selection = workflow_model_selection(effective_agent_config)
        session_phase = agent_session_phase(_workflow_session_phase(context.node.id))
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
        prompt_text = build_workflow_agent_prompt(context, role_name)
        if role_name == "planner":
            from backend.engines.agent_runner.workflow_planner import plan_workflow_decision

            return plan_workflow_decision(context, runtime, effective_agent_config, model_selection)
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
            from backend.engines.agent_runner.workflow_generated_content import (
                WorkflowContentRequest,
                generate_workflow_content,
            )

            return generate_workflow_content(
                context,
                WorkflowContentRequest(
                    runtime, current_config, issue_worktree, effective_agent_config, model_selection
                ),
            )
        else:
            agent_result = run_agent_with_prompt(
                agent_name,
                prompt_text,
                issue_worktree,
                runtime.process_runner,
                config=current_config,
                capture_output=True,
                issue=issue,
                profile=workflow_agent_profile(role_name),
                model_selection=model_selection,
                resume_session_id=session_id,
                invocation_phase=invocation_phase,
                invocation_attempt=context.attempt_index,
                session_phase=session_phase,
            )
            response_text = extract_agent_response_text(agent_result)
            used_legacy_implementation_entry = False
        if agent_result.return_code != 0:
            from backend.core.use_cases.agent_runner_failure import (
                ProviderCapacityError,
                is_provider_capacity_failure,
            )

            if is_provider_capacity_failure(RuntimeError(agent_result.stderr or response_text)):
                raise ProviderCapacityError(f"{agent_name} 额度不足。", [])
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
        commit_sha, tree_hash = self._agent_revision(issue_worktree)
        parsed_agent_output = parse_workflow_agent_output(response_text)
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
        output_payload.update(workflow_usage_output(agent_result))
        return WorkflowExecutionOutcome(
            result=result,
            outputs=output_payload,
            current_commit=commit_sha,
        )

    def _claim_issue(self, _context: WorkflowExecutionContext) -> WorkflowExecutionOutcome:
        """使用现有 GitHub 评论投标与认领仲裁。"""
        if _context.run.selection_source in {
            "issue_label",
            "repository_default",
            "builtin_default",
            "manual",
        }:
            from backend.core.use_cases.agent_runner_factory import (
                create_workflow_definition_service,
            )
            from backend.core.use_cases.workflow_selection import resolve_issue_workflow

            runtime_issue = self._runtime.issue
            github_client = self._runtime.github_client
            if runtime_issue is None or github_client is None:
                raise RuntimeError("所选工作流缺少 Issue 或 GitHub 客户端，已拒绝认领。")
            fresh_issue = github_client.get_issue(runtime_issue.number)
            current_selection = resolve_issue_workflow(
                repository_root=self._runtime.repository_root,
                config=self._runtime.config,
                issue=fresh_issue,
                github_client=github_client,
                definition_service=create_workflow_definition_service(),
                manual_id=_context.run.workflow_id
                if _context.run.selection_source == "manual"
                else None,
                prd_target=_context.run.trigger_inputs.get("prd_target") is True,
            )
            if (
                current_selection.definition != _context.run.frozen_definition
                or current_selection.source != _context.run.selection_source
            ):
                raise RuntimeError(
                    f"Issue #{runtime_issue.number} 的工作流选择在启动前发生变化；"
                    "本次未认领，请重新调度。"
                )
        selected_agent = str(
            _context.run.explicit_invocation_overrides.get("agent")
            or self._runtime.config.runner.default_agent
        )
        arbitrate_first_claim(
            issue_number=self._runtime.issue.number,
            github_client=self._runtime.github_client,
            config=self._runtime.config,
            selected_agent=selected_agent,
            on_won=self._runtime.on_claimed,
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
        try:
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
        except ValidationEvidenceError as exc:
            return WorkflowExecutionOutcome(
                result="failed",
                outputs={"builder": context.inputs.get("builder"), "error_summary": str(exc)},
                current_commit=head_sha,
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
                content_generator=None,
                prepared_content=_pr(context.inputs, self._runtime.issue.title),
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
        "tool.command",
        "tool.completion_check",
        "wait.human_review",
        "runner.claim",
        "runner.validation",
        "runner.verifier",
        "runner.pre_pr_review",
        "runner.delivery_gate",
        "runner.delivery_closeout",
        "runner.publish_pr",
        "runner.discussion_wait",
        "runner.pr_handoff",
        "runner.request_human_input",
        "runner.monitor_ci",
        "runner.post_pr_supervisor",
        "runner.repair_pr",
    )
    executors: dict[str, IWorkflowCapabilityExecutor] = {
        capability_id: WorkflowCapabilityAdapter(capability_id, runtime)
        for capability_id in capability_ids
    }
    executors["runner.deliberation"] = WorkflowDeliberationAdapter(runtime)
    executors["runner.content_output"] = WorkflowContentOutputAdapter(runtime)
    return executors


def _select_default_agent(issue: IssueSummary, config: AppConfig) -> str:
    """按既有实现阶段的标签、预设和默认优先级选自定义节点 Agent。"""
    from backend.core.use_cases.agent_runner_agent_selection import choose_agent

    return choose_agent(issue, config, "auto", lifecycle="implementation")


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
