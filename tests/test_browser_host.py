"""浏览器宿主的按需启动、调用隔离、权限边界与异常回收回归。"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import ProxyHandler, Request, build_opener

import pytest

from backend.core.shared.models.browser_session import validate_browser_arguments
from backend.core.use_cases.run_agent_once import run_agent_with_prompt
from backend.core.use_cases.agent_runner_output_routing import _OutputRoutedProcessRunner
from backend.core.shared.models.agent_runner import AppConfig, CommandResult
from backend.infrastructure.browser_host import (
    BrowserHost,
    browser_host_session,
)
from backend.infrastructure.child_env import AGENT_BROWSER_ENV, build_sanitized_child_env


def _request(environment: dict[str, str], arguments: list[str]) -> dict:
    """通过真实回环通道执行一次动作。"""
    request = Request(
        environment["KC_BROWSER_URL"],
        data=json.dumps({"arguments": arguments}).encode(),
        headers={"Authorization": "Bearer " + environment["KC_BROWSER_TOKEN"]},
    )
    with build_opener(ProxyHandler({})).open(request, timeout=5) as response:
        return json.load(response)


def test_browser_host_is_lazy_isolated_and_closes_on_exception(tmp_path, monkeypatch):
    """只有 open 才调用浏览器，嵌套调用隔离身份且抛错仍关闭精确会话。"""
    invocations = []
    monkeypatch.setattr("backend.infrastructure.browser_host.Path.home", lambda *_: tmp_path)

    def run_browser(command, **kwargs):
        invocations.append((command, kwargs))
        return subprocess.CompletedProcess(command, 0, "browser output", "")

    monkeypatch.setattr(
        "backend.infrastructure.browser_host.shutil.which", lambda _: "/runtime/playwright-cli"
    )
    monkeypatch.setattr("backend.infrastructure.browser_host.subprocess.run", run_browser)
    # 浏览器宿主 runtime 必须落在测试临时 home，不能写入真实用户目录。
    monkeypatch.setattr(Path, "home", classmethod(lambda _path_class: tmp_path))
    monkeypatch.setenv("MODEL_API_KEY", "must-not-reach-browser")
    with pytest.raises(RuntimeError, match="writer failed"), browser_host_session(tmp_path):
        first_environment = build_sanitized_child_env()
        assert json.loads(_request(first_environment, ["status"])["stdout"])["requested"] is False
        assert invocations == []
        assert _request(first_environment, ["open", "http://localhost:3000"])["returncode"] == 0
        assert "MODEL_API_KEY" not in invocations[0][1]["env"]
        with browser_host_session(tmp_path):
            second_environment = build_sanitized_child_env()
            assert first_environment != second_environment
            assert (
                _request(second_environment, ["open", "http://localhost:3001"])["returncode"] == 0
            )
        assert invocations[-1][0][2] == "close"
        assert invocations[-1][0][1] == invocations[1][0][1]
        assert build_sanitized_child_env() == first_environment
        raise RuntimeError("writer failed")
    assert invocations[-1][0][2] == "close"
    assert invocations[-1][0][1] == invocations[0][0][1]
    assert AGENT_BROWSER_ENV.get() is None


@pytest.mark.parametrize(
    "arguments",
    [
        ["eval", "process.env"],
        ["run-code", "anything"],
        ["open", "http://localhost", "--config=untrusted.json"],
        ["open", "file:///etc/passwd"],
        ["close-all"],
        ["snapshot", "--session=other-task"],
        ["screenshot", "--filename", "../other-task.png"],
    ],
)
def test_browser_bridge_refuses_host_execution_and_cross_task_paths(tmp_path, arguments):
    """浏览器通道不能升级为宿主任意脚本、配置或跨任务写入入口。"""
    with pytest.raises(ValueError):
        validate_browser_arguments(arguments, tmp_path)


def test_browser_bridge_checks_token_before_dispatch(tmp_path):
    """真实 HTTP 入口拒绝另一个调用的令牌。"""
    with browser_host_session(tmp_path):
        environment = build_sanitized_child_env()
        environment["KC_BROWSER_TOKEN"] = "wrong-invocation"
        with pytest.raises(HTTPError) as failure:
            _request(environment, ["status"])
        assert failure.value.code == 403


def test_readonly_call_revokes_inherited_browser_credentials(tmp_path, monkeypatch):
    """只读调用剔除从父进程继承的浏览器通道。"""
    monkeypatch.setenv("KC_BROWSER_URL", "http://127.0.0.1:1/")
    monkeypatch.setenv("KC_BROWSER_TOKEN", "parent-token")
    with browser_host_session(tmp_path, enabled=False):
        assert "KC_BROWSER_URL" not in build_sanitized_child_env()
        assert "KC_BROWSER_TOKEN" not in build_sanitized_child_env()


@pytest.mark.parametrize("agent_name", ["codex", "claude", "pi"])
def test_common_agent_entry_exposes_browser_without_starting_it(tmp_path, agent_name, monkeypatch):
    """三个执行器通过同一调用边界获得浏览器说明与独立通道。"""
    monkeypatch.setattr(
        BrowserHost, "_run", lambda *_args, **_kwargs: pytest.fail("eager browser launch")
    )

    class InspectingRunner:
        supports_browser_host = True

        def run(self, command, *, input_text=None, **kwargs):
            environment = build_sanitized_child_env()
            assert environment["KC_BROWSER_URL"].startswith("http://127.0.0.1:")
            assert "kc browser" in (" ".join(command) + (input_text or ""))
            return CommandResult(command=tuple(command), return_code=0, stdout="done", stderr="")

    run_agent_with_prompt(
        agent_name,
        "Inspect this task",
        tmp_path,
        _OutputRoutedProcessRunner(InspectingRunner(), lambda _: None),
        config=AppConfig(),
        capture_output=True,
    )
    assert AGENT_BROWSER_ENV.get() is None


def test_form_text_is_preserved_even_when_it_looks_like_options(tmp_path):
    """填表内容中的选项语法必须按用户原文传递。"""
    arguments = ["fill", "e5", "--config=literal text"]
    assert validate_browser_arguments(arguments, tmp_path) == arguments


@pytest.mark.parametrize(
    ("upload_path", "message"),
    [
        ("missing.txt", "does not exist"),
        ("directory", "regular file"),
        ("../outside.txt", "inside this worktree"),
    ],
)
def test_browser_upload_rejects_invalid_worktree_paths(tmp_path: Path, upload_path, message):
    """上传入口拒绝缺失文件、目录、越界路径与逃逸符号链接。"""
    (tmp_path / "directory").mkdir()
    (tmp_path.parent / "outside.txt").write_text("outside", encoding="utf-8")

    with pytest.raises(ValueError, match=message):
        validate_browser_arguments(["upload", upload_path], tmp_path)


def test_browser_upload_rejects_symlink_escape(tmp_path: Path):
    """上传入口拒绝真实目标位于工作树外的符号链接。"""
    outside_file = tmp_path.parent / "outside.txt"
    outside_file.write_text("outside", encoding="utf-8")
    try:
        escaped_link = tmp_path / "escaped-link.txt"
        escaped_link.symlink_to(outside_file)
    except OSError as exc:
        pytest.skip(f"The current platform cannot create a symlink: {exc}")

    with pytest.raises(ValueError, match="symlink targets"):
        validate_browser_arguments(["upload", "escaped-link.txt"], tmp_path)


def test_browser_upload_resolves_all_files_and_keeps_cli_options_isolated(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
):
    """宿主完整校验所有文件后才调用 CLI，路径作为位置参数传递。"""
    uploaded_paths = [tmp_path / "first.txt", tmp_path / "--config=plain-file.txt"]
    for uploaded_path in uploaded_paths:
        uploaded_path.write_text("ordinary file", encoding="utf-8")

    browser_host = BrowserHost(tmp_path)
    browser_host.runtime = tmp_path / ".browser-runtime"
    captured: dict[str, object] = {}

    def run_browser(command, **kwargs):
        captured["command"] = command
        captured["kwargs"] = kwargs
        return subprocess.CompletedProcess(command, 0, "uploaded", "")

    monkeypatch.setattr(
        "backend.infrastructure.browser_host.shutil.which", lambda _: "/bin/playwright-cli"
    )
    monkeypatch.setattr("backend.infrastructure.browser_host.subprocess.run", run_browser)
    monkeypatch.setattr(
        "backend.infrastructure.browser_host.build_e2e_child_env",
        lambda: {
            "PATH": "/bin",
            "PLAYWRIGHT_MCP_ALLOW_UNRESTRICTED_FILE_ACCESS": "true",
            "NODE_OPTIONS": "--require=untrusted.js",
        },
    )

    outcome = browser_host.execute(["upload", "first.txt", "--config=plain-file.txt"])

    assert outcome["returncode"] == 0
    assert captured["command"][-4:] == [
        "upload",
        "--",
        str(uploaded_paths[0].resolve()),
        str(uploaded_paths[1].resolve()),
    ]
    child_kwargs = captured["kwargs"]
    assert child_kwargs["cwd"] == tmp_path
    assert child_kwargs["env"] == {
        "PATH": "/bin",
        "PWTEST_CLI_GLOBAL_CONFIG": str(browser_host.runtime),
    }


def test_browser_upload_reports_missing_file_chooser_clearly(tmp_path: Path, monkeypatch):
    """把 Playwright CLI 的模态状态拒绝转换为可操作的上传错误。"""
    upload_path = tmp_path / "upload.txt"
    upload_path.write_text("upload", encoding="utf-8")
    browser_host = BrowserHost(tmp_path)
    browser_host.runtime = tmp_path / ".browser-runtime"

    def run_browser(command, **kwargs):
        return subprocess.CompletedProcess(
            command,
            1,
            "",
            'Error: The tool "browser_file_upload" can only be used when there '
            "is related modal state present.",
        )

    monkeypatch.setattr(
        "backend.infrastructure.browser_host.shutil.which", lambda _: "/bin/playwright-cli"
    )
    monkeypatch.setattr("backend.infrastructure.browser_host.subprocess.run", run_browser)
    monkeypatch.setattr(
        "backend.infrastructure.browser_host.build_e2e_child_env", lambda: {"PATH": "/bin"}
    )

    outcome = browser_host.execute(["upload", "upload.txt"])

    assert outcome["returncode"] == 1
    assert "No pending file chooser is active in the current tab" in outcome["stderr"]


@pytest.mark.parametrize(
    ("cli_error", "expected_message"),
    [
        (
            "Error: fileChooser.setFiles: Error: Element is not attached to the DOM",
            "No pending file chooser is active in the current tab",
        ),
        (
            "Error: fileChooser.setFiles: Error: Non-multiple file input can only accept single file",
            "Non-multiple file input can only accept single file",
        ),
        (
            "Error: Execution context was destroyed, most likely because of a navigation",
            "No pending file chooser is active in the current tab",
        ),
    ],
)
def test_browser_upload_reports_stale_chooser_and_preserves_single_file_error(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    cli_error: str,
    expected_message: str,
) -> None:
    """过期 chooser 提示可操作，同时保留单选控件的明确多文件错误。"""
    upload_paths = [tmp_path / "first.txt", tmp_path / "second.txt"]
    for upload_path in upload_paths:
        upload_path.write_text("upload", encoding="utf-8")
    browser_host = BrowserHost(tmp_path)
    browser_host.runtime = tmp_path / ".browser-runtime"

    def run_browser(command, **kwargs):
        return subprocess.CompletedProcess(command, 1, "", cli_error)

    monkeypatch.setattr(
        "backend.infrastructure.browser_host.shutil.which", lambda _: "/bin/playwright-cli"
    )
    monkeypatch.setattr("backend.infrastructure.browser_host.subprocess.run", run_browser)
    monkeypatch.setattr(
        "backend.infrastructure.browser_host.build_e2e_child_env", lambda: {"PATH": "/bin"}
    )

    outcome = browser_host.execute(["upload", "first.txt", "second.txt"])

    assert outcome["returncode"] == 1
    assert expected_message in outcome["stderr"]


def test_browser_single_process_flag_is_opt_in(tmp_path: Path, monkeypatch) -> None:
    """仅在显式开启时才把 --single-process 写入 Chromium 启动参数。"""
    browser_host = BrowserHost(tmp_path)
    browser_host.runtime = tmp_path / ".browser-runtime"
    captured: dict[str, dict] = {}
    config_path = browser_host.runtime / "browser.json"

    def run_browser(command, **kwargs):
        captured["config"] = json.loads(config_path.read_text(encoding="utf-8"))
        return subprocess.CompletedProcess(command, 0, "", "")

    monkeypatch.setattr(
        "backend.infrastructure.browser_host.shutil.which", lambda _: "/bin/playwright-cli"
    )
    monkeypatch.setattr("backend.infrastructure.browser_host.subprocess.run", run_browser)
    monkeypatch.setattr(
        "backend.infrastructure.browser_host.build_e2e_child_env", lambda: {"PATH": "/bin"}
    )
    monkeypatch.delenv("KC_BROWSER_SINGLE_PROCESS", raising=False)

    browser_host.execute(["open", "http://127.0.0.1/"])
    assert captured["config"]["browser"]["launchOptions"] == {"headless": True}

    monkeypatch.setenv("KC_BROWSER_SINGLE_PROCESS", "1")
    browser_host.execute(["open", "http://127.0.0.1/"])
    assert captured["config"]["browser"]["launchOptions"] == {
        "headless": True,
        "args": ["--single-process"],
    }
