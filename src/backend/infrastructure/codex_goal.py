"""在受监督的独立 Python 进程内驱动一次 Codex 原生 Goal。

本文件通过绝对路径和 -I 启动，仅使用标准库。子进程继承外层监督的进程组。
输入及最终报告走管道，工具输出、原始协议错误和登录资料不进入报告。
"""

from __future__ import annotations

import hashlib
import json
import queue
import re
import subprocess
import sys
import threading
import time
from datetime import datetime
from pathlib import Path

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
                raise GoalStopped(
                    "unsupported" if response["error"].get("code") == -32601 else "rpc_error"
                )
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


def main():
    """通过进程端口接收授权配置，结束时关闭独占服务。"""
    request = json.load(sys.stdin)
    with subprocess.Popen(
        [request["bin"], "app-server", "--stdio"],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        text=True,
        encoding="utf-8",
    ) as process:
        try:
            report = CodexGoalSession(process, request).run()
        finally:
            process.stdin.close()
            try:
                process.wait(timeout=2)
            except subprocess.TimeoutExpired:
                process.kill()
        print(json.dumps(report), flush=True)


if __name__ == "__main__":
    main()
