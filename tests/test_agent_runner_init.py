"""Tests for repository-local IAR initialization."""

from __future__ import annotations

import hashlib
import subprocess
import tomllib
from pathlib import Path
from types import SimpleNamespace

import pytest
from pydantic import BaseModel

from backend.api.cli import main
from backend.core.shared.models import product_identity
from backend.engines.agent_runner import remote_template_skills
from backend.engines.agent_runner.remote_template_skills import (
    PackagedSkillInstallResult,
    RemoteTemplateSkillFetchError,
    RemoteTemplateSkillInstallOptions,
    RemoteTemplateSkillInstallResult,
    install_packaged_operator_skill,
)
from backend.engines.agent_runner.repository_local import (
    _GENERATED_CONTENT_EXAMPLE_TOML,
    GITIGNORE_BLOCK_FOOTER,
    GITIGNORE_BLOCK_HEADER,
    GitignoreSyncOptions,
    RepositoryInitOptions,
    _detect_default_remote,
    build_repository_local_config_text,
    detect_verification_commands,
    ensure_gitignore_entries,
    initialize_repository_local_config,
)
from backend.infrastructure.config.settings import AgentRunnerLocalSettings
from backend.infrastructure.config.gitea_settings import GiteaInstanceSettings

REPOSITORY_ROOT = Path(__file__).resolve().parents[1]

# 有意不写入脚手架的 section：写入会把代码默认值钉死在各仓库，之后默认值升级传不过去。
SCAFFOLD_OMITTED_SECTIONS = frozenset({"generated_content", "workflow"})


@pytest.fixture(autouse=True)
def _stub_remote_template_skill_install(monkeypatch: pytest.MonkeyPatch) -> None:
    """避免既有 IAR 初始化测试访问 GitHub；远程同步另有专项测试覆盖。"""
    monkeypatch.setattr(
        "backend.api.cli_skill.install_remote_template_skills",
        lambda options: RemoteTemplateSkillInstallResult(
            target_skills_roots=(Path("/test/user-skills"),),
            installed_skill_names=("prd", "code-reviewer"),
            dry_run=options.dry_run,
        ),
    )
    monkeypatch.setattr(
        "backend.api.cli_skill.install_packaged_operator_skill",
        lambda **options: PackagedSkillInstallResult(
            target_path=options["target_skills_root"] / product_identity.OPERATOR_SKILL_NAME,
            action="install",
            dry_run=options["dry_run"],
        ),
    )


def _run_git(repo_path: Path, *git_args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", *git_args],
        cwd=repo_path,
        check=True,
        capture_output=True,
        text=True,
        encoding="utf-8",
    )


def _init_git_repository(tmp_path: Path, name: str) -> Path:
    repo_path = tmp_path / name
    repo_path.mkdir()
    _run_git(repo_path, "init")
    _run_git(repo_path, "checkout", "-b", "main")
    _run_git(repo_path, "remote", "add", "origin", "git@github.com:example/target.git")
    return repo_path


def _assert_toml_includes_non_null_model_fields(
    toml_section: dict[str, object],
    settings_model: BaseModel,
) -> None:
    """递归确认 TOML 包含配置模型中每个可序列化字段。"""
    for field_name in type(settings_model).model_fields:
        field_value = getattr(settings_model, field_name)
        if field_value is None:
            continue

        assert field_name in toml_section
        rendered_value = toml_section[field_name]
        if isinstance(field_value, BaseModel):
            assert isinstance(rendered_value, dict)
            _assert_toml_includes_non_null_model_fields(rendered_value, field_value)
        elif isinstance(field_value, dict):
            assert isinstance(rendered_value, dict)
            for mapping_key, mapping_value in field_value.items():
                if isinstance(mapping_value, BaseModel):
                    nested_rendered_value = rendered_value[mapping_key]
                    assert isinstance(nested_rendered_value, dict)
                    _assert_toml_includes_non_null_model_fields(
                        nested_rendered_value, mapping_value
                    )


def test_iar_init_dry_run_real_entry(tmp_path: Path) -> None:
    """`kc init --dry-run` must print the TOML without writing the repo config."""
    repo_path = _init_git_repository(tmp_path, "target")
    completed = subprocess.run(
        [
            "uv",
            "run",
            "--project",
            str(REPOSITORY_ROOT),
            "kc",
            "init",
            "--dry-run",
        ],
        cwd=repo_path,
        check=False,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=60,
    )
    assert completed.returncode == 0, completed.stderr
    assert "[agent_runner.repository]" in completed.stdout
    assert 'id = "target"' in completed.stdout
    assert "请检查" in completed.stderr
    assert "Please review verification_commands" in completed.stderr
    assert "git diff --check" in completed.stderr
    assert not (repo_path / product_identity.REPOSITORY_CONFIG_FILENAME).exists()


def test_iar_init_selects_gitea_for_registered_publishing_host(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """kc init writes a Gitea declaration before its initial label sync."""
    repo_path = _init_git_repository(tmp_path, "registered-gitea")
    _run_git(
        repo_path,
        "remote",
        "set-url",
        "origin",
        "https://git.example.test/team/target.git",
    )
    monkeypatch.setattr(
        "backend.engines.agent_runner.repository_local.AgentRunnerSettings",
        lambda: SimpleNamespace(
            gitea_instances=[
                GiteaInstanceSettings(
                    base_url="https://git.example.test",
                    token_env="RV_GITEA_TOKEN",
                )
            ]
        ),
    )

    _, config_text, _ = build_repository_local_config_text(
        RepositoryInitOptions(cwd=repo_path, dry_run=True)
    )

    repository_settings = tomllib.loads(config_text)["agent_runner"]["repository"]
    assert repository_settings["platform"] == "gitea"


def test_iar_init_result_includes_verification_commands(tmp_path: Path) -> None:
    """RepositoryInitResult should carry the detected verification commands."""
    repo_path = _init_git_repository(tmp_path, "target")
    (repo_path / "pyproject.toml").write_text(
        "\n".join(
            [
                "[project]",
                'name = "target"',
                'version = "0.1.0"',
                "dependencies = []",
                "",
                "[project.optional-dependencies]",
                'dev = ["mkdocs>=1.6.1"]',
            ]
        ),
        encoding="utf-8",
    )
    (repo_path / "mkdocs.yml").write_text("site_name: target\n", encoding="utf-8")

    init_result = initialize_repository_local_config(
        RepositoryInitOptions(cwd=repo_path, dry_run=True)
    )

    assert init_result.verification_commands == [
        "git diff --check",
        "uv run --extra dev mkdocs build",
    ]


def test_iar_init_prints_review_hint_after_write(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """`kc init` should print the bilingual review hint after writing the repo config."""
    repo_path = _init_git_repository(tmp_path, "target")
    monkeypatch.chdir(repo_path)
    monkeypatch.setenv("KEDACODE_CONFIG", str(_create_isolated_config(tmp_path)))

    assert main(["init"]) == 0

    captured = capsys.readouterr()
    assert "请检查" in captured.err
    assert "Please review verification_commands" in captured.err
    assert "git diff --check" in captured.err
    assert "not enabled" in captured.out
    assert "--template blocker-monitor" in captured.out
    assert not (repo_path / "tasks" / "loops").exists()


def test_iar_init_requests_remote_user_skill_install(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """正常 init 必须委托远程模板同步用户级的两个受限 Skill。"""
    repo_path = _init_git_repository(tmp_path, "target")
    requested_options: list[RemoteTemplateSkillInstallOptions] = []
    monkeypatch.chdir(repo_path)
    monkeypatch.setenv("KEDACODE_CONFIG", str(_create_isolated_config(tmp_path)))

    def capture_install_options(
        options: RemoteTemplateSkillInstallOptions,
    ) -> RemoteTemplateSkillInstallResult:
        requested_options.append(options)
        return RemoteTemplateSkillInstallResult(
            target_skills_roots=(tmp_path / "user-skills",),
            installed_skill_names=("prd", "code-reviewer"),
            dry_run=options.dry_run,
        )

    monkeypatch.setattr(
        "backend.api.cli_skill.install_remote_template_skills", capture_install_options
    )

    assert main(["init"]) == 0
    assert len(requested_options) == 1
    assert requested_options[0].process_runner is not None
    assert not requested_options[0].dry_run


def _create_isolated_config(tmp_path: Path) -> Path:
    """Create a minimal config.toml for tests that touch the global registry."""
    config_path = tmp_path / "config.toml"
    config_path.write_text("[agent_runner]\n", encoding="utf-8")
    return config_path


def test_iar_init_writes_idempotent_and_force_overwrites(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """iar init should write once, stay idempotent when unchanged, and honor --force."""
    repo_path = _init_git_repository(tmp_path, "target")
    monkeypatch.chdir(repo_path)
    monkeypatch.setenv("KEDACODE_CONFIG", str(_create_isolated_config(tmp_path)))

    first_exit_code = main(["init"])
    config_path = repo_path / product_identity.REPOSITORY_CONFIG_FILENAME
    first_config_text = config_path.read_text(encoding="utf-8")

    # The product's own worktree commands must be present and the legacy
    # `just worktree` formula must be gone, so the historical
    # `PosixPath not found` regression cannot return.
    primary = product_identity.PRIMARY_COMMAND_NAME
    assert f"{primary} worktree create --branch issue-{{issue_number}}" in first_config_text
    assert f"{primary} worktree path --branch issue-{{issue_number}}" in first_config_text
    assert "just worktree" not in first_config_text

    second_exit_code = main(["init"])
    protected_config_text = config_path.read_text(encoding="utf-8")

    force_exit_code = main(
        [
            "init",
            "--force",
            "--id",
            "replacement",
            "--display-name",
            "Replacement",
            "--remote",
            "upstream",
            "--base-branch",
            "develop",
        ]
    )
    overwritten_config_text = config_path.read_text(encoding="utf-8")

    assert first_exit_code == 0
    assert "[agent_runner.repository]" in first_config_text
    assert "[agent_runner.git]" in first_config_text
    assert "[agent_runner.runner]" in first_config_text
    assert second_exit_code == 0
    assert protected_config_text == first_config_text
    assert force_exit_code == 0
    assert 'id = "replacement"' in overwritten_config_text
    assert 'display_name = "Replacement"' in overwritten_config_text
    assert 'remote = "upstream"' in overwritten_config_text
    assert 'base_branch = "develop"' in overwritten_config_text


def test_iar_init_protects_diverged_config(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """iar init should fail without --force when the existing config diverged."""
    repo_path = _init_git_repository(tmp_path, "target")
    monkeypatch.chdir(repo_path)
    monkeypatch.setenv("KEDACODE_CONFIG", str(_create_isolated_config(tmp_path)))

    assert main(["init"]) == 0
    config_path = repo_path / product_identity.REPOSITORY_CONFIG_FILENAME
    config_path.write_text(config_path.read_text(encoding="utf-8") + "\n# extra", encoding="utf-8")

    assert main(["init"]) == 1
    assert "# extra" in config_path.read_text(encoding="utf-8")


def test_detect_verification_commands_without_pyproject(tmp_path: Path) -> None:
    """Non-Python repositories should only get the safe git baseline."""
    repo_path = _init_git_repository(tmp_path, "target")
    assert detect_verification_commands(repo_path) == ["git diff --check"]


def test_detect_verification_commands_mkdocs_in_dev_extra(tmp_path: Path) -> None:
    """mkdocs declared as an optional extra needs `uv run --extra <name>`."""
    repo_path = _init_git_repository(tmp_path, "target")
    (repo_path / "pyproject.toml").write_text(
        "\n".join(
            [
                "[project]",
                'name = "target"',
                'version = "0.1.0"',
                "dependencies = []",
                "",
                "[project.optional-dependencies]",
                'dev = ["mkdocs>=1.6.1", "pytest>=8.3.0"]',
            ]
        ),
        encoding="utf-8",
    )
    (repo_path / "mkdocs.yml").write_text("site_name: target\n", encoding="utf-8")
    (repo_path / "tests").mkdir()

    assert detect_verification_commands(repo_path) == [
        "git diff --check",
        "uv run --extra dev mkdocs build",
        "uv run --extra dev pytest -q",
    ]


def test_detect_verification_commands_main_dep_and_named_group(
    tmp_path: Path,
) -> None:
    """Main dependencies need no flag; non-default groups need `--group`."""
    repo_path = _init_git_repository(tmp_path, "target")
    (repo_path / "pyproject.toml").write_text(
        "\n".join(
            [
                "[project]",
                'name = "target"',
                'version = "0.1.0"',
                'dependencies = ["mkdocs>=1.6.1"]',
                "",
                "[dependency-groups]",
                'qa = ["pytest>=8.3.0"]',
            ]
        ),
        encoding="utf-8",
    )
    (repo_path / "mkdocs.yml").write_text("site_name: target\n", encoding="utf-8")
    (repo_path / "tests").mkdir()

    assert detect_verification_commands(repo_path) == [
        "git diff --check",
        "uv run mkdocs build",
        "uv run --group qa pytest -q",
    ]


def test_detect_verification_commands_prefers_just_test_recipe(
    tmp_path: Path,
) -> None:
    """A justfile ``test`` recipe is preferred over a bare ``pytest -q``.

    ``just test`` runs the same lint/format/test gate that pre-commit enforces
    at ``git commit``, keeping the runner's verification aligned with the commit
    gate so a commit cannot fail pre-commit after verification already passed.
    """
    repo_path = _init_git_repository(tmp_path, "target")
    (repo_path / "pyproject.toml").write_text(
        "\n".join(
            [
                "[project]",
                'name = "target"',
                'version = "0.1.0"',
                'dependencies = ["mkdocs>=1.6.1"]',
                "",
                "[dependency-groups]",
                'qa = ["pytest>=8.3.0"]',
            ]
        ),
        encoding="utf-8",
    )
    (repo_path / "mkdocs.yml").write_text("site_name: target\n", encoding="utf-8")
    (repo_path / "tests").mkdir()
    # ``test_setup :=`` and the ``test_`` prefix must not be mistaken for a
    # ``test`` recipe header.
    (repo_path / "justfile").write_text(
        "\n".join(
            [
                'test_setup := "x"',
                "",
                "test:",
                "    uv run pytest -q",
                "",
                "lint:",
                "    uv run ruff check .",
            ]
        ),
        encoding="utf-8",
    )

    assert detect_verification_commands(repo_path) == [
        "git diff --check",
        "uv run mkdocs build",
        "just test",
    ]


def test_detect_verification_commands_justfile_without_test_recipe_uses_pytest(
    tmp_path: Path,
) -> None:
    """A justfile lacking a ``test`` recipe falls back to ``pytest -q``."""
    repo_path = _init_git_repository(tmp_path, "target")
    (repo_path / "pyproject.toml").write_text(
        "\n".join(
            [
                "[project]",
                'name = "target"',
                'version = "0.1.0"',
                'dependencies = ["pytest>=8.3.0"]',
            ]
        ),
        encoding="utf-8",
    )
    (repo_path / "tests").mkdir()
    (repo_path / "justfile").write_text("lint:\n    uv run ruff check .\n", encoding="utf-8")

    assert detect_verification_commands(repo_path) == [
        "git diff --check",
        "uv run pytest -q",
    ]


def test_detect_verification_commands_follows_justfile_import(
    tmp_path: Path,
) -> None:
    """A ``test`` recipe in an imported ``justfile.shared`` is detected.

    Reproduces the shared-template layout: the top-level justfile only imports
    ``justfile.shared``, where a quiet ``@test`` recipe lives. Earlier detection
    missed both the ``import`` and the ``@`` prefix and wrongly fell back to a
    bare ``pytest -q``, which then deadlocked against the check-test-flag hook.
    """
    repo_path = _init_git_repository(tmp_path, "target")
    (repo_path / "pyproject.toml").write_text(
        "\n".join(
            [
                "[project]",
                'name = "target"',
                'version = "0.1.0"',
                'dependencies = ["pytest>=8.3.0"]',
            ]
        ),
        encoding="utf-8",
    )
    (repo_path / "tests").mkdir()
    (repo_path / "justfile").write_text("import 'justfile.shared'\n", encoding="utf-8")
    (repo_path / "justfile.shared").write_text(
        '@test type="local":\n    uv run pytest -q\n', encoding="utf-8"
    )

    assert detect_verification_commands(repo_path) == [
        "git diff --check",
        "just test",
    ]


def test_detect_verification_commands_includes_just_ci_local_from_import(
    tmp_path: Path,
) -> None:
    """A ``ci-local`` recipe in an imported ``justfile.shared`` is added before ``just test``."""
    repo_path = _init_git_repository(tmp_path, "target")
    (repo_path / "pyproject.toml").write_text(
        "\n".join(
            [
                "[project]",
                'name = "target"',
                'version = "0.1.0"',
                'dependencies = ["pytest>=8.3.0"]',
            ]
        ),
        encoding="utf-8",
    )
    (repo_path / "tests").mkdir()
    (repo_path / "justfile").write_text("import 'justfile.shared'\n", encoding="utf-8")
    (repo_path / "justfile.shared").write_text(
        "ci-local *args:\n    echo ok\n\ntest:\n    uv run pytest -q\n",
        encoding="utf-8",
    )

    assert detect_verification_commands(repo_path) == [
        "git diff --check",
        "just ci-local",
        "just test",
    ]


def test_detect_verification_commands_generic_fallback_adds_precommit(
    tmp_path: Path,
) -> None:
    """Without a ``just test`` recipe, a pre-commit config adds ``pre-commit run``."""
    repo_path = _init_git_repository(tmp_path, "target")
    (repo_path / "pyproject.toml").write_text(
        "\n".join(
            [
                "[project]",
                'name = "target"',
                'version = "0.1.0"',
                'dependencies = ["pre-commit>=3.7.0", "pytest>=8.3.0"]',
            ]
        ),
        encoding="utf-8",
    )
    (repo_path / "tests").mkdir()
    (repo_path / ".pre-commit-config.yaml").write_text(
        "repos:\n  - repo: local\n    hooks:\n      - id: ruff\n        name: ruff\n",
        encoding="utf-8",
    )

    assert detect_verification_commands(repo_path) == [
        "git diff --check",
        "uv run pre-commit run --all-files",
        "uv run pytest -q",
    ]


def test_detect_verification_commands_skips_precommit_with_check_test_flag(
    tmp_path: Path,
) -> None:
    """A ``check-test-flag`` gate without ``just test`` must not add ``pre-commit run``.

    The hook only accepts a marker written by ``just test``; emitting a bare
    ``pre-commit run`` would deadlock the runner's commit, so only pytest is kept.
    """
    repo_path = _init_git_repository(tmp_path, "target")
    (repo_path / "pyproject.toml").write_text(
        "\n".join(
            [
                "[project]",
                'name = "target"',
                'version = "0.1.0"',
                'dependencies = ["pre-commit>=3.7.0", "pytest>=8.3.0"]',
            ]
        ),
        encoding="utf-8",
    )
    (repo_path / "tests").mkdir()
    (repo_path / ".pre-commit-config.yaml").write_text(
        "\n".join(
            [
                "repos:",
                "  - repo: local",
                "    hooks:",
                "      - id: check-test-flag",
                "        name: Check just test flag",
                "        entry: bash scripts/shared/hooks/check_test_flag.sh",
                "        language: system",
            ]
        ),
        encoding="utf-8",
    )

    assert detect_verification_commands(repo_path) == [
        "git diff --check",
        "uv run pytest -q",
    ]


def test_detect_verification_commands_skips_undeclared_tools(
    tmp_path: Path,
) -> None:
    """mkdocs.yml or tests/ without the matching dependency adds no command."""
    repo_path = _init_git_repository(tmp_path, "target")
    (repo_path / "pyproject.toml").write_text(
        "\n".join(
            [
                "[project]",
                'name = "target"',
                'version = "0.1.0"',
                "dependencies = []",
            ]
        ),
        encoding="utf-8",
    )
    (repo_path / "mkdocs.yml").write_text("site_name: target\n", encoding="utf-8")
    (repo_path / "tests").mkdir()

    assert detect_verification_commands(repo_path) == ["git diff --check"]


def test_iar_init_renders_detected_commands_and_validation_section(
    tmp_path: Path,
) -> None:
    """The rendered template carries detected commands and the validation gate."""
    repo_path = _init_git_repository(tmp_path, "target")
    (repo_path / "pyproject.toml").write_text(
        "\n".join(
            [
                "[project]",
                'name = "target"',
                'version = "0.1.0"',
                "dependencies = []",
                "",
                "[project.optional-dependencies]",
                'dev = ["mkdocs>=1.6.1"]',
            ]
        ),
        encoding="utf-8",
    )
    (repo_path / "mkdocs.yml").write_text("site_name: target\n", encoding="utf-8")

    _, config_text, verification_commands = build_repository_local_config_text(
        RepositoryInitOptions(cwd=repo_path, dry_run=True)
    )

    assert "uv run --extra dev mkdocs build" in config_text
    assert "[agent_runner.validation]" in config_text
    assert "enabled = true" in config_text
    assert 'evidence_dir = "tasks/evidence"' in config_text
    assert verification_commands == [
        "git diff --check",
        "uv run --extra dev mkdocs build",
    ]


def test_iar_init_renders_pre_commit_verification_command(tmp_path: Path) -> None:
    """When pre-commit is declared and safe, the rendered config carries the command."""
    repo_path = _init_git_repository(tmp_path, "target")
    (repo_path / "pyproject.toml").write_text(
        "\n".join(
            [
                "[project]",
                'name = "target"',
                'version = "0.1.0"',
                'dependencies = ["pre-commit>=3.7.0", "pytest>=8.3.0"]',
            ]
        ),
        encoding="utf-8",
    )
    (repo_path / ".pre-commit-config.yaml").write_text(
        "repos:\n  - repo: local\n    hooks:\n      - id: ruff\n        name: ruff\n",
        encoding="utf-8",
    )

    _, config_text, _ = build_repository_local_config_text(
        RepositoryInitOptions(cwd=repo_path, dry_run=True)
    )

    assert 'pre_commit_verification_command = "uv run pre-commit run --all-files"' in config_text


def test_iar_init_skips_check_test_flag_in_pre_commit_verification_command(
    tmp_path: Path,
) -> None:
    """When check-test-flag is present the explicit command skips that hook."""
    repo_path = _init_git_repository(tmp_path, "target")
    (repo_path / "pyproject.toml").write_text(
        "\n".join(
            [
                "[project]",
                'name = "target"',
                'version = "0.1.0"',
                'dependencies = ["pre-commit>=3.7.0", "pytest>=8.3.0"]',
            ]
        ),
        encoding="utf-8",
    )
    (repo_path / ".pre-commit-config.yaml").write_text(
        "\n".join(
            [
                "repos:",
                "  - repo: local",
                "    hooks:",
                "      - id: check-test-flag",
                "        name: Check just test flag",
                "        entry: bash scripts/shared/hooks/check_test_flag.sh",
                "        language: system",
            ]
        ),
        encoding="utf-8",
    )

    _, config_text, _ = build_repository_local_config_text(
        RepositoryInitOptions(cwd=repo_path, dry_run=True)
    )

    assert (
        'pre_commit_verification_command = "SKIP=check-test-flag uv run pre-commit run --all-files"'
        in config_text
    )


def test_iar_init_renders_interactive_decision_and_deliberation_sections(
    tmp_path: Path,
) -> None:
    """The rendered repo config template includes ask and deliberate config."""
    repo_path = _init_git_repository(tmp_path, "target")
    _, config_text, _ = build_repository_local_config_text(
        RepositoryInitOptions(cwd=repo_path, dry_run=True)
    )

    assert "[agent_runner.interactive_decision]" in config_text
    assert 'default_agent = "claude"' in config_text
    assert 'default_output_dir = "logs/agent-runner/decisions"' in config_text
    assert "[agent_runner.deliberation]" in config_text
    assert "default_rounds = 2" in config_text
    assert 'default_synthesizer = "claude"' in config_text
    assert "[agent_runner.deliberation.profiles.architect]" in config_text
    assert "[agent_runner.deliberation.profiles.skeptic]" in config_text
    assert "[agent_runner.deliberation.profiles.implementer]" in config_text


def test_iar_init_renders_every_repository_level_config_field(
    tmp_path: Path,
) -> None:
    """生成的本地模板必须包含所有仓库级配置模型的可序列化字段。"""
    repo_path = _init_git_repository(tmp_path, "target")

    _, config_text, _ = build_repository_local_config_text(
        RepositoryInitOptions(cwd=repo_path, dry_run=True)
    )

    rendered_agent_runner = tomllib.loads(config_text)["agent_runner"]
    assert rendered_agent_runner["backlog"]["auto_advance"] is False
    assert rendered_agent_runner["autopilot"]["enabled"] is True
    assert rendered_agent_runner["safety"]["auto_merge"] is True
    rendered_settings = AgentRunnerLocalSettings(**rendered_agent_runner)

    for section_name in AgentRunnerLocalSettings.model_fields:
        if section_name in SCAFFOLD_OMITTED_SECTIONS:
            assert getattr(rendered_settings, section_name) is None
            continue
        assert getattr(rendered_settings, section_name) is not None
    _assert_toml_includes_non_null_model_fields(rendered_agent_runner, rendered_settings)


def test_iar_init_does_not_pin_generated_content(tmp_path: Path) -> None:
    """脚手架不写 generated_content，只在文末留注释示例；默认值升级才能传到已初始化的仓库。"""
    repo_path = _init_git_repository(tmp_path, "target")

    _, config_text, _ = build_repository_local_config_text(
        RepositoryInitOptions(cwd=repo_path, dry_run=True)
    )

    assert "generated_content" not in tomllib.loads(config_text)["agent_runner"]
    assert "\n[agent_runner.generated_content" not in config_text
    # 示例只以注释出现：取消注释前不生效
    assert "# [agent_runner.generated_content.draft_pr]" in config_text


def test_generated_content_scaffold_example_is_valid_repository_config() -> None:
    """注释示例取消注释后必须被配置模型完整接受，避免字段改名后示例悄悄失效。"""
    example_settings = AgentRunnerLocalSettings(
        **tomllib.loads(_GENERATED_CONTENT_EXAMPLE_TOML)["agent_runner"]
    )

    assert example_settings.generated_content is not None
    # 嵌套 target 模型忽略未知键，所以要看显式设置的字段集合才能发现改名。
    assert example_settings.generated_content.draft_pr.model_fields_set == {
        "enabled",
        "agent",
        "timeout_seconds",
    }


def test_detect_default_remote_falls_back_when_upstream_missing(
    tmp_path: Path,
) -> None:
    """A stale branch upstream remote that no longer exists should fall back."""
    repo_path = _init_git_repository(tmp_path, "target")
    _run_git(repo_path, "config", "branch.main.remote", "zata")

    remote = _detect_default_remote(repo_path, None)

    assert remote == "origin"


def test_iar_init_registers_repository_in_global_registry(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """iar init should add the current repository to the global registry."""
    repo_path = _init_git_repository(tmp_path, "target")
    monkeypatch.chdir(repo_path)
    config_path = _create_isolated_config(tmp_path)
    monkeypatch.setenv("KEDACODE_CONFIG", str(config_path))

    assert main(["init"]) == 0

    config_text = config_path.read_text(encoding="utf-8")
    assert "[agent_runner.repositories.target]" in config_text
    assert f'path = "{repo_path}"' in config_text
    assert "enabled = true" in config_text
    assert 'display_name = "target"' in config_text

    # A second init with an unchanged config must stay idempotent.
    assert main(["init"]) == 0
    second_text = config_path.read_text(encoding="utf-8")
    assert second_text.count("[agent_runner.repositories.target]") == 1


def test_iar_init_updates_registry_path_when_repository_moves(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """iar init should update the registry path if the same repo_id is reused."""
    old_path = _init_git_repository(tmp_path, "old-target")
    new_path = _init_git_repository(tmp_path, "target")
    config_path = _create_isolated_config(tmp_path)
    monkeypatch.setenv("KEDACODE_CONFIG", str(config_path))

    monkeypatch.chdir(old_path)
    assert main(["init"]) == 0
    assert f'path = "{old_path}"' in config_path.read_text(encoding="utf-8")

    monkeypatch.chdir(new_path)
    assert main(["init"]) == 0
    config_text = config_path.read_text(encoding="utf-8")
    assert f'path = "{new_path}"' in config_text
    assert f'path = "{old_path}"' not in config_text
    assert config_text.count("[agent_runner.repositories.target]") == 1


def test_kc_init_does_not_pollute_target_repo_config_toml(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Without KEDACODE_CONFIG, kc init must write registry to ~/.kedacode/config.toml only.

    Regression guard: previously ``create_registry_editor()`` resolved the
    registry path via ``resolve_config_toml_path()``, which walks upward from
    the current working directory and finds the target repository's own
    ``config.toml``. That polluted the target repo with
    ``[agent_runner.repositories.<repo_id>]`` entries.
    """
    # 本用例的前提就是"没有 KEDACODE_CONFIG"；Agent runner 会给测试进程注入父进程的
    # ``KEDACODE_CONFIG``，那样 registry 会落进那份外部配置而不是 fake home。
    monkeypatch.delenv("KEDACODE_CONFIG", raising=False)
    fake_home = tmp_path / "home"
    fake_home.mkdir()
    monkeypatch.setenv("HOME", str(fake_home))
    monkeypatch.setenv("USERPROFILE", str(fake_home))

    repo_path = _init_git_repository(tmp_path, "target")
    repo_config_path = repo_path / "config.toml"
    repo_config_path.write_text(
        '[app]\nname = "target-app"\n',
        encoding="utf-8",
    )
    original_repo_config = repo_config_path.read_text(encoding="utf-8")

    monkeypatch.chdir(repo_path)
    assert main(["init"]) == 0

    # The target repository's application config.toml must remain untouched.
    assert repo_config_path.read_text(encoding="utf-8") == original_repo_config

    # Registry must land in the global KedaCode config instead.
    global_config_path = fake_home / product_identity.STATE_DIR_NAME / "config.toml"
    assert global_config_path.is_file()
    global_config_text = global_config_path.read_text(encoding="utf-8")
    assert "[agent_runner.repositories.target]" in global_config_text
    assert f'path = "{repo_path}"' in global_config_text


# ---------------------------------------------------------------------------
# .gitignore sync
# ---------------------------------------------------------------------------


def test_ensure_gitignore_inserts_block_when_missing(tmp_path: Path) -> None:
    """Fresh repo (no .gitignore) should get a managed block with all entries."""
    repo_path = tmp_path / "target"
    repo_path.mkdir()

    result = ensure_gitignore_entries(GitignoreSyncOptions(repo_root_path=repo_path))

    gitignore_path = repo_path / ".gitignore"
    text = gitignore_path.read_text(encoding="utf-8")
    assert result.block_inserted is True
    assert result.block_updated is False
    assert result.entries_added == (
        ".kedacode/*",
        "!.kedacode/workflows/",
        ".kedacode/workflows/*",
        "!.kedacode/workflows/*.json",
        ".agent-runner/",
        ".kc-worktrees/",
        ".kedacode.local.toml",
        "*.toml.lock",
        "tasks/evidence/**",
        "!tasks/evidence/**/",
        "!tasks/evidence/**/*.md",
    )
    assert result.entries_skipped_external == ()
    assert GITIGNORE_BLOCK_HEADER in text
    assert GITIGNORE_BLOCK_FOOTER in text
    assert ".kedacode/" in text
    assert ".agent-runner/" in text
    assert ".kc-worktrees/" in text
    # TOML 写回锁（`.kedacode.toml.lock` 等）是零字节会合点，不入库。
    assert "*.toml.lock" in text
    # 已退役的旧 IAR 目录不再写入托管块。
    assert ".iar/" not in text
    assert ".iar-worktrees/" not in text
    # tasks/evidence 白名单段：只允许 Markdown 报告，manifest 保留在本地。
    assert "tasks/evidence/**" in text
    assert "!tasks/evidence/**/" in text
    assert "!tasks/evidence/**/*.md" in text
    assert "!tasks/evidence/**/evidence.json" not in text


def test_ensure_gitignore_skips_patterns_already_outside_block(
    tmp_path: Path,
) -> None:
    """Patterns already declared outside the block must not be duplicated."""
    repo_path = tmp_path / "target"
    repo_path.mkdir()
    gitignore = repo_path / ".gitignore"
    gitignore.write_text(
        "# project rules\nfoo/\n.agent-runner/\n",
        encoding="utf-8",
    )

    result = ensure_gitignore_entries(GitignoreSyncOptions(repo_root_path=repo_path))

    text = gitignore.read_text(encoding="utf-8")
    assert result.block_inserted is True
    assert result.entries_added == (
        ".kedacode/*",
        "!.kedacode/workflows/",
        ".kedacode/workflows/*",
        "!.kedacode/workflows/*.json",
        ".kc-worktrees/",
        ".kedacode.local.toml",
        "*.toml.lock",
        "tasks/evidence/**",
        "!tasks/evidence/**/",
        "!tasks/evidence/**/*.md",
    )
    assert ".agent-runner/" in result.entries_skipped_external
    # Project rules must be preserved verbatim above the block.
    assert text.startswith("# project rules\nfoo/\n.agent-runner/\n")
    # The block must be appended after a blank line.
    assert GITIGNORE_BLOCK_HEADER in text
    # .agent-runner/ must appear exactly once in the file (in the project
    # section, not duplicated inside the block).
    assert text.count(".agent-runner/") == 1


def test_ensure_gitignore_is_idempotent_with_existing_block(tmp_path: Path) -> None:
    """Re-running on a repo with the same block must not modify .gitignore."""
    repo_path = tmp_path / "target"
    repo_path.mkdir()

    ensure_gitignore_entries(GitignoreSyncOptions(repo_root_path=repo_path))
    initial = (repo_path / ".gitignore").read_text(encoding="utf-8")

    result = ensure_gitignore_entries(GitignoreSyncOptions(repo_root_path=repo_path))

    after = (repo_path / ".gitignore").read_text(encoding="utf-8")
    assert result.block_inserted is False
    assert result.block_updated is False
    assert after == initial


def test_ensure_gitignore_updates_block_when_patterns_missing(
    tmp_path: Path,
) -> None:
    """Existing block missing a pattern should be updated in place."""
    repo_path = tmp_path / "target"
    repo_path.mkdir()
    gitignore = repo_path / ".gitignore"
    # Minimal block with only one pattern; the others should be added.
    gitignore.write_text(
        f"{GITIGNORE_BLOCK_HEADER}\n.iar/\n{GITIGNORE_BLOCK_FOOTER}\n",
        encoding="utf-8",
    )

    result = ensure_gitignore_entries(GitignoreSyncOptions(repo_root_path=repo_path))

    text = gitignore.read_text(encoding="utf-8")
    assert result.block_inserted is False
    assert result.block_updated is True
    assert ".kedacode/*" in result.entries_added
    assert ".agent-runner/" in result.entries_added
    assert ".kc-worktrees/" in result.entries_added
    assert ".kedacode/*" in text
    assert ".agent-runner/" in text
    assert ".kc-worktrees/" in text
    # 块里遗留的旧 IAR 条目会在原位更新时被移除。
    assert ".iar/" not in text
    # Header / footer order must be preserved.
    assert text.index(GITIGNORE_BLOCK_HEADER) < text.index(GITIGNORE_BLOCK_FOOTER)


def test_ensure_gitignore_rewrites_the_legacy_managed_block(tmp_path: Path) -> None:
    """新版 init 把旧 managed block 原位换成 kc block，并丢弃旧目录忽略规则。"""
    repo_path = tmp_path / "target"
    repo_path.mkdir()
    gitignore_path = repo_path / ".gitignore"
    gitignore_path.write_text(
        "# project rule\ncustom/\n\n"
        "# >>> iar (managed by `iar init`) >>>\n"
        "# IAR-managed git worktrees (host-local)\n"
        ".iar-worktrees/\n"
        "# <<< iar <<<\n",
        encoding="utf-8",
    )

    sync_result = ensure_gitignore_entries(GitignoreSyncOptions(repo_root_path=repo_path))

    migrated_text = gitignore_path.read_text(encoding="utf-8")
    assert sync_result.block_updated
    assert "# >>> iar (managed by `iar init`) >>>" not in migrated_text
    assert GITIGNORE_BLOCK_HEADER in migrated_text
    assert GITIGNORE_BLOCK_FOOTER in migrated_text
    assert ".kc-worktrees/" in migrated_text
    assert ".iar-worktrees/" not in migrated_text
    assert migrated_text.startswith("# project rule\ncustom/\n")


def test_ensure_gitignore_does_not_insert_empty_block_when_all_external(
    tmp_path: Path,
) -> None:
    """If every pattern already lives outside the block, do not insert anything."""
    repo_path = tmp_path / "target"
    repo_path.mkdir()
    gitignore = repo_path / ".gitignore"
    gitignore.write_text(
        ".kedacode/*\n!.kedacode/workflows/\n.kedacode/workflows/*\n"
        "!.kedacode/workflows/*.json\n"
        ".agent-runner/\n.kc-worktrees/\n.kedacode.local.toml\n*.toml.lock\n"
        "tasks/evidence/**\n!tasks/evidence/**/\n!tasks/evidence/**/*.md\n",
        encoding="utf-8",
    )

    result = ensure_gitignore_entries(GitignoreSyncOptions(repo_root_path=repo_path))

    text = gitignore.read_text(encoding="utf-8")
    assert result.block_inserted is False
    assert result.block_updated is False
    assert result.entries_added == ()
    assert set(result.entries_skipped_external) == {
        ".kedacode/*",
        "!.kedacode/workflows/",
        ".kedacode/workflows/*",
        "!.kedacode/workflows/*.json",
        ".agent-runner/",
        ".kc-worktrees/",
        ".kedacode.local.toml",
        "*.toml.lock",
        "tasks/evidence/**",
        "!tasks/evidence/**/",
        "!tasks/evidence/**/*.md",
    }
    assert GITIGNORE_BLOCK_HEADER not in text


def test_ensure_gitignore_skips_when_opted_out(tmp_path: Path) -> None:
    """``skip=True`` must not touch .gitignore (or even create it)."""
    repo_path = tmp_path / "target"
    repo_path.mkdir()

    result = ensure_gitignore_entries(GitignoreSyncOptions(repo_root_path=repo_path, skip=True))

    assert result.skipped is True
    assert result.block_inserted is False
    assert result.block_updated is False
    assert not (repo_path / ".gitignore").exists()


def test_ensure_gitignore_dry_run_does_not_write(tmp_path: Path) -> None:
    """``dry_run=True`` reports the would-be plan but does not write .gitignore."""
    repo_path = tmp_path / "target"
    repo_path.mkdir()

    result = ensure_gitignore_entries(GitignoreSyncOptions(repo_root_path=repo_path, dry_run=True))

    assert result.dry_run is True
    assert result.block_inserted is True
    assert not (repo_path / ".gitignore").exists()


def test_ensure_gitignore_refuses_to_touch_corrupted_block(tmp_path: Path) -> None:
    """A block missing its footer is treated as corrupted and left untouched."""
    repo_path = tmp_path / "target"
    repo_path.mkdir()
    gitignore = repo_path / ".gitignore"
    # Header present, footer missing — must be a no-op so we don't lose data.
    initial = f"{GITIGNORE_BLOCK_HEADER}\n.iar/\n"
    gitignore.write_text(initial, encoding="utf-8")

    result = ensure_gitignore_entries(GitignoreSyncOptions(repo_root_path=repo_path))

    assert result.block_inserted is False
    assert result.block_updated is False
    assert gitignore.read_text(encoding="utf-8") == initial


def test_ensure_gitignore_hints_duplicate_info_exclude(tmp_path: Path) -> None:
    """``.git/info/exclude`` 中与托管块重复的条目应提示用户清理。"""
    repo_path = tmp_path / "target"
    repo_path.mkdir()
    info_dir = repo_path / ".git" / "info"
    info_dir.mkdir(parents=True)
    (info_dir / "exclude").write_text(".kc-worktrees/\n", encoding="utf-8")

    result = ensure_gitignore_entries(GitignoreSyncOptions(repo_root_path=repo_path))

    assert result.info_exclude_hint is True


def test_ensure_gitignore_ignores_legacy_info_exclude_entries(tmp_path: Path) -> None:
    """旧 IAR 目录的本地忽略条目不再计入托管块漂移。"""
    repo_path = tmp_path / "target"
    repo_path.mkdir()
    info_dir = repo_path / ".git" / "info"
    info_dir.mkdir(parents=True)
    (info_dir / "exclude").write_text("/.iar/evidence/\n.iar-worktrees/\n", encoding="utf-8")

    result = ensure_gitignore_entries(GitignoreSyncOptions(repo_root_path=repo_path))

    assert result.info_exclude_hint is False


def test_ensure_gitignore_preserves_postlude_text(tmp_path: Path) -> None:
    """Block replacement must keep trailing content byte-for-byte."""
    repo_path = tmp_path / "target"
    repo_path.mkdir()
    gitignore = repo_path / ".gitignore"
    initial = (
        f"{GITIGNORE_BLOCK_HEADER}\n"
        f".kedacode/\n"
        f"{GITIGNORE_BLOCK_FOOTER}\n"
        "\n"
        "# trailing section\n"
        "bar/\n"
    )
    gitignore.write_text(initial, encoding="utf-8")

    ensure_gitignore_entries(GitignoreSyncOptions(repo_root_path=repo_path))

    text = gitignore.read_text(encoding="utf-8")
    # Trailing content (after the managed block) must be preserved verbatim.
    assert text.endswith("\n# trailing section\nbar/\n")


def test_iar_init_writes_gitignore_block(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """``iar init`` should add the iar .gitignore block on a fresh repo."""
    repo_path = _init_git_repository(tmp_path, "target")
    monkeypatch.chdir(repo_path)
    monkeypatch.setenv("KEDACODE_CONFIG", str(_create_isolated_config(tmp_path)))

    assert main(["init"]) == 0

    gitignore_text = (repo_path / ".gitignore").read_text(encoding="utf-8")
    assert GITIGNORE_BLOCK_HEADER in gitignore_text
    assert GITIGNORE_BLOCK_FOOTER in gitignore_text
    assert ".kedacode/" in gitignore_text
    assert ".agent-runner/" in gitignore_text
    assert ".kc-worktrees/" in gitignore_text
    assert ".iar/" not in gitignore_text
    assert ".iar-worktrees/" not in gitignore_text


def test_iar_init_no_update_gitignore_skips_block(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """``--no-update-gitignore`` should not create .gitignore."""
    repo_path = _init_git_repository(tmp_path, "target")
    monkeypatch.chdir(repo_path)
    monkeypatch.setenv("KEDACODE_CONFIG", str(_create_isolated_config(tmp_path)))

    assert main(["init", "--no-update-gitignore"]) == 0
    assert not (repo_path / ".gitignore").exists()


def test_iar_init_dry_run_does_not_write_gitignore(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """``--dry-run`` must not touch .gitignore even when the block would be added."""
    repo_path = _init_git_repository(tmp_path, "target")
    monkeypatch.chdir(repo_path)
    monkeypatch.setenv("KEDACODE_CONFIG", str(_create_isolated_config(tmp_path)))

    assert main(["init", "--dry-run"]) == 0
    assert not (repo_path / ".gitignore").exists()


def test_iar_init_dry_run_emits_gitignore_block_lines(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """The dry-run plan should print the managed block header and entries."""
    repo_path = _init_git_repository(tmp_path, "target")
    monkeypatch.chdir(repo_path)
    monkeypatch.setenv("KEDACODE_CONFIG", str(_create_isolated_config(tmp_path)))

    assert main(["init", "--dry-run"]) == 0

    out = capsys.readouterr().out
    assert GITIGNORE_BLOCK_HEADER in out
    assert "Would install packaged KedaCode operator skill:" in out
    assert "Would overwrite packaged KedaCode operator skill:" not in out
    assert ".kedacode/" in out
    assert ".agent-runner/" in out
    assert ".kc-worktrees/" in out
    # 托管块预览里不再出现旧 IAR 目录（配置模板注释中的 .iar/evidence 不算）。
    block_entry_lines = {line.strip() for line in out.splitlines()}
    assert ".iar/" not in block_entry_lines
    assert ".iar-worktrees/" not in block_entry_lines
    assert GITIGNORE_BLOCK_FOOTER in out


def test_iar_init_dry_run_reports_packaged_operator_skill_conflict(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """The real init handler reports a user-owned packaged Skill conflict."""
    repo_path = _init_git_repository(tmp_path, "target")
    skills_root = tmp_path / "isolated-home" / ".codex" / "skills"
    user_skill = skills_root / product_identity.OPERATOR_SKILL_NAME / "SKILL.md"
    user_skill.parent.mkdir(parents=True)
    user_skill.write_text("user version\n", encoding="utf-8")
    monkeypatch.chdir(repo_path)
    monkeypatch.setenv("KEDACODE_CONFIG", str(_create_isolated_config(tmp_path)))
    monkeypatch.setattr(
        "backend.api.cli_skill.install_remote_template_skills",
        lambda options: RemoteTemplateSkillInstallResult(
            target_skills_roots=(skills_root,),
            installed_skill_names=("prd", "code-reviewer"),
            dry_run=options.dry_run,
        ),
    )
    monkeypatch.setattr(
        "backend.api.cli_skill.install_packaged_operator_skill",
        install_packaged_operator_skill,
    )

    assert main(["init", "--dry-run"]) == 0

    output = capsys.readouterr().out
    assert "Would preserve existing user skill (preview one-directory repair with" in output
    assert "kc skill repair-operator --skill-dir" in output
    assert str(user_skill.parent) in " ".join(output.split())
    assert user_skill.read_text(encoding="utf-8") == "user version\n"


def test_iar_init_surfaces_legacy_operator_skill_copy_notices(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """The real init handler tells the user which legacy skill copies were removed or kept."""
    repo_path = _init_git_repository(tmp_path, "target")
    pristine_root = tmp_path / "skills" / "pristine"
    modified_root = tmp_path / "skills" / "modified"
    pristine_contract_text = "historic packaged operator skill\n"
    modified_contract_text = "user tuned operator skill\n"
    for skills_root, contract_text in (
        (pristine_root, pristine_contract_text),
        (modified_root, modified_contract_text),
    ):
        legacy_skill_path = skills_root / "iar-operator"
        legacy_skill_path.mkdir(parents=True)
        (legacy_skill_path / "SKILL.md").write_text(contract_text, encoding="utf-8")
    monkeypatch.setattr(
        remote_template_skills,
        "_LEGACY_OPERATOR_SKILL_DIGESTS",
        frozenset({hashlib.sha256(pristine_contract_text.encode("utf-8")).hexdigest()}),
    )
    monkeypatch.chdir(repo_path)
    monkeypatch.setenv("KEDACODE_CONFIG", str(_create_isolated_config(tmp_path)))
    monkeypatch.setattr(
        "backend.api.cli_skill.install_remote_template_skills",
        lambda options: RemoteTemplateSkillInstallResult(
            target_skills_roots=(pristine_root, modified_root),
            installed_skill_names=("prd", "code-reviewer"),
            dry_run=options.dry_run,
        ),
    )
    monkeypatch.setattr(
        "backend.api.cli_skill.install_packaged_operator_skill",
        install_packaged_operator_skill,
    )

    assert main(["init"]) == 0

    output = " ".join(capsys.readouterr().out.split())
    assert "Removed the legacy operator skill copy at" in output
    assert "Kept the modified legacy operator skill copy at" in output
    assert str(modified_root / "iar-operator") in output
    assert not (pristine_root / "iar-operator").exists()
    preserved_contract_path = modified_root / "iar-operator" / "SKILL.md"
    assert preserved_contract_path.read_text(encoding="utf-8") == modified_contract_text


def test_iar_init_idempotent_does_not_rewrite_gitignore(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Running ``iar init`` twice must not change .gitignore after the first write."""
    repo_path = _init_git_repository(tmp_path, "target")
    monkeypatch.chdir(repo_path)
    monkeypatch.setenv("KEDACODE_CONFIG", str(_create_isolated_config(tmp_path)))

    assert main(["init"]) == 0
    first = (repo_path / ".gitignore").read_text(encoding="utf-8")

    assert main(["init"]) == 0
    second = (repo_path / ".gitignore").read_text(encoding="utf-8")

    assert first == second


def test_iar_init_registers_repository_when_skill_sync_fails(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Skill 同步失败不得吞掉注册表登记：控制台的仓库列表只读注册表。"""
    repo_path = _init_git_repository(tmp_path, "target")
    monkeypatch.chdir(repo_path)
    config_path = _create_isolated_config(tmp_path)
    monkeypatch.setenv("KEDACODE_CONFIG", str(config_path))
    monkeypatch.setattr(
        "backend.api.cli_init._sync_user_skills_or_report_error",
        lambda **_kwargs: 1,
    )

    assert main(["init"]) == 1, "Skill 失败仍应以非零退出码可见"
    assert "[agent_runner.repositories.target]" in config_path.read_text(encoding="utf-8")


def test_iar_init_continues_when_remote_template_fetch_fails(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """远程模板离线时 init 警告后继续登记仓库并同步标签。"""
    repo_path = _init_git_repository(tmp_path, "target")
    monkeypatch.chdir(repo_path)
    config_path = _create_isolated_config(tmp_path)
    skills_root = tmp_path / "skills"
    monkeypatch.setenv("KEDACODE_CONFIG", str(config_path))
    monkeypatch.setenv("KEDACODE_SKILLS_DIR", str(skills_root))

    def _fail_fetch(options: object) -> RemoteTemplateSkillInstallResult:  # noqa: ARG001
        raise RemoteTemplateSkillFetchError("GitHub unavailable")

    label_sync_calls: list[bool] = []

    def _record_label_sync(**_options: object) -> None:
        label_sync_calls.append(True)

    monkeypatch.setattr("backend.api.cli_skill.install_remote_template_skills", _fail_fetch)
    monkeypatch.setattr(
        "backend.api.cli_skill.install_packaged_operator_skill",
        install_packaged_operator_skill,
    )
    monkeypatch.setattr(
        "backend.api.cli_init.sync_labels",
        _record_label_sync,
    )

    assert main(["init"]) == 0

    captured = capsys.readouterr()
    output = captured.out + captured.err
    assert "Remote template Skills were not downloaded" in output
    assert "kc skill install" in output
    assert "[agent_runner.repositories.target]" in config_path.read_text(encoding="utf-8")
    assert label_sync_calls
    assert (skills_root / product_identity.OPERATOR_SKILL_NAME / "SKILL.md").is_file()
    assert not (skills_root / "prd").exists()


def test_shared_definitions_are_visible_to_git(tmp_path: Path) -> None:
    """用 Git 验证实际可跟踪文件范围，避免父目录规则吞掉例外。"""
    root = _init_git_repository(tmp_path, "workflow-ignore")
    ensure_gitignore_entries(GitignoreSyncOptions(repo_root_path=root))
    for relative in (
        "workflows/standard.json",
        "workflows/log.txt",
        "state/run.json",
        "workflows/private/key.json",
    ):
        target = root / ".kedacode" / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text("{}", encoding="utf-8")
    visible = subprocess.check_output(
        ["git", "ls-files", "--others", "--exclude-standard", "--", ".kedacode"],
        cwd=root,
        text=True,
    )
    assert visible.splitlines() == [".kedacode/workflows/standard.json"]
