"""协调预览中无远端写入的跨仓来源检查。"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path

from backend.core.shared.interfaces.agent_runner import (
    WORKFLOW_CHILD_ENV_PROFILE,
    IGitHubClient,
    IProcessRunner,
)
from backend.core.shared.models.agent_runner import AppConfig, DependencyDeclaration, IssueSummary
from backend.core.use_cases.agent_runner_dependencies import parse_dependency_marker
from backend.core.use_cases.cross_repo_candidate_store import CandidateStore
from backend.core.use_cases.delivery_readiness import DeliveryRead
from backend.core.use_cases.upstream_delivery import (
    authorized_source_for,
    delivery_policy_digest,
    protect_publication,
    read_upstream_candidate,
    verified_delivery_graph,
)


@dataclass(frozen=True)
class PreviewDeliveryObservation:
    """授权来源的当前状态和不暴露原始内容的版本摘要。"""

    state: str
    fingerprint: str | None = None


@dataclass(frozen=True)
class PreviewStackContext:
    """正式来源复核所需的本地工作树和托管版本。"""

    worktree: Path
    process_runner: IProcessRunner
    config: AppConfig
    expected_head: str
    expected_base: str


def _digest(value: object) -> str:
    return sha256(
        json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    ).hexdigest()


class _ReadOnlyDeliveryClient:
    """复用已授权读取，仅检查已有标签固定记录，不创建记录。"""

    def __init__(self, client: IGitHubClient) -> None:
        self._client = client
        self.observations: list[str] = []
        self.unknown = False

    def delivery_sources(self) -> list[dict]:
        """重新读取消费方授权来源。"""
        return self._client.delivery_sources()

    def delivery_snapshot(self, *args, **kwargs) -> dict:
        """委托受限 GitHub 客户端的固定只读查询。"""
        snapshot = self._client.delivery_snapshot(*args, **kwargs)
        self.observations.append(_digest(snapshot))
        return snapshot

    def pin_delivery_tag(self, node_id: str, tag: str, commit_sha: str) -> bool:
        """只比较现有固定记录；预览不得创建新记录。"""
        read_pin = getattr(self._client, "read_delivery_tag_pin", None)
        pinned = read_pin(node_id, tag) if callable(read_pin) else None
        if pinned is None:
            self.unknown = True
            return False
        self.observations.append(_digest([node_id, tag, pinned]))
        return pinned == commit_sha

    def read_delivery_probe(self, request):
        """仅请求本机授权表登记的只读探针。"""
        reader = getattr(self._client, "read_delivery_probe", None)
        if not callable(reader):
            self.unknown = True
            raise ValueError("Authorized readiness probe is unavailable.")
        observation = reader(request)
        if observation.reason:
            self.unknown = True
        self.observations.append(_digest([request.scope, observation.value, observation.reason]))
        return observation


def observe_preview_delivery(
    declaration: DependencyDeclaration,
    client: IGitHubClient,
    issue: IssueSummary,
    *,
    stack: PreviewStackContext | None = None,
) -> PreviewDeliveryObservation:
    """只读复核已授权来源；未知、未满足和已验证分别返回。"""
    if (
        declaration.has_unsupported_references
        or not declaration.references
        or not callable(getattr(client, "delivery_sources", None))
        or not callable(getattr(client, "delivery_snapshot", None))
    ):
        return PreviewDeliveryObservation("unknown")
    try:
        policy_before = delivery_policy_digest(client)
        if not policy_before:
            return PreviewDeliveryObservation("unknown")
        protect_publication(client, (issue.title, issue.body))
        readonly = _ReadOnlyDeliveryClient(client)
        read = DeliveryRead()
        verified = verified_delivery_graph(declaration.references, readonly, read=read)
        stack_fingerprint = None
        if verified and declaration.sequence == "stack":
            if stack is None:
                return PreviewDeliveryObservation("unknown")
            store = CandidateStore()
            lease = store.load_lease(stack.worktree, strict=True)
            report = store.load_report(stack.worktree)
            if lease is None or report is None:
                return PreviewDeliveryObservation("unknown")
            before = _digest([lease.to_dict(), report.to_dict()])
            if (
                not report.matches_isolation(lease)
                or not lease.matches_task(
                    issue.url,
                    stack.config.worktree.branch,
                    str(stack.worktree.resolve()),
                )
                or lease.state != "merged_final"
                or report.mode != "final"
                or report.status != "final_verified"
                or not report.checks_passed
                or report.lease_id != lease.lease_id
                or report.generation != lease.generation
                or lease.merge_sha != report.merge_sha
                or report.verified_head_sha != stack.expected_head
                or report.base_head_sha != stack.expected_base
            ):
                return PreviewDeliveryObservation("unknown")
            reference = declaration.references[0]
            candidate, reason = read_upstream_candidate(reference, readonly)
            source, _ = authorized_source_for(reference, client.delivery_sources())
            if (
                candidate is None
                or reason
                or candidate.state != "merged"
                or candidate.merge_sha != report.merge_sha
                or source is None
                or report.config_version != source.get("stack_config_version")
            ):
                return PreviewDeliveryObservation("unknown")
            for target in (stack.expected_head, stack.expected_base):
                ancestry = stack.process_runner.run(
                    [
                        "git",
                        "--no-lazy-fetch",
                        "--no-replace-objects",
                        "merge-base",
                        "--is-ancestor",
                        report.merge_sha,
                        target,
                    ],
                    cwd=stack.worktree,
                    check=False,
                    capture_output=True,
                    timeout=20,
                    env_profile=WORKFLOW_CHILD_ENV_PROFILE,
                    env_overrides={
                        "GIT_OPTIONAL_LOCKS": "0",
                        "GIT_CONFIG_NOSYSTEM": "1",
                        "GIT_CONFIG_GLOBAL": os.devnull,
                    },
                )
                if ancestry.return_code != 0:
                    return PreviewDeliveryObservation("unknown")
            stack_fingerprint = before
        if not read.fresh or policy_before != delivery_policy_digest(client):
            return PreviewDeliveryObservation("unknown")
        fresh_issue = client.get_issue(issue.number)
        if (
            fresh_issue.number != issue.number
            or fresh_issue.url.casefold().rstrip("/") != issue.url.casefold().rstrip("/")
            or fresh_issue.state.upper() != issue.state.upper()
            or parse_dependency_marker(fresh_issue.body) != declaration
        ):
            return PreviewDeliveryObservation("unknown")
        if not verified:
            state = "unknown" if readonly.unknown else (read.failure_kind or "unknown")
            return PreviewDeliveryObservation(state)
        return PreviewDeliveryObservation(
            "verified", _digest([policy_before, readonly.observations, stack_fingerprint])
        )
    except Exception:  # noqa: BLE001 - 不回显受限来源，未知一律阻塞。
        return PreviewDeliveryObservation("unknown")


def verified_preview_delivery(
    declaration: DependencyDeclaration, client: IGitHubClient, issue: IssueSummary
) -> bool:
    """兼容已有调用者，只对完全验证的来源返回 True。"""
    return observe_preview_delivery(declaration, client, issue).state == "verified"
