"""使用真实 Git 历史检查未完成的任务分支能否进入发布路径。"""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import pytest

from backend.core.shared.models.agent_runner import PublishRecoveryRequest
from backend.core.shared.models.publish_stage import PublishStage
from backend.core.use_cases.agent_runner_commit import checkpoint_uncommitted_progress
from backend.core.use_cases.agent_runner_local_commit_reuse import (
    CheckpointNeedsContinuation,
    LocalCommitReuseRequest,
    _reuse_local_commit,
)
from backend.core.use_cases.agent_runner_worktree_probe import (
    _has_existing_local_commit_ready_for_publish,
)
from backend.core.use_cases.recover_publish import PublishRecoveryError, recover_publish_issue
from backend.infrastructure.process_runner import SubprocessRunner
from tests.conftest import FakeGitHubClient
from tests.support.agent_runner import (
    config_with_review_disabled,
    create_commit,
    init_bare_git_repo,
    init_git_repo,
    make_ready_issue,
    run_git,
)


@pytest.fixture
def issue_branch(tmp_path: Path) -> LocalCommitReuseRequest:
    """准备一个故意放宽验证的仓库，记录是否运行过仓库检查。"""
    remote = init_bare_git_repo(tmp_path / "remote.git")
    worktree = init_git_repo(tmp_path / "issue-123")
    run_git(worktree, "remote", "add", "origin", str(remote))
    # 恢复发布持有工作树认领锁，与正常初始化的仓库一样排除运行时文件。
    (worktree / ".gitignore").write_text(".agent-runner/\n", encoding="utf-8")
    run_git(worktree, "add", ".gitignore")
    create_commit(worktree, "initial")
    run_git(worktree, "push", "origin", "main")
    run_git(worktree, "switch", "-c", "issue-123")
    config = config_with_review_disabled(worktree, "echo verified >> .git/verify.log")
    return LocalCommitReuseRequest(make_ready_issue(), worktree, config, SubprocessRunner())


def _save_checkpoint(branch: LocalCommitReuseRequest) -> None:
    (branch.worktree_path / "partial.txt").write_text("unfinished", encoding="utf-8")
    assert checkpoint_uncommitted_progress(
        branch.issue,
        branch.worktree_path,
        branch.config,
        branch.process_runner,
        expected_branch="issue-123",
    )


def _ready_for_recovery(branch: LocalCommitReuseRequest) -> bool:
    return _has_existing_local_commit_ready_for_publish(
        issue=branch.issue,
        repo_path=branch.worktree_path.parent,
        config=branch.config,
        process_runner=branch.process_runner,
    )


@pytest.mark.parametrize("stage", [PublishStage.NORMAL, PublishStage.FAST, PublishStage.DIRECT])
def test_checkpoint_requires_continuation_even_with_weak_checks(
    issue_branch: LocalCommitReuseRequest, stage: PublishStage
) -> None:
    """即使验证必过或直发，也不能将快照当作完成品。"""
    _save_checkpoint(issue_branch)
    with pytest.raises(CheckpointNeedsContinuation):
        _reuse_local_commit(replace(issue_branch, publish_stage=stage))
    assert not _ready_for_recovery(issue_branch)
    assert not (issue_branch.worktree_path / ".git/verify.log").exists()


def test_checkpoint_survives_base_merge_until_implementation(
    issue_branch: LocalCommitReuseRequest,
) -> None:
    """同步主线不改变快照性质，后续实现仍可以正常恢复发布。"""
    _save_checkpoint(issue_branch)
    worktree = issue_branch.worktree_path
    run_git(worktree, "switch", "main")
    create_commit(worktree, "main changed")
    run_git(worktree, "push", "origin", "main")
    run_git(worktree, "switch", "issue-123")
    run_git(worktree, "merge", "--no-edit", "main")
    assert not _ready_for_recovery(issue_branch)
    (worktree / "partial.txt").write_text("done", encoding="utf-8")
    run_git(worktree, "add", "partial.txt")
    create_commit(worktree, "finish implementation")
    assert _ready_for_recovery(issue_branch)
    assert _reuse_local_commit(issue_branch) is not None
    assert (worktree / ".git/verify.log").read_text(encoding="utf-8").splitlines() == ["verified"]


def test_prd_publication_does_not_start_repository_checks(
    issue_branch: LocalCommitReuseRequest,
) -> None:
    """以 Issue 中的发布提交识别首轮输入，不能跳过真正实现的验证。"""
    worktree = issue_branch.worktree_path
    published = create_commit(worktree, "initial PRD and companions")
    body = (
        "<!-- kc:prd-publication version=1 state=published queue_ready=true "
        f"branch=issue-123 commit={published} -->"
    )
    branch = replace(issue_branch, issue=replace(issue_branch.issue, body=body))
    assert _reuse_local_commit(branch) is None
    assert not _ready_for_recovery(branch)
    assert not (worktree / ".git/verify.log").exists()
    create_commit(worktree, "deliver requested documentation")
    assert _reuse_local_commit(branch) is not None
    assert (worktree / ".git/verify.log").is_file()


def test_manual_recovery_cannot_push_checkpoint(issue_branch: LocalCommitReuseRequest) -> None:
    """恢复发布入口也必须在任何推送和 PR 创建前停下。"""
    _save_checkpoint(issue_branch)
    github = FakeGitHubClient()
    with pytest.raises(PublishRecoveryError, match="WIP checkpoint"):
        recover_publish_issue(
            request=PublishRecoveryRequest(issue_number=123),
            repo_path=issue_branch.worktree_path.parent,
            config=issue_branch.config,
            github_client=github,
            process_runner=issue_branch.process_runner,
        )
    assert not run_git(issue_branch.worktree_path, "ls-remote", "origin", "refs/heads/issue-123")
    assert not any(call["method"] == "create_draft_pr" for call in github.calls)
