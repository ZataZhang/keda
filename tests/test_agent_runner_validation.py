"""Tests for the Realistic Validation evidence gate."""

from __future__ import annotations

import logging
import json
import subprocess
from collections.abc import Sequence
from pathlib import Path

import pytest
import backend.core.use_cases.agent_runner_validation_publication as validation_publication

from backend.core.shared.models.agent_runner import (
    AppConfig,
    CommandResult,
    DeliveryGateFailureKind,
    IssueSummary,
    PullRequestContext,
    ValidationConfig,
)
from backend.core.use_cases.agent_runner_events import format_event_marker
from backend.core.use_cases.agent_runner_publish import publish_changes
from backend.core.use_cases.agent_runner_validation import (
    EvidenceUpload,
    ValidationEvidenceError,
    build_evidence_comment,
    build_issue_validation_section,
    build_validation_checklist_block,
    build_validation_prompt_line,
    cleanup_closed_issue_evidence_branches,
    collect_evidence_coverage_problems,
    ensure_evidence_dir_excluded,
    ensure_frontend_visual_evidence,
    ensure_no_misplaced_evidence_helpers,
    ensure_no_evidence_paths_in_changes,
    ensure_validation_commands_pass,
    ensure_validation_evidence_ready,
    evidence_branch_name,
    evidence_format_check_required,
    evidence_oracle_digest,
    demanded_evidence_kinds,
    extract_evidence_format_markers,
    extract_evidence_format_waiver_reason,
    extract_realistic_validation_items,
    extract_validation_waiver_reason,
    find_unrecognized_validation_block_marker,
    format_evidence_format_waiver_marker,
    format_validation_evidence_detail,
    format_validation_evidence_failure,
    format_validation_waiver_marker,
    has_validation_waiver_marker,
    list_evidence_files,
    list_evidence_upload_files,
    parse_latest_evidence_marker,
    parse_pr_number,
    parse_validation_checklist_state,
    process_validation_gate,
    publish_validation_evidence,
    publish_validation_evidence_artifacts,
    publish_validation_evidence_best_effort,
    reset_validation_checklist,
    upload_evidence_branch,
    ValidationOracleBlockError,
    assert_realistic_validation_oracle_valid,
    validation_required,
    warn_legacy_evidence_helpers,
)
from backend.core.use_cases.agent_runner_structured_evidence import (
    format_structured_evidence_marker,
    parse_structured_evidence_marker,
    render_structured_evidence_comment,
    validate_evidence_manifest,
)
from backend.core.use_cases.create_issue_from_prd import (
    IssueFromPrdRequest,
    create_issue_from_prd,
)
from tests.conftest import FakeGitHubClient, FakeProcessRunner


_PRD_WITH_VALIDATION = """# PRD: Demo

## 1. Introduction & Goals

### Realistic Validation

除单元测试和集成测试外，本 PRD 要求真实入口验证。

- [x] **行为 A 真实验证**：通过 `demo run` 验证输出。
- [ ] **行为 B 真实验证**：通过 `demo serve` 验证页面。

## 2. Requirement Shape
"""

_PRD_WITH_ORACLE_BLOCK = """# PRD: Demo

## 7. Implementation Guide

### 7.6 Realistic Validation Plan (Oracle 块)

```yaml
# Realistic Validation Oracle —— 注释行(测试围栏感知,不应截断小节)
- id: rv-1
  behavior: 行为 A 真实验证
  real_entry: "demo run"
  expected: "输出 OK"
  negative_control: "改坏 demo run"
  expected_fail: "非零退出"
  test_layer: integration
  required_for_acceptance: true
- id: rv-2
  behavior: 行为 B 真实验证
  real_entry: "demo serve"
  expected: "页面 200"
  negative_control: "停掉服务"
  expected_fail: "连接拒绝"
  test_layer: e2e
  required_for_acceptance: true
```

## 8. Delivery Dependencies
"""

_PRD_WITH_WAIVER = """# PRD: Docs only

### Realistic Validation

Validation Waiver: 纯文档变更，无可执行表面（operator 已确认）。

## 2. Requirement Shape
"""

_ISSUE_BODY_WITH_VALIDATION = """## Summary

Tracked task.

## Realistic Validation

The executing agent MUST run each item.

- [ ] **行为 A 真实验证**：通过 `demo run` 验证输出。
- [ ] **行为 B 真实验证**：通过 `demo serve` 验证页面。
"""


def _issue(body: str = _ISSUE_BODY_WITH_VALIDATION, number: int = 42) -> IssueSummary:
    return IssueSummary(
        number=number,
        title="Demo",
        url=f"https://github.com/example/repo/issues/{number}",
        body=body,
        labels=("agent/automated-review-passed",),
    )


def _legacy_config(**validation_overrides: object) -> AppConfig:
    """显式 legacy 证据目录（``.iar/evidence``）配置。

    锁定 PRD 证据选址翻转前的行为：显式配置该值的仓库逐字节不变——证据落
    ``.iar/evidence/`` 扁平目录、整目录排除、发布前拦截所有证据路径。
    """
    return AppConfig(
        validation=ValidationConfig(evidence_dir=".iar/evidence", **validation_overrides)
    )


# ---------------------------------------------------------------------------
# Markdown 解析与物化
# ---------------------------------------------------------------------------


def test_extract_items_normalizes_checked_state() -> None:
    """Checked PRD items become unchecked issue items."""
    items = extract_realistic_validation_items(_PRD_WITH_VALIDATION)
    assert len(items) == 2
    assert all(item.startswith("- [ ] ") for item in items)


def test_extract_items_ignores_markdown_links() -> None:
    """Markdown attachment links are not validation checkboxes."""
    text = "\n".join(
        [
            "### Realistic Validation",
            "- [ ] rv-1: 保存新版本",
            "- [x] rv-2: 校验能力限制",
            "- [ ] rv-3: 核对控制回执",
            "- [ ] rv-4: 保留冲突草稿",
            "- [ ] rv-5: 区分停止原因",
            "- [goal.png](https://example.com/goal.png)",
            "- [goal.js](https://example.com/goal.js)",
            "- [prototype.md](https://example.com/prototype.md)",
        ]
    )
    assert extract_realistic_validation_items(text) == [
        "- [ ] rv-1: 保存新版本",
        "- [ ] rv-2: 校验能力限制",
        "- [ ] rv-3: 核对控制回执",
        "- [ ] rv-4: 保留冲突草稿",
        "- [ ] rv-5: 区分停止原因",
    ]


def test_extract_items_from_oracle_block() -> None:
    """Structured YAML oracle block is parsed deterministically into items.

    同时验证围栏感知：YAML 内的 ``# 注释`` 行不会被当作标题而提前截断小节，
    且多级编号标题 ``### 7.6 Realistic Validation Plan`` 能被识别。
    """
    items = extract_realistic_validation_items(_PRD_WITH_ORACLE_BLOCK)
    assert items == [
        "- [ ] rv-1: 行为 A 真实验证",
        "- [ ] rv-2: 行为 B 真实验证",
    ]
    assert validation_required(_PRD_WITH_ORACLE_BLOCK, AppConfig())


_PRD_WITH_NON_LIST_ORACLE = """# PRD: Demo

### 7.6 Realistic Validation Plan

```yaml
failure_triage: "先查 config，再查路径"
oracles:
  - id: rv-1
    behavior: 行为 A 真实验证
```
"""

_PRD_WITH_MALFORMED_ORACLE_ENTRY = """# PRD: Demo

### 7.6 Realistic Validation Plan

```yaml
- id: rv-1
  behavior: 行为 A 真实验证
- id: rv-2
```
"""


def test_non_list_oracle_block_does_not_silently_disable_gate() -> None:
    """顶层非列表的 oracle 块不再静默退化成「无清单」（Issue #191）。

    提取回退后清单为空（块内没有 ``- [ ]`` 行），因此运行时门禁判为「不要求
    验证」——但物化路径的严格校验必须大声报错，拦住一个「无验证」的 Issue。
    """
    assert extract_realistic_validation_items(_PRD_WITH_NON_LIST_ORACLE) == []
    assert not validation_required(_PRD_WITH_NON_LIST_ORACLE, AppConfig())

    with pytest.raises(ValidationOracleBlockError, match="top-level sequence"):
        assert_realistic_validation_oracle_valid(_PRD_WITH_NON_LIST_ORACLE)


def test_malformed_oracle_entry_is_rejected() -> None:
    """条目缺 ``behavior`` 的 oracle 块被严格校验拒绝。"""
    with pytest.raises(ValidationOracleBlockError, match="entry #2"):
        assert_realistic_validation_oracle_valid(_PRD_WITH_MALFORMED_ORACLE_ENTRY)


def test_assert_oracle_valid_accepts_valid_and_absent_blocks() -> None:
    """合法 oracle 块与「无 yaml 围栏」的旧式清单都不算错。"""
    assert_realistic_validation_oracle_valid(_PRD_WITH_ORACLE_BLOCK)
    legacy_checkbox_body = "### Realistic Validation\n\n- [ ] 行为 A 真实验证\n"
    assert_realistic_validation_oracle_valid(legacy_checkbox_body)


def test_extract_items_stops_at_next_section() -> None:
    """Items outside the validation section are ignored."""
    text = "\n".join(
        [
            "### Realistic Validation",
            "- [ ] inside",
            "### Delivery Dependencies",
            "- [ ] outside",
        ]
    )
    assert extract_realistic_validation_items(text) == ["- [ ] inside"]


def test_extract_waiver_reason() -> None:
    """Explicit waiver declarations are parsed; absent ones return None."""
    waiver_reason = extract_validation_waiver_reason(_PRD_WITH_WAIVER)
    assert waiver_reason is not None
    assert "operator" in waiver_reason
    assert extract_validation_waiver_reason(_PRD_WITH_VALIDATION) is None


def test_waiver_marker_roundtrip() -> None:
    """Formatted waiver markers are detected by the parser."""
    marker = format_validation_waiver_marker('reason with "quotes"')
    assert has_validation_waiver_marker(f"## Body\n\n{marker}\n")
    assert not has_validation_waiver_marker("plain body")


def test_build_issue_validation_section_with_items_and_waiver() -> None:
    """Issue section carries either the checklist or the waiver marker."""
    checklist_section = build_issue_validation_section(
        checklist_items=["- [ ] item"], waiver_reason=None
    )
    assert "## Realistic Validation" in checklist_section
    assert "- [ ] item" in checklist_section

    waiver_section = build_issue_validation_section(checklist_items=[], waiver_reason="docs only")
    assert "kc:validation-waived" in waiver_section
    assert "- [ ]" not in waiver_section


def test_validation_required_rules() -> None:
    """Required only when enabled, items exist, and no waiver marker."""
    config = AppConfig()
    assert validation_required(_ISSUE_BODY_WITH_VALIDATION, config)
    assert not validation_required("no checklist here", config)
    waived_body = _ISSUE_BODY_WITH_VALIDATION + format_validation_waiver_marker("ok")
    assert not validation_required(waived_body, config)
    disabled_config = AppConfig(validation=ValidationConfig(enabled=False))
    assert not validation_required(_ISSUE_BODY_WITH_VALIDATION, disabled_config)


def test_build_validation_prompt_line() -> None:
    """Prompt line appears only for evidence-requiring issues."""
    config = AppConfig()
    prompt_line = build_validation_prompt_line(
        _issue(), config, evidence_dir="tasks/evidence/issue-42"
    )
    # 证据落点来自调用方解析的按任务子目录。
    assert "tasks/evidence/issue-42/" in prompt_line
    # 增量出证：先落证据再搭下一项的脚手架，禁止先建全量 harness。
    assert "Work incrementally:" in prompt_line
    assert "before producing the first evidence file" in prompt_line
    # 唯一目的地：prompt 里不得再出现任何代码树落点。
    assert "tasks/evidence/issue-42/scripts/" in prompt_line
    assert "scripts/rv_evidence/" not in prompt_line
    assert "scripts_evidence/" not in prompt_line
    assert "scripts/evidence_helpers/" not in prompt_line
    assert build_validation_prompt_line(_issue(body="plain"), config) == ""


def test_validation_evidence_detail_keeps_reason_last_and_drops_boilerplate() -> None:
    """Recorded attempt detail must end with the real reason, not boilerplate.

    The attempt-history summarizer keeps the last informative line, so the
    specific failure reason has to be last and the generic recovery
    instruction must stay out of the recorded detail entirely.
    """
    reason = (
        "Realistic Validation item 2 failed when keda re-ran its command: "
        "`uv run python -m iar.evidence.run_realistic_validation (item 2)` exited 2."
    )
    detail = format_validation_evidence_detail(reason)
    assert detail.splitlines()[-1] == reason
    assert "do not fabricate evidence" not in detail


def test_validation_evidence_failure_recovery_prompt_keeps_instruction() -> None:
    """The recovery prompt fed back to the agent keeps the actionable steps."""
    prompt = format_validation_evidence_failure("item 2 exited 2", "tasks/evidence/issue-42")
    assert "item 2 exited 2" in prompt
    assert "Run the validation plan for real" in prompt
    assert "do not fabricate evidence" in prompt
    assert "tasks/evidence/issue-42/scripts/" in prompt
    assert "scripts/rv_evidence/" not in prompt


# ---------------------------------------------------------------------------
# 证据目录与门禁
# ---------------------------------------------------------------------------


def test_list_evidence_files_filters_hidden_and_dirs(tmp_path: Path) -> None:
    """Only first-level regular non-hidden files count as evidence."""
    config = _legacy_config()
    evidence_dir = tmp_path / ".iar" / "evidence"
    evidence_dir.mkdir(parents=True)
    (evidence_dir / "rv-1-shot.png").write_bytes(b"png")
    (evidence_dir / ".hidden").write_text("x", encoding="utf-8")
    (evidence_dir / "nested").mkdir()
    (evidence_dir / "nested" / "deep.png").write_bytes(b"png")

    evidence_files = list_evidence_files(tmp_path, config)
    assert [file.name for file in evidence_files] == ["rv-1-shot.png"]


def test_ensure_validation_evidence_ready_raises_without_evidence(
    tmp_path: Path,
) -> None:
    """Required validation with empty evidence dir fails the gate."""
    with pytest.raises(ValidationEvidenceError):
        ensure_validation_evidence_ready(_issue(), tmp_path, _legacy_config())


def test_ensure_validation_evidence_ready_passes_with_evidence(
    tmp_path: Path,
) -> None:
    """Per-item evidence satisfies the gate; waived issues skip it entirely."""
    config = _legacy_config()
    evidence_dir = tmp_path / ".iar" / "evidence"
    evidence_dir.mkdir(parents=True)
    (evidence_dir / "rv-1.png").write_bytes(b"png")
    (evidence_dir / "rv-2-serve.txt").write_text("$ demo serve", encoding="utf-8")
    ensure_validation_evidence_ready(_issue(), tmp_path, config)

    ensure_validation_evidence_ready(_issue(body="no checklist"), tmp_path / "missing", config)


def test_ensure_validation_evidence_ready_rejects_uncovered_item(
    tmp_path: Path,
) -> None:
    """Every checklist item must have its own rv-<n>-* evidence file."""
    evidence_dir = tmp_path / ".iar" / "evidence"
    evidence_dir.mkdir(parents=True)
    (evidence_dir / "rv-1-run.txt").write_text("$ demo run", encoding="utf-8")

    with pytest.raises(ValidationEvidenceError) as exc_info:
        ensure_validation_evidence_ready(_issue(), tmp_path, _legacy_config())
    assert "item 2" in str(exc_info.value)
    assert "rv-2" in str(exc_info.value)


def test_ensure_validation_evidence_ready_rejects_missing_screenshot(
    tmp_path: Path,
) -> None:
    """Items demanding screenshots (截图) must carry image evidence."""
    issue_body = "\n".join(
        [
            "## Realistic Validation",
            "",
            "- [ ] **登录页真实验证**：浏览器操作登录页（截图留证）。",
            "- [ ] **CLI 真实验证**：通过 `demo run` 验证输出。",
        ]
    )
    evidence_dir = tmp_path / ".iar" / "evidence"
    evidence_dir.mkdir(parents=True)
    (evidence_dir / "rv-1-login.txt").write_text("fake log", encoding="utf-8")
    (evidence_dir / "rv-2-cli.txt").write_text("$ demo run", encoding="utf-8")

    with pytest.raises(ValidationEvidenceError) as exc_info:
        ensure_validation_evidence_ready(_issue(body=issue_body), tmp_path, _legacy_config())
    assert "screenshot" in str(exc_info.value)
    assert "rv-1" in str(exc_info.value)

    (evidence_dir / "rv-1-login.png").write_bytes(b"png")
    ensure_validation_evidence_ready(_issue(body=issue_body), tmp_path, _legacy_config())


def test_ensure_validation_evidence_ready_matches_named_formats(
    tmp_path: Path,
) -> None:
    """Items naming pdf/word/txt formats demand matching file suffixes."""
    issue_body = "\n".join(
        [
            "## Realistic Validation",
            "",
            "- [ ] **导出真实验证**：导出 PDF 报告并核对内容。",
            "- [ ] **Word 导出真实验证**：生成 Word 文档并人工检查排版。",
            "- [ ] **CLI 真实验证**：终端输出保存为 .txt。",
        ]
    )
    evidence_dir = tmp_path / ".iar" / "evidence"
    evidence_dir.mkdir(parents=True)
    (evidence_dir / "rv-1-report.txt").write_text("not a pdf", encoding="utf-8")
    (evidence_dir / "rv-2-doc.txt").write_text("not a docx", encoding="utf-8")
    (evidence_dir / "rv-3-cli.txt").write_text("$ demo export", encoding="utf-8")

    with pytest.raises(ValidationEvidenceError) as exc_info:
        ensure_validation_evidence_ready(_issue(body=issue_body), tmp_path, _legacy_config())
    error_text = str(exc_info.value)
    assert "PDF" in error_text
    assert "Word" in error_text
    assert "rv-3" not in error_text

    (evidence_dir / "rv-1-report.pdf").write_bytes(b"%PDF")
    (evidence_dir / "rv-2-doc.docx").write_bytes(b"PK")
    ensure_validation_evidence_ready(_issue(body=issue_body), tmp_path, _legacy_config())


def test_format_check_disabled_by_config_keeps_non_empty_gate(
    tmp_path: Path,
) -> None:
    """Config off: per-item matching skipped, empty dir still rejected."""
    relaxed_config = _legacy_config(evidence_format_check=False)
    with pytest.raises(ValidationEvidenceError):
        ensure_validation_evidence_ready(_issue(), tmp_path, relaxed_config)

    evidence_dir = tmp_path / ".iar" / "evidence"
    evidence_dir.mkdir(parents=True)
    (evidence_dir / "anything.txt").write_text("output", encoding="utf-8")
    ensure_validation_evidence_ready(_issue(), tmp_path, relaxed_config)


def test_format_check_disabled_by_issue_marker(tmp_path: Path) -> None:
    """An kc:evidence-format-waived marker skips per-item matching."""
    config = _legacy_config()
    evidence_dir = tmp_path / ".iar" / "evidence"
    evidence_dir.mkdir(parents=True)
    (evidence_dir / "rv-1-run.txt").write_text("$ demo run", encoding="utf-8")

    with pytest.raises(ValidationEvidenceError):
        ensure_validation_evidence_ready(_issue(), tmp_path, config)

    waived_body = _ISSUE_BODY_WITH_VALIDATION + format_evidence_format_waiver_marker("局部豁免理由")
    ensure_validation_evidence_ready(_issue(body=waived_body), tmp_path, config)


def test_extract_evidence_format_waiver_reason() -> None:
    """The format waiver line parses only inside the validation section."""
    prd_text = "\n".join(
        [
            "### Realistic Validation",
            "",
            "Evidence Format Waiver: 证据为外部系统回执，格式不固定。",
            "",
            "- [ ] **行为 A 真实验证**：通过 `demo run` 验证输出。",
        ]
    )
    waiver_reason = extract_evidence_format_waiver_reason(prd_text)
    assert waiver_reason is not None
    assert "外部系统" in waiver_reason
    assert extract_evidence_format_waiver_reason(_PRD_WITH_VALIDATION) is None


def test_build_issue_validation_section_with_format_waiver() -> None:
    """The format waiver materializes alongside the checklist, not instead."""
    section = build_issue_validation_section(
        checklist_items=["- [ ] item"],
        waiver_reason=None,
        format_waiver_reason="格式不固定",
    )
    assert "kc:evidence-format-waived" in section
    assert "- [ ] item" in section
    config = AppConfig()
    assert validation_required(section, config)
    assert not evidence_format_check_required(section, config)


def test_collect_evidence_coverage_problems_matches_items() -> None:
    """Coverage problems name the item number and demanded evidence kind."""
    checklist_items = [
        "- [ ] 帧流登录真实验证：浏览器操作（截图留证）。",
        "- [ ] WebSocket 端点真实验证：pytest 真实入口。",
    ]
    problems = collect_evidence_coverage_problems(checklist_items, [Path("rv-1-frame.txt")])
    assert len(problems) == 2
    assert "screenshot" in problems[0]
    assert "item 2" in problems[1]

    assert (
        collect_evidence_coverage_problems(
            checklist_items, [Path("rv-1-frame.png"), Path("rv-2-ws.txt")]
        )
        == []
    )


def test_extract_evidence_format_markers() -> None:
    """Markers are parsed into a {item_number: kind} mapping."""
    body = (
        "<!-- kc:evidence-format item=1 kind=screenshot -->\n"
        "<!-- kc:evidence-format item=2 kind=txt -->\n"
        "<!-- kc:evidence-format item=3 kind=none -->"
    )
    markers = extract_evidence_format_markers(body)
    assert markers == {1: "screenshot", 2: "txt"}


def test_extract_evidence_format_markers_ignores_unknown_kinds() -> None:
    """Unknown or 'none' kinds are skipped so future extensions are safe."""
    body = (
        "<!-- kc:evidence-format item=1 kind=screenshot -->\n"
        "<!-- kc:evidence-format item=2 kind=unknown -->"
    )
    markers = extract_evidence_format_markers(body)
    assert markers == {1: "screenshot"}


def test_demanded_evidence_kinds_prefers_marker() -> None:
    """When a marker exists for the item, it overrides regex matching."""
    item_text = "浏览器操作登录页（截图留证）。"
    body = "<!-- kc:evidence-format item=1 kind=txt -->"
    kinds = demanded_evidence_kinds(item_text, issue_body=body, item_number=1)
    assert len(kinds) == 1
    assert kinds[0].label == "plain-text capture (.txt/.log)"


def test_demanded_evidence_kinds_fallback_to_regex() -> None:
    """Without a marker, the function falls back to regex keyword matching."""
    item_text = "浏览器操作登录页（截图留证）。"
    kinds = demanded_evidence_kinds(item_text)
    assert len(kinds) == 1
    assert "screenshot" in kinds[0].label.lower()


def test_collect_evidence_coverage_problems_with_markers() -> None:
    """Coverage problems respect markers when issue_body is provided."""
    checklist_items = [
        "- [ ] item 1",
        "- [ ] item 2",
    ]
    body = "<!-- kc:evidence-format item=1 kind=screenshot -->"
    problems = collect_evidence_coverage_problems(
        checklist_items, [Path("rv-1-run.txt")], issue_body=body
    )
    assert len(problems) == 2
    assert "screenshot" in problems[0]
    assert "item 2" in problems[1]

    # Correct format satisfies the marker
    assert (
        collect_evidence_coverage_problems(
            checklist_items,
            [Path("rv-1-run.png"), Path("rv-2-cli.txt")],
            issue_body=body,
        )
        == []
    )


def test_ensure_evidence_dir_excluded_is_idempotent(tmp_path: Path) -> None:
    """legacy 配置：证据目录、摘要文件与 RV 缓存各排除一次。"""
    exclude_path = tmp_path / ".git" / "info" / "exclude"
    exclude_path.parent.mkdir(parents=True)
    exclude_path.write_text("existing-rule\n", encoding="utf-8")
    fake_runner = FakeProcessRunner(
        responses={
            ("git", "rev-parse", "--git-path", "info/exclude"): CommandResult(
                command=("git", "rev-parse", "--git-path", "info/exclude"),
                return_code=0,
                stdout=str(exclude_path),
                stderr="",
            )
        }
    )
    config = _legacy_config()

    ensure_evidence_dir_excluded(tmp_path, config, fake_runner)
    ensure_evidence_dir_excluded(tmp_path, config, fake_runner)

    exclude_lines = exclude_path.read_text(encoding="utf-8").splitlines()
    assert exclude_lines.count("/.iar/evidence/") == 1
    assert exclude_lines.count("/.kedacode/draft-pr-summary.md") == 1
    # The RV re-exec cache must also be excluded so it never dirties the
    # worktree or leaks into a commit, and it is appended exactly once.
    assert exclude_lines.count("/.iar/rv_reexec_cache.json") == 1
    assert "existing-rule" in exclude_lines


def test_ensure_evidence_dir_excluded_skips_dir_line_for_tasks_evidence(tmp_path: Path) -> None:
    """新约定下不整目录排除证据，同时保护摘要文件与 RV 复跑缓存。"""
    exclude_path = tmp_path / ".git" / "info" / "exclude"
    exclude_path.parent.mkdir(parents=True)
    exclude_path.write_text("existing-rule\n", encoding="utf-8")
    fake_runner = FakeProcessRunner(
        responses={
            ("git", "rev-parse", "--git-path", "info/exclude"): CommandResult(
                command=("git", "rev-parse", "--git-path", "info/exclude"),
                return_code=0,
                stdout=str(exclude_path),
                stderr="",
            )
        }
    )
    config = AppConfig()

    ensure_evidence_dir_excluded(tmp_path, config, fake_runner)
    ensure_evidence_dir_excluded(tmp_path, config, fake_runner)

    exclude_lines = exclude_path.read_text(encoding="utf-8").splitlines()
    assert not any(line.startswith("/tasks/evidence") for line in exclude_lines)
    assert exclude_lines.count("/.kedacode/draft-pr-summary.md") == 1
    assert exclude_lines.count("/.iar/rv_reexec_cache.json") == 1
    assert "existing-rule" in exclude_lines


def test_ensure_no_evidence_paths_in_changes_blocks_leak(tmp_path: Path) -> None:
    """legacy 配置：任何证据路径进 diff 都拒绝发布（逐字节不变的旧行为）。"""
    fake_runner = FakeProcessRunner(
        responses={
            ("git", "status", "--porcelain", "-z"): CommandResult(
                command=("git", "status", "--porcelain", "-z"),
                return_code=0,
                stdout="A  .iar/evidence/rv-1.png\0M  src/app.py\0",
                stderr="",
            )
        }
    )
    with pytest.raises(RuntimeError, match="evidence"):
        ensure_no_evidence_paths_in_changes(tmp_path, _legacy_config(), fake_runner)


def test_ensure_no_evidence_paths_in_changes_whitelist_semantics(tmp_path: Path) -> None:
    """新约定（默认 tasks/evidence）：放行 .md 文本报告，拦截其余证据产物。"""
    fake_runner = FakeProcessRunner(
        responses={
            ("git", "status", "--porcelain", "-z"): CommandResult(
                command=("git", "status", "--porcelain", "-z"),
                stdout=(
                    "A  tasks/evidence/P1-FEAT-x/rv-1-report.md\0"
                    "A  tasks/evidence/P1-FEAT-x/scripts/rv-1-oracle.py\0"
                    "M  src/app.py\0"
                ),
                return_code=0,
                stderr="",
            )
        }
    )
    with pytest.raises(RuntimeError, match="rv-1-oracle.py"):
        ensure_no_evidence_paths_in_changes(tmp_path, AppConfig(), fake_runner)


def test_ensure_no_evidence_paths_in_changes_allows_markdown_reports(tmp_path: Path) -> None:
    """新约定下证据目录内的 .md 报告随 PR 进版本库，不被发布前拦截。"""
    fake_runner = _status_runner(
        "A  tasks/evidence/P1-FEAT-x/P1-FEAT-x.evidence-report.md\0M  src/app.py\0"
    )
    ensure_no_evidence_paths_in_changes(tmp_path, AppConfig(), fake_runner)


def _status_runner(porcelain_stdout: str) -> FakeProcessRunner:
    """Build a runner whose ``git status --porcelain -z`` returns the given output."""
    return FakeProcessRunner(
        responses={
            ("git", "status", "--porcelain", "-z"): CommandResult(
                command=("git", "status", "--porcelain", "-z"),
                return_code=0,
                stdout=porcelain_stdout,
                stderr="",
            )
        }
    )


@pytest.mark.parametrize(
    "misplaced_path",
    (
        "scripts_evidence/capture_voice_evidence.sh",
        "scripts/evidence/capture.py",
        "scripts/evidence_helpers/seed.py",
        # 原豁免目录：本身已不再是合法去处。
        "scripts/rv_evidence/rv-1-login.py",
        # 与目录名无关：换任何新目录名，rv- / rv_ 前缀依然被拦。
        "scripts/rv_helpers/rv-2-probe.py",
        "tools/probes/rv_3_check.py",
        "RV-4-Shout.py",
        # 按用途而非按条目编号命名的取证脚本——keda 自身攒下过一批这种。
        "scripts/rv_capture.sh",
        "scripts/rv_render_png.py",
        "scripts/rv_setup_fixture.py",
        "tools/rv-probe.cjs",
    ),
)
def test_ensure_no_misplaced_evidence_helpers_enters_recovery(
    tmp_path: Path, misplaced_path: str
) -> None:
    """任何进入代码变更的 RV 脚本都会被证据门禁拒绝。"""
    fake_runner = _status_runner(f"A  {misplaced_path}\0")

    with pytest.raises(ValidationEvidenceError, match="RV scripts must never enter the code diff"):
        ensure_no_misplaced_evidence_helpers(tmp_path, AppConfig(), fake_runner)


@pytest.mark.parametrize(
    "allowed_path",
    (
        # 正常产品脚本不受影响——规则只匹配 rv 紧跟分隔符的 basename。
        "scripts/migrate_users.py",
        # 前缀相近但不匹配：revenue / rvalue / review 都不该被误伤。
        "src/backend/core/use_cases/revenue.py",
        "src/backend/core/shared/rvalue_cache.py",
        "src/backend/api/review.py",
        # 新约定证据目录内一律豁免（含 oracle 脚本子目录），其内部结构不受限。
        "tasks/evidence/P1-FEAT-20260716-x/scripts/rv-1-oracle.py",
        # 证据**产物**不归本规则管：下游按 docs/ai-standards/testing.md 把
        # 截图/日志归档到 tasks/evidence/<prd>/，拿"RV scripts must never enter
        # the code diff"去拦一张 PNG 既不自洽，也会打断那套既定流程。
        "tasks/evidence/P1-FEAT-20260716-x/rv-1-share.png",
        "tasks/evidence/P1-FEAT-20260722-y/rv-3-pytest.txt",
        "tasks/evidence/P1-FEAT-20260722-y/rv-7-admin.webm",
        "tasks/evidence/P1-FEAT-20260728-z/rv-13.html",
    ),
)
def test_ensure_no_misplaced_evidence_helpers_allows_legitimate_paths(
    tmp_path: Path, allowed_path: str
) -> None:
    """产品脚本与证据目录内的 oracle 都不该被拦。"""
    ensure_no_misplaced_evidence_helpers(
        tmp_path, AppConfig(), _status_runner(f"A  {allowed_path}\0")
    )


@pytest.mark.parametrize(
    "legacy_allowed_path",
    (
        # legacy 证据目录内一律豁免（显式配置 .iar/evidence 的仓库行为不变）。
        ".iar/evidence/scripts/rv-1-oracle.py",
        ".iar/evidence/scripts/rv_capture.sh",
    ),
)
def test_ensure_no_misplaced_evidence_helpers_allows_legacy_evidence_dir(
    tmp_path: Path, legacy_allowed_path: str
) -> None:
    """显式 legacy 配置下，``.iar/evidence/`` 内路径仍被豁免。"""
    ensure_no_misplaced_evidence_helpers(
        tmp_path, _legacy_config(), _status_runner(f"A  {legacy_allowed_path}\0")
    )


def test_list_evidence_upload_files_skips_bytecode_caches(tmp_path: Path) -> None:
    """oracle 被 pytest 收集过会留下 __pycache__/*.pyc，不该推到证据分支。"""
    evidence_dir = tmp_path / ".iar" / "evidence"
    (evidence_dir / "scripts" / "__pycache__").mkdir(parents=True)
    (evidence_dir / "rv-1-run.txt").write_text("captured\n", encoding="utf-8")
    (evidence_dir / "scripts" / "rv-1-oracle.py").write_text("assert x\n", encoding="utf-8")
    (evidence_dir / "scripts" / "__pycache__" / "rv-1-oracle.cpython-313.pyc").write_bytes(b"\x00")
    (evidence_dir / "scripts" / "stray.pyc").write_bytes(b"\x00")

    uploaded = list_evidence_upload_files(tmp_path, _legacy_config())

    assert uploaded == ["rv-1-run.txt", "scripts/rv-1-oracle.py"]


def test_ensure_no_misplaced_evidence_helpers_expands_untracked_directory(
    tmp_path: Path,
) -> None:
    """未跟踪目录只输出一行 ``?? dir/``，必须展开后逐文件判定。"""
    rv_script_path = tmp_path / "scripts" / "rv_evidence" / "rv-1-login.py"
    rv_script_path.parent.mkdir(parents=True)
    rv_script_path.write_text("print('ok')\n", encoding="utf-8")

    with pytest.raises(ValidationEvidenceError, match="rv-1-login.py"):
        ensure_no_misplaced_evidence_helpers(
            tmp_path, AppConfig(), _status_runner("?? scripts/rv_evidence/\0")
        )


def test_warn_legacy_evidence_helpers_warns_without_blocking(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """已提交的历史违规只记 WARNING，不抛异常。"""
    fake_runner = FakeProcessRunner(
        responses={
            ("git", "ls-files", "-z"): CommandResult(
                command=("git", "ls-files", "-z"),
                return_code=0,
                stdout="scripts_evidence/capture.py\0src/backend/core/runtime.py\0",
                stderr="",
            )
        }
    )

    with caplog.at_level(logging.WARNING):
        warn_legacy_evidence_helpers(tmp_path, AppConfig(), fake_runner)

    assert "scripts_evidence/capture.py" in caplog.text
    assert "src/backend/core/runtime.py" not in caplog.text


def test_warn_legacy_evidence_helpers_stays_silent_when_git_fails(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """告警路径不得因 git 失败中断交付。"""
    fake_runner = FakeProcessRunner(
        responses={
            ("git", "ls-files", "-z"): CommandResult(
                command=("git", "ls-files", "-z"),
                return_code=128,
                stdout="",
                stderr="not a git repository",
            )
        }
    )

    with caplog.at_level(logging.WARNING):
        warn_legacy_evidence_helpers(tmp_path, AppConfig(), fake_runner)

    assert caplog.text == ""


def test_list_evidence_upload_files_recurses_while_listing_stays_flat(tmp_path: Path) -> None:
    """上传清单递归取子目录，证据对账清单必须保持单层。"""
    config = AppConfig()
    evidence_dir = tmp_path / config.validation.evidence_dir
    (evidence_dir / "scripts").mkdir(parents=True)
    (evidence_dir / "rv-1-run.txt").write_text("out\n", encoding="utf-8")
    (evidence_dir / "scripts" / "rv-1-oracle.py").write_text("print(1)\n", encoding="utf-8")
    (evidence_dir / ".hidden.txt").write_text("skip\n", encoding="utf-8")

    assert list_evidence_upload_files(tmp_path, config) == [
        "rv-1-run.txt",
        "scripts/rv-1-oracle.py",
    ]
    assert [path.name for path in list_evidence_files(tmp_path, config)] == ["rv-1-run.txt"]


def test_evidence_oracle_digest_tracks_content(tmp_path: Path) -> None:
    """oracle 内容变化必须改变摘要；目录缺失时摘要稳定。"""
    config = AppConfig()
    evidence_dir = tmp_path / config.validation.evidence_dir
    evidence_dir.mkdir(parents=True)

    assert evidence_oracle_digest(tmp_path, config) == "-"

    oracle_path = evidence_dir / "scripts" / "rv-1-oracle.py"
    oracle_path.parent.mkdir()
    oracle_path.write_text("assert real_check()\n", encoding="utf-8")
    original_digest = evidence_oracle_digest(tmp_path, config)
    assert original_digest != "-"
    assert evidence_oracle_digest(tmp_path, config) == original_digest

    oracle_path.write_text("pass  # assertions gutted\n", encoding="utf-8")
    assert evidence_oracle_digest(tmp_path, config) != original_digest


# ---------------------------------------------------------------------------
# PR body 勾选清单区块
# ---------------------------------------------------------------------------


def test_checklist_block_roundtrip_and_reset() -> None:
    """The block parses its own output and resets ticked boxes."""
    block = build_validation_checklist_block(["- [ ] item A", "- [ ] item B"])
    pr_body = f"Closes #42\n\n{block}\n"

    unchecked_state = parse_validation_checklist_state(pr_body)
    assert unchecked_state is not None
    assert (unchecked_state.total, unchecked_state.unchecked_count) == (2, 2)

    ticked_body = pr_body.replace("- [ ] item A", "- [x] item A").replace(
        "- [ ] item B", "- [X] item B"
    )
    ticked_state = parse_validation_checklist_state(ticked_body)
    assert ticked_state is not None
    assert ticked_state.checked_count == 2
    assert ticked_state.unchecked_count == 0

    reset_body = reset_validation_checklist(ticked_body)
    reset_state = parse_validation_checklist_state(reset_body)
    assert reset_state is not None
    assert reset_state.unchecked_count == 2
    # 区块外的内容保持不变
    assert reset_body.startswith("Closes #42")


def test_parse_checklist_state_without_block() -> None:
    """PR bodies without the marker block return None."""
    assert parse_validation_checklist_state("plain body") is None


@pytest.mark.parametrize(
    ("pr_body", "expected_marker"),
    [
        (build_validation_checklist_block(["- [ ] item A"]), None),
        ("plain body", None),
        (
            "<!-- iar:realistic-validation version=1 total=1 -->\n- [ ] item A\n",
            "iar:realistic-validation version=1 total=1",
        ),
        (
            "<!-- kc:realistic-validation version=1 -->\n- [ ] item A\n",
            "kc:realistic-validation version=1",
        ),
        (
            "Closes #42\n\n```markdown\n<!-- iar:realistic-validation version=1 total=1 -->\n```\n",
            None,
        ),
    ],
    ids=["production", "no-block", "legacy-prefix", "truncated-shape", "fenced-example"],
)
def test_find_unrecognized_validation_block_marker(
    pr_body: str, expected_marker: str | None
) -> None:
    """签收区块可读性判定抓住旧前缀与残缺形态，放过当前契约区块与围栏示例。"""
    assert find_unrecognized_validation_block_marker(pr_body) == expected_marker


# ---------------------------------------------------------------------------
# 证据上传与 PR 证据评论
# ---------------------------------------------------------------------------


def _evidence_worktree(tmp_path: Path) -> tuple[Path, Path]:
    evidence_dir = tmp_path / ".iar" / "evidence"
    evidence_dir.mkdir(parents=True)
    (evidence_dir / "rv-1-shot.png").write_bytes(b"png")
    (evidence_dir / "rv-2-cli.txt").write_text("$ demo run\nok\n", encoding="utf-8")
    return tmp_path, evidence_dir


class _SequencedMktreeRunner(FakeProcessRunner):
    """FakeProcessRunner 变体：``git mktree -z`` 按调用顺序返回不同 tree SHA。

    嵌套树要连续调用多次 ``mktree``（子树在前、根树在后），而基类按命令元组做
    单值映射，无法区分同一命令的第 N 次调用。
    """

    def __init__(
        self,
        *,
        responses: dict[tuple[str, ...], CommandResult],
        mktree_shas: list[str],
    ) -> None:
        super().__init__(responses=responses)
        self._pending_mktree_shas = list(mktree_shas)

    def run(self, command: Sequence[str], **kwargs: object) -> CommandResult:  # type: ignore[override]
        if list(command) == ["git", "mktree", "-z"]:
            self.responses[("git", "mktree", "-z")] = CommandResult(
                ("git", "mktree", "-z"), 0, f"{self._pending_mktree_shas.pop(0)}\n", ""
            )
        return super().run(command, **kwargs)  # type: ignore[arg-type]


def test_upload_evidence_branch_nests_oracle_subdirectory(tmp_path: Path) -> None:
    """``{evidence_dir}/scripts/`` 的 oracle 源码要以子树形式随证据上传。

    ``git mktree`` 是扁平的：子目录必须先成树，父层再以 ``040000 tree <sha>``
    引用它。少了这一步，审阅者在证据分支上只能看到产出物、看不到产出它的断言。
    """
    worktree_path, evidence_dir = _evidence_worktree(tmp_path)
    oracle_path = evidence_dir / "scripts" / "rv-1-oracle.py"
    oracle_path.parent.mkdir()
    oracle_path.write_text("assert real_check()\n", encoding="utf-8")
    config = _legacy_config()
    responses = {
        ("git", "hash-object", "-w", "--", str(evidence_dir / "rv-1-shot.png")): CommandResult(
            ("git",), 0, "blob1\n", ""
        ),
        ("git", "hash-object", "-w", "--", str(evidence_dir / "rv-2-cli.txt")): CommandResult(
            ("git",), 0, "blob2\n", ""
        ),
        ("git", "hash-object", "-w", "--", str(oracle_path)): CommandResult(
            ("git",), 0, "blob3\n", ""
        ),
        ("git", "commit-tree", "roottree", "-m", "Realistic Validation evidence for issue #42"): (
            CommandResult(("git",), 0, "commit1\n", "")
        ),
    }
    fake_runner = _SequencedMktreeRunner(responses=responses, mktree_shas=["subtree", "roottree"])

    upload = upload_evidence_branch(
        issue=_issue(),
        worktree_path=worktree_path,
        config=config,
        process_runner=fake_runner,
    )

    assert upload is not None
    assert upload.file_names == ("rv-1-shot.png", "rv-2-cli.txt", "scripts/rv-1-oracle.py")
    mktree_inputs = [
        fake_runner.input_texts[index]
        for index, call in enumerate(fake_runner.calls)
        if call == ["git", "mktree", "-z"]
    ]
    assert len(mktree_inputs) == 2
    # 子树只含 basename，不含目录前缀。
    assert mktree_inputs[0] == "100644 blob blob3\trv-1-oracle.py\0"
    # 根树以 040000 tree 引用子树，模式位不是 40000 也不是 100644。
    assert "040000 tree subtree\tscripts" in mktree_inputs[1]
    assert "100644 blob blob1\trv-1-shot.png" in mktree_inputs[1]


def test_upload_evidence_branch_uses_orphan_plumbing(tmp_path: Path) -> None:
    """Evidence is pushed via hash-object/mktree/commit-tree without parents."""
    worktree_path, evidence_dir = _evidence_worktree(tmp_path)
    config = _legacy_config()
    responses = {
        (
            "git",
            "hash-object",
            "-w",
            "--",
            str(evidence_dir / "rv-1-shot.png"),
        ): CommandResult(("git",), 0, "blob1\n", ""),
        (
            "git",
            "hash-object",
            "-w",
            "--",
            str(evidence_dir / "rv-2-cli.txt"),
        ): CommandResult(("git",), 0, "blob2\n", ""),
        ("git", "mktree", "-z"): CommandResult(("git", "mktree", "-z"), 0, "tree1\n", ""),
        (
            "git",
            "commit-tree",
            "tree1",
            "-m",
            "Realistic Validation evidence for issue #42",
        ): CommandResult(("git",), 0, "commit1\n", ""),
    }
    fake_runner = FakeProcessRunner(responses=responses)

    upload = upload_evidence_branch(
        issue=_issue(),
        worktree_path=worktree_path,
        config=config,
        process_runner=fake_runner,
    )

    assert upload is not None
    assert upload.branch == "kc-evidence/issue-42"
    assert upload.commit_sha == "commit1"
    assert upload.file_names == ("rv-1-shot.png", "rv-2-cli.txt")
    # mktree 输入两条以 NUL 结尾的 blob 条目，不含换行（Windows 文本模式会把换行改成 CRLF）
    mktree_input = fake_runner.input_texts[fake_runner.calls.index(["git", "mktree", "-z"])]
    assert mktree_input == (
        "100644 blob blob1\trv-1-shot.png\x00100644 blob blob2\trv-2-cli.txt\x00"
    )
    # commit-tree 无 -p 参数（orphan 提交）
    commit_tree_call = next(
        call for call in fake_runner.calls if call[:2] == ["git", "commit-tree"]
    )
    assert "-p" not in commit_tree_call
    assert [
        "git",
        "push",
        "--force",
        config.git.remote,
        "commit1:refs/heads/kc-evidence/issue-42",
    ] in fake_runner.calls


def test_publish_review_page_round_trips_through_independent_git_checkout(
    tmp_path: Path,
) -> None:
    """真实发布入口把人审页与图片推入远端并可从独立 checkout 读回。

    回归：进程执行器以文本模式写 stdin，Windows 会把 ``mktree`` 输入里的换行改成
    CRLF，git 把 ``\\r`` 收进文件名，PR 证据评论里的链接因此全部 404。
    """
    from backend.infrastructure.process_runner import SubprocessRunner

    worktree_path, evidence_dir = _evidence_worktree(tmp_path / "worktree")
    (evidence_dir / "scripts").mkdir()
    (evidence_dir / "scripts" / "rv-1-oracle.py").write_text("assert True\n", encoding="utf-8")
    (evidence_dir / "review.md").write_text(
        "# Human review\n\n![Screenshot](review.png)\n", encoding="utf-8"
    )
    (evidence_dir / "review.png").write_bytes(b"review image")
    (evidence_dir / "evidence.json").write_text(
        json.dumps({"review_page": "review.md"}), encoding="utf-8"
    )
    remote_path = tmp_path / "remote.git"
    for git_command, command_cwd in (
        (["git", "init", "-q", "--bare", str(remote_path)], tmp_path),
        (["git", "init", "-q"], worktree_path),
        # CI 机器没有全局 git 身份，commit-tree 需要仓库级身份。
        (["git", "config", "user.name", "Evidence Test"], worktree_path),
        (["git", "config", "user.email", "evidence-test@example.com"], worktree_path),
        (["git", "remote", "add", "origin", str(remote_path)], worktree_path),
    ):
        subprocess.run(git_command, cwd=command_cwd, check=True, capture_output=True)
    config = _legacy_config()

    upload = publish_validation_evidence_artifacts(
        issue=_issue(),
        worktree_path=worktree_path,
        config=config,
        process_runner=SubprocessRunner(),
    )

    assert upload is not None
    assert config.git.remote == "origin"
    tree_listing = subprocess.run(
        ["git", "ls-tree", "-r", "-z", "--name-only", upload.branch],
        cwd=remote_path,
        check=True,
        capture_output=True,
    ).stdout
    assert tree_listing.split(b"\0")[:-1] == [
        b"evidence.json",
        b"review.md",
        b"review.png",
        b"rv-1-shot.png",
        b"rv-2-cli.txt",
        b"scripts/rv-1-oracle.py",
    ]
    independent_checkout = tmp_path / "independent-checkout"
    subprocess.run(
        [
            "git",
            "clone",
            "--quiet",
            "--branch",
            upload.branch,
            str(remote_path),
            str(independent_checkout),
        ],
        cwd=tmp_path,
        check=True,
        capture_output=True,
    )
    assert (independent_checkout / "review.md").read_text(encoding="utf-8") == (
        "# Human review\n\n![Screenshot](review.png)\n"
    )
    assert (independent_checkout / "review.png").read_bytes() == b"review image"


@pytest.mark.parametrize("issue_body", ["plain issue", _ISSUE_BODY_WITH_VALIDATION])
def test_publish_review_page_for_regular_and_validation_issues(
    issue_body: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """普通 Issue 与 PRD Issue 都把清单声明的人审页交给既有上传流程。"""
    from backend.core.use_cases import agent_runner_validation_publication as publication_module

    worktree_path, evidence_dir = _evidence_worktree(tmp_path)
    (evidence_dir / "review.md").write_text("# Review\n", encoding="utf-8")
    (evidence_dir / "evidence.json").write_text(
        json.dumps({"review_page": "review.md"}), encoding="utf-8"
    )
    issue = _issue(body=issue_body)
    uploaded_requests: list[dict[str, object]] = []

    def capture_upload(**request_fields: object) -> EvidenceUpload:
        uploaded_requests.append(request_fields)
        return EvidenceUpload(
            branch="iar-evidence/issue-42",
            commit_sha="commit-42",
            file_names=("evidence.json", "review.md"),
        )

    monkeypatch.setattr(publication_module, "upload_evidence_branch", capture_upload)

    upload = publish_validation_evidence_artifacts(
        issue=issue,
        worktree_path=worktree_path,
        config=_legacy_config(),
        process_runner=FakeProcessRunner(),
    )

    assert upload is not None
    assert upload.file_names == ("evidence.json", "review.md")
    assert uploaded_requests[0]["issue"] == issue


def test_publish_other_evidence_with_missing_page_diagnosis(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """缺少人审页只写诊断，不拦截普通 Issue 的其他证据上传。"""
    from backend.core.use_cases import agent_runner_validation_publication as publication_module

    worktree_path, _evidence_dir = _evidence_worktree(tmp_path)
    upload_requests: list[dict[str, object]] = []

    def capture_upload(**request_fields: object) -> EvidenceUpload:
        upload_requests.append(request_fields)
        return EvidenceUpload(
            branch="iar-evidence/issue-42",
            commit_sha="commit-42",
            file_names=("rv-1-shot.png", "rv-2-cli.txt"),
        )

    monkeypatch.setattr(publication_module, "upload_evidence_branch", capture_upload)

    upload = publish_validation_evidence_artifacts(
        issue=_issue(body="plain issue"),
        worktree_path=worktree_path,
        config=_legacy_config(),
        process_runner=FakeProcessRunner(),
    )

    assert upload is not None
    assert upload_requests
    assert "No declared or conventional human review Markdown page" in caplog.text


def test_upload_evidence_branch_returns_none_without_files(tmp_path: Path) -> None:
    """Empty evidence directories skip the upload."""
    upload = upload_evidence_branch(
        issue=_issue(),
        worktree_path=tmp_path,
        config=AppConfig(),
        process_runner=FakeProcessRunner(),
    )
    assert upload is None


def test_build_evidence_comment_embeds_images_and_quotes_text(
    tmp_path: Path,
) -> None:
    """Images embed via blob raw links; text files are quoted inline."""
    worktree_path, _evidence_dir = _evidence_worktree(tmp_path)
    config = _legacy_config()
    comment = build_evidence_comment(
        upload=EvidenceUpload(
            branch="iar-evidence/issue-42",
            commit_sha="commit1",
            file_names=("rv-1-shot.png", "rv-2-cli.txt"),
        ),
        worktree_path=worktree_path,
        config=config,
        pr_url="https://github.com/example/repo/pull/7",
        head_sha="abc1234",
    )

    assert (
        "![rv-1-shot.png](https://github.com/example/repo/blob/"
        "iar-evidence/issue-42/rv-1-shot.png?raw=true)" in comment
    )
    assert "$ demo run" in comment
    evidence_marker = parse_latest_evidence_marker([comment])
    assert evidence_marker is not None
    assert evidence_marker.head_sha == "abc1234"
    assert evidence_marker.branch == "iar-evidence/issue-42"
    assert evidence_marker.count == 2


def test_build_evidence_comment_records_stable_pr_identity(tmp_path: Path) -> None:
    """New evidence comments expose a v2 patch identity while v1 remains compatible."""
    worktree_path, _evidence_dir = _evidence_worktree(tmp_path)
    base_sha = "b" * 40
    patch_id = "c" * 40
    comment = build_evidence_comment(
        upload=EvidenceUpload(
            branch="iar-evidence/issue-42",
            commit_sha="commit1",
            file_names=("rv-1-shot.png",),
        ),
        worktree_path=worktree_path,
        config=_legacy_config(),
        pr_url="https://github.com/example/repo/pull/7",
        head_sha="a" * 40,
        base_sha=base_sha,
        patch_id=patch_id,
    )

    evidence_marker = parse_latest_evidence_marker([comment])
    assert evidence_marker is not None
    assert evidence_marker.base_sha == base_sha
    assert evidence_marker.patch_id == patch_id
    assert f"version=2 head={'a' * 40} base={base_sha} patch={patch_id}" in comment


def test_parse_pr_number() -> None:
    """PR numbers parse from canonical GitHub URLs."""
    assert parse_pr_number("https://github.com/example/repo/pull/123") == 123
    assert parse_pr_number("not a url") is None


def test_publish_validation_evidence_posts_pr_comment(tmp_path: Path) -> None:
    """The composite helper uploads evidence and comments on the PR."""
    worktree_path, evidence_dir = _evidence_worktree(tmp_path)
    config = _legacy_config()
    responses = {
        (
            "git",
            "hash-object",
            "-w",
            "--",
            str(evidence_dir / "rv-1-shot.png"),
        ): CommandResult(("git",), 0, "blob1\n", ""),
        (
            "git",
            "hash-object",
            "-w",
            "--",
            str(evidence_dir / "rv-2-cli.txt"),
        ): CommandResult(("git",), 0, "blob2\n", ""),
        ("git", "mktree", "-z"): CommandResult(("git", "mktree", "-z"), 0, "tree1\n", ""),
        (
            "git",
            "commit-tree",
            "tree1",
            "-m",
            "Realistic Validation evidence for issue #42",
        ): CommandResult(("git",), 0, "commit1\n", ""),
    }
    fake_runner = FakeProcessRunner(responses=responses)
    fake_client = FakeGitHubClient()

    upload = publish_validation_evidence(
        issue=_issue(),
        worktree_path=worktree_path,
        config=config,
        github_client=fake_client,
        process_runner=fake_runner,
        pr_url="https://github.com/example/repo/pull/7",
        head_sha="abc1234",
    )

    assert upload is not None
    pr_comment_calls = [call for call in fake_client.calls if call["method"] == "comment_pr"]
    assert len(pr_comment_calls) == 1
    assert pr_comment_calls[0]["pr_number"] == 7
    assert "kc:validation-evidence" in pr_comment_calls[0]["body"]


def test_publish_validation_evidence_binds_stable_pr_identity(tmp_path: Path) -> None:
    """Evidence publication emits v2 when current PR Git objects are available."""
    worktree_path, evidence_dir = _evidence_worktree(tmp_path)
    config = _legacy_config()
    base_sha = "a" * 40
    head_sha = "b" * 40
    patch_id = "d" * 40
    fake_client = FakeGitHubClient()
    fake_client.set_pr_context(
        "task/42",
        PullRequestContext(
            pr_url="https://github.com/example/repo/pull/7",
            branch="task/42",
            head_sha=head_sha,
            base_sha=base_sha,
            number=7,
        ),
    )
    responses = {
        (
            "git",
            "hash-object",
            "-w",
            "--",
            str(evidence_dir / "rv-1-shot.png"),
        ): CommandResult(("git",), 0, "blob1\n", ""),
        (
            "git",
            "hash-object",
            "-w",
            "--",
            str(evidence_dir / "rv-2-cli.txt"),
        ): CommandResult(("git",), 0, "blob2\n", ""),
        ("git", "mktree", "-z"): CommandResult(("git", "mktree", "-z"), 0, "tree1\n", ""),
        (
            "git",
            "commit-tree",
            "tree1",
            "-m",
            "Realistic Validation evidence for issue #42",
        ): CommandResult(("git",), 0, "commit1\n", ""),
        **_patch_identity_responses(
            base_sha=base_sha,
            head_sha=head_sha,
            merge_base_sha="c" * 40,
            patch_id=patch_id,
        ),
    }

    upload = publish_validation_evidence(
        issue=_issue(),
        worktree_path=worktree_path,
        config=config,
        github_client=fake_client,
        process_runner=FakeProcessRunner(responses=responses),
        pr_url="https://github.com/example/repo/pull/7",
        head_sha=head_sha,
    )

    assert upload is not None
    comment = next(call["body"] for call in fake_client.calls if call["method"] == "comment_pr")
    marker = parse_latest_evidence_marker([comment])
    assert marker is not None
    assert marker.base_sha == base_sha
    assert marker.head_sha == head_sha
    assert marker.patch_id == patch_id


def test_repair_evidence_refuses_mismatched_pr_head_before_upload(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """修复发布在上传前核对 PR 分支与提交，错版或未知目标均不写证据。"""
    worktree_path, _evidence_dir = _evidence_worktree(tmp_path)
    fake_client = FakeGitHubClient()
    fake_client.set_pr_context(
        "task/42",
        PullRequestContext(
            pr_url="https://github.com/example/repo/pull/7",
            branch="task/42",
            head_sha="advanced-sha",
            base_sha="base-sha",
            number=7,
        ),
    )
    upload_calls: list[object] = []
    monkeypatch.setattr(
        validation_publication,
        "publish_validation_evidence_artifacts",
        lambda **kwargs: upload_calls.append(kwargs),
    )

    with pytest.raises(RuntimeError, match="expected branch task/42 at head repair-sha"):
        publish_validation_evidence(
            issue=_issue(),
            worktree_path=worktree_path,
            config=_legacy_config(),
            github_client=fake_client,
            process_runner=FakeProcessRunner(),
            pr_url="https://github.com/example/repo/pull/7",
            head_sha="repair-sha",
            require_matching_head=True,
            expected_branch="task/42",
        )

    assert upload_calls == []
    assert not any(call["method"] == "comment_pr" for call in fake_client.calls)


def test_repair_evidence_publishes_matching_pr_head_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """PR 分支和 SHA 匹配时仅发布一条绑定该 SHA 的证据评论。"""
    worktree_path, _evidence_dir = _evidence_worktree(tmp_path)
    fake_client = FakeGitHubClient()
    fake_client.set_pr_context(
        "task/42",
        PullRequestContext(
            pr_url="https://github.com/example/repo/pull/7",
            branch="task/42",
            head_sha="repair-sha",
            base_sha="base-sha",
            number=7,
        ),
    )
    artifact_uploads: list[object] = []
    monkeypatch.setattr(
        validation_publication,
        "publish_validation_evidence_artifacts",
        lambda **kwargs: (
            artifact_uploads.append(kwargs)
            or EvidenceUpload("evidence/issue-42", "evidence-commit", ("rv-1.txt", "old.txt"))
        ),
    )

    upload = publish_validation_evidence(
        issue=_issue(),
        worktree_path=worktree_path,
        config=_legacy_config(),
        github_client=fake_client,
        process_runner=FakeProcessRunner(),
        pr_url="https://github.com/example/repo/pull/7",
        head_sha="repair-sha",
        require_matching_head=True,
        expected_branch="task/42",
        repair_files=frozenset({"rv-1.txt"}),
    )

    comments = [call for call in fake_client.calls if call["method"] == "comment_pr"]
    assert upload is not None
    assert len(artifact_uploads) == 1
    assert len(comments) == 1
    assert "head=repair-sha" in comments[0]["body"]
    assert "rv-1.txt" in comments[0]["body"] and "old.txt" not in comments[0]["body"]
    assert upload.file_names == ("rv-1.txt", "old.txt")


def test_repair_evidence_rechecks_pr_head_after_upload_before_comment(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """上传期间 PR 前进时只留下不可引用的证据提交，不发布错版评论。"""
    worktree_path, _evidence_dir = _evidence_worktree(tmp_path)
    fake_client = FakeGitHubClient()
    expected_context = PullRequestContext(
        pr_url="https://github.com/example/repo/pull/7",
        branch="task/42",
        head_sha="repair-sha",
        base_sha="base-sha",
        number=7,
    )
    advanced_context = PullRequestContext(
        pr_url=expected_context.pr_url,
        branch="task/42",
        head_sha="later-sha",
        base_sha="base-sha",
        number=7,
    )
    fake_client.set_pr_context("task/42", expected_context)
    original_get_context = fake_client.get_pull_request_context
    context_reads = 0

    def advance_after_upload(branch: str, *, require_success: bool = False):
        nonlocal context_reads
        context_reads += 1
        if context_reads == 2:
            fake_client.set_pr_context("task/42", advanced_context)
        return original_get_context(branch, require_success=require_success)

    fake_client.get_pull_request_context = advance_after_upload  # type: ignore[method-assign]
    monkeypatch.setattr(
        validation_publication,
        "publish_validation_evidence_artifacts",
        lambda **kwargs: EvidenceUpload("evidence/issue-42", "evidence-commit", ("rv-1.txt",)),
    )

    with pytest.raises(RuntimeError, match="expected branch task/42 at head repair-sha"):
        publish_validation_evidence(
            issue=_issue(),
            worktree_path=worktree_path,
            config=_legacy_config(),
            github_client=fake_client,
            process_runner=FakeProcessRunner(),
            pr_url="https://github.com/example/repo/pull/7",
            head_sha="repair-sha",
            require_matching_head=True,
            expected_branch="task/42",
        )

    assert context_reads == 2
    assert not any(call["method"] == "comment_pr" for call in fake_client.calls)


def test_publish_validation_evidence_skips_when_not_required(
    tmp_path: Path,
) -> None:
    """Issues without a validation checklist skip evidence publication."""
    fake_client = FakeGitHubClient()
    upload = publish_validation_evidence(
        issue=_issue(body="plain"),
        worktree_path=tmp_path,
        config=AppConfig(),
        github_client=fake_client,
        process_runner=FakeProcessRunner(),
        pr_url="https://github.com/example/repo/pull/7",
        head_sha="abc1234",
    )
    assert upload is None
    assert all(call["method"] != "comment_pr" for call in fake_client.calls)


def test_publish_validation_evidence_best_effort_swallows_comment_failure(
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """A comment_pr failure must be logged and swallowed, never raised.

    Regression for a production incident: evidence upload succeeded but the
    trailing ``gh pr comment`` hit a transient GitHub edge error, and the
    caller (first-run publish / rework refresh / manual recover) rolled the
    whole Issue back to ``agent/failed`` over what is purely an audit-trail
    comment. The composite helper must degrade gracefully instead.
    """
    worktree_path, evidence_dir = _evidence_worktree(tmp_path)
    config = _legacy_config()
    responses = {
        (
            "git",
            "hash-object",
            "-w",
            "--",
            str(evidence_dir / "rv-1-shot.png"),
        ): CommandResult(("git",), 0, "blob1\n", ""),
        (
            "git",
            "hash-object",
            "-w",
            "--",
            str(evidence_dir / "rv-2-cli.txt"),
        ): CommandResult(("git",), 0, "blob2\n", ""),
        ("git", "mktree", "-z"): CommandResult(("git", "mktree", "-z"), 0, "tree1\n", ""),
        (
            "git",
            "commit-tree",
            "tree1",
            "-m",
            "Realistic Validation evidence for issue #42",
        ): CommandResult(("git",), 0, "commit1\n", ""),
    }
    fake_runner = FakeProcessRunner(responses=responses)

    class _EdgeErrorOnCommentClient(FakeGitHubClient):
        def comment_pr(self, pr_number: int, body: str) -> None:
            raise RuntimeError('non-200 OK status code: 499 token=secret-value-12345 body: ""')

    caplog.set_level(logging.WARNING, logger="backend.core.use_cases.agent_runner_validation")

    upload = publish_validation_evidence_best_effort(
        issue=_issue(),
        worktree_path=worktree_path,
        config=config,
        github_client=_EdgeErrorOnCommentClient(),
        process_runner=fake_runner,
        pr_url="https://github.com/example/repo/pull/7",
        head_sha="abc1234",
    )

    assert upload is None
    assert "non-fatal" in caplog.text
    assert "Issue #42" in caplog.text
    assert "secret-value-12345" not in caplog.text
    assert "token=[redacted]" in caplog.text


# ---------------------------------------------------------------------------
# publish_changes 集成（清单注入与泄漏守卫）
# ---------------------------------------------------------------------------


def test_publish_changes_appends_checklist_block(tmp_path: Path) -> None:
    """PR bodies gain the marker-wrapped human sign-off checklist."""
    fake_runner = FakeProcessRunner(
        responses={
            ("git", "branch", "--show-current"): CommandResult(("git",), 0, "task/42\n", ""),
            ("git", "remote"): CommandResult(("git",), 0, "origin\n", ""),
        }
    )
    fake_client = FakeGitHubClient()

    publish_changes(
        _issue(),
        tmp_path,
        AppConfig(),
        fake_client,
        fake_runner,
    )

    draft_pr_call = next(call for call in fake_client.calls if call["method"] == "create_draft_pr")
    assert "kc:realistic-validation version=1 total=2" in draft_pr_call["body"]
    assert "kc:realistic-validation-end" in draft_pr_call["body"]


def test_publish_changes_skips_checklist_for_waived_issue(tmp_path: Path) -> None:
    """Waived issues publish without the sign-off checklist."""
    fake_runner = FakeProcessRunner(
        responses={
            ("git", "branch", "--show-current"): CommandResult(("git",), 0, "task/42\n", ""),
            ("git", "remote"): CommandResult(("git",), 0, "origin\n", ""),
        }
    )
    fake_client = FakeGitHubClient()
    waived_body = _ISSUE_BODY_WITH_VALIDATION + format_validation_waiver_marker("ok")

    publish_changes(
        _issue(body=waived_body),
        tmp_path,
        AppConfig(),
        fake_client,
        fake_runner,
    )

    draft_pr_call = next(call for call in fake_client.calls if call["method"] == "create_draft_pr")
    assert "kc:realistic-validation" not in draft_pr_call["body"]


# ---------------------------------------------------------------------------
# daemon 软门禁
# ---------------------------------------------------------------------------


class _GateGitHubClient(FakeGitHubClient):
    """Fake client with review issues and PR contexts for gate tests."""

    def __init__(self, review_issues: list[IssueSummary]) -> None:
        super().__init__()
        self._review_issues = review_issues

    def list_review_candidate_issues(self, labels, limit):  # noqa: ANN001, D102
        super().list_review_candidate_issues(labels, limit)
        return list(self._review_issues)


def _gate_setup(
    *,
    pr_body: str,
    pr_head: str = "abc1111",
    pr_base: str = "basesha",
    evidence_head: str | None = "abc1111",
    evidence_base: str | None = None,
    evidence_patch_id: str | None = None,
    issue_labels: tuple[str, ...] = ("agent/automated-review-passed",),
) -> tuple[_GateGitHubClient, IssueSummary]:
    review_issue = IssueSummary(
        number=42,
        title="Demo",
        url="https://github.com/example/repo/issues/42",
        body=_ISSUE_BODY_WITH_VALIDATION,
        labels=issue_labels,
    )
    gate_client = _GateGitHubClient([review_issue])
    lifecycle_comment = "\n".join(
        [
            format_event_marker(
                phase="draft_pr_created",
                cycle=1,
                head_sha=pr_head,
                pr_branch="task/42",
            ),
            "Draft PR created.",
        ]
    )
    gate_client._issue_comments[42] = [lifecycle_comment]
    gate_client._pr_contexts["task/42"] = PullRequestContext(
        pr_url="https://github.com/example/repo/pull/7",
        branch="task/42",
        head_sha=pr_head,
        base_sha=pr_base,
        number=7,
        body=pr_body,
    )
    if evidence_head is not None:
        if evidence_patch_id is not None:
            gate_client._pr_comments[7] = [
                f"<!-- kc:validation-evidence version=2 head={evidence_head} "
                f"base={evidence_base or 'b' * 40} patch={evidence_patch_id} "
                "branch=iar-evidence/issue-42 count=2 -->"
            ]
        else:
            gate_client._pr_comments[7] = [
                f"<!-- kc:validation-evidence version=1 head={evidence_head} "
                "branch=iar-evidence/issue-42 count=2 -->"
            ]
    return gate_client, review_issue


def _checklist_pr_body(*, ticked: bool) -> str:
    block = build_validation_checklist_block(["- [ ] item A", "- [ ] item B"])
    if ticked:
        block = block.replace("- [ ] item", "- [x] item")
    return f"Closes #42\n\n{block}\n"


def test_gate_keeps_pending_while_unchecked(tmp_path: Path) -> None:
    """Unchecked checklists converge labels to validation/pending."""
    gate_client, _review_issue = _gate_setup(pr_body=_checklist_pr_body(ticked=False))

    process_validation_gate(
        repo_path=tmp_path,
        config=AppConfig(),
        github_client=gate_client,
        process_runner=FakeProcessRunner(),
    )

    label_calls = [call for call in gate_client.calls if call["method"] == "edit_issue_labels"]
    assert label_calls == [
        {
            "method": "edit_issue_labels",
            "issue_number": 42,
            "add": ["validation/pending"],
            "remove": ["validation/passed"],
        }
    ]


def test_gate_blocks_when_sign_off_block_is_unreadable(tmp_path: Path) -> None:
    """旧前缀签收区块不能被当成"没有清单"放行：门禁收敛到 validation/pending 且不写通过审计。"""
    legacy_body = (
        "Closes #42\n\n"
        "<!-- iar:realistic-validation version=1 total=2 -->\n"
        "- [x] item A\n"
        "- [x] item B\n"
        "<!-- iar:realistic-validation-end -->\n"
    )
    gate_client, _review_issue = _gate_setup(
        pr_body=legacy_body,
        issue_labels=("agent/automated-review-passed", "validation/verifier-passed"),
    )

    process_validation_gate(
        repo_path=tmp_path,
        config=AppConfig(),
        github_client=gate_client,
        process_runner=FakeProcessRunner(),
    )

    label_calls = [call for call in gate_client.calls if call["method"] == "edit_issue_labels"]
    assert label_calls == [
        {
            "method": "edit_issue_labels",
            "issue_number": 42,
            "add": ["validation/pending"],
            "remove": ["validation/passed"],
        },
        {
            "method": "edit_issue_labels",
            "issue_number": 42,
            "add": [],
            "remove": ["validation/verifier-passed"],
        },
    ]
    assert [
        call
        for call in gate_client.calls
        if call["method"] == "comment_issue" and "validation_passed" in call["body"]
    ] == []


def test_gate_passes_and_audits_once(tmp_path: Path) -> None:
    """Fully ticked checklists earn validation/passed plus one audit comment."""
    gate_client, _review_issue = _gate_setup(pr_body=_checklist_pr_body(ticked=True))

    process_validation_gate(
        repo_path=tmp_path,
        config=AppConfig(),
        github_client=gate_client,
        process_runner=FakeProcessRunner(),
    )

    label_calls = [call for call in gate_client.calls if call["method"] == "edit_issue_labels"]
    assert label_calls[0]["add"] == ["validation/passed"]
    audit_comments = [
        call
        for call in gate_client.calls
        if call["method"] == "comment_issue" and "validation_passed" in call["body"]
    ]
    assert len(audit_comments) == 1

    # 第二轮：audit comment 已存在（含相同 head），不应重复发评
    process_validation_gate(
        repo_path=tmp_path,
        config=AppConfig(),
        github_client=gate_client,
        process_runner=FakeProcessRunner(),
    )
    audit_comments_after_second_pass = [
        call
        for call in gate_client.calls
        if call["method"] == "comment_issue" and "validation_passed" in call["body"]
    ]
    assert len(audit_comments_after_second_pass) == 1


def test_gate_resets_stale_sign_off(tmp_path: Path) -> None:
    """New commits after sign-off untick the checklist and notify."""
    gate_client, _review_issue = _gate_setup(
        pr_body=_checklist_pr_body(ticked=True),
        pr_head="def2222",
        evidence_head="abc1111",
    )

    process_validation_gate(
        repo_path=tmp_path,
        config=AppConfig(),
        github_client=gate_client,
        process_runner=FakeProcessRunner(),
    )

    body_updates = [
        call for call in gate_client.calls if call["method"] == "update_pull_request_body"
    ]
    assert len(body_updates) == 1
    reset_state = parse_validation_checklist_state(body_updates[0]["body"])
    assert reset_state is not None
    assert reset_state.unchecked_count == 2
    reset_comments = [
        call
        for call in gate_client.calls
        if call["method"] == "comment_pr" and "validation_reset" in call["body"]
    ]
    assert len(reset_comments) == 1
    label_calls = [call for call in gate_client.calls if call["method"] == "edit_issue_labels"]
    assert label_calls[0]["add"] == ["validation/pending"]


def _patch_identity_responses(
    *, base_sha: str, head_sha: str, merge_base_sha: str, patch_id: str
) -> dict[tuple[str, ...], CommandResult]:
    """Return Git responses for a v2 validation identity check."""
    diff_command = (
        "git",
        "diff",
        "--binary",
        "--no-ext-diff",
        "--no-color",
        merge_base_sha,
        head_sha,
        "--",
        ".",
        ":(exclude)tasks/evidence/**",
    )
    return {
        ("git", "cat-file", "-e", f"{base_sha}^{{commit}}"): CommandResult(
            ("git", "cat-file", "-e", f"{base_sha}^{{commit}}"), 0, "", ""
        ),
        ("git", "cat-file", "-e", f"{head_sha}^{{commit}}"): CommandResult(
            ("git", "cat-file", "-e", f"{head_sha}^{{commit}}"), 0, "", ""
        ),
        ("git", "merge-base", base_sha, head_sha): CommandResult(
            ("git", "merge-base", base_sha, head_sha), 0, f"{merge_base_sha}\n", ""
        ),
        diff_command: CommandResult(diff_command, 0, "diff --git a/app.py b/app.py\n", ""),
        ("git", "patch-id", "--stable"): CommandResult(
            ("git", "patch-id", "--stable"), 0, f"{patch_id} {head_sha}\n", ""
        ),
    }


def _patch_identity_runner(
    *, base_sha: str, head_sha: str, merge_base_sha: str, patch_id: str
) -> FakeProcessRunner:
    """Return a process runner with v2 validation identity responses."""
    return FakeProcessRunner(
        responses=_patch_identity_responses(
            base_sha=base_sha,
            head_sha=head_sha,
            merge_base_sha=merge_base_sha,
            patch_id=patch_id,
        )
    )


def test_gate_keeps_sign_off_when_pr_change_survives_main_rebase(tmp_path: Path) -> None:
    """A changed base/head pair does not invalidate an unchanged PR patch."""
    base_sha = "a" * 40
    head_sha = "c" * 40
    merge_base_sha = "b" * 40
    patch_id = "d" * 40
    gate_client, _review_issue = _gate_setup(
        pr_body=_checklist_pr_body(ticked=True),
        pr_head=head_sha,
        pr_base=base_sha,
        evidence_head="e" * 40,
        evidence_base="f" * 40,
        evidence_patch_id=patch_id,
    )

    process_validation_gate(
        repo_path=tmp_path,
        config=AppConfig(),
        github_client=gate_client,
        process_runner=_patch_identity_runner(
            base_sha=base_sha,
            head_sha=head_sha,
            merge_base_sha=merge_base_sha,
            patch_id=patch_id,
        ),
    )

    assert all(call["method"] != "update_pull_request_body" for call in gate_client.calls)
    assert all(call["method"] != "comment_pr" for call in gate_client.calls)
    label_calls = [call for call in gate_client.calls if call["method"] == "edit_issue_labels"]
    assert label_calls[0]["add"] == ["validation/passed"]


def test_gate_resets_sign_off_when_pr_contribution_changes(tmp_path: Path) -> None:
    """A v2 marker still resets the checklist when the PR patch actually changes."""
    base_sha = "a" * 40
    head_sha = "c" * 40
    merge_base_sha = "b" * 40
    evidence_patch_id = "d" * 40
    current_patch_id = "e" * 40
    gate_client, _review_issue = _gate_setup(
        pr_body=_checklist_pr_body(ticked=True),
        pr_head=head_sha,
        pr_base=base_sha,
        evidence_head="f" * 40,
        evidence_base="1" * 40,
        evidence_patch_id=evidence_patch_id,
    )

    process_validation_gate(
        repo_path=tmp_path,
        config=AppConfig(),
        github_client=gate_client,
        process_runner=_patch_identity_runner(
            base_sha=base_sha,
            head_sha=head_sha,
            merge_base_sha=merge_base_sha,
            patch_id=current_patch_id,
        ),
    )

    body_update = next(
        call for call in gate_client.calls if call["method"] == "update_pull_request_body"
    )
    reset_state = parse_validation_checklist_state(body_update["body"])
    assert reset_state is not None
    assert reset_state.unchecked_count == 2
    reset_comment = next(
        call["body"] for call in gate_client.calls if call["method"] == "comment_pr"
    )
    assert evidence_patch_id in reset_comment
    assert current_patch_id in reset_comment


def test_gate_keeps_validation_pending_when_patch_identity_is_unavailable(
    tmp_path: Path,
) -> None:
    """Unavailable Git objects block validation without falsely resetting evidence."""
    base_sha = "a" * 40
    head_sha = "c" * 40
    evidence_patch_id = "d" * 40
    config = AppConfig()
    unavailable_runner = FakeProcessRunner(
        responses={
            ("git", "cat-file", "-e", f"{base_sha}^{{commit}}"): CommandResult(
                ("git", "cat-file", "-e", f"{base_sha}^{{commit}}"), 1, "", "missing"
            ),
            (
                "git",
                "fetch",
                "--no-tags",
                config.git.remote,
                base_sha,
            ): CommandResult(
                ("git", "fetch", "--no-tags", config.git.remote, base_sha),
                1,
                "",
                "not fetchable",
            ),
        }
    )
    gate_client, _review_issue = _gate_setup(
        pr_body=_checklist_pr_body(ticked=True),
        pr_head=head_sha,
        pr_base=base_sha,
        evidence_head="e" * 40,
        evidence_patch_id=evidence_patch_id,
        issue_labels=("agent/automated-review-passed", "validation/verifier-passed"),
    )

    process_validation_gate(
        repo_path=tmp_path,
        config=config,
        github_client=gate_client,
        process_runner=unavailable_runner,
    )

    assert all(call["method"] != "update_pull_request_body" for call in gate_client.calls)
    label_changes = [call for call in gate_client.calls if call["method"] == "edit_issue_labels"]
    assert label_changes[0]["add"] == ["validation/pending"]
    assert label_changes[0]["remove"] == ["validation/passed"]
    assert label_changes[1]["remove"] == ["validation/verifier-passed"]


def test_gate_resets_verifier_passed_label_on_head_drift(tmp_path: Path) -> None:
    """Head drift clears `validation/verifier-passed` (stale verdict guard, FR-5/6)."""
    gate_client, _review_issue = _gate_setup(
        pr_body=_checklist_pr_body(ticked=True),
        pr_head="def2222",  # PR head moved on
        evidence_head="abc1111",  # evidence was captured at old SHA
        issue_labels=("agent/automated-review-passed", "validation/verifier-passed"),
    )

    process_validation_gate(
        repo_path=tmp_path,
        config=AppConfig(),
        github_client=gate_client,
        process_runner=FakeProcessRunner(),
    )

    remove_calls = [
        call
        for call in gate_client.calls
        if call["method"] == "edit_issue_labels" and call.get("remove")
    ]
    removed_labels = {label for call in remove_calls for label in call["remove"]}
    assert "validation/verifier-passed" in removed_labels


def test_gate_skips_issue_without_checklist_block(tmp_path: Path) -> None:
    """PRs without the marker block are left untouched."""
    gate_client, _review_issue = _gate_setup(pr_body="Closes #42\n")

    process_validation_gate(
        repo_path=tmp_path,
        config=AppConfig(),
        github_client=gate_client,
        process_runner=FakeProcessRunner(),
    )

    assert all(call["method"] != "edit_issue_labels" for call in gate_client.calls)


def test_cleanup_deletes_branches_for_closed_issues(tmp_path: Path) -> None:
    """Evidence branches of closed issues are deleted remotely."""
    config = AppConfig()
    fake_client = FakeGitHubClient()
    fake_client._issue_states[41] = "CLOSED"
    fake_client._issue_states[42] = "OPEN"
    ls_remote_command = (
        "git",
        "ls-remote",
        "--heads",
        config.git.remote,
        "refs/heads/kc-evidence/*",
    )
    fake_runner = FakeProcessRunner(
        responses={
            ls_remote_command: CommandResult(
                ls_remote_command,
                0,
                "sha1\trefs/heads/kc-evidence/issue-41\nsha2\trefs/heads/kc-evidence/issue-42\n",
                "",
            )
        }
    )

    cleanup_closed_issue_evidence_branches(
        repo_path=tmp_path,
        config=config,
        github_client=fake_client,
        process_runner=fake_runner,
    )

    assert [
        "git",
        "push",
        "--force-with-lease=refs/heads/kc-evidence/issue-41:sha1",
        config.git.remote,
        ":refs/heads/kc-evidence/issue-41",
    ] in fake_runner.calls
    assert [
        "git",
        "push",
        "--force-with-lease=refs/heads/kc-evidence/issue-42:sha2",
        config.git.remote,
        ":refs/heads/kc-evidence/issue-42",
    ] not in fake_runner.calls


def test_evidence_branch_name_uses_prefix() -> None:
    """Branch names follow <prefix>issue-<N>."""
    config = AppConfig(validation=ValidationConfig(branch_prefix="proof/"))
    assert evidence_branch_name(7, config) == "proof/issue-7"


# ---------------------------------------------------------------------------
# commit 循环证据门禁
# ---------------------------------------------------------------------------


def test_run_commit_workflow_fails_without_evidence(tmp_path: Path) -> None:
    """Missing evidence exhausts recovery and surfaces the gate failure."""
    from backend.core.shared.models.agent_runner import RunnerConfig
    from backend.core.use_cases.run_agent_execution_loop import (
        AgentExecutionRequest,
        run_commit_with_diagnosis,
    )
    from backend.core.use_cases.run_agent_once import MaxRetriesExceededError

    config = AppConfig(
        runner=RunnerConfig(
            max_recovery_attempts=1,
            recovery_retry_delay_seconds=0,
            verification_commands=(),
        )
    )
    fake_runner = FakeProcessRunner()

    with pytest.raises(MaxRetriesExceededError) as exc_info:
        run_commit_with_diagnosis(
            AgentExecutionRequest(
                selected_agent="claude",
                issue=_issue(),
                worktree_path=tmp_path,
                config=config,
                process_runner=fake_runner,
                before_sha="abc1111",
                expected_branch="task/42",
                github_client=FakeGitHubClient(),
            )
        )

    assert any(
        "Realistic Validation evidence" in attempt.detail
        for attempt in exc_info.value.attempt_results
    )


# ---------------------------------------------------------------------------
# iar issue create 物化
# ---------------------------------------------------------------------------


def test_create_issue_materializes_validation_checklist(tmp_path: Path) -> None:
    """PRDs with a validation section produce issue bodies with the checklist."""
    prd_path = tmp_path / "tasks" / "pending" / "20260101-000000-prd-demo.md"
    prd_path.parent.mkdir(parents=True)
    prd_path.write_text(_PRD_WITH_VALIDATION, encoding="utf-8")
    fake_client = FakeGitHubClient()

    create_issue_from_prd(
        request=IssueFromPrdRequest(
            repo_path=tmp_path,
            prd_path=prd_path,
            issue_type="feature",
        ),
        github_client=fake_client,
    )

    create_call = next(call for call in fake_client.calls if call["method"] == "create_issue")
    assert "## Realistic Validation" in create_call["body"]
    assert "The executing agent MUST run each item" in create_call["body"]
    assert create_call["body"].count("- [ ] **行为") >= 2
    assert "kc:validation-waived" not in create_call["body"]


def test_create_issue_materializes_waiver_marker(tmp_path: Path) -> None:
    """PRDs with an explicit waiver produce the hidden marker, no checklist."""
    prd_path = tmp_path / "tasks" / "pending" / "20260101-000000-prd-docs.md"
    prd_path.parent.mkdir(parents=True)
    prd_path.write_text(_PRD_WITH_WAIVER, encoding="utf-8")
    fake_client = FakeGitHubClient()

    create_issue_from_prd(
        request=IssueFromPrdRequest(
            repo_path=tmp_path,
            prd_path=prd_path,
            issue_type="docs",
        ),
        github_client=fake_client,
    )

    create_call = next(call for call in fake_client.calls if call["method"] == "create_issue")
    assert "kc:validation-waived" in create_call["body"]
    assert "## Realistic Validation" in create_call["body"]
    body_validation_state = parse_validation_checklist_state(create_call["body"])
    assert body_validation_state is None


# ---------------------------------------------------------------------------
# Structured evidence manifest
# ---------------------------------------------------------------------------


_STRUCTURED_ISSUE_BODY = """## Summary

Tracked task.

<!-- kc:structured-evidence version=1 language="zh-CN" -->

## Realistic Validation

The executing agent MUST run each item.

- [ ] **行为 A 真实验证**：通过 `demo run` 验证输出。
- [ ] **行为 B 真实验证**：通过 `demo serve` 验证页面。
"""


def _structured_issue(number: int = 42) -> IssueSummary:
    return IssueSummary(
        number=number,
        title="Demo",
        url=f"https://github.com/example/repo/issues/{number}",
        body=_STRUCTURED_ISSUE_BODY,
        labels=("agent/automated-review-passed",),
    )


def _write_manifest(evidence_dir: Path, **overrides: object) -> None:
    manifest = {
        "version": 1,
        "language": "zh-CN",
        "items": [
            {
                "item_number": 1,
                "item_name": "行为 A 真实验证",
                "command": "demo run",
                "evidence_files": ["rv-1-run.txt"],
                "output_summary": "demo run 输出匹配预期。",
                "explanation": "真实运行了 demo run 命令。",
                "risks": "无",
                "negative_control": "改坏 demo run 后重跑",
                "expected_fail": "demo run 非零退出",
            },
            {
                "item_number": 2,
                "item_name": "行为 B 真实验证",
                "command": "demo serve",
                "evidence_files": ["rv-2-serve.txt"],
                "output_summary": "demo serve 启动成功。",
                "explanation": "真实启动了 demo serve。",
                "risks": "仅本地验证",
                "negative_control": "停掉 demo serve 后访问",
                "expected_fail": "连接被拒绝",
            },
        ],
    }
    manifest.update(overrides)
    evidence_dir.mkdir(parents=True, exist_ok=True)
    import json

    (evidence_dir / "evidence.json").write_text(
        json.dumps(manifest, ensure_ascii=False), encoding="utf-8"
    )


def test_parse_structured_evidence_marker() -> None:
    """The structured evidence marker is parsed from an Issue body."""
    marker = parse_structured_evidence_marker(_STRUCTURED_ISSUE_BODY)
    assert marker is not None
    assert marker.version == 1
    assert marker.language == "zh-CN"


def test_format_structured_evidence_marker() -> None:
    """The marker formatter uses the configured language."""
    assert (
        format_structured_evidence_marker("en-US")
        == '<!-- kc:structured-evidence version=1 language="en-US" -->'
    )


def test_build_issue_validation_section_adds_structured_marker() -> None:
    """When structured evidence is enabled, the validation section carries the marker."""
    section = build_issue_validation_section(
        checklist_items=["- [ ] item A"],
        waiver_reason=None,
        language="zh-CN",
        structured_evidence=True,
    )
    assert 'kc:structured-evidence version=1 language="zh-CN"' in section


def test_build_issue_validation_section_skips_marker_when_disabled() -> None:
    """Legacy mode omits the structured evidence marker."""
    section = build_issue_validation_section(
        checklist_items=["- [ ] item A"],
        waiver_reason=None,
        language="zh-CN",
        structured_evidence=False,
    )
    assert "kc:structured-evidence" not in section


def test_ensure_validation_evidence_ready_passes_with_complete_manifest(
    tmp_path: Path,
) -> None:
    """A complete manifest and matching evidence files satisfy the gate."""
    evidence_dir = tmp_path / ".iar" / "evidence"
    _write_manifest(evidence_dir)
    (evidence_dir / "rv-1-run.txt").write_text("run output", encoding="utf-8")
    (evidence_dir / "rv-2-serve.txt").write_text("serve output", encoding="utf-8")

    ensure_validation_evidence_ready(_structured_issue(), tmp_path, _legacy_config())


def test_ensure_validation_evidence_ready_rejects_missing_manifest(
    tmp_path: Path,
) -> None:
    """A structured Issue without evidence.json fails the gate."""
    evidence_dir = tmp_path / ".iar" / "evidence"
    evidence_dir.mkdir(parents=True)
    (evidence_dir / "rv-1-run.txt").write_text("run output", encoding="utf-8")

    with pytest.raises(ValidationEvidenceError) as exc_info:
        ensure_validation_evidence_ready(_structured_issue(), tmp_path, _legacy_config())
    assert "evidence.json" in str(exc_info.value)


def test_ensure_validation_evidence_ready_rejects_missing_required_field(
    tmp_path: Path,
) -> None:
    """A manifest with an empty required field identifies the item."""
    evidence_dir = tmp_path / ".iar" / "evidence"
    _write_manifest(
        evidence_dir,
        items=[
            {
                "item_number": 1,
                "item_name": "行为 A 真实验证",
                "command": "demo run",
                "evidence_files": ["rv-1-run.txt"],
                "output_summary": "demo run 输出匹配预期。",
                "explanation": "",
                "risks": "无",
            }
        ],
    )
    (evidence_dir / "rv-1-run.txt").write_text("run output", encoding="utf-8")

    with pytest.raises(ValidationEvidenceError) as exc_info:
        ensure_validation_evidence_ready(
            IssueSummary(
                number=42,
                title="Demo",
                url="https://github.com/example/repo/issues/42",
                body=_STRUCTURED_ISSUE_BODY.replace(
                    "- [ ] **行为 B 真实验证**：通过 `demo serve` 验证页面。",
                    "",
                ),
                labels=("agent/automated-review-passed",),
            ),
            tmp_path,
            _legacy_config(),
        )
    assert "Item 1" in str(exc_info.value)
    assert "explanation" in str(exc_info.value)


def test_ensure_validation_evidence_ready_rejects_mismatched_file_number(
    tmp_path: Path,
) -> None:
    """Evidence files must match the item number they are listed under."""
    evidence_dir = tmp_path / ".iar" / "evidence"
    _write_manifest(
        evidence_dir,
        items=[
            {
                "item_number": 1,
                "item_name": "行为 A 真实验证",
                "command": "demo run",
                "evidence_files": ["rv-2-run.txt"],
                "output_summary": "demo run 输出匹配预期。",
                "explanation": "真实运行了 demo run 命令。",
                "risks": "无",
            }
        ],
    )
    (evidence_dir / "rv-2-run.txt").write_text("run output", encoding="utf-8")

    with pytest.raises(ValidationEvidenceError) as exc_info:
        ensure_validation_evidence_ready(
            IssueSummary(
                number=42,
                title="Demo",
                url="https://github.com/example/repo/issues/42",
                body=_STRUCTURED_ISSUE_BODY.replace(
                    "- [ ] **行为 B 真实验证**：通过 `demo serve` 验证页面。",
                    "",
                ),
                labels=("agent/automated-review-passed",),
            ),
            tmp_path,
            _legacy_config(),
        )
    assert "rv-2-run.txt" in str(exc_info.value)
    assert "item 1" in str(exc_info.value).lower()


def test_validate_evidence_manifest_computes_sha256(
    tmp_path: Path,
) -> None:
    """The runner computes SHA-256 hashes for each evidence file."""
    evidence_dir = tmp_path / ".iar" / "evidence"
    _write_manifest(evidence_dir)
    (evidence_dir / "rv-1-run.txt").write_text("run output", encoding="utf-8")
    (evidence_dir / "rv-2-serve.txt").write_text("serve output", encoding="utf-8")

    report = validate_evidence_manifest(
        issue_body=_STRUCTURED_ISSUE_BODY,
        checklist_items=extract_realistic_validation_items(_STRUCTURED_ISSUE_BODY),
        worktree_path=tmp_path,
        config=_legacy_config(),
    )
    assert len(report.items) == 2
    assert all(len(item.files) == 1 for item in report.items)
    assert all(len(file_info.sha256) == 64 for item in report.items for file_info in item.files)


def test_validate_evidence_manifest_rejects_missing_negative_control(
    tmp_path: Path,
) -> None:
    """With require_negative_control on (default), items lacking it are rejected."""
    evidence_dir = tmp_path / ".iar" / "evidence"
    _write_manifest(
        evidence_dir,
        items=[
            {
                "item_number": 1,
                "item_name": "行为 A 真实验证",
                "command": "demo run",
                "evidence_files": ["rv-1-run.txt"],
                "output_summary": "输出匹配。",
                "explanation": "真实运行。",
                "risks": "无",
            }
        ],
    )
    (evidence_dir / "rv-1-run.txt").write_text("run output", encoding="utf-8")
    issue_body = _STRUCTURED_ISSUE_BODY.replace(
        "- [ ] **行为 B 真实验证**：通过 `demo serve` 验证页面。", ""
    )
    with pytest.raises(ValidationEvidenceError) as exc_info:
        validate_evidence_manifest(
            issue_body=issue_body,
            checklist_items=["- [ ] **行为 A 真实验证**：通过 `demo run` 验证输出。"],
            worktree_path=tmp_path,
            config=_legacy_config(),
        )
    assert "negative_control" in str(exc_info.value)


def test_validate_evidence_manifest_allows_missing_control_when_opted_out(
    tmp_path: Path,
) -> None:
    """``require_negative_control=False`` restores the legacy control-free gate."""
    evidence_dir = tmp_path / ".iar" / "evidence"
    _write_manifest(
        evidence_dir,
        items=[
            {
                "item_number": 1,
                "item_name": "行为 A 真实验证",
                "command": "demo run",
                "evidence_files": ["rv-1-run.txt"],
                "output_summary": "输出匹配。",
                "explanation": "真实运行。",
                "risks": "无",
            }
        ],
    )
    (evidence_dir / "rv-1-run.txt").write_text("run output", encoding="utf-8")
    issue_body = _STRUCTURED_ISSUE_BODY.replace(
        "- [ ] **行为 B 真实验证**：通过 `demo serve` 验证页面。", ""
    )
    report = validate_evidence_manifest(
        issue_body=issue_body,
        checklist_items=["- [ ] **行为 A 真实验证**：通过 `demo run` 验证输出。"],
        worktree_path=tmp_path,
        config=_legacy_config(require_negative_control=False),
    )
    assert len(report.items) == 1


def test_ensure_validation_commands_pass_rejects_failing_command(
    tmp_path: Path,
) -> None:
    """keda re-runs each RV command; a non-zero exit is rejected (seeded-bug oracle)."""
    evidence_dir = tmp_path / ".iar" / "evidence"
    _write_manifest(evidence_dir)
    failing_responses = {
        ("bash", "-lc", "demo run"): CommandResult(
            command=("bash", "-lc", "demo run"),
            return_code=1,
            stdout="",
            stderr="boom\n" + "x" * 13000 + "\nassert middle_rv_marker\n" + "y" * 13000,
        )
    }
    runner = FakeProcessRunner(responses=failing_responses)
    with pytest.raises(ValidationEvidenceError) as exc_info:
        ensure_validation_commands_pass(
            _issue(body=_STRUCTURED_ISSUE_BODY),
            tmp_path,
            _legacy_config(),
            runner,
        )
    from backend.core.use_cases.agent_runner_validation import ValidationCommandFailure

    assert isinstance(exc_info.value, ValidationCommandFailure)
    assert "middle_rv_marker" in exc_info.value.prompt_detail
    assert "middle_rv_marker" not in str(exc_info.value)
    assert "re-ran" in str(exc_info.value)
    assert "demo run" in str(exc_info.value)


def test_rv_failure_points_to_redirected_output(tmp_path: Path) -> None:
    """真实命令重定向输出时，反馈仍指出本轮更新的本地证据。"""
    from backend.infrastructure.process_runner import SubprocessRunner

    evidence_dir = tmp_path / ".iar" / "evidence"
    _write_manifest(
        evidence_dir,
        items=[
            {
                "item_number": 1,
                "item_name": "redirected failure",
                "command": "printf 'prepare timed out' > .iar/evidence/rv-1-run.txt; exit 1",
                "evidence_files": ["rv-1-run.txt", "rv-1-old.txt"],
                "output_summary": "验证输出",
                "explanation": "验证命令",
                "risks": "无",
                "negative_control": "退出 1",
                "expected_fail": "非零退出",
            },
        ],
    )
    (evidence_dir / "rv-1-old.txt").write_text("old", encoding="utf-8")

    with pytest.raises(ValidationEvidenceError) as exc_info:
        ensure_validation_commands_pass(
            _issue(body=_STRUCTURED_ISSUE_BODY),
            tmp_path,
            _legacy_config(reexecute_cache_enabled=False),
            SubprocessRunner(),
        )

    feedback = str(exc_info.value)
    assert "`.iar/evidence/rv-1-run.txt` (written by this check)" in feedback
    assert "`.iar/evidence/rv-1-old.txt` (unchanged)" in feedback
    assert (evidence_dir / "rv-1-run.txt").read_text(encoding="utf-8") == "prepare timed out"


def test_ensure_validation_commands_pass_accepts_passing_commands(
    tmp_path: Path,
) -> None:
    """All commands exit 0 → gate passes, and keda actually re-ran each one."""
    evidence_dir = tmp_path / ".iar" / "evidence"
    _write_manifest(evidence_dir)
    runner = FakeProcessRunner()
    ensure_validation_commands_pass(
        _issue(body=_STRUCTURED_ISSUE_BODY), tmp_path, _legacy_config(), runner
    )
    assert ["bash", "-lc", "demo run"] in runner.raw_calls
    assert ["bash", "-lc", "demo serve"] in runner.raw_calls


def test_ensure_validation_commands_pass_skips_when_opted_out(
    tmp_path: Path,
) -> None:
    """``reexecute_commands=False`` restores the no-re-execution behavior."""
    evidence_dir = tmp_path / ".iar" / "evidence"
    _write_manifest(evidence_dir)
    failing_responses = {
        ("bash", "-lc", "demo run"): CommandResult(
            command=("bash", "-lc", "demo run"),
            return_code=1,
            stdout="",
            stderr="boom",
        )
    }
    runner = FakeProcessRunner(responses=failing_responses)
    ensure_validation_commands_pass(
        _issue(body=_STRUCTURED_ISSUE_BODY),
        tmp_path,
        AppConfig(validation=ValidationConfig(reexecute_commands=False)),
        runner,
    )
    assert runner.calls == []


def _clean_tree_git_responses(tree_sha: str) -> dict:
    """FakeProcessRunner responses for a clean worktree at ``tree_sha``."""
    return {
        ("git", "status", "--porcelain"): CommandResult(
            command=("git", "status", "--porcelain"),
            return_code=0,
            stdout="",
            stderr="",
        ),
        ("git", "rev-parse", "HEAD^{tree}"): CommandResult(
            command=("git", "rev-parse", "HEAD^{tree}"),
            return_code=0,
            stdout=f"{tree_sha}\n",
            stderr="",
        ),
    }


def test_ensure_validation_commands_pass_caches_pass_on_clean_tree(
    tmp_path: Path,
) -> None:
    """A clean-tree pass is cached so the next run skips re-execution."""
    _write_manifest(tmp_path / ".iar" / "evidence")
    for name in ("rv-1-run.txt", "rv-2-serve.txt"):
        (tmp_path / ".iar" / "evidence" / name).write_text("actual result", encoding="utf-8")
    responses = _clean_tree_git_responses("tree-aaa")

    first = FakeProcessRunner(responses=responses)
    ensure_validation_commands_pass(
        _issue(body=_STRUCTURED_ISSUE_BODY), tmp_path, _legacy_config(), first
    )
    assert ["bash", "-lc", "demo run"] in first.raw_calls
    assert (tmp_path / ".iar" / "rv_reexec_cache.json").exists()

    second = FakeProcessRunner(responses=responses)
    ensure_validation_commands_pass(
        _issue(body=_STRUCTURED_ISSUE_BODY), tmp_path, _legacy_config(), second
    )
    assert ["bash", "-lc", "demo run"] not in second.raw_calls
    assert ["bash", "-lc", "demo serve"] not in second.raw_calls

    (tmp_path / ".iar/evidence/rv-1-run.txt").write_text("replaced", encoding="utf-8")
    changed = FakeProcessRunner(responses=responses)
    ensure_validation_commands_pass(
        _issue(body=_STRUCTURED_ISSUE_BODY), tmp_path, _legacy_config(), changed
    )
    assert ["bash", "-lc", "demo run"] in changed.raw_calls
    assert ["bash", "-lc", "demo serve"] not in changed.raw_calls
    (tmp_path / "dist").mkdir()
    for content in (b"first", b"second"):
        (tmp_path / "dist/demo-1.whl").write_bytes(content)
        replaced = FakeProcessRunner(responses=responses)
        ensure_validation_commands_pass(
            _issue(body=_STRUCTURED_ISSUE_BODY), tmp_path, _legacy_config(), replaced
        )
        assert ["bash", "-lc", "demo run"] in replaced.raw_calls
        assert ["bash", "-lc", "demo serve"] in replaced.raw_calls


def test_ensure_validation_commands_pass_reruns_when_tree_changes(
    tmp_path: Path,
) -> None:
    """A different HEAD tree fingerprint misses the cache and re-runs."""
    _write_manifest(tmp_path / ".iar" / "evidence")
    first = FakeProcessRunner(responses=_clean_tree_git_responses("tree-aaa"))
    ensure_validation_commands_pass(
        _issue(body=_STRUCTURED_ISSUE_BODY), tmp_path, _legacy_config(), first
    )

    second = FakeProcessRunner(responses=_clean_tree_git_responses("tree-bbb"))
    ensure_validation_commands_pass(
        _issue(body=_STRUCTURED_ISSUE_BODY), tmp_path, _legacy_config(), second
    )
    assert ["bash", "-lc", "demo run"] in second.raw_calls


def test_ensure_validation_commands_pass_does_not_cache_dirty_tree(
    tmp_path: Path,
) -> None:
    """A dirty worktree is never cached; commands always re-run."""
    _write_manifest(tmp_path / ".iar" / "evidence")
    dirty_responses = {
        ("git", "status", "--porcelain"): CommandResult(
            command=("git", "status", "--porcelain"),
            return_code=0,
            stdout=" M src/app.py\n",
            stderr="",
        ),
    }
    runner = FakeProcessRunner(responses=dirty_responses)
    ensure_validation_commands_pass(
        _issue(body=_STRUCTURED_ISSUE_BODY), tmp_path, _legacy_config(), runner
    )
    assert ["bash", "-lc", "demo run"] in runner.raw_calls
    assert not (tmp_path / ".kedacode" / "rv_reexec_cache.json").exists()


def test_ensure_validation_commands_pass_cache_disabled_always_reruns(
    tmp_path: Path,
) -> None:
    """``reexecute_cache_enabled=False`` keeps re-running and writes no cache."""
    _write_manifest(tmp_path / ".iar" / "evidence")
    config = _legacy_config(reexecute_cache_enabled=False)
    responses = _clean_tree_git_responses("tree-aaa")

    first = FakeProcessRunner(responses=responses)
    ensure_validation_commands_pass(_issue(body=_STRUCTURED_ISSUE_BODY), tmp_path, config, first)
    assert ["bash", "-lc", "demo run"] in first.raw_calls
    assert not (tmp_path / ".kedacode" / "rv_reexec_cache.json").exists()

    second = FakeProcessRunner(responses=responses)
    ensure_validation_commands_pass(_issue(body=_STRUCTURED_ISSUE_BODY), tmp_path, config, second)
    assert ["bash", "-lc", "demo run"] in second.raw_calls


def test_render_structured_evidence_comment_groups_by_item(
    tmp_path: Path,
) -> None:
    """The PR comment groups evidence by checklist item and includes hashes."""
    evidence_dir = tmp_path / ".iar" / "evidence"
    _write_manifest(
        evidence_dir,
        items=[
            {
                "item_number": 1,
                "item_name": "行为 A 真实验证",
                "command": "demo run",
                "evidence_files": ["rv-1-run.txt"],
                "output_summary": "输出匹配。",
                "explanation": "真实运行。",
                "risks": "无",
                "negative_control": "改坏 demo run 后重跑",
                "expected_fail": "非零退出",
            }
        ],
    )
    (evidence_dir / "rv-1-run.txt").write_text("run output", encoding="utf-8")
    report = validate_evidence_manifest(
        issue_body=_STRUCTURED_ISSUE_BODY.replace(
            "- [ ] **行为 B 真实验证**：通过 `demo serve` 验证页面。",
            "",
        ),
        checklist_items=["- [ ] **行为 A 真实验证**：通过 `demo run` 验证输出。"],
        worktree_path=tmp_path,
        config=_legacy_config(),
    )

    comment = render_structured_evidence_comment(
        report=report,
        upload=EvidenceUpload(
            branch="iar-evidence/issue-42",
            commit_sha="commit1",
            file_names=("rv-1-run.txt",),
        ),
        worktree_path=tmp_path,
        config=_legacy_config(),
        pr_url="https://github.com/example/repo/pull/7",
        head_sha="abc1234",
    )

    assert "### RV-1 行为 A 真实验证" in comment
    assert "可复现命令" in comment
    assert "demo run" in comment
    assert "证据文件" in comment
    assert "rv-1-run.txt" in comment
    assert "SHA-256" in comment
    assert "为什么能证明该检查点成立" in comment
    assert "真实运行" in comment
    assert "潜在风险" in comment
    assert "语言" in comment
    assert "`zh-CN`" in comment


@pytest.mark.parametrize("repair_only", [False, True])
def test_build_evidence_comment_uses_structured_rendering(
    tmp_path: Path,
    repair_only: bool,
) -> None:
    """build_evidence_comment delegates to the structured renderer for marked Issues."""
    evidence_dir = tmp_path / ".iar" / "evidence"
    _write_manifest(evidence_dir)
    (evidence_dir / "rv-1-run.txt").write_text("run output", encoding="utf-8")
    (evidence_dir / "rv-2-serve.txt").write_text("serve output", encoding="utf-8")

    comment = build_evidence_comment(
        upload=EvidenceUpload(
            branch="iar-evidence/issue-42",
            commit_sha="commit1",
            file_names=("rv-1-run.txt", "rv-2-serve.txt"),
        ),
        worktree_path=tmp_path,
        config=_legacy_config(),
        pr_url="https://github.com/example/repo/pull/7",
        head_sha="abc1234",
        issue_body=_STRUCTURED_ISSUE_BODY,
        base_sha="b" * 40,
        patch_id="c" * 40,
        repair_files=frozenset({"rv-1-run.txt"}) if repair_only else None,
    )

    assert "### RV-1" in comment
    assert ("### RV-2" in comment) is not repair_only
    assert ("rv-2-serve.txt" in comment) is not repair_only
    assert ("count=1" if repair_only else "count=2") in comment
    assert "语言" in comment
    assert "version=2" in comment
    assert "PR 改动指纹（patch-id）" in comment


def test_build_evidence_comment_uses_legacy_rendering_without_marker(
    tmp_path: Path,
) -> None:
    """Issues without the structured marker still use the legacy flat file list."""
    worktree_path, evidence_dir = _evidence_worktree(tmp_path)
    comment = build_evidence_comment(
        upload=EvidenceUpload(
            branch="iar-evidence/issue-42",
            commit_sha="commit1",
            file_names=("rv-1-shot.png", "rv-2-cli.txt"),
        ),
        worktree_path=worktree_path,
        config=_legacy_config(),
        pr_url="https://github.com/example/repo/pull/7",
        head_sha="abc1234",
    )

    assert "### rv-1-shot.png" in comment
    assert "### rv-2-cli.txt" in comment
    assert "RV-1" not in comment


def test_build_validation_prompt_line_includes_structured_suffix(
    tmp_path: Path,
) -> None:
    """The execution prompt asks for a structured manifest when the marker is present."""
    prompt_line = build_validation_prompt_line(_structured_issue(), AppConfig())
    assert "evidence.json" in prompt_line
    assert "item_number" in prompt_line
    assert "explanation" in prompt_line


def test_create_issue_materializes_structured_evidence_marker(
    tmp_path: Path,
) -> None:
    """`iar issue create` injects the structured evidence marker when enabled."""
    prd_path = tmp_path / "tasks" / "pending" / "20260101-000000-prd-demo.md"
    prd_path.parent.mkdir(parents=True)
    prd_path.write_text(_PRD_WITH_VALIDATION, encoding="utf-8")
    fake_client = FakeGitHubClient()

    create_issue_from_prd(
        request=IssueFromPrdRequest(
            repo_path=tmp_path,
            prd_path=prd_path,
            issue_type="feature",
            validation_language="zh-CN",
            structured_evidence=True,
        ),
        github_client=fake_client,
    )

    create_call = next(call for call in fake_client.calls if call["method"] == "create_issue")
    assert 'kc:structured-evidence version=1 language="zh-CN"' in create_call["body"]


def test_create_issue_omits_structured_marker_when_disabled(
    tmp_path: Path,
) -> None:
    """`iar issue create` can disable the structured evidence marker."""
    prd_path = tmp_path / "tasks" / "pending" / "20260101-000000-prd-demo.md"
    prd_path.parent.mkdir(parents=True)
    prd_path.write_text(_PRD_WITH_VALIDATION, encoding="utf-8")
    fake_client = FakeGitHubClient()

    create_issue_from_prd(
        request=IssueFromPrdRequest(
            repo_path=tmp_path,
            prd_path=prd_path,
            issue_type="feature",
            structured_evidence=False,
        ),
        github_client=fake_client,
    )

    create_call = next(call for call in fake_client.calls if call["method"] == "create_issue")
    assert "kc:structured-evidence" not in create_call["body"]


# ---------------------------------------------------------------------------
# 前端改动强制视觉证据门禁（fail-closed）
# ---------------------------------------------------------------------------


def _init_git_worktree_with_change(worktree: Path, changed_rel_path: str) -> Path:
    """在 worktree 建真实 git 仓并制造一个未提交的 <changed_rel_path> 改动。"""
    import subprocess

    subprocess.run(["git", "init", "-q"], cwd=worktree, check=True, capture_output=True)
    changed_file = worktree / changed_rel_path
    changed_file.parent.mkdir(parents=True, exist_ok=True)
    changed_file.write_text("export const x = 1\n", encoding="utf-8")
    return worktree


def _write_evidence_file(worktree: Path, filename: str, data: bytes = b"x") -> None:
    """在 .iar/evidence 写入一个证据文件。"""
    evidence_dir = worktree / ".iar" / "evidence"
    evidence_dir.mkdir(parents=True, exist_ok=True)
    (evidence_dir / filename).write_bytes(data)


def test_frontend_visual_gate_raises_without_visual_evidence(tmp_path: Path) -> None:
    """前端改动 + 证据仅 .txt → fail-closed 抛错（复现 issue-49 逃逸场景）。"""
    from backend.infrastructure.process_runner import SubprocessRunner

    worktree = _init_git_worktree_with_change(tmp_path, "frontend-admin/src/x.tsx")
    _write_evidence_file(worktree, "rv-1-public-locale.txt", b"scraped source")
    with pytest.raises(ValidationEvidenceError, match="no visual evidence"):
        ensure_frontend_visual_evidence(_issue(), worktree, _legacy_config(), SubprocessRunner())


def test_frontend_visual_gate_passes_with_screenshot(tmp_path: Path) -> None:
    """前端改动 + 有 .png → 放行（上一条的红→绿负控对照）。"""
    from backend.infrastructure.process_runner import SubprocessRunner

    worktree = _init_git_worktree_with_change(tmp_path, "frontend-public/app/page.tsx")
    _write_evidence_file(worktree, "rv-1-home.png", b"\x89PNG\r\n")
    ensure_frontend_visual_evidence(_issue(), worktree, _legacy_config(), SubprocessRunner())


def test_frontend_visual_gate_ignores_non_frontend_change(tmp_path: Path) -> None:
    """改动不碰前端目录 → 门禁不介入，无视觉证据也放行。"""
    from backend.infrastructure.process_runner import SubprocessRunner

    worktree = _init_git_worktree_with_change(tmp_path, "src/backend/x.py")
    _write_evidence_file(worktree, "rv-1-cli.txt", b"log")
    ensure_frontend_visual_evidence(_issue(), worktree, _legacy_config(), SubprocessRunner())


def test_frontend_visual_gate_opt_out_by_config(tmp_path: Path) -> None:
    """frontend_visual_evidence_required=False → 跳过（opt-out 负控）。"""
    from backend.infrastructure.process_runner import SubprocessRunner

    worktree = _init_git_worktree_with_change(tmp_path, "frontend-admin/src/x.tsx")
    _write_evidence_file(worktree, "rv-1.txt", b"log")
    config = AppConfig(validation=ValidationConfig(frontend_visual_evidence_required=False))
    ensure_frontend_visual_evidence(_issue(), worktree, config, SubprocessRunner())


def test_frontend_visual_gate_skips_without_process_runner(tmp_path: Path) -> None:
    """process_runner 为 None（旧调用方未接线）→ 跳过，保持兼容。"""
    worktree = _init_git_worktree_with_change(tmp_path, "frontend-admin/src/x.tsx")
    _write_evidence_file(worktree, "rv-1.txt", b"log")
    ensure_frontend_visual_evidence(_issue(), worktree, _legacy_config(), None)


def test_frontend_visual_gate_defaults_on() -> None:
    """默认开：既有无此键的配置自动获得门禁，前缀默认两前端目录。"""
    assert AppConfig().validation.frontend_visual_evidence_required is True
    assert AppConfig().validation.frontend_paths == ("frontend-admin", "frontend-public")


# ---------------------------------------------------------------------------
# 门禁失败分类：收尾类 vs 真失败类
# ---------------------------------------------------------------------------


def test_frontend_visual_gate_marks_the_failure_as_closeout(tmp_path: Path) -> None:
    """前端缺视觉证据是"只差采集动作"，标为视觉证据收尾类。"""
    from backend.infrastructure.process_runner import SubprocessRunner

    worktree = _init_git_worktree_with_change(tmp_path, "frontend-admin/src/x.tsx")
    _write_evidence_file(worktree, "rv-1-log.txt", b"log")

    with pytest.raises(ValidationEvidenceError) as exc_info:
        ensure_frontend_visual_evidence(_issue(), worktree, _legacy_config(), SubprocessRunner())

    assert exc_info.value.kind is DeliveryGateFailureKind.FRONTEND_VISUAL_EVIDENCE_MISSING


def test_manifest_field_format_failures_are_closeout_class(tmp_path: Path) -> None:
    """清单的字段格式非法可以由收尾 pass 修，标为清单格式类。"""
    evidence_dir = tmp_path / ".iar" / "evidence"
    _write_manifest(evidence_dir, version=2)
    (evidence_dir / "rv-1-run.txt").write_text("run output", encoding="utf-8")
    (evidence_dir / "rv-2-serve.txt").write_text("serve output", encoding="utf-8")

    with pytest.raises(ValidationEvidenceError) as exc_info:
        ensure_validation_evidence_ready(_structured_issue(), tmp_path, _legacy_config())

    assert exc_info.value.kind is DeliveryGateFailureKind.EVIDENCE_MANIFEST_FORMAT


def test_empty_evidence_dir_stays_substantive(tmp_path: Path) -> None:
    """证据目录为空 = 验证没真跑过，必须保持真失败类。"""
    with pytest.raises(ValidationEvidenceError) as exc_info:
        ensure_validation_evidence_ready(_issue(), tmp_path, _legacy_config())

    assert exc_info.value.kind is DeliveryGateFailureKind.SUBSTANTIVE


def test_missing_manifest_stays_substantive(tmp_path: Path) -> None:
    """manifest 根本不存在 ≠ 字段格式错，保持真失败类。"""
    evidence_dir = tmp_path / ".iar" / "evidence"
    evidence_dir.mkdir(parents=True)
    (evidence_dir / "rv-1-run.txt").write_text("run output", encoding="utf-8")

    with pytest.raises(ValidationEvidenceError) as exc_info:
        ensure_validation_evidence_ready(_structured_issue(), tmp_path, _legacy_config())

    assert exc_info.value.kind is DeliveryGateFailureKind.SUBSTANTIVE


def test_evidence_coverage_mismatch_stays_substantive(tmp_path: Path) -> None:
    """证据与清单覆盖对不上 = 有条目没跑过，保持真失败类。"""
    evidence_dir = tmp_path / ".iar" / "evidence"
    evidence_dir.mkdir(parents=True)
    (evidence_dir / "rv-1-run.txt").write_text("run output", encoding="utf-8")

    with pytest.raises(ValidationEvidenceError) as exc_info:
        ensure_validation_evidence_ready(_issue(), tmp_path, _legacy_config())

    assert "does not match the checklist" in str(exc_info.value)
    assert exc_info.value.kind is DeliveryGateFailureKind.SUBSTANTIVE


def test_rv_command_reexecution_failure_stays_substantive(tmp_path: Path) -> None:
    """keda 复跑 RV 命令未通过 = 行为没做对，收尾层不得接手。"""
    evidence_dir = tmp_path / ".iar" / "evidence"
    _write_manifest(evidence_dir)
    (evidence_dir / "rv-1-run.txt").write_text("run output", encoding="utf-8")
    (evidence_dir / "rv-2-serve.txt").write_text("serve output", encoding="utf-8")

    class _FailingCommandRunner(FakeProcessRunner):
        def run(self, command, **kwargs):  # type: ignore[override]
            command_tuple = tuple(command)
            self.calls.append(list(command))
            if command_tuple[:2] == ("bash", "-lc"):
                return CommandResult(command_tuple, 1, "boom", "boom")
            return CommandResult(command_tuple, 0, "", "")

    with pytest.raises(ValidationEvidenceError) as exc_info:
        ensure_validation_commands_pass(
            _structured_issue(), tmp_path, _legacy_config(), _FailingCommandRunner()
        )

    assert "failed when keda" in str(exc_info.value)
    assert exc_info.value.kind is DeliveryGateFailureKind.SUBSTANTIVE


def test_misplaced_rv_helper_stays_substantive(tmp_path: Path) -> None:
    """RV 脚本错放 = 取证脚本已进代码 diff，保持真失败类。"""
    fake_runner = _status_runner("A  scripts/rv_capture.sh\0")

    with pytest.raises(ValidationEvidenceError) as exc_info:
        ensure_no_misplaced_evidence_helpers(tmp_path, AppConfig(), fake_runner)

    assert exc_info.value.kind is DeliveryGateFailureKind.SUBSTANTIVE


def _fake_green_command() -> str:
    """一条 exit 0 但什么都没验证的兜底命令（补丁 1 要抓的假绿灯）。"""
    return "[ -d /tmp/definitely-missing ] || true"


def _write_manifest_with_assertion(
    evidence_dir: Path, command: str, stdout_assertions: list[dict]
) -> None:
    import json

    manifest = {
        "version": 1,
        "language": "zh-CN",
        "items": [
            {
                "item_number": 1,
                "item_name": "假绿灯检查点",
                "command": command,
                "evidence_files": ["rv-1-fake.txt"],
                "output_summary": "命令 exit 0。",
                "explanation": "说明。",
                "risks": "无",
                "negative_control": "断言命中不存在的关键字",
                "expected_fail": "抛 ValidationEvidenceError",
                "stdout_assertions": stdout_assertions,
            }
        ],
    }
    evidence_dir.mkdir(parents=True, exist_ok=True)
    (evidence_dir / "rv-1-fake.txt").write_text("placeholder", encoding="utf-8")
    (evidence_dir / "evidence.json").write_text(
        json.dumps(manifest, ensure_ascii=False), encoding="utf-8"
    )


def test_ensure_validation_commands_pass_reports_every_failing_item(
    tmp_path: Path,
) -> None:
    """门禁聚合全部失败：两条不相干失败一次报出，而不是只报第一条（决策二）。"""
    _write_manifest(tmp_path / ".iar" / "evidence")
    failing_responses = {
        ("bash", "-lc", "demo run"): CommandResult(
            command=("bash", "-lc", "demo run"),
            return_code=1,
            stdout="",
            stderr="run boom",
        ),
        ("bash", "-lc", "demo serve"): CommandResult(
            command=("bash", "-lc", "demo serve"),
            return_code=2,
            stdout="",
            stderr="serve boom",
        ),
    }
    runner = FakeProcessRunner(responses=failing_responses)

    with pytest.raises(ValidationEvidenceError) as exc_info:
        ensure_validation_commands_pass(
            _issue(body=_STRUCTURED_ISSUE_BODY), tmp_path, _legacy_config(), runner
        )

    failure_text = str(exc_info.value)
    assert "failed for 2 item(s)" in failure_text
    assert "Item 1" in failure_text
    assert "Item 2" in failure_text
    assert "demo run" in failure_text
    assert "demo serve" in failure_text
    # 两条命令都被真实复跑过，而不是在第一条失败后短路。
    assert ["bash", "-lc", "demo run"] in runner.raw_calls
    assert ["bash", "-lc", "demo serve"] in runner.raw_calls


def test_ensure_validation_commands_pass_timeout_does_not_stop_remaining_items(
    tmp_path: Path,
) -> None:
    """单题超时后其余题目照常复跑，并在聚合错误中标注超时（决策二）。"""
    _write_manifest(tmp_path / ".iar" / "evidence")

    class _TimeoutOnFirstRunner(FakeProcessRunner):
        def run(self, command, **kwargs):  # type: ignore[override]
            command_tuple = tuple(command)
            self.calls.append(list(command))
            self.raw_calls.append(list(command))
            if command_tuple == ("bash", "-lc", "demo run"):
                raise subprocess.TimeoutExpired(cmd=list(command), timeout=kwargs.get("timeout"))
            return CommandResult(command_tuple, 0, "", "")

    from backend.core.use_cases.delivery_node_record import capture_delivery_outputs

    runner = _TimeoutOnFirstRunner()
    outputs: dict[str, object] = {}
    with capture_delivery_outputs(outputs), pytest.raises(ValidationEvidenceError) as exc_info:
        ensure_validation_commands_pass(
            _issue(body=_STRUCTURED_ISSUE_BODY), tmp_path, _legacy_config(), runner
        )

    assert outputs["rv_item_count"] == 2
    assert outputs["rv_failed_count"] == 1
    checks = outputs["rv_items"]
    assert isinstance(checks, list)
    assert [check["status"] for check in checks] == ["timeout", "passed"]
    assert "demo run" not in str(outputs)
    failure_text = str(exc_info.value)
    assert "timed out" in failure_text
    assert "Item 1" in failure_text
    assert "failed for 1 item(s)" in failure_text
    assert ["bash", "-lc", "demo serve"] in runner.raw_calls


def test_ensure_validation_commands_pass_aggregates_assertion_and_timeout(
    tmp_path: Path,
) -> None:
    """一条断言不匹配 + 一条超时：门禁一次报出两条（决策二验收）。"""
    import json

    evidence_dir = tmp_path / ".iar" / "evidence"
    evidence_dir.mkdir(parents=True, exist_ok=True)
    (evidence_dir / "rv-1-fake.txt").write_text("placeholder", encoding="utf-8")
    (evidence_dir / "rv-2-fake.txt").write_text("placeholder", encoding="utf-8")
    manifest = {
        "version": 1,
        "language": "zh-CN",
        "items": [
            {
                "item_number": 1,
                "item_name": "断言不匹配检查点",
                "command": "demo run",
                "evidence_files": ["rv-1-fake.txt"],
                "output_summary": "命令 exit 0。",
                "explanation": "说明。",
                "risks": "无",
                "negative_control": "改坏断言",
                "expected_fail": "断言不命中",
                "stdout_assertions": [{"pattern": "EXPECTED-ASSERTION"}],
            },
            {
                "item_number": 2,
                "item_name": "超时检查点",
                "command": "demo serve",
                "evidence_files": ["rv-2-fake.txt"],
                "output_summary": "命令超时。",
                "explanation": "说明。",
                "risks": "无",
                "negative_control": "让命令睡过头",
                "expected_fail": "超时",
            },
        ],
    }
    (evidence_dir / "evidence.json").write_text(
        json.dumps(manifest, ensure_ascii=False), encoding="utf-8"
    )

    class _AssertionAndTimeoutRunner(FakeProcessRunner):
        def run(self, command, **kwargs):  # type: ignore[override]
            command_tuple = tuple(command)
            self.calls.append(list(command))
            self.raw_calls.append(list(command))
            if command_tuple == ("bash", "-lc", "demo run"):
                return CommandResult(command_tuple, 0, "ACTUAL-OUTPUT", "")
            if command_tuple == ("bash", "-lc", "demo serve"):
                raise subprocess.TimeoutExpired(cmd=list(command), timeout=kwargs.get("timeout"))
            return CommandResult(command_tuple, 0, "", "")

    runner = _AssertionAndTimeoutRunner()

    with pytest.raises(ValidationEvidenceError) as exc_info:
        ensure_validation_commands_pass(
            _issue(body=_STRUCTURED_ISSUE_BODY), tmp_path, _legacy_config(), runner
        )

    failure_text = str(exc_info.value)
    assert "failed for 2 item(s)" in failure_text
    assert "EXPECTED-ASSERTION" in failure_text
    assert "timed out" in failure_text
    assert "Item 1" in failure_text
    assert "Item 2" in failure_text


def test_ensure_validation_commands_pass_aggregates_assertion_failures(
    tmp_path: Path,
) -> None:
    """两条 item 的断言各自不命中时，门禁一次列出两处的期望 pattern。"""
    import json

    evidence_dir = tmp_path / ".iar" / "evidence"
    evidence_dir.mkdir(parents=True, exist_ok=True)
    (evidence_dir / "rv-1-fake.txt").write_text("placeholder", encoding="utf-8")
    (evidence_dir / "rv-2-fake.txt").write_text("placeholder", encoding="utf-8")
    manifest = {
        "version": 1,
        "language": "zh-CN",
        "items": [
            {
                "item_number": 1,
                "item_name": "假绿灯检查点 A",
                "command": "demo run",
                "evidence_files": ["rv-1-fake.txt"],
                "output_summary": "命令 exit 0。",
                "explanation": "说明。",
                "risks": "无",
                "negative_control": "改坏命令",
                "expected_fail": "断言不命中",
                "stdout_assertions": [{"pattern": "EXPECTED-ONE"}],
            },
            {
                "item_number": 2,
                "item_name": "假绿灯检查点 B",
                "command": "demo serve",
                "evidence_files": ["rv-2-fake.txt"],
                "output_summary": "命令 exit 0。",
                "explanation": "说明。",
                "risks": "无",
                "negative_control": "改坏命令",
                "expected_fail": "断言不命中",
                "stdout_assertions": [{"pattern": "EXPECTED-TWO"}],
            },
        ],
    }
    (evidence_dir / "evidence.json").write_text(
        json.dumps(manifest, ensure_ascii=False), encoding="utf-8"
    )
    runner = FakeProcessRunner(
        responses={
            ("bash", "-lc", "demo run"): CommandResult(
                command=("bash", "-lc", "demo run"),
                return_code=0,
                stdout="ACTUAL-ONE",
                stderr="",
            ),
            ("bash", "-lc", "demo serve"): CommandResult(
                command=("bash", "-lc", "demo serve"),
                return_code=0,
                stdout="ACTUAL-TWO",
                stderr="",
            ),
        }
    )

    with pytest.raises(ValidationEvidenceError) as exc_info:
        ensure_validation_commands_pass(
            _issue(body=_STRUCTURED_ISSUE_BODY), tmp_path, _legacy_config(), runner
        )

    failure_text = str(exc_info.value)
    assert "EXPECTED-ONE" in failure_text
    assert "EXPECTED-TWO" in failure_text
    assert "ACTUAL-ONE" in failure_text
    assert "ACTUAL-TWO" in failure_text


def test_ensure_validation_commands_pass_enforces_stdout_substring(
    tmp_path: Path,
) -> None:
    """exit 0 但 stdout 缺期望关键词时判失败（rv-1：`|| true` 兜底抓假绿灯）。"""
    command = _fake_green_command()
    _write_manifest_with_assertion(
        tmp_path / ".iar" / "evidence",
        command,
        [{"severity": "high", "pattern": "REAL_OUTPUT", "source": "stdout", "must_match": True}],
    )
    runner = FakeProcessRunner(
        responses={
            ("bash", "-lc", command): CommandResult(
                command=("bash", "-lc", command), return_code=0, stdout="", stderr=""
            )
        }
    )
    with pytest.raises(ValidationEvidenceError) as exc_info:
        ensure_validation_commands_pass(
            _issue(body=_STRUCTURED_ISSUE_BODY), tmp_path, _legacy_config(), runner
        )
    failure_text = str(exc_info.value)
    assert "REAL_OUTPUT" in failure_text
    assert "stdout" in failure_text
    # 假绿灯不得被写进复跑缓存，否则下一轮会被缓存固化
    assert not (tmp_path / ".kedacode" / "rv_reexec_cache.json").exists()


def test_ensure_validation_commands_pass_allows_matching_stdout(tmp_path: Path) -> None:
    """stdout 命中期望关键词时通过，且正常写缓存。"""
    command = _fake_green_command()
    _write_manifest_with_assertion(
        tmp_path / ".iar" / "evidence",
        command,
        [{"severity": "high", "pattern": "REAL_OUTPUT", "source": "stdout", "must_match": True}],
    )
    runner = FakeProcessRunner(
        responses={
            ("bash", "-lc", command): CommandResult(
                command=("bash", "-lc", command),
                return_code=0,
                stdout="probe REAL_OUTPUT ok",
                stderr="",
            )
        }
    )
    ensure_validation_commands_pass(
        _issue(body=_STRUCTURED_ISSUE_BODY), tmp_path, _legacy_config(), runner
    )


def test_ensure_validation_commands_pass_enforces_stdout_must_not_contain(
    tmp_path: Path,
) -> None:
    """must_match=false 的断言：出现禁用关键词即失败。"""
    command = "demo run"
    _write_manifest_with_assertion(
        tmp_path / ".iar" / "evidence",
        command,
        [{"severity": "high", "pattern": "Traceback", "source": "stderr", "must_match": False}],
    )
    runner = FakeProcessRunner(
        responses={
            ("bash", "-lc", command): CommandResult(
                command=("bash", "-lc", command),
                return_code=0,
                stdout="done",
                stderr="Traceback (most recent call last)",
            )
        }
    )
    with pytest.raises(ValidationEvidenceError) as exc_info:
        ensure_validation_commands_pass(
            _issue(body=_STRUCTURED_ISSUE_BODY), tmp_path, _legacy_config(), runner
        )
    assert "Traceback" in str(exc_info.value)
    assert "stderr" in str(exc_info.value)


def test_ensure_validation_commands_pass_accepts_legacy_manifest_without_assertions(
    tmp_path: Path,
) -> None:
    """旧 manifest（无 stdout_assertions）行为不变：只看退出码（rv-2）。"""
    evidence_dir = tmp_path / ".iar" / "evidence"
    _write_manifest(evidence_dir)
    runner = FakeProcessRunner()
    ensure_validation_commands_pass(
        _issue(body=_STRUCTURED_ISSUE_BODY), tmp_path, _legacy_config(), runner
    )
    assert ["bash", "-lc", "demo run"] in runner.raw_calls


def test_ensure_validation_evidence_ready_aggregates_multiple_gate_failures(
    tmp_path: Path,
) -> None:
    """前端视觉证据缺失与证据目录为空同时存在时应聚合上报，且保持真失败分类。"""
    from backend.infrastructure.process_runner import SubprocessRunner

    worktree = _init_git_worktree_with_change(tmp_path, "frontend-admin/src/page.tsx")

    with pytest.raises(ValidationEvidenceError) as exc_info:
        ensure_validation_evidence_ready(_issue(), worktree, _legacy_config(), SubprocessRunner())

    error_text = str(exc_info.value)
    assert "Multiple Realistic Validation evidence gate issues detected (2)" in error_text
    assert "Frontend changes were made but no visual evidence" in error_text
    assert "is empty or missing" in error_text
    assert exc_info.value.kind is DeliveryGateFailureKind.SUBSTANTIVE


def test_ensure_validation_evidence_ready_keeps_closeout_kind_for_all_closeout_failures(
    tmp_path: Path,
) -> None:
    """所有聚合失败均为收尾类（缺前端视觉证据 + manifest 格式错）时保留收尾分类。"""
    from backend.infrastructure.process_runner import SubprocessRunner

    worktree = _init_git_worktree_with_change(tmp_path, "frontend-admin/src/panel.tsx")
    evidence_dir = worktree / ".iar" / "evidence"
    _write_manifest(evidence_dir, version=2)
    (evidence_dir / "rv-1-run.txt").write_text("run output", encoding="utf-8")
    (evidence_dir / "rv-2-serve.txt").write_text("serve output", encoding="utf-8")

    with pytest.raises(ValidationEvidenceError) as exc_info:
        ensure_validation_evidence_ready(
            _structured_issue(), worktree, _legacy_config(), SubprocessRunner()
        )

    error_text = str(exc_info.value)
    assert "Multiple Realistic Validation evidence gate issues detected (2)" in error_text
    assert "Frontend changes were made but no visual evidence" in error_text
    assert "version must be 1, got 2" in error_text
    assert exc_info.value.kind is DeliveryGateFailureKind.FRONTEND_VISUAL_EVIDENCE_MISSING


@pytest.mark.parametrize("stage", ["before", "upload", "after", "identity", "comment"])
def test_evidence_publisher_preserves_lease_loss(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, stage: str
) -> None:
    """即便普通错误被降级，认领失效仍必须越过所有发布封装。"""
    from backend.core.use_cases.agent_runner_claim_lease import ClaimLeaseLost

    worktree_path, _ = _evidence_worktree(tmp_path)
    client = FakeGitHubClient()
    url = "https://github.com/example/repo/pull/7"
    context = PullRequestContext(
        pr_url=url, branch="task/42", head_sha="a" * 40, base_sha="b" * 40, number=7
    )
    operations = []

    def check(phase: str) -> None:
        operations.append(phase)
        if phase == stage:
            raise ClaimLeaseLost("superseded")

    def inspect(*args: object, **kwargs: object) -> PullRequestContext:
        check("after" if operations else "before")
        return context

    def upload(**kwargs: object) -> EvidenceUpload:
        check("upload")
        return EvidenceUpload("evidence/issue-42", "commit", ("rv-1.txt",))

    monkeypatch.setattr(client, "get_pull_request_context", inspect)
    monkeypatch.setattr(client, "comment_pr", lambda *_: check("comment"))
    monkeypatch.setattr(validation_publication, "publish_validation_evidence_artifacts", upload)
    runner = FakeProcessRunner()
    if stage == "identity":
        monkeypatch.setattr(runner, "run", lambda *args, **kwargs: check("identity"))
    with pytest.raises(ClaimLeaseLost, match="superseded"):
        validation_publication.publish_validation_evidence_best_effort(
            issue=_issue(),
            worktree_path=worktree_path,
            config=_legacy_config(),
            github_client=client,
            process_runner=runner,
            pr_url=url,
            head_sha=context.head_sha,
            require_matching_head=True,
            expected_branch="task/42",
        )
    assert operations[-1] == stage


@pytest.mark.parametrize("agent", ["codex", "claude"])
def test_bound_validation_snapshots_survive_repair(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, agent: str
) -> None:
    """同一内置图先返修再通过，两次复验分别保存输入和安全结果。"""
    from backend.core.use_cases import agent_runner_factory
    from backend.core.use_cases.agent_execution_request import AgentExecutionRequest
    from backend.core.use_cases.workflow_bound_steps import run_bound_steps
    from backend.infrastructure.persistence.console_store_workflows import SqliteWorkflowRunStore
    from tests.conftest import FakeGitHubClient

    store = SqliteWorkflowRunStore(tmp_path / "workflow.db")
    monkeypatch.setattr(agent_runner_factory, "create_workflow_run_store", lambda: store)
    _write_manifest(tmp_path / ".iar" / "evidence")
    command = ("bash", "-lc", "demo run")
    runner = FakeProcessRunner(
        {command: CommandResult(command, 1, "", "token=private-value timed out after 105 seconds")}
    )
    request = AgentExecutionRequest(
        selected_agent=agent,
        issue=_issue(_STRUCTURED_ISSUE_BODY),
        worktree_path=tmp_path,
        config=_legacy_config(),
        process_runner=runner,
        before_sha="base",
        expected_branch="issue-42",
        github_client=FakeGitHubClient(),
    )

    def verify(**_parameters: object) -> str:
        try:
            ensure_validation_commands_pass(request.issue, tmp_path, request.config, runner)
        except ValidationEvidenceError:
            runner.responses[command] = CommandResult(command, 0, "", "")
            return "retry"
        return "verified"

    stages = dict.fromkeys(
        ("prepare", "implement", "check", "prd", "evidence", "commit", "repair"),
        lambda **_: "passed",
    )
    run_bound_steps("commit", {**stages, "verifier": verify}, request=request)
    steps = store.list_executions(store.list_runs()[0].run_id)
    first, second = [step for step in steps if step.node_id == "verifier"]
    assert first.inputs["baseline_sha"] == "base"
    assert first.outputs["decision"] == "retry"
    assert first.outputs["rv_failed_count"] == 1
    assert first.outputs["rv_items"][0]["reported_timeout_seconds"] == 105
    assert "private-value" not in str(first.outputs)
    assert second.outputs["decision"] == "verified"
    assert second.outputs["rv_failed_count"] == 0
    assert "reported_timeout_seconds" not in str(second.outputs)
    assert all("rv_items" not in step.outputs for step in steps if step.node_id != "verifier")


def test_archive_receipt_only_reuses_exact_move(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """真实提交、运行命令和归档，额外代码修改或基线变化必须失效。"""
    from backend.infrastructure.process_runner import SubprocessRunner

    monkeypatch.setenv("HOME", str(tmp_path))
    root = tmp_path / "repo"
    pending = root / "tasks/pending/demo.md"
    pending.parent.mkdir(parents=True)
    pending.write_text("demo", encoding="utf-8")
    review = root / "tasks/evidence/demo/human-review-checklist.md"
    review.parent.mkdir(parents=True)
    review.write_text("review\n", encoding="utf-8")
    (root / ".gitignore").write_text(".iar/\n", encoding="utf-8")
    runner = SubprocessRunner()

    def git(*args: str) -> str:
        return runner.run(["git", *args], cwd=root).stdout.strip()

    git("init", "-b", "demo")
    git("config", "user.name", "Demo")
    git("config", "user.email", "demo@example.invalid")
    git("add", ".")
    git("commit", "-m", "initial")
    original = git("rev-parse", "HEAD")

    class Client:
        base = "a" * 40
        review_head = ""

        def list_issue_comment_records(
            self, number, *, trusted_only, body_contains, require_success
        ):
            from types import SimpleNamespace

            assert number == 7 and trusted_only and require_success
            return [SimpleNamespace(body=f"已核对 {self.review_head}", comment_id=9)]

        def get_pull_request_context(
            self, branch: str, *, require_success: bool
        ) -> PullRequestContext:
            return PullRequestContext(
                "https://github.com/example/repo/pull/7",
                branch,
                git("rev-parse", "HEAD"),
                self.base,
                checks_state="SUCCESS",
                number=7,
                source_repository_id=42,
            )

    client = Client()
    evidence = root / ".iar/evidence"
    _write_manifest(evidence)
    manifest = evidence / "evidence.json"
    command = "echo executed >> .iar/count"
    manifest.write_text(
        manifest.read_text(encoding="utf-8")
        .replace("demo run", command)
        .replace("demo serve", "true"),
        encoding="utf-8",
    )
    for name in ("rv-1-run.txt", "rv-2-serve.txt"):
        (evidence / name).write_text("actual", encoding="utf-8")
    issue = _issue(body=_STRUCTURED_ISSUE_BODY + "\nPRD path: `tasks/pending/demo.md`")
    config = _legacy_config(record_only_commands=(command,))

    def verify() -> int:
        ensure_validation_commands_pass(issue, root, config, runner, github_client=client)
        return len((root / ".iar/count").read_text(encoding="utf-8").splitlines())

    assert verify() == 1
    (root / "tasks/archive").mkdir()
    git("mv", "tasks/pending/demo.md", "tasks/archive/demo.md")
    git("commit", "-m", "archive")
    assert verify() == 1
    from backend.core.use_cases.validation_archive import ArchiveComparison

    comparison = ArchiveComparison.capture(root, runner, issue, client)
    assert (
        comparison
        and original in comparison.summary(config)
        and git("rev-parse", "HEAD") in comparison.summary(config)
    )
    raw = evidence / "rv-1-run.txt"
    raw.unlink()
    with pytest.raises(RuntimeError, match="重新验证"):
        comparison.summary(config)
    foreign = root.parent / "other-evidence.txt"
    foreign.write_text("actual", encoding="utf-8")
    raw.symlink_to(foreign)
    with pytest.raises(ValidationEvidenceError, match="本地原始证据"):
        verify()
    raw.unlink()
    raw.write_text("actual", encoding="utf-8")
    client.base = "b" * 40
    with pytest.raises(RuntimeError, match="重新验证"):
        ArchiveComparison.capture(root, runner, issue, client).summary(config)
    assert verify() == 2
    (root / "auth.py").write_text("enabled = False", encoding="utf-8")
    git("add", "auth.py")
    git("commit", "-m", "auth")
    assert verify() == 3
    client.review_head = git("rev-parse", "HEAD")
    with review.open("a", encoding="utf-8") as output:
        print("- 核对记录 https://github.com/example/repo/pull/7#issuecomment-9", file=output)
    git("commit", "-am", "record")
    assert verify() == 3
    client.review_head = ""
    with pytest.raises(RuntimeError, match="重新验证"):
        ArchiveComparison.capture(root, runner, issue, client).summary(config)
    assert verify() == 4
    with review.open("a", encoding="utf-8") as output:
        print("改变验收要求", file=output)
    git("commit", "-am", "change expectation")
    assert verify() == 5
