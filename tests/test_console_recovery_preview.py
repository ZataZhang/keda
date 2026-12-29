"""验证恢复预览的请求边界和逐项隔离。"""

from types import SimpleNamespace
from unittest.mock import Mock

from fastapi.testclient import TestClient

from backend.api.app import create_app
from backend.api.routes import agent_runner_console_recovery as recovery

_PATH = "/api/v1/agent-runner/console/repositories/demo/recovery-preview"


def test_preview_selection(monkeypatch, tmp_path):
    """重复编号只查一次，异常和内部凭据不外泄。"""
    context = SimpleNamespace(repo_id="demo", repo_path=tmp_path, config=Mock())
    monkeypatch.setattr(recovery, "_resolve_contexts", lambda: [context])
    store = Mock()
    monkeypatch.setattr(recovery, "create_workflow_run_store", lambda: store)
    monkeypatch.setattr(recovery, "create_github_client", Mock())
    diagnose = Mock(
        side_effect=[
            RuntimeError("PRIVATE"),
            {
                "issue_number": 2,
                "plan_id": "abc",
                "safe": True,
                "reason": "token=PRIVATE",
                "claim_id": "PRIVATE",
                "history": ["PRIVATE"],
            },
        ]
    )
    monkeypatch.setattr(recovery, "build_recovery_plan", diagnose)
    client = TestClient(create_app(), base_url="http://localhost")
    response = client.post(_PATH, json={"issue_numbers": [3, 3, 2]})
    assert response.status_code == 200, response.text
    assert "PRIVATE" not in response.text
    first, second = response.json()["plans"]
    assert first == {"issue_number": 3, "safe": False, "reason": "尚未核实"}
    assert second["plan_id"] == "abc" and "claim_id" not in second
    assert [call.args[:3] for call in diagnose.call_args_list] == [
        (store, "demo", 3),
        (store, "demo", 2),
    ]
    assert not diagnose.call_args.args[3].queue_review


def test_invalid_preview(monkeypatch):
    """空选、越界、隐式转换、夹带动作及未知仓库都不读取计划。"""
    monkeypatch.setattr(recovery, "_resolve_contexts", list)
    client = TestClient(create_app(), base_url="http://localhost")
    for numbers in ([], [0], [True], ["1"], list(range(1, 23))):
        assert client.post(_PATH, json={"issue_numbers": numbers}).status_code == 422
    assert client.post(_PATH, json={"issue_numbers": [1], "action": "run"}).status_code == 422
    assert client.post(_PATH, json={"issue_numbers": [1]}).status_code == 404


def test_missing_workflow(monkeypatch, tmp_path):
    """通过正式路由和计划生成器核对无记录及跨站请求。"""
    context = SimpleNamespace(repo_id="demo", repo_path=tmp_path, config=Mock())
    monkeypatch.setattr(recovery, "_resolve_contexts", lambda: [context])
    store = Mock()
    store.latest_issue_workflow.return_value = None
    monkeypatch.setattr(recovery, "create_workflow_run_store", lambda: store)
    client = TestClient(create_app(), base_url="http://localhost")
    selection = {"issue_numbers": [785]}
    assert (
        client.post(_PATH, json=selection, headers={"Origin": "https://example.org"}).status_code
        == 403
    )
    store.latest_issue_workflow.assert_not_called()
    response = client.post(_PATH, json=selection)
    assert response.status_code == 200
    plan = response.json()["plans"][0]
    assert plan["safe"] is False and plan["action"] == "request_human"
    store.latest_issue_workflow.assert_called_once_with("demo", 785)
