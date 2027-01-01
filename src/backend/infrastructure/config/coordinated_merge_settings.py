"""仅允许机器级配置指定协调合并的受信任写入端。"""

from __future__ import annotations

import re
from urllib.parse import urlsplit

from pydantic import BaseModel, model_validator


class CoordinatedMergeAuthoritySettings(BaseModel):
    """受信任协调端及其凭据环境变量名；空配置不会启用写入。"""

    url: str = ""
    authority_id: str = ""
    token_env: str = ""

    @model_validator(mode="after")
    def _validate_authority(self) -> "CoordinatedMergeAuthoritySettings":
        """限制连接目标，拒绝凭据、查询和不完整配置。"""
        if not (self.url or self.authority_id or self.token_env):
            return self
        try:
            parsed = urlsplit(self.url)
            port = parsed.port
        except ValueError as exc:
            raise ValueError("Invalid coordination authority URL.") from exc
        secure = parsed.scheme == "https" and bool(parsed.hostname)
        loopback = parsed.scheme == "http" and parsed.hostname in {"127.0.0.1", "::1"}
        if (
            not (secure or loopback)
            or any(ord(char) < 33 or ord(char) == 127 for char in self.url)
            or parsed.username is not None
            or parsed.password is not None
            or parsed.path not in ("", "/")
            or parsed.query
            or parsed.fragment
            or (port is not None and not 1 <= port <= 65535)
            or re.fullmatch(r"[A-Za-z0-9_.-]{1,128}", self.authority_id) is None
            or re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]{0,127}", self.token_env) is None
        ):
            raise ValueError("Invalid coordination authority settings.")
        return self
