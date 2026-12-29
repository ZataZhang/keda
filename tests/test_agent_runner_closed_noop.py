"""覆盖「执行期间关闭且无改动」的收尾路径，以及文档承诺仍须失败的四类边界。"""

from __future__ import annotations

import logging
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import pytest

from backend.core.shared.models.agent_runner import (
    AgentCommitResult,
    AppConfig,
    CommandResult,
    FailureType,
    IssueSummary,
    RunnerConfig,
)
from backend.core.shared.models.publish_stage import PublishStage
from backend.core.use_cases import run_agent_execution_loop as execution_loop
from backend.core.use_cases.agent_runner_failure import IssueBlockedDuringNoChangeError
from backend.core.use_cases.run_agent_once import MaxRetriesExceededError
from backend.infrastructure.process_runner import SubprocessRunner
from tests.conftest import FakeGitHubClient, FakeProcessRunner
from tests.support.agent_runner import (
    config_with_review_disabled,
    create_commit,
    init_git_repo,
    make_prd_issue,
    make_ready_issue,
    run_git,
)

#: 与 :func:`_patch_clean_run` 布置的 HEAD 一致，用来判定「HEAD 没有前进」。
_BASE_SHA = "base-sha"

#: 执行循环复用 ``run_agent_once`` 的 logger 对象，断言日志时要按这个名字过滤。
_LOOP_LOGGER = "backend.core.use_cases.run_agent_once"


def _request(
    *,
    issue: IssueSummary,
    github_client: FakeGitHubClient,
    worktree_path: Path,
) -> execution_loop.AgentExecutionRequest:
    """构造一次「耗尽即失败」的执行请求，字段形态与 handler 一致。"""
    return execution_loop.AgentExecutionRequest(
        selected_agent="codex",
        issue=issue,
        worktree_path=worktree_path,
        config=AppConfig(
            runner=RunnerConfig(max_recovery_attempts=0, recovery_retry_delay_seconds=0)
        ),
        process_runner=FakeProcessRunner(),
        before_sha=_BASE_SHA,
        expected_branch=f"issue-{issue.number}",
        repo_id="test/keda",
        github_client=github_client,
        before_verifier_callback=lambda: pytest.fail("无提交时不应调用提前发布回调"),
    )


def _patch_clean_run(
    monkeypatch: pytest.MonkeyPatch,
    validation_calls: list[str],
) -> None:
    """把首轮布置成「agent 正常退出、HEAD 未前进、worktree 连未跟踪文件都没有」。"""
    monkeypatch.setattr(
        execution_loop,
        "run_agent",
        lambda *_args, **_kwargs: CommandResult(("codex",), 0, "", ""),
    )
    monkeypatch.setattr(execution_loop, "get_head_sha", lambda *_args: _BASE_SHA)
    monkeypatch.setattr(execution_loop, "has_changes", lambda *_args: False)
    monkeypatch.setattr(
        execution_loop,
        "run_verification",
        lambda *_args: validation_calls.append("verification") or [],
    )
    monkeypatch.setattr(execution_loop, "mark_agent_session_complete", lambda *_a, **_k: None)


def _patch_downstream_gates(monkeypatch: pytest.MonkeyPatch) -> None:
    """把与本题无关的交付 / 证据 / verifier 门禁替身为 no-op。

    负例要证明的是「无改动闭合门禁没有放行、循环继续往下走」，后续门禁自身的内容
    由各自的专门测试覆盖。
    """
    monkeypatch.setattr(execution_loop, "ensure_prd_delivery_ready", lambda *_a, **_k: None)
    monkeypatch.setattr(execution_loop, "ensure_validation_evidence_ready", lambda *_a, **_k: None)
    monkeypatch.setattr(
        execution_loop, "ensure_no_misplaced_evidence_helpers", lambda *_a, **_k: None
    )
    monkeypatch.setattr(execution_loop, "warn_legacy_evidence_helpers", lambda *_a, **_k: None)
    monkeypatch.setattr(execution_loop, "ensure_validation_commands_pass", lambda *_a, **_k: None)
    monkeypatch.setattr(
        "backend.core.use_cases.run_verifier_agent.run_verifier_gate", lambda *_a, **_k: None
    )


def test_closed_issue_without_changes_is_success_before_validation(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """无 PRD Issue 在执行中关闭且 worktree 未变化时应跳过验证和 recovery。"""
    github_client = FakeGitHubClient()
    # 领取快照是 OPEN：放行与否只能认 fresh read，不能认快照。
    issue = make_ready_issue()
    validation_calls: list[str] = []
    _patch_clean_run(monkeypatch, validation_calls)

    def _close_issue_after_agent(*_args: object, **_kwargs: object) -> CommandResult:
        github_client.close_issue(issue.number)
        return CommandResult(("codex",), 0, "", "")

    monkeypatch.setattr(execution_loop, "run_agent", _close_issue_after_agent)

    result = execution_loop.run_commit_workflow(
        _request(issue=issue, github_client=github_client, worktree_path=tmp_path)
    )

    assert result.issue_closed_without_changes is True
    assert result.attempt_results[0].failure_type is FailureType.SUCCESS
    assert validation_calls == []
    assert any(call["method"] == "get_issue" for call in github_client.calls)


def test_issue_still_open_without_changes_still_fails(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """fresh read 仍是 OPEN 时，无改动照旧判成 ``no_commits`` 的 agent 失败。"""
    github_client = FakeGitHubClient()
    # 领取快照 CLOSED 但 GitHub 上仍是 OPEN：过期的 CLOSED 不得放行无改动闭合。
    issue = replace(make_ready_issue(), state="CLOSED")
    validation_calls: list[str] = []
    _patch_clean_run(monkeypatch, validation_calls)
    _patch_downstream_gates(monkeypatch)

    with pytest.raises(MaxRetriesExceededError) as error_info:
        execution_loop.run_commit_workflow(
            _request(issue=issue, github_client=github_client, worktree_path=tmp_path)
        )

    attempt = error_info.value.attempt_results[-1]
    assert attempt.failure_type is FailureType.NO_COMMITS
    assert attempt.failure_phase == "agent"
    assert validation_calls == ["verification"]


def test_ignored_commit_request_can_recover_by_confirmed_closure(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """真实 Git 忽略交接文件后，重试可按工单约定关单，全程不触发发布。"""
    worktree = init_git_repo(tmp_path / "issue-123")
    (worktree / ".gitignore").write_text(".agent-runner/\n.kedacode/\n", encoding="utf-8")
    run_git(worktree, "add", ".gitignore")
    before_sha = create_commit(worktree, "initial")
    run_git(worktree, "switch", "-c", "issue-123")
    github_client = FakeGitHubClient()
    issue = replace(make_ready_issue(), body="If no defect is found, report evidence and close.")
    request = replace(
        _request(issue=issue, github_client=github_client, worktree_path=worktree),
        before_sha=before_sha,
        config=config_with_review_disabled(worktree, "git diff --check", max_recovery_attempts=1),
        process_runner=SubprocessRunner(),
    )

    def leave_ignored_metadata(*_args: object, **_kwargs: object) -> CommandResult:
        for relative_path in (".agent-runner/commit-request.json", ".kedacode/draft-pr-summary.md"):
            output_path = worktree / relative_path
            output_path.parent.mkdir(exist_ok=True)
            output_path.write_text('{"commit_message":"review"}', encoding="utf-8")
        return CommandResult(("codex",), 0, "", "")

    def close_on_retry(
        _agent: str, prompt: str, *_args: object, **_kwargs: object
    ) -> CommandResult:
        assert "explicitly authorizes closing without changes" in prompt
        assert "Make the requested code changes" not in prompt
        github_client.close_issue(issue.number)
        return CommandResult(("codex",), 0, "", "")

    monkeypatch.setattr(execution_loop, "run_agent", leave_ignored_metadata)
    monkeypatch.setattr(execution_loop, "run_agent_with_prompt_resilient", close_on_retry)
    completion = execution_loop.run_commit_workflow(request)
    assert completion.issue_closed_without_changes
    assert [attempt.failure_type for attempt in completion.attempt_results] == [
        FailureType.NO_COMMITS,
        FailureType.SUCCESS,
    ]
    assert run_git(worktree, "rev-parse", "HEAD").strip() == before_sha


def test_newly_blocked_issue_without_changes_hands_off_before_validation(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """执行中转为 blocked 的干净 Issue 应交给人，不进入 no-commit recovery。"""
    github_client = FakeGitHubClient()
    issue = make_ready_issue()
    validation_calls: list[str] = []
    _patch_clean_run(monkeypatch, validation_calls)

    def _block_issue_after_agent(*_args: object, **_kwargs: object) -> CommandResult:
        github_client.set_issue_labels(issue.number, ("agent/blocked",))
        return CommandResult(("codex",), 0, "", "")

    monkeypatch.setattr(execution_loop, "run_agent", _block_issue_after_agent)

    with pytest.raises(
        IssueBlockedDuringNoChangeError,
        match="moved to the blocked state",
    ) as error_info:
        execution_loop.run_commit_workflow(
            _request(issue=issue, github_client=github_client, worktree_path=tmp_path)
        )

    assert error_info.value.attempt_results[-1].failure_type is FailureType.NO_COMMITS
    assert validation_calls == []
    assert any(call["method"] == "get_issue" for call in github_client.calls)


def test_preexisting_blocked_label_does_not_suppress_no_commit_failure(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """执行前已有 blocked 标签不能伪装成本轮新完成的人工交接。"""
    github_client = FakeGitHubClient()
    issue = replace(make_ready_issue(), labels=("agent/blocked",))
    github_client.set_issue_labels(issue.number, ("agent/blocked",))
    validation_calls: list[str] = []
    _patch_clean_run(monkeypatch, validation_calls)
    _patch_downstream_gates(monkeypatch)

    with pytest.raises(MaxRetriesExceededError) as error_info:
        execution_loop.run_commit_workflow(
            _request(issue=issue, github_client=github_client, worktree_path=tmp_path)
        )

    assert error_info.value.attempt_results[-1].failure_type is FailureType.NO_COMMITS
    assert validation_calls == ["verification"]


def test_issue_state_read_failure_keeps_failing_closed(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """读不到 Issue 状态时 fail-closed：告警后走原 no-commit 流程，不当成已关闭。"""
    github_client = FakeGitHubClient()
    github_client.set_get_issue_error(RuntimeError("gh: network down"))
    issue = make_ready_issue()
    validation_calls: list[str] = []
    _patch_clean_run(monkeypatch, validation_calls)
    _patch_downstream_gates(monkeypatch)

    with (
        caplog.at_level(logging.WARNING, logger=_LOOP_LOGGER),
        pytest.raises(MaxRetriesExceededError) as error_info,
    ):
        execution_loop.run_commit_workflow(
            _request(issue=issue, github_client=github_client, worktree_path=tmp_path)
        )

    assert error_info.value.attempt_results[-1].failure_type is FailureType.NO_COMMITS
    assert f"Could not confirm Issue #{issue.number} closure after a no-change run" in caplog.text
    assert validation_calls == ["verification"]


def test_closed_issue_with_changes_does_not_take_the_noop_gate(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """worktree 有变更时，即使 Issue 已关闭也不走无改动闭合，且不去读 GitHub 状态。"""
    github_client = FakeGitHubClient()
    issue = make_ready_issue()
    github_client.close_issue(issue.number)
    validation_calls: list[str] = []
    _patch_clean_run(monkeypatch, validation_calls)
    _patch_downstream_gates(monkeypatch)
    monkeypatch.setattr(execution_loop, "has_changes", lambda *_args: True)
    monkeypatch.setattr(execution_loop, "commit_requested_changes", lambda *_a, **_k: [])

    with pytest.raises(MaxRetriesExceededError) as error_info:
        execution_loop.run_commit_workflow(
            _request(issue=issue, github_client=github_client, worktree_path=tmp_path)
        )

    assert error_info.value.attempt_results[-1].failure_type is FailureType.UNCOMMITTED_CHANGES
    assert not any(call["method"] == "get_issue" for call in github_client.calls)


def test_open_prd_without_output_retries_before_verification(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """首轮没有实现产物时直接请求恢复，不交给只能改文档的收尾代理。"""
    validation_calls: list[str] = []
    _patch_clean_run(monkeypatch, validation_calls)
    request = _request(
        issue=make_prd_issue(), github_client=FakeGitHubClient(), worktree_path=tmp_path
    )
    with pytest.raises(MaxRetriesExceededError) as caught:
        execution_loop.run_commit_workflow(request)
    assert caught.value.attempt_results[-1].failure_type is FailureType.NO_COMMITS
    assert validation_calls == []


def test_prd_issue_does_not_take_the_closed_noop_gate(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """带 ``PRD path:`` 锚点的任务必须走完交付门禁，不因 Issue 关闭而跳过。"""
    github_client = FakeGitHubClient()
    issue = make_prd_issue()
    github_client.close_issue(issue.number)
    validation_calls: list[str] = []
    _patch_clean_run(monkeypatch, validation_calls)
    _patch_downstream_gates(monkeypatch)

    with pytest.raises(MaxRetriesExceededError) as error_info:
        execution_loop.run_commit_workflow(
            _request(issue=issue, github_client=github_client, worktree_path=tmp_path)
        )

    attempt = error_info.value.attempt_results[-1]
    assert attempt.failure_type is FailureType.NO_COMMITS
    assert any(call["method"] == "get_issue" for call in github_client.calls)
    assert validation_calls == ["verification"]


def test_ready_issue_skips_publication_for_closed_no_change_result(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """执行循环确认无改动完成后，ready Issue 处理器不得继续发布 PR。"""
    from backend.core.use_cases import agent_runner_issue_handlers as handlers

    github_client = FakeGitHubClient()
    issue = make_ready_issue()
    config = config_with_review_disabled(tmp_path)
    captured: dict[str, object] = {}
    stage_decision = SimpleNamespace(
        issue=issue,
        publish_stage=PublishStage.NORMAL,
        direct_pr_label=None,
    )

    monkeypatch.setattr(handlers, "choose_agent", lambda *_args: "codex")
    monkeypatch.setattr(handlers, "resolve_implementation_model_selection", lambda *_a, **_k: None)
    monkeypatch.setattr(handlers, "assert_run_gate", lambda *_args: None)
    monkeypatch.setattr(
        handlers,
        "arbitrate_first_claim",
        lambda **_kwargs: SimpleNamespace(comment_id="claim"),
    )
    monkeypatch.setattr(handlers, "reset_unstarted_direct_pr_selection", lambda *_args: None)
    monkeypatch.setattr(handlers, "resolve_claim_publish_stage", lambda *_args: stage_decision)
    monkeypatch.setattr(handlers, "create_or_reuse_worktree", lambda *_args: tmp_path)
    monkeypatch.setattr(handlers, "get_head_sha", lambda *_args: "base-sha")
    monkeypatch.setattr(handlers, "get_current_branch", lambda *_args: f"issue-{issue.number}")
    monkeypatch.setattr(handlers, "record_issue_input_snapshot", lambda *_args: None)
    monkeypatch.setattr(handlers, "_resume_direct_pr_handoff", lambda *_args: False)
    monkeypatch.setattr(handlers, "admit_claimed_selection", lambda *_args: None)
    monkeypatch.setattr(handlers, "_reuse_existing_local_commit", lambda *_args: None)

    def _closed_no_change_result(**kwargs: object) -> AgentCommitResult:
        captured.update(kwargs)
        return AgentCommitResult([], [], issue_closed_without_changes=True)

    monkeypatch.setattr(execution_loop, "run_commit_with_diagnosis", _closed_no_change_result)
    monkeypatch.setattr(
        handlers,
        "_finish_implementation_publication",
        lambda **_kwargs: pytest.fail("closed no-change Issues must not create a PR"),
    )

    handlers.run_delivery_graph(
        issue=issue,
        repo_path=Path("."),
        config=config,
        agent="codex",
        github_client=github_client,
        process_runner=FakeProcessRunner(),
    )

    request = captured["request"]
    assert isinstance(request, execution_loop.AgentExecutionRequest)
    assert request.github_client is github_client


@pytest.mark.parametrize("route", ["implement", "prd", "disabled"])
def test_no_output_follows_frozen_edge(monkeypatch, tmp_path, route):
    """只改节点参数或连线，验证下一步确实由本轮工作流驱动。"""
    from backend.core.use_cases import agent_runner_factory
    from backend.infrastructure.persistence.console_store_workflows import SqliteWorkflowRunStore

    store = SqliteWorkflowRunStore(tmp_path / "steps.db")
    monkeypatch.setattr(agent_runner_factory, "create_workflow_run_store", lambda: store)
    graph = agent_runner_factory.load_delivery_steps("commit").model_copy(deep=True)
    by_id = {node.id: node for node in graph.nodes}
    by_id["implement"].parameters["recovery_instructions"] = "按回放修复第一项"
    if route == "disabled":
        by_id["check"].parameters["empty_prd_attempts"] = 0
    elif route == "prd":
        graph = graph.model_copy(
            update={
                "edges": tuple(
                    edge.model_copy(update={"target": "prd"})
                    if edge.on_result == "no_output"
                    else edge
                    for edge in graph.edges
                )
            }
        )
    monkeypatch.setattr(agent_runner_factory, "load_delivery_steps", lambda name: graph)
    calls = []
    _patch_clean_run(monkeypatch, calls)
    request = _request(
        issue=make_prd_issue(), github_client=FakeGitHubClient(), worktree_path=tmp_path
    )
    config = replace(request.config, runner=replace(request.config.runner, max_recovery_attempts=1))

    def repair(agent, prompt, *args, **kwargs):
        assert "按回放修复第一项" in prompt
        assert kwargs["invocation_phase"] == "fix"
        assert kwargs["session_phase"] == "implementation"
        assert "Recovery snapshot" in prompt
        raise LookupError("received repair")

    def prd(*args, **kwargs):
        raise LookupError("received prd")

    monkeypatch.setattr(execution_loop, "run_agent_with_prompt_resilient", repair)
    monkeypatch.setattr(execution_loop, "ensure_prd_delivery_ready", prd)
    expected = "repair" if route == "implement" else "prd"
    with pytest.raises(LookupError, match="received " + expected):
        execution_loop.run_commit_workflow(replace(request, config=config))
    (run,) = store.list_runs()
    steps = store.list_executions(run.run_id)
    assert steps[2].result == ("passed" if route == "disabled" else "no_output")
    assert calls == (["verification"] if route == "disabled" else [])


def _progress_result(status: str, evidence: str = "vite fetch UND_ERR_SOCKET") -> CommandResult:
    """构造真实执行器末行协议，保留工具调用前缀。"""
    import json

    payload = {
        "status": status,
        "reason": "依赖下载失败 token=secret-value",
        "evidence": evidence,
        "next": "核对网络后继续验证会话切换",
    }
    return CommandResult(
        ("codex",), 0, "tool output\nKC_PROGRESS " + json.dumps(payload) + "\n", ""
    )


def test_environment_stall_resumes_session_before_diagnosis(monkeypatch, tmp_path):
    """回放 #272，重复阻塞提前诊断，不验证空树或要求重复提交。"""
    from backend.core.use_cases.agent_runner_failure import RecoveryStalledError

    checks = []
    _patch_clean_run(monkeypatch, checks)
    issue = make_ready_issue()
    request = replace(
        _request(issue=issue, github_client=FakeGitHubClient(), worktree_path=tmp_path),
        config=config_with_review_disabled(
            tmp_path, max_recovery_attempts=5, recovery_retry_delay_seconds=0
        ),
    )
    monkeypatch.setattr(type(request), "latest_implementation_session", lambda self: "session-272")
    monkeypatch.setattr(
        execution_loop,
        "run_agent",
        lambda *a, **kw: _progress_result("investigating", "已检查最近五个提交"),
    )
    prompts = []

    def resume(agent, prompt, *args, **kwargs):
        assert kwargs["resume_session_id"] == "session-272"
        prompts.append(prompt)
        return _progress_result("environment_blocked")

    monkeypatch.setattr(execution_loop, "run_agent_with_prompt_resilient", resume)
    with pytest.raises(RecoveryStalledError) as failure:
        execution_loop.run_commit_workflow(request)
    assert [r.failure_type for r in failure.value.attempt_results] == [
        FailureType.INVESTIGATION_INCOMPLETE,
        FailureType.ENVIRONMENT_BLOCKED,
        FailureType.RECOVERY_STALLED,
    ]
    assert len(prompts) == 2 and "已检查最近五个提交" in prompts[0]
    assert "UND_ERR_SOCKET" in prompts[1] and "secret-value" not in prompts[1]
    assert "核对网络后继续验证会话切换" in str(failure.value)
    assert not checks


@pytest.mark.parametrize("status", ["no_change", "verification_failed", "human_required"])
def test_report_alone_never_closes_issue(monkeypatch, tmp_path, status):
    """Agent 报告不能代替真实闭合，显式人工请求不消耗重试预算。"""
    from backend.core.use_cases.agent_runner_failure import HumanActionRequiredError

    client = FakeGitHubClient()
    checks = []
    _patch_clean_run(monkeypatch, checks)
    monkeypatch.setattr(execution_loop, "run_agent", lambda *a, **kw: _progress_result(status))
    expected = HumanActionRequiredError if status == "human_required" else MaxRetriesExceededError
    with pytest.raises(expected) as failure:
        execution_loop.run_commit_workflow(
            _request(issue=make_ready_issue(), github_client=client, worktree_path=tmp_path)
        )
    assert "UND_ERR_SOCKET" in failure.value.attempt_results[0].detail
    assert not checks
    assert not any(call["method"] == "close_issue" for call in client.calls)


@pytest.mark.parametrize(
    "text",
    [
        "KC_PROGRESS {",
        "KC_PROGRESS []",
        'KC_PROGRESS {"status":"no_change"}',
        'KC_PROGRESS {"status":"success","reason":"ok","next":"close","evidence":"done"}',
    ],
)
def test_progress_rejects_invalid_output(text):
    """示例、无效输出及非零退出均无权改变交付路径。"""
    from backend.core.use_cases.agent_runner_progress_report import read_progress_report

    result = _progress_result("human_required")
    assert read_progress_report(replace(result, stdout=text)) is None
    assert read_progress_report(replace(result, stdout=result.stdout + "not final")) is None
    assert read_progress_report(replace(result, return_code=1)) is None


@pytest.mark.parametrize("limit", [None, 1, 3])
def test_check_uses_frozen_no_progress_budget(monkeypatch, tmp_path, limit):
    from backend.core.use_cases import (
        agent_runner_attempt_recording as recording,
        agent_runner_factory,
    )

    graph = agent_runner_factory.load_delivery_steps("commit").model_copy(deep=True)
    for node in graph.nodes:
        if node.id in {"check", "commit"} and limit is None:
            node.parameters.pop("stalled_after")
        if node.id == "check":
            if limit is None:
                node.parameters.pop("no_progress_after")
            else:
                node.parameters["no_progress_after"] = limit
    monkeypatch.setattr(agent_runner_factory, "load_delivery_steps", lambda name: graph)
    monkeypatch.setattr(recording, "_progress_fingerprint", lambda context: "same")
    _patch_clean_run(monkeypatch, [])
    _patch_downstream_gates(monkeypatch)
    monkeypatch.setattr(
        execution_loop, "run_agent_with_prompt_resilient", lambda *args, **kwargs: None
    )
    request = _request(
        issue=make_ready_issue(), github_client=FakeGitHubClient(), worktree_path=tmp_path
    )
    config = replace(request.config, runner=replace(request.config.runner, max_recovery_attempts=4))
    with pytest.raises(MaxRetriesExceededError) as caught:
        execution_loop.run_commit_workflow(replace(request, config=config))
    assert len(caught.value.attempt_results) == (limit or 2)
