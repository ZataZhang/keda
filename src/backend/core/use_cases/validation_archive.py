"""仅在同一开放 PR 中引用已验证的纯归档前版本。"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from pathlib import Path

from backend.core.shared.interfaces.agent_runner import IGitHubClient, IProcessRunner
from backend.core.shared.models.agent_runner import IssueSummary, PullRequestContext
from backend.core.shared.models.product_identity import state_home
from backend.core.use_cases.agent_runner_git import get_current_branch, get_head_sha
from backend.core.use_cases.agent_runner_prompt_handoffs import extract_prd_path


@dataclass(frozen=True)
class ArchiveComparison:
    """持有验证期间的身份快照，拒绝跨库、跨 PR 或变更基线。"""

    root: Path
    runner: IProcessRunner
    issue: IssueSummary
    pr: PullRequestContext

    @classmethod
    def capture(
        cls, root: Path, runner: IProcessRunner, issue: IssueSummary, client: IGitHubClient
    ) -> ArchiveComparison | None:
        """仅已推送且有不可变仓库编号的开放 PR 可以比较。"""
        branch = get_current_branch(root, runner)
        pr = client.get_pull_request_context(branch, require_success=True)
        if (
            not pr
            or not pr.source_repository_id
            or not pr.number
            or not pr.base_sha
            or pr.branch != branch
            or pr.head_sha != get_head_sha(root, runner)
            or pr.checks_state != "SUCCESS"
            or pr.pr_url != f"{issue.url.rsplit('/issues/', 1)[0]}/pull/{pr.number}"
        ):
            return None
        return cls(root, runner, issue, pr)

    def _git(self, *args: str) -> str:
        result = self.runner.run(["git", "--no-replace-objects", *args], cwd=self.root, check=False)
        return result.stdout.strip() if result.return_code == 0 else ""

    def _key(self, scenario: str) -> Path:
        source = (
            self.root.resolve(),
            self.pr.source_repository_id,
            self.issue.url,
            self.pr.pr_url,
            self.pr.branch,
            self.pr.base_sha,
            scenario,
        )
        return (
            state_home() / "validation-receipts" / hashlib.sha256(repr(source).encode()).hexdigest()
        )

    def remember(self, scenario: str, tree: str, when: str) -> None:
        """只在实际执行通过后记录，不把引用结论变成新验证。"""
        path = self._key(scenario)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps([self.pr.head_sha, tree, when]), encoding="utf-8")

    def original(self, scenario: str) -> tuple[str, str] | None:
        """只接受唯一父提交到当前提交之间原封不动的同一 PRD 移动。"""
        pending = extract_prd_path(self.issue.body)
        if not pending or not re.fullmatch(r"tasks/pending/[A-Za-z0-9_.-]+\.md", pending):
            return None
        try:
            head, tree, when = json.loads(self._key(scenario).read_text(encoding="utf-8"))
        except (ValueError, OSError, TypeError):
            return None
        if not all(isinstance(value, str) and value for value in (head, tree, when)):
            return None
        if self._git("rev-list", "--parents", "-n", "1", "HEAD") != f"{self.pr.head_sha} {head}":
            return None
        if self._git("rev-parse", f"{head}^{{tree}}") != tree:
            return None
        archived = pending.replace("/pending/", "/archive/")
        delta = self._git(
            "diff-tree",
            "--no-commit-id",
            "--no-ext-diff",
            "--no-textconv",
            "-r",
            "--raw",
            "--no-abbrev",
            "-M100%",
            head,
            "HEAD",
        )
        blob = self._git("rev-parse", f"{head}:{pending}")
        if not blob or delta != f":100644 100644 {blob} {blob} R100\t{pending}\t{archived}":
            return None
        return head, when

    def _summary_path(self) -> Path:
        identity = repr((self.root.resolve(), self.issue.url, self.pr.head_sha))
        return state_home() / "validation-receipts" / hashlib.sha256(identity.encode()).hexdigest()

    def save_comparison(self, references: dict[int, tuple[str, str]]) -> None:
        """保存原验证时间，便于发布前再次核对。"""
        path = self._summary_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps([self._key("publication").name, references]), encoding="utf-8")

    def summary(self) -> str:
        """为当前版本附上原验证版本，不生成新的签核。"""
        path = self._summary_path()
        if not path.exists():
            return ""
        identity, references = json.loads(path.read_text(encoding="utf-8"))
        if identity != self._key("publication").name or self.pr.checks_state != "SUCCESS":
            raise RuntimeError("验证后 PR 身份、基线或检查状态变化，需要重新验证。")
        return "".join(
            f"\n\n场景 {number} 仅归档，原验证 `{head}`（{when}），当前 `{self.pr.head_sha}`。"
            for number, (head, when) in references.items()
        )
