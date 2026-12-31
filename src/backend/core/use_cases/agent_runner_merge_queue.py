"""Autopilot merge queue: serial squash-merge of supervisor-approved PRs.

快速档（autopilot）下的"合并队列" use case。该 use case 由主守护进程每轮按间隔
直接触发，按 Issue 号 FIFO
**串行**处理 ``agent/automated-review-passed`` 上获准合并的 PR。全局自动合并仍要求
``autopilot.enabled`` 和 ``safety.auto_merge`` 同时为真；单个 Issue 可通过
``auto-merge`` 标签获得通用自动合并资格，不要求 PRD，也不跳过验证门禁。单个 PRD
仍可通过 ``prd-auto-merge`` 标签使用 PRD 专属路径，该路径跳过独立 verifier 并越过
Human-Confirmed hold。所有路径都保留仓库验证、禁改终扫、PR checks 和 GitHub 分支保护；
PRD 文件本身不会在合并后被回写。

崩溃重入幂等性：
- 自动签核前先解析 :class:`ValidationChecklistState`，已全勾则不再改 body
  也不发评论。
- 发评论前先扫描当前 Issue 评论找 ``kc:auto-sign-off`` marker，已存在则
  不重复发。
- 合并成功后 ``gh pr merge --squash`` 对已合并 PR 视为幂等成功（由
  :class:`backend.infrastructure.github_client.GitHubCliClient` 把
  ``Already merged`` 归一为 no-op）。

队列状态完全复用 GitHub 标签与 PR 状态——无新存储，崩溃重入靠"labels +
PR 状态 + marker 查重"即可。
"""

from __future__ import annotations

from backend.core.shared.models.agent_labels import is_human_controlled
from backend.core.use_cases.agent_runner_lifecycle import (
    LifecycleEventType,
    record_lifecycle_event,
    record_lifecycle_terminal,
)

import logging
import os
import re
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path

from backend.core.shared.interfaces.agent_runner import IGitHubClient, IProcessRunner
from backend.core.shared.interfaces.runner_console import IRunHistoryStore
from backend.core.shared.interfaces.coordinated_merge_authority import (
    CoordinationAuthorityError,
    ICoordinatedMergeAuthority,
)
from backend.core.shared.models.agent_runner import (
    AppConfig,
    IssueSummary,
    PullRequestContext,
)
from backend.core.shared.models.pull_request_url import parse_pull_request_number
from backend.core.shared.prd_checklist import parse_prd_checklist
from backend.core.use_cases.agent_runner_agent_selection import resolve_supervisor_agent
from backend.core.use_cases.agent_runner_closeout import resolve_prd_worktree_path
from backend.core.use_cases.agent_runner_dependencies import parse_dependency_marker
from backend.core.use_cases.agent_runner_feedback import extract_prd_path, is_prd_archive_path
from backend.core.use_cases.agent_runner_merge_authorization import (
    can_auto_merge_issue,
    issue_carries_prd_auto_merge_label,
)
from backend.core.use_cases.agent_runner_issue_control import (
    autopilot_hold_blocks,
)
from backend.core.use_cases.agent_runner_merge_queue_readiness import (
    PullRequestReadinessRequest,
    ensure_pull_request_ready,
    is_local_stack_upstream_merged,
    merge_authorization_skip_action,
)
from backend.core.use_cases.agent_runner_events import (
    extract_pr_branch_from_comments,
    format_event_marker,
)
from backend.core.use_cases.agent_runner_git import (
    list_changed_paths,
    run_verification,
)
from backend.core.use_cases.agent_runner_publish import is_forbidden_path
from backend.core.use_cases.coordinated_merge_queue_guard import (
    OrdinaryQueueMember,
    acquire_ordinary_queue_lease,
    is_ordinary_queue_context_current,
    release_ordinary_queue_lease,
    resolve_ordinary_queue_member,
)
from backend.core.use_cases.agent_runner_pr_body_contract import has_contract_annotation
from backend.core.use_cases.agent_runner_validation import (
    find_unrecognized_validation_block_marker,
    validation_required,
)
from backend.core.use_cases.agent_runner_workflow import (
    issue_matches_claim_authors,
    transition_issue_workflow_state,
)
from backend.core.use_cases.lifecycle_agent_resolution import attach_prd_lifecycle_overrides
from backend.core.use_cases.pr_supervisor import execute_rebase
from backend.core.use_cases.run_agent_once import create_or_reuse_worktree

_logger = logging.getLogger(__name__)

# Auto-sign-off marker prefix used to dedupe comments on daemon crash re-entry.
_AUTO_SIGN_OFF_MARKER = "<!-- kc:auto-sign-off"
# Event phase used by the merge-queue success audit comment.
_MERGED_EVENT_PHASE = "auto_merged"


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _tick_sign_off_checklist(pr_body: str) -> str | None:
    """Return a new body where every line in the checklist block is ticked.

    Returns ``None`` when the body has no checklist block, or when the block
    is already fully ticked (i.e. nothing to do). Returning the existing body
    *unchanged* in the "already ticked" case is what makes the operation
    idempotent on crash re-entry.
    """
    # The block is delimited by two markers; ``re.DOTALL`` lets ``.*?`` span
    # lines. The captured middle group is what we tick in place.
    block_pattern = re.compile(
        r"(<!--\s*kc:realistic-validation\s+version=\d+\s+total=\d+\s*-->)(.*?)(<!--\s*kc:realistic-validation-end\s*-->)",
        re.DOTALL,
    )
    match = block_pattern.search(pr_body)
    if not match:
        return None

    block_text = match.group(2)
    if not any(re.match(r"^\s*[-*]\s*\[[\s]+\]", line) for line in block_text.splitlines()):
        return None

    ticked_lines = [
        re.sub(r"^(\s*[-*])\s*\[[\s]+\]\s", r"\1 [x] ", line) for line in block_text.splitlines()
    ]
    # Preserve the original body's whitespace shape around the block by
    # re-attaching any leading/trailing newlines that ``.*?`` swallowed.
    ticked_block = "\n".join(ticked_lines)
    if block_text.startswith("\n"):
        ticked_block = "\n" + ticked_block
    if block_text.endswith("\n"):
        ticked_block = ticked_block + "\n"
    return pr_body[: match.start(2)] + ticked_block + pr_body[match.end(2) :]


def _has_auto_sign_off_marker(comments: list[str]) -> bool:
    """Return True when an existing ``kc:auto-sign-off`` marker is present.

    Used by the merge queue to dedupe its own audit comments on daemon crash
    re-entry so the same Issue doesn't accumulate duplicate "I ticked the
    sign-off" comments across restarts.
    """
    return any(_AUTO_SIGN_OFF_MARKER in comment for comment in comments)


@dataclass(frozen=True)
class _AutoSignOffRequest:
    """PR body 签核更新所需的 Issue、PR 与路径授权上下文。"""

    issue: IssueSummary
    pr_number: int
    pr_branch: str
    pr_body: str | None
    comments: list[str]
    github_client: IGitHubClient
    scoped_prd_auto_merge: bool


def _apply_auto_sign_off(request: _AutoSignOffRequest) -> bool:
    """更新 PR 验证清单，并记录 runner 自动签核的依据。"""
    if not request.pr_body:
        return False
    pr_body_text = request.pr_body
    ticked_body = _tick_sign_off_checklist(pr_body_text)
    if ticked_body is None or ticked_body == pr_body_text:
        unreadable_marker = find_unrecognized_validation_block_marker(pr_body_text)
        if unreadable_marker is not None:
            _logger.warning(
                "PR #%d carries sign-off block marker %r that the merge queue cannot "
                "read; no checklist item was ticked.",
                request.pr_number,
                unreadable_marker,
            )
        return False
    request.github_client.update_pull_request_body(request.pr_number, ticked_body)
    if _has_auto_sign_off_marker(request.comments):
        return True

    if request.scoped_prd_auto_merge:
        note = (
            "该 PRD 显式选择了自动合并；合并队列已重跑仓库验证命令并通过。"
            "独立 verifier 按此选择跳过；PR checks 与分支保护仍须通过。"
        )
    else:
        note = (
            "Verifier 绿灯后已自动勾选 Realistic Validation sign-off 清单"
            "（机器门禁替换人工勾选，详见 PRD auto-merge-queue）。"
        )
    request.github_client.comment_issue(
        request.issue.number,
        "## Autopilot auto sign-off\n\n"
        + note
        + "\n\n"
        + format_event_marker(
            phase="auto_signed_off",
            cycle=0,
            action="auto_sign_off",
            pr_branch=request.pr_branch,
        ),
    )
    return True


def _diff_paths(
    pr_context: PullRequestContext,
    config: AppConfig,
    process_runner: IProcessRunner,
    worktree_path: Path,
) -> tuple[list[str], bool]:
    """Return the ``(paths, diff_unavailable)`` tuple for the PR diff.

    ``diff_unavailable`` is True when neither the cross-branch diff nor the
    working-tree fallback produced a usable file list. Callers must treat
    that as "forbidden-path check cannot run" and fail closed (block) —
    falling back to ``list_changed_paths`` is *only* used to surface files
    when the diff itself succeeds but produces an empty list, so the
    forbidden-path scan never silently passes when the canonical diff is
    unavailable.
    """
    diff_unavailable = True
    try:
        result = process_runner.run(
            [
                "git",
                "diff",
                "--name-only",
                f"{config.git.remote}/{config.git.base_branch}...{pr_context.head_sha}",
            ],
            cwd=worktree_path,
            check=False,
        )
    except subprocess.CalledProcessError as exc:  # noqa: BLE001
        _logger.warning(
            "git diff failed for PR head %s; forbidden-path scan cannot run: %s",
            pr_context.head_sha,
            exc,
        )
        return [], True
    paths: list[str] = []
    if result.return_code == 0:
        paths.extend(line.strip() for line in result.stdout.splitlines() if line.strip())
        diff_unavailable = False
    if not paths:
        # Diff produced an empty list (e.g. branch == base). Surface uncommitted
        # changes as a tie-breaker — they cannot exist on a clean post-rebase
        # worktree, so the caller still sees an authoritative empty list.
        working_paths = list_changed_paths(worktree_path, process_runner)
        if working_paths:
            return working_paths, False
    return paths, diff_unavailable


def _wait_for_checks_green(
    pr_context: PullRequestContext,
    config: AppConfig,
    github_client: IGitHubClient,
    *,
    timeout_seconds: int,
    poll_interval_seconds: int = 10,
) -> tuple[bool, PullRequestContext | None]:
    """Poll ``get_pull_request_context`` until checks_state == ``SUCCESS``.

    Args:
        pr_context: Initial PR context (used for branch-based lookup).
        config: App config.
        github_client: GitHub client.
        timeout_seconds: Maximum seconds to wait.
        poll_interval_seconds: Sleep between polls (default 10s).

    Returns:
        Tuple ``(is_green, latest_context)``. ``is_green`` is ``True`` only
        when the latest checks_state is ``SUCCESS``; on ``FAILURE`` or
        timeout the function returns ``False`` with the last known context
        (or ``None`` if even the initial lookup failed).
    """
    deadline = time.monotonic() + max(0, timeout_seconds)
    latest: PullRequestContext | None = pr_context
    while True:
        if latest is not None:
            if latest.checks_state == "SUCCESS":
                return True, latest
            if latest.checks_state == "FAILURE":
                return False, latest
        if time.monotonic() >= deadline:
            return False, latest
        time.sleep(max(1, poll_interval_seconds))
        refreshed = github_client.get_pull_request_context(
            latest.branch if latest else config.git.base_branch
        )
        if refreshed is not None:
            latest = refreshed


@dataclass(frozen=True)
class MergeQueueOutcome:
    """Outcome of one Issue's merge-queue attempt."""

    issue_number: int
    action: str  # e.g. "merged", "skipped_human_review", or "waiting_for_checks".


# ---------------------------------------------------------------------------
# Top-level entry point
# ---------------------------------------------------------------------------


def process_merge_queue(
    *,
    repo_path: Path,
    config: AppConfig,
    github_client: IGitHubClient,
    process_runner: IProcessRunner,
    supervisor_agent: str,
    repo_id: str | None = None,
    coordination_authority: ICoordinatedMergeAuthority | None = None,
    coordination_required: bool = False,
) -> tuple[int, list[MergeQueueOutcome]]:
    """Run the autopilot merge queue for one review pass.

    The function is a no-op when autopilot scheduling is disabled. If the
    global auto-merge switch is off, it only processes Issues carrying either
    the generic ``auto-merge`` label or the PRD-specific ``prd-auto-merge`` label.

    Args:
        repo_path: Target repository path.
        config: Application configuration.
        github_client: GitHub client.
        process_runner: Process runner for git/verification commands.
        supervisor_agent: 显式指定的 supervisor agent，auto 表示按 Issue 解析。
        repo_id: Stable registry repo id (Issue #278) used to consult the
            manual-takeover ``autopilot_hold`` gate before merging.
        coordination_authority: 已配置时，普通写入需与协调计划争取同一成员。
        coordination_required: 即使协调端不可用也保持失败关闭。

    Returns:
        ``(exit_code, outcomes)`` where exit_code is 0 on full success and
        1 if any Issue failed processing. Outcomes list one entry per
        Issue that was actually processed (skipped lists are included for
        audit but no-op skips are omitted).
    """
    if not config.autopilot.enabled:
        return 0, []

    candidates = [
        issue
        for issue in github_client.list_issues_by_label(config.labels.review, 100, state="open")
        if not is_human_controlled(issue.labels)
        and issue_matches_claim_authors(issue, config, github_client=github_client)
    ]
    if not config.safety.auto_merge:
        candidates = [issue for issue in candidates if can_auto_merge_issue(issue, config)]
    # FIFO ordering: lower Issue numbers first to keep the audit trail
    # readable and to ensure earlier PRs land on the base branch first.
    candidates = sorted(candidates, key=lambda issue: issue.number)

    if not candidates:
        return 0, []

    exit_code = 0
    outcomes: list[MergeQueueOutcome] = []
    for issue in candidates:
        lease = None
        member = None
        release_safe = False
        if coordination_required or coordination_authority is not None:
            try:
                if coordination_authority is None:
                    raise CoordinationAuthorityError("Coordination authority is unavailable.")
                member = resolve_ordinary_queue_member(config, issue, repo_id, github_client)
                if member is None:
                    outcomes.append(
                        MergeQueueOutcome(issue_number=issue.number, action="skipped_no_pr")
                    )
                    continue
                lease = acquire_ordinary_queue_lease(coordination_authority, member)
            except Exception:  # noqa: BLE001 - 不明控制权必须在任何写入前停止。
                outcomes.append(
                    MergeQueueOutcome(issue_number=issue.number, action="skipped_coordination_hold")
                )
                continue
        try:
            outcome = _process_one(
                repo_path=repo_path,
                config=config,
                issue=issue,
                github_client=github_client,
                process_runner=process_runner,
                supervisor_agent=supervisor_agent,
                repo_id=repo_id,
                **({"coordination_member": member} if member is not None else {}),
            )
            # 远端写入可能仍在进行，不能仅凭失败回包释放成员。
            release_safe = outcome.action not in {
                "merge_failed",
                "rebase_failed",
                "skipped_converge_failed",
                "waiting_for_pr_ready",
            }
        except Exception as exc:  # noqa: BLE001 - report and continue.
            _logger.error("Merge queue crashed for Issue #%d: %s", issue.number, exc)
            if lease is None:
                github_client.comment_issue(
                    issue.number,
                    f"## Agent Runner Merge Queue Failed\n\n```text\n{exc}\n```\n",
                )
            exit_code = 1
            outcomes.append(
                MergeQueueOutcome(issue_number=issue.number, action="merge_queue_crash")
            )
            continue
        finally:
            if lease is not None and coordination_authority is not None and release_safe:
                try:
                    release_ordinary_queue_lease(coordination_authority, lease)
                except CoordinationAuthorityError:
                    _logger.error(
                        "Coordination reservation release was not confirmed for Issue #%d.",
                        issue.number,
                    )
                    exit_code = 1
            elif lease is not None:
                _logger.warning(
                    "Coordination reservation retained for Issue #%d; reconcile remote writes.",
                    issue.number,
                )
                exit_code = 1
        outcomes.append(outcome)
    return exit_code, outcomes


# ---------------------------------------------------------------------------
# Per-issue state machine
# ---------------------------------------------------------------------------


def _process_one(
    *,
    repo_path: Path,
    config: AppConfig,
    issue: IssueSummary,
    github_client: IGitHubClient,
    process_runner: IProcessRunner,
    supervisor_agent: str,
    repo_id: str | None = None,
    coordination_member: OrdinaryQueueMember | None = None,
) -> MergeQueueOutcome:
    """Run the 8-step gate chain for a single Issue."""

    if not config.autopilot.enabled:
        return MergeQueueOutcome(issue_number=issue.number, action="skipped_disabled")

    # 人工接管闸门（Issue #278）：held Issue 绝不自动合并——即使
    # require_verifier_pass 关闭或带 Issue 级自动合并授权标签；闸门
    # 只由同 head 的全新 verifier GREEN 清除。
    if autopilot_hold_blocks(repo_id=repo_id, issue_number=issue.number):
        _logger.info(
            "Merge queue skipping Issue #%d: under manual takeover hold.",
            issue.number,
        )
        return MergeQueueOutcome(issue_number=issue.number, action="skipped_manual_takeover_hold")

    try:
        current_issue = github_client.get_issue(issue.number)
    except Exception as exc:  # noqa: BLE001 - 刷新 Issue 失败时跳过本条，不中断合并队列。
        _logger.warning("Merge queue could not refresh Issue #%d: %s", issue.number, exc)
        return MergeQueueOutcome(issue_number=issue.number, action="skipped_issue_refresh_failed")
    if is_human_controlled(current_issue.labels):
        return MergeQueueOutcome(issue_number=issue.number, action="skipped_manual_takeover_hold")
    # 保留队列发现时的依赖声明和 PRD 锚点，只有逐单授权路径沿用原有的刷新规则。
    if issue_carries_prd_auto_merge_label(issue, config) or not config.safety.auto_merge:
        issue = current_issue
    scoped_prd_auto_merge = issue_carries_prd_auto_merge_label(issue, config)
    if not can_auto_merge_issue(issue, config):
        return MergeQueueOutcome(issue_number=issue.number, action="skipped_disabled")
    prd_anchor = extract_prd_path(issue.body)
    if scoped_prd_auto_merge and prd_anchor is None:
        return MergeQueueOutcome(issue_number=issue.number, action="skipped_auto_merge_without_prd")

    # Stack sequencing: never merge a downstream PR mid-chain — the queue's
    # rebase-onto-remote-base step would overwrite the stacked base. Wait until
    # the upstream branch has merged (convergence then retargets the downstream
    # PR onto main).
    declaration = parse_dependency_marker(issue.body)
    if declaration is not None and declaration.sequence == "stack" and declaration.issue_numbers:
        upstream_branch = f"issue-{declaration.issue_numbers[0]}"
        try:
            upstream_merged = is_local_stack_upstream_merged(
                github_client, declaration.issue_numbers[0]
            )
        except Exception as exc:  # noqa: BLE001 - treat unknown as not merged (skip).
            _logger.warning("Merge queue could not check upstream '%s': %s", upstream_branch, exc)
            upstream_merged = False
        if not upstream_merged:
            _logger.info(
                "Merge queue skipping Issue #%d: stack downstream of '%s' (upstream not merged).",
                issue.number,
                upstream_branch,
            )
            return MergeQueueOutcome(issue_number=issue.number, action="skipped_stack_pending")

    comments = github_client.list_issue_comments(issue.number)
    pr_branch = extract_pr_branch_from_comments(comments)
    if pr_branch is None:
        return MergeQueueOutcome(issue_number=issue.number, action="skipped_no_pr")

    pr_context = github_client.get_pull_request_context(pr_branch)
    if pr_context is None:
        return MergeQueueOutcome(issue_number=issue.number, action="skipped_no_pr")
    pr_number = parse_pull_request_number(pr_context.pr_url)
    if pr_number is None:
        return MergeQueueOutcome(issue_number=issue.number, action="skipped_no_pr")
    if coordination_member is not None and not is_ordinary_queue_context_current(
        github_client, coordination_member, pr_context
    ):
        return MergeQueueOutcome(issue_number=issue.number, action="skipped_coordination_hold")

    # Stack convergence: once the upstream branch has merged, retarget the
    # downstream PR's base onto the mainline so the rebase/merge steps below act
    # on main instead of the (now merged/deleted) upstream branch.
    if declaration is not None and declaration.sequence == "stack" and declaration.issue_numbers:
        try:
            github_client.set_pull_request_base(pr_number, config.git.base_branch)
            _logger.info(
                "Stack convergence: retargeted PR #%d base to '%s'.",
                pr_number,
                config.git.base_branch,
            )
        except Exception as exc:  # noqa: BLE001 - retarget is best-effort; skip on failure.
            _logger.warning("Stack convergence retarget failed for PR #%d: %s", pr_number, exc)
            return MergeQueueOutcome(issue_number=issue.number, action="skipped_converge_failed")

    # Step 1: verifier gate
    if (
        not scoped_prd_auto_merge
        and config.autopilot.require_verifier_pass
        and validation_required(issue.body, config)
    ):
        try:
            verified_pr = github_client.get_issue(pr_number)
        except Exception as exc:  # noqa: BLE001 - 验证标签不可读时保留队列项等待重试。
            _logger.warning("Could not read verifier label on PR #%d: %s", pr_number, exc)
            return MergeQueueOutcome(issue_number=issue.number, action="skipped_verifier_missing")
        if config.labels.verifier_passed not in verified_pr.labels:
            _logger.info(
                "Issue #%d requires validation but PR #%d is missing %s; skipping.",
                issue.number,
                pr_number,
                config.labels.verifier_passed,
            )
            return MergeQueueOutcome(issue_number=issue.number, action="skipped_verifier_missing")

    # Step 1.5: prd skill 发布契约硬门。发布端软门已在 PR body 里写入
    # ``kc:pr-contract`` 标注（缺失锚点清单），runner 自己声明过不合规的 PR
    # 不自动合并。与 verifier 门同样走静默 skip：不合规状态本身已在 PR body
    # 标注块中对人可见，逐轮评论只会刷屏。存量 PR（机制上线前发布）无标注，
    # 不受影响。
    if has_contract_annotation(pr_context.body or ""):
        _logger.info(
            "Issue #%d PR body carries a pr-contract violation marker; skipping.",
            issue.number,
        )
        return MergeQueueOutcome(issue_number=issue.number, action="skipped_pr_contract_missing")

    # Step 2: auto sign-off (idempotent)
    if config.autopilot.auto_sign_off and not scoped_prd_auto_merge:
        _apply_auto_sign_off(
            _AutoSignOffRequest(
                issue=issue,
                pr_number=pr_number,
                pr_branch=pr_branch,
                pr_body=pr_context.body,
                comments=comments,
                github_client=github_client,
                scoped_prd_auto_merge=False,
            )
        )

    # Resolve the worktree for rebase + verification.
    try:
        worktree_path = create_or_reuse_worktree(repo_path, issue, config, process_runner)
    except Exception as exc:  # noqa: BLE001 - worktree failure is a soft skip.
        _logger.warning("Could not prepare worktree for Issue #%d: %s", issue.number, exc)
        return MergeQueueOutcome(issue_number=issue.number, action="skipped_no_worktree")
    if declaration is not None and declaration.sequence == "stack" and declaration.references:
        from backend.core.use_cases.upstream_delivery import recheck_publication

        try:
            recheck_publication(
                issue,
                github_client,
                config.labels,
                worktree_path=worktree_path,
                process_runner=process_runner,
                config=config,
            )
        except RuntimeError:
            return MergeQueueOutcome(issue_number=issue.number, action="skipped_stack_pending")

    # PRD hold：归档只代表代码落地（prd skill Machine Contract v6），人审项
    # 会带着空框一起归档。所以必须按 PRD 的实际位置（pending 或 archive）读清单——
    # 只看 pending 的话，已归档但人还没回答的 PR 会被照常 rebase 并合并，等于自动化
    # 替人验收。人审组的 ``[ ]`` 与误标成 ``[~]`` 的人审项都算没回答（保守口径）。
    prd_worktree_path = resolve_prd_worktree_path(issue, worktree_path)
    if prd_worktree_path is not None:
        checklist = parse_prd_checklist(prd_worktree_path.read_text(encoding="utf-8"))
        if checklist.human_pending_items and not scoped_prd_auto_merge:
            if config.labels.human_review not in issue.labels:
                github_client.edit_issue_labels(
                    issue.number,
                    add=[config.labels.human_review],
                )
            return MergeQueueOutcome(issue_number=issue.number, action="skipped_human_review")
        if not is_prd_archive_path(os.path.relpath(prd_worktree_path, worktree_path)):
            return MergeQueueOutcome(issue_number=issue.number, action="skipped_prd_pending")
    elif scoped_prd_auto_merge:
        return MergeQueueOutcome(issue_number=issue.number, action="skipped_prd_missing")
    if config.labels.human_review in issue.labels and can_auto_merge_issue(issue, config):
        github_client.edit_issue_labels(
            issue.number,
            remove=[config.labels.human_review],
        )

    # Step 3: rebase
    head_before = _safe_head_sha(worktree_path, process_runner)
    try:
        supervisor_issue = attach_prd_lifecycle_overrides(issue, repo_path)
        supervisor_config = config.for_next_agent_stage()
        resolved_supervisor_agent = resolve_supervisor_agent(
            supervisor_issue, supervisor_config, supervisor_agent
        )
        execute_rebase(
            issue=supervisor_issue,
            worktree_path=worktree_path,
            config=supervisor_config,
            process_runner=process_runner,
            pr_branch=pr_branch,
            expected_head=head_before or pr_context.head_sha,
            supervisor_agent=resolved_supervisor_agent,
            github_client=github_client,
        )
    except Exception as exc:  # noqa: BLE001 - rebase failures route through supervising.
        _logger.warning(
            "Rebase failed for Issue #%d; routing back to supervisor: %s", issue.number, exc
        )
        github_client.comment_issue(
            issue.number,
            f"## Agent Runner Merge Queue — Rebase Failed\n\n```text\n{exc}\n```\n",
        )
        transition_issue_workflow_state(
            github_client, issue.number, config, config.labels.supervising
        )
        return MergeQueueOutcome(issue_number=issue.number, action="rebase_failed")

    # The rebase force-pushes the branch, so the PR head moved. Refresh the
    # context before the forbidden-path diff: otherwise Step 5's
    # ``origin/base...<old-head>`` range still includes the commits the rebase
    # just removed (e.g. an upstream stack's commits after convergence), which
    # would falsely flag upstream paths as this PR's forbidden changes.
    refreshed_context = github_client.get_pull_request_context(pr_branch)
    if coordination_member is not None and not is_ordinary_queue_context_current(
        github_client, coordination_member, refreshed_context
    ):
        return MergeQueueOutcome(issue_number=issue.number, action="skipped_coordination_hold")
    if refreshed_context is not None:
        pr_context = refreshed_context

    # Step 4: full verification re-run
    verification_results = run_verification(worktree_path, config, process_runner)
    if any(result.return_code != 0 for result in verification_results):
        github_client.comment_issue(
            issue.number,
            "## Agent Runner Merge Queue — Verification Failed\n\n"
            "工作区重跑 verification_commands 失败；保留 ``agent/automated-review-passed`` 标签等待修复。\n",
        )
        return MergeQueueOutcome(issue_number=issue.number, action="verification_failed")
    if declaration is not None and declaration.references and declaration.sequence == "stack":
        from backend.core.use_cases.cross_repo_candidate_runtime import (
            record_candidate_commit_verification,
        )

        record_candidate_commit_verification(worktree_path, process_runner, True)

    if config.autopilot.auto_sign_off and scoped_prd_auto_merge:
        sign_off_updated = _apply_auto_sign_off(
            _AutoSignOffRequest(
                issue=issue,
                pr_number=pr_number,
                pr_branch=pr_branch,
                pr_body=pr_context.body,
                comments=comments,
                github_client=github_client,
                scoped_prd_auto_merge=True,
            )
        )
        if sign_off_updated:
            refreshed_after_sign_off = github_client.get_pull_request_context(pr_branch)
            if coordination_member is not None and not is_ordinary_queue_context_current(
                github_client, coordination_member, refreshed_after_sign_off
            ):
                return MergeQueueOutcome(
                    issue_number=issue.number, action="skipped_coordination_hold"
                )
            if refreshed_after_sign_off is not None:
                pr_context = refreshed_after_sign_off

    # Step 5: forbidden-path final scan against the PR diff
    diff_paths, diff_unavailable = _diff_paths(pr_context, config, process_runner, worktree_path)
    if diff_unavailable:
        # Fail closed: cannot determine forbidden-path safety without a real
        # PR diff, so we must not auto-merge — operator / repair agent should
        # investigate why the worktree cannot diff against the base ref.
        _logger.error(
            "Forbidden-path scan unavailable for Issue #%d PR #%d; blocking.",
            issue.number,
            pr_number,
        )
        github_client.edit_issue_labels(issue.number, add=[config.labels.blocked])
        github_client.comment_issue(
            issue.number,
            "## Agent Runner Merge Queue — Diff Unavailable\n\n"
            "无法解析 PR 相对 base 的 diff（base ref 未 fetch、head 漂移或 "
            "worktree 异常）。为安全起见 **永不自动合并**，已打 "
            "``agent/blocked``；请人工核查后重试。\n",
        )
        return MergeQueueOutcome(issue_number=issue.number, action="blocked_diff_unavailable")
    forbidden_hits = sorted({path for path in diff_paths if is_forbidden_path(path, config)})
    if forbidden_hits:
        github_client.edit_issue_labels(issue.number, add=[config.labels.blocked])
        github_client.comment_issue(
            issue.number,
            "## Agent Runner Merge Queue — Forbidden Path\n\n"
            "PR diff 命中 ``safety.forbidden_path_patterns`` 且未被 ``safety.forbidden_path_exceptions`` 覆盖，"
            "永不自动合并：\n\n" + "\n".join(f"- `{path}`" for path in forbidden_hits) + "\n",
        )
        return MergeQueueOutcome(issue_number=issue.number, action="blocked_forbidden")

    # Step 6: 先就绪 Draft PR，再读取可能由 Ready 事件触发的 GitHub checks。
    if pr_context.is_draft is None:
        _logger.warning("Merge queue cannot confirm draft state for PR #%d.", pr_number)
        return MergeQueueOutcome(issue_number=issue.number, action="waiting_for_pr_ready")
    if pr_context.is_draft is True:
        authorization_skip_action = merge_authorization_skip_action(
            github_client,
            issue,
            config,
            prd_anchor,
        )
        if authorization_skip_action is not None:
            return MergeQueueOutcome(
                issue_number=issue.number,
                action=authorization_skip_action,
            )
        if autopilot_hold_blocks(repo_id=repo_id, issue_number=issue.number):
            _logger.info(
                "Merge queue kept Draft PR #%d for Issue #%d under manual takeover hold.",
                pr_number,
                issue.number,
            )
            return MergeQueueOutcome(
                issue_number=issue.number,
                action="skipped_manual_takeover_hold",
            )

        ready_context = ensure_pull_request_ready(
            PullRequestReadinessRequest(
                github_client=github_client,
                issue_number=issue.number,
                pr_number=pr_number,
                pr_branch=pr_branch,
                comments=comments,
            )
        )
        if ready_context is None:
            return MergeQueueOutcome(issue_number=issue.number, action="waiting_for_pr_ready")
        if coordination_member is not None and not is_ordinary_queue_context_current(
            github_client, coordination_member, ready_context
        ):
            return MergeQueueOutcome(issue_number=issue.number, action="skipped_coordination_hold")
        pr_context = ready_context

    # 转为 Ready 后再读取 checks，避免沿用 Draft 阶段的旧状态。
    checks_green, latest_context = _wait_for_checks_green(
        pr_context,
        config,
        github_client,
        timeout_seconds=config.autopilot.merge_check_timeout_seconds,
    )
    if not checks_green:
        return MergeQueueOutcome(issue_number=issue.number, action="waiting_for_checks")
    if latest_context is None or latest_context.is_draft is not False:
        return MergeQueueOutcome(issue_number=issue.number, action="waiting_for_pr_ready")
    if coordination_member is not None and not is_ordinary_queue_context_current(
        github_client, coordination_member, latest_context
    ):
        return MergeQueueOutcome(issue_number=issue.number, action="skipped_coordination_hold")

    # Step 7: checks 等待期间复核 Issue 授权、PRD 锚点和人工接管闸门。
    # PR checks can take a long time. Re-read the Issue immediately before merge so
    # removing the Issue-level authorization while checks are running revokes this pass.
    authorization_skip_action = merge_authorization_skip_action(
        github_client,
        issue,
        config,
        prd_anchor,
    )
    if authorization_skip_action is not None:
        return MergeQueueOutcome(issue_number=issue.number, action=authorization_skip_action)

    # 人工接管可能在长时间检查期间被另一个 Console/runner 进程请求。最终合并
    # 边界再次回读共享 hold，避免队列使用入口处的旧快照继续 merge。
    if autopilot_hold_blocks(repo_id=repo_id, issue_number=issue.number):
        _logger.info(
            "Merge queue stopped Issue #%d at the merge boundary: manual takeover hold.",
            issue.number,
        )
        return MergeQueueOutcome(issue_number=issue.number, action="skipped_manual_takeover_hold")

    from backend.core.use_cases.upstream_delivery import recheck_publication

    try:
        verified_head = recheck_publication(
            issue,
            github_client,
            config.labels,
            worktree_path=worktree_path,
            process_runner=process_runner,
            config=config,
        )
    except RuntimeError:
        return MergeQueueOutcome(issue_number=issue.number, action="skipped_dependencies")
    if verified_head is not None and latest_context.head_sha != verified_head:
        return MergeQueueOutcome(issue_number=issue.number, action="skipped_stack_pending")
    # Step 8: squash merge + audit
    try:
        github_client.merge_pull_request(
            pr_number,
            method=config.autopilot.merge_method,
            **({"expected_head": verified_head} if verified_head is not None else {}),
        )
    except Exception as exc:  # noqa: BLE001 - runtime errors route through blocked.
        _logger.error("Merge failed for Issue #%d PR #%d: %s", issue.number, pr_number, exc)
        github_client.comment_issue(
            issue.number,
            f"## Agent Runner Merge Queue — Merge Failed\n\n```text\n{exc}\n```\n",
        )
        transition_issue_workflow_state(github_client, issue.number, config, config.labels.blocked)
        return MergeQueueOutcome(issue_number=issue.number, action="merge_failed")

    head_after_merge = _safe_head_sha(worktree_path, process_runner) or pr_context.head_sha
    new_comments = github_client.list_issue_comments(issue.number)
    auto_sign_off_marker = ""
    if any(_AUTO_SIGN_OFF_MARKER in comment for comment in new_comments):
        auto_sign_off_marker = (
            "\n\n<!-- kc:auto-sign-off version=1 stage=merged verifier_gate="
            f"{'skipped' if scoped_prd_auto_merge else 'passed'} -->"
        )
    merge_summary = (
        "已通过合并队列门禁并被 ``squash`` 合并；独立 verifier 按 PRD 显式授权跳过。"
        if scoped_prd_auto_merge
        else "已通过合并队列的 8 步门禁链并被 ``squash`` 合并。"
    )
    github_client.comment_issue(
        issue.number,
        "## Agent Runner Auto-Merged\n\n"
        f"PR #​{pr_number} {merge_summary}\n"
        f"Head: `{head_after_merge}`\n"
        f"Branch: `{pr_branch}`\n\n"
        + format_event_marker(
            phase=_MERGED_EVENT_PHASE,
            cycle=0,
            head_sha=head_after_merge,
            pr_branch=pr_branch,
            action="merged_squash",
        )
        + auto_sign_off_marker,
    )
    transition_issue_workflow_state(
        github_client,
        issue.number,
        config,
        config.labels.review,  # any non-blocked durable state — Issue is now handled
    )
    # Best-effort: drop the now-stale `agent/automated-review-passed` label since the PR is merged.
    try:
        github_client.edit_issue_labels(
            issue.number,
            remove=[config.labels.review, config.labels.human_review],
        )
    except Exception as exc:  # noqa: BLE001
        _logger.warning(
            "Could not drop %s label from Issue #%d: %s", config.labels.review, issue.number, exc
        )

    _logger.info(
        "Issue #%d PR #%d auto-merged into %s.", issue.number, pr_number, config.git.base_branch
    )
    return MergeQueueOutcome(issue_number=issue.number, action="merged")


def _ensure_worktree(
    repo_path: Path,
    issue: IssueSummary,
    config: AppConfig,
    process_runner: IProcessRunner,
    pr_branch: str,
) -> Path | None:
    """Return the worktree path for an Issue, creating if needed.

    This is a thin convenience wrapper around
    :func:`create_or_reuse_worktree` that returns ``None`` on failure rather
    than raising, mirroring the merge queue's soft-skip policy for missing
    worktrees. ``pr_branch`` is currently informational only — the create
    helper derives the branch from the issue number.

    Args:
        repo_path: Target repository path.
        issue: The Issue being processed.
        config: Application configuration.
        process_runner: Process runner.
        pr_branch: PR branch name (kept for API symmetry).

    Returns:
        The worktree path, or ``None`` if it could not be prepared.
    """
    del pr_branch  # pragma: no cover - API symmetry, not used.
    try:
        return create_or_reuse_worktree(repo_path, issue, config, process_runner)
    except Exception:  # noqa: BLE001 - soft skip.
        return None


def _safe_head_sha(worktree_path: Path, process_runner: IProcessRunner) -> str | None:
    """Return the current HEAD SHA in a worktree, or None on failure."""
    try:
        result = process_runner.run(["git", "rev-parse", "HEAD"], cwd=worktree_path, check=False)
    except subprocess.CalledProcessError:
        return None
    if result.return_code != 0:
        return None
    head_text = result.stdout.strip()
    return head_text or None


def record_merge_queue_outcomes(
    *,
    run_history_store: IRunHistoryStore | None,
    repo_id: str,
    outcomes: list[MergeQueueOutcome],
) -> None:
    """把合并队列结果映射为生命周期事件（旁路）。

    合并队列现在由主守护进程直接推进，因此事件记录也从 daemon 侧调用本函数；
    跳过类结果不写事件，避免用"没发生的事"制造时间线噪声。

    Args:
        run_history_store: 生命周期事件存储；``None`` 表示本轮不记录。
        repo_id: 稳定仓库 id。
        outcomes: 本轮合并队列的处理结果。
    """
    if run_history_store is None:
        return
    for outcome in outcomes:
        action = outcome.action
        if action.startswith("skipped_"):
            continue
        detail = {"merge_action": action}
        if action == "merged":
            record_lifecycle_terminal(
                store=run_history_store,
                repo_id=repo_id,
                prd_path="",
                issue_number=outcome.issue_number,
                trigger="merge_queue",
                event_type=LifecycleEventType.MERGED,
                outcome="completed",
                actor="merge_queue",
                detail=detail,
            )
        elif action == "blocked_forbidden":
            record_lifecycle_terminal(
                store=run_history_store,
                repo_id=repo_id,
                prd_path="",
                issue_number=outcome.issue_number,
                trigger="merge_queue",
                event_type=LifecycleEventType.BLOCKED,
                outcome="blocked",
                actor="merge_queue",
                detail=detail,
            )
        else:
            record_lifecycle_event(
                store=run_history_store,
                repo_id=repo_id,
                prd_path="",
                issue_number=outcome.issue_number,
                trigger="merge_queue",
                event_type=LifecycleEventType.MERGE_STARTED,
                actor="merge_queue",
                event_key=f"merge_started:{outcome.issue_number}:{action}",
                detail=detail,
            )
