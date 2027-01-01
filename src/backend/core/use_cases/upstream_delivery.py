"""在本机授权表限定的范围内核对上游身份、合入、验收和可见依赖图。"""

import logging
from dataclasses import replace

from backend.core.shared.interfaces.agent_runner import IGitHubClient
from backend.core.shared.models.agent_runner import DependencyReference, UpstreamDelivery
from backend.core.shared.models.cross_repo_candidate import (
    UpstreamCandidate,
    is_immutable_commit_sha,
)
from backend.core.shared.models.readiness import Readiness
from backend.core.use_cases.agent_runner_dependencies import (
    merge_dependency_references,
    parse_dependency_marker,
)
from backend.core.use_cases.delivery_readiness import (
    DeliveryRead,
    approved_probes,
    matches_build,
    verify_probes,
)
from backend.core.use_cases.cross_repo_candidate_policy import (
    candidate_snapshot_error,
    candidate_source_policy_error,
    safe_candidate_wait_code,
)

_logger = logging.getLogger(__name__)

_MAX_DELIVERY_READS = 32


def format_reference(reference: DependencyReference) -> str:
    """受限来源只序列化随机别名，普通来源规范化为 HTTPS。"""
    if reference.host == "restricted":
        token = f"restricted:{reference.repository}"
    elif reference.host == "github.com":
        token = f"https://github.com/{reference.owner}/{reference.repository}/issues/{reference.issue_number}"
    else:
        raise ValueError("Unsupported upstream host.")
    if reference.condition == "accepted":
        token += " condition=accepted"
    return " ".join([token, *reference.readiness.tokens()])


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
        ):
            raise ValueError("Expected one GitHub Issue URL or restricted alias with conditions.")
        reference = declaration.references[0]
        canonical = format_reference(reference)
        if reference.condition == "merged":
            token = token.replace(" condition=merged", "", 1)
        if token.strip() != canonical:
            raise ValueError("Expected a canonical HTTPS GitHub Issue URL or restricted alias.")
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


def authorized_source_for(reference: DependencyReference, sources: list[dict]) -> tuple[dict, int]:
    """按引用匹配唯一授权来源（受限别名或公开 slug）；未命中或重复则抛错。

    Args:
        reference: 跨仓依赖引用。
        sources: 本机授权来源列表。

    Returns:
        tuple[dict, int]: 授权来源字典与该来源绑定的 Issue 编号。

    Raises:
        ValueError: 来源未授权或重复绑定。
    """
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


def _final_git_object_oid(target: dict) -> str | None:
    """递归解开 GitHub 返回的 annotated tag 对象，直到最终 Git 对象。"""
    current = target
    visited: set[int] = set()
    while isinstance(current, dict):
        if id(current) in visited:
            return None
        visited.add(id(current))
        oid = current.get("oid")
        nested = current.get("target")
        if current.get("__typename") == "Commit":
            return oid if isinstance(oid, str) and nested is None else None
        if current.get("__typename") != "Tag" or not isinstance(nested, dict):
            return None
        current = nested
    return None


def _node_error(node: dict | None, source: dict, *, private: bool = False) -> str:
    """核对来源仓库节点身份、可见性与读取权限是否仍与授权一致。"""
    if (
        not node
        or node["id"] != source["node_id"]
        or node["nameWithOwner"].casefold() != source["slug"].casefold()
        or (not private and node["visibility"] != "PUBLIC")
        or not node["viewerPermission"]
    ):
        return "仓库身份或可见性变化"
    return ""


def _issue_dependencies(
    body: str, reference: DependencyReference, *, private: bool = False
) -> tuple[DependencyReference, ...]:
    """解析上游 Issue 的直接依赖并把本仓编号限定到上游来源仓库。"""
    declaration = parse_dependency_marker(body)
    parents: list[DependencyReference] = []
    if declaration:
        if declaration.has_unsupported_references or (private and declaration.issue_numbers):
            raise ValueError("无法核实上游关系")
        parents.extend(declaration.references)
        parents.extend(
            replace(reference, issue_number=n, condition="merged", readiness=Readiness())
            for n in declaration.issue_numbers
        )
    return tuple(parents)


def _snapshot(
    reference: DependencyReference, client: IGitHubClient, sources: list[dict], read: DeliveryRead
) -> UpstreamDelivery:
    source, number = authorized_source_for(reference, sources)
    if read.validate_only:
        approved_probes(source, reference.readiness)
    release_tag = "" if read.validate_only else reference.readiness.tag
    if not release_tag:
        node = client.delivery_snapshot(source["node_id"], number)
    elif reference.readiness.tag_only:
        node = client.delivery_snapshot(source["node_id"], number, release_tag, tag_only=True)
    else:
        node = client.delivery_snapshot(source["node_id"], number, release_tag)
    private = reference.host == "restricted"
    node_error = _node_error(node, source, private=private)
    if node_error:
        raise ValueError(node_error)
    issue = node["issue"]
    if issue["number"] != number:
        raise ValueError("来源任务身份变化")
    parents = _issue_dependencies(issue["body"], reference, private=private)
    delivery = UpstreamDelivery(
        reference=reference,
        target_branch=source["base"],
        merged_into="",
        merge_sha="",
        dependencies=parents,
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
    release = node.get("release") or {}
    release_tag_value = release.get("tagName")
    release_target = (release.get("tag") or {}).get("target") or {}
    version_target = (node.get("versionRef") or {}).get("target") or {}
    release_sha = _final_git_object_oid(version_target)
    merge_sha = pr["mergeCommit"]["oid"]
    published = reference.readiness.tag_only or (
        release_tag_value == release_tag
        and isinstance(release_target.get("oid"), str)
        and release_target["oid"] == version_target.get("oid")
        and release.get("isDraft") is False
        and release.get("isPrerelease") is False
    )
    waiting = ""
    if (
        not isinstance(merge_sha, str)
        or len(merge_sha) != 40
        or merge_sha == "0" * 40
        or any(c not in "0123456789abcdef" for c in merge_sha)
    ):
        return replace(delivery, waiting_reason="无有效合入提交")
    if pr["baseRefName"] != source["base"]:
        waiting = "等待目标分支合入"
    elif reference.condition == "accepted" and accepted != merge_sha:
        waiting = reason
    elif release_tag:
        if not published or not release_sha:
            waiting = "等待指定发布版本"
        elif not matches_build(source, release_tag, merge_sha, release_sha):
            waiting = "发布版本提交与合入提交不符"
        elif not client.pin_delivery_tag(node["id"], release_tag, release_sha):
            waiting = "发布标签与首次核验记录不符"
    snapshot = replace(
        delivery,
        merged_into=pr["baseRefName"],
        merge_sha=merge_sha,
        accepted_sha=accepted,
        released_tag=release_tag if not waiting else None,
        released_sha=release_sha if not waiting else None,
        mapped_build=release_sha
        if release_tag and not waiting and release_sha != merge_sha
        else None,
        waiting_reason=waiting,
    )
    return snapshot if read.validate_only else verify_probes(snapshot, source, client, read)


def candidate_graph_is_acyclic(
    reference: DependencyReference, client: IGitHubClient, sources: list[dict]
) -> bool:
    """核对含跨仓 Stack 边的声明图无自环、间接环且来源可核验。

    Args:
        reference: 候选上游引用。
        client: 本机授权的 GitHub 读取端口。
        sources: 已加载的本机授权来源表。

    Returns:
        bool: 图可完整核实且无环时返回 True；未知、超预算或含不支持引用返回 False。
    """
    active: set[tuple[str, int]] = set()
    visited: set[tuple[str, int]] = set()
    budget = _MAX_DELIVERY_READS

    def visit(current: DependencyReference) -> bool:
        nonlocal budget
        try:
            source, number = authorized_source_for(current, sources)
            node_key = (source["node_id"], number)
            if node_key in active or node_key in visited:
                return node_key not in active
            if budget <= 0:
                return False
            budget -= 1
            node = client.delivery_snapshot(source["node_id"], number)
            if _node_error(node, source, private=current.host == "restricted"):
                return False
            if node["issue"]["number"] != number:
                return False
            parents = _issue_dependencies(
                node["issue"]["body"], current, private=current.host == "restricted"
            )
            active.add(node_key)
            acyclic = all(visit(parent) for parent in parents)
            active.remove(node_key)
            if acyclic:
                visited.add(node_key)
            return acyclic
        except Exception:  # noqa: BLE001 - 查询异常或授权撤销一律不能证明无环。
            return False

    return visit(reference)


def read_upstream_candidate(
    reference: DependencyReference, client: IGitHubClient
) -> tuple[UpstreamCandidate | None, str]:
    """按本机授权表读取唯一开放候选 PR 或已合入正式来源。

    只使用 ``delivery_sources`` 中绑定的仓库节点 ID 与编号查询，绝不从任务正文
    推断未授权仓库；开放 PR 必须目标分支匹配、head SHA 与 fork 白名单可核验。

    Args:
        reference: 下游声明的跨仓依赖引用。
        client: 具备 ``delivery_sources`` 与 ``delivery_snapshot`` 的读取端口。

    Returns:
        tuple[UpstreamCandidate | None, str]: 快照（无法构造时 None）与安全原因码。
    """
    try:
        if not callable(getattr(client, "delivery_sources", None)) or not callable(
            getattr(client, "delivery_snapshot", None)
        ):
            return None, "source_unverified"
        sources = client.delivery_sources()
        source, number = authorized_source_for(reference, sources)
        policy_error = candidate_source_policy_error(source)
        if policy_error:
            return None, policy_error
        node = client.delivery_snapshot(source["node_id"], number)
        if _node_error(node, source, private=reference.host == "restricted"):
            return None, "source_unverified"
        issue = node["issue"]
        if issue["number"] != number or not candidate_graph_is_acyclic(reference, client, sources):
            return None, "cycle_detected" if issue["number"] == number else "source_unverified"
        parents = _issue_dependencies(
            issue["body"], reference, private=reference.host == "restricted"
        )
        pulls = issue["closedByPullRequestsReferences"]
        if pulls["pageInfo"]["hasNextPage"]:
            return None, "pr_not_unique"
        config_version = source["stack_config_version"]
        base_kwargs = dict(
            reference=reference,
            source_node_id=node["id"],
            source_slug=source["slug"],
            config_version=config_version,
            dependencies=parents,
        )
        if issue["closed"]:
            merged = [
                pr
                for pr in pulls["nodes"]
                if pr.get("merged")
                and pr.get("baseRepository", {}).get("id") == node["id"]
                and pr.get("baseRefName") == source["base"]
            ]
            if issue.get("stateReason") != "COMPLETED" or len(merged) != 1:
                return None, "upstream_closed_unmerged"
            pr = merged[0]
            merge_sha = (pr.get("mergeCommit") or {}).get("oid", "")
            if not is_immutable_commit_sha(merge_sha):
                return None, "upstream_closed_unmerged"
            head_repo = pr.get("headRepository") or {}
            return UpstreamCandidate(
                **base_kwargs,
                pr_number=int(pr["number"]),
                head_sha=str(pr.get("headRefOid") or merge_sha),
                head_repo_slug=str(head_repo.get("nameWithOwner") or source["slug"]),
                head_repo_node_id=str(head_repo.get("id") or node["id"]),
                head_ref_name=str(pr.get("headRefName") or ""),
                base_branch=str(pr.get("baseRefName") or source["base"]),
                state="merged",
                merge_sha=merge_sha,
                merged_into=str(pr["baseRefName"]),
            ), ""
        open_prs = [
            pr
            for pr in pulls["nodes"]
            if not pr.get("merged") and pr.get("state", "OPEN") == "OPEN"
        ]
        if len(open_prs) != 1:
            return None, "pr_not_unique"
        pr = open_prs[0]
        head_repo = pr.get("headRepository") or {}
        base_repo_id = (pr.get("baseRepository") or {}).get("id")
        candidate = UpstreamCandidate(
            **base_kwargs,
            pr_number=int(pr["number"]),
            base_branch=str(pr.get("baseRefName") or ""),
            head_sha=str(pr.get("headRefOid") or ""),
            head_repo_slug=str(head_repo.get("nameWithOwner") or ""),
            head_repo_node_id=str(head_repo.get("id") or ""),
            head_ref_name=str(pr.get("headRefName") or ""),
            state="open",
            waiting_reason="" if base_repo_id == node["id"] else "base_mismatch",
        )
        return candidate, candidate_snapshot_error(candidate, reference, source)
    except Exception as exc:  # noqa: BLE001 - 授权撤销、限流或快照损坏均失败关闭。
        _logger.debug("Candidate snapshot read failed: %s", exc)
        return None, "source_unverified"


def evaluate_cross_repo_stack_source(
    reference: DependencyReference, client: IGitHubClient
) -> tuple[bool, str]:
    """判定跨仓 Stack 是否允许本次运行（开发期试用候选或已合入走正式复验）。

    Args:
        reference: 唯一的跨仓 Stack 依赖引用。
        client: GitHub 读取端口。

    Returns:
        tuple[bool, str]: 是否放行本次运行及安全原因码。
    """
    if verified_delivery_graph((reference,), client):
        return True, "upstream_merged"
    candidate, reason = read_upstream_candidate(reference, client)
    if candidate is None or reason:
        return False, safe_candidate_wait_code(reason)
    if candidate.state != "open":
        return False, "upstream_delivery_pending"
    return True, "candidate_open"


def verified_delivery_graph(
    references: tuple[DependencyReference, ...],
    github_client: IGitHubClient,
    *,
    read: DeliveryRead | None = None,
) -> bool:
    """创建编辑时只核对拓扑，执行及发布必须再核对每条边的实时条件。"""
    context = read or DeliveryRead()
    active = set()
    verified = {}
    sources = None
    try:
        if callable(getattr(github_client, "delivery_sources", None)):
            sources = github_client.delivery_sources()

        def visit(reference: DependencyReference) -> bool:
            key = reference.issue_key
            if sources is not None:
                source, number = authorized_source_for(reference, sources)
                if context.target == number and source["consumer"] == source["repo_id"]:
                    return False
                key = (source["node_id"], number)
            if key in active:
                context.failure_kind = "unmet"
                return False
            cache_key = (key, reference.readiness)
            if cache_key in verified:
                cached = verified[cache_key]
                return context.validate_only or cached.satisfies(reference)
            if len(active) + len(verified) >= _MAX_DELIVERY_READS:
                context.failure_kind = "unknown"
                return False
            delivery = (
                _snapshot(reference, github_client, sources, context)
                if sources is not None
                else github_client.read_authorized_delivery(reference)
            )
            if not isinstance(delivery, UpstreamDelivery) or not isinstance(
                delivery.dependencies, tuple
            ):
                context.failure_kind = "unknown"
                return False
            if not context.validate_only and not delivery.satisfies(reference):
                if not context.failure_kind:
                    context.failure_kind = "unmet"
                return False
            active.add(key)
            if not all(visit(parent) for parent in delivery.dependencies):
                return False
            active.remove(key)
            verified[cache_key] = delivery
            return True

        valid = all(visit(ref) for ref in merge_dependency_references(references))
        if not context.fresh:
            context.failure_kind = "unknown"
        return valid and context.fresh
    except Exception:  # noqa: BLE001 - 远端不可达、授权撤销或无效快照时不输出受限数据。
        context.failure_kind = "unknown"
        return False


def validate_sources(
    client: IGitHubClient, references: tuple[DependencyReference, ...], target: int | None = None
) -> None:
    """拒绝有环、不完整或未知的来源，阻止未授权公开。"""
    if references and not verified_delivery_graph(
        references, client, read=DeliveryRead(validate_only=True, target=target)
    ):
        raise ValueError("Cross-repository dependency is not authorized, cyclic or unverifiable.")


def recheck_publication(
    issue, client, labels, *, worktree_path=None, process_runner=None, config=None
) -> str | None:
    """在最终发布边界复核依赖声明及全部来源，无法确认时保留工作树。

    跨仓 Stack 额外要求上游已满足合入/验收条件，且工作树已针对实际合入提交
    移除候选覆盖完成重验；仅有候选绿灯一律拒绝交付。

    Returns:
        跨仓 Stack 复验过的下游提交，普通任务返回 None。
    """
    from backend.core.use_cases.agent_runner_dependencies import evaluate_dependencies
    from backend.core.use_cases.cross_repo_candidate_policy import is_cross_repo_stack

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
    verified_head = None
    if is_cross_repo_stack(declaration):
        if worktree_path is None or process_runner is None or config is None:
            raise RuntimeError(
                "Cross-repository stack delivery requires final-source verification context."
            )
        from backend.core.use_cases.cross_repo_candidate_gates import (
            FinalDeliveryCheckRequest,
            ensure_final_source_delivery_ready,
        )

        verified_head = ensure_final_source_delivery_ready(
            FinalDeliveryCheckRequest(
                worktree_path=worktree_path,
                issue=current,
                client=client,
                process_runner=process_runner,
                config=config,
            )
        )
    if (
        current.state.upper() != "OPEN"
        or not evaluate_dependencies(declaration, client, labels).satisfied
    ):
        raise RuntimeError("Upstream delivery changed or cannot be verified. Publication paused.")
    return verified_head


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
            projection_read = DeliveryRead()
            delivery = _snapshot(reference, client, sources, projection_read)
            ready = delivery.satisfies(reference)
            if ready and delivery.dependencies:
                ready = verified_delivery_graph(delivery.dependencies, client, read=projection_read)
            label = (
                "已满足"
                if ready
                else (
                    "等待上游依赖"
                    if delivery.satisfies(reference)
                    else delivery.waiting_reason or "等待目标分支合入"
                )
            )
            conditions = " ".join([reference.condition, *reference.readiness.tokens()])
            visible.append(
                BacklogDependency(
                    pending.from_path,
                    format_reference(replace(reference, condition="merged", readiness=Readiness())),
                    BacklogDependencyKind.DELIVERY if ready else BacklogDependencyKind.UNRESOLVED,
                    f"{conditions} · {label}",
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
