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


# 归档动作由 runner 独占，且这条规则必须**双向**表述：既禁止 agent 自己 ``git mv``
# 到 ``tasks/archive/``，也禁止任何人把 runner 已归档的 PRD 挪回 ``tasks/pending/``。
# 历史上只写了前半句，pre-PR reviewer 读到「不要归档 PRD」后，把 runner 在
# ``ensure_prd_delivery_ready`` 里合法完成的归档判成越权并回滚，紧接着推送前的
# ``assert_prd_archived_for_publish`` 又硬要求 PRD 位于 archive，两道门禁互相打架，
# reviewer 每轮来回搬运文件、永不收敛（实证：freshai Issue #99）。
# 归档只代表代码落地（prd skill Machine Contract v6）：人审空框与显式验证阻塞
# 都可随交付归档，执行器不得代勾或借此跳过后续验证与验收。
PRD_ARCHIVE_OWNERSHIP_RULE = (
    "During automated execution, archiving the PRD is the runner's job alone: "
    "never `git mv` it into `tasks/archive/` yourself, and once archived never "
    "move it back to `tasks/pending/` (reopening a PRD after a rejected human "
    "acceptance is a human decision). The runner archives the PRD when every "
    "executor-owned Acceptance Checklist item is resolved, or when the banner explicitly "
    "declares `⏸️ **验收状态**：验证阻塞` with open executor-owned items and the required "
    "Validation blocker / Validation follow-up fields. Archiving records code landing, "
    "not validation or human acceptance. Never tick `Human-Confirmed` items or unproven "
    "executor-owned items on anyone's behalf."
)

# 归档门禁（:func:`ensure_prd_delivery_ready`，执行循环 Phase 3）跑在 runner 自己的
# independent verifier（Phase 3.6）、PR 创建与评审**之前**，所以「等独立 verifier 全链
# PASS 后才归档」这类条目在被检查的那一刻永远无法成立：勾上是撒谎，不勾就被门禁打回，
# agent 只能在同一行上空转。实证：freshai Issue #111 连续 5 次 attempt 都失败在同一条
# `- [ ] 独立 verifier 对 rv-1～rv-6 全链证据 PASS 后才归档。`。因此必须给出明确出口——
# 尚未执行的门禁保留空框，按验证阻塞契约记录原因与后续动作。
RUNNER_OWNED_CHECKLIST_ITEM_RULE = (
    "An Acceptance Checklist item that waits on a runner-owned gate can never be ticked "
    "here: this archive check runs BEFORE the runner's independent verifier, PR creation "
    'and review, so an item such as "archive only after the independent verifier passes" '
    "is pending. Keep the original item unchecked, including mixed items with other "
    "deliverables. Complete all feasible work and record its evidence now. For a pending "
    "runner-owned gate, document the gate in Validation blocker and the concrete "
    "post-commit check in Validation follow-up. Never tick an item "
    "whose evidence you did not actually produce. Human-Confirmed items belong to a "
    "human: keep them `- [ ]`, never tick them and never rewrite them as `- [~]`. In the "
    "final review set the PRD's acceptance status banner by the formula — any "
    "executor-owned item still `- [ ]` → `⏸️ **验收状态**：验证阻塞` (validation_blocked) "
    "with non-empty Validation blocker and Validation follow-up fields; otherwise any "
    "Human-Confirmed item still `- [ ]` → `🧍 **验收状态**：待人工验收` (awaiting_human), "
    "none → `✅ **验收状态**：已验收` (accepted). The runner neither archives nor "
    "publishes a PRD whose banner disagrees with its checklist, and the blocked banner "
    "never skips the subsequent repository, RV, verifier, or merge gates."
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
