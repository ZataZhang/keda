"""独立工作流的真实 CLI 续跑与失败分支回归。"""

from __future__ import annotations

import json
import os
import shutil
import sqlite3
import subprocess
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from backend.core.shared.models.agent_runner import AppConfig
from backend.core.shared.models.workflow import WorkflowNode, WorkflowNodeKind
from backend.infrastructure.process_runner import SubprocessRunner


class _WorkflowCli:
    """用隔离配置和真实子进程执行工作流命令。"""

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
        # 只向 CLI 提供 Git 所在目录，并隔离 GitHub 凭据与跳过认证的开关。
        self.environment["PATH"] = str(Path(git_executable).parent)
        self.environment["GH_CONFIG_DIR"] = str(directory / "empty-gh-config")
        self.environment["LOG_LEVEL"] = "WARNING"
        for variable_name in (
            "KEDACODE_SKIP_GH_AUTH_CHECK",
            "IAR_SKIP_GH_AUTH_CHECK",
            "GH_TOKEN",
            "GITHUB_TOKEN",
            "GH_ENTERPRISE_TOKEN",
            "GITHUB_ENTERPRISE_TOKEN",
        ):
            self.environment.pop(variable_name, None)

    def call(self, *arguments: str) -> subprocess.CompletedProcess[str]:
        """启动独立的真实 CLI 进程并收集机器输出。"""
        return subprocess.run(
            [
                str(self.executable),
                "workflow",
                *arguments,
                "--repo",
                str(self.repository),
                "--json",
            ],
            cwd=self.repository,
            env=self.environment,
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=30,
            check=False,
        )

    def apply(
        self,
        workflow_id: str,
        nodes: list[dict],
        edges: list[dict],
        *,
        run_budget: dict | None = None,
    ) -> None:
        """通过真实 CLI 创建供后续进程读取的工作流。"""
        definition_path = self.repository / f"{workflow_id}.json"
        definition_path.write_text(
            json.dumps(
                {
                    "id": workflow_id,
                    "revision": "pending",
                    "trigger": "manual",
                    "nodes": nodes,
                    "edges": edges,
                    **({"run_budget": run_budget} if run_budget else {}),
                }
            ),
            encoding="utf-8",
        )
        completed = self.call("apply", "--create", "--file", str(definition_path))
        assert completed.returncode == 0, completed.stderr


@pytest.fixture
def workflow_cli(tmp_path: Path) -> _WorkflowCli:
    """每个测试使用独立仓库目录和 SQLite 文件。"""
    return _WorkflowCli(tmp_path)


@pytest.mark.skipif(os.name != "posix", reason="旧写入进程组静止核对仅在 POSIX 上提供")
@pytest.mark.parametrize("release_during_query", [False, True])
def test_late_writer_alive_blocks_replay_until_group_settles(
    workflow_cli: _WorkflowCli, release_during_query: bool
) -> None:
    """CLI 被 SIGKILL 后旧写入子进程仍存活时，恢复不得重放同一操作。"""
    endpoint = workflow_cli.repository / "late_endpoint.py"
    endpoint.write_text(
        "import json, os, signal, sys, time\n"
        "from pathlib import Path\n"
        "mode, ledger_name, operation_id = sys.argv[1:4]\n"
        "ledger = Path(ledger_name)\n"
        "if mode == 'query':\n"
        "    entries = json.loads(ledger.read_text(encoding='utf-8')) if ledger.exists() else []\n"
        "    committed = any(row['operation_id'] == operation_id for row in entries)\n"
        "    status = 'committed' if committed else 'missing'\n"
        # 让首次 missing 快照在返回前失效，覆盖查询与进程组检查之间的竞态。
        "    if not committed and Path('release-during-query').exists():\n"
        "        writer = int(Path('writer-waiting').read_text(encoding='utf-8'))\n"
        "        Path('allow-write').touch()\n"
        "        deadline = time.monotonic() + 10\n"
        "        while time.monotonic() < deadline:\n"
        "            try:\n"
        "                os.killpg(writer, 0)\n"
        "            except ProcessLookupError:\n"
        "                break\n"
        "            time.sleep(0.05)\n"
        "        else:\n"
        "            raise TimeoutError('writer still active')\n"
        "    print(json.dumps({'operation_id': operation_id, 'status': status}))\n"
        "    raise SystemExit(0)\n"
        "marker = Path('crash-once')\n"
        "if marker.exists():\n"
        # 只有 on_spawn 记录了真实身份，才进入“已知进程仍存活”的故障窗口。
        "    deadline = time.monotonic() + 20\n"
        "    while True:\n"
        "        identities = [json.loads(path.read_text(encoding='utf-8'))\n"
        "                      for path in Path('.kedacode/workflow-operations').glob('*.json')]\n"
        "        if any(record['operation_id'] == operation_id and record['pid'] == os.getpid()\n"
        "               for record in identities):\n"
        "            break\n"
        "        assert time.monotonic() < deadline, 'writer identity not persisted'\n"
        "        time.sleep(0.05)\n"
        "    marker.unlink()\n"
        "    os.kill(os.getppid(), signal.SIGKILL)\n"
        "Path('writer-waiting').write_text(str(os.getpid()), encoding='utf-8')\n"
        "deadline = time.monotonic() + 90\n"
        "while not Path('allow-write').exists():\n"
        "    assert time.monotonic() < deadline, 'writer release timed out'\n"
        "    time.sleep(0.05)\n"
        "entries = json.loads(ledger.read_text(encoding='utf-8')) if ledger.exists() else []\n"
        "entries.append({'operation_id': operation_id, 'writer_pid': os.getpid()})\n"
        "ledger.write_text(json.dumps(entries), encoding='utf-8')\n",
        encoding="utf-8",
    )
    (workflow_cli.repository / "crash-once").write_text("1", encoding="utf-8")
    endpoint_argv = [sys.executable, str(endpoint)]
    ledger = workflow_cli.repository / "operations.json"
    successor = workflow_cli.repository / "successor.txt"
    workflow_cli.apply(
        "late-writer",
        [
            {
                "id": "write",
                "name": "写入",
                "kind": "tool",
                "capability": "tool.command",
                "parameters": {
                    "argv": endpoint_argv + ["write", str(ledger), "{{operation_id}}"],
                    "reconcile_argv": endpoint_argv + ["query", str(ledger), "{{operation_id}}"],
                },
            },
            {
                "id": "accept",
                "name": "后继",
                "kind": "tool",
                "capability": "tool.command",
                "parameters": {
                    "argv": [
                        sys.executable,
                        "-c",
                        f"from pathlib import Path; Path({json.dumps(str(successor))}).write_text('1')",
                    ]
                },
            },
        ],
        [{"source": "write", "on_result": "succeeded", "target": "accept"}],
    )
    crashed = subprocess.Popen(
        [
            str(workflow_cli.executable),
            "workflow",
            "run",
            "late-writer",
            "--repo",
            str(workflow_cli.repository),
            "--json",
        ],
        cwd=workflow_cli.repository,
        env=workflow_cli.environment,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
    )
    crashed.wait(timeout=30)
    assert crashed.returncode != 0
    run_id = json.loads(workflow_cli.call("runs", "--standalone").stdout)["runs"][0]["run_id"]
    writer_waiting = workflow_cli.repository / "writer-waiting"
    wait_deadline = time.monotonic() + 10
    while not writer_waiting.exists():
        assert time.monotonic() < wait_deadline, "旧写入进程未进入等待点"
        time.sleep(0.05)

    refused = workflow_cli.call("resume", "--run", run_id)

    assert refused.returncode != 0
    refused_show = json.loads(workflow_cli.call("run-show", run_id).stdout)
    assert refused_show["run"]["state"] == "needs_reconciliation"
    assert "进程组仍存活" in refused_show["executions"][0]["checkpoint"]["reconciliation_reason"]
    assert not ledger.exists() or json.loads(ledger.read_text(encoding="utf-8")) == []
    assert not successor.exists()
    original_pid = int(writer_waiting.read_text(encoding="utf-8"))
    release_marker = "release-during-query" if release_during_query else "allow-write"
    (workflow_cli.repository / release_marker).touch()
    if not release_during_query:
        write_deadline = time.monotonic() + 20
        while not ledger.exists():
            assert time.monotonic() < write_deadline, "旧写入未落账"
            time.sleep(0.05)
    settled = workflow_cli.call("resume", "--run", run_id)
    assert settled.returncode == 0, settled.stderr

    final = json.loads(workflow_cli.call("run-show", run_id).stdout)
    entries = json.loads(ledger.read_text(encoding="utf-8"))
    assert final["run"]["state"] == "succeeded"
    assert entries == [
        {
            "operation_id": final["executions"][0]["outputs"]["operation_id"],
            "writer_pid": original_pid,
        }
    ]
    assert final["executions"][0]["outputs"]["recovered_without_replay"] is True
    assert successor.exists()


def test_cli_max_nodes_zero_is_rejected_before_creating_run(workflow_cli: _WorkflowCli) -> None:
    """--max-nodes 0 在创建运行前被拒绝，不留下 pending 运行记录。"""
    workflow_cli.apply(
        "max-nodes-demo",
        [
            {
                "id": "write",
                "name": "写入",
                "kind": "tool",
                "capability": "tool.command",
                "parameters": {"argv": [sys.executable, "-c", "print('ran')"]},
            }
        ],
        [],
    )

    invalid = workflow_cli.call("run", "max-nodes-demo", "--max-nodes", "0")

    assert invalid.returncode != 0
    assert json.loads(workflow_cli.call("runs", "--standalone").stdout)["runs"] == []


def test_cli_detach_resume_and_fresh_query_without_github(workflow_cli: _WorkflowCli) -> None:
    """创建、续跑和复查分别由新进程完成，GitHub 凭据被隔离。"""
    workflow_cli.apply(
        "detached",
        [
            {
                "id": "run",
                "name": "run",
                "kind": "tool",
                "capability": "tool.command",
                "parameters": {"argv": [sys.executable, "-c", "print('offline resume')"]},
            }
        ],
        [],
    )
    detached = workflow_cli.call("run", "detached", "--detach")
    assert detached.returncode == 5, detached.stderr
    pending = json.loads(detached.stdout)
    assert pending["run"]["issue_number"] is None
    assert pending["run"]["state"] == "pending"
    run_id = pending["run"]["run_id"]

    resumed = workflow_cli.call("resume", "--run", run_id)
    assert resumed.returncode == 0, resumed.stderr
    assert json.loads(resumed.stdout)["run"]["state"] == "succeeded"
    fresh = workflow_cli.call("run-show", run_id)
    assert fresh.returncode == 0, fresh.stderr
    persisted = json.loads(fresh.stdout)
    assert persisted["run"]["state"] == "succeeded"
    assert persisted["executions"][0]["outputs"]["stdout_tail"].strip() == "offline resume"
    print("OFFLINE_DETACH_RESUME: pending -> succeeded; fresh process persisted output")

    interrupted = workflow_cli.call("run", "detached", "--detach")
    assert interrupted.returncode == 5, interrupted.stderr
    interrupted_id = json.loads(interrupted.stdout)["run"]["run_id"]
    # 旧记录没有操作身份；真实恢复入口必须拒绝无法核对的重放。
    with sqlite3.connect(workflow_cli.database) as connection:
        connection.execute(
            "UPDATE workflow_runs SET state = 'running' WHERE run_id = ?", (interrupted_id,)
        )
        connection.execute(
            "UPDATE workflow_node_executions SET state = 'running' WHERE run_id = ?",
            (interrupted_id,),
        )
    resumed_interrupted = workflow_cli.call("resume", "--run", interrupted_id)
    assert resumed_interrupted.returncode == 1, resumed_interrupted.stderr
    interrupted_payload = json.loads(resumed_interrupted.stdout)
    assert interrupted_payload["run"]["state"] == "needs_reconciliation"
    assert interrupted_payload["attempts"] == []
    print("OFFLINE_INTERRUPTED_RESUME: legacy running tool -> needs_reconciliation, zero replay")


def test_writer_identity_failure_blocks_failure_edge(workflow_cli: _WorkflowCli) -> None:
    """子进程已启动但身份无法持久化时，不走失败边、不重试或补写。"""
    state_path = workflow_cli.repository / ".kedacode" / "workflow-operations"
    state_path.parent.mkdir(exist_ok=True)
    state_path.write_text("blocked", encoding="utf-8")
    writer = {
        "id": "write",
        "name": "写入",
        "kind": "tool",
        "capability": "tool.command",
        "retry_budget": 1,
        "parameters": {
            "argv": [
                sys.executable,
                "-c",
                "import time, pathlib; time.sleep(0.3); pathlib.Path('late-write').touch()",
                "{{operation_id}}",
            ],
            "reconcile_argv": [
                sys.executable,
                "-c",
                "import json,sys; print(json.dumps(dict(operation_id=sys.argv[1],status='missing')))",
                "{{operation_id}}",
            ],
        },
    }
    failure_handler = {
        "id": "fallback",
        "name": "失败分支",
        "kind": "tool",
        "capability": "tool.command",
        "parameters": {
            "argv": [sys.executable, "-c", "import pathlib; pathlib.Path('fallback').touch()"]
        },
    }
    workflow_cli.apply(
        "identity-failure",
        [writer, failure_handler],
        [{"source": "write", "on_result": "failed", "target": "fallback"}],
    )
    started = workflow_cli.call("run", "identity-failure")
    run_id = json.loads(started.stdout)["run"]["run_id"]
    before = json.loads(workflow_cli.call("run-show", run_id).stdout)
    assert (
        json.loads(started.stdout)["run"]["state"]
        == before["run"]["state"]
        == "needs_reconciliation"
    )
    assert [attempt["state"] for attempt in before["attempts"]] == ["unknown"]
    checkpoint = before["executions"][0]["checkpoint"]
    assert "进程身份" in checkpoint["reconciliation_reason"]
    assert checkpoint["operation"]["status"] == "in_flight"
    assert workflow_cli.call("resume", "--run", run_id).returncode != 0
    after = json.loads(workflow_cli.call("run-show", run_id).stdout)
    assert after["run"]["state"] == "needs_reconciliation"
    assert [execution["node_id"] for execution in after["executions"]] == ["write"]
    assert not (workflow_cli.repository / "fallback").exists()
    assert not (workflow_cli.repository / "late-write").exists()


def test_cli_failure_branch_and_terminal_exit_are_persisted(workflow_cli: _WorkflowCli) -> None:
    """非零命令通过真实入口进入 failed 连线，且终止失败返回非零退出码。"""
    failing_node = {
        "id": "failure",
        "name": "failure",
        "kind": "tool",
        "capability": "tool.command",
        "parameters": {
            "argv": [
                sys.executable,
                "-c",
                "import sys; print('rv3 failure', file=sys.stderr); sys.exit(17)",
            ]
        },
    }
    recovery_node = {
        "id": "recovery",
        "name": "recovery",
        "kind": "tool",
        "capability": "tool.command",
        "parameters": {"argv": [sys.executable, "-c", "print('failed branch selected')"]},
    }
    workflow_cli.apply(
        "branch-failure",
        [failing_node, recovery_node],
        [{"source": "failure", "on_result": "failed", "target": "recovery"}],
    )
    branched = workflow_cli.call("run", "branch-failure")
    assert branched.returncode == 0, branched.stderr
    run_id = json.loads(branched.stdout)["run"]["run_id"]
    fresh = workflow_cli.call("run-show", run_id)
    assert fresh.returncode == 0, fresh.stderr
    persisted = json.loads(fresh.stdout)
    executions = {execution["node_id"]: execution for execution in persisted["executions"]}
    assert executions["failure"]["result"] == "failed"
    assert executions["failure"]["state"] == "failed"
    assert executions["failure"]["outputs"]["exit_code"] == 17
    assert executions["failure"]["outputs"]["stderr_tail"].strip() == "rv3 failure"
    assert executions["recovery"]["outputs"]["stdout_tail"].strip() == "failed branch selected"

    workflow_cli.apply("terminal-failure", [failing_node], [])
    terminal = workflow_cli.call("run", "terminal-failure")
    assert terminal.returncode == 1, terminal.stderr
    terminal_run = json.loads(terminal.stdout)
    assert terminal_run["run"]["state"] == "failed"
    assert terminal_run["executions"][0]["outputs"]["exit_code"] == 17
    assert terminal_run["executions"][0]["outputs"]["stderr_tail"].strip() == "rv3 failure"
    print(
        "RV3_CLI: command exit=17, stderr='rv3 failure', failed edge=recovery, "
        "fresh run-show preserved outputs, terminal CLI exit=1"
    )


def test_cli_standalone_content_output_reaches_next_node(workflow_cli: _WorkflowCli) -> None:
    """真实 CLI 调用本地 Agent fixture 并把结构化内容传给后继节点。"""
    agent_script = workflow_cli.repository / "agent_fixture.py"
    agent_script.write_text(
        "import sys\n"
        "assert sys.argv[1] == 'generate'\n"
        "assert '用户输入特别主题' in sys.argv[-1]\n"
        "print('{\"issue\": \"# Generated issue\"}')\nprint('KC_RESULT: issue')\n",
        encoding="utf-8",
    )
    with workflow_cli.config.open("a", encoding="utf-8") as config_file:
        config_file.write(
            "\n[agent_runner.agents.fixture]\n"
            f"bin = {json.dumps(sys.executable)}\n"
            'label = "agent/fixture"\n'
            "[agent_runner.agents.fixture.profiles.generate]\n"
            f"args = [{json.dumps(str(agent_script))}, 'generate']\n"
            'prompt_delivery = "argv_tail"\noutput_protocol = "plain"\n'
        )
    workflow_cli.apply(
        "content-pipeline",
        [
            {
                "id": "content",
                "name": "content",
                "kind": "agent",
                "capability": "agent.lifecycle",
                "parameters": {
                    "role": "content_generation",
                    "content_target": "issue",
                    "agent": "fixture",
                },
            },
            {
                "id": "consumer",
                "name": "consumer",
                "kind": "tool",
                "capability": "tool.command",
                "inputs": {"variables": {"content": {"node": "content", "output": "issue"}}},
                "parameters": {
                    "argv": [
                        sys.executable,
                        "-c",
                        "import sys; print(sys.argv[1])",
                        "{{inputs.variables.content}}",
                    ]
                },
            },
        ],
        [{"source": "content", "on_result": "issue", "target": "consumer"}],
    )
    completed = workflow_cli.call(
        "run", "content-pipeline", "--input", json.dumps({"topic": "用户输入特别主题"})
    )
    assert completed.returncode == 0, completed.stderr
    execution_by_node = {
        execution["node_id"]: execution for execution in json.loads(completed.stdout)["executions"]
    }
    assert execution_by_node["content"]["result"] == "issue"
    assert execution_by_node["content"]["outputs"]["issue"] == "# Generated issue"
    assert execution_by_node["consumer"]["outputs"]["stdout_tail"].strip() == "# Generated issue"


def test_cli_standalone_verifier_uses_deliberate_profile(workflow_cli: _WorkflowCli) -> None:
    """真实 CLI 必须选用审核 profile，不能回落到普通执行 profile。"""
    agent_script = workflow_cli.repository / "profile_fixture.py"
    agent_script.write_text(
        "import sys\n"
        "print('KC_RESULT: approved' if sys.argv[1] == 'deliberate' else 'KC_RESULT: failed')\n",
        encoding="utf-8",
    )
    with workflow_cli.config.open("a", encoding="utf-8") as config_file:
        config_file.write(
            "\n[agent_runner.agents.fixture]\n"
            f"bin = {json.dumps(sys.executable)}\n"
            'label = "agent/fixture"\n'
            "[agent_runner.agents.fixture.profiles.run]\n"
            f"args = [{json.dumps(str(agent_script))}, 'run']\n"
            'prompt_delivery = "argv_tail"\noutput_protocol = "plain"\n'
            "[agent_runner.agents.fixture.profiles.deliberate]\n"
            f"args = [{json.dumps(str(agent_script))}, 'deliberate']\n"
            'prompt_delivery = "argv_tail"\noutput_protocol = "plain"\nread_only = true\n'
        )
    workflow_cli.apply(
        "review-profile",
        [
            {
                "id": "review",
                "name": "review",
                "kind": "agent",
                "capability": "agent.lifecycle",
                "parameters": {"role": "verifier", "agent": "fixture"},
            }
        ],
        [],
    )
    completed = workflow_cli.call("run", "review-profile")
    assert completed.returncode == 0, completed.stderr
    assert json.loads(completed.stdout)["executions"][0]["result"] == "approved"

    with sqlite3.connect(workflow_cli.database) as database:
        events = database.execute(
            "SELECT invocation_id, detail_json FROM agent_invocation_events ORDER BY id"
        ).fetchall()
        attempt = database.execute(
            "SELECT attempt_id, execution_id, invocation_id FROM workflow_node_attempts"
        ).fetchone()
    assert len(events) == 2
    assert events[0][0] == events[1][0] != attempt[2]
    identity = json.loads(events[0][1])["node_identity"]
    assert identity == json.loads(events[1][1])["node_identity"]
    assert identity["workflow_id"] == "review-profile"
    assert identity["node_id"] == "review"
    assert identity["capability_id"] == "agent.lifecycle"
    assert identity["attempt_id"] == attempt[0]
    assert identity["execution_id"] == attempt[1]

    from backend.core.use_cases.workflow_invocations import workflow_invocations
    from backend.infrastructure.persistence.console_store import SqliteConsoleStore
    from backend.infrastructure.persistence.console_store_workflows import SqliteWorkflowRunStore

    run = SqliteWorkflowRunStore(workflow_cli.database).get_run(identity["workflow_run_id"])
    assert run is not None
    calls = workflow_invocations(
        run, lambda: SqliteConsoleStore(workflow_cli.database, read_only=True)
    )
    assert calls is not None and [call.invocation_id for call in calls] == [events[0][0]]


def test_issue_bound_resume_keeps_authentication_and_heartbeat(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """绑定 Issue 的续跑依旧验证认证、获取 Issue 并维护心跳。"""
    from backend.api import cli, cli_helpers
    from backend.api.cli_parsed_commands import runner, workflow
    from backend.core.use_cases import agent_runner_factory

    calls: list[object] = []
    issue = SimpleNamespace(labels=("human/taken-over",))
    saved_run = SimpleNamespace(run_id="run", repository_id="repo", issue_number=42)
    store = SimpleNamespace(get_run=lambda run_id: saved_run)
    client = SimpleNamespace(get_issue=lambda number: calls.append(("issue", number)) or issue)
    heartbeat = SimpleNamespace(stop=lambda: calls.append("stop"))
    context = SimpleNamespace(
        parsed=SimpleNamespace(run_id="run"),
        process_runner=object(),
        github_client_factory=lambda path: client,
    )
    repository = SimpleNamespace(repo_id="repo", repo_path=tmp_path)
    monkeypatch.setattr(cli, "require_repository_initialized", lambda *args: calls.append("init"))
    monkeypatch.setattr(
        cli_helpers, "_ensure_gh_auth_or_prompt", lambda *args: calls.append("auth")
    )
    monkeypatch.setattr(
        runner, "_with_lifecycle_reload", lambda *args: SimpleNamespace(config=object())
    )
    monkeypatch.setattr(runner, "_start_coordination_heartbeat", lambda *args, **kwargs: heartbeat)
    monkeypatch.setattr(agent_runner_factory, "create_workflow_run_store", lambda: store)
    monkeypatch.setattr(agent_runner_factory, "create_runner_recovery_store", lambda: None)
    monkeypatch.setattr(
        agent_runner_factory, "create_content_generator", lambda *args, **kwargs: None
    )
    monkeypatch.setattr(agent_runner_factory, "WorkflowRuntimeContext", lambda **kwargs: kwargs)
    monkeypatch.setattr(
        agent_runner_factory,
        "create_workflow_execution_service",
        lambda runtime: SimpleNamespace(
            process_run=lambda *args, **kwargs: calls.append(runtime) or saved_run
        ),
    )
    monkeypatch.setattr(workflow, "workflow_run_payload", lambda store, run: {"run": run})
    with pytest.raises(workflow.CliError, match="人工接管"):
        workflow._resume_persisted_workflow_run(context, repository)
    assert calls == ["init", "auth", ("issue", 42)]
    calls.clear()
    issue.labels = ()
    issue.body = (
        "<!-- kc:depends-on https://github.com/org/alpha/issues/17 custom(name=a,expected=1) -->"
    )
    monkeypatch.setattr(
        runner, "_with_lifecycle_reload", lambda *args: SimpleNamespace(config=AppConfig())
    )
    with pytest.raises(workflow.CliError, match="上游交付条件"):
        workflow._resume_persisted_workflow_run(context, repository)
    assert calls == ["init", "auth", ("issue", 42)]
    calls.clear()
    issue.body = ""
    workflow._resume_persisted_workflow_run(context, repository)
    assert calls[:3] == ["init", "auth", ("issue", 42)]
    assert calls[3]["issue"] is issue
    assert calls[3]["github_client"] is client
    assert calls[4] == "stop"


@pytest.mark.parametrize(
    ("parameters", "expected_agent", "expected_model", "expected_preset"),
    [
        ({"role": "content_generation"}, "codex", "configured-model", "plan"),
        (
            {"role": "content_generation", "agent": "codex", "preset": "plan"},
            "codex",
            "configured-model",
            "plan",
        ),
        ({"role": "content_generation", "agent": "claude", "preset": "plan"}, "claude", None, None),
    ],
)
def test_standalone_agent_resolves_lifecycle_and_node_overrides(
    parameters: dict[str, str],
    expected_agent: str,
    expected_model: str | None,
    expected_preset: str | None,
) -> None:
    """阶段预设生效，显式换 Agent 时不会注入另一执行器的模型。"""
    from backend.core.shared.models.agent_model_preset import AgentModelPreset
    from backend.core.shared.models.lifecycle_agent import LifecyclePresetsConfig
    from backend.engines.agent_runner.workflow_local_capabilities import standalone_agent_config

    config = AppConfig(
        agent_presets={"plan": AgentModelPreset("codex", "configured-model")},
        lifecycle_presets=LifecyclePresetsConfig(repository_layer={"content_generation": "plan"}),
    )
    node = WorkflowNode(
        id="content",
        name="内容",
        kind=WorkflowNodeKind.AGENT,
        capability="agent.lifecycle",
        parameters=parameters,
    )
    effective_config = standalone_agent_config(SimpleNamespace(node=node, inputs={}), config)
    assert effective_config["agent"] == expected_agent
    assert effective_config["model"] == expected_model
    assert effective_config["preset"] == expected_preset


def test_standalone_agent_without_override_uses_lifecycle_default() -> None:
    """没有节点或阶段预设时，沿用生命周期的默认选择。"""
    from backend.core.use_cases.lifecycle_agent_resolution import resolve_lifecycle_agent
    from backend.engines.agent_runner.workflow_local_capabilities import standalone_agent_config

    config = AppConfig()
    node = WorkflowNode(
        id="planner",
        name="规划",
        kind=WorkflowNodeKind.AGENT,
        capability="agent.lifecycle",
        parameters={"role": "planner"},
    )
    effective_config = standalone_agent_config(SimpleNamespace(node=node, inputs={}), config)
    assert effective_config["agent"] == resolve_lifecycle_agent("planner", config)
    assert effective_config["model"] is None


def test_standalone_custom_agent_role_uses_default_agent() -> None:
    """独立节点也支持文档中的自定义审核角色。"""
    from backend.core.use_cases.lifecycle_agent_resolution import resolve_lifecycle_agent
    from backend.engines.agent_runner.workflow_local_capabilities import standalone_agent_config

    config = AppConfig()
    node = WorkflowNode(
        id="security",
        name="安全审核",
        kind=WorkflowNodeKind.AGENT,
        capability="agent.lifecycle",
        parameters={"role": "security_review"},
    )
    effective_config = standalone_agent_config(SimpleNamespace(node=node, inputs={}), config)
    assert effective_config["agent"] == resolve_lifecycle_agent("implementation", config)
    assert effective_config["role"] == "security_review"


@pytest.mark.parametrize(
    ("role_name", "expected_profile"),
    [
        ("verifier", "deliberate"),
        ("review", "deliberate"),
        ("security_review", "deliberate"),
        ("planner", "deliberate"),
        ("deliberate", "deliberate"),
        ("content_generation", "generate"),
        ("implementation", "run"),
    ],
)
def test_standalone_agent_uses_role_profile(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, role_name: str, expected_profile: str
) -> None:
    """独立节点按角色选择 Agent profile，不静默使用默认的可写 profile。"""
    from backend.engines.agent_runner import workflow_local_capabilities

    selected_profiles: list[str] = []

    def run_agent(*args: object, **kwargs: object) -> SimpleNamespace:
        selected_profiles.append(str(kwargs["profile"]))
        return SimpleNamespace(
            stdout="KC_RESULT: success", stderr="", return_code=0, output_protocol="plain"
        )

    monkeypatch.setattr(workflow_local_capabilities, "run_agent_with_prompt", run_agent)
    node = WorkflowNode(
        id="agent",
        name="Agent",
        kind=WorkflowNodeKind.AGENT,
        capability="agent.lifecycle",
        parameters={"role": role_name},
    )
    context = SimpleNamespace(
        node=node,
        inputs={},
        repository_root=tmp_path,
        run=SimpleNamespace(issue_number=None, trigger_inputs={}),
    )
    workflow_local_capabilities.run_standalone_agent(
        context, {"role": role_name, "agent": "stub"}, SimpleNamespace(), SubprocessRunner()
    )
    assert selected_profiles == [expected_profile]


def test_standalone_agent_rejects_nonzero_result_even_with_success_marker(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """替代进程端口返回非零时，合法内容标记也不能掩盖调用失败。"""
    from backend.engines.agent_runner import workflow_local_capabilities

    monkeypatch.setattr(
        workflow_local_capabilities,
        "run_agent_with_prompt",
        lambda *args, **kwargs: SimpleNamespace(
            stdout='{"issue":"draft"}\nKC_RESULT: issue', stderr="", return_code=17
        ),
    )
    node = WorkflowNode(
        id="content",
        name="内容",
        kind=WorkflowNodeKind.AGENT,
        capability="agent.lifecycle",
        parameters={"role": "content_generation", "content_target": "issue"},
    )
    context = SimpleNamespace(
        node=node,
        inputs={},
        repository_root=tmp_path,
        run=SimpleNamespace(issue_number=None, trigger_inputs={}),
    )
    with pytest.raises(RuntimeError, match="退出码 17"):
        workflow_local_capabilities.run_standalone_agent(
            context,
            {"role": "content_generation", "agent": "stub"},
            SimpleNamespace(),
            SubprocessRunner(),
        )


def test_cli_insert_keeps_frozen_run_and_quoted_command(workflow_cli: _WorkflowCli) -> None:
    """插入命令保留空格参数；编辑前启动的运行继续走冻结图。"""
    produce_script = workflow_cli.repository / "produce.py"
    produce_script.write_text("print('produced-token')\n", encoding="utf-8")
    inspect_script = workflow_cli.repository / "inspect.py"
    inspect_script.write_text(
        "import json, sys\n"
        "from pathlib import Path\n"
        "Path('inspect-argv.json').write_text(json.dumps(sys.argv[1:]), encoding='utf-8')\n",
        encoding="utf-8",
    )
    deliver_script = workflow_cli.repository / "deliver.py"
    deliver_script.write_text(
        "from pathlib import Path\nPath('delivered.txt').write_text('delivered', encoding='utf-8')\n",
        encoding="utf-8",
    )
    workflow_cli.apply(
        "local",
        [
            {
                "id": "produce",
                "name": "produce",
                "kind": "tool",
                "capability": "tool.command",
                "parameters": {"argv": [sys.executable, str(produce_script)]},
            },
            {
                "id": "deliver",
                "name": "deliver",
                "kind": "tool",
                "capability": "tool.command",
                "parameters": {"argv": [sys.executable, str(deliver_script)]},
            },
        ],
        [{"source": "produce", "on_result": "succeeded", "target": "deliver"}],
    )
    detached = workflow_cli.call("run", "local", "--detach")
    assert detached.returncode == 5, detached.stderr
    old_run_id = json.loads(detached.stdout)["run"]["run_id"]
    inserted = workflow_cli.call(
        "node",
        "insert",
        "local",
        "--after",
        "produce",
        "--id",
        "inspect",
        "--command",
        f'{sys.executable} {inspect_script} "two words"',
    )
    assert inserted.returncode == 0, inserted.stderr
    resumed = workflow_cli.call("resume", "--run", old_run_id)
    assert resumed.returncode == 0, resumed.stderr
    old_nodes = {execution["node_id"] for execution in json.loads(resumed.stdout)["executions"]}
    assert old_nodes == {"produce", "deliver"}
    assert not (workflow_cli.repository / "inspect-argv.json").exists()

    fresh = workflow_cli.call("run", "local")
    assert fresh.returncode == 0, fresh.stderr
    recorded_argv = json.loads(
        (workflow_cli.repository / "inspect-argv.json").read_text(encoding="utf-8")
    )
    assert recorded_argv == ["two words"]
    fresh_nodes = [execution["node_id"] for execution in json.loads(fresh.stdout)["executions"]]
    assert fresh_nodes == ["produce", "inspect", "deliver"]


def _use_managed_dsh_fixture(
    workflow_cli: _WorkflowCli, script_name: str, script_body: str
) -> None:
    """以同名可执行夹具复用 DSH 的已验证配置，版本与 Goal 策略仍走真实门禁。"""
    agent_script = workflow_cli.repository / script_name
    agent_script.write_text(
        f"#!{sys.executable}\n"
        "import sys\n"
        "if '--version' in sys.argv:\n"
        "    print('0.2.2-rc.5')\n"
        "    raise SystemExit(0)\n" + script_body,
        encoding="utf-8",
    )
    agent_script.chmod(0o755)
    with workflow_cli.config.open("a", encoding="utf-8") as config_file:
        config_file.write(f"\n[agent_runner.agents.dsh]\nbin = {json.dumps(str(agent_script))}\n")


@pytest.mark.parametrize("limit", ["node", "run", "tokens", "missing", "retry"])
def test_cli_failed_goal_turn_is_metered(workflow_cli: _WorkflowCli, limit: str) -> None:
    """非零退出仍占用一轮，拒绝隐式重放整个 Goal。"""
    _use_managed_dsh_fixture(
        workflow_cli,
        "dsh",
        "from pathlib import Path\n"
        "counter = Path('calls')\n"
        "again = counter.exists()\n"
        "with counter.open('a', encoding='utf-8') as log: log.write('x')\n"
        "if again: Path('weekly.md').write_text('done', encoding='utf-8')\n"
        'if Path(\'omit\').exists(): print(\'{"type":"result","session_id":"goal-session"}\')\n'
        "if not Path('omit').exists():\n"
        """    print('{"type":"result","session_id":"goal-session","usage":{"input_tokens":90,"output_tokens":10}}')\n"""
        "print('KC_RESULT: success')\n"
        "raise SystemExit(0 if again else 17)\n",
    )
    if limit == "missing":
        (workflow_cli.repository / "omit").touch()
    budgets = {"run": {"max_turns": 1}, "tokens": {"tokens": 100}, "missing": {"tokens": 500}}
    nodes = [
        {
            "id": "write",
            "name": "周报",
            "kind": "agent",
            "capability": "agent.lifecycle",
            "retry_budget": int(limit == "retry"),
            "parameters": {
                "role": "implementation",
                "agent": "dsh",
                "goal": {
                    "objective": "交付周报",
                    "expected_outputs": ["weekly.md"],
                    "max_turns": 1 if limit == "node" else 3,
                },
            },
        }
    ]
    if limit == "retry":
        # 显式重放整次激活可能绕过限轮，定义入口须在调用前拒绝。
        with pytest.raises(AssertionError, match="retry_budget"):
            workflow_cli.apply("failed-goal", nodes, [])
        assert not (workflow_cli.repository / "calls").exists()
        return
    workflow_cli.apply("failed-goal", nodes, [], run_budget=budgets.get(limit))
    completed = workflow_cli.call("run", "failed-goal")
    run_id = json.loads(completed.stdout)["run"]["run_id"]
    fresh = json.loads(workflow_cli.call("run-show", run_id).stdout)
    calls = (workflow_cli.repository / "calls").read_text(encoding="utf-8")
    assert calls == "x"
    assert len(fresh["attempts"]) == len(calls)
    execution = fresh["executions"][0]
    goal = execution["outputs"]["goal"]
    assert goal["last_attempt_id"] == fresh["attempts"][-1]["attempt_id"]
    assert goal["turn_count"] == execution["checkpoint"]["goal_budget"]["turn_count"] == len(calls)
    if limit == "missing":
        assert fresh["run"]["state"] == "needs_reconciliation"
        assert fresh["attempts"][0]["state"] == "unknown"
        return
    assert fresh["attempts"][0]["state"] == "failed"
    assert "17" in fresh["attempts"][0]["error_summary"]
    assert goal["usage"]["total_tokens"] == len(calls) * 100
    assert fresh["run"]["state"] == "failed"
    assert goal["first_stop_reason"] == ("tokens" if limit == "tokens" else "max_turns")
    assert goal["gaps"]


def test_cli_goal_second_turn_delivers_and_preserves_usage(workflow_cli: _WorkflowCli) -> None:
    """真实 CLI 在首轮缺件后补做一次，新进程可读轮次、产物与逐轮用量。"""
    _use_managed_dsh_fixture(
        workflow_cli,
        "dsh",
        "import json\n"
        "from pathlib import Path\n"
        "counter = Path('goal-calls.txt')\n"
        "call_count = int(counter.read_text(encoding='utf-8')) + 1 if counter.exists() else 1\n"
        "counter.write_text(str(call_count), encoding='utf-8')\n"
        "if call_count == 2:\n"
        "    Path('weekly.md').write_text('# 周报\\n真实来源', encoding='utf-8')\n"
        "print(json.dumps({'type': 'result', 'session_id': 'goal-session', "
        "'usage': {'input_tokens': 90 if call_count == 1 else 130, 'output_tokens': 10}}))\n"
        "print('首轮只有计划' if call_count == 1 else 'KC_RESULT: success')\n",
    )
    workflow_cli.apply(
        "goal-two-turns",
        [
            {
                "id": "write",
                "name": "撰写周报",
                "kind": "agent",
                "capability": "agent.lifecycle",
                "parameters": {
                    "role": "implementation",
                    "agent": "dsh",
                    "goal": {
                        "strategy": "managed",
                        "objective": "写出带真实来源的周报",
                        "expected_outputs": ["weekly.md"],
                        "max_turns": 4,
                    },
                },
            }
        ],
        [],
    )

    completed = workflow_cli.call("run", "goal-two-turns")

    assert completed.returncode == 0, completed.stderr
    run_id = json.loads(completed.stdout)["run"]["run_id"]
    fresh = workflow_cli.call("run-show", run_id)
    assert fresh.returncode == 0, fresh.stderr
    persisted = json.loads(fresh.stdout)
    assert persisted["run"]["state"] == "succeeded"
    assert len(persisted["attempts"]) == 2
    goal = persisted["executions"][0]["outputs"]["goal"]
    assert goal["turn_count"] == 2
    assert goal["usage"]["total_tokens"] == 240
    assert goal["deadline"].endswith("+00:00")
    assert goal["last_attempt_id"] == persisted["attempts"][-1]["attempt_id"]
    assert json.loads((workflow_cli.repository / "goal-calls.txt").read_text(encoding="utf-8")) == 2
    assert "真实来源" in (workflow_cli.repository / "weekly.md").read_text(encoding="utf-8")


def test_cli_connected_goals_have_independent_local_token_budgets(
    workflow_cli: _WorkflowCli,
) -> None:
    """两个串联 Goal 各自获得本地 token 额度，前置用量只进入运行总量。"""
    _use_managed_dsh_fixture(
        workflow_cli,
        "dsh",
        "import json, sys\n"
        "from pathlib import Path\n"
        "counter = Path('goal-calls.txt')\n"
        "call_count = int(counter.read_text(encoding='utf-8')) + 1 if counter.exists() else 1\n"
        "counter.write_text(str(call_count), encoding='utf-8')\n"
        "prompt = sys.stdin.read() + str(sys.argv)\n"
        "if 'first.md' in prompt:\n"
        "    Path('first.md').write_text('first complete', encoding='utf-8')\n"
        "if 'second.md' in prompt:\n"
        "    Path('second.md').write_text('second complete', encoding='utf-8')\n"
        "print(json.dumps({'type': 'result', 'session_id': f'session-{call_count}', "
        "'usage': {'input_tokens': 90, 'output_tokens': 10}}))\n"
        "print('KC_RESULT: success')\n",
    )
    goal_nodes = [
        {
            "id": node_id,
            "name": node_id,
            "kind": "agent",
            "capability": "agent.lifecycle",
            "parameters": {
                "role": "implementation",
                "agent": "dsh",
                "goal": {
                    "objective": f"complete {node_id}.md",
                    "expected_outputs": [f"{node_id}.md"],
                    "max_turns": 2,
                    "token_budget": 100,
                },
            },
        }
        for node_id in ("first", "second")
    ]
    workflow_cli.apply(
        "two-goal-local-budgets",
        goal_nodes,
        [{"source": "first", "on_result": "success", "target": "second"}],
    )

    completed = workflow_cli.call("run", "two-goal-local-budgets")

    assert completed.returncode == 0, completed.stderr
    run_id = json.loads(completed.stdout)["run"]["run_id"]
    persisted = json.loads(workflow_cli.call("run-show", run_id).stdout)
    assert persisted["run"]["state"] == "succeeded"
    assert [execution["state"] for execution in persisted["executions"]] == [
        "succeeded",
        "succeeded",
    ]
    assert (workflow_cli.repository / "goal-calls.txt").read_text(encoding="utf-8") == "2"
    assert (workflow_cli.repository / "first.md").is_file()
    assert (workflow_cli.repository / "second.md").is_file()


def test_cli_goal_deadline_expiry_preserves_gap_without_new_attempt(
    workflow_cli: _WorkflowCli,
) -> None:
    """等待期间到期只记录结构化停止，不创建没有真实调用的空尝试。"""
    from datetime import datetime

    _use_managed_dsh_fixture(
        workflow_cli,
        "dsh",
        "import json\n"
        "from pathlib import Path\n"
        "counter = Path('goal-calls.txt')\n"
        "call_count = int(counter.read_text(encoding='utf-8')) + 1 if counter.exists() else 1\n"
        "counter.write_text(str(call_count), encoding='utf-8')\n"
        "print(json.dumps({'type': 'result', 'session_id': 'deadline-session', "
        "'usage': {'input_tokens': 90, 'output_tokens': 10}}))\n"
        "print('仍然只有计划')\n",
    )
    workflow_cli.apply(
        "goal-deadline",
        [
            {
                "id": "write",
                "name": "撰写周报",
                "kind": "agent",
                "capability": "agent.lifecycle",
                "budget_seconds": 5,
                "parameters": {
                    "role": "implementation",
                    "agent": "dsh",
                    "goal": {
                        "strategy": "managed",
                        "objective": "写出周报",
                        "expected_outputs": ["weekly.md"],
                        "max_turns": 4,
                        "no_progress_turns": 4,
                    },
                },
            }
        ],
        [],
    )

    first_turn = workflow_cli.call("run", "goal-deadline", "--max-nodes", "1")
    assert first_turn.returncode == 5, first_turn.stderr
    run_id = json.loads(first_turn.stdout)["run"]["run_id"]
    waiting = json.loads(workflow_cli.call("run-show", run_id).stdout)
    first_attempt_id = waiting["attempts"][0]["attempt_id"]
    assert waiting["executions"][0]["outputs"]["goal"]["last_attempt_id"] == first_attempt_id
    # 等持久化的实际截止时间，给首轮进程启动留出余量。
    deadline = datetime.fromisoformat(waiting["executions"][0]["outputs"]["goal"]["deadline"])
    time.sleep(max(0, deadline.timestamp() - time.time()) + 0.1)

    expired = workflow_cli.call("resume", "--run", run_id)

    assert expired.returncode == 1, expired.stderr
    persisted = json.loads(workflow_cli.call("run-show", run_id).stdout)
    goal = persisted["executions"][0]["outputs"]["goal"]
    assert persisted["run"]["state"] == "failed"
    assert goal["first_stop_reason"] == "seconds"
    assert goal["turn_count"] == 1
    assert goal["gaps"]
    assert goal["last_attempt_id"] == first_attempt_id
    assert len(persisted["attempts"]) == 1
    assert (workflow_cli.repository / "goal-calls.txt").read_text(encoding="utf-8") == "1"


def test_cancel_human_output_uses_workflow_run_renderer(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """人工取消在 non-JSON 入口也显示运行结果，而非静默成功。"""
    from backend.api.cli_parsed_commands import workflow

    rendered_payloads: list[dict[str, object]] = []
    monkeypatch.setattr(
        workflow,
        "render_workflow_run_result",
        lambda payload: rendered_payloads.append(payload),
    )
    payload = {"run": {"run_id": "run-1", "state": "cancelled"}}

    workflow._render_human_workflow_result("cancel", payload)

    assert rendered_payloads == [payload]


def test_cli_agent_node_policy_isolation(workflow_cli: _WorkflowCli) -> None:
    """两个相同角色的真实子进程按各自策略执行，续接不消耗节点重试次数。"""
    script = workflow_cli.repository / "policy_agent.py"
    script.write_text(
        """import json, sys, time
from pathlib import Path
log = Path("starts.txt")
resumed = "--resume" in sys.argv
session = sys.argv[sys.argv.index("--resume")+1] if resumed else "new-" + str(time.time_ns())
with log.open("a", encoding="utf-8") as stream:
    stream.write(session + "\\n")
print(json.dumps({"type":"thread.started","thread_id":session}), flush=True)
if not resumed:
    time.sleep(3)
print(json.dumps({"type":"item.completed","item":{"type":"agent_message","text":"KC_RESULT: approved"}}))
""",
        encoding="utf-8",
    )
    with workflow_cli.config.open("a", encoding="utf-8") as config:
        config.write(
            "\n[agent_runner.runner]\ntimeout_resume_attempts = 0\n"
            "[agent_runner.agents.probe]\n"
            f"bin = {json.dumps(sys.executable)}\n"
            'label = "agent/probe"\nsupports_resume = true\n'
            'resume_args = ["--resume", "{session_id}"]\n'
            "[agent_runner.agents.probe.profiles.deliberate]\n"
            f"args = [{json.dumps(str(script))}]\n"
            'prompt_delivery = "argv_tail"\noutput_protocol = "codex-json-lines"\nread_only = true\n'
        )
    nodes = [
        {
            "id": name,
            "name": name,
            "kind": "agent",
            "capability": "agent.lifecycle",
            "parameters": {"role": "verifier", "agent": "probe", "execution_policy": policy},
        }
        for name, policy in (
            (
                "first",
                {
                    "timeout_seconds": 10,
                    "inactivity_timeout_seconds": 1,
                    "timeout_resume_attempts": 1,
                },
            ),
            ("second", {"timeout_seconds": 8, "inactivity_timeout_seconds": 0}),
        )
    ]
    workflow_cli.apply(
        "policy-probe", nodes, [{"source": "first", "on_result": "approved", "target": "second"}]
    )
    completed = workflow_cli.call("run", "policy-probe")
    assert completed.returncode == 0, completed.stderr + completed.stdout
    starts = (workflow_cli.repository / "starts.txt").read_text(encoding="utf-8").splitlines()
    assert len(starts) == 3
    assert starts[0] == starts[1] != starts[2]
    assert [step["result"] for step in json.loads(completed.stdout)["executions"]] == [
        "approved",
        "approved",
    ]
