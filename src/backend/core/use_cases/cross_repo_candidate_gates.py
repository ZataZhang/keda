"""跨仓候选的提交前核对、取消收敛与正式交付资格门禁。"""

from __future__ import annotations

import logging
import shutil
from dataclasses import dataclass, replace
from pathlib import Path

from backend.core.shared.interfaces.agent_runner import IGitHubClient, IProcessRunner
from backend.core.shared.models.agent_runner import AppConfig, IssueSummary
from backend.core.use_cases.agent_runner_dependencies import parse_dependency_marker
from backend.core.use_cases.agent_runner_git import get_current_branch
from backend.core.use_cases.cross_repo_candidate_git import (
    DiffCheckSpec,
    downstream_diff_violation,
    formal_git_remote,
    git_output,
    is_clean_downstream_tree,
    remote_branch_tip,
)
from backend.core.use_cases.cross_repo_candidate_policy import (
    is_cross_repo_stack,
    safe_candidate_wait_code,
)
from backend.core.use_cases.cross_repo_candidate_store import (
    CandidateStackPausedError,
    CandidateStore,
)
from backend.core.use_cases.issue_workspace import resolve_issue_branch
from backend.core.use_cases.upstream_delivery import (
    authorized_source_for,
    evaluate_cross_repo_stack_source,
    read_upstream_candidate,
    verified_delivery_graph,
)
from backend.infrastructure.candidate_service import CandidateServiceManager

_logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class CandidateCommitCheck:
    """提交代理核对候选状态时所需的调用侧信息。

    Attributes:
        branch: 提交目标分支。
        github_client: 可选已注入的 GitHub 端口（避免在审查/提交路径重建客户端）。
        repo_path: 可选主仓库路径（用于创建读取端口与定位授权 consumer）。
    """

    branch: str
    github_client: IGitHubClient | None = None
    repo_path: Path | None = None


def _resolve_runtime_client(
    worktree_path: Path, process_runner: IProcessRunner, check: CandidateCommitCheck
) -> tuple[IGitHubClient, dict]:
    """解析提交/交付门禁使用的 GitHub 客户端与需求标记字典。"""
    store = CandidateStore()
    requirement = store.load_requirement(worktree_path)
    main_repo = Path(requirement.get("repo_path") or str(check.repo_path or worktree_path))
    if check.github_client is not None:
        return check.github_client, requirement
    from backend.core.use_cases.agent_runner_factory import create_github_client

    return create_github_client(main_repo, process_runner), requirement


def ensure_cross_repo_candidate_commit_ready(
    worktree_path: Path,
    issue: IssueSummary,
    process_runner: IProcessRunner,
    check: CandidateCommitCheck,
) -> None:
    """在 ``git add`` 前核对候选提交、配置与租约；漂移时原样保留未提交改动。

    Args:
        worktree_path: 下游工作树路径。
        issue: 当前下游任务。
        process_runner: 进程端口。
        check: 提交核对上下文（分支、可选客户端与主仓库路径）。

    Raises:
        CandidateStackPausedError: 租约缺失/被替换、候选漂移、取消或正式来源失效。
    """
    store = CandidateStore()
    if not store.is_required(worktree_path):
        if is_cross_repo_stack(parse_dependency_marker(issue.body)):
            raise CandidateStackPausedError("cross_repo_stack_environment_not_prepared")
        return
    lease = store.load_lease(worktree_path, strict=True)
    report = store.load_report(worktree_path)
    resolved_wt = str(worktree_path.resolve())
    if (
        lease is None
        or report is None
        or not report.matches_isolation(lease)
        or not lease.matches_task(issue.url, check.branch, resolved_wt)
    ):
        raise CandidateStackPausedError("lease_missing_or_task_mismatch")
    client, _ = _resolve_runtime_client(worktree_path, process_runner, check)
    declaration = parse_dependency_marker(issue.body)
    if declaration is None or not declaration.references:
        raise CandidateStackPausedError("stack_declaration_missing")
    reference = declaration.references[0]
    try:
        source, _ = authorized_source_for(reference, client.delivery_sources())
    except Exception as exc:
        raise CandidateStackPausedError("commit_source_unverified") from exc
    candidate, reason = read_upstream_candidate(reference, client)

    if lease.state == "active":
        usable = (
            candidate is not None
            and not reason
            and candidate.state == "open"
            and lease.matches_candidate(
                candidate.head_sha,
                str(source.get("stack_config_version")),
                source_node_id=candidate.source_node_id,
                source_slug=candidate.source_slug,
                pr_number=candidate.pr_number,
                base_branch=candidate.base_branch,
            )
            and report.mode == "candidate"
            and report.status == "ready"
            and report.lease_id == lease.lease_id
            and report.generation == lease.generation
        )
        if not usable:
            services = CandidateServiceManager()
            stopped_cleanly = True
            if lease.service is not None:
                stopped_cleanly = services.stop(lease.service)
            next_state = "cancelled" if reason == "upstream_closed_unmerged" else "invalidated"
            updated_lease = replace(
                lease,
                state=next_state,
                service=None if stopped_cleanly else lease.service,
            )
            store.write_lease(worktree_path, updated_lease)
            store.write_report(
                worktree_path,
                replace(
                    report,
                    status="cancelled" if next_state == "cancelled" else "invalidated",
                    invalidated_reason="upstream_closed_unmerged"
                    if next_state == "cancelled"
                    else "candidate_drift_at_commit",
                    checks_passed=False,
                    child_env=(),
                ),
            )
            raise CandidateStackPausedError("candidate_drift_or_cancelled_before_commit")
        return

    if lease.state == "merged_final":
        final_usable = (
            candidate is not None
            and candidate.state == "merged"
            and not reason
            and candidate.merge_sha == report.merge_sha
            and report.mode == "final"
            and report.status == "final_verified"
            and report.checks_passed
            and report.config_version == source.get("stack_config_version")
            and report.lease_id == lease.lease_id
            and report.merge_sha == lease.merge_sha
        )
        if not final_usable:
            store.write_report(
                worktree_path,
                replace(
                    report,
                    status="invalidated",
                    invalidated_reason="final_source_drift_before_commit",
                    checks_passed=False,
                    child_env=(),
                ),
            )
            store.write_lease(worktree_path, replace(lease, state="invalidated"))
            raise CandidateStackPausedError("final_source_drift_before_commit")
        return
    raise CandidateStackPausedError("lease_state_not_committable")


def record_candidate_commit_verification(
    worktree_path: Path, process_runner: IProcessRunner, verified: bool
) -> None:
    """提交代理验证并提交成功后，把报告绑定到最新提交/tree。

    Args:
        worktree_path: 下游工作树路径。
        process_runner: 进程端口。
        verified: 本次 staged 验证是否通过；未通过时不刷新报告。
    """
    if not verified:
        return
    store = CandidateStore()
    if not store.is_required(worktree_path):
        return
    report = store.load_report(worktree_path)
    lease = store.load_lease(worktree_path, strict=False)
    if (
        report is None
        or lease is None
        or not report.matches_isolation(lease)
        or report.status not in ("ready", "final_verified")
    ):
        return
    verified_head = git_output(process_runner, ["rev-parse", "HEAD"], worktree_path)
    verified_tree = git_output(process_runner, ["rev-parse", "HEAD^{tree}"], worktree_path)
    store.write_report(
        worktree_path,
        replace(
            report,
            verified_head_sha=verified_head,
            verified_tree_sha=verified_tree,
            checks_passed=True,
        ),
        archive=False,
    )


def reconcile_cross_repo_stack_pause(
    repo_path: Path,
    issue: IssueSummary,
    github_client: IGitHubClient,
    process_runner: IProcessRunner,
) -> dict[str, object]:
    """在依赖未满足拦截执行前收敛已暂停候选的自有进程与租约。

    用于 daemon 依赖等待分支与定向 ``kc run`` 被依赖拦截时的真实清理边界。
    只停止身份可核实的自有进程组；租约损坏、归属不符或进程身份不符时不发任何信号。
    绝不删除工作树文件或执行 git reset。

    Args:
        repo_path: 下游主仓库根目录。
        issue: 当前下游 Issue。
        github_client: GitHub 读取端口。
        process_runner: 进程端口。

    Returns:
        dict[str, object]: 脱敏清理结果摘要（是否定位工作树、是否清理自有服务等）。
    """
    from backend.core.use_cases.backlog_prd_worktree import list_worktrees

    summary: dict[str, object] = {"found": False, "stopped_owned_service": False, "paused": False}
    declaration = parse_dependency_marker(issue.body)
    if not is_cross_repo_stack(declaration):
        return summary
    branch = resolve_issue_branch(repo_path, issue)
    worktree_list = list_worktrees(process_runner, repo_path)
    matched_paths = [entry.path for entry in worktree_list.entries if entry.branch == branch]
    if len(matched_paths) != 1:
        return summary
    worktree_path = matched_paths[0].resolve()
    store = CandidateStore()
    summary["found"] = store.is_required(worktree_path) or (worktree_path / ".git").exists()
    if not store.is_required(worktree_path):
        return summary
    summary["found"] = True
    try:
        lease = store.load_lease(worktree_path, strict=True)
        report = store.load_report(worktree_path)
    except CandidateStackPausedError:
        _logger.warning("Candidate lease unreadable during pause reconciliation; no signals sent.")
        return summary
    if lease is None or not lease.matches_task(issue.url, branch, str(worktree_path)):
        return summary
    candidate, reason = read_upstream_candidate(declaration.references[0], github_client)
    stack_ok, _ = evaluate_cross_repo_stack_source(declaration.references[0], github_client)
    if stack_ok and reason == "" and candidate is not None:
        if (
            lease.state == "active"
            and candidate.state == "open"
            and lease.head_sha == candidate.head_sha
        ):
            return summary
    if (
        lease.state in ("merged_final", "final_preparing", "final_failed")
        and candidate is not None
        and candidate.state == "merged"
    ):
        # 正式来源复验/失败记录保持原样（交付门禁按 final_verified + checks_passed 判资格）。
        return summary
    stopped_cleanly = True
    if lease.service is not None:
        stopped_cleanly = CandidateServiceManager().stop(lease.service)
        summary["stopped_owned_service"] = stopped_cleanly
    next_state = "cancelled" if reason == "upstream_closed_unmerged" else "invalidated"
    store.write_lease(
        worktree_path,
        replace(lease, state=next_state, service=None if stopped_cleanly else lease.service),
    )
    if report is not None and report.lease_id == lease.lease_id:
        store.write_report(
            worktree_path,
            replace(
                report,
                status="cancelled" if next_state == "cancelled" else "invalidated",
                invalidated_reason=safe_candidate_wait_code(reason or "candidate_not_ready"),
                checks_passed=False,
                child_env=(),
            ),
        )
    summary["paused"] = True
    return summary


@dataclass(frozen=True)
class FinalDeliveryCheckRequest:
    """正式来源交付门禁的输入；预览可指定目标基线以禁止 fetch。"""

    worktree_path: Path
    issue: IssueSummary
    client: IGitHubClient
    process_runner: IProcessRunner
    config: AppConfig
    preview_base_sha: str | None = None


def ensure_final_source_delivery_ready(request: FinalDeliveryCheckRequest) -> str | None:
    """在推送/发布/合并边界确认已绑定正式合入来源并完成最新树重验（FR-4）。

    Args:
        request: 正式交付核对请求（工作树、Issue、GitHub 端口、进程端口与配置）。

    Returns:
        当前正式报告绑定的下游提交。非跨仓任务返回 None。

    Raises:
        RuntimeError: 上游未合入/未验收、报告非正式来源、HEAD/tree 或远端 base 漂移、
            diff 混入候选路径/地址/锁文件改动时抛出。
    """
    worktree_path = request.worktree_path
    issue = request.issue
    client = request.client
    process_runner = request.process_runner
    declaration = parse_dependency_marker(issue.body)
    if not is_cross_repo_stack(declaration):
        return
    assert declaration is not None
    if not verified_delivery_graph(declaration.references, client):
        raise CandidateStackPausedError(
            "Candidate results cannot deliver; upstream merge/acceptance required."
        )
    store = CandidateStore()
    lease = store.load_lease(worktree_path, strict=True)
    report = store.load_report(worktree_path)
    branch = get_current_branch(worktree_path, process_runner)
    if (
        lease is None
        or report is None
        or not report.matches_isolation(lease)
        or not lease.matches_task(issue.url, branch, str(worktree_path.resolve()))
        or lease.state != "merged_final"
        or report.mode != "final"
        or report.status != "final_verified"
        or not report.checks_passed
        or report.lease_id != lease.lease_id
        or report.generation != lease.generation
        or lease.merge_sha != report.merge_sha
    ):
        raise CandidateStackPausedError(
            "Cross-repository stack requires final-source verification evidence."
        )
    reference = declaration.references[0]
    candidate, reason = read_upstream_candidate(reference, client)
    if (
        candidate is None
        or reason
        or candidate.state != "merged"
        or candidate.merge_sha != report.merge_sha
    ):
        raise CandidateStackPausedError(
            "Final-source merge evidence changed or cannot be verified."
        )
    source, _ = authorized_source_for(reference, client.delivery_sources())
    if report.config_version != source.get("stack_config_version"):
        raise CandidateStackPausedError(
            "Environment config version changed after final-source verification."
        )
    current_head = git_output(process_runner, ["rev-parse", "HEAD"], worktree_path)
    current_tree = git_output(process_runner, ["rev-parse", "HEAD^{tree}"], worktree_path)
    if current_head != report.verified_head_sha or current_tree != report.verified_tree_sha:
        raise CandidateStackPausedError(
            "Downstream HEAD/tree changed after final-source verification."
        )
    if not is_clean_downstream_tree(worktree_path, process_runner):
        raise CandidateStackPausedError("Downstream worktree has unverified uncommitted changes.")
    git_remote = formal_git_remote(source)
    remote_base_tip = remote_branch_tip(
        process_runner,
        git_remote,
        candidate.base_branch,
        store.state_dir(worktree_path) / "scratch",
    )
    if remote_base_tip != report.base_head_sha:
        raise CandidateStackPausedError(
            "Upstream base branch moved after final-source verification; revalidate."
        )
    diff_reason = downstream_diff_violation(
        worktree_path,
        process_runner,
        DiffCheckSpec(
            remote=request.config.git.remote or "origin",
            base_branch=request.config.worktree.base_branch or request.config.git.base_branch,
            candidate_head_sha=candidate.head_sha,
            state_dir=store.state_dir(worktree_path),
            expected_base_sha=request.preview_base_sha,
        ),
    )
    if diff_reason:
        raise CandidateStackPausedError(
            f"Final delivery diff contains forbidden candidate artifact: {diff_reason}"
        )
    return report.verified_head_sha


def cleanup_candidate_owned_environment(worktree_path: Path) -> dict[str, int]:
    """停用并清理指定工作树内的候选临时服务与运行目录（不动下游文件与索引）。

    仅停止 ``CandidateServiceManager.is_owned`` 核实的进程组；仅删除
    ``.agent-runner/cross-repo-candidate/runs/`` 下以数字代数开头的直属子目录。
    清理后租约标为 ``cleaned``、报告清空子进程环境，后续验证拒绝共享回退。

    Args:
        worktree_path: 目标下游工作树路径。

    Returns:
        dict[str, int]: 已停止自有服务数与已删除运行目录数。
    """
    store = CandidateStore()
    lease = store.load_lease(worktree_path, strict=False)
    report = store.load_report(worktree_path)
    stopped = 0
    if lease is not None and lease.service is not None:
        if CandidateServiceManager().stop(lease.service):
            stopped = 1
    removed_dirs = 0
    state_dir = store.state_dir(worktree_path).resolve()
    runs_root = (state_dir / "runs").resolve()
    if runs_root.is_dir() and not runs_root.is_symlink():
        for child in sorted(runs_root.iterdir()):
            if (
                child.is_dir()
                and not child.is_symlink()
                and child.parent.resolve() == runs_root
                and child.name.split("-", 1)[0].isdigit()
            ):
                shutil.rmtree(child)
                removed_dirs += 1
    if lease is not None:
        store.write_lease(worktree_path, replace(lease, state="cleaned", service=None))
    if report is not None:
        store.write_report(
            worktree_path,
            replace(
                report,
                status="invalidated",
                invalidated_reason="operator_cleanup",
                checks_passed=False,
                child_env=(),
            ),
            archive=False,
        )
    return {"stopped_services": stopped, "removed_run_dirs": removed_dirs}
