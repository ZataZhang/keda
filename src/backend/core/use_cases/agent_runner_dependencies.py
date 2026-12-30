"""Issue dependency gate for agent runner.

本模块实现 Issue 依赖门禁的解析、判定与等待副作用：

- ``parse_dependency_marker``：解析 Issue body 中的 ``kc:depends-on`` marker。
- ``parse_delivery_dependencies``：解析 PRD 中工具无关的 ``Delivery Dependencies`` 小节。
- ``evaluate_dependencies``：查询 GitHub 实时状态，判定依赖是否满足。
- ``mark_dependency_waiting``：为未满足依赖的 Issue 添加 ``agent/waiting`` label
  并在阻塞原因变化时写去重 comment。
"""

from __future__ import annotations

import hashlib
import logging
import re

from backend.core.shared.interfaces.agent_runner import IGitHubClient
from backend.core.shared.markdown_code_fence import strip_code_fences
from backend.core.shared.models.agent_runner import (
    DeliveryDependencyDeclaration,
    DependencyBlocker,
    DependencyDeclaration,
    DependencyReference,
    DependencyVerdict,
    IssueSummary,
    LabelConfig,
)
from backend.core.shared.models.readiness import Readiness
from backend.core.use_cases.issue_workspace import issue_branch_candidates

_logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Marker regexes (same style as agent_runner_events.py)
# ---------------------------------------------------------------------------

_DEPENDENCY_OPEN = re.compile(r"<!--\s*kc:depends-on(?=\s)")
_DEPENDS_ON_MARKER_PATTERN = re.compile(_DEPENDENCY_OPEN.pattern + r"(?P<body>[^<>]*?)-->")

_DEPENDENCY_WAIT_MARKER_PATTERN = re.compile(
    r"<!--\s*kc:dependency-wait\s+" r"blockers=(?P<blockers>[^\s>]+)" r"\s*-->"
)

# ---------------------------------------------------------------------------
# PRD "Delivery Dependencies" section parsing
# ---------------------------------------------------------------------------

_DELIVERY_DEPENDENCIES_HEADING_RE = re.compile(
    r"^(?P<heading>#{2,6})[ \t]+(?:\d+\.[ \t]+)?Delivery Dependencies[ \t]*\r?$",
    re.IGNORECASE,
)
_MARKDOWN_HEADING_RE = re.compile(r"^(?P<heading>#{1,6})[ \t]+")

_DELIVERY_FIELD_RE = re.compile(
    r"^-\s+(?!(?i:https?|restricted):)(?P<key>[A-Za-z/\s]+?)\s*:\s*(?P<value>.*?)\s*$"
)
_DELIVERY_LIST_ITEM_RE = re.compile(r"^\s+-\s+(?P<value>.*?)\s*$")
_DELIVERY_CODE_SPAN_RE = re.compile(r"`([^`]+)`")
_DELIVERY_ISSUE_PREFIX_RE = re.compile(r"#?\d+(?=$|[\s,;，；()（）])")
_DELIVERY_ISSUE_TOKEN_RE = re.compile(r"#?\d+")
# 未绑定主机的 owner/repo#N 不能回退成本仓编号。
_EXTERNAL_REF_RE = re.compile(r"restricted:|://|(?i:\bgithub\.com/)|(?<![\w.-])[\w.-]+/[\w.-]+#\d+")
_CONDITION_KEY_RE = re.compile(r"(?<!\S)condition(?=$|[\s:：=])", re.IGNORECASE)
# 在拆分逗号或移除行内代码前识别检查，避免带参数的条件被当作说明吞掉。
_PROBE_CALL_RE = re.compile(
    r"(?<![\w.-])(?:(?:released|deployed|custom)\s*\(|[a-z_][\w.-]*\()",
    re.IGNORECASE | re.ASCII,
)
_DELIVERY_ISSUE_URL_RE = re.compile(
    r"restricted:(?P<alias>[0-9a-f]{32})(?=$|\s)|https?://github\.com/(?!\.{1,2}/)(?P<owner>[A-Za-z0-9_.-]+)/"
    r"(?!\.{1,2}/)(?P<repository>[A-Za-z0-9_.-]+)/issues/(?P<number>[1-9]\d*)(?=$|\s)",
    re.IGNORECASE | re.ASCII,
)
_DELIVERY_PRD_STEM_RE = re.compile(r"P\d+-[A-Za-z0-9_.-]+")
_DELIVERY_PRD_PATH_RE = re.compile(
    r"(?P<path>(?:[A-Za-z0-9_.-]+/)*[A-Za-z0-9_.-]+\.md)" r"(?=$|[\s,;，；()（）])"
)
_NONE_DEPENDENCY_VALUES = {"", "none", "n/a", "na", "-"}
_DELIVERY_FIELD_ALIASES = {
    "depends_on_tasks/issues": "depends_on_issues",
    "depends_on_tasks": "depends_on_issues",
    "depends_on_issues": "depends_on_issues",
    "gate_type": "gate_type",
    "gate": "gate_type",
    "sequence": "sequence",
    "notes": "notes",
    "note": "notes",
}


def parse_delivery_dependencies(
    prd_text: str, *, infer_sequence: bool = True
) -> DeliveryDependencyDeclaration:
    """Parse the structured ``Delivery Dependencies`` section from a PRD.

    Only structured fields are accepted; free-form prose is ignored.
    匹配到标题后会把更低级标题作为小节内容，仅在同级或更高级标题处结束。
    小节里的围栏代码块是示例，不参与字段解析，也不会触发未知字段报错。

    Args:
        prd_text: Full PRD Markdown text.
        infer_sequence: 是否根据 PRD 引用数填入默认策略。创建 Issue 时关闭此选项，
            缺省策略保留为空字符串，待上游编号全部解析后再推导。

    Returns:
        Parsed delivery dependency declaration.
    """
    section_texts = _delivery_dependencies_section_texts(prd_text)
    if not section_texts:
        return DeliveryDependencyDeclaration(sequence="via-main" if infer_sequence else "")
    section_text = section_texts[0]

    field_values: dict[str, list[str]] = {
        "depends_on_issues": [],
        "gate_type": [],
        "sequence": [],
        "notes": [],
    }
    current_key = ""

    for line in section_text.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        if stripped.startswith(("- https://", "- http://", "- restricted:")):
            if current_key == "depends_on_issues":
                field_values[current_key].append(stripped[2:].strip())
            continue
        field_match = _DELIVERY_FIELD_RE.match(stripped)
        if field_match:
            raw_key = field_match.group("key").strip()
            key = _normalize_delivery_field_key(raw_key)
            current_key = key
            value = field_match.group("value").strip()
            if value:
                field_values[key].append(value)
            continue

        list_item_match = _DELIVERY_LIST_ITEM_RE.match(line)
        if list_item_match and current_key in (
            "depends_on_issues",
            "notes",
        ):
            value = list_item_match.group("value").strip()
            if value:
                field_values[current_key].append(value)

    depends_on_issues, depends_on_prds, references, has_unsupported_references = (
        _parse_issue_or_prd_refs(field_values["depends_on_issues"])
    )
    gate_type = _parse_optional_scalar(field_values["gate_type"]) or "none"
    sequence = _parse_optional_scalar(field_values["sequence"])
    if not sequence and infer_sequence:
        reference_count = len(depends_on_issues) + len(depends_on_prds) + len(references)
        sequence = "stack" if reference_count == 1 and not references else "via-main"
    notes = " ".join(field_values["notes"]).strip()

    normalized_gate = gate_type.lower()
    if normalized_gate and normalized_gate not in ("none", "soft", "hard"):
        raise ValueError(
            f"Invalid 'Gate type' in Delivery Dependencies: {gate_type!r}. "
            "Expected one of: none, soft, hard."
        )

    normalized_sequence = sequence.lower()
    if normalized_sequence and normalized_sequence not in ("via-main", "stack"):
        raise ValueError(
            f"Invalid 'Sequence' in Delivery Dependencies: {sequence!r}. "
            "Expected one of: via-main, stack."
        )

    return DeliveryDependencyDeclaration(
        depends_on_issues=tuple(depends_on_issues),
        depends_on_prds=tuple(depends_on_prds),
        gate_type=normalized_gate or "none",
        sequence=normalized_sequence,
        notes=notes,
        references=references,
        has_unsupported_references=has_unsupported_references,
    )


def default_dependency_sequence(issue_numbers: tuple[int, ...]) -> str:
    """按上游数量选择默认接续策略。"""
    return "stack" if len(set(issue_numbers)) == 1 else "via-main"


def validate_delivery_dependencies_not_dropped(
    prd_text: str,
    declaration: DeliveryDependencyDeclaration,
    *,
    prd_path: str,
) -> None:
    """在 Issue 创建前拒绝非空依赖声明被解析成空结果。

    Args:
        prd_text: 完整 PRD Markdown 正文。
        declaration: 已解析的依赖声明。
        prd_path: 用于报错的 PRD 仓库相对路径。

    Raises:
        ValueError: PRD 声明了非 ``none`` 依赖但解析结果无引用，或后续依赖小节会被丢弃。
    """
    scannable_text = strip_code_fences(prd_text)
    section_spans = _delivery_dependencies_section_spans(scannable_text)
    declaration_has_dependencies = bool(
        declaration.depends_on_issues
        or declaration.depends_on_prds
        or declaration.references
        or declaration.has_unsupported_references
    )
    if not declaration_has_dependencies:
        # 只扫解析器没有覆盖的区域：小节内的声明由 parse 负责，小节外的声明
        # 说明标题写法没被认出。正文其余位置（示例、验证计划）不算声明。
        unmatched_text = _text_outside_spans(scannable_text, section_spans)
        if _declares_non_none_dependency(unmatched_text):
            raise ValueError(
                f"PRD '{prd_path}' declares a non-none 'Depends on tasks/issues' value "
                "outside any parsed 'Delivery Dependencies' section, but no dependency "
                "references were parsed. Check the Delivery Dependencies "
                "section heading and dependency field."
            )

    for section_index, (body_start, body_end) in enumerate(section_spans):
        if section_index == 0:
            continue
        if _declares_non_none_dependency(scannable_text[body_start:body_end]):
            raise ValueError(
                f"PRD '{prd_path}' declares dependencies in multiple 'Delivery Dependencies' "
                "sections, but dependencies after the first section were not parsed. "
                "Consolidate dependency references into one section."
            )


def _declares_non_none_dependency(markdown_text: str) -> bool:
    """文本中是否声明了非 ``none`` 的依赖字段值。"""
    return any(
        dependency_value.strip().lower() not in _NONE_DEPENDENCY_VALUES
        for dependency_value in _delivery_dependency_field_values(markdown_text)
    )


def _text_outside_spans(markdown_text: str, body_spans: list[tuple[int, int]]) -> str:
    """返回区间列表未覆盖的正文；区间边界都落在行首，拼接不会切断任何一行。"""
    uncovered_texts: list[str] = []
    scan_offset = 0
    for body_start, body_end in body_spans:
        uncovered_texts.append(markdown_text[scan_offset:body_start])
        scan_offset = max(scan_offset, body_end)
    uncovered_texts.append(markdown_text[scan_offset:])
    return "".join(uncovered_texts)


def _delivery_dependency_field_values(markdown_text: str) -> list[str]:
    """提取 Markdown 文本中的依赖字段值及其列表续行。"""
    dependency_values: list[str] = []
    current_field_is_dependency = False

    for line in markdown_text.splitlines():
        stripped_line = line.strip()
        if not stripped_line or stripped_line.startswith("#"):
            continue

        field_match = _DELIVERY_FIELD_RE.match(stripped_line)
        if field_match:
            normalized_field_key = field_match.group("key").strip().lower().replace(" ", "_")
            current_field_is_dependency = (
                _DELIVERY_FIELD_ALIASES.get(normalized_field_key) == "depends_on_issues"
            )
            if current_field_is_dependency:
                dependency_values.append(field_match.group("value").strip())
            continue

        list_item_match = _DELIVERY_LIST_ITEM_RE.match(line)
        if list_item_match and current_field_is_dependency:
            dependency_values.append(list_item_match.group("value").strip())

    return dependency_values


def _delivery_dependencies_section_texts(prd_text: str) -> list[str]:
    """返回独立 Delivery Dependencies 小节正文，保留嵌套同名子标题。"""
    scannable_text = strip_code_fences(prd_text)
    return [
        scannable_text[body_start:body_end]
        for body_start, body_end in _delivery_dependencies_section_spans(scannable_text)
    ]


def _delivery_dependencies_section_spans(scannable_text: str) -> list[tuple[int, int]]:
    """线性扫描标题，返回每个独立小节的 ``[正文起点, 正文终点)`` 偏移区间。

    入参必须是 :func:`strip_code_fences` 处理过的文本，围栏里的假标题才不会被当成
    边界。同名子标题层级更深，留在父小节正文里；同级或更高级标题才关闭小节。
    """
    body_spans: list[tuple[int, int]] = []
    section_body_start = -1
    section_heading_level = 0
    line_start_offset = 0

    for line in scannable_text.splitlines(keepends=True):
        heading_match = _MARKDOWN_HEADING_RE.match(line)
        if heading_match:
            heading_level = len(heading_match.group("heading"))
            if section_body_start >= 0 and heading_level <= section_heading_level:
                body_spans.append((section_body_start, line_start_offset))
                section_body_start = -1
            if section_body_start < 0 and _DELIVERY_DEPENDENCIES_HEADING_RE.match(line):
                section_heading_level = heading_level
                section_body_start = line_start_offset + len(line)
        line_start_offset += len(line)

    if section_body_start >= 0:
        body_spans.append((section_body_start, len(scannable_text)))
    return body_spans


def _normalize_delivery_field_key(raw_key: str) -> str:
    """Normalize a structured Delivery Dependencies field name.

    ``Group`` / ``Depends on groups`` 是已移除的任务组旧字段：定向报错而不再
    静默忽略，避免旧格式被复用时依赖被无声丢掉。
    """
    key = raw_key.strip().lower().replace(" ", "_")
    if key in ("group", "depends_on_groups", "depends_on_group"):
        raise ValueError(
            f"Legacy field in Delivery Dependencies: {raw_key!r}. "
            "Task-group dependencies were removed; express the dependency "
            "with GitHub Issue numbers under 'Depends on tasks/issues' "
            "(for example '#42')."
        )
    if key in _DELIVERY_FIELD_ALIASES:
        return _DELIVERY_FIELD_ALIASES[key]
    raise ValueError(
        f"Unknown field in Delivery Dependencies: {raw_key!r}. "
        "Expected one of: Depends on tasks/issues, Gate type, Sequence, Notes. "
        "Only structured fields written as direct bullets of a 'Delivery Dependencies' "
        "section are read: a sub-heading under it still belongs to the section, so put "
        "unrelated content under its own heading, and fenced code blocks are treated as "
        "examples rather than declarations."
    )


def _parse_optional_scalar(values: list[str]) -> str:
    """Return the first non-empty non-placeholder scalar value."""
    for value in values:
        item = value.strip()
        if item.lower() in _NONE_DEPENDENCY_VALUES:
            continue
        return item
    return ""


def _parse_issue_or_prd_refs(
    values: list[str],
) -> tuple[list[int], list[str], tuple[DependencyReference, ...], bool]:
    """Extract issue numbers and PRD references from dependency values.

    Accepts ``#42`` or plain ``42`` as GitHub Issue references. Other non-empty
    values are preserved as PRD path/name references for Issue creation time,
    where they can be resolved with repository context and actionable errors.
    """
    numbers: list[int] = []
    prd_refs: list[str] = []
    references: list[DependencyReference] = []
    unsupported_references = False
    for raw_dependency_value in values:
        for dependency_ref in _extract_dependency_reference_tokens(raw_dependency_value):
            if re.fullmatch(r"#?\d+", dependency_ref):
                try:
                    numbers.append(int(dependency_ref.lstrip("#")))
                except ValueError:
                    unsupported_references = True
                continue
            parts = dependency_ref.split()
            issue_url_match = _DELIVERY_ISSUE_URL_RE.fullmatch(parts[0])
            if issue_url_match:
                try:
                    references.append(_parse_issue_reference(issue_url_match, parts[1:]))
                except ValueError:
                    unsupported_references = True
                continue
            if _EXTERNAL_REF_RE.search(dependency_ref) or dependency_ref.lower().startswith(
                "condition="
            ):
                unsupported_references = True
                continue
            prd_refs.append(dependency_ref)
    return numbers, prd_refs, merge_dependency_references(tuple(references)), unsupported_references


def merge_dependency_references(
    *reference_groups: tuple[DependencyReference, ...],
) -> tuple[DependencyReference, ...]:
    """按稳定 URL 身份合并依赖并拒绝同一边的条件冲突。

    Args:
        reference_groups: 来自结构化 PRD 字段或兼容 marker 的依赖引用组。

    Returns:
        去重且保留首次声明顺序的依赖引用。

    Raises:
        ValueError: 同一仓库与 Issue 被声明为不同放行条件。
    """
    merged_references: dict[tuple[str, str, str, int], DependencyReference] = {}
    for reference_group in reference_groups:
        for reference in reference_group:
            identity = reference.issue_key
            prior_reference = merged_references.get(identity)
            if prior_reference and (prior_reference.condition, prior_reference.readiness) != (
                reference.condition,
                reference.readiness,
            ):
                raise ValueError(
                    "Conflicting release conditions were declared for the same GitHub Issue dependency."
                )
            merged_references[identity] = reference
    return tuple(merged_references.values())


def _parse_issue_reference(url_match: re.Match[str], terms: list[str]) -> DependencyReference:
    """复用 PRD 和隐藏标记的编号转换与逐边条件校验。"""
    condition = "merged"
    if terms and terms[0].lower().startswith("condition="):
        condition = terms.pop(0).split("=", 1)[1].lower()
    readiness = Readiness.parse(terms)
    if alias := url_match.group("alias"):
        return DependencyReference("restricted", "local", alias.lower(), 1, condition, readiness)
    return DependencyReference(
        host="github.com",
        owner=url_match.group("owner"),
        repository=url_match.group("repository"),
        issue_number=int(url_match.group("number")),
        condition=condition,
        readiness=readiness,
    )


def _extract_dependency_reference_tokens(raw_dependency_value: str) -> list[str]:
    """Extract structured dependency references from one field/list value."""
    stripped_dependency_value = raw_dependency_value.strip()
    if stripped_dependency_value.lower() in _NONE_DEPENDENCY_VALUES:
        return []

    if _PROBE_CALL_RE.search(stripped_dependency_value):
        # 参数内的逗号不能分隔边。只有新引用的开头才能结束上一条声明。
        segments = re.split(
            r"[,;，；]\s*(?=(?:https?://|restricted:|#?\d+\b|P\d+-|tasks/))",
            stripped_dependency_value,
        )
        if len(segments) > 1:
            return [
                token
                for segment in segments
                for token in _extract_dependency_reference_tokens(segment)
            ]
        return (
            [stripped_dependency_value]
            if _DELIVERY_ISSUE_URL_RE.match(stripped_dependency_value)
            else ["condition="]
        )

    # 先还原行内链接，避免条件与链接被 Markdown 分隔后丢失。
    stripped_dependency_value = _DELIVERY_CODE_SPAN_RE.sub(
        lambda span: (
            span[1]
            if _EXTERNAL_REF_RE.search(span[1]) or _CONDITION_KEY_RE.match(span[1].strip())
            else span[0]
        ),
        stripped_dependency_value,
    )
    code_span_refs = [
        match.group(1).strip()
        for match in _DELIVERY_CODE_SPAN_RE.finditer(stripped_dependency_value)
        if match.group(1).strip()
    ]
    dependency_code_span_refs = [
        code_span_ref
        for code_span_ref in code_span_refs
        if _looks_like_issue_or_prd_ref(code_span_ref)
    ]
    value_without_code_spans = _DELIVERY_CODE_SPAN_RE.sub(" ", stripped_dependency_value)

    structured_refs = list(dependency_code_span_refs)
    fallback_refs: list[str] = []
    for dependency_segment in re.split(r"[,;，；]", value_without_code_spans):
        stripped_segment = dependency_segment.strip().strip("`").strip()
        if stripped_segment.lower() in _NONE_DEPENDENCY_VALUES:
            continue

        # 混写时 fallback_refs 会被结构化引用覆盖，非法来源和孤立条件必须显式保留。
        first_token = stripped_segment.split(maxsplit=1)[0]
        # 每个列表项只解析一个地址，后续来源不能被当作说明文字丢弃。
        remaining_text = stripped_segment[len(first_token) :]
        if _EXTERNAL_REF_RE.search(remaining_text) or re.search(r"\s#\d+", remaining_text):
            structured_refs.append("condition=")
            continue
        issue_url_match = _DELIVERY_ISSUE_URL_RE.match(stripped_segment)
        condition_keys = _CONDITION_KEY_RE.findall(stripped_segment)
        if condition_keys:
            condition_match = (
                re.match(
                    r"\s+condition=(\S+)", stripped_segment[issue_url_match.end() :], re.IGNORECASE
                )
                if issue_url_match
                else None
            )
            if not issue_url_match or len(condition_keys) != 1 or not condition_match:
                structured_refs.append("condition=")
                continue
            structured_refs.append(f"{issue_url_match[0]} condition={condition_match[1]}")
            continue
        if _EXTERNAL_REF_RE.search(first_token):
            structured_refs.append(first_token)
            continue

        issue_match = _DELIVERY_ISSUE_PREFIX_RE.match(stripped_segment)
        if issue_match:
            structured_refs.append(issue_match.group(0))
            continue

        prd_path_match = _DELIVERY_PRD_PATH_RE.search(stripped_segment)
        if prd_path_match:
            structured_refs.append(prd_path_match.group("path"))
            continue

        fallback_ref = re.split(r"\s+|[（(]", stripped_segment, maxsplit=1)[0]
        normalized_fallback_ref = fallback_ref.strip("`").strip()
        if normalized_fallback_ref.lower() not in _NONE_DEPENDENCY_VALUES:
            fallback_refs.append(normalized_fallback_ref)

    if structured_refs:
        return structured_refs
    if code_span_refs and not value_without_code_spans.strip():
        return code_span_refs
    return fallback_refs


def _looks_like_issue_or_prd_ref(candidate_ref: str) -> bool:
    """Return whether a code span looks like a dependency reference."""
    stripped_candidate_ref = candidate_ref.strip()
    if _DELIVERY_ISSUE_TOKEN_RE.fullmatch(stripped_candidate_ref):
        return True
    if _DELIVERY_PRD_PATH_RE.search(stripped_candidate_ref):
        return True
    if stripped_candidate_ref.startswith("tasks/"):
        return True
    return bool(_DELIVERY_PRD_STEM_RE.fullmatch(stripped_candidate_ref))


# ---------------------------------------------------------------------------
# Issue body marker parsing / formatting
# ---------------------------------------------------------------------------


def parse_dependency_marker(issue_body: str) -> DependencyDeclaration | None:
    """Parse ``kc:depends-on`` hidden markers from an Issue body.

    解析 ``#N`` 引用、公开 GitHub Issue URL 与 ``mode="stack"`` 策略 token。
    URL 条件用紧随 URL 的 ``condition=merged`` 或 ``condition=accepted`` 表示，
    默认是 ``merged``。无法识别的 GitHub Issue URL 仍保留为不支持引用，使调度器
    fail closed，而不会误当成无依赖任务。

    Args:
        issue_body: Full Issue body Markdown.

    Returns:
        Parsed dependency declaration, or ``None`` if no supported or unsupported
        Issue reference is present.
    """
    issue_numbers: list[int] = []
    references: list[DependencyReference] = []
    sequence = "via-main"
    # 未闭合或含尖括号的声明不能消失，也不能跨过下一条注释吞掉其他依赖。
    markers = list(_DEPENDS_ON_MARKER_PATTERN.finditer(issue_body))
    has_unsupported_references = len(markers) != len(_DEPENDENCY_OPEN.findall(issue_body))
    requires_delivery = False
    requires_readiness = False
    for match in markers:
        body = match.group("body")
        if body.strip() == "delivery-v1 #0":
            requires_delivery = True
            continue
        if body.strip() == "condition=readiness-v1":
            requires_readiness = True
            continue
        # 同一目标的基准条件与附加检查一起解析，不能绑定到下一条边。
        if _PROBE_CALL_RE.search(body):
            tokens = re.split(
                r"\s+(?=https?://|restricted:|#\d+|mode=)", body.strip(), flags=re.IGNORECASE
            )
        else:
            tokens = re.findall(r"\S+(?:\s+condition=\S*)?", body, re.IGNORECASE)
        for token in tokens:
            parts = token.split()
            url_match = _DELIVERY_ISSUE_URL_RE.fullmatch(parts[0])
            if not url_match and (len(parts) > 1 or _PROBE_CALL_RE.search(token)):
                has_unsupported_references = True
            if token.lower() == 'mode="stack"':
                sequence = "stack"
            elif url_match:
                try:
                    references.append(_parse_issue_reference(url_match, parts[1:]))
                except ValueError:
                    has_unsupported_references = True
            elif _EXTERNAL_REF_RE.search(token) or _CONDITION_KEY_RE.match(token.strip("`")):
                has_unsupported_references = True
            else:
                try:
                    issue_numbers.extend(int(number) for number in re.findall(r"#(\d+)", token))
                except ValueError:
                    has_unsupported_references = True
    if requires_readiness and not any(ref.readiness.tokens() for ref in references):
        has_unsupported_references = True
    if requires_delivery and not references:
        has_unsupported_references = True
    if not issue_numbers and not references and not has_unsupported_references:
        return None
    return DependencyDeclaration(
        issue_numbers=tuple(sorted(set(issue_numbers))),
        sequence=sequence,
        has_unsupported_references=has_unsupported_references,
        references=tuple(references),
    )


def format_dependency_marker(
    *,
    issue_numbers: tuple[int, ...] = (),
    references: tuple[DependencyReference, ...] = (),
    sequence: str = "via-main",
) -> str:
    """Format a materialised ``kc:depends-on`` hidden marker.

    Args:
        issue_numbers: Upstream Issue numbers.
        references: Repository-qualified GitHub Issue references with a per-edge
            ``merged`` or ``accepted`` condition.
        sequence: ``"via-main"`` (default) or ``"stack"``; ``stack`` embeds a
            ``mode="stack"`` token so the runner forks from the upstream branch.

    Returns:
        Hidden HTML comment marker string.
    """
    parts: list[str] = []
    for number in issue_numbers:
        parts.append(f"#{number}")
    for reference in references:
        from backend.core.use_cases.upstream_delivery import format_reference

        token = format_reference(reference)
        parts.append(token)
    if not parts:
        return ""
    body = " ".join(parts)
    if sequence.strip().lower() == "stack":
        body += ' mode="stack"'
    # 旧版只解析 #N，保留永远无法关闭的 #0 使它安全等待。
    legacy_pause = "\n<!-- kc:depends-on delivery-v1 #0 -->" if references else ""
    if any(ref.readiness.tokens() for ref in references):
        legacy_pause += "\n<!-- kc:depends-on condition=readiness-v1 -->"
    return f"<!-- kc:depends-on {body} -->{legacy_pause}"


# ---------------------------------------------------------------------------
# fast-merge 自我声明 marker（PR 正文；与 kc:depends-on 同族）
# ---------------------------------------------------------------------------

_FAST_MERGE_MARKER_PATTERN = re.compile(r"<!--\s*kc:fast-merge\s+issued=(?P<issued>\d+)\s*-->")


def format_fast_merge_marker(issue_number: int) -> str:
    """Format the ``kc:fast-merge`` hidden self-declaration marker.

    经快速通道（``kc run --fast-merge``）发布的 PR 用它机器可读地声明
    "本 PR 未过验证门禁"；``issued`` 记录目标 Issue 编号，便于审计与
    负例判定（普通 PR 不含该 marker）。

    Args:
        issue_number: 本次快速发布针对的 Issue 编号。

    Returns:
        Hidden HTML comment marker string.
    """
    return f"<!-- kc:fast-merge issued={issue_number} -->"


def parse_fast_merge_marker(text: str) -> int | None:
    """Parse the ``kc:fast-merge`` marker from a PR body or other text.

    Args:
        text: 待扫描的正文（通常为 PR body）。

    Returns:
        marker 中的 Issue 编号；不含 marker 时返回 ``None``。
    """
    match = _FAST_MERGE_MARKER_PATTERN.search(text)
    return int(match.group("issued")) if match is not None else None


def format_prd_auto_merge_marker(issue_number: int) -> str:
    """Format the audit marker for an explicitly selected PRD auto-merge run."""
    return f"<!-- kc:prd-auto-merge issued={issue_number} -->"


_DIRECT_PR_MARKER_PATTERN = re.compile(r"<!--\s*kc:direct-pr\s+issued=(?P<issued>\d+)\s*-->")


def format_direct_pr_marker(issue_number: int) -> str:
    """Format the ``kc:direct-pr`` hidden self-declaration marker.

    经直发档（``kc run --direct-pr``）发布的 PR 用它机器可读地声明「本 PR 未经
    任何 runner 侧门禁」；与 ``kc:fast-merge`` 同族但**值不同**，两个档位因此可
    被下游区分（fast 仍跑 reviewer 与仓库验证，direct 连它们一起跳过）。

    Args:
        issue_number: 本次直发针对的 Issue 编号。

    Returns:
        Hidden HTML comment marker string.
    """
    return f"<!-- kc:direct-pr issued={issue_number} -->"


def parse_direct_pr_marker(text: str) -> int | None:
    """Parse the ``kc:direct-pr`` marker from a PR body or other text.

    Args:
        text: 待扫描的正文（通常为 PR body）。

    Returns:
        marker 中的 Issue 编号；不含 marker 时返回 ``None``。
    """
    match = _DIRECT_PR_MARKER_PATTERN.search(text)
    return int(match.group("issued")) if match is not None else None


def format_dependency_wait_marker(blockers: tuple[DependencyBlocker, ...]) -> str:
    """Format a hidden ``kc:dependency-wait`` marker for comment deduplication.

    Args:
        blockers: Current blocker list.

    Returns:
        Hidden HTML comment marker string.
    """
    canonical = _canonical_blockers_hash(blockers)
    return f"<!-- kc:dependency-wait blockers={canonical} -->"


def _canonical_blockers_hash(blockers: tuple[DependencyBlocker, ...]) -> str:
    """Return a short hash representing the blocker set."""
    text = "\n".join(f"{b.blocker_type}:{b.target}:{b.current_state}" for b in blockers)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


def parse_latest_dependency_wait_marker(comments: list[str]) -> str | None:
    """Parse the latest ``kc:dependency-wait`` marker from Issue comments.

    Args:
        comments: Comment body texts, oldest first.

    Returns:
        The blockers hash from the latest marker, or ``None``.
    """
    for comment_body in reversed(comments):
        match = _DEPENDENCY_WAIT_MARKER_PATTERN.search(comment_body)
        if match:
            return match.group("blockers")
    return None


# ---------------------------------------------------------------------------
# Dependency evaluation
# ---------------------------------------------------------------------------


def can_resume_delivery(
    issue: IssueSummary, github_client: IGitHubClient, labels_config: LabelConfig
) -> bool:
    """恢复前实时检查跨仓条件，旧的单仓恢复流程不增加托管读取。"""
    declared = parse_dependency_marker(issue.body)
    if not declared:
        return True
    return not declared.has_unsupported_references and (
        not declared.references
        or evaluate_dependencies(declared, github_client, labels_config).satisfied
    )


def evaluate_dependencies(
    declaration: DependencyDeclaration,
    github_client: IGitHubClient,
    labels_config: LabelConfig,
    *,
    probe_cache: dict | None = None,
) -> DependencyVerdict:
    """Evaluate whether all dependencies in ``declaration`` are satisfied.

    The satisfaction rule depends on the declaration's ``sequence``:

    - ``via-main`` (default): an Issue dependency is satisfied when the target
      Issue is closed (i.e. the upstream PR merged into the base branch).
    - ``stack``: a dependency is satisfied when the upstream branch
      (``issue-<N>``) is ready on the remote (an open or merged PR exists for
      it), since the downstream forks directly from that branch without waiting
      for the merge.

    Args:
        declaration: Materialised dependency declaration from Issue body.
        github_client: GitHub client for live queries.
        labels_config: Label configuration (for failure/blocked labels).

    Returns:
        Verdict including satisfaction flag and blocker details.
    """
    blockers: list[DependencyBlocker] = []
    has_failed_or_blocked = False
    from backend.core.use_cases.cross_repo_candidate_policy import (
        is_cross_repo_stack,
        validate_stack_declaration_shape,
    )
    from backend.core.use_cases.delivery_readiness import DeliveryRead
    from backend.core.use_cases.upstream_delivery import (
        evaluate_cross_repo_stack_source,
        verified_delivery_graph,
    )

    cross_stack = is_cross_repo_stack(declaration)
    delivery_read = DeliveryRead(reuse=probe_cache)
    if declaration.references and not declaration.has_unsupported_references:
        shape_error = validate_stack_declaration_shape(
            declaration.issue_numbers, declaration.references, declaration.sequence
        )
        if shape_error:
            blockers.append(DependencyBlocker("unsupported", "cross-repository stack", shape_error))
        elif cross_stack:
            if not callable(getattr(github_client, "delivery_sources", None)):
                blockers.append(
                    DependencyBlocker("unsupported", "cross-repository stack", "unsupported")
                )
            else:
                stack_ok, stack_code = evaluate_cross_repo_stack_source(
                    declaration.references[0], github_client
                )
                if not stack_ok:
                    blockers.append(
                        DependencyBlocker("restricted", "cross-repository stack", stack_code)
                    )
        elif declaration.sequence != "via-main" or not any(
            callable(getattr(github_client, port, None))
            for port in ("delivery_sources", "read_authorized_delivery")
        ):
            blockers.append(
                DependencyBlocker("unsupported", "cross-repository dependency", "unsupported")
            )
        elif not verified_delivery_graph(declaration.references, github_client, read=delivery_read):
            blockers.append(
                DependencyBlocker("restricted", "cross-repository dependency", "unverified")
            )
    if declaration.has_unsupported_references:
        blockers.append(
            DependencyBlocker(
                blocker_type="unsupported",
                target="cross-repository dependency",
                current_state="unsupported",
            )
        )

    # 跨仓无法放行时，本仓查询不会改变结果，还可能继续消耗已受限的凭据。
    if blockers:
        return DependencyVerdict(satisfied=False, blockers=tuple(blockers))

    # Stack sequencing: the downstream starts on top of the upstream branch, so
    # the dependency is satisfied when the upstream branch is pushed (an open or
    # merged PR exists for ``issue-<N>``) rather than when the Issue closes.
    if declaration.sequence == "stack" and not cross_stack:
        has_stack_upstream_failure = False
        for issue_number in declaration.issue_numbers:
            branch = f"issue-{issue_number}"
            try:
                try:
                    upstream_issue = github_client.get_issue(issue_number)
                except Exception:  # noqa: BLE001 - 旧远端分支仍可通过 PR 独立确认。
                    upstream_issue = None
                pushed = False
                candidates = (
                    issue_branch_candidates(upstream_issue) if upstream_issue else (branch,)
                )
                for branch in candidates:
                    if github_client.find_open_pr_by_head(
                        branch
                    ) or github_client.find_merged_pr_by_head(branch):
                        pushed = True
                        break
            except Exception as exc:  # noqa: BLE001
                _logger.warning("Failed to query branch '%s': %s", branch, exc)
                pushed = False
            if not pushed:
                blockers.append(
                    DependencyBlocker(
                        blocker_type="branch",
                        target=branch,
                        current_state="NOT_PUSHED",
                    )
                )
                # Best-effort: surface an upstream that already failed/blocked so
                # the downstream does not wait forever on a branch that will
                # never be pushed.
                try:
                    upstream = github_client.get_issue(issue_number)
                except Exception as exc:  # noqa: BLE001
                    _logger.warning("Failed to query Issue #%d: %s", issue_number, exc)
                else:
                    if any(
                        label in upstream.labels
                        for label in (labels_config.failed, labels_config.blocked)
                    ):
                        has_stack_upstream_failure = True
        return DependencyVerdict(
            satisfied=not blockers,
            blockers=tuple(blockers),
            has_failed_or_blocked_upstream=has_stack_upstream_failure,
        )

    # Issue dependencies
    for issue_number in declaration.issue_numbers:
        try:
            upstream = github_client.get_issue(issue_number)
        except Exception as exc:  # noqa: BLE001
            _logger.warning("Failed to query Issue #%d: %s", issue_number, exc)
            blockers.append(
                DependencyBlocker(
                    blocker_type="issue",
                    target=str(issue_number),
                    current_state="unknown",
                )
            )
            continue
        state_upper = upstream.state.upper()
        if state_upper != "CLOSED":
            blockers.append(
                DependencyBlocker(
                    blocker_type="issue",
                    target=str(issue_number),
                    current_state=state_upper,
                )
            )
        if any(label in upstream.labels for label in (labels_config.failed, labels_config.blocked)):
            has_failed_or_blocked = True

    if not blockers and not delivery_read.fresh:
        blockers.append(DependencyBlocker("restricted", "cross-repository dependency", "expired"))
    return DependencyVerdict(
        satisfied=not blockers,
        blockers=tuple(blockers),
        has_failed_or_blocked_upstream=has_failed_or_blocked,
    )


# ---------------------------------------------------------------------------
# Waiting side-effects
# ---------------------------------------------------------------------------


def build_waiting_comment(
    verdict: DependencyVerdict,
    issue_number: int,
    labels_config: LabelConfig,
) -> str:
    """Build a Markdown comment explaining why an Issue is waiting.

    Args:
        verdict: Dependency evaluation result.
        issue_number: The waiting Issue number (for logging context).
        labels_config: Label configuration.

    Returns:
        Markdown comment body with embedded deduplication marker.
    """
    lines: list[str] = [
        "**Dependency Gate — Waiting**",
        "",
        "This Issue cannot be picked up because the following dependencies are not yet satisfied:",
        "",
    ]
    for blocker in verdict.blockers:
        if blocker.blocker_type == "issue":
            if blocker.current_state in ("unknown",):
                lines.append(f"- Issue #{blocker.target}: unable to determine state")
            else:
                state_emoji = "❌" if blocker.current_state.upper() != "CLOSED" else "✅"
                lines.append(f"- Issue #{blocker.target}: {state_emoji} {blocker.current_state}")
        elif blocker.blocker_type == "branch":
            lines.append(
                f"- Upstream branch `{blocker.target}`: ❌ not pushed to the remote yet "
                "(stack sequencing)"
            )
        elif blocker.blocker_type == "restricted":
            if blocker.target == "cross-repository stack":
                lines.append(
                    f"- Cross-repository stack: waiting for candidate/formal gate ({blocker.current_state})"
                )
            else:
                lines.append(
                    "- Cross-repository dependency: waiting for verified delivery evidence"
                )
        elif blocker.blocker_type == "unsupported":
            lines.append(
                "- Cross-repository dependency: ❌ unsupported by this runner; task remains paused"
            )

    if verdict.has_failed_or_blocked_upstream:
        lines.extend(
            [
                "",
                "⚠️ **Upstream failure detected**: one or more dependencies carries "
                f"``{labels_config.failed}`` or ``{labels_config.blocked}``. "
                "Operator intervention may be required.",
            ]
        )

    resolution_lines = _build_resolution_guidance(verdict, labels_config)
    if resolution_lines:
        lines.append("")
        lines.append("**How to resolve**")
        lines.append("")
        lines.extend(resolution_lines)

    lines.append("")
    lines.append(format_dependency_wait_marker(verdict.blockers))
    return "\n".join(lines)


def _build_resolution_guidance(
    verdict: DependencyVerdict,
    labels_config: LabelConfig,
) -> list[str]:
    """Build actionable remediation bullets for a waiting verdict.

    Each blocker category (still-open upstream, failed/blocked upstream,
    unknown state) maps to a concrete fix so an operator reading the comment
    knows what to do instead of only seeing the symptom.

    Args:
        verdict: Dependency evaluation result.
        labels_config: Label configuration (for label references).

    Returns:
        Markdown bullet lines, or an empty list when no guidance applies.
    """
    has_open_blocker = any(
        blocker.blocker_type == "issue"
        and blocker.current_state.upper() not in ("CLOSED", "UNKNOWN")
        for blocker in verdict.blockers
    )
    has_unknown_blocker = any(blocker.current_state == "unknown" for blocker in verdict.blockers)
    has_branch_blocker = any(blocker.blocker_type == "branch" for blocker in verdict.blockers)

    guidance: list[str] = []
    if has_branch_blocker:
        guidance.append(
            "- **Upstream branch not ready** (stack sequencing): the upstream "
            "Issue's ``issue-<N>`` branch has not been pushed to the remote yet. "
            "Wait for the upstream run to open its PR, or change this PRD to "
            "``Sequence: via-main`` if it should wait for the upstream merge instead."
        )
    if has_open_blocker:
        guidance.append(
            "- **Open upstream**: wait for the listed Issues to close, or remove "
            "them from the ``<!-- kc:depends-on ... -->`` marker if they are no longer "
            "required."
        )
    if verdict.has_failed_or_blocked_upstream:
        guidance.append(
            f"- **Upstream failure**: remove the ``{labels_config.failed}`` / "
            f"``{labels_config.blocked}`` label from the upstream Issue once it has "
            "recovered, or have an operator intervene before this Issue can proceed."
        )
    if has_unknown_blocker:
        guidance.append(
            "- **Unknown state**: a dependency could not be queried (API or permission "
            "error). Confirm the referenced Issue exists and is accessible, then re-run "
            "the gate."
        )
    return guidance


def mark_dependency_waiting(
    *,
    issue: IssueSummary,
    verdict: DependencyVerdict,
    github_client: IGitHubClient,
    labels_config: LabelConfig,
    dry_run: bool,
) -> None:
    """Ensure ``agent/waiting`` label exists and post a comment if blockers changed.

    Args:
        issue: The waiting Issue.
        verdict: Dependency evaluation result.
        github_client: GitHub client.
        labels_config: Label configuration.
        dry_run: If ``True``, only log; do not write to GitHub.
    """
    if dry_run:
        _logger.info(
            "DRY RUN: would mark Issue #%d as waiting (blockers: %s)",
            issue.number,
            ", ".join(f"{b.blocker_type}:{b.target}" for b in verdict.blockers),
        )
        return

    # Ensure waiting label is present
    if labels_config.waiting not in issue.labels:
        github_client.edit_issue_labels(issue.number, add=[labels_config.waiting])

    # Check whether we need a new comment
    comments = github_client.list_issue_comments(issue.number)
    latest_marker = parse_latest_dependency_wait_marker(comments)
    current_hash = _canonical_blockers_hash(verdict.blockers)
    if latest_marker == current_hash:
        _logger.debug(
            "Issue #%d blockers unchanged (%s), skipping comment.",
            issue.number,
            current_hash,
        )
        return

    comment_body = build_waiting_comment(verdict, issue.number, labels_config)
    github_client.comment_issue(issue.number, comment_body)
    _logger.info(
        "Posted dependency-wait comment on Issue #%d (blockers hash %s).",
        issue.number,
        current_hash,
    )


def clear_dependency_waiting(
    *,
    issue: IssueSummary,
    github_client: IGitHubClient,
    labels_config: LabelConfig,
    dry_run: bool,
) -> None:
    """Remove ``agent/waiting`` label if present.

    Args:
        issue: The Issue whose dependencies are now satisfied.
        github_client: GitHub client.
        labels_config: Label configuration.
        dry_run: If ``True``, only log; do not write to GitHub.
    """
    if labels_config.waiting not in issue.labels:
        return
    if dry_run:
        _logger.info(
            "DRY RUN: would remove waiting label from Issue #%d",
            issue.number,
        )
        return
    github_client.edit_issue_labels(issue.number, remove=[labels_config.waiting])
    _logger.info("Removed waiting label from Issue #%d.", issue.number)
