"""Subprocess runner implementation."""

from __future__ import annotations

import errno
import os
import select
import shutil
import signal
import subprocess
import sys
import threading
import time
from collections.abc import Callable, Sequence
from io import TextIOWrapper
from pathlib import Path
from typing import Any, Mapping, NamedTuple
from uuid import uuid4

from backend.core.shared.interfaces.agent_output_protocol import (
    CLAUDE_STREAM_JSON_PROTOCOL_ID,
    PLAIN_PROTOCOL_ID,
)
from backend.core.shared.interfaces.agent_runner import (
    E2E_CHILD_ENV_PROFILE,
    WORKFLOW_CHILD_ENV_PROFILE,
)
from backend.core.shared.interfaces.output_timestamps import (
    TimestampedStreamFormatter as TimestampedStreamFormatter,
)
from backend.core.shared.interfaces.output_timestamps import format_timestamped_line
from backend.core.shared.models import product_identity
from backend.core.shared.models.agent_runner_execution import CommandResult as CommandResult
from backend.core.shared.models.agent_stall import AttemptOwnership, StallCancelOutcome
from backend.infrastructure.agent_model_config_snapshot import observe_process_model_config
from backend.infrastructure.agent_stream_usage import (
    StreamUsageCollector,
    _attach_stream_observations,
    _observe_exception_output,
    parse_reported_model_from_plain_stdout,
    parse_usage_from_plain_stdout,
)
from backend.infrastructure.agent_usage_runtime import custom_usage_active
from backend.infrastructure.attempt_process_registry import (
    probe_attempt_ownership,
    register_live_attempt,
    terminate_attempt,
    terminate_attempts_with_prefix,
    unregister_live_attempt,
)
from backend.infrastructure.child_env import (
    build_e2e_child_env,
    build_sanitized_child_env,
    build_workflow_child_env,
    memory_worker_child_environment_active,
    merge_child_env_overrides,
)
from backend.infrastructure.logging.logger import logger
from backend.infrastructure.posix_shell import with_platform_posix_shell
from backend.infrastructure.process_identity import process_start_time
from backend.infrastructure.process_runner_streams import (
    ClaudeStreamRenderer as ClaudeStreamRenderer,
)
from backend.infrastructure.process_runner_streams import _run_pty_stream as _run_pty_stream
from backend.infrastructure.process_runner_streams import (
    run_filtered_claude_stream as run_filtered_claude_stream,
)


class _ProfiledEnvRequirements(NamedTuple):
    """白名单命令捕获、超时与输出协议的共同安全前提。"""

    capture_output: bool
    timeout: int | None
    output_protocol: str | None


def _resolve_profiled_child_env(
    env_profile: str,
    env_allow_extra: Sequence[str],
    requirements: _ProfiledEnvRequirements,
) -> dict[str, str]:
    """按档名构造受控子进程环境，并校验该档的安全前提。

    白名单档的前提是：输出被捕获、带 wall-clock 超时（超时才能走
    进程组击杀兜底），且不混用 agent 流式协议。前提不成立时报错，
    绝不静默回退到全量环境继承——那正是本档要防的凭据泄漏路径。

    Args:
        env_profile: 浏览器 E2E 或工作流命令的白名单档名。
        env_allow_extra: 追加放行的变量名。
        requirements: 捕获、超时和输出协议的安全前提。

    Returns:
        过滤后的子进程环境 dict。

    Raises:
        ValueError: 档名未知，或白名单档的安全前提不成立。
    """
    if env_profile not in {E2E_CHILD_ENV_PROFILE, WORKFLOW_CHILD_ENV_PROFILE}:
        raise ValueError(f"Unknown process env profile: {env_profile!r}")
    if not requirements.capture_output or requirements.timeout is None:
        raise ValueError(
            f"env_profile={env_profile!r} requires capture_output=True and a "
            "wall-clock timeout so hung browser/app processes are killed with "
            "their whole process group; refusing to run with an unfiltered, "
            "unbounded subprocess environment."
        )
    if requirements.output_protocol not in (None, PLAIN_PROTOCOL_ID):
        raise ValueError(
            f"env_profile={env_profile!r} cannot combine with output protocol "
            f"{requirements.output_protocol!r}; the sanitized-env guarantee only holds on "
            "the captured plain path."
        )
    if env_profile == WORKFLOW_CHILD_ENV_PROFILE:
        return build_workflow_child_env(env_allow_extra)
    return build_e2e_child_env(env_allow_extra)


try:
    import pty
except ImportError:  # pragma: no cover - pty is POSIX-only (absent on Windows).
    pty = None  # type: ignore[assignment]

# Plain-output agents (such as kimi) block-buffer stdout when it is a pipe, hiding
# their progress until exit. A pseudo-terminal makes them line-buffer again.
_PTY_AVAILABLE = pty is not None and hasattr(pty, "openpty")

_MAX_BUFFER_SIZE = 4096
_MAX_ERROR_DETAIL_LEN = 4096
_COMMAND_HEARTBEAT_SECONDS = 60
_PROCESS_OUTPUT_JOIN_TIMEOUT_SECONDS = 5.0
_CAPTURE_PIPE_POLL_MILLISECONDS = 100
_CAPTURE_PIPE_CLEANUP_SECONDS = 0.25
_CAN_POLL_CAPTURE_PIPES = hasattr(select, "poll") and hasattr(select, "PIPE_BUF")

# 带超时的子进程都放进**自己的进程组**，超时时才能整组回收（见
# :func:`_terminate_process_tree`）。用 ``process_group=0``（setpgid）而不是
# ``start_new_session=True``（setsid）：只换进程组、保留控制终端，避免改变
# kimi/codex 这类依赖 tty 行为的 agent 的运行环境。
_OWN_PROCESS_GROUP_KWARGS: dict[str, Any] = {"process_group": 0} if hasattr(os, "setpgid") else {}
# 非 agent 的捕获式命令额外脱离控制终端（setsid）：同样创建独立进程组，
# 且令直接打开 ``/dev/tty`` 的子工具立刻收到 ENXIO，避免在后台进程组触发 SIGTTIN 暂停。
_DETACHED_SESSION_KWARGS: dict[str, Any] = (
    {"start_new_session": True} if hasattr(os, "setsid") else {}
)


def _terminate_watchdog_process(watchdog: _ProcessWatchdog, process: subprocess.Popen[Any]) -> None:
    """异常退出时按 watchdog 捕获的身份终止子进程组并回收子进程。"""
    watchdog.terminate()
    process.wait()


def _terminate_process_tree(
    process: subprocess.Popen[Any],
    *,
    expected_process_group: int | None = None,
    expected_process_started_at: float | None = None,
) -> bool:
    """终止超时子进程**及其整个进程组**，而不是只终止直接子进程。

    ``Popen.kill()`` 只向直接子进程发信号。对 ``bash -lc "script.sh | tee log"``
    这类命令，管道里的 ``tee`` 和脚本自己拉起的后台进程会活下来，并继续持有它们
    继承到的 stdout 写端。整组终止会回收仍在工作的后代，并让读线程收到 EOF。

    子进程由 ``_OWN_PROCESS_GROUP_KWARGS`` 放进独立进程组（组 id 等于其 pid），
    向组发信号即可覆盖所有派生进程。若平台不支持而子进程仍留在 runner 自己的组
    里，则退回只杀直接子进程，避免把 runner 自己一起杀掉。

    0 号和 1 号组同样一律不碰：``killpg(0, ...)`` 按语义就是"杀调用者自己所在的
    组"，1 号组属于 init。两者都不可能是子进程独立建出来的组（那个组 id 等于子
    进程 pid），所以排除它们不会漏掉任何真实场景，却能挡住 pid 取到异常值时把整台
    机器打穿——CI 上就出现过：某个测试传进来的 ``pid`` 会被 :func:`os.getpgid`
    当成 1，于是这里真的向 1 号组发了 SIGKILL，直接把 runner 打没，表现为任务永远
    不结束且日志完全拿不到。

    Args:
        process: 需要终止的子进程句柄。

    Returns:
        是否已发出终止信号。监督器取消时，实时 PID、PGID 与创建时刻任一对不上
        都拒绝信号；普通超时调用忽略返回值并沿用既有失败处理。
    """
    killable_group_id: int | None = None
    has_expected_identity = expected_process_group is not None
    if has_expected_identity and not hasattr(os, "killpg"):
        return False
    if has_expected_identity:
        if expected_process_started_at is None or process.poll() is not None:
            return False
        try:
            current_group_id = os.getpgid(process.pid)
        except (OSError, AttributeError):
            return False
        if (
            current_group_id != expected_process_group
            or process_start_time(process.pid) != expected_process_started_at
        ):
            return False
        killable_group_id = expected_process_group
    if hasattr(os, "killpg") and not has_expected_identity:
        try:
            child_group_id = os.getpgid(process.pid)
        except OSError:  # 子进程已退出或已被回收。
            child_group_id = None
        if child_group_id is not None and child_group_id > 1 and child_group_id != os.getpgid(0):
            killable_group_id = child_group_id
    if killable_group_id is not None:
        try:
            os.killpg(killable_group_id, getattr(signal, "SIGKILL", signal.SIGTERM))
            return True
        except OSError:  # 组已消失，退回直接终止。
            if has_expected_identity:
                return False
    try:
        process.kill()
        return True
    except OSError:  # 子进程已退出。
        return False


def _process_termination_identity(
    process: subprocess.Popen[Any],
) -> tuple[int | None, float | None]:
    """创建子进程后立刻读一次**终止身份**（进程组 + 创建时刻）。

    只在这一刻读：子进程退出并被回收后，``os.getpgid(process.pid)`` 读到的是**复用该
    pid 的别人**，据此发 SIGKILL 就会杀掉无关进程组。任何一次终止调用都必须复用这里
    的结果，而不是再取一次组号。

    任一项读不到时返回 ``(None, None)``：调用方退回不带身份校验的既有路径——宁可沿用
    旧的"按当前组号击杀"，也不能因为读不到身份就放弃回收进程。
    """
    if not hasattr(os, "getpgid"):  # pragma: no cover - Windows 没有 getpgid。
        return None, None
    try:
        process_group = os.getpgid(process.pid)
        process_started_at = process_start_time(process.pid)
    except (OSError, TypeError, ValueError):
        # 子进程已退出，或句柄根本不是真实 pid（测试替身）。
        return None, None
    if process_group is None or process_started_at is None:
        return None, None
    return process_group, process_started_at


class CommandFailedError(subprocess.CalledProcessError):
    """CalledProcessError with captured stderr/stdout included in the message."""

    def __str__(self) -> str:
        """在父类信息后附上 stderr（没有则 stdout）内容，便于直接看到失败原因。"""
        base = super().__str__()
        detail = self.stderr or self.output or ""
        if not detail:
            return base
        if isinstance(detail, bytes):
            detail = detail.decode("utf-8", errors="replace")
        detail = detail.strip()
        if not detail:
            return base
        if len(detail) > _MAX_ERROR_DETAIL_LEN:
            detail = detail[:_MAX_ERROR_DETAIL_LEN] + "\n... (truncated)"
        return f"{base}\n\n--- stderr/stdout ---\n{detail}"


def _with_available_own_command(command: Sequence[str]) -> Sequence[str]:
    """自有命令名在当前 PATH 上不存在时，换成一个可用的自有名字。

    覆盖「改动已合并、可编辑安装尚未重装」的窗口：仓库配置里写的是 ``kc``，
    虚拟环境里却只有 ``kedacode``。只替换 argv[0]，其余参数逐字不动；argv[0]
    不是自有名字（``git`` / ``gh`` / agent CLI），或本来就能找到时原样返回。

    Args:
        command: 待执行的命令与参数。

    Returns:
        Sequence[str]: 可能被换名的命令列表。
    """
    command_parts = list(command)
    if not command_parts or not product_identity.is_own_command_name(command_parts[0]):
        return command_parts
    if shutil.which(str(command_parts[0])) is not None:
        return command_parts
    for own_command_name in product_identity.OWN_COMMAND_NAMES:
        if shutil.which(own_command_name) is not None:
            command_parts[0] = own_command_name
            return command_parts
    return command_parts


class SubprocessRunner:
    """Run commands using the subprocess module.

    Implements the ``IProcessRunner`` interface from
    ``backend.core.shared.interfaces.agent_runner`` via duck typing.
    """

    supports_browser_host = True

    @staticmethod
    def read_git_blob(worktree: Path, object_id: str) -> bytes:
        """读取已核对大小的 Git 对象原始字节，禁用本机替换引用。

        Args:
            worktree: 对象所属工作树。
            object_id: 经调用方核对的完整对象标识。

        Returns:
            未经文本解码的文件内容。
        """
        return subprocess.run(
            ["git", "--no-replace-objects", "cat-file", "blob", object_id],
            cwd=worktree,
            check=True,
            capture_output=True,
            timeout=15,
        ).stdout

    @observe_process_model_config
    def run(
        self,
        command: Sequence[str],
        *,
        cwd: Path,
        check: bool = True,
        timeout: int | None = None,
        inactivity_timeout: int | None = None,
        capture_output: bool = True,
        input_text: str | None = None,
        label: str | None = None,
        output_sink: Callable[[str], None] | None = None,
        output_protocol: str | None = None,
        env_profile: str | None = None,
        env_allow_extra: Sequence[str] = (),
        env_overrides: Mapping[str, str] | None = None,
        attempt_key: str | None = None,
        cancel_check: Callable[[], bool] | None = None,
        on_spawn: Callable[[int], None] | None = None,
        session_observer: Callable[[str], None] | None = None,
    ) -> CommandResult:
        """Run a subprocess and capture output.

        Args:
            command: Command and arguments to execute.
            cwd: Working directory for the subprocess.
            check: Raise CommandFailedError when return code is non-zero.
            timeout: Optional wall-clock timeout in seconds.
            inactivity_timeout: Optional timeout in seconds since the last
                stdout/stderr output. Useful for detecting hung agents that
                keep the process alive without producing data.
            capture_output: Capture stdout/stderr instead of streaming.
            input_text: Optional text to feed via stdin.
            label: Optional label for heartbeat/timeout logs.
            output_sink: Optional callback for streamed output chunks. When
                provided for a streaming command (Claude ``stream-json`` or any
                non-captured command), rendered text is routed to the sink
                instead of the shared stdout, so parallel Issue runs can keep
                each agent's output in its own panel/log without interleaving.
            output_protocol: agent 调用路径专用的输出协议 id。非 plain 协议
                路由到对应的结构化流式
                渲染执行器，取代旧版对命令行内容的嗅探；``None`` /
                ``"plain"`` 走通用路径。
            env_profile: 子进程环境变量档名。``None``（默认）走 denylist
                净化档：以 :func:`build_sanitized_child_env` 组装子进程
                环境——剔除会话私有变量（如 ``SERVER__PORT``），其余变量
                原样透传；默认档不存在「全量继承 os.environ」的语义
                （Issue #230：内容生成路径曾因全量继承被会话私有变量中毒）。
                ``E2E_CHILD_ENV_PROFILE`` 或 ``WORKFLOW_CHILD_ENV_PROFILE`` 时按
                各自的 child_env 白名单构造子进程
                环境（runner 凭据不可见），并要求 ``capture_output=True``
                且 ``timeout`` 非空、``output_protocol`` 为 plain——否则
                白名单+进程树击杀的安全前提不成立，直接报错而非静默降级。
            env_allow_extra: 白名单档下逐名追加放行的变量名。
            attempt_key: 活跃 attempt 登记键。非 ``None`` 时把这次 ``Popen`` 登记进
                :mod:`backend.infrastructure.attempt_process_registry`，供停滞监督
                当场复核归属并精确取消（Issue #256 FR-6/FR-7）；``None``（默认）
                不登记，行为与本特性之前一致。
            cancel_check: 外部取消探针（Issue #278 人工接管）。非 ``None`` 时在
                watchdog 的秒级 tick 上轮询，返回 ``True`` 即终止该子进程自己的
                进程组并抛 ``InterruptedError``；要求 ``capture_output=True`` 且带
                ``timeout``，否则报错、不静默降级。探针抛错按"未取消"继续。
            on_spawn: 子进程创建后立刻以其 PID 回调一次（工作流写入端点身份记录）。
                仅在 ``capture_output=True`` 且 ``timeout`` 非空的 Popen 路径上
                触发；POSIX 下子进程已位于 ``process_group=0`` 的独立进程组
                （PGID == PID），调用方可据此持久化写入进程身份，供跨进程恢复
                核对旧写入是否已静止。其余路径不触发，调用方须按"身份不可核实"
                失败闭合。
        """
        command = with_platform_posix_shell(_with_available_own_command(command))
        started_mono: float = time.monotonic()
        if env_profile is not None:
            child_env: dict[str, str] = _resolve_profiled_child_env(
                env_profile,
                env_allow_extra,
                _ProfiledEnvRequirements(capture_output, timeout, output_protocol),
            )
        else:
            # 默认档也净化：env 构造收敛在本方法一处，新增 denylist 变量
            # 无需改动任何调用点。
            child_env = build_sanitized_child_env()
        child_env = merge_child_env_overrides(child_env, env_overrides)
        if attempt_key is None and memory_worker_child_environment_active():
            attempt_key = f"memory-worker:{uuid4().hex}"
        if cancel_check is not None and not (capture_output and timeout is not None):
            raise ValueError(
                "cancel_check requires capture_output=True and a wall-clock timeout: "
                "cancellation is enforced by the watchdog that only exists on the "
                "captured-with-timeout path. Refusing to silently ignore the probe "
                "(a takeover request would otherwise never reach the process)."
            )
        if on_spawn is not None and not (capture_output and timeout is not None):
            raise ValueError(
                "on_spawn 需要 capture_output=True 且设置 wall-clock timeout，"
                "否则没有可记录写入身份的 Popen 句柄。"
            )
        usage_collector: StreamUsageCollector | None = None
        if output_protocol is not None:
            usage_collector = StreamUsageCollector(session_observer=session_observer)
        custom_stream = (
            custom_usage_active()
            and not capture_output
            and input_text is None
            and output_protocol == PLAIN_PROTOCOL_ID
        )
        if output_protocol == CLAUDE_STREAM_JSON_PROTOCOL_ID or custom_stream:
            completed = run_filtered_claude_stream(
                command,
                cwd=cwd,
                timeout=timeout,
                inactivity_timeout=inactivity_timeout,
                collect_stdout=True,
                prompt_text=input_text,
                **(
                    {"line_renderer": lambda line: line, "display_sink": output_sink}
                    if custom_stream
                    else {}
                ),
                label=label,
                output_sink=output_sink,
                usage_collector=usage_collector,
                env=child_env,
                attempt_key=attempt_key,
                cancel_check=cancel_check,
            )
            stdout = completed.stdout
            stderr = completed.stderr
        elif input_text is not None:
            # stdin 投递也走 Popen：只有拿到真实句柄，停滞监督才有"当场可复核的
            # 进程归属"可言。仅在调用方显式提供静默期限时启用无输出超时。
            completed = _run_captured_process(
                command,
                cwd=cwd,
                timeout=timeout,
                inactivity_timeout=inactivity_timeout,
                label=label,
                env=child_env,
                attempt_key=attempt_key,
                input_text=input_text,
                usage_collector=usage_collector,
                cancel_check=cancel_check,
                on_spawn=on_spawn,
                detach_controlling_terminal=output_protocol is None,
            )
            stdout = completed.stdout
            stderr = completed.stderr
        elif capture_output and timeout is not None:
            completed = _run_captured_process(
                command,
                cwd=cwd,
                timeout=timeout,
                inactivity_timeout=inactivity_timeout,
                label=label,
                env=child_env,
                attempt_key=attempt_key,
                usage_collector=usage_collector,
                cancel_check=cancel_check,
                on_spawn=on_spawn,
                detach_controlling_terminal=output_protocol is None,
            )
            stdout = completed.stdout
            stderr = completed.stderr
        elif capture_output:
            try:
                completed = subprocess.run(
                    list(command),
                    cwd=cwd,
                    check=False,
                    stdin=subprocess.DEVNULL,
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    timeout=timeout,
                    env=child_env,
                    **(_DETACHED_SESSION_KWARGS if output_protocol is None else {}),
                )
            except BaseException as exc:
                _observe_exception_output(exc, usage_collector)
                _attach_stream_observations(exc, usage_collector)
                raise
            stdout = completed.stdout
            stderr = completed.stderr
        elif _PTY_AVAILABLE:
            # Stream a non-Claude command (kimi / codex) under a PTY so it
            # line-buffers and shows live progress instead of going silent.
            completed = _run_pty_stream(
                command,
                cwd=cwd,
                timeout=timeout,
                inactivity_timeout=inactivity_timeout,
                label=label,
                output_sink=output_sink,
                env=child_env,
                attempt_key=attempt_key,
                usage_collector=usage_collector,
            )
            stdout = completed.stdout
            stderr = completed.stderr
        else:
            process = subprocess.Popen(
                list(command),
                cwd=cwd,
                env=child_env,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                encoding="utf-8",
                errors="replace",
                bufsize=1,
                **_OWN_PROCESS_GROUP_KWARGS,
            )
            watchdog = _ProcessWatchdog(
                process,
                command,
                timeout=timeout,
                inactivity_timeout_seconds=inactivity_timeout,
                heartbeat_seconds=_COMMAND_HEARTBEAT_SECONDS,
                base_label="Command",
                context_label=label,
                attempt_key=attempt_key,
            )
            watchdog.start()
            stdout_lines: list[str] = []
            stderr_lines: list[str] = []
            try:
                if process.stdout is not None:
                    for line in process.stdout:
                        watchdog.note_output()
                        if usage_collector is not None:
                            usage_collector.observe_line(line)
                        if output_sink is not None:
                            output_sink(line)
                        else:
                            timestamped = format_timestamped_line(line)
                            print(timestamped, end="", flush=True)
                        logger.info("%s", line.rstrip("\n"))
                        stdout_lines.append(line)
                if process.stderr is not None:
                    for line in process.stderr:
                        watchdog.note_output()
                        if usage_collector is not None:
                            usage_collector.observe_line(line)
                        if output_sink is not None:
                            output_sink(line)
                        else:
                            timestamped = format_timestamped_line(line)
                            print(timestamped, end="", file=sys.stderr, flush=True)
                        logger.warning("%s", line.rstrip("\n"))
                        stderr_lines.append(line)
                return_code = process.wait(timeout=timeout)
                watchdog.raise_if_timed_out(
                    partial_stdout="".join(stdout_lines),
                    partial_stderr="".join(stderr_lines),
                )
            except BaseException as exc:
                # BaseException 而不是 Exception：Ctrl-C（KeyboardInterrupt）也必须
                # 拆掉整个进程组，否则子进程会变成孤儿继续跑。
                _attach_stream_observations(exc, usage_collector)
                _terminate_watchdog_process(watchdog, process)
                raise
            finally:
                watchdog.stop()
            stdout = "".join(stdout_lines)
            stderr = "".join(stderr_lines)
            completed = subprocess.CompletedProcess(
                args=list(command),
                returncode=return_code,
                stdout=stdout,
                stderr=stderr,
            )
        if usage_collector is not None and output_protocol != CLAUDE_STREAM_JSON_PROTOCOL_ID:
            usage_collector.observe_text(stdout)
            # 部分执行器把续传 ID 写进 stderr。自定义用量另从独立 stdout 取值。
            usage_collector.observe_text(stderr)
        token_usage = usage_collector.usage if usage_collector is not None else None
        reported_model = usage_collector.reported_model if usage_collector is not None else None
        if (
            output_protocol is not None
            and output_protocol != CLAUDE_STREAM_JSON_PROTOCOL_ID
            and (token_usage is None or reported_model is None)
        ):
            # agent 调用走通用执行路径（kimi / codex 等 plain / PTY）：stdout
            # 未被渲染改写，事后容错解析用量与执行器自报模型；普通命令
            # （output_protocol=None，git / gh / 验证命令）不解析，避免无谓扫描。
            if token_usage is None:
                token_usage = parse_usage_from_plain_stdout(stdout)
            if reported_model is None:
                reported_model = parse_reported_model_from_plain_stdout(stdout)
        result = CommandResult(
            command=tuple(command),
            return_code=completed.returncode,
            stdout=stdout,
            stderr=stderr,
            duration_seconds=round(time.monotonic() - started_mono, 3),
            output_protocol=output_protocol or PLAIN_PROTOCOL_ID,
            token_usage=token_usage,
            session_id=usage_collector.session_id if usage_collector is not None else None,
            reported_model=reported_model,
        )
        if check and completed.returncode != 0:
            failure = CommandFailedError(
                completed.returncode,
                list(command),
                output=stdout,
                stderr=stderr,
            )
            # 非零退出的 agent 调用同样可能已经聊出了一段会话（跑了一半才失败）。
            # 把击杀/失败前的最后一个会话 id 与自报模型一并挂在异常上，恢复轮次
            # 才有得可续，调用观测也才能诚实记录"执行器报告了什么"。
            _attach_stream_observations(failure, usage_collector)
            raise failure
        return result

    def probe_live_attempt(self, attempt_key: str) -> AttemptOwnership:
        """读取一次活跃 attempt 的进程归属证据（只读，绝不触碰任何进程）。

        证据口径见 :mod:`backend.infrastructure.attempt_process_registry`：在册、
        仍存活、实时进程组与登记值一致三项全过才 ``confirmed=True``。未走 ``Popen``
        的调用（例如普通 ``subprocess.run`` 命令）不在册，一律是"归属不可证实"。
        """
        return probe_attempt_ownership(attempt_key=attempt_key)

    def cancel_live_attempt(
        self, attempt_key: str, expected: AttemptOwnership
    ) -> StallCancelOutcome:
        """按登记身份精确终止一个活跃 attempt 的进程组。

        Args:
            attempt_key: 待终止的 attempt 键。
            expected: 调用方在动手前**重新读取**的所有权证据。

        Returns:
            :class:`StallCancelOutcome`：身份不符时未触碰任何进程并说明原因。
        """
        return terminate_attempt(attempt_key=attempt_key, expected=expected)

    def terminate_memory_worker_children(self) -> bool:
        """停止当前 worker 已登记的学习生成子进程。"""
        return terminate_attempts_with_prefix("memory-worker:")


def _run_captured_process(
    command: Sequence[str],
    *,
    cwd: Path,
    timeout: int | None,
    inactivity_timeout: int | None = None,
    label: str | None = None,
    env: dict[str, str] | None = None,
    attempt_key: str | None = None,
    input_text: str | None = None,
    usage_collector: StreamUsageCollector | None = None,
    cancel_check: Callable[[], bool] | None = None,
    on_spawn: Callable[[int], None] | None = None,
    detach_controlling_terminal: bool = False,
) -> subprocess.CompletedProcess[str]:
    """Run a captured subprocess with heartbeat and optional inactivity logging.

    Args:
        command: Command and arguments to execute.
        cwd: Working directory for the subprocess.
        timeout: Wall-clock timeout in seconds；``None`` 表示不设 wall-clock 上限
            （与 ``subprocess.run(timeout=None)`` 同语义）。
        inactivity_timeout: Optional no-output timeout in seconds.
        label: Optional label for heartbeat/timeout logs.
        env: 已构造好的子进程环境，正常由 :meth:`SubprocessRunner.run` 的
            默认净化档或 E2E 白名单档传入（避免同一环境重复构造）；``None``
            时沿用 ``subprocess`` 的父环境继承语义，绕过 ``run()`` 直接调用
            本函数的调用方需自行保证环境已净化。
        attempt_key: 活跃 attempt 登记键（停滞监督的所有权证据来源）。
        input_text: 由后台线程经 stdin 投递的文本，写完后关闭输入管道。
        usage_collector: 可选 agent 输出旁路观测器；捕获输出在返回或超时前解析。
        cancel_check: 人工接管取消探针，由 watchdog 秒级 tick 轮询；命中即
            终止进程组并在捕获返回后抛 InterruptedError（Issue #278）。
        on_spawn: 子进程创建后立刻以其 PID 回调一次，供调用方持久化写入进程身份。
        detach_controlling_terminal: 为真时以新会话（``start_new_session=True``）
            启动子进程，脱离控制终端以避免非交互命令直读 ``/dev/tty`` 时收到
            ``SIGTTIN`` 暂停；为假时仅切换进程组以保留 agent 的 tty 环境。
    """
    isolation_kwargs = (
        _DETACHED_SESSION_KWARGS if detach_controlling_terminal else _OWN_PROCESS_GROUP_KWARGS
    )
    process = subprocess.Popen(
        list(command),
        cwd=cwd,
        stdin=subprocess.PIPE if input_text is not None else subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=env,
        **isolation_kwargs,
    )
    if on_spawn is not None:
        try:
            on_spawn(process.pid)
        except BaseException:
            # 回调发生在 watchdog 启动前。子进程尚未回收，先终止进程树，再关闭管道并等待退出。
            with process:
                _terminate_process_tree(process)
            raise
    watchdog = _ProcessWatchdog(
        process,
        command,
        timeout=timeout,
        inactivity_timeout_seconds=inactivity_timeout,
        heartbeat_seconds=_COMMAND_HEARTBEAT_SECONDS,
        base_label="Command",
        context_label=label,
        attempt_key=attempt_key,
        cancel_check=cancel_check,
    )
    watchdog.start()
    try:
        stdout, stderr = _communicate_with_activity_tracking(
            process, watchdog, input_text=input_text, usage_collector=usage_collector
        )
        if usage_collector is not None:
            usage_collector.observe_text(stdout)
            usage_collector.observe_text(stderr)
        watchdog.raise_if_timed_out(partial_stdout=stdout, partial_stderr=stderr)
        watchdog.raise_if_cancelled(partial_stdout=stdout, partial_stderr=stderr)
    except BaseException as exc:
        _observe_exception_output(exc, usage_collector)
        _attach_stream_observations(exc, usage_collector)
        # 二次拆除必须用创建时刻读到的身份：走到这里时 wait() 可能已经把子进程
        # 回收了（接管取消正是先杀后回收才抛的 InterruptedError），再按 pid 取一次
        # 进程组，读到的可能是复用该 pid 的别的进程。
        _terminate_watchdog_process(watchdog, process)
        raise
    finally:
        watchdog.stop()
    return subprocess.CompletedProcess(
        args=list(command),
        returncode=process.returncode,
        stdout=stdout,
        stderr=stderr,
    )


def _communicate_with_activity_tracking(
    process: subprocess.Popen[str],
    watchdog: _ProcessWatchdog,
    *,
    input_text: str | None = None,
    usage_collector: StreamUsageCollector | None = None,
) -> tuple[str, str]:
    """并行处理输入和输出，在直接子进程退出后有界等待管道收尾。"""
    captured_stdout = bytearray()
    captured_stderr = bytearray()
    stop_pipe_io = threading.Event()
    stdin_errors: list[OSError] = []

    def _pipe_poller(pipe_fd: int, event_mask: int):
        poller = select.poll()
        poller.register(pipe_fd, event_mask)
        return poller

    def _pump_output(output_pipe: TextIOWrapper | None, captured_output: bytearray) -> None:
        if output_pipe is None:
            return
        with output_pipe:
            poller = (
                _pipe_poller(output_pipe.fileno(), select.POLLIN)
                if _CAN_POLL_CAPTURE_PIPES
                else None
            )
            # 管道写端可能仍被后代持有，按行读取会卡住没有换行的尾部输出。
            while not stop_pipe_io.is_set():
                if poller is not None and not poller.poll(_CAPTURE_PIPE_POLL_MILLISECONDS):
                    continue
                output_chunk = output_pipe.buffer.read1(_MAX_BUFFER_SIZE)
                if not output_chunk:
                    break
                captured_output.extend(output_chunk)
                watchdog.note_output()
                if usage_collector and output_pipe is process.stdout:
                    usage_collector.observe_captured_chunk(captured_output, output_chunk)

    def _write_stdin(stdin_pipe: TextIOWrapper, stdin_text: str) -> None:
        try:
            with stdin_pipe:
                if not _CAN_POLL_CAPTURE_PIPES:
                    stdin_pipe.write(stdin_text)
                    return
                pipe_fd = stdin_pipe.fileno()
                poller = _pipe_poller(pipe_fd, select.POLLOUT)
                input_bytes = stdin_text.encode(stdin_pipe.encoding, errors=stdin_pipe.errors)
                bytes_written = 0
                while bytes_written < len(input_bytes) and not stop_pipe_io.is_set():
                    if not poller.poll(_CAPTURE_PIPE_POLL_MILLISECONDS):
                        continue
                    # 只有当前线程写入此端。每次最多写 PIPE_BUF，避免就绪后因大块写入阻塞。
                    input_chunk = input_bytes[bytes_written : bytes_written + select.PIPE_BUF]
                    bytes_written += os.write(pipe_fd, input_chunk)
        except OSError as stdin_error:
            # 与 Popen.communicate 一样，子进程提前关闭输入管道不算执行失败。
            if isinstance(stdin_error, BrokenPipeError) or (
                os.name == "nt" and stdin_error.errno == errno.EINVAL
            ):
                return
            stdin_errors.append(stdin_error)
            watchdog.terminate()

    pipe_threads = [
        threading.Thread(target=_pump_output, args=(process.stdout, captured_stdout), daemon=True),
        threading.Thread(target=_pump_output, args=(process.stderr, captured_stderr), daemon=True),
    ]
    if input_text is not None and process.stdin is not None:
        # 写入大于管道缓冲区的输入时，子进程仍可同时写出内容。
        pipe_threads.append(
            threading.Thread(target=_write_stdin, args=(process.stdin, input_text), daemon=True)
        )

    try:
        for pipe_thread in pipe_threads:
            pipe_thread.start()
        process.wait()
        join_deadline = time.monotonic() + _PROCESS_OUTPUT_JOIN_TIMEOUT_SECONDS
        for pipe_thread in pipe_threads:
            pipe_thread.join(timeout=max(0.0, join_deadline - time.monotonic()))
    finally:
        stop_pipe_io.set()
        if _CAN_POLL_CAPTURE_PIPES:
            cleanup_deadline = time.monotonic() + _CAPTURE_PIPE_CLEANUP_SECONDS
            for pipe_thread in pipe_threads:
                if pipe_thread.is_alive():
                    pipe_thread.join(timeout=max(0.0, cleanup_deadline - time.monotonic()))
    if stdin_errors:
        raise stdin_errors[0]

    # 一次解码保留跨读取块的 UTF-8 字符，并沿用捕获文本的通用换行语义。
    def _decode_output(captured_output: bytearray) -> str:
        return (
            captured_output.decode("utf-8", errors="replace")
            .replace("\r\n", "\n")
            .replace("\r", "\n")
        )

    return _decode_output(captured_stdout), _decode_output(captured_stderr)


class _ProcessWatchdog:
    """Log long-running subprocess heartbeats and enforce timeouts.

    Supports both a wall-clock timeout and an inactivity (no-output)
    timeout. The inactivity timeout resets whenever the watched process
    produces stdout or stderr data.
    """

    def __init__(
        self,
        process: subprocess.Popen[str],
        command: Sequence[str],
        *,
        timeout: int | None,
        inactivity_timeout_seconds: int | None = None,
        heartbeat_seconds: int,
        base_label: str,
        context_label: str | None = None,
        attempt_key: str | None = None,
        cancel_check: Callable[[], bool] | None = None,
    ) -> None:
        self._process = process
        self._command = tuple(command)
        # 终止身份在创建时刻只读一次：接管与取消之后的二次终止都复用这两个值。
        self._expected_process_group, self._expected_process_started_at = (
            _process_termination_identity(process)
        )
        self._timeout = timeout
        self._inactivity_timeout = inactivity_timeout_seconds
        self._effective_timeout: int | None = timeout
        self._heartbeat_seconds = heartbeat_seconds
        self._base_label = base_label
        self._context_label = context_label
        self._attempt_key = attempt_key
        self._cancel_check = cancel_check
        self._cancelled = False
        self._cancel_check_error_logged = False
        self._started_at = time.monotonic()
        self._last_output_at = self._started_at
        self._output_lock = threading.Lock()
        self._stop_event = threading.Event()
        self._timed_out = False
        self._thread = threading.Thread(target=self._run, daemon=True)

    def start(self) -> None:
        """Start the watchdog background thread."""
        if self._attempt_key is not None:
            # 活跃 attempt 的进程句柄进登记簿，停滞监督才能"当场再读一次归属"。
            # 标签只取命令名：完整 argv 里可能带提示词，绝不进任何日志与证据。
            register_live_attempt(
                attempt_key=self._attempt_key,
                process=self._process,
                label=str(self._command[0]) if self._command else "command",
                terminator=lambda expected_group, expected_started_at: _terminate_process_tree(
                    self._process,
                    expected_process_group=expected_group,
                    expected_process_started_at=expected_started_at,
                ),
            )
        self._thread.start()

    def stop(self) -> None:
        """Stop the watchdog and wait briefly for it to exit."""
        self._stop_event.set()
        self._thread.join(timeout=1)
        if self._attempt_key is not None:
            unregister_live_attempt(
                attempt_key=self._attempt_key,
                pid=self._process.pid,
            )

    def note_output(self) -> None:
        """Reset the inactivity timeout clock after observing output."""
        with self._output_lock:
            self._last_output_at = time.monotonic()

    def terminate(self) -> bool:
        """按**创建时刻读到的身份**终止该子进程组（Issue #278 接管与取消后的二次拆除）。

        与不带身份的 :func:`_terminate_process_tree` 的差别只有一处：进程已经退出并被
        回收时拒发信号。那一刻 ``process.pid`` 可能已经属于别的进程，再取一次
        ``os.getpgid`` 就会把信号发给无关进程组。
        """
        return _terminate_process_tree(
            self._process,
            expected_process_group=self._expected_process_group,
            expected_process_started_at=self._expected_process_started_at,
        )

    def raise_if_timed_out(
        self,
        *,
        partial_stdout: str | None = None,
        partial_stderr: str | None = None,
    ) -> None:
        """Raise TimeoutExpired when the watchdog killed the process.

        杀进程之前读到的输出必须跟着异常一起往上走。捕获模式下调用方拿不到
        任何流式输出，如果这里把已收集的 stdout/stderr 丢掉，一次超时就等于
        "什么都没发生"——比如 verifier agent 跑了半小时被杀，操作者只能看到
        一条 "timed out"，看不到它当时判到哪一步。

        人工接管取消（``_cancelled``）优先于超时分类：同一 watchdog tick 里
        两者都可能置位，但把"人接管并杀掉了进程组"报成超时会让上层走 verifier
        超时回退路径、错失交班（Issue #278）。此处静默后由
        :meth:`raise_if_cancelled` 抛 InterruptedError。
        """
        if self._timed_out and not self._cancelled:
            raise subprocess.TimeoutExpired(
                cmd=list(self._command),
                timeout=self._effective_timeout,
                output=partial_stdout,
                stderr=partial_stderr,
            )

    def raise_if_cancelled(
        self,
        *,
        partial_stdout: str | None = None,
        partial_stderr: str | None = None,
    ) -> None:
        """人工接管取消时抛 InterruptedError（Issue #278）。

        绝不复用 TimeoutExpired：超时会被上层归类为 verifier 超时并触发
        候选回退/重试，而"人被接管"必须原样上抛、不重试、不换 agent。
        """
        if self._cancelled:
            raise InterruptedError(
                f"Terminated by takeover cancel request: {_summarize_command(self._command)}"
                + (f"\npartial stdout: {partial_stdout}" if partial_stdout else "")
                + (f"\npartial stderr: {partial_stderr}" if partial_stderr else "")
            )

    def _format_label(self) -> str:
        """Return the log label, optionally appending the context label."""
        if self._context_label:
            return f"{self._base_label} ({self._context_label})"
        return self._base_label

    def _check_timeouts(self, elapsed_seconds: int) -> bool:
        """Return True if a timeout fired and the process was killed."""
        if self._timeout is not None and elapsed_seconds >= self._timeout:
            self._timed_out = True
            self._effective_timeout = self._timeout
            label = self._format_label()
            logger.error(
                "%s timed out after %ds; terminating: %s",
                label,
                elapsed_seconds,
                _summarize_command(self._command),
            )
            self.terminate()
            return True
        if self._inactivity_timeout is not None:
            with self._output_lock:
                inactive_seconds = int(time.monotonic() - self._last_output_at)
            if inactive_seconds >= self._inactivity_timeout:
                self._timed_out = True
                self._effective_timeout = self._inactivity_timeout
                label = self._format_label()
                logger.error(
                    "%s inactive for %ds; terminating: %s",
                    label,
                    inactive_seconds,
                    _summarize_command(self._command),
                )
                self.terminate()
                return True
        return False

    def _check_takeover_cancel(self) -> bool:
        """轮询人工接管探针；命中则终止整个进程组并返回 True（Issue #278）。

        探针本身抛错（如旁路 SQLite 瞬时锁失败）按"未取消"继续跑：取消是
        高代价动作，绝不能因一次读库失败就杀掉正在工作的 verifier 进程。
        抛错只记一次日志，避免每秒刷屏。
        """
        if self._cancel_check is None or self._cancelled:
            return False
        try:
            if not self._cancel_check():
                return False
        except Exception as exc:  # noqa: BLE001 - probe failure must not kill the process.
            if not self._cancel_check_error_logged:
                self._cancel_check_error_logged = True
                logger.warning(
                    "%s cancel_check probe failed; treating as not cancelled: %s",
                    self._format_label(),
                    exc,
                )
            return False
        self._cancelled = True
        logger.error(
            "%s takeover cancel requested; terminating: %s",
            self._format_label(),
            _summarize_command(self._command),
        )
        self.terminate()
        return True

    def _run(self) -> None:
        next_heartbeat_at = self._heartbeat_seconds
        while not self._stop_event.wait(timeout=1):
            if self._process.poll() is not None:
                return
            elapsed_seconds = int(time.monotonic() - self._started_at)
            if elapsed_seconds >= next_heartbeat_at:
                label = self._format_label()
                logger.info(
                    "%s still running after %ds: %s",
                    label,
                    elapsed_seconds,
                    _summarize_command(self._command),
                )
                next_heartbeat_at += self._heartbeat_seconds
            if self._check_timeouts(elapsed_seconds):
                return
            if self._check_takeover_cancel():
                return


def _summarize_command(command: Sequence[str]) -> str:
    """Return a compact command string safe for logs."""
    command_text = " ".join(str(part) for part in command)
    if len(command_text) <= 240:
        return command_text
    return f"{command_text[:237]}..."
