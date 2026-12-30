"""读取全局授权表及 GitHub 交付快照，命令行及异常均不携带受限目标。"""

import json
import tomllib
from pathlib import Path

from backend.infrastructure.config.registry_editor import TomlRegistryEditor
from backend.infrastructure.config.settings_sources import resolve_registry_config_toml_path

_QUERY = """
query Delivery($id:ID!, $number:Int!) {
 node(id:$id) { ... on Repository {
 id nameWithOwner visibility viewerPermission
 issue(number:$number) {
 number body closed stateReason closedAt updatedAt
 closedByPullRequestsReferences(first:20,includeClosedPrs:true){
 pageInfo{hasNextPage}
 nodes {number merged state mergedAt baseRefName headRefName headRefOid isCrossRepository baseRepository{id nameWithOwner} headRepository{id nameWithOwner} mergeCommit{oid}}
 }
 comments(last:100){pageInfo{hasPreviousPage} nodes{
 author{... on User{id}} body createdAt lastEditedAt
 }}
 }
 }}
}
"""


class GitHubDeliveryReader:
    """只在本机注册的消费方与来源之间开放单向读取。"""

    repo_path: Path

    def delivery_sources(self) -> list[dict]:
        """每次重新读取本机授权，未经授权时返回空集。"""
        registry = resolve_registry_config_toml_path()
        policy = registry.with_name("delivery-sources.toml")
        if not policy.is_file() or policy.is_symlink():
            return []
        entries = {
            entry.repo_id: Path(entry.path).expanduser().resolve()
            for entry in TomlRegistryEditor(registry).list_repositories()
            if entry.enabled and entry.path_exists
        }
        return [
            source
            for source in tomllib.loads(policy.read_text(encoding="utf-8"))["sources"]
            if entries.get(source["consumer"]) == self.repo_path.resolve()
            and source["repo_id"] in entries
        ]

    def delivery_snapshot(self, node_id: str, number: int) -> dict:
        """按固定的仓库节点 ID 读取关联 PR 及人工验收，复用请求预算和退避。"""
        payload = json.dumps({"query": _QUERY, "variables": {"id": node_id, "number": number}})
        result = self._run_with_retry(
            ["gh", "api", "graphql", "--hostname", "github.com", "--input", "-"],
            cwd=self.repo_path,
            input_text=payload,
            attempts=1,
        )
        response = json.loads(result.stdout)
        if response.get("errors"):
            raise ValueError("未取得完整交付快照")
        return response["data"]["node"]
