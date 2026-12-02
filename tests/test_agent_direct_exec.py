"""``kc agent exec`` 用例与 CLI 入口测试。"""

from __future__ import annotations

import dataclasses
import io
import json
from pathlib import Path
from typing import Any

import pytest

from backend.api import cli as cli_module
from backend.api.cli_exit_codes import ExitCode
from backend.api.cli_schema import build_command_schema
from backend.api.cli_typer import app as typer_app
from backend.core.shared.interfaces.agent_output_protocol import (
    CLAUDE_STREAM_JSON_PROTOCOL_ID,
    CODEX_JSON_LINES_PROTOCOL_ID,
)
from backend.core.shared.models.agent_model_preset import AgentModelPreset
from backend.core.shared.models.agent_runner import (
    AppConfig,
    CommandResult,
    TokenUsage,
)
from backend.core.use_cases.agent_direct_exec import (
    AgentExecRequest,
    execute_agent_direct,
)


class _RecordingProcessRunner:
    """记录调用参数并返回预设 ``CommandResult`` 的进程执行器替身。"""

    def __init__(self, result: CommandResult) -> None:
        """初始化记录型执行器。"""
        self._result = result
        self.calls: list[dict[str, Any]] = []

    def run(
        self,
        command: list[str] | tuple[str, ...],
        *,
        cwd: Path,
        check: bool = True,
        timeout: int | None = None,
        inactivity_timeout: int | None = None,
        capture_output: bool = True,
        input_text: str | None = None,
        label: str | None = None,
        output_sink: Any = None,
        output_protocol: str | None = None,
        attempt_key: str | None = None,
        cancel_check: Any = None,
    ) -> CommandResult:
        """记录调用细节并返回预设结果。"""
        self.calls.append(
            {
                "command": tuple(command),
                "cwd": cwd,
                "check": check,
                "timeout": timeout,
                "inactivity_timeout": inactivity_timeout,
                "capture_output": capture_output,
                "input_text": input_text,
                "label": label,
                "output_sink": output_sink,
                "output_protocol": output_protocol,
            }
        )
        return self._result


def test_execute_agent_direct_defaults_to_writable_run_profile(tmp_path: Path) -> None:
    """默认走可写 run profile，并透传模型、推理深度与会话续传参数。"""
    base_config = AppConfig()
    codex_spec = dataclasses.replace(
        base_config.agents["codex"],
        reasoning_effort_args=("-c", "model_reasoning_effort={effort}"),
    )
    config = dataclasses.replace(
        base_config,
        agents={**base_config.agents, "codex": codex_spec},
    )
    fake_result = CommandResult(
        command=("codex", "exec"),
        return_code=0,
        stdout="all checks green",
        stderr="",
        duration_seconds=1.25,
        output_protocol=CODEX_JSON_LINES_PROTOCOL_ID,
        token_usage=TokenUsage(input_tokens=100, output_tokens=40, cache_read_input_tokens=20),
        session_id="sess-codex-2",
        reported_model="gpt-5.3-codex",
    )
    runner = _RecordingProcessRunner(fake_result)

    exec_result = execute_agent_direct(
        AgentExecRequest(
            prompt="check edge cases",
            cwd=tmp_path,
            agent_name="codex",
            model_override="gpt-5.3-codex",
            effort_override="high",
            resume_session_id="sess-codex-1",
            timeout_seconds=120,
            inactivity_timeout_seconds=45,
        ),
        config=config,
        process_runner=runner,
    )

    assert len(runner.calls) == 1
    recorded_call = runner.calls[0]
    assert recorded_call["cwd"] == tmp_path.resolve()
    assert recorded_call["check"] is False
    assert recorded_call["timeout"] == 120
    assert recorded_call["inactivity_timeout"] == 45
    assert recorded_call["output_protocol"] == CODEX_JSON_LINES_PROTOCOL_ID
    assert "gpt-5.3-codex" in recorded_call["command"]
    assert "model_reasoning_effort=high" in recorded_call["command"]
    assert "sess-codex-1" in recorded_call["command"]

    assert exec_result.agent == "codex"
    assert exec_result.profile == "run"
    assert exec_result.read_only is False
    assert exec_result.exit_code == 0
    assert exec_result.text == "all checks green"
    assert exec_result.session_id == "sess-codex-2"
    assert exec_result.resumed_session_id == "sess-codex-1"
    assert exec_result.reported_model == "gpt-5.3-codex"
    assert exec_result.requested_model == "gpt-5.3-codex"
    assert exec_result.requested_reasoning_effort == "high"
    payload = exec_result.to_dict()
    assert payload["usage"] == {
        "input_tokens": 100,
        "output_tokens": 40,
        "cache_read_input_tokens": 20,
        "cache_creation_input_tokens": 0,
        "total_tokens": 160,
    }


def test_execute_agent_direct_read_only_and_preset_override(tmp_path: Path) -> None:
    """``read_only=True`` 走 generate profile，且命名预设自动推导 agent 并允许覆盖模型。"""
    config = AppConfig(
        agent_presets={
            "review-claude": AgentModelPreset(
                agent="claude",
                model="claude-sonnet-4-5",
            )
        }
    )
    stream_stdout = json.dumps(
        {
            "type": "assistant",
            "message": {"content": [{"type": "text", "text": "review looks good"}]},
        }
    )
    fake_result = CommandResult(
        command=("claude",),
        return_code=0,
        stdout=stream_stdout,
        stderr="",
        duration_seconds=0.8,
        output_protocol=CLAUDE_STREAM_JSON_PROTOCOL_ID,
        session_id="sess-claude-1",
        reported_model="claude-opus-4-5",
    )
    runner = _RecordingProcessRunner(fake_result)

    exec_result = execute_agent_direct(
        AgentExecRequest(
            prompt="review this",
            cwd=tmp_path,
            read_only=True,
            preset_name="review-claude",
            model_override="claude-opus-4-5",
        ),
        config=config,
        process_runner=runner,
    )

    assert exec_result.agent == "claude"
    assert exec_result.profile == "generate"
    assert exec_result.read_only is True
    assert exec_result.preset == "review-claude"
    assert exec_result.requested_model == "claude-opus-4-5"
    assert exec_result.requested_reasoning_effort is None
    assert exec_result.text == "review looks good"


def test_execute_agent_direct_rejects_conflicting_agent_and_preset(tmp_path: Path) -> None:
    """显式 ``--agent`` 与 ``--preset`` 绑定的 agent 冲突时 fail-fast。"""
    config = AppConfig(
        agent_presets={
            "codex-fast": AgentModelPreset(agent="codex", model="gpt-5.3-codex"),
        }
    )
    runner = _RecordingProcessRunner(CommandResult(command=(), return_code=0, stdout="", stderr=""))

    with pytest.raises(ValueError, match="conflicts with preset"):
        execute_agent_direct(
            AgentExecRequest(
                prompt="hello",
                cwd=tmp_path,
                agent_name="claude",
                preset_name="codex-fast",
            ),
            config=config,
            process_runner=runner,
        )


def test_execute_agent_direct_validates_prompt_and_cwd(tmp_path: Path) -> None:
    """空白提示词或不存在的工作目录直接报错，不触发子进程。"""
    config = AppConfig()
    runner = _RecordingProcessRunner(CommandResult(command=(), return_code=0, stdout="", stderr=""))

    with pytest.raises(ValueError, match="Prompt must not be empty"):
        execute_agent_direct(
            AgentExecRequest(prompt="   ", cwd=tmp_path, agent_name="codex"),
            config=config,
            process_runner=runner,
        )

    with pytest.raises(ValueError, match="Working directory does not exist"):
        execute_agent_direct(
            AgentExecRequest(
                prompt="hello",
                cwd=tmp_path / "does-not-exist",
                agent_name="codex",
            ),
            config=config,
            process_runner=runner,
        )
    assert runner.calls == []


def test_cli_agent_exec_json_and_stdin(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """真实 CLI 入口支持 stdin 与 ``--json``，输出合法 JSON 并返回退出码 0。"""
    fake_result = CommandResult(
        command=("codex", "exec"),
        return_code=0,
        stdout="done from codex",
        stderr="",
        duration_seconds=0.5,
        output_protocol=CODEX_JSON_LINES_PROTOCOL_ID,
        session_id="sess-cli-1",
        reported_model="gpt-5.3-codex",
    )
    runner = _RecordingProcessRunner(fake_result)

    monkeypatch.setattr(cli_module, "create_process_runner", lambda: runner)
    monkeypatch.setattr(
        "backend.api.cli_parsed_commands.agent_exec.build_app_config",
        lambda: AppConfig(),
    )
    monkeypatch.setattr("sys.stdin", io.StringIO("prompt via stdin"))

    exit_code = cli_module.main(
        ["agent", "exec", "--agent", "codex", "--cwd", str(tmp_path), "-", "--json"]
    )

    assert exit_code == 0
    captured = capsys.readouterr()
    payload = json.loads(captured.out)
    assert payload["agent"] == "codex"
    assert payload["profile"] == "run"
    assert payload["read_only"] is False
    assert payload["text"] == "done from codex"
    assert payload["session_id"] == "sess-cli-1"
    assert "prompt via stdin" in runner.calls[0]["command"]
    assert callable(runner.calls[0]["output_sink"])


def test_cli_agent_exec_propagates_nonzero_exit_code_in_json_mode(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """底层执行器非零退出时，``--json`` 仍输出结构化载荷并透传非零退出码。"""
    fake_result = CommandResult(
        command=("codex", "exec"),
        return_code=7,
        stdout="partial output",
        stderr="rate limit exceeded",
        duration_seconds=0.3,
        output_protocol=CODEX_JSON_LINES_PROTOCOL_ID,
    )
    runner = _RecordingProcessRunner(fake_result)

    monkeypatch.setattr(cli_module, "create_process_runner", lambda: runner)
    monkeypatch.setattr(
        "backend.api.cli_parsed_commands.agent_exec.build_app_config",
        lambda: AppConfig(),
    )

    exit_code = cli_module.main(
        ["agent", "exec", "--agent", "codex", "--cwd", str(tmp_path), "hello", "--json"]
    )

    assert exit_code == 7
    payload = json.loads(capsys.readouterr().out)
    assert payload["exit_code"] == 7
    assert payload["stderr"] == "rate limit exceeded"


def test_cli_agent_exec_unknown_agent_returns_usage_error(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """未知 agent 名返回 USAGE 退出码（2）并在 JSON 模式写 stderr envelope。"""
    runner = _RecordingProcessRunner(CommandResult(command=(), return_code=0, stdout="", stderr=""))
    monkeypatch.setattr(cli_module, "create_process_runner", lambda: runner)
    monkeypatch.setattr(
        "backend.api.cli_parsed_commands.agent_exec.build_app_config",
        lambda: AppConfig(),
    )

    exit_code = cli_module.main(
        ["agent", "exec", "--agent", "no-such-agent", "--cwd", str(tmp_path), "hello", "--json"]
    )

    assert exit_code == int(ExitCode.USAGE)
    captured = capsys.readouterr()
    assert captured.out == ""
    error_envelope = json.loads(captured.err)
    assert error_envelope["error"] == "usage_error"
    assert error_envelope["suggestion"] == "kc agent list"


def test_cli_schema_exposes_agent_exec_command() -> None:
    """``kc schema --json`` 派生树包含 ``agent exec`` 及其核心旗标。"""
    schema = build_command_schema(typer_app)
    commands_by_name = {entry["name"]: entry for entry in schema["commands"]}
    assert "agent exec" in commands_by_name
    option_names = {option["name"] for option in commands_by_name["agent exec"]["options"]}
    assert {
        "--agent",
        "--cwd",
        "--read-only",
        "--preset",
        "--model",
        "--reasoning-effort",
        "--resume",
        "--timeout",
        "--inactivity-timeout",
        "--json",
    }.issubset(option_names)
