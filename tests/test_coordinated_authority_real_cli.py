"""真实 kc 经产品 HTTP 协调服务读取隔离 bare Git；只替换 GitHub 网络。"""

from __future__ import annotations

import json
import os
import threading
from copy import deepcopy
from pathlib import Path

import pytest

from backend.api.coordinated_authority_http import CoordinatedAuthorityHTTPServer
from backend.core.shared.models.agent_runner import AppConfig
from backend.core.shared.models.coordinated_authority import CoordinatedAuthorityServerSettings
from backend.core.use_cases.coordinated_authority_factory import create_coordinated_authority_server
from backend.infrastructure import coordinated_authority_runtime
from backend.infrastructure.github_coordinated_writer import GitHubResponse
from tests.support.coordinated_merge_scenario import CoordinatedScenario
from tests.test_coordinated_authority_sources import HostedFixture


class HostedAPI(HostedFixture):
    """仅在 GitHub 网络边界模拟身份、审核和权限响应。"""

    def __init__(self, base: str, head: str) -> None:
        super().__init__(base, head, AppConfig())
        self.repo["node_id"] = "example/alpha"
        self.pull["base"]["repo"]["node_id"] = "example/alpha"
        self.requests = []

    def send(self, method, path, body=None):
        self.requests.append((method, path))
        if method == "POST" and path == "/graphql":
            return GitHubResponse(
                200,
                {
                    "data": {
                        "repository": {
                            "id": "example/alpha",
                            "nameWithOwner": "example/alpha",
                            "pullRequest": deepcopy(self.review),
                        }
                    }
                },
            )
        return super().send(method, path, body)


@pytest.mark.skipif(os.name == "nt", reason="Windows private registry ACL is not implemented")
def test_product_cli_http_registry_git_rechecks_sources_and_refuses_unproven_control(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """产品入口通过来源正例，撤权后阻塞，缺少排他证明始终零写入。"""
    scenario = CoordinatedScenario(tmp_path)
    scenario.close()
    config_path = tmp_path / "config.toml"
    config = config_path.read_text(encoding="utf-8")
    for name in ("alpha", "beta", "gamma"):
        config = config.replace(
            f"[agent_runner.repositories.{name}]\n",
            f'[agent_runner.repositories.{name}]\ngithub_repo = "example/{name}"\n',
        )
    config += "\n[agent_runner.safety]\nauto_merge = false\n"
    config_path.write_text(config, encoding="utf-8")
    config_path.chmod(0o600)
    base = scenario.git(tmp_path / "alpha.git", "rev-parse", "refs/heads/main")
    head = scenario.git(tmp_path / "alpha.git", "rev-parse", "refs/heads/topic")
    hosted = HostedAPI(base, head)
    monkeypatch.setenv("KEDACODE_CONFIG", str(config_path))
    monkeypatch.setenv("FIXTURE_CLIENT", "c" * 40)
    monkeypatch.setenv("FIXTURE_GITHUB", "g" * 40)
    monkeypatch.setattr(
        coordinated_authority_runtime, "GitHubCoordinatedTransport", lambda _token: hosted
    )
    settings = CoordinatedAuthorityServerSettings(
        database_path=tmp_path / "product-authority.db",
        listen_port=0,
        authority_id="fixture-authority",
        policy_version="fixture-v1",
        writer_app_id=77,
        writer_actor_id=117,
        principal="operator",
        repository_nodes=frozenset({"example/alpha"}),
        can_approve=True,
        can_execute=True,
        client_token_env="FIXTURE_CLIENT",
        github_token_env="FIXTURE_GITHUB",
    )
    authority, token = create_coordinated_authority_server(settings)
    server = CoordinatedAuthorityHTTPServer(
        ("127.0.0.1", 0), authority, settings.authority_id, token
    )
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        config = config_path.read_text(encoding="utf-8")
        config = config.replace(
            f"http://127.0.0.1:{scenario.server.server_port}",
            f"http://127.0.0.1:{server.server_port}",
        )
        config_path.write_text(config, encoding="utf-8")
        scenario.environment["FIXTURE_COORD_TOKEN"] = "c" * 40
        scenario.plan.write_text(
            json.dumps(
                {
                    "members": [{"repo_id": "alpha", "issue": 1, "pr": 2, "base": "main"}],
                    "compatibility": "fixture",
                }
            ),
            encoding="utf-8",
        )
        before = scenario.refs()
        completed = scenario.invoke("plan", "--file", str(scenario.plan), "--save")
        assert completed.returncode == 0, (completed.stdout, completed.stderr)
        preview = json.loads(completed.stdout)
        preflight = preview["authority_preflight"]
        assert preflight["compatibility"] == "verified"
        assert preflight["members"][0]["checks"]["local_verification"] == "verified"
        assert preflight["members"][0]["checks"]["effective_permission"] == "unknown"
        assert preflight["writer_control"]["exclusive_writer"] == "unknown"
        assert preview["approval_ready"] is False
        approval = scenario.invoke(
            "approve", "--id", preview["draft_id"], "--digest", preview["digest"]
        )
        assert approval.returncode != 0
        assert scenario.refs() == before
        print(
            "initial: source and single-member compatibility verified; permission and writer unknown"
        )
        print(f"approval: refused (exit {approval.returncode}); bare refs unchanged")

        hosted.issue["labels"] = [{"name": AppConfig().labels.review}]
        revoked = scenario.invoke("plan", "--file", str(scenario.plan))
        assert revoked.returncode == 0, (revoked.stdout, revoked.stderr)
        denied = json.loads(revoked.stdout)
        assert (
            denied["authority_preflight"]["members"][0]["checks"]["local_verification"] == "unmet"
        )
        assert scenario.refs() == before
        print("revoked server-side Issue label: local verification unmet; bare refs unchanged")
        hosted.issue["labels"].append({"name": AppConfig().labels.auto_merge})
        hosted.review["statusCheckRollup"]["commit"]["oid"] = "f" * 40
        stale = scenario.invoke("plan", "--file", str(scenario.plan))
        assert stale.returncode == 0, (stale.stdout, stale.stderr)
        stale_preview = json.loads(stale.stdout)
        assert (
            stale_preview["authority_preflight"]["members"][0]["checks"]["review_and_protection"]
            == "unmet"
        )
        assert scenario.refs() == before
        print("stale CI head: review and protection unmet; bare refs unchanged")
        print(f"bare refs (fresh Git processes): {json.dumps(scenario.refs(), sort_keys=True)}")
        assert all(method in {"GET", "POST"} for method, _ in hosted.requests)
        assert all(path != "/repos/example/alpha/pulls/2/merge" for _, path in hosted.requests)
        print("GitHub merge requests: 0")
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)
    assert not thread.is_alive()
