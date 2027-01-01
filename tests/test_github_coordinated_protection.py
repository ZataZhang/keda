"""GitHub 分支保护只读观察的缺失与竞争写者负控。"""

from __future__ import annotations

from copy import deepcopy

import pytest

from backend.core.shared.interfaces.coordinated_authority_host import CoordinatedPrincipal
from backend.core.shared.interfaces.coordinated_merge_authority import CoordinationAuthorityError
from backend.infrastructure.github_coordinated_host import GitHubCoordinatedHost
from backend.infrastructure.github_coordinated_protection import GitHubProtectionInspector
from backend.infrastructure.github_coordinated_writer import (
    GitHubCoordinatedTransport,
    GitHubResponse,
)
from backend.infrastructure.github_coordinated_review import GitHubReviewInspector


class _Transport:
    def __init__(self) -> None:
        self.repo = {"full_name": "example/alpha", "node_id": "NODE_A", "allow_auto_merge": False}
        self.protection = {
            "enforce_admins": {"enabled": True},
            "restrictions": {"users": [], "teams": [], "apps": [{"id": 77}]},
            "required_pull_request_reviews": {
                "required_approving_review_count": 1,
                "dismiss_stale_reviews": True,
                "bypass_pull_request_allowances": {"users": [], "teams": [], "apps": []},
            },
            "required_status_checks": {"strict": True, "contexts": ["ci"]},
            "allow_force_pushes": {"enabled": False},
            "allow_deletions": {"enabled": False},
        }
        self.rules: list[object] = []
        self.calls: list[str] = []
        self.review = {
            "number": 2,
            "state": "OPEN",
            "isDraft": False,
            "merged": False,
            "reviewDecision": "APPROVED",
            "mergeable": "MERGEABLE",
            "mergeStateStatus": "CLEAN",
            "headRefOid": "a" * 40,
            "baseRefOid": "b" * 40,
            "baseRefName": "main",
            "autoMergeRequest": None,
            "statusCheckRollup": {"state": "SUCCESS", "commit": {"oid": "a" * 40}},
        }

    def send(self, method, path, body=None):
        if method == "POST" and path == "/graphql":
            return GitHubResponse(
                200,
                {
                    "data": {
                        "repository": {
                            "id": "NODE_A",
                            "nameWithOwner": "example/alpha",
                            "pullRequest": deepcopy(self.review),
                        }
                    }
                },
            )
        assert method == "GET" and body is None
        self.calls.append(path)
        if path == "/repos/example/alpha":
            return GitHubResponse(200, deepcopy(self.repo))
        if path == "/repos/example/alpha/branches/main/protection":
            return GitHubResponse(200, deepcopy(self.protection))
        if path == "/repos/example/alpha/rules/branches/main":
            return GitHubResponse(200, deepcopy(self.rules))
        raise AssertionError(path)


def _member():
    return {
        "repository": "example/alpha",
        "repository_node_id": "NODE_A",
        "pr": 2,
        "head": "a" * 40,
        "base_head": "b" * 40,
        "base": "main",
    }


def test_protection_observes_restrictions_but_does_not_claim_exclusive_control() -> None:
    """分支配置通过也不能推断旧令牌和在途写入已失效。"""
    host = _Transport()
    result = GitHubProtectionInspector(host, 77).inspect(_member())
    assert result["protection_state"] == "verified"
    assert result["credential_exclusivity"] == "unknown"
    assert result["in_flight_writes"] == "unknown"
    assert len(host.calls) == 6


def test_competing_app_missing_protection_and_rulesets_fail_closed() -> None:
    """新增竞争 App 明确不满足；缺少规则和生效范围时保持未知。"""
    host = _Transport()
    inspector = GitHubProtectionInspector(host, 77)
    host.protection["restrictions"]["apps"].append({"id": 88})
    assert inspector.inspect(_member())["protection_state"] == "unmet"
    host.protection["restrictions"]["apps"].pop()
    del host.protection["enforce_admins"]
    assert inspector.inspect(_member())["protection_state"] == "unknown"
    host.protection["enforce_admins"] = {"enabled": True}
    host.rules = [{"type": "update"}]
    assert inspector.inspect(_member())["protection_state"] == "unknown"


def test_real_host_cannot_turn_branch_protection_into_complete_authorization() -> None:
    """产品适配器显示实际保护观察，未实现的独占与来源检查保持未知。"""
    transport = _Transport()
    host = GitHubCoordinatedHost(transport, 77, 117, "policy-v1")
    candidate = {"digest": "d" * 64, "members": [_member()]}
    principal = CoordinatedPrincipal("operator", frozenset({"NODE_A"}), True, True)
    assessment = host.assess(candidate, [0], principal)
    assert assessment["members"][0]["protection_observation"]["protection_state"] == "verified"
    assert assessment["writer_control"]["native_auto_merge_disabled"] is True
    assert assessment["writer_control"]["exclusive_writer"] is None
    assert assessment["members"][0]["evidence"]["review_and_protection"] is True
    assert assessment["members"][0]["evidence"]["final_forbidden_scan"] is None
    assert host.ordinary_writer_control("NODE_A") is None
    transport.protection["restrictions"]["apps"].append({"id": 88})
    denied = host.assess(candidate, [0], principal)
    assert denied["writer_control"]["exclusive_writer"] is False
    assert denied["members"][0]["evidence"]["review_and_protection"] is False


def test_review_observation_rejects_changed_or_incomplete_head() -> None:
    """服务端读取审批和 checks，并将版本漂移或缺失状态安全关闭。"""
    transport = _Transport()
    inspector = GitHubReviewInspector(transport)
    assert inspector.inspect(_member())["state"] == "verified"
    transport.review["reviewDecision"] = "CHANGES_REQUESTED"
    assert inspector.inspect(_member())["state"] == "unmet"
    transport.review["reviewDecision"] = "APPROVED"
    transport.review["headRefOid"] = "f" * 40
    assert inspector.inspect(_member())["state"] == "unmet"
    transport.review["headRefOid"] = "a" * 40
    transport.review["statusCheckRollup"] = None
    assert inspector.inspect(_member())["state"] == "unknown"


def test_github_transport_rejects_arbitrary_graphql_before_network() -> None:
    """托管读取端口只允许固定查询，不执行计划注入的 GraphQL。"""
    transport = GitHubCoordinatedTransport("fixture-token")
    with pytest.raises(CoordinationAuthorityError):
        transport.send(
            "POST", "/graphql", {"query": "mutation { removeEverything }", "variables": {}}
        )
    with pytest.raises(CoordinationAuthorityError):
        transport.send("PUT", "/repos/example/alpha/branches/main/protection", {})
    with pytest.raises(CoordinationAuthorityError):
        transport.send(
            "GET",
            "/repos/example/alpha/pulls?state=closed&head=example%3Aissue-4&per_page=100&other=secret",
        )
    with pytest.raises(CoordinationAuthorityError):
        transport.send(
            "GET", "/repos/example/alpha/pulls?state=open&head=example%3Aissue-4&per_page=100"
        )
