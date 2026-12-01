"""用本地配置迁移 已建好的工作树专用数据库。"""

import argparse
import os
import subprocess
import sys
from pathlib import Path
from urllib.parse import parse_qsl, urlsplit

from dotenv import dotenv_values

from scripts.shared.template.setup_copied_database import derive_database_name


def _validate_database_url(database_url: str, expected_database_name: str) -> None:
    """只允许迁移本次建库标识对应的 MySQL 或 PostgreSQL 数据库。"""
    try:
        database = urlsplit(database_url)
        connection_options = dict(parse_qsl(database.query))
    except ValueError:
        raise SystemExit("Worktree .env.local contains an invalid DATABASE_URL.") from None
    if (
        database.scheme.split("+", 1)[0] not in {"mysql", "postgresql"}
        or database.path != f"/{expected_database_name}"
        or {"database", "db", "dbname"}.intersection(connection_options)
    ):
        raise SystemExit("Worktree DATABASE_URL does not match the provisioned database.")


def main() -> int:
    """校验工作树本地连接并返回 Alembic 的退出码。"""
    parser = argparse.ArgumentParser(description="Migrate a provisioned worktree database.")
    parser.add_argument("database_identifier", help="Identifier used to provision the database.")
    parser.add_argument("--worktree", type=Path, default=Path.cwd(), help="Worktree root.")
    arguments = parser.parse_args()

    env_local = dotenv_values(arguments.worktree / ".env.local", encoding="utf-8")
    database_url = (env_local.get("DATABASE_URL") or "").replace("$$", "$")
    if not database_url:
        raise SystemExit("Worktree .env.local must define DATABASE_URL.")
    _validate_database_url(database_url, derive_database_name(arguments.database_identifier))

    migration_environment = os.environ | {
        "DATABASE_URL": database_url,
        "PROVIDER": "local",
        "NACOS_SERVER_ADDR": "",
    }
    migration = subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", "head"],
        cwd=arguments.worktree,
        env=migration_environment,
        check=False,
    )
    return migration.returncode


if __name__ == "__main__":
    raise SystemExit(main())
