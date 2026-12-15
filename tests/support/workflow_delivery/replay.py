"""用本地 HTTPS forge、真实 Git 和两个独立 kc 进程重放内置交付。"""

import json
import os
import sqlite3
import subprocess
import sys
from pathlib import Path
from urllib.parse import unquote

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
EVIDENCE = (
    ROOT
    / "tasks/evidence/P0-REFACTOR-20261215-171434-unify-workflow-execution-and-retire-legacy-orchestration"
)
sys.path.insert(
    0, str(next((ROOT / "tasks/evidence").glob("*agent-interruption-recovery/scripts")))
)
import rv_harness as rv  # noqa: E402 - 复用仓库已有的隔离测试夹具。


class Forge(rv._RecoveryForgeHandler):
    """复用现有 forge 并适配当前的标签增删协议。"""

    def _handle_label_update(self, payload):
        if self.command == "POST":
            labels = {label["name"] for label in rv._issue_payload(self.scene)["labels"]}
            payload = {"labels": sorted(labels.union(payload["labels"]))}
        super()._handle_label_update(payload)

    def do_DELETE(self):
        """只允许删除夹具工单上的标签。"""
        prefix = f"/repos/{rv.OWNER_REPOSITORY}/issues/{rv.ISSUE_NUMBER}/labels/"
        if not self.path.startswith(prefix):
            self.send_error(404)
            return
        removed = unquote(self.path[len(prefix) :])
        labels = rv._issue_payload(self.scene)["labels"]
        self._handle_label_update(
            {"labels": [label["name"] for label in labels if label["name"] != removed]}
        )


def check_console(scene, run_id):
    """启动仅监听本机的隔离 Console，使用浏览器检查运行来源和冻结节点。"""
    import socket
    import time
    from urllib.request import urlopen

    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
    url = f"http://127.0.0.1:{port}"
    process = subprocess.Popen(
        [scene.kc_command, "console", "--port", str(port), "--no-browser"],
        env=scene.environment,
        cwd=scene.repository_path,
        stdout=subprocess.DEVNULL,
    )
    try:
        for _ in range(120):
            if process.poll() is not None:
                raise RuntimeError("隔离 Console 提前退出")
            try:
                with urlopen(url + "/api/v1/agent-runner/console/version", timeout=1) as response:
                    if response.status == 200:
                        break
            except OSError:
                time.sleep(0.25)
        else:
            raise RuntimeError("隔离 Console 未启动")
        subprocess.run(
            ["node", str(HERE / "console.cjs"), url, run_id, str(EVIDENCE)], check=True, timeout=80
        )
    finally:
        process.terminate()
        process.wait(timeout=15)


def check_recovery(scene, kc, args):
    """在验证后断开 PR 查询，再由新 daemon 接续同一提交。"""
    from datetime import datetime, timezone
    from run_recovery_rv import _start_fresh_daemon, _stop_fresh_daemon, _wait_until

    rv._set_control(scene, drop_pull_read_after_agent=True)
    first = kc(*args)
    print(first.stdout[-650:], first.stderr[-200:], flush=True)
    assert "recovery state=waiting" in first.stdout
    assert not rv._load_scene_state(scene)["pull_requests"]
    assert len(scene.agent_log_path.read_text(encoding="utf-8").splitlines()) == 1
    with sqlite3.connect(scene.database_path) as db:
        # 仅加速已实际落库的退避时间，不更改工作流或工单状态。
        assert (
            db.execute(
                "update runner_recovery_runs set resume_at=? where issue_number=? and recovery_state='waiting'",
                (datetime.now(timezone.utc).isoformat(), rv.ISSUE_NUMBER),
            ).rowcount
            == 1
        )
    rv._set_control(scene, drop_pull_read_after_agent=False)
    daemon = _start_fresh_daemon(scene)
    try:

        def published():
            with sqlite3.connect(scene.database_path) as db:
                return db.execute(
                    "select 1 from workflow_runs where workflow_id='recovery' and state='succeeded'"
                ).fetchone()

        _wait_until(published, description="daemon 接续发布", timeout_seconds=40)
    finally:
        _stop_fresh_daemon(daemon)
    assert len(rv._load_scene_state(scene)["pull_requests"]) == 1
    assert len(scene.agent_log_path.read_text(encoding="utf-8").splitlines()) == 1
    print("PASS daemon recovered the existing commit")


def replay():
    """验证预览、无效定义、实际交付、并发排他与跨进程读回。"""
    rv._RecoveryForgeHandler = Forge
    scene = rv._build_scene("builtin-workflow")
    try:
        gh = Path(scene.environment["PATH"].split(os.pathsep)[0]) / "gh"
        assert gh.is_relative_to(scene.root)
        gh.write_text(
            "#!" + sys.executable + "\n" + (HERE / "fixture_gh.py").read_text(encoding="utf-8"),
            encoding="utf-8",
        )
        config = Path(scene.environment["KEDACODE_CONFIG"])
        with config.open("a", encoding="utf-8") as handle:
            handle.write(
                f"\n[agent_runner.repositories.rv-issue-457]\npath = {json.dumps(str(scene.repository_path))}\nenabled = true\n"
            )

        def kc(*args):
            return subprocess.run(
                [scene.kc_command, *args, "--repo", str(scene.repository_path)],
                cwd=scene.repository_path,
                env=scene.environment,
                capture_output=True,
                text=True,
                timeout=100,
            )

        args = ["run", "--issue", str(rv.ISSUE_NUMBER), "--agent", "codex"]
        preview = kc(*args, "--dry-run")
        assert (
            preview.returncode == 0 and "workflow=delivery source=builtin_default" in preview.stdout
        ), preview
        rejected = kc(*args, "--workflow", "not-installed")
        assert (
            rejected.returncode != 0 and "not-installed" in rejected.stdout + rejected.stderr
        ), rejected
        assert not rv._load_scene_state(scene)["issue_comments"]
        assert not scene.agent_log_path.exists()
        with sqlite3.connect(scene.database_path) as db:
            if db.execute("select 1 from sqlite_master where name='workflow_runs'").fetchone():
                assert not db.execute("select 1 from workflow_runs").fetchone()
        if "--recovery" in sys.argv:
            return check_recovery(scene, kc, args)
        from concurrent.futures import ThreadPoolExecutor

        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(lambda _: kc(*args), range(2)))
        assert any(p.returncode == 0 for p in results), results
        with sqlite3.connect(scene.database_path) as db:
            runs = db.execute("select workflow_id, run_id, state from workflow_runs").fetchall()
        print("CLI", [p.returncode for p in results], "runs", runs, flush=True)
        assert len(runs) == 3 and {row[0] for row in runs} == {
            "delivery",
            "commit-stages",
            "publication",
        }, results
        assert all(row[2] == "succeeded" for row in runs), results
        run_id = next(row[1] for row in runs if row[0] == "delivery")
        fresh = kc("workflow", "run-show", run_id, "--json")
        assert fresh.returncode == 0, fresh
        persisted = json.loads(fresh.stdout)
        assert persisted["run"]["selection_source"] == "builtin_default"
        assert [step["node_id"] for step in persisted["executions"]] == [
            "claim",
            "prepare",
            "reuse",
            "implement",
            "publish",
        ]
        assert len(scene.agent_log_path.read_text(encoding="utf-8").splitlines()) == 1
        state = rv._load_scene_state(scene)
        assert len(state["pull_requests"]) == 1
        head = state["pull_requests"][0]["head"]
        assert (
            rv._git(scene.bare_remote_path, "rev-parse", "refs/heads/" + head["ref"]) == head["sha"]
        )
        assert not (scene.repository_path / ".kedacode/workflows/delivery.json").exists()
        if "--browser" in sys.argv:
            check_console(scene, run_id)
        print("PASS", head["sha"], [label["name"] for label in state["issue"]["labels"]])
    finally:
        scene.close()


if __name__ == "__main__":
    replay()
