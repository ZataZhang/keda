#!/usr/bin/env python3
"""准备 RV-3 的隔离运行现场，不触碰用户仓库或常用 HOME。"""

from __future__ import annotations

import importlib.util
import json
import os
import re
import shutil
import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parents[4]
EVIDENCE = Path(__file__).resolve().parents[1]
SCENE_ROOT = Path("/private/tmp/kc-issue-510-rv3-scene")
FLOW_PATH = EVIDENCE / "scripts" / "rv2_loop_flow.py"


def load_flow_module():
    """加载已通过真实 CLI 运行的 loop fixture helper。"""
    spec = importlib.util.spec_from_file_location("rv2_loop_flow", FLOW_PATH)
    if spec is None or spec.loader is None:
        raise RuntimeError("RV-2 real CLI scenario helper is unavailable.")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def main() -> int:
    """创建同 loop 两轮真实交接与隔离数据库，供 UI oracle 后续操作。"""
    flow = load_flow_module()
    if SCENE_ROOT.exists():
        shutil.rmtree(SCENE_ROOT)
    SCENE_ROOT.mkdir(parents=True)
    scene_root = SCENE_ROOT / "scene"
    env = os.environ.copy()
    scene = flow.prepare_scene(
        temp_root=scene_root,
        project=ROOT,
        env=env,
        baseline=False,
    )
    turns = flow.run_two_turn_scenario(
        uv=shutil.which("uv") or "uv",
        project=ROOT,
        scene=scene,
        suffix="rv3",
    )
    metadata = {
        "loop_id": flow.LOOP_ID,
        "repo_id": flow.REPO_ID,
        "repo_path": str(scene["repo"]),
        "linked_worktree": turns["first_worktree"],
        "home": str(scene["home"]),
        "config_path": str(scene["config_path"]),
        "database_path": str(Path(scene["state_home"]) / "console.db"),
        "github_state_path": str(scene["state_path"]),
        "agent_log_path": str(scene["agent_log"]),
        "agent_bin_path": str(Path(scene["fake_bin"]) / "codex"),
        "agent_mode_path": str(SCENE_ROOT / "agent-mode.txt"),
        "loop_recipe_path": str(Path(scene["home"]) / "rv3-recipe.md"),
        "issue_numbers": [turns["first_issue"], turns["second_issue"]],
        "issue_mutex": turns["open_mutex"],
        "second_prompt_has_memory": "Loop memory (fixed at run start; local scope):" in turns["second_prompt"],
    }
    config_path = Path(metadata["config_path"])
    config_text = config_path.read_text(encoding="utf-8")
    uv = shutil.which("uv") or "uv"
    runner_command = json.dumps([uv, "run", "--project", str(ROOT), "python", "-m", "backend.api.cli"])
    config_text, replacements = re.subn(
        r"(?m)^runner_command\s*=\s*.*$",
        f"runner_command = {runner_command}",
        config_text,
        count=1,
    )
    if replacements != 1:
        raise RuntimeError("Could not configure the isolated process supervisor runner command.")
    config_path.write_text(config_text, encoding="utf-8")
    write_agent_fixture(
        agent_path=Path(metadata["agent_bin_path"]),
        agent_log=Path(metadata["agent_log_path"]),
        mode_path=Path(metadata["agent_mode_path"]),
    )
    metadata_path = SCENE_ROOT / "metadata.json"
    metadata_path.write_text(json.dumps(metadata, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"result": "PASS", "metadata_path": str(metadata_path), **metadata}, ensure_ascii=False, indent=2))
    return 0


def write_agent_fixture(*, agent_path: Path, agent_log: Path, mode_path: Path) -> None:
    """Install a controllable model-boundary executable for actual CLI runs."""
    script = f'''#!/usr/bin/env python3
import json, re, subprocess, sys
from pathlib import Path
args = sys.argv[1:]
cwd = Path(args[args.index("--cd") + 1]) if "--cd" in args else Path.cwd()
prompt = args[-1] if args else ""
memory_learning = "整理同一 loop 的已观察事实" in prompt
content_generation = "--sandbox" in args and "read-only" in args
log_path = Path({str(agent_log)!r})
mode_path = Path({str(mode_path)!r})
event_ids = re.findall(r'"event_id"\\s*:\\s*"([^"]+)"', prompt)
deleted_text = "每轮开始前读取本轮关联的最新状态。"
with log_path.open("a", encoding="utf-8") as log_file:
    log_file.write(json.dumps({{"cwd": str(cwd), "profile": "learning" if memory_learning else ("generate" if content_generation else "run"), "prompt": prompt, "event_ids": event_ids, "deleted_text_present": deleted_text in prompt}}, ensure_ascii=False) + "\\n")
if memory_learning:
    (cwd / "rv3-learning-write-probe.txt").write_text("isolated temporary cwd", encoding="utf-8")
    mode = mode_path.read_text(encoding="utf-8").strip() if mode_path.is_file() else "new"
    if mode == "fail":
        print("injected isolated learning failure", file=sys.stderr)
        raise SystemExit(1)
    entry_text = (
        deleted_text
        if mode in ("replay", "delete-candidate")
        else "每次恢复前确认任务仍开放且关联本轮。"
    )
    payload = {{"summary": "每轮按真实发布状态复核。", "entries": [{{"text": entry_text, "source_event_ids": event_ids[-1:]}}]}}
    print(json.dumps({{"type": "item.completed", "item": {{"type": "agent_message", "text": json.dumps(payload, ensure_ascii=False)}}}}))
    print(json.dumps({{"type": "turn.completed"}}))
    raise SystemExit(0)
if content_generation:
    print(json.dumps({{"title": "Isolated loop fixture", "body": "## Requirement\\n\\nCreate a deterministic fixture article."}}))
    raise SystemExit(0)
article_path = cwd / "article.md"
article_path.write_text("# Isolated loop result\\n\\nThe fixture created this file in the runner worktree.\\n", encoding="utf-8")
subprocess.run(["git", "add", "article.md"], cwd=cwd, check=True)
subprocess.run(["git", "commit", "-m", "docs: record isolated loop result"], cwd=cwd, check=True, capture_output=True, text=True)
print(json.dumps({{"type": "item.completed", "item": {{"type": "agent_message", "text": "Committed isolated loop result without a memory note."}}}}))
print(json.dumps({{"type": "turn.completed"}}))
'''
    agent_path.write_text(script, encoding="utf-8")
    agent_path.chmod(0o755)
    Path(mode_path).unlink(missing_ok=True)


if __name__ == "__main__":
    raise SystemExit(main())
