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
from backend.core.use_cases.delivery_node_record import CommitInputs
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
import json,sys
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
    (base/'accepted').write_text(body,encoding="utf-8")
    sys.exit("connection reset by peer")
elif '/comments' in args:
    if state.get('denied'): sys.exit("HTTP 403: permission denied")
    comments=state['comments']
    if state.get('visible'):
        comments.append(dict(comments[0],id=902,body=(base/'accepted').read_text(encoding="utf-8")))
    response=[comments]
elif '/issues/42' in args: response=state['issue']
elif '/pulls?' in args: response=[state['draft']]
elif '/check-runs' in args: response=[{'check_runs':[]}]
elif "/status" in args: response={"statuses":[]}
else: sys.exit(1)
print(json.dumps(response))
"""


@pytest.mark.skipif(os.name == "nt", reason="受控 gh 进程使用 POSIX 可执行脚本")
def test_cli_rechecks_evidence_under_locks(tmp_path, monkeypatch):
    """在真实 Git、SQLite 和新 CLI 进程中拒绝接管并核对重复回执。"""
    repo = tmp_path / "repo"
    repo.mkdir()

    def git(*args):
        return subprocess.check_output(["git", *args], cwd=repo, text=True).strip()

    git("init", "-q", "-b", "issue-42")
    (repo / ".gitignore").write_text(".agent-runner/\ntasks/evidence/\n", encoding="utf-8")
    (repo / ".kedacode.toml").write_text(
        '[agent_runner.repository]\nid="repo"\nenabled=true\ngithub_repo="sample/demo"\n',
        encoding="utf-8",
    )
    git("add", ".")
    git("-c", "user.name=demo", "-c", "user.email=demo@example.invalid", "commit", "-qm", "initial")
    head = git("rev-parse", "HEAD")
    database = tmp_path / "history.db"
    config = tmp_path / "config.toml"
    config.write_text(
        f'[agent_runner.console]\nhistory_db_path="{database}"\n[agent_runner.repositories.repo]\npath="{repo}"\nenabled=true\n',
        encoding="utf-8",
    )
    store = SqliteWorkflowRunStore(database)
    monkeypatch.setattr(factory, "create_workflow_run_store", lambda: store)
    issue = IssueSummary(
        42,
        "sample",
        "https://github.com/sample/demo/issues/42",
        "## Realistic Validation\n\n- [ ] Verify local output\n",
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
    snapshot = CommitInputs(request, has_prd=False)
    fail_evidence(request, stage_inputs=lambda node: snapshot.for_node(node, 0, ""))
    evidence = repo / "tasks/evidence/issue-42"
    evidence.mkdir(parents=True)
    (evidence / "rv-1-output.txt").write_text("local check output", encoding="utf-8")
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
        payload = json.loads(result.stdout)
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

    preview = cli("--all-failed", "--dry-run", expected=10)
    assert preview["selection"], preview
    single = cli("--issue", "42", "--dry-run", expected=10)
    assert single["plan_id"] == preview["selection"][0]["plan_id"]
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
    with ThreadPoolExecutor(max_workers=2) as workers:
        confirmations = [
            workers.submit(cli, "--issue", "42", "--apply-plan", single["plan_id"])
            for _ in range(2)
        ]
        receipts = [future.result()["receipts"][0] for future in confirmations]
    assert sum(receipt["detail"].startswith("已复查") for receipt in receipts) == 1
    repeated = cli(*apply, expected=0)
    after = cli("--issue", "42", "--diagnose", expected=0)
    assert after["history"] == single["history"]
    assert after["draft_number"] == single["draft_number"]
    assert "未重复" in repeated["receipts"][0]["detail"]
    with sqlite3.connect(database) as connection:
        assert connection.execute(
            "select state from runner_external_operations where operation_kind='local_evidence_check'"
        ).fetchall() == [("confirmed",)]
        assert connection.execute(
            "select state,remote_reference from runner_external_operations where operation_kind='issue_comment'"
        ).fetchall() == [("confirmed", "902")]
        print(
            "SQLite",
            connection.execute(
                "select operation_kind,state,remote_reference from runner_external_operations"
            ).fetchall(),
        )
    writes = (tmp_path / "trace").read_text(encoding="utf-8").count("POST")
    print("gh POST", writes)
    assert writes == 1
    assert not git("status", "--porcelain")
    monkeypatch.setattr(
        factory, "create_runner_recovery_store", lambda: SqliteRunnerRecoveryStore(database)
    )
    continuation = interrupted_delivery(store, store.latest_issue_workflow("repo", 42))
    resumed = replace(request, resume_step=continuation.step)
    assert has_recovered_evidence(resumed)
    (evidence / "rv-1-output.txt").write_text("changed", encoding="utf-8")
    assert not has_recovered_evidence(resumed)
    assert not cli(*apply, expected=5)["receipts"][0]["applied"]
