"""协调计划成员的远端合入事实投影。"""

from __future__ import annotations

from backend.core.shared.models.cross_repo_candidate import is_immutable_commit_sha


def observed_pr_state(metadata: dict, expected_base: str) -> dict[str, str | None]:
    """投影托管端状态；不推断本计划对任何合入的归属。

    Args:
        metadata: 已核实仓库和 PR 身份的托管端快照。
        expected_base: 计划中的目标分支。

    Returns:
        已知的远端状态、目标分支及合入提交；不完整或矛盾时状态为未知。
    """
    observation: dict[str, str | None] = {
        "state": "unknown",
        "target_branch": None,
        "merge_sha": None,
        "attribution": "unverified",
    }
    branch = metadata.get("base_branch")
    if not isinstance(branch, str) or not branch or not branch.isprintable():
        return observation
    observation["target_branch"] = branch
    status, merged, merge_sha = (
        metadata.get("state"),
        metadata.get("merged"),
        metadata.get("merge_sha"),
    )
    if status == "open" and merged is False:
        observation["state"] = "open"
    elif status == "closed" and merged is False:
        observation["state"] = "closed_unmerged"
    elif status == "closed" and merged is True:
        if not isinstance(merge_sha, str) or not is_immutable_commit_sha(merge_sha):
            return observation
        observation["state"] = "merged" if branch == expected_base else "merged_other_target"
        observation["merge_sha"] = merge_sha
    return observation
