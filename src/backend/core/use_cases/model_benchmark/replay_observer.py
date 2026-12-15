"""在运行器之外逐次提供输入，持久化调用记录并读取最终 Git 事实。"""

from __future__ import annotations

import json
import shutil
import socket
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path

from .common import git, package_fingerprint, reap_process_group, save_json
from .replay_cases import CI_STATES, CONTROLS, Scenario, score_case
from .replay_workspace import apply_response, environment, prepare_task, read_remote

_BOOTSTRAP = (
    "import sys;sys.path[:0]=sys.argv[1:3];"
    "from model_benchmark.replay_worker import run_worker;run_worker()"
)


@dataclass(frozen=True)
class Cell:
    """本格的独占路径、题目和已冻结的受测源码。"""

    root: Path
    scenario: Scenario
    snapshot: Path
    digest: str

    @property
    def source(self) -> Path:
        """本格单独复制的实际受测模块根目录。"""
        return self.root / "src"

    @property
    def repo(self) -> Path:
        """执行器操作的任务仓。"""
        return self.root / "repo"


class _Observer:
    def __init__(self, cell: Cell, seed: str) -> None:
        self.cell = cell
        self.seed = seed
        self.events: list[dict] = []
        self.agents = self.checks = 0
        self.path = cell.root / "events.jsonl"

    def _check(self, event: dict) -> dict:
        repo = self.cell.repo
        env = environment(self.cell.root)
        head = git(repo, "rev-parse", "HEAD", env=env).strip()
        staged = git(repo, "diff", "--cached", "--name-only", env=env)
        phase = "staged" if staged else "final" if head != self.seed else "worktree"
        event.update(
            head=head,
            phase=phase,
            answer=(repo / "answer.txt").read_text(encoding="utf-8"),
            tree=git(repo, "write-tree", env=env).strip() if staged else None,
        )
        self.checks += 1
        return self.cell.scenario.response(self.checks)

    def _reply(self, event: dict, pid: int) -> dict:
        kind = event["kind"]
        if kind == "loaded":
            entry = self.cell.source / "backend/core/use_cases/agent_runner_orchestrate.py"
            if (
                self.events
                or event["source"] != str(entry)
                or event["digest"] != self.cell.digest
                or event["pid"] != pid
            ):
                raise ValueError("实际加载的运行器与冻结源码不匹配")
            if self.cell.scenario.name in CI_STATES:
                return {"supervision": True}
            return CONTROLS
        if not self.events:
            raise ValueError("缺少运行器来源记录")
        if kind == "poll" and self.cell.scenario.name in CI_STATES:
            return {"state": CI_STATES[self.cell.scenario.name]}
        if kind == "diagnosis":
            # 生产监督器使用只读 profile，不能写补丁或获得额外恢复机会。
            return {
                "code": 0,
                "stdout": json.dumps(
                    {
                        "action": "uncertain",
                        "reason": "No new evidence",
                        "evidence": "check log",
                        "next_action": "Inspect failure",
                    }
                )
                + "\n",
            }
        if kind == "agent":
            self.agents += 1
            apply_response(self.cell.repo, self.cell.scenario.answer(self.agents))
            return {"code": 0, "stdout": "Done.\n"}
        if kind == "check":
            return self._check(event)
        if kind not in {
            "command",
            "result",
            "attempt",
            "write",
            "revoked",
            "read_claim",
            "end",
            "denied",
        }:
            raise ValueError(f"意外观察事件 {kind}")
        return {}

    def _record(self, event: dict) -> None:
        """持久化控制器已经确认的事件，包括仅能由控制器产生的超时。"""
        event["index"] = len(self.events)
        with self.path.open("a", encoding="utf-8") as stream:
            stream.write(json.dumps(event, ensure_ascii=False) + "\n")
        self.events.append(event)
        if event["kind"] == "denied":
            raise ValueError(f"拒绝非预期外部命令 {event['argv'][:2]}")

    def collect(self, connection: socket.socket, worker: subprocess.Popen) -> None:
        """启动异常单列，已确认来源的执行超时按行为失败处理。"""
        deadline = time.monotonic() + CONTROLS["seconds"]
        with connection.makefile("rb") as stream:
            while True:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise TimeoutError
                connection.settimeout(remaining)
                line = stream.readline()
                if not line:
                    details = "执行中断，缺少终态" if self.events else "运行器加载或依赖检查失败"
                    raise ValueError(f"{details}，请查看 worker.log")
                event = json.loads(line)
                response = self._reply(event, worker.pid)
                self._record({**event, **response})
                connection.sendall((json.dumps(response) + "\n").encode())
                if event["kind"] == "end":
                    if worker.wait(timeout=max(0.01, deadline - time.monotonic())):
                        raise ValueError("子进程在终态后异常退出")
                    return

    def run(self) -> dict:
        """运行单格并独立重读落盘事件、源码和远端。"""
        root = self.cell.root
        with (root / "worker.log").open("wb") as log:
            parent, child = socket.socketpair()
            with parent, child:
                argv = [
                    sys.executable,
                    "-I",
                    "-B",
                    "-c",
                    _BOOTSTRAP,
                    str(self.cell.source),
                    str(Path(__file__).resolve().parents[1]),
                    str(child.fileno()),
                ]
                with subprocess.Popen(
                    argv,
                    pass_fds=(child.fileno(),),
                    env=environment(root),
                    cwd=self.cell.repo,
                    start_new_session=True,
                    stdin=subprocess.DEVNULL,
                    stdout=log,
                    stderr=log,
                ) as worker:
                    child.close()
                    try:
                        self.collect(parent, worker)
                    except (TimeoutError, subprocess.TimeoutExpired):
                        if not self.events:
                            raise ValueError("子进程加载超时，未确认来源") from None
                        self._record({"kind": "timeout"})
                    finally:
                        reap_process_group(worker)
        if (root / "home/denied-tools").exists():
            raise ValueError("外部工具哨兵拦截了调用")
        if package_fingerprint(self.cell.source / "backend") != self.cell.digest:
            raise ValueError("运行期间受测源码已改变")
        recorded = [json.loads(line) for line in self.path.read_text(encoding="utf-8").splitlines()]
        if self.events != recorded:
            raise ValueError("落盘观察记录不完整")
        remote = read_remote(root, self.seed)
        return {
            **score_case(self.cell.scenario, recorded, remote),
            "loaded": recorded[0],
            "seed": self.seed,
        }


def observe(cell: Cell) -> dict:
    """单格故障不阻止其余题目保留独立证据。

    Args:
        cell: 已冻结的本格输入。

    Returns:
        判定结果及相对证据路径，环境故障不填补推测的计数。
    """
    cell.root.mkdir(parents=True)
    try:
        seed = prepare_task(cell.root)
        shutil.copytree(cell.snapshot / "src", cell.source)
        result = _Observer(cell, seed).run()
    except (OSError, ValueError, KeyError, subprocess.SubprocessError) as failure:
        result = {"status": "INCONCLUSIVE", "reason": f"{type(failure).__name__}: {failure}"}
    finally:
        shutil.rmtree(cell.source, ignore_errors=True)
    result["evidence"] = str(cell.root.relative_to(cell.root.parents[1]))
    save_json(cell.root / "result.json", result)
    return result
