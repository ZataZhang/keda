"""Loop memory SQLite CAS、lease 与 tombstone 持久化测试。"""

from __future__ import annotations

import sqlite3
from datetime import datetime
from pathlib import Path

from backend.core.shared.interfaces.loop_memory import (
    LoopMemoryEntry,
    LoopMemoryEvent,
    LoopMemoryJob,
    LoopMemoryRevision,
    LoopMemoryRun,
    LoopMemoryScope,
)
from backend.core.shared.interfaces.runner_console import RunRecord
from backend.core.shared.models.agent_runner import AppConfig, MemoryConfig
from backend.core.use_cases.loop_memory import (
    MemoryRevisionConflictError,
    prepare_worker_revision,
    revise_loop_memory_entry,
)
from backend.core.use_cases.loop_memory_worker import (
    LoopMemoryWorkerOptions,
    process_one_loop_memory_job,
)
from backend.infrastructure.persistence.console_store import SqliteConsoleStore


_NOW = "2026-12-05T01:00:00+00:00"
_REPOSITORY_IDENTITY = "repo-sha256"
_SCOPE_ID = "loop-uuid"


def _open_store(tmp_path: Path) -> SqliteConsoleStore:
    """打开真实 SQLite console store。"""
    return SqliteConsoleStore(tmp_path / "console.db")


def _ensure_scope(store: SqliteConsoleStore) -> None:
    store.ensure_loop_memory_scope(
        LoopMemoryScope(
            repository_identity=_REPOSITORY_IDENTITY,
            repo_id="test-repo",
            scope_id=_SCOPE_ID,
            loop_id="nightly",
            created_at=_NOW,
            updated_at=_NOW,
        )
    )


def _event(event_id: str, *, run_id: str = "run-1") -> LoopMemoryEvent:
    return LoopMemoryEvent(
        event_id=event_id,
        repository_identity=_REPOSITORY_IDENTITY,
        scope_id=_SCOPE_ID,
        source_run_id=run_id,
        source_event_id=event_id,
        operation="runner-fact",
        event_kind="run_outcome",
        occurred_at=_NOW,
        payload_json='{"outcome":"completed"}',
    )


def _job(
    *,
    job_id: str = "job-1",
    run_id: str = "run-1",
    expected_revision: int = 0,
    source_cursor: int = 1,
) -> LoopMemoryJob:
    return LoopMemoryJob(
        job_id=job_id,
        repository_identity=_REPOSITORY_IDENTITY,
        repo_id="test-repo",
        scope_id=_SCOPE_ID,
        source_run_id=run_id,
        source_cursor=source_cursor,
        expected_revision=expected_revision,
        expected_epoch=0,
        status="pending",
        attempts=0,
        max_attempts=2,
        lease_token=None,
        lease_until=None,
        next_attempt_at=None,
        last_error=None,
        created_at=_NOW,
        updated_at=_NOW,
    )


def test_old_database_reopen_creates_memory_tables_without_losing_runs(tmp_path: Path) -> None:
    database_path = tmp_path / "console.db"
    first_open = SqliteConsoleStore(database_path)
    first_open.append_run(
        # Existing store contract is exercised by other tests; an independent reopen
        # proves the new idempotent DDL survives normal user_version migration flow.
        RunRecord(
            repo_id="test-repo",
            repo_path=str(tmp_path),
            issue_number=42,
            trigger="cli_run",
            agent="codex",
            outcome="completed",
            error_summary=None,
            started_at=_NOW,
            finished_at=_NOW,
            duration_seconds=0.1,
        )
    )
    reopened = SqliteConsoleStore(database_path)
    _ensure_scope(reopened)

    view = reopened.get_loop_memory_view(
        repository_identity=_REPOSITORY_IDENTITY,
        scope_id=_SCOPE_ID,
    )

    assert view is not None
    assert view.scope.revision == 0
    assert view.revision.summary == ""


def test_incompatible_legacy_loop_memory_tables_are_retired_and_recreated(
    tmp_path: Path,
) -> None:
    """列不兼容的开发期旧表应改名留档后重建，重复打开保持幂等。"""
    database_path = tmp_path / "console.db"
    legacy = sqlite3.connect(database_path)
    legacy.executescript(
        """
        CREATE TABLE loop_memory_events (
            cursor INTEGER PRIMARY KEY AUTOINCREMENT,
            repository_identity TEXT NOT NULL,
            repo_id TEXT NOT NULL,
            scope_id TEXT NOT NULL,
            source_run_id TEXT NOT NULL,
            source_event_id TEXT NOT NULL,
            event_type TEXT NOT NULL,
            payload_json TEXT NOT NULL,
            occurred_at TEXT NOT NULL,
            source_paths_json TEXT NOT NULL
        );
        CREATE INDEX idx_loop_memory_events_scope
            ON loop_memory_events (repository_identity, scope_id);
        INSERT INTO loop_memory_events (
            repository_identity, repo_id, scope_id, source_run_id,
            source_event_id, event_type, payload_json, occurred_at, source_paths_json
        ) VALUES ('repo', 'test-repo', 'loop', 'run-1', 'evt-1', 'run_finished', '{}', 'now', '[]');
        """
    )
    legacy.commit()
    legacy.close()

    first_open = SqliteConsoleStore(database_path)
    second_open = SqliteConsoleStore(database_path)
    _ensure_scope(second_open)

    verification = sqlite3.connect(database_path)
    try:
        new_columns = {
            row[1] for row in verification.execute('PRAGMA table_info("loop_memory_events")')
        }
        legacy_rows = verification.execute(
            'SELECT source_event_id FROM "loop_memory_events__legacy"'
        ).fetchall()
        index_table = verification.execute(
            "SELECT tbl_name FROM sqlite_master WHERE name = 'idx_loop_memory_events_scope'"
        ).fetchone()
    finally:
        verification.close()

    assert "event_cursor" in new_columns
    assert "event_kind" in new_columns
    assert legacy_rows == [("evt-1",)]
    assert index_table == ("loop_memory_events",)
    assert first_open is not None


def test_run_finish_is_idempotent_and_snapshot_excludes_later_events(tmp_path: Path) -> None:
    store = _open_store(tmp_path)
    _ensure_scope(store)
    initial_view = store.get_loop_memory_view(
        repository_identity=_REPOSITORY_IDENTITY,
        scope_id=_SCOPE_ID,
    )
    assert initial_view is not None
    store.register_loop_memory_run(
        LoopMemoryRun(
            run_id="run-1",
            repo_id="test-repo",
            issue_number=42,
            issue_url="https://github.com/example/repo/issues/42",
            repository_identity=_REPOSITORY_IDENTITY,
            scope_id=_SCOPE_ID,
            started_at=_NOW,
            snapshot_revision=0,
            snapshot_epoch=0,
            snapshot_event_cursor=initial_view.latest_event_cursor,
        )
    )

    assert store.finish_loop_memory_run(
        run_id="run-1",
        outcome="completed",
        event=_event("terminal"),
        job=_job(),
    )
    assert store.finish_loop_memory_run(
        run_id="run-1",
        outcome="completed",
        event=_event("terminal"),
        job=_job(),
    )
    historical_view = store.get_loop_memory_view(
        repository_identity=_REPOSITORY_IDENTITY,
        scope_id=_SCOPE_ID,
        run_id="run-1",
    )
    assert historical_view is not None
    assert historical_view.latest_events == ()
    assert historical_view.pending_count == 1


def test_worker_noop_does_not_create_an_extra_revision(tmp_path: Path) -> None:
    """已覆盖的重复队列任务只完成 job，不重复创建相同 revision。"""
    database_path = tmp_path / "console.db"
    store = SqliteConsoleStore(database_path)
    _ensure_scope(store)
    initial_view = store.get_loop_memory_view(
        repository_identity=_REPOSITORY_IDENTITY,
        scope_id=_SCOPE_ID,
    )
    assert initial_view is not None
    store.register_loop_memory_run(
        LoopMemoryRun(
            run_id="run-1",
            repo_id="test-repo",
            issue_number=42,
            issue_url="https://github.com/example/repo/issues/42",
            repository_identity=_REPOSITORY_IDENTITY,
            scope_id=_SCOPE_ID,
            started_at=_NOW,
            snapshot_revision=0,
            snapshot_epoch=0,
        )
    )
    assert store.finish_loop_memory_run(
        run_id="run-1",
        outcome="completed",
        event=_event("terminal"),
        job=None,
    )
    source_view = store.get_loop_memory_view(
        repository_identity=_REPOSITORY_IDENTITY,
        scope_id=_SCOPE_ID,
    )
    assert source_view is not None
    first_revision = prepare_worker_revision(
        view=source_view,
        generated_summary="A completed result is already covered.",
        generated_entries=(),
        covered_event_cursor=source_view.latest_event_cursor,
        source_coverage="complete",
        occurred_at=_NOW,
    )
    assert store.compare_and_swap_loop_memory_revision(
        repository_identity=_REPOSITORY_IDENTITY,
        scope_id=_SCOPE_ID,
        expected_revision=0,
        expected_epoch=0,
        revision=first_revision,
    )
    completed_view = store.get_loop_memory_view(
        repository_identity=_REPOSITORY_IDENTITY,
        scope_id=_SCOPE_ID,
    )
    assert completed_view is not None
    queued_job = _job(expected_revision=1, source_cursor=completed_view.latest_event_cursor)
    assert store.enqueue_loop_learning_job(queued_job)
    claimed_job = store.claim_loop_learning_job(
        now=_NOW,
        lease_token="no-op-lease",
        lease_until="2026-12-05T01:02:00+00:00",
    )
    assert claimed_job is not None
    no_op_revision = prepare_worker_revision(
        view=completed_view,
        generated_summary=completed_view.revision.summary,
        generated_entries=(),
        covered_event_cursor=completed_view.revision.covered_event_cursor,
        source_coverage=completed_view.revision.source_coverage,
        occurred_at=_NOW,
    )

    assert store.complete_loop_learning_job(
        job=claimed_job,
        lease_token="no-op-lease",
        revision=no_op_revision,
        finished_at=_NOW,
        agent="none",
        duration_seconds=0.0,
        cost_usd=None,
    )

    final_view = store.get_loop_memory_view(
        repository_identity=_REPOSITORY_IDENTITY,
        scope_id=_SCOPE_ID,
    )
    assert final_view is not None
    assert final_view.scope.revision == 1
    with sqlite3.connect(database_path) as connection:
        status = connection.execute(
            "SELECT status FROM loop_memory_jobs WHERE job_id='job-1'"
        ).fetchone()
    assert status == ("done",)


def test_explicit_claim_can_retry_a_deferred_job(tmp_path: Path) -> None:
    """常驻 worker 不循环重试延期任务，显式推进则可以领取一次。"""
    store = _open_store(tmp_path)
    _ensure_scope(store)
    store.register_loop_memory_run(
        LoopMemoryRun(
            run_id="run-1",
            repo_id="test-repo",
            issue_number=42,
            issue_url="https://github.com/example/repo/issues/42",
            repository_identity=_REPOSITORY_IDENTITY,
            scope_id=_SCOPE_ID,
            started_at=_NOW,
            snapshot_revision=0,
            snapshot_epoch=0,
        )
    )
    assert store.finish_loop_memory_run(
        run_id="run-1",
        outcome="completed",
        event=_event("terminal"),
        job=_job(),
    )

    first_claim = store.claim_loop_learning_job(
        now=_NOW,
        lease_token="first-lease",
        lease_until="2026-12-05T01:02:00+00:00",
    )
    assert first_claim is not None
    assert (
        store.fail_loop_learning_job(
            job=first_claim,
            lease_token="first-lease",
            error="temporary failure",
            next_attempt_at=_NOW,
            agent="codex",
            duration_seconds=1.0,
            cost_usd=None,
        )
        == "pending"
    )

    second_claim = store.claim_loop_learning_job(
        now=_NOW,
        lease_token="second-lease",
        lease_until="2026-12-05T01:02:00+00:00",
    )
    assert second_claim is not None
    assert (
        store.fail_loop_learning_job(
            job=second_claim,
            lease_token="second-lease",
            error="retry budget exhausted",
            next_attempt_at=_NOW,
            agent="codex",
            duration_seconds=1.0,
            cost_usd=None,
        )
        == "deferred"
    )

    assert (
        store.claim_loop_learning_job(
            now=_NOW,
            lease_token="automatic-worker-lease",
            lease_until="2026-12-05T01:02:00+00:00",
        )
        is None
    )
    explicit_claim = store.claim_loop_learning_job(
        now=_NOW,
        lease_token="explicit-retry-lease",
        lease_until="2026-12-05T01:02:00+00:00",
        retry_deferred=True,
    )
    assert explicit_claim is not None
    assert explicit_claim.attempts == 2


def test_worker_generator_exception_is_persisted_with_backoff(tmp_path: Path) -> None:
    """生成器异常释放 lease，并保存有限重试原因与下次尝试时间。"""
    store = _open_store(tmp_path)
    _ensure_scope(store)
    store.register_loop_memory_run(
        LoopMemoryRun(
            run_id="run-1",
            repo_id="test-repo",
            issue_number=42,
            issue_url="https://github.com/example/repo/issues/42",
            repository_identity=_REPOSITORY_IDENTITY,
            scope_id=_SCOPE_ID,
            started_at=_NOW,
            snapshot_revision=0,
            snapshot_epoch=0,
        )
    )
    assert store.finish_loop_memory_run(
        run_id="run-1",
        outcome="completed",
        event=_event("terminal"),
        job=_job(),
    )

    def raise_generator_error(_config: AppConfig, _prompt: str):
        raise RuntimeError("fixture failure detail must not be persisted")

    outcome = process_one_loop_memory_job(
        store=store,
        configs_by_repo={"test-repo": AppConfig(memory=MemoryConfig(enabled=True))},
        generate=raise_generator_error,
        options=LoopMemoryWorkerOptions(now=datetime.fromisoformat(_NOW)),
    )

    assert outcome == "retry"
    with sqlite3.connect(tmp_path / "console.db") as connection:
        job_row = connection.execute(
            "SELECT status, attempts, lease_token, next_attempt_at, last_error "
            "FROM loop_memory_jobs WHERE job_id='job-1'"
        ).fetchone()
    assert job_row is not None
    assert job_row[0] == "pending"
    assert job_row[1] == 1
    assert job_row[2] is None
    assert job_row[3] is not None and job_row[3] > _NOW
    assert job_row[4] == "Learning agent invocation raised RuntimeError."


def test_user_delete_wins_over_stale_worker_and_suppresses_source(tmp_path: Path) -> None:
    store = _open_store(tmp_path)
    _ensure_scope(store)
    store.register_loop_memory_run(
        LoopMemoryRun(
            run_id="run-1",
            repo_id="test-repo",
            issue_number=42,
            issue_url="https://github.com/example/repo/issues/42",
            repository_identity=_REPOSITORY_IDENTITY,
            scope_id=_SCOPE_ID,
            started_at=_NOW,
            snapshot_revision=0,
            snapshot_epoch=0,
        )
    )
    assert store.finish_loop_memory_run(
        run_id="run-1",
        outcome="completed",
        event=_event("terminal"),
        job=None,
    )
    source_event = _event("source-1")
    source_cursor = store.record_loop_memory_event(source_event)
    assert source_cursor is not None
    entry = LoopMemoryEntry(
        entry_id="entry-1",
        text="Keep the nightly report concise.",
        origin="automatic",
        source_event_ids=("source-1",),
        observed_at=_NOW,
    )
    initial_revision = LoopMemoryRevision(
        repository_identity=_REPOSITORY_IDENTITY,
        scope_id=_SCOPE_ID,
        revision=1,
        epoch=0,
        summary="A concise report is useful.",
        entries=(entry,),
        covered_event_cursor=0,
        source_coverage="partial",
        created_at=_NOW,
    )
    assert store.compare_and_swap_loop_memory_revision(
        repository_identity=_REPOSITORY_IDENTITY,
        scope_id=_SCOPE_ID,
        expected_revision=0,
        expected_epoch=0,
        revision=initial_revision,
    )
    worker_job = _job(job_id="learn-1", expected_revision=1, source_cursor=source_cursor)
    assert store.enqueue_loop_learning_job(worker_job)
    claimed_job = store.claim_loop_learning_job(
        now=_NOW,
        lease_token="old-worker-lease",
        lease_until="2026-12-05T01:02:00+00:00",
    )
    assert claimed_job is not None
    old_view = store.get_loop_memory_view(
        repository_identity=_REPOSITORY_IDENTITY,
        scope_id=_SCOPE_ID,
    )
    assert old_view is not None
    stale_candidate = prepare_worker_revision(
        view=old_view,
        generated_summary="A concise report is useful.",
        generated_entries=(entry,),
        covered_event_cursor=source_cursor,
        source_coverage="complete",
        occurred_at=_NOW,
    )

    deleted_revision = revise_loop_memory_entry(
        store=store,
        repository_identity=_REPOSITORY_IDENTITY,
        scope_id=_SCOPE_ID,
        entry_id="entry-1",
        expected_revision=1,
        action="delete",
        occurred_at=_NOW,
    )

    assert deleted_revision.revision == 2
    assert deleted_revision.epoch == 1
    assert deleted_revision.summary == ""
    assert not store.complete_loop_learning_job(
        job=claimed_job,
        lease_token="old-worker-lease",
        revision=stale_candidate,
        finished_at=_NOW,
        agent="claude",
        duration_seconds=1.2,
        cost_usd=None,
    )
    reloaded_job = store.claim_loop_learning_job(
        now=_NOW,
        lease_token="new-worker-lease",
        lease_until="2026-12-05T01:03:00+00:00",
    )
    assert reloaded_job is not None
    assert reloaded_job.expected_revision == 2
    assert reloaded_job.expected_epoch == 1
    current_view = store.get_loop_memory_view(
        repository_identity=_REPOSITORY_IDENTITY,
        scope_id=_SCOPE_ID,
    )
    assert current_view is not None
    replay_candidate = prepare_worker_revision(
        view=current_view,
        generated_summary=(
            "The nightly report should remain concise. "
            "Keep generated titles under 60 characters."
        ),
        generated_entries=(
            entry,
            LoopMemoryEntry(
                entry_id="entry-2",
                text="Keep generated titles under 60 characters.",
                origin="automatic",
                source_event_ids=("source-1",),
                observed_at=_NOW,
            ),
            LoopMemoryEntry(
                entry_id="entry-3",
                text="The nightly report should remain concise.",
                origin="automatic",
                source_event_ids=("source-1",),
                observed_at=_NOW,
            ),
        ),
        covered_event_cursor=source_cursor,
        source_coverage="complete",
        occurred_at=_NOW,
    )
    assert all(candidate.entry_id != "entry-1" for candidate in replay_candidate.entries)
    assert all(candidate.text != entry.text for candidate in replay_candidate.entries)
    assert "nightly report should remain concise" not in replay_candidate.summary
    assert "generated titles under 60 characters" in replay_candidate.summary
    assert any(
        candidate.entry_id == "entry-2" for candidate in replay_candidate.entries
    ), "A tombstone must not suppress unrelated advice from the same source event."
    assert all(candidate.entry_id != "entry-3" for candidate in replay_candidate.entries)
    assert store.complete_loop_learning_job(
        job=reloaded_job,
        lease_token="new-worker-lease",
        revision=replay_candidate,
        finished_at=_NOW,
        agent="claude",
        duration_seconds=1.2,
        cost_usd=None,
    )
    final_view = store.get_loop_memory_view(
        repository_identity=_REPOSITORY_IDENTITY,
        scope_id=_SCOPE_ID,
    )
    assert final_view is not None
    assert all(candidate.text != entry.text for candidate in final_view.revision.entries)
    assert any(
        candidate.text == "Keep generated titles under 60 characters."
        for candidate in final_view.revision.entries
    )


def test_stale_human_revision_is_rejected(tmp_path: Path) -> None:
    store = _open_store(tmp_path)
    _ensure_scope(store)
    first_revision = LoopMemoryRevision(
        repository_identity=_REPOSITORY_IDENTITY,
        scope_id=_SCOPE_ID,
        revision=1,
        epoch=0,
        summary="first",
        created_at=_NOW,
    )
    assert store.compare_and_swap_loop_memory_revision(
        repository_identity=_REPOSITORY_IDENTITY,
        scope_id=_SCOPE_ID,
        expected_revision=0,
        expected_epoch=0,
        revision=first_revision,
    )
    try:
        revise_loop_memory_entry(
            store=store,
            repository_identity=_REPOSITORY_IDENTITY,
            scope_id=_SCOPE_ID,
            entry_id="missing",
            expected_revision=0,
            action="disable",
            occurred_at=_NOW,
        )
    except MemoryRevisionConflictError:
        pass
    else:
        raise AssertionError("Stale expected_revision must fail before entry lookup.")


def test_settings_change_advances_revision_and_rejects_stale_writer(tmp_path: Path) -> None:
    store = _open_store(tmp_path)
    _ensure_scope(store)

    updated_scope = store.update_loop_memory_settings(
        repository_identity=_REPOSITORY_IDENTITY,
        scope_id=_SCOPE_ID,
        expected_revision=0,
        learning_enabled=False,
        use_enabled=None,
        updated_at=_NOW,
    )

    assert updated_scope is not None
    assert updated_scope.revision == 1
    assert updated_scope.epoch == 1
    assert not updated_scope.learning_enabled
    assert (
        store.update_loop_memory_settings(
            repository_identity=_REPOSITORY_IDENTITY,
            scope_id=_SCOPE_ID,
            expected_revision=0,
            learning_enabled=None,
            use_enabled=False,
            updated_at=_NOW,
        )
        is None
    )
    current_view = store.get_loop_memory_view(
        repository_identity=_REPOSITORY_IDENTITY,
        scope_id=_SCOPE_ID,
    )
    assert current_view is not None
    assert current_view.scope.revision == current_view.revision.revision == 1


def test_worker_preserves_disabled_memory_and_does_not_relearn_it(tmp_path: Path) -> None:
    store = _open_store(tmp_path)
    _ensure_scope(store)
    source_cursor = store.record_loop_memory_event(_event("source-disabled"))
    assert source_cursor is not None
    disabled_entry = LoopMemoryEntry(
        entry_id="disabled-entry",
        text="Keep the nightly report concise.",
        origin="automatic",
        source_event_ids=("source-disabled",),
        observed_at=_NOW,
    )
    first_revision = LoopMemoryRevision(
        repository_identity=_REPOSITORY_IDENTITY,
        scope_id=_SCOPE_ID,
        revision=1,
        epoch=0,
        summary="",
        entries=(disabled_entry,),
        created_at=_NOW,
    )
    assert store.compare_and_swap_loop_memory_revision(
        repository_identity=_REPOSITORY_IDENTITY,
        scope_id=_SCOPE_ID,
        expected_revision=0,
        expected_epoch=0,
        revision=first_revision,
    )

    revised = revise_loop_memory_entry(
        store=store,
        repository_identity=_REPOSITORY_IDENTITY,
        scope_id=_SCOPE_ID,
        entry_id=disabled_entry.entry_id,
        expected_revision=1,
        action="disable",
        occurred_at=_NOW,
    )
    current_view = store.get_loop_memory_view(
        repository_identity=_REPOSITORY_IDENTITY,
        scope_id=_SCOPE_ID,
    )
    assert current_view is not None
    assert revised.revision == current_view.scope.revision == 2

    next_revision = prepare_worker_revision(
        view=current_view,
        generated_summary="The nightly report should stay concise.",
        generated_entries=(
            LoopMemoryEntry(
                entry_id="relearned-entry",
                text="The nightly report should remain concise.",
                origin="automatic",
                source_event_ids=("source-disabled",),
                observed_at=_NOW,
            ),
            LoopMemoryEntry(
                entry_id="unrelated-entry",
                text="Keep generated titles under 60 characters.",
                origin="automatic",
                source_event_ids=("source-disabled",),
                observed_at=_NOW,
            ),
        ),
        covered_event_cursor=source_cursor,
        source_coverage="complete",
        occurred_at=_NOW,
    )

    assert any(
        entry.entry_id == disabled_entry.entry_id and entry.state == "disabled"
        for entry in next_revision.entries
    )
    assert all(entry.entry_id != "relearned-entry" for entry in next_revision.entries)
    assert any(entry.entry_id == "unrelated-entry" for entry in next_revision.entries)
    assert "nightly report should stay concise" not in next_revision.summary


def test_worker_does_not_relearn_superseded_advice_after_human_correction(
    tmp_path: Path,
) -> None:
    store = _open_store(tmp_path)
    _ensure_scope(store)
    original_entry = LoopMemoryEntry(
        entry_id="automatic-entry",
        text="Keep the nightly report concise.",
        origin="automatic",
        source_event_ids=("source-corrected",),
        observed_at=_NOW,
    )
    first_revision = LoopMemoryRevision(
        repository_identity=_REPOSITORY_IDENTITY,
        scope_id=_SCOPE_ID,
        revision=1,
        epoch=0,
        summary="",
        entries=(original_entry,),
        created_at=_NOW,
    )
    assert store.compare_and_swap_loop_memory_revision(
        repository_identity=_REPOSITORY_IDENTITY,
        scope_id=_SCOPE_ID,
        expected_revision=0,
        expected_epoch=0,
        revision=first_revision,
    )

    corrected_revision = revise_loop_memory_entry(
        store=store,
        repository_identity=_REPOSITORY_IDENTITY,
        scope_id=_SCOPE_ID,
        entry_id=original_entry.entry_id,
        expected_revision=1,
        action="update",
        text="Use short sentences in the nightly summary.",
        occurred_at=_NOW,
    )
    current_view = store.get_loop_memory_view(
        repository_identity=_REPOSITORY_IDENTITY,
        scope_id=_SCOPE_ID,
    )
    assert current_view is not None
    assert corrected_revision.revision == 2
    next_revision = prepare_worker_revision(
        view=current_view,
        generated_summary="",
        generated_entries=(
            LoopMemoryEntry(
                entry_id="old-advice-again",
                text="The nightly report should remain concise.",
                origin="automatic",
                source_event_ids=("source-corrected",),
                observed_at=_NOW,
            ),
        ),
        covered_event_cursor=current_view.latest_event_cursor,
        source_coverage="complete",
        occurred_at=_NOW,
    )

    assert any(
        entry.origin == "human" and entry.state == "active" for entry in next_revision.entries
    )
    assert all(entry.entry_id != "old-advice-again" for entry in next_revision.entries)
