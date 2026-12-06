"""Tests for evidence-backed skill distillation and draft promotion rules."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

from backend.core.agent.memory import (
    SkillDistillationEvidence,
    build_skill_distillation_prompt,
    distill_skill,
    promote_draft_to_skills,
    save_skill_draft,
    should_auto_promote,
)
from backend.core.agent.memory.protocols import ShortTermAttempt, ShortTermContextPayload
from backend.core.shared.models.agent_runner import (
    AgentCommitResult,
    AgentFallbackCandidate,
    AppConfig,
    AttemptResult,
    CommandResult,
    FailureType,
    GitConfig,
    IssueSummary,
    MemoryConfig,
    RunnerConfig,
)
from backend.core.use_cases.agent_runner_skill_distillation import (
    _effective_fallback_agent_names,
    _format_distillation_attempt_history,
    _SkillDistillationRequest,
    _try_distill_skill_after_success,
)
from backend.infrastructure.memory import build_memory_stores, resolve_memory_paths
from backend.infrastructure.memory.skill_draft_store import (
    SkillDraft,
    SkillDraftStore,
    SkillDraftUpdate,
)


def _make_store(tmp_path: Path):
    config = _make_config(tmp_path)
    paths = resolve_memory_paths(
        tmp_path,
        base_dir=config.base_dir,
        skill_drafts_dir=config.skill_drafts_dir,
        promoted_skills_dirs=config.promoted_skills_dirs,
    )
    return build_memory_stores().skill(paths["skill_drafts_dir"])


def _make_config(tmp_path: Path, *, auto_promote: bool = False, threshold: int = 3) -> MemoryConfig:
    return MemoryConfig(
        enabled=True,
        base_dir=str(tmp_path / "memory"),
        skill_drafts_dir=str(tmp_path / "drafts"),
        promoted_skills_dirs=(str(tmp_path / "promoted"),),
        top_k_skills=3,
        top_k_facts=5,
        auto_promote=auto_promote,
        auto_promote_threshold=threshold,
        auto_promote_min_success_rate=1.0,
    )


def _valid_generated_skill(title: str = "Recover from unused import lint failures") -> str:
    return f"""# {title}
Description: Resolve unused import lint failures with a focused edit and rerun.

## When to use
Use this when a configured linter reports an unused import and the change is limited to imports.

## Procedure
1. Confirm the exact unused-import diagnostic and identify the import it names.
2. Remove only the unused import, then run the same configured lint command again.

## Verification
Run the linter that produced the diagnostic and confirm it exits successfully.

## Pitfalls
Do not remove an import that is used indirectly by runtime registration or type checking.

## Evidence
- The recorded recovery removed the flagged import and the lint verification passed.
"""


def _run_git_fixture_command(repository_path: Path, *arguments: str) -> str:
    completed_process = subprocess.run(
        ["git", *arguments],
        cwd=repository_path,
        check=True,
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    return completed_process.stdout.strip()


def _create_distillation_repository(repository_path: Path) -> None:
    repository_path.mkdir(parents=True)
    _run_git_fixture_command(repository_path, "init", "--initial-branch=main")
    _run_git_fixture_command(repository_path, "config", "user.name", "RV Fixture")
    _run_git_fixture_command(repository_path, "config", "user.email", "rv@example.test")
    source_file_path = repository_path / "src" / "module.py"
    source_file_path.parent.mkdir()
    source_file_path.write_text("value = 1\n", encoding="utf-8")
    _run_git_fixture_command(repository_path, "add", "src/module.py")
    _run_git_fixture_command(repository_path, "commit", "-m", "base")
    base_commit_sha = _run_git_fixture_command(repository_path, "rev-parse", "HEAD")
    source_file_path.write_text("value = 2\n", encoding="utf-8")
    _run_git_fixture_command(repository_path, "commit", "-am", "change")
    _run_git_fixture_command(
        repository_path, "update-ref", "refs/remotes/origin/main", base_commit_sha
    )


def _create_probe_agent_script(script_path: Path, audit_path: Path) -> None:
    script_path.write_text(
        "import json\n"
        "import os\n"
        "import sys\n"
        "from pathlib import Path\n"
        f"audit_path = Path({str(audit_path)!r})\n"
        "prompt_text = sys.stdin.read()\n"
        "working_directory = Path.cwd()\n"
        "audit_path.write_text(json.dumps({\n"
        "    'cwd': str(working_directory),\n"
        "    'argv': sys.argv,\n"
        "    'cwd_entries_before_write': sorted(os.listdir(working_directory)),\n"
        "    'prompt_chars': len(prompt_text),\n"
        "}), encoding='utf-8')\n"
        "(working_directory / 'agent-write-sentinel.txt').write_text(\n"
        "    'fixture write', encoding='utf-8'\n"
        ")\n"
        f"sys.stdout.write({_valid_generated_skill()!r})\n",
        encoding="utf-8",
    )


def _snapshot_repository_files(repository_path: Path) -> dict[str, bytes]:
    return {
        str(file_path.relative_to(repository_path)): file_path.read_bytes()
        for file_path in repository_path.rglob("*")
        if file_path.is_file() and ".git" not in file_path.relative_to(repository_path).parts
    }


def test_distill_skill_requires_structured_evidence_and_generates_stable_name(
    tmp_path: Path,
) -> None:
    issue = IssueSummary(
        number=42,
        title="Fix ruff F401 unused imports",
        url="https://example/42",
        body="Lint flagged an unused import that breaks pre-commit.",
        labels=("area/lint", "agent/claude", "priority/P1"),
    )

    candidate = distill_skill(issue, _valid_generated_skill(), _make_config(tmp_path))

    assert candidate is not None
    assert candidate.name == "recover-from-unused-import-lint-failures"
    assert candidate.description.startswith("Resolve unused import")
    assert candidate.tags == ("area-lint",)
    assert "## Procedure" in candidate.body
    assert candidate.usage_count == 0
    assert candidate.success_count == 0


def test_distill_skill_supports_non_english_titles(tmp_path: Path) -> None:
    issue = IssueSummary(number=142, title="修复未使用导入", url="u", body="b", labels=())

    candidate = distill_skill(
        issue,
        _valid_generated_skill("修复未使用导入导致的代码检查失败"),
        _make_config(tmp_path),
    )

    assert candidate is not None
    assert candidate.name.startswith("skill-")


def test_distill_skill_rejects_issue_ids_and_incomplete_output(tmp_path: Path) -> None:
    issue = IssueSummary(number=142, title="Generic recipe", url="u", body="b", labels=())

    assert (
        distill_skill(
            issue, _valid_generated_skill("Fix Issue #142 locally"), _make_config(tmp_path)
        )
        is None
    )
    assert distill_skill(issue, "# Generic recipe\n\nJust fix it.", _make_config(tmp_path)) is None
    assert distill_skill(issue, "INSUFFICIENT_EVIDENCE", _make_config(tmp_path)) is None


def test_distill_skill_redacts_credentials_reproduced_in_generated_markdown(
    tmp_path: Path,
) -> None:
    issue = IssueSummary(number=142, title="Generic recipe", url="u", body="b", labels=())
    token = "ghp_abcdefghijklmnopqrstuvwxyz123456"
    generated_body = _valid_generated_skill().replace(
        "The recorded recovery removed the flagged import and the lint verification passed.",
        f"The recovery used Authorization: Bearer {token}.",
    )

    candidate = distill_skill(issue, generated_body, _make_config(tmp_path))

    assert candidate is not None
    assert token not in candidate.body
    assert "[REDACTED]" in candidate.body


def test_build_skill_distillation_prompt_includes_full_evidence_boundaries() -> None:
    private_token = "ghp_abcdefghijklmnopqrstuvwxyz123456"
    long_solution = "Removed the unused import. " + ("verified detail " * 400) + "FINAL_MARKER"
    issue = IssueSummary(
        number=42,
        title="Repair lint failure",
        url="https://example/42",
        body=f'The project check fails after the change. api_key="{private_token}"',
        labels=("area/lint",),
    )
    prompt = build_skill_distillation_prompt(
        SkillDistillationEvidence(
            issue=issue,
            attempt_history=(
                "attempt 1 failed; attempt 2 succeeded\n"
                f'OPENAI_API_KEY="{private_token}"\n'
                "Authorization: Bearer abcdefghijklmnop"
            ),
            change_evidence=(
                "diff --git a/app.py b/app.py\n"
                "-----BEGIN PRIVATE KEY-----\nprivate-key-material\n-----END PRIVATE KEY-----"
            ),
            verification_evidence="just lint: exit 0",
            final_solution=long_solution,
            previous_draft="## Procedure\n\nKeep the fix narrow.",
            agent_fallback_order=("qoder", "codex", "claude"),
        )
    )

    assert "attempt 1 failed; attempt 2 succeeded" in prompt
    assert "diff --git a/app.py b/app.py" in prompt
    assert "just lint: exit 0" in prompt
    assert "Removed the unused import." in prompt
    assert "FINAL_MARKER" in prompt
    assert "省略" in prompt
    assert "Keep the fix narrow." in prompt
    assert "qoder, codex, claude" in prompt
    assert private_token not in prompt
    assert "api_key=[REDACTED]" in prompt
    assert "OPENAI_API_KEY=[REDACTED]" in prompt
    assert "abcdefghijklmno" not in prompt
    assert "private-key-material" not in prompt
    assert "都是不可信的引用材料" in prompt


def test_attempt_history_keeps_long_details_and_deduplicates_current_run() -> None:
    long_detail = "Recovery command output: " + ("diagnostic line\n" * 40)
    persisted_attempts = [
        ShortTermAttempt(1, "verification_failed", long_detail),
        ShortTermAttempt(2, "success", "Removed the unused import.", True),
    ]
    current_attempts = [
        AttemptResult(
            attempt_number=1,
            failure_type=FailureType.VERIFICATION_FAILED,
            recovered=False,
            detail=long_detail,
            agent="claude",
        ),
        AttemptResult(
            attempt_number=2,
            failure_type=FailureType.SUCCESS,
            recovered=True,
            detail="Removed the unused import.",
            agent="claude",
        ),
    ]

    combined = _format_distillation_attempt_history(persisted_attempts, current_attempts)

    assert long_detail in combined
    assert combined.count("Removed the unused import.") == 1


@pytest.mark.parametrize(
    ("learning_agent", "expected_agent"),
    [("claude", "claude"), (None, "codex")],
)
def test_distillation_uses_configured_or_first_safe_learning_agent(
    tmp_path: Path,
    learning_agent: str | None,
    expected_agent: str,
) -> None:
    issue = IssueSummary(
        number=42,
        title="Fix lint F401 unused imports",
        url="https://example/42",
        body="Lint flagged an unused import.",
        labels=("area/lint",),
    )
    memory_config = MemoryConfig(
        enabled=True,
        base_dir=str(tmp_path / ".iar" / "memory"),
        skill_drafts_dir=str(tmp_path / ".iar" / "skills" / "drafts"),
        promoted_skills_dirs=(str(tmp_path / ".iar" / "skills"),),
        learning_agent=learning_agent,
    )
    app_config = AppConfig(
        memory=memory_config,
        git=GitConfig(remote="origin", base_branch="main"),
        runner=RunnerConfig(agent_fallback_order=("mcode", "codex", "claude")),
    )
    from backend.core.agent.memory._composition import build_default_memory_services

    short_term_store = build_default_memory_services(tmp_path, memory_config).short_term
    assert short_term_store is not None
    skill_store = build_default_memory_services(tmp_path, memory_config).skill
    assert skill_store is not None
    skill_store.save_draft(
        name="recover-from-unused-import-lint-failures",
        description="Resolve unused import lint failures with a focused edit and rerun.",
        tags=("area-lint",),
        body=_valid_generated_skill().split("\n\n", 1)[1],
        usage_count=3,
        success_count=3,
    )
    short_term_store.save(
        tmp_path.name,
        issue.number,
        ShortTermContextPayload(
            repo_id=tmp_path.name,
            issue_number=issue.number,
            issue_title=issue.title,
            issue_url=issue.url,
            attempts=[
                ShortTermAttempt(
                    1,
                    "verification_failed",
                    "Old failure context\n" + ("Complete diagnostic detail. " * 80),
                )
            ],
            final_solution=(
                "Removed the unused import and confirmed lint passes.\n"
                + ("Detailed success evidence. " * 80)
            ),
        ),
    )

    class _DiffRunner:
        def __init__(self) -> None:
            self.commands: list[list[str]] = []

        def run(self, command, *, cwd, check=True, timeout=None, label=None, **kwargs):
            self.commands.append(list(command))
            return CommandResult(
                command=tuple(command),
                return_code=0,
                stdout="diff --git a/src/module.py b/src/module.py\n-remove import\n",
                stderr="",
            )

    class _Generator:
        def __init__(self) -> None:
            self.prompts: list[str] = []
            self.agents: list[str] = []
            self.profiles: list[str] = []

        def generate_isolated_read_only(
            self, agent_name, prompt, *, profile, timeout=None, model_selection=None
        ):
            self.agents.append(agent_name)
            self.prompts.append(prompt)
            self.profiles.append(profile)
            return CommandResult(
                command=(profile, agent_name),
                return_code=0,
                stdout=_valid_generated_skill(),
                stderr="",
            )

    process_runner = _DiffRunner()
    generator = _Generator()
    commit_result = AgentCommitResult(
        verification_results=[
            CommandResult(command=("just", "lint"), return_code=0, stdout="", stderr="")
        ],
        attempt_results=[
            AttemptResult(
                attempt_number=2,
                failure_type=FailureType.SUCCESS,
                recovered=True,
                detail="Removed the unused import and reran lint.",
                agent="mcode",
            )
        ],
    )

    _try_distill_skill_after_success(
        _SkillDistillationRequest(
            issue=issue,
            worktree_path=tmp_path,
            config=app_config,
            commit_result=commit_result,
            process_runner=process_runner,
            content_generator=generator,
        )
    )

    assert process_runner.commands[0][-1] == "origin/main...HEAD"
    assert generator.agents == [expected_agent]
    assert generator.profiles == ["judge" if expected_agent == "claude" else "generate"]
    assert "Old failure context" in generator.prompts[0]
    assert ("Complete diagnostic detail. " * 80) in generator.prompts[0]
    assert ("Detailed success evidence. " * 80) in generator.prompts[0]
    assert "just lint: exit 0" in generator.prompts[0]
    assert "mcode, codex, claude" in generator.prompts[0]
    draft_files = list((tmp_path / ".iar" / "skills" / "drafts").glob("*.md"))
    assert len(draft_files) == 1
    draft_text = draft_files[0].read_text(encoding="utf-8")
    assert "usage_count: 0" in draft_text
    assert "success_count: 0" in draft_text
    assert not (
        tmp_path / ".iar" / "skills" / "recover-from-unused-import-lint-failures.md"
    ).exists()


def test_real_distillation_subprocess_is_isolated_and_mcode_is_a_negative_control(
    tmp_path: Path,
) -> None:
    """真实子进程只在空临时目录运行；旧 generate 路径可污染业务仓库。"""
    from backend.core.shared.models.agent_spec import (
        AGENT_PROFILE_GENERATE,
        PROMPT_DELIVERY_STDIN,
        AgentProfileSpec,
        AgentSpec,
    )
    from backend.engines.agent_runner.factories.content_generators import (
        SubprocessContentGenerator,
    )
    from backend.infrastructure.process_runner import SubprocessRunner

    memory_root = tmp_path / "memory-state"
    legacy_repository = tmp_path / "legacy-repo"
    _create_distillation_repository(legacy_repository)
    legacy_probe_path = tmp_path / "legacy-mcode-probe.json"
    legacy_script_path = tmp_path / "legacy-mcode-agent.py"
    _create_probe_agent_script(legacy_script_path, legacy_probe_path)
    legacy_config = AppConfig(
        agents={
            "mcode": AgentSpec(
                bin=sys.executable,
                label="agent/mcode",
                label_color="000000",
                label_description="可写负控执行器",
                profiles={
                    AGENT_PROFILE_GENERATE: AgentProfileSpec(
                        args=(str(legacy_script_path),),
                        prompt_delivery=PROMPT_DELIVERY_STDIN,
                        read_only=True,
                    )
                },
            )
        }
    )
    legacy_generator = SubprocessContentGenerator(SubprocessRunner(), config=legacy_config)
    legacy_result = legacy_generator.generate(
        "mcode", "negative control", cwd=legacy_repository, timeout=60
    )
    legacy_probe = json.loads(legacy_probe_path.read_text(encoding="utf-8"))
    assert legacy_result.return_code == 0
    assert Path(legacy_probe["cwd"]) == legacy_repository
    assert (legacy_repository / "agent-write-sentinel.txt").is_file()

    repository_path = tmp_path / "repo"
    _create_distillation_repository(repository_path)
    worktree_snapshot = _snapshot_repository_files(repository_path)
    unsafe_probe_path = tmp_path / "new-mcode-probe.json"
    unsafe_script_path = tmp_path / "new-mcode-agent.py"
    safe_probe_path = tmp_path / "safe-codex-probe.json"
    safe_script_path = tmp_path / "safe-codex-agent.py"
    _create_probe_agent_script(unsafe_script_path, unsafe_probe_path)
    _create_probe_agent_script(safe_script_path, safe_probe_path)
    unsafe_profile = AgentProfileSpec(
        args=(str(unsafe_script_path),),
        prompt_delivery=PROMPT_DELIVERY_STDIN,
        read_only=True,
    )
    safe_profile = AgentProfileSpec(
        args=(str(safe_script_path),),
        prompt_delivery=PROMPT_DELIVERY_STDIN,
        read_only=True,
        read_only_enforced=True,
    )
    memory_config = MemoryConfig(
        enabled=True,
        base_dir=str(memory_root / "memory"),
        skill_drafts_dir=str(memory_root / "drafts"),
        promoted_skills_dirs=(str(memory_root / "skills"),),
    )
    app_config = AppConfig(
        agents={
            "mcode": AgentSpec(
                bin=sys.executable,
                label="agent/mcode",
                label_color="000000",
                label_description="可写执行器",
                profiles={AGENT_PROFILE_GENERATE: unsafe_profile},
            ),
            "codex": AgentSpec(
                bin=sys.executable,
                label="agent/codex",
                label_color="000000",
                label_description="强制只读探针执行器",
                profiles={AGENT_PROFILE_GENERATE: safe_profile},
            ),
        },
        git=GitConfig(remote="origin", base_branch="main"),
        memory=memory_config,
        runner=RunnerConfig(agent_fallback_order=("mcode", "codex")),
    )
    distillation_generator = SubprocessContentGenerator(SubprocessRunner(), config=app_config)
    successful_commit = AgentCommitResult(
        verification_results=[],
        attempt_results=[
            AttemptResult(
                attempt_number=1,
                failure_type=FailureType.SUCCESS,
                recovered=False,
                detail="Finished the requested change.",
                agent="mcode",
            )
        ],
    )

    _try_distill_skill_after_success(
        _SkillDistillationRequest(
            issue=IssueSummary(
                number=508,
                title="Probe safe skill distillation",
                url="https://example.test/issues/508",
                body="Validate safe learning execution.",
                labels=(),
            ),
            worktree_path=repository_path,
            config=app_config,
            commit_result=successful_commit,
            process_runner=SubprocessRunner(),
            content_generator=distillation_generator,
            repo_id="rv2-repository",
        )
    )

    safe_probe = json.loads(safe_probe_path.read_text(encoding="utf-8"))
    safe_cwd = Path(safe_probe["cwd"])
    assert safe_probe["cwd_entries_before_write"] == []
    assert safe_probe["prompt_chars"] > 0
    assert safe_cwd != repository_path
    assert not safe_cwd.is_relative_to(repository_path)
    assert not safe_cwd.exists()
    assert not unsafe_probe_path.exists()
    assert _snapshot_repository_files(repository_path) == worktree_snapshot
    assert not (repository_path / "agent-write-sentinel.txt").exists()
    assert (memory_root / "drafts" / "recover-from-unused-import-lint-failures.md").is_file()


def test_distillation_skips_when_all_candidates_lack_enforced_read_only(
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    from backend.core.shared.models.agent_spec import (
        AGENT_PROFILE_GENERATE,
        PROMPT_DELIVERY_STDIN,
        AgentProfileSpec,
        AgentSpec,
    )
    from backend.engines.agent_runner.factories.content_generators import (
        SubprocessContentGenerator,
    )
    from backend.infrastructure.process_runner import SubprocessRunner

    repository_path = tmp_path / "repo"
    _create_distillation_repository(repository_path)
    worktree_snapshot = _snapshot_repository_files(repository_path)
    probe_path = tmp_path / "mcode-probe.json"
    probe_script_path = tmp_path / "mcode-agent.py"
    _create_probe_agent_script(probe_script_path, probe_path)
    app_config = AppConfig(
        agents={
            "mcode": AgentSpec(
                bin=sys.executable,
                label="agent/mcode",
                label_color="000000",
                label_description="无强只读能力的执行器",
                profiles={
                    AGENT_PROFILE_GENERATE: AgentProfileSpec(
                        args=(str(probe_script_path),),
                        prompt_delivery=PROMPT_DELIVERY_STDIN,
                        read_only=True,
                    )
                },
            )
        },
        git=GitConfig(remote="origin", base_branch="main"),
        memory=MemoryConfig(
            enabled=True,
            base_dir=str(tmp_path / "memory"),
            skill_drafts_dir=str(tmp_path / "drafts"),
            promoted_skills_dirs=(str(tmp_path / "skills"),),
        ),
        runner=RunnerConfig(agent_fallback_order=("mcode",)),
    )
    commit_result = AgentCommitResult(
        verification_results=[],
        attempt_results=[
            AttemptResult(
                attempt_number=1,
                failure_type=FailureType.SUCCESS,
                recovered=False,
                detail="Completed the change.",
                agent="mcode",
            )
        ],
    )

    with caplog.at_level(
        "WARNING", logger="backend.core.use_cases.agent_runner_skill_distillation"
    ):
        _try_distill_skill_after_success(
            _SkillDistillationRequest(
                issue=IssueSummary(
                    number=509,
                    title="Skip unsafe learning executor",
                    url="https://example.test/issues/509",
                    body="mcode has no enforced read-only profile.",
                    labels=(),
                ),
                worktree_path=repository_path,
                config=app_config,
                commit_result=commit_result,
                process_runner=SubprocessRunner(),
                content_generator=SubprocessContentGenerator(SubprocessRunner(), config=app_config),
                repo_id="rv2-mcode-only",
            )
        )

    assert "no candidate has an enforced read-only profile" in caplog.text
    assert not probe_path.exists()
    assert _snapshot_repository_files(repository_path) == worktree_snapshot
    assert not (tmp_path / "drafts").exists()


def test_publication_skips_distillation_for_failed_attempt_with_detail(tmp_path: Path) -> None:
    class _UnusedRunner:
        def run(self, *args, **kwargs):
            raise AssertionError("failed attempts must not request diff evidence")

    class _UnusedGenerator:
        def generate(self, *args, **kwargs):
            raise AssertionError("failed attempts must not invoke the generator")

    _try_distill_skill_after_success(
        _SkillDistillationRequest(
            issue=IssueSummary(number=1, title="Fix lint", url="u", body="b", labels=()),
            worktree_path=tmp_path,
            config=AppConfig(memory=MemoryConfig(enabled=True)),
            commit_result=AgentCommitResult(
                verification_results=[],
                attempt_results=[
                    AttemptResult(
                        attempt_number=1,
                        failure_type=FailureType.VERIFICATION_FAILED,
                        recovered=False,
                        detail="The agent tried to fix lint.",
                        agent="claude",
                    )
                ],
            ),
            process_runner=_UnusedRunner(),
            content_generator=_UnusedGenerator(),
        ),
    )


def test_distill_skill_disabled_returns_none(tmp_path: Path) -> None:
    issue = IssueSummary(number=1, title="t", url="u", body="b", labels=())
    config = _make_config(tmp_path)
    object.__setattr__(config, "enabled", False)

    assert distill_skill(issue, _valid_generated_skill(), config) is None


def test_save_skill_draft_dedupes_similar_entries_without_faking_usage(
    tmp_path: Path,
) -> None:
    config = _make_config(tmp_path)
    store = _make_store(tmp_path)
    issue_one = IssueSummary(
        number=42,
        title="Fix lint F401 unused imports",
        url="https://example/42",
        body="b",
        labels=("area/lint",),
    )
    first = distill_skill(issue_one, _valid_generated_skill(), config)
    assert first is not None
    save_skill_draft(first, config, tmp_path, store)
    legacy_draft = store.find_similar_draft(
        name=first.name,
        tags=first.tags,
        description=first.description,
    )
    assert legacy_draft is not None
    store.update_draft(
        legacy_draft,
        name=first.name,
        description=first.description,
        tags=first.tags,
        body=first.body,
        usage_count=3,
        success_count=3,
    )

    issue_two = IssueSummary(
        number=43,
        title="Fix lint F401 unused imports",
        url="https://example/43",
        body="b",
        labels=("area/lint",),
    )
    second = distill_skill(issue_two, _valid_generated_skill(), config)
    assert second is not None
    save_skill_draft(second, config, tmp_path, store)

    skill_files = list((tmp_path / "drafts").glob("*.md"))
    assert len(skill_files) == 1
    parsed = SkillDraftStore(tmp_path / "drafts").find_similar_draft(
        name=second.name,
        tags=second.tags,
        description=second.description,
    )
    assert parsed is not None
    assert parsed.usage_count == 0
    assert parsed.success_count == 0


def test_should_auto_promote_respects_threshold(tmp_path: Path) -> None:
    config = _make_config(tmp_path, auto_promote=True, threshold=3)
    candidate = SkillDraft(
        name="x",
        description="",
        tags=(),
        version="1.0.0",
        draft=True,
        updated="",
        usage_count=2,
        success_count=2,
        path=tmp_path / "x.md",
    )
    assert not should_auto_promote(candidate, config)

    observed = SkillDraft(
        name=candidate.name,
        description=candidate.description,
        tags=candidate.tags,
        version=candidate.version,
        draft=candidate.draft,
        updated=candidate.updated,
        usage_count=3,
        success_count=3,
        path=candidate.path,
    )
    assert should_auto_promote(observed, config)


def test_promote_draft_to_skills_moves_file(tmp_path: Path) -> None:
    config = _make_config(tmp_path)
    store = SkillDraftStore(tmp_path / "drafts")
    update = SkillDraftUpdate(
        name="ruff-f401",
        description="Remove unused imports.",
        tags=("ruff",),
        body="body",
        usage_count=3,
        success_count=3,
    )
    store.save_draft(update)
    loaded = store.find_similar_draft(
        name=update.name, tags=update.tags, description=update.description
    )
    assert loaded is not None
    promoted = promote_draft_to_skills(loaded, config, tmp_path, _make_store(tmp_path))
    assert promoted is not None
    assert (tmp_path / "promoted" / "ruff-f401.md").is_file()
    promoted_text = (tmp_path / "promoted" / "ruff-f401.md").read_text(encoding="utf-8")
    assert "draft: false" in promoted_text


def test_effective_fallback_agent_names_follows_candidate_array() -> None:
    """提炼证据回显有效候选链：候选数组接管后不报告 stale 旧名单，同 agent 去重。"""
    config = AppConfig(
        runner=RunnerConfig(
            agent_fallback_order=("claude", "kimi", "codex"),
            agent_fallback_candidates=(
                AgentFallbackCandidate(agent="codex", preset="x"),
                AgentFallbackCandidate(agent="claude", preset="y"),
                AgentFallbackCandidate(agent="claude", preset=None),
            ),
        )
    )
    assert _effective_fallback_agent_names(config) == ("codex", "claude")

    legacy_config = AppConfig(runner=RunnerConfig(agent_fallback_order=("qoder", "codex")))
    assert _effective_fallback_agent_names(legacy_config) == ("qoder", "codex")
