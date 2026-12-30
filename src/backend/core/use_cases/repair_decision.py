"""共享的单次返工选择。模型只提议动作，宿主保留授权和派发权。"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Self

from backend.core.shared.models.agent_model_preset import ModelSelection, resolve_model_selection
from backend.core.shared.models.agent_runner import AppConfig, CommandResult, IssueSummary
from backend.core.shared.models.agent_spec import CODEX_JSON_LINES_PROTOCOL_ID, PLAIN_PROTOCOL_ID
from backend.core.shared.models.workflow import RepairAction, RepairPolicy, WorkflowDefinition
from backend.core.use_cases.agent_runner_agent_selection import resolve_repair_agent
from backend.core.use_cases.verification_excerpts import safe_diagnostic
from backend.core.use_cases.workflow_agent_policy import node_execution_policy

WRITE_ACTIONS = frozenset({"retry", "repair_self", "delegate"})


class RepairRejected(ValueError):
    """未获授权的选择，禁止退回默认写入者。"""


def final_reply(response: CommandResult) -> str:
    """只读本次成功进程的最终消息，日志、中间文本与工具事件均不授予动作。

    Args:
        response: 输出协议适配器保留的最终消息和展示文本。
    Returns:
        完整、不截断的回复。结构化协议缺失最终消息时返回空。
    """
    if response.return_code:
        raise RuntimeError(f"Agent 调用异常退出 {response.return_code}")
    if response.output_protocol == PLAIN_PROTOCOL_ID:
        return response.stdout
    reply = response.observed_reply or ""
    if response.output_protocol == CODEX_JSON_LINES_PROTOCOL_ID and not (
        reply.strip() and response.stdout.rstrip().endswith(reply.rstrip())
    ):
        return ""
    return reply


def strict_object(pairs: list[tuple[str, object]]) -> dict[str, object]:
    """解析 JSON 对象，拒绝同名字段覆盖。

    Args:
        pairs: 原始键值对。
    Returns:
        无冲突的字段。
    Raises:
        RepairRejected: 存在重复键。
    """
    fields = dict(pairs)
    if len(fields) != len(pairs):
        raise RepairRejected("决定包含重复字段")
    return fields


@dataclass(frozen=True)
class RepairDecision:
    """来自最终回复的有界、脱敏决定，不含命令或工作流目标。"""

    action: RepairAction
    reason: str
    target: str | None = None

    @classmethod
    def parse(cls, fields: dict[str, object]) -> Self:
        """校验动作、依据与委派目标。

        Args:
            fields: 结构化动作字段。
        Returns:
            待授权的申请。
        Raises:
            RepairRejected: 字段缺失或冲突。
        """
        action, reason, target = (fields.get(key) for key in ("action", "reason", "target"))
        if (
            set(fields) - {"action", "reason", "target"}
            or action not in ("retry", "repair_self", "delegate", "blocked", "pass")
            or not isinstance(reason, str)
            or not reason.strip()
            or ("target" in fields) != (action == "delegate")
            or (action == "delegate" and (not isinstance(target, str) or not target.strip()))
        ):
            raise RepairRejected("修复决定字段无效或冲突")
        return cls(action, " ".join(safe_diagnostic(reason).split())[:400], target)


@dataclass(frozen=True)
class RepairMenu:
    """每个选项绑定宿主已解析的执行者，避免回复自行指定模型。"""

    actions: tuple[str, ...]
    candidates: dict[str, ModelSelection]
    remaining: int

    def instruction(self) -> str:
        """生成本次可用动作菜单。"""
        return (
            f"\n本次可选动作 {json.dumps(self.actions)}，剩余返工上限 {self.remaining}。"
            f"可委派预设 {json.dumps([key[9:] for key in self.candidates if key.startswith('delegate:')])}。"
            "按现场选择，首次即可自修 repair_self，也可以持续交回原执行者 retry。"
            "delegate 仅可指定菜单内的一个 target。blocked 需说明已完成部分和待人决定的问题。"
            "失败时提供 action、reason（依据及修复范围），仅 delegate 附 target。禁止输出凭据。"
        )

    def authorize(self, decision: RepairDecision, config: AppConfig) -> ModelSelection | None:
        """对照原菜单和当前可写权限二次校验。

        Args:
            decision: 本次决定。
            config: 当前执行配置。
        Returns:
            对应的执行身份，非写操作返回空。
        Raises:
            RepairRejected: 动作或目标失效。
        """
        from backend.core.use_cases.verifier_led_repair import can_agent_write_in_run_profile

        if decision.action not in self.actions:
            if self.remaining == 0 and decision.action in WRITE_ACTIONS:
                raise RepairRejected("本轮返工预算已耗尽")
            raise RepairRejected(f"动作未授权：{decision.action}")
        if decision.action not in WRITE_ACTIONS:
            return None
        key = f"delegate:{decision.target}" if decision.target else decision.action
        selected = self.candidates.get(key)
        if not selected or not can_agent_write_in_run_profile(selected.agent, config):
            raise RepairRejected("目标未获写入授权")
        if decision.target and (
            decision.target not in config.agent_presets
            or resolve_model_selection(decision.target, config) != selected
        ):
            raise RepairRejected("委派预设已变化")
        return selected


@dataclass(frozen=True)
class RepairActors:
    """冻结原执行者与实际判断者，禁止按标签猜测。"""

    reviewer: ModelSelection
    original: ModelSelection | None
    issue: IssueSummary | None = None

    def menu(self, policy: RepairPolicy, config: AppConfig, remaining: int) -> RepairMenu:
        """按授权范围收窄本轮动作。

        Args:
            policy: 节点声明。
            config: 本轮执行配置。
            remaining: 下一写节点可用次数。
        Returns:
            只含可执行目标的菜单。
        """
        from backend.core.use_cases.verifier_led_repair import can_agent_write_in_run_profile

        candidates = {}
        if remaining > 0:
            proposed = {"retry": self.original, "repair_self": self.reviewer}
            for preset in policy.delegates:
                if preset in config.agent_presets:
                    proposed[f"delegate:{preset}"] = resolve_model_selection(preset, config)
            for key, selected in proposed.items():
                if key.split(":")[0] not in policy.actions or not selected:
                    continue
                if not can_agent_write_in_run_profile(selected.agent, config):
                    continue
                setting = {"retry": "executor", "repair_self": "self"}.get(key, selected.agent)
                resolved = resolve_repair_agent(
                    setting,
                    issue=self.issue,
                    config=config,
                    reviewing_agent=self.reviewer.agent,
                    executor_agent=self.original.agent if self.original else None,
                )
                if resolved == selected.agent:
                    candidates[key] = selected
        available = {key.split(":")[0] for key in candidates}
        return RepairMenu(
            tuple(a for a in policy.actions if a not in WRITE_ACTIONS or a in available),
            candidates,
            max(0, remaining),
        )


def validate_repair_graph(graph: WorkflowDefinition) -> None:
    """验证自定义选择的生产者、允许的结果边和有限返工回路。

    Args:
        graph: 已完成基础连线校验的定义。
    Raises:
        ValueError: 缺少单写入者、明确的复核路径或有限上限。
    """
    nodes = {node.id: node for node in graph.nodes}
    for review in graph.nodes:
        if review.capability != "agent.lifecycle":
            continue
        routes = {edge.on_result: edge.target for edge in graph.edges if edge.source == review.id}
        if "repair_decision" not in review.parameters:
            if WRITE_ACTIONS.intersection(routes) or "blocked" in routes:
                raise ValueError("未启用返工选择的节点不能连接自主动作")
            continue
        policy = RepairPolicy.model_validate(review.parameters["repair_decision"])
        writes = WRITE_ACTIONS.intersection(policy.actions)
        if (
            review.parameters.get("role") != "review"
            or "goal" in review.parameters
            or node_execution_policy(review).get("timeout_resume_attempts")
            or review.retry_budget
            or set(routes) - {"approved"} != writes
        ):
            raise ValueError("自主判断仅用于独立 review，写动作必须逐项连线，阻塞和异常必须停止")
        if not writes:
            continue
        writers = {routes[action] for action in writes}
        if len(writers) != 1:
            raise ValueError("同次修复共享一个有界执行节点")
        writer = nodes[writers.pop()]
        origins = [e for e in graph.edges if e.target == review.id and e.source != writer.id]
        if (
            writer.capability != "agent.lifecycle"
            or writer.parameters.get("role") != "implementation"
            or set(writer.parameters) - {"role", "instructions", "execution_policy"}
            or "builder" in writer.inputs
            or node_execution_policy(writer).get("timeout_resume_attempts")
            or writer.retry_budget
            or not writer.max_activations
            or not review.max_activations
            or any(
                e.source != review.id or e.on_result not in writes
                for e in graph.edges
                if e.target == writer.id
            )
            or [(e.on_result, e.target) for e in graph.edges if e.source == writer.id]
            != [("success", review.id)]
            or len(origins) != 1
            or origins[0].on_result != "success"
            or nodes[origins[0].source].capability != "agent.lifecycle"
            or nodes[origins[0].source].parameters.get("role") != "implementation"
        ):
            raise ValueError("返工必须绑定原实现、单独的有限写节点及返回同一检查的成功边")
