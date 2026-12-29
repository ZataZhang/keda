"""隔离仓库的计划确认与外部评论回执。"""

import json
import os
import socket
import sqlite3
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path

import pytest

from backend.api.cli_output import CliError
from backend.api.cli_recovery_selection import read_selection
from backend.core.shared.models.agent_runner import IssueSummary
from backend.core.use_cases import agent_runner_factory as factory
from backend.core.use_cases.agent_execution_request import AgentExecutionRequest
from backend.core.use_cases.agent_runner_reclaim import format_claim_marker
from backend.core.use_cases.delivery_continuation import interrupted_delivery
from backend.core.use_cases.recovery_evidence import has_recovered_evidence
from backend.infrastructure.persistence.console_store_workflows import SqliteWorkflowRunStore
from backend.infrastructure.persistence.runner_recovery_store import SqliteRunnerRecoveryStore
from backend.infrastructure.process_runner import SubprocessRunner
from tests.conftest import FakeGitHubClient
from tests.test_delivery_continuation import fail_evidence


def test_strict_selection(tmp_path):
    path = tmp_path / "selection.json"
    row = {"repo_id": "repo", "issue_number": 42, "plan_id": "a" * 24}
    path.write_text(json.dumps([row]), encoding="utf-8")
    assert read_selection(path, "repo") == {42: "a" * 24}
    for rows in (
        [],
        [row, row],
        [row, dict(row, repo_id="other")],
        [dict(row, action="publish")],
        [dict(row, issue_number=True)],
        [dict(row, plan_id="unknown")],
    ):
        path.write_text(json.dumps(rows), encoding="utf-8")
        with pytest.raises(CliError):
            read_selection(path, "repo")


_GH = """
import json,sys,os
from pathlib import Path
base = Path(__file__).parent
state=json.loads((base/'state.json').read_text(encoding="utf-8"))
args=" ".join(sys.argv[1:])
with (base/'trace').open('a',encoding='utf-8') as stream:
    print(args,file=stream)
if 'rate_limit' in args: response={'resources':{}}
elif args=='api user': response={'login':'owner'}
elif 'POST' in args and '/comments' in args:
    body=Path(sys.argv[-1].split('@',1)[1]).read_text(encoding="utf-8")
    if not os.getenv("RECONNECT"):
        (base/'accepted').write_text(body,encoding="utf-8")
        sys.exit("connection reset by peer")
    response=dict(state['comments'][0],id=903+len(state['comments']),body=body)
    state['comments'].append(response)
    (base/'state.json').write_text(json.dumps(state),encoding="utf-8")
elif '/comments' in args:
    if os.getenv("FAIL_SUPERVISION"):
        first=base/"supervision-first-read"
        if first.exists(): sys.exit("HTTP 403: permission denied")
        first.touch()
    if state.get('denied'): sys.exit("HTTP 403: permission denied")
    comments=state['comments']
    if state.get('visible'):
        comments.append(dict(comments[0],id=902,body=(base/'accepted').read_text(encoding="utf-8")))
    response=[comments]
elif '/issues/42/labels' in args:
    from urllib.parse import unquote
    if "POST" in args:
        state['issue']['labels'].extend({"name":arg.split("=",1)[1]} for arg in sys.argv if arg.startswith("labels[]="))
    elif "DELETE" in args:
        removed=unquote(sys.argv[-1].split("/labels/")[-1])
        state['issue']['labels']=[entry for entry in state['issue']['labels'] if entry['name']!=removed]
    (base/"state.json").write_text(json.dumps(state),encoding="utf-8")
    response=state["issue"]["labels"]
elif "/issues/71" in args: response=dict(state['issue'],number=71,labels=[])
elif "/pulls/71" in args: response=state["draft"]
elif args.startswith("pr edit 71 "): response={}
elif '/issues/42' in args: response=state['issue']
elif '/pulls?' in args: response=[state['draft']]
elif '/check-runs' in args: response=[{'check_runs':[]}]
elif "/status" in args: response={"statuses":[]}
else: sys.exit(1)
print(json.dumps(response))
"""


@pytest.fixture
def isolated_recovery(tmp_path, monkeypatch):
    if os.name == "nt":
        pytest.skip("受控 gh 进程使用 POSIX 可执行脚本")
    repo = tmp_path / "repo"
    repo.mkdir()

    def git(*args):
        return subprocess.check_output(["git", *args], cwd=repo, text=True).strip()

    git("init", "-q", "-b", "issue-42")
    (repo / ".gitignore").write_text(
        ".agent-runner/\n.kedacode/\ntasks/evidence/\n", encoding="utf-8"
    )
    (repo / ".kedacode.toml").write_text(
        '[agent_runner.repository]\nid="repo"\nenabled=true\ngithub_repo="sample/demo"\n',
        encoding="utf-8",
    )
    git("add", ".")
    git("-c", "user.name=demo", "-c", "user.email=demo@example.invalid", "commit", "-qm", "initial")
    head = git("rev-parse", "HEAD")
    remote = tmp_path / "remote.git"
    git("init", "--bare", "-q", str(remote))
    git("remote", "add", "origin", str(remote))
    git("push", "-q", "origin", "HEAD", "HEAD:refs/heads/main")
    database = tmp_path / "history.db"
    config = tmp_path / "config.toml"
    config.write_text(
        f'[agent_runner.worktree]\npath_command="pwd"\ncreate_command="git status --porcelain"\nprovision_database=false\n[agent_runner.validation]\nverifier_enabled=true\n[agent_runner.runner]\nmax_recovery_attempts=0\ncloseout_agent_enabled=false\n[agent_runner.console]\nhistory_db_path="{database}"\n[agent_runner.repositories.repo]\npath="{repo}"\nenabled=true\n',
        encoding="utf-8",
    )
    store = SqliteWorkflowRunStore(database)
    monkeypatch.setattr(factory, "create_workflow_run_store", lambda: store)
    issue = IssueSummary(
        42,
        "sample",
        "https://github.com/sample/demo/issues/42",
        '<!-- kc:structured-evidence version=1 language="zh-CN" -->\n\n## Realistic Validation\n\n- [ ] **检查分支**：核对当前 Git 分支。\n',
        ("agent/failed",),
    )
    monkeypatch.setenv("KEDACODE_CONFIG", str(config))
    settings = factory.load_fresh_agent_runner_settings()
    runtime_config = factory.resolve_repository_targets(settings, repo_id="repo")[0].config
    request = AgentExecutionRequest(
        "codex",
        issue,
        repo,
        runtime_config,
        SubprocessRunner(),
        head,
        "issue-42",
        FakeGitHubClient(),
        repo_id="repo",
    )
    gh = tmp_path / "gh"
    gh.write_text(f"#!{sys.executable}\n" + _GH, encoding="utf-8")
    gh.chmod(0o755)
    state = {
        "issue": {
            "number": 42,
            "title": issue.title,
            "html_url": issue.url,
            "body": issue.body,
            "labels": [{"name": "agent/failed"}],
        },
        "comments": [
            {
                "body": format_claim_marker(socket.gethostname(), 99999999),
                "updated_at": "2026-01-01T00:00:00Z",
                "id": 901,
                "user": {"login": "owner"},
            }
        ],
        "draft": {
            "number": 71,
            "head": {"sha": head, "ref": "issue-42"},
            "base": {"sha": head},
            "draft": True,
            "body": "",
            "html_url": "https://github.com/sample/demo/pull/71",
        },
    }
    environment = {
        "PATH": f"{tmp_path}:{os.environ['PATH']}",
        "HOME": str(tmp_path),
        "KEDACODE_CONFIG": str(config),
        "KEDACODE_NO_UPDATE_CHECK": "1",
    }

    def cli(*args, expected=None):
        if expected is not None:
            (tmp_path / "state.json").write_text(json.dumps(state), encoding="utf-8")
        result = subprocess.run(
            [
                str(Path(sys.executable).with_name("kc")),
                "recover",
                "--repo-id",
                "repo",
                "--json",
                *args,
            ],
            cwd=repo,
            env=environment,
            capture_output=True,
            check=False,
            text=True,
            timeout=60,
        )
        assert result.returncode in ((0, 5) if expected is None else (expected,)), (
            result.stdout,
            result.stderr,
        )
        payload = json.loads(result.stdout or result.stderr)
        print(
            "kc recover",
            *(Path(arg).name for arg in args),
            "exit",
            result.returncode,
            [receipt["detail"] for receipt in payload.get("receipts", [])],
        )
        if "history" in payload:
            print(
                "  ",
                [
                    (step["node_id"], step["state"])
                    for step in payload["history"]
                    if "parent_run_id" in step
                ],
            )
            print(
                "  ",
                payload["action"],
                "draft",
                payload["draft_number"],
                "safe",
                payload["safe"],
                payload["plan_id"],
            )
        return payload

    return repo, git, head, database, store, request, state, environment, cli


@pytest.mark.parametrize("batch_first", [False, True])
def test_cli_rechecks_evidence_under_locks(tmp_path, monkeypatch, isolated_recovery, batch_first):
    """验证并发回执与原草稿。"""
    repo, git, head, database, store, request, state, environment, cli = isolated_recovery
    for agent in ("claude", "codex", "kimi", "gemini", "opencode"):
        executable = tmp_path / agent
        executable.write_text('#!/bin/sh\necho "$0" >> "$HOME/models"\nexit 1\n', encoding="utf-8")
        executable.chmod(0o755)
    consumer = """
from pathlib import Path
from backend.core.use_cases import agent_runner_factory as factory
from backend.core.use_cases.agent_runner_issue_handlers import run_delivery_graph
from backend.core.use_cases.issue_workspace import bind_issue_workspace
from backend.infrastructure.process_runner import SubprocessRunner
repo=Path.cwd()
client=factory.create_github_client(repo)
config=factory.resolve_repository_targets(factory.load_fresh_agent_runner_settings(),repo_id="repo")[0].config
issue=client.get_issue(42)
bind_issue_workspace(repo,issue,repo,branch="issue-42")
with client.issue_supervision_lock(42) as owned:
    assert owned
    run_delivery_graph(issue=issue, repo_path=repo,config=config,github_client=client,process_runner=SubprocessRunner(),agent="codex",repo_id="repo")
"""

    def consume():
        return subprocess.run(
            [sys.executable, "-c", consumer],
            cwd=repo,
            env={**environment, "PATH": f"{tmp_path}:/usr/bin:/bin", "RECONNECT": "1"},
            text=True,
            capture_output=True,
            timeout=150,
            check=False,
        )

    builder = tmp_path / "codex"
    builder.write_text(
        """#!/bin/sh
set -eu
case "$*" in *read-only*) exit 1 ;; esac
echo implement >> "$HOME/implementation"
echo verified > result.txt
git add result.txt
git -c user.name=demo -c user.email=demo@example.invalid commit -qm implementation
git push -q origin HEAD
echo done
""",
        encoding="utf-8",
    )
    state["issue"]["labels"] = [{"name": "agent/ready"}]
    (tmp_path / "state.json").write_text(json.dumps(state), encoding="utf-8")
    initial = consume()
    root = store.latest_issue_workflow("repo", 42)
    assert root and interrupted_delivery(store, root), initial.stderr
    assert (tmp_path / "implementation").read_text(encoding="utf-8").splitlines() == ["implement"]
    head = git("rev-parse", "HEAD")
    state.update(json.loads((tmp_path / "state.json").read_text(encoding="utf-8")))
    state["draft"]["head"]["sha"] = head
    print("original delivery", root.state, head)
    state["issue"]["labels"] = [{"name": "agent/failed"}]
    (tmp_path / "trace").rename(tmp_path / "initial-trace")
    comments_query = "select state,remote_reference from runner_external_operations where operation_kind='issue_comment' order by remote_reference"
    with sqlite3.connect(database) as connection:
        original_comments = connection.execute(comments_query).fetchall()
    builder.write_text(
        '#!/bin/sh\necho repeat >> "$HOME/implementation"\nexit 1\n', encoding="utf-8"
    )
    sibling = tmp_path / "other"
    git("clone", "-q", "--local", str(repo), str(sibling))
    other = replace(
        request,
        repo_id="other",
        worktree_path=sibling,
        issue=replace(request.issue, url="https://github.com/sample/other/issues/42"),
    )
    fail_evidence(other)
    other_root = store.latest_issue_workflow("other", 42)
    other_step = interrupted_delivery(store, other_root)
    assert other_step and other_step.resumes_evidence
    evidence = repo / "tasks/evidence/issue-42"
    evidence.mkdir(parents=True)
    artifact = evidence / "rv-1-output.txt"
    artifact.write_text(git("branch", "--show-current"), encoding="utf-8")
    manifest = {
        "version": 1,
        "language": "zh-CN",
        "items": [
            {
                "item_number": 1,
                "item_name": "检查分支",
                "command": "git branch --show-current",
                "evidence_files": [artifact.name],
                "output_summary": "当前分支为 issue-42。",
                "explanation": "在隔离仓库中读取当前 Git 分支。",
                "risks": "仅验证本地仓库。",
                "negative_control": "切换到不同分支重新读取",
                "expected_fail": "输出不再匹配 issue-42。",
            }
        ],
    }
    (evidence / "evidence.json").write_text(
        json.dumps(manifest, ensure_ascii=False), encoding="utf-8"
    )
    preview = cli("--all-failed", "--dry-run", expected=10)
    assert [plan["repo_id"] for plan in preview["plans"]] == ["repo"]
    assert preview["selection"], preview
    single = cli("--issue", "42", "--dry-run", expected=10)
    assert single["plan_id"] != preview["selection"][0]["plan_id"]
    assert not single["safe"] and single["queue_review"]
    assert single["draft_number"] == 71
    selection = tmp_path / "selection.json"
    selection.write_text(json.dumps(preview["selection"]), encoding="utf-8")
    apply = ("--all-failed", "--safe-only", "--apply-plan", str(selection))
    state["issue"]["labels"] = [{"name": "human/taken-over"}]
    assert not cli(*apply, expected=5)["receipts"][0]["applied"]
    state["issue"]["labels"] = [{"name": "agent/failed"}]
    state["denied"] = True
    (tmp_path / "state.json").write_text(json.dumps(state), encoding="utf-8")
    writer = subprocess.run(
        [
            sys.executable,
            "-c",
            "from pathlib import Path; from backend.core.use_cases import agent_runner_factory as factory; factory.create_github_client(Path.cwd()).comment_issue(42,'receipt probe')",
        ],
        cwd=repo,
        env=environment,
        capture_output=True,
        check=False,
        text=True,
        timeout=45,
    )
    assert writer.returncode and (tmp_path / "accepted").exists(), writer.stderr
    assert not cli(*apply, expected=5)["receipts"][0]["applied"]
    state["denied"] = False
    assert not cli(*apply, expected=5)["receipts"][0]["applied"]
    state["visible"] = True
    (tmp_path / "state.json").write_text(json.dumps(state), encoding="utf-8")
    assert not cli("--issue", "42", "--apply-plan", preview["selection"][0]["plan_id"], expected=5)[
        "receipts"
    ][0]["applied"]
    if batch_first:
        first = cli(*apply, expected=0)
        assert "已复查" in first["receipts"][0]["detail"]
        # 新进程从正式 Console 路由回读 CLI 产生的回执，不能再执行本地检查。
        console = subprocess.run(
            [
                sys.executable,
                "-c",
                """
from fastapi.testclient import TestClient
from backend.api.app import create_app
client = TestClient(create_app(),base_url="http://localhost")
root = "/api/v1/agent-runner/console/repositories/repo/"
preview = client.post(root+"recovery-preview",json={"issue_numbers":[42]})
assert preview.status_code == 200, preview.text
plan = preview.json()["plans"][0]
assert plan["safe"], plan
choice = {"issue_number":42,"plan_id":plan["plan_id"]}
batch = client.post(root+"recovery-apply",json={"selection":[choice]})
assert batch.status_code == 200 and "未重复" in batch.json()["receipts"][0]["detail"],batch.text
action = root+"issues/42/actions"
single = client.post(action,json={"action":"apply_recovery_plan","plan_id":plan["plan_id"]})
assert single.status_code == 200 and "未重复" in single.json()["detail"], single.text
assert client.post(action,json={"action":"apply_recovery_plan","plan_id":"0"*24}).status_code == 409
""",
            ],
            cwd=repo,
            env=environment,
            text=True,
            capture_output=True,
            timeout=90,
            check=False,
        )
        assert console.returncode == 0, (console.stdout, console.stderr)
        repeated = cli(*apply, expected=0)
        assert "未重复" in repeated["receipts"][0]["detail"]
        assert "labels[]=" not in (tmp_path / "trace").read_text(encoding="utf-8")
    with ThreadPoolExecutor(max_workers=2) as workers:
        confirmations = [
            workers.submit(cli, "--issue", "42", "--apply-plan", single["plan_id"])
            for _ in range(2)
        ]
        confirmations = [future.result() for future in confirmations]
    assert sum("已交回" in str(result) for result in confirmations) == 1, confirmations
    assert sum("已复查" in str(result) for result in confirmations) == int(not batch_first)
    state.update(json.loads((tmp_path / "state.json").read_text(encoding="utf-8")))
    assert state["issue"]["labels"] == [{"name": "agent/ready"}]
    assert (tmp_path / "trace").read_text(encoding="utf-8").count("labels[]=agent/ready") == 1
    after = cli("--issue", "42", "--diagnose", expected=0)
    assert after["history"] == single["history"]
    assert not after["safe"] and not after["queue_review"]
    assert state["draft"]["number"] == single["draft_number"]
    with sqlite3.connect(database) as connection:
        assert connection.execute(
            "select state from runner_external_operations where operation_kind='local_evidence_check'"
        ).fetchall() == [("confirmed",)]
        assert connection.execute(comments_query).fetchall() == sorted(
            [*original_comments, ("confirmed", "902")]
        )

        print(
            "SQLite",
            connection.execute(
                "select operation_kind,state,remote_reference from runner_external_operations where remote_reference in ('902','71')"
            ).fetchall(),
        )
    writes = sum(
        "POST" in line and "/comments" in line
        for line in (tmp_path / "trace").read_text(encoding="utf-8").splitlines()
    )
    print("gh POST", writes)
    assert writes == 1
    reopened = SqliteWorkflowRunStore(database)
    assert reopened.latest_issue_workflow("other", 42) == other_root
    assert interrupted_delivery(reopened, other_root) == other_step
    assert "sample/other" not in (tmp_path / "trace").read_text(encoding="utf-8")
    assert not git("status", "--porcelain")
    monkeypatch.setattr(
        factory, "create_runner_recovery_store", lambda: SqliteRunnerRecoveryStore(database)
    )
    continuation = interrupted_delivery(store, store.latest_issue_workflow("repo", 42))
    resumed = replace(request, resume_step=continuation.step)
    artifact.write_text("changed", encoding="utf-8")
    assert not has_recovered_evidence(resumed)
    artifact.write_text("issue-42", encoding="utf-8")
    assert not cli(*apply, expected=5)["receipts"][0]["applied"]
    assert not (tmp_path / "models").exists()
    result = consume()
    history = reopened.list_executions(continuation.child.run_id)
    print("consumer", [(step.node_id, step.state.value) for step in history])
    assert [step.node_id for step in history] == [
        "prepare",
        "implement",
        "check",
        "prd",
        "evidence",
        "commit",
        "verifier",
    ], result.stderr
    assert history[-3].outputs.get("reused_local_evidence") is True
    assert history[-2].outputs.get("commit_sha") == head
    assert history[-1].state != "succeeded", result.stderr
    assert "VerifierUnavailableError" in result.stderr, result.stderr
    assert (tmp_path / "models").exists(), result.stderr
    trace = (tmp_path / "trace").read_text(encoding="utf-8")
    assert "pr create" not in trace and "POST repos/sample/demo/pulls" not in trace
    assert git("rev-parse", "HEAD") == head
    assert history[-1].outputs.get("rv_failed_count") == 0
    assert history[-1].outputs.get("rv_item_count") == 1
    state.update(json.loads((tmp_path / "state.json").read_text(encoding="utf-8")))
    review = cli("--issue", "42", "--diagnose", expected=0)
    assert review["action"] == "resume_verifier" and not review["safe"]
    assert review["history"][-1]["node_id"] == "verifier"
    print(
        "draft",
        state["draft"]["number"],
        "implementation calls",
        1,
        "review pending",
        review["action"],
    )
    assert (tmp_path / "implementation").read_text(encoding="utf-8").splitlines() == ["implement"]


def test_supervision_budget_after_new_head(tmp_path, isolated_recovery):
    """监督失败后更换版本仍保留修复额度。"""
    repo, git, head, _, store, _, state, environment, cli = isolated_recovery
    writes = 0
    # 用受控 gh 在发布交接后、首次监督读取时制造服务故障，保留实际监督图。
    from backend.core.use_cases.agent_runner_events import format_event_marker

    state["issue"]["labels"] = [{"name": "agent/supervising"}]
    state["visible"] = False
    state["comments"] = [
        dict(
            state["comments"][0],
            id=1000 + index,
            body=format_event_marker(
                phase="post_pr_rework_requested",
                cycle=index,
                head_sha=revision,
                action="repair_pr_branch",
                pr_branch="issue-42",
            ),
        )
        for index, revision in enumerate(("a" * 40, head), 1)
    ]
    (tmp_path / "state.json").write_text(json.dumps(state), encoding="utf-8")
    bootstrap = """
from pathlib import Path
from backend.core.use_cases import agent_runner_factory as factory
from backend.core.use_cases.agent_runner_supervisor import start_published_pr_supervision
from backend.infrastructure.process_runner import SubprocessRunner
repo=Path.cwd()
client=factory.create_github_client(repo)
config=factory.resolve_repository_targets(factory.load_fresh_agent_runner_settings(),repo_id="repo")[0].config
issue=client.get_issue(42)
pr=client.get_pull_request_context("issue-42",require_success=True)
with client.issue_supervision_lock(42) as owned:
    assert owned
    start_published_pr_supervision(issue=issue, worktree_path=repo,config=config,github_client=client,
        process_runner=SubprocessRunner(),pr_context=pr,supervisor_agent="codex",repo_id="repo")
"""
    failed_supervision = subprocess.run(
        [sys.executable, "-c", bootstrap],
        cwd=repo,
        env={**environment, "PATH": f"{tmp_path}:/usr/bin:/bin", "FAIL_SUPERVISION": "1"},
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    persisted = store.latest_issue_workflow("repo", 42)
    assert (
        persisted.workflow_id == "pr-supervision" and persisted.state == "failed"
    ), failed_supervision.stderr
    assert [
        (step.node_id, step.state.value) for step in store.list_executions(persisted.run_id)
    ] == [("handoff", "succeeded"), ("supervisor", "failed")], failed_supervision.stderr
    before = cli("--issue", "42", "--diagnose", expected=0)
    assert before["remaining_budget"] == {"used": 2, "limit": 2, "remaining": 0}
    git(
        "-c",
        "user.name=demo",
        "-c",
        "user.email=demo@example.invalid",
        "commit",
        "--allow-empty",
        "-qm",
        "advance",
    )
    git("push", "-q", "origin", "HEAD")
    new_head = git("rev-parse", "HEAD")
    state["draft"]["head"]["sha"] = new_head
    revised = cli("--all-failed", "--dry-run", expected=10)["plans"][0]
    assert revised["remote_commit"] == new_head and revised["recorded_commit"] == head
    assert revised["remaining_budget"] == before["remaining_budget"]
    assert revised["owner"] == "human" and revised["action"] == "request_human"
    assert "旧结果失效" in revised["reason"]
    cli("--issue", "42", "--apply-plan", revised["plan_id"], expected=4)
    assert store.latest_issue_workflow("repo", 42) == persisted
    assert (tmp_path / "trace").read_text(encoding="utf-8").count("POST") == writes
    print("supervision", revised["reason"], revised["remaining_budget"])
