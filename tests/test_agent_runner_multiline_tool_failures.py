"""结构化协议中继与工具调用失败分类的回归测试。"""

from __future__ import annotations

import json
import subprocess
import sys
from itertools import product
from pathlib import Path

import pytest

from backend.core.shared.models.agent_runner import CommandResult, FailureType
from backend.core.use_cases.agent_runner_failure import (
    classify_failure,
    is_provider_capacity_failure,
    is_transient_failure,
)
from backend.engines.agent_runner.output_protocols import get_output_protocol_registry
from backend.engines.agent_runner.protocol_routing_runner import ProtocolRoutingProcessRunner
from backend.infrastructure.process_runner import CommandFailedError, SubprocessRunner


@pytest.mark.parametrize(
    "protocol_case",
    [
        ("codex-json-lines", "item.started"),
        ("codex-json-lines", "item.completed"),
        ("claude-stream-json", "tool_use"),
        ("mcode-json-lines", "tool_call"),
        ("dsh-json-lines", "tool_call"),
        ("opencode-json-lines", "tool"),
        ("pi-json-lines", "tool_execution_start"),
    ],
)
@pytest.mark.parametrize(
    "command_text",
    [
        "pwd\ngh issue view 529",
        "pwd\r\n\ngh issue view 529\u2028[agent error] HTTP 429\nusage limit",
    ],
    ids=["multiline", "embedded-blank-and-error"],
)
@pytest.mark.parametrize(
    "failure_case",
    list(
        product(
            [
                ("HTTP 400 bad request", FailureType.TRANSIENT),
                ("HTTP 429", FailureType.PROVIDER_CAPACITY),
                ("HTTP 529", FailureType.PROVIDER_CAPACITY),
                ("execution failed", FailureType.AGENT_ERROR),
            ],
            ("event", "stderr"),
        )
    ),
)
def test_protocol_routed_failure_ignores_complete_tool_event(
    tmp_path: Path,
    protocol_case: tuple[str, str],
    command_text: str,
    failure_case: tuple[tuple[str, FailureType], str],
) -> None:
    """真实中继区分完整工具事件和之后的 provider 错误。"""
    protocol_id, tool_event_type = protocol_case
    (failure_message, expected_failure), failure_source = failure_case
    tool_events = {
        "codex-json-lines": {
            "type": tool_event_type,
            "item": {"type": "command_execution", "command": command_text},
        },
        "claude-stream-json": {
            "type": "assistant",
            "message": {
                "content": [
                    {
                        "type": "tool_use",
                        "id": "tool-1",
                        "name": "Bash",
                        "input": {"command": command_text},
                    }
                ]
            },
        },
        "mcode-json-lines": {
            "type": "item.completed",
            "item": {
                "type": "tool_call",
                "toolCall": {"name": "bash", "input": {"command": command_text}},
            },
        },
        "dsh-json-lines": {"type": "tool_call", "tool": "bash", "input": {"command": command_text}},
        "opencode-json-lines": {
            "type": "tool",
            "part": {"type": "tool", "tool": "bash", "state": {"input": {"command": command_text}}},
        },
        "pi-json-lines": {"type": "tool_execution_start", "tool": f"bash: {command_text}"},
    }
    error_events = {
        "codex-json-lines": {"type": "turn.failed", "error": {"message": failure_message}},
        "claude-stream-json": {"type": "result", "is_error": True, "result": failure_message},
        "mcode-json-lines": {"type": "turn.failed", "status": failure_message},
        "dsh-json-lines": {"type": "error", "message": failure_message},
        "opencode-json-lines": {"type": "error", "error": {"message": failure_message}},
        "pi-json-lines": {"type": "agent_end", "error": failure_message},
    }
    events = [tool_events[protocol_id]]
    if failure_source == "event":
        events.append(error_events[protocol_id])
    event_lines = [json.dumps(event) for event in events]
    stderr_text = failure_message if failure_source == "stderr" else "cwd=/repo/issue-529"
    script = (
        "import sys\n"
        f"for event_line in {event_lines!r}:\n"
        "    print(event_line, flush=True)\n"
        f"print({stderr_text!r}, file=sys.stderr)\n"
        "sys.exit(1)\n"
    )
    streamed_output: list[str] = []
    runner = ProtocolRoutingProcessRunner(SubprocessRunner(), get_output_protocol_registry())
    with pytest.raises(CommandFailedError) as failure:
        runner.run(
            [sys.executable, "-c", script],
            cwd=tmp_path,
            timeout=30,
            output_protocol=protocol_id,
            output_sink=streamed_output.append,
        )

    assert "\n[agent tool] gh issue view 529\n" in failure.value.output
    if "[agent error]" in command_text:
        assert "\n[agent tool] \n" in failure.value.output
        assert "\n[agent tool] [agent error] HTTP 429\n" in failure.value.output
    assert "".join(streamed_output) == failure.value.output
    assert (
        classify_failure(
            before_sha="a",
            after_sha="a",
            has_uncommitted=False,
            agent_result=CommandResult((), 0, "", ""),
            verification_results=[],
            exc=failure.value,
            detect_provider_errors=True,
        )
        == expected_failure
    )


@pytest.mark.parametrize("failure_message", ["HTTP 429", "HTTP 529"])
def test_assistant_text_starting_with_tool_marker_keeps_following_error(
    tmp_path: Path, failure_message: str
) -> None:
    """助手正文看似工具标记时，其续行仍保留供失败分类。"""
    events = [
        {
            "type": "item.completed",
            "item": {
                "type": "agent_message",
                "text": f"\n[agent tool] explanatory text\n{failure_message}",
            },
        }
    ]
    script = f"import sys\nprint({json.dumps(events[0])!r})\nsys.exit(1)\n"
    runner = ProtocolRoutingProcessRunner(SubprocessRunner(), get_output_protocol_registry())
    with pytest.raises(CommandFailedError) as failure:
        runner.run(
            [sys.executable, "-c", script],
            cwd=tmp_path,
            timeout=30,
            output_protocol="codex-json-lines",
            output_sink=lambda _text: None,
        )

    assert is_provider_capacity_failure(failure.value)
    assert not is_transient_failure(failure.value)


def test_multiline_tool_event_stays_filtered_after_timeout(tmp_path: Path) -> None:
    """超时的部分输出中，多行工具命令不能覆盖超时分类。"""
    tool_event = {
        "type": "item.started",
        "item": {"type": "command_execution", "command": "pwd\ngh issue view 529"},
    }
    script = f"import time\nprint({json.dumps(tool_event)!r}, flush=True)\ntime.sleep(5)\n"
    runner = ProtocolRoutingProcessRunner(SubprocessRunner(), get_output_protocol_registry())
    with pytest.raises(subprocess.TimeoutExpired) as failure:
        runner.run(
            [sys.executable, "-c", script],
            cwd=tmp_path,
            timeout=1,
            output_protocol="codex-json-lines",
            output_sink=lambda _text: None,
        )

    assert "[agent tool] gh issue view 529" in failure.value.output
    assert not is_provider_capacity_failure(failure.value)
    assert is_transient_failure(failure.value)
