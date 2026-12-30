"""凭本机执行权校正旧版续跑在任务中心的显示。"""

from __future__ import annotations

import logging
import socket
from collections.abc import Mapping
from dataclasses import replace
from pathlib import Path

from backend.core.shared.interfaces.runner_console import IRunHistoryStore
from backend.core.use_cases.runtime_task_observation import (
    RuntimeObservationContext,
    parse_runtime_timestamp,
)
from backend.core.shared.models.platform_support import is_process_alive
from backend.core.use_cases.agent_runner_blocked_claim import (
    read_claim_owner_pid,
    worktree_claim_lock_path,
)
from backend.core.use_cases.issue_workspace import local_issue_worktree_paths
from backend.core.use_cases.runtime_history_identity import _issue_identity
from backend.core.shared.models.runtime_task import RuntimeTask, RuntimeTaskStatus

_logger = logging.getLogger(__name__)


def reconcile_local_resumes(
    tasks: list[RuntimeTask],
    store: IRunHistoryStore | None,
    repository_paths: Mapping[str, Path] | None,
    context: RuntimeObservationContext,
) -> list[RuntimeTask]:
    """用本机活动交付节点或持有工作树锁的恢复主图补齐缺失的会话，只修正看板读数。

    Args:
        tasks: 已核对终态与远端认领的任务。
        store: 本机只读运行账本。
        repository_paths: 注册仓库路径，不能从工作流输入拼接文件系统路径。
        context: 本轮参考时间及不可用来源。

    Returns:
        保留原始标签，仅对归属明确的任务显示本机续跑。
    """
    if not repository_paths or store is None:
        return tasks
    candidates = {
        (task.repo_id, task.issue_number): index
        for index, task in enumerate(tasks)
        if task.executor_is_local is not False
        and not task.local_run_superseded
        and (
            (task.status is RuntimeTaskStatus.WAITING and task.waiting_reason == "queued")
            or (
                task.status is RuntimeTaskStatus.RUNNING
                and not task.finished_at
                and not (task.invocation_run_id or "").startswith("workflow:")
            )
        )
    }
    if not candidates:
        return tasks
    try:
        claims = store.local_recovery_claims()
    except Exception as exc:  # noqa: BLE001 - 旧库缺表或读失败时保留原任务状态。
        _logger.warning("读取本机恢复认领失败：%s", exc)
        context.unavailable_sources.add("workflow_runs")
        return tasks
    reconciled = tasks.copy()
    for key in candidates.keys() & claims.keys():
        index = candidates[key]
        task = tasks[index]
        repo_path = repository_paths.get(task.repo_id)
        run_id, created_at, url, owner_pid, workflow_id = claims[key]
        identity = _issue_identity(url) if isinstance(url, str) else None
        start = parse_runtime_timestamp(created_at)
        finished = parse_runtime_timestamp(task.finished_at)
        if (
            not repo_path
            or not identity
            or identity[1] != task.issue_number
            or identity != _issue_identity(task.issue_url)
            or not start
            or start > context.reference_time
            or (finished and finished >= start)
            or type(owner_pid) is not int
            or owner_pid <= 0
        ):
            continue
        try:
            if not is_process_alive(owner_pid):
                continue
            if workflow_id == "delivery":
                # 手动交付在认领节点即持有工作流执行权，此时可能还没有工作树。
                if task.status is not RuntimeTaskStatus.WAITING or task.sync_error:
                    continue
                reason = "本机交付工作流正在执行，已核对活动节点和认领进程"
            else:
                paths = local_issue_worktree_paths(repo_path, task.issue_number)
                if (
                    len(paths) != 1
                    or read_claim_owner_pid(worktree_claim_lock_path(paths[0])) != owner_pid
                ):
                    continue
                reason = "本机正在续跑，已核对工作流认领和工作树锁"
        except (OSError, ValueError, IndexError, OverflowError):
            continue
        reconciled[index] = replace(
            task,
            status=RuntimeTaskStatus.RUNNING,
            status_reason=reason,
            invocation_run_id=f"workflow:{run_id}",
            started_at=created_at,
            finished_at=None,
            duration_seconds=(context.reference_time - start).total_seconds(),
            waiting_reason=None,
            phase=None,
            agent=None,
            model=None,
            preset=None,
            attempt_number=None,
            last_outcome=None,
            last_error_summary=None,
            failure_stage=None,
            failure_reason=None,
            failed_executors=(),
            executor_host=socket.gethostname(),
            executor_is_local=True,
            executor_role="running",
        )
    return reconciled
