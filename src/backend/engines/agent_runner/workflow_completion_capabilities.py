"""完成检查节点的基线核对和受限证据读取。"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
import json
import os
from dataclasses import dataclass, replace
from pathlib import Path
import shutil
import subprocess
import tempfile
from typing import Literal
from urllib.parse import urlsplit

from backend.core.shared.interfaces.agent_runner import (
    GitHubApiPermissionError,
    GitHubApiUnavailableError,
    IGitHubClient,
    IProcessRunner,
)
from backend.core.shared.security.visible_text import redact_sensitive_values
from backend.core.use_cases.workflow_completion import (
    ApprovedCompletionCommand,
    CompletionCheck,
    CompletionCommandRegistry,
    CompletionEvidence,
    evaluate_completion,
    validate_completion_checks,
)
from backend.core.use_cases.workflow_execution import (
    WorkflowExecutionContext,
    WorkflowExecutionOutcome,
)
from backend.engines.agent_runner.workflow_local_capabilities import (
    inspect_regular_file,
    read_regular_file_digest,
    run_local_command,
)


@dataclass(frozen=True)
class CompletionEvaluationRequest:
    """一组共享同一基线的证据读取参数。"""

    context: WorkflowExecutionContext
    process_runner: IProcessRunner
    github_client: IGitHubClient | None
    completion_checks: tuple[CompletionCheck, ...]
    baseline_ref: dict[str, object]
    baseline_error: str | None = None


def run_completion_check(
    context: WorkflowExecutionContext,
    process_runner: IProcessRunner,
    github_client: IGitHubClient | None,
) -> WorkflowExecutionOutcome:
    """读取同一基线下的真实证据并映射到工作流出口。

    Args:
        context: 当前完成检查节点激活。
        process_runner: 本地 Git 与批准命令的进程端口。
        github_client: 绑定目标仓库的只读 Issue 客户端；无 Issue 条件时可为空。

    Returns:
        complete 对应 success，incomplete 对应 failed，blocked 对应 needs_human，
        unknown 以待对账状态保存同一份逐项输出。
    """
    completion_checks = validate_completion_checks(context.node.parameters.get("checks"))
    baseline_ref, baseline_error = _validated_baseline(context)
    completion = _evaluate_completion_request(
        CompletionEvaluationRequest(
            context=context,
            process_runner=process_runner,
            github_client=github_client,
            completion_checks=completion_checks,
            baseline_ref=baseline_ref,
            baseline_error=baseline_error,
        )
    )
    outcome_name: Literal["success", "failed", "needs_human", "unknown"]
    outcome_name = {
        "complete": "success",
        "incomplete": "failed",
        "blocked": "needs_human",
        "unknown": "unknown",
    }[completion["verdict"]]
    return WorkflowExecutionOutcome(
        result=outcome_name,
        outputs={"completion": completion},
        state="unknown" if outcome_name == "unknown" else "completed",
    )


def run_goal_completion(request: CompletionEvaluationRequest) -> dict[str, object]:
    """用启动前已校验的条件和当前激活的原始基线核对 Goal。

    Args:
        request: 本轮证据读取请求。

    Returns:
        完成结论、逐项证据、缺口和基线。

    Raises:
        ValueError: 基线不属于当前激活。
    """
    if request.baseline_ref.get("producer_execution_id") != request.context.execution.execution_id:
        raise ValueError("Goal 基线不属于当前激活，拒绝推断起点。")
    return _evaluate_completion_request(request)


def _evaluate_completion_request(request: CompletionEvaluationRequest) -> dict[str, object]:
    command_registry, command_registry_error = _load_command_registry(
        request.context.repository_root
    )
    evidence_observations: list[CompletionEvidence] = []
    for completion_check in request.completion_checks:
        if request.baseline_error is not None:
            evidence_observations.append(
                CompletionEvidence(
                    id=completion_check.id,
                    status="unknown",
                    source="baseline",
                    summary=request.baseline_error,
                )
            )
            continue
        if completion_check.type == "file":
            evidence_observations.append(
                _check_file(request.context, completion_check, request.baseline_ref)
            )
        elif completion_check.type == "git":
            evidence_observations.append(
                _check_git(
                    request.context,
                    request.process_runner,
                    completion_check,
                    request.baseline_ref,
                )
            )
        elif completion_check.type == "issue":
            evidence_observations.append(_check_issue(request.github_client, completion_check))
        else:
            evidence_observations.append(
                _check_command(
                    request.context,
                    request.process_runner,
                    completion_check,
                    command_registry.checks.get(completion_check.check_id or ""),
                    command_registry_error,
                )
            )
    return evaluate_completion(
        request.completion_checks,
        evidence_observations,
        baseline_ref=request.baseline_ref,
    )


def _validated_baseline(
    context: WorkflowExecutionContext,
) -> tuple[dict[str, object], str | None]:
    baseline_value = context.inputs.get("baseline_ref")
    if not isinstance(baseline_value, dict):
        return {}, "缺少上游生产者基线，拒绝使用检查时现场代替。"
    baseline_ref = dict(baseline_value)
    producer_execution_id = baseline_ref.get("producer_execution_id")
    baseline_binding = context.node.inputs.get("baseline_ref")
    source_node_id = baseline_binding.get("node") if isinstance(baseline_binding, dict) else None
    producer_matches = any(
        previous_execution.execution_id == producer_execution_id
        and (
            previous_execution.node_id == source_node_id
            or (
                baseline_binding == {"source": "previous"}
                and any(
                    edge.source == previous_execution.node_id and edge.target == context.node.id
                    for edge in context.run.frozen_definition.edges
                )
            )
        )
        and previous_execution.outputs.get("baseline_ref") == baseline_value
        for previous_execution in context.execution_history
    )
    if not producer_matches:
        return baseline_ref, "基线未绑定到声明的上游执行，拒绝推断起点。"
    if not isinstance(baseline_ref.get("files"), dict):
        return baseline_ref, "基线缺少文件摘要表。"
    head_value = baseline_ref.get("head")
    if head_value is not None and not isinstance(head_value, str):
        return baseline_ref, "基线 HEAD 类型无效。"
    return baseline_ref, None


def _check_file(
    context: WorkflowExecutionContext,
    completion_check: CompletionCheck,
    baseline_ref: dict[str, object],
) -> CompletionEvidence:
    relative_path = completion_check.path or ""
    current_snapshot = read_regular_file_digest(context.repository_root, relative_path)
    if current_snapshot.get("error") is not None:
        return CompletionEvidence(
            id=completion_check.id,
            status="incomplete",
            source=f"file:{relative_path}",
            summary=f"拒绝读取：{current_snapshot['error']}。",
        )
    rule = completion_check.rule
    baseline_files = baseline_ref.get("files")
    baseline_snapshot = (
        baseline_files.get(relative_path) if isinstance(baseline_files, dict) else None
    )
    if rule in {"changed", "changed_nonempty"} and not isinstance(baseline_snapshot, dict):
        return CompletionEvidence(
            id=completion_check.id,
            status="unknown",
            source=f"file:{relative_path}",
            summary="上游基线没有声明该文件，无法比较变化。",
        )
    current_exists = current_snapshot.get("exists") is True
    current_size = (
        current_snapshot.get("size") if isinstance(current_snapshot.get("size"), int) else 0
    )
    evidence_complete = current_exists
    if rule in {"nonempty", "changed_nonempty"}:
        evidence_complete = evidence_complete and current_size > 0
    if rule in {"changed", "changed_nonempty"}:
        if baseline_snapshot.get("error") is not None or not isinstance(
            baseline_snapshot.get("exists"), bool
        ):
            return CompletionEvidence(
                id=completion_check.id,
                status="unknown",
                source=f"file:{relative_path}",
                summary="生产者基线中的该文件不可核对，拒绝猜测变化。",
            )
        evidence_complete = evidence_complete and (
            current_snapshot.get("digest") != baseline_snapshot.get("digest")
            or current_exists != baseline_snapshot.get("exists")
        )
    baseline_digest = (
        str(baseline_snapshot.get("digest") or "缺失")[:12]
        if isinstance(baseline_snapshot, dict)
        else "不需要"
    )
    current_digest = str(current_snapshot.get("digest") or "缺失")[:12]
    return CompletionEvidence(
        id=completion_check.id,
        status="complete" if evidence_complete else "incomplete",
        source=f"file:{relative_path}",
        summary=(
            f"rule={rule}，baseline={baseline_digest}，current={current_digest}，"
            f"size={current_size}。"
        ),
    )


def _check_git(
    context: WorkflowExecutionContext,
    process_runner: IProcessRunner,
    completion_check: CompletionCheck,
    baseline_ref: dict[str, object],
) -> CompletionEvidence:
    baseline_head = baseline_ref.get("head")
    if not isinstance(baseline_head, str) or not baseline_head:
        return CompletionEvidence(
            id=completion_check.id,
            status="unknown",
            source="git:HEAD",
            summary="基线没有可用 HEAD，无法判断新增提交。",
        )
    current_head_result = process_runner.run(
        ("git", "rev-parse", "HEAD"), cwd=context.repository_root, check=False
    )
    if current_head_result.return_code != 0 or not current_head_result.stdout.strip():
        return CompletionEvidence(
            id=completion_check.id,
            status="unknown",
            source="git:HEAD",
            summary="当前 HEAD 不可读，无法判断新增提交。",
        )
    current_head = current_head_result.stdout.strip()
    if current_head == baseline_head:
        return CompletionEvidence(
            id=completion_check.id,
            status="incomplete",
            source="git:HEAD",
            summary=f"HEAD 仍为基线 {baseline_head[:12]}，没有新增提交。",
        )
    ancestry_result = process_runner.run(
        ("git", "merge-base", "--is-ancestor", baseline_head, current_head),
        cwd=context.repository_root,
        check=False,
    )
    if ancestry_result.return_code == 0:
        return CompletionEvidence(
            id=completion_check.id,
            status="complete",
            source="git:HEAD",
            summary=f"基线 {baseline_head[:12]} 可达当前 {current_head[:12]}，存在新增提交。",
        )
    summary = "基线与当前 HEAD 不可达或提交图不可读，拒绝把差异当作新增提交。"
    if ancestry_result.return_code == 1:
        summary = "基线不是当前 HEAD 的祖先，历史已分叉或改写。"
    return CompletionEvidence(
        id=completion_check.id,
        status="unknown",
        source="git:HEAD",
        summary=summary,
    )


def _check_issue(
    github_client: IGitHubClient | None,
    completion_check: CompletionCheck,
) -> CompletionEvidence:
    repository = completion_check.repository or ""
    issue_number = completion_check.number or 0
    source = f"issue:{repository}#{issue_number}"
    if github_client is None:
        return CompletionEvidence(
            id=completion_check.id,
            status="unknown",
            source=source,
            summary="当前运行没有绑定仓库的只读 Issue 客户端。",
        )
    try:
        issue_snapshot = github_client.get_issue(issue_number)
    except GitHubApiPermissionError:
        return CompletionEvidence(
            id=completion_check.id,
            status="blocked",
            source=source,
            summary="Issue 查询被权限拒绝，需要人工处理访问权限。",
        )
    except GitHubApiUnavailableError as exc:
        return CompletionEvidence(
            id=completion_check.id,
            status="unknown",
            source=source,
            summary=f"Issue 查询或回执结果未知：{_safe_summary(exc)}",
        )
    except Exception as exc:  # noqa: BLE001 - 外部读取失败不能误报为未满足。
        return CompletionEvidence(
            id=completion_check.id,
            status="unknown",
            source=source,
            summary=f"Issue 证据不可核对：{_safe_summary(exc)}",
        )
    if not _issue_identity_matches(issue_snapshot.url, repository, issue_number):
        return CompletionEvidence(
            id=completion_check.id,
            status="unknown",
            source=source,
            summary="返回的 Issue 仓库或编号与声明范围不一致。",
        )
    actual_state = issue_snapshot.state.casefold()
    expected_state = completion_check.state or "open"
    return CompletionEvidence(
        id=completion_check.id,
        status="complete" if actual_state == expected_state else "incomplete",
        source=source,
        summary=f"仓库与编号已核对，state={actual_state}，expected={expected_state}。",
    )


def _issue_identity_matches(issue_url: str, repository: str, issue_number: int) -> bool:
    url_path = urlsplit(issue_url).path.casefold().rstrip("/")
    expected_suffix = f"/{repository.casefold()}/issues/{issue_number}"
    return url_path.endswith(expected_suffix)


def _load_command_registry(
    repository_root: Path,
) -> tuple[CompletionCommandRegistry, str | None]:
    empty_registry = CompletionCommandRegistry(schema_version=1, checks={})
    registry_path, rejection_reason = inspect_regular_file(
        repository_root, ".kedacode/completion-checks.json"
    )
    if rejection_reason is not None:
        return empty_registry, f"批准命令注册表路径被拒绝：{rejection_reason}。"
    if registry_path is None or not registry_path.exists():
        return empty_registry, None
    try:
        raw_registry_text = registry_path.read_text(encoding="utf-8")
        command_registry = CompletionCommandRegistry.model_validate_json(raw_registry_text)
    except FileNotFoundError:
        return empty_registry, None
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        return empty_registry, f"批准命令注册表不可读：{_safe_summary(exc)}"
    return command_registry, None


_COMMAND_COPY_IGNORED_DIRECTORIES = frozenset(
    {
        ".git",
        ".kc-worktrees",
        ".agent-runner",
        ".venv",
        ".next",
        ".pytest_cache",
        ".ruff_cache",
        "build",
        "dist",
        "logs",
        "node_modules",
        "site",
    }
)


@contextmanager
def _isolated_command_repository(repository_root: Path) -> Iterator[Path]:
    """创建不含依赖产物和符号链接的临时工作副本，命令结束即销毁。"""
    with tempfile.TemporaryDirectory(prefix="kc-completion-check-") as temporary_directory:
        isolated_root = Path(temporary_directory) / "repository"
        isolated_root.mkdir()
        for current_root_text, directory_names, file_names in os.walk(repository_root):
            current_root = Path(current_root_text)
            directory_names[:] = [
                directory_name
                for directory_name in directory_names
                if directory_name.casefold() not in _COMMAND_COPY_IGNORED_DIRECTORIES
                and not directory_name.casefold().startswith(".env")
                and not (current_root / directory_name).is_symlink()
            ]
            relative_root = current_root.relative_to(repository_root)
            (isolated_root / relative_root).mkdir(exist_ok=True)
            for file_name in file_names:
                source_path = current_root / file_name
                if (
                    source_path.is_symlink()
                    or not source_path.is_file()
                    or file_name.casefold() == ".git"
                    or file_name.casefold().startswith(".env")
                ):
                    continue
                destination_path = isolated_root / relative_root / file_name
                shutil.copy2(source_path, destination_path)
        yield isolated_root


def _check_command(
    context: WorkflowExecutionContext,
    process_runner: IProcessRunner,
    completion_check: CompletionCheck,
    approved_command: ApprovedCompletionCommand | None,
    command_registry_error: str | None,
) -> CompletionEvidence:
    check_id = completion_check.check_id or ""
    source = f"command:{check_id}"
    if command_registry_error is not None:
        return CompletionEvidence(
            id=completion_check.id,
            status="unknown",
            source=source,
            summary=command_registry_error,
        )
    if approved_command is None:
        return CompletionEvidence(
            id=completion_check.id,
            status="unknown",
            source=source,
            summary="该 check_id 未经仓库批准，拒绝执行。",
        )
    command_node = context.node.model_copy(
        update={
            "capability": "tool.command",
            "parameters": {
                "argv": list(approved_command.argv),
                "cwd": approved_command.cwd,
                "timeout_seconds": approved_command.timeout_seconds,
                "env_allowlist": list(approved_command.env_allowlist),
                "expected_outputs": [],
            },
        }
    )
    try:
        with _isolated_command_repository(context.repository_root) as isolated_root:
            command_context = replace(
                context,
                node=command_node,
                inputs={},
                repository_root=isolated_root,
            )
            command_outcome = run_local_command(command_context, process_runner)
    except (OSError, subprocess.SubprocessError) as exc:
        return CompletionEvidence(
            id=completion_check.id,
            status="unknown",
            source=source,
            summary=f"批准命令无法启动或隔离副本不可用：{_safe_summary(exc)}",
        )
    output_tail = "\n".join(
        part
        for part in (
            str(command_outcome.outputs.get("stdout_tail", "")),
            str(command_outcome.outputs.get("stderr_tail", "")),
        )
        if part
    )[-1024:]
    return CompletionEvidence(
        id=completion_check.id,
        status="complete" if command_outcome.result == "succeeded" else "incomplete",
        source=source,
        summary=(
            f"exit_code={command_outcome.outputs.get('exit_code')}，"
            f"output={redact_sensitive_values(output_tail)[:1024] or '无输出'}"
        ),
    )


def _safe_summary(error: BaseException) -> str:
    return redact_sensitive_values(str(error))[:1024] or type(error).__name__


__all__ = ["run_completion_check"]
