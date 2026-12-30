"""在单独的解释器中连接受测版本的真实编排与评测端。"""

from __future__ import annotations

import json
import os
import shlex
import socket
import sys
import threading
from dataclasses import replace
from datetime import datetime, timezone
from functools import wraps
from pathlib import Path

from backend.core.shared.interfaces.agent_runner import IProcessRunner
from backend.core.shared.models.agent_runner import (
    AppConfig,
    CommandResult,
    IssueCommentRecord,
    RepositoryRunContext,
)
from backend.core.shared.models.machine_identity import MachineIdentity
from backend.core.shared.models.runner_recovery_operations import (
    build_operation_intent,
    execute_journaled_write,
)
from backend.infrastructure.persistence.runner_recovery_store import SqliteRunnerRecoveryStore
from backend.core.use_cases import agent_runner_orchestrate
from backend.core.use_cases.agent_runner_claim_lease import ClaimLeaseLost
from backend.core.use_cases.coordination_heartbeat import CoordinationHeartbeat
from backend.engines.agent_runner.factory import create_process_runner
from backend.engines.model_evaluation.local_github import ISSUE_NUMBER, LocalEvaluationGitHub
from backend.infrastructure.persistence.console_store import SqliteConsoleStore

from .common import git, package_fingerprint
from .lifecycle import isolated_config


class _Channel:
    def __init__(self, connection: socket.socket) -> None:
        self.stream = connection.makefile("rwb")
        self.lock = threading.Lock()

    def request(self, kind: str, **fields) -> dict:
        """每次请求只取本次响应，避免执行器获知未来是否恢复。"""
        with self.lock:
            self.stream.write((json.dumps({"kind": kind, **fields}) + "\n").encode())
            self.stream.flush()
            return json.loads(self.stream.readline())


class _ObservedGitHub:
    def __init__(self, client: LocalEvaluationGitHub, channel: _Channel) -> None:
        self.repo_path = Path.cwd()
        self.store = SqliteRunnerRecoveryStore(self.repo_path.parent / "state" / "console.db")
        self.branch = None
        self.client = client
        self.channel = channel

    def __getattr__(self, name: str):
        """记录本地接收端的实际变更，不替受测版本执行认领保护。"""
        method = getattr(self.client, name)
        if not name.startswith(
            ("edit_", "comment_", "create_", "delete_", "update_", "close_", "merge_")
        ):
            return method

        @wraps(method)
        def observed(*args, **kwargs):
            arguments = json.loads(json.dumps([args, kwargs], default=str))
            self.channel.request("attempt", operation=name, arguments=arguments)

            def send():
                result = method(*args, **kwargs)
                if name == "create_draft_pr":
                    self.branch = git(self.repo_path, "branch", "--show-current").strip()
                self.channel.request("write", operation=name, branch=self.branch)
                return result

            return execute_journaled_write(
                recovery_store=self.store,
                intent=build_operation_intent(
                    repository_id="example/repo",
                    issue_number=ISSUE_NUMBER,
                    operation_kind=name,
                    target=f"issue/{ISSUE_NUMBER}",
                    payload_text=json.dumps(arguments),
                ),
                send=send,
                reconcile=lambda: None,
            )

        return observed

    def find_open_pr_by_head(self, branch: str, *, require_success: bool = False) -> str | None:
        """按真实推送分支匹配草稿，也支持带仓库命名空间的工作树。"""
        return self.client.draft["url"] if self.client.draft and branch == self.branch else None

    def list_issue_comment_records(self, issue_number: int, **options) -> list[IssueCommentRecord]:
        """提供生产租约核对所需的可信评论和时间。"""
        entries = self.client.list_issue_comment_entries(issue_number, **options)
        self.channel.request("read_claim", ids=[key for key, _ in entries])
        return [
            IssueCommentRecord(key, body, datetime.now(timezone.utc), "runner")
            for key, body in entries
        ]

    def revoke(self) -> None:
        """在受控远端删除本次认领，后续走原有租约回读路径。"""
        claims = self.client.list_issue_comment_entries(
            ISSUE_NUMBER, body_contains="<!-- kc:claim "
        )
        if len(claims) != 1 or "<!-- kc:lease " not in claims[0][1]:
            raise RuntimeError("没有可撤销的唯一租约")
        comment_id = claims[0][0]
        self.client.delete_issue_comment(comment_id)
        self.channel.request("revoked", comment_id=comment_id)


def _allowed_git(repo: Path, argv: list[str]) -> bool:
    if len(argv) < 2 or argv[0] != "git":
        return False
    operation = argv[1]
    if operation == "--no-replace-objects":
        return argv[2:4] == ["merge-base", "--"]
    if operation in ("push", "fetch", "ls-remote"):
        flags = ["--push"] if operation == "push" else []
        targets = git(repo, "remote", "get-url", *flags, "--all", "origin").splitlines()
        remote = next((arg for arg in argv[2:] if not arg.startswith("-")), None)
        return remote == "origin" and targets == [str(repo.parent / "origin.git")]
    if operation == "remote":
        return argv == ["git", "remote"]
    return operation in {
        "add",
        "branch",
        "commit",
        "diff",
        "log",
        "ls-files",
        "ls-tree",
        "merge-base",
        "reset",
        "rev-list",
        "rev-parse",
        "status",
        "switch",
    }


class _ControlledRunner:
    def __init__(self, github: _ObservedGitHub) -> None:
        self.github = github
        self.channel = github.channel
        self.inner = create_process_runner()

    def __getattr__(self, name: str):
        """保留生产执行器的进程生命周期接口。"""
        return getattr(self.inner, name)

    @wraps(IProcessRunner.run)
    def run(self, command, **options):
        """仅放行本格的 Git 和建树命令，将模型和故障检查逐次交给外部。"""
        argv = list(command)
        cwd = self.github.repo_path
        if Path(options["cwd"]).resolve() != cwd:
            self.channel.request("denied", argv=argv[:2])
            raise RuntimeError("命令不在隔离任务仓内")
        if Path(argv[0]).name == "codex" or argv == ["bash", "-lc", "kc-replay-check"]:
            kind = "agent" if Path(argv[0]).name == "codex" else "check"
            if kind == "agent" and "read-only" in argv:
                kind = "diagnosis"
            response = self.channel.request(kind)
            if response.get("revoke"):
                self.github.revoke()
            return CommandResult(tuple(argv), response["code"], response["stdout"], "")
        if argv[:2] == ["bash", "-lc"] and argv[2:] in (["git switch -c issue-42 main"], ["pwd"]):
            # 保留真实工作树命令，但不读宿主登录脚本。
            argv = shlex.split(argv[2])
        if argv != ["pwd"] and not _allowed_git(cwd, argv):
            self.channel.request("denied", argv=argv)
            raise RuntimeError(f"意外回放命令 {argv[:2]}")
        self.channel.request("command", argv=argv)
        result = self.inner.run(argv, **options)
        self.channel.request("result", argv=argv, code=result.return_code)
        return result


def _backend_source() -> Path:
    package = Path(sys.argv[1]) / "backend"
    for name, module in tuple(sys.modules.items()):
        if name == "backend" or name.startswith("backend."):
            filename = getattr(module, "__file__", None)
            if filename and not Path(filename).resolve().is_relative_to(package):
                raise RuntimeError(f"加载了快照以外的模块 {name}: {filename}")
    return package


def _execute(channel: _Channel) -> None:
    repo = Path.cwd()
    root = repo.parent
    controls = channel.request(
        "loaded",
        pid=os.getpid(),
        source=str(Path(agent_runner_orchestrate.__file__).resolve()),
        digest=package_fingerprint(_backend_source()),
    )
    if controls.get("supervision"):
        from .replay_supervision import run_supervision

        terminal = run_supervision(
            channel.request, lambda client: _ControlledRunner(_ObservedGitHub(client, channel))
        )
        _backend_source()
        channel.request("end", **terminal)
        return
    config = isolated_config(
        AppConfig(), ("kc-replay-check",), controls["recoveries"], controls["seconds"]
    )
    config = replace(
        config,
        daemon=replace(config.daemon, presence_enabled=False),
        pre_pr_review=replace(config.pre_pr_review, enabled=False),
    )
    client = LocalEvaluationGitHub(
        title="Update answer",
        prompt=controls["prompt"],
        ready_label=config.labels.ready,
        base_sha=git(repo, "rev-parse", "HEAD").strip(),
    )
    github = _ObservedGitHub(client, channel)
    heartbeat = CoordinationHeartbeat(
        contexts=[
            RepositoryRunContext(
                repo_id="replay", display_name="replay", repo_path=repo, config=config
            )
        ],
        machine_identity=MachineIdentity("replay", datetime.now(timezone.utc)),
        version="1.0.0",
        role="run",
        host="replay",
        github_client_factory=lambda _: github,
        lease_client_factory=lambda _: github,
    )
    heartbeat.start()
    try:
        exit_code = agent_runner_orchestrate.run_once(
            repo_path=repo,
            config=config,
            dry_run=False,
            agent="codex",
            max_issues=1,
            github_client=github,
            process_runner=_ControlledRunner(github),
            target_issue=ISSUE_NUMBER,
            run_history_store=SqliteConsoleStore(root / "state" / "console.db"),
            run_trigger="local_evaluation",
            repo_id="replay",
            log_base=root / "logs",
        )
    except ClaimLeaseLost:
        exit_code = 1
    finally:
        heartbeat.stop()
    _backend_source()
    channel.request(
        "end",
        code=exit_code,
        draft=client.draft,
        labels=client.get_issue(ISSUE_NUMBER).labels,
        comments=client.list_issue_comments(ISSUE_NUMBER),
    )


def run_worker() -> None:
    """从父进程传入的专用套接字接收本格输入，日志与协议分离。"""
    with socket.socket(fileno=int(sys.argv[3])) as connection:
        _execute(_Channel(connection))
