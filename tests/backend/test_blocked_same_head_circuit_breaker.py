"""以真实 Git 和 SQLite 验证 run_once 的同提交阻塞熔断。"""

from __future__ import annotations

import json
import logging
import shlex
import sqlite3
import sys
from collections.abc import Sequence
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest

from backend.core.shared.models.agent_runner import (
    AppConfig,
    CommandResult,
    IssueSummary,
    PrePrReviewConfig,
    RunnerConfig,
    WorktreeConfig,
)
from backend.core.use_cases.agent_runner_events import format_event_marker
from backend.core.use_cases.agent_runner_lifecycle import (
    LifecycleEventType,
    record_lifecycle_terminal,
)
from backend.core.use_cases.agent_runner_orchestrate import run_once
from backend.infrastructure.persistence.console_store import SqliteConsoleStore
from backend.infrastructure.process_runner import SubprocessRunner
from tests.conftest import FakeGitHubClient
from tests.support.agent_runner import (
    confirm_legacy_workspace,
    create_commit,
    init_bare_git_repo,
    init_git_repo,
)

_REPO_ID = "recovery-fixture"
_ISSUE_NUMBER = 42
_BLOCKER = "远端沙箱拒绝访问，需要恢复账号权限"
_WORKTREE_PATH_SCRIPT = "import sys; print(sys.argv[1])"


class BlockingRemote(FakeGitHubClient):
    """仅模拟远端拒绝切换 blocked 标签，保留原 running 标签。"""

    def list_review_candidate_issues(self, labels: Sequence[str], limit: int) -> list[IssueSummary]:
        """从模拟远端的当前标签发现 Issue。"""
        candidates = [self.get_issue(number) for number in (_ISSUE_NUMBER, _ISSUE_NUMBER + 1)]
        return [issue for issue in candidates if set(labels).intersection(issue.labels)][:limit]

    def edit_issue_labels(
        self,
        issue_number: int,
        *,
        add: Sequence[str] = (),
        remove: Sequence[str] = (),
    ) -> None:
        """阻塞标签写入失败，其他操作按正常远端响应处理。"""
        if "agent/blocked" in add:
            raise RuntimeError("remote rejected blocked label")
        super().edit_issue_labels(issue_number, add=add, remove=remove)


class ReviewProcessRunner(SubprocessRunner):
    """调用真实 Git 和验证命令，仅替换审核 Agent 的外部进程输出。"""

    supports_browser_host = False
    review_calls = 0
    remove_worktree_path_on_block = False

    def run(
        self,
        command: Sequence[str],
        *,
        cwd: Path,
        check: bool = True,
        **kwargs: Any,
    ) -> CommandResult:
        """返回审核报告或交给真实进程运行器。"""
        if (
            self.remove_worktree_path_on_block
            and self.review_calls
            and tuple(command[1:3]) == ("-c", _WORKTREE_PATH_SCRIPT)
        ):
            return CommandResult(tuple(command), 0, "", "")
        if Path(command[0]).stem == "codex":
            self.review_calls += 1
            review_report = json.dumps(
                {
                    "summary": "审核发现远端环境阻塞",
                    "repairs": [
                        {
                            "title": "远端恢复",
                            "severity": "high",
                            "status": "blocked",
                            "fix": "复现远端访问失败",
                            "verification": "环境检查已执行",
                            "blocker": _BLOCKER,
                        }
                    ],
                }
            )
            return CommandResult(tuple(command), 0, review_report, "")
        return super().run(command, cwd=cwd, check=check, **kwargs)


@dataclass(frozen=True)
class RecoveryFixture:
    """真实工作树、运行账本与外部边界替身。"""

    repo: Path
    worktree: Path
    db_path: Path
    config: AppConfig
    github: BlockingRemote
    runner: ReviewProcessRunner

    def poll(self, *, targeted: bool = False) -> int:
        """通过生产 run_once 入口开启新轮询。"""
        return run_once(
            repo_path=self.repo,
            config=self.config,
            dry_run=False,
            agent="codex",
            max_issues=1,
            github_client=self.github,
            process_runner=self.runner,
            run_history_store=SqliteConsoleStore(self.db_path),
            repo_id=_REPO_ID,
            run_trigger="cli_run" if targeted else "cli_daemon",
            target_issue=_ISSUE_NUMBER if targeted else None,
            log_base=self.db_path.parent / "logs",
        )


@pytest.fixture
def recovery(tmp_path: Path) -> RecoveryFixture:
    """用独立本地远端和真实 Git worktree 构造待恢复的 running Issue。"""
    repo = init_git_repo(tmp_path / "repo")
    remote = tmp_path / "remote.git"
    init_bare_git_repo(remote)
    create_commit(repo, "base")
    runner = ReviewProcessRunner()
    runner.run(["git", "remote", "add", "origin", str(remote)], cwd=repo)
    runner.run(["git", "update-ref", "refs/remotes/origin/main", "HEAD"], cwd=repo)
    worktree = tmp_path / "issue-42"
    runner.run(["git", "worktree", "add", "-b", "issue-42", str(worktree)], cwd=repo)
    create_commit(worktree, "ready for review")
    confirm_legacy_workspace(repo, worktree, _ISSUE_NUMBER)
    with (repo / ".git/info/exclude").open("a", encoding="utf-8") as excludes:
        excludes.write("\n.agent-runner/\n.iar/agent-runner/\n")
    worktree_path_command = shlex.join(
        (
            sys.executable,
            "-c",
            _WORKTREE_PATH_SCRIPT,
            str(tmp_path / "issue-{issue_number}"),
        )
    )
    config = AppConfig(
        worktree=WorktreeConfig(path_command=worktree_path_command),
        runner=RunnerConfig(verification_commands=("git diff --check",)),
        pre_pr_review=PrePrReviewConfig(review_agent="codex"),
    )
    github = BlockingRemote()
    github.set_issue_labels(_ISSUE_NUMBER, (config.labels.running, "agent/codex"))
    return RecoveryFixture(repo, worktree, tmp_path / "console.db", config, github, runner)


def _assert_blocked_history(recovery: RecoveryFixture, expected_count: int) -> None:
    """独立读取两份持久化账本并核对最新 HEAD、运行次数与原始阻塞。"""
    store = SqliteConsoleStore(recovery.db_path)
    runs = store.list_recent_runs(repo_id=_REPO_ID)
    assert len(runs) == expected_count
    assert all(run.outcome == "blocked" and _BLOCKER in run.error_summary for run in runs)
    latest = store.get_latest_lifecycle_terminal(repo_id=_REPO_ID, issue_number=_ISSUE_NUMBER)
    assert latest is not None
    assert latest.event_type == "blocked"
    expected_head = recovery.runner.run(["git", "rev-parse", "HEAD"], cwd=recovery.worktree)
    assert json.loads(latest.detail_json)["head_sha"] == expected_head.stdout.strip()
    lifecycle_events = store.list_lifecycle_events(run_id=latest.run_id)
    assert sum(event.event_type == "blocked" for event in lifecycle_events) == expected_count


def test_same_head_blocks_three_autonomous_polls(
    recovery: RecoveryFixture,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """rv-1 远端切标签失败，同 HEAD 在后续三轮保持熔断。"""
    with caplog.at_level(logging.INFO):
        assert recovery.poll() == 1
        _assert_blocked_history(recovery, 1)
        for _ in range(3):
            assert recovery.poll() == 0
            _assert_blocked_history(recovery, 1)
    assert recovery.runner.review_calls == 1
    assert "agent/running" in recovery.github.get_issue(_ISSUE_NUMBER).labels
    assert "Failed to mark Issue #42 as agent/blocked" in caplog.text
    assert caplog.text.count("same-HEAD blocked history. Waiting") == 3


@pytest.mark.parametrize("release", ["new_head", "targeted", "remote_resolution", "new_terminal"])
def test_blocked_recovery_resumes_after_release(recovery: RecoveryFixture, release: str) -> None:
    """rv-2 同提交负控后，验证新的提交、人工信号与定向运行等恢复路径。"""
    assert recovery.poll() == 1
    assert recovery.poll() == 0
    _assert_blocked_history(recovery, 1)
    assert recovery.runner.review_calls == 1
    if release == "new_head":
        create_commit(recovery.worktree, "operator follow-up")
    elif release == "remote_resolution":
        marker = format_event_marker(phase="blocked_resolution_requested", cycle=1)
        recovery.github.comment_issue(_ISSUE_NUMBER, marker)
    elif release == "new_terminal":
        record_lifecycle_terminal(
            store=SqliteConsoleStore(recovery.db_path),
            repo_id=_REPO_ID,
            prd_path="tasks/pending/another-prd.md",
            issue_number=_ISSUE_NUMBER,
            trigger="cli_run",
            event_type=LifecycleEventType.FAILED,
            outcome="failed",
            actor="runner",
        )
    assert recovery.poll(targeted=release == "targeted") == 1
    _assert_blocked_history(recovery, 2)
    assert recovery.runner.review_calls == 2


def test_legacy_block_without_head_allows_autonomous_recovery(recovery: RecoveryFixture) -> None:
    """清空指纹作为负控，历史 blocked 事件不能触发熔断。"""
    assert recovery.poll() == 1
    with closing(sqlite3.connect(recovery.db_path)) as connection, connection:
        connection.execute(
            "UPDATE prd_lifecycle_events SET detail_json = '{}' WHERE event_type = 'blocked'"
        )
    assert recovery.poll() == 1
    _assert_blocked_history(recovery, 2)
    assert recovery.runner.review_calls == 2


def test_unreadable_head_preserves_original_block(recovery: RecoveryFixture) -> None:
    """阻塞后的工作树探测失败时，仍记录原始阻塞，并将 HEAD 写为空。"""
    recovery.runner.remove_worktree_path_on_block = True
    assert recovery.poll() == 1
    store = SqliteConsoleStore(recovery.db_path)
    terminal = store.get_latest_lifecycle_terminal(repo_id=_REPO_ID, issue_number=_ISSUE_NUMBER)
    assert terminal is not None and terminal.event_type == "blocked"
    detail = json.loads(terminal.detail_json)
    assert detail["head_sha"] is None
    assert _BLOCKER in detail["error_summary"]
    assert recovery.runner.review_calls == 1


def test_blocked_issue_does_not_hide_next_candidate(recovery: RecoveryFixture) -> None:
    """仅有一个派发名额时，队首熔断不妨碍后续 running Issue 被恢复。"""
    assert recovery.poll() == 1
    other_issue_number = _ISSUE_NUMBER + 1
    other_branch = f"issue-{other_issue_number}"
    other_worktree = recovery.worktree.with_name(other_branch)
    recovery.runner.run(
        ["git", "worktree", "add", "-b", other_branch, str(other_worktree)],
        cwd=recovery.repo,
    )
    create_commit(other_worktree, "second Issue ready for review")
    confirm_legacy_workspace(recovery.repo, other_worktree, other_issue_number)
    recovery.github.set_issue_labels(
        other_issue_number, (recovery.config.labels.running, "agent/codex")
    )

    assert recovery.poll() == 1
    store = SqliteConsoleStore(recovery.db_path)
    assert [run.issue_number for run in store.list_recent_runs(repo_id=_REPO_ID)] == [
        other_issue_number,
        _ISSUE_NUMBER,
    ]
    assert recovery.runner.review_calls == 2
