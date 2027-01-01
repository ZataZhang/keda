"""真实 kc 经产品 HTTP 协调服务读取隔离 bare Git；只替换 GitHub 网络。"""

from __future__ import annotations

import json
import os
import re
import threading
import time
from copy import deepcopy
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import pytest

from backend.api.coordinated_authority_http import CoordinatedAuthorityHTTPServer
from backend.core.shared.models.agent_runner import AppConfig
from backend.core.shared.models.coordinated_authority import CoordinatedAuthorityServerSettings
from backend.core.shared.models.readiness import ProbeObservation
from backend.core.use_cases.agent_runner_dependencies import parse_dependency_marker
from backend.core.use_cases.coordinated_authority_factory import create_coordinated_authority_server
from backend.core.use_cases.coordinated_merge_execution import _candidate
from backend.core.use_cases.coordinated_merge_sources import observe_preview_delivery
from backend.infrastructure import coordinated_authority_runtime, github_coordinated_host
from backend.infrastructure.config.coordinated_merge_settings import (
    CoordinatedMergeAuthoritySettings,
)
from backend.infrastructure.coordinated_merge_authority import HttpCoordinatedMergeAuthority
from backend.infrastructure.github_coordinated_dependencies import GitHubCoordinatedDependencyReader
from backend.infrastructure.github_delivery import _QUERY as DELIVERY_QUERY
from backend.infrastructure.github_coordinated_writer import (
    GitHubCoordinatedTransport,
    GitHubResponse,
)
from backend.infrastructure.process_runner import SubprocessRunner
from tests.support.coordinated_merge_scenario import CoordinatedScenario
from tests.test_coordinated_authority_sources import HostedFixture
from tests.test_upstream_delivery import _Source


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


class HostedDependencyAPI(HostedAPI):
    """模拟托管端的只读事实，独立于 CLI 侧的托管替身。"""

    def __init__(self, base: str, head: str) -> None:
        super().__init__(base, head)
        self.issue["title"] = "isolated"
        self.upstream_issue = {
            "number": 4,
            "title": "isolated",
            "html_url": "https://github.com/example/alpha/issues/4",
            "body": "",
            "state": "closed",
            "labels": [
                {"name": AppConfig().labels.review},
                {"name": AppConfig().labels.auto_merge},
            ],
        }
        self.upstream_merge = base
        self.upstream_target = "main"
        self.upstream_available = True
        self.delivery_node = None
        self.pull.update(state="open", merged=False, merge_commit_sha=None)

    def send(self, method, path, body=None):
        self.requests.append((method, path))
        if method == "POST" and path == "/graphql" and body.get("query") == DELIVERY_QUERY:
            assert body["variables"]["id"] == "NODE_B"
            return GitHubResponse(200, {"data": {"node": deepcopy(self.delivery_node)}})
        if method == "GET" and path == "/repos/example/alpha/issues/4":
            return GitHubResponse(200, deepcopy(self.upstream_issue))
        if method == "GET" and path.startswith("/repos/example/alpha/pulls?"):
            query = parse_qs(urlsplit(path).query)
            branch = query["head"][0].split(":", 1)[1]
            found = self.upstream_available and branch in ("issue-4", "kc/example/alpha/issue-4")
            matches = (
                [
                    {
                        "html_url": "https://github.com/example/alpha/pull/7",
                        "merged_at": "2026-12-31T00:00:00Z",
                        "head": {"ref": branch},
                    }
                ]
                if found
                else []
            )
            return GitHubResponse(200, matches)
        if method == "GET" and path == "/repos/example/alpha/pulls/7":
            return GitHubResponse(
                200,
                {
                    "number": 7,
                    "state": "closed",
                    "merged": True,
                    "merge_commit_sha": self.upstream_merge,
                    "head": {
                        "ref": "issue-4",
                        "sha": self.upstream_merge,
                        "repo": {"node_id": "example/alpha"},
                    },
                    "base": {
                        "ref": self.upstream_target,
                        "sha": self.upstream_merge,
                        "repo": {"node_id": "example/alpha"},
                    },
                },
            )
        return super().send(method, path, body)


class HostedNetwork:
    """只替换 HTTPS 网络，保留产品传输的请求构造、白名单和 JSON 解码。"""

    def __init__(self, hosted: HostedDependencyAPI) -> None:
        self.hosted = hosted

    def open(self, request, *, timeout):
        assert timeout == 20
        address = urlsplit(request.full_url)
        assert (address.scheme, address.netloc) == ("https", "api.github.com")
        assert request.get_header("Authorization") == "Bearer " + "g" * 40
        method = request.get_method()
        assert method in {"GET", "POST"}
        path = address.path + (f"?{address.query}" if address.query else "")
        body = json.loads(request.data) if request.data is not None else None
        response = self.hosted.send(method, path, body)
        assert response.status == 200

        class Response:
            status = response.status

            def __enter__(self):
                return self

            def __exit__(self, *_args):
                return None

            def read(self, limit):
                return json.dumps(response.body).encode("utf-8")[:limit]

        return Response()


@pytest.fixture
def product_source_scenario(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """真实 CLI 和产品 HTTP 服务共享隔离登记，托管网络各自替身。"""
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
    hosted = HostedDependencyAPI(base, head)
    hosted.commands = []
    original_run = SubprocessRunner.run

    def run_only_ancestry(runner, command, **kwargs):
        if list(command) == ["git", "rev-parse", "--show-toplevel"]:
            return original_run(runner, command, **kwargs)
        assert list(command[:5]) == [
            "git",
            "--no-lazy-fetch",
            "--no-replace-objects",
            "merge-base",
            "--is-ancestor",
        ]
        assert len(command) == 7 and all(re.fullmatch(r"[0-9a-f]{40}", sha) for sha in command[5:])
        hosted.commands.append(tuple(command))
        return original_run(runner, command, **kwargs)

    monkeypatch.setattr(SubprocessRunner, "run", run_only_ancestry)
    monkeypatch.setenv("KEDACODE_CONFIG", str(config_path))
    monkeypatch.setenv("FIXTURE_CLIENT", "c" * 40)
    monkeypatch.setenv("FIXTURE_GITHUB", "g" * 40)
    transport = GitHubCoordinatedTransport("g" * 40)
    transport._opener = HostedNetwork(hosted)
    monkeypatch.setattr(
        coordinated_authority_runtime, "GitHubCoordinatedTransport", lambda _: transport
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
        config = config_path.read_text(encoding="utf-8").replace(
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
        http = HttpCoordinatedMergeAuthority(
            CoordinatedMergeAuthoritySettings(
                url=f"http://127.0.0.1:{server.server_port}",
                authority_id="fixture-authority",
                token_env="FIXTURE_CLIENT",
            )
        )
        yield scenario, hosted, http
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)
        assert not thread.is_alive()


def _product_preview(scenario: CoordinatedScenario) -> dict:
    completed = scenario.invoke("plan", "--file", str(scenario.plan), "--save")
    assert completed.returncode == 0, (completed.stdout, completed.stderr)
    return json.loads(completed.stdout)


def _server_source(http: HttpCoordinatedMergeAuthority, preview: dict) -> dict:
    response = http.request(
        "assess", {"plan_id": "fixture-plan", "candidate": _candidate(preview), "indices": [0]}
    )
    return response["members"][0]["source_observation"]


@pytest.mark.skipif(os.name == "nt", reason="Windows private registry ACL is not implemented")
def test_product_http_rechecks_ordinary_dependency_and_rejects_stale_snapshot(
    product_source_scenario,
):
    """实际 CLI 与服务独立读取上游；撤销、变更和伪造摘要均不能复用。"""
    scenario, hosted, http = product_source_scenario
    marker = "<!-- kc:depends-on #4 -->"
    scenario.state["alpha"].update(issue_body=marker, dependency_state="closed")
    scenario.write_state()
    hosted.issue["body"] = marker
    before = scenario.refs()
    preview = _product_preview(scenario)
    assert (
        preview["authority_preflight"]["members"][0]["checks"]["local_verification"] == "verified"
    )
    assert _server_source(http, preview) == {"source_verified": True, "local_verification": True}
    hosted.upstream_issue["state"] = "open"
    assert _server_source(http, preview)["local_verification"] is not True
    hosted.upstream_issue["state"] = "closed"
    hosted.upstream_issue["body"] = "changed after preview"
    assert _server_source(http, preview)["source_verified"] is False
    hosted.upstream_issue["body"] = ""
    original_send = hosted.send
    reads = []

    def change_during_read(method, path, body=None):
        response = original_send(method, path, body)
        if path == "/repos/example/alpha/issues/4" and not reads:
            reads.append(path)
            hosted.upstream_issue["state"] = "open"
        return response

    hosted.send = change_during_read
    assert _server_source(http, preview)["local_verification"] is None
    assert reads
    hosted.send = original_send
    hosted.upstream_issue["state"] = "closed"
    hosted.issue["body"] = ""
    assert _server_source(http, preview)["source_verified"] is False
    hosted.issue["body"] = "<!-- kc:depends-on #1 -->"
    response = http.request(
        "assess", {"plan_id": "fixture-plan", "candidate": _candidate(preview), "indices": [0]}
    )
    assert response["members"][0]["evidence"]["local_verification"] is False
    hosted.issue["body"] = marker
    forged = deepcopy(_candidate(preview))
    forged["members"][0]["source_fingerprint"] = "f" * 64
    response = http.request(
        "assess", {"plan_id": "fixture-plan", "candidate": forged, "indices": [0]}
    )
    assert response["members"][0]["source_observation"]["source_verified"] is False
    assert (
        scenario.invoke(
            "approve", "--id", preview["draft_id"], "--digest", preview["digest"]
        ).returncode
        != 0
    )
    assert scenario.refs() == before
    assert not any(path.endswith("/merge") for _, path in hosted.requests)


@pytest.mark.skipif(os.name == "nt", reason="Windows private registry ACL is not implemented")
def test_product_http_rechecks_local_stack_ancestry_and_target(product_source_scenario):
    """同仓 Stack 从托管合入事实和隔离 Git 对象核对两端祖先。"""
    scenario, hosted, http = product_source_scenario
    bare = scenario.root / "alpha.git"
    old_base = scenario.git(bare, "rev-parse", "refs/heads/main")
    old_head = scenario.git(bare, "rev-parse", "refs/heads/topic")
    upstream = scenario._commit(bare, "upstream\n", old_base)
    head = scenario._commit(bare, "downstream\n", upstream)
    scenario.git(bare, "update-ref", "refs/heads/main", upstream, old_base)
    scenario.git(bare, "update-ref", "refs/heads/topic", head, old_head)
    marker = '<!-- kc:depends-on #4 mode="stack" -->'
    scenario.state["alpha"].update(
        issue_body=marker, local_stack=True, local_stack_merge=upstream, local_stack_target="main"
    )
    scenario.write_state()
    hosted.issue["body"] = marker
    hosted.upstream_issue["state"] = "open"
    hosted.upstream_merge = upstream
    hosted.pull["head"]["sha"] = head
    hosted.pull["base"]["sha"] = upstream
    hosted.review.update(headRefOid=head, baseRefOid=upstream)
    hosted.review["statusCheckRollup"]["commit"]["oid"] = head
    before = scenario.refs()
    preview = _product_preview(scenario)
    assert preview["members"][0]["local_stack_source"] == "verified"
    assert _server_source(http, preview) == {"source_verified": True, "local_verification": True}
    assert hosted.commands
    hosted.upstream_target = "other"
    assert _server_source(http, preview)["local_verification"] is not True
    hosted.upstream_target = "main"
    hosted.upstream_merge = "f" * 40
    assert _server_source(http, preview)["local_verification"] is not True
    hosted.upstream_merge = upstream
    hosted.upstream_available = False
    assert _server_source(http, preview)["local_verification"] is not True
    assert scenario.refs() == before
    assert not any(path.endswith("/merge") for _, path in hosted.requests)


@pytest.mark.skipif(os.name == "nt", reason="Windows private registry ACL is not implemented")
def test_product_http_rechecks_cross_repository_delivery_and_expiry(
    product_source_scenario, monkeypatch
):
    """服务独立读取来源图、验收和新鲜度，不采纳客户端快照。"""
    scenario, hosted, http = product_source_scenario
    marker = "<!-- kc:depends-on https://github.com/example/beta/issues/17 condition=accepted -->"
    scenario.state["alpha"]["issue_body"] = marker
    scenario.write_state()
    hosted.issue["body"] = marker
    policy = scenario.root / "delivery-sources.toml"
    policy.write_text(
        """[[sources]]
consumer = "alpha"
repo_id = "beta"
node_id = "NODE_B"
slug = "example/beta"
base = "main"
reviewers = ["human"]
[sources.checks.health]
field = "status"
address = "127.0.0.1"
url = "https://fixture.invalid/health"
allow_private = true
""",
        encoding="utf-8",
    )
    policy.chmod(0o600)
    upstream = _Source()
    upstream.node.update(id="NODE_B", nameWithOwner="example/beta")
    upstream.pr["baseRepository"]["id"] = "NODE_B"
    node_path = scenario.root / "delivery-nodes.json"
    node_path.write_text(json.dumps({"NODE_B": upstream.node}), encoding="utf-8")
    hosted.delivery_node = deepcopy(upstream.node)
    before = scenario.refs()
    preview = _product_preview(scenario)
    assert preview["members"][0]["cross_repository_source"] == "verified"
    assert _server_source(http, preview) == {"source_verified": True, "local_verification": True}
    hosted.delivery_node["issue"]["comments"]["nodes"][0]["body"] = "/kc-revoke " + "1" * 40
    assert _server_source(http, preview)["local_verification"] is not True
    hosted.delivery_node = deepcopy(upstream.node)
    hosted.delivery_node["issue"]["updatedAt"] = "2027-01-01T00:00:00Z"
    assert _server_source(http, preview)["source_verified"] is False
    hosted.delivery_node = deepcopy(upstream.node)
    hosted.issue["body"] = marker.replace(" -->", ' mode="stack" -->')
    assert _server_source(http, preview)["local_verification"] is None
    hosted.issue["body"] = marker
    policy.chmod(0o644)
    assert _server_source(http, preview)["local_verification"] is None
    policy.chmod(0o600)
    hosted.delivery_node["issue"]["body"] = (
        "<!-- kc:depends-on https://github.com/example/beta/issues/18 "
        "custom(name=health,expected=ready) -->"
    )
    calls = []

    def expired_probe(request):
        calls.append(request)
        return ProbeObservation(time.time() - 10, time.time() - 1, "ready")

    # 传递依赖复用同一个登记节点；替身仅提供受控快照和过期探针。
    original_send = hosted.send

    def send_with_parent(method, path, body=None):
        if (
            method == "POST"
            and path == "/graphql"
            and body.get("query") == DELIVERY_QUERY
            and body["variables"]["number"] == 18
        ):
            parent = deepcopy(upstream.node)
            parent["issue"]["number"] = 18
            return GitHubResponse(200, {"data": {"node": parent}})
        return original_send(method, path, body)

    hosted.send = send_with_parent
    monkeypatch.setattr(
        GitHubCoordinatedDependencyReader,
        "read_delivery_probe",
        staticmethod(lambda _request: ProbeObservation(time.time(), time.time() + 60, "ready")),
    )
    reader = GitHubCoordinatedDependencyReader(scenario.root / "alpha", "example/alpha", hosted)
    consumer = reader.get_issue(1)
    declaration = parse_dependency_marker(consumer.body)
    assert declaration is not None
    observed = observe_preview_delivery(declaration, reader, consumer)
    assert observed.state == "verified"
    candidate = _candidate(preview)
    candidate["members"][0]["source_fingerprint"] = observed.fingerprint
    payload = {"plan_id": "fixture-plan", "candidate": candidate, "indices": [0]}
    assert http.request("assess", payload)["members"][0]["evidence"]["local_verification"] is True
    with monkeypatch.context() as expired_clock:
        expired_clock.setattr(github_coordinated_host, "_now", lambda: time.time() + 120)
        assert (
            http.request("assess", payload)["members"][0]["evidence"]["local_verification"] is None
        )
    monkeypatch.setattr(
        GitHubCoordinatedDependencyReader, "read_delivery_probe", staticmethod(expired_probe)
    )
    assert _server_source(http, preview)["local_verification"] is not True
    assert calls
    policy.unlink()
    assert _server_source(http, preview)["local_verification"] is not True
    assert scenario.refs() == before
    assert not any(path.endswith("/merge") for _, path in hosted.requests)


@pytest.mark.skipif(os.name == "nt", reason="Windows private registry ACL is not implemented")
def test_product_cli_http_registry_git_rechecks_sources_and_refuses_unproven_control(
    product_source_scenario,
) -> None:
    """产品入口通过来源正例，撤权后阻塞，缺少排他证明始终零写入。"""
    scenario, hosted, _ = product_source_scenario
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
    print("initial: source and single-member compatibility verified; permission and writer unknown")
    print(f"approval: refused (exit {approval.returncode}); bare refs unchanged")

    hosted.issue["labels"] = [{"name": AppConfig().labels.review}]
    revoked = scenario.invoke("plan", "--file", str(scenario.plan))
    assert revoked.returncode == 0, (revoked.stdout, revoked.stderr)
    denied = json.loads(revoked.stdout)
    assert denied["authority_preflight"]["members"][0]["checks"]["local_verification"] == "unmet"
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
