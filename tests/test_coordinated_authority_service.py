"""协调服务与持久账本的合同测试；仅托管端由测试替身提供。"""

from __future__ import annotations

from pathlib import Path

import pytest

from backend.core.shared.interfaces.coordinated_authority_host import CoordinatedPrincipal
from backend.core.shared.interfaces.coordinated_merge_authority import CoordinationAuthorityError
from backend.core.shared.interfaces.coordinated_merge_drafts import CoordinatedMergeDraft
from backend.core.use_cases.coordinated_authority_service import CoordinatedAuthorityService
from backend.core.use_cases.coordinated_merge_execution import (
    CoordinatedExecutionRequest,
    approve_coordinated_plan,
    execute_coordinated_plan,
)
from backend.infrastructure.persistence.coordinated_authority_ledger import (
    SqliteCoordinatedAuthorityLedger,
)
from tests.test_coordinated_merge_execution import _Authority, _preview


class _Host:
    """只替代托管平台观察和写入，账本与服务均使用产品实现。"""

    def __init__(self) -> None:
        self.assessment = _Authority()
        self.writes: list[str] = []
        self.receipts: dict[str, dict[str, object]] = {}
        self.fail_repo: str | None = None

    def assess(self, candidate, indices, principal):
        return self.assessment.request("assess", {"candidate": candidate, "indices": indices})

    def merge(self, member, intent):
        self.writes.append(member["repository_node_id"])
        if member["repository_node_id"] == self.fail_repo:
            return {
                "state": "failed",
                "confirmed_not_applied": True,
                "not_in_flight": True,
                "observed_merged": False,
                "observed_head": member["head"],
                "target_branch": member["base"],
            }
        self.receipts[intent.attempt_id] = {
            "state": "merged",
            "attempt_id": intent.attempt_id,
            "merge_sha": "f" * 40,
            "merged_head": member["head"],
            "target_branch": member["base"],
            "attribution": "coordinator",
        }
        return {"state": "accepted"}

    def observe(self, member, attempt_id):
        return self.receipts.get(attempt_id, {"state": "unknown"})

    def ordinary_writer_control(self, repository_node_id):
        return True


def _request(tmp_path: Path):
    preview = _preview()
    principal = CoordinatedPrincipal(
        "operator",
        frozenset(member["repository_node_id"] for member in preview["members"]),
        True,
        True,
    )
    host = _Host()
    ledger = SqliteCoordinatedAuthorityLedger(tmp_path / "service.sqlite")
    service = CoordinatedAuthorityService(ledger, host, principal)
    draft = CoordinatedMergeDraft("plan-1", "draft", "", "", preview, ())
    return CoordinatedExecutionRequest(draft, lambda: preview, service), host


def test_product_service_executes_ordered_steps_through_persistent_ledger(tmp_path: Path) -> None:
    """客户端通过产品编排和账本按顺序写入，不会只修改测试替身状态。"""
    request, host = _request(tmp_path)
    approve_coordinated_plan(request, request.draft.preview["digest"])
    result = execute_coordinated_plan(request)
    assert result["state"] == "completed"
    assert host.writes == ["node-alpha", "node-beta", "node-gamma"]
    assert [step["state"] for step in result["steps"]] == ["merged", "merged", "merged"]
    assert execute_coordinated_plan(request)["state"] == "completed"
    assert len(host.writes) == 3


def test_product_service_rechecks_revocation_before_any_write(tmp_path: Path) -> None:
    """批准后撤销权限即停止，所有成员均不写入。"""
    request, host = _request(tmp_path)
    approve_coordinated_plan(request, request.draft.preview["digest"])
    host.assessment.revoke = True
    with pytest.raises(CoordinationAuthorityError):
        execute_coordinated_plan(request)
    assert host.writes == []


def test_product_service_stops_partial_failure_and_requires_resume(tmp_path: Path) -> None:
    """第二步确认为失败后保留首步，第三步只在显式续跑后执行。"""
    request, host = _request(tmp_path)
    approve_coordinated_plan(request, request.draft.preview["digest"])
    host.fail_repo = "node-beta"
    stopped = execute_coordinated_plan(request)
    assert stopped["state"] == "stopped"
    assert [step["state"] for step in stopped["steps"]] == ["merged", "failed", "pending"]
    assert host.writes == ["node-alpha", "node-beta"]
    host.fail_repo = None
    assert execute_coordinated_plan(request)["state"] == "stopped"
    completed = execute_coordinated_plan(request, resume=True)
    assert completed["state"] == "completed"
    assert host.writes == ["node-alpha", "node-beta", "node-beta", "node-gamma"]


def test_product_service_rejects_access_outside_authenticated_scope(tmp_path: Path) -> None:
    """已批准的私有计划不能由无相应仓库范围的主体读取。"""
    request, _ = _request(tmp_path)
    approve_coordinated_plan(request, request.draft.preview["digest"])
    service = request.authority
    restricted = CoordinatedAuthorityService(
        service.ledger,
        service.host,
        CoordinatedPrincipal("other", frozenset({"node-alpha"}), False, True),
    )
    with pytest.raises(CoordinationAuthorityError):
        restricted.request("snapshot", {"plan_id": "plan-1"})


def test_product_service_reserves_managed_ordinary_queue_and_leaves_other_repositories_unmanaged(
    tmp_path: Path,
) -> None:
    """普通队列通过产品服务竞争受管成员，范围外任务仍可走原队列。"""
    request, _ = _request(tmp_path)
    service = request.authority
    member = {
        "repository": "example/alpha",
        "repository_node_id": "node-alpha",
        "issue": 11,
        "pr": 7,
        "owner_id": "queue-worker-a",
    }
    acquired = service.request("ordinary_acquire", member)
    assert acquired["state"] == "acquired"
    assert acquired["legacy_clients_fenced"] is True
    assert acquired["durable_until_release"] is True

    competing = {**member, "owner_id": "queue-worker-b"}
    with pytest.raises(CoordinationAuthorityError):
        service.request("ordinary_acquire", competing)

    unmanaged = service.request(
        "ordinary_acquire",
        {**member, "repository": "example/other", "repository_node_id": "node-other"},
    )
    assert unmanaged["state"] == "unmanaged"
    assert unmanaged["repository_managed"] is False

    released = service.request(
        "ordinary_release",
        {
            **member,
            "lease": acquired["lease"],
            "generation": acquired["generation"],
        },
    )
    assert released["state"] == "released"


def test_product_service_blocks_ordinary_queue_when_writer_fencing_is_unknown(
    tmp_path: Path,
) -> None:
    """无法证明旧客户端受约束时不建立可能误导队列的预留。"""
    request, host = _request(tmp_path)
    host.ordinary_writer_control = lambda _node: None
    with pytest.raises(CoordinationAuthorityError, match="cannot be proven"):
        request.authority.request(
            "ordinary_acquire",
            {
                "repository": "example/alpha",
                "repository_node_id": "node-alpha",
                "issue": 11,
                "pr": 7,
                "owner_id": "queue-worker-a",
            },
        )


def test_product_service_requires_execution_authority_for_ordinary_reservation_and_release(
    tmp_path: Path,
) -> None:
    """普通队列的保留与释放都要求服务端执行授权。"""
    request, _ = _request(tmp_path)
    member = {
        "repository": "example/alpha",
        "repository_node_id": "node-alpha",
        "issue": 11,
        "pr": 7,
        "owner_id": "queue-worker-a",
    }
    acquired = request.authority.request("ordinary_acquire", member)
    restricted = CoordinatedAuthorityService(
        request.authority.ledger,
        request.authority.host,
        CoordinatedPrincipal("reader", frozenset({"node-alpha"}), True, False),
    )

    with pytest.raises(CoordinationAuthorityError, match="cannot execute"):
        restricted.request("ordinary_acquire", {**member, "owner_id": "reader-worker"})
    with pytest.raises(CoordinationAuthorityError, match="cannot execute"):
        restricted.request(
            "ordinary_release",
            {
                **member,
                "lease": acquired["lease"],
                "generation": acquired["generation"],
            },
        )

    released = request.authority.request(
        "ordinary_release",
        {
            **member,
            "lease": acquired["lease"],
            "generation": acquired["generation"],
        },
    )
    assert released["state"] == "released"


def test_product_service_keeps_old_reservations_blocked_after_scope_shrinks(
    tmp_path: Path,
) -> None:
    """缩小服务范围后仍拒绝绕过旧预留，并允许其持有者安全释放。"""
    request, _ = _request(tmp_path)
    member = {
        "repository": "example/alpha",
        "repository_node_id": "node-alpha",
        "issue": 11,
        "pr": 7,
        "owner_id": "queue-worker-a",
    }
    acquired = request.authority.request("ordinary_acquire", member)
    request.authority.principal = CoordinatedPrincipal("operator", frozenset(), True, True)

    with pytest.raises(CoordinationAuthorityError, match="existing coordination reservation"):
        request.authority.request("ordinary_acquire", {**member, "owner_id": "queue-worker-b"})

    released = request.authority.request(
        "ordinary_release",
        {
            **member,
            "lease": acquired["lease"],
            "generation": acquired["generation"],
        },
    )
    assert released["state"] == "released"
