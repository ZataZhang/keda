"""Typer commands under ``kc workflow``.

Holds :func:`workflow_install_command`, the bundled template installer
(GitHub Actions + preview deploy scripts).
"""

from __future__ import annotations

from dataclasses import dataclass
from inspect import Parameter, Signature
from typing import Annotated

import typer

from backend.api.cli_typer_app import (
    ConfigOption,
    JsonOutputOption,
    OutputFormat,
    OutputOption,
    RepoIdOption,
    RepoOption,
    _run_typer_command,
    _typer_selector_options,
    workflow_app,
)

node_app = typer.Typer(
    help="Add, update, or insert workflow nodes.",
    no_args_is_help=True,
    context_settings={"help_option_names": ["-h", "--help"]},
)


@dataclass(frozen=True)
class WorkflowCommandInvocation:
    """保存工作流 CLI 调用的上下文与解析参数。"""

    context: typer.Context
    command: str
    workflow_action: str
    options: dict[str, object]


def _run_workflow_definition_command(invocation: WorkflowCommandInvocation) -> int:
    """合并仓库选择器并转发工作流定义操作。"""
    option_values = invocation.options
    selector_options = _typer_selector_options(
        invocation.context,
        repo=option_values["repo"],
        repo_id=option_values["repo_id"],
        config=option_values["config"],
    )
    command_options = {
        option_name: option_value
        for option_name, option_value in option_values.items()
        if option_name not in {"repo", "repo_id", "config", "output", "as_json"}
    }
    return _run_typer_command(
        invocation.command,
        **selector_options,
        output=option_values["output"],
        as_json=option_values["as_json"],
        workflow_action=invocation.workflow_action,
        **command_options,
    )


@dataclass(frozen=True)
class WorkflowCliCommandSpec:
    """Typer 注册时使用的单条工作流命令描述。"""

    command_group: typer.Typer
    subcommand: str
    cli_name: str
    workflow_action: str
    description: str
    parameters: tuple[Parameter, ...]


_COMMON_WORKFLOW_PARAMETERS = (
    Parameter("repo", Parameter.POSITIONAL_OR_KEYWORD, default=None, annotation=RepoOption),
    Parameter("repo_id", Parameter.POSITIONAL_OR_KEYWORD, default=None, annotation=RepoIdOption),
    Parameter("config", Parameter.POSITIONAL_OR_KEYWORD, default=None, annotation=ConfigOption),
    Parameter(
        "output",
        Parameter.POSITIONAL_OR_KEYWORD,
        default=OutputFormat.table,
        annotation=OutputOption,
    ),
    Parameter(
        "as_json", Parameter.POSITIONAL_OR_KEYWORD, default=False, annotation=JsonOutputOption
    ),
)


def _workflow_argument(name: str, help_text: str) -> Parameter:
    """构造带帮助文本的必填工作流位置参数。"""
    return Parameter(
        name,
        Parameter.POSITIONAL_OR_KEYWORD,
        annotation=Annotated[str, typer.Argument(help=help_text)],
    )


def _workflow_option(name: str, flag: str, help_text: str) -> Parameter:
    """构造带帮助文本的必填工作流选项。"""
    return Parameter(
        name,
        Parameter.POSITIONAL_OR_KEYWORD,
        annotation=Annotated[str, typer.Option(flag, help=help_text)],
    )


def _workflow_optional_option(name: str, flag: str, help_text: str) -> Parameter:
    """构造可省略的工作流选项。"""
    return Parameter(
        name,
        Parameter.POSITIONAL_OR_KEYWORD,
        default=None,
        annotation=Annotated[str | None, typer.Option(flag, help=help_text)],
    )


def _register_workflow_command(spec: WorkflowCliCommandSpec) -> None:
    """按声明注册 Typer 命令，避免每个子命令复制共享选项转发。"""

    def dispatch(ctx: typer.Context, **option_values: object) -> int:
        return _run_workflow_definition_command(
            WorkflowCommandInvocation(
                context=ctx,
                command=spec.cli_name,
                workflow_action=spec.workflow_action,
                options=option_values,
            )
        )

    command_parameters = (
        Parameter("ctx", Parameter.POSITIONAL_OR_KEYWORD, annotation=typer.Context),
        *spec.parameters,
        *_COMMON_WORKFLOW_PARAMETERS,
    )
    dispatch.__name__ = f"workflow_{spec.workflow_action.replace('-', '_')}_command"
    dispatch.__doc__ = spec.description
    dispatch.__signature__ = Signature(command_parameters)
    dispatch.__annotations__ = {
        parameter.name: parameter.annotation for parameter in command_parameters
    }
    dispatch.__annotations__["return"] = int
    spec.command_group.command(spec.subcommand)(dispatch)


_register_workflow_command(
    WorkflowCliCommandSpec(
        command_group=workflow_app,
        subcommand="run",
        cli_name="workflow run",
        workflow_action="run",
        description="Start a persisted local workflow run.",
        parameters=(
            _workflow_argument("workflow_id", "Stable workflow identifier."),
            Parameter(
                "input_json",
                Parameter.POSITIONAL_OR_KEYWORD,
                default=None,
                annotation=Annotated[str, typer.Option("--input")],
            ),
            Parameter(
                "detach",
                Parameter.POSITIONAL_OR_KEYWORD,
                default=False,
                annotation=Annotated[bool, typer.Option("--detach")],
            ),
            Parameter(
                "max_nodes",
                Parameter.POSITIONAL_OR_KEYWORD,
                default=100,
                annotation=Annotated[
                    int, typer.Option("--max-nodes", help="Stop after this many node invocations.")
                ],
            ),
        ),
    )
)
_register_workflow_command(
    WorkflowCliCommandSpec(
        command_group=workflow_app,
        subcommand="runs",
        cli_name="workflow runs",
        workflow_action="runs",
        description="List persisted workflow runs.",
        parameters=(
            Parameter(
                "workflow",
                Parameter.POSITIONAL_OR_KEYWORD,
                default=None,
                annotation=Annotated[str | None, typer.Option("--workflow")],
            ),
            Parameter(
                "state",
                Parameter.POSITIONAL_OR_KEYWORD,
                default=None,
                annotation=Annotated[str | None, typer.Option("--state")],
            ),
            Parameter(
                "standalone",
                Parameter.POSITIONAL_OR_KEYWORD,
                default=False,
                annotation=Annotated[bool, typer.Option("--standalone")],
            ),
        ),
    )
)
_register_workflow_command(
    WorkflowCliCommandSpec(
        command_group=workflow_app,
        subcommand="run-show",
        cli_name="workflow run-show",
        workflow_action="run-show",
        description="Show a persisted workflow run.",
        parameters=(_workflow_argument("run_id", "Persisted workflow run ID."),),
    )
)
_register_workflow_command(
    WorkflowCliCommandSpec(
        command_group=workflow_app,
        subcommand="cancel",
        cli_name="workflow cancel",
        workflow_action="cancel",
        description="Take over a persisted workflow run and stop automatic continuation.",
        parameters=(_workflow_argument("run_id", "Persisted workflow run ID."),),
    )
)
_register_workflow_command(
    WorkflowCliCommandSpec(
        command_group=workflow_app,
        subcommand="respond",
        cli_name="workflow respond",
        workflow_action="respond",
        description="Submit a response to a waiting human review node.",
        parameters=(
            _workflow_argument("run_id", "Persisted workflow run ID."),
            _workflow_option("decision", "--decision", "approved or rework."),
            Parameter(
                "feedback",
                Parameter.POSITIONAL_OR_KEYWORD,
                default=None,
                annotation=Annotated[str | None, typer.Option("--feedback")],
            ),
        ),
    )
)
_register_workflow_command(
    WorkflowCliCommandSpec(
        command_group=workflow_app,
        subcommand="capabilities",
        cli_name="workflow capabilities",
        workflow_action="capabilities",
        description="List registered Agent and tool capabilities.",
        parameters=(),
    )
)
_register_workflow_command(
    WorkflowCliCommandSpec(
        command_group=workflow_app,
        subcommand="list",
        cli_name="workflow list",
        workflow_action="list",
        description="List built-in and repository workflow definitions.",
        parameters=(),
    )
)
_register_workflow_command(
    WorkflowCliCommandSpec(
        command_group=workflow_app,
        subcommand="show",
        cli_name="workflow show",
        workflow_action="show",
        description="Show one workflow definition.",
        parameters=(_workflow_argument("workflow_id", "Stable workflow identifier."),),
    )
)
_register_workflow_command(
    WorkflowCliCommandSpec(
        command_group=workflow_app,
        subcommand="validate",
        cli_name="workflow validate",
        workflow_action="validate",
        description="Validate a workflow definition and all registered capability references.",
        parameters=(_workflow_argument("workflow_id", "Stable workflow identifier."),),
    )
)
_register_workflow_command(
    WorkflowCliCommandSpec(
        command_group=workflow_app,
        subcommand="create",
        cli_name="workflow create",
        workflow_action="create",
        description="Copy a built-in template into this repository as an editable workflow.",
        parameters=(
            _workflow_argument("workflow_id", "New stable workflow identifier."),
            _workflow_option("template_id", "--from", "Built-in template identifier."),
        ),
    )
)
_register_workflow_command(
    WorkflowCliCommandSpec(
        command_group=workflow_app,
        subcommand="apply",
        cli_name="workflow apply",
        workflow_action="apply",
        description="Atomically apply a complete definition with optimistic concurrency.",
        parameters=(
            _workflow_option("file", "--file", "Complete workflow JSON file."),
            Parameter(
                "create",
                Parameter.POSITIONAL_OR_KEYWORD,
                default=False,
                annotation=Annotated[bool, typer.Option("--create")],
            ),
            Parameter(
                "expected_revision",
                Parameter.POSITIONAL_OR_KEYWORD,
                default=None,
                annotation=Annotated[str | None, typer.Option("--expected-revision")],
            ),
        ),
    )
)
_register_workflow_command(
    WorkflowCliCommandSpec(
        command_group=node_app,
        subcommand="add",
        cli_name="workflow node add",
        workflow_action="node-add",
        description="Add a node from a validated JSON specification.",
        parameters=(
            _workflow_argument("workflow_id", "Stable workflow identifier."),
            _workflow_option("spec", "--spec", "Workflow node JSON file."),
            _workflow_option(
                "expected_revision", "--expected-revision", "Revision read before editing."
            ),
        ),
    )
)
_register_workflow_command(
    WorkflowCliCommandSpec(
        command_group=node_app,
        subcommand="insert",
        cli_name="workflow node insert",
        workflow_action="node-insert",
        description=(
            "Insert one node on a unique existing edge and save the rewritten graph once. "
            "Command shortcuts split argv with POSIX quotes, do not invoke a shell, "
            "and keep the tool.command repository-root working directory."
        ),
        parameters=(
            _workflow_argument("workflow_id", "Stable workflow identifier."),
            _workflow_optional_option("after_node", "--after", "Source node of the edge to split."),
            _workflow_optional_option(
                "before_node", "--before", "Target node of the edge to split."
            ),
            _workflow_optional_option("on_result", "--on", "Original edge result name."),
            _workflow_optional_option("node_id", "--id", "New node identifier for shortcuts."),
            _workflow_optional_option(
                "node_name", "--name", "Display name; defaults to the node ID."
            ),
            _workflow_optional_option(
                "command_text",
                "--command",
                "Local command string split into argv without a shell.",
            ),
            _workflow_optional_option("prompt_text", "--prompt", "Security review instructions."),
            _workflow_optional_option("agent_name", "--agent", "Optional review executor name."),
            _workflow_optional_option("node_type", "--type", "Shortcut node type: human-review."),
            _workflow_optional_option("spec", "--spec", "Complete workflow node JSON file."),
            _workflow_optional_option(
                "continue_on",
                "--continue-on",
                "Pass result that continues to the original target.",
            ),
            _workflow_optional_option(
                "expected_revision",
                "--expected-revision",
                "Revision read before editing; defaults to the revision loaded by this command.",
            ),
        ),
    )
)
_register_workflow_command(
    WorkflowCliCommandSpec(
        command_group=node_app,
        subcommand="update",
        cli_name="workflow node update",
        workflow_action="node-update",
        description="Update one node without changing its stable identifier.",
        parameters=(
            _workflow_argument("workflow_id", "Stable workflow identifier."),
            _workflow_argument("node_id", "Stable node identifier."),
            _workflow_option("spec", "--spec", "Replacement workflow node JSON file."),
            _workflow_option(
                "expected_revision", "--expected-revision", "Revision read before editing."
            ),
        ),
    )
)
_register_workflow_command(
    WorkflowCliCommandSpec(
        command_group=workflow_app,
        subcommand="connect",
        cli_name="workflow connect",
        workflow_action="connect",
        description="Connect a source result to one target node.",
        parameters=(
            _workflow_argument("workflow_id", "Stable workflow identifier."),
            _workflow_option("source_node", "--from", "Source node identifier."),
            _workflow_option("on_result", "--on", "Source result name."),
            _workflow_option("target_node", "--to", "Target node identifier."),
            _workflow_option(
                "expected_revision", "--expected-revision", "Revision read before editing."
            ),
        ),
    )
)
_register_workflow_command(
    WorkflowCliCommandSpec(
        command_group=workflow_app,
        subcommand="control",
        cli_name="workflow control",
        workflow_action="control",
        description="Apply an idempotent control action to an active Agent execution.",
        parameters=(
            _workflow_argument("run_id", "Persisted workflow run ID."),
            _workflow_option(
                "action", "--action", "steer, pause, resume, interrupt, cancel, or fork."
            ),
            _workflow_option("execution_id", "--execution", "Target node execution ID."),
            _workflow_option("attempt_id", "--attempt", "Target attempt ID."),
            _workflow_option(
                "expected_state_version",
                "--expected-state-version",
                "State version read from run-show.",
            ),
            _workflow_option("request_id", "--request-id", "Stable idempotency request ID."),
            Parameter(
                "operator",
                Parameter.POSITIONAL_OR_KEYWORD,
                default="local",
                annotation=Annotated[str, typer.Option("--operator")],
            ),
            Parameter(
                "message",
                Parameter.POSITIONAL_OR_KEYWORD,
                default=None,
                annotation=Annotated[str | None, typer.Option("--message")],
            ),
        ),
    )
)
_register_workflow_command(
    WorkflowCliCommandSpec(
        command_group=workflow_app,
        subcommand="resume",
        cli_name="workflow resume",
        workflow_action="resume",
        description="Resume a persisted workflow, rechecking the same external target.",
        parameters=(_workflow_option("run_id", "--run", "Persisted workflow run ID."),),
    )
)

workflow_app.add_typer(node_app, name="node")


@workflow_app.command("install")
def workflow_install_command(
    ctx: typer.Context,
    name: Annotated[str, typer.Argument(help="Workflow template name (e.g. 'preview').")],
    force: Annotated[
        bool,
        typer.Option(
            "--force",
            help="Overwrite existing template files and the [preview] section.",
        ),
    ] = False,
    dry_run: Annotated[
        bool,
        typer.Option(
            "--dry-run",
            help="Print the install plan without writing anything.",
        ),
    ] = False,
    repo: RepoOption = None,
    repo_id: RepoIdOption = None,
    config: ConfigOption = None,
) -> int:
    """Install a bundled workflow template into the current repository."""
    selector_options = _typer_selector_options(ctx, repo=repo, repo_id=repo_id, config=config)
    return _run_typer_command(
        "workflow install",
        **selector_options,
        name=name,
        force=force,
        dry_run=dry_run,
    )


__all__ = ["workflow_install_command"]
