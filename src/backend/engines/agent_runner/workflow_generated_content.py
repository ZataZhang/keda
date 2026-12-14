"""工作流内容节点与既有生成目标的适配。"""

import json
from dataclasses import dataclass, replace
from pathlib import Path

from backend.core.shared.models.agent_model_preset import ModelSelection
from backend.core.shared.models.agent_runner import AppConfig
from backend.core.use_cases.agent_runner_feedback import extract_prd_path
from backend.core.use_cases.agent_runner_pr_body_contract import with_pr_body_contract
from backend.core.use_cases.agent_runner_pr_fallback import build_pr_fallback_body
from backend.core.use_cases.agent_runner_validation import resolve_issue_evidence_relpath
from backend.core.use_cases.create_issue_from_prd_helpers import extract_acceptance_items
from backend.core.use_cases.create_issue_from_prompt import (
    build_prompt_fallback_body,
    derive_prompt_title,
)
from backend.core.use_cases.create_prd_from_issue import _build_fallback_prd, _resolve_prd_path
from backend.core.use_cases.generated_content import (
    build_issue_context,
    build_pr_context,
    generate_issue_content,
    generate_pr_content,
)
from backend.core.use_cases.generated_issue_prompt_content import (
    build_issue_prompt_context,
    generate_issue_prompt_content,
)
from backend.core.use_cases.generated_prd_content import build_prd_context, generate_prd_content
from backend.core.use_cases.issue_workspace import resolve_issue_branch
from backend.core.use_cases.workflow_execution import (
    WorkflowExecutionContext,
    WorkflowExecutionOutcome,
)
from backend.engines.agent_runner.workflow_content_output import _validate_prd_artifact_path
from backend.engines.agent_runner.workflow_runtime import WorkflowRuntimeContext


def content_target_name(target: str, issue_body: str) -> str:
    """将工作流内容目标映射到仓库生成配置。"""
    if target == "prd":
        return "prd_from_issue"
    if target == "draft_pr":
        return "draft_pr"
    if target != "prompt_issue" and extract_prd_path(issue_body):
        return "issue_from_prd"
    return "issue_from_prompt"


@dataclass(frozen=True)
class WorkflowContentRequest:
    """一次工作流内容生成实际绑定的仓库和运行参数。"""

    runtime: WorkflowRuntimeContext
    config: AppConfig
    workspace: Path
    agent_config: dict[str, object]
    selection: ModelSelection | None


def generate_workflow_content(
    context: WorkflowExecutionContext, request: WorkflowContentRequest
) -> WorkflowExecutionOutcome:
    """通过目标专用入口生成内容，返回正文与生成来源。"""
    runtime = request.runtime
    issue = runtime.issue
    workspace = request.workspace
    config = request.config
    target = str(context.node.parameters.get("content_target") or "issue")
    upstream = context.inputs.get("context")
    prompt = str(context.inputs.get("prompt") or issue.body or issue.title)
    context_parts = []
    if upstream:
        context_parts.append(json.dumps(upstream, ensure_ascii=False))
    if instructions := context.node.parameters.get("instructions"):
        context_parts.append(str(instructions))
    context_text = "\n\n".join(context_parts)
    if context_text:
        prompt += "\n\n" + context_text
    prd_anchor = extract_prd_path(issue.body) if target in {"issue", "issue_body"} else None
    target_name = content_target_name(target, issue.body)
    settings = config.generated_content
    if target_name == "draft_pr":
        settings = with_pr_body_contract(settings, issue.body)
    target_settings = getattr(settings, target_name)
    if context_text and target_name == "issue_from_prd":
        # 目标提示是 format 模板，绑定值中的花括号须保持字面量。
        literal_context = context_text.replace("{", "{{").replace("}", "}}")
        target_settings = replace(
            target_settings,
            prompt=f"{target_settings.prompt}\n\n工作流讨论与要求：\n{literal_context}",
        )
    settings = replace(
        settings,
        **{target_name: replace(target_settings, agent=str(request.agent_config["agent"]))},
    )
    options = dict(
        config=settings,
        generator=runtime.content_generator,
        cwd=workspace,
        model_selection=request.selection,
    )
    outputs: dict[str, object] = {"effective_agent": request.agent_config}
    if target == "prd":
        if isinstance(upstream, dict) and upstream.get("issue_url"):
            prefix = issue.url.rsplit("/", 1)[0] + "/"
            target_url = str(upstream["issue_url"])
            if not target_url.startswith(prefix) or not target_url[len(prefix) :].isdigit():
                raise ValueError("PRD 上游 Issue 地址不属于当前仓库。")
            issue = runtime.github_client.get_issue(int(target_url[len(prefix) :]))
        comments = runtime.github_client.list_issue_comments(issue.number, require_success=True)
        path = _resolve_prd_path(repo_path=workspace, issue=issue)
        relative_path = _validate_prd_artifact_path(path.relative_to(workspace).as_posix())
        existing = (workspace / relative_path).resolve()
        if not existing.is_relative_to(workspace.resolve()):
            raise ValueError("PRD 路径超出当前工作树。")
        previous_text = existing.read_text(encoding="utf-8") if existing.is_file() else ""
        prd_context = build_prd_context(
            issue=issue, comments=comments, existing_prd_text=previous_text, repo_path=workspace
        )
        generated = generate_prd_content(
            context=prd_context, fallback_prd_text=_build_fallback_prd(issue), **options
        )
        outputs.update(
            prd=generated.text,
            prd_path=relative_path,
            source=generated.source,
            previous_text=previous_text,
        )
    elif target == "draft_pr":
        branch = resolve_issue_branch(workspace, issue, worktree_path=workspace)
        pr_context = build_pr_context(
            issue=issue,
            branch=branch,
            base_branch=config.git.base_branch,
            worktree_path=workspace,
            process_runner=runtime.process_runner,
            target_config=settings.draft_pr,
        )
        fallback_body = build_pr_fallback_body(
            pr_context,
            resolve_issue_evidence_relpath(config, issue),
            workspace,
            runtime.process_runner,
        )
        generated = generate_pr_content(
            context=pr_context, fallback_title=issue.title, fallback_body=fallback_body, **options
        )
        outputs.update(
            draft_pr=generated.body,
            pr_content={
                "title": generated.title,
                "body": generated.body,
                "source": generated.source,
            },
            source=generated.source,
        )
    else:
        title = derive_prompt_title(prompt)
        fallback = build_prompt_fallback_body(prompt)
        if prd_anchor:
            path = (workspace / prd_anchor).resolve()
            if not path.is_relative_to(workspace.resolve()):
                raise ValueError("Issue 引用的 PRD 必须位于仓库内。")
            prd_text = path.read_text(encoding="utf-8")
            issue_context = build_issue_context(
                issue_type="feature",
                title=title,
                relative_prd_path=Path(prd_anchor),
                prd_text=prd_text,
                acceptance_items=extract_acceptance_items(prd_text),
            )
            generated = generate_issue_content(
                context=issue_context,
                fallback_title=title,
                fallback_body=f"{fallback}\n\n- PRD path: {prd_anchor}",
                **options,
            )
        else:
            prompt_context = build_issue_prompt_context(
                issue_type="feature",
                prompt_text=prompt,
                fallback_title=title,
                require_validation=False,
            )
            generated = generate_issue_prompt_content(
                context=prompt_context, fallback_title=title, fallback_body=fallback, **options
            )
        outputs["issue_body" if target == "issue_body" else "issue"] = (
            generated.body if target == "issue_body" else f"# {generated.title}\n\n{generated.body}"
        )
        outputs["source"] = generated.source
    return WorkflowExecutionOutcome(result="prd" if target == "prd" else "issue", outputs=outputs)
