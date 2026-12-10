"""数字员工、频道消息、Mailbox 与双向 Webhook 的持久化模型。"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

EmployeeActorState = Literal["sleeping", "running", "waiting"]
EmployeeStatus = Literal["active", "disabled"]
ChannelKind = Literal["dm", "project_group", "task_group"]
MessageSender = Literal["human", "employee", "system"]
MessageEventType = Literal["text", "status", "milestone", "human_review", "error"]
MailboxItemState = Literal["pending", "processing", "done", "failed"]
WebhookDirection = Literal["outgoing", "inbound"]
WebhookDeliveryStatus = Literal["pending", "delivered", "failed"]

EMPLOYEE_ID_PATTERN = r"^[a-z0-9][a-z0-9._-]{0,63}$"


class EmployeeProfile(BaseModel):
    """一个数字员工的身份、岗位配置与 Actor 运行状态。"""

    model_config = ConfigDict(extra="forbid", frozen=True)

    employee_id: str = Field(pattern=EMPLOYEE_ID_PATTERN)
    name: str = Field(min_length=1, max_length=120)
    persona: str = Field(default="", max_length=4000)
    repository_id: str | None = None
    default_workflow_id: str | None = None
    preset: str | None = None
    memory_scope: str = Field(min_length=1, max_length=120)
    actor_state: EmployeeActorState = "sleeping"
    active_run_id: str | None = None
    status: EmployeeStatus = "active"
    created_at: str
    updated_at: str


class MessageAttachment(BaseModel):
    """频道消息引用的本地工作区产物。"""

    model_config = ConfigDict(extra="forbid", frozen=True)

    attachment_id: str
    name: str = Field(min_length=1, max_length=255)
    path: str = Field(min_length=1)
    mime_type: str = Field(default="application/octet-stream", max_length=120)
    size_bytes: int | None = Field(default=None, ge=0)


class Channel(BaseModel):
    """员工与人或其他员工之间的消息流；私聊是首个频道形态。"""

    model_config = ConfigDict(extra="forbid", frozen=True)

    channel_id: str
    employee_id: str
    kind: ChannelKind
    members: tuple[str, ...] = ()
    created_at: str


class ChannelMessage(BaseModel):
    """频道内一条文本、状态卡片或带产物附件的汇报。"""

    model_config = ConfigDict(extra="forbid", frozen=True)

    message_id: str
    channel_id: str
    employee_id: str
    sequence: int = Field(ge=1)
    sender: MessageSender
    event_type: MessageEventType
    text: str
    payload: dict[str, object] = Field(default_factory=dict)
    attachments: tuple[MessageAttachment, ...] = ()
    created_at: str


class ActorMailboxItem(BaseModel):
    """等待某个员工 Actor 串行处理的一条入站消息。"""

    model_config = ConfigDict(extra="forbid", frozen=True)

    item_id: str
    sequence: int = Field(ge=1)
    employee_id: str
    channel_id: str
    text: str
    source: Literal["dm", "webhook"]
    state: MailboxItemState
    created_at: str
    processed_at: str | None = None
    error: str | None = None


class WebhookSubscription(BaseModel):
    """一条出站推送或入站触发的 Webhook 订阅；密钥不随模型返回。"""

    model_config = ConfigDict(extra="forbid", frozen=True)

    hook_id: str
    employee_id: str | None = None
    channel_id: str | None = None
    direction: WebhookDirection
    url: str | None = None
    active: bool = True
    created_at: str


class WebhookDelivery(BaseModel):
    """一次出站事件的投递进度与退避重试位置。"""

    model_config = ConfigDict(extra="forbid", frozen=True)

    delivery_id: str
    hook_id: str
    event_id: str
    event_type: str
    payload: dict[str, object] = Field(default_factory=dict)
    status: WebhookDeliveryStatus
    attempts: int = Field(default=0, ge=0)
    next_attempt_at: str | None = None
    last_error: str | None = None
    created_at: str
    updated_at: str


__all__ = [
    "ActorMailboxItem",
    "Channel",
    "ChannelMessage",
    "EmployeeProfile",
    "MessageAttachment",
    "WebhookDelivery",
    "WebhookSubscription",
]
