"""Issue comment event markers for agent runner audit trail."""

from __future__ import annotations

import re
from dataclasses import dataclass
from hashlib import sha256

from backend.core.shared.models.agent_runner import FailureType, ReviewEventMarker
from backend.core.shared.security.visible_text import redact_sensitive_values

_EVENT_MARKER_PATTERN = re.compile(
    r"<!--\s*kc:event\s+"
    r"version=(?P<version>\d+)\s+"
    r"phase=(?P<phase>[\w_]+)\s+"
    r"cycle=(?P<cycle>\d+)"
    r"(?:\s+head=(?P<head>[a-f0-9]+))?"
    r"(?:\s+base=(?P<base>[a-f0-9]+))?"
    r"(?:\s+pr_branch=(?P<pr_branch>[^\s>]+))?"
    r"(?:\s+action=(?P<action>[\w_]+))?"
    r"(?:\s+checks_state=(?P<checks_state>[^\s>]+))?"
    r"(?:\s+mergeable=(?P<mergeable>true|false))?"
    r"(?:\s+issue_comments_count=(?P<issue_comments_count>\d+))?"
    r"(?:\s+pr_comments_count=(?P<pr_comments_count>\d+))?"
    r"(?:\s+pr_number=(?P<pr_number>\d+))?"
    r"(?:\s+blocked_paths=(?P<blocked_paths>[^\s>]+))?"
    r"\s*-->"
)

_RECOVERY_HEADING_PATTERN = re.compile(
    r"# Agent Runner Issue #(\d+) 恢复报告[ \t]*\r?$", re.MULTILINE
)
_RECOVERY_STEP_PATTERN = re.compile(r"^- 失败步骤：`([\w-]+)` / `([\w-]+)`\s*$", re.MULTILINE)
_RECOVERY_DIAGNOSTIC_PATTERN = re.compile(r"^- 诊断：[ \t]*([^\r\n]+)", re.MULTILINE)
_PENDING_DRAFT_PATTERN = re.compile(
    r"^- `draft_pull_request_create` [^\r\n]+：`(pending|unknown|in_flight)`", re.MULTILINE
)
_FAILURE_HEADING_PATTERN = re.compile(
    r"##[ \t]+(Agent Runner\b[^\n]*\b(?:Failed|Blocked))[ \t]*$", re.MULTILINE
)
_FENCED_BLOCK_PATTERN = re.compile(r"```[^\n]*\n(.*?)```", re.DOTALL)
_ERROR_LINE_PATTERN = re.compile(r"^(?:error|fatal)\b|^\w+(?:Error|Exception)\b", re.IGNORECASE)
_FAILURE_SUMMARY_MAX_LENGTH = 300


_REWORK_COMPLETION_PHASES = {
    "implementation_complete",
    "draft_pr_created",
    "publish_recovered",
    "rebase_repair_complete",
    "post_pr_rework_superseded",
}


# 交接记录（recovery 耗尽时写到 Issue 上的那条失败上下文评论）的定位锚点。
# 沿用仓库既有的 ``kc:*`` 隐藏 marker 约定：它只是可确定性解析的键值元数据，
# 不是标签、不是状态枚举，也不参与任何门禁判定。
#
# ``checkpoint`` 刻意收得比 ``kc:event`` 的 ``head=`` 宽（不限 [a-f0-9]+）：marker
# 解析不出时下一轮会按"没有上一轮上下文"处理，也就悄悄退回到本功能要消除的"从零反推"。
# 定位能力比取值校验更重要，因此只要是单个非空白 token 就认。
_FAILURE_CONTEXT_MARKER_PATTERN = re.compile(
    r"<!--\s*kc:failure-context\s+"
    r"checkpoint=(?P<checkpoint>[^\s>]+)\s+"
    r"attempts=(?P<attempts>\d+)"
    r"(?:\s+verifier=(?P<verifier>[^\s>]+))?"
    r"(?:\s+evidence=(?P<evidence>[^\s>]+))?"
    r"\s*-->"
)


def format_failure_context_marker(
    *,
    checkpoint_sha: str | None,
    attempt_count: int,
    verifier_state: str,
    evidence_dir: str,
) -> str:
    """格式化交接记录用的隐藏 ``kc:failure-context`` marker。

    marker 只携带供下一轮定位与展示用的键值元数据，失败结论本身写在同一条评论的
    Markdown 正文里。``checkpoint_sha`` 为 ``None`` 表示本轮没有留下可安全推送的
    WIP 快照，此时渲染成 ``none`` 而不是省略该字段——读取侧要能分辨"确实没有快照"
    与"marker 不带这个键"。
    """
    marker_parts = [
        f"checkpoint={checkpoint_sha or 'none'}",
        f"attempts={attempt_count}",
        f"verifier={verifier_state}",
        f"evidence={evidence_dir}",
    ]
    return f"<!-- kc:failure-context {' '.join(marker_parts)} -->"


def has_failure_context_marker(comment_body: str) -> bool:
    """这条 Issue 评论是否是 recovery 耗尽时写下的交接记录。"""
    return _FAILURE_CONTEXT_MARKER_PATTERN.search(comment_body) is not None


def find_latest_failure_context_comment(comment_bodies: list[str]) -> str | None:
    """返回最近一条带 ``kc:failure-context`` marker 的 Issue 评论正文。

    latest-wins 与 :func:`parse_latest_event_marker` 同构：按时间倒序取第一条命中。
    只取一条是刻意的限量——Issue 上的历史评论既有噪音也有早已修复的旧失败，全量
    注入会稀释信号并撑爆 prompt 预算。无命中时返回 ``None``，调用方按"没有上一轮
    上下文"处理（fail-closed：不猜测、不伪造）。
    """
    for comment_body in reversed(comment_bodies):
        if has_failure_context_marker(comment_body):
            return comment_body
    return None


# Phase value written by Phase 0 ``process_deliberation_issues`` after it posts
# a structured clarifying-question list as an Issue comment. Paired with the
# ``cycle`` and ``issue_comments_count`` fields in the marker, it lets the
# daemon distinguish "AI has asked and is waiting for the user" from "user has
# replied and it's the AI's turn again".
DELIBERATION_QUESTION_PHASE = "deliberation_question_posted"


def _parse_event_marker(comment_body: str) -> ReviewEventMarker | None:
    """Parse the first kc:event marker from one Issue comment."""
    match = _EVENT_MARKER_PATTERN.search(comment_body)
    if not match:
        return None

    mergeable_raw = match.group("mergeable")
    mergeable = None
    if mergeable_raw == "true":
        mergeable = True
    elif mergeable_raw == "false":
        mergeable = False
    issue_comments_count_raw = match.group("issue_comments_count")
    pr_comments_count_raw = match.group("pr_comments_count")
    blocked_paths_raw = match.group("blocked_paths")
    blocked_paths: tuple[str, ...] = ()
    if blocked_paths_raw is not None:
        blocked_paths = tuple(path.strip() for path in blocked_paths_raw.split(",") if path.strip())
    return ReviewEventMarker(
        version=int(match.group("version")),
        phase=match.group("phase"),
        cycle=int(match.group("cycle")),
        head_sha=match.group("head"),
        base_sha=match.group("base"),
        pr_branch=match.group("pr_branch"),
        action=match.group("action"),
        pr_number=int(match.group("pr_number")) if match.group("pr_number") else None,
        checks_state=match.group("checks_state"),
        mergeable=mergeable,
        issue_comments_count=int(issue_comments_count_raw)
        if issue_comments_count_raw is not None
        else None,
        pr_comments_count=int(pr_comments_count_raw) if pr_comments_count_raw is not None else None,
        blocked_paths=blocked_paths,
    )


def parse_latest_event_marker(comments: list[str]) -> ReviewEventMarker | None:
    """Parse the latest kc:event marker from Issue comments."""
    for comment_body in reversed(comments):
        marker = _parse_event_marker(comment_body)
        if marker is not None:
            return marker
    return None


def needs_ci_recheck(
    marker: ReviewEventMarker | None, head_sha: str | None, checks_state: str | None
) -> bool:
    """判断当前提交是否需要接续成功后仍要求等待的监督。

    Args:
        marker: 最近一条有效事件。
        head_sha: 当前 PR 提交。
        checks_state: 当前检查聚合状态。

    Returns:
        同一提交的两次观测均成功且监督仍在等待时为真。
    """
    return bool(
        head_sha
        and marker
        and marker.phase == "post_pr_supervisor"
        and marker.action == "wait_for_checks"
        and marker.head_sha == head_sha
        and marker.checks_state == checks_state == "SUCCESS"
    )


def sanitize_recovery_diagnostic(diagnostic: str) -> str:
    """移除常见凭据形式并限制恢复报告中的诊断长度。

    Args:
        diagnostic: 写入报告或从历史评论取出的诊断。

    Returns:
        脱敏后的诊断文本。
    """
    sanitized = re.sub(
        r"(?i)(authorization:\s*bearer\s+|(?:gh[pousr]_|github_pat_))[A-Za-z0-9_./-]+",
        "[REDACTED]",
        diagnostic,
    )
    return sanitized[:1500]


def _recovery_summary(report_body: str) -> str | None:
    """只显示报告中的故障和待确认的发布步骤，省略操作键及恢复命令。"""
    step = _RECOVERY_STEP_PATTERN.search(report_body)
    diagnostic = _RECOVERY_DIAGNOSTIC_PATTERN.search(report_body)
    if not step or not diagnostic or not diagnostic.group(1).strip():
        return None
    category = step.group(2)
    detail = sanitize_recovery_diagnostic(diagnostic.group(1).strip())
    if _PENDING_DRAFT_PATTERN.search(report_body):
        if detail.startswith("Could not claim GitHub operation "):
            detail = "草稿 PR 创建操作未确认，请先核对分支差异和已有 PR。"
        else:
            detail = f"草稿 PR 创建操作未确认。{detail}"
    return f"{step.group(1)} / {category} · {detail}"[:_FAILURE_SUMMARY_MAX_LENGTH]


_RECONCILE_MARKER_PATTERN = re.compile(
    r'<!--\s*kc:reconcile\s+hash="(?P<hash>[0-9a-f]{8,64})"\s+seq="(?P<seq>\d+)"\s*-->'
)


def parse_reconcile_marker(comment_body: str) -> tuple[str, int] | None:
    """返回 comment 体内最后一个对账标记的 ``(hash, seq)``；无标记为 ``None``。"""
    last_match = None
    for last_match in _RECONCILE_MARKER_PATTERN.finditer(comment_body):
        pass
    if last_match is None:
        return None
    return last_match.group("hash"), int(last_match.group("seq"))


def is_attempt_count(summary: str | None) -> bool:
    """判断摘要是否仅含重试次数。"""
    return bool(re.fullmatch(r"Failed after \d+ attempts?\.?", (summary or "").strip()))


@dataclass(frozen=True)
class FailureDiagnostic:
    """同一条评论的展示摘要和失败分类，不授予执行权限。"""

    summary: str
    failure_type: str | None = None


def parse_latest_failure_summary(
    comments: list[str], *, issue_number: int | None = None
) -> str | None:
    """读取最近一轮的脱敏失败摘要。"""
    diagnostic = parse_latest_failure(comments, issue_number=issue_number)
    return diagnostic.summary if diagnostic else None


def parse_latest_failure(
    comments: list[str], *, issue_number: int | None = None
) -> FailureDiagnostic | None:
    """读取结构化诊断，旧版评论仅按历史格式提取展示信息。"""
    from backend.core.use_cases.agent_runner_reclaim import parse_claim_marker

    for comment_body in reversed(comments):
        stripped_body = (comment_body or "").lstrip()
        if stripped_body.startswith("## Agent Runner Claimed") or parse_claim_marker(stripped_body):
            return None
        if parse_reconcile_marker(stripped_body):
            result = re.search(
                r"^<!-- kc:reconcile-result v=1 disposition=([a-z-]+) remote_expired=([01]) -->$",
                stripped_body,
                re.MULTILINE,
            )
            if result:
                failed, expired = result[1] == "mark-failed", result[2] == "1"
            else:
                rows = stripped_body.splitlines()
                failed = "| Disposition | mark-failed |" in rows
                expired = "| Staleness detected by | remote_lease_expired |" in rows
            if not failed:
                return None
            return FailureDiagnostic(
                "执行中断，认领租约过期且自动恢复次数已用尽"
                if expired
                else "执行中断，失联对账判定失败",
                FailureType.STALE_ATTEMPT.value,
            )
        marker = re.match(r"[^\n]+\n+<!-- kc:failure v=1 type=(\w+) -->\n", stripped_body)
        if marker and marker[1] in {kind.value for kind in FailureType}:
            summary = _comment_summary(
                "## Agent Runner Failed\n" + stripped_body[marker.end() :], issue_number
            )
            return FailureDiagnostic(redact_sensitive_values(summary or marker[1]), marker[1])
        summary = _comment_summary(stripped_body, issue_number)
        if summary:
            return FailureDiagnostic(redact_sensitive_values(summary))
    return None


def _comment_summary(stripped_body: str, issue_number: int | None) -> str | None:
    """兼容历史 Markdown 正文，仅生成展示摘要。"""
    recovery_heading = _RECOVERY_HEADING_PATTERN.match(stripped_body)
    if recovery_heading and (
        issue_number is None or recovery_heading.group(1) == str(issue_number)
    ):
        summary = _recovery_summary(stripped_body)
        if summary:
            return summary
    heading_match = _FAILURE_HEADING_PATTERN.match(stripped_body)
    if heading_match is None:
        return None
    body_after_heading = stripped_body[heading_match.end() :]
    if heading_match.group(1).endswith("Blocked"):
        reason_match = re.search(
            r"^- Reason:[ \t]*(.*?)(?=^-[ \t]+|^##|\Z)",
            body_after_heading,
            re.MULTILINE | re.DOTALL,
        )
        if reason_match is not None and reason_match.group(1).strip():
            return reason_match.group(1).strip()[:_FAILURE_SUMMARY_MAX_LENGTH]
        return None
    fence_match = _FENCED_BLOCK_PATTERN.search(body_after_heading)
    detail_source = fence_match.group(1) if fence_match else body_after_heading
    detail_lines = [line.strip() for line in detail_source.splitlines() if line.strip()]
    if fence_match and is_attempt_count(detail_source):
        details = _FENCED_BLOCK_PATTERN.search(body_after_heading, fence_match.end())
        if details and not details.group().startswith("```bash"):
            for raw_line in reversed(details.group(1).splitlines()):
                error_line = re.sub(r"^E\s+", "", raw_line.strip())
                if re.match(r"^\w+(Error|Exception):", error_line):
                    detail_lines = [redact_sensitive_values(error_line)]
                    break
    failure_heading = heading_match.group(1)
    if not detail_lines:
        return failure_heading
    if fence_match is None:
        detail_line = detail_lines[0]
    else:
        validation_failure_line = next(
            (
                line
                for line in detail_lines
                if line.startswith("Realistic Validation re-execution failed")
            ),
            None,
        )
        detail_line = validation_failure_line or next(
            (line for line in reversed(detail_lines) if _ERROR_LINE_PATTERN.search(line)),
            detail_lines[-1],
        )
    return f"{failure_heading}: {detail_line}"[:_FAILURE_SUMMARY_MAX_LENGTH]


def extract_pr_branch_from_comments(comment_bodies: list[str]) -> str | None:
    """从 Issue 评论里提取最近出现的 PR branch。"""
    for comment_body in reversed(comment_bodies):
        marker = parse_latest_event_marker([comment_body])
        if marker is not None and marker.pr_branch:
            return marker.pr_branch

        for pattern in (r"PR Branch:\s*`([^`]+)`", r"Branch:\s*`([^`]+)`"):
            match = re.search(pattern, comment_body)
            if match:
                return match.group(1)
    return None


def iter_event_markers(comments: list[str]) -> list[ReviewEventMarker]:
    """Return every parsed kc:event marker in chronological order.

    供派生视图统计轮次等场景使用（例如按 ``post_pr_rework_requested`` +
    ``action=repair_pr_branch`` 计数 CI 修复轮数）；不做去重、不做 latest-wins。
    """
    markers: list[ReviewEventMarker] = []
    for comment_body in comments:
        marker = _parse_event_marker(comment_body)
        if marker is not None:
            markers.append(marker)
    return markers


def parse_latest_event_marker_for_phases(
    comments: list[str],
    phases: set[str],
) -> ReviewEventMarker | None:
    """Parse the latest kc:event marker whose phase is in ``phases``.

    Used by gates that need the most recent event of a specific kind (for
    example deduplicating ``validation_passed`` audit comments) without
    being masked by unrelated later markers.
    """
    for comment_body in reversed(comments):
        marker = _parse_event_marker(comment_body)
        if marker is not None and marker.phase in phases:
            return marker
    return None


def parse_latest_pending_rework_marker(
    comments: list[str],
) -> ReviewEventMarker | None:
    """Parse the latest unconsumed post-PR rework marker from Issue comments.

    A rework request remains pending until a later lifecycle marker proves that
    the runner moved past it. Normal observer markers such as
    ``post_pr_supervisor`` must not hide a pending repair request.
    """
    rework_has_later_completion = False
    for comment_body in reversed(comments):
        marker = _parse_event_marker(comment_body)
        if marker is None:
            continue
        if marker.phase == "post_pr_rework_requested":
            if rework_has_later_completion:
                return None
            return marker
        if marker.phase in _REWORK_COMPLETION_PHASES:
            rework_has_later_completion = True
    return None


def rework_request_key(marker: ReviewEventMarker) -> str:
    """为返工请求生成与执行结果无关的稳定标识。"""
    request_marker = format_event_marker(
        phase=marker.phase,
        cycle=marker.cycle,
        head_sha=marker.head_sha,
        pr_branch=marker.pr_branch,
        action=marker.action,
    )
    return sha256(request_marker.encode("utf-8")).hexdigest()


def format_event_marker(
    *,
    phase: str,
    cycle: int,
    head_sha: str | None = None,
    base_sha: str | None = None,
    pr_branch: str | None = None,
    action: str | None = None,
    checks_state: str | None = None,
    mergeable: bool | None = None,
    issue_comments_count: int | None = None,
    pr_comments_count: int | None = None,
    pr_number: int | None = None,
    blocked_paths: tuple[str, ...] = (),
) -> str:
    """Format a hidden kc:event marker for Issue comments."""
    parts = [
        "version=1",
        f"phase={phase}",
        f"cycle={cycle}",
    ]
    if head_sha:
        parts.append(f"head={head_sha}")
    if base_sha:
        parts.append(f"base={base_sha}")
    if pr_branch:
        parts.append(f"pr_branch={pr_branch}")
    if action:
        parts.append(f"action={action}")
    if checks_state is not None:
        parts.append(f"checks_state={checks_state}")
    if mergeable is not None:
        parts.append(f"mergeable={'true' if mergeable else 'false'}")
    if issue_comments_count is not None:
        parts.append(f"issue_comments_count={issue_comments_count}")
    if pr_comments_count is not None:
        parts.append(f"pr_comments_count={pr_comments_count}")
    if pr_number:
        parts.append(f"pr_number={pr_number}")
    if blocked_paths:
        parts.append(f"blocked_paths={','.join(blocked_paths)}")
    return f"<!-- kc:event {' '.join(parts)} -->"
