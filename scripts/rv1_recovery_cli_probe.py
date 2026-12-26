"""用真实 SQLite、Git worktree 和 kc CLI 验证 rv-1 及提交漂移负控。"""

from __future__ import annotations

import json
import os
import argparse
import shutil
import sqlite3
import subprocess
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
from uuid import uuid4

from backend.core.shared.models.workflow import (
    WorkflowDefinition,
    WorkflowNode,
    WorkflowNodeExecution,
    WorkflowNodeKind,
    WorkflowNodeState,
    WorkflowRun,
    WorkflowRunState,
    workflow_definition_digest,
)
from backend.core.use_cases.agent_runner_commit import worktree_change_fingerprint
from backend.core.use_cases.agent_runner_factory import load_delivery_steps
from backend.core.use_cases.delivery_continuation import workspace_identity
from backend.infrastructure.persistence.console_store_workflows import SqliteWorkflowRunStore
from backend.infrastructure.process_runner import SubprocessRunner


ROOT = Path.cwd().resolve()


def git(*arguments: str, cwd: Path) -> str:
    """执行隔离样本的本地 Git 命令。"""
    environment = os.environ.copy()
    if arguments and arguments[0] == "commit":
        environment.update(
            GIT_AUTHOR_NAME="Issue 784 RV Fixture",
            GIT_AUTHOR_EMAIL="issue-784-rv@example.invalid",
            GIT_COMMITTER_NAME="Issue 784 RV Fixture",
            GIT_COMMITTER_EMAIL="issue-784-rv@example.invalid",
        )
    result = subprocess.run(
        ["git", *arguments],
        cwd=cwd,
        env=environment,
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=True,
    )
    return result.stdout.strip()


def seed_delivery_failure(
    store: SqliteWorkflowRunStore,
    *,
    worktree: Path,
    issue_number: int,
    created_at: datetime,
) -> None:
    """写入实际内置定义格式下唯一失败为 evidence 的父子运行记录。"""
    parent_id = str(uuid4())
    child_id = str(uuid4())
    parent_execution_id = str(uuid4())
    branch = git("branch", "--show-current", cwd=worktree)
    head = git("rev-parse", "HEAD", cwd=worktree)
    stamp = created_at.isoformat()
    parent_definition = load_delivery_steps("delivery")
    child_definition = load_delivery_steps("commit")
    parent = WorkflowRun(
        run_id=parent_id,
        repository_id="keda",
        issue_number=issue_number,
        workflow_id="delivery",
        selection_source="builtin_default",
        revision=parent_definition.revision,
        definition_digest=workflow_definition_digest(parent_definition),
        frozen_definition=parent_definition,
        state=WorkflowRunState.NEEDS_RECONCILIATION,
        trigger_inputs={"issue_number": issue_number},
        explicit_invocation_overrides={"workflow_selection_source": "builtin_default"},
        created_at=stamp,
        updated_at=stamp,
        current_commit=head,
    )
    parent_step = WorkflowNodeExecution(
        execution_id=parent_execution_id,
        run_id=parent_id,
        node_id="implement",
        activation_index=1,
        state=WorkflowNodeState.NEEDS_RECONCILIATION,
        input_fingerprint=f"parent-{issue_number}",
        checkpoint={
            "reconciliation_reason": (
                f"工作流 {child_id} 尚未完成，请核对工作树和发布结果。"
            )
        },
        created_at=stamp,
        updated_at=stamp,
    )
    child = WorkflowRun(
        run_id=child_id,
        repository_id="keda",
        issue_number=None,
        workflow_id="commit-stages",
        selection_source="builtin_default",
        revision=child_definition.revision,
        definition_digest=workflow_definition_digest(child_definition),
        frozen_definition=child_definition,
        state=WorkflowRunState.FAILED,
        trigger_inputs={
            "parent_run_id": parent_id,
            "parent_execution_id": parent_execution_id,
            "issue_number": issue_number,
            "branch": branch,
            "worktree": workspace_identity(worktree),
            "agent": "codex",
        },
        explicit_invocation_overrides={"workflow_selection_source": "builtin_default"},
        created_at=(created_at + timedelta(milliseconds=1)).isoformat(),
        updated_at=(created_at + timedelta(milliseconds=5)).isoformat(),
        current_commit=head,
    )
    digest = worktree_change_fingerprint(worktree, SubprocessRunner())
    child_steps = []
    for index, node_id in enumerate(("prepare", "implement", "check", "prd", "evidence"), 1):
        failed = node_id == "evidence"
        child_steps.append(
            WorkflowNodeExecution(
                execution_id=f"{child_id}-{node_id}",
                run_id=child_id,
                node_id=node_id,
                activation_index=1,
                state=WorkflowNodeState.FAILED if failed else WorkflowNodeState.SUCCEEDED,
                input_fingerprint=f"{issue_number}-{node_id}-input",
                inputs=(
                    {"worktree_digest": digest}
                    if node_id == "check"
                    else (
                        {
                            "recovery_attempt": 0,
                            "max_recovery_attempts": 5,
                            "publish_stage": "normal",
                        }
                        if failed
                        else {}
                    )
                ),
                outputs={"decision": "failed" if failed else "passed"},
                result="failed" if failed else "passed",
                created_at=(created_at + timedelta(milliseconds=index)).isoformat(),
                updated_at=(created_at + timedelta(milliseconds=index + 1)).isoformat(),
            )
        )
    store.create_run(parent, [parent_step])
    store.create_run(child, child_steps)


def seed_exhausted_supervision(
    store: SqliteWorkflowRunStore,
    *,
    worktree: Path,
    issue_number: int,
    recorded_commit: str,
    created_at: datetime,
) -> None:
    """记录达到冻结额度的监督修复及同一运行中新的失败监督节点。"""
    run_id = str(uuid4())
    branch = git("branch", "--show-current", cwd=worktree)
    definition = WorkflowDefinition(
        id="pr-supervision",
        revision="verifier-fixture-v1",
        trigger="published_pr",
        nodes=(
            WorkflowNode(
                id="supervisor",
                name="supervisor",
                kind=WorkflowNodeKind.TOOL,
                capability="runner.post_pr_supervisor",
            ),
            WorkflowNode(
                id="repair",
                name="repair",
                kind=WorkflowNodeKind.TOOL,
                capability="runner.repair_pr",
                max_activations=3,
            ),
        ),
    )
    stamp = created_at.isoformat()
    run = WorkflowRun(
        run_id=run_id,
        repository_id="keda",
        issue_number=issue_number,
        workflow_id="pr-supervision",
        selection_source="publication_recovery",
        revision=definition.revision,
        definition_digest=workflow_definition_digest(definition),
        frozen_definition=definition,
        state=WorkflowRunState.FAILED,
        trigger_inputs={"issue_number": issue_number, "pr_branch": branch},
        explicit_invocation_overrides={"workflow_selection_source": "publication_recovery"},
        created_at=stamp,
        updated_at=stamp,
        current_commit=recorded_commit,
    )
    steps = []
    repair_activations = ("repair", "repair", "supervisor")
    for index, node_id in enumerate(repair_activations, 1):
        failed = node_id == "supervisor"
        steps.append(
            WorkflowNodeExecution(
                execution_id=f"{run_id}-{node_id}-{index}",
                run_id=run_id,
                node_id=node_id,
                activation_index=index,
                state=WorkflowNodeState.FAILED if failed else WorkflowNodeState.SUCCEEDED,
                input_fingerprint=f"{issue_number}-{node_id}-input",
                outputs={"detail": "review failed" if failed else "repair completed"},
                result="failed" if failed else "repaired",
                created_at=(created_at + timedelta(milliseconds=index)).isoformat(),
                updated_at=(created_at + timedelta(milliseconds=index + 1)).isoformat(),
            )
        )
    store.create_run(run, steps)


def cli(
    environment: dict[str, str], issue_number: int, *arguments: str
) -> subprocess.CompletedProcess[str]:
    """从当前修复工作树调用真实 kc CLI。"""
    return subprocess.run(
        [
            "uv",
            "run",
            "kc",
            "recover",
            "--repo-id",
            "keda",
            "--issue",
            str(issue_number),
            *arguments,
            "--json",
        ],
        cwd=ROOT,
        env=environment,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=60,
        check=False,
    )


def main() -> None:
    """在临时 worktree 里采集诊断与 stale-plan 负控。"""
    branch = f"kc-verifier-issue-784-{os.getpid()}"
    with tempfile.TemporaryDirectory(prefix="kc-issue-784-repair-") as temporary:
        temp_path = Path(temporary)
        worktree = temp_path / "repo"
        database = temp_path / "history.sqlite"
        config_path = temp_path / "config.toml"
        home_path = temp_path / "home"
        home_path.mkdir()
        try:
            subprocess.run(
                ["git", "worktree", "add", "-b", branch, str(worktree), "HEAD"],
                cwd=ROOT,
                capture_output=True,
                text=True,
                encoding="utf-8",
                check=True,
            )
            shutil.copyfile(ROOT / ".kedacode.toml", worktree / ".kedacode.toml")
            config_path.write_text(
                "[agent_runner.console]\n"
                f"history_db_path = {json.dumps(str(database))}\n"
                "[agent_runner.repositories.keda]\n"
                f"path = {json.dumps(str(worktree))}\n"
                "enabled = true\n",
                encoding="utf-8",
            )
            environment = {
                **os.environ,
                "HOME": str(home_path),
                "KEDACODE_CONFIG": str(config_path),
                "KEDACODE_NO_UPDATE_CHECK": "1",
                "GIT_TERMINAL_PROMPT": "0",
            }
            store = SqliteWorkflowRunStore(database)
            now = datetime.now(timezone.utc)
            seed_delivery_failure(store, worktree=worktree, issue_number=784, created_at=now)

            original_preview = cli(environment, 784, "--diagnose")
            original_payload = json.loads(original_preview.stdout)
            assert original_preview.returncode == 0, original_preview.stderr
            assert original_payload.get("action") == "resume_evidence", original_payload
            child_history = [
                step for step in original_payload["history"] if step.get("run_id") != original_payload["run_id"]
            ]
            assert [step["node_id"] for step in child_history][-3:] == [
                "check",
                "prd",
                "evidence",
            ]
            assert child_history[-3]["state"] == "succeeded"
            assert child_history[-1]["state"] == "failed"
            parent_run = store.latest_issue_workflow("keda", 784)
            child_run_id = store.workflow_children([parent_run.run_id])[
                ("keda", 784, parent_run.run_id)
            ][0]
            check_step = next(
                step
                for step in store.list_executions(child_run_id)
                if step.node_id == "check"
            )
            with sqlite3.connect(database) as connection:
                connection.execute(
                    "UPDATE workflow_node_executions SET inputs_json = '{}' WHERE execution_id = ?",
                    (check_step.execution_id,),
                )
            proof_removed_apply = cli(
                environment, 784, "--apply-plan", str(original_payload["plan_id"])
            )
            proof_removed_preview = cli(environment, 784, "--diagnose")
            proof_removed_payload = json.loads(proof_removed_preview.stdout)
            assert proof_removed_apply.returncode == 5, (
                proof_removed_apply.stdout + proof_removed_apply.stderr
            )
            assert proof_removed_payload.get("action") not in {
                "resume_evidence",
                "resume_publish",
                "repair_code",
                "resume_supervision",
            }, proof_removed_payload

            seed_delivery_failure(
                store,
                worktree=worktree,
                issue_number=785,
                created_at=now + timedelta(seconds=2),
            )
            content_preview = cli(environment, 785, "--diagnose")
            content_payload = json.loads(content_preview.stdout)
            assert content_preview.returncode == 0, content_preview.stderr
            assert content_payload.get("action") == "resume_evidence", content_payload
            content_drift = worktree / "verifier-content-drift.txt"
            content_drift.write_text("changed after check\n", encoding="utf-8")
            content_stale_apply = cli(
                environment, 785, "--apply-plan", str(content_payload["plan_id"])
            )
            content_drift.unlink()
            clean_content_preview = cli(environment, 785, "--diagnose")
            clean_content_payload = json.loads(clean_content_preview.stdout)
            assert content_stale_apply.returncode == 5, (
                content_stale_apply.stdout + content_stale_apply.stderr
            )
            assert clean_content_payload.get("action") == "resume_evidence", clean_content_payload

            seed_delivery_failure(
                store,
                worktree=worktree,
                issue_number=786,
                created_at=now + timedelta(seconds=4),
            )
            commit_preview = cli(environment, 786, "--diagnose")
            commit_payload = json.loads(commit_preview.stdout)
            assert commit_preview.returncode == 0, commit_preview.stderr
            marker = worktree / "verifier-branch-drift.txt"
            marker.write_text("new branch commit\n", encoding="utf-8")
            git("add", marker.name, cwd=worktree)
            git("commit", "-m", "test: create isolated recovery version drift", cwd=worktree)
            stale_apply = cli(
                environment, 786, "--apply-plan", str(commit_payload["plan_id"])
            )
            assert stale_apply.returncode == 5, stale_apply.stdout + stale_apply.stderr

            seed_exhausted_supervision(
                store,
                worktree=worktree,
                issue_number=787,
                recorded_commit=str(original_payload["recorded_commit"]),
                created_at=now + timedelta(seconds=6),
            )
            budget_preview = cli(environment, 787, "--diagnose")
            budget_payload = json.loads(budget_preview.stdout)
            assert budget_preview.returncode == 0, budget_preview.stderr
            assert budget_payload.get("action") == "request_human", budget_payload
            assert budget_payload.get("remaining_budget", {}).get("remaining") == 0, budget_payload
            assert budget_payload.get("recorded_commit") == original_payload["recorded_commit"]
            assert budget_payload.get("observed_commit") != budget_payload.get("recorded_commit")
            assert "监督修复额度已耗尽" in budget_payload.get("reason", "")
            assert "旧结果失效" in budget_payload.get("reason", "")
            exhausted_apply = cli(
                environment, 787, "--apply-plan", str(budget_payload["plan_id"])
            )
            assert exhausted_apply.returncode == 4, exhausted_apply.stdout + exhausted_apply.stderr
            persisted_repairs = [
                step
                for step in store.list_executions(store.latest_issue_workflow("keda", 787).run_id)
                if step.node_id == "repair"
            ]
            assert len(persisted_repairs) == 2, persisted_repairs
            outputs = {
                "rv1": {
                        "initial_preview_exit": original_preview.returncode,
                        "initial_action": original_payload.get("action"),
                        "removed_check_proof_apply_exit": proof_removed_apply.returncode,
                        "removed_check_proof_action": proof_removed_payload.get("action"),
                        "content_drift_apply_exit": content_stale_apply.returncode,
                        "content_restored_action": clean_content_payload.get("action"),
                        "commit_drift_preview_exit": commit_preview.returncode,
                        "initial_recorded_commit": original_payload.get("recorded_commit"),
                        "initial_observed_commit": original_payload.get("observed_commit"),
                        "negative_control": "create new Git commit, then apply old plan",
                        "stale_apply_exit": stale_apply.returncode,
                        "stale_apply_stdout": stale_apply.stdout.strip(),
                        "stale_apply_stderr": stale_apply.stderr.strip(),
                    },
                "rv2": {
                        "budget_preview_exit": budget_preview.returncode,
                        "budget_action": budget_payload.get("action"),
                        "budget_remaining": budget_payload.get("remaining_budget"),
                        "budget_recorded_commit": budget_payload.get("recorded_commit"),
                        "budget_observed_commit": budget_payload.get("observed_commit"),
                        "budget_reason": budget_payload.get("reason"),
                        "exhausted_apply_exit": exhausted_apply.returncode,
                        "repair_dispatch_count": len(persisted_repairs),
                    },
            }
            arguments = argparse.ArgumentParser()
            arguments.add_argument("--item", choices=("1", "2"), required=True)
            selected = arguments.parse_args().item
            print(json.dumps(outputs[f"rv{selected}"], ensure_ascii=False, indent=2))
        finally:
            subprocess.run(
                ["git", "worktree", "remove", "--force", str(worktree)],
                cwd=ROOT,
                capture_output=True,
                check=False,
            )
            subprocess.run(
                ["git", "branch", "-D", branch],
                cwd=ROOT,
                capture_output=True,
                check=False,
            )


if __name__ == "__main__":
    main()
