"""在受监督的独立 Python 进程内驱动一次 Codex 原生 Goal。

本文件通过绝对路径和 -I 启动，仅使用标准库。子进程继承外层监督的进程组。
输入及最终报告走管道，工具输出、原始协议错误和登录资料不进入报告。
"""

from __future__ import annotations

import hashlib
import json
import queue
import re
import socket
import subprocess
import sys
import threading
import time
import uuid
from dataclasses import replace
from datetime import datetime
from pathlib import Path

from backend.core.shared.models.agent_runner_execution import CommandResult

GOAL_STOP_MARKER = re.compile(r"^\s*KC_RESULT:\s*(needs_human|failed)\s*$", re.I | re.M)


class GoalStopped(Exception):
    """带有可公开停止原因的协议边界。"""


def fingerprint(root: Path, relative: str) -> str | None:
    """核对普通文件的实际内容，拒绝符号链接、目录和空文件。"""
    target = root / relative
    try:
        if target.resolve(strict=False) != target or not target.is_file():
            return None
        with target.open("rb") as stream:
            if not stream.peek(1):
                return None
            return hashlib.file_digest(stream, "sha256").hexdigest()
    except (OSError, RuntimeError, ValueError):
        return None


class CodexGoalSession:
    """一条独占的 stdio 连接，只接受当前线程的通知。"""

    def __init__(self, process, request: dict):
        """接收已启动的服务与单次目标请求。"""
        self.process = process
        self.request = request
        self.goal = request["goal"]
        self.deadline = time.monotonic() + request["timeout"]
        if request.get("deadline"):
            remaining = datetime.fromisoformat(request["deadline"]).timestamp() - time.time()
            self.deadline = min(self.deadline, time.monotonic() + remaining)
        self.packets = queue.Queue(maxsize=256)
        self.sequence = 0
        self.thread_id = None
        self.active_turn = None
        self.turns = []
        self.status = None
        self.usage = None
        self.used = 0
        self.previous_usage = 0
        self.model = None
        self.reply = ""
        self.corrected = False
        self.stopping = False

    def _read(self):
        try:
            for line in self.process.stdout:
                self.packets.put(json.loads(line))
        except (ValueError, OSError):
            pass
        finally:
            self.packets.put(None)

    def _send(self, packet):
        self.process.stdin.write(json.dumps(packet) + "\n")
        self.process.stdin.flush()

    def _receive(self, deadline):
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise GoalStopped("timeout")
        try:
            packet = self.packets.get(timeout=remaining)
        except queue.Empty as exc:
            raise GoalStopped("timeout") from exc
        if packet is None:
            raise GoalStopped("disconnected")
        if "method" not in packet:
            return packet
        if "id" in packet:
            self._send({"id": packet["id"], "error": {"code": -32601, "message": "unsupported"}})
            raise GoalStopped("approval_required")
        params = packet.get("params", {})
        if self.thread_id and params.get("threadId") == self.thread_id:
            self.notify(packet["method"], params)
        return None

    def rpc(self, method, **params):
        """等待配对响应，同时处理先于响应抵达的轮次和用量通知。"""
        self.sequence += 1
        self._send({"id": self.sequence, "method": method, "params": params})
        limit = min(self.deadline, time.monotonic() + 30)
        while True:
            response = self._receive(limit)
            if response is None:
                continue
            if self.stopping and response.get("id") != self.sequence:
                continue
            if response.get("id") != self.sequence:
                raise GoalStopped("protocol_error")
            if "error" in response:
                if response["error"].get("code") == -32601:
                    raise GoalStopped("unsupported")
                error_message = str(response["error"].get("message") or "")[:200]
                raise GoalStopped(f"rpc_error:{response['error'].get('code')}:{error_message}")
            return response["result"]

    def _update_goal(self, snapshot):
        if not snapshot or snapshot["threadId"] != self.thread_id:
            raise GoalStopped("goal_missing")
        self.status = snapshot["status"]
        self.used = max(self.used, snapshot["tokensUsed"])

    def notify(self, method, params):
        """仅处理当前线程中有对应开始事件的轮次。"""
        if method == "thread/goal/updated":
            self._update_goal(params["goal"])
        elif method == "thread/goal/cleared":
            raise GoalStopped("cleared")
        elif method == "thread/tokenUsage/updated":
            self.usage = params["tokenUsage"]["total"]
        elif method == "turn/started":
            turn_id = params["turn"]["id"]
            if self.active_turn or any(turn["id"] == turn_id for turn in self.turns):
                raise GoalStopped("turn_mismatch")
            self.active_turn = turn_id
            self.reply = ""
            self.turns.append({"id": turn_id, "status": "started"})
            if not self.stopping and len(self.turns) > self.goal["max_turns"]:
                raise GoalStopped("turn_limit")
            if not self.stopping and self._remaining_tokens() <= 0:
                raise GoalStopped("budgetLimited")
        elif (
            method == "item/completed"
            and self.active_turn
            and params.get("turnId") == self.active_turn
        ):
            if params["item"]["type"] == "agentMessage":
                self.reply = params["item"]["text"][-16384:]
        elif method == "turn/completed":
            turn = params["turn"]
            if not self.active_turn or turn["id"] != self.active_turn:
                raise GoalStopped("turn_mismatch")
            self.turns[-1]["status"] = turn["status"]
            self.active_turn = None
            if self.stopping:
                return
            if turn["status"] != "completed":
                raise GoalStopped(
                    "interrupted" if turn["status"] == "interrupted" else "turn_failed"
                )
            if GOAL_STOP_MARKER.search(self.reply):
                raise GoalStopped("agent_stopped")

    def _remaining_tokens(self):
        # 线程总量与原生目标用量可能重叠，按更紧的余额限制下一轮。
        usage = self.usage or {}
        thread_tokens = usage.get("inputTokens", 0) + usage.get("outputTokens", 0)
        return self.goal["token_budget"] - max(thread_tokens, self.previous_usage + self.used)

    def _execute(self, objective):
        if time.monotonic() >= self.deadline:
            raise GoalStopped("timeout")
        self.status = "active"
        start_index = len(self.turns)
        created = self.rpc(
            "thread/goal/set",
            threadId=self.thread_id,
            objective=objective,
            status="active",
            origin="automatic",
            tokenBudget=self._remaining_tokens(),
        )
        if created["goal"]["objective"] != objective:
            raise GoalStopped("goal_mismatch")
        if self.status == "active":
            self._update_goal(created["goal"])
        while True:
            if not self.active_turn and self.status != "active":
                self._update_goal(self.rpc("thread/goal/get", threadId=self.thread_id)["goal"])
                if self.status != "active" and not self.active_turn:
                    if self.status == "complete" and len(self.turns) == start_index:
                        raise GoalStopped("no_turn")
                    return
            if not self.active_turn and (
                len(self.turns) >= self.goal["max_turns"] or self._remaining_tokens() <= 0
            ):
                self._update_goal(self.rpc("thread/goal/get", threadId=self.thread_id)["goal"])
                if self.status == "active":
                    raise GoalStopped(
                        "budgetLimited" if self._remaining_tokens() <= 0 else "turn_limit"
                    )
                continue
            self._receive(self.deadline)

    def _run(self, root, missing):
        threading.Thread(target=self._read, daemon=True).start()
        self.rpc(
            "initialize",
            clientInfo={"name": "kedacode", "version": "1"},
            capabilities={"experimentalApi": True},
        )
        self._send({"method": "initialized"})
        options = (
            {"model_reasoning_effort": self.request["effort"]} if self.request["effort"] else {}
        )
        started = self.rpc(
            "thread/start",
            cwd=str(root),
            model=self.request["model"],
            config=options,
            sandbox="workspace-write",
            approvalPolicy="never",
        )
        self.thread_id = started["thread"]["id"]
        self.model = started["model"]
        self._execute(self.request["prompt"])
        if self.status != "complete":
            return self.status
        outstanding = missing()
        if not outstanding:
            return "complete"
        if (
            len(self.turns) >= self.goal["max_turns"]
            or self.used <= 0
            or self._remaining_tokens() <= 0
        ):
            return "missing_outputs"
        # 原生目标已明确结束，至多一次补件，沿用同一线程、总时间和剩余额度。
        self.corrected = True
        self.previous_usage = self.used
        self.used = 0
        correction = {
            "gaps": outstanding,
            "remaining_budget": {
                "turns": self.goal["max_turns"] - len(self.turns),
                "tokens": self._remaining_tokens(),
                "deadline": self.request.get("deadline"),
            },
        }
        self._execute(
            "交付检查未通过。只补齐下列未新建或内容未变化的非空文件，不重复已完成操作。"
            "读回核对后使用 update_goal 标记 complete。无法安全完成时回复 KC_RESULT: needs_human。\n"
            + json.dumps(correction, ensure_ascii=False)
        )
        return self.status

    def _stop(self):
        self.stopping = True
        if self.thread_id:
            self.deadline = time.monotonic() + 2
            for method in ("thread/goal/set", "turn/interrupt"):
                try:
                    if method == "thread/goal/set" and self.status == "active":
                        self.rpc(
                            method, threadId=self.thread_id, status="paused", origin="automatic"
                        )
                    elif method == "turn/interrupt" and self.active_turn:
                        self.rpc(method, threadId=self.thread_id, turnId=self.active_turn)
                except (GoalStopped, ValueError, KeyError, TypeError, OSError):
                    continue

    def run(self):
        """核对本次产生的文件，返回只含当前激活事实的报告。"""
        root = Path.cwd().resolve()
        baseline = {name: fingerprint(root, name) for name in self.goal["expected_outputs"]}

        def missing():
            return [
                name
                for name, prior in baseline.items()
                if (current := fingerprint(root, name)) is None or current == prior
            ]

        try:
            for name in baseline:
                target = root / name
                if target.resolve(strict=False) != target or (
                    target.exists() and not target.is_file()
                ):
                    raise GoalStopped("unsafe_output")
            reason = self._run(root, missing)
        except GoalStopped as exc:
            reason = str(exc)
        except (ValueError, KeyError, TypeError, OSError, RuntimeError):
            reason = "protocol_error"
        finally:
            self._stop()
        absent = missing()
        if reason == "complete" and absent:
            reason = "missing_outputs"
        return {
            "thread_id": self.thread_id,
            "status": self.status,
            "reason": reason,
            "turns": self.turns,
            "tokens_used": self.previous_usage + self.used,
            "corrected": self.corrected,
            "missing_outputs": absent,
            "response": self.reply,
            "verified_outputs": [name for name in baseline if name not in absent],
            "model": self.model,
            "usage": self.usage,
        }


class CodexManagedSession(CodexGoalSession):
    """由唯一线程持有者执行托管轮次并接收本机控制请求。"""

    def __init__(self, process, request: dict):
        """绑定真实线程、预算和本机控制端点。"""
        managed = request["managed"]
        super().__init__(
            process,
            {
                "goal": {"max_turns": 20, "token_budget": 1_000_000},
                "timeout": managed["timeout"],
                "deadline": managed.get("deadline"),
            },
        )
        self.managed = managed
        self._control_server = None
        self._control_endpoint = None
        self._control_token = None

    def notify(self, method, params):
        """记录活动轮次、最终回复和线程累计用量。"""
        if method == "thread/tokenUsage/updated":
            self.usage = params["tokenUsage"]["total"]
        elif method == "turn/started":
            turn = params.get("turn", {})
            turn_id = turn.get("id")
            if isinstance(turn_id, str):
                self.active_turn = turn_id
                self.reply = ""
                self.turns.append({"id": turn_id, "status": "inProgress"})
        elif method == "item/completed" and self.active_turn:
            item = params.get("item", {})
            if item.get("type") == "agentMessage" and isinstance(item.get("text"), str):
                self.reply = item["text"][-16384:]
        elif method == "turn/completed":
            turn = params.get("turn", {})
            turn_id = turn.get("id")
            if turn_id == self.active_turn:
                self.active_turn = None
            for recorded_turn in reversed(self.turns):
                if recorded_turn["id"] == turn_id:
                    recorded_turn["status"] = turn.get("status", "unknown")
                    break

    def _receive(self, deadline):
        """在等待模型通知时同时处理本机控制连接。"""
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise GoalStopped("timeout")
            try:
                packet = self.packets.get(timeout=min(remaining, 0.1))
            except queue.Empty:
                if self._poll_control():
                    return None
                continue
            if packet is None:
                raise GoalStopped("disconnected")
            if "method" not in packet:
                return packet
            if "id" in packet:
                self._send(
                    {"id": packet["id"], "error": {"code": -32601, "message": "unsupported"}}
                )
                raise GoalStopped("approval_required")
            params = packet.get("params", {})
            if self.thread_id and params.get("threadId") == self.thread_id:
                self.notify(packet["method"], params)
            return None

    def _open_control_endpoint(self) -> None:
        """仅在回环地址发布带随机令牌的控制端点。"""
        endpoint_text = self.managed.get("control_endpoint")
        if not endpoint_text:
            return
        self._control_endpoint = Path(endpoint_text)
        self._control_endpoint.parent.mkdir(parents=True, exist_ok=True)
        self._control_server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self._control_server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self._control_server.bind(("127.0.0.1", 0))
        self._control_server.listen(1)
        self._control_server.setblocking(False)
        self._control_token = str(uuid.uuid4())
        self._control_endpoint.write_text(
            json.dumps(
                {
                    "host": "127.0.0.1",
                    "port": self._control_server.getsockname()[1],
                    "token": self._control_token,
                }
            ),
            encoding="utf-8",
        )

    def _close_control_endpoint(self) -> None:
        """关闭监听并删除过期端点，旧控制端不能附着到新会话。"""
        if self._control_server is not None:
            self._control_server.close()
        if self._control_endpoint is not None:
            self._control_endpoint.unlink(missing_ok=True)

    def _poll_control(self) -> bool:
        """由唯一持有者执行一次控制并回写真实结果。"""
        if self._control_server is None:
            return False
        try:
            connection, _address = self._control_server.accept()
        except BlockingIOError:
            return False
        with connection:
            connection.settimeout(30)
            try:
                request = json.loads(connection.recv(65536).decode("utf-8"))
                if (
                    request.get("token") != self._control_token
                    or not self.thread_id
                    or request.get("thread_id") != self.thread_id
                ):
                    response = {"status": "rejected", "detail": "控制端点身份不匹配。"}
                else:
                    response = self._apply_control(request)
            except (ValueError, OSError) as exc:
                response = {
                    "status": "unknown",
                    "detail": f"控制请求不可读（{type(exc).__name__}）。",
                }
            connection.sendall((json.dumps(response, ensure_ascii=False) + "\n").encode("utf-8"))
            print(
                json.dumps(
                    {
                        "type": "workflow.managed_state",
                        "stage": "control_response_sent",
                        "active_turn": self.active_turn,
                    }
                ),
                flush=True,
            )
            return True

    def _apply_control(self, request: dict) -> dict:
        """在当前线程内执行控制，绝不转投新轮次。"""
        action = request.get("action")
        print(
            json.dumps({"type": "workflow.managed_state", "stage": f"control_{action}_start"}),
            flush=True,
        )
        try:
            if action == "steer":
                if not self.active_turn:
                    return {"status": "rejected", "detail": "当前线程没有活动轮次。"}
                response = self.rpc(
                    "turn/steer",
                    threadId=self.thread_id,
                    expectedTurnId=self.active_turn,
                    input=[{"type": "text", "text": request["message"]}],
                )
                if response.get("turnId") != self.active_turn:
                    return {"status": "unknown", "detail": "steer 回执与活动轮次不一致。"}
                return {"status": "applied", "detail": "补充文本已进入原会话的活动轮次。"}
            if action in {"pause", "interrupt"}:
                if not self.active_turn:
                    if action == "pause":
                        return {"status": "applied", "detail": "线程已静止，自动续做保持关闭。"}
                    return {"status": "rejected", "detail": "当前线程没有活动轮次。"}
                turn_id = self.active_turn
                self.rpc("turn/interrupt", threadId=self.thread_id, turnId=turn_id)
                while self.active_turn == turn_id:
                    self._receive(self.deadline)
                print(
                    json.dumps(
                        {"type": "workflow.managed_state", "stage": f"control_{action}_stopped"}
                    ),
                    flush=True,
                )
                detail = "轮次已停止，自动续做保持关闭。"
                if action == "interrupt":
                    detail = "当前轮已中断，禁止自动接续。"
                return {"status": "applied", "detail": detail}
            return {"status": "rejected", "detail": "该动作必须在没有活动写入者时执行。"}
        except GoalStopped as exc:
            return {"status": "unknown", "detail": f"控制回执未确认（{exc}）。"}

    def _start_turn(self) -> str:
        """以真实 started 通知确认轮次，避免中断先于启动响应造成死锁。"""
        self.sequence += 1
        start_sequence = self.sequence
        self._send(
            {
                "id": start_sequence,
                "method": "turn/start",
                "params": {
                    "threadId": self.thread_id,
                    "model": self.managed.get("model"),
                    "effort": self.managed.get("effort"),
                    "input": [{"type": "text", "text": self.managed["prompt"]}],
                    "sandboxPolicy": {"type": "dangerFullAccess"},
                    "approvalPolicy": "never",
                },
            }
        )
        while self.active_turn is None and not self.turns:
            response = self._receive(self.deadline)
            if response is None:
                continue
            if response.get("id") != start_sequence:
                continue
            if "error" in response:
                raise GoalStopped("turn_start_rejected")
            started_turn = response["result"]["turn"]
            turn_id = started_turn["id"]
            if self.active_turn is None:
                self.active_turn = turn_id
        print(
            json.dumps({"type": "workflow.managed_state", "stage": "after_start_wait"}), flush=True
        )
        return self.active_turn or self.turns[-1]["id"]

    def run(self):
        """执行一个托管轮次并返回实际会话、回复和增量用量。"""
        self._open_control_endpoint()
        try:
            threading.Thread(target=self._read, daemon=True).start()
            self.rpc(
                "initialize",
                clientInfo={"name": "kedacode-managed", "version": "1"},
                capabilities={"experimentalApi": True},
            )
            self._send({"method": "initialized"})
            session_id = self.managed.get("session_id")
            if session_id:
                resumed = self.rpc("thread/resume", threadId=session_id)
                self.thread_id = resumed["thread"]["id"]
                self.model = resumed["thread"].get("model")
            else:
                options = (
                    {"model_reasoning_effort": self.managed["effort"]}
                    if self.managed.get("effort")
                    else {}
                )
                started = self.rpc(
                    "thread/start",
                    cwd=str(Path.cwd().resolve()),
                    model=self.managed.get("model"),
                    config=options,
                    sandbox="danger-full-access",
                    approvalPolicy="never",
                )
                self.thread_id = started["thread"]["id"]
                self.model = started["model"]
            print(json.dumps({"type": "thread.started", "thread_id": self.thread_id}), flush=True)
            initial_usage = dict(self.usage or {})
            print(
                json.dumps({"type": "workflow.managed_state", "stage": "before_turn_start"}),
                flush=True,
            )
            turn_id = self._start_turn()
            print(
                json.dumps(
                    {
                        "type": "workflow.managed_state",
                        "stage": "before_turn_loop",
                        "active_turn": self.active_turn,
                        "turn_id": turn_id,
                    }
                ),
                flush=True,
            )
            while self.active_turn == turn_id:
                self._receive(self.deadline)
                print(
                    json.dumps(
                        {
                            "type": "workflow.managed_state",
                            "stage": "turn_loop",
                            "active_turn": self.active_turn,
                            "turn_id": turn_id,
                        }
                    ),
                    flush=True,
                )
            print(
                json.dumps(
                    {
                        "type": "workflow.managed_state",
                        "stage": "after_turn_wait",
                        "active_turn": self.active_turn,
                        "turn_id": turn_id,
                    }
                ),
                flush=True,
            )
            turn_status = self.turns[-1]["status"] if self.turns else "unknown"
            usage = _usage_delta(initial_usage, self.usage or {})
            return {
                "return_code": 0 if turn_status == "completed" else 1,
                "response": self.reply,
                "session_id": self.thread_id,
                "model": self.model,
                "turn_status": turn_status,
                "usage": usage,
            }
        except GoalStopped as exc:
            return {
                "return_code": 1,
                "response": self.reply,
                "session_id": self.thread_id,
                "model": self.model,
                "turn_status": "unknown",
                "error": str(exc),
                "usage": _usage_delta({}, self.usage or {}),
            }
        finally:
            self._close_control_endpoint()


def _usage_delta(initial: dict, final: dict) -> dict:
    """计算当前托管轮次的非负增量用量。"""
    usage = {}
    for field_name in ("inputTokens", "cachedInputTokens", "outputTokens", "reasoningOutputTokens"):
        before = initial.get(field_name, 0)
        after = final.get(field_name, 0)
        if isinstance(before, int) and isinstance(after, int):
            usage[field_name] = max(0, after - before)
    return usage


def run_codex_managed_turn(request: dict) -> CommandResult:
    """通过真实进程端口运行托管会话并解析最终机读报告。"""
    runner = request["process_runner"]
    timeout = int(request["timeout"])
    managed_request = {
        key: str(value) if isinstance(value, Path) else value
        for key, value in request.items()
        if key not in {"process_runner", "session_observer", "cancel_check"}
    }
    try:
        process_result = runner.run(
            [sys.executable, "-I", "-X", "utf8", str(Path(__file__).resolve())],
            cwd=request["repository_root"],
            input_text=json.dumps({"managed": managed_request}, ensure_ascii=False),
            check=False,
            timeout=timeout + 6,
            capture_output=True,
            output_protocol="codex-json-lines",
            output_sink=sys.stderr.write,
            label=f"Codex managed · {request['execution_id']}",
            session_observer=request.get("session_observer"),
            cancel_check=request.get("cancel_check"),
        )
    except Exception:
        raise
    report_text = process_result.stdout.strip().splitlines()
    if not report_text:
        return replace(process_result, return_code=1, stderr="托管会话没有返回报告。")
    try:
        report = json.loads(report_text[-1])
    except json.JSONDecodeError:
        return replace(process_result, return_code=1, stderr="托管会话报告不可读。")
    from backend.infrastructure.agent_stream_usage import StreamUsageCollector

    usage_collector = StreamUsageCollector()
    usage_collector.observe_line(
        json.dumps(
            {
                "type": "turn.completed",
                "usage": {
                    "input_tokens": report["usage"].get("inputTokens"),
                    "cached_input_tokens": report["usage"].get("cachedInputTokens"),
                    "output_tokens": report["usage"].get("outputTokens"),
                    "reasoning_output_tokens": report["usage"].get("reasoningOutputTokens"),
                },
            }
        )
    )
    return replace(
        process_result,
        return_code=report["return_code"],
        stdout=report["response"],
        stderr=report.get("error", ""),
        token_usage=usage_collector.usage,
        session_id=report["session_id"],
        reported_model=report.get("model"),
    )


def send_codex_control_to_owner(endpoint: Path, request: dict) -> dict:
    """向持有线程的回环端点投递一个请求并读取真实回执。"""
    try:
        endpoint_payload = json.loads(endpoint.read_text(encoding="utf-8"))
        with socket.create_connection(
            (endpoint_payload["host"], endpoint_payload["port"]), timeout=35
        ) as connection:
            connection.sendall(
                json.dumps({**request, "token": endpoint_payload["token"]}).encode("utf-8")
            )
            response_text = connection.makefile("r", encoding="utf-8").readline()
        response = json.loads(response_text)
        if not isinstance(response, dict):
            return {"status": "unknown", "detail": "控制回执不是对象。"}
        return response
    except (OSError, ValueError, KeyError, json.JSONDecodeError) as exc:
        return {"status": "unknown", "detail": f"持有者控制回执未确认（{type(exc).__name__}）。"}


class CodexControlSession(CodexGoalSession):
    """在既有线程上执行一个控制动作，不创建新的工作任务。"""

    def __init__(self, process, control: dict):
        """绑定既有线程与短回执期限。"""
        super().__init__(
            process,
            {
                "goal": {"max_turns": 20, "token_budget": 1_000_000},
                "timeout": 30,
            },
        )
        self.control = control
        self.thread_id = control["thread_id"]

    def notify(self, method, params):
        """只跟踪当前控制目标的活动轮次，忽略任务目标事件。"""
        if method == "turn/started":
            turn = params.get("turn", {})
            turn_id = turn.get("id")
            if isinstance(turn_id, str):
                self.active_turn = turn_id
                self.turns.append({"id": turn_id, "status": "inProgress"})
        elif method == "turn/completed":
            turn = params.get("turn", {})
            turn_id = turn.get("id")
            if turn_id == self.active_turn:
                self.active_turn = None
            for recorded_turn in reversed(self.turns):
                if recorded_turn["id"] == turn_id:
                    recorded_turn["status"] = turn.get("status", "unknown")
                    break

    @staticmethod
    def _active_turn_id(thread: dict) -> str | None:
        """从真实线程快照中取得唯一活动轮次。"""
        active_turn_ids = [
            turn.get("id")
            for turn in thread.get("turns", [])
            if turn.get("status") == "inProgress" and isinstance(turn.get("id"), str)
        ]
        return active_turn_ids[0] if len(active_turn_ids) == 1 else None

    def _resume_thread(self) -> dict:
        """只读恢复原线程，不改写模型、权限或工作目录。"""
        response = self.rpc("thread/resume", threadId=self.control["thread_id"])
        thread = response.get("thread")
        if not isinstance(thread, dict) or thread.get("id") != self.control["thread_id"]:
            raise GoalStopped("thread_mismatch")
        return thread

    def _wait_for_stop(self, turn_id: str) -> bool:
        """等待真实轮次结束通知，超时不把中断请求当作已生效。"""
        stop_deadline = min(self.deadline, time.monotonic() + 15)
        while self.active_turn == turn_id:
            self._receive(stop_deadline)
        return True

    def run(self):
        """返回 requested/applied/rejected/unknown 对应的脱敏控制事实。"""
        action = self.control.get("action")
        try:
            threading.Thread(target=self._read, daemon=True).start()
            self.rpc(
                "initialize",
                clientInfo={"name": "kedacode-control", "version": "1"},
                capabilities={"experimentalApi": True},
            )
            self._send({"method": "initialized"})
            thread = self._resume_thread()
            active_turn_id = self._active_turn_id(thread)
            if action == "steer":
                if active_turn_id is None:
                    return {
                        "status": "rejected",
                        "detail": "当前线程没有可接收补充文本的活动轮次。",
                    }
                response = self.rpc(
                    "turn/steer",
                    threadId=self.control["thread_id"],
                    expectedTurnId=active_turn_id,
                    input=[{"type": "text", "text": self.control["message"]}],
                )
                if response.get("turnId") != active_turn_id:
                    return {"status": "unknown", "detail": "steer 回执与活动轮次不一致。"}
                return {"status": "applied", "detail": "补充文本已进入原会话的活动轮次。"}
            if action in {"pause", "interrupt"}:
                if active_turn_id is None:
                    if action == "pause":
                        return {"status": "applied", "detail": "线程已静止，自动续做保持关闭。"}
                    return {"status": "rejected", "detail": "当前线程没有可中断的活动轮次。"}
                self.active_turn = active_turn_id
                self.rpc(
                    "turn/interrupt", threadId=self.control["thread_id"], turnId=active_turn_id
                )
                self._wait_for_stop(active_turn_id)
                detail = "轮次已停止，自动续做保持关闭。"
                if action == "interrupt":
                    detail = "当前轮已中断，禁止自动接续。"
                return {"status": "applied", "detail": detail}
            if action == "resume":
                if active_turn_id is not None:
                    return {
                        "status": "unknown",
                        "detail": "原线程已有活动轮次，不能启动第二个写入者。",
                    }
                return {"status": "applied", "detail": "暂停已解除，交回原工作流续做。"}
            if action == "fork":
                if active_turn_id is not None:
                    return {"status": "rejected", "detail": "只有静止的父会话可以分叉。"}
                response = self.rpc(
                    "thread/fork",
                    threadId=self.control["thread_id"],
                    sandbox="read-only",
                    approvalPolicy="never",
                    ephemeral=False,
                )
                child = response.get("thread", {})
                if (
                    not isinstance(child, dict)
                    or not isinstance(child.get("id"), str)
                    or child["id"] == self.control["thread_id"]
                    or child.get("forkedFromId") != self.control["thread_id"]
                ):
                    return {"status": "unknown", "detail": "子线程身份或父子关系无法核对。"}
                return {
                    "status": "applied",
                    "detail": "已创建只读子线程，未启动子轮次。",
                    "child_thread_id": child["id"],
                }
            return {"status": "rejected", "detail": "不支持的控制动作。"}
        except GoalStopped as exc:
            return {"status": "unknown", "detail": f"控制回执未确认（{exc}）。"}
        except (ValueError, KeyError, TypeError, OSError, RuntimeError) as exc:
            return {"status": "unknown", "detail": f"控制协议失败（{type(exc).__name__}）。"}


def main():
    """通过进程端口接收授权配置，结束时关闭独占服务。"""
    request = json.load(sys.stdin)
    control = request.get("control")
    managed = request.get("managed")
    executable = (
        managed["bin"]
        if managed is not None
        else control.get("bin", "codex")
        if control is not None
        else request["bin"]
    )
    with subprocess.Popen(
        [executable, "app-server", "--stdio"],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        text=True,
        encoding="utf-8",
    ) as process:
        try:
            report = (
                CodexManagedSession(process, request).run()
                if managed is not None
                else CodexControlSession(process, control).run()
                if control is not None
                else CodexGoalSession(process, request).run()
            )
        finally:
            process.stdin.close()
            try:
                process.wait(timeout=2)
            except subprocess.TimeoutExpired:
                process.kill()
        if managed is not None:
            report = {"type": "workflow.managed_result", **report}
        print(json.dumps(report), flush=True)


if __name__ == "__main__":
    main()
