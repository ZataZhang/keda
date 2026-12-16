"""守护工作树 testmon 预热的守卫测试（guard test）。

参见 docs/ai-standards/testing.md 的 Guard Tests。共享快照必须按实际环境匹配，
不能覆盖目标缓存，也不能让一份损坏的候选阻断后续可用候选。
"""

from __future__ import annotations

import importlib.util
import sqlite3
from contextlib import closing
from pathlib import Path

import pytest

_SCRIPT = Path(__file__).resolve().parents[3] / "scripts/shared/worktree/testmon_seed.py"
_SPEC = importlib.util.spec_from_file_location("worktree_seed", _SCRIPT)
assert _SPEC is not None and _SPEC.loader is not None
seed = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(seed)

_EXPECTED = ("3.13.1", "example 1.2")


def _write_cache(path: Path, signature: tuple[str, str], *, populated: bool = True) -> None:
    """只建判定涉及的两张表；有安装插件的项目另用真实 pytest 数据验证兼容性。"""
    with closing(sqlite3.connect(path)) as connection:
        connection.execute(
            "CREATE TABLE environment(id, environment_name, python_version, system_packages)"
        )
        connection.execute("CREATE TABLE test_execution(environment_id)")
        connection.execute("INSERT INTO environment VALUES(1, 'default', ?, ?)", signature)
        if populated:
            connection.execute("INSERT INTO test_execution VALUES(1)")
        connection.commit()


@pytest.fixture
def shared_cache(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """在独立目录里模拟同仓库的公共缓存和目标环境。"""
    shared = tmp_path / "shared.sqlite"
    monkeypatch.setattr(seed, "_shared_seed", lambda root: shared)
    monkeypatch.setattr(seed, "_environment", lambda: _EXPECTED)
    return seed._environment_seed(shared, _EXPECTED)


def test_shared_seed_survives_source_cleanup(tmp_path: Path, shared_cache: Path) -> None:
    """主库的依赖不同，新工作树可复用已清理工作树留下的兼容快照。"""
    source = tmp_path / ".testmondata"
    _write_cache(source, _EXPECTED)
    seed._publish(tmp_path)
    assert shared_cache.is_file()
    source.unlink()
    _write_cache(source, ("3.13.1", "example 1.1"))
    restored = tmp_path / "restored"
    seed._restore(tmp_path, restored)
    with closing(sqlite3.connect(restored)) as snapshot:
        assert seed._is_compatible(snapshot, _EXPECTED)
    assert not restored.samefile(shared_cache)


@pytest.mark.parametrize(
    ("signature", "populated"),
    [(("3.12.1", "example 1.2"), True), (("3.13.1", "example 1.3"), True), (_EXPECTED, False)],
)
def test_invalid_environment_never_replaces_a_good_seed(
    tmp_path: Path, shared_cache: Path, signature: tuple[str, str], populated: bool
) -> None:
    """不兼容或未采集过测试的环境不能发布或恢复。"""
    source = tmp_path / ".testmondata"
    _write_cache(source, signature, populated=populated)
    seed._publish(tmp_path)
    assert not shared_cache.exists()
    target = tmp_path / "target"
    seed._restore(tmp_path, target)
    assert not target.exists()
    _write_cache(shared_cache, _EXPECTED)
    previous = shared_cache.read_bytes()
    seed._publish(tmp_path)
    assert shared_cache.read_bytes() == previous


def test_unreadable_candidate_falls_back_without_overwriting_target(
    tmp_path: Path, shared_cache: Path
) -> None:
    """损坏的候选可跳过，且任何快照都不能覆盖已存在的目标。"""
    _write_cache(tmp_path / ".testmondata", _EXPECTED)
    shared_cache.write_bytes(b"corrupted")
    target = tmp_path / "target"
    seed._restore(tmp_path, target)
    assert target.is_file()
    target.write_bytes(b"existing")
    seed._restore(tmp_path, target)
    assert target.read_bytes() == b"existing"
    assert not list(tmp_path.glob(".testmon-seed-*"))


def test_alternating_environments_keep_both_snapshots(
    tmp_path: Path, shared_cache: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """两种工作树交替发布后，都能在没有主目录缓存时独立恢复。"""
    source = tmp_path / ".testmondata"
    signatures = (_EXPECTED, ("3.13.1", "example 1.2, optional 3.0"))
    for signature in signatures:
        monkeypatch.setattr(seed, "_environment", lambda current=signature: current)
        _write_cache(source, signature)
        seed._publish(tmp_path)
        source.unlink()
    assert shared_cache.is_file()
    for signature in signatures:
        monkeypatch.setattr(seed, "_environment", lambda current=signature: current)
        target = tmp_path / "restored"
        seed._restore(tmp_path, target)
        with closing(sqlite3.connect(target)) as snapshot:
            assert seed._is_compatible(snapshot, signature)
        target.unlink()


def test_legacy_seed_can_warm_first_environment(tmp_path: Path, shared_cache: Path) -> None:
    """升级时即使主目录和新版缓存均缺失，仍能沿用旧版兼容快照。"""
    _write_cache(tmp_path / "shared.sqlite", _EXPECTED)
    seed._restore(tmp_path, tmp_path / "restored")
    assert (tmp_path / "restored").is_file()
    assert not shared_cache.exists()
