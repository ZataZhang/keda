"""GitHub 协调合并的只读元数据适配。"""

from __future__ import annotations

from typing import TYPE_CHECKING
from urllib.parse import urlencode
import re

from backend.infrastructure.github_pr_ops import _request_rest_json

if TYPE_CHECKING:
    from backend.infrastructure.github_pr_ops import _ClientProtocol


def get_unique_coordinated_merged_pr(client: _ClientProtocol, branch: str) -> str | None:
    """只在完整且唯一的同仓来源分支查询中返回已合入 PR。"""
    owner_repo = client._get_owner_repo()
    owner = owner_repo.split("/", 1)[0]
    query = urlencode({"state": "closed", "head": f"{owner}:{branch}"})
    entries = _request_rest_json(client, f"repos/{owner_repo}/pulls?{query}", per_page=True)
    if not isinstance(entries, list) or len(entries) >= 100:
        raise RuntimeError("Merged PR lookup is incomplete.")
    matches = []
    for entry in entries:
        if not isinstance(entry, dict) or "merged_at" not in entry:
            raise RuntimeError("Merged PR lookup is malformed.")
        if entry["merged_at"] is None:
            continue
        head = entry.get("head")
        url = entry.get("html_url")
        if (
            not isinstance(entry["merged_at"], str)
            or not entry["merged_at"]
            or not isinstance(head, dict)
            or head.get("ref") != branch
            or not isinstance(url, str)
            or re.fullmatch(
                rf"https://github\.com/{re.escape(owner_repo)}/pull/[1-9][0-9]*",
                url.rstrip("/"),
                flags=re.IGNORECASE,
            )
            is None
        ):
            raise RuntimeError("Merged PR identity is unknown.")
        matches.append(url.rstrip("/"))
    if len(matches) > 1:
        raise RuntimeError("More than one merged PR matches the source branch.")
    return matches[0] if matches else None


def get_coordinated_merge_metadata(client: _ClientProtocol, pr_number: int) -> dict:
    """只读查询仓库权限、PR 目标及 GitHub 合并状态。

    Args:
        client: 已绑定目标仓库的 GitHub 客户端。
        pr_number: 要核对的 PR 编号。

    Returns:
        仓库身份、目标版本及托管合并状态。

    Raises:
        RuntimeError: 返回的仓库或 PR 身份不完整或与目标不符。
    """
    owner_repo = client._get_owner_repo()
    repository = _request_rest_json(client, f"repos/{owner_repo}")
    if (
        not isinstance(repository, dict)
        or not isinstance(repository.get("full_name"), str)
        or repository["full_name"].casefold() != owner_repo.casefold()
        or not isinstance(repository.get("node_id"), str)
        or not repository["node_id"]
    ):
        raise RuntimeError("GitHub returned an unexpected repository identity.")
    pull_request = _request_rest_json(client, f"repos/{owner_repo}/pulls/{pr_number}")
    if not isinstance(pull_request, dict):
        raise RuntimeError("GitHub returned incomplete coordinated merge metadata.")
    base = pull_request.get("base")
    head = pull_request.get("head")
    if (
        pull_request.get("number") != pr_number
        or not isinstance(base, dict)
        or not isinstance(head, dict)
        or not isinstance(base.get("repo"), dict)
    ):
        raise RuntimeError("GitHub returned an invalid coordinated merge PR identity.")
    return {
        "repository": repository.get("full_name"),
        "repository_node_id": repository.get("node_id"),
        "permissions": repository.get("permissions"),
        "allow_squash_merge": repository.get("allow_squash_merge"),
        "base_repository_node_id": base["repo"].get("node_id"),
        "base_branch": base.get("ref"),
        "base_sha": base.get("sha"),
        "head_sha": head.get("sha"),
        "head_repository_node_id": head.get("repo", {}).get("node_id")
        if isinstance(head.get("repo"), dict)
        else None,
        "state": pull_request.get("state"),
        "merged": pull_request.get("merged"),
        "merge_sha": pull_request.get("merge_commit_sha"),
        "mergeable": pull_request.get("mergeable"),
        "mergeable_state": pull_request.get("mergeable_state"),
        "draft": pull_request.get("draft"),
        "auto_merge_present": "auto_merge" in pull_request,
        "auto_merge": pull_request.get("auto_merge"),
        "changed_files": pull_request.get("changed_files"),
    }


def get_coordinated_merge_changed_paths(
    client: _ClientProtocol, pr_number: int, expected_count: int
) -> list[str]:
    """按 PR 文件计数核对分页，保留重命名前后的路径。

    Args:
        client: 绑定目标仓库的只读客户端。
        pr_number: 仓库内 PR 编号。
        expected_count: PR 元数据中的文件数量。

    Returns:
        经结构与完整性检查的仓库相对路径。

    Raises:
        RuntimeError: 响应无法证明完整，或已达到托管端上限。
    """
    if type(expected_count) is not int or not 0 <= expected_count < 3000:
        raise RuntimeError("PR changed-file count is unknown or exceeds the safe limit.")
    pages = _request_rest_json(
        client, f"repos/{client._get_owner_repo()}/pulls/{pr_number}/files", paginate=True
    )
    if (
        not isinstance(pages, list)
        or not pages
        or any(not isinstance(page, list) for page in pages)
    ):
        raise RuntimeError("PR file pagination is incomplete.")
    entries = [entry for page in pages for entry in page]
    if len(entries) != expected_count or any(not isinstance(entry, dict) for entry in entries):
        raise RuntimeError("PR file count does not match the complete response.")
    filenames = []
    paths = []
    for entry in entries:
        filename = entry.get("filename")
        previous = entry.get("previous_filename")
        if entry.get("status") not in {
            "added",
            "removed",
            "modified",
            "renamed",
            "copied",
            "changed",
            "unchanged",
        }:
            raise RuntimeError("PR file status is unknown.")
        if entry.get("status") == "renamed" and not previous:
            raise RuntimeError("Renamed PR file is missing its previous path.")
        for path in (filename,) if previous is None else (filename, previous):
            if (
                not isinstance(path, str)
                or not path
                or path.startswith("/")
                or "\\" in path
                or any(part in {"", ".", ".."} for part in path.split("/"))
                or any(ord(character) < 32 or ord(character) == 127 for character in path)
            ):
                raise RuntimeError("PR file path is invalid.")
            paths.append(path)
        filenames.append(filename)
    if len(set(filenames)) != len(filenames):
        raise RuntimeError("PR file pagination contains duplicate paths.")
    return paths
