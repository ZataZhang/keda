"""独立工作流的真实 CLI 续跑与失败分支回归。"""

from __future__ import annotations

import json
import os
import shutil
import sqlite3
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from backend.core.shared.models.agent_runner import AppConfig
from backend.core.shared.models.workflow import WorkflowNode, WorkflowNodeKind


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

    def apply(self, workflow_id: str, nodes: list[dict], edges: list[dict]) -> None:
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
    # 构造进程中断后留下的运行中状态；恢复仍通过新 CLI 与真实 SQLite 完成。
    with sqlite3.connect(workflow_cli.database) as connection:
        connection.execute(
            "UPDATE workflow_runs SET state = 'running' WHERE run_id = ?", (interrupted_id,)
        )
        connection.execute(
            "UPDATE workflow_node_executions SET state = 'running' WHERE run_id = ?",
            (interrupted_id,),
        )
    resumed_interrupted = workflow_cli.call("resume", "--run", interrupted_id)
    assert resumed_interrupted.returncode == 0, resumed_interrupted.stderr
    assert json.loads(resumed_interrupted.stdout)["run"]["state"] == "succeeded"
    print("OFFLINE_INTERRUPTED_RESUME: simulated running tool state -> succeeded")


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
    issue = object()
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
        context, {"role": role_name, "agent": "stub"}, SimpleNamespace(), object()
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
            context, {"role": "content_generation", "agent": "stub"}, SimpleNamespace(), object()
        )


@pytest.mark.parametrize("change", ["unchanged", "changed", "deleted"])
def test_external_memory_delivery(workflow_cli: _WorkflowCli, change: str) -> None:
    """真实 CLI 分离启动后只向获准节点发送原版，命令和账本不泄漏正文。"""
    source = workflow_cli.repository.parent.resolve() / "personal.md"
    source.write_text("## Guidance\nPRIVATE_ONLY_66", encoding="utf-8")
    script = workflow_cli.repository / "capture.py"
    script.write_text(
        "import sys\nfrom pathlib import Path\n"
        "with Path('observed').open('a',encoding='utf-8') as stream:\n"
        " print('PRIVATE_ONLY_66' in sys.argv[-1],file=stream)\n"
        "print('KC_RESULT: approved')\n",
        encoding="utf-8",
    )
    with workflow_cli.config.open("a", encoding="utf-8") as config:
        config.write(
            "\n[agent_runner.agents.reader]\n"
            f"bin = {json.dumps(sys.executable)}\n"
            'label = "agent/reader"\n'
            "[agent_runner.agents.reader.profiles.deliberate]\n"
            f"args = [{json.dumps(str(script))}]\n"
            'prompt_delivery = "argv_tail"\noutput_protocol = "plain"\nread_only = true\n'
        )
    workflow_cli.apply(
        "reading",
        [
            {
                "id": node,
                "name": node,
                "kind": "agent",
                "capability": "agent.lifecycle",
                "parameters": {"role": "verifier", "agent": "reader"},
            }
            for node in ("allowed", "other")
        ],
        [{"source": "allowed", "on_result": "approved", "target": "other"}],
    )
    start = workflow_cli.call(
        "run", "reading", "--detach", "--memory-file", str(source), "--memory-node", "allowed"
    )
    assert '"run_id"' in start.stdout, (start.stderr, start.stdout)
    run_id = json.loads(start.stdout)["run"]["run_id"]
    if change == "changed":
        source.write_text("PRIVATE_ONLY_66 updated", encoding="utf-8")
    elif change == "deleted":
        source.unlink()
    end = workflow_cli.call("resume", "--run", run_id)
    assert end.returncode == 0, (end.stdout, end.stderr)
    assert (workflow_cli.repository / "observed").read_text(encoding="utf-8").splitlines() == [
        str(change == "unchanged"),
        "False",
    ]
    facts = workflow_cli.call("run-show", run_id, "--facts")
    assert facts.returncode == 0, (facts.stdout, facts.stderr)
    assert str(source) not in facts.stdout and "PRIVATE_ONLY_66" not in facts.stdout
    record = json.loads(facts.stdout)["memory"][0]
    assert (
        record["status"]
        == {"unchanged": "delivered", "changed": "changed", "deleted": "unavailable"}[change]
    )
    for selector in (
        ["list"],
        ["show", "--run", run_id],
        ["show", "--workflow", "reading"],
        ["history", record["sections"][0]["memory_id"]],
    ):
        query = subprocess.run(
            [
                str(workflow_cli.executable),
                "memory",
                *selector,
                "--repo",
                str(workflow_cli.repository),
                "--json",
            ],
            env=workflow_cli.environment,
            cwd=workflow_cli.repository,
            capture_output=True,
            text=True,
            check=False,
        )
        assert query.returncode == 0, (query.stdout, query.stderr)
        assert json.loads(query.stdout)["history"] == [record]
