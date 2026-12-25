"""本地快速档覆盖核心名单和改动的测试，保留失败信号。"""

from pathlib import Path
import subprocess
import sys

import pytest

from scripts import keda_core_tests


def test_plan_preserves_changed_files_and_exit_status(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """直接执行使用共享选集和统一标记，保留 pytest 退出码。"""
    expected = ["tests/test_base.py", "tests/test_new.py"]
    monkeypatch.setattr(keda_core_tests.test_tiers, "PROJECT_ROOT", tmp_path)
    monkeypatch.setattr(keda_core_tests.local_core, "select_local_tests", lambda: expected)

    def run_pytest(command: list[str], **options: object) -> subprocess.CompletedProcess:
        assert options["cwd"] == tmp_path
        assert command == [
            sys.executable,
            "-m",
            "pytest",
            "--no-testmon",
            "-q",
            "--no-header",
            "-m",
            "not slow and not real_api and not redis",
            *expected,
        ]
        return subprocess.CompletedProcess(command, 1)

    monkeypatch.setattr(keda_core_tests.subprocess, "run", run_pytest)
    assert keda_core_tests.main() == 1
    assert "快速档选中 2 个文件" in capsys.readouterr().out


def test_missing_core_list_does_not_collect_everything(monkeypatch: pytest.MonkeyPatch) -> None:
    """名单缺失时拒绝用空路径意外触发全量。"""

    def missing_core() -> list[str]:
        raise FileNotFoundError("core_set.txt")

    monkeypatch.setattr(keda_core_tests.local_core, "select_local_tests", missing_core)
    assert keda_core_tests.main() == 2
