"""Tests for the backlog PRD scanner."""

from __future__ import annotations

from pathlib import Path

import pytest

from backend.core.shared.models.backlog import BacklogDependencyKind, BacklogPrdState
from backend.core.use_cases.backlog_prd_scanner import scan_backlog_prds


def _write_prd(repo_path: Path, relative_path: str, content: str) -> Path:
    """Write a PRD file and return its absolute path."""
    prd_path = repo_path / relative_path
    prd_path.parent.mkdir(parents=True, exist_ok=True)
    prd_path.write_text(content, encoding="utf-8")
    return prd_path


def test_scan_finds_pending_and_archived_prds(tmp_path: Path) -> None:
    """Scanner should discover PRDs in both directories."""
    _write_prd(
        tmp_path,
        "tasks/pending/P1-FEAT-20260101-test-pending.md",
        "# PRD: Pending Feature\n\n## Acceptance Checklist\n- [ ] item 1\n- [x] item 2\n",
    )
    _write_prd(
        tmp_path,
        "tasks/archive/P2-BUG-20260101-test-archived.md",
        "# PRD: Archived Bug\n\n## Acceptance Checklist\n- [x] item 1\n",
    )

    prds = scan_backlog_prds(tmp_path, include_archived=False).prds
    assert len(prds) == 1
    assert prds[0].status == "pending"

    all_prds = scan_backlog_prds(tmp_path, include_archived=True).prds
    assert len(all_prds) == 2
    archived = next(p for p in all_prds if p.status == "archived")
    assert archived.state == BacklogPrdState.ARCHIVED


def test_extracts_title_and_priority(tmp_path: Path) -> None:
    """Scanner should extract H1 title and priority token."""
    _write_prd(
        tmp_path,
        "tasks/pending/P0-FEAT-20260101-critical.md",
        "# PRD: Critical Feature\n\n## Acceptance Checklist\n- [ ] a\n",
    )
    prds = scan_backlog_prds(tmp_path).prds
    assert len(prds) == 1
    assert prds[0].title == "Critical Feature"
    assert prds[0].priority == "P0"


def test_extracts_issue_url_and_number(tmp_path: Path) -> None:
    """Scanner should parse a real GitHub Issue URL from the PRD."""
    _write_prd(
        tmp_path,
        "tasks/pending/P1-FEAT-20260101-with-issue.md",
        (
            "# PRD: With Issue\n\n"
            "- GitHub Issue: https://github.com/org/repo/issues/42\n\n"
            "## Acceptance Checklist\n- [ ] a\n"
        ),
    )
    prds = scan_backlog_prds(tmp_path).prds
    assert len(prds) == 1
    assert prds[0].issue_number == 42
    assert prds[0].issue_url == "https://github.com/org/repo/issues/42"


def test_placeholder_issue_is_ignored(tmp_path: Path) -> None:
    """Placeholder Issue lines should not be treated as real issues."""
    _write_prd(
        tmp_path,
        "tasks/pending/P1-FEAT-20260101-placeholder.md",
        (
            "# PRD: Placeholder\n\n"
            "- GitHub Issue: (to be created)\n\n"
            "## Acceptance Checklist\n- [ ] a\n"
        ),
    )
    prds = scan_backlog_prds(tmp_path).prds
    assert len(prds) == 1
    assert prds[0].issue_number is None
    assert prds[0].issue_url is None


def test_counts_acceptance_progress(tmp_path: Path) -> None:
    """Scanner should count checked vs total acceptance items."""
    _write_prd(
        tmp_path,
        "tasks/pending/P1-FEAT-20260101-progress.md",
        ("# PRD: Progress\n\n## Acceptance Checklist\n- [x] done\n- [ ] todo\n- [X] also done\n"),
    )
    prds = scan_backlog_prds(tmp_path).prds
    assert len(prds) == 1
    assert prds[0].acceptance_total == 3
    assert prds[0].acceptance_checked == 2


def test_parses_delivery_dependencies(tmp_path: Path) -> None:
    """Scanner should build dependency edges from Delivery Dependencies."""
    _write_prd(
        tmp_path,
        "tasks/pending/P1-FEAT-20260101-deps.md",
        (
            "# PRD: Deps\n\n"
            "## Delivery Dependencies\n"
            "- Depends on tasks/issues: #7, tasks/pending/P1-FEAT-20260101-upstream.md\n"
            "- Gate type: soft\n"
        ),
    )
    _write_prd(
        tmp_path,
        "tasks/pending/P1-FEAT-20260101-upstream.md",
        "# PRD: Upstream\n\n## Acceptance Checklist\n- [ ] a\n",
    )
    prds = scan_backlog_prds(tmp_path).prds
    prd = next(p for p in prds if p.prd_path == "tasks/pending/P1-FEAT-20260101-deps.md")
    kinds = {dep.kind for dep in prd.delivery_dependencies}
    assert BacklogDependencyKind.ISSUE in kinds
    assert BacklogDependencyKind.PRD in kinds


def test_unresolved_prd_dependency_is_marked(tmp_path: Path) -> None:
    """Missing PRD refs should be flagged as unresolved."""
    _write_prd(
        tmp_path,
        "tasks/pending/P1-FEAT-20260101-missing.md",
        (
            "# PRD: Missing\n\n"
            "## Delivery Dependencies\n"
            "- Depends on tasks/issues: tasks/pending/P1-FEAT-20260101-does-not-exist.md\n"
        ),
    )
    prds = scan_backlog_prds(tmp_path).prds
    assert len(prds) == 1
    assert all(
        dep.kind is BacklogDependencyKind.UNRESOLVED for dep in prds[0].delivery_dependencies
    )


def test_invalid_gate_type_prd_is_skipped_not_fatal(tmp_path: Path) -> None:
    """单条脏数据（非法 Gate type）应被跳过留痕，其余 PRD 照常返回。"""
    _write_prd(
        tmp_path,
        "tasks/pending/P1-FEAT-20260101-healthy.md",
        "# PRD: Healthy\n\n## Acceptance Checklist\n- [ ] a\n",
    )
    _write_prd(
        tmp_path,
        "tasks/archive/P1-FEAT-20260101-dirty-gate.md",
        (
            "# PRD: Dirty Gate\n\n"
            "## Delivery Dependencies\n"
            "- Gate type: research-gate（需先完成调研，再决定是否进入实现）\n"
        ),
    )

    result = scan_backlog_prds(tmp_path, include_archived=True)
    assert [prd.prd_path for prd in result.prds] == ["tasks/pending/P1-FEAT-20260101-healthy.md"]
    assert len(result.skipped) == 1
    assert result.skipped[0].prd_path == "tasks/archive/P1-FEAT-20260101-dirty-gate.md"
    assert "Gate type" in result.skipped[0].reason


@pytest.mark.parametrize(
    "reference",
    [
        "tasks/archive/P1-FEAT-20260614-200054-frontend-prd-backlog.md",
        "P1-FEAT-20260614-200054-frontend-prd-backlog",
    ],
)
def test_archived_prd_dependency_is_resolved_even_when_hidden(
    tmp_path: Path, reference: str
) -> None:
    """Archived PRD refs should resolve from pending scans."""
    _write_prd(
        tmp_path,
        "tasks/archive/P1-FEAT-20260614-200054-frontend-prd-backlog.md",
        (
            "# PRD: Backlog\n\n"
            "- GitHub Issue: https://github.com/org/repo/issues/42\n\n"
            "## Acceptance Checklist\n- [x] a\n"
        ),
    )
    _write_prd(
        tmp_path,
        "tasks/pending/P1-FEAT-20260614-203810-frontend-idea-inbox-cross-platform.md",
        (
            "# PRD: Idea Inbox\n\n"
            "## Delivery Dependencies\n"
            f"- Depends on tasks/issues: `{reference}`（已完成）\n"
        ),
    )

    pending_only_prds = scan_backlog_prds(tmp_path, include_archived=False).prds
    pending_prd = next(
        prd
        for prd in pending_only_prds
        if prd.prd_path
        == "tasks/pending/P1-FEAT-20260614-203810-frontend-idea-inbox-cross-platform.md"
    )
    assert pending_prd.delivery_dependencies
    assert pending_prd.delivery_dependencies[0].kind is BacklogDependencyKind.PRD
    assert pending_prd.delivery_dependencies[0].to_path == (
        "tasks/archive/P1-FEAT-20260614-200054-frontend-prd-backlog.md"
    )


def test_extensionless_prd_refs_are_unique_and_archive_safe(tmp_path: Path) -> None:
    """省略扩展名可解析归档目标，同名歧义不应猜测。"""
    from backend.core.use_cases.backlog_prd_scanner import _resolve_prd_ref

    archive_path = "tasks/archive/P1-FEAT-20261203-upstream.md"
    assert _resolve_prd_ref("P1-FEAT-20261203-upstream", {archive_path: 198}) == archive_path
    assert _resolve_prd_ref("P1-FEAT-20261203-upstream.md", {archive_path: 198}) == archive_path
    assert (
        _resolve_prd_ref(
            "P1-FEAT-20261203-upstream",
            {
                archive_path: 198,
                "tasks/pending/P1-FEAT-20261203-upstream.md": 199,
            },
        )
        is None
    )


@pytest.mark.parametrize(
    "declaration",
    [
        "## Delivery Dependencies\n- Depends on tasks/issues: https://github.com/hidden/alpha/issues/17 condition=accepted, https://github.com/hidden/beta/issues/17",
        "<!-- kc:depends-on https://github.com/hidden/alpha/issues/17 -->",
        "<!-- kc:depends-on github.com/hidden/alpha/issues/17 -->",
        "<!-- kc:depends-on //GitHub.com/hidden/alpha/issues/17 -->",
        "## Delivery Dependencies\n- Depends on tasks/issues: `github.com/hidden/alpha/issues/17`",
        "<!-- kc:depends-on https://github.com/hidden/alpha/issues/17",
        "## Delivery Dependencies\n- Depends on tasks/issues: hidden/alpha#17",
    ],
)
def test_restricted_sources_block_backlog_without_disclosure(
    tmp_path: Path, declaration: str
) -> None:
    """未核实的跨仓来源在看板上只形成一个匿名阻塞项。"""
    from backend.core.use_cases.backlog_dependencies import evaluate_backlog_dependencies
    from tests.conftest import FakeGitHubClient

    relative_path = "tasks/pending/P1-FEAT-20260101-restricted.md"
    _write_prd(tmp_path, relative_path, f"# PRD: Target\n\n{declaration}\n")
    scan = scan_backlog_prds(tmp_path)
    assert len(scan.prds) == 1
    assert "hidden" not in repr(scan)
    (edge,) = scan.prds[0].delivery_dependencies
    assert edge.kind is BacklogDependencyKind.UNRESOLVED
    assert edge.to_path == "受限前置"
    assert evaluate_backlog_dependencies(scan.prds, FakeGitHubClient()) == {
        relative_path: "受限前置无法核实，请检查本机授权与依赖声明"
    }


def test_backlog_keeps_local_edges_alongside_restricted_marker(tmp_path: Path) -> None:
    """同号任务不能吞掉本仓依赖，也不能生成重复的本仓边。"""
    _write_prd(
        tmp_path,
        "tasks/pending/P1-FEAT-20260101-mixed.md",
        "# PRD: Mixed\n\n## Delivery Dependencies\n- Depends on tasks/issues: #17\n"
        "<!-- kc:depends-on #17 #18 https://github.com/hidden/alpha/issues/17 -->\n",
    )
    (scanned,) = scan_backlog_prds(tmp_path).prds
    assert [edge.to_path for edge in scanned.delivery_dependencies] == ["#17", "#18", "受限前置"]
