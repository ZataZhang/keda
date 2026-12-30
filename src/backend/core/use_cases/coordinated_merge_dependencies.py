"""只从已核实的计划成员分析组内依赖，不读取额外仓库。"""

from collections import Counter

from backend.core.shared.dependency_graph import detect_dependency_cycles
from backend.core.shared.models.agent_runner import DependencyDeclaration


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
