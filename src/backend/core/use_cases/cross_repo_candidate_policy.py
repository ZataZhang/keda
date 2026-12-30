"""跨仓 Stack 候选的纯策略规则：资格、租约、漂移与最终 diff 检查。

本模块只做纯判断，不访问网络、不启动进程、不读写文件，便于在认领、提交、
恢复和交付多个边界复用同一份安全规则。
"""

from __future__ import annotations

from dataclasses import dataclass

from backend.core.shared.models.agent_runner import DependencyReference
from backend.core.shared.models.cross_repo_candidate import (
    CandidateLease,
    CandidateReport,
    UpstreamCandidate,
    is_immutable_commit_sha,
)

_STACK_CONSUMERS = ("python", "npm", "service", "cli")
_LOCKFILE_NAMES = frozenset(
    {
        "package-lock.json",
        "pnpm-lock.yaml",
        "yarn.lock",
        "poetry.lock",
        "uv.lock",
        "Pipfile.lock",
    }
)
_SAFE_WAIT_CODES = frozenset(
    {
        "stack_not_enabled",
        "config_version_missing",
        "source_unverified",
        "pr_not_unique",
        "candidate_pr_open",
        "base_mismatch",
        "head_unverified",
        "head_not_approved",
        "fork_not_approved",
        "upstream_merged",
        "upstream_closed_unmerged",
        "cycle_detected",
        "candidate_not_ready",
    }
)


def is_cross_repo_stack(declaration: object) -> bool:
    """判断依赖声明是否为显式跨仓 Stack 形态。

    Args:
        declaration: ``DependencyDeclaration`` 或 None。

    Returns:
        bool: 带跨仓引用且 ``sequence == "stack"`` 时返回 True。
    """
    return bool(
        declaration is not None
        and getattr(declaration, "sequence", None) == "stack"
        and getattr(declaration, "references", ())
    )


def validate_stack_declaration_shape(
    issue_numbers: tuple[int, ...], references: tuple[DependencyReference, ...], sequence: str
) -> str:
    """校验跨仓 Stack 声明的候选数量与策略形态。

    只允许一个跨仓候选来源；本地其他必需 Issue 仍可声明并按常规完成条件核对。
    纯本仓 Stack 仍要求恰好一个本仓上游编号。

    Args:
        issue_numbers: 本仓 Issue 编号元组。
        references: 跨仓 Issue 引用元组。
        sequence: 接续策略（``via-main`` 或 ``stack``）。

    Returns:
        str: 空串表示合法，否则为稳定原因码。
    """
    if sequence != "stack":
        return ""
    if references:
        return "" if len(references) == 1 else "multi_candidate"
    return "" if len(set(issue_numbers)) == 1 and issue_numbers else "local_stack_shape"


def candidate_source_policy_error(source: dict) -> str:
    """核对本机授权来源项是否显式开启跨仓 Stack 及所需版本字段。

    Args:
        source: 本机 ``delivery-sources.toml`` 中的一条来源授权字典。

    Returns:
        str: 空串表示允许试用候选，否则为安全原因码。
    """
    if source.get("allow_stack") is not True:
        return "stack_not_enabled"
    config_version = source.get("stack_config_version")
    if not isinstance(config_version, str) or not config_version.strip():
        return "config_version_missing"
    if not str(source.get("base") or "").strip() or not str(source.get("slug") or "").strip():
        return "source_unverified"
    return ""


def approved_head_repos(source: dict) -> frozenset[str]:
    """返回允许提供候选 head 的仓库 slug 集合（大小写归一）。

    默认同仓候选；fork 仓库必须显式列在 ``approved_forks`` 中。

    Args:
        source: 本机授权来源字典。

    Returns:
        frozenset[str]: 批准的 owner/name 集合（小写）。
    """
    approved = {str(source.get("slug", "")).casefold()}
    approved.update(str(entry).casefold() for entry in source.get("approved_forks", ()))
    approved.discard("")
    return frozenset(approved)


def candidate_snapshot_error(
    candidate: UpstreamCandidate, reference: DependencyReference, source: dict
) -> str:
    """校验上游候选快照是否满足本来源的隔离试用资格（FR-1）。

    Args:
        candidate: 远端候选快照。
        reference: 下游声明的依赖引用。
        source: 本机可信来源授权项。

    Returns:
        str: 空串表示可提前开发；非空为安全机器码（不含私有仓库名）。
    """
    policy_error = candidate_source_policy_error(source)
    if policy_error:
        return policy_error
    if candidate.waiting_reason and candidate.waiting_reason in _SAFE_WAIT_CODES:
        return candidate.waiting_reason
    if candidate.reference.issue_key != reference.issue_key:
        return "source_unverified"
    if (
        candidate.source_node_id != source.get("node_id")
        or candidate.source_slug.casefold() != str(source.get("slug", "")).casefold()
    ):
        return "source_unverified"
    if candidate.state == "merged":
        return "upstream_merged"
    if candidate.state != "open":
        return "upstream_closed_unmerged"
    if candidate.pr_number < 1 or candidate.base_branch != source.get("base"):
        return "base_mismatch" if candidate.pr_number >= 1 else "pr_not_unique"
    if not is_immutable_commit_sha(candidate.head_sha):
        return "head_unverified"
    if candidate.head_repo_slug.casefold() not in approved_head_repos(source):
        return "fork_not_approved" if candidate.head_repo_slug else "head_unverified"
    if candidate.config_version != source.get("stack_config_version"):
        return "config_version_missing"
    return ""


@dataclass(frozen=True)
class CandidateBindingContext:
    """核对租约所需的任务归属与远端候选身份。

    Attributes:
        issue_url: 当前下游 Issue 完整 URL。
        branch: 当前下游分支名。
        worktree_path: 当前工作树解析后的绝对路径。
        head_sha: 当前核实到的远端候选 head。
        config_version: 当前授权的环境配置版本。
    """

    issue_url: str
    branch: str
    worktree_path: str
    head_sha: str
    config_version: str
    source_node_id: str
    source_slug: str
    pr_number: int
    base_branch: str


def candidate_lease_usable(
    lease: CandidateLease,
    context: CandidateBindingContext,
    report: CandidateReport | None,
) -> bool:
    """核对现有租约与报告是否可直接沿用（无需重建候选环境）。

    Args:
        lease: 落盘读取的租约。
        context: 当前任务归属与远端候选身份。
        report: 当前激活报告。

    Returns:
        bool: 租约归属、候选版本与就绪报告完全一致时为 True。
    """
    return bool(
        lease.state == "active"
        and lease.matches_task(context.issue_url, context.branch, context.worktree_path)
        and lease.matches_candidate(
            context.head_sha,
            context.config_version,
            source_node_id=context.source_node_id,
            source_slug=context.source_slug,
            pr_number=context.pr_number,
            base_branch=context.base_branch,
        )
        and report is not None
        and report.status == "ready"
        and report.mode == "candidate"
        and report.lease_id == lease.lease_id
        and report.generation == lease.generation
        and report.head_sha == context.head_sha
        and report.config_version == context.config_version
    )


def safe_candidate_wait_code(reason: str) -> str:
    """把内部原因收敛为可安全写入等待标记/评论的枚举码。

    Args:
        reason: 内部或远端读取返回的原因文本。

    Returns:
        str: 预定义安全原因码，未知文本一律收敛为 ``candidate_not_ready``。
    """
    return reason if reason in _SAFE_WAIT_CODES else "candidate_not_ready"


def diff_forbids_candidate_delivery(
    diff_text: str, *, candidate_state_dir: str, candidate_head_sha: str
) -> str:
    """检查正式交付 diff 是否混入临时路径、候选地址或候选提交引用（FR-4）。

    Args:
        diff_text: 下游相对基线的完整补丁文本。
        candidate_state_dir: 候选运行状态根目录绝对路径。
        candidate_head_sha: 试用过的候选提交号（不得硬编码进下游源码）。

    Returns:
        str: 空串表示干净，否则为违规类型码。
    """
    for raw_line in diff_text.splitlines():
        if raw_line.startswith("+++") or not raw_line.startswith("+"):
            continue
        added_line = raw_line[1:]
        if candidate_state_dir and candidate_state_dir in added_line:
            return "candidate_temp_path"
        if ".agent-runner/cross-repo-candidate" in added_line:
            return "candidate_temp_path"
        if is_immutable_commit_sha(candidate_head_sha) and candidate_head_sha in added_line:
            return "candidate_address"
    return ""


def diff_touches_lockfiles(changed_paths: tuple[str, ...]) -> bool:
    """检查下游交付 diff 是否改动了依赖锁文件（候选覆盖不得改正式锁文件）。

    Args:
        changed_paths: 下游相对基线变更的文件路径元组。

    Returns:
        bool: 任一变更文件为依赖锁文件时返回 True。
    """
    return any(path.rsplit("/", 1)[-1] in _LOCKFILE_NAMES for path in changed_paths)


def configured_consumer_kinds(source: dict) -> tuple[str, ...]:
    """读取本机授权配置要求的消费者适配类型。

    Args:
        source: 本机授权来源字典。

    Returns:
        tuple[str, ...]: 去重且顺序稳定的消费者类型；缺省覆盖全部四种。
    """
    raw_kinds = source.get("stack_consumers", _STACK_CONSUMERS)
    if not isinstance(raw_kinds, list) or not raw_kinds:
        return _STACK_CONSUMERS
    ordered = tuple(dict.fromkeys(str(kind) for kind in raw_kinds if str(kind) in _STACK_CONSUMERS))
    return ordered or _STACK_CONSUMERS


__all__ = [
    "CandidateBindingContext",
    "approved_head_repos",
    "candidate_lease_usable",
    "candidate_snapshot_error",
    "candidate_source_policy_error",
    "configured_consumer_kinds",
    "diff_forbids_candidate_delivery",
    "diff_touches_lockfiles",
    "is_cross_repo_stack",
    "safe_candidate_wait_code",
    "validate_stack_declaration_shape",
]
