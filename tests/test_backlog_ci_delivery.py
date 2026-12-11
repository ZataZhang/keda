"""Backlog CI/CD 状态投影、显式修复与废弃策略下线测试。"""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

import backend.api.routes.agent_runner_backlog as backlog_routes
from backend.api.app import app
from backend.core.shared.models.agent_runner import (
    AppConfig,
    IssueSummary,
    PostPrSupervisorConfig,
    PullRequestContext,
    RepositoryRunContext,
)
from backend.core.shared.models.backlog import CiDeliveryStatus
from backend.core.use_cases.agent_runner_events import format_event_marker
from backend.core.use_cases.backlog_ci_delivery import (
    build_ci_delivery,
    count_ci_repair_rounds,
    enqueue_approved_auto_repair,
    request_manual_ci_repair,
)
from tests.conftest import FakeGitHubClient

client = TestClient(app)


def test_cli_ci_status_json_serializes_delivery(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """真实 CLI 入口输出可解析的 CI DTO，含枚举值与数组。"""
    from backend.api import cli, cli_typer_app
    from backend.api.cli_parsed_commands import backlog as backlog_commands

    monkeypatch.setattr(cli_typer_app, "maybe_prompt_for_desktop_app_setup", lambda _args: None)
    monkeypatch.setattr(cli_typer_app, "maybe_prompt_for_completion_setup", lambda _args: False)
    monkeypatch.setattr(cli_typer_app, "maybe_prompt_for_agent_setup", lambda _args: None)
    monkeypatch.setattr(cli_typer_app, "startup_update_check", lambda _args: None)
    monkeypatch.setattr(cli_typer_app, "startup_skill_sync", lambda _args: None)
    monkeypatch.setattr(cli, "get_agent_runner_settings", lambda: object())
    monkeypatch.setattr(backlog_commands, "_single_ci_context", lambda _ctx: object())
    monkeypatch.setattr(
        backlog_commands,
        "_scan_prds_with_issues",
        lambda _context: (
            [SimpleNamespace(prd_path="tasks/pending/demo.md", issue_number=None)],
            FakeGitHubClient(),
            AppConfig(),
        ),
    )

    exit_code = cli_typer_app.main(["backlog", "ci", "status", "--json"])
    output = json.loads(capsys.readouterr().out)

    assert exit_code == 0
    assert output[0]["prd_path"] == "tasks/pending/demo.md"
    assert output[0]["status"] == CiDeliveryStatus.NO_PR.value
    assert output[0]["problems"] == []
    assert "effective_enabled" not in output[0]
    assert "stored_policy" not in output[0]


def _pr_context(
    checks_state: str | None = "PENDING",
    checks_summary: tuple[str, ...] = (),
) -> PullRequestContext:
    return PullRequestContext(
        pr_url="https://github.com/example/repo/pull/7",
        branch="agent/issue-42",
        head_sha="abc123",
        base_sha="def456",
        checks_state=checks_state,
        checks_summary=checks_summary,
    )


def test_build_ci_delivery_no_pr() -> None:
    delivery = build_ci_delivery(
        prd_path="tasks/pending/x.md",
        issue_number=42,
        comments=[],
        pr_context=None,
        max_rounds=2,
    )
    assert delivery.status is CiDeliveryStatus.NO_PR
    assert delivery.round_count == 0


def test_build_ci_delivery_pending_and_success() -> None:
    pending = build_ci_delivery(
        prd_path="x",
        issue_number=1,
        comments=[],
        pr_context=_pr_context("PENDING"),
        max_rounds=2,
    )
    assert pending.status is CiDeliveryStatus.PENDING
    success = build_ci_delivery(
        prd_path="x",
        issue_number=1,
        comments=[],
        pr_context=_pr_context("SUCCESS"),
        max_rounds=2,
    )
    assert success.status is CiDeliveryStatus.SUCCESS


def test_build_ci_delivery_failure_maps_summary_to_problems() -> None:
    delivery = build_ci_delivery(
        prd_path="x",
        issue_number=1,
        comments=[],
        pr_context=_pr_context("FAILURE", ("backend / typecheck: mypy failed",)),
        max_rounds=2,
    )
    assert delivery.status is CiDeliveryStatus.FAILURE
    assert len(delivery.problems) == 1
    assert delivery.problems[0].summary == "backend / typecheck: mypy failed"


def test_build_ci_delivery_unknown_state_is_unavailable() -> None:
    delivery = build_ci_delivery(
        prd_path="x",
        issue_number=1,
        comments=[],
        pr_context=_pr_context("SOMETHING_ODD"),
        max_rounds=2,
    )
    assert delivery.status is CiDeliveryStatus.UNAVAILABLE
    assert delivery.problems == ()


def test_build_ci_delivery_exhausted_after_max_rounds() -> None:
    comments = [
        format_event_marker(
            phase="post_pr_rework_requested", cycle=1, head_sha="a1b2c3", action="repair_pr_branch"
        ),
        format_event_marker(
            phase="post_pr_rework_requested", cycle=2, head_sha="d4e5f6", action="repair_pr_branch"
        ),
    ]
    delivery = build_ci_delivery(
        prd_path="x",
        issue_number=1,
        comments=comments,
        pr_context=_pr_context("FAILURE"),
        max_rounds=2,
    )
    assert delivery.round_count == 2
    assert delivery.exhausted is True
    assert delivery.exhausted_reason


def test_count_ci_repair_rounds_ignores_other_actions() -> None:
    comments = [
        format_event_marker(
            phase="post_pr_rework_requested", cycle=1, head_sha="a1b2c3", action="rebase_pr_branch"
        ),
        format_event_marker(
            phase="post_pr_rework_requested", cycle=2, head_sha="d4e5f6", action="repair_pr_branch"
        ),
    ]
    assert count_ci_repair_rounds(comments) == 1


def _config(max_attempts: int = 2) -> AppConfig:
    return AppConfig(post_pr_supervisor=PostPrSupervisorConfig(max_repair_attempts=max_attempts))


def _issue() -> IssueSummary:
    return IssueSummary(number=42, title="t", url="https://example", body="", labels=())


def test_enqueue_approved_auto_repair_is_idempotent_per_head() -> None:
    github = FakeGitHubClient()
    github.set_pr_context("agent/issue-42", _pr_context("FAILURE"))
    config = _config()
    queued, _detail = enqueue_approved_auto_repair(
        issue=_issue(),
        pr_context=_pr_context("FAILURE"),
        config=config,
        github_client=github,
        pr_branch="agent/issue-42",
    )
    assert queued is True
    comments_after_first = github.list_issue_comments(42)
    queued_again, detail = enqueue_approved_auto_repair(
        issue=_issue(),
        pr_context=_pr_context("FAILURE"),
        config=config,
        github_client=github,
        pr_branch="agent/issue-42",
    )
    assert queued_again is False
    assert github.list_issue_comments(42) == comments_after_first
    assert "已存在" in detail


def test_manual_repair_requests_once_then_idempotent() -> None:
    github = FakeGitHubClient()
    requested, _detail = request_manual_ci_repair(
        issue=_issue(),
        pr_context=_pr_context("FAILURE"),
        config=_config(),
        github_client=github,
    )
    assert requested is True
    comments_after_first = github.list_issue_comments(42)
    requested_again, detail = request_manual_ci_repair(
        issue=_issue(),
        pr_context=_pr_context("FAILURE"),
        config=_config(),
        github_client=github,
    )
    assert requested_again is False
    assert github.list_issue_comments(42) == comments_after_first
    assert "幂等跳过" in detail


def test_manual_repair_rejects_when_exhausted() -> None:
    github = FakeGitHubClient()
    for cycle, head_sha in ((1, "a1b2c3"), (2, "d4e5f6")):
        github.comment_issue(
            42,
            format_event_marker(
                phase="post_pr_rework_requested",
                cycle=cycle,
                head_sha=head_sha,
                action="repair_pr_branch",
            ),
        )
    requested, detail = request_manual_ci_repair(
        issue=_issue(),
        pr_context=_pr_context("FAILURE"),
        config=_config(max_attempts=2),
        github_client=github,
    )
    assert requested is False
    assert "耗尽" in detail


def test_legacy_auto_repair_toml_is_ignored(tmp_path: Path) -> None:
    """真实 TOML 加载入口兼容忽略已经下线的配置键（rv-4）。"""
    from backend.infrastructure.config.agent_runner_settings import (
        load_agent_runner_local_settings,
    )

    (tmp_path / ".kedacode.toml").write_text(
        "[agent_runner.post_pr_supervisor]\n"
        "auto_repair_ci = false\n"
        "max_repair_attempts = 3\n",
        encoding="utf-8",
    )

    loaded = load_agent_runner_local_settings(tmp_path)

    assert loaded is not None
    assert loaded.post_pr_supervisor is not None
    assert loaded.post_pr_supervisor.max_repair_attempts == 3
    assert not hasattr(loaded.post_pr_supervisor, "auto_repair_ci")


def test_auto_merge_defaults_on_and_independent() -> None:
    config = AppConfig()
    assert config.autopilot.enabled is True
    assert config.safety.auto_merge is True
    assert config.runner.fix_agent_enabled is True
    assert not hasattr(config.post_pr_supervisor, "auto_repair_ci")


@pytest.fixture
def ci_environment(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Backlog CI 端点的最小环境：临时仓库 + fake GitHub + 默认配置。"""
    from backend.infrastructure.persistence.console_store import SqliteConsoleStore

    store = SqliteConsoleStore(tmp_path / "console.db")
    repo_dir = tmp_path / "repo"
    pending_dir = repo_dir / "tasks" / "pending"
    pending_dir.mkdir(parents=True)
    (pending_dir / "P1-FEAT-20260101-ci.md").write_text(
        "# PRD: CI Feature\n\n"
        "- GitHub Issue: https://github.com/example/repo/issues/42\n\n"
        "## Acceptance Checklist\n- [ ] item\n",
        encoding="utf-8",
    )
    (repo_dir / ".kedacode.toml").write_text(
        "[agent_runner]\n[agent_runner.autopilot]\nenabled = false\n",
        encoding="utf-8",
    )
    context = RepositoryRunContext(
        repo_id="keda-main", display_name="Keda Main", repo_path=repo_dir, config=AppConfig()
    )
    github = FakeGitHubClient()
    github.comment_issue(42, "PR Branch: `agent/issue-42`\n")
    github.set_pr_context("agent/issue-42", _pr_context("FAILURE", ("lint: failed",)))
    monkeypatch.setattr(backlog_routes, "create_backlog_store", lambda: store)

    from dataclasses import replace as _dc_replace

    from backend.infrastructure.config.agent_runner_settings import (
        load_agent_runner_local_settings,
    )

    def _fresh_contexts():
        local = load_agent_runner_local_settings(repo_dir)
        fresh_config = context.config
        if local is not None and local.post_pr_supervisor is not None:
            supervisor_settings = local.post_pr_supervisor
            fresh_config = _dc_replace(
                context.config,
                post_pr_supervisor=PostPrSupervisorConfig(
                    enabled=supervisor_settings.enabled,
                    supervisor_agent=supervisor_settings.supervisor_agent,
                    repair_agent=supervisor_settings.repair_agent,
                    max_repair_attempts=supervisor_settings.max_repair_attempts,
                ),
            )
        return [
            RepositoryRunContext(
                repo_id="keda-main",
                display_name="Keda Main",
                repo_path=repo_dir,
                config=fresh_config,
            )
        ]

    monkeypatch.setattr(backlog_routes, "_resolve_contexts", _fresh_contexts)
    monkeypatch.setattr(backlog_routes, "create_github_client", lambda repo_path: github)
    return {"github": github, "repo_dir": repo_dir, "context": context}


def _encoded(prd_path: str) -> str:
    import base64

    return base64.urlsafe_b64encode(prd_path.encode("utf-8")).decode("ascii")


def test_api_get_prd_ci(ci_environment) -> None:
    response = client.get(
        f"/api/v1/agent-runner/backlog/prds/{_encoded('tasks/pending/P1-FEAT-20260101-ci.md')}/ci"
        "?repo_id=keda-main"
    )
    assert response.status_code == 200
    payload = response.json()
    assert payload["status"] == "failure"
    assert payload["checks_state"] == "FAILURE"
    assert payload["problems"][0]["summary"] == "lint: failed"
    assert "global_enabled" not in payload
    assert "effective_enabled" not in payload
    assert "stored_policy" not in payload


def test_removed_policy_api_routes_return_404(ci_environment) -> None:
    encoded = _encoded("tasks/pending/P1-FEAT-20260101-ci.md")
    global_response = client.patch(
        "/api/v1/agent-runner/backlog/ci-repair-global",
        json={"repo_id": "keda-main", "enabled": True},
    )
    policy_response = client.patch(
        f"/api/v1/agent-runner/backlog/prds/{encoded}/ci-policy",
        json={"repo_id": "keda-main", "value": "on"},
    )
    assert global_response.status_code == 404
    assert policy_response.status_code == 404


def test_live_route_still_reports_method_not_allowed() -> None:
    """已下线入口回 404，但仍在册的路径用错方法必须保持 405。"""
    response = client.patch("/api/v1/agent-runner/backlog/prds/demo/ci")

    assert response.status_code == 405
    assert response.headers["allow"] == "GET"


def test_api_manual_repair_idempotent(ci_environment) -> None:
    encoded = _encoded("tasks/pending/P1-FEAT-20260101-ci.md")
    first = client.post(
        f"/api/v1/agent-runner/backlog/prds/{encoded}/ci-repair",
        json={"repo_id": "keda-main"},
    )
    assert first.status_code == 200
    assert first.json()["requested"] is True
    comments_after_first = ci_environment["github"].list_issue_comments(42)
    second = client.post(
        f"/api/v1/agent-runner/backlog/prds/{encoded}/ci-repair",
        json={"repo_id": "keda-main"},
    )
    assert second.status_code == 200
    assert second.json()["requested"] is False
    assert ci_environment["github"].list_issue_comments(42) == comments_after_first
