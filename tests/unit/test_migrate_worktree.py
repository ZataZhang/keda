"""验证工作树迁移子进程的数据库和配置来源。"""

import subprocess
import sys
from pathlib import Path

import pytest

from scripts.shared.worktree import migrate as migrate_worktree


def test_worktree_migration_uses_local_database_environment(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """工作树地址覆盖父进程地址，本地配置只传给迁移子进程。"""
    database_url = "mysql+pymysql://localhost/example_worktree"
    (tmp_path / ".env.local").write_text(
        f"DATABASE_URL={database_url}\nNACOS_SERVER_ADDR=http://nacos.invalid\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("DATABASE_URL", "mysql+pymysql://localhost/shared")
    monkeypatch.setenv("NACOS_SERVER_ADDR", "http://nacos.invalid")
    monkeypatch.setattr(
        sys,
        "argv",
        ["migrate_worktree", "example_worktree", "--worktree", str(tmp_path)],
    )

    def run_migration(
        command: list[str], *, cwd: Path, env: dict[str, str], check: bool
    ) -> subprocess.CompletedProcess[str]:
        assert command == [sys.executable, "-m", "alembic", "upgrade", "head"]
        assert cwd == tmp_path
        assert env["DATABASE_URL"] == database_url
        assert env["NACOS_SERVER_ADDR"] == ""
        assert env["PROVIDER"] == "local"
        assert not check
        return subprocess.CompletedProcess(command, 7)

    monkeypatch.setattr(migrate_worktree.subprocess, "run", run_migration)
    assert migrate_worktree.main() == 7
    assert migrate_worktree.os.environ["NACOS_SERVER_ADDR"] == "http://nacos.invalid"


@pytest.mark.parametrize(
    "database_path",
    ["shared", "example_worktree?database=shared"],
)
def test_worktree_migration_rejects_mismatched_database(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, database_path: str
) -> None:
    """库名不匹配时退出，连接地址不出现在诊断里。"""
    monkeypatch.chdir(tmp_path)
    (tmp_path / ".env.local").write_text(
        f"DATABASE_URL=mysql+pymysql://dev:example-password@localhost/{database_path}\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(sys, "argv", ["migrate_worktree", "example_worktree"])

    with pytest.raises(SystemExit, match="does not match the provisioned database") as failure:
        migrate_worktree.main()

    assert "example-password" not in str(failure.value)
