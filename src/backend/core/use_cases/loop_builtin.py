"""内置巡检配方的生成与显式注册，复用现有 loop 调度和持久化。"""

from __future__ import annotations

import re
import shlex
from dataclasses import dataclass
from datetime import datetime, timezone

from backend.core.shared.models.agent_labels import HUMAN_TAKEN_OVER
from backend.core.shared.interfaces.loop_scheduler import ILoopStateStore
from backend.core.shared.models.agent_runner import RepositoryRunContext
from backend.core.shared.models.loop import LoopSchedule, LoopTask
from backend.core.use_cases.agent_runner_repository_local import load_agent_runner_local_settings
from backend.core.use_cases.issue_prd_github_link import resolve_github_slug
from backend.core.use_cases.loop_create import LoopAlreadyExistsError, create_loop_from_recipe
from backend.core.use_cases.loop_recipe import parse_loop_recipe_text
from backend.core.use_cases.loop_scheduler import compute_next_fire


@dataclass(frozen=True)
class BuiltinLoopRequest:
    """显式启用内置 loop 时的注册选项。"""

    loop_id: str
    template_name: str
    schedule: LoopSchedule | None = None
    overwrite: bool = False


def render_blocker_monitor_recipe(context: RepositoryRunContext, *, loop_id: str) -> str:
    """按目标仓库和生效标签生成每 30 分钟的恢复巡检配方。

    Args:
        context: 已解析的目标仓库及其生效配置。
        loop_id: 用户选择的全局唯一 loop 标识。

    Returns:
        可由现有配方解析器读取的 Markdown。

    Raises:
        ValueError: 无法确定目标 GitHub 仓库。
    """
    identity = context.config.repositories.get(context.repo_id)
    local_settings = load_agent_runner_local_settings(context.repo_path)
    github_repo = (
        (identity.github_repo if identity else None)
        or (local_settings.github_repo if local_settings else None)
        or resolve_github_slug(context.repo_path)
    )
    if not github_repo or not re.fullmatch(r"[\w.-]+/[\w.-]+", github_repo):
        raise ValueError(
            "Cannot resolve GitHub owner/repo; configure repository github_repo first."
        )
    labels = context.config.labels
    # 把 stderr 纳入失败诊断，归一化为单行；失败仍造票，但不把 unknown 当作空队列。
    # 当队列非空且无读取错误时，用 (number, updatedAt) 指纹去重：目标未变化则置 needs_attention=0 跳过，
    # 避免巡检单关闭后每 30 分钟对同一批待人工处理 Issue 重复造票。
    fp_dir = "${XDG_CACHE_HOME:-$HOME/.cache}/kedacode/loop-fp"
    fp_file = f"{fp_dir}/{shlex.quote(loop_id)}.fp"
    exclusion = f"""map(select(all(.labels[]; (.name | ascii_downcase) != "{HUMAN_TAKEN_OVER}")))"""
    pre_command = (
        f"target={shlex.quote(github_repo)}; "
        "blocked=unknown; failed=unknown; state_read_error=none; "
        f"for pair in {shlex.quote('blocked:' + labels.blocked)} "
        f"{shlex.quote('failed:' + labels.failed)}; do "
        'state=${pair%%:*}; label=${pair#*:}; '
        'if count=$(gh issue list --repo "$target" --state open --label "$label" '
        f'--limit 1000 --json number,labels --jq \'{exclusion} | length\' 2>&1); then '
        'case "$count" in ""|*[!0-9]*) '
        'state_read_error="invalid count for $state"; count=unknown;; esac; '
        'else state_read_error="$state: $count"; count=unknown; fi; '
        'if [ "$state" = blocked ]; then blocked=$count; else failed=$count; fi; done; '
        'case "$blocked:$failed" in *unknown*) needs_attention=unknown;; '
        '*) needs_attention=$((blocked + failed));; esac; '
        'if [ "$state_read_error" = none ] && [ "$needs_attention" != unknown ] && [ "$needs_attention" -gt 0 ]; then '
        f'fp_b=$(gh issue list --repo "$target" --state open --label {shlex.quote(labels.blocked)} '
        '--limit 1000 --json number,updatedAt,labels '
        f"--jq '{exclusion} | sort_by(.number) | map(\"\\(.number):\\(.updatedAt)\") | join(\",\")' 2>/dev/null || true); "
        f'fp_f=$(gh issue list --repo "$target" --state open --label {shlex.quote(labels.failed)} '
        '--limit 1000 --json number,updatedAt,labels '
        f"--jq '{exclusion} | sort_by(.number) | map(\"\\(.number):\\(.updatedAt)\") | join(\",\")' 2>/dev/null || true); "
        'case "$fp_b$fp_f" in *:* ) '
        f'fp="b=$fp_b|f=$fp_f"; fp_file={fp_file}; '
        'if [ -f "$fp_file" ] && [ "$(cat "$fp_file" 2>/dev/null)" = "$fp" ]; then '
        'needs_attention=0; '
        'else mkdir -p "$(dirname "$fp_file")" && printf "%s" "$fp" > "$fp_file"; fi;; '
        'esac; fi; '
        "printf 'blocked_count=%s\\nfailed_count=%s\\nneeds_attention=%s\\n' "
        '"$blocked" "$failed" "$needs_attention"; '
        "printf 'state_read_error='; "
        'printf "%s" "$state_read_error" | tr "\\r\\n" "  " | cut -c 1-500'
    )
    metadata = {
        "id": loop_id,
        "schedule": "30m",
        "repo_id": context.repo_id,
        "managed_by": "agent-daemon",
        "issue_type": "bug",
        "agent": "auto",
        "queue_ready": "true",
        "output": "issue",
        "skip_when": "needs_attention=0",
        "pre_command": pre_command,
    }
    frontmatter_lines = [
        f"{key}: '{value.replace(chr(39), chr(39) * 2)}'"
        if key != "queue_ready"
        else f"{key}: {value}"
        for key, value in metadata.items()
    ]
    direct_pr_label = labels.direct_pr.strip()
    if direct_pr_label:
        escaped_direct_pr = direct_pr_label.replace("'", "''")
        frontmatter_lines.extend(["labels:", f"  - '{escaped_direct_pr}'"])
    frontmatter = "\n".join(frontmatter_lines)
    repo_selector = shlex.quote(context.repo_id)
    body = f"""# 任务恢复巡检 — {{{{date}}}}

目标：`{github_repo}`（repo_id: `{context.repo_id}`）。
触发时 `{labels.blocked}` 数量：{{{{blocked_count}}}}；
`{labels.failed}` 数量：{{{{failed_count}}}}；合计：{{{{needs_attention}}}}。
每类计数上限为 1000，达到上限时仍须分页读取全部目标。
查询诊断：{{{{state_read_error}}}}。

## 本轮如何结束

首次执行和重试都要按以下条件收尾。重试时先读回上轮结果，从未完成的步骤继续。
只要仍有获授权且可执行的操作，就继续执行；仅查询、列出下一步或报告未完成不能结束巡检。
只有巡检自身需要人工介入时才报告 `KC_PROGRESS` 的 `human_required`。目标任务需要人工决定时，在原任务交接或复用已有交接，继续处理其他目标。
单个目标缺少日志不等于队列读取失败。若已有明确的人工待决项，且当前证据确认没有变化，
在巡检摘要中注明证据缺口，沿用原交接并继续收尾，不重复留言或恢复目标。

- 两类队列均已成功读取，且无剩余工作或仅剩需人工决定的事项（已在原 Issue 留下证据与最小待决项）、无需提交仓库修复：
  将处置摘要和诊断证据写入本巡检 Issue 正文，关闭本巡检 Issue 并重新读取确认已关闭（不要把本巡检 Issue 自身标为 `{labels.blocked}` 留给维护者二次清理）。
  保持本巡检工作区干净，然后结束。本轮结果留在 Issue 中；即使收到 `no_commits` 重试提示，也不要为生成提交而创建证据文件、提交请求或 PR。
  初查限流但复查成功时，以复查结果为准。
- 队列本身仍无法完整读取（计数为 `unknown`）：写明缺失证据与错误诊断，保持本巡检 Issue 开启并标为
  `{labels.blocked}`，重新读取确认状态。读取失败不能视为空队列。
- 确有需要交付的仓库修复：提交实际修复并走 Draft PR，保持本巡检 Issue 开启至交付。
  修复 PR 使用 `Closes #<本巡检 Issue>`，未完成的目标仅用 `Addresses` / `Related to` 关联。

## 授权与处理范围

维护者通过显式注册本模板，授权诊断失败任务、修复范围明确且可验证的技术根因，
并在验证成功后恢复原任务。代码修改走仓库现有规范与 Draft PR 流程。
产品取舍、权限、密钥、受保护路径和外部审批需要人工决定，不能猜测或绕过。

1. 逐条 fresh read 当前 open 的 `{labels.blocked}` / `{labels.failed}` Issues；排除带
   `loop/{loop_id}` 的本巡检 Issue 和带 `{HUMAN_TAKEN_OVER}` 的人工接管任务。
   - 核对 Issue 和明确关联的 PR 时间线。若最新人工决定表明任务已由人工接管，
     立即停止跟进，不恢复、不重开、不重复交接。
   - 对每个关联 PR 比对当前 head SHA 和各项检查对应的 SHA。旧结果不能代表当前状态，
     当前检查未结束时等待，不重跑。
   - 对照最新 Attempt History 和对应的 `kc logs --repo-id {repo_selector} --issue <N>`。缺少证据时记录缺失来源与补查方法，
     不盲目恢复。仍在 `{labels.running}` 的任务交给停滞监控，不能仅凭日志沉默判定失败。
2. 计数为 unknown 时，先复现并诊断 GitHub 访问故障，保留错误证据，不能据此重试任务。
3. 对失败任务分类：发布收尾使用 `kc recover --repo-id {repo_selector} --issue <N>`；
   执行失败须先修复根因并验证，再按恢复流程重新排队。禁止无依据地反复重试。
   恢复命令须在原任务对应 worktree 中执行，先核对 Issue 和分支，不能冒用本巡检的分支。
4. 技术阻塞修复并验证后，用 `kc blocked-continue --repo-id {repo_selector} --issue <N>`
   恢复原任务并读回状态。需要人工决定时，在原 Issue 留下证据和最小待决项，原 Issue 保留
   `{labels.blocked}`；本巡检 Issue 写入处置摘要后直接关闭，不再额外挂起一个阻塞 Issue 占位
   （后续由 `pre_command` 指纹去重避免对未变化的队列重复造票）。
5. 将处置摘要写进本巡检 Issue 正文：目标 Issue/PR、根因、修复、验证结果、最新状态及
   待决事项。先与上一轮摘要比较；相同输入且无新进展时复用原摘要，不新增重复交接。

空队列由 pre_command 跳过，不创建 Issue、不调用 Agent。后台 `kc daemon` 停止时不调度；
上一轮巡检 Issue 未关闭时暂停后续轮次。停用使用 `kc loop cancel {loop_id}`。
"""
    return f"---\n{frontmatter}\n---\n\n{body}"


def create_builtin_loop(
    request: BuiltinLoopRequest,
    *,
    context: RepositoryRunContext,
    state_store: ILoopStateStore,
) -> LoopTask:
    """生成仓库内置配方并注册；不覆盖已有配方文件，不启动 daemon。

    Args:
        request: 模板、标识和调度选项。
        context: 已注册且启用的仓库上下文。
        state_store: 调度状态存储。

    Returns:
        注册成功的 loop。

    Raises:
        ValueError: 模板、标识或调度不合法。
        FileExistsError: 配方已存在，应改用 ``--recipe`` 注册。
        LoopAlreadyExistsError: 同名任务已注册且未允许替换。
        OSError: 无法写入配方或调度状态。
    """
    if request.template_name != "blocker-monitor":
        raise ValueError(f"Unknown loop template: {request.template_name!r}; use blocker-monitor.")
    recipe_text = render_blocker_monitor_recipe(context, loop_id=request.loop_id)
    recipe_path = context.repo_path / "tasks" / "loops" / f"{request.loop_id}.md"
    recipe = parse_loop_recipe_text(
        recipe_text, source_path=recipe_path, agents=context.config.agents
    )
    compute_next_fire(request.schedule or recipe.schedule, after=datetime.now(timezone.utc))
    state_store.load()
    if state_store.get_task(request.loop_id) is not None and not request.overwrite:
        raise LoopAlreadyExistsError(f"Loop '{request.loop_id}' is already registered.")
    recipe_path.parent.mkdir(parents=True, exist_ok=True)
    with recipe_path.open("x", encoding="utf-8") as recipe_file:
        recipe_file.write(recipe_text)
    try:
        return create_loop_from_recipe(
            recipe_path,
            state_store=state_store,
            schedule=request.schedule,
            overwrite=request.overwrite,
            agents=context.config.agents,
        )
    except Exception:
        recipe_path.unlink()
        raise
