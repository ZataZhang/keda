"""正式 Stack 来源的只读协调预览与漂移核对。"""

from __future__ import annotations

import os
import subprocess
from dataclasses import replace
from pathlib import Path

from backend.core.shared.models.cross_repo_candidate import (
    CANDIDATE_ISOLATION_VERSION,
    CandidateLease,
    CandidateReport,
)
from backend.core.shared.models.agent_runner import RepositoryRunContext
from backend.core.shared.interfaces.coordinated_merge_drafts import CoordinatedMergeDraft
from backend.core.use_cases.agent_runner_dependencies import parse_dependency_marker
from backend.core.use_cases import coordinated_merge_preview as preview_module
from backend.core.use_cases.coordinated_merge_preview import (
    CoordinatedMember,
    CoordinatedPlanInput,
    CoordinatedPreviewRequest,
    preview_coordinated_merge,
)
from backend.core.use_cases.coordinated_merge_sources import (
    PreviewStackContext,
    observe_preview_delivery,
)
from backend.core.use_cases.coordinated_merge_execution import (
    CoordinatedExecutionRequest,
    approve_coordinated_plan,
    execute_coordinated_plan,
    observe_preview_authority,
)
from backend.core.use_cases.cross_repo_candidate_store import CandidateStore
from backend.infrastructure.process_runner import SubprocessRunner
from tests.test_cross_repo_candidate import _app_config, _downstream_issue, _FakeDeliveryClient
from tests.test_coordinated_merge_preview import _ReadOnlyClient, _preview_request
from tests.test_coordinated_merge_execution import _Authority
import pytest


def _git(cwd: Path, *args: str, input_text: str | None = None) -> str:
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
    return subprocess.run(
        ["git", *args],
        cwd=cwd,
        env=environment,
        input=input_text,
        text=True,
        encoding="utf-8",
        capture_output=True,
        check=True,
    ).stdout.strip()


def test_final_stack_preview_uses_verified_tree_without_fetch(tmp_path: Path, monkeypatch) -> None:
    """正式报告与实际 Git 版本一致时放行，基线或上游漂移时关闭。"""
    monkeypatch.setenv("GIT_OPTIONAL_LOCKS", "0")
    upstream = tmp_path / "alpha.git"
    _git(tmp_path, "init", "--bare", str(upstream))
    tree = _git(upstream, "mktree", input_text="")
    ancestor = _git(upstream, "commit-tree", tree, input_text="ancestor\n")
    candidate = _git(upstream, "commit-tree", tree, "-p", ancestor, input_text="candidate\n")
    merged = _git(upstream, "commit-tree", tree, "-p", ancestor, input_text="merged\n")
    _git(upstream, "update-ref", "refs/heads/main", merged)

    worktree = tmp_path / "beta"
    worktree.mkdir()
    _git(worktree, "init")
    (worktree / ".git/info/exclude").write_text(".agent-runner/\n", encoding="utf-8")
    downstream_tree = _git(worktree, "mktree", input_text="")
    downstream_head = _git(worktree, "commit-tree", downstream_tree, input_text="downstream\n")
    _git(worktree, "update-ref", "refs/heads/main", downstream_head)
    _git(worktree, "symbolic-ref", "HEAD", "refs/heads/main")
    _git(worktree, "update-ref", "refs/remotes/origin/main", downstream_head)

    client = _FakeDeliveryClient(
        {"bare": upstream, "sha_a": ancestor, "sha_b": candidate, "sha_m": merged}, worktree
    )
    client.delivery_branch_tip = lambda node, branch: (
        _git(upstream, "rev-parse", f"refs/heads/{branch}") if node == "NODE_ALPHA" else None
    )
    client.merge_upstream(merged, candidate)
    issue = replace(_downstream_issue(client), labels=("agent/automated-review-passed",))
    client.downstream_issue = issue
    declaration = parse_dependency_marker(issue.body)
    assert declaration is not None
    run_dir = worktree / ".agent-runner/cross-repo-candidate/runs/1-fixture"
    lease = CandidateLease(
        lease_id="lease",
        issue_url=issue.url,
        issue_number=issue.number,
        branch="main",
        worktree_path=str(worktree.resolve()),
        source_node_id="NODE_ALPHA",
        source_slug="org/alpha",
        pr_number=51,
        base_branch="main",
        head_sha=merged,
        config_version="stack-cfg-v1",
        state="merged_final",
        generation=1,
        created_at="2026-01-01T00:00:00Z",
        merge_sha=merged,
        run_dir=str(run_dir),
    )
    report = CandidateReport(
        mode="final",
        status="final_verified",
        lease_id="lease",
        generation=1,
        head_sha=merged,
        merge_sha=merged,
        base_branch="main",
        config_version="stack-cfg-v1",
        base_head_sha=merged,
        verified_head_sha=downstream_head,
        verified_tree_sha=downstream_tree,
        created_at="2026-01-01T00:00:00Z",
        run_dir=str(run_dir),
        checks_passed=True,
        child_env=(
            ("KC_STACK_ISOLATION", CANDIDATE_ISOLATION_VERSION),
            ("HOME", str(run_dir / "home")),
            ("VIRTUAL_ENV", str(run_dir / "venv")),
        ),
    )
    store = CandidateStore()
    store.write_lease(worktree, lease)
    store.write_report(worktree, report, archive=False)
    real_runner = SubprocessRunner()
    commands = []

    class RecordingRunner:
        def run(self, command, **kwargs):
            commands.append(command)
            return real_runner.run(command, **kwargs)

    context = PreviewStackContext(
        worktree, RecordingRunner(), _app_config(), downstream_head, downstream_head
    )
    observed = observe_preview_delivery(declaration, client, issue, stack=context)
    assert observed.state == "verified" and observed.fingerprint
    assert all(command[:2] != ["git", "fetch"] for command in commands)
    assert _git(upstream, "rev-parse", "refs/heads/main") == merged
    store.write_report(worktree, replace(report, verified_tree_sha="f" * 40), archive=False)
    assert observe_preview_delivery(declaration, client, issue, stack=context).state == "unknown"
    store.write_report(worktree, replace(report, base_head_sha="invalid"), archive=False)
    original_branch_tip = client.delivery_branch_tip
    client.delivery_branch_tip = lambda _node, _branch: "invalid"
    assert observe_preview_delivery(declaration, client, issue, stack=context).state == "unknown"
    client.delivery_branch_tip = original_branch_tip
    store.write_report(worktree, report, archive=False)
    store.write_lease(worktree, replace(lease, source_node_id="NODE_OTHER"))
    assert observe_preview_delivery(declaration, client, issue, stack=context).state == "unknown"
    store.write_lease(worktree, replace(lease, issue_number=issue.number + 1))
    assert observe_preview_delivery(declaration, client, issue, stack=context).state == "unknown"
    store.write_lease(worktree, lease)
    store.write_report(worktree, replace(report, head_sha="e" * 40), archive=False)
    assert observe_preview_delivery(declaration, client, issue, stack=context).state == "unknown"
    store.write_report(worktree, report, archive=False)
    assert observe_preview_delivery(declaration, client, issue, stack=context).state == "verified"
    (worktree / "unverified.txt").write_text("unverified change\n", encoding="utf-8")
    assert observe_preview_delivery(declaration, client, issue, stack=context).state == "unknown"
    (worktree / "unverified.txt").unlink()
    assert observe_preview_delivery(declaration, client, issue, stack=context).state == "verified"
    misleading_dir = worktree / " node_modules"
    misleading_dir.mkdir()
    (misleading_dir / "unverified.txt").write_text("unverified\n", encoding="utf-8")
    assert observe_preview_delivery(declaration, client, issue, stack=context).state == "unknown"
    (misleading_dir / "unverified.txt").unlink()
    misleading_dir.rmdir()
    assert observe_preview_delivery(declaration, client, issue, stack=context).state == "verified"
    read_branch_tip = client.delivery_branch_tip
    branch_reads = 0

    def change_report_during_read(node, branch):
        nonlocal branch_reads
        branch_reads += 1
        if branch_reads == 2:
            store.write_report(worktree, replace(report, verified_tree_sha="e" * 40), archive=False)
        return read_branch_tip(node, branch)

    client.delivery_branch_tip = change_report_during_read
    assert observe_preview_delivery(declaration, client, issue, stack=context).state == "unknown"
    client.delivery_branch_tip = read_branch_tip
    store.write_report(worktree, report, archive=False)
    assert observe_preview_delivery(declaration, client, issue, stack=context).state == "verified"

    class PreviewClient(_ReadOnlyClient):
        delivery_sources = client.delivery_sources
        delivery_snapshot = client.delivery_snapshot
        delivery_branch_tip = staticmethod(client.delivery_branch_tip)

        def get_issue(self, number):
            return issue if number == issue.number else super().get_issue(number)

    preview_client = PreviewClient("org/beta")
    preview_client.head = preview_client.context_head = preview_client.base = downstream_head
    monkeypatch.setattr(preview_module, "local_issue_worktree_paths", lambda *_: (worktree,))
    monkeypatch.setattr(preview_module, "autopilot_hold_blocks", lambda **_: False)
    member = CoordinatedMember("beta", issue.number, 2, "main")
    repository = RepositoryRunContext("beta", "beta", worktree, _app_config())
    preview_request = CoordinatedPreviewRequest(
        CoordinatedPlanInput((member,), "Compatible intermediate versions."),
        {"beta": repository},
        {"beta": preview_client},
        process_runner=context.process_runner,
    )
    authority = _Authority()

    def refresh_preview():
        observed_preview = preview_coordinated_merge(preview_request)
        observed_preview["authority_preflight"] = observe_preview_authority(
            observed_preview, authority
        )
        return observed_preview

    preview = refresh_preview()
    assert preview["members"][0]["cross_repository_source"] == "verified"
    assert preview["members"][0]["source_fingerprint"] == observed.fingerprint
    assert not any("final source" in reason for reason in preview["members"][0]["blockers"])
    draft = CoordinatedMergeDraft(authority.plan_id, "draft", "", "", preview, ())
    execution = CoordinatedExecutionRequest(draft, refresh_preview, authority)
    assert approve_coordinated_plan(execution, preview["digest"])["state"] == "approved"
    assert (
        observe_preview_delivery(
            declaration, client, issue, stack=replace(context, expected_base="f" * 40)
        ).state
        == "unknown"
    )
    assert all("fetch" not in command and "ls-remote" not in command for command in commands)
    assert not (worktree / ".agent-runner/cross-repo-candidate/scratch").exists()
    advanced = _git(upstream, "commit-tree", tree, "-p", merged, input_text="advanced\n")
    _git(upstream, "update-ref", "refs/heads/main", advanced, merged)
    assert observe_preview_delivery(declaration, client, issue, stack=context).state == "unknown"
    with pytest.raises(ValueError, match="source_fingerprint"):
        execute_coordinated_plan(execution)
    assert not any(operation in {"acquire", "merge"} for operation, _ in authority.calls)


def test_local_stack_preview_checks_real_upstream_target_and_ancestry(
    tmp_path: Path, monkeypatch
) -> None:
    """本仓上游合入目标与两端 Git 祖先均核实后才允许继续。"""
    monkeypatch.setenv("GIT_OPTIONAL_LOCKS", "0")
    monkeypatch.setattr(preview_module, "autopilot_hold_blocks", lambda **_: False)
    repo = tmp_path / "beta"
    repo.mkdir()
    _git(repo, "init")
    tree = _git(repo, "mktree", input_text="")
    previous = _git(repo, "commit-tree", tree, input_text="before\n")
    merged = _git(repo, "commit-tree", tree, "-p", previous, input_text="merged\n")
    head = _git(repo, "commit-tree", tree, "-p", merged, input_text="downstream\n")

    class LocalStackClient(_ReadOnlyClient):
        upstream_target = "main"
        upstream_commit = merged
        upstream_head_node = "example/beta"
        ambiguous = False

        def get_coordinated_merge_metadata(self, pr_number):
            metadata = super().get_coordinated_merge_metadata(pr_number)
            if pr_number == 4:
                metadata.update(
                    state="closed",
                    merged=True,
                    merge_sha=self.upstream_commit,
                    base_branch=self.upstream_target,
                    base_sha=previous,
                    head_sha=merged,
                    head_repository_node_id=self.upstream_head_node,
                )
            return metadata

        def find_merged_pr_by_head(self, branch, *, require_success=False):
            return "https://github.com/example/beta/pull/4"

        def get_unique_coordinated_merged_pr(self, branch):
            if self.ambiguous:
                raise RuntimeError("ambiguous upstream")
            return "https://github.com/example/beta/pull/4"

    request = _preview_request(tmp_path)
    client = LocalStackClient("example/beta")
    client.issue_body = '<!-- kc:depends-on #4 mode="stack" -->'
    client.head = client.context_head = head
    client.base = merged
    request.clients["beta"] = client
    commands = []
    real_runner = SubprocessRunner()

    class RecordingRunner:
        def run(self, command, **kwargs):
            commands.append(command)
            return real_runner.run(command, **kwargs)

    request = replace(request, process_runner=RecordingRunner())
    ready = preview_coordinated_merge(request)
    beta = ready["members"][1]
    assert beta["local_stack_source"] == "verified" and beta["source_fingerprint"]
    assert not any("local stack" in reason for reason in beta["blockers"])
    assert commands and all("--no-lazy-fetch" in command for command in commands)
    with monkeypatch.context() as poisoned:
        poisoned.setenv("GIT_DIR", str(tmp_path / "wrong-repository"))
        assert preview_coordinated_merge(request)["members"][1]["local_stack_source"] == "verified"
    authority = _Authority()

    def refresh_local_preview():
        observed_preview = preview_coordinated_merge(request)
        observed_preview["authority_preflight"] = observe_preview_authority(
            observed_preview, authority
        )
        return observed_preview

    ready["authority_preflight"] = observe_preview_authority(ready, authority)
    draft = CoordinatedMergeDraft(authority.plan_id, "draft", "", "", ready, ())
    execution = CoordinatedExecutionRequest(draft, refresh_local_preview, authority)
    assert approve_coordinated_plan(execution, ready["digest"])["state"] == "approved"

    client.upstream_target = "other"
    moved = preview_coordinated_merge(request)["members"][1]
    assert moved["local_stack_source"] == "unmet"
    with pytest.raises(ValueError, match="source_fingerprint"):
        execute_coordinated_plan(execution)
    assert not any(operation in {"acquire", "merge"} for operation, _ in authority.calls)
    client.upstream_target = ""
    assert preview_coordinated_merge(request)["members"][1]["local_stack_source"] == "unknown"
    client.upstream_target = "main"
    client.ambiguous = True
    assert preview_coordinated_merge(request)["members"][1]["local_stack_source"] == "unknown"
    client.ambiguous = False
    client.upstream_head_node = "example/other"
    assert preview_coordinated_merge(request)["members"][1]["local_stack_source"] == "unknown"
    client.upstream_head_node = "example/beta"
    client.upstream_commit = "f" * 40
    unknown = preview_coordinated_merge(request)["members"][1]
    assert unknown["local_stack_source"] == "unknown"
    client.upstream_commit = merged
    unrelated = _git(repo, "commit-tree", tree, "-p", previous, input_text="unrelated\n")
    client.head = client.context_head = unrelated
    missing_source = preview_coordinated_merge(request)["members"][1]
    assert missing_source["local_stack_source"] == "unmet"
