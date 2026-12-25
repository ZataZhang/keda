"""发现 PRD 重写工单，在专用图中准备工作树、生成并发布。"""

from __future__ import annotations

import logging
from backend.core.shared.models.agent_labels import is_human_controlled
from backend.core.shared.interfaces.workflow import WorkflowIssueActiveError
from backend.core.use_cases.workflow_execution import WorkflowOutcomeUnknownError
from backend.core.use_cases.workflow_bound_steps import DeliveryTarget, run_bound_steps
from backend.core.shared.models.agent_runner import IssueSummary

from backend.core.use_cases.agent_runner_orchestrate import create_or_reuse_worktree
from backend.core.use_cases.agent_runner_orchestration_models import PrdReworkRequest
from backend.core.use_cases.agent_runner_workflow import issue_matches_claim_authors
from backend.core.use_cases.create_prd_from_issue import (
    CreatePrdFromIssueRequest,
    prepare_issue_prd,
    publish_issue_prd,
)

_logger = logging.getLogger(__name__)

# 在被派发前由 ``agent_runner_orchestrate._orchestration_runtime_module``
# 从 orchestrate 的命名空间同步过来（与 runtime / issue_handlers 同一套机制，
# 保持单一补丁中枢，测试与集成方仍在 ``agent_runner_orchestrate`` 上替换）。
RUNTIME_DEPENDENCY_NAMES = ("create_or_reuse_worktree",)


def process_prd_rework_issues(request: PrdReworkRequest) -> None:
    """处理标记为 PRD rework 的 Issue。

    ready 执行前为每个 Issue 建/复用 ``kc/<owner>/<repo>/issue-<N>`` worktree，生成/重写 PRD，
    提交到对应分支并经 draft PR 发布，再更新 Issue；失败只记录并继续，不影响主工作树和 ready 队列。

    Args:
        repo_path: 目标仓库路径。
        config: 应用配置。
        github_client: GitHub 客户端。
        process_runner: git 命令执行器（建/复用 worktree、commit、push）。
        content_generator: 可选的 AI 内容生成器。
        max_issues: 本轮最多处理的 rework-prd Issue 数量。
    """
    config = request.config
    github_client = request.github_client
    issues = [
        issue
        for issue in github_client.list_rework_prd_issues(
            config.labels.rework_prd,
            limit=request.max_issues,
        )
        if not is_human_controlled(issue.labels)
        and issue_matches_claim_authors(issue, config, github_client=github_client)
    ]
    for issue in issues:
        _logger.info("Processing PRD rework for Issue #%d: %s", issue.number, issue.title)
        try:
            _run_prd_rework(request, issue)
        except (WorkflowIssueActiveError, WorkflowOutcomeUnknownError) as exc:
            _logger.warning("PRD #%d 正被处理或需要核对：%s", issue.number, exc)
        except Exception as exc:  # noqa: BLE001 - isolate PRD rework failures.
            _logger.exception("PRD rework failed for Issue #%d", issue.number)
            try:
                github_client.edit_issue_labels(
                    issue.number,
                    add=[config.labels.failed],
                    remove=[config.labels.rework_prd],
                )
            except Exception as label_exc:  # noqa: BLE001 - best-effort label update.
                _logger.error(
                    "Failed to mark Issue #%d as %s: %s",
                    issue.number,
                    config.labels.failed,
                    label_exc,
                )
            try:
                github_client.comment_issue(
                    issue.number,
                    f"PRD generation failed: {exc}\n\n"
                    "Please review the error and re-add the "
                    f"`{config.labels.rework_prd}` label to retry.",
                )
            except Exception as comment_exc:  # noqa: BLE001 - best-effort comment.
                _logger.error(
                    "Failed to comment on Issue #%d PRD failure: %s",
                    issue.number,
                    comment_exc,
                )


def _run_prd_rework(request: PrdReworkRequest, issue: IssueSummary) -> None:
    """工单进入 ready 之前必须确认 PRD 发布已完成。"""
    generation = None
    prepared = None

    def workspace() -> str:
        nonlocal generation
        worktree_path = create_or_reuse_worktree(
            request.repo_path, issue, request.config, request.process_runner
        )
        generation = CreatePrdFromIssueRequest(
            repo_path=request.repo_path,
            issue=issue,
            config=request.config,
            generated_content_config=request.config.generated_content,
            content_generator=request.content_generator,
            queue_ready=True,
            worktree_path=worktree_path,
            process_runner=request.process_runner,
        )
        return "passed"

    def generate() -> str:
        nonlocal prepared
        if generation is None:
            raise RuntimeError("未取得 PRD 工作树。")
        prepared = prepare_issue_prd(generation, request.github_client)
        return "passed"

    def publish() -> str:
        if generation is None or prepared is None:
            raise RuntimeError("没有待发布的 PRD。")
        publish_issue_prd(generation, request.github_client, prepared)
        return "passed"

    run_bound_steps(
        "prd-rework",
        {"workspace": workspace, "generate": generate, "publish": publish},
        request=DeliveryTarget(issue, request.repo_path, request.repo_id),
    )
