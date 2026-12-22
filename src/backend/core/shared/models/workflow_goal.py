"""自定义 Agent 节点的目标与文件交付契约。"""

from pathlib import PurePosixPath, PureWindowsPath

from pydantic import BaseModel, ConfigDict, Field, StrictInt, field_validator

from backend.core.shared.models.workflow import WorkflowNode, is_safe_workflow_relative_path


class WorkflowGoal(BaseModel):
    """单次节点激活拥有的交付条件和执行上限。"""

    model_config = ConfigDict(extra="forbid", frozen=True, str_strip_whitespace=True)
    objective: str = Field(min_length=1, max_length=8000)
    expected_outputs: list[str] = Field(min_length=1, max_length=32)
    max_turns: StrictInt = Field(default=4, ge=1, le=20)
    token_budget: StrictInt = Field(default=90000, ge=1, le=1000000)

    @field_validator("expected_outputs")
    @classmethod
    def validate_paths(cls, paths: list[str]) -> list[str]:
        """只允许不含模板的仓库相对文件名，禁止平台相关的上跳和根路径。"""
        for path in paths:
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
        if len(set(paths)) != len(paths):
            raise ValueError("goal.expected_outputs 不能重复。")
        return paths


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
    return WorkflowGoal.model_validate(node.parameters["goal"])
