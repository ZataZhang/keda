"""协调服务的机器凭据、GitHub 适配器和账本装配。"""

from __future__ import annotations

import os
from pathlib import Path

from backend.core.shared.interfaces.coordinated_merge_authority import CoordinationAuthorityError
from backend.core.shared.models.coordinated_authority import CoordinatedAuthorityServerSettings
from backend.infrastructure.config.coordinated_authority_server import read_private_authority_file
from backend.infrastructure.config.settings import AgentRunnerSettings
from backend.infrastructure.coordinated_authority_git import CoordinatedGitDiffReader
from backend.infrastructure.github_coordinated_host import GitHubCoordinatedHost
from backend.infrastructure.github_coordinated_writer import GitHubCoordinatedTransport
from backend.infrastructure.persistence.coordinated_authority_ledger import (
    SqliteCoordinatedAuthorityLedger,
)


def load_authority_runner_settings() -> AgentRunnerSettings:
    """重新读取显式私有的机器登记，识别运行期间的配置变化。"""
    registry = os.environ.get("KEDACODE_CONFIG", "").strip()
    if not registry or os.name == "nt":
        raise ValueError("Private authority registry is not configured.")
    read_private_authority_file(Path(registry))
    return AgentRunnerSettings()


def create_authority_git_diff_reader() -> CoordinatedGitDiffReader:
    """为服务端登记仓库创建固定的只读 Git 扫描端口。"""
    return CoordinatedGitDiffReader()


def create_coordinated_authority_components(
    settings: CoordinatedAuthorityServerSettings,
) -> tuple[SqliteCoordinatedAuthorityLedger, GitHubCoordinatedHost, str]:
    """从指定环境变量读取凭据，不记录密钥或在账本中保存。"""
    client_token = os.environ.get(settings.client_token_env, "")
    github_token = os.environ.get(settings.github_token_env, "")
    if (
        len(client_token) < 32
        or not github_token
        or client_token == github_token
        or any(ord(char) < 33 or ord(char) > 126 for char in client_token + github_token)
    ):
        raise CoordinationAuthorityError("Coordination credentials are unavailable.")
    host = GitHubCoordinatedHost(
        GitHubCoordinatedTransport(github_token),
        settings.writer_app_id,
        settings.writer_actor_id,
        settings.policy_version,
    )
    ledger = SqliteCoordinatedAuthorityLedger(settings.database_path)
    return ledger, host, client_token
