"""普通队列在任何写入前尊重协调成员保留。"""

from pathlib import Path

import pytest

from backend.core.shared.interfaces.coordinated_merge_authority import CoordinationAuthorityError
from backend.core.shared.models.agent_runner import (
    AppConfig,
    IssueSummary,
    PullRequestContext,
    RepositoryIdentity,
)
from backend.core.use_cases import agent_runner_merge_queue as queue
from backend.core.use_cases.coordinated_merge_queue_guard import (
    OrdinaryQueueMember,
    resolve_ordinary_queue_member,
)
from tests.conftest import FakeGitHubClient, FakeProcessRunner


class _QueueAuthority:
    def __init__(self) -> None:
        self.reserved = {1}
        self.ordinary = set()
        self.unavailable = False

    def request(self, operation: str, payload: dict) -> dict:
        if self.unavailable:
            raise CoordinationAuthorityError("unavailable")
        issue = payload["issue"]
        if operation == "ordinary_acquire":
            result = {
                "repository": payload["repository"],
                "repository_node_id": payload["repository_node_id"],
                "issue": issue,
                "pr": payload["pr"],
            }
            if issue in self.reserved or issue in self.ordinary:
                return {**result, "state": "reserved"}
            self.ordinary.add(issue)
            return {
                **result,
                "state": "acquired",
                "owner_id": payload["owner_id"],
                "lease": f"lease-{issue}",
                "generation": 1,
                "durable_until_release": True,
                "legacy_clients_fenced": True,
            }
        if operation == "ordinary_release":
            self.ordinary.remove(issue)
            return {
                "state": "released",
                "owner_id": payload["owner_id"],
                "repository_node_id": payload["repository_node_id"],
                "pr": payload["pr"],
                "generation": payload["generation"],
            }
        raise AssertionError(operation)


@pytest.fixture
def queue_setup(monkeypatch, tmp_path: Path):
    github = FakeGitHubClient()
    github.set_list_issues_by_label_result(
        [
            IssueSummary(
                number=n,
                title="fixture",
                body="",
                labels=(),
                url=f"https://github.com/example/repo/issues/{n}",
            )
            for n in (1, 2)
        ]
    )
    config = AppConfig(
        repositories={"repo": RepositoryIdentity("repo", str(tmp_path), None, "example/repo")}
    )
    monkeypatch.setattr(
        queue,
        "resolve_ordinary_queue_member",
        lambda _config, issue, _repo_id, _github: OrdinaryQueueMember(
            "example/repo", "node-1", issue.number, issue.number + 10
        ),
    )

    def setup(authority, process):
        monkeypatch.setattr(queue, "_process_one", process)

        def run():
            return queue.process_merge_queue(
                repo_path=tmp_path,
                config=config,
                github_client=github,
                process_runner=FakeProcessRunner(),
                supervisor_agent="auto",
                repo_id="repo",
                coordination_authority=authority,
            )

        return run

    return setup


def test_reserved_member_skips_before_writes_and_unrelated_issue_continues(queue_setup) -> None:
    authority = _QueueAuthority()
    processed = []

    def process(**kwargs):
        issue = kwargs["issue"]
        assert issue.number in authority.ordinary
        processed.append(issue.number)
        return queue.MergeQueueOutcome(issue.number, "merged")

    run = queue_setup(authority, process)
    exit_code, outcomes = run()
    assert exit_code == 0
    assert [outcome.action for outcome in outcomes] == ["skipped_coordination_hold", "merged"]
    assert processed == [2] and not authority.ordinary
    authority.reserved.clear()
    assert run()[0] == 0
    assert processed == [2, 1, 2]
    authority.unavailable = True
    assert all(outcome.action == "skipped_coordination_hold" for outcome in run()[1])
    assert processed == [2, 1, 2]


@pytest.mark.parametrize(
    "uncertain_action",
    ["merge_failed", "rebase_failed", "skipped_converge_failed", "waiting_for_pr_ready", "error"],
)
def test_unknown_ordinary_write_keeps_only_its_member_reserved(
    queue_setup, uncertain_action: str
) -> None:
    authority = _QueueAuthority()
    authority.reserved.clear()
    processed = []

    def process(**kwargs):
        issue = kwargs["issue"]
        processed.append(issue.number)
        if issue.number == 1 and uncertain_action == "error":
            raise RuntimeError("unknown write result")
        return queue.MergeQueueOutcome(
            issue.number, uncertain_action if issue.number == 1 else "merged"
        )

    run = queue_setup(authority, process)
    assert run()[0] == 1
    assert authority.ordinary == {1} and processed == [1, 2]
    assert [outcome.action for outcome in run()[1]] == ["skipped_coordination_hold", "merged"]
    assert authority.ordinary == {1} and processed == [1, 2, 2]


@pytest.mark.parametrize("changes_pr", [False, True])
def test_unmanaged_queue_member_stays_bound_to_the_checked_pr(
    monkeypatch, tmp_path: Path, changes_pr: bool
) -> None:
    """非受控答复不能允许普通队列改为处理未查询的另一个 PR。"""

    class ChangingGitHub(FakeGitHubClient):
        comment_reads = 0

        def list_issue_comments(self, issue_number, *, require_success=False):
            self.comment_reads += 1
            branch = "new-branch" if changes_pr and self.comment_reads > 1 else "old-branch"
            return [f"PR Branch: `{branch}`"]

        def get_coordinated_merge_metadata(self, pr_number):
            return {
                "repository": "example/repo",
                "repository_node_id": "node-1",
                "base_repository_node_id": "node-1",
            }

    class UnmanagedAuthority:
        def request(self, operation, payload):
            assert operation == "ordinary_acquire"
            return {**payload, "state": "unmanaged", "repository_managed": False}

    github = ChangingGitHub()
    issue = IssueSummary(
        number=1,
        title="fixture",
        body='<!-- kc:depends-on #42 mode="stack" -->',
        labels=(),
        url="https://github.com/example/repo/issues/1",
    )
    github.set_list_issues_by_label_result([issue])
    for branch, number in (("old-branch", 11), ("new-branch", 12)):
        github.set_pr_context(
            branch,
            PullRequestContext(
                pr_url=f"https://github.com/example/repo/pull/{number}",
                branch=branch,
                head_sha="a" * 40,
                base_sha="b" * 40,
                number=number,
            ),
        )
    monkeypatch.setattr(queue, "autopilot_hold_blocks", lambda **_: False)
    monkeypatch.setattr(queue, "is_local_stack_upstream_merged", lambda *_: True)
    config = AppConfig(
        repositories={"repo": RepositoryIdentity("repo", str(tmp_path), None, "example/repo")}
    )
    _, outcomes = queue.process_merge_queue(
        repo_path=tmp_path,
        config=config,
        github_client=github,
        process_runner=FakeProcessRunner(),
        supervisor_agent="auto",
        repo_id="repo",
        coordination_authority=UnmanagedAuthority(),
    )
    writes = [call for call in github.calls if call.get("method") == "set_pull_request_base"]
    if changes_pr:
        assert outcomes[0].action == "skipped_coordination_hold"
        assert not writes
    else:
        assert outcomes[0].action != "skipped_coordination_hold"
        assert [call["pr_number"] for call in writes] == [11]


def test_member_resolution_accepts_case_insensitive_github_repository_identity(
    tmp_path: Path,
) -> None:
    """GitHub 大小写变化不能错误阻止身份相同的仓库。"""

    class MixedCaseGitHub(FakeGitHubClient):
        def get_coordinated_merge_metadata(self, pr_number):
            return {
                "repository": "Example/Repo",
                "repository_node_id": "node-1",
                "base_repository_node_id": "node-1",
            }

    github = MixedCaseGitHub()
    github._issue_comments[1] = ["PR Branch: `topic`"]
    github.set_pr_context(
        "topic",
        PullRequestContext(
            pr_url="https://github.com/Example/Repo/pull/11",
            branch="topic",
            head_sha="a" * 40,
            base_sha="b" * 40,
            number=11,
        ),
    )
    issue = IssueSummary(
        number=1,
        title="fixture",
        body="",
        labels=(),
        url="https://github.com/Example/Repo/issues/1",
    )
    config = AppConfig(
        repositories={"repo": RepositoryIdentity("repo", str(tmp_path), None, "Example/Repo")}
    )
    member = resolve_ordinary_queue_member(config, issue, "repo", github)
    assert member is not None and member.pr == 11 and member.repository_node_id == "node-1"
