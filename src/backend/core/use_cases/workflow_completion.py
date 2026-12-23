"""工作流完成条件、批准命令与逐项证据判断。"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, StrictInt, model_validator

from backend.core.shared.models.workflow import (
    WorkflowDefinition,
    WorkflowGoal,
    is_safe_workflow_env_allowlist,
    is_safe_workflow_relative_path,
)

CompletionVerdict = Literal["complete", "incomplete", "blocked", "unknown"]
CompletionEvidenceStatus = CompletionVerdict

_CHECK_ID_PATTERN = r"^[a-zA-Z0-9][a-zA-Z0-9._-]{0,63}$"
_REPOSITORY_PATTERN = r"^[^/\s]+/[^/\s]+$"


class CompletionCheck(BaseModel):
    """一项静态声明的完成证据条件。"""

    model_config = ConfigDict(extra="forbid", frozen=True)

    id: str = Field(pattern=_CHECK_ID_PATTERN)
    type: Literal["file", "git", "issue", "command"]
    path: str | None = None
    rule: Literal["exists", "nonempty", "changed", "changed_nonempty"] | None = None
    repository: str | None = Field(default=None, pattern=_REPOSITORY_PATTERN)
    number: StrictInt | None = Field(default=None, gt=0)
    state: Literal["open", "closed"] | None = None
    check_id: str | None = Field(default=None, pattern=_CHECK_ID_PATTERN)

    @model_validator(mode="after")
    def _validate_type_fields(self) -> CompletionCheck:
        """限制每类条件只能携带自己的参数。"""
        present_fields = {
            field_name
            for field_name in ("path", "rule", "repository", "number", "state", "check_id")
            if getattr(self, field_name) is not None
        }
        required_by_type = {
            "file": {"path", "rule"},
            "git": set(),
            "issue": {"repository", "number", "state"},
            "command": {"check_id"},
        }
        required_fields = required_by_type[self.type]
        if present_fields != required_fields:
            missing_fields = sorted(required_fields - present_fields)
            unknown_fields = sorted(present_fields - required_fields)
            raise ValueError(
                f"条件 {self.id} 的 {self.type} 参数不匹配："
                f"缺少={missing_fields}，不适用={unknown_fields}。"
            )
        if self.type == "file":
            if (
                self.path is None
                or not is_safe_workflow_relative_path(self.path)
                or not Path(self.path).parts
            ):
                raise ValueError(f"条件 {self.id} 的 file.path 必须是仓库内相对路径。")
            object.__setattr__(self, "path", Path(self.path).as_posix())
        return self


class CompletionEvidence(BaseModel):
    """一个条件从真实证据源得到的脱敏观测。"""

    model_config = ConfigDict(extra="forbid", frozen=True)

    id: str = Field(pattern=_CHECK_ID_PATTERN)
    status: CompletionEvidenceStatus
    source: str = Field(min_length=1, max_length=120)
    summary: str = Field(min_length=1, max_length=2048)


class ApprovedCompletionCommand(BaseModel):
    """仓库明确批准的固定参数只读检查命令。"""

    model_config = ConfigDict(extra="forbid", frozen=True)

    argv: tuple[str, ...] = Field(min_length=1, max_length=32)
    cwd: str = "."
    timeout_seconds: StrictInt = Field(default=30, ge=1, le=300)
    env_allowlist: tuple[str, ...] = Field(default_factory=tuple, max_length=32)
    read_only: Literal[True]

    @model_validator(mode="after")
    def _validate_command_boundary(self) -> ApprovedCompletionCommand:
        """拒绝空参数、越界目录和非法环境变量名。"""
        if any(not argument.strip() for argument in self.argv):
            raise ValueError("批准命令的 argv 不能包含空白参数。")
        if not is_safe_workflow_relative_path(self.cwd):
            raise ValueError("批准命令的 cwd 必须是仓库内相对路径。")
        if not is_safe_workflow_env_allowlist(list(self.env_allowlist)):
            raise ValueError("批准命令的 env_allowlist 必须是环境变量名数组。")
        return self


class CompletionCommandRegistry(BaseModel):
    """`.kedacode/completion-checks.json` 的版本化内容。"""

    model_config = ConfigDict(extra="forbid", frozen=True)

    schema_version: Literal[1]
    checks: Mapping[str, ApprovedCompletionCommand] = Field(max_length=64)

    @model_validator(mode="after")
    def _validate_check_ids(self) -> CompletionCommandRegistry:
        """保持注册表键与条件引用使用同一受限标识。"""
        import re

        for check_id in self.checks:
            if re.fullmatch(_CHECK_ID_PATTERN, check_id) is None:
                raise ValueError(f"批准命令 ID 非法：{check_id}。")
        return self


def definition_uses_issue_checks(workflow_definition: WorkflowDefinition) -> bool:
    """判断定义是否包含需要只读 Issue 客户端的条件。

    Args:
        workflow_definition: 当前或冻结的工作流定义。

    Returns:
        任一 completion_check 声明 issue 条件时为 ``True``。
    """
    for workflow_node in workflow_definition.nodes:
        raw_checks: object = []
        if workflow_node.capability == "tool.completion_check":
            raw_checks = workflow_node.parameters.get("checks")
        elif workflow_node.capability == "agent.lifecycle":
            raw_goal = workflow_node.parameters.get("goal")
            if isinstance(raw_goal, dict):
                raw_checks = raw_goal.get("checks")
        if not isinstance(raw_checks, (list, tuple)):
            continue
        if any(
            isinstance(raw_check, dict) and raw_check.get("type") == "issue"
            for raw_check in raw_checks
        ):
            return True
    return False


def validate_completion_checks(raw_checks: object) -> tuple[CompletionCheck, ...]:
    """校验完成条件的静态结构、条目上限和唯一标识。

    Args:
        raw_checks: 工作流节点中的原始 checks 参数。

    Returns:
        按声明顺序排列的不可变条件元组。

    Raises:
        ValueError: 条件为空、超过 32 条、类型非法或标识重复。
    """
    if not isinstance(raw_checks, list) or not 1 <= len(raw_checks) <= 32:
        raise ValueError("completion_check.checks 必须包含 1 到 32 项条件。")
    completion_checks = tuple(CompletionCheck.model_validate(raw_check) for raw_check in raw_checks)
    check_ids = [completion_check.id for completion_check in completion_checks]
    if len(set(check_ids)) != len(check_ids):
        raise ValueError("completion_check.checks 的条件 id 必须唯一。")
    return completion_checks


def validate_goal_completion_checks(goal: WorkflowGoal | None) -> tuple[CompletionCheck, ...]:
    """将 Goal 产物展开为文件条件，与显式检查共用数量和标识约束。

    Args:
        goal: 节点声明的目标。

    Returns:
        按显式检查、声明产物顺序排列的完成条件。

    Raises:
        ValueError: 未声明条件、条件非法或合并后超限、标识冲突。
    """
    if goal is None or not (goal.checks or goal.expected_outputs):
        raise ValueError("goal 至少需要一项 checks 或 expected_outputs。")
    expected_output_checks = [
        {
            "id": f"expected-output-{output_index}",
            "type": "file",
            "path": output_path,
            "rule": "changed_nonempty",
        }
        for output_index, output_path in enumerate(goal.expected_outputs, start=1)
    ]
    return validate_completion_checks([*goal.checks, *expected_output_checks])


def evaluate_completion(
    completion_checks: Sequence[CompletionCheck],
    evidence_observations: Sequence[CompletionEvidence],
    *,
    baseline_ref: Mapping[str, object],
) -> dict[str, object]:
    """按全部必需证据计算完成结论，不用缺失或冲突证据猜测成功。

    Args:
        completion_checks: 已校验的条件声明。
        evidence_observations: 各证据源返回的逐项观测。
        baseline_ref: 生产者在执行前保存的显式基线引用。

    Returns:
        可写入 ``outputs.completion`` 的 verdict、逐项检查、缺口和基线。

    Raises:
        ValueError: 证据标识未知、重复，或条件声明为空。
    """
    if not completion_checks:
        raise ValueError("完成判断至少需要一项条件。")
    observations_by_id: dict[str, CompletionEvidence] = {}
    for evidence_observation in evidence_observations:
        if evidence_observation.id in observations_by_id:
            raise ValueError(f"条件 {evidence_observation.id} 出现了冲突的重复证据。")
        observations_by_id[evidence_observation.id] = evidence_observation
    declared_ids = {completion_check.id for completion_check in completion_checks}
    unknown_observation_ids = sorted(set(observations_by_id) - declared_ids)
    if unknown_observation_ids:
        raise ValueError(f"收到未声明条件的证据：{unknown_observation_ids}。")

    check_results: list[dict[str, object]] = []
    for completion_check in completion_checks:
        evidence_observation = observations_by_id.get(completion_check.id)
        if evidence_observation is None:
            evidence_observation = CompletionEvidence(
                id=completion_check.id,
                status="unknown",
                source="missing",
                summary="没有取得该条件的证据，无法判断完成。",
            )
        check_results.append(
            {
                "id": completion_check.id,
                "type": completion_check.type,
                "status": evidence_observation.status,
                "source": evidence_observation.source,
                "summary": evidence_observation.summary,
            }
        )

    statuses = {str(check_result["status"]) for check_result in check_results}
    verdict: CompletionVerdict = "complete"
    if "unknown" in statuses:
        verdict = "unknown"
    elif "blocked" in statuses:
        verdict = "blocked"
    elif "incomplete" in statuses:
        verdict = "incomplete"
    gaps = [
        {
            "id": check_result["id"],
            "status": check_result["status"],
            "summary": check_result["summary"],
        }
        for check_result in check_results
        if check_result["status"] != "complete"
    ]
    return {
        "verdict": verdict,
        "checks": check_results,
        "gaps": gaps,
        "baseline_ref": dict(baseline_ref),
    }


__all__ = [
    "ApprovedCompletionCommand",
    "CompletionCheck",
    "CompletionCommandRegistry",
    "CompletionEvidence",
    "CompletionEvidenceStatus",
    "CompletionVerdict",
    "definition_uses_issue_checks",
    "evaluate_completion",
    "validate_completion_checks",
    "validate_goal_completion_checks",
]
