"""Loop memory repository identity follows Git common directories."""

from __future__ import annotations

import subprocess
from pathlib import Path

from backend.core.use_cases.loop_memory import repository_identity_for_path


def _git(*arguments: str, cwd: Path) -> str:
    result = subprocess.run(
        ["git", *arguments],
        cwd=cwd,
        check=True,
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    return result.stdout.strip()


def test_linked_worktrees_share_identity_while_clones_remain_isolated(tmp_path: Path) -> None:
    """主 checkout 与 linked worktree 共用身份，独立 clone 不共用。"""
    primary_repository = tmp_path / "primary"
    linked_worktree = tmp_path / "linked-worktree"
    independent_clone = tmp_path / "independent-clone"
    primary_repository.mkdir()
    _git("init", "--initial-branch=main", cwd=primary_repository)
    _git("config", "user.name", "Fixture", cwd=primary_repository)
    _git("config", "user.email", "fixture@example.invalid", cwd=primary_repository)
    (primary_repository / "README.md").write_text("fixture\n", encoding="utf-8")
    _git("add", "README.md", cwd=primary_repository)
    _git("commit", "-m", "initial fixture", cwd=primary_repository)
    _git("worktree", "add", "-b", "fixture/linked", str(linked_worktree), cwd=primary_repository)
    _git("clone", "--local", str(primary_repository), str(independent_clone), cwd=tmp_path)

    assert repository_identity_for_path(str(primary_repository)) == repository_identity_for_path(
        str(linked_worktree)
    )
    assert repository_identity_for_path(str(primary_repository)) != repository_identity_for_path(
        str(independent_clone)
    )
