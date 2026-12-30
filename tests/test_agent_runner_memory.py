"""Tests for short-term / long-term memory stores and the runner hooks."""

from __future__ import annotations

import json
from pathlib import Path

from backend.core.agent.memory import (
    load_relevant_memory,
    save_short_term_memory,
)
from backend.core.shared.models.agent_runner import (
    AppConfig,
    AttemptResult,
    FailureType,
    IssueSummary,
    MemoryConfig,
)
from backend.core.use_cases.agent_runner_memory import _persist_short_term_memory
from backend.core.use_cases.run_agent_once import _resolve_repo_id
from backend.engines.agent_runner.factory_config_builder import build_app_config_from_settings
from backend.infrastructure.config.settings import AgentRunnerSettings
from backend.infrastructure.memory import (
    LongTermMemoryStore,
    ShortTermAttemptRecord,
    ShortTermMemoryContext,
    ShortTermMemoryStore,
    build_memory_stores,
    resolve_memory_paths,
)
from backend.infrastructure.memory.skill_draft_store import (
    SkillDraftStore,
    SkillDraftUpdate,
)


def test_memory_config_defaults_closed_and_reads_legacy_toml_and_manual_memory(
    tmp_path: Path,
    monkeypatch,
) -> None:
    default_config_path = Path(__file__).resolve().parents[1] / "config.toml"
    monkeypatch.setenv("KEDACODE_CONFIG", str(default_config_path))
    monkeypatch.delenv("AGENT_RUNNER_MEMORY__AUTO_PROMOTE", raising=False)
    default_settings = AgentRunnerSettings()
    default_app_config = build_app_config_from_settings(default_settings)

    assert default_settings.memory.auto_promote is False
    assert default_app_config.memory.auto_promote is False
    assert default_app_config.memory.learning_agent is None

    legacy_config_path = tmp_path / "legacy-config.toml"
    legacy_config_path.write_text(
        "[agent_runner.memory]\n"
        "auto_promote = true\n"
        "auto_promote_threshold = 2\n"
        "auto_promote_min_success_rate = 0.75\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("KEDACODE_CONFIG", str(legacy_config_path))
    legacy_settings = AgentRunnerSettings()
    legacy_app_config = build_app_config_from_settings(legacy_settings)

    assert legacy_app_config.memory.auto_promote is True
    assert legacy_app_config.memory.auto_promote_threshold == 2
    assert legacy_app_config.memory.auto_promote_min_success_rate == 0.75

    manual_issue = IssueSummary(
        number=510,
        title="Fix ruff unused import handling",
        url="https://example.test/issues/510",
        body="Use the project lint rules.",
        labels=("ruff", "lint"),
    )
    repository_path = tmp_path / "repo"
    default_skills_dir = repository_path / ".kedacode" / "skills"
    manual_memory_paths = resolve_memory_paths(
        repository_path,
        base_dir=default_app_config.memory.base_dir,
        skill_drafts_dir=default_app_config.memory.skill_drafts_dir,
        promoted_skills_dirs=default_app_config.memory.promoted_skills_dirs,
    )
    memory_stores = build_memory_stores()
    long_term_store = memory_stores.long_term(manual_memory_paths["long_term_base"])
    skill_store = memory_stores.skill(manual_memory_paths["skill_drafts_dir"])
    long_term_store.append_fact(
        category="lint",
        topic="ruff-unused-imports",
        content="Remove only imports named by the Ruff diagnostic.",
        tags=("ruff", "lint"),
    )
    default_skills_dir.mkdir(parents=True)
    (default_skills_dir / "ruff-f401.md").write_text(
        "---\n"
        "name: ruff-f401\n"
        "description: Remove unused imports reported by Ruff.\n"
        "tags: [ruff, lint]\n"
        "version: 1.0.0\n"
        "draft: false\n"
        "updated: 2026-12-04T00:00:00Z\n"
        "usage_count: 3\n"
        "success_count: 3\n"
        "---\n\n"
        "Run Ruff after removing the named import.\n",
        encoding="utf-8",
    )
    loaded_memory = load_relevant_memory(
        manual_issue,
        repository_path,
        default_app_config.memory,
        long_term_store=long_term_store,
        skill_store=skill_store,
    )

    assert any(fact.topic == "ruff-unused-imports" for fact in loaded_memory.long_term_facts)
    assert any(skill.name == "ruff-f401" for skill in loaded_memory.promoted_skills)


def _make_config(tmp_path: Path, *, enabled: bool = True) -> AppConfig:
    base = str(tmp_path / ".iar" / "memory")
    drafts = str(tmp_path / ".iar" / "skills" / "drafts")
    promoted = (str(tmp_path / ".iar" / "skills"),)
    return AppConfig(
        memory=MemoryConfig(
            enabled=enabled,
            base_dir=base,
            skill_drafts_dir=drafts,
            promoted_skills_dirs=promoted,
            top_k_skills=3,
            top_k_facts=5,
            auto_promote=True,
            auto_promote_threshold=3,
            auto_promote_min_success_rate=1.0,
        ),
    )


def test_memory_stores_preserve_existing_path_names(tmp_path: Path) -> None:
    facts = LongTermMemoryStore(tmp_path)
    fact = facts.append_fact(category=" 项目/甲 ", topic="  ", content="内容")
    assert fact == tmp_path / "long_term" / "项目_甲" / "default.md"

    drafts = SkillDraftStore(tmp_path)
    draft = SkillDraftUpdate(name=" v1.2-a_b/c ", description="说明", tags=(), body="正文")
    assert drafts.save_draft(draft) == tmp_path / "v1.2-a_b_c.md"

    short_term = ShortTermMemoryStore(tmp_path)
    for repo_id, directory in ((" . ", "_"), ("..", "__"), ("a.b", "a.b")):
        context = ShortTermMemoryContext(
            repo_id=repo_id,
            issue_number=1,
            issue_title="路径",
            issue_url="https://example/1",
        )
        saved = short_term.save(repo_id, 1, context)
        assert saved == tmp_path / "short_term" / directory / "1" / "context.json"
        assert short_term.load(repo_id, 1) is not None


def test_short_term_store_roundtrip(tmp_path: Path) -> None:
    store = ShortTermMemoryStore(tmp_path / "memory")
    context = ShortTermMemoryContext(
        repo_id="keda-main",
        issue_number=124,
        issue_title="Memory Persistence",
        issue_url="https://example/124",
        summary="first attempt",
    )
    saved = store.save("keda-main", 124, context)
    assert saved.is_file()
    payload = json.loads(saved.read_text(encoding="utf-8"))
    assert payload["repo_id"] == "keda-main"
    assert payload["issue_number"] == 124
    loaded = store.load("keda-main", 124)
    assert loaded is not None
    assert loaded.summary == "first attempt"


def test_short_term_store_keeps_context_compact_and_hydrates_detail_logs(
    tmp_path: Path,
) -> None:
    detail_text = "Runner output header\n" + ("diagnostic line " * 80) + "\nFinal diagnostic"
    store = ShortTermMemoryStore(tmp_path / "memory")
    context = ShortTermMemoryContext(
        repo_id="keda-main",
        issue_number=125,
        issue_title="Compact memory context",
        issue_url="https://example/125",
        summary=detail_text,
        attempts=[
            ShortTermAttemptRecord(
                attempt_number=1,
                failure_type="verification_failed",
                detail=detail_text,
            )
        ],
        final_solution=detail_text,
    )

    saved_path = store.save("keda-main", 125, context)
    stored_payload = json.loads(saved_path.read_text(encoding="utf-8"))

    assert len(stored_payload["summary"]) <= 240
    assert len(stored_payload["attempts"][0]["detail"]) <= 240
    assert stored_payload["attempts"][0]["detail_log_path"].startswith("attempt-details/")
    assert (
        stored_payload["final_solution_log_path"]
        == stored_payload["attempts"][0]["detail_log_path"]
    )
    assert (saved_path.parent / stored_payload["attempts"][0]["detail_log_path"]).read_text(
        encoding="utf-8"
    ) == detail_text

    loaded_context = store.load("keda-main", 125)

    assert loaded_context is not None
    assert loaded_context.attempts[0].detail == detail_text
    assert loaded_context.final_solution == detail_text


def test_short_term_summary_skips_trailing_output_fences(tmp_path: Path) -> None:
    detail_text = (
        "Agent command failed: provider connection lost\n"
        "stdout:\n"
        "```json\n"
        '{"status": "failed"}\n'
        "```\n"
        "stderr:\n"
        "```\n"
        "connection closed\n"
        "```"
    )
    store = ShortTermMemoryStore(tmp_path / "memory")
    saved_path = store.save(
        "keda-main",
        127,
        ShortTermMemoryContext(
            repo_id="keda-main",
            issue_number=127,
            issue_title="Preserve a useful summary",
            issue_url="https://example/127",
            summary=detail_text,
            attempts=[
                ShortTermAttemptRecord(
                    attempt_number=1,
                    failure_type="runner_error",
                    detail=detail_text,
                )
            ],
        ),
    )

    stored_payload = json.loads(saved_path.read_text(encoding="utf-8"))

    assert stored_payload["summary"] == "Agent command failed: provider connection lost"
    assert stored_payload["attempts"][0]["detail"] == (
        "Agent command failed: provider connection lost"
    )


def test_short_term_store_ignores_traversal_and_symlink_detail_references(
    tmp_path: Path,
) -> None:
    memory_root = tmp_path / "memory"
    issue_dir = memory_root / "short_term" / "keda-main" / "126"
    detail_dir = issue_dir / "attempt-details"
    detail_dir.mkdir(parents=True)
    outside_log = tmp_path / "outside.log"
    outside_log.write_text("private outside detail", encoding="utf-8")
    (detail_dir / "linked.log").symlink_to(outside_log)
    context_path = issue_dir / "context.json"
    context_path.write_text(
        json.dumps(
            {
                "repo_id": "keda-main",
                "issue_number": 126,
                "attempts": [
                    {
                        "attempt_number": 1,
                        "failure_type": "runner_error",
                        "detail": "traversal summary",
                        "detail_log_path": "../../../../outside.log",
                    },
                    {
                        "attempt_number": 2,
                        "failure_type": "runner_error",
                        "detail": "symlink summary",
                        "detail_log_path": "attempt-details/linked.log",
                    },
                    {
                        "attempt_number": 3,
                        "failure_type": "runner_error",
                        "detail": "invalid UTF-8 summary",
                        "detail_log_path": "attempt-details/invalid-utf8.log",
                    },
                ],
            }
        ),
        encoding="utf-8",
    )
    (detail_dir / "invalid-utf8.log").write_bytes(b"\xff\xfe")

    loaded_context = ShortTermMemoryStore(memory_root).load("keda-main", 126)

    assert loaded_context is not None
    assert [attempt.detail for attempt in loaded_context.attempts] == [
        "traversal summary",
        "symlink summary",
        "invalid UTF-8 summary",
    ]


def test_long_term_store_append_and_load(tmp_path: Path) -> None:
    store = LongTermMemoryStore(tmp_path)
    store.append_fact(
        category="encoding",
        topic="python-text-io",
        content="Always pass encoding='utf-8' to text I/O.",
        tags=["python", "lint"],
    )
    store.append_fact(
        category="encoding",
        topic="windows-eol",
        content="Avoid Windows line endings in committed text.",
        tags=["lint", "convention"],
    )
    matches = store.load_by_tags(["lint"])
    topics = {fact.topic for fact in matches}
    assert "python-text-io" in topics
    assert "windows-eol" in topics


def test_skill_draft_store_merge_and_promote(tmp_path: Path) -> None:
    drafts_dir = tmp_path / "drafts"
    promoted_dir = tmp_path / "promoted"
    store = SkillDraftStore(drafts_dir)

    update_a = SkillDraftUpdate(
        name="fix-ruff-f401",
        description="Always remove unused imports flagged by ruff F401.",
        tags=("ruff", "lint"),
        body="## Trigger\n\nruff F401 unused import.",
        usage_count=1,
        success_count=1,
    )
    path_a = store.save_draft(update_a)
    assert path_a.is_file()

    similar = store.find_similar_draft(
        name="fix-ruff-f401",
        tags=("ruff", "lint"),
        description="Always remove unused imports flagged by ruff F401.",
    )
    assert similar is not None
    assert similar.usage_count == 1

    update_b = SkillDraftUpdate(
        name="fix-ruff-f401",
        description="Always remove unused imports flagged by ruff F401.",
        tags=("ruff", "lint"),
        body="## Trigger\n\nruff F401 unused import.\n## Recovery\n\ndrop the import.",
        usage_count=1,
        success_count=1,
    )
    merged_path = store.update_draft(similar, update_b)
    reloaded = SkillDraftStore(drafts_dir).find_similar_draft(
        name=update_b.name,
        tags=update_b.tags,
        description=update_b.description,
    )
    assert reloaded is not None
    assert reloaded.usage_count == 2
    assert reloaded.success_count == 2
    assert "Recovery" in reloaded.body
    assert merged_path.is_file()

    promoted = store.promote_draft(reloaded, [promoted_dir])
    assert promoted is not None
    assert (promoted_dir / promoted.name).is_file()
    promoted_text = (promoted_dir / promoted.name).read_text(encoding="utf-8")
    assert "draft: false" in promoted_text


def test_save_short_term_memory_writes_file(tmp_path: Path) -> None:
    config = _make_config(tmp_path)
    issue = IssueSummary(
        number=1,
        title="Test",
        url="https://example/1",
        body="body",
        labels=(),
    )
    attempt = AttemptResult(
        attempt_number=1,
        failure_type=FailureType.VERIFICATION_FAILED,
        recovered=False,
        detail="ruff failed",
        agent="claude",
    )
    paths = resolve_memory_paths(
        tmp_path,
        base_dir=config.memory.base_dir,
        skill_drafts_dir=config.memory.skill_drafts_dir,
        promoted_skills_dirs=config.memory.promoted_skills_dirs,
    )
    store = build_memory_stores().short_term(paths["short_term_base"])
    saved = save_short_term_memory(
        repo_id="keda-main",
        issue=issue,
        attempt_result=attempt,
        worktree_path=tmp_path,
        memory_config=config.memory,
        store=store,
    )
    assert saved is not None
    assert saved.is_file()
    payload = json.loads(saved.read_text(encoding="utf-8"))
    assert payload["attempts"][0]["failure_type"] == "verification_failed"


def test_save_short_term_memory_disabled_returns_none(tmp_path: Path) -> None:
    config = _make_config(tmp_path, enabled=False)
    issue = IssueSummary(number=1, title="t", url="u", body="b", labels=())
    attempt = AttemptResult(
        attempt_number=1,
        failure_type=FailureType.SUCCESS,
        recovered=False,
        detail="",
        agent="claude",
    )
    paths = resolve_memory_paths(
        tmp_path,
        base_dir=config.memory.base_dir,
        skill_drafts_dir=config.memory.skill_drafts_dir,
        promoted_skills_dirs=config.memory.promoted_skills_dirs,
    )
    store = build_memory_stores().short_term(paths["short_term_base"])
    assert (
        save_short_term_memory(
            repo_id="keda-main",
            issue=issue,
            attempt_result=attempt,
            worktree_path=tmp_path,
            memory_config=config.memory,
            store=store,
        )
        is None
    )


def test_persist_short_term_memory_swallows_errors(tmp_path: Path) -> None:
    config = _make_config(tmp_path)
    issue = IssueSummary(number=2, title="t", url="u", body="b", labels=())
    attempt = AttemptResult(
        attempt_number=1,
        failure_type=FailureType.SUCCESS,
        recovered=False,
        detail="ok",
        agent="claude",
    )
    _persist_short_term_memory(
        config=config,
        issue=issue,
        worktree_path=tmp_path,
        attempt=attempt,
        repo_id="keda-main",
    )
    target = tmp_path / config.memory.base_dir / "short_term" / "keda-main" / "2" / "context.json"
    assert target.is_file()
    saved_context = json.loads(target.read_text(encoding="utf-8"))
    assert saved_context["final_solution"] == "ok"


def test_resolve_repo_id_falls_back_to_directory_name(tmp_path: Path) -> None:
    repo_id = _resolve_repo_id(
        IssueSummary(number=1, title="t", url="u", body="b", labels=()),
        tmp_path,
    )
    assert repo_id == tmp_path.resolve().name
