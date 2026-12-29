"""Tests for the agent runner daemon main loop, focused on the stale-attempt reconcile switch."""

from __future__ import annotations

import os
import socket
from datetime import datetime, timezone
from pathlib import Path

import pytest

from backend.core.shared.models.agent_runner import (
    AppConfig,
    DaemonConfig,
    RepositoryRunContext,
)
from backend.core.use_cases.agent_runner_reclaim import format_claim_marker
from backend.core.use_cases.agent_runner_session_store import (
    AgentSessionScope,
    save_agent_session_record,
)
from backend.core.use_cases.run_agent_daemon import run_agent_daemon
from tests.conftest import FakeGitHubClient, FakeProcessRunner
from tests.support.agent_runner import worktree_site, worktree_site_response

#: 一个足够老的 claim 时间戳：与系统当前时间的差值远大于下面注入的 TTL，
#: 因此僵尸判定必然走 ``ttl_expired``（PID 仍活但 claim 超龄）分支。
ANCIENT_CLAIM_START = datetime(2026, 7, 4, 8, 0, 0, tzinfo=timezone.utc)


def _build_context(
    repo_id: str, repo_path: Path, *, config: AppConfig | None = None
) -> RepositoryRunContext:
    """Build a minimal RepositoryRunContext for daemon tests."""
    return RepositoryRunContext(
        repo_id=repo_id,
        repo_path=repo_path,
        display_name=repo_id,
        config=config or AppConfig(),
    )


def _stop_after_first_pass(monkeypatch: pytest.MonkeyPatch) -> None:
    """让 daemon 跑完第一轮就退出 ``while True``，且后续阶段什么都不做。"""
    from backend.core.use_cases import run_agent_daemon as daemon_module

    def fake_sleep(_seconds: float) -> None:
        raise StopIteration

    def boom(*_args, **_kwargs):  # noqa: ANN001 - signature mirrors run_once / rework
        raise RuntimeError("stop after the reconcile phase for this test")

    monkeypatch.setattr(daemon_module.time, "sleep", fake_sleep)
    monkeypatch.setattr(daemon_module, "run_once", boom)
    monkeypatch.setattr(daemon_module, "process_prd_rework_issues", boom)


def _seed_zombie_claim(
    github: FakeGitHubClient,
    config: AppConfig,
    *,
    agent: str | None = None,
) -> None:
    """把 Issue #7 造成「本机认领、claim 超 TTL、停在 agent/running」的僵尸现场。"""
    github.edit_issue_labels(7, add=[config.labels.running])
    github.comment_issue(
        7,
        "## Agent Runner Claimed\n"
        + format_claim_marker(
            socket.gethostname(),
            os.getpid(),
            started_at=ANCIENT_CLAIM_START,
            agent=agent,
        ),
    )
    github.set_list_issues_by_label_result([github.get_issue(7)])


def _run_one_daemon_pass(
    tmp_path: Path,
    github: FakeGitHubClient,
    *,
    reconcile_stale_attempts: bool,
    config: AppConfig | None = None,
    reclaim_ttl_seconds: int = 3600,
) -> None:
    """跑一轮 daemon（只做对账，不执行 Issue），以 ``StopIteration`` 收尾。"""
    with pytest.raises(StopIteration):
        run_agent_daemon(
            contexts=[_build_context("reconcile-test", tmp_path, config=config)],
            interval=1,
            agent="claude",
            # worktree 现场探测用假执行器：默认 path_command 必须解析到一个存在的
            # 目录，否则对账会判成「现场不可解析」→ 判失败，而不是重新入队。
            process_runner=FakeProcessRunner(worktree_site_response(tmp_path, 7)),
            github_client_factory=lambda _repo_path: github,
            reconcile_stale_attempts=reconcile_stale_attempts,
            reclaim_ttl_seconds=reclaim_ttl_seconds,
        )


def _only_reconcile_comment(github: FakeGitHubClient) -> str:
    """取出 daemon 写下的唯一一条对账 comment（缺失或重复都判失败）。"""
    comments = [
        comment_body
        for comment_body in github.list_issue_comments(7)
        if "## Stale Attempt Reconciled" in comment_body
    ]
    assert len(comments) == 1, comments
    return comments[0]


def test_daemon_reconcile_ttl_expired_reenqueues_with_audit(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """开关打开 + 老 claim（PID 仍活）→ 判「重新入队」，回 ready 并四要素留痕。"""
    _stop_after_first_pass(monkeypatch)
    config = AppConfig()
    github = FakeGitHubClient()
    # marker 不带 agent（旧格式）→ 续传能力无从确认 → 降级为全新会话重跑。
    _seed_zombie_claim(github, config)

    _run_one_daemon_pass(tmp_path, github, reconcile_stale_attempts=True)

    labels = github.get_issue(7).labels
    assert config.labels.ready in labels
    assert config.labels.running not in labels
    comment = _only_reconcile_comment(github)
    assert "| Interrupted at (UTC) | 2026-07-04 08:00:00 |" in comment
    assert "| Classification | stale_attempt |" in comment
    assert "| Staleness detected by | ttl_expired |" in comment
    assert "| Disposition | re-enqueue |" in comment
    assert "- worktree: resolvable" in comment


def test_daemon_reconcile_disabled_leaves_zombie_running(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """rv-1 的单元级负控：``reconcile_stale_attempts=False`` 时僵尸保持 agent/running。"""
    _stop_after_first_pass(monkeypatch)
    config = AppConfig()
    github = FakeGitHubClient()
    _seed_zombie_claim(github, config)

    _run_one_daemon_pass(tmp_path, github, reconcile_stale_attempts=False)

    labels = github.get_issue(7).labels
    assert config.labels.running in labels
    assert config.labels.ready not in labels
    assert all(
        "Stale Attempt Reconciled" not in comment_body
        for comment_body in github.list_issue_comments(7)
    )


def test_daemon_reconcile_enabled_resumes_recorded_session(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """claim 带 claude + worktree 留有会话记录 → 判「续传恢复」，同样回 ready。"""
    _stop_after_first_pass(monkeypatch)
    config = AppConfig()
    github = FakeGitHubClient()
    _seed_zombie_claim(github, config, agent="claude")
    # path_command 回 "." → worktree 解析到 repo_path 本身，会话记录也就落在那里。
    save_agent_session_record(
        worktree_site(tmp_path, 7),
        agent_name="claude",
        session_id="sess-abc",
        scope=AgentSessionScope(issue_number=7),
    )

    _run_one_daemon_pass(tmp_path, github, reconcile_stale_attempts=True)

    assert config.labels.ready in github.get_issue(7).labels
    comment = _only_reconcile_comment(github)
    assert "| Disposition | resume-session |" in comment
    assert "- session record: present" in comment


def test_repo_level_daemon_switch_overrides_caller_default(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """仓库层写了 ``reconcile_stale_attempts = false`` 时，该仓不对账，即使调用方默认打开。

    这是 rv-1 负控的代码侧对应物：daemon 可同时服务多仓，开关必须按仓判定；
    rv-1 用真实沙箱仓库 + 真实 kill -9 验证同一规则。
    """
    from backend.core.shared.models.agent_runner import DaemonConfig

    _stop_after_first_pass(monkeypatch)
    config = AppConfig(daemon=DaemonConfig(reconcile_stale_attempts=False))
    github = FakeGitHubClient()
    _seed_zombie_claim(github, config)

    _run_one_daemon_pass(
        tmp_path,
        github,
        reconcile_stale_attempts=True,
        config=config,
    )

    labels = github.get_issue(7).labels
    assert config.labels.running in labels
    assert config.labels.ready not in labels
    assert not [
        body for body in github.list_issue_comments(7) if "Stale Attempt Reconciled" in body
    ]


def test_repo_level_ttl_overrides_caller_default(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """仓库层 ``reclaim_ttl_seconds`` 生效：调用方给 3600，仓库给 10 → 老 claim 判 stale。"""
    from backend.core.shared.models.agent_runner import DaemonConfig

    _stop_after_first_pass(monkeypatch)
    # TTL 由仓库层给一个必然被 ANCIENT_CLAIM_START 超出的小值；调用方默认值刻意设得
    # 比 claim 年龄更大，若仓库层不生效则僵尸不会被判定 stale。
    config = AppConfig(daemon=DaemonConfig(reclaim_ttl_seconds=60))
    github = FakeGitHubClient()
    _seed_zombie_claim(github, config)

    _run_one_daemon_pass(
        tmp_path,
        github,
        reconcile_stale_attempts=True,
        config=config,
        # 调用方默认 10 年，远大于 claim 年龄：仓库层的 60 若不生效，僵尸必然判不出
        # stale，本测试就会变红。
        reclaim_ttl_seconds=315_360_000,
    )

    assert config.labels.ready in github.get_issue(7).labels


@pytest.mark.parametrize("maintenance_enabled", [False, True])
def test_hosted_maintenance_prunes_only_when_repo_opts_in(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    maintenance_enabled: bool,
) -> None:
    """显式启用才调用历史摘要清理端口；默认本地 daemon 不进入新维护路径。"""

    class RecordingHistoryStore:
        def __init__(self) -> None:
            self.cutoffs: list[str] = []

        def prune_expired_summaries(self, *, cutoff: str, batch_size: int = 5000):
            self.cutoffs.append(cutoff)
            return 1, 2

    _stop_after_first_pass(monkeypatch)
    config = AppConfig(daemon=DaemonConfig(hosted_maintenance_enabled=maintenance_enabled))
    history_store = RecordingHistoryStore()
    with pytest.raises(StopIteration):
        run_agent_daemon(
            contexts=[_build_context("maintenance-test", tmp_path, config=config)],
            interval=1,
            agent="claude",
            max_prd_issues=1,
            process_runner=FakeProcessRunner(),
            github_client_factory=lambda _repo_path: FakeGitHubClient(),
            run_history_store=history_store,
            reconcile_stale_attempts=False,
        )

    assert len(history_store.cutoffs) == int(maintenance_enabled)


@pytest.mark.parametrize("maintenance_enabled", [False, True])
def test_hosted_worktree_cleanup_runs_after_issue_workers_only_when_enabled(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    maintenance_enabled: bool,
) -> None:
    """仅显式托管维护会在 run_once 的 worker 全部退出后调用 worktree cleaner。"""
    from backend.core.use_cases import run_agent_daemon as daemon_module
    from backend.core.use_cases.worktree_cleanup import WorktreeCleanupResult

    events: list[str] = []

    def stop_after_one_pass(_seconds: float) -> None:
        raise StopIteration

    def finish_workers(**_kwargs) -> None:
        events.append("workers-finished")

    def record_cleanup(*_args, **_kwargs) -> WorktreeCleanupResult:
        events.append("cleanup")
        return WorktreeCleanupResult(branches=())

    def record_log_cleanup(*_args, **_kwargs):
        events.append("logs-cleanup")

    monkeypatch.setattr(daemon_module.time, "sleep", stop_after_one_pass)
    monkeypatch.setattr(daemon_module, "process_prd_rework_issues", lambda **_kwargs: None)
    monkeypatch.setattr(daemon_module, "run_once", finish_workers)
    monkeypatch.setattr(daemon_module, "cleanup_managed_worktrees", record_cleanup)
    monkeypatch.setattr(daemon_module, "_run_hosted_issue_log_cleanup", record_log_cleanup)
    config = AppConfig(daemon=DaemonConfig(hosted_maintenance_enabled=maintenance_enabled))

    with pytest.raises(StopIteration):
        run_agent_daemon(
            contexts=[_build_context("worktree-maintenance-test", tmp_path, config=config)],
            interval=1,
            agent="claude",
            max_prd_issues=1,
            process_runner=FakeProcessRunner(),
            github_client_factory=lambda _repo_path: FakeGitHubClient(),
            reconcile_stale_attempts=False,
        )

    expected_events = (
        ["workers-finished", "cleanup", "logs-cleanup"]
        if maintenance_enabled
        else ["workers-finished"]
    )
    assert events == expected_events


def test_hosted_maintenance_waits_for_in_flight_issue_workers(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """异步 daemon worker 仍在执行时，托管清理应留到后续空闲 pass。"""
    from backend.core.use_cases import run_agent_daemon as daemon_module

    events: list[str] = []

    class ActiveExecutionSlots:
        """模拟仍有 Issue worker 的 daemon 执行名单。"""

        def __init__(self, _repo_id: str) -> None:
            pass

        def reap(self) -> list[tuple[int, int]]:
            return []

        def in_flight_issue_numbers(self) -> frozenset[int]:
            return frozenset({42})

    def stop_after_one_pass(_seconds: float) -> None:
        raise StopIteration

    monkeypatch.setattr(daemon_module, "DaemonExecutionSlots", ActiveExecutionSlots)
    monkeypatch.setattr(daemon_module.time, "sleep", stop_after_one_pass)
    monkeypatch.setattr(daemon_module, "process_prd_rework_issues", lambda **_kwargs: None)
    monkeypatch.setattr(daemon_module, "run_once", lambda **_kwargs: events.append("run-once"))
    monkeypatch.setattr(
        daemon_module,
        "_run_hosted_worktree_cleanup",
        lambda **_kwargs: events.append("worktree-cleanup"),
    )
    monkeypatch.setattr(
        daemon_module,
        "_run_hosted_issue_log_cleanup",
        lambda *_args, **_kwargs: events.append("log-cleanup"),
    )
    config = AppConfig(daemon=DaemonConfig(hosted_maintenance_enabled=True))

    with pytest.raises(StopIteration):
        run_agent_daemon(
            contexts=[_build_context("active-worker-maintenance-test", tmp_path, config=config)],
            interval=1,
            agent="claude",
            process_runner=FakeProcessRunner(),
            github_client_factory=lambda _repo_path: FakeGitHubClient(),
            reconcile_stale_attempts=False,
        )

    assert events == ["run-once"]


@pytest.mark.parametrize("mode", ["off", "observe", "safe"])
def test_recovery_observation_is_local_and_deduplicated(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, caplog: pytest.LogCaptureFixture, mode: str
) -> None:
    """关闭时不扫描，观察时去重、排除调度中的任务并隐藏原始原因。"""
    from types import SimpleNamespace
    from unittest.mock import Mock

    from backend.core.use_cases import agent_runner_factory, issue_recovery
    from backend.core.use_cases import recovery_evidence
    from backend.core.use_cases import run_agent_daemon as daemon_module

    _stop_after_first_pass(monkeypatch)
    caplog.set_level("INFO")
    store = Mock()
    store.list_runs.return_value = [
        SimpleNamespace(issue_number=number, state=SimpleNamespace(value="failed"))
        for number in (6, 7, 7, 8)
    ]
    diagnose = Mock(
        side_effect=[
            ValueError("PRIVATE_PAYLOAD"),
            {
                "current_state": "failed",
                "plan_id": "abc",
                "action": "request_human",
                "reason": "PRIVATE_PAYLOAD",
            },
        ]
    )
    monkeypatch.setattr(daemon_module, "process_resumable_workflows", lambda **_: frozenset({8}))
    monkeypatch.setattr(agent_runner_factory, "create_workflow_run_store", lambda: store)
    monkeypatch.setattr(issue_recovery, "build_recovery_plan", diagnose)
    apply_recovery = Mock(return_value="本地校验完成")
    monkeypatch.setattr(
        recovery_evidence,
        "EvidenceRecovery",
        Mock(return_value=SimpleNamespace(apply=apply_recovery)),
    )
    _run_one_daemon_pass(
        tmp_path,
        FakeGitHubClient(),
        reconcile_stale_attempts=False,
        config=AppConfig(daemon=DaemonConfig(recovery_mode=mode)),
    )
    if mode == "off":
        store.list_runs.assert_not_called()
        diagnose.assert_not_called()
    else:
        store.list_runs.assert_called_once_with(repository_id="reconcile-test", limit=100)
        assert [entry.args[:3] for entry in diagnose.call_args_list] == [
            (store, "reconcile-test", 6),
            (store, "reconcile-test", 7),
        ]
        if mode == "safe":
            assert all(entry.args[3].client is not None for entry in diagnose.call_args_list)
        else:
            assert all(entry.args[3] is None for entry in diagnose.call_args_list)
        assert "issue=6 error=ValueError dispatched=false" in caplog.text
        assert "plan=abc action=request_human dispatched=false" in caplog.text
        assert "PRIVATE_PAYLOAD" not in caplog.text
    apply_recovery.assert_not_called()


def test_safe_recovery_dispatches_only_explicit_safe_plan(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """safe 仅把明确获准的本地证据计划交给现有幂等恢复入口。"""
    from types import SimpleNamespace
    from unittest.mock import Mock

    from backend.core.use_cases import agent_runner_factory, issue_recovery, recovery_evidence
    from backend.core.use_cases import run_agent_daemon as daemon_module

    _stop_after_first_pass(monkeypatch)
    caplog.set_level("INFO")
    store = Mock()
    store.list_runs.return_value = [
        SimpleNamespace(issue_number=number, state=SimpleNamespace(value="failed"))
        for number in (17, 18)
    ]
    plans = [
        {
            "current_state": "failed",
            "plan_id": "safe-plan",
            "action": "resume_evidence",
            "safe": True,
        },
        {
            "current_state": "failed",
            "plan_id": "unsafe-plan",
            "action": "repair_code",
            "safe": False,
        },
    ]
    monkeypatch.setattr(daemon_module, "process_resumable_workflows", lambda **_: frozenset())
    monkeypatch.setattr(agent_runner_factory, "create_workflow_run_store", lambda: store)
    monkeypatch.setattr(issue_recovery, "build_recovery_plan", Mock(side_effect=plans))
    apply_recovery = Mock(return_value="本地校验完成")
    evidence_recovery = Mock(return_value=SimpleNamespace(apply=apply_recovery))
    monkeypatch.setattr(recovery_evidence, "EvidenceRecovery", evidence_recovery)

    _run_one_daemon_pass(
        tmp_path,
        FakeGitHubClient(),
        reconcile_stale_attempts=False,
        config=AppConfig(daemon=DaemonConfig(recovery_mode="safe")),
    )

    evidence_recovery.assert_called_once()
    assert evidence_recovery.call_args.args[1:] == (17, "safe-plan")
    apply_recovery.assert_called_once_with()
    assert "issue=17 plan=safe-plan action=resume_evidence dispatched=true" in caplog.text
    assert "issue=18 plan=unsafe-plan action=repair_code dispatched=false" in caplog.text
