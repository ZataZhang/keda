"""守护 AST 纯增量选集与按需 Nightly 判定逻辑的守卫测试（guard test；被测对象：
``scripts/shared/testing/test_tiers.py``）。

本地 ``just test`` / ``just test-changed`` 与远程 PR / ``main`` push 共享同一
``classify_change_paths`` 内核。选集漏掉间接调用方、把固定核心名单并回来、把未知影响
误当增量空集放行、或 Nightly 在 ``head_sha`` 未变时仍烧全量算力，都不会被普通业务用例
发现，因此在这里用行为断言钉死契约。

测试把仓库根放在 ``tmp_path`` 下的隔离目录，文件扫描与 AST 解析走真实实现；git 输出
按测试场景回放或建在真实临时 git 仓库里。
"""

from __future__ import annotations

import importlib.util
import json
import os
import subprocess
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Iterator

import pytest

_PROJECT_ROOT_PATH = Path(__file__).resolve().parents[3]
_SCRIPT_PATH = _PROJECT_ROOT_PATH / "scripts" / "shared" / "testing" / "test_tiers.py"
_SCRIPT_SPEC = importlib.util.spec_from_file_location("test_tiers_under_guard", _SCRIPT_PATH)
assert _SCRIPT_SPEC is not None
assert _SCRIPT_SPEC.loader is not None
tiers = importlib.util.module_from_spec(_SCRIPT_SPEC)
_SCRIPT_SPEC.loader.exec_module(tiers)


@pytest.fixture(autouse=True)
def _clean_git_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """隔离宿主 GIT_* 环境变量，避免临时仓库命令作用到外层 worktree。"""
    for variable in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE"):
        monkeypatch.delenv(variable, raising=False)


def _write_files(repo_root: Path, file_sources: dict[str, str]) -> None:
    """按相对路径映射在临时目录写入文件内容。"""
    for relative_path, source_text in file_sources.items():
        target_path = repo_root / relative_path
        target_path.parent.mkdir(parents=True, exist_ok=True)
        target_path.write_text(source_text, encoding="utf-8")


@pytest.fixture
def ast_repo(tmp_path: Path) -> Path:
    """含直接、两跳/三跳间接、相对导入与无关测试的标准 AST 场景仓库。"""
    root = tmp_path.resolve()
    _write_files(
        root,
        {
            "src/pkgcore/base_unit.py": "def calc(value):\n    return value + 1\n",
            "src/pkgmid/mid_service.py": (
                "from pkgcore.base_unit import calc\n\n"
                "def transform(value):\n    return calc(value) * 2\n"
            ),
            "src/pkgtop/top_flow.py": (
                "from pkgmid.mid_service import transform\n\n"
                "def run_flow(value):\n    return transform(value) + 3\n"
            ),
            "src/pkgcore/shared_helper.py": "def shared_value():\n    return 42\n",
            "src/pkgcore/rel_consumer.py": (
                "from .sub_pkg.helper import helper_value\n\n"
                "def use_relative():\n    return helper_value()\n"
            ),
            "src/pkgcore/sub_pkg/__init__.py": "from . import helper\n",
            "src/pkgcore/sub_pkg/helper.py": ("def helper_value():\n    return 7\n"),
            "tests/unit/test_base_direct.py": (
                "from pkgcore.base_unit import calc\n\n"
                "def test_calc():\n    assert calc(1) == 2\n"
            ),
            "tests/flow/test_mid_caller.py": (
                "from pkgmid.mid_service import transform\n\n"
                "def test_mid():\n    assert transform(1) == 4\n"
            ),
            "tests/flow/test_top_indirect.py": (
                "from pkgtop.top_flow import run_flow\n\n"
                "def test_top():\n    assert run_flow(1) == 9\n"
            ),
            "tests/rel/test_relative_caller.py": (
                "from pkgcore.rel_consumer import use_relative\n\n"
                "def test_rel():\n    assert use_relative() == 7\n"
            ),
            "tests/unrelated/test_unrelated_topic.py": "def test_ok():\n    assert True\n",
            "tests/subpkg/conftest.py": "# subpackage fixture config\n",
            "tests/subpkg/test_alpha.py": "def test_a():\n    pass\n",
            "tests/subpkg/nested/test_nested.py": "def test_n():\n    pass\n",
            "tests/other/test_outside.py": "def test_out():\n    pass\n",
        },
    )
    return root


def test_absolute_import_transitive_closure_hits_indirect_callers_not_unrelated(
    ast_repo: Path,
) -> None:
    """改底层不同名模块命中直接测试与两跳/三跳间接测试，无关测试为零。"""
    selection = tiers.classify_change_paths(["src/pkgcore/base_unit.py"], repo_root=ast_repo)

    assert selection.mode == tiers.MODE_INCREMENTAL
    assert set(selection.test_paths) == {
        "tests/unit/test_base_direct.py",
        "tests/flow/test_mid_caller.py",
        "tests/flow/test_top_indirect.py",
    }
    assert "tests/unrelated/test_unrelated_topic.py" not in selection.test_paths
    direct_reason = selection.test_reasons["tests/unit/test_base_direct.py"]
    indirect_reason = selection.test_reasons["tests/flow/test_top_indirect.py"]
    assert "直接" in direct_reason
    assert "间接" in indirect_reason


def test_type_checking_imports_keep_runtime_paths_and_fallback(ast_repo: Path) -> None:
    """纯类型导入不传递，else、延迟导入和无法确认绑定的路径仍保留。"""
    _write_files(
        ast_repo,
        {
            "src/pkgcore/type_edge.py": (
                "from typing import TYPE_CHECKING\n"
                "import os\n"
                "if TYPE_CHECKING:\n"
                "    from pkgcore.base_unit import calc\n"
                "    import pkgcore.only_type\n"
                "else:\n"
                "    import pkgcore.runtime\n"
                "def lazy():\n"
                "    import pkgcore.lazy\n"
            ),
            "src/pkgcore/only_type.py": "",
            "src/pkgcore/runtime.py": "",
            "src/pkgcore/lazy.py": "",
            "tests/test_consumer.py": "import pkgcore.type_edge\n",
        },
    )
    consumer = "tests/test_consumer.py"
    for module in ("base_unit", "only_type", "runtime", "lazy"):
        plan = tiers.classify_change_paths([f"src/pkgcore/{module}.py"], repo_root=ast_repo)
        assert (consumer in plan.test_paths) == (module in {"runtime", "lazy"})
        if module == "only_type":
            assert plan.mode == tiers.MODE_FULL

    for binding in (
        "TYPE_CHECKING = True",
        "from typing import TYPE_CHECKING\nTYPE_CHECKING = True",
        "from typing import TYPE_CHECKING\nfrom other import flag as TYPE_CHECKING",
        "from .typing import TYPE_CHECKING",
        "from typing import TYPE_CHECKING\nfrom other import *",
    ):
        source = f"{binding}\nif TYPE_CHECKING:\n    import pkgcore.base_unit\n"
        _write_files(ast_repo, {"src/pkgcore/type_edge.py": source})
        plan = tiers.classify_change_paths(["src/pkgcore/base_unit.py"], repo_root=ast_repo)
        assert consumer in plan.test_paths, binding


def test_relative_imports_resolve_package_levels_and_init(ast_repo: Path) -> None:
    """level=1 相对导入与包 __init__ 导入都能沿反向图找到上层测试。"""
    selection = tiers.classify_change_paths(["src/pkgcore/sub_pkg/helper.py"], repo_root=ast_repo)

    assert selection.mode == tiers.MODE_INCREMENTAL
    assert "tests/rel/test_relative_caller.py" in selection.test_paths
    assert "tests/unrelated/test_unrelated_topic.py" not in selection.test_paths


def test_src_prefixed_and_package_import_styles_resolve_to_canonical_module(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """`src.` 前缀绝对导入与包 from 导入均归一到规范模块建边。"""
    root = tmp_path.resolve()
    _write_files(
        root,
        {
            "src/v150/leaf.py": "VALUE = 1\n",
            "tests/test_v150_positive.py": (
                "from v150.leaf import VALUE\n\ndef test_positive():\n    assert VALUE > 0\n"
            ),
            "tests/test_v150_exact.py": (
                "from src.v150.leaf import VALUE\n\ndef test_exact():\n    assert VALUE == 1\n"
            ),
            "tests/test_v150_import_stmt.py": (
                "import src.v150.leaf\n\ndef test_imp():\n    assert src.v150.leaf.VALUE == 1\n"
            ),
            "tests/test_v150_pkg_from.py": (
                "from src.v150 import leaf\n\ndef test_from():\n    assert leaf.VALUE == 1\n"
            ),
            "tests/test_v150_unrelated.py": "def test_u():\n    pass\n",
        },
    )
    _init_git_repo(root)

    selection = tiers.classify_change_paths(["src/v150/leaf.py"], repo_root=root)
    expected = {
        "tests/test_v150_positive.py",
        "tests/test_v150_exact.py",
        "tests/test_v150_import_stmt.py",
        "tests/test_v150_pkg_from.py",
    }
    assert selection.mode == tiers.MODE_INCREMENTAL
    assert set(selection.test_paths) == expected

    # PR 与多提交推送的计划应保留所有导入形式。
    (root / "src/v150/leaf.py").write_text("VALUE = 2\n", encoding="utf-8")
    subprocess.run(["git", "add", "-A"], cwd=root, check=True)
    subprocess.run(["git", "commit", "--quiet", "-m", "change leaf"], cwd=root, check=True)
    before_sha = tiers._run_git(root, "rev-parse", "HEAD^1").strip()

    for event_name, base_ref in (("pull_request", "HEAD^1"), ("push", before_sha)):
        monkeypatch.setenv("CI_EVENT_NAME", event_name)
        monkeypatch.setenv(tiers.BASE_REF_ENV_VAR, base_ref)
        ci_plan = tiers.build_ci_plan(root)
        assert ci_plan.mode == tiers.MODE_INCREMENTAL
        assert set(ci_plan.test_paths) == expected


def test_stdlib_named_src_module_never_hijacks_stdlib_import_edges(tmp_path: Path) -> None:
    """`types.py` 等业务模块不抢占 `import types` / `from types import ...` 标准库调用边。"""
    root = tmp_path.resolve()
    _write_files(
        root,
        {
            "src/demo/types.py": "VALUE = 'custom'\n",
            "src/demo/user.py": "from demo.types import VALUE\n\ndef f():\n    return VALUE\n",
            "tests/test_custom_types_user.py": (
                "from demo.user import f\n\ndef test_f():\n    assert f() == 'custom'\n"
            ),
            "tests/test_stdlib_types_from.py": (
                "from types import ModuleType\n\ndef test_t():\n    assert ModuleType is not None\n"
            ),
            "tests/test_stdlib_types_import.py": (
                "import types\n\ndef test_t2():\n    assert types.ModuleType is not None\n"
            ),
        },
    )

    selection = tiers.classify_change_paths(["src/demo/types.py"], repo_root=root)
    assert selection.mode == tiers.MODE_INCREMENTAL
    assert selection.test_paths == ("tests/test_custom_types_user.py",)


def test_circular_import_terminates_and_collects_reachable_tests(tmp_path: Path) -> None:
    """两个模块循环 import 时 BFS 不死循环，仍选出两端可达的测试。"""
    root = tmp_path.resolve()
    _write_files(
        root,
        {
            "src/cycmod/a_node.py": (
                "from cycmod.b_node import b_func\n\ndef a_func():\n    return 1\n"
            ),
            "src/cycmod/b_node.py": (
                "from cycmod.a_node import a_func\n\ndef b_func():\n    return 2\n"
            ),
            "tests/test_cyc.py": "from cycmod.a_node import a_func\n\ndef test_a():\n    pass\n",
        },
    )

    selection = tiers.classify_change_paths(["src/cycmod/a_node.py"], repo_root=root)

    assert selection.mode == tiers.MODE_INCREMENTAL
    assert selection.test_paths == ("tests/test_cyc.py",)


def test_deleted_module_path_still_matches_existing_importers(ast_repo: Path) -> None:
    """已删除源码文件不在磁盘上时，仍按历史模块名命中引用它的测试。"""
    _write_files(ast_repo, {"tests/test_removed.py": "import src.pkgcore.base_unit\n"})
    (ast_repo / "src/pkgcore/base_unit.py").unlink()

    selection = tiers.classify_change_paths(["src/pkgcore/base_unit.py"], repo_root=ast_repo)

    assert "tests/test_removed.py" in selection.test_paths
    assert selection.mode == tiers.MODE_INCREMENTAL
    assert "tests/flow/test_top_indirect.py" in selection.test_paths
    assert "tests/unrelated/test_unrelated_topic.py" not in selection.test_paths


def test_shared_module_uses_ast_closure_instead_of_global_blanket(ast_repo: Path) -> None:
    """共享/底层模块默认走 AST 闭包，不再按目录一刀切判未知影响。"""
    _write_files(
        ast_repo,
        {
            "src/backend/shared/shared_rule.py": "def rule():\n    return 1\n",
            "tests/unit/test_shared_rule_caller.py": (
                "from backend.shared.shared_rule import rule\n\n" "def test_rule():\n    pass\n"
            ),
        },
    )

    selection = tiers.classify_change_paths(
        ["src/backend/shared/shared_rule.py"], repo_root=ast_repo
    )

    assert selection.mode == tiers.MODE_INCREMENTAL
    assert selection.test_paths == ("tests/unit/test_shared_rule_caller.py",)


def test_subdirectory_conftest_covers_only_its_tree_and_root_is_global(ast_repo: Path) -> None:
    """子目录 conftest.py 选该目录全部测试；根 tests/conftest.py 归入全局未知影响。"""
    sub_selection = tiers.classify_change_paths(["tests/subpkg/conftest.py"], repo_root=ast_repo)

    assert sub_selection.mode == tiers.MODE_INCREMENTAL
    assert sub_selection.test_paths == (
        "tests/subpkg/nested/test_nested.py",
        "tests/subpkg/test_alpha.py",
    )

    root_selection = tiers.classify_change_paths(["tests/conftest.py"], repo_root=ast_repo)
    assert root_selection.mode == tiers.MODE_FULL
    assert root_selection.test_paths == ()
    assert root_selection.unknown_paths == ("tests/conftest.py",)


@pytest.mark.parametrize(
    "global_path",
    [
        "tests/conftest.py",
        "pytest.ini",
        "pyproject.toml",
        "uv.lock",
        ".pre-commit-config.yaml",
    ],
)
def test_global_config_paths_return_full_mode(ast_repo: Path, global_path: str) -> None:
    """全局 Python 运行时配置命中未知影响：返回 full 且不携带部分增量测试列表。"""
    selection = tiers.classify_change_paths([global_path], repo_root=ast_repo)

    assert selection.mode == tiers.MODE_FULL
    assert selection.test_paths == ()
    assert global_path in selection.unknown_paths


def test_tooling_config_and_workflow_paths_map_to_guards_when_present(tmp_path: Path) -> None:
    """工具链、工作流与未匹配具体守卫的脚本在有 tests/guards/ 时映射到守卫测试。"""
    root = tmp_path.resolve()
    _write_files(
        root,
        {
            "tests/guards/test_guard_alpha.py": "def test_g():\n    pass\n",
            "tests/guards/shared/test_guard_beta.py": "def test_g2():\n    pass\n",
            "scripts/dev/unmatched_helper.py": "VALUE = 1\n",
        },
    )
    expected_guards = (
        "tests/guards/shared/test_guard_beta.py",
        "tests/guards/test_guard_alpha.py",
    )

    for tooling_path in (
        "justfile",
        "justfile.shared",
        ".kedacode.toml",
        ".github/workflows/ci.yml",
        "scripts/dev/unmatched_helper.py",
    ):
        selection = tiers.classify_change_paths([tooling_path], repo_root=root)
        assert selection.mode == tiers.MODE_INCREMENTAL
        assert selection.test_paths == expected_guards

    assert tiers.local_guard_fallback_tests(repo_root=root) == expected_guards


def test_exempt_paths_and_mixed_changes(ast_repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """文档/图片/纯前端/nav-only 免测；混合可映射走增量，混入未知走全量。"""
    docs_only = tiers.classify_change_paths(["docs/guide.md", "docs/arch.png"], repo_root=ast_repo)
    assert docs_only.mode == tiers.MODE_SKIP
    assert docs_only.test_paths == ()

    frontend_only = tiers.classify_change_paths(["frontend-admin/src/App.tsx"], repo_root=ast_repo)
    assert frontend_only.mode == tiers.MODE_SKIP
    assert any("前端" in reason for reason in frontend_only.reasons)

    mixed_incremental = tiers.classify_change_paths(
        ["docs/guide.md", "tests/unit/test_base_direct.py"], repo_root=ast_repo
    )
    assert mixed_incremental.mode == tiers.MODE_INCREMENTAL
    assert mixed_incremental.test_paths == ("tests/unit/test_base_direct.py",)

    mixed_unknown = tiers.classify_change_paths(
        ["docs/guide.md", "tests/unit/test_base_direct.py", "pytest.ini"], repo_root=ast_repo
    )
    assert mixed_unknown.mode == tiers.MODE_FULL
    assert "pytest.ini" in mixed_unknown.unknown_paths

    monkeypatch.setenv(tiers.FRONTEND_PATTERNS_ENV_VAR, "[invalid")
    invalid_regex = tiers.classify_change_paths(["frontend-admin/src/App.tsx"], repo_root=ast_repo)
    assert invalid_regex.mode == tiers.MODE_FULL


def test_empty_diff_is_explicit_skip(ast_repo: Path) -> None:
    """无差异输入返回明确 skip 空集，绝不返回带空列表的 incremental。"""
    selection = tiers.classify_change_paths([], repo_root=ast_repo)
    assert selection.mode == tiers.MODE_SKIP
    assert selection.test_paths == ()


def test_unmapped_new_module_without_tests_is_unknown(ast_repo: Path) -> None:
    """新增但没有任何 import 调用方/测试的模块按未知影响处理而非放行空增量。"""
    _write_files(ast_repo, {"src/pkgcore/brand_new_no_caller.py": "def f():\n    return 0\n"})
    selection = tiers.classify_change_paths(
        ["src/pkgcore/brand_new_no_caller.py"], repo_root=ast_repo
    )
    assert selection.mode == tiers.MODE_FULL
    assert "src/pkgcore/brand_new_no_caller.py" in selection.unknown_paths


def test_changed_syntax_error_file_is_unknown_and_non_changed_diagnostic_only(
    ast_repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """变更语法错误文件判未知；非变更语法错误文件打印诊断且不污染其他选集。"""
    _write_files(ast_repo, {"src/pkgcore/broken_changed.py": "def broken(:\n"})
    selection = tiers.classify_change_paths(["src/pkgcore/broken_changed.py"], repo_root=ast_repo)
    assert selection.mode == tiers.MODE_FULL
    assert any("语法错误" in reason for reason in selection.reasons)

    _write_files(ast_repo, {"src/pkgcore/broken_bystander.py": "def broken(:\n"})
    other = tiers.classify_change_paths(["src/pkgcore/base_unit.py"], repo_root=ast_repo)
    captured = capsys.readouterr()
    assert other.mode == tiers.MODE_INCREMENTAL
    assert "broken_bystander.py" in captured.err


def test_migration_and_script_special_mappings(tmp_path: Path) -> None:
    """迁移目录映射迁移守卫测试；脚本按 AST 或守卫文件名映射命中。"""
    root = tmp_path.resolve()
    _write_files(
        root,
        {
            "tests/guards/test_migrations.py": "def test_m():\n    pass\n",
            "tests/guards/test_alembic_rules.py": "def test_a():\n    pass\n",
            "scripts/shared/testing/custom_tool.py": "VALUE = 1\n",
            "tests/guards/shared/test_custom_tool.py": (
                "from scripts.shared.testing.custom_tool import VALUE\n\n"
                "def test_t():\n    pass\n"
            ),
            "hooks/shared/my_hook.sh": "#!/bin/sh\n",
            "tests/guards/shared/test_my_hook.py": "def test_h():\n    pass\n",
        },
    )

    migration = tiers.classify_change_paths(["alembic/versions/0001_demo.py"], repo_root=root)
    assert migration.mode == tiers.MODE_INCREMENTAL
    assert set(migration.test_paths) == {
        "tests/guards/test_migrations.py",
        "tests/guards/test_alembic_rules.py",
    }

    script = tiers.classify_change_paths(["scripts/shared/testing/custom_tool.py"], repo_root=root)
    assert script.mode == tiers.MODE_INCREMENTAL
    assert script.test_paths == ("tests/guards/shared/test_custom_tool.py",)

    hook_sh = tiers.classify_change_paths(["hooks/shared/my_hook.sh"], repo_root=root)
    assert hook_sh.mode == tiers.MODE_INCREMENTAL
    assert hook_sh.test_paths == ("tests/guards/shared/test_my_hook.py",)


def test_mkdocs_nav_only_exemption_uses_git_baseline(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """mkdocs.yml 仅 nav 变化免测，插件等结构变化判未知。"""
    root = tmp_path.resolve()
    base_config = "site_name: 示例\nnav:\n  - 首页: index.md\nplugins: [search]\n"
    nav_config = "site_name: 示例\nnav:\n  - 主页: index.md\nplugins: [search]\n"
    other_config = base_config.replace("search", "other")
    _write_files(root, {"mkdocs.yml": nav_config})
    monkeypatch.setattr(tiers, "_run_git", lambda *args, **kwargs: base_config)

    assert tiers.classify_change_paths(["mkdocs.yml"], repo_root=root).mode == tiers.MODE_SKIP

    (root / "mkdocs.yml").write_text(other_config, encoding="utf-8")
    assert tiers.classify_change_paths(["mkdocs.yml"], repo_root=root).mode == tiers.MODE_FULL


def _init_git_repo(repo_root: Path) -> None:
    """初始化带基础 git 配置的临时仓库并提交当前文件。"""
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    for args in (
        ("init", "--quiet"),
        ("config", "user.name", "guard"),
        ("config", "user.email", "guard@example.com"),
        ("config", "commit.gpgsign", "false"),
        ("add", "-A"),
        ("commit", "--quiet", "--no-gpg-sign", "-m", "base"),
    ):
        subprocess.run(["git", *args], cwd=repo_root, env=env, check=True)


def test_base_diff_preserves_deleted_and_renamed_old_paths(tmp_path: Path) -> None:
    """真实 git 基线 diff 使用 --no-renames，保留删除与重命名旧路径并支持多提交。"""
    root = tmp_path.resolve()
    _write_files(
        root,
        {
            "src/pkgcore/base_unit.py": "def calc(v):\n    return v\n",
            "tests/test_base.py": "from pkgcore.base_unit import calc\n",
        },
    )
    _init_git_repo(root)
    base_sha = tiers._run_git(root, "rev-parse", "HEAD").strip()

    (root / "src/pkgcore/base_unit.py").unlink()
    _write_files(
        root,
        {
            "src/pkgcore/renamed_unit.py": "def calc(v):\n    return v\n",
            "docs/new_note.md": "note\n",
        },
    )
    subprocess.run(["git", "add", "-A"], cwd=root, check=True)
    subprocess.run(["git", "commit", "--quiet", "-m", "rename and add"], cwd=root, check=True)
    subprocess.run(
        ["git", "commit", "--quiet", "--allow-empty", "-m", "empty"], cwd=root, check=True
    )

    paths, error_message = tiers.collect_base_change_paths(base_sha, root)

    assert error_message is None
    assert "src/pkgcore/base_unit.py" in paths
    assert "src/pkgcore/renamed_unit.py" in paths
    assert "docs/new_note.md" in paths


def test_missing_baseline_or_missing_origin_falls_back_to_full(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """基线缺失且补拉失败时返回错误，CI 计划保守回退 full。"""
    root = tmp_path.resolve()
    _write_files(root, {"tests/test_ok.py": "def test_ok():\n    pass\n"})
    _init_git_repo(root)
    monkeypatch.setattr(tiers, "PROJECT_ROOT", root)

    paths, error_message = tiers.collect_base_change_paths("0" * 40, root)
    assert paths == [] and error_message is not None

    missing_paths, missing_error = tiers.collect_base_change_paths("missing-base-ref", root)
    assert missing_paths == [] and missing_error is not None

    monkeypatch.setenv("CI_EVENT_NAME", "pull_request")
    monkeypatch.setenv(tiers.BASE_REF_ENV_VAR, "missing-base-ref")
    assert tiers.build_ci_plan(root).mode == tiers.MODE_FULL


def test_nightly_should_run_truth_table() -> None:
    """同 SHA 跳过，SHA 不同 / 无历史 / 空当前 SHA 均执行。"""
    assert tiers.should_run_nightly("abc", "abc") is False
    assert tiers.should_run_nightly("abc", "def") is True
    assert tiers.should_run_nightly("abc", None) is True
    assert tiers.should_run_nightly("", "abc") is True


class _FakeGitHubApiHandler(BaseHTTPRequestHandler):
    """按服务端上下文里的响应表回放 GitHub workflow runs REST 响应。"""

    def do_GET(self) -> None:  # noqa: N802
        config = self.server.response_config  # type: ignore[attr-defined]
        self.server.request_count += 1  # type: ignore[attr-defined]
        status_code = config.get("status", 200)
        body = config.get("body", '{"workflow_runs": []}').encode("utf-8")
        self.send_response(status_code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format: str, *args: object) -> None:
        return


@pytest.fixture
def github_api_server() -> Iterator[object]:
    """启动本地真实 HTTP 服务模拟 GitHub REST 端点。"""
    server = ThreadingHTTPServer(("127.0.0.1", 0), _FakeGitHubApiHandler)
    server.response_config = {"status": 200, "body": '{"workflow_runs": []}'}  # type: ignore[attr-defined]
    server.request_count = 0  # type: ignore[attr-defined]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield server
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def test_nightly_head_sha_decision_through_real_http_and_cli(
    github_api_server: object, tmp_path: Path
) -> None:
    """用真实 HTTP 请求验证同 SHA 跳过、新 SHA/无历史/500 执行，及 CLI 输出与 GITHUB_OUTPUT。"""
    host, port = github_api_server.server_address
    api_url = f"http://{host}:{port}"
    query = tiers.NightlyQuery(
        api_url=api_url,
        repository="owner/repo",
        workflow_file="ci.yml",
        branch="main",
        token="local-test-token",
        timeout_seconds=5.0,
    )

    github_api_server.response_config = {  # type: ignore[attr-defined]
        "status": 200,
        "body": json.dumps({"workflow_runs": [{"head_sha": "sha-one"}]}),
    }
    run_decision, run_reason = tiers.evaluate_nightly_decision(query, "sha-one", "schedule")
    assert run_decision is False
    assert "无新提交" in run_reason

    run_decision, _ = tiers.evaluate_nightly_decision(query, "sha-two", "schedule")
    assert run_decision is True

    github_api_server.response_config = {  # type: ignore[attr-defined]
        "status": 200,
        "body": '{"workflow_runs": []}',
    }
    run_decision, _ = tiers.evaluate_nightly_decision(query, "sha-one", "schedule")
    assert run_decision is True

    github_api_server.response_config = {"status": 500, "body": '{"message": "boom"}'}  # type: ignore[attr-defined]
    run_decision, _ = tiers.evaluate_nightly_decision(query, "sha-one", "schedule")
    assert run_decision is True

    before_count = github_api_server.request_count  # type: ignore[attr-defined]
    run_decision, _ = tiers.evaluate_nightly_decision(query, "sha-one", "pull_request")
    assert run_decision is True
    assert github_api_server.request_count == before_count  # type: ignore[attr-defined]

    github_api_server.response_config = {  # type: ignore[attr-defined]
        "status": 200,
        "body": json.dumps({"workflow_runs": [{"head_sha": "sha-same"}]}),
    }
    github_output = tmp_path / "github-output.txt"
    github_output.touch()
    summary_file = tmp_path / "summary.md"
    summary_file.touch()
    completed = subprocess.run(
        [
            "python3",
            str(_SCRIPT_PATH),
            "nightly-check",
            "--event-name",
            "schedule",
            "--head-sha",
            "sha-same",
            "--branch",
            "main",
            "--workflow-file",
            "ci.yml",
            "--api-url",
            api_url,
            "--repository",
            "owner/repo",
        ],
        env={
            **os.environ,
            "NIGHTLY_GITHUB_TOKEN": "local-test-token",
            "GITHUB_OUTPUT": str(github_output),
            "GITHUB_STEP_SUMMARY": str(summary_file),
        },
        capture_output=True,
        encoding="utf-8",
        check=False,
        timeout=30,
    )
    assert completed.returncode == 0, completed.stderr
    assert completed.stdout.strip() == "should_run=false"
    assert "should_run=false" in github_output.read_text(encoding="utf-8")
    assert "跳过全量" in summary_file.read_text(encoding="utf-8")


def test_ci_plan_cli_writes_mode_and_step_summary(
    ast_repo: Path, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """CI 计划入口按事件类型选择增量/全量，并把测试与原因写入摘要与 GITHUB_OUTPUT。"""
    _init_git_repo(ast_repo)
    (ast_repo / "src/pkgcore/base_unit.py").write_text(
        "def calc(value):\n    return value + 100\n", encoding="utf-8"
    )
    subprocess.run(["git", "add", "-A"], cwd=ast_repo, check=True)
    subprocess.run(["git", "commit", "--quiet", "-m", "change base"], cwd=ast_repo, check=True)

    json_file = tmp_path / "plan.json"
    files_file = tmp_path / "files.txt"
    summary_file = tmp_path / "summary.md"
    github_output = tmp_path / "gh_out.txt"
    github_output.touch()
    monkeypatch.setenv("CI_EVENT_NAME", "pull_request")
    monkeypatch.setenv(tiers.BASE_REF_ENV_VAR, "HEAD^1")
    monkeypatch.delenv("GITHUB_STEP_SUMMARY", raising=False)
    monkeypatch.setenv("GITHUB_OUTPUT", str(github_output))

    monkeypatch.setattr(tiers, "PROJECT_ROOT", ast_repo)
    exit_code = tiers.main(
        [
            "ci-plan",
            "--json-file",
            str(json_file),
            "--files-file",
            str(files_file),
            "--summary-file",
            str(summary_file),
        ]
    )

    assert exit_code == 0
    assert "mode=incremental" in github_output.read_text(encoding="utf-8")
    files_lines = files_file.read_text(encoding="utf-8").splitlines()
    assert "tests/flow/test_top_indirect.py" in files_lines
    assert "tests/unit/test_base_direct.py" in files_lines
    assert "tests/unrelated/test_unrelated_topic.py" not in files_lines
    assert "AST" in summary_file.read_text(encoding="utf-8")

    monkeypatch.setenv("CI_EVENT_NAME", "schedule")
    selection = tiers.build_ci_plan(ast_repo)
    assert selection.mode == tiers.MODE_FULL
    assert "计划内全量" in tiers.selection_to_markdown(selection)
    assert "未知影响" not in tiers.selection_to_markdown(selection)

    monkeypatch.setenv("CI_EVENT_NAME", "workflow_dispatch")
    monkeypatch.setenv("CI_RUN_FULL_SUITE", "true")
    assert tiers.build_ci_plan(ast_repo).mode == tiers.MODE_FULL

    monkeypatch.setenv("CI_RUN_FULL_SUITE", "false")
    monkeypatch.setenv(tiers.BASE_REF_ENV_VAR, "missing-ref")
    fallback = tiers.build_ci_plan(ast_repo)
    assert fallback.mode == tiers.MODE_FULL
    assert "missing-ref" in tiers.selection_to_markdown(fallback)
    assert "未知影响" in tiers.selection_to_markdown(fallback)


def test_dynamic_mapping_preserves_ast_and_unknown_fallback(ast_repo: Path) -> None:
    """专项只补充既有依赖，删除、陌生文件和全局改动不能借此缩小范围。"""
    origin = "src/pkgcore/base_unit.py"
    resource = "src/forms/schema.json"
    extra = "tests/other/test_outside.py"
    mapping = "tests/ci-test-map.json"
    _write_files(
        ast_repo,
        {
            resource: "{}",
            mapping: json.dumps([{"paths": [origin, resource], "tests": [extra]}]),
        },
    )
    plan = tiers.classify_change_paths([origin], repo_root=ast_repo)
    assert plan.mode == "incremental"
    assert {extra, "tests/flow/test_mid_caller.py"} <= set(plan.test_paths)
    assert tiers.classify_change_paths([resource], repo_root=ast_repo).test_paths == (extra,)
    for unknown in ("uv.lock", mapping, "src/forms/new.json"):
        assert tiers.classify_change_paths([resource, unknown], repo_root=ast_repo).mode == "full"
    (ast_repo / resource).unlink()
    assert tiers.classify_change_paths([resource], repo_root=ast_repo).mode == "full"
    (ast_repo / extra).unlink()
    assert tiers.classify_change_paths([origin], repo_root=ast_repo).mode == "full"
    (ast_repo / mapping).write_text("{", encoding="utf-8")
    assert tiers.classify_change_paths([origin], repo_root=ast_repo).mode == "full"


def test_evidence_and_ignore_require_existing_guards(tmp_path: Path) -> None:
    """仅根忽略规则和标准证据文件走守卫，缺失守卫或其他 JSON 回退全量。"""
    evidence = "tasks/evidence/issue-20/evidence.json"
    guard = "tests/guards/shared/test_check_prd_evidence.py"
    _write_files(tmp_path, {evidence: "{}", ".gitignore": "dist/"})
    for path in (evidence, ".gitignore"):
        assert tiers.classify_change_paths([path], repo_root=tmp_path).mode == "full"
    _write_files(tmp_path, {guard: "def test_evidence(): pass"})
    for path in (evidence, ".gitignore"):
        assert tiers.classify_change_paths([path], repo_root=tmp_path).test_paths == (guard,)
    assert (
        tiers.classify_change_paths(["tasks/evidence/x/config.json"], repo_root=tmp_path).mode
        == "full"
    )


def test_prototype_exemption_is_scoped(ast_repo: Path) -> None:
    """只豁免原型目录直属页面和注册表，混合变更保留其他路径的选测结果。"""
    prototypes = ["docs/prototypes/demo.html", "docs/prototypes/prototype-registry.js"]
    assert tiers.classify_change_paths(prototypes, repo_root=ast_repo).mode == tiers.MODE_SKIP
    direct = "tests/unit/test_base_direct.py"
    mixed = tiers.classify_change_paths([*prototypes, direct], repo_root=ast_repo)
    assert mixed.mode == tiers.MODE_INCREMENTAL
    assert mixed.test_paths == (direct,)
    for unknown in ("docs/other.html", "docs/prototypes/assets/new.html", "docs/prototypes/hub.js"):
        fallback = tiers.classify_change_paths([*prototypes, unknown], repo_root=ast_repo)
        assert fallback.mode == tiers.MODE_FULL
        assert fallback.unknown_paths == (unknown,)


def test_prototype_assets_require_guard_and_page(ast_repo: Path) -> None:
    """原型资源必须有专项守卫，未知资源、失去入口和删除仍保守回退。"""
    guard = "tests/guards/shared/test_prototype_assets.py"
    page = "docs/prototypes/demo/index.html"
    assets = [
        "docs/prototypes/assets/prototype-registry.js",
        "docs/prototypes/assets/prototype-chrome.css",
        "docs/prototypes/demo/assets/chart.js",
        "docs/prototypes/demo/style.css",
    ]
    _write_files(ast_repo, dict.fromkeys([page, *assets], "content"))
    assert tiers.classify_change_paths([page, *assets], repo_root=ast_repo).mode == tiers.MODE_FULL
    _write_files(ast_repo, {guard: "def test_assets(): pass"})
    plan = tiers.classify_change_paths([page, *assets], repo_root=ast_repo)
    assert plan.mode == tiers.MODE_INCREMENTAL
    assert plan.test_paths == (guard,)
    for unknown in ("demo/build.mjs", "demo/view.jsx", "assets/unknown.js", "demo/other.html"):
        path = f"docs/prototypes/{unknown}"
        _write_files(ast_repo, {path: "content"})
        mixed = tiers.classify_change_paths([*assets, path], repo_root=ast_repo)
        assert mixed.unknown_paths == (path,)
        assert mixed.mode == tiers.MODE_FULL
    (ast_repo / page).unlink()
    assert tiers.classify_change_paths([assets[-1]], repo_root=ast_repo).mode == tiers.MODE_FULL
    (ast_repo / assets[0]).unlink()
    assert tiers.classify_change_paths([assets[0]], repo_root=ast_repo).mode == tiers.MODE_FULL
