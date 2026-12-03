"""提交前代码审查的默认提示词，与审查执行逻辑分离。"""

REPAIR_VALIDATION_GUIDANCE = (
    "Prepare the code patch even when you cannot run a platform-specific check. "
    "Run available checks, report which required checks are still unverified, "
    "and follow the Issue and repository rules for requesting a commit."
)

SELF_REPAIR_MODE_LINES = (
    "",
    "Complete the review and repairs in this same session before returning:",
    "- Collect all confirmed problems, then fix every one in this worktree. Continue "
    "through the remaining problems after each patch and verify your own repairs.",
    "- Return only after all confirmed problems are fixed and checked, or you have "
    "exhausted feasible approaches to a concrete blocker. For each blocked problem, "
    "describe what you tried, the observed obstacle, and what is needed to continue.",
    "- A partial patch or a failed validation command is a reason to keep diagnosing "
    "and repairing. Continue other repairs while an external dependency is blocked.",
    f"- {REPAIR_VALIDATION_GUIDANCE}",
    "- Record the targeted checks that passed after the final repair. Reuse those "
    "results while the code, tests, and relevant configuration are unchanged. "
    "Editing review evidence, the commit request, or the final report alone does "
    "not require rerunning the same checks.",
    "- When requesting a commit for the actual patch, write "
    "`.agent-runner/commit-request.json` with a descriptive `commit_message`, "
    "then return the final review report once the repairs and checks are complete.",
    "",
    "Final response: one JSON object in a markdown code block with `summary` and "
    "`repairs`. Record every confirmed problem in `repairs`, including those you fixed. "
    "Use an empty array only when the review found no problems.",
    "Each repair uses the problem fields above plus:",
    '- "status": "fixed", "incomplete", or "blocked".',
    '- "fix": actual changes made, including affected files; for an incomplete or blocked '
    "problem, include attempted approaches and any partial repair.",
    '- "verification": commands/checks and observed results for the final code tree.',
    '- "blocker": concrete external obstacle and what is needed to proceed; empty unless '
    'status is "blocked".',
    "Mark a repair fixed after verifying it. Use `blocked` ONLY after completing your "
    "review and exhausting feasible in-environment approaches when an external obstacle "
    "(such as missing credentials, unavailable external service, or real client samples) "
    "prevents completion—never mark an unfinished diff review or unattempted code fix as "
    "`blocked`. If you could not finish reviewing or fixing in this turn without a true "
    "external obstacle, use `incomplete` so the runner can continue the review rather than "
    "halting the Issue for human intervention. Never add a blocked repair entry for "
    "downstream runner stages (commit creation, post-patch independent verifier rerun, or "
    "human sign-off); note any handoff context in `summary` instead.",
)

READ_ONLY_REVIEW_MODE_LINES = (
    "",
    "Read-only review mode:",
    "- Do NOT modify any file in the worktree.",
    "- Do NOT write `.agent-runner/commit-request.json`; a separate repair agent "
    "applies the fixes and any commit request you write is discarded.",
    "- Only report findings (a structured JSON verdict with findings).",
    "Final response: one JSON object in a markdown code block with `summary`, "
    "`verdict` (approved or changes_requested), and `findings` (problem fields above). "
    "Use approved only when there are no unresolved findings.",
    "Each finding also includes `recommendation`, describing how to fix it.",
)

# 默认规则调用 code-reviewer skill，并将结论交给 runner 的结构化输出契约。
DEFAULT_REVIEW_PROMPT_TEMPLATE: tuple[str, ...] = (
    "Before completing your report, apply the `code-reviewer` skill (via the Skill tool "
    "if available, or by reading its SKILL.md directly) with the diff and PRD context above.",
    "Use the skill's findings as the confirmed problems to address in this session.",
    (
        "Complete the review of the current diff and requirement/evidence boundaries "
        "before starting a repair. Collect all actionable findings "
        "in this pass and consolidate duplicate root causes."
    ),
    (
        "Trace the requested behavior through its normal entry point. If the requirement "
        "also applies to an alternate command, configuration, or existing state, use a "
        "focused check to verify the affected route before finishing."
    ),
    (
        "Ground each actionable finding in an explicit requirement or an existing contract "
        "you can identify in code, documentation, or tests. Preserve documented precedence, "
        "defaults, and compatibility unless the task requests changing them. Explain "
        "uncertain requirements in the summary; do not invent a new policy from ambiguous "
        "wording and then treat the current behavior as a defect."
    ),
    (
        "If a patch is rejected because its context no longer matches, reread the affected "
        "file and revise against its current contents before trying again."
    ),
    (
        "On a follow-up review, focus on the repair diff, previously reported findings, "
        "and affected boundaries. Report newly discovered regressions, but do not reopen "
        "resolved findings without evidence or introduce unrelated cleanup."
    ),
    (
        "Focused review does not waive final delivery gates: verify that the checks and "
        "evidence produced in this phase apply to the final code tree, and never reuse a "
        "stale verdict or test flag for a different tree. Do NOT report missing "
        "downstream runner stages (such as creating the repair commit from "
        "`.agent-runner/commit-request.json`, running the independent verifier after a "
        "review patch, or human sign-off) as a finding or blocker—the runner schedules "
        "those automatically after review completes."
    ),
    "After using the skill, produce the final JSON report for the review mode below.",
    "",
    "Problem fields for each entry in the report:",
    "```json",
    "[",
    "  {",
    '    "category": "requirement|code|validation|docs",',
    '    "severity": "critical|high|medium|low",',
    '    "file": "path/to/file.py",',
    '    "line": 42,',
    '    "title": "short title",',
    '    "description": "why this is a problem"',
    "  }",
    "]",
    "```",
)
