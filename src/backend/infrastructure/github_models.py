"""Dataclass models and shared constants for the GitHub CLI client.

This module hosts the small frozen dataclasses used as return types from
:mod:`backend.infrastructure.github_client` plus the constants that
``sanitize_github_body`` depends on. Splitting these out keeps the
client implementation focused on ``gh`` invocation logic while letting
callers and tests type-annotate against stable data shapes.

The dataclasses are re-exported from :mod:`backend.infrastructure.github_client`
for backward compatibility with existing import paths.
"""

from __future__ import annotations

from dataclasses import dataclass, field

# ``LabelConfig`` 的唯一定义在 core；此处仅 re-export，避免手写副本漂移（曾缺 verifier_passed / prd_auto_merge）。
from backend.core.shared.models.agent_runner import LabelConfig

# GitHub rejects POST bodies above ~65,536 characters; stay well below it.
_MAX_GITHUB_BODY_LENGTH = 60000

# Marker inserted when a Markdown body is middle-truncated so both the start
# and the tail of the original content survive.
_BODY_TRUNCATION_MARKER = "\n\n... (truncated to fit GitHub's size limit) ...\n\n"


@dataclass(frozen=True)
class IssueSummary:
    """GitHub Issue selected for runner execution.

    镜像 :class:`backend.core.shared.models.agent_runner.IssueSummary`；三个
    ``lifecycle_*`` / ``explicit_executor_overrides`` 字段必须保持同步，否则编排入口的
    ``attach_prd_lifecycle_overrides`` 在做 ``dataclasses.replace`` 时会因缺少
    字段而抛 ``TypeError``。
    """

    number: int
    title: str
    url: str
    body: str
    labels: tuple[str, ...]
    state: str = "OPEN"
    #: GitHub Issue 发起人登录名（镜像 core 侧同名字段）。
    author: str = ""
    #: GitHub Issue 当前指派人登录名元组（镜像 core 侧同名字段）。
    assignees: tuple[str, ...] = ()
    #: 该 Issue 所引用 PRD 的头部 ``lifecycle_agents`` 覆盖（键值对元组）。
    lifecycle_overrides: tuple[tuple[str, str], ...] = ()
    #: 该 Issue 所引用 PRD 的头部 ``lifecycle_presets`` 块（键值对元组）。
    lifecycle_preset_overrides: tuple[tuple[str, str], ...] = ()
    #: 该 Issue 的一次性显式执行器覆盖（键值对元组）；语义见 core 侧同名字段。
    explicit_executor_overrides: tuple[tuple[str, str], ...] = ()
    label_colors: dict[str, str] = field(default_factory=dict, hash=False)


@dataclass(frozen=True)
class PullRequestSummary:
    """Local mirror of :class:`backend.core.shared.models.agent_runner.PullRequestSummary`."""

    number: int
    state: str
    url: str
    is_draft: bool
    merged: bool
    title: str


@dataclass(frozen=True)
class PullRequestContext:
    """GitHub CLI 返回的 Pull Request 上下文。

    Attributes:
        pr_url: PR 页面地址。
        branch: PR head 分支名。
        head_sha: PR head 提交 SHA。
        base_sha: PR base 提交 SHA。
        mergeable: GitHub 当前报告的可合并状态；未知时为 ``None``。
        checks_state: 汇总后的检查状态；尚无结果或无法确定时为 ``None``。
        checks_summary: 未通过检查的人读摘要。
        required_base_update: 当前提交经平台核实需要同步的目标分支。
        number: PR 编号；上下文不完整时为 ``None``。
        body: PR 正文。
        is_draft: PR 是否仍处于 Draft 状态；未知时为 ``None``。
    """

    pr_url: str
    branch: str
    head_sha: str
    base_sha: str
    mergeable: bool | None = None
    checks_state: str | None = None
    checks_summary: tuple[str, ...] = ()
    number: int | None = None
    body: str = ""
    is_draft: bool | None = None
    required_base_update: str | None = None


@dataclass(frozen=True)
class GhAuthStatus:
    """GitHub CLI authentication status."""

    authenticated: bool
    account: str | None = None
    failure_reason: str | None = None


def extract_issue_author_and_assignees(
    raw_issue: dict[str, object],
) -> tuple[str, tuple[str, ...]]:
    """从 GitHub / Gitea REST Issue 响应提取发起人登录名与指派人列表。"""
    raw_user = raw_issue.get("user")
    author_login = str(raw_user.get("login", "") or "") if isinstance(raw_user, dict) else ""
    raw_assignees = raw_issue.get("assignees")
    assignee_logins = tuple(
        str(entry.get("login", ""))
        for entry in (raw_assignees if isinstance(raw_assignees, list) else [])
        if isinstance(entry, dict) and entry.get("login")
    )
    return author_login, assignee_logins


__all__ = [
    "_BODY_TRUNCATION_MARKER",
    "_MAX_GITHUB_BODY_LENGTH",
    "GhAuthStatus",
    "IssueSummary",
    "LabelConfig",
    "PullRequestContext",
    "PullRequestSummary",
    "extract_issue_author_and_assignees",
]
