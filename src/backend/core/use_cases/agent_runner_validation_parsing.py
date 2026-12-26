"""Realistic Validation 的 Markdown 解析与 prompt 文本构造。

从 :mod:`agent_runner_validation` 拆出的第一块（"validators"）：把 PRD / Issue
body 里的 ``Realistic Validation`` 清单、``Validation Waiver`` 与
``Evidence Format Waiver`` 声明解析出来，并据此判定该 Issue 是否要求验证、
以及生成注入给 Agent 的执行指令。

这里只做**文本进、文本出**——不碰文件系统、不跑子进程、不读证据目录。证据
目录的隔离与强制在 :mod:`agent_runner_validation` 本体，PR body 勾选清单在
:mod:`agent_runner_validation_checklist`。
"""

from __future__ import annotations

import logging
import re

import yaml

from backend.core.shared.models.agent_runner import (
    DEFAULT_VALIDATION_EVIDENCE_DIR,
    AppConfig,
    IssueSummary,
)
from backend.core.shared.prd_machine_contract import PRD_MACHINE_CONTRACT_POINTER
from backend.core.use_cases.agent_runner_structured_evidence import (
    build_structured_evidence_prompt_suffix,
    format_structured_evidence_marker,
    has_structured_evidence_marker,
)

_logger = logging.getLogger(__name__)

_VALIDATION_SECTION_TITLE = "realistic validation"
_VALIDATION_SECTION_HEADER_RE = re.compile(
    r"^(?:\d+(?:\.\d+)*\.?\s+)?" + re.escape(_VALIDATION_SECTION_TITLE),
    re.IGNORECASE,
)
_WAIVER_LINE_PATTERN = re.compile(
    r"^[-*\s]*Validation Waiver[:：]\s*(?P<reason>.+)$",
    re.IGNORECASE,
)
_WAIVER_MARKER_PATTERN = re.compile(
    r"<!--\s*kc:validation-waived(?:\s+reason=\"(?P<reason>[^\"]*)\")?\s*-->"
)
_FORMAT_WAIVER_LINE_PATTERN = re.compile(
    r"^[-*\s]*Evidence Format Waiver[:：]\s*(?P<reason>.+)$",
    re.IGNORECASE,
)
_FORMAT_WAIVER_MARKER_PATTERN = re.compile(
    r"<!--\s*kc:evidence-format-waived(?:\s+reason=\"(?P<reason>[^\"]*)\")?\s*-->"
)

EVIDENCE_ORACLE_SUBDIR = "scripts"
"""证据目录下存放 RV oracle 脚本的子目录名。

定义在这里而不是 :mod:`agent_runner_validation`,是因为 prompt 文本要用它,
而依赖方向只能是 validation -> parsing;放反了会成环。
"""

# ---------------------------------------------------------------------------
# Markdown 解析：Realistic Validation 清单与 Waiver 声明
# ---------------------------------------------------------------------------


def _iterate_validation_section_lines(markdown_text: str) -> list[str]:
    """Return the lines inside the Realistic Validation section.

    接受任意级别的 Markdown 标题（PRD 用 ``###``、Issue body 用 ``##``），
    支持多级编号前缀（``7.6 Realistic Validation Plan``），标题文本以
    ``Realistic Validation`` 开头（大小写不敏感）即进入小节，遇到同级或
    更高级标题退出。围栏代码块（``` fenced）内的行按内容收集、不当作标题
    解析——否则 YAML 注释行（``# ...``）会被误判为标题而提前截断小节。
    """
    section_lines: list[str] = []
    section_heading_level = 0
    in_code_fence = False
    for line in markdown_text.splitlines():
        stripped_line = line.strip()
        if stripped_line.startswith("```"):
            in_code_fence = not in_code_fence
            if section_heading_level:
                section_lines.append(line)
            continue
        if not in_code_fence:
            heading_match = re.match(r"^(#{1,6})\s+(.*)$", stripped_line)
            if heading_match:
                heading_level = len(heading_match.group(1))
                heading_text = heading_match.group(2).strip().lower()
                if section_heading_level:
                    if heading_level <= section_heading_level:
                        break
                    section_lines.append(line)
                    continue
                if _VALIDATION_SECTION_HEADER_RE.match(heading_text):
                    section_heading_level = heading_level
                continue
        if section_heading_level:
            section_lines.append(line)
    return section_lines


class ValidationOracleBlockError(ValueError):
    """Raised when the RV section carries a ```yaml fence that is not a valid oracle.

    合法的 oracle 块必须是**顶层 YAML 序列**，每项为含非空 ``id`` 与
    ``behavior`` 的 mapping。块存在却结构不符属于「不可解析」——按 prd skill
    契约应当大声失败，绝不能静默退化成「无清单」（那会连带关掉整个证据门禁）。
    """


def _extract_rv_oracle_entries(section_lines: list[str]) -> list[dict[str, object]]:
    """Deterministically parse the structured YAML oracle block.

    在 Realistic Validation 小节内定位第一个 ```yaml 围栏，``yaml.safe_load``
    后要求是一个非空的 mapping 列表且每项含 ``id`` 与 ``behavior``。

    三态语义：
    - 小节内**无** ```yaml 围栏 → 返回空列表（调用方回退旧式 checkbox 解析）；
    - 围栏存在且结构合法 → 返回条目；
    - 围栏存在但解析失败 / 顶层非序列 / 条目缺字段 → 抛
      :class:`ValidationOracleBlockError`（不再静默返回空列表）。

    本函数不引入 LLM，纯确定性解析。
    """
    fence_open = False
    yaml_lines: list[str] = []
    for line in section_lines:
        stripped_line = line.strip()
        if stripped_line.startswith("```"):
            if fence_open:
                break
            if stripped_line.lower().startswith("```yaml"):
                fence_open = True
            continue
        if fence_open:
            yaml_lines.append(line)
    if not yaml_lines:
        return []
    try:
        parsed_block = yaml.safe_load("\n".join(yaml_lines))
    except yaml.YAMLError as exc:
        raise ValidationOracleBlockError(
            "RV oracle YAML block is present but failed to parse."
        ) from exc
    if not isinstance(parsed_block, list):
        raise ValidationOracleBlockError(
            "RV oracle YAML block must be a top-level sequence of `id`/`behavior` "
            f"mappings, got {type(parsed_block).__name__}. A global key such as a "
            "`failure_triage:` note belongs *beneath* the block, outside the fence."
        )
    oracle_entries: list[dict[str, object]] = []
    for index, entry in enumerate(parsed_block, start=1):
        if not isinstance(entry, dict) or not entry.get("id") or not entry.get("behavior"):
            raise ValidationOracleBlockError(
                f"RV oracle entry #{index} must be a mapping with non-empty `id`/`behavior`."
            )
        oracle_entries.append(entry)
    return oracle_entries


def assert_realistic_validation_oracle_valid(markdown_text: str) -> None:
    """Raise :class:`ValidationOracleBlockError` for a malformed RV oracle block.

    供物化路径（PRD → Issue）大声失败用：块缺失不算错（合法回退），块存在却
    不可解析才报错。运行期提取（:func:`extract_realistic_validation_items`）
    不抛异常，只记 ERROR，避免把数据问题升级成在途 Issue 硬失败。

    Args:
        markdown_text: PRD 全文或 Issue body。

    Raises:
        ValidationOracleBlockError: 小节存在 ```yaml 围栏但内容不是合法 oracle。
    """
    _extract_rv_oracle_entries(_iterate_validation_section_lines(markdown_text))


def extract_realistic_validation_items(markdown_text: str) -> list[str]:
    """Extract validation checklist items from the Realistic Validation section.

    优先解析结构化 YAML oracle 块（每项 ``id`` + ``behavior``），映射为规范化
    复选框 ``- [ ] <id>: <behavior>``；无 oracle 块时回退解析旧式 ``- [ ]``
    checkbox 行。勾选状态一律规范化为未勾选，因为清单代表的是*待人工确认*项。

    Args:
        markdown_text: PRD 全文或 Issue body。

    Returns:
        规范化后的 Markdown 复选框行列表；无小节或无条目时为空列表。
    """
    section_lines = _iterate_validation_section_lines(markdown_text)
    try:
        oracle_entries = _extract_rv_oracle_entries(section_lines)
    except ValidationOracleBlockError as exc:
        # 运行期不硬失败，但绝不静默：块存在却不可解析必须出现在日志里，
        # 否则会退化成「无清单」并连带关掉证据门禁（Issue #191）。物化路径
        # 用 assert_realistic_validation_oracle_valid 做大声失败。
        _logger.error("RV oracle block present but invalid; falling back: %s", exc)
        oracle_entries = []
    if oracle_entries:
        return [f"- [ ] {entry['id']}: {entry['behavior']}" for entry in oracle_entries]
    checklist_items: list[str] = []
    for section_line in section_lines:
        stripped_line = section_line.strip()
        if re.match(r"^- \[[ xX]\]", stripped_line):
            checklist_items.append(re.sub(r"^- \[[ xX]\]", "- [ ]", stripped_line))
    return checklist_items


def extract_validation_waiver_reason(markdown_text: str) -> str | None:
    """Extract an explicit ``Validation Waiver: <reason>`` declaration.

    只接受 Realistic Validation 小节内的显式声明行，不做自然语言推断。

    Returns:
        豁免理由文本；无显式声明时返回 ``None``。
    """
    for section_line in _iterate_validation_section_lines(markdown_text):
        waiver_match = _WAIVER_LINE_PATTERN.match(section_line.strip())
        if waiver_match:
            return waiver_match.group("reason").strip()
    return None


def format_validation_waiver_marker(reason: str) -> str:
    """Format the hidden waiver marker for an Issue body."""
    sanitized_reason = reason.replace('"', "'").replace("\n", " ").strip()
    return f'<!-- kc:validation-waived reason="{sanitized_reason}" -->'


def has_validation_waiver_marker(text: str) -> bool:
    """Return True when the text carries an kc:validation-waived marker."""
    return _WAIVER_MARKER_PATTERN.search(text) is not None


def extract_evidence_format_waiver_reason(markdown_text: str) -> str | None:
    """Extract an ``Evidence Format Waiver: <reason>`` declaration.

    与 :func:`extract_validation_waiver_reason` 同型：只接受 Realistic
    Validation 小节内的显式声明行。该豁免只关闭逐项格式对账，证据本身
    仍然必须存在。

    Returns:
        豁免理由文本；无显式声明时返回 ``None``。
    """
    for section_line in _iterate_validation_section_lines(markdown_text):
        format_waiver_match = _FORMAT_WAIVER_LINE_PATTERN.match(section_line.strip())
        if format_waiver_match:
            return format_waiver_match.group("reason").strip()
    return None


def format_evidence_format_waiver_marker(reason: str) -> str:
    """Format the hidden evidence-format waiver marker for an Issue body."""
    sanitized_reason = reason.replace('"', "'").replace("\n", " ").strip()
    return f'<!-- kc:evidence-format-waived reason="{sanitized_reason}" -->'


def has_evidence_format_waiver_marker(text: str) -> bool:
    """Return True when the text carries an kc:evidence-format-waived marker."""
    return _FORMAT_WAIVER_MARKER_PATTERN.search(text) is not None


def evidence_format_check_required(issue_body: str, config: AppConfig) -> bool:
    """Return True when per-item evidence format matching should run.

    配置 ``validation.evidence_format_check = false`` 全局关闭；Issue body
    带 ``kc:evidence-format-waived`` marker（来自 PRD 的 Evidence Format
    Waiver 声明）按任务关闭。
    """
    if not config.validation.evidence_format_check:
        return False
    return not has_evidence_format_waiver_marker(issue_body)


def build_issue_validation_section(
    *,
    checklist_items: list[str],
    waiver_reason: str | None,
    format_waiver_reason: str | None = None,
    language: str = "zh-CN",
    structured_evidence: bool = True,
    evidence_dir: str = DEFAULT_VALIDATION_EVIDENCE_DIR,
) -> str:
    """Build the deterministic ``## Realistic Validation`` Issue body block.

    与 AI 生成正文无关的确定性物化：waiver 优先（出现 marker、无清单），
    否则输出未勾选清单与证据要求说明；PRD 声明了 Evidence Format Waiver
    时附带格式豁免 marker（证据仍必须存在，仅跳过逐项格式对账）。

    当 ``structured_evidence`` 为 true 且存在 checklist 时，在区块开头附加
    ``kc:structured-evidence`` hidden marker。

    Args:
        checklist_items: 规范化后的验收清单行。
        waiver_reason: 整体验免理由；非 ``None`` 时输出豁免块。
        format_waiver_reason: 逐项格式对账的豁免理由。
        language: 固定标签语言。
        structured_evidence: 是否物化结构化证据 marker。
        evidence_dir: 该 Issue 的证据目录仓库相对路径（调用方按 PRD stem
            解析；格式细则由 prd skill 的 Machine Contract 承载）。
    """
    structured_marker = ""
    if structured_evidence and checklist_items and waiver_reason is None:
        structured_marker = format_structured_evidence_marker(language) + "\n\n"

    if waiver_reason is not None:
        section_lines = [
            "## Realistic Validation",
            "",
        ]
        if structured_marker:
            section_lines.append(structured_marker.rstrip())
            section_lines.append("")
        section_lines.extend(
            [
                format_validation_waiver_marker(waiver_reason),
                "",
                f"Validation waived by operator: {waiver_reason}",
            ]
        )
        return "\n".join(section_lines)

    format_waiver_lines: list[str] = []
    if format_waiver_reason is not None:
        format_waiver_lines = [
            format_evidence_format_waiver_marker(format_waiver_reason),
            "",
            f"Evidence format matching waived by operator: {format_waiver_reason}",
            "",
        ]
    return "\n".join(
        [
            "## Realistic Validation",
            "",
            structured_marker,
            *format_waiver_lines,
            "The executing agent MUST run each item through the real entry "
            "point and save evidence under "
            f"`{evidence_dir}/` in the worktree. The runner refuses to publish "
            "without evidence. "
            f"{PRD_MACHINE_CONTRACT_POINTER}",
            "",
            *checklist_items,
        ]
    )


def validation_required(issue_body: str, config: AppConfig) -> bool:
    """Return True when the Issue demands evidence-backed validation."""
    if not config.validation.enabled:
        return False
    if has_validation_waiver_marker(issue_body):
        return False
    return bool(extract_realistic_validation_items(issue_body))


def build_validation_prompt_line(
    issue: IssueSummary,
    config: AppConfig,
    *,
    evidence_dir: str | None = None,
) -> str:
    """Build the execution-prompt instruction enforcing real validation.

    格式约定（rv-id 命名、截图分工、证据目录布局）由 prd skill 的 Machine
    Contract 承载，这里只保留 runner 门禁语义。契约指针刻意不在本行复述：
    它由 PRD 块（``_build_prd_closeout_instruction``）与 Issue body 的
    Realistic Validation 区块各携带一次，同一 prompt 里重复注入会让
    "唯一出处"滑回复述。

    Args:
        issue: 当前 Issue。
        config: 运行配置。
        evidence_dir: 已解析的证据目录仓库相对路径（调用方用
            ``resolve_issue_evidence_relpath`` 计算）；为 ``None`` 时使用
            配置根目录。

    Returns:
        指令文本；该 Issue 不要求证据时返回空字符串。
    """
    if not validation_required(issue.body, config):
        return ""
    evidence_dir_text = evidence_dir or config.validation.evidence_dir.strip("/")
    if evidence_format_check_required(issue.body, config):
        enforcement_text = (
            "The runner checks evidence against the checklist before "
            "publishing: every item must have its own evidence file, and "
            "when an item names an evidence format, a file with a matching "
            "suffix is required. "
        )
    else:
        enforcement_text = "The runner refuses to publish when the evidence directory is empty. "
    prompt_parts = [
        "Realistic Validation is MANDATORY for this Issue: actually execute "
        "every item of the Realistic Validation checklist through the real "
        "entry points (not only unit tests), and save one evidence file per "
        f"item into `{evidence_dir_text}/` inside the worktree, following the "
        "prd skill's Machine Contract for naming and layout. "
        "Work incrementally: run and capture the checklist items one at a "
        "time, writing each item's evidence file immediately after its real "
        "run passes — do not build the complete harness for every item "
        "before producing the first evidence file. "
        f"{enforcement_text}"
        "Do not substitute the real entry point an item describes with "
        "fakes, mocks, or TestClient. Never capture secrets in evidence files. "
        "EVERY RV script — evidence capture, temporary setup, and reproducible "
        "oracles referenced by an `evidence.json` command alike — belongs under "
        f"`{evidence_dir_text}/{EVIDENCE_ORACLE_SUBDIR}/` and must never enter "
        "the code diff: the runner rejects any RV script in the change set, "
        "whatever the PRD asks for. These scripts are uploaded to the evidence "
        "branch for reviewers, so they must not contain secrets either."
    ]
    if has_structured_evidence_marker(issue.body):
        structured_suffix = build_structured_evidence_prompt_suffix(config.validation.language)
        prompt_parts.append(structured_suffix.format(evidence_dir=evidence_dir_text))
    return " ".join(prompt_parts)
