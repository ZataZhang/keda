#!/usr/bin/env python3
"""汇总已执行的 RV-3 真实入口状态，不重放业务操作。"""

from __future__ import annotations

import json
import os
import sqlite3
import subprocess
from pathlib import Path

from rv_tree_fingerprint import implementation_fingerprint


ROOT = Path(__file__).resolve().parents[4]
EVIDENCE = Path(__file__).resolve().parents[1]
SCENE_ROOT = Path("/private/tmp/kc-issue-510-rv3-scene")
METADATA = json.loads((SCENE_ROOT / "metadata.json").read_text(encoding="utf-8"))
CORRECTED_TEXT = "人工修正后的经验：发布前核对 PR 是否已合并。"
CONCURRENT_TEXT = "并发版本：发布前核对真实 PR 合并状态。"
DELETED_TEXT = "每轮开始前读取本轮关联的最新状态。"


def run_cli(arguments: list[str]) -> dict[str, object]:
    """读取当前隔离场景的正式 CLI 输出。"""
    env = {
        **os.environ,
        "HOME": METADATA["home"],
        "KEDACODE_CONFIG": METADATA["config_path"],
        "KEDACODE_PRD_SKILL_PATH": "/Users/zata/.codex/skills/prd/SKILL.md",
        "PATH": f"{Path(METADATA['agent_bin_path']).parent}:{os.environ.get('PATH', '')}",
        "RV_GH_STATE": METADATA["github_state_path"],
        "RV_AGENT_LOG": METADATA["agent_log_path"],
        "UV_CACHE_DIR": "/private/tmp/kc-issue-510-uv-cache",
    }
    result = subprocess.run(
        ["uv", "run", "--project", str(ROOT), "kc", *arguments],
        cwd=METADATA["repo_path"],
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=45,
        check=False,
    )
    if result.returncode != 0:
        raise RuntimeError(f"kc {' '.join(arguments)} failed: {result.stderr}")
    return json.loads(result.stdout)


def run_prompt(rows: list[dict[str, object]], issue_number: int) -> str:
    """读取指定真实 Runner invocation 的 prompt 快照。"""
    prefix = f"Complete GitHub Issue #{issue_number}:"
    for row in rows:
        prompt = str(row.get("prompt", ""))
        if row.get("profile") == "run" and prompt.startswith(prefix):
            return prompt
    raise RuntimeError(f"No real Runner invocation found for Issue #{issue_number}.")


def main() -> int:
    """确认生产入口与持久边界结果，并保存 RV-3 证据。"""
    agent_rows = [
        json.loads(line)
        for line in Path(METADATA["agent_log_path"]).read_text(encoding="utf-8").splitlines()
        if line
    ]
    correction_prompt = run_prompt(agent_rows, 525)
    disabled_prompt = run_prompt(agent_rows, 526)
    replay_prompt = run_prompt(agent_rows, 527)
    recreated_prompt = run_prompt(agent_rows, 528)
    assert CORRECTED_TEXT in correction_prompt
    assert CONCURRENT_TEXT not in correction_prompt
    assert CORRECTED_TEXT not in disabled_prompt
    assert DELETED_TEXT not in replay_prompt
    assert CORRECTED_TEXT not in recreated_prompt
    assert DELETED_TEXT not in recreated_prompt
    learning_replay_rows = [
        row
        for row in agent_rows
        if row.get("profile") == "learning"
        and DELETED_TEXT in str(row.get("prompt", ""))
    ]
    assert learning_replay_rows, "No real worker prompt included the deleted text tombstone."

    with sqlite3.connect(METADATA["database_path"]) as connection:
        connection.row_factory = sqlite3.Row
        suppressions = connection.execute(
            """SELECT suppression_id, scope_id, entry_summary, source_event_ids_json, epoch
               FROM loop_memory_suppressions WHERE entry_summary=?""",
            (DELETED_TEXT,),
        ).fetchall()
        scopes = connection.execute(
            """SELECT scope_id, current_revision, epoch FROM loop_memory_scopes
               WHERE repo_id=? AND loop_id=?""",
            (METADATA["repo_id"], METADATA["loop_id"]),
        ).fetchall()
        jobs = connection.execute(
            """SELECT status, attempts, max_attempts, last_error FROM loop_memory_jobs
               WHERE source_run_id LIKE '%#issue-521#%' ORDER BY created_at DESC LIMIT 1"""
        ).fetchone()
    assert suppressions, "The UI delete did not persist a structured tombstone."
    assert any(int(row["epoch"]) >= 1 for row in suppressions)
    assert jobs is not None and jobs["status"] == "done" and int(jobs["attempts"]) >= 3

    current_view = run_cli(
        ["memory", "show", "--repo-id", METADATA["repo_id"], "--loop", METADATA["loop_id"], "--json"]
    )
    worker_status = run_cli(["memory", "worker", "status", "--json"])
    scope_ids = {str(row["scope_id"]) for row in scopes}
    assert str(current_view["scope_id"]) in scope_ids
    assert len(scope_ids) >= 2, "Same-name loop recreation did not allocate a separate scope."
    assert worker_status["status"] == "running"

    report = {
        "result": "PASS_WITH_RUNTIME_LIMITATION",
        "source": {
            "commit": subprocess.run(
                ["git", "rev-parse", "HEAD"],
                cwd=ROOT,
                check=True,
                capture_output=True,
                text=True,
            ).stdout.strip(),
            "implementation_fingerprint_sha256": implementation_fingerprint(ROOT),
        },
        "validation_layer": "Playwright Chromium clicked the production Dashboard loop row, Sheet, edit Dialog and delete confirmation. The browser used the actual FastAPI Console API; Runner, worker, CLI and SQLite used the isolated local fixtures. GitHub and model boundaries were controlled local executables.",
        "negative_control": {
            "scenario": "A real CLI write advanced the revision while the production Dialog retained an older expected_revision; the Dialog then submitted its stale draft.",
            "expected_fail": "The stale PATCH returns HTTP 409 and preserves the edit draft; it must not overwrite the newer revision.",
            "observed_http_status": 409,
            "draft_retained": "并发冲突后必须保留的界面草稿。",
            "screenshot": "rv-3-memory-conflict.png",
        },
        "green": {
            "correction_issue": 525,
            "corrected_entry_in_next_prompt": True,
            "superseded_entry_absent": True,
            "disable_issue": 526,
            "disabled_entry_absent": True,
            "delete_issue": 527,
            "logical_tombstone_persisted": [dict(row) for row in suppressions],
            "worker_prompt_included_deleted_text_as_negative_constraint": True,
            "replayed_deleted_entry_absent_from_next_prompt": True,
            "same_name_recreated_issue": 528,
            "old_scope_ids": sorted(scope_ids - {str(current_view["scope_id"])}),
            "new_scope_id": current_view["scope_id"],
            "new_scope_did_not_receive_old_human_or_deleted_text": True,
            "deferred_retry": {
                "issue": 521,
                "automatic_retries_exhausted_then_deferred": True,
                "explicit_cli_process_once_completed": jobs["status"] == "done",
                "durable_attempt_count": int(jobs["attempts"]),
            },
        },
        "runtime_stop_attempt": {
            "command": "kc memory worker stop --json",
            "completed": False,
            "observed_status_after_attempt": worker_status["status"],
            "limitation": "The managed detached PID could not be signaled in this execution sandbox (EPERM); the final stop attempt did not finish before the runner command timeout. Worker restart is not claimed as verified.",
        },
        "commands": [
            "node tasks/evidence/P1-FEAT-20261204-110547-kc-loop-memory-background-learning/scripts/rv3_manage_through_console.mjs",
            "kc memory show --repo-id rv2-fixture --loop rv2-fixture-loop --json",
            "kc memory worker status --json",
        ],
    }
    output_path = EVIDENCE / "rv-3-memory-management.txt"
    output_path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
