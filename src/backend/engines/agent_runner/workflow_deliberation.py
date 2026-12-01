"""工作流讨论节点与多 Agent 辩论入口的适配。"""

from backend.core.shared.models.agent_deliberation import DeliberationRequest
from backend.core.use_cases.agent_runner_deliberation_issues import _build_deliberation_issue_prompt
from backend.core.use_cases.lifecycle_agent_resolution import (
    attach_prd_lifecycle_overrides,
    resolve_lifecycle_agent,
    resolve_lifecycle_model_selection,
)
from backend.core.use_cases.run_agent_deliberation import run_agent_deliberation
from backend.core.use_cases.workflow_execution import (
    WorkflowExecutionContext,
    WorkflowExecutionOutcome,
    WorkflowInvocationPlan,
)
from backend.engines.agent_runner.transcript_runner import create_transcript_runner
from backend.engines.agent_runner.workflow_runtime import WorkflowRuntimeContext


class WorkflowDeliberationAdapter:
    """在独立工作区运行各辩论参与者并输出综合意见。"""

    def __init__(self, runtime: WorkflowRuntimeContext) -> None:
        """保存当前运行的仓库与平台依赖。"""
        self._runtime = runtime

    def prepare(self, context: WorkflowExecutionContext) -> WorkflowInvocationPlan:
        """冻结本次调用的参与者、模型与辩论轮数。"""
        runtime = self._runtime
        config = runtime.config.for_next_agent_stage()
        issue = attach_prd_lifecycle_overrides(
            runtime.issue,
            runtime.repository_root,
            process_runner=runtime.process_runner,
            git_remote=config.git.remote,
        )
        synthesizer = resolve_lifecycle_agent("deliberate", config, issue=issue)
        selection = resolve_lifecycle_model_selection("deliberate", config, issue=issue)
        settings = config.deliberation
        participants = tuple(profile.profile_id for profile in settings.profiles)
        session_id = f"{context.execution.execution_id}-{context.attempt_index}"

        def execute() -> WorkflowExecutionOutcome:
            comments = runtime.github_client.list_issue_comments(issue.number, require_success=True)
            output_dir = runtime.repository_root / settings.default_output_dir / session_id
            result = run_agent_deliberation(
                request=DeliberationRequest(
                    prompt=_build_deliberation_issue_prompt(issue, comments),
                    agents=participants,
                    rounds=settings.default_rounds,
                    synthesizer=synthesizer,
                    output_dir=str(output_dir),
                    session_id=session_id,
                ),
                config=settings,
                transcript_runner=create_transcript_runner(config),
                event_sink=lambda _event: None,
                target_repo_path=runtime.repository_root,
                model_selection=selection,
            )
            if any(failure.profile_id == "synthesizer" for failure in result.failed_agents):
                raise RuntimeError("辩论综合 Agent 执行失败。")
            if not result.recommendation.strip():
                raise RuntimeError("辩论未生成综合意见。")
            return WorkflowExecutionOutcome(
                result="ready",
                outputs={
                    "discussion": {
                        "recommendation": result.recommendation,
                        "consensus": result.consensus,
                        "disagreements": result.disagreements,
                        "risks": result.risks,
                        "next_actions": result.next_actions,
                    },
                    "session_id": result.session_id,
                },
            )

        return WorkflowInvocationPlan(
            execute=execute,
            effective_agent_config={
                "agent": synthesizer,
                "role": "deliberate",
                "participants": list(participants),
                "rounds": settings.default_rounds,
                "model": selection.model if selection else None,
            },
            invocation_id=f"workflow:{session_id}",
        )
