"""协作认领白名单 ``runner.claim_authors``（默认 ``@me``）的单元测试。"""

from __future__ import annotations

import json
from collections.abc import Sequence
from pathlib import Path
from unittest.mock import patch

from backend.core.shared.models.agent_runner import (
    AppConfig,
    CommandResult,
    IssueSummary,
    RunnerConfig,
)
from backend.core.use_cases.agent_runner_orchestrate import run_once
from backend.core.use_cases.agent_runner_workflow import issue_matches_claim_authors
from backend.core.use_cases.agent_runner_merge_queue import process_merge_queue
from backend.engines.agent_runner.factory_config_builder import build_app_config_from_settings
from backend.infrastructure.config.settings import AgentRunnerSettings
from backend.infrastructure.github_client import GitHubCliClient
from tests.conftest import FakeGitHubClient, FakeProcessRunner


class _AuthorAwareFakeGitHubClient(FakeGitHubClient):
    """按编号返回预置 IssueSummary（带 author / assignees）与登录身份的轻量替身。"""

    def __init__(
        self,
        *,
        authenticated_login: str | None = None,
        ready_issues: list[IssueSummary] | None = None,
        review_candidates: list[IssueSummary] | None = None,
        issues_by_number: dict[int, IssueSummary] | None = None,
    ) -> None:
        super().__init__()
        self._authenticated_login = authenticated_login
        self._ready_issues = list(ready_issues or [])
        self._review_candidates = list(review_candidates or [])
        self._issues_by_number = dict(issues_by_number or {})

    def get_authenticated_login(self) -> str | None:
        return self._authenticated_login

    def list_ready_issues(self, ready_label: str, limit: int) -> list[IssueSummary]:
        return self._ready_issues[:limit]

    def list_review_candidate_issues(self, labels: Sequence[str], limit: int) -> list[IssueSummary]:
        return self._review_candidates[:limit]

    def get_issue(self, issue_number: int) -> IssueSummary:
        if issue_number in self._issues_by_number:
            return self._issues_by_number[issue_number]
        return super().get_issue(issue_number)


def test_default_claim_authors_uses_authenticated_login_and_wildcard_allows_all() -> None:
    """默认 ``@me`` 只认领当前已登录账号发起或指派的 Issue；``*`` / 空列表放开全部。"""
    default_config = AppConfig()
    assert default_config.runner.claim_authors == ("@me",)

    client = _AuthorAwareFakeGitHubClient(authenticated_login="ZataZhang")
    own_issue = IssueSummary(
        508, "自有任务", "https://example.test/508", "", (), author="zatazhang"
    )
    delegated_issue = IssueSummary(
        504,
        "协作指派任务",
        "https://example.test/504",
        "",
        (),
        author="SevenYangCode",
        assignees=("ZataZhang",),
    )
    other_issue = IssueSummary(
        505,
        "他人私有现场任务",
        "https://example.test/505",
        "",
        (),
        author="SevenYangCode",
        assignees=("OtherDev",),
    )

    assert issue_matches_claim_authors(own_issue, default_config, github_client=client) is True
    assert (
        issue_matches_claim_authors(delegated_issue, default_config, github_client=client) is True
    )
    assert issue_matches_claim_authors(other_issue, default_config, github_client=client) is False

    # 一旦把任务指派给协作者，原发起人机器应退出不再抢单（Assignee 优先于 Author）。
    author_client = _AuthorAwareFakeGitHubClient(authenticated_login="SevenYangCode")
    assert (
        issue_matches_claim_authors(delegated_issue, default_config, github_client=author_client)
        is False
    )

    # 无登录身份的测试替身保守回退为放行，不破坏既有单测。
    anonymous_client = _AuthorAwareFakeGitHubClient(authenticated_login=None)
    assert (
        issue_matches_claim_authors(other_issue, default_config, github_client=anonymous_client)
        is True
    )

    # 显式通配或空列表允许认领全员 Issue。
    for unrestricted in (("*",), ()):
        unrestricted_config = AppConfig(runner=RunnerConfig(claim_authors=unrestricted))
        assert (
            issue_matches_claim_authors(other_issue, unrestricted_config, github_client=client)
            is True
        )


def test_config_builder_normalizes_claim_authors_and_preserves_default() -> None:
    """配置构建器默认保持 ``("@me",)``，显式配置时规范化去空白。"""
    default_app_config = build_app_config_from_settings(AgentRunnerSettings.model_validate({}))
    assert default_app_config.runner.claim_authors == ("@me",)

    settings = AgentRunnerSettings.model_validate(
        {"runner": {"claim_authors": [" @me ", "", "  ", "SevenYangCode"]}}
    )
    app_config = build_app_config_from_settings(settings)
    assert app_config.runner.claim_authors == ("@me", "SevenYangCode")


def test_github_client_parses_account_and_issue_author_assignees(tmp_path: Path) -> None:
    """``gh auth status`` 新旧格式均能解析登录账号，REST 映射同步填充 author 与 assignees。"""
    (tmp_path / ".kedacode.toml").write_text(
        '[agent_runner.repository]\ngithub_repo = "owner/repo"\n',
        encoding="utf-8",
    )
    auth_cmd = ("gh", "auth", "status", "--hostname", "github.com")
    get_cmd = ("gh", "api", "-X", "GET", "repos/owner/repo/issues/504")
    fake_runner = FakeProcessRunner(
        responses={
            auth_cmd: CommandResult(
                command=auth_cmd,
                return_code=0,
                stdout=(
                    "github.com\n"
                    "  ✓ Logged in to github.com account ZataZhang (keyring)\n"
                    "  - Active account: true\n"
                ),
                stderr="",
            ),
            get_cmd: CommandResult(
                command=get_cmd,
                return_code=0,
                stdout=json.dumps(
                    {
                        "number": 504,
                        "title": "Review 缺页",
                        "html_url": "https://github.com/owner/repo/issues/504",
                        "body": "body",
                        "state": "open",
                        "labels": [{"name": "agent/ready"}],
                        "user": {"login": "SevenYangCode"},
                        "assignees": [{"login": "ZataZhang"}],
                    }
                ),
                stderr="",
            ),
        }
    )
    github_client = GitHubCliClient(tmp_path, fake_runner)
    assert github_client.get_authenticated_login() == "ZataZhang"

    summary = github_client.get_issue(504)
    assert summary.author == "SevenYangCode"
    assert summary.assignees == ("ZataZhang",)


def test_run_once_defaults_to_own_issues_but_allows_explicit_target(
    tmp_path: Path,
) -> None:
    """默认 ``@me`` 下自动队列只领自己发起/指派的任务；显式 ``--issue`` 定向不受限制。"""
    other_issue = IssueSummary(
        504,
        "他人发起任务",
        "https://example.test/504",
        "",
        ("agent/ready",),
        author="SevenYangCode",
    )
    own_issue = IssueSummary(
        508,
        "本人发起任务",
        "https://example.test/508",
        "",
        ("agent/ready",),
        author="ZataZhang",
    )
    config = AppConfig()

    fake_runner = FakeProcessRunner(
        responses={("git", "remote"): CommandResult(("git", "remote"), 0, "origin\n", "")}
    )

    # 自动队列模式：仅处理当前已登录账号 ZataZhang 的 #508，跳过 SevenYangCode 的 #504。
    auto_client = _AuthorAwareFakeGitHubClient(
        authenticated_login="ZataZhang",
        ready_issues=[other_issue, own_issue],
    )
    processed_auto: list[int] = []

    def _record_processed(routed_item: tuple[IssueSummary, str], *, routing: object) -> int:
        processed_auto.append(routed_item[0].number)
        return 0

    with patch(
        "backend.core.use_cases.agent_runner_orchestration_queue_pass._process_routed_issue",
        side_effect=_record_processed,
    ):
        exit_code = run_once(
            repo_path=tmp_path,
            config=config,
            dry_run=False,
            agent="auto",
            max_issues=5,
            github_client=auto_client,
            process_runner=fake_runner,
        )
    assert exit_code == 0
    assert processed_auto == [508]

    # 显式定向模式：人点名 --issue 504 仍放行处理。
    targeted_client = _AuthorAwareFakeGitHubClient(
        authenticated_login="ZataZhang",
        issues_by_number={504: other_issue},
    )
    processed_targeted: list[int] = []

    def _record_targeted(routed_item: tuple[IssueSummary, str], *, routing: object) -> int:
        processed_targeted.append(routed_item[0].number)
        return 0

    with patch(
        "backend.core.use_cases.agent_runner_orchestration_queue_pass._process_routed_issue",
        side_effect=_record_targeted,
    ):
        targeted_exit_code = run_once(
            repo_path=tmp_path,
            config=config,
            dry_run=False,
            agent="auto",
            max_issues=5,
            github_client=targeted_client,
            process_runner=fake_runner,
            target_issue=504,
        )
    assert targeted_exit_code == 0
    assert processed_targeted == [504]


def test_merge_queue_defaults_to_own_issues_via_at_me(tmp_path: Path) -> None:
    """主 daemon 合并队列默认 ``@me`` 同样跳过他人未指派任务。"""
    other_issue = IssueSummary(
        504,
        "他人任务",
        "https://example.test/504",
        "",
        ("agent/automated-review-passed",),
        author="SevenYangCode",
    )
    fake_client = _AuthorAwareFakeGitHubClient(
        authenticated_login="ZataZhang",
        issues_by_number={504: other_issue},
    )
    fake_client.list_issues_by_label = lambda *_args, **_kwargs: [other_issue]

    exit_code, outcomes = process_merge_queue(
        repo_path=tmp_path,
        config=AppConfig(),
        supervisor_agent="auto",
        github_client=fake_client,
        process_runner=FakeProcessRunner(),
    )

    assert exit_code == 0
    assert outcomes == []
    assert not any(call["method"] == "comment_issue" for call in fake_client.calls)
