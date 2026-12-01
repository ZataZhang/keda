"""使用真实 kc、SQLite 和隔离 TLS forge 验证 rv-2 的后台续跑。"""

from __future__ import annotations

import argparse
import json
import re
import sqlite3
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch
from urllib.parse import urlparse

from backend.infrastructure.persistence.console_store_workflows import SqliteWorkflowRunStore

sys.path.insert(
    0,
    str(next(Path("tasks/evidence").glob("*agent-interruption-recovery/scripts"))),
)

import rv_harness
from run_recovery_rv import _run_kc, _start_fresh_daemon, _stop_fresh_daemon, _wait_until


class MonitorForge(rv_harness._RecoveryForgeHandler):
    """为测试 PR 提供从运行中变为完成的 GitHub 检查。"""

    def _handle(self) -> None:
        request_path = urlparse(self.path).path
        if self.command != "GET" or not re.search(
            r"/commits/[0-9a-f]{40}/check-runs$", request_path
        ):
            super()._handle()
            return
        check_state = rv_harness._load_control(self.scene).get(
            "workflow_monitor_state", "in_progress"
        )
        self._send_json(
            200,
            {
                "total_count": 1,
                "check_runs": [
                    {
                        "id": 1,
                        "name": "fixture-ci",
                        "status": check_state,
                        "conclusion": "success" if check_state == "completed" else None,
                    }
                ],
            },
        )


def _kc(scene: rv_harness.RecoveryScene, arguments: list[str], *, exit_code: int = 0) -> dict:
    completed = _run_kc(scene, [*arguments, "--repo", str(scene.repository_path), "--json"])
    assert completed.returncode == exit_code, (arguments, completed.stdout, completed.stderr)
    return json.loads(completed.stdout)


def _create_monitor_workflow(scene: rv_harness.RecoveryScene, pr_number: int) -> str:
    workflow_id = "monitor-rv"
    definition = _kc(scene, ["workflow", "create", workflow_id, "--from", "delivery"])["definition"]
    definition["nodes"] = [
        definition["nodes"][0],
        {
            "id": "monitor",
            "name": "检查 PR",
            "kind": "wait",
            "capability": "runner.monitor_ci",
            "inputs": {"issue_number": {"source": "trigger"}, "external_id": pr_number},
            "budget_seconds": 180,
        },
    ]
    definition["nodes"].append({**definition["nodes"][1], "id": "confirm", "name": "复核同一 PR"})
    definition["edges"] = [
        {"source": "claim", "on_result": "claimed", "target": "monitor"},
        {"source": "monitor", "on_result": "completed", "target": "confirm"},
    ]
    definition_path = scene.root / "workflow.json"
    definition_path.write_text(json.dumps(definition), encoding="utf-8")
    _kc(
        scene,
        [
            "workflow",
            "apply",
            "--file",
            str(definition_path),
            "--expected-revision",
            definition["revision"],
        ],
    )
    return workflow_id


def _monitor_execution(run_payload: dict) -> dict:
    return next(
        execution for execution in run_payload["executions"] if execution["node_id"] == "monitor"
    )


def _verify_monitor_restart(scene: rv_harness.RecoveryScene, *, negative_control: bool) -> None:
    pull_request = rv_harness._pull_payload(
        scene,
        title="Workflow monitor fixture",
        body="Monitor only",
        head_branch="main",
        base_branch="main",
    )
    pr_number = pull_request["number"]
    workflow_id = _create_monitor_workflow(scene, pr_number)
    launch_arguments = [
        "run",
        "--issue",
        str(rv_harness.ISSUE_NUMBER),
        "--workflow",
        workflow_id,
        "--agent",
        "codex",
    ]
    if negative_control:
        store = SqliteWorkflowRunStore(scene.database_path)
        with sqlite3.connect(scene.database_path) as connection:
            connection.execute("""
                CREATE TRIGGER refuse_waiting_checkpoint BEFORE UPDATE ON workflow_node_executions
                WHEN NEW.state = 'waiting' BEGIN
                    SELECT RAISE(ABORT, 'fixture rejected durable waiting checkpoint');
                END
            """)
        rejected = _run_kc(
            scene, [*launch_arguments, "--repo", str(scene.repository_path), "--json"]
        )
        assert rejected.returncode == 1, (rejected.returncode, rejected.stdout, rejected.stderr)
        assert "fixture rejected durable waiting checkpoint" in rejected.stderr + rejected.stdout
        runs = store.list_active_runs("rv-issue-457")
        assert len(runs) == 1
        executions = store.list_executions(runs[0].run_id)
        assert all(
            execution.state.value != "waiting" and execution.node_id != "confirm"
            for execution in executions
        )
        print("PASS: checkpoint rejection returned nonzero and withheld waiting and successor.")
        return
    initial = _kc(scene, launch_arguments, exit_code=5)
    run_id = initial["run"]["run_id"]
    waiting = _monitor_execution(initial)
    print("INITIAL", json.dumps(waiting, ensure_ascii=False), flush=True)
    assert initial["run"]["state"] == "waiting"
    assert waiting["checkpoint"]["external_target_id"] == pr_number

    recheck = _kc(scene, ["workflow", "resume", "--run", run_id], exit_code=5)
    rechecked = _monitor_execution(recheck)
    print("RECHECKED", json.dumps(rechecked, ensure_ascii=False), flush=True)
    assert rechecked["execution_id"] == waiting["execution_id"]
    assert rechecked["deadline"] == waiting["deadline"]
    assert (
        rechecked["checkpoint"]["observation_cursor"] == waiting["checkpoint"]["observation_cursor"]
    )

    artifact_dir = Path("/browser-fixture")
    server = subprocess.Popen(
        [sys.executable, "-m", "backend.main"],
        cwd=scene.repository_path,
        env={**scene.environment, "HOST": "0.0.0.0", "PORT": "8000"},
    )
    (artifact_dir / "phase.json").write_text(json.dumps({"run_id": run_id, "state": "waiting"}))
    _wait_until(
        lambda: (artifact_dir / "waiting-captured").exists(),
        description="waiting browser capture",
        timeout_seconds=180,
    )
    rv_harness._set_control(scene, workflow_monitor_state="completed")
    due_at = datetime.fromisoformat(rechecked["resume_after"])
    time.sleep(max(0.0, (due_at - datetime.now(timezone.utc)).total_seconds()))
    store = SqliteWorkflowRunStore(scene.database_path)
    daemon = _start_fresh_daemon(scene)
    try:
        _wait_until(
            lambda: store.get_run(run_id).state.value == "succeeded",
            description="the fresh daemon to finish the existing workflow",
            timeout_seconds=60,
        )
    finally:
        _stop_fresh_daemon(daemon)
    final = next(
        execution for execution in store.list_executions(run_id) if execution.node_id == "monitor"
    )
    print("COMPLETED", final.model_dump_json(), flush=True)
    assert final.execution_id == waiting["execution_id"]
    assert final.outputs["external_id"] == pr_number
    assert final.outputs["head_sha"] == waiting["checkpoint"]["target_commit"]
    assert final.deadline == waiting["deadline"]
    successor = next(
        execution for execution in store.list_executions(run_id) if execution.node_id == "confirm"
    )
    assert successor.state.value == "succeeded" and successor.outputs["external_id"] == pr_number
    print("SUCCESSOR", successor.model_dump_json(), flush=True)
    assert not scene.agent_log_path.exists()
    (artifact_dir / "phase.json").write_text(json.dumps({"run_id": run_id, "state": "succeeded"}))
    try:
        _wait_until(
            lambda: (artifact_dir / "completed-captured").exists(),
            description="completed browser capture",
            timeout_seconds=180,
        )
    finally:
        server.terminate()
        server.wait(timeout=10)


def main() -> None:
    """从仓库根运行隔离后台验证，失败时退出非零。"""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--negative-control", action="store_true")
    arguments = parser.parse_args()
    with patch.object(rv_harness, "_RecoveryForgeHandler", MonitorForge):
        scene = rv_harness._build_scene("workflow-monitor-restart")
        try:
            _verify_monitor_restart(scene, negative_control=arguments.negative_control)
        finally:
            scene.close()
    if not arguments.negative_control:
        print("PASS: fresh kc processes and daemon resumed the original monitor.")


if __name__ == "__main__":
    main()
