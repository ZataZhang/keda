"""协调端持久账本的所有权、预留和未知写入回归。"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys

import pytest

from backend.core.shared.interfaces.coordinated_authority_ledger import (
    AuthorityAcquire,
    AuthorityApproval,
    AuthorityIntent,
    AuthorityLedgerConflict,
    OrdinaryReservation,
)
from backend.infrastructure.persistence.coordinated_authority_ledger import (
    SqliteCoordinatedAuthorityLedger,
)


def _member(node: str, pr: int) -> dict[str, object]:
    return {
        "repo_id": node,
        "repository": f"example/{node.lower()}",
        "repository_node_id": node,
        "issue": pr,
        "pr": pr,
        "base": "main",
        "head": "a" * 40,
        "base_head": "b" * 40,
    }


def _approval(plan_id: str, members: list[dict[str, object]]) -> AuthorityApproval:
    return AuthorityApproval(
        plan_id=plan_id,
        digest="c" * 64,
        policy_version="policy-1",
        approved_by="operator",
        candidate={"digest": "c" * 64, "compatibility": "confirmed", "members": members},
        preview={"digest": "c" * 64, "members": members},
    )


def _acquire(
    plan_id: str, approval_id: str, owner: str, *, resume: bool = False
) -> AuthorityAcquire:
    return AuthorityAcquire(
        plan_id=plan_id,
        digest="c" * 64,
        policy_version="policy-1",
        approval_id=approval_id,
        owner_id=owner,
        resume=resume,
    )


def test_reservation_is_atomic_across_independent_connections(tmp_path: Path) -> None:
    """两个计划争用同一成员时只有一个成功，失败方不保留其他成员。"""
    database = tmp_path / "authority.sqlite"
    first = SqliteCoordinatedAuthorityLedger(database)
    second = SqliteCoordinatedAuthorityLedger(database)
    first_approval = first.approve(_approval("first", [_member("A", 1), _member("B", 2)]))
    second_approval = second.approve(_approval("second", [_member("B", 2), _member("C", 3)]))

    def attempt(ledger, request):
        try:
            return ledger.acquire(request)
        except AuthorityLedgerConflict:
            return None

    with ThreadPoolExecutor(max_workers=2) as executor:
        pending = [
            executor.submit(
                attempt, first, _acquire("first", first_approval["approval_id"], "one")
            ),
            executor.submit(
                attempt, second, _acquire("second", second_approval["approval_id"], "two")
            ),
        ]
        outcomes = [future.result() for future in pending]
    assert sum(outcome is not None for outcome in outcomes) == 1
    winner = "first" if outcomes[0] else "second"
    loser = "second" if winner == "first" else "first"
    assert first.status(winner)["state"] == "active"
    assert first.status(loser)["state"] == "approved"
    unrelated = "C" if loser == "second" else "A"
    ordinary = OrdinaryReservation(
        f"example/{unrelated.lower()}", unrelated, 9, 3 if unrelated == "C" else 1, "ordinary"
    )
    assert first.ordinary_acquire(ordinary)["state"] == "acquired"


def test_reservation_is_atomic_across_processes(tmp_path: Path) -> None:
    """不同服务进程争用交叠成员时，数据库只允许一个计划取得预留。"""
    database = tmp_path / "authority.sqlite"
    ledger = SqliteCoordinatedAuthorityLedger(database)
    first = ledger.approve(_approval("first", [_member("A", 1), _member("B", 2)]))
    second = ledger.approve(_approval("second", [_member("B", 2), _member("C", 3)]))
    command = """
import sys
from pathlib import Path
from backend.core.shared.interfaces.coordinated_authority_ledger import AuthorityAcquire, AuthorityLedgerConflict
from backend.infrastructure.persistence.coordinated_authority_ledger import SqliteCoordinatedAuthorityLedger
ledger = SqliteCoordinatedAuthorityLedger(Path(sys.argv[1]))
request = AuthorityAcquire(sys.argv[2], 'c' * 64, 'policy-1', sys.argv[3], sys.argv[2])
try:
    ledger.acquire(request)
except AuthorityLedgerConflict:
    print('reserved')
else:
    print('acquired')
"""
    processes = [
        subprocess.Popen(
            [sys.executable, "-c", command, str(database), name, approval["approval_id"]],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        for name, approval in (("first", first), ("second", second))
    ]
    try:
        results = [process.communicate(timeout=60) for process in processes]
    finally:
        for process in processes:
            if process.poll() is None:
                process.kill()
                process.wait(timeout=10)
    assert all(process.returncode == 0 for process in processes), results
    assert sorted(stdout.strip() for stdout, _ in results) == ["acquired", "reserved"]


def test_unknown_write_survives_reopen_and_cannot_be_replayed_or_cancelled(tmp_path: Path) -> None:
    """远端结果未知时，重启后保留意图和预留，不再调用写入回调。"""
    database = tmp_path / "authority.sqlite"
    ledger = SqliteCoordinatedAuthorityLedger(database)
    approved = ledger.approve(_approval("plan", [_member("A", 1)]))
    owner = ledger.acquire(_acquire("plan", approved["approval_id"], "owner"))
    intent = AuthorityIntent(
        "plan", owner["lease"], owner["generation"], 0, "attempt-1", "a" * 40, "b" * 40
    )
    assert ledger.record_intent(intent)["state"] == "intent"
    calls: list[str] = []

    def lost_reply():
        calls.append("write")
        raise TimeoutError("response lost")

    assert ledger.execute_fenced(intent, lost_reply)["state"] == "unknown"
    reopened = SqliteCoordinatedAuthorityLedger(database)
    assert reopened.status("plan")["steps"][0]["attempt_id"] == "attempt-1"
    with pytest.raises(AuthorityLedgerConflict):
        reopened.execute_fenced(intent, lost_reply)
    with pytest.raises(AuthorityLedgerConflict):
        reopened.cancel("plan", "c" * 64)
    assert calls == ["write"]


def test_old_generation_is_rejected_at_write_boundary(tmp_path: Path) -> None:
    """新所有权产生后，旧代次不能登记意图或执行写回调。"""
    ledger = SqliteCoordinatedAuthorityLedger(tmp_path / "authority.sqlite", lease_seconds=0.01)
    approved = ledger.approve(_approval("plan", [_member("A", 1)]))
    first = ledger.acquire(_acquire("plan", approved["approval_id"], "first"))
    import time

    time.sleep(0.03)
    second = ledger.acquire(_acquire("plan", approved["approval_id"], "second", resume=True))
    assert second["generation"] > first["generation"]
    stale = AuthorityIntent(
        "plan", first["lease"], first["generation"], 0, "old", "a" * 40, "b" * 40
    )
    with pytest.raises(AuthorityLedgerConflict):
        ledger.record_intent(stale)
    with pytest.raises(AuthorityLedgerConflict):
        ledger.execute_fenced(stale, lambda: {"state": "accepted"})


def test_reconcile_requires_matching_attempt_and_preserves_completed_step(tmp_path: Path) -> None:
    """对账不能把别的操作归因于本次，可信回执必须保留已完成历史。"""
    ledger = SqliteCoordinatedAuthorityLedger(tmp_path / "authority.sqlite")
    approved = ledger.approve(_approval("plan", [_member("A", 1), _member("B", 2)]))
    owner = ledger.acquire(_acquire("plan", approved["approval_id"], "owner"))
    intent = AuthorityIntent(
        "plan", owner["lease"], owner["generation"], 0, "op-1", "a" * 40, "b" * 40
    )
    ledger.record_intent(intent)
    assert ledger.execute_fenced(intent, lambda: {"state": "accepted"})["state"] == "accepted"
    receipt = {
        "state": "merged",
        "attempt_id": "another-operation",
        "merge_sha": "d" * 40,
        "target_branch": "main",
        "merged_head": "a" * 40,
        "attribution": "coordinator",
    }
    with pytest.raises(AuthorityLedgerConflict):
        ledger.reconcile("plan", lambda member, attempt: receipt)
    ownership = (owner["lease"], owner["generation"])
    with pytest.raises(AuthorityLedgerConflict):
        ledger.reconcile("plan", lambda member, attempt: receipt, ownership=ownership)
    assert ledger.status("plan")["steps"][0]["state"] == "unknown"
    receipt["attempt_id"] = "op-1"
    resolved = ledger.reconcile("plan", lambda member, attempt: receipt, ownership=ownership)
    assert resolved["steps"][0]["merge_sha"] == "d" * 40
    assert resolved["steps"][1]["state"] == "pending"
    cancelled = ledger.cancel("plan", "c" * 64)
    assert [step["state"] for step in cancelled["steps"]] == ["merged", "cancelled"]


def test_ordinary_release_requires_its_own_durable_lease(tmp_path: Path) -> None:
    """普通队列不得释放另一所有者的预留，也不会因重启自行解除。"""
    database = tmp_path / "authority.sqlite"
    ordinary = OrdinaryReservation("example/a", "A", 1, 1, "owner")
    lease = SqliteCoordinatedAuthorityLedger(database).ordinary_acquire(ordinary)
    reopened = SqliteCoordinatedAuthorityLedger(database)
    with pytest.raises(AuthorityLedgerConflict):
        reopened.ordinary_release(ordinary, "wrong-lease", lease["generation"])
    with pytest.raises(AuthorityLedgerConflict):
        reopened.ordinary_acquire(ordinary)
    assert (
        reopened.ordinary_release(ordinary, lease["lease"], lease["generation"])["state"]
        == "released"
    )
    assert reopened.ordinary_acquire(ordinary)["state"] == "acquired"


def test_failed_response_requires_proof_and_explicit_resume(tmp_path: Path) -> None:
    """只有托管端确认未写入且无在途请求，失败后才能显式续跑。"""
    ledger = SqliteCoordinatedAuthorityLedger(tmp_path / "authority.sqlite")
    approved = ledger.approve(_approval("plan", [_member("A", 1)]))
    owner = ledger.acquire(_acquire("plan", approved["approval_id"], "owner"))
    intent = AuthorityIntent(
        "plan", owner["lease"], owner["generation"], 0, "op-1", "a" * 40, "b" * 40
    )
    ledger.record_intent(intent)
    failed = {
        "state": "failed",
        "confirmed_not_applied": True,
        "not_in_flight": True,
        "observed_merged": False,
        "observed_head": "a" * 40,
        "target_branch": "main",
    }
    assert ledger.execute_fenced(intent, lambda: failed)["state"] == "failed"
    assert ledger.status("plan")["state"] == "stopped"
    with pytest.raises(AuthorityLedgerConflict):
        ledger.acquire(_acquire("plan", approved["approval_id"], "other"))
    resumed = ledger.acquire(_acquire("plan", approved["approval_id"], "other", resume=True))
    assert resumed["generation"] > owner["generation"]


def test_unproven_failure_stays_unknown(tmp_path: Path) -> None:
    """失败回包没有无在途写入的证据时不能重试。"""
    ledger = SqliteCoordinatedAuthorityLedger(tmp_path / "authority.sqlite")
    approved = ledger.approve(_approval("plan", [_member("A", 1)]))
    owner = ledger.acquire(_acquire("plan", approved["approval_id"], "owner"))
    intent = AuthorityIntent(
        "plan", owner["lease"], owner["generation"], 0, "op-1", "a" * 40, "b" * 40
    )
    ledger.record_intent(intent)
    assert ledger.execute_fenced(intent, lambda: {"state": "failed"})["state"] == "unknown"
    with pytest.raises(AuthorityLedgerConflict):
        ledger.acquire(_acquire("plan", approved["approval_id"], "other", resume=True))


def test_process_crash_inside_write_keeps_intent_and_blocks_takeover(tmp_path: Path) -> None:
    """写回调中的进程异常退出不会抹掉此前已提交的唯一意图。"""
    database = tmp_path / "authority.sqlite"
    ledger = SqliteCoordinatedAuthorityLedger(database)
    approved = ledger.approve(_approval("plan", [_member("A", 1)]))
    owner = ledger.acquire(_acquire("plan", approved["approval_id"], "owner"))
    command = """
import json, os, sys
from pathlib import Path
from backend.core.shared.interfaces.coordinated_authority_ledger import AuthorityIntent
from backend.infrastructure.persistence.coordinated_authority_ledger import SqliteCoordinatedAuthorityLedger
info = json.loads(sys.argv[2])
ledger = SqliteCoordinatedAuthorityLedger(Path(sys.argv[1]))
intent = AuthorityIntent('plan', info['lease'], info['generation'], 0, 'crashed-op', 'a' * 40, 'b' * 40)
ledger.record_intent(intent)
ledger.execute_fenced(intent, lambda: os._exit(17))
"""
    child = subprocess.run(
        [sys.executable, "-c", command, str(database), json.dumps(owner)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert child.returncode == 17
    reopened = SqliteCoordinatedAuthorityLedger(database)
    step = reopened.status("plan")["steps"][0]
    assert step["state"] == "intent" and step["attempt_id"] == "crashed-op"
    with pytest.raises(AuthorityLedgerConflict):
        reopened.acquire(_acquire("plan", approved["approval_id"], "other", resume=True))


def test_cancelling_unacquired_plan_does_not_release_another_plan(tmp_path: Path) -> None:
    """重叠计划取消时只释放本计划的预留。"""
    ledger = SqliteCoordinatedAuthorityLedger(tmp_path / "authority.sqlite")
    first = ledger.approve(_approval("first", [_member("A", 1), _member("B", 2)]))
    second = ledger.approve(_approval("second", [_member("B", 2), _member("C", 3)]))
    ledger.acquire(_acquire("first", first["approval_id"], "owner"))
    with pytest.raises(AuthorityLedgerConflict):
        ledger.acquire(_acquire("second", second["approval_id"], "other"))
    assert ledger.cancel("second", "c" * 64)["state"] == "cancelled"
    with pytest.raises(AuthorityLedgerConflict):
        ledger.ordinary_acquire(OrdinaryReservation("example/b", "B", 2, 2, "ordinary"))
    assert (
        ledger.ordinary_acquire(OrdinaryReservation("example/c", "C", 3, 3, "ordinary"))["state"]
        == "acquired"
    )


def test_foreign_database_is_not_migrated_or_overwritten(tmp_path: Path) -> None:
    """专属账本不能误用现有历史库，即使版本号同为 1。"""
    database = tmp_path / "foreign.sqlite"
    with sqlite3.connect(database) as connection:
        connection.execute("CREATE TABLE unrelated (value TEXT NOT NULL)")
        connection.execute("INSERT INTO unrelated VALUES ('preserve')")
        connection.execute("PRAGMA user_version = 1")
    if os.name != "nt":
        database.chmod(0o600)
    with pytest.raises(AuthorityLedgerConflict):
        SqliteCoordinatedAuthorityLedger(database)
    with sqlite3.connect(database) as connection:
        assert connection.execute("SELECT value FROM unrelated").fetchone() == ("preserve",)
        assert connection.execute("PRAGMA integrity_check").fetchone() == ("ok",)
