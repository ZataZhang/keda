"""在本机授权表限定的范围内核对上游身份、合入、验收和可见依赖图。"""

from dataclasses import replace

from backend.core.shared.interfaces.agent_runner import IGitHubClient
from backend.core.shared.models.agent_runner import DependencyReference, UpstreamDelivery
from backend.core.use_cases.agent_runner_dependencies import (
    parse_dependency_marker,
    merge_dependency_references,
)

_MAX_DELIVERY_READS = 32


def format_reference(reference: DependencyReference) -> str:
    """受限来源只序列化随机别名，普通来源规范化为 HTTPS。"""
    if reference.host == "restricted":
        token = f"restricted:{reference.repository}"
    elif reference.host == "github.com":
        token = f"https://github.com/{reference.owner}/{reference.repository}/issues/{reference.issue_number}"
    else:
        raise ValueError("Unsupported upstream host.")
    return token if reference.condition == "merged" else token + " condition=accepted"


def cli_references(tokens: tuple[str, ...]) -> tuple[DependencyReference, ...]:
    """复用依赖标记的解析规则，每个参数只允许指定一个目标。"""
    references = []
    for token in tokens:
        declaration = parse_dependency_marker(f"<!-- kc:depends-on {token} -->")
        if (
            not declaration
            or declaration.has_unsupported_references
            or declaration.issue_numbers
            or len(declaration.references) != 1
            or token.strip()
            not in (
                format_reference(declaration.references[0]),
                format_reference(declaration.references[0]) + " condition=merged"
                if declaration.references[0].condition == "merged"
                else "",
            )
        ):
            raise ValueError(
                "Expected an HTTPS GitHub Issue URL or restricted alias and optional condition."
            )
        references.extend(declaration.references)
    return merge_dependency_references(tuple(references))


def _accepted(issue: dict, source: dict, merge: dict) -> tuple[str | None, str]:
    sha = merge["mergeCommit"]["oid"]
    for comment in reversed(issue["comments"]["nodes"]):
        author = comment.get("author") or {}
        if author.get("id") not in source.get("reviewers", []):
            continue
        body = comment["body"].strip()
        if body.startswith(("/kc-accept", "/kc-revoke")):
            if (
                not comment["lastEditedAt"]
                and body == f"/kc-accept {sha}"
                and comment["createdAt"] >= max(merge["mergedAt"], issue["closedAt"])
            ):
                return sha, ""
            return None, ("验收已撤销" if body.startswith("/kc-revoke") else "验收版本或时间不符")
    return None, "等待版本验收"


def _source(reference: DependencyReference, sources: list[dict]) -> tuple[dict, int]:
    restricted = reference.host == "restricted"
    matches = []
    for source in sources:
        if restricted:
            if source.get("alias") == reference.repository:
                matches.append((source, source["issue"]))
        elif (
            not source.get("alias")
            and reference.host == "github.com"
            and source["slug"].casefold() == "/".join(reference.issue_key[1:3])
        ):
            matches.append((source, reference.issue_number))
    if len(matches) != 1:
        raise ValueError("未授权或重复绑定")
    return matches[0]


def _snapshot(
    reference: DependencyReference, client: IGitHubClient, sources: list[dict]
) -> UpstreamDelivery:
    source, number = _source(reference, sources)
    node = client.delivery_snapshot(source["node_id"], number)
    private = reference.host == "restricted"
    if (
        not node
        or node["id"] != source["node_id"]
        or node["nameWithOwner"].casefold() != source["slug"].casefold()
        or (not private and node["visibility"] != "PUBLIC")
        or not node["viewerPermission"]
    ):
        raise ValueError("仓库身份或可见性变化")
    issue = node["issue"]
    if issue["number"] != number:
        raise ValueError("来源任务身份变化")
    declaration = parse_dependency_marker(issue["body"])
    parents = []
    if declaration:
        if declaration.has_unsupported_references or (private and declaration.issue_numbers):
            raise ValueError("无法核实上游关系")
        parents.extend(declaration.references)
        parents.extend(
            replace(reference, issue_number=n, condition="merged")
            for n in declaration.issue_numbers
        )
    delivery = UpstreamDelivery(
        reference=reference,
        target_branch=source["base"],
        merged_into="",
        merge_sha="",
        dependencies=tuple(parents),
    )
    pulls = issue["closedByPullRequestsReferences"]
    if (
        not issue["closed"]
        or issue["stateReason"] != "COMPLETED"
        or pulls["pageInfo"]["hasNextPage"]
    ):
        return replace(
            delivery,
            waiting_reason=(
                "等待关闭或重新交付" if not issue["closed"] else "非完成关闭或关联不完整"
            ),
        )
    merged = [pr for pr in pulls["nodes"] if pr["merged"]]
    if len(merged) != 1 or merged[0]["baseRepository"]["id"] != node["id"]:
        return replace(delivery, waiting_reason="缺少唯一合入记录")
    pr = merged[0]
    accepted, reason = _accepted(issue, source, pr)
    return replace(
        delivery,
        merged_into=pr["baseRefName"],
        merge_sha=pr["mergeCommit"]["oid"],
        accepted_sha=accepted,
        waiting_reason=reason if pr["baseRefName"] == source["base"] else "合入分支不符",
    )


def verified_delivery_graph(
    references: tuple[DependencyReference, ...],
    github_client: IGitHubClient,
    *,
    validate_only: bool = False,
    target: int | None = None,
) -> bool:
    """创建编辑时只核对拓扑，执行及发布必须再核对每条边的实时条件。"""
    active = set()
    verified = {}
    sources = None
    try:
        if callable(getattr(github_client, "delivery_sources", None)):
            sources = github_client.delivery_sources()

        def visit(reference: DependencyReference) -> bool:
            key = reference.issue_key
            if sources is not None:
                source, number = _source(reference, sources)
                if target == number and source["consumer"] == source["repo_id"]:
                    return False
                key = (source["node_id"], number)
            if key in active:
                return False
            if key in verified:
                cached = verified[key]
                return validate_only or cached.satisfies(reference)
            if len(active) + len(verified) >= _MAX_DELIVERY_READS:
                return False
            delivery = (
                _snapshot(reference, github_client, sources)
                if sources is not None
                else github_client.read_authorized_delivery(reference)
            )
            if not isinstance(delivery, UpstreamDelivery) or not isinstance(
                delivery.dependencies, tuple
            ):
                return False
            if not validate_only and not delivery.satisfies(reference):
                return False
            active.add(key)
            if not all(visit(parent) for parent in delivery.dependencies):
                return False
            active.remove(key)
            verified[key] = delivery
            return True

        return all(visit(ref) for ref in merge_dependency_references(references))
    except Exception:  # noqa: BLE001 - 远端不可达、授权撤销或无效快照时不输出受限数据。
        return False


def validate_sources(
    client: IGitHubClient, references: tuple[DependencyReference, ...], target: int | None = None
) -> None:
    """拒绝有环、不完整或未知的来源，阻止未授权公开。"""
    if references and not verified_delivery_graph(
        references, client, validate_only=True, target=target
    ):
        raise ValueError("Cross-repository dependency is not authorized, cyclic or unverifiable.")


def recheck_publication(issue, client, labels) -> None:
    """在最终发布边界复核依赖声明及全部来源，无法确认时保留工作树。"""
    from backend.core.use_cases.agent_runner_dependencies import evaluate_dependencies

    declaration = parse_dependency_marker(issue.body)
    current = client.get_issue(issue.number)
    fresh = parse_dependency_marker(current.body)
    if not any(d and (d.references or d.has_unsupported_references) for d in (declaration, fresh)):
        return
    if declaration is None or fresh != declaration:
        raise RuntimeError("Upstream delivery changed. Publication paused.")
    try:
        protect_publication(client, (current.title, current.body))
    except ValueError:
        raise RuntimeError("Restricted dependency found. Publication paused.") from None
    if (
        current.state.upper() != "OPEN"
        or not evaluate_dependencies(declaration, client, labels).satisfied
    ):
        raise RuntimeError("Upstream delivery changed or cannot be verified. Publication paused.")


def project_deliveries(client, edges, declared, marker):
    """只向有权读取的本机投影公开上游；私有边合并为一个无反向关系的占位。"""
    from backend.core.shared.models.backlog import BacklogDependency, BacklogDependencyKind

    pending = next(edge for edge in edges if edge.to_path == "受限前置")
    visible = [edge for edge in edges if edge is not pending]
    unresolved = False
    private_ready = False
    try:
        sources = client.delivery_sources()
        declarations = [declared] + ([marker] if marker is not None else [])
        unresolved = any(d.has_unsupported_references for d in declarations)
        for reference in merge_dependency_references(*(d.references for d in declarations)):
            if reference.host == "restricted":
                if verified_delivery_graph((reference,), client):
                    private_ready = True
                else:
                    unresolved = True
                continue
            delivery = _snapshot(reference, client, sources)
            ready = delivery.satisfies(reference)
            if ready and delivery.dependencies:
                ready = verified_delivery_graph(delivery.dependencies, client)
            label = (
                "已满足"
                if ready
                else (
                    "等待上游依赖"
                    if delivery.satisfies(reference)
                    else delivery.waiting_reason or "等待目标分支合入"
                )
            )
            visible.append(
                BacklogDependency(
                    pending.from_path,
                    format_reference(replace(reference, condition="merged")),
                    BacklogDependencyKind.DELIVERY if ready else BacklogDependencyKind.UNRESOLVED,
                    f"{reference.condition} · {label}",
                )
            )
    except Exception:  # noqa: BLE001 - 限流、失权及来源失效都只显示匿名提示。
        unresolved = True
    if unresolved:
        visible.append(pending)
    elif private_ready:
        visible.append(
            replace(pending, kind=BacklogDependencyKind.DELIVERY, detail="受限前置已满足")
        )
    return tuple(visible)


def protect_publication(client, texts, files=()) -> None:
    """在内容生成或发布之前拒绝受限仓库标识和未经检查的二进制附件。"""
    if not callable(getattr(client, "delivery_sources", None)):
        return
    try:
        restricted = [source for source in client.delivery_sources() if source.get("alias")]
    except (KeyError, ValueError, TypeError, OSError):
        raise ValueError("Cannot verify delivery policy.") from None
    if not restricted:
        return
    try:
        material = [*texts]
        for path in files:
            if path.stat().st_size > 4_194_304:
                raise ValueError("Restricted attachment cannot be checked.")
            material.extend((path.name, path.read_text(encoding="utf-8")))
        for source in restricted:
            tokens = [
                source["slug"],
                source["node_id"],
                source["repo_id"],
                *source.get("private_terms", []),
            ]
            if any(
                token.casefold() in text.casefold()
                for text in material
                for token in tokens
                if token
            ):
                raise ValueError(
                    "Restricted dependency identity in publication. Use only the opaque alias."
                )
    except (UnicodeError, OSError):
        raise ValueError("Restricted attachment cannot be checked.") from None


def delivery_policy_digest(client: IGitHubClient) -> str:
    """快照只保存本机授权配置摘要，读取者失去授权后不能沿用旧投影。"""
    import hashlib
    import json

    try:
        sources = client.delivery_sources()
        return hashlib.sha256(json.dumps(sources, sort_keys=True).encode()).hexdigest()
    except (AttributeError, TypeError, ValueError, OSError, KeyError):
        return ""


def has_delivery_projection(payload: dict) -> bool:
    """判断快照中是否包含受本机授权约束的依赖。"""
    return any(
        edge["to_path"] == "受限前置" or edge["to_path"].startswith("https://github.com/")
        for prd in payload.get("prds", [])
        for edge in prd.get("delivery_dependencies", ())
    )
