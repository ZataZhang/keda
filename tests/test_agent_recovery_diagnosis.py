"""恢复诊断的决策边界、只读调用、预算与交接回归测试。"""

import json
from dataclasses import replace

import pytest

from backend.core.shared.models.agent_runner import (
    AgentCommitResult,
    AppConfig,
    AttemptResult,
    CommandResult,
    FailureType,
    IssueSummary,
    RunnerConfig,
)
from backend.core.shared.models.agent_spec import AgentProfileSpec
from backend.core.use_cases import agent_recovery_diagnosis as diagnosis
from backend.core.use_cases import run_agent_execution_loop as execution_loop
from backend.core.use_cases import run_agent_once as invocation
from backend.core.use_cases.agent_runner_failure import (
    HumanActionRequiredError,
    MaxRetriesExceededError,
)
from backend.core.use_cases.agent_runner_orchestrate import run_issue_with_agent_fallback
from tests.conftest import FakeGitHubClient, FakeProcessRunner


@pytest.fixture
def request_context(tmp_path):
    """创建真实执行请求，外部 GitHub 与进程使用传输替身。"""
    return execution_loop.AgentExecutionRequest(
        selected_agent="codex",
        issue=IssueSummary(182, "登录验证失败", "https://example.test/182", "", ()),
        worktree_path=tmp_path,
        config=AppConfig(runner=RunnerConfig(max_recovery_attempts=2)),
        process_runner=FakeProcessRunner(),
        github_client=FakeGitHubClient(),
        before_sha="before",
        expected_branch="issue-182",
        resume_session_id="existing-session",
    )


def _failure():
    """模拟正常执行器返回后被交付验证拦截。"""
    return MaxRetriesExceededError(
        [
            AttemptResult(
                1,
                FailureType.VERIFICATION_FAILED,
                False,
                "Dashboard not found; .iar/evidence/rv-4-green.txt",
                failure_phase="verification",
            ),
        ]
    )


@pytest.mark.parametrize("action", diagnosis.RECOVERY_ACTIONS)
def test_diagnosis_request_and_decoder_share_contract(request_context, monkeypatch, action):
    """替换传输而保留真实提示词、模型路由与响应解析，字段来自消费契约。"""
    from backend.core.use_cases import agent_runner_factory
    from backend.infrastructure.persistence.console_store_workflows import SqliteWorkflowRunStore

    store = SqliteWorkflowRunStore(request_context.worktree_path / "diagnosis.db")
    monkeypatch.setattr(agent_runner_factory, "create_workflow_run_store", lambda: store)
    graph = agent_runner_factory.load_delivery_steps("diagnosis").model_copy(deep=True)
    graph.nodes[0].parameters["instructions"] += " 核对独立场景记录。"
    monkeypatch.setattr(
        "backend.core.use_cases.agent_runner_attempt.wait_before_recovery_attempt",
        lambda *a, **kw: None,
    )
    monkeypatch.setattr(agent_runner_factory, "load_delivery_steps", lambda name: graph)
    observed = []
    monkeypatch.setattr(
        diagnosis,
        "resolve_profile_spec",
        lambda *_: AgentProfileSpec(read_only=True, read_only_enforced=True),
    )

    def respond(agent, prompt, cwd, runner, **kwargs):
        observed.append(kwargs)
        assert cwd == request_context.worktree_path
        assert "rv-4-green.txt" in prompt
        assert graph.nodes[0].parameters["instructions"] in prompt
        assert "核对独立场景记录" in prompt
        assert "Dashboard" in prompt
        assert "尝试 1 · verification" in prompt
        assert all(key in prompt for key in diagnosis.RECOVERY_FIELDS)
        assert all(value in prompt for value in diagnosis.RECOVERY_ACTIONS)
        payload = dict(
            zip(
                diagnosis.RECOVERY_FIELDS,
                (action, "登录断言已过时", "auth.setup.ts:28", "检查当前页面路由"),
            )
        )
        if action == "wait":
            payload.update(failure_type="environment", target_node="check", has_progress=False)
        return CommandResult(("supervisor",), 0, json.dumps(payload), "")

    monkeypatch.setattr(invocation, "run_agent_with_prompt", respond)
    decision = diagnosis.diagnose_delivery_recovery(request_context, _failure())
    assert decision.action == action
    (run,) = store.list_runs()
    assert run.workflow_id == "diagnosis"
    assert run.frozen_definition.nodes == graph.nodes
    assert store.list_executions(run.run_id)[0].result == action
    assert observed[0]["profile"] == "generate"
    assert observed[0]["invocation_phase"] == "supervisor"
    assert observed[0]["timeout_seconds"] > 0


def test_diagnosis_distinguishes_claim_prd_baseline_from_current_prd(request_context, monkeypatch):
    """诊断并列认领快照与当前 PRD；缺少快照时不从当前清单臆造。"""
    prd_relative = "tasks/pending/recovery.md"
    prd_path = request_context.worktree_path / prd_relative
    prd_path.parent.mkdir(parents=True)
    prd_path.write_text("## Acceptance Checklist\n- [ ] original delivery", encoding="utf-8")
    request_context = replace(
        request_context,
        issue=replace(request_context.issue, body=f"PRD path: `{prd_relative}`"),
        recovery_prd_baseline="## Acceptance Checklist\n- [ ] original delivery",
    )
    from backend.core.use_cases import workflow_bound_steps

    monkeypatch.setattr(workflow_bound_steps, "run_bound_steps", lambda *_args, **kwargs: None)
    monkeypatch.setattr(
        diagnosis, "resolve_profile_spec", lambda *_: AgentProfileSpec(read_only_enforced=True)
    )
    observed = []

    def respond(_agent, prompt, *_args, **_kwargs):
        observed.append(prompt)
        return CommandResult(
            ("supervisor",),
            0,
            json.dumps(
                {
                    "action": "continue",
                    "reason": "evidence",
                    "evidence": "prd",
                    "next_action": "implement remaining",
                }
            ),
            "",
        )

    monkeypatch.setattr(invocation, "run_agent_with_prompt", respond)
    decision = diagnosis._run_readonly_diagnosis(request_context, _failure(), "review goals")
    assert decision.action == "continue"
    assert_prd_prompt(observed[0])


def assert_prd_prompt(instructions):
    """断言诊断上下文保留原始责任、当前状态和未知语义。"""
    assert "认领时 PRD 基线" in instructions
    assert "- [ ] original delivery" in instructions
    assert "当前 PRD" in instructions
    return diagnosis.RecoveryDecision("continue", "evidence", "prd", "implement remaining")


@pytest.mark.parametrize(
    "response",
    [
        "{}",
        '{"action":"switch"}',
        "not json",
        '{"action":"retry_forever","reason":"x","evidence":"x","next_action":"x"}',
    ],
)
def test_incomplete_decision_never_authorizes_switch(response):
    """缺证据或未知动作不获得换人权限。"""
    assert diagnosis.parse_recovery_decision(response).action == "uncertain"


def test_unenforced_readonly_never_invokes_agent(request_context, monkeypatch):
    """没有强制只读 profile 时不启动诊断，也不宣称有人工障碍。"""
    monkeypatch.setattr(diagnosis, "resolve_profile_spec", lambda *_: AgentProfileSpec())
    monkeypatch.setattr(
        invocation,
        "run_agent_with_prompt",
        lambda *_args, **_kwargs: pytest.fail("must not launch"),
    )
    assert diagnosis.diagnose_delivery_recovery(request_context, _failure()).action == "uncertain"


@pytest.mark.parametrize("action", ["switch", "human", "uncertain"])
def test_execution_entry_routes_diagnosis(request_context, monkeypatch, action):
    """真实执行入口连接诊断包装；三种结果保留原始验证证据。"""

    def fail(_request):
        raise _failure()

    monkeypatch.setattr(execution_loop, "run_commit_workflow", fail)
    monkeypatch.setattr(
        diagnosis,
        "diagnose_delivery_recovery",
        lambda *_: diagnosis.RecoveryDecision(action, "root cause", "evidence.log", "next step"),
    )
    expected = HumanActionRequiredError if action == "human" else diagnosis.DiagnosedRecoveryError
    with pytest.raises(expected) as caught:
        execution_loop.run_commit_with_diagnosis(request_context)
    assert "Dashboard" in caught.value.attempt_results[0].detail
    assert f"action={action}" in caught.value.attempt_results[0].detail


@pytest.mark.parametrize("succeed", [True, False])
def test_continue_is_one_attempt_with_original_gates(request_context, monkeypatch, succeed):
    """只追加一次原流水线调用，不重置恢复预算、不递归诊断。"""
    requests = []
    diagnosis_calls = []

    def execute(current):
        requests.append(current)
        if len(requests) == 1 or not succeed:
            raise _failure()
        return AgentCommitResult([], [])

    def decide(*_):
        diagnosis_calls.append(True)
        return diagnosis.RecoveryDecision(
            "continue", "new path", "auth.log", "repair login assertion"
        )

    monkeypatch.setattr(diagnosis, "diagnose_delivery_recovery", decide)
    if succeed:
        completed = diagnosis.execute_with_recovery_diagnosis(request_context, execute)
        assert len(completed.attempt_results) == 1
    else:
        with pytest.raises(diagnosis.DiagnosedRecoveryError) as caught:
            diagnosis.execute_with_recovery_diagnosis(request_context, execute)
        assert caught.value.decision.action == "uncertain"
        assert len(caught.value.attempt_results) == 2
    assert len(requests) == 2
    assert len(diagnosis_calls) == 1
    assert requests[-1].config.runner.max_recovery_attempts == 0
    assert requests[-1].publish_stage == request_context.publish_stage
    assert "Recovery checklist:" in requests[-1].prompt_override
    assert "fresh evidence" in requests[-1].prompt_override
    assert requests[-1].prompt_override.count("repair login assertion") == 1
    assert requests[-1].resume_session_id is None
    assert "Dashboard" in requests[-1].prompt_override
    assert "历次尝试摘要" in requests[-1].prompt_override
    assert "尝试 1 · verification" in requests[-1].prompt_override


@pytest.mark.parametrize("has_record", [True, False])
def test_retry_reports_only_fresh_evidence(request_context, monkeypatch, has_record):
    """六次历史加一次追加失败，缺失新证据时不能回填旧诊断。"""
    original = _failure().attempt_results[0]
    previous = [replace(original, attempt_number=number) for number in range(1, 7)]
    timeout = replace(
        original,
        failure_phase="evidence",
        detail="Realistic Validation evidence check failed.\n"
        "Realistic Validation item 1 timed out when keda re-ran its command (>300s): "
        "demo serve. token=private-value",
    )
    failures = iter([previous, [timeout] if has_record else []])

    def execute(_request):
        raise MaxRetriesExceededError(next(failures))

    monkeypatch.setattr(
        diagnosis,
        "diagnose_delivery_recovery",
        lambda *_: diagnosis.RecoveryDecision("continue", "setup", "missing SDK", "install SDK"),
    )
    with pytest.raises(diagnosis.DiagnosedRecoveryError) as caught:
        diagnosis.execute_with_recovery_diagnosis(request_context, execute)
    reported = caught.value
    assert "missing SDK" in reported.attempt_results[5].detail
    assert "missing SDK" not in str(reported)
    assert "private-value" not in str(reported)
    if has_record:
        assert "Failed after 7 attempts." in str(reported)
        assert "item 1 timed out" in reported.decision.evidence
        assert "(>300s): demo serve" in reported.decision.evidence
        assert "自行退出" in reported.decision.next_action
        assert reported.attempt_results[-1].attempt_number == 1
        # 外层候选调度器会在异常构造完成后合并上一个执行器的记录。
        reported.attempt_results = [replace(original, agent="previous"), *reported.attempt_results]
        assert "Failed after 8 attempts." in str(reported)
    else:
        assert "Failed after 6 attempts." in str(reported)
        assert "待确认" in reported.decision.evidence
        assert "action=uncertain" not in reported.attempt_results[-1].detail


@pytest.mark.parametrize("action, expected_calls", [("switch", 2), ("uncertain", 1)])
def test_fallback_requires_diagnosis_and_does_not_reset_budget(
    request_context, action, expected_calls
):
    """真实回退调度器只执行批准的交接，备用执行器不得获得新的一整轮预算。"""
    config = replace(
        request_context.config,
        runner=RunnerConfig(
            agent_fallback_order=("codex", "claude"),
            max_recovery_attempts=2,
        ),
    )
    calls = []
    decision = diagnosis.RecoveryDecision(
        action, "different approach", "auth.log", "repair assertion"
    )

    def process(*, agent, **kwargs):
        calls.append((agent, kwargs.get("config")))
        if agent == "codex":
            exhausted = _failure()
            exhausted.attempt_results *= 3
            raise diagnosis.DiagnosedRecoveryError(exhausted, decision)

        def complete(next_request):
            assert "Dashboard" in next_request.prompt_override
            assert "repair assertion" in next_request.prompt_override
            return AgentCommitResult([], [])

        diagnosis.execute_with_recovery_diagnosis(
            replace(request_context, selected_agent=agent, config=kwargs["config"]),
            complete,
        )

    if action == "switch":
        assert (
            run_issue_with_agent_fallback(
                issue=request_context.issue,
                config=config,
                agent="codex",
                process_for_agent=process,
            )
            == "claude"
        )
        assert calls[-1][1].runner.max_recovery_attempts == 0
    else:
        with pytest.raises(diagnosis.DiagnosedRecoveryError):
            run_issue_with_agent_fallback(
                issue=request_context.issue,
                config=config,
                agent="codex",
                process_for_agent=process,
            )
    assert len(calls) == expected_calls

    def independent(next_request):
        assert next_request.prompt_override is None
        return AgentCommitResult([], [])

    diagnosis.execute_with_recovery_diagnosis(request_context, independent)


def test_diagnosis_runs_real_local_executor(request_context):
    """通过真实子进程验证提示词传递与解码；本地脚本替代模型，不验证供应商沙箱。"""
    import sys

    from backend.infrastructure.process_runner import SubprocessRunner

    script = (
        "import json,sys; from pathlib import Path; "
        "prompt=sys.stdin.read(); "
        "assert 'Dashboard' in prompt; "
        "assert Path('failure.txt').read_text(encoding='utf-8') == 'login denied'; "
        "print(json.dumps(dict(action='human', reason='account access denied', "
        "evidence='failure.txt', next_action='restore test account access')))"
    )
    (request_context.worktree_path / "failure.txt").write_text("login denied", encoding="utf-8")
    profile = AgentProfileSpec(
        args=("-c", script),
        prompt_delivery="stdin",
        read_only=True,
        read_only_enforced=True,
    )
    agents = {
        name: replace(spec, bin=sys.executable, profiles={"generate": profile})
        for name, spec in request_context.config.agents.items()
    }
    local_request = replace(
        request_context,
        config=replace(request_context.config, agents=agents),
        process_runner=SubprocessRunner(),
    )
    decision = diagnosis.diagnose_delivery_recovery(local_request, _failure())
    assert decision.action == "human", decision
    assert decision.evidence == "failure.txt"


def test_diagnosis_preserves_lost_claim(request_context, monkeypatch):
    """认领丢失优先终止，不被诊断失败降级吞掉。"""
    from backend.core.use_cases.agent_runner_claim_lease import ClaimLeaseLost

    monkeypatch.setattr(
        diagnosis,
        "resolve_profile_spec",
        lambda *_: AgentProfileSpec(read_only=True, read_only_enforced=True),
    )

    def lose_claim(*_args, **_kwargs):
        raise ClaimLeaseLost("ownership lost")

    monkeypatch.setattr(invocation, "run_agent_with_prompt", lose_claim)
    with pytest.raises(ClaimLeaseLost):
        diagnosis.diagnose_delivery_recovery(request_context, _failure())


@pytest.mark.parametrize("action", ["switch", "uncertain"])
def test_stalled_diagnosis_keeps_publication_boundary(request_context, monkeypatch, action):
    """停滞获准换人也不得变成耗尽异常，避免误发布失败 Draft PR。"""
    from backend.core.use_cases.agent_runner_check_result import CheckActionDirective
    from backend.core.use_cases.agent_runner_failure import RecoveryStalledError

    def execute(_request):
        raise RecoveryStalledError(
            CheckActionDirective("recovery_stalled", "same failure", "inspect log"),
            _failure().attempt_results,
        )

    monkeypatch.setattr(
        diagnosis,
        "diagnose_delivery_recovery",
        lambda *_: diagnosis.RecoveryDecision(action, "reason", "evidence", "next"),
    )
    with pytest.raises(diagnosis.DiagnosedStalledRecoveryError) as caught:
        diagnosis.execute_with_recovery_diagnosis(request_context, execute)
    assert not isinstance(caught.value, MaxRetriesExceededError)
    assert caught.value.decision.action == action


def test_parse_recovery_decision_extracts_json_after_prose_prefix():
    """监督输出在最终 JSON 前带说明文本时，仍能提取有效决策对象。"""
    payload = {
        "action": "continue",
        "reason": "前几轮是证据门禁串行打断，剩余路径清晰",
        "evidence": "tasks/evidence/issue-199/evidence.json",
        "next_action": "一次补齐截图与清单并重试",
    }
    raw_output = (
        "我会只读核对最新证据目录与 PRD 清单，确认是否可继续自动恢复。\n"
        f"{json.dumps(payload, ensure_ascii=False)}\n"
    )
    decision = diagnosis.parse_recovery_decision(raw_output)
    assert decision.action == "continue"
    assert decision.reason == payload["reason"]
    assert decision.evidence == payload["evidence"]
    assert decision.next_action == payload["next_action"]


def test_parse_recovery_decision_uses_last_valid_object_and_ignores_noise():
    """前置噪声花括号或中间不完整对象不影响末尾最终 JSON 的解析。"""
    earlier_payload = {
        "action": "switch",
        "reason": "初步猜测需要切换",
        "evidence": "draft.log",
        "next_action": "先复核",
    }
    final_payload = {
        "action": "human",
        "reason": "缺少外部凭证，无法自动补齐",
        "evidence": "auth.log:12",
        "next_action": "请人工配置凭证后重试",
    }
    raw_output = (
        '检查日志中的片段 {not valid json} 与不完整结构 {"action": "switch"}。\n'
        f"中间结论：{json.dumps(earlier_payload, ensure_ascii=False)}\n"
        f"最终结论：\n```json\n{json.dumps(final_payload, ensure_ascii=False)}\n```\n"
        "以上为全部核查结果。"
    )
    decision = diagnosis.parse_recovery_decision(raw_output)
    assert decision.action == "human"
    assert decision.evidence == "auth.log:12"


@pytest.mark.parametrize(
    ("strategy", "issue_number", "consumed", "expected"),
    [
        ("resume", 182, 0, "latest"),
        ("resume", 99, 0, None),
        ("resume", 182, 1, None),
        ("fresh", 182, 0, None),
    ],
)
def test_continue_rechecks_current_session(
    request_context, monkeypatch, strategy, issue_number, consumed, expected
):
    """追加轮仅可使用原执行结束时仍有资格的最新会话。"""
    from backend.core.use_cases.agent_runner_session_store import (
        AgentSessionScope,
        save_agent_session_record,
    )

    decision = diagnosis.parse_recovery_decision(
        json.dumps(
            {
                "action": "continue",
                "reason": "new evidence",
                "evidence": "run.log",
                "next_action": "check result",
                "session_strategy": strategy,
            }
        )
    )
    monkeypatch.setattr(diagnosis, "diagnose_delivery_recovery", lambda *_: decision)

    def execute(current):
        if current.prompt_override is None:
            save_agent_session_record(
                current.worktree_path,
                agent_name=current.selected_agent,
                session_id="latest",
                scope=AgentSessionScope(issue_number=issue_number),
                timeout_resume_count=consumed,
            )
            raise _failure()
        assert current.resume_session_id == expected
        assert current.prompt_override.count("[kc-recovery-decision]") == 1
        return AgentCommitResult([], [])

    diagnosis.execute_with_recovery_diagnosis(request_context, execute)


def test_environment_block_after_targeted_retry_keeps_history(request_context, monkeypatch):
    """追加尝试仍无法启动验证环境时，保留新证据并停止自动重跑。"""
    calls = []

    def execute(current):
        calls.append(current)
        if len(calls) == 1:
            raise _failure()
        raise MaxRetriesExceededError(
            [
                AttemptResult(
                    1,
                    FailureType.ENVIRONMENT_BLOCKED,
                    False,
                    "vite UND_ERR_SOCKET",
                    failure_phase="agent",
                )
            ]
        )

    monkeypatch.setattr(
        diagnosis,
        "diagnose_delivery_recovery",
        lambda *_: diagnosis.RecoveryDecision(
            "continue", "check service", "local log", "retry vite"
        ),
    )
    with pytest.raises(HumanActionRequiredError) as blocked:
        diagnosis.execute_with_recovery_diagnosis(request_context, execute)
    assert len(calls) == 2
    assert len(blocked.value.attempt_results) == 2
    assert blocked.value.directive.block_type == "environment_blocked"
    assert "UND_ERR_SOCKET" in blocked.value.directive.summary
    assert "Dashboard" not in blocked.value.directive.summary


@pytest.mark.parametrize("published", [True, False])
def test_claim_snapshot_precedes_first_execution(request_context, monkeypatch, published):
    """生产入口冻结发布版本，首次执行改写后诊断和追加执行沿用原文或未知。"""
    relative = "tasks/pending/goal.md"
    path = request_context.worktree_path / relative
    path.parent.mkdir(parents=True)
    original = "## Acceptance Checklist\n- [ ] offline export"
    changed = original.replace("[ ]", "[~]")
    path.write_text(changed, encoding="utf-8")
    sha = "a" * 40
    body = (
        f"PRD path: `{relative}`\n"
        f"<!-- kc:prd-publication version=1 state=published queue_ready=true branch=issue-182 commit={sha} -->"
    )
    request = replace(request_context, issue=replace(request_context.issue, body=body))
    expected = original if published else None
    snapshots = []

    def run(command, **kwargs):
        if command[:2] == ["git", "show"]:
            assert not snapshots
            assert command[2] == f"{sha}:{relative}"
            return CommandResult(
                tuple(command), int(not published), original if published else "", ""
            )
        return CommandResult(tuple(command), 0, "", "")

    def execute(current):
        snapshots.append(current.recovery_prd_baseline)
        path.write_text("## Acceptance Checklist\n", encoding="utf-8")
        raise _failure()

    def diagnose(current, failure):
        assert current.recovery_prd_baseline == expected
        assert current.recovery_prd_source == f"{sha}:{relative}"
        return diagnosis.RecoveryDecision(
            "continue", "缺少账号，已完成导出", "sample.json ghp_privateToken", "管理员授权"
        )

    monkeypatch.setattr(request.process_runner, "run", run)
    monkeypatch.setattr(execution_loop, "run_commit_workflow", execute)
    monkeypatch.setattr(diagnosis, "diagnose_delivery_recovery", diagnose)
    with pytest.raises(diagnosis.DiagnosedRecoveryError) as error:
        execution_loop.run_commit_with_diagnosis(request)
    assert snapshots == [expected, expected]
    summary = str(error.value)
    assert summary.startswith("首要缺口：verification · Dashboard not found")
    assert "此前诊断（未复核）" in summary
    assert "上次只读诊断，待复核" not in summary
    assert all(label in summary for label in ("缺少账号", "管理员授权", "最近错误", "sample.json"))
    assert "privateToken" not in summary


@pytest.mark.parametrize(
    "outputs", [{}, {"failed_phase": "prd_delivery"}, {"recovery_focus": "baseline"}]
)
def test_resolved_baseline_supersedes_stale_handoff(request_context, outputs):
    """接续时只有已读回原文及其来源，才可替换旧的基线错误。"""
    from backend.core.use_cases.agent_runner_feedback import format_prd_delivery_failure
    from backend.core.use_cases.agent_runner_prd_claim import BASELINE_UNKNOWN
    from backend.core.use_cases.agent_runner_recovery_context import recovery_task

    summary = format_prd_delivery_failure(BASELINE_UNKNOWN)
    if "failed_phase" in outputs:
        summary = "The same PRD failure recurred with no worktree changes.\n" + summary
    missing = replace(request_context, recovery_prd_source="abc:tasks/pending/goal.md")
    assert recovery_task(missing, outputs, summary) == ("baseline", summary)
    restored = replace(missing, recovery_prd_baseline="## Acceptance Checklist\n- [ ] export")
    focus, note = recovery_task(restored, outputs, summary)
    assert focus == "implementation" and BASELINE_UNKNOWN not in note
    assert recovery_task(restored, {"failed_phase": "verification"}, summary) == (
        "verification",
        summary,
    )
    assert recovery_task(restored, {"recovery_focus": "evidence"}, summary) == ("evidence", summary)
    assert recovery_task(restored, {}, summary + "\nAssertionError")[0] == "verification"
    assert recovery_task(restored, {"failed_phase": "evidence"}, summary) == ("evidence", summary)


def test_prd_proof_selects_one_verified_path(request_context, monkeypatch):
    """多文件交付要完整核对，但成功凭据只能选择一个真实路径。"""
    from backend.core.use_cases.agent_runner_prd_claim import PrdClaim, PrdImplementationError

    paths = {"first.py", "second file.py"}
    for path in paths:
        (request_context.worktree_path / path).write_text("pass", encoding="utf-8")
    replies = iter(["first.py second file.py", "second file.py"])

    def supervise(_request, prompt):
        assert "只返回一个" in prompt and "不得列举" in prompt
        assert all(path in prompt for path in paths)
        return next(replies)

    monkeypatch.setattr(diagnosis, "readonly_supervisor", supervise)
    claim = PrdClaim(request_context, "abc:goal.md")
    with pytest.raises(PrdImplementationError):
        claim.confirm_implementation(paths, "goal.md")
    claim.confirm_implementation(paths, "goal.md")


@pytest.mark.parametrize(
    "reply",
    [
        "UNKNOWN",
        "UNKNOWN {",
        'UNKNOWN {"gap":7,"next":"bad"}',
        "UNKNOWN " + "x" * 4097,
        "src/unknown.py",
    ],
)
def test_untrusted_proof_cannot_approve_or_inject_hints(request_context, monkeypatch, reply):
    """兼容旧回复并拒绝畸形线索，现存但未变更的文件也不能授权通过。"""
    from backend.core.use_cases.agent_runner_prd_claim import PrdClaim, PrdImplementationError

    target = request_context.worktree_path / "src/unknown.py"
    target.parent.mkdir()
    target.write_text("pass", encoding="utf-8")
    monkeypatch.setattr(diagnosis, "readonly_supervisor", lambda *_: reply)
    with pytest.raises(PrdImplementationError) as caught:
        PrdClaim(request_context, "abc:goal.md").confirm_implementation(
            {"src/changed.py"}, "goal.md"
        )
    assert not caught.value.hint and not caught.value.kind.is_closeout_eligible


@pytest.mark.parametrize("action", ["continue", "switch"])
def test_diagnosis_preserves_implementation_focus(request_context, monkeypatch, action):
    """继续和换执行器都应保留原门禁分类与脱敏线索，不把交付缺口改派为检查失败。"""
    from backend.core.shared.models.commit_recovery import commit_parameters
    from backend.core.use_cases.agent_runner_prd_claim import PrdImplementationError

    request_context = request_context.bind_commit_definition()
    settings = commit_parameters(request_context.commit_definition, "delivery.implement")
    settings["recovery_policy"]["max_repairs"] = 1
    settings["recovery_policy"]["implementation"] = "先接回生产菜单入口"

    decision = diagnosis.RecoveryDecision(action, "缺失入口", "导出测试", "接入导出")
    monkeypatch.setattr(diagnosis, "diagnose_delivery_recovery", lambda *_: decision)
    config = replace(
        request_context.config,
        runner=RunnerConfig(agent_fallback_order=("codex", "claude"), max_recovery_attempts=5),
    )
    calls = []
    failure = _failure()
    failure.attempt_results[0] = replace(failure.attempt_results[0], failure_phase="prd_delivery")

    def execute(current):
        calls.append(current.selected_agent)
        if len(calls) == 1:
            raise failure from PrdImplementationError(
                "未核实实现",
                proof='UNKNOWN {"gap":"缺少菜单绑定","next":"核对路由 --token hidden_key"}',
            )
        assert current.recovery_limit == 0
        assert "先接回生产菜单入口" in current.prompt_override
        assert "缺少菜单绑定" in current.prompt_override
        assert "hidden_key" not in current.prompt_override
        assert "Prioritize the latest failed check" not in current.prompt_override
        return AgentCommitResult([], [])

    def process(*, agent, **kwargs):
        current = replace(
            request_context, selected_agent=agent, config=kwargs.get("config", config)
        )
        diagnosis.execute_with_recovery_diagnosis(current, execute)

    run_issue_with_agent_fallback(
        issue=request_context.issue, config=config, agent="codex", process_for_agent=process
    )
    assert calls == ["codex", "claude" if action == "switch" else "codex"]
    assert "缺少菜单绑定" not in failure.attempt_results[0].detail


def test_latest_group_survives_exhaustion(request_context, monkeypatch):
    """最后一次核实覆盖旧目标，提示不进入持久化的审核标识。"""
    from backend.core.use_cases.agent_runner_prd_claim import PrdImplementationError
    from backend.core.use_cases.prd_findings import ReviewHistory

    def denied(gap):
        return PrdImplementationError(
            "未通过",
            proof="UNKNOWN "
            + json.dumps(
                {
                    "id": "FR-1.entry",
                    "gap": gap,
                    "next": "核实 --token xyz",
                    "related": [{"id": "FR-2", "gap": "新建归属", "next": "补测试"}],
                }
            ),
        )

    history = ReviewHistory()
    initial = history.observe(denied("缺少入口").findings, passed=False)
    latest = denied("新结果 --token xyz")
    current = history.observe(latest.findings, passed=False)
    assert initial["finding_ids"] == current["repeated_ids"]
    assert "新建归属" in latest.hint and "xyz" not in latest.hint
    assert "新建归属" not in str(current)
    assert not history.observe((), passed=False)["resolved_ids"]
    assert history.observe((), passed=True)["resolved_ids"] == initial["finding_ids"]

    def execute(request):
        if request.prompt_override:
            assert "新建归属" in request.prompt_override
            raise _failure() from latest
        raise _failure() from denied("旧缺口")

    monkeypatch.setattr(
        diagnosis,
        "diagnose_delivery_recovery",
        lambda *_: diagnosis.RecoveryDecision("continue", "旧目标", "旧证据", "旧建议"),
    )
    with pytest.raises(diagnosis.DiagnosedRecoveryError) as caught:
        diagnosis.execute_with_recovery_diagnosis(request_context, execute)
    report = str(caught.value)
    assert (
        "新结果" in report and "2 项" in report and "旧目标" not in report and "xyz" not in report
    )
    from backend.core.use_cases.agent_runner_events import parse_latest_failure
    from backend.core.use_cases.agent_runner_failure_format import format_failure_comment

    comment = format_failure_comment(caught.value, caught.value.attempt_results)
    diagnostic = parse_latest_failure([comment])
    assert diagnostic and "新结果" in diagnostic.summary and "旧目标" not in diagnostic.summary


@pytest.mark.parametrize(
    "related",
    ["bad", [None], [{"id": "FR-1", "gap": "A", "next": "B"}] * 2, [{"gap": "A", "next": "B"}] * 6],
)
def test_bad_findings_do_not_grant_recovery(related):
    from backend.core.use_cases.prd_findings import parse_findings

    assert not parse_findings(
        "UNKNOWN " + json.dumps({"gap": "one", "next": "two", "related": related})
    )


@pytest.mark.parametrize(
    "extra",
    [
        '"action":"pass"',
        '"action":"retry","action":"repair_self"',
        '"action":"delegate"',
        '"action":"other"',
        '"action":"retry","target":"peer"',
        '"action":"repair_self","command":"echo injected"',
        '"related":[{"gap":"other","next":"fix","action":"delegate"}]',
    ],
)
def test_invalid_review_never_becomes_legacy(extra):
    """冲突、隐藏操作和未知字段不触发默认返工。"""
    from backend.core.use_cases.prd_findings import parse_review

    proof = 'UNKNOWN {"gap":"edit","next":"fix","reason":"known",' + extra + "}"
    review = parse_review(proof)
    assert review.status == "invalid" and review.decision is None and review.error


def test_review_protocol_length_and_legacy():
    """总长度包括动作及其依据，超长整条拒绝。"""
    from backend.core.use_cases.prd_findings import parse_review

    assert parse_review("UNKNOWN").status == "legacy"
    assert parse_review('UNKNOWN {"gap":"edit","next":"fix"}').status == "legacy"
    proof = 'UNKNOWN {"gap":"edit","next":"fix","action":"repair_self","reason":"x"}'
    exact = proof[:-2] + "x" * (4096 - len(proof)) + '"}'
    assert parse_review(exact).decision.action == "repair_self"
    assert parse_review(exact + " ").status == "invalid"


def test_supervisor_returns_actual_selection_and_rejects_failed_process(
    request_context, monkeypatch
):
    """判定只依赖本次成功执行的身份和输出。"""
    from backend.core.shared.models.agent_model_preset import ModelSelection
    from backend.core.use_cases import lifecycle_agent_resolution, run_agent_once

    selected = ModelSelection("codex", "fixture", "low", "local")
    monkeypatch.setattr(
        lifecycle_agent_resolution, "resolve_lifecycle_agent", lambda *a, **kw: "codex"
    )
    monkeypatch.setattr(
        lifecycle_agent_resolution, "resolve_lifecycle_model_selection", lambda *a, **kw: selected
    )
    calls = []

    def invoke(*args, **options):
        calls.append((args, options))
        return CommandResult(("fixture",), len(calls) - 1, "editor.py", "")

    monkeypatch.setattr(run_agent_once, "run_agent_with_prompt", invoke)
    reply = diagnosis.readonly_supervisor(
        request_context, "inspect", prepare=lambda actor: actor.agent
    )
    assert reply == diagnosis.SupervisorReply("editor.py", "codex", selected)
    assert calls[0][0][1] == "inspectcodex" and calls[0][1]["profile"] == "generate"
    with pytest.raises(RuntimeError, match="异常退出"):
        diagnosis.readonly_supervisor(request_context, "inspect")


def test_secondary_inspection_cannot_replace_authorized_route(request_context, monkeypatch):
    """收尾和本地复查不得借未知回复创建或替换已有授权。"""
    from backend.core.use_cases.agent_runner_prd_claim import PrdClaim, PrdImplementationError
    from backend.core.use_cases.delivery_node_record import capture_delivery_outputs

    previous = {"repair_action": "retry", "review_round": 2}
    with capture_delivery_outputs(previous):
        for action in ("delegate", "repair_self"):
            payload = {"action": action, "gap": "a", "next": "b", "reason": "known"}
            if action == "delegate":
                payload["target"] = "peer"
            monkeypatch.setattr(
                diagnosis,
                "readonly_supervisor",
                lambda *_: diagnosis.SupervisorReply(
                    "UNKNOWN " + json.dumps(payload), "codex", None
                ),
            )
            with pytest.raises(PrdImplementationError, match="未启用"):
                PrdClaim(request_context, "abc:task.md").confirm_implementation(
                    {"editor.py"}, "task.md"
                )
    assert previous == {"repair_action": "retry", "review_round": 2}


def test_repair_decision_uses_only_terminal_codex_message(tmp_path):
    """真实中继必须隔离旧消息、工具调用、标准错误与最终消息。"""
    import sys
    from dataclasses import replace
    from backend.core.shared.interfaces.agent_output_protocol import OutputRelayRequest
    from backend.core.use_cases.repair_decision import final_reply
    from backend.engines.agent_runner.output_protocols.codex_json_lines import (
        CodexJsonLinesOutputProtocol,
    )

    current = 'UNKNOWN {"action":"repair_self","reason":"fix","gap":"edit","next":"check"}'
    events = [
        {"type": "item.completed", "item": entry}
        for entry in [
            {"type": "agent_message", "text": "旧的 blocked"},
            {"type": "command_execution", "command": "read file"},
            {"type": "agent_message", "text": current},
        ]
    ]
    script = (
        "import sys\n"
        + "".join(f"print({json.dumps(e)!r})\n" for e in events)
        + "print('log',file=sys.stderr)"
    )
    response = CodexJsonLinesOutputProtocol().relay(
        OutputRelayRequest(argv=(sys.executable, "-c", script), cwd=tmp_path, collect_stdout=True)
    )
    assert "read file" in response.stdout and "旧的 blocked" in response.stdout
    assert final_reply(response) == current
    assert not final_reply(replace(response, observed_reply=None))
    assert not final_reply(replace(response, stdout=response.stdout + "[agent tool] read"))
    assert final_reply(replace(response, output_protocol="plain", stdout="UNKNOWN")) == "UNKNOWN"


def test_readonly_supervisor_allows_declared_read_only_without_enforcement(
    request_context, monkeypatch
):
    """串行监督放行声明 read_only=True 的 generate profile，仍拒绝非只读 profile。"""
    from backend.core.use_cases import lifecycle_agent_resolution, run_agent_once

    monkeypatch.setattr(
        lifecycle_agent_resolution, "resolve_lifecycle_agent", lambda *a, **kw: "kimi"
    )
    monkeypatch.setattr(
        lifecycle_agent_resolution, "resolve_lifecycle_model_selection", lambda *a, **kw: None
    )
    monkeypatch.setattr(
        run_agent_once,
        "run_agent_with_prompt",
        lambda *_args, **_kwargs: CommandResult(("kimi",), 0, "editor.py", ""),
    )

    monkeypatch.setattr(
        diagnosis,
        "resolve_profile_spec",
        lambda *_: AgentProfileSpec(read_only=True, read_only_enforced=False),
    )
    reply = diagnosis.readonly_supervisor(request_context, "inspect")
    assert reply == diagnosis.SupervisorReply("editor.py", "kimi", None)

    monkeypatch.setattr(
        diagnosis,
        "resolve_profile_spec",
        lambda *_: AgentProfileSpec(read_only=False, read_only_enforced=False),
    )
    with pytest.raises(ValueError, match="不具备只读能力"):
        diagnosis.readonly_supervisor(request_context, "inspect")


@pytest.mark.parametrize("changed", ["same", "tree", "branch", "issue"])
def test_executor_handoff_rechecks_identity(request_context, monkeypatch, changed):
    """已获准的候选只接收当前诊断，不得继承旧令牌或上一版本的失败。"""
    from backend.core.use_cases.delivery_diagnosis import DiagnosisChain
    from backend.core.use_cases.agent_runner_recovery_context import check_identity

    chain = DiagnosisChain()
    chain.check_identity = check_identity(request_context, "same")
    chain.check_excerpt = "input: '   ' expected grok-4.7 actual null"
    monkeypatch.setattr(
        "backend.core.use_cases.agent_runner_commit.worktree_change_fingerprint",
        lambda *_: "different" if changed == "tree" else "same",
    )
    candidate = replace(request_context, selected_agent="claude", diagnosis_chain=chain)
    if changed == "issue":
        candidate = replace(candidate, issue=replace(candidate.issue, number=77321))
    if changed == "branch":
        candidate = replace(candidate, expected_branch="other")
    decision = diagnosis.RecoveryDecision(
        "continue", "review", "local", "检查模型名回退", target_node="implement"
    )
    handoff = diagnosis.RecoveryHandoff.from_failure(_failure(), decision)
    prompt = diagnosis._with_recovery_prompt(candidate, handoff).prompt_override
    assert ("检查模型名回退" in prompt) == (changed == "same")
    assert ("input: '   ' expected grok-4.7 actual null" in prompt) == (changed == "same")
    assert "Dashboard not found" not in prompt
