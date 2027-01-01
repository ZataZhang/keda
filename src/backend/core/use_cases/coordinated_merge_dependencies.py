"""协调预览与服务端共用的依赖观察和计划内关系检查。"""

import json
import re
from collections import Counter
from dataclasses import asdict, dataclass, replace
from hashlib import sha256
from pathlib import Path

from backend.core.shared.dependency_graph import detect_dependency_cycles
from backend.core.shared.interfaces.agent_runner import IGitHubClient, IProcessRunner
from backend.core.shared.models.agent_runner import AppConfig, DependencyDeclaration, IssueSummary
from backend.core.use_cases.agent_runner_dependencies import (
    evaluate_dependencies,
    parse_dependency_marker,
)
from backend.core.use_cases.agent_runner_merge_queue_readiness import is_local_stack_upstream_merged
from backend.core.use_cases.coordinated_merge_local_stack import (
    LocalStackObservationRequest,
    observe_local_stack_source,
)
from backend.core.use_cases.coordinated_merge_sources import (
    PreviewStackContext,
    observe_preview_delivery,
)
from backend.core.use_cases.cross_repo_candidate_policy import validate_stack_declaration_shape

COORDINATED_NO_SOURCE_FINGERPRINT = sha256(b"no-upstream-delivery-v1").hexdigest()
_SHA = re.compile(r"[0-9a-f]{40}\Z")


@dataclass(frozen=True)
class CoordinatedDependencyRequest:
    """已由调用方独立解析的仓库、Issue 与固定版本。"""

    issue: IssueSummary
    client: IGitHubClient
    config: AppConfig
    repository_path: Path
    repository: str
    repository_node_id: str
    pr: int
    target_branch: str
    head: str
    base: str
    process_runner: IProcessRunner | None
    stack_worktree: Path | None = None


class _ObservedDependencies:
    """记录同仓上游并验证身份与读取期间的稳定性。"""

    def __init__(self, request: CoordinatedDependencyRequest) -> None:
        self._request = request
        self.snapshots: dict[int, tuple[object, ...]] = {}

    def __getattr__(self, name: str):
        return getattr(self._request.client, name)

    def get_issue(self, number: int):
        issue = self._request.client.get_issue(number)
        expected = f"https://github.com/{self._request.repository}/issues/{number}"
        if issue.number != number or issue.url.casefold().rstrip("/") != expected.casefold():
            raise ValueError("Dependency Issue identity is unknown.")
        snapshot = (
            issue.number,
            issue.url.casefold().rstrip("/"),
            issue.state.upper(),
            issue.body,
            tuple(sorted(issue.labels)),
        )
        if number in self.snapshots and self.snapshots[number] != snapshot:
            raise ValueError("Dependency Issue changed during observation.")
        self.snapshots[number] = snapshot
        return issue

    def stable(self) -> bool:
        """对所有实际使用的同仓 Issue 再次读取。"""
        for number in tuple(self.snapshots):
            self.get_issue(number)
        return True


def observe_coordinated_dependencies(
    request: CoordinatedDependencyRequest,
) -> tuple[dict[str, object], list[str], DependencyDeclaration | None, float]:
    """按预览与服务共用的规则读取依赖，并将事实绑定到来源摘要。

    Args:
        request: 已确认的成员身份、托管读取器和本地只读上下文。

    Returns:
        来源状态与摘要、阻塞原因、直接依赖声明和读取有效截止时间。
    """
    facts: dict[str, object] = {"source_fingerprint": COORDINATED_NO_SOURCE_FINGERPRINT}
    blockers: list[str] = []
    declaration = parse_dependency_marker(request.issue.body)
    if declaration is None:
        return facts, blockers, None, float("inf")
    if declaration.has_unsupported_references:
        return (
            {"source_fingerprint": None, "cross_repository_source": "unknown"},
            ["cross-repository dependency is unsupported or not authorized"],
            declaration,
            float("inf"),
        )
    if validate_stack_declaration_shape(
        declaration.issue_numbers, declaration.references, declaration.sequence
    ):
        return (
            {"source_fingerprint": None},
            ["dependency stack declaration is unsupported"],
            declaration,
            float("inf"),
        )
    observed = _ObservedDependencies(request)
    expires_at = float("inf")
    if declaration.references:
        stack = None
        if declaration.sequence == "stack" and request.stack_worktree and request.process_runner:
            stack = PreviewStackContext(
                request.stack_worktree,
                request.process_runner,
                request.config,
                request.head,
                request.base,
            )
        source = observe_preview_delivery(declaration, request.client, request.issue, stack=stack)
        expires_at = source.expires_at
        facts.update(cross_repository_source=source.state, source_fingerprint=source.fingerprint)
        if source.state != "verified":
            blockers.extend(
                (
                    "cross-repository dependency and final source are not verified in this preview",
                    f"cross-repository source is {source.state}",
                )
            )
    if declaration.issue_numbers:
        local_only = replace(
            declaration,
            references=(),
            has_unsupported_references=False,
            sequence="via-main" if declaration.references else declaration.sequence,
        )
        verdict = evaluate_dependencies(local_only, observed, request.config.labels)
        for dependency_blocker in verdict.blockers:
            if dependency_blocker.blocker_type == "issue" and dependency_blocker.target.isdecimal():
                blockers.append(
                    f"dependency Issue #{dependency_blocker.target}: {dependency_blocker.current_state}"
                )
            elif dependency_blocker.blocker_type == "branch" and re.fullmatch(
                r"issue-\d+", dependency_blocker.target
            ):
                blockers.append(f"dependency branch {dependency_blocker.target}: not pushed")
            else:
                blockers.append("restricted or unsupported dependency is not verified")
        local_fingerprints = []
        local_states = []
        if declaration.sequence == "stack":
            for number in declaration.issue_numbers:
                if not is_local_stack_upstream_merged(observed, number, require_success=True):
                    blockers.append(f"local stack upstream Issue #{number} is not merged")
                    local_states.append("unmet")
                    continue
                if (
                    not request.process_runner
                    or not _SHA.fullmatch(request.head)
                    or not _SHA.fullmatch(request.base)
                ):
                    local_states.append("unknown")
                    continue
                state, fingerprint = observe_local_stack_source(
                    LocalStackObservationRequest(
                        client=observed,
                        process_runner=request.process_runner,
                        repository_path=request.repository_path,
                        repository=request.repository,
                        repository_node_id=request.repository_node_id,
                        upstream_issue=number,
                        downstream_pr=request.pr,
                        target_branch=request.target_branch,
                        candidate_head=request.head,
                        target_head=request.base,
                    )
                )
                local_states.append(state)
                if fingerprint is not None:
                    local_fingerprints.append(fingerprint)
            state = (
                "unmet"
                if "unmet" in local_states
                else "unknown"
                if "unknown" in local_states
                else "verified"
            )
            facts["local_stack_source"] = state
            if state != "verified":
                blockers.extend(
                    (
                        "local stack upstream target and final source are not verified",
                        f"local stack source is {state}",
                    )
                )
        if set(observed.snapshots) != set(declaration.issue_numbers) or not observed.stable():
            raise ValueError("Dependency observations are incomplete.")
        if blockers or not isinstance(facts["source_fingerprint"], str):
            facts["source_fingerprint"] = None
        else:
            facts["source_fingerprint"] = sha256(
                json.dumps(
                    [
                        facts["source_fingerprint"],
                        asdict(declaration),
                        sorted(observed.snapshots.values()),
                        local_fingerprints,
                    ],
                    sort_keys=True,
                    ensure_ascii=False,
                    separators=(",", ":"),
                ).encode("utf-8")
            ).hexdigest()
    fresh_issue = request.client.get_issue(request.issue.number)
    if (
        fresh_issue.number != request.issue.number
        or fresh_issue.url.casefold().rstrip("/") != request.issue.url.casefold().rstrip("/")
        or fresh_issue.state.upper() != request.issue.state.upper()
        or parse_dependency_marker(fresh_issue.body) != declaration
    ):
        raise ValueError("Dependency declaration changed during observation.")
    return facts, blockers, declaration, expires_at


def plan_dependency_blockers(
    members: list[dict[str, object]], declarations: dict[str, DependencyDeclaration]
) -> list[str]:
    """识别组内硬依赖、顺序冲突和环；未知或受限来源由调用方继续阻塞。

    Args:
        members: 按计划顺序排列、已收集的成员事实。
        declarations: 对应成员从其 Issue 读取的直接依赖声明。

    Returns:
        仅包含计划内成员身份的组级阻塞原因。
    """
    positions = {str(member["repo_id"]): index for index, member in enumerate(members)}
    confirmed = [
        member
        for member in members
        if isinstance(member.get("repository"), str)
        and isinstance(member.get("repository_node_id"), str)
        and member["repository_node_id"]
    ]
    repository_counts = Counter(str(member["repository"]).casefold() for member in confirmed)
    node_counts = Counter(str(member["repository_node_id"]) for member in confirmed)
    member_by_issue = {
        (str(member["repository"]).casefold(), member["issue"]): str(member["repo_id"])
        for member in confirmed
        if repository_counts[str(member["repository"]).casefold()] == 1
        and node_counts[str(member["repository_node_id"])] == 1
    }
    upstreams: dict[str, list[str]] = {repo_id: [] for repo_id in positions}
    downstreams: dict[str, list[str]] = {repo_id: [] for repo_id in positions}
    blockers: list[str] = []
    for member in confirmed:
        repo_id = str(member["repo_id"])
        if node_counts[str(member["repository_node_id"])] != 1:
            continue
        declaration = declarations.get(repo_id)
        if declaration is None:
            continue
        repository = str(member["repository"]).casefold()
        reference_keys = {(repository, number) for number in declaration.issue_numbers}
        reference_keys.update(
            (f"{reference.owner}/{reference.repository}".casefold(), reference.issue_number)
            for reference in declaration.references
            if reference.host.casefold() == "github.com"
        )
        targets = {member_by_issue[key] for key in reference_keys if key in member_by_issue}
        for target in sorted(targets, key=positions.__getitem__):
            upstreams[repo_id].append(target)
            downstreams[target].append(repo_id)
            if target == repo_id:
                blockers.append(f"plan member {repo_id} depends on itself; correct the dependency")
            else:
                blockers.append(
                    f"plan member {repo_id} depends on member {target}; split the hard dependency"
                )
            if positions[target] > positions[repo_id]:
                blockers.append(f"plan order places {repo_id} before its dependency {target}")
    cycle_members = detect_dependency_cycles(set(positions), upstreams, downstreams)
    if cycle_members:
        ordered_cycle = sorted(cycle_members, key=positions.__getitem__)
        blockers.append(f"dependency cycle detected among plan members: {', '.join(ordered_cycle)}")
    return blockers
