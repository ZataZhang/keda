"""守卫测试（guard test）：本地 CI 预检脚本（``scripts/shared/testing/ci_local.py``）。

守护本地 CI 预检与 ``.github/workflows/ci.yml`` 的核心契约：
- 仅在前端目录或 workspace 锁文件变更（或显式 ``--all-frontends``）时触发对应前端检查；
- 自动跳过包含 ``--browser`` / ``playwright`` 的重型浏览器测试脚本，保留纯单测与构建；
- 校验 Alembic 单 head（多 head 必须失败、缺少 ``alembic.ini`` 优雅跳过）；
- ``justfile.shared`` 暴露 ``ci-local`` 入口并启用 ``process_guard.sh``。
"""

from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
from pathlib import Path
from types import ModuleType

import pytest

_PROJECT_ROOT = Path(__file__).resolve().parents[3]
_CI_LOCAL_SCRIPT = _PROJECT_ROOT / "scripts" / "shared" / "testing" / "ci_local.py"


def _load_ci_local_module() -> ModuleType:
    """动态加载 ``scripts/shared/testing/ci_local.py`` 模块。"""
    spec = importlib.util.spec_from_file_location("ci_local_under_test", _CI_LOCAL_SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def _write_package_json(directory: Path, scripts: dict[str, str]) -> Path:
    """在指定目录写入最小化的 ``package.json``。"""
    directory.mkdir(parents=True, exist_ok=True)
    package_json = directory / "package.json"
    package_json.write_text(
        json.dumps({"name": directory.name, "scripts": scripts}),
        encoding="utf-8",
    )
    return package_json


def test_select_affected_frontends_matches_only_changed_app(tmp_path: Path) -> None:
    """仅改动一个前端目录时，只选中该前端而不拖慢另一个前端。"""
    ci_local = _load_ci_local_module()
    _write_package_json(tmp_path / "frontend-admin", {"build": "vite build"})
    _write_package_json(tmp_path / "frontend-public", {"build": "next build"})

    assert ci_local.select_affected_frontends(tmp_path, {"src/backend/api/app.py"}) == []
    assert ci_local.select_affected_frontends(tmp_path, {"frontend-public/src/app/page.tsx"}) == [
        "frontend-public"
    ]
    assert ci_local.select_affected_frontends(tmp_path, {"pnpm-lock.yaml"}) == [
        "frontend-admin",
        "frontend-public",
    ]
    assert ci_local.select_affected_frontends(tmp_path, set(), all_frontends=True) == [
        "frontend-admin",
        "frontend-public",
    ]


def test_select_frontend_scripts_skips_browser_tests(tmp_path: Path) -> None:
    """前端脚本选择应保留纯单测，跳过需要浏览器的 vitest/playwright 命令。"""
    ci_local = _load_ci_local_module()
    admin_pkg = _write_package_json(
        tmp_path / "frontend-admin",
        {
            "typecheck": "tsc -b",
            "test": "vitest run --browser.headless",
            "build": "tsc -b && vite build",
        },
    )
    public_pkg = _write_package_json(
        tmp_path / "frontend-public",
        {
            "typecheck": "tsc --noEmit",
            "test": "vitest run",
            "build": "next build",
        },
    )

    assert ci_local.select_frontend_scripts(admin_pkg) == ["typecheck", "build"]
    assert ci_local.select_frontend_scripts(public_pkg) == ["typecheck", "test", "build"]


def test_check_alembic_single_head_rejects_multiple_heads(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """存在多个 Alembic head 时必须失败；无 ``alembic.ini`` 时跳过。"""
    ci_local = _load_ci_local_module()
    assert ci_local.check_alembic_single_head(tmp_path) is None

    (tmp_path / "alembic.ini").write_text("[alembic]\n", encoding="utf-8")

    def fake_multi_heads(*args: object, **kwargs: object) -> subprocess.CompletedProcess[str]:
        return subprocess.CompletedProcess(
            args=["uv", "run", "alembic", "heads"],
            returncode=0,
            stdout="rev_a (head)\nrev_b (head)\n",
            stderr="",
        )

    monkeypatch.setattr(ci_local.subprocess, "run", fake_multi_heads)
    multi_outcome = ci_local.check_alembic_single_head(tmp_path)
    assert multi_outcome is not None
    assert not multi_outcome.passed
    assert "2" in multi_outcome.detail

    def fake_single_head(*args: object, **kwargs: object) -> subprocess.CompletedProcess[str]:
        return subprocess.CompletedProcess(
            args=["uv", "run", "alembic", "heads"],
            returncode=0,
            stdout="rev_a (head)\n",
            stderr="",
        )

    monkeypatch.setattr(ci_local.subprocess, "run", fake_single_head)
    single_outcome = ci_local.check_alembic_single_head(tmp_path)
    assert single_outcome is not None
    assert single_outcome.passed


def test_shared_justfile_exposes_ci_local_with_process_guard() -> None:
    """``justfile.shared`` 必须暴露 ``ci-local`` 入口并加载进程数保护。"""
    shared_justfile = (_PROJECT_ROOT / "justfile.shared").read_text(encoding="utf-8")
    assert "ci-local *args:" in shared_justfile
    assert "scripts/shared/testing/ci_local.py" in shared_justfile
    assert "process_guard.sh" in shared_justfile
