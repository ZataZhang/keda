"""协调合并的批准前校验和受信任写入端编排。"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from hashlib import sha256
from typing import Callable
from uuid import uuid4

from backend.core.shared.interfaces.coordinated_merge_authority import (
    CoordinationAuthorityError,
    ICoordinatedMergeAuthority,
)
from backend.core.shared.interfaces.coordinated_merge_drafts import CoordinatedMergeDraft
from backend.core.shared.security.hosted_secrets import validate_owner_repo
from backend.core.use_cases.coordinated_merge_assessment import (
    COORDINATED_IDENTIFIER as _IDENTIFIER,
    COORDINATED_MEMBER_FIELDS as _MEMBER_FIELDS,
    observe_coordinated_assessment,
    require_coordinated_assessment as _assess,
)
from backend.core.use_cases.coordinated_merge_preview import (
    COORDINATED_AUTHORITY_BLOCKER,
    COORDINATED_CREDENTIAL_BLOCKER,
    COORDINATED_FINAL_SCAN_BLOCKER,
    COORDINATED_REVIEW_BLOCKER,
)

_HEX40 = re.compile(r"[0-9a-f]{40}\Z")
_HEX64 = re.compile(r"[0-9a-f]{64}\Z")
_NODE_ID = re.compile(r"[A-Za-z0-9_+/=-]{1,256}\Z")
_DELEGATED_BLOCKERS = frozenset(
    {
        COORDINATED_CREDENTIAL_BLOCKER,
        COORDINATED_REVIEW_BLOCKER,
        COORDINATED_FINAL_SCAN_BLOCKER,
    }
)


@dataclass(frozen=True)
class CoordinatedExecutionRequest:
    """保存的草稿、当前检查回调和唯一受信任的协调端。"""

    draft: CoordinatedMergeDraft
    refresh: Callable[[], dict[str, object]]
    authority: ICoordinatedMergeAuthority


def _is_digest(value: object, pattern: re.Pattern[str]) -> bool:
    return isinstance(value, str) and pattern.fullmatch(value) is not None and set(value) != {"0"}


def _unresolved_blocker(value: object, delegated: frozenset[str]) -> str | None:
    """仅返回可安全展示的首个本地阻塞。"""
    if not isinstance(value, list):
        return "blocker list unavailable"
    for reason in value:
        if not isinstance(reason, str) or not reason.isprintable():
            return "unreadable blocker"
        if reason not in delegated:
            return reason[:240]
    return None


def _candidate(preview: dict[str, object]) -> dict[str, object]:
    """只提取完成授权所需事实；未核实的本地阻塞不能由计划覆盖。"""
    members = preview.get("members")
    compatibility = preview.get("compatibility")
    group_blockers = preview.get("group_blockers")
    digest = preview.get("digest")
    if (
        not isinstance(members, list)
        or not members
        or not isinstance(compatibility, str)
        or not compatibility.strip()
        or len(compatibility) > 8192
        or not isinstance(group_blockers, list)
        or not _is_digest(digest, _HEX64)
    ):
        raise ValueError("Saved plan is incomplete; create a fresh preview.")
    canonical = {
        "members": members,
        "compatibility": compatibility,
        "group_blockers": group_blockers,
    }
    calculated = sha256(
        json.dumps(canonical, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode(
            "utf-8"
        )
    ).hexdigest()
    if digest != calculated:
        raise ValueError("Saved plan digest does not match its contents.")
    group_failure = _unresolved_blocker(group_blockers, frozenset({COORDINATED_AUTHORITY_BLOCKER}))
    if group_failure:
        raise ValueError(f"Plan blocked: {group_failure}")
    candidate_members: list[dict[str, object]] = []
    for member in members:
        if not isinstance(member, dict):
            raise ValueError("Plan member is invalid.")
        blockers = member.get("blockers")
        slug = member.get("repository")
        node = member.get("repository_node_id")
        blocked = _unresolved_blocker(blockers, _DELEGATED_BLOCKERS)
        if blocked:
            raise ValueError(f"Member {ascii(member.get('repo_id'))} blocked: {blocked}")
        if (
            not isinstance(slug, str)
            or not validate_owner_repo(slug)
            or any(segment in {".", ".."} for segment in slug.split("/"))
            or not isinstance(node, str)
            or _NODE_ID.fullmatch(node) is None
            or not isinstance(member.get("repo_id"), str)
            or _IDENTIFIER.fullmatch(member["repo_id"]) is None
            or type(member.get("issue")) is not int
            or member["issue"] < 1
            or type(member.get("pr")) is not int
            or member["pr"] < 1
            or not isinstance(member.get("base"), str)
            or not member["base"].strip()
            or any(ord(char) < 33 or ord(char) == 127 for char in member["base"])
            or not _is_digest(member.get("head"), _HEX40)
            or not _is_digest(member.get("base_head"), _HEX40)
            or not _is_digest(member.get("local_policy_digest"), _HEX64)
            or not _is_digest(member.get("source_fingerprint"), _HEX64)
            or not isinstance(member.get("authorization_sources"), list)
            or not member["authorization_sources"]
            or any(
                not isinstance(source, str) or not source or not source.isprintable()
                for source in member["authorization_sources"]
            )
            or member["authorization_sources"] != sorted(set(member["authorization_sources"]))
            or (member.get("prd_anchor") is not None and not isinstance(member["prd_anchor"], str))
            or (member.get("prd_anchor") is None and member.get("prd_fingerprint") is not None)
            or (
                isinstance(member.get("prd_anchor"), str)
                and not _is_digest(member.get("prd_fingerprint"), _HEX64)
            )
            or (
                member.get("prd_fingerprint") is not None
                and not _is_digest(member.get("prd_fingerprint"), _HEX64)
            )
            or member.get("checks") != "SUCCESS"
            or member.get("forbidden_path_check") != "clear"
            or not isinstance(member.get("remote_observation"), dict)
            or member["remote_observation"].get("state") != "open"
        ):
            raise ValueError("A member is blocked or its identity, policy or versions are unknown.")
        candidate_members.append({key: member[key] for key in _MEMBER_FIELDS})
    if any(
        len({str(member[field]).casefold() for member in candidate_members}) != len(members)
        for field in ("repo_id", "repository", "repository_node_id")
    ):
        raise ValueError("A repository occurs more than once in the plan.")
    return {"digest": digest, "compatibility": compatibility, "members": candidate_members}


def observe_preview_authority(
    preview: dict[str, object], authority: ICoordinatedMergeAuthority | None
) -> dict[str, object]:
    """评估当前快照，但不记录批准、预留或替代写入前复核。"""
    if authority is None:
        return {"state": "unknown", "reason": "trusted authority is not configured or unavailable"}
    try:
        candidate = _candidate(preview)
    except ValueError:
        return {"state": "unknown", "reason": "local prerequisites are not all verified"}
    try:
        return observe_coordinated_assessment(
            authority,
            f"preview-{uuid4().hex}",
            candidate,
            list(range(len(candidate["members"]))),
        )
    except Exception:  # noqa: BLE001 - 端点响应异常时预览必须保持未知且不泄露细节。
        return {"state": "unknown", "reason": "authority assessment could not be verified"}


def approve_coordinated_plan(
    request: CoordinatedExecutionRequest, digest: str
) -> dict[str, object]:
    """只对未改变的完整计划记录显式批准；此操作不发起合并。"""
    if request.draft.state != "draft" or request.draft.preview.get("digest") != digest:
        raise ValueError("A current draft and its exact displayed digest are required.")
    candidate = _candidate(request.draft.preview)
    reviewed = request.draft.preview.get("authority_preflight")
    if (
        not isinstance(reviewed, dict)
        or reviewed.get("state") != "verified"
        or not isinstance(reviewed.get("policy_version"), str)
        or _IDENTIFIER.fullmatch(reviewed["policy_version"]) is None
    ):
        raise ValueError(
            "Authority preflight is not verified; save a fresh preview before approval."
        )
    current_preview = request.refresh()
    fresh = _candidate(current_preview)
    if candidate != fresh:
        raise ValueError("Plan observations changed; preview and approve a new plan.")
    current_preflight = current_preview.get("authority_preflight")
    if (
        not isinstance(current_preflight, dict)
        or current_preflight.get("state") != "verified"
        or current_preflight.get("policy_version") != reviewed["policy_version"]
    ):
        raise ValueError("Authority preflight or policy changed; preview a new plan.")
    indices = list(range(len(candidate["members"])))
    policy = _assess(request.authority, request.draft.draft_id, candidate, indices)
    if policy != reviewed["policy_version"]:
        raise ValueError("Authority policy changed; preview and approve a new plan.")
    response = request.authority.request(
        "approve",
        {
            "plan_id": request.draft.draft_id,
            "candidate": candidate,
            "preview": request.draft.preview,
            "policy_version": policy,
        },
    )
    if (
        response.get("plan_id") != request.draft.draft_id
        or response.get("plan_digest") != digest
        or response.get("policy_version") != policy
        or response.get("state") != "approved"
        or not isinstance(response.get("approval_id"), str)
        or _IDENTIFIER.fullmatch(response["approval_id"]) is None
        or not isinstance(response.get("approved_by"), str)
        or _IDENTIFIER.fullmatch(response["approved_by"]) is None
    ):
        raise CoordinationAuthorityError("Approval was not confirmed; read authority status.")
    return {
        "plan_id": request.draft.draft_id,
        "digest": digest,
        "policy_version": policy,
        "state": "approved",
        "approval_id": response["approval_id"],
        "approved_by": response["approved_by"],
    }


def recover_coordinated_draft(
    authority: ICoordinatedMergeAuthority, plan_id: str
) -> CoordinatedMergeDraft:
    """从受信端恢复批准时快照；缺少本机历史库时仍须校验完整摘要。"""
    response = authority.request("snapshot", {"plan_id": plan_id})
    preview = response.get("preview")
    if response.get("plan_id") != plan_id or not isinstance(preview, dict):
        raise CoordinationAuthorityError("Approved plan snapshot is unavailable.")
    candidate = _candidate(preview)
    if response.get("plan_digest") != candidate["digest"]:
        raise CoordinationAuthorityError("Approved plan snapshot digest does not match.")
    return CoordinatedMergeDraft(plan_id, "draft", "", "", preview, ())


def _validated_status(
    response: dict[str, object], plan_id: str, candidate: dict[str, object]
) -> dict[str, object]:
    """拒绝不同计划、乱序结果或没有归属证据的合入回执。"""
    steps, policy, state = (
        response.get("steps"),
        response.get("policy_version"),
        response.get("state"),
    )
    approval_id, approved_by = response.get("approval_id"), response.get("approved_by")
    generation = response.get("generation")
    members = candidate["members"]
    if (
        response.get("plan_id") != plan_id
        or response.get("plan_digest") != candidate["digest"]
        or not isinstance(policy, str)
        or _IDENTIFIER.fullmatch(policy) is None
        or not isinstance(approval_id, str)
        or _IDENTIFIER.fullmatch(approval_id) is None
        or not isinstance(approved_by, str)
        or _IDENTIFIER.fullmatch(approved_by) is None
        or type(generation) is not int
        or generation < 0
        or state not in {"approved", "active", "stopped", "completed", "cancelled"}
        or not isinstance(steps, list)
        or len(steps) != len(members)
    ):
        raise CoordinationAuthorityError("Authority status does not match the approved plan.")
    projected = []
    attempts: set[str] = set()
    unfinished_seen = False
    for member, step in zip(members, steps, strict=True):
        if not isinstance(step, dict) or step.get("member") != member:
            raise CoordinationAuthorityError("Authority status contains a different member.")
        step_state = step.get("state")
        if step_state not in {
            "pending",
            "intent",
            "unknown",
            "failed",
            "merged",
            "external",
            "cancelled",
        }:
            raise CoordinationAuthorityError("Authority status contains an unknown step state.")
        if step_state == "merged":
            if (
                unfinished_seen
                or not _is_digest(step.get("merge_sha"), _HEX40)
                or step.get("target_branch") != member["base"]
                or step.get("merged_head") != member["head"]
                or step.get("attribution") != "coordinator"
                or not isinstance(step.get("attempt_id"), str)
                or _IDENTIFIER.fullmatch(step["attempt_id"]) is None
            ):
                raise CoordinationAuthorityError(
                    "Merged step lacks ordered, attributable remote evidence."
                )
        elif step_state == "external":
            if (
                not _is_digest(step.get("merge_sha"), _HEX40)
                or not isinstance(step.get("target_branch"), str)
                or not step["target_branch"]
                or any(ord(char) < 33 or ord(char) == 127 for char in step["target_branch"])
                or step.get("attribution") != "unverified"
            ):
                raise CoordinationAuthorityError("External merge observation is incomplete.")
            unfinished_seen = True
        else:
            unfinished_seen = True
        if step_state in {"intent", "unknown", "failed"} and (
            not isinstance(step.get("attempt_id"), str)
            or _IDENTIFIER.fullmatch(step["attempt_id"]) is None
        ):
            raise CoordinationAuthorityError(
                "Unfinished operation lacks its unique attempt identifier."
            )
        if step.get("attempt_id") is not None and (
            not isinstance(step["attempt_id"], str)
            or _IDENTIFIER.fullmatch(step["attempt_id"]) is None
        ):
            raise CoordinationAuthorityError("Authority returned an invalid attempt identifier.")
        if step.get("attempt_id") is not None:
            if step["attempt_id"] in attempts:
                raise CoordinationAuthorityError(
                    "One attempt identifier appears on multiple steps."
                )
            attempts.add(step["attempt_id"])
        if step_state == "failed" and (
            step.get("confirmed_not_applied") is not True
            or step.get("observed_head") != member["head"]
            or step.get("target_branch") != member["base"]
            or step.get("observed_merged") is not False
        ):
            raise CoordinationAuthorityError(
                "Failed operation is not proven unapplied; reconcile first."
            )
        reason = step.get("reason_code")
        projected.append(
            {
                "repo_id": member["repo_id"],
                "issue": member["issue"],
                "pr": member["pr"],
                "base": member["base"],
                "state": step_state,
                "merge_sha": step.get("merge_sha")
                if step_state in {"merged", "external"}
                else None,
                "target_branch": step.get("target_branch")
                if step_state in {"merged", "external"}
                else None,
                "attribution": step.get("attribution")
                if step_state in {"merged", "external"}
                else None,
                "attempt_id": step.get("attempt_id"),
                "reason_code": reason
                if isinstance(reason, str) and _IDENTIFIER.fullmatch(reason)
                else None,
            }
        )
    if state == "completed" and any(step["state"] != "merged" for step in projected):
        raise CoordinationAuthorityError("Authority reported completion with unfinished members.")
    if state == "cancelled" and any(
        step["state"] not in {"merged", "external", "cancelled"} for step in projected
    ):
        raise CoordinationAuthorityError(
            "Authority did not confirm release of all remaining members."
        )
    if state == "approved" and any(step["state"] != "pending" for step in projected):
        raise CoordinationAuthorityError("An unexecuted approval has unexpected step history.")
    return {
        "plan_id": plan_id,
        "digest": candidate["digest"],
        "policy_version": policy,
        "approval_id": approval_id,
        "approved_by": approved_by,
        "generation": generation,
        "state": state,
        "steps": projected,
        "guidance": (
            "Completed merges are retained. Reconcile unknown results before retry or cancellation; "
            "recheck authorization, policy, head/base, checks and protection before resuming. "
            "Changed members, content, order or policy require a new approval."
        ),
    }


def coordinated_plan_status(request: CoordinatedExecutionRequest) -> dict[str, object]:
    """从协调端读取并验证逐成员状态，不修改本地草稿。"""
    candidate = _candidate(request.draft.preview)
    response = request.authority.request("status", {"plan_id": request.draft.draft_id})
    return _validated_status(response, request.draft.draft_id, candidate)


def reconcile_coordinated_plan(request: CoordinatedExecutionRequest) -> dict[str, object]:
    """只对账远端意图和结果，不获取执行权或发起合并。"""
    candidate = _candidate(request.draft.preview)
    before = _refresh_status(request, candidate, "status")
    after = _refresh_status(request, candidate, "reconcile")
    _assert_history_preserved(before, after)
    return after


def _recheck_pending(
    candidate: dict[str, object], current: dict[str, object], steps: list[dict[str, object]]
) -> list[int]:
    """只重新比较未完成成员；已证实合入的成员不再作为开放 PR 预检。"""
    current_members, groups = current.get("members"), current.get("group_blockers")
    expected_members = candidate["members"]
    if (
        not isinstance(current_members, list)
        or len(current_members) != len(expected_members)
        or current.get("compatibility") != candidate["compatibility"]
        or not isinstance(groups, list)
        or _unresolved_blocker(groups, frozenset({COORDINATED_AUTHORITY_BLOCKER})) is not None
    ):
        raise ValueError("Plan order, compatibility or group blockers changed.")
    pending = []
    for index, (expected, observed, step) in enumerate(
        zip(expected_members, current_members, steps, strict=True)
    ):
        if step["state"] == "merged":
            continue
        if not isinstance(observed, dict):
            raise ValueError(f"Member {expected['repo_id']} observations are unavailable.")
        changed = [key for key in _MEMBER_FIELDS if observed.get(key) != expected[key]]
        if changed:
            raise ValueError(f"Member {expected['repo_id']} changed: {', '.join(changed)}")
        blockers = observed.get("blockers")
        blocked = _unresolved_blocker(blockers, _DELEGATED_BLOCKERS)
        if blocked:
            raise ValueError(f"Member {expected['repo_id']} blocked: {blocked}")
        if (
            observed.get("checks") != "SUCCESS"
            or observed.get("forbidden_path_check") != "clear"
            or not isinstance(observed.get("remote_observation"), dict)
            or observed["remote_observation"].get("state") != "open"
        ):
            raise ValueError(
                f"Member {expected['repo_id']} checks, path scan or remote state are unknown."
            )
        pending.append(index)
    return pending


def _refresh_status(
    request: CoordinatedExecutionRequest,
    candidate: dict[str, object],
    operation: str,
    *,
    ownership: tuple[str, int] | None = None,
) -> dict[str, object]:
    payload: dict[str, object] = {"plan_id": request.draft.draft_id}
    if ownership is not None:
        payload.update(lease=ownership[0], generation=ownership[1])
    response = request.authority.request(operation, payload)
    return _validated_status(response, request.draft.draft_id, candidate)


def _assert_history_preserved(before: dict[str, object], after: dict[str, object]) -> None:
    """已核实的合入和批准记录在后续观察中必须保持不变。"""
    if any(
        before[key] != after[key]
        for key in ("digest", "policy_version", "approval_id", "approved_by")
    ):
        raise CoordinationAuthorityError("The approved plan or policy changed; stop and recheck.")
    if after["generation"] < before["generation"]:
        raise CoordinationAuthorityError("The authority fencing generation moved backwards.")
    for previous, current in zip(before["steps"], after["steps"], strict=True):
        if previous["state"] in {"merged", "external"} and any(
            previous[key] != current[key]
            for key in ("state", "merge_sha", "attempt_id", "target_branch", "attribution")
        ):
            raise CoordinationAuthorityError("Previously confirmed merge history changed.")
        if previous["state"] in {"intent", "unknown"} and (
            current["state"] in {"pending", "cancelled"}
            or (current["state"] != "external" and previous["attempt_id"] != current["attempt_id"])
        ):
            raise CoordinationAuthorityError(
                "Unresolved operation lost its identity or was reset without proof."
            )


def execute_coordinated_plan(
    request: CoordinatedExecutionRequest, *, resume: bool = False
) -> dict[str, object]:
    """每步持久化意图并通过受控端条件合并，未知结果停止供新进程对账。"""
    if request.draft.state != "draft":
        raise ValueError("Cancelled local drafts cannot be executed.")
    candidate = _candidate(request.draft.preview)
    status = _refresh_status(request, candidate, "status")
    if status["state"] in {"completed", "cancelled"}:
        return status
    if status["state"] == "stopped" and not resume:
        return status
    if any(step["state"] in {"intent", "unknown"} for step in status["steps"]):
        if not resume:
            return status
        refreshed = _refresh_status(request, candidate, "reconcile")
        _assert_history_preserved(status, refreshed)
        status = refreshed
        if any(step["state"] in {"intent", "unknown"} for step in status["steps"]):
            return status
    if any(step["state"] in {"external", "cancelled"} for step in status["steps"]):
        return status
    if any(step["state"] == "failed" for step in status["steps"]) and not resume:
        return status
    indices = _recheck_pending(candidate, request.refresh(), status["steps"])
    if not indices:
        return status
    policy = _assess(request.authority, request.draft.draft_id, candidate, indices)
    if policy != status["policy_version"]:
        raise ValueError("Authority policy changed; reapprove the remaining plan.")
    owner_id = uuid4().hex
    acquired = request.authority.request(
        "acquire",
        {
            "plan_id": request.draft.draft_id,
            "plan_digest": candidate["digest"],
            "approval_id": status["approval_id"],
            "policy_version": policy,
            "owner_id": owner_id,
            "resume": resume,
        },
    )
    lease, generation = acquired.get("lease"), acquired.get("generation")
    scope = [
        {
            "repository_node_id": candidate["members"][index]["repository_node_id"],
            "pr": candidate["members"][index]["pr"],
        }
        for index in indices
    ]
    if (
        acquired.get("plan_id") != request.draft.draft_id
        or acquired.get("plan_digest") != candidate["digest"]
        or acquired.get("approval_id") != status["approval_id"]
        or acquired.get("policy_version") != policy
        or acquired.get("owner_id") != owner_id
        or acquired.get("reserved_members") != scope
        or acquired.get("lease_durable") is not True
        or acquired.get("previous_owners_fenced") is not True
        or not isinstance(lease, str)
        or _IDENTIFIER.fullmatch(lease) is None
        or type(generation) is not int
        or generation <= status["generation"]
    ):
        raise CoordinationAuthorityError("Exclusive authority was not confirmed; inspect status.")
    for index in indices:
        pending = _recheck_pending(candidate, request.refresh(), status["steps"])
        if (
            index not in pending
            or _assess(request.authority, request.draft.draft_id, candidate, pending) != policy
        ):
            raise ValueError("Current authorization or policy changed before a step.")
        member = candidate["members"][index]
        attempt_id = uuid4().hex
        operation = {
            "plan_id": request.draft.draft_id,
            "plan_digest": candidate["digest"],
            "policy_version": policy,
            "index": index,
            "attempt_id": attempt_id,
            "lease": lease,
            "generation": generation,
            "expected_head": member["head"],
            "expected_base": member["base_head"],
        }
        intent = request.authority.request("intent", operation)
        if intent.get("attempt_id") != attempt_id or intent.get("state") != "intent":
            raise CoordinationAuthorityError("Intent was not confirmed; reconcile before retry.")
        pending = _recheck_pending(candidate, request.refresh(), status["steps"])
        if (
            index not in pending
            or _assess(request.authority, request.draft.draft_id, candidate, pending) != policy
        ):
            raise ValueError("Current authorization or policy changed after recording intent.")
        result = request.authority.request("merge", operation)
        if result.get("attempt_id") != attempt_id or result.get("state") not in {
            "accepted",
            "failed",
        }:
            raise CoordinationAuthorityError("Merge result is unknown; reconcile before retry.")
        refreshed = _refresh_status(request, candidate, "reconcile", ownership=(lease, generation))
        _assert_history_preserved(status, refreshed)
        status = refreshed
        if status["generation"] != generation:
            raise CoordinationAuthorityError("Coordination authority changed owners; stop.")
        if status["steps"][index]["attempt_id"] != attempt_id:
            raise CoordinationAuthorityError("The reconciled result belongs to another attempt.")
        if status["steps"][index]["state"] != "merged":
            return status
        if status["state"] in {"completed", "cancelled", "stopped"}:
            return status
    return status


def cancel_coordinated_plan(request: CoordinatedExecutionRequest) -> dict[str, object]:
    """请求协调端解除剩余预留；存在未知操作时必须先对账。"""
    candidate = _candidate(request.draft.preview)
    status = _refresh_status(request, candidate, "status")
    if status["state"] in {"completed", "cancelled"}:
        return status
    if any(step["state"] in {"intent", "unknown"} for step in status["steps"]):
        raise CoordinationAuthorityError("An operation is unresolved; reconcile before cancelling.")
    response = request.authority.request(
        "cancel", {"plan_id": request.draft.draft_id, "plan_digest": candidate["digest"]}
    )
    result = _validated_status(response, request.draft.draft_id, candidate)
    if result["state"] != "cancelled":
        raise CoordinationAuthorityError("Cancellation was not confirmed; inspect status.")
    _assert_history_preserved(status, result)
    return result
