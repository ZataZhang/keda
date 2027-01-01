"""协调服务真实 HTTP 边界的认证和请求格式检查。"""

from __future__ import annotations

import http.client
import json
import threading
from pathlib import Path

import pytest

from backend.api.coordinated_authority_http import CoordinatedAuthorityHTTPServer
from backend.core.shared.interfaces.coordinated_merge_authority import CoordinationAuthorityError
from backend.core.use_cases.coordinated_merge_execution import _candidate
from backend.infrastructure.config.coordinated_merge_settings import (
    CoordinatedMergeAuthoritySettings,
)
from backend.infrastructure.coordinated_merge_authority import HttpCoordinatedMergeAuthority
from tests.test_coordinated_authority_service import _request


def test_http_client_uses_product_service_and_rejects_wrong_credential(
    tmp_path: Path, monkeypatch
) -> None:
    """实际 HTTP 客户端访问产品服务，错误凭据不能读写计划。"""
    request, _ = _request(tmp_path)
    token = "example-token-" + "a" * 32
    server = CoordinatedAuthorityHTTPServer(
        ("127.0.0.1", 0), request.authority, "authority-1", token
    )
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        monkeypatch.setenv("COORDINATOR_TEST_TOKEN", token)
        settings = CoordinatedMergeAuthoritySettings(
            url=f"http://127.0.0.1:{server.server_port}",
            authority_id="authority-1",
            token_env="COORDINATOR_TEST_TOKEN",
        )
        client = HttpCoordinatedMergeAuthority(settings)
        candidate = _candidate(request.draft.preview)
        result = client.request(
            "assess", {"plan_id": "plan-1", "candidate": candidate, "indices": [0, 1, 2]}
        )
        assert result["plan_digest"] == candidate["digest"]
        monkeypatch.setenv("COORDINATOR_TEST_TOKEN", "incorrect")
        with pytest.raises(CoordinationAuthorityError):
            HttpCoordinatedMergeAuthority(settings).request("status", {"plan_id": "plan-1"})
        connection = http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=2)
        connection.request(
            "POST",
            "/v1/coordinate/status",
            '{"plan_id":"one","plan_id":"two"}',
            {"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
        )
        response = connection.getresponse()
        assert response.status == 400
        assert json.loads(response.read())["error"] == "invalid request"
        connection.close()
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=3)
    assert not thread.is_alive()
