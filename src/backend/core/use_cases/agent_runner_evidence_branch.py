"""从证据分支读取人审页与截图。

人审页的原始产物通常进不了主干：截图与视频被 gitignore，只发布在
iar-evidence/issue-<N> 这类无历史分支上。看板只读本地目录时看不到它们，本模块
提供按分支读取的兜底：一次 ls-remote 拿到全部证据分支并缓存，按需 shallow
fetch 后再从 git 对象里取文件。确认无分支或无页面与远端读取失败使用不同结果，
让看板能提供正确的后续操作。
"""

from __future__ import annotations

import json
import time
from dataclasses import dataclass
from pathlib import Path
from subprocess import CalledProcessError, TimeoutExpired, run
from threading import Lock
from urllib.parse import quote, urlsplit

from backend.core.use_cases.agent_runner_evidence_media import (
    PAGE_FILENAMES,
    EvidenceMedia,
    evidence_overview,
)

#: 证据分支清单的缓存秒数：同一次看板浏览里不该重复打远端。
BRANCH_LIST_TTL_SECONDS = 600

#: 任务有 PR 时允许提前刷新，但看板轮询不能每轮都访问远端。
BRANCH_REFRESH_COOLDOWN_SECONDS = 30

#: 单条 git 命令的超时秒数；离线或凭据缺失时快速失败。
GIT_TIMEOUT_SECONDS = 8

_BRANCH_CACHE: dict[str, tuple[float, BranchListingResult]] = {}
_BRANCH_REFRESH_ATTEMPTS: dict[str, float] = {}
_BRANCH_CACHE_LOCK = Lock()
_REMOTE_CACHE: dict[str, str] = {}


@dataclass(frozen=True)
class BranchPage:
    """证据分支上的人审页与同目录文件名。

    Attributes:
        branch: 分支名，例如 iar-evidence/issue-49。
        page_name: 人审页文件名。
        markdown: 页面正文。
        siblings: 同目录下的其余文件名，用于解析附件。
        is_evidence_overview: 是否为没有人审清单时生成的证据索引。
        revision: 本次读取绑定的 Git 提交。
    """

    branch: str
    page_name: str
    markdown: str
    siblings: tuple[str, ...]
    is_evidence_overview: bool = False
    revision: str = ""


class EvidenceBranchReadError(RuntimeError):
    """证据分支读取失败；``code`` 只用于映射为不含凭据的用户提示。"""

    def __init__(self, code: str) -> None:
        """初始化错误分类。

        Args:
            code: 面向 Console 的稳定错误分类，不包含远端原始错误文本。
        """
        self.code = code
        super().__init__(code)


@dataclass(frozen=True)
class BranchListingResult:
    """最近一次证据分支索引结果，保留失败与确认无分支的区别。

    Attributes:
        branches: Issue 编号到证据分支名的已知映射。
        error_code: 索引读取失败原因码；成功读取但没有分支时为 None。
    """

    branches: dict[int, str]
    error_code: str | None = None


def _git_bytes(repo_path: Path, *args: str) -> bytes:
    """执行一条只读 Git 命令并返回原始字节；失败时只暴露稳定错误分类。"""
    try:
        completed = run(
            ["git", "-C", str(repo_path), *args],
            capture_output=True,
            timeout=GIT_TIMEOUT_SECONDS,
            check=True,
        )
    except TimeoutExpired as exc:
        raise EvidenceBranchReadError("remote_timeout") from exc
    except (CalledProcessError, OSError) as exc:
        raise EvidenceBranchReadError("remote_unavailable") from exc
    return completed.stdout


def _git(repo_path: Path, *args: str) -> str:
    """执行一条只读 Git 命令并按 UTF-8 解码；失败时只暴露稳定错误分类。"""
    return _git_bytes(repo_path, *args).decode("utf-8", errors="replace")


def _github_repository_coordinates(remote_url: str) -> tuple[str, str] | None:
    """从 GitHub remote 地址提取 owner/repository，不保留凭据或路径以外信息。"""
    if "://" in remote_url:
        try:
            parsed_url = urlsplit(remote_url)
            remote_host = parsed_url.hostname
        except ValueError:
            return None
        if remote_host not in {"github.com", "ssh.github.com"}:
            return None
        repository_path = parsed_url.path.strip("/")
    else:
        host_separator = remote_url.find(":")
        if host_separator < 0:
            return None
        remote_host = remote_url[:host_separator].rsplit("@", 1)[-1].lower()
        if remote_host not in {"github.com", "ssh.github.com"}:
            return None
        repository_path = remote_url[host_separator + 1 :].strip("/")

    if repository_path.endswith(".git"):
        repository_path = repository_path[:-4]
    owner_and_repository = repository_path.split("/")
    if len(owner_and_repository) != 2 or any(not part for part in owner_and_repository):
        return None
    return owner_and_repository[0], owner_and_repository[1]


def _github_remote(repo_path: Path) -> str | None:
    """取仓库里指向 github.com 的远端名；只缓存有效远端。"""
    key = str(repo_path)
    if key in _REMOTE_CACHE:
        return _REMOTE_CACHE[key]
    output = _git(repo_path, "remote", "-v")
    for line in output.splitlines():
        parts = line.split()
        if (
            len(parts) >= 3
            and parts[2] == "(fetch)"
            and _github_repository_coordinates(parts[1]) is not None
        ):
            _REMOTE_CACHE[key] = parts[0]
            return parts[0]
    return None


def list_evidence_branches(
    repo_path: Path,
    *,
    refresh: bool = False,
    use_cache_only: bool = False,
    retry: bool = False,
) -> BranchListingResult:
    """返回该仓库的证据分支映射：Issue 编号 → 分支名。

    只认名字里带 evidence 且以 issue-<N> 结尾的分支；默认缓存 10 分钟，看板连续刷新时
    不会重复打远端。任务已有 PR 时可请求提前刷新；同一仓库两次远端查询至少间隔
    30 秒，控制看板轮询产生的网络请求。`use_cache_only=True` 时只返回最近一次成功
    的索引（即使过期），不执行任何 Git 命令，供首屏摘要快速读取。

    Args:
        repo_path: 仓库根目录。
        refresh: 是否绕过 TTL 并立即重新读取远端分支清单。
        use_cache_only: 是否仅读取进程内缓存，不访问本地 Git 或远端。
        retry: 是否因用户主动重试而绕过 TTL 与远端刷新冷却。

    Returns:
        BranchListingResult: 已知映射，以及是否确认成功读取远端索引。
    """
    key = str(repo_path)
    now_monotonic = time.monotonic()
    with _BRANCH_CACHE_LOCK:
        cached = _BRANCH_CACHE.get(key)
        if use_cache_only:
            return cached[1] if cached is not None else BranchListingResult({})
        if (
            not retry
            and not refresh
            and cached is not None
            and now_monotonic - cached[0] < BRANCH_LIST_TTL_SECONDS
        ):
            return cached[1]
        last_refresh_attempt = _BRANCH_REFRESH_ATTEMPTS.get(key)
        if (
            not retry
            and last_refresh_attempt is not None
            and now_monotonic - last_refresh_attempt < BRANCH_REFRESH_COOLDOWN_SECONDS
        ):
            if cached is not None:
                return cached[1]
            unavailable = BranchListingResult({}, error_code="remote_unavailable")
            _BRANCH_CACHE[key] = (now_monotonic, unavailable)
            return unavailable
        _BRANCH_REFRESH_ATTEMPTS[key] = now_monotonic

    try:
        remote = _github_remote(repo_path)
    except EvidenceBranchReadError as error:
        unavailable = BranchListingResult(
            cached[1].branches if cached is not None else {}, error_code=error.code
        )
        with _BRANCH_CACHE_LOCK:
            _BRANCH_CACHE[key] = (now_monotonic, unavailable)
        return unavailable
    if remote is None:
        unavailable = BranchListingResult(
            cached[1].branches if cached is not None else {},
            error_code="github_remote_unavailable",
        )
        with _BRANCH_CACHE_LOCK:
            _BRANCH_CACHE[key] = (now_monotonic, unavailable)
        return unavailable
    try:
        output = _git(repo_path, "ls-remote", "--heads", remote)
    except EvidenceBranchReadError as error:
        unavailable = BranchListingResult(
            cached[1].branches if cached is not None else {}, error_code=error.code
        )
        with _BRANCH_CACHE_LOCK:
            _BRANCH_CACHE[key] = (now_monotonic, unavailable)
        return unavailable
    branches: dict[int, str] = {}
    for line in output.splitlines():
        _, _, ref = line.partition("\t")
        if not ref.startswith("refs/heads/") or "evidence" not in ref:
            continue
        name = ref[len("refs/heads/") :]
        suffix = name.rsplit("issue-", 1)
        if len(suffix) != 2 or not suffix[1].isdigit():
            continue
        branches[int(suffix[1])] = name
    with _BRANCH_CACHE_LOCK:
        listing = BranchListingResult(branches)
        _BRANCH_CACHE[key] = (now_monotonic, listing)
    return listing


def evidence_branch_url(repo_path: Path, branch: str) -> str | None:
    """按已解析仓库的 GitHub remote 与远端返回的分支名生成浏览器入口。"""
    try:
        remote = _github_remote(repo_path)
    except EvidenceBranchReadError:
        return None
    if remote is None:
        return None
    try:
        remote_url = _git(repo_path, "remote", "get-url", remote)
    except EvidenceBranchReadError:
        return None
    if not remote_url:
        return None
    coordinates = _github_repository_coordinates(remote_url.strip())
    if coordinates is None:
        return None
    owner, repository = coordinates
    encoded_owner = quote(owner, safe="")
    encoded_repository = quote(repository, safe="")
    encoded_branch = quote(branch, safe="/")
    return f"https://github.com/{encoded_owner}/{encoded_repository}/tree/{encoded_branch}"


def _fetch_branch(repo_path: Path, branch: str) -> str:
    """浅拉取一个证据分支，返回可直接引用的 ref 名。"""
    remote = _github_remote(repo_path)
    if remote is None:
        raise EvidenceBranchReadError("github_remote_unavailable")
    ref = f"refs/kedacode/evidence/{remote}/{branch}"
    _git(
        repo_path,
        "fetch",
        "--depth=1",
        "--no-write-fetch-head",
        remote,
        f"+refs/heads/{branch}:{ref}",
    )
    revision = _git(repo_path, "rev-parse", "--verify", ref)
    return revision.strip()


def _declared_page(siblings: list[str], manifest_text: str | None) -> str | None:
    """按证据清单的声明取人审页文件名；没有声明时返回 None。"""
    if not manifest_text:
        return None
    try:
        manifest = json.loads(manifest_text)
    except json.JSONDecodeError:
        return None
    declared = manifest.get("review_page") if isinstance(manifest, dict) else None
    if isinstance(declared, str) and declared in siblings:
        return declared
    return None


def read_branch_page(
    repo_path: Path, issue_number: int, *, retry: bool = False
) -> BranchPage | None:
    """读取该 Issue 证据分支上的人审页。

    Args:
        repo_path: 仓库根目录。
        issue_number: Issue 编号。
        retry: 是否因用户主动重试而绕过远端索引冷却。

    Returns:
        BranchPage | None: 找到页面时返回页面与同目录文件；否则 None。
    """
    branch_listing = list_evidence_branches(repo_path, retry=retry)
    if branch_listing.error_code is not None:
        raise EvidenceBranchReadError(branch_listing.error_code)
    branch = branch_listing.branches.get(issue_number)
    if branch is None:
        return None
    ref = _fetch_branch(repo_path, branch)
    listing = _git(repo_path, "ls-tree", "--name-only", ref)
    siblings = [name for name in listing.splitlines() if name]
    manifest_text = None
    if "evidence.json" in siblings:
        manifest_text = _git(repo_path, "show", f"{ref}:evidence.json")
    page_name = _declared_page(siblings, manifest_text)
    if page_name is None:
        page_name = next((name for name in PAGE_FILENAMES if name in siblings), None)
    if page_name is None:
        overview = evidence_overview(siblings)
        return BranchPage(
            branch, "证据文件", overview, tuple(siblings), is_evidence_overview=True, revision=ref
        )
    markdown = _git(repo_path, "show", f"{ref}:{page_name}")
    return BranchPage(
        branch=branch,
        page_name=page_name,
        markdown=markdown,
        siblings=tuple(siblings),
        revision=ref,
    )


def read_branch_file(repo_path: Path, issue_number: int, name: str) -> bytes | None:
    """读取证据分支上与人审页同目录的文件。

    Args:
        repo_path: 仓库根目录。
        issue_number: Issue 编号。
        name: 文件名，必须是纯文件名。

    Returns:
        bytes | None: 文件内容；不在该分支或文件名不合法时为 None。

    Raises:
        EvidenceBranchReadError: Git 或证据分支读取失败。
    """
    if Path(name).name != name:
        return None
    page = read_branch_page(repo_path, issue_number)
    if page is None or name not in page.siblings:
        return None
    return _git_bytes(repo_path, "show", f"{page.revision}:{name}")


def find_branch_media(repo_path: Path, issue_number: int) -> EvidenceMedia | None:
    """把证据分支上的页面投影成统一的 EvidenceMedia。

    Args:
        repo_path: 仓库根目录。
        issue_number: Issue 编号。

    Returns:
        EvidenceMedia | None: 带 source="branch" 的证据；没有页面时为 None。
    """
    page = read_branch_page(repo_path, issue_number)
    if page is None:
        return None
    return EvidenceMedia(page_ref=page.page_name, source=page.branch)


__all__ = [
    "BranchPage",
    "BranchListingResult",
    "EvidenceBranchReadError",
    "evidence_branch_url",
    "find_branch_media",
    "list_evidence_branches",
    "read_branch_file",
    "read_branch_page",
]
