"""Tests for stale iAR issue worktree cleanup."""

from __future__ import annotations

from tests.support.agent_runner import confirm_legacy_workspace

import base64
from io import StringIO
import json
import os
import shutil
import shlex
import subprocess
import sys
from pathlib import Path
from unittest.mock import patch

import pytest
from rich.console import Console

from backend.api.cli import main
from backend.api.cli_helpers import _format_remote_delete_hints
from backend.core.use_cases.worktree_cleanup import (
    WorktreeCleanupRequest,
    WorktreeCleanupStatus,
    cleanup_managed_worktrees,
)
from backend.infrastructure.git.worktree import WORKTREE_DIR_NAME
from backend.infrastructure.process_runner import SubprocessRunner
from tests.conftest import FakeGitHubClient


def _run_git(repo_path: Path, *git_args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", *git_args],
        cwd=repo_path,
        check=True,
        capture_output=True,
        text=True,
        encoding="utf-8",
    )


def _init_remote_backed_repository(tmp_path: Path) -> Path:
    remote_path = tmp_path / "origin.git"
    repo_path = tmp_path / "target"
    _run_git(tmp_path, "init", "--bare", str(remote_path))
    repo_path.mkdir()
    _run_git(repo_path, "init", "--initial-branch=main")
    _run_git(repo_path, "config", "user.email", "test@example.com")
    _run_git(repo_path, "config", "user.name", "Test User")
    (repo_path / "README.md").write_text("placeholder", encoding="utf-8")
    _run_git(repo_path, "add", "README.md")
    _run_git(repo_path, "commit", "-m", "init")
    _run_git(repo_path, "remote", "add", "origin", str(remote_path))
    _run_git(repo_path, "push", "-u", "origin", "main")
    return repo_path


def _create_issue_worktree(repo_path: Path, issue_number: int) -> Path:
    branch = f"issue-{issue_number}"
    worktree_path = repo_path / WORKTREE_DIR_NAME / branch
    worktree_path.parent.mkdir(parents=True, exist_ok=True)
    _run_git(repo_path, "worktree", "add", "-b", branch, str(worktree_path), "main")
    confirm_legacy_workspace(repo_path, worktree_path, issue_number)
    return worktree_path


def _configure_cleanup(repo_path: Path, remote: str = "origin") -> None:
    (repo_path / ".kedacode.toml").write_text(
        '[agent_runner.repository]\nid = "target"\n\n'
        f'[agent_runner.git]\nremote = {json.dumps(remote)}\nbase_branch = "main"\n',
        encoding="utf-8",
    )


def _local_branch_names(repo_path: Path) -> set[str]:
    branch_result = _run_git(repo_path, "branch", "--format", "%(refname:short)")
    return {
        branch_line.strip()
        for branch_line in branch_result.stdout.splitlines()
        if branch_line.strip()
    }


def _closed_issue_client(*issue_numbers: int) -> FakeGitHubClient:
    github_client = FakeGitHubClient()
    for issue_number in issue_numbers:
        github_client._issue_states[issue_number] = "CLOSED"
    return github_client


def test_cleanup_dry_run_reports_closed_issue_with_deleted_remote_branch(
    tmp_path: Path,
) -> None:
    """Dry-run should report eligible stale branches without deleting them."""
    repo_path = _init_remote_backed_repository(tmp_path)
    worktree_path = _create_issue_worktree(repo_path, 7)
    github_client = _closed_issue_client(7)

    cleanup_result = cleanup_managed_worktrees(
        WorktreeCleanupRequest(repo_path=repo_path, dry_run=True),
        github_client=github_client,
        process_runner=SubprocessRunner(),
    )

    assert cleanup_result.would_delete_count == 1
    assert cleanup_result.branches[0].status is WorktreeCleanupStatus.WOULD_DELETE
    assert "issue-7" in _local_branch_names(repo_path)
    assert worktree_path.exists()


def test_cleanup_deletes_clean_merged_closed_issue_branch(tmp_path: Path) -> None:
    """Cleanup should remove both the managed worktree and local branch."""
    repo_path = _init_remote_backed_repository(tmp_path)
    worktree_path = _create_issue_worktree(repo_path, 8)
    github_client = _closed_issue_client(8)

    cleanup_result = cleanup_managed_worktrees(
        WorktreeCleanupRequest(repo_path=repo_path, dry_run=False),
        github_client=github_client,
        process_runner=SubprocessRunner(),
    )

    assert cleanup_result.deleted_count == 1
    assert cleanup_result.branches[0].status is WorktreeCleanupStatus.DELETED
    assert "issue-8" not in _local_branch_names(repo_path)
    assert not worktree_path.exists()


def test_cleanup_handles_manually_deleted_worktree_directory(
    tmp_path: Path,
) -> None:
    """A manually removed worktree directory must not crash the cleanup run.

    The stale entry still shows up in ``git worktree list --porcelain``
    (as prunable); running ``git status`` with the missing directory as
    cwd would raise OSError. Cleanup must instead treat it as clean,
    remove the stale registration, and delete the branch.
    """
    repo_path = _init_remote_backed_repository(tmp_path)
    worktree_path = _create_issue_worktree(repo_path, 31)
    shutil.rmtree(worktree_path)
    github_client = _closed_issue_client(31)

    cleanup_result = cleanup_managed_worktrees(
        WorktreeCleanupRequest(repo_path=repo_path, dry_run=False),
        github_client=github_client,
        process_runner=SubprocessRunner(),
    )

    assert cleanup_result.deleted_count == 1
    assert cleanup_result.branches[0].status is WorktreeCleanupStatus.DELETED
    assert "issue-31" not in _local_branch_names(repo_path)
    worktree_list_result = _run_git(repo_path, "worktree", "list", "--porcelain")
    assert str(worktree_path) not in worktree_list_result.stdout


def test_cleanup_skips_dirty_worktree_by_default(tmp_path: Path) -> None:
    """Dirty managed worktrees should survive cleanup unless force is used."""
    repo_path = _init_remote_backed_repository(tmp_path)
    worktree_path = _create_issue_worktree(repo_path, 9)
    (worktree_path / "dirty.txt").write_text("local notes", encoding="utf-8")
    github_client = _closed_issue_client(9)

    cleanup_result = cleanup_managed_worktrees(
        WorktreeCleanupRequest(repo_path=repo_path, dry_run=False),
        github_client=github_client,
        process_runner=SubprocessRunner(),
    )

    branch_result = cleanup_result.branches[0]
    assert branch_result.status is WorktreeCleanupStatus.SKIPPED
    assert "uncommitted changes" in branch_result.reason
    assert branch_result.remote_delete_hint is None
    assert "issue-9" in _local_branch_names(repo_path)
    assert worktree_path.exists()


def test_cleanup_skips_issue_still_marked_as_running(tmp_path: Path) -> None:
    """关闭但仍标记为运行中的 Issue 不得触发 worktree 删除。"""
    repo_path = _init_remote_backed_repository(tmp_path)
    worktree_path = _create_issue_worktree(repo_path, 32)
    github_client = _closed_issue_client(32)
    github_client.edit_issue_labels(32, add=["agent/running"])

    cleanup_result = cleanup_managed_worktrees(
        WorktreeCleanupRequest(repo_path=repo_path, dry_run=False),
        github_client=github_client,
        process_runner=SubprocessRunner(),
    )

    branch_result = cleanup_result.branches[0]
    assert branch_result.status is WorktreeCleanupStatus.SKIPPED
    assert "still has active label agent/running" in branch_result.reason
    assert "issue-32" in _local_branch_names(repo_path)
    assert worktree_path.exists()


def test_cleanup_skips_when_remote_branch_still_exists(tmp_path: Path) -> None:
    """A closed Issue is not enough; the remote branch must be gone too."""
    repo_path = _init_remote_backed_repository(tmp_path)
    worktree_path = _create_issue_worktree(repo_path, 10)
    _run_git(repo_path, "push", "origin", "issue-10")
    github_client = _closed_issue_client(10)

    cleanup_result = cleanup_managed_worktrees(
        WorktreeCleanupRequest(repo_path=repo_path, dry_run=False),
        github_client=github_client,
        process_runner=SubprocessRunner(),
    )

    branch_result = cleanup_result.branches[0]
    assert branch_result.status is WorktreeCleanupStatus.SKIPPED
    assert branch_result.reason == "remote branch origin/issue-10 still exists"
    assert branch_result.remote_delete_hint is not None
    assert branch_result.remote_delete_hint.command == (
        "git",
        "push",
        "origin",
        "--delete",
        "refs/heads/issue-10",
    )
    assert "issue-10" in _local_branch_names(repo_path)
    assert worktree_path.exists()


@pytest.mark.parametrize(
    "flags",
    [[], ["--dry-run"], ["--yes"], ["--yes", "--force"], ["--dry-run", "--yes", "--force"]],
)
def test_cli_worktree_cleanup_prints_remote_branch_delete_hint(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    flags: list[str],
) -> None:
    """人读 CLI 输出应显示可直接执行的远端删除命令。"""
    repo_path = _init_remote_backed_repository(tmp_path)
    _configure_cleanup(repo_path)
    worktree_path = _create_issue_worktree(repo_path, 34)
    _run_git(repo_path, "push", "origin", "issue-34")
    github_client = _closed_issue_client(34)
    monkeypatch.chdir(repo_path)
    monkeypatch.setenv("KEDACODE_SKIP_GH_AUTH_CHECK", "1")

    with patch("backend.api.cli.create_github_client", return_value=github_client):
        exit_code = main(["worktree", "cleanup", *flags])

    captured_output = capsys.readouterr()
    command_hint = "git push origin --delete refs/heads/issue-34"
    assert exit_code == 0
    output_lines = (captured_output.out + captured_output.err).splitlines()
    assert f"Run: {command_hint}" in [output_line.strip() for output_line in output_lines]
    assert "Issue state, activity, and merge status were not checked." in captured_output.out
    assert (
        "Confirm the remote branch is no longer needed before deleting it." in captured_output.out
    )
    assert "issue-34" in _local_branch_names(repo_path)
    assert worktree_path.exists()
    assert "refs/heads/issue-34" in _run_git(repo_path, "ls-remote", "origin").stdout


def test_cleanup_hint_survives_narrow_output_and_deletes_only_the_remote_branch(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """复制提示应保留特殊远端名和完整引用，即使存在同名 tag。"""
    if shutil.which("sh") is None:
        pytest.skip("需要 POSIX shell 执行提示")

    repo_path = _init_remote_backed_repository(tmp_path)
    remote = "mirror;false"
    branch = "kc/alice/a-repository-with-a-long-name/issue-35"
    branch_ref = f"refs/heads/{branch}"
    tag_ref = f"refs/tags/{branch}"
    _run_git(repo_path, "remote", "add", remote, str(tmp_path / "origin.git"))
    _run_git(repo_path, "config", f"remote.{remote}.tagOpt", "--no-tags")
    _run_git(repo_path, "branch", branch, "main")
    _run_git(repo_path, "tag", branch)
    _run_git(repo_path, "push", remote, branch_ref, tag_ref)
    _run_git(repo_path, "tag", "-d", branch)
    _configure_cleanup(repo_path, remote)
    monkeypatch.chdir(repo_path)
    monkeypatch.setenv("KEDACODE_SKIP_GH_AUTH_CHECK", "1")
    output = StringIO()
    monkeypatch.setattr("backend.api.cli_helpers.console", Console(file=output, width=40))

    with patch("backend.api.cli.create_github_client", return_value=_closed_issue_client(35)):
        exit_code = main(["worktree", "cleanup", "--yes", "--force"])

    assert exit_code == 0
    hint_line = next(
        line.strip().removeprefix("Run (POSIX shell): ")
        for line in output.getvalue().splitlines()
        if line.strip().startswith("Run (POSIX shell): ")
    )
    assert shlex.split(hint_line) == ["git", "push", remote, "--delete", branch_ref]
    assert branch in _local_branch_names(repo_path)
    assert branch_ref in _run_git(repo_path, "ls-remote", remote).stdout

    subprocess.run(["sh", "-c", hint_line], cwd=repo_path, check=True, capture_output=True)
    remote_refs = _run_git(repo_path, "ls-remote", remote).stdout
    assert branch_ref not in remote_refs
    assert tag_ref in remote_refs


def test_cleanup_hint_quotes_powershell_and_cmd_arguments() -> None:
    """Windows 输出保留单引号、百分号与 cmd.exe 特殊字符。"""
    command = (
        "git",
        "push",
        "mirror's;false",
        "--delete",
        "refs/heads/kc/owner%2ename/repo%2ename/issue-36",
    )

    posix_hint, powershell_hint, cmd_hint = _format_remote_delete_hints(command, windows=True)

    assert shlex.split(posix_hint.removeprefix("Run (POSIX shell): ")) == list(command)
    powershell_command = powershell_hint.removeprefix("Run (PowerShell): ")
    assert powershell_command == (
        "git push 'mirror''s;false' '--delete' " "'refs/heads/kc/owner%2ename/repo%2ename/issue-36'"
    )
    encoded_script = cmd_hint.rsplit(" ", 1)[1]
    assert base64.b64decode(encoded_script).decode("utf-16le") == (
        f"{powershell_command}; exit $LASTEXITCODE"
    )


@pytest.mark.parametrize(
    "quote", ['"', "\u2018", "\u2019", "\u201a", "\u201b", "\u201c", "\u201d", "\u201e"]
)
def test_cleanup_hint_uses_posix_for_ambiguous_powershell_quotes(quote: str) -> None:
    """避免 PowerShell 将弯引号视为字符串界定符或改写双引号。"""
    command = ("git", "push", f"remote{quote}name", "--delete", "refs/heads/issue-37")

    hints = _format_remote_delete_hints(command, windows=True)

    assert len(hints) == 1
    assert shlex.split(hints[0].removeprefix("Run (POSIX shell / Git Bash): ")) == list(command)


def _init_cleanup_hint_repository(tmp_path: Path, source_ref: str) -> Path:
    """用 Git plumbing 创建隔离仓库，允许检查远端分支而不推送。"""
    remote_path = tmp_path / "origin.git"
    repo_path = tmp_path / "target"
    _run_git(tmp_path, "init", "--bare", "--initial-branch=main", str(remote_path))
    repo_path.mkdir()
    _run_git(repo_path, "init", "--initial-branch=main")
    _run_git(repo_path, "config", "user.email", "test@example.com")
    _run_git(repo_path, "config", "user.name", "Test User")
    empty_tree = subprocess.run(
        ["git", "mktree"],
        cwd=repo_path,
        input="",
        check=True,
        capture_output=True,
        text=True,
        encoding="utf-8",
    ).stdout.strip()
    initial_commit = _run_git(repo_path, "commit-tree", empty_tree, "-m", "init").stdout.strip()
    _run_git(repo_path, "update-ref", "refs/heads/main", initial_commit)
    _run_git(repo_path, "branch", "issue-40", "main")
    _run_git(repo_path, "remote", "add", "origin", str(remote_path))
    _run_git(
        remote_path,
        "fetch",
        str(repo_path),
        "refs/heads/main:refs/heads/main",
        f"refs/heads/issue-40:{source_ref}",
    )
    _configure_cleanup(repo_path)
    return repo_path


@pytest.mark.parametrize(
    ("refspec", "source_ref"),
    [
        ("+refs/heads/team/*:refs/remotes/origin/*", "refs/heads/team/issue-40"),
        ("+refs/heads/renamed:refs/remotes/origin/issue-40", "refs/heads/renamed"),
    ],
)
def test_cleanup_hint_uses_source_branch_from_fetch_refspec(
    tmp_path: Path, refspec: str, source_ref: str
) -> None:
    """跟踪引用映射到其他来源分支时，命令应指向该来源。"""
    repo_path = _init_cleanup_hint_repository(tmp_path, source_ref)
    _run_git(repo_path, "config", "--replace-all", "remote.origin.fetch", refspec)
    _run_git(repo_path, "config", "remote.origin.tagOpt", "--no-tags")
    remote_path = tmp_path / "origin.git"
    _run_git(remote_path, "update-ref", "refs/heads/issue-40", "refs/heads/main")
    _run_git(remote_path, "update-ref", "refs/tags/issue-40", "refs/heads/main")

    cleanup_result = cleanup_managed_worktrees(
        WorktreeCleanupRequest(repo_path=repo_path, dry_run=False, force=True),
        github_client=FakeGitHubClient(),
        process_runner=SubprocessRunner(),
    )

    branch_result = cleanup_result.branches[0]
    assert branch_result.status is WorktreeCleanupStatus.SKIPPED
    assert branch_result.remote_delete_hint is not None
    assert branch_result.remote_delete_hint.command == (
        "git",
        "push",
        "origin",
        "--delete",
        source_ref,
    )
    remote_refs = _run_git(repo_path, "ls-remote", "origin").stdout
    assert source_ref in remote_refs
    assert "refs/heads/issue-40" in remote_refs
    assert "refs/tags/issue-40" in remote_refs


@pytest.mark.parametrize("configuration", ["different", "multiple", "push_instead_of"])
def test_cleanup_omits_hint_when_push_target_differs(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    configuration: str,
) -> None:
    """不同、多个或被改写的 push URL 都不能生成删除命令。"""
    repo_path = _init_cleanup_hint_repository(tmp_path, "refs/heads/issue-40")
    fork_path = tmp_path / "fork.git"
    _run_git(tmp_path, "init", "--bare", str(fork_path))
    _run_git(fork_path, "fetch", str(repo_path), "refs/heads/issue-40:refs/heads/issue-40")
    if configuration == "push_instead_of":
        _run_git(
            repo_path, "config", f"url.{fork_path}.pushInsteadOf", str(tmp_path / "origin.git")
        )
    else:
        _run_git(repo_path, "remote", "set-url", "--push", "origin", str(fork_path))
        if configuration == "multiple":
            _run_git(
                repo_path,
                "remote",
                "set-url",
                "--add",
                "--push",
                "origin",
                str(tmp_path / "origin.git"),
            )
    monkeypatch.chdir(repo_path)
    monkeypatch.setenv("KEDACODE_SKIP_GH_AUTH_CHECK", "1")

    with patch("backend.api.cli.create_github_client", return_value=FakeGitHubClient()):
        exit_code = main(["worktree", "cleanup", "--yes", "--force"])

    output = capsys.readouterr().out
    assert exit_code == 0
    assert "Cannot determine a safe delete command" in output
    assert "Run:" not in output
    assert "refs/heads/issue-40" in _run_git(tmp_path / "origin.git", "show-ref").stdout
    assert "refs/heads/issue-40" in _run_git(fork_path, "show-ref").stdout


@pytest.mark.skipif(os.name == "nt", reason="Windows 路径不允许换行")
def test_cleanup_omits_hint_for_fetch_url_containing_newline(tmp_path: Path) -> None:
    """无法区分 URL 内换行与多 URL 时不得比较首行后给出命令。"""
    repo_path = _init_cleanup_hint_repository(tmp_path, "refs/heads/issue-40")
    newline_remote_path = tmp_path / "origin\nother.git"
    (tmp_path / "origin.git").rename(newline_remote_path)
    _run_git(repo_path, "remote", "set-url", "origin", str(newline_remote_path))
    _run_git(repo_path, "remote", "set-url", "--push", "origin", str(tmp_path / "origin"))

    cleanup_result = cleanup_managed_worktrees(
        WorktreeCleanupRequest(repo_path=repo_path),
        github_client=FakeGitHubClient(),
        process_runner=SubprocessRunner(),
    )

    branch_result = cleanup_result.branches[0]
    assert branch_result.status is WorktreeCleanupStatus.SKIPPED
    assert branch_result.remote_delete_hint is not None
    assert branch_result.remote_delete_hint.command is None


def test_cleanup_omits_hint_when_remote_name_also_names_a_group(tmp_path: Path) -> None:
    """较新 Git 可能将同名 remote group 展开为多个 push 目标。"""
    repo_path = _init_cleanup_hint_repository(tmp_path, "refs/heads/issue-40")
    fork_path = tmp_path / "fork.git"
    _run_git(tmp_path, "init", "--bare", str(fork_path))
    _run_git(fork_path, "fetch", str(repo_path), "refs/heads/issue-40:refs/heads/issue-40")
    _run_git(repo_path, "remote", "add", "fork", str(fork_path))
    _run_git(repo_path, "fetch", "origin", "--prune")
    _run_git(repo_path, "config", "remotes.origin", "fork")

    cleanup_result = cleanup_managed_worktrees(
        WorktreeCleanupRequest(repo_path=repo_path),
        github_client=FakeGitHubClient(),
        process_runner=SubprocessRunner(),
    )

    branch_result = cleanup_result.branches[0]
    assert branch_result.status is WorktreeCleanupStatus.SKIPPED
    assert branch_result.remote_delete_hint is not None
    assert branch_result.remote_delete_hint.command is None


def test_cleanup_hint_keeps_special_remote_name_shell_safe(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """远端组检查不应破坏特殊远端名的窄终端复制提示。"""
    repo_path = _init_cleanup_hint_repository(tmp_path, "refs/heads/issue-40")
    remote = "mirror;false"
    _run_git(repo_path, "remote", "rename", "origin", remote)
    _configure_cleanup(repo_path, remote)
    monkeypatch.chdir(repo_path)
    monkeypatch.setenv("KEDACODE_SKIP_GH_AUTH_CHECK", "1")
    output = StringIO()
    monkeypatch.setattr("backend.api.cli_helpers.console", Console(file=output, width=40))

    with patch("backend.api.cli.create_github_client", return_value=FakeGitHubClient()):
        exit_code = main(["worktree", "cleanup", "--yes", "--force"])

    assert exit_code == 0
    hint_line = next(
        line.strip().removeprefix("Run (POSIX shell): ")
        for line in output.getvalue().splitlines()
        if line.strip().startswith("Run (POSIX shell): ")
    )
    assert shlex.split(hint_line) == ["git", "push", remote, "--delete", "refs/heads/issue-40"]
    assert "refs/heads/issue-40" in _run_git(repo_path, "ls-remote", remote).stdout


@pytest.mark.parametrize(
    "extra_refspec",
    [
        "+refs/heads/other/*:refs/remotes/origin/*",
        "^refs/heads/other/*",
    ],
)
def test_cleanup_omits_hint_for_ambiguous_or_negative_fetch_refspec(
    tmp_path: Path, extra_refspec: str
) -> None:
    """多个来源或负向 refspec 无法安全推导删除目标。"""
    repo_path = _init_cleanup_hint_repository(tmp_path, "refs/heads/issue-40")
    _run_git(repo_path, "config", "--add", "remote.origin.fetch", extra_refspec)

    cleanup_result = cleanup_managed_worktrees(
        WorktreeCleanupRequest(repo_path=repo_path),
        github_client=FakeGitHubClient(),
        process_runner=SubprocessRunner(),
    )

    branch_result = cleanup_result.branches[0]
    assert branch_result.status is WorktreeCleanupStatus.SKIPPED
    assert branch_result.remote_delete_hint is not None
    assert branch_result.remote_delete_hint.command is None


def test_cleanup_omits_hint_for_tracking_ref_fetched_from_tag(tmp_path: Path) -> None:
    """跟踪引用来自 tag 时不得把它当作同名分支删除。"""
    repo_path = _init_cleanup_hint_repository(tmp_path, "refs/heads/issue-40")
    remote_path = tmp_path / "origin.git"
    _run_git(remote_path, "update-ref", "refs/tags/issue-40", "refs/heads/main")
    _run_git(repo_path, "config", "remote.origin.tagOpt", "--no-tags")
    _run_git(
        repo_path,
        "config",
        "--replace-all",
        "remote.origin.fetch",
        "+refs/tags/*:refs/remotes/origin/*",
    )

    cleanup_result = cleanup_managed_worktrees(
        WorktreeCleanupRequest(repo_path=repo_path),
        github_client=FakeGitHubClient(),
        process_runner=SubprocessRunner(),
    )

    branch_result = cleanup_result.branches[0]
    assert branch_result.status is WorktreeCleanupStatus.SKIPPED
    assert branch_result.remote_delete_hint is not None
    assert branch_result.remote_delete_hint.command is None


@pytest.mark.parametrize("different_push_url", [False, True])
def test_cleanup_hint_through_real_cli_process(tmp_path: Path, different_push_url: bool) -> None:
    """真实 CLI 进程遵守 refspec 映射和 push URL 安全检查。"""
    repo_path = _init_cleanup_hint_repository(tmp_path, "refs/heads/team/issue-40")
    _run_git(
        repo_path,
        "config",
        "--replace-all",
        "remote.origin.fetch",
        "+refs/heads/team/*:refs/remotes/origin/*",
    )
    if different_push_url:
        fork_path = tmp_path / "fork.git"
        _run_git(tmp_path, "init", "--bare", str(fork_path))
        _run_git(repo_path, "remote", "set-url", "--push", "origin", str(fork_path))

    cli_env = {
        **os.environ,
        "KEDACODE_SKIP_GH_AUTH_CHECK": "1",
        "KEDACODE_NO_UPDATE_CHECK": "1",
        "COLUMNS": "48",
    }
    cli_result = subprocess.run(
        [
            sys.executable,
            "-c",
            "from backend.api.cli_entry import main; raise SystemExit(main())",
            "worktree",
            "cleanup",
            "--yes",
            "--force",
        ],
        cwd=repo_path,
        env=cli_env,
        check=False,
        capture_output=True,
        text=True,
        encoding="utf-8",
    )

    assert cli_result.returncode == 0
    output_words = " ".join(cli_result.stdout.split())
    assert "Issue state, activity, and merge status were not checked." in output_words
    assert "Confirm the remote branch is no longer needed before deleting it." in output_words
    if different_push_url:
        assert "Cannot determine a safe delete command" in output_words
        assert "Run:" not in output_words
    else:
        assert "Run: git push origin --delete refs/heads/team/issue-40" in cli_result.stdout
    assert "issue-40" in _local_branch_names(repo_path)
    assert "refs/heads/team/issue-40" in _run_git(repo_path, "ls-remote", "origin").stdout


@pytest.mark.parametrize(
    "flags",
    [[], ["--dry-run"], ["--yes"], ["--yes", "--force"], ["--dry-run", "--yes", "--force"]],
)
def test_cleanup_warns_before_showing_hint_for_active_issue(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    flags: list[str],
) -> None:
    """远端检查先于活动 Issue 检查时，命令前必须提醒人工确认。"""
    repo_path = _init_cleanup_hint_repository(tmp_path, "refs/heads/issue-40")
    github_client = FakeGitHubClient()
    github_client.edit_issue_labels(40, add=["agent/running"])
    monkeypatch.chdir(repo_path)
    monkeypatch.setenv("KEDACODE_SKIP_GH_AUTH_CHECK", "1")

    with (
        patch("backend.api.cli.create_github_client", return_value=github_client),
        patch.object(
            github_client, "get_issue", side_effect=AssertionError("unexpected Issue lookup")
        ),
    ):
        exit_code = main(["worktree", "cleanup", *flags])

    output = capsys.readouterr().out
    assert exit_code == 0
    assert "Issue state, activity, and merge status were not checked." in output
    assert "Confirm the remote branch is no longer needed before deleting it." in output
    assert "Run: git push origin --delete refs/heads/issue-40" in output
    assert "issue-40" in _local_branch_names(repo_path)


def test_cleanup_skips_when_github_issue_status_is_unavailable(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """无法确认 GitHub Issue 状态时保留 worktree 与本地分支。"""
    repo_path = _init_remote_backed_repository(tmp_path)
    worktree_path = _create_issue_worktree(repo_path, 33)
    github_client = _closed_issue_client(33)

    def fail_issue_lookup(_issue_number: int) -> object:
        raise RuntimeError("GitHub API unavailable")

    monkeypatch.setattr(github_client, "get_issue", fail_issue_lookup)
    cleanup_result = cleanup_managed_worktrees(
        WorktreeCleanupRequest(repo_path=repo_path, dry_run=False),
        github_client=github_client,
        process_runner=SubprocessRunner(),
    )

    branch_result = cleanup_result.branches[0]
    assert branch_result.status is WorktreeCleanupStatus.SKIPPED
    assert "Issue #33 lookup failed: GitHub API unavailable" in branch_result.reason
    assert "issue-33" in _local_branch_names(repo_path)
    assert worktree_path.exists()


def test_cleanup_skips_unmerged_branch_by_default(tmp_path: Path) -> None:
    """Closed Issues with unmerged local commits require explicit force."""
    repo_path = _init_remote_backed_repository(tmp_path)
    worktree_path = _create_issue_worktree(repo_path, 11)
    (worktree_path / "feature.txt").write_text("feature", encoding="utf-8")
    _run_git(worktree_path, "add", "feature.txt")
    _run_git(worktree_path, "commit", "-m", "feature")
    github_client = _closed_issue_client(11)

    cleanup_result = cleanup_managed_worktrees(
        WorktreeCleanupRequest(repo_path=repo_path, dry_run=False),
        github_client=github_client,
        process_runner=SubprocessRunner(),
    )

    branch_result = cleanup_result.branches[0]
    assert branch_result.status is WorktreeCleanupStatus.SKIPPED
    assert "not merged into origin/main" in branch_result.reason
    assert "no merged PR was found" in branch_result.reason
    assert "issue-11" in _local_branch_names(repo_path)
    assert worktree_path.exists()


def test_cleanup_deletes_squash_merged_branch_with_merged_pr(
    tmp_path: Path,
) -> None:
    """Squash/rebase merges are not git ancestors; rely on merged PR state."""
    repo_path = _init_remote_backed_repository(tmp_path)
    worktree_path = _create_issue_worktree(repo_path, 13)
    (worktree_path / "feature.txt").write_text("feature", encoding="utf-8")
    _run_git(worktree_path, "add", "feature.txt")
    _run_git(worktree_path, "commit", "-m", "feature")
    github_client = _closed_issue_client(13)
    github_client._merged_prs["issue-13"] = "https://github.com/example/repo/pull/13"

    cleanup_result = cleanup_managed_worktrees(
        WorktreeCleanupRequest(repo_path=repo_path, dry_run=False),
        github_client=github_client,
        process_runner=SubprocessRunner(),
    )

    branch_result = cleanup_result.branches[0]
    assert branch_result.status is WorktreeCleanupStatus.DELETED
    assert "issue-13" not in _local_branch_names(repo_path)
    assert not worktree_path.exists()


def test_cleanup_dry_run_reports_squash_merged_branch_with_merged_pr(
    tmp_path: Path,
) -> None:
    """Dry-run should report squash-merged branches as would-delete."""
    repo_path = _init_remote_backed_repository(tmp_path)
    worktree_path = _create_issue_worktree(repo_path, 14)
    (worktree_path / "feature.txt").write_text("feature", encoding="utf-8")
    _run_git(worktree_path, "add", "feature.txt")
    _run_git(worktree_path, "commit", "-m", "feature")
    github_client = _closed_issue_client(14)
    github_client._merged_prs["issue-14"] = "https://github.com/example/repo/pull/14"

    cleanup_result = cleanup_managed_worktrees(
        WorktreeCleanupRequest(repo_path=repo_path, dry_run=True),
        github_client=github_client,
        process_runner=SubprocessRunner(),
    )

    branch_result = cleanup_result.branches[0]
    assert branch_result.status is WorktreeCleanupStatus.WOULD_DELETE
    assert "issue-14" in _local_branch_names(repo_path)
    assert worktree_path.exists()


def test_iar_worktree_cleanup_yes_deletes_eligible_branch(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The real CLI entry should wire cleanup to the GitHub client factory."""
    repo_path = _init_remote_backed_repository(tmp_path)
    _configure_cleanup(repo_path)
    worktree_path = _create_issue_worktree(repo_path, 12)
    github_client = _closed_issue_client(12)
    monkeypatch.chdir(repo_path)
    monkeypatch.setenv("KEDACODE_SKIP_GH_AUTH_CHECK", "1")

    with patch("backend.api.cli.create_github_client", return_value=github_client):
        exit_code = main(["worktree", "cleanup", "--yes"])

    assert exit_code == 0
    assert "issue-12" not in _local_branch_names(repo_path)
    assert not worktree_path.exists()


def test_branch_result_to_dict_includes_delete_command_for_remote_branch_skip() -> None:
    """因远端分支存在而跳过时，序列化结果应包含可直接执行的 delete_command 字段。"""
    from backend.core.use_cases.worktree_cleanup import (
        RemoteDeleteHint,
        WorktreeCleanupBranchResult,
    )

    skipped = WorktreeCleanupBranchResult(
        branch="kc/zatazhang/keda/issue-526",
        issue_number=526,
        status=WorktreeCleanupStatus.SKIPPED,
        reason="remote branch zata/kc/zatazhang/keda/issue-526 still exists",
        worktree_path=Path("/tmp/issue-526"),
        remote_delete_hint=RemoteDeleteHint(
            command=("git", "push", "zata", "--delete", "kc/zatazhang/keda/issue-526")
        ),
    )
    payload = skipped.to_dict()
    assert payload["delete_command"] == "git push zata --delete kc/zatazhang/keda/issue-526"
    assert payload["status"] == "skipped"

    without_hint = WorktreeCleanupBranchResult(
        branch="issue-12",
        issue_number=12,
        status=WorktreeCleanupStatus.DELETED,
        reason="Issue is closed and remote branch is gone",
    )
    assert without_hint.to_dict()["delete_command"] is None
