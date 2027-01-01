"""协调服务由机器级配置提供的启动参数。"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class CoordinatedAuthorityServerSettings:
    """服务自身的持久化、身份、范围和凭据环境变量名。"""

    database_path: Path
    listen_port: int
    authority_id: str
    policy_version: str
    writer_app_id: int
    writer_actor_id: int
    principal: str
    repository_nodes: frozenset[str]
    can_approve: bool
    can_execute: bool
    client_token_env: str
    github_token_env: str


class CoordinatedAuthorityDisabled(ValueError):
    """机器配置未显式启用协调服务。"""
