"""远端 PR 状态投影不能冒认合入归属。"""

import pytest

from backend.core.use_cases.coordinated_merge_remote import observed_pr_state


@pytest.mark.parametrize(
    ("status", "merged", "sha", "target", "expected"),
    [
        ("open", False, "f" * 40, "main", "open"),
        ("closed", False, None, "main", "closed_unmerged"),
        ("closed", True, "a" * 40, "main", "merged"),
        ("closed", True, "a" * 40, "other", "merged_other_target"),
        ("open", True, "a" * 40, "main", "unknown"),
        ("closed", True, None, "main", "unknown"),
        ("closed", True, "0" * 40, "main", "unknown"),
        ("closed", True, "a" * 40, "main\x1b[31m", "unknown"),
    ],
)
def test_remote_observation_requires_consistent_status_target_and_sha(
    status: str, merged: bool, sha: str | None, target: str, expected: str
) -> None:
    """托管端不一致、缺少提交或目标异常时不推断成功。"""
    observation = observed_pr_state(
        {"state": status, "merged": merged, "merge_sha": sha, "base_branch": target}, "main"
    )
    assert observation["state"] == expected
    assert observation["attribution"] == "unverified"
    assert observation["merge_sha"] == (sha if expected.startswith("merged") else None)
