"""普通合并队列与协调计划共用的成员写入保留。"""

from __future__ import annotations

import re
from dataclasses import dataclass
from uuid import uuid4

from backend.core.shared.interfaces.coordinated_merge_authority import (
    CoordinationAuthorityError,
    ICoordinatedMergeAuthority,
)
from backend.core.shared.interfaces.agent_runner import IGitHubClient
from backend.core.shared.models.agent_runner import AppConfig, IssueSummary, PullRequestContext
from backend.core.shared.models.pull_request_url import parse_pull_request_number
from backend.core.use_cases.agent_runner_events import extract_pr_branch_from_comments
from backend.core.use_cases.issue_workspace import issue_workspace_identity

_LEASE = re.compile(r"[A-Za-z0-9_.:-]{1,256}\Z")


@dataclass(frozen=True)
class OrdinaryQueueLease:
    """服务端持久的普通队列独占保留；不依赖本机进程锁。"""

    repository: str
    repository_node_id: str
    issue: int
    pr: int
    owner: str
    lease: str
    generation: int


@dataclass(frozen=True)
class OrdinaryQueueMember:
    """已读取的普通队列成员身份，服务端按稳定仓库和 PR 争用。"""

    repository: str
    repository_node_id: str
    issue: int
    pr: int


def _matching_repository_node(metadata: object, repository: str) -> str | None:
    """从只读元数据核实仓库名称及目标仓库的稳定节点。"""
    if not isinstance(metadata, dict):
        return None
    observed_repository = metadata.get("repository")
    node = metadata.get("repository_node_id")
    if (
        not isinstance(observed_repository, str)
        or observed_repository.casefold() != repository.casefold()
        or not isinstance(node, str)
        or re.fullmatch(r"[A-Za-z0-9_+/=-]{1,256}", node) is None
        or metadata.get("base_repository_node_id") != node
    ):
        return None
    return node


def is_ordinary_queue_context_current(
    github_client: IGitHubClient, member: OrdinaryQueueMember, context: PullRequestContext | None
) -> bool:
    """只读复核 PR 地址和稳定仓库节点；未知或读取失败均阻止推进。"""
    if (
        context is None
        or parse_pull_request_number(context.pr_url) != member.pr
        or context.pr_url.casefold().rstrip("/")
        != f"https://github.com/{member.repository}/pull/{member.pr}".casefold()
    ):
        return False
    try:
        metadata = github_client.get_coordinated_merge_metadata(member.pr)
    except Exception:  # noqa: BLE001 - 无法确认仓库身份时停止此成员。
        return False
    return _matching_repository_node(metadata, member.repository) == member.repository_node_id


def resolve_ordinary_queue_member(
    config: AppConfig, issue: IssueSummary, repo_id: str | None, github_client: IGitHubClient
) -> OrdinaryQueueMember | None:
    """在任何写入前只读解析 PR；正式处理时再次核对其身份。"""
    identity = issue_workspace_identity(issue)
    if identity is None or not identity.repository_url.startswith("https://github.com/"):
        raise CoordinationAuthorityError("Queue member's GitHub repository identity is unknown.")
    repository = identity.repository_url.removeprefix("https://github.com/")
    registered = config.repositories.get(repo_id) if repo_id is not None else None
    if (
        registered is not None
        and registered.github_repo
        and registered.github_repo.casefold() != repository
    ):
        raise CoordinationAuthorityError("Queue member and registered repository do not match.")
    comments = github_client.list_issue_comments(issue.number)
    branch = extract_pr_branch_from_comments(comments)
    context = github_client.get_pull_request_context(branch) if branch is not None else None
    pr = parse_pull_request_number(context.pr_url) if context is not None else None
    if pr is None:
        return None
    if context.pr_url.casefold().rstrip("/") != f"{identity.repository_url}/pull/{pr}".casefold():
        raise CoordinationAuthorityError("Queue PR and repository do not match.")
    metadata = github_client.get_coordinated_merge_metadata(pr)
    node = _matching_repository_node(metadata, repository)
    if node is None:
        raise CoordinationAuthorityError("Queue repository node identity is unknown.")
    return OrdinaryQueueMember(repository, node, issue.number, pr)


def acquire_ordinary_queue_lease(
    authority: ICoordinatedMergeAuthority, member: OrdinaryQueueMember
) -> OrdinaryQueueLease | None:
    """在普通队列任何写入之前原子争取成员；其他服务范围不受影响。"""
    owner = uuid4().hex
    response = authority.request(
        "ordinary_acquire",
        {
            "repository": member.repository,
            "repository_node_id": member.repository_node_id,
            "issue": member.issue,
            "pr": member.pr,
            "owner_id": owner,
        },
    )
    if (
        response.get("repository") != member.repository
        or response.get("repository_node_id") != member.repository_node_id
        or response.get("issue") != member.issue
        or response.get("pr") != member.pr
    ):
        raise CoordinationAuthorityError("Queue reservation identity is unknown.")
    if response.get("state") == "unmanaged" and response.get("repository_managed") is False:
        return None
    if response.get("state") != "acquired":
        raise CoordinationAuthorityError("Queue member is reserved or its control is unknown.")
    lease, generation = response.get("lease"), response.get("generation")
    if (
        response.get("owner_id") != owner
        or response.get("durable_until_release") is not True
        or response.get("legacy_clients_fenced") is not True
        or not isinstance(lease, str)
        or _LEASE.fullmatch(lease) is None
        or type(generation) is not int
        or generation < 1
    ):
        raise CoordinationAuthorityError("Queue reservation cannot prove exclusive ownership.")
    return OrdinaryQueueLease(
        member.repository,
        member.repository_node_id,
        member.issue,
        member.pr,
        owner,
        lease,
        generation,
    )


def release_ordinary_queue_lease(
    authority: ICoordinatedMergeAuthority, lease: OrdinaryQueueLease
) -> None:
    """只释放本执行者的普通保留；回包不明时交由协调端对账。"""
    response = authority.request(
        "ordinary_release",
        {
            "repository": lease.repository,
            "repository_node_id": lease.repository_node_id,
            "issue": lease.issue,
            "pr": lease.pr,
            "owner_id": lease.owner,
            "lease": lease.lease,
            "generation": lease.generation,
        },
    )
    if (
        response.get("state") != "released"
        or response.get("owner_id") != lease.owner
        or response.get("repository_node_id") != lease.repository_node_id
        or response.get("pr") != lease.pr
        or response.get("generation") != lease.generation
    ):
        raise CoordinationAuthorityError("Queue reservation release is not confirmed.")
