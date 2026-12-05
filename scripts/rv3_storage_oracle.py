#!/usr/bin/env python3
"""先让旧版记忆入口负控失败，再验证当前 SQLite/API 回归。"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
from pathlib import Path

from rv_tree_fingerprint import implementation_fingerprint


ROOT = Path(__file__).resolve().parents[4]
EVIDENCE = Path(__file__).resolve().parents[1]
BASELINE_COMMIT = "ace6fb91"


def run_baseline_negative_control(uv_executable: str) -> dict[str, object]:
    """证明旧版入口对 loop memory 管理请求返回用法错误。"""
    with tempfile.TemporaryDirectory(prefix="rv3-baseline-", dir=EVIDENCE) as temp_text:
        baseline_root = Path(temp_text) / "baseline"
        baseline_root.mkdir()
        archive_process = subprocess.run(
            ["git", "archive", BASELINE_COMMIT],
            cwd=ROOT,
            check=True,
            capture_output=True,
        )
        extract_process = subprocess.run(
            ["tar", "-xf", "-", "-C", str(baseline_root)],
            input=archive_process.stdout,
            check=True,
            capture_output=True,
        )
        del extract_process
        baseline_python = (
            "import sys; "
            f"sys.path.insert(0, {str(baseline_root / 'src')!r}); "
            "from backend.api.cli import main; "
            "raise SystemExit(main(['memory', 'show', '--repo-id', 'rv3-fixture', "
            "'--loop', 'rv3-fixture-loop', '--json']))"
        )
        baseline_environment = os.environ.copy()
        baseline_environment.pop("KEDACODE_CONFIG", None)
        baseline_environment["HOME"] = str(baseline_root)
        baseline_process = subprocess.run(
            [uv_executable, "run", "--project", str(ROOT), "python", "-c", baseline_python],
            cwd=baseline_root,
            env=baseline_environment,
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=90,
            check=False,
        )
    baseline_output = (baseline_process.stdout + baseline_process.stderr).strip()
    if baseline_process.returncode == 0 or "No such command 'memory'." not in baseline_output:
        raise AssertionError(
            "RV-3 baseline negative control did not fail at the expected missing CLI command: "
            f"exit={baseline_process.returncode}, output={baseline_output}"
        )
    baseline_report = {
        "baseline_commit": BASELINE_COMMIT,
        "command": "kc memory show --repo-id rv3-fixture --loop rv3-fixture-loop --json",
        "exit_code": baseline_process.returncode,
        "expected_fail": "No such command 'memory'.",
        "output": baseline_output,
    }
    (EVIDENCE / "rv-3-baseline.txt").write_text(
        json.dumps(baseline_report, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    return baseline_report


def run_current_store_api_regression(uv_executable: str) -> subprocess.CompletedProcess[str]:
    """在当前 split tree 上运行 SQLite CAS/tombstone 与 API 回归。"""
    regression_process = subprocess.run(
        [
            uv_executable,
            "run",
            "--project",
            str(ROOT),
            "pytest",
            "tests/test_console_memory_store.py",
            "tests/test_console_loops_api.py",
            "-q",
            "--no-testmon",
        ],
        cwd=ROOT,
        env=os.environ.copy(),
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=180,
        check=False,
    )
    regression_report = {
        "command": (
            "UV_CACHE_DIR=/private/tmp/kc-issue-510-uv-cache uv run pytest "
            "tests/test_console_memory_store.py tests/test_console_loops_api.py -q --no-testmon"
        ),
        "exit_code": regression_process.returncode,
        "implementation_fingerprint_sha256": implementation_fingerprint(ROOT),
        "stdout": regression_process.stdout.strip(),
        "stderr": regression_process.stderr.strip(),
    }
    (EVIDENCE / "rv-3-storage-regression.txt").write_text(
        json.dumps(regression_report, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    if regression_process.returncode != 0:
        raise RuntimeError(
            "Current split-tree SQLite/API regression failed: "
            f"{regression_process.stdout}\n{regression_process.stderr}"
        )
    return regression_process


def main() -> int:
    """运行红色基线与绿色最终树，并分别保存 RV-3 输出。"""
    uv_executable = shutil.which("uv")
    if uv_executable is None:
        raise RuntimeError("uv is required to run the RV-3 storage oracle.")
    baseline_report = run_baseline_negative_control(uv_executable)
    regression_process = run_current_store_api_regression(uv_executable)
    print(
        json.dumps(
            {
                "negative_control": baseline_report,
                "current_tree": {
                    "exit_code": regression_process.returncode,
                    "summary": regression_process.stdout.strip(),
                    "evidence": "rv-3-storage-regression.txt",
                },
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
