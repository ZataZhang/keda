"""只读事实流的查询、游标与事件信封模型。"""

from __future__ import annotations

import base64
import json
from dataclasses import dataclass
from datetime import datetime, timezone


@dataclass(frozen=True)
class FactEventCursor:
    """记录已连续消费的三个事实源的行号。"""

    invocation_id: int = 0
    prd_id: int = 0
    audit_id: int = 0
    invocation_seen: tuple[int, ...] = ()
    prd_seen: tuple[int, ...] = ()
    audit_seen: tuple[int, ...] = ()

    def encode(self) -> str:
        """将游标编码为不透明 Base64URL 令牌。

        Returns:
            str: 无填充 Base64URL 编码的版本化游标。
        """
        cursor_payload = json.dumps(
            {
                "v": 2,
                "inv": self.invocation_id,
                "prd": self.prd_id,
                "audit": self.audit_id,
                "seen": [list(self.invocation_seen), list(self.prd_seen), list(self.audit_seen)],
            },
            separators=(",", ":"),
            sort_keys=True,
        ).encode("utf-8")
        return base64.urlsafe_b64encode(cursor_payload).decode("ascii").rstrip("=")

    @classmethod
    def decode(cls, token: str) -> FactEventCursor:
        """解析并校验不透明游标。

        Args:
            token (str): Base64URL 游标令牌。

        Returns:
            FactEventCursor: 解码后的各事实源高水位。

        Raises:
            ValueError: 游标编码、版本或字段非法。
        """
        try:
            padding = "=" * (-len(token) % 4)
            decoded_bytes = base64.b64decode(
                (token + padding).encode("ascii"), altchars=b"-_", validate=True
            )
            payload = json.loads(decoded_bytes)
            if payload.get("v") == 1 and set(payload) == {"v", "inv", "prd", "audit"}:
                seen = [[], [], []]
            elif payload.get("v") == 2 and set(payload) == {"v", "inv", "prd", "audit", "seen"}:
                seen = payload["seen"]
                if (
                    not isinstance(seen, list)
                    or len(seen) != 3
                    or any(
                        not isinstance(values, list)
                        or any(type(value) is not int or value < 1 for value in values)
                        for values in seen
                    )
                ):
                    raise ValueError("游标消费集合非法")
            else:
                raise ValueError("未知游标格式")
            watermark_values = (payload["inv"], payload["prd"], payload["audit"])
            if any(type(value) is not int or value < 0 for value in watermark_values):
                raise ValueError("游标高水位必须是非负整数")
            return cls(*watermark_values, *(tuple(values) for values in seen))
        except (ValueError, TypeError, KeyError, json.JSONDecodeError) as error:
            raise ValueError("无效的事件游标") from error


@dataclass(frozen=True)
class FactEventQuery:
    """事实流单页查询条件。"""

    repo_id: str | None = None
    issue_number: int | None = None
    run_id: str | None = None
    event_type: str | None = None
    since: str | None = None
    limit: int = 50


@dataclass(frozen=True)
class FactEvent:
    """统一呈现的本地持久化事实。"""

    cursor: str
    event_id: str
    event_type: str
    source: str
    occurred_at: str
    repo_id: str | None
    issue_number: int | None
    run_id: str | None
    payload: dict[str, object]

    def as_payload(self) -> dict[str, object]:
        """返回序列化的标准事件信封。

        Returns:
            dict[str, object]: JSON 可序列化的事件字段。
        """
        return {
            "schema_version": "1",
            "cursor": self.cursor,
            "event_id": self.event_id,
            "event_type": self.event_type,
            "source": self.source,
            "occurred_at": _utc_timestamp(self.occurred_at),
            "repo_id": self.repo_id,
            "issue_number": self.issue_number,
            "run_id": self.run_id,
            "payload": self.payload,
        }


def _utc_timestamp(timestamp: str) -> str:
    """把带偏移时间规范化为 UTC；无时区历史值按账本 UTC 语义处理。"""
    parsed_timestamp = datetime.fromisoformat(timestamp.replace("Z", "+00:00"))
    if parsed_timestamp.tzinfo is None:
        parsed_timestamp = parsed_timestamp.replace(tzinfo=timezone.utc)
    return parsed_timestamp.astimezone(timezone.utc).isoformat()
