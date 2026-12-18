"""Agent Runner Issue 的资源准入与 Direct PR 交接判定。"""

from __future__ import annotations

import logging
from typing import Any

from backend.core.shared.interfaces.agent_runner import IGitHubClient
from backend.core.shared.models.agent_runner import IssueSummary
from backend.core.use_cases.agent_runner_orchestration_models import RunOnceRequest

_logger = logging.getLogger("backend.core.use_cases.agent_runner_orchestration_runtime")


def _has_published_direct_pr_handoff(
    github_client: IGitHubClient,
    issue: IssueSummary,
) -> bool:
    """只读证明待交接 PR，避免发现过滤器拦截已发布轮次。"""
    from backend.core.use_cases.agent_runner_direct_pr_round import has_readonly_direct_pr_cleanup

    try:
        return has_readonly_direct_pr_cleanup(github_client, issue)
    except Exception as exc:  # noqa: BLE001 - 关联读失败不能绕过发现门禁。
        _logger.warning(
            "Cannot establish pending Direct PR handoff for Issue #%d: %s", issue.number, exc
        )
        # 暂时不可查不能等同于“没有已发布 PR”。保守地将候选留在交接
        # 路径，后续严格轮次读取会保留故障并交给既有恢复账本处理。
        return True


def _is_issue_admitted(request: RunOnceRequest, issue: IssueSummary) -> bool:
    """在领取或启动 worker 前检查可选资源准入门。"""
    from backend.core.use_cases.issue_prd_publication import parse_prd_publication_metadata

    try:
        publication = parse_prd_publication_metadata(issue.body)
    except ValueError as exc:
        _logger.warning("Issue #%d 发布凭据无效：%s", issue.number, exc)
        return False
    if publication and publication.state != "published":
        _logger.warning("Issue #%d 发布尚未完成，暂不认领。", issue.number)
        return False
    if request.issue_admission_check is None or request.issue_admission_check():
        return True
    _logger.warning(
        "Disk admission paused before claiming Issue #%d; the Issue remains queued.",
        issue.number,
    )
    return False


def _process_issue_if_admitted(
    issue: IssueSummary,
    issue_kind: str,
    *,
    request: RunOnceRequest,
    **process_kwargs: Any,
) -> int:
    """准入通过后委托给单 Issue 处理流程。"""
    if not _is_issue_admitted(request, issue):
        return 0
    from backend.core.use_cases.workflow_selection import select_queue_workflow
    from backend.core.use_cases.agent_runner_orchestration_runtime import run_issue_workflow

    selection = select_queue_workflow(request, issue, issue_kind)
    return run_issue_workflow(
        issue, issue_kind, selection=selection, prd_target=request.prd_target, **process_kwargs
    )
