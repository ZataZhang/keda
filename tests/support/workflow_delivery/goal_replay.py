"""通过隔离的真实 kc 进程回放 PRD 目标偏离。"""

import io
import json
import os
import subprocess
import sys
import tarfile
import tempfile
from pathlib import Path

from goal_evidence import collect
from replay import HERE, ROOT, Forge, rv

OUT = ROOT / ".agent-runner/rv"
OUT.mkdir(exist_ok=True, parents=True)
tempfile.tempdir = str(OUT)
rv.ISSUE_NUMBER = 1
rv._RecoveryForgeHandler = Forge
original_git = rv._git


def seed(repo, *args):
    """在已有夹具初始化时放入场景对应的原始 PRD。"""
    if args[0] == "add":
        path = repo / rv.FIXTURE_PRD_PATH
        content = path.read_text(encoding="utf-8").replace("issues/73", "issues/1")
        if case in (
            "delete",
            "defer",
            "export",
            "contract",
            "handoff",
            "blocked",
            "stall",
            "old",
            "unknown",
            "takeover",
            "empty",
            "notes",
            "checked",
            "closeout",
            "approved",
        ):
            content = content.split("- [x]")[0] + "".join(
                f"- [ ] 本地导出 {index}，在线账号待确认\n" for index in range(10)
            )
            if case in ("checked", "closeout"):
                content += "\n### Human-Confirmed\n\n- [ ] 用户确认投递效果\n"
        elif case in ("doc", "batch", "repeated"):
            content = content.split("- [x]")[0] + "- [ ] README.md 写明文档交付完成\n"
        elif case == "legal":
            content += "- [~] runner-owned gate: 后续独立验收\n"
        if case == "unknown":
            args = tuple(arg for arg in args if arg != rv.FIXTURE_PRD_PATH)
        path.write_text(content, encoding="utf-8")
    return original_git(repo, *args)


rv._git = seed
for case in sys.argv[1:]:
    scene = rv._build_scene(case)
    print(case, scene.root, flush=True)
    env = scene.environment
    env.update(RV_CASE=case, PYTHONPATH=str(ROOT / "src"))
    if case == "old":
        archive = subprocess.check_output(["git", "archive", "39506e0b", "src"], cwd=ROOT)
        with tarfile.open(fileobj=io.BytesIO(archive)) as source:
            source.extractall(scene.root, filter="data")
        env["PYTHONPATH"] = str(scene.root / "src")
    if case == "approved":
        # 在替身远端导入授权修订，原 main 的十项责任保持不动。
        approved = (
            (scene.repository_path / rv.FIXTURE_PRD_PATH)
            .read_text(encoding="utf-8")
            .replace("[ ]", "[~]")
            .encode()
        )
        history = (
            (
                "commit refs/heads/kc/owner/repo/issue-1\ncommitter Owner <owner@example.invalid> 1700000000 +0000\n"
                "data 8\napproved\nfrom refs/heads/main\n"
                f"M 100644 inline {rv.FIXTURE_PRD_PATH}\ndata {len(approved)}\n"
            ).encode()
            + approved
            + b"\n\ndone\n"
        )
        subprocess.run(
            ["git", "fast-import", "--quiet"], cwd=scene.bare_remote_path, input=history, check=True
        )
        env.update(
            GIT_CONFIG_COUNT="1",
            GIT_CONFIG_KEY_0=f"url.{scene.bare_remote_path.as_uri()}.insteadOf",
            GIT_CONFIG_VALUE_0="https://github.com/owner/repo.git",
        )
        state = rv._load_scene_state(scene)
        sha = original_git(scene.bare_remote_path, "rev-parse", "refs/heads/kc/owner/repo/issue-1")
        state["issue"]["body"] += (
            f"\n<!-- kc:prd-publication version=1 state=published queue_ready=true branch=kc/owner/repo/issue-1 commit={sha} -->"
        )
        rv._save_scene_state(scene, state)
    if case in ("batch", "repeated"):
        state = rv._load_scene_state(scene)
        state["issue"]["labels"].append({"name": "source/prd"})
        rv._save_scene_state(scene, state)
    gh = scene.root / "bin/gh"
    gh.write_text(
        "#!" + sys.executable + "\n" + (HERE / "fixture_gh.py").read_text(encoding="utf-8"),
        encoding="utf-8",
    )
    config = Path(env["KEDACODE_CONFIG"])
    with config.open("a", encoding="utf-8") as handle:
        handle.write(
            f"\n[agent_runner.repositories.demo]\npath = {json.dumps(str(scene.repository_path))}\nenabled = true\n"
        )
    project = scene.repository_path / ".kedacode.toml"
    settings = (
        project.read_text(encoding="utf-8")
        .replace("rv-issue-457", "demo")
        .replace(
            "closeout_agent_enabled = false",
            "closeout_agent_enabled = true\nmax_recovery_attempts = 2\nrecovery_retry_delay_seconds = 0",
        )
    )
    if case in ("old", "export"):
        settings = settings.replace("attempts = 2", "attempts = 6")
    profile = settings[settings.index("[agent_runner.agents.codex.profiles.run]") :]
    project.write_text(
        settings
        + "\n"
        + profile.replace(".run]", ".generate]").replace(
            "read_only = false", "read_only = true\nread_only_enforced = true"
        ),
        encoding="utf-8",
    )
    (scene.root / "rv_agent.py").write_text(
        (HERE / "goal_executor.py").read_text(encoding="utf-8"), encoding="utf-8"
    )
    with (scene.root / "rv_verify.py").open("a", encoding="utf-8") as verify:
        verify.write("""
if Path("export.py").exists():
    import subprocess, sys
    result = subprocess.check_output([sys.executable, "export.py"], text=True)
    assert json.loads(result) == {"rows": [1,2]}
    (scene_root / "sample.json").write_text(result, encoding="utf-8")
""")
    if case == "resume":
        rv._set_control(scene, drop_pull_read_after_agent=True)
        first = subprocess.run(
            [scene.kc_command, "run", "--issue", "1", "--repo-id", "demo", "--progress"],
            env=env,
            cwd=scene.repository_path,
            capture_output=True,
            text=True,
            timeout=100,
            check=False,
        )
        (scene.root / "raw.log").write_text(first.stdout + first.stderr, encoding="utf-8")
        assert "recovery state=waiting" in first.stdout + first.stderr
        rv._set_control(scene, drop_pull_read_after_agent=False)
        # 原运行进程已经退出，仅让本地 forge 的租约时间过期。
        state = rv._load_scene_state(scene)
        claim = state["issue_comments"][0]
        claim["updated_at"] = claim["created_at"] = "2025-01-01T00:00:00+00:00"
        import re

        claim["body"] = re.sub(r"\d{4}-\d\d-\d\dT[0-9:.+]+", claim["updated_at"], claim["body"])
        rv._save_scene_state(scene, state)
        resumed = subprocess.run(
            [
                scene.kc_command,
                "recover",
                "--issue",
                "1",
                "--repo-id",
                "demo",
                "--branch",
                "kc/owner/repo/issue-1",
            ],
            env=env,
            cwd=scene.repository_path,
            capture_output=True,
            text=True,
            timeout=100,
            check=False,
        )
        with (scene.root / "raw.log").open("a", encoding="utf-8") as log:
            log.write(resumed.stdout + resumed.stderr)
        print(resumed.returncode, resumed.stdout[-600:], resumed.stderr[-300:])
        assert resumed.returncode == 0
        with (scene.root / "raw.log").open("a", encoding="utf-8") as log:
            subprocess.run(
                [scene.kc_command, "run", "--issue", "1", "--repo-id", "demo", "--progress"],
                env=env,
                cwd=scene.repository_path,
                stdout=log,
                stderr=subprocess.STDOUT,
                timeout=120,
                check=True,
            )
        assert len(scene.agent_log_path.read_text(encoding="utf-8").splitlines()) == 1
        assert len(rv._load_scene_state(scene)["pull_requests"]) == 1
        collect(case, scene.root, env)
        scene.server.shutdown()
        scene.server.server_close()
        continue
    with (scene.root / "raw.log").open("w", encoding="utf-8") as log:
        result = subprocess.run(
            [scene.kc_command, "run", "--issue", "1", "--repo-id", "demo", "--progress"],
            env=env,
            cwd=scene.repository_path,
            stdout=log,
            stderr=subprocess.STDOUT,
            timeout=160,
            check=False,
        )
    print(
        result.returncode, (scene.root / "raw.log").read_text(encoding="utf-8")[-400:], flush=True
    )
    if case in ("batch", "repeated"):
        prompts = [
            json.loads(line)
            for line in (scene.root / "requests.jsonl").read_text(encoding="utf-8").splitlines()
        ]
        assert any(
            "Repair GitHub" in prompt and "补齐入口示例" in prompt and "补齐退出说明" in prompt
            for prompt in prompts
        )
        assert any(
            prompt.startswith("只读核实交付物") and '"occurrences": 1' in prompt
            for prompt in prompts
        )
        import sqlite3
        from contextlib import closing

        with closing(
            sqlite3.connect(scene.database_path.as_uri() + "?mode=ro", uri=True)
        ) as database:
            outputs = [
                json.loads(row[0])
                for row in database.execute(
                    "SELECT outputs_json FROM workflow_node_executions WHERE node_id='prd' ORDER BY created_at"
                )
            ]
            last = database.execute(
                "SELECT outcome,error_summary FROM run_records ORDER BY id DESC LIMIT 1"
            ).fetchone()
        assert len(outputs[0]["finding_ids"]) == 2
        if case == "batch":
            assert result.returncode == 0 and len(rv._load_scene_state(scene)["pull_requests"]) == 1
            assert outputs[-1]["resolved_ids"] == outputs[0]["finding_ids"]
        else:
            assert result.returncode != 0 and last[0] == "failed"
            assert outputs[1]["repeated_ids"] == outputs[0]["finding_ids"]
            forge = rv._load_scene_state(scene)
            assert "最新入口仍缺验证" in last[1] and "旧的排查目标" not in last[1].splitlines()[0]
            assert "最新入口仍缺验证" in forge["issue_comments"][-1]["body"]
            (draft,) = forge["pull_requests"]
            assert draft["draft"] and not draft.get("merged")
            assert all(not step["review_passed"] for step in outputs)
    else:
        collect(case, scene.root, env)
    if case == "handoff" and os.getenv("RV_CONSOLE"):
        subprocess.run(
            [scene.kc_command, "console", "--port", os.environ["RV_CONSOLE"], "--no-browser"],
            cwd=scene.repository_path,
            env=env,
            check=False,
        )
    scene.server.shutdown()
    scene.server.server_close()
