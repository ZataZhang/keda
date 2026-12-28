"""崩溃对账引擎（Phase -1）的三出口判定、留痕与幂等单元测试。

覆盖 :mod:`backend.core.use_cases.agent_runner_reconcile` 的整条"取证 → 判定 →
执行"链路，以及 :mod:`backend.core.use_cases.agent_runner_failure` 里的纯判定
阶梯与对账 comment 渲染。daemon 侧的开关接线见
``tests/test_agent_runner_daemon_ttl.py``。
"""

from __future__ import annotations

import os
import socket
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from backend.core.shared.models.agent_runner import AppConfig, IssueSummary
from backend.core.use_cases.agent_runner_stale_attempt import (
    StaleAttemptDecision,
    StaleAttemptDisposition,
    StaleAttemptEvidence,
    StaleAttemptReport,
    decide_stale_attempt_disposition,
    format_reconcile_marker,
    format_stale_attempt_comment,
    parse_reconcile_marker,
)
from backend.core.use_cases.agent_runner_reclaim import (
    ClaimMarkerDetail,
    format_claim_marker,
)
from backend.core.use_cases.agent_runner_claim_lease import with_claim_lease
from backend.core.use_cases.agent_runner_reconcile import reconcile_stale_attempts
from backend.core.use_cases.agent_runner_session_store import (
    AgentSessionScope,
    save_agent_session_record,
)
from tests.conftest import FakeGitHubClient, FakeProcessRunner
from tests.support.agent_runner import worktree_site, worktree_site_response

#: 一个不会存在的 PID，用于稳定复现"认领进程已死"。
DEAD_PID = 2_147_483_646

#: 两小时前的 claim：不设 TTL 时靠 PID 死亡判 stale，设 TTL 时也能命中超龄分支。
OLD_CLAIM_START = datetime.now(timezone.utc) - timedelta(hours=2)


def _seed_running_claim(
    github: FakeGitHubClient,
    config: AppConfig,
    *,
    pid: int = DEAD_PID,
    started_at: datetime | None = OLD_CLAIM_START,
    agent: str | None = None,
    host: str | None = None,
    session_marker: str = "",
) -> None:
    """把 Issue #7 造成 ``agent/running`` + 一条指定归属的 claim marker。"""
    github.edit_issue_labels(7, add=[config.labels.running])
    github.comment_issue(
        7,
        "## Agent Runner Claimed\n"
        + format_claim_marker(
            host if host is not None else socket.gethostname(),
            pid,
            started_at=started_at,
            agent=agent,
        )
        + session_marker,
    )
    github.set_list_issues_by_label_result([github.get_issue(7)])


def _run_reconcile(
    tmp_path: Path,
    github: FakeGitHubClient,
    config: AppConfig,
    **overrides: object,
) -> list:
    """对 Issue #7 跑一轮对账（worktree 现场默认可解析、PID 探针走真实系统）。"""
    call_kwargs: dict[str, object] = {
        "repo_path": tmp_path,
        "config": config,
        "github_client": github,
    }
    # 只在调用方不指定 process_runner 时才造默发现场：造现场会写 ``.git`` 指针，
    # 无条件构造会把测试刚删掉的指针复活。
    if "process_runner" not in overrides:
        call_kwargs["process_runner"] = FakeProcessRunner(worktree_site_response(tmp_path, 7))
    call_kwargs.update(overrides)
    return reconcile_stale_attempts(**call_kwargs)  # type: ignore[arg-type]


def _reconcile_comments(github: FakeGitHubClient) -> list[str]:
    """取出所有对账留痕 comment。"""
    return [
        comment_body
        for comment_body in github.list_issue_comments(7)
        if "## Stale Attempt Reconciled" in comment_body
    ]


def _seed_remote_leased_claim(
    github: FakeGitHubClient,
    config: AppConfig,
    *,
    lease_updated_at: datetime,
    ttl_seconds: int = 600,
    machine_id: str = "remote-machine",
    host: str = "shared-host",
) -> None:
    """在 Issue #7 写入远端认领，并注入 GitHub 服务端评论更新时间。"""
    github.set_issue_labels(7, (config.labels.running,))
    claim_body = "## Agent Runner Claimed\n" + format_claim_marker(
        host, 987654, started_at=lease_updated_at, agent="claude"
    )
    leased_body = with_claim_lease(
        claim_body,
        machine_id=machine_id,
        ttl_seconds=ttl_seconds,
        renewed_at=lease_updated_at,
    )
    github.comment_issue(7, leased_body)
    github._issue_comment_updated_at[1] = lease_updated_at
    github.set_list_issues_by_label_result([github.get_issue(7)])


class _PeerReconcileClient(FakeGitHubClient):
    """把对端 daemon 的对账评论延迟到本轮取证之后才露出来。"""

    def __init__(self, peer_comment: str) -> None:
        super().__init__()
        self._peer_comment = peer_comment
        self._evidence_reads = 0

    def list_issue_comments(self, issue_number: int, *, require_success: bool = False) -> list[str]:
        """首次读取（取证快照）干净，之后的读取已含对端那条评论。"""
        comments = super().list_issue_comments(issue_number)
        if self._evidence_reads:
            return [*comments, self._peer_comment]
        self._evidence_reads += 1
        return comments


class TestDecideStaleAttemptDisposition:
    """三出口判定阶梯（纯函数，无 I/O）。"""

    def test_unresolvable_worktree_fails(self) -> None:
        """现场不可解析优先判失败：没有可续跑 / 可重跑的载体。"""
        decision = decide_stale_attempt_disposition(
            StaleAttemptEvidence(worktree_resolvable=False, worktree_detail="path missing")
        )
        assert decision.disposition is StaleAttemptDisposition.FAIL
        assert "path missing" in decision.basis[0]

    def test_exhausted_budget_fails(self) -> None:
        """对账次数已达 ``max_recovery_attempts`` → 判失败（FR-6 复用既有预算）。"""
        decision = decide_stale_attempt_disposition(
            StaleAttemptEvidence(
                worktree_resolvable=True,
                claim_agent="claude",
                resume_capable=True,
                session_id="sess-1",
                stale_attempt_count=5,
                max_recovery_attempts=5,
            )
        )
        assert decision.disposition is StaleAttemptDisposition.FAIL
        assert "budget is exhausted" in decision.reason

    def test_recorded_session_resumes(self) -> None:
        """agent 声明续传 + 有会话记录 → 续传恢复。"""
        decision = decide_stale_attempt_disposition(
            StaleAttemptEvidence(
                worktree_resolvable=True,
                claim_agent="claude",
                resume_capable=True,
                session_id="sess-1",
                max_recovery_attempts=5,
            )
        )
        assert decision.disposition is StaleAttemptDisposition.RESUME

    def test_missing_session_reenqueues(self) -> None:
        """现场完整但没有会话记录 → 重新入队，全新会话（FR-4 降级）。"""
        decision = decide_stale_attempt_disposition(
            StaleAttemptEvidence(
                worktree_resolvable=True,
                claim_agent="claude",
                resume_capable=True,
                max_recovery_attempts=5,
            )
        )
        assert decision.disposition is StaleAttemptDisposition.REENQUEUE
        assert "no session record" in decision.reason

    def test_agent_without_capability_reenqueues(self) -> None:
        """agent 没声明续传能力时，即便留有会话 id 也不续（不硬编码特定 CLI）。"""
        decision = decide_stale_attempt_disposition(
            StaleAttemptEvidence(
                worktree_resolvable=True,
                claim_agent="codex",
                resume_capable=False,
                session_id="sess-1",
                max_recovery_attempts=5,
            )
        )
        assert decision.disposition is StaleAttemptDisposition.REENQUEUE
        assert "does not declare session resume" in decision.reason

    def test_unknown_agent_reenqueues(self) -> None:
        """老 marker 不带 agent → 无法确认能力，降级为重新入队。"""
        decision = decide_stale_attempt_disposition(
            StaleAttemptEvidence(worktree_resolvable=True, max_recovery_attempts=5)
        )
        assert decision.disposition is StaleAttemptDisposition.REENQUEUE
        assert "unknown claiming agent" in decision.reason


class TestStaleAttemptCommentRendering:
    """对账 comment 的四要素留痕与去重标记往返。"""

    def _report(self, disposition: StaleAttemptDisposition) -> StaleAttemptReport:
        """构造一份最小渲染输入（claim 归属与时间已知）。"""
        return StaleAttemptReport(
            issue_number=7,
            claim=ClaimMarkerDetail(
                host="host-a",
                pid=1234,
                started_at=datetime(2026, 10, 1, 8, 30, 0, tzinfo=timezone.utc),
                agent="claude",
            ),
            decision=StaleAttemptDecision(
                disposition,
                "reason under test",
                ("worktree: resolvable", "session record: present"),
            ),
            dedupe_hash="abcdef0123456789",
            stale_attempt_seq=1,
            stale_reason="dead_pid",
        )

    @pytest.mark.parametrize(
        "disposition",
        [
            StaleAttemptDisposition.RESUME,
            StaleAttemptDisposition.REENQUEUE,
            StaleAttemptDisposition.FAIL,
        ],
    )
    def test_comment_carries_four_elements(self, disposition: StaleAttemptDisposition) -> None:
        """每个出口都留下中断时间 / 原因分类 / 处置结论 / 依据四要素。"""
        comment = format_stale_attempt_comment(self._report(disposition))
        assert "| Interrupted at (UTC) | 2026-10-01 08:30:00 |" in comment
        assert "| Classification | stale_attempt |" in comment
        assert "| Staleness detected by | dead_pid |" in comment
        assert f"| Disposition | {disposition.value} |" in comment
        assert "### Basis" in comment
        assert "- session record: present" in comment

    def test_missing_claim_timestamp_is_visible(self) -> None:
        """老 marker 没有时间戳时不能渲染成空白，必须显式标注缺失。"""
        report = self._report(StaleAttemptDisposition.REENQUEUE)
        comment = format_stale_attempt_comment(
            StaleAttemptReport(
                issue_number=report.issue_number,
                claim=ClaimMarkerDetail(host="host-a", pid=1, started_at=None, agent=None),
                decision=report.decision,
                dedupe_hash=report.dedupe_hash,
                stale_attempt_seq=report.stale_attempt_seq,
                stale_reason=report.stale_reason,
            )
        )
        assert "| Interrupted at (UTC) | - |" in comment

    def test_reconcile_marker_round_trip(self) -> None:
        """隐藏标记写进去能读回来，供重放去重与预算计数使用。"""
        marker = format_reconcile_marker("abcdef0123456789", 3)
        assert parse_reconcile_marker(marker) == ("abcdef0123456789", 3)
        assert parse_reconcile_marker("no marker here") is None


class TestReconcileEngine:
    """引擎侧的证据护栏、处置落账与幂等。"""

    def test_dead_pid_reenqueues_with_one_comment(self, tmp_path: Path) -> None:
        """PID 已死 + 现场可解析 + 无会话记录 → 回 ready 并留一条对账 comment。"""
        config = AppConfig()
        github = FakeGitHubClient()
        _seed_running_claim(github, config)

        outcomes = _run_reconcile(tmp_path, github, config)

        assert [outcome.disposition for outcome in outcomes] == [StaleAttemptDisposition.REENQUEUE]
        assert outcomes[0].applied is True
        assert config.labels.ready in github.get_issue(7).labels
        assert len(_reconcile_comments(github)) == 1
        assert "dead_pid" in _reconcile_comments(github)[0]

    @pytest.mark.parametrize(
        ("unverified", "throttled"), [(True, False), (False, False), (True, True)]
    )
    def test_live_pid_self_fence_waits_for_full_lease_then_runs_once(
        self, tmp_path: Path, unverified: bool, throttled: bool
    ) -> None:
        """守护进程仍在时，只在自停认领的完整租期过后处置一次。"""
        import os

        from backend.core.shared.models.agent_runner import DaemonConfig, RepositoryRunContext
        from backend.core.shared.models.machine_identity import MachineIdentity
        from backend.core.use_cases.agent_runner_claim_arbitration import ClaimBid
        from backend.core.use_cases.coordination_heartbeat import CoordinationHeartbeat

        config = AppConfig(daemon=DaemonConfig(presence_enabled=False, lease_ttl_seconds=120))
        github = FakeGitHubClient()
        github.repo_path = tmp_path
        renewed_at = datetime.now(timezone.utc) - timedelta(seconds=30)
        github.set_issue_labels(7, (config.labels.running,))
        claim_body = with_claim_lease(
            "## Agent Runner Claimed\n"
            + format_claim_marker(
                socket.gethostname(),
                os.getpid(),
                started_at=datetime.now(timezone.utc),
                agent="claude",
            ),
            machine_id="machine-fence",
            ttl_seconds=120,
            renewed_at=renewed_at,
        )
        github.comment_issue(7, claim_body)
        github._issue_comment_updated_at[1] = renewed_at
        github.set_list_issues_by_label_result([github.get_issue(7)])
        heartbeat = CoordinationHeartbeat(
            contexts=[RepositoryRunContext("repo", "Repository", tmp_path, config)],
            machine_identity=MachineIdentity("machine-fence", datetime.now(timezone.utc)),
            version="1.2.3",
            role="daemon",
            github_client_factory=lambda _repo_path: github,
            lease_client_factory=lambda _repo_path: github,
        )
        heartbeat.start()
        try:
            heartbeat.register_claim(
                github_client=github,
                issue_number=7,
                bid=ClaimBid(1, socket.gethostname(), os.getpid(), renewed_at, "claude"),
                body=claim_body,
                ttl_seconds=120,
                config=config,
            )
            if not unverified:
                tracked = heartbeat._claims[("repo", 7)]
                heartbeat._mark_claim_lost(tracked, 60.0)
            heartbeat.release_claim(
                github_client=github, issue_number=7, unverified=unverified, throttled=throttled
            )
            waiting = _run_reconcile(
                tmp_path,
                github,
                config,
                ttl_seconds=18_000,
                machine_id="machine-fence",
                repo_id="repo",
                now=datetime.now(timezone.utc),
            )
            assert waiting == []
            github._issue_comment_updated_at[1] = datetime.now(timezone.utc) - timedelta(
                seconds=121
            )
            resumed = _run_reconcile(
                tmp_path,
                github,
                config,
                ttl_seconds=18_000,
                machine_id="machine-fence",
                repo_id="repo",
                now=datetime.now(timezone.utc),
            )
            assert [item.disposition for item in resumed] == [StaleAttemptDisposition.REENQUEUE]
            from backend.core.use_cases.agent_runner_reconcile import _count_reconcile_dispositions

            comments = _reconcile_comments(github)
            assert ("github_rate_limit" if throttled else "self_fenced") in comments[0]
            assert _count_reconcile_dispositions(comments) == (0 if throttled else 1)
            github.edit_issue_labels(7, add=[config.labels.running])
            github.set_list_issues_by_label_result([github.get_issue(7)])
            replay = _run_reconcile(
                tmp_path,
                github,
                config,
                ttl_seconds=18_000,
                machine_id="machine-fence",
                repo_id="repo",
                now=datetime.now(timezone.utc),
            )
            assert replay == []
        finally:
            heartbeat.stop()

    def test_unreadable_direct_pr_during_self_fence_keeps_labels(self, tmp_path: Path) -> None:
        """完整租期后读不到直发 PR 时不重新入队，也不改 running 标签。"""
        from unittest.mock import patch

        from backend.core.shared.interfaces.agent_runner import GitHubApiUnavailableError
        from backend.core.shared.models.agent_runner import DaemonConfig, RepositoryRunContext
        from backend.core.shared.models.machine_identity import MachineIdentity
        from backend.core.use_cases.agent_runner_claim_arbitration import ClaimBid
        from backend.core.use_cases.coordination_heartbeat import CoordinationHeartbeat

        config = AppConfig(daemon=DaemonConfig(presence_enabled=False, lease_ttl_seconds=120))
        github = FakeGitHubClient()
        github.repo_path = tmp_path
        renewed_at = datetime.now(timezone.utc) - timedelta(seconds=121)
        github.set_issue_labels(7, (config.labels.running,))
        claim_body = with_claim_lease(
            "## Agent Runner Claimed\n"
            + format_claim_marker(
                socket.gethostname(),
                os.getpid(),
                started_at=datetime.now(timezone.utc),
                agent="claude",
            ),
            machine_id="machine-fence",
            ttl_seconds=120,
            renewed_at=renewed_at,
        )
        github.comment_issue(7, claim_body)
        github._issue_comment_updated_at[1] = renewed_at
        github.set_list_issues_by_label_result([github.get_issue(7)])
        heartbeat = CoordinationHeartbeat(
            contexts=[RepositoryRunContext("repo", "Repository", tmp_path, config)],
            machine_identity=MachineIdentity("machine-fence", datetime.now(timezone.utc)),
            version="1.2.3",
            role="daemon",
            github_client_factory=lambda _repo_path: github,
            lease_client_factory=lambda _repo_path: github,
        )
        heartbeat.start()
        try:
            heartbeat.register_claim(
                github_client=github,
                issue_number=7,
                bid=ClaimBid(1, socket.gethostname(), os.getpid(), renewed_at, "claude"),
                body=claim_body,
                ttl_seconds=120,
                config=config,
            )
            tracked = heartbeat._claims[("repo", 7)]
            heartbeat._mark_claim_lost(tracked, 60.0)
            heartbeat.release_claim(github_client=github, issue_number=7)
            with patch(
                "backend.core.use_cases.agent_runner_direct_pr_round.has_readonly_direct_pr_cleanup",
                side_effect=GitHubApiUnavailableError("connection reset"),
            ):
                kept = _run_reconcile(
                    tmp_path,
                    github,
                    config,
                    ttl_seconds=18_000,
                    machine_id="machine-fence",
                    repo_id="repo",
                    now=datetime.now(timezone.utc),
                )
            assert kept == []
            assert config.labels.running in github.get_issue(7).labels
            assert config.labels.ready not in github.get_issue(7).labels
            assert _reconcile_comments(github) == []
        finally:
            heartbeat.stop()

    @pytest.mark.parametrize("case", ["replay", "remote", "closed", "relabeled", "unreadable"])
    def test_pending_rework_self_fence_lifecycle(self, tmp_path: Path, case: str) -> None:
        """对账评论已写入但标签失败时，重放成功后仍核销自停，待返工不会被队列永久跳过。"""
        from backend.core.shared.models.agent_runner import DaemonConfig, RepositoryRunContext
        from backend.core.shared.models.machine_identity import MachineIdentity
        from backend.core.use_cases.agent_runner_claim_arbitration import ClaimBid
        from backend.core.use_cases.agent_runner_events import format_event_marker
        from backend.core.use_cases.agent_runner_orchestration_queue_pass import (
            _self_fence_waiting_for_lease,
        )
        from backend.core.use_cases.agent_runner_reconcile import transition_issue_workflow_state
        from backend.core.use_cases.coordination_heartbeat import CoordinationHeartbeat

        config = AppConfig(daemon=DaemonConfig(presence_enabled=False, lease_ttl_seconds=120))
        github = FakeGitHubClient()
        github.repo_path = tmp_path
        renewed_at = datetime.now(timezone.utc) - timedelta(seconds=121)
        github.set_issue_labels(7, (config.labels.running,))
        claim_body = with_claim_lease(
            "## Agent Runner Claimed\n"
            + format_claim_marker(
                socket.gethostname(),
                os.getpid(),
                started_at=datetime.now(timezone.utc),
                agent="claude",
            ),
            machine_id="machine-fence",
            ttl_seconds=120,
            renewed_at=renewed_at,
        )
        github.comment_issue(7, claim_body)
        github.comment_issue(
            7,
            format_event_marker(
                phase="post_pr_rework_requested",
                cycle=1,
                action="repair_pr_branch",
            ),
        )
        github._issue_comment_updated_at[1] = renewed_at
        github.set_list_issues_by_label_result([github.get_issue(7)])
        heartbeat = CoordinationHeartbeat(
            contexts=[RepositoryRunContext("repo", "Repository", tmp_path, config)],
            machine_identity=MachineIdentity("machine-fence", datetime.now(timezone.utc)),
            version="1.2.3",
            role="daemon",
            github_client_factory=lambda _repo_path: github,
            lease_client_factory=lambda _repo_path: github,
        )
        heartbeat.start()
        attempts = {"count": 0}

        def fail_label_once(*args: object, **kwargs: object) -> object:
            attempts["count"] += 1
            if attempts["count"] == 1:
                raise RuntimeError("label write failed")
            return transition_issue_workflow_state(*args, **kwargs)

        try:
            heartbeat.register_claim(
                github_client=github,
                issue_number=7,
                bid=ClaimBid(1, socket.gethostname(), os.getpid(), renewed_at, "claude"),
                body=claim_body,
                ttl_seconds=120,
                config=config,
            )
            tracked = heartbeat._claims[("repo", 7)]
            heartbeat._mark_claim_lost(tracked, 60.0)
            heartbeat.release_claim(github_client=github, issue_number=7)
            if case != "replay":
                if case == "remote":
                    _seed_remote_leased_claim(
                        github, config, lease_updated_at=renewed_at, ttl_seconds=120
                    )
                    github._issue_comment_updated_at[3] = renewed_at
                else:
                    github.set_list_issues_by_label_result([])
                    if case == "closed":
                        github.close_issue(7)
                    elif case == "relabeled":
                        github.set_issue_labels(7, ())
                    else:
                        github.set_get_issue_error(RuntimeError("read failed"))
                outcomes = _run_reconcile(
                    tmp_path, github, config, machine_id="machine-fence", repo_id="repo"
                )
                assert _self_fence_waiting_for_lease("repo", 7) == (case == "unreadable")
                if case == "remote":
                    assert outcomes[0].applied
                    assert config.labels.running in github.get_issue(7).labels
                else:
                    assert outcomes == []
                return
            with pytest.MonkeyPatch.context() as monkeypatch:
                monkeypatch.setattr(
                    "backend.core.use_cases.agent_runner_reconcile.transition_issue_workflow_state",
                    fail_label_once,
                )
                failed = _run_reconcile(
                    tmp_path,
                    github,
                    config,
                    ttl_seconds=18_000,
                    machine_id="machine-fence",
                    repo_id="repo",
                    now=datetime.now(timezone.utc),
                )
                assert failed == []
                assert len(_reconcile_comments(github)) == 1
                assert heartbeat.exited_self_fence(repo_id="repo", issue_number=7) is not None
                assert _self_fence_waiting_for_lease("repo", 7)
                replay = _run_reconcile(
                    tmp_path,
                    github,
                    config,
                    ttl_seconds=18_000,
                    machine_id="machine-fence",
                    repo_id="repo",
                    now=datetime.now(timezone.utc),
                )
                assert replay[0].applied is True
            assert heartbeat.exited_self_fence(repo_id="repo", issue_number=7) is None
            assert not _self_fence_waiting_for_lease("repo", 7)
            assert config.labels.running in github.get_issue(7).labels
            assert len(_reconcile_comments(github)) == 1
        finally:
            heartbeat.stop()

    def test_replay_writes_no_second_comment(self, tmp_path: Path) -> None:
        """同一结论重放：不再追加评论，label 也不再抖动（FR-5）。"""
        config = AppConfig()
        github = FakeGitHubClient()
        _seed_running_claim(github, config)
        _run_reconcile(tmp_path, github, config)
        labels_after_first = github.get_issue(7).labels
        # 首轮已把 Issue 拨回 ready，所以扫描本身不会再命中；拨回 running 复现
        # "同一 claim、同一结论再来一轮"（例如首轮 comment 写成功但 label 没改成）。
        github.edit_issue_labels(7, add=[config.labels.running])
        github.set_list_issues_by_label_result([github.get_issue(7)])

        second_round = _run_reconcile(tmp_path, github, config)

        assert len(_reconcile_comments(github)) == 1
        assert github.get_issue(7).labels == labels_after_first
        assert second_round[0].applied is True
        assert "comment already recorded" in second_round[0].reason

    def test_peer_comment_landing_mid_pass_is_not_duplicated(self, tmp_path: Path) -> None:
        """对端 daemon 在本轮取证之后才落评论：写前重读，不再写第二条同结论留痕。"""
        config = AppConfig()
        peer_github = FakeGitHubClient()
        _seed_running_claim(peer_github, config)
        peer_round = _run_reconcile(tmp_path, peer_github, config)
        assert peer_round[0].applied is True
        peer_comment = _reconcile_comments(peer_github)[0]

        github = _PeerReconcileClient(peer_comment)
        _seed_running_claim(github, config)

        outcomes = _run_reconcile(tmp_path, github, config)

        assert outcomes[0].applied is True
        assert "comment already recorded" in outcomes[0].reason
        assert not [
            call
            for call in github.calls
            if call["method"] == "comment_issue" and "## Stale Attempt Reconciled" in call["body"]
        ]
        assert config.labels.ready in github.get_issue(7).labels

    def test_cross_host_claim_untouched(self, tmp_path: Path) -> None:
        """别的机器认领的僵尸不在本机回收范围内（保守护栏）。"""
        config = AppConfig()
        github = FakeGitHubClient()
        _seed_running_claim(github, config, host="some-other-machine")

        outcomes = _run_reconcile(tmp_path, github, config)

        assert outcomes == []
        assert config.labels.running in github.get_issue(7).labels
        assert _reconcile_comments(github) == []

    def test_claim_without_marker_untouched(self, tmp_path: Path) -> None:
        """没有 claim marker 就无法证明归属与死活，一律不触碰。"""
        config = AppConfig()
        github = FakeGitHubClient()
        github.edit_issue_labels(7, add=[config.labels.running])
        github.comment_issue(7, "## Agent Runner Claimed\nno marker")
        github.set_list_issues_by_label_result([github.get_issue(7)])

        assert _run_reconcile(tmp_path, github, config) == []
        assert config.labels.running in github.get_issue(7).labels


def test_expired_remote_lease_reenqueues_and_records_remote_reason(tmp_path: Path) -> None:
    """远端租约到期会留 remote_lease_expired 证据并回到 ready。"""
    config = AppConfig()
    github = FakeGitHubClient()
    now = datetime(2026, 10, 26, 12, 0, tzinfo=timezone.utc)
    _seed_remote_leased_claim(
        github,
        config,
        lease_updated_at=now - timedelta(seconds=601),
    )

    outcomes = _run_reconcile(
        tmp_path,
        github,
        config,
        host="local-host",
        machine_id="local-machine",
        now=now,
        process_runner=FakeProcessRunner(),
    )

    assert [outcome.disposition for outcome in outcomes] == [StaleAttemptDisposition.REENQUEUE]
    assert config.labels.ready in github.get_issue(7).labels
    assert config.labels.running not in github.get_issue(7).labels
    reconcile_comments = _reconcile_comments(github)
    assert len(reconcile_comments) == 1
    assert "remote_lease_expired" in reconcile_comments[0]
    assert "remote-machine" in reconcile_comments[0]


def test_live_remote_lease_with_same_hostname_is_not_reconciled(tmp_path: Path) -> None:
    """同主机名的远端机器按 machine_id 区分，不拿本机 PID 探测。"""
    config = AppConfig()
    github = FakeGitHubClient()
    now = datetime(2026, 10, 26, 12, 0, tzinfo=timezone.utc)
    _seed_remote_leased_claim(
        github,
        config,
        lease_updated_at=now - timedelta(seconds=120),
        host="macbook",
    )

    outcomes = _run_reconcile(
        tmp_path,
        github,
        config,
        host="macbook",
        machine_id="another-machine",
        now=now,
        pid_alive=lambda _process_id: False,
        process_runner=FakeProcessRunner(),
    )

    assert outcomes == []
    assert config.labels.running in github.get_issue(7).labels
    assert _reconcile_comments(github) == []


def test_remote_claim_without_lease_is_never_reconciled(tmp_path: Path) -> None:
    """旧版本远端认领没有租约，即使多年未更新也保持 running。"""
    config = AppConfig()
    github = FakeGitHubClient()
    github.set_issue_labels(7, (config.labels.running,))
    github.comment_issue(
        7,
        "## Agent Runner Claimed\n"
        + format_claim_marker(
            "remote-host",
            DEAD_PID,
            started_at=OLD_CLAIM_START,
            agent="claude",
        ),
    )
    github._issue_comment_updated_at[1] = OLD_CLAIM_START
    github.set_list_issues_by_label_result([github.get_issue(7)])

    outcomes = _run_reconcile(
        tmp_path,
        github,
        config,
        host="local-host",
        machine_id="local-machine",
        now=datetime.now(timezone.utc) + timedelta(days=365),
        process_runner=FakeProcessRunner(),
    )

    assert outcomes == []
    assert config.labels.running in github.get_issue(7).labels
    assert _reconcile_comments(github) == []


def test_remote_expiry_keeps_pending_rework_running_and_honors_budget() -> None:
    """远端返工保持 running；没有返工且预算为零时走 failed 出口。"""
    pending_rework = decide_stale_attempt_disposition(
        StaleAttemptEvidence(
            worktree_resolvable=True,
            max_recovery_attempts=0,
            pending_rework=True,
            remote_lease_expired=True,
        )
    )
    exhausted_budget = decide_stale_attempt_disposition(
        StaleAttemptEvidence(
            worktree_resolvable=True,
            max_recovery_attempts=0,
            remote_lease_expired=True,
        )
    )

    assert pending_rework.disposition is StaleAttemptDisposition.REENQUEUE
    assert pending_rework.pending_rework is True
    assert exhausted_budget.disposition is StaleAttemptDisposition.FAIL


def test_live_claim_within_ttl_untouched(tmp_path: Path) -> None:
    """PID 仍活且未过 TTL 的在途运行不得被对账打扰。"""
    config = AppConfig()
    github = FakeGitHubClient()
    _seed_running_claim(github, config, pid=os.getpid(), started_at=datetime.now(timezone.utc))

    outcomes = _run_reconcile(tmp_path, github, config, ttl_seconds=3600)

    assert outcomes == []
    assert config.labels.running in github.get_issue(7).labels


def test_live_claim_past_ttl_is_reconciled(tmp_path: Path) -> None:
    """PID 仍活但 claim 超龄 → 按 ``ttl_expired`` 对账（卡死兜底）。"""
    config = AppConfig()
    github = FakeGitHubClient()
    _seed_running_claim(github, config, pid=os.getpid(), started_at=OLD_CLAIM_START)

    outcomes = _run_reconcile(tmp_path, github, config, ttl_seconds=3600)

    assert [outcome.disposition for outcome in outcomes] == [StaleAttemptDisposition.REENQUEUE]
    assert "ttl_expired" in outcomes[0].reason


def test_in_flight_issue_past_ttl_is_skipped(tmp_path: Path) -> None:
    """本机 daemon 正在执行的 Issue 即使超过 TTL 也不对账（执行期间补位后对账与执行并存）。"""
    config = AppConfig()
    github = FakeGitHubClient()
    _seed_running_claim(github, config, pid=os.getpid(), started_at=OLD_CLAIM_START)

    outcomes = _run_reconcile(
        tmp_path, github, config, ttl_seconds=3600, exclude_issue_numbers=frozenset({7})
    )

    assert outcomes == []
    assert _reconcile_comments(github) == []
    assert config.labels.running in github.get_issue(7).labels


def test_unresolvable_worktree_marks_failed(tmp_path: Path) -> None:
    """现场不可解析（path_command 空 stdout）→ 判失败并转 agent/failed。"""
    config = AppConfig()
    github = FakeGitHubClient()
    _seed_running_claim(github, config)

    outcomes = _run_reconcile(tmp_path, github, config, process_runner=FakeProcessRunner())

    assert [outcome.disposition for outcome in outcomes] == [StaleAttemptDisposition.FAIL]
    assert config.labels.failed in github.get_issue(7).labels
    assert config.labels.running not in github.get_issue(7).labels
    assert "- worktree: unresolvable" in _reconcile_comments(github)[0]


def test_worktree_without_git_pointer_marks_failed(tmp_path: Path) -> None:
    """现场目录还在但 ``.git`` 指针被删 → 同判不可解析，不能放回 ready 白跑一轮。"""
    config = AppConfig()
    github = FakeGitHubClient()
    _seed_running_claim(github, config)
    responses = worktree_site_response(tmp_path, 7)
    worktree_site(tmp_path, 7).joinpath(".git").unlink()

    outcomes = _run_reconcile(tmp_path, github, config, process_runner=FakeProcessRunner(responses))

    assert [outcome.disposition for outcome in outcomes] == [StaleAttemptDisposition.FAIL]
    assert config.labels.failed in github.get_issue(7).labels
    comment = _reconcile_comments(github)[0]
    assert "- worktree: unresolvable" in comment
    assert "no .git entry" in comment


def test_budget_exhaustion_marks_failed(tmp_path: Path) -> None:
    """已有 ``max_recovery_attempts`` 条对账记录 → 判失败，不再重跑。"""
    config = AppConfig()
    github = FakeGitHubClient()
    _seed_running_claim(github, config)
    for seq in range(1, config.runner.max_recovery_attempts + 1):
        github.comment_issue(
            7,
            "## Stale Attempt Reconciled\n" + format_reconcile_marker(f"{seq:016x}", seq),
        )

    outcomes = _run_reconcile(tmp_path, github, config)

    assert [outcome.disposition for outcome in outcomes] == [StaleAttemptDisposition.FAIL]
    assert "budget is exhausted" in outcomes[0].reason
    assert config.labels.failed in github.get_issue(7).labels


def test_recorded_session_resumes_next_claim(tmp_path: Path) -> None:
    """claim 带 agent + worktree 留有本 Issue 会话记录 → 判续传恢复（同样回 ready）。"""
    config = AppConfig()
    github = FakeGitHubClient()
    _seed_running_claim(github, config, agent="claude")
    save_agent_session_record(
        worktree_site(tmp_path, 7),
        agent_name="claude",
        session_id="sess-abc",
        scope=AgentSessionScope(issue_number=7),
    )

    outcomes = _run_reconcile(tmp_path, github, config)

    assert [outcome.disposition for outcome in outcomes] == [StaleAttemptDisposition.RESUME]
    assert config.labels.ready in github.get_issue(7).labels


def test_completed_session_is_not_used_for_stale_resume(tmp_path: Path) -> None:
    """成功完成的旧会话不因 worktree 里仍有 id 就被当作崩溃续传。"""
    config = AppConfig()
    github = FakeGitHubClient()
    _seed_running_claim(github, config, agent="claude")
    save_agent_session_record(
        worktree_site(tmp_path, 7),
        agent_name="claude",
        session_id="sess-complete",
        scope=AgentSessionScope(issue_number=7),
        resume_eligible=False,
    )

    outcomes = _run_reconcile(tmp_path, github, config)

    assert [outcome.disposition for outcome in outcomes] == [StaleAttemptDisposition.REENQUEUE]
    assert config.labels.ready in github.get_issue(7).labels


def test_session_of_other_issue_does_not_resume(tmp_path: Path) -> None:
    """worktree 复用到别的 Issue 时，历史会话不得污染本轮判定。"""
    config = AppConfig()
    github = FakeGitHubClient()
    _seed_running_claim(github, config, agent="claude")
    save_agent_session_record(
        worktree_site(tmp_path, 7),
        agent_name="claude",
        session_id="sess-other",
        scope=AgentSessionScope(issue_number=999),
    )

    outcomes = _run_reconcile(tmp_path, github, config)

    assert [outcome.disposition for outcome in outcomes] == [StaleAttemptDisposition.REENQUEUE]
    assert "- session record: absent" in _reconcile_comments(github)[0]


def test_closed_issue_untouched(tmp_path: Path) -> None:
    """已关闭的 Issue 不参与对账（僵尸判定只针对在跑的开放任务）。"""
    config = AppConfig()
    github = FakeGitHubClient()
    _seed_running_claim(github, config)
    github.set_list_issues_by_label_result(
        [
            IssueSummary(
                number=7,
                title="closed zombie",
                url="https://example.invalid/7",
                body="",
                labels=(config.labels.running,),
                state="CLOSED",
            )
        ]
    )

    assert _run_reconcile(tmp_path, github, config) == []
    assert config.labels.running in github.get_issue(7).labels


@pytest.mark.parametrize("active_session,should_close", [("original", True), ("newer", False)])
def test_reconciliation_only_closes_its_own_session(
    tmp_path: Path, active_session: str, should_close: bool
) -> None:
    """旧认领对账只收口同一会话，重放和后续执行均保持独立。"""
    from backend.core.use_cases.agent_runner_lifecycle import (
        LifecycleEventType,
        record_lifecycle_event,
    )
    from backend.infrastructure.persistence.console_store import SqliteConsoleStore

    store = SqliteConsoleStore(tmp_path / "console.db")
    github = FakeGitHubClient()
    config = AppConfig()
    marker = '\n<!-- kc:claim-session run="original" -->'
    _seed_running_claim(github, config, session_marker=marker)
    for session_id in dict.fromkeys(("original", active_session)):
        record_lifecycle_event(
            store=store,
            repo_id="repo",
            issue_number=7,
            prd_path="",
            trigger="cli_run",
            actor="runner",
            event_type=LifecycleEventType.STARTED,
            event_key=session_id,
            detail={"invocation_run": session_id},
        )
    outcomes = _run_reconcile(tmp_path, github, config, repo_id="repo", run_history_store=store)
    assert outcomes[0].applied
    run = store.get_lifecycle_run("repo#7")
    assert bool(run.finished_at) == should_close
    assert not store.close_interrupted_session(
        run_id="repo#7",
        invocation_run="original",
        detected_at=datetime.now(timezone.utc).isoformat(),
    )
    events = store.list_lifecycle_events(run_id="repo#7")
    assert sum(event.event_type == "failed" for event in events) == int(should_close)


@pytest.mark.parametrize("case", ["expired", "live", "done", "hold", "changed", "implementation"])
def test_issue_recover_dispatches_without_publication(tmp_path, monkeypatch, case):
    """定向恢复复用队列对账，任务已完成、有人持有或人工接管时不发布。"""
    from backend.core.use_cases import (
        recover_publish,
        agent_runner_factory,
        agent_runner_issue_control,
    )
    from backend.infrastructure.persistence.console_store_workflows import SqliteWorkflowRunStore

    config = AppConfig()
    client = FakeGitHubClient()
    now = datetime.now(timezone.utc)
    _seed_remote_leased_claim(
        client, config, lease_updated_at=now if case == "live" else now - timedelta(hours=1)
    )
    if case == "done":
        client.set_issue_labels(7, (config.labels.review,))
    monkeypatch.setattr(
        agent_runner_factory,
        "create_workflow_run_store",
        lambda: SqliteWorkflowRunStore(tmp_path / "db"),
    )
    from backend.infrastructure.persistence.console_store import SqliteConsoleStore

    history = SqliteConsoleStore(tmp_path / "history.db")
    monkeypatch.setattr(agent_runner_factory, "create_console_store", lambda: history)
    monkeypatch.setattr(
        agent_runner_issue_control, "autopilot_hold_blocks", lambda **_: case == "hold"
    )
    monkeypatch.setattr(recover_publish, "resolve_existing_worktree", lambda *_: tmp_path)
    monkeypatch.setattr(
        recover_publish, "_recover_publish_issue_owned", lambda **_: pytest.fail("不应发布")
    )

    if case == "implementation":
        from backend.core.use_cases.workflow_bound_steps import DeliveryTarget, run_bound_steps

        def interrupted():
            raise RuntimeError("验证中断")

        with pytest.raises(RuntimeError, match="验证中断"):
            run_bound_steps(
                "delivery",
                {
                    key: interrupted if key == "implement" else lambda: "passed"
                    for key in ("claim", "prepare", "reuse", "existing", "implement", "publish")
                },
                request=DeliveryTarget(client.get_issue(7), tmp_path, "demo"),
            )
        client.set_issue_labels(7, (config.labels.failed,))

    def recover():
        return recover_publish.recover_publish_issue(
            request=recover_publish.PublishRecoveryRequest(
                7, supervision_run_id="old" if case == "changed" else None
            ),
            repo_path=tmp_path,
            config=config,
            github_client=client,
            process_runner=FakeProcessRunner(),
            repo_id="demo",
        )

    if case in {"live", "hold", "changed"}:
        with pytest.raises(recover_publish.PublishRecoveryError):
            recover()
        assert config.labels.running in client.get_issue(7).labels
    elif case == "done":
        assert "无需恢复" in recover().detail
    else:
        assert "排队" in recover().detail
        assert config.labels.ready in client.get_issue(7).labels
        assert "已经排队" in recover().detail


@pytest.mark.parametrize("case", ["live_lock", "busy", "renew", "new_claim"])
def test_expired_claim_cannot_displace_active_owner(tmp_path, monkeypatch, case):
    """对账前已持锁、留痕前续租、留痕后换人都不能把执行中的任务放回队列。"""
    from contextlib import nullcontext
    from backend.core.use_cases.agent_runner_blocked_claim import worktree_claim_lock_path

    config = AppConfig()
    github = FakeGitHubClient()
    now = datetime.now(timezone.utc)
    _seed_remote_leased_claim(github, config, lease_updated_at=now - timedelta(hours=1))
    if case == "live_lock":
        lock = worktree_claim_lock_path(worktree_site(tmp_path, 7))
        lock.parent.mkdir(parents=True, exist_ok=True)
        lock.write_text(str(os.getpid()), encoding="utf-8")
    elif case == "busy":
        monkeypatch.setattr(github, "issue_supervision_lock", lambda number: nullcontext(False))
    else:
        records = github.list_issue_comment_records
        reads = 0

        def concurrent_update(*args, **kwargs):
            nonlocal reads
            reads += 1
            if case == "renew" and reads == 2:
                github._issue_comment_updated_at[1] = now
            if case == "new_claim" and reads == 3:
                github.comment_issue(
                    7,
                    format_claim_marker(
                        socket.gethostname(), os.getpid(), started_at=now, agent="codex"
                    ),
                )
            return records(*args, **kwargs)

        monkeypatch.setattr(github, "list_issue_comment_records", concurrent_update)
    assert _run_reconcile(tmp_path, github, config, machine_id="local-machine", now=now) == []
    assert github.get_issue(7).labels == (config.labels.running,)
    assert len(_reconcile_comments(github)) == int(case == "new_claim")
