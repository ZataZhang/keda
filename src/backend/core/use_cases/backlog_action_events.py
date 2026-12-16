"""记录 Backlog 操作审计和生命周期事件。"""

from __future__ import annotations

import logging
from datetime import datetime, timezone

from backend.core.shared.interfaces.runner_console import AuditEntry, IBacklogStore
from backend.core.use_cases.agent_runner_lifecycle import LifecycleEventType, record_lifecycle_event

_logger = logging.getLogger(__name__)


def _now_iso() -> str:
    """返回 UTC 时间的 ISO 8601 表示。"""
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _audit(
    store: IBacklogStore,
    *,
    action: str,
    repo_id: str,
    prd_path: str,
    issue_number: int | None,
    result: str,
    detail: str,
) -> None:
    """追加一条 Backlog 操作审计。"""
    try:
        store.append_audit(
            AuditEntry(
                occurred_at=_now_iso(),
                actor="backlog",
                action=action,
                repo_id=repo_id,
                issue_number=issue_number,
                params_json=f'{{"prd_path": "{prd_path}"}}',
                result=result,
                detail=detail,
            )
        )
    except Exception as exc:  # noqa: BLE001 - audit must not break actions.
        _logger.warning("Failed to audit backlog action %s: %s", action, exc)


def _record_lifecycle(
    store: IBacklogStore,
    *,
    event_type: LifecycleEventType,
    repo_id: str,
    prd_path: str,
    issue_number: int | None,
    trigger: str,
    detail: dict | None = None,
) -> None:
    """旁路记录 backlog 侧的 PRD 生命周期事件（失败不阻断动作）。

    backlog 与 runner 共用同一个 console SQLite 文件，``store`` 同时具备
    lifecycle 账本能力；这里只写“排队 / 启动 / 归档”等 backlog 拥有语义的
    事件，runner 执行内部事件由 runner 自己写，避免同一事实两处猜测。
    """
    record_lifecycle_event(
        store=store,
        repo_id=repo_id,
        prd_path=prd_path,
        issue_number=issue_number,
        trigger=trigger,
        event_type=event_type,
        actor="backlog",
        detail=detail,
    )
