"""本仓 Stack 正式来源的只读身份、目标及 Git 祖先核对。"""

from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path

from backend.core.shared.interfaces.agent_runner import (
    WORKFLOW_CHILD_ENV_PROFILE,
    IGitHubClient,
    IProcessRunner,
)
from backend.core.use_cases.issue_workspace import issue_branch_candidates, issue_workspace_identity

_SHA = re.compile(r"[0-9a-f]{40}\Z")
_VERSION_FIELDS = (
    "repository",
    "repository_node_id",
    "base_repository_node_id",
    "base_branch",
    "base_sha",
    "head_sha",
    "head_repository_node_id",
    "state",
    "merged",
    "merge_sha",
)


@dataclass(frozen=True)
class LocalStackObservationRequest:
    """已有登记身份、候选版本和上游 Issue。"""

    client: IGitHubClient
    process_runner: IProcessRunner
    repository_path: Path
    repository: str
    repository_node_id: str
    upstream_issue: int
    downstream_pr: int
    target_branch: str
    candidate_head: str
    target_head: str


def _merged_urls(request: LocalStackObservationRequest) -> tuple[str, ...]:
    issue = request.client.get_issue(request.upstream_issue)
    identity = issue_workspace_identity(issue)
    if (
        issue.number != request.upstream_issue
        or identity is None
        or identity.repository_url.casefold()
        != f"https://github.com/{request.repository}".casefold()
    ):
        raise ValueError("Local stack upstream identity is unknown.")
    urls = {
        url.rstrip("/")
        for branch in issue_branch_candidates(issue)
        if (url := request.client.get_unique_coordinated_merged_pr(branch))
    }
    return tuple(sorted(urls))


def observe_local_stack_source(request: LocalStackObservationRequest) -> tuple[str, str | None]:
    """返回 verified、unmet 或 unknown；不得 fetch 或改变远端。"""
    try:
        urls = _merged_urls(request)
        if not urls:
            return "unmet", None
        if len(urls) != 1:
            return "unknown", None
        match = re.fullmatch(
            rf"https://github\.com/{re.escape(request.repository)}/pull/([1-9][0-9]*)",
            urls[0],
            flags=re.IGNORECASE,
        )
        if match is None:
            return "unknown", None
        upstream_pr = int(match.group(1))
        upstream = request.client.get_coordinated_merge_metadata(upstream_pr)
        downstream = request.client.get_coordinated_merge_metadata(request.downstream_pr)
        for metadata in (upstream, downstream):
            if (
                not isinstance(metadata, dict)
                or str(metadata.get("repository", "")).casefold() != request.repository.casefold()
                or metadata.get("repository_node_id") != request.repository_node_id
                or metadata.get("base_repository_node_id") != request.repository_node_id
            ):
                return "unknown", None
        if upstream.get("merged") is not True or upstream.get("state") != "closed":
            return "unknown", None
        if upstream.get("head_repository_node_id") != request.repository_node_id:
            return "unknown", None
        upstream_target = upstream.get("base_branch")
        if not isinstance(upstream_target, str) or not upstream_target:
            return "unknown", None
        if upstream_target != request.target_branch:
            return "unmet", None
        merge_sha = upstream.get("merge_sha")
        if (
            not isinstance(merge_sha, str)
            or _SHA.fullmatch(merge_sha) is None
            or set(merge_sha) == {"0"}
            or downstream.get("base_branch") != request.target_branch
            or downstream.get("head_sha") != request.candidate_head
            or downstream.get("base_sha") != request.target_head
        ):
            return "unknown", None
        for target in (request.target_head, request.candidate_head):
            result = request.process_runner.run(
                [
                    "git",
                    "--no-lazy-fetch",
                    "--no-replace-objects",
                    "merge-base",
                    "--is-ancestor",
                    merge_sha,
                    target,
                ],
                cwd=request.repository_path,
                check=False,
                capture_output=True,
                timeout=20,
                env_profile=WORKFLOW_CHILD_ENV_PROFILE,
                env_overrides={
                    "GIT_OPTIONAL_LOCKS": "0",
                    "GIT_CONFIG_NOSYSTEM": "1",
                    "GIT_CONFIG_GLOBAL": os.devnull,
                },
            )
            if result.return_code != 0:
                return ("unmet" if result.return_code == 1 else "unknown"), None
        upstream_after = request.client.get_coordinated_merge_metadata(upstream_pr)
        downstream_after = request.client.get_coordinated_merge_metadata(request.downstream_pr)
        if (
            _merged_urls(request) != urls
            or any(upstream.get(key) != upstream_after.get(key) for key in _VERSION_FIELDS)
            or any(downstream.get(key) != downstream_after.get(key) for key in _VERSION_FIELDS)
        ):
            return "unknown", None
        facts = [
            request.upstream_issue,
            urls[0],
            [upstream.get(key) for key in _VERSION_FIELDS],
            [downstream.get(key) for key in _VERSION_FIELDS],
        ]
        return "verified", sha256(
            json.dumps(facts, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        ).hexdigest()
    except Exception:  # noqa: BLE001 - 信息不完整或读取失败时不推断合入。
        return "unknown", None
