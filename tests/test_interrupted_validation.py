"""已认领的显式交付图在检查期间失联后的回收与隔离。"""

import os
import socket
from dataclasses import replace
from datetime import UTC, datetime, timedelta

import pytest

from backend.core.shared.models.agent_runner import (
    AppConfig,
    PublishRecoveryRequest,
    RepositoryRunContext,
)
from backend.core.shared.models.workflow import WorkflowNodeState, WorkflowRunState
from backend.core.use_cases import (
    agent_runner_factory,
    agent_runner_issue_control,
    interrupted_validation,
)
from backend.core.use_cases.agent_runner_claim_lease import with_claim_lease
from backend.core.use_cases.agent_runner_reclaim import format_claim_marker
from backend.core.use_cases.issue_workspace import resolve_issue_branch
from backend.core.use_cases.recover_publish import recover_publish_issue
from backend.core.use_cases.run_agent_repositories_once import process_resumable_workflows
from backend.core.use_cases.workflow_execution import WorkflowExecutionService
from backend.engines.agent_runner.workflow_capabilities import workflow_capability_catalog
from backend.infrastructure.persistence.console_store import SqliteConsoleStore
from backend.infrastructure.persistence.console_store_workflows import SqliteWorkflowRunStore
from tests.conftest import FakeGitHubClient, FakeProcessRunner
from tests.support.agent_runner import worktree_site_response


@pytest.mark.parametrize(
    "case",
    [
        "daemon",
        "manual",
        "ready",
        "live",
        "remote",
        "pid",
        "excluded",
        "other_run",
        "publish",
        "head",
        "locked",
        "hold",
        "off",
    ],
)
def test_validation_recovery(tmp_path, monkeypatch, case):
    """用真实冻结模板和 SQLite 对照本机失联、续租、换人、占用及未知发布。"""
    store = SqliteWorkflowRunStore(tmp_path / "runs.db")
    monkeypatch.setattr(agent_runner_factory, "create_workflow_run_store", lambda: store)
    monkeypatch.setattr(
        agent_runner_factory,
        "create_console_store",
        lambda: SqliteConsoleStore(tmp_path / "history.db"),
    )
    monkeypatch.setattr(
        agent_runner_issue_control, "autopilot_hold_blocks", lambda **_: case == "hold"
    )
    monkeypatch.setattr(interrupted_validation, "current_machine_id", lambda: "local")
    client = FakeGitHubClient()
    config = AppConfig()
    client.set_issue_labels(7, (config.labels.ready if case == "ready" else config.labels.running,))
    issue = client.get_issue(7)
    graph = agent_runner_factory.create_workflow_definition_service().builtin("delivery")
    service = WorkflowExecutionService(store, workflow_capability_catalog(), {})
    run = service.start_run(
        repository_id="repo",
        issue_number=7,
        workflow_definition=graph,
        trigger_inputs={"issue_number": 7, "url": issue.url},
        selection_source="manual",
        current_commit="abc",
    )
    assert store.claim_run(run.run_id)
    claim = store.claim_next_execution(run.run_id)
    step = claim.model_copy(
        update={
            "execution_id": "step",
            "node_id": "publish" if case == "publish" else "check",
            "state": WorkflowNodeState.PENDING,
        }
    )
    store.finish_execution(
        claim.model_copy(update={"state": WorkflowNodeState.SUCCEEDED}),
        [step],
        WorkflowRunState.RUNNING,
    )
    assert store.claim_next_execution(run.run_id)
    store.start_attempt(step.execution_id, None, None)
    if case != "locked":
        store.release_run(run.run_id)
    stamp = datetime.now(UTC) - timedelta(seconds=0 if case == "live" else 3600)
    owner = "other" if case == "other_run" else run.run_id
    marker = format_claim_marker(
        socket.gethostname(),
        os.getpid() if case == "pid" else 2147483646,
        started_at=stamp,
        agent="auto",
    )
    client.comment_issue(
        7,
        with_claim_lease(
            marker + f'\n<!-- kc:claim-session run="workflow:{owner}" -->',
            machine_id="remote" if case == "remote" else "local",
            ttl_seconds=1200,
            renewed_at=stamp,
        ),
    )
    client._issue_comment_updated_at[1] = stamp
    responses = worktree_site_response(tmp_path, 7)
    response = next(iter(responses.values()))
    responses[("git", "branch", "--show-current")] = replace(
        response, stdout=resolve_issue_branch(tmp_path, issue)
    )
    responses[("git", "rev-parse", "HEAD")] = replace(
        response, stdout="changed" if case == "head" else "abc"
    )
    runner = FakeProcessRunner(responses)

    def poll():
        return process_resumable_workflows(
            context=RepositoryRunContext("repo", "repo", tmp_path, config),
            github_client=client,
            process_runner=runner,
            content_generator=None,
            may_recover_check=lambda number: case != "off"
            and not (case == "excluded" and number == 7),
        )

    if case == "manual":
        recover_publish_issue(
            request=PublishRecoveryRequest(7),
            repo_path=tmp_path,
            config=config,
            github_client=client,
            process_runner=runner,
            repo_id="repo",
        )
    if case in {"daemon", "manual", "ready"}:
        assert poll() == set()
        assert poll() == set()
        assert store.get_run(run.run_id).state == "failed"
        assert store.list_attempts(run.run_id)[-1].state == "failed"
        assert config.labels.ready in client.get_issue(7).labels
        assert len(client.list_issue_comments(7)) == (1 if case == "ready" else 2)
    else:
        assert poll() == {7}
        assert store.get_run(run.run_id).state == "running"
        assert config.labels.running in client.get_issue(7).labels
        assert len(client.list_issue_comments(7)) == 1
