"""受信协调端的配置、认证、传输和故障边界。"""

import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Thread

import pytest
from pydantic import ValidationError

from backend.core.shared.interfaces.coordinated_merge_authority import CoordinationAuthorityError
from backend.infrastructure.config.agent_runner_repository_settings import (
    _reject_machine_only_settings,
)
from backend.infrastructure.config.coordinated_merge_settings import (
    CoordinatedMergeAuthoritySettings,
)
from backend.infrastructure.coordinated_merge_authority import HttpCoordinatedMergeAuthority


@pytest.mark.parametrize(
    "url",
    [
        "http://example.org",
        "http://localhost",
        "https://user:pass@example.org",
        "https://example.org/path",
        "https://example.org/?token=x",
        "https://example.org\n",
    ],
)
def test_untrusted_or_ambiguous_authority_url_is_rejected(url: str) -> None:
    with pytest.raises(ValidationError):
        CoordinatedMergeAuthoritySettings(
            url=url, authority_id="trusted", token_env="TEST_COORD_TOKEN"
        )


def test_repository_config_cannot_install_authority() -> None:
    with pytest.raises(ValueError, match="machine-only"):
        _reject_machine_only_settings(
            {"agent_runner": {"coordinated_merge_authority": {"url": "https://example.org"}}},
            Path(".kedacode.toml"),
        )


def test_http_transport_checks_identity_redacts_errors_and_refuses_redirect(monkeypatch) -> None:
    observed = []
    response = {"body": b'{"version":1,"authority_id":"trusted","state":"ok"}', "status": 200}

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            observed.append((self.path, self.headers.get("Authorization")))
            self.rfile.read(int(self.headers["Content-Length"]))
            self.send_response(response["status"])
            if response["status"] == 307:
                self.send_header("Location", "/redirected")
            self.end_headers()
            self.wfile.write(response["body"])

        def log_message(self, *args):
            return

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    worker = Thread(target=server.serve_forever, daemon=True)
    worker.start()
    try:
        monkeypatch.setenv("TEST_COORD_TOKEN", "fixture-private-token")
        settings = CoordinatedMergeAuthoritySettings(
            url=f"http://127.0.0.1:{server.server_port}",
            authority_id="trusted",
            token_env="TEST_COORD_TOKEN",
        )
        client = HttpCoordinatedMergeAuthority(settings)
        assert client.request("status", {"plan_id": "sample"})["state"] == "ok"
        assert observed == [("/v1/coordinate/status", "Bearer fixture-private-token")]
        response["body"] = json.dumps({"version": 1, "authority_id": "other"}).encode()
        with pytest.raises(CoordinationAuthorityError, match="identity"):
            client.request("status", {})
        response["body"] = b'{"version":1,"authority_id":"trusted","authority_id":"other"}'
        with pytest.raises(CoordinationAuthorityError, match="unknown"):
            client.request("status", {})
        response.update(status=307, body=b"fixture-private-token")
        with pytest.raises(CoordinationAuthorityError) as error:
            client.request("merge", {})
        assert "fixture-private-token" not in str(error.value)
        assert all(path != "/redirected" for path, _ in observed)
        with pytest.raises(CoordinationAuthorityError, match="Unknown"):
            client.request("arbitrary/path", {})
    finally:
        server.shutdown()
        server.server_close()
        worker.join(timeout=3)
