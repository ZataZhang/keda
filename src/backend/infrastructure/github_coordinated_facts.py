"""协调服务凭自身 GitHub 凭据读取 Issue 和权限反证。"""

from __future__ import annotations

from backend.core.shared.interfaces.coordinated_merge_authority import CoordinationAuthorityError
from backend.core.shared.interfaces.coordinated_authority_host import CoordinatedIssueObservation
from backend.core.shared.models.agent_runner import IssueSummary
from backend.infrastructure.github_coordinated_writer import (
    GitHubCoordinatedWriter,
    IGitHubCoordinatedTransport,
)


def _parse_coordinated_issue(issue: object, repository: str, number: int) -> IssueSummary | None:
    """校验服务托管端 Issue 身份和状态，拒绝缺字段或 PR 冒充。"""
    expected_url = f"https://github.com/{repository}/issues/{number}"
    if (
        not isinstance(issue, dict)
        or issue.get("number") != number
        or not isinstance(issue.get("html_url"), str)
        or issue["html_url"].casefold().rstrip("/") != expected_url.casefold()
        or not isinstance(issue.get("title"), str)
        or not isinstance(issue.get("body"), str)
        or issue.get("state") not in {"open", "closed"}
        or "pull_request" in issue
        or not isinstance(issue.get("labels"), list)
        or any(
            not isinstance(label, dict) or not isinstance(label.get("name"), str)
            for label in issue["labels"]
        )
    ):
        return None
    return IssueSummary(
        number=number,
        title=issue["title"],
        url=issue["html_url"],
        body=issue["body"],
        labels=tuple(sorted(label["name"] for label in issue["labels"])),
        state=issue["state"].upper(),
    )


class GitHubCoordinatedFacts:
    """仅接受当前服务凭据取得的、身份完整的 GitHub 事实。"""

    def __init__(self, transport: IGitHubCoordinatedTransport, writer_actor_id: int) -> None:
        """绑定与写入端相同的 GitHub 传输。"""
        self._transport = transport
        self._writer_actor_id = writer_actor_id

    def read_issue(self, member: dict[str, object]) -> CoordinatedIssueObservation | None:
        """读取并校验指定仓库的 Issue；缺失字段或身份变化时返回未知。"""
        try:
            path = GitHubCoordinatedWriter.repository_path(member)
            number = member.get("issue")
            if type(number) is not int or number < 1:
                return None
            repository = self._transport.send("GET", path)
            response = self._transport.send("GET", f"{path}/issues/{number}")
            if (
                repository.status != 200
                or not isinstance(repository.body, dict)
                or repository.body.get("node_id") != member["repository_node_id"]
                or not isinstance(repository.body.get("full_name"), str)
                or repository.body["full_name"].casefold() != member["repository"].casefold()
                or response.status != 200
                or not isinstance(response.body, dict)
            ):
                return None
            issue = response.body
            issue_summary = _parse_coordinated_issue(issue, member["repository"], number)
            if (
                issue_summary is None
                or type(issue.get("comments")) is not int
                or not 0 <= issue["comments"] < 30
            ):
                return None
            comments = self._transport.send("GET", f"{path}/issues/{number}/comments")
            pull = self._transport.send("GET", f"{path}/pulls/{member['pr']}")
            if (
                comments.status != 200
                or not isinstance(comments.body, list)
                or len(comments.body) != issue["comments"]
                or pull.status != 200
                or not isinstance(pull.body, dict)
                or pull.body.get("number") != member["pr"]
            ):
                return None
            comment_bodies = []
            for comment in comments.body:
                if not isinstance(comment, dict) or not isinstance(comment.get("body"), str):
                    return None
                author = comment.get("user")
                if not isinstance(author, dict) or type(author.get("id")) is not int:
                    return None
                comment_bodies.append((author["id"] == self._writer_actor_id, comment["body"]))
            head, base = pull.body.get("head"), pull.body.get("base")
            if (
                not isinstance(head, dict)
                or not isinstance(head.get("ref"), str)
                or not isinstance(pull.body.get("body"), str)
                or head.get("sha") != member["head"]
                or not isinstance(base, dict)
                or base.get("sha") != member["base_head"]
                or base.get("ref") != member["base"]
                or not isinstance(base.get("repo"), dict)
                or base["repo"].get("node_id") != member["repository_node_id"]
            ):
                return None
            return CoordinatedIssueObservation(
                issue=issue_summary,
                pr_branch=head["ref"],
                pr_body=pull.body["body"],
                comments=tuple(comment_bodies),
            )
        except (CoordinationAuthorityError, OSError, ValueError, TypeError, KeyError):
            return None

    def effective_permission(self, member: dict[str, object]) -> bool | None:
        """只将明确缺少仓库写角色作为反证，不能据此推断令牌权限。"""
        try:
            path = GitHubCoordinatedWriter.repository_path(member)
            observations = [self._transport.send("GET", path) for _ in range(2)]
            if any(
                response.status != 200 or not isinstance(response.body, dict)
                for response in observations
            ):
                return None
            first, second = (response.body for response in observations)
            if first != second or first.get("node_id") != member["repository_node_id"]:
                return None
            slug = first.get("full_name")
            permissions = first.get("permissions")
            if not isinstance(slug, str) or slug.casefold() != member["repository"].casefold():
                return None
            if isinstance(permissions, dict) and permissions.get("push") is False:
                return False
        except (CoordinationAuthorityError, OSError, ValueError, TypeError, KeyError):
            return None
        return None
