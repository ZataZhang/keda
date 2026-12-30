"""协调草稿的严格持久化及失败恢复边界。"""

from __future__ import annotations

import sqlite3
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from pathlib import Path

import pytest

from backend.core.use_cases.coordinated_merge_recheck import (
    compare_coordinated_previews,
    plan_from_preview,
)
from backend.infrastructure.persistence.coordinated_merge_drafts import (
    SqliteCoordinatedMergeDraftStore,
)


def _preview() -> dict[str, object]:
    return {
        "members": [
            {"repo_id": "alpha", "issue": 1, "pr": 2, "base": "main", "head": "a" * 40},
            {"repo_id": "beta", "issue": 3, "pr": 4, "base": "main", "head": "b" * 40},
        ],
        "execution_ready": False,
        "compatibility": "The isolated sample is compatible.",
        "group_blockers": ["shared coordinator unavailable"],
        "digest": "example-observation",
    }


def test_draft_survives_reopen_and_cancel_keeps_original_history(tmp_path: Path) -> None:
    """旧历史表和 user_version 不变；新连接可查询取消前后的完整快照。"""
    db_path = tmp_path / "history.db"
    with sqlite3.connect(db_path) as connection:
        connection.execute("CREATE TABLE old_history (note TEXT NOT NULL)")
        connection.execute("INSERT INTO old_history VALUES ('preserve')")
        connection.execute("PRAGMA user_version=17")
    original = _preview()
    created = SqliteCoordinatedMergeDraftStore(db_path).create_draft(original)
    original["members"] = []

    read_store = SqliteCoordinatedMergeDraftStore(db_path, read_only=True)
    restored = read_store.get_draft(created.draft_id)
    assert restored is not None
    assert restored.preview == _preview()
    assert restored.state == "draft"
    assert [event["action"] for event in restored.events] == ["created"]
    with pytest.raises(PermissionError):
        read_store.cancel_draft(created.draft_id)

    cancelled = SqliteCoordinatedMergeDraftStore(db_path).cancel_draft(created.draft_id)
    assert cancelled is not None and cancelled.state == "cancelled"
    assert cancelled.preview == _preview()
    assert [event["action"] for event in cancelled.events] == ["created", "cancelled"]
    assert read_store.get_draft(created.draft_id) == cancelled
    with sqlite3.connect(db_path) as connection:
        assert connection.execute("SELECT note FROM old_history").fetchall() == [("preserve",)]
        assert connection.execute("PRAGMA user_version").fetchone() == (17,)
        assert connection.execute("PRAGMA integrity_check").fetchone() == ("ok",)
        assert connection.execute("PRAGMA foreign_key_check").fetchall() == []


def test_two_cancellations_preserve_one_event(tmp_path: Path) -> None:
    """独立连接并发取消只记录一次，且不会互相覆盖快照。"""
    db_path = tmp_path / "history.db"
    created = SqliteCoordinatedMergeDraftStore(db_path).create_draft(_preview())

    def cancel() -> object:
        return SqliteCoordinatedMergeDraftStore(db_path).cancel_draft(created.draft_id)

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda _: cancel(), range(2)))
    assert all(result is not None and result.state == "cancelled" for result in results)
    assert all(
        [event["action"] for event in result.events] == ["created", "cancelled"]
        for result in results
    )


def test_failed_event_insert_rolls_back_draft(tmp_path: Path) -> None:
    """事件写入失败时草稿插入必须随事务撤销。"""
    db_path = tmp_path / "history.db"
    store = SqliteCoordinatedMergeDraftStore(db_path)
    with sqlite3.connect(db_path) as connection:
        connection.execute(
            "CREATE TRIGGER refuse_events BEFORE INSERT ON coordinated_merge_draft_events_v1 "
            "BEGIN SELECT RAISE(ABORT, 'event write rejected'); END"
        )
    with pytest.raises(sqlite3.IntegrityError, match="event write rejected"):
        store.create_draft(_preview())
    with sqlite3.connect(db_path) as connection:
        assert connection.execute(
            "SELECT COUNT(*) FROM coordinated_merge_drafts_v1"
        ).fetchone() == (0,)
        assert connection.execute(
            "SELECT COUNT(*) FROM coordinated_merge_draft_events_v1"
        ).fetchone() == (0,)


def test_corrupted_snapshot_and_inconsistent_events_fail_closed(tmp_path: Path) -> None:
    """快照损坏或事件缺失时不得显示或取消这个草稿。"""
    db_path = tmp_path / "history.db"
    store = SqliteCoordinatedMergeDraftStore(db_path)
    first = store.create_draft(_preview())
    second = store.create_draft(_preview())
    with sqlite3.connect(db_path) as connection:
        connection.execute(
            "UPDATE coordinated_merge_drafts_v1 SET preview_json='{}' WHERE draft_id=?",
            (first.draft_id,),
        )
        connection.execute(
            "DELETE FROM coordinated_merge_draft_events_v1 WHERE draft_id=?", (second.draft_id,)
        )
    with pytest.raises(RuntimeError, match="integrity"):
        store.get_draft(first.draft_id)
    with pytest.raises(RuntimeError, match="event history"):
        store.cancel_draft(second.draft_id)


def test_cancel_rolls_back_when_cancellation_event_cannot_be_saved(tmp_path: Path) -> None:
    """取消事件写入失败时不能留下缺少证据的已取消状态。"""
    db_path = tmp_path / "history.db"
    store = SqliteCoordinatedMergeDraftStore(db_path)
    draft = store.create_draft(_preview())
    with sqlite3.connect(db_path) as connection:
        connection.execute(
            "CREATE TRIGGER refuse_cancel BEFORE INSERT ON coordinated_merge_draft_events_v1 "
            "WHEN NEW.action='cancelled' BEGIN SELECT RAISE(ABORT, 'cancel rejected'); END"
        )
    with pytest.raises(sqlite3.IntegrityError, match="cancel rejected"):
        store.cancel_draft(draft.draft_id)
    restored = store.get_draft(draft.draft_id)
    assert restored is not None and restored.state == "draft"
    assert [event["action"] for event in restored.events] == ["created"]


def test_status_does_not_create_database_and_executable_snapshot_is_rejected(
    tmp_path: Path,
) -> None:
    """只读查询不建库；可执行的计划不能进入仅供草稿的存储。"""
    db_path = tmp_path / "missing" / "history.db"
    reader = SqliteCoordinatedMergeDraftStore(db_path, read_only=True)
    with pytest.raises(FileNotFoundError):
        reader.get_draft("1" * 32)
    assert not db_path.parent.exists()
    writer = SqliteCoordinatedMergeDraftStore(db_path)
    with pytest.raises(ValueError, match="non-executable"):
        writer.create_draft({**_preview(), "execution_ready": True})


def test_recheck_reports_changed_head_and_revoked_permission_without_mutating_snapshot() -> None:
    """识别候选变化及新增阻塞，并拒绝替换或调整原有成员顺序。"""
    original = _preview()
    current = deepcopy(original)
    current["members"][1]["head"] = "c" * 40
    current["members"][1]["blockers"] = ["GitHub repository write role is absent or unknown"]
    current["digest"] = "changed-observation"

    comparison = compare_coordinated_previews(original, current)
    assert comparison["tracked_fields_changed"] is True
    assert comparison["observation_digest_changed"] is True
    assert comparison["members"] == [
        {
            "repo_id": "beta",
            "changed_fields": ["head"],
            "blockers_added": ["GitHub repository write role is absent or unknown"],
            "blockers_cleared": [],
        }
    ]
    assert original == _preview()
    assert plan_from_preview(original).members[0].repo_id == "alpha"
    current["members"].reverse()
    with pytest.raises(ValueError, match="ordering"):
        compare_coordinated_previews(original, current)


def test_recheck_fails_closed_when_preview_identity_is_incomplete() -> None:
    """损坏的草稿不能作为复查输入。"""
    damaged = _preview()
    del damaged["members"][0]["pr"]
    with pytest.raises(ValueError, match="identity is incomplete"):
        plan_from_preview(damaged)
