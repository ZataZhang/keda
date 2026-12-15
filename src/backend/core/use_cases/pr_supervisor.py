"""Post-PR supervisor cycle for agent runner."""

from __future__ import annotations

import json
import logging
import re
import subprocess
import time
from dataclasses import replace
from pathlib import Path

from backend.core.shared.interfaces.agent_runner import IGitHubClient, IProcessRunner
from backend.core.shared.models.agent_runner import (
    AppConfig,
    CommandResult,
    FindingDetail,
    IssueSummary,
    PullRequestContext,
    SupervisorActionResult,
)
from backend.core.shared.models.pull_request_url import parse_pull_request_number
from backend.core.use_cases.invocation_node import runner_step
from backend.core.use_cases.agent_candidate_fallback import build_agent_candidates
from backend.core.use_cases.agent_runner_merge_authorization import (
    issue_carries_prd_auto_merge_label,
)
from backend.core.use_cases.agent_runner_commit import (
    read_commit_request,
    remove_commit_request,
)
from backend.core.use_cases.agent_runner_git import has_rebase_metadata
from backend.core.use_cases.agent_runner_feedback import build_recovery_prompt
from backend.core.use_cases.agent_runner_validation import resolve_issue_evidence_relpath
from backend.core.use_cases.agent_runner_failure import (
    format_recovery_failure_summary,
    is_provider_capacity_failure,
)

# pr_supervisor_diff.py 负责 diff 分层，pr_supervisor_findings.py 负责跨 cycle finding。
from backend.core.use_cases.pr_supervisor_diff import _build_layered_diff
from backend.core.use_cases.pr_supervisor_findings import (
    _build_previous_findings_section,
    _extract_supervisor_findings,
    _load_previous_findings,
    _persist_findings,
)
from backend.core.use_cases.pr_supervisor_messages import (
    build_conflict_resolution_prompt,
    build_supervisor_result_comment,
)
from backend.core.use_cases.pr_supervisor_crash import SupervisorCrashStats
from backend.core.use_cases.pr_supervisor_repair import execute_repair
from backend.core.use_cases.agent_invocation_tracing import (
    PHASE_SUPERVISOR,
    RETRY_REASON_EXECUTOR_FALLBACK,
    RETRY_REASON_TRANSIENT,
    link_next_invocation,
)
from backend.core.use_cases.run_agent_once import drop_model_selection_for_agent
from backend.core.use_cases.agent_runner_verification_recovery import (
    ensure_verification_passed_with_recovery,
)
from backend.core.use_cases.agent_review import ReviewerDecision, parse_reviewer_decision
from backend.core.shared.models.agent_model_preset import ModelSelection
from backend.core.use_cases.agent_runner_git_recovery import (
    GitRefMutationRequest,
    mutate_git_ref_with_recovery,
)
from backend.core.use_cases.run_agent_once import (
    extract_agent_response_text,
    get_current_branch,
    get_head_sha,
    has_changes,
    run_agent_with_prompt,
    run_verification,
    validate_safe_changes,
)

_logger = logging.getLogger(__name__)

# 保持既有导入路径兼容，实际实现按职责拆至 repair 子模块。
__all__ = ["execute_repair"]


def _normalize_rebase_target_name(raw: str | None) -> str | None:
    """Normalize a raw rebase target branch name from Git metadata.

    Returns None for None or empty/whitespace-only strings.
    Strips leading "refs/heads/" prefix and surrounding whitespace.
    """
    if raw is None:
        return None
    cleaned = raw.strip()
    if not cleaned:
        return None
    prefix = "refs/heads/"
    if cleaned.startswith(prefix):
        cleaned = cleaned[len(prefix) :]
    cleaned = cleaned.strip()
    return cleaned if cleaned else None


def _read_active_rebase_target_branch(
    worktree_path: Path, process_runner: IProcessRunner
) -> str | None:
    """Read the active rebase target branch from Git rebase metadata.

    Tries rebase-merge/head-name first, then rebase-apply/head-name.
    Returns the normalized branch name, or None if neither exists or is empty.
    """
    for rebase_dir in ("rebase-merge", "rebase-apply"):
        rev_parse_result = process_runner.run(
            ["git", "rev-parse", "--git-path", f"{rebase_dir}/head-name"],
            cwd=worktree_path,
            check=False,
        )
        if rev_parse_result.return_code != 0:
            continue
        head_name_path = worktree_path / Path(rev_parse_result.stdout.strip())
        if head_name_path.is_file():
            raw = head_name_path.read_text(encoding="utf-8")
            return _normalize_rebase_target_name(raw)
    return None


def _ensure_rebase_context_matches_pr_branch(
    worktree_path: Path,
    process_runner: IProcessRunner,
    pr_branch: str,
) -> None:
    """Guard that the current Git context is safe to continue a rebase for pr_branch.

    Accepts detached HEAD only when active rebase metadata confirms the target
    is the expected PR branch.
    """
    current_branch = get_current_branch(worktree_path, process_runner)
    if current_branch == pr_branch:
        return
    if current_branch:
        raise RuntimeError(
            f"Refusing to continue rebase on unexpected branch: "
            f"observed branch '{current_branch}', expected '{pr_branch}'"
        )
    # Branch is empty: may be in detached HEAD / rebase intermediate state.
    active_target = _read_active_rebase_target_branch(worktree_path, process_runner)
    if active_target == pr_branch:
        return
    if active_target:
        raise RuntimeError(
            f"Refusing to continue rebase: active rebase target "
            f"'{active_target}' does not match expected PR branch '{pr_branch}'"
        )
    raise RuntimeError(
        f"Refusing to continue rebase: current branch is empty and "
        f"active rebase target cannot be confirmed (expected '{pr_branch}')"
    )


# 允许的超管动作集合；用集合保证 O(1) 校验并防止拼写错误导致意外行为
VALID_SUPERVISOR_ACTIONS: set[str] = {
    "approve_for_human_review",
    "repair_pr_branch",
    "rebase_pr_branch",
    "resolve_conflict",
    "request_human_input",
    "mark_failed",
    "wait_for_checks",
}


def _translate_code_reviewer_decision(
    reviewer_decision: ReviewerDecision,
) -> SupervisorActionResult | None:
    """将 code-reviewer 的 verdict 转换为 post-PR supervisor action。"""
    if not reviewer_decision.parseable:
        return None
    return SupervisorActionResult(
        action=(
            "approve_for_human_review"
            if reviewer_decision.verdict == "approved"
            else "repair_pr_branch"
        ),
        summary=reviewer_decision.summary,
        findings_counts={
            "high": reviewer_decision.findings_high,
            "medium": reviewer_decision.findings_medium,
            "low": reviewer_decision.findings_low,
        },
    )


def build_supervisor_prompt(
    issue: IssueSummary,
    pr_context: PullRequestContext,
    config: AppConfig,
    process_runner: IProcessRunner,
    worktree_path: Path,
    issue_comments: list[str],
    pr_comments: list[str],
    base_sha_remote: str,
    previous_findings: tuple[FindingDetail, ...] = (),
) -> str:
    """Build the prompt sent to the post-PR supervisor agent."""
    prd_path_match = re.search(r"PRD path:\s*`([^`]+)`", issue.body)
    prd_line = (
        f"Canonical PRD: `{prd_path_match.group(1)}`"
        if prd_path_match
        else "If the Issue references a PRD, read it before reviewing."
    )
    human_review_prompt_lines = (
        []
        if prd_path_match
        else [
            "Plain-Issue human review handoff:",
            "- Follow the Issue's explicit delivery requirements; if they conflict with "
            "the default review page, follow the Issue's requested handoff instead.",
            f"- If `{resolve_issue_evidence_relpath(config, issue)}/human-review-checklist.md` "
            "is present, check only its static content (human decision, key evidence, "
            "unverified limits, next human action, Issue closing condition). Treat live "
            "PR URL/status, Head SHA, and remote CI results as external GitHub state.",
            "- A missing or stale checklist/handoff page (including pre-commit wording "
            "like 'pending local commit', 'not yet pushed', or older SHA/CI notes) is "
            "advisory only, not an acceptance gate: note any gap in `summary` and never "
            "return `repair_pr_branch` solely to create/refresh it or fix its wording/status "
            "(use `wait_for_checks` if checks are pending, else `approve_for_human_review`).",
        ]
    )
    scoped_prd_auto_merge_enabled = issue_carries_prd_auto_merge_label(issue, config)
    automation_context_lines = [
        "Automation authorization:",
        f"- Issue-scoped `prd-auto-merge` authorization: {scoped_prd_auto_merge_enabled}",
        f"- Autopilot merge queue enabled: {config.autopilot.enabled}",
        f"- PR-body auto sign-off enabled: {config.autopilot.auto_sign_off}",
    ]

    diff_result = process_runner.run(
        ["git", "diff", f"{config.git.base_branch}...{pr_context.head_sha}"],
        cwd=worktree_path,
        check=False,
    )
    diff_text = diff_result.stdout if diff_result.return_code == 0 else "(diff unavailable)"

    # 分层 diff：关键路径文件全量进 prompt，其余按字符预算截断，避免长 PR 的
    # 关键变更整个落在旧的整体截断窗口之外（补丁 3）。
    layered_diff_text = _build_layered_diff(
        diff_text,
        key_paths=config.post_pr_supervisor.key_paths,
        max_diff_chars=config.post_pr_supervisor.max_diff_chars,
    )

    verification_results = run_verification(worktree_path, config, process_runner)
    verification_lines = "\n".join(
        f"- `{' '.join(result.command)}`: exit {result.return_code}"
        for result in verification_results
    )

    # 只取最近 10 条并截断到 200 字符，防止上下文过长导致模型注意力稀释或 token 超限
    issue_comments_text = "\n".join(f"- {comment[:200]}" for comment in issue_comments[-10:])
    pr_comments_text = "\n".join(f"- {comment[:200]}" for comment in pr_comments[-10:])

    return "\n".join(
        [
            f"Post-PR Supervisor Review for Issue #{issue.number}: {issue.title}",
            "",
            f"Issue URL: {issue.url}",
            f"PR URL: {pr_context.pr_url}",
            f"Branch: `{pr_context.branch}`",
            f"Head SHA: `{pr_context.head_sha}`",
            f"Base SHA (remote): `{base_sha_remote}`",
            f"PR Base SHA: `{pr_context.base_sha}`",
            f"Mergeable: {pr_context.mergeable}",
            f"Checks state: {pr_context.checks_state}",
            "Checks summary:",
            "\n".join(f"- {check}" for check in pr_context.checks_summary) or "(none)",
            "\n".join(automation_context_lines),
            prd_line,
            "",
            "Issue body:",
            issue.body,
            "",
            "Diff:",
            "```diff",
            layered_diff_text,
            "```",
            *_build_previous_findings_section(previous_findings),
            "",
            "Verification results:",
            verification_lines,
            "",
            "Recent Issue comments:",
            issue_comments_text or "(none)",
            "",
            "Recent PR comments:",
            pr_comments_text or "(none)",
            "",
            "Review workflow context:",
            "- Review scope: docs/guides/review-workflow.md",
            "- Check requirement alignment, code safety, validation evidence, and docs sync.",
            *human_review_prompt_lines,
            "",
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
            "",
            "Output rules:",
            "- Respond with a single JSON object in a markdown code block.",
            "- Required fields: action, summary.",
            "- If you invoke the `code-reviewer` skill, its `verdict` report is "
            "review input only. Do not return `verdict` or the skill report; "
            "translate the review outcome into the required `action` field.",
            "- action must be one of: approve_for_human_review, repair_pr_branch, rebase_pr_branch, resolve_conflict, wait_for_checks, request_human_input, mark_failed.",
            "- The `repair_pr_branch` worker is forbidden from merging base/main, "
            "switching branches, or pushing; when the branch needs to sync with a "
            "newer base SHA, return `rebase_pr_branch` instead of asking "
            "`repair_pr_branch` to merge main.",
            "- For repair_pr_branch, set repair_scope to code_review only when "
            "repairing code-review findings without CI remediation. Use ci for "
            "failed-check remediation or mixed CI/code-review repairs. Missing "
            "or invalid scope defaults to ci. Both scopes share the repair limit.",
            "- Optional fields: findings_high (int), findings_medium (int), findings_low (int), verification_status (str), head_sha (str).",
            "- Optional field `findings`: an array of objects describing concrete "
            "findings, each with `title` plus optional `severity` (high/medium/low), "
            "`file`, `line`, `description` and `status` (`open` or `resolved`). "
            "Report a previously listed finding with `status: resolved` once it is "
            "fixed so it stops being carried into the next cycle.",
            "- Do not modify files; only return the JSON decision.",
        ]
    )


def contains_supervisor_decision(text: str) -> bool:
    """Return True when the text contains a decodable JSON decision object.

    用于区分两类性质不同的失败：agent 正常运行但输出无效（保持 fail-closed，
    直接 mark_failed）与 agent 基础设施级崩溃（API / 网络错误导致非零退出且
    stdout 残缺，stdout 中找不到任何 JSON 决策），后者值得在同一 cycle 内重试。

    Args:
        text: Agent response text extracted from captured stdout.

    Returns:
        True when the output contains either an ``action`` decision or a
        parseable code-reviewer ``verdict`` that can be translated into one.
    """
    # 提取逻辑与 parse_supervisor_action 保持一致，确保"可识别决策"的判定
    # 不会与实际解析行为产生分歧
    match = re.search(r"```json\s*(\{.*?\})\s*```", text, re.DOTALL)
    if match:
        json_text = match.group(1)
    else:
        match = re.search(r"\{.*\"action\".*\}", text, re.DOTALL)
        if not match:
            return parse_reviewer_decision(text).parseable
        json_text = match.group(0)

    try:
        payload = json.loads(json_text)
    except json.JSONDecodeError:
        return parse_reviewer_decision(text).parseable
    if isinstance(payload, dict) and "action" in payload:
        return True
    return parse_reviewer_decision(text).parseable


def parse_supervisor_action(text: str) -> SupervisorActionResult:
    """Parse supervisor JSON output from agent response text."""
    reviewer_decision = parse_reviewer_decision(text)
    # 优先匹配 markdown 代码块，兼容模型在 JSON 外包裹解释文本的情况
    match = re.search(r"```json\s*(\{.*?\})\s*```", text, re.DOTALL)
    if match:
        json_text = match.group(1)
    else:
        # 回退：尝试直接提取包含 action 字段的最外层 JSON 对象
        match = re.search(r"\{.*\"action\".*\}", text, re.DOTALL)
        if not match:
            translated_reviewer_result = _translate_code_reviewer_decision(reviewer_decision)
            if translated_reviewer_result is not None:
                return translated_reviewer_result
            return SupervisorActionResult(
                action="mark_failed",
                summary=(
                    "Supervisor output was not parseable JSON; refusing to mark "
                    "the Issue blocked without an explicit human-input reason."
                ),
            )
        json_text = match.group(0)

    try:
        payload = json.loads(json_text)
    except json.JSONDecodeError:
        translated_reviewer_result = _translate_code_reviewer_decision(reviewer_decision)
        if translated_reviewer_result is not None:
            return translated_reviewer_result
        return SupervisorActionResult(
            action="mark_failed",
            summary=(
                "Supervisor output was not parseable JSON; refusing to mark the "
                "Issue blocked without an explicit human-input reason."
            ),
        )

    raw_action = payload.get("action")
    if raw_action is None:
        translated_reviewer_result = _translate_code_reviewer_decision(reviewer_decision)
        if translated_reviewer_result is not None:
            return translated_reviewer_result
    action = str(raw_action) if raw_action is not None else ""
    if action not in VALID_SUPERVISOR_ACTIONS:
        return SupervisorActionResult(
            action="mark_failed",
            summary=(
                "Supervisor returned an unknown or missing action; refusing to "
                "mark the Issue blocked without an explicit human-input reason."
            ),
        )

    findings = {}
    for level in ("high", "medium", "low"):
        key = f"findings_{level}"
        if key in payload:
            try:
                findings[level] = int(payload[key])
            except (ValueError, TypeError):
                findings[level] = 0

    summary = str(payload.get("summary", ""))
    if action == "request_human_input" and not summary.strip():
        return SupervisorActionResult(
            action="mark_failed",
            summary=(
                "Supervisor requested human input without a summary; refusing "
                "to move the Issue to blocked without an actionable reason."
            ),
            findings_counts=findings,
            verification_status=str(payload.get("verification_status", "")),
            head_sha=str(payload.get("head_sha", "")) or None,
        )

    findings_detail = _extract_supervisor_findings(payload)
    return SupervisorActionResult(
        action=action,
        summary=summary,
        findings_counts=findings,
        verification_status=str(payload.get("verification_status", "")),
        head_sha=str(payload.get("head_sha", "")) or None,
        findings_detail=findings_detail,
        repair_scope="code_review" if payload.get("repair_scope") == "code_review" else "ci",
    )


def guard_supervisor_action_for_pr_state(
    action_result: SupervisorActionResult,
    pr_context: PullRequestContext,
) -> SupervisorActionResult:
    """Correct supervisor actions that contradict deterministic non-CI PR state.

    这是 LLM 决策与非 CI 确定性状态之间的守卫层。CI 判断（真实执行失败、
    workflow 未运行/基础设施不可用、证据不足）由 Supervisor Agent 依据原始
    checks 事实与 PRD 验收要求自行作出：``checks_state``/``checks_summary``
    是 Agent 的观察事实，不是动作指令，平台不得按 FAILURE/PENDING/SUCCESS
    或 sign-off-only 聚合结果改写合法动作。

    唯一保留的改写是 ``mergeable=false`` 冲突守卫：冲突是机器可确定的
    非 CI 安全条件，不会随等待自愈，而 approve 会让人工 Reviewer 无法合并，
    request_human_input/wait_for_checks 会把 Issue 留在 blocked 或 supervising
    状态——review 轮询不扫描 blocked，supervising 则因上下文未变而被跳过，
    冲突被永久搁置（真实案例：Issue #53 / PR #70）。因此这三类动作一律先
    改写为 rebase 解决冲突。mark_failed 保留终态：它也是 infra crash 与
    不可解析输出的兜底，改写会在故障期间制造无意义的返工。
    """
    if pr_context.mergeable is False and action_result.action in (
        "approve_for_human_review",
        "request_human_input",
        "wait_for_checks",
    ):
        summary = (
            "Action rewritten by PR mergeability gate: the PR is currently "
            "conflicting or otherwise not mergeable, and "
            f"'{action_result.action}' would leave the conflict unresolved. "
            f"Requesting rebase first. Supervisor summary: {action_result.summary}"
        )
        return SupervisorActionResult(
            action="rebase_pr_branch",
            summary=summary,
            findings_counts=action_result.findings_counts,
            verification_status=action_result.verification_status,
            head_sha=action_result.head_sha,
            findings_detail=action_result.findings_detail,
        )

    # checks 状态是 Agent 的观察事实而非动作指令：FAILURE/PENDING/SUCCESS
    # 与 sign-off-only 聚合结果都不得改写合法动作（Agent-led CI 决策契约，
    # 见 tasks/archive/P1-BUG-20260924-100212-agent-led-post-pr-ci-decision.md）。
    return action_result


def _current_rebase_conflict_commit(
    worktree_path: Path,
    process_runner: IProcessRunner,
) -> str:
    """读取当前 rebase 正在重放的提交 SHA。"""
    result = process_runner.run(
        ["git", "rev-parse", "REBASE_HEAD"],
        cwd=worktree_path,
        check=False,
    )
    return result.stdout.strip() if result.return_code == 0 else ""


def _is_completed_rebase_for_expected_head(
    worktree_path: Path,
    process_runner: IProcessRunner,
    *,
    pr_branch: str,
    expected_head: str,
    remote: str,
) -> bool:
    """确认 worktree 自愈已把预期 PR head 成功 rebase 并完成。"""
    if get_current_branch(worktree_path, process_runner) != pr_branch:
        return False
    if has_rebase_metadata(worktree_path, process_runner):
        return False
    if has_changes(worktree_path, process_runner):
        return False

    original_head_result = process_runner.run(
        ["git", "rev-parse", "ORIG_HEAD"],
        cwd=worktree_path,
        check=False,
    )
    if (
        original_head_result.return_code != 0
        or original_head_result.stdout.strip() != expected_head
    ):
        return False

    reflog_result = process_runner.run(
        ["git", "reflog", "-1", "--format=%gs", "HEAD"],
        cwd=worktree_path,
        check=False,
    )
    expected_reflog = f"rebase (finish): returning to refs/heads/{pr_branch}"
    if reflog_result.return_code != 0 or reflog_result.stdout.strip() != expected_reflog:
        return False

    remote_tracking_ref = f"refs/remotes/{remote}/{pr_branch}"
    remote_head_result = process_runner.run(
        ["git", "rev-parse", remote_tracking_ref],
        cwd=worktree_path,
        check=False,
    )
    return (
        remote_head_result.return_code == 0 and remote_head_result.stdout.strip() == expected_head
    )


def execute_rebase(
    *,
    issue: IssueSummary,
    worktree_path: Path,
    config: AppConfig,
    process_runner: IProcessRunner,
    pr_branch: str,
    expected_head: str,
    supervisor_agent: str,
    github_client: IGitHubClient | None = None,
    model_selection: ModelSelection | None = None,
) -> list[CommandResult]:
    """Rebase the PR branch onto the latest remote base safely.

    Args:
        issue: The Issue being rebased.
        worktree_path: Path to the worktree.
        config: Application configuration.
        process_runner: Process runner for git commands.
        pr_branch: Name of the PR branch.
        expected_head: Expected current HEAD SHA before rebase.
        supervisor_agent: Agent to run for conflict resolution.
        github_client: 可选 GitHub 端口；提供时重写 PR 分支经严格恢复账本发布。

    Returns:
        Verification results after rebase.
    """
    remote = config.git.remote
    base_branch = config.git.base_branch
    expected_remote_head = expected_head

    def push_rebased_branch() -> None:
        """用 rebase 前的远端 head 作为 lease 发布重写后的分支。"""
        if github_client is None:
            process_runner.run(
                ["git", "push", "--force-with-lease", remote, pr_branch],
                cwd=worktree_path,
            )
            return
        mutate_git_ref_with_recovery(
            GitRefMutationRequest(
                issue=issue,
                worktree_path=worktree_path,
                process_runner=process_runner,
                github_client=github_client,
                remote_name=remote,
                target_ref=f"refs/heads/{pr_branch}",
                desired_sha=get_head_sha(worktree_path, process_runner),
                expected_remote_sha=expected_remote_head,
                force_with_lease=True,
            )
        )

    # 校验 HEAD 与分支，防止在错误状态上执行 rebase。
    current_head = get_head_sha(worktree_path, process_runner)
    if current_head != expected_head:
        if not _is_completed_rebase_for_expected_head(
            worktree_path,
            process_runner,
            pr_branch=pr_branch,
            expected_head=expected_head,
            remote=remote,
        ):
            raise RuntimeError(
                f"Rebase aborted: HEAD {current_head} does not match expected {expected_head}"
            )
        # worktree 自愈已把 expected_head 完整 rebase 到新 head；从该结果继续确认
        # 最新 base，并通过 force-with-lease 发布，避免因旧 head 检查重复失败。
        expected_head = current_head
    else:
        _ensure_rebase_context_matches_pr_branch(worktree_path, process_runner, pr_branch)

    # 拉取最新 base，减少再次冲突概率
    process_runner.run(
        ["git", "fetch", remote, base_branch],
        cwd=worktree_path,
    )

    # 执行 rebase；冲突是预期情况，所以不设置 check=True
    rebase_result = process_runner.run(
        ["git", "rebase", f"{remote}/{base_branch}"],
        cwd=worktree_path,
        check=False,
    )

    if rebase_result.return_code != 0:
        max_attempts = max(0, config.post_pr_supervisor.max_repair_attempts)
        attempt = 0
        invocation_attempt = 0
        current_conflict_commit = _current_rebase_conflict_commit(
            worktree_path,
            process_runner,
        )

        def reset_attempt_budget_for_next_commit() -> None:
            """rebase 推进到下一提交时重置该提交的冲突修复次数。"""
            nonlocal attempt, current_conflict_commit
            next_conflict_commit = _current_rebase_conflict_commit(
                worktree_path,
                process_runner,
            )
            if next_conflict_commit and next_conflict_commit != current_conflict_commit:
                current_conflict_commit = next_conflict_commit
                attempt = 0

        while attempt < max_attempts:
            attempt += 1
            invocation_attempt += 1
            diff_names_result = process_runner.run(
                ["git", "diff", "--name-only", "--diff-filter=U"],
                cwd=worktree_path,
                check=False,
            )
            conflicted_files = [
                line.strip() for line in diff_names_result.stdout.splitlines() if line.strip()
            ]

            if not conflicted_files and not has_changes(worktree_path, process_runner):
                continue_result = process_runner.run(
                    ["git", "-c", "core.editor=true", "rebase", "--continue"],
                    cwd=worktree_path,
                    check=False,
                )
                if continue_result.return_code == 0:
                    verification_results = ensure_verification_passed_with_recovery(
                        issue=issue,
                        worktree_path=worktree_path,
                        config=config,
                        process_runner=process_runner,
                        supervisor_agent=supervisor_agent,
                        pr_branch=pr_branch,
                    )
                    push_rebased_branch()
                    return verification_results
                # continue 失败说明仍有未解决冲突，进入下一轮让 agent 处理
                reset_attempt_budget_for_next_commit()
                continue

            if conflicted_files:
                prompt = build_conflict_resolution_prompt(
                    issue, pr_branch, expected_head, conflicted_files
                )
            else:
                failure_summary = format_recovery_failure_summary(
                    "Verification failed during rebase; continue fixing the issue.",
                    [],
                )
                prompt = build_recovery_prompt(
                    issue,
                    worktree_path,
                    recovery_attempt=attempt,
                    max_recovery_attempts=max_attempts,
                    failure_summary=failure_summary,
                    evidence_dir=resolve_issue_evidence_relpath(config, issue),
                )
            run_agent_with_prompt(
                supervisor_agent,
                prompt,
                worktree_path,
                process_runner,
                config=config,
                issue=issue,
                model_selection=model_selection,
                invocation_phase=PHASE_SUPERVISOR,
                invocation_attempt=invocation_attempt,
            )

            # Agent 通过 commit-request.json 显式表达提交意图
            request_path = worktree_path / ".agent-runner" / "commit-request.json"
            has_commit_request = request_path.is_file()
            if has_commit_request:
                # 再次确认分支上下文，防止 Agent 中途切换分支
                _ensure_rebase_context_matches_pr_branch(worktree_path, process_runner, pr_branch)
                _ = read_commit_request(worktree_path, issue)
                remove_commit_request(worktree_path)
            has_uncommitted_changes = has_changes(worktree_path, process_runner)
            if has_uncommitted_changes and not has_commit_request:
                raise RuntimeError(
                    "Rebase conflict agent changed files without writing "
                    ".agent-runner/commit-request.json."
                )
            if has_uncommitted_changes:
                validate_safe_changes(worktree_path, config, process_runner)
                process_runner.run(["git", "add", "-A"], cwd=worktree_path)
            elif has_commit_request:
                _logger.info(
                    "Rebase conflict agent produced no file changes for Issue #%d; "
                    "attempting to continue the rebase before retrying.",
                    issue.number,
                )

            continue_result = process_runner.run(
                ["git", "-c", "core.editor=true", "rebase", "--continue"],
                cwd=worktree_path,
                check=False,
            )
            if continue_result.return_code == 0:
                # rebase 成功后再验证并推送
                verification_results = ensure_verification_passed_with_recovery(
                    issue=issue,
                    worktree_path=worktree_path,
                    config=config,
                    process_runner=process_runner,
                    supervisor_agent=supervisor_agent,
                    pr_branch=pr_branch,
                )
                push_rebased_branch()
                return verification_results
            reset_attempt_budget_for_next_commit()

        # 重试用尽后回退 rebase
        process_runner.run(
            ["git", "rebase", "--abort"],
            cwd=worktree_path,
            check=False,
        )
        raise RuntimeError("Rebase conflict resolution exhausted")

    # 无冲突 rebase 后验证再推送
    verification_results = ensure_verification_passed_with_recovery(
        issue=issue,
        worktree_path=worktree_path,
        config=config,
        process_runner=process_runner,
        supervisor_agent=supervisor_agent,
        pr_branch=pr_branch,
    )

    # 用 force-with-lease 推送到 PR 分支
    push_rebased_branch()

    return verification_results


@runner_step(PHASE_SUPERVISOR)
def run_post_pr_supervisor_cycle(
    *,
    issue: IssueSummary,
    worktree_path: Path,
    config: AppConfig,
    github_client: IGitHubClient,
    process_runner: IProcessRunner,
    pr_context: PullRequestContext,
    supervisor_agent: str,
    cycle: int,
    builder_agent: str | None = None,
    model_selection: ModelSelection | None = None,
) -> SupervisorActionResult:
    """Run a single post-PR supervisor cycle.

    Args:
        issue: The Issue being supervised.
        worktree_path: Path to the worktree.
        config: Application configuration.
        github_client: GitHub client for comments and context.
        process_runner: Process runner for commands.
        pr_context: PR context.
        supervisor_agent: Agent to use for supervision.
        cycle: Cycle number for event markers.
        builder_agent: 本次实现者（发布路径能拿到时传入）；回退候选里排除它以保证
            监督独立性，``None`` 表示该入口拿不到 builder（如 daemon 值守路径）。

    Returns:
        Supervisor action result.
    """
    issue_comments = github_client.list_issue_comments(issue.number)
    # PR URL 中解析 PR number；Issue 与 PR 通常一一对应，但 PR 评论需单独拉取
    pr_comments: list[str] = []
    pr_number = parse_pull_request_number(pr_context.pr_url)
    if pr_number is not None:
        pr_comments = github_client.list_pr_comments(pr_number)

    # 获取远程 base 分支最新 SHA，用于判断 PR 是否落后于 base，
    # 并在提示词中给模型提供合并基线参考
    base_sha_remote = github_client.get_remote_base_sha(config.git.remote, config.git.base_branch)

    # 补丁 4：把历轮未解决 findings 读回来注入 prompt，cycle 之间不再"失忆"。
    previous_findings = (
        _load_previous_findings(worktree_path, config, issue.number)
        if config.post_pr_supervisor.previous_findings_injection_enabled
        else ()
    )

    supervisor_prompt = build_supervisor_prompt(
        issue=issue,
        pr_context=pr_context,
        config=config,
        process_runner=process_runner,
        worktree_path=worktree_path,
        issue_comments=issue_comments,
        pr_comments=pr_comments,
        base_sha_remote=base_sha_remote,
        previous_findings=previous_findings,
    )

    # agent 非零退出且 stdout 中识别不到任何 JSON 决策时，视为基础设施级
    # 崩溃（API / 网络错误）：先在**同一个 agent** 上做有限重试（指数退避扛分钟级
    # 中断）；预算耗尽仍不可用才按 agent_fallback_order 顺延下一个候选（额度/限流
    # 则立即顺延，重试无意义）。agent 正常退出但输出不可解析仍保持 fail-closed 直接
    # mark_failed——那是真实判定缺失，不重试也不换人；所有候选都跑不起来才 mark_failed。
    max_crash_retries = max(0, config.post_pr_supervisor.max_agent_crash_retries)
    max_attempts = max_crash_retries + 1
    initial_backoff_seconds = max(0, config.post_pr_supervisor.crash_retry_initial_backoff_seconds)
    max_backoff_seconds = max(0, config.post_pr_supervisor.crash_retry_max_backoff_seconds)
    # 候选恒 ≠ 本次 builder（拿得到时），监督独立性靠换人保证；换人时丢弃模型绑定。
    supervisor_candidates = build_agent_candidates(
        config, supervisor_agent, exclude_agent=builder_agent
    )
    response_text = ""
    crash_exit_code: int | None = None
    crash_stats = SupervisorCrashStats()
    chosen_agent = supervisor_agent
    result: CommandResult | None = None
    for candidate_index, candidate_agent in enumerate(supervisor_candidates):
        is_last_candidate = candidate_index == len(supervisor_candidates) - 1
        candidate_model_selection = drop_model_selection_for_agent(candidate_agent, model_selection)
        candidate_crash_exit_code: int | None = None
        for attempt in range(1, max_attempts + 1):
            crash_stats.record_invocation()
            # 候选前进过就是换执行器回退；同一候选内的 attempt 前进是原地重试。
            # 两种都新建独立 invocation 并以 retry_of 关联，绝不合并成一条记录。
            if candidate_index > 0:
                link_next_invocation(RETRY_REASON_EXECUTOR_FALLBACK)
            elif attempt > 1:
                link_next_invocation(RETRY_REASON_TRANSIENT)
            try:
                result = run_agent_with_prompt(
                    candidate_agent,
                    supervisor_prompt,
                    worktree_path,
                    process_runner,
                    config=config,
                    capture_output=True,
                    issue=issue,
                    model_selection=candidate_model_selection,
                    invocation_phase=PHASE_SUPERVISOR,
                    invocation_attempt=attempt,
                )
            except subprocess.CalledProcessError as exc:
                result = CommandResult(
                    command=tuple(exc.cmd),
                    return_code=exc.returncode,
                    stdout=exc.output or "",
                    stderr=exc.stderr or "",
                )
                response_text = extract_agent_response_text(result)
                # Claude stream-json may return non-zero exit code while still
                # producing valid output in stdout; only treat the failure as an
                # infrastructure crash when no JSON decision can be recognized.
                if contains_supervisor_decision(response_text):
                    _logger.warning(
                        "Supervisor agent '%s' exited with code %d for Issue #%d; "
                        "using the JSON decision found in captured stdout.",
                        candidate_agent,
                        exc.returncode,
                        issue.number,
                    )
                    candidate_crash_exit_code = None
                    break
                candidate_crash_exit_code = exc.returncode
                # 额度/限流在同一 agent 上重试无意义：直接顺延下一个候选。
                if is_provider_capacity_failure(exc):
                    chosen_agent = candidate_agent
                    crash_stats.record_capacity_failure(candidate_agent, attempt, is_last_candidate)
                    _logger.warning(
                        "Supervisor agent '%s' provider is out of capacity for Issue #%d; %s.",
                        candidate_agent,
                        issue.number,
                        "ending the candidate chain"
                        if is_last_candidate
                        else "switching to the next candidate",
                    )
                    break
                _logger.warning(
                    "Supervisor agent '%s' exited with code %d for Issue #%d with no "
                    "JSON decision in stdout (attempt %d/%d); treating it as an "
                    "agent infrastructure crash.",
                    candidate_agent,
                    exc.returncode,
                    issue.number,
                    attempt,
                    max_attempts,
                )
                if attempt < max_attempts:
                    backoff_seconds = min(
                        max_backoff_seconds,
                        initial_backoff_seconds * (2 ** (attempt - 1)),
                    )
                    if backoff_seconds > 0:
                        _logger.info(
                            "Waiting %d seconds before supervisor retry %d/%d for Issue #%d.",
                            backoff_seconds,
                            attempt + 1,
                            max_attempts,
                            issue.number,
                        )
                        time.sleep(backoff_seconds)
                continue
            except OSError as exc:
                # CLI 缺失 / 进程启动 I/O 失败：同一个 agent 再试也不会好，直接换候选。
                result = CommandResult(command=(), return_code=1, stdout="", stderr=str(exc))
                response_text = ""
                candidate_crash_exit_code = 1
                _logger.warning(
                    "Supervisor agent '%s' could not start for Issue #%d (%s).",
                    candidate_agent,
                    issue.number,
                    exc,
                )
                break
            response_text = extract_agent_response_text(result)
            candidate_crash_exit_code = None
            break

        if candidate_crash_exit_code is None:
            crash_exit_code = None
            chosen_agent = candidate_agent
            break
        crash_exit_code = candidate_crash_exit_code
        if is_last_candidate:
            break
        _logger.warning(
            "Supervisor agent '%s' could not run for Issue #%d; switching to '%s'.",
            candidate_agent,
            issue.number,
            supervisor_candidates[candidate_index + 1],
        )

    if crash_exit_code is not None:
        raw_action_result = SupervisorActionResult(
            action="mark_failed", summary=crash_stats.failure_summary(crash_exit_code)
        )
    else:
        raw_action_result = parse_supervisor_action(response_text)
    # 先经过守卫层校正，再对外暴露最终决策，确保不违背客观 PR 状态
    action_result = guard_supervisor_action_for_pr_state(
        raw_action_result,
        pr_context,
    )
    # 观测回填：本 cycle 的 supervisor agent 调用用量。守卫层的改写分支新建
    # 结果对象、不携带 usage，因此在守卫之后统一附加一次。
    action_result = replace(
        action_result,
        token_usage=result.token_usage if result is not None else None,
    )
    # 本 cycle 结论落盘：resolved 的 finding 出列，未解决的带进下一轮 prompt。
    _persist_findings(
        worktree_path,
        config,
        issue.number,
        cycle,
        action_result.findings_detail,
    )

    comment_body = build_supervisor_result_comment(
        action=action_result.action,
        supervisor=chosen_agent,
        summary=f"[repair_scope={action_result.repair_scope}] {action_result.summary}",
        findings_counts=action_result.findings_counts,
        verification_status=action_result.verification_status,
        head_sha=action_result.head_sha or pr_context.head_sha,
        cycle=cycle,
        base_sha=base_sha_remote,
        checks_state=pr_context.checks_state,
        mergeable=pr_context.mergeable,
        issue_comments_count=len(issue_comments) + 1,
        pr_comments_count=len(pr_comments),
    )
    # 评论写入 Issue 而非 PR，确保事件时间线与原始需求单保持一致，
    # 方便后续 run 调度器通过 Issue 评论追踪整体进度
    github_client.comment_issue(issue.number, comment_body)

    return action_result
