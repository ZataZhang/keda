"""Agent Runner 抽象接口（端口 / ports）。

本模块定义 core 层与外部世界交互所需的一组抽象端口（Port）。
按照项目四层依赖方向（api -> core -> engines -> infrastructure），
``core`` 层只允许依赖自身以及 ``core/shared/interfaces/``，禁止直接
导入 ``engines`` 或 ``infrastructure``。因此这里只声明「能力契约」，
具体实现（如真正调用子进程、访问 GitHub CLI）由 ``engines`` /
``infrastructure`` 层提供，并在运行时通过工厂注入。

模块内包含五个端口：

- ``IProcessRunner``：执行任意外部命令的底层能力。
- ``IAgentTranscriptRunner``：运行 AI Agent 并流式产出审议事件。
- ``IContentGenerator``：以只读方式运行 Agent 生成 Markdown 文本。
- ``IReplCommandExecutor``：在 REPL 入口中校验并执行 KedaCode 子命令。
- ``IGitHubClient``：封装与 GitHub 仓库/Issue/PR 的交互。

这种「依赖倒置 + 端口隔离」的设计，使 core 层的用例（use cases）
可以在不感知具体实现的前提下被单元测试（用假实现替换），同时也
便于替换底层工具（例如把 GitHub CLI 换成 REST API）。
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Callable, Mapping, Sequence
from contextlib import AbstractContextManager
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    # 仅注解使用：避免 interfaces -> models 的运行时反向依赖。
    from backend.core.shared.models.agent_model_preset import ModelSelection
    from backend.core.shared.models.agent_runner import (
        DependencyReference,
        IssueCommentRecord,
        UpstreamDelivery,
    )
    from backend.core.shared.models.readiness import ProbeObservation, ProbeRequest

from backend.core.shared.models.agent_deliberation import (
    DeliberationEvent,
)
from backend.core.shared.models.agent_runner import (
    CommandResult,
    IssueSummary,
    LabelConfig,
    PullRequestContext,
    PullRequestSummary,
)
from backend.core.shared.models.agent_spec import AgentSpec
from backend.core.shared.models.agent_stall import AttemptOwnership, StallCancelOutcome


@dataclass(frozen=True)
class KCExecRequest:
    """A single command request parsed from an ``<<KC_EXEC>>`` marker.

    Attributes:
        argv: Argument vector of the requested command. The first element is
            the KedaCode subcommand name (for example ``"labels"``); the remaining
            elements are positional / optional arguments destined for that
            subcommand.
        raw_text: The original raw text inside the markers, preserved for
            audit logging.
    """

    argv: tuple[str, ...]
    raw_text: str


@dataclass(frozen=True)
class ReplExecOutcome:
    """The result of executing a single KedaCode command from the REPL.

    Attributes:
        argv: The argv that was actually executed (echoed back so the REPL
            can include it in audit logs and conversation history).
        return_code: Exit code from the underlying subprocess.
        stdout: Captured standard output, truncated by the executor.
        stderr: Captured standard error, truncated by the executor.
        rejected: True when the executor refused to execute the command
            outright (whitelist violation or shell metacharacter).
        rejection_reason: Human-readable explanation when ``rejected`` is
            True; empty string otherwise.
        confirmation_prompted: True when the user was asked to confirm the
            command before execution (write/risky commands).
        confirmation_granted: True when the user confirmed the command;
            ``None`` when no confirmation was needed.
    """

    argv: tuple[str, ...]
    return_code: int
    stdout: str
    stderr: str
    rejected: bool = False
    rejection_reason: str = ""
    confirmation_prompted: bool = False
    confirmation_granted: bool | None = None


E2E_CHILD_ENV_PROFILE = "browser_e2e"
"""浏览器 E2E 子进程的环境变量白名单档（child_env profile）名。

core 层只声明档名并请求该档，白名单策略本体在 infrastructure 层
``backend.infrastructure.child_env.build_e2e_child_env``——runner 凭据
（GitHub token、模型 API key 等）默认不在白名单内，验证脚本不可见。
"""

CANDIDATE_CHILD_ENV_PROFILE = "candidate_sandbox"
"""跨仓候选执行仅接受任务目录和受控回环端口。"""

WORKFLOW_CHILD_ENV_PROFILE = "workflow_command"
"""通用工作流命令的精确环境白名单档，不按前缀放行变量。"""


#: agent 调用失败时会话 id 的异常属性名。
#:
#: 正常结束的 agent 调用把自报的会话 id 放在 :class:`CommandResult.session_id`
#: 里交回；失败的那几次只有异常。会话的持有方是 agent CLI，runner 只观测原始事件流，
#: 因此实现端在抛出异常（超时击杀、非零退出）时把失败前看到的最后一个会话 id 挂在
#: 这个属性上——否则"跑到一半死掉"这轮的断点就彻底丢了，跨进程续传无从谈起。调用方
#: 一律用 ``getattr`` 宽容读取（旧实现端没有该属性时等价于"没拿到会话"）。
AGENT_SESSION_ID_ATTR_NAME = "agent_session_id"

#: agent 调用失败时执行器自报模型名的异常属性名。
#:
#: 与 :data:`AGENT_SESSION_ID_ATTR_NAME` 同一手法：正常结束走
#: :class:`CommandResult.reported_model`，超时击杀 / 非零退出只剩异常，因此实现端把
#: 失败前观测到的最后一个模型名挂在这里，让"跑到一半死掉"的调用也能诚实记录执行器
#: 报告了什么。调用方一律用 ``getattr`` 宽容读取；属性缺失等价于"未提供"，
#: 绝不用配置值冒充。
AGENT_REPORTED_MODEL_ATTR_NAME = "agent_reported_model"


class IProcessRunner(ABC):
    """运行外部命令的端口。

    这是最底层的命令执行抽象，封装「启动一个子进程、等待结束、
    拿到退出码与输出」这一过程。上层用例不直接调用
    ``subprocess``，而是依赖本端口，从而把「如何执行命令」的细节
    （超时、编码、是否捕获输出等）下沉到 ``infrastructure`` 层实现。

    在测试中，可用一个返回预设 ``CommandResult`` 的假实现替换它，
    从而避免真正启动子进程。
    """

    # 同机执行且透传调用级环境的适配器显式声明此能力，远端或替身默认关闭。
    supports_browser_host: bool = False
    # 二进制对象不能经文本输出流转码，远端执行器须显式提供同一工作树的读取能力。
    read_git_blob: Callable[[Path, str], bytes] | None = None

    # 端口声明与适配器的参数注解必须一致；仅从重复检测中排除签名，方法体仍参与扫描。
    # jscpd:ignore-start
    @abstractmethod
    def run(
        self,
        command: Sequence[str],
        *,
        cwd: Path,
        check: bool = True,
        timeout: int | None = None,
        inactivity_timeout: int | None = None,
        capture_output: bool = True,
        input_text: str | None = None,
        label: str | None = None,
        output_sink: Callable[[str], None] | None = None,
        output_protocol: str | None = None,
        env_profile: str | None = None,
        env_allow_extra: Sequence[str] = (),
        env_overrides: Mapping[str, str] | None = None,
        attempt_key: str | None = None,
        cancel_check: Callable[[], bool] | None = None,
        on_spawn: Callable[[int], None] | None = None,
        session_observer: Callable[[str], None] | None = None,
    ) -> CommandResult:
        # jscpd:ignore-end
        """运行一条命令并捕获其结果。

        命令以参数序列（而非单个 shell 字符串）传入，可避免 shell
        注入并保证跨平台行为一致。

        Args:
            command: 要执行的命令及其参数，例如
                ``["git", "status", "--short"]``。第一个元素是可执行
                文件名，其余为参数；不会经过 shell 解析。
            cwd: 命令的工作目录。调用方必须显式指定，以避免依赖
                进程当前目录而产生路径漂移。
            check: 当子进程退出码非零时是否抛出异常。为 ``True`` 时，
                非零退出会触发错误向上抛出；为 ``False`` 时则把非零
                退出码原样放入返回的 ``CommandResult``，交由调用方
                自行判断。
            timeout: 可选的 wall-clock 超时时间（秒）。超过该时间后
                子进程会被终止并视为失败；为 ``None`` 表示不设超时、
                一直等待。
            inactivity_timeout: 可选的无输出超时时间（秒）。当子进程
                在指定时间内没有 stdout/stderr 输出时被终止；为
                ``None`` 表示不检测无输出超时。
            capture_output: 是否捕获 stdout/stderr。为 ``True`` 时输出
                被收集到返回值中；为 ``False`` 时输出直接透传到当前
                终端（用于需要实时可见的交互场景），此时返回的
                ``CommandResult`` 中的输出字段为空字符串。
            input_text: 可选的标准输入文本。提供时会原样写入子进程的
                stdin（如 ``git mktree`` 这类从标准输入读取的 plumbing
                命令），并强制以捕获模式运行；为 ``None`` 时不写 stdin。
            label: 可选的运行上下文标签，用于在 watchdog 心跳或超时
                日志中标识本次命令。例如 ``"Issue #23: https://..."``。
            output_sink: 可选的流式输出回调。提供时，流式渲染文本块会逐块
                回传给该回调，而非直接 ``print`` 到当前终端——用于并行处理
                时把每个 Issue 的 agent 输出分流到独立面板/日志，避免多路
                输出在同一 stdout 交错。回传块是**可读原文**：实现端不加
                行首时间戳，需要时间线的消费方在自己的边界上加（per-Issue
                实时输出由 ``core/use_cases/agent_runner_output_routing.py``
                的 sink 统一加 ``[HH:MM:SS]``，见 Issue #223）。
                通用捕获路径（``capture_output=True``）不使用该回调。
            output_protocol: agent 调用路径专用的输出协议 id（来自
                ``build_agent_invocation`` 的声明式 spec）。``None`` 或
                ``"plain"`` 表示通用命令，按既有路径执行；非 plain 值由
                执行层经 ``kedacode.agent_output_protocols`` 注册表解析出中继
                实现。通用命令（git/gh/验证命令）永远传 ``None``。
            env_profile: 可选的子进程环境变量档名。``None`` 时实现端按
                denylist 净化档组装子进程环境（剔除 ``SERVER__PORT`` 等
                会话私有变量，其余透传——不存在「全量继承 os.environ」
                的语义，见 Issue #230）；传 :data:`E2E_CHILD_ENV_PROFILE`
                或 :data:`WORKFLOW_CHILD_ENV_PROFILE` 时实现端按各自的
                child_env 白名单过滤子进程环境（runner 凭据
                默认不可见），并要求命令以 ``capture_output=True`` 且带
                ``timeout`` 执行，否则实现端直接报错，不做静默降级。
            env_allow_extra: 启用 ``env_profile`` 时追加进白名单的变量名
                （运营者显式声明的例外）；``env_profile`` 为 ``None`` 时无意义。
            attempt_key: 活跃 attempt 登记键（Issue #256 停滞监督）。非 ``None``
                时实现端把这次真实子进程登记在册，监督器随后可以据此复核进程归属并
                精确取消；``None``（默认）不登记，适用于 git / gh / 验证命令等一切
                非 attempt 主体调用。实现端**必须**能在没有登记时安全返回"不可证实"。
            cancel_check: 外部取消探针（Issue #278 人工接管）。非 ``None`` 时实现端
                在既有 watchdog 秒级 tick 上轮询该回调，返回 ``True`` 即终止**该子
                进程自己的进程组**（与超时击杀同一棵树路径）并抛
                ``InterruptedError``——绝不把取消伪装成 ``TimeoutExpired``。前提与
                E2E 白名单档一致：要求 ``capture_output=True`` 且带 ``timeout``，
                否则实现端直接报错，不做静默降级；``None``（默认）不轮询，行为与
                本特性之前逐字节一致。探针自身抛错时实现端记日志并按"未取消"继续，
                一次旁路读取失败不得杀掉正在工作的 agent。
            on_spawn: 子进程创建后立即以其 PID 回调一次，供工作流写入端点持久化
                执行身份。仅在能取得独立进程组句柄的捕获式超时路径触发；实现端无法
                提供该保证时必须拒绝调用，不得忽略回调后继续执行写入。

        Returns:
            CommandResult: 包含退出码与（按需）捕获到的 stdout/stderr
            的命令结果对象。

        Raises:
            Exception: 当 ``check`` 为 ``True`` 且命令以非零码退出，
                或在 ``timeout`` / ``inactivity_timeout`` 内未完成时，
                向上抛出相应异常。超时被击杀的 agent 流式调用，实现端会
                在 :data:`AGENT_SESSION_ID_ATTR_NAME` 属性上带上击杀前已
                观测到的会话 id（``subprocess.TimeoutExpired`` 本身没有
                这个字段），使调用方仍能把断点会话落盘供续传。
        """
        ...

    def probe_live_attempt(self, attempt_key: str) -> AttemptOwnership:
        """读取一次活跃 attempt 的真实进程归属证据（**只读**，绝不触碰进程）。

        非抽象且带 fail-closed 默认实现：不实现的执行器（测试替身、只跑
        ``subprocess.run`` 的轻量实现）一律得到"不可证实"，监督器因此只会交班、
        永远不会对陌生进程发信号。真实实现按 ``run(attempt_key=...)`` 的登记结果
        交叉验证 pid 与进程组。

        Args:
            attempt_key: 由 :meth:`run` 的 ``attempt_key`` 参数建立的 attempt 键。

        Returns:
            :class:`~backend.core.shared.models.agent_stall.AttemptOwnership`。
        """
        return AttemptOwnership(
            confirmed=False,
            reason=(
                f"process runner {type(self).__name__} exposes no live-attempt registry; "
                "ownership cannot be proven"
            ),
        )

    def cancel_live_attempt(
        self, attempt_key: str, expected: AttemptOwnership
    ) -> StallCancelOutcome:
        """按 :meth:`probe_live_attempt` 给出的证据精确终止该 attempt 的进程组。

        默认实现**不发任何信号**：只有能证实归属的实现才有权终止进程。调用方必须
        在动手前重新读取一次证据，并把结果原样传回来做二次比对。

        Args:
            attempt_key: attempt 键。
            expected: 调用方刚读到的所有权证据。

        Returns:
            :class:`~backend.core.shared.models.agent_stall.StallCancelOutcome`。
        """
        return StallCancelOutcome(
            reason=(
                f"process runner {type(self).__name__} does not support live-attempt "
                "cancellation; no signal was sent"
            ),
        )

    def terminate_memory_worker_children(self) -> bool:
        """终止当前 worker 进程创建并登记的学习生成子进程。

        Returns:
            所有登记的学习生成进程均已退出时返回 ``True``；适配器默认不执行信号操作。
        """
        return False


class IAgentTranscriptRunner(ABC):
    """运行 AI Agent 并产出结构化的审议（deliberation）事件。

    与 ``IProcessRunner`` 不同，本端口面向「长时间运行、会持续输出」
    的 AI Agent 进程。它在运行过程中把 Agent 的输出解析为一系列
    结构化的 ``DeliberationEvent``，并通过回调实时推送给调用方，
    从而支持「边运行边展示 / 边落盘」的流式体验。

    通过把「事件、可读输出、临时进度」拆分到三个独立回调，调用方
    可以分别决定：哪些内容计入正式 transcript、哪些只用于即时展示。
    """

    @abstractmethod
    def run(
        self,
        agent_name: str,
        prompt: str,
        *,
        cwd: Path,
        event_sink: Callable[[DeliberationEvent], None],
        output_sink: Callable[[str], None] | None = None,
        display_sink: Callable[[str], None] | None = None,
        model_selection: ModelSelection | None = None,
    ) -> CommandResult:
        """运行一个 Agent 并在过程中产出事件。

        ``model_selection`` 为可选的模型选择（阶段预设绑定解析结果）；
        执行 agent 与预设声明不一致时由实现层丢弃并记日志。

        本方法会阻塞直到 Agent 进程结束；在此期间，随着输出到达，
        会按顺序调用各回调（sink）。回调采用「推送」模式，调用方
        无需轮询。

        Args:
            agent_name: 要运行的 Agent 名称，取值如 ``claude``、
                ``kimi``、``codex``；用于选择对应的命令行调用方式。
            prompt: 传给 Agent 的完整提示词文本。
            cwd: Agent 进程的工作目录，通常是目标仓库或工作树根目录。
            event_sink: 针对每个解析出的结构化事件调用的回调。这是
                必填项，是审议流程消费 Agent 输出的主要通道。
            output_sink: 可选回调，用于接收「可读的、已渲染的文本块」
                （可读原文，不带行首时间戳；时间线只在需要它的消费侧加，
                见 :class:`IProcessRunner` 的 ``output_sink`` 说明）。
                提供时，每一块渲染输出会在到达时即时传入，便于实时
                流式展示并追加写入工作区文件。
                这部分内容会计入正式 transcript。
            display_sink: 可选回调，用于接收「临时性的进度文本」，
                例如 Agent 在 stderr 上输出的推理过程 / 工具调用日志。
                与 ``output_sink`` 的关键区别在于：它仅供即时展示，
                文本块会实时显示，但**不会**被收集进 transcript，也
                **不会**写入工作区文件。

        Returns:
            CommandResult: 包含退出码与已捕获输出的命令结果。即便已
            通过回调流式推送，最终结果仍会汇总返回，便于调用方做
            整体成败判断。
        """
        ...


class IContentGenerator(ABC):
    """通过本地只读 Agent 生成人类可读的 Markdown 内容。

    适用于「让 Agent 一次性产出一段文本」的场景（如生成 Issue 正文、
    PR 描述、总结报告），不需要流式事件，也不应对仓库产生副作用，
    因此约定以**只读**模式运行 Agent。与
    ``IAgentTranscriptRunner`` 相比，本端口更简单：一次调用、一段
    输出、不产出结构化事件。
    """

    @abstractmethod
    def generate(
        self,
        agent_name: str,
        prompt: str,
        *,
        cwd: Path,
        timeout: int | None = None,
        model_selection: ModelSelection | None = None,
    ) -> CommandResult:
        """运行一个只读的内容生成器并返回其输出。

        Args:
            agent_name: 要运行的 Agent 名称（``claude``、``kimi``、
                ``codex``）。
            prompt: 传给 Agent 的完整提示词文本。
            cwd: Agent 进程的工作目录。即便是只读运行，仍需提供工作
                目录以便 Agent 读取仓库上下文。
            timeout: 可选的超时时间（秒）。为 ``None`` 表示不设超时。

        Returns:
            CommandResult: 包含已捕获输出的命令结果；其中 stdout 即为
            生成的 Markdown 文本。
        """
        ...

    def generate_pr_copy(
        self,
        agent_name: str,
        prompt: str,
        *,
        cwd: Path,
        timeout: int | None = None,
        model_selection: ModelSelection | None = None,
    ) -> CommandResult:
        """生成 PR 文案，进程型实现须禁用 agent 工具。

        Args:
            agent_name: 已选择的 Agent。
            prompt: 包含仓库上下文的完整提示词。
            cwd: 调用方的仓库目录。
            timeout: 调用超时秒数。
            model_selection: 阶段绑定的模型选择。

        Returns:
            文案生成结果，失败时由调用方回退到模板。
        """
        return self.generate(
            agent_name, prompt, cwd=cwd, timeout=timeout, model_selection=model_selection
        )

    def generate_isolated_read_only(
        self,
        agent_name: str,
        prompt: str,
        *,
        profile: str,
        timeout: int | None = None,
        model_selection: ModelSelection | None = None,
    ) -> CommandResult:
        """在隔离目录通过强制只读 profile 生成文本。

        实现必须自行检查 profile 的 ``read_only_enforced`` 声明，并在空临时目录
        启动子进程。默认实现 fail closed，兼容未提供此能力的旧生成器。

        Args:
            agent_name: 已选择的 Agent。
            prompt: 完整生成提示词，需包含所需上下文。
            profile: 调用方依据配置解析出的强制只读 profile。
            timeout: 可选的调用超时秒数。
            model_selection: 可选的模型选择。

        Returns:
            生成结果；不支持隔离强制只读生成时返回非零结果。
        """
        return CommandResult(
            command=(),
            return_code=1,
            stdout="",
            stderr=f"{type(self).__name__} does not support isolated read-only generation",
        )


class IReplCommandExecutor(ABC):
    """在 REPL 入口中校验并执行 KedaCode 子命令的端口。

    REPL use case 本身只负责「读取用户输入、调用 agent、解析
    ``<<KC_EXEC>>`` 标记、把结果回填到对话历史」。所有与命令本身
    的策略（白名单、是否需要用户确认、如何执行、如何截断输出）都
    收敛到本端口的实现里，方便在单元测试中替换成 fake 实现，也
    方便未来扩展（例如集成 dry-run / 沙箱执行）。
    """

    @abstractmethod
    def execute(
        self,
        request: KCExecRequest,
        *,
        repo_path: Path,
    ) -> ReplExecOutcome:
        """校验并执行一条来自 REPL 的 KedaCode 子命令请求。

        Args:
            request: 解析后的命令请求，包含 argv 与原始文本。
            repo_path: 命令应在其下执行的目标仓库路径。

        Returns:
            ``ReplExecOutcome``：描述命令执行结果（成功、被拒、被
            截断等）。被拒的命令也需要返回一个 outcome，由 REPL
            use case 决定如何回写到对话历史。
        """
        ...


class GitHubApiRateLimitError(RuntimeError):
    """GitHub API 报告限流时抛出的可恢复异常。

    用例层捕获此异常后应保留 Issue 当前 workflow 状态，交由下一次 daemon
    轮询重试；不能把它当作 Agent 执行失败或触发 Agent fallback。
    """


class GitHubApiUnavailableError(RuntimeError):
    """GitHub API 瞬时连接故障在有限重试后仍不可用。

    用例层捕获此异常后应保留 Issue 状态并记录为暂缓重试；不能把 GitHub
    服务中断记成 Agent 执行失败，也不能在无法读取远端状态时继续写入标签。

    Args:
        message: 脱敏后的故障摘要。
        is_write: 明确已知该命令是否会写远端；未知时为 ``None``。
    """

    def __init__(self, message: str, *, is_write: bool | None = None) -> None:
        """保存故障摘要与已知的远端操作性质。"""
        super().__init__(message)
        self.is_write = is_write


class GitHubOperationOutcomeUnknownError(GitHubApiUnavailableError):
    """写请求可能已生效但响应丢失，完成远端对账前禁止再次发送。"""


class GitHubOperationInProgressError(GitHubApiUnavailableError):
    """同一稳定写操作正在由另一个本机进程发送。"""


class GitHubApiPermissionError(RuntimeError):
    """GitHub 明确拒绝认证或仓库权限；需要人工修复访问权限。"""


class IGitHubClient(ABC):
    """与 GitHub 交互的端口。

    把仓库自动化所需的全部 GitHub 操作（标签管理、Issue 增删评论、
    PR 创建与查询等）收敛到一个契约下。core 层用例通过它驱动 GitHub
    工作流，而具体实现（通常基于 GitHub CLI ``gh`` 或 REST API）位于
    下层，可被独立替换与测试。

    实现遇到明确的 API 限流时抛出 :class:`GitHubApiRateLimitError`，遇到已重试耗尽的
    瞬时连接错误时抛出 :class:`GitHubApiUnavailableError`。调用方保留当前状态并推迟
    到之后的 daemon 轮询，不应按 Agent 失败处理。
    """

    delivery_sources: Callable[[], list[dict]] | None = None
    delivery_snapshot: Callable[..., dict] | None = None
    delivery_branch_tip: Callable[[str, str], str | None] | None = None
    read_delivery_probe: Callable[[ProbeRequest], ProbeObservation] | None = None
    pin_delivery_tag: Callable[[str, str, str], bool] | None = None
    read_delivery_tag_pin: Callable[[str, str], str | None] | None = None

    def read_authorized_delivery(self, reference: DependencyReference) -> UpstreamDelivery | None:
        """按本地授权绑定实时读取指定任务的主线合入与验收证据。

        须同时核实完整直接依赖，把本仓编号限定到来源仓库，无依赖返回空元组。
        未绑定或无法核实时返回 None。不得仅凭任务正文中的 URL 发起读取，
        也不得以关闭状态或未经核实的评论作为放行依据。
        """
        return None

    @abstractmethod
    def sync_labels(
        self,
        labels: LabelConfig,
        agent_registry: dict[str, AgentSpec] | None = None,
    ) -> None:
        """创建或更新标准标签。

        以 ``labels`` 配置为准，在仓库中建立缺失的标签并对已存在的
        标签做幂等更新，保证标签集合与约定一致。``agent_registry``
        提供各 agent 标签的颜色与描述来源（缺省回落内置注册表）。
        """
        ...

    def sync_workflow_labels(self, label_names: Sequence[str]) -> None:
        """同步仓库当前可选工作流标签；不支持此能力的客户端拒绝静默忽略。"""
        if label_names:
            raise NotImplementedError("GitHub client does not synchronize workflow labels.")

    @abstractmethod
    def list_ready_issues(self, ready_label: str, limit: int) -> list[IssueSummary]:
        """列出带有 ready 标签的开放 Issue。

        Args:
            ready_label: 表示「就绪可处理」的标签名。
            limit: 返回结果的最大数量上限。

        Returns:
            list[IssueSummary]: 满足条件的开放 Issue 摘要列表。
        """
        ...

    @abstractmethod
    def list_rework_prd_issues(self, rework_prd_label: str, limit: int) -> list[IssueSummary]:
        """列出带有 rework-prd 标签的开放 Issue。

        Args:
            rework_prd_label: 表示「需要重新生成 PRD」的标签名。
            limit: 返回结果的最大数量上限。

        Returns:
            list[IssueSummary]: 满足条件的开放 Issue 摘要列表。
        """
        ...

    @abstractmethod
    def edit_issue_labels(
        self,
        issue_number: int,
        *,
        add: Sequence[str] = (),
        remove: Sequence[str] = (),
    ) -> None:
        """为某个 Issue 添加和移除标签。

        Args:
            issue_number: 目标 Issue 编号。
            add: 需要添加的标签名序列；默认空，表示不添加。
            remove: 需要移除的标签名序列；默认空，表示不移除。
        """
        ...

    def get_issue_label_actor_permission(
        self, issue_number: int, label_name: str
    ) -> tuple[str, str] | None:
        """返回当前标签最近一次添加者及其仓库权限；实现不可验证时拒绝授权。"""
        raise NotImplementedError("GitHub client does not verify Issue label authorization.")

    @abstractmethod
    def comment_issue(self, issue_number: int, body: str) -> None:
        """向某个 Issue 发布一条 Markdown 评论。

        Args:
            issue_number: 目标 Issue 编号。
            body: 评论正文，支持 Markdown。
        """
        ...

    @abstractmethod
    def edit_issue_body(self, issue_number: int, body: str) -> None:
        """整体替换某个 Issue 的描述正文。

        Args:
            issue_number: 目标 Issue 编号。
            body: 新的 Issue 描述正文，支持 Markdown。
        """
        ...

    @abstractmethod
    def presence_creation_lock(self) -> AbstractContextManager[None]:
        """返回同一 GitHub 仓库在本机共享的状态板创建锁。"""

    @abstractmethod
    def issue_supervision_lock(self, issue_number: int) -> AbstractContextManager[bool]:
        """尝试占有本机对该 Issue 的监督权。

        Args:
            issue_number: GitHub Issue 编号。

        Returns:
            上下文管理器。取得监督权时返回 True，已有持有者时返回 False。
        """

    @abstractmethod
    def close_issue(self, issue_number: int) -> None:
        """关闭指定 Issue。"""

    @abstractmethod
    def create_issue(
        self,
        *,
        title: str,
        body: str,
        labels: Sequence[str],
    ) -> str:
        """创建一个 GitHub Issue 并返回其 URL。

        Args:
            title: Issue 标题。
            body: Issue 正文，支持 Markdown。
            labels: 创建时附加的标签名序列。

        Returns:
            str: 新建 Issue 的网页 URL。
        """
        ...

    @abstractmethod
    def create_draft_pr(
        self,
        *,
        title: str,
        body: str,
        base_branch: str,
        cwd: Path,
        issue_number: int = 0,
    ) -> str:
        """基于当前分支创建一个草稿（draft）Pull Request。

        Args:
            title: PR 标题。
            body: PR 描述，支持 Markdown。
            base_branch: 合并目标（基线）分支名。
            cwd: 工作目录，用于确定 PR 的来源（head）分支所在仓库。
            issue_number: 关联的 Issue 编号；批次级 PR 可使用默认值 ``0``。

        Returns:
            str: 新建 PR 的网页 URL。
        """
        ...

    @abstractmethod
    def list_review_candidate_issues(self, labels: Sequence[str], limit: int) -> list[IssueSummary]:
        """列出带有给定任一标签的开放 Issue。

        与 ``list_ready_issues`` 的区别在于支持多个候选标签：只要
        Issue 命中其中任意一个标签即视为候选。

        Args:
            labels: 候选标签名序列，命中任一即纳入结果。
            limit: 返回结果的最大数量上限。

        Returns:
            list[IssueSummary]: 满足条件的开放 Issue 摘要列表。
        """
        ...

    @abstractmethod
    def get_pull_request_context(
        self, branch: str, *, require_success: bool = False
    ) -> PullRequestContext | None:
        """返回给定分支上开放 PR 的上下文。

        Args:
            branch: 作为来源（head）的分支名。
            require_success: 要求查询成功且响应完整；用于证明发布前无旧 PR，
                不得把失败或未知响应当成不存在。默认保留既有尽力读取语义。

        Returns:
            PullRequestContext | None: 若该分支存在开放 PR，返回其
            上下文；成功确认无开放 PR 时返回 ``None``。

        Raises:
            RuntimeError: 严格模式下查询失败或响应无法确认。
        """
        ...

    def get_pull_request_context_by_number(
        self, pr_number: int, *, require_success: bool = False
    ) -> PullRequestContext | None:
        """按 PR 编号读取上下文，包括已关闭但未合并的 PR。

        聚合重试只允许接纳带有本系统 superseded marker 的已关闭来源 PR；该方法
        让 core 按稳定 PR 编号读取其 head、base、检查和正文，不依赖 open-only 分支查询。

        Args:
            pr_number: 目标 Pull Request 编号。
            require_success: 是否要求查询成功且响应身份完整。

        Returns:
            PR 上下文；权威查询确认 PR 不存在时返回 ``None``。

        Raises:
            NotImplementedError: 客户端实现尚未支持按编号读取。
            RuntimeError: 严格读取失败或响应不完整。
        """
        raise NotImplementedError

    def get_coordinated_merge_metadata(self, pr_number: int) -> dict:
        """读取协调合并预览所需的仓库权限和 PR 原始状态。

        Args:
            pr_number: 仓库内 PR 编号。

        Returns:
            当前仓库和 PR 的只读元数据。

        Raises:
            NotImplementedError: 托管平台尚不支持该读取。
            RuntimeError: 无法确认远端返回的身份。
        """
        raise NotImplementedError

    def get_unique_coordinated_merged_pr(self, branch: str) -> str | None:
        """严格读取来源分支唯一已合入 PR；歧义或查询不完整时失败。"""
        raise NotImplementedError

    def get_coordinated_merge_changed_paths(self, pr_number: int, expected_count: int) -> list[str]:
        """只读获取完整 PR 变更路径，计数不匹配或结果不完整时失败。

        Args:
            pr_number: 仓库内 PR 编号。
            expected_count: 同次 PR 元数据返回的变更文件数量。

        Returns:
            当前路径及重命名前的路径，不包含文件内容。

        Raises:
            NotImplementedError: 托管平台不支持该读取。
            RuntimeError: 文件清单缺失或无法证明完整。
        """
        raise NotImplementedError

    def get_declared_github_repository(self) -> str | None:
        """返回仓库本地配置中显式声明的 GitHub 身份，不从 Git remote 猜测。"""
        raise NotImplementedError

    def bind_coordinated_repository(self, repository_slug: str) -> None:
        """将协调预览客户端绑定到已核对的登记身份。"""
        raise NotImplementedError

    @abstractmethod
    def list_issue_comments(self, issue_number: int, *, require_success: bool = False) -> list[str]:
        """返回某个 Issue 的原始评论正文列表。

        Args:
            issue_number: 目标 Issue 编号。
            require_success: 要求查询成功且评论列表结构完整；默认保留尽力读取语义。

        Returns:
            list[str]: 按时间顺序排列的评论正文（原始文本）列表。

        Raises:
            RuntimeError: 严格模式下查询失败或响应结构不完整。
        """
        ...

    @abstractmethod
    def list_issue_comment_entries(
        self,
        issue_number: int,
        *,
        trusted_only: bool = False,
        body_contains: str | None = None,
        require_success: bool = False,
    ) -> list[tuple[int, str]]:
        """返回某个 Issue 的评论 ID 与正文列表。

        Args:
            issue_number: 目标 Issue 编号。
            trusted_only: 只返回当前凭据作者或具备仓库 Issue 写权限者的评论；
                开启时查询及权限判定必须成功。默认保留既有尽力读取语义。
            body_contains: 可选正文子串筛选，先筛选再确认作者权限，避免无关评论的权限查询。
            require_success: 查询失败或响应不完整时抛错，而非返回空结果。

        Returns:
            list[tuple[int, str]]: 按时间顺序排列的评论 (id, body) 列表。

        Raises:
            RuntimeError: 可信模式下查询或权限无法确认；不得把读取失败当作空列表。
        """
        ...

    def list_issue_comment_records(
        self,
        issue_number: int,
        *,
        trusted_only: bool = False,
        body_contains: str | None = None,
        require_success: bool = False,
    ) -> list[IssueCommentRecord]:
        """返回包含 GitHub 服务端更新时间和作者的评论记录。

        默认实现保留旧适配器兼容性。需要租约判断的调用必须使用支持
        ``updated_at`` 的基础设施实现；不支持时会显式失败，不能猜测时间。
        """
        raise NotImplementedError("GitHub client does not expose comment timestamps.")

    @abstractmethod
    def edit_issue_comment(self, comment_id: int, body: str) -> None:
        """编辑某个 Issue 评论的正文。

        Args:
            comment_id: 目标评论的 numeric ID。
            body: 新的 Markdown 正文。
        """
        ...

    @abstractmethod
    def delete_issue_comment(self, comment_id: int) -> None:
        """删除指定的 Issue 评论。

        Args:
            comment_id: 要删除的 numeric 评论 ID。
        """
        ...

    @abstractmethod
    def comment_pr(self, pr_number: int, body: str) -> None:
        """向某个 Pull Request 发布一条 Markdown 评论。

        Args:
            pr_number: 目标 PR 编号。
            body: 评论正文，支持 Markdown。
        """
        ...

    def set_pull_request_base(self, pr_number: int, base_branch: str) -> None:
        """Retarget a Pull Request's base branch.

        Used by stack convergence: once the upstream branch merges into the
        mainline, the downstream PR's base is moved from ``issue-<upstream>`` to
        the mainline before it is rebased (by the merge queue) and merged.

        This port is intentionally non-abstract (unlike the rest of this
        interface): only stack sequencing needs it, so existing implementers and
        test fakes stay valid, and callers that never declare ``stack`` are
        unaffected. Implementations that support retargeting must override it.

        Args:
            pr_number: Target Pull Request number.
            base_branch: New base branch name (e.g. ``main``).

        Raises:
            NotImplementedError: When the implementation cannot retarget bases.
        """
        raise NotImplementedError

    def mark_pull_request_ready(self, pr_number: int) -> None:
        """将已通过自动合并门禁的 Draft PR 标记为可审阅。

        合并队列只在 PRD 自动合并授权和本地门禁均通过后调用此操作；随后必须重新
        读取 PR 上下文并等待 GitHub checks。该能力保持为可选端口，以兼容不运行
        自动合并队列的旧客户端；不支持时合并队列必须 fail closed。

        Args:
            pr_number: 目标 Pull Request 编号。

        Raises:
            NotImplementedError: 客户端不支持将 Draft PR 转为 Ready。
            RuntimeError: GitHub 调用失败。
        """
        raise NotImplementedError

    def close_pull_request(self, pr_number: int, *, comment: str | None = None) -> None:
        """关闭 Pull Request，并可选写入取代说明。

        批次聚合仅在总 Draft PR 已发布、完整代码树验证通过且必需 GitHub 检查全绿后
        调用。关闭只改变 PR 状态，保留 PR 页面、评论、审查记录、来源分支与 Issue 记录。
        与 :meth:`set_pull_request_base` 一样，此端口保持非抽象：只用到关闭能力的
        聚合实现需要覆盖它；普通调用方不受影响。已关闭 PR 必须按成功空操作处理，供
        部分失败后的聚合重试保持幂等。

        Args:
            pr_number: 要关闭的 Pull Request 编号。
            comment: 可选 Markdown 评论，例如包含总 PR 链接的取代说明。

        Raises:
            NotImplementedError: 客户端实现不支持关闭 PR 时。
            RuntimeError: GitHub 调用失败且并非“已经关闭”的幂等情况时。
        """
        raise NotImplementedError

    @abstractmethod
    def update_pull_request_body(self, pr_number: int, body: str) -> None:
        """整体替换某个 Pull Request 的描述正文。

        用于验证门禁在 PR head 漂移后重置 body 中的人工勾选清单。

        Args:
            pr_number: 目标 PR 编号。
            body: 新的 PR 描述正文，支持 Markdown。
        """
        ...

    @abstractmethod
    def merge_pull_request(
        self, pr_number: int, *, method: str = "squash", expected_head: str | None = None
    ) -> None:
        """Merge a Pull Request using the configured merge method.

        ``method`` only accepts ``"squash"`` for now. Calls requesting any
        other value raise ``ValueError`` so misconfiguration surfaces loudly
        during the first review pass instead of silently merging with the
        wrong strategy.

        The implementation must treat a PR that is already in the desired
        state (e.g. ``"Already merged"``) as a successful no-op so the
        runner can safely re-enter the merge queue after a daemon crash.

        Args:
            pr_number: Target PR number to merge.
            expected_head: 要求远端分支仍指向的提交。
            method: Merge method; ``"squash"`` is the only supported value.

        Raises:
            ValueError: When ``method`` is anything other than ``"squash"``.
            RuntimeError: When the GitHub CLI reports a merge error that
                is not the idempotent-already-merged case.
        """
        ...

    @abstractmethod
    def list_pr_comments(self, pr_number: int) -> list[str]:
        """返回某个 PR 的原始评论正文列表。

        Args:
            pr_number: 目标 PR 编号。

        Returns:
            list[str]: 按时间顺序排列的评论正文（原始文本）列表。
        """
        ...

    @abstractmethod
    def find_open_pr_by_head(self, branch: str, *, require_success: bool = False) -> str | None:
        """若该分支存在开放的 PR，则返回其 URL。

        Args:
            branch: 作为来源（head）的分支名。
            require_success: 要求查询成功；默认保留尽力读取语义。

        Returns:
            str | None: 命中的开放 PR 的 URL；若不存在则返回 ``None``。

        Raises:
            RuntimeError: 严格模式下查询失败或响应结构不完整。
        """
        ...

    @abstractmethod
    def find_merged_pr_by_head(self, branch: str, *, require_success: bool = False) -> str | None:
        """若该分支存在已合并的 PR，则返回其 URL。

        用于检测 squash merge 或 rebase merge 后的分支：这些合并方式
        不会使源分支的提交成为基线分支的祖先，因此需要依赖 PR 状态判断
        分支是否可以安全清理。

        Args:
            branch: 作为来源（head）的分支名。
            require_success: 要求查询成功；默认保留尽力读取语义。

        Returns:
            str | None: 命中的已合并 PR 的 URL；若不存在则返回 ``None``。

        Raises:
            RuntimeError: 严格模式下查询失败或响应结构不完整。
        """
        ...

    @abstractmethod
    def get_remote_base_sha(self, remote: str, base_branch: str) -> str:
        """返回远端基线分支（base branch）的 SHA。

        Args:
            remote: 远端名称，例如 ``origin``。
            base_branch: 基线分支名。

        Returns:
            str: 该远端基线分支当前指向的提交 SHA。
        """
        ...

    @abstractmethod
    def get_issue(self, issue_number: int) -> IssueSummary:
        """返回指定 Issue 编号的摘要信息。

        Args:
            issue_number: 目标 Issue 编号。

        Returns:
            IssueSummary: Issue 摘要信息。
        """
        ...

    @abstractmethod
    def list_issues_by_label(
        self, label: str | None, limit: int, state: str = "all"
    ) -> list[IssueSummary]:
        """按标签列出 Issue，可跨 open/closed 状态。

        Args:
            label: 要筛选的标签名；为 ``None`` 表示不过滤标签。
            limit: 返回结果的最大数量上限。
            state: Issue 状态筛选，``"open"``、``"closed"`` 或 ``"all"``。

        Returns:
            list[IssueSummary]: 满足条件的 Issue 摘要列表。
        """
        ...

    def list_repository_items(self, *, state: str = "open") -> list[IssueSummary]:
        """列出仓库 Issue 与 PR 的完整正文，用于显式标记迁移。

        默认实现保留已有端口适配器的兼容性；支持迁移的客户端必须返回完整分页结果，
        并在读取失败时抛错，不能把不完整结果当成空仓库。
        """
        raise NotImplementedError

    def get_authenticated_login(self) -> str | None:
        """返回当前已认证托管账号的登录名；不支持或无法识别时返回 ``None``。"""
        return None

    @abstractmethod
    def list_pull_requests_for_issue(
        self, repo: str, issue_number: int
    ) -> list[PullRequestSummary]:
        """List Pull Requests that reference or close the given Issue.

        Args:
            repo: Repository identifier in ``owner/name`` form.
            issue_number: Issue number whose linked PRs should be
                returned.

        Returns:
            list[PullRequestSummary]: PRs linked to the Issue, sorted by
            state then PR number. An Issue with no linked PRs returns an
            empty list.
        """
        ...
