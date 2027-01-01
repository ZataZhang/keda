"""协调服务使用自身凭据和私有登记读取依赖，不调用 gh 或仓库命令。"""

from __future__ import annotations

import json
import os
import re
import tomllib
from pathlib import Path

from backend.core.shared.models.agent_runner import CommandResult, IssueSummary
from backend.infrastructure.config.coordinated_authority_server import read_private_authority_file
from backend.infrastructure.config.registry_editor import TomlRegistryEditor
from backend.infrastructure.coordinated_merge_read_runner import _fixed_delivery_query
from backend.infrastructure.github_coordinated_facts import _parse_coordinated_issue
from backend.infrastructure.github_coordinated_merge import (
    get_coordinated_merge_metadata,
    get_unique_coordinated_merged_pr,
)
from backend.infrastructure.github_coordinated_writer import IGitHubCoordinatedTransport
from backend.infrastructure.github_delivery import GitHubDeliveryReader, _delivery_pin_path


class GitHubCoordinatedDependencyReader(GitHubDeliveryReader):
    """固定仓库的只读托管和登记适配，不接受客户端凭据或来源声明。"""

    def __init__(
        self, repository_path: Path, repository: str, transport: IGitHubCoordinatedTransport
    ):
        """绑定服务端登记路径和现有服务凭据。"""
        self.repo_path = repository_path
        self._repository = repository
        self._transport = transport

    def _get_owner_repo(self) -> str:
        return self._repository

    def _read(self, path: str):
        response = self._transport.send("GET", path)
        if response.status != 200:
            raise ValueError("GitHub dependency read is unavailable.")
        return response.body

    def get_issue(self, number: int) -> IssueSummary:
        """读取并验证同仓 Issue 的完整身份和状态。"""
        if type(number) is not int or number < 1:
            raise ValueError("Invalid dependency Issue.")
        issue = self._read(f"/repos/{self._repository}/issues/{number}")
        issue_summary = _parse_coordinated_issue(issue, self._repository, number)
        if issue_summary is None:
            raise ValueError("Dependency Issue identity is unavailable.")
        return issue_summary

    def _run_with_retry(self, command, **_kwargs):
        """仅将现有元数据读取器生成的固定 GET 翻译为服务传输。"""
        argv = list(command)
        if len(argv) < 5 or argv[:4] != ["gh", "api", "-X", "GET"]:
            raise ValueError("Only fixed dependency reads are supported.")
        endpoint = argv[4]
        prefix = f"repos/{self._repository}"
        if not isinstance(endpoint, str) or not (
            endpoint == prefix or endpoint.startswith(prefix + "/")
        ):
            raise ValueError("Dependency read is outside the registered repository.")
        if argv[5:] == ["-F", "per_page=100"]:
            endpoint += ("&" if "?" in endpoint else "?") + "per_page=100"
        elif argv[5:]:
            raise ValueError("Unsupported dependency read arguments.")
        body = self._read("/" + endpoint)
        return CommandResult(tuple(argv), 0, json.dumps(body), "")

    def get_coordinated_merge_metadata(self, pr_number: int) -> dict:
        """复用协调预览的 PR 元数据转换。"""
        return get_coordinated_merge_metadata(self, pr_number)

    def get_unique_coordinated_merged_pr(self, branch: str) -> str | None:
        """复用完整且唯一的同仓合入 PR 查询。"""
        return get_unique_coordinated_merged_pr(self, branch)

    def find_open_pr_by_head(self, branch: str) -> None:
        """正式来源必须已合入，开放 PR 不足以证明。"""
        return None

    def find_merged_pr_by_head(self, branch: str, *, require_success: bool = False) -> str | None:
        """仅返回经唯一性检查的已合入 PR。"""
        return self.get_unique_coordinated_merged_pr(branch)

    def delivery_sources(self) -> list[dict]:
        """从服务所有者私有登记重读授权来源，不读取仓库提供的策略。"""
        registry = Path(os.environ.get("KEDACODE_CONFIG", ""))
        original_registry = read_private_authority_file(registry)
        policy = registry.with_name("delivery-sources.toml")
        encoded_policy = read_private_authority_file(policy)
        entries = {
            entry.repo_id: Path(entry.path).expanduser().resolve()
            for entry in TomlRegistryEditor(registry).list_repositories()
            if entry.enabled and entry.path_exists
        }
        if original_registry != read_private_authority_file(registry):
            raise ValueError("Authority registry changed during read.")
        sources = tomllib.loads(encoded_policy.decode("utf-8"))["sources"]
        if not isinstance(sources, list):
            raise ValueError("Delivery sources are unavailable.")
        return [
            source
            for source in sources
            if entries.get(source["consumer"]) == self.repo_path.resolve()
            and source["repo_id"] in entries
        ]

    def read_delivery_tag_pin(self, node_id: str, tag: str) -> str | None:
        """只读取服务所有者的既有标签绑定，不创建绑定。"""
        try:
            registry = Path(os.environ.get("KEDACODE_CONFIG", ""))
            read_private_authority_file(registry)
            path = _delivery_pin_path(node_id, tag)
            if path.parent.is_symlink():
                return None
            pin = read_private_authority_file(path).decode("utf-8")
            return pin if re.fullmatch(r"[0-9a-f]{40}", pin) else None
        except (OSError, UnicodeError, ValueError):
            return None

    def _delivery_query(self, query: str, variables: dict) -> dict:
        envelope = {"query": query, "variables": variables}
        argv = ["gh", "api", "graphql", "--hostname", "github.com", "--input", "-"]
        if not _fixed_delivery_query(argv, json.dumps(envelope)):
            raise ValueError("Unsupported delivery query.")
        response = self._transport.send("POST", "/graphql", envelope)
        if (
            response.status != 200
            or not isinstance(response.body, dict)
            or response.body.get("errors")
        ):
            raise ValueError("Delivery snapshot is unavailable.")
        return response.body["data"]["node"]
