"""协调合并预览的授权、身份和只读边界。"""

import json
import os
import subprocess
from dataclasses import replace
from io import StringIO
from pathlib import Path
from types import SimpleNamespace

import pytest
from rich.console import Console

from backend.core.shared.models.agent_runner import (
    AppConfig,
    IssueSummary,
    PullRequestContext,
    RepositoryIdentity,
    RepositoryRunContext,
    SafetyConfig,
    CommandResult,
)
from backend.core.use_cases.coordinated_merge_preview import (
    CoordinatedMember,
    CoordinatedPlanInput,
    CoordinatedPreviewRequest,
    parse_coordinated_plan,
    preview_coordinated_merge,
)
from backend.core.use_cases import coordinated_merge_preview as preview_module
from backend.infrastructure.coordinated_merge_read_runner import (
    CoordinatedMergeReadRunner,
    _safe_error,
)
from tests.conftest import FakeProcessRunner
from backend.infrastructure.process_runner import SubprocessRunner


class _ReadOnlyClient:
    """仅暴露需要的远端读取；任何其他访问即失败。"""

    def __init__(self, slug: str, *, authorized: bool = True) -> None:
        self.slug = slug
        self.node_id = None
        self.authorized = authorized
        self.head = "a" * 40
        self.base = "b" * 40
        self.context_head = self.head
        self.issue_body = ""
        self.issue_labels = (
            "agent/automated-review-passed",
            "auto-merge",
            "validation/verifier-passed",
        )
        self.reported_issue_number = None
        self.reported_pr_issue_number = None
        self.upstream_merged = False
        self.remote_slug = slug
        self.paths = ["fixture.txt"]
        self.pr_state = "open"
        self.merged = False
        self.merge_sha = None
        self.target_branch = "main"
        self.calls: list[str] = []

    def get_coordinated_merge_metadata(self, pr_number: int) -> dict:
        self.calls.append("metadata")
        node_id = self.node_id or self.slug
        return {
            "repository": self.remote_slug,
            "repository_node_id": node_id,
            "base_repository_node_id": node_id,
            "head_repository_node_id": node_id,
            "base_branch": self.target_branch,
            "base_sha": self.base,
            "head_sha": self.head,
            "permissions": {"push": self.authorized},
            "allow_squash_merge": True,
            "state": self.pr_state,
            "merged": self.merged,
            "merge_sha": self.merge_sha,
            "mergeable": True,
            "mergeable_state": "clean",
            "draft": False,
            "auto_merge_present": True,
            "auto_merge": None,
            "changed_files": len(self.paths),
        }

    def get_coordinated_merge_changed_paths(self, pr_number: int, expected_count: int) -> list[str]:
        assert expected_count == len(self.paths)
        self.calls.append("files")
        return list(self.paths)

    def get_declared_github_repository(self) -> str | None:
        """返回客户端的显式仓库配置。"""
        return self.slug

    def bind_coordinated_repository(self, repository_slug: str) -> None:
        """绑定已核对的仓库身份。"""
        self.slug = repository_slug

    def get_issue(self, issue_number: int) -> IssueSummary:
        self.calls.append("issue")
        reported_number = (
            self.reported_issue_number if issue_number == 1 else self.reported_pr_issue_number
        )
        if reported_number is None:
            reported_number = issue_number
        return IssueSummary(
            number=reported_number,
            title="fixture",
            url=f"https://github.com/{self.slug}/issues/{reported_number}",
            body=self.issue_body if issue_number == 1 else "",
            labels=self.issue_labels,
        )

    def get_pull_request_context_by_number(self, pr_number: int, *, require_success: bool):
        assert require_success
        self.calls.append("pr")
        return PullRequestContext(
            pr_url=f"https://github.com/{self.slug}/pull/{pr_number}",
            branch="issue-1",
            head_sha=self.context_head,
            base_sha=self.base,
            checks_state="SUCCESS",
            number=pr_number,
            is_draft=False,
        )

    def list_issue_comment_entries(
        self, issue_number: int, *, trusted_only: bool, require_success: bool
    ):
        assert require_success and trusted_only
        self.calls.append("comments")
        return [(1, "PR Branch: `issue-1`")]

    def find_open_pr_by_head(self, branch: str):
        self.calls.append("open_pr")
        return "https://github.com/example/repo/pull/4"

    def find_merged_pr_by_head(self, branch: str, *, require_success: bool = False):
        self.calls.append("merged_pr")
        return "https://github.com/example/repo/pull/4" if self.upstream_merged else None


def _preview_request(tmp_path: Path) -> CoordinatedPreviewRequest:
    members = tuple(CoordinatedMember(name, 1, 2, "main") for name in ("alpha", "beta", "gamma"))
    repositories = {}
    clients = {}
    for member in members:
        slug = f"example/{member.repo_id}"
        identity = RepositoryIdentity(member.repo_id, str(tmp_path), None, slug)
        config = AppConfig(
            repositories={member.repo_id: identity}, safety=SafetyConfig(auto_merge=False)
        )
        repositories[member.repo_id] = RepositoryRunContext(
            member.repo_id, member.repo_id, tmp_path / member.repo_id, config
        )
        clients[member.repo_id] = _ReadOnlyClient(slug, authorized=member.repo_id != "beta")
    return CoordinatedPreviewRequest(
        CoordinatedPlanInput(members, "All intermediate versions are compatible."),
        repositories,
        clients,
    )


def test_preview_reports_missing_permission_without_remote_writes(tmp_path: Path) -> None:
    """某仓无权限时报告具体成员，并继续只读其他仓库。"""
    request = _preview_request(tmp_path)
    preview = preview_coordinated_merge(request)
    assert [member["repo_id"] for member in preview["members"]] == ["alpha", "beta", "gamma"]
    assert "GitHub repository write role is absent or unknown" in preview["members"][1]["blockers"]
    assert (
        "GitHub repository write role is absent or unknown" not in preview["members"][0]["blockers"]
    )
    assert not preview["execution_ready"]
    assert all(
        set(client.calls) <= {"metadata", "issue", "pr", "comments", "files"}
        for client in request.clients.values()
    )


def test_prd_auto_merge_preview_requires_prd_anchor_and_keeps_generic_authorization(
    tmp_path: Path,
) -> None:
    """PRD 专属授权复用普通队列锚点要求，通用授权不受影响。"""
    request = _preview_request(tmp_path)
    client = request.clients["alpha"]
    client.issue_labels = (
        "agent/automated-review-passed",
        "prd-auto-merge",
        "validation/verifier-passed",
    )

    missing_anchor = preview_coordinated_merge(request)["members"][0]
    assert (
        "PRD-specific auto-merge authorization requires a PRD path anchor"
        in missing_anchor["blockers"]
    )
    client.issue_body = "PRD path: `tasks/archive/fixture.md`"
    anchored = preview_coordinated_merge(request)["members"][0]
    assert (
        "PRD-specific auto-merge authorization requires a PRD path anchor"
        not in anchored["blockers"]
    )

    client.issue_labels = (
        "agent/automated-review-passed",
        "auto-merge",
        "validation/verifier-passed",
    )
    client.issue_body = ""
    generic_authorized = preview_coordinated_merge(request)["members"][0]
    assert (
        "PRD-specific auto-merge authorization requires a PRD path anchor"
        not in generic_authorized["blockers"]
    )
    generic_digest = preview_coordinated_merge(request)["digest"]
    assert generic_authorized["authorization_sources"] == ["issue-label:auto-merge"]

    client.issue_labels = (
        "agent/automated-review-passed",
        "prd-auto-merge",
        "validation/verifier-passed",
    )
    client.issue_body = "PRD path: `tasks/archive/fixture.md`"
    scoped_authorized = preview_coordinated_merge(request)
    assert scoped_authorized["members"][0]["authorization_sources"] == ["prd-label:prd-auto-merge"]
    assert scoped_authorized["digest"] != generic_digest
    assert scoped_authorized["members"][0]["prd_anchor"] == "tasks/archive/fixture.md"


def test_prd_acceptance_snapshot_must_match_the_inspected_pr_head(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """本地 PRD 只有与托管端检查的 head 中 blob 一致时才参与预检。"""
    worktree = tmp_path / "prd-worktree"
    worktree.mkdir()
    subprocess.run(["git", "init", str(worktree)], check=True, capture_output=True)
    prd_path = worktree / "tasks/archive/fixture.md"
    prd_path.parent.mkdir(parents=True)
    prd_path.write_text("# Fixture PRD\n\n- [x] accepted\n", encoding="utf-8")
    environment = {
        **os.environ,
        "GIT_AUTHOR_NAME": "Fixture",
        "GIT_AUTHOR_EMAIL": "fixture@example.invalid",
        "GIT_COMMITTER_NAME": "Fixture",
        "GIT_COMMITTER_EMAIL": "fixture@example.invalid",
        "GIT_CONFIG_GLOBAL": os.devnull,
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_OPTIONAL_LOCKS": "0",
    }
    for arguments in (("add", "tasks/archive/fixture.md"), ("commit", "-m", "PRD snapshot")):
        subprocess.run(
            ["git", *arguments],
            cwd=worktree,
            env=environment,
            check=True,
            capture_output=True,
            text=True,
            encoding="utf-8",
        )
    head = subprocess.run(
        ["git", "rev-parse", "HEAD"],
        cwd=worktree,
        env=environment,
        check=True,
        capture_output=True,
        text=True,
        encoding="utf-8",
    ).stdout.strip()
    request = _preview_request(tmp_path)
    client = request.clients["beta"]
    client.head = client.context_head = head
    client.issue_body = "PRD path: `tasks/archive/fixture.md`"
    monkeypatch.setattr(preview_module, "local_issue_worktree_paths", lambda *_: (worktree,))
    request = replace(request, process_runner=SubprocessRunner())

    matched = preview_coordinated_merge(request)["members"][1]
    assert matched["prd_fingerprint"]
    assert "PRD anchor is not bound to the inspected PR head" not in matched["blockers"]

    prd_path.write_text("# Fixture PRD\n\n- [ ] changed after PR head\n", encoding="utf-8")
    drifted = preview_coordinated_merge(request)["members"][1]
    assert drifted["prd_fingerprint"] is None
    assert "PRD anchor is not bound to the inspected PR head" in drifted["blockers"]


def test_preview_reports_forbidden_paths_and_preserves_final_gate(tmp_path: Path) -> None:
    """托管清单命中禁改规则时明确阻塞，例外不会被误报。"""
    request = _preview_request(tmp_path)
    client = request.clients["beta"]
    client.paths = [".env", ".env.example"]
    blocked = preview_coordinated_merge(request)["members"][1]
    assert blocked["forbidden_path_check"] == "blocked"
    assert "PR diff includes forbidden paths (1): '.env'" in blocked["blockers"]
    client.paths = [".env.example"]
    clear = preview_coordinated_merge(request)["members"][1]
    assert clear["forbidden_path_check"] == "clear"
    assert not any("PR diff includes forbidden" in reason for reason in clear["blockers"])
    assert "local verification and final forbidden-path scan remain required" in clear["blockers"]


def test_preview_marks_path_check_unknown_if_head_changes_during_scan(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """读取文件期间候选漂移时不得将旧文件清单报告为通过。"""
    request = _preview_request(tmp_path)
    client = request.clients["beta"]
    read_metadata = client.get_coordinated_merge_metadata
    calls = 0

    def changing_metadata(pr_number: int) -> dict:
        nonlocal calls
        calls += 1
        metadata = read_metadata(pr_number)
        if calls == 2:
            metadata["head_sha"] = "c" * 40
        return metadata

    monkeypatch.setattr(client, "get_coordinated_merge_metadata", changing_metadata)
    member = preview_coordinated_merge(request)["members"][1]
    assert member["forbidden_path_check"] == "unknown"
    assert "PR forbidden paths could not be inspected (ValueError)" in member["blockers"]


def test_preview_does_not_attribute_an_independent_remote_merge(tmp_path: Path) -> None:
    """远端先行合入应显示目标及 merge SHA，不能冒认为当前草稿的结果。"""
    request = _preview_request(tmp_path)
    client = request.clients["beta"]
    assert preview_coordinated_merge(request)["members"][1]["remote_observation"]["state"] == "open"
    client.pr_state = "closed"
    client.merged = True
    client.merge_sha = "c" * 40
    member = preview_coordinated_merge(request)["members"][1]
    assert member["remote_observation"] == {
        "state": "merged",
        "target_branch": "main",
        "merge_sha": "c" * 40,
        "attribution": "unverified",
    }
    assert "PR is not confirmed open and unmerged" in member["blockers"]


def test_preview_reports_remote_state_unknown_when_merge_occurs_during_scan(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """首次读取和文件扫描后状态不同不能报告确定的合入事实。"""
    request = _preview_request(tmp_path)
    client = request.clients["beta"]
    read_metadata = client.get_coordinated_merge_metadata
    calls = 0

    def changed_state(pr_number: int) -> dict:
        nonlocal calls
        calls += 1
        metadata = read_metadata(pr_number)
        if calls == 2:
            metadata.update(state="closed", merged=True, merge_sha="c" * 40)
        return metadata

    monkeypatch.setattr(client, "get_coordinated_merge_metadata", changed_state)
    member = preview_coordinated_merge(request)["members"][1]
    assert member["remote_observation"]["state"] == "unknown"
    assert "PR forbidden paths could not be inspected (ValueError)" in member["blockers"]


def test_unavailable_scan_does_not_confirm_an_earlier_remote_merge(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """后续读取失败时不把单次、可能已过期的观察作为已核实结果。"""
    request = _preview_request(tmp_path)
    client = request.clients["beta"]
    client.pr_state = "closed"
    client.merged = True
    client.merge_sha = "c" * 40

    def unavailable(*_args) -> list[str]:
        raise RuntimeError("unavailable")

    monkeypatch.setattr(client, "get_coordinated_merge_changed_paths", unavailable)
    member = preview_coordinated_merge(request)["members"][1]
    assert member["remote_observation"]["state"] == "unknown"
    assert member["remote_observation"]["merge_sha"] is None


def test_mismatched_pr_context_does_not_confirm_remote_merge(tmp_path: Path) -> None:
    """PR 上下文和元数据版本不一致时不能确认合入观察。"""
    request = _preview_request(tmp_path)
    client = request.clients["beta"]
    client.pr_state = "closed"
    client.merged = True
    client.merge_sha = "c" * 40
    client.context_head = "d" * 40
    member = preview_coordinated_merge(request)["members"][1]
    assert member["remote_observation"]["state"] == "unknown"
    assert "PR head/base is incomplete or changed during inspection" in member["blockers"]


def test_preview_detects_snapshot_drift_and_changes_digest(tmp_path: Path) -> None:
    """身份快照不一致不能被当成批准版本，内容变化时摘要也必须变化。"""
    request = _preview_request(tmp_path)
    initial = preview_coordinated_merge(request)
    request.clients["gamma"].head = "c" * 40
    drifted = preview_coordinated_merge(request)
    assert (
        "PR head/base is incomplete or changed during inspection"
        in drifted["members"][2]["blockers"]
    )
    assert drifted["digest"] != initial["digest"]


def test_preview_rejects_aliases_for_the_same_remote(tmp_path: Path) -> None:
    """不同登记名称指向同一远端时不能绕过每仓一个 PR。"""
    request = _preview_request(tmp_path)
    duplicate = request.repositories["beta"]
    identity = replace(duplicate.config.repositories["beta"], github_repo="example/alpha")
    request.repositories["beta"] = replace(
        duplicate, config=replace(duplicate.config, repositories={"beta": identity})
    )
    request.clients["beta"].slug = "example/alpha"
    request.clients["beta"].remote_slug = "example/alpha"
    preview = preview_coordinated_merge(request)
    assert (
        "multiple registry entries identify the same GitHub repository" in preview["group_blockers"]
    )


def test_preview_rejects_distinct_slugs_with_the_same_repository_node(tmp_path: Path) -> None:
    """不同登记名称不能靠不同 slug 掩盖相同的托管仓库节点。"""
    request = _preview_request(tmp_path)
    request.clients["beta"].node_id = request.clients["alpha"].slug
    request.clients[
        "gamma"
    ].issue_body = "<!-- kc:depends-on https://github.com/example/beta/issues/1 -->"
    preview = preview_coordinated_merge(request)
    assert (
        "multiple registry entries identify the same GitHub repository" in preview["group_blockers"]
    )
    assert not any("depends on member beta" in reason for reason in preview["group_blockers"])


def test_preview_reports_unregistered_member_and_keeps_other_results(tmp_path: Path) -> None:
    """未登记的成员不会使其他仓库的检查消失。"""
    request = _preview_request(tmp_path)
    del request.repositories["beta"]
    del request.clients["beta"]
    request.resolution_errors["beta"] = "repository is not registered"
    preview = preview_coordinated_merge(request)
    assert preview["members"][1]["blockers"] == ["repository is not registered"]
    assert preview["members"][0]["head"] == "a" * 40
    assert preview["members"][2]["head"] == "a" * 40


def test_preview_never_queries_a_repository_that_conflicts_with_registry(tmp_path: Path) -> None:
    """登记与客户端身份冲突时，不向错误仓库发送任何远端查询。"""
    request = _preview_request(tmp_path)
    request.clients["beta"].slug = "unapproved/other"
    preview = preview_coordinated_merge(request)
    assert preview["members"][1]["blockers"] == [
        "registered and local GitHub repository identities differ"
    ]
    assert request.clients["beta"].calls == []
    assert "head" in preview["members"][0]
    assert "head" in preview["members"][2]


def test_preview_rejects_invalid_repository_slug_before_remote_reads(tmp_path: Path) -> None:
    """不合法的仓库标识不能参与 GitHub API 路径构造。"""
    request = _preview_request(tmp_path)
    request.clients["beta"].slug = "../other"
    preview = preview_coordinated_merge(request)
    assert preview["members"][1]["blockers"] == ["GitHub repository identity is invalid"]
    assert request.clients["beta"].calls == []


def test_preview_requires_explicit_github_identity(tmp_path: Path) -> None:
    """注册路径不含 GitHub 身份时，不能从其他托管站点的 remote 猜测。"""
    request = _preview_request(tmp_path)
    beta = request.repositories["beta"]
    identity = replace(beta.config.repositories["beta"], github_repo=None)
    request.repositories["beta"] = replace(
        beta, config=replace(beta.config, repositories={"beta": identity})
    )
    request.clients["beta"].slug = None
    preview = preview_coordinated_merge(request)
    assert preview["members"][1]["blockers"] == ["explicit GitHub repository identity is missing"]
    assert request.clients["beta"].calls == []


def test_preview_can_bind_identity_from_registry_without_local_slug(tmp_path: Path) -> None:
    """本地未声明 slug 时，只能使用明确登记的 GitHub 身份。"""
    request = _preview_request(tmp_path)
    request.clients["beta"].slug = None
    preview = preview_coordinated_merge(request)
    assert preview["members"][1]["repository"] == "example/beta"
    assert preview["members"][1]["head"] == "a" * 40


def test_preview_stops_before_issue_read_on_remote_identity_mismatch(tmp_path: Path) -> None:
    """托管响应的仓库身份不同，不能继续读取 Issue 或评论。"""
    request = _preview_request(tmp_path)
    request.clients["beta"].remote_slug = "unapproved/other"
    preview = preview_coordinated_merge(request)
    assert (
        "remote repository or PR identity does not match the registered target"
        in preview["members"][1]["blockers"]
    )
    assert request.clients["beta"].calls == ["metadata"]


def test_metadata_adapter_stops_before_pr_query_on_repository_mismatch(tmp_path: Path) -> None:
    """真实 GitHub 客户端的仓库响应不符时，后续 PR 请求不能发出。"""
    from backend.infrastructure.github_client import GitHubCliClient

    command = ("gh", "api", "-X", "GET", "repos/example/alpha", "--hostname", "github.com")
    response = CommandResult(
        command,
        0,
        json.dumps({"full_name": "unapproved/other", "node_id": "repository-node"}),
        "",
    )
    process_runner = FakeProcessRunner({command: response})
    client = GitHubCliClient(tmp_path, CoordinatedMergeReadRunner(process_runner))
    client.bind_coordinated_repository("example/alpha")

    with pytest.raises(RuntimeError, match="unexpected repository identity"):
        client.get_coordinated_merge_metadata(2)
    assert process_runner.calls == [list(command)]


def test_preview_rejects_different_issue_number_before_using_its_labels(tmp_path: Path) -> None:
    """远端返回别的 Issue 时，不读 PR 或使用其授权标签。"""
    request = _preview_request(tmp_path)
    request.clients["beta"].reported_issue_number = 7
    preview = preview_coordinated_merge(request)
    assert "Issue identity does not match the requested target" in preview["members"][1]["blockers"]
    assert request.clients["beta"].calls == ["metadata", "issue"]


def test_local_stack_requires_actual_upstream_merge(tmp_path: Path) -> None:
    """开放上游 PR 不能充当正式合入；已合入时移除该阻塞。"""
    request = _preview_request(tmp_path)
    request.clients["beta"].issue_body = '<!-- kc:depends-on #4 mode="stack" -->'
    waiting = preview_coordinated_merge(request)
    assert "local stack upstream Issue #4 is not merged" in waiting["members"][1]["blockers"]
    request.clients["beta"].upstream_merged = True
    ready = preview_coordinated_merge(request)
    assert "local stack upstream Issue #4 is not merged" not in ready["members"][1]["blockers"]
    assert (
        "local stack upstream target and final source are not verified"
        in ready["members"][1]["blockers"]
    )


def test_preview_dependency_errors_do_not_log_member_or_remote_details(
    tmp_path: Path, monkeypatch, caplog
) -> None:
    """依赖查询失败时共享日志不暴露分支、仓库或远端错误。"""
    request = _preview_request(tmp_path)
    client = request.clients["beta"]
    client.issue_body = '<!-- kc:depends-on #403 mode="stack" -->'

    def failed_read(branch: str) -> None:
        raise RuntimeError(f"unavailable {branch} private-project")

    monkeypatch.setattr(client, "find_open_pr_by_head", failed_read)
    preview = preview_coordinated_merge(request)
    assert preview["members"][1]["blockers"]
    assert "Failed to query dependency branch (RuntimeError)" in caplog.text
    assert not any(value in caplog.text for value in ("beta", "403", "private-project", "issue-"))


def test_unavailable_hold_store_does_not_log_private_identity(monkeypatch, caplog) -> None:
    """控制表不可读仍保守阻塞，异常内容与计划身份不进入共享日志。"""
    from backend.core.use_cases import agent_runner_factory, agent_runner_issue_control

    def failed_store():
        raise OSError("private-project at /private/path")

    monkeypatch.setattr(agent_runner_factory, "create_console_store", failed_store)
    assert agent_runner_issue_control.autopilot_hold_blocks(
        repo_id="private-project", issue_number=403
    )
    assert "Issue run control store unavailable (OSError)" in caplog.text
    assert "Cannot read autopilot hold" in caplog.text
    assert not any(value in caplog.text for value in ("private-project", "/private/path", "403"))


def test_dependency_target_is_visible_and_changes_observation(tmp_path: Path) -> None:
    """不同的未满足同仓依赖必须产生可区分的阻塞和摘要。"""
    request = _preview_request(tmp_path)
    request.clients["beta"].issue_body = "<!-- kc:depends-on #4 -->"
    first = preview_coordinated_merge(request)
    request.clients["beta"].issue_body = "<!-- kc:depends-on #5 -->"
    second = preview_coordinated_merge(request)
    assert "dependency Issue #4: OPEN" in first["members"][1]["blockers"]
    assert "dependency Issue #5: OPEN" in second["members"][1]["blockers"]
    assert first["digest"] != second["digest"]


def test_plan_reports_internal_hard_dependency_order_and_cycle(tmp_path: Path) -> None:
    """计划内依赖必须拆组；环只标记真实成员，不把下游误认成环。"""
    request = _preview_request(tmp_path)
    request.clients[
        "alpha"
    ].issue_body = "<!-- kc:depends-on https://github.com/example/beta/issues/1 -->"
    request.clients[
        "beta"
    ].issue_body = "<!-- kc:depends-on https://github.com/example/alpha/issues/1 -->"
    request.clients[
        "gamma"
    ].issue_body = "<!-- kc:depends-on https://github.com/example/beta/issues/1 -->"

    preview = preview_coordinated_merge(request)
    assert (
        "plan member alpha depends on member beta; split the hard dependency"
        in preview["group_blockers"]
    )
    assert "plan order places alpha before its dependency beta" in preview["group_blockers"]
    assert (
        "plan member gamma depends on member beta; split the hard dependency"
        in preview["group_blockers"]
    )
    assert "dependency cycle detected among plan members: alpha, beta" in preview["group_blockers"]

    reversed_plan = replace(request.plan, members=tuple(reversed(request.plan.members)))
    reversed_preview = preview_coordinated_merge(replace(request, plan=reversed_plan))
    assert (
        "dependency cycle detected among plan members: beta, alpha"
        in reversed_preview["group_blockers"]
    )
    assert (
        "plan order places beta before its dependency alpha" in reversed_preview["group_blockers"]
    )


def test_plan_self_dependency_and_dependency_change_affect_observation(tmp_path: Path) -> None:
    """自环必须被拒绝；计划内目标变化必须改变只读观察摘要。"""
    request = _preview_request(tmp_path)
    request.clients["alpha"].issue_body = "<!-- kc:depends-on #1 -->"
    self_cycle = preview_coordinated_merge(request)
    assert "dependency cycle detected among plan members: alpha" in self_cycle["group_blockers"]
    assert (
        "plan member alpha depends on itself; correct the dependency"
        in self_cycle["group_blockers"]
    )
    assert not any(
        "alpha before its dependency alpha" in reason for reason in self_cycle["group_blockers"]
    )

    request.clients[
        "alpha"
    ].issue_body = "<!-- kc:depends-on https://github.com/example/beta/issues/1 -->"
    first = preview_coordinated_merge(request)
    request.clients[
        "alpha"
    ].issue_body = "<!-- kc:depends-on https://github.com/example/gamma/issues/1 -->"
    second = preview_coordinated_merge(request)
    assert first["digest"] != second["digest"]
    assert (
        "plan member alpha depends on member gamma; split the hard dependency"
        in second["group_blockers"]
    )


def test_plan_does_not_match_unverified_or_restricted_dependency_identity(tmp_path: Path) -> None:
    """身份未确认或不属于计划的依赖不可被推断或泄露为计划成员。"""
    request = _preview_request(tmp_path)
    request.clients["alpha"].issue_body = (
        "<!-- kc:depends-on https://github.com/example/beta/issues/1 "
        "https://github.com/private/secret/issues/17 -->"
    )
    request.clients["beta"].remote_slug = "different/repository"
    preview = preview_coordinated_merge(request)
    assert not any("depends on member beta" in blocker for blocker in preview["group_blockers"])
    assert "private/secret" not in json.dumps(preview)
    assert (
        "cross-repository dependency and final source are not verified in this preview"
        in preview["members"][0]["blockers"]
    )


def test_unrelated_pr_verifier_label_is_rejected(tmp_path: Path) -> None:
    """返回另一 PR 的 verifier 标签时，不把它当作当前 PR 的通过证据。"""
    request = _preview_request(tmp_path)
    request.clients["beta"].issue_body = "## Realistic Validation\n\n- [ ] rv-1: smoke\n"
    request.clients["beta"].reported_pr_issue_number = 9
    preview = preview_coordinated_merge(request)
    assert "PR verifier approval identity does not match" in preview["members"][1]["blockers"]


def test_prd_failure_preserves_observed_permission_blocker(tmp_path: Path, monkeypatch) -> None:
    """PRD 解析出错时，不能丢掉之前查明的权限阻塞和 head。"""
    request = _preview_request(tmp_path)
    request.clients["beta"].issue_body = "PRD path: `tasks/pending/example.md`"
    archive = tmp_path / "tasks/archive/example.md"
    archive.parent.mkdir(parents=True)
    archive.write_text("fixture", encoding="utf-8")
    monkeypatch.setattr(preview_module, "local_issue_worktree_paths", lambda *_: (tmp_path,))
    monkeypatch.setattr(preview_module, "resolve_prd_worktree_path", lambda *_: archive)
    show_command = (
        "git",
        "--no-lazy-fetch",
        "--no-replace-objects",
        "show",
        f"{'a' * 40}:tasks/archive/example.md",
    )
    request = replace(
        request,
        process_runner=FakeProcessRunner(
            {show_command: CommandResult(show_command, 0, "fixture", "")}
        ),
    )

    def raise_unreadable(_: str) -> None:
        raise OSError("unreadable")

    monkeypatch.setattr(preview_module, "parse_prd_checklist", raise_unreadable)
    preview = preview_coordinated_merge(request)
    blockers = preview["members"][1]["blockers"]
    assert "GitHub repository write role is absent or unknown" in blockers
    assert "PRD acceptance could not be inspected (OSError)" in blockers
    assert preview["members"][1]["head"] == "a" * 40


def test_prd_reference_cannot_escape_worktree(tmp_path: Path, monkeypatch) -> None:
    """未可信 Issue 中的 PRD 路径不得读取工作树外文件。"""
    request = _preview_request(tmp_path)
    request.clients["beta"].issue_body = "PRD path: `../private.md`"
    monkeypatch.setattr(preview_module, "local_issue_worktree_paths", lambda *_: (tmp_path,))

    def unsafe_resolver(*_args):
        raise AssertionError("unsafe PRD path reached file resolver")

    monkeypatch.setattr(preview_module, "resolve_prd_worktree_path", unsafe_resolver)
    preview = preview_coordinated_merge(request)
    assert "PRD acceptance could not be inspected (ValueError)" in preview["members"][1]["blockers"]


def test_cross_repository_dependency_does_not_run_final_delivery_gate(tmp_path: Path) -> None:
    """跨仓依赖预览保守标未知，不触发可能运行 Git hook 的发布检查。"""
    request = _preview_request(tmp_path)
    request.clients[
        "beta"
    ].issue_body = '<!-- kc:depends-on https://github.com/example/alpha/issues/4 mode="stack" -->'
    preview = preview_coordinated_merge(request)
    assert (
        "cross-repository dependency and final source are not verified in this preview"
        in preview["members"][1]["blockers"]
    )
    assert set(request.clients["beta"].calls) <= {"metadata", "issue", "pr", "comments", "files"}


def test_mixed_cross_repository_and_local_dependencies_both_block(tmp_path: Path) -> None:
    """跨仓依赖不可核实时，同仓未关闭前置也必须继续显示。"""
    request = _preview_request(tmp_path)
    request.clients[
        "beta"
    ].issue_body = "<!-- kc:depends-on #8 https://github.com/example/alpha/issues/4 -->"
    member = preview_coordinated_merge(request)["members"][1]
    assert (
        "cross-repository dependency and final source are not verified in this preview"
        in member["blockers"]
    )
    assert "dependency Issue #8: OPEN" in member["blockers"]


def test_preview_runner_pins_host_and_rejects_writes(tmp_path: Path) -> None:
    """仅允许固定 github.com 的 GET；不依赖 GH_HOST 或调用者传入的方法。"""
    process_runner = FakeProcessRunner()
    runner = CoordinatedMergeReadRunner(process_runner)
    runner.run(["gh", "api", "-X", "GET", "repos/example/alpha"], cwd=tmp_path)
    assert process_runner.calls[-1][-2:] == ["--hostname", "github.com"]
    for command in (
        ["gh", "api", "repos/example/alpha", "-X", "POST"],
        ["gh", "api", "repos/example/alpha", "-XPOST", "-XGET"],
        [
            "gh",
            "api",
            "repos/example/alpha",
            "--hostname",
            "other.invalid",
            "--hostname",
            "github.com",
        ],
        ["gh", "api", "https://other.invalid/secret"],
        ["gh", "api", "graphql", "--input", "-"],
        ["gh", "api", "graphql?query=mutation"],
        ["gh", "api", "/graphql?query=mutation"],
        ["gh", "api", "repos/example/alpha", "-H", "Host: other.invalid"],
        ["gh", "api", "repos/example/alpha", "--header=X-HTTP-Method-Override: POST"],
        ["gh", "api", "repos/example/alpha", "--verbose"],
        ["gh", "api", "repos/example/alpha", "-X", "GET", "-F", "data=@private"],
        ["gh", "api", "repos/example/alpha", "-X", "GET", "--field=data=@private"],
        ["gh", "api", "repos/example/alpha", "-f", "value=1"],
        ["gh", "pr", "merge", "2"],
        ["git", "fetch", "origin", "main"],
    ):
        with pytest.raises(ValueError):
            runner.run(command, cwd=tmp_path)
    assert len(process_runner.calls) == 1


def test_preview_retry_log_does_not_echo_private_remote_error(
    tmp_path: Path, monkeypatch, caplog
) -> None:
    """远端错误含私有目标时，真实重试日志只保留故障分类。"""
    from backend.infrastructure.github_client import GitHubCliClient

    command = [
        "gh",
        "api",
        "-X",
        "GET",
        "repos/acme/private-project/pulls/403",
        "--hostname",
        "github.com",
    ]
    failure = CommandResult(
        tuple(command), 1, "", "HTTP 500 Internal Server Error repos/acme/private-project/pulls/403"
    )
    process_runner = FakeProcessRunner({tuple(command): failure})
    client = GitHubCliClient(tmp_path, CoordinatedMergeReadRunner(process_runner))
    monkeypatch.setattr(
        "backend.infrastructure.github_client._retry_delay_for_attempt", lambda *_: 0
    )
    outcome = client._run_with_retry(command[:-2], cwd=tmp_path, check=False, attempts=2)
    assert outcome.return_code == 1
    assert "private-project" not in caplog.text
    assert "private-project" not in outcome.stderr
    assert "500 Internal Server Error" in outcome.stderr
    assert "403" not in outcome.stderr
    assert len(process_runner.calls) == 2


@pytest.mark.parametrize(
    ("diagnostic", "expected"),
    [
        ("HTTP 401 unauthorized /403", "HTTP 401 GitHub API access denied"),
        ("HTTP 403 forbidden /401", "HTTP 403 GitHub API access denied"),
        ("HTTP 503 Service Unavailable private-project", "HTTP 503 Service Unavailable"),
        ("connection timed out for private-project", "GitHub API connection timed out"),
        ("connection reset by peer private-project", "GitHub API temporary read failure"),
    ],
)
def test_preview_sanitizes_diagnostics_without_changing_failure_type(
    diagnostic: str, expected: str
) -> None:
    assert _safe_error(diagnostic) == expected


def test_human_preview_displays_literal_markup_in_plan(tmp_path: Path, monkeypatch) -> None:
    """人读预览不把计划中的分支名当成 Rich 标记。"""
    import backend.api.cli  # noqa: F401 - CLI 初始化需先注册模块别名。
    from backend.api.cli_parsed_commands import coordinated_merge as coordinated_cli

    plan_file = tmp_path / "plan.json"
    plan_file.write_text(
        json.dumps(
            {
                "members": [
                    {"repo_id": name, "issue": 1, "pr": 2, "base": "[/]"}
                    for name in ("alpha", "beta")
                ],
                "compatibility": "reviewed",
            }
        ),
        encoding="utf-8",
    )
    output = StringIO()
    monkeypatch.setattr(coordinated_cli, "console", Console(file=output, width=160))
    context = SimpleNamespace(
        parsed=SimpleNamespace(plan_file=str(plan_file)),
        runner_settings=SimpleNamespace(repositories={}),
        output_format="table",
        process_runner=FakeProcessRunner(),
    )
    assert coordinated_cli.run_coordinated_merge_plan(context) == 0
    assert output.getvalue().count("[/]") == 2


@pytest.mark.parametrize(
    "raw_plan",
    [
        {"members": [], "compatibility": "ok"},
        {
            "members": [{"repo_id": "alpha", "issue": True, "pr": 1, "base": "main"}] * 2,
            "compatibility": "ok",
        },
        {
            "members": [{"repo_id": "alpha", "issue": 1, "pr": 1, "base": "main"}] * 2,
            "compatibility": "ok",
        },
        {
            "members": [{"repo_id": "alpha", "issue": 1, "pr": 1, "base": "main"}] * 2,
            "compatibility": "",
        },
    ],
)
def test_invalid_plan_is_rejected_before_remote_reads(raw_plan: object) -> None:
    """成员不足、布尔编号、重复仓库和空兼容声明都不是有效计划。"""
    with pytest.raises(ValueError):
        parse_coordinated_plan(raw_plan)
