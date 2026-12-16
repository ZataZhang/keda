"""给同一 Git 仓库的新工作树提供独立的 pytest-testmon 快照。"""

from __future__ import annotations

import hashlib
import os
import platform
import sqlite3
import subprocess
import sys
import tempfile
import time
from contextlib import closing
from pathlib import Path


def _environment() -> tuple[str, str] | None:
    """沿用 testmon 2.2 的 TestmonData._init_for_local_run 口径，不修改插件记录。"""
    try:
        from testmon.common import drop_patch_version, get_system_packages
    except ImportError:
        return None
    return platform.python_version(), drop_patch_version(get_system_packages())


def _is_compatible(snapshot: sqlite3.Connection, expected: tuple[str, str]) -> bool:
    """按 testmon.db 的 fetch_or_create_environment 比对默认环境，拒绝空基线。"""
    recorded = snapshot.execute(
        """
        SELECT python_version, system_packages, EXISTS (
            SELECT 1 FROM test_execution WHERE environment_id = environment.id
        )
        FROM environment WHERE environment_name = 'default' ORDER BY id DESC LIMIT 1
        """
    ).fetchone()
    return recorded == (*expected, 1)


def _copy_snapshot(
    source: Path, target: Path, expected: tuple[str, str] | None, *, publish: bool
) -> bool:
    """先完成含 WAL 的一致性备份，再原子发布。恢复时不得替换其他进程创建的目标。"""
    deadline = time.monotonic() + 3

    def check_deadline(_status: int, _remaining: int, _total: int) -> None:
        """遇到持久写锁时放弃预热，避免缓存阻塞工作树创建。"""
        if time.monotonic() >= deadline:
            raise TimeoutError("缓存仍在写入")

    with tempfile.TemporaryDirectory(dir=target.parent, prefix=".testmon-seed-") as staging:
        snapshot = Path(staging) / "snapshot"
        with (
            closing(sqlite3.connect(source.as_uri() + "?mode=ro", uri=True, timeout=1)) as reader,
            closing(sqlite3.connect(snapshot)) as writer,
        ):
            reader.backup(writer, pages=256, progress=check_deadline)
            if expected is not None and not _is_compatible(writer, expected):
                return False
            # 缓存只发布一个文件，不让新快照依赖旧快照的 WAL 或共享内存。
            writer.execute("PRAGMA journal_mode=DELETE")
        if publish:
            os.replace(snapshot, target)
        else:
            os.link(snapshot, target)
    return True


def _shared_seed(root: Path) -> Path | None:
    """返回仓库公共目录下的旧版快照路径，兼作分环境快照的命名基准。"""
    common = subprocess.run(
        ["git", "rev-parse", "--git-common-dir"],
        cwd=root,
        capture_output=True,
        encoding="utf-8",
        check=False,
    )
    if common.returncode:
        return None
    return (root / common.stdout.strip()).resolve() / "worktree-testmon.sqlite"


def _environment_seed(shared: Path, signature: tuple[str, str]) -> Path:
    """按 testmon 实际匹配的 Python 和依赖版本分开存放，文件名不暴露依赖清单。"""
    digest = hashlib.sha256("\0".join(signature).encode("utf-8")).hexdigest()
    return shared.with_name(f"{shared.stem}-{digest}{shared.suffix}")


def _restore(primary: Path, target: Path) -> None:
    """优先使用较新的兼容快照，兼容尚未按环境发布快照的旧工作树。"""
    if target.exists() or target.is_symlink():
        return
    expected = _environment()
    candidates = [primary / ".testmondata"]
    shared = _shared_seed(primary)
    if shared is not None and expected is not None:
        candidates.extend((_environment_seed(shared, expected), shared))
    sources = [path for path in candidates if path.is_file()]
    for source in sorted(sources, key=lambda path: path.stat().st_mtime_ns, reverse=True):
        try:
            if _copy_snapshot(source, target, expected, publish=False):
                print(f"✅ 已预热 .testmondata（{source.name}）。")
                return
        except (OSError, sqlite3.Error) as error:
            print(f"⚠️ 跳过不可用的 {source.name}：{error}")
    print("未找到兼容的 testmon 快照，首次测试将重新采集。")


def _publish(root: Path) -> None:
    """仅由通过的本地默认测试调用，插件未启用的项目不创建共享缓存。"""
    source = root / ".testmondata"
    shared = _shared_seed(root)
    if not source.is_file() or shared is None:
        return
    expected = _environment()
    if expected is None:
        return
    destination = _environment_seed(shared, expected)
    if _copy_snapshot(source, destination, expected, publish=True):
        print("✅ 已更新本仓库的 testmon 预热快照。")


if __name__ == "__main__":
    if os.getenv("WORKTREE_SKIP_TESTMON_SEED") != "true" and not os.getenv("TESTMON_DATAFILE"):
        if sys.argv[1] == "publish":
            _publish(Path.cwd())
        elif sys.argv[1] == "restore":
            _restore(Path(sys.argv[2]).resolve(), Path(sys.argv[3]).resolve() / ".testmondata")
