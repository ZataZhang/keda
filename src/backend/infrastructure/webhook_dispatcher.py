"""出站 Webhook 的签名、退避重试与后台投递。"""

from __future__ import annotations

import hmac
import hashlib
import json
import logging
import threading
import time
import urllib.error
import urllib.request
from collections.abc import Callable
from datetime import datetime, timedelta, timezone
from typing import Protocol

from backend.core.shared.interfaces.digital_employee import (
    IDigitalEmployeeStore,
    IWebhookDispatcher,
)
from backend.core.shared.models.digital_employee import WebhookDelivery

_logger = logging.getLogger(__name__)

_SIGNATURE_HEADER = "X-Keda-Signature-256"
_EVENT_ID_HEADER = "X-Keda-Event-Id"
MAX_DELIVERY_ATTEMPTS = 3
_BASE_BACKOFF_SECONDS = 2.0
_REQUEST_TIMEOUT_SECONDS = 10


class WebhookTransport(Protocol):
    """可替换的单次 HTTP POST 边界，便于离线验证重试与隔离。"""

    def __call__(self, url: str, body: bytes, headers: dict[str, str]) -> None:
        """发送请求；非 2xx 响应或网络错误应抛出异常。"""


def _urllib_transport(url: str, body: bytes, headers: dict[str, str]) -> None:
    request = urllib.request.Request(url, data=body, headers=headers, method="POST")
    with urllib.request.urlopen(  # noqa: S310 - 目标地址由本机订阅者显式登记。
        request, timeout=_REQUEST_TIMEOUT_SECONDS
    ) as response:
        response.read()


def sign_webhook_body(secret: str, body: bytes) -> str:
    """计算请求体的 HMAC-SHA256 签名头取值。"""
    digest = hmac.new(secret.encode("utf-8"), body, hashlib.sha256).hexdigest()
    return f"sha256={digest}"


class WebhookDispatcher(IWebhookDispatcher):
    """在后台线程投递出站事件，失败只记录进度，不阻塞调用方。"""

    def __init__(
        self,
        store: IDigitalEmployeeStore,
        *,
        transport: WebhookTransport | None = None,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        """绑定投递记录存储、HTTP 传输与退避等待函数。"""
        self._store = store
        self._transport = transport or _urllib_transport
        self._sleep = sleep
        self._wake = threading.Event()
        self._worker_lock = threading.Lock()
        self._worker: threading.Thread | None = None
        self._stop_requested = threading.Event()

    def sign(self, secret: str, body: bytes) -> str:
        """计算请求体的 HMAC-SHA256 签名头取值。"""
        return sign_webhook_body(secret, body)

    def notify(self) -> None:
        """提示有新的待投递事件，不阻塞调用方。"""
        with self._worker_lock:
            if self._worker is not None and self._worker.is_alive():
                self._wake.set()
                return
            self._stop_requested.clear()
            self._worker = threading.Thread(
                target=self._run_until_idle, name="keda-webhook-dispatcher", daemon=True
            )
            self._worker.start()

    def deliver_pending(self, *, now: str | None = None) -> int:
        """同步执行一轮到期投递，返回本次实际尝试的条数。"""
        attempt_started_at = datetime.now(timezone.utc)
        if now is not None:
            attempt_started_at = datetime.fromisoformat(now)
        attempted = 0
        for delivery in self._store.list_due_deliveries(attempt_started_at.isoformat()):
            subscription = self._store.get_webhook(delivery.hook_id)
            secret = self._store.get_webhook_secret(delivery.hook_id)
            if subscription is None or secret is None or not subscription.url:
                self._store.update_delivery(
                    delivery.model_copy(
                        update={
                            "status": "failed",
                            "last_error": "订阅已删除或缺少目标地址。",
                            "updated_at": attempt_started_at.isoformat(),
                        }
                    )
                )
                continue
            attempted += 1
            self._attempt(delivery, subscription.url, secret, attempt_started_at)
        return attempted

    def _run_until_idle(self) -> None:
        while not self._stop_requested.is_set():
            try:
                self.deliver_pending()
            except Exception:  # noqa: BLE001 - 投递失败不得影响员工主流程。
                _logger.exception("Webhook 投递轮次失败。")
            self._wake.clear()
            if self._has_pending_work():
                self._sleep(_BASE_BACKOFF_SECONDS)
                continue
            if not self._wake.wait(timeout=1.0):
                return

    def _has_pending_work(self) -> bool:
        horizon = datetime.now(timezone.utc) + timedelta(days=1)
        return bool(self._store.list_due_deliveries(horizon.isoformat()))

    def _attempt(
        self, delivery: WebhookDelivery, url: str, secret: str, attempt_started_at: datetime
    ) -> None:
        body = json.dumps(
            delivery.payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")
        ).encode("utf-8")
        headers = {
            "Content-Type": "application/json",
            _SIGNATURE_HEADER: self.sign(secret, body),
            _EVENT_ID_HEADER: delivery.event_id,
        }
        attempts = delivery.attempts + 1
        error_text: str | None = None
        try:
            self._transport(url, body, headers)
        except (urllib.error.URLError, OSError, ValueError) as exc:
            error_text = str(exc)
        if error_text is None:
            status = "delivered"
            next_attempt_at = None
        elif attempts >= MAX_DELIVERY_ATTEMPTS:
            status = "failed"
            next_attempt_at = None
        else:
            status = "pending"
            next_attempt_at = (
                attempt_started_at + timedelta(seconds=_BASE_BACKOFF_SECONDS**attempts)
            ).isoformat()
        self._store.update_delivery(
            delivery.model_copy(
                update={
                    "status": status,
                    "attempts": attempts,
                    "next_attempt_at": next_attempt_at,
                    "last_error": error_text,
                    "updated_at": attempt_started_at.isoformat(),
                }
            )
        )


__all__ = ["MAX_DELIVERY_ATTEMPTS", "WebhookDispatcher", "sign_webhook_body"]
