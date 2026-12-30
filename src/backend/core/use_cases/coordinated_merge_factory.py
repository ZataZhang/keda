"""装配受限 GitHub 读取端口，供协调合并预览使用。"""

from pathlib import Path

from backend.core.shared.interfaces.agent_runner import IGitHubClient, IProcessRunner
from backend.core.shared.interfaces.coordinated_merge_drafts import ICoordinatedMergeDraftStore
from backend.engines.agent_runner.factory import create_github_client
from backend.infrastructure.coordinated_merge_read_runner import CoordinatedMergeReadRunner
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
