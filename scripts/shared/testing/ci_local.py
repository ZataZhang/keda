#!/usr/bin/env python3
"""本地 CI 预检脚本：在 push / 开 PR 前拦截高频 CI 失败项。

本脚本与 ``.github/workflows/ci.yml`` 的非 pytest 门禁保持对齐，并自动适应模板仓与
派生项目的目录差异（缺少对应文件或目录时跳过，不强制要求项目包含全部组件）：

1. ``uv lock --check``：验证 ``pyproject.toml`` 与 ``uv.lock`` 一致；
2. ``uv run alembic heads``：确认 Alembic 迁移链不存在多 head；
3. ``hooks/shared/check_max_file_lines.py``：对 ``src/backend`` 执行 1000 行硬限制
   （若存在 ``hooks/max_file_lines.allowlist.txt`` 则自动传入）；
4. ``node scripts/check-i18n-keys.mjs``：校验中英文 i18n 文案 key 对齐；
5. 受影响前端检查：按当前分支相对基线及工作区改动筛选 ``frontend-admin`` /
   ``frontend-public``，仅在命中（或传 ``--all-frontends``）时执行 ``typecheck``、
   非浏览器 ``test`` 与 ``build``。

用法：
    uv run python scripts/shared/testing/ci_local.py
    uv run python scripts/shared/testing/ci_local.py --all-frontends
    uv run python scripts/shared/testing/ci_local.py --base-ref origin/main
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[3]
FRONTEND_CANDIDATE_DIRS: tuple[str, ...] = ("frontend-admin", "frontend-public")
WORKSPACE_LOCK_FILES: frozenset[str] = frozenset({"pnpm-lock.yaml", "pnpm-workspace.yaml"})
DEFAULT_BASE_REF_CANDIDATES: tuple[str, ...] = ("origin/main", "main", "origin/master", "master")
BROWSER_TEST_MARKERS: tuple[str, ...] = ("--browser", "playwright")
MAX_BACKEND_FILE_LINES = 1000


@dataclass(frozen=True)
class CheckOutcome:
    """单项本地 CI 预检的执行结果。"""

    name: str
    passed: bool
    detail: str = ""


def _run_git_lines(project_root: Path, *git_args: str) -> list[str]:
    """在指定目录运行 git 命令并返回非空输出行。

    Args:
        project_root: 仓库根目录。
        *git_args: 传递给 git 的参数序列。

    Returns:
        去除空行后的 stdout 行列表；命令失败时返回空列表。
    """
    completed = subprocess.run(
        ["git", *git_args],
        cwd=project_root,
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )
    if completed.returncode != 0:
        return []
    return [line.strip() for line in completed.stdout.splitlines() if line.strip()]


def resolve_base_ref(project_root: Path, explicit_base_ref: str | None = None) -> str | None:
    """解析用于计算分支改动的基线 Git 引用。

    Args:
        project_root: 仓库根目录。
        explicit_base_ref: 调用方显式指定的基线引用。

    Returns:
        可用的 Git 引用名；若无法定位任何基线则返回 None。
    """
    if explicit_base_ref:
        return explicit_base_ref.strip() or None
    for candidate_ref in DEFAULT_BASE_REF_CANDIDATES:
        verified = _run_git_lines(project_root, "rev-parse", "--verify", "--quiet", candidate_ref)
        if verified:
            return candidate_ref
    return None


def collect_changed_paths(project_root: Path, base_ref: str | None = None) -> set[str]:
    """收集当前分支相对基线及本地工作区中的所有改动路径。

    Args:
        project_root: 仓库根目录。
        base_ref: 可选基线引用；可用时额外纳入 ``merge-base..HEAD`` 的已提交改动。

    Returns:
        相对仓库根目录的路径集合（统一使用 POSIX 分隔符）。
    """
    changed_paths: set[str] = set()
    changed_paths.update(_run_git_lines(project_root, "diff", "--name-only", "HEAD"))
    changed_paths.update(_run_git_lines(project_root, "diff", "--name-only", "--cached"))
    changed_paths.update(_run_git_lines(project_root, "ls-files", "--others", "--exclude-standard"))

    if base_ref:
        merge_base_lines = _run_git_lines(project_root, "merge-base", base_ref, "HEAD")
        if merge_base_lines:
            changed_paths.update(
                _run_git_lines(project_root, "diff", "--name-only", merge_base_lines[0], "HEAD")
            )
    return changed_paths


def select_affected_frontends(
    project_root: Path,
    changed_paths: set[str],
    all_frontends: bool = False,
) -> list[str]:
    """根据改动路径决定本次需要验证的前端目录。

    Args:
        project_root: 仓库根目录。
        changed_paths: 相对仓库根目录的改动路径集合。
        all_frontends: 为 True 时强制验证全部存在的前端目录。

    Returns:
        需要执行前端检查的目录名列表。
    """
    existing_frontends = [
        frontend_dir
        for frontend_dir in FRONTEND_CANDIDATE_DIRS
        if (project_root / frontend_dir / "package.json").is_file()
    ]
    if not existing_frontends:
        return []
    if all_frontends or bool(changed_paths & WORKSPACE_LOCK_FILES):
        return existing_frontends

    affected: list[str] = []
    for frontend_dir in existing_frontends:
        prefix = f"{frontend_dir}/"
        if any(path.startswith(prefix) for path in changed_paths):
            affected.append(frontend_dir)
    return affected


def select_frontend_scripts(package_json_path: Path) -> list[str]:
    """从前端 ``package.json`` 中选出适合本地 CI 预检的脚本名。

    选择顺序固定为 ``typecheck`` → 非浏览器 ``test`` → ``build``。包含
    ``--browser`` 或 ``playwright`` 的测试脚本属于重型浏览器套件，留给 E2E 通道。

    Args:
        package_json_path: 目标前端的 ``package.json`` 路径。

    Returns:
        按执行顺序排列的 npm/pnpm 脚本名称列表。
    """
    raw_manifest = json.loads(package_json_path.read_text(encoding="utf-8"))
    scripts_map = raw_manifest.get("scripts")
    if not isinstance(scripts_map, dict):
        return []

    selected: list[str] = []
    if "typecheck" in scripts_map:
        selected.append("typecheck")

    test_command = scripts_map.get("test")
    if isinstance(test_command, str):
        lowered_command = test_command.lower()
        if not any(marker in lowered_command for marker in BROWSER_TEST_MARKERS):
            selected.append("test")

    if "build" in scripts_map:
        selected.append("build")
    return selected


def _run_command(command: list[str], cwd: Path, label: str) -> CheckOutcome:
    """运行单条子命令并返回统一结果。"""
    print(f"==> [{label}] {' '.join(command)}", flush=True)
    completed = subprocess.run(command, cwd=cwd, check=False)
    if completed.returncode == 0:
        return CheckOutcome(name=label, passed=True)
    return CheckOutcome(
        name=label,
        passed=False,
        detail=f"command exited with code {completed.returncode}",
    )


def check_alembic_single_head(project_root: Path) -> CheckOutcome | None:
    """校验 Alembic 迁移链是否只有一个 head。

    Args:
        project_root: 仓库根目录。

    Returns:
        校验结果；若仓库不包含 ``alembic.ini`` 则返回 None 表示跳过。
    """
    if not (project_root / "alembic.ini").is_file():
        return None
    label = "alembic-single-head"
    command = ["uv", "run", "alembic", "heads"]
    print(f"==> [{label}] {' '.join(command)}", flush=True)
    completed = subprocess.run(
        command,
        cwd=project_root,
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )
    if completed.stdout:
        print(completed.stdout, end="", flush=True)
    if completed.stderr:
        print(completed.stderr, end="", file=sys.stderr, flush=True)
    if completed.returncode != 0:
        return CheckOutcome(
            name=label,
            passed=False,
            detail=f"alembic heads exited with code {completed.returncode}",
        )
    head_lines = [line.strip() for line in completed.stdout.splitlines() if line.strip()]
    if len(head_lines) > 1:
        return CheckOutcome(
            name=label,
            passed=False,
            detail=f"expected at most 1 Alembic head, found {len(head_lines)}",
        )
    return CheckOutcome(name=label, passed=True)


def _check_max_file_lines(project_root: Path) -> CheckOutcome | None:
    """执行与 CI 对齐的后端单文件最大非空行数硬检查。"""
    hook_script = project_root / "hooks" / "shared" / "check_max_file_lines.py"
    backend_dir = project_root / "src" / "backend"
    if not hook_script.is_file() or not backend_dir.is_dir():
        return None

    command = [
        "uv",
        "run",
        "python",
        str(hook_script),
        "--max-lines",
        str(MAX_BACKEND_FILE_LINES),
        "--glob",
        "*.py",
        "src/backend",
    ]
    allow_list_path = project_root / "hooks" / "max_file_lines.allowlist.txt"
    if allow_list_path.is_file():
        command.extend(["--allow-list-file", str(allow_list_path)])
    return _run_command(command, cwd=project_root, label="max-file-lines")


def _ensure_frontend_dependencies(
    project_root: Path, affected_frontends: list[str]
) -> CheckOutcome | None:
    """在隔离 worktree 缺少 ``node_modules`` 时先做离线优先的锁文件安装。"""
    is_workspace = (project_root / "pnpm-workspace.yaml").is_file()
    if is_workspace:
        needs_install = not (project_root / "node_modules").is_dir() or any(
            not (project_root / frontend_dir / "node_modules").is_dir()
            for frontend_dir in affected_frontends
        )
        if not needs_install:
            return None
        return _run_command(
            ["pnpm", "install", "--frozen-lockfile", "--prefer-offline"],
            cwd=project_root,
            label="pnpm-install-workspace",
        )

    for frontend_dir in affected_frontends:
        frontend_path = project_root / frontend_dir
        if (frontend_path / "node_modules").is_dir():
            continue
        outcome = _run_command(
            ["pnpm", "install", "--frozen-lockfile", "--prefer-offline"],
            cwd=frontend_path,
            label=f"pnpm-install:{frontend_dir}",
        )
        if not outcome.passed:
            return outcome
    return None


def _run_frontend_checks(project_root: Path, affected_frontends: list[str]) -> list[CheckOutcome]:
    """对受影响前端运行构建前置与 typecheck / test / build 检查。"""
    outcomes: list[CheckOutcome] = []
    if not affected_frontends:
        print(
            "==> [frontend] No frontend changes detected; skipping frontend build checks.",
            flush=True,
        )
        return outcomes

    install_outcome = _ensure_frontend_dependencies(project_root, affected_frontends)
    if install_outcome is not None:
        outcomes.append(install_outcome)
        if not install_outcome.passed:
            return outcomes

    whats_new_script = project_root / "scripts" / "build" / "build_whats_new_manifest.py"
    for frontend_dir in affected_frontends:
        frontend_path = project_root / frontend_dir
        if frontend_dir == "frontend-admin" and whats_new_script.is_file():
            manifest_outcome = _run_command(
                [
                    "uv",
                    "run",
                    "python",
                    str(whats_new_script),
                    "--output",
                    "frontend-admin/public/versions.json",
                ],
                cwd=project_root,
                label="frontend-admin:whats-new-manifest",
            )
            outcomes.append(manifest_outcome)
            if not manifest_outcome.passed:
                continue

        scripts_to_run = select_frontend_scripts(frontend_path / "package.json")
        for script_name in scripts_to_run:
            outcome = _run_command(
                ["pnpm", "run", script_name],
                cwd=frontend_path,
                label=f"{frontend_dir}:{script_name}",
            )
            outcomes.append(outcome)
            if not outcome.passed:
                break
    return outcomes


def run_ci_local(
    project_root: Path,
    base_ref: str | None = None,
    all_frontends: bool = False,
) -> int:
    """运行全部适用的本地 CI 预检并返回退出码。

    Args:
        project_root: 仓库根目录。
        base_ref: 可选基线 Git 引用。
        all_frontends: 为 True 时无条件检查所有存在的前端目录。

    Returns:
        全部通过返回 0，否则返回 1。
    """
    outcomes: list[CheckOutcome] = []

    if (project_root / "pyproject.toml").is_file() and (project_root / "uv.lock").is_file():
        outcomes.append(
            _run_command(["uv", "lock", "--check"], cwd=project_root, label="uv-lock-check")
        )

    alembic_outcome = check_alembic_single_head(project_root)
    if alembic_outcome is not None:
        outcomes.append(alembic_outcome)

    max_lines_outcome = _check_max_file_lines(project_root)
    if max_lines_outcome is not None:
        outcomes.append(max_lines_outcome)

    i18n_script = project_root / "scripts" / "check-i18n-keys.mjs"
    if i18n_script.is_file():
        outcomes.append(
            _run_command(["node", str(i18n_script)], cwd=project_root, label="i18n-keys")
        )

    resolved_base = resolve_base_ref(project_root, explicit_base_ref=base_ref)
    changed_paths = collect_changed_paths(project_root, base_ref=resolved_base)
    affected_frontends = select_affected_frontends(
        project_root, changed_paths, all_frontends=all_frontends
    )
    outcomes.extend(_run_frontend_checks(project_root, affected_frontends))

    failed_outcomes = [outcome for outcome in outcomes if not outcome.passed]
    if failed_outcomes:
        print("\nLocal CI pre-flight FAILED:", file=sys.stderr)
        for failed in failed_outcomes:
            suffix = f" ({failed.detail})" if failed.detail else ""
            print(f"  - {failed.name}{suffix}", file=sys.stderr)
        return 1

    passed_names = ", ".join(outcome.name for outcome in outcomes) or "none"
    print(f"\nLocal CI pre-flight PASSED ({passed_names}).")
    return 0


def _build_argument_parser() -> argparse.ArgumentParser:
    """构建命令行参数解析器。"""
    parser = argparse.ArgumentParser(
        description="Run local CI pre-flight checks aligned with GitHub Actions."
    )
    parser.add_argument(
        "--all-frontends",
        action="store_true",
        help="Run checks for all present frontend directories regardless of git diff.",
    )
    parser.add_argument(
        "--base-ref",
        default=None,
        help="Git ref used as merge-base baseline for detecting changed frontend files.",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    """脚本命令行入口。"""
    args = _build_argument_parser().parse_args(argv)
    return run_ci_local(
        project_root=PROJECT_ROOT,
        base_ref=args.base_ref,
        all_frontends=args.all_frontends,
    )


if __name__ == "__main__":
    raise SystemExit(main())
