import json
from pathlib import Path
import subprocess
import sys

sys.path.insert(0, str(next(Path("tasks/evidence").glob("*agent-interruption-recovery/scripts"))))
import rv_harness
from run_recovery_rv import _run_kc, _wait_until

scene = rv_harness._build_scene("workflow-security-review-ui")


def kc(args):
    command = _run_kc(scene, [*args, "--repo", str(scene.repository_path), "--json"])
    assert command.returncode == 0, (args, command.stdout[-3000:], command.stderr[-2000:])
    return json.loads(command.stdout)


try:
    stub = scene.root / "rv_agent.py"
    source = stub.read_text(encoding="utf-8")
    source = source.replace(
        "worktree_path = Path.cwd()",
        """
if "节点角色：security_review" in prompt_text:
    print("KC_RESULT: approved")
    sys.exit(0)
worktree_path = Path.cwd()
""",
    )
    stub.write_text(source, encoding="utf-8")
    repo_config_path = scene.repository_path / ".kedacode.toml"
    with repo_config_path.open("a", encoding="utf-8") as config:
        config.write("\n[agent_runner.agents.codex.profiles.deliberate]\n")
        config.write(f"args = [{json.dumps(str(stub))}]\n")
        config.write(
            'prompt_delivery = "stdin"\noutput_protocol = "plain"\ntail_args = []\nread_only = true\n'
        )
        config.write(
            '\n[agent_runner.presets.security-rv]\nagent = "codex"\nmodel = "fixture-security-model"\nreasoning_effort = "high"\n'
        )

    repo_config = repo_config_path.read_text(encoding="utf-8")
    repo_config = repo_config.replace(
        'label = "agent/codex"',
        'label = "agent/codex"\nmodel_args = ["--model", "{model}"]\nreasoning_effort_args = ["--effort", "{effort}"]',
        1,
    )
    repo_config_path.write_text(repo_config, encoding="utf-8")
    state = rv_harness._load_scene_state(scene)
    state["issue"]["body"] = "Test a real workflow security review node."
    rv_harness._save_scene_state(scene, state)
    workflow_id = "secure-delivery-rv"
    initial = kc(["workflow", "create", workflow_id, "--from", "delivery"])["definition"]
    node = {
        "id": "security-review",
        "name": "安全评审",
        "kind": "agent",
        "capability": "agent.lifecycle",
        "inputs": {"issue_number": {"source": "trigger"}},
        "parameters": {
            "role": "security_review",
            "preset": "security-rv",
            "instructions": "检查工作流安全边界",
        },
    }
    spec_path = scene.root / "security-node.json"
    spec_path.write_text(json.dumps(node, ensure_ascii=False), encoding="utf-8")
    edited = kc(
        [
            "workflow",
            "node",
            "add",
            workflow_id,
            "--spec",
            str(spec_path),
            "--expected-revision",
            initial["revision"],
        ]
    )["definition"]
    assert edited["revision"] != initial["revision"]
    edited["nodes"] = [
        item for item in edited["nodes"] if item["id"] in {"claim", "security-review"}
    ]
    edited["edges"] = [{"source": "claim", "on_result": "claimed", "target": "security-review"}]
    definition_path = scene.root / "flow.json"
    definition_path.write_text(json.dumps(edited, ensure_ascii=False), encoding="utf-8")
    final = kc(
        [
            "workflow",
            "apply",
            "--file",
            str(definition_path),
            "--expected-revision",
            edited["revision"],
        ]
    )["definition"]
    run = kc(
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
    assert run["run"]["state"] == "succeeded"
    assert run["run"]["revision"] == final["revision"]
    reviewed = next(item for item in run["executions"] if item["node_id"] == "security-review")
    proof = next(
        item for item in run["attempts"] if item["execution_id"] == reviewed["execution_id"]
    )
    assert reviewed["result"] == "approved"
    assert proof["effective_agent_config"]["role"] == "security_review"
    invocation_rows = scene.agent_log_path.read_text(encoding="utf-8").splitlines()
    assert len(invocation_rows) == 1
    invocation_argv = json.loads(invocation_rows[0])["argv"]
    assert invocation_argv == [
        "--model",
        "fixture-security-model",
        "--effort",
        "high",
    ], invocation_argv
    assert proof["effective_agent_config"]["model"] == "fixture-security-model"
    facts = {
        "run_id": run["run"]["run_id"],
        "workflow_id": workflow_id,
        "revision": final["revision"],
        "agent": proof["effective_agent_config"],
    }
    print(json.dumps(facts, ensure_ascii=False), flush=True)
    with Path("/browser-fixture/phase.json").open("w", encoding="utf-8") as artifact:
        json.dump(facts, artifact, ensure_ascii=False)
    env = {**scene.environment, "HOST": "0.0.0.0", "PORT": "8000"}
    server = subprocess.Popen(
        [sys.executable, "-m", "backend.main"], cwd=scene.repository_path, env=env
    )
    try:
        _wait_until(
            lambda: Path("/browser-fixture/captured").exists(),
            description="workflow security review page capture",
            timeout_seconds=480,
        )
    finally:
        server.terminate()
        server.wait(timeout=10)
finally:
    scene.close()
