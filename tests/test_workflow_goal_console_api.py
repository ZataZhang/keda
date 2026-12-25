"""工作流目标配置 API 的仓库边界、能力预览和版本冲突回归。"""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import backend.api.routes.agent_runner_workflows as workflow_routes
from backend.api.app import app
from backend.core.shared.models.workflow import WorkflowDefinition, WorkflowNode
from backend.core.use_cases.agent_runner_factory import create_workflow_definition_service
from backend.core.use_cases.workflow_definitions import (
    ApplyWorkflowRequest,
    UpdateWorkflowNodeRequest,
)


def _custom_definition(tmp_path: Path) -> WorkflowDefinition:
    service = create_workflow_definition_service()
    return service.apply(
        ApplyWorkflowRequest(
            repository_root=tmp_path,
            definition=WorkflowDefinition(
                id="goal-demo",
                revision="pending",
                trigger="manual",
                nodes=(
                    WorkflowNode(
                        id="write",
                        name="撰写周报",
                        kind="agent",
                        capability="agent.lifecycle",
                        parameters={
                            "role": "implementation",
                            "agent": "codex",
                            "instructions": "保留这段节点指令",
                        },
                    ),
                ),
            ),
            expected_revision=None,
            create_if_missing=True,
        )
    )


def _node_payload(definition: WorkflowDefinition, *, strategy: str = "auto") -> dict[str, object]:
    node = definition.nodes[0].model_dump(mode="json")
    node["parameters"]["goal"] = {
        "strategy": strategy,
        "objective": "写好周报并列出来源",
        "expected_outputs": ["reports/weekly.md"],
        "max_turns": 3,
        "token_budget": 12000,
        "no_progress_turns": 2,
    }
    return node


def _preview(strategy: str) -> dict[str, object]:
    return {
        "requested_strategy": strategy,
        "driver": "managed" if strategy != "native" else None,
        "can_save": strategy != "native",
        "selection_reason": "Codex 0.180.0 managed 已核验"
        if strategy != "native"
        else "原生 Goal 无法保证 max_turns",
        "capabilities": {
            "native": {"status": "unsupported", "reason": "原生 Goal 无法保证 max_turns"},
            "managed": {
                "status": "verified",
                "actual_version": "0.180.0",
                "reason": "入口、run 配置档和版本符合实测记录",
            },
        },
    }


@pytest.fixture
def api_context(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    definition = _custom_definition(tmp_path)
    monkeypatch.setattr(workflow_routes, "_repository_root_for", lambda repo_id: tmp_path)
    monkeypatch.setattr(
        workflow_routes,
        "preview_workflow_goal",
        lambda _runtime, _node, strategy: _preview(strategy),
    )
    monkeypatch.setattr(
        workflow_routes, "_workflow_runtime_for_definition", lambda repo_id: object()
    )
    return TestClient(app), definition


def test_patch_goal_preserves_unedited_fields_and_fresh_revision(api_context) -> None:
    client, original = api_context
    response = client.patch(
        "/api/v1/agent-runner/workflows/goal-demo/nodes/write",
        json={
            "repo_id": "isolated-repo",
            "expected_revision": original.revision,
            "node": _node_payload(original),
        },
    )
    assert response.status_code == 200, response.text
    saved = response.json()
    assert saved["definition"]["revision"] != original.revision
    parameters = saved["definition"]["nodes"][0]["parameters"]
    assert parameters["instructions"] == "保留这段节点指令"
    assert parameters["goal"]["strategy"] == "auto"
    fresh = client.get(
        "/api/v1/agent-runner/workflows/goal-demo", params={"repo_id": "isolated-repo"}
    )
    assert fresh.json()["definition"] == saved["definition"]


def test_patch_conflict_returns_latest_definition_without_overwrite(api_context) -> None:
    client, original = api_context
    url = "/api/v1/agent-runner/workflows/goal-demo/nodes/write"
    first = client.patch(
        url,
        json={
            "repo_id": "isolated-repo",
            "expected_revision": original.revision,
            "node": _node_payload(original),
        },
    )
    assert first.status_code == 200
    stale = client.patch(
        url,
        json={
            "repo_id": "isolated-repo",
            "expected_revision": original.revision,
            "node": _node_payload(original, strategy="managed"),
        },
    )
    assert stale.status_code == 409
    conflict = stale.json()
    assert conflict["current"]["definition"]["revision"] == first.json()["definition"]["revision"]
    fresh = client.get(
        "/api/v1/agent-runner/workflows/goal-demo", params={"repo_id": "isolated-repo"}
    ).json()["definition"]
    assert fresh["nodes"][0]["parameters"]["goal"]["strategy"] == "auto"


def test_builtin_node_is_read_only(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(workflow_routes, "_repository_root_for", lambda repo_id: tmp_path)
    monkeypatch.setattr(
        workflow_routes, "_workflow_runtime_for_definition", lambda repo_id: object()
    )
    client = TestClient(app)
    service = create_workflow_definition_service()
    builtin, source = service.get(tmp_path, "delivery")
    assert source == "builtin"
    node = builtin.nodes[0]
    response = client.patch(
        f"/api/v1/agent-runner/workflows/delivery/nodes/{node.id}",
        json={
            "repo_id": "isolated-repo",
            "expected_revision": builtin.revision,
            "node": node.model_dump(mode="json"),
        },
    )
    assert response.status_code == 403
    assert "只读" in response.json()["detail"]


def test_unverified_goal_is_rejected_before_save(api_context) -> None:
    client, original = api_context
    response = client.patch(
        "/api/v1/agent-runner/workflows/goal-demo/nodes/write",
        json={
            "repo_id": "isolated-repo",
            "expected_revision": original.revision,
            "node": _node_payload(original, strategy="native"),
        },
    )
    assert response.status_code == 422
    assert "max_turns" in response.json()["detail"]
    fresh = client.get(
        "/api/v1/agent-runner/workflows/goal-demo", params={"repo_id": "isolated-repo"}
    ).json()["definition"]
    assert "goal" not in fresh["nodes"][0]["parameters"]


def test_goal_capability_preview_uses_requested_strategy(api_context) -> None:
    client, _original = api_context
    response = client.get(
        "/api/v1/agent-runner/workflows/goal-demo/nodes/write/goal-capabilities",
        params={"repo_id": "isolated-repo", "strategy": "native"},
    )
    assert response.status_code == 200
    preview = response.json()
    assert preview["can_save"] is False
    assert preview["requested_strategy"] == "native"
    assert preview["capabilities"]["managed"]["actual_version"] == "0.180.0"


def test_update_request_keeps_core_service_contract(tmp_path: Path) -> None:
    original = _custom_definition(tmp_path)
    service = create_workflow_definition_service()
    updated = service.update_node(
        UpdateWorkflowNodeRequest(
            repository_root=tmp_path,
            workflow_id=original.id,
            node_id="write",
            node=WorkflowNode.model_validate(_node_payload(original)),
            expected_revision=original.revision,
        )
    )
    assert updated.nodes[0].parameters["instructions"] == "保留这段节点指令"


def test_run_detail_redaction_hides_sessions_and_full_commands() -> None:
    from backend.core.use_cases.workflow_invocations import redact_workflow_value

    raw_detail = {
        "goal": {
            "session_id": "thread-sensitive",
            "usage": {
                "lanes": {
                    "goal:thread-sensitive": {"total_tokens": 20},
                    "goal:another-sensitive": {"total_tokens": 30},
                }
            },
        },
        "steps": [{"command": "git push --force origin secret-branch"}],
        "live_session": {"attempt_id": "attempt-1", "session_id": "thread-sensitive"},
        "response": "[agent tool] command: /bin/zsh -lc 'git status --short'",
    }
    redacted = redact_workflow_value(raw_detail)
    assert redacted["response"] == "[已脱敏：包含命令记录]"
    assert redacted["goal"]["session_id"] == "[已脱敏]"
    assert redacted["live_session"] == {"attempt_id": "attempt-1", "session_id": "[已脱敏]"}
    assert list(redacted["goal"]["usage"]["lanes"]) == ["线程 1", "线程 2"]
    assert redacted["steps"][0]["command"] == "[已脱敏]"
    assert redacted["goal"]["usage"]["lanes"]["线程 1"]["total_tokens"] == 20
