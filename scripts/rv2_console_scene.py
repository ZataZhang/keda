#!/usr/bin/env python3
"""为 RV-2 生产 Console 页准备可保留的本机隔离场景。"""

from __future__ import annotations

import importlib.util
import json
import os
import shutil
import sys
from pathlib import Path


WORKTREE = Path(__file__).resolve().parents[4]
EVIDENCE = Path(__file__).resolve().parents[1]
SCENE_ROOT = Path("/private/tmp/kc-issue-510-rv2-console-scene")
FLOW_PATH = EVIDENCE / "scripts" / "rv2_loop_flow.py"


def load_flow_module():
    """加载已经执行验证的 RV-2 真实 CLI 场景实现。"""
    spec = importlib.util.spec_from_file_location("rv2_loop_flow", FLOW_PATH)
    if spec is None or spec.loader is None:
        raise RuntimeError("Could not load the RV-2 scenario helper.")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def main() -> int:
    """创建双轮真实 loop 运行并保留隔离环境供生产 UI 使用。"""
    flow = load_flow_module()
    if SCENE_ROOT.exists():
        shutil.rmtree(SCENE_ROOT)
    SCENE_ROOT.mkdir(parents=True)
    environment = os.environ.copy()
    scene = flow.prepare_scene(
        temp_root=SCENE_ROOT / "scene",
        project=WORKTREE,
        env=environment,
        baseline=False,
    )
    result = flow.run_two_turn_scenario(
        uv=shutil.which("uv") or "uv",
        project=WORKTREE,
        scene=scene,
        suffix="console",
    )
    report = {
        "result": "PASS",
        "validation_layer": "真实 kc CLI、真实 Git linked worktree、隔离 SQLite 与生产 Next.js/FastAPI Console 页面；仅 GitHub 与 Agent 边界使用本机 fixture",
        "loop_id": flow.LOOP_ID,
        "repo_id": flow.REPO_ID,
        "repo_path": str(scene["repo"]),
        "linked_worktree": result["first_worktree"],
        "home": str(scene["home"]),
        "config_path": str(scene["config_path"]),
        "console_database": str(Path(scene["state_home"]) / "console.db"),
        "issue_numbers": [result["first_issue"], result["second_issue"]],
        "open_issue_pause": result["open_mutex"],
        "second_prompt_has_memory": "Loop memory (fixed at run start; local scope):" in result["second_prompt"],
    }
    evidence_path = EVIDENCE / "rv-2-console-setup.txt"
    evidence_path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
