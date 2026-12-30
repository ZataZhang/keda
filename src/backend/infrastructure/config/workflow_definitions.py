"""内置与仓库工作流 JSON 定义的安全文件存储。"""

from __future__ import annotations

import json
import os
import re
import tempfile
from importlib.resources import files
from pathlib import Path

from backend.core.shared.interfaces.workflow import (
    IWorkflowDefinitionRepository,
    WorkflowRevisionConflict,
)
from backend.core.shared.models.workflow import (
    RepairPolicy,
    WorkflowDefinition,
    workflow_definition_digest,
)
from backend.infrastructure.file_lock import file_lock

_WORKFLOW_ID_PATTERN = re.compile(r"^[a-z0-9][a-z0-9._-]{0,63}$")
_BUILTIN_WORKFLOW_IDS = ("delivery", "discussion")


class JsonWorkflowDefinitionRepository(IWorkflowDefinitionRepository):
    """从随包模板和仓库 `.kedacode/workflows/` 读取工作流定义。"""

    def list_definitions(self, repository_root: Path) -> list[tuple[WorkflowDefinition, str]]:
        """列出内置与仓库工作流，拒绝相同 ID 的覆盖。

        Args:
            repository_root: 当前目标仓库根目录。

        Returns:
            定义和来源元组，按 ID 排序。
        """
        definitions_by_id = {
            workflow_definition.id: (workflow_definition, "builtin")
            for workflow_definition in self._load_builtin_definitions()
        }
        workflow_directory = self._resolve_workflow_directory(repository_root, create=False)
        if workflow_directory.exists():
            for definition_path in sorted(workflow_directory.glob("*.json")):
                workflow_definition = self._load_custom_definition(definition_path)
                if workflow_definition.id in definitions_by_id:
                    raise ValueError(f"仓库工作流 {workflow_definition.id} 与内置模板 ID 冲突。")
                definitions_by_id[workflow_definition.id] = (workflow_definition, "repository")
        return [definitions_by_id[workflow_id] for workflow_id in sorted(definitions_by_id)]

    def get_definition(
        self, repository_root: Path, workflow_id: str
    ) -> tuple[WorkflowDefinition, str]:
        """按稳定 ID 读取仓库定义或内置模板。

        Args:
            repository_root: 当前目标仓库根目录。
            workflow_id: 工作流稳定 ID。

        Returns:
            工作流定义及 ``builtin`` / ``repository`` 来源。

        Raises:
            FileNotFoundError: 没有匹配的定义。
        """
        self._validate_workflow_id(workflow_id)
        custom_path = self._definition_path(repository_root, workflow_id, create=False)
        if custom_path.is_file():
            return self._load_custom_definition(custom_path), "repository"
        for builtin_definition in self._load_builtin_definitions():
            if builtin_definition.id == workflow_id:
                return builtin_definition, "builtin"
        raise FileNotFoundError(f"找不到工作流：{workflow_id}。")

    def get_builtin_template(self, workflow_id: str) -> WorkflowDefinition:
        """读取一个只读内置模板供创建仓库副本。

        Args:
            workflow_id: 内置模板 ID。

        Returns:
            内置定义。

        Raises:
            FileNotFoundError: ID 不是内置模板。
        """
        for builtin_definition in self._load_builtin_definitions():
            if builtin_definition.id == workflow_id:
                return builtin_definition
        raise FileNotFoundError(f"找不到内置工作流模板：{workflow_id}。")

    def save_definition(
        self,
        repository_root: Path,
        definition: WorkflowDefinition,
        expected_revision: str | None,
    ) -> WorkflowDefinition:
        """在写锁内比较 revision，并以同目录原子替换保存 JSON。

        Args:
            repository_root: 当前目标仓库根目录。
            definition: 完整的待保存工作流。
            expected_revision: 已有 revision；创建时为 ``None``。

        Returns:
            已保存的不可变定义。

        Raises:
            FileExistsError: 新建 ID 已存在。
            WorkflowRevisionConflict: 磁盘 revision 不等于预期值。
        """
        self._validate_workflow_id(definition.id)
        workflow_path = self._definition_path(repository_root, definition.id, create=True)
        workflow_path.parent.mkdir(parents=True, exist_ok=True)
        lock_path = workflow_path.with_name(f"{workflow_path.name}.lock")
        with file_lock(lock_path, timeout_seconds=10):
            current_revision: str | None = None
            if workflow_path.is_file():
                current_definition = self._load_custom_definition(workflow_path)
                current_revision = current_definition.revision
            if current_revision != expected_revision:
                if expected_revision is None:
                    raise FileExistsError(f"工作流 ID {definition.id} 已存在。")
                raise WorkflowRevisionConflict(
                    f"工作流 {definition.id} 版本已变化：期望 {expected_revision}，"
                    f"当前为 {current_revision or '不存在'}。"
                )
            saved_definition = definition.model_copy(
                update={"revision": workflow_definition_digest(definition)}
            )
            self._atomic_write_json(workflow_path, saved_definition)
            return saved_definition

    def _load_builtin_definitions(self) -> list[WorkflowDefinition]:
        """从 wheel package data 读取并解析随包 JSON 模板。"""
        template_directory = files("backend.engines.agent_runner.templates").joinpath("workflows")
        return [
            WorkflowDefinition.model_validate_json(
                template_directory.joinpath(f"{workflow_id}.json").read_text(encoding="utf-8")
            )
            for workflow_id in _BUILTIN_WORKFLOW_IDS
        ]

    @staticmethod
    def _load_custom_definition(definition_path: Path) -> WorkflowDefinition:
        """读取仓库文件并确认其 revision 与正文摘要一致。"""
        workflow_definition = WorkflowDefinition.model_validate_json(
            definition_path.read_text(encoding="utf-8")
        )
        expected_revision = workflow_definition_digest(workflow_definition)
        if workflow_definition.revision != expected_revision:
            raise ValueError(
                f"工作流 {workflow_definition.id} 的 revision 与文件内容不匹配："
                f"声明 {workflow_definition.revision}，当前摘要 {expected_revision}。"
            )
        if definition_path.stem != workflow_definition.id:
            raise ValueError(
                f"工作流文件名 {definition_path.name} 与内部 ID {workflow_definition.id} 不一致。"
            )
        return workflow_definition

    @classmethod
    def _definition_path(cls, repository_root: Path, workflow_id: str, *, create: bool) -> Path:
        """解析目标 JSON 路径并防止仓库内的符号链接越界。"""
        cls._validate_workflow_id(workflow_id)
        workflow_directory = cls._resolve_workflow_directory(repository_root, create=create)
        definition_path = workflow_directory / f"{workflow_id}.json"
        resolved_path = definition_path.resolve()
        repository_path = repository_root.expanduser().resolve()
        if not resolved_path.is_relative_to(repository_path):
            raise ValueError("工作流路径解析到目标仓库之外，拒绝读写。")
        return definition_path

    @staticmethod
    def _resolve_workflow_directory(repository_root: Path, *, create: bool) -> Path:
        """获取受仓库根目录约束的工作流目录。"""
        resolved_repository_root = repository_root.expanduser().resolve()
        if not resolved_repository_root.is_dir():
            raise ValueError(f"目标仓库目录不存在：{repository_root}。")
        state_directory = resolved_repository_root / ".kedacode"
        resolved_state_directory = state_directory.resolve()
        if not resolved_state_directory.is_relative_to(resolved_repository_root):
            raise ValueError(".kedacode 目录解析到目标仓库之外，拒绝读写。")
        workflow_directory = resolved_repository_root / ".kedacode" / "workflows"
        if create:
            workflow_directory.mkdir(parents=True, exist_ok=True)
        resolved_workflow_directory = workflow_directory.resolve()
        if not resolved_workflow_directory.is_relative_to(resolved_repository_root):
            raise ValueError("工作流目录解析到目标仓库之外，拒绝读写。")
        return workflow_directory

    @staticmethod
    def _validate_workflow_id(workflow_id: str) -> None:
        """拒绝可构造目录穿越的工作流 ID。"""
        if _WORKFLOW_ID_PATTERN.fullmatch(workflow_id) is None:
            raise ValueError("workflow_id 只能包含小写字母、数字、点、下划线和连字符。")

    @staticmethod
    def _atomic_write_json(definition_path: Path, definition: WorkflowDefinition) -> None:
        """将完整 JSON 写入同目录临时文件后原子替换目标。"""
        encoded_definition = json.dumps(
            definition.model_dump(mode="json"),
            ensure_ascii=False,
            indent=2,
        )
        descriptor, temporary_path_text = tempfile.mkstemp(
            prefix=f".{definition_path.name}.", suffix=".tmp", dir=definition_path.parent
        )
        temporary_path = Path(temporary_path_text)
        try:
            os.chmod(temporary_path, 0o644)
            with os.fdopen(descriptor, "w", encoding="utf-8", newline="\n") as temp_file:
                temp_file.write(encoded_definition)
                temp_file.write("\n")
                temp_file.flush()
                os.fsync(temp_file.fileno())
            os.replace(temporary_path, definition_path)
        finally:
            temporary_path.unlink(missing_ok=True)


__all__ = ["JsonWorkflowDefinitionRepository"]


DELIVERY_STEP_NAMES = (
    "delivery",
    "commit",
    "diagnosis",
    "publication",
    "discussion",
    "validation",
    "aggregate",
    "blocked",
    "rework",
    "prd-rework",
    "recovery",
)


def load_delivery_steps(name: str) -> WorkflowDefinition:
    """读取随包阶段图，仅提交和诊断图可附加本机恢复参数。"""
    if name not in DELIVERY_STEP_NAMES:
        raise ValueError(f"未知交付图：{name}")
    path = (
        files("backend.engines.agent_runner.templates")
        .joinpath("workflows")
        .joinpath(f"{name}-stages.json")
    )
    graph = WorkflowDefinition.model_validate_json(path.read_text(encoding="utf-8"))
    return _apply_recovery_overrides(graph) if name in {"commit", "diagnosis"} else graph


def _apply_recovery_overrides(graph: WorkflowDefinition) -> WorkflowDefinition:
    """只允许用户本机覆盖恢复参数，仓库定义不能替换受控子图及执行权限。"""
    from pydantic import TypeAdapter

    from backend.core.shared.models.commit_recovery import (
        CommitRecoveryPolicy,
        DiagnosisPolicy,
        NodeInstruction,
        commit_parameters,
    )
    from backend.core.shared.models.product_identity import state_home

    path = state_home() / "workflow-overrides" / f"{graph.id}.json"
    if path.is_symlink() or path.parent.is_symlink():
        raise ValueError(f"恢复策略文件和目录不能是符号链接：{path}")
    if not path.exists():
        return graph
    if not path.is_file() or path.stat().st_size > 131072:
        raise ValueError(f"恢复策略必须是 128 KiB 以内的普通文件：{path}")
    overrides = json.loads(path.read_text(encoding="utf-8"))
    allowed = (
        {"diagnose": {"instructions", "policy"}}
        if graph.id == "diagnosis"
        else {
            "implement": {"recovery_policy", "recovery_instructions"},
            "prd": {"implementation_instructions", "repair_decision"},
        }
    )
    if not isinstance(overrides, dict) or overrides.keys() - allowed.keys():
        raise ValueError(f"{path} 只接受以下节点：{sorted(allowed)}。")
    for node_id, values in overrides.items():
        if not isinstance(values, dict) or values.keys() - allowed[node_id]:
            raise ValueError(f"{node_id} 存在不支持的恢复参数。")
        parameters = (
            next(node.parameters for node in graph.nodes if node.id == node_id)
            if graph.id == "diagnosis"
            else commit_parameters(graph, f"delivery.{node_id}")
        )
        for key, value in values.items():
            if key == "repair_decision":
                parameters[key] = RepairPolicy.model_validate(value).model_dump(exclude_unset=True)
            elif key in {"recovery_policy", "policy"}:
                if not isinstance(value, dict):
                    raise ValueError(f"{key} 必须是对象。")
                policy_type = DiagnosisPolicy if key == "policy" else CommitRecoveryPolicy
                parameters[key] = policy_type.model_validate(
                    {**parameters[key], **value}
                ).model_dump()
            else:
                parameters[key] = TypeAdapter(NodeInstruction).validate_python(value, strict=True)
    return graph
