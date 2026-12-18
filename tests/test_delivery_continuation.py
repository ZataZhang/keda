"""内置主图、提交子图和原激活的跨调度恢复。"""

from types import SimpleNamespace

import pytest
import multiprocessing
import os

from backend.core.shared.models.agent_runner import AgentCommitResult, AppConfig, CommandResult
from backend.core.use_cases import (
    agent_runner_factory as factory,
)
from backend.core.use_cases import (
    agent_runner_issue_handlers as handlers,
)
from backend.core.use_cases import (
    run_agent_execution_loop as loop,
)
from backend.core.use_cases import (
    run_verifier_agent,
)
from backend.core.use_cases.agent_execution_request import AgentExecutionRequest
from backend.core.use_cases.agent_runner_session_store import (
    AgentSessionScope,
    save_agent_session_record,
)
from backend.core.use_cases.delivery_continuation import interrupted_delivery
from backend.core.use_cases.run_agent_repositories_once import process_resumable_workflows
from backend.core.use_cases.workflow_bound_steps import (
    DeliveryTarget,
    checkpoint_verifier,
    run_bound_steps,
)
from backend.core.use_cases.workflow_execution import WorkflowOutcomeUnknownError
from backend.infrastructure.persistence.console_store import SqliteConsoleStore
from backend.infrastructure.persistence.console_store_workflows import SqliteWorkflowRunStore
from tests.conftest import FakeGitHubClient, FakeProcessRunner


class PowerLoss(BaseException):
    """模拟来不及写回节点结果的进程退出。"""


def setup_delivery(tmp_path, monkeypatch):
    """真实 SQLite 持久层，隔离平台与外部进程。"""
    database = tmp_path / "history.db"
    history = SqliteConsoleStore(database)
    store = SqliteWorkflowRunStore(database)
    monkeypatch.setattr(factory, "create_console_store", lambda: history)
    monkeypatch.setattr(factory, "create_workflow_run_store", lambda: store)
    monkeypatch.setattr(handlers, "assert_run_gate", lambda *args, **kwargs: None)
    monkeypatch.setattr(handlers, "_find_worktree_path_for_issue", lambda *args: tmp_path)
    monkeypatch.setattr(handlers, "resolve_issue_branch", lambda *args, **kwargs: "issue-42")
    github = FakeGitHubClient()
    github.set_issue_labels(42, ("agent/ready",))
    config = AppConfig()
    runner = FakeProcessRunner()
    for command, stdout in [
        (("git", "branch", "--show-current"), "issue-42"),
        (("git", "rev-parse", "HEAD"), "a" * 40),
        (("git", "status", "--porcelain"), ""),
    ]:
        runner.responses[command] = CommandResult(command, 0, stdout, "")
    issue = github.get_issue(42)
    request = AgentExecutionRequest(
        "codex", issue, tmp_path, config, runner, "a" * 40, "issue-42", github, repo_id="repo"
    )
    return store, request


@pytest.fixture
def delivery(tmp_path, monkeypatch):
    return setup_delivery(tmp_path, monkeypatch)


def interrupt_commit(
    request: AgentExecutionRequest, phase: str, *, terminate: bool = False
) -> None:
    """真实阶段图在指定节点断电，留下两层在途调用。"""

    def passed(**kwargs):
        return "passed"

    def stop(**kwargs):
        if phase == "implement":
            save_agent_session_record(
                request.worktree_path,
                agent_name="codex",
                session_id="resume-id",
                scope=AgentSessionScope(42),
            )
        if phase == "verifier":
            checkpoint_verifier()
        if terminate:
            os._exit(27)
        raise PowerLoss()

    def submit():
        stages = dict.fromkeys(
            ("prepare", "implement", "check", "prd", "evidence", "commit", "verifier"), passed
        )
        stages[phase] = stop
        run_bound_steps(
            "commit",
            stages,
            request=request,
            stage_inputs=lambda node: {
                "reexecute_evidence": request.config.validation.reexecute_commands,
                "independent_review": True,
                "publish_stage": "normal",
                "recovery_attempt": 0,
                "max_recovery_attempts": 5,
                "commit_sha": request.before_sha if node == "verifier" else None,
            },
        )
        pytest.fail("断电不应返回")

    with pytest.raises(PowerLoss):
        run_bound_steps(
            "delivery",
            dict(
                claim=passed,
                prepare=passed,
                reuse=passed,
                implement=submit,
                existing=passed,
                publish=passed,
            ),
            request=DeliveryTarget(request.issue, request.worktree_path, "repo"),
        )


def scan(request):
    return process_resumable_workflows(
        context=SimpleNamespace(
            repo_id="repo", repo_path=request.worktree_path, config=request.config
        ),
        github_client=request.github_client,
        process_runner=request.process_runner,
        content_generator=None,
    )


def dispatch(request):
    return handlers.run_delivery_graph(
        issue=request.github_client.get_issue(42),
        repo_path=request.worktree_path,
        config=request.config,
        agent="codex",
        github_client=request.github_client,
        process_runner=request.process_runner,
        repo_id="repo",
    )


@pytest.mark.parametrize("phase", ["implement", "check", "verifier"])
def test_delivery_continues_same_activation(delivery, monkeypatch, phase):
    """保留父子图、节点和尝试历史；禁止从已完成的入口重新执行。"""
    store, request = delivery
    interrupt_commit(request, phase)
    assert scan(request) == set()
    root = store.latest_issue_workflow("repo", 42)
    resume = interrupted_delivery(store, root)
    assert resume and resume.step.node_id == phase
    before = store.list_executions(resume.child.run_id)
    calls = []

    def forbidden(*args, **kwargs):
        pytest.fail("不能重放准备、复用或已完成的验证前发布")

    monkeypatch.setattr(handlers, "create_or_reuse_worktree", forbidden)
    monkeypatch.setattr(handlers, "_reuse_existing_local_commit", forbidden)
    monkeypatch.setattr(handlers, "publish_draft_pr_before_verifier", forbidden)
    monkeypatch.setattr(
        handlers, "_publish_delivery", lambda *a, **kw: calls.append("publish") or "passed"
    )
    if phase == "verifier":
        monkeypatch.setattr(
            run_verifier_agent, "run_verifier_gate", lambda *a, **kw: calls.append("verifier")
        )
    else:
        original = loop.bind_commit_steps

        def bind(resumed):
            stages, inputs = original(resumed)
            if phase == "implement":
                assert resumed.resume_session_id == "resume-id"

            def complete(**kwargs):
                calls.append(phase)
                return AgentCommitResult([], [])

            stages[phase] = complete
            return stages, inputs

        monkeypatch.setattr(loop, "bind_commit_steps", bind)
    assert dispatch(request) == "codex"
    assert calls == [phase, "publish"]
    timeline = factory.create_console_store().workflow_steps("repo", 42, root.run_id)
    attempts_on_screen = [
        row for row in timeline if row["execution_id"] == resume.step.execution_id
    ]
    assert [row["state"] for row in attempts_on_screen] == ["interrupted", "succeeded"]
    assert len({row["attempt_id"] for row in attempts_on_screen}) == 2
    assert len(store.list_runs()) == 2
    assert store.get_run(root.run_id).state == "succeeded"
    assert store.get_run(resume.child.run_id).state == "succeeded"
    for step in [resume.entry, resume.step]:
        attempts = [
            a for a in store.list_attempts(step.run_id) if a.execution_id == step.execution_id
        ]
        assert [(a.attempt_index, a.state) for a in attempts] == [(1, "unknown"), (2, "succeeded")]
    assert store.list_executions(resume.child.run_id)[: len(before) - 1] == before[:-1]


def test_changed_head_does_not_restart(delivery):
    """提交漂移时保留待核对节点，不产生新调用或认领。"""
    store, request = delivery
    interrupt_commit(request, "verifier")
    assert not scan(request)
    command = ("git", "rev-parse", "HEAD")
    request.process_runner.responses[command] = CommandResult(command, 0, "b" * 40, "")
    with pytest.raises(WorkflowOutcomeUnknownError):
        dispatch(request)
    assert all(run.state == "needs_reconciliation" for run in store.list_runs())
    assert not request.github_client.list_issue_comments(42)


def test_unknown_commit_is_held(delivery):
    """提交结果未知时禁止重新派发。"""
    store, request = delivery
    interrupt_commit(request, "commit")
    assert scan(request) == {42}
    assert interrupted_delivery(store, store.latest_issue_workflow("repo", 42)) is None
    assert all(run.state == "needs_reconciliation" for run in store.list_runs())


def test_rework_keeps_failed_activation(delivery):
    """失败以后明确返工，在原运行追加激活并保留失败证据。"""
    from dataclasses import replace

    from backend.core.use_cases.workflow_bound_steps import failed_delivery_for_rework

    store, request = delivery
    target = DeliveryTarget(request.issue, request.worktree_path, "repo")

    def fail():
        raise RuntimeError("实现失败")

    operations = dict.fromkeys(
        ("claim", "prepare", "reuse", "existing", "implement", "publish"), lambda: "passed"
    )
    with pytest.raises(RuntimeError, match="实现失败"):
        run_bound_steps("delivery", {**operations, "implement": fail}, request=target)
    previous = failed_delivery_for_rework(target)
    assert previous
    history = store.list_executions(previous.run_id)
    run_bound_steps("delivery", operations, request=replace(target, rework=previous))
    assert len(store.list_runs()) == 1
    assert store.get_run(previous.run_id).state == "succeeded"
    steps = store.list_executions(previous.run_id)
    assert steps[: len(history)] == history
    assert [(s.activation_index, s.state) for s in steps if s.node_id == "implement"] == [
        (1, "failed"),
        (2, "succeeded"),
    ]


def _exit_in_check(path):
    with pytest.MonkeyPatch.context() as patch:
        _, request = setup_delivery(path, patch)
        interrupt_commit(request, "check", terminate=True)


def test_dead_process_claim_is_recovered(delivery):
    """进程直接退出，跳过 finally，下一次扫描能够回收两层运行认领。"""
    store, request = delivery
    worker = multiprocessing.get_context("spawn").Process(
        target=_exit_in_check, args=(request.worktree_path,)
    )
    worker.start()
    worker.join(timeout=30)
    if worker.is_alive():
        worker.kill()
        worker.join()
    assert worker.exitcode == 27
    root = store.latest_issue_workflow("repo", 42)
    assert root.state == "running"
    assert not scan(request)
    resume = interrupted_delivery(store, store.get_run(root.run_id))
    assert resume and resume.step.node_id == "check"
    command = ("git", "diff")
    request.process_runner.responses[command] = CommandResult(command, 0, "drift", "")
    with pytest.raises(WorkflowOutcomeUnknownError, match="检查输入"):
        dispatch(request)
    assert not request.github_client.list_issue_comments(42)


def test_live_claim_blocks_recovery(delivery):
    """持有运行认领的进程仍存活时，调度器不得接手。"""
    store, request = delivery
    interrupt_commit(request, "implement")
    root = store.latest_issue_workflow("repo", 42)
    assert store.claim_run(root.run_id)
    try:
        assert scan(request) == {42}
        assert store.get_run(root.run_id) == root
    finally:
        store.release_run(root.run_id)
