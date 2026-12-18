"""在临时工作树中冻结入队材料，保留跨进程可核对的发布身份。"""

from __future__ import annotations

import difflib
import hashlib
import json
import logging
import re
import tempfile
from dataclasses import asdict, dataclass
from pathlib import Path
from uuid import uuid4

from backend.core.shared.interfaces.agent_runner import IGitHubClient, IProcessRunner
from backend.core.use_cases.agent_runner_prompt_handoffs import extract_prd_path
from backend.core.use_cases.create_issue_from_prd_helpers import (
    ISSUE_LINK_LINE_RE,
    IssueFromPrdRequest,
)
from backend.core.use_cases.issue_prd_companions import PublicationCompanions
from backend.core.use_cases.issue_prd_github_link import parse_github_slug_from_url

_logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class PublicationSnapshot:
    """保存选定材料的 Git 树及原稿指纹，不把整个本地索引带入发布。"""

    token: str
    base: str
    tree: str
    source_digest: str
    paths: tuple[str, ...]
    prd_path: str
    merged_text: str
    queue_ready: bool
    original_draft: str | None = None
    revised_draft: str | None = None

    @property
    def marker(self) -> str:
        """给创建结果未知的请求提供唯一的远端核对依据。"""
        return f"<!-- kc:submission {self.token} -->"

    def validate_source(self, repo: Path, issue_url: str | None = None) -> None:
        """只允许当前请求产生的依赖与链接回写，不消费后续草稿。"""
        text = (repo / self.prd_path).read_text(encoding="utf-8")
        if issue_url:
            text = text.replace(f"\n\n- GitHub Issue: {issue_url}\n", "\n", 1)
            text = text.removeprefix(f"- GitHub Issue: {issue_url}\n")
            if self.original_draft is not None and text == self.revised_draft:
                text = self.original_draft
        if _source_digest(repo, text, self.paths) != self.source_digest:
            raise ValueError(
                f"{self.prd_path}: different content in draft or attachments; remote content was preserved."
            )

    def stage(self, target: Path, runner: IProcessRunner) -> None:
        """从预检树中只恢复显式选择的配套文件。"""
        if not self.paths:
            return
        runner.run(
            [
                "git",
                "--literal-pathspecs",
                "restore",
                "--source=" + self.tree,
                "--staged",
                "--worktree",
                "--",
                *self.paths,
            ],
            cwd=target,
        )


def _source_digest(repo: Path, text: str, paths: tuple[str, ...]) -> str:
    digest = hashlib.sha256(text.rstrip("\n").encode())
    for name in paths:
        source = repo / name
        if not source.is_file() or source.resolve() != repo.resolve() / name:
            raise ValueError(f"Invalid companion file: {name}")
        digest.update(b"\0" + name.encode() + b"\0" + hashlib.sha256(source.read_bytes()).digest())
    return digest.hexdigest()


def snapshot_path(repo: Path, remote: str, relative: Path, runner: IProcessRunner) -> Path:
    """在 Git 元数据目录保存未完成请求，按远端与 PRD 路径隔离。"""
    common = Path(runner.run(["git", "rev-parse", "--git-common-dir"], cwd=repo).stdout.strip())
    url = runner.run(["git", "config", "--get", f"remote.{remote}.url"], cwd=repo).stdout.strip()
    key = hashlib.sha256(f"{url}\0{relative.as_posix()}".encode()).hexdigest()
    return repo / common / "kc-prd-submissions" / f"{key}.json"


def load_snapshot(path: Path) -> PublicationSnapshot | None:
    """读取本机创建凭据，损坏时禁止猜测并再发创建请求。"""
    if not path.is_file():
        return None
    fields = json.loads(path.read_text(encoding="utf-8"))
    fields["paths"] = tuple(fields["paths"])
    return PublicationSnapshot(**fields)


def reserve_submission(path: Path, snapshot: PublicationSnapshot) -> None:
    """在发送创建请求之前排他落盘，防止同一工作区并发建单。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("x", encoding="utf-8") as stream:
        json.dump(asdict(snapshot), stream, ensure_ascii=False)


def find_submission(
    client: IGitHubClient, relative: Path, snapshot: PublicationSnapshot | None
) -> int | None:
    """远端按路径查重，未决请求只有原标记唯一匹配时才能接续。"""
    candidates = [
        issue
        for issue in client.list_repository_items(state="open")
        if "source/prd" in issue.labels and extract_prd_path(issue.body) == relative.as_posix()
    ]
    if not candidates and snapshot is None:
        return None
    if (
        len(candidates) == 1
        and snapshot
        and snapshot.marker in candidates[0].body
        and "/issues/" in candidates[0].url
    ):
        return candidates[0].number
    numbers = ", ".join(f"#{issue.number}" for issue in candidates) or "unknown"
    raise ValueError(
        f"{relative}: publication identity unresolved ({numbers}); check the original Issue before retrying."
    )


def prepare_snapshot(
    request: IssueFromPrdRequest,
    relative: Path,
    companions: PublicationCompanions,
    runner: IProcessRunner,
) -> PublicationSnapshot:
    """在创建 Issue 前按共同祖先合并，生成正文与附件使用同一份快照。"""
    repo = request.repo_path
    name = relative.as_posix()
    original = (repo / relative).read_text(encoding="utf-8")
    digest = _source_digest(repo, original, companions.paths)
    token = uuid4().hex
    ref = f"refs/kc/prd-preflight/{token}"
    runner.run(
        [
            "git",
            "fetch",
            "--no-write-fetch-head",
            request.git_remote,
            f"refs/heads/{request.git_base_branch}:{ref}",
        ],
        cwd=repo,
    )
    try:
        base = runner.run(["git", "rev-parse", ref], cwd=repo).stdout.strip()
        with tempfile.TemporaryDirectory(prefix="kc-prd-plan-") as scratch:
            target = Path(scratch) / "checkout"
            runner.run(["git", "worktree", "add", "--detach", str(target), base], cwd=repo)
            try:
                selection = PublicationCompanions((name, *companions.paths))
                try:
                    selection.stage(repo, target, runner)
                except Exception as exc:
                    conflicts = runner.run(
                        ["git", "diff", "--name-only", "--diff-filter=U"], cwd=target, check=False
                    ).stdout.strip()
                    raise ValueError(
                        f"PRD merge conflict: {conflicts or name}. Both copies preserved. {exc}"
                    ) from exc
                merged = target / name
                if merged.resolve() != target.resolve() / name or not merged.is_file():
                    raise ValueError(f"Missing or unsafe merged PRD: {name}")
                merged_text = merged.read_text(encoding="utf-8")
                if any(ISSUE_LINK_LINE_RE.match(line) for line in merged_text.splitlines()):
                    raise ValueError(f"{name}: remote PRD already links to another Issue.")
                if merged_text != original:
                    difference = "".join(
                        difflib.unified_diff(
                            original.splitlines(True),
                            merged_text.splitlines(True),
                            fromfile=f"local/{name}",
                            tofile=f"published/{name}",
                        )
                    )
                    _logger.warning("PRD 合并差异，保留本地原稿：\n%s", difference)
                    ancestor = runner.run(
                        ["git", "merge-base", "HEAD", base], cwd=repo
                    ).stdout.strip()
                    previous = runner.run(
                        ["git", "show", f"{ancestor}:{name}"], cwd=repo, check=False
                    )
                    if previous.return_code or (
                        previous.stdout != original
                        and _guarded_sections(original) != _guarded_sections(merged_text)
                    ):
                        raise ValueError(
                            f"{name}: independent decision or acceptance changes require review.\n{difference}"
                        )
                tree = runner.run(["git", "write-tree"], cwd=target).stdout.strip()
            finally:
                runner.run(
                    ["git", "worktree", "remove", "--force", str(target)], cwd=repo, check=False
                )
    finally:
        runner.run(["git", "update-ref", "-d", ref], cwd=repo, check=False)
    snapshot = PublicationSnapshot(
        token, base, tree, digest, companions.paths, name, merged_text, request.queue_ready
    )
    snapshot.validate_source(repo)
    return snapshot


def _guarded_sections(text: str) -> list[str]:
    return [
        section
        for section in re.split(r"(?m)(?=^## )", text)
        if re.match(r"## (?:[12489]|10|11|13)\.", section)
        or re.search(r"(?m)^- \[[ xX~]\]", section)
    ]


def resolve_github_repo_slug(
    repo_path: Path,
    git_remote: str,
    process_runner: IProcessRunner,
) -> str:
    """从指定 Git remote 读取 owner/repo，并确认其为 GitHub URL。"""
    remote_config = process_runner.run(
        ["git", "config", "--get", f"remote.{git_remote}.url"],
        cwd=repo_path,
        check=False,
    )
    if remote_config.return_code != 0:
        raise ValueError(f"Git remote '{git_remote}' is not configured.")
    github_repo_slug = parse_github_slug_from_url(remote_config.stdout.strip())
    if not github_repo_slug:
        raise ValueError(
            f"Git remote '{git_remote}' must identify a GitHub owner/repository "
            "to publish a pinned PRD link."
        )
    return github_repo_slug


def validate_issue_branch_publication_target(
    *,
    repo_path: Path,
    git_remote: str,
    git_base_branch: str,
    process_runner: IProcessRunner,
) -> None:
    """在创建 Issue 前确认 GitHub remote 和远端基础分支可用。"""
    resolve_github_repo_slug(repo_path, git_remote, process_runner)
    base_branch_probe = process_runner.run(
        [
            "git",
            "ls-remote",
            "--exit-code",
            "--heads",
            git_remote,
            f"refs/heads/{git_base_branch}",
        ],
        cwd=repo_path,
        check=False,
    )
    if base_branch_probe.return_code != 0 or not base_branch_probe.stdout.strip():
        raise RuntimeError(
            f"Could not resolve remote base branch '{git_remote}/{git_base_branch}': "
            f"{base_branch_probe.stderr.strip()}"
        )
