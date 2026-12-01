"""Agent Runner factory functions.

Each ``create_*`` and ``resolve_*`` entrypoint in this package is a thin
wrapper around the underlying engines / infrastructure implementations.
The original ``backend.engines.agent_runner.factory`` module imported
these directly; after the line-split refactor they are routed through
this sub-package while :mod:`backend.engines.agent_runner.factory`
continues to re-export them for backward compatibility.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path
from typing import TYPE_CHECKING, Callable, Sequence

from backend.core.shared.interfaces.agent_output_view import IAgentOutputView
from backend.core.shared.interfaces.agent_runner import IGitHubClient, IProcessRunner
from backend.core.shared.interfaces.machine_identity import IMachineIdentityStore
from backend.core.shared.interfaces.agent_session import (
    IForegroundSessionLauncher,
    IPreviewProcessManager,
)
from backend.core.shared.interfaces.runner_console import (
    IBacklogStore,
    IRepositoryRegistryEditor,
    IRunHistoryStore,
    IRunnerProcessSupervisor,
)
from backend.core.shared.interfaces.runner_recovery import IRunnerRecoveryStore
from backend.core.shared.models.agent_deliberation import DeliberationEvent
from backend.core.shared.models.agent_decision import ReplConfig
from backend.core.shared.models.agent_runner import (
    AppConfig,
    RepositoryRunContext,
)
from backend.core.shared.models.repository_platform import (
    GITEA_PLATFORM,
    RepositoryPlatformConfigurationError,
)
from backend.engines.agent_runner.deliberation_outputs import (
    write_deliberation_outputs,
)
from backend.engines.agent_runner.factories.content_generators import (
    create_content_generator,
    create_planner_runner,
)
from backend.engines.agent_runner.factory_config_builder import (
    build_app_config_from_settings,
)
from backend.engines.agent_runner.factory_repository_resolver import (
    resolve_repository_targets,
    resolve_repository_targets_with_diagnostics,
)
from backend.engines.agent_runner.persistence.github_api_budget_json import (
    JsonGitHubApiBudget,
    resolve_github_api_budget_path,
)
from backend.engines.agent_runner.persistence.loop_state_json import (
    JsonLoopStateStore,
    resolve_loop_state_path,
)
from backend.engines.agent_runner.scheduler.loop_clock import SystemClock
from backend.engines.agent_runner.transcript_runner import create_transcript_runner
from backend.infrastructure.config import settings_sources as _settings_sources
from backend.infrastructure.config.registry_editor import TomlRegistryEditor
from backend.infrastructure.config.repository_settings_editor import (
    TomlRepositoryAutopilotSettingsEditor,
)
from backend.infrastructure.config.settings import (
    AgentRunnerSettings,
    config,
    load_agent_runner_local_settings,
    resolve_project_root_path,
    resolve_registry_config_toml_path,
)
from backend.infrastructure.console.process_supervisor import PidfileProcessSupervisor
from backend.infrastructure.github_client import GitHubCliClient
from backend.infrastructure.gitea_client import (
    GiteaApiClient,
    GiteaRepositoryBinding,
    parse_gitea_remote_url,
)
from backend.infrastructure.logging.logger import logger
from backend.infrastructure.persistence.console_store import SqliteConsoleStore
from backend.infrastructure.persistence.console_store_workflows import SqliteWorkflowRunStore
from backend.infrastructure.persistence.runner_recovery_store import (
    RecoveryStorageError,
    SqliteRunnerRecoveryStore,
)
from backend.infrastructure.process_runner import SubprocessRunner

if TYPE_CHECKING:
    pass

__all__ = [
    "RecoveryStorageError",
    "open_read_only_console_store",
    "build_app_config",
    "build_app_config_from_settings",
    "build_deliberation_config_from_settings",
    "create_content_generator",
    "create_console_store",
    "create_runner_recovery_store",
    "create_workflow_run_store",
    "create_event_sink",
    "create_foreground_session_launcher",
    "create_github_client",
    "create_loop_clock",
    "create_github_api_budget",
    "create_loop_state_store",
    "create_planner_runner",
    "create_preview_process_manager",
    "create_process_runner",
    "create_process_supervisor",
    "create_registry_editor",
    "create_repl_command_executor",
    "create_backlog_store",
    "create_transcript_runner",
    "get_agent_runner_settings",
    "get_agent_runner_status_data",
    "load_fresh_agent_runner_settings",
    "logger",
    "resolve_console_spawn_cwd",
    "resolve_issue_from_prd_target",
    "resolve_repository_targets",
    "resolve_repository_targets_with_diagnostics",
    "write_deliberation_outputs",
]


def build_app_config() -> AppConfig:
    """Convert global pydantic-settings ``AgentRunnerSettings`` to frozen ``AppConfig``."""
    return build_app_config_from_settings(config.agent_runner)


def get_agent_runner_settings() -> AgentRunnerSettings:
    """Return the global ``AgentRunnerSettings`` instance."""
    return config.agent_runner


def load_fresh_agent_runner_settings() -> AgentRunnerSettings:
    """重新从 config.toml 与环境变量加载 ``AgentRunnerSettings``。

    管理终端写回 registry 后，进程级单例 ``config`` 不会自动刷新；
    需要即时反映 registry 变化的读路径（监控 overview、console）应使用
    本函数而非 :func:`get_agent_runner_settings`。
    """
    return AgentRunnerSettings()


def get_agent_runner_status_data() -> dict:
    """Build the status response dict for the FastAPI status endpoint.

    Returns:
        A dictionary with ``daemon_mode``, ``config`` (global runner settings),
        and ``repositories`` (list of per-repository summaries).
    """
    agent_runner_settings = config.agent_runner
    app_config = build_app_config_from_settings(agent_runner_settings)
    repositories = []
    for repo_id in agent_runner_settings.repositories:
        repo = agent_runner_settings.repositories[repo_id]
        base_branch = app_config.git.base_branch
        remote = app_config.git.remote
        if repo.git is not None:
            base_branch = repo.git.base_branch or base_branch
            remote = repo.git.remote or remote
        repositories.append(
            {
                "repo_id": repo_id,
                "display_name": repo.display_name or repo_id,
                "enabled": repo.enabled,
                "base_branch": base_branch,
                "remote": remote,
            }
        )
    return {
        "daemon_mode": False,
        "config": {
            "max_concurrent_issues": app_config.runner.max_concurrent_issues,
            "default_agent": app_config.runner.default_agent,
            "max_recovery_attempts": app_config.runner.max_recovery_attempts,
            "recovery_retry_delay_seconds": (app_config.runner.recovery_retry_delay_seconds),
            "ready_label": app_config.labels.ready,
            "running_label": app_config.labels.running,
            "supervising_label": app_config.labels.supervising,
            "review_label": app_config.labels.review,
            "failed_label": app_config.labels.failed,
            "base_branch": app_config.git.base_branch,
            "remote": app_config.git.remote,
            "auto_merge": app_config.safety.auto_merge,
            "forbidden_path_patterns": list(app_config.safety.forbidden_path_patterns),
            "forbidden_path_exceptions": list(app_config.safety.forbidden_path_exceptions),
            "autopilot_enabled": app_config.autopilot.enabled,
            "autopilot_merge_method": app_config.autopilot.merge_method,
            "autopilot_require_verifier_pass": app_config.autopilot.require_verifier_pass,
            "autopilot_auto_sign_off": app_config.autopilot.auto_sign_off,
            "autopilot_merge_check_timeout_seconds": (
                app_config.autopilot.merge_check_timeout_seconds
            ),
            "pre_pr_review_enabled": app_config.pre_pr_review.enabled,
            "post_pr_supervisor_enabled": app_config.post_pr_supervisor.enabled,
        },
        "repositories": repositories,
    }


def resolve_issue_from_prd_target(
    settings: AgentRunnerSettings,
    *,
    repo_id: str | None = None,
    repo_path_override: str | None = None,
    cwd: Path,
) -> RepositoryRunContext:
    """Resolve the single target repository for ``kc issue create``.

    Defaults to the current Git repository and its repository-local config.

    Args:
        settings: Agent runner settings.
        repo_id: Optional configured repository ID selector.
        repo_path_override: Optional ad-hoc repository path selector.
        cwd: Current working directory.

    Returns:
        A single repository run context.

    Raises:
        ValueError: If both ``repo_id`` and ``repo_path_override`` are provided,
            or if ``repo_id`` does not exist or is disabled.
    """
    contexts = resolve_repository_targets(
        settings,
        repo_id=repo_id,
        repo_path_override=repo_path_override,
        fallback_path=str(cwd),
    )
    return contexts[0]


def create_console_store() -> IRunHistoryStore:
    """创建管理终端的运行历史 / 审计 SQLite 存储。"""
    console_settings = get_agent_runner_settings().console
    return SqliteConsoleStore(console_settings.history_db_path)


def open_read_only_console_store(db_path: str) -> IRunHistoryStore | None:
    """打开已有账本以执行只读诊断。

    Args:
        db_path: 配置中的账本路径。

    Returns:
        只读运行历史端口；账本尚未创建时返回 None。
    """
    history_db_path = Path(db_path).expanduser()
    try:
        history_db_path.stat()
    except FileNotFoundError:
        return None
    return SqliteConsoleStore(history_db_path, read_only=True)


def create_runner_recovery_store() -> IRunnerRecoveryStore:
    """创建与运行历史共用文件的严格恢复账本。"""
    console_settings = get_agent_runner_settings().console
    return SqliteRunnerRecoveryStore(console_settings.history_db_path)


def create_workflow_run_store() -> SqliteWorkflowRunStore:
    """创建与运行历史和恢复账本共用文件的严格工作流存储。"""
    console_settings = get_agent_runner_settings().console
    return SqliteWorkflowRunStore(console_settings.history_db_path)


def create_backlog_store() -> IBacklogStore:
    """创建 backlog 队列 / 设置存储（与 console_store 共用同一个 SQLite 文件）。"""
    console_settings = get_agent_runner_settings().console
    return SqliteConsoleStore(console_settings.history_db_path)


def create_process_supervisor() -> IRunnerProcessSupervisor:
    """创建托管 runner 进程的监管器（pidfile + 日志目录已解析）。

    同时把本进程当前生效的 ``config.toml`` 交给监管器注入子进程的
    ``KEDACODE_CONFIG``：托管子进程的 cwd 是目标仓库，若由它自行按 cwd 解析配置，
    会读到该仓库自己的应用级 ``config.toml``，与面板展示的机器级配置失配。
    """
    console_settings = get_agent_runner_settings().console
    log_dir = Path(console_settings.process_log_dir).expanduser()
    if not log_dir.is_absolute():
        log_dir = resolve_project_root_path() / log_dir
    return PidfileProcessSupervisor(
        registry_path=console_settings.process_registry_path,
        log_dir=log_dir,
        config_path=_settings_sources.resolve_config_toml_path(),
    )


def create_registry_editor() -> IRepositoryRegistryEditor:
    """创建仓库 registry 的受限写回编辑器。

    Registry 是全局共享的，必须固定写入 ``~/.kedacode/config.toml``，而不是
    当前工作目录下搜索到的某个项目级 config.toml。这避免了在目标
    仓库内执行 ``kc init`` 时意外污染该仓库的应用配置。
    """
    return TomlRegistryEditor(resolve_registry_config_toml_path())


def create_repository_autopilot_settings_editor() -> TomlRepositoryAutopilotSettingsEditor:
    """创建仓库本地 ``.kedacode.toml`` 的受限 Autopilot 写回编辑器。

    写回的 round-trip / 原子替换由共享原语
    :func:`backend.infrastructure.config.toml_section_editor.update_toml_table_keys`
    完成（与全局 ``config.toml`` 的写回同一份实现）；本 editor 只把范围收敛到
    ``[agent_runner.autopilot].enabled`` 并补前置校验，见
    :mod:`backend.infrastructure.config.repository_settings_editor`。本工厂只装配
    该 editor，不预设具体仓库路径——写回目标由调用按当前选中的仓库上下文提供。
    """
    return TomlRepositoryAutopilotSettingsEditor()


def resolve_console_spawn_cwd(
    repo_id: str,
    contexts: Sequence[RepositoryRunContext],
) -> Path:
    """托管进程的工作目录：目标仓库自身的路径。

    面板托管的 runner 必须在目标仓库内运行——读取该仓库的 ``.kedacode``（或现存 ``.iar``）状态
    与 git 上下文。全局安装场景下 keda 项目根与目标仓库无关，继续把
    cwd 指向它会让 daemon 在错误目录用一个不存在的 uv 项目启动。
    （``kc registry start`` / ``kc takeover`` 仍以 registry config.toml
    所在目录为 cwd，不经本函数。）

    Args:
        repo_id: 目标仓库 ID。
        contexts: 当前可解析的 enabled 仓库上下文。

    Returns:
        目标仓库的本地路径。

    Raises:
        ValueError: ``repo_id`` 不在 ``contexts`` 中（路由层映射为 4xx）。
    """
    for context in contexts:
        if context.repo_id == repo_id:
            return context.repo_path
    raise ValueError(f"Repository '{repo_id}' is not an enabled registry target.")


def create_process_runner() -> IProcessRunner:
    """Create the run-path process runner.

    返回协议路由执行器：非 plain 输出协议经注册表解析为协议实现，
    ``plain`` / 通用命令委托给内层 ``SubprocessRunner``。返回类型是
    ``IProcessRunner`` 端口，调用方不应依赖 ``SubprocessRunner`` 的
    具体类型。
    """
    from backend.engines.agent_runner.output_protocols import (
        get_output_protocol_registry,
    )
    from backend.engines.agent_runner.protocol_routing_runner import (
        ProtocolRoutingProcessRunner,
    )

    return ProtocolRoutingProcessRunner(
        SubprocessRunner(),
        get_output_protocol_registry(),
    )


def build_deliberation_config_from_settings(
    agent_runner_settings: AgentRunnerSettings,
) -> "AppConfig":  # type: ignore[override]
    """Convert pydantic-settings deliberation config to frozen core config.

    Re-exported for backward compatibility with the original
    ``backend.engines.agent_runner.factory.build_deliberation_config_from_settings``.
    """
    from backend.engines.agent_runner.factory_config_builder import (
        _build_deliberation_config,
    )

    return _build_deliberation_config(agent_runner_settings.deliberation)  # type: ignore[return-value]


def create_event_sink(
    output_dir: Path,
    output_view: IAgentOutputView | None = None,
) -> Callable[[DeliberationEvent], None]:
    """Create an event sink that writes to events.jsonl and shows a summary line.

    Args:
        output_dir: Directory where ``events.jsonl`` is appended.
        output_view: Optional live output view. When provided, the human
            readable summary line is routed through ``output_view.log`` so it
            does not corrupt an active live display; otherwise it is printed.
    """
    import json
    import threading

    events_path = output_dir / "events.jsonl"
    events_path.parent.mkdir(parents=True, exist_ok=True)

    lock = threading.Lock()

    def _sink(event: DeliberationEvent) -> None:
        line = json.dumps(
            {
                "session_id": event.session_id,
                "round": event.round,
                "agent": event.agent,
                "event_type": event.event_type,
                "message": event.message,
                "timestamp": event.timestamp,
            },
            ensure_ascii=False,
        )
        with lock:
            with open(events_path, "a", encoding="utf-8") as f:
                f.write(line + "\n")
        summary = (
            f"[{event.session_id}] round={event.round} agent={event.agent} event={event.event_type}"
        )
        if output_view is not None:
            output_view.log(summary)
        else:
            print(summary)

    return _sink


_GITHUB_API_BUDGETS: dict[Path, JsonGitHubApiBudget] = {}


def _process_source_label() -> str:
    """用启动命令的前两段（如 ``kc daemon``）标记本进程，作为用量账本的来源。"""
    command_parts = [Path(sys.argv[0]).name, *sys.argv[1:2]] if sys.argv and sys.argv[0] else []
    return " ".join(part for part in command_parts if part and not part.startswith("-"))


def create_github_api_budget() -> JsonGitHubApiBudget:
    """返回本进程共用的 GitHub API 额度预算（按账本路径各一个实例）。

    同一进程里的所有 client 共用一个实例，计数才能攒在一起批量落盘；跨进程的
    共享靠账本文件本身。
    """
    budget_path = resolve_github_api_budget_path().resolve()
    if budget_path not in _GITHUB_API_BUDGETS:
        _GITHUB_API_BUDGETS[budget_path] = JsonGitHubApiBudget(
            budget_path, source=_process_source_label()
        )
    return _GITHUB_API_BUDGETS[budget_path]


def create_github_client(
    repo_path: Path,
    process_runner: IProcessRunner | None = None,
    *,
    bypass_budget_pause: bool = False,
    request_timeout_seconds: int | None = None,
) -> IGitHubClient:
    """按仓库声明的平台创建代码托管客户端。

    Args:
        repo_path: 代码托管平台操作所在的仓库目录。
        process_runner: 可选的子进程执行器。
        bypass_budget_pause: 是否只绕过预算暂停闸门，API 调用仍会记账。
        request_timeout_seconds: 未单独指定超时的 gh 命令默认时限。

    Returns:
        按仓库声明的平台创建的代码平台客户端。

    Raises:
        ValueError: 仓库本地配置无效。
        RepositoryPlatformConfigurationError: Gitea 发布远端、机器登记或令牌配置无效。
    """
    repository_settings = load_agent_runner_local_settings(repo_path)
    if repository_settings is not None and repository_settings.platform == GITEA_PLATFORM:
        machine_settings = load_fresh_agent_runner_settings()
        repository_remote_name = (
            repository_settings.git.remote
            if repository_settings.git is not None
            else machine_settings.git.remote
        )
        remote_url_result = (process_runner or SubprocessRunner()).run(
            ["git", "remote", "get-url", "--push", repository_remote_name],
            cwd=repo_path,
            check=False,
        )
        if remote_url_result.return_code != 0 or not remote_url_result.stdout.strip():
            raise RepositoryPlatformConfigurationError(
                f"Cannot read publishing Git remote {repository_remote_name!r} from "
                f"repository {repo_path}. Configure [agent_runner.git].remote or add that remote."
            )
        parsed_remote = parse_gitea_remote_url(remote_url_result.stdout)
        if parsed_remote is None:
            raise RepositoryPlatformConfigurationError(
                f"Cannot determine the Gitea host and owner/repo from publishing remote "
                f"{repository_remote_name!r} in {repo_path}."
            )
        remote_hostname, owner_repo = parsed_remote
        matched_instance = next(
            (
                instance_settings
                for instance_settings in machine_settings.gitea_instances
                if instance_settings.hostname == remote_hostname
            ),
            None,
        )
        if matched_instance is None:
            raise RepositoryPlatformConfigurationError(
                f"Gitea host {remote_hostname!r} is not registered in the machine config. "
                "Add agent_runner.gitea_instances entries with base_url and token_env to your "
                "local KedaCode config.toml before using this repository."
            )
        gitea_token = os.environ.get(matched_instance.token_env)
        if not gitea_token or not gitea_token.strip():
            raise RepositoryPlatformConfigurationError(
                f"Gitea token environment variable {matched_instance.token_env!r} is unset "
                "or empty; set it before making Gitea requests."
            )
        return GiteaApiClient(
            GiteaRepositoryBinding(
                repo_path=repo_path,
                base_url=matched_instance.base_url,
                host=remote_hostname,
                owner_repo=owner_repo,
            ),
            token=gitea_token,
            process_runner=process_runner,
        )

    return GitHubCliClient(
        repo_path,
        process_runner,
        recovery_store=create_runner_recovery_store(),
        api_budget=create_github_api_budget(),
        bypass_budget_pause=bypass_budget_pause,
        request_timeout_seconds=request_timeout_seconds,
    )


def create_machine_identity_store() -> IMachineIdentityStore:
    """Create the infrastructure adapter for the persistent machine identity."""
    from backend.infrastructure.machine_identity_store import MachineIdentityStore

    return MachineIdentityStore()


def create_repl_command_executor(
    process_runner: SubprocessRunner | None = None,
    config: ReplConfig | None = None,
):
    """Create a :class:`ReplCommandExecutor` for the REPL entrypoint.

    Imports the executor lazily to avoid a hard dependency from this
    module's import time. ``config`` defaults to the merged global
    ReplConfig (``config.agent_runner.repl`` translated via
    ``build_app_config``).
    """
    from backend.engines.agent_runner.repl_command_executor import (
        ReplCommandExecutor,
    )

    if config is None:
        config = build_app_config().repl
    return ReplCommandExecutor(process_runner=process_runner or SubprocessRunner(), config=config)


def create_loop_state_store(state_path: Path | None = None) -> JsonLoopStateStore:
    """Create a JSON-backed loop state store.

    Args:
        state_path: Optional override for the on-disk JSON path. Defaults
            to ``~/.kedacode/loop-state.json``.

    Returns:
        A :class:`JsonLoopStateStore` instance.
    """
    return JsonLoopStateStore(state_path or resolve_loop_state_path())


def create_loop_clock() -> SystemClock:
    """Create the production wall-clock implementation for the loop daemon."""
    return SystemClock()


def create_foreground_session_launcher() -> IForegroundSessionLauncher:
    """创建裸 ``kc`` 原生执行器会话的前台启动器。

    与 :func:`create_process_runner` 的分工是刻意的：本启动器**不捕获输出**，
    provider 继承当前终端的 stdin/stdout/stderr，因此拿到真实 TTY。
    """
    from backend.infrastructure.foreground_session_launcher import (
        SubprocessForegroundSessionLauncher,
    )

    return SubprocessForegroundSessionLauncher()


def create_preview_process_manager() -> IPreviewProcessManager:
    """创建按需项目预览的受管进程管理器（记录落在本机状态目录）。"""
    from backend.infrastructure.preview_process_manager import (
        SubprocessPreviewProcessManager,
    )

    return SubprocessPreviewProcessManager()
