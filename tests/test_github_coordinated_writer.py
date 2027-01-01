"""GitHub 条件写入和回执识别，网络由隔离 Git 托管替身提供。"""

from __future__ import annotations

import subprocess
from pathlib import Path

from backend.core.shared.interfaces.coordinated_authority_ledger import (
    AuthorityAcquire,
    AuthorityApproval,
    AuthorityIntent,
)
from backend.infrastructure.github_coordinated_writer import GitHubCoordinatedWriter, GitHubResponse
from backend.infrastructure.persistence.coordinated_authority_ledger import (
    SqliteCoordinatedAuthorityLedger,
)


class _GitHubTransport:
    """托管网络替身以 CAS 更新临时 bare Git，不替代协调服务或账本。"""

    def __init__(self, path: Path) -> None:
        self.path = path
        self._run("init", "--bare", str(path))
        self._git("config", "user.name", "Fixture")
        self._git("config", "user.email", "fixture@example.invalid")
        base_blob = self._git("hash-object", "-w", "--stdin", stdin="base\n")
        base_tree = self._git("mktree", stdin=f"100644 blob {base_blob}\tfixture.txt\n")
        candidate_blob = self._git("hash-object", "-w", "--stdin", stdin="candidate\n")
        self.tree = self._git("mktree", stdin=f"100644 blob {candidate_blob}\tfixture.txt\n")
        self.base = self._git("commit-tree", base_tree, "-m", "base")
        self.head = self._git("commit-tree", self.tree, "-p", self.base, "-m", "change")
        self._git("update-ref", "refs/heads/main", self.base)
        self.actor = "coordinate-app[bot]"
        self.merge_sha: str | None = None
        self.message = ""
        self.commit_message_override: str | None = None
        self.puts = 0
        self.drop_reply = False

    @staticmethod
    def _run(*argv: str, stdin: str | None = None) -> str:
        return subprocess.run(
            ["git", *argv], input=stdin, text=True, capture_output=True, check=True
        ).stdout.strip()

    def _git(self, *argv: str, stdin: str | None = None) -> str:
        return self._run("--git-dir", str(self.path), *argv, stdin=stdin)

    def send(self, method: str, path: str, body: dict[str, object] | None = None) -> GitHubResponse:
        if path == "/repos/example/alpha":
            return GitHubResponse(200, {"full_name": "example/alpha", "node_id": "NODE_A"})
        if path == "/repos/example/alpha/pulls/2" and method == "GET":
            return GitHubResponse(
                200,
                {
                    "number": 2,
                    "state": "closed" if self.merge_sha else "open",
                    "merged": self.merge_sha is not None,
                    "merged_by": {
                        "login": self.actor,
                        "id": 117 if self.actor == "coordinate-app[bot]" else 118,
                    },
                    "merge_commit_sha": self.merge_sha,
                    "draft": False,
                    "mergeable": True,
                    "mergeable_state": "clean",
                    "auto_merge": None,
                    "head": {"sha": self.head},
                    "base": {
                        "ref": "main",
                        "sha": self._git("rev-parse", "refs/heads/main"),
                        "repo": {"node_id": "NODE_A"},
                    },
                },
            )
        if path == "/repos/example/alpha/pulls/2/merge" and method == "PUT":
            self.puts += 1
            assert (
                body is not None and body["sha"] == self.head and body["merge_method"] == "squash"
            )
            self.message = "Squash title\n\n" + str(body["commit_message"])
            self.merge_sha = self._git(
                "commit-tree", self.tree, "-p", self.base, "-m", self.message
            )
            self._git("update-ref", "refs/heads/main", self.merge_sha, self.base)
            if self.drop_reply:
                raise TimeoutError("response lost after Git update")
            return GitHubResponse(200, {"merged": True, "sha": self.merge_sha})
        if path == f"/repos/example/alpha/git/commits/{self.merge_sha}" and method == "GET":
            message = self._git("show", "-s", "--format=%B", self.merge_sha)
            parents = self._git("rev-list", "--parents", "-n", "1", self.merge_sha).split()[1:]
            return GitHubResponse(
                200,
                {
                    "sha": self.merge_sha,
                    "message": self.commit_message_override or message,
                    "parents": [{"sha": parent} for parent in parents],
                },
            )
        if path == "/repos/example/alpha/git/ref/heads/main" and method == "GET":
            return GitHubResponse(
                200,
                {
                    "ref": "refs/heads/main",
                    "object": {"type": "commit", "sha": self._git("rev-parse", "refs/heads/main")},
                },
            )
        raise AssertionError((method, path))


def _member(host: _GitHubTransport) -> dict[str, object]:
    return {
        "repo_id": "alpha",
        "repository": "example/alpha",
        "repository_node_id": "NODE_A",
        "issue": 1,
        "pr": 2,
        "base": "main",
        "head": host.head,
        "base_head": host.base,
    }


def test_lost_host_response_reconciles_real_git_once(tmp_path: Path) -> None:
    """回包丢失后依托提交标记和合并者对账，账本重启后不重复写入。"""
    host = _GitHubTransport(tmp_path / "alpha.git")
    member = _member(host)
    writer = GitHubCoordinatedWriter(host, 117)
    ledger = SqliteCoordinatedAuthorityLedger(tmp_path / "authority.sqlite")
    digest = "d" * 64
    candidate = {"digest": digest, "members": [member]}
    approval = ledger.approve(
        AuthorityApproval("plan", digest, "policy", "operator", candidate, candidate)
    )
    owner = ledger.acquire(
        AuthorityAcquire("plan", digest, "policy", approval["approval_id"], "owner")
    )
    intent = AuthorityIntent(
        "plan", owner["lease"], owner["generation"], 0, "op-1", host.head, host.base
    )
    ledger.record_intent(intent)
    host.drop_reply = True
    assert ledger.execute_fenced(intent, lambda: writer.merge(member, intent))["state"] == "unknown"
    assert host.puts == 1
    result = SqliteCoordinatedAuthorityLedger(tmp_path / "authority.sqlite").reconcile(
        "plan", writer.observe
    )
    assert result["state"] == "completed"
    assert result["steps"][0]["merge_sha"] == host._git("rev-parse", "refs/heads/main")
    assert result["steps"][0]["attempt_id"] == "op-1"
    assert host._git("rev-parse", f"{host.merge_sha}^{{tree}}") == host._git(
        "rev-parse", f"{host.head}^{{tree}}"
    )
    assert host.puts == 1


def test_changed_base_blocks_write_and_unexpected_actor_is_not_attributed(tmp_path: Path) -> None:
    """目标漂移禁止写入；另一合并者不能冒认为当前操作。"""
    host = _GitHubTransport(tmp_path / "alpha.git")
    member = _member(host)
    writer = GitHubCoordinatedWriter(host, 117)
    stale = dict(member, base_head="f" * 40)
    intent = AuthorityIntent("plan", "lease", 1, 0, "op-1", host.head, stale["base_head"])
    assert writer.merge(stale, intent)["state"] == "unknown"
    assert host.puts == 0
    intent = AuthorityIntent("plan", "lease", 1, 0, "op-1", host.head, host.base)
    assert writer.merge(member, intent)["state"] == "accepted"
    host.actor = "human"
    observed = writer.observe(member, "op-1")
    assert observed["state"] == "external"
    assert observed["attribution"] == "unverified"
    host.actor = "coordinate-app[bot]"
    host.commit_message_override = "different operation"
    assert writer.observe(member, "op-1")["state"] == "external"
