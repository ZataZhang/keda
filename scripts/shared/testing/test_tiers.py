#!/usr/bin/env python3
"""基于 AST 反向依赖图与专项规则的本地 / CI 纯增量测试选择与按需 Nightly 判定。

local-plan 与 ci-plan 共用路径分类和 AST 依赖闭包，policy-version 绑定测试标记。
专项映射、免测及全量回退规则见 docs/ai-standards/testing.md。
nightly-check 只用标准库，不能核实历史时保守跑全量。
"""

from __future__ import annotations

import argparse
import ast
import fnmatch
import json
import os
import re
import subprocess
import sys
import urllib.error
import urllib.parse
import urllib.request
from collections import deque
from pathlib import Path
from typing import NamedTuple

PROJECT_ROOT = Path(__file__).resolve().parents[3]
SELECTION_POLICY_VERSION = "ast-incremental-v6"

MODE_INCREMENTAL = "incremental"
MODE_SKIP = "skip"
MODE_FULL = "full"

# 与 scripts/shared/hooks/quality_flag.sh 的 QUALITY_TEST_EXCLUDED_FILE_PATTERN 对齐。
TEST_EXCLUDED_SUFFIX_PATTERN = re.compile(
    r"\.(md|rst|txt|log|png|jpg|jpeg|gif|svg|ico|drawio|pdf|docx|xlsx|zip|tar|gz|bz2|example)$"
)
DURATION_LINE_PATTERN = re.compile(
    r"^(?P<seconds>[0-9]+\.[0-9]+)s\s+(?P<phase>call|setup|teardown)\s+(?P<nodeid>\S+)$"
)

BASE_REF_ENV_VAR = "TEST_TIERS_BASE_REF"
FRONTEND_PATTERNS_ENV_VAR = "TEST_TIERS_FRONTEND_PATTERNS"

# 模板默认前端专项覆盖范围；本地与 CI 共用同一份默认值，避免在 workflow 再写一遍路径正则。
DEFAULT_FRONTEND_PATTERNS: tuple[str, ...] = (
    r"frontend-public/(?:app|components|hooks|i18n|lib)/.+\.(?:tsx?|css)",
    r"frontend-admin/src/.+\.(?:tsx?|css)",
    r"(?:frontend-public/messages|frontend-admin/src/locales)/(?:en|zh)\.json",
    r"tests/playwright-e2e/tests/.+(?<!\.oidc)\.no-auth\.spec\.ts",
)
GLOBAL_IMPACT_PATHS = frozenset(
    {
        "conftest.py",
        "tests/conftest.py",
        "pytest.ini",
        "tests/ci-test-map.json",
        "pyproject.toml",
        "uv.lock",
        ".pre-commit-config.yaml",
    }
)
GLOBAL_IMPACT_PREFIXES: tuple[str, ...] = ()
# 工具链、工作流与编排配置变动不影响业务 Python 逻辑，由 tests/guards/ 守卫测试覆盖。
TOOLING_GUARD_PATHS = frozenset({"justfile", "justfile.shared", ".kedacode.toml"})
TOOLING_GUARD_PREFIXES = (".github/workflows/",)
GRAPH_SOURCE_PREFIXES = ("src/", "tests/", "scripts/", "hooks/")
_SKIPPED_SCAN_DIRS = frozenset({"node_modules", "__pycache__", "playwright-e2e", ".venv", ".git"})
_EMPTY_TREE_HASH = "4b825dc642cb6eb9a060e54bf8d69288fbee4904"


class ChangeSelection(NamedTuple):
    """一次改动的统一 Python 测试选择结果。"""

    mode: str
    test_paths: tuple[str, ...]
    reasons: tuple[str, ...]
    test_reasons: dict[str, str]
    unknown_paths: tuple[str, ...]


class AstDependencyGraph(NamedTuple):
    """静态 import 反向依赖索引（键与路径均使用仓库相对 POSIX 形式）。"""

    path_to_module: dict[str, str]
    module_to_path: dict[str, str]
    reverse_importers: dict[str, set[str]]
    syntax_errors: dict[str, str]


class NightlyQuery(NamedTuple):
    """Nightly 最近成功运行查询参数。"""

    api_url: str
    repository: str
    workflow_file: str
    branch: str
    token: str
    timeout_seconds: float = 15.0


def _relative_display(path: Path, repo_root: Path) -> str:
    """把绝对路径转成相对仓库根的展示形式。"""
    try:
        return path.resolve().relative_to(repo_root.resolve()).as_posix()
    except ValueError:
        return path.as_posix()


def _run_git(repo_root: Path, *arguments: str, check: bool = False) -> str:
    """返回 Git 标准输出；``check`` 为 True 时失败抛 ``CalledProcessError``。

    Args:
        repo_root: 执行 Git 的仓库根目录。
        arguments: 传给 ``git`` 的参数。
        check: 是否让非零退出码抛出异常。

    Returns:
        命令标准输出文本。
    """
    completed = subprocess.run(
        ["git", *arguments],
        cwd=repo_root,
        capture_output=True,
        encoding="utf-8",
        timeout=120,
        check=check,
    )
    return completed.stdout if completed.returncode == 0 else ""


def _git_z_paths(repo_root: Path, *arguments: str) -> list[str]:
    """运行输出 NUL 分隔路径的 git 命令并解析。

    Args:
        repo_root: 仓库根目录。
        arguments: 传给 ``git`` 的参数。

    Returns:
        非空路径列表。
    """
    raw_output = _run_git(repo_root, *arguments, check=True)
    return [path for path in raw_output.split("\0") if path]


def module_name_for_path(relative_path: str) -> str:
    """按仓库布局推导 ``.py`` 文件的规范模块名。

    Args:
        relative_path: 相对仓库根的文件路径。

    Returns:
        点分模块名；非 Python 路径返回空串。
    """
    if not relative_path.endswith(".py"):
        return ""
    pure_parts = relative_path.split("/")
    if pure_parts[0] == "src" and len(pure_parts) > 1:
        pure_parts = pure_parts[1:]
    pure_parts[-1] = pure_parts[-1][: -len(".py")]
    if pure_parts[-1] == "__init__":
        pure_parts = pure_parts[:-1]
    return ".".join(part for part in pure_parts if part)


def _package_parts_for_module(module_name: str, relative_path: str) -> list[str]:
    """返回文件所在包（相对导入基准）的模块名分段。

    Args:
        module_name: 文件自身模块名。
        relative_path: 文件相对路径。

    Returns:
        包模块分段列表。
    """
    parts = module_name.split(".") if module_name else []
    if relative_path.endswith("/__init__.py") or relative_path == "__init__.py":
        return parts
    return parts[:-1]


def _relative_base_module(module_name: str, relative_path: str, node: ast.ImportFrom) -> str:
    """解析 ``ImportFrom`` 的基模块名（含相对导入 ``level > 0``）。

    Args:
        module_name: 当前文件模块名。
        relative_path: 当前文件相对路径。
        node: AST ``ImportFrom`` 节点。

    Returns:
        基模块名；超出顶层包时返回空串。
    """
    level = node.level or 0
    if level == 0:
        return node.module or ""
    package_parts = _package_parts_for_module(module_name, relative_path)
    keep_count = len(package_parts) - (level - 1)
    if keep_count < 0:
        return ""
    base_parts = package_parts[:keep_count]
    if node.module:
        base_parts = [*base_parts, *node.module.split(".")]
    return ".".join(part for part in base_parts if part)


def _import_target_modules(tree: ast.Module, module_name: str, relative_path: str) -> set[str]:
    """提取一个模块 AST 依赖的模块目标字符串集合。

    Args:
        tree: 已解析的模块 AST。
        module_name: 当前文件模块名。
        relative_path: 当前文件相对路径。

    Returns:
        包含基模块、别名子模块与各级父包的候选目标集合。
    """
    # 只认模块顶层连续导入区内明确来自 typing 的标志。其他语句可能重绑定它。
    typing_flag = False
    type_only: set[ast.stmt] = set()
    for statement in tree.body:
        if isinstance(statement, (ast.Import, ast.ImportFrom)):
            for alias in statement.names:
                if (alias.asname or alias.name.split(".")[0]) in {"TYPE_CHECKING", "*"}:
                    typing_flag = (
                        isinstance(statement, ast.ImportFrom)
                        and statement.level == 0
                        and statement.module == "typing"
                        and alias.name == "TYPE_CHECKING"
                    )
            continue
        if typing_flag and isinstance(statement, ast.If) and isinstance(statement.test, ast.Name):
            if statement.test.id == "TYPE_CHECKING":
                type_only.update(statement.body)
        typing_flag = False

    targets: set[str] = set()
    for ast_node in ast.walk(tree):
        if isinstance(ast_node, ast.Import) and ast_node not in type_only:
            targets.update(alias.name for alias in ast_node.names)
        elif isinstance(ast_node, ast.ImportFrom) and ast_node not in type_only:
            base_module = _relative_base_module(module_name, relative_path, ast_node)
            if base_module:
                targets.add(base_module)
                targets.update(
                    f"{base_module}.{alias.name}" for alias in ast_node.names if alias.name != "*"
                )
    # 包的 __init__ 也会在导入子模块时执行。
    for target in tuple(targets):
        parts = target.split(".")
        targets.update(".".join(parts[:end]) for end in range(1, len(parts)))
    return targets


def build_ast_dependency_graph(repo_root: Path | None = None) -> AstDependencyGraph:
    """扫描源码与测试目录构建反向 import 邻接表与模块索引。

    Args:
        repo_root: 仓库根目录，默认取脚本所在仓库根。

    Returns:
        反向依赖图；非变更语法错误文件记录在 ``syntax_errors`` 中供调用方诊断。
    """
    root = PROJECT_ROOT if repo_root is None else repo_root
    path_to_module: dict[str, str] = {}
    module_to_path: dict[str, str] = {}
    bare_candidates: dict[str, list[str]] = {}
    source_files: list[str] = []

    for scan_prefix in GRAPH_SOURCE_PREFIXES:
        scan_dir = root / scan_prefix.rstrip("/")
        if not scan_dir.is_dir():
            continue
        for file_path in sorted(scan_dir.rglob("*.py")):
            if _SKIPPED_SCAN_DIRS & set(file_path.relative_to(root).parts):
                continue
            relative_path = _relative_display(file_path, root)
            module_name = module_name_for_path(relative_path)
            if not module_name:
                continue
            source_files.append(relative_path)
            path_to_module[relative_path] = module_name
            module_to_path[module_name] = relative_path
            bare_name = relative_path.rsplit("/", 1)[-1][: -len(".py")]
            # 仅 tests/ 下非标准库词干允许裸别名（兼容 pytest prepend 模式下的兄弟模块导入）；
            # src/ 包的裸文件名（如 types.py）绝不能劫持 import types 等标准库导入边。
            if (
                relative_path.startswith("tests/")
                and bare_name != module_name
                and bare_name != "__init__"
                and bare_name not in sys.stdlib_module_names
            ):
                bare_candidates.setdefault(bare_name, []).append(module_name)

    top_level_modules = {name.split(".")[0] for name in module_to_path}
    unique_bare_aliases = {
        bare: candidates[0]
        for bare, candidates in bare_candidates.items()
        if len(candidates) == 1 and bare not in top_level_modules
    }

    def _canonical_target(target: str) -> str:
        if target in module_to_path:
            return target
        # 删除后模块索引不再包含目标，仍需按历史路径匹配带 src 前缀的导入。
        if target.startswith("src."):
            return target.removeprefix("src.")
        if target in unique_bare_aliases:
            return unique_bare_aliases[target]
        return target

    reverse_importers: dict[str, set[str]] = {}
    syntax_errors: dict[str, str] = {}
    for relative_path in source_files:
        try:
            source_text = (root / relative_path).read_text(encoding="utf-8")
            tree = ast.parse(source_text, filename=relative_path)
        except (SyntaxError, OSError, UnicodeDecodeError) as parse_error:
            syntax_errors[relative_path] = str(parse_error)
            continue
        module_name = path_to_module[relative_path]
        for target_module in _import_target_modules(tree, module_name, relative_path):
            canonical_key = _canonical_target(target_module)
            reverse_importers.setdefault(canonical_key, set()).add(relative_path)
            if canonical_key != target_module:
                reverse_importers.setdefault(target_module, set()).add(relative_path)

    return AstDependencyGraph(
        path_to_module=path_to_module,
        module_to_path=module_to_path,
        reverse_importers=reverse_importers,
        syntax_errors=syntax_errors,
    )


def _is_test_module_path(relative_path: str) -> bool:
    """判断路径是否为 ``tests/`` 下的 ``test_*.py`` 测试模块。"""
    return (
        relative_path.startswith("tests/")
        and relative_path.endswith(".py")
        and Path(relative_path).name.startswith("test_")
    )


def _collect_ast_tests_for_origin(
    changed_path: str,
    graph: AstDependencyGraph,
    all_existing_tests: list[str],
) -> dict[str, int]:
    """从变更模块出发求反向依赖传递闭包，返回测试路径到最短跳数的映射。

    Args:
        changed_path: 变更的 ``.py`` 相对路径（可以是已删除文件）。
        graph: 反向依赖图。
        all_existing_tests: 当前磁盘上全部现存测试模块列表。

    Returns:
        ``{测试文件相对路径: 最短 import 反向边数（1 为测试直接导入变更模块）}``。
    """
    start_module = module_name_for_path(changed_path)
    if not start_module:
        return {}
    queue: deque[tuple[str, int]] = deque([(start_module, 0)])
    visited_modules = {start_module}
    test_distances: dict[str, int] = {}
    existing_test_set = set(all_existing_tests)

    while queue:
        current_module, current_distance = queue.popleft()
        for importer_path in sorted(graph.reverse_importers.get(current_module, ())):
            next_distance = current_distance + 1
            if _is_test_module_path(importer_path) and importer_path in existing_test_set:
                previous = test_distances.get(importer_path)
                if previous is None or next_distance < previous:
                    test_distances[importer_path] = next_distance
            if importer_path.startswith("tests/") and importer_path.endswith("/conftest.py"):
                conftest_dir = importer_path.rsplit("/", 1)[0]
                if conftest_dir != "tests":
                    for test_path in all_existing_tests:
                        if test_path.startswith(f"{conftest_dir}/"):
                            previous = test_distances.get(test_path)
                            if previous is None or next_distance < previous:
                                test_distances[test_path] = next_distance
            next_module = graph.path_to_module.get(importer_path, "")
            if next_module and next_module not in visited_modules:
                visited_modules.add(next_module)
                queue.append((next_module, next_distance))

    return test_distances


def _test_files_under_directory(repo_root: Path, relative_dir: str) -> list[str]:
    """列出指定相对目录下现存的 ``test_*.py`` 文件。"""
    target_dir = repo_root / relative_dir
    if not target_dir.is_dir():
        return []
    found: list[str] = []
    for path in target_dir.rglob("test_*.py"):
        if _SKIPPED_SCAN_DIRS & set(path.relative_to(repo_root).parts):
            continue
        if path.is_file():
            found.append(_relative_display(path, repo_root))
    return sorted(found)


def _project_test_map(root: Path, existing: set[str], changed: set[str]) -> dict[str, set[str]]:
    """按精确路径补充动态依赖。映射或目标异常时交给调用方回退全量。"""
    mapping = root / "tests/ci-test-map.json"
    if mapping.is_symlink():
        raise ValueError("映射文件不能是符号链接")
    if not mapping.exists():
        return {}
    groups = json.loads(mapping.read_text(encoding="utf-8"))
    if not isinstance(groups, list):
        raise ValueError("映射必须是分组列表")
    targets: dict[str, set[str]] = {}
    for group in groups:
        if not isinstance(group, dict) or group.keys() != {"paths", "tests"}:
            raise ValueError("映射组必须包含 paths 和 tests")
        paths, tests = group["paths"], group["tests"]
        if not all(isinstance(entries, list) and entries for entries in (paths, tests)):
            raise ValueError("路径和测试必须是非空列表")
        if not all(isinstance(path, str) and path for path in paths + tests):
            raise ValueError("路径必须是非空字符串")
        if changed.isdisjoint(paths):
            continue
        if not all(test in existing and _is_test_module_path(test) for test in tests):
            raise ValueError("专项测试文件不存在或路径无效")
        for path in paths:
            targets.setdefault(path, set()).update(tests)
    return targets


def _compile_frontend_patterns() -> tuple[list[re.Pattern[str]], bool]:
    """读取前端专项正则；环境变量未设置时使用模板默认覆盖范围。

    Returns:
        ``(编译后的正则列表, 是否全部有效)``。
    """
    raw_rules = os.environ.get(FRONTEND_PATTERNS_ENV_VAR)
    rules = (
        raw_rules.splitlines()
        if raw_rules and raw_rules.strip()
        else list(DEFAULT_FRONTEND_PATTERNS)
    )
    try:
        compiled = [re.compile(rule.strip()) for rule in rules if rule.strip()]
    except re.error:
        return [], False
    return compiled, True


def _mkdocs_outside_nav(source: str) -> tuple[str, str]:
    """提取 ``mkdocs.yml`` 顶层 ``nav`` 列表前后的文本，拒绝别名与非列表导航。

    Args:
        source: YAML 全文。

    Returns:
        ``(nav 前缀文本, nav 后缀文本)``。

    Raises:
        ValueError: 结构不支持独立比较顶层导航时抛出。
    """
    import yaml

    root = yaml.compose(source, Loader=yaml.SafeLoader)
    if not isinstance(root, yaml.MappingNode) or any(
        isinstance(token, yaml.tokens.AliasToken)
        for token in yaml.scan(source, Loader=yaml.SafeLoader)
    ):
        raise ValueError("无法独立比较顶层导航")
    nav_values = [value for key, value in root.value if key.value == "nav"]
    if len(nav_values) != 1:
        raise ValueError("顶层 nav 缺失或重复")
    nav = nav_values[0]
    if not isinstance(nav, yaml.SequenceNode) or nav.tag != "tag:yaml.org,2002:seq":
        raise ValueError("顶层 nav 必须是列表")
    return source[: nav.start_mark.index], source[nav.end_mark.index :]


def _is_mkdocs_nav_only_change(base_ref: str = "HEAD", repo_root: Path | None = None) -> bool:
    """比较基线与当前 ``mkdocs.yml``，仅顶层导航变化且可安全解析时返回 True。

    Args:
        base_ref: 用于 ``git show <base_ref>:mkdocs.yml`` 的基线引用。
        repo_root: 仓库根目录。

    Returns:
        确认仅顶层导航变化时返回 True，任何异常均保守返回 False。
    """
    root = PROJECT_ROOT if repo_root is None else repo_root
    try:
        config_path = root / "mkdocs.yml"
        if config_path.is_symlink() or not config_path.is_file():
            return False
        previous = _run_git(root, "show", f"{base_ref}:mkdocs.yml", check=True)
        current = config_path.read_text(encoding="utf-8")
        return previous != current and _mkdocs_outside_nav(previous) == _mkdocs_outside_nav(current)
    except Exception:
        return False


def _exemption_reason(
    relative_path: str,
    base_ref: str,
    frontend_patterns: list[re.Pattern[str]],
    repo_root: Path,
) -> str:
    """判断单路径是否属于明确免测 Python 的范围，返回空串表示非明确免测。"""
    if TEST_EXCLUDED_SUFFIX_PATTERN.search(relative_path):
        return "文档/图片/非代码后缀改动"
    if re.fullmatch(r"docs/prototypes/(?:[^/]+\.html|prototype-registry\.js)", relative_path):
        return "交互原型页面或注册表，由文档构建覆盖"
    if relative_path == "mkdocs.yml":
        if _is_mkdocs_nav_only_change(base_ref, repo_root):
            return "mkdocs.yml 仅修改顶层导航，由严格文档构建覆盖"
        return ""
    if any(pattern.fullmatch(relative_path) for pattern in frontend_patterns):
        return "纯前端改动，由前端构建/测试与浏览器专项覆盖"
    return ""


def classify_change_paths(
    change_paths: list[str],
    base_ref: str = "HEAD",
    repo_root: Path | None = None,
) -> ChangeSelection:
    """对变更路径集合做统一分类与 AST 增量选测（本地与远程唯一内核）。

    Args:
        change_paths: 原始变更路径（含删除旧路径、文档与未跟踪文件）。
        base_ref: 用于比较导航差异的基线引用。
        repo_root: 仓库根目录。

    Returns:
        ``ChangeSelection``：``incremental``（纯增量）、``skip``（明确免测/无差异跳过）、
        ``full``（未知影响或安全兜底全量）。
    """
    root = PROJECT_ROOT if repo_root is None else repo_root
    unique_paths = sorted({path for path in change_paths if path})
    if not unique_paths:
        reason = "差异为空，没有需要运行的关联 Python 测试"
        return ChangeSelection(MODE_SKIP, (), (reason,), {}, ())

    frontend_patterns, patterns_valid = _compile_frontend_patterns()
    if not patterns_valid:
        reason = "前端路径正则无效，无法可靠界定前端专项范围"
        return ChangeSelection(MODE_FULL, (), (reason,), {}, tuple(unique_paths))

    exempt_reasons: list[str] = []
    candidates: list[str] = []
    for relative_path in unique_paths:
        exemption_reason = _exemption_reason(relative_path, base_ref, frontend_patterns, root)
        if exemption_reason:
            exempt_reasons.append(f"{relative_path}：{exemption_reason}")
        else:
            candidates.append(relative_path)

    if not candidates:
        return ChangeSelection(MODE_SKIP, (), tuple(exempt_reasons), {}, ())

    all_existing_tests = _test_files_under_directory(root, "")
    all_guard_tests = [path for path in all_existing_tests if path.startswith("tests/guards/")]
    try:
        project_tests = _project_test_map(root, set(all_existing_tests), set(candidates))
    except (OSError, ValueError) as error:
        return ChangeSelection(MODE_FULL, (), (f"专项映射不可用：{error}",), {}, tuple(candidates))

    def _guard_matches(*patterns: str) -> list[str]:
        return [
            path
            for path in all_guard_tests
            if any(fnmatch.fnmatchcase(Path(path).name, pattern) for pattern in patterns)
        ]

    unknown_paths: set[str] = set()
    unknown_reasons: list[str] = []
    selected_reasons: dict[str, set[str]] = {}

    def _record_tests(test_paths: list[str], reason: str, origin_hits: set[str]) -> None:
        for test_path in test_paths:
            if not (root / test_path).is_file():
                continue
            origin_hits.add(test_path)
            selected_reasons.setdefault(test_path, set()).add(reason)

    needs_ast = any(
        path not in GLOBAL_IMPACT_PATHS
        and not path.startswith(GLOBAL_IMPACT_PREFIXES)
        and (path.endswith(".py") or path.startswith(("hooks/", "scripts/")))
        for path in candidates
    )
    graph = build_ast_dependency_graph(root) if needs_ast else None
    if graph is not None:
        non_candidate_errors = sorted(set(graph.syntax_errors) - set(candidates))
        for broken_path in non_candidate_errors[:5]:
            print(
                f"诊断：非变更文件 {broken_path} 存在语法错误，已跳过其 import 边："
                f"{graph.syntax_errors[broken_path]}",
                file=sys.stderr,
            )

    for relative_path in candidates:
        if relative_path in GLOBAL_IMPACT_PATHS or relative_path.startswith(GLOBAL_IMPACT_PREFIXES):
            unknown_paths.add(relative_path)
            unknown_reasons.append(f"{relative_path}：全局 Python 运行时配置变更，影响范围无法收窄")
            continue

        origin_hits: set[str] = set()
        required_guards = None
        if relative_path in TOOLING_GUARD_PATHS or relative_path.startswith(TOOLING_GUARD_PREFIXES):
            required_guards = all_guard_tests
            guard_scope = "工具链/工作流守卫映射"
        elif relative_path.startswith("alembic/") or relative_path == "alembic.ini":
            required_guards = _guard_matches("test_*migration*.py", "test_*alembic*.py")
            guard_scope = "迁移专项规则"
        elif relative_path.startswith(("hooks/", "scripts/")) and not relative_path.endswith(".py"):
            guard_tests = _guard_matches(f"test_{Path(relative_path).stem}*.py")
            required_guards = guard_tests or all_guard_tests
            guard_scope = "专项守卫目录映射" if guard_tests else "工具链脚本回退守卫测试"
        if required_guards is not None:
            _record_tests(required_guards, f"{relative_path}（{guard_scope}）", origin_hits)
            if not origin_hits:
                unknown_paths.add(relative_path)
                unknown_reasons.append(f"{relative_path}：{guard_scope}未找到对应测试")
            continue
        if _is_test_module_path(relative_path) and (root / relative_path).is_file():
            _record_tests([relative_path], f"{relative_path}（直接改动的测试）", origin_hits)

        if relative_path.startswith("tests/") and relative_path.endswith("/conftest.py"):
            conftest_dir = relative_path.rsplit("/", 1)[0]
            scoped_tests = _test_files_under_directory(root, conftest_dir)
            _record_tests(
                scoped_tests, f"{relative_path}（子目录 conftest.py 覆盖该目录测试）", origin_hits
            )
        elif relative_path.endswith(".py"):
            if graph is None:
                graph = build_ast_dependency_graph(root)
            if relative_path in graph.syntax_errors:
                unknown_paths.add(relative_path)
                unknown_reasons.append(
                    f"{relative_path}：语法错误导致 AST 解析失败，按未知影响处理"
                )
                continue
            ast_tests = _collect_ast_tests_for_origin(relative_path, graph, all_existing_tests)
            for test_path, distance in ast_tests.items():
                hop_label = "AST 直接依赖" if distance == 1 else f"AST 间接依赖 {distance} 跳"
                _record_tests([test_path], f"{relative_path}（{hop_label}）", origin_hits)
            if relative_path.startswith(("scripts/", "hooks/")):
                stem = Path(relative_path).stem
                stem_patterns = [f"test_{stem}*.py"]
                if stem.startswith("test_"):
                    stem_patterns.append(f"test_{stem[len('test_'):]}*.py")
                guard_tests = _guard_matches(*stem_patterns)
                if guard_tests:
                    _record_tests(
                        guard_tests, f"{relative_path}（脚本对应守卫测试映射）", origin_hits
                    )
                elif not origin_hits:
                    _record_tests(
                        all_guard_tests, f"{relative_path}（工具链脚本回退守卫测试）", origin_hits
                    )

        changed_file = root / relative_path
        if changed_file.is_file() and not changed_file.is_symlink():
            page_asset = re.fullmatch(
                r"docs/prototypes/(?!assets/)([\w-]+)/(?:index\.html|(?:assets/)?[\w.-]+\.(?:js|css))",
                relative_path,
            )
            if re.fullmatch(
                r"docs/prototypes/assets/prototype(?:-[\w-]+)?\.(?:js|css)", relative_path
            ) or (
                page_asset and (root / "docs/prototypes" / page_asset[1] / "index.html").is_file()
            ):
                _record_tests(
                    ["tests/guards/shared/test_prototype_assets.py"],
                    f"{relative_path}（原型静态资源）",
                    origin_hits,
                )
            if relative_path in project_tests:
                _record_tests(
                    sorted(project_tests[relative_path]),
                    f"{relative_path}（项目专项映射）",
                    origin_hits,
                )
            if re.fullmatch(r"tasks/evidence/[^/]+/evidence\.json", relative_path):
                _record_tests(
                    ["tests/guards/shared/test_check_prd_evidence.py"],
                    f"{relative_path}（验收证据）",
                    origin_hits,
                )
            if relative_path == ".gitignore":
                _record_tests(all_guard_tests, "根目录忽略规则（守卫测试）", origin_hits)
        if not origin_hits:
            unknown_paths.add(relative_path)
            unknown_reasons.append(f"{relative_path}：既未命中 AST 关联测试也未命中专项规则")

    if unknown_paths or not selected_reasons:
        reasons = [*unknown_reasons]
        if not selected_reasons and not reasons:
            reasons.append("非免测改动未选出任何现存测试文件，保守按全量处理")
        return ChangeSelection(
            MODE_FULL,
            (),
            tuple(reasons or list(exempt_reasons)),
            {},
            tuple(sorted(unknown_paths)),
        )

    sorted_tests = sorted(selected_reasons)
    return ChangeSelection(
        MODE_INCREMENTAL,
        tuple(sorted_tests),
        tuple(exempt_reasons),
        {test_path: "；".join(sorted(selected_reasons[test_path])) for test_path in sorted_tests},
        (),
    )


def _working_diff_base(repo_root: Path) -> str:
    """解析本地工作区 diff 的基线引用，无 HEAD 时回退空树。

    Args:
        repo_root: 仓库根目录。

    Returns:
        可用的 git 引用。
    """
    try:
        _run_git(repo_root, "rev-parse", "--verify", "HEAD", check=True)
        return "HEAD"
    except (subprocess.CalledProcessError, OSError, subprocess.SubprocessError):
        return _EMPTY_TREE_HASH


def collect_working_change_paths(repo_root: Path | None = None) -> tuple[list[str], str | None]:
    """采集本地工作区相对 HEAD 的全部原始差异（含未暂存、暂存、未跟踪与删除路径）。

    Args:
        repo_root: 仓库根目录。

    Returns:
        ``(去重排序后的路径列表, 错误信息)``；成功时错误信息为 None。
    """
    root = PROJECT_ROOT if repo_root is None else repo_root
    diff_base = _working_diff_base(root)
    try:
        paths: set[str] = set()
        for diff_args in (
            ("diff", "--name-only", "-z", "--no-renames", diff_base),
            ("diff", "--name-only", "-z", "--no-renames", "--cached"),
        ):
            paths.update(_git_z_paths(root, *diff_args))
        paths.update(_git_z_paths(root, "ls-files", "-z", "--others", "--exclude-standard"))
        return sorted(path for path in paths if path), None
    except (subprocess.SubprocessError, OSError) as git_error:
        return [], f"本地 Git 差异采集失败：{git_error}"


def collect_base_change_paths(
    base_ref: str, repo_root: Path | None = None
) -> tuple[list[str], str | None]:
    """采集远程 ``base_ref..HEAD`` 差异；缺失基线按需补拉，失败返回错误。

    Args:
        base_ref: 基线提交 SHA 或 Git 引用（如 PR 的 ``HEAD^1``、push 的 ``before``）。
        repo_root: 仓库根目录。

    Returns:
        ``(路径列表, 错误信息)``；基线无效、缺失补拉失败或 diff 失败时返回错误文本。
    """
    root = PROJECT_ROOT if repo_root is None else repo_root
    normalized_base = base_ref.strip()
    if not normalized_base or set(normalized_base) <= {"0"}:
        return [], f"远程基线引用缺失或无效：{base_ref!r}"
    try:
        _run_git(
            root, "rev-parse", "--verify", "--quiet", f"{normalized_base}^{{commit}}", check=True
        )
    except (subprocess.SubprocessError, OSError):
        try:
            subprocess.run(
                ["git", "fetch", "--no-tags", "origin", normalized_base],
                cwd=root,
                capture_output=True,
                encoding="utf-8",
                timeout=90,
                check=True,
            )
        except (subprocess.SubprocessError, OSError) as fetch_error:
            return [], f"基线 {normalized_base} 本地不存在且补拉失败：{fetch_error}"
    try:
        _run_git(
            root, "rev-parse", "--verify", "--quiet", f"{normalized_base}^{{commit}}", check=True
        )
        diff_paths = _git_z_paths(
            root, "diff", "--name-only", "-z", "--no-renames", normalized_base, "HEAD"
        )
        untracked_paths = _git_z_paths(root, "ls-files", "-z", "--others", "--exclude-standard")
        return sorted(set(diff_paths) | {p for p in untracked_paths if p}), None
    except (subprocess.SubprocessError, OSError) as diff_error:
        return [], f"远程 Git 基线差异解析失败：{diff_error}"


def build_local_plan(repo_root: Path | None = None) -> ChangeSelection:
    """构建本地工作区增量测试计划（供 just 入口与 conftest 兼容开关共用）。

    Args:
        repo_root: 仓库根目录。

    Returns:
        统一分类结果。
    """
    root = PROJECT_ROOT if repo_root is None else repo_root
    change_paths, error_message = collect_working_change_paths(root)
    if error_message is not None:
        return ChangeSelection(MODE_FULL, (), (error_message,), {}, ("<git-diff>",))
    return classify_change_paths(change_paths, base_ref="HEAD", repo_root=root)


def build_ci_plan(repo_root: Path | None = None) -> ChangeSelection:
    """按远程事件上下文构建 CI Python 测试计划（schedule/手动全量优先走全量）。

    Args:
        repo_root: 仓库根目录。

    Returns:
        统一分类结果。
    """
    event_name = (
        os.environ.get("CI_EVENT_NAME") or os.environ.get("GITHUB_EVENT_NAME") or ""
    ).strip()
    run_full_input = os.environ.get("CI_RUN_FULL_SUITE", "").strip().lower() == "true"
    if event_name == "schedule":
        return ChangeSelection(
            MODE_FULL,
            (),
            ("Nightly 定时触发（已通过 head_sha 去重），执行双库常规全量与成本棘轮",),
            {},
            (),
        )
    if event_name == "workflow_dispatch" and run_full_input:
        return ChangeSelection(
            MODE_FULL,
            (),
            ("手动 workflow_dispatch 开启 run_full_suite，强制执行常规全量与成本棘轮",),
            {},
            (),
        )

    base_ref = os.environ.get(BASE_REF_ENV_VAR, "").strip()
    if not base_ref:
        if event_name == "push":
            base_ref = os.environ.get("PUSH_BEFORE_SHA", "").strip()
        else:
            base_ref = "HEAD^1"
    change_paths, error_message = collect_base_change_paths(base_ref, repo_root)
    root = PROJECT_ROOT if repo_root is None else repo_root
    if error_message is not None:
        return ChangeSelection(MODE_FULL, (), (error_message,), {}, (base_ref or "<missing-base>",))
    return classify_change_paths(change_paths, base_ref=base_ref, repo_root=root)


def should_run_nightly(current_sha: str, last_success_sha: str | None) -> bool:
    """按当前 main HEAD 与上次成功 Nightly ``head_sha`` 判断是否需要跑全量。

    Args:
        current_sha: 当前 ``main`` 提交 SHA。
        last_success_sha: 上次成功 Nightly 的 ``head_sha``；无历史或查询失败为 None。

    Returns:
        SHA 不同、无历史、上次 SHA 为空或当前 SHA 为空时返回 True；完全一致返回 False。
    """
    if not current_sha or not last_success_sha:
        return True
    return current_sha.strip() != last_success_sha.strip()


def fetch_last_successful_nightly_sha(query: NightlyQuery) -> str | None:
    """通过 GitHub REST API 查询最近一次成功 schedule 运行的 ``head_sha``。

    Args:
        query: API 查询参数。

    Returns:
        ``head_sha`` 字符串；无历史、HTTP/网络/解析错误均返回 None 并打印不含凭据的诊断。
    """
    query_string = urllib.parse.urlencode(
        {"event": "schedule", "status": "success", "branch": query.branch, "per_page": 1}
    )
    workflow_part = urllib.parse.quote(query.workflow_file, safe="")
    url = (
        f"{query.api_url.rstrip('/')}/repos/{query.repository.strip('/')}/actions/workflows/"
        f"{workflow_part}/runs?{query_string}"
    )
    headers = {
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
        "User-Agent": "zata-nightly-head-sha-check",
    }
    if query.token:
        headers["Authorization"] = f"Bearer {query.token}"
    request = urllib.request.Request(url, headers=headers)
    try:
        with urllib.request.urlopen(request, timeout=query.timeout_seconds) as response:
            payload = json.loads(response.read().decode("utf-8"))
    except (urllib.error.URLError, OSError, ValueError) as api_error:
        print(f"警告：Nightly 最近成功运行查询失败（将保守执行全量）：{api_error}", file=sys.stderr)
        return None
    runs = payload.get("workflow_runs") if isinstance(payload, dict) else None
    if not isinstance(runs, list) or not runs or not isinstance(runs[0], dict):
        return None
    head_sha = runs[0].get("head_sha")
    return str(head_sha) if isinstance(head_sha, str) and head_sha else None


def evaluate_nightly_decision(
    query: NightlyQuery, current_sha: str, event_name: str
) -> tuple[bool, str]:
    """计算 Nightly 是否执行全量及人类可读原因。

    Args:
        query: REST 查询参数。
        current_sha: 当前提交 SHA。
        event_name: GitHub 事件名。

    Returns:
        ``(是否执行全量, 原因说明)``。
    """
    if event_name != "schedule":
        return True, f"非 schedule 事件（{event_name or 'unknown'}），无需 Nightly head_sha 去重"
    last_sha = fetch_last_successful_nightly_sha(query)
    if last_sha is None:
        return True, "未查到上次成功 Nightly（首次运行或 API 查询失败），保守执行双库常规全量"
    if should_run_nightly(current_sha, last_sha):
        return True, f"上次成功 Nightly head_sha={last_sha} 与当前 {current_sha} 不同，执行全量"
    return False, f"自上次成功 Nightly（head_sha={last_sha}）以来 main 无新提交，跳过全量测试与构建"


def _write_github_output(key: str, value: str) -> None:
    """向 ``$GITHUB_OUTPUT`` 追加单行输出（未设置该环境变量时跳过）。"""
    output_path = os.environ.get("GITHUB_OUTPUT", "")
    if output_path:
        with open(output_path, "a", encoding="utf-8") as output_file:
            output_file.write(f"{key}={value}\n")


def _append_github_summary(markdown_text: str) -> None:
    """向 ``$GITHUB_STEP_SUMMARY`` 追加 Markdown（未设置时跳过）。"""
    summary_path = os.environ.get("GITHUB_STEP_SUMMARY", "")
    if summary_path:
        with open(summary_path, "a", encoding="utf-8") as summary_file:
            summary_file.write(markdown_text.rstrip() + "\n\n")


def selection_to_markdown(selection: ChangeSelection) -> str:
    """把选择结果渲染为可打印/可写 step summary 的 Markdown 文本。

    Args:
        selection: 统一选择结果。

    Returns:
        Markdown 文本。
    """
    if selection.mode == MODE_INCREMENTAL:
        lines = [
            "### 增量 Python 测试选择（AST 反向依赖 + 专项规则）",
            "",
            f"共 {len(selection.test_paths)} 个测试文件，单次 pytest 批次执行：",
            "",
            "| 测试文件 | 命中原因 |",
            "|---|---|",
        ]
        lines.extend(
            f"| `{test_path}` | {selection.test_reasons.get(test_path, '关联规则')} |"
            for test_path in selection.test_paths
        )
        if selection.reasons:
            lines.extend(["", "同时包含明确免测路径：", *[f"- {r}" for r in selection.reasons]])
        return "\n".join(lines)
    if selection.mode == MODE_SKIP:
        lines = ["### 跳过 Python 测试（本次无需运行 Python 测试）", ""]
        lines.extend(f"- {reason}" for reason in selection.reasons)
        return "\n".join(lines)
    if not selection.unknown_paths:
        return "\n".join(["### 计划内全量测试", "", *[f"- {r}" for r in selection.reasons]])
    lines = ["### 回退常规全量 / 未知影响提示", ""]
    lines.append(
        "影响范围无法收窄：远程 CI 当次执行常规全量与成本棘轮；"
        "本地 `just test` 仅跑守卫测试兜底（如需本地全量请运行 `just test all`）："
    )
    lines.extend(["", *[f"- {reason}" for reason in selection.reasons]])
    return "\n".join(lines)


def local_guard_fallback_tests(repo_root: Path | None = None) -> tuple[str, ...]:
    """返回本地未知影响时用于快速兜底的 ``tests/guards/`` 守卫测试清单。

    Args:
        repo_root: 仓库根目录，默认取脚本所在仓库根。

    Returns:
        有序的守卫测试相对路径元组。
    """
    root = PROJECT_ROOT if repo_root is None else repo_root
    return tuple(_test_files_under_directory(root, "tests/guards"))


def _write_plan_files(
    selection: ChangeSelection,
    json_file: str,
    files_file: str,
    summary_file: str,
    *,
    local_fallback_tests: tuple[str, ...] = (),
) -> None:
    """把计划 JSON、测试文件清单与摘要落盘到调用方指定路径。

    Args:
        selection: 统一选择结果。
        json_file: 计划 JSON 输出路径。
        files_file: 测试路径逐行清单输出路径。
        summary_file: Markdown 摘要输出路径。
        local_fallback_tests: 本地未知影响时的守卫兜底测试列表（仅 ``local-plan`` 填充）。
    """
    effective_files = (
        local_fallback_tests
        if selection.mode == MODE_FULL and local_fallback_tests
        else selection.test_paths
    )
    payload = {
        "mode": selection.mode,
        "policy_version": SELECTION_POLICY_VERSION,
        "test_paths": list(selection.test_paths),
        "local_fallback_tests": list(local_fallback_tests),
        "test_reasons": selection.test_reasons,
        "reasons": list(selection.reasons),
        "unknown_paths": list(selection.unknown_paths),
    }
    Path(json_file).write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    Path(files_file).write_text("".join(f"{path}\n" for path in effective_files), encoding="utf-8")
    Path(summary_file).write_text(selection_to_markdown(selection) + "\n", encoding="utf-8")


def _handle_local_plan(args: argparse.Namespace) -> int:
    """处理 ``local-plan``：stdout 仅输出 ``mode`` 供 shell 捕获。"""
    selection = build_local_plan()
    fallback_tests = local_guard_fallback_tests() if selection.mode == MODE_FULL else ()
    _write_plan_files(
        selection,
        args.json_file,
        args.files_file,
        args.summary_file,
        local_fallback_tests=fallback_tests,
    )
    print(selection.mode)
    return 0


def _handle_ci_plan(args: argparse.Namespace) -> int:
    """处理 ``ci-plan``：写 ``GITHUB_OUTPUT``、计划文件与 step summary。"""
    selection = build_ci_plan()
    _write_plan_files(selection, args.json_file, args.files_file, args.summary_file)
    _write_github_output("mode", selection.mode)
    _append_github_summary(selection_to_markdown(selection))
    print(selection_to_markdown(selection))
    return 0


def _handle_nightly_check(args: argparse.Namespace) -> int:
    """处理 ``nightly-check``：stdout 仅输出 ``should_run=...`` 供 ``$GITHUB_OUTPUT``。"""
    query = NightlyQuery(
        api_url=args.api_url,
        repository=args.repository,
        workflow_file=args.workflow_file,
        branch=args.branch,
        token=os.environ.get("NIGHTLY_GITHUB_TOKEN", "") or os.environ.get("GITHUB_TOKEN", ""),
        timeout_seconds=args.timeout_seconds,
    )
    should_run, reason = evaluate_nightly_decision(query, args.head_sha, args.event_name)
    _append_github_summary(f"### Nightly 全量判定\n\n- {reason}\n")
    _write_github_output("should_run", "true" if should_run else "false")
    print(f"判定说明：{reason}", file=sys.stderr)
    print(f"should_run={'true' if should_run else 'false'}")
    return 0


def _handle_policy_version(_args: argparse.Namespace) -> int:
    """处理 ``policy-version``：输出选集策略版本号供标记绑定校验。"""
    print(SELECTION_POLICY_VERSION)
    return 0


def build_parser() -> argparse.ArgumentParser:
    """构建命令行解析器。

    Returns:
        配置好子命令的 ``ArgumentParser``。
    """
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    subparsers = parser.add_subparsers(dest="command", required=True)

    local_parser = subparsers.add_parser("local-plan", help="计算本地纯增量 Python 测试计划")
    local_parser.add_argument("--json-file", required=True, help="计划 JSON 输出路径")
    local_parser.add_argument("--files-file", required=True, help="测试路径清单输出路径")
    local_parser.add_argument("--summary-file", required=True, help="摘要 Markdown 输出路径")
    local_parser.set_defaults(handler=_handle_local_plan)

    ci_parser = subparsers.add_parser("ci-plan", help="计算远程 CI 测试计划并写 GitHub 输出")
    ci_parser.add_argument("--json-file", required=True, help="计划 JSON 输出路径")
    ci_parser.add_argument("--files-file", required=True, help="测试路径清单输出路径")
    ci_parser.add_argument("--summary-file", required=True, help="摘要 Markdown 输出路径")
    ci_parser.set_defaults(handler=_handle_ci_plan)

    nightly_parser = subparsers.add_parser("nightly-check", help="判定 Nightly 是否运行全量")
    nightly_parser.add_argument(
        "--event-name",
        default=os.environ.get("GITHUB_EVENT_NAME", ""),
        help="事件名，默认 GITHUB_EVENT_NAME",
    )
    nightly_parser.add_argument(
        "--head-sha",
        default=os.environ.get("GITHUB_SHA", ""),
        help="当前提交 SHA，默认 GITHUB_SHA",
    )
    nightly_parser.add_argument(
        "--branch",
        default=os.environ.get("GITHUB_REF_NAME", "") or "main",
        help="分支名",
    )
    nightly_parser.add_argument("--workflow-file", default="ci.yml", help="workflow 文件名")
    nightly_parser.add_argument(
        "--api-url",
        default=os.environ.get("GITHUB_API_URL", "https://api.github.com"),
        help="GitHub REST API 根地址",
    )
    nightly_parser.add_argument(
        "--repository",
        default=os.environ.get("GITHUB_REPOSITORY", ""),
        help="owner/repo",
    )
    nightly_parser.add_argument("--timeout-seconds", type=float, default=15.0)
    nightly_parser.set_defaults(handler=_handle_nightly_check)

    policy_parser = subparsers.add_parser("policy-version", help="输出选集策略版本")
    policy_parser.set_defaults(handler=_handle_policy_version)
    return parser


def main(argv: list[str] | None = None) -> int:
    """命令行入口。

    Args:
        argv: 参数列表，默认取 ``sys.argv[1:]``。

    Returns:
        子命令处理函数返回的进程退出码。
    """
    parser = build_parser()
    args = parser.parse_args(argv)
    return int(args.handler(args))


if __name__ == "__main__":
    raise SystemExit(main())
