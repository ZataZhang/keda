"""按模板的变更计划运行 Keda 快速测试，不写交付标记。"""

import subprocess
import sys

from scripts.shared.testing import test_tiers


def main() -> int:
    """执行核心名单、变更测试及预算内映射，保留 pytest 退出码。"""
    core = test_tiers.load_core_set()
    if not core:
        print("缺少核心名单，请检查 tests/core_set.txt。", file=sys.stderr)
        return 2
    changed, mapped, deferred, broad = test_tiers.working_tree_test_plan()
    selected = sorted(set(core).union(changed, mapped))
    if broad:
        print("变更范围较广，快速档无法覆盖全部影响，请核对专项测试和 CI。")
    if deferred:
        print("以下文件超出映射预算，可用 just test-changed 补跑：", *deferred, sep="\n")
    print(f"快速档选中 {len(selected)} 个文件，交付前仍需 just test。", flush=True)
    return subprocess.run(
        [sys.executable, "-m", "pytest", "--no-testmon", "-q", "--no-header", *selected],
        cwd=test_tiers.PROJECT_ROOT,
        check=False,
    ).returncode


if __name__ == "__main__":
    sys.exit(main())
