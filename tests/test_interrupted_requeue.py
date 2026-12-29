"""失联认领重新排队时，直发主图与提交子图必须共同释放。"""

import socket
from types import SimpleNamespace
from dataclasses import replace

import pytest

from backend.core.shared.models.agent_runner import CommandResult
from backend.core.shared.models.publish_stage import PublishStage
from backend.core.use_cases import agent_runner_factory as factory
from backend.core.use_cases import agent_runner_reconcile as reconcile
from backend.core.use_cases.agent_runner_direct_pr_round import (
    DirectPrPublicationCandidate,
    prepare_direct_pr_publication,
    save_direct_pr_selection,
)
from backend.core.use_cases.agent_runner_reclaim import format_claim_marker
from backend.core.use_cases.delivery_continuation import interrupted_delivery
from backend.core.use_cases.issue_workspace import bind_issue_workspace
from backend.infrastructure.persistence.runner_recovery_store import SqliteRunnerRecoveryStore
from tests.support.agent_runner import init_git_repo, run_git, create_commit
from backend.core.use_cases.agent_runner_claim_lease import with_claim_lease
from tests.test_agent_runner_reconcile import DEAD_PID, OLD_CLAIM_START
from tests.test_delivery_continuation import interrupt_commit, scan, setup_delivery


@pytest.mark.parametrize(
    "case",
    [
        "clean",
        "dirty",
        "head",
        "claim",
        "busy",
        "published",
        "normal",
        "round",
        "live",
        "unresolved",
        "git",
    ],
)
def test_requeue_interrupted_implementation(tmp_path, monkeypatch, case):
    """回放两层图断电、后台扫描、认领对账和看板读回。"""
    store, request = setup_delivery(tmp_path, monkeypatch)
    github = request.github_client
    stage = PublishStage.NORMAL if case == "normal" else PublishStage.DIRECT
    request = replace(request, publish_stage=stage)
    ledger = SqliteRunnerRecoveryStore(tmp_path / "history.db")
    monkeypatch.setattr(factory, "create_runner_recovery_store", lambda: ledger)
    path = tmp_path / "checkout"
    path.mkdir()
    if case == "git":
        init_git_repo(path)
        run_git(path, "branch", "-M", request.expected_branch)
        (path / ".gitignore").write_text(".agent-runner/\n.iar/\n", encoding="utf-8")
        run_git(path, "add", ".gitignore")
        head = create_commit(path, "initial")
        request = replace(request, before_sha=head, process_runner=factory.create_process_runner())
    else:
        (path / ".git").mkdir()
    request = replace(request, worktree_path=path)
    monkeypatch.setattr(reconcile, "_find_worktree_path_for_issue", lambda *_: path)
    bind_issue_workspace(path, request.issue, path, branch=request.expected_branch)
    interrupt_commit(request, "fresh")
    assert not scan(request)
    root = store.latest_issue_workflow("repo", 42)
    pair = interrupted_delivery(store, root)
    assert pair and pair.step.inputs["publish_stage"] == stage
    github.set_issue_labels(42, ("agent/running", "direct-pr"))
    claim_id = "other" if case == "claim" else root.run_id
    marker = format_claim_marker(
        socket.gethostname(), DEAD_PID, started_at=OLD_CLAIM_START, agent="codex"
    )
    marker += f'\n<!-- kc:claim-session run="workflow:{claim_id}" -->'
    if case == "git":
        marker = with_claim_lease(
            marker, machine_id="local", ttl_seconds=600, renewed_at=OLD_CLAIM_START
        )
        stopped = SimpleNamespace(
            repo_id="repo",
            pid=DEAD_PID,
            kind="daemon",
            status="stopped",
            started_at=OLD_CLAIM_START.isoformat(),
            stopped_at=OLD_CLAIM_START.isoformat(),
        )
        monkeypatch.setattr(
            factory,
            "create_process_supervisor",
            lambda: SimpleNamespace(list_processes=lambda: [stopped]),
        )
    github.comment_issue(42, marker)
    comment_id = github.list_issue_comment_entries(42)[-1][0]
    if stage == PublishStage.DIRECT:
        save_direct_pr_selection(
            github,
            request.issue,
            "direct-pr",
            claim_comment_id=comment_id + 1 if case == "round" else comment_id,
        )
    if case == "unresolved":
        monkeypatch.setattr(
            ledger,
            "list_unresolved_operations",
            lambda key: [object()] if "example/repo" in key else [],
        )
    if case == "published":
        prepare_direct_pr_publication(
            github, request.issue, DirectPrPublicationCandidate("issue-42", "a" * 40)
        )
    if case == "busy":
        assert store.claim_run(pair.child.run_id)
    if case in {"dirty", "head"}:
        command = (
            ("git", "status", "--porcelain") if case == "dirty" else ("git", "rev-parse", "HEAD")
        )
        request.process_runner.responses[command] = CommandResult(
            command, 0, " M file" if case == "dirty" else "b" * 40, ""
        )
    reconcile.reconcile_stale_attempts(
        repo_path=tmp_path,
        config=request.config,
        github_client=github,
        process_runner=request.process_runner,
        repo_id="repo",
        issue_number=42,
        pid_alive=lambda _: case == "live",
        ttl_seconds=60,
        machine_id="local",
    )
    ready = case in {"clean", "normal", "git"}
    assert ("agent/ready" in github.get_issue(42).labels) == ready
    assert (
        any("Stale Attempt Reconciled" in body for body in github.list_issue_comments(42)) == ready
    )
    expected = "cancelled" if case in {"clean", "git"} else "needs_reconciliation"
    for run in (root, pair.child):
        assert store.get_run(run.run_id).state == expected
        assert store.list_attempts(run.run_id)[-1].state == "unknown"
    assert bool(factory.create_console_store().latest_issue_reconciliations([("repo", 42)])) == (
        expected != "cancelled"
    )
    if case == "git":
        assert "managed_stop" in github.list_issue_comments(42)[-1]
    if expected == "cancelled":
        assert not store.list_active_runs("repo")


def test_changed_child_rolls_back_parent_retirement(tmp_path, monkeypatch):
    """第二个节点快照过期时，独立连接仍能看到原来的两个运行。"""
    store, request = setup_delivery(tmp_path, monkeypatch)
    interrupt_commit(request, "fresh")
    assert not scan(request)
    root = store.latest_issue_workflow("repo", 42)
    pair = interrupted_delivery(store, root)
    assert pair
    with pytest.raises(RuntimeError, match="失联节点已变化"):
        store.retire_interrupted_steps(
            [pair.entry, pair.step.model_copy(update={"updated_at": "stale"})]
        )
    reopened = factory.create_workflow_run_store()
    assert reopened.get_run(root.run_id) == root
    assert reopened.get_run(pair.child.run_id) == pair.child
    assert interrupted_delivery(reopened, root) == pair
