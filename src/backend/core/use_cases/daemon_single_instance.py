"""Single-instance locks for the queue-runner daemon.

Every ``kc daemon`` process polls the issue queue and spawns its own agent
subprocesses, so two daemons serving the same repository multiply token spend.
These helpers provide a filesystem single-instance guard keyed by ``repo_id``:
a second daemon for an already-served repository refuses to start, while
daemons for different repositories run side by side. The lock mirrors the
stale-PID stealing idiom of
:mod:`backend.core.use_cases.agent_runner_blocked_claim` so a daemon killed
without cleanup (e.g. ``kill -9``) never wedges future starts.
"""

from __future__ import annotations

import logging
import os
import signal
from collections.abc import Iterable
from pathlib import Path
from time import time_ns

from backend.core.shared.models.platform_support import (
    is_process_alive as _is_process_alive,
)

_logger = logging.getLogger(__name__)

# Subdirectory under the product home (the process registry's parent directory)
# that holds one lock file per repository-scoped daemon instance.
DAEMON_LOCK_DIR_NAME = "daemon-locks"


class DaemonAlreadyRunningError(RuntimeError):
    """Raised when a live daemon already owns a repository's single-instance lock."""

    def __init__(self, repo_id: str, owner_pid: int) -> None:
        """记录已有 daemon 占用该仓库。

        Args:
            repo_id: 仓库标识。
            owner_pid: 已在运行的 daemon 进程号。
        """
        self.repo_id = repo_id
        self.owner_pid = owner_pid
        super().__init__(
            f"A daemon for repository '{repo_id}' is already running "
            f"(PID {owner_pid}); refusing to start a second instance."
        )


def daemon_lock_dir(registry_path: str | Path) -> Path:
    """Return the daemon lock directory derived from the process registry path.

    Args:
        registry_path: Console ``process_registry_path`` setting (for example
            ``~/.kedacode/processes.json``); ``~`` is expanded.

    Returns:
        Absolute path to the directory that holds per-repository lock files,
        co-located with the existing KedaCode runtime state.
    """
    return Path(registry_path).expanduser().parent / DAEMON_LOCK_DIR_NAME


def daemon_lock_path(lock_dir: Path, repo_id: str) -> Path:
    """Return the lock-file path for a single repository's daemon instance.

    Args:
        lock_dir: Directory returned by :func:`daemon_lock_dir`.
        repo_id: Repository identifier the daemon serves.

    Returns:
        Path to the repository's lock file under ``lock_dir``.
    """
    return lock_dir / f"{repo_id}.lock"


def daemon_wakeup_path(lock_dir: Path, repo_id: str) -> Path:
    """返回单个仓库的 daemon 唤醒标记文件路径。

    Args:
        lock_dir: :func:`daemon_lock_dir` 返回的锁目录。
        repo_id: 目标仓库标识。

    Returns:
        锁目录下对应的 ``<repo_id>.wakeup`` 路径。
    """
    return lock_dir / f"{repo_id}.wakeup"


def request_daemon_wakeup(lock_dir: Path, repo_id: str) -> bool:
    """唤醒本机正在服务 ``repo_id`` 的 daemon，打断空闲退避休眠。

    跨平台设计：先写入 ``<repo_id>.wakeup`` 标记文件（确保 daemon 在跑上一轮时
    也不会丢失唤醒，同时兼容 Windows）；在 POSIX 平台额外向存活属主 PID 发送
    ``SIGUSR1`` 以实现毫秒级唤醒。本机无存活 daemon 时返回 ``False`` 且不写文件。

    Args:
        lock_dir: daemon 锁目录。
        repo_id: 需要立即轮询的仓库标识。

    Returns:
        本机存在存活 daemon 且成功发出唤醒请求时返回 ``True``，否则返回 ``False``。
    """
    owner_pid = find_live_daemon_pid(lock_dir, repo_id)
    if owner_pid is None:
        return False
    wakeup_path = daemon_wakeup_path(lock_dir, repo_id)
    try:
        lock_dir.mkdir(parents=True, exist_ok=True)
        wakeup_path.write_text(f"{time_ns()}\n", encoding="utf-8")
    except OSError as exc:
        _logger.debug("Could not write daemon wakeup file for '%s': %s", repo_id, exc)
        return False
    sigusr1 = getattr(signal, "SIGUSR1", None)
    if sigusr1 is not None:
        try:
            os.kill(owner_pid, sigusr1)
        except OSError as exc:
            _logger.debug(
                "Could not send SIGUSR1 to daemon PID %d for '%s': %s",
                owner_pid,
                repo_id,
                exc,
            )
    return True


def consume_daemon_wakeup(lock_dir: Path, repo_ids: Iterable[str]) -> list[str]:
    """检查并消费指定仓库的 daemon 唤醒标记文件。

    Args:
        lock_dir: daemon 锁目录。
        repo_ids: 当前 daemon 服务的仓库标识集合。

    Returns:
        本次检测到并已清理唤醒标记的仓库标识列表。
    """
    woken_repo_ids: list[str] = []
    for repo_id in repo_ids:
        wakeup_path = daemon_wakeup_path(lock_dir, repo_id)
        if not wakeup_path.exists():
            continue
        try:
            wakeup_path.unlink()
        except FileNotFoundError:
            continue
        except OSError as exc:
            _logger.debug("Could not remove daemon wakeup file for '%s': %s", repo_id, exc)
            continue
        woken_repo_ids.append(repo_id)
    return woken_repo_ids


def _write_lock_owner(lock_path: Path) -> None:
    """Create ``lock_path`` exclusively and record the current PID.

    Raises:
        FileExistsError: The lock file already exists.
    """
    lock_fd = os.open(str(lock_path), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
    with os.fdopen(lock_fd, "w", encoding="utf-8") as lock_file:
        lock_file.write(f"{os.getpid()}\n")


def _read_lock_owner(lock_path: Path) -> int | None:
    """Return the PID recorded in ``lock_path`` or ``None`` when unreadable."""
    try:
        owner_text = lock_path.read_text(encoding="utf-8").strip()
        return int(owner_text.splitlines()[0])
    except (OSError, ValueError, IndexError):
        return None


def find_live_daemon_pid(lock_dir: Path, repo_id: str) -> int | None:
    """Return the PID of the live daemon owning ``repo_id``'s lock, or ``None``.

    Read-only probe used by ``kc run``'s default mutex: a live owner means a
    daemon is currently serving the repository, so a manual run must refuse
    (or take over explicitly) instead of double-claiming the ready queue.

    Args:
        lock_dir: Directory holding per-repository lock files.
        repo_id: Repository identifier to probe.

    Returns:
        The live owner PID, or ``None`` when no lock exists, the recorded
        owner is this process, or the recorded owner is dead.
    """
    owner_pid = _read_lock_owner(daemon_lock_path(lock_dir, repo_id))
    if owner_pid is not None and owner_pid != os.getpid() and _is_process_alive(owner_pid):
        return owner_pid
    return None


def acquire_daemon_lock(lock_path: Path, repo_id: str) -> None:
    """Acquire the single-instance daemon lock for one repository.

    Args:
        lock_path: Lock-file path from :func:`daemon_lock_path`.
        repo_id: Repository identifier used for diagnostics and the raised error.

    Raises:
        DaemonAlreadyRunningError: A live daemon already owns the lock.
    """
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    try:
        _write_lock_owner(lock_path)
        return
    except FileExistsError:
        pass

    owner_pid = _read_lock_owner(lock_path)
    if owner_pid is not None and owner_pid != os.getpid() and _is_process_alive(owner_pid):
        _logger.info(
            "Daemon for repository '%s' already owned by alive PID %d.",
            repo_id,
            owner_pid,
        )
        raise DaemonAlreadyRunningError(repo_id, owner_pid)

    # The recorded owner is dead (or the record is unreadable): steal the stale
    # lock so a previous ``kill -9`` does not block legitimate restarts.
    _logger.warning(
        "Reclaiming stale daemon lock for repository '%s' (previous PID %s).",
        repo_id,
        owner_pid,
    )
    try:
        lock_path.unlink()
    except OSError:
        pass
    try:
        _write_lock_owner(lock_path)
    except FileExistsError as exc:
        raise DaemonAlreadyRunningError(repo_id, owner_pid or -1) from exc


def release_daemon_lock(lock_path: Path) -> None:
    """Release ``lock_path`` only when it is owned by the current process.

    Args:
        lock_path: Lock-file path to release.
    """
    if _read_lock_owner(lock_path) == os.getpid():
        try:
            lock_path.unlink()
        except OSError:
            pass


def acquire_daemon_locks(lock_dir: Path, repo_ids: Iterable[str]) -> list[Path]:
    """Acquire single-instance locks for every repository the daemon serves.

    Locks are acquired in order; if any repository is already served by a live
    daemon, every lock acquired so far is released before re-raising so a
    refused start never leaves partial locks behind.

    Args:
        lock_dir: Directory holding per-repository lock files.
        repo_ids: Repository identifiers the daemon will poll.

    Returns:
        The lock-file paths acquired, in acquisition order.

    Raises:
        DaemonAlreadyRunningError: A repository already has a live daemon.
    """
    acquired_lock_paths: list[Path] = []
    for repo_id in repo_ids:
        lock_path = daemon_lock_path(lock_dir, repo_id)
        try:
            acquire_daemon_lock(lock_path, repo_id)
        except DaemonAlreadyRunningError:
            release_daemon_locks(acquired_lock_paths)
            raise
        acquired_lock_paths.append(lock_path)
    return acquired_lock_paths


def release_daemon_locks(lock_paths: Iterable[Path]) -> None:
    """Release every lock in ``lock_paths`` that the current process owns.

    Args:
        lock_paths: Lock-file paths returned by :func:`acquire_daemon_locks`.
    """
    for lock_path in lock_paths:
        release_daemon_lock(lock_path)
