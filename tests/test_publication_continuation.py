"""发布中断通过真实 SQLite、调度扫描及原交付入口接续，隔离远端和模型。"""

from datetime import datetime, timezone
from types import SimpleNamespace

import pytest

from backend.core.shared.models.agent_runner import AgentCommitResult, CommandResult
from backend.core.use_cases import agent_review, agent_runner_reconcile, delivery_requeue
from backend.core.use_cases import agent_runner_publication as publication
from backend.core.use_cases.agent_runner_output_routing import _OutputRoutedProcessRunner
from backend.core.use_cases.agent_runner_reclaim import format_claim_marker
from backend.core.use_cases.agent_runner_session_store import (
    AgentSessionScope,
    save_agent_session_record,
)
from backend.core.use_cases.delivery_continuation import interrupted_delivery
from backend.core.use_cases.delivery_node_record import record_delivery_outputs
from backend.core.use_cases.workflow_bound_steps import DeliveryTarget, run_bound_steps
from backend.core.use_cases.workflow_execution import WorkflowOutcomeUnknownError
from backend.core.use_cases.workflow_recovery_policy import interruption_policy
from tests.test_delivery_continuation import PowerLoss, dispatch, scan, setup_delivery


@pytest.fixture
def interrupted(tmp_path, monkeypatch):
    """让提交图和推送真实收敛，在审核请求返回前模拟进程丢失。"""
    store, request = setup_delivery(tmp_path, monkeypatch)
    client = request.github_client
    client.recovery_store = SimpleNamespace(list_unresolved_operations=lambda key: [])
    client.set_pr_context(
        request.expected_branch,
        SimpleNamespace(
            branch=request.expected_branch, head_sha=request.before_sha, number=51, is_draft=True
        ),
    )

    def passed(**kwargs):
        return "passed"

    def verify(**kwargs):
        record_delivery_outputs(commit_sha=request.before_sha)
        return AgentCommitResult([], [])

    def implement():
        steps = dict.fromkeys(
            ("prepare", "implement", "check", "prd", "evidence", "commit", "repair"), passed
        )
        run_bound_steps("commit", {**steps, "verifier": verify}, request=request)
        return "passed"

    original_run = request.process_runner.run

    def stop(command, *, cwd, session_observer=None):
        if not session_observer:
            return original_run(command, cwd=cwd)
        session_observer("original-review")
        raise PowerLoss()

    def publish():
        publication._finish_implementation_publication(
            issue=request.issue,
            worktree_path=tmp_path,
            config=request.config,
            selected_agent=request.selected_agent,
            github_client=client,
            process_runner=_OutputRoutedProcessRunner(request.process_runner, lambda text: None),
            expected_branch=request.expected_branch,
            commit_result=AgentCommitResult([], []),
            repo_id="repo",
        )
        pytest.fail("审核中断后不能发布")

    with monkeypatch.context() as initial, pytest.raises(PowerLoss):
        initial.setattr(publication, "_push_changes_with_recovery_context", lambda req: None)
        initial.setattr(request.process_runner, "run", stop)
        run_bound_steps(
            "delivery",
            {
                **dict.fromkeys(("claim", "prepare", "reuse", "existing"), passed),
                "implement": implement,
                "publish": publish,
            },
            request=DeliveryTarget(request.issue, tmp_path, "repo"),
        )
    assert scan(request) == set()
    root = store.latest_issue_workflow("repo", 42)
    pair = interrupted_delivery(store, root)
    assert pair and pair.resumes_publication
    return store, request, pair


def test_resume_review_on_original_activation(interrupted, monkeypatch):
    """只接续原审核会话，再沿原图复验和交接，不重发推送或评论。"""
    store, request, pair = interrupted
    from backend.core.use_cases.issue_recovery import build_recovery_plan

    plan = build_recovery_plan(store, "repo", 42)
    assert plan["trusted_progress"] == "review" and not plan["safe"]
    assert plan["history"][-1]["execution_id"] == pair.step.execution_id
    assert "original-review" not in str(plan)
    pending_patch = request.worktree_path / "pending-review.patch"
    pending_patch.write_text("审核中的修改", encoding="utf-8")
    command = ("git", "ls-files", "--others", "--exclude-standard", "--full-name", "-z")
    request.process_runner.responses[command] = CommandResult(
        command, 0, pending_patch.name + "\0", ""
    )
    calls = []

    def review(*args, **kwargs):
        assert pending_patch.read_text(encoding="utf-8") == "审核中的修改"
        assert kwargs["require_same_session"]
        calls.append(kwargs["resume_session_id"])
        return CommandResult(
            ("codex",), 0, '{"verdict":"approved","summary":"ok","findings":[]}', ""
        )

    def verify(req):
        assert req.verification_request.verified_sha is None
        calls.append("verify")
        return SimpleNamespace(
            pr_url="https://github.com/example/repo/pull/51", branch=request.expected_branch
        )

    monkeypatch.setattr(agent_review, "run_agent_with_prompt_resilient", review)
    monkeypatch.setattr(publication, "_verify_and_create_draft_pr_with_takeover_handoff", verify)
    monkeypatch.setattr(
        publication, "_publish_verified_pr", lambda pr: calls.append("publish") or True
    )
    monkeypatch.setattr(
        publication, "_handoff_published_pr", lambda *a, **kw: calls.append("handoff")
    )
    monkeypatch.setattr(
        publication, "_push_changes_with_recovery_context", lambda req: pytest.fail("重复推送")
    )
    assert dispatch(request) == "codex"
    assert calls == ["original-review", "verify", "publish", "handoff"]
    assert len(store.list_runs()) == 3
    for step in [pair.entry, pair.step]:
        assert store.get_run(step.run_id).state == "succeeded"
        assert [
            a.state for a in store.list_attempts(step.run_id) if a.execution_id == step.execution_id
        ] == ["unknown", "succeeded"]
    assert [s.node_id for s in store.list_executions(pair.child.run_id)] == [
        "push",
        "review",
        "final_verify",
        "publish",
    ]


@pytest.mark.parametrize("change", ["sha", "not_draft", "wrong_session", "write", "local"])
def test_reject_unconfirmed_publication(interrupted, change):
    """没有同版草稿、原审核会话或存在待决写入时，保留现场。"""
    store, request, pair = interrupted
    client = request.github_client
    pr = client.get_pull_request_context(request.expected_branch)
    if change == "sha":
        pr.head_sha = "b" * 40
    elif change == "not_draft":
        pr.is_draft = False
    elif change == "wrong_session":
        save_agent_session_record(
            request.worktree_path,
            agent_name="codex",
            session_id="another",
            scope=AgentSessionScope(43, "review"),
        )
    elif change == "write":
        client.recovery_store.list_unresolved_operations = lambda key: ["pending"]
    else:
        command = ("git", "rev-parse", "HEAD")
        request.process_runner.responses[command] = CommandResult(command, 0, "b" * 40, "")
    with pytest.raises(WorkflowOutcomeUnknownError):
        dispatch(request)
    assert store.get_run(pair.child.run_id) == pair.child
    assert store.get_run(pair.root.run_id) == pair.root


def test_contract_is_capability_bound(interrupted):
    """同名节点替换成写入能力时不得沿用审核的授权。"""
    _, _, pair = interrupted
    graph = pair.child.frozen_definition
    assert interruption_policy(graph, "review").strategy == "resume"
    for capability, expected in [("delivery.push", "reconcile"), ("delivery.unknown", "manual")]:
        nodes = [
            n.model_copy(update={"capability": capability}) if n.id == "review" else n
            for n in graph.nodes
        ]
        policy = interruption_policy(graph.model_copy(update={"nodes": nodes}), "review")
        assert policy.strategy == expected and not policy.can_continue


@pytest.mark.parametrize("changed", [False, True])
def test_stale_claim_rechecks_draft_before_requeue(interrupted, monkeypatch, changed):
    """模拟后台失联对账，不能把已换提交的草稿排回普通队列。"""
    _, request, pair = interrupted
    client = request.github_client
    path = request.worktree_path
    (path / ".git").mkdir(exist_ok=True)
    monkeypatch.setattr(agent_runner_reconcile, "_find_worktree_path_for_issue", lambda *args: path)
    monkeypatch.setattr(
        delivery_requeue, "resolve_issue_branch", lambda *args, **kw: request.expected_branch
    )
    client.set_issue_labels(42, ("agent/running",))
    client.comment_issue(
        42,
        format_claim_marker("host", 777, started_at=datetime.now(timezone.utc), agent="codex")
        + f'\n<!-- kc:claim-session run="workflow:{pair.root.run_id}" -->',
    )
    if changed:
        client.get_pull_request_context(request.expected_branch).head_sha = "b" * 40
    outcomes = agent_runner_reconcile.reconcile_stale_attempts(
        repo_path=path,
        config=request.config,
        github_client=client,
        process_runner=request.process_runner,
        host="host",
        pid_alive=lambda pid: False,
        repo_id="repo",
        issue_number=42,
    )
    if changed:
        assert not outcomes
        assert "agent/running" in client.get_issue(42).labels
    else:
        assert outcomes and outcomes[0].disposition.value == "resume-session"
        assert "agent/ready" in client.get_issue(42).labels


def test_claim_cannot_replace_draft(interrupted, monkeypatch):
    """重新认领期间同提交的草稿编号变化也必须停止。"""
    store, request, pair = interrupted
    client = request.github_client
    original_query = client.get_pull_request_context

    def query(branch, **kwargs):
        pr = original_query(branch, **kwargs)
        pr.number += 1
        return pr

    monkeypatch.setattr(client, "get_pull_request_context", query)
    with pytest.raises(WorkflowOutcomeUnknownError, match="认领期间"):
        dispatch(request)
    assert store.get_run(pair.child.run_id) == pair.child


@pytest.mark.parametrize("missing", [True, False])
def test_session_proof_must_belong_to_last_attempt(interrupted, monkeypatch, missing):
    """旧版本无会话或只保留上次尝试的会话时，调度器不得重放审核。"""
    store, _, pair = interrupted
    original = store.list_executions

    def executions(run_id):
        records = original(run_id)
        if run_id != pair.child.run_id:
            return records
        checkpoint = dict(pair.step.checkpoint)
        if missing:
            checkpoint.pop("live_session")
        else:
            checkpoint["live_session"] = {"attempt_id": "older", "session_id": "original-review"}
        return [*records[:-1], pair.step.model_copy(update={"checkpoint": checkpoint})]

    monkeypatch.setattr(store, "list_executions", executions)
    assert interrupted_delivery(store, pair.root) is None


def test_review_session_reaches_daemon_before_process_exit(tmp_path):
    """进程退出前必须收到分块会话事件，退出时不能重复通知。"""
    import sys
    from backend.infrastructure.process_runner import SubprocessRunner

    observed = []

    def notify(session_id):
        observed.append(session_id)
        (tmp_path / "receipt").touch()

    script = """
import time, pathlib
print('{"type":"thread.started","thread_id":"original-', end="", flush=True)
time.sleep(0.05)
print('review"}',flush=True)
for _ in range(250):
    if pathlib.Path("receipt").exists():
        break
    time.sleep(0.02)
else:
    raise SystemExit(8)
"""
    runner = _OutputRoutedProcessRunner(SubprocessRunner(), lambda line: None)
    result = runner.run(
        [sys.executable, "-c", script],
        cwd=tmp_path,
        timeout=10,
        input_text="review",
        session_observer=notify,
        output_protocol="codex-json-lines",
    )
    assert result.session_id == "original-review"
    assert observed == ["original-review"]
