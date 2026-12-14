"""守卫测试（guard test）：共享测试命令可独立调用，选择器空结果不触发全量。"""

import os
import shutil
import subprocess
from pathlib import Path

import pytest

SHARED_JUSTFILE = Path(__file__).resolve().parents[3] / "justfile.shared"


@pytest.mark.skipif(shutil.which("just") is None, reason="运行共享命令需要 just")
@pytest.mark.parametrize(
    ("command", "arguments", "expected"),
    [
        ("test-changed", [], []),
        ("test-changed", [], ["pytest tests/a.py tests/b.py -q --no-header -p no:cacheprovider"]),
        ("test-tier-report", ["7"], ["python scripts/shared/testing/test_tiers.py report --top 7"]),
        ("test-debt", ["8"], ["python scripts/shared/testing/test_debt_report.py --top 8"]),
        (
            "test-budget",
            ["existing.xml"],
            [
                "python scripts/shared/testing/check_test_budget.py --junit-xml existing.xml",
            ],
        ),
        (
            "test-core-refresh",
            ["--dry-run"],
            [
                "pytest tests/ -q --no-header -p no:cacheprovider --durations=0",
                "python scripts/shared/testing/test_tiers.py refresh "
                "--durations-output REPORT --dry-run",
            ],
        ),
    ],
)
def test_shared_tier_commands(
    tmp_path: Path, command: str, arguments: list[str], expected: list[str]
) -> None:
    """通过真实 just 和 Bash 验证参数，替代 uv 以避免递归启动 pytest。"""
    launcher = tmp_path / "uv"
    launcher.write_text(
        """#!/usr/bin/env bash
set -eu
[[ "$1" == run ]]
shift
if [[ "$*" == 'python scripts/shared/testing/test_tiers.py changed --fallback-core' ]]; then
    echo "$SELECTION"
elif [[ "$*" == 'python scripts/shared/testing/test_tiers.py refresh '* ]]; then
    [[ -f "$5" ]]
    echo "${1} ${2} ${3} ${4} REPORT ${6}" >> "$CALLS"
else
    if [[ "$1" == pytest && "$2" == tests/a.py ]]; then [[ "$3" == tests/b.py ]]; fi
    echo "$*" >> "$CALLS"
fi
""",
        encoding="utf-8",
    )
    launcher.chmod(0o755)
    calls = tmp_path / "calls"
    calls.touch()
    subprocess.run(
        ["just", "--justfile", str(SHARED_JUSTFILE), command, *arguments],
        env={
            **os.environ,
            "PATH": f"{tmp_path}{os.pathsep}{os.environ['PATH']}",
            "SELECTION": "tests/a.py tests/b.py" if expected else "",
            "CALLS": str(calls),
        },
        check=True,
        timeout=15,
    )
    assert calls.read_text(encoding="utf-8").splitlines() == expected
