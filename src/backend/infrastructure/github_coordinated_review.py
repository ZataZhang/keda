"""固定 GitHub GraphQL 查询核查 PR 当前审批、checks 和候选版本。"""

from __future__ import annotations

from backend.core.shared.interfaces.coordinated_merge_authority import CoordinationAuthorityError
from backend.infrastructure.github_coordinated_writer import (
    GITHUB_COORDINATED_REVIEW_QUERY,
    GitHubCoordinatedWriter,
    IGitHubCoordinatedTransport,
)


class GitHubReviewInspector:
    """只读核查当前 PR；不授予权限或证明写入排他。"""

    def __init__(self, transport: IGitHubCoordinatedTransport) -> None:
        """绑定服务端配置的 GitHub 凭据传输。"""
        self._transport = transport

    def _read(self, member: dict[str, object]) -> dict[str, bool | None]:
        GitHubCoordinatedWriter.repository_path(member)
        owner, name = member["repository"].split("/", 1)
        response = self._transport.send(
            "POST",
            "/graphql",
            {
                "query": GITHUB_COORDINATED_REVIEW_QUERY,
                "variables": {"owner": owner, "name": name, "number": member["pr"]},
            },
        )
        if (
            response.status != 200
            or not isinstance(response.body, dict)
            or response.body.get("errors")
        ):
            raise CoordinationAuthorityError("GitHub review status is unavailable.")
        outer = response.body.get("data")
        repository = outer.get("repository") if isinstance(outer, dict) else None
        pull = repository.get("pullRequest") if isinstance(repository, dict) else None
        if not isinstance(repository, dict) or not isinstance(pull, dict):
            raise CoordinationAuthorityError("GitHub review status is incomplete.")
        identity = (
            repository.get("id"),
            repository.get("nameWithOwner"),
            pull.get("number"),
            pull.get("headRefOid"),
            pull.get("baseRefOid"),
            pull.get("baseRefName"),
        )
        if (
            not all(
                isinstance(value, str) and value
                for value in (identity[0], identity[1], *identity[3:])
            )
            or type(identity[2]) is not int
        ):
            raise CoordinationAuthorityError("GitHub PR identity is incomplete.")
        identity_matches = (
            identity[0] == member["repository_node_id"]
            and identity[1].casefold() == member["repository"].casefold()
            and identity[2] == member["pr"]
            and identity[3] == member["head"]
            and identity[4] == member["base_head"]
            and identity[5] == member["base"]
        )
        if type(pull.get("isDraft")) is not bool or type(pull.get("merged")) is not bool:
            raise CoordinationAuthorityError("GitHub PR state is incomplete.")
        state, review = pull.get("state"), pull.get("reviewDecision")
        mergeable, merge_state = pull.get("mergeable"), pull.get("mergeStateStatus")
        if (
            state not in {"OPEN", "CLOSED", "MERGED"}
            or review not in {"APPROVED", "CHANGES_REQUESTED", "REVIEW_REQUIRED"}
            or mergeable not in {"MERGEABLE", "CONFLICTING"}
            or not isinstance(merge_state, str)
            or merge_state == "UNKNOWN"
            or "autoMergeRequest" not in pull
        ):
            raise CoordinationAuthorityError("GitHub PR eligibility is unknown.")
        auto_merge = pull["autoMergeRequest"]
        if auto_merge is not None and not isinstance(auto_merge, dict):
            raise CoordinationAuthorityError("GitHub auto-merge state is unknown.")
        rollup = pull.get("statusCheckRollup")
        commit = rollup.get("commit") if isinstance(rollup, dict) else None
        check_state = rollup.get("state") if isinstance(rollup, dict) else None
        if (
            not isinstance(commit, dict)
            or not isinstance(commit.get("oid"), str)
            or check_state not in {"ERROR", "EXPECTED", "FAILURE", "PENDING", "SUCCESS"}
        ):
            raise CoordinationAuthorityError("GitHub check rollup is unknown.")
        return {
            "identity_and_versions": identity_matches and commit["oid"] == member["head"],
            "open_and_ready": state == "OPEN"
            and pull["isDraft"] is False
            and pull["merged"] is False,
            "approved": review == "APPROVED",
            "mergeable": mergeable == "MERGEABLE" and merge_state == "CLEAN",
            "checks_success": check_state == "SUCCESS",
            "native_auto_merge_disabled": auto_merge is None,
        }

    def inspect(self, member: dict[str, object]) -> dict[str, object]:
        """重复读取并比较；缺字段、错误与漂移均不视作通过。"""
        try:
            first = self._read(member)
            second = self._read(member)
            if first != second:
                raise CoordinationAuthorityError("GitHub review status changed during inspection.")
            return {"state": "unmet" if False in first.values() else "verified", "checks": first}
        except (CoordinationAuthorityError, OSError, ValueError, TypeError, KeyError):
            return {"state": "unknown", "checks": {}}
