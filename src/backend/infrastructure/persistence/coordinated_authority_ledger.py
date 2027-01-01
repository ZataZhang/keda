"""协调服务独占数据库中的预留、代次及写入意图。"""

from __future__ import annotations

import json
import os
import sqlite3
import stat
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from uuid import uuid4

from backend.core.shared.interfaces.coordinated_authority_ledger import (
    AuthorityAcquire,
    AuthorityApproval,
    AuthorityIntent,
    AuthorityLedgerConflict,
    AuthorityObserver,
    OrdinaryReservation,
)
from backend.core.shared.models.cross_repo_candidate import is_immutable_commit_sha

_FAILED_EVIDENCE_FIELDS = (
    "confirmed_not_applied",
    "observed_merged",
    "observed_head",
    "target_branch",
)


def _is_confirmed_not_applied(receipt: dict[str, object], member: dict[str, object]) -> bool:
    return (
        receipt.get("state") == "failed"
        and receipt.get("confirmed_not_applied") is True
        and receipt.get("not_in_flight") is True
        and receipt.get("observed_merged") is False
        and receipt.get("observed_head") == member["head"]
        and receipt.get("target_branch") == member["base"]
    )


class SqliteCoordinatedAuthorityLedger:
    """供单一受信协调服务使用的事务账本；不证明托管侧写入排他。"""

    def __init__(self, path: Path, *, lease_seconds: float = 120.0) -> None:
        """打开服务私有目录中的专属数据库并核验版本。"""
        if lease_seconds <= 0 or path.is_symlink():
            raise ValueError("Invalid authority database or lease duration.")
        if os.name != "nt" and path.parent.stat().st_mode & 0o022:
            raise ValueError("Authority database directory must not be writable by other users.")
        flags = os.O_CREAT | os.O_RDWR | getattr(os, "O_NOFOLLOW", 0)
        descriptor = os.open(path, flags, 0o600)
        try:
            info = os.fstat(descriptor)
            if not stat.S_ISREG(info.st_mode) or (os.name != "nt" and info.st_mode & 0o077):
                raise ValueError("Authority database must be a private regular file.")
        finally:
            os.close(descriptor)
        self.path = path
        self.lease_seconds = lease_seconds
        with self._transaction() as connection:
            self._initialize(connection)

    @contextmanager
    def _transaction(self) -> Iterator[sqlite3.Connection]:
        connection = sqlite3.connect(self.path, timeout=30, isolation_level=None)
        connection.row_factory = sqlite3.Row
        try:
            connection.execute("PRAGMA foreign_keys = ON")
            connection.execute("PRAGMA synchronous = FULL")
            connection.execute("BEGIN IMMEDIATE")
            yield connection
            connection.execute("COMMIT")
        except BaseException:
            if connection.in_transaction:
                connection.execute("ROLLBACK")
            raise
        finally:
            connection.close()

    @staticmethod
    def _initialize(connection: sqlite3.Connection) -> None:
        version = connection.execute("PRAGMA user_version").fetchone()[0]
        tables = connection.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%'"
        ).fetchall()
        existing = {row[0] for row in tables}
        expected = {
            "authority_counter",
            "authority_plans",
            "authority_steps",
            "authority_reservations",
            "authority_attempts",
        }
        if (
            version not in (0, 1)
            or (version == 0 and existing)
            or (version == 1 and existing != expected)
        ):
            raise AuthorityLedgerConflict("Database is not an empty or compatible authority store.")
        statements = (
            "CREATE TABLE IF NOT EXISTS authority_counter (id INTEGER PRIMARY KEY, value INTEGER NOT NULL)",
            "INSERT OR IGNORE INTO authority_counter VALUES (1, 0)",
            """CREATE TABLE IF NOT EXISTS authority_plans (
                plan_id TEXT PRIMARY KEY, digest TEXT NOT NULL, policy TEXT NOT NULL,
                approved_by TEXT NOT NULL, approval_id TEXT NOT NULL,
                candidate TEXT NOT NULL, preview TEXT NOT NULL, state TEXT NOT NULL,
                generation INTEGER NOT NULL DEFAULT 0, owner TEXT, lease TEXT, expires REAL
            )""",
            """CREATE TABLE IF NOT EXISTS authority_steps (
                plan_id TEXT NOT NULL REFERENCES authority_plans(plan_id), idx INTEGER NOT NULL,
                member TEXT NOT NULL, node TEXT NOT NULL, pr INTEGER NOT NULL,
                state TEXT NOT NULL, attempt_id TEXT, outcome TEXT,
                PRIMARY KEY (plan_id, idx)
            )""",
            """CREATE TABLE IF NOT EXISTS authority_reservations (
                node TEXT NOT NULL, pr INTEGER NOT NULL, kind TEXT NOT NULL,
                plan_id TEXT, owner TEXT NOT NULL, lease TEXT NOT NULL, generation INTEGER NOT NULL,
                PRIMARY KEY (node, pr)
            )""",
            """CREATE TABLE IF NOT EXISTS authority_attempts (
                attempt_id TEXT PRIMARY KEY, plan_id TEXT NOT NULL, idx INTEGER NOT NULL,
                FOREIGN KEY (plan_id, idx) REFERENCES authority_steps(plan_id, idx)
            )""",
            "PRAGMA user_version = 1",
        )
        for statement in statements:
            connection.execute(statement)

    @staticmethod
    def _next_generation(connection: sqlite3.Connection) -> int:
        connection.execute("UPDATE authority_counter SET value = value + 1 WHERE id = 1")
        return connection.execute("SELECT value FROM authority_counter WHERE id = 1").fetchone()[0]

    @staticmethod
    def _plan(connection: sqlite3.Connection, plan_id: str) -> sqlite3.Row:
        plan = connection.execute(
            "SELECT * FROM authority_plans WHERE plan_id = ?", (plan_id,)
        ).fetchone()
        if plan is None:
            raise AuthorityLedgerConflict("Unknown plan.")
        return plan

    @staticmethod
    def _steps(connection: sqlite3.Connection, plan_id: str) -> list[sqlite3.Row]:
        return connection.execute(
            "SELECT * FROM authority_steps WHERE plan_id = ? ORDER BY idx", (plan_id,)
        ).fetchall()

    def approve(self, request: AuthorityApproval) -> dict[str, object]:
        """保存服务端已独立验证的不可变计划，不授予写权限。"""
        members = request.candidate.get("members")
        if (
            not request.plan_id
            or not request.approved_by
            or not request.policy_version
            or request.candidate.get("digest") != request.digest
            or request.preview.get("digest") != request.digest
            or not isinstance(members, list)
            or not members
        ):
            raise AuthorityLedgerConflict("Invalid approved plan.")
        keys: set[str] = set()
        for member in members:
            if (
                not isinstance(member, dict)
                or not isinstance(member.get("repository_node_id"), str)
                or not member["repository_node_id"]
                or type(member.get("pr")) is not int
                or member["pr"] < 1
                or not isinstance(member.get("head"), str)
                or not isinstance(member.get("base_head"), str)
                or not isinstance(member.get("base"), str)
                or member["repository_node_id"] in keys
            ):
                raise AuthorityLedgerConflict("Invalid or duplicate plan member.")
            keys.add(member["repository_node_id"])
        approval_id = uuid4().hex
        with self._transaction() as connection:
            try:
                connection.execute(
                    """INSERT INTO authority_plans
                    (plan_id, digest, policy, approved_by, approval_id, candidate, preview, state)
                    VALUES (?, ?, ?, ?, ?, ?, ?, 'approved')""",
                    (
                        request.plan_id,
                        request.digest,
                        request.policy_version,
                        request.approved_by,
                        approval_id,
                        json.dumps(request.candidate, ensure_ascii=False),
                        json.dumps(request.preview, ensure_ascii=False),
                    ),
                )
                for index, member in enumerate(members):
                    connection.execute(
                        """INSERT INTO authority_steps (plan_id, idx, member, node, pr, state)
                        VALUES (?, ?, ?, ?, ?, 'pending')""",
                        (
                            request.plan_id,
                            index,
                            json.dumps(member, ensure_ascii=False),
                            member["repository_node_id"],
                            member["pr"],
                        ),
                    )
            except sqlite3.IntegrityError as exc:
                raise AuthorityLedgerConflict("Plan already exists.") from exc
        return {
            "plan_id": request.plan_id,
            "plan_digest": request.digest,
            "policy_version": request.policy_version,
            "approved_by": request.approved_by,
            "approval_id": approval_id,
            "state": "approved",
        }

    def acquire(self, request: AuthorityAcquire) -> dict[str, object]:
        """在同一事务中争用所有未完成成员。"""
        if not request.owner_id:
            raise AuthorityLedgerConflict("Owner is required.")
        with self._transaction() as connection:
            plan = self._plan(connection, request.plan_id)
            steps = self._steps(connection, request.plan_id)
            if (
                request.digest != plan["digest"]
                or request.policy_version != plan["policy"]
                or request.approval_id != plan["approval_id"]
                or plan["state"] in {"cancelled", "completed"}
                or (plan["state"] != "approved" and not request.resume)
                or (plan["lease"] is not None and plan["expires"] > time.time())
                or any(step["state"] in {"intent", "unknown", "external"} for step in steps)
            ):
                raise AuthorityLedgerConflict("Plan ownership or result is unresolved.")
            pending = [step for step in steps if step["state"] != "merged"]
            if not pending:
                raise AuthorityLedgerConflict("No unfinished members.")
            generation = self._next_generation(connection)
            lease = uuid4().hex
            for step in sorted(pending, key=lambda entry: (entry["node"], entry["pr"])):
                old = connection.execute(
                    "SELECT * FROM authority_reservations WHERE node = ? AND pr = ?",
                    (step["node"], step["pr"]),
                ).fetchone()
                if old is not None and (old["kind"] != "plan" or old["plan_id"] != request.plan_id):
                    raise AuthorityLedgerConflict("Member is already reserved.")
                connection.execute(
                    """INSERT OR REPLACE INTO authority_reservations
                    (node, pr, kind, plan_id, owner, lease, generation)
                    VALUES (?, ?, 'plan', ?, ?, ?, ?)""",
                    (
                        step["node"],
                        step["pr"],
                        request.plan_id,
                        request.owner_id,
                        lease,
                        generation,
                    ),
                )
            connection.execute(
                """UPDATE authority_plans SET state = 'active', generation = ?, owner = ?,
                lease = ?, expires = ? WHERE plan_id = ?""",
                (
                    generation,
                    request.owner_id,
                    lease,
                    time.time() + self.lease_seconds,
                    request.plan_id,
                ),
            )
            return {
                "plan_id": request.plan_id,
                "plan_digest": request.digest,
                "policy_version": request.policy_version,
                "approval_id": request.approval_id,
                "owner_id": request.owner_id,
                "lease": lease,
                "generation": generation,
                "reserved_members": [
                    {"repository_node_id": step["node"], "pr": step["pr"]} for step in pending
                ],
                "lease_durable": True,
            }

    def _owned_step(
        self, connection: sqlite3.Connection, intent: AuthorityIntent
    ) -> tuple[sqlite3.Row, sqlite3.Row]:
        plan = self._plan(connection, intent.plan_id)
        steps = self._steps(connection, intent.plan_id)
        if (
            plan["state"] != "active"
            or plan["lease"] != intent.lease
            or plan["generation"] != intent.generation
            or plan["expires"] is None
            or plan["expires"] <= time.time()
            or type(intent.index) is not int
            or not 0 <= intent.index < len(steps)
            or not intent.attempt_id
            or any(step["state"] != "merged" for step in steps[: intent.index])
        ):
            raise AuthorityLedgerConflict("Expired owner or unordered operation.")
        step = steps[intent.index]
        member = json.loads(step["member"])
        if intent.expected_head != member["head"] or intent.expected_base != member["base_head"]:
            raise AuthorityLedgerConflict("Expected versions do not match the approval.")
        for remaining in steps:
            if remaining["state"] == "merged":
                continue
            reservation = connection.execute(
                "SELECT * FROM authority_reservations WHERE node = ? AND pr = ?",
                (remaining["node"], remaining["pr"]),
            ).fetchone()
            if reservation is None or (
                reservation["kind"] != "plan"
                or reservation["plan_id"] != intent.plan_id
                or reservation["lease"] != intent.lease
                or reservation["generation"] != intent.generation
            ):
                raise AuthorityLedgerConflict("Member reservation or ownership changed.")
        return plan, step

    def record_intent(self, intent: AuthorityIntent) -> dict[str, object]:
        """持久记录唯一操作号，未知结果不能退回待执行。"""
        with self._transaction() as connection:
            _, step = self._owned_step(connection, intent)
            if step["state"] not in {"pending", "failed"}:
                raise AuthorityLedgerConflict("Previous operation remains unresolved.")
            try:
                connection.execute(
                    "INSERT INTO authority_attempts VALUES (?, ?, ?)",
                    (intent.attempt_id, intent.plan_id, intent.index),
                )
            except sqlite3.IntegrityError as exc:
                raise AuthorityLedgerConflict("Operation identifier already exists.") from exc
            connection.execute(
                """UPDATE authority_steps SET state = 'intent', attempt_id = ?, outcome = NULL
                WHERE plan_id = ? AND idx = ?""",
                (intent.attempt_id, intent.plan_id, intent.index),
            )
        return {"state": "intent", "attempt_id": intent.attempt_id}

    def execute_fenced(
        self, intent: AuthorityIntent, write: Callable[[], dict[str, object]]
    ) -> dict[str, object]:
        """在账本排他事务中调用服务内部写入器；异常按结果未知持久化。"""
        with self._transaction() as connection:
            _, step = self._owned_step(connection, intent)
            if step["state"] != "intent" or step["attempt_id"] != intent.attempt_id:
                raise AuthorityLedgerConflict("Intent has already been used or does not match.")
            try:
                response = write()
            except Exception:  # noqa: BLE001 - 托管写入超时、断线等都不能推断为未发生。
                response = {"state": "unknown"}
            state = response.get("state") if isinstance(response, dict) else None
            member = json.loads(step["member"])
            if isinstance(response, dict) and _is_confirmed_not_applied(response, member):
                outcome = {key: response[key] for key in _FAILED_EVIDENCE_FIELDS}
                connection.execute(
                    "UPDATE authority_steps SET state = 'failed', outcome = ? WHERE plan_id = ? AND idx = ?",
                    (json.dumps(outcome), intent.plan_id, intent.index),
                )
                connection.execute(
                    "UPDATE authority_plans SET state = 'stopped', owner = NULL, lease = NULL, expires = NULL WHERE plan_id = ?",
                    (intent.plan_id,),
                )
                return {"state": "failed", "attempt_id": intent.attempt_id}
            if state != "accepted":
                state = "unknown"
            connection.execute(
                "UPDATE authority_steps SET state = 'unknown' WHERE plan_id = ? AND idx = ?",
                (intent.plan_id, intent.index),
            )
            if state == "unknown":
                connection.execute(
                    "UPDATE authority_plans SET state = 'stopped', owner = NULL, lease = NULL, expires = NULL WHERE plan_id = ?",
                    (intent.plan_id,),
                )
            return {"state": state, "attempt_id": intent.attempt_id}

    def status(self, plan_id: str) -> dict[str, object]:
        """读取已批准计划及操作历史。"""
        with self._transaction() as connection:
            plan = self._plan(connection, plan_id)
            steps = self._steps(connection, plan_id)
            result_steps = []
            for step in steps:
                entry = {"member": json.loads(step["member"]), "state": step["state"]}
                if step["attempt_id"] is not None:
                    entry["attempt_id"] = step["attempt_id"]
                if step["outcome"] is not None:
                    entry.update(json.loads(step["outcome"]))
                result_steps.append(entry)
            return {
                "plan_id": plan_id,
                "plan_digest": plan["digest"],
                "policy_version": plan["policy"],
                "approval_id": plan["approval_id"],
                "approved_by": plan["approved_by"],
                "generation": plan["generation"],
                "state": plan["state"],
                "steps": result_steps,
            }

    def reconcile(
        self,
        plan_id: str,
        observe: AuthorityObserver,
        *,
        ownership: tuple[str, int] | None = None,
    ) -> dict[str, object]:
        """用服务内部托管适配器核实回执；调用方不得从客户端接受对账结论。"""
        with self._transaction() as connection:
            plan = self._plan(connection, plan_id)
            steps = self._steps(connection, plan_id)
            if plan["state"] in {"cancelled", "completed"}:
                raise AuthorityLedgerConflict("Closed plan cannot be reconciled.")
            if (
                any(step["state"] in {"intent", "unknown"} for step in steps)
                and plan["lease"] is not None
                and plan["expires"] > time.time()
                and ownership != (plan["lease"], plan["generation"])
            ):
                raise AuthorityLedgerConflict("An active owner has an unresolved operation.")
            for step in steps:
                if step["state"] not in {"intent", "unknown"}:
                    continue
                member = json.loads(step["member"])
                receipt = observe(member, step["attempt_id"])
                if not isinstance(receipt, dict) or receipt.get("state") == "unknown":
                    continue
                if receipt.get("attempt_id") != step["attempt_id"]:
                    raise AuthorityLedgerConflict("Receipt belongs to another operation.")
                state = receipt.get("state")
                if state == "merged":
                    merge_sha = receipt.get("merge_sha")
                    if (
                        not isinstance(merge_sha, str)
                        or not is_immutable_commit_sha(merge_sha)
                        or receipt.get("target_branch") != member["base"]
                        or receipt.get("merged_head") != member["head"]
                        or receipt.get("attribution") != "coordinator"
                    ):
                        raise AuthorityLedgerConflict("Merge receipt lacks required evidence.")
                    outcome = {
                        key: receipt[key]
                        for key in ("merge_sha", "target_branch", "merged_head", "attribution")
                    }
                elif state == "failed":
                    if not _is_confirmed_not_applied(receipt, member):
                        raise AuthorityLedgerConflict("Unapplied operation is not proven.")
                    outcome = {key: receipt[key] for key in _FAILED_EVIDENCE_FIELDS}
                elif state == "external":
                    merge_sha = receipt.get("merge_sha")
                    if (
                        not isinstance(merge_sha, str)
                        or not is_immutable_commit_sha(merge_sha)
                        or not isinstance(receipt.get("target_branch"), str)
                        or not receipt["target_branch"]
                        or receipt.get("attribution") != "unverified"
                    ):
                        raise AuthorityLedgerConflict("External merge observation is incomplete.")
                    outcome = {
                        key: receipt[key] for key in ("merge_sha", "target_branch", "attribution")
                    }
                else:
                    raise AuthorityLedgerConflict("Unsupported reconciliation result.")
                connection.execute(
                    "UPDATE authority_steps SET state = ?, outcome = ? WHERE plan_id = ? AND idx = ?",
                    (state, json.dumps(outcome), plan_id, step["idx"]),
                )
                if state in {"failed", "external"}:
                    connection.execute(
                        "UPDATE authority_plans SET state = 'stopped', owner = NULL, lease = NULL, expires = NULL WHERE plan_id = ?",
                        (plan_id,),
                    )
            if all(step["state"] == "merged" for step in self._steps(connection, plan_id)):
                connection.execute(
                    "UPDATE authority_plans SET state = 'completed', owner = NULL, lease = NULL, expires = NULL WHERE plan_id = ?",
                    (plan_id,),
                )
                connection.execute(
                    "DELETE FROM authority_reservations WHERE kind = 'plan' AND plan_id = ?",
                    (plan_id,),
                )
        return self.status(plan_id)

    def snapshot(self, plan_id: str) -> dict[str, object]:
        """取回已批准的不可变预览，调用方负责先检查成员访问权限。"""
        with self._transaction() as connection:
            plan = self._plan(connection, plan_id)
            return {
                "plan_id": plan_id,
                "plan_digest": plan["digest"],
                "candidate": json.loads(plan["candidate"]),
                "preview": json.loads(plan["preview"]),
            }

    def cancel(self, plan_id: str, digest: str) -> dict[str, object]:
        """仅解除本计划的预留，未知写入须先对账。"""
        with self._transaction() as connection:
            plan = self._plan(connection, plan_id)
            steps = self._steps(connection, plan_id)
            if plan["digest"] != digest or any(
                step["state"] in {"intent", "unknown"} for step in steps
            ):
                raise AuthorityLedgerConflict("Plan or unresolved operation must be checked.")
            if plan["state"] == "completed":
                raise AuthorityLedgerConflict("Completed plan cannot be cancelled.")
            connection.execute(
                """UPDATE authority_steps SET state = 'cancelled'
                WHERE plan_id = ? AND state NOT IN ('merged', 'external')""",
                (plan_id,),
            )
            connection.execute(
                "DELETE FROM authority_reservations WHERE kind = 'plan' AND plan_id = ?", (plan_id,)
            )
            connection.execute(
                "UPDATE authority_plans SET state = 'cancelled', owner = NULL, lease = NULL, expires = NULL WHERE plan_id = ?",
                (plan_id,),
            )
        return self.status(plan_id)

    def ordinary_acquire(self, request: OrdinaryReservation) -> dict[str, object]:
        """保留普通队列成员；只有明确释放才能解除。"""
        if not request.repository_node_id or not request.owner_id or request.pr < 1:
            raise AuthorityLedgerConflict("Invalid ordinary reservation.")
        with self._transaction() as connection:
            existing = connection.execute(
                "SELECT 1 FROM authority_reservations WHERE node = ? AND pr = ?",
                (request.repository_node_id, request.pr),
            ).fetchone()
            if existing is not None:
                raise AuthorityLedgerConflict("Member is already reserved.")
            generation = self._next_generation(connection)
            lease = uuid4().hex
            connection.execute(
                """INSERT INTO authority_reservations
                (node, pr, kind, owner, lease, generation) VALUES (?, ?, 'ordinary', ?, ?, ?)""",
                (request.repository_node_id, request.pr, request.owner_id, lease, generation),
            )
            return {
                "repository": request.repository,
                "repository_node_id": request.repository_node_id,
                "issue": request.issue,
                "pr": request.pr,
                "owner_id": request.owner_id,
                "lease": lease,
                "generation": generation,
                "state": "acquired",
                "durable_until_release": True,
            }

    def ordinary_is_reserved(self, repository_node_id: str, pr: int) -> bool:
        """读取计划或普通队列的成员预留，不创建或修改账本状态。"""
        with self._transaction() as connection:
            reservation = connection.execute(
                "SELECT 1 FROM authority_reservations WHERE node = ? AND pr = ?",
                (repository_node_id, pr),
            ).fetchone()
            return reservation is not None

    def ordinary_release(
        self, request: OrdinaryReservation, lease: str, generation: int
    ) -> dict[str, object]:
        """仅由持有同一代次租约的普通队列释放自己的成员。"""
        with self._transaction() as connection:
            released = connection.execute(
                """DELETE FROM authority_reservations WHERE node = ? AND pr = ?
                AND kind = 'ordinary' AND owner = ? AND lease = ? AND generation = ?""",
                (request.repository_node_id, request.pr, request.owner_id, lease, generation),
            )
            if released.rowcount != 1:
                raise AuthorityLedgerConflict("Ordinary reservation does not match.")
        return {
            "state": "released",
            "owner_id": request.owner_id,
            "repository_node_id": request.repository_node_id,
            "pr": request.pr,
            "generation": generation,
        }
