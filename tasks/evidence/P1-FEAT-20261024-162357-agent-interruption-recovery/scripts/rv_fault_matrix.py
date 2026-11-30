"""补充 Issue #457 的本机并发、失权、严格存储与人工交接故障矩阵。"""

from __future__ import annotations

import json
import os
import signal
import sqlite3
import subprocess
import sys
from datetime import datetime, timezone
from typing import Any

from rv_harness import (
    ISSUE_NUMBER,
    _build_scene,
    _load_scene_state,
    _save_scene_state,
    _set_control,
)


def _runner_arguments(scene: Any) -> list[str]:
    """构建隔离仓库中的真实 ``kc run`` 参数。"""
    return [
        "run",
        "--issue",
        str(ISSUE_NUMBER),
        "--repo",
        str(scene.repository_path),
        "--agent",
        "codex",
    ]


def _start_runner(scene: Any) -> tuple[subprocess.Popen[str], list[str]]:
    """启动真实 kc CLI 子进程并保留隔离环境。"""
    command_arguments = _runner_arguments(scene)
    process = subprocess.Popen(
        [scene.kc_command, *command_arguments],
        cwd=scene.repository_path,
        env=scene.environment,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        start_new_session=True,
    )
    return process, command_arguments


def _finish_runner(
    scene: Any,
    process: subprocess.Popen[str],
    command_arguments: list[str],
    *,
    timeout_seconds: int = 180,
) -> subprocess.CompletedProcess[str]:
    """收集真实 CLI 输出，超时时终止整个隔离进程组。"""
    from run_recovery_rv import _append_json_line

    try:
        stdout_text, stderr_text = process.communicate(timeout=timeout_seconds)
    except subprocess.TimeoutExpired as timeout_error:
        os.killpg(process.pid, signal.SIGKILL)
        stdout_text, stderr_text = process.communicate(timeout=10)
        raise TimeoutError(
            f"kc run timed out after {timeout_seconds}s; "
            f"stdout tail={stdout_text[-1000:]!r}; stderr tail={stderr_text[-1000:]!r}"
        ) from timeout_error
    command_result = subprocess.CompletedProcess(
        [scene.kc_command, *command_arguments],
        process.returncode,
        stdout_text,
        stderr_text,
    )
    _append_json_line(
        scene.root / "kc-command-results.jsonl",
        {
            "argv": command_arguments,
            "exit_code": command_result.returncode,
            "stdout_tail": stdout_text[-1000:],
            "stderr_tail": stderr_text[-1000:],
            "at_utc": datetime.now(timezone.utc).isoformat(),
        },
    )
    return command_result


def _start_with_held_agent(scene: Any) -> tuple[subprocess.Popen[str], list[str]]:
    """启动真实入口并在测试侧 Agent 完成前暂停，便于制造并发故障。"""
    from run_recovery_rv import _line_count, _wait_until

    _set_control(scene, hold_agent=True, hold_agent_invocation=1)
    process, command_arguments = _start_runner(scene)
    _wait_until(
        lambda: _line_count(scene.agent_log_path) >= 1,
        description="the deterministic Agent to reach the test-side hold point",
        timeout_seconds=60,
    )
    return process, command_arguments


def _forge_write_counts(scene: Any) -> tuple[int, int]:
    """返回隔离 forge 已观察到的 PR 创建请求数与远端 PR 数。"""
    request_rows = (
        [
            json.loads(line)
            for line in scene.request_log_path.read_text(encoding="utf-8").splitlines()
            if line.strip()
        ]
        if scene.request_log_path.is_file()
        else []
    )
    create_count = sum(
        1
        for request_row in request_rows
        if request_row.get("method") == "POST"
        and request_row.get("path") == "/graphql#createPullRequest"
    )
    pull_rows = _load_scene_state(scene).get("pull_requests", [])
    return create_count, len(pull_rows) if isinstance(pull_rows, list) else -1


def _rv2_local_concurrency() -> list[str]:
    """用两个并发 kc 进程验证本机同一 Issue 只有一个实现写入者。"""
    from run_recovery_rv import _line_count, _wait_until

    scene = _build_scene("rv2-local-concurrency")
    first_process: subprocess.Popen[str] | None = None
    first_arguments: list[str] = []
    try:
        first_process, first_arguments = _start_with_held_agent(scene)
        second_process, second_arguments = _start_runner(scene)
        _wait_until(
            lambda: second_process.poll() is not None,
            description="the competing local kc run to yield its claim",
            timeout_seconds=90,
        )
        second_result = _finish_runner(scene, second_process, second_arguments)
        _set_control(scene, hold_agent=False)
        first_result = _finish_runner(scene, first_process, first_arguments)
        first_process = None
        create_count, pull_count = _forge_write_counts(scene)
        invocation_count = _line_count(scene.agent_log_path)
        if invocation_count != 1 or create_count != 1 or pull_count != 1:
            raise AssertionError(
                "Concurrent local runs must converge to one Agent and one remote PR: "
                + json.dumps(
                    {
                        "agent_invocations": invocation_count,
                        "create_requests": create_count,
                        "remote_prs": pull_count,
                        "first_exit": first_result.returncode,
                        "second_exit": second_result.returncode,
                    },
                    sort_keys=True,
                )
            )
        return [
            "Local concurrency: two simultaneous real kc run processes shared one isolated SQLite store.",
            f"Local concurrency result: Agent invocations={invocation_count}; remote PR create requests={create_count}; remote PRs={pull_count}; exits={first_result.returncode}/{second_result.returncode}.",
        ]
    finally:
        if first_process is not None and first_process.poll() is None:
            _set_control(scene, hold_agent=False)
            os.killpg(first_process.pid, signal.SIGKILL)
            first_process.communicate(timeout=10)
        scene.close()


def _rv2_remote_claim_loss() -> list[str]:
    """在真实运行中切换到外部机器认领，验证提交前停止业务写入。"""
    from run_recovery_rv import _fresh_git_probe

    scene = _build_scene("rv2-remote-claim-loss")
    runner_process: subprocess.Popen[str] | None = None
    try:
        runner_process, command_arguments = _start_with_held_agent(scene)
        state_payload = _load_scene_state(scene)
        issue_comments = state_payload.get("issue_comments", [])
        if not isinstance(issue_comments, list):
            raise AssertionError("The isolated forge lost its claim comments.")
        next_comment_id = (
            max(
                (
                    int(comment.get("id", 0))
                    for comment in issue_comments
                    if isinstance(comment, dict)
                ),
                default=0,
            )
            + 1
        )
        takeover_time = datetime.now(timezone.utc).isoformat()
        takeover_body = (
            "## Agent Runner Claimed\n\n"
            "- Host: `other-rv-machine`\n"
            "- PID: `99999`\n"
            "- Agent: `codex`\n"
            f"- Started at: `{takeover_time}`\n\n"
            f'<!-- kc:claim host="other-rv-machine" pid="99999" '
            f'started_at="{takeover_time}" agent="codex" -->\n'
            f'<!-- kc:lease machine="other-rv-machine-id" ttl="1200" '
            f'renewed_at="{takeover_time}" v="1" -->'
        )
        issue_comments.append(
            {
                "id": next_comment_id,
                "body": takeover_body,
                "user": {"id": 1, "login": "rv-bot"},
                "html_url": f"https://github.com/owner/repo/issues/{ISSUE_NUMBER}#issuecomment-{next_comment_id}",
                "created_at": takeover_time,
                "updated_at": takeover_time,
            }
        )
        _save_scene_state(scene, state_payload)
        _set_control(scene, hold_agent=False)
        run_result = _finish_runner(scene, runner_process, command_arguments)
        runner_process = None
        create_count, pull_count = _forge_write_counts(scene)
        git_probe = _fresh_git_probe(scene)
        remote_refs = git_probe.get("remote_refs", {})
        feature_refs = (
            [ref_name for ref_name in remote_refs if str(ref_name).startswith("refs/heads/kc/")]
            if isinstance(remote_refs, dict)
            else []
        )
        claim_loss_logged = "claim lease lost" in run_result.stdout.lower()
        if not claim_loss_logged or create_count or pull_count or feature_refs:
            raise AssertionError(
                "A remote claim takeover must stop business writes: "
                + json.dumps(
                    {
                        "exit_code": run_result.returncode,
                        "create_requests": create_count,
                        "remote_prs": pull_count,
                        "feature_refs": feature_refs,
                        "claim_loss_logged": claim_loss_logged,
                        "stdout_tail": run_result.stdout[-1200:],
                        "stderr_tail": run_result.stderr[-1200:],
                    },
                    ensure_ascii=False,
                    sort_keys=True,
                )
            )
        return [
            "Cross-machine claim loss: the local Agent reached a barrier, then a fresh trusted remote claim from another machine replaced ownership.",
            f"Cross-machine claim-loss result: kc exit={run_result.returncode}; claim-loss diagnostic observed={claim_loss_logged}; business PR writes={create_count}; remote PRs={pull_count}; pushed task refs={feature_refs}; fresh remote refs={json.dumps(remote_refs, sort_keys=True)}.",
        ]
    finally:
        if runner_process is not None and runner_process.poll() is None:
            _set_control(scene, hold_agent=False)
            os.killpg(runner_process.pid, signal.SIGKILL)
            runner_process.communicate(timeout=10)
        scene.close()


def _strict_storage_failure(scene_name: str, label: str) -> list[str]:
    """在真实 CLI 的 PR 创建意图写入前拒绝 SQLite，确认远端不发生创建。"""
    from run_recovery_rv import _fresh_database_probe

    scene = _build_scene(scene_name)
    runner_process: subprocess.Popen[str] | None = None
    try:
        runner_process, command_arguments = _start_with_held_agent(scene)
        with sqlite3.connect(scene.database_path) as database_connection:
            database_connection.execute(
                "CREATE TRIGGER rv_reject_operation_insert "
                "BEFORE INSERT ON runner_external_operations "
                "BEGIN SELECT RAISE(ABORT, 'RV strict recovery storage unavailable'); END"
            )
            database_connection.commit()
        _set_control(scene, hold_agent=False)
        run_result = _finish_runner(scene, runner_process, command_arguments)
        runner_process = None
        create_count, pull_count = _forge_write_counts(scene)
        diagnostic_text = f"{run_result.stdout}\n{run_result.stderr}"
        if (
            run_result.returncode == 0
            or create_count
            or pull_count
            or "RV strict recovery storage unavailable" not in diagnostic_text
        ):
            raise AssertionError(
                "Strict recovery-store failure must be explicit and block the remote write: "
                + json.dumps(
                    {
                        "exit_code": run_result.returncode,
                        "create_requests": create_count,
                        "remote_prs": pull_count,
                        "diagnostic_tail": diagnostic_text[-2000:],
                    },
                    ensure_ascii=False,
                    sort_keys=True,
                )
            )
        return [
            f"{label} strict storage: a test-side SQLite trigger rejected the external-operation intent insert after the real Agent entry had started.",
            f"{label} strict-storage result: kc exit={run_result.returncode}; explicit diagnostic=RV strict recovery storage unavailable; remote create requests={create_count}; remote PRs={pull_count}; fresh recovery tables={json.dumps(sorted(_fresh_database_probe(scene)), sort_keys=True)}.",
        ]
    finally:
        if runner_process is not None and runner_process.poll() is None:
            _set_control(scene, hold_agent=False)
            os.killpg(runner_process.pid, signal.SIGKILL)
            runner_process.communicate(timeout=10)
        scene.close()


def _rv2_strict_storage_failure() -> list[str]:
    """执行 rv-2 严格存储故障场景。"""
    return _strict_storage_failure("rv2-strict-storage-failure", "rv-2")


def _run_focused_tests(test_nodeids: list[str]) -> str:
    """在当前 worktree 执行指定矩阵回归并返回 pytest 摘要。"""
    from run_recovery_rv import REPOSITORY_ROOT

    completed_tests = subprocess.run(
        [sys.executable, "-m", "pytest", *test_nodeids, "-q", "--no-testmon"],
        cwd=REPOSITORY_ROOT,
        check=False,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=120,
    )
    combined_output = f"{completed_tests.stdout}\n{completed_tests.stderr}".strip()
    if completed_tests.returncode != 0:
        raise AssertionError(
            f"Focused RV matrix tests failed with {completed_tests.returncode}:\n{combined_output}"
        )
    summary_lines = [line for line in combined_output.splitlines() if " passed" in line]
    if not summary_lines:
        raise AssertionError("Focused RV matrix tests produced no executed-test summary.")
    return summary_lines[-1]


def run_rv2_fault_matrix() -> list[str]:
    """运行 rv-2 的并发、远端失权、载荷冲突与严格存储矩阵。"""
    rv2_test_summary = _run_focused_tests(
        [
            "tests/test_runner_recovery_store.py::test_operation_compare_and_swap_allows_only_one_sender",
            "tests/test_runner_recovery_store.py::test_journaled_write_rechecks_claim_before_sending",
            "tests/test_runner_recovery_store.py::test_journaled_write_rechecks_claim_after_cas_before_sending",
            "tests/test_runner_recovery_store.py::test_operation_key_cannot_be_reused_for_changed_payload",
            "tests/test_runner_recovery_store.py::test_sqlite_transition_failure_is_not_swallowed",
        ]
    )
    return [
        *_rv2_local_concurrency(),
        *_rv2_remote_claim_loss(),
        *_rv2_strict_storage_failure(),
        f"Focused rv-2 store matrix: {rv2_test_summary} (CAS concurrency, pre-send claim loss, post-CAS claim loss, changed payload rejection, and strict SQLite transaction failure).",
    ]


def run_rv3_fault_matrix() -> list[str]:
    """运行 rv-3 权限拒绝、限流分类、存储失败与取消传播矩阵。"""
    from run_recovery_rv import _unknown_write_subscene

    permission_result = _unknown_write_subscene(
        "rv3-explicit-permission-denial",
        create_action="deny",
    )
    permission_operations = permission_result.get("operations", [])
    denied_create_rows = (
        [
            operation_row
            for operation_row in permission_operations
            if operation_row.get("operation_kind") == "draft_pull_request_create"
        ]
        if isinstance(permission_operations, list)
        else []
    )
    report_comments = [
        comment_body
        for comment_body in permission_result.get("comment_bodies", [])
        if "恢复报告" in comment_body
    ]
    if (
        permission_result.get("exit_code") == 0
        or permission_result.get("pull_count") != 0
        or permission_result.get("pull_create_request_count") != 1
        or not denied_create_rows
        or denied_create_rows[-1].get("state") != "rejected"
        or permission_result.get("recovery_state_before_resume") != "needs_human"
        or not report_comments
        or "失败步骤：`ready` / `auth`" not in report_comments[-1]
    ):
        raise AssertionError(
            "Explicit permission denial must be reported as auth once without retrying create: "
            + json.dumps(
                {
                    key: permission_result.get(key)
                    for key in (
                        "exit_code",
                        "pull_count",
                        "pull_create_request_count",
                        "operations",
                        "recovery_state_before_resume",
                        "comment_bodies",
                        "stdout_tail",
                        "stderr_tail",
                    )
                },
                ensure_ascii=False,
                sort_keys=True,
            )
        )

    rv3_test_summary = _run_focused_tests(
        [
            "tests/test_runner_recovery_store.py::test_forbidden_status_distinguishes_rate_limit_from_permission",
            "tests/test_github_client.py::test_journaled_draft_pr_permission_denial_keeps_typed_failure",
            "tests/test_runner_recovery_store.py::test_sqlite_transition_failure_is_not_swallowed",
            "tests/test_agent_runner_recovery.py::test_keyboard_interrupt_checkpoints_in_flight_work_before_exit",
        ]
    )
    return [
        "Explicit permission 403: the real CLI received one create rejection, persisted `rejected`, entered `needs_human`, and wrote the local auth handoff report.",
        f"Permission 403 result: creates={permission_result.get('pull_create_request_count')}; PRs={permission_result.get('pull_count')}; recovery={permission_result.get('recovery_state_before_resume')}; handoff report present={bool(report_comments)}.",
        *_strict_storage_failure("rv3-strict-storage-failure", "rv-3"),
        f"Focused rv-3 classification, storage, and interruption matrix: {rv3_test_summary} (rate-limit 403/429 vs authorization 403, typed denied-create boundary, strict SQLite failure, and KeyboardInterrupt propagation).",
    ]
