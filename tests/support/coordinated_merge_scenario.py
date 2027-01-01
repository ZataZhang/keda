"""真实 kc 与隔离 bare Git 仓库使用的托管协议场景。"""

from __future__ import annotations

import json
import os
import shlex
import subprocess
import sys
from pathlib import Path

from tests.support.coordinated_merge_authority import start_isolated_authority

ROOT = Path(__file__).resolve().parents[2]
KC = Path(sys.executable).parent / ("kc.exe" if os.name == "nt" else "kc")

_GH = r"""#!__PYTHON__
import json, os, sqlite3, subprocess, sys, time
from pathlib import Path
from urllib.parse import unquote
root = Path(os.environ["COORDINATED_FIXTURE"])
args = sys.argv[1:]
with (root / "gh-requests.jsonl").open("a", encoding="utf-8") as stream:
    stream.write(json.dumps(args) + "\n")
if "--hostname" in args:
    at = args.index("--hostname")
    if args[at + 1] != "github.com": sys.exit(96)
    args = args[:at] + args[at + 2:]
if args == ["auth", "status"]:
    print("✓ Logged in to github.com account fixture")
    sys.exit(0)
if args == ["api", "rate_limit"]:
    print(json.dumps({"resources": {"core": {"limit": 5000, "remaining": 4999, "reset": int(time.time()) + 3600}}})); sys.exit(0)
if args == ["api", "--include", "--silent", "user"]:
    print("HTTP/1.1 200 OK\nx-ratelimit-resource: core\nx-ratelimit-limit: 5000\nx-ratelimit-remaining: 4999\nx-ratelimit-reset: " + str(int(time.time()) + 3600) + "\n"); sys.exit(0)
if args == ["api", "user"]:
    print(json.dumps({"login": "fixture"})); sys.exit(0)
if args == ["api", "graphql", "--input", "-"]:
    request = json.load(sys.stdin)
    nodes = json.loads((root / "delivery-nodes.json").read_text(encoding="utf-8"))
    node = nodes.get(request["variables"]["id"])
    print(json.dumps({"data": {"node": node}})); sys.exit(0)
def ordinary_allowed(pr):
    with sqlite3.connect(root / "authority.db") as connection:
        records = json.loads(connection.execute("SELECT value FROM store WHERE id=1").fetchone()[0])
    return f"example/beta#{pr}" in records["ordinary"] and f"example/beta#{pr}" not in records["reservations"]
if args[:3] == ["pr", "merge", "4"]:
    if not ordinary_allowed(4): sys.exit(97)
    fixture = json.loads((root / "state.json").read_text(encoding="utf-8"))
    bare = root / "beta.git"
    expected_head = subprocess.check_output(
        ["git", "--git-dir", str(bare), "rev-parse", "refs/heads/kc/example/beta/issue-3"],
        text=True,
    ).strip()
    if "--match-head-commit" in args:
        if args[args.index("--match-head-commit") + 1] != expected_head: sys.exit(96)
    expected_base = subprocess.check_output(
        ["git", "--git-dir", str(bare), "rev-parse", "refs/heads/main"], text=True
    ).strip()
    tree = subprocess.check_output(
        ["git", "--git-dir", str(bare), "rev-parse", expected_head + "^{tree}"], text=True
    ).strip()
    merge_commit = subprocess.check_output(
        ["git", "--git-dir", str(bare), "commit-tree", tree, "-p", expected_base, "-m", "ordinary PR merge"],
        text=True,
    ).strip()
    subprocess.run(
        ["git", "--git-dir", str(bare), "update-ref", "refs/heads/main", merge_commit, expected_base],
        check=True,
    )
    fixture["beta"]["ordinary_merge"] = {"pr": 4, "head": expected_head, "merge": merge_commit}
    temporary = root / "gh-state-update.json"
    temporary.write_text(json.dumps(fixture), encoding="utf-8")
    os.replace(temporary, root / "state.json")
    sys.exit(0)
if args[:3] == ["pr", "edit", "4"]:
    if not ordinary_allowed(4): sys.exit(97)
    fixture = json.loads((root / "state.json").read_text(encoding="utf-8"))
    fixture["beta"]["extra_pr_body"] = Path(args[args.index("--body-file") + 1]).read_text(encoding="utf-8")
    temporary = root / "gh-state-update.json"
    temporary.write_text(json.dumps(fixture), encoding="utf-8")
    os.replace(temporary, root / "state.json")
    sys.exit(0)
if (
    args[:3] == ["api", "-X", "DELETE"]
    and len(args) > 3
    and args[3].startswith("repos/example/beta/issues/3/labels/")
):
    if not ordinary_allowed(4): sys.exit(97)
    fixture = json.loads((root / "state.json").read_text(encoding="utf-8"))
    fixture["beta"]["unrelated_review_removed"] = True
    temporary = root / "gh-state-update.json"
    temporary.write_text(json.dumps(fixture), encoding="utf-8")
    os.replace(temporary, root / "state.json")
    sys.exit(0)
if args[:3] == ["api", "-X", "POST"] and len(args) > 3 and args[3] == "repos/example/beta/issues/3/comments":
    if not ordinary_allowed(4): sys.exit(97)
    print(json.dumps({"id": 4001})); sys.exit(0)
if len(args) < 2 or args[0] != "api" or ("-X" in args and args[args.index("-X") + 1] != "GET"):
    print("unapproved hosted write", file=sys.stderr); sys.exit(97)
endpoint = next((value for value in args[1:] if value.startswith("repos/")), "")
parts = endpoint.split("/")
if len(parts) < 3 or parts[1] != "example" or parts[2] not in ("alpha", "beta", "gamma"):
    sys.exit(98)
name = parts[2]; slug = "example/" + name
state = json.loads((root / "state.json").read_text(encoding="utf-8"))[name]
bare = root / (name + ".git")
def ref(branch):
    return subprocess.check_output(["git", "--git-dir", str(bare), "rev-parse", "refs/heads/" + branch], text=True).strip()
extra = state.get("unrelated_issue", False)
extra_branch = "kc/example/beta/issue-3"
extra_head = ref(extra_branch) if extra and len(parts) > 4 and parts[3] == "commits" else None
extra_requested = extra and (extra_branch in unquote(endpoint) or parts[3:5] == ["pulls", "4"] or (len(parts) > 4 and parts[3] == "commits" and parts[4] == extra_head))
versions = None
def pr_versions():
    global versions
    if versions is None:
        head, base = ref("topic"), ref("main")
        merged = subprocess.run(["git", "--git-dir", str(bare), "merge-base", "--is-ancestor", head, base], capture_output=True).returncode == 0
        if extra_requested:
            extra_current = ref(extra_branch)
            ordinary_merge = state.get("ordinary_merge")
            extra_merged = (
                subprocess.run(["git", "--git-dir", str(bare), "merge-base", "--is-ancestor", extra_current, base], capture_output=True).returncode == 0
                or (isinstance(ordinary_merge, dict) and ordinary_merge.get("head") == extra_current)
            )
            versions = (extra_current, base, extra_merged)
        else:
            versions = (head, base, merged)
    return versions
pr_number = 4 if extra_requested else 2
branch = extra_branch if extra_requested else "topic"
need_versions = (
    (parts[3:5] in (["pulls", "2"], ["pulls", "4"]) and len(parts) == 5)
    or (len(parts) == 4 and parts[3].startswith("pulls?state=open&head="))
    or (len(parts) >= 4 and parts[3] == "commits")
)
if need_versions:
    head, base, merged = pr_versions()
else:
    head = base = merged = None
body = state.get("extra_pr_body", "") if extra_requested else ""
if len(parts) == 3:
    result = {"full_name": slug, "node_id": slug, "permissions": {"push": state["push"]}, "allow_squash_merge": True}
elif parts[3:] == ["issues"]:
    is_review_queue = any(value == "labels=agent/automated-review-passed" for value in args)
    numbers = ([1, 3] if extra else [1]) if is_review_queue and name == "beta" else []
    result = [{"number": number, "title": "isolated", "html_url": "https://github.com/" + slug + "/issues/" + str(number), "body": "", "state": "open", "user": {"login": "fixture"}, "labels": [{"name": "agent/automated-review-passed"}, {"name": "auto-merge"}] + ([{"name": "human/awaiting-review"}] if number == 3 and not state.get("unrelated_review_removed") else [])} for number in numbers]
elif parts[3:] == ["pulls", "7"] and state.get("local_stack"):
    upstream = state["local_stack_merge"]
    result = {"number": 7, "html_url": "https://github.com/" + slug + "/pull/7", "state": "closed", "merged": True, "merge_commit_sha": upstream, "head": {"ref": "issue-4", "sha": upstream, "repo": {"node_id": slug}}, "base": {"ref": state.get("local_stack_target"), "sha": upstream, "repo": {"node_id": slug}}}
elif parts[3:5] in (["pulls", "2"], ["pulls", "4"]) and len(parts) == 5:
    result = {"number": pr_number, "html_url": "https://github.com/" + slug + "/pull/" + str(pr_number), "body": body, "state": "closed" if merged else "open", "merged": merged, "merge_commit_sha": head if merged else None, "draft": False, "mergeable": True, "mergeable_state": "clean", "auto_merge": None, "changed_files": 1, "head": {"ref": branch, "sha": head}, "base": {"ref": "main", "sha": base, "repo": {"node_id": slug}}}
elif len(parts) == 4 and parts[3].startswith("pulls?state=open&head="):
    result = [] if merged else [{"number": pr_number, "html_url": "https://github.com/" + slug + "/pull/" + str(pr_number), "body": body, "state": "open", "merged": False, "draft": False, "mergeable": True, "mergeable_state": "clean", "head": {"ref": branch, "sha": head}, "base": {"ref": "main", "sha": base, "repo": {"node_id": slug}}}]
elif len(parts) == 4 and parts[3].startswith("pulls?state=closed&head="):
    source_branch = unquote(parts[3]).split("head=", 1)[1].split(":", 1)[1]
    result = [{"html_url": "https://github.com/" + slug + "/pull/7", "merged_at": "2026-12-31T00:00:00Z", "head": {"ref": source_branch}}] if state.get("local_stack") and source_branch in ("issue-4", "kc/" + slug + "/issue-4") else []
elif parts[3:] == ["pulls", "2", "files"]:
    result = [[{"filename": "fixture.txt", "status": "modified"}]]
elif parts[3:5] in (["issues", "1"], ["issues", "3"], ["issues", "4"]) and len(parts) == 5:
    number = int(parts[4]); issue_body = state.get("issue_body", "") if number == 1 else ""; result = {"number": number, "title": "isolated", "html_url": "https://github.com/" + slug + "/issues/" + str(number), "body": issue_body, "state": state.get("dependency_state", "open") if number == 4 else "open", "labels": [{"name": "agent/automated-review-passed"}, {"name": "auto-merge"}] + ([{"name": "human/awaiting-review"}] if number == 3 and not state.get("unrelated_review_removed") else [])}
elif parts[3:5] in (["issues", "1"], ["issues", "3"]) and len(parts) == 6 and parts[5] == "comments":
    topic = extra_branch if parts[4] == "3" else "topic"
    result = [[{"id": 1, "body": "PR Branch: `" + topic + "`", "user": {"login": "fixture"}}]]
elif parts[3:] == ["commits", head, "check-runs"]:
    result = [{"check_runs": [{"name": "ci", "status": "completed", "conclusion": "success"}]}]
elif parts[3:] == ["commits", head, "status"]:
    result = {"statuses": []}
else:
    print("unexpected endpoint " + endpoint, file=sys.stderr); sys.exit(99)
print(json.dumps(result))
"""


class CoordinatedScenario:
    """三仓注册表、Git 远端、真实 CLI 与本地受控协议端。"""

    def __init__(self, root: Path) -> None:
        self.root = root
        bin_dir = root / "bin"
        bin_dir.mkdir()
        (bin_dir / "gh.py").write_text(_GH.replace("__PYTHON__", sys.executable), encoding="utf-8")
        if os.name == "nt":
            (bin_dir / "gh.cmd").write_text(
                f'@echo off\n"{sys.executable}" "%~dp0gh.py" %*\n', encoding="utf-8"
            )
        else:
            gh = bin_dir / "gh"
            gh.write_text(
                f'#!/bin/sh\nexec {shlex.quote(sys.executable)} "$0.py" "$@"\n',
                encoding="utf-8",
            )
            gh.chmod(0o755)
        registry = [
            "[agent_runner.console]",
            f"history_db_path = {json.dumps(str(root / 'history.db'))}",
            "[agent_runner.daemon]",
            "review_interval_seconds = 1",
        ]
        for name in ("alpha", "beta", "gamma"):
            bare, checkout = root / f"{name}.git", root / name
            self.git(root, "init", "--bare", str(bare))
            self.git(root, "init", str(checkout))
            self.git(bare, "config", "user.email", "fixture@example.invalid")
            self.git(bare, "config", "user.name", "Fixture")
            base = self._commit(bare, "base\n")
            head = self._commit(bare, f"{name}\n", base)
            self.git(bare, "update-ref", "refs/heads/main", base)
            self.git(bare, "update-ref", "refs/heads/topic", head)
            if name == "beta":
                extra_head = self._commit(bare, "beta unrelated\n", base, with_prd=True)
                self.git(bare, "update-ref", "refs/heads/kc/example/beta/issue-3", extra_head)
            (checkout / ".git/objects/info/alternates").write_text(
                str(bare / "objects") + "\n", encoding="utf-8"
            )
            self.git(checkout, "update-ref", "refs/heads/main", base)
            if name == "beta":
                self.git(checkout, "update-ref", "refs/heads/kc/example/beta/issue-3", extra_head)
            self.git(checkout, "symbolic-ref", "HEAD", "refs/heads/main")
            self.git(checkout, "remote", "add", "origin", str(bare))
            (checkout / ".kedacode.toml").write_text(
                f'[agent_runner.repository]\nid = "{name}"\ngithub_repo = "example/{name}"\n',
                encoding="utf-8",
            )
            registry.extend(
                [
                    f"[agent_runner.repositories.{name}]",
                    f"path = {json.dumps(str(checkout))}",
                    "enabled = true",
                ]
            )
        self.state = {
            name: {"push": True, "review": True, "branch_protected": True, "checks": True}
            for name in ("alpha", "beta", "gamma")
        }
        self.state.update(
            policy_version="fixture-v1",
            compatible=True,
            exclusive_writer=True,
            legacy_clients_fenced=True,
            native_auto_merge_disabled=True,
        )
        self.write_state()
        self.server, self.thread = start_isolated_authority(root)
        registry.extend(
            [
                "[agent_runner.coordinated_merge_authority]",
                f'url = "http://127.0.0.1:{self.server.server_port}"',
                'authority_id = "fixture-authority"',
                'token_env = "FIXTURE_COORD_TOKEN"',
            ]
        )
        config = root / "config.toml"
        config.write_text("\n".join(registry) + "\n", encoding="utf-8")
        self.plan = root / "plan.json"
        self.plan.write_text(
            json.dumps(
                {
                    "members": [
                        {"repo_id": name, "issue": 1, "pr": 2, "base": "main"}
                        for name in ("alpha", "beta", "gamma")
                    ],
                    "compatibility": "Fixture versions are compatible.",
                }
            ),
            encoding="utf-8",
        )
        self.environment = os.environ.copy()
        for key in tuple(self.environment):
            if key.startswith(("GH_", "GITHUB_", "KEDACODE_", "AGENT_RUNNER_")):
                self.environment.pop(key, None)
        self.environment.update(
            {
                "HOME": str(root / "home"),
                "USERPROFILE": str(root / "home"),
                "KEDACODE_CONFIG": str(config),
                "KEDACODE_PRD_SKILL_PATH": os.environ.get("KEDACODE_PRD_SKILL_PATH", ""),
                "COORDINATED_FIXTURE": str(root),
                "FIXTURE_COORD_TOKEN": "fixture-token",
                "PYTHONPATH": str(ROOT / "src"),
                "PATH": str(bin_dir) + os.pathsep + os.environ["PATH"],
                "LOG_LEVEL": "WARNING",
                "PYTHONDONTWRITEBYTECODE": "1",
                "GIT_CONFIG_GLOBAL": os.devnull,
                "GIT_CONFIG_SYSTEM": os.devnull,
            }
        )

    @staticmethod
    def git(cwd: Path, *arguments: str, input_text: str | None = None) -> str:
        return subprocess.run(
            ["git", *arguments],
            cwd=cwd,
            input=input_text,
            check=True,
            capture_output=True,
            text=True,
        ).stdout.strip()

    def _commit(
        self, bare: Path, text: str, parent: str | None = None, *, with_prd: bool = False
    ) -> str:
        blob = self.git(bare, "hash-object", "-w", "--stdin", input_text=text)
        tree_input = f"100644 blob {blob}\tfixture.txt\n"
        if with_prd:
            prd = self.git(
                bare,
                "hash-object",
                "-w",
                "--stdin",
                input_text="# PRD\n\n## 9. Acceptance Checklist\n\n### Human-Confirmed\n\n- [ ] Human review pending.\n",
            )
            pending = self.git(bare, "mktree", input_text=f"100644 blob {prd}\tunrelated.md\n")
            tasks = self.git(bare, "mktree", input_text=f"040000 tree {pending}\tpending\n")
            tree_input += f"040000 tree {tasks}\ttasks\n"
        tree = self.git(bare, "mktree", input_text=tree_input)
        return self.git(
            bare, "commit-tree", tree, *(("-p", parent) if parent else ()), "-m", "isolated fixture"
        )

    def write_state(self) -> None:
        (self.root / "state.json").write_text(json.dumps(self.state), encoding="utf-8")

    def prepare_unrelated_worktree(self) -> None:
        """为普通队列准备真实、已绑定的隔离工作树。"""
        from backend.core.shared.models.agent_runner import IssueSummary
        from backend.core.use_cases.issue_workspace import bind_issue_workspace

        checkout = self.root / "beta"
        worktree = checkout / ".kc-worktrees/kc/example/beta/issue-3"
        self.git(checkout, "worktree", "add", str(worktree), "kc/example/beta/issue-3")
        (checkout / ".git/info/exclude").write_text(
            ".agent-runner/\n.kc-worktrees/\n", encoding="utf-8"
        )
        issue = IssueSummary(
            number=3,
            title="isolated",
            body="",
            labels=(),
            url="https://github.com/example/beta/issues/3",
        )
        bind_issue_workspace(checkout, issue, worktree, branch="kc/example/beta/issue-3")

    def invoke(self, *arguments: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [str(KC), "pr", "coordinate", *arguments, "--json"],
            cwd=self.root,
            env=self.environment,
            text=True,
            capture_output=True,
            timeout=30,
        )

    def invoke_recovery(self, *arguments: str) -> subprocess.CompletedProcess[str]:
        """模拟另一台机器：独立主目录和空的本机历史库。"""
        config = self.root / "recovery-config.toml"
        original = (self.root / "config.toml").read_text(encoding="utf-8")
        config.write_text(
            original.replace(str(self.root / "history.db"), str(self.root / "recovery-history.db")),
            encoding="utf-8",
        )
        environment = {
            **self.environment,
            "HOME": str(self.root / "recovery-home"),
            "USERPROFILE": str(self.root / "recovery-home"),
            "KEDACODE_CONFIG": str(config),
        }
        return subprocess.run(
            [str(KC), "pr", "coordinate", *arguments, "--json"],
            cwd=self.root,
            env=environment,
            text=True,
            capture_output=True,
            timeout=30,
        )

    def refs(self) -> dict[str, str]:
        return {
            name: self.git(self.root / f"{name}.git", "rev-parse", "refs/heads/main")
            for name in ("alpha", "beta", "gamma")
        }

    def calls(self, operation: str) -> list[dict]:
        path = self.root / "authority-requests.jsonl"
        if not path.exists():
            return []
        return [
            entry
            for line in path.read_text(encoding="utf-8").splitlines()
            if (entry := json.loads(line))["operation"] == operation
        ]

    def close(self) -> None:
        self.server.drop_release.set()
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=3)
