#!/usr/bin/env python3
"""rv-2：真实 CLI、Git worktree、SQLite 与 Dashboard 交接场景。"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlsplit

from rv_tree_fingerprint import implementation_fingerprint


ROOT = Path(__file__).resolve().parents[4]
EVIDENCE = Path(__file__).resolve().parents[1]
BASELINE_COMMIT = "ace6fb91"
LOOP_ID = "rv2-fixture-loop"
REPO_ID = "rv2-fixture"
ISSUE_URL_PREFIX = "https://github.com/fixture/loop-memory/issues/"


def require(condition: bool, message: str) -> None:
    """Fail the oracle immediately with the missing product behavior."""
    if not condition:
        raise AssertionError(message)


def run_process(
    argv: list[str],
    *,
    cwd: Path,
    env: dict[str, str],
    timeout: int = 90,
) -> subprocess.CompletedProcess[str]:
    """Run one real process boundary and preserve captured output."""
    return subprocess.run(
        argv,
        cwd=cwd,
        env=env,
        text=True,
        encoding="utf-8",
        capture_output=True,
        timeout=timeout,
        check=False,
    )


def run_cli(
    uv: str,
    project: Path,
    arguments: list[str],
    *,
    cwd: Path,
    env: dict[str, str],
    timeout: int = 120,
) -> subprocess.CompletedProcess[str]:
    """Invoke the installed CLI entry point from an isolated project tree."""
    return run_process(
        [uv, "run", "--project", str(project), "kc", *arguments],
        cwd=cwd,
        env=env,
        timeout=timeout,
    )


def git(*arguments: str, cwd: Path, env: dict[str, str]) -> str:
    """Run Git against an isolated repository and fail on unexpected output."""
    result = run_process(["git", *arguments], cwd=cwd, env=env)
    require(
        result.returncode == 0,
        f"git {' '.join(arguments)} failed: {result.stderr.strip()}",
    )
    return result.stdout.strip()


def write_fixtures(fake_bin: Path) -> None:
    """Create fail-loud GitHub and deterministic Agent boundary fixtures."""
    python_path = sys.executable
    github_script = f"""#!{python_path}
import json
import os
import re
import subprocess
import sys
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlsplit

state_path = Path(os.environ["RV_GH_STATE"])
argv = sys.argv[1:]

def load_state():
    return json.loads(state_path.read_text(encoding="utf-8"))

def save_state(state):
    state_path.write_text(json.dumps(state, ensure_ascii=False), encoding="utf-8")

def emit(value):
    if "--slurp" in argv:
        value = [value]
    print(json.dumps(value, ensure_ascii=False))

def issue_for(state, number):
    issue = state["issues"].get(str(number))
    if issue is None:
        print(f"fixture has no issue #{{number}}", file=sys.stderr)
        raise SystemExit(1)
    return issue

if argv[:2] == ["auth", "status"]:
    print("✓ Logged in to github.com as rv-fixture-user")
    raise SystemExit(0)
if argv[:2] == ["label", "create"]:
    raise SystemExit(0)
if argv[:2] == ["issue", "create"]:
    state = load_state()
    title = argv[argv.index("--title") + 1]
    body_path = Path(argv[argv.index("--body-file") + 1])
    labels = [argv[index + 1] for index, token in enumerate(argv[:-1]) if token == "--label"]
    issue_number = state["next_issue_number"]
    issue_url = f"https://github.com/fixture/loop-memory/issues/{{issue_number}}"
    issue = {{
        "number": issue_number,
        "title": title,
        "body": body_path.read_text(encoding="utf-8"),
        "labels": [{{"name": label, "color": "cccccc"}} for label in labels],
        "state": "OPEN",
        "html_url": issue_url,
        "url": f"https://api.github.com/repos/fixture/loop-memory/issues/{{issue_number}}",
    }}
    state["issues"][str(issue_number)] = issue
    state["comments"][str(issue_number)] = []
    state["next_issue_number"] = issue_number + 1
    save_state(state)
    print(issue_url)
    raise SystemExit(0)
if argv[:2] == ["issue", "view"]:
    state = load_state()
    emit(issue_for(state, int(argv[2].lstrip("#"))))
    raise SystemExit(0)
if argv and argv[0] == "api":
    method = "GET"
    endpoint = None
    fields = {{}}
    index = 1
    while index < len(argv):
        token = argv[index]
        if token in ("-X", "--method") and index + 1 < len(argv):
            method = argv[index + 1].upper()
            index += 2
            continue
        if token in ("-f", "-F", "--field", "-H") and index + 1 < len(argv):
            if token != "-H":
                key, separator, value = argv[index + 1].partition("=")
                if separator:
                    if value.startswith("@"):
                        value = Path(value[1:]).read_text(encoding="utf-8")
                    fields.setdefault(key, []).append(value)
            index += 2
            continue
        if token in ("--paginate", "--slurp", "--silent"):
            index += 1
            continue
        if token in ("--cache", "--jq", "--template") and index + 1 < len(argv):
            index += 2
            continue
        if token.startswith("-"):
            index += 1
            continue
        if endpoint is None:
            endpoint = token
        index += 1
    parsed_url = urlsplit(endpoint or "")
    route = unquote(parsed_url.path).strip("/")
    query = parse_qs(parsed_url.query)
    state = load_state()
    if route == "user" and method == "GET":
        emit({{"login": "rv-fixture-user", "id": 51001}})
        raise SystemExit(0)
    if route.endswith("/rate_limit"):
        emit({{"resources": {{"core": {{"remaining": 5000, "reset": 0}}}}}})
        raise SystemExit(0)
    label_item_match = re.search(r"/issues/(\\d+)/labels/(.+)$", route)
    if label_item_match and method == "DELETE":
        issue_number = int(label_item_match.group(1))
        issue = issue_for(state, issue_number)
        label_name = label_item_match.group(2)
        issue["labels"] = [
            label for label in issue["labels"] if label["name"] != label_name
        ]
        state["issues"][str(issue_number)] = issue
        save_state(state)
        emit(issue["labels"])
        raise SystemExit(0)
    issue_match = re.search(r"/issues/(\\d+)(?:/(labels|comments))?$", route)
    if issue_match:
        issue_number = int(issue_match.group(1))
        suffix = issue_match.group(2)
        issue = issue_for(state, issue_number)
        if suffix == "labels" and method == "GET":
            emit(issue["labels"])
            raise SystemExit(0)
        if suffix == "labels" and method in ("POST", "PUT", "PATCH"):
            labels = {{entry["name"] for entry in issue["labels"]}}
            labels.update(fields.get("labels[]", []))
            if "labels" in fields:
                labels.update(",".join(fields["labels"]).split(","))
            issue["labels"] = [{{"name": label, "color": "cccccc"}} for label in sorted(labels) if label]
            state["issues"][str(issue_number)] = issue
            save_state(state)
            emit(issue["labels"])
            raise SystemExit(0)
        if suffix == "comments" and method == "GET":
            emit(state["comments"].get(str(issue_number), []))
            raise SystemExit(0)
        if suffix == "comments" and method == "POST":
            comments = state["comments"].setdefault(str(issue_number), [])
            comments.append({{
                "id": len(comments) + 1,
                "body": fields.get("body", [""])[0],
                "user": {{"login": "rv-fixture-user"}},
                "updated_at": "2026-12-05T08:00:00+00:00",
            }})
            save_state(state)
            emit({{"id": len(comments)}})
            raise SystemExit(0)
        if suffix is None and method == "GET":
            emit(issue)
            raise SystemExit(0)
        if suffix is None and method in ("PATCH", "PUT"):
            if "labels" in fields:
                issue["labels"] = [
                    {{"name": label, "color": "cccccc"}}
                    for label in ",".join(fields["labels"]).split(",")
                    if label
                ]
            if "state" in fields:
                issue["state"] = fields["state"][0].upper()
            state["issues"][str(issue_number)] = issue
            save_state(state)
            emit(issue)
            raise SystemExit(0)
    if route.endswith("/issues") and method == "GET":
        requested_labels = fields.get("labels", query.get("labels", []))
        requested_state = fields.get("state", query.get("state", ["open"]))[0].upper()
        values = []
        for issue in state["issues"].values():
            issue_labels = {{entry["name"] for entry in issue["labels"]}}
            if issue["state"] != requested_state:
                continue
            if requested_labels and not set(requested_labels) <= issue_labels:
                continue
            values.append(issue)
        emit(values)
        raise SystemExit(0)
    if "/pulls" in route and method == "GET":
        if route.rsplit("/", 1)[-1].isdigit():
            pull_number = int(route.rsplit("/", 1)[-1])
            selected = next(
                (pull for pull in state["pull_requests"] if pull["number"] == pull_number),
                None,
            )
            if selected is None:
                print("fixture has no pull request", file=sys.stderr)
                raise SystemExit(1)
            emit(selected)
            raise SystemExit(0)
        selected_pulls = list(state["pull_requests"])
        if query.get("state"):
            requested_state = query["state"][0]
            selected_pulls = [pull for pull in selected_pulls if pull["state"] == requested_state]
        if query.get("head"):
            requested_head = query["head"][0].split(":", 1)[-1]
            selected_pulls = [
                pull for pull in selected_pulls if pull["head"]["ref"] == requested_head
            ]
        emit(selected_pulls)
        raise SystemExit(0)
    if route.endswith("/check-runs"):
        emit({{"check_runs": []}})
        raise SystemExit(0)
    if route.endswith("/status"):
        emit({{"state": "success", "statuses": []}})
        raise SystemExit(0)
    print("unsupported GitHub fixture request", method, endpoint, file=sys.stderr)
    raise SystemExit(2)
if argv[:2] == ["pr", "create"]:
    state = load_state()
    body_path = Path(argv[argv.index("--body-file") + 1])
    body = body_path.read_text(encoding="utf-8")
    branch = subprocess.run(
        ["git", "branch", "--show-current"],
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()
    sha = subprocess.run(
        ["git", "rev-parse", "HEAD"],
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()
    pull_number = len(state["pull_requests"]) + 1
    pull = {{
        "number": pull_number,
        "html_url": f"https://github.com/fixture/loop-memory/pull/{{pull_number}}",
        "state": "open",
        "merged": False,
        "draft": True,
        "body": body,
        "title": "Fixture loop result",
        "head": {{
            "ref": branch,
            "sha": sha,
            "repo": {{"full_name": "fixture/loop-memory"}},
        }},
        "base": {{"ref": "main", "sha": state["base_sha"]}},
        "mergeable": True,
    }}
    state["pull_requests"].append(pull)
    state["next_pr_number"] = pull_number + 1
    save_state(state)
    print(pull["html_url"])
    raise SystemExit(0)
print("unsupported GitHub fixture command", argv[:4], file=sys.stderr)
raise SystemExit(2)
"""
    agent_script = f"""#!{python_path}
import json
import os
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

argv = sys.argv[1:]
cwd = Path(argv[argv.index("--cd") + 1]) if "--cd" in argv else Path.cwd()
prompt = argv[-1] if argv else ""
memory_learning = "整理同一 loop 的已观察事实" in prompt
content_generation = "--sandbox" in argv and "read-only" in argv
log_path = Path(os.environ["RV_AGENT_LOG"])
row = {{
    "cwd": str(cwd),
    "profile": "learning" if memory_learning else ("generate" if content_generation else "run"),
    "run_id": os.environ.get("KC_RUN_ID"),
    "observed_at": datetime.now(timezone.utc).isoformat(),
    "prompt": prompt,
}}
with log_path.open("a", encoding="utf-8") as log_file:
    log_file.write(json.dumps(row, ensure_ascii=False) + "\\n")
if memory_learning:
    print("Unexpected loop memory worker call in rv-2; this scene intentionally leaves summaries pending.", file=sys.stderr)
    raise SystemExit(3)
if content_generation:
    print(json.dumps({{"title": "Isolated loop fixture", "body": "## Requirement\\n\\nCreate a deterministic fixture article."}}))
    raise SystemExit(0)
article_path = cwd / "article.md"
article_path.write_text("# Isolated loop result\\n\\nThe fixture created this file in the runner worktree.\\n", encoding="utf-8")
subprocess.run(["git", "add", "article.md"], cwd=cwd, check=True)
subprocess.run(["git", "commit", "-m", "docs: record isolated loop result"], cwd=cwd, check=True, capture_output=True, text=True)
print(json.dumps({{"type": "item.completed", "item": {{"type": "agent_message", "text": "Committed isolated loop result without a memory note."}}}}))
print(json.dumps({{"type": "turn.completed"}}))
"""
    for name, content in (("gh", github_script), ("codex", agent_script)):
        path = fake_bin / name
        path.write_text(content, encoding="utf-8")
        path.chmod(0o755)


def create_repository(
    *,
    temp_root: Path,
    env: dict[str, str],
    repo_id: str,
    directory_name: str,
    memory_enabled: bool = True,
) -> tuple[Path, Path]:
    """Create a bare remote and a real clone registered for local Runner use."""
    remote_path = temp_root / f"{directory_name}-remote.git"
    repository_path = temp_root / directory_name
    git("init", "--bare", "--initial-branch=main", str(remote_path), cwd=temp_root, env=env)
    git("clone", str(remote_path), str(repository_path), cwd=temp_root, env=env)
    git("config", "user.name", "KC RV fixture", cwd=repository_path, env=env)
    git("config", "user.email", "kc-rv@example.invalid", cwd=repository_path, env=env)
    (repository_path / "README.md").write_text(
        "Isolated rv-2 repository.\n",
        encoding="utf-8",
    )
    (repository_path / ".gitignore").write_text(
        "logs/\n.agent-runner/\n.kc-worktrees/\n",
        encoding="utf-8",
    )
    local_settings = (
        "[agent_runner]\n"
        "[agent_runner.repository]\n"
        f'id = "{repo_id}"\n'
        'github_repo = "fixture/loop-memory"\n'
        "[agent_runner.git]\n"
        'remote = "origin"\n'
        'base_branch = "main"\n'
        "[agent_runner.worktree]\n"
        "provision_database = false\n"
        "[agent_runner.runner]\n"
        "verification_commands = []\n"
        "[agent_runner.memory]\n"
        f"enabled = {str(memory_enabled).lower()}\n"
    )
    (repository_path / ".kedacode.toml").write_text(local_settings, encoding="utf-8")
    git("add", "README.md", ".gitignore", ".kedacode.toml", cwd=repository_path, env=env)
    git("commit", "-m", "chore: initialize isolated fixture", cwd=repository_path, env=env)
    git("push", "-u", "origin", "main", cwd=repository_path, env=env)
    return repository_path, remote_path


def write_machine_config(
    *,
    config_path: Path,
    state_home: Path,
    fake_bin: Path,
    primary_repository: Path,
    disabled_repository: Path | None,
    include_memory: bool,
) -> None:
    """Write isolated settings for both the real CLI and Console application."""
    config_lines = [
        "[agent_runner]",
        'default_agent = "codex"',
        "[agent_runner.console]",
        f"history_db_path = {json.dumps(str(state_home / '.kedacode/console.db'))}",
        f"process_registry_path = {json.dumps(str(state_home / '.kedacode/processes.json'))}",
        f"process_log_dir = {json.dumps(str(state_home / '.kedacode/processes'))}",
        f"runner_command = {json.dumps([sys.executable, '-m', 'backend.api.cli'])}",
    ]
    if include_memory:
        config_lines.extend(
            [
                "[agent_runner.memory]",
                'learning_agent = "codex"',
            ]
        )
    config_lines.extend(
        [
            "[agent_runner.agents.codex]",
            f"bin = {json.dumps(str(fake_bin / 'codex'))}",
            f"[agent_runner.repositories.{REPO_ID}]",
            f"path = {json.dumps(str(primary_repository))}",
            "enabled = true",
            'github_repo = "fixture/loop-memory"',
        ]
    )
    if disabled_repository is not None:
        config_lines.extend(
            [
                "[agent_runner.repositories.rv2-disabled]",
                f"path = {json.dumps(str(disabled_repository))}",
                "enabled = true",
                'github_repo = "fixture/loop-memory"',
            ]
        )
    config_path.write_text("\n".join(config_lines) + "\n", encoding="utf-8")


def register_loop(
    *,
    uv: str,
    project: Path,
    repo_path: Path,
    repo_id: str,
    loop_id: str,
    recipe_path: Path,
    env: dict[str, str],
) -> str:
    """Use the real CLI to register a daily recipe and create its first Issue."""
    recipe_path.write_text(
        "---\n"
        f"id: {loop_id}\n"
        f"repo_id: {repo_id}\n"
        "managed_by: agent-daemon\n"
        "schedule: 1d\n"
        "title: Isolated loop handoff {{timestamp}}\n"
        "body: Record the latest isolated loop result.\n"
        "---\n\n"
        "Create one short fixture article and keep publishing authorization unchanged.\n",
        encoding="utf-8",
    )
    create_result = run_cli(
        uv,
        project,
        ["loop", "create", loop_id, "--recipe", str(recipe_path), "--repo", str(repo_path)],
        cwd=repo_path,
        env=env,
    )
    require(
        create_result.returncode == 0,
        f"kc loop create failed: {create_result.stderr[-1200:]}",
    )
    fire_result = run_cli(
        uv,
        project,
        ["loop", "run", loop_id, "--now", "--repo", str(repo_path)],
        cwd=repo_path,
        env=env,
    )
    require(
        fire_result.returncode == 0,
        f"kc loop run failed: {fire_result.stderr[-1600:]}",
    )
    return fire_result.stdout


def issue_number_from(text: str) -> int:
    """Resolve a real loop fire receipt to its fixture Issue number."""
    match = re.search(re.escape(ISSUE_URL_PREFIX) + r"(\d+)", text)
    require(match is not None, f"loop fire did not emit an Issue URL: {text}")
    return int(match.group(1))


def capture_created_worktree(repository_path: Path, env: dict[str, str]) -> Path:
    """Read the linked worktree actually provisioned by kc run."""
    listing = git("worktree", "list", "--porcelain", cwd=repository_path, env=env)
    paths = [
        Path(line.removeprefix("worktree "))
        for line in listing.splitlines()
        if line.startswith("worktree ")
    ]
    worktree = next(
        (path for path in paths if path.resolve() != repository_path.resolve()),
        None,
    )
    if worktree is None:
        agent_log_path = Path(env["RV_AGENT_LOG"])
        agent_rows = [
            json.loads(line)
            for line in agent_log_path.read_text(encoding="utf-8").splitlines()
            if line
        ] if agent_log_path.exists() else []
        require(
            False,
            f"kc run did not provision an independent worktree: {listing}; "
            f"captured agent rows={agent_rows}",
        )
    return worktree


def run_issue(
    *,
    uv: str,
    project: Path,
    repo_path: Path,
    issue_number: int,
    env: dict[str, str],
) -> subprocess.CompletedProcess[str]:
    """Run the production issue executor through a real CLI invocation."""
    result = run_cli(
        uv,
        project,
        [
            "run",
            "--repo",
            str(repo_path),
            "--issue",
            str(issue_number),
            "--direct-pr",
            "--agent",
            "codex",
            "--yes",
        ],
        cwd=repo_path,
        env=env,
        timeout=150,
    )
    require(
        result.returncode == 0,
        f"kc run failed for Issue #{issue_number} ({result.returncode}): "
        f"{result.stderr[-2000:]}\n{result.stdout[-1200:]}",
    )
    agent_log_path = Path(env["RV_AGENT_LOG"])
    captured_rows = [
        json.loads(line)
        for line in agent_log_path.read_text(encoding="utf-8").splitlines()
        if line
    ] if agent_log_path.exists() else []
    recovery_reports = [
        path.read_text(encoding="utf-8")
        for path in (repo_path / ".agent-runner/recovery").glob(f"issue-{issue_number}.md")
    ]
    require(
        any(f"Issue #{issue_number}" in row["prompt"] for row in captured_rows),
        f"kc run exited successfully without invoking the Agent for Issue #{issue_number}; "
        f"stdout={result.stdout[-1200:]}; stderr={result.stderr[-1600:]}; "
        f"recovery_reports={recovery_reports}",
    )
    return result


def close_merged_fixture_issue(state_path: Path, issue_number: int) -> None:
    """Simulate GitHub's merge result at the external fixture boundary."""
    state = json.loads(state_path.read_text(encoding="utf-8"))
    issue = state["issues"][str(issue_number)]
    issue["state"] = "CLOSED"
    issue["state_reason"] = "completed"
    matching_pr_count = 0
    for pull in state["pull_requests"]:
        if re.search(rf"(?i)(?:close|closes|closed|fix|fixes|fixed)\s+#?{issue_number}\b", pull["body"]):
            pull["state"] = "closed"
            pull["merged"] = True
            pull["merged_at"] = "2026-12-05T08:00:00+00:00"
            matching_pr_count += 1
    require(
        matching_pr_count == 1,
        f"fixture merge did not resolve exactly one PR for Issue #{issue_number}",
    )
    state["issues"][str(issue_number)] = issue
    state_path.write_text(json.dumps(state, ensure_ascii=False), encoding="utf-8")


def prepare_scene(
    *,
    temp_root: Path,
    project: Path,
    env: dict[str, str],
    baseline: bool,
) -> dict[str, object]:
    """Provision one isolated real CLI scene, including boundary fixtures."""
    temp_root.mkdir(parents=True, exist_ok=True)
    isolated_home = temp_root / "home"
    isolated_home.mkdir()
    state_home = isolated_home / ".kedacode"
    state_home.mkdir()
    fake_bin = temp_root / "bin"
    fake_bin.mkdir()
    github_state_path = temp_root / "github-fixture.json"
    agent_log_path = temp_root / "agent.jsonl"
    write_fixtures(fake_bin)
    primary_repository, remote_path = create_repository(
        temp_root=temp_root,
        env=env,
        repo_id=REPO_ID,
        directory_name="primary",
    )
    disabled_repository, _ = create_repository(
        temp_root=temp_root,
        env=env,
        repo_id="rv2-disabled",
        directory_name="disabled",
        memory_enabled=False,
    )
    config_path = isolated_home / "config.toml"
    write_machine_config(
        config_path=config_path,
        state_home=isolated_home,
        fake_bin=fake_bin,
        primary_repository=primary_repository,
        disabled_repository=disabled_repository,
        include_memory=not baseline,
    )
    env.update(
        {
            "HOME": str(isolated_home),
            "TMPDIR": str(temp_root),
            "LOG_DIR": str(isolated_home / "logs"),
            "LOG_FILE": str(isolated_home / "logs/app.log"),
            "KEDACODE_CONFIG": str(config_path),
            "KEDACODE_PRD_SKILL_PATH": str(
                Path.home() / ".codex/skills/prd/SKILL.md"
            ),
            "KEDACODE_NO_UPDATE_CHECK": "1",
            "UV_CACHE_DIR": "/private/tmp/kc-issue-510-uv-cache",
            "PYTHONNOUSERSITE": "1",
            "PATH": f"{fake_bin}:{env.get('PATH', '')}",
            "RV_GH_STATE": str(github_state_path),
            "RV_AGENT_LOG": str(agent_log_path),
        }
    )
    base_sha = git("rev-parse", "HEAD", cwd=primary_repository, env=env)
    github_state_path.write_text(
        json.dumps(
            {
                "issues": {},
                "next_issue_number": 510,
                "pull_requests": [],
                "comments": {},
                "base_sha": base_sha,
            }
        ),
        encoding="utf-8",
    )
    return {
        "home": isolated_home,
        "state_home": state_home,
        "fake_bin": fake_bin,
        "state_path": github_state_path,
        "agent_log": agent_log_path,
        "config_path": config_path,
        "repo": primary_repository,
        "remote": remote_path,
        "disabled_repo": disabled_repository,
        "env": env,
    }


def run_two_turn_scenario(
    *,
    uv: str,
    project: Path,
    scene: dict[str, object],
    suffix: str,
) -> dict[str, object]:
    """Run consecutive loop turns, with the second CLI rooted at a linked worktree."""
    repo_path = scene["repo"]
    env = scene["env"]
    state_path = scene["state_path"]
    recipe = Path(scene["home"]) / f"{suffix}-recipe.md"
    first_fire = register_loop(
        uv=uv,
        project=project,
        repo_path=repo_path,
        repo_id=REPO_ID,
        loop_id=LOOP_ID,
        recipe_path=recipe,
        env=env,
    )
    first_issue = issue_number_from(first_fire)
    first_run = run_issue(
        uv=uv,
        project=project,
        repo_path=repo_path,
        issue_number=first_issue,
        env=env,
    )
    linked_worktree = capture_created_worktree(repo_path, env)
    blocked_fire = run_cli(
        uv,
        project,
        ["loop", "run", LOOP_ID, "--now", "--repo", str(repo_path)],
        cwd=repo_path,
        env=env,
    )
    require(
        blocked_fire.returncode == 0
        and " paused: previous Issue #" in blocked_fire.stdout
        and f"#{first_issue} is still open" in blocked_fire.stdout,
        f"open loop Issue did not keep the existing mutex: {blocked_fire.stdout} {blocked_fire.stderr}",
    )
    close_merged_fixture_issue(state_path, first_issue)
    fixture_state = json.loads(state_path.read_text(encoding="utf-8"))
    require(
        fixture_state["next_issue_number"] > first_issue,
        f"fixture failed to advance the Issue counter: {fixture_state}",
    )
    recipe_path = Path(scene["home"]) / f"{suffix}-recipe.md"
    recipe_text = recipe_path.read_text(encoding="utf-8")
    recipe_path.write_text(
        recipe_text.replace(
            "Create one short fixture article",
            "Create one short fixture article for the follow-up occurrence",
        ),
        encoding="utf-8",
    )
    second_fire = run_cli(
        uv,
        project,
        ["loop", "run", LOOP_ID, "--now", "--repo", str(repo_path)],
        cwd=repo_path,
        env=env,
    )
    require(
        second_fire.returncode == 0,
        f"second loop fire failed after fixture merge: {second_fire.stderr[-1200:]}",
    )
    second_issue = issue_number_from(second_fire.stdout)
    require(
        second_issue != first_issue,
        f"second loop fire did not create a new Issue: first={first_issue}, "
        f"second={second_issue}, output={second_fire.stdout}",
    )
    second_run = run_issue(
        uv=uv,
        project=project,
        repo_path=linked_worktree,
        issue_number=second_issue,
        env=env,
    )
    agent_rows = [
        json.loads(line)
        for line in Path(scene["agent_log"]).read_text(encoding="utf-8").splitlines()
        if line
    ]
    second_prompt_row = next(
        (
            row
            for row in agent_rows
            if row["profile"] == "run" and f"Issue #{second_issue}" in row["prompt"]
        ),
        None,
    )
    require(second_prompt_row is not None, "second worktree Agent invocation was not captured")
    return {
        "first_issue": first_issue,
        "second_issue": second_issue,
        "first_fire": first_fire.strip(),
        "second_fire": second_fire.stdout.strip(),
        "open_mutex": blocked_fire.stdout.strip(),
        "first_run_exit": first_run.returncode,
        "second_run_exit": second_run.returncode,
        "first_worktree": str(linked_worktree),
        "second_prompt": second_prompt_row["prompt"],
        "agent_rows": agent_rows,
    }


def main() -> int:
    """Run baseline red then current green through independent real CLI processes."""
    uv = shutil.which("uv")
    require(uv is not None, "uv is required to run the production kc CLI")
    source_commit = subprocess.run(
        ["git", "rev-parse", "HEAD"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()
    tree_fingerprint = implementation_fingerprint(ROOT)
    baseline_archive = subprocess.run(
        ["git", "archive", BASELINE_COMMIT],
        cwd=ROOT,
        capture_output=True,
        check=True,
    ).stdout

    with tempfile.TemporaryDirectory(prefix="kc-rv2-") as temp_text:
        temp_root = Path(temp_text)
        baseline_root = temp_root / "baseline"
        baseline_root.mkdir()
        archive_path = temp_root / "baseline.tar"
        archive_path.write_bytes(baseline_archive)
        subprocess.run(
            ["tar", "-xf", str(archive_path), "-C", str(baseline_root)],
            check=True,
            capture_output=True,
        )
        baseline_env = os.environ.copy()
        baseline_scene = prepare_scene(
            temp_root=temp_root / "baseline-scene",
            project=baseline_root,
            env=baseline_env,
            baseline=True,
        )
        baseline_root.parent.mkdir(exist_ok=True)
        baseline_negative = run_two_turn_scenario(
            uv=uv,
            project=baseline_root,
            scene=baseline_scene,
            suffix="baseline",
        )
        baseline_prompt_has_loop_memory = (
            "Loop memory (fixed at run start; local scope):" in baseline_negative["second_prompt"]
        )
        require(
            not baseline_prompt_has_loop_memory,
            "baseline unexpectedly received a loop memory block; negative control is not red",
        )

        current_root = temp_root / "current-scene"
        current_root.mkdir()
        current_env = os.environ.copy()
        current_scene = prepare_scene(
            temp_root=current_root,
            project=ROOT,
            env=current_env,
            baseline=False,
        )
        green = run_two_turn_scenario(
            uv=uv,
            project=ROOT,
            scene=current_scene,
            suffix="current",
        )
        second_prompt = str(green["second_prompt"])
        require(
            "Loop memory (fixed at run start; local scope):" in second_prompt,
            "second worktree prompt did not receive the registered loop memory snapshot",
        )
        require(
            '"publication_status": "published"' in second_prompt,
            "second worktree prompt did not receive the first run's published result",
        )
        require(
            "Source coverage: incomplete" in second_prompt,
            "the not-yet-organized summary did not disclose its incomplete source coverage",
        )
        memory_show = run_cli(
            uv,
            ROOT,
            ["memory", "show", "--repo", str(green["first_worktree"]), "--loop", LOOP_ID, "--json"],
            cwd=Path(green["first_worktree"]),
            env=current_env,
        )
        require(
            memory_show.returncode == 0,
            f"fresh kc memory show failed: {memory_show.stderr[-1000:]}",
        )
        memory_payload = json.loads(memory_show.stdout)
        require(
            memory_payload["revision"] == 0
            and memory_payload["learning_status"] == "pending"
            and memory_payload["covered_event_cursor"] == 0
            and memory_payload["latest_event_cursor"] >= 2,
            f"the unsummarized events or coverage were not persisted: {memory_payload}",
        )
        with sqlite3.connect(Path(current_scene["state_home"]) / "console.db") as connection:
            scopes_before_clone = connection.execute(
                "SELECT COUNT(*) FROM loop_memory_scopes WHERE repo_id=? AND scope_id=?",
                (REPO_ID, memory_payload["scope_id"]),
            ).fetchone()[0]
        require(
            scopes_before_clone == 1,
            f"linked worktree run opened a different local repository identity: {scopes_before_clone}",
        )

        clone_path = current_root / "independent-clone"
        git("clone", "--local", str(current_scene["repo"]), str(clone_path), cwd=current_root, env=current_env)
        clone_show = run_cli(
            uv,
            ROOT,
            ["memory", "show", "--repo", str(clone_path), "--loop", LOOP_ID, "--json"],
            cwd=clone_path,
            env=current_env,
        )
        require(clone_show.returncode == 0, f"independent clone memory read failed: {clone_show.stderr}")
        clone_payload = json.loads(clone_show.stdout)
        require(
            clone_payload["revision"] == 0
            and clone_payload["latest_event_cursor"] == 0
            and clone_payload["sources"] == [],
            f"same-name independent clone inherited another checkout's memory: {clone_payload}",
        )
        with sqlite3.connect(Path(current_scene["state_home"]) / "console.db") as connection:
            scopes_after_clone = connection.execute(
                "SELECT COUNT(*) FROM loop_memory_scopes WHERE repo_id=? AND scope_id=?",
                (REPO_ID, memory_payload["scope_id"]),
            ).fetchone()[0]
        require(
            scopes_after_clone == 2,
            f"independent clone did not receive a separate isolated memory scope: {scopes_after_clone}",
        )

        disabled_recipe = current_root / "disabled-loop.md"
        disabled_fire = register_loop(
            uv=uv,
            project=ROOT,
            repo_path=Path(current_scene["disabled_repo"]),
            repo_id="rv2-disabled",
            loop_id="rv2-disabled-loop",
            recipe_path=disabled_recipe,
            env=current_env,
        )
        disabled_issue = issue_number_from(disabled_fire)
        disabled_run = run_issue(
            uv=uv,
            project=ROOT,
            repo_path=Path(current_scene["disabled_repo"]),
            issue_number=disabled_issue,
            env=current_env,
        )
        memory_db = Path(current_scene["state_home"]) / "console.db"
        with sqlite3.connect(memory_db) as connection:
            disabled_memory_rows = connection.execute(
                "SELECT COUNT(*) FROM loop_memory_scopes WHERE repo_id='rv2-disabled'"
            ).fetchone()[0]
            scope_rows_after_disabled = connection.execute(
                "SELECT COUNT(*) FROM loop_memory_scopes WHERE repo_id=? AND scope_id=?",
                (REPO_ID, memory_payload["scope_id"]),
            ).fetchone()[0]
        require(
            disabled_run.returncode == 0
            and disabled_memory_rows == 0
            and scope_rows_after_disabled == scopes_after_clone,
            f"memory.enabled=false did not preserve zero loop-memory writes: "
            f"disabled_rows={disabled_memory_rows}, current_rows={scope_rows_after_disabled}",
        )

        expected_fixture_hash = hashlib.sha256(
            Path(current_scene["fake_bin"] / "gh").read_bytes()
            + Path(current_scene["fake_bin"] / "codex").read_bytes()
        ).hexdigest()
        report = {
            "result": "PASS",
            "validation_layer": "real-entry sandbox: real kc CLI, local Git/bare remote/worktrees, SQLite and prompt; only GitHub/Agent external boundaries are fixtures",
            "source": {
                "commit": source_commit,
                "implementation_fingerprint_sha256": tree_fingerprint,
                "baseline_commit": BASELINE_COMMIT,
                "external_fixture_sha256": expected_fixture_hash,
            },
            "negative_control": {
                "scenario": "two consecutive loop Issues through baseline CLI, second from a real linked worktree",
                "second_prompt_has_loop_memory": baseline_prompt_has_loop_memory,
                "expected_fail": "baseline second prompt has no Loop memory block and no published result handoff",
            },
            "green": {
                "loop_id": LOOP_ID,
                "scope_id": memory_payload["scope_id"],
                "first_issue": green["first_issue"],
                "second_issue": green["second_issue"],
                "first_run_exit": green["first_run_exit"],
                "second_run_exit": green["second_run_exit"],
                "first_worktree": green["first_worktree"],
                "published_handoff_in_second_prompt": '"publication_status": "published"' in second_prompt,
                "unorganized_source_coverage": memory_payload["source_coverage"],
                "memory_revision": memory_payload["revision"],
                "covered_event_cursor": memory_payload["covered_event_cursor"],
                "latest_event_cursor": memory_payload["latest_event_cursor"],
                "pending_count": memory_payload["pending_count"],
                "open_issue_mutex": green["open_mutex"],
                "independent_clone_isolated": {
                    "scope_id": clone_payload["scope_id"],
                    "latest_event_cursor": clone_payload["latest_event_cursor"],
                    "sources": clone_payload["sources"],
                },
                "disabled_loop": {
                    "issue": disabled_issue,
                    "run_exit": disabled_run.returncode,
                    "memory_scope_rows": disabled_memory_rows,
                    "scope_count_unchanged": scope_rows_after_disabled == scopes_after_clone,
                },
                "primary_and_linked_worktree_share_identity": scopes_before_clone == 1,
                "independent_clone_increments_identity_scopes": scopes_after_clone == 2,
            },
            "commands": [
                "uv run --project <baseline> kc loop create/run",
                "uv run --project <baseline> kc run --repo <worktree-1> --issue <n> --direct-pr --agent codex --yes",
                "uv run kc loop create/run",
                "uv run kc run --repo <worktree-1> --issue <n> --direct-pr --agent codex --yes",
                "uv run kc memory show --repo <worktree-1> --loop rv2-fixture-loop --json",
            ],
            "note": "摘要 worker 未启动；第二轮 Agent 收到的是固定 revision 加入覆盖游标之后的真实运行事实，而非预制摘要。关闭 Issue 与 PR 合并只由外部 GitHub fixture 模拟，用于保留现有开放任务互斥语义。",
        }
        evidence_path = EVIDENCE / "rv-2-loop.txt"
        evidence_path.write_text(
            json.dumps(report, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
