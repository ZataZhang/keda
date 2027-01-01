"""装配受限 GitHub 读取端口，供协调合并预览使用。"""

import logging
from pathlib import Path

from backend.core.shared.interfaces.agent_runner import IGitHubClient, IProcessRunner
from backend.core.shared.interfaces.coordinated_merge_drafts import ICoordinatedMergeDraftStore
from backend.core.shared.interfaces.coordinated_merge_authority import (
    CoordinationAuthorityError,
    ICoordinatedMergeAuthority,
)
from backend.core.use_cases.agent_daemon_loops import DaemonMergeQueueStage
from backend.engines.agent_runner.factory import create_github_client
from backend.infrastructure.coordinated_merge_read_runner import CoordinatedMergeReadRunner
from backend.infrastructure.coordinated_merge_authority import HttpCoordinatedMergeAuthority
from backend.infrastructure.persistence.coordinated_merge_drafts import (
    SqliteCoordinatedMergeDraftStore,
)


def create_coordinated_preview_client(
    repo_path: Path, process_runner: IProcessRunner
) -> IGitHubClient:
    """创建只允许向 github.com 发起读取的客户端。"""
    return create_github_client(repo_path, CoordinatedMergeReadRunner(process_runner))


def create_coordinated_draft_store(
    db_path: str, *, read_only: bool = False
) -> ICoordinatedMergeDraftStore:
    """打开本机草稿存储；只读模式不会创建数据库。"""
    return SqliteCoordinatedMergeDraftStore(db_path, read_only=read_only)


def create_coordinated_authority(settings: object) -> ICoordinatedMergeAuthority:
    """按机器级配置装配受信任的协调写入端。"""
    return HttpCoordinatedMergeAuthority(settings)


def create_coordinated_merge_queue_stage(settings: object, interval: int) -> DaemonMergeQueueStage:
    """为 daemon 装配受控队列；凭据不可用时仍保持失败关闭。"""
    authority_settings = getattr(settings, "coordinated_merge_authority", None)
    authority = None
    required = bool(authority_settings and authority_settings.url)
    if required:
        try:
            authority = create_coordinated_authority(authority_settings)
        except CoordinationAuthorityError:
            logging.getLogger(__name__).warning(
                "Coordination authority is unavailable; managed merge queue is paused."
            )
    return DaemonMergeQueueStage(interval, authority, required)
