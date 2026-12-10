"""注册 `kc employee` 数字员工命令（创建、查询、私聊、历史与 Webhook）。"""

from __future__ import annotations

from typing import Annotated

import typer
from rich.console import Console
from rich.table import Table

from backend.api.cli_exit_codes import ExitCode
from backend.api.cli_output import CliError, emit, output_format_of, render_cli_error
from backend.api.cli_typer_app import employee_app
from backend.core.use_cases.digital_employee_factory import create_digital_employee_service

console = Console()

_ERRORS = (OSError, LookupError, ValueError)

EmployeeIdArgument = Annotated[str, typer.Argument(help="数字员工 ID。")]
JsonOutput = Annotated[bool, typer.Option("--json", help="以 JSON 输出结果。")]


def _fail(failure: Exception, *, as_json: bool) -> int:
    """把员工用例错误落成带语义退出码的 CLI 错误。"""
    if isinstance(failure, (FileNotFoundError, LookupError)):
        code = ExitCode.NOT_FOUND
    elif isinstance(failure, FileExistsError):
        code = ExitCode.CONFLICT
    elif isinstance(failure, PermissionError):
        code = ExitCode.PERMISSION
    elif isinstance(failure, ValueError):
        code = ExitCode.USAGE
    else:
        code = ExitCode.GENERAL
    return render_cli_error(CliError(str(failure), code=code), fmt=_format(as_json))


def _format(as_json: bool) -> str:
    return output_format_of(as_json=as_json)


def _profile_payload(profile) -> dict[str, object]:
    """把员工配置转成 CLI 与 API 一致的机器可读结构。"""
    return profile.model_dump(mode="json")


@employee_app.command("create")
def employee_create_command(
    employee_id: Annotated[str, typer.Option("--id", help="唯一的数字员工 ID。")],
    name: Annotated[str, typer.Option("--name", help="显示名称。")],
    persona: Annotated[str, typer.Option("--persona", help="岗位人设与职责说明。")] = "",
    repository_id: Annotated[
        str | None, typer.Option("--repo-id", help="执行任务所在的已注册仓库。")
    ] = None,
    workflow: Annotated[
        str | None, typer.Option("--workflow", help="收到任务时启动的工作流 ID。")
    ] = None,
    preset: Annotated[str | None, typer.Option("--preset", help="回复所用的模型预设名。")] = None,
    as_json: JsonOutput = False,
) -> int:
    """创建一个拥有独立记忆命名空间的数字员工。"""
    fmt = _format(as_json)
    try:
        profile = create_digital_employee_service().create_employee(
            employee_id=employee_id,
            name=name,
            persona=persona,
            repository_id=repository_id,
            default_workflow_id=workflow,
            preset=preset,
        )
    except _ERRORS as failure:
        return _fail(failure, as_json=as_json)

    def render() -> None:
        console.print(f"已创建数字员工 {profile.employee_id}（{profile.name}）")
        console.print(f'下一步：kc employee send {profile.employee_id} "你的任务"')

    emit({"employee": _profile_payload(profile)}, fmt=fmt, human_renderer=render)
    return int(ExitCode.SUCCESS)


@employee_app.command("list")
def employee_list_command(as_json: JsonOutput = False) -> int:
    """列出全部数字员工及其 Actor 状态。"""
    fmt = _format(as_json)
    try:
        employees = create_digital_employee_service().list_employees()
    except _ERRORS as failure:
        return _fail(failure, as_json=as_json)

    def render() -> None:
        table = Table("ID", "名称", "状态", "Actor", "工作流")
        for profile in employees:
            table.add_row(
                profile.employee_id,
                profile.name,
                profile.status,
                profile.actor_state,
                profile.default_workflow_id or "—",
            )
        console.print(table)

    emit(
        {"employees": [_profile_payload(profile) for profile in employees]},
        fmt=fmt,
        human_renderer=render,
    )
    return int(ExitCode.SUCCESS)


@employee_app.command("show")
def employee_show_command(employee_id: EmployeeIdArgument, as_json: JsonOutput = False) -> int:
    """读取员工配置、记忆命名空间和当前托管的工作流运行。"""
    fmt = _format(as_json)
    try:
        profile = create_digital_employee_service().get_employee(employee_id)
    except _ERRORS as failure:
        return _fail(failure, as_json=as_json)

    def render() -> None:
        console.print(f"{profile.employee_id}（{profile.name}）")
        console.print(f"状态：{profile.status} / Actor：{profile.actor_state}")
        console.print(f"记忆命名空间：{profile.memory_scope}")
        console.print(f"默认工作流：{profile.default_workflow_id or '—'}")
        if profile.active_run_id:
            console.print(f"当前运行：{profile.active_run_id}")

    emit({"employee": _profile_payload(profile)}, fmt=fmt, human_renderer=render)
    return int(ExitCode.SUCCESS)


@employee_app.command("send")
def employee_send_command(
    employee_id: EmployeeIdArgument,
    text: Annotated[str, typer.Argument(help="发送给员工的消息。")],
    detach: Annotated[bool, typer.Option("--detach", help="只入队，不等待员工处理完成。")] = False,
    as_json: JsonOutput = False,
) -> int:
    """向员工私聊发送消息，并等待员工处理完成；``--detach`` 只入队。"""
    fmt = _format(as_json)
    try:
        service = create_digital_employee_service(background=False)
        message = service.send_message(employee_id, text)
        if not detach:
            service.drain_actor(employee_id)
    except _ERRORS as failure:
        return _fail(failure, as_json=as_json)

    def render() -> None:
        console.print(f"已发送（序号 {message.sequence}）。")

    emit({"message": message.model_dump(mode="json")}, fmt=fmt, human_renderer=render)
    return int(ExitCode.SUCCESS)


@employee_app.command("history")
def employee_history_command(
    employee_id: EmployeeIdArgument,
    limit: Annotated[int, typer.Option("--limit", min=1, max=1000, help="最多读取条数。")] = 50,
    as_json: JsonOutput = False,
) -> int:
    """读取员工私聊频道的图文消息历史。"""
    fmt = _format(as_json)
    try:
        service = create_digital_employee_service()
        channel = service.get_or_create_dm_channel(employee_id)
        messages = service.list_history(channel.channel_id, limit=limit)
    except _ERRORS as failure:
        return _fail(failure, as_json=as_json)

    def render() -> None:
        for message in messages:
            console.print(f"[{message.sequence}] {message.sender}: {message.text}")

    emit(
        {
            "channel_id": channel.channel_id,
            "messages": [m.model_dump(mode="json") for m in messages],
        },
        fmt=fmt,
        human_renderer=render,
    )
    return int(ExitCode.SUCCESS)


webhook_app = typer.Typer(
    help="管理数字员工的出站与入站 Webhook。",
    no_args_is_help=True,
    context_settings={"help_option_names": ["-h", "--help"]},
)
employee_app.add_typer(webhook_app, name="webhook")


@webhook_app.command("add")
def employee_webhook_add_command(
    employee_id: EmployeeIdArgument,
    direction: Annotated[
        str, typer.Option("--direction", help="outgoing 推送到外部地址；inbound 接收外部事件。")
    ],
    url: Annotated[str | None, typer.Option("--url", help="outbound 的 http(s) 目标地址。")] = None,
    as_json: JsonOutput = False,
) -> int:
    """登记 Webhook；签名密钥只在本次输出中返回一次。"""
    fmt = _format(as_json)
    try:
        subscription, secret = create_digital_employee_service().register_webhook(
            employee_id=employee_id, direction=direction, url=url
        )
    except _ERRORS as failure:
        return _fail(failure, as_json=as_json)

    def render() -> None:
        console.print(f"已登记 {subscription.direction} Webhook：{subscription.hook_id}")
        console.print(f"密钥（仅显示一次）：{secret}")

    emit(
        {"webhook": subscription.model_dump(mode="json"), "secret": secret},
        fmt=fmt,
        human_renderer=render,
    )
    return int(ExitCode.SUCCESS)


@webhook_app.command("list")
def employee_webhook_list_command(
    employee_id: EmployeeIdArgument, as_json: JsonOutput = False
) -> int:
    """列出某个数字员工的 Webhook 订阅。"""
    fmt = _format(as_json)
    try:
        subscriptions = create_digital_employee_service().list_webhooks(employee_id)
    except _ERRORS as failure:
        return _fail(failure, as_json=as_json)

    def render() -> None:
        table = Table("Hook ID", "方向", "目标")
        for subscription in subscriptions:
            table.add_row(
                subscription.hook_id, subscription.direction, subscription.url or "入站端点"
            )
        console.print(table)

    emit(
        {"webhooks": [item.model_dump(mode="json") for item in subscriptions]},
        fmt=fmt,
        human_renderer=render,
    )
    return int(ExitCode.SUCCESS)


@webhook_app.command("remove")
def employee_webhook_remove_command(
    hook_id: Annotated[str, typer.Argument(help="要删除的 Hook ID。")], as_json: JsonOutput = False
) -> int:
    """删除一条 Webhook 订阅。"""
    try:
        create_digital_employee_service().remove_webhook(hook_id)
    except _ERRORS as failure:
        return _fail(failure, as_json=as_json)

    def render() -> None:
        console.print(f"已删除 Webhook {hook_id}")

    emit({"deleted": hook_id}, fmt=_format(as_json), human_renderer=render)
    return int(ExitCode.SUCCESS)
