"""Post-PR supervisor 使用的评论正文与冲突解决提示词。"""

from __future__ import annotations

from typing import Literal

from backend.core.shared.models.agent_runner import IssueSummary
from backend.core.use_cases.agent_runner_events import format_event_marker


SUPERVISOR_CHECKS_RULES = (
    "Checks decision rules:",
    "- GitHub Checks summary lists failures or pending checks only. SUCCESS with "
    "an empty summary is normal: the rollup has entries and none are failing "
    "or pending. Do not wait solely for successful jobs to appear in this list. "
    "Skipped checks can also be green. If a specific job must actually have run, "
    "verify its conclusion for this Head SHA before claiming it ran. An unknown "
    "aggregate with an empty summary provides no evidence of success.",
    "- `Checks state` and `Checks summary` above are raw observations, not "
    "action instructions. Decide the next action yourself from the evidence "
    "and the PRD acceptance requirements.",
    "- Distinguish three situations from the checks evidence: (a) checks "
    "that actually executed and failed (the summary shows the failing "
    "check name with its conclusion), (b) workflows/jobs that never ran "
    "or are unavailable (billing limits, runner or service outage), and "
    "(c) insufficient information to tell whether anything executed.",
    "- For (a) with clear failure evidence, you may return "
    "repair_pr_branch and describe the concrete failure.",
    "- For (b), a red aggregate state alone is not a code failure: do not "
    "request blind code repairs solely because of it. If local "
    "verification, existing review evidence, and the PRD's acceptance "
    "requirements do not make this remote CI gate a hard acceptance item, "
    "you may return approve_for_human_review, and your summary must "
    "explicitly state that the remote CI did not run and is unverified.",
    "- For (c) — including when `Checks state` is `PENDING` or jobs are still "
    "`QUEUED`/`IN_PROGRESS` — say explicitly that the evidence is insufficient; "
    "never assume jobs ran or succeeded. Choose `wait_for_checks` (without "
    "consuming a repair attempt) or `request_human_input` according to whether "
    "the PRD requires this remote gate.",
    "- Read the canonical PRD's Realistic Validation Plan. When an item is "
    "marked required for acceptance and its `real_entry` / `mock_boundary` "
    "define an executable path, missing, stubbed, stale, or unpublished "
    "evidence is an actionable repair. Return `repair_pr_branch` with the "
    "concrete work needed to run that path and publish evidence; do not ask "
    "the user to choose between completing the written requirement and "
    "accepting weaker evidence.",
    "- Reserve `request_human_input` for a genuine unresolved product or "
    "acceptance decision, contradictory requirements, or a required external "
    "credential/permission that the runner actually cannot use. A missing "
    "test, screenshot, tree binding, or runner-owned evidence publication is "
    "not by itself a human decision.",
    "- If the Issue carries `prd-auto-merge`, that label authorizes the "
    "Issue-scoped merge path, skips only the independent verifier, and lets "
    "the merge queue bypass the PRD `Human-Confirmed` hold. It does not waive "
    "required Realistic Validation evidence, repository verification, PR "
    "checks, or branch protection.",
    "- When the only failed check is `Realistic Validation sign-off` and the "
    "automation context says both the merge queue and auto sign-off are "
    "enabled, do not request a human to tick the PR-body checklist. The merge "
    "queue completes that checklist after repository verification; this "
    "never substitutes for running or reviewing required validation evidence.",
    "- Treat `Checks state`, `Checks summary`, and `Verification results` above as the "
    "source of truth for `Head SHA`; do not return `repair_pr_branch` solely because a "
    "PR body, handoff checklist, or doc cites an earlier SHA or pre-commit status.",
    "- Never describe unexecuted or unverified CI as passed, verified, or "
    "acceptance-complete; approve_for_human_review only means entering "
    "human review and never implies acceptance, auto-merge, or archive "
    "eligibility.",
)


def build_supervisor_result_comment(
    *,
    action: str,
    supervisor: str,
    summary: str,
    findings_counts: dict[str, int],
    verification_status: str,
    head_sha: str | None,
    cycle: int,
    base_sha: str | None = None,
    checks_state: str | None = None,
    mergeable: bool | None = None,
    issue_comments_count: int | None = None,
    pr_comments_count: int | None = None,
    pr_number: int | None = None,
) -> str:
    """构造一次 post-PR supervisor 决策的 Issue 评论。

    Args:
        action: supervisor 选择的动作。
        supervisor: 执行审查的 agent 名称。
        summary: 决策摘要。
        findings_counts: 按严重级别统计的 finding 数量。
        verification_status: 本轮验证状态。
        head_sha: 审查时的 PR head。
        cycle: supervisor 周期编号。
        base_sha: 审查时的 PR base。
        checks_state: GitHub checks 的聚合状态。
        mergeable: GitHub 对 PR 可合并性的判断。
        issue_comments_count: Issue 评论游标。
        pr_comments_count: PR 评论游标。
        pr_number: 等待确认时绑定的原 PR 编号。

    Returns:
        带有机器可读事件 marker 和人类可读摘要的评论正文。
    """
    marker = format_event_marker(
        phase="post_pr_supervisor",
        cycle=cycle,
        head_sha=head_sha,
        base_sha=base_sha,
        action=action,
        checks_state=checks_state,
        mergeable=mergeable,
        issue_comments_count=issue_comments_count,
        pr_comments_count=pr_comments_count,
        pr_number=pr_number,
    )
    high = findings_counts.get("high", 0)
    medium = findings_counts.get("medium", 0)
    low = findings_counts.get("low", 0)
    return "\n".join(
        [
            marker,
            "",
            "## Agent Runner Post-PR Supervisor",
            "",
            f"- Action: {action}",
            f"- Supervisor: {supervisor}",
            f"- Summary: {summary}",
            f"- Findings: {high} high, {medium} medium, {low} low",
            f"- Verification: {verification_status or 'unknown'}",
            f"- Head SHA: `{head_sha or 'N/A'}`",
        ]
    )


def build_rework_intent_comment(
    *,
    action: str,
    pr_branch: str,
    head_sha: str,
    execution_owner: Literal["runner", "supervisor"] = "runner",
) -> str:
    """构造 post-PR 返工意图评论。

    Args:
        action: 返工动作。
        pr_branch: 目标 PR 分支。
        head_sha: 请求返工时的 PR head。
        execution_owner: 负责执行返工的生命周期阶段。

    Returns:
        带有机器可读 marker 和执行者说明的评论正文。
    """
    marker = format_event_marker(
        phase="post_pr_rework_requested",
        cycle=1,
        head_sha=head_sha,
        pr_branch=pr_branch,
        action=action,
    )
    owner_note = (
        "- The supervisor will run this repair while the Issue stays in `agent/supervising`."
        if execution_owner == "supervisor"
        else "- A runner will pick this up on the next `kc run` pass."
    )
    return "\n".join(
        [
            marker,
            "",
            "## Agent Runner Post-PR Rework Requested",
            "",
            f"- Action: {action}",
            f"- PR Branch: `{pr_branch}`",
            f"- Head SHA: `{head_sha}`",
            owner_note,
        ]
    )


def build_rework_superseded_comment(
    *,
    action: str | None,
    pr_branch: str | None,
    requested_head: str | None,
    current_head: str | None,
) -> str:
    """记录无法安全续跑的返工请求及当前 PR 状态。

    Args:
        action: 原返工动作。
        pr_branch: 目标 PR 分支（若可识别）。
        requested_head: 返工请求绑定的 head。
        current_head: 当前 PR head。

    Returns:
        带有 superseded marker 的 Issue 评论正文。
    """
    marker = format_event_marker(
        phase="post_pr_rework_superseded",
        cycle=1,
        head_sha=current_head,
        pr_branch=pr_branch,
        action=action,
    )
    return "\n".join(
        [
            marker,
            "",
            "## Agent Runner Post-PR Rework Superseded",
            "",
            "The pending repair request could not be safely resumed and was not executed.",
            f"- Action: {action or 'unknown'}",
            f"- PR Branch: `{pr_branch}`" if pr_branch else "- PR Branch unavailable",
            f"- Requested Head: `{requested_head or 'unknown'}`",
            f"- Current Head: `{current_head or 'unknown'}`",
            "- The supervisor will review the current PR context.",
        ]
    )


def build_rebase_repair_complete_comment(
    *,
    action: str,
    head_sha: str,
    verification_passed: bool,
    rework_request_key: str | None = None,
) -> str:
    """构造 rebase 或 repair 完成后的 Issue 评论。

    Args:
        action: 已完成的动作。
        head_sha: 操作后的 PR head。
        verification_passed: 本地验证是否通过。
        rework_request_key: 对应返工请求的稳定标识。

    Returns:
        带有完成 marker 和验证状态的评论正文。
    """
    marker = format_event_marker(
        phase="rebase_repair_complete",
        cycle=1,
        head_sha=head_sha,
    )
    return "\n".join(
        [
            marker,
            "",
            "## Agent Runner Rebase/Repair Complete",
            "",
            f"- Action: {action}",
            f"- Head SHA: `{head_sha}`",
            f"- Verification: {'passed' if verification_passed else 'failed'}",
            *(
                [f"<!-- kc:rework-completion request={rework_request_key} -->"]
                if rework_request_key
                else []
            ),
        ]
    )


def build_conflict_resolution_prompt(
    issue: IssueSummary,
    pr_branch: str,
    expected_head: str,
    conflicted_files: list[str],
) -> str:
    """构造供 agent 解决 PR 分支 rebase 冲突的提示词。

    Args:
        issue: 关联 Issue。
        pr_branch: 发生冲突的 PR 分支。
        expected_head: 执行 rebase 前预期的 head。
        conflicted_files: Git 标记的冲突文件路径。

    Returns:
        限定操作范围并要求提交请求文件的 agent 提示词。
    """
    files_text = "\n".join(f"- {file_path}" for file_path in conflicted_files) or "(none)"
    return "\n".join(
        [
            f"Resolve rebase conflicts for Issue #{issue.number}: {issue.title}",
            "",
            f"Issue URL: {issue.url}",
            f"PR Branch: `{pr_branch}`",
            f"Expected HEAD: `{expected_head}`",
            "",
            "The rebase onto the remote base branch encountered conflicts in these files:",
            files_text,
            "",
            "Resolve all conflicts and request a commit.",
            "- Only modify conflicted files inside the current worktree.",
            "- Do not switch branches, push, or abort the rebase.",
            "- Do not run `git add` or `git commit`; the runner handles staging.",
            "- After resolving conflicts, write `.agent-runner/commit-request.json` "
            "as JSON with `commit_message`.",
        ]
    )
