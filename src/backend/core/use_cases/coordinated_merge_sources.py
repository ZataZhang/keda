"""协调预览中无外部写入的跨仓来源检查。"""

from __future__ import annotations

from backend.core.shared.interfaces.agent_runner import IGitHubClient
from backend.core.shared.models.agent_runner import DependencyDeclaration, IssueSummary
from backend.core.shared.models.readiness import Readiness
from backend.core.use_cases.agent_runner_dependencies import parse_dependency_marker
from backend.core.use_cases.upstream_delivery import (
    delivery_policy_digest,
    protect_publication,
    verified_delivery_graph,
)


class _ReadOnlyDeliveryClient:
    """复用授权来源读取，但禁止探针和首次标签固定的副作用。"""

    def __init__(self, client: IGitHubClient) -> None:
        self._client = client

    def delivery_sources(self) -> list[dict]:
        """重新读取消费方授权来源。"""
        return self._client.delivery_sources()

    def delivery_snapshot(self, *args, **kwargs) -> dict:
        """委托受限 GitHub 客户端的固定只读查询。"""
        return self._client.delivery_snapshot(*args, **kwargs)

    def pin_delivery_tag(self, *args, **kwargs) -> bool:
        """预览不创建或使用首次标签固定记录。"""
        raise ValueError("Release tag verification is not available in read-only preview.")

    def read_delivery_probe(self, *args, **kwargs):
        """预览不向部署或自定义探针发送请求。"""
        raise ValueError("External readiness probes are not available in read-only preview.")


def verified_preview_delivery(
    declaration: DependencyDeclaration, client: IGitHubClient, issue: IssueSummary
) -> bool:
    """验证已授权来源的合入与验收；变化、未知和需要探针时均失败关闭。

    结果只是当前观察，不赋予合并授权，也不完成 Stack 的正式来源复验。
    """
    if (
        declaration.has_unsupported_references
        or not declaration.references
        or any(reference.readiness != Readiness() for reference in declaration.references)
        or not callable(getattr(client, "delivery_sources", None))
        or not callable(getattr(client, "delivery_snapshot", None))
    ):
        return False
    try:
        policy_before = delivery_policy_digest(client)
        if not policy_before:
            return False
        protect_publication(client, (issue.title, issue.body))
        if not verified_delivery_graph(declaration.references, _ReadOnlyDeliveryClient(client)):
            return False
        if policy_before != delivery_policy_digest(client):
            return False
        fresh_issue = client.get_issue(issue.number)
        return bool(
            fresh_issue.number == issue.number
            and fresh_issue.url.casefold().rstrip("/") == issue.url.casefold().rstrip("/")
            and fresh_issue.state.upper() == issue.state.upper()
            and parse_dependency_marker(fresh_issue.body) == declaration
        )
    except Exception:  # noqa: BLE001 - 不回显受限来源，未知一律阻塞。
        return False
