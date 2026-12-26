"""恢复计划只读事实与稳定标识回归。"""

from __future__ import annotations

from types import SimpleNamespace
from enum import StrEnum

from backend.core.use_cases.issue_recovery import build_recovery_plan


class _State(StrEnum):
    FAILED = "failed"
    RUNNING = "running"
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


def test_failed_step_is_reported_without_claiming_safe_replay() -> None:
    plan = build_recovery_plan(_Store(_run(), [_step()]), "demo", 41)

    assert plan["trusted_progress"] == "evidence"
    assert plan["action"] == "request_human"
    assert plan["safe"] is False
    assert plan["reason"] == "失败节点 evidence 尚无通用安全接续契约"


def test_unresolved_external_step_requires_reconciliation() -> None:
    plan = build_recovery_plan(_Store(_run(), [_step(state="needs_reconciliation")]), "demo", 41)

    assert plan["action"] == "reconcile"
    assert "外部操作" in str(plan["reason"])


def test_plan_id_changes_when_commit_changes() -> None:
    original_plan = build_recovery_plan(_Store(_run(commit="abc123"), [_step()]), "demo", 41)
    changed_plan = build_recovery_plan(_Store(_run(commit="def456"), [_step()]), "demo", 41)

    assert original_plan["plan_id"] != changed_plan["plan_id"]
