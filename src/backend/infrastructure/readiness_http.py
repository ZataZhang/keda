"""对管理员登记的 HTTPS 主机和固定地址发起单次有界只读请求。"""

import hashlib
import http.client
import ipaddress
import json
import os
import re
import socket
import ssl
import threading
import time
from datetime import datetime
from email.utils import parsedate_to_datetime
from pathlib import Path
from urllib.parse import urlsplit

from backend.core.shared.models.readiness import ProbeObservation, ProbeRequest

_LIMIT = 65536
_LOCKS = tuple(threading.Lock() for _ in range(32))
_BACKOFF: dict[str, float] = {}


def _target(policy: dict):
    url = urlsplit(policy["url"])
    address = ipaddress.ip_address(policy["address"])
    if isinstance(address, ipaddress.IPv6Address) and address.ipv4_mapped:
        address = address.ipv4_mapped
    if (
        url.scheme != "https"
        or not url.hostname
        or url.username is not None
        or not re.fullmatch(r"[a-zA-Z0-9.-]+", url.hostname)
        or url.fragment
        or url.query
        or url.port == 0
        or ".." in url.hostname
        or address.is_unspecified
        or address.is_multicast
        or address.is_link_local
        or (not address.is_global and policy.get("allow_private") is not True)
        or "%" in str(address)
    ):
        raise ValueError("未批准的检查目标")
    return url, str(address)


def _retry_seconds(header: str, now: float) -> float:
    try:
        if header.isdecimal():
            return min(253402214400 - now, max(1, int(header)))
        return max(1, parsedate_to_datetime(header).timestamp() - now)
    except (ValueError, TypeError, OverflowError):
        return 60


def _fetch(policy: dict, token: str, now: float) -> ProbeObservation:
    url, address = _target(policy)
    timeout = policy.get("timeout", 5)
    ttl = policy.get("freshness", 60)
    if (
        type(timeout) not in (float, int)
        or type(ttl) not in (float, int)
        or not (0 < timeout <= 5 and 0 < ttl <= 3600)
    ):
        raise ValueError("无效的读取预算")
    ca = policy.get("ca_file")
    if ca and not Path(ca).is_absolute():
        raise ValueError("证书路径必须为绝对路径")
    context = ssl.create_default_context(cafile=ca)
    headers = {"Accept": "application/json", "Cache-Control": "no-cache"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    deadline = time.monotonic() + timeout
    with (
        socket.create_connection((address, url.port or 443), timeout=timeout) as raw,
        context.wrap_socket(
            raw, server_hostname=url.hostname, do_handshake_on_connect=False
        ) as tls,
    ):
        # 以固定 IP 连接，仍按登记域名做 SNI 和证书校验。慢速分片也受总时限约束。
        def abort() -> None:
            try:
                tls.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass

        timer = threading.Timer(max(0, deadline - time.monotonic()), abort)
        timer.start()
        connection = http.client.HTTPSConnection(
            url.hostname, url.port, context=context, timeout=timeout
        )
        try:
            tls.do_handshake()
            connection.sock = tls
            connection.request("GET", url.path or "/", headers=headers)
            with connection.getresponse() as response:
                if response.status in (429, 503):
                    retry = _retry_seconds(response.getheader("Retry-After", ""), time.time())
                    return ProbeObservation(now, time.time() + retry, reason="限流或服务暂不可用")
                if (
                    response.status != 200
                    or response.headers.get_content_type() != "application/json"
                ):
                    raise ValueError("响应不可用")
                body = response.read(_LIMIT + 1)
        finally:
            timer.cancel()
            connection.close()
    if len(body) > _LIMIT or time.monotonic() > deadline:
        raise ValueError("响应超过限制")
    payload = json.loads(body.decode("utf-8"))
    observed = datetime.fromisoformat(payload["observed_at"])
    if observed.tzinfo is None or not 0 <= time.time() - observed.timestamp() < ttl:
        raise ValueError("来源已过期")
    selected = payload
    for part in policy["field"].split("."):
        selected = selected[part]
    return ProbeObservation(now, min(now + ttl, observed.timestamp() + ttl), selected)


def read_probe(request: ProbeRequest) -> ProbeObservation:
    """每次重取凭据，只有同轮普通读取可复用成功；关键操作仍遵守退避。"""
    policy = request.policy
    now = time.time()
    try:
        token = os.environ[policy["token_env"]] if "token_env" in policy else ""
        if "token_env" in policy and not re.fullmatch(r"[!-~]+", token):
            raise ValueError("凭据不可用")
        key = hashlib.sha256(
            json.dumps([request.scope, policy, token], sort_keys=True).encode()
        ).hexdigest()
        with _LOCKS[int(key[:2], 16) % len(_LOCKS)]:
            now = time.time()
            if _BACKOFF.get(key, 0) > now:
                return ProbeObservation(now, _BACKOFF[key], reason="检查退避中")
            _BACKOFF.pop(key, None)
            cached = request.reuse.get(key) if request.reuse is not None else None
            if cached and cached.checked_at <= now < cached.next_at:
                return cached
            try:
                result = _fetch(policy, token, now)
            except (
                OSError,
                ValueError,
                KeyError,
                TypeError,
                RecursionError,
                http.client.HTTPException,
            ):
                result = ProbeObservation(now, time.time() + 5, reason="检查不可用或已过期")
            if result.reason:
                _BACKOFF[key] = result.next_at
            elif request.reuse is not None:
                request.reuse[key] = result
            return result
    except (ValueError, KeyError, TypeError):
        return ProbeObservation(now, now, reason="检查配置或授权不可用")
