"""``kc agent exec`` 命令处理器：脱离 Issue/PR 流程直接调用已注册执行器。"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from backend.api.cli_console import error_console
from backend.api.cli_exit_codes import ExitCode
from backend.api.cli_output import OUTPUT_FORMAT_JSON, CliError, emit_json
from backend.api.cli_parsed_context import ParsedCommandContext
from backend.core.use_cases.agent_direct_exec import (
    AgentExecRequest,
    execute_agent_direct,
)
from backend.core.use_cases.agent_invocation import (
    ModelNotSupportedError,
    UnknownAgentError,
    UnknownProfileError,
)
from backend.core.use_cases.agent_runner_factory import build_app_config

__all__ = ["run_agent_exec_command"]


def _resolve_prompt_text(raw_prompt: str | None) -> str:
    """从位置参数或标准输入读取提示词文本。"""
    if raw_prompt == "-":
        return sys.stdin.read()
    if raw_prompt is not None:
        return raw_prompt
    if not sys.stdin.isatty():
        return sys.stdin.read()
    raise CliError(
        "Prompt is required (pass a positional argument or pipe via stdin).",
        code=ExitCode.USAGE,
        suggestion='kc agent exec --agent codex "your prompt"',
    )


def _normalize_exit_code(raw_exit_code: int) -> int:
    """把子进程退出码归一为合法 POSIX 进程退出码。"""
    if raw_exit_code == 0:
        return int(ExitCode.SUCCESS)
    if 1 <= raw_exit_code <= 255:
        return raw_exit_code
    return int(ExitCode.GENERAL)


def _discard_stream_chunk(_chunk: str) -> None:
    """屏蔽底层协议中继对 stdout 的时间戳直出，避免污染 ``--json`` 或造成重复打印。"""


def run_agent_exec_command(ctx: ParsedCommandContext) -> int:
    """``kc agent exec``: 直接在指定工作目录调用已注册 Agent 执行器。

    默认使用可写 ``run`` profile；传入 ``--read-only`` 时切换为只读
    ``generate`` profile。``--json`` 模式下仅向 stdout 输出结构化 JSON，
    包含提取后的回复文本、``session_id``、``reported_model`` 与 token 用量。
    """
    parsed: argparse.Namespace = ctx.parsed
    prompt_text = _resolve_prompt_text(getattr(parsed, "prompt", None))
    raw_cwd: str | None = getattr(parsed, "cwd", None)
    working_dir = Path(raw_cwd) if raw_cwd else Path.cwd()
    config = build_app_config()

    exec_request = AgentExecRequest(
        prompt=prompt_text,
        cwd=working_dir,
        agent_name=getattr(parsed, "agent", None),
        read_only=bool(getattr(parsed, "read_only", False)),
        preset_name=getattr(parsed, "preset", None),
        model_override=getattr(parsed, "model", None),
        effort_override=getattr(parsed, "reasoning_effort", None),
        resume_session_id=getattr(parsed, "resume", None),
        timeout_seconds=getattr(parsed, "timeout", None),
        inactivity_timeout_seconds=getattr(parsed, "inactivity_timeout", None),
    )

    try:
        exec_result = execute_agent_direct(
            exec_request,
            config=config,
            process_runner=ctx.process_runner,
            output_sink=_discard_stream_chunk,
        )
    except (UnknownAgentError, UnknownProfileError) as exc:
        raise CliError(str(exc), code=ExitCode.USAGE, suggestion="kc agent list") from exc
    except ModelNotSupportedError as exc:
        raise CliError(
            str(exc),
            code=ExitCode.USAGE,
            suggestion="kc agent doctor --all-profiles",
        ) from exc
    except ValueError as exc:
        raise CliError(str(exc), code=ExitCode.USAGE, suggestion="kc agent presets") from exc
    except FileNotFoundError as exc:
        raise CliError(
            f"Agent executable not found: {exc}",
            code=ExitCode.NOT_FOUND,
            suggestion="kc agent list",
        ) from exc

    if ctx.output_format == OUTPUT_FORMAT_JSON:
        emit_json(exec_result.to_dict())
        return _normalize_exit_code(exec_result.exit_code)

    if exec_result.text:
        output_text = (
            exec_result.text if exec_result.text.endswith("\n") else f"{exec_result.text}\n"
        )
        sys.stdout.write(output_text)
        sys.stdout.flush()
    if exec_result.exit_code != 0 and exec_result.stderr:
        error_console.print(exec_result.stderr.rstrip(), markup=False)
    return _normalize_exit_code(exec_result.exit_code)
