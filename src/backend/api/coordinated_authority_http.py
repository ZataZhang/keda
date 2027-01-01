"""协调服务的受限 HTTP 边界，默认没有监听入口。"""

from __future__ import annotations

import hmac
import ipaddress
import json
import socket
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from backend.core.shared.interfaces.coordinated_merge_authority import (
    CoordinationAuthorityError,
    ICoordinatedMergeAuthority,
    unique_coordination_json_object,
)
from backend.core.use_cases.coordinated_merge_assessment import COORDINATED_IDENTIFIER

_MAX_BODY = 1024 * 1024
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


class CoordinatedAuthorityHTTPServer(ThreadingHTTPServer):
    """显式创建时仅监听 IPv4 回环；跨主机使用须由可信 TLS 代理提供保护。"""

    daemon_threads = True

    def __init__(
        self,
        address: tuple[str, int],
        authority: ICoordinatedMergeAuthority,
        authority_id: str,
        token: str,
    ) -> None:
        """绑定预先装配的受信服务和单个认证范围。"""
        host, port = address
        try:
            loopback = ipaddress.IPv4Address(host).is_loopback
        except ipaddress.AddressValueError:
            loopback = False
        if (
            not loopback
            or type(port) is not int
            or not 0 <= port <= 65535
            or COORDINATED_IDENTIFIER.fullmatch(authority_id) is None
            or len(token) < 32
            or any(ord(char) < 33 or ord(char) > 126 for char in token)
        ):
            raise ValueError("Invalid authority listener or authentication configuration.")
        self.authority = authority
        self.authority_id = authority_id
        self.expected_auth = f"Bearer {token}".encode("ascii")
        super().__init__(address, _AuthorityHandler)

    def handle_error(self, request: object, client_address: object) -> None:
        """异常不打印请求、凭据、私有计划或堆栈。"""


class _AuthorityHandler(BaseHTTPRequestHandler):
    server: CoordinatedAuthorityHTTPServer

    def log_message(self, format: str, *args: object) -> None:
        """不把请求地址、计划身份或凭据写入默认访问日志。"""

    def _reply(self, code: int, result: dict[str, object]) -> None:
        body = json.dumps(result, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Connection", "close")
        self.end_headers()
        self.wfile.write(body)
        self.close_connection = True

    def do_POST(self) -> None:  # noqa: N802 - BaseHTTPRequestHandler 的固定入口。
        """认证、限制消息大小并将一次操作交给服务端编排。"""
        self.connection.settimeout(20)
        credentials = self.headers.get_all("Authorization", [])
        if len(credentials) != 1 or not hmac.compare_digest(
            credentials[0].encode("latin-1"), self.server.expected_auth
        ):
            self._reply(401, {"error": "unauthorized"})
            return
        prefix = "/v1/coordinate/"
        operation = self.path[len(prefix) :] if self.path.startswith(prefix) else ""
        lengths = self.headers.get_all("Content-Length", [])
        content_type = self.headers.get("Content-Type", "").split(";", 1)[0].strip().lower()
        if (
            operation not in _OPERATIONS
            or len(lengths) != 1
            or not lengths[0].isascii()
            or not lengths[0].isdecimal()
            or self.headers.get("Transfer-Encoding") is not None
            or content_type != "application/json"
        ):
            self._reply(400, {"error": "invalid request"})
            return
        length = int(lengths[0])
        if length < 2 or length > _MAX_BODY:
            self._reply(400, {"error": "invalid request"})
            return
        try:
            body = self.rfile.read(length)
            if len(body) != length:
                raise ValueError("Incomplete body.")
            payload = json.loads(
                body.decode("utf-8"), object_pairs_hook=unique_coordination_json_object
            )
            if not isinstance(payload, dict):
                raise ValueError("Request is not an object.")
        except (ValueError, UnicodeError, OSError, socket.timeout):
            self._reply(400, {"error": "invalid request"})
            return
        try:
            result = self.server.authority.request(operation, payload)
        except CoordinationAuthorityError:
            self._reply(409, {"error": "request could not be confirmed"})
            return
        except Exception:  # noqa: BLE001 - 不向远程返回服务端或托管端的私有异常。
            self._reply(500, {"error": "request could not be confirmed"})
            return
        self._reply(200, {**result, "version": 1, "authority_id": self.server.authority_id})
