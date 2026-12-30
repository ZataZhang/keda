"""守卫测试（guard test）：显式启用的本地快速档只合并实际改动的测试和核心名单。"""

from pathlib import Path

import pytest


def test_local_selection(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """覆盖源码改动、增删测试、去重与无效清单，禁止退回全目录。"""
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[3]))
    from scripts.shared.testing import local_core

    tiers = local_core.test_tiers
    monkeypatch.setattr(tiers, "PROJECT_ROOT", tmp_path)
    core_file = tmp_path / "tests/core_set.txt"
    expected = ["tests/guards/test_rule.py", "tests/test_base.py", "tests/test_new.py"]
    for relative in [*expected, "tests/test_related.py", "tests/helper.py"]:
        destination = tmp_path / relative
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_text("import process_runner\n", encoding="utf-8")
    with pytest.raises(OSError):
        local_core.select_local_tests()
    for invalid in ("# 空名单", "tests/test_missing.py", "tests/../tests/test_base.py"):
        core_file.write_text(invalid, encoding="utf-8")
        monkeypatch.setattr(tiers, "collect_working_change_paths", lambda: ([], None))
        with pytest.raises(ValueError):
            local_core.select_local_tests()
    core_file.write_text("# 核心\ntests/test_base.py\n", encoding="utf-8")
    changed = [*expected, "tests/test_gone.py", "src/process_runner.py", "tests/helper.py"]
    monkeypatch.setattr(tiers, "collect_working_change_paths", lambda: (changed, None))
    assert local_core.select_local_tests() == expected
    monkeypatch.setattr(tiers, "collect_working_change_paths", lambda: (["src/run.py"], None))
    assert local_core.select_local_tests() == ["tests/test_base.py"]
    monkeypatch.setattr(tiers, "collect_working_change_paths", lambda: ([], "diff failed"))
    with pytest.raises(ValueError, match="diff failed"):
        local_core.select_local_tests()
