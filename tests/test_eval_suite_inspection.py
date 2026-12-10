"""评测集只读 CLI 的真实 YAML 解析与输出契约测试。"""

from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path


def _evaluation_repo(repository_path: Path) -> Path:
    subprocess.run(["git", "init", "-q", str(repository_path)], check=True)
    registry_path = repository_path / "tasks/evaluation-suites"
    registry_path.mkdir(parents=True)
    suite_yaml = (
        "id: cli-fixture\nversion: 1.0.0\ntitle: CLI fixture\n"
        "description: Fixture description\nrepo_path: .\nbase_ref: main\n"
        "cases:\n  - id: sample\n    prompt: Fixture prompt\n"
        "    check_recipe: pytest\n    rationale: Fixture rationale\n"
        '    source: "Issue #579"\n'
    )
    if os.environ.get("EVAL_CLI_SHOW_NEGATIVE_CONTROL") == "1":
        suite_yaml = suite_yaml.replace("Fixture description", "")
    (registry_path / "suite.yaml").write_text(suite_yaml, encoding="utf-8")
    legacy_yaml = (
        "id: legacy-fixture\nversion: 1.0.0\nrepo_path: .\nbase_ref: main\n"
        "cases:\n  - id: old-sample\n    prompt: Legacy prompt\n"
        "    check_recipe: pytest\n"
    )
    if os.environ.get("EVAL_COMPAT_NEGATIVE_CONTROL") == "1":
        legacy_yaml = legacy_yaml.replace("check_recipe: pytest", "check_recipe: unknown")
    (registry_path / "legacy.yaml").write_text(legacy_yaml, encoding="utf-8")
    return repository_path


def test_eval_show_json_reads_suite_yaml_and_not_found_keeps_stdout_empty(tmp_path: Path) -> None:
    repository_path = _evaluation_repo(tmp_path / "repo")
    project_root = Path(__file__).resolve().parents[1]

    shown = subprocess.run(
        [
            "uv",
            "run",
            "kc",
            "eval",
            "show",
            "cli-fixture",
            "--repo",
            str(repository_path),
            "--json",
        ],
        cwd=project_root,
        capture_output=True,
        check=False,
        encoding="utf-8",
        timeout=30,
    )
    assert shown.returncode == 0
    document = json.loads(shown.stdout)
    assert document["description"] == "Fixture description"
    assert document["cases"][0]["rationale"] == "Fixture rationale"
    assert document["cases"][0]["source"] == "Issue #579"
    assert document["cases"][0]["prompt"] == "Fixture prompt"

    missing = subprocess.run(
        ["uv", "run", "kc", "eval", "show", "missing", "--repo", str(repository_path), "--json"],
        cwd=project_root,
        capture_output=True,
        check=False,
        encoding="utf-8",
        timeout=30,
    )
    assert missing.returncode != 0
    assert missing.stdout == ""
    assert "未找到评测集" in missing.stderr


def test_eval_suites_json_accepts_legacy_yaml_with_null_metadata(tmp_path: Path) -> None:
    repository_path = _evaluation_repo(tmp_path / "repo")
    project_root = Path(__file__).resolve().parents[1]
    listed = subprocess.run(
        ["uv", "run", "kc", "eval", "suites", "--repo", str(repository_path), "--json"],
        cwd=project_root,
        capture_output=True,
        check=False,
        encoding="utf-8",
        timeout=30,
    )
    assert listed.returncode == 0
    legacy_suite = next(
        suite
        for suite in json.loads(listed.stdout)["suites"]
        if suite.get("suite_id") == "legacy-fixture"
    )
    assert legacy_suite["valid"] is True
    assert legacy_suite["description"] is None
    assert legacy_suite["cases"][0]["rationale"] is None
    assert legacy_suite["cases"][0]["source"] is None
