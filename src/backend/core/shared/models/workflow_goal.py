"""自定义 Agent 节点的目标、驱动策略与文件交付校验。"""

from pathlib import PurePosixPath, PureWindowsPath

from backend.core.shared.models.workflow import (
    WorkflowGoal,
    WorkflowNode,
    is_safe_workflow_relative_path,
)


def workflow_goal(node: WorkflowNode) -> WorkflowGoal | None:
    """在保存和执行冻结定义时共用检查，禁止结果未明时自动重放。"""
    if node.capability != "agent.lifecycle" or "goal" not in node.parameters:
        return None
    if node.retry_budget:
        raise ValueError("Goal 必须使用 retry_budget=0，不能自动重放整次激活。")
    role = node.parameters.get("role")
    if (
        not isinstance(role, str)
        or not role.strip()
        or role
        in {
            "content_generation",
            "planner",
            "verifier",
            "review",
            "security_review",
            "deliberate",
            "supervisor",
            "closeout",
        }
    ):
        raise ValueError("Goal 仅支持可写、以 success 交付的 Agent 角色。")
    goal = WorkflowGoal.model_validate(node.parameters["goal"])
    if not (*goal.expected_outputs, *goal.checks):
        raise ValueError("Goal 至少需要一项 checks 或 expected_outputs。")
    for path in goal.expected_outputs:
        if (
            not is_safe_workflow_relative_path(path)
            or PureWindowsPath(path).root
            or PurePosixPath(path).as_posix() != path
            or path == "."
            or any(char in path for char in ("\\", "\x00", ":", "{", "}", "\n", "\r"))
            or any(
                part.lower() in {".git", ".agent-runner", ".kedacode"}
                for part in PurePosixPath(path).parts
            )
        ):
            raise ValueError("goal.expected_outputs 仅允许仓库内的普通相对文件路径。")
    if len(set(goal.expected_outputs)) != len(goal.expected_outputs):
        raise ValueError("goal.expected_outputs 不能重复。")
    return goal


__all__ = ["WorkflowGoal", "workflow_goal"]
