"""守护进程的本地复查不能因重复通知或新版本获得新额度。"""

from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from backend.core.use_cases import daemon_evidence_recovery as daemon
from backend.core.use_cases.recovery_evidence import daemon_allowance


@pytest.fixture
def continuation():
    """构造已在实现阶段耗尽修复次数的失败取证节点。"""
    root = SimpleNamespace(
        repository_id="repo",
        issue_number=42,
        run_id="delivery",
        frozen_definition=SimpleNamespace(run_budget=None),
    )
    step = SimpleNamespace(
        inputs={
            "recovery_attempt": 1,
            "max_recovery_attempts": 1,
            "local_recovery_contract": "local",
        },
        deadline=None,
    )
    return SimpleNamespace(root=root, child=root, step=step, resumes_evidence=True)


def test_budget_fails_closed(continuation):
    """降低上限、过期或无法计算剩余用量时均不授权。"""
    assert daemon._has_budget(continuation, 1)
    assert not daemon._has_budget(continuation, 0)
    continuation.step.deadline = "2001-01-01T00:00:00+00:00"
    assert not daemon._has_budget(continuation, 1)
    continuation.step.deadline = None
    continuation.root.frozen_definition.run_budget = SimpleNamespace(tokens=1)
    assert not daemon._has_budget(continuation, 1)


def test_allowance_identity(continuation):
    """原交付下修改证据或版本不会重置自动复查额度。"""
    key = daemon_allowance(continuation).operation_key
    continuation.step.inputs["head"] = "new"
    assert daemon_allowance(continuation).operation_key == key
    continuation.root.run_id = "another"
    assert daemon_allowance(continuation).operation_key != key


def test_prepare_checks_receipts_before_scheduling(monkeypatch, continuation):
    """已有回执、人工接管或不再安全时不占用执行槽。"""
    recovery = Mock()
    recovery.context.repo_id = "repo"
    attempt = daemon.DaemonEvidenceRecovery(recovery, 42)
    store = Mock()
    store.latest_issue_workflow.return_value = continuation.root
    ledger = Mock()
    monkeypatch.setattr(daemon.factory, "create_workflow_run_store", lambda: store)
    monkeypatch.setattr(daemon.factory, "create_runner_recovery_store", lambda: ledger)
    monkeypatch.setattr(daemon, "interrupted_delivery", lambda *_: continuation)
    authorize = Mock()
    monkeypatch.setattr(daemon.DaemonEvidenceRecovery, "authorize", authorize)
    plan = {"safe": False, "operation_key": "check", "run_id": "delivery", "plan_id": "verified"}
    diagnose = Mock(return_value=plan)
    monkeypatch.setattr(daemon, "build_recovery_plan", diagnose)
    assert attempt.prepare() is None
    authorize.assert_not_called()
    ledger.get_operation.return_value = None
    assert attempt.prepare() is None
    diagnose.assert_called_once()
    assert diagnose.call_args.args[-1].require_manifest
    plan["safe"] = True
    assert attempt.prepare().plan_id == "verified"
    authorize.side_effect = daemon.EvidenceRecoveryConflict("接管")
    assert attempt.prepare() is None
