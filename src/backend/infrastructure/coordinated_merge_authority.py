"""通过机器级受信任配置访问协调写入端。"""

from __future__ import annotations

import json
import os
import urllib.error
import urllib.request

from backend.core.shared.interfaces.coordinated_merge_authority import CoordinationAuthorityError
from backend.infrastructure.config.coordinated_merge_settings import (
    CoordinatedMergeAuthoritySettings,
)

_OPERATIONS = frozenset(
    {
        "assess",
        "approve",
        "status",
        "snapshot",
        "acquire",
        "intent",
        "merge",
        "reconcile",
        "cancel",
        "ordinary_acquire",
        "ordinary_release",
    }
)
_MAX_RESPONSE = 1024 * 1024


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """不将机器凭据转发给其他目标。"""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        """拒绝所有 HTTP 重定向。"""
        return None


def _unique_object(pairs: list[tuple[str, object]]) -> dict[str, object]:
    """拒绝重复 JSON 键，避免客户端与协调端解释不同。"""
    result: dict[str, object] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("Duplicate response key.")
        result[key] = value
    return result


class HttpCoordinatedMergeAuthority:
    """固定端点、超时和无重试的协调端 HTTP 适配器。"""

    def __init__(self, settings: CoordinatedMergeAuthoritySettings) -> None:
        """再次校验配置，并从环境读取凭据而不记录其值。"""
        settings = CoordinatedMergeAuthoritySettings.model_validate(settings.model_dump())
        if not settings.url:
            raise CoordinationAuthorityError("Coordination authority is not configured.")
        token = os.environ.get(settings.token_env, "")
        if not token or any(ord(char) < 33 or ord(char) > 126 for char in token):
            raise CoordinationAuthorityError("Coordination authority credential is unavailable.")
        self._url = settings.url.rstrip("/")
        self._authority_id = settings.authority_id
        self._token = token
        self._opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect())

    def request(self, operation: str, payload: dict[str, object]) -> dict[str, object]:
        """发送一次操作；错误响应和网络异常不包含原始正文。"""
        if operation not in _OPERATIONS:
            raise CoordinationAuthorityError("Unknown coordination operation.")
        try:
            encoded = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
            request = urllib.request.Request(
                f"{self._url}/v1/coordinate/{operation}",
                data=encoded,
                headers={
                    "Authorization": f"Bearer {self._token}",
                    "Content-Type": "application/json",
                    "Accept": "application/json",
                },
                method="POST",
            )
            with self._opener.open(request, timeout=20) as response:
                raw_response = response.read(_MAX_RESPONSE + 1)
            if len(raw_response) > _MAX_RESPONSE:
                raise ValueError("Response too large.")
            result = json.loads(raw_response.decode("utf-8"), object_pairs_hook=_unique_object)
        except urllib.error.HTTPError as exc:
            raise CoordinationAuthorityError(
                f"Coordination authority did not confirm the request (HTTP {exc.code}); "
                "check status before retry."
            ) from None
        except (OSError, TimeoutError, ValueError, UnicodeError) as exc:
            raise CoordinationAuthorityError(
                f"Coordination authority result is unknown ({type(exc).__name__}); reconcile before retry."
            ) from None
        if (
            not isinstance(result, dict)
            or result.get("version") != 1
            or result.get("authority_id") != self._authority_id
        ):
            raise CoordinationAuthorityError(
                "Coordination authority identity or protocol is invalid."
            )
        return result
