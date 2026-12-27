"""验证冻结节点的执行预算、作用域隔离和失败边界。"""

from datetime import UTC, datetime, timedelta
from pathlib import Path
from subprocess import TimeoutExpired

import pytest

from backend.core.shared.models.agent_runner import AppConfig, CommandResult, IssueSummary
from backend.core.shared.models.workflow import WorkflowDefinition, WorkflowNode, WorkflowNodeKind
from backend.core.use_cases.agent_runner_resilient_invocation import run_agent_with_prompt_resilient
from backend.core.use_cases.workflow_agent_policy import (
    agent_resume_limit,
    agent_session_phase,
    agent_timeouts,
    bind_agent_budget,
)
from backend.core.use_cases.workflow_definitions import (
    WorkflowDefinitionError,
    validate_workflow_definition,
)
from backend.engines.agent_runner.workflow_capabilities import workflow_capability_catalog


def _node(policy: object, role: str = "review") -> WorkflowNode:
    return WorkflowNode(
        id="review",
        name="审核",
        kind=WorkflowNodeKind.AGENT,
        capability="agent.lifecycle",
        parameters={"role": role, "execution_policy": policy},
    )


@pytest.mark.parametrize(
    "invalid",
    [
        None,
        [],
        {"timeout_seconds": 0},
        {"timeout_seconds": True},
        {"timeout_seconds": "60"},
        {"inactivity_timeout_seconds": -1},
        {"timeout_resume_attempts": -1},
        {"timeout_seconds": None},
        {"unknown": 1},
    ],
)
def test_invalid_policy_rejected_before_execution(invalid: object) -> None:
    definition = WorkflowDefinition(
        id="policy", revision="1", trigger="manual", nodes=(_node(invalid),)
    )
    with pytest.raises(WorkflowDefinitionError, match="execution_policy"):
        validate_workflow_definition(definition, workflow_capability_catalog())


def test_policy_catalog_and_unsupported_modes() -> None:
    catalog = workflow_capability_catalog()
    for capability in catalog.values():
        expected = capability.kind == WorkflowNodeKind.AGENT or capability.id == "runner.verifier"
        assert ("execution_policy" in capability.parameters) == expected
    goal = _node({"timeout_resume_attempts": 1}, "implementation")
    goal.parameters["goal"] = {"objective": "示例"}
    with pytest.raises(ValueError, match="Goal"), bind_agent_budget(goal, "goal", None):
        pytest.fail("不支持的策略不能静默跳过")


def test_policy_precedence_and_scope_restoration() -> None:
    config = AppConfig()
    with bind_agent_budget(_node({"timeout_seconds": 75, "timeout_resume_attempts": 0}), "a", None):
        first = agent_session_phase("review")
        assert agent_timeouts(config, "review", 45, None) == (
            75,
            config.pre_pr_review.inactivity_timeout_seconds,
        )
        assert agent_resume_limit(config) == 0
        with bind_agent_budget(_node({"inactivity_timeout_seconds": 0}, "verifier"), "b", None):
            assert agent_timeouts(config, "verification", None, None) == (
                config.validation.verifier_timeout_seconds,
                None,
            )
            assert agent_resume_limit(config) == config.runner.timeout_resume_attempts
            assert first != agent_session_phase("review")
        assert agent_session_phase("review") == first
    with bind_agent_budget(_node({}, "implementation"), "c", None):
        assert agent_timeouts(config, "implementation", None, None) == (
            config.runner.timeout_seconds,
            config.runner.inactivity_timeout_seconds,
        )
    assert agent_timeouts(config, "review", 11, None) == (11, None)
    assert agent_session_phase("review") == "review"


def test_deadline_caps_each_window_and_blocks_launch() -> None:
    node = _node({"timeout_seconds": 7200})
    config = AppConfig()
    now = datetime.now(UTC)
    with bind_agent_budget(node, "limit", now + timedelta(seconds=20)):
        wall, _ = agent_timeouts(config, "review", None, None)
        assert wall and 0 < wall <= 20
    with (
        bind_agent_budget(node, "expired", now - timedelta(seconds=1)),
        pytest.raises(TimeoutError),
    ):
        agent_timeouts(config, "review", None, None)


@pytest.mark.parametrize("extra", [0, 2])
def test_resumable_review_obeys_node_budget(tmp_path: Path, extra: int) -> None:
    from backend.core.shared.interfaces.agent_runner import AGENT_SESSION_ID_ATTR_NAME
    from tests.conftest import FakeProcessRunner

    class AlwaysTimesOut(FakeProcessRunner):
        def run(self, command, **options) -> CommandResult:
            if command[0] != "codex":
                return super().run(command, **options)
            self.calls.append(list(command))
            assert options["timeout"] == 32
            assert "inactivity_timeout" not in options
            failure = TimeoutExpired(command, 32)
            setattr(failure, AGENT_SESSION_ID_ATTR_NAME, "review-session")
            raise failure

    runner = AlwaysTimesOut()
    node = _node(
        {"timeout_seconds": 32, "inactivity_timeout_seconds": 0, "timeout_resume_attempts": extra}
    )
    issue = IssueSummary(number=1, title="test", url="u", body="", labels=())
    with bind_agent_budget(node, "review", None), pytest.raises(TimeoutExpired):
        run_agent_with_prompt_resilient(
            "codex",
            "review",
            tmp_path,
            runner,
            config=AppConfig(),
            issue=issue,
            invocation_phase="review",
            timeout_seconds=5,
            inactivity_timeout_seconds=1,
        )
    calls = [cmd for cmd in runner.calls if cmd[0] == "codex"]
    assert len(calls) == 1 + extra
    assert all("review-session" in command for command in calls[1:])
