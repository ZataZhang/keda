"""配置文件 - 使用 pydantic-settings 集中管理所有配置。

支持三层配置源（优先级从高到低）：
1. 环境变量 / .env / .env.local
2. config.toml（非敏感配置）
3. 代码中的默认值
"""

import logging
import os
from pathlib import Path
from typing import Any
from urllib.parse import quote_plus

from pydantic import (
    Field,
    SecretStr,
    field_validator,
    model_validator,
)
from pydantic_settings import (
    BaseSettings,
    PydanticBaseSettingsSource,
    SettingsConfigDict,
)


from backend.infrastructure.config.agent_runner_settings import (
    AgentRunnerAgentSettings,
    AgentRunnerAutopilotSettings,
    AgentRunnerBacklogSettings,
    AgentRunnerPrdSettings,
    AgentRunnerConsoleSettings,
    AgentRunnerDaemonSettings,
    AgentRunnerDeliberationSettings,
    AgentRunnerEvaluationSettings,
    AgentRunnerGeneratedContentSettings,
    AgentRunnerGeneratedContentTargetSettings,
    AgentRunnerGitSettings,
    AgentRunnerHostedSettings,
    AgentRunnerInteractiveDecisionSettings,
    AgentRunnerLabelSettings,
    AgentRunnerLifecycleAgentsSettings,
    AgentRunnerLifecyclePresetsSettings,
    AgentRunnerLocalSettings,
    AgentRunnerMemorySettings,
    AgentRunnerPostPrSupervisorSettings,
    AgentRunnerPrePrReviewSettings,
    AgentRunnerPresetSettings,
    AgentRunnerPromptSettings,
    AgentRunnerReplSettings,
    AgentRunnerRepositoryMetadataSettings,
    AgentRunnerRepositorySettings,
    AgentRunnerRunnerSettings,
    AgentRunnerSafetySettings,
    AgentRunnerStallSupervisorSettings,
    AgentRunnerValidationSettings,
    AgentRunnerWorktreeSettings,
    AgentSessionSettings,
    load_agent_runner_local_settings,
)
from backend.infrastructure.config.gitea_settings import (
    GiteaInstanceSettings,
    validate_unique_gitea_hosts,
)
from backend.infrastructure.config.coordinated_merge_settings import (
    CoordinatedMergeAuthoritySettings,
)

# 冗余别名（``X as X``）是 PEP 484 的显式再导出手法：这些名字迁到了
# agent_runner_settings / settings_sources，但仍有消费者按
# ``backend.infrastructure.config.settings.X`` 取用，故按原路径再导出。
#
# 迁出后**已无消费者走 settings. 路径**的名字刻意不在此列，例如
# ``_load_toml_section_data`` / ``_load_registry_toml_section_data`` /
# ``resolve_config_toml_path`` / ``_default_runner_command``。保留这类死别名
# 会让 ``patch("...config.settings.X")`` 变成静默 no-op（真正的解析发生在
# settings_sources / agent_runner_settings 的命名空间里），而 AttributeError
# 至少是响亮的。替换它们请直接打实现所在模块。
from backend.infrastructure.config.agent_runner_settings import (
    AgentRunnerAgentCapacityRulesSettings as AgentRunnerAgentCapacityRulesSettings,
    AgentRunnerAgentProfileSettings as AgentRunnerAgentProfileSettings,
    AgentRunnerDeliberationProfileSettings as AgentRunnerDeliberationProfileSettings,
)

from backend.infrastructure.config.settings_sources import (
    _PROJECT_ROOT_PATH,
    _NestedTomlSectionSource,
    _RegistryRepositoriesSource,
    _TomlSectionSource,
    _env_toml_init_sources,
)

from backend.infrastructure.config.settings_sources import (
    resolve_project_root_path as resolve_project_root_path,
    resolve_registry_config_toml_path as resolve_registry_config_toml_path,
)


#: 日志保留天数默认值：与既有硬编码保持一致，未配置时行为不变。
_DEFAULT_LOG_RETENTION_DAYS = 14

_logger = logging.getLogger(__name__)
#: 同一进程里重复构造设置对象（每个仓库一次、每个命令一次）时只提示一次退役键，
#: 否则启动日志会被同一条弃用警告刷屏。
_retired_max_issues_warned = False


class DatabaseSettings(BaseSettings):
    """数据库连接配置（非敏感部分）。"""

    model_config = SettingsConfigDict(env_prefix="DB_")

    backend: str = "postgresql"
    host: str = "localhost"
    port: int = 5432
    name: str = "app_database"
    driver: str = "psycopg2"

    @classmethod
    def settings_customise_sources(
        cls,
        settings_cls: type[BaseSettings],
        init_settings: PydanticBaseSettingsSource,
        env_settings: PydanticBaseSettingsSource,
        dotenv_settings: PydanticBaseSettingsSource,  # noqa: ARG003
        file_secret_settings: PydanticBaseSettingsSource,  # noqa: ARG003
    ) -> tuple[PydanticBaseSettingsSource, ...]:
        """声明配置来源优先级：环境变量 > config.toml 的 ``[database]`` 段 > 初始化参数。

        Args:
            settings_cls: 正在加载配置的设置类。
            init_settings: 调用方显式传入的初始化值。
            env_settings: 当前进程的环境变量值。
            dotenv_settings: ``.env`` 文件中的值；该配置段不使用此来源。
            file_secret_settings: 密钥文件中的值；该配置段不使用此来源。

        Returns:
            按优先级排列的环境变量、TOML 与初始化配置来源。
        """
        return _env_toml_init_sources(settings_cls, "database", env_settings, init_settings)


class ChatModelSettings(BaseSettings):
    """默认聊天模型配置。"""

    model_config = SettingsConfigDict(env_prefix="CHAT_MODEL_")

    name: str = "gpt-4"
    provider: str = "openai"
    temperature: float = 0.2

    @classmethod
    def settings_customise_sources(
        cls,
        settings_cls: type[BaseSettings],
        init_settings: PydanticBaseSettingsSource,
        env_settings: PydanticBaseSettingsSource,
        dotenv_settings: PydanticBaseSettingsSource,  # noqa: ARG003
        file_secret_settings: PydanticBaseSettingsSource,  # noqa: ARG003
    ) -> tuple[PydanticBaseSettingsSource, ...]:
        """声明配置来源优先级：环境变量 > config.toml 的 ``[chat_model]`` 段 > 初始化参数。

        Args:
            settings_cls: 正在加载配置的设置类。
            init_settings: 调用方显式传入的初始化值。
            env_settings: 当前进程的环境变量值。
            dotenv_settings: ``.env`` 文件中的值；该配置段不使用此来源。
            file_secret_settings: 密钥文件中的值；该配置段不使用此来源。

        Returns:
            按优先级排列的环境变量、TOML 与初始化配置来源。
        """
        return _env_toml_init_sources(settings_cls, "chat_model", env_settings, init_settings)


class MinioSettings(BaseSettings):
    """MinIO 对象存储配置（非敏感部分）。"""

    model_config = SettingsConfigDict(env_prefix="MINIO_")

    endpoint: str = "localhost:9000"
    secure: bool = False
    bucket_raw_documents: str = "default-bucket"

    @classmethod
    def settings_customise_sources(
        cls,
        settings_cls: type[BaseSettings],
        init_settings: PydanticBaseSettingsSource,
        env_settings: PydanticBaseSettingsSource,
        dotenv_settings: PydanticBaseSettingsSource,  # noqa: ARG003
        file_secret_settings: PydanticBaseSettingsSource,  # noqa: ARG003
    ) -> tuple[PydanticBaseSettingsSource, ...]:
        """声明配置来源优先级：环境变量 > config.toml 的 ``[minio]`` 段 > 初始化参数。

        Args:
            settings_cls: 正在加载配置的设置类。
            init_settings: 调用方显式传入的初始化值。
            env_settings: 当前进程的环境变量值。
            dotenv_settings: ``.env`` 文件中的值；该配置段不使用此来源。
            file_secret_settings: 密钥文件中的值；该配置段不使用此来源。

        Returns:
            按优先级排列的环境变量、TOML 与初始化配置来源。
        """
        return _env_toml_init_sources(settings_cls, "minio", env_settings, init_settings)


class QdrantSettings(BaseSettings):
    """Qdrant 向量数据库配置。"""

    model_config = SettingsConfigDict(env_prefix="QDRANT_")

    host: str = "localhost"
    port: int = 6333
    collection_name: str = "default_collection"

    @classmethod
    def settings_customise_sources(
        cls,
        settings_cls: type[BaseSettings],
        init_settings: PydanticBaseSettingsSource,
        env_settings: PydanticBaseSettingsSource,
        dotenv_settings: PydanticBaseSettingsSource,  # noqa: ARG003
        file_secret_settings: PydanticBaseSettingsSource,  # noqa: ARG003
    ) -> tuple[PydanticBaseSettingsSource, ...]:
        """声明配置来源优先级：环境变量 > config.toml 的 ``[qdrant]`` 段 > 初始化参数。

        Args:
            settings_cls: 正在加载配置的设置类。
            init_settings: 调用方显式传入的初始化值。
            env_settings: 当前进程的环境变量值。
            dotenv_settings: ``.env`` 文件中的值；该配置段不使用此来源。
            file_secret_settings: 密钥文件中的值；该配置段不使用此来源。

        Returns:
            按优先级排列的环境变量、TOML 与初始化配置来源。
        """
        return _env_toml_init_sources(settings_cls, "qdrant", env_settings, init_settings)


class EmbeddingSettings(BaseSettings):
    """Embedding 模型配置。"""

    model_config = SettingsConfigDict(env_prefix="EMBEDDING_")

    model: str = "sentence-transformers/all-MiniLM-L6-v2"
    dim: int = 384
    offline_mode: bool = True
    model_dir: str = "resources/models"

    @classmethod
    def settings_customise_sources(
        cls,
        settings_cls: type[BaseSettings],
        init_settings: PydanticBaseSettingsSource,
        env_settings: PydanticBaseSettingsSource,
        dotenv_settings: PydanticBaseSettingsSource,  # noqa: ARG003
        file_secret_settings: PydanticBaseSettingsSource,  # noqa: ARG003
    ) -> tuple[PydanticBaseSettingsSource, ...]:
        """声明配置来源优先级：环境变量 > config.toml 的 ``[embedding]`` 段 > 初始化参数。

        Args:
            settings_cls: 正在加载配置的设置类。
            init_settings: 调用方显式传入的初始化值。
            env_settings: 当前进程的环境变量值。
            dotenv_settings: ``.env`` 文件中的值；该配置段不使用此来源。
            file_secret_settings: 密钥文件中的值；该配置段不使用此来源。

        Returns:
            按优先级排列的环境变量、TOML 与初始化配置来源。
        """
        return _env_toml_init_sources(settings_cls, "embedding", env_settings, init_settings)


class ChunkingSettings(BaseSettings):
    """文档分块配置。"""

    model_config = SettingsConfigDict(env_prefix="CHUNK_")

    size: int = 512
    overlap: int = 50

    @classmethod
    def settings_customise_sources(
        cls,
        settings_cls: type[BaseSettings],
        init_settings: PydanticBaseSettingsSource,
        env_settings: PydanticBaseSettingsSource,
        dotenv_settings: PydanticBaseSettingsSource,  # noqa: ARG003
        file_secret_settings: PydanticBaseSettingsSource,  # noqa: ARG003
    ) -> tuple[PydanticBaseSettingsSource, ...]:
        """声明配置来源优先级：环境变量 > config.toml 的 ``[chunking]`` 段 > 初始化参数。

        Args:
            settings_cls: 正在加载配置的设置类。
            init_settings: 调用方显式传入的初始化值。
            env_settings: 当前进程的环境变量值。
            dotenv_settings: ``.env`` 文件中的值；该配置段不使用此来源。
            file_secret_settings: 密钥文件中的值；该配置段不使用此来源。

        Returns:
            按优先级排列的环境变量、TOML 与初始化配置来源。
        """
        return _env_toml_init_sources(settings_cls, "chunking", env_settings, init_settings)


class TimeoutSettings(BaseSettings):
    """超时配置（秒）。"""

    model_config = SettingsConfigDict(env_prefix="TIMEOUT_")

    embedding_model_load_seconds: int = 300
    ingestion_document_seconds: int = 600
    ingestion_job_seconds: int = 7200
    minio_seconds: int = 60

    @classmethod
    def settings_customise_sources(
        cls,
        settings_cls: type[BaseSettings],
        init_settings: PydanticBaseSettingsSource,
        env_settings: PydanticBaseSettingsSource,
        dotenv_settings: PydanticBaseSettingsSource,  # noqa: ARG003
        file_secret_settings: PydanticBaseSettingsSource,  # noqa: ARG003
    ) -> tuple[PydanticBaseSettingsSource, ...]:
        """声明配置来源优先级：环境变量 > config.toml 的 ``[timeouts]`` 段 > 初始化参数。

        Args:
            settings_cls: 正在加载配置的设置类。
            init_settings: 调用方显式传入的初始化值。
            env_settings: 当前进程的环境变量值。
            dotenv_settings: ``.env`` 文件中的值；该配置段不使用此来源。
            file_secret_settings: 密钥文件中的值；该配置段不使用此来源。

        Returns:
            按优先级排列的环境变量、TOML 与初始化配置来源。
        """
        return _env_toml_init_sources(settings_cls, "timeouts", env_settings, init_settings)


class AgentRunnerSettings(BaseSettings):
    """Agent Runner configuration."""

    model_config = SettingsConfigDict(env_prefix="AGENT_RUNNER_")

    default_agent: str = "auto"
    labels: AgentRunnerLabelSettings = Field(default_factory=AgentRunnerLabelSettings)
    git: AgentRunnerGitSettings = Field(default_factory=AgentRunnerGitSettings)
    worktree: AgentRunnerWorktreeSettings = Field(default_factory=AgentRunnerWorktreeSettings)
    runner: AgentRunnerRunnerSettings = Field(default_factory=AgentRunnerRunnerSettings)
    memory: AgentRunnerMemorySettings = Field(default_factory=AgentRunnerMemorySettings)
    safety: AgentRunnerSafetySettings = Field(default_factory=AgentRunnerSafetySettings)
    autopilot: AgentRunnerAutopilotSettings = Field(default_factory=AgentRunnerAutopilotSettings)
    prd: AgentRunnerPrdSettings = Field(default_factory=AgentRunnerPrdSettings)
    backlog: AgentRunnerBacklogSettings = Field(default_factory=AgentRunnerBacklogSettings)
    validation: AgentRunnerValidationSettings = Field(default_factory=AgentRunnerValidationSettings)
    console: AgentRunnerConsoleSettings = Field(default_factory=AgentRunnerConsoleSettings)
    hosted: AgentRunnerHostedSettings = Field(default_factory=AgentRunnerHostedSettings)
    # 模型评测（multi-judge）：评审预设引用现有 provider/模型与环境密钥名。
    evaluation: AgentRunnerEvaluationSettings = Field(default_factory=AgentRunnerEvaluationSettings)
    daemon: AgentRunnerDaemonSettings = Field(default_factory=AgentRunnerDaemonSettings)
    prompts: AgentRunnerPromptSettings = Field(default_factory=AgentRunnerPromptSettings)
    pre_pr_review: AgentRunnerPrePrReviewSettings = Field(
        default_factory=AgentRunnerPrePrReviewSettings
    )
    post_pr_supervisor: AgentRunnerPostPrSupervisorSettings = Field(
        default_factory=AgentRunnerPostPrSupervisorSettings
    )
    deliberation: AgentRunnerDeliberationSettings = Field(
        default_factory=AgentRunnerDeliberationSettings
    )
    generated_content: AgentRunnerGeneratedContentSettings = Field(
        default_factory=AgentRunnerGeneratedContentSettings
    )
    interactive_decision: AgentRunnerInteractiveDecisionSettings = Field(
        default_factory=AgentRunnerInteractiveDecisionSettings
    )
    repl: AgentRunnerReplSettings = Field(default_factory=AgentRunnerReplSettings)
    # 裸 ``kc`` 原生执行器入口与按需项目预览（顶层 ``[agent_session]`` 段）。
    # 与 ``repl``（旧 Keda REPL）分开：两种交互形态的风险面不同，见模型 docstring。
    session: AgentSessionSettings = Field(default_factory=AgentSessionSettings)
    # 活跃 attempt 的停滞监督（``[agent_runner.stall_supervisor]``），默认开启。
    stall_supervisor: AgentRunnerStallSupervisorSettings = Field(
        default_factory=AgentRunnerStallSupervisorSettings
    )
    # 生命周期 Agent 矩阵（九键）：把"阶段 -> agent"从散落配置段收敛到一张表。
    # 未声明的键继续回落到既有散落配置键与内置默认（零配置行为不变）。
    lifecycle_agents: AgentRunnerLifecycleAgentsSettings = Field(
        default_factory=AgentRunnerLifecycleAgentsSettings
    )
    # 命名模型预设：[agent_runner.presets.<name>]，声明 (agent, model, effort)。
    # 完全可选；绑定层见 lifecycle_presets。
    presets: dict[str, AgentRunnerPresetSettings] = Field(default_factory=dict)
    # 阶段 -> 预设 绑定（九键闭集）：绑定的阶段由预设整体决定 agent 与模型。
    # 完全可选；未绑定阶段行为与今天逐字节一致。
    lifecycle_presets: AgentRunnerLifecyclePresetsSettings = Field(
        default_factory=AgentRunnerLifecyclePresetsSettings
    )
    # Gitea 凭据路由只由运行机器的全局配置声明；仓库本地设置会拒绝同名字段。
    gitea_instances: list[GiteaInstanceSettings] = Field(default_factory=list)
    # 只接受机器级配置；仓库内的配置不能指定协调写入端。
    coordinated_merge_authority: CoordinatedMergeAuthoritySettings = Field(
        default_factory=CoordinatedMergeAuthoritySettings
    )
    repositories: dict[str, AgentRunnerRepositorySettings] = Field(default_factory=dict)
    # agent 声明式注册表的配置覆盖层：[agent_runner.agents.<name>] 段。
    # 内置默认在 core.shared.models.agent_spec.BUILTIN_AGENT_SPECS；
    # 此处只存显式声明，逐字段覆盖内置值（见 factory_config_builder）。
    agents: dict[str, AgentRunnerAgentSettings] = Field(default_factory=dict)

    @field_validator("gitea_instances")
    @classmethod
    def _validate_unique_gitea_hosts(
        cls,
        instances: list[GiteaInstanceSettings],
    ) -> list[GiteaInstanceSettings]:
        """确保同一主机只登记一个 Gitea 实例。"""
        return validate_unique_gitea_hosts(instances)

    @model_validator(mode="before")
    @classmethod
    def _drop_retired_max_issues(cls, raw_settings: Any) -> Any:
        """读到已退役的 ``max_issues`` 时告警并丢弃，不让它参与任何计算。

        并行上限只看 ``runner.max_concurrent_issues``（及 Backlog 页面设置与
        ``kc daemon run --concurrency``）。旧值不并入：并行数为 1 时它只是"同一轮
        串行跑几个"，并入会让升级后的仓库突然并行多跑。
        """
        if not isinstance(raw_settings, dict):
            return raw_settings
        runner_section = raw_settings.get("runner")
        has_runner_key = isinstance(runner_section, dict) and "max_issues" in runner_section
        if not has_runner_key and "max_issues" not in raw_settings:
            return raw_settings
        cleaned_settings = {
            key: value for key, value in raw_settings.items() if key != "max_issues"
        }
        if has_runner_key:
            cleaned_settings["runner"] = {
                key: value for key, value in runner_section.items() if key != "max_issues"
            }
        global _retired_max_issues_warned
        if not _retired_max_issues_warned:
            _retired_max_issues_warned = True
            _logger.warning(
                "[agent_runner.runner] max_issues 已退役，不再参与任何计算：并行上限只看 "
                "max_concurrent_issues；kc run 的批量请改用命令行 --max-issues。"
                "运行 kc config migrate 可删除该行。"
            )
        return cleaned_settings

    @model_validator(mode="after")
    def _warn_reclaim_ttl_not_above_agent_timeout(self) -> "AgentRunnerSettings":
        """claim 老化阈值不大于 agent 超时会把仍在正常运行的 attempt 误回收，仅告警不拒载。"""
        reclaim_ttl_seconds = self.daemon.reclaim_ttl_seconds
        agent_timeout_seconds = self.runner.timeout_seconds
        if self.daemon.reconcile_stale_attempts and reclaim_ttl_seconds <= agent_timeout_seconds:
            _logger.warning(
                "daemon.reclaim_ttl_seconds=%d 不大于 runner.timeout_seconds=%d：运行时间超过 TTL "
                "的 attempt 会被对账按 ttl_expired 误回收，请把 TTL 调到超时之上。",
                reclaim_ttl_seconds,
                agent_timeout_seconds,
            )
        return self

    @classmethod
    def settings_customise_sources(
        cls,
        settings_cls: type[BaseSettings],
        init_settings: PydanticBaseSettingsSource,
        env_settings: PydanticBaseSettingsSource,
        dotenv_settings: PydanticBaseSettingsSource,  # noqa: ARG003
        file_secret_settings: PydanticBaseSettingsSource,  # noqa: ARG003
    ) -> tuple[PydanticBaseSettingsSource, ...]:
        """声明 agent runner 配置的来源优先级。

        环境变量 > registry 仓库表 > ``[agent_runner]`` 段 > ``[agent_session]`` 段 > 初始化参数。

        Args:
            settings_cls: 正在加载配置的设置类。
            init_settings: 调用方显式传入的初始化值。
            env_settings: 当前进程的环境变量值。
            dotenv_settings: ``.env`` 文件中的值；该配置段不使用此来源。
            file_secret_settings: 密钥文件中的值；该配置段不使用此来源。

        Returns:
            按优先级排列的环境变量、registry、TOML 与初始化配置来源。
        """
        toml_source = _TomlSectionSource(
            settings_cls,
            "agent_runner",
            excluded_field_names=frozenset({"repositories"}),
        )
        session_toml_source = _NestedTomlSectionSource(
            settings_cls,
            "agent_session",
            "session",
        )
        return (
            env_settings,
            _RegistryRepositoriesSource(settings_cls),
            toml_source,
            session_toml_source,
            init_settings,
        )


class PreviewSettings(BaseSettings):
    """Preview deployment configuration (non-sensitive structure only)."""

    model_config = SettingsConfigDict(env_prefix="PREVIEW_")

    enabled: bool = False
    base_domain: str = "preview.example.com"
    project_slug: str = "keda"
    app_dir_root: str = "/opt/preview"
    registry_host: str = "ghcr.io"
    registry_namespace: str = ""
    traefik_network: str = "traefik"
    url_scheme: str = "https"
    subdomain_template: str = "pr-{pr_number}.{base_domain}"
    compose_template: str = "{project_slug}-pr-{pr_number}"

    @classmethod
    def settings_customise_sources(
        cls,
        settings_cls: type[BaseSettings],
        init_settings: PydanticBaseSettingsSource,
        env_settings: PydanticBaseSettingsSource,
        dotenv_settings: PydanticBaseSettingsSource,  # noqa: ARG003
        file_secret_settings: PydanticBaseSettingsSource,  # noqa: ARG003
    ) -> tuple[PydanticBaseSettingsSource, ...]:
        """声明配置来源优先级：环境变量 > config.toml 的 ``[preview]`` 段 > 初始化参数。

        Args:
            settings_cls: 正在加载配置的设置类。
            init_settings: 调用方显式传入的初始化值。
            env_settings: 当前进程的环境变量值。
            dotenv_settings: ``.env`` 文件中的值；该配置段不使用此来源。
            file_secret_settings: 密钥文件中的值；该配置段不使用此来源。

        Returns:
            按优先级排列的环境变量、TOML 与初始化配置来源。
        """
        return _env_toml_init_sources(settings_cls, "preview", env_settings, init_settings)


class AppSettings(BaseSettings):
    """应用主配置 - 聚合所有子配置。"""

    model_config = SettingsConfigDict(
        env_file=(_PROJECT_ROOT_PATH / ".env", _PROJECT_ROOT_PATH / ".env.local"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_name: str = Field(default="app", validation_alias="NAME")
    log_level: str = Field(default="INFO")

    postgres_user: str = ""
    postgres_password: SecretStr = SecretStr("")
    database_url: str = ""
    minio_access_key: str = Field(default="minioadmin")
    minio_secret_key: SecretStr = SecretStr("minioadmin")
    minio_root_user: str = ""
    minio_root_password: SecretStr = SecretStr("")

    database: DatabaseSettings = Field(default_factory=DatabaseSettings)
    chat_model: ChatModelSettings = Field(default_factory=ChatModelSettings)
    minio: MinioSettings = Field(default_factory=MinioSettings)
    qdrant: QdrantSettings = Field(default_factory=QdrantSettings)
    embedding: EmbeddingSettings = Field(default_factory=EmbeddingSettings)
    chunking: ChunkingSettings = Field(default_factory=ChunkingSettings)
    timeouts: TimeoutSettings = Field(default_factory=TimeoutSettings)
    agent_runner: AgentRunnerSettings = Field(default_factory=AgentRunnerSettings)
    preview: PreviewSettings = Field(default_factory=PreviewSettings)

    base_dir: Path = _PROJECT_ROOT_PATH
    log_dir: Path = Field(default_factory=lambda: _PROJECT_ROOT_PATH / "logs")
    log_file: Path = Field(default_factory=lambda: _PROJECT_ROOT_PATH / "logs" / "app.log")
    log_retention_days: int = Field(default=_DEFAULT_LOG_RETENTION_DAYS)

    @field_validator("log_retention_days", mode="before")
    @classmethod
    def _fallback_unparsable_retention(cls, raw_retention_days: object) -> object:
        """把无法解析的保留天数交回默认值：日志配置的手误不该让进程起不来。"""
        if isinstance(raw_retention_days, int) and not isinstance(raw_retention_days, bool):
            return raw_retention_days
        try:
            return int(str(raw_retention_days).strip())
        except (TypeError, ValueError):
            return _DEFAULT_LOG_RETENTION_DAYS

    @field_validator("log_retention_days")
    @classmethod
    def _fallback_invalid_retention(cls, retention_days: int) -> int:
        """把非正数的保留天数回退到默认值，避免一次写错就清空全部历史日志。"""
        return retention_days if retention_days > 0 else _DEFAULT_LOG_RETENTION_DAYS

    @property
    def resolved_database_url(self) -> str:
        """解析最终 DATABASE_URL：env var > TOML + credentials > default。"""
        if self.database_url and self.database_url.strip():
            return self.database_url.strip()

        db_config: DatabaseSettings = self.database
        encoded_user: str = quote_plus(self.postgres_user) if self.postgres_user else ""
        raw_password: str = self.postgres_password.get_secret_value()
        encoded_password: str = quote_plus(raw_password) if raw_password else ""

        credentials_part: str = ""
        if encoded_user or encoded_password:
            credentials_part = f"{encoded_user}:{encoded_password}"

        netloc: str = f"{credentials_part}@{db_config.host}" if credentials_part else db_config.host

        resolved_url: str = (
            f"{db_config.backend}+{db_config.driver}://{netloc}:{db_config.port}/{db_config.name}"
        )
        return resolved_url

    @property
    def resolved_minio_access_key(self) -> str:
        """解析 MinIO access key。"""
        if self.minio_access_key != "minioadmin":
            return self.minio_access_key
        return self.minio_root_user or "minioadmin"

    @property
    def resolved_minio_secret_key(self) -> str:
        """解析 MinIO secret key。"""
        secret_value: str = self.minio_secret_key.get_secret_value()
        if secret_value != "minioadmin":
            return secret_value
        root_password: str = self.minio_root_password.get_secret_value()
        return root_password or "minioadmin"

    def ensure_log_directory(self) -> None:
        """确保日志目录存在。"""
        self.log_dir.mkdir(parents=True, exist_ok=True)

    @classmethod
    def settings_customise_sources(
        cls,
        settings_cls: type[BaseSettings],
        init_settings: PydanticBaseSettingsSource,
        env_settings: PydanticBaseSettingsSource,
        dotenv_settings: PydanticBaseSettingsSource,
        file_secret_settings: PydanticBaseSettingsSource,  # noqa: ARG003
    ) -> tuple[PydanticBaseSettingsSource, ...]:
        """声明配置来源优先级：环境变量 > ``.env`` > config.toml 的 ``[app]`` 段 > 初始化参数。

        Args:
            settings_cls: 正在加载配置的设置类。
            init_settings: 调用方显式传入的初始化值。
            env_settings: 当前进程的环境变量值。
            dotenv_settings: ``.env`` 文件中的值。
            file_secret_settings: 密钥文件中的值；应用配置不使用此来源。

        Returns:
            按优先级排列的环境变量、``.env``、TOML 与初始化配置来源。
        """
        toml_source: _TomlSectionSource = _TomlSectionSource(settings_cls, "app")
        return (
            env_settings,
            dotenv_settings,
            toml_source,
            init_settings,
        )


def _ensure_no_proxy_for_local_services() -> None:
    """确保本地服务（localhost/127.0.0.1）不经过系统 HTTP 代理。"""
    existing_no_proxy: str = os.getenv("NO_PROXY", "")
    local_hosts: set[str] = {"localhost", "127.0.0.1", "::1"}
    current_entries: set[str] = {
        entry.strip() for entry in existing_no_proxy.split(",") if entry.strip()
    }
    missing_entries: set[str] = local_hosts - current_entries

    if missing_entries:
        updated_no_proxy: str = ",".join(current_entries | local_hosts)
        os.environ["NO_PROXY"] = updated_no_proxy
        os.environ["no_proxy"] = updated_no_proxy


config: AppSettings = AppSettings()
config.ensure_log_directory()
_ensure_no_proxy_for_local_services()

__all__ = [
    "AgentRunnerAutopilotSettings",
    "AgentRunnerBacklogSettings",
    "AgentRunnerPrdSettings",
    "AgentRunnerLocalSettings",
    "AgentRunnerRepositoryMetadataSettings",
    "AgentRunnerConsoleSettings",
    "AgentRunnerDaemonSettings",
    "AgentRunnerHostedSettings",
    "AgentRunnerGeneratedContentSettings",
    "AgentRunnerGeneratedContentTargetSettings",
    "AgentRunnerGitSettings",
    "AgentRunnerLabelSettings",
    "AgentRunnerPromptSettings",
    "AgentRunnerReplSettings",
    "AgentRunnerLifecycleAgentsSettings",
    "AgentRunnerLifecyclePresetsSettings",
    "AgentRunnerPresetSettings",
    "AgentRunnerRepositorySettings",
    "AgentRunnerRunnerSettings",
    "AgentRunnerSafetySettings",
    "AgentRunnerSettings",
    "AppSettings",
    "ChatModelSettings",
    "ChunkingSettings",
    "DatabaseSettings",
    "EmbeddingSettings",
    "MinioSettings",
    "PreviewSettings",
    "QdrantSettings",
    "TimeoutSettings",
    "config",
    "load_agent_runner_local_settings",
]
