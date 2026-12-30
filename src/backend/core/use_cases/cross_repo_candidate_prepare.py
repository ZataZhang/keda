"""跨仓候选环境的准备、漂移冻结重备与正式来源复验编排。"""

from __future__ import annotations

import logging
import time
import uuid
from dataclasses import dataclass, replace
from pathlib import Path

from backend.core.shared.models.agent_runner import CommandResult
from backend.core.shared.models.cross_repo_candidate import (
    CandidateLease,
    CandidateReport,
    UpstreamCandidate,
)
from backend.core.use_cases.agent_runner_dependencies import parse_dependency_marker
from backend.core.use_cases.agent_runner_git import run_verification
from backend.core.use_cases.cross_repo_candidate_build import (
    CandidateBuildError,
    CandidateBuildRequest,
    GitCheckoutSpec,
    build_candidate_consumers,
    checkout_verified_commit,
)
from backend.core.use_cases.cross_repo_candidate_git import (
    CandidateRuntimeContext,
    DiffCheckSpec,
    candidate_git_remote,
    downstream_diff_violation,
    formal_git_remote,
    freeze_and_store,
    git_output,
    is_clean_downstream_tree,
    link_task_npm_packages,
    now_iso,
    remote_branch_tip,
    remove_previous_run_dir,
    service_handle_from_dict,
)
from backend.core.use_cases.cross_repo_candidate_policy import (
    CandidateBindingContext,
    candidate_lease_usable,
    candidate_source_policy_error,
    is_cross_repo_stack,
    safe_candidate_wait_code,
    validate_stack_declaration_shape,
)
from backend.core.use_cases.cross_repo_candidate_store import (
    CandidateRequirement,
    CandidateStackPausedError,
    CandidateStore,
)
from backend.core.use_cases.issue_workspace import resolve_issue_branch
from backend.core.use_cases.upstream_delivery import (
    authorized_source_for,
    read_upstream_candidate,
    verified_delivery_graph,
)
from backend.infrastructure.candidate_sandbox import CandidateSandbox

_logger = logging.getLogger(__name__)


def _verification_results_pass(
    configured_commands: tuple, results: tuple[CommandResult, ...]
) -> bool:
    """正式复验必须至少执行一条配置命令且全部成功。"""
    return (
        bool(configured_commands)
        and len(results) == len(configured_commands)
        and all(result.return_code == 0 for result in results)
    )


@dataclass(frozen=True)
class _PreparedSource:
    """一次成功构建与探针的中间结果。"""

    run_dir: Path
    git_remote: str
    branch_tip_sha: str
    source_tree_sha: str
    outcome: object


def _build_source_environment(
    context: CandidateRuntimeContext,
    source: dict,
    *,
    mode: str,
    git_remote: str,
    ref_name: str,
    commit_sha: str,
    verify_base_ancestor: bool,
    run_dir: Path,
) -> _PreparedSource:
    """在独占目录中检出已核实提交并构建四类消费者证明。"""
    services = context.services()
    run_dir.mkdir(parents=True, exist_ok=False)
    branch_tip, tree_sha = checkout_verified_commit(
        GitCheckoutSpec(
            git_remote=git_remote,
            ref_name=ref_name,
            commit_sha=commit_sha,
            source_dir=run_dir / "source",
            verify_ancestor_of_base=verify_base_ancestor,
        ),
        context.process_runner,
        run_dir / "home",
    )
    outcome = build_candidate_consumers(
        CandidateBuildRequest(
            source_dir=run_dir / "source",
            run_dir=run_dir,
            source_policy=source,
            mode=mode,
            git_remote=git_remote,
        ),
        context.process_runner,
        services,
    )
    return _PreparedSource(
        run_dir=run_dir,
        git_remote=git_remote,
        branch_tip_sha=branch_tip,
        source_tree_sha=tree_sha,
        outcome=outcome,
    )


def _prepare_open_candidate(
    context: CandidateRuntimeContext, source: dict, candidate: UpstreamCandidate, branch: str
) -> CandidateReport:
    """准备或复用开放候选的隔离环境，先冻结旧报告再为新 head 重建。"""
    store = CandidateStore()
    worktree_path = context.worktree_path
    services = context.services()
    existing = store.load_lease(worktree_path, strict=True)
    old_report = store.load_report(worktree_path)
    resolved_wt = str(worktree_path.resolve())
    if existing is not None and not existing.matches_task(context.issue.url, branch, resolved_wt):
        raise CandidateStackPausedError("lease_belongs_to_other_task_branch_or_worktree")

    binding_context = CandidateBindingContext(
        issue_url=context.issue.url,
        branch=branch,
        worktree_path=resolved_wt,
        head_sha=candidate.head_sha,
        config_version=str(source["stack_config_version"]),
        source_node_id=candidate.source_node_id,
        source_slug=candidate.source_slug,
        pr_number=candidate.pr_number,
        base_branch=candidate.base_branch,
    )
    if (
        existing is not None
        and old_report is not None
        and candidate_lease_usable(existing, binding_context, old_report)
        and (existing.service is None or services.is_owned(existing.service))
    ):
        return old_report

    if existing is not None:
        remaining = services.stop_or_retain(existing.service)
        frozen = replace(existing, state="invalidated", service=remaining)
        freeze_and_store(store, worktree_path, frozen, old_report)
        if remaining is not None:
            raise CandidateStackPausedError("candidate_service_cleanup_unconfirmed")

    generation = (existing.generation if existing is not None else 0) + 1
    lease_id = uuid.uuid4().hex
    run_dir = store.state_dir(worktree_path) / "runs" / f"{generation}-{candidate.head_sha[:12]}"
    provisional_lease = CandidateLease(
        lease_id=lease_id,
        issue_url=context.issue.url,
        issue_number=context.issue.number,
        branch=branch,
        worktree_path=resolved_wt,
        source_node_id=str(source["node_id"]),
        source_slug=str(source["slug"]),
        pr_number=candidate.pr_number,
        base_branch=candidate.base_branch,
        head_sha=candidate.head_sha,
        config_version=str(source["stack_config_version"]),
        state="preparing",
        generation=generation,
        created_at=now_iso(),
        run_dir=str(run_dir),
    )
    store.write_lease(worktree_path, provisional_lease)
    git_remote = candidate_git_remote(source, candidate)
    started_mono = time.monotonic()
    try:
        prepared = _build_source_environment(
            context,
            source,
            mode="candidate",
            git_remote=git_remote,
            ref_name=candidate.head_ref_name,
            commit_sha=candidate.head_sha,
            verify_base_ancestor=False,
            run_dir=run_dir,
        )
    except Exception as exc:
        _logger.warning("Cross-repo candidate preparation failed: %s", exc)
        store.write_lease(worktree_path, replace(provisional_lease, state="invalidated"))
        store.write_report(
            worktree_path,
            CandidateReport(
                mode="candidate",
                status="invalidated",
                lease_id=lease_id,
                generation=generation,
                head_sha=candidate.head_sha,
                merge_sha="",
                base_branch=candidate.base_branch,
                config_version=str(source["stack_config_version"]),
                base_head_sha="",
                verified_head_sha="",
                verified_tree_sha="",
                created_at=now_iso(),
                run_dir=str(run_dir),
                invalidated_reason="candidate_preparation_failed",
                checks_passed=False,
            ),
        )
        raise CandidateStackPausedError("candidate_preparation_failed") from exc

    verified_head = git_output(context.process_runner, ["rev-parse", "HEAD"], worktree_path)
    verified_tree = git_output(context.process_runner, ["rev-parse", "HEAD^{tree}"], worktree_path)
    new_report = CandidateReport(
        mode="candidate",
        status="ready",
        lease_id=lease_id,
        generation=generation,
        head_sha=candidate.head_sha,
        merge_sha="",
        base_branch=candidate.base_branch,
        config_version=str(source["stack_config_version"]),
        base_head_sha=prepared.branch_tip_sha,
        verified_head_sha=verified_head,
        verified_tree_sha=verified_tree,
        created_at=now_iso(),
        consumer_proofs=prepared.outcome.proofs,
        child_env=tuple(sorted(prepared.outcome.child_env.items())),
        run_dir=str(run_dir),
        elapsed_ms=int((time.monotonic() - started_mono) * 1000),
        external_requests=0,
        checks_passed=False,
    )
    new_lease = replace(
        provisional_lease,
        state="active",
        service=service_handle_from_dict(prepared.outcome.service_handle_dict),
    )
    store.write_report(worktree_path, new_report)
    store.write_lease(worktree_path, new_lease)
    remove_previous_run_dir(store, worktree_path, existing)
    return new_report


def _prepare_final_environment(
    context: CandidateRuntimeContext, source: dict, candidate: UpstreamCandidate, branch: str
) -> CandidateReport:
    """移除候选覆盖，绑定合入提交并按正式来源重跑依赖与业务验证。"""
    store = CandidateStore()
    worktree_path = context.worktree_path
    services = context.services()
    existing = store.load_lease(worktree_path, strict=True)
    old_report = store.load_report(worktree_path)
    resolved_wt = str(worktree_path.resolve())
    if existing is not None and not existing.matches_task(context.issue.url, branch, resolved_wt):
        raise CandidateStackPausedError("lease_belongs_to_other_task_branch_or_worktree")

    git_remote = formal_git_remote(source)
    merge_sha = candidate.merge_sha
    base_branch = candidate.base_branch
    config_version = str(source["stack_config_version"])

    if (
        existing is not None
        and existing.state == "merged_final"
        and old_report is not None
        and old_report.matches_isolation(existing)
        and old_report.mode == "final"
        and old_report.status == "final_verified"
        and old_report.checks_passed
        and old_report.merge_sha == merge_sha
        and old_report.config_version == config_version
    ):
        remote_base_tip = remote_branch_tip(
            context.process_runner,
            git_remote,
            base_branch,
            store.state_dir(worktree_path) / "scratch",
        )
        current_head = git_output(context.process_runner, ["rev-parse", "HEAD"], worktree_path)
        current_tree = git_output(
            context.process_runner, ["rev-parse", "HEAD^{tree}"], worktree_path
        )
        if (
            remote_base_tip == old_report.base_head_sha
            and current_head == old_report.verified_head_sha
            and current_tree == old_report.verified_tree_sha
            and is_clean_downstream_tree(worktree_path, context.process_runner)
        ):
            return old_report

    if existing is not None and existing.service is not None:
        remaining = services.stop_or_retain(existing.service)
        existing = replace(existing, state="invalidated", service=remaining)
        if remaining is not None:
            freeze_and_store(store, worktree_path, existing, old_report)
            raise CandidateStackPausedError("candidate_service_cleanup_unconfirmed")
        store.write_lease(worktree_path, existing)
    if existing is not None and old_report is not None and old_report.mode == "candidate":
        freeze_and_store(
            store,
            worktree_path,
            replace(existing, state="invalidated"),
            replace(old_report, invalidated_reason="switched_to_merged_formal_source"),
        )

    generation = (existing.generation if existing is not None else 0) + 1
    lease_id = uuid.uuid4().hex
    run_dir = store.state_dir(worktree_path) / "runs" / f"{generation}-{merge_sha[:12]}-final"
    provisional_lease = CandidateLease(
        lease_id=lease_id,
        issue_url=context.issue.url,
        issue_number=context.issue.number,
        branch=branch,
        worktree_path=resolved_wt,
        source_node_id=str(source["node_id"]),
        source_slug=str(source["slug"]),
        pr_number=candidate.pr_number,
        base_branch=base_branch,
        head_sha=merge_sha,
        config_version=config_version,
        state="final_preparing",
        generation=generation,
        created_at=now_iso(),
        merge_sha=merge_sha,
        run_dir=str(run_dir),
    )
    store.write_lease(worktree_path, provisional_lease)
    started_mono = time.monotonic()
    failure_reason = ""
    prepared: _PreparedSource | None = None
    verification_ok = False
    diff_reason = ""
    try:
        prepared = _build_source_environment(
            context,
            source,
            mode="final",
            git_remote=git_remote,
            ref_name=base_branch,
            commit_sha=merge_sha,
            verify_base_ancestor=True,
            run_dir=run_dir,
        )
        remote_base_tip = remote_branch_tip(
            context.process_runner, git_remote, base_branch, run_dir / "scratch"
        )
        if prepared.branch_tip_sha != remote_base_tip:
            raise CandidateBuildError("base_branch_moved_during_preparation")
        link_task_npm_packages(
            worktree_path,
            context.process_runner,
            prepared.outcome.child_env,
            str(run_dir),
        )
        verification_results = run_verification(
            worktree_path,
            context.config,
            context.process_runner,
            env_overrides=prepared.outcome.child_env,
        )
        verification_log_lines: list[str] = []
        for index, entry in enumerate(verification_results, start=1):
            verification_log_lines.append(
                f"--- check {index} exit={entry.return_code} ---\n{entry.stdout}\n{entry.stderr}"
            )
        with (run_dir / "final-verification.log").open("x", encoding="utf-8") as log:
            log.write("\n".join(verification_log_lines))
        verification_ok = _verification_results_pass(
            context.config.runner.verification_commands, tuple(verification_results)
        )
        diff_reason = downstream_diff_violation(
            worktree_path,
            context.process_runner,
            DiffCheckSpec(
                remote=context.config.git.remote or "origin",
                base_branch=context.config.worktree.base_branch or context.config.git.base_branch,
                candidate_head_sha=candidate.head_sha,
                state_dir=store.state_dir(worktree_path),
            ),
        )
        if diff_reason:
            verification_ok = False
            failure_reason = diff_reason
        elif not verification_ok:
            failure_reason = (
                "final_verification_commands_missing"
                if not context.config.runner.verification_commands
                else "final_business_verification_failed"
            )
    except Exception as exc:  # noqa: BLE001 - 构建/环境失败同样视为正式验证未通过。
        _logger.warning("Cross-repo formal source verification failed: %s", exc)
        failure_reason = failure_reason or "final_source_preparation_failed"

    verified_head = git_output(context.process_runner, ["rev-parse", "HEAD"], worktree_path)
    verified_tree = git_output(context.process_runner, ["rev-parse", "HEAD^{tree}"], worktree_path)
    outcome = prepared.outcome if prepared is not None else None
    service_handle = (
        service_handle_from_dict(outcome.service_handle_dict) if outcome is not None else None
    )
    report = CandidateReport(
        mode="final",
        status="final_verified" if verification_ok else "final_failed",
        lease_id=lease_id,
        generation=generation,
        head_sha=merge_sha,
        merge_sha=merge_sha,
        base_branch=base_branch,
        config_version=config_version,
        base_head_sha=prepared.branch_tip_sha if prepared is not None else "",
        verified_head_sha=verified_head,
        verified_tree_sha=verified_tree,
        created_at=now_iso(),
        consumer_proofs=outcome.proofs if outcome is not None else (),
        child_env=tuple(sorted(outcome.child_env.items())) if verification_ok and outcome else (),
        run_dir=str(run_dir),
        invalidated_reason="" if verification_ok else failure_reason,
        elapsed_ms=int((time.monotonic() - started_mono) * 1000),
        external_requests=0,
        checks_passed=verification_ok,
    )
    if verification_ok:
        final_lease = replace(
            provisional_lease,
            state="merged_final",
            service=service_handle,
        )
        store.write_report(worktree_path, report)
        store.write_lease(worktree_path, final_lease)
        if existing is not None:
            remove_previous_run_dir(store, worktree_path, existing)
        return report

    remaining = services.stop_or_retain(service_handle)
    store.write_report(worktree_path, report)
    store.write_lease(
        worktree_path, replace(provisional_lease, state="final_failed", service=remaining)
    )
    raise CandidateStackPausedError(f"final source verification failed: {failure_reason}")


def _pause_for_unavailable_candidate(
    context: CandidateRuntimeContext, branch: str, reason: str
) -> None:
    """上游取消、未授权、环路或不可核验时停止自有资源并冻结报告。"""
    store = CandidateStore()
    lease = store.load_lease(context.worktree_path, strict=False)
    report = store.load_report(context.worktree_path)
    resolved_wt = str(context.worktree_path.resolve())
    if lease is None or not lease.matches_task(context.issue.url, branch, resolved_wt):
        return
    remaining = context.services().stop_or_retain(lease.service)
    target_state = "cancelled" if reason == "upstream_closed_unmerged" else "invalidated"
    updated_lease = replace(lease, state=target_state, service=remaining)
    store.write_lease(context.worktree_path, updated_lease)
    if report is not None and report.lease_id == lease.lease_id:
        store.write_report(
            context.worktree_path,
            replace(
                report,
                status="cancelled" if target_state == "cancelled" else "invalidated",
                invalidated_reason=safe_candidate_wait_code(reason),
                checks_passed=False,
                child_env=(),
            ),
        )


def prepare_cross_repo_stack_environment(
    context: CandidateRuntimeContext,
) -> CandidateReport | None:
    """为跨仓 Stack 任务准备候选环境或切换到正式合入来源并复验。

    非跨仓 Stack 声明直接返回 None，完全不改变既有单仓或跨仓等待行为。
    候选分支下只使用远端已核实的开放候选提交；上游已合入时转入正式来源复验。
    所有失败均抛出 ``CandidateStackPausedError``，保留下游工作树与未提交内容。

    Args:
        context: 运行时上下文（含主仓库、工作树、Issue、配置与端口）。

    Returns:
        CandidateReport | None: 就绪候选报告、正式复验报告或 None（非跨仓 Stack）。

    Raises:
        CandidateStackPausedError: 授权/资格不足、租约归属不符、候选取消、准备或正式复验失败。
    """
    declaration = parse_dependency_marker(context.issue.body)
    if not is_cross_repo_stack(declaration):
        return None
    assert declaration is not None
    shape_error = validate_stack_declaration_shape(
        declaration.issue_numbers, declaration.references, declaration.sequence
    )
    if shape_error:
        raise CandidateStackPausedError(f"stack_declaration_invalid:{shape_error}")
    branch = resolve_issue_branch(
        context.repo_path, context.issue, worktree_path=context.worktree_path
    )
    store = CandidateStore()
    store.mark_required(
        context.worktree_path,
        CandidateRequirement(
            issue_url=context.issue.url,
            issue_number=context.issue.number,
            branch=branch,
            repo_path=str(context.repo_path.resolve()),
            worktree_path=str(context.worktree_path.resolve()),
        ),
    )
    if not CandidateSandbox.available():
        _pause_for_unavailable_candidate(context, branch, "candidate_sandbox_unavailable")
        raise CandidateStackPausedError("candidate_sandbox_unavailable")
    client = context.client()
    reference = declaration.references[0]
    try:
        source, _ = authorized_source_for(reference, client.delivery_sources())
    except Exception as exc:
        raise CandidateStackPausedError("candidate_source_unauthorized") from exc
    policy_error = candidate_source_policy_error(source)
    if policy_error:
        _pause_for_unavailable_candidate(context, branch, policy_error)
        raise CandidateStackPausedError(f"candidate_source_policy_denied:{policy_error}")

    candidate, reason = read_upstream_candidate(reference, client)
    if candidate is None or reason or candidate.state == "closed":
        pause_reason = reason or "upstream_closed_unmerged"
        _pause_for_unavailable_candidate(context, branch, pause_reason)
        raise CandidateStackPausedError(
            f"candidate_not_ready:{safe_candidate_wait_code(pause_reason)}"
        )
    if candidate.state == "merged":
        if not verified_delivery_graph(declaration.references, client):
            _pause_for_unavailable_candidate(context, branch, "upstream_delivery_pending")
            raise CandidateStackPausedError("upstream_delivery_pending")
        final_report = _prepare_final_environment(context, source, candidate, branch)
        link_task_npm_packages(
            context.worktree_path,
            context.process_runner,
            final_report.child_environment(),
            final_report.run_dir,
        )
        return final_report
    candidate_report = _prepare_open_candidate(context, source, candidate, branch)
    link_task_npm_packages(
        context.worktree_path,
        context.process_runner,
        candidate_report.child_environment(),
        candidate_report.run_dir,
    )
    return candidate_report
