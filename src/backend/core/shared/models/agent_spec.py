"""agent 调用的声明式领域模型。

一个 agent 的全部调用差异（可执行文件、认证/skills 路径、各用途的
argv 片段、提示词投递方式、输出协议）都沉淀为纯数据
：class:`AgentSpec`，由 ``[agent_runner.agents.<name>]`` 配置段或
内置默认 ：data:`BUILTIN_AGENT_SPECS` 提供。

本模块是 agent 注册表的**唯一**代码内默认来源；配置层
（pydantic settings）、工厂映射与各构造点都从这里派生，
禁止再写死 agent 名。

`argv` 组装语义见 :mod:`backend.core.use_cases.agent_invocation`：
``[bin] + args(占位符替换) + resume_args(若有) + expanders + tail_args``，再按
``prompt_delivery`` 决定提示词落在 argv 尾部、指定 flag 后还是 stdin。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

# ---------------------------------------------------------------------------
# 输出协议 id（叶子常量：interfaces 与 models 都从这里取，避免循环导入）
# ---------------------------------------------------------------------------

PLAIN_PROTOCOL_ID = "plain"
"""通用文本协议 id：逐行中继 stdout，不做任何结构化渲染。"""

CLAUDE_STREAM_JSON_PROTOCOL_ID = "claude-stream-json"
"""Claude ``stream-json`` 事件流渲染协议 id。"""

PI_JSON_LINES_PROTOCOL_ID = "pi-json-lines"
"""pi JSON Lines 事件流渲染协议 id。"""

CODEX_JSON_LINES_PROTOCOL_ID = "codex-json-lines"
"""Codex ``exec --json`` 事件流渲染协议 id。"""

OPENCODE_JSON_LINES_PROTOCOL_ID = "opencode-json-lines"
"""OpenCode ``run --format json`` 事件流渲染协议 id。"""

MCODE_JSON_LINES_PROTOCOL_ID = "mcode-json-lines"
"""MiniMax Code ``exec --output-format stream-json`` 事件流渲染协议 id。"""

DSH_JSON_LINES_PROTOCOL_ID = "dsh-json-lines"
"""DeepSeek Harness ``--profile headless --json`` 事件流渲染协议 id。"""

# ---------------------------------------------------------------------------
# 提示词投递方式与用途 profile 的闭集
# ---------------------------------------------------------------------------

PROMPT_DELIVERY_ARGV_TAIL = "argv_tail"
"""提示词作为一个整体追加到 argv 尾部。"""

PROMPT_DELIVERY_FLAG = "flag"
"""提示词跟在 ``prompt_flag`` 指定的参数之后（如 kimi 的 ``--prompt``）。"""

PROMPT_DELIVERY_STDIN = "stdin"
"""提示词不进 argv，由执行层写入子进程 stdin。"""

PROMPT_DELIVERY_NONE = "none"
"""提示词完全不投递。

只服务于 :data:`INTERACTIVE_PROFILE_ID`：有些 provider 的交互界面没有任何已核实的
启动指引入口（既不认位置参数，也没有追加 system prompt 的 flag），此时 KC 直接空手
启动原生 TUI，bootstrap 只靠已安装的 operator skill 生效。非交互用途禁止声明本值——
那等于悄悄丢掉提示词。
"""

PROMPT_DELIVERIES: tuple[str, ...] = (
    PROMPT_DELIVERY_ARGV_TAIL,
    PROMPT_DELIVERY_FLAG,
    PROMPT_DELIVERY_STDIN,
    PROMPT_DELIVERY_NONE,
)

NON_INTERACTIVE_PROMPT_DELIVERIES: tuple[str, ...] = (
    PROMPT_DELIVERY_ARGV_TAIL,
    PROMPT_DELIVERY_FLAG,
    PROMPT_DELIVERY_STDIN,
)
"""非交互用途可用的投递方式闭集。

``PROMPT_DELIVERY_NONE`` 被排除在外：交互入口"没有可核实的 bootstrap 通道"是诚实
结论，而非交互调用把提示词丢掉则会让 agent 收到一条空命令并安静地什么也不做。
"""

INTERACTIVE_PROMPT_DELIVERIES: tuple[str, ...] = (
    PROMPT_DELIVERY_ARGV_TAIL,
    PROMPT_DELIVERY_FLAG,
    PROMPT_DELIVERY_NONE,
)
"""原生交互入口可用的 bootstrap 投递方式闭集。

``stdin`` 不在其中：交互会话的 stdin 属于用户，KC 往里写 bootstrap 等于抢走输入。
"""

AGENT_PROFILE_RUN = "run"
"""主执行用途（Issue 的实现/修复，``kc run`` 路径）。"""

AGENT_PROFILE_DELIBERATE = "deliberate"
"""多方辩论用途（``kc deliberate`` / transcript runner 路径）。"""

AGENT_PROFILE_GENERATE = "generate"
"""内容生成用途（Issue 正文 / PR 描述 / 决策 planner 等只读调用）。"""

AGENT_PROFILE_REPL = "repl"
"""REPL 用途（``kc repl``，允许在用户确认模型内写文件）。"""

AGENT_PROFILE_JUDGE = "judge"
"""评审打分用途（模型评测的 judge 调用）。

与 ``generate`` 的区别：``generate`` 的 ``read_only`` 只承诺"不写文件"，工具仍可
读取任意路径；本用途要求 agent 声明**禁用全部内置工具**的开关（如 ``--tools ""`` /
``--no-tools``），让评审只能看到投递进来的 payload。没有这类开关的 agent 不声明
本用途，评测页据此把它标为"不可作为评审"，而不是假装隔离。
"""

AGENT_PROFILES: tuple[str, ...] = (
    AGENT_PROFILE_RUN,
    AGENT_PROFILE_DELIBERATE,
    AGENT_PROFILE_GENERATE,
    AGENT_PROFILE_REPL,
    AGENT_PROFILE_JUDGE,
)

INTERACTIVE_PROFILE_ID = "interactive"
"""原生交互式 TUI 的声明名（裸 ``kc`` 入口用）。

刻意**不**放进 :data:`AGENT_PROFILES`：那四样都是"KC 投递提示词、捕获输出、
跑完即退"的非交互用途，而交互 profile 把 stdin/stdout/TTY 整个交给 provider
自己的界面，没有提示词投递与输出协议可言。把它混进闭集会让 ``kc agent doctor
--all-profiles``、生命周期预设枚举和只读门禁都必须回答一个并不存在的语义。
因此它是 agent 上的一项**独立能力声明**：未声明即代表该 agent 不支持原生
交互界面，裸 ``kc`` 入口 fail-fast，绝不拿非交互 profile 冒充。
"""


@dataclass(frozen=True)
class AgentProfileSpec:
    """单个 agent 单个用途的调用形态。

    Attributes:
        args: 基础 argv 片段（``bin`` 之后、展开器与 tail 之前）。
            支持 ``{cwd}`` / ``{worktree}`` / ``{prompt}`` 占位符；
            元素是字面量，不做 shell 展开。
        prompt_flag: ``prompt_delivery="flag"`` 时承载提示词的参数名
            （如 kimi 的 ``--prompt``）；其余投递方式必须为 ``None``。
        prompt_delivery: 提示词投递方式，取值见 ``PROMPT_DELIVERIES``。
        output_protocol: 输出协议 id，经
            ``kedacode.agent_output_protocols`` entry point 注册表解析。
        tail_args: 追加在展开器之后、提示词之前的 argv 片段
            （如 codex 的 ``exec`` 子命令）。
        resume_tail_args: 提供续传 id 时替换 ``tail_args`` 的 argv 片段。
            用于 Codex 这类续传入口必须切换子命令的 CLI。
        expand: 展开器声明，格式 ``"<expander_name>:<flag>"``，语义是
            "对展开器返回的每个值各追加一次 ``<flag> <value>``
            （如 codex 的 ``git_writable_roots:--add-dir``）。
        read_only: 该用途**声明**为只读调用（不写工作区、不提交），供只读决策入口
            （planner / ``kc ask``）做 fail-fast 门禁。这是 provider 配置与提示词层面
            的约定，**不等于** CLI 强制执行——``--dangerously-skip-permissions`` 这类
            形态同样可以声明只读，但 CLI 并不会拦住写入。需要"确实写不进"这一级保证
            的调用方（停滞监督的诊断）必须改读 :attr:`read_only_enforced`。
        read_only_enforced: :attr:`read_only` 之外还由 provider 自己的沙箱/权限开关
            **强制**只读（如 codex 的 ``--sandbox read-only``、pi 的 ``--no-tools``）。
            只有这一档能作为"即使提示词被忽略也写不进工作区"的依据；未声明即
            ``False``，宁可停用依赖该保证的功能也不把它当成只读。

    同一个类型也承载 :data:`INTERACTIVE_PROFILE_ID` 声明（原生交互式 TUI）：
    提示词由人在继承来的 TTY 上输入，输出也直接回到该 TTY；bootstrap 如何投递由
    provider 的交互能力显式声明（位置参数、system-prompt flag 或不投递），不得
    从非交互 profile 猜测。``output_protocol`` 保持 ``plain``，``read_only`` 为
    ``False``，沿用 provider 自己的权限与确认策略，不附加自动批准参数。
    """

    args: tuple[str, ...] = ()
    prompt_flag: str | None = None
    prompt_delivery: str = PROMPT_DELIVERY_ARGV_TAIL
    output_protocol: str = PLAIN_PROTOCOL_ID
    tail_args: tuple[str, ...] = ()
    resume_tail_args: tuple[str, ...] = ()
    expand: tuple[str, ...] = ()
    read_only: bool = False
    read_only_enforced: bool = False


@dataclass(frozen=True)
class AgentCapacityRules:
    """单个 agent 特有的额度上限、余额不足与恢复时间识别规则。

    全局通用规则（429 / 529 / usage limit / insufficient_quota / insufficient balance /
    常见 ``resets at`` 写法）由失败分类器内置兜底；这里只声明该 CLI 独有的错误特征与
    恢复时间提取表达式。新增 agent 时按需声明即可，留空表示仅使用通用兜底。

    Attributes:
        quota_limit_patterns: 匹配临时用量上限或限流的正则片段（不区分大小写、DOTALL）。
        balance_exhausted_patterns: 匹配账户余额不足（需人工充值）的正则片段。
        reset_at_patterns: 提取恢复时间文本的正则片段；支持命名分组 ``reset_at`` 或首个捕获组。
    """

    quota_limit_patterns: tuple[str, ...] = ()
    balance_exhausted_patterns: tuple[str, ...] = ()
    reset_at_patterns: tuple[str, ...] = ()


@dataclass(frozen=True)
class AgentGoalCapability:
    """一种 Goal 驱动在指定 CLI 版本上的实测结论。"""

    driver: Literal["native", "managed"]
    status: Literal["verified", "unsupported", "unknown"]
    versions: tuple[str, ...] = ()
    evidence: str = ""
    reason: str = ""


@dataclass(frozen=True)
class AgentSpec:
    """单个 agent 的声明式注册信息。

    Attributes:
        bin: 可执行文件名（按 ``PATH`` 解析，不内建嗅探）。
        label: agent 路由标签（如 ``"agent/claude"``）。
        label_color: GitHub 标签颜色（6 位 hex，不含 ``#``）。
        label_description: GitHub 标签描述。
        auth_home: 本机认证/配置根目录（支持 ``~``），容器认证导入与
            用户级 skills 目录派生都以此为源。
        auth_include: 容器认证导入的顶层白名单条目。
        auth_exclude: 容器认证导入显式排除的运行时状态子路径。
        project_skills_dir: 项目级 skills 目录（相对仓库根，如 pi 的
            ``".pi/skills"``）。
        profiles: 用途名 -> 调用形态。四种用途键见 ``AGENT_PROFILES``。
        interactive: 原生交互式 TUI 的声明（裸 ``kc`` 入口用），见
            :data:`INTERACTIVE_PROFILE_ID`；``None`` 表示该 agent **未声明**交互能力，
            交互入口必须 fail-fast，绝不猜测或改用非交互 profile。
        model_args: 模型参数 argv 模板（含 ``{model}`` 占位符）；为空表示
            该 agent 未声明模型选择语法，命中模型绑定时 fail-fast。
        reasoning_effort_args: 推理档参数 argv 模板（含 ``{effort}`` 占位符）；
            为空表示未声明推理档语法。
        supports_resume: 该 agent CLI 是否支持按会话 id 续传（PRD 声明式能力）。
            ``False`` 的 agent 在恢复时一律走全新会话。
        resume_args: 续传 argv 模板（含 ``{session_id}`` 占位符，如 claude 的
            ``("--resume", "{session_id}")``）；仅在 ``supports_resume=True``
            时被 ``build_agent_invocation`` 注入，未声明即不注入。
        goal_capabilities: 与声明式 ``supports_resume`` 分开的 Goal 实测能力快照；
            只有匹配已验证版本和最终调用配置时才允许选择对应驱动。
        capacity_rules: 该 agent 特有的额度上限、余额不足与恢复时间识别规则。
    """

    bin: str
    label: str
    label_color: str
    label_description: str
    auth_home: str | None = None
    auth_include: tuple[str, ...] = ()
    auth_exclude: tuple[str, ...] = ()
    project_skills_dir: str | None = None
    profiles: dict[str, AgentProfileSpec] = field(default_factory=dict)
    interactive: AgentProfileSpec | None = None
    model_args: tuple[str, ...] = ()
    reasoning_effort_args: tuple[str, ...] = ()
    supports_resume: bool = False
    resume_args: tuple[str, ...] = ()
    goal_capabilities: tuple[AgentGoalCapability, ...] = ()
    capacity_rules: AgentCapacityRules = field(default_factory=AgentCapacityRules)

    def user_skills_dir(self, user_home_path: Path) -> Path | None:
        """派生该 agent 的用户级 skills 目录（唯一派生规则）。

        ``auth_home`` 去掉 ``~`` 前缀后锚定到 ``user_home_path``，再拼接
        ``skills`` 子目录（与 ``auth_include`` 白名单里的 ``skills`` 条目
        一致）。安装器（``kc init``）与读取器（prd skill 解析）都必须
        经由此方法取目录，禁止各自写死路径。

        Args:
            user_home_path: 用户主目录（生产传 ``Path.home()``，测试注入临时目录）。

        Returns:
            用户级 skills 目录；未声明 ``auth_home`` 的 agent 返回 ``None``。
        """
        if not self.auth_home:
            return None
        relative_home = self.auth_home
        if relative_home.startswith("~"):
            relative_home = relative_home[1:].lstrip("/")
        return user_home_path / relative_home / "skills"


def _plain_noninteractive_profile(*, read_only: bool) -> AgentProfileSpec:
    """构造使用 plain 输出协议的通用非交互 profile。"""
    return AgentProfileSpec(
        args=("--dangerously-skip-permissions", "-p"),
        prompt_delivery=PROMPT_DELIVERY_ARGV_TAIL,
        output_protocol=PLAIN_PROTOCOL_ID,
        read_only=read_only,
    )


def _tools_disabled_judge_profile() -> AgentProfileSpec:
    """Claude 系 CLI（claude / codebuddy / qodercn）的评审形态：``--tools ""`` 关闭全部内置工具。

    不带 ``--dangerously-skip-permissions``：没有可用工具就没有需要放行的权限。
    """
    return AgentProfileSpec(
        args=("--tools", "", "-p"),
        prompt_delivery=PROMPT_DELIVERY_ARGV_TAIL,
        output_protocol=PLAIN_PROTOCOL_ID,
        read_only=True,
        read_only_enforced=True,
    )


def _permissioned_plain_profiles() -> dict[str, AgentProfileSpec]:
    """为 provider 的 plain generate / repl 声明共享的非交互命令形态。

    ``generate`` 的 ``read_only=True`` 是**约定**而非强制：这条 argv 带
    ``--dangerously-skip-permissions``，CLI 不会拒绝写文件，因此
    ``read_only_enforced`` 保持默认 ``False``。依赖"写不进去"的功能（停滞监督的
    诊断）据此停用，而不是拿声明当保证。
    """
    return {
        AGENT_PROFILE_GENERATE: _plain_noninteractive_profile(read_only=True),
        AGENT_PROFILE_REPL: _plain_noninteractive_profile(read_only=False),
    }


def _claude_compatible_profiles() -> dict[str, AgentProfileSpec]:
    """为 Claude CLI 与兼容它的 CodeBuddy 复用相同的非交互 profile。"""
    streaming_profile = AgentProfileSpec(
        args=(
            "--dangerously-skip-permissions",
            "--verbose",
            "-p",
            "--output-format",
            "stream-json",
            "--include-partial-messages",
        ),
        # 经 stdin 投递：实现阶段的 prompt（内联 PRD + Issue 正文）可达 3 万字符以上，
        # 放在 argv 尾部会超过 Windows CreateProcess 的 32,767 字符上限（WinError 206）。
        prompt_delivery=PROMPT_DELIVERY_STDIN,
        output_protocol=CLAUDE_STREAM_JSON_PROTOCOL_ID,
        read_only=False,
    )
    return {
        AGENT_PROFILE_RUN: streaming_profile,
        AGENT_PROFILE_DELIBERATE: streaming_profile,
        AGENT_PROFILE_JUDGE: _tools_disabled_judge_profile(),
        **_permissioned_plain_profiles(),
    }


# ---------------------------------------------------------------------------
# 内置默认（唯一来源；config.toml / .kedacode.toml 的 [agent_runner.agents.*] 覆盖它）
# ---------------------------------------------------------------------------

# 注意 dict 顺序即注册顺序：choose_agent 按标签匹配时先到先得，
# 这里保持与旧 LabelConfig.agent_labels 一致的 codex -> claude -> kimi 顺序；
# 后续新增的 agent（pi、codebuddy、qoder、opencode、mcode、dsh）一律追加在末尾，绝不插入
# 既有条目之间——插入会改变既有 agent 的标签匹配优先级。
BUILTIN_AGENT_SPECS: dict[str, AgentSpec] = {
    "codex": AgentSpec(
        bin="codex",
        label="agent/codex",
        label_color="5319E7",
        label_description="Use Codex for local runner execution.",
        auth_home="~/.codex",
        auth_include=("auth.json", "skills"),
        auth_exclude=(
            "sessions",
            "cache",
            ".tmp",
            ".codex-global-state.json",
            "log",
            "logs",
            "history.jsonl",
        ),
        project_skills_dir=".codex/skills",
        # 模型选择：`codex -m/--model <id>`（本机 --help 确认）。推理档需
        # `-c model_reasoning_effort=...`，未核实，保持为空 → 带推理档的绑定 fail-fast。
        model_args=("--model", "{model}"),
        # 原生交互入口：`codex [OPTIONS] [PROMPT]`（本机 --help 确认，无子命令即
        # 进入交互式 CLI）。**只带 --cd**：run profile 里的 `--sandbox
        # danger-full-access` / `--ask-for-approval never` 是无人值守用的，交互界面必须
        # 沿用用户自己的 codex 权限配置与确认提示（PRD §2 决定三 / FR-2）。
        # bootstrap **不投递**：位置参数 [PROMPT] 会被 codex 当成"用户提的任务"直接
        # 开跑，不是使用说明；codex 也没有核实过的 system prompt 注入旗标（`-c` 需
        # 知道 config key，未验证）。仓库根的 AGENTS.md 是 codex 自己的指令来源，
        # 因此这里诚实保持"无投递通道"，绝不假装投递。
        interactive=AgentProfileSpec(
            args=("--cd", "{cwd}"),
            prompt_delivery=PROMPT_DELIVERY_NONE,
            output_protocol=PLAIN_PROTOCOL_ID,
        ),
        # Codex 续传用 `exec resume <session_id>` 子命令，见 profile.resume_tail_args。
        supports_resume=True,
        goal_capabilities=(
            AgentGoalCapability(
                driver="native",
                status="unsupported",
                reason="Codex 原生 Goal 无法在续轮前强制执行 max_turns，请使用 auto 或 managed",
                versions=("0.179.0",),
                evidence="2026-12-23 真实 App Server 在一轮限制下出现第二次 turn/started",
            ),
            AgentGoalCapability(
                driver="managed",
                status="verified",
                versions=("0.179.0", "0.180.0"),
                evidence="2026-12-23 0.179.0；2026-12-25 0.180.0 真实 exec resume、会话控制与只读分叉核对",
            ),
        ),
        capacity_rules=AgentCapacityRules(
            reset_at_patterns=(r"try again\s+at\s+(?P<reset_at>[^\n]+)",),
        ),
        profiles={
            AGENT_PROFILE_RUN: AgentProfileSpec(
                args=(
                    "--cd",
                    "{cwd}",
                    "--sandbox",
                    "danger-full-access",
                    "--ask-for-approval",
                    "never",
                ),
                expand=("git_writable_roots:--add-dir",),
                tail_args=("exec", "--json"),
                resume_tail_args=("exec", "resume", "--json", "{session_id}"),
                prompt_delivery=PROMPT_DELIVERY_ARGV_TAIL,
                output_protocol=CODEX_JSON_LINES_PROTOCOL_ID,
                read_only=False,
            ),
            AGENT_PROFILE_DELIBERATE: AgentProfileSpec(
                args=(
                    "--cd",
                    "{cwd}",
                    "--sandbox",
                    "read-only",
                    "--ask-for-approval",
                    "never",
                ),
                tail_args=("exec", "--json"),
                resume_tail_args=("exec", "resume", "--json", "{session_id}"),
                prompt_delivery=PROMPT_DELIVERY_STDIN,
                output_protocol=CODEX_JSON_LINES_PROTOCOL_ID,
                read_only=True,
                read_only_enforced=True,
            ),
            AGENT_PROFILE_GENERATE: AgentProfileSpec(
                args=(
                    "--cd",
                    "{cwd}",
                    "--sandbox",
                    "read-only",
                    "--ask-for-approval",
                    "never",
                ),
                tail_args=("exec", "--json"),
                resume_tail_args=("exec", "resume", "--json", "{session_id}"),
                prompt_delivery=PROMPT_DELIVERY_ARGV_TAIL,
                output_protocol=CODEX_JSON_LINES_PROTOCOL_ID,
                read_only=True,
                read_only_enforced=True,
            ),
            AGENT_PROFILE_REPL: AgentProfileSpec(
                args=("--cd", "{cwd}"),
                tail_args=("exec", "--json"),
                resume_tail_args=("exec", "resume", "--json", "{session_id}"),
                prompt_delivery=PROMPT_DELIVERY_ARGV_TAIL,
                output_protocol=CODEX_JSON_LINES_PROTOCOL_ID,
                read_only=False,
            ),
        },
    ),
    "claude": AgentSpec(
        bin="claude",
        label="agent/claude",
        label_color="BFDADC",
        label_description="Use Claude Code for local runner execution.",
        auth_home="~/.claude",
        auth_include=("settings.json", "skills"),
        auth_exclude=(
            "history.jsonl",
            "file-history",
            "paste-cache",
            "plans",
            "plugins",
            "cache",
            "ide",
            "backups",
            "telemetry",
            "todos",
        ),
        project_skills_dir=".claude/skills",
        # 模型选择：`claude --model <id>` 已核实；推理档 flag 语法未核实，
        # 保持为空 → 命中带推理档的绑定时 fail-fast（宁缺勿假）。
        model_args=("--model", "{model}"),
        # 会话续传：`claude -p --resume <session_id>` 已核实（本机 CLI 实测），
        # session id 来自 stream-json 首行 system/init 事件。
        supports_resume=True,
        resume_args=("--resume", "{session_id}"),
        goal_capabilities=(
            AgentGoalCapability(
                driver="managed",
                status="unknown",
                reason="Claude 2.1.317 的 OAuth 会话过期，真实 Goal 门槛尚未通过",
            ),
        ),
        # 原生交互入口：`claude [options] [prompt]`（本机 --help 确认，不带 -p 即
        # 进入交互式会话）。空 args 是刻意的：run profile 的 `-p
        # --output-format stream-json` 与 `--dangerously-skip-permissions` 都属于
        # 无人值守形态，交互界面必须由 claude 自己按用户配置做权限确认（FR-2）。
        # bootstrap 走 `--append-system-prompt`（本机 --help 确认）：它是"给 agent 的
        # 使用说明"，不是替用户提的问题，因此落在 system prompt 而不是位置参数。
        interactive=AgentProfileSpec(
            args=(),
            prompt_flag="--append-system-prompt",
            prompt_delivery=PROMPT_DELIVERY_FLAG,
            output_protocol=PLAIN_PROTOCOL_ID,
        ),
        profiles=_claude_compatible_profiles(),
    ),
    "kimi": AgentSpec(
        bin="kimi",
        label="agent/kimi",
        label_color="FF6B6B",
        label_description="Use Kimi for local runner execution.",
        auth_home="~/.kimi-code",
        auth_include=("config.toml", "credentials", "oauth", "device_id", "skills"),
        auth_exclude=(
            "sessions",
            "logs",
            "cache",
            "session_index.jsonl",
            "tmp",
        ),
        project_skills_dir=".kimi-code/skills",
        # 模型选择：`kimi -m/--model <alias>`（本机 --help 确认）。推理档 flag 未核实，保持为空。
        model_args=("--model", "{model}"),
        # `kimi --session <id>` 与隐藏别名 `--resume <id>` 按 CLI 文档续传。
        supports_resume=True,
        resume_args=("--session", "{session_id}"),
        # mcode 的中文 Token Plan 提示与余额不足报错均要求落在自身失败前缀之后，
        # 避免把工具引用或普通进程输出误判为执行器额度/余额故障。
        capacity_rules=AgentCapacityRules(
            quota_limit_patterns=(r"mcode exec failed:.*?已达到\s*Token Plan\s*用量上限",),
            balance_exhausted_patterns=(
                r"mcode exec failed:.*?insufficient balance(?:\s*\(\d+\))?",
            ),
        ),
        profiles={
            AGENT_PROFILE_RUN: AgentProfileSpec(
                args=(),
                prompt_flag="--prompt",
                prompt_delivery=PROMPT_DELIVERY_FLAG,
                output_protocol=PLAIN_PROTOCOL_ID,
                read_only=False,
            ),
            AGENT_PROFILE_DELIBERATE: AgentProfileSpec(
                args=("--input-format", "text"),
                prompt_delivery=PROMPT_DELIVERY_STDIN,
                output_protocol=PLAIN_PROTOCOL_ID,
                read_only=False,
            ),
            AGENT_PROFILE_GENERATE: AgentProfileSpec(
                args=(),
                prompt_flag="--prompt",
                prompt_delivery=PROMPT_DELIVERY_FLAG,
                output_protocol=PLAIN_PROTOCOL_ID,
                read_only=True,
            ),
            AGENT_PROFILE_REPL: AgentProfileSpec(
                args=(),
                prompt_flag="--prompt",
                prompt_delivery=PROMPT_DELIVERY_FLAG,
                output_protocol=PLAIN_PROTOCOL_ID,
                read_only=False,
            ),
        },
    ),
    "pi": AgentSpec(
        bin="pi",
        label="agent/pi",
        label_color="7C3AED",
        label_description="Use pi for local runner execution.",
        auth_home="~/.pi/agent",
        auth_include=("auth.json", "settings.json", "models.json", "skills"),
        auth_exclude=("sessions", "pi-crash.log", "models-store.json"),
        project_skills_dir=".pi/skills",
        # 模型选择 `pi --model <pattern>` 与思考档 `pi --thinking <level>`（本机 --help 确认）。
        model_args=("--model", "{model}"),
        reasoning_effort_args=("--thinking", "{effort}"),
        supports_resume=True,
        resume_args=("--session", "{session_id}"),
        # mcode 的中文 Token Plan 提示与余额不足报错均要求落在自身失败前缀之后，
        # 避免把工具引用或普通进程输出误判为执行器额度/余额故障。
        capacity_rules=AgentCapacityRules(
            quota_limit_patterns=(r"mcode exec failed:.*?已达到\s*Token Plan\s*用量上限",),
            balance_exhausted_patterns=(
                r"mcode exec failed:.*?insufficient balance(?:\s*\(\d+\))?",
            ),
        ),
        profiles={
            AGENT_PROFILE_RUN: AgentProfileSpec(
                args=("--approve", "--mode", "json"),
                prompt_delivery=PROMPT_DELIVERY_STDIN,
                output_protocol=PI_JSON_LINES_PROTOCOL_ID,
                read_only=False,
            ),
            AGENT_PROFILE_DELIBERATE: AgentProfileSpec(
                args=("--approve", "--no-tools", "--print"),
                prompt_delivery=PROMPT_DELIVERY_STDIN,
                output_protocol=PLAIN_PROTOCOL_ID,
                read_only=True,
                read_only_enforced=True,
            ),
            AGENT_PROFILE_GENERATE: AgentProfileSpec(
                args=("--no-tools", "--print"),
                prompt_delivery=PROMPT_DELIVERY_STDIN,
                output_protocol=PLAIN_PROTOCOL_ID,
                read_only=True,
                read_only_enforced=True,
            ),
            AGENT_PROFILE_JUDGE: AgentProfileSpec(
                args=("--no-tools", "--no-extensions", "--print"),
                prompt_delivery=PROMPT_DELIVERY_STDIN,
                output_protocol=PLAIN_PROTOCOL_ID,
                read_only=True,
                read_only_enforced=True,
            ),
            AGENT_PROFILE_REPL: AgentProfileSpec(
                args=("--approve", "--print"),
                prompt_delivery=PROMPT_DELIVERY_STDIN,
                output_protocol=PLAIN_PROTOCOL_ID,
                read_only=False,
            ),
        },
    ),
    # CodeBuddy Code（@tencent-ai/codebuddy-code）与 Claude Code 同构：
    # -p/--print、--output-format stream-json、--include-partial-messages、
    # -y/--dangerously-skip-permissions 全部存在，因此四用途照抄 claude 形态，
    # 输出复用内置 claude-stream-json 协议。配置与凭据在 ~/.codebuddy/。
    "codebuddy": AgentSpec(
        bin="codebuddy",
        label="agent/codebuddy",
        label_color="0052D9",
        label_description="Use CodeBuddy Code for local runner execution.",
        auth_home="~/.codebuddy",
        auth_include=("settings.json", "skills"),
        auth_exclude=(
            "history.jsonl",
            "file-history",
            "sessions",
            "logs",
            "plans",
            "plugins",
            "cache",
            "blobs",
            "traces",
            "shell-snapshots",
            "tasks",
            "teams",
            "projects",
            "local_storage",
            "jobs",
            "diagnostics",
            "skills-marketplace",
        ),
        project_skills_dir=".codebuddy/skills",
        # 模型选择（已核实，见 PRD External Validation）：`codebuddy --model <id>`
        # 与推理档 `--settings '{"reasoningEffort":"<档>"}'`。
        model_args=("--model", "{model}"),
        reasoning_effort_args=("--settings", '{"reasoningEffort":"{effort}"}'),
        supports_resume=True,
        resume_args=("--resume", "{session_id}"),
        profiles=_claude_compatible_profiles(),
    ),
    # Qoder CLI CN（@qodercn-ai/qoderclicn）。两点与 claude 不同，均以本机
    # --help 与包内 schema 实测为准：
    # 1. 可执行文件名是 ``qodercn``（``qoder`` 只是 shell 别名）；
    # 2. 没有 ``--verbose`` / ``--include-partial-messages``，运行用途改用
    #    ``-o stream-json``：其包内 schema 就是 claude 的信封形状
    #    （type=stream_event / assistant / result），故复用 claude-stream-json。
    # run 走 stdin + stream-json，避免实现阶段长 prompt 撑爆 argv；qodercn 1.1.89
    # 实测可在 stdin 输入下不带 ``-p`` 完成非交互调用，故可复用会剥离 ``-p`` 的流协议。
    # deliberate 使用 plain，仍保留 ``-p`` 并走 stdin。配置与凭据在 ~/.qoder-cn/。
    "qoder": AgentSpec(
        bin="qodercn",
        label="agent/qoder",
        label_color="FF8C42",
        label_description="Use Qoder for local runner execution.",
        auth_home="~/.qoder-cn",
        auth_include=("settings.json", "skills"),
        auth_exclude=(
            "logs",
            "file-history",
            "projects",
            "tasks",
            "shell-snapshots",
            "cache",
            "plugins",
        ),
        project_skills_dir=".qoder-cn/skills",
        # 模型选择与推理档（已实测，见 qodercn --help 与 --list-models）：
        # `qodercn --model <模型名>` 与 `--reasoning-effort <档>`；合法档位为
        # auto / none / low / medium / high / xhigh / max / ultracode。
        model_args=("--model", "{model}"),
        reasoning_effort_args=("--reasoning-effort", "{effort}"),
        supports_resume=True,
        resume_args=("--resume", "{session_id}"),
        profiles={
            AGENT_PROFILE_RUN: AgentProfileSpec(
                args=("--dangerously-skip-permissions", "-p", "-o", "stream-json"),
                prompt_delivery=PROMPT_DELIVERY_STDIN,
                output_protocol=CLAUDE_STREAM_JSON_PROTOCOL_ID,
                read_only=False,
            ),
            AGENT_PROFILE_DELIBERATE: AgentProfileSpec(
                args=("--dangerously-skip-permissions", "-p"),
                prompt_delivery=PROMPT_DELIVERY_STDIN,
                output_protocol=PLAIN_PROTOCOL_ID,
                read_only=False,
            ),
            AGENT_PROFILE_JUDGE: _tools_disabled_judge_profile(),
            **_permissioned_plain_profiles(),
        },
    ),
    # OpenCode。非交互入口是 ``run`` 子命令（消息是位置参数），JSON 事件流由
    # 内置协议渲染并提取 sessionID。**不声明 generate**：它没有任何
    # 沙箱 / 只读开关，声明 read_only 会是无法验证的假声明，只读决策入口
    # （planner / kc ask）需要该字段做门禁，故宁可缺用途也不做假声明。
    # 配置在 ~/.config/opencode/（XDG 路径，容器认证导入会派生为 config/opencode）。
    "opencode": AgentSpec(
        bin="opencode",
        label="agent/opencode",
        label_color="0EA5E9",
        label_description="Use OpenCode for local runner execution.",
        auth_home="~/.config/opencode",
        auth_include=("opencode.json", "skills"),
        auth_exclude=(
            "node_modules",
            "package.json",
            "package-lock.json",
            "tui.jsonc",
            "plugins",
        ),
        # 模型选择：`opencode -m/--model provider/model`（本机 --help 确认）。推理档 flag 未核实。
        model_args=("--model", "{model}"),
        supports_resume=True,
        resume_args=("--session", "{session_id}"),
        # mcode 的中文 Token Plan 提示与余额不足报错均要求落在自身失败前缀之后，
        # 避免把工具引用或普通进程输出误判为执行器额度/余额故障。
        capacity_rules=AgentCapacityRules(
            quota_limit_patterns=(r"mcode exec failed:.*?已达到\s*Token Plan\s*用量上限",),
            balance_exhausted_patterns=(
                r"mcode exec failed:.*?insufficient balance(?:\s*\(\d+\))?",
            ),
        ),
        profiles={
            AGENT_PROFILE_RUN: AgentProfileSpec(
                args=("run", "--dangerously-skip-permissions", "--format", "json"),
                prompt_delivery=PROMPT_DELIVERY_ARGV_TAIL,
                output_protocol=OPENCODE_JSON_LINES_PROTOCOL_ID,
                read_only=False,
            ),
            AGENT_PROFILE_DELIBERATE: AgentProfileSpec(
                args=("run", "--dangerously-skip-permissions", "--format", "json"),
                prompt_delivery=PROMPT_DELIVERY_ARGV_TAIL,
                output_protocol=OPENCODE_JSON_LINES_PROTOCOL_ID,
                read_only=False,
            ),
            AGENT_PROFILE_REPL: AgentProfileSpec(
                args=("run", "--dangerously-skip-permissions", "--format", "json"),
                prompt_delivery=PROMPT_DELIVERY_ARGV_TAIL,
                output_protocol=OPENCODE_JSON_LINES_PROTOCOL_ID,
                read_only=False,
            ),
        },
    ),
    # MiniMax Code。非交互入口是 ``exec`` 子命令，事件流由内置协议渲染并提取
    # 顶层 sessionId。提示词走 ``--input -``（stdin）而非位置参数：Issue 提示词
    # 可能很长（含 PRD 全文与验收计划），位置参数有 argv 长度上限风险。
    # ``--permission full`` 是无人值守跑 Issue 的必要档（等价 claude 的
    # --dangerously-skip-permissions）；**不声明 judge**：mcode 没有任何"禁用全部
    # 内置工具"的开关（``--permission off`` 只关掉交互式询问、工具照常执行），
    # 声明 read_only_enforced 会是无法验证的假声明，故宁可缺用途也不做假声明。
    # 配置在 ~/.minimax/（容器认证导入会派生为 minimax）。
    "mcode": AgentSpec(
        bin="mcode",
        label="agent/mcode",
        label_color="1F6FEB",
        label_description="Use MiniMax Code for local runner execution.",
        auth_home="~/.minimax",
        auth_include=("auth", "config.yaml", "skills"),
        # 导入是**白名单**语义（只复制 auth_include 列出的条目），exclude 只在
        # 白名单内部做兜底排除。mcode 的真实配置根里，运行时状态（sessions /
        # cache / logs / background-tasks / sqlite.db 等）都不在白名单内，
        # 因此这里只列可能被误加进白名单的少数几项。
        auth_exclude=(
            # 内置 / 内部 skills：随 CLI 分发，不是用户资产。
            ".builtin-skills",
            ".internal-skills",
        ),
        project_skills_dir=".minimax/skills",
        supports_resume=True,
        resume_args=("--session", "{session_id}"),
        # mcode 的中文 Token Plan 提示与余额不足报错均要求落在自身失败前缀之后，
        # 避免把工具引用或普通进程输出误判为执行器额度/余额故障。
        capacity_rules=AgentCapacityRules(
            quota_limit_patterns=(r"mcode exec failed:.*?已达到\s*Token Plan\s*用量上限",),
            balance_exhausted_patterns=(
                r"mcode exec failed:.*?insufficient balance(?:\s*\(\d+\))?",
            ),
        ),
        profiles={
            AGENT_PROFILE_RUN: AgentProfileSpec(
                args=(
                    "exec",
                    "--cwd",
                    "{cwd}",
                    "--permission",
                    "full",
                    "--output-format",
                    "stream-json",
                ),
                tail_args=("--input", "-"),
                prompt_delivery=PROMPT_DELIVERY_STDIN,
                output_protocol=MCODE_JSON_LINES_PROTOCOL_ID,
                read_only=False,
            ),
            AGENT_PROFILE_DELIBERATE: AgentProfileSpec(
                args=(
                    "exec",
                    "--cwd",
                    "{cwd}",
                    "--permission",
                    "full",
                    "--output-format",
                    "stream-json",
                ),
                tail_args=("--input", "-"),
                prompt_delivery=PROMPT_DELIVERY_STDIN,
                output_protocol=MCODE_JSON_LINES_PROTOCOL_ID,
                read_only=True,
            ),
            AGENT_PROFILE_GENERATE: AgentProfileSpec(
                args=(
                    "exec",
                    "--cwd",
                    "{cwd}",
                    "--permission",
                    "full",
                    "--output-format",
                    "stream-json",
                ),
                tail_args=("--input", "-"),
                prompt_delivery=PROMPT_DELIVERY_STDIN,
                output_protocol=MCODE_JSON_LINES_PROTOCOL_ID,
                read_only=True,
            ),
            AGENT_PROFILE_REPL: AgentProfileSpec(
                args=(
                    "exec",
                    "--cwd",
                    "{cwd}",
                    "--permission",
                    "full",
                    "--output-format",
                    "stream-json",
                ),
                tail_args=("--input", "-"),
                prompt_delivery=PROMPT_DELIVERY_STDIN,
                output_protocol=MCODE_JSON_LINES_PROTOCOL_ID,
                read_only=False,
            ),
        },
    ),
    # DeepSeek Harness（dsh）。非交互入口是 headless 表层：
    # ``dsh --profile headless --json`` 输出按行事件（session / status / text /
    # thinking / tool_call / tool_result / final / error），由内置
    # ``dsh-json-lines`` 协议渲染并把顶层 ``sessionId`` 交给观测层。提示词走
    # stdin（``-`` 必须是唯一任务参数）而不是位置参数：Issue 提示词可能很长
    # （PRD 全文 + 验收计划），位置参数有 argv 长度上限风险。
    # 权限档：run / deliberate / repl 用 ``danger-full-access`` +
    # ``--approval-policy never`` 才能无人值守跑 Issue；generate 用 dsh 的
    # ``read-only`` 沙箱预设，并按该预设声明 ``read_only_enforced``——这是
    # dsh 自身的权限/沙箱开关，不是提示词约定。
    # **不声明 judge**：dsh 没有"禁用全部内置工具"的开关，read-only 仍然允许
    # 读工具。**声明续传**（用户 2026-11-18 选择乐观档）：``--session-id`` 会
    # 沿用该 id 的持久化会话，但要求同 cwd / 同 agent preset 且无存活 owner；
    # kc 的续传记录按 worktree + 阶段隔离，正常重试满足约束，跨 worktree 或
    # 换 preset 的恢复会在任务运行前失败（fail-fast，不静默串会话）。
    # 配置在 ~/.dsh/；容器认证导入只带用户级 skills（CLI 不在 runner 镜像里，
    # profiles 与凭据都是机器本地资产，不随镜像分发）。
    "dsh": AgentSpec(
        bin="dsh",
        label="agent/dsh",
        label_color="4D6BFE",
        label_description="Use DeepSeek Harness for local runner execution.",
        auth_home="~/.dsh",
        auth_include=("skills",),
        supports_resume=True,
        resume_args=("--session-id", "{session_id}"),
        goal_capabilities=(
            AgentGoalCapability(
                driver="managed",
                status="verified",
                versions=("0.2.2-rc.5",),
                evidence="2026-12-23 真实 CLI 同会话补件、身份、用量与停止核对",
            ),
        ),
        profiles={
            AGENT_PROFILE_RUN: AgentProfileSpec(
                args=(
                    "--profile",
                    "headless",
                    "--json",
                    "--permission-mode",
                    "danger-full-access",
                    "--approval-policy",
                    "never",
                ),
                tail_args=("-",),
                prompt_delivery=PROMPT_DELIVERY_STDIN,
                output_protocol=DSH_JSON_LINES_PROTOCOL_ID,
                read_only=False,
            ),
            AGENT_PROFILE_DELIBERATE: AgentProfileSpec(
                args=(
                    "--profile",
                    "headless",
                    "--json",
                    "--permission-mode",
                    "danger-full-access",
                    "--approval-policy",
                    "never",
                ),
                tail_args=("-",),
                prompt_delivery=PROMPT_DELIVERY_STDIN,
                output_protocol=DSH_JSON_LINES_PROTOCOL_ID,
                read_only=True,
            ),
            AGENT_PROFILE_GENERATE: AgentProfileSpec(
                args=(
                    "--profile",
                    "headless",
                    "--json",
                    "--permission-mode",
                    "read-only",
                    "--approval-policy",
                    "never",
                ),
                tail_args=("-",),
                prompt_delivery=PROMPT_DELIVERY_STDIN,
                output_protocol=DSH_JSON_LINES_PROTOCOL_ID,
                read_only=True,
                read_only_enforced=True,
            ),
            AGENT_PROFILE_REPL: AgentProfileSpec(
                args=(
                    "--profile",
                    "headless",
                    "--json",
                    "--permission-mode",
                    "danger-full-access",
                    "--approval-policy",
                    "never",
                ),
                tail_args=("-",),
                prompt_delivery=PROMPT_DELIVERY_STDIN,
                output_protocol=DSH_JSON_LINES_PROTOCOL_ID,
                read_only=False,
            ),
        },
    ),
}


def builtin_agent_names() -> list[str]:
    """按注册顺序返回内置 agent 名列表。"""
    return list(BUILTIN_AGENT_SPECS)


__all__ = [
    "AGENT_PROFILES",
    "AGENT_PROFILE_DELIBERATE",
    "AGENT_PROFILE_GENERATE",
    "AGENT_PROFILE_REPL",
    "AGENT_PROFILE_RUN",
    "BUILTIN_AGENT_SPECS",
    "CLAUDE_STREAM_JSON_PROTOCOL_ID",
    "CODEX_JSON_LINES_PROTOCOL_ID",
    "DSH_JSON_LINES_PROTOCOL_ID",
    "INTERACTIVE_PROFILE_ID",
    "INTERACTIVE_PROMPT_DELIVERIES",
    "MCODE_JSON_LINES_PROTOCOL_ID",
    "NON_INTERACTIVE_PROMPT_DELIVERIES",
    "OPENCODE_JSON_LINES_PROTOCOL_ID",
    "PI_JSON_LINES_PROTOCOL_ID",
    "PLAIN_PROTOCOL_ID",
    "PROMPT_DELIVERIES",
    "PROMPT_DELIVERY_ARGV_TAIL",
    "PROMPT_DELIVERY_FLAG",
    "PROMPT_DELIVERY_NONE",
    "PROMPT_DELIVERY_STDIN",
    "AgentCapacityRules",
    "AgentGoalCapability",
    "AgentProfileSpec",
    "AgentSpec",
    "builtin_agent_names",
]
