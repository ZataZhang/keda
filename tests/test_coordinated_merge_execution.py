"""协调执行的授权、回包丢失和状态边界。"""

from copy import deepcopy
from hashlib import sha256
import json

import pytest

from backend.core.shared.interfaces.coordinated_merge_authority import CoordinationAuthorityError
from backend.core.shared.interfaces.coordinated_merge_drafts import CoordinatedMergeDraft
from backend.core.use_cases.coordinated_merge_execution import (
    CoordinatedExecutionRequest,
    approve_coordinated_plan,
    cancel_coordinated_plan,
    execute_coordinated_plan,
    observe_preview_authority,
)
from backend.core.use_cases.coordinated_merge_preview import (
    COORDINATED_AUTHORITY_BLOCKER,
    COORDINATED_NO_SOURCE_FINGERPRINT,
)


def _preview() -> dict:
    members = []
    for position, repo_id in enumerate(("alpha", "beta", "gamma"), start=1):
        members.append(
            {
                "repo_id": repo_id,
                "repository": f"example/{repo_id}",
                "repository_node_id": f"node-{repo_id}",
                "issue": position,
                "pr": position + 10,
                "base": "main",
                "head": str(position) * 40,
                "base_head": str(position + 3) * 40,
                "local_policy_digest": str(position + 6) * 64,
                "source_fingerprint": COORDINATED_NO_SOURCE_FINGERPRINT,
                "authorization_sources": ["issue-label:auto-merge"],
                "prd_anchor": None,
                "prd_fingerprint": None,
                "checks": "SUCCESS",
                "forbidden_path_check": "clear",
                "remote_observation": {"state": "open"},
                "blockers": [
                    "effective credential permission for merge has not been verified",
                    "review and branch-protection requirements are not fully verified",
                    "local verification and final forbidden-path scan remain required",
                ],
            }
        )
    preview = {
        "members": members,
        "compatibility": "Intermediate versions are compatible.",
        "group_blockers": [COORDINATED_AUTHORITY_BLOCKER],
    }
    preview["digest"] = sha256(
        json.dumps(preview, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode(
            "utf-8"
        )
    ).hexdigest()
    preview["authority_preflight"] = {"state": "verified", "policy_version": "policy-v1"}
    return preview


class _Authority:
    """受控测试端：记录有序状态、意图和请求次数。"""

    def __init__(self) -> None:
        self.candidate = None
        self.plan_id = "d" * 32
        self.policy = "policy-v1"
        self.state = "approved"
        self.steps = []
        self.calls: list[tuple[str, dict]] = []
        self.revoke = False
        self.fail_index = None
        self.lose_response_index = None
        self.applied: set[int] = set()
        self.generation = 0

    def request(self, operation: str, payload: dict) -> dict:
        self.calls.append((operation, deepcopy(payload)))
        if operation == "assess":
            candidate = payload["candidate"]
            return {
                "plan_digest": candidate["digest"],
                "policy_version": self.policy,
                "writer_control": {
                    "exclusive_writer": True,
                    "legacy_clients_fenced": True,
                    "native_auto_merge_disabled": True,
                },
                "compatibility_verified": True,
                "members": [
                    {
                        **candidate["members"][index],
                        "evidence": {
                            "effective_permission": not (self.revoke and index == 1),
                            "review_and_protection": True,
                            "local_verification": True,
                            "final_forbidden_scan": True,
                        },
                    }
                    for index in payload["indices"]
                ],
            }
        if operation == "approve":
            self.candidate = payload["candidate"]
            self.steps = [
                {"member": deepcopy(member), "state": "pending"}
                for member in self.candidate["members"]
            ]
            return {
                "plan_id": self.plan_id,
                "plan_digest": self.candidate["digest"],
                "policy_version": self.policy,
                "state": "approved",
                "approval_id": "approval-1",
                "approved_by": "fixture-operator",
            }
        if operation == "status":
            return self._status()
        if operation == "acquire":
            self.state = "active"
            self.generation += 1
            return {
                "plan_id": self.plan_id,
                "plan_digest": self.candidate["digest"],
                "owner_id": payload["owner_id"],
                "approval_id": "approval-1",
                "policy_version": self.policy,
                "lease": "lease-1",
                "generation": self.generation,
                "lease_durable": True,
                "previous_owners_fenced": True,
                "reserved_members": [
                    {
                        "repository_node_id": step["member"]["repository_node_id"],
                        "pr": step["member"]["pr"],
                    }
                    for step in self.steps
                    if step["state"] != "merged"
                ],
            }
        if operation == "intent":
            self.steps[payload["index"]].update(state="intent", attempt_id=payload["attempt_id"])
            return {"attempt_id": payload["attempt_id"], "state": "intent"}
        if operation == "merge":
            index = payload["index"]
            if index == self.fail_index:
                self.steps[index].update(
                    state="failed",
                    confirmed_not_applied=True,
                    observed_head=self.steps[index]["member"]["head"],
                    observed_merged=False,
                    target_branch=self.steps[index]["member"]["base"],
                )
                self.state = "stopped"
                return {"attempt_id": payload["attempt_id"], "state": "failed"}
            self.applied.add(index)
            self.steps[index]["state"] = "unknown"
            if index == self.lose_response_index:
                raise CoordinationAuthorityError("response lost")
            return {"attempt_id": payload["attempt_id"], "state": "accepted"}
        if operation == "reconcile":
            for index in self.applied:
                step = self.steps[index]
                step.update(
                    state="merged",
                    merge_sha="f" * 40,
                    target_branch=step["member"]["base"],
                    merged_head=step["member"]["head"],
                    attribution="coordinator",
                )
            self.state = (
                "completed" if all(step["state"] == "merged" for step in self.steps) else "active"
            )
            return self._status()
        if operation == "cancel":
            for step in self.steps:
                if step["state"] not in {"merged", "external"}:
                    step["state"] = "cancelled"
            self.state = "cancelled"
            return self._status()
        raise AssertionError(operation)

    def _status(self) -> dict:
        return {
            "plan_id": self.plan_id,
            "plan_digest": self.candidate["digest"],
            "policy_version": self.policy,
            "approval_id": "approval-1",
            "approved_by": "fixture-operator",
            "generation": self.generation,
            "state": self.state,
            "steps": deepcopy(self.steps),
        }


def _request(authority: _Authority, current: dict | None = None) -> CoordinatedExecutionRequest:
    preview = _preview()
    draft = CoordinatedMergeDraft(authority.plan_id, "draft", "", "", preview, ())
    return CoordinatedExecutionRequest(draft, lambda: deepcopy(current or preview), authority)


def test_approval_rechecks_drift_and_authority_before_any_approval() -> None:
    authority = _Authority()
    request = _request(authority)
    authority.revoke = True
    with pytest.raises(CoordinationAuthorityError, match="beta.*effective_permission"):
        approve_coordinated_plan(request, request.draft.preview["digest"])
    assert [operation for operation, _ in authority.calls] == ["assess"]

    authority.revoke = False
    current = _preview()
    current["members"][2]["head"] = "a" * 40
    changed = _request(authority, current)
    with pytest.raises(ValueError, match="digest"):
        approve_coordinated_plan(changed, changed.draft.preview["digest"])
    assert all(operation != "approve" for operation, _ in authority.calls)

    current = _preview()
    current["members"][0]["authorization_sources"] = ["prd-label:prd-auto-merge"]
    current["members"][0]["prd_anchor"] = "tasks/archive/fixture.md"
    current["members"][0]["prd_fingerprint"] = "e" * 64
    changed_authority = _request(authority, current)
    with pytest.raises(ValueError, match="digest"):
        approve_coordinated_plan(changed_authority, changed_authority.draft.preview["digest"])
    assert all(operation != "approve" for operation, _ in authority.calls)


def test_approval_rejects_authority_policy_changed_since_preview() -> None:
    """批准不能静默采用预览展示后发生变化的协调端策略。"""
    authority = _Authority()
    request = _request(authority)
    request.draft.preview["authority_preflight"] = {
        "state": "verified",
        "policy_version": "policy-v1",
    }
    authority.policy = "policy-v2"
    with pytest.raises(ValueError, match="policy changed"):
        approve_coordinated_plan(request, request.draft.preview["digest"])
    assert not any(operation == "approve" for operation, _ in authority.calls)


@pytest.mark.parametrize("preflight", [None, {"state": "unknown"}, {"state": "unmet"}])
def test_approval_requires_a_verified_saved_preflight(preflight) -> None:
    """旧草稿或未满足的资格观察不能被直接批准。"""
    authority = _Authority()
    request = _request(authority)
    if preflight is None:
        request.draft.preview.pop("authority_preflight")
    else:
        request.draft.preview["authority_preflight"] = preflight
    with pytest.raises(ValueError, match="preflight is not verified"):
        approve_coordinated_plan(request, request.draft.preview["digest"])
    assert not authority.calls


@pytest.mark.parametrize(
    "missing_control",
    ["exclusive_writer", "legacy_clients_fenced", "native_auto_merge_disabled", "compatibility"],
)
def test_approval_rejects_unverified_writer_control(missing_control: str) -> None:
    class UnverifiedAuthority(_Authority):
        def request(self, operation: str, payload: dict) -> dict:
            result = super().request(operation, payload)
            if operation == "assess":
                if missing_control == "compatibility":
                    result["compatibility_verified"] = False
                else:
                    result["writer_control"][missing_control] = False
            return result

    authority = UnverifiedAuthority()
    request = _request(authority)
    with pytest.raises(CoordinationAuthorityError, match="unverified|not verified"):
        approve_coordinated_plan(request, request.draft.preview["digest"])
    assert [operation for operation, _ in authority.calls] == ["assess"]


def test_failed_second_step_stops_and_explicit_resume_skips_first() -> None:
    authority = _Authority()
    request = _request(authority)
    approve_coordinated_plan(request, request.draft.preview["digest"])
    authority.fail_index = 1
    stopped = execute_coordinated_plan(request)
    assert [step["state"] for step in stopped["steps"]] == ["merged", "failed", "pending"]
    assert [body["index"] for operation, body in authority.calls if operation == "merge"] == [0, 1]
    authority.fail_index = None
    completed = execute_coordinated_plan(request, resume=True)
    assert completed["state"] == "completed"
    assert [body["index"] for operation, body in authority.calls if operation == "merge"] == [
        0,
        1,
        1,
        2,
    ]


def test_lost_merge_response_requires_new_process_reconciliation() -> None:
    authority = _Authority()
    request = _request(authority)
    approve_coordinated_plan(request, request.draft.preview["digest"])
    authority.lose_response_index = 1
    with pytest.raises(CoordinationAuthorityError, match="response lost"):
        execute_coordinated_plan(request)
    assert [body["index"] for operation, body in authority.calls if operation == "merge"] == [0, 1]
    with pytest.raises(CoordinationAuthorityError, match="reconcile before cancelling"):
        cancel_coordinated_plan(request)
    authority.lose_response_index = None
    resumed = execute_coordinated_plan(_request(authority), resume=True)
    assert resumed["state"] == "completed"
    assert [body["index"] for operation, body in authority.calls if operation == "merge"] == [
        0,
        1,
        2,
    ]


@pytest.mark.parametrize("reconciled_state", ["pending", "other_merged", "other_failed"])
def test_reconcile_never_discards_or_reassigns_an_unknown_attempt(reconciled_state: str) -> None:
    """未知回包不能退回待执行，也不能把另一操作的结果归因于原意图。"""

    class RegressingAuthority(_Authority):
        corrupt_reconcile = False

        def request(self, operation: str, payload: dict) -> dict:
            if operation != "reconcile" or not self.corrupt_reconcile:
                return super().request(operation, payload)
            self.calls.append((operation, deepcopy(payload)))
            step = self.steps[0]
            if reconciled_state == "pending":
                step["state"] = "pending"
                step.pop("attempt_id", None)
            elif reconciled_state == "other_merged":
                step.update(
                    state="merged",
                    attempt_id="different-attempt",
                    merge_sha="f" * 40,
                    target_branch=step["member"]["base"],
                    merged_head=step["member"]["head"],
                    attribution="coordinator",
                )
            else:
                step.update(
                    state="failed",
                    attempt_id="different-attempt",
                    confirmed_not_applied=True,
                    observed_head=step["member"]["head"],
                    observed_merged=False,
                    target_branch=step["member"]["base"],
                )
            self.state = "active"
            return self._status()

    authority = RegressingAuthority()
    request = _request(authority)
    approve_coordinated_plan(request, request.draft.preview["digest"])
    authority.lose_response_index = 0
    with pytest.raises(CoordinationAuthorityError, match="response lost"):
        execute_coordinated_plan(request)
    assert authority.applied == {0}
    assert authority.steps[0]["state"] == "unknown"
    authority.calls.clear()
    authority.corrupt_reconcile = True
    with pytest.raises(CoordinationAuthorityError, match="Unresolved operation"):
        execute_coordinated_plan(_request(authority), resume=True)
    assert [operation for operation, _ in authority.calls] == ["status", "reconcile"]


def test_stopped_plan_with_pending_members_requires_explicit_resume() -> None:
    """即使端点没有标记失败成员，暂停后的待执行项也不能自动推进。"""
    authority = _Authority()
    request = _request(authority)
    approve_coordinated_plan(request, request.draft.preview["digest"])
    authority.state = "stopped"
    authority.calls.clear()
    status = execute_coordinated_plan(request)
    assert status["state"] == "stopped"
    assert [operation for operation, _ in authority.calls] == ["status"]
    assert execute_coordinated_plan(request, resume=True)["state"] == "completed"


def test_reconcile_allows_confirmed_unapplied_attempt_to_resume() -> None:
    """同一操作得到明确未生效证明后，可由显式续跑创建新意图。"""

    class UnappliedAuthority(_Authority):
        first_reconcile = True

        def request(self, operation: str, payload: dict) -> dict:
            if operation == "reconcile" and self.first_reconcile:
                self.first_reconcile = False
                self.calls.append((operation, deepcopy(payload)))
                step = self.steps[0]
                step.update(
                    state="failed",
                    confirmed_not_applied=True,
                    observed_head=step["member"]["head"],
                    observed_merged=False,
                    target_branch=step["member"]["base"],
                )
                self.state = "stopped"
                return self._status()
            return super().request(operation, payload)

    authority = UnappliedAuthority()
    request = _request(authority)
    approve_coordinated_plan(request, request.draft.preview["digest"])
    authority.steps[0].update(state="unknown", attempt_id="attempt-1")
    authority.state = "stopped"
    completed = execute_coordinated_plan(request, resume=True)
    assert completed["state"] == "completed"
    assert [body["index"] for operation, body in authority.calls if operation == "merge"] == [
        0,
        1,
        2,
    ]


def test_cancel_keeps_already_merged_steps() -> None:
    authority = _Authority()
    request = _request(authority)
    approve_coordinated_plan(request, request.draft.preview["digest"])
    authority.fail_index = 1
    execute_coordinated_plan(request)
    cancelled = cancel_coordinated_plan(request)
    assert [step["state"] for step in cancelled["steps"]] == ["merged", "cancelled", "cancelled"]
    assert cancelled["steps"][0]["merge_sha"] == "f" * 40


def test_policy_change_after_approval_stops_before_reserving_or_merging() -> None:
    authority = _Authority()
    request = _request(authority)
    approve_coordinated_plan(request, request.draft.preview["digest"])
    original_status = authority._status

    def status_with_old_policy() -> dict:
        return {**original_status(), "policy_version": "policy-v1"}

    authority._status = status_with_old_policy
    authority.policy = "policy-v2"
    with pytest.raises(ValueError, match="policy changed"):
        execute_coordinated_plan(request)
    assert not any(operation in {"acquire", "merge"} for operation, _ in authority.calls)


def test_source_observation_change_invalidates_approval() -> None:
    """上游事实变化后，即使来源仍合格也不能沿用旧批准。"""
    authority = _Authority()
    request = _request(authority)
    approve_coordinated_plan(request, request.draft.preview["digest"])
    current = deepcopy(request.draft.preview)
    current["members"][1]["source_fingerprint"] = "c" * 64
    canonical = {key: current[key] for key in ("members", "compatibility", "group_blockers")}
    current["digest"] = sha256(
        json.dumps(canonical, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode()
    ).hexdigest()
    changed = CoordinatedExecutionRequest(request.draft, lambda: current, authority)
    with pytest.raises(ValueError, match="source_fingerprint"):
        execute_coordinated_plan(changed)
    assert not any(operation in {"acquire", "merge"} for operation, _ in authority.calls)


def test_unproven_failed_attempt_cannot_be_retried() -> None:
    authority = _Authority()
    request = _request(authority)
    approve_coordinated_plan(request, request.draft.preview["digest"])
    authority.steps[0].update(state="failed", attempt_id="attempt-1")
    authority.state = "stopped"
    with pytest.raises(CoordinationAuthorityError, match="not proven unapplied"):
        execute_coordinated_plan(request, resume=True)
    assert not any(operation in {"acquire", "merge"} for operation, _ in authority.calls)


def test_external_merge_is_visible_without_claiming_ownership_and_survives_cancel() -> None:
    authority = _Authority()
    request = _request(authority)
    approve_coordinated_plan(request, request.draft.preview["digest"])
    authority.steps[1].update(
        state="external", merge_sha="e" * 40, target_branch="main", attribution="unverified"
    )
    authority.state = "stopped"
    stopped = execute_coordinated_plan(request, resume=True)
    assert stopped["steps"][1]["attribution"] == "unverified"
    assert stopped["steps"][1]["merge_sha"] == "e" * 40
    assert not any(operation in {"acquire", "merge"} for operation, _ in authority.calls)
    cancelled = cancel_coordinated_plan(request)
    assert cancelled["steps"][1]["state"] == "external"
    assert cancelled["steps"][1]["merge_sha"] == "e" * 40


def test_authority_preview_distinguishes_refusal_unknown_and_invalid_identity() -> None:
    """空端点、缺字段和身份不符均为未知；明确拒绝单独显示。"""
    preview = _preview()
    assert observe_preview_authority(preview, None)["state"] == "unknown"
    authority = _Authority()
    authority.revoke = True
    denied = observe_preview_authority(preview, authority)
    assert denied["state"] == "unmet"
    assert denied["members"][1]["checks"]["effective_permission"] == "unmet"
    assert [operation for operation, _ in authority.calls] == ["assess"]

    class IncompleteAuthority(_Authority):
        def request(self, operation: str, payload: dict) -> dict:
            response = super().request(operation, payload)
            response["members"][1]["evidence"].pop("effective_permission")
            return response

    missing = observe_preview_authority(preview, IncompleteAuthority())
    assert missing["state"] == "unknown"
    assert missing["members"][1]["checks"]["effective_permission"] == "unknown"
    incomplete = IncompleteAuthority()
    request = _request(incomplete)
    with pytest.raises(CoordinationAuthorityError, match="effective_permission"):
        approve_coordinated_plan(request, request.draft.preview["digest"])
    assert not any(operation == "approve" for operation, _ in incomplete.calls)

    class WrongIdentity(_Authority):
        def request(self, operation: str, payload: dict) -> dict:
            response = super().request(operation, payload)
            response["members"][0]["repository_node_id"] = "wrong"
            return response

    assert observe_preview_authority(preview, WrongIdentity())["state"] == "unknown"


def test_intent_precedes_single_recheck_and_post_intent_drift_blocks_merge() -> None:
    """意图先持久化，随后只复查一次；意图后漂移时不发起合并。"""
    authority = _Authority()
    preview = _preview()
    draft = CoordinatedMergeDraft(authority.plan_id, "draft", "", "", preview, ())
    refresh_calls: list[int] = []

    def refresh_after_intent() -> dict:
        refresh_calls.append(len(refresh_calls) + 1)
        observed = deepcopy(preview)
        if len(refresh_calls) == 2:
            observed["members"][0]["head"] = "9" * 40
        return observed

    request = CoordinatedExecutionRequest(draft, refresh_after_intent, authority)
    approve_coordinated_plan(request, preview["digest"])
    refresh_calls.clear()
    authority.calls.clear()
    with pytest.raises(ValueError, match="head"):
        execute_coordinated_plan(request)
    operations = [operation for operation, _ in authority.calls]
    assert operations[0] == "status"
    assert operations[-1] == "intent"
    assert "merge" not in operations
    assert len(refresh_calls) == 2

    clean_authority = _Authority()
    clean_request = _request(clean_authority)
    approve_coordinated_plan(clean_request, clean_request.draft.preview["digest"])
    clean_authority.calls.clear()
    clean_refreshes: list[int] = []

    def clean_refresh() -> dict:
        clean_refreshes.append(len(clean_refreshes) + 1)
        return deepcopy(clean_request.draft.preview)

    execute_coordinated_plan(
        CoordinatedExecutionRequest(clean_request.draft, clean_refresh, clean_authority)
    )
    clean_operations = [operation for operation, _ in clean_authority.calls]
    merge_positions = [
        position for position, operation in enumerate(clean_operations) if operation == "merge"
    ]
    assert len(merge_positions) == 3
    for merge_position in merge_positions:
        intent_position = max(
            position for position in range(merge_position) if clean_operations[position] == "intent"
        )
        assert clean_operations[intent_position + 1 : merge_position] == ["assess"]
    assert len(clean_refreshes) == 4
