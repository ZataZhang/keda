"""工作流内容生成节点的外部写入与文件产物适配器。"""

from __future__ import annotations

import os
import re
from pathlib import Path, PurePosixPath

from backend.core.shared.interfaces.runner_recovery import IRunnerRecoveryStore
from backend.core.shared.models.agent_runner import GeneratedPrContent
from backend.core.shared.models.runner_recovery_operations import build_operation_intent
from backend.core.use_cases.agent_runner_commit import commit_runner_authored_paths
from backend.core.use_cases.agent_runner_publish import create_draft_pr, push_changes
from backend.core.use_cases.agent_runner_recovery import (
    execute_journaled_write,
    operation_marker,
)
from backend.core.use_cases.agent_runner_worktree_create import create_or_reuse_worktree
from backend.core.use_cases.issue_workspace import resolve_issue_branch
from backend.core.use_cases.run_agent_once import get_head_sha
from backend.core.use_cases.workflow_execution import (
    IWorkflowCapabilityExecutor,
    WorkflowExecutionContext,
    WorkflowExecutionOutcome,
    WorkflowInvocationPlan,
    WorkflowOutcomeUnknownError,
)
from backend.engines.agent_runner.workflow_runtime import (
    WorkflowRuntimeContext,
    is_unknown_workflow_write,
)


class WorkflowContentOutputAdapter(IWorkflowCapabilityExecutor):
    """把生成内容写入既有 Issue、PRD 与 Draft PR 目标。"""

    def __init__(self, runtime: WorkflowRuntimeContext) -> None:
        """保存外部操作与仓库文件所需的运行依赖。"""
        self._runtime = runtime

    def prepare(self, context: WorkflowExecutionContext) -> WorkflowInvocationPlan:
        """构造一次内容输出调用，执行前只解析持久调用身份。"""
        invocation_id = f"workflow:{context.execution.execution_id}:{context.attempt_index}"
        return WorkflowInvocationPlan(
            execute=lambda: self._write_content_output(context),
            invocation_id=invocation_id,
        )

    def _write_content_output(self, context: WorkflowExecutionContext) -> WorkflowExecutionOutcome:
        """根据显式 target 写入受支持的 Issue、PRD 或 Draft PR 产物。"""
        target_value = context.node.parameters.get("target")
        content_value = context.inputs.get("content")
        prepared_pr = None
        if target_value == "draft_pr":
            fields = content_value if isinstance(content_value, dict) else {}
            content_value = fields.get("body", content_value)
            if isinstance(content_value, str):
                prepared_pr = GeneratedPrContent(
                    title=str(fields.get("title") or self._runtime.issue.title),
                    body=content_value,
                    source=str(fields.get("source") or "workflow"),
                )
        if (
            not isinstance(target_value, str)
            or not isinstance(content_value, str)
            or not content_value.strip()
        ):
            raise ValueError("内容输出节点需要 target 和非空 content。")
        target_file_path = context.node.parameters.get("path")
        if target_value == "prd":
            path_value = context.inputs.get("path", target_file_path)
            if not isinstance(path_value, str) or not path_value.strip():
                raise ValueError("prd 目标必须提供仓库内相对路径。")
            safe_prd_path = _validate_prd_artifact_path(path_value)
            issue_worktree = self._worktree()
            if context.node.parameters.get("rework_handoff"):
                from backend.core.use_cases.create_prd_from_issue import (
                    CreatePrdFromIssueRequest,
                    PreparedPrd,
                    create_prd_from_issue,
                )

                runtime = self._runtime
                fresh_issue = runtime.github_client.get_issue(runtime.issue.number)
                prepared = PreparedPrd(
                    safe_prd_path,
                    content_value,
                    str(context.inputs.get("source", "workflow")),
                    str(context.inputs.get("previous_text", "")),
                )
                create_prd_from_issue(
                    request=CreatePrdFromIssueRequest(
                        repo_path=runtime.repository_root,
                        issue=fresh_issue,
                        config=runtime.config,
                        content_generator=runtime.content_generator,
                        queue_ready=True,
                        worktree_path=issue_worktree,
                        process_runner=runtime.process_runner,
                        prepared=prepared,
                    ),
                    github_client=runtime.github_client,
                )
                head = get_head_sha(issue_worktree, runtime.process_runner)
                return WorkflowExecutionOutcome(
                    result="created",
                    outputs={"path": safe_prd_path, "commit_sha": head},
                    current_commit=head,
                )
            self._write_repository_artifact(issue_worktree, safe_prd_path, content_value)
            commit_sha = commit_runner_authored_paths(
                issue_worktree,
                [safe_prd_path],
                f"docs: generate PRD for issue #{self._runtime.issue.number}",
                self._runtime.config,
                self._runtime.process_runner,
                expected_branch=resolve_issue_branch(
                    issue_worktree,
                    self._runtime.issue,
                    worktree_path=issue_worktree,
                ),
            )
            current_commit = commit_sha or get_head_sha(
                issue_worktree, self._runtime.process_runner
            )
            tree_result = self._runtime.process_runner.run(
                ["git", "rev-parse", "HEAD^{tree}"], cwd=issue_worktree, check=False
            )
            if tree_result.return_code != 0:
                raise RuntimeError("无法读取 PRD 成果的 Git tree。")
            return WorkflowExecutionOutcome(
                result="created",
                outputs={
                    "path": safe_prd_path,
                    "commit_sha": current_commit,
                    "tree_hash": tree_result.stdout.strip(),
                },
                current_commit=current_commit,
            )
        if target_value == "draft_pr":
            issue_worktree = self._worktree()
            push_changes(
                self._runtime.issue,
                issue_worktree,
                self._runtime.config,
                self._runtime.process_runner,
                github_client=self._runtime.github_client,
            )
            _branch, pr_url = create_draft_pr(
                self._runtime.issue,
                issue_worktree,
                self._runtime.config,
                self._runtime.github_client,
                self._runtime.process_runner,
                prepared_content=prepared_pr,
            )
            pr_match = re.search(r"/pull/(\d+)", pr_url)
            output_payload: dict[str, object] = {"pr_url": pr_url}
            if pr_match:
                output_payload["pr_number"] = int(pr_match.group(1))
            return WorkflowExecutionOutcome(result="created", outputs=output_payload)
        if target_value in {"issue", "prompt_issue"}:
            return self._create_issue_output(content_value)
        if target_value == "issue_body":
            return self._update_issue_body(content_value)
        raise ValueError(f"未知内容输出目标 {target_value!r}。")

    def _create_issue_output(self, content: str) -> WorkflowExecutionOutcome:
        """用稳定载荷身份和只读远端核对创建 Issue。"""
        operation_intent = build_operation_intent(
            repository_id=self._runtime.repository_id,
            issue_number=0,
            operation_kind="workflow_create_issue",
            target="issue:create",
            payload_text=content,
        )
        marked_body = f"{content.rstrip()}\n\n{operation_marker(operation_intent.operation_key)}"

        def find_created_url() -> str | None:
            remote_issues = self._runtime.github_client.list_issues_by_label(None, 500, state="all")
            return next(
                (
                    issue.url
                    for issue in remote_issues
                    if operation_marker(operation_intent.operation_key) in issue.body
                ),
                None,
            )

        try:
            issue_url = execute_journaled_write(
                recovery_store=self._recovery_store(),
                intent=operation_intent,
                send=lambda: self._runtime.github_client.create_issue(
                    title=_issue_title(content), body=marked_body, labels=[]
                ),
                reconcile=find_created_url,
            )
        except Exception as exc:
            if is_unknown_workflow_write(exc):
                raise WorkflowOutcomeUnknownError(str(exc)) from exc
            raise
        if not issue_url:
            raise WorkflowOutcomeUnknownError("Issue 创建已进入账本，但还没有可核对的 URL。")
        return WorkflowExecutionOutcome(
            result="created", outputs={"issue_url": issue_url, "issue_content": content}
        )

    def _update_issue_body(self, content: str) -> WorkflowExecutionOutcome:
        """更新当前 Issue 正文，并在正文中保存外部操作身份。"""
        operation_intent = build_operation_intent(
            repository_id=self._runtime.repository_id,
            issue_number=self._runtime.issue.number,
            operation_kind="workflow_update_issue_body",
            target=f"issue:{self._runtime.issue.number}:body",
            payload_text=content,
        )
        marked_body = f"{content.rstrip()}\n\n{operation_marker(operation_intent.operation_key)}"

        def reconcile_body() -> str | None:
            remote_issue = self._runtime.github_client.get_issue(self._runtime.issue.number)
            return (
                remote_issue.url
                if operation_marker(operation_intent.operation_key) in remote_issue.body
                else None
            )

        try:
            execute_journaled_write(
                recovery_store=self._recovery_store(),
                intent=operation_intent,
                send=lambda: (
                    self._runtime.github_client.edit_issue_body(
                        self._runtime.issue.number, marked_body
                    )
                    or self._runtime.issue.url
                ),
                reconcile=reconcile_body,
            )
        except Exception as exc:
            if is_unknown_workflow_write(exc):
                raise WorkflowOutcomeUnknownError(str(exc)) from exc
            raise
        return WorkflowExecutionOutcome(
            result="created",
            outputs={"issue_url": self._runtime.issue.url, "issue_content": content},
        )

    def _write_repository_artifact(
        self,
        worktree_path: Path,
        relative_path: str,
        content: str,
    ) -> None:
        """只在 Issue worktree 的待处理目录原子写入 PRD。"""
        safe_relative_path = _validate_prd_artifact_path(relative_path)
        repository_root = worktree_path.resolve()
        artifact_path = (repository_root / safe_relative_path).resolve()
        if not artifact_path.is_relative_to(repository_root):
            raise ValueError("工作流产物路径必须位于目标仓库内。")
        artifact_path.parent.mkdir(parents=True, exist_ok=True)
        if artifact_path.exists():
            if artifact_path.read_text(encoding="utf-8") == content:
                return
            raise FileExistsError(f"工作流产物已存在且内容不同：{safe_relative_path}。")
        temporary_path = artifact_path.with_name(f".{artifact_path.name}.{os.getpid()}.tmp")
        try:
            temporary_path.write_text(content, encoding="utf-8")
            temporary_path.replace(artifact_path)
        finally:
            if temporary_path.exists():
                temporary_path.unlink()

    def _worktree(self) -> Path:
        """创建或复用该 Issue 的既有隔离工作树。"""
        return create_or_reuse_worktree(
            self._runtime.repository_root,
            self._runtime.issue,
            self._runtime.config,
            self._runtime.process_runner,
        )

    def _recovery_store(self) -> IRunnerRecoveryStore | None:
        """取得已装配的严格外部操作账本。"""
        if self._runtime.recovery_store is not None:
            return self._runtime.recovery_store
        return getattr(self._runtime.github_client, "recovery_store", None)


def _validate_prd_artifact_path(relative_path: str) -> str:
    """只允许把模型生成的 PRD 写入仓库待处理目录。"""
    if "\\" in relative_path or "\x00" in relative_path:
        raise ValueError("PRD 路径必须使用仓库相对 POSIX 路径。")
    prd_path = PurePosixPath(relative_path)
    if (
        prd_path.is_absolute()
        or prd_path.parts[:2] != ("tasks", "pending")
        or len(prd_path.parts) < 3
        or ".." in prd_path.parts
        or prd_path.suffix != ".md"
    ):
        raise ValueError("PRD 路径必须位于 tasks/pending/ 下并以 .md 结尾。")
    return prd_path.as_posix()


def _issue_title(content: str) -> str:
    """从 Markdown 首行提取外部 Issue 标题。"""
    first_line = next(
        (line.strip().lstrip("# ") for line in content.splitlines() if line.strip()), ""
    )
    return first_line[:180] or "由 KedaCode 工作流生成的 Issue"


__all__ = ["WorkflowContentOutputAdapter", "_validate_prd_artifact_path"]
