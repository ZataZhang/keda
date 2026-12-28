"""仓库内 KedaCode 状态与工作树目录的路径约定。"""

from __future__ import annotations

from pathlib import Path

DEFAULT_WORKTREE_DIR_NAME = ".kc-worktrees"
LEGACY_WORKTREE_DIR_NAME = ".iar-worktrees"

DEFAULT_REPOSITORY_STATE_DIR_NAME = ".kedacode"
LEGACY_REPOSITORY_STATE_DIR_NAME = ".iar"
AGENT_SESSION_RECORD_DIRS = (
    Path(DEFAULT_REPOSITORY_STATE_DIR_NAME) / "agent-runner" / "sessions",
    Path(LEGACY_REPOSITORY_STATE_DIR_NAME) / "agent-runner" / "sessions",
)


def is_local_artifact(path: Path) -> bool:
    """检查产物是否为非空、独立且不经过链接的普通文件。

    Args:
        path: 从真实工作树根目录拼接的绝对路径。

    Returns:
        路径或文件属性异常时拒绝该产物。
    """
    try:
        if not path.is_file() or path.resolve(strict=True) != path:
            return False
        file_stat = path.stat()
        return file_stat.st_nlink == 1 and file_stat.st_size > 0
    except (OSError, RuntimeError):
        return False


def resolve_managed_worktree_root(repository_root_path: Path) -> Path:
    """解析 KedaCode 新建工作树的容器目录。

    Args:
        repository_root_path: 已解析的仓库根目录。

    Returns:
        默认工作树容器路径。
    """
    return repository_root_path / DEFAULT_WORKTREE_DIR_NAME


def resolve_git_pointer_directory(pointer_path: Path, *, prefix: str = "") -> Path | None:
    """读取 Git 目录指针，并相对指针文件所在目录解析路径。

    Args:
        pointer_path: 工作树的 .git 文件或 Git 元数据中的 commondir 文件。
        prefix: .git 文件使用 gitdir: 前缀；commondir 文件省略。

    Returns:
        指向的绝对目录；要求的前缀不匹配时返回 None。

    Raises:
        OSError: 指针不可读；由调用方保留原有错误处理策略。
    """
    pointer_text = pointer_path.read_text(encoding="utf-8").strip()
    if not pointer_text.startswith(prefix):
        return None
    directory_text = pointer_text.removeprefix(prefix).strip()
    return (pointer_path.parent / directory_text).resolve()


def resolve_main_checkout_root(repo_root_path: Path, *, managed_only: bool = False) -> Path | None:
    """通过 Git 指针解析关联工作树所属的主检出，不启动子进程。

    Args:
        repo_root_path: 已解析的 Git 工作树根目录。
        managed_only: 仅接受受管目录中由主仓 Git 元数据反向确认的工作树。

    Returns:
        主检出根目录。当前已是主检出或无法确认归属时返回 None。

    Raises:
        OSError: 工作树指针读取失败。
    """
    git_pointer_path = repo_root_path / ".git"
    if not git_pointer_path.is_file():
        return None
    worktree_git_dir = resolve_git_pointer_directory(git_pointer_path, prefix="gitdir:")
    if worktree_git_dir is None:
        return None
    commondir_path = worktree_git_dir / "commondir"
    if not commondir_path.is_file():
        return None
    common_git_dir = resolve_git_pointer_directory(commondir_path)
    if common_git_dir is None or common_git_dir.name != ".git":
        return None
    if managed_only:
        if worktree_git_dir.parent != common_git_dir / "worktrees":
            return None
        if resolve_git_pointer_directory(worktree_git_dir / "gitdir") != git_pointer_path:
            return None
        containers = (DEFAULT_WORKTREE_DIR_NAME, LEGACY_WORKTREE_DIR_NAME)
        if not any(
            repo_root_path.is_relative_to(common_git_dir.parent / name) for name in containers
        ):
            return None
    return common_git_dir.parent


def resolve_repository_state_path(
    repository_root_path: Path,
    current_relative_path: Path,
    legacy_relative_path: Path,
) -> Path:
    """解析仓库状态文件路径，旧状态根存在时继续复用其目录。

    Args:
        repository_root_path: 仓库或 worktree 根目录。
        current_relative_path: 新版本默认的相对路径。
        legacy_relative_path: 上一版使用的相对路径。

    Returns:
        旧状态根或完整旧路径存在时返回旧路径，否则返回新路径。
    """
    legacy_state_path = repository_root_path / legacy_relative_path
    legacy_state_root_path = repository_root_path / LEGACY_REPOSITORY_STATE_DIR_NAME
    if legacy_state_root_path.is_dir() or legacy_state_path.exists():
        return legacy_state_path
    return repository_root_path / current_relative_path


__all__ = [
    "AGENT_SESSION_RECORD_DIRS",
    "DEFAULT_REPOSITORY_STATE_DIR_NAME",
    "DEFAULT_WORKTREE_DIR_NAME",
    "LEGACY_REPOSITORY_STATE_DIR_NAME",
    "LEGACY_WORKTREE_DIR_NAME",
    "resolve_git_pointer_directory",
    "resolve_main_checkout_root",
    "resolve_managed_worktree_root",
    "resolve_repository_state_path",
]
