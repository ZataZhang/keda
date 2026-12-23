"""快速档必须执行稳定基线并保留失败信号。"""

import subprocess
import sys

import pytest

from scripts import keda_core_tests


def test_plan_preserves_changed_files_and_exit_status(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """合并核心名单与 AST 增量选集，并保留 pytest 失败退出码。"""
    tiers = keda_core_tests.test_tiers
    monkeypatch.setattr(keda_core_tests, "load_core_set", lambda: ["tests/test_base.py"])
    monkeypatch.setattr(
        tiers,
        "build_local_plan",
        lambda: tiers.ChangeSelection(
            tiers.MODE_FULL,
            ("tests/test_base.py", "tests/test_new.py", "tests/test_related.py"),
            ("全局配置变更",),
            {},
            ("pyproject.toml",),
        ),
    )

    def run_pytest(command: list[str], **options: object) -> subprocess.CompletedProcess:
        assert options["cwd"] == tiers.PROJECT_ROOT
        assert command == [
            sys.executable,
            "-m",
            "pytest",
            "--no-testmon",
            "-q",
            "--no-header",
            "tests/test_base.py",
            "tests/test_new.py",
            "tests/test_related.py",
        ]
        return subprocess.CompletedProcess(command, 1)

    monkeypatch.setattr(keda_core_tests.subprocess, "run", run_pytest)
    assert keda_core_tests.main() == 1
    output = capsys.readouterr().out
    assert "快速档无法覆盖" in output


def test_missing_core_list_does_not_collect_everything(monkeypatch: pytest.MonkeyPatch) -> None:
    """名单缺失时拒绝用空路径意外触发全量。"""
    monkeypatch.setattr(keda_core_tests, "load_core_set", lambda: [])
    assert keda_core_tests.main() == 2
