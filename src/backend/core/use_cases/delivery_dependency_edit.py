"""依赖声明的校验及保留正文的定向编辑。"""

from __future__ import annotations

import re

from backend.core.shared.markdown_code_fence import strip_code_fences
from backend.core.shared.models.agent_runner import (
    DeliveryDependencyDeclaration,
    DependencyDeclaration,
)
from backend.core.use_cases.agent_runner_dependencies import (
    _DELIVERY_FIELD_ALIASES,
    _DELIVERY_FIELD_RE,
    _DEPENDS_ON_MARKER_PATTERN,
    _delivery_dependencies_section_spans,
    format_dependency_marker,
    parse_delivery_dependencies,
)


def validate_dependency_selection(declaration: DependencyDeclaration) -> None:
    """校验显式选择，避免静默忽略无效上游或执行策略。

    Args:
        declaration: 要应用的上游编号与接续策略。

    Raises:
        ValueError: 策略非法、编号非法、缺少上游或 stack 含多个上游。
    """
    from backend.core.use_cases.cross_repo_candidate_policy import (
        validate_stack_declaration_shape,
    )

    if declaration.sequence not in ("via-main", "stack"):
        raise ValueError("Sequence must be via-main or stack.")
    if declaration.has_unsupported_references:
        raise ValueError("Cross-repository dependencies require valid references.")
    shape_error = validate_stack_declaration_shape(
        declaration.issue_numbers, declaration.references, declaration.sequence
    )
    if shape_error:
        raise ValueError(
            "Sequence: stack supports exactly one upstream source "
            f"({shape_error}); cross-repository stack requires a single authorized reference."
        )
    if not (declaration.issue_numbers or declaration.references) or any(
        number <= 0 for number in declaration.issue_numbers
    ):
        raise ValueError("At least one positive upstream Issue number is required.")


def validate_local_dependency_scope(declaration: DependencyDeclaration | None) -> None:
    """禁止单仓编辑器写入或覆盖跨仓条件。

    Args:
        declaration: 新选择或从原文解析的依赖，无标记时为空。

    Raises:
        ValueError: 依赖包含跨仓引用或无法解析的来源。
    """
    if declaration and (declaration.references or declaration.has_unsupported_references):
        raise ValueError(
            "Cross-repository dependencies are not supported by the dependency editor yet."
        )


def replace_dependency_marker(body: str, declaration: DependencyDeclaration) -> str:
    """仅替换依赖标记，其余 Issue 正文原样保留。

    Args:
        body: 原始正文。
        declaration: 新的依赖配置。

    Returns:
        带唯一依赖标记的正文。
    """
    marker = format_dependency_marker(
        issue_numbers=declaration.issue_numbers,
        references=declaration.references,
        sequence=declaration.sequence,
    )
    if _DEPENDS_ON_MARKER_PATTERN.search(body):
        replaced = False

        def replace_match(match: re.Match[str]) -> str:
            """保留第一个标记位置并移除重复声明。"""
            nonlocal replaced
            if replaced:
                return ""
            replaced = True
            return marker

        return _DEPENDS_ON_MARKER_PATTERN.sub(replace_match, body)
    return f"{body.rstrip()}\n\n{marker}\n"


def replace_delivery_fields(
    prd_text: str, declaration: DeliveryDependencyDeclaration, *, allow_removal: bool = False
) -> str:
    """定向更新 Delivery Dependencies 字段并保留 Notes 与其他章节。

    Args:
        prd_text: 原始 PRD。
        allow_removal: 是否已明确授权移除原有跨仓引用。
        declaration: 物化后的字段；允许保留尚未解析的 PRD 引用。

    Returns:
        更新后的 PRD；多个同名小节不做猜测而报错。

    Raises:
        ValueError: 原文含多个依赖小节或依赖字段包含远端 URL。
    """
    from backend.core.use_cases.upstream_delivery import format_reference

    references = [
        *(f"#{number}" for number in declaration.depends_on_issues),
        *(format_reference(reference) for reference in declaration.references),
        *declaration.depends_on_prds,
    ]
    fields = (
        f"- Depends on tasks/issues: {', '.join(references) or 'none'}\n"
        f"- Gate type: {declaration.gate_type}\n"
        f"- Sequence: {declaration.sequence}\n"
    )
    source_declaration = parse_delivery_dependencies(prd_text, infer_sequence=False)
    if source_declaration.has_unsupported_references:
        raise ValueError("Cross-repository URLs cannot be replaced by local dependencies.")
    declared_reference_keys = {
        (reference.issue_key, reference.condition, reference.readiness)
        for reference in declaration.references
    }
    if not allow_removal and any(
        (reference.issue_key, reference.condition, reference.readiness)
        not in declared_reference_keys
        for reference in source_declaration.references
    ):
        raise ValueError("Cross-repository URLs cannot be replaced by local dependencies.")
    scannable = strip_code_fences(prd_text)
    spans = _delivery_dependencies_section_spans(scannable)
    if len(spans) > 1:
        raise ValueError("Multiple Delivery Dependencies sections; resolve ambiguity first.")
    if not spans:
        return f"{prd_text.rstrip()}\n\n## Delivery Dependencies\n{fields}"
    start, end = spans[0]
    retained_lines: list[str] = []
    skipping_dependency = False
    for line, scanned_line in zip(
        prd_text[start:end].splitlines(keepends=True),
        scannable[start:end].splitlines(keepends=True),
        strict=True,
    ):
        match = _DELIVERY_FIELD_RE.match(scanned_line.strip())
        field = None
        if match:
            key = match.group("key").strip().lower().replace(" ", "_")
            field = _DELIVERY_FIELD_ALIASES.get(key)
        # URL 与别名是依赖续行，Notes 等字段结束当前列表。
        continuation = skipping_dependency and not field and re.match(r"^\s+-\s+", scanned_line)
        if field == "depends_on_issues" or continuation:
            skipping_dependency = True
            continue
        if line.strip():
            skipping_dependency = False
        if field in ("gate_type", "sequence"):
            continue
        retained_lines.append(line)
    return prd_text[:start] + fields + "".join(retained_lines) + prd_text[end:]
