"""真实 kc 进程连接独立产品协调服务，未知资格必须拒绝。"""

from __future__ import annotations

import json
import multiprocessing
import os
from pathlib import Path

import pytest

from backend.api.coordinated_authority_http import CoordinatedAuthorityHTTPServer
from backend.core.shared.interfaces.coordinated_authority_host import CoordinatedPrincipal
from backend.core.shared.models.coordinated_authority import CoordinatedAuthorityServerSettings
from backend.core.use_cases.coordinated_authority_service import CoordinatedAuthorityService
from backend.infrastructure.github_coordinated_host import GitHubCoordinatedHost
from backend.infrastructure.github_coordinated_writer import GitHubResponse
from backend.infrastructure.persistence.coordinated_authority_ledger import (
    SqliteCoordinatedAuthorityLedger,
)
from tests.support.coordinated_merge_scenario import CoordinatedScenario
from tests.test_github_coordinated_protection import _Transport


class _HostedNetwork:
    """只替代 GitHub HTTP 响应；资格组合、HTTP 服务和账本均为产品实现。"""

    def __init__(self, root: Path | None = None) -> None:
        self._requests = None if root is None else root / "product-host-requests.jsonl"

    def send(self, method: str, path: str, body=None) -> GitHubResponse:
        if self._requests is not None:
            with self._requests.open("a", encoding="utf-8") as stream:
                stream.write(json.dumps({"method": method, "path": path}) + "\n")
        if method == "POST" and path == "/graphql":
            return GitHubResponse(503, {})
        parts = path.split("/")
        if method != "GET" or len(parts) < 4 or parts[1:3] != ["repos", "example"]:
            raise AssertionError("unexpected hosted operation")
        name = parts[3]
        if name not in {"alpha", "beta", "gamma"}:
            raise AssertionError("unexpected repository")
        if len(parts) == 4:
            return GitHubResponse(
                200,
                {
                    "full_name": f"example/{name}",
                    "node_id": f"example/{name}",
                    "allow_auto_merge": False,
                },
            )
        template = _Transport()
        if parts[4:] == ["branches", "main", "protection"]:
            return GitHubResponse(200, template.protection)
        if parts[4:] == ["rules", "branches", "main"]:
            return GitHubResponse(200, [])
        raise AssertionError("unexpected hosted read")


def _serve_product(root: str, port_queue) -> None:
    ledger = SqliteCoordinatedAuthorityLedger(Path(root) / "product-authority.sqlite")
    host = GitHubCoordinatedHost(_HostedNetwork(), 77, 117, "fixture-v1")
    principal = CoordinatedPrincipal(
        "operator", frozenset(f"example/{name}" for name in ("alpha", "beta", "gamma")), True, True
    )
    service = CoordinatedAuthorityService(ledger, host, principal)
    server = CoordinatedAuthorityHTTPServer(
        ("127.0.0.1", 0), service, "fixture-authority", "fixture-token-" + "a" * 32
    )
    port_queue.put(server.server_port)
    try:
        server.serve_forever()
    finally:
        server.server_close()


def _serve_registered_product(root: str, port_queue) -> None:
    """使用实际产品装配与私有注册表，仅在托管网络边界替换 HTTP。"""
    from backend.core.use_cases.coordinated_authority_factory import (
        create_coordinated_authority_server,
    )
    from backend.infrastructure import coordinated_authority_runtime

    for name in tuple(os.environ):
        if name.startswith(("KEDACODE_", "AGENT_RUNNER_", "GH_", "GITHUB_")):
            os.environ.pop(name, None)
    os.environ.update(
        KEDACODE_CONFIG=str(Path(root) / "config.toml"),
        HOME=str(Path(root) / "home"),
        AUTH_FIXTURE_CLIENT="fixture-client-" + "c" * 32,
        AUTH_FIXTURE_GITHUB="fixture-github-" + "g" * 32,
    )
    coordinated_authority_runtime.GitHubCoordinatedTransport = lambda _token: _HostedNetwork(
        Path(root)
    )
    settings = CoordinatedAuthorityServerSettings(
        database_path=Path(root) / "registered-authority.sqlite",
        listen_port=0,
        authority_id="fixture-authority",
        policy_version="fixture-v1",
        writer_app_id=77,
        writer_actor_id=117,
        principal="operator",
        repository_nodes=frozenset(f"example/{name}" for name in ("alpha", "beta", "gamma")),
        can_approve=True,
        can_execute=True,
        client_token_env="AUTH_FIXTURE_CLIENT",
        github_token_env="AUTH_FIXTURE_GITHUB",
    )
    service, token = create_coordinated_authority_server(settings)
    server = CoordinatedAuthorityHTTPServer(("127.0.0.1", 0), service, settings.authority_id, token)
    port_queue.put(server.server_port)
    try:
        server.serve_forever()
    finally:
        server.server_close()


def test_cli_refuses_unproven_product_authority_without_remote_writes(tmp_path: Path) -> None:
    """真实 CLI、独立产品服务和三仓 Git 对照，未知控制时不授权。"""
    scenario = CoordinatedScenario(tmp_path)
    old_port = scenario.server.server_port
    scenario.close()
    context = multiprocessing.get_context("spawn")
    port_queue = context.Queue()
    process = context.Process(target=_serve_product, args=(str(tmp_path), port_queue))
    process.start()
    try:
        port = port_queue.get(timeout=15)
        config = tmp_path / "config.toml"
        config.write_text(
            config.read_text(encoding="utf-8").replace(
                f"http://127.0.0.1:{old_port}", f"http://127.0.0.1:{port}"
            ),
            encoding="utf-8",
        )
        scenario.environment["FIXTURE_COORD_TOKEN"] = "fixture-token-" + "a" * 32
        before = scenario.refs()
        result = scenario.invoke("plan", "--file", str(scenario.plan), "--save")
        assert result.returncode == 0, result.stderr
        preview = json.loads(result.stdout)
        assert preview["authority_preflight"]["state"] == "unknown"
        assert preview["authority_preflight"]["writer_control"]["exclusive_writer"] == "unknown"
        assert preview["approval_ready"] is False
        denied = scenario.invoke(
            "approve", "--id", preview["draft_id"], "--digest", preview["digest"]
        )
        assert denied.returncode != 0
        assert scenario.refs() == before
        requests = (tmp_path / "gh-requests.jsonl").read_text(encoding="utf-8").splitlines()
        assert all('"merge"' not in line and '"POST"' not in line for line in requests)
    finally:
        if process.is_alive():
            process.terminate()
        process.join(timeout=10)
        port_queue.close()
    assert not process.is_alive()


def test_real_cli_and_product_factory_scan_private_registered_git(tmp_path: Path) -> None:
    """真实 CLI 通过产品服务从私有登记读取 Git 终扫，禁改提交不触碰目标。"""
    if os.name == "nt":
        pytest.skip("Windows registry ACL verification is not implemented")
    scenario = CoordinatedScenario(tmp_path)
    old_port = scenario.server.server_port
    scenario.close()
    config = tmp_path / "config.toml"
    registry = config.read_text(encoding="utf-8")
    for name in ("alpha", "beta", "gamma"):
        marker = f"[agent_runner.repositories.{name}]\n"
        registry = registry.replace(marker, marker + f'github_repo = "example/{name}"\n')
    config.write_text(registry, encoding="utf-8")
    config.chmod(0o600)
    context = multiprocessing.get_context("spawn")
    port_queue = context.Queue()
    process = context.Process(target=_serve_registered_product, args=(str(tmp_path), port_queue))
    process.start()
    try:
        port = port_queue.get(timeout=15)
        config.write_text(
            config.read_text(encoding="utf-8").replace(
                f"http://127.0.0.1:{old_port}", f"http://127.0.0.1:{port}"
            ),
            encoding="utf-8",
        )
        scenario.environment["FIXTURE_COORD_TOKEN"] = "fixture-client-" + "c" * 32
        before = scenario.refs()

        def hosted_writes_absent() -> bool:
            records = [
                json.loads(line)
                for line in (tmp_path / "product-host-requests.jsonl")
                .read_text(encoding="utf-8")
                .splitlines()
            ]
            return bool(records) and all(
                record["method"] == "GET"
                or (record["method"] == "POST" and record["path"] == "/graphql")
                for record in records
            )

        bare = tmp_path / "alpha.git"
        old_head = scenario.git(bare, "rev-parse", "refs/heads/topic")
        base = scenario.git(bare, "rev-parse", "refs/heads/main")
        blob = scenario.git(bare, "hash-object", "-w", "--stdin", input_text="fixture\n")
        tree = scenario.git(bare, "mktree", input_text=f"100644 blob {blob}\t.env\n")
        head = scenario.git(bare, "commit-tree", tree, "-p", base, "-m", "forbidden fixture")
        scenario.git(bare, "update-ref", "refs/heads/topic", head, old_head)
        blocked = scenario.invoke("plan", "--file", str(scenario.plan), "--save")
        assert blocked.returncode == 0, blocked.stderr
        assessment = json.loads(blocked.stdout)["authority_preflight"]
        assert assessment["members"][0]["checks"]["final_forbidden_scan"] == "unmet"
        assert scenario.refs() == before
        assert hosted_writes_absent()
        print("negative-control: forbidden alpha head rejected; target refs unchanged")

        scenario.git(bare, "update-ref", "refs/heads/topic", old_head, head)
        clean = scenario.invoke("plan", "--file", str(scenario.plan), "--save")
        assert clean.returncode == 0, clean.stderr
        observed = json.loads(clean.stdout)["authority_preflight"]
        assert [member["checks"]["final_forbidden_scan"] for member in observed["members"]] == [
            "verified",
            "verified",
            "verified",
        ]
        assert observed["writer_control"]["exclusive_writer"] == "unknown"
        assert scenario.refs() == before
        assert hosted_writes_absent()
        print("product service: three final scans verified; exclusivity unknown; no target writes")
    finally:
        if process.is_alive():
            process.terminate()
        process.join(timeout=10)
        port_queue.close()
    assert not process.is_alive()
