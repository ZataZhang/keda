"""直接运行 Keda 快速档，不写入交付标记。"""

import subprocess
import sys

from scripts.shared.testing import local_core, test_tiers


def main() -> int:
    """直接运行本地快速档，保留 pytest 退出码。

    Returns:
        选测失败返回 2，执行时返回 pytest 退出码。
    """
    try:
        selected = local_core.select_local_tests()
    except (OSError, ValueError) as selection_error:
        print(selection_error, file=sys.stderr)
        return 2
    print(f"快速档选中 {len(selected)} 个文件，交付前仍需 just test。", flush=True)
    return subprocess.run(
        [
            sys.executable,
            "-m",
            "pytest",
            "--no-testmon",
            "-q",
            "--no-header",
            "-m",
            "not slow and not real_api and not redis",
            *selected,
        ],
        cwd=test_tiers.PROJECT_ROOT,
        check=False,
    ).returncode


if __name__ == "__main__":
    sys.exit(main())
