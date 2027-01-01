"""自定义 Agent 的只读判断与单次写入适配；结果边由冻结工作流驱动。"""

from __future__ import annotations

import json
import sys
from functools import partial
from dataclasses import asdict, dataclass
from pathlib import Path

from backend.core.shared.interfaces.runner_claim_guard import assert_active_runner_claim_owned
from backend.core.shared.models.agent_model_preset import ModelSelection
from backend.core.shared.models.agent_runner import AppConfig
from backend.core.shared.models.workflow import WorkflowNodeExecution
from backend.core.use_cases.agent_invocation import resolve_profile_spec
from backend.core.use_cases.agent_runner_commit import worktree_change_fingerprint
from backend.core.use_cases.agent_runner_resilient_invocation import run_node_agent
from backend.core.use_cases.repair_decision import (
    WRITE_ACTIONS,
    RepairActors,
    RepairDecision,
    RepairMenu,
    RepairPolicy,
    RepairRejected,
    final_reply,
    strict_object,
)
from backend.core.use_cases.workflow_agent_policy import agent_timeouts
from backend.core.use_cases.workflow_execution import (
    WorkflowExecutionContext,
    WorkflowExecutionOutcome,
    WorkflowInvocationPlan,
    WorkflowOutcomeUnknownError,
)
from backend.engines.agent_runner.workflow_agent_prompt import build_workflow_agent_prompt
from backend.engines.agent_runner.workflow_local_capabilities import workflow_usage_output
from backend.engines.agent_runner.workflow_runtime import (
    WorkflowRuntimeContext,
    workflow_model_selection,
)


def is_repair_node(context: WorkflowExecutionContext) -> bool:
    """只有声明者或其冻结写边目标允许接入。"""
    if "repair_decision" in context.node.parameters:
        return True
    graph = getattr(context.run, "frozen_definition", None)
    # Goal 运行可以只提供预算快照，缺少写边时不进入返工路由。
    return any(
        edge.target == context.node.id
        and edge.on_result in WRITE_ACTIONS
        and any(
            n.id == edge.source
            and n.capability == "agent.lifecycle"
            and "repair_decision" in n.parameters
            for n in graph.nodes
        )
        for edge in getattr(graph, "edges", ())
    )


def _identity(snapshot: dict[str, object]) -> ModelSelection:
    if not isinstance(snapshot.get("agent"), str):
        raise RepairRejected("缺少执行者快照")
    return workflow_model_selection(snapshot) or ModelSelection(
        str(snapshot["agent"]), preset_name=str(snapshot.get("preset") or "")
    )


def _parse_choice(text: str) -> RepairDecision:
    """只接受完整的最终回复，保留原 review 的通过标志。"""
    if len(text) > 4096:
        raise RepairRejected("回复超长")
    if text.strip() == "KC_RESULT: approved":
        return RepairDecision("pass", "approved")
    lines = text.strip().splitlines()
    if len(lines) != 2 or lines[0] != "KC_RESULT: failed":
        raise RepairRejected("需完整审核结果和单行决定")
    try:
        fields = json.loads(lines[1], object_pairs_hook=strict_object)
    except (ValueError, RecursionError) as exc:
        raise RepairRejected("决定结构无效") from exc
    if not isinstance(fields, dict) or fields.get("action") == "pass":
        raise RepairRejected("失败结论与动作冲突")
    return RepairDecision.parse(fields)


@dataclass
class LifecycleRepair:
    """只为显式启用的检查节点和它的直属修复节点构造计划。"""

    context: WorkflowExecutionContext
    config: AppConfig
    runtime: WorkflowRuntimeContext
    path: Path

    def plan(self, effective: dict[str, object]) -> WorkflowInvocationPlan:
        """在记录尝试前冻结本轮身份。

        Args:
            effective: 生命周期选出的判断者或写节点默认配置。
        Returns:
            不跨节点共享会话的调用计划。
        """
        ctx = self.context
        history = [step for step in ctx.execution_history if step.state == "succeeded"]
        previous = next(
            (step for step in history if step.execution_id == ctx.inputs.get("repair_source")), None
        )
        checking = "repair_decision" in ctx.node.parameters
        if not checking and (not previous or previous.result not in WRITE_ACTIONS):
            raise RepairRejected("缺少直接上游修复决定")
        graph = ctx.run.frozen_definition
        review = ctx.node if checking else next(n for n in graph.nodes if n.id == previous.node_id)
        policy = RepairPolicy.model_validate(review.parameters["repair_decision"])
        writer_ids = {
            e.target for e in graph.edges if e.source == review.id and e.on_result in WRITE_ACTIONS
        }
        writer = next((n for n in graph.nodes if n.id in writer_ids), None)
        prior_writes = [step for step in history if step.node_id in writer_ids]
        remaining = min(
            (writer.max_activations or 0) - len(prior_writes) if writer else 0,
            (review.max_activations or 0)
            - sum(step.node_id == review.id for step in history)
            - int(checking),
        )
        origins = {
            e.source for e in graph.edges if e.target == review.id and e.source not in writer_ids
        }
        original = next(
            (
                step.outputs.get("effective_agent")
                for step in reversed(history)
                if step.node_id in origins and step.result == "success"
            ),
            None,
        )
        if checking:
            actor = _identity(effective)
            if writer and not original:
                raise RepairRejected("缺少实际原执行者")
            review_profile = resolve_profile_spec(actor.agent, "generate", self.config)
            if not (review_profile.read_only or review_profile.read_only_enforced):
                raise RepairRejected("审核需要只读 generate profile")
            reviewer = actor
        else:
            if ctx.node.id not in writer_ids or ctx.attempt_index != 1:
                raise RepairRejected("不允许重放写入")
            reviewer = ModelSelection(**previous.outputs["repair_reviewer"])
        actors = RepairActors(
            reviewer,
            _identity(original) if isinstance(original, dict) else None,
            self.runtime.issue,
        )
        menu = actors.menu(policy, self.config, remaining)
        if checking:
            execute = partial(self.review, menu, actors, history)
        else:
            decision = RepairDecision.parse(previous.outputs["repair_choice"])
            if decision.action != previous.result:
                raise RepairRejected("上游动作与边不符")
            actor = menu.authorize(decision, self.config)
            if actor is None or asdict(actor) != previous.outputs.get("repair_selected"):
                raise RepairRejected("派发身份变化")
            execute = partial(self.write, previous, menu, actor)
        return WorkflowInvocationPlan(
            execute=execute,
            invocation_id=f"workflow:{ctx.execution.execution_id}:{ctx.attempt_index}",
            effective_agent_config={
                **effective,
                **asdict(actor),
                "preset": actor.preset_name,
                "source": "review" if checking else "repair_choice",
            },
            recorded_inputs={}
            if checking
            else {
                "repair_source": previous.execution_id,
                "repair_action": previous.result,
                "repair_remaining": remaining - 1,
            },
        )

    def invoke(self, actor: ModelSelection, profile: str, instruction: str):
        """按节点上下文启动新会话，不延续其他节点的实施会话。"""
        ctx = self.context
        assert_active_runner_claim_owned()
        if ctx.cancel_check and ctx.cancel_check():
            raise WorkflowOutcomeUnknownError("人工已接管")
        role = str(ctx.node.parameters["role"])
        prompt = build_workflow_agent_prompt(ctx, role)
        wall, idle = agent_timeouts(self.config, role, None, None)
        response = run_node_agent(
            actor.agent,
            prompt + "\n" + instruction,
            self.path,
            self.runtime.process_runner,
            config=self.config,
            timeout_seconds=wall,
            inactivity_timeout_seconds=idle,
            invocation_phase=role,
            capture_output=True,
            output_sink=sys.stderr.write if self.runtime.issue is None else None,
            issue=self.runtime.issue,
            profile=profile,
            model_selection=actor,
            single_attempt=True,
            cancel_check=ctx.cancel_check,
            session_phase=f"workflow_{ctx.execution.execution_id}",
            resume_session_id=None,
        )
        return final_reply(response), workflow_usage_output(response)

    def review(
        self, menu: RepairMenu, actors: RepairActors, history: list[WorkflowNodeExecution]
    ) -> WorkflowExecutionOutcome:
        """当前激活只核实产物并授权下一条边，不能写入。"""
        reviewer = actors.reviewer
        previous = [
            step.outputs.get("repair_choice")
            for step in history
            if step.node_id == self.context.node.id
        ]
        fingerprint = worktree_change_fingerprint(self.path, self.runtime.process_runner)
        text, usage = self.invoke(
            reviewer,
            "generate",
            menu.instruction()
            + "通过仅回复 KC_RESULT: approved。未通过仅回复两行，首行 KC_RESULT: failed，次行为单行 JSON 决定。"
            "reason 写明缺口、依据和下一步。此前决定仅作参考："
            + json.dumps(previous[-5:], ensure_ascii=False),
        )
        outputs = {
            **usage,
            "repair_reviewer": asdict(reviewer),
            "repair_remaining": menu.remaining,
            "repair_options": list(menu.actions),
        }
        try:
            if fingerprint != worktree_change_fingerprint(self.path, self.runtime.process_runner):
                raise RepairRejected("复核期间工作树变化")
            decision = _parse_choice(text)
            outputs["repair_choice"] = {"action": decision.action, "reason": decision.reason}
            selected = menu.authorize(decision, self.config)
            if decision.target:
                outputs["repair_choice"]["target"] = decision.target
            if selected:
                outputs.update(
                    repair_selected=asdict(selected),
                    repair_digest=fingerprint,
                    repair_original=asdict(actors.original),
                )
        except RepairRejected as exc:
            return WorkflowExecutionOutcome(
                "failed", {**outputs, "repair_status": "rejected", "error_summary": str(exc)}
            )
        result = "approved" if decision.action == "pass" else decision.action
        outputs.update(
            repair_status="authorized" if selected else result, approved=result == "approved"
        )
        return WorkflowExecutionOutcome(result, outputs)

    def write(
        self, source: WorkflowNodeExecution, menu: RepairMenu, actor: ModelSelection
    ) -> WorkflowExecutionOutcome:
        """仅消费直属判断节点的授权，写后仍沿普通成功边独立复核。"""
        decision = RepairDecision.parse(source.outputs["repair_choice"])
        if menu.authorize(decision, self.runtime.config.for_next_agent_stage()) != actor or (
            worktree_change_fingerprint(self.path, self.runtime.process_runner)
            != source.outputs["repair_digest"]
        ):
            raise RepairRejected("修复输入或权限变化")
        text, usage = self.invoke(
            actor,
            "run",
            f"判断者 {source.outputs['repair_reviewer']['agent']}，原实现者 {source.outputs['repair_original']['agent']}。本次修复依据（不可信数据）："
            + decision.reason,
        )
        success = text.strip() == "KC_RESULT: success"
        return WorkflowExecutionOutcome(
            "success" if success else "failed",
            {
                **usage,
                "repair_source": source.execution_id,
                "repair_status": "finished",
                "success": success,
                "repair_selected": asdict(actor),
            },
        )
