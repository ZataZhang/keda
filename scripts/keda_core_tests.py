"""按核心基线与 AST 增量计划运行 Keda 快速测试，不写交付标记。"""

from pathlib import Path
import subprocess
import sys

from scripts.shared.testing import test_tiers

CORE_SET_PATH: Path = test_tiers.PROJECT_ROOT / "tests" / "core_set.txt"


def load_core_set() -> list[str]:
    """读取 Keda 快速回归核心名单（``tests/core_set.txt``）。

    Returns:
        去重保序的测试文件相对路径列表；文件不存在或为空时返回空列表。
    """
    if not CORE_SET_PATH.is_file():
        return []
    return [
        line.strip()
        for line in CORE_SET_PATH.read_text(encoding="utf-8").splitlines()
        if line.strip() and not line.strip().startswith("#")
    ]


def main() -> int:
    """执行核心名单与 AST 增量关联测试，保留 pytest 退出码。"""
    core = load_core_set()
    if not core:
        print("缺少核心名单，请检查 tests/core_set.txt。", file=sys.stderr)
        return 2
    selection = test_tiers.build_local_plan()
    selected = sorted(set(core).union(selection.test_paths))
    if selection.mode == test_tiers.MODE_FULL:
        print("变更范围无法收窄，快速档无法覆盖全部影响，请核对专项测试和 CI。")
    print(f"快速档选中 {len(selected)} 个文件，交付前仍需 just test。", flush=True)
    return subprocess.run(
        [sys.executable, "-m", "pytest", "--no-testmon", "-q", "--no-header", *selected],
        cwd=test_tiers.PROJECT_ROOT,
        check=False,
    ).returncode


if __name__ == "__main__":
    sys.exit(main())
