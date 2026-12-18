"""实现提示词与人审交接内容。"""

from __future__ import annotations

import re
from pathlib import Path

from backend.core.use_cases.prd_content_reader import (
    PrdContentError,
    resolve_prd_content_reference_path,
)

from backend.core.shared.models.agent_runner import IssueSummary

_DRAFT_PR_SUMMARY_RELPATH = ".kedacode/draft-pr-summary.md"


RECOVERY_CHECKLIST = (
    "Recovery checklist:",
    "- [ ] Prioritize the latest failed check. Break the proposed next actions into "
    "individual tasks and verify each against the current worktree and effective settings.",
    "- [ ] Re-run the failing check. For external dependencies, distinguish local client "
    "setup from service availability and verify the configured endpoint without secrets.",
    "- [ ] Report each task's outcome, fresh evidence and remaining blockers. "
    "Mark unverified earlier diagnoses as unknown.",
)


def extract_prd_path(issue_body: str) -> str | None:
    """从 Issue 正文提取规范的相对 PRD 路径。"""
    for match in re.finditer(
        r"(?:^|\n)\s*(?:[-*]\s+)?PRD path:\s*`([^`]+)`",
        issue_body,
    ):
        prd_path = match.group(1).strip()
        if prd_path and "/" in prd_path and not any(char.isspace() for char in prd_path):
            return prd_path
    return None


def resolve_runner_prd_reference(worktree: Path, reference: str) -> str:
    """解析执行工作树的 PRD 引用，兼容仓库自定义目录。

    Args:
        worktree: 当前工作树。
        reference: Issue 中的原始路径。

    Returns:
        可在工作树内读取的相对路径，缺少文件时保留原指针。

    Raises:
        ValueError: 路径越界或不安全。
    """
    candidate = Path(reference)
    if candidate.is_absolute() or ".." in candidate.parts:
        raise ValueError("PRD 引用必须是仓库内的相对路径")
    if not (worktree / candidate).resolve().is_relative_to(worktree.resolve()):
        raise ValueError("PRD 引用超出当前工作树")
    if candidate.parts[:2] == ("tasks", "pending") and candidate.suffix == ".md":
        try:
            return resolve_prd_content_reference_path(worktree, reference)
        except PrdContentError as exc:
            raise ValueError(str(exc)) from exc
    return reference


def no_change_closeout_rules(issue: IssueSummary) -> tuple[str, ...]:
    """提供普通 Issue 在明确授权下的无改动收尾指引。

    Args:
        issue: 本轮执行的工单。

    Returns:
        可追加到执行或恢复提示的规则，PRD 任务返回空元组。
    """
    if extract_prd_path(issue.body) is not None:
        return ()
    return (
        "No-change completion: Re-read this Issue. Only if it explicitly authorizes closing "
        "without changes, all required checks are complete, the worktree is clean and "
        "no work remains to publish, follow these steps instead of the default handoff: "
        "Record the scope, evidence and limitations on this Issue, close it and read it back "
        "to confirm CLOSED. Skip the local review checklist, commit request and PR summary. "
        "Otherwise complete the requested work or report the blocker and leave the Issue open. "
        "Never invent changes to satisfy a retry.",
    )


def build_human_review_prompt_line(issue: IssueSummary, *, evidence_dir: str) -> str:
    """为无 PRD 的普通 Issue 构造人审页交付指令。"""
    if extract_prd_path(issue.body) is not None:
        return ""
    return (
        "Human review handoff for this plain Issue: follow the Issue's explicit "
        "delivery requirements. This review page is a default "
        "handoff format; if it conflicts with those requirements, follow the "
        "Issue's requested format instead. Otherwise, before requesting the final "
        f"commit, write `{evidence_dir}/human-review-checklist.md`. "
        "Keep it short and self-contained: state the human decision, Issue URL, "
        "what changed, key evidence with links or relative file names, commands "
        "actually run and their results, what remains unverified, the next human "
        "action, and the Issue closing condition. Omit mutable pre-commit/live "
        "GitHub state (Head SHA, 'pending local commit'/'not yet pushed', live "
        "PR/CI check status) because it becomes stale on commit. Link to full "
        "logs instead of copying them. Do not manufacture screenshots or video "
        "for backend/CI-only work. This page is a review aid, not an extra "
        "acceptance gate."
    )


def _draft_pr_summary_instruction(*, include_browser_smoke: bool) -> str:
    """构造实现与修复阶段共用的 Draft PR 摘要交接提示。"""
    instruction_lines = [
        "Draft PR summary handoff:",
        f"Before requesting the runner commit, write `{_DRAFT_PR_SUMMARY_RELPATH}` as UTF-8 Markdown.",
        "Use `# <concise English PR title>` as the first line, then the sections `Summary`, `Validation`, `Risk`, and `Reviewer Notes`.",
        "Describe the reason for the change, key design choices, checks actually run and their outcomes, and anything a reviewer should inspect.",
        "This is ignored runner metadata used directly for Draft PR publication; do not add it to the commit request or copy credentials into it.",
    ]
    if include_browser_smoke:
        instruction_lines.extend(
            (
                "For this plain Issue without a PRD, if your changes affect routes, authentication, or page behavior, no browser E2E validation is already configured, and `kc browser` is available, run a minimal smoke check from the real page entry point.",
                "Record the route, actions, and observed result in the summary; if the browser is unavailable, say that the real-entry smoke check was not run.",
            )
        )
    return "\n".join(instruction_lines)
