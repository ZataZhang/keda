"""同一交付链的只读诊断策略与进展证据。"""

from __future__ import annotations

import json
import subprocess
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from backend.core.shared.models.commit_recovery import DiagnosisPolicy
from backend.core.shared.models.workflow import WorkflowDefinition
from backend.core.shared.security.visible_text import redact_sensitive_values
from backend.core.use_cases.agent_runner_check_result import CheckFailureSnapshot
from backend.core.use_cases.agent_runner_claim_lease import ClaimLeaseLost
from backend.core.use_cases.prd_findings import ReviewHistory

if TYPE_CHECKING:
    from backend.core.use_cases.agent_execution_request import AgentExecutionRequest


@dataclass
class DiagnosisChain:
    """每次持有工作树的交付独享，跨候选复用相同定义与计数。"""

    definition: WorkflowDefinition | None = None
    policy: DiagnosisPolicy | None = None
    reviews: ReviewHistory = field(default_factory=ReviewHistory)
    used: int = 0
    stalled: int = 0
    previous: tuple[str, str] | None = None
    changed: bool | None = None
    verification: CheckFailureSnapshot | None = None
    verification_streak: int = 0
    failed_cases: frozenset[str] | None = None
    previous_cases: frozenset[str] | None = None
    fewer_failures: bool = False
    visited: set[tuple[str, str]] = field(default_factory=set)

    def observe_verification(
        self, snapshot: CheckFailureSnapshot | None, failed_cases: frozenset[str] | None = None
    ) -> None:
        """交付图重新进入时沿用连续失败记录，成功、未知和不同输入切断连续性。"""
        if snapshot and snapshot == self.verification:
            self.verification_streak += 1
        else:
            self.verification_streak = int(snapshot is not None)
        self.verification = snapshot
        self.failed_cases = failed_cases if snapshot else None

    def observe(self, request: AgentExecutionRequest, phase: str) -> None:
        """仅比较本地提交、工作树内容和失败阶段，日志改写不能伪造进度。"""
        from backend.core.use_cases.agent_runner_commit import worktree_change_fingerprint

        if phase != "verification":
            self.observe_verification(None)
        try:
            tree = worktree_change_fingerprint(request.worktree_path, request.process_runner)
            current = (tree, phase) if tree else None
        except (ClaimLeaseLost, InterruptedError):
            raise
        except (OSError, RuntimeError, subprocess.SubprocessError):
            current = None
        # 循环切回先前阶段不产生新进展。相同命令下已确认消除的用例可独立计入。
        self.fewer_failures = bool(
            current
            and self.failed_cases
            and self.previous_cases
            and self.failed_cases < self.previous_cases
        )
        self.previous_cases = self.failed_cases
        self.changed = (
            (current not in self.visited or self.fewer_failures)
            if current and self.previous
            else None
        )
        if current:
            self.visited.add(current)
        self.previous = current

    def context(self, request: AgentExecutionRequest) -> str:
        """只读取得同一分支的 PR 与检查事实，缺失时保留未知。"""
        facts: dict[str, object] = {
            "round": self.used,
            "worktree_or_stage_changed": self.changed,
            "stalled": self.stalled,
            "fewer_failures": self.fewer_failures,
            "verification_streak": self.verification_streak,
            "pr": None,
        }
        if self.policy:
            facts["remaining_rounds"] = self.policy.max_rounds - self.used
            facts["allow_switch"] = self.policy.allow_switch
        for key, command in (
            ("recent_commits", ["git", "log", "-3", "--format=%h %s"]),
            ("local_diff", ["git", "diff", "--no-ext-diff", "--shortstat", "HEAD", "--"]),
        ):
            try:
                result = request.process_runner.run(command, cwd=request.worktree_path, check=False)
                if result.return_code == 0:
                    facts[key] = redact_sensitive_values(result.stdout.strip())[:640]
            except (ClaimLeaseLost, InterruptedError):
                raise
            except (OSError, RuntimeError, subprocess.SubprocessError):
                facts[key] = None
        try:
            pr = request.github_client.get_pull_request_context(request.expected_branch)
            if pr and pr.branch == request.expected_branch:
                facts["pr"] = {
                    "head": pr.head_sha,
                    "base": pr.base_sha,
                    "mergeable": pr.mergeable,
                    "checks": pr.checks_state,
                    "summary": list(pr.checks_summary[:4]),
                    "annotations": pr.check_evidence,
                }
        except (ClaimLeaseLost, InterruptedError):
            raise
        except (OSError, RuntimeError, subprocess.SubprocessError):
            pass
        return redact_sensitive_values(json.dumps(facts, ensure_ascii=False))[:3500]
