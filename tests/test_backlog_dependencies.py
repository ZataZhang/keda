"""Tests for backlog dependency evaluation."""

from __future__ import annotations

import pytest

from backend.core.shared.models.backlog import (
    BacklogDependency,
    BacklogDependencyKind,
    BacklogPrd,
    BacklogPrdState,
)
from backend.core.use_cases.backlog_dependencies import (
    evaluate_backlog_dependencies,
)
from tests.conftest import FakeGitHubClient


def _make_prd(
    prd_path: str,
    state: BacklogPrdState = BacklogPrdState.NOT_STARTED,
    dependencies: tuple[BacklogDependency, ...] = (),
) -> BacklogPrd:
    return BacklogPrd(
        prd_path=prd_path,
        title="Test",
        status="pending",
        priority="P1",
        issue_url=None,
        issue_number=None,
        state=state,
        acceptance_total=0,
        acceptance_checked=0,
        delivery_dependencies=dependencies,
        updated_at="2026-01-01T00:00:00+00:00",
        block_reason=None,
        next_action=None,
    )


def test_unblocked_prd_has_no_block_reason() -> None:
    """A PRD with no dependencies should be unblocked."""
    prd = _make_prd("tasks/pending/P1-FEAT-20260101-a.md")
    client = FakeGitHubClient()
    blockers = evaluate_backlog_dependencies([prd], client)
    assert blockers[prd.prd_path] is None


def test_issue_dependency_blocks_until_closed() -> None:
    """An open upstream Issue should block the downstream PRD."""
    prd = _make_prd(
        "tasks/pending/P1-FEAT-20260101-a.md",
        dependencies=(
            BacklogDependency(
                from_path="tasks/pending/P1-FEAT-20260101-a.md",
                to_path="#7",
                kind=BacklogDependencyKind.ISSUE,
            ),
        ),
    )
    client = FakeGitHubClient()
    client._issue_states[7] = "OPEN"
    blockers = evaluate_backlog_dependencies([prd], client)
    assert "未关闭" in (blockers[prd.prd_path] or "")

    client._issue_states[7] = "CLOSED"
    blockers = evaluate_backlog_dependencies([prd], client)
    assert blockers[prd.prd_path] is None


def test_github_lookup_failure_can_abort_snapshot_scan() -> None:
    """快照构建启用严格策略时，依赖 Issue 查询失败必须向上抛出。"""
    prd = _make_prd(
        "tasks/pending/P1-FEAT-20260101-a.md",
        dependencies=(
            BacklogDependency(
                from_path="tasks/pending/P1-FEAT-20260101-a.md",
                to_path="#8",
                kind=BacklogDependencyKind.ISSUE,
            ),
        ),
    )
    client = FakeGitHubClient()

    def fail_get_issue(_issue_number: int) -> None:
        raise RuntimeError("GitHub unavailable")

    client.get_issue = fail_get_issue  # type: ignore[method-assign]

    with pytest.raises(RuntimeError, match="GitHub unavailable"):
        evaluate_backlog_dependencies([prd], client, fail_on_github_error=True)


def test_prd_dependency_blocks_until_upstream_merged() -> None:
    """A downstream PRD should wait until upstream is merged/archived."""
    upstream = _make_prd(
        "tasks/pending/P1-FEAT-20260101-upstream.md",
        state=BacklogPrdState.NOT_STARTED,
    )
    downstream = _make_prd(
        "tasks/pending/P1-FEAT-20260101-downstream.md",
        dependencies=(
            BacklogDependency(
                from_path="tasks/pending/P1-FEAT-20260101-downstream.md",
                to_path="tasks/pending/P1-FEAT-20260101-upstream.md",
                kind=BacklogDependencyKind.PRD,
            ),
        ),
    )
    client = FakeGitHubClient()
    blockers = evaluate_backlog_dependencies([upstream, downstream], client)
    assert "等待上游" in (blockers[downstream.prd_path] or "")

    upstream_merged = _make_prd(
        upstream.prd_path,
        state=BacklogPrdState.MERGED,
    )
    blockers = evaluate_backlog_dependencies([upstream_merged, downstream], client)
    assert blockers[downstream.prd_path] is None


def test_archived_prd_dependency_is_satisfied_when_hidden() -> None:
    """A resolved archived PRD path should not block pending-only views."""
    downstream = _make_prd(
        "tasks/pending/P1-FEAT-20260101-downstream.md",
        dependencies=(
            BacklogDependency(
                from_path="tasks/pending/P1-FEAT-20260101-downstream.md",
                to_path="tasks/archive/P1-FEAT-20260101-upstream.md",
                kind=BacklogDependencyKind.PRD,
            ),
        ),
    )
    client = FakeGitHubClient()
    blockers = evaluate_backlog_dependencies([downstream], client)

    assert blockers[downstream.prd_path] is None


def test_cycle_is_detected() -> None:
    """A dependency cycle should be reported as a block reason."""
    a = _make_prd(
        "tasks/pending/P1-FEAT-20260101-a.md",
        dependencies=(
            BacklogDependency(
                from_path="tasks/pending/P1-FEAT-20260101-a.md",
                to_path="tasks/pending/P1-FEAT-20260101-b.md",
                kind=BacklogDependencyKind.PRD,
            ),
        ),
    )
    b = _make_prd(
        "tasks/pending/P1-FEAT-20260101-b.md",
        dependencies=(
            BacklogDependency(
                from_path="tasks/pending/P1-FEAT-20260101-b.md",
                to_path="tasks/pending/P1-FEAT-20260101-a.md",
                kind=BacklogDependencyKind.PRD,
            ),
        ),
    )
    reasons = evaluate_backlog_dependencies([a, b], FakeGitHubClient())
    assert all("形成环" in (reasons[path] or "") for path in (a.prd_path, b.prd_path))


def test_unresolved_dependency_blocks() -> None:
    """Unresolved PRD refs should produce a block reason."""
    prd = _make_prd(
        "tasks/pending/P1-FEAT-20260101-a.md",
        dependencies=(
            BacklogDependency(
                from_path="tasks/pending/P1-FEAT-20260101-a.md",
                to_path="missing.md",
                kind=BacklogDependencyKind.UNRESOLVED,
                detail="无法解析",
            ),
        ),
    )
    client = FakeGitHubClient()
    blockers = evaluate_backlog_dependencies([prd], client)
    assert "无法解析" in (blockers[prd.prd_path] or "")


def _graph_prd(path: str, *upstreams: str) -> BacklogPrd:
    return _make_prd(
        path,
        dependencies=tuple(
            BacklogDependency(from_path=path, to_path=upstream, kind=BacklogDependencyKind.PRD)
            for upstream in upstreams
        ),
    )


@pytest.mark.parametrize("neighbors", [("B", "C"), ("C", "B")])
def test_overlapping_cycles_exclude_waiting_nodes(neighbors: tuple[str, str]) -> None:
    """重叠环的全部成员和自环应阻塞，普通下游只等待直接上游。"""
    prds = [
        _graph_prd("A", *neighbors),
        _graph_prd("B", "A"),
        _graph_prd("C", "B"),
        _graph_prd("D", "C"),
        _graph_prd("E", "E"),
    ]
    reasons = evaluate_backlog_dependencies(prds, FakeGitHubClient())
    assert reasons["D"] == "等待上游 PRD C"
    assert all("形成环" in (reasons[path] or "") for path in "ABCE")


def test_long_dependency_chain_orders_upstream_first() -> None:
    """长链不依赖递归深度，已就绪节点按输入顺序出队。"""
    prds = [_graph_prd(str(index), str(index + 1)) for index in range(1500)]
    prds.extend([_graph_prd("1500"), _graph_prd("free")])
    reasons = evaluate_backlog_dependencies(prds, FakeGitHubClient())
    assert list(reasons) == ["1500", "free", *map(str, reversed(range(1500)))]
