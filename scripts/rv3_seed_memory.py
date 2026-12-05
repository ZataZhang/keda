#!/usr/bin/env python3
"""用真实 memory worker 入口在隔离 SQLite 场景中准备一条可管理经验。"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parents[4]
SCENE_ROOT = Path("/private/tmp/kc-issue-510-rv2-console-scene/scene")
AGENT_PATH = SCENE_ROOT / "bin" / "codex"
AGENT_LOG = SCENE_ROOT / "agent-rv3.jsonl"


def main() -> int:
    """运行真实 CLI worker，并核对它仅使用空临时 cwd。"""
    if not os.environ.get("KEDACODE_CONFIG"):
        raise RuntimeError("KEDACODE_CONFIG must select the isolated RV fixture.")
    script = f'''#!{sys.executable}
import json, re, sys
from pathlib import Path
args = sys.argv[1:]
prompt = args[-1] if args else ""
cwd = Path(args[args.index("--cd") + 1]) if "--cd" in args else Path.cwd()
event_ids = re.findall(r'"event_id"\\s*:\\s*"([^"]+)"', prompt)
log = Path({str(AGENT_LOG)!r})
with log.open("a", encoding="utf-8") as output:
    output.write(json.dumps({{"cwd": str(cwd), "sandbox": args[args.index("--sandbox") + 1], "event_ids": event_ids, "has_tombstone_section": "禁止恢复条目" in prompt}}, ensure_ascii=False) + "\\n")
(cwd / "rv3-isolated-write-probe.txt").write_text("empty temp directory only", encoding="utf-8")
payload = {{"summary": "发布前再次检查 PR 状态。", "entries": [{{"text": "发布前核对 Draft PR 状态。", "source_event_ids": event_ids[:1]}}]}}
print(json.dumps({{"type": "item.completed", "item": {{"type": "agent_message", "text": json.dumps(payload, ensure_ascii=False)}}}}))
print(json.dumps({{"type": "turn.completed"}}))
'''
    AGENT_PATH.write_text(script, encoding="utf-8")
    AGENT_PATH.chmod(0o755)
    AGENT_LOG.unlink(missing_ok=True)
    result = subprocess.run(
        [
            shutil_which("uv"),
            "run",
            "--project",
            str(ROOT),
            "kc",
            "memory",
            "process",
            "--once",
            "--repo-id",
            "rv2-fixture",
            "--json",
        ],
        cwd=ROOT,
        env=os.environ.copy(),
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=150,
        check=False,
    )
    if result.returncode != 0:
        raise RuntimeError(f"kc memory process --once failed: {result.stderr[-1200:]}")
    worker_result = json.loads(result.stdout)
    if worker_result.get("result") != "done":
        raise RuntimeError(f"real worker did not finish the learning job: {worker_result}")
    memory_result = subprocess.run(
        [
            shutil_which("uv"),
            "run",
            "--project",
            str(ROOT),
            "kc",
            "memory",
            "show",
            "--repo-id",
            "rv2-fixture",
            "--loop",
            "rv2-fixture-loop",
            "--json",
        ],
        cwd=ROOT,
        env=os.environ.copy(),
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=90,
        check=False,
    )
    if memory_result.returncode != 0:
        raise RuntimeError(f"kc memory show failed: {memory_result.stderr[-1200:]}")
    memory = json.loads(memory_result.stdout)
    active_entries = [entry for entry in memory["entries"] if entry["state"] == "active"]
    if memory["revision"] != 1 or len(active_entries) != 1:
        raise RuntimeError(f"real worker did not persist one active entry: {memory}")
    agent_log = [json.loads(line) for line in AGENT_LOG.read_text(encoding="utf-8").splitlines()]
    if len(agent_log) != 1 or agent_log[0]["sandbox"] != "read-only":
        raise RuntimeError(f"controlled external agent was not invoked with read-only profile: {agent_log}")
    repo_path = Path("/private/tmp/kc-issue-510-rv2-console-scene/scene/primary").resolve()
    agent_cwd = Path(agent_log[0]["cwd"]).resolve()
    if agent_cwd == repo_path or repo_path in agent_cwd.parents:
        raise RuntimeError(f"learning process received a business repository cwd: {agent_cwd}")
    report = {
        "result": "PASS",
        "validation_layer": "真实 kc memory process --once CLI → 真实强只读 profile 子进程边界 → 真实 SQLite revision/entry；只有外部模型进程的结果由确定性 fixture 提供。",
        "worker_result": worker_result,
        "revision": memory["revision"],
        "entry_id": active_entries[0]["entry_id"],
        "entry_text": active_entries[0]["text"],
        "source_event_ids": active_entries[0]["source_event_ids"],
        "agent_cwd_is_temporary": agent_cwd != repo_path,
        "agent_profile": agent_log[0]["sandbox"],
        "agent_prompt_has_tombstone_section": agent_log[0]["has_tombstone_section"],
    }
    evidence_path = Path(__file__).resolve().parents[1] / "rv-3-worker-seed.txt"
    evidence_path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


def shutil_which(executable: str) -> str:
    """解析本机安装的命令执行器路径。"""
    from shutil import which

    resolved = which(executable)
    if resolved is None:
        raise RuntimeError(f"Required executable is missing: {executable}")
    return resolved


if __name__ == "__main__":
    raise SystemExit(main())
