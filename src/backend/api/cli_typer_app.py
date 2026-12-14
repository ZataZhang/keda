"""Typer app definition and shared option types.

Owns the :data:`app` instance, every sub-application (``labels_app``,
``issue_app``, ``registry_app``, ``daemon_app``, ``worktree_app``,
``workflow_app``, ``loop_app``, ``completion_app``, ``desktop_app``), the shared
``Annotated[...]`` option types, and the small ``_run_typer_*`` /
``_typer_selector_options`` helpers used by every Typer command module
under :mod:`backend.api.cli_typer_*`.

The command implementations live in the per-domain modules
(:mod:`backend.api.cli_typer_init`, :mod:`backend.api.cli_typer_runner`,
…) and are imported for side effects at the bottom of this file so the
Typer decorators register against :data:`app` before :func:`main` is
called.
"""

from __future__ import annotations

import argparse
import os
import sys
from enum import Enum
from typing import Annotated, Any

import typer
from typer import _click as typer_click

from backend.api.cli import _run_parsed_command, error_console
from backend.api.cli_agent_hint import maybe_prompt_for_agent_setup
from backend.api.cli_completion import (
    maybe_prompt_for_completion_setup,
    register_completion_commands,
)
from backend.api.cli_desktop import (
    maybe_prompt_for_desktop_app_setup,
    register_desktop_commands,
)
from backend.api.cli_exit_codes import EXIT_CODE_HELP, ExitCode
from backend.api.cli_output import (
    OUTPUT_FORMAT_JSON,
    CliError,
    OutputFormat,
    machine_output_requested,
    render_cli_error,
)
from backend.api.cli_startup_skill_sync import startup_skill_sync
from backend.api.cli_update_check import startup_update_check
from backend.api.version_info import resolve_keda_version
from backend.core.shared.models import product_identity

__all__ = [
    "AllRepositoriesOption",
    "ConfigOption",
    "ConcurrencyOption",
    "DaemonIntervalOption",
    "IssueAgentChoice",
    "IssueTypeChoice",
    "JsonOutputOption",
    "LogsKindChoice",
    "MaxIssuesOption",
    "OutputFormat",
    "OutputOption",
    "RepoIdOption",
    "ModelIdOption",
    "ModelPresetOption",
    "ReasoningEffortOption",
    "RepoOption",
    "RunAgentChoice",
    "RunAgentOption",
    "_HELP_CONTEXT",
    "_app_callback",
    "_enum_value",
    "_run_typer_command",
    "_typer_preset_options",
    "_run_typer_repository_command",
    "_typer_selector_options",
    "app",
    "agent_app",
    "auth_app",
    "completion_app",
    "desktop_app",
    "config_app",
    "container_app",
    "console_app",
    "daemon_app",
    "evidence_app",
    "eval_app",
    "issue_app",
    "labels_app",
    "loop_app",
    "memory_app",
    "memory_worker_app",
    "main",
    "preview_app",
    "registry_app",
    "backlog_app",
    "skill_app",
    "worktree_app",
    "workflow_app",
]


def _registered_agent_names() -> tuple[str, ...]:
    """已注册 agent 名（Typer 枚举的取值来源），配置加载失败回落内置默认。"""
    from backend.api.cli_parser_options import registered_agent_names

    return registered_agent_names()


def _build_agent_choice_enum(
    enum_name: str,
    *,
    prefix: tuple[str, ...],
    suffix: tuple[str, ...] = (),
) -> type[Enum]:
    """从 agent 注册表动态构建 ``--agent`` choices 枚举。

    取值集合 = 路由别名（auto / none）+ 注册表 agent 名；配置注册的
    新 agent 无需改代码即可出现在 ``--agent`` 的合法值里。
    """
    members = {name: name for name in (*prefix, *_registered_agent_names(), *suffix)}
    return Enum(enum_name, members, type=str)  # type: ignore[no-any-return]


RunAgentChoice = _build_agent_choice_enum("RunAgentChoice", prefix=("auto",))
"""Agent choices accepted by runner commands（注册表派生）."""

IssueAgentChoice = _build_agent_choice_enum("IssueAgentChoice", prefix=("auto",), suffix=("none",))
"""Agent labels accepted by issue creation commands（注册表派生）."""


class IssueTypeChoice(str, Enum):
    """Issue type labels accepted by PRD issue creation."""

    feature = "feature"
    refactor = "refactor"
    bug = "bug"


class LogsKindChoice(str, Enum):
    """Kind selector for ``kc logs``; legacy process kind stays accepted."""

    daemon = "daemon"


_HELP_CONTEXT = {"help_option_names": ["-h", "--help"]}

app = typer.Typer(
    name=product_identity.PRIMARY_COMMAND_NAME,
    help=f"{product_identity.PRODUCT_DISPLAY_NAME} CLI.\n\n{EXIT_CODE_HELP}",
    no_args_is_help=False,
    rich_markup_mode="rich",
    context_settings=_HELP_CONTEXT,
)
labels_app = typer.Typer(
    help="Manage GitHub labels.", no_args_is_help=True, context_settings=_HELP_CONTEXT
)
issue_app = typer.Typer(
    help="Create and manage GitHub Issues.",
    no_args_is_help=True,
    context_settings=_HELP_CONTEXT,
)
pr_app = typer.Typer(
    help="Manage pull requests.", no_args_is_help=True, context_settings=_HELP_CONTEXT
)
completion_app = typer.Typer(
    help="Manage shell completion.",
    no_args_is_help=True,
    context_settings=_HELP_CONTEXT,
)
desktop_app = typer.Typer(
    help="Install the macOS menu bar app.",
    no_args_is_help=True,
    context_settings=_HELP_CONTEXT,
)
worktree_app = typer.Typer(
    help="Manage KedaCode-owned Git worktrees for the current repository.",
    no_args_is_help=True,
    context_settings=_HELP_CONTEXT,
)
registry_app = typer.Typer(
    help="Manage the repository registry in config.toml.",
    no_args_is_help=True,
    context_settings=_HELP_CONTEXT,
)
daemon_app = typer.Typer(
    help="Run the agent runner continuously or inspect daemon status.",
    no_args_is_help=False,
    context_settings=_HELP_CONTEXT,
)
workflow_app = typer.Typer(
    help="Install and manage bundled workflow templates.",
    no_args_is_help=True,
    context_settings=_HELP_CONTEXT,
)
loop_app = typer.Typer(
    help="Register and manage recurring task generators.",
    no_args_is_help=True,
    context_settings=_HELP_CONTEXT,
)
memory_app = typer.Typer(
    help="View and manage local loop memory.",
    no_args_is_help=True,
    context_settings=_HELP_CONTEXT,
)
memory_worker_app = typer.Typer(
    help="Manage the single local memory worker.",
    no_args_is_help=True,
    context_settings=_HELP_CONTEXT,
)
backlog_app = typer.Typer(
    help="Drive the backlog scheduler manually.",
    no_args_is_help=True,
    context_settings=_HELP_CONTEXT,
)
config_app = typer.Typer(
    help="Maintain local configuration and migrate older installations.",
    no_args_is_help=True,
    context_settings=_HELP_CONTEXT,
)
container_app = typer.Typer(
    help="Manage the KedaCode runner container (auth import, up, down, logs, gc).",
    no_args_is_help=True,
    context_settings=_HELP_CONTEXT,
)
console_app = typer.Typer(
    help="Serve the bundled Agent Runner web console (API + panel).",
    no_args_is_help=False,
    context_settings=_HELP_CONTEXT,
)
agent_app = typer.Typer(
    help="Inspect registered agents and choose or register the ones to run.",
    no_args_is_help=True,
    context_settings=_HELP_CONTEXT,
)
auth_app = typer.Typer(
    help="Manage the container-side authentication snapshot.",
    no_args_is_help=True,
    context_settings=_HELP_CONTEXT,
)
skill_app = typer.Typer(
    help="Install and refresh the packaged and remote-template user-level Skills.",
    no_args_is_help=True,
    context_settings=_HELP_CONTEXT,
)
preview_app = typer.Typer(
    help="Manage the on-demand local preview server for the current repository.",
    no_args_is_help=True,
    context_settings=_HELP_CONTEXT,
)
evidence_app = typer.Typer(
    help="Check Realistic Validation evidence locally with the delivery gate's own judgment.",
    no_args_is_help=True,
    context_settings=_HELP_CONTEXT,
)
monitor_app = typer.Typer(
    help="Refresh GitHub state in the local Console snapshot.",
    no_args_is_help=True,
    context_settings=_HELP_CONTEXT,
)
eval_app = typer.Typer(
    help="校准题库、运行本地等时限模型对照并查看报告。",
    no_args_is_help=True,
    context_settings=_HELP_CONTEXT,
)
employee_app = typer.Typer(
    help="创建数字员工、私聊派发任务并管理双向 Webhook。",
    no_args_is_help=True,
    context_settings=_HELP_CONTEXT,
)
container_app.add_typer(auth_app, name="auth")
app.add_typer(labels_app, name="labels")
app.add_typer(issue_app, name="issue")
app.add_typer(pr_app, name="pr")
app.add_typer(completion_app, name="completion")
register_completion_commands(completion_app)
app.add_typer(desktop_app, name="desktop")
register_desktop_commands(desktop_app)
app.add_typer(worktree_app, name="worktree")
app.add_typer(registry_app, name="registry")
app.add_typer(daemon_app, name="daemon")
app.add_typer(workflow_app, name="workflow")
app.add_typer(loop_app, name="loop")
memory_app.add_typer(memory_worker_app, name="worker")
app.add_typer(memory_app, name="memory")
app.add_typer(backlog_app, name="backlog")
app.add_typer(config_app, name="config")
app.add_typer(container_app, name="container")
app.add_typer(console_app, name="console")
app.add_typer(agent_app, name="agent")
app.add_typer(skill_app, name="skill")
app.add_typer(preview_app, name="preview")
app.add_typer(evidence_app, name="evidence")
app.add_typer(eval_app, name="eval")
app.add_typer(employee_app, name="employee")
app.add_typer(monitor_app, name="monitor")

RepoOption = Annotated[str | None, typer.Option("--repo", help="Target repository path.")]
RepoIdOption = Annotated[
    str | None, typer.Option("--repo-id", help="Target configured repository ID.")
]
#: 机读契约共享旗标：``--output {table,json}`` 为主形态，``--json`` 为等价别名。
#: 默认 ``table`` —— 机器模式必须显式声明（不做非 TTY 自动切 JSON）。
OutputOption = Annotated[
    OutputFormat,
    typer.Option("--output", help="Output format: table|json."),
]
JsonOutputOption = Annotated[
    bool,
    typer.Option("--json", help="Alias of --output json (stdout carries data only)."),
]
ConfigOption = Annotated[
    str | None,
    typer.Option(
        "--config",
        help="Deprecated: config is loaded from config.toml and env vars.",
    ),
]
AllRepositoriesOption = Annotated[
    bool,
    typer.Option(
        "--all",
        help="Process all enabled configured repositories.",
    ),
]
RunAgentOption = Annotated[
    RunAgentChoice,
    typer.Option("--agent", help="Agent runner to use."),
]
#: 生命周期锚定入口共享的模型预设一次性覆盖旗标（--preset/--model/--reasoning-effort）。
ModelPresetOption = Annotated[
    str | None,
    typer.Option(
        "--preset",
        help="Anchor this command's lifecycle stage to a named model preset (one-shot).",
    ),
]
ModelIdOption = Annotated[
    str | None,
    typer.Option("--model", help="One-shot model id override for the preset / binding."),
]
ReasoningEffortOption = Annotated[
    str | None,
    typer.Option(
        "--reasoning-effort",
        help="One-shot reasoning effort override for the preset / binding.",
    ),
]


def _typer_preset_options(
    *,
    preset: str | None,
    model: str | None,
    reasoning_effort: str | None,
) -> dict[str, str | None]:
    """把模型预设覆盖旗标组装成 dispatch kwargs（未传时全 ``None``）。"""
    return {"preset": preset, "model": model, "reasoning_effort": reasoning_effort}


MaxIssuesOption = Annotated[
    int | None,
    typer.Option(
        "--max-issues",
        help="Maximum number of Issues this one-shot command processes (default: 1).",
    ),
]
#: daemon 已不接受 --max-issues：保留隐藏选项只为给出改用 --concurrency 的明确报错。
RetiredDaemonMaxIssuesOption = Annotated[
    int | None,
    typer.Option("--max-issues", hidden=True, help="Retired; use --concurrency."),
]
DaemonIntervalOption = Annotated[
    int | None,
    typer.Option("--interval", help="Polling interval."),
]
ConcurrencyOption = Annotated[
    int | None,
    typer.Option(
        "--concurrency",
        help=(
            "Parallel limit: at most N Issues run at once per repository, backfilled "
            "every polling interval (default: the Backlog page setting, else "
            "[agent_runner.runner].max_concurrent_issues; 1 = sequential)."
        ),
    ),
]


def _enum_value(value: str | Enum) -> str:
    """Return a plain string for Typer enum values."""
    if isinstance(value, Enum):
        return str(value.value)
    return str(value)


def _typer_selector_options(
    ctx: typer.Context,
    *,
    repo: str | None,
    repo_id: str | None,
    config: str | None,
) -> dict[str, str | None]:
    """Merge command-level repository selectors with top-level selectors."""
    context_values = ctx.obj or {}
    return {
        "repo": repo if repo is not None else context_values.get("repo"),
        "repo_id": repo_id if repo_id is not None else context_values.get("repo_id"),
        "config": config if config is not None else context_values.get("config"),
    }


def _run_typer_command(command: str, **kwargs: Any) -> int:
    """Convert Typer command arguments to the dispatch namespace."""
    namespace_kwargs = {"config": None, **kwargs}
    return _run_parsed_command(argparse.Namespace(command=command, **namespace_kwargs))


def _run_typer_repository_command(
    ctx: typer.Context,
    command: str,
    *,
    repo: str | None,
    repo_id: str | None,
    config: str | None,
    **kwargs: Any,
) -> int:
    """Run a command that accepts repository selector options."""
    selector_options = _typer_selector_options(ctx, repo=repo, repo_id=repo_id, config=config)
    return _run_typer_command(command, **selector_options, **kwargs)


@app.callback(invoke_without_command=True)
def _app_callback(
    ctx: typer.Context,
    repo: RepoOption = None,
    repo_id: RepoIdOption = None,
    config: ConfigOption = None,
    agent: Annotated[
        RunAgentChoice | None,
        typer.Option(
            "--agent",
            help="Override the native executor for the bare `kc` entrypoint. "
            "Accepts any registered agent name (see `kc agent list`); "
            "'auto' falls back to [agent_session].default_agent.",
        ),
    ] = None,
) -> int | None:
    """Store top-level options and dispatch the no-arg native executor entrypoint."""
    ctx.obj = {"repo": repo, "repo_id": repo_id, "config": config}
    if ctx.invoked_subcommand is not None:
        return None
    # No subcommand and the user did not pass --help. The native executor entry
    # only makes sense inside an interactive terminal (the provider owns the
    # TTY); otherwise fall back to Typer's standard help-and-exit behaviour so
    # CI / pipe-driven scripts keep working. The legacy Keda REPL stays at
    # `kc repl`.
    agent_override = _enum_value(agent) if agent is not None else None
    if sys.stdin.isatty():
        # 执行器退出码必须原样交回：裸 kc 就是那个进程，包装层重新解释等于吞掉失败。
        return _run_typer_command(
            "session",
            repo=repo,
            repo_id=repo_id,
            config=config,
            agent=agent_override,
        )
    typer.echo(ctx.get_help())
    raise typer.Exit(code=1)


# Side-effect imports: register every Typer command against ``app`` and the
# sub-apps defined above. Keep them after the ``_app_callback`` definition so
# the decorators can reach the registry, options, and helpers.
#
# Import order matters: Typer preserves the order in which commands register
# on a Typer app. The original ``cli_typer`` module defined commands in this
# order: init → registry → labels → issue → run/loop-daemon
# → logs → recover/blocked-continue → ask/repl/deliberate → worktree/workflow
# → takeover → loop. New read-only commands are appended after that baseline;
# ``cli_typer_schema`` stays last so it does not reorder existing entries.
from backend.api import (  # noqa: E402,F401
    cli_typer_init,
    cli_typer_registry,
    cli_typer_labels,
    cli_typer_issue,
    cli_typer_monitor,
    cli_typer_pr,
    cli_typer_runner,
    cli_typer_recover,
    cli_typer_agent,
    cli_typer_worktree,
    cli_typer_workflow,
    cli_typer_container,
    cli_typer_takeover,
    cli_typer_loop,
    cli_typer_memory,
    cli_typer_backlog,
    cli_typer_config,
    cli_typer_console,
    cli_typer_tokens,
    cli_typer_lifecycle,
    cli_typer_skill,
    cli_typer_preview,
    cli_typer_browser,
    cli_typer_peers,
    cli_typer_evidence,
    cli_typer_eval,
    cli_typer_employee,
    cli_typer_events,
    cli_typer_schema,
)


def _render_click_exception(exc: typer_click.exceptions.ClickException) -> int:
    """把 click 解析/用法错误落成 FR-4 的结构化 envelope（机器模式）。

    PRD oracle「任意命令在 JSON 模式下的失败」覆盖解析期失败：agent 把旗标
    写错时恰恰最需要结构化错误。错误名按 click 的 ``exit_code`` 归位
    （``UsageError`` 为 ``2`` → ``usage_error``，其余 click 错误未分类为
    ``1`` → ``error``）；``UsageError`` 携带 ``ctx``，据此给出
    ``kc <命令路径> --help`` 建议。

    Args:
        exc: click 抛出的异常（未知旗标、枚举拒绝、缺必填参数等）。

    Returns:
        click 自带的进程退出码，envelope 的 ``exit_code`` 与其一致。
    """
    exit_code = exc.exit_code if isinstance(exc.exit_code, int) else int(ExitCode.GENERAL)
    code = ExitCode.USAGE if exit_code == int(ExitCode.USAGE) else ExitCode.GENERAL
    context = getattr(exc, "ctx", None)
    help_command = (
        context.command_path if context is not None else product_identity.PRIMARY_COMMAND_NAME
    )
    return render_cli_error(
        CliError(
            exc.format_message(),
            code=code,
            suggestion=f"{help_command} --help",
            retryable=False,
        ),
        fmt=OUTPUT_FORMAT_JSON,
    )


def main(argv: list[str] | None = None) -> int:
    """Run the Typer-powered CLI (``kc``; also installed as ``kedacode``)."""
    args = list(sys.argv[1:] if argv is None else argv)
    # 账本诊断也在交互终端中保持离线，不启动安装、更新或技能同步。
    reads_failure_history = any(
        parent == "daemon" and child == "failures" for parent, child in zip(args, args[1:])
    )
    reads_events = bool(args) and args[0] == "events"
    # 根选项可能位于子命令前，不能把其他命令参数里的 eval replay 当作回放。
    offset = 0
    while offset < len(args):
        option, separator, _ = args[offset].partition("=")
        if option not in {"--repo", "--repo-id", "--config", "--agent"}:
            break
        offset += 1 if separator else 2
    if args[offset : offset + 1] == ["--"]:
        offset += 1
    offline = (
        reads_failure_history or reads_events or args[offset : offset + 2] == ["eval", "replay"]
    )
    if not offline:
        maybe_prompt_for_desktop_app_setup(args)
        if maybe_prompt_for_completion_setup(args):
            return 0
        # 首启 Agent 可用性提示（FR-4）：一次性、写 stderr、永不阻断本轮命令。
        maybe_prompt_for_agent_setup(args)
    # Typer/Click 会在调用根回调前把空参数处理成成功的帮助输出；保留裸命令既有的
    # no-TTY 非零退出语义，TTY 下直接交给原生会话。
    if not args and product_identity.COMPLETION_ENV_VAR_NAME not in os.environ:
        if sys.stdin.isatty():
            return _run_typer_command(
                "session",
                repo=None,
                repo_id=None,
                config=None,
                agent=None,
            )
        app(
            args=["--help"],
            prog_name=product_identity.PRIMARY_COMMAND_NAME,
            complete_var=product_identity.COMPLETION_ENV_VAR_NAME,
            standalone_mode=False,
        )
        return 1
    if "--version" in args or "-V" in args:
        typer.echo(f"{product_identity.PRIMARY_COMMAND_NAME} {resolve_keda_version()}")
        return 0
    # 启动更新检查（Issue #264）：内部自带全部跳过判定——机器模式、补全协议、
    # --help、非 TTY、显式关闭都在这条路径上原样不发生。
    if not offline:
        startup_update_check(args)
        # 随包操作技能仅在版本变化时自动刷新，且不阻断命令。
        startup_skill_sync(args)
    try:
        result = app(
            args=args,
            prog_name=product_identity.PRIMARY_COMMAND_NAME,
            complete_var=product_identity.COMPLETION_ENV_VAR_NAME,
            standalone_mode=False,
        )
    except typer_click.exceptions.NoArgsIsHelpError:
        return 0
    except typer_click.exceptions.ClickException as exc:
        # 解析期失败在机器模式下也必须落 FR-4 envelope（PRD「任意命令在
        # JSON 模式下的失败」oracle）；人类模式保持 click 原文逐字节不变。
        if machine_output_requested(args):
            return _render_click_exception(exc)
        exc.show()
        return exc.exit_code
    # Abort 必须走 typer 公开 API：typer 0.27 起私有 `_click.exceptions` 不再导出 Abort，
    # 而 typer.Abort 在新旧版本都与实际抛出的类保持同一身份。
    except typer.Abort:
        error_console.print("[red]Aborted.[/]")
        return 1
    except SystemExit as exc:
        if isinstance(exc.code, int):
            return exc.code
        return 1
    return int(result or 0)
