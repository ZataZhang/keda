"""工作流与独立问答共用安全 planner 的适配。"""

from backend.core.shared.models.agent_model_preset import ModelSelection
from backend.core.shared.models.agent_runner import RepositoryRunContext
from backend.core.use_cases.interactive_decision import (
    PlannerDecisionRequest,
    _plan_to_dict,
    prepare_planner_decision,
)
from backend.core.use_cases.workflow_execution import (
    WorkflowExecutionContext,
    WorkflowExecutionOutcome,
)
from backend.engines.agent_runner.factories.content_generators import create_planner_runner
from backend.engines.agent_runner.workflow_runtime import WorkflowRuntimeContext


def plan_workflow_decision(
    context: WorkflowExecutionContext,
    runtime: WorkflowRuntimeContext,
    effective_config: dict[str, object],
    selection: ModelSelection | None,
) -> WorkflowExecutionOutcome:
    """从节点提示和仓库上下文生成计划，仅将计划传给下游。"""
    config = runtime.config.for_next_agent_stage()
    prompt = context.inputs.get("prompt") or runtime.issue.body or runtime.issue.title
    instructions = context.node.parameters.get("instructions")
    if instructions:
        prompt = f"{instructions}\n\n{prompt}"
    repository = RepositoryRunContext(
        runtime.repository_id, runtime.repository_root.name, runtime.repository_root, config
    )
    _, plan = prepare_planner_decision(
        PlannerDecisionRequest(
            str(prompt),
            repository,
            config.interactive_decision,
            str(effective_config["agent"]),
            selection,
        ),
        create_planner_runner(runtime.process_runner, config=config),
        runtime.github_client,
    )
    return WorkflowExecutionOutcome(
        result="success",
        outputs={
            "plan": _plan_to_dict(plan),
            "response": plan.intent_summary,
            "effective_agent": effective_config,
        },
    )
