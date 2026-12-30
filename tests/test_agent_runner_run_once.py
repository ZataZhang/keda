"""Tests for the ``run_once`` issue lifecycle.

Covers dry runs, remote preflight, success and failure label transitions,
the no-new-commits guard, and the PRD archive step that must land before
the commit."""

from __future__ import annotations

from tests.support.agent_runner import confirm_legacy_workspace

import logging
from pathlib import Path

import pytest

from backend.core.shared.models.agent_runner import (
    AppConfig,
    CommandResult,
    IssueSummary,
    PullRequestContext,
    RunnerConfig,
    WorktreeConfig,
)
from tests.conftest import FakeGitHubClient, FakeProcessRunner
from tests.support.agent_runner import (
    config_with_review_disabled,
    default_worktree_path_response,
    git_remote_command,
    git_remote_result,
    make_prd_issue,
    make_ready_issue,
    worktree_path_response,
    write_commit_request,
    write_complete_prd,
    write_incomplete_prd,
)


def test_run_once_dry_run() -> None:
    """Dry-run should list ready work without mutating labels."""
    fake_client = FakeGitHubClient()
    fake_client.list_ready_issues = lambda ready_label, limit: [
        IssueSummary(
            number=123,
            title="Example",
            url="https://github.com/example/repo/issues/123",
            body="PRD path: `tasks/example.md`",
            labels=("agent/ready", "agent/codex"),
        )
    ]
    fake_runner = FakeProcessRunner()
    config = AppConfig()

    from backend.core.use_cases.agent_runner_orchestrate import run_once

    exit_code = run_once(
        repo_path=Path("."),
        config=config,
        dry_run=True,
        agent="auto",
        max_issues=1,
        github_client=fake_client,
        process_runner=fake_runner,
    )

    assert exit_code == 0
    edit_calls = [c for c in fake_client.calls if c["method"] == "edit_issue_labels"]
    assert len(edit_calls) == 0


def test_run_once_preflight_rejects_missing_configured_remote(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """run_once should fail before claiming work when configured remote is absent."""
    fake_client = FakeGitHubClient()
    fake_runner = FakeProcessRunner(
        responses={
            git_remote_command(): git_remote_result("zata"),
        }
    )
    caplog.set_level(logging.ERROR, logger="backend.core.use_cases.run_agent_once")

    from backend.core.use_cases.agent_runner_orchestrate import run_once

    exit_code = run_once(
        repo_path=Path("."),
        config=AppConfig(),
        dry_run=False,
        agent="auto",
        max_issues=1,
        github_client=fake_client,
        process_runner=fake_runner,
    )

    assert exit_code == 1
    assert fake_client.calls == []
    assert fake_runner.calls == [["git", "remote"]]
    assert "Configured git remote 'origin' does not exist" in caplog.text
    assert "Available remotes: zata" in caplog.text


def test_run_once_no_new_commits_fails(tmp_path: Path) -> None:
    """run_once should fail when the agent produces no new commits."""
    confirm_legacy_workspace(tmp_path, tmp_path, 123)
    fake_client = FakeGitHubClient()
    issue = make_ready_issue()
    fake_client.list_ready_issues = lambda ready_label, limit: [issue]

    fake_runner = FakeProcessRunner(
        responses={
            **default_worktree_path_response(issue.number),
            ("git", "rev-parse", "HEAD"): CommandResult(
                command=("git", "rev-parse", "HEAD"),
                return_code=0,
                stdout="same-sha\n",
                stderr="",
            ),
            ("git", "status", "--porcelain"): CommandResult(
                command=("git", "status", "--porcelain"),
                return_code=0,
                stdout="",
                stderr="",
            ),
            git_remote_command(): git_remote_result("origin"),
        }
    )
    config = AppConfig(runner=RunnerConfig(recovery_retry_delay_seconds=0))

    branch_command = ("git", "branch", "--show-current")
    fake_runner.responses[branch_command] = CommandResult(branch_command, 0, "issue-123\n", "")

    from backend.core.use_cases.agent_runner_orchestrate import run_once

    exit_code = run_once(
        repo_path=tmp_path,
        config=config,
        dry_run=False,
        agent="auto",
        max_issues=1,
        github_client=fake_client,
        process_runner=fake_runner,
    )

    assert exit_code == 1
    failed_calls = [
        c
        for c in fake_client.calls
        if c["method"] == "edit_issue_labels" and config.labels.failed in c.get("add", [])
    ]
    assert len(failed_calls) == 1
    history_comment_calls = [
        c
        for c in fake_client.calls
        if c["method"] == "comment_issue" and "<!-- kc:attempt-history -->" in c.get("body", "")
    ]
    assert len(history_comment_calls) >= 1
    # 耗尽时 Issue 上有三类评论：实时的 attempt 历史、交接记录、以及既有的失败报告。
    # 交接记录会原样引用门禁报告文本，因此按 marker 排除它，才能继续数"失败报告只有一
    # 条"这件事。数量用 >=1 而非 ==1：agent fallback 阶梯会为每个候选 agent 各耗尽一次
    # （默认 max_agent_switches=2 → 3 个候选），每轮的 checkpoint SHA 与进度都不同，所以
    # 一份记录对应一次真实快照；下一轮按 latest-wins 只读最近一条。
    handoff_comment_calls = [
        c
        for c in fake_client.calls
        if c["method"] == "comment_issue" and "kc:failure-context" in c.get("body", "")
    ]
    assert len(handoff_comment_calls) >= 1
    failure_comment_calls = [
        c
        for c in fake_client.calls
        if c["method"] == "comment_issue"
        and "no git commits" in c.get("body", "")
        and "<!-- kc:attempt-history -->" not in c.get("body", "")
        and "kc:failure-context" not in c.get("body", "")
    ]
    assert len(failure_comment_calls) == 1


def _workflow_store(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    from backend.core.use_cases import agent_runner_factory
    from backend.infrastructure.persistence.console_store_workflows import SqliteWorkflowRunStore

    store = SqliteWorkflowRunStore(tmp_path / "workflows.db")
    monkeypatch.setattr(agent_runner_factory, "create_workflow_run_store", lambda: store)
    return store


def test_run_once_success(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """run_once should succeed through pre-PR review and supervisor approval."""
    store = _workflow_store(tmp_path, monkeypatch)
    fake_client = FakeGitHubClient()
    issue = make_ready_issue()
    fake_client.list_ready_issues = lambda ready_label, limit: [issue]
    fake_client._pr_contexts["issue-123"] = PullRequestContext(
        pr_url="https://github.com/example/repo/pull/1",
        branch="issue-123",
        head_sha="after-sha",
        base_sha="before-sha",
        number=1,
    )
    worktree_path = tmp_path / "issue-123"
    worktree_path.mkdir()
    confirm_legacy_workspace(tmp_path, worktree_path, 123)

    class _SuccessRunner(FakeProcessRunner):
        def __init__(self) -> None:
            super().__init__()
            self._sha_calls = 0
            self._agent_calls = 0

        def run(
            self,
            command,
            *,
            cwd,
            check=True,
            timeout=None,
            inactivity_timeout=None,
            capture_output=True,
            label=None,
            output_protocol=None,
        ):
            command_tuple = tuple(command)
            self.calls.append(list(command))
            if command_tuple == ("git", "rev-parse", "HEAD"):
                self._sha_calls += 1
                sha = "after-sha" if self._sha_calls > 1 else "before-sha"
                return CommandResult(
                    command=command_tuple, return_code=0, stdout=f"{sha}\n", stderr=""
                )
            if command_tuple[:1] == ("codex",):
                self._agent_calls += 1
                # Agent 1: implementation, Agent 2: pre-PR review, Agent 3: supervisor
                if self._agent_calls == 2:
                    return CommandResult(
                        command=command_tuple,
                        return_code=0,
                        stdout='{"verdict": "approved", "summary": "LGTM"}'
                        if capture_output
                        else "",
                        stderr="",
                    )
                if self._agent_calls == 3:
                    return CommandResult(
                        command=command_tuple,
                        return_code=0,
                        stdout=('{"action": "approve_for_human_review", "summary": "LGTM"}')
                        if capture_output
                        else "",
                        stderr="",
                    )
                return CommandResult(command=command_tuple, return_code=0, stdout="", stderr="")
            if command_tuple in self.responses:
                result = self.responses[command_tuple]
                if check and result.return_code != 0:
                    raise RuntimeError(f"Command failed: {command}")
                return result
            return CommandResult(command=command_tuple, return_code=0, stdout="", stderr="")

    fake_runner = _SuccessRunner()
    path_command, path_result = worktree_path_response(worktree_path)
    fake_runner.responses = {
        path_command: path_result,
        ("git", "status", "--porcelain"): CommandResult(
            command=("git", "status", "--porcelain"),
            return_code=0,
            stdout="",
            stderr="",
        ),
        ("git", "branch", "--show-current"): CommandResult(
            command=("git", "branch", "--show-current"),
            return_code=0,
            stdout="issue-123\n",
            stderr="",
        ),
        git_remote_command(): git_remote_result("origin"),
    }
    config = AppConfig(worktree=WorktreeConfig(path_command=f"echo {worktree_path}"))

    from backend.core.use_cases.agent_runner_orchestrate import run_once

    exit_code = run_once(
        repo_path=tmp_path,
        config=config,
        dry_run=False,
        agent="auto",
        max_issues=1,
        github_client=fake_client,
        process_runner=fake_runner,
    )

    assert exit_code == 0
    # Labels: ready -> running -> supervising -> review
    runs = {run.workflow_id: run for run in store.list_runs()}
    assert set(runs) == {"delivery", "commit-stages", "publication", "pr-supervision"}
    delivery = runs["delivery"]
    assert delivery.issue_number == issue.number
    assert delivery.selection_source == "builtin_default"
    assert not store.list_active_runs(delivery.repository_id)
    for child in ("commit-stages", "publication", "pr-supervision"):
        assert runs[child].issue_number is None
        assert runs[child].repository_id == delivery.repository_id
        assert runs[child].trigger_inputs["parent_run_id"] == delivery.run_id
    for graph, path in {
        "delivery": ["claim", "prepare", "reuse", "implement", "publish", "supervise"],
        "pr-supervision": ["handoff", "supervisor"],
        "commit-stages": ["prepare", "implement", "check", "prd", "evidence", "commit", "verifier"],
        "publication": ["push", "review", "final_verify", "publish"],
    }.items():
        steps = store.list_executions(runs[graph].run_id)
        assert [step.node_id for step in steps] == path
        if graph == "commit-stages":
            stages = {step.node_id: step for step in steps}
            assert all(step.inputs["issue_number"] == issue.number for step in steps)
            assert all(step.outputs["decision"] == step.result for step in steps)
            assert stages["implement"].inputs["phase"] == "implementation"
            assert stages["implement"].outputs["exit_code"] == 0
            assert stages["commit"].outputs["commit_sha"] == "after-sha"
            assert stages["verifier"].inputs["commit_sha"] == "after-sha"
            assert stages["verifier"].inputs["recovery_attempt"] == 0
            assert "body" not in stages["verifier"].inputs
        if graph == "publication":
            assert steps[0].outputs["pushed_sha"] == "after-sha"
            assert steps[-1].outputs["publication_status"] == "published"

    label_calls = [c for c in fake_client.calls if c["method"] == "edit_issue_labels"]
    added_labels = [label for c in label_calls for label in c.get("add", [])]
    assert config.labels.review in added_labels
    assert config.labels.supervising in added_labels
    pr_calls = [c for c in fake_client.calls if c["method"] == "create_draft_pr"]
    assert len(pr_calls) == 1
    comment_calls = [c for c in fake_client.calls if c["method"] == "comment_issue"]
    bodies = [c["body"] for c in comment_calls]
    assert any("Implementation Complete" in b for b in bodies)
    assert any("Pre-PR Review" in b for b in bodies)
    assert any("Draft PR Created" in b for b in bodies)
    assert any("Post-PR Supervisor" in b for b in bodies)


def test_run_once_failure_removes_supervising_label(tmp_path: Path) -> None:
    """Failure after Draft PR creation should not leave supervising with failed."""
    fake_client = FakeGitHubClient()
    issue = make_ready_issue()
    fake_client.list_ready_issues = lambda ready_label, limit: [issue]
    fake_client._pr_contexts["issue-123"] = PullRequestContext(
        pr_url="https://github.com/example/repo/pull/1",
        branch="issue-123",
        head_sha="after-sha",
        base_sha="before-sha",
        number=1,
    )
    worktree_path = tmp_path / "issue-123"
    worktree_path.mkdir()
    confirm_legacy_workspace(tmp_path, worktree_path, 123)

    class _SupervisorFailureRunner(FakeProcessRunner):
        def __init__(self) -> None:
            super().__init__()
            self._sha_calls = 0
            self._agent_calls = 0

        def run(
            self,
            command,
            *,
            cwd,
            check=True,
            timeout=None,
            inactivity_timeout=None,
            capture_output=True,
            label=None,
            output_protocol=None,
        ):
            command_tuple = tuple(command)
            self.calls.append(list(command))
            if command_tuple == ("git", "rev-parse", "HEAD"):
                self._sha_calls += 1
                sha = "after-sha" if self._sha_calls > 1 else "before-sha"
                return CommandResult(
                    command=command_tuple, return_code=0, stdout=f"{sha}\n", stderr=""
                )
            if command_tuple[:1] == ("codex",):
                self._agent_calls += 1
                if self._agent_calls == 2:
                    return CommandResult(
                        command=command_tuple,
                        return_code=0,
                        stdout='{"verdict": "approved", "summary": "LGTM"}',
                        stderr="",
                    )
                if self._agent_calls == 3:
                    raise RuntimeError("supervisor crashed")
                return CommandResult(command=command_tuple, return_code=0, stdout="", stderr="")
            if command_tuple in self.responses:
                result = self.responses[command_tuple]
                if check and result.return_code != 0:
                    raise RuntimeError(f"Command failed: {command}")
                return result
            return CommandResult(command=command_tuple, return_code=0, stdout="", stderr="")

    fake_runner = _SupervisorFailureRunner()
    path_command, path_result = worktree_path_response(worktree_path)
    fake_runner.responses = {
        path_command: path_result,
        ("git", "status", "--porcelain"): CommandResult(
            command=("git", "status", "--porcelain"),
            return_code=0,
            stdout="",
            stderr="",
        ),
        ("git", "branch", "--show-current"): CommandResult(
            command=("git", "branch", "--show-current"),
            return_code=0,
            stdout="issue-123\n",
            stderr="",
        ),
        git_remote_command(): git_remote_result("origin"),
    }
    config = AppConfig(worktree=WorktreeConfig(path_command=f"echo {worktree_path}"))

    from backend.core.use_cases.agent_runner_orchestrate import run_once

    exit_code = run_once(
        repo_path=tmp_path,
        config=config,
        dry_run=False,
        agent="auto",
        max_issues=1,
        github_client=fake_client,
        process_runner=fake_runner,
    )

    assert exit_code == 1
    failed_calls = [
        call
        for call in fake_client.calls
        if call["method"] == "edit_issue_labels" and config.labels.failed in call.get("add", [])
    ]
    assert len(failed_calls) == 1
    assert config.labels.supervising in failed_calls[0]["remove"]
    assert config.labels.agent_labels["codex"] not in failed_calls[0]["remove"]
    # After failure the Issue should be left with exactly one workflow label.
    final_labels = set(fake_client._issue_labels[issue.number])
    workflow_labels = {
        config.labels.ready,
        config.labels.running,
        config.labels.supervising,
        config.labels.review,
        config.labels.failed,
        config.labels.blocked,
    }
    assert final_labels.intersection(workflow_labels) == {config.labels.failed}


def _claim_responses(worktree_path: Path):
    """模拟目标分支与 Git 对象库，先于执行器写入固定 PRD 文本。"""
    sha = "a" * 40
    relative = "tasks/pending/example.md"
    outputs = {
        ("git", "rev-parse", "--verify", "--quiet", "refs/remotes/origin/main"): sha,
        ("git", "--no-replace-objects", "merge-base", "--", "before-sha", sha): sha,
        ("git", "--no-replace-objects", "merge-base", "--", "after-sha", sha): sha,
        ("git", "show", f"{sha}:{relative}"): (worktree_path / relative).read_text(
            encoding="utf-8"
        ),
        ("git", "status", "--porcelain", "-z"): " M file.txt\0",
    }
    return {command: CommandResult(command, 0, output, "") for command, output in outputs.items()}


def test_run_once_git_mv_prd_before_commit(tmp_path: Path) -> None:
    """run_once should git mv a complete pending PRD before staging and committing."""
    fake_client = FakeGitHubClient()
    issue = make_prd_issue("tasks/pending/example.md")
    # 认领后读取真实正文，队列快照与 fresh API 的 PRD anchor 保持一致。
    fake_client.set_issue_body(issue.number, issue.body)
    fake_client.list_ready_issues = lambda ready_label, limit: [issue]
    worktree_path = tmp_path / "issue-123"
    worktree_path.mkdir()
    write_commit_request(worktree_path, "agent: implement example")
    write_complete_prd(worktree_path, "tasks/pending/example.md")
    (worktree_path / "tasks" / "archive").mkdir(parents=True, exist_ok=True)
    src_file = worktree_path / "src" / "file.py"
    src_file.parent.mkdir(parents=True, exist_ok=True)
    src_file.write_text("# code\n", encoding="utf-8")

    class _PrdSuccessRunner(FakeProcessRunner):
        def __init__(self) -> None:
            super().__init__()
            self._sha_calls = 0
            self._mv_done = False
            self._commit_done = False

        def run(
            self,
            command,
            *,
            cwd,
            check=True,
            timeout=None,
            inactivity_timeout=None,
            capture_output=True,
            label=None,
            output_protocol=None,
        ):
            command_tuple = tuple(command)
            if command_tuple == ("git", "rev-parse", "HEAD"):
                self.calls.append(list(command))
                self._sha_calls += 1
                sha = "after-sha" if self._sha_calls > 1 else "before-sha"
                return CommandResult(
                    command=command_tuple,
                    return_code=0,
                    stdout=f"{sha}\n",
                    stderr="",
                )
            if command_tuple == ("git", "status", "--porcelain"):
                self.calls.append(list(command))
                status_stdout = (
                    " M src/file.py\n?? .agent-runner/commit-request.json\n"
                    if not self._mv_done
                    else " M src/file.py\nR  tasks/pending/example.md -> tasks/archive/example.md\n"
                    if not self._commit_done
                    else ""
                )
                return CommandResult(
                    command=command_tuple,
                    return_code=0,
                    stdout=status_stdout,
                    stderr="",
                )
            if command_tuple[:2] == ("git", "commit"):
                self._commit_done = True
            if command_tuple == (
                "git",
                "mv",
                "tasks/pending/example.md",
                "tasks/archive/example.md",
            ):
                self._mv_done = True
                self.calls.append(list(command))
                pending_path = Path(cwd) / "tasks" / "pending" / "example.md"
                archive_path = Path(cwd) / "tasks" / "archive" / "example.md"
                if pending_path.exists():
                    archive_path.parent.mkdir(parents=True, exist_ok=True)
                    pending_path.rename(archive_path)
                return CommandResult(command=command_tuple, return_code=0, stdout="", stderr="")
            return super().run(
                command,
                cwd=cwd,
                check=check,
                timeout=timeout,
                capture_output=capture_output,
                label=label,
            )

    fake_runner = _PrdSuccessRunner()
    path_command, path_result = worktree_path_response(worktree_path)
    fake_runner.responses = {
        **_claim_responses(worktree_path),
        path_command: path_result,
        ("git", "branch", "--show-current"): CommandResult(
            command=("git", "branch", "--show-current"),
            return_code=0,
            stdout="issue-123\n",
            stderr="",
        ),
        git_remote_command(): git_remote_result("origin"),
    }
    config = config_with_review_disabled(worktree_path, "npm test")

    from backend.core.use_cases.run_agent_once import run_once

    exit_code = run_once(
        repo_path=tmp_path,
        config=config,
        dry_run=False,
        agent="auto",
        max_issues=1,
        github_client=fake_client,
        process_runner=fake_runner,
    )

    assert exit_code == 0
    commands = [tuple(command) for command in fake_runner.calls]
    mv_index = commands.index(("git", "mv", "tasks/pending/example.md", "tasks/archive/example.md"))
    add_index = commands.index(("git", "add", "-A"))
    commit_index = commands.index(("git", "commit", "-m", "agent: implement example"))
    assert mv_index < add_index < commit_index
    pr_calls = [c for c in fake_client.calls if c["method"] == "create_draft_pr"]
    assert len(pr_calls) == 1


def test_run_once_recovers_after_prd_delivery_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """run_once should recover when the pending PRD checklist is initially incomplete."""
    store = _workflow_store(tmp_path, monkeypatch)
    fake_client = FakeGitHubClient()
    issue = make_prd_issue("tasks/pending/example.md")
    # 认领后读取真实正文，队列快照与 fresh API 的 PRD anchor 保持一致。
    fake_client.set_issue_body(issue.number, issue.body)
    fake_client.list_ready_issues = lambda ready_label, limit: [issue]
    worktree_path = tmp_path / "issue-123"
    worktree_path.mkdir()
    write_incomplete_prd(worktree_path, "tasks/pending/example.md")
    (worktree_path / "tasks" / "archive").mkdir(parents=True, exist_ok=True)

    class _PrdRecoveryRunner(FakeProcessRunner):
        def __init__(self) -> None:
            super().__init__()
            self._sha_calls = 0
            self._agent_calls = 0
            self._committed = False

        def run(
            self,
            command,
            *,
            cwd,
            check=True,
            timeout=None,
            inactivity_timeout=None,
            capture_output=True,
            label=None,
            output_protocol=None,
        ):
            command_tuple = tuple(command)
            self.calls.append(list(command))
            if command_tuple in self.responses:
                result = self.responses[command_tuple]
                if check and result.return_code != 0:
                    raise RuntimeError(f"Command failed: {command}")
                return result
            if command_tuple[:1] == ("codex",):
                prompt = command_tuple[-1]
                if prompt.startswith("只读核实交付物"):
                    assert "read-only" in command_tuple
                    return CommandResult(command_tuple, 0, "file.txt", "")
                self._agent_calls += 1
                (worktree_path / "file.txt").write_text("实现产物", encoding="utf-8")
                if "Recovery attempt: 1/2" in prompt:
                    assert "PRD delivery check failed" in prompt
                    assert "unchecked items" in prompt
                    write_commit_request(worktree_path, "agent: recovered fix")
                    write_complete_prd(worktree_path, "tasks/pending/example.md")
                    recovery_prd_path = worktree_path / "tasks/pending/example.md"
                    recovery_prd_path.write_text(
                        recovery_prd_path.read_text(encoding="utf-8")
                        + "\n## Change Log\n\n"
                        + "### 2026-07-14 · Recovery update\n"
                        + "- 类型：验收状态更新\n"
                        + "- 原文：验收项未完成\n"
                        + "- 变更后：验收项已完成\n"
                        + "- 原因：已执行缺失验证\n"
                        + "- 影响：交付状态更新\n"
                        + "- 审核：runner 门禁待验证\n",
                        encoding="utf-8",
                    )
                return CommandResult(command_tuple, 0, "", "")
            if command_tuple == ("git", "rev-parse", "HEAD"):
                self._sha_calls += 1
                sha = "after-sha" if self._sha_calls > 1 else "before-sha"
                return CommandResult(command_tuple, 0, f"{sha}\n", "")
            if command_tuple == ("git", "branch", "--show-current"):
                return CommandResult(command_tuple, 0, "issue-123\n", "")
            if command_tuple == ("git", "status", "--porcelain"):
                stdout = "" if self._committed else " M file.txt\n"
                return CommandResult(command_tuple, 0, stdout, "")
            if command_tuple == ("git", "commit", "-m", "agent: recovered fix"):
                self._committed = True
                return CommandResult(command_tuple, 0, "", "")
            if command_tuple == (
                "git",
                "mv",
                "tasks/pending/example.md",
                "tasks/archive/example.md",
            ):
                pending_path = Path(cwd) / "tasks" / "pending" / "example.md"
                archive_path = Path(cwd) / "tasks" / "archive" / "example.md"
                if pending_path.exists():
                    archive_path.parent.mkdir(parents=True, exist_ok=True)
                    pending_path.rename(archive_path)
                return CommandResult(command_tuple, 0, "", "")
            return CommandResult(command_tuple, 0, "", "")

    fake_runner = _PrdRecoveryRunner()
    path_command, path_result = worktree_path_response(worktree_path)
    fake_runner.responses = {
        **_claim_responses(worktree_path),
        path_command: path_result,
        git_remote_command(): git_remote_result("origin"),
    }
    config = config_with_review_disabled(worktree_path)

    from backend.core.use_cases.run_agent_once import run_once

    exit_code = run_once(
        repo_path=tmp_path,
        config=config,
        dry_run=False,
        agent="auto",
        max_issues=1,
        github_client=fake_client,
        process_runner=fake_runner,
    )

    assert exit_code == 0
    commands = [tuple(command) for command in fake_runner.calls]
    agent_commands = [command for command in commands if command[:1] == ("codex",)]
    commit_run = next(run for run in store.list_runs() if run.workflow_id == "commit-stages")
    steps = store.list_executions(commit_run.run_id)
    initial, repair = [step for step in steps if step.node_id == "implement"]
    failed, passed = [step for step in steps if step.node_id == "prd"]
    assert initial.inputs["recovery_attempt"] == 0
    assert repair.inputs["recovery_attempt"] == 1
    assert repair.inputs["phase"] == "fix"
    assert repair.inputs["failure_type"] == failed.outputs["failure_type"]
    assert failed.outputs["decision"] == "retry"
    assert "failure_type" not in passed.outputs
    # 实现 → 收尾（本桩不修任何东西，门禁重跑仍红）→ 完整 recovery。
    assert len(agent_commands) == 6
    assert all(command[-1].startswith("只读核实交付物") for command in agent_commands[1::2])
    assert "Finish the delivery closeout" in agent_commands[2][-1]
    assert "Recovery attempt: 1/2" in agent_commands[4][-1]
    mv_index = commands.index(("git", "mv", "tasks/pending/example.md", "tasks/archive/example.md"))
    add_index = commands.index(("git", "add", "-A"))
    commit_index = commands.index(("git", "commit", "-m", "agent: recovered fix"))
    assert mv_index < add_index < commit_index
    failed_calls = [
        c
        for c in fake_client.calls
        if c["method"] == "edit_issue_labels" and config.labels.failed in c.get("add", [])
    ]
    assert len(failed_calls) == 0


def test_attempt_phase_timer_accumulates_and_orders_by_cost() -> None:
    """同一阶段多次进入要累加，快照按耗时降序。

    attempt 历史只摊耗时最大的前几个阶段，顺序错了就会摊错——"卡了很久"依然
    定位不到环节。
    """
    import time

    from backend.core.use_cases.run_agent_once import AttemptPhaseTimer

    timer = AttemptPhaseTimer()
    with timer.measure("verification"):
        time.sleep(0.03)
    with timer.measure("agent"):
        time.sleep(0.01)
    with timer.measure("verification"):
        time.sleep(0.03)

    snapshot = timer.snapshot()

    assert [phase.name for phase in snapshot] == ["verification", "agent"]
    assert snapshot[0].seconds > snapshot[1].seconds
    assert snapshot[0].seconds >= 0.06


def test_attempt_phase_timer_records_even_when_phase_raises() -> None:
    """阶段内抛异常也必须记时——失败的阶段往往正是慢的那个。"""
    import contextlib
    import time

    from backend.core.use_cases.run_agent_once import AttemptPhaseTimer

    timer = AttemptPhaseTimer()
    with contextlib.suppress(RuntimeError), timer.measure("rv_reexec"):
        time.sleep(0.02)
        raise RuntimeError("command timed out")

    snapshot = timer.snapshot()

    assert [phase.name for phase in snapshot] == ["rv_reexec"]
    assert snapshot[0].seconds >= 0.02


def test_run_once_passes_prd_baseline_to_change_log_gate(tmp_path: Path) -> None:
    """执行循环必须把 PRD baseline 透传给交付门禁，否则 Change Log 校验形同虚设。

    这条守的是"接线"而不是"判定"：``_validate_prd_change_log`` 自身的分支由
    ``tests/test_agent_runner_prd_delivery.py`` 直接覆盖，但那些测试是自己传
    ``prd_baseline_content=`` 调用门禁的，切断执行循环里的 baseline 读取它们
    照样全绿。这里让 Agent 在第一轮改 PRD 却不写 Change Log，只有 baseline 真
    的被透传，门禁才会打回并触发第二轮。
    """
    fake_client = FakeGitHubClient()
    issue = make_prd_issue("tasks/pending/example.md")
    # 认领后读取真实正文，队列快照与 fresh API 的 PRD anchor 保持一致。
    fake_client.set_issue_body(issue.number, issue.body)
    fake_client.list_ready_issues = lambda ready_label, limit: [issue]
    worktree_path = tmp_path / "issue-123"
    worktree_path.mkdir()
    # 基线：验收清单已全勾且无 Change Log 章节——清单门禁不会拦，只有 Change
    # Log 门禁可能触发，从而把失败原因唯一化。
    write_complete_prd(worktree_path, "tasks/pending/example.md")
    (worktree_path / "tasks" / "archive").mkdir(parents=True, exist_ok=True)
    prd_path = worktree_path / "tasks" / "pending" / "example.md"

    class _BaselinePassThroughRunner(FakeProcessRunner):
        def __init__(self) -> None:
            super().__init__()
            self._sha_calls = 0
            self._committed = False
            self.agent_prompts: list[str] = []

        def run(
            self,
            command,
            *,
            cwd,
            check=True,
            timeout=None,
            inactivity_timeout=None,
            capture_output=True,
            label=None,
            output_protocol=None,
        ):
            command_tuple = tuple(command)
            self.calls.append(list(command))
            if command_tuple in self.responses:
                result = self.responses[command_tuple]
                if check and result.return_code != 0:
                    raise RuntimeError(f"Command failed: {command}")
                return result
            if command_tuple[:1] == ("codex",):
                prompt = command_tuple[-1]
                self.agent_prompts.append(prompt)
                write_commit_request(worktree_path, "agent: prd edit")
                if "Recovery attempt: 1/2" in prompt:
                    # 第二轮：补上结构化 Change Log 条目，门禁应放行。
                    prd_path.write_text(
                        prd_path.read_text(encoding="utf-8")
                        + "\n## Change Log\n\n"
                        + "### 2026-08-24 · 补记需求演进\n"
                        + "- 类型：实现说明补充\n"
                        + "- 原文：无实现说明\n"
                        + "- 变更后：补充实现说明段落\n"
                        + "- 原因：实现中发现需要说明取舍\n"
                        + "- 影响：不改变验收范围\n"
                        + "- 审核：runner 门禁校验\n",
                        encoding="utf-8",
                    )
                else:
                    # 第一轮：改了 PRD 正文但不写 Change Log。
                    prd_path.write_text(
                        prd_path.read_text(encoding="utf-8") + "\n实现中补充的说明段落。\n",
                        encoding="utf-8",
                    )
                return CommandResult(command_tuple, 0, "", "")
            if command_tuple == ("git", "rev-parse", "HEAD"):
                self._sha_calls += 1
                sha = "after-sha" if self._sha_calls > 1 else "before-sha"
                return CommandResult(command_tuple, 0, f"{sha}\n", "")
            if command_tuple == ("git", "branch", "--show-current"):
                return CommandResult(command_tuple, 0, "issue-123\n", "")
            if command_tuple == ("git", "status", "--porcelain"):
                stdout = "" if self._committed else " M file.txt\n"
                return CommandResult(command_tuple, 0, stdout, "")
            if command_tuple == ("git", "commit", "-m", "agent: prd edit"):
                self._committed = True
                return CommandResult(command_tuple, 0, "", "")
            if command_tuple == (
                "git",
                "mv",
                "tasks/pending/example.md",
                "tasks/archive/example.md",
            ):
                pending_path = Path(cwd) / "tasks" / "pending" / "example.md"
                archive_path = Path(cwd) / "tasks" / "archive" / "example.md"
                if pending_path.exists():
                    archive_path.parent.mkdir(parents=True, exist_ok=True)
                    pending_path.rename(archive_path)
                return CommandResult(command_tuple, 0, "", "")
            return CommandResult(command_tuple, 0, "", "")

    fake_runner = _BaselinePassThroughRunner()
    path_command, path_result = worktree_path_response(worktree_path)
    fake_runner.responses = {
        **_claim_responses(worktree_path),
        path_command: path_result,
        git_remote_command(): git_remote_result("origin"),
    }
    config = config_with_review_disabled(worktree_path)

    from backend.core.use_cases.run_agent_once import run_once

    exit_code = run_once(
        repo_path=tmp_path,
        config=config,
        dry_run=False,
        agent="auto",
        max_issues=1,
        github_client=fake_client,
        process_runner=fake_runner,
    )

    assert exit_code == 0
    # baseline 被切断时第一轮就会通过门禁，只会有 1 次 Agent 调用。
    # 实现 → 收尾（同样只改正文不写 Change Log，门禁重跑仍红）→ 完整 recovery。
    assert len(fake_runner.agent_prompts) == 3
    assert "Finish the delivery closeout" in fake_runner.agent_prompts[1]
    recovery_prompt = fake_runner.agent_prompts[2]
    assert "PRD delivery check failed" in recovery_prompt
    assert "Change Log" in recovery_prompt


def test_ready_queue_skips_human_controlled_issues() -> None:
    """真实轮询入口中接管任务不占用就绪名额，交还后可再次被发现。"""
    from backend.core.shared.models.pass_activity import PassActivity
    from backend.core.use_cases.agent_runner_orchestrate import run_once

    github = FakeGitHubClient()
    github.list_ready_issues = lambda ready_label, limit: [
        github.get_issue(42),
        github.get_issue(43),
    ]
    github.set_issue_labels(43, ("agent/ready",))
    for labels, expected in [(("agent/ready", "human/taken-over"), 1), (("agent/ready",), 2)]:
        github.set_issue_labels(42, labels)
        activity = PassActivity()
        assert (
            run_once(
                repo_path=Path("."),
                config=AppConfig(),
                dry_run=True,
                agent="auto",
                max_issues=1,
                github_client=github,
                process_runner=FakeProcessRunner(),
                pass_activity=activity,
            )
            == 0
        )
        assert activity.ready_found == expected
