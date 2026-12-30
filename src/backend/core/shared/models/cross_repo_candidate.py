"""跨仓 Stack 候选版本、租约与消费证明的数据模型。"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from backend.core.shared.models.agent_runner import DependencyReference

_CANDIDATE_CONSUMER_KINDS = ("python", "npm", "service", "cli")


def is_immutable_commit_sha(value: str) -> bool:
    """判断字符串是否为非零的 40 位小写十六进制 Git 提交号。

    Args:
        value: 待核对的提交号字符串。

    Returns:
        bool: 是合法的非零 40 位十六进制提交号时返回 True。
    """
    return bool(re.fullmatch(r"[0-9a-f]{40}", value)) and value != "0" * 40


@dataclass(frozen=True)
class UpstreamCandidate:
    """从授权快照读取到的上游候选 PR 身份与不可变提交。

    Attributes:
        reference: 下游声明的跨仓 Issue 引用。
        source_node_id: 本机授权表绑定的来源仓库节点 ID。
        source_slug: 来源仓库的 owner/name。
        pr_number: 关联候选 PR 编号。
        base_branch: 候选 PR 的目标分支。
        head_sha: 远端 PR 当前不可变 head 提交号。
        head_repo_slug: PR head 所在仓库（同仓或 fork）的 owner/name。
        head_repo_node_id: PR head 仓库的节点 ID。
        head_ref_name: PR head 分支名。
        config_version: 本机授权的环境准备配置版本。
        state: 上游交付状态，``open`` / ``closed`` / ``merged``。
        merge_sha: 合入后的真实提交号（未合入为空）。
        merged_into: 实际合入目标分支。
        waiting_reason: 机器可读的安全等待原因码，不含受限仓库名。
        dependencies: 上游 Issue 声明的直接依赖，用于环路核对。
    """

    reference: DependencyReference
    source_node_id: str
    source_slug: str
    pr_number: int
    base_branch: str
    head_sha: str
    head_repo_slug: str
    head_repo_node_id: str
    head_ref_name: str
    config_version: str
    state: str = "open"
    merge_sha: str = ""
    merged_into: str = ""
    waiting_reason: str = ""
    dependencies: tuple[DependencyReference, ...] = ()


@dataclass(frozen=True)
class ConsumerProof:
    """一类消费者在隔离环境中实际加载的路径、标识与制品摘要。

    Attributes:
        kind: 消费者类型（``python`` / ``npm`` / ``service`` / ``cli``）。
        loaded_path: 消费者实际解析到的模块、可执行文件或服务入口路径。
        marker: 消费者进程实际输出的版本标识（可区分候选 A/B 与正式 M、全局 G）。
        artifact_sha256: 构建出的 wheel、npm tarball 或服务/CLI 源文件的 SHA-256。
        detail: 附加核验信息（例如 Node 解析到的入口、服务回环地址）。
    """

    kind: str
    loaded_path: str
    marker: str
    artifact_sha256: str
    detail: str = ""

    def to_dict(self) -> dict[str, str]:
        """序列化为 JSON 字典。

        Returns:
            dict[str, str]: 消费证明字段字典。
        """
        return {
            "kind": self.kind,
            "loaded_path": self.loaded_path,
            "marker": self.marker,
            "artifact_sha256": self.artifact_sha256,
            "detail": self.detail,
        }

    @classmethod
    def from_dict(cls, payload: dict[str, Any]) -> ConsumerProof:
        """从 JSON 字典恢复消费证明。

        Args:
            payload: 落盘的消费证明字段字典。

        Returns:
            ConsumerProof: 恢复后的不可变消费证明。
        """
        return cls(
            kind=str(payload["kind"]),
            loaded_path=str(payload["loaded_path"]),
            marker=str(payload["marker"]),
            artifact_sha256=str(payload["artifact_sha256"]),
            detail=str(payload.get("detail", "")),
        )


@dataclass(frozen=True)
class CandidateServiceHandle:
    """受管回环服务进程的身份凭证与监听地址。

    Attributes:
        pid: 服务主进程 PID。
        process_group: 独立进程组 ID。
        process_started_at: 进程创建时刻（防 PID 复用误杀）。
        argv: 启动时的精确参数列表。
        url: 已核实的回环服务根 URL。
        port: 动态分配的回环端口。
        log_path: 服务日志文件绝对路径。
    """

    pid: int
    process_group: int
    process_started_at: float
    argv: tuple[str, ...]
    url: str
    port: int
    log_path: str

    def to_dict(self) -> dict[str, Any]:
        """序列化为 JSON 字典。

        Returns:
            dict[str, Any]: 进程身份凭证字段。
        """
        return {
            "pid": self.pid,
            "process_group": self.process_group,
            "process_started_at": self.process_started_at,
            "argv": list(self.argv),
            "url": self.url,
            "port": self.port,
            "log_path": self.log_path,
        }

    @classmethod
    def from_dict(cls, payload: dict[str, Any]) -> CandidateServiceHandle:
        """从 JSON 字典恢复进程身份凭证。

        Args:
            payload: 落盘的进程凭证字典。

        Returns:
            CandidateServiceHandle: 恢复后的进程凭证。
        """
        return cls(
            pid=int(payload["pid"]),
            process_group=int(payload["process_group"]),
            process_started_at=float(payload["process_started_at"]),
            argv=tuple(str(part) for part in payload.get("argv", ())),
            url=str(payload["url"]),
            port=int(payload["port"]),
            log_path=str(payload["log_path"]),
        )


@dataclass(frozen=True)
class CandidateLease:
    """绑定到任务尝试、下游分支与候选提交的本地租约。

    Attributes:
        lease_id: 本次绑定生成的随机租约 ID。
        issue_url: 下游 Issue 完整 URL。
        issue_number: 下游 Issue 编号。
        branch: 下游任务分支。
        worktree_path: 下游工作树绝对路径。
        source_node_id: 上游授权仓库节点 ID。
        source_slug: 上游授权仓库 slug。
        pr_number: 候选 PR 编号。
        base_branch: 候选目标分支。
        head_sha: 绑定的候选不可变提交号。
        config_version: 绑定的环境配置版本。
        state: 租约状态（``active`` / ``invalidated`` / ``cancelled`` /
            ``merged_final`` / ``cleanup_blocked``）。
        generation: 每次重建递增的代数，防止旧写者覆盖新绑定。
        created_at: ISO 创建时间。
        run_dir: 本次租约独占的候选运行目录（仅允许位于状态根目录下）。
        service: 本次启动的回环服务进程凭证；未启用服务时为空。
    """

    lease_id: str
    issue_url: str
    issue_number: int
    branch: str
    worktree_path: str
    source_node_id: str
    source_slug: str
    pr_number: int
    base_branch: str
    head_sha: str
    config_version: str
    state: str
    generation: int
    created_at: str
    merge_sha: str = ""
    run_dir: str = ""
    service: CandidateServiceHandle | None = None

    def matches_task(self, issue_url: str, branch: str, worktree_path: str) -> bool:
        """核对租约归属的任务、分支与工作树身份是否完全一致。

        Args:
            issue_url: 当前下游 Issue URL。
            branch: 当前下游分支。
            worktree_path: 当前工作树解析后的绝对路径。

        Returns:
            bool: 三项归属字段全部一致时返回 True。
        """
        return (
            self.issue_url == issue_url
            and self.branch == branch
            and self.worktree_path == worktree_path
        )

    def matches_candidate(
        self,
        head_sha: str,
        config_version: str,
        *,
        source_node_id: str | None = None,
        source_slug: str | None = None,
        pr_number: int | None = None,
        base_branch: str | None = None,
    ) -> bool:
        """核对租约绑定的候选提交与环境配置版本。

        Args:
            head_sha: 当前核实到的远端候选提交。
            config_version: 当前本机可信环境配置版本。

        Returns:
            bool: 提交与配置版本都未漂移时返回 True。
        """
        return (
            self.head_sha == head_sha
            and self.config_version == config_version
            and (source_node_id is None or self.source_node_id == source_node_id)
            and (source_slug is None or self.source_slug.casefold() == source_slug.casefold())
            and (pr_number is None or self.pr_number == pr_number)
            and (base_branch is None or self.base_branch == base_branch)
        )

    def to_dict(self) -> dict[str, Any]:
        """序列化为 JSON 字典。

        Returns:
            dict[str, Any]: 租约字段字典。
        """
        return {
            "lease_id": self.lease_id,
            "issue_url": self.issue_url,
            "issue_number": self.issue_number,
            "branch": self.branch,
            "worktree_path": self.worktree_path,
            "source_node_id": self.source_node_id,
            "source_slug": self.source_slug,
            "pr_number": self.pr_number,
            "base_branch": self.base_branch,
            "head_sha": self.head_sha,
            "config_version": self.config_version,
            "state": self.state,
            "generation": self.generation,
            "created_at": self.created_at,
            "merge_sha": self.merge_sha,
            "run_dir": self.run_dir,
            "service": self.service.to_dict() if self.service is not None else None,
        }

    @classmethod
    def from_dict(cls, payload: dict[str, Any]) -> CandidateLease:
        """从 JSON 字典恢复租约。

        Args:
            payload: 落盘的租约字典。

        Returns:
            CandidateLease: 恢复后的租约。
        """
        raw_service = payload.get("service")
        return cls(
            lease_id=str(payload["lease_id"]),
            issue_url=str(payload["issue_url"]),
            issue_number=int(payload["issue_number"]),
            branch=str(payload["branch"]),
            worktree_path=str(payload["worktree_path"]),
            source_node_id=str(payload["source_node_id"]),
            source_slug=str(payload["source_slug"]),
            pr_number=int(payload["pr_number"]),
            base_branch=str(payload["base_branch"]),
            head_sha=str(payload["head_sha"]),
            config_version=str(payload["config_version"]),
            state=str(payload["state"]),
            generation=int(payload["generation"]),
            created_at=str(payload["created_at"]),
            merge_sha=str(payload.get("merge_sha", "")),
            run_dir=str(payload.get("run_dir", "")),
            service=(
                CandidateServiceHandle.from_dict(raw_service)
                if isinstance(raw_service, dict)
                else None
            ),
        )


@dataclass(frozen=True)
class CandidateReport:
    """一次候选准备或正式来源复验的结构化报告。

    Attributes:
        mode: ``candidate`` 表示候选试用，``final`` 表示正式来源复验。
        status: ``ready`` / ``frozen`` / ``invalidated`` / ``cancelled`` /
            ``final_verified`` / ``final_failed``。
        lease_id: 关联租约 ID。
        generation: 关联租约代数。
        head_sha: 候选提交号（正式模式下记录解析时的候选 head 或合入提交）。
        merge_sha: 正式合入提交号。
        base_branch: 上游目标分支。
        config_version: 环境配置版本。
        base_head_sha: 复验时上游目标分支远端最新提交。
        verified_head_sha: 通过验证时的下游 HEAD 提交。
        verified_tree_sha: 通过验证时的下游 Git tree 摘要。
        created_at: ISO 创建时间。
        consumer_proofs: 各消费者实际读取到的证明元组。
        child_env: 仅对子进程注入的环境变量键值对。
        run_dir: 本报告对应的独占运行目录。
        invalidated_reason: 旧报告失效原因码（冻结/失效时非空）。
        elapsed_ms: 准备与消费证明耗时（毫秒）。
        external_requests: 非回环外部请求计数（离线构建应为 0）。
        checks_passed: 业务/仓库验证命令是否已在对应环境中通过。
    """

    mode: str
    status: str
    lease_id: str
    generation: int
    head_sha: str
    merge_sha: str
    base_branch: str
    config_version: str
    base_head_sha: str
    verified_head_sha: str
    verified_tree_sha: str
    created_at: str
    consumer_proofs: tuple[ConsumerProof, ...] = field(default_factory=tuple)
    child_env: tuple[tuple[str, str], ...] = field(default_factory=tuple)
    run_dir: str = ""
    invalidated_reason: str = ""
    elapsed_ms: int = 0
    external_requests: int = 0
    checks_passed: bool = False

    def child_environment(self) -> dict[str, str]:
        """返回子进程环境覆盖字典副本。

        Returns:
            dict[str, str]: 可传给进程端口 ``env_overrides`` 的变量字典。
        """
        return dict(self.child_env)

    def to_dict(self) -> dict[str, Any]:
        """序列化为 JSON 字典。

        Returns:
            dict[str, Any]: 报告字段字典。
        """
        return {
            "mode": self.mode,
            "status": self.status,
            "lease_id": self.lease_id,
            "generation": self.generation,
            "head_sha": self.head_sha,
            "merge_sha": self.merge_sha,
            "base_branch": self.base_branch,
            "config_version": self.config_version,
            "base_head_sha": self.base_head_sha,
            "verified_head_sha": self.verified_head_sha,
            "verified_tree_sha": self.verified_tree_sha,
            "created_at": self.created_at,
            "consumer_proofs": [proof.to_dict() for proof in self.consumer_proofs],
            "child_env": dict(self.child_env),
            "run_dir": self.run_dir,
            "invalidated_reason": self.invalidated_reason,
            "elapsed_ms": self.elapsed_ms,
            "external_requests": self.external_requests,
            "checks_passed": self.checks_passed,
        }

    @classmethod
    def from_dict(cls, payload: dict[str, Any]) -> CandidateReport:
        """从 JSON 字典恢复报告。

        Args:
            payload: 落盘的报告字典。

        Returns:
            CandidateReport: 恢复后的报告。
        """
        return cls(
            mode=str(payload["mode"]),
            status=str(payload["status"]),
            lease_id=str(payload["lease_id"]),
            generation=int(payload["generation"]),
            head_sha=str(payload["head_sha"]),
            merge_sha=str(payload.get("merge_sha", "")),
            base_branch=str(payload["base_branch"]),
            config_version=str(payload["config_version"]),
            base_head_sha=str(payload.get("base_head_sha", "")),
            verified_head_sha=str(payload.get("verified_head_sha", "")),
            verified_tree_sha=str(payload.get("verified_tree_sha", "")),
            created_at=str(payload["created_at"]),
            consumer_proofs=tuple(
                ConsumerProof.from_dict(entry)
                for entry in payload.get("consumer_proofs", ())
                if isinstance(entry, dict)
            ),
            child_env=tuple(
                (str(key), str(value))
                for key, value in dict(payload.get("child_env") or {}).items()
            ),
            run_dir=str(payload.get("run_dir", "")),
            invalidated_reason=str(payload.get("invalidated_reason", "")),
            elapsed_ms=int(payload.get("elapsed_ms", 0)),
            external_requests=int(payload.get("external_requests", 0)),
            checks_passed=bool(payload.get("checks_passed", False)),
        )


__all__ = [
    "CandidateLease",
    "CandidateReport",
    "CandidateServiceHandle",
    "ConsumerProof",
    "UpstreamCandidate",
    "is_immutable_commit_sha",
]
