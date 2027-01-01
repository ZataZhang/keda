"""协调服务的授权范围、独立预检和持久写入编排。"""

from __future__ import annotations

from backend.core.shared.interfaces.coordinated_authority_host import (
    CoordinatedPrincipal,
    ICoordinatedAuthorityHost,
)
from backend.core.shared.interfaces.coordinated_authority_ledger import (
    AuthorityAcquire,
    AuthorityApproval,
    AuthorityIntent,
    AuthorityLedgerConflict,
    ICoordinatedAuthorityLedger,
    OrdinaryReservation,
)
from backend.core.shared.interfaces.coordinated_merge_authority import CoordinationAuthorityError
from backend.core.use_cases.coordinated_merge_assessment import (
    COORDINATED_IDENTIFIER,
    COORDINATED_MEMBER_FIELDS,
    require_coordinated_assessment,
)
from backend.core.use_cases.coordinated_merge_execution import _candidate


def _identifier(payload: dict[str, object], key: str) -> str:
    value = payload.get(key)
    if not isinstance(value, str) or COORDINATED_IDENTIFIER.fullmatch(value) is None:
        raise CoordinationAuthorityError("Invalid coordination request.")
    return value


def _integer(payload: dict[str, object], key: str, *, minimum: int = 0) -> int:
    value = payload.get(key)
    if type(value) is not int or value < minimum:
        raise CoordinationAuthorityError("Invalid coordination request.")
    return value


class CoordinatedAuthorityService:
    """仅信任服务端认证主体、托管适配器和独占账本。"""

    def __init__(
        self,
        ledger: ICoordinatedAuthorityLedger,
        host: ICoordinatedAuthorityHost,
        principal: CoordinatedPrincipal,
    ) -> None:
        """绑定认证后的主体；每次请求都重新检查成员范围。"""
        if COORDINATED_IDENTIFIER.fullmatch(principal.name) is None:
            raise ValueError("Invalid authenticated principal.")
        self.ledger = ledger
        self.host = host
        self.principal = principal

    def _scope(self, candidate: dict[str, object]) -> list[dict[str, object]]:
        members = candidate.get("members")
        if not isinstance(members, list) or not members:
            raise CoordinationAuthorityError("Plan membership is unavailable.")
        for member in members:
            if (
                not isinstance(member, dict)
                or any(field not in member for field in COORDINATED_MEMBER_FIELDS)
                or not isinstance(member.get("repository_node_id"), str)
                or member["repository_node_id"] not in self.principal.repository_nodes
            ):
                raise CoordinationAuthorityError("Plan is outside the authenticated scope.")
        return members

    def _snapshot(self, plan_id: str) -> tuple[dict[str, object], dict[str, object]]:
        snapshot = self.ledger.snapshot(plan_id)
        preview, candidate = snapshot.get("preview"), snapshot.get("candidate")
        if not isinstance(preview, dict) or not isinstance(candidate, dict):
            raise CoordinationAuthorityError("Approved snapshot is unavailable.")
        if _candidate(preview) != candidate or snapshot.get("plan_digest") != candidate["digest"]:
            raise CoordinationAuthorityError("Approved snapshot does not match its digest.")
        self._scope(candidate)
        return preview, candidate

    def _verify(
        self, plan_id: str, candidate: dict[str, object], indices: list[int], policy: str
    ) -> None:
        observed = require_coordinated_assessment(self, plan_id, candidate, indices)
        if observed != policy:
            raise CoordinationAuthorityError("Policy changed; create and approve a new plan.")

    def _assess(self, payload: dict[str, object]) -> dict[str, object]:
        candidate, indices = payload.get("candidate"), payload.get("indices")
        _identifier(payload, "plan_id")
        if not isinstance(candidate, dict) or not isinstance(indices, list):
            raise CoordinationAuthorityError("Invalid assessment request.")
        members = self._scope(candidate)
        if (
            not indices
            or any(type(index) is not int or not 0 <= index < len(members) for index in indices)
            or indices != sorted(set(indices))
        ):
            raise CoordinationAuthorityError("Invalid assessment member order.")
        return self.host.assess(candidate, indices, self.principal)

    def _approve(self, payload: dict[str, object]) -> dict[str, object]:
        if not self.principal.can_approve:
            raise CoordinationAuthorityError("Authenticated principal cannot approve plans.")
        plan_id, policy = _identifier(payload, "plan_id"), _identifier(payload, "policy_version")
        preview, proposed = payload.get("preview"), payload.get("candidate")
        if not isinstance(preview, dict) or not isinstance(proposed, dict):
            raise CoordinationAuthorityError("Approval snapshot is unavailable.")
        candidate = _candidate(preview)
        if candidate != proposed:
            raise CoordinationAuthorityError("Approval snapshot does not match the candidate.")
        members = self._scope(candidate)
        self._verify(plan_id, candidate, list(range(len(members))), policy)
        return self.ledger.approve(
            AuthorityApproval(
                plan_id, candidate["digest"], policy, self.principal.name, candidate, preview
            )
        )

    def _pending(
        self, plan_id: str, candidate: dict[str, object], payload: dict[str, object]
    ) -> tuple[dict[str, object], list[int]]:
        status = self.ledger.status(plan_id)
        if (
            payload.get("plan_digest") != candidate["digest"]
            or payload.get("policy_version") != status.get("policy_version")
            or status.get("plan_digest") != candidate["digest"]
        ):
            raise CoordinationAuthorityError("Plan or policy does not match the approval.")
        steps = status["steps"]
        return status, [index for index, step in enumerate(steps) if step["state"] != "merged"]

    def _acquire(self, payload: dict[str, object]) -> dict[str, object]:
        plan_id = _identifier(payload, "plan_id")
        _, candidate = self._snapshot(plan_id)
        status, indices = self._pending(plan_id, candidate, payload)
        self._verify(plan_id, candidate, indices, status["policy_version"])
        resume = payload.get("resume")
        if type(resume) is not bool:
            raise CoordinationAuthorityError("Explicit resume state is required.")
        acquired = self.ledger.acquire(
            AuthorityAcquire(
                plan_id,
                candidate["digest"],
                status["policy_version"],
                _identifier(payload, "approval_id"),
                _identifier(payload, "owner_id"),
                resume,
            )
        )
        return {**acquired, "previous_owners_fenced": True}

    @staticmethod
    def _intent(payload: dict[str, object]) -> AuthorityIntent:
        return AuthorityIntent(
            _identifier(payload, "plan_id"),
            _identifier(payload, "lease"),
            _integer(payload, "generation", minimum=1),
            _integer(payload, "index"),
            _identifier(payload, "attempt_id"),
            _identifier(payload, "expected_head"),
            _identifier(payload, "expected_base"),
        )

    def _step(self, operation: str, payload: dict[str, object]) -> dict[str, object]:
        intent = self._intent(payload)
        _, candidate = self._snapshot(intent.plan_id)
        status, indices = self._pending(intent.plan_id, candidate, payload)
        members = self._scope(candidate)
        if intent.index not in indices or intent.index >= len(members):
            raise CoordinationAuthorityError("Step is not an unfinished plan member.")
        self._verify(intent.plan_id, candidate, indices, status["policy_version"])
        if operation == "intent":
            return self.ledger.record_intent(intent)

        def write() -> dict[str, object]:
            self._verify(intent.plan_id, candidate, indices, status["policy_version"])
            return self.host.merge(members[intent.index], intent)

        return self.ledger.execute_fenced(intent, write)

    def _ordinary_reservation(self, payload: dict[str, object]) -> OrdinaryReservation:
        repository = payload.get("repository")
        node = payload.get("repository_node_id")
        issue = payload.get("issue")
        pr = payload.get("pr")
        owner = _identifier(payload, "owner_id")
        if (
            not isinstance(repository, str)
            or not repository
            or len(repository) > 256
            or not isinstance(node, str)
            or not node
            or type(issue) is not int
            or issue < 1
            or type(pr) is not int
            or pr < 1
        ):
            raise CoordinationAuthorityError("Invalid ordinary queue member.")
        return OrdinaryReservation(repository, node, issue, pr, owner)

    def _ordinary_acquire(self, payload: dict[str, object]) -> dict[str, object]:
        member = self._ordinary_reservation(payload)
        if member.repository_node_id not in self.principal.repository_nodes:
            if self.ledger.ordinary_is_reserved(member.repository_node_id, member.pr):
                raise CoordinationAuthorityError(
                    "Member has an existing coordination reservation and remains blocked."
                )
            return {
                "repository": member.repository,
                "repository_node_id": member.repository_node_id,
                "issue": member.issue,
                "pr": member.pr,
                "state": "unmanaged",
                "repository_managed": False,
            }
        if self.host.ordinary_writer_control(member.repository_node_id) is not True:
            raise CoordinationAuthorityError(
                "Ordinary queue writer control cannot be proven; member remains blocked."
            )
        acquired = self.ledger.ordinary_acquire(member)
        return {**acquired, "legacy_clients_fenced": True}

    def _ordinary_release(self, payload: dict[str, object]) -> dict[str, object]:
        member = self._ordinary_reservation(payload)
        result = self.ledger.ordinary_release(
            member,
            _identifier(payload, "lease"),
            _integer(payload, "generation", minimum=1),
        )
        return result

    def request(self, operation: str, payload: dict[str, object]) -> dict[str, object]:
        """处理一次经认证的协议请求，禁止客户端提交托管端回执。"""
        if not isinstance(payload, dict):
            raise CoordinationAuthorityError("Invalid coordination request.")
        try:
            if operation == "assess":
                return self._assess(payload)
            if operation == "approve":
                return self._approve(payload)
            if (
                operation
                in {
                    "acquire",
                    "intent",
                    "merge",
                    "reconcile",
                    "cancel",
                    "ordinary_acquire",
                    "ordinary_release",
                }
                and not self.principal.can_execute
            ):
                raise CoordinationAuthorityError("Authenticated principal cannot execute plans.")
            if operation == "acquire":
                return self._acquire(payload)
            if operation == "ordinary_acquire":
                return self._ordinary_acquire(payload)
            if operation == "ordinary_release":
                return self._ordinary_release(payload)
            if operation in {"intent", "merge"}:
                return self._step(operation, payload)
            plan_id = _identifier(payload, "plan_id")
            preview, candidate = self._snapshot(plan_id)
            if operation == "snapshot":
                return {"plan_id": plan_id, "plan_digest": candidate["digest"], "preview": preview}
            if operation == "status":
                return self.ledger.status(plan_id)
            if operation == "cancel":
                return self.ledger.cancel(plan_id, _identifier(payload, "plan_digest"))
            if operation == "reconcile":
                ownership = None
                if "lease" in payload or "generation" in payload:
                    ownership = (
                        _identifier(payload, "lease"),
                        _integer(payload, "generation", minimum=1),
                    )
                return self.ledger.reconcile(plan_id, self.host.observe, ownership=ownership)
            raise CoordinationAuthorityError("Unsupported coordination operation.")
        except (AuthorityLedgerConflict, KeyError, TypeError, ValueError) as exc:
            raise CoordinationAuthorityError(
                "Coordination request could not be confirmed."
            ) from exc
