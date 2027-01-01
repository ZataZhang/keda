"""只从显式指定且权限受限的机器文件读取协调服务配置。"""

from __future__ import annotations

import os
import re
import stat
import tomllib
from pathlib import Path

from backend.core.shared.interfaces.coordinated_authority_ledger import (
    COORDINATED_IDENTIFIER,
    COORDINATED_REPOSITORY_NODE,
)
from backend.core.shared.models.coordinated_authority import (
    CoordinatedAuthorityDisabled,
    CoordinatedAuthorityServerSettings,
)

_KEYS = frozenset(
    {
        "enabled",
        "database_path",
        "listen_port",
        "authority_id",
        "policy_version",
        "writer_app_id",
        "writer_actor_id",
        "principal",
        "repository_nodes",
        "can_approve",
        "can_execute",
        "client_token_env",
        "github_token_env",
    }
)
_ENV_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]{0,127}\Z")


def read_private_authority_file(path: Path) -> bytes:
    """读取服务所有者的私有配置文件，不跟随文件符号链接。"""
    if not path.is_absolute() or path.is_symlink():
        raise ValueError("Invalid authority configuration path.")
    if os.name != "nt" and path.parent.stat().st_mode & 0o022:
        raise ValueError("Authority configuration directory is not private.")
    descriptor = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
    try:
        info = os.fstat(descriptor)
        if (
            not stat.S_ISREG(info.st_mode)
            or info.st_size > 65536
            or (os.name != "nt" and (info.st_mode & 0o077 or info.st_uid != os.geteuid()))
        ):
            raise ValueError("Authority configuration is not a private regular file.")
        with os.fdopen(descriptor, "rb", closefd=False) as stream:
            encoded = stream.read(65537)
    finally:
        os.close(descriptor)
    if len(encoded) > 65536:
        raise ValueError("Authority configuration is too large.")
    return encoded


def load_coordinated_authority_server_settings(path: Path) -> CoordinatedAuthorityServerSettings:
    """读取私有 TOML，拒绝隐式启用、未知字段和不完整范围。"""
    encoded = read_private_authority_file(path)
    root = tomllib.loads(encoded.decode("utf-8"))
    section = root.get("coordinated_authority")
    if not isinstance(section, dict) or section.get("enabled") is not True:
        raise CoordinatedAuthorityDisabled("Coordination authority is disabled.")
    if set(root) != {"coordinated_authority"} or set(section) != _KEYS:
        raise ValueError("Authority configuration fields are invalid.")
    nodes = section["repository_nodes"]
    env_names = (section["client_token_env"], section["github_token_env"])
    if (
        not isinstance(section["database_path"], str)
        or not Path(section["database_path"]).is_absolute()
        or type(section["listen_port"]) is not int
        or not 0 <= section["listen_port"] <= 65535
        or any(
            not isinstance(section[key], str)
            or COORDINATED_IDENTIFIER.fullmatch(section[key]) is None
            for key in ("authority_id", "policy_version", "principal")
        )
        or any(
            type(section[key]) is not int or section[key] < 1
            for key in ("writer_app_id", "writer_actor_id")
        )
        or any(type(section[key]) is not bool for key in ("can_approve", "can_execute"))
        or not isinstance(nodes, list)
        or not nodes
        or any(
            not isinstance(node, str) or COORDINATED_REPOSITORY_NODE.fullmatch(node) is None
            for node in nodes
        )
        or len(set(nodes)) != len(nodes)
        or any(not isinstance(name, str) or _ENV_NAME.fullmatch(name) is None for name in env_names)
        or env_names[0] == env_names[1]
    ):
        raise ValueError("Authority configuration values are invalid.")
    return CoordinatedAuthorityServerSettings(
        database_path=Path(section["database_path"]),
        listen_port=section["listen_port"],
        authority_id=section["authority_id"],
        policy_version=section["policy_version"],
        writer_app_id=section["writer_app_id"],
        writer_actor_id=section["writer_actor_id"],
        principal=section["principal"],
        repository_nodes=frozenset(nodes),
        can_approve=section["can_approve"],
        can_execute=section["can_execute"],
        client_token_env=env_names[0],
        github_token_env=env_names[1],
    )
