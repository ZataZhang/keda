"""复验缓存的定位、树指纹和读写。"""

import hashlib
import json
from pathlib import Path

from backend.core.shared.interfaces.agent_runner import IProcessRunner
from backend.core.shared.models.repository_paths import (
    LEGACY_REPOSITORY_STATE_DIR_NAME,
    resolve_repository_state_path,
)
from backend.core.use_cases.agent_runner_git import has_changes


_RV_REEXEC_CACHE_RELPATH = ".kedacode/rv_reexec_cache.json"
_LEGACY_RV_REEXEC_CACHE_RELPATH = (
    Path(LEGACY_REPOSITORY_STATE_DIR_NAME) / "rv_reexec_cache.json"
).as_posix()
"""RV 复跑缓存的 worktree 相对路径（runner 私有状态）。

默认留在 ``.kedacode/``，与证据目录父目录解耦：RV 脚本每轮会清空自己产生的
``rv-*`` 证据，缓存放进证据目录会被一并抹掉；旧 ``.iar/`` 缓存存在时继续沿用。
``.kedacode/`` 由 init 的 ``.gitignore`` 托管块覆盖，旧 ``.iar/`` 需仓库自行在
本地忽略（如 ``.git/info/exclude``）中保留规则。
"""


def _rv_reexec_cache_path(worktree_path: Path) -> Path:
    """Absolute path of the RV re-execution cache inside ``worktree_path``."""
    return resolve_repository_state_path(
        worktree_path,
        Path(_RV_REEXEC_CACHE_RELPATH),
        Path(_LEGACY_RV_REEXEC_CACHE_RELPATH),
    )


def _clean_tree_fingerprint(worktree_path: Path, process_runner: IProcessRunner) -> str | None:
    """Return ``HEAD`` 的 tree SHA(工作区干净时),否则 ``None``。

    tree SHA 是已提交代码的纯内容指纹(不含提交时间/作者/message)。工作区
    一旦脏——有未提交的已跟踪改动,或非排除的 untracked 文件——返回 ``None``,
    让调用方照常复跑而非信任过期的通过结果;v1 只对完全已提交的状态做缓存。
    """
    if has_changes(worktree_path, process_runner):
        return None
    result = process_runner.run(
        ["git", "rev-parse", "HEAD^{tree}"],
        cwd=worktree_path,
        check=False,
    )
    tree_sha = result.stdout.strip()
    if result.return_code != 0 or not tree_sha:
        return None
    return tree_sha


def _rv_reexec_cache_key(
    tree_fingerprint: str,
    item_number: int,
    command: str,
    oracle_digest: str,
) -> str:
    """Cache key 绑定"某命令在某代码树与某份 oracle 上、对某 item 已通过"。

    键里含命令的哈希:在(gitignore 的)manifest 里改命令不会改 tree SHA,
    但会改命令哈希 → 缓存未命中 → 照常复跑,不会用旧命令的结果蒙混。

    键里同样含 oracle 摘要(:func:`evidence_oracle_digest`):命令字符串不变、
    但它调用的脚本被改写时,tree SHA 与命令哈希都不变,只有摘要会变 → 缓存
    未命中 → 照常复跑,不会用旧 oracle 的结论蒙混。
    """
    command_digest = hashlib.sha256(command.encode("utf-8")).hexdigest()[:16]
    return f"{tree_fingerprint}|{item_number}|{command_digest}|{oracle_digest}"


def _load_rv_reexec_cache(cache_path: Path) -> dict[str, str]:
    """Load the RV re-exec cache entries; tolerate a missing/corrupt file."""
    if not cache_path.exists():
        return {}
    try:
        payload = json.loads(cache_path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return {}
    entries = payload.get("entries") if isinstance(payload, dict) else None
    return entries if isinstance(entries, dict) else {}


def _save_rv_reexec_cache(cache_path: Path, entries: dict[str, str]) -> None:
    """Persist the RV re-exec cache entries as json."""
    cache_path.parent.mkdir(parents=True, exist_ok=True)
    cache_path.write_text(
        json.dumps({"version": 1, "entries": entries}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
