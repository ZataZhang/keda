"""CLI handlers for the ``kc loop`` subcommand.

The argparse / Typer surfaces in :mod:`backend.api.cli_parser` and
:mod:`backend.api.cli_typer` delegate the actual work to the helpers in
this module. The handlers stay focused on argument translation, the use
cases in :mod:`backend.core.use_cases.loop_*` are responsible for the
business logic.
"""

from __future__ import annotations

import argparse
import logging
import re
import shlex
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from collections.abc import Callable, Mapping
from typing import Any

from backend.api.cli_exit_codes import ExitCode
from backend.api.cli_utils import format_local_display_time
from backend.api.cli_output import (
    OUTPUT_FORMAT_JSON,
    OUTPUT_FORMAT_TABLE,
    CliError,
    emit,
    resolve_output_format,
)
from backend.core.shared.models import product_identity
from backend.core.shared.interfaces.agent_runner import (
    IContentGenerator,
    IGitHubClient,
    IProcessRunner,
)
from backend.core.shared.interfaces.loop_scheduler import ILoopClock, ILoopStateStore
from backend.core.shared.models.agent_runner import AgentSpec, LabelConfig
from backend.core.shared.models.loop import LoopFireResult, LoopSchedule, LoopScheduleKind, LoopTask
from backend.core.use_cases.agent_runner_factory import build_app_config
from backend.core.use_cases.loop_create import (
    LoopAlreadyExistsError,
    cancel_loop,
    create_loop_from_recipe,
    list_loops,
)
from backend.core.use_cases.loop_fire import LoopFireDependencies, fire_loop_with_dependencies
from backend.core.use_cases.loop_daemon import resolve_loop_memory_enabled
from backend.core.use_cases.loop_recipe import parse_loop_recipe

_logger = logging.getLogger(__name__)

# Re-use the slug pattern from the loop_recipe module so we can validate
# loop ids supplied on the CLI before consulting the recipe file.
_SLUG_PATTERN = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")


@dataclass(frozen=True)
class LoopFireContext:
    """为 CLI 单次运行与常驻调度共享真实 loop 执行入口。"""

    github_client_factory: Callable[[Path], IGitHubClient]
    process_runner: IProcessRunner
    clock: ILoopClock
    repo_resolver: Callable[[LoopTask], Path]
    content_generator_factory: Callable[[Path], IContentGenerator | None] | None = None
    labels_config: LabelConfig | None = None
    agents: Mapping[str, AgentSpec] | None = None
    memory_enabled_resolver: Callable[[LoopTask], bool] | None = None
    publication_config_resolver: Callable[[LoopTask], Any] | None = None

    def fire(
        self,
        task: LoopTask,
        *,
        state_store: ILoopStateStore,
        dry_run: bool = False,
    ) -> LoopFireResult:
        """解析仓库与开关，并执行共享的 core loop fire 用例。"""
        repo_path = self.repo_resolver(task)
        content_generator = (
            self.content_generator_factory(repo_path)
            if self.content_generator_factory is not None
            else None
        )
        return fire_loop_with_dependencies(
            task,
            LoopFireDependencies(
                repo_path=repo_path,
                github_client=self.github_client_factory(repo_path),
                process_runner=self.process_runner,
                state_store=state_store,
                clock=self.clock,
                content_generator=content_generator,
                labels_config=self.labels_config,
                publication_config=(
                    self.publication_config_resolver(task)
                    if self.publication_config_resolver
                    else None
                ),
                agents=self.agents,
                dry_run=dry_run,
            ),
            memory_enabled=resolve_loop_memory_enabled(task, self.memory_enabled_resolver),
        )


# ---------------------------------------------------------------------------
# Schedule helpers
# ---------------------------------------------------------------------------


def build_schedule_from_args(parsed: argparse.Namespace) -> LoopSchedule | None:
    """Translate CLI ``--cron`` / ``--every`` flags into a :class:`LoopSchedule`.

    Args:
        parsed: The argparse namespace with optional ``cron`` and ``every`` fields.

    Returns:
        A :class:`LoopSchedule`, or ``None`` when neither flag was provided.

    Raises:
        ValueError: When both flags are supplied, or when both are missing.
    """
    cron_expression = getattr(parsed, "cron", None)
    every_expression = getattr(parsed, "every", None)
    if cron_expression and every_expression:
        raise ValueError("--cron and --every are mutually exclusive.")
    if cron_expression:
        return LoopSchedule(kind=LoopScheduleKind.CRON, expression=cron_expression.strip())
    if every_expression:
        # ``1d`` short-form: callers may pass ``"1d"`` and expect cron-style
        # ``"0 0 * * *"`` semantics. Use the parser to validate the format.
        return LoopSchedule.from_expression(every_expression.strip())
    return None


def _format_task_row(task: LoopTask) -> str:
    """Render a single loop entry as a fixed-width row for the table output."""
    schedule = f"{task.schedule.kind.value}:{task.schedule.expression}"
    enabled = "yes" if task.enabled else "no"
    next_fire = format_local_display_time(task.next_fire_at) or "—"
    row_text = (
        f"{task.id:<24} {task.repo_id:<24} {schedule:<28} "
        f"enabled={enabled:<3} next_fire={next_fire}"
    )
    if task.last_skip_reason:
        row_text += f"\n{'':<24} ↳ 最近未造票: {task.last_skip_reason}"
    return row_text


def _print_loop_table(tasks: list[LoopTask]) -> None:
    """Print a human-readable loop table to stdout."""
    if not tasks:
        print("No loops registered. Use `kc loop create` to add one.")
        return
    header = f"{'id':<24} {'repo_id':<24} {'schedule':<28} {'enabled':<10} next_fire"
    print(header)
    print("-" * len(header))
    for task in tasks:
        print(_format_task_row(task))


# ---------------------------------------------------------------------------
# Argument validators (reused by Typer and argparse paths)
# ---------------------------------------------------------------------------


def validate_recipe_path(recipe_path: str) -> Path:
    """Validate that the recipe path exists and is a file.

    Args:
        recipe_path: User-supplied path string.

    Returns:
        Resolved :class:`Path`.

    Raises:
        FileNotFoundError: When the file does not exist.
    """
    resolved = Path(recipe_path).expanduser().resolve()
    if not resolved.is_file():
        raise FileNotFoundError(f"Loop recipe not found: {resolved}")
    return resolved


# ---------------------------------------------------------------------------
# CLI command implementations
# ---------------------------------------------------------------------------


def _resolve_loop_repo_id(parsed: argparse.Namespace, recipe_repo_id: str) -> str:
    """Return the explicit ``--repo-id`` from the CLI or the recipe's default."""
    explicit = getattr(parsed, "loop_repo_id", None)
    if explicit:
        return explicit
    return recipe_repo_id


def _resolve_loop_repo_path(parsed: argparse.Namespace) -> Path | None:
    """Return the explicit ``--repo`` path from the CLI, if any."""
    repo_path = getattr(parsed, "loop_repo", None)
    if not repo_path:
        return None
    return Path(repo_path).expanduser().resolve()


def run_loop_create_command(
    parsed: argparse.Namespace,
    *,
    state_store_factory,
) -> int:
    """Implement ``kc loop create`` for both argparse and Typer paths.

    Args:
        parsed: The argparse namespace.
        state_store_factory: Callable returning a fresh state store.

    Returns:
        Exit code (0 on success).

    Raises:
        CliError: 参数不合法（USAGE）、recipe 与命令行 id 不一致（USAGE）、
            同名 loop 已注册（CONFLICT，可用 ``--force`` 覆盖）。
    """
    loop_id = getattr(parsed, "loop_id", None)
    if not loop_id:
        raise CliError(
            "loop id is required.",
            code=ExitCode.USAGE,
            suggestion="kc loop create <kebab-case-id> --recipe <path>",
        )
    if not _SLUG_PATTERN.match(loop_id):
        raise CliError(
            f"Loop id {loop_id!r} must be kebab-case (lowercase letters, digits, hyphens).",
            code=ExitCode.USAGE,
            suggestion="kc loop create my-daily-triage --recipe tasks/loop/my-daily-triage.md",
        )
    recipe_arg = getattr(parsed, "recipe", None)
    template_arg = getattr(parsed, "template", None)
    if bool(recipe_arg) == bool(template_arg):
        raise CliError("Provide exactly one of --recipe or --template.", code=ExitCode.USAGE)
    if template_arg:
        from backend.api.cli_loop_template import run_builtin_loop_create

        try:
            template_schedule = build_schedule_from_args(parsed)
        except ValueError as exc:
            raise CliError(str(exc), code=ExitCode.USAGE) from exc
        return run_builtin_loop_create(
            parsed, state_store=state_store_factory(), schedule=template_schedule
        )
    recipe_path = validate_recipe_path(recipe_arg)
    # 生效注册表（内置 + [agent_runner.agents.*] 自定义条目）：配方点名自定义
    # agent 时必须认得，否则合法的自定义名会被当成拼写错误拒掉。
    agent_registry = build_app_config().agents
    recipe = parse_loop_recipe(recipe_path, agents=agent_registry)
    if recipe.id != loop_id:
        raise CliError(
            f"Recipe frontmatter id {recipe.id!r} does not match command-line id {loop_id!r}.",
            code=ExitCode.USAGE,
            suggestion=f"kc loop create {recipe.id} --recipe {recipe_path}",
        )
    try:
        schedule_override = build_schedule_from_args(parsed)
    except ValueError as exc:
        raise CliError(
            str(exc),
            code=ExitCode.USAGE,
            suggestion="kc loop create --every 1d",
        ) from exc
    state_store = state_store_factory()
    try:
        task = create_loop_from_recipe(
            recipe_path,
            state_store=state_store,
            schedule=schedule_override,
            overwrite=bool(getattr(parsed, "force", False)),
            agents=agent_registry,
        )
    except LoopAlreadyExistsError as exc:
        raise CliError(
            f"{exc} Use --force to replace the existing entry.",
            code=ExitCode.CONFLICT,
            suggestion=f"kc loop create {loop_id} --recipe {shlex.quote(str(recipe_path))} --force",
        ) from exc
    except FileNotFoundError as exc:
        logger.error("%s", exc)
        return 1
    except ValueError as exc:
        logger.error("%s", exc)
        return 1
    print(
        f"Registered loop '{task.id}' "
        f"(repo_id={task.repo_id}, schedule={task.schedule.expression}, "
        f"output={task.output}, "
        f"next_fire={format_local_display_time(task.next_fire_at) or '—'})."
    )
    return 0


def run_loop_list_command(
    *,
    state_store_factory,
    fmt: str = OUTPUT_FORMAT_TABLE,
) -> int:
    """Implement ``kc loop list``.

    Args:
        state_store_factory: Callable returning a fresh state store.
        fmt: 输出形态（``table`` 人类表格 / ``json`` 机器行）。

    Returns:
        Exit code (always 0).
    """
    state_store = state_store_factory()
    tasks = list_loops(state_store=state_store)
    emit(
        [
            {
                "id": task.id,
                "repo_id": task.repo_id,
                "schedule": {
                    "kind": task.schedule.kind.value,
                    "expression": task.schedule.expression,
                },
                "enabled": task.enabled,
                "next_fire_at": task.next_fire_at,
            }
            for task in tasks
        ]
        if fmt == OUTPUT_FORMAT_JSON
        else None,
        fmt=fmt,
        human_renderer=lambda: _print_loop_table(tasks),
    )
    return 0


def run_loop_cancel_command(
    parsed: argparse.Namespace,
    *,
    state_store_factory,
) -> int:
    """Implement ``kc loop cancel``.

    Args:
        parsed: The argparse namespace.
        state_store_factory: Callable returning a fresh state store.

    Returns:
        Exit code (0 on success).

    Raises:
        CliError: loop id 缺失（USAGE）或该 loop 未注册（NOT_FOUND）。
    """
    loop_id = getattr(parsed, "loop_id", None)
    if not loop_id:
        raise CliError(
            "loop id is required.",
            code=ExitCode.USAGE,
            suggestion="kc loop list",
        )
    state_store = state_store_factory()
    if cancel_loop(loop_id, state_store=state_store):
        print(f"Cancelled loop '{loop_id}'.")
        return 0
    raise CliError(
        f"Loop '{loop_id}' is not registered.",
        code=ExitCode.NOT_FOUND,
        suggestion="kc loop list",
    )


def run_loop_run_now_command(
    parsed: argparse.Namespace,
    *,
    state_store_factory,
    fire_context: LoopFireContext,
) -> int:
    """Implement ``kc loop run --now <id>``.

    Args:
        parsed: The argparse namespace.
        state_store_factory: Callable returning a fresh state store.
        fire_context: Dependencies shared by the CLI and loop scheduler.

    Returns:
        Exit code (0 on success).

    Raises:
        CliError: loop id 缺失（USAGE）或该 loop 未注册（NOT_FOUND）。
    """
    loop_id = getattr(parsed, "loop_id", None)
    if not loop_id:
        raise CliError(
            "loop id is required.",
            code=ExitCode.USAGE,
            suggestion="kc loop list",
        )
    dry_run = bool(getattr(parsed, "dry_run", False))
    state_store = state_store_factory()
    state_store.load()
    task = state_store.get_task(loop_id)
    if task is None:
        raise CliError(
            f"Loop '{loop_id}' is not registered.",
            code=ExitCode.NOT_FOUND,
            suggestion="kc loop list",
        )
    try:
        result = fire_context.fire(task, state_store=state_store, dry_run=dry_run)
    except FileNotFoundError as exc:
        logger.error("%s", exc)
        return 1
    except ValueError as exc:
        logger.error("%s", exc)
        return 1
    if result.status.value == "fired":
        print(
            f"Loop '{result.loop_id}' fired: PRD={result.relative_prd_path or '(none)'}, "
            f"issue={result.issue_url}, "
            f"next_fire={format_local_display_time(result.next_fire_at) or '—'}."
        )
    elif result.status.value == "skipped_duplicate":
        print(
            f"Loop '{result.loop_id}' skipped: {result.skipped_reason} "
            f"PRD={result.relative_prd_path or '(none)'}, "
            f"next_fire={format_local_display_time(result.next_fire_at) or '—'}."
        )
    elif result.status.value == "skipped_condition":
        print(
            f"Loop '{result.loop_id}' skipped: {result.skipped_reason} "
            f"next_fire={format_local_display_time(result.next_fire_at) or '—'}."
        )
    elif result.status.value == "skipped_active":
        print(
            f"Loop '{result.loop_id}' paused: {result.skipped_reason} "
            f"next_fire={format_local_display_time(result.next_fire_at) or '—'}."
        )
    else:  # dry_run
        print(f"Loop '{result.loop_id}' dry-run: {result.skipped_reason}")
    return 0


def run_loop_daemon_command(
    parsed: argparse.Namespace,
    *,
    state_store_factory,
    fire_context: LoopFireContext,
) -> int:
    """Implement ``kc loop-daemon``.

    Args:
        parsed: The argparse namespace.
        state_store_factory: Callable returning a fresh state store.
        fire_context: Dependencies shared by the CLI and loop scheduler.

    Returns:
        Exit code (0 on graceful shutdown, 1 on configuration error).
    """
    from backend.core.use_cases.loop_daemon import run_loop_daemon

    interval = getattr(parsed, "interval", None)
    dry_run = bool(getattr(parsed, "dry_run", False))
    if interval is None:
        interval = int(product_identity.read_product_env_value("LOOP_DAEMON_INTERVAL") or "60")
    if interval <= 0:
        logger.error("loop-daemon --interval must be positive.")
        return 1
    state_store = state_store_factory()
    try:
        run_loop_daemon(
            state_store=state_store,
            fire_task=lambda task: fire_context.fire(
                task, state_store=state_store, dry_run=dry_run
            ),
            clock=fire_context.clock,
            interval=interval,
            dry_run=dry_run,
            max_passes=1 if dry_run else None,
        )
    except ValueError as exc:
        logger.error("%s", exc)
        return 1
    return 0


# Re-export logger for the CLI dispatcher to share.
logger = _logger


def utcnow_iso() -> str:
    """Return the current UTC time as ISO-8601 (used by tests)."""
    return datetime.now(timezone.utc).isoformat()


# Helper for callers that need the singleton state store.
def default_state_store():
    """Return the default JSON-backed state store."""
    from backend.core.use_cases.agent_runner_loop_state import (
        JsonLoopStateStore,
    )

    return JsonLoopStateStore()


# ---------------------------------------------------------------------------
# Default dependency wiring for ``backend.api.cli`` dispatchers.
# ---------------------------------------------------------------------------


def _resolve_loop_repo_path_for_task(task: LoopTask) -> Path:
    """Resolve a :class:`LoopTask`'s ``repo_id`` to an absolute path.

    Args:
        task: Loop task whose ``repo_id`` should be resolved.

    Returns:
        Absolute :class:`Path` of the target repository.

    Raises:
        ValueError: When the repository is not registered in ``config.toml``
            or is disabled.
    """
    from backend.core.use_cases.agent_runner_factory import get_agent_runner_settings

    settings = get_agent_runner_settings()
    if task.repo_id not in settings.repositories:
        raise ValueError(f"Loop '{task.id}' targets unknown repository '{task.repo_id}'.")
    repo_settings = settings.repositories[task.repo_id]
    if not repo_settings.enabled:
        raise ValueError(f"Loop '{task.id}' targets disabled repository '{task.repo_id}'.")
    return Path(repo_settings.path).expanduser().resolve()


def build_loop_cli_dependencies() -> dict[str, Any]:
    """Build the dependency dict used by ``run_loop_*`` commands.

    Returns:
        Mapping with state-store factory, GitHub-client factory, process
        runner, clock, content-generator factory and repo resolver.
    """
    from backend.core.use_cases.agent_runner_factory import (
        create_content_generator,
        create_github_client,
        create_loop_clock,
        create_process_runner,
    )

    process_runner = create_process_runner()

    def _github_client_factory(repo_path: Path):
        return create_github_client(repo_path, process_runner)

    def _content_generator_factory(repo_path: Path):
        return create_content_generator(process_runner)

    def _publication_config(task: LoopTask):
        from backend.core.use_cases.agent_runner_factory import (
            get_agent_runner_settings,
            resolve_issue_from_prd_target,
        )

        return resolve_issue_from_prd_target(
            get_agent_runner_settings(),
            repo_id=task.repo_id,
            cwd=_resolve_loop_repo_path_for_task(task),
        ).config

    app_config = build_app_config()
    return {
        "state_store_factory": default_state_store,
        "fire_context": LoopFireContext(
            github_client_factory=_github_client_factory,
            process_runner=process_runner,
            clock=create_loop_clock(),
            repo_resolver=_resolve_loop_repo_path_for_task,
            publication_config_resolver=_publication_config,
            content_generator_factory=_content_generator_factory,
            labels_config=app_config.labels,
            agents=app_config.agents,
        ),
    }


def run_loop_command(parsed: argparse.Namespace) -> int:
    """Dispatch a parsed ``kc loop ...`` invocation.

    Args:
        parsed: Parsed CLI namespace with a ``loop_command`` attribute.

    Returns:
        Process exit code.
    """
    sub = getattr(parsed, "loop_command", None)
    if sub == "create":
        return run_loop_create_command(parsed, state_store_factory=default_state_store)
    if sub == "list":
        return run_loop_list_command(
            state_store_factory=default_state_store,
            fmt=resolve_output_format(parsed),
        )
    if sub == "cancel":
        return run_loop_cancel_command(parsed, state_store_factory=default_state_store)
    if sub == "run":
        deps = build_loop_cli_dependencies()
        return run_loop_run_now_command(
            parsed,
            state_store_factory=deps["state_store_factory"],
            fire_context=deps["fire_context"],
        )
    if sub == "daemon":
        deps = build_loop_cli_dependencies()
        return run_loop_daemon_command(
            parsed,
            state_store_factory=deps["state_store_factory"],
            fire_context=deps["fire_context"],
        )
    raise CliError(
        f"Unknown loop subcommand: {sub!r}.",
        code=ExitCode.USAGE,
        suggestion="kc loop --help",
    )
