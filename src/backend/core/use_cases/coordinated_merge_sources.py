"""协调预览中无远端写入的跨仓来源检查。"""

from __future__ import annotations

import json
import os
from dataclasses import asdict, dataclass
from hashlib import sha256
from pathlib import Path

from backend.core.shared.interfaces.agent_runner import (
    WORKFLOW_CHILD_ENV_PROFILE,
    IGitHubClient,
    IProcessRunner,
)
from backend.core.shared.models.agent_runner import AppConfig, DependencyDeclaration, IssueSummary
from backend.core.shared.models.cross_repo_candidate import is_immutable_commit_sha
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
    expires_at: float = float("inf")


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


def _preview_git_output(stack: PreviewStackContext, args: list[str]) -> str | None:
    """只读取本地对象，禁用 lazy fetch、replace 和用户 Git 配置。"""
    result = stack.process_runner.run(
        ["git", "--no-lazy-fetch", "--no-replace-objects", "-c", "core.fsmonitor=false", *args],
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
    return result.stdout.rstrip("\n") if result.return_code == 0 else None


class _ReadOnlyDeliveryClient:
    """复用已授权读取，仅检查已有标签固定记录，不创建记录。"""

    def __init__(self, client: IGitHubClient) -> None:
        self._client = client
        self.observations: list[str] = []
        self.snapshots: list[tuple[tuple, dict, str]] = []
        self.pins: list[tuple[str, str, str]] = []
        self.unknown = False

    def delivery_sources(self) -> list[dict]:
        """重新读取消费方授权来源。"""
        return self._client.delivery_sources()

    def delivery_snapshot(self, *args, **kwargs) -> dict:
        """委托受限 GitHub 客户端的固定只读查询。"""
        snapshot = self._client.delivery_snapshot(*args, **kwargs)
        fingerprint = _digest(snapshot)
        self.snapshots.append((args, kwargs, fingerprint))
        self.observations.append(fingerprint)
        return snapshot

    def snapshots_stable(self) -> bool:
        """再次读取使用过的托管快照，检测读取期间的状态漂移。"""
        return all(
            _digest(self._client.delivery_snapshot(*args, **kwargs)) == fingerprint
            for args, kwargs, fingerprint in self.snapshots
        )

    def pin_delivery_tag(self, node_id: str, tag: str, commit_sha: str) -> bool:
        """只比较现有固定记录；预览不得创建新记录。"""
        read_pin = getattr(self._client, "read_delivery_tag_pin", None)
        pinned = read_pin(node_id, tag) if callable(read_pin) else None
        if pinned is None:
            self.unknown = True
            return False
        self.pins.append((node_id, tag, pinned))
        self.observations.append(_digest([node_id, tag, pinned]))
        return pinned == commit_sha

    def delivery_branch_tip(self, node_id: str, branch: str) -> str | None:
        """读取已授权上游分支，不调用可配置的 Git 远端。"""
        reader = getattr(self._client, "delivery_branch_tip", None)
        if not callable(reader):
            return None
        tip = reader(node_id, branch)
        self.observations.append(_digest([node_id, branch, tip]))
        return tip

    def pins_stable(self) -> bool:
        """重新核对使用过的本地标签绑定。"""
        read_pin = getattr(self._client, "read_delivery_tag_pin", None)
        return not self.pins or (
            callable(read_pin)
            and all(read_pin(node_id, tag) == pin for node_id, tag, pin in self.pins)
        )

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
            current_branch = _preview_git_output(
                stack, ["symbolic-ref", "--quiet", "--short", "HEAD"]
            )
            if (
                not report.matches_isolation(lease)
                or not lease.matches_task(
                    issue.url,
                    current_branch,
                    str(stack.worktree.resolve()),
                )
                or lease.state != "merged_final"
                or lease.issue_number != issue.number
                or report.mode != "final"
                or report.status != "final_verified"
                or not report.checks_passed
                or report.lease_id != lease.lease_id
                or report.generation != lease.generation
                or lease.merge_sha != report.merge_sha
                or lease.head_sha != report.merge_sha
                or report.head_sha != report.merge_sha
                or report.verified_head_sha != stack.expected_head
                or not is_immutable_commit_sha(stack.expected_head)
                or not is_immutable_commit_sha(stack.expected_base)
                or not is_immutable_commit_sha(report.base_head_sha)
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
                or lease.source_node_id != candidate.source_node_id
                or lease.source_slug.casefold() != candidate.source_slug.casefold()
                or lease.pr_number != candidate.pr_number
                or lease.base_branch != candidate.base_branch
                or report.base_branch != candidate.base_branch
                or lease.config_version != report.config_version
                or readonly.delivery_branch_tip(candidate.source_node_id, candidate.base_branch)
                != report.base_head_sha
            ):
                return PreviewDeliveryObservation("unknown")
            downstream_ref = (
                f"refs/remotes/{stack.config.git.remote or 'origin'}/"
                f"{stack.config.worktree.base_branch or stack.config.git.base_branch}"
            )
            for target, expected in (
                ("HEAD", stack.expected_head),
                (f"{stack.expected_head}^{{tree}}", report.verified_tree_sha),
                (downstream_ref, stack.expected_base),
            ):
                if (
                    _preview_git_output(stack, ["rev-parse", "--verify", "--quiet", target])
                    != expected
                ):
                    return PreviewDeliveryObservation("unknown")
            for extra in ([], ["--cached"]):
                if (
                    _preview_git_output(
                        stack,
                        [
                            "diff",
                            "--no-ext-diff",
                            "--no-textconv",
                            "--ignore-submodules=none",
                            "--quiet",
                            *extra,
                        ],
                    )
                    is None
                ):
                    return PreviewDeliveryObservation("unknown")
            untracked = _preview_git_output(
                stack, ["ls-files", "--others", "--exclude-standard", "-z"]
            )
            if untracked is None or any(
                name and not name.startswith((".agent-runner/", "node_modules/"))
                for name in untracked.split("\0")
            ):
                return PreviewDeliveryObservation("unknown")
            if (
                readonly.delivery_branch_tip(candidate.source_node_id, candidate.base_branch)
                != report.base_head_sha
                or _preview_git_output(stack, ["symbolic-ref", "--quiet", "--short", "HEAD"])
                != current_branch
                or _preview_git_output(stack, ["rev-parse", "--verify", "--quiet", "HEAD"])
                != stack.expected_head
                or _preview_git_output(stack, ["rev-parse", "--verify", "--quiet", downstream_ref])
                != stack.expected_base
            ):
                return PreviewDeliveryObservation("unknown")
            final_lease = store.load_lease(stack.worktree, strict=True)
            final_report = store.load_report(stack.worktree)
            if (
                final_lease is None
                or final_report is None
                or _digest([final_lease.to_dict(), final_report.to_dict()]) != before
            ):
                return PreviewDeliveryObservation("unknown")
            stack_fingerprint = before
        if (
            not read.fresh
            or not readonly.snapshots_stable()
            or not readonly.pins_stable()
            or not read.fresh
            or policy_before != delivery_policy_digest(client)
        ):
            return PreviewDeliveryObservation("unknown")
        fresh_issue = client.get_issue(issue.number)
        if (
            fresh_issue.number != issue.number
            or fresh_issue.url.casefold().rstrip("/") != issue.url.casefold().rstrip("/")
            or fresh_issue.state.upper() != issue.state.upper()
            or parse_dependency_marker(fresh_issue.body) != declaration
            or not read.fresh
        ):
            return PreviewDeliveryObservation("unknown")
        if not verified:
            state = "unknown" if readonly.unknown else (read.failure_kind or "unknown")
            return PreviewDeliveryObservation(state)
        return PreviewDeliveryObservation(
            "verified",
            _digest([asdict(declaration), policy_before, readonly.observations, stack_fingerprint]),
            read.expires_at,
        )
    except Exception:  # noqa: BLE001 - 不回显受限来源，未知一律阻塞。
        return PreviewDeliveryObservation("unknown")


def verified_preview_delivery(
    declaration: DependencyDeclaration, client: IGitHubClient, issue: IssueSummary
) -> bool:
    """兼容已有调用者，只对完全验证的来源返回 True。"""
    return observe_preview_delivery(declaration, client, issue).state == "verified"
