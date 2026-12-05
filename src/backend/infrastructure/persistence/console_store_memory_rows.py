"""Console SQLite loop memory rows 持久化实现。"""

import json
import sqlite3
from backend.core.shared.interfaces.loop_memory import (
    LoopMemoryEntry,
    LoopMemoryEvent,
    LoopMemoryJob,
    LoopMemoryOccurrence,
    LoopMemoryRevision,
    LoopMemoryScope,
    LoopMemorySuppression,
)


class LoopMemoryRowMappingMixin:
    """提供 loop memory rows 存储操作。"""

    @staticmethod
    def _entries_to_json(entries: tuple[LoopMemoryEntry, ...]) -> str:
        """将条目列表编码为 canonical revision payload。"""
        return json.dumps(
            [
                {
                    "entry_id": entry.entry_id,
                    "text": entry.text,
                    "state": entry.state,
                    "origin": entry.origin,
                    "source_event_ids": list(entry.source_event_ids),
                    "applicability": entry.applicability,
                    "observed_at": entry.observed_at,
                    "supersedes_id": entry.supersedes_id,
                }
                for entry in entries
            ],
            ensure_ascii=False,
            separators=(",", ":"),
        )

    @staticmethod
    def _entries_from_json(entries_json: str) -> tuple[LoopMemoryEntry, ...]:
        """解码一份 revision 的条目列表。"""
        return tuple(LoopMemoryEntry(**entry) for entry in json.loads(entries_json))

    @classmethod
    def _memory_scope_from_row(cls, row: sqlite3.Row) -> LoopMemoryScope:
        """映射 SQLite scope 行。"""
        return LoopMemoryScope(
            repository_identity=str(row["repository_identity"]),
            repo_id=str(row["repo_id"]),
            scope_id=str(row["scope_id"]),
            loop_id=str(row["loop_id"]),
            learning_enabled=bool(row["learning_enabled"]),
            use_enabled=bool(row["use_enabled"]),
            epoch=int(row["epoch"]),
            revision=int(row["current_revision"]),
            last_outcome=row["last_outcome"],
            created_at=str(row["created_at"]),
            updated_at=str(row["updated_at"]),
        )

    @classmethod
    def _memory_revision_from_row(cls, row: sqlite3.Row) -> LoopMemoryRevision:
        """映射 SQLite revision 行。"""
        return LoopMemoryRevision(
            repository_identity=str(row["repository_identity"]),
            scope_id=str(row["scope_id"]),
            revision=int(row["revision"]),
            epoch=int(row["epoch"]),
            summary=str(row["summary"]),
            entries=cls._entries_from_json(str(row["entries_json"])),
            covered_event_cursor=int(row["covered_event_cursor"]),
            source_coverage=str(row["source_coverage"]),
            last_outcome=row["last_outcome"],
            created_at=str(row["created_at"]),
        )

    @staticmethod
    def _memory_event_from_row(row: sqlite3.Row) -> LoopMemoryEvent:
        """映射 SQLite event 行。"""
        return LoopMemoryEvent(
            event_id=str(row["event_id"]),
            repository_identity=str(row["repository_identity"]),
            scope_id=str(row["scope_id"]),
            source_run_id=str(row["source_run_id"]),
            source_event_id=str(row["source_event_id"]),
            operation=str(row["operation"]),
            event_kind=str(row["event_kind"]),
            occurred_at=str(row["occurred_at"]),
            payload_json=str(row["payload_json"]),
            event_cursor=int(row["event_cursor"]),
        )

    @staticmethod
    def _memory_suppression_from_row(row: sqlite3.Row) -> LoopMemorySuppression:
        """映射 SQLite tombstone 行。"""
        return LoopMemorySuppression(
            suppression_id=str(row["suppression_id"]),
            repository_identity=str(row["repository_identity"]),
            scope_id=str(row["scope_id"]),
            deleted_entry_id=str(row["deleted_entry_id"]),
            entry_summary=str(row["entry_summary"]),
            source_event_ids=tuple(json.loads(row["source_event_ids_json"])),
            epoch=int(row["epoch"]),
            created_at=str(row["created_at"]),
        )

    @staticmethod
    def _memory_occurrence_from_row(row: sqlite3.Row) -> LoopMemoryOccurrence:
        """映射 SQLite occurrence 行。"""
        return LoopMemoryOccurrence(
            occurrence_id=str(row["occurrence_id"]),
            repo_id=str(row["repo_id"]),
            issue_number=int(row["issue_number"]),
            issue_url=str(row["issue_url"]),
            loop_id=str(row["loop_id"]),
            scope_id=str(row["scope_id"]),
            repository_identity=str(row["repository_identity"]),
            parameters_hash=str(row["parameters_hash"]),
            created_at=str(row["created_at"]),
        )

    @staticmethod
    def _memory_job_from_row(row: sqlite3.Row) -> LoopMemoryJob:
        """映射 SQLite job 行。"""
        return LoopMemoryJob(
            job_id=str(row["job_id"]),
            repository_identity=str(row["repository_identity"]),
            repo_id=str(row["repo_id"]),
            scope_id=str(row["scope_id"]),
            source_run_id=str(row["source_run_id"]),
            source_cursor=int(row["source_cursor"]),
            expected_revision=int(row["expected_revision"]),
            expected_epoch=int(row["expected_epoch"]),
            status=str(row["status"]),
            attempts=int(row["attempts"]),
            max_attempts=int(row["max_attempts"]),
            lease_token=row["lease_token"],
            lease_until=row["lease_until"],
            next_attempt_at=row["next_attempt_at"],
            last_error=row["last_error"],
            agent=row["agent"],
            duration_seconds=row["duration_seconds"],
            cost_usd=row["cost_usd"],
            created_at=str(row["created_at"]),
            updated_at=str(row["updated_at"]),
        )
