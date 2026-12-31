"""协调合并的只读计划检查；不调用普通队列的变更路径。"""

from __future__ import annotations

import json
import re
from dataclasses import asdict, dataclass, field, replace
from hashlib import sha256

from backend.core.shared.interfaces.agent_runner import IGitHubClient, IProcessRunner
from backend.core.shared.models.agent_runner import DependencyDeclaration, RepositoryRunContext
from backend.core.shared.prd_checklist import parse_prd_checklist
from backend.core.shared.security.hosted_secrets import validate_owner_repo
from backend.core.use_cases.agent_runner_closeout import resolve_prd_worktree_path
from backend.core.use_cases.agent_runner_dependencies import (
    evaluate_dependencies,
    parse_dependency_marker,
)
from backend.core.use_cases.agent_runner_events import extract_pr_branch_from_comments
from backend.core.use_cases.agent_runner_feedback import extract_prd_path, is_prd_archive_path
from backend.core.use_cases.agent_runner_merge_authorization import (
    can_auto_merge_issue,
    issue_carries_prd_auto_merge_label,
)
from backend.core.use_cases.agent_runner_issue_control import autopilot_hold_blocks
from backend.core.use_cases.agent_runner_merge_queue_readiness import is_local_stack_upstream_merged
from backend.core.use_cases.agent_runner_pr_body_contract import has_contract_annotation
from backend.core.use_cases.agent_runner_publish import is_forbidden_path
from backend.core.use_cases.agent_runner_prompt_handoffs import resolve_runner_prd_reference
from backend.core.use_cases.agent_runner_validation_checklist import (
    find_unrecognized_validation_block_marker,
    parse_validation_checklist_state,
)
from backend.core.use_cases.agent_runner_validation_parsing import validation_required
from backend.core.use_cases.coordinated_merge_dependencies import plan_dependency_blockers
from backend.core.use_cases.coordinated_merge_local_stack import (
    LocalStackObservationRequest,
    observe_local_stack_source,
)
from backend.core.use_cases.coordinated_merge_remote import observed_pr_state
from backend.core.use_cases.coordinated_merge_sources import (
    PreviewStackContext,
    observe_preview_delivery,
)
from backend.core.use_cases.issue_workspace import (
    issue_workspace_identity,
    local_issue_worktree_paths,
)

_SHA = re.compile(r"[0-9a-f]{40}\Z")
COORDINATED_CREDENTIAL_BLOCKER = "effective credential permission for merge has not been verified"
COORDINATED_REVIEW_BLOCKER = "review and branch-protection requirements are not fully verified"
COORDINATED_FINAL_SCAN_BLOCKER = "local verification and final forbidden-path scan remain required"
COORDINATED_AUTHORITY_BLOCKER = (
    "coordination authority and reservation are not verified in this preview"
)
COORDINATED_NO_SOURCE_FINGERPRINT = sha256(b"no-upstream-delivery-v1").hexdigest()


@dataclass(frozen=True)
class CoordinatedMember:
    """计划中明确排序的登记仓库、Issue、PR 和目标分支。"""

    repo_id: str
    issue: int
    pr: int
    base: str


@dataclass(frozen=True)
class CoordinatedPlanInput:
    """本地计划输入；兼容性说明由交付负责人提供。"""

    members: tuple[CoordinatedMember, ...]
    compatibility: str


@dataclass(frozen=True)
class CoordinatedPreviewRequest:
    """只读预览使用的已解析仓库、客户端及解析失败原因。"""

    plan: CoordinatedPlanInput
    repositories: dict[str, RepositoryRunContext]
    clients: dict[str, IGitHubClient]
    resolution_errors: dict[str, str] = field(default_factory=dict)
    process_runner: IProcessRunner | None = None


def parse_coordinated_plan(raw_plan: object) -> CoordinatedPlanInput:
    """校验计划形状，并拒绝重复仓库、空顺序和未声明的兼容说明。

    Args:
        raw_plan: 本地 JSON 解码后的输入。

    Returns:
        保留原始顺序的计划。

    Raises:
        ValueError: 输入缺少必要字段或存在重复仓库。
    """
    if not isinstance(raw_plan, dict) or set(raw_plan) != {"members", "compatibility"}:
        raise ValueError("Plan must contain only 'members' and 'compatibility'.")
    raw_members = raw_plan["members"]
    compatibility = raw_plan["compatibility"]
    if not isinstance(raw_members, list) or not raw_members:
        raise ValueError("Plan must contain at least one ordered member.")
    if not isinstance(compatibility, str) or not compatibility.strip():
        raise ValueError("Plan must explain the compatibility of intermediate versions.")
    members: list[CoordinatedMember] = []
    for raw_member in raw_members:
        if not isinstance(raw_member, dict) or set(raw_member) != {
            "repo_id",
            "issue",
            "pr",
            "base",
        }:
            raise ValueError("Each member requires repo_id, issue, pr and base.")
        repo_id, issue, pr, base = (raw_member[key] for key in ("repo_id", "issue", "pr", "base"))
        if (
            not isinstance(repo_id, str)
            or not repo_id.strip()
            or repo_id != repo_id.strip()
            or type(issue) is not int
            or issue < 1
            or type(pr) is not int
            or pr < 1
            or not isinstance(base, str)
            or not base.strip()
            or base != base.strip()
        ):
            raise ValueError("Member identity, positive Issue/PR numbers and base are required.")
        members.append(CoordinatedMember(repo_id, issue, pr, base))
    if len({member.repo_id.casefold() for member in members}) != len(members):
        raise ValueError("Each registered repository may occur only once.")
    return CoordinatedPlanInput(tuple(members), compatibility.strip())


def _preview_member(
    member: CoordinatedMember, request: CoordinatedPreviewRequest
) -> tuple[dict[str, object], DependencyDeclaration | None]:
    """收集一个成员可核对的事实；未知状态只形成阻塞，不推断通过。"""
    blockers: list[str] = []
    facts: dict[str, object] = asdict(member)
    facts["source_fingerprint"] = COORDINATED_NO_SOURCE_FINGERPRINT
    if member.repo_id in request.resolution_errors:
        return {**facts, "blockers": [request.resolution_errors[member.repo_id]]}, None
    repository = request.repositories[member.repo_id]
    client = request.clients[member.repo_id]
    policy = {
        "labels": asdict(repository.config.labels),
        "safety": asdict(repository.config.safety),
        "autopilot": asdict(repository.config.autopilot),
        "git": asdict(repository.config.git),
        "validation": asdict(repository.config.validation),
        "runner": asdict(repository.config.runner),
    }
    facts["local_policy_digest"] = sha256(
        json.dumps(policy, sort_keys=True, ensure_ascii=False, default=str).encode("utf-8")
    ).hexdigest()
    facts["authorization_sources"] = []
    facts["prd_anchor"] = None
    facts["prd_fingerprint"] = None
    identity = repository.config.repositories.get(member.repo_id)
    registered_slug = identity.github_repo if identity is not None else None
    try:
        client_slug = client.get_declared_github_repository()
        if not registered_slug and not client_slug:
            blockers.append("explicit GitHub repository identity is missing")
            return {**facts, "blockers": blockers}, None
        selected_slug = registered_slug or client_slug
        if (
            not isinstance(selected_slug, str)
            or not validate_owner_repo(selected_slug)
            or any(segment in {".", ".."} for segment in selected_slug.split("/"))
            or (
                client_slug is not None
                and (
                    not isinstance(client_slug, str)
                    or not validate_owner_repo(client_slug)
                    or any(segment in {".", ".."} for segment in client_slug.split("/"))
                )
            )
        ):
            blockers.append("GitHub repository identity is invalid")
            return {**facts, "blockers": blockers}, None
        if client_slug and registered_slug and registered_slug.casefold() != client_slug.casefold():
            return {
                **facts,
                "repository": registered_slug,
                "blockers": ["registered and local GitHub repository identities differ"],
            }, None
        registered_slug = selected_slug
        client.bind_coordinated_repository(registered_slug)
        facts["repository"] = registered_slug
        metadata = client.get_coordinated_merge_metadata(member.pr)
        node_id = metadata.get("repository_node_id")
        remote_slug = metadata.get("repository")
        if (
            not isinstance(remote_slug, str)
            or remote_slug.casefold() != registered_slug.casefold()
            or not isinstance(node_id, str)
            or not node_id
            or metadata.get("base_repository_node_id") != node_id
        ):
            blockers.append("remote repository or PR identity does not match the registered target")
            return {**facts, "blockers": blockers}, None
        facts["remote_observation"] = observed_pr_state(metadata, member.base)
        issue = client.get_issue(member.issue)
        issue_identity = issue_workspace_identity(issue)
        if (
            issue.number != member.issue
            or issue_identity is None
            or issue_identity.repository_url.casefold()
            != f"https://github.com/{registered_slug}".casefold()
        ):
            blockers.append("Issue identity does not match the requested target")
            facts["remote_observation"] = observed_pr_state({}, member.base)
            return {**facts, "blockers": blockers}, None
        auto_merge_label = repository.config.labels.auto_merge.strip()
        prd_auto_merge_label = repository.config.labels.prd_auto_merge.strip()
        facts["authorization_sources"] = sorted(
            source
            for source, applies in (
                ("repository-policy", repository.config.safety.auto_merge),
                (
                    f"issue-label:{auto_merge_label}",
                    bool(auto_merge_label and auto_merge_label in issue.labels),
                ),
                (
                    f"prd-label:{prd_auto_merge_label}",
                    bool(prd_auto_merge_label and prd_auto_merge_label in issue.labels),
                ),
            )
            if applies
        )
        prd_reference = extract_prd_path(issue.body)
        facts["prd_anchor"] = prd_reference
        pr_context = client.get_pull_request_context_by_number(member.pr, require_success=True)
        if (
            pr_context is None
            or pr_context.number != member.pr
            or pr_context.pr_url.casefold().rstrip("/")
            != f"https://github.com/{registered_slug}/pull/{member.pr}".casefold()
        ):
            blockers.append("PR identity does not match the requested target")
            facts["remote_observation"] = observed_pr_state({}, member.base)
            return {**facts, "blockers": blockers}, None
        comment_entries = client.list_issue_comment_entries(
            member.issue, trusted_only=True, require_success=True
        )
        comments = [body for _, body in comment_entries]
    except Exception as exc:  # noqa: BLE001 - 远端未知必须逐成员保守阻塞。
        blockers.append(f"remote state could not be established ({type(exc).__name__})")
        facts["remote_observation"] = observed_pr_state({}, member.base)
        return {**facts, "blockers": blockers}, None
    facts.update(
        repository_node_id=metadata.get("repository_node_id"),
        head=metadata.get("head_sha"),
        base_head=metadata.get("base_sha"),
        checks=pr_context.checks_state,
        mergeable_state=metadata.get("mergeable_state"),
    )
    head_sha, base_sha = metadata.get("head_sha"), metadata.get("base_sha")
    if (
        not isinstance(head_sha, str)
        or _SHA.fullmatch(head_sha) is None
        or not isinstance(base_sha, str)
        or _SHA.fullmatch(base_sha) is None
        or pr_context.head_sha != head_sha
        or pr_context.base_sha != base_sha
    ):
        blockers.append("PR head/base is incomplete or changed during inspection")
        facts["remote_observation"] = observed_pr_state({}, member.base)
    if metadata.get("base_branch") != member.base:
        blockers.append("PR target branch differs from the plan")
    permissions = metadata.get("permissions")
    if not isinstance(permissions, dict) or permissions.get("push") is not True:
        blockers.append("GitHub repository write role is absent or unknown")
    # 仓库响应中的角色不能证明当前令牌具有 Contents 写权限。
    blockers.append(COORDINATED_CREDENTIAL_BLOCKER)
    if metadata.get("allow_squash_merge") is not True:
        blockers.append("repository squash merge permission is absent or unknown")
    if issue.state.upper() != "OPEN" or repository.config.labels.review not in issue.labels:
        blockers.append("Issue is not open and in the reviewed queue")
    if not can_auto_merge_issue(issue, repository.config):
        blockers.append("Issue is not authorized for automatic merge")
    if autopilot_hold_blocks(repo_id=member.repo_id, issue_number=member.issue):
        blockers.append("Issue is under manual takeover or the hold is unknown")
    if extract_pr_branch_from_comments(comments) != pr_context.branch:
        blockers.append("Issue's recorded PR branch does not match the selected PR")
    if metadata.get("state") != "open" or metadata.get("merged") is not False:
        blockers.append("PR is not confirmed open and unmerged")
    if metadata.get("draft") is not False or pr_context.is_draft is not False:
        blockers.append("PR is draft or its readiness is unknown")
    if metadata.get("mergeable") is not True or metadata.get("mergeable_state") != "clean":
        blockers.append("GitHub mergeability or protection status is not clean")
    blockers.append(COORDINATED_REVIEW_BLOCKER)
    if pr_context.checks_state != "SUCCESS":
        blockers.append("PR checks are not confirmed successful")
    try:
        if (
            not isinstance(head_sha, str)
            or _SHA.fullmatch(head_sha) is None
            or not isinstance(base_sha, str)
            or _SHA.fullmatch(base_sha) is None
        ):
            raise ValueError("PR versions unavailable")
        paths = client.get_coordinated_merge_changed_paths(member.pr, metadata.get("changed_files"))
        after_scan = client.get_coordinated_merge_metadata(member.pr)
        if any(
            after_scan.get(field) != metadata.get(field)
            for field in (
                "repository_node_id",
                "base_repository_node_id",
                "base_branch",
                "head_sha",
                "base_sha",
                "changed_files",
                "state",
                "merged",
                "merge_sha",
            )
        ):
            facts["remote_observation"] = observed_pr_state({}, member.base)
            raise ValueError("PR identity or versions changed during path inspection")
        forbidden_hits = sorted(
            {path for path in paths if is_forbidden_path(path, repository.config)}
        )
        facts["forbidden_path_check"] = "blocked" if forbidden_hits else "clear"
        if forbidden_hits:
            displayed = ", ".join(ascii(path) for path in forbidden_hits[:10])
            blockers.append(
                f"PR diff includes forbidden paths ({len(forbidden_hits)}): {displayed}"
            )
    except Exception as exc:  # noqa: BLE001 - 读取不完整或版本漂移时必须阻塞。
        facts["forbidden_path_check"] = "unknown"
        facts["remote_observation"] = observed_pr_state({}, member.base)
        blockers.append(f"PR forbidden paths could not be inspected ({type(exc).__name__})")
    blockers.append(COORDINATED_FINAL_SCAN_BLOCKER)
    if metadata.get("auto_merge_present") is not True or metadata.get("auto_merge") is not None:
        blockers.append("GitHub native auto-merge is enabled or its state is unknown")
    if has_contract_annotation(pr_context.body) or find_unrecognized_validation_block_marker(
        pr_context.body
    ):
        blockers.append("PR publication or validation contract is invalid")
    checklist = parse_validation_checklist_state(pr_context.body)
    if checklist is not None and (
        checklist.unchecked_count or checklist.checked_count < checklist.total
    ):
        blockers.append("PR validation sign-off remains incomplete")
    scoped_prd_merge = issue_carries_prd_auto_merge_label(issue, repository.config)
    if scoped_prd_merge and prd_reference is None:
        blockers.append("PRD-specific auto-merge authorization requires a PRD path anchor")
    if (
        not scoped_prd_merge
        and repository.config.autopilot.require_verifier_pass
        and validation_required(issue.body, repository.config)
    ):
        try:
            pr_issue = client.get_issue(member.pr)
            allowed_pr_urls = {
                f"https://github.com/{registered_slug}/{kind}/{member.pr}".casefold()
                for kind in ("issues", "pull")
            }
            if (
                pr_issue.number != member.pr
                or pr_issue.url.casefold().rstrip("/") not in allowed_pr_urls
            ):
                blockers.append("PR verifier approval identity does not match")
            elif repository.config.labels.verifier_passed not in pr_issue.labels:
                blockers.append("PR verifier approval is absent")
        except Exception as exc:  # noqa: BLE001 - verifier 标签不可读时阻塞。
            blockers.append(f"PR verifier approval is unknown ({type(exc).__name__})")

    worktree_candidates = local_issue_worktree_paths(repository.repo_path, issue.number)
    worktrees = [path for path in worktree_candidates if path.is_dir()]
    worktree = worktrees[0] if len(worktrees) == 1 else None
    try:
        if prd_reference:
            if worktree is not None:
                resolve_runner_prd_reference(worktree, prd_reference)
            prd_path = resolve_prd_worktree_path(issue, worktree) if worktree is not None else None
            if prd_path is None:
                blockers.append("PRD worktree or acceptance record cannot be inspected")
            elif not prd_path.resolve().is_relative_to(worktree.resolve()):
                blockers.append("PRD acceptance record is outside the worktree")
            elif not is_prd_archive_path(str(prd_path.relative_to(worktree))):
                blockers.append("PRD has not been archived")
            else:
                prd_text = prd_path.read_text(encoding="utf-8")
                if request.process_runner is None or not isinstance(head_sha, str):
                    blockers.append("PRD anchor is not bound to the inspected PR head")
                else:
                    relative_prd = str(prd_path.relative_to(worktree))
                    prd_blob = request.process_runner.run(
                        [
                            "git",
                            "--no-lazy-fetch",
                            "--no-replace-objects",
                            "show",
                            f"{head_sha}:{relative_prd}",
                        ],
                        cwd=worktree,
                        check=False,
                        capture_output=True,
                        timeout=20,
                    )
                    if prd_blob.return_code != 0 or prd_blob.stdout != prd_text:
                        blockers.append("PRD anchor is not bound to the inspected PR head")
                    else:
                        facts["prd_fingerprint"] = sha256(
                            json.dumps(
                                [prd_reference, prd_text],
                                ensure_ascii=False,
                                separators=(",", ":"),
                            ).encode("utf-8")
                        ).hexdigest()
                        if (
                            not scoped_prd_merge
                            and parse_prd_checklist(prd_text).human_pending_items
                        ):
                            blockers.append("PRD human acceptance remains pending")
    except Exception as exc:  # noqa: BLE001 - 保留先前事实并报告 PRD 状态未知。
        blockers.append(f"PRD acceptance could not be inspected ({type(exc).__name__})")
    declaration: DependencyDeclaration | None = None
    try:
        declaration = parse_dependency_marker(issue.body)
        if declaration is not None and declaration.has_unsupported_references:
            facts["cross_repository_source"] = "unknown"
            blockers.append("cross-repository dependency is unsupported or not authorized")
        elif declaration is not None and declaration.references:
            stack = None
            if (
                declaration.sequence == "stack"
                and worktree is not None
                and request.process_runner is not None
                and isinstance(head_sha, str)
                and isinstance(base_sha, str)
                and _SHA.fullmatch(head_sha)
                and _SHA.fullmatch(base_sha)
            ):
                stack = PreviewStackContext(
                    worktree, request.process_runner, repository.config, head_sha, base_sha
                )
            observation = observe_preview_delivery(declaration, client, issue, stack=stack)
            facts["cross_repository_source"] = observation.state
            facts["source_fingerprint"] = observation.fingerprint
            if observation.state != "verified":
                blockers.append(
                    "cross-repository dependency and final source are not verified in this preview"
                )
                blockers.append(f"cross-repository source is {observation.state}")
        if declaration is not None and declaration.issue_numbers:
            local_only = replace(
                declaration,
                references=(),
                has_unsupported_references=False,
                sequence="via-main" if declaration.references else declaration.sequence,
            )
            verdict = evaluate_dependencies(local_only, client, repository.config.labels)
            for dependency_blocker in verdict.blockers:
                if (
                    dependency_blocker.blocker_type == "issue"
                    and dependency_blocker.target.isdecimal()
                ):
                    blockers.append(
                        f"dependency Issue #{dependency_blocker.target}: {dependency_blocker.current_state}"
                    )
                elif dependency_blocker.blocker_type == "branch" and re.fullmatch(
                    r"issue-\d+", dependency_blocker.target
                ):
                    blockers.append(f"dependency branch {dependency_blocker.target}: not pushed")
                else:
                    blockers.append("restricted or unsupported dependency is not verified")
        if declaration is not None and declaration.sequence == "stack":
            local_states = []
            local_fingerprints = []
            for upstream_number in declaration.issue_numbers:
                if not is_local_stack_upstream_merged(
                    client, upstream_number, require_success=True
                ):
                    blockers.append(f"local stack upstream Issue #{upstream_number} is not merged")
                    local_states.append("unmet")
                    continue
                if (
                    request.process_runner is None
                    or not isinstance(head_sha, str)
                    or not isinstance(base_sha, str)
                    or _SHA.fullmatch(head_sha) is None
                    or _SHA.fullmatch(base_sha) is None
                ):
                    local_states.append("unknown")
                    continue
                state, fingerprint = observe_local_stack_source(
                    LocalStackObservationRequest(
                        client=client,
                        process_runner=request.process_runner,
                        repository_path=repository.repo_path,
                        repository=registered_slug,
                        repository_node_id=node_id,
                        upstream_issue=upstream_number,
                        downstream_pr=member.pr,
                        target_branch=member.base,
                        candidate_head=head_sha,
                        target_head=base_sha,
                    )
                )
                local_states.append(state)
                if fingerprint is not None:
                    local_fingerprints.append(fingerprint)
            if local_states:
                state = (
                    "unmet"
                    if "unmet" in local_states
                    else "unknown"
                    if "unknown" in local_states
                    else "verified"
                )
                latest_issue = client.get_issue(member.issue)
                if (
                    latest_issue.number != issue.number
                    or latest_issue.url.casefold().rstrip("/") != issue.url.casefold().rstrip("/")
                    or latest_issue.state.upper() != issue.state.upper()
                    or parse_dependency_marker(latest_issue.body) != declaration
                ):
                    state = "unknown"
                facts["local_stack_source"] = state
                if state != "verified":
                    facts["source_fingerprint"] = None
                    blockers.append("local stack upstream target and final source are not verified")
                    blockers.append(f"local stack source is {state}")
                elif isinstance(facts["source_fingerprint"], str):
                    facts["source_fingerprint"] = sha256(
                        json.dumps(
                            [facts["source_fingerprint"], local_fingerprints],
                            separators=(",", ":"),
                        ).encode("utf-8")
                    ).hexdigest()
    except Exception as exc:  # noqa: BLE001 - 依赖不可核实时阻塞。
        blockers.append(f"dependency or final-source verification failed ({type(exc).__name__})")
    return {**facts, "blockers": blockers}, declaration


def preview_coordinated_merge(request: CoordinatedPreviewRequest) -> dict[str, object]:
    """逐仓检查只读事实并生成有序摘要；不构成合并授权。

    Args:
        request: 经注册表解析的成员和客户端。

    Returns:
        有序成员、阻塞原因、兼容性声明及可用于比对的摘要。
    """
    members = []
    declarations: dict[str, DependencyDeclaration] = {}
    for member in request.plan.members:
        try:
            facts, declaration = _preview_member(member, request)
            members.append(facts)
            if declaration is not None:
                declarations[member.repo_id] = declaration
        except Exception as exc:  # noqa: BLE001 - 单仓异常不能隐藏其他成员的只读结果。
            members.append(
                {**asdict(member), "blockers": [f"inspection failed ({type(exc).__name__})"]}
            )
    slugs = [str(member.get("repository", "")).casefold() for member in members]
    nonempty_slugs = [slug for slug in slugs if slug]
    node_ids = [
        node_id
        for member in members
        if isinstance((node_id := member.get("repository_node_id")), str) and node_id
    ]
    group_blockers = []
    if len(set(nonempty_slugs)) != len(nonempty_slugs) or len(set(node_ids)) != len(node_ids):
        group_blockers.append("multiple registry entries identify the same GitHub repository")
    group_blockers.extend(plan_dependency_blockers(members, declarations))
    group_blockers.append(COORDINATED_AUTHORITY_BLOCKER)
    digest_input = {
        "members": members,
        "compatibility": request.plan.compatibility,
        "group_blockers": group_blockers,
    }
    digest = sha256(
        json.dumps(digest_input, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode(
            "utf-8"
        )
    ).hexdigest()
    return {
        "members": members,
        "compatibility": request.plan.compatibility,
        "compatibility_status": "operator statement; not independently verified",
        "group_blockers": group_blockers,
        "digest": digest,
        "execution_ready": False,
        "impact": "A merge is irreversible by this plan; completed repositories would not be rolled back.",
    }
