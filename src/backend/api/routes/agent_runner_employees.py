"""数字员工 ADE 的公开 HTTP / SSE 路由：员工、频道消息与双向 Webhook。"""

from __future__ import annotations

import asyncio
from pathlib import Path

from fastapi import APIRouter, HTTPException, Request
from fastapi.encoders import jsonable_encoder
from fastapi.responses import FileResponse, StreamingResponse
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from backend.core.shared.models.digital_employee import EmployeeProfile

from backend.core.shared.models.digital_employee import EMPLOYEE_ID_PATTERN
from backend.core.use_cases.agent_runner_factory import (
    load_fresh_agent_runner_settings,
    resolve_repository_targets_with_diagnostics,
)
from backend.core.use_cases.digital_employee_factory import create_digital_employee_service

router = APIRouter(tags=["digital-employees"])

_SIGNATURE_HEADER = "X-Keda-Signature-256"
_EVENT_ID_HEADER = "X-Keda-Event-Id"


class EmployeeCreateRequest(BaseModel):
    """创建数字员工的请求载荷。"""

    model_config = ConfigDict(extra="forbid")

    employee_id: str = Field(pattern=EMPLOYEE_ID_PATTERN)
    name: str = Field(min_length=1, max_length=120)
    persona: str = Field(default="", max_length=4000)
    repository_id: str | None = None
    default_workflow_id: str | None = None
    preset: str | None = None


class EmployeePatchRequest(BaseModel):
    """更新数字员工配置的请求载荷。"""

    model_config = ConfigDict(extra="forbid")

    name: str | None = Field(default=None, min_length=1, max_length=120)
    persona: str | None = Field(default=None, max_length=4000)
    repository_id: str | None = None
    default_workflow_id: str | None = None
    preset: str | None = None
    active: bool | None = None


class ChannelMessageRequest(BaseModel):
    """向员工私聊频道发送消息的请求载荷。"""

    model_config = ConfigDict(extra="forbid")

    text: str = Field(min_length=1)


class InboundEventRequest(BaseModel):
    """经 Incoming Webhook 推送给员工的消息事件。"""

    model_config = ConfigDict(extra="forbid")

    text: str = Field(min_length=1)


class WebhookCreateRequest(BaseModel):
    """登记出站或入站 Webhook 的请求载荷。"""

    model_config = ConfigDict(extra="forbid")

    employee_id: str | None = Field(default=None, pattern=EMPLOYEE_ID_PATTERN)
    channel_id: str | None = None
    direction: str = Field(pattern="^(outgoing|inbound)$")
    url: str | None = None


def _error_responses() -> dict[int, dict]:
    """声明员工路由共用的错误响应。"""
    return {
        status: {"description": description}
        for status, description in (
            (404, "员工、频道或订阅不存在"),
            (409, "员工已存在、已停用或订阅冲突"),
            (422, "请求参数不合法"),
        )
    }


@router.post("/employees", status_code=201, responses=_error_responses())
def create_employee(payload: EmployeeCreateRequest) -> dict[str, object]:
    """创建一个拥有独立记忆命名空间的数字员工。"""
    try:
        profile = create_digital_employee_service().create_employee(
            employee_id=payload.employee_id,
            name=payload.name,
            persona=payload.persona,
            repository_id=payload.repository_id,
            default_workflow_id=payload.default_workflow_id,
            preset=payload.preset,
        )
    except FileExistsError as exc:
        raise _http_error(409, str(exc)) from exc
    except ValidationError as exc:
        raise _http_error(422, str(exc)) from exc
    return {"employee": jsonable_encoder(profile)}


@router.get("/employees")
def list_employees() -> dict[str, object]:
    """列出全部数字员工及其 Actor 状态。"""
    service = create_digital_employee_service()
    return {
        "employees": [
            {**jsonable_encoder(profile), "channel_id": _dm_channel_id(service, profile)}
            for profile in service.list_employees()
        ]
    }


@router.get("/employees/{employee_id}", responses=_error_responses())
def get_employee(employee_id: str) -> dict[str, object]:
    """读取员工配置、记忆命名空间和当前托管的工作流运行。"""
    try:
        profile = create_digital_employee_service().get_employee(employee_id)
    except FileNotFoundError as exc:
        raise _http_error(404, str(exc)) from exc
    return {"employee": jsonable_encoder(profile)}


@router.patch("/employees/{employee_id}", responses=_error_responses())
def update_employee(employee_id: str, payload: EmployeePatchRequest) -> dict[str, object]:
    """更新员工配置；``active=false`` 表示停用。"""
    try:
        profile = create_digital_employee_service().update_employee(
            employee_id, payload.model_dump(exclude_unset=True)
        )
    except FileNotFoundError as exc:
        raise _http_error(404, str(exc)) from exc
    except ValueError as exc:
        raise _http_error(422, str(exc)) from exc
    return {"employee": jsonable_encoder(profile)}


@router.delete("/employees/{employee_id}", responses=_error_responses())
def deactivate_employee(employee_id: str) -> dict[str, object]:
    """停用员工：保留历史，不再响应新消息。"""
    return update_employee(employee_id, EmployeePatchRequest(active=False))


@router.post("/employees/{employee_id}/messages", status_code=202, responses=_error_responses())
def send_employee_message(employee_id: str, payload: ChannelMessageRequest) -> dict[str, object]:
    """把消息写入员工 Mailbox 并唤醒其 Actor。"""
    try:
        message = create_digital_employee_service().send_message(employee_id, payload.text)
    except FileNotFoundError as exc:
        raise _http_error(404, str(exc)) from exc
    except PermissionError as exc:
        raise _http_error(409, str(exc)) from exc
    except ValueError as exc:
        raise _http_error(422, str(exc)) from exc
    return {"message": jsonable_encoder(message)}


@router.get("/channels", responses=_error_responses())
def list_channels(employee_id: str | None = None) -> dict[str, object]:
    """列出频道，可按员工过滤。"""
    return {
        "channels": jsonable_encoder(create_digital_employee_service().list_channels(employee_id))
    }


@router.get("/channels/{channel_id}/messages", responses=_error_responses())
def list_channel_messages(
    channel_id: str, after_sequence: int = 0, limit: int = 100
) -> dict[str, object]:
    """按序号读取频道内的图文消息历史。"""
    try:
        messages = create_digital_employee_service().list_history(
            channel_id, after_sequence=max(after_sequence, 0), limit=limit
        )
    except FileNotFoundError as exc:
        raise _http_error(404, str(exc)) from exc
    except ValueError as exc:
        raise _http_error(422, str(exc)) from exc
    return {"messages": jsonable_encoder(messages)}


@router.get("/channels/{channel_id}/events", responses=_error_responses())
def stream_channel_events(channel_id: str, request: Request, after_sequence: int = 0) -> object:
    """以 SSE 持续推送频道内新增的消息。"""
    try:
        create_digital_employee_service().get_channel(channel_id)
    except FileNotFoundError as exc:
        raise _http_error(404, str(exc)) from exc

    async def event_stream() -> "asyncio.AsyncIterator[str]":
        cursor_sequence = max(after_sequence, 0)
        idle_ticks = 0
        while True:
            if await request.is_disconnected():
                return
            messages = create_digital_employee_service().list_history(
                channel_id, after_sequence=cursor_sequence
            )
            for message in messages:
                cursor_sequence = message.sequence
                yield "event: message\ndata: " + message.model_dump_json() + "\n\n"
            if not messages:
                idle_ticks += 1
                if idle_ticks % 15 == 0:
                    yield ": keep-alive\n\n"
            await asyncio.sleep(1)

    return StreamingResponse(
        event_stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@router.get("/channels/{channel_id}/artifacts/{attachment_id}", responses=_error_responses())
def get_channel_artifact(channel_id: str, attachment_id: str) -> FileResponse:
    """读取频道消息引用的本地产物；路径限定在员工所属工作区内。"""
    service = create_digital_employee_service()
    try:
        channel = service.get_channel(channel_id)
    except FileNotFoundError as exc:
        raise _http_error(404, str(exc)) from exc
    attachment = service.store.find_attachment(channel_id, attachment_id)
    if attachment is None:
        raise _http_error(404, f"频道 {channel_id} 中找不到产物 {attachment_id}。")
    profile = service.get_employee(channel.employee_id)
    repository_root = _repository_root(profile)
    artifact_path = Path(attachment.path).resolve()
    if not artifact_path.is_relative_to(repository_root) or not artifact_path.is_file():
        raise _http_error(404, f"产物 {attachment_id} 不在可访问的工作区范围内。")
    return FileResponse(artifact_path, media_type=attachment.mime_type, filename=attachment.name)


@router.post("/webhooks", status_code=201, responses=_error_responses())
def create_webhook(payload: WebhookCreateRequest) -> dict[str, object]:
    """登记出站推送或入站触发订阅；密钥只在本响应中返回一次。"""
    try:
        subscription, secret = create_digital_employee_service().register_webhook(
            employee_id=payload.employee_id,
            direction=payload.direction,
            channel_id=payload.channel_id,
            url=payload.url,
        )
    except FileNotFoundError as exc:
        raise _http_error(404, str(exc)) from exc
    except ValidationError as exc:
        raise _http_error(422, str(exc)) from exc
    except ValueError as exc:
        raise _http_error(422, str(exc)) from exc
    return {"webhook": jsonable_encoder(subscription), "secret": secret}


@router.get("/webhooks")
def list_webhooks(employee_id: str | None = None) -> dict[str, object]:
    """列出 Webhook 订阅，可按员工过滤。"""
    return {
        "webhooks": jsonable_encoder(create_digital_employee_service().list_webhooks(employee_id))
    }


@router.delete("/webhooks/{hook_id}", responses=_error_responses())
def delete_webhook(hook_id: str) -> dict[str, object]:
    """删除一条 Webhook 订阅。"""
    try:
        create_digital_employee_service().remove_webhook(hook_id)
    except FileNotFoundError as exc:
        raise _http_error(404, str(exc)) from exc
    return {"deleted": hook_id}


@router.get("/webhooks/{hook_id}/deliveries", responses=_error_responses())
def list_webhook_deliveries(hook_id: str) -> dict[str, object]:
    """列出某出站订阅的投递记录与失败原因。"""
    try:
        deliveries = create_digital_employee_service().list_deliveries(hook_id)
    except FileNotFoundError as exc:
        raise _http_error(404, str(exc)) from exc
    return {"deliveries": jsonable_encoder(deliveries)}


@router.post("/webhooks/inbound/{hook_id}", status_code=202)
async def accept_inbound_webhook(hook_id: str, request: Request) -> dict[str, object]:
    """验签并去重后，把外部事件写入员工 Mailbox 唤醒 Actor。"""
    raw_body = await request.body()
    if len(raw_body) > 1_000_000:
        raise HTTPException(status_code=413, detail="入站事件超过 1MB 上限。")
    try:
        inbound_event = InboundEventRequest.model_validate_json(raw_body)
    except ValidationError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    authorization = request.headers.get("authorization", "")
    bearer_token = (
        authorization[len("bearer ") :].strip()
        if authorization.lower().startswith("bearer ")
        else None
    )
    try:
        accepted = create_digital_employee_service().accept_inbound_webhook(
            hook_id,
            event_id=request.headers.get(_EVENT_ID_HEADER, ""),
            body=raw_body,
            text=inbound_event.text,
            signature=request.headers.get(_SIGNATURE_HEADER),
            bearer_token=bearer_token,
        )
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except PermissionError as exc:
        raise HTTPException(status_code=401, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return {"accepted": accepted}


def _dm_channel_id(service, profile: EmployeeProfile) -> str | None:
    """返回员工已有的私聊频道 ID；尚未对话时为空。"""
    channels = service.list_channels(profile.employee_id)
    return next((channel.channel_id for channel in channels if channel.kind == "dm"), None)


def _repository_root(profile: EmployeeProfile) -> Path:
    """解析员工所属仓库的工作区根目录。"""
    repository_contexts, _failures = resolve_repository_targets_with_diagnostics(
        load_fresh_agent_runner_settings()
    )
    return next(
        (
            context.repo_path
            for context in repository_contexts
            if context.repo_id == profile.repository_id
        ),
        Path.cwd(),
    )


def _http_error(status_code: int, detail: str) -> HTTPException:
    """构造带机器可读 detail 的 HTTP 错误。"""
    return HTTPException(status_code=status_code, detail=detail)


__all__ = [
    "router",
]
