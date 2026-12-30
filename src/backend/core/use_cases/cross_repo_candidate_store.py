"""跨仓 Stack 候选租约、冻结报告与就绪环境读取的本地持久化。"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

from backend.core.shared.models.cross_repo_candidate import CandidateLease, CandidateReport

CANDIDATE_STATE_RELATIVE = Path(".agent-runner") / "cross-repo-candidate"
_CANDIDATE_ENV_MODE_KEY = "KC_STACK_CANDIDATE_MODE"


class CandidateStackPausedError(RuntimeError):
    """跨仓 Stack 候选暂停或需重新绑定；保留未提交工作并禁止共享环境回退。"""


@dataclass(frozen=True)
class CandidateRequirement:
    """标记某任务工作树必须绑定跨仓候选环境，禁止隐式共享依赖。

    Attributes:
        issue_url: 下游 Issue 完整 URL。
        issue_number: 下游 Issue 编号。
        branch: 下游分支名。
        repo_path: 主仓库根目录绝对路径（匹配授权表 consumer 路径）。
        worktree_path: 下游工作树绝对路径。
    """

    issue_url: str
    issue_number: int
    branch: str
    repo_path: str
    worktree_path: str

    def to_dict(self) -> dict[str, object]:
        """序列化为 JSON 字典。

        Returns:
            dict[str, object]: 需求标记字段。
        """
        return {
            "issue_url": self.issue_url,
            "issue_number": self.issue_number,
            "branch": self.branch,
            "repo_path": self.repo_path,
            "worktree_path": self.worktree_path,
        }


def _write_json_atomic(path: Path, payload: dict) -> None:
    """以 UTF-8 原子写入 JSON 文件。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.{id(payload)}.tmp")
    with temporary.open("x", encoding="utf-8") as stream:
        stream.write(json.dumps(payload, ensure_ascii=False, indent=2) + "\n")
    temporary.replace(path)


class CandidateStore:
    """任务工作树内 ``.agent-runner/cross-repo-candidate/`` 的读写器。"""

    def state_dir(self, worktree_path: Path) -> Path:
        """返回候选状态根目录路径（不创建目录）。

        Args:
            worktree_path: 下游工作树路径。

        Returns:
            Path: 状态根目录路径。
        """
        root = worktree_path.resolve() / CANDIDATE_STATE_RELATIVE
        if root.resolve() != root or (root / "runs").is_symlink():
            raise CandidateStackPausedError("candidate_state_redirected")
        return root

    def mark_required(self, worktree_path: Path, requirement: CandidateRequirement) -> None:
        """写入必须绑定候选环境的持久标记，关闭后续验证的共享回退旁路。

        Args:
            worktree_path: 下游工作树路径。
            requirement: 归属与环境约束。
        """
        _write_json_atomic(
            self.state_dir(worktree_path) / "requirement.json", requirement.to_dict()
        )

    def is_required(self, worktree_path: Path) -> bool:
        """判断工作树是否声明了跨仓候选隔离要求。

        Args:
            worktree_path: 下游工作树路径。

        Returns:
            bool: 需求标记存在时为 True。
        """
        return (self.state_dir(worktree_path) / "requirement.json").is_file()

    def load_requirement(self, worktree_path: Path) -> dict:
        """读取需求标记字典；缺失或损坏返回空字典。

        Args:
            worktree_path: 下游工作树路径。

        Returns:
            dict: 需求标记字段。
        """
        path = self.state_dir(worktree_path) / "requirement.json"
        try:
            loaded = json.loads(path.read_text(encoding="utf-8"))
            return loaded if isinstance(loaded, dict) else {}
        except (OSError, ValueError):
            return {}

    def load_lease(self, worktree_path: Path, *, strict: bool = True) -> CandidateLease | None:
        """读取租约；存在但损坏且 ``strict`` 时抛出暂停错误而非视为无租约。

        Args:
            worktree_path: 下游工作树路径。
            strict: 是否对损坏文件失败关闭。

        Returns:
            CandidateLease | None: 解析出的租约或 None（文件不存在）。

        Raises:
            CandidateStackPausedError: 租约文件存在但格式损坏。
        """
        path = self.state_dir(worktree_path) / "lease.json"
        if not path.is_file():
            return None
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
            if not isinstance(payload, dict):
                raise ValueError("lease_not_dict")
            return CandidateLease.from_dict(payload)
        except (OSError, ValueError, KeyError, TypeError) as exc:
            if strict:
                raise CandidateStackPausedError("lease_file_unreadable_or_replaced") from exc
            return None

    def load_report(self, worktree_path: Path) -> CandidateReport | None:
        """读取当前激活报告；不存在或损坏返回 None（调用方判失败关闭）。

        Args:
            worktree_path: 下游工作树路径。

        Returns:
            CandidateReport | None: 当前报告或 None。
        """
        path = self.state_dir(worktree_path) / "report.json"
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
            return CandidateReport.from_dict(payload) if isinstance(payload, dict) else None
        except (OSError, ValueError, KeyError, TypeError):
            return None

    def write_lease(self, worktree_path: Path, lease: CandidateLease) -> None:
        """原子写入当前租约。

        Args:
            worktree_path: 下游工作树路径。
            lease: 待写入租约。
        """
        _write_json_atomic(self.state_dir(worktree_path) / "lease.json", lease.to_dict())

    def write_report(
        self, worktree_path: Path, report: CandidateReport, *, archive: bool = True
    ) -> None:
        """写入当前报告并按需归档到 ``reports/`` 供审计追溯。

        Args:
            worktree_path: 下游工作树路径。
            report: 报告对象。
            archive: 是否同时保存一份带代数的不可变归档副本。
        """
        state_dir = self.state_dir(worktree_path)
        if archive:
            archive_path = (
                state_dir
                / "reports"
                / f"{report.lease_id}-{report.generation}-{report.status}.json"
            )
            _write_json_atomic(archive_path, report.to_dict())
        _write_json_atomic(state_dir / "report.json", report.to_dict())


def load_candidate_env_overrides(worktree_path: Path) -> dict[str, str]:
    """读取当前已就绪候选（或正式复验）环境对子进程的变量覆盖。

    非跨仓 Stack 工作树返回空字典；候选租约/报告未就绪、已冻结或路径越界时
    同样返回空字典（由验证门禁决定是否阻断），绝不返回主检出或全局路径。
    返回副本，不修改 ``os.environ``。

    Args:
        worktree_path: 下游工作树路径。

    Returns:
        dict[str, str]: 子进程环境变量覆盖字典。
    """
    store = CandidateStore()
    if not store.is_required(worktree_path):
        return {}
    lease = store.load_lease(worktree_path, strict=False)
    report = store.load_report(worktree_path)
    if lease is None or report is None:
        return {}
    if not report.matches_isolation(lease):
        return {}
    candidate_ready = (
        lease.state == "active"
        and report.mode == "candidate"
        and report.status == "ready"
        and report.head_sha == lease.head_sha
    )
    final_ready = (
        lease.state == "merged_final"
        and report.mode == "final"
        and report.status == "final_verified"
    )
    if not (candidate_ready or final_ready):
        return {}
    state_root = store.state_dir(worktree_path).resolve()
    run_dir_text = report.run_dir
    if not run_dir_text:
        return {}
    run_dir = Path(run_dir_text).resolve()
    if not run_dir.is_relative_to(state_root) or not run_dir.is_dir():
        return {}
    env = report.child_environment()
    venv_dir = env.get("VIRTUAL_ENV", "")
    if (
        not venv_dir
        or not Path(venv_dir).is_dir()
        or not Path(venv_dir).resolve().is_relative_to(run_dir)
    ):
        return {}
    if final_ready:
        env["KC_STACK_FINAL_MERGE_SHA"] = report.merge_sha
    env[_CANDIDATE_ENV_MODE_KEY] = report.mode
    return env


def require_candidate_env_for_verification(worktree_path: Path) -> dict[str, str]:
    """返回跨仓 Stack 验证必须使用的候选/正式环境覆盖，未就绪即抛错。

    Args:
        worktree_path: 下游工作树路径。

    Returns:
        dict[str, str]: 非跨仓 Stack 返回空字典；跨仓 Stack 返回就绪环境覆盖。

    Raises:
        CandidateStackPausedError: 跨仓 Stack 环境缺失、已冻结或路径越界。
    """
    store = CandidateStore()
    if not store.is_required(worktree_path):
        return {}
    env = load_candidate_env_overrides(worktree_path)
    if not env:
        raise CandidateStackPausedError(
            "Cross-repository stack candidate environment is not ready; refusing shared fallback."
        )
    return env


__all__ = [
    "CANDIDATE_STATE_RELATIVE",
    "CandidateRequirement",
    "CandidateStackPausedError",
    "CandidateStore",
    "load_candidate_env_overrides",
    "require_candidate_env_for_verification",
]
