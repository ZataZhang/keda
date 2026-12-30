"""Ensure agent labels, settings, and command builders stay in sync."""

from __future__ import annotations

import tomllib
from pathlib import Path

from backend.core.shared.models.agent_runner import (
    AppConfig as CoreAppConfig,
    GeneratedContentConfig as CoreGeneratedContentConfig,
    LabelConfig as CoreLabelConfig,
    PostPrSupervisorConfig,
    PrePrReviewConfig,
)
from backend.core.shared.models.agent_spec import BUILTIN_AGENT_SPECS
from backend.core.use_cases.agent_invocation import (
    build_agent_invocation,
    resolve_registered_agents,
)
from backend.engines.agent_runner.factory import (
    build_app_config_from_settings,
    load_fresh_agent_runner_settings,
)
from backend.infrastructure.config import settings as settings_module
from backend.infrastructure.config import settings_sources
from backend.infrastructure.config.settings import (
    AgentRunnerDeliberationSettings,
    AgentRunnerGeneratedContentSettings,
    AgentRunnerLabelSettings,
    AgentRunnerPostPrSupervisorSettings,
    AgentRunnerPrePrReviewSettings,
    AgentRunnerSettings,
)
from backend.infrastructure.github_client import LabelConfig as InfraLabelConfig
from tests.support.agent_runner import root_config_app_config, root_config_toml_path

import pytest


def test_agent_runner_reads_root_config_toml() -> None:
    """Agent runner settings should load the repository root config.toml."""
    repository_root = Path(__file__).resolve().parents[1]
    # ``KEDACODE_CONFIG`` / ``KEDACODE_CONFIG`` 优先于仓库根发现；托管 runner 注入的是机器级
    # 配置，会把本用例的"读仓库根 config.toml"前提整个顶掉。来源检查走剥离宿主变量后的
    # 默认发现，装配则显式 pin 仓库根（``build_app_config()`` 读的是导入期定型的单例）。
    assert root_config_toml_path() == repository_root / "config.toml"
    app_config = root_config_app_config()

    assert settings_module._PROJECT_ROOT_PATH == repository_root
    assert app_config.runner.default_agent == "claude"
    assert app_config.runner.recovery_retry_delay_seconds == 30
    assert app_config.runner.timeout_seconds == 14400
    assert app_config.runner.inactivity_timeout_seconds == 1200
    assert app_config.runner.timeout_resume_attempts == 1


def test_iar_config_resolution_skips_application_config_toml(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """应用级同名 ``config.toml`` 不得被当成 IAR 的机器级配置。

    模板派生项目的仓库根有一份应用配置（``[app]`` / ``[preview]`` …），而面板
    托管 runner 的 cwd 正是目标仓库。若 IAR 自己的配置也命中它，
    ``~/.kedacode/config.toml`` 里的生命周期矩阵等设置会被整份顶掉——这正是"面板显示
    implementation=codebuddy、实际领活却是 claude"的根因。应用自己的段落仍要读
    本仓这份文件（``preview_env.py`` 依赖）。
    """
    monkeypatch.delenv("KEDACODE_CONFIG", raising=False)
    iar_home = tmp_path / "iar-home"
    iar_home.mkdir()
    machine_config = iar_home / "config.toml"
    machine_config.write_text(
        '[agent_runner]\n[agent_runner.lifecycle_agents]\nimplementation = "codebuddy"\n',
        encoding="utf-8",
    )
    monkeypatch.setattr(settings_sources, "_global_state_dir", lambda: iar_home)

    derived_repo = tmp_path / "derived-project"
    derived_repo.mkdir()
    app_config = derived_repo / "config.toml"
    app_config.write_text(
        '[app]\napp_name = "my-app"\n\n[preview]\nbase_domain = "example.com"\n',
        encoding="utf-8",
    )

    monkeypatch.chdir(derived_repo)

    # IAR 自己的配置：跳过应用级文件，落到机器级配置。
    assert settings_sources._find_product_config_toml() == machine_config
    assert settings_sources.resolve_config_toml_path() == machine_config
    # 行为层：矩阵声明必须真的从机器级配置读到，而不是被同名文件挤掉。
    assert AgentRunnerSettings().lifecycle_agents.implementation == "codebuddy"
    # 宿主应用自己的段落：仍然读本仓的 config.toml。
    assert settings_sources._find_config_toml() == app_config


def test_iar_config_resolution_uses_global_config_inside_source_checkout(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """在源码 checkout 中运行时，全局设置仍只来自状态目录配置。

    源码根的 ``config.toml`` 即使含有 ``[agent_runner]``，也不能抢先于
    ``~/.kedacode/config.toml`` 成为运行时全局配置。

    装配走 :func:`load_fresh_agent_runner_settings` 而非 ``build_app_config()``：
    后者转换的是导入期定型的进程单例，本用例对状态目录的 monkeypatch 到不了它，
    在宿主机上断言的会是那份机器配置的内容。机器级取值刻意区别于代码默认
    （``auto``）与项目级取值（``codex``），断言成立只剩一条来路。
    """
    monkeypatch.delenv("KEDACODE_CONFIG", raising=False)
    iar_home = tmp_path / "iar-home"
    iar_home.mkdir()
    machine_config = iar_home / "config.toml"
    machine_config.write_text(
        '[agent_runner]\n[agent_runner.runner]\ndefault_agent = "kimi"\n',
        encoding="utf-8",
    )
    monkeypatch.setattr(settings_sources, "_global_state_dir", lambda: iar_home)

    project_root = tmp_path / "keda-checkout"
    (project_root / "src").mkdir(parents=True)
    project_config = project_root / "config.toml"
    project_config.write_text(
        '[agent_runner]\n[agent_runner.runner]\ndefault_agent = "codex"\n',
        encoding="utf-8",
    )

    monkeypatch.chdir(project_root / "src")

    assert settings_sources._find_product_config_toml() == machine_config
    assert settings_sources.resolve_config_toml_path() == machine_config
    global_app_config = build_app_config_from_settings(load_fresh_agent_runner_settings())
    assert global_app_config.runner.default_agent == "kimi"
    # 宿主应用配置仍然按 cwd 搜索。
    assert settings_sources._find_config_toml() == project_config


def test_runner_timeout_settings_match_core() -> None:
    """AgentRunnerRunnerSettings timeout defaults must match RunnerConfig."""
    from backend.core.shared.models.agent_runner import RunnerConfig
    from backend.infrastructure.config.settings import AgentRunnerRunnerSettings

    settings = AgentRunnerRunnerSettings()
    core = RunnerConfig()

    assert settings.timeout_seconds == core.timeout_seconds
    assert settings.inactivity_timeout_seconds == core.inactivity_timeout_seconds
    assert settings.timeout_resume_attempts == core.timeout_resume_attempts


def test_timeout_resume_attempts_maps_from_settings_to_domain() -> None:
    """非默认续跑额度必须通过 factory 到达运行时领域配置。"""
    from backend.engines.agent_runner.factory import build_app_config_from_settings
    from backend.infrastructure.config.settings import AgentRunnerSettings

    settings = AgentRunnerSettings()
    settings.runner.timeout_resume_attempts = 2

    assert build_app_config_from_settings(settings).runner.timeout_resume_attempts == 2


def test_factory_maps_verifier_timeouts() -> None:
    """verifier 的两个超时值都必须活着走完 settings → factory → domain。

    用非默认值验证:两侧默认值相同会掩盖漏掉的 factory 映射(域对象是运行时真正
    被读的那一份)。
    """
    from backend.core.shared.models.agent_runner import ValidationConfig
    from backend.engines.agent_runner.factory import build_app_config_from_settings
    from backend.infrastructure.config.settings import AgentRunnerValidationSettings

    assert (
        AgentRunnerValidationSettings().verifier_timeout_seconds
        == ValidationConfig().verifier_timeout_seconds
    )
    assert (
        AgentRunnerValidationSettings().verifier_inactivity_timeout_seconds
        == ValidationConfig().verifier_inactivity_timeout_seconds
    )

    settings = AgentRunnerSettings()
    settings.validation = AgentRunnerValidationSettings(
        verifier_timeout_seconds=7200,
        verifier_inactivity_timeout_seconds=900,
    )
    app_config = build_app_config_from_settings(settings)

    assert app_config.validation.verifier_timeout_seconds == 7200
    assert app_config.validation.verifier_inactivity_timeout_seconds == 900


def test_factory_maps_fix_agent_enabled() -> None:
    """fix_agent_enabled must match defaults and survive the factory mapping.

    Uses a non-default value (False) so a dropped mapping cannot be masked by
    identical defaults on both config classes.
    """
    from backend.core.shared.models.agent_runner import RunnerConfig
    from backend.engines.agent_runner.factory import build_app_config_from_settings
    from backend.infrastructure.config.settings import AgentRunnerRunnerSettings

    assert AgentRunnerRunnerSettings().fix_agent_enabled == RunnerConfig().fix_agent_enabled

    settings = AgentRunnerSettings()
    settings.runner = AgentRunnerRunnerSettings(fix_agent_enabled=False)
    app_config = build_app_config_from_settings(settings)

    assert app_config.runner.fix_agent_enabled is False


def test_factory_maps_closeout_settings() -> None:
    """收尾层的三项配置必须活着走完 settings → factory → domain。

    运行时读的是 domain 对象；两侧默认值相同会掩盖漏掉的 factory 映射，因此这里
    一律用非默认值断言 ``AppConfig.runner`` 侧读到的结果。
    """
    from backend.core.shared.models.agent_runner import RunnerConfig
    from backend.engines.agent_runner.factory import build_app_config_from_settings
    from backend.infrastructure.config.settings import AgentRunnerRunnerSettings

    default_settings = AgentRunnerRunnerSettings()
    default_core = RunnerConfig()
    assert default_settings.closeout_agent_enabled == default_core.closeout_agent_enabled
    assert default_settings.closeout_timeout_seconds == default_core.closeout_timeout_seconds
    assert (
        default_settings.closeout_visual_timeout_seconds
        == default_core.closeout_visual_timeout_seconds
    )

    settings = AgentRunnerSettings()
    settings.runner = AgentRunnerRunnerSettings(
        closeout_agent_enabled=False,
        closeout_timeout_seconds=123,
        closeout_visual_timeout_seconds=456,
    )
    app_config = build_app_config_from_settings(settings)

    assert app_config.runner.closeout_agent_enabled is False
    assert app_config.runner.closeout_timeout_seconds == 123
    assert app_config.runner.closeout_visual_timeout_seconds == 456


def test_root_config_toml_declares_closeout_settings() -> None:
    """根 config.toml 必须显式登记三项收尾配置，运营者才看得到它们的存在。"""
    config_toml_text = (Path(__file__).resolve().parents[1] / "config.toml").read_text(
        encoding="utf-8"
    )

    assert "closeout_agent_enabled" in config_toml_text
    assert "closeout_timeout_seconds" in config_toml_text
    assert "closeout_visual_timeout_seconds" in config_toml_text
    assert "timeout_resume_attempts = 1" in config_toml_text


def test_iar_toml_key_table_documents_closeout_settings() -> None:
    """逐仓库 .kedacode.toml 的键说明表必须登记三项新键，否则生成的文件里没有注释。"""
    from backend.engines.agent_runner.repository_local import _CONFIG_FIELD_COMMENTS

    assert "runner.closeout_agent_enabled" in _CONFIG_FIELD_COMMENTS
    assert "runner.closeout_timeout_seconds" in _CONFIG_FIELD_COMMENTS
    assert "runner.closeout_visual_timeout_seconds" in _CONFIG_FIELD_COMMENTS
    assert "runner.timeout_resume_attempts" in _CONFIG_FIELD_COMMENTS


def test_generated_content_settings_defaults_match_core_defaults() -> None:
    """生成内容的默认值在 pydantic settings、factory 映射、core dataclass 三处必须一致。

    ``mode`` / ``output`` 按 target 区分（issue_from_prd 回 JSON，其余回 Markdown），
    任何一处漏改都会让 agent 输出被静默丢弃。
    """
    from backend.engines.agent_runner.factory_config_builder import (
        _build_generated_content_config,
    )

    settings_derived = _build_generated_content_config(AgentRunnerGeneratedContentSettings())
    assert settings_derived == CoreGeneratedContentConfig()


def test_root_config_toml_generated_content_matches_code_defaults() -> None:
    """根 config.toml 播种给 ~/.kedacode/config.toml 的 mode / output 必须与代码默认值一致。"""
    seed_config_path = Path(__file__).resolve().parents[1] / "config.toml"
    seed_generated_content = tomllib.loads(seed_config_path.read_text(encoding="utf-8"))[
        "agent_runner"
    ]["generated_content"]
    code_defaults = CoreGeneratedContentConfig()
    for target_name in ("issue_from_prd", "draft_pr", "prd_from_issue"):
        seed_target = seed_generated_content[target_name]
        code_target = getattr(code_defaults, target_name)
        assert (seed_target["mode"], seed_target["output"]) == (
            code_target.mode,
            code_target.output,
        ), f"config.toml [{target_name}] 与代码默认值不一致"


def test_settings_and_core_agent_labels_are_identical() -> None:
    """settings + agent 注册表派生的路由标签必须与 Core LabelConfig 一致。"""
    from backend.engines.agent_runner.factory_config_builder import (
        build_label_config_from_settings,
    )

    settings_derived = build_label_config_from_settings(
        AgentRunnerLabelSettings(), dict(BUILTIN_AGENT_SPECS)
    )
    assert settings_derived.agent_labels == CoreLabelConfig().agent_labels


def test_infra_label_config_matches_core_label_config() -> None:
    """github_client.py LabelConfig must stay in sync with core LabelConfig."""
    assert InfraLabelConfig().agent_labels == CoreLabelConfig().agent_labels


def test_every_registered_agent_can_build_run_invocation() -> None:
    """注册表里的每个 agent 都必须声明 run 用途且能构造完整调用（可运行性守卫）。"""
    config = CoreAppConfig()
    for agent_name in resolve_registered_agents(config):
        invocation = build_agent_invocation(
            agent_name, "run", "prompt", Path("/tmp/worktree"), config
        )
        assert invocation.argv[0] == config.agents[agent_name].bin


def test_label_config_includes_supervising() -> None:
    """All label configs must include the supervising label."""
    assert CoreLabelConfig().supervising == "agent/supervising"
    assert AgentRunnerLabelSettings().supervising == "agent/supervising"
    assert InfraLabelConfig().supervising == "agent/supervising"


def test_label_config_includes_waiting() -> None:
    """All label configs must include the waiting label."""
    assert CoreLabelConfig().waiting == "agent/waiting"
    assert AgentRunnerLabelSettings().waiting == "agent/waiting"
    assert InfraLabelConfig().waiting == "agent/waiting"


def test_factory_build_app_config_maps_waiting() -> None:
    """Factory must map the waiting label through to AppConfig."""
    # 断言对象是仓库根 config.toml 的真实取值，故显式 pin 来源、绕开导入期定型的单例。
    app_config = root_config_app_config()
    assert app_config.labels.waiting == "agent/waiting"


def test_label_config_includes_deliberate() -> None:
    """All label configs must include the deliberate label."""
    assert CoreLabelConfig().deliberate == "agent/deliberate"
    assert AgentRunnerLabelSettings().deliberate == "agent/deliberate"
    assert InfraLabelConfig().deliberate == "agent/deliberate"


def _label_config_scalar_field_names() -> list[str]:
    """Scalar (string) field names on the core LabelConfig dataclass."""
    import dataclasses

    return [f.name for f in dataclasses.fields(CoreLabelConfig) if f.name != "agent_labels"]


def test_label_settings_and_infra_label_config_do_not_drift_from_core() -> None:
    """settings 的标签字段必须都落在 core ``LabelConfig``；infra 不得另有副本。

    现有哨兵测试只从 core 字段正向构造 settings，settings 新增而 core 漏加的字段
    会被静默丢弃；infra 曾是手写副本并缺 ``verifier_passed`` / ``prd_auto_merge``。
    """
    import dataclasses

    legacy_agent_route_keys = {"codex", "claude", "kimi"}
    core_field_names = {field.name for field in dataclasses.fields(CoreLabelConfig)}
    settings_only_names = (
        set(AgentRunnerLabelSettings.model_fields) - core_field_names - legacy_agent_route_keys
    )

    assert not settings_only_names, f"settings 标签字段未映射到 core: {settings_only_names}"
    assert InfraLabelConfig is CoreLabelConfig


def test_factory_maps_every_label_config_field() -> None:
    """build_app_config_from_settings must forward every LabelConfig field.

    Reflects over all scalar label fields so a newly-added label can never be
    silently dropped by the pydantic -> dataclass mapping in the factory (the
    regression that left ``deliberate`` overrides ignored).
    """
    from backend.engines.agent_runner.factory import build_app_config_from_settings

    field_names = _label_config_scalar_field_names()
    sentinels = {name: f"sentinel/{name}" for name in field_names}
    settings = AgentRunnerSettings()
    settings.labels = AgentRunnerLabelSettings(**sentinels)  # type: ignore[misc]

    app_config = build_app_config_from_settings(settings)

    for field_name, sentinel in sentinels.items():
        assert (
            getattr(app_config.labels, field_name) == sentinel
        ), f"Factory dropped label '{field_name}' in build_app_config_from_settings"


def test_merge_label_config_preserves_every_overridden_field() -> None:
    """Per-repository label overrides must forward every LabelConfig field."""
    from backend.engines.agent_runner.factory import _merge_label_config

    field_names = _label_config_scalar_field_names()
    overrides = {name: f"override/{name}" for name in field_names}
    override_settings = AgentRunnerLabelSettings(**overrides)

    merged = _merge_label_config(
        CoreLabelConfig(), override_settings, agent_registry=dict(BUILTIN_AGENT_SPECS)
    )

    for field_name, value in overrides.items():
        assert (
            getattr(merged, field_name) == value
        ), f"_merge_label_config dropped overridden label field '{field_name}'"


def test_app_config_has_review_and_supervisor_settings() -> None:
    """AppConfig must aggregate pre-PR review and post-PR supervisor configs."""
    app_config = CoreAppConfig()
    assert isinstance(app_config.pre_pr_review, PrePrReviewConfig)
    assert isinstance(app_config.post_pr_supervisor, PostPrSupervisorConfig)


def test_settings_review_and_supervisor_match_core() -> None:
    """Infrastructure settings must map to core review/supervisor configs."""
    pre_push = AgentRunnerPrePrReviewSettings()
    post_sup = AgentRunnerPostPrSupervisorSettings()
    core_pre = PrePrReviewConfig()
    core_post = PostPrSupervisorConfig()

    assert pre_push.enabled == core_pre.enabled
    assert pre_push.review_agent == core_pre.review_agent
    assert pre_push.allow_same_agent == core_pre.allow_same_agent
    assert pre_push.max_attempts == core_pre.max_attempts
    assert pre_push.timeout_seconds == core_pre.timeout_seconds
    assert pre_push.commit_request_reminder_attempts == core_pre.commit_request_reminder_attempts
    assert list(pre_push.review_prompt_template) == list(core_pre.review_prompt_template)

    assert post_sup.enabled == core_post.enabled
    assert post_sup.supervisor_agent == core_post.supervisor_agent
    assert post_sup.max_repair_attempts == core_post.max_repair_attempts


def test_pre_pr_review_prompt_template_normalizes_string() -> None:
    """Settings layer must coerce a string override into a list."""
    from backend.infrastructure.config.settings import (
        AgentRunnerPrePrReviewSettings,
    )

    settings = AgentRunnerPrePrReviewSettings(review_prompt_template="just one line")
    assert settings.review_prompt_template == ["just one line"]

    settings_empty = AgentRunnerPrePrReviewSettings(review_prompt_template="")
    assert settings_empty.review_prompt_template == []


def test_stall_supervisor_is_enabled_by_default(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """停滞监督出厂默认开启：settings 默认、领域默认、factory 映射三处一致。

    「默认开」是行为变更而非文案：开启后监督器会按周期调用模型，满足条件时
    可能终止停滞的 writer。因此和 ``pre_pr_review.enabled`` 同级钉住，取值同样
    来自空 TOML，不吃宿主机 ``~/.kedacode/config.toml`` 的实际配置。
    """
    from backend.core.shared.models.agent_stall import StallSupervisorConfig
    from backend.engines.agent_runner.factory import (
        build_app_config_from_settings,
        load_fresh_agent_runner_settings,
    )

    empty_config = tmp_path / "config.toml"
    empty_config.write_text("", encoding="utf-8")
    monkeypatch.setenv("KEDACODE_CONFIG", str(empty_config))
    agent_runner_settings = load_fresh_agent_runner_settings()

    assert agent_runner_settings.stall_supervisor.enabled is True
    assert StallSupervisorConfig().enabled is True
    assert CoreAppConfig().stall_supervisor.enabled is True
    assert build_app_config_from_settings(agent_runner_settings).stall_supervisor.enabled is True


def test_factory_build_app_config_maps_supervising(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Factory must map the supervising label through to AppConfig.

    断言的是 settings 模型的代码默认值：装配前把全局配置指向空 TOML，避免本用例
    被宿主机 ``~/.kedacode/config.toml`` 的实际取值改写（那属于机器状态，不是
    factory 映射契约）。
    """
    from backend.engines.agent_runner.factory import (
        build_app_config_from_settings,
        load_fresh_agent_runner_settings,
    )

    empty_config = tmp_path / "config.toml"
    empty_config.write_text("", encoding="utf-8")
    monkeypatch.setenv("KEDACODE_CONFIG", str(empty_config))
    app_config = build_app_config_from_settings(load_fresh_agent_runner_settings())
    assert app_config.labels.supervising == "agent/supervising"
    assert app_config.pre_pr_review.enabled is True
    assert app_config.pre_pr_review.timeout_seconds == 1800
    assert app_config.post_pr_supervisor.enabled is True


def test_deliberation_profiles_reference_registered_agents() -> None:
    """Default deliberation profiles must reference registered agents."""

    deliberation = AgentRunnerDeliberationSettings()
    config = CoreAppConfig()
    registered = set(resolve_registered_agents(config))
    for profile_id, profile in deliberation.profiles.items():
        assert (
            profile.agent in registered
        ), f"Deliberation profile '{profile_id}' references unregistered agent '{profile.agent}'"


def test_app_config_has_deliberation() -> None:
    """AppConfig must expose deliberation config used by iar deliberate."""
    from backend.core.shared.models.agent_deliberation import DeliberationConfig
    from backend.core.shared.models.agent_runner import AppConfig

    app_config = AppConfig()
    assert isinstance(app_config.deliberation, DeliberationConfig)
    profile_ids = {p.profile_id for p in app_config.deliberation.profiles}
    assert profile_ids == {"architect", "skeptic", "implementer"}


def test_default_planner_agent_has_generate_profile() -> None:
    """Default planner agent must build a generate-profile invocation."""
    config = CoreAppConfig()
    default_agent = AgentRunnerSettings().interactive_decision.default_agent
    invocation = build_agent_invocation(
        default_agent, "generate", "test prompt", Path("/tmp/worktree"), config
    )
    assert invocation.argv[0] == default_agent
    assert invocation.read_only is True


def test_planner_command_builders_for_supported_agents() -> None:
    """Every agent that declares a generate profile can build a planner invocation.

    ``opencode`` is deliberately absent: it declares no ``generate`` profile
    because that agent has not declared itself suitable for planner use. The
    ``read_only`` field is a provider/prompt convention; hard read-only guarantees
    are tracked separately by ``read_only_enforced``.
    """
    config = CoreAppConfig()
    for agent_name in (
        "claude",
        "codex",
        "kimi",
        "pi",
        "codebuddy",
        "qoder",
        "mcode",
        "dsh",
    ):
        invocation = build_agent_invocation(
            agent_name, "generate", "test prompt", Path("/tmp/worktree"), config
        )
        # 首个 argv 元素是注册表声明的可执行文件名，未必等于 agent 注册名
        # （例如 qoder 的 bin 是 qodercn）。
        assert invocation.argv[0] == config.agents[agent_name].bin
        assert invocation.read_only is True
    mcode_generate_profile = config.agents["mcode"].profiles["generate"]
    assert mcode_generate_profile.read_only is True
    assert mcode_generate_profile.read_only_enforced is False
    dsh_generate_profile = config.agents["dsh"].profiles["generate"]
    assert dsh_generate_profile.read_only is True
    assert dsh_generate_profile.read_only_enforced is True


def test_unknown_planner_agent_fails_fast() -> None:
    """Unregistered agents must raise ValueError for planner invocation (no silent fallback)."""
    config = CoreAppConfig()
    with pytest.raises(ValueError, match="not registered"):
        build_agent_invocation(
            "unknown-agent", "generate", "test prompt", Path("/tmp/worktree"), config
        )


def test_interactive_decision_settings_have_sane_defaults() -> None:
    """Interactive decision settings should have safe defaults."""
    from backend.infrastructure.config.settings import (
        AgentRunnerInteractiveDecisionSettings,
    )

    ids = AgentRunnerInteractiveDecisionSettings()
    assert ids.enabled is True
    assert ids.default_agent == "claude"
    assert ids.planner_timeout_seconds > 0
    assert ids.allow_execute_yes is True


def test_content_generation_invocations_come_from_registry() -> None:
    """内容生成调用统一走构造器：注册表内 agent 直接构造，注册表外 fail fast。"""
    config = CoreAppConfig()

    claude_invocation = build_agent_invocation(
        "claude", "generate", "prompt", Path("/tmp/worktree"), config
    )
    assert claude_invocation.argv[0] == "claude"
    assert "--dangerously-skip-permissions" in claude_invocation.argv

    codex_invocation = build_agent_invocation(
        "codex", "generate", "prompt", Path("/tmp/worktree"), config
    )
    assert codex_invocation.argv[0] == "codex"
    assert "exec" in codex_invocation.argv

    kimi_invocation = build_agent_invocation(
        "kimi", "generate", "prompt", Path("/tmp/worktree"), config
    )
    assert kimi_invocation.argv[0] == "kimi"

    with pytest.raises(ValueError):
        build_agent_invocation("gpt-unknown", "generate", "prompt", Path("/tmp/worktree"), config)


def test_content_generation_codex_read_only_flag() -> None:
    """codex generate 声明只读（read-only 沙箱），repl 是可写形态。"""
    config = CoreAppConfig()

    read_only_invocation = build_agent_invocation(
        "codex", "generate", "prompt", Path("/tmp/worktree"), config
    )
    assert "read-only" in read_only_invocation.argv
    assert "--ask-for-approval" in read_only_invocation.argv
    assert read_only_invocation.read_only is True

    repl_invocation = build_agent_invocation(
        "codex", "repl", "prompt", Path("/tmp/worktree"), config
    )
    assert "read-only" not in repl_invocation.argv
    assert "--ask-for-approval" not in repl_invocation.argv
    assert repl_invocation.read_only is False


def test_local_iar_toml_can_override_repl_section(tmp_path: Path) -> None:
    """.kedacode.toml's [agent_runner.repl] must be honored by load_agent_runner_local_settings."""
    from backend.infrastructure.config.settings import (
        load_agent_runner_local_settings,
    )

    (tmp_path / ".kedacode.toml").write_text(
        "[agent_runner]\n"
        "[agent_runner.repository]\n"
        'id = "repl-local-test"\n'
        "[agent_runner.repl]\n"
        'default_agent = "codex"\n'
        "agent_timeout_seconds = 30\n"
        "max_context_chars = 8000\n",
        encoding="utf-8",
    )
    settings = load_agent_runner_local_settings(tmp_path)
    assert settings is not None
    assert settings.repl is not None
    assert settings.repl.default_agent == "codex"
    assert settings.repl.agent_timeout_seconds == 30
    assert settings.repl.max_context_chars == 8000


def test_app_config_repl_propagates_from_pydantic_settings() -> None:
    """build_app_config must surface the REPL settings on the frozen AppConfig."""
    from backend.core.shared.models.agent_decision import ReplConfig
    from backend.engines.agent_runner.factory import build_app_config_from_settings

    settings = AgentRunnerSettings()
    settings.repl.default_agent = "kimi"  # type: ignore[misc]
    settings.repl.agent_timeout_seconds = 45  # type: ignore[misc]
    app_config = build_app_config_from_settings(settings)
    assert isinstance(app_config.repl, ReplConfig)
    assert app_config.repl.default_agent == "kimi"
    assert app_config.repl.agent_timeout_seconds == 45


def test_factory_maps_frontend_visual_evidence_settings() -> None:
    """前端视觉证据与审查模式：默认一致，且非默认值能穿过 factory 映射。

    用非默认值（False / 自定义目录）确保 dropped mapping 不会被两侧相同默认
    掩盖，与 ``test_factory_maps_fix_agent_enabled`` 同型。
    """
    from backend.core.shared.models.agent_runner import ValidationConfig
    from backend.engines.agent_runner.factory import build_app_config_from_settings
    from backend.infrastructure.config.settings import AgentRunnerValidationSettings

    assert AgentRunnerValidationSettings().visual_review_mode == "off"
    assert ValidationConfig().visual_review_mode == "off"
    assert AgentRunnerValidationSettings().frontend_visual_evidence_required is True
    assert (
        AgentRunnerValidationSettings().frontend_visual_evidence_required
        == ValidationConfig().frontend_visual_evidence_required
    )
    assert list(AgentRunnerValidationSettings().frontend_paths) == list(
        ValidationConfig().frontend_paths
    )

    settings = AgentRunnerSettings()
    settings.validation = AgentRunnerValidationSettings(
        visual_review_mode="required",
        frontend_visual_evidence_required=False,
        frontend_paths=["web"],
    )
    app_config = build_app_config_from_settings(settings)

    assert app_config.validation.visual_review_mode == "required"
    assert app_config.validation.frontend_visual_evidence_required is False
    assert app_config.validation.frontend_paths == ("web",)


def test_factory_maps_repair_agent_settings() -> None:
    """两段 repair_agent 必须活着走完 settings → factory → domain。

    两侧默认值相同（``"self"``）会掩盖漏掉的 factory 映射，因此这里用非默认值
    断言运行时真正被读的 domain 对象，与 ``test_factory_maps_fix_agent_enabled``
    同型。
    """
    from backend.engines.agent_runner.factory import build_app_config_from_settings

    default_pre = AgentRunnerPrePrReviewSettings()
    default_post = AgentRunnerPostPrSupervisorSettings()
    assert default_pre.repair_agent == PrePrReviewConfig().repair_agent == "self"
    assert default_post.repair_agent == PostPrSupervisorConfig().repair_agent == "self"

    settings = AgentRunnerSettings()
    settings.pre_pr_review = AgentRunnerPrePrReviewSettings(repair_agent="executor")
    settings.post_pr_supervisor = AgentRunnerPostPrSupervisorSettings(repair_agent="claude")
    app_config = build_app_config_from_settings(settings)

    assert app_config.pre_pr_review.repair_agent == "executor"
    assert app_config.post_pr_supervisor.repair_agent == "claude"


def test_root_config_toml_declares_repair_agent() -> None:
    """根 config.toml 必须显式登记两段 repair_agent，运营者才看得到它们。"""
    config_toml_text = (Path(__file__).resolve().parents[1] / "config.toml").read_text(
        encoding="utf-8"
    )

    assert config_toml_text.count("repair_agent") >= 2
    assert "fix_agent_enabled" in config_toml_text


def test_iar_toml_key_table_documents_repair_agent() -> None:
    """逐仓库 .kedacode.toml 的键说明表必须登记两个新键，否则生成的文件里没有注释。"""
    from backend.engines.agent_runner.repository_local import _CONFIG_FIELD_COMMENTS

    assert "pre_pr_review.repair_agent" in _CONFIG_FIELD_COMMENTS
    assert "post_pr_supervisor.repair_agent" in _CONFIG_FIELD_COMMENTS


def test_every_agent_invocation_call_site_passes_config() -> None:
    """守卫测试：``run_agent_with_prompt*`` 的每个调用点都必须传 ``config``。

    漏传会让配置里的 agent 注册表与 profile 覆盖在该阶段被静默忽略（自定义
    agent 只在实现阶段可用）。用 AST 遍历 ``src/backend`` 断言，防止以后新增
    调用点再漏。

    唯一豁免：定义这两个入口的模块内部把调用方传下来的关键字参数原样转发给
    另一入口（``**agent_call_options``），此处无法静态断言；它的所有外部调用点
    仍受本守卫约束。
    """
    import ast

    backend_root = Path(__file__).resolve().parents[1] / "src" / "backend"
    agent_call_names = {"run_agent_with_prompt", "run_agent_with_prompt_resilient"}
    offenders: list[str] = []
    inspected_call_count = 0

    for source_path in sorted(backend_root.rglob("*.py")):
        module_tree = ast.parse(source_path.read_text(encoding="utf-8"))
        # 只有"定义这两个入口"的模块允许在它们之间做关键字参数透传。
        owns_agent_entry_points = any(
            isinstance(definition_node, ast.FunctionDef)
            and definition_node.name in agent_call_names
            for definition_node in ast.walk(module_tree)
        )
        for call_node in ast.walk(module_tree):
            if not isinstance(call_node, ast.Call):
                continue
            if not isinstance(call_node.func, ast.Name):
                continue
            if call_node.func.id not in agent_call_names:
                continue
            inspected_call_count += 1
            if any(keyword.arg == "config" for keyword in call_node.keywords):
                continue
            forwards_kwargs_bag = any(keyword.arg is None for keyword in call_node.keywords)
            if forwards_kwargs_bag and owns_agent_entry_points:
                continue
            offenders.append(f"{source_path}:{call_node.lineno}")

    assert (
        inspected_call_count > 0
    ), "AST guard found no run_agent_with_prompt* call sites; it would pass vacuously."
    assert offenders == [], "run_agent_with_prompt* call sites missing config=: " + ", ".join(
        offenders
    )
