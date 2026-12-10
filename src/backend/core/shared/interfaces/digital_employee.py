"""数字员工存储与出站 Webhook 投递端口。"""

from __future__ import annotations

from abc import ABC, abstractmethod

from backend.core.shared.models.digital_employee import (
    ActorMailboxItem,
    Channel,
    ChannelMessage,
    EmployeeActorState,
    EmployeeProfile,
    MessageAttachment,
    WebhookDelivery,
    WebhookSubscription,
)


class IDigitalEmployeeStore(ABC):
    """员工、频道消息、Mailbox 与 Webhook 记录的持久化边界。"""

    @abstractmethod
    def create_employee(self, profile: EmployeeProfile) -> None:
        """保存新员工；ID 已存在时抛出 ``FileExistsError``。"""

    @abstractmethod
    def get_employee(self, employee_id: str) -> EmployeeProfile | None:
        """按 ID 读取员工，不存在时返回 ``None``。"""

    @abstractmethod
    def list_employees(self) -> tuple[EmployeeProfile, ...]:
        """按创建时间列出全部员工。"""

    @abstractmethod
    def update_employee(self, profile: EmployeeProfile) -> None:
        """覆盖保存员工配置；不存在时抛出 ``FileNotFoundError``。"""

    @abstractmethod
    def set_actor_state(
        self,
        employee_id: str,
        *,
        actor_state: EmployeeActorState,
        active_run_id: str | None = None,
    ) -> None:
        """更新员工的 Actor 运行状态与当前托管的工作流运行。"""

    @abstractmethod
    def ensure_dm_channel(self, employee_id: str) -> Channel:
        """返回员工的私聊频道，不存在时创建。"""

    @abstractmethod
    def get_channel(self, channel_id: str) -> Channel | None:
        """按 ID 读取频道。"""

    @abstractmethod
    def list_channels(self, employee_id: str | None = None) -> tuple[Channel, ...]:
        """列出频道，可按员工过滤。"""

    @abstractmethod
    def add_message(self, message: ChannelMessage) -> ChannelMessage:
        """追加一条消息并分配频道内递增序号。"""

    @abstractmethod
    def list_messages(
        self, channel_id: str, *, after_sequence: int = 0, limit: int = 100
    ) -> tuple[ChannelMessage, ...]:
        """按序号升序读取指定序号之后的消息。"""

    @abstractmethod
    def find_attachment(self, channel_id: str, attachment_id: str) -> MessageAttachment | None:
        """在频道消息中查找产物附件引用。"""

    @abstractmethod
    def enqueue_mailbox(
        self, employee_id: str, channel_id: str, text: str, source: str
    ) -> ActorMailboxItem:
        """把一条入站消息排到员工 Mailbox 末尾。"""

    @abstractmethod
    def claim_next_mailbox_item(self, employee_id: str) -> ActorMailboxItem | None:
        """原子认领该员工最早的一条待处理消息。"""

    @abstractmethod
    def finish_mailbox_item(self, item_id: str, state: str, error: str | None = None) -> None:
        """记录一条 Mailbox 消息的处理结果。"""

    @abstractmethod
    def requeue_stale_mailbox(self, employee_id: str) -> int:
        """把遗留的 processing 消息重新排队，返回条数。"""

    @abstractmethod
    def add_memory_note(self, employee_id: str, text: str, run_id: str | None = None) -> None:
        """向员工的隔离记忆追加一条短观察。"""

    @abstractmethod
    def list_memory_notes(self, employee_id: str, limit: int = 20) -> tuple[str, ...]:
        """读取员工最近的记忆观察。"""

    @abstractmethod
    def create_webhook(self, subscription: WebhookSubscription, secret: str) -> None:
        """保存订阅及其签名密钥。"""

    @abstractmethod
    def get_webhook(self, hook_id: str) -> WebhookSubscription | None:
        """按 ID 读取订阅。"""

    @abstractmethod
    def get_webhook_secret(self, hook_id: str) -> str | None:
        """读取订阅密钥，仅供验签与签名使用。"""

    @abstractmethod
    def list_webhooks(self, employee_id: str | None = None) -> tuple[WebhookSubscription, ...]:
        """列出订阅，可按员工过滤。"""

    @abstractmethod
    def delete_webhook(self, hook_id: str) -> bool:
        """删除订阅，不存在时返回 ``False``。"""

    @abstractmethod
    def add_delivery(self, delivery: WebhookDelivery) -> None:
        """登记一条待投递的出站事件。"""

    @abstractmethod
    def update_delivery(self, delivery: WebhookDelivery) -> None:
        """保存投递尝试后的进度。"""

    @abstractmethod
    def list_deliveries(self, hook_id: str, limit: int = 100) -> tuple[WebhookDelivery, ...]:
        """列出某订阅最近的投递记录。"""

    @abstractmethod
    def list_due_deliveries(self, now: str) -> tuple[WebhookDelivery, ...]:
        """列出已到重试时间的未完成投递。"""

    @abstractmethod
    def register_inbound_event(
        self, event_id: str, hook_id: str, employee_id: str, received_at: str
    ) -> bool:
        """登记入站事件 ID；重复事件返回 ``False``。"""


class IWebhookDispatcher(ABC):
    """出站 Webhook 的后台投递触发点；具体 HTTP 实现在基础设施层。"""

    @abstractmethod
    def notify(self) -> None:
        """提示有新的待投递事件，不阻塞调用方。"""

    @abstractmethod
    def deliver_pending(self, *, now: str | None = None) -> int:
        """同步执行一轮到期投递，返回本次实际尝试的条数。"""

    @abstractmethod
    def sign(self, secret: str, body: bytes) -> str:
        """计算请求体的 HMAC-SHA256 签名头取值。"""


__all__ = [
    "IDigitalEmployeeStore",
    "IWebhookDispatcher",
]
