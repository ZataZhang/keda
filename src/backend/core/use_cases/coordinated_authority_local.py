"""协调服务独立核对登记仓库和已批准提交的禁改差异。"""

from __future__ import annotations

from collections.abc import Callable

from backend.core.shared.interfaces.coordinated_authority_host import ICoordinatedGitDiff
from backend.core.shared.models.agent_runner import RepositoryRunContext
from backend.core.use_cases.agent_runner_publish import is_forbidden_path
from backend.core.use_cases.coordinated_merge_policy import coordinated_policy_digest


class RegisteredFinalScan:
    """使用服务进程自身的登记解析器，不接受计划指定的本地路径或规则。"""

    def __init__(
        self,
        resolve_registered: Callable[[dict[str, object]], RepositoryRunContext | None],
        git_diff: ICoordinatedGitDiff,
    ) -> None:
        """绑定服务端登记查询及只读 Git 端口。"""
        self._resolve_registered = resolve_registered
        self._git_diff = git_diff

    def inspect(self, member: dict[str, object]) -> bool | None:
        """策略和登记稳定时返回终扫结果，其余情况保持未知。"""
        head, base, expected = (
            member.get("head"),
            member.get("base_head"),
            member.get("local_policy_digest"),
        )
        if not all(isinstance(value, str) for value in (head, base, expected)):
            return None
        try:
            before = self._resolve_registered(member)
            if (
                before is None
                or before.repo_id != member.get("repo_id")
                or coordinated_policy_digest(before.config) != expected
            ):
                return None
            repository = before.repo_path.resolve(strict=True)
            paths = self._git_diff.changed_paths(repository, base, head)
            after = self._resolve_registered(member)
            if (
                paths is None
                or after is None
                or after.repo_id != before.repo_id
                or after.repo_path.resolve(strict=True) != repository
                or coordinated_policy_digest(after.config) != expected
            ):
                return None
            return not any(is_forbidden_path(path, before.config) for path in paths)
        except Exception:  # noqa: BLE001 - 登记、Git 或策略未知时禁止推断通过。
            return None
