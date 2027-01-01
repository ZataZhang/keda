"""读取全局授权表及 GitHub 交付快照，命令行及异常均不携带受限目标。"""

import hashlib
import json
import re
import tomllib
from pathlib import Path

from backend.infrastructure.config.registry_editor import TomlRegistryEditor
from backend.infrastructure.config.settings_sources import resolve_registry_config_toml_path
from backend.infrastructure.readiness_http import read_probe

_QUERY = """
query Delivery($id:ID!, $number:Int!, $tag:String!, $ref:String!, $published:Boolean!, $tagged:Boolean!) {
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
 release(tagName:$tag) @include(if:$published) {
  tagName isDraft isPrerelease
  tag { target { oid } }
 }
 versionRef:ref(qualifiedName:$ref) @include(if:$tagged) {
  target {
   __typename oid
   ... on Tag { target {
    __typename oid
    ... on Tag { target {
     __typename oid
     ... on Tag { target { __typename oid ... on Tag { target { __typename oid } } } }
    } }
   } }
  }
 }
 }}
}
"""

_TAG_OBJECT_QUERY = "query($id:ID!, $oid:GitObjectID!) { node(id:$id) { ... on Repository { id object(oid:$oid) { oid ... on Tag { target { __typename oid } } } } } }"
_BRANCH_TIP_QUERY = "query($id:ID!, $ref:String!) { node(id:$id) { ... on Repository { id ref(qualifiedName:$ref) { target { __typename oid } } } } }"


def _delivery_pin_path(node_id: str, tag: str) -> Path:
    identity = json.dumps([node_id, tag]).encode("utf-8")
    return (
        resolve_registry_config_toml_path().with_name("delivery-pins")
        / hashlib.sha256(identity).hexdigest()
    )


class GitHubDeliveryReader:
    """只在本机注册的消费方与来源之间开放单向读取。"""

    repo_path: Path
    read_delivery_probe = staticmethod(read_probe)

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

    def pin_delivery_tag(self, node_id: str, tag: str, commit_sha: str) -> bool:
        """首次核验通过时独占创建本机记录，同名标签不得更换最终提交。"""
        directory = resolve_registry_config_toml_path().with_name("delivery-pins")
        directory.mkdir(mode=0o700, exist_ok=True)
        if directory.is_symlink():
            return False
        record = _delivery_pin_path(node_id, tag)
        try:
            with record.open("x", encoding="utf-8") as stream:
                stream.write(commit_sha)
        except FileExistsError:
            return (
                not record.is_symlink()
                and record.is_file()
                and record.read_text(encoding="utf-8") == commit_sha
            )
        return True

    def read_delivery_tag_pin(self, node_id: str, tag: str) -> str | None:
        """只读已有标签固定记录；缺失或重定向时不创建记录。"""
        record = _delivery_pin_path(node_id, tag)
        if record.parent.is_symlink() or record.is_symlink() or not record.is_file():
            return None
        try:
            commit_sha = record.read_text(encoding="utf-8")
        except OSError:
            return None
        return commit_sha if re.fullmatch(r"[0-9a-f]{40}", commit_sha) else None

    def delivery_snapshot(
        self, node_id: str, number: int, tag: str = "", *, tag_only: bool = False
    ) -> dict:
        """按固定的仓库节点 ID 读取关联 PR 及人工验收，复用请求预算和退避。"""
        node = self._delivery_query(
            _QUERY,
            {
                "id": node_id,
                "number": number,
                "tag": tag,
                "ref": f"refs/tags/{tag}",
                "published": bool(tag) and not tag_only,
                "tagged": bool(tag),
            },
        )
        # 外层快照只内联四层，遇到更深的注解标签按对象 ID 继续读取，不重新按名字定位。
        target = (node.get("versionRef") or {}).get("target") if tag and node else None
        seen = set()
        while isinstance(target, dict) and target.get("__typename") == "Tag":
            oid = target["oid"]
            if oid in seen or len(seen) >= 16 or not re.fullmatch("[0-9a-f]{40}", oid):
                raise ValueError("标签链过深或对象无效")
            seen.add(oid)
            if "target" not in target:
                parent = self._delivery_query(
                    _TAG_OBJECT_QUERY,
                    {"id": node_id, "oid": oid},
                )
                if parent["id"] != node_id or parent["object"]["oid"] != oid:
                    raise ValueError("标签来源不符")
                target["target"] = parent["object"]["target"]
            target = target.get("target")
        return node

    def delivery_branch_tip(self, node_id: str, branch: str) -> str | None:
        """按已授权的仓库节点和目标分支只读取当前提交。

        Args:
            node_id: 已授权仓库的 GitHub 节点 ID。
            branch: 已授权来源的目标分支。

        Returns:
            分支当前提交；身份、类型或提交号无法核实时返回 None。
        """
        node = self._delivery_query(
            _BRANCH_TIP_QUERY, {"id": node_id, "ref": f"refs/heads/{branch}"}
        )
        if not isinstance(node, dict) or node.get("id") != node_id:
            return None
        target = (node.get("ref") or {}).get("target") or {}
        oid = target.get("oid")
        if target.get("__typename") != "Commit" or not isinstance(oid, str):
            return None
        return oid if re.fullmatch(r"[0-9a-f]{40}", oid) and oid != "0" * 40 else None

    def _delivery_query(self, query: str, variables: dict) -> dict:
        payload = json.dumps({"query": query, "variables": variables})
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
