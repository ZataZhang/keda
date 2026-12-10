"""数字员工的真实 CLI 闭环与双向 Webhook 回归。"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from backend.core.shared.models.digital_employee import WebhookDelivery
from backend.core.use_cases.digital_employee_actor import EmployeeActor
from backend.core.use_cases.digital_employees import DigitalEmployeeService
from backend.infrastructure.persistence.console_store_employees import (
    SqliteDigitalEmployeeStore,
)
from backend.infrastructure.webhook_dispatcher import WebhookDispatcher

_RENDER_SCRIPT = (
    "from pathlib import Path; Path('artifact.txt').write_text('frame', encoding='utf-8')"
)
_PIPELINE_NODES = [
    {
        "id": "start",
        "name": "开始",
        "kind": "tool",
        "capability": "tool.command",
        "parameters": {"argv": [sys.executable, "-c", "print('started')"]},
    },
    {
        "id": "render",
        "name": "渲染",
        "kind": "tool",
        "capability": "tool.command",
        "parameters": {
            "argv": [sys.executable, "-c", _RENDER_SCRIPT],
            "expected_outputs": ["artifact.txt"],
        },
        "max_activations": 3,
    },
    {
        "id": "review",
        "name": "审片",
        "kind": "wait",
        "capability": "wait.human_review",
        "parameters": {"prompt": "请确认片头长度。"},
        "inputs": {"artifacts": {"node": "render", "output": "artifacts"}},
        "max_activations": 3,
    },
    {
        "id": "deliver",
        "name": "交付",
        "kind": "tool",
        "capability": "tool.command",
        "parameters": {"argv": [sys.executable, "-c", "print('delivered')"]},
    },
]
_PIPELINE_EDGES = [
    {"source": "start", "on_result": "succeeded", "target": "render"},
    {"source": "render", "on_result": "succeeded", "target": "review"},
    {"source": "review", "on_result": "approved", "target": "deliver"},
    {"source": "review", "on_result": "rework", "target": "render"},
]


class _EmployeeCli:
    """用隔离配置和真实 `kc` 进程执行数字员工命令。"""

    def __init__(self, directory: Path) -> None:
        self.repository = directory / "repository"
        self.repository.mkdir()
        git_executable = shutil.which("git")
        assert git_executable is not None
        subprocess.run(
            [git_executable, "init", "--quiet", str(self.repository)],
            check=True,
            capture_output=True,
        )
        self.database = directory / "history.db"
        self.executable = Path(sys.executable).parent / ("kc.exe" if os.name == "nt" else "kc")
        assert self.executable.is_file()
        self.config = directory / "config.toml"
        self.config.write_text(
            "[agent_runner.console]\n"
            f"history_db_path = {json.dumps(str(self.database))}\n"
            "[agent_runner.repositories.fixture]\n"
            f"path = {json.dumps(str(self.repository))}\n"
            "enabled = true\n",
            encoding="utf-8",
        )
        self.environment = os.environ.copy()
        self.environment["KEDACODE_CONFIG"] = str(self.config)
        self.environment["PYTHONPATH"] = str(Path(__file__).resolve().parents[1] / "src")
        self.environment["PATH"] = str(Path(git_executable).parent)
        self.environment["GH_CONFIG_DIR"] = str(directory / "empty-gh-config")
        self.environment["LOG_LEVEL"] = "WARNING"
        for variable_name in (
            "KEDACODE_SKIP_GH_AUTH_CHECK",
            "IAR_SKIP_GH_AUTH_CHECK",
            "GH_TOKEN",
            "GITHUB_TOKEN",
        ):
            self.environment.pop(variable_name, None)
        definition_path = self.repository / "employee-pipeline.json"
        definition_path.write_text(
            json.dumps(
                {
                    "id": "employee-pipeline",
                    "revision": "pending",
                    "trigger": "manual",
                    "nodes": _PIPELINE_NODES,
                    "edges": _PIPELINE_EDGES,
                }
            ),
            encoding="utf-8",
        )
        applied = subprocess.run(
            [
                str(self.executable),
                "workflow",
                "apply",
                "--create",
                "--file",
                str(definition_path),
                "--repo",
                str(self.repository),
                "--json",
            ],
            cwd=self.repository,
            env=self.environment,
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=60,
            check=False,
        )
        assert applied.returncode == 0, applied.stderr

    def call(self, *arguments: str) -> subprocess.CompletedProcess[str]:
        """启动独立的真实 CLI 进程并收集机器输出。"""
        return subprocess.run(
            [str(self.executable), "employee", *arguments, "--json"],
            cwd=self.repository,
            env=self.environment,
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=60,
            check=False,
        )


@pytest.fixture
def employee_cli(tmp_path: Path) -> _EmployeeCli:
    """每个测试使用独立仓库目录和 SQLite 文件。"""
    return _EmployeeCli(tmp_path)


def test_cli_employee_review_rework_approve_flow(employee_cli: _EmployeeCli) -> None:
    """私聊派活后停在人工审阅，返工意见触发重做，放行后交付完成。"""
    created = employee_cli.call(
        "create",
        "--id",
        "video-editor",
        "--name",
        "剪辑助手",
        "--repo-id",
        "fixture",
        "--workflow",
        "employee-pipeline",
    )
    assert created.returncode == 0, created.stderr
    assert json.loads(created.stdout)["employee"]["memory_scope"] == "employee:video-editor"

    dispatched = employee_cli.call("send", "video-editor", "把素材剪成 30 秒竖屏")
    assert dispatched.returncode == 0, dispatched.stderr
    waiting = json.loads(employee_cli.call("show", "video-editor").stdout)["employee"]
    assert waiting["actor_state"] == "waiting"
    assert waiting["active_run_id"]

    history = json.loads(employee_cli.call("history", "video-editor").stdout)["messages"]
    review_messages = [message for message in history if message["event_type"] == "human_review"]
    assert len(review_messages) == 1
    assert review_messages[0]["attachments"][0]["name"] == "artifact.txt"
    assert any(
        message["event_type"] == "milestone" and message["attachments"] for message in history
    )

    reworked = employee_cli.call("send", "video-editor", "片头太长，剪掉 3 秒")
    assert reworked.returncode == 0, reworked.stderr
    after_rework = json.loads(employee_cli.call("show", "video-editor").stdout)["employee"]
    assert after_rework["actor_state"] == "waiting"
    render_count = sum(
        1
        for message in json.loads(employee_cli.call("history", "video-editor").stdout)["messages"]
        if message["event_type"] == "milestone"
    )
    assert render_count >= 2

    approved = employee_cli.call("send", "video-editor", "/approve")
    assert approved.returncode == 0, approved.stderr
    finished = json.loads(employee_cli.call("show", "video-editor").stdout)["employee"]
    assert finished["actor_state"] == "sleeping"
    assert finished["active_run_id"] is None
    final_history = json.loads(employee_cli.call("history", "video-editor").stdout)["messages"]
    assert any(message["text"] == "任务已完成。" for message in final_history)
    listed = json.loads(employee_cli.call("list").stdout)["employees"]
    assert listed[0]["employee_id"] == "video-editor"


def test_cli_employee_negative_boundaries(employee_cli: _EmployeeCli) -> None:
    """重复创建、未知员工和缺少工作流都返回明确错误与非零退出码。"""
    first = employee_cli.call("create", "--id", "writer", "--name", "写手")
    assert first.returncode == 0, first.stderr
    duplicate = employee_cli.call("create", "--id", "writer", "--name", "写手")
    assert duplicate.returncode == 5
    assert json.loads(duplicate.stderr)["error"]

    unknown = employee_cli.call("send", "ghost", "你好")
    assert unknown.returncode == 3
    assert json.loads(unknown.stderr)["exit_code"] == 3
    assert json.loads(employee_cli.call("list").stdout)["employees"][0]["employee_id"] == "writer"

    missing_workflow = employee_cli.call(
        "create",
        "--id",
        "runner",
        "--name",
        "执行者",
        "--repo-id",
        "fixture",
        "--workflow",
        "missing-pipeline",
    )
    assert missing_workflow.returncode == 0, missing_workflow.stderr
    failed_send = employee_cli.call("send", "runner", "开始")
    assert failed_send.returncode == 0, failed_send.stderr
    history = json.loads(employee_cli.call("history", "runner").stdout)["messages"]
    assert any(message["event_type"] == "error" for message in history)


def _offline_service(tmp_path: Path) -> tuple[DigitalEmployeeService, WebhookDispatcher, list]:
    """构造带替身 Agent 与假传输的离线服务。"""
    store = SqliteDigitalEmployeeStore(tmp_path / "history.db")
    delivered: list[dict] = []
    attempts = {"count": 0}

    def transport(url: str, body: bytes, headers: dict[str, str]) -> None:
        attempts["count"] += 1
        if attempts["count"] == 1:
            raise OSError("500 simulated")
        delivered.append(json.loads(body))

    dispatcher = WebhookDispatcher(store, transport=transport, sleep=lambda seconds: None)
    # 测试显式推进投递轮次，关掉后台线程以保证断言确定。
    dispatcher.notify = lambda: None
    service = DigitalEmployeeService(store, dispatcher)
    service.bind_actor(
        EmployeeActor(
            store,
            service,
            agent_call=lambda profile, prompt: "已收到，我来处理。",
            background=False,
        )
    )
    return service, dispatcher, delivered


def test_inbound_webhook_verifies_signature_and_deduplicates(tmp_path: Path) -> None:
    """入站事件验签后唤醒员工，重复事件被幂等忽略，错误签名被拒绝。"""
    service, _dispatcher, _delivered = _offline_service(tmp_path)
    service.create_employee(employee_id="writer", name="写手")
    inbound, secret = service.register_webhook(employee_id="writer", direction="inbound")
    body = json.dumps({"text": "写一句标语"}).encode("utf-8")
    signature = WebhookDispatcher(service.store).sign(secret, body)

    accepted = service.accept_inbound_webhook(
        inbound.hook_id, event_id="evt-1", body=body, text="写一句标语", signature=signature
    )
    duplicate = service.accept_inbound_webhook(
        inbound.hook_id, event_id="evt-1", body=body, text="写一句标语", signature=signature
    )
    assert accepted is True
    assert duplicate is False
    assert service.drain_actor("writer") == 1
    channel = service.list_channels("writer")[0]
    assert [message.text for message in service.list_history(channel.channel_id)] == [
        "写一句标语",
        "已收到，我来处理。",
    ]

    with pytest.raises(PermissionError):
        service.accept_inbound_webhook(
            inbound.hook_id,
            event_id="evt-2",
            body=body,
            text="写一句标语",
            signature="sha256=invalid",
        )
    with pytest.raises(ValueError):
        service.register_webhook(employee_id="writer", direction="outgoing", url="not-a-url")


def test_outgoing_webhook_retries_with_backoff_without_blocking(tmp_path: Path) -> None:
    """出站推送失败只记录重试进度，退避到期后重试成功且签名可校验。"""
    service, dispatcher, delivered = _offline_service(tmp_path)
    service.create_employee(employee_id="writer", name="写手")
    subscription, secret = service.register_webhook(
        employee_id="writer", direction="outgoing", url="http://external.invalid/hook"
    )

    service.send_message("writer", "你好")
    service.drain_actor("writer")
    dispatcher.deliver_pending()
    deliveries = service.list_deliveries(subscription.hook_id)
    assert len(deliveries) == 1
    first_attempt = deliveries[0]
    assert first_attempt.status == "pending"
    assert first_attempt.attempts == 1
    assert first_attempt.last_error == "500 simulated"
    assert first_attempt.next_attempt_at is not None
    assert service.get_employee("writer").actor_state == "sleeping"

    due_time = first_attempt.next_attempt_at
    assert due_time is not None
    from datetime import datetime, timedelta

    later = (datetime.fromisoformat(due_time) + timedelta(seconds=1)).isoformat()
    assert dispatcher.deliver_pending(now=later) == 1
    retried = service.list_deliveries(subscription.hook_id)[0]
    assert retried.status == "delivered"
    assert retried.attempts == 2
    assert isinstance(retried, WebhookDelivery)
    assert delivered[0]["type"] == "message.created"
    signed_body = json.dumps(
        delivered[0], ensure_ascii=False, sort_keys=True, separators=(",", ":")
    ).encode("utf-8")
    assert delivered[0]["message"]["text"] == "已收到，我来处理。"
    assert dispatcher.sign(secret, signed_body).startswith("sha256=")
