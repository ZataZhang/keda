#!/usr/bin/env python3
"""RV-1 隔离真实 CLI、SQLite 与 OS worker 场景。"""

from __future__ import annotations

import atexit
import json
import os
import re
import sqlite3
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from rv_tree_fingerprint import implementation_fingerprint


ROOT = Path(__file__).resolve().parents[4]
EVIDENCE = Path(__file__).resolve().parents[1]
ISSUE_NUMBER = 510


def require(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)


def run_process(
    argv: list[str], *, cwd: Path, env: dict[str, str], timeout: int = 90
) -> subprocess.CompletedProcess[str]:
    result = subprocess.run(
        argv,
        cwd=cwd,
        env=env,
        text=True,
        encoding="utf-8",
        capture_output=True,
        timeout=timeout,
        check=False,
    )
    return result


def run_cli(
    uv: str, args: list[str], *, cwd: Path, env: dict[str, str], timeout: int = 90
) -> subprocess.CompletedProcess[str]:
    return run_process([uv, "run", "--project", str(ROOT), "kc", *args], cwd=cwd, env=env, timeout=timeout)


def git(args: list[str], *, cwd: Path, env: dict[str, str]) -> str:
    result = run_process(["git", *args], cwd=cwd, env=env)
    require(result.returncode == 0, f"git {' '.join(args)} failed: {result.stderr.strip()}")
    return result.stdout.strip()


def write_fixture_executables(bin_dir: Path, state_path: Path, block_path: Path, agent_log: Path) -> None:
    python_path = sys.executable
    gh_script = f'''#!{python_path}
import json, os, subprocess, sys
from urllib.parse import unquote
from pathlib import Path
state_path = Path({str(state_path)!r})
log_path = Path({str(state_path.with_suffix('.gh.jsonl'))!r})
argv = sys.argv[1:]
with log_path.open("a", encoding="utf-8") as log_file:
    log_file.write(json.dumps({{"argv": argv[:8], "cwd": os.getcwd()}}, ensure_ascii=False) + "\\n")
def read_state():
    return json.loads(state_path.read_text(encoding="utf-8"))
def save_state(value):
    state_path.write_text(json.dumps(value, ensure_ascii=False), encoding="utf-8")
def emit(value):
    print(json.dumps(value, ensure_ascii=False))
if argv[:2] == ["auth", "status"]:
    print("✓ Logged in to github.com as rv-fixture-user")
    raise SystemExit(0)
if argv[:2] == ["pr", "create"]:
    state = read_state()
    body_arg = argv[argv.index("--body-file") + 1] if "--body-file" in argv else None
    body = Path(body_arg).read_text(encoding="utf-8") if body_arg else ""
    branch = subprocess.run(["git", "branch", "--show-current"], capture_output=True, text=True, check=True).stdout.strip()
    sha = subprocess.run(["git", "rev-parse", "HEAD"], capture_output=True, text=True, check=True).stdout.strip()
    number = len(state["pull_requests"]) + 1
    pr = {{"number": number, "html_url": f"https://github.com/fixture/loop-memory/pull/{{number}}", "state": "open", "merged": False, "draft": True, "body": body, "title": "Fixture memory article", "head": {{"ref": branch, "sha": sha, "repo": {{"full_name": "fixture/loop-memory"}}}}, "base": {{"ref": "main", "sha": state["base_sha"]}}, "mergeable": True}}
    state["pull_requests"].append(pr)
    save_state(state)
    print(pr["html_url"])
    raise SystemExit(0)
if argv[:2] == ["issue", "view"]:
    emit(read_state()["issue"])
    raise SystemExit(0)
if argv[:2] == ["issue", "create"]:
    state = read_state()
    title = argv[argv.index("--title") + 1] if "--title" in argv else "fixture issue"
    body_file = argv[argv.index("--body-file") + 1] if "--body-file" in argv else None
    body = Path(body_file).read_text(encoding="utf-8") if body_file else ""
    labels = []
    for index, token in enumerate(argv[:-1]):
        if token == "--label": labels.append(argv[index + 1])
    number = state.get("next_issue_number", 510)
    issue = {{"number": number, "title": title, "body": body, "labels": [{{"name": label, "color": "cccccc"}} for label in labels], "state": "OPEN", "html_url": f"https://github.com/fixture/loop-memory/issues/{{number}}", "url": f"https://api.github.com/repos/fixture/loop-memory/issues/{{number}}"}}
    state["issue"] = issue
    state["next_issue_number"] = number + 1
    save_state(state)
    print(issue["html_url"])
    raise SystemExit(0)
if argv and argv[0] == "api":
    options = {{"method": "GET", "endpoint": None, "fields": {{}}}}
    index = 1
    while index < len(argv):
        token = argv[index]
        if token in ("-X", "--method") and index + 1 < len(argv):
            options["method"] = argv[index + 1].upper(); index += 2; continue
        if token in ("-H", "-f", "-F", "--field") and index + 1 < len(argv):
            if token != "-H":
                key, sep, value = argv[index + 1].partition("=")
                if sep:
                    if value.startswith("@") and Path(value[1:]).is_file():
                        value = Path(value[1:]).read_text(encoding="utf-8")
                    options["fields"][key] = value
            index += 2; continue
        if token in ("--paginate", "--slurp", "--silent", "--cache", "--jq", "--template"):
            index += 2 if token in ("--cache", "--jq", "--template") else 1; continue
        if token.startswith("-"):
            index += 1; continue
        if options["endpoint"] is None:
            options["endpoint"] = token
        index += 1
    method = options["method"]
    endpoint = options["endpoint"] or ""
    route = unquote(endpoint.split("?", 1)[0])
    state = read_state()
    issue = state["issue"]
    if route == "user" and method == "GET":
        emit({{"login": "rv-fixture-user", "id": 51001}}); raise SystemExit(0)
    if route.endswith("/rate_limit"):
        emit({{"resources": {{"core": {{"remaining": 5000, "reset": 0}}}}}}); raise SystemExit(0)
    if route.endswith("/issues/510") and method == "GET":
        emit(issue); raise SystemExit(0)
    if route.endswith("/issues") and method == "GET":
        if issue is None:
            emit([]); raise SystemExit(0)
        label_query = options["fields"].get("labels")
        if label_query and label_query not in {{entry["name"] for entry in issue.get("labels", [])}}:
            emit([]); raise SystemExit(0)
        emit([issue]); raise SystemExit(0)
    if route.endswith("/issues/510/labels") and method == "GET":
        emit(issue.get("labels", [])); raise SystemExit(0)
    if "/issues/510/labels/" in route and method == "DELETE":
        deleted_label = route.rsplit("/labels/", 1)[-1]
        issue["labels"] = [label for label in issue.get("labels", []) if label["name"] != deleted_label]
        state["issue"] = issue; save_state(state); raise SystemExit(0)
    if route.endswith("/issues/510/labels") and method in ("POST", "PUT", "PATCH"):
        labels = {{entry["name"] for entry in issue.get("labels", [])}}
        labels.update(value for key, value in options["fields"].items() if key == "labels[]")
        issue["labels"] = [{{"name": label, "color": "cccccc"}} for label in sorted(labels)]
        state["issue"] = issue; save_state(state); emit(issue["labels"]); raise SystemExit(0)
    if route.endswith("/issues/510/comments") and method == "GET":
        emit([state["comments"]]); raise SystemExit(0)
    if route.endswith("/issues/510/comments") and method == "POST":
        comment_id = len(state["comments"]) + 1
        state["comments"].append({{"id": comment_id, "body": options["fields"].get("body", ""), "user": {{"login": "rv-fixture-user"}}, "updated_at": "2026-12-05T08:00:00+00:00"}})
        save_state(state); emit({{"id": comment_id}}); raise SystemExit(0)
    if "/pulls" in route and method == "GET":
        emit(state["pull_requests"]); raise SystemExit(0)
    if "/pulls/" in route and method == "GET":
        number = int(route.rsplit("/", 1)[-1])
        found = next((item for item in state["pull_requests"] if item["number"] == number), None)
        if found is None: print("not found", file=sys.stderr); raise SystemExit(1)
        emit(found); raise SystemExit(0)
    if "/issues/510" in route and method in ("PATCH", "PUT"):
        if "labels" in options["fields"]:
            issue["labels"] = [{{"name": label, "color": "cccccc"}} for label in options["fields"]["labels"].split(",") if label]
        state["issue"] = issue; save_state(state); emit(issue); raise SystemExit(0)
    if route.endswith("/check-runs"):
        emit({{"check_runs": []}}); raise SystemExit(0)
    if route.endswith("/status"):
        emit({{"state": "success", "statuses": []}}); raise SystemExit(0)
    print("unsupported fixture route", method, endpoint, file=sys.stderr)
    raise SystemExit(2)
if argv[:2] == ["label", "create"]:
    raise SystemExit(0)
print("unsupported fixture command", argv[:3], file=sys.stderr)
raise SystemExit(2)
'''
    codex_script = f'''#!{python_path}
import json, os, re, subprocess, sys, time
from pathlib import Path
argv = sys.argv[1:]
cwd = Path(argv[argv.index("--cd") + 1]) if "--cd" in argv else Path.cwd()
is_learning = "read-only" in argv
log_path = Path({str(agent_log)!r})
with log_path.open("a", encoding="utf-8") as log_file:
    log_file.write(json.dumps({{"cwd": str(cwd), "profile": "learning" if is_learning else "run", "pid": os.getpid()}}) + "\\n")
if is_learning:
    (cwd / "memory-worker-write-probe.txt").write_text("temporary learning directory only", encoding="utf-8")
    if Path({str(block_path)!r}).exists():
        print(json.dumps({{"type": "item.completed", "item": {{"type": "agent_message", "text": "blocked fixture"}}}}), flush=True)
        time.sleep(180)
    match = re.search(r'"event_id"\\s*:\\s*"([^"]+)"', argv[-1] if argv else "")
    source_event_ids = [match.group(1)] if match else []
    result = {{"summary": "该 loop 的文章需确认发布后再标记完成。", "entries": [{{"text": "发布前核对 Draft PR 状态。", "source_event_ids": source_event_ids}}]}}
    print(json.dumps({{"type": "item.completed", "item": {{"type": "agent_message", "text": json.dumps(result, ensure_ascii=False)}}}}))
    print(json.dumps({{"type": "turn.completed"}}))
    raise SystemExit(0)
article_path = cwd / "article.md"
article_path.write_text("# Isolated article\\n\\nPublished through a controlled local PR fixture.\\n", encoding="utf-8")
subprocess.run(["git", "add", "article.md"], cwd=cwd, check=True)
subprocess.run(["git", "commit", "-m", "docs: add isolated article"], cwd=cwd, check=True, capture_output=True, text=True)
print(json.dumps({{"type": "item.completed", "item": {{"type": "agent_message", "text": "isolated article committed without memory note"}}}}))
print(json.dumps({{"type": "turn.completed"}}))
'''
    for name, content in (("gh", gh_script), ("codex", codex_script)):
        executable = bin_dir / name
        executable.write_text(content, encoding="utf-8")
        executable.chmod(0o755)


def main() -> int:
    uv = shutil.which("uv")
    require(uv is not None, "uv is required to run the real KC CLI")
    run_tree = subprocess.run(["git", "rev-parse", "HEAD"], cwd=ROOT, capture_output=True, text=True, check=True).stdout.strip()
    working_hash = implementation_fingerprint(ROOT)

    with tempfile.TemporaryDirectory(prefix="kc-rv1-") as temp_text:
        temp_root = Path(temp_text)
        baseline = temp_root / "baseline"
        baseline.mkdir()
        archive = subprocess.run(["git", "archive", "ace6fb91"], cwd=ROOT, capture_output=True, check=True)
        (temp_root / "baseline.tar").write_bytes(archive.stdout)
        subprocess.run(["tar", "-xf", str(temp_root / "baseline.tar"), "-C", str(baseline)], check=True)
        isolated_home = temp_root / "home"
        isolated_home.mkdir()
        state_path = temp_root / "github-fixture.json"
        block_path = temp_root / "block-learning"
        agent_log = temp_root / "agent.jsonl"
        fake_bin = temp_root / "bin"
        fake_bin.mkdir()
        remote = temp_root / "remote.git"
        repo_path = temp_root / "repo"
        config_path = isolated_home / "config.toml"
        cache_path = Path("/private/tmp/kc-issue-510-uv-cache")
        env = {
            "PATH": f"{fake_bin}:{os.environ.get('PATH', '')}",
            "HOME": str(isolated_home),
            "TMPDIR": str(temp_root),
            "LANG": "C.UTF-8",
            "LOG_DIR": str(isolated_home / "logs"),
            "LOG_FILE": str(isolated_home / "logs/app.log"),
            "KEDACODE_CONFIG": str(config_path),
            "KEDACODE_PRD_SKILL_PATH": str(Path.home() / ".kedacode/skills/prd/SKILL.md"),
            "KEDACODE_NO_UPDATE_CHECK": "1",
            "UV_CACHE_DIR": str(cache_path),
            "PYTHONNOUSERSITE": "1",
        }

        # Negative control: published baseline lacks the production CLI surface.
        baseline_env = dict(env)
        baseline_env.pop("KEDACODE_CONFIG", None)
        baseline_command = (
            "import sys; "
            f"sys.path.insert(0, {str(baseline / 'src')!r}); "
            "from backend.api.cli import main; "
            "raise SystemExit(main(['memory', 'worker', 'status', '--json']))"
        )
        baseline_result = run_process(
            [uv, "run", "--project", str(ROOT), "python", "-c", baseline_command],
            cwd=baseline,
            env=baseline_env,
            timeout=30,
        )
        require(baseline_result.returncode != 0, "baseline negative control unexpectedly passed")
        baseline_red = (baseline_result.stderr + baseline_result.stdout).strip()[-1800:]

        write_fixture_executables(fake_bin, state_path, block_path, agent_log)
        git(["init", "--bare", "--initial-branch=main", str(remote)], cwd=temp_root, env=env)
        git(["clone", str(remote), str(repo_path)], cwd=temp_root, env=env)
        git(["config", "user.name", "KC fixture"], cwd=repo_path, env=env)
        git(["config", "user.email", "kc-fixture@example.invalid"], cwd=repo_path, env=env)
        (repo_path / "README.md").write_text("isolated fixture repo\n", encoding="utf-8")
        (repo_path / ".gitignore").write_text("logs/\n", encoding="utf-8")
        (repo_path / ".kedacode.toml").write_text(
            '[agent_runner]\n'
            '[agent_runner.repository]\n'
            'id = "rv1-fixture"\n'
            'github_repo = "fixture/loop-memory"\n'
            '[agent_runner.git]\n'
            'remote = "origin"\n'
            'base_branch = "main"\n'
            '[agent_runner.worktree]\n'
            'provision_database = false\n'
            '[agent_runner.runner]\n'
            'verification_commands = []\n',
            encoding="utf-8",
        )
        git(["add", "README.md", ".gitignore", ".kedacode.toml"], cwd=repo_path, env=env)
        git(["commit", "-m", "chore: initialize isolated fixture"], cwd=repo_path, env=env)
        git(["push", "-u", "origin", "main"], cwd=repo_path, env=env)
        base_sha = git(["rev-parse", "HEAD"], cwd=repo_path, env=env)

        state_path.write_text(
            json.dumps(
                {
                    "issue": None,
                    "next_issue_number": ISSUE_NUMBER,
                    "pull_requests": [],
                    "comments": [],
                    "base_sha": base_sha,
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        config_path.write_text(
            "[agent_runner]\n"
            'default_agent = "codex"\n'
            "[agent_runner.console]\n"
            f'history_db_path = "{isolated_home / ".kedacode/console.db"}"\n'
            f'process_registry_path = "{isolated_home / ".kedacode/processes.json"}"\n'
            f'process_log_dir = "{isolated_home / ".kedacode/logs/processes"}"\n'
            f"runner_command = {json.dumps([uv, 'run', '--project', str(ROOT), 'python', '-m', 'backend.api.cli'])}\n"
            "[agent_runner.memory]\n"
            'learning_agent = "codex"\n'
            "[agent_runner.agents.codex]\n"
            f'bin = "{fake_bin / "codex"}"\n'
            f"[agent_runner.repositories.rv1-fixture]\npath = \"{repo_path}\"\nenabled = true\ngithub_repo = \"fixture/loop-memory\"\n",
            encoding="utf-8",
        )
        write_fixture_executables(fake_bin, state_path, block_path, agent_log)

        recipe = temp_root / "fixture-loop.md"
        recipe.write_text(
            "---\n"
            "id: rv1-fixture-loop\n"
            "repo_id: rv1-fixture\n"
            "schedule: 1d\n"
            "title: Isolated loop fixture\n"
            "body: Create an isolated article for controlled publication.\n"
            "---\n\nCreate an isolated article and leave publication authorization unchanged.\n",
            encoding="utf-8",
        )
        create_result = run_cli(uv, ["loop", "create", "rv1-fixture-loop", "--recipe", str(recipe), "--repo", str(repo_path)], cwd=repo_path, env=env)
        require(create_result.returncode == 0, f"real kc loop create failed: {create_result.stderr}")
        fire_result = run_cli(uv, ["loop", "run", "rv1-fixture-loop", "--now", "--repo", str(repo_path)], cwd=repo_path, env=env)
        require(fire_result.returncode == 0, f"real kc loop run failed: {fire_result.stderr}")
        issue_match = re.search(r"https://github\.com/fixture/loop-memory/issues/(\d+)", fire_result.stdout)
        require(issue_match is not None, f"loop fire did not expose the created Issue URL: {fire_result.stdout}")
        issue_number = issue_match.group(1)
        issue_url = issue_match.group(0)

        run_result = run_cli(
            uv,
            ["run", "--repo", str(repo_path), "--issue", issue_number, "--direct-pr", "--agent", "codex", "--yes"],
            cwd=repo_path,
            env=env,
            timeout=150,
        )
        if run_result.returncode != 0:
            recovery_path = repo_path / ".agent-runner" / "recovery" / f"issue-{issue_number}.md"
            recovery_text = recovery_path.read_text(encoding="utf-8") if recovery_path.is_file() else "missing"
            raise AssertionError(
                f"real kc run failed ({run_result.returncode}): {run_result.stderr[-1800:]}\n"
                f"{run_result.stdout[-1800:]}\nrecovery={recovery_text[-2500:]}"
            )
        worktree_listing = git(["worktree", "list", "--porcelain"], cwd=repo_path, env=env)
        worktree_paths = [
            Path(line.removeprefix("worktree "))
            for line in worktree_listing.splitlines()
            if line.startswith("worktree ")
        ]
        worktree_path = next(
            (path for path in worktree_paths if path.resolve() != repo_path.resolve()),
            None,
        )
        require(worktree_path is not None, "kc run did not provision a distinct delivery worktree")
        memory_show = run_cli(uv, ["memory", "show", "--repo", str(repo_path), "--loop", "rv1-fixture-loop", "--json"], cwd=repo_path, env=env)
        require(memory_show.returncode == 0, f"kc memory show failed: {memory_show.stderr}")
        memory_before = json.loads(memory_show.stdout)
        require(
            memory_before["last_outcome"] == "completed" and memory_before["latest_event_cursor"] > 0,
            f"Runner terminal fact missing or inaccurate: {memory_before}",
        )
        memory_db_path = isolated_home / ".kedacode/console.db"
        with sqlite3.connect(memory_db_path) as memory_connection:
            event_rows = memory_connection.execute(
                "SELECT event_kind, payload_json FROM loop_memory_events ORDER BY event_cursor"
            ).fetchall()
        terminal_events = [
            json.loads(payload)
            for event_kind, payload in event_rows
            if event_kind == "run_outcome"
        ]
        require(
            any(event["details"].get("publication_status") == "published" for event in terminal_events),
            f"published PR fact missing from SQLite source event: {terminal_events}",
        )
        require(
            not any(event_kind == "agent-note" for event_kind, _ in event_rows),
            "controlled executor unexpectedly wrote a memory note",
        )
        require("KC_RUN_ID" not in (worktree_path / "article.md").read_text(encoding="utf-8"), "unexpected run context in business file")
        require(not list(repo_path.glob("memory-worker-write-probe.txt")), "worker wrote into production repository")

        block_path.write_text("block one generation until worker stop", encoding="utf-8")
        start_result = run_cli(uv, ["memory", "worker", "start", "--json"], cwd=repo_path, env=env, timeout=30)
        require(start_result.returncode == 0, f"kc memory worker start failed: {start_result.stderr}")
        start_payload = json.loads(start_result.stdout)
        require(start_payload.get("started") is True, f"worker did not start: {start_payload}")

        def cleanup_worker() -> None:
            """失败时也停止本次测试启动的全局 worker。"""
            run_cli(
                uv,
                ["memory", "worker", "stop", "--json"],
                cwd=repo_path,
                env=env,
                timeout=35,
            )

        atexit.register(cleanup_worker)
        worker_status_result = run_cli(uv, ["memory", "worker", "status", "--json"], cwd=repo_path, env=env)
        require(worker_status_result.returncode == 0, f"worker status failed: {worker_status_result.stderr}")
        worker_payload = json.loads(worker_status_result.stdout)
        if worker_payload["status"] != "running":
            worker_log = Path(worker_payload["worker"]["log_path"])
            worker_log_text = worker_log.read_text(encoding="utf-8") if worker_log.is_file() else "missing"
            raise AssertionError(f"worker is not running: {worker_payload}; worker_log={worker_log_text[-3000:]}")
        worker_pid = int(worker_payload["worker"]["pid"])

        wait_deadline = time.monotonic() + 20
        while time.monotonic() < wait_deadline:
            if agent_log.exists():
                rows = [json.loads(line) for line in agent_log.read_text(encoding="utf-8").splitlines() if line]
                learning_rows = [row for row in rows if row["profile"] == "learning"]
                if learning_rows:
                    break
            time.sleep(0.2)
        else:
            worker_log_text = Path(worker_payload["worker"]["log_path"]).read_text(encoding="utf-8")
            with sqlite3.connect(memory_db_path) as memory_connection:
                job_rows = memory_connection.execute(
                    "SELECT status, attempts, next_attempt_at, last_error, repo_id FROM loop_memory_jobs"
                ).fetchall()
            memory_status = run_cli(
                uv,
                ["memory", "show", "--repo", str(repo_path), "--loop", "rv1-fixture-loop", "--json"],
                cwd=repo_path,
                env=env,
            )
            raise AssertionError(
                "worker did not start the controlled read-only agent: "
                + json.dumps(
                    {
                        "worker_log": worker_log_text[-3000:],
                        "jobs": job_rows,
                        "memory": memory_status.stdout,
                        "agent_log": agent_log.read_text(encoding="utf-8") if agent_log.is_file() else "missing",
                    },
                    ensure_ascii=False,
                )
            )
        learning_row = learning_rows[-1]
        require(Path(learning_row["cwd"]).name.startswith("kc-loop-memory-"), f"learning cwd is not an isolated TemporaryDirectory: {learning_row}")
        require((Path(learning_row["cwd"]) / "memory-worker-write-probe.txt").is_file(), "controlled agent did not attempt a write")
        worker_stop = run_cli(uv, ["memory", "worker", "stop", "--json"], cwd=repo_path, env=env, timeout=45)
        require(worker_stop.returncode == 0, f"worker stop failed: {worker_stop.stderr}")
        stop_payload = json.loads(worker_stop.stdout)
        require(stop_payload.get("stopped") is True, f"worker was not stopped: {stop_payload}")
        status_after_stop = json.loads(run_cli(uv, ["memory", "worker", "status", "--json"], cwd=repo_path, env=env).stdout)
        require(status_after_stop["status"] != "running", f"worker still running after stop: {status_after_stop}")
        child_deadline = time.monotonic() + 5
        child_alive = True
        while time.monotonic() < child_deadline:
            child_alive = subprocess.run(
                ["kill", "-0", str(learning_row["pid"])], capture_output=True, check=False
            ).returncode == 0
            if not child_alive:
                break
            try:
                import psutil

                if psutil.Process(int(learning_row["pid"])).status() == psutil.STATUS_ZOMBIE:
                    child_alive = False
                    break
            except Exception:  # noqa: BLE001 - 子进程消失时 kill -0 的轮询作最终判定。
                pass
            time.sleep(0.1)
        if child_alive:
            subprocess.run(["kill", "-TERM", str(learning_row["pid"])], check=False)
            raise AssertionError("worker stop left its own model child alive")

        block_path.unlink()
        with sqlite3.connect(memory_db_path) as memory_connection:
            expired_lease = memory_connection.execute(
                "UPDATE loop_memory_jobs SET lease_until='2000-01-01T00:00:00+00:00' "
                "WHERE status='running' AND lease_until IS NOT NULL"
            )
            require(expired_lease.rowcount == 1, "stopped worker did not leave one persisted lease to reclaim")
        restart_result = run_cli(uv, ["memory", "worker", "start", "--json"], cwd=repo_path, env=env, timeout=30)
        require(restart_result.returncode == 0, f"worker restart failed: {restart_result.stderr}")
        restart_payload = json.loads(restart_result.stdout)
        require(restart_payload.get("started") is True, f"worker did not restart: {restart_payload}")
        new_worker_pid = int(json.loads(run_cli(uv, ["memory", "worker", "status", "--json"], cwd=repo_path, env=env).stdout)["worker"]["pid"])
        require(new_worker_pid != worker_pid, "restart reused the old worker PID")
        done_deadline = time.monotonic() + 35
        while time.monotonic() < done_deadline:
            current_result = run_cli(uv, ["memory", "show", "--repo", str(repo_path), "--loop", "rv1-fixture-loop", "--json"], cwd=repo_path, env=env)
            require(current_result.returncode == 0, f"post-restart memory read failed: {current_result.stderr}")
            current = json.loads(current_result.stdout)
            if (
                current.get("revision", 0) > memory_before.get("revision", 0)
                and current.get("pending_count") == 0
                and current.get("learning_status") == "current"
            ):
                break
            time.sleep(1)
        else:
            raise AssertionError(f"memory job did not complete after worker restart: {current}")
        with sqlite3.connect(memory_db_path) as memory_connection:
            completed_jobs = memory_connection.execute(
                "SELECT status, attempts FROM loop_memory_jobs ORDER BY created_at"
            ).fetchall()
        require(
            len(completed_jobs) == 1 and completed_jobs[0][0] == "done",
            f"worker restart duplicated or failed to finish the job: {completed_jobs}",
        )
        stop_final = run_cli(uv, ["memory", "worker", "stop", "--json"], cwd=repo_path, env=env, timeout=35)
        require(stop_final.returncode == 0, f"final worker stop failed: {stop_final.stderr}")
        atexit.unregister(cleanup_worker)
        require(not list(repo_path.glob("**/memory-worker-write-probe.txt")), "learning probe leaked into business worktree")
        article_sha = git(["-C", str(worktree_path), "rev-parse", "HEAD"], cwd=repo_path, env=env)
        status = git(["status", "--porcelain"], cwd=repo_path, env=env)
        worktree_status = git(["-C", str(worktree_path), "status", "--porcelain"], cwd=repo_path, env=env)
        worktrees = git(["worktree", "list", "--porcelain"], cwd=repo_path, env=env)
        source_log_files = sorted(
            str(path.relative_to(repo_path))
            for path in (repo_path / "logs").rglob("*")
            if path.is_file()
        )
        require(not status, f"source business repository is dirty after run: {status}")
        require(
            all(path.startswith("logs/agent-runner/issues/") for path in source_log_files),
            f"unexpected non-runner files were written to source repository logs: {source_log_files}",
        )
        require(not worktree_status, f"delivery worktree is dirty: {worktree_status}")
        gh_log = state_path.with_suffix(".gh.jsonl").read_text(encoding="utf-8")
        agent_rows = [json.loads(line) for line in agent_log.read_text(encoding="utf-8").splitlines() if line]
        require(not any(row["profile"] != "learning" for row in agent_rows if "KC_RUN_ID" in row), "unexpected agent record")

        report = {
            "result": "PASS",
            "controlled_boundary": "real local git/worktree, uv-run kc CLI, current process supervisor, SQLite, independent OS worker; GitHub and Codex are boundary fixtures",
            "source": {"commit": run_tree, "working_diff_sha256": working_hash},
            "baseline_negative_control": {"exit_code": baseline_result.returncode, "expected_fail": baseline_red},
            "issue_url": issue_url,
            "issue_number": issue_number,
            "loop_create": create_result.stdout.strip(),
            "loop_fire": fire_result.stdout.strip(),
            "kc_run_exit": run_result.returncode,
            "memory_before": {"revision": memory_before.get("revision"), "last_outcome": memory_before.get("last_outcome"), "learning_status": memory_before.get("learning_status"), "event_cursor": memory_before.get("covered_event_cursor")},
            "worker_pid": worker_pid,
            "worker_restart_pid": new_worker_pid,
            "worker_isolated_cwd": learning_row["cwd"],
            "agent_profiles": [row["profile"] for row in agent_rows],
            "revision_after_restart": current.get("revision"),
            "learning_status_after_restart": current.get("learning_status"),
            "completed_jobs": completed_jobs,
            "published_article_sha": article_sha,
            "git_status_porcelain": status,
            "runner_log_files": source_log_files,
            "delivery_worktree_status_porcelain": worktree_status,
            "source_worktree_list": worktrees,
            "github_fixture_calls": len(gh_log.splitlines()),
            "worker_stop_status": stop_payload.get("status"),
            "final_worker_stop_exit": stop_final.returncode,
            "note": "Runner 自动产生 published 事实；Codex fixture 未调用 kc memory note。写入探针只进入 worker 的空 TemporaryDirectory。",
        }
        evidence_file = EVIDENCE / "rv-1-background.txt"
        evidence_file.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
