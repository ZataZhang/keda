"""组合 GitHub 只读保护观察与受 fencing 保护的写入器。"""

from __future__ import annotations

from backend.core.shared.interfaces.coordinated_authority_host import (
    CoordinatedPrincipal,
    CoordinatedIssueObservation,
    ICoordinatedFinalScan,
    ICoordinatedSourceVerification,
)
from backend.core.shared.interfaces.coordinated_authority_ledger import (
    COORDINATED_IDENTIFIER,
    AuthorityIntent,
)
from backend.core.shared.interfaces.coordinated_merge_authority import CoordinationAuthorityError
from backend.infrastructure.github_coordinated_protection import GitHubProtectionInspector
from backend.infrastructure.github_coordinated_facts import GitHubCoordinatedFacts
from backend.infrastructure.github_coordinated_review import GitHubReviewInspector
from backend.infrastructure.github_coordinated_writer import (
    GitHubCoordinatedWriter,
    IGitHubCoordinatedTransport,
)


class GitHubCoordinatedHost:
    """GitHub 产品适配器；尚未证实的部署、权限和来源门禁保持未知。"""

    def __init__(
        self,
        transport: IGitHubCoordinatedTransport,
        writer_app_id: int,
        writer_actor_id: int,
        policy_version: str,
    ) -> None:
        """绑定服务端配置的 GitHub App 和策略版本。"""
        if COORDINATED_IDENTIFIER.fullmatch(policy_version) is None:
            raise ValueError("Invalid GitHub coordination policy version.")
        self._protection = GitHubProtectionInspector(transport, writer_app_id)
        self._review = GitHubReviewInspector(transport)
        self._writer = GitHubCoordinatedWriter(transport, writer_actor_id)
        self._facts = GitHubCoordinatedFacts(transport, writer_actor_id)
        self._policy_version = policy_version
        self._final_scan: ICoordinatedFinalScan | None = None
        self._source_verification: ICoordinatedSourceVerification | None = None

    def bind_final_scan(self, final_scan: ICoordinatedFinalScan) -> None:
        """在服务启动时一次性绑定服务端登记和 Git 对象终扫。"""
        if self._final_scan is not None:
            raise ValueError("Final scan is already bound.")
        self._final_scan = final_scan

    def bind_source_verification(self, verification: ICoordinatedSourceVerification) -> None:
        """在服务启动时一次性绑定登记、Issue 和 Git 来源复核。"""
        if self._source_verification is not None:
            raise ValueError("Source verification is already bound.")
        self._source_verification = verification

    def read_issue(self, member: dict[str, object]) -> CoordinatedIssueObservation | None:
        """供来源门禁以服务凭据查询固定仓库的当前 Issue。"""
        return self._facts.read_issue(member)

    def assess(
        self,
        candidate: dict[str, object],
        indices: list[int],
        principal: CoordinatedPrincipal,
    ) -> dict[str, object]:
        """只报告能独立观察的事实，不由客户端提供待核实条件。"""
        members = candidate.get("members")
        if not isinstance(members, list) or not isinstance(candidate.get("digest"), str):
            raise CoordinationAuthorityError("GitHub candidate is unavailable.")
        assessments = []
        native_states = []
        uncontrolled_writer = False
        for index in indices:
            if type(index) is not int or not 0 <= index < len(members):
                raise CoordinationAuthorityError("GitHub candidate index is invalid.")
            member = members[index]
            if (
                not isinstance(member, dict)
                or member.get("repository_node_id") not in principal.repository_nodes
            ):
                raise CoordinationAuthorityError("GitHub candidate is outside the approved scope.")
            protection = self._protection.inspect(member)
            review = self._review.inspect(member)
            final_scan = self._final_scan.inspect(member) if self._final_scan else None
            source = self._source_verification.inspect(member) if self._source_verification else {}
            if type(final_scan) is not bool:
                final_scan = None
            checks = protection["checks"]
            review_checks = review["checks"]
            native_states.extend(
                (
                    checks.get("native_auto_merge_disabled"),
                    review_checks.get("native_auto_merge_disabled"),
                )
            )
            uncontrolled_writer = uncontrolled_writer or any(
                checks.get(key) is False for key in ("administrators_enforced", "restricted_to_app")
            )
            assessments.append(
                {
                    **member,
                    "evidence": {
                        "effective_permission": self._facts.effective_permission(member),
                        "review_and_protection": (
                            False
                            if "unmet" in {protection["protection_state"], review["state"]}
                            else True
                            if protection["protection_state"] == review["state"] == "verified"
                            else None
                        ),
                        "local_verification": source.get("local_verification"),
                        "final_forbidden_scan": final_scan,
                    },
                    "protection_observation": protection,
                    "review_observation": review,
                    "source_observation": source,
                }
            )
        native_disabled = (
            False
            if False in native_states
            else True
            if native_states and all(state is True for state in native_states)
            else None
        )
        return {
            "plan_digest": candidate["digest"],
            "policy_version": self._policy_version,
            "compatibility_verified": True if len(members) == 1 else None,
            "writer_control": {
                "exclusive_writer": False if uncontrolled_writer else None,
                "legacy_clients_fenced": False if uncontrolled_writer else None,
                "native_auto_merge_disabled": native_disabled,
            },
            "members": assessments,
        }

    def merge(self, member: dict[str, object], intent: AuthorityIntent) -> dict[str, object]:
        """只在协调服务完成所有资格与 fencing 检查后执行。"""
        return self._writer.merge(member, intent)

    def observe(self, member: dict[str, object], attempt_id: str) -> dict[str, object]:
        """使用真实 GitHub 记录复核操作归属。"""
        return self._writer.observe(member, attempt_id)

    def ordinary_writer_control(self, repository_node_id: str) -> bool | None:
        """当前 GitHub 接口不能证明旧客户端与在途写入已受 fencing。"""
        return None
