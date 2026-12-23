"""为显式启用快速档的项目列出核心测试与本次直接改动的测试。"""

from __future__ import annotations

import sys
from pathlib import Path

from scripts.shared.testing import test_tiers


def select_local_tests() -> list[str]:
    """读取项目核心名单，合并仍存在的新增、暂存及未暂存测试。

    Returns:
        去重并排序后的测试文件路径。

    Raises:
        OSError: 核心名单无法读取。
        ValueError: 名单为空、路径无效或无法取得 Git 差异。
    """
    root = test_tiers.PROJECT_ROOT
    core_file = root / "tests/core_set.txt"
    lines = core_file.read_text(encoding="utf-8").splitlines()
    selected = {
        line.strip() for line in lines if line.strip() and not line.lstrip().startswith("#")
    }
    if not selected:
        raise ValueError("缺少核心名单，请检查 tests/core_set.txt。")
    changed, error = test_tiers.collect_working_change_paths()
    if error:
        raise ValueError(error)
    selected.update(
        path
        for path in changed
        if path.startswith("tests/") and Path(path).match("test_*.py") and (root / path).is_file()
    )
    ordered = sorted(selected)
    for path in ordered:
        if (
            not path.startswith("tests/")
            or ".." in Path(path).parts
            or "\n" in path
            or "\r" in path
            or not (root / path).is_file()
        ):
            raise ValueError(f"无效的测试文件：{path}")
    return ordered


if __name__ == "__main__":
    if sys.argv[1:] != ["--list"]:
        sys.exit("Usage: python -m scripts.shared.testing.local_core --list")
    try:
        print(*select_local_tests(), sep="\n")
    except (OSError, ValueError) as selection_error:
        print(selection_error, file=sys.stderr)
        sys.exit(2)
