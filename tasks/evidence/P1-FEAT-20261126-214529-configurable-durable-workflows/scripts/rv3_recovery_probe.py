"""隔离 TLS forge 上的工作流 PR 发布中断与竞争恢复探针。"""

from __future__ import annotations

import argparse
import json
import os
import signal
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(next(Path("tasks/evidence").glob("*agent-interruption-recovery/scripts"))))
import rv_harness
from backend.infrastructure.persistence.console_store_workflows import SqliteWorkflowRunStore
from run_recovery_rv import _read_forge_requests, _run_kc, _wait_until

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("--negative-control", action="store_true")
arguments = parser.parse_args()

scene = rv_harness._build_scene("workflow-rv3-probe")


def run_cli(args, expected_exit=0):
    result = _run_kc(
        scene, [*args, "--repo", str(scene.repository_path), "--json"], timeout_seconds=230
    )
    if result.returncode != expected_exit:
        raise AssertionError(
            (args, result.returncode, result.stdout[-3200:], result.stderr[-3200:])
        )
    return json.loads(result.stdout)


def start_cli(args):
    return subprocess.Popen(
        [scene.kc_command, *args, "--repo", str(scene.repository_path), "--json"],
        cwd=scene.repository_path,
        env=scene.environment,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        start_new_session=True,
    )


def stop_cli(process):
    if process.poll() is None:
        os.killpg(process.pid, signal.SIGKILL)
    return process.communicate(timeout=10)


processes = []
try:
    state = rv_harness._load_scene_state(scene)
    state["issue"]["body"] = "Exercise configurable workflow recovery without a PRD anchor."
    rv_harness._save_scene_state(scene, state)
    rv_harness._set_control(
        scene, pull_create_action="persist_and_drop", drop_pull_reads_after_create=True
    )
    workflow_id = "publish-rv"
    initial = run_cli(["workflow", "create", workflow_id, "--from", "delivery"])["definition"]
    initial["nodes"] = [
        node for node in initial["nodes"] if node["id"] in {"claim", "implement", "publish"}
    ]
    publish = next(node for node in initial["nodes"] if node["id"] == "publish")
    publish["inputs"].pop("verified_sha", None)
    publish["inputs"]["builder_agent"] = {"node": "implement", "output": "effective_agent"}
    initial["edges"] = [
        {"source": "claim", "on_result": "claimed", "target": "implement"},
        {"source": "implement", "on_result": "success", "target": "publish"},
    ]
    definition_path = scene.root / "workflow.json"
    definition_path.write_text(json.dumps(initial), encoding="utf-8")
    frozen = run_cli(
        [
            "workflow",
            "apply",
            "--file",
            str(definition_path),
            "--expected-revision",
            initial["revision"],
        ]
    )["definition"]
    publisher = start_cli(
        [
            "run",
            "--issue",
            str(rv_harness.ISSUE_NUMBER),
            "--workflow",
            workflow_id,
            "--agent",
            "codex",
        ]
    )
    processes.append(publisher)
    _wait_until(
        lambda: (
            bool(rv_harness._load_scene_state(scene)["pull_requests"])
            or publisher.poll() is not None
        ),
        description="committed remote PR or local completion",
        timeout_seconds=180,
    )
    recorded = rv_harness._load_scene_state(scene)["pull_requests"]
    assert recorded, publisher.communicate(timeout=4)
    first_output = stop_cli(publisher)
    assert publisher.returncode == -signal.SIGKILL, first_output
    store = SqliteWorkflowRunStore(scene.database_path)
    runs = store.list_active_runs("rv-issue-457")
    assert len(runs) == 1
    run = runs[0]
    assert run.revision == frozen["revision"]
    print(
        "BEFORE",
        run.state,
        [(execution.node_id, execution.state) for execution in store.list_executions(run.run_id)],
        flush=True,
    )
    frozen["nodes"][1]["name"] = "Revision update while the previous run is interrupted"
    definition_path.write_text(json.dumps(frozen), encoding="utf-8")
    newer = run_cli(
        [
            "workflow",
            "apply",
            "--file",
            str(definition_path),
            "--expected-revision",
            frozen["revision"],
        ]
    )["definition"]
    assert newer["revision"] != run.revision
    unavailable = run_cli(["workflow", "resume", "--run", run.run_id], expected_exit=1)
    assert unavailable["run"]["state"] == "needs_reconciliation", {
        "state": unavailable["run"]["state"],
        "last_attempt": unavailable["attempts"][-1],
    }
    assert len(rv_harness._load_scene_state(scene)["pull_requests"]) == 1
    publish_state = next(
        execution["state"]
        for execution in unavailable["executions"]
        if execution["node_id"] == "publish"
    )
    assert publish_state == "needs_reconciliation"
    print("UNAVAILABLE", unavailable["run"]["state"], publish_state, flush=True)
    rv_harness._set_control(scene, drop_pull_reads_after_create=False)
    for _ in range(2):
        processes.append(start_cli(["workflow", "resume", "--run", run.run_id]))
    statuses = []
    for recovery in processes[1:]:
        stdout, stderr = recovery.communicate(timeout=230)
        statuses.append(recovery.returncode)
        print("RESUME", recovery.returncode, stdout[-1400:], stderr[-600:], flush=True)
    final = store.get_run(run.run_id)
    if arguments.negative_control:
        rv_harness._set_control(scene, pull_create_action="accept")
        # 测试侧模拟跳过恢复账本的创建，验证同一条对象唯一性断言会失败。
        duplicate = subprocess.run(
            [
                "gh",
                "api",
                "-X",
                "POST",
                f"repos/{rv_harness.OWNER_REPOSITORY}/pulls",
                "-f",
                "title=Negative control duplicate",
                "-f",
                f"head={recorded[0]['head']['ref']}",
                "-f",
                f"base={recorded[0]['base']['ref']}",
                "-f",
                "body=Fixture-only duplicate without reconciliation",
            ],
            cwd=scene.repository_path,
            env=scene.environment,
            check=False,
            capture_output=True,
            text=True,
            timeout=30,
        )
        print(
            "DUPLICATE_RESPONSE",
            duplicate.returncode,
            duplicate.stdout[-400:],
            duplicate.stderr[-1000:],
            flush=True,
        )
        assert duplicate.returncode == 0, duplicate.stderr
    remote = rv_harness._load_scene_state(scene)["pull_requests"]
    create_events = [
        event
        for event in _read_forge_requests(scene)
        if event["path"] == "/graphql#createPullRequest"
    ]
    print(
        "FINAL",
        final.state,
        final.revision,
        "create_calls",
        len(create_events),
        "prs",
        len(remote),
        "statuses",
        statuses,
        flush=True,
    )
    assert statuses == [5, 0] or statuses == [0, 5]
    assert final.state.value == "succeeded"
    assert final.revision == run.revision and final.revision != newer["revision"]
    assert len(remote) == len(create_events) == 1, (
        f"RV-3 uniqueness oracle rejected {len(remote)} PRs and "
        f"{len(create_events)} journaled create requests."
    )
    assert remote[0]["number"] == recorded[0]["number"]
    assert len(scene.agent_log_path.read_text(encoding="utf-8").splitlines()) == 1
finally:
    for process in processes:
        if process.poll() is None:
            stop_cli(process)
    scene.close()
