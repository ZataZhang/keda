"""跨仓 Stack 候选生命周期的公开用例门面（准备、门禁、收敛复出口）。"""

from backend.core.use_cases.cross_repo_candidate_git import CandidateRuntimeContext, DiffCheckSpec
from backend.core.use_cases.cross_repo_candidate_gates import (
    CandidateCommitCheck,
    FinalDeliveryCheckRequest,
    ensure_cross_repo_candidate_commit_ready,
    cleanup_candidate_owned_environment,
    ensure_final_source_delivery_ready,
    reconcile_cross_repo_stack_pause,
    record_candidate_commit_verification,
)
from backend.core.use_cases.cross_repo_candidate_prepare import (
    prepare_cross_repo_stack_environment,
)
from backend.core.use_cases.cross_repo_candidate_store import (
    CandidateStackPausedError,
    load_candidate_env_overrides,
)

__all__ = [
    "cleanup_candidate_owned_environment",
    "CandidateCommitCheck",
    "CandidateRuntimeContext",
    "CandidateStackPausedError",
    "DiffCheckSpec",
    "FinalDeliveryCheckRequest",
    "ensure_cross_repo_candidate_commit_ready",
    "ensure_final_source_delivery_ready",
    "load_candidate_env_overrides",
    "prepare_cross_repo_stack_environment",
    "reconcile_cross_repo_stack_pause",
    "record_candidate_commit_verification",
]
