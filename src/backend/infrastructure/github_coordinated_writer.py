"""GitHub 条件 squash 合并及可归属提交的只读对账。"""

from __future__ import annotations

import json
import re
import urllib.error
import urllib.request
from dataclasses import dataclass
from typing import Protocol
from urllib.parse import parse_qsl, quote, urlsplit

from backend.core.shared.interfaces.coordinated_authority_ledger import (
    COORDINATED_IDENTIFIER,
    AuthorityIntent,
)
from backend.core.shared.interfaces.coordinated_merge_authority import (
    CoordinationAuthorityError,
    unique_coordination_json_object,
)
from backend.core.shared.models.cross_repo_candidate import is_immutable_commit_sha
from backend.infrastructure.coordinated_merge_authority import _NoRedirect
from backend.infrastructure.coordinated_merge_read_runner import _fixed_delivery_query

_REPOSITORY = re.compile(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+\Z")
_MAX_RESPONSE = 1024 * 1024
GITHUB_COORDINATED_REVIEW_QUERY = """query CoordinatedReview($owner:String!, $name:String!, $number:Int!) {
  repository(owner:$owner, name:$name) {
    id nameWithOwner
    pullRequest(number:$number) {
      number state isDraft merged reviewDecision mergeable mergeStateStatus
      headRefOid baseRefOid baseRefName autoMergeRequest { enabledAt }
      statusCheckRollup { state commit { oid } }
    }
  }
}"""


@dataclass(frozen=True)
class GitHubResponse:
    """托管端 HTTP 状态与已解析对象，不携带凭据。"""

    status: int
    body: dict[str, object] | list[object]


class IGitHubCoordinatedTransport(Protocol):
    """仅供协调服务使用的 GitHub JSON 传输。"""

    def send(self, method: str, path: str, body: dict[str, object] | None = None) -> GitHubResponse:
        """执行一次固定 API 请求，不重试。"""


class GitHubCoordinatedTransport:
    """固定连接 api.github.com，不使用代理、重定向或重试。"""

    def __init__(self, token: str) -> None:
        """从服务端装配的临时 GitHub App 凭据建立传输。"""
        if not token or any(ord(char) < 33 or ord(char) > 126 for char in token):
            raise ValueError("GitHub credential is unavailable.")
        self._token = token
        self._opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect())

    def send(self, method: str, path: str, body: dict[str, object] | None = None) -> GitHubResponse:
        """单次发送；网络或格式未知时不包含响应正文和凭据。"""
        variables = body.get("variables") if isinstance(body, dict) else None
        review_graphql = (
            method == "POST"
            and path == "/graphql"
            and isinstance(body, dict)
            and set(body) == {"query", "variables"}
            and body.get("query") == GITHUB_COORDINATED_REVIEW_QUERY
            and isinstance(variables, dict)
            and set(variables) == {"owner", "name", "number"}
            and isinstance(variables.get("owner"), str)
            and isinstance(variables.get("name"), str)
            and _REPOSITORY.fullmatch(f"{variables['owner']}/{variables['name']}") is not None
            and all(value not in {".", ".."} for value in (variables["owner"], variables["name"]))
            and type(variables.get("number")) is int
            and variables["number"] > 0
        )
        delivery_graphql = (
            method == "POST"
            and path == "/graphql"
            and _fixed_delivery_query(
                ["gh", "api", "graphql", "--hostname", "github.com", "--input", "-"],
                json.dumps(body),
            )
        )
        parsed = urlsplit(path)
        query_pairs = parse_qsl(parsed.query, keep_blank_values=True)
        query_fields = dict(query_pairs)
        pull_query = (
            re.fullmatch(r"/repos/[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+/pulls", parsed.path) is not None
            and len(query_pairs) == len(query_fields)
            and set(query_fields) == {"state", "head", "per_page"}
            and query_fields["state"] == "closed"
            and query_fields["per_page"] == "100"
            and re.fullmatch(r"[A-Za-z0-9_.-]+:[A-Za-z0-9_./%-]+", query_fields["head"]) is not None
            and all(token not in query_fields["head"] for token in ("..", "//", "@{"))
        )
        rest_path = (
            path.startswith("/repos/")
            and (not parsed.query or pull_query)
            and "#" not in path
            and all(segment not in {"", ".", ".."} for segment in parsed.path[1:].split("/"))
        )
        read = method == "GET" and rest_path and body is None
        write = (
            method == "PUT"
            and rest_path
            and re.fullmatch(
                r"/repos/[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+/pulls/[1-9][0-9]*/merge",
                path,
            )
            is not None
            and isinstance(body, dict)
            and set(body) == {"sha", "merge_method", "commit_message"}
            and _is_commit_sha(body.get("sha"))
            and body.get("merge_method") == "squash"
            and isinstance(body.get("commit_message"), str)
            and re.fullmatch(
                r"KC-Coordinated-Operation: [A-Za-z0-9_.:-]{1,256}", body["commit_message"]
            )
            is not None
        )
        if not review_graphql and not delivery_graphql and not read and not write:
            raise CoordinationAuthorityError("Invalid GitHub coordination request.")
        encoded = None if body is None else json.dumps(body, separators=(",", ":")).encode("utf-8")
        request = urllib.request.Request(
            "https://api.github.com" + path,
            data=encoded,
            method=method,
            headers={
                "Authorization": f"Bearer {self._token}",
                "Accept": "application/vnd.github+json",
                "Content-Type": "application/json",
                "X-GitHub-Api-Version": "2022-11-28",
            },
        )
        try:
            with self._opener.open(request, timeout=20) as response:
                status = response.status
                raw = response.read(_MAX_RESPONSE + 1)
        except urllib.error.HTTPError as exc:
            status = exc.code
            exc.close()
            return GitHubResponse(status, {})
        except (OSError, TimeoutError, ValueError):
            raise CoordinationAuthorityError("GitHub result is unavailable.") from None
        try:
            if len(raw) > _MAX_RESPONSE:
                raise ValueError("Response exceeds limit.")
            parsed = json.loads(
                raw.decode("utf-8"), object_pairs_hook=unique_coordination_json_object
            )
            if not isinstance(parsed, (dict, list)):
                raise ValueError("Response is not an object or array.")
        except (ValueError, UnicodeError):
            raise CoordinationAuthorityError("GitHub result is unavailable.") from None
        return GitHubResponse(status, parsed)


def _is_commit_sha(value: object) -> bool:
    return isinstance(value, str) and is_immutable_commit_sha(value)


class GitHubCoordinatedWriter:
    """须由服务资格检查和持久 fencing 保护的 GitHub 写入器。"""

    def __init__(self, transport: IGitHubCoordinatedTransport, writer_actor_id: int) -> None:
        """绑定服务端登记的 GitHub App bot 稳定用户编号。"""
        if type(writer_actor_id) is not int or writer_actor_id < 1:
            raise ValueError("GitHub App writer identity is required.")
        self._transport = transport
        self._writer_actor_id = writer_actor_id

    @staticmethod
    def repository_path(member: dict[str, object]) -> str:
        """验证计划成员的托管身份并生成固定仓库 API 路径。"""
        repository, node, pr, head, base = (
            member.get("repository"),
            member.get("repository_node_id"),
            member.get("pr"),
            member.get("head"),
            member.get("base_head"),
        )
        if (
            not isinstance(repository, str)
            or _REPOSITORY.fullmatch(repository) is None
            or any(segment in {".", ".."} for segment in repository.split("/"))
            or not isinstance(node, str)
            or not node
            or type(pr) is not int
            or pr < 1
            or not _is_commit_sha(head)
            or not _is_commit_sha(base)
            or not isinstance(member.get("base"), str)
            or not member["base"]
        ):
            raise CoordinationAuthorityError("GitHub member identity is incomplete.")
        return f"/repos/{repository}"

    def _pull(self, member: dict[str, object]) -> dict[str, object]:
        path = self.repository_path(member)
        repository = self._transport.send("GET", path)
        pull = self._transport.send("GET", f"{path}/pulls/{member['pr']}")
        if not isinstance(repository.body, dict) or not isinstance(pull.body, dict):
            raise CoordinationAuthorityError("GitHub repository or PR identity is unknown.")
        base = pull.body.get("base")
        if (
            repository.status != 200
            or pull.status != 200
            or not isinstance(repository.body.get("full_name"), str)
            or repository.body["full_name"].casefold() != member["repository"].casefold()
            or repository.body.get("node_id") != member["repository_node_id"]
            or pull.body.get("number") != member["pr"]
            or not isinstance(base, dict)
            or not isinstance(base.get("repo"), dict)
            or base["repo"].get("node_id") != member["repository_node_id"]
        ):
            raise CoordinationAuthorityError("GitHub repository or PR identity is unknown.")
        return pull.body

    @staticmethod
    def _open_at_approved_versions(pull: dict[str, object], member: dict[str, object]) -> bool:
        head, base = pull.get("head"), pull.get("base")
        return (
            pull.get("state") == "open"
            and pull.get("merged") is False
            and pull.get("draft") is False
            and pull.get("mergeable") is True
            and pull.get("mergeable_state") == "clean"
            and "auto_merge" in pull
            and pull["auto_merge"] is None
            and isinstance(head, dict)
            and head.get("sha") == member["head"]
            and isinstance(base, dict)
            and base.get("sha") == member["base_head"]
            and base.get("ref") == member["base"]
        )

    def merge(self, member: dict[str, object], intent: AuthorityIntent) -> dict[str, object]:
        """复核版本后发起一次携带 expected head 的 GitHub squash 合并。"""
        if (
            intent.expected_head != member.get("head")
            or intent.expected_base != member.get("base_head")
            or COORDINATED_IDENTIFIER.fullmatch(intent.attempt_id) is None
        ):
            return {"state": "unknown"}
        try:
            if not self._open_at_approved_versions(self._pull(member), member):
                return {"state": "unknown"}
            response = self._transport.send(
                "PUT",
                f"{self.repository_path(member)}/pulls/{member['pr']}/merge",
                {
                    "sha": intent.expected_head,
                    "merge_method": "squash",
                    "commit_message": f"KC-Coordinated-Operation: {intent.attempt_id}",
                },
            )
            if (
                response.status == 200
                and isinstance(response.body, dict)
                and response.body.get("merged") is True
                and _is_commit_sha(response.body.get("sha"))
            ):
                return {"state": "accepted"}
            if response.status in {405, 409, 422} and self._open_at_approved_versions(
                self._pull(member), member
            ):
                return {
                    "state": "failed",
                    "confirmed_not_applied": True,
                    "not_in_flight": True,
                    "observed_merged": False,
                    "observed_head": member["head"],
                    "target_branch": member["base"],
                }
        except (CoordinationAuthorityError, OSError, TimeoutError, ValueError):
            pass
        return {"state": "unknown"}

    def observe(self, member: dict[str, object], attempt_id: str) -> dict[str, object]:
        """只有操作标记、合并者、候选和目标基线一致才归因于服务。"""
        if COORDINATED_IDENTIFIER.fullmatch(attempt_id) is None:
            return {"state": "unknown"}
        try:
            pull = self._pull(member)
            if pull.get("state") != "closed" or pull.get("merged") is not True:
                return {"state": "unknown"}
            sha = pull.get("merge_commit_sha")
            base, head, merged_by = pull.get("base"), pull.get("head"), pull.get("merged_by")
            if (
                not _is_commit_sha(sha)
                or not isinstance(base, dict)
                or not isinstance(base.get("ref"), str)
                or not base["ref"]
            ):
                return {"state": "unknown"}
            external = {
                "state": "external",
                "attempt_id": attempt_id,
                "merge_sha": sha,
                "target_branch": base["ref"],
                "attribution": "unverified",
            }
            if (
                base["ref"] != member["base"]
                or not isinstance(head, dict)
                or head.get("sha") != member["head"]
                or not isinstance(merged_by, dict)
                or merged_by.get("id") != self._writer_actor_id
            ):
                return external
            response = self._transport.send(
                "GET", f"{self.repository_path(member)}/git/commits/{sha}"
            )
            commit = response.body
            if not isinstance(commit, dict):
                return {"state": "unknown"}
            message, parents = commit.get("message"), commit.get("parents")
            marker = f"KC-Coordinated-Operation: {attempt_id}"
            if (
                response.status != 200
                or commit.get("sha") != sha
                or not isinstance(message, str)
                or not isinstance(parents, list)
                or any(
                    not isinstance(parent, dict) or not _is_commit_sha(parent.get("sha"))
                    for parent in parents
                )
            ):
                return {"state": "unknown"}
            if (
                message.splitlines().count(marker) != 1
                or len(parents) != 1
                or parents[0].get("sha") != member["base_head"]
            ):
                return external
            ref_path = f"{self.repository_path(member)}/git/ref/heads/{quote(base['ref'], safe='')}"
            observed_ref = self._transport.send("GET", ref_path)
            if not isinstance(observed_ref.body, dict):
                return {"state": "unknown"}
            ref_object = observed_ref.body.get("object")
            if (
                observed_ref.status != 200
                or observed_ref.body.get("ref") != f"refs/heads/{base['ref']}"
                or not isinstance(ref_object, dict)
                or ref_object.get("type") != "commit"
                or not _is_commit_sha(ref_object.get("sha"))
            ):
                return {"state": "unknown"}
            target_sha = ref_object["sha"]
            if target_sha != sha:
                comparison = self._transport.send(
                    "GET", f"{self.repository_path(member)}/compare/{sha}...{target_sha}"
                )
                if not isinstance(comparison.body, dict):
                    return {"state": "unknown"}
                merge_base = comparison.body.get("merge_base_commit")
                if (
                    comparison.status != 200
                    or comparison.body.get("status") != "ahead"
                    or not isinstance(merge_base, dict)
                    or merge_base.get("sha") != sha
                ):
                    return {"state": "unknown"}
            if self._transport.send("GET", ref_path) != observed_ref:
                return {"state": "unknown"}
            return {
                "state": "merged",
                "attempt_id": attempt_id,
                "merge_sha": sha,
                "target_branch": base["ref"],
                "merged_head": member["head"],
                "attribution": "coordinator",
            }
        except (CoordinationAuthorityError, OSError, TimeoutError, ValueError, KeyError):
            return {"state": "unknown"}
