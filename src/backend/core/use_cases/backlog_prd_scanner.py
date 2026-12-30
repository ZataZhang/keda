"""Scan PRD Markdown files and build backlog model objects.

This module treats PRD files as the single source of truth: it reads
``tasks/pending/`` and ``tasks/archive/`` and reuses existing helpers for
title extraction, issue URL parsing, acceptance checklist progress, and
``Delivery Dependencies`` parsing.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from backend.core.use_cases.prd_content_reader import _DEFAULT_PRD_DIRS
from backend.core.shared.models.agent_runner import (
    DeliveryDependencyDeclaration,
    DependencyDeclaration,
)
from backend.core.shared.models.backlog import (
    BacklogDependency,
    BacklogDependencyKind,
    BacklogPrd,
    BacklogPrdState,
)
from backend.core.shared.prd_checklist import parse_prd_checklist
from backend.core.shared.priority import priority_from_prd_filename
from backend.core.use_cases.agent_runner_dependencies import (
    parse_delivery_dependencies,
    parse_dependency_marker,
)
from backend.core.use_cases.create_issue_from_prd import (
    ISSUE_LINK_LINE_RE,
    extract_title,
    parse_issue_number,
)

_logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class BacklogSkippedPrd:
    """单条解析失败而被跳过的 PRD 记录。

    Attributes:
        prd_path: 相对仓库根目录的 PRD 文件路径。
        reason: 跳过原因（通常为解析异常的消息文本）。
    """

    prd_path: str
    reason: str


@dataclass(frozen=True)
class BacklogScanResult:
    """``scan_backlog_prds`` 的返回结构。

    Attributes:
        prds: 成功解析的 PRD 模型对象列表。
        skipped: 解析失败被跳过的 PRD 记录，用于在响应中留痕排查。
    """

    prds: list[BacklogPrd]
    skipped: list[BacklogSkippedPrd]


def _resolve_prd_directories(repo_path: Path, dirs: Sequence[str] | None) -> list[Path]:
    """Resolve and filter the PRD directories to scan.

    Args:
        repo_path: Repository root.
        dirs: Optional explicit directory names; defaults to pending/archive.

    Returns:
        Existing PRD directories in deterministic order.
    """
    targets = dirs if dirs is not None else _DEFAULT_PRD_DIRS
    existing: list[Path] = []
    for target in targets:
        target_path = repo_path / target
        if target_path.is_dir():
            existing.append(target_path)
        else:
            _logger.debug("PRD directory not found: %s", target_path)
    return existing


def _extract_priority(filename: str) -> str:
    """Return the P0/P1/P2/P3 token from a PRD filename, or empty string."""
    return priority_from_prd_filename(filename) or ""


def _extract_issue_url(prd_text: str) -> str | None:
    """Return the first real GitHub Issue URL found in PRD metadata.

    Placeholder values such as ``(to be created)`` are ignored.
    """
    for line in prd_text.splitlines():
        if ISSUE_LINK_LINE_RE.match(line):
            return line.split(":", 1)[1].strip()
    return None


def _parse_acceptance_progress(prd_text: str) -> tuple[int, int]:
    """Return (checked_count, total_count) for the acceptance checklist.

    The delivery gate uses :func:`parse_prd_checklist` semantics; this helper
    additionally reports how many boxes are already checked so the UI can show
    a progress bar.
    """
    result = parse_prd_checklist(prd_text)
    if not result.section_found:
        return 0, 0
    total = len(result.unchecked_items)
    checked = sum(1 for _, text in result.unchecked_items if text.startswith("[x]"))
    # unchecked_items only contains unchecked items in the current helper, so
    # we re-scan the raw text for a more useful progress metric.
    checked = 0
    total = 0
    in_acceptance = False
    for line in prd_text.splitlines():
        stripped = line.strip()
        if stripped.startswith("## "):
            in_acceptance = bool(re.search(r"acceptance|验收", stripped, re.IGNORECASE))
            continue
        if in_acceptance and re.match(r"^- \[[ xX]\]", stripped):
            total += 1
            if re.match(r"^- \[[xX]\]", stripped):
                checked += 1
    return checked, total


def _build_dependencies(
    prd_path: str,
    delivery_decl: DeliveryDependencyDeclaration,
    marker: DependencyDeclaration | None,
    prd_path_to_issue_number: dict[str, int | None],
) -> tuple[BacklogDependency, ...]:
    """Convert a ``DeliveryDependencyDeclaration`` into backlog dependency edges.

    Args:
        prd_path: Source PRD path.
        delivery_decl: 交付依赖声明。
        marker: 正文中显式声明的任务依赖。
        prd_path_to_issue_number: Map of PRD relative paths to issue numbers.

    Returns:
        Frozen dependency edges for the PRD.
    """
    dependencies: list[BacklogDependency] = []
    marker_numbers = marker.issue_numbers if marker else ()
    for issue_number in dict.fromkeys((*delivery_decl.depends_on_issues, *marker_numbers)):
        dependencies.append(
            BacklogDependency(
                from_path=prd_path,
                to_path=f"#{issue_number}",
                kind=BacklogDependencyKind.ISSUE,
                detail=f"Issue #{issue_number}",
            )
        )
    # 扫描器没有来源授权上下文，合并为一个匿名占位，避免暴露来源和数量。
    if any(
        declaration.references or declaration.has_unsupported_references
        for declaration in (delivery_decl, marker)
        if declaration is not None
    ):
        dependencies.append(
            BacklogDependency(
                from_path=prd_path,
                to_path="受限前置",
                kind=BacklogDependencyKind.UNRESOLVED,
                detail="受限前置无法核实，请检查本机授权与依赖声明",
            )
        )
    for prd_ref in delivery_decl.depends_on_prds:
        resolved_path = _resolve_prd_ref(prd_ref, prd_path_to_issue_number)
        if resolved_path is None:
            dependencies.append(
                BacklogDependency(
                    from_path=prd_path,
                    to_path=prd_ref,
                    kind=BacklogDependencyKind.UNRESOLVED,
                    detail=f"无法解析 PRD 引用: {prd_ref}",
                )
            )
        else:
            dependencies.append(
                BacklogDependency(
                    from_path=prd_path,
                    to_path=resolved_path,
                    kind=BacklogDependencyKind.PRD,
                    detail=resolved_path,
                )
            )
    return tuple(dependencies)


def _resolve_prd_ref(prd_ref: str, prd_path_to_issue_number: dict[str, int | None]) -> str | None:
    """Resolve a PRD reference to a known relative PRD path.

    Accepts bare filenames or relative paths under ``tasks/pending/`` or
    ``tasks/archive/``.
    """
    ref_path = Path(prd_ref)
    ref_name = ref_path.name
    if prd_ref in prd_path_to_issue_number:
        return prd_ref
    if not ref_path.suffix and f"{prd_ref}.md" in prd_path_to_issue_number:
        return f"{prd_ref}.md"
    matching_paths = [
        known_path
        for known_path in prd_path_to_issue_number
        if Path(known_path).name == ref_name
        or (not ref_path.suffix and Path(known_path).stem == ref_name)
    ]
    return matching_paths[0] if len(matching_paths) == 1 else None


def scan_backlog_prds(
    repo_path: Path,
    *,
    include_archived: bool = False,
    dirs: Sequence[str] | None = None,
    delivery_client=None,
) -> BacklogScanResult:
    """扫描 PRD 文件并返回待办队列扫描结果。

    单条 PRD 的 ``Delivery Dependencies`` 解析失败时不会让整个扫描失败：
    该条会被跳过、记录 WARNING 日志，并进入返回结果中的 ``skipped`` 列表
    （含路径与原因），其余 PRD 照常返回。

    Args:
        repo_path: Repository root path.
        include_archived: Whether to include ``tasks/archive/`` PRDs.
        dirs: Optional explicit directories to scan.
        delivery_client: 仅后台扫描传入授权读取客户端。

    Returns:
        ``BacklogScanResult``：``prds`` 为成功解析的 ``BacklogPrd`` 列表；
        ``skipped`` 为被跳过的条目（路径 + 原因）。Issue numbers and state are
        left as parsed from the file; callers should resolve live GitHub state
        via :mod:`backlog_state_resolver`.
    """
    dependency_index_dirs = _resolve_prd_directories(repo_path, dirs)
    target_dirs = dependency_index_dirs
    if not include_archived:
        target_dirs = [d for d in dependency_index_dirs if "archive" not in d.name]

    # First pass: collect all PRD paths and issue numbers for dependency resolution.
    prd_path_to_issue_number: dict[str, int | None] = {}
    candidate_files: list[tuple[Path, Path]] = []
    for target_dir in dependency_index_dirs:
        for md_path in sorted(target_dir.glob("*.md")):
            if md_path.stem.casefold() == "readme":
                continue
            relative_path = md_path.relative_to(repo_path).as_posix()
            prd_path_to_issue_number[relative_path] = None
            if target_dir in target_dirs:
                candidate_files.append((target_dir, md_path))

    # Second pass: parse issue numbers so PRD refs can map to issue numbers later.
    for relative_path in prd_path_to_issue_number:
        md_path = repo_path / relative_path
        try:
            prd_text = md_path.read_text(encoding="utf-8")
        except OSError as exc:
            _logger.warning("Failed to read PRD %s: %s", md_path, exc)
            continue
        issue_url = _extract_issue_url(prd_text)
        if issue_url is not None:
            try:
                prd_path_to_issue_number[relative_path] = parse_issue_number(issue_url)
            except ValueError:
                _logger.warning("Invalid issue URL in %s: %s", relative_path, issue_url)

    # Third pass: build BacklogPrd objects.
    prds: list[BacklogPrd] = []
    skipped_prds: list[BacklogSkippedPrd] = []
    for target_dir, md_path in candidate_files:
        relative_path = md_path.relative_to(repo_path).as_posix()
        try:
            prd_text = md_path.read_text(encoding="utf-8")
        except OSError as exc:
            _logger.warning("Failed to read PRD %s: %s", md_path, exc)
            continue
        title = extract_title(prd_text, fallback_title=md_path.stem)
        issue_url = _extract_issue_url(prd_text)
        issue_number = prd_path_to_issue_number.get(relative_path)
        acceptance_checked, acceptance_total = _parse_acceptance_progress(prd_text)
        try:
            delivery_decl = parse_delivery_dependencies(prd_text)
        except ValueError as exc:
            # 单条脏数据只跳过该条并留痕，不让整个扫描端点瘫痪。
            skipped_prds.append(BacklogSkippedPrd(prd_path=relative_path, reason=str(exc)))
            _logger.warning("Skipping PRD %s: %s", relative_path, exc)
            continue
        dependencies = _build_dependencies(
            relative_path,
            delivery_decl,
            parse_dependency_marker(prd_text),
            prd_path_to_issue_number,
        )
        if delivery_client and any(edge.to_path == "受限前置" for edge in dependencies):
            from backend.core.use_cases.upstream_delivery import project_deliveries

            dependencies = project_deliveries(
                delivery_client, dependencies, delivery_decl, parse_dependency_marker(prd_text)
            )
        status = "archived" if "archive" in target_dir.name else "pending"
        updated_at = datetime.fromtimestamp(md_path.stat().st_mtime, tz=UTC).isoformat(
            timespec="seconds"
        )
        prds.append(
            BacklogPrd(
                prd_path=relative_path,
                title=title,
                status=status,
                priority=_extract_priority(md_path.name),
                issue_url=issue_url,
                issue_number=issue_number,
                state=BacklogPrdState.ARCHIVED
                if status == "archived"
                else BacklogPrdState.NOT_STARTED,
                acceptance_total=acceptance_total,
                acceptance_checked=acceptance_checked,
                delivery_dependencies=dependencies,
                updated_at=updated_at,
                block_reason=None,
                next_action=None,
            )
        )

    return BacklogScanResult(prds=prds, skipped=skipped_prds)
