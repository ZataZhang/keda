"""工作流定义与严格运行存储的核心端口。"""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Sequence
from pathlib import Path

from backend.core.shared.models.workflow import (
    WorkflowDefinition,
    WorkflowNodeAttempt,
    WorkflowNodeExecution,
    WorkflowRun,
    WorkflowRunState,
)


class WorkflowIssueActiveError(ValueError):
    """同一仓库的工单已有活动工作流。"""


class WorkflowRevisionConflict(RuntimeError):
    """工作流内容版本与调用方预期版本不一致。"""


class IWorkflowDefinitionRepository(ABC):
    """内置模板与仓库工作流定义的读取、比较和原子写入端口。"""

    @abstractmethod
    def list_definitions(self, repository_root: Path) -> list[tuple[WorkflowDefinition, str]]:
        """列出内置与仓库定义，并附来源。

        Args:
            repository_root: 当前目标仓库根目录。

        Returns:
            工作流定义及 ``builtin`` / ``repository`` 来源。
        """

    @abstractmethod
    def get_definition(
        self, repository_root: Path, workflow_id: str
    ) -> tuple[WorkflowDefinition, str]:
        """按稳定 ID 读取定义及来源。

        Args:
            repository_root: 当前目标仓库根目录。
            workflow_id: 工作流稳定 ID。

        Returns:
            工作流定义及来源。

        Raises:
            FileNotFoundError: 定义不存在。
        """

    @abstractmethod
    def get_builtin_template(self, workflow_id: str) -> WorkflowDefinition:
        """读取只读内置模板。

        Args:
            workflow_id: 内置模板 ID。

        Returns:
            内置定义。

        Raises:
            FileNotFoundError: ID 不是内置模板。
        """

    @abstractmethod
    def save_definition(
        self,
        repository_root: Path,
        definition: WorkflowDefinition,
        expected_revision: str | None,
    ) -> WorkflowDefinition:
        """使用 revision 比较并原子写入仓库定义。

        Args:
            repository_root: 当前目标仓库根目录。
            definition: 完整的待保存定义。
            expected_revision: 现有版本摘要；新建时传 ``None``。

        Returns:
            已保存且带内容摘要 revision 的定义。

        Raises:
            FileExistsError: 新建 ID 已存在。
            RuntimeError: revision 与磁盘版本不匹配。
        """


class IWorkflowRunStore(ABC):
    """工作流运行、节点激活和尝试的严格持久化端口。"""

    def workflow_children(self, roots: Sequence[str]) -> dict[tuple[str, int, str], list[str]]:
        """查找给定主运行的内置子图，未支持父子关系的存储返回空。

        Args:
            roots: 主运行编号。

        Returns:
            以仓库、工单和主运行编号为键的子运行列表。
        """
        return {}

    def memory_binding(self, run_id: str) -> dict | None:
        """仅供执行服务按运行取得私有绑定。"""
        return None

    def record_memory_use(
        self, execution_id: str, attempt_index: int, status: str, invocation_id: str | None
    ) -> None:
        """记录一次尝试的外部记忆使用状态。"""
        raise NotImplementedError

    def memory_history(self, repository_id: str, filters: dict) -> list[dict]:
        """按仓库列出不含私有路径的使用事实。"""
        return []

    @abstractmethod
    def create_run(
        self,
        workflow_run: WorkflowRun,
        initial_executions: Sequence[WorkflowNodeExecution],
        *,
        memory_binding: dict | None = None,
    ) -> WorkflowRun:
        """保存运行快照及其初始待办。

        Args:
            workflow_run: 已冻结工作流定义和版本的运行。
            initial_executions: 同一事务中创建的入口节点待办。
            memory_binding: 显式选择的本机绑定。

        Returns:
            持久化后的运行。
        """

    @abstractmethod
    def get_run(self, run_id: str) -> WorkflowRun | None:
        """读取运行快照及当前状态。

        Args:
            run_id: 稳定运行 ID。

        Returns:
            找到时返回运行记录，否则返回 ``None``。
        """

    @abstractmethod
    def list_active_runs(self, repository_id: str) -> Sequence[WorkflowRun]:
        """列出此仓库尚未终结的持久工作流运行。"""

    @abstractmethod
    def claim_run(self, run_id: str) -> bool:
        """以同机进程身份取得运行调度权，回收已退出进程留下的认领。"""

    @abstractmethod
    def release_run(self, run_id: str) -> None:
        """释放当前进程持有的运行调度权。"""

    @abstractmethod
    def list_executions(self, run_id: str) -> Sequence[WorkflowNodeExecution]:
        """按激活顺序读取节点执行历史。

        Args:
            run_id: 稳定运行 ID。

        Returns:
            该运行的所有节点激活记录。
        """

    @abstractmethod
    def list_attempts(self, run_id: str) -> Sequence[WorkflowNodeAttempt]:
        """按节点激活与尝试序号读取实际调用历史。"""

    @abstractmethod
    def claim_next_execution(
        self, run_id: str, *, force_waiting: bool = False
    ) -> WorkflowNodeExecution | None:
        """以 SQLite CAS 认领待执行节点或等待节点。"""

    @abstractmethod
    def record_execution_inputs(
        self,
        execution_id: str,
        inputs: dict[str, object],
        input_fingerprint: str,
    ) -> WorkflowNodeExecution:
        """在调用能力前严格冻结本次输入及其摘要。"""

    @abstractmethod
    def start_attempt(
        self,
        execution_id: str,
        effective_agent_config: dict[str, object] | None,
        invocation_id: str | None,
    ) -> WorkflowNodeAttempt:
        """严格记录一次真实能力调用开始及实际配置。"""

    @abstractmethod
    def finish_attempt(
        self,
        attempt_id: str,
        state: str,
        error_summary: str | None = None,
    ) -> WorkflowNodeAttempt:
        """严格结束一次能力调用，并保留失败或结果未知事实。"""

    @abstractmethod
    def retry_execution(self, execution_id: str) -> WorkflowNodeExecution:
        """保留本次失败尝试并将同一激活重新排入待办。"""

    @abstractmethod
    def requeue_interrupted_execution(
        self, execution_id: str, *, allowed_states: Sequence[str], reason: str
    ) -> bool:
        """在显式恢复时保留旧尝试并重新排入可核对的工具节点。"""

    @abstractmethod
    def finish_execution(
        self,
        execution: WorkflowNodeExecution,
        successors: Sequence[WorkflowNodeExecution],
        run_state: WorkflowRunState,
        current_commit: str | None = None,
        attempt_id: str | None = None,
    ) -> Sequence[WorkflowNodeExecution]:
        """原子结束当前激活、调用尝试、后续待办和最新提交身份。"""

    @abstractmethod
    def save_waiting_checkpoint(
        self,
        execution_id: str,
        checkpoint: dict[str, object],
        resume_after: str,
        deadline: str,
        result: str,
        outputs: dict[str, object],
        attempt_id: str | None = None,
    ) -> WorkflowNodeExecution:
        """原子保存等待位置和调用结果，再释放当前执行权。"""

    @abstractmethod
    def mark_needs_reconciliation(
        self, execution_id: str, reason: str, attempt_id: str | None = None
    ) -> None:
        """原子记录未知节点结果与关联尝试，等待显式对账。"""


__all__ = ["IWorkflowDefinitionRepository", "IWorkflowRunStore"]
