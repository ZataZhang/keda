"""Tests for the independent verifier verdict protocol (PR#2 T3)."""

from __future__ import annotations

import subprocess
from dataclasses import replace
from pathlib import Path

import pytest

from backend.core.shared.models.agent_runner import (
    AgentFallbackCandidate,
    AppConfig,
    CommandResult,
    IssueSummary,
    RunnerConfig,
    ValidationConfig,
)
from backend.core.use_cases.agent_runner_primary_demo import PrimaryDemo, PrimaryDemoStep
from backend.core.use_cases.agent_runner_structured_evidence import (
    ArtifactSpec,
    EvidenceBlock,
    EvidenceManifest,
    ValidationEvidenceError,
    format_structured_evidence_marker,
)
from backend.core.use_cases.run_verifier_agent import (
    ValidationVerdict,
    VerifierUnavailableError,
    build_verifier_prompt,
    format_verifier_verdict_marker,
    parse_verifier_verdict,
)
from tests.conftest import FakeProcessRunner


def _issue() -> IssueSummary:
    return IssueSummary(
        number=7,
        title="Dedupe users by email case-insensitively",
        url="https://github.com/example/repo/issues/7",
        body="Users with the same email in different case must be treated as one.",
        labels=("agent/automated-review-passed",),
    )


def _manifest() -> EvidenceManifest:
    block = EvidenceBlock(
        item_number=1,
        item_name="case-insensitive dedupe",
        command="demo dedupe --check",
        evidence_files=("rv-1.txt",),
        output_summary="ok",
        explanation="ran it",
        risks="none",
        negative_control="feed Mixed-Case duplicates",
        expected_fail="duplicates survive",
    )
    return EvidenceManifest(version=1, language="en-US", items=(block,))


def test_verdict_marker_roundtrip() -> None:
    """Each risk level round-trips through format → parse."""
    for risk in ("green", "yellow", "red"):
        marker = format_verifier_verdict_marker(risk)
        verdict = parse_verifier_verdict(f"some verifier report...\n{marker}\n")
        assert verdict.risk == risk


def test_green_and_yellow_pass_red_blocks() -> None:
    """green/yellow pass (yellow warns, does not block); red blocks."""
    green = parse_verifier_verdict(format_verifier_verdict_marker("green"))
    yellow = parse_verifier_verdict(format_verifier_verdict_marker("yellow"))
    red = parse_verifier_verdict(format_verifier_verdict_marker("red"))
    assert green.passed and not green.blocks
    assert yellow.passed and not yellow.blocks
    assert red.blocks and not red.passed


def test_missing_or_malformed_marker_fails_safe_to_red() -> None:
    """No verdict / malformed marker must NOT silently pass — fail safe to red."""
    for text in (
        "",
        "no marker here at all",
        "<!-- kc:verifier-verdict risk=bogus -->",
        "<!-- kc:verifier-verdict -->",
    ):
        verdict = parse_verifier_verdict(text)
        assert verdict.risk == "red"
        assert verdict.blocks


def test_latest_marker_wins() -> None:
    """When a repair re-runs the verifier, the latest verdict is authoritative."""
    text = (
        f"{format_verifier_verdict_marker('red')}\n"
        f"...repaired...\n{format_verifier_verdict_marker('green')}\n"
    )
    assert parse_verifier_verdict(text).risk == "green"


def test_findings_preserved() -> None:
    """Caller-supplied findings are carried into the verdict."""
    verdict = parse_verifier_verdict(
        format_verifier_verdict_marker("yellow"), findings="edge case X untested"
    )
    assert verdict.findings == "edge case X untested"


def test_format_rejects_invalid_risk() -> None:
    """Only the three known risk levels can be formatted."""
    with pytest.raises(ValueError):
        format_verifier_verdict_marker("orange")


def test_build_verifier_prompt_demands_independence_and_marker() -> None:
    """The prompt enforces independence, real-entry, negative control, and verdict."""
    prompt = build_verifier_prompt(_issue(), "abc1234", _manifest())
    assert "INDEPENDENT verifier" in prompt
    assert "do not just" in prompt.lower()
    assert "do not assume the builder tested the right thing" in prompt.lower()
    assert "negative control" in prompt.lower()
    assert "demo dedupe --check" in prompt  # real entry injected from the oracle
    assert "kc:verifier-verdict" in prompt  # how to emit the verdict
    assert "abc1234" in prompt  # builder commit
    assert _issue().title in prompt


def test_build_verifier_prompt_includes_evidence_artifacts() -> None:
    """evidence_files are listed so the verifier knows what artifacts to inspect."""
    prompt = build_verifier_prompt(_issue(), "abc1234", _manifest())
    assert "rv-1.txt" in prompt
    assert "evidence artifacts on disk" in prompt


def test_build_verifier_prompt_directs_multimodal_handling() -> None:
    """The prompt tells the verifier to use native multimodal reads, falling back to shell."""
    prompt = build_verifier_prompt(_issue(), "abc1234", _manifest())
    assert "Multimodal evidence" in prompt
    assert "ffmpeg" in prompt  # frame extraction hint
    assert "ffprobe" in prompt  # metadata fallback
    assert "0-byte" in prompt  # explicit warning against trusting size alone


def test_build_verifier_prompt_injects_key_claim_and_fairness_rule() -> None:
    """expected_artifacts + key_claim are injected; D-14c fairness rule is stated."""
    block = EvidenceBlock(
        item_number=1,
        item_name="UI login",
        command="playwright test login.spec.ts",
        evidence_files=("rv-1-login.png",),
        output_summary="ok",
        explanation="ran it",
        risks="none",
        negative_control="hide form",
        expected_fail="blank screenshot",
        expected_artifacts=(
            ArtifactSpec(
                path="rv-1-login.png",
                mime="image/png",
                min_size=50000,
                key_claim="Welcome, Alice",
            ),
        ),
    )
    manifest = EvidenceManifest(version=1, language="en-US", items=(block,))
    prompt = build_verifier_prompt(_issue(), "abc1234", manifest)
    assert "rv-1-login.png" in prompt
    assert "image/png" in prompt
    assert "Welcome, Alice" in prompt  # key_claim injected
    assert "D-14c" in prompt  # fairness rule referenced
    assert "text-only" in prompt.lower()  # text-only model guidance
    assert "red" in prompt.lower()  # red-for-breaks-only guidance


def test_run_verifier_agent_returns_parsed_verdict(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """A green marker in the agent's output yields a green verdict."""
    from backend.core.use_cases import run_verifier_agent as rva

    captured: dict[str, str] = {}

    def _fake_resilient(agent_name, prompt, worktree_path, process_runner, **kwargs):
        captured["agent"] = agent_name
        captured["prompt"] = prompt
        return CommandResult(
            command=(agent_name,),
            return_code=0,
            stdout=f"report\n{format_verifier_verdict_marker('green')}\n",
            stderr="",
        )

    monkeypatch.setattr(rva, "run_agent_with_prompt_resilient", _fake_resilient)
    verdict = rva.run_verifier_agent(
        _issue(), tmp_path, "abc1234", _manifest(), "kimi", FakeProcessRunner()
    )
    assert verdict.risk == "green"
    assert captured["agent"] == "kimi"
    assert "INDEPENDENT verifier" in captured["prompt"]


def test_red_report_prioritizes_final_finding_after_tool_output(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """失败摘要优先展示最终报告，完整响应保留工具输出。"""
    from backend.core.use_cases import run_verifier_agent as rva

    report = "The update API accepted a forbidden transport."
    response = (
        "[agent tool] "
        + "x" * 5000
        + "\n\n## Verdict: RED\n\n"
        + report
        + "\n"
        + format_verifier_verdict_marker("red")
        + "\n"
    )
    monkeypatch.setattr(
        rva,
        "run_agent_with_prompt_resilient",
        lambda *args, **kwargs: CommandResult(
            command=("kimi",), return_code=0, stdout=response, stderr=""
        ),
    )
    response_log_path = tmp_path / "verifier-response.txt"
    verdict = rva.run_verifier_agent(
        _issue(),
        tmp_path,
        "abc1234",
        _manifest(),
        "kimi",
        FakeProcessRunner(),
        response_log_path=response_log_path,
    )
    message = rva._format_verifier_block_message(
        verdict=verdict,
        verifier_agent="kimi",
        issue_number=42,
        response_log_path=response_log_path,
    )

    assert message.splitlines()[0] == (
        f"Independent verifier (agent 'kimi') returned RED for issue #42. {report}"
    )
    assert "[agent tool]" not in message
    assert "[agent tool]" in response_log_path.read_text(encoding="utf-8")


def test_run_verifier_agent_fails_safe_when_no_marker(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """An agent that emits no verdict marker fails safe to red (blocked)."""
    from backend.core.use_cases import run_verifier_agent as rva

    def _fake_resilient(agent_name, prompt, worktree_path, process_runner, **kwargs):
        return CommandResult((agent_name,), 0, "I had trouble running things.", "")

    monkeypatch.setattr(rva, "run_agent_with_prompt_resilient", _fake_resilient)
    verdict = rva.run_verifier_agent(
        _issue(), tmp_path, "abc1234", _manifest(), "kimi", FakeProcessRunner()
    )
    assert verdict.risk == "red"
    assert verdict.blocks


def _structured_issue() -> IssueSummary:
    body = (
        "## Summary\n\nTask.\n\n"
        f"{format_structured_evidence_marker('zh-CN')}\n\n"
        "## Realistic Validation\n\n- [ ] **行为 A**: via demo run\n"
    )
    return IssueSummary(
        number=7,
        title="Demo",
        url="https://github.com/example/repo/issues/7",
        body=body,
        labels=("agent/automated-review-passed",),
    )


def _patch_gate_deps(
    monkeypatch: pytest.MonkeyPatch, rva, verdict: ValidationVerdict, record: dict
) -> None:
    monkeypatch.setattr(rva, "load_evidence_manifest", lambda *a, **k: _manifest())
    monkeypatch.setattr(rva, "get_head_sha", lambda *a, **k: "abc1234")

    def _fake_run(*args, **kwargs):
        record["called"] = True
        return verdict

    monkeypatch.setattr(rva, "run_verifier_agent", _fake_run)


def test_run_verifier_gate_passes_on_green(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """green verdict → gate passes and the verifier was invoked."""
    from backend.core.use_cases import run_verifier_agent as rva

    record: dict = {}
    _patch_gate_deps(monkeypatch, rva, ValidationVerdict(risk="green"), record)
    config = AppConfig(validation=ValidationConfig(verifier_enabled=True))
    rva.run_verifier_gate(_structured_issue(), tmp_path, config, FakeProcessRunner(), "claude")
    assert record.get("called") is True


@pytest.mark.parametrize("builder_agent", ["codex", "kimi"])
def test_verifier_reads_updated_preset_after_implementation(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, builder_agent: str
) -> None:
    """校验启动时读取新绑定，已删除的启动预设不影响本次校验。"""
    from backend.core.shared.models.agent_model_preset import AgentModelPreset
    from backend.core.use_cases import run_verifier_agent as rva

    startup = AppConfig()
    startup = replace(
        startup,
        lifecycle_presets=replace(startup.lifecycle_presets, global_layer={"verifier": "old"}),
    )
    updated = replace(
        startup,
        agent_presets={"new": AgentModelPreset(agent="kimi", model="new-model")},
        lifecycle_presets=replace(startup.lifecycle_presets, global_layer={"verifier": "new"}),
    )
    config = replace(startup, lifecycle_config_loader=lambda: updated)
    _patch_gate_deps(monkeypatch, rva, ValidationVerdict(risk="green"), {})

    def verify(*args, **kwargs):
        assert args[4] == "kimi"
        assert kwargs["model_selection"].model == "new-model"
        return ValidationVerdict(risk="green")

    monkeypatch.setattr(rva, "run_verifier_agent", verify)
    assert (
        rva.run_verifier_gate(
            _structured_issue(), tmp_path, config, FakeProcessRunner(), builder_agent
        )
        is not None
    )
    assert config.lifecycle_presets.global_layer == {"verifier": "old"}


def test_run_verifier_gate_rejects_uncommitted_implementation(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """独立复核不得把脏工作树当作 builder 提交来审。"""
    from backend.core.use_cases import run_verifier_agent as rva

    monkeypatch.setattr(rva, "has_changes", lambda *args: True)
    monkeypatch.setattr(
        rva,
        "run_verifier_agent",
        lambda *args, **kwargs: pytest.fail("dirty tree must not reach the verifier"),
    )
    config = AppConfig(validation=ValidationConfig(verifier_enabled=True))

    with pytest.raises(ValidationEvidenceError, match="clean committed worktree"):
        rva.run_verifier_gate(_structured_issue(), tmp_path, config, FakeProcessRunner(), "claude")


def test_run_verifier_gate_blocks_on_red(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """red verdict → raises ValidationEvidenceError (routes into recovery)."""
    from backend.core.use_cases import run_verifier_agent as rva

    record: dict = {}
    _patch_gate_deps(monkeypatch, rva, ValidationVerdict(risk="red", findings="broke X"), record)
    config = AppConfig(validation=ValidationConfig(verifier_enabled=True))
    with pytest.raises(ValidationEvidenceError) as exc_info:
        rva.run_verifier_gate(_structured_issue(), tmp_path, config, FakeProcessRunner(), "claude")
    assert "RED" in str(exc_info.value)
    assert "broke X" in str(exc_info.value)


def test_run_verifier_gate_noop_when_disabled(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """verifier_enabled=False → gate is a no-op; the verifier is never invoked."""
    from backend.core.use_cases import run_verifier_agent as rva

    record: dict = {}
    _patch_gate_deps(monkeypatch, rva, ValidationVerdict(risk="red"), record)
    config = AppConfig(validation=ValidationConfig(verifier_enabled=False))
    rva.run_verifier_gate(_structured_issue(), tmp_path, config, FakeProcessRunner(), "claude")
    assert record.get("called") is None


def test_run_verifier_gate_noop_without_structured_marker(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """No structured-evidence marker → gate is a no-op even when enabled."""
    from backend.core.use_cases import run_verifier_agent as rva

    record: dict = {}
    _patch_gate_deps(monkeypatch, rva, ValidationVerdict(risk="red"), record)
    config = AppConfig(validation=ValidationConfig(verifier_enabled=True))
    issue = IssueSummary(
        number=7,
        title="Demo",
        url="u",
        body="## Realistic Validation\n\n- [ ] x\n",
        labels=(),
    )
    rva.run_verifier_gate(issue, tmp_path, config, FakeProcessRunner(), "claude")
    assert record.get("called") is None


# ---------------------------------------------------------------------------
# apply_verifier_verdict_to_pr (FR-5/FR-6 post-PR side effects)
# ---------------------------------------------------------------------------


def test_apply_verifier_verdict_to_pr_green_sets_label() -> None:
    """green verdict → set the `validation/verifier-passed` label on the PR."""
    from backend.core.use_cases.run_verifier_agent import (
        apply_verifier_verdict_to_pr,
        ValidationVerdict,
    )

    class _RecordingClient:
        def __init__(self) -> None:
            self.labels: dict[int, tuple[str, ...]] = {}
            self.pr_comments: dict[int, str] = {}

        def edit_issue_labels(self, pr_number, *, add=(), remove=()) -> None:
            self.labels[pr_number] = tuple(add)

        def comment_pr(self, pr_number, body) -> None:  # noqa: ARG002
            self.pr_comments[pr_number] = body

    client = _RecordingClient()
    apply_verifier_verdict_to_pr(
        pr_url="https://github.com/o/r/pull/57",
        verdict=ValidationVerdict(risk="green"),
        issue_number=42,
        verifier_passed_label="validation/verifier-passed",
        github_client=client,  # type: ignore[arg-type]
    )
    assert client.labels.get(57) == ("validation/verifier-passed",)
    assert client.pr_comments == {}


def test_apply_verifier_verdict_to_pr_yellow_posts_warning_comment() -> None:
    """yellow verdict → post a PR warning comment with the verifier findings."""
    from backend.core.use_cases.run_verifier_agent import (
        apply_verifier_verdict_to_pr,
        build_verifier_yellow_comment,
        ValidationVerdict,
    )

    class _RecordingClient:
        def __init__(self) -> None:
            self.labels: dict[int, tuple[str, ...]] = {}
            self.pr_comments: dict[int, str] = {}

        def edit_issue_labels(self, pr_number, *, add=(), remove=()) -> None:
            self.labels[pr_number] = tuple(add)

        def comment_pr(self, pr_number, body) -> None:
            self.pr_comments[pr_number] = body

    client = _RecordingClient()
    verdict = ValidationVerdict(risk="yellow", findings="edge case X observed")
    apply_verifier_verdict_to_pr(
        pr_url="https://github.com/o/r/pull/57",
        verdict=verdict,
        issue_number=42,
        verifier_passed_label="validation/verifier-passed",
        github_client=client,  # type: ignore[arg-type]
    )
    assert client.labels == {}
    assert client.pr_comments.get(57) == build_verifier_yellow_comment(verdict, 42)
    assert "YELLOW" in client.pr_comments[57]
    assert "edge case X observed" in client.pr_comments[57]


def test_apply_verifier_verdict_to_pr_none_is_noop() -> None:
    """None verdict (verifier disabled/skipped) → no label, no comment."""
    from backend.core.use_cases.run_verifier_agent import (
        apply_verifier_verdict_to_pr,
    )

    class _RecordingClient:
        def __init__(self) -> None:
            self.labels: dict[int, tuple[str, ...]] = {}
            self.pr_comments: dict[int, str] = {}

        def edit_issue_labels(self, pr_number, *, add=(), remove=()) -> None:
            self.labels[pr_number] = tuple(add)

        def comment_pr(self, pr_number, body) -> None:
            self.pr_comments[pr_number] = body

    client = _RecordingClient()
    apply_verifier_verdict_to_pr(
        pr_url="https://github.com/o/r/pull/57",
        verdict=None,
        issue_number=42,
        verifier_passed_label="validation/verifier-passed",
        github_client=client,  # type: ignore[arg-type]
    )
    assert client.labels == {}
    assert client.pr_comments == {}


def test_run_verifier_gate_returns_verdict_on_green(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """green verdict flows back to the caller so it can set the PR label."""
    from backend.core.use_cases import run_verifier_agent as rva

    record: dict = {}
    _patch_gate_deps(monkeypatch, rva, ValidationVerdict(risk="green"), record)
    config = AppConfig(validation=ValidationConfig(verifier_enabled=True))
    verdict = rva.run_verifier_gate(
        _structured_issue(), tmp_path, config, FakeProcessRunner(), "claude"
    )
    assert verdict is not None and verdict.risk == "green"
    assert verdict.verifier_input_sha == "abc1234"
    assert verdict.verifier_run_id is None


def test_verifier_gate_fails_closed_when_completion_cas_raises(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """持久 CAS 失败时不得返回 verdict，避免 published result 与控制行脱节。"""
    from backend.core.use_cases import run_verifier_agent as rva
    from backend.core.use_cases.agent_runner_issue_control import VerifierRunHandle

    _patch_gate_deps(monkeypatch, rva, ValidationVerdict(risk="green"), {})

    class _UnavailableStore:
        def transition_issue_run(self, **_kwargs: object) -> bool:
            raise OSError("sqlite unavailable")

    monkeypatch.setattr(
        rva,
        "begin_verifier_run",
        lambda **_kwargs: VerifierRunHandle(
            store=_UnavailableStore(),
            repo_id="repo-a",
            issue_number=42,
            run_id="run-1",
            head_sha="abc1234",
        ),
    )
    config = AppConfig(validation=ValidationConfig(verifier_enabled=True))

    with pytest.raises(rva.VerifierUnavailableError, match="not published"):
        rva.run_verifier_gate(
            _structured_issue(),
            tmp_path,
            config,
            FakeProcessRunner(),
            "claude",
            repo_id="repo-a",
        )


def test_verifier_gate_binds_verdict_to_control_run_and_input_sha(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """真实 verdict 返回时带上本轮控制身份和 verifier 输入 SHA。"""
    from backend.core.use_cases import run_verifier_agent as rva
    from backend.core.use_cases.agent_runner_issue_control import VerifierRunHandle

    _patch_gate_deps(monkeypatch, rva, ValidationVerdict(risk="green"), {})

    class _Store:
        def transition_issue_run(self, **_kwargs: object) -> bool:
            return True

    monkeypatch.setattr(
        rva,
        "begin_verifier_run",
        lambda **_kwargs: VerifierRunHandle(
            store=_Store(),
            repo_id="repo-a",
            issue_number=42,
            run_id="run-final",
            head_sha="abc1234",
        ),
    )
    config = AppConfig(validation=ValidationConfig(verifier_enabled=True))

    verdict = rva.run_verifier_gate(
        _structured_issue(),
        tmp_path,
        config,
        FakeProcessRunner(),
        "claude",
        repo_id="repo-a",
    )

    assert verdict is not None
    assert verdict.verifier_run_id == "run-final"
    assert verdict.verifier_input_sha == "abc1234"


def test_verifier_gate_reclaims_completed_row_when_verdict_is_red(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """RED 结论不发布：控制行必须从 ``verifier_completed`` 收回，否则界面在整段
    RED recovery 窗口里对着一个从未落到 PR 上的 verdict 报"验证已完成"（FR-1）。"""
    from backend.core.use_cases import run_verifier_agent as rva
    from backend.core.use_cases.agent_runner_issue_control import VerifierRunHandle

    _patch_gate_deps(monkeypatch, rva, ValidationVerdict(risk="red", findings="broke X"), {})

    transitions: list[tuple[tuple[str, ...], str]] = []

    class _RecordingStore:
        def transition_issue_run(self, **kwargs: object) -> bool:
            transitions.append((kwargs["from_states"], kwargs["to_state"]))  # type: ignore[arg-type]
            return True

    monkeypatch.setattr(
        rva,
        "begin_verifier_run",
        lambda **_kwargs: VerifierRunHandle(
            store=_RecordingStore(),
            repo_id="repo-a",
            issue_number=42,
            run_id="run-1",
            head_sha="abc1234",
        ),
    )
    config = AppConfig(validation=ValidationConfig(verifier_enabled=True))

    with pytest.raises(ValidationEvidenceError, match="returned RED"):
        rva.run_verifier_gate(
            _structured_issue(),
            tmp_path,
            config,
            FakeProcessRunner(),
            "claude",
            repo_id="repo-a",
        )

    assert transitions == [
        (("running",), "verifier_completed"),
        (("verifier_completed",), "expired"),
    ]


def test_verifier_gate_reclaims_completed_row_when_tree_drifted(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """verifier 改动代码树时同样收回完成态，且不改写已落地的接管终态。"""
    from backend.core.use_cases import run_verifier_agent as rva
    from backend.core.use_cases.agent_runner_issue_control import VerifierRunHandle

    monkeypatch.setattr(rva, "load_evidence_manifest", lambda *a, **k: _manifest())
    head_reads = iter(["abc1234", "drifted"])
    monkeypatch.setattr(rva, "get_head_sha", lambda *a, **k: next(head_reads))
    monkeypatch.setattr(rva, "run_verifier_agent", lambda *a, **k: ValidationVerdict(risk="green"))

    transitions: list[tuple[tuple[str, ...], str]] = []

    class _RecordingStore:
        def transition_issue_run(self, **kwargs: object) -> bool:
            transitions.append((kwargs["from_states"], kwargs["to_state"]))  # type: ignore[arg-type]
            return True

    monkeypatch.setattr(
        rva,
        "begin_verifier_run",
        lambda **_kwargs: VerifierRunHandle(
            store=_RecordingStore(),
            repo_id="repo-a",
            issue_number=42,
            run_id="run-1",
            head_sha="abc1234",
        ),
    )
    config = AppConfig(validation=ValidationConfig(verifier_enabled=True))

    with pytest.raises(ValidationEvidenceError, match="changed the committed code tree"):
        rva.run_verifier_gate(
            _structured_issue(),
            tmp_path,
            config,
            FakeProcessRunner(),
            "claude",
            repo_id="repo-a",
        )

    assert transitions == [
        (("running",), "verifier_completed"),
        (("verifier_completed",), "expired"),
    ]


def test_missing_marker_is_distinguishable_even_with_findings_text() -> None:
    """漏 marker 必须能与"真判 red"区分,且不能依赖 findings 是否为空。

    调用方总会把响应文本填进 findings,所以哨兵字符串永远走不到——只要模型
    吐了任何文字但漏了最后那行 marker,红判与漏判就无法分辨(实证:
    freshai Issue #111)。marker_found 才是可靠信号。
    """
    silent = parse_verifier_verdict("no marker here", findings="I ran some things.")
    judged = parse_verifier_verdict(
        f"real finding\n{format_verifier_verdict_marker('red')}", findings="login breaks"
    )

    assert silent.risk == "red" and silent.blocks
    assert silent.missing_marker is True
    assert silent.findings == "I ran some things."  # 原始输出仍带回，供排查
    assert judged.risk == "red" and judged.blocks
    assert judged.missing_marker is False


def test_run_verifier_agent_saves_raw_response_for_diagnosis(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """verifier 以 capture_output 运行,原始响应必须落盘,否则事后无从查证。"""
    from backend.core.use_cases import run_verifier_agent as rva

    def _fake_resilient(agent_name, prompt, worktree_path, process_runner, **kwargs):
        return CommandResult((agent_name,), 0, "I could not run the stack.", "")

    monkeypatch.setattr(rva, "run_agent_with_prompt_resilient", _fake_resilient)
    response_log_path = tmp_path / ".iar" / "evidence" / "verifier-response.txt"

    verdict = rva.run_verifier_agent(
        _issue(),
        tmp_path,
        "abc1234",
        _manifest(),
        "kimi",
        FakeProcessRunner(),
        response_log_path=response_log_path,
    )

    assert verdict.missing_marker is True
    saved = response_log_path.read_text(encoding="utf-8")
    assert "# verifier agent: kimi" in saved
    assert "# parsed risk: red" in saved
    assert "# verdict marker found: no" in saved
    assert "I could not run the stack." in saved


def test_run_verifier_agent_response_log_failure_does_not_break_gate(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """写盘失败只能降级为告警,不能影响 verdict 本身。"""
    from backend.core.use_cases import run_verifier_agent as rva

    def _fake_resilient(agent_name, prompt, worktree_path, process_runner, **kwargs):
        return CommandResult((agent_name,), 0, f"ok\n{format_verifier_verdict_marker('green')}", "")

    monkeypatch.setattr(rva, "run_agent_with_prompt_resilient", _fake_resilient)
    # 用一个已存在的**文件**当父目录，迫使 mkdir/write 失败。
    blocking_file = tmp_path / "not-a-dir"
    blocking_file.write_text("x", encoding="utf-8")

    verdict = rva.run_verifier_agent(
        _issue(),
        tmp_path,
        "abc1234",
        _manifest(),
        "kimi",
        FakeProcessRunner(),
        response_log_path=blocking_file / "verifier-response.txt",
    )

    assert verdict.risk == "green"


def test_run_verifier_agent_saves_partial_output_when_timed_out(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """超时被杀时,verifier 已经产出的部分输出必须落盘。

    以前这条路径直接抛 TimeoutExpired,写盘发生在返回之后,于是"跑了半小时被杀"
    在磁盘上什么都不留,Issue 评论里只剩一行 timed out。
    """
    from backend.core.use_cases import run_verifier_agent as rva

    def _fake_resilient(agent_name, prompt, worktree_path, process_runner, **kwargs):
        raise subprocess.TimeoutExpired(
            cmd=[agent_name, "--prompt", prompt],
            timeout=1800,
            output="I checked rv-1 and rv-2, then started the rv-3 negative control",
            stderr="",
        )

    monkeypatch.setattr(rva, "run_agent_with_prompt_resilient", _fake_resilient)
    response_log_path = tmp_path / ".iar" / "evidence" / "verifier-response.txt"

    with pytest.raises(subprocess.TimeoutExpired):
        rva.run_verifier_agent(
            _issue(),
            tmp_path,
            "abc1234",
            _manifest(),
            "kimi",
            FakeProcessRunner(),
            timeout_seconds=1800,
            response_log_path=response_log_path,
        )

    saved = response_log_path.read_text(encoding="utf-8")
    assert "TIMED OUT" in saved
    assert "# timeout seconds: 1800" in saved
    assert "I checked rv-1 and rv-2, then started the rv-3 negative control" in saved


def test_run_verifier_agent_passes_both_timeouts_to_the_agent(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """墙钟与静默期两条线都要传下去,否则慢与卡死无法区分。"""
    from backend.core.use_cases import run_verifier_agent as rva

    captured_kwargs: dict = {}

    def _fake_resilient(agent_name, prompt, worktree_path, process_runner, **kwargs):
        captured_kwargs.update(kwargs)
        return CommandResult((agent_name,), 0, format_verifier_verdict_marker("green"), "")

    monkeypatch.setattr(rva, "run_agent_with_prompt_resilient", _fake_resilient)

    rva.run_verifier_agent(
        _issue(),
        tmp_path,
        "abc1234",
        _manifest(),
        "kimi",
        FakeProcessRunner(),
        timeout_seconds=7200,
        inactivity_timeout_seconds=1200,
    )

    assert captured_kwargs["timeout_seconds"] == 7200
    assert captured_kwargs["inactivity_timeout_seconds"] == 1200


def test_run_verifier_gate_passes_configured_timeouts(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """两个超时值都必须来自配置,不能在代码里写死。"""
    from backend.core.use_cases import run_verifier_agent as rva

    captured_kwargs: dict = {}

    monkeypatch.setattr(rva, "load_evidence_manifest", lambda *a, **k: _manifest())
    monkeypatch.setattr(rva, "get_head_sha", lambda *a, **k: "abc1234")

    def _fake_run(*args, **kwargs):
        captured_kwargs.update(kwargs)
        return ValidationVerdict(risk="green")

    monkeypatch.setattr(rva, "run_verifier_agent", _fake_run)
    config = AppConfig(
        validation=ValidationConfig(
            verifier_enabled=True,
            verifier_timeout_seconds=7200,
            verifier_inactivity_timeout_seconds=900,
        )
    )

    rva.run_verifier_gate(_structured_issue(), tmp_path, config, FakeProcessRunner(), "claude")

    assert captured_kwargs["timeout_seconds"] == 7200
    assert captured_kwargs["inactivity_timeout_seconds"] == 900


def _write_builder_evidence(tmp_path: Path) -> Path:
    """在 worktree 里放一份 builder 的最终树证据,返回证据目录。"""
    evidence_dir = tmp_path / ".iar" / "evidence"
    (evidence_dir / "scripts").mkdir(parents=True, exist_ok=True)
    (evidence_dir / "rv-1.txt").write_text("2 passed in 4.44s\n", encoding="utf-8")
    (evidence_dir / "scripts" / "capture_rv-1.sh").write_text("pytest -q\n", encoding="utf-8")
    return evidence_dir


def test_run_verifier_gate_restores_evidence_the_verifier_overwrote(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """verifier 复跑 capture 脚本会覆盖 builder 证据,门禁必须把它恢复回去。

    verifier 跑 negative control 时故意把代码改红,产出的红色输出会盖掉已经通过
    门禁的 rv-*.txt;不恢复的话发布给人审的就是这份自相矛盾的证据。
    """
    from backend.core.use_cases import run_verifier_agent as rva

    evidence_dir = _write_builder_evidence(tmp_path)
    monkeypatch.setattr(rva, "load_evidence_manifest", lambda *a, **k: _manifest())
    monkeypatch.setattr(rva, "get_head_sha", lambda *a, **k: "abc1234")

    def _verifier_that_overwrites_evidence(*args, **kwargs):
        (evidence_dir / "rv-1.txt").write_text("2 failed in 4.44s\n", encoding="utf-8")
        (evidence_dir / "verifier-response.txt").write_text("my verdict", encoding="utf-8")
        return ValidationVerdict(risk="green")

    monkeypatch.setattr(rva, "run_verifier_agent", _verifier_that_overwrites_evidence)
    config = AppConfig(
        validation=ValidationConfig(verifier_enabled=True, evidence_dir=".iar/evidence")
    )

    rva.run_verifier_gate(_structured_issue(), tmp_path, config, FakeProcessRunner(), "claude")

    assert (evidence_dir / "rv-1.txt").read_text(encoding="utf-8") == "2 passed in 4.44s\n"
    # verifier 自己的响应日志是它的产物，不能被恢复覆盖掉。
    assert (evidence_dir / "verifier-response.txt").read_text(encoding="utf-8") == "my verdict"


def test_run_verifier_gate_restores_evidence_when_verifier_times_out(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """超时被杀是污染最严重的场景:证据停在最后一个 negative control 的破坏态。"""
    from backend.core.use_cases import run_verifier_agent as rva

    evidence_dir = _write_builder_evidence(tmp_path)
    monkeypatch.setattr(rva, "load_evidence_manifest", lambda *a, **k: _manifest())
    monkeypatch.setattr(rva, "get_head_sha", lambda *a, **k: "abc1234")

    def _verifier_killed_mid_negative_control(*args, **kwargs):
        (evidence_dir / "rv-1.txt").write_text("2 failed in 4.44s\n", encoding="utf-8")
        raise subprocess.TimeoutExpired(cmd=["kimi"], timeout=1800)

    monkeypatch.setattr(rva, "run_verifier_agent", _verifier_killed_mid_negative_control)
    config = AppConfig(
        validation=ValidationConfig(verifier_enabled=True, evidence_dir=".iar/evidence")
    )

    with pytest.raises(subprocess.TimeoutExpired):
        rva.run_verifier_gate(_structured_issue(), tmp_path, config, FakeProcessRunner(), "claude")

    assert (evidence_dir / "rv-1.txt").read_text(encoding="utf-8") == "2 passed in 4.44s\n"


def test_run_verifier_gate_keeps_files_the_verifier_created(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """只恢复被改写/删除的文件;verifier 新建的文件保留,删别人刚写的更危险。"""
    from backend.core.use_cases import run_verifier_agent as rva

    evidence_dir = _write_builder_evidence(tmp_path)
    monkeypatch.setattr(rva, "load_evidence_manifest", lambda *a, **k: _manifest())
    monkeypatch.setattr(rva, "get_head_sha", lambda *a, **k: "abc1234")

    def _verifier_that_adds_a_file(*args, **kwargs):
        (evidence_dir / "verifier-notes.txt").write_text("probe log", encoding="utf-8")
        (evidence_dir / "rv-1.txt").unlink()
        return ValidationVerdict(risk="green")

    monkeypatch.setattr(rva, "run_verifier_agent", _verifier_that_adds_a_file)
    config = AppConfig(
        validation=ValidationConfig(verifier_enabled=True, evidence_dir=".iar/evidence")
    )

    rva.run_verifier_gate(_structured_issue(), tmp_path, config, FakeProcessRunner(), "claude")

    # 被删掉的 builder 证据要回来，verifier 自己的新文件留着。
    assert (evidence_dir / "rv-1.txt").read_text(encoding="utf-8") == "2 passed in 4.44s\n"
    assert (evidence_dir / "verifier-notes.txt").is_file()


def test_run_verifier_gate_missing_marker_message_does_not_blame_the_builder(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """无 marker 时尝试完独立候选后停止，不把 verifier 故障塞给 builder repair。"""
    from backend.core.use_cases import run_verifier_agent as rva

    record: dict = {}
    _patch_gate_deps(
        monkeypatch,
        rva,
        ValidationVerdict(risk="red", findings="I had trouble.", marker_found=False),
        record,
    )
    config = AppConfig(
        validation=ValidationConfig(verifier_enabled=True, verifier_agent="kimi"),
        runner=RunnerConfig(agent_fallback_order=("kimi", "codex"), max_agent_switches=1),
    )

    with pytest.raises(VerifierUnavailableError) as exc_info:
        rva.run_verifier_gate(_structured_issue(), tmp_path, config, FakeProcessRunner(), "claude")

    message = str(exc_info.value)
    assert "parseable verdict marker" in message
    assert "runner/agent-side failure" in message
    assert "do not invent fixes" in message
    assert "verifier-response-codex.txt" in message
    assert "Fix what the verifier found" not in message


@pytest.mark.parametrize("mode", ["off", "report", "required"])
def test_visual_scope_persists_inconclusive_report_without_read_receipt(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, mode: str
) -> None:
    """前端变更缺少可信读图回执时落盘未判定；required 还必须阻断。"""
    import json

    from backend.core.use_cases import run_verifier_agent as rva

    monkeypatch.setattr(rva, "resolve_branch_base", lambda *args, **kwargs: ("base", "main"))
    monkeypatch.setattr(rva, "get_head_sha", lambda *args, **kwargs: "candidate-sha")
    diff_command = (
        "git",
        "--no-replace-objects",
        "--literal-pathspecs",
        "diff",
        "--quiet",
        "--no-ext-diff",
        "--ignore-submodules=none",
        "base",
        "candidate-sha",
        "--",
        "frontend-public",
    )
    runner = FakeProcessRunner({diff_command: CommandResult(diff_command, 1, "", "")})
    evidence_dir = tmp_path / "tasks/evidence/visual"
    config = AppConfig(
        validation=ValidationConfig(
            visual_review_mode=mode,
            frontend_paths=("frontend-public",),
        )
    )

    # 证据目录越界时不得写文件，也不能改变各模式原有的交付决定。
    outside = tmp_path / "outside"
    if mode == "required":
        with pytest.raises(VerifierUnavailableError, match="INCONCLUSIVE"):
            rva.check_visual_review_scope(tmp_path / "repo", config, runner, evidence_dir=outside)
    else:
        rva.check_visual_review_scope(tmp_path / "repo", config, runner, evidence_dir=outside)
    assert not outside.exists()

    if mode == "required":
        with pytest.raises(VerifierUnavailableError, match="INCONCLUSIVE"):
            rva.check_visual_review_scope(tmp_path, config, runner, evidence_dir=evidence_dir)
    else:
        rva.check_visual_review_scope(tmp_path, config, runner, evidence_dir=evidence_dir)

    if mode == "off":
        assert not evidence_dir.exists()
        return

    report = json.loads((evidence_dir / "visual-review.json").read_text(encoding="utf-8"))
    assert report == {
        "schema_version": 1,
        "mode": mode,
        "candidate_sha": "candidate-sha",
        "verdict": "INCONCLUSIVE",
        "scope_reason": "frontend changes lack trusted image read receipts",
        "read_receipts": [],
        "fidelity": None,
        "quality": None,
        "round_number": 1,
    }


#: codex 的真实额度耗尽输出（2026-09-30 实测原文）。旧判定只认
#: "usage limit exceeded|reached"，认不出这句，于是 verifier 直接判死整个 Issue。
_CODEX_USAGE_LIMIT_STDERR = (
    "ERROR: You\u2019ve hit your usage limit. Upgrade to Pro "
    "(https://chatgpt.com/explore/pro), visit https://chatgpt.com/codex/settings/usage "
    "to purchase more credits or try again at Oct 5th, 2026 10:24 AM.\n"
)


def test_verifier_candidate_agents_excludes_builder_and_respects_the_switch_cap() -> None:
    """候选序列 = 首选 + fallback 链里 ≠ builder 的 agent，按 max_agent_switches 封顶。"""
    from backend.core.use_cases import run_verifier_agent as rva

    config = AppConfig(
        validation=ValidationConfig(verifier_enabled=True),
        runner=RunnerConfig(
            agent_fallback_order=("claude", "kimi", "codex"),
            max_agent_switches=2,
        ),
    )

    assert rva._verifier_candidate_agents(config, "qoder", "codex") == ("codex", "claude", "kimi")
    # builder 自己永远不进候选（独立性靠 ≠ builder 保证）。
    assert "qoder" not in rva._verifier_candidate_agents(config, "qoder", "codex")


def test_verifier_gate_falls_back_when_the_configured_agent_cannot_run(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """首选 verifier agent 跑不起来时顺延下一个候选，而不是判死整个 Issue。"""
    from backend.core.use_cases import run_verifier_agent as rva

    attempted: list[str] = []
    monkeypatch.setattr(rva, "load_evidence_manifest", lambda *a, **k: _manifest())
    monkeypatch.setattr(rva, "get_head_sha", lambda *a, **k: "abc1234")

    def _fake_run(_issue, _worktree, _sha, _manifest, agent, _runner, **_kwargs):
        attempted.append(agent)
        if agent == "kimi":
            raise subprocess.CalledProcessError(
                1, ["codex"], output=_CODEX_USAGE_LIMIT_STDERR, stderr=""
            )
        return ValidationVerdict(risk="green")

    monkeypatch.setattr(rva, "run_verifier_agent", _fake_run)
    config = AppConfig(validation=ValidationConfig(verifier_enabled=True))

    verdict = rva.run_verifier_gate(
        _structured_issue(), tmp_path, config, FakeProcessRunner(), "claude"
    )

    assert verdict.risk == "green"
    assert attempted == ["kimi", "codex"]


def test_verifier_gate_falls_back_after_missing_verdict_marker(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """候选模型漏掉 verdict marker 时，顺延下一名独立 verifier 并接受其判定。"""
    from backend.core.use_cases import run_verifier_agent as rva

    attempted: list[str] = []
    monkeypatch.setattr(rva, "load_evidence_manifest", lambda *a, **k: _manifest())
    monkeypatch.setattr(rva, "get_head_sha", lambda *a, **k: "abc1234")

    def _fake_run(_issue, _worktree, _sha, _manifest, agent, _runner, **_kwargs):
        attempted.append(agent)
        if agent == "kimi":
            return ValidationVerdict(
                risk="red",
                findings="The response omitted the protocol marker.",
                marker_found=False,
            )
        return ValidationVerdict(risk="green", agent=agent)

    monkeypatch.setattr(rva, "run_verifier_agent", _fake_run)
    config = AppConfig(
        validation=ValidationConfig(verifier_enabled=True, verifier_agent="kimi"),
        runner=RunnerConfig(agent_fallback_order=("kimi", "codex"), max_agent_switches=1),
    )

    verdict = rva.run_verifier_gate(
        _structured_issue(), tmp_path, config, FakeProcessRunner(), "claude"
    )

    assert verdict.risk == "green"
    assert attempted == ["kimi", "codex"]


def test_verifier_gate_blocks_rather_than_killing_the_issue_when_no_agent_can_run(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """所有候选都不可用时明确失败，不让 builder repair 循环重复撞同一组 provider。"""
    from backend.core.use_cases import run_verifier_agent as rva

    attempted: list[str] = []
    monkeypatch.setattr(rva, "load_evidence_manifest", lambda *a, **k: _manifest())
    monkeypatch.setattr(rva, "get_head_sha", lambda *a, **k: "abc1234")

    def _fake_run(_issue, _worktree, _sha, _manifest, agent, _runner, **_kwargs):
        attempted.append(agent)
        raise subprocess.CalledProcessError(
            1, ["codex"], output=_CODEX_USAGE_LIMIT_STDERR, stderr=""
        )

    monkeypatch.setattr(rva, "run_verifier_agent", _fake_run)
    config = AppConfig(validation=ValidationConfig(verifier_enabled=True))

    with pytest.raises(VerifierUnavailableError) as exc_info:
        rva.run_verifier_gate(_structured_issue(), tmp_path, config, FakeProcessRunner(), "claude")

    message = str(exc_info.value)
    assert "could not run" in message
    assert "out of quota or rate limited" in message
    assert "runner/agent-side failure" in message
    assert "do not invent fixes" in message
    # 候选池被真正走完了，而不是第一次失败就放弃。
    assert attempted == ["kimi", "codex"]


def test_choose_verifier_agent_prefers_fallback_candidates_array_over_stale_legacy_order() -> None:
    """verifier auto 从有效候选链挑第一个 ≠ builder：候选数组写后不读 stale 旧名单。

    旧名单仍是默认的 [claude, kimi, codex]；候选数组 [codex/x, claude/y] 非空时
    整体接管候选链，第一个 ≠ builder(claude) 的应是 codex 而不是旧名单里的 kimi。
    """
    from backend.core.use_cases import run_verifier_agent as rva

    config = AppConfig(
        runner=RunnerConfig(
            agent_fallback_order=("claude", "kimi", "codex"),
            agent_fallback_candidates=(
                AgentFallbackCandidate(agent="codex", preset="x"),
                AgentFallbackCandidate(agent="claude", preset="y"),
            ),
        )
    )

    assert rva._choose_verifier_agent(config, "claude") == "codex"
    # 候选数组里没有可用候选时仍回退旧名单语义。
    legacy_only = AppConfig(runner=RunnerConfig(agent_fallback_order=("kimi", "codex")))
    assert rva._choose_verifier_agent(legacy_only, "claude") == "kimi"


def test_split_verifier_modules_keep_the_run_verifier_agent_logger_identity() -> None:
    """1000 行门禁拆出去的模块仍记在 ``run_verifier_agent`` 名下。

    操作者按 docs/guides/agent-runner.md 的排查顺序 grep ``run_verifier_agent`` 分辨
    「被人工接管取消」与「超时」；logger 名跟着模块文件走会让这些关键行查不到。
    """
    from backend.core.use_cases import (
        agent_runner_verdict_pr_effects as verdict_pr_effects,
    )
    from backend.core.use_cases import agent_runner_verifier_response_log as response_log
    from backend.core.use_cases import run_verifier_agent as rva

    for moved_module in (verdict_pr_effects, response_log, rva):
        assert moved_module._logger.name == "backend.core.use_cases.run_verifier_agent"


def test_split_publication_module_keeps_the_publication_logger_identity() -> None:
    """拆出去的 verifier 发布模块仍记在 ``agent_runner_publication`` 名下。

    「takeover race or external change」「PR merged or HEAD drifted」这几行是判断
    接管与发布竞态谁赢了的唯一线索，它们来自发布流程而非验证流程；logger 名跟着模块
    文件走，按发布流程 grep 的人就查不到这些行。
    """
    from backend.core.use_cases import agent_runner_publication as publication
    from backend.core.use_cases import agent_runner_verifier_publication as verifier_publication

    assert (
        verifier_publication._logger.name
        == publication._logger.name
        == "backend.core.use_cases.agent_runner_publication"
    )


def test_build_verifier_prompt_lists_primary_demo_and_mock_rule() -> None:
    """有 primary_demo 时提示词列出各步，并要求未标注 mock 记 finding。"""
    manifest = replace(
        _manifest(),
        primary_demo=PrimaryDemo(
            file="demo-dedupe.mp4",
            steps=(
                PrimaryDemoStep(caption="导入两个大小写不同的邮箱", result="只剩一个用户"),
                PrimaryDemoStep(caption="调用真实模型", result="模型回复", mock=True),
            ),
        ),
    )

    prompt = build_verifier_prompt(_issue(), "abc1234", manifest)

    assert "Primary demo" in prompt
    assert "demo-dedupe.mp4" in prompt
    assert "1. 导入两个大小写不同的邮箱 -> 只剩一个用户" in prompt
    assert "2. 调用真实模型 -> 模型回复 [declared mock]" in prompt
    assert "verdict yellow, never green" in prompt


def test_build_verifier_prompt_without_primary_demo_omits_demo_section() -> None:
    """没有 primary_demo 时不出现主演示段落。"""
    prompt = build_verifier_prompt(_issue(), "abc1234", _manifest())

    assert "Primary demo" not in prompt
