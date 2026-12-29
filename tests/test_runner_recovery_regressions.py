"""从两次真实阻塞提取的脱敏回放，外部边界仅用本地替身。"""

from __future__ import annotations

import json
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import Mock

import pytest

from backend.core.shared.models.agent_runner import AppConfig, RunnerConfig
from backend.core.use_cases import agent_runner_orchestration_runtime as runtime
from backend.core.use_cases.agent_runner_claim_lease import assert_claim_still_owned
from backend.core.use_cases.agent_runner_events import parse_latest_failure_summary
from backend.engines.agent_runner.persistence.github_api_budget_json import JsonGitHubApiBudget
from backend.infrastructure.persistence.console_store import SqliteConsoleStore
from backend.infrastructure.persistence.runner_recovery_store import SqliteRunnerRecoveryStore
from tests.conftest import FakeGitHubClient, FakeProcessRunner
from tests.support.agent_runner import git_remote_command, git_remote_result, make_ready_issue


@pytest.mark.parametrize("check_claim", [False, True])
def test_daemon_resumes_publication_after_long_rate_limit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, check_claim: bool
) -> None:
    """回放 #29，等待 35 分 32 秒，重启和提前轮询均不启动第二轮实现。"""
    clock = datetime(2026, 12, 14, 7, 6, 31, tzinfo=UTC)
    reset_at = clock + timedelta(minutes=35, seconds=32)
    database = tmp_path / "console.db"
    history = SqliteConsoleStore(database)
    budget = JsonGitHubApiBudget(tmp_path / "budget.json", now=lambda: clock)
    issue = replace(make_ready_issue(), number=29, url="https://github.com/example/repo/issues/29")
    client = FakeGitHubClient()
    monkeypatch.setattr(client, "_api_budget", budget, raising=False)
    monkeypatch.setattr(client, "list_ready_issues", lambda ready_label, limit: [issue])
    monkeypatch.setattr(runtime, "datetime", Mock(now=lambda tz: clock))

    def reach_publication(**_kwargs: object) -> None:
        budget.record_rate_limited("rest", reset_at)
        if check_claim:
            with monkeypatch.context() as scope:
                scope.setattr(client, "get_issue", lambda _number: budget.ensure_available("rest"))
                assert_claim_still_owned(
                    github_client=client,
                    issue_number=issue.number,
                    own_comment_id=1,
                    machine_id="machine",
                )
            pytest.fail("核对归属时应中断交付")
        budget.ensure_available("rest")

    # 直接替换分派模块内的依赖，避免入口同步后把替身遗留给下一条任务。
    implementation = Mock(side_effect=reach_publication)
    publication = Mock(return_value=None)
    monkeypatch.setattr(runtime, "run_delivery_graph", implementation)
    monkeypatch.setattr(runtime, "run_publication_recovery_graph", publication)
    monkeypatch.setattr(runtime, "_has_existing_local_commit_ready_for_publish", lambda **kw: True)

    def run_pass() -> None:
        store = SqliteRunnerRecoveryStore(database)
        monkeypatch.setattr(client, "recovery_store", store, raising=False)
        request = runtime.RunOnceRequest(
            repo_path=tmp_path,
            config=AppConfig(runner=RunnerConfig(agent_fallback_order=("codex",))),
            dry_run=False,
            agent="auto",
            max_issues=1,
            github_client=client,
            process_runner=FakeProcessRunner(
                responses={git_remote_command(): git_remote_result("origin")}
            ),
            repo_id="example",
            run_trigger="console_daemon",
            run_history_store=history,
        )
        assert runtime.run_once(request) == 0

    run_pass()
    key = "repo:example:issue:29"
    saved = SqliteRunnerRecoveryStore(database).get_run(key)
    assert saved is not None and saved.recovery_state == "waiting"
    assert saved.resume_at == reset_at
    assert saved.budget_deadline == reset_at + timedelta(minutes=30)
    assert saved.recovery_attempts == 0
    [paused] = history.list_recent_runs(repo_id="example")
    assert paused.outcome == "deferred" and "GitHub rest API budget" in paused.error_summary
    report = (tmp_path / ".agent-runner/recovery/issue-29.md").read_text(encoding="utf-8")
    assert "rate_limited" in report and "GitHub rest API budget" in report
    assert "rate_limited" in (parse_latest_failure_summary([report]) or "")
    running = replace(issue, labels=("agent/running",))
    monkeypatch.setattr(client, "list_ready_issues", lambda ready_label, limit: [])
    monkeypatch.setattr(
        client,
        "list_review_candidate_issues",
        lambda labels, limit: [running] if "agent/running" in labels else [],
    )
    clock = reset_at - timedelta(seconds=1)
    run_pass()
    publication.assert_not_called()
    assert SqliteRunnerRecoveryStore(database).get_run(key) == saved
    clock = reset_at
    run_pass()
    implementation.assert_called_once()
    publication.assert_called_once()
    assert [run.outcome for run in history.list_recent_runs(repo_id="example")] == [
        "completed",
        "deferred",
    ]
    assert SqliteRunnerRecoveryStore(database).get_run(key).recovery_state == "completed"


def test_newest_valid_report_wins_without_leaking_operation_payload() -> None:
    """回放 #255，晚到的发布报告覆盖旧建库失败，较新阻塞仍能接替报告。"""
    stale = "## Agent Runner Failed\n\n```text\nWorktree database setup failed (exit code 1).\n```"
    report = (
        "# Agent Runner Issue #255 恢复报告\n\n"
        "- 状态：⏸️ 需要人工处理\n"
        "- 失败步骤：`ready` / `semantic_rejected`\n"
        f"- 诊断：Could not claim GitHub operation {'a' * 64} after concurrent updates.\n"
        "- 未知或未完成的对外写入：\n"
        "- `draft_pull_request_create` `repos/example/repo/pulls:issue-255:main`：`pending`，操作键 xyz\n"
        "- 下一步：kc recover --issue 255"
    )
    comments = [stale, report, "A later patrol comment"]
    assert parse_latest_failure_summary(comments, issue_number=255) == (
        "ready / semantic_rejected · 草稿 PR 创建操作未确认，请先核对分支差异和已有 PR。"
    )
    assert parse_latest_failure_summary(comments, issue_number=42) == parse_latest_failure_summary(
        [stale]
    )
    assert parse_latest_failure_summary(
        [stale, report.split("- 诊断")[0]]
    ) == parse_latest_failure_summary([stale])
    assert (
        parse_latest_failure_summary([*comments, "## Agent Runner Blocked\n- Reason: new"]) == "new"
    )


def test_report_reuses_redaction_and_omits_recovery_instructions() -> None:
    """旧报告中的凭据和恢复命令不能进入看板卡片。"""
    report = (
        "# Agent Runner Issue #29 恢复报告\r\n\r\n"
        "- 失败步骤：`ready` / `auth`\r\n"
        "- 诊断：Authorization: Bearer example_test_value\r\n"
        "- 下一步：kc run --issue 29"
    )
    assert parse_latest_failure_summary([report]) == "ready / auth · [REDACTED]"


@pytest.mark.parametrize("stage", list(runtime.PublishStage))
@pytest.mark.parametrize("failure", ["timeout", "rate_limit", "wrapped", "superseded", "write"])
def test_claim_read_interruption(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, stage: runtime.PublishStage, failure: str
) -> None:
    """各发布档位遇到认领读取中断时只写本地等待，其他失权不可重试。"""
    client = FakeGitHubClient()
    store = SqliteRunnerRecoveryStore(tmp_path / "runner.db")
    monkeypatch.setattr(client, "recovery_store", store, raising=False)
    issue = make_ready_issue()
    output = Mock()
    heartbeat = Mock()
    lease_expiry = datetime.now(UTC) + timedelta(minutes=20)
    heartbeat.estimated_lease_expiry.return_value = lease_expiry
    history = SqliteConsoleStore(tmp_path / "runner.db")
    monkeypatch.setattr(runtime, "active_coordination_heartbeat", lambda: heartbeat)

    def interrupt(**_kwargs: object) -> None:
        try:
            if failure in {"timeout", "write"}:
                raise runtime.ClaimLeaseLost("unverified") from runtime.GitHubApiUnavailableError(
                    "i/o timeout", is_write=failure == "write"
                )
            if failure in {"rate_limit", "wrapped"}:
                raise runtime.ClaimLeaseLost("unverified") from runtime.GitHubApiRateLimitError(
                    "api budget paused"
                )
            raise runtime.ClaimLeaseLost("superseded")
        except runtime.ClaimLeaseLost as lost:
            if failure == "wrapped":
                raise RuntimeError("publication stopped") from lost
            raise

    monkeypatch.setattr(runtime, "run_delivery_graph", interrupt)
    result = runtime.run_issue_workflow(
        issue,
        "ready",
        repo_path=tmp_path,
        config=AppConfig(runner=RunnerConfig(agent_fallback_order=("codex",))),
        agent="codex",
        github_client=client,
        process_runner=FakeProcessRunner(),
        content_generator=None,
        run_history_store=history,
        run_trigger="console_daemon",
        effective_repo_id="example",
        output_view=output,
        publish_stage=stage,
    )
    saved = store.get_run(f"repo:example:issue:{issue.number}")
    deferred = failure not in {"superseded", "write"}
    if deferred:
        assert result == 0 and saved is not None and saved.recovery_state == "waiting"
        assert saved.failure_category.value == (
            "transient_network" if failure == "timeout" else "rate_limited"
        )
        assert saved.resume_at is not None
        terminal = history.list_lifecycle_events(run_id=f"example#{issue.number}")[-1]
        detail = json.loads(terminal.detail_json)
        assert terminal.event_type == "deferred"
        assert detail["lease_expires_at"] == lease_expiry.isoformat()
        assert detail["resume_at"] == saved.resume_at.isoformat()
        assert detail["failure_category"] == saved.failure_category.value
    else:
        assert result == 1 and saved is None
    output.update_status.assert_called_once_with(issue.number, "deferred" if deferred else "failed")
    heartbeat.release_claim.assert_called_once_with(
        github_client=client,
        issue_number=issue.number,
        unverified=deferred,
        throttled=failure in {"rate_limit", "wrapped"},
    )
    assert not client.list_issue_comments(issue.number)
