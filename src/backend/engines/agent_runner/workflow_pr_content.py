"""工作流上游 Draft PR 内容的确定性适配。"""

from __future__ import annotations

from collections.abc import Mapping

from backend.core.shared.models.agent_runner import GeneratedPrContent


def build_prepared_pr_content(
    inputs: Mapping[str, object], issue_title: str
) -> GeneratedPrContent | None:
    """将可选工作流输入转换为发布用的 PR 内容。"""
    value = inputs.get("pr_content")
    if isinstance(value, dict):
        body = value.get("body")
        if isinstance(body, str) and body.strip():
            return GeneratedPrContent(
                title=str(value.get("title") or f"[Agent] {issue_title}"),
                body=body,
                source=str(value.get("source") or "workflow"),
            )
    elif isinstance(value, str) and value.strip():
        return GeneratedPrContent(
            title=f"[Agent] {issue_title}",
            body=value,
            source="workflow",
        )
    return None
