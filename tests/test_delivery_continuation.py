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
from backend.core.use_cases.agent_invocation_tracing import InvocationStartRequest, start_invocation
from backend.core.use_cases.agent_runner_session_store import (
    AgentSessionScope,
    save_agent_session_record,
)
from backend.core.use_cases.delivery_continuation import interrupted_delivery
from backend.core.use_cases.delivery_node_record import record_delivery_outputs
from backend.core.use_cases.issue_recovery import RecoveryPlanRuntime, build_recovery_plan
from backend.core.use_cases.issue_workspace import bind_issue_workspace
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
    monkeypatch.setattr(
        factory, "create_workflow_run_store", lambda: SqliteWorkflowRunStore(database)
    )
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
        recovery = 0

        def implement(**kwargs):
            if phase in {"fix", "prd_retry"} and not recovery:
                save_agent_session_record(
                    request.worktree_path,
                    agent_name="codex",
                    session_id="previous-activation",
                    scope=AgentSessionScope(42),
                )
                return "passed"
            start_invocation(
                InvocationStartRequest(
                    agent_name="codex",
                    phase="fix" if recovery else "implementation",
                    profile="run",
                    attempt_number=recovery + 1,
                )
            )
            stop()

        def commit(*, stalled_after: int):
            assert stalled_after > 0
            record_delivery_outputs(commit_sha="b" * 40)
            return "passed"

        def verifier(**kwargs):
            nonlocal recovery
            recovery += 1
            return "retry"

        stages = dict.fromkeys(
            ("prepare", "implement", "check", "prd", "evidence", "commit", "verifier", "repair"),
            passed,
        )
        from dataclasses import asdict

        from backend.core.shared.models.agent_model_preset import ModelSelection

        original = asdict(ModelSelection("codex"))

        def prd_retry(**kwargs):
            nonlocal recovery
            recovery += 1
            record_delivery_outputs(
                repair_status="authorized",
                repair_action="retry",
                repair_selected=original,
                repair_original=original,
                repair_reviewer=original,
                repair_remaining=5,
                failure_type="verification_failed",
                recovery_failure_summary="继续核对原修改",
            )
            return "retry"

        if phase == "prd_retry":
            stages.update(implement=implement, prd=prd_retry)
        elif phase in {"fix", "fresh"}:
            stages.update(implement=implement, commit=commit, verifier=verifier)
        else:
            stages[phase] = stop
        run_bound_steps(
            "commit",
            stages,
            request=request,
            stage_inputs=lambda node: {
                **(
                    {
                        "phase": "fix",
                        "repair_action": "retry",
                        "repair_selected": original,
                        "repair_remaining": 4,
                    }
                    if phase == "prd_retry" and node == "implement" and recovery
                    else {}
                ),
                "reexecute_evidence": request.config.validation.reexecute_commands,
                "independent_review": True,
                "publish_stage": request.publish_stage.value,
                "recovery_attempt": recovery,
                "max_recovery_attempts": 5,
                "commit_sha": ("b" * 40 if phase == "fix" else request.before_sha)
                if node == "verifier"
                else None,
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


def fail_evidence(request: AgentExecutionRequest) -> None:
    """让真实持久阶段图只在取证节点失败，作为可控存储状态。"""

    def passed(**kwargs):
        return "passed"

    def failed(**kwargs):
        return "failed"

    def submit():
        stages = dict.fromkeys(
            ("prepare", "implement", "check", "prd", "evidence", "commit", "verifier", "repair"),
            passed,
        )
        stages["evidence"] = failed
        run_bound_steps(
            "commit",
            stages,
            request=request,
            stage_inputs=(
                lambda node: {
                    "publish_stage": "normal",
                    "recovery_attempt": 0,
                    "max_recovery_attempts": 5,
                }
            ),
        )

    with pytest.raises(WorkflowOutcomeUnknownError):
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
            request=DeliveryTarget(request.issue, request.worktree_path, request.repo_id),
        )


def test_failed_evidence_resumes_child_node_and_preserves_passed_check(delivery):
    """已通过检查保持原激活，只重排取证和父级接续入口。"""
    store, request = delivery
    fail_evidence(request)

    root = store.latest_issue_workflow("repo", 42)
    continuation = interrupted_delivery(store, root)

    assert continuation is not None
    assert continuation.step.node_id == "evidence"
    assert continuation.entry.node_id == "implement"
    child_history = store.list_executions(continuation.child.run_id)
    check = next(step for step in child_history if step.node_id == "check")
    assert check.state == "succeeded"
    assert continuation.expected_workspace_digest == check.inputs["worktree_digest"]

    store.retry_failed_steps([continuation.entry, continuation.step])

    assert store.get_run(root.run_id).state == "pending"
    assert store.get_run(continuation.child.run_id).state == "pending"
    assert store.list_executions(continuation.child.run_id)[-1].node_id == "evidence"
    assert store.list_executions(continuation.child.run_id)[-1].state == "pending"
    assert (
        next(
            step
            for step in store.list_executions(continuation.child.run_id)
            if step.node_id == "check"
        ).state
        == "succeeded"
    )


def test_failed_evidence_dispatches_only_evidence_then_independent_verifier(delivery, monkeypatch):
    """真实交付入口续跑 evidence，跳过已通过 check，并保留后续 verifier。"""
    store, request = delivery
    fail_evidence(request)
    calls = []
    original_bind = loop.bind_commit_steps

    def bind(resumed):
        assert resumed.resume_step is not None
        assert resumed.resume_step.node_id == "evidence"
        stages, stage_inputs = original_bind(resumed)
        for node_id in ("implement", "check", "prd", "evidence", "repair"):
            stages[node_id] = lambda _node_id=node_id, **kwargs: calls.append(_node_id) or "passed"
        stages["commit"] = lambda **kwargs: calls.append("commit") or "passed"
        stages["verifier"] = lambda **kwargs: calls.append("verifier") or AgentCommitResult([], [])
        return stages, stage_inputs

    monkeypatch.setattr(loop, "bind_commit_steps", bind)
    monkeypatch.setattr(
        handlers,
        "_publish_delivery",
        lambda *args, **kwargs: calls.append("publish") or "passed",
    )

    assert dispatch(request) == "codex"

    assert calls == ["evidence", "commit", "verifier", "publish"]
    root = store.latest_issue_workflow("repo", 42)
    child = store.get_run(store.workflow_children([root.run_id])[("repo", 42, root.run_id)][0])
    assert child.state == "succeeded"
    assert [
        step.node_id for step in store.list_executions(child.run_id) if step.state == "succeeded"
    ] == [
        "prepare",
        "implement",
        "check",
        "prd",
        "evidence",
        "commit",
        "verifier",
    ]


def test_recovery_plan_reports_evidence_and_invalidates_changed_live_head(delivery):
    """真实 SQLite 父子图计划定位取证；新提交使旧计划失效。"""
    store, request = delivery
    fail_evidence(request)
    process_runner = request.process_runner
    worktree_list = (
        "git",
        "-C",
        str(request.worktree_path),
        "worktree",
        "list",
        "--porcelain",
    )
    process_runner.responses[worktree_list] = CommandResult(
        worktree_list,
        0,
        f"worktree {request.worktree_path}\nbranch refs/heads/issue-42\n",
        "",
    )
    runtime = RecoveryPlanRuntime(request.worktree_path, process_runner, request.config)

    plan = build_recovery_plan(store, "repo", 42, runtime)

    assert plan["action"] == "resume_evidence"
    assert plan["owner"] == "runner"
    assert plan["trusted_progress"] == "evidence"
    assert plan["current_commit"] == "a" * 40
    assert [step["node_id"] for step in plan["history"]][-1] == "evidence"
    original_plan_id = plan["plan_id"]

    process_runner.responses[("git", "diff")] = CommandResult(
        ("git", "diff"), 0, "changed check input", ""
    )
    changed_digest_plan = build_recovery_plan(store, "repo", 42, runtime)

    assert changed_digest_plan["plan_id"] != original_plan_id
    assert changed_digest_plan["action"] == "request_human"
    assert changed_digest_plan["owner"] == "human"
    assert "检查通过后工作树内容发生变化" in str(changed_digest_plan["reason"])

    process_runner.responses.pop(("git", "diff"))
    process_runner.responses[("git", "rev-parse", "HEAD")] = CommandResult(
        ("git", "rev-parse", "HEAD"), 0, "b" * 40, ""
    )
    changed_plan = build_recovery_plan(store, "repo", 42, runtime)

    assert changed_plan["plan_id"] != original_plan_id
    assert changed_plan["action"] == "request_human"
    assert changed_plan["owner"] == "human"
    assert changed_plan["recorded_commit"] == "a" * 40
    assert changed_plan["current_commit"] == "b" * 40


def scan(request):
    return process_resumable_workflows(
        context=SimpleNamespace(
            repo_id="repo", repo_path=request.worktree_path, config=request.config
        ),
        github_client=request.github_client,
        process_runner=request.process_runner,
        content_generator=None,
    )


def dispatch(request, agent="codex"):
    return handlers.run_delivery_graph(
        issue=request.github_client.get_issue(42),
        repo_path=request.worktree_path,
        config=request.config,
        agent=agent,
        github_client=request.github_client,
        process_runner=request.process_runner,
        repo_id="repo",
    )


@pytest.mark.parametrize("phase", ["implement", "check", "prd", "verifier"])
@pytest.mark.parametrize("old_graph", [False, True])
def test_delivery_continues_same_activation(delivery, monkeypatch, phase, old_graph):
    """保留父子图、节点和尝试历史；禁止从已完成的入口重新执行。"""
    store, request = delivery
    if phase == "prd":
        from dataclasses import replace

        relative = "tasks/pending/claim.md"
        published = "c" * 40
        body = (
            f"PRD path: `{relative}`\n"
            f"<!-- kc:prd-publication version=1 state=published queue_ready=true branch=issue-42 commit={published} -->"
        )
        request.github_client.set_issue_body(42, body)
        request = replace(request, issue=request.github_client.get_issue(42))
        command = ("git", "show", f"{published}:{relative}")
        request.process_runner.responses[command] = CommandResult(command, 0, "published PRD", "")
    with monkeypatch.context() as previous_version:
        if old_graph:
            load = factory.load_delivery_steps

            def legacy_steps(name):
                graph = load(name)
                if name == "commit":
                    next(n for n in graph.nodes if n.capability == "delivery.prd").parameters.pop(
                        "repair_decision"
                    )
                    return graph.model_copy(update={"revision": "builtin-v5"})
                return graph

            previous_version.setattr(factory, "load_delivery_steps", legacy_steps)
        interrupt_commit(request, phase)
    assert scan(request) == set()
    root = store.latest_issue_workflow("repo", 42)
    resume = interrupted_delivery(store, root)
    assert resume and resume.step.node_id == phase
    if phase in {"check", "verifier"}:
        plan = build_recovery_plan(store, "repo", 42)
        assert plan["action"] == f"resume_{phase}"
        assert plan["owner"] == "human" and not plan["safe"]
        assert plan["history"][-1]["parent_run_id"] == root.run_id
        assert plan["trusted_progress"] == phase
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
            if old_graph:
                assert resumed.commit_definition == resume.child.frozen_definition
                assert "repair_decision" not in resumed.commit_definition.model_dump_json()
            if phase == "implement":
                assert resumed.resume_session_id == "resume-id"
            if phase == "prd":
                assert resumed.recovery_prd_baseline == "published PRD"
                assert resumed.recovery_prd_source == f"{published}:{relative}"

            def complete(**kwargs):
                calls.append(phase)
                return AgentCommitResult([], [])

            stages[phase] = complete
            return stages, inputs

        monkeypatch.setattr(loop, "bind_commit_steps", bind)
    from backend.core.use_cases.delivery_continuation import continuation_agent

    selected = continuation_agent("repo", request.issue, "auto")
    assert dispatch(request, selected) == "codex"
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


def test_changed_prd_workspace_stays_protected(delivery, monkeypatch):
    """PRD 收尾改变检查现场时，不允许重复接手或跳过检查。"""
    store, request = delivery
    interrupt_commit(request, "prd")
    assert not scan(request)
    monkeypatch.setattr(
        "backend.core.use_cases.delivery_continuation.worktree_change_fingerprint",
        lambda *_: "changed",
    )
    with pytest.raises(WorkflowOutcomeUnknownError):
        dispatch(request)
    assert all(run.state == "needs_reconciliation" for run in store.list_runs())
    assert not request.github_client.list_issue_comments(42)


def test_interrupted_implementation_rechecks_published_materials(delivery, monkeypatch):
    """即使已有实现会话也不能跳过准备阶段原有的发布材料核对。"""
    store, request = delivery
    interrupt_commit(request, "implement")
    assert not scan(request)

    def reject(issue, path, runner, *, reuse):
        assert issue.number == 42 and path == request.worktree_path and reuse.base_ref
        raise ValueError("published materials differ")

    monkeypatch.setattr(
        "backend.core.use_cases.issue_prd_publication.ensure_published_materials", reject
    )
    with pytest.raises(WorkflowOutcomeUnknownError, match="原发布材料"):
        dispatch(request)
    assert all(run.state == "needs_reconciliation" for run in store.list_runs())
    assert not request.github_client.list_issue_comments(42)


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


def _legacy_definition(graph, missing_fields):
    import hashlib
    import json

    old = graph.model_dump(mode="json", exclude=missing_fields | {"revision"})
    raw = json.dumps(old, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    old["revision"] = hashlib.sha256(raw.encode()).hexdigest()
    return old


@pytest.mark.parametrize("legacy", [set(), {"run_budget"}, {"loops"}, {"run_budget", "loops"}])
def test_rework_keeps_failed_activation(delivery, legacy):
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
    if legacy:
        import json
        import sqlite3
        from contextlib import closing

        # 模拟升级前缺少预算或循环字段的旧交付图，保留原始摘要与原失败节点。
        old = _legacy_definition(previous.frozen_definition, legacy)
        with closing(sqlite3.connect(request.worktree_path / "history.db")) as db, db:
            db.execute(
                "UPDATE workflow_runs SET revision=?, frozen_definition_json=? WHERE run_id=?",
                (old["revision"], json.dumps(old), previous.run_id),
            )
        previous = failed_delivery_for_rework(target)
        assert previous and previous.revision == old["revision"]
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


def _exit_in_stage(path, phase):
    with pytest.MonkeyPatch.context() as patch:
        _, request = setup_delivery(path, patch)
        interrupt_commit(request, phase, terminate=True)


def _interrupt_process(request, phase):
    worker = multiprocessing.get_context("spawn").Process(
        target=_exit_in_stage, args=(request.worktree_path, phase)
    )
    worker.start()
    worker.join(timeout=30)
    if worker.is_alive():
        worker.kill()
        worker.join()
    assert worker.exitcode == 27


def test_dead_process_claim_is_recovered(delivery):
    """进程直接退出，跳过 finally，下一次扫描能够回收两层运行认领。"""
    store, request = delivery
    _interrupt_process(request, "check")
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


@pytest.mark.parametrize("phase", ["fresh", "fix", "prd_retry"])
def test_missing_current_session_continues_original_node(delivery, monkeypatch, phase):
    """首次实现未落会话、验证退回后只有旧会话，都应复用原图而不续错对话。"""
    store, request = delivery
    path = request.worktree_path
    bind_issue_workspace(path, request.issue, path, branch=request.expected_branch)
    (path / "unfinished.py").write_text("retained", encoding="utf-8")
    _interrupt_process(request, phase)
    assert not scan(request)
    root = store.latest_issue_workflow("repo", 42)
    resume = interrupted_delivery(store, root)
    assert resume and resume.step.node_id == "implement"
    head = ("b" if phase == "fix" else "a") * 40
    command = ("git", "rev-parse", "HEAD")
    request.process_runner.responses[command] = CommandResult(command, 0, head, "")
    original = loop.bind_commit_steps

    def bind(resumed):
        assert resumed.before_sha == "a" * 40
        assert resumed.resume_session_id is None
        stages, inputs = original(resumed)
        stages["check"] = lambda **kw: AgentCommitResult([], [])
        return stages, inputs

    monkeypatch.setattr(loop, "bind_commit_steps", bind)
    monkeypatch.setattr(loop, "wait_before_recovery_attempt", lambda *a, **kw: None)
    monkeypatch.setattr(handlers, "_publish_delivery", lambda *a, **kw: "passed")
    assert dispatch(request) == "codex"
    calls = [call for call in request.process_runner.calls if call[0] == "codex"]
    assert len(calls) == 1
    assert "previous-activation" not in calls[0] and "resume" not in calls[0]
    assert "KC 新会话交接" in calls[0][-1]
    assert f"HEAD={head[:12]}" in calls[0][-1]
    assert "进程=unclosed" in calls[0][-1]
    if phase in {"fix", "prd_retry"}:
        assert f"Recovery attempt: 1/{request.config.runner.max_recovery_attempts}" in calls[0][-1]
    assert resume.step.inputs["recovery_attempt"] == int(phase in {"fix", "prd_retry"})
    assert (path / "unfinished.py").read_text(encoding="utf-8") == "retained"
    assert len(store.list_runs()) == 2
    assert store.get_run(root.run_id).state == "succeeded"
    attempts = [
        a
        for a in store.list_attempts(resume.child.run_id)
        if a.execution_id == resume.step.execution_id
    ]
    assert [a.state for a in attempts] == ["unknown", "succeeded"]
    assert sum(e.node_id == "commit" for e in store.list_executions(resume.child.run_id)) == int(
        phase == "fix"
    )


@pytest.mark.parametrize("phase", ["fix", "fresh"])
def test_fresh_session_requires_matching_commit_and_bound_workspace(delivery, phase):
    """没有归属绑定或回退到陈旧基线时，均不能重新认领。"""
    store, request = delivery
    if phase == "fix":
        bind_issue_workspace(
            request.worktree_path,
            request.issue,
            request.worktree_path,
            branch=request.expected_branch,
        )
    interrupt_commit(request, phase)
    assert not scan(request)
    with pytest.raises(WorkflowOutcomeUnknownError):
        dispatch(request)
    assert not request.github_client.list_issue_comments(42)
    assert all(run.state == "needs_reconciliation" for run in store.list_runs())


def test_wrong_issue_session_does_not_authorize_fresh_start(delivery):
    """其他工单的会话不能在绑定正确时悄悄降级为重跑。"""
    store, request = delivery
    path = request.worktree_path
    bind_issue_workspace(path, request.issue, path, branch=request.expected_branch)
    interrupt_commit(request, "fresh")
    save_agent_session_record(
        path, agent_name="codex", session_id="foreign", scope=AgentSessionScope(43)
    )
    assert not scan(request)
    with pytest.raises(WorkflowOutcomeUnknownError, match="会话归属"):
        dispatch(request)
    assert not request.github_client.list_issue_comments(42)
    assert all(run.state == "needs_reconciliation" for run in store.list_runs())


@pytest.mark.parametrize("change", ["commit", "verifier", "budget"])
def test_unconfirmed_repair_checkpoint_stays_protected(delivery, monkeypatch, change):
    """提交与复验记录不一致或已用轮次超出冻结上限时，不放行到队列。"""
    store, request = delivery
    interrupt_commit(request, "fix")
    assert not scan(request)
    root = store.latest_issue_workflow("repo", 42)
    resume = interrupted_delivery(store, root)
    assert resume
    read = store.list_executions

    def damaged_history(run_id):
        steps = list(read(run_id))
        if run_id == resume.child.run_id:
            if change == "budget":
                steps[-1] = steps[-1].model_copy(
                    update={"inputs": {**steps[-1].inputs, "max_recovery_attempts": 0}}
                )
            elif change == "commit":
                steps[-3] = steps[-3].model_copy(update={"outputs": {}})
            else:
                steps[-2] = steps[-2].model_copy(
                    update={"inputs": {**steps[-2].inputs, "commit_sha": "c" * 40}}
                )
        return steps

    monkeypatch.setattr(store, "list_executions", damaged_history)
    monkeypatch.setattr(factory, "create_workflow_run_store", lambda: store)
    assert interrupted_delivery(store, root) is None
    assert scan(request) == {42}
    assert not request.github_client.list_issue_comments(42)


def test_changed_delivery_is_not_legacy_compatible():
    """真实配置变化或未知版本不能借旧版兼容路径接续。"""
    from backend.core.shared.models.workflow import WorkflowRunBudget, matches_delivery_definition
    from backend.core.use_cases.workflow_bound_steps import builtin_delivery_definition

    graph = builtin_delivery_definition()
    budgeted = graph.model_copy(update={"run_budget": WorkflowRunBudget(seconds=60)})
    assert not matches_delivery_definition(graph, budgeted)
    assert not matches_delivery_definition(graph.model_copy(update={"revision": "unknown"}), graph)
    assert not matches_delivery_definition(graph.model_copy(update={"edges": ()}), graph)


def test_legacy_digest_cannot_hide_active_loop():
    """即使两份正文相同，也不允许用省略非空循环的摘要接续。"""
    from backend.core.shared.models.workflow import WorkflowLoop, matches_delivery_definition
    from backend.core.use_cases.workflow_bound_steps import builtin_delivery_definition

    graph = builtin_delivery_definition()
    loop = WorkflowLoop(
        id="retry",
        members=("implement", "publish"),
        entry="implement",
        check="publish",
        rework_target="implement",
        max_iterations=2,
    )
    changed = graph.model_copy(update={"loops": (loop,)})
    old = _legacy_definition(changed, {"loops"})
    frozen = changed.model_copy(update={"revision": old["revision"]})
    assert not matches_delivery_definition(frozen, changed)


@pytest.mark.parametrize("interruption_limit", [None, 0, 2])
def test_interruption_limit_is_independent_of_repair_round(
    delivery, monkeypatch, interruption_limit
):
    """最后一轮仍可接续，重复中断超过独立上限时不再放行。"""
    store, request = delivery
    interrupt_commit(request, "fix")
    assert not scan(request)
    root = store.latest_issue_workflow("repo", 42)
    resume = interrupted_delivery(store, root)
    assert resume
    executions = store.list_executions
    attempts = store.list_attempts
    maximum = resume.step.inputs["max_recovery_attempts"]

    def last_repair(run_id):
        steps = list(executions(run_id))
        if run_id == resume.child.run_id:
            inputs = {**steps[-1].inputs, "recovery_attempt": maximum}
            if interruption_limit is None:
                inputs.pop("max_interruptions", None)
            else:
                inputs["max_interruptions"] = interruption_limit
            steps[-1] = steps[-1].model_copy(update={"inputs": inputs})
        return steps

    def interrupted_attempts(run_id):
        history = list(attempts(run_id))
        if run_id == resume.child.run_id:
            history.extend(
                history[-1].model_copy(update={"attempt_id": f"interrupted-{index}"})
                for index in range(count - 1)
            )
        return history

    monkeypatch.setattr(store, "list_executions", last_repair)
    monkeypatch.setattr(store, "list_attempts", interrupted_attempts)
    count = maximum if interruption_limit is None else interruption_limit
    if count:
        last = interrupted_delivery(store, root)
        assert last and last.interruptions == count
    count += 1
    assert interrupted_delivery(store, root) is None


def test_commit_v5_exact_frozen_digest_without_new_authorization():
    """旧图仅按原定义继续；摘要、预算和连线变化均不得升图。"""
    from backend.core.shared.models.workflow import matches_delivery_definition
    from backend.core.use_cases.agent_runner_factory import load_delivery_steps
    from backend.core.use_cases.workflow_bound_steps import _delivery_capabilities
    from backend.core.use_cases.workflow_definitions import with_workflow_revision

    current = load_delivery_steps("commit")
    legacy = current.model_copy(deep=True)
    prd = next(n for n in legacy.nodes if n.capability == "delivery.prd")
    del prd.parameters["repair_decision"]
    frozen = with_workflow_revision(legacy)
    assert frozen.revision == "440a0cca4ed760cc33ea516897ac6f39d18eb328dfea06154562d688adacc7e3"
    assert matches_delivery_definition(frozen, current)
    assert "repair_decision" not in _delivery_capabilities(frozen)["delivery.prd"].parameters
    assert not matches_delivery_definition(
        frozen.model_copy(update={"revision": "unknown"}), current
    )
    assert not matches_delivery_definition(
        with_workflow_revision(frozen.model_copy(update={"edges": frozen.edges[:-1]})), current
    )
    prd.parameters["repair_decision"] = {"actions": ["pass", "retry"]}
    assert not matches_delivery_definition(with_workflow_revision(frozen), current)


def test_auto_dispatch_inherits_interrupted_executor(delivery):
    """中断后自动选择沿用原执行器，显式指定和其他工单身份不受影响。"""
    from dataclasses import replace

    from backend.core.use_cases.delivery_continuation import continuation_agent

    _, request = delivery
    issue = request.issue
    assert continuation_agent("repo", issue, "auto") == "auto"
    interrupt_commit(request, "implement")
    scan(request)
    assert continuation_agent("repo", issue, "auto") == "codex"
    assert continuation_agent("repo", issue, "kimi") == "kimi"
    changed = replace(issue, url="https://github.com/other/repo/issues/42")
    assert continuation_agent("repo", changed, "auto") == "auto"
    override = replace(issue, explicit_executor_overrides=(("implementation", "kimi"),))
    assert continuation_agent("repo", override, "auto") == "auto"


@pytest.mark.parametrize(
    ("offset", "key", "value"),
    [
        (-2, "repair_status", "rejected"),
        (-2, "repair_original", {"agent": "other"}),
        (-1, "repair_remaining", 5),
        (-1, "repair_action", "delegate"),
        (-1, "repair_action", "repair_self"),
        (-1, "repair_selected", {"agent": "other"}),
    ],
)
def test_untrusted_prd_retry_never_claims(delivery, monkeypatch, offset, key, value):
    """监督授权、返工预算或执行身份不符时，不认领、不派发。"""
    store, request = delivery
    bind_issue_workspace(
        request.worktree_path, request.issue, request.worktree_path, branch=request.expected_branch
    )
    interrupt_commit(request, "prd_retry")
    assert not scan(request)
    resume = interrupted_delivery(store, store.latest_issue_workflow("repo", 42))
    read = store.list_executions

    def changed(run_id):
        steps = list(read(run_id))
        if run_id == resume.child.run_id:
            field = "outputs" if offset == -2 else "inputs"
            step = steps[offset]
            steps[offset] = step.model_copy(update={field: {**getattr(step, field), key: value}})
        return steps

    monkeypatch.setattr(store, "list_executions", changed)
    monkeypatch.setattr(factory, "create_workflow_run_store", lambda: store)
    with pytest.raises(WorkflowOutcomeUnknownError):
        dispatch(request)
    assert not request.github_client.list_issue_comments(42)
    assert not any(call[0] == "codex" for call in request.process_runner.calls)
