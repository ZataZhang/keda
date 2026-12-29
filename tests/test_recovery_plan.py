"""恢复计划只读事实与稳定标识回归。"""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from enum import StrEnum

from backend.core.shared.models.agent_runner import AppConfig, CommandResult
from backend.core.use_cases.issue_recovery import RecoveryPlanRuntime, build_recovery_plan
from tests.conftest import FakeProcessRunner


class _State(StrEnum):
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    RUNNING = "running"
    PENDING = "pending"
    NEEDS_RECONCILIATION = "needs_reconciliation"


def _run(*, state: str = "failed", commit: str = "abc123") -> SimpleNamespace:
    return SimpleNamespace(
        run_id="run-1",
        repository_id="demo",
        issue_number=41,
        workflow_id="delivery",
        revision="r1",
        definition_digest="digest-1",
        current_commit=commit,
        state=_State(state),
    )


def _step(*, state: str = "failed", node_id: str = "evidence") -> SimpleNamespace:
    return SimpleNamespace(
        execution_id="exec-1",
        node_id=node_id,
        state=_State(state),
        result="failed",
        input_fingerprint="fingerprint-1",
    )


class _Store:
    def __init__(self, run: SimpleNamespace, steps: list[SimpleNamespace]) -> None:
        self.run = run
        self.steps = steps

    def latest_issue_workflow(self, repository_id: str, issue_number: int) -> SimpleNamespace:
        assert (repository_id, issue_number) == ("demo", 41)
        return self.run

    def list_executions(self, run_id: str) -> list[SimpleNamespace]:
        assert run_id == "run-1"
        return self.steps

    def list_attempts(self, run_id: str) -> list[SimpleNamespace]:
        assert run_id == "run-1"
        return getattr(self, "attempts", [])


def test_failed_step_is_reported_without_claiming_safe_replay() -> None:
    plan = build_recovery_plan(_Store(_run(), [_step()]), "demo", 41)

    assert plan["trusted_progress"] == "evidence"
    assert plan["action"] == "request_human"
    assert plan["safe"] is False
    assert plan["reason"] == "失败节点 evidence 尚无通用安全接续契约"
    assert plan["owner"] == "human"


def test_unresolved_external_step_requires_reconciliation() -> None:
    plan = build_recovery_plan(_Store(_run(), [_step(state="needs_reconciliation")]), "demo", 41)

    assert plan["action"] == "reconcile"
    assert "外部操作" in str(plan["reason"])
    assert plan["owner"] == "human"


def test_plan_id_changes_when_commit_changes() -> None:
    original_plan = build_recovery_plan(_Store(_run(commit="abc123"), [_step()]), "demo", 41)
    changed_plan = build_recovery_plan(_Store(_run(commit="def456"), [_step()]), "demo", 41)

    assert original_plan["plan_id"] != changed_plan["plan_id"]


def test_exhausted_supervision_budget_and_new_head_are_visible(tmp_path: Path) -> None:
    run = _run()
    run.workflow_id = "pr-supervision"
    run.trigger_inputs = {"pr_branch": "issue-41"}
    repair = _step(state="succeeded", node_id="repair")
    retried_repair = _step(state="pending", node_id="repair")
    retried_repair.execution_id = "repair-2"
    failed_supervisor = _step(state="failed", node_id="supervisor")
    store = _Store(run, [repair, retried_repair, failed_supervisor])
    store.attempts = [SimpleNamespace(execution_id="repair-2")]
    process_runner = FakeProcessRunner()
    worktree_list = (
        "git",
        "-C",
        str(tmp_path),
        "worktree",
        "list",
        "--porcelain",
    )
    process_runner.responses[worktree_list] = CommandResult(
        worktree_list,
        0,
        f"worktree {tmp_path}\nbranch refs/heads/issue-41\n",
        "",
    )
    process_runner.responses[("git", "rev-parse", "HEAD")] = CommandResult(
        ("git", "rev-parse", "HEAD"), 0, "abc123", ""
    )
    config = AppConfig()
    config = replace(
        config,
        post_pr_supervisor=replace(config.post_pr_supervisor, max_repair_attempts=2),
    )
    runtime = RecoveryPlanRuntime(tmp_path, process_runner, config)

    plan = build_recovery_plan(store, "demo", 41, runtime)

    assert plan["action"] == "request_human"
    assert plan["remaining_budget"] == {"used": 2, "limit": 2, "remaining": 0}
    assert "监督修复额度已耗尽" in str(plan["reason"])
    assert plan["owner"] == "human"

    process_runner.responses[("git", "rev-parse", "HEAD")] = CommandResult(
        ("git", "rev-parse", "HEAD"), 0, "def456", ""
    )
    changed = build_recovery_plan(store, "demo", 41, runtime)

    assert changed["plan_id"] != plan["plan_id"]
    assert changed["recorded_commit"] == "abc123"
    assert changed["current_commit"] == "def456"
    assert "监督修复额度已耗尽" in str(changed["reason"])
    assert "旧结果失效" in str(changed["reason"])


def test_recovery_is_bound_to_capability_not_node_name():
    """同一受信能力可复用，改名不能把任意命令或 Agent 变成安全工具。"""
    from backend.core.shared.models.workflow import WorkflowNodeKind
    from backend.core.use_cases.agent_runner_factory import load_delivery_steps
    from backend.core.use_cases.workflow_bound_steps import _delivery_capabilities
    from backend.core.use_cases.workflow_recovery_policy import (
        local_recovery_policy,
        recovery_policy_for_step,
    )

    graph = load_delivery_steps("commit")
    evidence = next(node for node in graph.nodes if node.capability == "delivery.evidence")
    declared = _delivery_capabilities(graph)[evidence.capability].local_recovery
    assert declared and declared.allows_local_replay
    renamed = evidence.model_copy(update={"id": "collect-artifacts"})
    alternative = graph.model_copy(update={"nodes": (renamed,)})
    assert recovery_policy_for_step(alternative, renamed.id) == declared
    assert recovery_policy_for_step(alternative, evidence.id) is None
    for override in (
        {"capability": "tool.command"},
        {"kind": WorkflowNodeKind.AGENT},
        {"parameters": {"safe": True}},
        {"inputs": {"argv": ["git", "push"]}},
    ):
        assert local_recovery_policy(evidence.model_copy(update=override)) is None
    for flag in ("writes_source", "writes_remote", "calls_model"):
        assert not declared.model_copy(update={flag: True}).allows_local_replay


def test_unknown_comment_and_newer_pr_do_not_replay(tmp_path, monkeypatch):
    """认领回执不明时并列展示同分支 PR 与本地差异，不激活送审或补发。"""
    from backend.core.use_cases import issue_recovery

    run = _run(state="needs_reconciliation", commit=None)
    run.trigger_inputs = {"url": "https://github.com/sample/demo/issues/41"}
    store = _Store(run, [_step(state="needs_reconciliation", node_id="claim")])
    store.attempts = [
        SimpleNamespace(
            execution_id="exec-1",
            error_summary="GitHub write outcome remains unknown after read-only reconciliation",
        )
    ]
    monkeypatch.setattr(
        issue_recovery, "_run_workspace", lambda *args, **kwargs: (tmp_path, "local", "checksum")
    )
    client = SimpleNamespace(
        get_pull_request_context=lambda branch, **kwargs: SimpleNamespace(
            number=291, branch=branch, head_sha="remote"
        )
    )
    plan = build_recovery_plan(
        store, "demo", 41, RecoveryPlanRuntime(tmp_path, FakeProcessRunner(), AppConfig(), client)
    )
    assert plan["action"] == "reconcile" and not plan["safe"]
    assert plan["remote_commit"] == "remote" and plan["observed_commit"] == "local"
    assert "回执未知" in plan["reason"] and "#291" in plan["reason"]
