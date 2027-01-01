"""只验证实际 CLI 的只读预览；这不是 rv-1 全链路验收。"""

import json
import os
import subprocess
import sys
import tempfile
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]
KC = ROOT / ".venv" / "bin" / "kc"

GH_FIXTURE = r'''#!__PYTHON__
import json, os, subprocess, sys, time
from pathlib import Path

root = Path(os.environ["COORDINATED_FIXTURE"])
args = sys.argv[1:]
with (root / "requests.jsonl").open("a", encoding="utf-8") as stream:
    stream.write(json.dumps(args) + "\n")
if "--hostname" not in args or args[args.index("--hostname") + 1] != "github.com":
    print("hostname was not pinned to github.com", file=sys.stderr); sys.exit(96)
host_index = args.index("--hostname")
args = args[:host_index] + args[host_index + 2:]
if args == ["api", "rate_limit"]:
    print(json.dumps({"resources": {"core": {"limit": 5000, "remaining": 4999, "reset": int(time.time()) + 3600}}})); sys.exit(0)
if args == ["api", "--include", "--silent", "user"]:
    print("HTTP/1.1 200 OK\nx-ratelimit-resource: core\nx-ratelimit-limit: 5000\nx-ratelimit-remaining: 4999\nx-ratelimit-reset: " + str(int(time.time()) + 3600) + "\n"); sys.exit(0)
if args == ["api", "user"]:
    print(json.dumps({"login": "fixture"})); sys.exit(0)
if args == ["api", "graphql", "--input", "-"]:
    from backend.infrastructure.github_delivery import _QUERY
    payload = json.load(sys.stdin)
    variables = payload.get("variables", {})
    if payload.get("query") != _QUERY or variables != {"id": "example/alpha", "number": 17, "tag": "", "ref": "refs/tags/", "published": False, "tagged": False}:
        print("unexpected GraphQL query or variables", file=sys.stderr); sys.exit(95)
    current = json.loads((root / "state.json").read_text(encoding="utf-8"))["alpha"]
    base = subprocess.check_output(["git", "--git-dir", str(root / "alpha.git"), "rev-parse", "refs/heads/main"], text=True).strip()
    merged = current.get("delivery_merged", False)
    accepted = current.get("delivery_accepted", False)
    merge = {"number": 17, "merged": merged, "state": "MERGED" if merged else "OPEN", "mergedAt": "2026-01-01T00:00:00Z", "baseRefName": "main", "baseRepository": {"id": "example/alpha"}, "mergeCommit": {"oid": base}}
    comment = {"author": {"id": "fixture-reviewer"}, "body": ("/kc-accept " if accepted else "/kc-revoke ") + base, "createdAt": "2026-01-02T00:00:00Z", "lastEditedAt": None}
    issue = {"number": 17, "body": "", "closed": merged, "closedAt": "2026-01-01T00:00:00Z", "stateReason": "COMPLETED", "closedByPullRequestsReferences": {"pageInfo": {"hasNextPage": False}, "nodes": [merge]}, "comments": {"pageInfo": {"hasPreviousPage": False}, "nodes": [comment]}}
    node = {"id": "example/alpha", "nameWithOwner": "example/alpha", "visibility": "PUBLIC", "viewerPermission": "READ", "issue": issue}
    print(json.dumps({"data": {"node": node}})); sys.exit(0)
if len(args) < 2 or args[0] != "api" or ("-X" in args and args[args.index("-X") + 1] != "GET"):
    print("unexpected or non-GET gh command: " + repr(args), file=sys.stderr); sys.exit(97)
endpoint = next((v for v in args[1:] if v.startswith("repos/")), "")
parts = endpoint.split("/")
if len(parts) < 3 or parts[1] != "example" or parts[2] not in ("alpha", "beta", "gamma"):
    print("unexpected endpoint: " + endpoint, file=sys.stderr); sys.exit(98)
name = parts[2]
slug = "example/" + name
state = json.loads((root / "state.json").read_text(encoding="utf-8"))[name]
bare = root / (name + ".git")
def ref(branch):
    return subprocess.check_output(["git", "--git-dir", str(bare), "rev-parse", "refs/heads/" + branch], text=True).strip()
head, base = ref("topic"), ref("main")
merged = state.get("derive_merge_from_refs", False) and subprocess.run(["git", "--git-dir", str(bare), "merge-base", "--is-ancestor", head, base]).returncode == 0
if len(parts) == 3:
    response = {"full_name": slug, "node_id": slug, "permissions": {"push": state["push"]}, "allow_squash_merge": True}
elif parts[3:] == ["pulls", "2"]:
    response = {"number": 2, "html_url": "https://github.com/" + slug + "/pull/2", "body": "", "state": "closed" if merged else "open", "merged": merged, "merge_commit_sha": head if merged else None, "draft": False, "mergeable": True, "mergeable_state": "clean", "auto_merge": None, "changed_files": len(state.get("files", [{"filename": "fixture.txt", "status": "modified"}])), "head": {"ref": "topic", "sha": head}, "base": {"ref": "main", "sha": base, "repo": {"node_id": slug}}}
elif parts[3:] == ["pulls", "2", "files"]:
    response = [state.get("files", [{"filename": "fixture.txt", "status": "modified"}])]
elif parts[3:] == ["issues", "1"]:
    response = {"number": 1, "title": "isolated", "html_url": "https://github.com/" + slug + "/issues/1", "body": state.get("issue_body", ""), "state": "open", "labels": [{"name": "agent/automated-review-passed"}, {"name": "auto-merge"}]}
elif parts[3:] == ["issues", "1", "comments"]:
    response = [[{"id": 1, "body": "PR Branch: `topic`", "user": {"login": "fixture"}}, {"id": 2, "body": "PR Branch: `untrusted`", "user": {"login": "outsider"}}]]
elif parts[3:] == ["collaborators", "outsider", "permission"]:
    response = {"permission": "read", "role_name": "read", "user": {"permissions": {}}}
elif parts[3:] == ["commits", head, "check-runs"]:
    response = [{"check_runs": [{"name": "ci", "status": "completed", "conclusion": "success"}]}]
elif parts[3:] == ["commits", head, "status"]:
    response = {"statuses": []}
else:
    print("unexpected endpoint: " + endpoint, file=sys.stderr); sys.exit(99)
print(json.dumps(response))
'''


def git(*args: str, cwd: Path, standard_input: str | None = None) -> str:
    return subprocess.run(
        ["git", *args], cwd=cwd, input=standard_input, check=True, capture_output=True, text=True
    ).stdout.strip()


def create_object_commit(bare: Path, content: str, parent: str | None = None) -> str:
    """在隔离的 bare 仓库创建对象，不创建或修改 Git index。"""
    blob = git("hash-object", "-w", "--stdin", cwd=bare, standard_input=content)
    tree = git("mktree", cwd=bare, standard_input=f"100644 blob {blob}\tfixture.txt\n")
    parent_args = ("-p", parent) if parent else ()
    return git("commit-tree", tree, *parent_args, "-m", "isolated fixture", cwd=bare)


def main() -> None:
    with tempfile.TemporaryDirectory(prefix="kc-coordinated-preview-") as temporary:
        scene = Path(temporary)
        bin_dir = scene / "bin"
        bin_dir.mkdir()
        gh = bin_dir / "gh"
        gh.write_text(GH_FIXTURE.replace("__PYTHON__", sys.executable), encoding="utf-8")
        gh.chmod(0o755)
        names = ("alpha", "beta", "gamma")
        registry = ["[agent_runner.console]", f"history_db_path = {json.dumps(str(scene / 'history.db'))}"]
        state = {}
        for name in names:
            bare = scene / f"{name}.git"
            worktree = scene / name
            git("init", "--bare", str(bare), cwd=scene)
            git("init", str(worktree), cwd=scene)
            git("config", "user.email", "fixture@example.invalid", cwd=bare)
            git("config", "user.name", "Fixture", cwd=bare)
            base_sha = create_object_commit(bare, "base\n")
            head_sha = create_object_commit(bare, f"{name}\n", base_sha)
            git("update-ref", "refs/heads/main", base_sha, cwd=bare)
            git("update-ref", "refs/heads/topic", head_sha, cwd=bare)
            (worktree / ".git" / "objects" / "info" / "alternates").write_text(
                str(bare / "objects") + "\n", encoding="utf-8"
            )
            git("update-ref", "refs/heads/main", base_sha, cwd=worktree)
            git("symbolic-ref", "HEAD", "refs/heads/main", cwd=worktree)
            git("remote", "add", "origin", str(bare), cwd=worktree)
            (worktree / ".kedacode.toml").write_text(
                f'[agent_runner.repository]\nid = "{name}"\ngithub_repo = "example/{name}"\n',
                encoding="utf-8",
            )
            registry.extend([f"[agent_runner.repositories.{name}]", f"path = {json.dumps(str(worktree))}", "enabled = true"])
            state[name] = {"push": name != "beta"}
        config = scene / "config.toml"
        config.write_text("\n".join(registry) + "\n", encoding="utf-8")
        state_file = scene / "state.json"
        state["gamma"]["issue_body"] = '<!-- kc:depends-on https://github.com/example/alpha/issues/1 mode="stack" -->'
        state["alpha"]["issue_body"] = '<!-- kc:depends-on https://github.com/example/gamma/issues/1 -->'
        state_file.write_text(json.dumps(state), encoding="utf-8")
        plan = scene / "plan.json"
        plan.write_text(json.dumps({"members": [{"repo_id": n, "issue": 1, "pr": 2, "base": "main"} for n in names], "compatibility": "fixture operator statement"}), encoding="utf-8")
        environment = os.environ.copy()
        for key in tuple(environment):
            if key.startswith(("GH_", "GITHUB_", "KEDACODE_")):
                environment.pop(key, None)
        environment.update({"HOME": str(scene / "home"), "KEDACODE_CONFIG": str(config), "COORDINATED_FIXTURE": str(scene), "PYTHONPATH": str(ROOT / "src"), "PATH": str(bin_dir) + os.pathsep + os.environ["PATH"], "LOG_LEVEL": "WARNING", "GH_HOST": "other.invalid"})
        hook_marker = scene / "hook-ran"
        hook = scene / "gamma.git" / "hooks" / "reference-transaction"
        hook.write_text(f"#!{sys.executable}\nfrom pathlib import Path\nPath({str(hook_marker)!r}).write_text('ran', encoding='utf-8')\n", encoding="utf-8")
        hook.chmod(0o755)

        def invoke(*arguments: str) -> subprocess.CompletedProcess[str]:
            return subprocess.run([str(KC), "pr", "coordinate", *arguments], cwd=scene, env=environment, capture_output=True, text=True, timeout=30)

        def preview(*extra: str) -> dict:
            invocation = invoke("plan", "--file", str(plan), *extra, "--json")
            if invocation.returncode:
                raise RuntimeError(f"CLI failed: {invocation.stderr}")
            return json.loads(invocation.stdout)

        def refs() -> dict:
            return {name: git("show-ref", cwd=scene / f"{name}.git") for name in names}

        before = refs()
        denied = preview()
        assert "GitHub repository write role is absent or unknown" in denied["members"][1]["blockers"], (denied, (scene / "requests.jsonl").read_text(encoding="utf-8").splitlines()[-15:])
        assert "cross-repository dependency and final source are not verified in this preview" in denied["members"][2]["blockers"]
        assert "dependency cycle detected among plan members: alpha, gamma" in denied["group_blockers"]
        assert "plan order places alpha before its dependency gamma" in denied["group_blockers"]
        assert "plan member gamma depends on member alpha; split the hard dependency" in denied["group_blockers"]
        assert all("Issue's recorded PR branch does not match the selected PR" not in member["blockers"] for member in denied["members"])
        assert not hook_marker.exists()
        for member in denied["members"]:
            assert not any("could not be established" in reason or "inspection failed" in reason for reason in member["blockers"]), member
        assert refs() == before
        state["beta"]["push"] = True
        state["alpha"]["issue_body"] = ""
        state_file.write_text(json.dumps(state), encoding="utf-8")
        allowed = preview()
        assert "GitHub repository write role is absent or unknown" not in allowed["members"][1]["blockers"]
        assert not any("dependency cycle detected" in blocker for blocker in allowed["group_blockers"])
        assert "plan member gamma depends on member alpha; split the hard dependency" in allowed["group_blockers"]
        assert not allowed["execution_ready"]
        assert refs() == before

        state["beta"]["files"] = [{"filename": ".env", "status": "modified"}]
        state_file.write_text(json.dumps(state), encoding="utf-8")
        forbidden = preview()
        assert forbidden["members"][1]["forbidden_path_check"] == "blocked"
        assert "PR diff includes forbidden paths (1): '.env'" in forbidden["members"][1]["blockers"]
        state["beta"].pop("files")
        state_file.write_text(json.dumps(state), encoding="utf-8")

        saved = preview("--save")
        assert saved["members"][1]["forbidden_path_check"] == "clear"
        draft_id = saved["draft_id"]
        assert len(draft_id) == 32 and saved["execution_ready"] is False
        calls_before_status = len((scene / "requests.jsonl").read_text(encoding="utf-8").splitlines())
        status = invoke("status", "--id", draft_id, "--json")
        assert status.returncode == 0, status.stderr
        historical = json.loads(status.stdout)
        assert historical["state"] == "draft" and historical["preview"]["digest"] == saved["digest"]
        assert historical["approved"] is False and historical["refresh_attempted"] is False
        assert len((scene / "requests.jsonl").read_text(encoding="utf-8").splitlines()) == calls_before_status

        bare_gamma = scene / "gamma.git"
        gamma_head = git("rev-parse", "refs/heads/topic", cwd=bare_gamma)
        changed_head = create_object_commit(bare_gamma, "changed candidate\n", gamma_head)
        git("update-ref", "refs/heads/topic", changed_head, gamma_head, cwd=bare_gamma)
        assert hook_marker.exists(), "negative control: the Git reference hook did not execute"
        hook_marker.unlink(missing_ok=True)
        after_change = refs()
        changed = preview()
        assert changed["digest"] != allowed["digest"]
        assert changed["members"][2]["head"] != allowed["members"][2]["head"]
        assert refs() == after_change
        assert not hook_marker.exists(), "preview unexpectedly triggered a Git reference hook"

        state["beta"]["push"] = False
        state_file.write_text(json.dumps(state), encoding="utf-8")
        refreshed = invoke("status", "--id", draft_id, "--refresh", "--json")
        assert refreshed.returncode == 0, refreshed.stderr
        comparison_result = json.loads(refreshed.stdout)
        assert comparison_result["refresh_attempted"] is True
        assert comparison_result["comparison"]["tracked_fields_changed"] is True
        member_changes = {change["repo_id"]: change for change in comparison_result["comparison"]["members"]}
        assert "head" in member_changes["gamma"]["changed_fields"]
        assert "GitHub repository write role is absent or unknown" in member_changes["beta"]["blockers_added"]
        assert comparison_result["preview"]["members"][2]["head"] == saved["members"][2]["head"]
        assert comparison_result["current_preview"]["members"][2]["head"] == changed_head
        assert refs() == after_change and not hook_marker.exists()

        calls_before_cancel = len((scene / "requests.jsonl").read_text(encoding="utf-8").splitlines())
        for _ in range(2):
            cancelled = invoke("cancel", "--id", draft_id, "--json")
            assert cancelled.returncode == 0, cancelled.stderr
            cancelled_result = json.loads(cancelled.stdout)
            assert cancelled_result["state"] == "cancelled"
            assert [event["action"] for event in cancelled_result["events"]] == ["created", "cancelled"]
            assert cancelled_result["preview"]["members"][2]["head"] == saved["members"][2]["head"]
        unknown = invoke("status", "--id", "f" * 32, "--json")
        assert unknown.returncode == 3, (unknown.returncode, unknown.stderr)
        assert len((scene / "requests.jsonl").read_text(encoding="utf-8").splitlines()) == calls_before_cancel
        assert refs() == after_change and not hook_marker.exists()

        source_policy = scene / "delivery-sources.toml"
        source_text = '[[sources]]\nconsumer = "beta"\nrepo_id = "alpha"\nslug = "example/alpha"\nnode_id = "example/alpha"\nbase = "main"\nreviewers = ["fixture-reviewer"]\n'
        source_policy.write_text(source_text, encoding="utf-8")
        state["beta"]["issue_body"] = '<!-- kc:depends-on https://github.com/example/alpha/issues/17 condition=accepted -->'
        state["alpha"]["delivery_merged"] = False
        state["alpha"]["delivery_accepted"] = False
        state_file.write_text(json.dumps(state), encoding="utf-8")
        waiting = preview()
        assert waiting["members"][1]["cross_repository_source"] == "unknown"
        state["alpha"]["delivery_merged"] = True
        state_file.write_text(json.dumps(state), encoding="utf-8")
        unapproved = preview()
        assert unapproved["members"][1]["cross_repository_source"] == "unknown"
        state["alpha"]["delivery_accepted"] = True
        state_file.write_text(json.dumps(state), encoding="utf-8")
        verified = preview()
        assert verified["members"][1]["cross_repository_source"] == "verified", verified["members"][1]
        assert "cross-repository dependency and final source are not verified in this preview" not in verified["members"][1]["blockers"]
        assert verified["execution_ready"] is False
        source_policy.unlink()
        prior_requests = len((scene / "requests.jsonl").read_text(encoding="utf-8").splitlines())
        revoked = preview()
        assert revoked["members"][1]["cross_repository_source"] == "unknown"
        recent = [json.loads(line) for line in (scene / "requests.jsonl").read_text(encoding="utf-8").splitlines()[prior_requests:]]
        assert not any("graphql" in call for call in recent)
        assert refs() == after_change and not hook_marker.exists()

        state["beta"]["derive_merge_from_refs"] = True
        state_file.write_text(json.dumps(state), encoding="utf-8")
        before_external = refs()
        beta_bare = scene / "beta.git"
        beta_old_base = git("rev-parse", "refs/heads/main", cwd=beta_bare)
        beta_head = git("rev-parse", "refs/heads/topic", cwd=beta_bare)
        git("update-ref", "refs/heads/main", beta_head, beta_old_base, cwd=beta_bare)
        after_external = refs()
        assert after_external["alpha"] == before_external["alpha"]
        assert after_external["gamma"] == before_external["gamma"]
        observed = invoke("status", "--id", draft_id, "--refresh", "--json")
        assert observed.returncode == 0, observed.stderr
        observed_result = json.loads(observed.stdout)
        beta_observation = observed_result["current_preview"]["members"][1]["remote_observation"]
        assert beta_observation == {"state": "merged", "target_branch": "main", "merge_sha": beta_head, "attribution": "unverified"}
        assert observed_result["preview"]["members"][1]["remote_observation"]["state"] == "open"
        assert observed_result["approved"] is False and observed_result["state"] == "cancelled"
        assert refs() == after_external and not hook_marker.exists()
        human_status = invoke("status", "--id", draft_id, "--refresh")
        assert human_status.returncode == 0, human_status.stderr
        assert "attribution unverified" in human_status.stdout and beta_head in human_status.stdout
        assert refs() == after_external
        after_change = after_external
        alpha = scene / "alpha"
        (alpha / ".kedacode.toml").unlink()
        git("remote", "set-url", "origin", "https://gitlab.invalid/org/private.git", cwd=alpha)
        previous_requests = len((scene / "requests.jsonl").read_text(encoding="utf-8").splitlines())
        unbound = preview()
        assert unbound["members"][0]["blockers"] == ["explicit GitHub repository identity is missing"]
        requests = [json.loads(line) for line in (scene / "requests.jsonl").read_text(encoding="utf-8").splitlines()]
        assert not any("repos/example/alpha" in " ".join(args) or "repos/org/private" in " ".join(args) for args in requests[previous_requests:])
        assert refs() == after_change
        assert all(
            args == ["api", "graphql", "--hostname", "github.com", "--input", "-"]
            or (
                args[0] == "api"
                and args[-2:] == ["--hostname", "github.com"]
                and "graphql" not in args
                and (
                    args[1:3] == ["-X", "GET"]
                    or args[1:-2] in (["rate_limit"], ["--include", "--silent", "user"], ["user"])
                    or (len(args) == 4 and args[1].startswith("repos/") and args[1].endswith("/permission"))
                )
            )
            for args in requests
        )
        print("Preview-only smoke: missing beta role reported; restoring it removed that blocker.")
        print("All three bare remote refs unchanged by each preview; all gh fixture calls were read-only.")
        print("Changing gamma's real topic ref changed its observed head and digest.")
        print("An injected alpha/gamma dependency cycle and wrong order were reported; removing the cycle cleared that blocker while the remaining hard dependency stayed blocked.")
        print("An untrusted later comment was ignored; hostile GH_HOST was overridden. Cross-repo dependency remained unverified and its preview ran no Git hook (the hook fired in the negative control).")
        print("A registered checkout whose only remote was non-GitHub was rejected before querying either repository.")
        print("Explicit save, independent status, repeated cancel, and missing-id negative control succeeded without remote requests; the original candidate snapshot and cancellation history remained visible.")
        print("Explicit read-only status refresh identified the changed gamma head and revoked beta role; the original stored snapshot and all remote refs stayed unchanged.")
        print("A forbidden beta path blocked the read-only preview; restoring an allowed path cleared that observation while the final scan stayed required.")
        print("An authorized via-main source was verified only after the isolated source was merged and its trusted acceptance appeared; revoking the local source binding blocked it without another GraphQL request.")
        print("A separate real bare-ref update made beta's topic reachable from main; fresh status showed its actual commit and unverified attribution without claiming the draft executed it.")
        print(f"Read-only gh requests: {len(requests)}; authorization/execute/recovery were not exercised.")
        print("Read-only operation counts:", dict(Counter(" ".join(args[:3]) for args in requests)))


if __name__ == "__main__":
    main()
