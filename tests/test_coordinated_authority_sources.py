"""服务端来源复核使用 Git 对象和当前托管事实，不采信客户端结论。"""

from __future__ import annotations

import json
from copy import deepcopy
from dataclasses import replace
from hashlib import sha256
from pathlib import Path

from backend.core.shared.interfaces.coordinated_authority_host import CoordinatedPrincipal
from backend.core.shared.models.agent_runner import AppConfig, RepositoryRunContext
from backend.core.use_cases.coordinated_authority_local import RegisteredSourceVerification
from backend.core.use_cases.coordinated_merge_policy import coordinated_policy_digest
from backend.core.use_cases.coordinated_merge_preview import COORDINATED_NO_SOURCE_FINGERPRINT
from backend.infrastructure.coordinated_authority_git import CoordinatedGitDiffReader
from backend.infrastructure.github_coordinated_facts import GitHubCoordinatedFacts
from backend.infrastructure.github_coordinated_host import GitHubCoordinatedHost
from backend.infrastructure.github_coordinated_writer import GitHubResponse
from tests.test_coordinated_authority_final_scan import _commit
from tests.test_coordinated_merge_final_source import _git
from tests.test_github_coordinated_protection import _Transport


class HostedFixture(_Transport):
    """只替换 GitHub API；来源和提交均由产品代码读取。"""

    def __init__(self, base: str, head: str, config: AppConfig) -> None:
        super().__init__()
        self.repo["permissions"] = {"push": True}
        self.review.update(headRefOid=head, baseRefOid=base)
        self.review["statusCheckRollup"]["commit"]["oid"] = head
        self.issue = {
            "number": 1,
            "title": "fixture",
            "html_url": "https://github.com/example/alpha/issues/1",
            "body": "",
            "state": "open",
            "comments": 1,
            "labels": [{"name": config.labels.review}, {"name": config.labels.auto_merge}],
        }
        self.comments = [{"body": "PR Branch: `topic`", "user": {"id": 117}}]
        self.pull = {
            "number": 2,
            "body": "",
            "head": {"ref": "topic", "sha": head},
            "base": {"ref": "main", "sha": base, "repo": {"node_id": "NODE_A"}},
        }

    def send(self, method, path, body=None):
        if method == "GET" and path == "/repos/example/alpha/issues/1":
            return GitHubResponse(200, deepcopy(self.issue))
        if method == "GET" and path == "/repos/example/alpha/issues/1/comments":
            return GitHubResponse(200, deepcopy(self.comments))
        if method == "GET" and path == "/repos/example/alpha/pulls/2":
            return GitHubResponse(200, deepcopy(self.pull))
        return super().send(method, path, body)


def _fixture(tmp_path: Path):
    repo = tmp_path / "alpha.git"
    _git(tmp_path, "init", "--bare", str(repo))
    base = _commit(repo, ("old.txt",))
    head = _commit(repo, ("old.txt", "new.txt"), base)
    initial = AppConfig()
    config = replace(
        initial,
        safety=replace(initial.safety, auto_merge=False),
        runner=replace(initial.runner, verification_commands=("git diff --check",)),
    )
    context = RepositoryRunContext("alpha", "Alpha", repo, config)
    transport = HostedFixture(base, head, config)
    member = {
        "repo_id": "alpha",
        "repository": "example/alpha",
        "repository_node_id": "NODE_A",
        "issue": 1,
        "pr": 2,
        "base": "main",
        "head": head,
        "base_head": base,
        "local_policy_digest": coordinated_policy_digest(config),
        "source_fingerprint": COORDINATED_NO_SOURCE_FINGERPRINT,
        "authorization_sources": [f"issue-label:{config.labels.auto_merge}"],
        "prd_anchor": None,
        "prd_fingerprint": None,
    }
    host = GitHubCoordinatedHost(transport, 77, 117, "policy-v1")
    host.bind_source_verification(
        RegisteredSourceVerification(lambda _member: context, host, CoordinatedGitDiffReader())
    )
    return repo, context, transport, member, host


def test_registered_source_is_rechecked_and_missing_writer_proof_still_blocks(
    tmp_path: Path,
) -> None:
    """正例只验证无依赖来源和 Git 检查，不把写角色变成有效令牌权限。"""
    repo, context, transport, member, host = _fixture(tmp_path)
    principal = CoordinatedPrincipal("operator", frozenset({"NODE_A"}), True, True)

    def assess():
        return host.assess({"digest": "d" * 64, "members": [member]}, [0], principal)

    result = assess()
    assert result["members"][0]["source_observation"] == {
        "source_verified": True,
        "local_verification": True,
    }
    assert result["members"][0]["evidence"]["review_and_protection"] is True
    assert result["members"][0]["evidence"]["effective_permission"] is None
    assert result["writer_control"]["exclusive_writer"] is None
    assert result["compatibility_verified"] is True

    member["authorization_sources"] = ["repository-policy"]
    assert assess()["members"][0]["evidence"]["local_verification"] is False
    member["authorization_sources"] = [f"issue-label:{context.config.labels.auto_merge}"]
    transport.issue["labels"] = [{"name": context.config.labels.review}]
    assert assess()["members"][0]["evidence"]["local_verification"] is False
    transport.issue["labels"].append({"name": context.config.labels.auto_merge})
    transport.issue["body"] = "<!-- kc:depends-on #9 -->"
    assert assess()["members"][0]["evidence"]["local_verification"] is None
    transport.issue["body"] = ""
    transport.comments[0]["user"]["id"] = 999
    assert assess()["members"][0]["evidence"]["local_verification"] is None
    transport.comments[0]["user"]["id"] = 117
    transport.pull["body"] = "<!-- kc:pr-contract version=1 missing=prd-link -->"
    assert assess()["members"][0]["evidence"]["local_verification"] is False
    transport.pull["body"] = ""
    transport.repo["permissions"]["push"] = False
    assert assess()["members"][0]["evidence"]["effective_permission"] is False
    assert _git(repo, "rev-parse", member["head"]) == member["head"]


def test_registered_git_verification_rejects_actual_whitespace_error(tmp_path: Path) -> None:
    """服务端检查固定提交差异，不能只依据客户端自报的检查状态。"""
    repo, _, transport, member, host = _fixture(tmp_path)
    blob = _git(repo, "hash-object", "-w", "--stdin", input_text="trailing space \n")
    tree = _git(repo, "mktree", input_text=f"100644 blob {blob}\tnew.txt\n")
    head = _git(repo, "commit-tree", tree, "-p", member["base_head"], input_text="bad\n")
    member["head"] = head
    transport.pull["head"]["sha"] = head
    transport.review["headRefOid"] = head
    transport.review["statusCheckRollup"]["commit"]["oid"] = head
    principal = CoordinatedPrincipal("operator", frozenset({"NODE_A"}), True, True)
    observed = host.assess({"digest": "d" * 64, "members": [member]}, [0], principal)
    assert observed["members"][0]["source_observation"] == {
        "source_verified": True,
        "local_verification": False,
    }


def test_prd_fingerprint_is_derived_from_head_blob_not_client_or_worktree(tmp_path: Path) -> None:
    """真实提交的 PRD 内容变化或候选伪造均不能复用原来源摘要。"""
    repo, context, transport, member, host = _fixture(tmp_path)
    content = "# PRD\n\n- [ ] human review pending\n"
    blob = _git(repo, "hash-object", "-w", "--stdin", input_text=content)
    archive_tree = _git(repo, "mktree", input_text=f"100644 blob {blob}\tfixture.md\n")
    tasks_tree = _git(repo, "mktree", input_text=f"040000 tree {archive_tree}\tarchive\n")
    root_tree = _git(repo, "mktree", input_text=f"040000 tree {tasks_tree}\ttasks\n")
    head = _git(repo, "commit-tree", root_tree, "-p", member["base_head"], input_text="prd\n")
    anchor = "tasks/pending/fixture.md"
    fingerprint = sha256(
        json.dumps([anchor, content], ensure_ascii=False, separators=(",", ":")).encode()
    ).hexdigest()
    member.update(head=head, prd_anchor=anchor, prd_fingerprint=fingerprint)
    member["authorization_sources"].append(f"prd-label:{context.config.labels.prd_auto_merge}")
    member["authorization_sources"].sort()
    transport.issue["body"] = f"PRD path: `{anchor}`"
    transport.issue["labels"].append({"name": context.config.labels.prd_auto_merge})
    transport.pull["head"]["sha"] = head
    transport.review["headRefOid"] = head
    transport.review["statusCheckRollup"]["commit"]["oid"] = head
    principal = CoordinatedPrincipal("operator", frozenset({"NODE_A"}), True, True)

    def source():
        return host.assess({"digest": "d" * 64, "members": [member]}, [0], principal)["members"][0][
            "source_observation"
        ]

    assert source()["source_verified"] is True
    member["prd_fingerprint"] = "f" * 64
    assert source()["source_verified"] is False
    member["prd_fingerprint"] = fingerprint
    transport.issue["body"] = "PRD path: `tasks/pending/other.md`"
    assert source()["source_verified"] is False


def test_unsupported_verification_and_multi_member_compatibility_are_unknown(
    tmp_path: Path,
) -> None:
    """仅单项计划没有中间版本；其他命令不能由 Git 空白检查冒充。"""
    _, context, transport, member, host = _fixture(tmp_path)
    config = replace(
        context.config, runner=replace(context.config.runner, verification_commands=("pytest",))
    )
    updated = replace(context, config=config)
    member["local_policy_digest"] = coordinated_policy_digest(config)
    verification = RegisteredSourceVerification(
        lambda _member: updated, GitHubCoordinatedFacts(transport, 117), CoordinatedGitDiffReader()
    )
    assert verification.inspect(member) == {"source_verified": True, "local_verification": None}
    principal = CoordinatedPrincipal("operator", frozenset({"NODE_A"}), True, True)
    assert (
        host.assess({"digest": "d" * 64, "members": [member, member]}, [0], principal)[
            "compatibility_verified"
        ]
        is None
    )


def test_registered_policy_change_during_source_check_is_unknown(tmp_path: Path) -> None:
    """登记或策略在读取前后变化时，已观察的通过结果不能被复用。"""
    _, context, transport, member, _ = _fixture(tmp_path)
    changed_config = replace(context.config, safety=replace(context.config.safety, auto_merge=True))
    observations = iter((context, replace(context, config=changed_config)))
    verification = RegisteredSourceVerification(
        lambda _member: next(observations),
        GitHubCoordinatedFacts(transport, 117),
        CoordinatedGitDiffReader(),
    )
    assert verification.inspect(member) == {"source_verified": None, "local_verification": None}
