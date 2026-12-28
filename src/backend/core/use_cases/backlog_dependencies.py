"""Evaluate PRD dependencies for the backlog.

This module takes the dependency edges produced by
:mod:`backlog_prd_scanner` and resolves them against the current GitHub
state (Issue closed, PRD refs merged/archived).
"""

from __future__ import annotations

import logging
from collections import deque
from collections.abc import Sequence

from backend.core.shared.interfaces.agent_runner import IGitHubClient
from backend.core.shared.models.backlog import (
    BacklogDependencyKind,
    BacklogPrd,
    BacklogPrdState,
)

_logger = logging.getLogger(__name__)


def _is_issue_closed(
    issue_number: int,
    github_client: IGitHubClient,
    *,
    fail_on_github_error: bool,
) -> bool:
    """Return ``True`` if the GitHub Issue is closed."""
    try:
        issue = github_client.get_issue(issue_number)
    except Exception as exc:  # noqa: BLE001 - dependency evaluation stays resilient.
        _logger.info("Failed to look up dependency issue #%s: %s", issue_number, exc)
        if fail_on_github_error:
            raise
        return False
    return issue.state.upper() == "CLOSED"


def _detect_cycles(
    remaining: set[str],
    upstreams: dict[str, list[str]],
    downstreams: dict[str, list[str]],
) -> set[str]:
    """用迭代式 Kosaraju 区分环成员与仅被环阻塞的下游。"""
    visited: set[str] = set()
    finished: list[str] = []
    for root in remaining:
        if root in visited:
            continue
        visited.add(root)
        stack = [(root, iter(upstreams[root]))]
        while stack:
            path, neighbors = stack[-1]
            for neighbor in neighbors:
                if neighbor in remaining and neighbor not in visited:
                    visited.add(neighbor)
                    stack.append((neighbor, iter(upstreams[neighbor])))
                    break
            else:
                finished.append(path)
                stack.pop()

    # 按完成时间逆序遍历反图，每次搜索恰好得到一个强连通分量。
    cycle_paths: set[str] = set()
    while finished:
        root = finished.pop()
        if root not in visited:
            continue
        visited.remove(root)
        component = [root]
        for path in component:
            for child in downstreams[path]:
                if child in visited:
                    visited.remove(child)
                    component.append(child)
        if len(component) > 1 or root in upstreams[root]:
            cycle_paths.update(component)
    return cycle_paths


def evaluate_backlog_dependencies(
    prds: Sequence[BacklogPrd],
    github_client: IGitHubClient,
    *,
    fail_on_github_error: bool = False,
) -> dict[str, str | None]:
    """Evaluate dependency satisfaction for each PRD.

    Args:
        prds: PRDs from the scanner.
        github_client: GitHub client for live state.
        fail_on_github_error: Raise GitHub lookup errors so snapshot callers can retain
            their previous persisted view instead of storing a degraded result.

    Returns:
        Mapping from PRD path to block reason, or ``None`` if unblocked.

    Raises:
        Exception: GitHub lookup failure when ``fail_on_github_error`` is enabled.
    """
    prd_by_path = {prd.prd_path: prd for prd in prds}
    upstreams: dict[str, list[str]] = {path: [] for path in prd_by_path}
    downstreams: dict[str, list[str]] = {path: [] for path in prd_by_path}
    for prd in prds:
        for dep in prd.delivery_dependencies:
            if dep.kind is BacklogDependencyKind.PRD and dep.to_path in prd_by_path:
                upstreams[prd.prd_path].append(dep.to_path)
                downstreams[dep.to_path].append(prd.prd_path)

    # 只更新当前节点的直接下游，保持同批就绪节点的输入顺序。
    in_degree = {path: len(parents) for path, parents in upstreams.items()}
    queue = deque(path for path, degree in in_degree.items() if degree == 0)
    ordered_paths: list[str] = []
    while queue:
        path = queue.popleft()
        ordered_paths.append(path)
        for child in downstreams[path]:
            in_degree[child] -= 1
            if in_degree[child] == 0:
                queue.append(child)

    remaining = [path for path, degree in in_degree.items() if degree]
    cycle_paths = _detect_cycles(set(remaining), upstreams, downstreams)
    ordered_paths.extend(remaining)
    block_reasons: dict[str, str | None] = {}
    for path in ordered_paths:
        prd = prd_by_path[path]
        if path in cycle_paths:
            block_reasons[path] = "PRD 依赖形成环，请检查 Delivery Dependencies"
            continue

        blockers: list[str] = []
        for dep in prd.delivery_dependencies:
            if dep.kind is BacklogDependencyKind.ISSUE:
                issue_number = int(dep.to_path.lstrip("#"))
                if not _is_issue_closed(
                    issue_number,
                    github_client,
                    fail_on_github_error=fail_on_github_error,
                ):
                    blockers.append(f"上游 Issue #{issue_number} 未关闭")
            elif dep.kind is BacklogDependencyKind.PRD:
                upstream = prd_by_path.get(dep.to_path)
                if upstream is None:
                    if dep.to_path.startswith("tasks/archive/"):
                        continue
                    blockers.append(f"上游 PRD {dep.to_path} 不存在")
                elif upstream.state not in {
                    BacklogPrdState.MERGED,
                    BacklogPrdState.ARCHIVED,
                }:
                    blockers.append(f"等待上游 PRD {dep.to_path}")
            elif dep.kind is BacklogDependencyKind.UNRESOLVED:
                blockers.append(dep.detail or "存在未解析的依赖")

        block_reasons[path] = "；".join(blockers) if blockers else None

    return block_reasons
