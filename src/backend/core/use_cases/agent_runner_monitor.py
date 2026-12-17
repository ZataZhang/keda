"""Read-only Agent Runner monitoring use cases.

本模块是 Agent Runner 监控面板的核心业务逻辑：
- `build_overview`：按仓库汇总队列状态、最新 event 和异常计数。
- `build_issue_detail`：单个 Issue 的 label、PR 上下文、worktree 状态、event timeline、anomaly 和建议 CLI。
- `parse_event_timeline`：从 Issue comments 解析 kc:event marker 与 PR 后监督摘要。
- 异常检测规则：label_pr_mismatch、pr_dirty_in_review、dirty_worktree_mismatch、event_label_mismatch。

按照四层依赖方向，本模块属于 core/use_cases/，只依赖
``core/shared/interfaces`` 和 ``core/use_cases`` 内部的 helper，不导入
``backend.infrastructure`` 或 ``backend.engines``。这样
``api/`` 路由可以继续作为 thin adapter 委托到本模块。
"""

from __future__ import annotations

import logging
import re
from collections.abc import Iterable, Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from backend.core.shared.interfaces.agent_runner import (
    IGitHubClient,
    IProcessRunner,
)
from backend.core.shared.models.agent_runner import (
    AppConfig,
    IssueSummary,
    LabelConfig,
    PullRequestContext,
    ReviewEventMarker,
)
from backend.core.shared.models.pull_request_url import parse_pull_request_number
from backend.core.use_cases.agent_runner_queue_scan import collect_queue_issues
from backend.core.use_cases.agent_runner_claim_lease import latest_claim_record
from backend.core.use_cases.agent_runner_dependencies import parse_dependency_marker
from backend.core.use_cases.agent_runner_events import (
    parse_latest_event_marker,
    parse_latest_failure_summary,
)
from backend.core.use_cases.issue_workspace import (
    issue_branch_name,
    resolve_issue_branch,
)
from backend.core.use_cases.worktree_path_output import parse_worktree_path_stdout

if TYPE_CHECKING:
    from pathlib import Path

_logger = logging.getLogger(__name__)

QUEUE_LABELS: tuple[str, ...] = (
    "agent/ready",
    "agent/running",
    "agent/supervising",
    "agent/automated-review-passed",
    "agent/failed",
    "agent/blocked",
)


@dataclass(frozen=True)
class EventTimelineEntry:
    """Issue 事件时间线中的一条有序记录。

    Attributes:
        phase: 事件阶段。
        cycle: 事件所在阶段的周期编号。
        comment_index: 事件所在评论的输入顺序编号。
        action: 事件动作；未记录时为 ``None``。
        head_sha: 事件对应的 PR head；未记录时为 ``None``。
        pr_branch: 事件对应的 PR 分支；未记录时为 ``None``。
        checks_state: 事件记录的检查状态；未记录时为 ``None``。
        mergeable: PR 是否可合并；未记录时为 ``None``。
        raw_marker: 原始机器可读事件标记。
        summary: PR 后监督事件的人读摘要；其他事件为 ``None``。
    """

    phase: str
    cycle: int
    comment_index: int
    action: str | None = None
    head_sha: str | None = None
    pr_branch: str | None = None
    checks_state: str | None = None
    mergeable: bool | None = None
    raw_marker: str = ""
    summary: str | None = None


@dataclass(frozen=True)
class WorktreeStatus:
    """Read-only snapshot of a worktree's status."""

    exists: bool
    path: str = ""
    branch: str = ""
    head_sha: str = ""
    is_clean: bool = True
    dirty_files: tuple[str, ...] = ()


@dataclass(frozen=True)
class Anomaly:
    """A detected state inconsistency in the monitoring dashboard."""

    type: str
    severity: str
    message: str
    suggested_cli: tuple[str, ...] = ()


@dataclass(frozen=True)
class IssueMonitoringSnapshot:
    """Aggregated monitoring snapshot for a single Issue."""

    number: int
    title: str
    url: str
    labels: tuple[str, ...]
    state: str
    primary_label: str
    pr: dict | None
    worktree: WorktreeStatus
    timeline: tuple[EventTimelineEntry, ...]
    latest_event: ReviewEventMarker | None
    anomalies: tuple[Anomaly, ...]
    suggested_cli_commands: tuple[str, ...]
    has_anomaly: bool
    anomaly_types: tuple[str, ...]
    #: 最近一条可信认领的持有者 ``{host, machine_id, claim_started_at}``；
    #: 只在运行中 / 失败 / 阻塞状态读取，读不到时为 ``None``。
    dependency_issues: tuple[int, ...] = ()
    dependency_sequence: str | None = None
    label_colors: dict[str, str] = field(default_factory=dict, hash=False)
    claim_holder: dict | None = None
    #: 最近一条 ``## Agent Runner … Failed`` 评论的一行摘要；Issue 在其他机器上
    #: 失败时，本机运行账本没有记录，运行看板靠它显示失败原因。
    latest_failure_summary: str | None = None
    published_prd_url: str | None = None


@dataclass(frozen=True)
class RepositoryMonitoringOverview:
    """Aggregated monitoring overview for a single repository."""

    repo_id: str
    display_name: str
    enabled: bool
    base_branch: str
    remote: str
    health: dict
    queue_counts: dict[str, int]
    labels: dict[str, str]
    issues: tuple[IssueMonitoringSnapshot, ...]
    anomaly_count: int
    anomaly_summary: dict[str, int]
    #: 最近运行账本里出现、但已不在队列标签范围内的 Issue（典型是已关闭）。
    #: 只用于运行看板判定当前状态，不进入队列展示与异常统计。
    tracked_issues: tuple[IssueMonitoringSnapshot, ...] = ()
    scanned_at: str = ""
    sync_error: str | None = None


@dataclass(frozen=True)
class MonitoringResult:
    """Top-level result returned to the API layer."""

    repositories: tuple[RepositoryMonitoringOverview, ...]
    scanned_at: str = ""


@dataclass(frozen=True)
class AnomalyDetectionContext:
    """Inputs to the anomaly detection rules."""

    issue: IssueSummary
    labels: tuple[str, ...]
    primary_label: str
    pr_context: PullRequestContext | None
    worktree: WorktreeStatus
    latest_event: ReviewEventMarker | None
    config: AppConfig


# ─────────────────────────────────────────────────────────────────────────────
# Event timeline parsing
# ─────────────────────────────────────────────────────────────────────────────

_EVENT_MARKER_LINE_PATTERN = re.compile(
    r"<!--\s*kc:event\s+([^>]+?)\s*-->",
    re.DOTALL,
)
_SUPERVISOR_SUMMARY_PATTERN = re.compile(
    r"(?ms)^[ \t]*-[ \t]*Summary:[ \t]*(.*?)"
    r"(?=^[ \t]*-[ \t]*(?:Findings|Verification|Head SHA):|\Z)"
)


def _coerce_int(raw_value: str | None) -> int | None:
    """Parse a string into int, returning None on failure."""
    if raw_value is None:
        return None
    try:
        return int(raw_value)
    except (TypeError, ValueError):
        return None


def _coerce_bool(raw_value: str | None) -> bool | None:
    """Parse a true/false marker attribute, returning None on absence."""
    if raw_value is None:
        return None
    normalized = raw_value.strip().lower()
    if normalized == "true":
        return True
    if normalized == "false":
        return False
    return None


def _parse_marker_attributes(
    attributes_text: str,
) -> dict[str, str]:
    """Parse ``key=value`` pairs separated by whitespace from a marker body."""
    attributes: dict[str, str] = {}
    for attribute_match in re.finditer(r"([\w]+)=([^\s>]+)", attributes_text):
        attributes[attribute_match.group(1)] = attribute_match.group(2)
    return attributes


def parse_event_timeline(comments: Iterable[str]) -> list[EventTimelineEntry]:
    """Parse all kc:event markers from Issue comments, oldest first.

    Args:
        comments: Iterable of comment bodies in chronological order. Bodies
            that do not contain an ``kc:event`` marker are skipped.

    Returns:
        A list of :class:`EventTimelineEntry` ordered from oldest to newest.
        Comments may contain multiple markers; each is treated as its own
        timeline entry.
    """
    timeline: list[EventTimelineEntry] = []
    for comment_index, comment_body in enumerate(comments):
        if not comment_body:
            continue
        for marker_match in _EVENT_MARKER_LINE_PATTERN.finditer(comment_body):
            attributes = _parse_marker_attributes(marker_match.group(1))
            phase = attributes.get("phase")
            cycle = _coerce_int(attributes.get("cycle"))
            if phase is None or cycle is None:
                continue
            event_summary = None
            if phase == "post_pr_supervisor":
                next_marker_match = _EVENT_MARKER_LINE_PATTERN.search(
                    comment_body, marker_match.end()
                )
                event_body_end = (
                    next_marker_match.start()
                    if next_marker_match is not None
                    else len(comment_body)
                )
                event_comment_body = comment_body[marker_match.end() : event_body_end]
                summary_match = _SUPERVISOR_SUMMARY_PATTERN.search(event_comment_body)
                if summary_match is not None:
                    normalized_summary = " ".join(summary_match.group(1).split())
                    event_summary = normalized_summary or None
            timeline.append(
                EventTimelineEntry(
                    phase=phase,
                    cycle=cycle,
                    comment_index=comment_index,
                    action=attributes.get("action"),
                    head_sha=attributes.get("head"),
                    pr_branch=attributes.get("pr_branch"),
                    checks_state=attributes.get("checks_state"),
                    mergeable=_coerce_bool(attributes.get("mergeable")),
                    raw_marker=marker_match.group(0),
                    summary=event_summary,
                )
            )
    return timeline


# ─────────────────────────────────────────────────────────────────────────────
# Worktree inspection
# ─────────────────────────────────────────────────────────────────────────────


def _resolve_worktree_path_command(
    worktree_path_command: str,
    issue_number: int,
    *,
    issue_branch: str | None = None,
) -> list[str]:
    """Render and tokenize a worktree path_command template for an issue number."""
    from backend.core.use_cases.agent_runner_worktree_create import format_command

    try:
        return format_command(
            worktree_path_command,
            issue_number=issue_number,
            issue_branch=issue_branch,
        )
    except ValueError:
        rendered = worktree_path_command.replace("{issue_number}", str(issue_number))
        return [rendered]


def _read_worktree_status(
    *,
    worktree_path_command: str,
    issue_number: int,
    expected_branch: str | None,
    repo_path: Path,
    process_runner: IProcessRunner,
) -> WorktreeStatus:
    """Read a worktree's branch, HEAD SHA, and clean status for monitoring.

    Failures in any individual step degrade to "unknown" rather than raising,
    so a missing worktree does not break the whole monitoring view.
    """
    try:
        path_command = _resolve_worktree_path_command(
            worktree_path_command,
            issue_number,
            issue_branch=expected_branch,
        )
        path_result = process_runner.run(
            path_command,
            cwd=repo_path,
            check=False,
        )
    except Exception as exc:  # noqa: BLE001 - monitoring is best-effort.
        _logger.info("Worktree path lookup failed for Issue #%d: %s", issue_number, exc)
        return WorktreeStatus(exists=False)

    if path_result.return_code != 0 or not path_result.stdout.strip():
        return WorktreeStatus(exists=False)

    worktree_path = parse_worktree_path_stdout(path_result.stdout)
    if not worktree_path.exists():
        return WorktreeStatus(exists=False, path=str(worktree_path))

    base_status = WorktreeStatus(exists=True, path=str(worktree_path))
    try:
        branch_result = process_runner.run(
            ["git", "branch", "--show-current"],
            cwd=worktree_path,
            check=False,
        )
    except Exception as exc:  # noqa: BLE001
        _logger.info("Worktree branch lookup failed: %s", exc)
        return base_status
    if branch_result.return_code != 0:
        return base_status
    branch = branch_result.stdout.strip()
    if expected_branch and branch and branch != expected_branch:
        return WorktreeStatus(
            exists=True,
            path=str(worktree_path),
            branch=branch,
        )

    try:
        head_result = process_runner.run(
            ["git", "rev-parse", "HEAD"],
            cwd=worktree_path,
            check=False,
        )
    except Exception as exc:  # noqa: BLE001
        _logger.info("Worktree HEAD lookup failed: %s", exc)
        return WorktreeStatus(exists=True, path=str(worktree_path), branch=branch)
    head_sha = head_result.stdout.strip() if head_result.return_code == 0 else ""

    try:
        status_result = process_runner.run(
            ["git", "status", "--porcelain"],
            cwd=worktree_path,
            check=False,
        )
    except Exception as exc:  # noqa: BLE001
        _logger.info("Worktree status lookup failed: %s", exc)
        return WorktreeStatus(
            exists=True,
            path=str(worktree_path),
            branch=branch,
            head_sha=head_sha,
        )

    porcelain_lines = [line for line in (status_result.stdout or "").splitlines() if line]
    dirty_files: tuple[str, ...] = tuple(_parse_status_path(line) for line in porcelain_lines)
    return WorktreeStatus(
        exists=True,
        path=str(worktree_path),
        branch=branch,
        head_sha=head_sha,
        is_clean=not porcelain_lines,
        dirty_files=dirty_files,
    )


def _parse_status_path(porcelain_line: str) -> str:
    """Extract the changed path from a ``git status --porcelain`` line."""
    raw_path = porcelain_line[3:] if len(porcelain_line) > 3 else porcelain_line
    if " -> " in raw_path:
        return raw_path.split(" -> ", maxsplit=1)[1]
    return raw_path.strip()


# ─────────────────────────────────────────────────────────────────────────────
# Suggested CLI derivation
# ─────────────────────────────────────────────────────────────────────────────


def _derive_suggested_cli(
    *,
    issue_number: int,
    primary_label: str,
    has_pr: bool,
    pr_dirty: bool,
    worktree_dirty: bool,
    event_label_mismatch: bool,
) -> tuple[str, ...]:
    """Build a deduplicated list of recommended CLI recovery commands."""
    suggested: list[str] = []
    seen: set[str] = set()

    def _add(command: str) -> None:
        if command not in seen:
            suggested.append(command)
            seen.add(command)

    if has_pr and primary_label in {"agent/ready", "agent/running"}:
        _add("kc labels sync")
    if event_label_mismatch:
        _add("kc labels sync")
    if has_pr and primary_label not in {
        "agent/supervising",
        "agent/automated-review-passed",
        "agent/blocked",
        "agent/failed",
    }:
        _add("kc daemon status")
    if pr_dirty:
        _add("kc daemon status")
        _add("kc run --max-issues 1")
    if worktree_dirty and primary_label != "agent/running":
        _add("kc run --dry-run")
    if primary_label == "agent/failed":
        _add("kc run --dry-run")
    if primary_label == "agent/blocked":
        _add(f"kc blocked-continue --issue {issue_number}")
    if primary_label == "agent/ready":
        _add("kc run --dry-run")
    return tuple(suggested)


# ─────────────────────────────────────────────────────────────────────────────
# Anomaly detection
# ─────────────────────────────────────────────────────────────────────────────


def _phase_implies_label(phase: str, label_config: LabelConfig) -> str | None:
    """Map an kc:event phase to the label it implies.

    Returns ``None`` when the phase does not pin a label decision.
    """
    if phase == "claimed":
        return label_config.running
    if phase == "implementation_complete":
        return label_config.running
    if phase == "pre_pr_review":
        return label_config.running
    if phase == "draft_pr_created":
        return label_config.supervising
    if phase == "post_pr_supervisor":
        return label_config.supervising
    if phase == "post_pr_rework_requested":
        return label_config.running
    if phase == "rebase_repair_complete":
        return label_config.supervising
    return None


def detect_anomalies(context: AnomalyDetectionContext) -> tuple[Anomaly, ...]:
    """Return the list of monitoring anomalies for a single Issue.

    Args:
        context: Aggregated inputs (Issue, PR, worktree, latest event).

    Returns:
        A tuple of :class:`Anomaly` entries. Order is stable for tests.
    """
    anomalies: list[Anomaly] = []

    pr_context = context.pr_context
    label_config = context.config.labels
    post_pr_labels = (
        label_config.supervising,
        label_config.review,
        label_config.blocked,
        label_config.failed,
    )
    pr_dirty = bool(pr_context is not None and pr_context.mergeable is False)
    worktree_dirty = bool(context.worktree.exists and not context.worktree.is_clean)

    if (
        pr_context is not None
        and pr_context.is_draft is False
        and context.primary_label not in post_pr_labels
    ):
        pr_number = pr_context.number or _extract_pr_number(pr_context.pr_url)
        pr_name = f"PR #{pr_number}" if pr_number else "关联 PR"
        issue_label = (
            f"「运行中」（{label_config.running}）"
            if context.primary_label == label_config.running
            else f"「{context.primary_label or '无标签'}」"
        )
        anomalies.append(
            Anomaly(
                type="label_pr_mismatch",
                severity="warning",
                message=f"{pr_name} 已转为 Ready，Issue 当前标签仍为{issue_label}。",
            )
        )

    if context.primary_label == "agent/automated-review-passed" and pr_dirty:
        anomalies.append(
            Anomaly(
                type="pr_dirty_in_review",
                severity="error",
                message=("PR is dirty/conflicted while Issue is in review state."),
                suggested_cli=("kc daemon status", "kc run --max-issues 1"),
            )
        )

    if worktree_dirty and context.primary_label != "agent/running":
        anomalies.append(
            Anomaly(
                type="dirty_worktree_mismatch",
                severity="warning",
                message=("Worktree has uncommitted changes but Issue is not in running state."),
                suggested_cli=("kc run --dry-run", "git status"),
            )
        )

    if context.latest_event is not None and context.latest_event.phase:
        implied = _phase_implies_label(context.latest_event.phase, label_config)
        if (
            implied is not None
            and implied != context.primary_label
            and context.primary_label in post_pr_labels
        ):
            anomalies.append(
                Anomaly(
                    type="event_label_mismatch",
                    severity="warning",
                    message=("Latest event marker suggests a different state than current label."),
                    suggested_cli=("kc labels sync",),
                )
            )

    return tuple(anomalies)


# ─────────────────────────────────────────────────────────────────────────────
# PR context → monitoring dict
# ─────────────────────────────────────────────────────────────────────────────


def _pr_context_to_dict(pr_context: PullRequestContext | None) -> dict | None:
    """Convert a PR context dataclass into a JSON-serializable dict."""
    if pr_context is None:
        return None
    return {
        "number": pr_context.number or _extract_pr_number(pr_context.pr_url),
        "url": pr_context.pr_url,
        "is_draft": pr_context.is_draft,
        "branch": pr_context.branch,
        "head_sha": pr_context.head_sha,
        "base_sha": pr_context.base_sha,
        "mergeable": pr_context.mergeable,
        "checks_state": pr_context.checks_state,
        "checks_summary": list(pr_context.checks_summary),
    }


def _extract_pr_number(pr_url: str) -> int | None:
    """从 GitHub 或 Gitea Pull Request URL 取编号。"""
    return parse_pull_request_number(pr_url or "")


# ─────────────────────────────────────────────────────────────────────────────
# Single-issue snapshot
# ─────────────────────────────────────────────────────────────────────────────


#: 认领评论的检索片段，与 ``kc peers`` 和崩溃回收的读取口径一致。
_CLAIM_MARKER_NEEDLE = "<!-- kc:claim "


def _read_claim_holder(
    *,
    issue_number: int,
    primary_label: str,
    config_labels: LabelConfig,
    github_client: IGitHubClient,
) -> dict | None:
    """读取运行中 / 失败 / 阻塞 Issue 最近一条可信认领的持有者。

    只采信可信作者写的认领，避免任意评论者伪造执行机器。读取失败只丢这一个
    字段，不能进入扫描错误——那会让整仓快照被判为不完整。
    """
    if primary_label not in (
        config_labels.running,
        config_labels.supervising,
        config_labels.failed,
        config_labels.blocked,
    ):
        return None
    try:
        comment_records = github_client.list_issue_comment_records(
            issue_number,
            trusted_only=True,
            body_contains=_CLAIM_MARKER_NEEDLE,
        )
    except Exception as exc:  # noqa: BLE001 - 认领只是展示增强，失败降级为不显示。
        _logger.warning("Claim holder read failed for Issue #%d: %s", issue_number, exc)
        return None
    parsed_claim = latest_claim_record(list(comment_records or ()))
    if parsed_claim is None:
        return None
    claim_record, claim_detail, lease = parsed_claim
    return {
        "lease_updated_at": claim_record.updated_at.isoformat() if lease is not None else None,
        "lease_ttl_seconds": lease.ttl_seconds if lease is not None else None,
        "host": claim_detail.host,
        "machine_id": lease.machine_id if lease is not None else None,
        "claim_started_at": (
            claim_detail.started_at.isoformat() if claim_detail.started_at is not None else None
        ),
    }


def build_issue_snapshot(
    *,
    issue: IssueSummary,
    config: AppConfig,
    github_client: IGitHubClient,
    process_runner: IProcessRunner,
    repo_path: Path,
    comments: list[str] | None = None,
) -> IssueMonitoringSnapshot:
    """Build the monitoring snapshot for a single Issue.

    Reads only — never writes — to GitHub or the local worktree.
    """
    if comments is None:
        comments = github_client.list_issue_comments(issue.number)
    timeline = tuple(parse_event_timeline(comments))
    latest_event = parse_latest_event_marker(comments)
    pr_context = _lookup_pr_context(issue, github_client, comments)
    expected_branch = pr_context.branch if pr_context is not None else None
    if expected_branch is None:
        try:
            expected_branch = resolve_issue_branch(repo_path, issue)
        except ValueError as exc:
            _logger.info("Issue branch lookup failed for Issue #%d: %s", issue.number, exc)
    worktree = _read_worktree_status(
        worktree_path_command=config.worktree.path_command,
        issue_number=issue.number,
        expected_branch=expected_branch,
        repo_path=repo_path,
        process_runner=process_runner,
    )
    dependency_declaration = parse_dependency_marker(issue.body)
    primary_label = _resolve_primary_label(issue.labels, config.labels)

    anomaly_context = AnomalyDetectionContext(
        issue=issue,
        labels=issue.labels,
        primary_label=primary_label,
        pr_context=pr_context,
        worktree=worktree,
        latest_event=latest_event,
        config=config,
    )
    anomalies = detect_anomalies(anomaly_context)
    has_anomaly = bool(anomalies)

    from backend.core.use_cases.issue_prd_publication import published_prd_url

    return IssueMonitoringSnapshot(
        published_prd_url=published_prd_url(issue),
        number=issue.number,
        title=issue.title,
        url=issue.url,
        labels=issue.labels,
        state="open",
        primary_label=primary_label,
        pr=_pr_context_to_dict(pr_context),
        worktree=worktree,
        timeline=timeline,
        latest_event=latest_event,
        anomalies=anomalies,
        suggested_cli_commands=_derive_suggested_cli(
            issue_number=issue.number,
            primary_label=primary_label,
            has_pr=pr_context is not None,
            pr_dirty=bool(pr_context is not None and pr_context.mergeable is False),
            worktree_dirty=bool(worktree.exists and not worktree.is_clean),
            event_label_mismatch=any(
                anomaly.type == "event_label_mismatch" for anomaly in anomalies
            ),
        ),
        has_anomaly=has_anomaly,
        anomaly_types=tuple(anomaly.type for anomaly in anomalies),
        label_colors=issue.label_colors,
        dependency_issues=dependency_declaration.issue_numbers if dependency_declaration else (),
        dependency_sequence=dependency_declaration.sequence if dependency_declaration else None,
        claim_holder=_read_claim_holder(
            issue_number=issue.number,
            primary_label=primary_label,
            config_labels=config.labels,
            github_client=github_client,
        ),
        latest_failure_summary=parse_latest_failure_summary(comments, issue_number=issue.number),
    )


def _lookup_pr_context(
    issue: IssueSummary,
    github_client: IGitHubClient,
    comments: list[str] | None = None,
    *,
    require_success: bool = False,
) -> PullRequestContext | None:
    """查找关联 Issue 的开放 PR；开放 PR 不存在时回退到已合并 PR。"""
    if comments is None:
        if require_success:
            comments = github_client.list_issue_comments(issue.number, require_success=True)
        else:
            comments = github_client.list_issue_comments(issue.number)
    pr_branch = _extract_pr_branch_from_issue(
        issue, github_client, comments, require_success=require_success
    )
    if pr_branch is None:
        # 首轮在发布评论前断网/失败时，评论中尚无 PR Branch 记录，但 Draft PR 可能已创建；
        # 仅在已有评论活动且存在完整远端身份时回退按标准分支查询开放 PR，避免无谓消耗新工单配额。
        if not comments or not issue.url:
            return None
        fallback_branch = issue_branch_name(issue)
        if require_success:
            return github_client.get_pull_request_context(fallback_branch, require_success=True)
        return github_client.get_pull_request_context(fallback_branch)
    if require_success:
        pr_context = github_client.get_pull_request_context(pr_branch, require_success=True)
    else:
        pr_context = github_client.get_pull_request_context(pr_branch)
    if pr_context is not None:
        return pr_context
    if require_success:
        has_open_pr = github_client.find_open_pr_by_head(pr_branch, require_success=True)
    else:
        has_open_pr = github_client.find_open_pr_by_head(pr_branch)
    if has_open_pr:
        # 只记录 PR 存在，草稿状态保持未知。
        return PullRequestContext(
            pr_url="",
            branch=pr_branch,
            head_sha="",
            base_sha="",
            mergeable=None,
        )
    merged_pr_url = github_client.find_merged_pr_by_head(pr_branch, require_success=require_success)
    if not merged_pr_url:
        return None
    merged_pr_number = _extract_pr_number(merged_pr_url)
    if merged_pr_number is not None:
        merged_pr_context = github_client.get_pull_request_context_by_number(
            merged_pr_number, require_success=require_success
        )
        if merged_pr_context is not None:
            return merged_pr_context
    return PullRequestContext(
        pr_url=merged_pr_url,
        branch=pr_branch,
        head_sha="",
        base_sha="",
        mergeable=None,
        number=merged_pr_number,
        is_draft=False,
    )


def _extract_pr_branch_from_issue(
    issue: IssueSummary,
    github_client: IGitHubClient,
    comments: list[str] | None = None,
    *,
    require_success: bool = False,
) -> str | None:
    """解析与 Issue 关联的 PR 分支。"""
    if comments is None:
        if require_success:
            comments = github_client.list_issue_comments(issue.number, require_success=True)
        else:
            comments = github_client.list_issue_comments(issue.number)
    for comment_body in reversed(comments):
        marker = parse_latest_event_marker([comment_body])
        if marker is not None and marker.pr_branch:
            return marker.pr_branch
        for branch_pattern in (
            r"PR Branch:\s*`([^`]+)`",
            r"Branch:\s*`([^`]+)`",
        ):
            branch_match = re.search(branch_pattern, comment_body)
            if branch_match:
                return branch_match.group(1)
    return None


def _resolve_primary_label(
    labels: tuple[str, ...],
    config_labels: LabelConfig,
) -> str:
    """Return the single primary agent/* label, preferring order over config."""
    priority_order = (
        config_labels.running,
        config_labels.supervising,
        config_labels.review,
        config_labels.failed,
        config_labels.blocked,
        config_labels.ready,
    )
    for label in priority_order:
        if label in labels:
            return label
    for label in labels:
        if label.startswith("agent/"):
            return label
    return labels[0] if labels else ""


# ─────────────────────────────────────────────────────────────────────────────
# Repository overview
# ─────────────────────────────────────────────────────────────────────────────


def _check_gh_available(
    process_runner: IProcessRunner,
    cwd: Path,
) -> bool:
    """Return whether the GitHub CLI is available on PATH."""
    try:
        result = process_runner.run(["gh", "--version"], cwd=cwd, check=False)
    except Exception:  # noqa: BLE001
        return False
    return result.return_code == 0


def _check_repo_path_exists(repo_path: Path) -> bool:
    """Return whether the configured repo path exists on disk."""
    return repo_path.exists() and repo_path.is_dir()


def _check_publish_remote_exists(
    repo_path: Path,
    remote: str,
    process_runner: IProcessRunner,
) -> bool:
    """Return whether the configured publish remote is configured."""
    try:
        result = process_runner.run(
            ["git", "remote", "get-url", remote],
            cwd=repo_path,
            check=False,
        )
    except Exception:  # noqa: BLE001
        return False
    return result.return_code == 0 and bool(result.stdout.strip())


def _compute_queue_counts(
    issues: Iterable[IssueSummary],
    config: AppConfig,
) -> dict[str, int]:
    """Tally issues by their primary queue label."""
    counts: dict[str, int] = {
        config.labels.ready: 0,
        config.labels.running: 0,
        config.labels.supervising: 0,
        config.labels.review: 0,
        config.labels.failed: 0,
        config.labels.blocked: 0,
    }
    for issue in issues:
        primary = _resolve_primary_label(issue.labels, config.labels)
        if primary in counts:
            counts[primary] += 1
    return counts


def _now_iso() -> str:
    """Return a coarse ISO-8601 timestamp for ``scanned_at`` markers."""
    import datetime as _dt

    return _dt.datetime.now(_dt.UTC).isoformat(timespec="seconds")


def _minimal_issue_snapshot(
    issue: IssueSummary,
    config: AppConfig,
) -> IssueMonitoringSnapshot:
    """为队列外的历史 Issue 生成只含状态判定所需字段的最轻量快照。

    运行看板需要知道这些 Issue 当前是否已关闭；它们通常带着历史 agent 标签，
    若走完整 :func:`build_issue_snapshot` 会额外读取评论 / PR / worktree，
    并把这些历史标签误算成当前异常。这里只保留身份、标签与状态。
    """
    labels = tuple(issue.labels)
    dependency_declaration = parse_dependency_marker(issue.body)
    from backend.core.use_cases.issue_prd_publication import published_prd_url

    return IssueMonitoringSnapshot(
        published_prd_url=published_prd_url(issue),
        number=issue.number,
        title=issue.title,
        url=issue.url,
        labels=labels,
        state=issue.state,
        primary_label=_resolve_primary_label(labels, config.labels),
        pr=None,
        worktree=WorktreeStatus(exists=False),
        timeline=(),
        latest_event=None,
        anomalies=(),
        suggested_cli_commands=(),
        has_anomaly=False,
        anomaly_types=(),
        label_colors=issue.label_colors,
        dependency_issues=dependency_declaration.issue_numbers if dependency_declaration else (),
        dependency_sequence=dependency_declaration.sequence if dependency_declaration else None,
    )


def _collect_tracked_issues(
    *,
    github_client: IGitHubClient,
    tracked_issue_numbers: Sequence[int],
    excluded_numbers: set[int],
    config: AppConfig,
) -> list[IssueMonitoringSnapshot]:
    """读取运行账本中出现、但不在队列标签结果里的 Issue 当前状态。

    这一路只是给队列外的历史 Issue 补当前状态，属于旁路增强：单条读取失败
    （例如 Issue 已被删除、转移后 API 永久 404）只丢这一行，不能写进
    ``sync_error``——那会让整仓快照被判为不完整而停止刷新，一个早已消失的
    历史 Issue 就能冻住整仓看板。
    """
    snapshots: list[IssueMonitoringSnapshot] = []
    seen: set[int] = set(excluded_numbers)
    for issue_number in tracked_issue_numbers:
        if issue_number in seen:
            continue
        seen.add(issue_number)
        try:
            issue = github_client.get_issue(issue_number)
        except Exception as exc:  # noqa: BLE001 - 单个 Issue 读取失败只降级该行。
            _logger.warning("Tracked issue #%s read failed: %s", issue_number, exc)
            continue
        snapshots.append(_minimal_issue_snapshot(issue, config=config))
    return snapshots


def build_repository_overview(
    *,
    repo_id: str,
    display_name: str,
    enabled: bool,
    config: AppConfig,
    github_client: IGitHubClient,
    process_runner: IProcessRunner,
    repo_path: Path,
    tracked_issue_numbers: Sequence[int] = (),
) -> RepositoryMonitoringOverview:
    """Build a per-repository monitoring overview."""
    scan_errors: list[str] = []
    queue_issues = collect_queue_issues(
        config=config,
        github_client=github_client,
        scan_errors=scan_errors,
    )
    issue_snapshots: list[IssueMonitoringSnapshot] = []
    with ThreadPoolExecutor(max_workers=5) as executor:
        future_to_issue = {
            executor.submit(
                build_issue_snapshot,
                issue=issue,
                config=config,
                github_client=github_client,
                process_runner=process_runner,
                repo_path=repo_path,
            ): issue
            for issue in queue_issues
        }
        for future in as_completed(future_to_issue):
            issue = future_to_issue[future]
            try:
                snapshot = future.result()
            except Exception as exc:  # noqa: BLE001 - one bad Issue must not blank the page.
                _logger.warning("Failed to build snapshot for Issue #%d: %s", issue.number, exc)
                scan_errors.append(f"Issue #{issue.number}：{exc}")
                continue
            issue_snapshots.append(snapshot)

    tracked_snapshots = _collect_tracked_issues(
        github_client=github_client,
        tracked_issue_numbers=tracked_issue_numbers,
        excluded_numbers={issue.number for issue in queue_issues},
        config=config,
    )
    # 仅发布的需求没有工作流标签，其他机器也没有本机运行历史。
    known_numbers = {issue.number for issue in (*queue_issues, *tracked_snapshots)}
    try:
        for shared in github_client.list_issues_by_label("source/prd", limit=10000, state="open"):
            if (
                shared.number in known_numbers
                or "state=published queue_ready=false" not in shared.body
            ):
                continue
            observation = _minimal_issue_snapshot(shared, config)
            if observation.published_prd_url:
                tracked_snapshots.append(observation)
                known_numbers.add(shared.number)
    except Exception as exc:  # noqa: BLE001 - 补查失败不能丢弃已有队列观察。
        _logger.warning("读取共享需求失败：%s", exc)
    queue_counts = _compute_queue_counts(queue_issues, config)
    anomaly_count = sum(1 for snap in issue_snapshots if snap.has_anomaly)
    anomaly_summary: dict[str, int] = {"warning": 0, "error": 0}
    for snap in issue_snapshots:
        for anomaly in snap.anomalies:
            anomaly_summary[anomaly.severity] = anomaly_summary.get(anomaly.severity, 0) + 1

    health = {
        "gh_available": _check_gh_available(process_runner, repo_path),
        "repo_path_exists": _check_repo_path_exists(repo_path),
        "publish_remote_exists": _check_publish_remote_exists(
            repo_path, config.git.remote, process_runner
        ),
    }

    return RepositoryMonitoringOverview(
        repo_id=repo_id,
        display_name=display_name,
        enabled=enabled,
        base_branch=config.git.base_branch,
        remote=config.git.remote,
        health=health,
        queue_counts=queue_counts,
        labels={
            "ready": config.labels.ready,
            "running": config.labels.running,
            "supervising": config.labels.supervising,
            "review": config.labels.review,
            "failed": config.labels.failed,
            "blocked": config.labels.blocked,
        },
        issues=tuple(issue_snapshots),
        anomaly_count=anomaly_count,
        anomaly_summary=anomaly_summary,
        tracked_issues=tuple(tracked_snapshots),
        scanned_at=_now_iso(),
        sync_error="；".join(scan_errors) if scan_errors else None,
    )


def build_overview(
    *,
    repositories: Iterable,
    github_client_factory,
    process_runner: IProcessRunner,
    tracked_issue_numbers_by_repo: Mapping[str, Sequence[int]] | None = None,
) -> MonitoringResult:
    """Build the cross-repository monitoring overview.

    Args:
        repositories: Iterable of :class:`RepositoryRunContext` from
            :func:`backend.engines.agent_runner.factory.resolve_repository_targets`.
        github_client_factory: Callable accepting ``repo_path`` and returning
            a :class:`IGitHubClient` implementation.
        process_runner: Shared process runner.
        tracked_issue_numbers_by_repo: 运行账本中近期出现、但可能已不在队列标签
            范围内的 Issue 编号。用于给已关闭 / 已移出队列的 Issue 补当前状态，
            避免运行看板把它们误报成「状态未知」。

    Returns:
        A :class:`MonitoringResult` containing per-repository overviews.
    """
    repository_overviews: list[RepositoryMonitoringOverview] = []
    for repository_context in repositories:
        github_client = github_client_factory(repository_context.repo_path)
        try:
            overview = build_repository_overview(
                repo_id=repository_context.repo_id,
                display_name=repository_context.display_name,
                enabled=True,
                config=repository_context.config,
                github_client=github_client,
                process_runner=process_runner,
                repo_path=repository_context.repo_path,
                tracked_issue_numbers=(
                    tracked_issue_numbers_by_repo.get(repository_context.repo_id, ())
                    if tracked_issue_numbers_by_repo is not None
                    else ()
                ),
            )
        except Exception as exc:  # noqa: BLE001 - one bad repository must not blank the page.
            _logger.warning(
                "Failed to build overview for %s: %s",
                repository_context.repo_id,
                exc,
            )
            continue
        repository_overviews.append(overview)

    return MonitoringResult(
        repositories=tuple(repository_overviews),
        scanned_at=_now_iso(),
    )


__all__ = [
    "QUEUE_LABELS",
    "Anomaly",
    "AnomalyDetectionContext",
    "EventTimelineEntry",
    "IssueMonitoringSnapshot",
    "MonitoringResult",
    "RepositoryMonitoringOverview",
    "WorktreeStatus",
    "build_issue_snapshot",
    "build_overview",
    "build_repository_overview",
    "detect_anomalies",
    "parse_event_timeline",
]
