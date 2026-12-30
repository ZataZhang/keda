"""Commit proxy for the agent runner.

Agent 和 runner 之间的 commit 协议文件路径。
Agent 将 commit message 写入此文件，runner 读取并执行实际 commit。
这样可以防止 agent 直接执行 git commit 绕过验证和安全检查。
"""

from __future__ import annotations

import hashlib
import json
import logging
import stat
from collections.abc import Callable, Sequence
from pathlib import Path

from backend.core.shared.interfaces.agent_runner import IGitHubClient, IProcessRunner
from backend.core.shared.models.agent_runner import (
    AppConfig,
    CommandResult,
    IssueSummary,
)
from backend.core.shared.models.publish_stage import PublishStage
from backend.core.shared.prd_checklist import parse_prd_checklist
from backend.core.shared.prd_contract_client import PrdContractError
from backend.core.use_cases.agent_runner_failure import RecoverableCommitRequestError
from backend.core.use_cases.agent_runner_feedback import (
    VerificationFailedError,
    _read_prd_text,
    ensure_verification_passed,
    failed_verification_results,
)
from backend.core.use_cases.agent_runner_git import (
    get_current_branch,
    get_head_sha,
    has_changes,
    list_changed_paths,
    list_stageable_paths,
    run_verification,
)
from backend.core.use_cases.agent_runner_prompt_handoffs import resolve_runner_prd_reference
from backend.core.use_cases.cross_repo_candidate_runtime import (
    CandidateCommitCheck,
    ensure_cross_repo_candidate_commit_ready,
    record_candidate_commit_verification,
)
from backend.core.use_cases.cross_repo_candidate_store import (
    CandidateStore,
    require_candidate_env_for_verification,
)

_logger = logging.getLogger(__name__)

_COMMIT_REQUEST_RELATIVE_PATH = Path(".agent-runner/commit-request.json")
WIP_CHECKPOINT_PREFIX = "[Agent][WIP] Issue #"
# 提交规范（docs/ai-standards/tooling.md）：subject ≤72 字符，why 写在正文。
_MAX_COMMIT_SUBJECT_LENGTH = 72
# agent 可以一次写入 subject + body，总长度仍设上限，避免把整份报告塞进提交信息。
_MAX_COMMIT_MESSAGE_LENGTH = 2000

EMPTY_COMMIT_REQUEST_MESSAGE = "Agent requested a commit but produced no file changes."

__all__ = [
    "EMPTY_COMMIT_REQUEST_MESSAGE",
    "WIP_CHECKPOINT_PREFIX",
    "EmptyCommitRequestError",
    "MissingCommitRequestError",
    "checkpoint_uncommitted_progress",
    "commit_requested_changes",
    "commit_runner_authored_paths",
    "default_commit_message",
    "describe_commit_failure",
    "read_commit_request",
    "remove_commit_request",
    "sanitize_commit_message",
    "unstage_changes",
    "wip_checkpoint_subject",
    "worktree_change_fingerprint",
]


class EmptyCommitRequestError(RecoverableCommitRequestError):
    """Agent 写了 commit-request 却没有任何实际文件改动。

    这是一个良性的空操作信号，而非真正的提交失败：调用方可据此区分
    "无内容可提交"（可安全收敛）与分支不匹配、禁改路径、验证失败等
    必须升级为硬失败的情况。继承 RuntimeError 以兼容既有的
    ``except RuntimeError`` 捕获逻辑。
    """

    def __init__(self, message: str = EMPTY_COMMIT_REQUEST_MESSAGE) -> None:
        """记录空的提交请求。

        Args:
            message: 失败描述，默认使用统一文案。
        """
        super().__init__(message)


def default_commit_message(issue: IssueSummary) -> str:
    """Build the fallback commit message for an Issue."""
    return f"[Agent] Issue #{issue.number}: {issue.title}"


def _commit_message_lines(raw_message: str) -> list[str]:
    """规范化提交请求的行：统一换行符、去掉行首尾空白、折叠连续空行、去掉首尾空行。"""
    normalized_text = raw_message.replace("\r\n", "\n").replace("\r", "\n")
    lines: list[str] = []
    for raw_line in normalized_text.split("\n"):
        line = raw_line.strip()
        if not line and (not lines or not lines[-1]):
            continue
        lines.append(line)
    while lines and not lines[-1]:
        lines.pop()
    return lines


def _bounded_commit_subject(first_line: str) -> tuple[str, str]:
    """收敛标题到规范长度，溢出内容回到正文，不在词中间丢字。"""
    if len(first_line) <= _MAX_COMMIT_SUBJECT_LENGTH:
        return first_line, ""
    break_index = first_line.rfind(" ", 0, _MAX_COMMIT_SUBJECT_LENGTH)
    if break_index <= 0:
        head = first_line[:_MAX_COMMIT_SUBJECT_LENGTH]
        return head, first_line[_MAX_COMMIT_SUBJECT_LENGTH:].lstrip()
    return first_line[:break_index], first_line[break_index + 1 :]


def _bounded_commit_message(subject: str, body_text: str) -> str:
    """拼 ``subject`` + 空行 + body，超总长时按整行丢弃而不是切在词中间。"""
    if not body_text:
        return subject
    message = f"{subject}\n\n{body_text}"
    if len(message) <= _MAX_COMMIT_MESSAGE_LENGTH:
        return message
    cut_index = message.rfind("\n", 0, _MAX_COMMIT_MESSAGE_LENGTH)
    return message[: cut_index if cut_index > 0 else _MAX_COMMIT_MESSAGE_LENGTH].rstrip()


def sanitize_commit_message(raw_message: object, issue: IssueSummary) -> str:
    """Return a commit message safe to pass to Git, keeping subject and body apart.

    commit proxy 原先把请求压成一行再截 200 字符：正文因此被拼进标题行，标题还在词中间
    被切断（Issue #326 巡查到的 ``71ab5aad``）。现在保留 agent 写的段落结构，只对标题做
    长度收敛并把溢出内容放回正文。

    Args:
        raw_message (object): commit request 里 ``commit_message`` 字段的原值。
        issue (IssueSummary): 当前 Issue，用于构造缺省提交信息。

    Returns:
        str: ``subject`` + 空行 + ``body`` 形式的提交信息；请求缺失或为空时返回缺省信息。
    """
    if not isinstance(raw_message, str):
        return default_commit_message(issue)
    message_lines = _commit_message_lines(raw_message)
    if not message_lines:
        return default_commit_message(issue)
    subject, subject_overflow = _bounded_commit_subject(message_lines[0])
    body_lines = [subject_overflow, *message_lines[1:]] if subject_overflow else message_lines[1:]
    return _bounded_commit_message(subject, "\n".join(body_lines).strip())


class MissingCommitRequestError(RecoverableCommitRequestError):
    """执行器留下改动但没有提供提交请求。"""


def describe_commit_failure(worktree_path: Path, prd_path: str | None, error: Exception) -> str:
    """提交请求缺失时保留当前 PRD 明示的验证阻塞。

    Args:
        worktree_path: 当前任务的工作树。
        prd_path: 任务引用的相对路径，可能已归档。
        error: 提交代理抛出的异常。

    Returns:
        阻塞原因、后续动作及提交错误。无法确认阻塞时只返回提交诊断。
    """
    protocol_detail = f"The runner could not process the commit request.\n{error}"
    if not prd_path or not isinstance(error, MissingCommitRequestError):
        return protocol_detail
    try:
        relative_path = resolve_runner_prd_reference(worktree_path, prd_path)
        content = _read_prd_text(worktree_path / relative_path)
        if content is not None:
            checklist = parse_prd_checklist(content)
            if checklist.acceptance_status == "validation_blocked" and checklist.validation_blocker:
                return (
                    f"PRD Validation blocker: {checklist.validation_blocker}\n"
                    f"Validation follow-up: {checklist.validation_follow_up}\n{protocol_detail}"
                )
    except (PrdContractError, ValueError, OSError):
        pass
    return protocol_detail


def read_commit_request(worktree_path: Path, issue: IssueSummary) -> str:
    """Read the agent's restricted commit request file."""
    request_path = worktree_path / _COMMIT_REQUEST_RELATIVE_PATH
    if not request_path.is_file():
        raise MissingCommitRequestError("Agent left uncommitted changes without a commit request.")
    with request_path.open("r", encoding="utf-8") as request_file:
        try:
            request_payload = json.load(request_file)
        except json.JSONDecodeError as exc:
            raise RecoverableCommitRequestError("Commit request must be valid JSON.") from exc
    if not isinstance(request_payload, dict):
        raise RecoverableCommitRequestError("Commit request must be a JSON object.")
    return sanitize_commit_message(request_payload.get("commit_message"), issue)


def remove_commit_request(worktree_path: Path) -> None:
    """Remove the transient agent commit request file from the worktree."""
    request_path = worktree_path / _COMMIT_REQUEST_RELATIVE_PATH
    if request_path.exists():
        request_path.unlink()
    request_directory = request_path.parent
    try:
        request_directory.rmdir()
    except OSError:
        pass


def _verification_left_unstaged_worktree_changes(
    worktree_path: Path,
    process_runner: IProcessRunner,
) -> bool:
    """Return whether anything ``git add -A`` would still stage survived a gate.

    调用方只用它决定「提交前要不要再补一次 ``git add -A``」，所以这里只看**尚未
    进索引**的残留；钩子自行 stage 过的内容已经在索引里，无需再补。判定口径刻意
    与 :func:`commit_requested_changes` 首次 ``git add -A`` 完全一致，覆盖两类：

    - **已跟踪文件的未暂存改动**：formatter / autofix 钩子就地重写的内容。
    - **未跟踪且未被 gitignore 的新文件**：门禁自己生成、又理应进仓库的产物
      （新增快照、golden 文件等）；``git diff`` 对这类文件完全无感。

    第二类是 ``check-test-flag`` 硬失败的根因：``just test`` 写 ``.last_tested_commit``
    用的路径集含「未跟踪且未 ignore」的文件，而 commit 钩子比对的是 staged 树。
    只补 ``git add -u`` 时这些新文件永远进不了索引，两棵树必然分叉，钩子给出的
    「请 ``git add -A`` 归一」恰好是 runner 漏做的那一步。被 gitignore 的产物两边
    都看不见，因此扩大口径不会把构建垃圾卷进提交。

    判断「门禁是否改写过文件」另有 :func:`_tracked_change_fingerprint`，
    两者语义不同，不要互相替换。

    Args:
        worktree_path: agent worktree 路径。
        process_runner: 命令执行器。

    Returns:
        仍有未暂存改动或未跟踪新文件时为 ``True``。

    Raises:
        RuntimeError: 无法读取 worktree 的改动或未跟踪文件状态时。
    """
    diff_result = process_runner.run(
        ["git", "diff", "--quiet"],
        cwd=worktree_path,
        check=False,
    )
    if diff_result.return_code == 1:
        return True
    if diff_result.return_code != 0:
        raise RuntimeError(
            f"Unable to inspect worktree changes after verification: {diff_result.stderr.strip()}"
        )
    untracked_files_result = process_runner.run(
        ["git", "ls-files", "--others", "--exclude-standard"],
        cwd=worktree_path,
        check=False,
    )
    if untracked_files_result.return_code != 0:
        raise RuntimeError(
            "Unable to inspect untracked worktree files after verification: "
            f"{untracked_files_result.stderr.strip()}"
        )
    return bool(untracked_files_result.stdout.strip())


def _tracked_change_fingerprint(
    worktree_path: Path,
    process_runner: IProcessRunner,
) -> str:
    """对已跟踪文件的工作区与暂存区内容取指纹，用于识别 autofix 钩子的改写。

    只看未暂存的 ``git diff`` 不足以覆盖所有自动改写型钩子：
    ``hooks/shared/archive_tasks.py`` 这类钩子改完文件会自行 ``git add``，工作区
    随即回到干净状态，未暂存 diff 毫无痕迹，门禁失败就会被误判成「真实 lint 错误」
    而跳过重试。因此把 ``git diff --cached`` 的暂存内容一并纳入指纹。

    Args:
        worktree_path: agent worktree 路径。
        process_runner: 命令执行器。

    Returns:
        工作区补丁与暂存区补丁拼接后的 SHA-256 摘要。

    Raises:
        RuntimeError: 无法读取 worktree 的 diff 状态时。
    """
    fingerprint = hashlib.sha256()
    for diff_command in (["git", "diff"], ["git", "diff", "--cached"]):
        diff_result = process_runner.run(diff_command, cwd=worktree_path, check=False)
        if diff_result.return_code != 0:
            raise RuntimeError(
                "Unable to inspect worktree changes after verification: "
                f"{diff_result.stderr.strip()}"
            )
        # 逐条摘要而非先拼接：门禁跑在 ``git add -A`` 之后，暂存补丁可能很大。
        fingerprint.update(diff_result.stdout.encode("utf-8"))
        fingerprint.update(b"\0")
    return fingerprint.hexdigest()


def worktree_change_fingerprint(
    worktree_path: Path,
    process_runner: IProcessRunner,
) -> str:
    """计算已跟踪和未跟踪工作树内容的摘要。

    提交门禁失败后，Runner 用该摘要判断后续恢复是否真正改变了检查输入。
    提交代理先执行 ``git add -A``，但外部钩子仍可能生成未跟踪文件，因此摘要也会
    包含未忽略的新文件路径与内容。

    Args:
        worktree_path: Agent 工作树路径。
        process_runner: 命令执行器。

    Returns:
        工作树当前差异内容的 SHA-256 摘要。

    Raises:
        RuntimeError: 无法读取已跟踪差异或未跟踪文件列表时。
        OSError: 无法读取未跟踪文件内容时。
    """
    fingerprint = hashlib.sha256()
    head_result = process_runner.run(
        ["git", "rev-parse", "HEAD"],
        cwd=worktree_path,
        check=False,
    )
    if head_result.return_code != 0:
        raise RuntimeError(
            f"Unable to inspect worktree HEAD for recovery progress: {head_result.stderr.strip()}"
        )
    fingerprint.update(head_result.stdout.strip().encode("utf-8"))
    fingerprint.update(_tracked_change_fingerprint(worktree_path, process_runner).encode("ascii"))
    untracked_result = process_runner.run(
        ["git", "ls-files", "--others", "--exclude-standard", "--full-name", "-z"],
        cwd=worktree_path,
        check=False,
    )
    if untracked_result.return_code != 0:
        raise RuntimeError(
            "Unable to inspect untracked worktree files for recovery progress: "
            f"{untracked_result.stderr.strip()}"
        )
    for relative_path in untracked_result.stdout.split("\0"):
        if not relative_path:
            continue
        fingerprint.update(relative_path.encode("utf-8", errors="surrogateescape"))
        fingerprint.update(b"\0")
        untracked_path = worktree_path / relative_path
        untracked_metadata = untracked_path.lstat()
        fingerprint.update(stat.S_IFMT(untracked_metadata.st_mode).to_bytes(2, "big"))
        fingerprint.update(stat.S_IMODE(untracked_metadata.st_mode).to_bytes(2, "big"))
        if stat.S_ISLNK(untracked_metadata.st_mode):
            fingerprint.update(b"symlink\0")
            fingerprint.update(
                untracked_path.readlink().as_posix().encode("utf-8", errors="surrogateescape")
            )
        elif stat.S_ISREG(untracked_metadata.st_mode):
            fingerprint.update(b"file\0")
            with untracked_path.open("rb") as untracked_file:
                while file_chunk := untracked_file.read(64 * 1024):
                    fingerprint.update(file_chunk)
        else:
            fingerprint.update(b"unreadable-or-missing\0")
    return fingerprint.hexdigest()


def _commit_with_autofix_recovery(
    worktree_path: Path,
    commit_message: str,
    config: AppConfig,
    process_runner: IProcessRunner,
) -> None:
    """提交 staged 改动，并从「自动修复型」pre-commit 钩子失败中恢复。

    某些 pre-commit 钩子（ruff-format、trailing-whitespace、end-of-file-fixer）
    会重写文件而非仅报告，导致首次 ``git commit`` 以 "files were modified by
    this hook" 失败。此处把这些钩子改写后的内容重新 stage 并重试一次；若第二次
    仍失败（例如补丁里有 ruff 报出的真实 lint 错误），底层抛出
    CommandFailedError，交由调用方上抛。

    根因层面的门禁一致性（验证命令应覆盖 ``git commit`` 的 pre-commit 钩子）
    由各仓库的 ``verification_commands`` 配置保证；本函数只负责对「自动改写型」
    钩子做一次幂等重试，避免纯格式化导致的偶发提交失败。
    """
    commit_command = ["git", "commit", "-m", commit_message]
    first_attempt = process_runner.run(commit_command, cwd=worktree_path, check=False)
    if first_attempt.return_code == 0:
        return
    if _verification_left_unstaged_worktree_changes(worktree_path, process_runner):
        # Imported locally to avoid a circular dependency with agent_runner_publish.
        from backend.core.use_cases.agent_runner_publish import validate_safe_changes

        validate_safe_changes(worktree_path, config, process_runner)
        process_runner.run(["git", "add", "-A"], cwd=worktree_path)
    # 用 check=True 重试：重新 stage 解决格式问题则提交成功；否则由底层抛出
    # 带 pre-commit 输出的 CommandFailedError。
    process_runner.run(commit_command, cwd=worktree_path, check=True)


def _run_commit_gate_with_autofix_retry(
    run_gate: Callable[[], list[CommandResult]],
    worktree_path: Path,
    config: AppConfig,
    process_runner: IProcessRunner,
) -> list[CommandResult]:
    """运行一道提交前门禁，对「自动改写型」钩子做一次幂等重试。

    pre-commit 里的 ruff-format / trailing-whitespace / end-of-file-fixer 等钩子
    会重写文件而非仅报告，并以非零码退出（"files were modified by this hook"）。
    这类失败是纯格式化、幂等可恢复的：把改写结果重新 stage 后再跑一次即可通过。
    仅当门禁首次非零却未改动任何跟踪文件（真实 lint/检查错误），或重新 stage 后
    第二次仍非零时，才返回失败结果，由调用方判为
    :class:`VerificationFailedError`。改动判定走
    :func:`_tracked_change_fingerprint`，因此同时覆盖「改写后自行 ``git add``」的
    钩子——这类钩子不会留下未暂存 diff，只看 ``git diff`` 会漏判。

    ``verification_commands`` 与 ``pre_commit_verification_command`` 两道门禁共用
    本函数。前者往往通过 ``just test`` / ``just lint`` 间接跑同一批 pre-commit
    钩子，且在 :func:`commit_requested_changes` 里排在更前面；只给后者加容错时，
    autofix 失败会在更早的那道门被直接判死（实证：freshai Issue #96 的 pre-PR
    review 补丁）。行为上与 :func:`_commit_with_autofix_recovery` 对 ``git commit``
    阶段 autofix 钩子的处理保持一致。

    Args:
        run_gate: 执行一次门禁的可调用对象，返回该次运行的命令结果列表。
        worktree_path: agent worktree 路径。
        config: Agent Runner 配置，用于重新 stage 前的禁改路径校验。
        process_runner: 命令执行器。

    Returns:
        最终一次运行的命令结果列表；全部 ``return_code == 0`` 表示通过。
    """
    fingerprint_before_gate = _tracked_change_fingerprint(worktree_path, process_runner)
    first_attempt_results = run_gate()
    if not failed_verification_results(first_attempt_results):
        return first_attempt_results
    if _tracked_change_fingerprint(worktree_path, process_runner) == fingerprint_before_gate:
        # 非零但未改动任何跟踪文件：真实的 lint/检查失败，交由调用方判失败。
        return first_attempt_results
    # autofix 钩子重写了文件：校验禁改路径后重新 stage，再跑一次确认是否只是格式化。
    # 这里刻意只用 ``-u``：本函数处理的是「autofix 就地重写已跟踪文件」，重跑门禁
    # 才是目的。门禁自己生成的未跟踪新文件由 :func:`commit_requested_changes` 提交
    # 前那道 :func:`_verification_left_unstaged_worktree_changes` 兜底补 ``-A``，
    # 不在这里提前卷入、以免把尚未跑过门禁的产物混进重试。
    # Imported locally to avoid a circular dependency with agent_runner_publish.
    from backend.core.use_cases.agent_runner_publish import validate_safe_changes

    _logger.info("Commit gate rewrote tracked files (autofix hook); re-staging and retrying once.")
    validate_safe_changes(worktree_path, config, process_runner)
    process_runner.run(["git", "add", "-u"], cwd=worktree_path)
    return run_gate()


def commit_requested_changes(
    issue: IssueSummary,
    worktree_path: Path,
    config: AppConfig,
    process_runner: IProcessRunner,
    *,
    expected_branch: str,
    publish_stage: PublishStage = PublishStage.NORMAL,
    github_client: IGitHubClient | None = None,
) -> list[CommandResult]:
    """Commit agent changes through the runner's restricted commit proxy.

    该函数是 runner 控制 commit 的关键安全门：
    1. 检查分支安全（防止 agent 切换到意外分支后提交）
    2. 从 commit-request 文件读取 message（agent 不直接执行 git commit）
    3. 检查 forbidden paths（防止敏感文件被修改）
    4. 先 stage 再运行验证（确保提交内容通过 lint/test）
    5. 最后执行 git commit

    Args:
        issue: 当前处理的 Issue。
        worktree_path: agent 工作的 git worktree 路径。
        config: Agent Runner 配置。
        process_runner: 命令执行器。
        expected_branch: 期望的分支名。
        github_client: 可选已注入的 GitHub 客户端；跨仓候选提交核对时优先复用。
        publish_stage: 发布档位；仅 :attr:`PublishStage.DIRECT` 会跳过第 4 步的
            staged 验证与 pre-commit 命令（安全门与受控提交本身照常执行），返回空结果。

    Returns:
        staging 后验证命令的结果列表。

    Raises:
        RuntimeError: 分支不匹配或 commit request 无效。
        EmptyCommitRequestError: 写了 commit request 但没有任何文件变更（良性空操作）。
        VerificationFailedError: staging 后验证未通过。
        subprocess.CalledProcessError: git add 或 git commit 命令失败。
    """
    current_branch = get_current_branch(worktree_path, process_runner)
    if not current_branch:
        raise RuntimeError("Refusing to commit: worktree is in detached HEAD state.")
    if current_branch != expected_branch:
        raise RuntimeError(f"Refusing to commit on unexpected branch: {current_branch}")
    candidate_store = CandidateStore()
    ensure_cross_repo_candidate_commit_ready(
        worktree_path,
        issue,
        process_runner,
        CandidateCommitCheck(
            branch=expected_branch,
            github_client=github_client,
            repo_path=worktree_path,
        ),
    )
    commit_message = read_commit_request(worktree_path, issue)
    remove_commit_request(worktree_path)
    if not has_changes(worktree_path, process_runner):
        raise EmptyCommitRequestError()
    # Imported locally to avoid a circular dependency with agent_runner_publish.
    from backend.core.use_cases.agent_runner_publish import validate_safe_changes

    validate_safe_changes(worktree_path, config, process_runner)
    process_runner.run(["git", "add", "-A"], cwd=worktree_path)
    if publish_stage.skips_review_and_repo_verification and not candidate_store.is_required(
        worktree_path
    ):
        # 直发档：commit proxy 仍是唯一提交路径，分支/禁改路径/干净度检查全部照常，
        # 只是不再跑仓库配置的验证命令与 pre-commit 命令（门禁转移到 PR 上的 CI）。
        _logger.info(
            "Direct-pr track (PublishStage.DIRECT): skipping staged verification and "
            "the pre-commit command for Issue #%d; the commit itself is still runner-made.",
            issue.number,
        )
        _commit_with_autofix_recovery(worktree_path, commit_message, config, process_runner)
        return []
    # 在 git commit 前再次运行验证，确保 staged 内容仍通过门禁。验证命令里常有
    # just test / just lint 这类会间接触发 pre-commit autofix 钩子的配方，因此与
    # 下面的 pre-commit 门禁一样先做一次重新 stage 重试；真实失败仍上抛，交由
    # Fix Agent / Recovery Agent 处理。
    verification_results = _run_commit_gate_with_autofix_retry(
        lambda: run_verification(worktree_path, config, process_runner),
        worktree_path,
        config,
        process_runner,
    )
    ensure_verification_passed(verification_results)
    # 如果目标仓库配置了额外的 pre-commit 检查命令（如完整 pre-commit run），
    # 在 git commit 前主动执行一次。这样 pre-commit hook 失败会作为
    # VerificationFailedError 进入 Fix Agent，而不是裸的 CalledProcessError。
    pre_commit_command = config.runner.pre_commit_verification_command
    if pre_commit_command:
        _logger.info(
            "Running configured pre-commit verification command for Issue #%d",
            issue.number,
        )
        from backend.core.shared.interfaces.agent_runner import CANDIDATE_CHILD_ENV_PROFILE

        candidate_commit_env = require_candidate_env_for_verification(worktree_path)
        pre_commit_results = _run_commit_gate_with_autofix_retry(
            lambda: [
                process_runner.run(
                    ["bash", "-c" if candidate_commit_env else "-lc", pre_commit_command],
                    cwd=worktree_path,
                    check=False,
                    **(
                        {
                            "env_profile": CANDIDATE_CHILD_ENV_PROFILE,
                            "env_overrides": candidate_commit_env,
                        }
                        if candidate_commit_env
                        else {}
                    ),
                )
            ],
            worktree_path,
            config,
            process_runner,
        )
        if failed_verification_results(pre_commit_results):
            raise VerificationFailedError(pre_commit_results)
    if _verification_left_unstaged_worktree_changes(worktree_path, process_runner):
        # Imported locally to avoid a circular dependency with agent_runner_publish.
        from backend.core.use_cases.agent_runner_publish import validate_safe_changes

        validate_safe_changes(worktree_path, config, process_runner)
        process_runner.run(["git", "add", "-A"], cwd=worktree_path)
    _commit_with_autofix_recovery(worktree_path, commit_message, config, process_runner)
    record_candidate_commit_verification(worktree_path, process_runner, True)
    return verification_results


def unstage_changes(
    worktree_path: Path,
    process_runner: IProcessRunner,
    *,
    check: bool = True,
) -> None:
    """Reset the Git index after a staged verification failure.

    Args:
        worktree_path: 需要重置索引的 worktree 路径。
        process_runner: 命令执行器。
        check: 索引重置失败是否抛出。重试循环传 ``False``：清索引只是重试前的
            best-effort 清理，不该让一次 git 抖动把剩余恢复轮次升级成硬失败。
    """
    process_runner.run(["git", "reset", "--mixed"], cwd=worktree_path, check=check)


def checkpoint_uncommitted_progress(
    issue: IssueSummary,
    worktree_path: Path,
    config: AppConfig,
    process_runner: IProcessRunner,
    *,
    expected_branch: str,
) -> str | None:
    """把 agent 的在途改动提交成 WIP checkpoint，使其能跨 claim 续作。

    当交付门禁（verification / PRD / 证据）尚未全部满足、整轮尝试即将失败时，
    agent 已经产出的改动仍然有价值。把它们提交成 checkpoint，让进度落在本地
    分支上，被下一次 claim 在已提交基础上继续推进，而不是随失败被丢弃
    （worktree 复用 / 重置只保留已提交内容）。

    与正常 commit proxy（:func:`commit_requested_changes`）的区别：

    - 不要求 ``.agent-runner/commit-request.json``：agent 可能在写入提交请求前
      就耗尽预算，此处直接保存在途改动（含新增文件）。
    - 跳过 pre-commit hooks（在途工作可能还不通过 lint）。
    - **隔离禁改路径**：只 stage 非禁改路径并提交,把禁改文件留在工作区不入历史。
      旧实现一旦发现禁改路径就整块放弃 checkpoint,导致最该保住的在途代码也被
      丢掉;现在改为保住安全部分,禁改文件交人工/下一次处理。全部都是禁改路径时
      没有可提交内容,返回 ``None``。
    - **只用可 stage 的路径构造 pathspec**（:func:`list_stageable_paths`）：已 staged
      的重命名源路径（如 PRD 归档 ``git mv`` 留下的 ``tasks/pending/*.md``）与已
      staged 的删除在工作区和 index 里都不存在,``git add`` 会因此整条失败,把在途
      代码一并丢掉。这些内容已在 index 中,``git commit`` 仍会带上。

    正常发布门禁（``_reuse_existing_local_commit`` / publication）仍会拦截未完成的
    工作，所以 checkpoint 不会经由成功路径被推送。**唯一的例外**是 recovery 耗尽后的
    失败交接（``agent_runner_issue_handlers._record_failure_handoff``）：它会带着这个
    WIP 快照发布一个 Draft PR 供人审阅，并为此显式放宽归档那一项检查。该例外不放松任何
    其它安全检查，也不给 PR 任何验收态——缺 ``validation/verifier-passed`` 时既有签核 /
    合并 / 归档门禁照常拒绝，因此快照仍然**永远不会被合入**。

    Args:
        issue: 当前处理的 Issue。
        worktree_path: agent 工作的 git worktree 路径。
        config: Agent Runner 配置（用于 forbidden-path 判定）。
        process_runner: 命令执行器。
        expected_branch: 期望的分支名；分支不匹配时拒绝提交。

    Returns:
        新 checkpoint commit 的 SHA；没有可安全提交的内容或分支异常时返回 ``None``。
    """
    if not has_changes(worktree_path, process_runner):
        return None
    current_branch = get_current_branch(worktree_path, process_runner)
    if not current_branch or current_branch != expected_branch:
        return None
    # 禁改路径判定必须先于 staging,以便把它们排除在 checkpoint 之外。
    # Imported locally to avoid a circular dependency with agent_runner_publish.
    from backend.core.use_cases.agent_runner_publish import is_forbidden_path

    # 审计口径要看重命名的两端（把 secret 移出 secrets/ 也必须被发现）,因此
    # excluded_paths 用 ``list_changed_paths``。
    changed_paths = list_changed_paths(worktree_path, process_runner)
    # staging 口径只能用 ``git add`` 仍能匹配的子集:PRD 归档门禁
    # (``ensure_prd_delivery_ready``) 的 ``git mv tasks/pending/x.md
    # tasks/archive/x.md`` 之后,源路径在工作区和 index 里都已不存在,把它留在
    # pathspec 里会让整条 git add 以 exit 128 失败——连 agent 真正的在途改动一起
    # 丢掉,而归档后才失败的尝试（如 RV 证据门禁）恰恰最需要这个续作点。
    safe_paths = [
        stageable_path
        for stageable_path in list_stageable_paths(worktree_path, process_runner)
        if not is_forbidden_path(stageable_path, config)
    ]
    if not safe_paths:
        # 在途改动全是禁改路径、或全都已在 index 里:没有需要新 stage 的内容。
        return None
    process_runner.run(["git", "add", "--", *safe_paths], cwd=worktree_path)
    checkpoint_message = wip_checkpoint_subject(issue.number)
    process_runner.run(
        ["git", "commit", "--no-verify", "-m", checkpoint_message],
        cwd=worktree_path,
    )
    excluded_paths = [
        changed_path for changed_path in changed_paths if is_forbidden_path(changed_path, config)
    ]
    if excluded_paths:
        _logger.warning(
            "Checkpoint for Issue #%d excluded %d forbidden path(s): %s",
            issue.number,
            len(excluded_paths),
            ", ".join(sorted(set(excluded_paths))),
        )
    return get_head_sha(worktree_path, process_runner)


def commit_runner_authored_paths(
    worktree_path: Path,
    relative_paths: Sequence[str],
    commit_message: str,
    config: AppConfig,
    process_runner: IProcessRunner,
    *,
    expected_branch: str,
) -> str | None:
    """Commit specific runner-authored paths (e.g. a generated PRD).

    与 agent commit proxy（:func:`commit_requested_changes`）的区别：本函数用于
    runner 直接产出、而非 agent 产出的文件改动，因此既不要求
    ``.agent-runner/commit-request.json``，也不运行 ``verification_commands``
    门禁——提交对象是文档（如生成的 PRD），不是需要 lint/test 的实现代码。

    仍保留两道安全门：提交前校验分支（防止落到非预期分支），并执行
    forbidden-path 校验（禁改路径绝不进历史）。``git commit`` 的 pre-commit
    钩子若改写文件，由 :func:`_commit_with_autofix_recovery` 重新 stage 后重试。

    Args:
        worktree_path: 目标 git worktree 路径。
        relative_paths: 相对 worktree 的待提交路径（如 ``tasks/pending/x.md``）。
        commit_message: 提交信息。
        config: Agent Runner 配置（用于 forbidden-path 校验）。
        process_runner: 命令执行器。
        expected_branch: 期望的分支名；分支不匹配时拒绝提交。

    Returns:
        新提交的 SHA；没有任何内容被 stage（如原地重写产出相同文本）时返回
        ``None``。

    Raises:
        RuntimeError: worktree 处于 detached HEAD 或分支不匹配。
    """
    current_branch = get_current_branch(worktree_path, process_runner)
    if not current_branch:
        raise RuntimeError("Refusing to commit: worktree is in detached HEAD state.")
    if current_branch != expected_branch:
        raise RuntimeError(f"Refusing to commit on unexpected branch: {current_branch}")
    process_runner.run(
        ["git", "add", "--", *relative_paths],
        cwd=worktree_path,
    )
    # 仅当确有 staged 改动才提交：``git diff --cached --quiet`` 返回 0 表示无暂存
    # 差异（例如重写产出与现有 PRD 完全一致），此时直接返回 None 视为 no-op。
    staged_diff = process_runner.run(
        ["git", "diff", "--cached", "--quiet"],
        cwd=worktree_path,
        check=False,
    )
    if staged_diff.return_code == 0:
        return None
    # Imported locally to avoid a circular dependency with agent_runner_publish.
    from backend.core.use_cases.agent_runner_publish import validate_safe_changes

    validate_safe_changes(worktree_path, config, process_runner)
    _commit_with_autofix_recovery(worktree_path, commit_message, config, process_runner)
    return get_head_sha(worktree_path, process_runner)


def wip_checkpoint_subject(issue_number: int) -> str:
    """返回提交与续跑共用的任务检查点标题。

    Args:
        issue_number: 当前任务编号。

    Returns:
        明确标注不可合并的检查点标题。
    """
    return (
        f"{WIP_CHECKPOINT_PREFIX}{issue_number} checkpoint "
        "(delivery gates not yet satisfied; not for merge)"
    )
