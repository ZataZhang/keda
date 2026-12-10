"""数字员工管理、频道消息流与双向 Webhook 的用例编排。"""

from __future__ import annotations

import hmac
import secrets
import uuid
from collections.abc import Mapping
from typing import TYPE_CHECKING
from datetime import datetime, timezone
from urllib.parse import urlparse

from backend.core.shared.interfaces.digital_employee import (
    IDigitalEmployeeStore,
    IWebhookDispatcher,
)
from backend.core.shared.models.digital_employee import (
    Channel,
    ChannelMessage,
    EmployeeProfile,
    MessageAttachment,
    WebhookDelivery,
    WebhookSubscription,
)
from backend.infrastructure.persistence.console_store_employees import utc_now_text

if TYPE_CHECKING:
    from backend.core.use_cases.digital_employee_actor import EmployeeActor

_EMPLOYEE_PATCH_FIELDS = {
    "name": str,
    "persona": str,
    "repository_id": str,
    "default_workflow_id": str,
    "preset": str,
    "active": bool,
}


class DigitalEmployeeService:
    """员工、频道与 Webhook 的入口；Actor 通过 ``bind_actor`` 接入消息唤醒。"""

    def __init__(self, store: IDigitalEmployeeStore, dispatcher: IWebhookDispatcher) -> None:
        """绑定员工存储与出站 Webhook 投递器。"""
        self._store = store
        self._dispatcher = dispatcher
        self._actor: EmployeeActor | None = None

    @property
    def store(self) -> IDigitalEmployeeStore:
        """底层员工存储，供 Actor 读写运行事实。"""
        return self._store

    def bind_actor(self, actor: EmployeeActor) -> None:
        """接入 Actor；未接入时消息只入队不唤醒。"""
        self._actor = actor

    def drain_actor(self, employee_id: str) -> int:
        """在当前线程同步处理完员工的待处理消息，返回处理条数。"""
        if self._actor is None:
            return 0
        return self._actor.drain(employee_id)

    def create_employee(
        self,
        *,
        employee_id: str,
        name: str,
        persona: str = "",
        repository_id: str | None = None,
        default_workflow_id: str | None = None,
        preset: str | None = None,
    ) -> EmployeeProfile:
        """创建员工并分配独立的 ``employee:<id>`` 记忆命名空间。"""
        now = utc_now_text()
        profile = EmployeeProfile(
            employee_id=employee_id,
            name=name.strip(),
            persona=persona.strip(),
            repository_id=repository_id,
            default_workflow_id=default_workflow_id,
            preset=preset,
            memory_scope=f"employee:{employee_id}",
            created_at=now,
            updated_at=now,
        )
        self._store.create_employee(profile)
        return profile

    def get_employee(self, employee_id: str) -> EmployeeProfile:
        """读取员工；不存在时抛出 ``FileNotFoundError``。"""
        profile = self._store.get_employee(employee_id)
        if profile is None:
            raise FileNotFoundError(f"找不到数字员工 {employee_id}。")
        return profile

    def list_employees(self) -> tuple[EmployeeProfile, ...]:
        """列出全部员工。"""
        return self._store.list_employees()

    def update_employee(self, employee_id: str, patch: Mapping[str, object]) -> EmployeeProfile:
        """按给定字段更新员工，``active=False`` 表示停用。"""
        profile = self.get_employee(employee_id)
        changes: dict[str, object] = {}
        for field_name, field_value in patch.items():
            field_type = _EMPLOYEE_PATCH_FIELDS.get(field_name)
            if field_type is None:
                raise ValueError(f"不支持更新的字段：{field_name}。")
            if field_value is not None and not isinstance(field_value, field_type):
                raise ValueError(f"字段 {field_name} 的类型不正确。")
            if field_name == "active":
                changes["status"] = "active" if field_value else "disabled"
            else:
                changes[field_name] = field_value
        if "name" in changes and not str(changes["name"]).strip():
            raise ValueError("员工名称不能为空。")
        updated_profile = profile.model_copy(update={**changes, "updated_at": utc_now_text()})
        self._store.update_employee(updated_profile)
        return updated_profile

    def get_or_create_dm_channel(self, employee_id: str) -> Channel:
        """返回员工的私聊频道；员工不存在时不会创建孤儿频道。"""
        self.get_employee(employee_id)
        return self._store.ensure_dm_channel(employee_id)

    def get_channel(self, channel_id: str) -> Channel:
        """读取频道；不存在时抛出 ``FileNotFoundError``。"""
        channel = self._store.get_channel(channel_id)
        if channel is None:
            raise FileNotFoundError(f"找不到频道 {channel_id}。")
        return channel

    def list_channels(self, employee_id: str | None = None) -> tuple[Channel, ...]:
        """列出频道，可按员工过滤。"""
        return self._store.list_channels(employee_id)

    def list_history(
        self, channel_id: str, *, after_sequence: int = 0, limit: int = 100
    ) -> tuple[ChannelMessage, ...]:
        """读取频道消息；频道不存在时抛出 ``FileNotFoundError``。"""
        self.get_channel(channel_id)
        return self._store.list_messages(channel_id, after_sequence=after_sequence, limit=limit)

    def send_message(self, employee_id: str, text: str, *, source: str = "dm") -> ChannelMessage:
        """把人的消息写入私聊频道与 Mailbox，并唤醒该员工的 Actor。"""
        if not text.strip():
            raise ValueError("消息内容不能为空。")
        profile = self.get_employee(employee_id)
        if profile.status != "active":
            raise PermissionError(f"数字员工 {employee_id} 已停用。")
        channel = self._store.ensure_dm_channel(employee_id)
        message = self.post_message(
            employee_id,
            channel.channel_id,
            sender="human",
            event_type="text",
            text=text.strip(),
        )
        self._store.enqueue_mailbox(employee_id, channel.channel_id, text.strip(), source)
        self._wake(employee_id)
        return message

    def post_message(
        self,
        employee_id: str,
        channel_id: str,
        *,
        sender: str,
        event_type: str,
        text: str,
        payload: Mapping[str, object] | None = None,
        attachments: tuple[MessageAttachment, ...] = (),
        webhook_event: str | None = None,
    ) -> ChannelMessage:
        """追加一条频道消息，并可为出站 Webhook 登记一条待投递事件。"""
        message = self._store.add_message(
            ChannelMessage(
                message_id=str(uuid.uuid4()),
                channel_id=channel_id,
                employee_id=employee_id,
                sequence=1,
                sender=sender,  # type: ignore[arg-type]
                event_type=event_type,  # type: ignore[arg-type]
                text=text,
                payload=dict(payload or {}),
                attachments=attachments,
                created_at=utc_now_text(),
            )
        )
        if webhook_event is not None:
            self._announce(message, webhook_event)
        return message

    def register_webhook(
        self,
        *,
        employee_id: str | None,
        direction: str,
        channel_id: str | None = None,
        url: str | None = None,
    ) -> tuple[WebhookSubscription, str]:
        """登记出站推送或入站触发订阅，密钥仅在创建时返回一次。"""
        if direction not in {"outgoing", "inbound"}:
            raise ValueError("Webhook direction 只接受 outgoing 或 inbound。")
        if direction == "outgoing":
            parsed_url = urlparse(url or "")
            if parsed_url.scheme not in {"http", "https"} or not parsed_url.netloc:
                raise ValueError("出站 Webhook 需要有效的 http(s) 目标地址。")
        else:
            if not employee_id:
                raise ValueError("入站 Webhook 需要指定目标数字员工。")
            self.get_employee(employee_id)
        secret = secrets.token_hex(32)
        subscription = WebhookSubscription(
            hook_id=str(uuid.uuid4()),
            employee_id=employee_id,
            channel_id=channel_id,
            direction=direction,  # type: ignore[arg-type]
            url=url if direction == "outgoing" else None,
            created_at=utc_now_text(),
        )
        self._store.create_webhook(subscription, secret)
        return subscription, secret

    def list_webhooks(self, employee_id: str | None = None) -> tuple[WebhookSubscription, ...]:
        """列出 Webhook 订阅。"""
        return self._store.list_webhooks(employee_id)

    def remove_webhook(self, hook_id: str) -> None:
        """删除订阅；不存在时抛出 ``FileNotFoundError``。"""
        if not self._store.delete_webhook(hook_id):
            raise FileNotFoundError(f"找不到 Webhook 订阅 {hook_id}。")

    def list_deliveries(self, hook_id: str) -> tuple[WebhookDelivery, ...]:
        """列出某订阅的投递记录。"""
        if self._store.get_webhook(hook_id) is None:
            raise FileNotFoundError(f"找不到 Webhook 订阅 {hook_id}。")
        return self._store.list_deliveries(hook_id)

    def accept_inbound_webhook(
        self,
        hook_id: str,
        *,
        event_id: str,
        body: bytes,
        text: str,
        signature: str | None = None,
        bearer_token: str | None = None,
    ) -> bool:
        """验签、按事件 ID 去重后把入站事件写入员工 Mailbox。

        Returns:
            新事件返回 ``True``；重复的 ``event_id`` 被幂等忽略并返回 ``False``。
        """
        subscription = self._store.get_webhook(hook_id)
        if subscription is None or subscription.direction != "inbound" or not subscription.active:
            raise FileNotFoundError(f"找不到入站 Webhook {hook_id}。")
        secret = self._store.get_webhook_secret(hook_id) or ""
        signature_matches = signature is not None and hmac.compare_digest(
            signature, self._dispatcher.sign(secret, body)
        )
        token_matches = bool(bearer_token) and hmac.compare_digest(bearer_token or "", secret)
        if not (signature_matches or token_matches):
            raise PermissionError("Webhook 验签失败。")
        if not event_id.strip():
            raise ValueError("缺少 X-Keda-Event-Id。")
        if not text.strip():
            raise ValueError("入站事件缺少 text。")
        if not self._store.register_inbound_event(
            event_id.strip(), hook_id, subscription.employee_id or "", utc_now_text()
        ):
            return False
        self.send_message(subscription.employee_id or "", text, source="webhook")
        return True

    def _announce(self, message: ChannelMessage, event_type: str) -> None:
        event_id = str(uuid.uuid4())
        payload: dict[str, object] = {
            "event_id": event_id,
            "type": event_type,
            "occurred_at": datetime.now(timezone.utc).isoformat(),
            "message": message.model_dump(mode="json"),
        }
        targets = [
            subscription
            for subscription in self._store.list_webhooks(message.employee_id)
            if subscription.direction == "outgoing"
            and subscription.active
            and subscription.employee_id in {message.employee_id, None}
        ]
        for subscription in targets:
            self._store.add_delivery(
                WebhookDelivery(
                    delivery_id=str(uuid.uuid4()),
                    hook_id=subscription.hook_id,
                    event_id=event_id,
                    event_type=event_type,
                    payload=payload,
                    status="pending",
                    created_at=utc_now_text(),
                    updated_at=utc_now_text(),
                )
            )
        if targets:
            self._dispatcher.notify()

    def _wake(self, employee_id: str) -> None:
        if self._actor is not None:
            self._actor.wake(employee_id)


__all__ = ["DigitalEmployeeService"]
