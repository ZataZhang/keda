"""Issue 标签的查看与「集合内增删」用例（console 写路径）。

网页只允许增删仓库**已同步的标准标签**——集合定义与 ``kc labels sync`` 同源
（:mod:`backend.core.shared.models.agent_labels`），网页不创建新标签。理由：一个
集合外的标签（哪怕是拼错的 ``agent/redy``）会让 Issue 静默脱离监控口径，且事后
难以区分是网页还是终端改的。

**开放范围必须知情**：同步集合里除了「队列资格」标签，还包含被自动化直接消费的
工作流状态与签收标签——``agent/running`` / ``agent/supervising`` / ``agent/failed`` /
``agent/waiting`` 是在途与依赖判定的依据，``agent/rework-prd`` / ``agent/deliberate``
会触发重写 PRD 与多 agent 合议，``direct-pr`` 选择发布档位，``validation/passed`` 与
``validation/verifier-passed`` 是验证门禁读取的签收信号。网页一次点击就能写出这些
状态，因此它们属于人工决定（PRD 决定一）的呈递范围，而不是「顺便支持一下」。

写回之后一律以 GitHub 的 fresh read 结果作为响应，因此页面状态与仓库实际状态
不可能各说一套；校验失败的请求在写入之前就被拒绝，GitHub 侧零变化。
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from collections.abc import Callable, Sequence

from backend.core.shared.models.agent_labels import is_human_controlled
from backend.core.shared.interfaces.agent_runner import IGitHubClient
from backend.core.shared.models.agent_labels import standard_label_names
from backend.core.shared.models.agent_runner import IssueSummary, RepositoryRunContext

_logger = logging.getLogger(__name__)


class IssueLabelActionError(ValueError):
    """标签操作被拒绝（Issue 编号非法、参数为空或自相矛盾）。"""


class IssueLabelNotAllowedError(IssueLabelActionError):
    """请求的标签不在仓库已同步的标准标签集合内。"""


@dataclass(frozen=True)
class IssueLabelSnapshot:
    """一次标签读取的结果。

    Attributes:
        issue_number: 目标 Issue 编号。
        labels: Issue 当前在 GitHub 上的全部标签（含集合外的历史标签，只读展示）。
        allowed_labels: 本仓库允许通过网页增删的标签名（升序，稳定可断言）；其中
            含被自动化消费的工作流状态与签收标签，写出即改变执行/门禁判定。
    """

    issue_number: int
    labels: tuple[str, ...]
    allowed_labels: tuple[str, ...]


def allowed_label_names(context: RepositoryRunContext) -> tuple[str, ...]:
    """返回该仓库「``kc labels sync`` 会同步的标签」生效名集合（升序）。

    Args:
        context: 已解析的仓库运行上下文（提供 ``config.labels`` 与 ``config.agents``）。

    Returns:
        允许写入的标签名元组；agent 路由标签按注册表派生，与同步路径同口径。
    """
    from backend.core.use_cases.agent_runner_factory import create_workflow_definition_service

    workflow_labels = (
        f"kc:workflow/{definition.id}"
        for definition, _source in create_workflow_definition_service().list(context.repo_path)
    )
    return tuple(
        sorted(
            set(standard_label_names(context.config.labels, context.config.agents))
            | set(workflow_labels)
        )
    )


def _require_positive_issue(issue_number: int) -> None:
    if issue_number <= 0:
        raise IssueLabelActionError("issue_number 必须是正整数。")


def _normalized_names(label_names: Sequence[str], field_name: str) -> tuple[str, ...]:
    """去空白、去重并保持请求顺序；空白名视为非法输入。"""
    normalized: list[str] = []
    for raw_name in label_names:
        label_name = raw_name.strip()
        if not label_name:
            raise IssueLabelActionError(f"{field_name} 中包含空白标签名。")
        if label_name not in normalized:
            normalized.append(label_name)
    return tuple(normalized)


def read_issue_labels(
    *,
    issue_number: int,
    context: RepositoryRunContext,
    github_client: IGitHubClient,
) -> IssueLabelSnapshot:
    """读取 Issue 的现有标签与允许写入的集合。

    Args:
        issue_number: 目标 Issue 编号。
        context: 仓库运行上下文（决定允许的标签集合）。
        github_client: 该仓库的 GitHub 客户端。

    Returns:
        :class:`IssueLabelSnapshot`。

    Raises:
        IssueLabelActionError: Issue 编号非法。
    """
    _require_positive_issue(issue_number)
    issue = github_client.get_issue(issue_number)
    return IssueLabelSnapshot(
        issue_number=issue_number,
        labels=tuple(issue.labels),
        allowed_labels=allowed_label_names(context),
    )


def update_issue_labels(
    *,
    issue_number: int,
    add: Sequence[str],
    remove: Sequence[str],
    context: RepositoryRunContext,
    github_client: IGitHubClient,
    observe_issue: Callable[[IssueSummary], None] | None = None,
    expected_workflow_labels: Sequence[str] | None = None,
) -> IssueLabelSnapshot:
    """在已同步标签集内增删标签，写回后以 GitHub 的 fresh read 返回状态。

    Args:
        issue_number: 目标 Issue 编号。
        add: 需要添加的标签名序列。
        remove: 需要移除的标签名序列。
        context: 仓库运行上下文（决定允许的标签集合）。
        github_client: 该仓库的 GitHub 客户端。
        observe_issue: 成功写入后，复用返回结果更新本地观察值。

    Returns:
        写入后的 :class:`IssueLabelSnapshot`。

    Raises:
        IssueLabelActionError: Issue 编号非法、参数含空白名或同一标签既加又删。
        IssueLabelNotAllowedError: 任一标签不在允许集合内（此时 GitHub 零变化）。
    """
    _require_positive_issue(issue_number)
    if expected_workflow_labels is not None:
        current_issue = github_client.get_issue(issue_number)
        current_workflow_labels = tuple(
            sorted(label for label in current_issue.labels if label.startswith("kc:workflow/"))
        )
        if current_workflow_labels != tuple(sorted(expected_workflow_labels)):
            raise IssueLabelActionError("工作流覆盖已被其他操作修改；请重新读取 Issue 标签后重试。")
    add_names = _normalized_names(add, "add")
    remove_names = _normalized_names(remove, "remove")

    conflicting = sorted(set(add_names) & set(remove_names))
    if conflicting:
        raise IssueLabelActionError(
            f"标签 {', '.join(conflicting)} 同时出现在 add 与 remove 中，请求自相矛盾。"
        )

    allowed = set(allowed_label_names(context))
    unrecognized_additions = set(add_names) - allowed
    unrecognized_removals = {
        label
        for label in remove_names
        if label not in allowed and not label.startswith("kc:workflow/")
    }
    out_of_set = sorted(unrecognized_additions | unrecognized_removals)
    if out_of_set:
        raise IssueLabelNotAllowedError(
            f"标签不在本仓库已同步的标准标签集内：{', '.join(out_of_set)}。"
            "网页不创建新标签；确需新标签请先在终端执行 `kc labels sync`。"
        )

    if not add_names and not remove_names:
        return read_issue_labels(
            issue_number=issue_number, context=context, github_client=github_client
        )

    taking = is_human_controlled(add_names)
    returning = is_human_controlled(remove_names)
    if taking or returning:
        if len(add_names) + len(remove_names) != 1:
            raise IssueLabelActionError("接管和交还必须单独操作，以保留原执行状态。")
        current = github_client.get_issue(issue_number)
        if current.state.lower() != "open" or is_human_controlled(current.labels) == taking:
            raise IssueLabelActionError("Issue 已关闭或控制权已变化，请刷新后重试。")
    try:
        github_client.edit_issue_labels(issue_number, add=add_names, remove=remove_names)
    except RuntimeError as exc:
        if taking:
            raise IssueLabelActionError(
                f"接管写入失败，请检查权限和标签，必要时运行 kc labels sync。{exc}"
            ) from exc
        raise
    _logger.info("Issue #%s labels updated: +%s -%s", issue_number, add_names, remove_names)
    refreshed_issue = github_client.get_issue(issue_number)
    if (taking or returning) and is_human_controlled(refreshed_issue.labels) != taking:
        raise IssueLabelActionError("未确认控制权变更，请同步 Issue 后检查标签。")
    if observe_issue is not None:
        observe_issue(refreshed_issue)
    return IssueLabelSnapshot(
        issue_number=issue_number,
        labels=tuple(refreshed_issue.labels),
        allowed_labels=tuple(sorted(allowed)),
    )
