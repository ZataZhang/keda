"""Agent Runner 的交付、恢复与依赖数据模型。"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime
from enum import Enum
from pathlib import Path

from dataclasses import field
from typing import TYPE_CHECKING  # noqa: F401

from backend.core.shared.interfaces.agent_output_protocol import PLAIN_PROTOCOL_ID  # noqa: F401
from backend.core.shared.models import product_identity  # noqa: F401
from backend.core.shared.models.agent_runner_execution import (  # noqa: F401
    DEFAULT_VALIDATION_EVIDENCE_DIR,
    evidence_dir_uses_task_subdirs,
    AgentCommitResult,
    TokenUsage,
    CommandResult,
    E2EVerificationArtifact,
    BrowserE2EVerificationCommand,
    VerificationCommand,
    describe_verification_command,
    FailureType,
    DeliveryGateFailureKind,
    DeliveryGateError,
    PhaseDuration,
    AttemptResult,
)
from backend.core.shared.models.agent_runner_config import (  # noqa: F401
    AgentModelPreset,
    AgentSessionConfig,
    AgentSpec,
    BUILTIN_AGENT_SPECS,
    DeliberationConfig,
    InteractiveDecisionConfig,
    LifecycleAgentsConfig,
    LifecyclePresetsConfig,
    ReplConfig,
    StallSupervisorConfig,
    IssueSummary,
    PullRequestSummary,
    IssueWithPulls,
    LabelConfig,
    GitConfig,
    WorktreeConfig,
    AgentFallbackCandidate,
    RunnerConfig,
    MemoryConfig,
    SafetyConfig,
    AutopilotConfig,
    BacklogConfig,
    PromptConfig,
    ValidationConfig,
    ReviewFinding,
    PrePrReviewConfig,
    FindingDetail,
    PostPrSupervisorConfig,
    PullRequestContext,
    ReviewEventMarker,
    SupervisorActionResult,
    GeneratedContentTargetConfig,
    GeneratedContentConfig,
    GeneratedIssueContent,
    GeneratedPrContent,
    RepositoryIdentity,
    DaemonConfig,
    AppConfig,
)
from backend.core.shared.models.machine_identity import MachineIdentity  # noqa: F401
from backend.core.shared.models.readiness import Readiness


@dataclass(frozen=True)
class RepositoryRunContext:
    """Resolved target repository with merged configuration."""

    repo_id: str
    display_name: str
    repo_path: Path
    config: AppConfig
    #: Issue 日志根目录；``None`` 时取 ``repo_path / "logs"``。``--repo`` 指向
    #: 已注册仓库的其他 checkout（如 git worktree）时锚定到登记路径，
    #: 让 Console 与 ``kc logs --issue`` 能读到。
    log_base: Path | None = None


@dataclass(frozen=True)
class IssueCommentRecord:
    """GitHub Issue 评论的可信读取投影。"""

    comment_id: int
    body: str
    updated_at: datetime
    author: str


class PublishFailureCategory(Enum):
    """Categorized publish failure reason for recovery context."""

    PUSH = "push"
    PR_LOOKUP = "pr_lookup"
    PR_CREATE = "pr_create"
    LABEL_UPDATE = "label_update"
    COMMENT_UPDATE = "comment_update"
    UNKNOWN = "unknown"


@dataclass(frozen=True)
class PublishRecoveryRequest:
    """Request for publish recovery."""

    issue_number: int
    expected_branch: str | None = None
    supervision_run_id: str | None = None
    expected_plan_id: str | None = None


@dataclass(frozen=True)
class PublishRecoveryResult:
    """Result of successful publish recovery."""

    issue_number: int
    branch: str
    head_sha: str
    pr_url: str
    pr_reused: bool
    supervisor_action: str = ""
    detail: str = ""


# ---------------------------------------------------------------------------
# Dependency gate models
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class DeliveryDependencyDeclaration:
    """Structured dependency declaration parsed from a PRD.

    Attributes:
        depends_on_issues: Specific Issue numbers that must be closed.
        depends_on_prds: PRD paths or filenames to resolve at Issue creation time.
        gate_type: One of ``"hard"``, ``"soft"``, ``"none"``.
        sequence: One of ``"via-main"`` (default) or ``"stack"``.
        notes: Free-form operator notes.
        references: GitHub Issue URLs with per-edge release conditions.
        has_unsupported_references: Whether a declared GitHub Issue reference
            could not be safely parsed.
    """

    depends_on_issues: tuple[int, ...] = ()
    depends_on_prds: tuple[str, ...] = ()
    gate_type: str = "none"
    sequence: str = "via-main"
    notes: str = ""
    references: tuple[DependencyReference, ...] = ()
    has_unsupported_references: bool = False


@dataclass(frozen=True)
class DependencyReference:
    """A repository-qualified Issue dependency and its release condition.

    Attributes:
        host: Canonical GitHub host; marker parsing stores it in lowercase.
        owner: Repository owner as written in the canonical URL.
        repository: Repository name as written in the canonical URL.
        issue_number: Positive Issue number.
        condition: 合入或验收要求。
        readiness: 额外的发布、部署和命名检查。
    """

    host: str
    owner: str
    repository: str
    issue_number: int
    condition: str = "merged"
    readiness: Readiness = field(default_factory=Readiness)

    @property
    def issue_key(self) -> tuple[str, str, str, int]:
        """返回忽略仓库路径大小写的 Issue 引用键，不包含放行条件。"""
        return (
            self.host.casefold(),
            self.owner.casefold(),
            self.repository.casefold(),
            self.issue_number,
        )

    def __post_init__(self) -> None:
        """校验跨仓依赖引用的基本值域。"""
        if not self.host or not self.owner or not self.repository:
            raise ValueError("Dependency reference host, owner and repository are required.")
        if self.issue_number < 1:
            raise ValueError("Dependency reference Issue number must be positive.")
        if self.condition not in {"merged", "accepted"}:
            raise ValueError("Dependency reference condition must be merged or accepted.")
        if Readiness.parse(self.readiness.tokens()) != self.readiness:
            raise ValueError("Invalid readiness requirements.")


@dataclass(frozen=True, kw_only=True)
class UpstreamDelivery:
    """由授权读取端核实的关联 PR 和当前有效的人审记录。

    target_branch 来自本地绑定，merged_into 和 merge_sha 来自关联 PR。
    只有有权验收者对该任务仍有效的确认才能提供 accepted_sha。
    """

    reference: DependencyReference
    target_branch: str
    merged_into: str
    merge_sha: str
    accepted_sha: str | None = None
    waiting_reason: str = ""
    # 上游的完整直接依赖，含已按来源仓库限定的本地编号。未知与确认无依赖必须区分。
    dependencies: tuple[DependencyReference, ...] | None = None
    released_tag: str | None = None
    released_sha: str | None = None
    mapped_build: str | None = None
    verified_readiness: Readiness | None = None

    def satisfies(self, reference: DependencyReference) -> bool:
        """按下游声明的条件检查任务身份、主线和已验收的合入版本。"""
        return (
            isinstance(self.reference, DependencyReference)
            and self.reference.issue_key == reference.issue_key
            and isinstance(self.target_branch, str)
            and bool(self.target_branch.strip())
            and self.merged_into == self.target_branch
            and isinstance(self.merge_sha, str)
            and re.fullmatch(r"[0-9a-f]{40}", self.merge_sha) is not None
            and self.merge_sha != "0" * 40
            and (
                reference.condition == "merged"
                or (reference.condition == "accepted" and self.accepted_sha == self.merge_sha)
            )
            and (
                not reference.readiness.tag
                or (
                    self.released_tag == reference.readiness.tag
                    and self.released_sha is not None
                    and self.released_sha in (self.merge_sha, self.mapped_build)
                )
            )
            and (
                not (reference.readiness.environment or reference.readiness.checks)
                or self.verified_readiness == reference.readiness
            )
        )


@dataclass(frozen=True)
class DependencyDeclaration:
    """Materialised dependency declaration from an Issue body.

    Attributes:
        issue_numbers: Upstream Issue numbers this Issue depends on.
        sequence: Sequencing strategy carried from the PRD's ``Sequence`` field;
            ``"via-main"`` waits for the upstream Issue to close, ``"stack"``
            waits for the upstream branch to be ready and forks from it.
        has_unsupported_references: Marker 含当前执行器无法安全解释的依赖引用时为 True。
        references: 带仓库身份与逐边放行条件的依赖；当前仓库旧编号仍放在
            ``issue_numbers`` 中，跨仓读取尚不可用时由评估器失败关闭。
    """

    issue_numbers: tuple[int, ...] = ()
    sequence: str = "via-main"
    has_unsupported_references: bool = False
    references: tuple[DependencyReference, ...] = ()


@dataclass(frozen=True)
class DependencyBlocker:
    """A single unsatisfied dependency."""

    blocker_type: str
    target: str
    current_state: str


@dataclass(frozen=True)
class DependencyVerdict:
    """Result of evaluating an Issue's dependencies."""

    satisfied: bool
    blockers: tuple[DependencyBlocker, ...] = ()
    has_failed_or_blocked_upstream: bool = False
