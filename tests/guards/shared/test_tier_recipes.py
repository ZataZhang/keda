"""守卫测试（guard test）：共享测试命令可独立调用，选择器空结果不触发全量或回退。"""

import os
import shutil
import subprocess
from pathlib import Path

import pytest

SHARED_JUSTFILE = Path(__file__).resolve().parents[3] / "justfile.shared"


@pytest.mark.skipif(shutil.which("just") is None, reason="运行共享命令需要 just")
@pytest.mark.parametrize(
    (
        "command",
        "arguments",
        "selection_mode",
        "selection_files",
        "expected_exit",
        "expected_pytest",
    ),
    [
        (
            "test-changed",
            [],
            "incremental",
            "tests/a.py tests/b.py",
            0,
            [
                "pytest tests/a.py tests/b.py -q -m not slow and not real_api and not redis "
                "--no-header -p no:cacheprovider"
            ],
        ),
        ("test-changed", [], "skip", "", 0, []),
        ("test-changed", [], "full", "", 2, []),
        (
            "test-budget",
            ["existing.xml"],
            "incremental",
            "",
            0,
            ["python scripts/shared/testing/check_test_budget.py --junit-xml existing.xml"],
        ),
        (
            "test-debt",
            ["8"],
            "incremental",
            "",
            0,
            ["python scripts/shared/testing/test_debt_report.py --top 8"],
        ),
    ],
)
def test_shared_tier_commands(
    tmp_path: Path,
    command: str,
    arguments: list[str],
    selection_mode: str,
    selection_files: str,
    expected_exit: int,
    expected_pytest: list[str],
) -> None:
    """通过真实 just 和 Bash 验证参数；空选集/未知影响绝不把空参数交给 pytest。"""
    launcher = tmp_path / "uv"
    launcher.write_text(
        """#!/usr/bin/env bash
set -eu
[[ "$1" == run ]]
shift
if [[ "$1" == --no-sync ]]; then shift; fi
if [[ "$1 $2" == 'python scripts/shared/testing/test_tiers.py' ]]; then
    [[ "$3" == 'local-plan' ]]
    files_out=""
    summary_out=""
    while [[ $# -gt 0 ]]; do
        if [[ "$1" == '--files-file' ]]; then files_out="$2"; shift 2; continue; fi
        if [[ "$1" == '--summary-file' ]]; then summary_out="$2"; shift 2; continue; fi
        if [[ "$1" == '--json-file' ]]; then printf '{}\\n' > "$2"; shift 2; continue; fi
        shift
    done
    printf '%s\\n' "$SELECTION_FILES" | tr ' ' '\\n' | sed '/^$/d' > "$files_out"
    printf 'summary for %s\\n' "$SELECTION_MODE" > "$summary_out"
    printf '%s\\n' "$SELECTION_MODE"
elif [[ "$1" == pytest ]]; then
    echo "$*" >> "$CALLS"
else
    echo "$*" >> "$CALLS"
fi
""",
        encoding="utf-8",
    )
    launcher.chmod(0o755)
    calls = tmp_path / "calls"
    calls.touch()
    completed = subprocess.run(
        ["just", "--justfile", str(SHARED_JUSTFILE), command, *arguments],
        env={
            **os.environ,
            "PATH": f"{tmp_path}{os.pathsep}{os.environ['PATH']}",
            "SELECTION_MODE": selection_mode,
            "SELECTION_FILES": selection_files,
            "CALLS": str(calls),
            # 固定本地参数，避免从 `just test all` 继承根 justfile export 的 `-n4` 等额外标志。
            "JUST_LOCAL_TEST_FLAGS": "--no-header -p no:cacheprovider",
        },
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=15,
        check=False,
    )
    assert (
        completed.returncode == expected_exit
    ), f"stdout={completed.stdout}\nstderr={completed.stderr}"
    assert calls.read_text(encoding="utf-8").splitlines() == expected_pytest
    if selection_mode == "full" and command == "test-changed":
        assert "just test all" in completed.stdout + completed.stderr
