"""协调预览的已授权跨仓来源和只读查询边界。"""

from __future__ import annotations

import json
import time
from copy import deepcopy
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import pytest

from backend.core.shared.models.agent_runner import CommandResult, IssueSummary
from backend.core.shared.models.readiness import ProbeObservation
from backend.core.use_cases.agent_runner_dependencies import parse_dependency_marker
from backend.core.use_cases.coordinated_merge_sources import (
    observe_preview_delivery,
    verified_preview_delivery,
)
from backend.core.use_cases.upstream_delivery import verified_delivery_graph
from backend.infrastructure.coordinated_merge_read_runner import CoordinatedMergeReadRunner
from backend.infrastructure.github_delivery import _BRANCH_TIP_QUERY, _QUERY, _TAG_OBJECT_QUERY
from backend.infrastructure.github_client import GitHubCliClient
from tests.conftest import FakeProcessRunner
from tests.test_upstream_delivery import _COMBINED, _PUBLIC, _SHA, _deployment, _Source


def _source_case() -> tuple[object, IssueSummary, _Source, list[tuple[str, int]]]:
    upstream = _Source()
    issue = IssueSummary(
        number=7,
        title="consumer",
        url="https://github.com/org/consumer/issues/7",
        body=f"<!-- kc:depends-on {_PUBLIC} condition=accepted -->",
        labels=(),
    )
    calls: list[tuple[str, int]] = []

    def snapshot(node_id: str, number: int) -> dict:
        calls.append((node_id, number))
        return upstream.delivery_snapshot(node_id, number)

    client = SimpleNamespace(
        delivery_sources=upstream.delivery_sources,
        delivery_snapshot=snapshot,
        get_issue=lambda _: issue,
    )
    return client, issue, upstream, calls


def _verified(client: object, issue: IssueSummary) -> bool:
    declaration = parse_dependency_marker(issue.body)
    assert declaration is not None
    return verified_preview_delivery(declaration, client, issue)


@pytest.mark.parametrize("fault", ["reopened", "wrong_base", "revoked_review", "wrong_node"])
def test_authorized_source_rechecks_actual_delivery_conditions(fault: str) -> None:
    """实际交付图须满足目标分支、合入、验收和来源节点；负控后恢复可读。"""
    client, issue, upstream, calls = _source_case()
    if fault == "reopened":
        upstream.issue["closed"] = False
    elif fault == "wrong_base":
        upstream.pr["baseRefName"] = "other"
    elif fault == "revoked_review":
        upstream.comment["body"] = "/kc-revoke " + "1" * 40
    else:
        upstream.node["id"] = "WRONG"
    assert not _verified(client, issue)
    replacement = _Source()
    upstream.source = replacement.source
    upstream.node = replacement.node
    upstream.issue = replacement.issue
    upstream.pr = replacement.pr
    upstream.comment = replacement.comment
    assert _verified(client, issue)
    assert calls and all(call == ("A", 17) for call in calls)


def test_changed_authorization_or_dependency_declaration_fails_closed() -> None:
    """读取后来源授权或消费任务依赖发生变化时不能沿用结果。"""
    client, issue, upstream, _ = _source_case()
    assert _verified(client, issue)
    client.get_issue = lambda _: replace(issue, body="dependency removed")
    assert not _verified(client, issue)
    client.get_issue = lambda _: issue
    reads = 0

    def changing_sources() -> list[dict]:
        nonlocal reads
        reads += 1
        return [upstream.source] if reads < 4 else []

    client.delivery_sources = changing_sources
    assert not _verified(client, issue)


def test_restricted_identity_and_readiness_do_not_trigger_extra_reads() -> None:
    """受限身份泄漏以及需要额外探针的条件均不得发起来源查询。"""
    client, issue, upstream, calls = _source_case()
    alias = "a" * 32
    upstream.source["alias"] = alias
    upstream.source["issue"] = 17
    upstream.source["node_id"] = "private-node-947"
    upstream.node["id"] = "private-node-947"
    upstream.pr["baseRepository"]["id"] = "private-node-947"
    upstream.node["visibility"] = "PRIVATE"

    def private_snapshot(node_id: str, number: int) -> dict:
        calls.append((node_id, number))
        assert (node_id, number) == ("private-node-947", 17)
        return upstream.node

    client.delivery_snapshot = private_snapshot
    protected = replace(
        issue,
        title="org/source must not be disclosed",
        body=f"<!-- kc:depends-on restricted:{alias} condition=accepted -->",
    )
    assert not _verified(client, protected)
    assert calls == []
    safe_issue = replace(protected, title="consumer")
    client.get_issue = lambda _: safe_issue
    assert _verified(client, safe_issue)
    calls.clear()
    readiness = replace(
        safe_issue,
        body=f"<!-- kc:depends-on restricted:{alias} released(tag=v2.1.0) -->",
    )
    assert not _verified(client, readiness)
    assert calls == []


def test_transitive_readiness_only_calls_authorized_probe() -> None:
    """仅已登记的传递依赖探针可只读检查，撤销登记后不得调用。"""
    client, issue, upstream, _ = _source_case()
    upstream.issue["body"] = (
        "<!-- kc:depends-on https://github.com/org/another/issues/18 "
        "custom(name=health,expected=ready) -->"
    )
    parent_source = deepcopy(upstream.source)
    parent_source.update(
        repo_id="another",
        slug="org/another",
        node_id="B",
        checks={
            "health": {
                "field": "status",
                "address": "203.0.113.1",
                "url": "https://example.invalid/health",
            }
        },
    )
    parent_node = deepcopy(upstream.node)
    parent_node.update(id="B", nameWithOwner="org/another")
    parent_node["issue"]["number"] = 18
    parent_node["issue"]["body"] = ""
    parent_node["issue"]["closedByPullRequestsReferences"]["nodes"][0]["baseRepository"]["id"] = "B"
    client.delivery_sources = lambda: [upstream.source, parent_source]
    snapshots = []

    def snapshot(node_id: str, number: int) -> dict:
        snapshots.append((node_id, number))
        return upstream.node if node_id == "A" else parent_node

    client.delivery_snapshot = snapshot
    probe_calls = []

    def read_probe(request):
        probe_calls.append(request)
        return ProbeObservation(time.time(), time.time() + 30, "ready")

    client.read_delivery_probe = read_probe
    declaration = parse_dependency_marker(issue.body)
    assert declaration is not None
    assert verified_delivery_graph(declaration.references, client)
    assert len(probe_calls) == 1
    probe_calls.clear()
    snapshots.clear()
    assert _verified(client, issue)
    assert snapshots == [("A", 17), ("B", 18), ("A", 17), ("B", 18)]
    assert len(probe_calls) == 1
    probe_calls.clear()
    parent_source["checks"] = {}
    assert not _verified(client, issue)
    assert probe_calls == []


def test_preview_distinguishes_readiness_and_binds_its_observations() -> None:
    """发布、部署及自定义检查均满足时可预览，失效与未知分别阻塞。"""
    client, responses, calls = _deployment()
    issue = IssueSummary(
        number=7,
        title="consumer",
        url="https://github.com/org/consumer/issues/7",
        body=f"<!-- kc:depends-on {_PUBLIC}{_COMBINED} -->",
        labels=(),
    )
    client.get_issue = lambda _: issue
    client.read_delivery_tag_pin = lambda _node, _tag: _SHA
    declaration = parse_dependency_marker(issue.body)
    assert declaration is not None
    first = observe_preview_delivery(declaration, client, issue)
    assert first.state == "verified" and first.fingerprint
    assert calls == ["instances", "schema"]

    responses["schema"] = 3
    assert observe_preview_delivery(declaration, client, issue).state == "unmet"
    responses["schema"] = 2
    assert observe_preview_delivery(declaration, client, issue).fingerprint == first.fingerprint
    client.read_delivery_tag_pin = lambda _node, _tag: None
    assert observe_preview_delivery(declaration, client, issue).state == "unknown"

    client.read_delivery_tag_pin = lambda _node, _tag: _SHA
    client.read_delivery_probe = lambda _request: ProbeObservation(
        time.time(), time.time() + 1, reason="temporarily unavailable"
    )
    assert observe_preview_delivery(declaration, client, issue).state == "unknown"
    client, responses, calls = _deployment()
    client.get_issue = lambda _: issue
    client.read_delivery_tag_pin = lambda _node, _tag: _SHA
    client.node["issue"]["updatedAt"] = "2026-02-01T00:00:00Z"
    changed = observe_preview_delivery(declaration, client, issue)
    assert changed.state == "verified" and changed.fingerprint != first.fingerprint


def test_missing_readiness_fields_remain_unknown() -> None:
    """缺少可判断的数据时显示未知，已知条件不符才显示未满足。"""
    client, responses, _ = _deployment()
    issue = IssueSummary(
        number=7,
        title="consumer",
        url="https://github.com/org/consumer/issues/7",
        body=f"<!-- kc:depends-on {_PUBLIC}{_COMBINED} -->",
        labels=(),
    )
    client.get_issue = lambda _: issue
    client.read_delivery_tag_pin = lambda _node, _tag: _SHA
    declaration = parse_dependency_marker(issue.body)
    assert declaration is not None

    replicas = responses["instances"]
    responses["instances"] = []
    assert observe_preview_delivery(declaration, client, issue).state == "unknown"
    responses["instances"] = replicas
    replicas[0].pop("repository_id")
    assert observe_preview_delivery(declaration, client, issue).state == "unknown"
    replicas[0]["repository_id"] = "A"
    responses["schema"] = None
    assert observe_preview_delivery(declaration, client, issue).state == "unknown"
    responses["schema"] = 3
    assert observe_preview_delivery(declaration, client, issue).state == "unmet"


def test_readonly_tag_check_never_creates_a_pin(tmp_path: Path, monkeypatch) -> None:
    """预览只读取已有标签固定记录，不改变首次固定的时机。"""
    from backend.infrastructure import github_delivery

    monkeypatch.setattr(
        github_delivery, "resolve_registry_config_toml_path", lambda: tmp_path / "config.toml"
    )
    reader = github_delivery.GitHubDeliveryReader()
    assert reader.read_delivery_tag_pin("A", "v2.1.0") is None
    assert not (tmp_path / "delivery-pins").exists()
    assert reader.pin_delivery_tag("A", "v2.1.0", _SHA)
    assert reader.read_delivery_tag_pin("A", "v2.1.0") == _SHA
    assert not reader.pin_delivery_tag("A", "v2.1.0", "2" * 40)
    assert reader.read_delivery_tag_pin("A", "v2.1.0") == _SHA


def _query_payload() -> dict[str, object]:
    return {
        "query": _QUERY,
        "variables": {
            "id": "R_kg123",
            "number": 17,
            "tag": "",
            "ref": "refs/tags/",
            "published": False,
            "tagged": False,
        },
    }


def test_only_fixed_graphql_delivery_query_is_allowed(tmp_path: Path) -> None:
    """负控拒绝变异查询、发布字段、重复键及主机旁路，固定只读查询可通过。"""
    process_runner = FakeProcessRunner()
    runner = CoordinatedMergeReadRunner(process_runner)
    command = ["gh", "api", "graphql", "--hostname", "github.com", "--input", "-"]
    payload = _query_payload()
    for invalid in (
        {**payload, "query": "mutation { deleteRepository(input:{}) { clientMutationId } }"},
        {**payload, "variables": {**payload["variables"], "published": True}},
        {**payload, "variables": {**payload["variables"], "number": True}},
        {**payload, "variables": {**payload["variables"], "tag": "v1"}},
    ):
        with pytest.raises(ValueError):
            runner.run(command, cwd=tmp_path, input_text=json.dumps(invalid))
    duplicate = '{"query":"mutation", "query":' + json.dumps(_QUERY) + ',"variables":{}}'
    with pytest.raises(ValueError):
        runner.run(command, cwd=tmp_path, input_text=duplicate)
    with pytest.raises(ValueError):
        runner.run(
            command + ["--hostname", "other.invalid"], cwd=tmp_path, input_text=json.dumps(payload)
        )
    assert process_runner.calls == []
    runner.run(command, cwd=tmp_path, input_text=json.dumps(payload))
    assert process_runner.calls == [command]
    tagged = {
        **payload,
        "variables": {
            **payload["variables"],
            "tag": "v1.2.3",
            "ref": "refs/tags/v1.2.3",
            "tagged": True,
            "published": True,
        },
    }
    runner.run(command, cwd=tmp_path, input_text=json.dumps(tagged))
    assert process_runner.calls == [command, command]


def test_readonly_runner_allows_only_fixed_object_and_branch_queries(tmp_path: Path) -> None:
    """允许固定的续读与分支查询，拒绝修改查询、对象和分支参数。"""
    process_runner = FakeProcessRunner()
    runner = CoordinatedMergeReadRunner(process_runner)
    command = ["gh", "api", "graphql", "--hostname", "github.com", "--input", "-"]
    object_payload = {"query": _TAG_OBJECT_QUERY, "variables": {"id": "NODE_A", "oid": _SHA}}
    branch_payload = {
        "query": _BRANCH_TIP_QUERY,
        "variables": {"id": "NODE_A", "ref": "refs/heads/release/main"},
    }
    for payload in (object_payload, branch_payload):
        runner.run(command, cwd=tmp_path, input_text=json.dumps(payload))
    for branch in ("_release", "发布/候选"):
        unicode_branch = {
            **branch_payload,
            "variables": {"id": "NODE_A", "ref": f"refs/heads/{branch}"},
        }
        runner.run(command, cwd=tmp_path, input_text=json.dumps(unicode_branch))
    for invalid in (
        {**object_payload, "query": _TAG_OBJECT_QUERY + " mutation { x }"},
        {**object_payload, "variables": {"id": "NODE_A", "oid": "../bad"}},
        {**branch_payload, "variables": {"id": "NODE_A", "ref": "refs/heads/a/../b"}},
        {**branch_payload, "variables": {"id": "NODE_A", "ref": "refs/tags/v1"}},
    ):
        with pytest.raises(ValueError):
            runner.run(command, cwd=tmp_path, input_text=json.dumps(invalid))
    assert process_runner.calls == [command] * 4


def test_delivery_branch_tip_checks_identity_and_commit_type(tmp_path: Path) -> None:
    """分支对象缺失、仓库身份错误或目标不是提交时均失败关闭。"""
    from backend.infrastructure.github_delivery import GitHubDeliveryReader

    class Reader(GitHubDeliveryReader):
        response = {"id": "NODE_A", "ref": {"target": {"__typename": "Commit", "oid": _SHA}}}

        def _delivery_query(self, query, variables):
            assert query == _BRANCH_TIP_QUERY
            assert variables == {"id": "NODE_A", "ref": "refs/heads/main"}
            return self.response

    reader = Reader()
    assert reader.delivery_branch_tip("NODE_A", "main") == _SHA
    reader.response = {"id": "OTHER", "ref": {"target": {"__typename": "Commit", "oid": _SHA}}}
    assert reader.delivery_branch_tip("NODE_A", "main") is None
    reader.response = {"id": "NODE_A", "ref": {"target": {"__typename": "Tag", "oid": _SHA}}}
    assert reader.delivery_branch_tip("NODE_A", "main") is None


def test_deep_tag_continues_through_readonly_runner(tmp_path: Path) -> None:
    """四层之后按已取得的对象 ID 续读，不能改用任意查询。"""
    from backend.infrastructure.github_delivery import GitHubDeliveryReader

    process_runner = FakeProcessRunner()
    runner = CoordinatedMergeReadRunner(process_runner)
    command = ["gh", "api", "graphql", "--hostname", "github.com", "--input", "-"]
    chain = {"__typename": "Tag", "oid": "4" * 40}
    for digit in "321":
        chain = {"__typename": "Tag", "oid": digit * 40, "target": chain}

    class Reader(GitHubDeliveryReader):
        def _delivery_query(self, query, variables):
            runner.run(
                command,
                cwd=tmp_path,
                input_text=json.dumps({"query": query, "variables": variables}),
            )
            if query == _QUERY:
                return {"id": "NODE_A", "versionRef": {"target": chain}}
            assert query == _TAG_OBJECT_QUERY
            assert variables == {"id": "NODE_A", "oid": "4" * 40}
            return {
                "id": "NODE_A",
                "object": {"oid": "4" * 40, "target": {"__typename": "Commit", "oid": _SHA}},
            }

    result = Reader().delivery_snapshot("NODE_A", 17, "v1", tag_only=True)
    target = result["versionRef"]["target"]
    for _ in range(4):
        target = target["target"]
    assert target == {"__typename": "Commit", "oid": _SHA}
    assert process_runner.calls == [command, command]


def test_fixed_query_error_does_not_log_remote_private_text(tmp_path: Path, caplog) -> None:
    """固定查询的远端错误也只能输出安全分类，不输出受限身份或正文。"""
    private_text = "SYNTHETIC_private_REDACTION_947"

    class FailingRunner:
        def run(self, command, **kwargs):
            return CommandResult(
                tuple(command), 1, private_text, f"HTTP 500 Internal Server Error {private_text}"
            )

    client = GitHubCliClient(tmp_path, CoordinatedMergeReadRunner(FailingRunner()))
    caplog.set_level("DEBUG")
    with pytest.raises(Exception) as failure:
        client.delivery_snapshot("private-node-abc", 17)
    assert private_text not in str(failure.value)
    assert private_text not in caplog.text


def test_changed_builtin_query_requires_new_review(tmp_path: Path, monkeypatch) -> None:
    """上游查询改变后，即使调用方同步传入新文本也不能自动扩大权限。"""
    import backend.infrastructure.coordinated_merge_read_runner as read_runner_module

    altered = _QUERY + "\nmutation { deleteRepository(input:{}) { clientMutationId } }"
    monkeypatch.setattr(read_runner_module, "_DELIVERY_QUERY", altered)
    payload = {**_query_payload(), "query": altered}
    process_runner = FakeProcessRunner()
    runner = CoordinatedMergeReadRunner(process_runner)
    with pytest.raises(ValueError):
        runner.run(
            ["gh", "api", "graphql", "--hostname", "github.com", "--input", "-"],
            cwd=tmp_path,
            input_text=json.dumps(payload),
        )
    assert process_runner.calls == []
