"""数字员工、频道消息、Mailbox 与 Webhook 的严格 SQLite 持久化。"""

from __future__ import annotations

import json
import sqlite3
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

from backend.core.shared.interfaces.digital_employee import IDigitalEmployeeStore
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

_CREATE_EMPLOYEES = """
CREATE TABLE IF NOT EXISTS digital_employees (
    employee_id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    persona TEXT NOT NULL,
    repository_id TEXT,
    default_workflow_id TEXT,
    preset TEXT,
    memory_scope TEXT NOT NULL,
    actor_state TEXT NOT NULL,
    active_run_id TEXT,
    status TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
)
"""

_CREATE_CHANNELS = """
CREATE TABLE IF NOT EXISTS employee_channels (
    channel_id TEXT PRIMARY KEY,
    employee_id TEXT NOT NULL REFERENCES digital_employees(employee_id) ON DELETE CASCADE,
    kind TEXT NOT NULL,
    members_json TEXT NOT NULL,
    created_at TEXT NOT NULL
)
"""

_CREATE_MESSAGES = """
CREATE TABLE IF NOT EXISTS channel_messages (
    message_id TEXT PRIMARY KEY,
    channel_id TEXT NOT NULL REFERENCES employee_channels(channel_id) ON DELETE CASCADE,
    employee_id TEXT NOT NULL,
    sequence INTEGER NOT NULL,
    sender TEXT NOT NULL,
    event_type TEXT NOT NULL,
    text TEXT NOT NULL,
    payload_json TEXT NOT NULL,
    attachments_json TEXT NOT NULL,
    created_at TEXT NOT NULL,
    UNIQUE (channel_id, sequence)
)
"""

_CREATE_MAILBOX = """
CREATE TABLE IF NOT EXISTS actor_mailbox (
    sequence INTEGER PRIMARY KEY AUTOINCREMENT,
    item_id TEXT NOT NULL UNIQUE,
    employee_id TEXT NOT NULL REFERENCES digital_employees(employee_id) ON DELETE CASCADE,
    channel_id TEXT NOT NULL,
    text TEXT NOT NULL,
    source TEXT NOT NULL,
    state TEXT NOT NULL,
    created_at TEXT NOT NULL,
    processed_at TEXT,
    error TEXT
)
"""

_CREATE_MEMORY_NOTES = """
CREATE TABLE IF NOT EXISTS employee_memory_notes (
    note_id INTEGER PRIMARY KEY AUTOINCREMENT,
    employee_id TEXT NOT NULL REFERENCES digital_employees(employee_id) ON DELETE CASCADE,
    run_id TEXT,
    text TEXT NOT NULL,
    created_at TEXT NOT NULL
)
"""

_CREATE_WEBHOOKS = """
CREATE TABLE IF NOT EXISTS webhook_subscriptions (
    hook_id TEXT PRIMARY KEY,
    employee_id TEXT REFERENCES digital_employees(employee_id) ON DELETE CASCADE,
    channel_id TEXT,
    direction TEXT NOT NULL,
    url TEXT,
    secret TEXT NOT NULL,
    active INTEGER NOT NULL,
    created_at TEXT NOT NULL
)
"""

_CREATE_DELIVERIES = """
CREATE TABLE IF NOT EXISTS webhook_deliveries (
    delivery_id TEXT PRIMARY KEY,
    hook_id TEXT NOT NULL REFERENCES webhook_subscriptions(hook_id) ON DELETE CASCADE,
    event_id TEXT NOT NULL,
    event_type TEXT NOT NULL,
    payload_json TEXT NOT NULL,
    status TEXT NOT NULL,
    attempts INTEGER NOT NULL,
    next_attempt_at TEXT,
    last_error TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
)
"""

_CREATE_INBOUND_EVENTS = """
CREATE TABLE IF NOT EXISTS webhook_inbound_events (
    event_id TEXT PRIMARY KEY,
    hook_id TEXT NOT NULL,
    employee_id TEXT NOT NULL,
    received_at TEXT NOT NULL
)
"""


class SqliteDigitalEmployeeStore(IDigitalEmployeeStore):
    """与 Console 历史和工作流运行共用文件的员工存储。"""

    def __init__(self, db_path: str | Path) -> None:
        """初始化 SQLite 文件并幂等创建员工相关表。"""
        self._db_path = Path(db_path).expanduser()
        self._db_path.parent.mkdir(parents=True, exist_ok=True)
        with self._transaction() as connection:
            for create_statement in (
                _CREATE_EMPLOYEES,
                _CREATE_CHANNELS,
                _CREATE_MESSAGES,
                _CREATE_MAILBOX,
                _CREATE_MEMORY_NOTES,
                _CREATE_WEBHOOKS,
                _CREATE_DELIVERIES,
                _CREATE_INBOUND_EVENTS,
            ):
                connection.execute(create_statement)
            connection.execute(
                "CREATE UNIQUE INDEX IF NOT EXISTS idx_employee_dm_channel "
                "ON employee_channels (employee_id) WHERE kind = 'dm'"
            )
            connection.execute(
                "CREATE INDEX IF NOT EXISTS idx_actor_mailbox_claim "
                "ON actor_mailbox (employee_id, state, sequence)"
            )
            connection.execute(
                "CREATE INDEX IF NOT EXISTS idx_webhook_delivery_due "
                "ON webhook_deliveries (status, next_attempt_at)"
            )

    @contextmanager
    def _transaction(self) -> Iterator[sqlite3.Connection]:
        """运行短写事务，SQLite 错误传播给调用方。"""
        connection = sqlite3.connect(str(self._db_path), timeout=5, isolation_level=None)
        connection.row_factory = sqlite3.Row
        try:
            connection.execute("PRAGMA busy_timeout=5000")
            connection.execute("PRAGMA foreign_keys=ON")
            connection.execute("BEGIN IMMEDIATE")
            try:
                yield connection
            except BaseException:
                connection.rollback()
                raise
            else:
                connection.commit()
        finally:
            connection.close()

    @contextmanager
    def _read(self) -> Iterator[sqlite3.Connection]:
        """打开只读查询用的短连接，不占用写事务。"""
        connection = sqlite3.connect(str(self._db_path), timeout=5, isolation_level=None)
        connection.row_factory = sqlite3.Row
        try:
            connection.execute("PRAGMA busy_timeout=5000")
            yield connection
        finally:
            connection.close()

    def create_employee(self, profile: EmployeeProfile) -> None:
        """保存新员工；ID 已存在时抛出 ``FileExistsError``。"""
        try:
            with self._transaction() as connection:
                connection.execute(
                    "INSERT INTO digital_employees (employee_id, name, persona, repository_id, "
                    "default_workflow_id, preset, memory_scope, actor_state, active_run_id, "
                    "status, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    _employee_values(profile),
                )
        except sqlite3.IntegrityError as exc:
            raise FileExistsError(f"数字员工 {profile.employee_id} 已存在。") from exc

    def get_employee(self, employee_id: str) -> EmployeeProfile | None:
        """按 ID 读取员工，不存在时返回 ``None``。"""
        with self._read() as connection:
            row = connection.execute(
                "SELECT * FROM digital_employees WHERE employee_id = ?", (employee_id,)
            ).fetchone()
        return _employee_from_row(row) if row is not None else None

    def list_employees(self) -> tuple[EmployeeProfile, ...]:
        """按创建时间列出全部员工。"""
        with self._read() as connection:
            rows = connection.execute(
                "SELECT * FROM digital_employees ORDER BY created_at, employee_id"
            ).fetchall()
        return tuple(_employee_from_row(row) for row in rows)

    def update_employee(self, profile: EmployeeProfile) -> None:
        """覆盖保存员工配置；不存在时抛出 ``FileNotFoundError``。"""
        with self._transaction() as connection:
            cursor = connection.execute(
                "UPDATE digital_employees SET name = ?, persona = ?, repository_id = ?, "
                "default_workflow_id = ?, preset = ?, memory_scope = ?, actor_state = ?, "
                "active_run_id = ?, status = ?, created_at = ?, updated_at = ? "
                "WHERE employee_id = ?",
                _employee_values(profile)[1:] + (profile.employee_id,),
            )
        if cursor.rowcount == 0:
            raise FileNotFoundError(f"找不到数字员工 {profile.employee_id}。")

    def set_actor_state(
        self,
        employee_id: str,
        *,
        actor_state: EmployeeActorState,
        active_run_id: str | None = None,
    ) -> None:
        """更新员工的 Actor 运行状态与当前托管的工作流运行。"""
        with self._transaction() as connection:
            connection.execute(
                "UPDATE digital_employees SET actor_state = ?, active_run_id = ?, updated_at = ? "
                "WHERE employee_id = ?",
                (actor_state, active_run_id, utc_now_text(), employee_id),
            )

    def ensure_dm_channel(self, employee_id: str) -> Channel:
        """返回员工的私聊频道，不存在时创建。"""
        with self._transaction() as connection:
            row = connection.execute(
                "SELECT * FROM employee_channels WHERE employee_id = ? AND kind = 'dm'",
                (employee_id,),
            ).fetchone()
            if row is not None:
                return _channel_from_row(row)
            channel = Channel(
                channel_id=str(uuid.uuid4()),
                employee_id=employee_id,
                kind="dm",
                members=(employee_id, "owner"),
                created_at=utc_now_text(),
            )
            connection.execute(
                "INSERT INTO employee_channels "
                "(channel_id, employee_id, kind, members_json, created_at) VALUES (?, ?, ?, ?, ?)",
                (
                    channel.channel_id,
                    channel.employee_id,
                    channel.kind,
                    _json_text(channel.members),
                    channel.created_at,
                ),
            )
            return channel

    def get_channel(self, channel_id: str) -> Channel | None:
        """按 ID 读取频道。"""
        with self._read() as connection:
            row = connection.execute(
                "SELECT * FROM employee_channels WHERE channel_id = ?", (channel_id,)
            ).fetchone()
        return _channel_from_row(row) if row is not None else None

    def list_channels(self, employee_id: str | None = None) -> tuple[Channel, ...]:
        """列出频道，可按员工过滤。"""
        query = "SELECT * FROM employee_channels"
        parameters: tuple[object, ...] = ()
        if employee_id is not None:
            query += " WHERE employee_id = ?"
            parameters = (employee_id,)
        with self._read() as connection:
            rows = connection.execute(
                query + " ORDER BY created_at, channel_id", parameters
            ).fetchall()
        return tuple(_channel_from_row(row) for row in rows)

    def add_message(self, message: ChannelMessage) -> ChannelMessage:
        """追加一条消息并分配频道内递增序号。"""
        with self._transaction() as connection:
            next_sequence = connection.execute(
                "SELECT COALESCE(MAX(sequence), 0) + 1 FROM channel_messages "
                "WHERE channel_id = ?",
                (message.channel_id,),
            ).fetchone()[0]
            stored_message = message.model_copy(update={"sequence": int(next_sequence)})
            connection.execute(
                "INSERT INTO channel_messages (message_id, channel_id, employee_id, sequence, "
                "sender, event_type, text, payload_json, attachments_json, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    stored_message.message_id,
                    stored_message.channel_id,
                    stored_message.employee_id,
                    stored_message.sequence,
                    stored_message.sender,
                    stored_message.event_type,
                    stored_message.text,
                    _json_text(stored_message.payload),
                    _json_text(
                        [attachment.model_dump() for attachment in stored_message.attachments]
                    ),
                    stored_message.created_at,
                ),
            )
        return stored_message

    def list_messages(
        self, channel_id: str, *, after_sequence: int = 0, limit: int = 100
    ) -> tuple[ChannelMessage, ...]:
        """按序号升序读取指定序号之后的消息。"""
        if not 1 <= limit <= 1000:
            raise ValueError("频道消息 limit 必须在 1 到 1000 之间。")
        with self._read() as connection:
            rows = connection.execute(
                "SELECT * FROM channel_messages WHERE channel_id = ? AND sequence > ? "
                "ORDER BY sequence LIMIT ?",
                (channel_id, after_sequence, limit),
            ).fetchall()
        return tuple(_message_from_row(row) for row in rows)

    def find_attachment(self, channel_id: str, attachment_id: str) -> MessageAttachment | None:
        """在频道消息中查找产物附件引用。"""
        for message in self.list_messages(channel_id, limit=1000):
            for attachment in message.attachments:
                if attachment.attachment_id == attachment_id:
                    return attachment
        return None

    def enqueue_mailbox(
        self, employee_id: str, channel_id: str, text: str, source: str
    ) -> ActorMailboxItem:
        """把一条入站消息排到员工 Mailbox 末尾。"""
        item_id = str(uuid.uuid4())
        with self._transaction() as connection:
            cursor = connection.execute(
                "INSERT INTO actor_mailbox "
                "(item_id, employee_id, channel_id, text, source, state, created_at) "
                "VALUES (?, ?, ?, ?, ?, 'pending', ?)",
                (item_id, employee_id, channel_id, text, source, utc_now_text()),
            )
            sequence = cursor.lastrowid
        return ActorMailboxItem(
            item_id=item_id,
            sequence=int(sequence or 0),
            employee_id=employee_id,
            channel_id=channel_id,
            text=text,
            source=source,  # type: ignore[arg-type]
            state="pending",
            created_at=utc_now_text(),
        )

    def claim_next_mailbox_item(self, employee_id: str) -> ActorMailboxItem | None:
        """原子认领该员工最早的一条待处理消息。"""
        with self._transaction() as connection:
            row = connection.execute(
                "SELECT * FROM actor_mailbox WHERE employee_id = ? AND state = 'pending' "
                "ORDER BY sequence LIMIT 1",
                (employee_id,),
            ).fetchone()
            if row is None:
                return None
            connection.execute(
                "UPDATE actor_mailbox SET state = 'processing' WHERE item_id = ?",
                (row["item_id"],),
            )
        return _mailbox_item_from_row(row, state="processing")

    def finish_mailbox_item(self, item_id: str, state: str, error: str | None = None) -> None:
        """记录一条 Mailbox 消息的处理结果。"""
        with self._transaction() as connection:
            connection.execute(
                "UPDATE actor_mailbox SET state = ?, processed_at = ?, error = ? WHERE item_id = ?",
                (state, utc_now_text(), error, item_id),
            )

    def requeue_stale_mailbox(self, employee_id: str) -> int:
        """把遗留的 processing 消息重新排队，返回条数。"""
        with self._transaction() as connection:
            cursor = connection.execute(
                "UPDATE actor_mailbox SET state = 'pending' "
                "WHERE employee_id = ? AND state = 'processing'",
                (employee_id,),
            )
            return int(cursor.rowcount)

    def add_memory_note(self, employee_id: str, text: str, run_id: str | None = None) -> None:
        """向员工的隔离记忆追加一条短观察。"""
        with self._transaction() as connection:
            connection.execute(
                "INSERT INTO employee_memory_notes (employee_id, run_id, text, created_at) "
                "VALUES (?, ?, ?, ?)",
                (employee_id, run_id, text, utc_now_text()),
            )

    def list_memory_notes(self, employee_id: str, limit: int = 20) -> tuple[str, ...]:
        """读取员工最近的记忆观察，按时间升序返回。"""
        with self._read() as connection:
            rows = connection.execute(
                "SELECT text FROM employee_memory_notes WHERE employee_id = ? "
                "ORDER BY note_id DESC LIMIT ?",
                (employee_id, limit),
            ).fetchall()
        return tuple(row["text"] for row in reversed(rows))

    def create_webhook(self, subscription: WebhookSubscription, secret: str) -> None:
        """保存订阅及其签名密钥。"""
        with self._transaction() as connection:
            connection.execute(
                "INSERT INTO webhook_subscriptions "
                "(hook_id, employee_id, channel_id, direction, url, secret, active, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    subscription.hook_id,
                    subscription.employee_id,
                    subscription.channel_id,
                    subscription.direction,
                    subscription.url,
                    secret,
                    int(subscription.active),
                    subscription.created_at,
                ),
            )

    def get_webhook(self, hook_id: str) -> WebhookSubscription | None:
        """按 ID 读取订阅。"""
        with self._read() as connection:
            row = connection.execute(
                "SELECT * FROM webhook_subscriptions WHERE hook_id = ?", (hook_id,)
            ).fetchone()
        return _webhook_from_row(row) if row is not None else None

    def get_webhook_secret(self, hook_id: str) -> str | None:
        """读取订阅密钥，仅供验签与签名使用。"""
        with self._read() as connection:
            row = connection.execute(
                "SELECT secret FROM webhook_subscriptions WHERE hook_id = ?", (hook_id,)
            ).fetchone()
        return row["secret"] if row is not None else None

    def list_webhooks(self, employee_id: str | None = None) -> tuple[WebhookSubscription, ...]:
        """列出订阅，可按员工过滤。"""
        query = "SELECT * FROM webhook_subscriptions"
        parameters: tuple[object, ...] = ()
        if employee_id is not None:
            query += " WHERE employee_id = ?"
            parameters = (employee_id,)
        with self._read() as connection:
            rows = connection.execute(
                query + " ORDER BY created_at, hook_id", parameters
            ).fetchall()
        return tuple(_webhook_from_row(row) for row in rows)

    def delete_webhook(self, hook_id: str) -> bool:
        """删除订阅，不存在时返回 ``False``。"""
        with self._transaction() as connection:
            cursor = connection.execute(
                "DELETE FROM webhook_subscriptions WHERE hook_id = ?", (hook_id,)
            )
            return bool(cursor.rowcount)

    def add_delivery(self, delivery: WebhookDelivery) -> None:
        """登记一条待投递的出站事件。"""
        with self._transaction() as connection:
            connection.execute(
                "INSERT INTO webhook_deliveries (delivery_id, hook_id, event_id, event_type, "
                "payload_json, status, attempts, next_attempt_at, last_error, created_at, "
                "updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                _delivery_values(delivery),
            )

    def update_delivery(self, delivery: WebhookDelivery) -> None:
        """保存投递尝试后的进度。"""
        with self._transaction() as connection:
            connection.execute(
                "UPDATE webhook_deliveries SET status = ?, attempts = ?, next_attempt_at = ?, "
                "last_error = ?, updated_at = ? WHERE delivery_id = ?",
                (
                    delivery.status,
                    delivery.attempts,
                    delivery.next_attempt_at,
                    delivery.last_error,
                    delivery.updated_at,
                    delivery.delivery_id,
                ),
            )

    def list_deliveries(self, hook_id: str, limit: int = 100) -> tuple[WebhookDelivery, ...]:
        """列出某订阅最近的投递记录。"""
        if not 1 <= limit <= 1000:
            raise ValueError("投递记录 limit 必须在 1 到 1000 之间。")
        with self._read() as connection:
            rows = connection.execute(
                "SELECT * FROM webhook_deliveries WHERE hook_id = ? "
                "ORDER BY created_at DESC LIMIT ?",
                (hook_id, limit),
            ).fetchall()
        return tuple(_delivery_from_row(row) for row in reversed(rows))

    def list_due_deliveries(self, now: str) -> tuple[WebhookDelivery, ...]:
        """列出已到重试时间的未完成投递。"""
        with self._read() as connection:
            rows = connection.execute(
                "SELECT * FROM webhook_deliveries WHERE status = 'pending' "
                "AND (next_attempt_at IS NULL OR next_attempt_at <= ?) "
                "ORDER BY created_at LIMIT 50",
                (now,),
            ).fetchall()
        return tuple(_delivery_from_row(row) for row in rows)

    def register_inbound_event(
        self, event_id: str, hook_id: str, employee_id: str, received_at: str
    ) -> bool:
        """登记入站事件 ID；重复事件返回 ``False``。"""
        try:
            with self._transaction() as connection:
                connection.execute(
                    "INSERT INTO webhook_inbound_events (event_id, hook_id, employee_id, "
                    "received_at) VALUES (?, ?, ?, ?)",
                    (event_id, hook_id, employee_id, received_at),
                )
        except sqlite3.IntegrityError:
            return False
        return True


def utc_now_text() -> str:
    """返回带 UTC 偏移的机器时间戳。"""
    return datetime.now(timezone.utc).isoformat()


def _json_text(value: object) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True)


def _employee_values(profile: EmployeeProfile) -> tuple[object, ...]:
    return (
        profile.employee_id,
        profile.name,
        profile.persona,
        profile.repository_id,
        profile.default_workflow_id,
        profile.preset,
        profile.memory_scope,
        profile.actor_state,
        profile.active_run_id,
        profile.status,
        profile.created_at,
        profile.updated_at,
    )


def _employee_from_row(row: sqlite3.Row) -> EmployeeProfile:
    return EmployeeProfile(
        employee_id=row["employee_id"],
        name=row["name"],
        persona=row["persona"],
        repository_id=row["repository_id"],
        default_workflow_id=row["default_workflow_id"],
        preset=row["preset"],
        memory_scope=row["memory_scope"],
        actor_state=row["actor_state"],
        active_run_id=row["active_run_id"],
        status=row["status"],
        created_at=row["created_at"],
        updated_at=row["updated_at"],
    )


def _channel_from_row(row: sqlite3.Row) -> Channel:
    return Channel(
        channel_id=row["channel_id"],
        employee_id=row["employee_id"],
        kind=row["kind"],
        members=tuple(json.loads(row["members_json"])),
        created_at=row["created_at"],
    )


def _message_from_row(row: sqlite3.Row) -> ChannelMessage:
    return ChannelMessage(
        message_id=row["message_id"],
        channel_id=row["channel_id"],
        employee_id=row["employee_id"],
        sequence=row["sequence"],
        sender=row["sender"],
        event_type=row["event_type"],
        text=row["text"],
        payload=json.loads(row["payload_json"]),
        attachments=tuple(
            MessageAttachment.model_validate(item) for item in json.loads(row["attachments_json"])
        ),
        created_at=row["created_at"],
    )


def _mailbox_item_from_row(row: sqlite3.Row, *, state: str) -> ActorMailboxItem:
    return ActorMailboxItem(
        item_id=row["item_id"],
        sequence=row["sequence"],
        employee_id=row["employee_id"],
        channel_id=row["channel_id"],
        text=row["text"],
        source=row["source"],
        state=state,  # type: ignore[arg-type]
        created_at=row["created_at"],
        processed_at=row["processed_at"],
        error=row["error"],
    )


def _webhook_from_row(row: sqlite3.Row) -> WebhookSubscription:
    return WebhookSubscription(
        hook_id=row["hook_id"],
        employee_id=row["employee_id"],
        channel_id=row["channel_id"],
        direction=row["direction"],
        url=row["url"],
        active=bool(row["active"]),
        created_at=row["created_at"],
    )


def _delivery_values(delivery: WebhookDelivery) -> tuple[object, ...]:
    return (
        delivery.delivery_id,
        delivery.hook_id,
        delivery.event_id,
        delivery.event_type,
        _json_text(delivery.payload),
        delivery.status,
        delivery.attempts,
        delivery.next_attempt_at,
        delivery.last_error,
        delivery.created_at,
        delivery.updated_at,
    )


def _delivery_from_row(row: sqlite3.Row) -> WebhookDelivery:
    return WebhookDelivery(
        delivery_id=row["delivery_id"],
        hook_id=row["hook_id"],
        event_id=row["event_id"],
        event_type=row["event_type"],
        payload=json.loads(row["payload_json"]),
        status=row["status"],
        attempts=row["attempts"],
        next_attempt_at=row["next_attempt_at"],
        last_error=row["last_error"],
        created_at=row["created_at"],
        updated_at=row["updated_at"],
    )


__all__ = ["SqliteDigitalEmployeeStore", "utc_now_text"]
