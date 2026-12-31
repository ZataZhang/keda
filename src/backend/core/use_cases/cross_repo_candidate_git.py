"""跨仓候选生命周期共享的 git、远端与 diff 检查辅助（core 用例内部）。"""

from __future__ import annotations

import logging
import shutil
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from pathlib import Path

from backend.core.shared.interfaces.agent_runner import (
    WORKFLOW_CHILD_ENV_PROFILE,
    IGitHubClient,
    IProcessRunner,
)
from backend.core.shared.models.agent_runner import AppConfig, IssueSummary
from backend.core.shared.models.cross_repo_candidate import (
    CandidateLease,
    CandidateReport,
    CandidateServiceHandle,
    UpstreamCandidate,
)
from backend.core.use_cases.cross_repo_candidate_build import (
    clean_candidate_env,
)
from backend.core.use_cases.cross_repo_candidate_policy import (
    diff_forbids_candidate_delivery,
    diff_touches_lockfiles,
)
from backend.core.use_cases.cross_repo_candidate_store import (
    CandidateStackPausedError,
    CandidateStore,
)
from backend.infrastructure.candidate_service import CandidateServiceManager

_logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class CandidateRuntimeContext:
    """候选生命周期一次编排所需的完整上下文。

    Attributes:
        repo_path: 下游主仓库根目录（与授权表 consumer 路径一致）。
        worktree_path: 下游任务工作树绝对路径。
        issue: 下游任务摘要。
        config: 下游应用配置（含验证命令与 Git 基础分支）。
        process_runner: 进程执行端口。
        github_client: 可选已注入的 GitHub 读取端口；为空时按主仓库延迟创建。
        service_manager: 可选注入的回环服务管理器。
    """

    repo_path: Path
    worktree_path: Path
    issue: IssueSummary
    config: AppConfig
    process_runner: IProcessRunner
    github_client: IGitHubClient | None = None
    service_manager: CandidateServiceManager | None = None

    def client(self) -> IGitHubClient:
        """返回可用的 GitHub 读取端口。

        Returns:
            IGitHubClient: 已注入或按主仓库创建的客户端。

        Raises:
            CandidateStackPausedError: 客户端创建失败。
        """
        if self.github_client is not None:
            return self.github_client
        try:
            from backend.core.use_cases.agent_runner_factory import create_github_client

            return create_github_client(self.repo_path, self.process_runner)
        except Exception as exc:  # noqa: BLE001 - 创建读取端口失败按来源不可核实处理。
            raise CandidateStackPausedError("github_client_unavailable") from exc

    def services(self) -> CandidateServiceManager:
        """返回候选回环服务管理器实例。

        Returns:
            CandidateServiceManager: 注入或默认的服务管理器。
        """
        return self.service_manager or CandidateServiceManager()


@dataclass(frozen=True)
class DiffCheckSpec:
    """下游交付 diff 检查所需的基线与候选绑定信息。

    Attributes:
        remote: 下游 Git remote 名。
        base_branch: 下游目标基础分支。
        candidate_head_sha: 试用过的候选提交号。
        state_dir: 候选运行状态目录绝对路径。
        expected_base_sha: 只读预览时要求本地目标基线等于该提交，并禁止 fetch。
    """

    remote: str
    base_branch: str
    candidate_head_sha: str
    state_dir: Path
    expected_base_sha: str | None = None


def now_iso() -> str:
    """返回当前 UTC ISO 时间。"""
    return datetime.now(UTC).isoformat()


def git_output(process_runner: IProcessRunner, args: list[str], cwd: Path) -> str:
    """执行只读 git 子命令并返回去除首尾空白的 stdout（非零抛暂停错误）。"""
    command_result = process_runner.run(["git", *args], cwd=cwd, check=False, capture_output=True)
    if command_result.return_code != 0:
        raise CandidateStackPausedError(f"git_read_failed:{args[0] if args else 'unknown'}")
    return command_result.stdout.strip()


def remote_branch_tip(
    process_runner: IProcessRunner, git_remote: str, branch: str, scratch_dir: Path
) -> str:
    """实时查询远端分支最新提交号（使用无凭据白名单环境）。"""
    scratch_dir.mkdir(parents=True, exist_ok=True)
    command_result = process_runner.run(
        ["git", "ls-remote", git_remote, f"refs/heads/{branch}"],
        cwd=scratch_dir,
        check=False,
        capture_output=True,
        timeout=180,
        env_profile=WORKFLOW_CHILD_ENV_PROFILE,
        env_overrides=clean_candidate_env(scratch_dir / "home"),
    )
    fields = command_result.stdout.split()
    if command_result.return_code != 0 or not fields or len(fields[0]) != 40:
        raise CandidateStackPausedError("remote_branch_tip_unverified")
    return fields[0]


def candidate_git_remote(source: dict, candidate: UpstreamCandidate) -> str:
    """返回候选 checkout 的远端 URL：优先本机可信覆盖，否则按 head 仓库生成 HTTPS。"""
    if source.get("git_remote"):
        return str(source["git_remote"])
    return f"https://github.com/{candidate.head_repo_slug or source['slug']}.git"


def formal_git_remote(source: dict) -> str:
    """返回正式来源 checkout 的远端 URL。"""
    return str(source.get("git_remote") or f"https://github.com/{source['slug']}.git")


def service_handle_from_dict(payload: dict | None) -> CandidateServiceHandle | None:
    """把构建返回的字典恢复为类型化服务凭证。"""
    return CandidateServiceHandle.from_dict(payload) if payload is not None else None


def remove_previous_run_dir(
    store: CandidateStore, worktree_path: Path, previous_lease: CandidateLease | None
) -> None:
    """仅删除状态根 ``runs/`` 下属于上一代租约的运行目录，拒绝越界与符号链接。"""
    if previous_lease is None or not previous_lease.run_dir:
        return
    runs_root = (store.state_dir(worktree_path) / "runs").resolve()
    candidate_dir = Path(previous_lease.run_dir)
    try:
        if candidate_dir.is_symlink():
            return
        resolved = candidate_dir.resolve()
        if (
            resolved.parent == runs_root
            and resolved.name.startswith(f"{previous_lease.generation}-")
            and resolved.is_dir()
        ):
            shutil.rmtree(resolved)
    except OSError as exc:
        _logger.info("Could not remove old candidate runtime directory: %s", exc)


def freeze_and_store(
    store: CandidateStore,
    worktree_path: Path,
    lease: CandidateLease,
    report: CandidateReport | None,
) -> None:
    """把旧租约与报告标为失效并归档报告；不清空任何下游源码文件。"""
    store.write_lease(worktree_path, lease)
    if report is not None and report.lease_id == lease.lease_id:
        store.write_report(
            worktree_path,
            replace(
                report,
                status="frozen" if lease.state == "invalidated" else "invalidated",
                invalidated_reason="candidate_binding_changed",
                checks_passed=False,
                child_env=(),
            ),
            archive=True,
        )


def link_task_npm_packages(
    worktree_path: Path,
    process_runner: IProcessRunner,
    child_env: dict[str, str],
    run_dir_text: str,
) -> None:
    """在下游工作树内维护仅指向本任务候选 npm 目录的逐包链接。

    不链接主检出整个 ``node_modules``（避免主检出同名旧包或混入其他依赖），
    只把任务 ``npm-root/node_modules`` 内的包链接到工作树 ``node_modules/<包名>``，
    使工作树内普通 Node 消费者优先解析到本任务候选包。``node_modules`` 已被忽略，
    不进入下游 diff。

    Args:
        worktree_path: 下游工作树路径。
        process_runner: 进程端口（用于查询 worktree 的 info/exclude 路径）。
        child_env: 环境子进程覆盖（含 NODE_PATH）。
        run_dir_text: 本环境独占运行目录。

    Raises:
        CandidateStackPausedError: npm 模块目录不在本报告独占运行目录内或存在冲突实体目录。
    """
    from backend.core.use_cases.cross_repo_candidate_store import CandidateStackPausedError

    npm_modules_text = child_env.get("NODE_PATH", "")
    if not npm_modules_text or not run_dir_text:
        return
    npm_modules = Path(npm_modules_text).resolve()
    run_dir = Path(run_dir_text).resolve()
    if not npm_modules.is_relative_to(run_dir) or not npm_modules.is_dir():
        raise CandidateStackPausedError("npm_modules_outside_task_run_dir")

    exclude_output = process_runner.run(
        ["git", "rev-parse", "--git-path", "info/exclude"],
        cwd=worktree_path,
        check=False,
        capture_output=True,
    )
    if exclude_output.return_code == 0 and exclude_output.stdout.strip():
        exclude_path = Path(exclude_output.stdout.strip())
        if not exclude_path.is_absolute():
            exclude_path = (worktree_path / exclude_path).resolve()
        existing_exclude = (
            exclude_path.read_text(encoding="utf-8") if exclude_path.is_file() else ""
        )
        if "/node_modules/" not in existing_exclude.splitlines():
            exclude_path.parent.mkdir(parents=True, exist_ok=True)
            suffix = "" if not existing_exclude or existing_exclude.endswith("\n") else "\n"
            exclude_path.write_text(
                existing_exclude + suffix + "/node_modules/\n", encoding="utf-8"
            )

    worktree_modules = worktree_path / "node_modules"
    if worktree_modules.is_symlink():
        worktree_modules.unlink()
    worktree_modules.mkdir(parents=True, exist_ok=True)

    for package_entry in sorted(npm_modules.iterdir(), key=lambda path: path.name):
        if package_entry.name.startswith("."):
            continue
        if package_entry.name.startswith("@"):
            scope_link = worktree_modules / package_entry.name
            if scope_link.is_symlink():
                scope_link.unlink()
            scope_link.mkdir(exist_ok=True)
            for scoped_pkg in sorted(package_entry.iterdir(), key=lambda path: path.name):
                if scoped_pkg.name.startswith("."):
                    continue
                _replace_task_package_symlink(scope_link / scoped_pkg.name, scoped_pkg.resolve())
            continue
        _replace_task_package_symlink(
            worktree_modules / package_entry.name, package_entry.resolve()
        )


def _replace_task_package_symlink(link_path: Path, target_dir: Path) -> None:
    """仅替换符号链接；遇到真实目录不覆盖而是失败关闭。"""
    from backend.core.use_cases.cross_repo_candidate_store import CandidateStackPausedError

    if link_path.is_symlink():
        link_path.unlink()
    elif link_path.exists():
        raise CandidateStackPausedError(f"worktree_node_modules_not_task_owned:{link_path.name}")
    link_path.symlink_to(target_dir, target_is_directory=True)


def downstream_diff_violation(
    worktree_path: Path, process_runner: IProcessRunner, spec: DiffCheckSpec
) -> str:
    """检查下游相对其目标基线的 diff 是否含候选路径、地址或锁文件改动。"""
    remote = spec.remote or "origin"
    base_branch = spec.base_branch
    if spec.expected_base_sha is None:
        process_runner.run(
            ["git", "fetch", "--no-tags", remote, base_branch],
            cwd=worktree_path,
            check=False,
            capture_output=True,
        )
    base_ref = f"refs/remotes/{remote}/{base_branch}"
    verify_ref = process_runner.run(
        ["git", "rev-parse", "--verify", "--quiet", base_ref],
        cwd=worktree_path,
        check=False,
        capture_output=True,
    )
    if spec.expected_base_sha is not None and (
        verify_ref.return_code != 0 or verify_ref.stdout.strip() != spec.expected_base_sha
    ):
        return "target_base_unverified_or_changed"
    compare_ref = base_ref if verify_ref.return_code == 0 else base_branch
    merge_base = git_output(process_runner, ["merge-base", "HEAD", compare_ref], worktree_path)
    diff_text = git_output(process_runner, ["diff", "--no-color", merge_base], worktree_path)
    changed_names = git_output(
        process_runner, ["diff", "--name-only", merge_base], worktree_path
    ).splitlines()
    untracked_names = [
        line
        for line in git_output(
            process_runner, ["ls-files", "--others", "--exclude-standard"], worktree_path
        ).splitlines()
        if line.strip()
    ]
    for relative_name in untracked_names:
        if relative_name.startswith(".agent-runner/") or relative_name.startswith("node_modules/"):
            continue
        untracked_file = worktree_path / relative_name
        try:
            if untracked_file.is_file() and untracked_file.stat().st_size <= 1_048_576:
                for content_line in untracked_file.read_text(encoding="utf-8").splitlines():
                    diff_text += "\n+" + content_line
        except (OSError, UnicodeError):
            continue
    leak_reason = diff_forbids_candidate_delivery(
        diff_text,
        candidate_state_dir=str(spec.state_dir.resolve()),
        candidate_head_sha=spec.candidate_head_sha,
    )
    if leak_reason:
        return leak_reason
    tracked_and_untracked = tuple(
        name.strip()
        for name in [*changed_names, *untracked_names]
        if name.strip() and not name.strip().startswith((".agent-runner/", "node_modules/"))
    )
    if diff_touches_lockfiles(tracked_and_untracked):
        return "unexpected_lockfile_change"
    return ""


def is_clean_downstream_tree(worktree_path: Path, process_runner: IProcessRunner) -> bool:
    """检查下游工作树除被忽略的 runner 状态外无未提交改动。"""
    porcelain = git_output(
        process_runner, ["status", "--porcelain", "--untracked-files=normal"], worktree_path
    )
    for status_line in porcelain.splitlines():
        path_part = status_line[3:].strip().strip('"')
        if " -> " in path_part:
            path_part = path_part.split(" -> ", 1)[1]
        if path_part.startswith(".agent-runner/") or path_part.startswith("node_modules"):
            continue
        return False
    return True
