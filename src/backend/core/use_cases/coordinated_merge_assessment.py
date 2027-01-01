"""受信协调端资格观察与写入前的严格资格判断。"""

from __future__ import annotations

from backend.core.shared.interfaces.coordinated_authority_ledger import COORDINATED_IDENTIFIER
from backend.core.shared.interfaces.coordinated_merge_authority import (
    CoordinationAuthorityError,
    ICoordinatedMergeAuthority,
)

COORDINATED_MEMBER_FIELDS = (
    "repo_id",
    "repository",
    "repository_node_id",
    "issue",
    "pr",
    "base",
    "head",
    "base_head",
    "local_policy_digest",
    "source_fingerprint",
    "authorization_sources",
    "prd_anchor",
    "prd_fingerprint",
)
_REQUIRED_EVIDENCE = (
    "effective_permission",
    "review_and_protection",
    "local_verification",
    "final_forbidden_scan",
)
_REQUIRED_CONTROL = ("exclusive_writer", "legacy_clients_fenced", "native_auto_merge_disabled")


def _qualification(value: object) -> str:
    if value is True:
        return "verified"
    if value is False:
        return "unmet"
    return "unknown"


def _combined(states: list[str]) -> str:
    if "unmet" in states:
        return "unmet"
    return "unknown" if "unknown" in states else "verified"


def observe_coordinated_assessment(
    authority: ICoordinatedMergeAuthority,
    plan_id: str,
    candidate: dict[str, object],
    indices: list[int],
) -> dict[str, object]:
    """只读获取绑定计划的资格观察；缺字段显示未知，不构成批准。"""
    response = authority.request(
        "assess", {"plan_id": plan_id, "candidate": candidate, "indices": indices}
    )
    policy = response.get("policy_version")
    assessments = response.get("members")
    if (
        response.get("plan_digest") != candidate["digest"]
        or not isinstance(policy, str)
        or COORDINATED_IDENTIFIER.fullmatch(policy) is None
        or not isinstance(assessments, list)
        or len(assessments) != len(indices)
    ):
        raise CoordinationAuthorityError(
            "Authority cannot prove plan eligibility or exclusive control."
        )
    control = response.get("writer_control")
    controls = {
        name: _qualification(control.get(name) if isinstance(control, dict) else None)
        for name in _REQUIRED_CONTROL
    }
    members = candidate["members"]
    observed_members = []
    for index, assessment in zip(indices, assessments, strict=True):
        member = members[index]
        if not isinstance(assessment, dict) or any(
            assessment.get(key) != member[key] for key in COORDINATED_MEMBER_FIELDS
        ):
            raise CoordinationAuthorityError(
                f"Member {member['repo_id']} has incomplete authority identity."
            )
        evidence = assessment.get("evidence")
        checks = {
            key: _qualification(evidence.get(key) if isinstance(evidence, dict) else None)
            for key in _REQUIRED_EVIDENCE
        }
        observed_members.append(
            {
                "repo_id": member["repo_id"],
                "state": _combined(list(checks.values())),
                "checks": checks,
            }
        )
    compatibility = _qualification(response.get("compatibility_verified"))
    return {
        "state": _combined(
            [compatibility, *controls.values(), *(member["state"] for member in observed_members)]
        ),
        "policy_version": policy,
        "compatibility": compatibility,
        "writer_control": controls,
        "members": observed_members,
    }


def require_coordinated_assessment(
    authority: ICoordinatedMergeAuthority,
    plan_id: str,
    candidate: dict[str, object],
    indices: list[int],
) -> str:
    """写入前要求兼容性、独占控制和所有成员均被当前端点核实。"""
    observed = observe_coordinated_assessment(authority, plan_id, candidate, indices)
    if observed["compatibility"] != "verified":
        raise CoordinationAuthorityError("Intermediate-version compatibility is not verified.")
    missing_control = [
        key for key, state in observed["writer_control"].items() if state != "verified"
    ]
    if missing_control:
        raise CoordinationAuthorityError(
            f"Authority control is unverified: {', '.join(missing_control)}"
        )
    for member in observed["members"]:
        missing = [key for key, state in member["checks"].items() if state != "verified"]
        if missing:
            raise CoordinationAuthorityError(
                f"Member {member['repo_id']} is blocked: {', '.join(missing)}"
            )
    return observed["policy_version"]
