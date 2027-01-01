"""只读复查协调草稿快照，并指出成员事实的变化。"""

from __future__ import annotations

from backend.core.use_cases.coordinated_merge_preview import (
    CoordinatedPlanInput,
    parse_coordinated_plan,
)

_IDENTITY_FIELDS = ("repo_id", "issue", "pr", "base")
_OBSERVED_FIELDS = (
    "repository",
    "repository_node_id",
    "head",
    "base_head",
    "checks",
    "mergeable_state",
    "forbidden_path_check",
    "cross_repository_source",
    "local_stack_source",
    "source_fingerprint",
    "authorization_sources",
    "prd_anchor",
    "prd_fingerprint",
    "remote_observation",
    "local_policy_digest",
)


def plan_from_preview(preview: dict[str, object]) -> CoordinatedPlanInput:
    """从已保存的预览恢复原有序输入，不从远端文本读取执行指令。"""
    members = preview.get("members")
    if not isinstance(members, list) or any(not isinstance(member, dict) for member in members):
        raise ValueError("Stored draft members are invalid.")
    try:
        inputs = [{key: member[key] for key in _IDENTITY_FIELDS} for member in members]
    except KeyError:
        raise ValueError("Stored draft member identity is incomplete.") from None
    return parse_coordinated_plan(
        {"members": inputs, "compatibility": preview.get("compatibility")}
    )


def compare_coordinated_previews(
    previous: dict[str, object], current: dict[str, object]
) -> dict[str, object]:
    """比较保存时与当前可见事实；未知值和新增阻塞都按变化报告。"""
    old_plan, new_plan = plan_from_preview(previous), plan_from_preview(current)
    if old_plan != new_plan:
        raise ValueError("Rechecked plan identity, ordering or compatibility changed.")
    old_members, new_members = previous["members"], current["members"]
    changes = []
    for old_member, new_member in zip(old_members, new_members, strict=True):
        changed_fields = [
            field for field in _OBSERVED_FIELDS if old_member.get(field) != new_member.get(field)
        ]
        previous_blockers = old_member.get("blockers", [])
        current_blockers = new_member.get("blockers", [])
        if not isinstance(previous_blockers, list) or not isinstance(current_blockers, list):
            raise ValueError("Preview blockers are invalid.")
        added = [blocker for blocker in current_blockers if blocker not in previous_blockers]
        cleared = [blocker for blocker in previous_blockers if blocker not in current_blockers]
        if changed_fields or added or cleared:
            changes.append(
                {
                    "repo_id": old_member["repo_id"],
                    "changed_fields": changed_fields,
                    "blockers_added": added,
                    "blockers_cleared": cleared,
                }
            )
    old_group, new_group = previous.get("group_blockers"), current.get("group_blockers")
    if not isinstance(old_group, list) or not isinstance(new_group, list):
        raise ValueError("Preview group blockers are invalid.")
    group_added = [blocker for blocker in new_group if blocker not in old_group]
    group_cleared = [blocker for blocker in old_group if blocker not in new_group]
    authority_changed = previous.get("authority_preflight") != current.get("authority_preflight")
    return {
        "tracked_fields_changed": bool(
            changes or group_added or group_cleared or authority_changed
        ),
        "observation_digest_changed": previous.get("digest") != current.get("digest"),
        "authority_preflight_changed": authority_changed,
        "members": changes,
        "group_blockers_added": group_added,
        "group_blockers_cleared": group_cleared,
        "current_digest": current.get("digest"),
        "scope": "Observed fields only; an authority report is not an audit, approval or reservation.",
    }
