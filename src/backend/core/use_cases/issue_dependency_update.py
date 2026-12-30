"""安全更新排队 Issue 的依赖及其关联 PRD。"""

from __future__ import annotations

from dataclasses import dataclass, replace
from pathlib import Path

from backend.core.shared.interfaces.agent_runner import IGitHubClient, IProcessRunner
from backend.core.shared.models.agent_labels import is_human_controlled
from backend.core.shared.models.agent_runner import (
    DeliveryDependencyDeclaration,
    DependencyDeclaration,
    IssueSummary,
    RepositoryRunContext,
)
from backend.core.use_cases.agent_runner_dependencies import (
    evaluate_dependencies,
    parse_dependency_marker,
)
from backend.core.use_cases.agent_runner_prompt_handoffs import extract_prd_path
from backend.core.use_cases.delivery_dependency_edit import (
    replace_delivery_fields,
    replace_dependency_marker,
    validate_dependency_selection,
    validate_local_dependency_scope,
)
from backend.core.use_cases.issue_prd_publication import (
    parse_prd_publication_metadata,
    publish_prd_for_created_issue,
    validate_issue_prd_path,
)


@dataclass(frozen=True)
class IssueDependencyUpdate:
    """更新目标、完整替换的上游列表与策略。"""

    repository: RepositoryRunContext
    issue_number: int
    declaration: DependencyDeclaration
    clear_deliveries: bool = False


def can_update_issue_dependencies(issue: IssueSummary, repository: RepositoryRunContext) -> bool:
    """只允许开放且未处于执行、评审或故障状态的任务改变执行基础。

    Args:
        issue: 刚从远端读取的任务。
        repository: 仓库标签配置。

    Returns:
        是否处于可修改状态。
    """
    labels = repository.config.labels
    unsafe = {
        labels.running,
        labels.supervising,
        labels.review,
        "agent/review",
        labels.rework_prd,
        labels.failed,
        labels.blocked,
        "agent/automated-review-passed",
        labels.human_review,
    }
    return (
        issue.state.lower() == "open"
        and not is_human_controlled(issue.labels)
        and {label.casefold() for label in unsafe}.isdisjoint(
            label.casefold() for label in issue.labels
        )
    )


def update_issue_dependencies(
    request: IssueDependencyUpdate, github_client: IGitHubClient, process_runner: IProcessRunner
) -> dict[str, object]:
    """更新依赖、发布关联 PRD 后按真实门槛恢复排队状态。

    Args:
        request: 仓库、目标 Issue 与新的完整依赖声明。
        github_client: 仓库远端端口。
        process_runner: PRD 隔离发布所需进程端口。

    Returns:
        更新后的编号、策略、上游、标签与 PRD 发布结果。

    Raises:
        ValueError: 自依赖、非法策略、非排队状态或不安全的 PRD 路径。
        RuntimeError: 远端内容变化、发布失败或其他写入故障；任务保持出队。
    """
    repository = request.repository
    issue_number = request.issue_number
    declaration = request.declaration
    from backend.core.use_cases.upstream_delivery import validate_sources, format_reference

    if declaration.issue_numbers or declaration.references or not request.clear_deliveries:
        validate_dependency_selection(declaration)
    elif declaration.has_unsupported_references or declaration.sequence != "via-main":
        raise ValueError("Invalid replacement declaration.")
    if declaration.references and not callable(getattr(github_client, "delivery_sources", None)):
        validate_local_dependency_scope(declaration)
    validate_sources(github_client, declaration.references, issue_number)
    if issue_number <= 0 or issue_number in declaration.issue_numbers:
        raise ValueError("Target Issue must be positive and cannot depend on itself.")
    issue = github_client.get_issue(issue_number)
    if not can_update_issue_dependencies(issue, repository):
        raise ValueError(
            "Only open unstarted Issues can change dependencies; "
            "running/review or human-controlled tasks are refused."
        )
    previous = parse_dependency_marker(issue.body)
    if previous and previous.has_unsupported_references:
        validate_local_dependency_scope(previous)
    if previous and previous.references and not request.clear_deliveries:
        if not declaration.references:
            validate_local_dependency_scope(previous)
        if not set(previous.references).issubset(declaration.references):
            raise ValueError("Use --clear-deliveries to explicitly replace or remove upstreams.")
    if request.clear_deliveries and not (previous and previous.references):
        raise ValueError("No delivery references to clear.")
    for upstream_number in declaration.issue_numbers:
        github_client.get_issue(upstream_number)
    verdict = evaluate_dependencies(declaration, github_client, repository.config.labels)
    prd_anchor = extract_prd_path(issue.body)
    prd_path = None
    previous_prd_text = None
    revised_prd_text = None
    if prd_anchor:
        prd_path, relative_prd_path = validate_issue_prd_path(
            repository.repo_path, Path(prd_anchor)
        )
        previous_prd_text = prd_path.read_text(encoding="utf-8")
        if not declaration.references and not request.clear_deliveries:
            validate_local_dependency_scope(parse_dependency_marker(previous_prd_text))
        revised_prd_text = replace_delivery_fields(
            previous_prd_text,
            DeliveryDependencyDeclaration(
                depends_on_issues=declaration.issue_numbers,
                references=declaration.references,
                gate_type="hard",
                sequence=declaration.sequence,
            ),
            allow_removal=request.clear_deliveries,
        )
        revised_prd_text = (
            replace_dependency_marker(revised_prd_text, declaration)
            if "kc:depends-on" in revised_prd_text
            else revised_prd_text
        )
    from backend.core.use_cases.upstream_delivery import protect_publication

    protect_publication(
        github_client, (replace_dependency_marker(issue.body, declaration), revised_prd_text or "")
    )
    labels = repository.config.labels
    was_ready = labels.ready in issue.labels
    was_waiting = labels.waiting in issue.labels
    publication_metadata = parse_prd_publication_metadata(issue.body)
    # 旧单仓任务沿用 waiting 语义。跨仓任务的等待状态本身永远不能授予执行权。
    cross_repo = bool(declaration.references or (previous and previous.references))
    preserved_queue_ready = was_ready or (
        was_waiting
        and (publication_metadata.queue_ready if publication_metadata else not cross_repo)
    )
    # 先退出 ready，再复读远端状态，避免在已被认领的任务上改正文。
    github_client.edit_issue_labels(issue_number, remove=[labels.ready, labels.waiting])
    fresh_issue = github_client.get_issue(issue_number)
    if not can_update_issue_dependencies(fresh_issue, repository):
        raise RuntimeError(
            "Issue was claimed or closed during the update; dependency edits were not applied."
        )
    if fresh_issue.body != issue.body:
        raise RuntimeError(
            "Issue body changed during the update; reread and retry. Issue remains dequeued."
        )
    new_body = replace_dependency_marker(fresh_issue.body, declaration)
    publication_commit = None
    try:
        if prd_path is not None:
            if prd_path.read_text(encoding="utf-8") != previous_prd_text:
                raise RuntimeError("Local PRD changed during the update; reread and retry.")
            prd_path.write_text(revised_prd_text, encoding="utf-8")
            publication = publish_prd_for_created_issue(
                issue=replace(fresh_issue, body=new_body),
                absolute_prd_path=prd_path,
                relative_prd_path=relative_prd_path,
                repo_path=repository.repo_path,
                git_remote=repository.config.git.remote,
                git_base_branch=repository.config.git.base_branch,
                queue_ready=preserved_queue_ready,
                github_client=github_client,
                process_runner=process_runner,
                labels_config=labels,
                expected_previous_text=previous_prd_text,
            )
            publication_commit = publication.commit_sha
        else:
            github_client.edit_issue_body(issue_number, new_body)
        if not can_update_issue_dependencies(github_client.get_issue(issue_number), repository):
            raise RuntimeError("Issue became active during publication; readiness was not changed.")
        add_labels: list[str] = []
        remove_labels: list[str] = []
        if preserved_queue_ready:
            add_labels.append(labels.ready)
        else:
            remove_labels.append(labels.ready)
        if verdict.satisfied:
            remove_labels.append(labels.waiting)
            status_label: str | None = labels.ready if preserved_queue_ready else None
        else:
            add_labels.append(labels.waiting)
            status_label = labels.waiting
        if add_labels or remove_labels:
            github_client.edit_issue_labels(
                issue_number,
                add=add_labels,
                remove=remove_labels,
            )
    except Exception as exc:
        if prd_path is not None and prd_path.read_text(encoding="utf-8") == revised_prd_text:
            prd_path.write_text(previous_prd_text, encoding="utf-8")
        raise RuntimeError(
            f"Dependency update incomplete for Issue #{issue_number}; it remains dequeued. "
            f"Inspect the PRD and Issue, then retry this command. Cause: {exc}"
        ) from exc
    return {
        "issue_number": issue_number,
        "depends_on": list(declaration.issue_numbers),
        **(
            {"deliveries": [format_reference(ref) for ref in declaration.references]}
            if declaration.references
            else {}
        ),
        "sequence": declaration.sequence,
        "status_label": status_label,
        "prd_path": prd_anchor,
        "prd_commit": publication_commit,
    }
